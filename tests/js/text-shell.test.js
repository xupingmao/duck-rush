/**
 * text-shell.js 单元测试（仅依赖标准库）
 * 运行: node tests/js/text-shell.test.js
 */

const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const HERE = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js');
const TextShell = require(path.resolve(HERE, 'text-shell.js'));

let passed = 0, failed = 0;
const errors = [];

function assert(cond, msg) {
    if (cond) { passed++; }
    else { failed++; errors.push(msg); console.log('  FAIL:', msg); }
}

function eq(name, got, expected) {
    const g = JSON.stringify(got), e = JSON.stringify(expected);
    assert(g === e, name + ' => ' + g + ' (expected ' + e + ')');
}

/** 跑一条命令，返回 output */
function sh(cmd, input) {
    const r = TextShell.run(cmd, input);
    if (r.error) throw new Error('意外错误: ' + r.error);
    return r.output;
}

const INPUT = 'banana\napple\ncherry\napple\n';

console.log('=== 分词与管道切分 ===');
eq('单引号保留空格', TextShell.tokenize("grep 'a b'"), ['grep', 'a b']);
eq('双引号内的管道符不切分', TextShell.splitPipeline("sed 's/a|b/c/g' | sort"), ["sed 's/a|b/c/g'", 'sort']);
eq('多个管道', TextShell.splitPipeline('sort -u | head -5 | tail -1'), ['sort -u', 'head -5', 'tail -1']);
eq('转义空格', TextShell.tokenize('grep a\\ b'), ['grep', 'a b']);

console.log('\n=== 参数解析 ===');
eq('短选项合并', TextShell.parseArgs(['-ur']).opts, { u: true, r: true });
eq('带值选项 -n5', TextShell.parseArgs(['-n5'], { numberFlag: 'n' }).opts, { n: '5' });
eq('带值选项 -n 5', TextShell.parseArgs(['-n', '5'], { numberFlag: 'n' }).opts, { n: '5' });
eq('纯数字选项 -5', TextShell.parseArgs(['-5'], { numberFlag: 'n' }).opts, { n: '5' });
eq('valueFlags -d,', TextShell.parseArgs(['-d', ','], { valueFlags: ['d'] }).opts, { d: ',' });
eq('位置参数在 args', TextShell.parseArgs(['foo', '-v']).args, ['foo']);

console.log('\n=== 管道串联 ===');
// 上游文本末尾带换行时，结果也保留末尾换行
eq('sort -u | head -2', sh('sort -u | head -2', INPUT), 'apple\nbanana\n');
eq('grep apple | wc -l', sh('grep apple | wc -l', INPUT), '2\n');
eq('三段管道', sh('sort | uniq | head -1', INPUT), 'apple\n');
eq('管道间共享上游', sh('cat | rev', 'ab\n'), 'ba\n');

console.log('\n=== sort / uniq ===');
eq('sort', sh('sort', 'b\na\nc\n'), 'a\nb\nc\n');
eq('sort -u', sh('sort -u', INPUT), 'apple\nbanana\ncherry\n');
eq('sort -n', sh('sort -n', '10\n9\n2\n'), '2\n9\n10\n');
eq('sort -r', sh('sort -r', 'a\nb\n'), 'b\na\n');
eq('sort -f', sh('sort -f', 'B\na\n'), 'a\nB\n');
eq('uniq 去连续重复', sh('uniq', 'a\na\nb\n'), 'a\nb\n');
eq('uniq -c 计数', sh('uniq -c', 'a\na\nb\n'), '      2 a\n      1 b\n');
eq('uniq -d 仅重复', sh('uniq -d', 'a\na\nb\n'), 'a\n');

console.log('\n=== head / tail / grep ===');
eq('head 默认 10', sh('head', '1\n2\n3\n'), '1\n2\n3\n');
eq('head -2', sh('head -2', '1\n2\n3\n'), '1\n2\n');
eq('head -n 2', sh('head -n 2', '1\n2\n3\n'), '1\n2\n');
eq('tail -2', sh('tail -2', '1\n2\n3\n'), '2\n3\n');
eq('grep 命中', sh('grep app', INPUT), 'apple\napple\n');
eq('grep -v 反选', sh('grep -v app', INPUT), 'banana\ncherry\n');
eq('grep -i 忽略大小写', sh('grep -i APPLE', INPUT), 'apple\napple\n');
eq('grep -c 计数', sh('grep -c apple', INPUT), '2\n');
eq('grep -n 行号', sh('grep -n cherry', INPUT), '3:cherry\n');
eq('grep 正则', sh('grep ^a', INPUT), 'apple\napple\n');

console.log('\n=== sed / awk / cut / tr ===');
eq("sed s///g", sh("sed 's/a/X/g'", 'banana\n'), 'bXnXnX\n');
eq("sed 只替换首个", sh("sed 's/a/X/'", 'banana\n'), 'bXnana\n');
eq("sed 其他分隔符", sh("sed 's#a#X#g'", 'banana\n'), 'bXnXnX\n');
eq("sed /模式/d 删除", sh("sed '/app/d'", INPUT), 'banana\ncherry\n');
eq("sed 捕获组", sh("sed 's/(a)(p)/[$2$1]/g'", 'apple\n'), '[pa]ple\n');
eq("awk $1", sh("awk '{print $1}'", 'a 1\nb 2\n'), 'a\nb\n');
eq("awk $2", sh("awk '{print $2}'", 'a 1\nb 2\n'), '1\n2\n');
eq("awk $0", sh("awk '{print $0}'", 'a 1\n'), 'a 1\n');
eq("awk 多字段", sh("awk '{print $1, $2}'", 'a 1\n'), 'a 1\n');
eq("awk NR", sh("awk '{print NR}'", 'a\nb\n'), '1\n2\n');
eq("awk NF", sh("awk '{print NF}'", 'a b c\n'), '3\n');
eq("awk 拼接字符串", sh("awk '{print $1 \"-\" $2}'", 'a 1\n'), 'a-1\n');
eq('cut -d -f', sh('cut -d , -f 2', 'a,b,c\n'), 'b\n');
eq('cut -f 范围', sh('cut -d , -f 1-2', 'a,b,c\n'), 'a,b\n');
eq('tr 大小写', sh('tr a-z A-Z', 'abc\n'), 'ABC\n');
eq('tr -d 删除', sh('tr -d a', 'banana\n'), 'bnn\n');

console.log('\n=== 其它内置命令 ===');
eq('wc 默认', sh('wc', 'a b\nc\n'), '2 3 6\n');
eq('wc -l', sh('wc -l', 'a\nb\n'), '2\n');
eq('wc -w', sh('wc -w', 'a b\nc\n'), '3\n');
eq('cat -n', sh('cat -n', 'a\nb\n'), '1\ta\n2\tb\n');
eq('nl', sh('nl', 'a\n'), '     1\ta\n');
eq('tac 反序', sh('tac', 'a\nb\n'), 'b\na\n');
eq('rev 反转', sh('rev', 'abc\n'), 'cba\n');
eq('trim', sh('trim', '  a  \n'), 'a\n');
eq('echo 忽略输入', sh('echo hello', 'x\n'), 'hello\n');
eq('末尾无换行时保持', sh('sort', 'b\na'), 'a\nb');

console.log('\n=== split / join（参考 Python str.split / str.join）===');
eq('split 默认按空白切分', sh('split', '  a   b\tc  \n'), 'a\nb\nc\n');
eq('split 连续空白合并', sh('split', '1   2\n'), '1\n2\n');
eq('split 空行不产出字段', sh('split', 'a\n\n  \nb\n'), 'a\nb\n');
eq('split -d 字面分隔符', sh('split -d ,', 'a,b,c\n'), 'a\nb\nc\n');
eq('split -d 保留空字段', sh('split -d ,', 'a,,b,\n'), 'a\n\nb\n\n');
eq('split -d 空格不合并', sh("split -d ' '", 'a  b\n'), 'a\n\nb\n');
eq('split -d 转义制表符', sh("split -d '\\\\t'", 'a\tb\n'), 'a\nb\n');
eq('split -m 限制切分次数', sh('split -d , -m 1', 'a,b,c\n'), 'a\nb,c\n');
eq('split 空白模式 -m', sh('split -m 1', '  1   2  3 \n'), '1\n2  3 \n');
eq('split -m 0 不切分', sh('split -d , -m 0', 'a,b,c\n'), 'a,b,c\n');
eq('join 默认空格', sh('join', 'a\nb\nc\n'), 'a b c\n');
eq('join -d 逗号', sh('join -d ,', 'a\nb\nc\n'), 'a,b,c\n');
eq("join -d '' 直接拼接", sh("join -d ''", 'a\nb\n'), 'ab\n');
eq('join 保持末尾无换行', sh('join -d ,', 'a\nb'), 'a,b');
eq('join 空输入', sh('join', ''), '');
eq('split / join 往返', sh('split -d , | join -d ,', 'a,b,c\n'), 'a,b,c\n');
eq('空白 split / join 往返', sh('split | join', '  a   b  c \n'), 'a b c\n');
eq('split 空分隔符报错', TextShell.run("split -d ''", 'a\n').error.indexOf('empty separator') !== -1, true);
eq('split 非法 maxsplit 报错', TextShell.run('split -m x', 'a\n').error.indexOf('maxsplit') !== -1, true);
eq('split 位置参数 sep', sh('split ,', 'a,b,c\n'), 'a\nb\nc\n');
eq('split 位置参数保留空字段', sh('split ,', 'a,,b,\n'), 'a\n\nb\n\n');
eq("split 位置参数转义制表符", sh("split '\\\\t'", 'a\tb\n'), 'a\nb\n');
eq('split 位置参数与 -m', sh('split , -m 1', 'a,b,c\n'), 'a\nb,c\n');
eq('join 位置参数 sep', sh('join ,', 'a\nb\nc\n'), 'a,b,c\n');
eq("join 位置参数 '' 直接拼接", sh("join ''", 'a\nb\n'), 'ab\n');
eq('join 位置参数保持末尾无换行', sh('join ,', 'a\nb'), 'a,b');
eq('位置参数 sep 往返', sh('split , | join ,', 'a,b,c\n'), 'a,b,c\n');
eq('sep 转义往返', sh("split '\\\\t' | join '\\\\t'", 'a\tb\n'), 'a\tb\n');
eq('split 空分隔符报错', TextShell.run("split ''", 'a\n').error.indexOf('empty separator') !== -1, true);

console.log('\n=== sum / avg ===');
eq('sum 整数', sh('sum', '1\n2\n3\n'), '6\n');
eq('sum 小数与浮点误差', sh('sum', '0.1\n0.2\n'), '0.3\n');
eq('sum 空白分隔的多个数字', sh('sum', '1 2 3\n4 5\n'), '15\n');
eq('sum 空输入为 0', sh('sum', ''), '0\n');
eq('sum 负数', sh('sum', '-5\n3\n'), '-2\n');
eq('sum 遇到非数字报错', TextShell.run('sum', '1\nabc\n').error.indexOf('非数字: abc') !== -1, true);
eq('sum -i 忽略非数字', sh('sum -i', 'name\n1\nabc\n2\n'), '3\n');
eq('avg 整数', sh('avg', '1\n2\n3\n'), '2\n');
eq('avg 小数', sh('avg', '1\n2\n'), '1.5\n');
eq('avg 循环小数', sh('avg', '1\n1\n2\n'), '1.33333333333\n');
eq('avg 忽略空行', sh('avg', '2\n\n4\n'), '3\n');
eq('avg -i 忽略表头', sh('avg -i', 'score\n10\n20\n'), '15\n');
eq('avg 空输入报错', TextShell.run('avg', '').error.indexOf('没有可统计的数字') !== -1, true);
eq('管道串联 split | sum', sh('awk \'{print $2}\' | sum', 'a 10\nb 20\n'), '30\n');
eq('管道串联 split | avg', sh('split -d , | avg', '10,20,30\n'), '20\n');

console.log('\n=== random ===');
const rDefault = sh('random', 'ignored\n');
eq('random 默认生成 1 行', rDefault.split('\n').length, 2);
eq('random 默认 8 位字母+数字', /^[A-Za-z0-9]{8}\n$/.test(rDefault), true);
const rBatch = sh('random 5 6', '').trim().split('\n');
eq('random 批量数量', rBatch.length, 5);
eq('random 指定长度', rBatch.every(s => /^[A-Za-z0-9]{6}$/.test(s)), true);
const rDigits = sh('random -d 10 4', '').trim().split('\n');
eq('random -d 批量数量', rDigits.length, 10);
eq('random -d 纯数字', rDigits.every(s => /^\d{4}$/.test(s)), true);
eq('random --digit 纯数字', /^\d{6}\n$/.test(sh('random --digit 1 6', '')), true);
eq('random -d 默认长度', /^\d{8}\n$/.test(sh('random -d', '')), true);
eq('random 忽略上游输入', sh('random 2 3', 'a\nb\nc\n').trim().split('\n').length, 2);
eq('random 参与管道计数', sh('random 7 4 | wc -l', ''), '7\n');
eq('random -d 参与管道求和', Number(sh('random -d 5 3 | sum', '')) > 0, true);
eq('random 两次生成不同', sh('random 1 16', '') !== sh('random 1 16', ''), true);
eq('random 非法数量报错', TextShell.run('random abc', '').error.indexOf('数量必须是正整数') !== -1, true);
eq('random 数量为 0 报错', TextShell.run('random 0', '').error.indexOf('数量需在') !== -1, true);
eq('random 长度超出上限报错', TextShell.run('random 1 2000', '').error.indexOf('长度需在') !== -1, true);

console.log('\n=== ctx 与管道 API ===');
TextShell.register('upper', function (ctx) {
    ctx.pipe.write(ctx.lines.map(l => l.toUpperCase()));
}, { usage: 'upper', desc: '转大写' });

TextShell.register('count', function (ctx) {
    return String(ctx.pipe.read().length) + '\n';
}, { usage: 'count', desc: '统计行数' });

eq('自定义命令参与管道', sh('upper | head -1', 'a\nb\n'), 'A\n');
eq('ctx.pipe.read 可用', sh('count', 'a\nb\n'), '2\n');
eq('注册后出现在命令表', TextShell.names().indexOf('upper') !== -1, true);
eq('命令清单含用法', TextShell.list().some(c => c.usage === 'upper'), true);

// log 不进入管道
TextShell.register('noisy', function (ctx) {
    ctx.log('诊断信息');
    ctx.pipe.write(ctx.lines);
});
const noisy = TextShell.run('noisy', 'a\n');
eq('log 不污染输出', noisy.output, 'a\n');
eq('log 单独收集', noisy.log, ['诊断信息']);

console.log('\n=== 错误处理 ===');
const unknown = TextShell.run('nope', 'a\n');
eq('未知命令 exitCode', unknown.exitCode, 127);
eq('未知命令有提示', unknown.error.indexOf('未知命令') === 0, true);
eq('未知命令清空输出', unknown.output, '');
const bad = TextShell.run('grep', 'a\n');
eq('缺少参数 exitCode', bad.exitCode, 1);
eq('缺少参数有提示', bad.error.indexOf('grep:') === 0, true);
const empty = TextShell.run('   ', 'a\n');
eq('空命令 exitCode', empty.exitCode, 1);
const unclosed = TextShell.run("grep 'a", 'a\n');
eq('引号未闭合 exitCode', unclosed.exitCode, 2);
eq('执行到的命令被记录', sh('sort -u | head -1', INPUT) !== undefined &&
    TextShell.run('sort | head', INPUT).commands, ['sort', 'head']);

console.log('\n=== 引擎与命令模块分离 ===');
const fs = require('fs');
const Commands = require(path.resolve(HERE, 'text-shell-commands.js'));
eq('命令模块导出 register', typeof Commands.register, 'function');

const stub = { registerAll(map) { this.registered = map; } };
Commands.register(stub);
const builtinNames = Object.keys(stub.registered);
eq('内置命令数量', builtinNames.length, 21);
eq('内置命令顺序与引擎一致', builtinNames, TextShell.names().slice(0, builtinNames.length));

const html = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/pages/text/text-shell.html'), 'utf8');
const engineIdx = html.indexOf('js/text-shell.js');
const commandsIdx = html.indexOf('js/text-shell-commands.js');
eq('页面引入命令模块', commandsIdx !== -1, true);
eq('页面先引引擎再引命令', engineIdx !== -1 && engineIdx < commandsIdx, true);

const vm = require('vm');
const engineSource = fs.readFileSync(path.resolve(HERE, 'text-shell.js'), 'utf8');
const sandbox = {};
vm.runInNewContext(engineSource, sandbox);
eq('仅加载引擎脚本时命令表为空', sandbox.TextShell.names(), []);
Commands.register(sandbox.TextShell);
eq('显式注册后命令可用', sandbox.TextShell.run('split -d , | sum', '1,2,3\n').output, '6\n');

console.log('\n---------------------------------');
console.log(`passed: ${passed}, failed: ${failed}`);
if (failed > 0) {
    console.log('failed cases:');
    errors.forEach(e => console.log('  - ' + e));
    process.exit(1);
}
