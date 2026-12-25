/**
 * markdown.js 单元测试（仅依赖标准库）
 * 运行: node tests/js/markdown.test.js
 */
const fs = require('fs');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const HERE = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js');
const MarkdownTool = require(path.resolve(HERE, 'markdown.js'));

const {
    extractOutline, renderMarkdown, makeAssetResolver, makeMdLinkResolver,
    resolveRelativePath, normalizeAnchor
} = MarkdownTool;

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

const SAMPLE = `# 标题一

普通段落 **加粗** 与 \`code\`。

## 子标题
- 第一项
- 第二项

\`\`\`js
# 这不是标题
console.log("<tag>");
\`\`\`
`;

console.log('=== 大纲提取 ===');
eq('标题数量（代码块内忽略）', extractOutline(SAMPLE).length, 2);
eq('标题层级与文本', extractOutline(SAMPLE).map(h => [h.level, h.text]), [[1, '标题一'], [2, '子标题']]);
eq('标题 id 与行号', extractOutline(SAMPLE).map(h => [h.id, h.line]), [['md-h-1', 0], ['md-h-2', 4]]);

console.log('\n=== Markdown 渲染 ===');
const html = renderMarkdown(SAMPLE);
assert(html.includes('<h1 id="md-h-1">标题一</h1>'), '渲染 h1 且 id 与大纲一致');
assert(html.includes('<strong>加粗</strong>'), '渲染加粗');
assert(html.includes('<code>code</code>'), '渲染行内代码');
assert(html.includes('<li>第一项</li>'), '渲染列表');
assert(html.includes('&lt;tag&gt;'), '代码块内容被 HTML 转义');
assert(!html.includes('<h1 id="md-h-2">这不是标题</h1>'), '代码块内 # 不渲染为标题');
const taskHtml = renderMarkdown('- [x] done\n- [ ] todo');
assert(taskHtml.includes('type="checkbox"') && taskHtml.includes('checked'), '支持 GFM 任务列表');

console.log('\n=== 表格与链接 ===');
const tableHtml = renderMarkdown('| 名称 | 值 |\n| --- | ---: |\n| A | 1 |');
assert(tableHtml.includes('<th style="text-align:right">值</th>'), '表格列右对齐');
assert(tableHtml.includes('<td style="text-align:right">1</td>'), '渲染表格单元格');
const linkHtml = renderMarkdown('[外部](https://example.com) ![图](assets/pic.png)');
assert(linkHtml.includes('href="https://example.com"'), '保留外部链接');
assert(linkHtml.includes('src="assets/pic.png"'), '无 resolver 时保留相对路径');
assert(renderMarkdown('_斜体_ **加粗**').includes('<em>斜体</em>'), '普通下划线斜体仍生效');

console.log('\n=== 附件下载名称 ===');
const dlResolve = makeMdLinkResolver('D:/notes/dir/a.md', 'http://localhost:8000/pages/markdown.html');
const dlHtml = renderMarkdown('[季度报表](assets/20261210_013548.pdf)', { resolveUrl: dlResolve });
assert(dlHtml.includes('download="季度报表.pdf"'), '附件下载名取链接文字并补扩展名');
assert(dlHtml.includes('href="/api/md/asset?'), '附件仍走 asset 接口');
const dlWithExt = renderMarkdown('[季度报表.pdf](assets/20261210_013548.pdf)', { resolveUrl: dlResolve });
assert(dlWithExt.includes('download="季度报表.pdf"'), '链接文字已含扩展名时不重复');
const dlCode = renderMarkdown('[`代码`报表](assets/20261210_013548.png)', { resolveUrl: dlResolve });
assert(dlCode.includes('download="代码报表.png"'), '行内代码链接文字参与下载名');
const mdLinkDl = renderMarkdown('[说明](../shared/b.md)', { resolveUrl: dlResolve });
assert(!mdLinkDl.includes('download='), 'md 链接不加下载名');
const extLinkDl = renderMarkdown('[站点](https://example.com)', { resolveUrl: dlResolve });
assert(!extLinkDl.includes('download='), '外部链接不加下载名');
const noResolveDl = renderMarkdown('[报表](assets/x.pdf)');
assert(!noResolveDl.includes('download='), '无 resolver 时不加下载名');

const trickyHtml = renderMarkdown('| `SD_0001` | [index.md](SD_0001/index.md) |\n| --- | --- |', {
    resolveUrl: makeMdLinkResolver('D:/notes/INDEX.md', 'http://localhost/pages/markdown.html?mode=preview')
});
assert(!trickyHtml.includes('<em>'), 'URL 中多处下划线不被强调规则破坏');
assert(trickyHtml.includes('path=' + encodeURIComponent('D:/notes/SD_0001/index.md')), '含下划线的相对 md 路径保持完整');
assert(trickyHtml.includes('<code>SD_0001</code>'), '行内代码中的下划线保持完整');

console.log('\n=== 附件 URL 解析 ===');
const resolve = makeAssetResolver('D:/notes/demo.md');
eq('相对附件路径', resolve('assets/20261209_211803.png'),
    '/api/md/asset?path=' + encodeURIComponent('D:/notes/assets/20261209_211803.png'));
eq('http 链接不改写', resolve('https://example.com/a.png'), 'https://example.com/a.png');
eq('锚点不改写', resolve('#section'), '#section');
eq('上级目录归一化', resolve('../shared/logo.png'),
    '/api/md/asset?path=' + encodeURIComponent('D:/shared/logo.png'));
eq('URL 编码的文件名解码', resolve('%E4%B8%AD%E6%96%87.png'),
    '/api/md/asset?path=' + encodeURIComponent('D:/notes/中文.png'));
eq('附件锚点保留', resolve('assets/a.png#frag'),
    '/api/md/asset?path=' + encodeURIComponent('D:/notes/assets/a.png') + '#frag');

console.log('\n=== 相对 md 链接 ===');
eq('相对路径解析', resolveRelativePath('D:/notes/dir/a.md', './b.md'),
    { path: 'D:/notes/dir/b.md', fragment: '' });
eq('上级路径解析', resolveRelativePath('D:/notes/dir/a.md', '../shared/b.md'),
    { path: 'D:/notes/shared/b.md', fragment: '' });
eq('编码路径与锚点', resolveRelativePath('D:/notes/a.md', '%E4%B8%AD.md#%E6%A0%87%E9%A2%98'),
    { path: 'D:/notes/中.md', fragment: '#%E6%A0%87%E9%A2%98' });
eq('外部链接不解析', resolveRelativePath('D:/notes/a.md', 'https://example.com/b.md'), null);
eq('锚点单独不解析', resolveRelativePath('D:/notes/a.md', '#here'), null);
eq('锚点文本归一化', normalizeAnchor('Hello, 世界!'), 'hello-世界');

const EDITOR = 'http://localhost:8000/pages/markdown.html?dir=D%3A%2Fnotes&mode=edit';
const resolveLink = makeMdLinkResolver('D:/notes/dir/a.md', EDITOR);
const mdHref = resolveLink('../shared/b.md#%E6%A0%87%E9%A2%98');
assert(mdHref.startsWith('/pages/markdown.html?'), 'md 链接指向编辑器自身');
assert(mdHref.includes('path=' + encodeURIComponent('D:/notes/shared/b.md')), 'md 链接写入目标路径');
assert(!mdHref.includes('dir='), 'md 链接不再写入 dir 参数');
assert(mdHref.includes('mode=edit'), 'md 链接沿用当前视图模式参数');
assert(mdHref.endsWith('#%E6%A0%87%E9%A2%98'), 'md 链接保留锚点');
eq('非 md 附件仍走附件接口', resolveLink('assets/pic.png'),
    '/api/md/asset?path=' + encodeURIComponent('D:/notes/dir/assets/pic.png'));
eq('外部链接保持原样', resolveLink('https://example.com/x.md'), 'https://example.com/x.md');
assert(renderMarkdown('[说明](../shared/b.md)', { resolveUrl: resolveLink })
    .includes('href="/pages/markdown.html?'), '预览渲染中 md 链接被改写');

console.log('\n=== URL 文件路径参数 ===');
eq('父目录（正斜杠）', MarkdownTool.parentDir('C:/notes/demo.md'), 'C:/notes');
eq('父目录（反斜杠）', MarkdownTool.parentDir('C:\\notes\\demo.md'), 'C:/notes');
eq('写入 path 参数', MarkdownTool.buildEditorUrl('http://localhost/pages/markdown.html?foo=1', 'C:/notes/a b.md'),
    'http://localhost/pages/markdown.html?foo=1&path=C%3A%2Fnotes%2Fa+b.md');
eq('读取 path 参数', MarkdownTool.readEditorPath('?path=C%3A%2Fnotes%2Fa%20b.md'), 'C:/notes/a b.md');
eq('无 path 参数', MarkdownTool.readEditorPath('?foo=1'), '');
eq('目录也用 path 参数', MarkdownTool.buildEditorUrl('http://localhost/pages/markdown.html', 'C:/notes'),
    'http://localhost/pages/markdown.html?path=C%3A%2Fnotes');
eq('清理旧 dir 参数', MarkdownTool.buildEditorUrl('http://localhost/pages/markdown.html?dir=C%3A%2Fnotes', 'C:/notes/a.md'),
    'http://localhost/pages/markdown.html?path=C%3A%2Fnotes%2Fa.md');
eq('单个 path 需探测类型', MarkdownTool.readEditorState('?path=C%3A%2Fnotes%2Fa.md'),
    { path: 'C:/notes/a.md', mode: 'preview', isDir: null });
eq('旧链接只有 dir 视为目录', MarkdownTool.readEditorState('?dir=C%3A%2Fnotes'),
    { path: 'C:/notes', mode: 'preview', isDir: true });
eq('旧链接 dir+path 视为文件', MarkdownTool.readEditorState('?dir=C%3A%2Fnotes&path=C%3A%2Fnotes%2Fa.md'),
    { path: 'C:/notes/a.md', mode: 'preview', isDir: false });
eq('无参数视为根目录', MarkdownTool.readEditorState('?foo=1'),
    { path: '', mode: 'preview', isDir: true });
eq('默认模式是预览', MarkdownTool.readEditorState('?path=C%3A%2Fnotes%2Fa.md').mode, 'preview');
eq('预览模式不写 mode 参数', MarkdownTool.buildEditorUrl('http://localhost/pages/markdown.html?mode=edit', 'C:/notes/a.md', 'preview'),
    'http://localhost/pages/markdown.html?path=C%3A%2Fnotes%2Fa.md');
eq('写入编辑模式', MarkdownTool.buildEditorUrl('http://localhost/pages/markdown.html', 'C:/notes/a.md', 'edit'),
    'http://localhost/pages/markdown.html?path=C%3A%2Fnotes%2Fa.md&mode=edit');
eq('读取编辑模式', MarkdownTool.readEditorState('?mode=edit&path=C%3A%2Fnotes%2Fa.md'),
    { path: 'C:/notes/a.md', mode: 'edit', isDir: null });
eq('旧链接写出的 mode=preview 仍按预览处理', MarkdownTool.readEditorState('?mode=preview&path=C%3A%2Fnotes%2Fa.md'),
    { path: 'C:/notes/a.md', mode: 'preview', isDir: null });

console.log('\n=== 剪贴板图片 ===');
eq('png mime', MarkdownTool.mimeToExtension('image/png'), 'png');
eq('jpeg mime', MarkdownTool.mimeToExtension('image/jpeg'), 'jpg');
eq('未知 mime 兜底', MarkdownTool.mimeToExtension('image/xyz'), 'png');

function imageItem(mime) {
    return { kind: 'file', type: mime, getAsFile: function () { return { type: mime }; } };
}
const clipItems = [
    imageItem('image/png'),
    { kind: 'string', type: 'text/plain', getAsFile: function () { return { type: 'text/plain' }; } },
    imageItem('image/jpeg'),
    { kind: 'file', type: 'image/gif', getAsFile: function () { return null; } }
];
const images = MarkdownTool.collectClipboardImages(clipItems);
eq('只收集可用图片', images.map(x => x.name), ['pasted-image-1.png', 'pasted-image-2.jpg']);
eq('保留 blob', images[0].blob.type, 'image/png');

console.log('\n=== 安全 ===');
assert(renderMarkdown('<script>alert(1)</script>').includes('&lt;script&gt;'), '原始 HTML 被转义');
const jsHtml = renderMarkdown('[x](javascript:alert(1))');
assert(!jsHtml.includes('href="javascript:') && !jsHtml.includes('<a '), '禁止 javascript 链接');

console.log('\n=== 扩展插件 ===');
MarkdownTool.registerMarkdownPlugin(function () {
    return function (md) {
        var defaultParagraph = md.renderer.rules.paragraph_open || function (tokens, idx, options, env, self) {
            return self.renderToken(tokens, idx, options);
        };
        md.renderer.rules.paragraph_open = function (tokens, idx, options, env, self) {
            tokens[idx].attrJoin('class', 'plugin-marker');
            return defaultParagraph(tokens, idx, options, env, self);
        };
    };
});
assert(renderMarkdown('hello').includes('class="plugin-marker"'), '注册的扩展插件在渲染时生效');

console.log('\n=== 页面内输入弹窗 ===');
const jsSource = fs.readFileSync(path.resolve(HERE, 'markdown.js'), 'utf-8');
assert(!/\bwindow\.(prompt|confirm|alert)\s*\(/.test(jsSource), '不依赖浏览器原生弹窗（嵌入式预览会屏蔽）');
const pageHtml = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/pages/markdown.html'), 'utf-8');
assert(pageHtml.includes('id="mdNameModal"') && pageHtml.includes('id="mdNameInput"'), '页面提供内置名称输入弹窗');
assert(pageHtml.includes('id="mdDirPanel"'), '页面提供可复用目录栏挂载点');
assert(pageHtml.includes('js/components/dir-panel.js'), '页面加载 DirPanel 组件');
assert(pageHtml.includes('id="mdTopbar"') && pageHtml.includes('css/topbar.css') &&
    pageHtml.includes('js/components/topbar.js'), '页面接入 Topbar 组件');
assert(jsSource.includes('/api/wsgi/md_asset.py?') && jsSource.includes('md-image-error'),
    '图片加载失败时回退 WSGI 附件接口并给出错误提示');

console.log('\n---------------------------------');
console.log(`passed: ${passed}, failed: ${failed}`);
if (failed > 0) {
    console.log('failed cases:');
    errors.forEach(e => console.log('  - ' + e));
    process.exit(1);
}
