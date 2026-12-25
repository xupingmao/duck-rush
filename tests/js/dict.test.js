/**
 * dict.js 纯逻辑单元测试（仅依赖标准库）
 * 运行: node tests/js/dict.test.js
 */
const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const DictApp = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/dict.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('dict.test.js');

test('parseState reads key/q/mode and normalizes mode', () => {
    assert.deepStrictEqual(DictApp.parseState('?key=foo%20bar&q=pkg&mode=regex'),
        { key: 'foo bar', q: 'pkg', mode: 'regex' });
    assert.deepStrictEqual(DictApp.parseState('?mode=invalid'),
        { key: '', q: '', mode: 'auto' });
    assert.deepStrictEqual(DictApp.parseState(''),
        { key: '', q: '', mode: 'auto' });
});

test('buildQuery omits empty values and round-trips with parseState', () => {
    assert.strictEqual(DictApp.buildQuery({ key: '', q: '', mode: 'auto' }), '');
    const state = { key: '中文 key', q: '^pkg', mode: 'regex' };
    const query = DictApp.buildQuery(state);
    assert.deepStrictEqual(DictApp.parseState('?' + query), state);
    assert.strictEqual(DictApp.buildQuery({ key: '', q: 'a', mode: 'auto' }), 'q=a');
});

test('filterItems supports auto/regex/contains modes', () => {
    const items = [
        { key: 'zeta', values: ['1'] },
        { key: 'pkg-status', values: ['ok'] },
        { key: 'pkg', values: ['a', 'b'] }
    ];
    assert.deepStrictEqual(DictApp.filterItems(items, '').map(x => x.key),
        ['pkg', 'pkg-status', 'zeta']);
    assert.deepStrictEqual(DictApp.filterItems(items, '^pkg', 'regex').map(x => x.key),
        ['pkg', 'pkg-status']);
    assert.deepStrictEqual(DictApp.filterItems(items, 'pkg-', 'contains').map(x => x.key),
        ['pkg-status']);
    assert.deepStrictEqual(DictApp.filterItems(items, '[', 'auto'), []);
    const withBracket = items.concat([{ key: 'a[b', values: ['x'] }]);
    assert.deepStrictEqual(DictApp.filterItems(withBracket, '[', 'auto').map(x => x.key),
        ['a[b']);
    assert.deepStrictEqual(DictApp.filterItems(items, '[', 'regex'), []);
});

test('escapeHtml protects key and value rendering', () => {
    assert.strictEqual(DictApp.escapeHtml('<a href="x">&\'</a>'),
        '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
    assert.strictEqual(DictApp.escapeHtml(null), '');
});

test('splitValues splits lines and ignores blank lines', () => {
    assert.deepStrictEqual(DictApp.splitValues('one\r\ntwo\n\nthree\n'),
        ['one', 'two', 'three']);
    assert.deepStrictEqual(DictApp.splitValues(''), []);
});

console.log('  ' + passed + ' passed');
