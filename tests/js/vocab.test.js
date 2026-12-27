/**
 * vocab.js 纯逻辑单元测试与页面/菜单契约校验（仅依赖标准库）
 * 运行: node tests/js/vocab.test.js
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const WEB_TOOLS = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools');
const VocabApp = require(path.resolve(WEB_TOOLS, 'js/vocab.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('vocab.test.js');

test('parseState reads id/q/tag/unmastered and normalizes invalid id', () => {
    assert.deepStrictEqual(VocabApp.parseState('?id=3&q=hello&tag=greet&unmastered=1'),
        { id: 3, q: 'hello', tag: 'greet', unmastered: true });
    assert.deepStrictEqual(VocabApp.parseState('?id=abc&unmastered=true'),
        { id: 0, q: '', tag: '', unmastered: true });
    assert.deepStrictEqual(VocabApp.parseState(''),
        { id: 0, q: '', tag: '', unmastered: false });
});

test('buildQuery omits empty values and round-trips with parseState', () => {
    assert.strictEqual(VocabApp.buildQuery({ id: 0, q: '', tag: '', unmastered: false }), '');
    const state = { id: 7, q: '中文 词', tag: 'greet', unmastered: true };
    assert.deepStrictEqual(VocabApp.parseState('?' + VocabApp.buildQuery(state)), state);
});

test('parseTags splits on Chinese/English commas, trims and deduplicates', () => {
    assert.deepStrictEqual(VocabApp.parseTags(' greet, verb,,greet，n. '), ['greet', 'verb', 'n.']);
    assert.deepStrictEqual(VocabApp.parseTags(''), []);
    assert.strictEqual(VocabApp.parseTags(Array.from({ length: 30 }, (_, i) => 't' + i).join(',')).length,
        VocabApp.MAX_TAGS);
});

test('filterItems matches backend search semantics', () => {
    const items = [
        { id: 1, word: 'hello', meaning: '你好', example: '', note: '', tags: ['greet'], mastered: false },
        { id: 2, word: 'shell', meaning: '外壳', example: '', note: '与 hello 区分', tags: ['cli'], mastered: true },
        { id: 3, word: 'HELLO', meaning: '你好（大写）', example: '', note: '', tags: ['greet'], mastered: false }
    ];
    assert.deepStrictEqual(VocabApp.filterItems(items, '').map(x => x.id), [1, 2, 3]);
    assert.deepStrictEqual(VocabApp.filterItems(items, '区分').map(x => x.id), [2]);
    assert.deepStrictEqual(VocabApp.filterItems(items, '', 'greet').map(x => x.id), [1, 3]);
    assert.deepStrictEqual(VocabApp.filterItems(items, '', '', true).map(x => x.id), [1, 3]);
    assert.deepStrictEqual(VocabApp.filterItems(items, 'hello', 'greet', true).map(x => x.id), [1, 3]);
});

test('escapeHtml protects rendering of special characters', () => {
    assert.strictEqual(VocabApp.escapeHtml('<a href="x">&\'</a>'),
        '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
    assert.strictEqual(VocabApp.escapeHtml(null), '');
});

test('shuffleItems keeps all items without mutating input', () => {
    const items = [{ id: 1 }, { id: 2 }, { id: 3 }, { id: 4 }];
    const shuffled = VocabApp.shuffleItems(items, () => 0.25);
    assert.deepStrictEqual(items.map(x => x.id), [1, 2, 3, 4]);
    assert.deepStrictEqual(shuffled.map(x => x.id).sort(), [1, 2, 3, 4]);
});

test('vocab page wires up the API and reusable Topbar component', () => {
    const html = fs.readFileSync(path.resolve(WEB_TOOLS, 'pages/vocab.html'), 'utf8');
    assert.ok(html.includes('../css/topbar.css'));
    assert.ok(html.includes('../css/vocab.css'));
    assert.ok(html.includes('../js/cgi-api.js'));
    assert.ok(html.includes('../js/components/topbar.js'));
    assert.ok(html.includes('../js/vocab.js'));
    assert.ok(html.includes('id="vocabTopbar"'));
    const js = fs.readFileSync(path.resolve(WEB_TOOLS, 'js/vocab.js'), 'utf8');
    assert.ok(js.includes('vocab_api.py'));
    assert.ok(js.includes('history.replaceState'));
    assert.ok(!js.includes('window.alert('));
    assert.ok(!js.includes('window.confirm('));
    assert.ok(!js.includes('window.prompt('));
});

test('index.config registers vocab as a tab inside dict menu', () => {
    const cfgSrc = fs.readFileSync(path.resolve(WEB_TOOLS, 'js/index.config.js'), 'utf8');
    const ctx = {};
    vm.runInNewContext(cfgSrc + '\n;globalThis.__menu = menuConfig;', ctx);
    const dict = ctx.__menu.find(item => item.id === 'dict');
    assert.ok(dict, 'dict menu missing');
    assert.ok(Array.isArray(dict.tabs) && dict.tabs.length === 2, 'dict must have 2 tabs');
    assert.strictEqual(dict.tabs[0].url, 'pages/dict.html');
    assert.strictEqual(dict.tabs[1].url, 'pages/vocab.html');
    assert.strictEqual(dict.tabs[1].name, '生词本');
});

console.log('  ' + passed + ' passed');
