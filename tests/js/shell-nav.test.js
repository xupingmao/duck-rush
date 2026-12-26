/**
 * 工具中心外壳导航同步回归测试（仅依赖标准库）
 * 运行: node tests/js/shell-nav.test.js
 */
const fs = require('fs');
const path = require('path');
const assert = require('assert');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const WEB = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools');
const homeHtml = fs.readFileSync(path.resolve(WEB, 'pages/home.html'), 'utf8');
const indexJs = fs.readFileSync(path.resolve(WEB, 'js/index.js'), 'utf8');

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('shell-nav.test.js');

test('home.html tool links carry full data-url and target', () => {
    assert.ok(homeHtml.includes('data-url="${tool.url}"'), 'links must carry full configured URL');
    assert.ok(homeHtml.includes('target="${tool.target}"'), 'links must respect target config');
});

test('home.html notifies parent shell on tool link click', () => {
    assert.ok(homeHtml.includes("source: 'module', type: 'navigate'"), 'must post navigate message');
    assert.ok(homeHtml.includes('e.preventDefault()'), 'must let shell drive navigation');
    assert.ok(homeHtml.includes('window.parent === window'), 'standalone mode keeps native links');
});

test('index.js handles navigate messages and syncs frame navigation', () => {
    assert.ok(indexJs.includes("addEventListener('message', handleShellMessage)"));
    assert.ok(indexJs.includes("addEventListener('load', handleFrameNavigation)"));
    assert.ok(indexJs.includes('navigateToUrl(d.url, true)'));
    assert.ok(indexJs.includes('syncShellFromFrame(url)'));
    assert.ok(indexJs.includes('updateActiveNavItem(navItem)'));
    assert.ok(indexJs.includes('shellHistoryUrl(url)'));
});

test('index.js guards message source and URL scheme', () => {
    assert.ok(indexJs.includes("d.url.indexOf('pages/') !== 0"));
    assert.ok(indexJs.includes('e.source !== contentFrame.contentWindow'));
});

console.log('  ' + passed + ' passed');
