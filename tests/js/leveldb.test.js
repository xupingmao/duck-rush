/**
 * leveldb.test.js — LevelDB 浏览器纯逻辑单元测试与页面/菜单契约校验
 * 运行: node tests/js/leveldb.test.js
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const WEB_TOOLS = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools');
const Core = require(path.resolve(WEB_TOOLS, 'js/leveldb.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('leveldb.test.js');

test('parseState reads path/filters/pagination/encoding and normalizes invalid values', () => {
    assert.deepStrictEqual(Core.parseState('?path=C%3A%2Fdata%2Fdb&prefix=user%3A&key_regex=%5Euser&value_regex=ok&offset=50&limit=20&encoding=hex'), {
        path: 'C:/data/db', prefix: 'user:', key_regex: '^user', value_regex: 'ok',
        offset: 50, limit: 20, encoding: 'hex'
    });
    assert.deepStrictEqual(Core.parseState('?offset=-5&limit=9999&encoding=bad'), {
        path: '', prefix: '', key_regex: '', value_regex: '',
        offset: 0, limit: Core.MAX_LIMIT, encoding: 'utf-8'
    });
});

test('buildStateQuery omits defaults and round-trips with parseState', () => {
    assert.strictEqual(Core.buildStateQuery({ path: '', encoding: 'utf-8', limit: 50, offset: 0 }), '');
    const state = {
        path: 'C:/workspace/leveldb', prefix: 'user:', key_regex: '^u',
        value_regex: 'hello', offset: 50, limit: 20, encoding: 'hex'
    };
    assert.deepStrictEqual(Core.parseState('?' + Core.buildStateQuery(state)), state);
});

test('buildListQuery and buildPayload include required fields', () => {
    const state = Core.parseState('?path=%2Ftmp%2Fdb&prefix=u&key_regex=%5Eu&offset=20&limit=10&encoding=hex');
    assert.deepStrictEqual(Core.buildListQuery(state), {
        action: 'list', path: '/tmp/db', encoding: 'hex', prefix: 'u',
        key_regex: '^u', offset: 20, limit: 10
    });
    assert.deepStrictEqual(Core.buildPayload('put', '/tmp/db', { key: 'k', value: 'v' }), {
        action: 'put', path: '/tmp/db', key: 'k', value: 'v', encoding: 'utf-8'
    });
    assert.deepStrictEqual(Core.buildPayload('delete', '/tmp/db', { encoding: 'hex' }), {
        action: 'delete', path: '/tmp/db', encoding: 'hex'
    });
});

test('formatBytes handles B/KB/MB', () => {
    assert.strictEqual(Core.formatBytes(0), '0 B');
    assert.strictEqual(Core.formatBytes(512), '512 B');
    assert.strictEqual(Core.formatBytes(2048), '2.0 KB');
    assert.strictEqual(Core.formatBytes(2 * 1024 * 1024), '2.00 MB');
});

test('previewValue flattens whitespace and marks binary values', () => {
    assert.strictEqual(Core.previewValue({ value: 'a\nb\tc', binary: false }, 20), 'a\\nb\\tc');
    assert.strictEqual(Core.previewValue({ value: 'abcdef', binary: true }, 3), '[HEX] abc…');
    assert.strictEqual(Core.previewValue({ value: 'x'.repeat(10), binary: false }, 5), 'xxxxx…');
});

test('textToHex and hexToText round-trip UTF-8 and reject invalid hex', () => {
    assert.strictEqual(Core.textToHex('你好'), 'e4bda0e5a5bd');
    assert.strictEqual(Core.hexToText('e4bda0e5a5bd'), '你好');
    assert.strictEqual(Core.hexToText('fffe'), null);
    assert.strictEqual(Core.hexToText('abc'), null);
    assert.strictEqual(Core.hexToText('00 FF 10'), null);
});

test('escapeHtml protects markup', () => {
    assert.strictEqual(Core.escapeHtml('<a href="x">&\'</a>'),
        '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
});

test('page assets, menu registration and dialog conventions', () => {
    const html = fs.readFileSync(path.resolve(WEB_TOOLS, 'pages/leveldb.html'), 'utf8');
    const assets = [];
    const re = /(?:src|href)="([^"]+)"/g;
    let m;
    while ((m = re.exec(html)) !== null) {
        if (!['http:', 'https:', 'data:'].some(prefix => m[1].startsWith(prefix))) {
            assets.push(m[1].split('?')[0]);
        }
    }
    assert.ok(assets.length > 0);
    assets.forEach(asset => {
        assert.ok(fs.existsSync(path.resolve(WEB_TOOLS, 'pages', asset)), 'missing asset: ' + asset);
    });
    assert.ok(html.includes('role="dialog"') && html.includes('aria-modal="true"'));

    const css = fs.readFileSync(path.resolve(WEB_TOOLS, 'css/leveldb.css'), 'utf8');
    assert.ok(css.includes('--ldb-accent:') && css.includes(':root[data-theme="dark"]'));

    const js = fs.readFileSync(path.resolve(WEB_TOOLS, 'js/leveldb.js'), 'utf8');
    assert.ok(js.includes('leveldb_api.py') && js.includes('history.replaceState'));
    for (const forbidden of ['window.alert(', 'window.confirm(', 'window.prompt(']) {
        assert.ok(!js.includes(forbidden), 'forbidden native dialog: ' + forbidden);
    }

    const menu = fs.readFileSync(path.resolve(WEB_TOOLS, 'js/index.config.js'), 'utf8');
    assert.ok(menu.includes('id: "leveldb"') && menu.includes('pages/leveldb.html'));
});

console.log('passed: ' + passed);
