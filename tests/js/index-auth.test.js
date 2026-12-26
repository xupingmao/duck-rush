/**
 * index.html 外壳免登录 token 透传单元测试（仅依赖标准库）
 * 运行: node tests/js/index-auth.test.js
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const WEB = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools');

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

function createShell(search) {
    const cgiCode = fs.readFileSync(path.resolve(WEB, 'js/cgi-api.js'), 'utf8');
    const indexCode = fs.readFileSync(path.resolve(WEB, 'js/index.js'), 'utf8');
    const storage = {};
    const win = {
        location: {
            href: 'http://localhost:8000/index.html' + search,
            origin: 'http://localhost:8000',
            pathname: '/index.html',
            search: search
        },
        sessionStorage: {
            getItem: k => (k in storage ? storage[k] : null),
            setItem: (k, v) => { storage[k] = String(v); }
        },
        addEventListener: () => {}
    };
    new Function('window', 'URLSearchParams', cgiCode)(win, URLSearchParams);

    const frame = {
        src: '',
        attrs: {},
        getAttribute(k) { return this.attrs[k] || null; },
        setAttribute(k, v) { this.attrs[k] = v; },
        contentWindow: null,
        contentDocument: null
    };
    const loadingEl = {
        attrs: {},
        setAttribute(k, v) { this.attrs[k] = v; },
        classList: { contains: () => false, add: () => {}, remove: () => {} }
    };
    const fakeEl = () => ({
        addEventListener: () => {}, classList: { contains: () => false, add: () => {}, remove: () => {}, toggle: () => {} },
        innerHTML: '', textContent: '', dataset: {}, style: {}
    });
    const doc = {
        getElementById: id => (id === 'contentFrame' ? frame : (id === 'iframeContainer' || id === 'frameLoading' ? loadingEl : fakeEl())),
        querySelector: () => fakeEl(),
        querySelectorAll: () => [],
        documentElement: fakeEl()
    };
    const historyCalls = [];
    const history = {
        pushState: (...args) => historyCalls.push(['push', args]),
        replaceState: (...args) => historyCalls.push(['replace', args])
    };
    const openCalls = [];
    win.open = (...args) => openCalls.push(args);

    const api = new Function(
        'window', 'document', 'history', 'URL', 'URLSearchParams', 'setTimeout', 'clearTimeout', 'requestAnimationFrame',
        indexCode + '\nreturn { withShellToken, shellHistoryUrl, isLocalPageUrl, shellToken, navigateFrame, navigateToUrl };'
    )(win, doc, history, URL, URLSearchParams, () => 0, () => {}, fn => fn());
    return { api, frame, historyCalls, openCalls, win, storage };
}

console.log('index-auth.test.js');

test('token from shell URL is propagated to iframe and history URLs', () => {
    const ctx = createShell('?token=T123&page=pages%2Fhome.html');
    assert.strictEqual(ctx.api.shellToken(), 'T123');
    assert.strictEqual(ctx.api.withShellToken('pages/terminal.html'), 'pages/terminal.html?token=T123');
    assert.strictEqual(ctx.api.withShellToken('pages/terminal.html?cwd=C%3A%5Ctmp'),
        'pages/terminal.html?cwd=C%3A%5Ctmp&token=T123');
    assert.strictEqual(ctx.api.withShellToken('pages/terminal.html?token=T123'),
        'pages/terminal.html?token=T123');
    assert.strictEqual(ctx.api.shellHistoryUrl('pages/terminal.html'),
        '?token=T123&page=pages%2Fterminal.html');
    ctx.api.navigateFrame('pages/terminal.html');
    assert.strictEqual(ctx.frame.src, 'pages/terminal.html?token=T123');
});

test('external URLs are never given the access token', () => {
    const ctx = createShell('?token=T123');
    assert.strictEqual(ctx.api.isLocalPageUrl('https://example.com/a'), false);
    assert.strictEqual(ctx.api.withShellToken('https://example.com/a'), 'https://example.com/a');
    assert.strictEqual(ctx.api.withShellToken('javascript:alert(1)'), 'javascript:alert(1)');
    assert.strictEqual(ctx.api.withShellToken('http://localhost:8000/pages/terminal.html'),
        'http://localhost:8000/pages/terminal.html?token=T123');
});

test('clean shell URL without token leaves iframe and history URLs clean', () => {
    const ctx = createShell('?page=pages%2Fhome.html');
    assert.strictEqual(ctx.api.shellToken(), '');
    assert.strictEqual(ctx.api.withShellToken('pages/terminal.html'), 'pages/terminal.html');
    assert.strictEqual(ctx.api.shellHistoryUrl('pages/terminal.html'), '?page=pages%2Fterminal.html');
    ctx.api.navigateFrame('pages/terminal.html');
    assert.strictEqual(ctx.frame.src, 'pages/terminal.html');
});

test('URL token survives history updates while clean URLs stay clean', () => {
    const ctx = createShell('?token=T99');
    ctx.api.navigateFrame('pages/home.html');
    ctx.win.location.search = ctx.api.shellHistoryUrl('pages/home.html');
    assert.strictEqual(ctx.api.shellToken(), 'T99');
    assert.strictEqual(ctx.api.shellHistoryUrl('pages/json.html'),
        '?token=T99&page=pages%2Fjson.html');
    // 干净地址不会凭空把 sessionStorage 中的令牌写回 URL
    ctx.win.location.search = '?page=pages%2Fhome.html';
    assert.strictEqual(ctx.api.shellToken(), '');
    assert.strictEqual(ctx.api.shellHistoryUrl('pages/json.html'), '?page=pages%2Fjson.html');
});
