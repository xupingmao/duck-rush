/**
 * uuid.js 纯逻辑单元测试（仅依赖标准库）
 * 运行: node tests/js/uuid.test.js
 */
const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const UuidApp = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/uuid.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('uuid.test.js');

test('normalizeOptions clamps count and normalizes enums', () => {
    const opts = UuidApp.normalizeOptions({
        version: '7', format: 'URN', count: '99999', namespace: 'DNS',
        name: 'a'.repeat(5000), node: ' 00:1a:2b:3c:4d:5e '
    });
    assert.strictEqual(opts.version, 7);
    assert.strictEqual(opts.format, 'urn');
    assert.strictEqual(opts.count, 1000);
    assert.strictEqual(opts.namespace, 'dns');
    assert.strictEqual(opts.name.length, 4096);
    assert.strictEqual(opts.node, '00:1a:2b:3c:4d:5e');

    const fallback = UuidApp.normalizeOptions({ version: 9, format: 'bad', count: 'x', namespace: 'bad' });
    assert.deepStrictEqual(fallback, Object.assign({}, UuidApp.DEFAULT_STATE));
});

test('parseState reads URL query and buildQuery omits defaults', () => {
    assert.strictEqual(UuidApp.buildQuery(UuidApp.DEFAULT_STATE), '');
    const state = UuidApp.parseState('?version=5&format=hex&count=12&namespace=custom&ns=6ba7b810-9dad-11d1-80b4-00c04fd430c8&name=example.com&node=00:1a:2b:3c:4d:5e&inspect=abc');
    assert.strictEqual(state.version, 5);
    assert.strictEqual(state.format, 'hex');
    assert.strictEqual(state.count, 12);
    assert.strictEqual(state.namespace, 'custom');
    assert.strictEqual(state.name, 'example.com');
    assert.strictEqual(UuidApp.namespaceParam(state), '6ba7b810-9dad-11d1-80b4-00c04fd430c8');
    assert.deepStrictEqual(UuidApp.parseState('?' + UuidApp.buildQuery(state)), state);
});

test('namespaceParam resolves built-in namespaces', () => {
    assert.strictEqual(UuidApp.namespaceParam({ namespace: 'url' }), 'url');
    assert.strictEqual(UuidApp.namespaceParam({ namespace: 'dns' }), 'dns');
});

test('splitLines trims and ignores blanks', () => {
    assert.deepStrictEqual(UuidApp.splitLines('  a\r\n\n  b  \n'), ['a', 'b']);
    assert.deepStrictEqual(UuidApp.splitLines(''), []);
});

test('escapeHtml protects rendered text', () => {
    assert.strictEqual(UuidApp.escapeHtml('<a href="x">&\'</a>'),
        '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
    assert.strictEqual(UuidApp.escapeHtml(null), '');
});

test('describeItem summarizes canonical, version, format and timestamp', () => {
    const item = {
        canonical: '01a2b33b-9a15-73dc-abd4-f83d4a4945c4',
        version: 7, format: 'canonical',
        timestamp: '2026-12-26T16:42:37.461000+00:00',
        node: null, rfc4122: true
    };
    const line = UuidApp.describeItem(item);
    assert.ok(line.includes('v7'));
    assert.ok(line.includes('canonical'));
    assert.ok(line.includes('time=2026-12-26'));
    assert.strictEqual(UuidApp.describeItem(null), '');
});

console.log('  passed: ' + passed);
