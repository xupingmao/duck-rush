/**
 * file-picker.js / dir-panel.js 统一文件选择器纯逻辑单元测试
 * 运行: node tests/js/file-picker.test.js
 */
const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const FilePicker = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/components/file-picker.js'));
const DirPanel = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/components/dir-panel.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('file-picker.test.js');

test('FilePicker reuses DirPanel and exposes pure helpers', () => {
    assert.strictEqual(FilePicker.DirPanel, DirPanel);
    assert.strictEqual(FilePicker.normalizeBrowse, DirPanel.normalizeBrowse);
    assert.strictEqual(FilePicker.adaptList, DirPanel.adaptList);
    assert.strictEqual(FilePicker.joinPath, DirPanel.joinPath);
    assert.strictEqual(FilePicker.parentDir, DirPanel.parentDir);
    assert.strictEqual(FilePicker.matchesSelectMode, DirPanel.matchesSelectMode);
    assert.strictEqual(typeof FilePicker.buildDialogHtml, 'function');
});

test('buildDialogHtml renders accessible dialog, buttons and extra area', () => {
    const html = FilePicker.buildDialogHtml({
        title: '选择目录 <test>',
        confirmText: '选择当前目录',
        extra: { html: '<input id="inpNewDbName">' }
    });
    assert.ok(html.includes('<div class="fp-overlay" hidden>'));
    assert.ok(html.includes('role="dialog"') && html.includes('aria-modal="true"'));
    assert.ok(html.includes('aria-labelledby="fpTitle"'));
    assert.ok(html.includes('选择目录 &lt;test&gt;'));
    assert.ok(html.includes('选择当前目录'));
    assert.ok(html.includes('data-action="cancel"') && html.includes('data-action="confirm"'));
    assert.ok(html.includes('<div class="fp-extra"><input id="inpNewDbName"></div>'));
    assert.ok(html.includes('<div class="fp-dir-panel"></div>'));
});

test('buildDialogHtml omits extra area when not provided', () => {
    const html = FilePicker.buildDialogHtml({ title: '选择文件' });
    assert.ok(!html.includes('fp-extra'));
    assert.ok(html.includes('>确定</button>'));
});

test('normalizeBrowse unifies snake_case and camelCase backends', () => {
    const csv = DirPanel.normalizeBrowse({
        dir: 'C:/notes', parent: 'C:/',
        entries: [{ name: 'a.csv', path: 'C:/notes/a.csv', is_dir: false }]
    });
    assert.strictEqual(csv.dir, 'C:/notes');
    assert.strictEqual(csv.parent, 'C:/');
    assert.strictEqual(csv.entries[0].is_dir, false);

    const md = DirPanel.normalizeBrowse({
        dir: 'C:/notes',
        entries: [{ name: 'sub', path: 'C:/notes/sub', isDir: true }]
    });
    assert.strictEqual(md.parent, 'C:/');
    assert.strictEqual(md.entries[0].is_dir, true);
});

test('normalizeBrowse derives parent, handles root and defaultIsDir', () => {
    const leveldb = DirPanel.normalizeBrowse({
        dir: '/tmp/ldb',
        entries: [{ name: 'db', path: '/tmp/ldb/db', is_leveldb: true }]
    }, { defaultIsDir: true });
    assert.strictEqual(leveldb.parent, '/tmp');
    assert.strictEqual(leveldb.entries[0].is_dir, true);

    const root = DirPanel.normalizeBrowse({ dir: '/', parent: '/', entries: [] });
    assert.strictEqual(root.parent, '');

    const winRoot = DirPanel.normalizeBrowse({ dir: 'C:\\', parent: 'C:\\', entries: [] });
    assert.strictEqual(winRoot.parent, '');
});

test('normalizeBrowse fills missing name and path from each other', () => {
    const data = DirPanel.normalizeBrowse({
        dir: 'C:/notes',
        entries: [{ path: 'C:/notes/a.md' }, { name: 'b.md', isDir: false }]
    });
    assert.strictEqual(data.entries[0].name, 'a.md');
    assert.strictEqual(data.entries[1].path, 'C:/notes/b.md');
    assert.strictEqual(data.entries[1].is_dir, false);
});

test('adaptList normalizes async results', async () => {
    const adapted = DirPanel.adaptList(
        (dir) => Promise.resolve({ dir, entries: [{ name: 'a', path: dir + '/a', isDir: true }] }),
        { defaultIsDir: false }
    );
    const result = await adapted('/tmp');
    assert.strictEqual(result.dir, '/tmp');
    assert.strictEqual(result.parent, '/');
    assert.strictEqual(result.entries[0].is_dir, true);
});

test('joinPath preserves separator style', () => {
    assert.strictEqual(FilePicker.joinPath('C:/notes/', 'a.csv'), 'C:/notes/a.csv');
    assert.strictEqual(FilePicker.joinPath('C:\\notes\\', 'a.csv'), 'C:\\notes\\a.csv');
    assert.strictEqual(FilePicker.joinPath('', 'a.csv'), 'a.csv');
});

test('matchesSelectMode respects dir/file/both', () => {
    const d = { is_dir: true };
    const f = { is_dir: false };
    assert.strictEqual(DirPanel.matchesSelectMode(d, 'dir'), true);
    assert.strictEqual(DirPanel.matchesSelectMode(f, 'dir'), false);
    assert.strictEqual(DirPanel.matchesSelectMode(d, 'file'), false);
    assert.strictEqual(DirPanel.matchesSelectMode(f, 'file'), true);
    assert.strictEqual(DirPanel.matchesSelectMode(d, 'both'), true);
    assert.strictEqual(DirPanel.matchesSelectMode(f, 'both'), true);
});

test('buildItemsHtml renders select buttons, badge and selected state only when enabled', () => {
    const data = { dir: '/tmp', parent: '/', entries: [
        { name: 'db', path: '/tmp/db', is_dir: true, is_leveldb: true },
        { name: 'a.csv', path: '/tmp/a.csv', is_dir: false }
    ] };
    const html = DirPanel.buildItemsHtml(data, {
        selectable: true,
        selectMode: 'dir',
        selectLabel: '选定',
        selectedPath: '/tmp/db',
        badge: (e) => e.is_leveldb ? '<span class="dp-badge">DB</span>' : ''
    });
    assert.strictEqual((html.match(/dp-select-btn/g) || []).length, 1, 'only dir is selectable');
    assert.ok(html.includes('data-select="/tmp/db"'));
    assert.ok(html.includes('class="dp-item is-dir selected"'));
    assert.ok(html.includes('<span class="dp-badge">DB</span>'));

    const plain = DirPanel.buildItemsHtml(data);
    assert.ok(!plain.includes('dp-select-btn'));
    assert.ok(!plain.includes('dp-badge'));
});

test('DirPanel.showPathInput shell uses editable input and go action', () => {
    assert.ok(Object.prototype.hasOwnProperty.call(DirPanel.ICONS, 'go'));
    assert.ok(DirPanel.icon('go').includes('stroke="currentColor"'));
});

console.log('  ' + passed + ' passed');
