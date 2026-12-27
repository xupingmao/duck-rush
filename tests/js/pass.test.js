/**
 * pass.js 纯逻辑单元测试与页面/菜单契约校验（仅依赖标准库）
 * 运行: node tests/js/pass.test.js
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const WEB_TOOLS = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools');
const PassApp = require(path.resolve(WEB_TOOLS, 'js/pass.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('pass.test.js');

test('encodeKey produces UTF-8 base64 for X-Duck-Vault-Key', () => {
    assert.strictEqual(PassApp.encodeKey('secret123'), Buffer.from('secret123').toString('base64'));
    assert.strictEqual(PassApp.encodeKey('中文口令!'), Buffer.from('中文口令!', 'utf-8').toString('base64'));
    assert.strictEqual(PassApp.encodeKey(''), '');
    assert.strictEqual(Buffer.from(PassApp.encodeKey('你好🔐'), 'base64').toString('utf-8'), '你好🔐');
});

test('parseState reads id/q/tag/sort/view and normalizes invalid values', () => {
    assert.deepStrictEqual(
        PassApp.parseState('?id=3&q=github&tag=dev&sort=usage&view=stats'),
        { id: 3, q: 'github', tag: 'dev', sort: 'usage', view: 'stats' });
    assert.deepStrictEqual(
        PassApp.parseState('?id=-5&sort=hack&view=unknown'),
        { id: 0, q: '', tag: '', sort: 'site', view: 'items' });
    assert.deepStrictEqual(PassApp.parseState(''),
        { id: 0, q: '', tag: '', sort: 'site', view: 'items' });
});

test('buildQuery omits defaults and round-trips with parseState', () => {
    assert.strictEqual(PassApp.buildQuery({ id: 0, q: '', tag: '', sort: 'site', view: 'items' }), '');
    const state = { id: 7, q: '中文 站', tag: '工作', sort: 'last_access', view: 'stats' };
    assert.deepStrictEqual(PassApp.parseState('?' + PassApp.buildQuery(state)), state);
});

test('parseTags splits on Chinese/English commas, trims, deduplicates and clamps', () => {
    assert.deepStrictEqual(PassApp.parseTags(' 工作, 开发,,工作，dev '), ['工作', '开发', 'dev']);
    assert.deepStrictEqual(PassApp.parseTags(''), []);
    assert.strictEqual(PassApp.parseTags(Array.from({ length: 30 }, (_, i) => 't' + i).join(',')).length,
        PassApp.MAX_TAGS);
});

test('escapeHtml protects rendering of special characters', () => {
    assert.strictEqual(PassApp.escapeHtml('<a href="x">&\'</a>'),
        '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
    assert.strictEqual(PassApp.escapeHtml(null), '');
    assert.strictEqual(PassApp.escapeHtml(0), '0');
});

test('formatTime formats epoch or returns dash for empty', () => {
    assert.strictEqual(PassApp.formatTime(0), '-');
    assert.strictEqual(PassApp.formatTime(''), '-');
    assert.match(PassApp.formatTime(Date.UTC(2024, 0, 2, 3, 4, 5) / 1000), /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/);
    assert.ok(PassApp.formatTime(Date.UTC(2024, 0, 2, 3, 4, 5) / 1000).startsWith('2024-'));
});

test('summarizeStats and barWidth derive UI data from access stats', () => {
    const cards = PassApp.summarizeStats({
        total_items: 2, total_access: 5, last_7_days: 3, last_30_days: 4, never_accessed: 1
    });
    assert.deepStrictEqual(cards.map(c => c.value), [2, 5, 3, 4, 1]);
    assert.deepStrictEqual(PassApp.summarizeStats(null).map(c => c.value), [0, 0, 0, 0, 0]);
    assert.strictEqual(PassApp.barWidth(5, 10), 50);
    assert.strictEqual(PassApp.barWidth(0, 10), 0);
    assert.strictEqual(PassApp.barWidth(1, 1000), 2);
    assert.strictEqual(PassApp.barWidth(20, 10), 100);
    assert.strictEqual(PassApp.barWidth(5, 0), 0);
});

test('page assets, menu registration and UI conventions', () => {
    const pagePath = path.resolve(WEB_TOOLS, 'pages/pass.html');
    const html = fs.readFileSync(pagePath, 'utf8');
    const assetRe = /(?:src|href)="([^"]+)"/g;
    let match;
    while ((match = assetRe.exec(html)) !== null) {
        const asset = match[1].split('?')[0];
        if (/^https?:|^data:/.test(asset)) { continue; }
        assert.ok(fs.existsSync(path.resolve(path.dirname(pagePath), asset)), 'missing asset ' + asset);
    }
    const menu = fs.readFileSync(path.resolve(WEB_TOOLS, 'js/index.config.js'), 'utf8');
    assert.ok(menu.includes('id: \'pass-manager\''));
    assert.ok(menu.includes('pages/pass.html'));
    const js = fs.readFileSync(path.resolve(WEB_TOOLS, 'js/pass.js'), 'utf8');
    const css = fs.readFileSync(path.resolve(WEB_TOOLS, 'css/pass.css'), 'utf8');
    assert.ok(css.includes('--pass-accent:') && css.includes(':root[data-theme="dark"]'));
    assert.ok(js.includes('pass_api.py') && js.includes('X-Duck-Vault-Key') && js.includes('sessionStorage'));
    assert.ok(js.includes("action: 'reveal'") && js.includes('history.replaceState'));
    for (const forbidden of ['window.alert(', 'window.confirm(', 'window.prompt(']) {
        assert.ok(!js.includes(forbidden), 'should not use ' + forbidden);
    }
    assert.ok(html.includes('role="dialog"') && html.includes('aria-modal="true"'));
    assert.ok(html.includes('id="inpRegistered"') && html.includes('id="inpTags"') && html.includes('id="inpNote"'));
});

console.log('  ' + passed + ' tests passed');
