/**
 * 通用文件浏览器：多格式预览 + 目录导航 + 文本编辑（与 markdown.html 三栏风格一致）
 *
 * 浏览器端通过 window.FileBrowser 访问；Node 端 require 后可直接测试纯函数：
 *   const FB = require('./file-browser.js');
 */
(function (global) {
    'use strict';

    var MAX_PREVIEW_ROWS = 200;
    var MAX_PREVIEW_COLS = 50;
    var MAX_JSON_NODES = 500;
    var MAX_JSON_DEPTH = 6;

    // ------------------------------------------------------------------ 纯函数

    function escapeHtml(text) {
        return String(text === undefined || text === null ? '' : text)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function formatSize(bytes) {
        var value = Number(bytes) || 0;
        if (value < 1024) { return value + ' B'; }
        var units = ['KB', 'MB', 'GB', 'TB'];
        var idx = -1;
        while (value >= 1024 && idx < units.length - 1) {
            value /= 1024;
            idx++;
        }
        return value.toFixed(value >= 100 ? 0 : 1) + ' ' + units[idx];
    }

    function formatTime(epoch) {
        var value = Number(epoch) || 0;
        if (!value) { return '—'; }
        var d = new Date(value * 1000);
        if (isNaN(d.getTime())) { return '—'; }
        function pad(n) { return String(n).padStart(2, '0'); }
        return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) +
            ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }

    function extOf(path) {
        var name = String(path || '').split(/[\\/]/).pop() || '';
        var dot = name.lastIndexOf('.');
        return dot > 0 ? name.slice(dot).toLowerCase() : '';
    }

    var CATEGORY_LABELS = {
        dir: '文件夹', image: '图片', audio: '音频', video: '视频', pdf: 'PDF 文档',
        markdown: 'Markdown', json: 'JSON', csv: '表格', html: 'HTML',
        text: '文本 / 代码', binary: '二进制', unknown: '其他文件'
    };

    var CATEGORY_ICONS = {
        dir: 'folder', image: '🖼️', audio: '🎵', video: '🎬', pdf: '📕',
        markdown: 'md', json: '{ }', csv: '📊', html: '🌐',
        text: '📄', binary: '⚙️', unknown: '📎'
    };

    function categoryLabel(category) {
        return CATEGORY_LABELS[category] || '文件';
    }

    /** 返回 DirPanel 可识别的内置图标名或纯文本图标。 */
    function categoryIcon(entry, isDir) {
        if (isDir) { return 'folder'; }
        var category = (entry && entry.category) || '';
        if (entry && entry.isImage) { category = 'image'; }
        if (entry && entry.isMd) { category = 'markdown'; }
        return CATEGORY_ICONS[category] || '📄';
    }

    function pickChildPath(parent, name) {
        var base = String(parent || '').replace(/[\\/]+$/, '');
        var sep = /^[A-Za-z]:\//.test(base) || base.indexOf('/') === 0 ? '/' : '\\';
        if (!base) { return String(name || ''); }
        return base + sep + name;
    }

    function parentDir(path) {
        var value = String(path || '').replace(/[\\/]+$/, '');
        var pos = Math.max(value.lastIndexOf('/'), value.lastIndexOf('\\'));
        if (pos <= 0) { return value; }
        // Windows 盘符根 C:\foo -> C:\
        if (pos === 2 && /^[A-Za-z]:[\\/]/.test(value)) { return value.slice(0, 3); }
        return value.slice(0, pos);
    }

    function stateFromSearch(search) {
        var params = new URLSearchParams(search || '');
        return {
            path: params.get('path') || params.get('dir') || '',
            mode: params.get('mode') === 'edit' ? 'edit' : 'preview'
        };
    }

    function buildBrowserUrl(baseUrl, path, mode) {
        var url = new URL(baseUrl);
        if (path) { url.searchParams.set('path', path); }
        else { url.searchParams.delete('path'); }
        url.searchParams.delete('dir');
        if (mode === 'edit') { url.searchParams.set('mode', 'edit'); }
        else { url.searchParams.delete('mode'); }
        return url.toString();
    }

    /** 给无法带自定义请求头的媒体 URL 附加访问令牌。 */
    function rawUrlWithToken(url, token) {
        var value = String(url || '');
        if (!value || !token) { return value; }
        return value + (value.indexOf('?') >= 0 ? '&' : '?') +
            'token=' + encodeURIComponent(token);
    }

    /** 将 Markdown 中的相对资源解析为文件浏览器绝对路径（忽略外链与锚点）。 */
    function resolveRelativeAsset(baseFile, relPath) {
        var value = String(relPath || '').trim();
        if (!value || /^(?:[a-z][a-z0-9+.-]*:|\/|\\\\|#)/i.test(value)) {
            return '';
        }
        var clean = value.split(/[?#]/)[0];
        if (/^[A-Za-z]:/.test(clean)) { return ''; }
        var base = parentDir(baseFile);
        var parts = clean.split(/[\\/]/);
        var sep = /^[A-Za-z]:\//.test(base) || base.indexOf('/') === 0 ? '/' : '\\';
        var stack = base.split(/[\\/]/);
        for (var i = 0; i < parts.length; i++) {
            var part = parts[i];
            if (!part || part === '.') { continue; }
            if (part === '..') { stack.pop(); }
            else { stack.push(part); }
        }
        return stack.join(sep);
    }

    var CODE_KEYWORDS = (
        'abstract|and|as|async|await|break|case|catch|class|const|continue|def|default|' +
        'del|do|elif|else|export|extends|finally|for|from|function|global|if|import|in|' +
        'interface|let|lambda|new|nonlocal|not|or|package|pass|private|protected|public|' +
        'raise|return|static|struct|super|switch|this|throw|try|type|var|void|while|with|yield|' +
        'true|false|null|None|True|False|print|SELECT|FROM|WHERE|INSERT|UPDATE|DELETE|CREATE|TABLE|' +
        'AND|OR|ORDER|BY|GROUP|JOIN|LIMIT|VALUES|SET'
    );
    var TOKEN_RE = new RegExp(
        '(\\/\\/[^\\n]*|#[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/|<!--[\\s\\S]*?-->)' +
        '|("(?:\\\\.|[^"\\\\\\n])*"|\'(?:\\\\.|[^\'\\\\\\n])*\'|`(?:\\\\.|[^`\\\\])*`)' +
        '|(\\b(?:' + CODE_KEYWORDS + ')\\b)' +
        '|(\\b\\d+(?:\\.\\d+)?\\b)',
        'g'
    );

    /** 轻量语法着色：先切分再对每段转义，避免 HTML 注入与标签嵌套错乱。 */
    function highlightCode(text, ext) {
        var source = String(text || '');
        var lower = String(ext || '').toLowerCase();
        var isHashComment = ['.py', '.sh', '.bash', '.zsh', '.yaml', '.yml', '.toml', '.ini', '.conf', '.env'].indexOf(lower) >= 0;
        var out = '';
        var last = 0;
        TOKEN_RE.lastIndex = 0;
        var match;
        while ((match = TOKEN_RE.exec(source)) !== null) {
            if (match.index > last) { out += escapeHtml(source.slice(last, match.index)); }
            var token = match[0];
            if (match[1] && isHashComment && /^#[0-9a-fA-F]{3,8}$/.test(token)) {
                out += escapeHtml(token);
            } else if (match[1]) {
                out += '<span class="fb-comment">' + escapeHtml(token) + '</span>';
            } else if (match[2]) {
                out += '<span class="fb-str">' + escapeHtml(token) + '</span>';
            } else if (match[3]) {
                out += '<span class="fb-kw">' + escapeHtml(token) + '</span>';
            } else {
                out += '<span class="fb-num">' + escapeHtml(token) + '</span>';
            }
            last = match.index + token.length;
        }
        if (last < source.length) { out += escapeHtml(source.slice(last)); }
        return out;
    }

    /** 解析 CSV / TSV（支持引号字段），返回表头与数据行。 */
    function parseCsv(text, delimiter) {
        var source = String(text || '');
        var sep = delimiter;
        if (!sep) {
            var firstLine = source.split(/\r?\n/, 1)[0] || '';
            var commas = (firstLine.match(/,/g) || []).length;
            var tabs = (firstLine.match(/\t/g) || []).length;
            sep = tabs > commas ? '\t' : ',';
        }
        var rows = [];
        var row = [];
        var field = '';
        var quoted = false;
        for (var i = 0; i < source.length && rows.length <= MAX_PREVIEW_ROWS; i++) {
            var ch = source.charAt(i);
            if (quoted) {
                if (ch === '"') {
                    if (source.charAt(i + 1) === '"') { field += '"'; i++; }
                    else { quoted = false; }
                } else {
                    field += ch;
                }
            } else if (ch === '"' && field === '') {
                quoted = true;
            } else if (ch === sep) {
                row.push(field);
                field = '';
            } else if (ch === '\n' || ch === '\r') {
                if (ch === '\r' && source.charAt(i + 1) === '\n') { i++; }
                row.push(field);
                rows.push(row);
                row = [];
                field = '';
            } else {
                field += ch;
            }
        }
        if (field !== '' || row.length) {
            row.push(field);
            rows.push(row);
        }
        var headers = rows.length ? rows[0].slice(0, MAX_PREVIEW_COLS) : [];
        var body = rows.slice(1).map(function (r) { return r.slice(0, MAX_PREVIEW_COLS); });
        return {
            delimiter: sep === '\t' ? 'TSV' : 'CSV',
            headers: headers,
            rows: body,
            truncated: rows.length > MAX_PREVIEW_ROWS
        };
    }

    function renderCsvTable(text) {
        var parsed = parseCsv(text);
        var html = '<div class="fb-table-wrap">';
        html += '<p class="fb-table-note">' + parsed.delimiter + ' · ' + parsed.rows.length + ' 行' +
            (parsed.truncated ? '（已截断到前 ' + MAX_PREVIEW_ROWS + ' 行）' : '') + '</p>';
        html += '<table class="fb-table"><thead><tr>';
        for (var c = 0; c < parsed.headers.length; c++) {
            html += '<th>' + escapeHtml(parsed.headers[c]) + '</th>';
        }
        html += '</tr></thead><tbody>';
        for (var r = 0; r < parsed.rows.length; r++) {
            html += '<tr>';
            for (var k = 0; k < parsed.headers.length; k++) {
                html += '<td>' + escapeHtml(parsed.rows[r][k] === undefined ? '' : parsed.rows[r][k]) + '</td>';
            }
            html += '</tr>';
        }
        html += '</tbody></table></div>';
        return html;
    }

    /** 递归渲染 JSON 折叠树（限制节点数与深度，避免大 JSON 卡顿）。 */
    function renderJsonTree(value) {
        var count = 0;
        function node(val, depth, key) {
            count++;
            var prefix = key === null ? '' : '<span class="fb-json-key">' + escapeHtml(key) + '</span>: ';
            if (val === null || typeof val !== 'object' || count > MAX_JSON_NODES || depth >= MAX_JSON_DEPTH) {
                var cls = val === null ? 'fb-json-null' :
                    (typeof val === 'number' || typeof val === 'boolean' ? 'fb-json-num' : 'fb-json-str');
                return prefix + '<span class="' + cls + '">' + escapeHtml(JSON.stringify(val)) + '</span>';
            }
            var isArray = Array.isArray(val);
            var keys = isArray ? val.map(function (_, i) { return String(i); }) : Object.keys(val);
            var open = prefix + '<summary>' + (isArray ? '[' : '{') + ' <span class="fb-json-null">' +
                keys.length + (isArray ? ' items' : ' keys') + '</span> ' + (isArray ? ']' : '}') + '</summary>';
            var children = '';
            for (var i = 0; i < keys.length && count < MAX_JSON_NODES; i++) {
                children += '<div>' + node(val[isArray ? Number(keys[i]) : keys[i]], depth + 1, keys[i]) + '</div>';
            }
            return prefix + '<details open>' + open + children + '</details>';
        }
        return '<div class="fb-json-tree">' + node(value, 0, null) +
            (count >= MAX_JSON_NODES ? '<p class="fb-table-note">节点过多，已截断树形展示，可切换源码查看。</p>' : '') +
            '</div>';
    }

    function renderMarkdownHtml(content, baseFile) {
        var md = global.markdownit ? global.markdownit({ html: false, linkify: false, breaks: false }) : null;
        if (md && global.markdownitTaskLists) {
            md.use(global.markdownitTaskLists, { enabled: true, label: true });
        }
        var html = md ? md.render(String(content || '')) :
            (global.MarkdownTool ? global.MarkdownTool.renderMarkdown(String(content || '')) :
                '<pre class="fb-code-pre">' + escapeHtml(content) + '</pre>');
        if (!baseFile) { return html; }
        // 把相对图片/链接指向文件浏览器的直出接口，便于预览同目录附件
        return html.replace(/(src|href)="([^"]+)"/g, function (full, attr, value) {
            var target = resolveRelativeAsset(baseFile, value);
            if (!target) { return full; }
            var normalized = target.replace(/\\/g, '/');
            var isMd = /\.(md|markdown|mdx)$/i.test(normalized);
            var url = isMd && attr === 'href' ?
                'file-browser.html?path=' + encodeURIComponent(normalized) :
                '/api/files/raw?path=' + encodeURIComponent(normalized);
            var dl = !isMd && attr === 'href' ?
                ' download="' + escapeHtml(value.split(/[\\/]/).pop()) + '"' : '';
            return attr + '="' + escapeHtml(url) + '"' + dl;
        });
    }

    // ------------------------------------------------------------------ 页面逻辑

    function initFileBrowser() {
        var app = document.getElementById('fbApp');
        if (!app) { return; }

        var $ = function (id) { return document.getElementById(id); };
        var state = {
            dir: '', file: null, content: '', mode: 'preview',
            dirty: false, zoom: false, subView: '', dirData: null
        };
        var token = global.DuckCgi ? global.DuckCgi.currentToken() : '';
        var apiRequest = global.DuckCgi ? global.DuckCgi.apiRequest : function () {
            return Promise.reject(new Error('cgi-api.js 未加载'));
        };

        function setStatus(message, isError) {
            var el = $('fbStatus');
            el.textContent = message || '';
            el.classList.toggle('error', !!isError);
        }

        function currentPath() {
            return state.file ? state.file.path : state.dir;
        }

        function syncUrl() {
            try {
                var next = buildBrowserUrl(window.location.href, currentPath(),
                    state.mode === 'edit' ? 'edit' : 'preview');
                window.history.replaceState(null, '', next);
            } catch (e) {}
        }

        function rawUrl(pathOrUrl) {
            var value = String(pathOrUrl || '');
            if (value.indexOf('/api/files/raw') !== 0) {
                value = '/api/files/raw?path=' + encodeURIComponent(value.replace(/\\/g, '/'));
            }
            return rawUrlWithToken(value, token);
        }

        function downloadHref(path) {
            return rawUrlWithToken('/api/files/raw?path=' + encodeURIComponent(String(path || '').replace(/\\/g, '/')) +
                '&download=1', token);
        }

        var topbar = new global.Topbar($('fbTopbar'), {
            brand: '📂 文件浏览器',
            items: [
                { id: 'fbPathChip', text: '未打开', variant: 'chip', title: '当前路径' },
                { id: 'fbKindChip', text: '', variant: 'badge' }
            ],
            actions: [
                { id: 'fbBtnUp', text: '上一级', title: '回到上一级目录 (Alt+↑)' },
                { id: 'fbBtnRefresh', text: '刷新', title: '刷新当前目录或文件' },
                { id: 'fbBtnDownload', text: '下载', title: '下载当前文件', hidden: true },
                { id: 'fbBtnExternal', text: '其他工具', title: '用 Markdown / CSV 工具打开', hidden: true },
                { id: 'fbBtnCopy', text: '复制路径', title: '复制当前文件或目录路径' },
                { id: 'fbBtnEdit', text: '编辑', title: '切换到文本编辑' },
                { id: 'fbBtnSave', text: '保存', variant: 'primary', title: '保存修改 (Ctrl+S)', hidden: true }
            ]
        });

        function promptName(title, defaultValue) {
            return new Promise(function (resolve) {
                var modal = $('fbNameModal');
                var input = $('fbNameInput');
                $('fbModalTitle').textContent = title;
                input.value = defaultValue || '';
                modal.hidden = false;
                input.focus();
                input.select();
                function finish(value) {
                    modal.hidden = true;
                    input.onkeydown = null;
                    $('fbNameOk').onclick = null;
                    $('fbNameCancel').onclick = null;
                    resolve(value);
                }
                $('fbNameOk').onclick = function () { finish(input.value.trim() || null); };
                $('fbNameCancel').onclick = function () { finish(null); };
                input.onkeydown = function (e) {
                    if (e.key === 'Enter') { finish(input.value.trim() || null); }
                    if (e.key === 'Escape') { finish(null); }
                };
            });
        }

        function renderInfo() {
            var box = $('fbInfo');
            var html = '';
            if (state.file) {
                var f = state.file;
                var pairs = [
                    ['名称', f.name],
                    ['类型', categoryLabel(f.category) + (f.ext ? ' (' + f.ext + ')' : '')],
                    ['大小', formatSize(f.size)],
                    ['修改', formatTime(f.mtime)],
                    ['MIME', f.mime || '—'],
                    ['编码', f.encoding || '—'],
                    ['行数', f.lines === undefined ? '—' : String(f.lines)],
                    ['完整路径', f.path]
                ];
                html += '<div class="fb-info-group"><div class="fb-info-heading">文件信息</div>';
                for (var i = 0; i < pairs.length; i++) {
                    html += '<div class="fb-kv"><span class="fb-kv-key">' + escapeHtml(pairs[i][0]) +
                        '</span><span class="fb-kv-val">' + escapeHtml(pairs[i][1] || '—') + '</span></div>';
                }
                html += '</div>';
            }
            var data = state.dirData;
            if (data) {
                var stats = data.stats || { dirs: 0, files: 0, bytes: 0 };
                html += '<div class="fb-info-group"><div class="fb-info-heading">当前目录</div>';
                html += kvRow('目录数', String(stats.dirs));
                html += kvRow('文件数', String(stats.files));
                html += kvRow('合计大小', formatSize(stats.bytes));
                html += kvRow('条目上限', String(data.maxEntries || 2000));
                if (data.truncated) {
                    html += '<p class="fb-table-note">目录条目超过上限，仅显示前 ' + data.maxEntries + ' 项。</p>';
                }
                var counts = {};
                (data.entries || []).forEach(function (e) {
                    if (!e.isDir) { counts[e.category] = (counts[e.category] || 0) + 1; }
                });
                var cats = Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; });
                if (cats.length) {
                    html += '<div class="fb-info-heading" style="margin-top:12px">文件类型分布</div>';
                    cats.forEach(function (cat) {
                        var pct = Math.max(4, Math.round(counts[cat] * 100 / Math.max(1, stats.files)));
                        html += '<div class="fb-stat-row"><span>' + escapeHtml(categoryLabel(cat)) +
                            '</span><strong>' + counts[cat] + '</strong></div>' +
                            '<div class="fb-category-bar" style="width:' + pct + '%"></div>';
                    });
                }
                html += '</div>';
            }
            box.innerHTML = html || '<div class="fb-info-heading">暂无信息</div>';
        }

        function kvRow(k, v) {
            return '<div class="fb-kv"><span class="fb-kv-key">' + escapeHtml(k) +
                '</span><span class="fb-kv-val">' + escapeHtml(v) + '</span></div>';
        }

        function renderEmpty(title, hint) {
            $('fbViewTitle').textContent = '预览';
            $('fbViewMeta').textContent = '';
            $('fbViewActions').innerHTML = '';
            $('fbContent').innerHTML = '<div class="fb-empty-state"><div class="fb-empty-icon">📂</div>' +
                '<div class="fb-empty-title">' + escapeHtml(title) + '</div>' +
                '<div class="fb-empty-hint">' + escapeHtml(hint) + '</div></div>';
        }

        function renderEditor(data) {
            $('fbContent').innerHTML = '<textarea class="fb-editor" id="fbEditor" spellcheck="false">' +
                escapeHtml(state.content) + '</textarea>';
            var editor = $('fbEditor');
            editor.addEventListener('input', function () {
                state.content = editor.value;
                if (!state.dirty) { state.dirty = true; setStatus('已修改，Ctrl+S 保存'); }
            });
            editor.focus();
        }

        function renderFile(data) {
            state.file = data;
            state.content = typeof data.content === 'string' ? data.content : '';
            state.dirty = false;
            state.zoom = false;
            if (state.mode === 'edit' && !data.editable) { state.mode = 'preview'; }
            if (state.subView === 'jsonTree' && data.category !== 'json') { state.subView = ''; }
            if (state.subView === 'csvTable' && data.category !== 'csv') { state.subView = ''; }
            if (state.subView === 'htmlPreview' && data.category !== 'html') { state.subView = ''; }

            $('fbViewTitle').textContent = data.name;
            $('fbViewMeta').textContent = categoryLabel(data.category) + ' · ' + formatSize(data.size) +
                (data.encoding ? ' · ' + data.encoding : '');
            topbar.setText('fbPathChip', data.path);
            topbar.setText('fbKindChip', categoryLabel(data.category));
            topbar.setVisible('fbBtnDownload', true);
            topbar.setVisible('fbBtnExternal', true);
            topbar.setVisible('fbBtnSave', !!data.editable);
            topbar.setActive(state.mode === 'edit' ? 'fbBtnEdit' : '');

            var actions = [];
            if (data.kind === 'media' && data.category === 'image') {
                actions.push('<button class="fb-view-btn" id="fbBtnZoom" type="button">' +
                    (state.zoom ? '适应窗口' : '原始尺寸') + '</button>');
            }
            if (data.category === 'json') {
                actions.push('<button class="fb-view-btn' + (state.subView === 'jsonTree' ? ' active' : '') +
                    '" id="fbBtnJson" type="button">' + (state.subView === 'jsonTree' ? '源码' : '树形') + '</button>');
            }
            if (data.category === 'csv') {
                actions.push('<button class="fb-view-btn' + (state.subView === 'csvTable' ? ' active' : '') +
                    '" id="fbBtnCsv" type="button">' + (state.subView === 'csvTable' ? '源码' : '表格') + '</button>');
            }
            if (data.category === 'html') {
                actions.push('<button class="fb-view-btn' + (state.subView === 'htmlPreview' ? ' active' : '') +
                    '" id="fbBtnHtml" type="button">' + (state.subView === 'htmlPreview' ? '源码' : '页面预览') + '</button>');
            }
            if (data.editable) {
                actions.push('<button class="fb-view-btn' + (state.mode === 'edit' ? ' active' : '') +
                    '" id="fbBtnMode" type="button">' + (state.mode === 'edit' ? '预览' : '编辑') + '</button>');
            }
            $('fbViewActions').innerHTML = actions.join('');

            var content = $('fbContent');
            if (state.mode === 'edit' && data.editable) {
                renderEditor(data);
            } else if (data.kind === 'media' && !data.tooLarge) {
                var url = rawUrl(data.url);
                if (data.category === 'image') {
                    content.innerHTML = '<div class="fb-media-view"><img id="fbMediaImg" src="' +
                        escapeHtml(url) + '" alt="' + escapeHtml(data.name) + '"' +
                        (state.zoom ? ' class="fb-zoom-raw"' : '') + '></div>';
                } else if (data.category === 'audio') {
                    content.innerHTML = '<div class="fb-media-view"><audio controls src="' +
                        escapeHtml(url) + '"></audio></div>';
                } else if (data.category === 'video') {
                    content.innerHTML = '<div class="fb-media-view"><video controls src="' +
                        escapeHtml(url) + '"></video></div>';
                } else {
                    content.innerHTML = '<iframe class="fb-pdf-frame" src="' + escapeHtml(url) +
                        '" title="' + escapeHtml(data.name) + '"></iframe>';
                }
            } else if (data.kind === 'media' && data.tooLarge) {
                content.innerHTML = renderWarn(data.message || '媒体文件过大');
            } else if (data.kind === 'oversize') {
                content.innerHTML = renderWarn(data.message || '文件超过预览上限');
            } else if (data.kind === 'binary') {
                content.innerHTML = '<div class="fb-warn">这是二进制文件，无法按文本解码；以下为前 4 KB 的十六进制预览。</div>' +
                    '<pre class="fb-hex">' + escapeHtml(data.preview || '') + '</pre>';
            } else if (data.category === 'markdown') {
                if (state.subView === 'jsonTree' || state.subView === 'csvTable' || state.subView === 'htmlPreview') {
                    state.subView = '';
                }
                content.innerHTML = '<article class="fb-markdown">' +
                    renderMarkdownHtml(state.content, data.path) + '</article>';
            } else if (data.category === 'json' && state.subView === 'jsonTree') {
                try {
                    content.innerHTML = renderJsonTree(JSON.parse(state.content));
                } catch (e) {
                    content.innerHTML = renderWarn('JSON 解析失败：' + e.message);
                }
            } else if (data.category === 'csv' && state.subView === 'csvTable') {
                content.innerHTML = renderCsvTable(state.content);
            } else if (data.category === 'html' && state.subView === 'htmlPreview') {
                content.innerHTML = '<iframe class="fb-pdf-frame" sandbox="allow-scripts" srcdoc="' +
                    escapeHtml(state.content) + '" title="HTML 沙箱预览"></iframe>';
            } else {
                var lines = state.content.split('\n');
                var nos = [];
                for (var i = 1; i <= lines.length; i++) { nos.push(i); }
                content.innerHTML = '<div class="fb-code-wrap"><div class="fb-line-nos">' +
                    nos.join('\n') + '</div><pre class="fb-code-pre">' +
                    highlightCode(state.content, data.ext) + '</pre></div>';
            }
            if (data.truncated) {
                setStatus('文件较大，仅预览前 ' + (data.encoding ? '2 MB / 2000 行' : '4 KB'), true);
            } else {
                setStatus('已打开 ' + data.name);
            }
            renderInfo();
            syncUrl();
        }

        function renderWarn(message) {
            return '<div class="fb-warn">' + escapeHtml(message) +
                ' <a href="' + escapeHtml(downloadHref(state.file && state.file.path)) +
                '" download>点击下载原文件</a></div>';
        }

        function openFile(path) {
            return apiRequest('/api/files/read', { path: path }).then(function (data) {
                renderFile(data);
                dirPanel.setActive(data.path);
                return data;
            }).catch(function (err) {
                setStatus('读取失败: ' + err.message, true);
                return null;
            });
        }

        function showDirectory(data) {
            state.dir = data.dir;
            state.dirData = data;
            state.file = null;
            state.content = '';
            state.mode = 'preview';
            topbar.setText('fbPathChip', data.dir);
            topbar.setText('fbKindChip', '目录');
            topbar.setVisible('fbBtnDownload', false);
            topbar.setVisible('fbBtnExternal', false);
            topbar.setVisible('fbBtnSave', false);
            topbar.setActive('');
            renderEmpty(data.dir, '从左侧目录点击文件即可预览常见格式：图片、音视频、PDF、Markdown、JSON、CSV、HTML、代码与二进制文件。');
            renderInfo();
            syncUrl();
        }

        function goPath(rawPath) {
            var target = String(rawPath || '').trim();
            if (!target) { return Promise.resolve(null); }
            // 先尝试按目录浏览；失败则视为文件，打开其所在目录并加载文件
            // （不使用 dirPanel.browse 判断成败，它内部会吞掉请求错误）
            return apiRequest('/api/files/browse', {
                dir: target
            }).then(function (data) {
                state.dirData = data;
                dirPanel.render(data);
                return data;
            }).catch(function () {
                var parent = parentDir(target);
                return dirPanel.browse(parent).then(function () {
                    return openFile(target);
                });
            });
        }

        function refreshCurrent() {
            if (state.file) {
                return openFile(state.file.path);
            }
            return dirPanel.refresh();
        }

        function saveCurrent() {
            if (!state.file || !state.file.editable) { return Promise.resolve(); }
            return apiRequest('/api/files/save', {
                method: 'POST', body: { path: state.file.path, content: state.content }
            }).then(function (res) {
                state.dirty = false;
                setStatus('已保存 ' + res.size + ' 字节');
                return openFile(state.file.path);
            }).catch(function (err) {
                setStatus('保存失败: ' + err.message, true);
            });
        }

        var dirPanel = new global.DirPanel($('fbDirPanel'), {
            autoLoad: false,
            list: function (dir) {
                return apiRequest('/api/files/browse', { dir: dir || '' }).then(function (data) {
                    state.dirData = data;
                    return data;
                });
            }
        });

        dirPanel.on('dir', function (e) {
            state.dir = e.dir;
            topbar.setText('fbPathChip', state.file ? state.file.path : e.dir);
            if (!state.file) { showDirectory(state.dirData); }
        });
        dirPanel.on('open', function (e) { openFile(e.path); });
        dirPanel.on('newDir', function (e) {
            promptName('新建文件夹（位于 ' + e.dir + '）').then(function (name) {
                if (!name) { return; }
                apiRequest('/api/files/mkdir', { method: 'POST', body: { dir: e.dir, name: name } })
                    .then(function (res) {
                        setStatus('已创建文件夹 ' + res.name);
                        return dirPanel.refresh();
                    }).catch(function (err) { setStatus('创建失败: ' + err.message, true); });
            });
        });
        dirPanel.on('newFile', function (e) {
            promptName('新建文本文件（位于 ' + e.dir + '）', 'new.txt').then(function (name) {
                if (!name) { return; }
                var target = pickChildPath(e.dir, name);
                return apiRequest('/api/files/save', {
                    method: 'POST', body: { path: target, content: '' }
                }).then(function () {
                    return dirPanel.refresh();
                }).then(function () {
                    return openFile(target);
                }).catch(function (err) { setStatus('创建失败: ' + err.message, true); });
            });
        });

        topbar.on('action', function (e) {
            if (e.id === 'fbBtnUp') { dirPanel.up(); }
            else if (e.id === 'fbBtnRefresh') { refreshCurrent(); }
            else if (e.id === 'fbBtnDownload' && state.file) {
                var a = document.createElement('a');
                a.href = downloadHref(state.file.path);
                a.download = state.file.name;
                document.body.appendChild(a);
                a.click();
                document.body.removeChild(a);
            } else if (e.id === 'fbBtnExternal' && state.file) {
                var target = state.file.category === 'csv' ?
                    '../pages/csv.html?path=' : '../pages/markdown.html?path=';
                window.open(target + encodeURIComponent(state.file.path), '_blank');
            } else if (e.id === 'fbBtnCopy') {
                var path = currentPath();
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    navigator.clipboard.writeText(path).then(function () { setStatus('已复制路径'); },
                        function () { setStatus('复制失败', true); });
                } else {
                    setStatus('路径: ' + path);
                }
            } else if (e.id === 'fbBtnEdit' && state.file && state.file.editable) {
                state.mode = state.mode === 'edit' ? 'preview' : 'edit';
                renderFile(state.file);
            } else if (e.id === 'fbBtnSave') {
                saveCurrent();
            }
        });

        $('fbViewActions').addEventListener('click', function (e) {
            var btn = e.target.closest('.fb-view-btn');
            if (!btn || !state.file) { return; }
            var id = btn.id;
            if (id === 'fbBtnZoom') { state.zoom = !state.zoom; renderFile(state.file); }
            else if (id === 'fbBtnJson') { state.subView = state.subView === 'jsonTree' ? '' : 'jsonTree'; renderFile(state.file); }
            else if (id === 'fbBtnCsv') { state.subView = state.subView === 'csvTable' ? '' : 'csvTable'; renderFile(state.file); }
            else if (id === 'fbBtnHtml') { state.subView = state.subView === 'htmlPreview' ? '' : 'htmlPreview'; renderFile(state.file); }
            else if (id === 'fbBtnMode') {
                state.mode = state.mode === 'edit' ? 'preview' : 'edit';
                renderFile(state.file);
            }
        });

        document.addEventListener('keydown', function (e) {
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && state.mode === 'edit') {
                e.preventDefault();
                saveCurrent();
            } else if (e.altKey && e.key === 'ArrowUp') {
                e.preventDefault();
                dirPanel.up();
            }
        });

        // 启动：读取 ?path=，支持目录与文件
        var initial = stateFromSearch(window.location.search);
        state.mode = initial.mode;
        dirPanel.browse('').then(function () {
            if (initial.path) { return goPath(initial.path, true); }
            return null;
        }).catch(function (err) { setStatus('加载失败: ' + err.message, true); });
    }

    var api = {
        escapeHtml: escapeHtml, formatSize: formatSize, formatTime: formatTime,
        extOf: extOf, categoryLabel: categoryLabel, categoryIcon: categoryIcon,
        pickChildPath: pickChildPath, parentDir: parentDir,
        stateFromSearch: stateFromSearch, buildBrowserUrl: buildBrowserUrl,
        rawUrlWithToken: rawUrlWithToken, resolveRelativeAsset: resolveRelativeAsset,
        highlightCode: highlightCode, parseCsv: parseCsv, renderCsvTable: renderCsvTable,
        renderJsonTree: renderJsonTree, renderMarkdownHtml: renderMarkdownHtml,
        init: initFileBrowser
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        global.FileBrowser = api;
    }

    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', initFileBrowser);
        } else {
            initFileBrowser();
        }
    }
})(typeof window !== 'undefined' ? window : globalThis);
