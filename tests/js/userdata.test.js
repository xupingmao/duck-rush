const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const core = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/userdata.js'));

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

console.log('userdata.test.js');

test('escapeHtml escapes special chars and null', () => {
    assert.strictEqual(core.escapeHtml('<a href="x">&\''), '&lt;a href=&quot;x&quot;&gt;&amp;&#39;');
    assert.strictEqual(core.escapeHtml(null), '');
});

test('formatSize handles B / KB / MB / GB', () => {
    assert.strictEqual(core.formatSize(512), '512 B');
    assert.strictEqual(core.formatSize(2048), '2.0 KB');
    assert.strictEqual(core.formatSize(2 * 1024 * 1024), '2.0 MB');
    assert.strictEqual(core.formatSize(-5), '0 B');
});

test('parentDir walks up relative paths', () => {
    assert.strictEqual(core.parentDir('duck-todo/todos.json'), 'duck-todo');
    assert.strictEqual(core.parentDir('a/b/c.json'), 'a/b');
    assert.strictEqual(core.parentDir('todos.json'), '');
    assert.strictEqual(core.parentDir(''), '');
});

test('stateFromSearch parses overview default and tab params', () => {
    assert.deepStrictEqual(core.stateFromSearch(''), {
        tab: 'overview', path: '', file: '', q: '', content: false
    });
    assert.deepStrictEqual(core.stateFromSearch('?tab=backup'), {
        tab: 'backup', path: '', file: '', q: '', content: false
    });
});

test('stateFromSearch restores browse dir and file', () => {
    const s = core.stateFromSearch('?path=duck-todo%2Fsub&file=duck-todo%2Fsub%2Fa.json');
    assert.strictEqual(s.tab, 'browse');
    assert.strictEqual(s.path, 'duck-todo/sub');
    assert.strictEqual(s.file, 'duck-todo/sub/a.json');
});

test('stateFromSearch supports legacy keyword and content', () => {
    const s = core.stateFromSearch('?tab=search&keyword=%E7%89%9B%E5%A5%B6&content=1');
    assert.strictEqual(s.tab, 'search');
    assert.strictEqual(s.q, '牛奶');
    assert.strictEqual(s.content, true);
});

test('buildSearch round-trips with stateFromSearch', () => {
    const states = [
        { tab: 'overview', path: '', file: '', q: '', content: false },
        { tab: 'browse', path: 'duck-todo/sub', file: 'duck-todo/sub/a.json', q: '', content: false },
        { tab: 'search', path: '', file: '', q: '牛奶', content: true },
        { tab: 'backup', path: '', file: '', q: '', content: false }
    ];
    states.forEach((st) => {
        const qs = core.buildSearch(st);
        assert.deepStrictEqual(core.stateFromSearch(qs), st);
    });
});

test('breadcrumbHtml escapes names and keeps paths', () => {
    const html = core.breadcrumbHtml([
        { name: 'data', path: '' }, { name: 'a<b', path: 'a<b' }
    ]);
    assert.ok(html.includes('data-crumb="a&lt;b"'));
    assert.ok(html.includes('a&lt;b'));
});

test('overviewRowsHtml renders sizes and delete buttons', () => {
    const html = core.overviewRowsHtml({
        commands: [
            { name: 'duck-todo', path: 'duck-todo', size: 2048, file_count: 2, dir_count: 1, mtime: 0 }
        ]
    });
    assert.ok(html.includes('data-open-dir="duck-todo"'));
    assert.ok(html.includes('2.0 KB'));
    assert.ok(html.includes('data-del-path="duck-todo"'));
});

test('fileRowsHtml renders dirs and files distinctly', () => {
    const html = core.fileRowsHtml([
        { name: 'sub', path: 'duck-todo/sub', is_dir: true, size: 0, dir_size: 512, kind: 'dir', mtime: 0 },
        { name: 'a.json', path: 'duck-todo/a.json', is_dir: false, size: 100, kind: 'json', mtime: 0 }
    ]);
    assert.ok(html.includes('DIR'));
    assert.ok(html.includes('JSON'));
    assert.ok(html.includes('data-open-file="duck-todo/a.json"'));
});

test('searchRowsHtml renders snippet and escapes content', () => {
    const html = core.searchRowsHtml([
        { path: 'duck-todo/note.md', kind: 'text', size: 10, match_type: 'content',
          line: 3, snippet: '<script>x</script>' }
    ]);
    assert.ok(html.includes('L3'));
    assert.ok(!html.includes('<script>'));
    assert.ok(html.includes('&lt;script&gt;'));
});

test('previewHtml renders text with truncation note and escapes html', () => {
    const html = core.previewHtml({
        format: 'text', lines: ['<b>hi</b>'], content: '<b>hi</b>', truncated: true
    });
    assert.ok(html.includes('&lt;b&gt;hi&lt;/b&gt;'));
    assert.ok(html.includes('已截断'));
    assert.ok(!html.includes('<b>hi</b>'));
});

test('previewHtml renders sqlite tables and binary message', () => {
    const html = core.previewHtml({
        format: 'sqlite',
        tables: [{ name: 'items', type: 'table', row_count: 1,
                   columns: ['id', 'name'], rows: [[1, '<x>']] }]
    });
    assert.ok(html.includes('<th>id</th>'));
    assert.ok(html.includes('&lt;x&gt;'));
    assert.ok(html.includes('<tbody>'));
    assert.ok(core.previewHtml({ format: 'binary', message: '二进制文件' }).includes('二进制文件'));
});

console.log(passed + ' tests passed');
