/**
 * dir-panel.js 组件纯逻辑单元测试（仅依赖标准库）
 * 运行: node tests/js/dir-panel.test.js
 */
const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const DirPanel = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/components/dir-panel.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('dir-panel.test.js');

test('parentDir handles both slash styles', () => {
    assert.strictEqual(DirPanel.parentDir('C:/notes/demo.md'), 'C:/notes');
    assert.strictEqual(DirPanel.parentDir('C:\\notes\\demo.md'), 'C:\\notes');
    assert.strictEqual(DirPanel.parentDir(''), '');
});

test('isDirEntry supports snake_case and camelCase', () => {
    assert.strictEqual(DirPanel.isDirEntry({ is_dir: true }), true);
    assert.strictEqual(DirPanel.isDirEntry({ is_dir: false }), false);
    assert.strictEqual(DirPanel.isDirEntry({ isDir: true }), true);
    assert.strictEqual(DirPanel.isDirEntry({ isDir: false }), false);
    assert.strictEqual(DirPanel.isDirEntry({}), false);
});

test('defaultIcon picks file/dir/image icons', () => {
    assert.strictEqual(DirPanel.defaultIcon({}, true), 'folder');
    assert.strictEqual(DirPanel.defaultIcon({ isImage: true }, false), 'image');
    assert.strictEqual(DirPanel.defaultIcon({ isMd: true }, false), 'md');
    assert.strictEqual(DirPanel.defaultIcon({}, false), 'file');
});

test('built-in icons are inline SVG using currentColor', () => {
    for (const name of ['newFile', 'newDir', 'up', 'parent', 'refresh', 'folder', 'image', 'md', 'file']) {
        const svg = DirPanel.icon(name);
        assert.ok(svg.startsWith('<svg class="dp-svg"'), 'missing svg for ' + name);
        assert.ok(svg.includes('viewBox="0 0 24 24"'), 'missing viewBox for ' + name);
        assert.ok(svg.includes('stroke="currentColor"'), 'missing currentColor for ' + name);
        assert.ok(svg.includes('aria-hidden="true"'), 'missing aria-hidden for ' + name);
    }
    assert.strictEqual(DirPanel.icon('nonexistent'), '');
});

test('DEFAULT_ACTIONS use SVG icon names', () => {
    assert.deepStrictEqual(DirPanel.DEFAULT_ACTIONS.map(a => a.icon), ['newFile', 'newDir', 'up', 'refresh']);
    for (const action of DirPanel.DEFAULT_ACTIONS) {
        const rendered = DirPanel.renderIcon(action.icon, 'dp-icon');
        assert.ok(rendered.startsWith('<span class="dp-icon"><svg'), 'action ' + action.id + ' not svg');
    }
});

test('renderIcon supports custom SVG and escapes plain text', () => {
    const custom = DirPanel.renderIcon('<svg viewBox="0 0 24 24"></svg>', 'dp-icon');
    assert.ok(custom.includes('<svg viewBox="0 0 24 24"></svg>'));
    const text = DirPanel.renderIcon(' <b>x</b> ', 'dp-icon');
    assert.strictEqual(text, '<span class="dp-icon">&lt;b&gt;x&lt;/b&gt;</span>');
    assert.strictEqual(DirPanel.renderIcon('', 'dp-icon'), '');
});

test('buildItemsHtml renders parent, items, active state and escapes text', () => {
    const html = DirPanel.buildItemsHtml({
        dir: 'C:/notes', parent: 'C:/',
        entries: [
            { name: 'sub', path: 'C:/notes/sub', is_dir: true },
            { name: 'a<b>.csv', path: 'C:/notes/a<b>.csv', is_dir: false }
        ]
    }, { activePath: 'C:/notes/a<b>.csv' });
    assert.ok(html.includes('data-parent="C:/"'));
    assert.ok(html.includes('class="dp-item is-dir"'));
    assert.ok(html.includes('class="dp-item is-file active"'));
    assert.ok(html.includes('a&lt;b&gt;.csv'));
    assert.ok(!html.includes('<b>'));
    assert.ok(html.includes('<span class="dp-item-icon"><svg'), 'parent and items use svg icons');
    assert.ok(html.includes('..  上一级'));
});

test('buildItemsHtml shows empty hint and honors custom icon', () => {
    const empty = DirPanel.buildItemsHtml({ dir: '/tmp', parent: '/', entries: [] }, { emptyText: '没有 CSV 文件' });
    assert.ok(empty.includes('没有 CSV 文件'));
    const custom = DirPanel.buildItemsHtml({
        dir: '/tmp', parent: '/', entries: [{ name: 'a.md', path: '/tmp/a.md', isDir: false }]
    }, { icon: () => DirPanel.icon('md') });
    assert.ok(custom.includes('<span class="dp-item-icon"><svg'));
    assert.ok(custom.includes('a.md'));
});

test('DirPanel exposes component API', () => {
    assert.strictEqual(typeof DirPanel, 'function');
    for (const m of ['browse', 'refresh', 'up', 'setActive', 'getDir', 'on', 'off', 'trigger', 'destroy']) {
        assert.strictEqual(typeof DirPanel.prototype[m], 'function', 'missing ' + m);
    }
    assert.strictEqual(DirPanel.DEFAULT_ACTIONS.length, 4);
});

console.log('  ' + passed + ' passed');
