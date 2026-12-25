/**
 * text-shell 内置命令实现（零依赖，浏览器 / Node 双挂载）
 *
 * 浏览器：在 text-shell.js 之后引入本文件，自动注册内置命令到 window.TextShell，
 *         并暴露 window.TextShellCommands。
 * Node：   require('./text-shell.js') 会自动装载本模块；也可单独使用：
 *          const TextShell = require('./text-shell.js');
 *          require('./text-shell-commands.js').register(TextShell);
 */
(function (global) {
    'use strict';

    /** 向指定的 TextShell 实例注册全部内置命令 */
    function registerBuiltins(shell) {
        // ------------------------------------------------------------ 辅助函数

        function num(value, fallback) {
            const n = parseInt(value, 10);
            return isNaN(n) ? fallback : n;
        }

        /** 把 -n 5 / -5 / 默认 10 统一成数字 */
        function takeCount(opts, fallback) {
            if (opts.n !== undefined) return num(opts.n, fallback);
            if (opts.c !== undefined) return num(opts.c, fallback);
            return fallback;
        }

        function toRegExp(pattern, ignoreCase) {
            try {
                return new RegExp(pattern, ignoreCase ? 'i' : '');
            } catch (e) {
                // 非法正则按字面量处理
                const escaped = pattern.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
                return new RegExp(escaped, ignoreCase ? 'i' : '');
            }
        }

        /** 分隔符转义：\t / \n / \r / \\ */
        function unescapeSep(sep) {
            return String(sep).replace(/\\([tnr\\])/g, function (_, ch) {
                return ch === 't' ? '\t' : ch === 'n' ? '\n' : ch === 'r' ? '\r' : '\\';
            });
        }

        /** 读取分隔符：位置参数 sep（如 split , / join ,），-d 保留为兼容别名 */
        function readSep(ctx) {
            if (ctx.args[0] !== undefined) return ctx.args[0];
            return ctx.opts.d;
        }

        function isSpace(ch) {
            return ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r' || ch === '\f' || ch === '\v';
        }

        /**
         * Python str.split 语义
         * sep 为 null 时按任意空白切分并合并连续空白；否则按字面分隔符切分（保留空字段）
         * maxsplit < 0 表示不限制切分次数
         */
        function pythonSplit(text, sep, maxsplit) {
            const limit = maxsplit < 0 ? Infinity : maxsplit;
            const out = [];
            const n = text.length;
            let i = 0;

            if (sep === null) {
                while (i < n && isSpace(text[i])) i++;
                while (out.length < limit && i < n) {
                    const start = i;
                    while (i < n && !isSpace(text[i])) i++;
                    out.push(text.slice(start, i));
                    while (i < n && isSpace(text[i])) i++;
                }
                if (i < n) out.push(text.slice(i));
                return out;
            }

            if (sep === '') throw new Error('empty separator');
            let start = 0;
            while (out.length < limit) {
                const idx = text.indexOf(sep, start);
                if (idx === -1) break;
                out.push(text.slice(start, idx));
                start = idx + sep.length;
            }
            out.push(text.slice(start));
            return out;
        }

        /** 从输入中提取数字；默认遇到非数字报错，-i 可忽略 */
        function readNumbers(ctx) {
            const tokens = ctx.input.trim().split(/\s+/).filter(Boolean);
            const nums = [];
            for (const token of tokens) {
                const n = Number(token);
                if (!isFinite(n)) {
                    if (ctx.opts.i) continue;
                    throw new Error('非数字: ' + token);
                }
                nums.push(n);
            }
            return nums;
        }

        /** 消除浮点累加误差（如 0.1 + 0.2），整数直接输出 */
        function formatNumber(n) {
            if (!isFinite(n)) return String(n);
            if (Number.isInteger(n)) return String(n);
            return String(Number(n.toPrecision(12)));
        }

        /**
         * 解析 sed 的 s/查找/替换/标志
         * 分隔符可以是任意非空白字符（如 s#a#b#g），段内可用 \ 转义分隔符
         */
        function parseSubstitute(script) {
            if (script[0] !== 's') return null;
            const sep = script[1];
            if (!sep || /\s/.test(sep) || sep === '\\') return null;

            const parts = [];
            let cur = '';
            for (let i = 2; i < script.length; i++) {
                const ch = script[i];
                if (ch === '\\' && i + 1 < script.length) { cur += ch + script[++i]; continue; }
                if (ch === sep) { parts.push(cur); cur = ''; continue; }
                cur += ch;
            }
            parts.push(cur);

            if (parts.length < 2) return null;
            return { pattern: parts[0], replacement: parts[1], flags: parts[2] || '' };
        }

        /** 按逗号切分 awk 的 print 参数（引号感知） */
        function splitFields(expr) {
            const out = [];
            let cur = '';
            let quote = null;
            for (let i = 0; i < expr.length; i++) {
                const ch = expr[i];
                if (quote) {
                    cur += ch;
                    if (ch === quote) quote = null;
                    continue;
                }
                if (ch === '"' || ch === "'") { quote = ch; cur += ch; continue; }
                if (ch === ',') { out.push(cur.trim()); cur = ''; continue; }
                cur += ch;
            }
            if (cur.trim()) out.push(cur.trim());
            return out;
        }

        /** 求值 awk 表达式片段（模板替换式，支持 $n / NF / NR / 字符串 / 拼接） */
        function evalAwk(expr, line, nr) {
            const fields = line.trim() ? line.trim().split(/\s+/) : [];
            let out = '';
            let i = 0;
            while (i < expr.length) {
                const ch = expr[i];
                // awk 的拼接是「并置」，表达式里的空白只是分隔，不参与输出
                // （字符串内的空白在下面的分支里被整段消费，不会走到这里）
                if (ch === ' ' || ch === '\t') { i++; continue; }
                if (ch === '"' || ch === "'") {
                    const end = expr.indexOf(ch, i + 1);
                    if (end === -1) { out += expr.slice(i + 1); break; }
                    out += expr.slice(i + 1, end);
                    i = end + 1;
                    continue;
                }
                if (ch === '$') {
                    const m = expr.slice(i).match(/^\$(\d+|NF|0)/);
                    if (m) {
                        if (m[1] === '0') out += line;
                        else if (m[1] === 'NF') out += String(fields[fields.length - 1] !== undefined ? fields[fields.length - 1] : '');
                        else out += String(fields[+m[1] - 1] !== undefined ? fields[+m[1] - 1] : '');
                        i += m[0].length;
                        continue;
                    }
                    out += ch; i++; continue;
                }
                const word = expr.slice(i).match(/^(NF|NR)/);
                if (word) {
                    out += String(word[1] === 'NF' ? fields.length : nr);
                    i += word[0].length;
                    continue;
                }
                out += ch;
                i++;
            }
            return out;
        }

        /** 展开字符集：a-z、0-9 */
        function expandSet(spec) {
            let out = '';
            for (let i = 0; i < spec.length; i++) {
                if (i + 2 < spec.length && spec[i + 1] === '-') {
                    const from = spec.charCodeAt(i);
                    const to = spec.charCodeAt(i + 2);
                    for (let c = from; c <= to; c++) out += String.fromCharCode(c);
                    i += 2;
                    continue;
                }
                out += spec[i];
            }
            return out;
        }

        // ------------------------------------------------------------ 命令注册

        shell.registerAll({
            cat: {
                fn: ctx => { ctx.pipe.write(ctx.lines.map((l, i) => ctx.opts.n ? (i + 1) + '\t' + l : l)); },
                meta: { usage: 'cat [-n]', desc: '原样输出（-n 显示行号）' }
            },
            echo: {
                fn: ctx => ctx.args.join(' ') + (ctx.opts.n ? '' : '\n'),
                meta: { usage: 'echo 文本', desc: '输出参数文本，忽略上游输入' }
            },
            head: {
                fn: ctx => { ctx.pipe.write(ctx.lines.slice(0, Math.max(0, takeCount(ctx.opts, 10)))); },
                meta: { usage: 'head -n 5', desc: '取前 N 行（默认 10）', numberFlag: 'n' }
            },
            tail: {
                fn: ctx => {
                    const n = takeCount(ctx.opts, 10);
                    ctx.pipe.write(n <= 0 ? [] : ctx.lines.slice(-n));
                },
                meta: { usage: 'tail -n 5', desc: '取后 N 行（默认 10）', numberFlag: 'n' }
            },
            grep: {
                fn: ctx => {
                    const pattern = ctx.args[0];
                    if (pattern === undefined) throw new Error('缺少匹配模式');
                    const re = toRegExp(pattern, !!ctx.opts.i);
                    const invert = !!ctx.opts.v;
                    const matched = ctx.lines.filter(l => (re.test(l) !== invert));
                    if (ctx.opts.c) return String(matched.length) + '\n';
                    ctx.pipe.write(ctx.opts.n
                        ? ctx.lines.map((l, i) => (re.test(l) !== invert) ? (i + 1) + ':' + l : null).filter(Boolean)
                        : matched);
                },
                meta: { usage: "grep [-v] [-i] [-n] [-c] 模式", desc: '筛选匹配行（-v 反选、-i 忽略大小写、-n 带行号、-c 只计数）' }
            },
            sed: {
                fn: ctx => {
                    const script = ctx.args[0];
                    if (script === undefined) throw new Error('缺少 sed 脚本');

                    const sub = parseSubstitute(script);
                    if (sub) {
                        const flags = sub.flags.replace(/[^gimsuy]/g, '');
                        const re = new RegExp(sub.pattern, flags);
                        const replacement = sub.replacement.replace(/\\n/g, '\n').replace(/\\t/g, '\t');
                        ctx.pipe.write(ctx.lines.map(l => l.replace(re, replacement)));
                        return;
                    }

                    const del = script.match(/^\/([\s\S]+)\/d$/);
                    if (del) {
                        const re = toRegExp(del[1], false);
                        ctx.pipe.write(ctx.lines.filter(l => !re.test(l)));
                        return;
                    }

                    throw new Error('仅支持 s/查找/替换/标志 与 /模式/d');
                },
                meta: { usage: "sed 's/foo/bar/g'", desc: '替换或删除行（支持 s///g、/模式/d）' }
            },
            sort: {
                fn: ctx => {
                    let lines = ctx.lines.slice();
                    const numeric = !!ctx.opts.n;
                    const fold = !!ctx.opts.f;
                    lines.sort((a, b) => {
                        if (numeric) return (parseFloat(a) || 0) - (parseFloat(b) || 0);
                        const x = fold ? a.toLowerCase() : a;
                        const y = fold ? b.toLowerCase() : b;
                        return x < y ? -1 : x > y ? 1 : 0;
                    });
                    if (ctx.opts.r) lines.reverse();
                    if (ctx.opts.u) lines = lines.filter((l, i) => i === 0 || l !== lines[i - 1]);
                    ctx.pipe.write(lines);
                },
                meta: { usage: 'sort [-u] [-n] [-r] [-f]', desc: '排序（-u 去重、-n 数值、-r 倒序、-f 忽略大小写）' }
            },
            uniq: {
                fn: ctx => {
                    const out = [];
                    const groups = [];
                    ctx.lines.forEach(l => {
                        const last = groups[groups.length - 1];
                        if (last && last.value === l) last.count++;
                        else groups.push({ value: l, count: 1 });
                    });
                    groups.forEach(g => {
                        if (ctx.opts.d && g.count < 2) return;
                        if (ctx.opts.u && g.count > 1) return;
                        out.push(ctx.opts.c ? String(g.count).padStart(7, ' ') + ' ' + g.value : g.value);
                    });
                    ctx.pipe.write(out);
                },
                meta: { usage: 'uniq [-c] [-d] [-u]', desc: '去除连续重复行（-c 计数、-d 仅重复、-u 仅唯一）' }
            },
            wc: {
                fn: ctx => {
                    const text = ctx.input;
                    const lines = ctx.lines.length;
                    const words = text.split(/\s+/).filter(Boolean).length;
                    const chars = text.length;
                    const only = [];
                    if (ctx.opts.l) only.push(lines);
                    if (ctx.opts.w) only.push(words);
                    if (ctx.opts.c) only.push(chars);
                    const parts = only.length ? only : [lines, words, chars];
                    return parts.join(' ') + '\n';
                },
                meta: { usage: 'wc [-l] [-w] [-c]', desc: '统计行数/词数/字符数' }
            },
            awk: {
                fn: ctx => {
                    const script = ctx.args.join(' ') || '{print $0}';
                    const m = script.match(/\{\s*print\s+([\s\S]*?)\s*\}/);
                    if (!m) throw new Error("仅支持形如 {print $1} 的脚本");
                    const exprs = splitFields(m[1]);
                    const out = ctx.lines.map((line, idx) => exprs.map(e => evalAwk(e, line, idx + 1)).join(' '));
                    ctx.pipe.write(out);
                },
                meta: { usage: "awk '{print $1}'", desc: '取字段（支持 $0/$1..$9、NF、NR、字符串）' }
            },
            cut: {
                fn: ctx => {
                    const delim = String(ctx.opts.d || '\t').replace(/\\t/g, '\t');
                    const spec = String(ctx.opts.f || '1');
                    const wanted = new Set();
                    spec.split(',').forEach(part => {
                        const range = part.match(/^(\d+)-(\d+)$/);
                        if (range) {
                            for (let i = +range[1]; i <= +range[2]; i++) wanted.add(i);
                        } else if (/^\d+$/.test(part)) {
                            wanted.add(+part);
                        }
                    });
                    const max = Math.max(...wanted);
                    ctx.pipe.write(ctx.lines.map(l => {
                        const parts = l.split(delim);
                        return Array.from(wanted).sort((a, b) => a - b)
                            .filter(i => i <= parts.length)
                            .map(i => parts[i - 1]).join(delim);
                    }));
                    void max;
                },
                meta: { usage: 'cut -d , -f 1,3', desc: '按分隔符取字段', valueFlags: ['d', 'f'] }
            },
            tr: {
                fn: ctx => {
                    if (ctx.opts.d) {
                        const set = expandSet(ctx.args[0] || '');
                        ctx.pipe.write(ctx.lines.map(l => l.split('').filter(c => set.indexOf(c) === -1).join('')));
                        return;
                    }
                    const from = expandSet(ctx.args[0] || '');
                    const to = expandSet(ctx.args[1] || '');
                    ctx.pipe.write(ctx.lines.map(l => l.split('').map(c => {
                        const i = from.indexOf(c);
                        return i === -1 ? c : (to[i] !== undefined ? to[i] : to[to.length - 1]);
                    }).join('')));
                },
                meta: { usage: "tr a-z A-Z | tr -d x", desc: '字符替换或删除（-d 删除）' }
            },
            rev: {
                fn: ctx => { ctx.pipe.write(ctx.lines.map(l => l.split('').reverse().join(''))); },
                meta: { usage: 'rev', desc: '反转每行字符顺序' }
            },
            tac: {
                fn: ctx => { ctx.pipe.write(ctx.lines.slice().reverse()); },
                meta: { usage: 'tac', desc: '反转行的顺序' }
            },
            nl: {
                fn: ctx => { ctx.pipe.write(ctx.lines.map((l, i) => String(i + 1).padStart(6, ' ') + '\t' + l)); },
                meta: { usage: 'nl', desc: '给每行加行号' }
            },
            trim: {
                fn: ctx => { ctx.pipe.write(ctx.lines.map(l => l.trim())); },
                meta: { usage: 'trim', desc: '去除每行首尾空白' }
            },
            split: {
                fn: ctx => {
                    const rawSep = readSep(ctx);
                    const sep = rawSep === undefined ? null : unescapeSep(rawSep);
                    const rawMax = ctx.opts.m !== undefined ? ctx.opts.m : ctx.opts.maxsplit;
                    let maxsplit = -1;
                    if (rawMax !== undefined) {
                        if (!/^-?\d+$/.test(String(rawMax))) throw new Error('maxsplit 必须是整数');
                        maxsplit = parseInt(rawMax, 10);
                    }
                    const out = [];
                    ctx.lines.forEach(line => {
                        pythonSplit(line, sep, maxsplit).forEach(field => out.push(field));
                    });
                    ctx.pipe.write(out);
                },
                meta: {
                    usage: 'split [sep] [-m 最大切分次数]',
                    desc: '按分隔符拆分为多行（默认按空白，参考 Python str.split）',
                    valueFlags: ['d', 'm', 'maxsplit']
                }
            },
            join: {
                fn: ctx => {
                    const rawSep = readSep(ctx);
                    const sep = rawSep === undefined ? ' ' : unescapeSep(rawSep);
                    if (ctx.lines.length === 0) return '';
                    return ctx.lines.join(sep) + (ctx.trailing ? '\n' : '');
                },
                meta: {
                    usage: 'join [sep]',
                    desc: '用分隔符把所有行合并为一行（默认空格，参考 Python str.join）',
                    valueFlags: ['d']
                }
            },
            sum: {
                fn: ctx => formatNumber(readNumbers(ctx).reduce((a, b) => a + b, 0)) + '\n',
                meta: { usage: 'sum [-i]', desc: '对输入中的所有数字求和（-i 忽略非数字）' }
            },
            avg: {
                fn: ctx => {
                    const nums = readNumbers(ctx);
                    if (nums.length === 0) throw new Error('没有可统计的数字');
                    const total = nums.reduce((a, b) => a + b, 0);
                    return formatNumber(total / nums.length) + '\n';
                },
                meta: { usage: 'avg [-i]', desc: '计算输入中所有数字的平均值（-i 忽略非数字）' }
            },
            random: {
                fn: ctx => {
                    const digitsOnly = !!(ctx.opts.d || ctx.opts.digit);
                    const alphabet = digitsOnly
                        ? '0123456789'
                        : 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';
                    let count = 1;
                    let length = 8;
                    if (ctx.args[0] !== undefined) {
                        if (!/^\d+$/.test(ctx.args[0])) throw new Error('数量必须是正整数');
                        count = parseInt(ctx.args[0], 10);
                    }
                    if (ctx.args[1] !== undefined) {
                        if (!/^\d+$/.test(ctx.args[1])) throw new Error('长度必须是正整数');
                        length = parseInt(ctx.args[1], 10);
                    }
                    if (count < 1 || count > 10000) throw new Error('数量需在 1~10000 之间');
                    if (length < 1 || length > 1024) throw new Error('长度需在 1~1024 之间');
                    const out = [];
                    for (let i = 0; i < count; i++) {
                        let value = '';
                        for (let j = 0; j < length; j++) {
                            value += alphabet[Math.floor(Math.random() * alphabet.length)];
                        }
                        out.push(value);
                    }
                    return out.join('\n') + '\n';
                },
                meta: {
                    usage: 'random [-d] [数量] [长度]',
                    desc: '生成随机字符串（默认 1 个 8 位字母+数字；-d 仅数字，可指定数量与长度）'
                }
            }
        });
    }

    const api = { register: registerBuiltins };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
    if (global) {
        global.TextShellCommands = api;
        if (global.TextShell) registerBuiltins(global.TextShell);
    }
})(typeof globalThis !== 'undefined' ? globalThis : (typeof window !== 'undefined' ? window : this));
