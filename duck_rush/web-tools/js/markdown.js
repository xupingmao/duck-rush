/**
 * Markdown 工具：轻量 Markdown 渲染 + 大纲提取 + 三栏页面交互
 *
 * 浏览器端通过 window.MarkdownTool 访问；Node 端 require 后可直接测试纯函数：
 *   const { renderMarkdown, extractOutline, makeAssetResolver } = require('./markdown.js');
 */
(function (global) {
    'use strict';

    // ------------------------------------------------------------------ 工具函数

    function escapeHtml(text) {
        return String(text === undefined || text === null ? '' : text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    var MIME_EXTENSIONS = {
        'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif',
        'image/webp': 'webp', 'image/svg+xml': 'svg', 'image/bmp': 'bmp',
        'image/x-icon': 'ico'
    };

    function mimeToExtension(mime) {
        return MIME_EXTENSIONS[String(mime || '').toLowerCase()] || 'png';
    }

    /** 从剪贴板 items 中收集图片文件，返回 { blob, name } 列表。 */
    function collectClipboardImages(items) {
        var images = [];
        if (!items || typeof items.length !== 'number') {
            return images;
        }
        for (var i = 0; i < items.length; i++) {
            var item = items[i];
            if (!item || item.kind !== 'file') {
                continue;
            }
            var mime = item.type || '';
            if (mime.indexOf('image/') !== 0) {
                continue;
            }
            var blob = item.getAsFile ? item.getAsFile() : null;
            if (!blob) {
                continue;
            }
            images.push({ blob: blob, name: 'pasted-image-' + (images.length + 1) + '.' + mimeToExtension(mime) });
        }
        return images;
    }

    /** 去掉文件名，得到所在目录（兼容 Windows 反斜杠）。 */
    function parentDir(path) {
        return String(path || '').replace(/\\/g, '/').replace(/\/[^/]*$/, '');
    }

    /** 把当前资源（目录或文件）与视图模式写进 URL，path 是唯一的资源参数。 */
    function buildEditorUrl(baseUrl, path, mode) {
        var url = new URL(baseUrl);
        if (path) {
            url.searchParams.set('path', path);
        } else {
            url.searchParams.delete('path');
        }
        // 兼容旧链接：统一后不再保留 dir 参数
        url.searchParams.delete('dir');
        // 默认视图是预览，故只把「编辑」这一非默认模式写进 URL
        if (mode === 'edit') {
            url.searchParams.set('mode', 'edit');
        } else {
            url.searchParams.delete('mode');
        }
        return url.toString();
    }

    function readEditorState(search) {
        var params = new URLSearchParams(search || '');
        var hasDir = params.has('dir');
        var hasPath = params.has('path');
        var legacyDir = params.get('dir') || '';
        var path = params.get('path') || legacyDir;
        return {
            path: path,
            // 默认预览，只有显式 mode=edit 才进编辑模式
            mode: params.get('mode') === 'edit' ? 'edit' : 'preview',
            // null 表示单个 path 参数，需由服务端判断是目录还是文件；
            // true/false 是旧链接（只有 dir / dir+path）的兼容标记
            isDir: hasDir ? (hasPath ? false : true) : (path ? null : true)
        };
    }

    function readEditorPath(search) {
        return readEditorState(search).path;
    }

    function isSafeUrl(url) {
        var normalized = String(url).replace(/&colon;/gi, ':').replace(/\s/g, '');
        return !/^(javascript|vbscript):/i.test(normalized);
    }

    /** 标题锚点的宽松匹配：中文/英文/数字保留，其余符号统一成短横线。 */
    function normalizeAnchor(text) {
        return String(text || '').trim().toLowerCase()
            .replace(/[^\w\u4e00-\u9fff-]+/g, '-')
            .replace(/^-+|-+$/g, '');
    }

    /** 拆分链接中的文件系统路径、查询串与片段（查询串不参与本地路径解析）。 */
    function splitLinkTarget(url) {
        var target = String(url || '').trim();
        var fragment = '';
        var hashIndex = target.indexOf('#');
        if (hashIndex >= 0) {
            fragment = target.slice(hashIndex);
            target = target.slice(0, hashIndex);
        }
        var queryIndex = target.indexOf('?');
        if (queryIndex >= 0) {
            target = target.slice(0, queryIndex);
        }
        return { target: target, fragment: fragment };
    }

    /** 外部协议、根路径与锚点不走本地文件解析；Windows 盘符除外。 */
    function isExternalUrl(url) {
        var value = String(url || '');
        if (/^[A-Za-z]:\//.test(value)) {
            return false;
        }
        return /^(?:[a-z][a-z0-9+.-]*:|\/\/|\/|#|\?)/i.test(value);
    }

    function decodeSegment(segment) {
        try {
            return decodeURIComponent(segment);
        } catch (e) {
            return segment;
        }
    }

    /**
     * 以当前 md 文件为基准解析相对链接，返回规范化的绝对路径与片段。
     * 非本地相对链路（http(s)、mailto、data、#锚点、/根路径）返回 null。
     */
    function resolveRelativePath(mdPath, url) {
        var parsed = splitLinkTarget(url);
        var target = parsed.target.replace(/\\/g, '/');
        if (!target || isExternalUrl(target)) {
            return null;
        }
        var normalized = String(mdPath || '').replace(/\\/g, '/');
        var slash = normalized.lastIndexOf('/');
        var dir = slash >= 0 ? normalized.slice(0, slash) : '';
        var parts = dir ? dir.split('/') : [];
        var segments = target.split('/');
        for (var i = 0; i < segments.length; i++) {
            var segment = decodeSegment(segments[i]);
            if (segment === '' || segment === '.') {
                continue;
            }
            if (segment === '..') {
                parts.pop();
                continue;
            }
            parts.push(segment);
        }
        return { path: parts.join('/'), fragment: parsed.fragment };
    }

    function cleanHeadingText(text) {
        return String(text)
            .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
            .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
            .replace(/`([^`]+)`/g, '$1')
            .replace(/(\*\*|__|~~|\*|_)/g, '')
            .trim();
    }

    // ------------------------------------------------------------------ Markdown 引擎

    var markdownPlugins = [];
    var MARKDOWN_IT_VERSION = '15.0.3';
    var TASK_LISTS_VERSION = '2.1.1';
    var VENDOR_ROOT = '../lib/';

    /** 浏览器优先用 lib 下的 UMD 全局，Node 测试直接 require 同一份带版本号的文件。 */
    function loadScriptFactory(libraryName, version, fileName, globalName) {
        if (global && typeof global[globalName] === 'function') {
            return global[globalName];
        }
        if (typeof require === 'function') {
            return require(VENDOR_ROOT + libraryName + '/' + version + '/' + fileName);
        }
        return null;
    }

    function getMarkdownItFactory() {
        var factory = loadScriptFactory('markdown-it', MARKDOWN_IT_VERSION, 'markdown-it.umd.min.js', 'markdownit');
        if (typeof factory !== 'function') {
            throw new Error('markdown-it 未加载，请检查 lib/markdown-it/' + MARKDOWN_IT_VERSION + '/markdown-it.umd.min.js');
        }
        return factory;
    }

    /**
     * 注册 markdown-it 插件。pluginFactory 返回插件函数，options 原样传给 md.use()。
     * 示例：registerMarkdownPlugin(function () { return window.markdownitFootnote; });
     */
    function registerMarkdownPlugin(pluginFactory, options) {
        markdownPlugins.push({ pluginFactory: pluginFactory, options: options });
    }

    // 内置插件：GFM 任务列表。其余扩展按需通过 registerMarkdownPlugin 注册。
    registerMarkdownPlugin(function () {
        return loadScriptFactory('markdown-it-task-lists', TASK_LISTS_VERSION, 'markdown-it-task-lists.min.js', 'markdownitTaskLists');
    }, { enabled: false, label: true });

    /** 标题 id 与 extractOutline() 的 md-h-N 保持一致。 */
    function installHeadingIds(md) {
        md.core.ruler.push('duck_heading_ids', function (state) {
            var headingIndex = 0;
            var tokens = state.tokens;
            for (var i = 0; i < tokens.length; i++) {
                if (tokens[i].type === 'heading_open') {
                    headingIndex++;
                    tokens[i].attrSet('id', 'md-h-' + headingIndex);
                }
            }
        });
    }

    // asset 接口根路径：用于识别指向本地附件的链接（这类链接可指定下载名）
    var ASSET_API_PATH = '/api/md/asset';

    /** 提取链接文字：link_open 与 link_close 之间的 text/code_inline token 内容。 */
    function collectLinkText(tokens, idx) {
        var parts = [];
        for (var i = idx + 1; i < tokens.length; i++) {
            if (tokens[i].type === 'link_close') {
                break;
            }
            if (tokens[i].type === 'text' || tokens[i].type === 'code_inline') {
                parts.push(tokens[i].content);
            }
        }
        return parts.join('').trim();
    }

    /** 从原始相对链接中取扩展名（含点），忽略查询串与锚点。 */
    function extensionFromUrl(url) {
        var clean = String(url || '').split('#')[0].split('?')[0];
        var name = clean.replace(/\\/g, '/').split('/').pop() || '';
        var dot = name.lastIndexOf('.');
        return dot > 0 ? name.slice(dot) : '';
    }

    /** 用链接文字生成下载文件名，补上原扩展名（文字已带该扩展名则不重复）。 */
    function buildDownloadName(text, originalUrl) {
        var base = String(text || '').trim();
        if (!base) {
            return '';
        }
        var ext = extensionFromUrl(originalUrl);
        if (ext && base.toLowerCase().slice(-ext.length) !== ext.toLowerCase()) {
            return base + ext;
        }
        return base;
    }

    function rewriteUrlAttr(token, name, resolveUrl) {
        var original = token.attrGet(name) || '';
        var rewritten = resolveUrl ? resolveUrl(original) : original;
        token.attrSet(name, isSafeUrl(rewritten) ? rewritten : '#');
    }

    /** 链接与图片统一走相对路径改写，外链保持原样。 */
    function installLinkRenderers(md, resolveUrl) {
        var defaultLinkOpen = md.renderer.rules.link_open || function (tokens, idx, options, env, self) {
            return self.renderToken(tokens, idx, options);
        };
        md.renderer.rules.link_open = function (tokens, idx, options, env, self) {
            var token = tokens[idx];
            var original = token.attrGet('href') || '';
            rewriteUrlAttr(token, 'href', resolveUrl);
            token.attrSet('target', '_blank');
            token.attrSet('rel', 'noopener noreferrer');
            // 指向 asset 接口的附件链接：用 markdown 链接文字作为下载文件名
            var rewritten = token.attrGet('href') || '';
            if (rewritten.indexOf(ASSET_API_PATH + '?') === 0) {
                var downloadName = buildDownloadName(collectLinkText(tokens, idx), original);
                if (downloadName) {
                    token.attrSet('download', downloadName);
                }
            }
            return defaultLinkOpen(tokens, idx, options, env, self);
        };

        var defaultImage = md.renderer.rules.image || function (tokens, idx, options, env, self) {
            return self.renderToken(tokens, idx, options);
        };
        md.renderer.rules.image = function (tokens, idx, options, env, self) {
            rewriteUrlAttr(tokens[idx], 'src', resolveUrl);
            return defaultImage(tokens, idx, options, env, self);
        };
    }

    function createMarkdownEngine(resolveUrl) {
        var factory = getMarkdownItFactory();
        var md = factory({ html: false, breaks: true, linkify: false, typographer: false });
        installHeadingIds(md);
        for (var i = 0; i < markdownPlugins.length; i++) {
            var entry = markdownPlugins[i];
            var plugin = entry.pluginFactory();
            if (plugin) {
                md.use(plugin, entry.options);
            }
        }
        installLinkRenderers(md, resolveUrl);
        return md;
    }

    function renderMarkdown(markdown, options) {
        var resolveUrl = options && options.resolveUrl;
        var text = markdown === undefined || markdown === null ? '' : String(markdown);
        return createMarkdownEngine(resolveUrl).render(text);
    }

    function renderInline(text, resolveUrl) {
        var value = text === undefined || text === null ? '' : String(text);
        return createMarkdownEngine(resolveUrl).renderInline(value);
    }

    // ------------------------------------------------------------------ 大纲提取

    function extractOutline(markdown) {
        var lines = String(markdown || '').replace(/\r\n?/g, '\n').split('\n');
        var headings = [];
        var fence = null;
        for (var i = 0; i < lines.length; i++) {
            var line = lines[i];
            var fenceMatch = line.match(/^\s*(`{3,}|~{3,})/);
            if (fenceMatch) {
                var marker = fenceMatch[1][0];
                if (fence === null) {
                    fence = marker;
                } else if (fence === marker) {
                    fence = null;
                }
                continue;
            }
            if (fence !== null) {
                continue;
            }
            var heading = line.match(/^(#{1,6})\s+(.+?)\s*#*\s*$/);
            if (heading) {
                var text = cleanHeadingText(heading[2]);
                headings.push({
                    level: heading[1].length,
                    text: text,
                    line: i,
                    id: 'md-h-' + (headings.length + 1)
                });
            }
        }
        return headings;
    }

    // ------------------------------------------------------------------ 资源路径

    function makeAssetResolver(mdPath, baseUrl) {
        var base = baseUrl || '/api/md/asset?path=';
        return function (url) {
            var resolved = resolveRelativePath(mdPath, url);
            if (!resolved) {
                return url;
            }
            return base + encodeURIComponent(resolved.path) + resolved.fragment;
        };
    }

    /**
     * 预览中的链接解析器：相对 .md 链接指向编辑器自身（点击后直接在工具内打开），
     * 其余链接（图片、附件、外部 URL）仍然走附件解析器。
     */
    function makeMdLinkResolver(mdPath, editorUrl, assetBase) {
        var resolveAsset = makeAssetResolver(mdPath, assetBase);
        var base = editorUrl || (typeof window !== 'undefined' ? window.location.href : '');
        return function (url) {
            var resolved = resolveRelativePath(mdPath, url);
            if (!resolved || !/\.md$/i.test(resolved.path)) {
                return resolveAsset(url);
            }
            var target = new URL(base);
            target.searchParams.set('path', resolved.path);
            target.searchParams.delete('dir');
            target.hash = resolved.fragment ? resolved.fragment.slice(1) : '';
            // 用根相对路径，避免把当前主机名写死进链接
            return target.pathname + target.search + target.hash;
        };
    }

    // ------------------------------------------------------------------ 页面交互

    function initMarkdownPage() {
        var app = document.getElementById('mdApp');
        if (!app) {
            return;
        }

        new global.Topbar(document.getElementById('mdTopbar'), {
            brand: '📝 Markdown',
            items: [
                { id: 'mdFileName', text: '未打开文件' }
            ],
            actions: [
                { id: 'btnEdit', text: '编辑' },
                { id: 'btnPreview', text: '预览', variant: 'active' },
                { id: 'btnUpload', text: '上传附件' },
                { id: 'btnSave', text: '保存', variant: 'primary' }
            ]
        });

        var $ = function (id) { return document.getElementById(id); };
        var notice = $('mdNotice');
        var isFileMode = window.location.protocol === 'file:';
        var dirPanel = null;

        var state = {
            dir: '',
            mdPath: '',
            content: '',
            dirty: false,
            mode: 'preview',
            fileKind: 'md',
            imageUrl: '',
            fileEncoding: '',
            binaryPreview: ''
        };

        function isMarkdownPath(path) {
            return /\.(md|markdown)$/i.test(String(path || ''));
        }

        function setStatus(text, isError) {
            var status = $('mdStatus');
            status.textContent = text;
            status.className = isError ? 'md-status error' : 'md-status';
        }

        function showNotice(text) {
            notice.textContent = text;
            notice.style.display = 'block';
        }

        function setUrlState(hash) {
            try {
                // 打开文件时 path 指向文件；否则指向当前浏览的目录
                var url = new URL(buildEditorUrl(window.location.href, state.mdPath || state.dir, state.mode));
                // 不传 hash 表示保留当前锚点；传空串表示清除（切换文件时使用）
                url.hash = hash === undefined ? url.hash : (hash || '');
                window.history.replaceState(null, '', url.toString());
            } catch (e) {
                // file:// 等不允许改写历史的环境直接忽略
            }
        }

        function disableUi() {
            var buttons = app.querySelectorAll('button, input');
            for (var i = 0; i < buttons.length; i++) {
                buttons[i].disabled = true;
            }
        }

        function apiRequest(path, params, options) {
            return window.DuckCgi.apiRequest(path, params, options);
        }

        function closeFile() {
            state.mdPath = '';
            state.content = '';
            state.dirty = false;
            state.fileKind = 'md';
            state.imageUrl = '';
            state.fileEncoding = '';
            state.binaryPreview = '';
            document.getElementById('mdEditor').value = '';
            document.getElementById('mdFileName').textContent = '未打开文件';
            document.getElementById('btnEdit').disabled = false;
            updateOutline();
            if (state.mode === 'preview') {
                renderPreview();
            }
        }

        function browse(dir, keepFile) {
            var keep = !!keepFile;
            if (!dirPanel) { return Promise.resolve(null); }
            dirPanel.setActive(state.mdPath);
            return dirPanel.browse(dir).then(function (data) {
                if (!data) { return null; }
                // 主动切换目录时关闭旧文档，让 URL 与界面显示的资源保持一致
                if (!keep) {
                    closeFile();
                }
                state.dir = data.dir;
                dirPanel.setActive(state.mdPath);
                setUrlState();
                return data;
            });
        }

        function openFile(path, hash) {
            var markdown = isMarkdownPath(path);
            apiRequest(markdown ? '/api/md/file' : '/api/md/raw', { path: path }).then(function (data) {
                state.mdPath = data.path;
                state.content = markdown ? data.content : (data.content || '');
                state.fileKind = markdown ? 'md' : data.kind;
                state.imageUrl = data.url || '';
                state.fileEncoding = markdown ? '' : (data.encoding || '');
                state.binaryPreview = data.kind === 'binary' ? (data.preview || '') : '';
                state.dirty = false;
                state.dir = parentDir(data.path);
                document.getElementById('mdEditor').value = state.content;
                document.getElementById('mdFileName').textContent = data.path.split(/[\\/]/).pop();
                var readOnly = state.fileKind === 'image' || state.fileKind === 'binary';
                document.getElementById('btnEdit').disabled = readOnly;
                updateOutline();
                if (readOnly) {
                    // 图片与二进制文件只能看，强制切到预览页
                    setMode('preview');
                } else if (state.mode === 'preview') {
                    renderPreview();
                }
                // 切换文件时清除旧锚点；从 md 链接跳转时保留新锚点
                setUrlState(hash || '');
                setStatus('已打开 ' + data.path);
                browse(state.dir || parentDir(data.path), true);
                jumpToAnchor(hash);
            }).catch(function (e) { setStatus(e.message, true); });
        }

        /** 打开带 #锚点 的 md 链接后，按标题文本或渲染后的 id 定位。 */
        function jumpToAnchor(hash) {
            if (!hash) {
                return;
            }
            var anchor = normalizeAnchor(decodeSegment(hash.replace(/^#/, '')));
            var headings = extractOutline(state.content);
            for (var i = 0; i < headings.length; i++) {
                if (headings[i].id === hash.replace(/^#/, '') ||
                    normalizeAnchor(headings[i].text) === anchor) {
                    jumpTo(headings[i]);
                    return;
                }
            }
        }

        function save() {
            if (!state.mdPath) {
                setStatus('请先打开或新建 Markdown 文件', true);
                return;
            }
            if (state.fileKind === 'image' || state.fileKind === 'binary') {
                setStatus('该文件不可编辑', true);
                return;
            }
            var content = document.getElementById('mdEditor').value;
            apiRequest('/api/md/save', null, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    path: state.mdPath,
                    content: content,
                    encoding: state.fileEncoding
                })
            }).then(function (data) {
                state.content = content;
                state.dirty = false;
                document.getElementById('mdFileName').textContent = data.path.split(/[\\/]/).pop();
                setStatus('已保存 · ' + data.path);
                browse(state.dir, true);
            }).catch(function (e) { setStatus(e.message, true); });
        }

        // 页面内名称输入弹窗：window.prompt 在嵌入式预览 / 沙箱 iframe 中可能被直接屏蔽
        var nameModal = $('mdNameModal');
        var nameInput = $('mdNameInput');
        var nameCallback = null;

        function closeNameModal() {
            nameModal.hidden = true;
            nameCallback = null;
        }

        function confirmName() {
            var value = nameInput.value.trim();
            var callback = nameCallback;
            closeNameModal();
            if (callback && value) {
                callback(value);
            }
        }

        function askName(title, defaultValue, callback) {
            $('mdNameModalTitle').textContent = title;
            nameInput.value = defaultValue || '';
            nameCallback = callback;
            nameModal.hidden = false;
            nameInput.focus();
            nameInput.select();
        }

        function createFile() {
            askName('新建 Markdown 文件（需以 .md 结尾）', 'untitled.md', function (name) {
                if (!/\.md$/i.test(name)) {
                    name += '.md';
                }
                var path = state.dir ? state.dir + (/[\\/]$/.test(state.dir) ? '' : (/\\/.test(state.dir) ? '\\' : '/')) + name : name;
                apiRequest('/api/md/save', null, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ path: path, content: '# ' + name.replace(/\.md$/i, '') + '\n', overwrite: false })
                }).then(function (data) {
                    browse(state.dir);
                    openFile(data.path);
                }).catch(function (e) { setStatus(e.message, true); });
            });
        }

        function createDir() {
            askName('新建文件夹', '新建文件夹', function (name) {
                apiRequest('/api/md/mkdir', null, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ path: state.dir, name: name })
                }).then(function () {
                    // 只刷新左侧目录，保留当前打开的文件与视图模式
                    browse(state.dir, true);
                    setStatus('已创建文件夹 ' + name);
                }).catch(function (e) { setStatus(e.message, true); });
            });
        }

        function uploadFiles(files) {
            if (!files || files.length === 0) {
                return;
            }
            if (!state.mdPath || !isMarkdownPath(state.mdPath)) {
                setStatus('请先打开或新建 Markdown 文件，再上传附件', true);
                return;
            }
            var editor = document.getElementById('mdEditor');
            var errors = [];
            var succeeded = 0;

            function next(index) {
                if (index >= files.length) {
                    if (errors.length) {
                        setStatus(errors.join('；'), true);
                    } else {
                        setStatus('已上传 ' + succeeded + ' 个附件');
                    }
                    return;
                }
                var file = files[index];
                apiRequest('/api/md/upload', { path: state.mdPath, name: file.name }, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/octet-stream' },
                    body: file
                }).then(function (data) {
                    var isImage = /\.(png|jpe?g|gif|webp|svg|bmp|ico)$/i.test(data.name);
                    var snippet = (isImage ? '![' : '[') + data.originalName + '](' + data.url + ')\n';
                    var pos = editor.selectionStart;
                    editor.setRangeText(snippet, pos, editor.selectionEnd, 'end');
                    state.dirty = true;
                    succeeded++;
                    updateOutline();
                    if (state.mode === 'preview') {
                        renderPreview();
                    }
                    next(index + 1);
                }).catch(function (e) {
                    errors.push(file.name + ': ' + e.message);
                    next(index + 1);
                });
            }
            next(0);
        }

        function updateOutline() {
            var headings = extractOutline(document.getElementById('mdEditor').value);
            var outline = document.getElementById('mdOutline');
            outline.innerHTML = '';
            if (headings.length === 0) {
                outline.textContent = '（暂无标题）';
                return;
            }
            headings.forEach(function (heading) {
                var item = document.createElement('a');
                item.href = '#' + heading.id;
                item.className = 'md-outline-item level-' + heading.level;
                item.textContent = heading.text;
                item.addEventListener('click', function (event) {
                    event.preventDefault();
                    jumpTo(heading);
                });
                outline.appendChild(item);
            });
        }

        function jumpTo(heading) {
            if (state.mode === 'preview') {
                var target = document.getElementById('mdPreview').querySelector('#' + heading.id);
                if (target) {
                    target.scrollIntoView({ behavior: 'smooth', block: 'start' });
                }
                return;
            }
            var text = document.getElementById('mdEditor').value;
            var offset = 0;
            for (var i = 0; i < heading.line; i++) {
                var newline = text.indexOf('\n', offset);
                if (newline < 0) break;
                offset = newline + 1;
            }
            var editor = document.getElementById('mdEditor');
            editor.focus();
            editor.setSelectionRange(offset, offset);
            editor.scrollTop = Math.max(0, heading.line * 20 - 80);
        }

        function renderPreview() {
            var target = document.getElementById('mdPreview');
            if (state.fileKind === 'image') {
                target.innerHTML = '<div class="md-media-view"><img src="' + escapeHtml(state.imageUrl) +
                    '" alt="' + escapeHtml(state.mdPath.split(/[\\/]/).pop()) + '"></div>';
                return;
            }
            if (state.fileKind === 'text') {
                target.innerHTML = '<pre class="md-text-view">' +
                    escapeHtml(document.getElementById('mdEditor').value) + '</pre>';
                return;
            }
            if (state.fileKind === 'binary') {
                target.innerHTML = '<div class="md-binary-view"><div class="md-binary-title">二进制文件（十六进制预览）' +
                    '<a href="' + escapeHtml(state.imageUrl) + '" download>下载原文件</a></div>' +
                    '<pre class="md-hex-view">' + escapeHtml(state.binaryPreview) + '</pre></div>';
                return;
            }
            target.innerHTML = renderMarkdown(document.getElementById('mdEditor').value, {
                resolveUrl: makeMdLinkResolver(state.mdPath, window.location.href)
            });
        }

        function setMode(mode) {
            state.mode = mode === 'preview' ? 'preview' : 'edit';
            var editing = state.mode === 'edit';
            document.getElementById('mdEditor').style.display = editing ? 'block' : 'none';
            document.getElementById('mdPreview').style.display = editing ? 'none' : 'block';
            document.getElementById('btnEdit').classList.toggle('active', editing);
            document.getElementById('btnPreview').classList.toggle('active', !editing);
            if (!editing) {
                renderPreview();
            }
            setUrlState();
        }

        if (isFileMode) {
            showNotice('附件读写需要 HTTP 服务：请用 duck-web-tools 启动工具中心后再打开本工具（默认即为 HTTP 模式）。');
            disableUi();
            return;
        }

        dirPanel = new window.DirPanel($('mdDirPanel'), {
            autoLoad: false,
            activePath: state.mdPath,
            list: function (dir) { return apiRequest('/api/md/browse', { dir: dir || '' }); },
            emptyText: '该目录下没有文件'
        });
        dirPanel.on('open', function (e) { openFile(e.path); });
        dirPanel.on('newFile', createFile);
        dirPanel.on('newDir', createDir);
        dirPanel.on('error', function (e) { setStatus(e.message, true); });
        $('mdNameOk').addEventListener('click', confirmName);
        $('mdNameCancel').addEventListener('click', closeNameModal);
        $('mdNameInput').addEventListener('keydown', function (event) {
            if (event.key === 'Enter') {
                event.preventDefault();
                confirmName();
            } else if (event.key === 'Escape') {
                event.preventDefault();
                closeNameModal();
            }
        });
        nameModal.addEventListener('click', function (event) {
            if (event.target === nameModal) {
                closeNameModal();
            }
        });
        document.getElementById('btnEdit').addEventListener('click', function () { setMode('edit'); });
        document.getElementById('btnPreview').addEventListener('click', function () { setMode('preview'); });
        // 预览里的相对 md 链接指向编辑器自身：拦截后在本页打开，避免新开标签或整页刷新
        document.getElementById('mdPreview').addEventListener('click', function (event) {
            var link = event.target && event.target.closest ? event.target.closest('a') : null;
            if (!link) {
                return;
            }
            var href = link.getAttribute('href') || '';
            var editorPath = new URL(window.location.href).pathname;
            if (href.indexOf(editorPath + '?') !== 0) {
                return;
            }
            event.preventDefault();
            var target = new URL(href, window.location.href);
            var path = target.searchParams.get('path') || '';
            if (path) {
                openFile(path, target.hash);
            }
        });
        // 图片加载失败时先尝试等价的 WSGI 附件接口（兼容代理 / CSP 拦截直出路由），
        // 仍失败则在图片下方给出明确提示，而不是只显示一个空白破图。
        function showImageError(img) {
            if (img.parentNode && img.parentNode.querySelector && img.parentNode.querySelector('.md-image-error')) {
                return;
            }
            var hint = document.createElement('div');
            hint.className = 'md-image-error';
            hint.textContent = '图片加载失败：' + (img.getAttribute('src') || '') +
                '（请确认附件文件存在，或刷新页面重试）';
            if (img.parentNode) {
                img.parentNode.insertBefore(hint, img.nextSibling);
            }
        }
        $('mdPreview').addEventListener('error', function (event) {
            var img = event.target;
            if (!img || img.tagName !== 'IMG') {
                return;
            }
            var src = img.getAttribute('src') || '';
            if (img.dataset.assetFallback) {
                showImageError(img);
                return;
            }
            if (src.indexOf('/api/md/asset?') === 0) {
                img.dataset.assetFallback = '1';
                img.addEventListener('error', function () { showImageError(img); }, { once: true });
                img.src = '/api/wsgi/md_asset.py?' + src.slice('/api/md/asset?'.length);
                return;
            }
            showImageError(img);
        }, true);

        document.getElementById('btnSave').addEventListener('click', save);
        document.getElementById('btnUpload').addEventListener('click', function () {
            document.getElementById('fileUpload').click();
        });
        document.getElementById('fileUpload').addEventListener('change', function (event) {
            uploadFiles(Array.prototype.slice.call(event.target.files));
            event.target.value = '';
        });
        document.getElementById('mdEditor').addEventListener('input', function () {
            state.dirty = true;
            updateOutline();
            setStatus('未保存的修改');
        });
        document.getElementById('mdEditor').addEventListener('keydown', function (event) {
            if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
                event.preventDefault();
                save();
            }
        });
        // 粘贴图片：仅在剪贴板里确实有图片时拦截默认文本粘贴
        document.getElementById('mdEditor').addEventListener('paste', function (event) {
            var clipboard = event.clipboardData;
            var images = collectClipboardImages(clipboard && clipboard.items);
            if (images.length === 0) {
                return;
            }
            event.preventDefault();
            var files = images.map(function (image) {
                try {
                    return new File([image.blob], image.name, { type: image.blob.type });
                } catch (e) {
                    return image.blob;
                }
            });
            uploadFiles(files);
        });

        // 拖拽上传：整个正文区域（编辑/预览均可）接收文件，并显示放置提示
        var editorPane = document.getElementById('mdEditorPane');
        var dragDepth = 0;
        function hasFiles(event) {
            var transfer = event.dataTransfer;
            return !!transfer && Array.prototype.indexOf.call(transfer.types || [], 'Files') >= 0;
        }
        function clearDragState() {
            dragDepth = 0;
            editorPane.classList.remove('drag-over');
        }
        editorPane.addEventListener('dragenter', function (event) {
            if (!hasFiles(event)) {
                return;
            }
            event.preventDefault();
            dragDepth++;
            editorPane.classList.add('drag-over');
        });
        editorPane.addEventListener('dragover', function (event) {
            if (!hasFiles(event)) {
                return;
            }
            event.preventDefault();
            event.dataTransfer.dropEffect = 'copy';
            editorPane.classList.add('drag-over');
        });
        editorPane.addEventListener('dragleave', function () {
            dragDepth = Math.max(0, dragDepth - 1);
            if (dragDepth === 0) {
                editorPane.classList.remove('drag-over');
            }
        });
        editorPane.addEventListener('drop', function (event) {
            clearDragState();
            if (!event.dataTransfer) {
                return;
            }
            event.preventDefault();
            uploadFiles(Array.prototype.slice.call(event.dataTransfer.files));
        });
        // 拖到正文区域之外时，阻止浏览器直接打开文件
        document.addEventListener('dragover', function (event) {
            if (hasFiles(event)) {
                event.preventDefault();
            }
        });
        document.addEventListener('drop', function (event) {
            if (hasFiles(event)) {
                event.preventDefault();
                clearDragState();
            }
        });

        // 从 URL 参数恢复当前资源与视图模式（?path=...&mode=edit#anchor，缺省为预览）
        // path 可以是目录或文件；旧链接的 dir/path 组合也继续兼容
        var initial = readEditorState(window.location.search);
        setMode(initial.mode);
        if (!initial.path) {
            browse('');
        } else if (initial.isDir === true) {
            browse(initial.path);
        } else if (initial.isDir === false) {
            openFile(initial.path, window.location.hash);
        } else {
            apiRequest('/api/md/stat', { path: initial.path }).then(function (data) {
                if (data.isDir) {
                    browse(initial.path);
                } else {
                    openFile(initial.path, window.location.hash);
                }
            }).catch(function (e) { setStatus(e.message, true); });
        }
    }

    var api = {
        escapeHtml: escapeHtml,
        parentDir: parentDir,
        buildEditorUrl: buildEditorUrl,
        readEditorState: readEditorState,
        readEditorPath: readEditorPath,
        normalizeAnchor: normalizeAnchor,
        resolveRelativePath: resolveRelativePath,
        mimeToExtension: mimeToExtension,
        collectClipboardImages: collectClipboardImages,
        extractOutline: extractOutline,
        renderInline: renderInline,
        renderMarkdown: renderMarkdown,
        registerMarkdownPlugin: registerMarkdownPlugin,
        makeAssetResolver: makeAssetResolver,
        makeMdLinkResolver: makeMdLinkResolver,
        init: initMarkdownPage
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        global.MarkdownTool = api;
    }

    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', initMarkdownPage);
        } else {
            initMarkdownPage();
        }
    }
})(typeof window !== 'undefined' ? window : globalThis);
