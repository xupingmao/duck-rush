const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const HERE = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js');
const core = require(path.resolve(HERE, 'clip.js'));

let passed = 0;
function test(name, fn) {
    try {
        fn();
        passed++;
        console.log('  ok  - ' + name);
    } catch (e) {
        console.error('  FAIL- ' + name);
        console.error('       ' + e.message);
        process.exitCode = 1;
    }
}

console.log('clip.test.js');

test('formatDateTime formats timestamp and handles empty', () => {
    assert.strictEqual(core.formatDateTime(0), '-');
    assert.strictEqual(core.formatDateTime(null), '-');
    const ts = 1700000000;
    const d = new Date(ts * 1000);
    const pad = (n) => (n < 10 ? '0' + n : String(n));
    const expected = d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) +
        ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
    assert.strictEqual(core.formatDateTime(ts), expected);
});

test('formatRelative covers ranges', () => {
    assert.strictEqual(core.formatRelative(0, 1000), '-');
    assert.strictEqual(core.formatRelative(1000, 1002), '刚刚');
    assert.strictEqual(core.formatRelative(1000, 1010), '10 秒前');
    assert.strictEqual(core.formatRelative(1000, 1065), '1 分钟前');
    assert.strictEqual(core.formatRelative(1000, 3700), '45 分钟前');
    assert.strictEqual(core.formatRelative(1000, 4600), '1 小时前');
    assert.strictEqual(core.formatRelative(1000, 1000 + 90000), '1 天前');
    const old = core.formatRelative(1000, 1000 + 86400 * 40);
    assert.strictEqual(old.length, 10);
    assert.ok(/^\d{4}-\d{2}-\d{2}$/.test(old));
});

test('formatCount adds thousand separators', () => {
    assert.strictEqual(core.formatCount(0), '0');
    assert.strictEqual(core.formatCount(999), '999');
    assert.strictEqual(core.formatCount(1234), '1,234');
    assert.strictEqual(core.formatCount(1234567), '1,234,567');
    assert.strictEqual(core.formatCount('abc'), '0');
});

test('shortHash keeps first 8 chars', () => {
    assert.strictEqual(core.shortHash(''), '-');
    assert.strictEqual(core.shortHash('abcdef1234567890'), 'abcdef12');
});

test('formatBytes shows B / KB / MB', () => {
    assert.strictEqual(core.formatBytes(0), '0 B');
    assert.strictEqual(core.formatBytes(512), '512 B');
    assert.strictEqual(core.formatBytes(2048), '2.0 KB');
    assert.strictEqual(core.formatBytes(5 * 1024 * 1024), '5.00 MB');
});

test('escapeHtml escapes special chars', () => {
    assert.strictEqual(core.escapeHtml('<a href="x">&\'</a>'),
        '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
    assert.strictEqual(core.escapeHtml(null), '');
    assert.strictEqual(core.escapeHtml(undefined), '');
});

test('buildListQuery drops empties and maps filters', () => {
    assert.deepStrictEqual(core.buildListQuery({ query: '', filter: 'all', limit: 50, offset: 0 }),
        { limit: 50 });
    assert.deepStrictEqual(core.buildListQuery({ query: 'hi', filter: 'pinned', limit: 20, offset: 40 }),
        { q: 'hi', limit: 20, offset: 40, pinned: '1' });
    assert.deepStrictEqual(core.buildListQuery({ filter: 'image', limit: 50, offset: 0 }),
        { limit: 50, kind: 'image' });
    assert.deepStrictEqual(core.buildListQuery({ filter: 'files', limit: 50, offset: 0 }),
        { limit: 50, kind: 'files' });
    assert.deepStrictEqual(core.buildListQuery(), { limit: 50 });
});

test('kindLabel and detailBadge describe media entries', () => {
    assert.strictEqual(core.kindLabel('text'), '文本');
    assert.strictEqual(core.kindLabel('files'), '文件');
    assert.strictEqual(core.kindLabel('image'), '图片');
    assert.strictEqual(core.kindLabel('unknown'), '文本');
    assert.strictEqual(core.detailBadge({ kind: 'files', lines: 3 }),
        '3 个文件');
    assert.strictEqual(core.detailBadge({ kind: 'image', width: 640, height: 480, blob_size: 2048 }),
        '640×480 · 2.0 KB');
    assert.strictEqual(core.detailBadge({ kind: 'text', lines: 2, size: 10 }),
        '2 行 · 10 字符');
});

console.log('passed ' + passed);
