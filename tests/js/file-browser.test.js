/**
 * file-browser.js 纯函数单元测试（仅依赖 Node 标准库）
 * 运行: node tests/js/file-browser.test.js
 */
const fs = require('fs');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const HERE = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools');
const FB = require(path.resolve(HERE, 'js/file-browser.js'));

let passed = 0, failed = 0;
const errors = [];

function assert(cond, msg) {
    if (cond) { passed++; }
    else { failed++; errors.push(msg); console.log('  FAIL:', msg); }
}
function eq(name, got, expected) {
    const g = JSON.stringify(got), e = JSON.stringify(expected);
    assert(g === e, name + ' => ' + g + ' (expected ' + e + ')');
}

console.log('=== 格式化与分类 ===');
eq('formatSize B', FB.formatSize(512), '512 B');
eq('formatSize KB', FB.formatSize(2048), '2.0 KB');
eq('formatSize MB', FB.formatSize(5 * 1024 * 1024), '5.0 MB');
eq('extOf Windows 路径', FB.extOf('C:\\docs\\a.TXT'), '.txt');
eq('categoryLabel', FB.categoryLabel('markdown'), 'Markdown');
eq('categoryIcon 目录', FB.categoryIcon({}, true), 'folder');
eq('categoryIcon 图片', FB.categoryIcon({ category: 'image' }, false), '🖼️');
eq('categoryIcon Markdown', FB.categoryIcon({ isMd: true }, false), 'md');

console.log('\n=== 路径与链接 ===');
eq('pickChildPath Windows', FB.pickChildPath('C:\\a\\b', 'c.txt'), 'C:\\a\\b\\c.txt');
eq('pickChildPath POSIX', FB.pickChildPath('/a/b/', 'c.txt'), '/a/b/c.txt');
eq('parentDir Windows', FB.parentDir('C:\\a\\b\\c.md'), 'C:\\a\\b');
eq('parentDir 盘符根', FB.parentDir('C:\\a.md'), 'C:\\');
eq('parentDir POSIX', FB.parentDir('/a/b/c.md'), '/a/b');
eq('stateFromSearch', FB.stateFromSearch('?path=C%3A%5Cx&mode=edit'), { path: 'C:\\x', mode: 'edit' });
eq('stateFromSearch 默认', FB.stateFromSearch(''), { path: '', mode: 'preview' });
const built = FB.buildBrowserUrl('http://localhost:8000/pages/file-browser.html?token=abc', 'C:\\a\\b.md', 'preview');
assert(built.includes('path=C%3A%5Ca%5Cb.md') && !built.includes('mode='), 'buildBrowserUrl 保留 path 且清理 mode');
eq('rawUrlWithToken', FB.rawUrlWithToken('/api/files/raw?path=a', 'tk'), '/api/files/raw?path=a&token=tk');
eq('resolveRelativeAsset 同级', FB.resolveRelativeAsset('D:/notes/a.md', 'assets/pic.png'), 'D:/notes/assets/pic.png');
eq('resolveRelativeAsset 上级', FB.resolveRelativeAsset('D:/notes/a.md', '../b.md'), 'D:/b.md');
eq('resolveRelativeAsset 忽略外链', FB.resolveRelativeAsset('D:/notes/a.md', 'https://example.com'), '');
eq('resolveRelativeAsset 忽略锚点', FB.resolveRelativeAsset('D:/notes/a.md', '#sec'), '');

console.log('\n=== CSV 解析与表格 ===');
const csv = FB.parseCsv('name,age\n"Alice, A",20\nBob,30');
eq('CSV 分隔符', csv.delimiter, 'CSV');
eq('CSV 表头', csv.headers, ['name', 'age']);
eq('CSV 带引号字段', csv.rows[0], ['Alice, A', '20']);
const tsv = FB.parseCsv('a\tb\n1\t2');
eq('TSV 自动识别', tsv.delimiter, 'TSV');
const table = FB.renderCsvTable('<script>bad</script>,v\n1,2');
assert(table.includes('<table class="fb-table">'), '渲染表格');
assert(table.includes('&lt;script&gt;bad&lt;/script&gt;') && !table.includes('<script>'), '表格内容 HTML 转义');

console.log('\n=== 代码高亮与 JSON 树 ===');
const py = FB.highlightCode('# comment\nname = "hi" # tail\nprint(42)', '.py');
assert(py.includes('<span class="fb-comment"># comment</span>'), 'Python 注释着为高亮');
assert(py.includes('<span class="fb-kw">print</span>'), '关键字着色');
assert(py.includes('<span class="fb-str">&quot;hi&quot;</span>'), '字符串着色');
assert(!py.includes('<script>'), '代码不包含原始 HTML');
const tree = FB.renderJsonTree({ a: 1, b: ['x', null] });
assert(tree.includes('<details open>') && tree.includes('fb-json-key">a'), '渲染 JSON 折叠树');
assert(tree.includes('fb-json-null') && tree.includes('fb-json-str'), 'JSON 值类型着色');
assert(!FB.renderJsonTree({ n: '<img src=x onerror=alert(1)>' }).includes('<img'), 'JSON 树 HTML 转义');

console.log('\n=== Markdown 资源重写 ===');
global.markdownit = function () {
    return { use: function () { return this; }, render: function () {
        return '<p><img src="assets/p.png"></p><a href="other.md">other</a>';
    } };
};
global.markdownitTaskLists = function () {};
const mdHtml = FB.renderMarkdownHtml('# hi', 'D:/notes/a.md');
assert(mdHtml.includes('/api/files/raw?path=' + encodeURIComponent('D:/notes/assets/p.png')), '相对图片指向 raw 接口');
assert(mdHtml.includes('file-browser.html?path=' + encodeURIComponent('D:/notes/other.md')), '相对 md 链接指向文件浏览器');

console.log('\n=== 页面资源契约 ===');
const html = fs.readFileSync(path.resolve(HERE, 'pages/file-browser.html'), 'utf8');
const css = fs.readFileSync(path.resolve(HERE, 'css/file-browser.css'), 'utf8');
const config = fs.readFileSync(path.resolve(HERE, 'js/index.config.js'), 'utf8');
assert(html.includes('js/file-browser.js') && html.includes('css/file-browser.css'), '页面引入新样式与脚本');
assert(html.includes('../js/cgi-api.js') && html.includes('../js/components/dir-panel.js'), '复用通用组件');
assert(html.includes('<div id="fbDirPanel"></div>'), '左侧仅包含 DirPanel 容器');
assert(!/fb-pathbar|fb-filter-row|fb-quick|fbPathInput|fbGoBtn|fbSearch|fbSort|fbHidden/.test(html + css),
    '左侧不附加自定义路径栏、筛选与快捷收藏');
assert(css.includes('[data-theme="dark"]'), '支持深色主题');
assert(config.includes('pages/file-browser.html'), '已注册到导航菜单');

console.log('\n结果: ' + passed + ' 通过, ' + failed + ' 失败');
if (failed) {
    errors.forEach(function (e) { console.error(' - ' + e); });
    process.exit(1);
}
