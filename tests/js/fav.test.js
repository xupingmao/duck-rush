/**
 * fav.js 纯逻辑单元测试（仅依赖标准库）
 * 运行: node tests/js/fav.test.js
 */
const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const FavApp = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/fav.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('fav.test.js');

test('parseState reads q/mode/filter/id and normalizes enums', () => {
    assert.deepStrictEqual(FavApp.parseState('?q=C%3A%5Cnotes&mode=regex&filter=dir&id=7'),
        { q: 'C:\\notes', mode: 'regex', filter: 'dir', id: 7 });
    assert.deepStrictEqual(FavApp.parseState('?mode=bad&filter=bad&id=-2'),
        { q: '', mode: 'auto', filter: 'all', id: 0 });
    assert.deepStrictEqual(FavApp.parseState(''),
        { q: '', mode: 'auto', filter: 'all', id: 0 });
});

test('buildQuery omits defaults and round-trips with parseState', () => {
    assert.strictEqual(FavApp.buildQuery({ q: '', mode: 'auto', filter: 'all', id: 0 }), '');
    const state = { q: '中文 路径', mode: 'regex', filter: 'missing', id: 12 };
    const query = FavApp.buildQuery(state);
    assert.deepStrictEqual(FavApp.parseState('?' + query), state);
    assert.strictEqual(FavApp.buildQuery({ q: 'a', mode: 'auto', filter: 'all', id: 0 }), 'q=a');
});

test('filterItems supports contains/regex/auto modes and kind filters', () => {
    const items = [
        { id: 1, path: 'C:\\work\\dir_a', name: 'dir_a', kind: 'dir' },
        { id: 2, path: 'C:\\work\\note.txt', name: 'note.txt', kind: 'file' },
        { id: 3, path: 'C:\\work\\gone.txt', name: 'gone.txt', kind: 'missing' }
    ];
    assert.deepStrictEqual(FavApp.filterItems(items, '', 'auto', 'all').map(x => x.id), [1, 2, 3]);
    assert.deepStrictEqual(FavApp.filterItems(items, '', 'auto', 'file').map(x => x.id), [2]);
    assert.deepStrictEqual(FavApp.filterItems(items, '', 'auto', 'missing').map(x => x.id), [3]);
    assert.deepStrictEqual(FavApp.filterItems(items, 'NOTE', 'contains', 'all').map(x => x.id), [2]);
    assert.deepStrictEqual(FavApp.filterItems(items, '\\.txt$', 'regex', 'all').map(x => x.id), [2, 3]);
    assert.deepStrictEqual(FavApp.filterItems(items, '[', 'auto', 'all'), []);
    assert.deepStrictEqual(FavApp.filterItems([{ id: 4, path: 'a[b', kind: 'file' }], '[', 'auto', 'all').map(x => x.id), [4]);
});

test('escapeHtml protects path rendering', () => {
    assert.strictEqual(FavApp.escapeHtml('<a href="x">&\'</a>'),
        '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
    assert.strictEqual(FavApp.escapeHtml(null), '');
});

test('splitPaths splits lines, trims and ignores blanks', () => {
    assert.deepStrictEqual(FavApp.splitPaths('  C:\\a\r\n\n  D:\\b  \n'), ['C:\\a', 'D:\\b']);
    assert.deepStrictEqual(FavApp.splitPaths(''), []);
});

test('formatSize and iconFor render friendly metadata', () => {
    assert.strictEqual(FavApp.formatSize(0), '0 B');
    assert.strictEqual(FavApp.formatSize(1024), '1.0 KB');
    assert.strictEqual(FavApp.formatSize(1536), '1.5 KB');
    assert.strictEqual(FavApp.formatSize(null), '');
    assert.strictEqual(FavApp.iconFor('dir'), '📁');
    assert.strictEqual(FavApp.iconFor('file'), '📄');
    assert.strictEqual(FavApp.iconFor('missing'), '⚠️');
});

test('terminalUrl encodes directory path and navigateToTerminal routes via shell or location', () => {
    const dir = 'C:\\work\\项目 1';
    assert.strictEqual(FavApp.terminalUrl(dir),
        'pages/terminal.html?cwd=' + encodeURIComponent(dir));

    const posted = [];
    const iframeWin = {
        top: { postMessage: (msg, origin) => posted.push({ msg, origin }) },
        location: { href: 'pages/fav.html' }
    };
    assert.strictEqual(FavApp.navigateToTerminal(iframeWin, dir), 'message');
    assert.deepStrictEqual(posted, [{
        msg: { source: 'module', type: 'navigate', url: FavApp.terminalUrl(dir) },
        origin: '*'
    }]);
    assert.strictEqual(iframeWin.location.href, 'pages/fav.html');

    const standalone = { top: null, location: { href: 'pages/fav.html' } };
    standalone.top = standalone;
    assert.strictEqual(FavApp.navigateToTerminal(standalone, dir), 'location');
    assert.strictEqual(standalone.location.href, FavApp.terminalUrl(dir));
    assert.strictEqual(FavApp.navigateToTerminal(null, dir), 'none');
});

test('fileBrowserUrl encodes file and directory paths for file-browser.html', () => {
    const dir = 'C:\\work\\项目 1';
    assert.strictEqual(FavApp.fileBrowserUrl(dir),
        'pages/file-browser.html?path=' + encodeURIComponent(dir));
    assert.strictEqual(FavApp.fileBrowserUrl(''),
        'pages/file-browser.html?path=');
    assert.strictEqual(FavApp.fileBrowserHref(dir),
        'file-browser.html?path=' + encodeURIComponent(dir));
});

test('navigateToModule adjusts relative path when fav.html is opened standalone', () => {
    const standalone = {
        top: null,
        location: { href: 'http://localhost:8000/pages/fav.html?token=abc' }
    };
    standalone.top = standalone;
    assert.strictEqual(FavApp.navigateToFileBrowser(standalone, 'C:\\work\\note.md'), 'location');
    assert.strictEqual(standalone.location.href,
        'http://localhost:8000/pages/file-browser.html?path=' + encodeURIComponent('C:\\work\\note.md'));
    assert.strictEqual(FavApp.navigateToTerminal(standalone, 'C:\\work'), 'location');
    assert.strictEqual(standalone.location.href,
        'http://localhost:8000/pages/terminal.html?cwd=' + encodeURIComponent('C:\\work'));
});

test('navigateToFileBrowser routes via shell postMessage or direct location', () => {
    const path = 'C:\\work\\note.md';
    const posted = [];
    const iframeWin = {
        top: { postMessage: (msg, origin) => posted.push({ msg, origin }) },
        location: { href: 'pages/fav.html' }
    };
    assert.strictEqual(FavApp.navigateToFileBrowser(iframeWin, path), 'message');
    assert.deepStrictEqual(posted, [{
        msg: { source: 'module', type: 'navigate', url: FavApp.fileBrowserUrl(path) },
        origin: '*'
    }]);
    assert.strictEqual(iframeWin.location.href, 'pages/fav.html');

    const standalone = { top: null, location: { href: 'pages/fav.html' } };
    standalone.top = standalone;
    assert.strictEqual(FavApp.navigateToFileBrowser(standalone, path), 'location');
    assert.strictEqual(standalone.location.href, FavApp.fileBrowserUrl(path));
    assert.strictEqual(FavApp.navigateToFileBrowser(null, path), 'none');
    assert.strictEqual(FavApp.navigateToModule(standalone, 'pages/file-browser.html'), 'location');
    assert.strictEqual(standalone.location.href, 'pages/file-browser.html');
});

console.log('  ' + passed + ' passed');
