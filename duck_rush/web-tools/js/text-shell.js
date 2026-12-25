/**
 * 纯前端 Shell 管道模拟（零依赖，浏览器 / Node 双挂载）
 *
 * 本文件只负责引擎（注册、词法、参数解析、管道执行）；内置命令实现见
 * text-shell-commands.js。浏览器需在本文件之后引入 text-shell-commands.js；
 * Node 下 require('./text-shell.js') 会自动装载内置命令。
 *
 * 用法：
 *   TextShell.run('sort -u | head -5', 'b\na\nb\n')
 *   // => { output: 'a\nb\n', error: '', exitCode: 0, log: [], commands: ['sort', 'head'] }
 *
 * 命令注册：
 *   TextShell.register('upper', function (ctx) {
 *       ctx.pipe.write(ctx.lines.map(l => l.toUpperCase()));
 *   }, { usage: 'upper', desc: '转为大写' });
 *
 * 命令实现统一为 func(ctx)，ctx 内容：
 *   name     命令名
 *   argv     完整参数数组（含命令名）
 *   args     位置参数（如 grep 的 pattern）
 *   opts     选项对象，如 head -n 5 => { n: '5' }；sort -u => { u: true }
 *   input    上游文本
 *   lines    上游按行切分后的数组（不含末尾空行）
 *   pipe     管道：read() 取上游行、readText() 取上游文本、write(文本|行数组) 写下游
 *   out      等价于 pipe.write
 *   log(msg) 写诊断信息（收集到 result.log，不进入管道）
 *   trailing 上游文本末尾是否带换行
 *
 * 命令可以直接 return 字符串或行数组作为下游输入；
 * 若 return undefined，则以 pipe.write 写入的内容作为输出。
 */
(function (global) {
    'use strict';

    /** 命令表：name -> { name, fn, meta, args } */
    const registry = new Map();

    /**
     * 注册命令
     * @param {string} name
     * @param {(ctx: object) => (string|string[]|void)} fn
     * @param {{usage?: string, desc?: string, valueFlags?: string[], numberFlag?: string}} [meta]
     *        valueFlags 需要取值的短选项（如 -d , -f 1）
     *        numberFlag 把 -5 这类数字选项解析成 opts[numberFlag]（head/tail 用）
     */
    function register(name, fn, meta) {
        if (typeof fn !== 'function') throw new Error('命令实现必须是函数: ' + name);
        registry.set(name, {
            name: name,
            fn: fn,
            meta: meta || {},
            usage: (meta && meta.usage) || name,
            desc: (meta && meta.desc) || ''
        });
        return registry.get(name);
    }

    /** 批量注册：{ name: fn } 或 { name: { fn, meta } } */
    function registerAll(map) {
        Object.keys(map).forEach(name => {
            const item = map[name];
            if (typeof item === 'function') register(name, item);
            else register(name, item.fn, item.meta);
        });
    }

    function get(name) { return registry.get(name) || null; }
    function has(name) { return registry.has(name); }
    function names() { return Array.from(registry.keys()); }

    /** 命令清单（按注册顺序），供 UI 生成帮助 */
    function list() {
        return Array.from(registry.values()).map(c => ({
            name: c.name, usage: c.usage, desc: c.desc
        }));
    }

    // ---------------------------------------------------------------- 词法

    /** Shell 风格分词：支持单/双引号与反斜杠转义 */
    function tokenize(line) {
        const tokens = [];
        let cur = '';
        let hasCur = false;
        let quote = null;

        for (let i = 0; i < line.length; i++) {
            const ch = line[i];

            if (ch === '\\' && i + 1 < line.length) {
                cur += line[++i];
                hasCur = true;
                continue;
            }

            if (quote) {
                if (ch === quote) quote = null;
                else cur += ch;
                continue;
            }

            if (ch === '"' || ch === "'") { quote = ch; hasCur = true; continue; }

            if (ch === ' ' || ch === '\t') {
                if (hasCur) { tokens.push(cur); cur = ''; hasCur = false; }
                continue;
            }

            cur += ch;
            hasCur = true;
        }

        if (quote) throw new Error('引号未闭合');
        if (hasCur) tokens.push(cur);
        return tokens;
    }

    /** 按 | 切分管道（引号与转义中的 | 不切分） */
    function splitPipeline(line) {
        const parts = [];
        let cur = '';
        let quote = null;

        for (let i = 0; i < line.length; i++) {
            const ch = line[i];

            if (ch === '\\' && i + 1 < line.length) {
                cur += ch + line[++i];
                continue;
            }
            if (quote) {
                cur += ch;
                if (ch === quote) quote = null;
                continue;
            }
            if (ch === '"' || ch === "'") { quote = ch; cur += ch; continue; }
            if (ch === '|') { parts.push(cur); cur = ''; continue; }
            cur += ch;
        }

        if (quote) throw new Error('引号未闭合');
        parts.push(cur);

        return parts.map(p => p.trim()).filter(p => p !== '');
    }

    /**
     * 解析参数
     * @param {string[]} argv 不含命令名的参数
     * @param {{valueFlags?: string[], numberFlag?: string}} [options]
     */
    function parseArgs(argv, options) {
        options = options || {};
        const valueFlags = (options.valueFlags || []).slice();
        const numberFlag = options.numberFlag || null;
        // -n5 / -n 5 都要求该字母可带值
        if (numberFlag && valueFlags.indexOf(numberFlag) === -1) valueFlags.push(numberFlag);
        const args = [];
        const opts = Object.create(null);

        for (let i = 0; i < argv.length; i++) {
            const token = argv[i];

            if (token === '--') {
                args.push(...argv.slice(i + 1));
                break;
            }

            if (token.indexOf('--') === 0 && token.length > 2) {
                const body = token.slice(2);
                const eq = body.indexOf('=');
                if (eq !== -1) {
                    opts[body.slice(0, eq)] = body.slice(eq + 1);
                } else if (valueFlags.indexOf(body) !== -1 && i + 1 < argv.length) {
                    opts[body] = argv[++i];
                } else {
                    opts[body] = true;
                }
                continue;
            }

            if (token.length > 1 && token[0] === '-' && !/^-\d/.test(token)) {
                const chars = token.slice(1);
                for (let c = 0; c < chars.length; c++) {
                    const ch = chars[c];
                    if (valueFlags.indexOf(ch) !== -1) {
                        const rest = chars.slice(c + 1);
                        if (rest) opts[ch] = rest;
                        else if (i + 1 < argv.length) opts[ch] = argv[++i];
                        else opts[ch] = true;
                        break;
                    }
                    opts[ch] = true;
                }
                continue;
            }

            if (numberFlag && /^-\d+$/.test(token)) {
                opts[numberFlag] = token.slice(1);
                continue;
            }

            args.push(token);
        }

        return { args: args, opts: opts };
    }

    /** 文本切行；返回行数组与末尾是否带换行 */
    function splitLines(text) {
        const raw = String(text == null ? '' : text);
        if (raw === '') return { lines: [], trailing: false };
        const lines = raw.split('\n');
        if (lines[lines.length - 1] === '') {
            lines.pop();
            return { lines: lines, trailing: true };
        }
        return { lines: lines, trailing: false };
    }

    function toLines(data) {
        if (data == null) return [];
        if (Array.isArray(data)) return data.map(v => String(v));
        return splitLines(String(data)).lines;
    }

    function joinLines(lines, trailing) {
        if (lines.length === 0) return '';
        return lines.join('\n') + (trailing ? '\n' : '');
    }

    // ---------------------------------------------------------------- 执行

    function createContext(cmd, argv, input) {
        const parsed = splitLines(input);
        const state = { written: [], logs: [] };

        const pipe = {
            /** 上游行（副本） */
            read: () => parsed.lines.slice(),
            /** 上游原始文本 */
            readText: () => String(input == null ? '' : input),
            /** 上游行（只读引用） */
            lines: parsed.lines,
            /** 写入下游：接受字符串或行数组 */
            write: (data) => { toLines(data).forEach(l => state.written.push(l)); },
            writeLine: (line) => { state.written.push(String(line)); }
        };

        const flags = parseArgs(argv.slice(1), {
            valueFlags: cmd.meta.valueFlags || [],
            numberFlag: cmd.meta.numberFlag || null
        });

        return {
            name: cmd.name,
            argv: argv,
            args: flags.args,
            opts: flags.opts,
            input: String(input == null ? '' : input),
            lines: parsed.lines,
            trailing: parsed.trailing,
            pipe: pipe,
            out: pipe.write,
            log: (msg) => { state.logs.push(String(msg)); },
            meta: cmd.meta,
            _state: state
        };
    }

    /** 命令返回值 → 下游文本 */
    function finalize(returned, ctx) {
        if (returned !== undefined && returned !== null) {
            if (Array.isArray(returned)) return joinLines(returned.map(String), ctx.trailing && returned.length > 0);
            return String(returned);
        }
        return joinLines(ctx._state.written, ctx.trailing);
    }

    /**
     * 执行一条管道命令
     * @param {string} commandLine 如 'sort -u | head -5'
     * @param {string} input 输入文本
     * @returns {{output: string, error: string, exitCode: number, log: string[], commands: string[]}}
     */
    function run(commandLine, input) {
        const result = { output: '', error: '', exitCode: 0, log: [], commands: [] };
        const line = String(commandLine == null ? '' : commandLine).trim();

        if (!line) {
            result.error = '命令为空';
            result.exitCode = 1;
            return result;
        }

        let segments;
        try {
            segments = splitPipeline(line);
        } catch (e) {
            result.error = e.message;
            result.exitCode = 2;
            return result;
        }

        if (segments.length === 0) {
            result.error = '命令为空';
            result.exitCode = 1;
            return result;
        }

        let current = String(input == null ? '' : input);

        for (const segment of segments) {
            let argv;
            try {
                argv = tokenize(segment);
            } catch (e) {
                result.error = e.message;
                result.exitCode = 2;
                result.output = '';
                return result;
            }

            const name = argv[0];
            const cmd = registry.get(name);
            if (!cmd) {
                result.error = '未知命令: ' + name + '（可用: ' + names().join(', ') + '）';
                result.exitCode = 127;
                result.output = '';
                return result;
            }

            const ctx = createContext(cmd, argv, current);
            let returned;
            try {
                returned = cmd.fn(ctx);
            } catch (e) {
                result.error = name + ': ' + e.message;
                result.exitCode = 1;
                result.output = '';
                result.log = result.log.concat(ctx._state.logs);
                return result;
            }

            result.log = result.log.concat(ctx._state.logs);
            result.commands.push(name);
            current = finalize(returned, ctx);
        }

        result.output = current;
        return result;
    }

    const api = {
        register: register,
        registerAll: registerAll,
        get: get,
        has: has,
        names: names,
        list: list,
        run: run,
        tokenize: tokenize,
        splitPipeline: splitPipeline,
        parseArgs: parseArgs,
        splitLines: splitLines
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
        // Node 下自动装载内置命令，保持 require('./text-shell.js') 开箱可用
        require('./text-shell-commands.js').register(api);
    }
    if (global) global.TextShell = api;
})(typeof globalThis !== 'undefined' ? globalThis : (typeof window !== 'undefined' ? window : this));
