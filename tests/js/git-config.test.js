/**
 * git-config.js 纯逻辑单元测试与页面/菜单契约校验（仅依赖标准库）
 * 运行: node tests/js/git-config.test.js
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const WEB_TOOLS = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools');
const GitConfigCore = require(path.resolve(WEB_TOOLS, 'js/git-config.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('git-config.test.js');

test('parseState reads scope/repo/q/view and normalizes invalid values', () => {
    assert.deepStrictEqual(GitConfigCore.parseState('?scope=local&repo=C%3A%2Fwork&q=user&view=scope'),
        { scope: 'local', repo: 'C:/work', q: 'user', view: 'scope' });
    assert.deepStrictEqual(GitConfigCore.parseState('?scope=bad&view=other'),
        { scope: 'global', repo: '', q: '', view: 'effective' });
});

test('buildStateQuery omits defaults and round-trips with parseState', () => {
    assert.strictEqual(GitConfigCore.buildStateQuery({ scope: 'global', view: 'effective' }), '');
    const state = { scope: 'local', repo: 'C:/workspace/demo', q: 'user.name', view: 'scope' };
    assert.deepStrictEqual(GitConfigCore.parseState('?' + GitConfigCore.buildStateQuery(state)), state);
});

test('filterEntries matches key and value case-insensitively', () => {
    const entries = [
        { key: 'user.name', value: 'Alice' },
        { key: 'user.email', value: 'alice@example.com' },
        { key: 'alias.st', value: 'status -sb' }
    ];
    assert.deepStrictEqual(GitConfigCore.filterEntries(entries, '').map(x => x.key),
        ['user.name', 'user.email', 'alias.st']);
    assert.deepStrictEqual(GitConfigCore.filterEntries(entries, 'ALICE').map(x => x.key),
        ['user.name', 'user.email']);
    assert.deepStrictEqual(GitConfigCore.filterEntries(entries, 'status').map(x => x.key), ['alias.st']);
});

test('groupCommon preserves input order within each group', () => {
    const common = [
        { key: 'user.name', group: 'identity' },
        { key: 'core.editor', group: 'editor' },
        { key: 'user.email', group: 'identity' }
    ];
    const groups = GitConfigCore.groupCommon(common);
    assert.strictEqual(groups.length, 2);
    assert.strictEqual(groups[0].label, '👤 身份与初始化');
    assert.deepStrictEqual(groups[0].items.map(x => x.key), ['user.name', 'user.email']);
    assert.strictEqual(groups[1].items[0].key, 'core.editor');
});

test('shortOrigin and escapeHtml handle Windows paths and markup', () => {
    assert.strictEqual(GitConfigCore.shortOrigin('C:/Users/alice/.gitconfig'), '.gitconfig');
    assert.strictEqual(GitConfigCore.shortOrigin('C:\\work\\repo\\.git\\config'), 'config');
    assert.strictEqual(GitConfigCore.shortOrigin(''), '命令行');
    assert.strictEqual(GitConfigCore.escapeHtml('<a href="x">&\'</a>'),
        '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
});

test('buildSetPayload and buildUnsetPayload include repo only when provided', () => {
    assert.deepStrictEqual(GitConfigCore.buildSetPayload('global', 'user.name', 'Alice', null),
        { action: 'set', scope: 'global', key: 'user.name', value: 'Alice' });
    assert.deepStrictEqual(GitConfigCore.buildUnsetPayload('local', 'alias.st', 'C:/repo'),
        { action: 'unset', scope: 'local', key: 'alias.st', all: true, repo: 'C:/repo' });
});

test('validateKeyClient rejects injection-like keys', () => {
    assert.strictEqual(GitConfigCore.validateKeyClient('user.name'), '');
    assert.strictEqual(GitConfigCore.validateKeyClient('url.https://github.com/.insteadOf'), '');
    assert.ok(GitConfigCore.validateKeyClient(''));
    assert.ok(GitConfigCore.validateKeyClient('--global'));
    assert.ok(GitConfigCore.validateKeyClient('user..name'));
    assert.ok(GitConfigCore.validateKeyClient('user name'));
    assert.ok(GitConfigCore.validateKeyClient('user.name\n evil'));
});

test('describeKeyExample returns description, example value and command for known/unknown keys', () => {
    const common = [
        { key: 'user.name', label: '提交用户名', description: '提交时记录的作者姓名。', example: 'Zhang San', placeholder: '如 Zhang San' },
        { key: 'alias.st', label: '别名 st', description: '简洁状态别名。', example: 'status -sb', placeholder: 'status -sb' }
    ];
    const known = GitConfigCore.describeKeyExample('user.name', common, 'global');
    assert.strictEqual(known.label, '提交用户名');
    assert.strictEqual(known.example, 'Zhang San');
    assert.strictEqual(known.placeholder, '如 Zhang San');
    assert.strictEqual(known.command, 'git config --global user.name "Zhang San"');
    assert.ok(known.description.includes('作者姓名'));

    const local = GitConfigCore.describeKeyExample('alias.st', common, 'local');
    assert.strictEqual(local.command, 'git config --local alias.st "status -sb"');

    const custom = GitConfigCore.describeKeyExample('my.section.option', common, 'global');
    assert.strictEqual(custom.example, '示例值');
    assert.ok(custom.description.includes('自定义配置项'));
    assert.strictEqual(custom.command, 'git config --global my.section.option "示例值"');

    const blank = GitConfigCore.describeKeyExample('', common, 'global');
    assert.strictEqual(blank.command, 'git config --global section.key "示例值"');
});

test('git-config page wires up the API and reusable Topbar component', () => {
    const html = fs.readFileSync(path.resolve(WEB_TOOLS, 'pages/git-config.html'), 'utf8');
    assert.ok(html.includes('id="entryExample"'));
    assert.ok(html.includes('id="entryExampleDesc"'));
    assert.ok(html.includes('id="entryExampleValue"'));
    assert.ok(html.includes('id="entryExampleCmd"'));
    assert.ok(html.includes('id="btnFillExample"'));
    assert.ok(html.indexOf('id="inpValue"') < html.indexOf('id="entryExample"'),
        'example block must appear below the value field');
    assert.ok(html.includes('../css/topbar.css'));
    assert.ok(html.includes('../css/git-config.css'));
    assert.ok(html.includes('../js/cgi-api.js'));
    assert.ok(html.includes('../js/components/topbar.js'));
    assert.ok(html.includes('../js/git-config.js'));
    assert.ok(html.includes('id="gcTopbar"'));
    assert.ok(html.includes('role="dialog" aria-modal="true"'));
    for (const asset of ['../css/topbar.css', '../css/git-config.css', '../js/cgi-api.js',
        '../js/components/topbar.js', '../js/git-config.js']) {
        assert.ok(fs.existsSync(path.resolve(WEB_TOOLS, 'pages', asset)), 'missing asset: ' + asset);
    }
    const js = fs.readFileSync(path.resolve(WEB_TOOLS, 'js/git-config.js'), 'utf8');
    assert.ok(js.includes('git_config_api.py'));
    assert.ok(js.includes('history.replaceState'));
    assert.ok(!js.includes('window.alert('));
    assert.ok(!js.includes('window.confirm('));
    assert.ok(!js.includes('window.prompt('));
});

test('index.config registers git-config as a tab inside git-workbench', () => {
    const cfgSrc = fs.readFileSync(path.resolve(WEB_TOOLS, 'js/index.config.js'), 'utf8');
    const ctx = {};
    vm.runInNewContext(cfgSrc + '\n;globalThis.__menu = menuConfig;', ctx);
    assert.ok(!ctx.__menu.some(item => item.id === 'git-config'), 'git-config must not be a top-level menu');
    const workbench = ctx.__menu.find(item => item.id === 'git-workbench');
    assert.ok(workbench, 'git-workbench menu missing');
    assert.ok(Array.isArray(workbench.tabs) && workbench.tabs.length === 2, 'git-workbench must have 2 tabs');
    assert.strictEqual(workbench.tabs[0].url, 'pages/git.html');
    const entry = workbench.tabs.find(tab => tab.id === 'git-config');
    assert.ok(entry, 'git-config tab missing');
    assert.strictEqual(entry.url, 'pages/git-config.html');
    assert.strictEqual(entry.name, 'Git 配置');
    assert.ok(fs.existsSync(path.resolve(WEB_TOOLS, entry.url)), 'menu page missing');
    const allUrls = ctx.__menu.reduce((acc, m) => {
        if (m.url) acc.push(m.url);
        (m.tabs || []).forEach(t => acc.push(t.url));
        return acc;
    }, []);
    assert.strictEqual(allUrls.filter(u => u === entry.url).length, 1, 'duplicate page url');
});

console.log('  ' + passed + ' passed');
