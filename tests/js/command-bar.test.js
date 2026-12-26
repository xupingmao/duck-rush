/**
 * command-bar.js 纯逻辑单元测试（仅依赖标准库）
 * 运行: node tests/js/command-bar.test.js
 */
const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const CB = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/command-bar.js'));

const MENU_CONFIG = [
    {
        id: 'home', name: '首页', icon: '🏠',
        tabs: [
            { id: 'tool-index', name: '工具索引', url: 'pages/home.html' },
            { id: 'tool-hub', name: '网址导航', url: 'pages/nav/tool-hub.html' }
        ]
    },
    {
        id: 'json-formatter', name: 'JSON工具',
        tabs: [
            { id: 'json-formatter', name: '格式化提取', url: 'pages/json.html' },
            { id: 'json-diff', name: 'Diff对比', url: 'pages/json/json-diff.html' }
        ]
    },
    {
        id: 'markdown', name: 'Markdown 编辑器', icon: '📝',
        url: 'pages/markdown.html'
    },
    {
        id: 'calculator', name: '计算器',
        children: [
            { id: 'cal-math', name: '数学计算器', url: 'pages/calculator/math-calculator.html' }
        ]
    }
];

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('command-bar.test.js');

test('parseCommand strips optional :/> prefix and splits args', () => {
    assert.deepStrictEqual(CB.parseCommand('  :help  '), {
        raw: ':help', body: 'help', hasPrefix: true, command: 'help', args: ''
    });
    assert.deepStrictEqual(CB.parseCommand('> markdown'), {
        raw: '> markdown', body: 'markdown', hasPrefix: true, command: 'markdown', args: ''
    });
    assert.deepStrictEqual(CB.parseCommand(':open pages/timestamp.html'), {
        raw: ':open pages/timestamp.html', body: 'open pages/timestamp.html',
        hasPrefix: true, command: 'open', args: 'pages/timestamp.html'
    });
    assert.strictEqual(CB.parseCommand('   ').command, '');
    assert.strictEqual(CB.parseCommand('JSON').command, 'json');
});

test('baseName handles query strings and Windows separators', () => {
    assert.deepStrictEqual(CB.baseName('pages/markdown.html?path=a.md'), { file: 'markdown.html', stem: 'markdown' });
    assert.deepStrictEqual(CB.baseName('C:\\notes\\demo.md'), { file: 'demo.md', stem: 'demo' });
    assert.deepStrictEqual(CB.baseName(''), { file: '', stem: '' });
});

test('scoreText ranks exact > prefix > substring > subsequence > miss', () => {
    assert.ok(CB.scoreText('json', 'json') > CB.scoreText('json', 'json-formatter'));
    assert.ok(CB.scoreText('json', 'json-formatter') > CB.scoreText('json', 'pages/json.html'));
    assert.ok(CB.scoreText('json', 'pages/json.html') > CB.scoreText('md', 'markdown 编辑器'));
    assert.ok(CB.scoreText('md', 'markdown 编辑器') > 0);
    assert.strictEqual(CB.scoreText('xyz', 'markdown'), 0);
});

test('buildPageIndex flattens tabs and children with navSelector', () => {
    const entries = CB.buildPageIndex(MENU_CONFIG);
    assert.strictEqual(entries.length, 6);
    assert.deepStrictEqual(entries.map(e => e.url), [
        'pages/home.html', 'pages/nav/tool-hub.html',
        'pages/json.html', 'pages/json/json-diff.html',
        'pages/markdown.html', 'pages/calculator/math-calculator.html'
    ]);
    assert.strictEqual(entries[0].navSelector, '#nav-home');
    assert.strictEqual(entries[0].group, '首页');
    assert.strictEqual(entries[2].navSelector, '#nav-json-formatter');
    assert.strictEqual(entries[5].navSelector, '#cal-math a');
    assert.strictEqual(entries[5].group, '计算器');
    assert.ok(entries[4].aliases.includes('markdown'));
    assert.ok(entries[4].keywords.includes('markdown 编辑器'));
});

test('findEntryByUrl supports exact and encoded URLs', () => {
    const entries = CB.buildPageIndex(MENU_CONFIG);
    assert.strictEqual(CB.findEntryByUrl(entries, 'pages/markdown.html').id, 'markdown');
    assert.strictEqual(CB.findEntryByUrl(entries, 'pages%2Fmarkdown.html').id, 'markdown');
    assert.strictEqual(CB.findEntryByUrl(entries, 'pages/missing.html'), null);
});

test('normalizeFrameUrl resolves iframe URLs to configured page paths', () => {
    const shell = 'http://localhost:8000/index.html?page=pages%2Fhome.html';
    assert.strictEqual(CB.normalizeFrameUrl('http://localhost:8000/pages/markdown.html', shell), 'pages/markdown.html');
    assert.strictEqual(CB.normalizeFrameUrl('http://localhost:8000/pages/scripts/scripts.html?lang=js', shell),
        'pages/scripts/scripts.html?lang=js');
    assert.strictEqual(CB.normalizeFrameUrl('pages/json.html', shell), 'pages/json.html');
    assert.strictEqual(CB.normalizeFrameUrl('http://localhost:8000/pages/terminal.html?token=abc123', shell),
        'pages/terminal.html');
    assert.strictEqual(CB.normalizeFrameUrl('http://localhost:8000/pages/terminal.html?lang=js&token=abc123', shell),
        'pages/terminal.html?lang=js');
    assert.strictEqual(CB.normalizeFrameUrl('file:///C:/tools/index.html', 'file:///C:/tools/index.html'), null);
    assert.strictEqual(CB.normalizeFrameUrl('file:///C:/tools/pages/markdown.html', 'file:///C:/tools/index.html'),
        'pages/markdown.html');
    assert.strictEqual(CB.normalizeFrameUrl('https://example.com/pages/markdown.html', shell), null);
    assert.strictEqual(CB.normalizeFrameUrl('http://localhost:8000/api/wsgi/dict.py', shell), null);
    assert.strictEqual(CB.normalizeFrameUrl('about:blank', shell), null);
    assert.strictEqual(CB.normalizeFrameUrl('', shell), null);
});

test('matchPages returns ranked matches and respects limit', () => {
    const entries = CB.buildPageIndex(MENU_CONFIG);
    const md = CB.matchPages(entries, 'markdown');
    assert.strictEqual(md[0].entry.id, 'markdown');
    assert.strictEqual(md[0].score, 120);

    const json = CB.matchPages(entries, 'json');
    assert.ok(json.length >= 2);
    assert.ok(json.some(item => item.entry.url === 'pages/json.html'));
    assert.strictEqual(CB.matchPages(entries, '', 2).length, 2);
    assert.strictEqual(CB.matchPages(entries, 'not-exist').length, 0);
});

test('getSuggestions handles commands, history and explicit modes', () => {
    const entries = CB.buildPageIndex(MENU_CONFIG);
    const colon = CB.getSuggestions(entries, ':');
    assert.strictEqual(colon[0].kind, 'command');
    assert.strictEqual(colon[0].command, 'help');

    const plain = CB.getSuggestions(entries, 'help');
    assert.strictEqual(plain[0].kind, 'command');
    assert.strictEqual(plain[0].command, 'help');

    const withHistory = CB.getSuggestions(entries, '', { history: [':list'] });
    assert.strictEqual(withHistory[0].kind, 'history');
    assert.strictEqual(withHistory[0].raw, ':list');

    const help = CB.getSuggestions(entries, '', { mode: 'help' });
    assert.ok(help.some(item => item.kind === 'text' && item.name === 'markdown'));
    assert.strictEqual(CB.getSuggestions(entries, '', { mode: 'list' }).length, entries.length);
    assert.strictEqual(CB.getSuggestions(entries, '', { mode: 'history', history: [':help'] })[0].kind, 'history');
});

test('resolveCommand dispatches built-ins, exact pages, URLs and ambiguity', () => {
    const entries = CB.buildPageIndex(MENU_CONFIG);
    assert.strictEqual(CB.resolveCommand(':help', entries).type, 'help');
    assert.strictEqual(CB.resolveCommand('?', entries).type, 'help');
    assert.strictEqual(CB.resolveCommand(':list', entries).type, 'list');
    assert.strictEqual(CB.resolveCommand('ls', entries).type, 'list');
    assert.strictEqual(CB.resolveCommand(':home', entries).type, 'home');
    assert.strictEqual(CB.resolveCommand(':back', entries).type, 'back');
    assert.strictEqual(CB.resolveCommand(':clear', entries).type, 'clear');
    assert.deepStrictEqual(CB.resolveCommand(':open pages/timestamp.html', entries), {
        type: 'open', url: 'pages/timestamp.html'
    });
    assert.strictEqual(CB.resolveCommand(':open', entries).type, 'error');
    assert.strictEqual(CB.resolveCommand('markdown', entries).entry.id, 'markdown');
    assert.strictEqual(CB.resolveCommand('pages/markdown.html', entries).entry.id, 'markdown');
    assert.strictEqual(CB.resolveCommand('pages/timestamp.html', entries).type, 'open');
    assert.strictEqual(CB.resolveCommand('markdow', entries).entry.id, 'markdown');
    assert.strictEqual(CB.resolveCommand('json', entries).entry.url, 'pages/json.html');
    assert.strictEqual(CB.resolveCommand('工具', entries).type, 'suggest');
    assert.strictEqual(CB.resolveCommand('not-exist', entries).type, 'error');
    assert.strictEqual(CB.resolveCommand('  ', entries).type, 'empty');
});

test('CommandBar component exports DOM API', () => {
    assert.strictEqual(typeof CB.CommandBar, 'function');
    for (const m of ['bind', 'focus', 'handleKeydown', 'renderSuggestions', 'execute', 'selectItem', 'showHelp', 'closeSuggestions']) {
        assert.strictEqual(typeof CB.CommandBar.prototype[m], 'function', 'missing ' + m);
    }
});

console.log('  ' + passed + ' passed');
