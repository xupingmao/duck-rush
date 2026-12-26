/**
 * duck-uuid Web 界面逻辑：通过 /api/wsgi/uuid_api.py 与 CLI 共用核心。
 *
 * 资源定位由 URL 查询参数表达：?version=4&format=canonical&count=1&namespace=dns&name=...&node=...&inspect=...
 * 纯逻辑函数同时导出到 window.UuidApp 与 module.exports，便于 Node 单元测试。
 */
(function (global) {
    'use strict';

    var VALID_VERSIONS = [1, 3, 4, 5, 7];
    var VALID_FORMATS = ['canonical', 'upper', 'urn', 'hex', 'braces'];
    var VALID_NAMESPACES = ['dns', 'url', 'oid', 'x500', 'custom'];
    var MIN_COUNT = 1;
    var MAX_COUNT = 1000;
    var MAX_NAME_CHARS = 4096;
    var MAX_NODE_CHARS = 32;
    var MAX_INSPECT_CHARS = 128 * 1024;

    var DEFAULT_STATE = {
        version: 4,
        format: 'canonical',
        count: 1,
        namespace: 'dns',
        customNamespace: '',
        name: '',
        node: '',
        inspect: ''
    };

    /** 夹逼并规范化参数，防止非法值被发送到后端。 */
    function normalizeOptions(state) {
        var src = state || {};
        var version = Number(src.version);
        if (VALID_VERSIONS.indexOf(version) < 0) { version = 4; }
        var format = String(src.format || 'canonical').toLowerCase();
        if (VALID_FORMATS.indexOf(format) < 0) { format = 'canonical'; }
        var count = parseInt(src.count, 10);
        if (isNaN(count)) { count = 1; }
        count = Math.max(MIN_COUNT, Math.min(MAX_COUNT, count));
        var namespace = String(src.namespace || 'dns').toLowerCase();
        if (VALID_NAMESPACES.indexOf(namespace) < 0) { namespace = 'dns'; }
        return {
            version: version,
            format: format,
            count: count,
            namespace: namespace,
            customNamespace: String(src.customNamespace || '').trim().slice(0, 128),
            name: String(src.name || '').slice(0, MAX_NAME_CHARS),
            node: String(src.node || '').trim().slice(0, MAX_NODE_CHARS),
            inspect: String(src.inspect || '').slice(0, MAX_INSPECT_CHARS)
        };
    }

    /** 解析 URL 查询参数中的当前状态。 */
    function parseState(search) {
        var params = new URLSearchParams(String(search || '').replace(/^\?/, ''));
        return normalizeOptions({
            version: params.get('version'),
            format: params.get('format'),
            count: params.get('count'),
            namespace: params.get('namespace'),
            customNamespace: params.get('ns'),
            name: params.get('name'),
            node: params.get('node'),
            inspect: params.get('inspect')
        });
    }

    /** 由状态构造稳定的查询串（不含前置 ?），省略默认值。 */
    function buildQuery(state) {
        var opts = normalizeOptions(state);
        var params = new URLSearchParams();
        if (opts.version !== 4) { params.set('version', String(opts.version)); }
        if (opts.format !== 'canonical') { params.set('format', opts.format); }
        if (opts.count !== 1) { params.set('count', String(opts.count)); }
        if (opts.namespace !== 'dns') { params.set('namespace', opts.namespace); }
        if (opts.namespace === 'custom' && opts.customNamespace) { params.set('ns', opts.customNamespace); }
        if (opts.name) { params.set('name', opts.name); }
        if (opts.node) { params.set('node', opts.node); }
        if (opts.inspect) { params.set('inspect', opts.inspect); }
        return params.toString();
    }

    /** 把命名空间选择转换为后端参数（custom 时取自定义 UUID）。 */
    function namespaceParam(state) {
        var opts = normalizeOptions(state);
        return opts.namespace === 'custom' ? opts.customNamespace : opts.namespace;
    }

    /** 按行拆分待解析文本，忽略空行。 */
    function splitLines(text) {
        return String(text || '').split(/\r?\n/)
            .map(function (line) { return line.trim(); })
            .filter(function (line) { return line.length > 0; });
    }

    /** 转义 HTML 文本。 */
    function escapeHtml(text) {
        return String(text === null || text === undefined ? '' : text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    /** 把解析结果拼为一行简洁描述（纯函数，便于单测）。 */
    function describeItem(item) {
        if (!item) { return ''; }
        var parts = [item.canonical, 'v' + item.version, item.format];
        if (item.timestamp) { parts.push('time=' + item.timestamp); }
        if (item.node) { parts.push('node=' + item.node); }
        if (item.rfc4122 === false) { parts.push('variant=' + item.variant); }
        return parts.join(' | ');
    }

    var api = {
        DEFAULT_STATE: DEFAULT_STATE,
        normalizeOptions: normalizeOptions,
        parseState: parseState,
        buildQuery: buildQuery,
        namespaceParam: namespaceParam,
        splitLines: splitLines,
        escapeHtml: escapeHtml,
        describeItem: describeItem
    };

    global.UuidApp = api;
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }

    if (typeof document === 'undefined') { return; }

    /** 浏览器侧交互。 */
    function init() {
        function byId(id) { return document.getElementById(id); }
        var state = parseState(global.location && global.location.search);

        var els = {
            uuidInfo: byId('uuidInfo'),
            error: byId('uuidError'),
            toast: byId('uuidToast'),
            btnTheme: byId('btnTheme'),
            btnRefresh: byId('btnRefresh'),
            genForm: byId('genForm'),
            selVersion: byId('selVersion'),
            selFormat: byId('selFormat'),
            inpCount: byId('inpCount'),
            nameFields: byId('nameFields'),
            selNamespace: byId('selNamespace'),
            customNsField: byId('customNsField'),
            inpCustomNs: byId('inpCustomNs'),
            inpName: byId('inpName'),
            nodeFields: byId('nodeFields'),
            inpNode: byId('inpNode'),
            btnGenerate: byId('btnGenerate'),
            btnCopyAll: byId('btnCopyAll'),
            btnClearGen: byId('btnClearGen'),
            genMeta: byId('genMeta'),
            genResults: byId('genResults'),
            inspectForm: byId('inspectForm'),
            btnInspect: byId('btnInspect'),
            inpInspect: byId('inpInspect'),
            inspectMeta: byId('inspectMeta'),
            inspectResults: byId('inspectResults'),
            btnClearInspect: byId('btnClearInspect')
        };

        var generated = [];
        var toastTimer = null;

        var tbNode = document.querySelector('[data-topbar]');
        if (tbNode && !tbNode.querySelector('.tb-root') && global.Topbar) {
            new global.Topbar(tbNode, global.Topbar.optionsFromAttributes(tbNode));
        }

        function showToast(message, isError) {
            els.toast.textContent = message;
            els.toast.className = 'uuid-toast' + (isError ? ' error' : '');
            els.toast.hidden = false;
            if (toastTimer) { clearTimeout(toastTimer); }
            toastTimer = setTimeout(function () { els.toast.hidden = true; }, 2500);
        }

        function showError(message) {
            if (!message) {
                els.error.hidden = true;
                els.error.textContent = '';
                return;
            }
            var hint = /Failed to fetch|NetworkError|Unexpected token|JSON/i.test(message)
                ? '（请确认以 HTTP 模式启动工具中心：python duck_rush/web-tools/duck-web-tools.py --http）'
                : '';
            els.error.textContent = message + hint;
            els.error.hidden = false;
        }

        function syncUrl() {
            try {
                var params = new URLSearchParams(global.location.search);
                var token = params.get('token');
                var query = buildQuery(state);
                if (token) { query += (query ? '&' : '') + 'token=' + encodeURIComponent(token); }
                var next = global.location.pathname + (query ? '?' + query : '') + global.location.hash;
                global.history.replaceState(null, '', next);
            } catch (e) {}
            els.uuidInfo.textContent = 'v' + state.version + ' · ' + state.format;
        }

        function applyState() {
            els.selVersion.value = String(state.version);
            els.selFormat.value = state.format;
            els.inpCount.value = String(state.count);
            els.selNamespace.value = state.namespace;
            els.inpCustomNs.value = state.customNamespace;
            els.inpName.value = state.name;
            els.inpNode.value = state.node;
            els.inpInspect.value = state.inspect;
            var isNamed = state.version === 3 || state.version === 5;
            els.nameFields.hidden = !isNamed;
            els.customNsField.hidden = state.namespace !== 'custom';
            els.nodeFields.hidden = state.version !== 1;
        }

        function readState() {
            state = normalizeOptions({
                version: els.selVersion.value,
                format: els.selFormat.value,
                count: els.inpCount.value,
                namespace: els.selNamespace.value,
                customNamespace: els.inpCustomNs.value,
                name: els.inpName.value,
                node: els.inpNode.value,
                inspect: els.inpInspect.value
            });
            applyState();
            syncUrl();
            return state;
        }

        function copyText(text) {
            if (global.navigator && global.navigator.clipboard && global.navigator.clipboard.writeText) {
                global.navigator.clipboard.writeText(text).then(function () {
                    showToast('已复制到剪贴板');
                }).catch(function () {
                    fallbackCopy(text);
                });
            } else {
                fallbackCopy(text);
            }
        }

        function fallbackCopy(text) {
            var area = document.createElement('textarea');
            area.value = text;
            area.style.position = 'fixed';
            area.style.opacity = '0';
            document.body.appendChild(area);
            area.select();
            try {
                document.execCommand('copy');
                showToast('已复制到剪贴板');
            } catch (e) {
                showToast('复制失败，请手动选中复制', true);
            }
            document.body.removeChild(area);
        }

        function makeResultRow(value, meta, isError, copyValue) {
            var row = document.createElement('div');
            row.className = 'uuid-row' + (isError ? ' error' : '');
            var text = document.createElement('span');
            text.className = 'uuid-row-value';
            text.textContent = value;
            row.appendChild(text);
            if (meta) {
                var metaEl = document.createElement('span');
                metaEl.className = 'uuid-row-meta';
                metaEl.textContent = meta;
                row.appendChild(metaEl);
            }
            if (!isError && copyValue !== undefined) {
                var btn = document.createElement('button');
                btn.className = 'uuid-btn small';
                btn.type = 'button';
                btn.textContent = '复制';
                btn.addEventListener('click', function () { copyText(copyValue); });
                row.appendChild(btn);
            }
            return row;
        }

        function renderResults(container, rows) {
            container.innerHTML = '';
            if (!rows.length) {
                var empty = document.createElement('div');
                empty.className = 'uuid-empty';
                empty.textContent = '暂无结果';
                container.appendChild(empty);
                return;
            }
            rows.forEach(function (row) { container.appendChild(row); });
        }

        function callApi(spec) {
            if (!global.DuckCgi) {
                return Promise.reject(new Error('cgi-api.js 未加载'));
            }
            return global.DuckCgi.call(spec);
        }

        function doGenerate(e) {
            if (e) { e.preventDefault(); }
            var opts = readState();
            if ((opts.version === 3 || opts.version === 5) && !opts.name.trim()) {
                showError('v3 / v5 需要填写名称');
                showToast('请填写名称', true);
                return;
            }
            if (opts.version === 3 || opts.version === 5) {
                if (opts.namespace === 'custom' && !opts.customNamespace.trim()) {
                    showError('请填写自定义命名空间 UUID');
                    showToast('请填写自定义命名空间', true);
                    return;
                }
            }
            showError('');
            els.btnGenerate.disabled = true;
            var query = {
                action: 'generate',
                version: opts.version,
                count: opts.count,
                format: opts.format,
                namespace: namespaceParam(opts)
            };
            if (opts.name) { query.name = opts.name; }
            if (opts.node) { query.node = opts.node; }
            callApi({ script: 'uuid_api.py', method: 'GET', query: query }).then(function (data) {
                generated = data.uuids || [];
                var items = data.items || [];
                var rows = generated.map(function (value, index) {
                    return makeResultRow(value, describeItem(items[index]), false, value);
                });
                renderResults(els.genResults, rows);
                els.genMeta.textContent = '共 ' + generated.length + ' 项 · v' + opts.version + ' · ' + opts.format;
                els.btnCopyAll.disabled = generated.length === 0;
                els.btnClearGen.disabled = generated.length === 0;
                showToast('已生成 ' + generated.length + ' 个 UUID');
            }).catch(function (err) {
                showError(err.message);
                showToast('生成失败', true);
            }).then(function () {
                els.btnGenerate.disabled = false;
            });
        }

        function doInspect(e) {
            if (e) { e.preventDefault(); }
            var opts = readState();
            var lines = splitLines(opts.inspect);
            if (!lines.length) {
                showToast('请输入至少一个 UUID', true);
                return;
            }
            showError('');
            els.btnInspect.disabled = true;
            callApi({ script: 'uuid_api.py', method: 'POST', body: { action: 'inspect', text: lines.join('\n') } })
                .then(function (data) {
                    var rows = [];
                    (data.items || []).forEach(function (item) {
                        rows.push(makeResultRow(item.canonical, describeItem(item), false, item.canonical));
                    });
                    (data.errors || []).forEach(function (err) {
                        rows.push(makeResultRow(err.input + ' → ' + err.message, '', true));
                    });
                    renderResults(els.inspectResults, rows);
                    els.inspectMeta.textContent = '有效 ' + (data.items || []).length +
                        ' 项 · 错误 ' + (data.errors || []).length + ' 项';
                    if (data.errors && data.errors.length) {
                        showToast('解析完成，含 ' + data.errors.length + ' 条无效输入', true);
                    } else {
                        showToast('解析完成');
                    }
                }).catch(function (err) {
                    showError(err.message);
                    showToast('解析失败', true);
                }).then(function () {
                    els.btnInspect.disabled = false;
                });
        }

        function updateThemeLabel() {
            var current = document.documentElement.getAttribute('data-theme') || 'light';
            els.btnTheme.textContent = current === 'dark' ? '☀️ 浅色' : '🌙 深色';
        }

        function bindEvents() {
            els.genForm.addEventListener('submit', doGenerate);
            els.inspectForm.addEventListener('submit', doInspect);
            els.selVersion.addEventListener('change', function () {
                readState();
                if (state.version === 3 || state.version === 5) {
                    els.inpName.focus();
                }
            });
            [els.selFormat, els.inpCount, els.selNamespace, els.inpCustomNs, els.inpName, els.inpNode]
                .forEach(function (el) { el.addEventListener('change', readState); });

            els.btnCopyAll.addEventListener('click', function () {
                if (!generated.length) { return; }
                copyText(generated.join('\n'));
            });
            els.btnClearGen.addEventListener('click', function () {
                generated = [];
                renderResults(els.genResults, []);
                els.genMeta.textContent = '';
                els.btnCopyAll.disabled = true;
                els.btnClearGen.disabled = true;
            });
            els.btnClearInspect.addEventListener('click', function () {
                els.inpInspect.value = '';
                state.inspect = '';
                syncUrl();
                renderResults(els.inspectResults, []);
                els.inspectMeta.textContent = '';
            });
            els.btnRefresh.addEventListener('click', function () {
                state = Object.assign({}, DEFAULT_STATE);
                applyState();
                syncUrl();
                renderResults(els.genResults, []);
                renderResults(els.inspectResults, []);
                generated = [];
                els.genMeta.textContent = '';
                els.inspectMeta.textContent = '';
                els.btnCopyAll.disabled = true;
                els.btnClearGen.disabled = true;
                showError('');
                showToast('已重置');
            });
            els.btnTheme.addEventListener('click', function () {
                var current = document.documentElement.getAttribute('data-theme') || 'light';
                var next = current === 'dark' ? 'light' : 'dark';
                document.documentElement.setAttribute('data-theme', next);
                try { localStorage.setItem('shell_theme', next); } catch (e) {}
                updateThemeLabel();
                if (global.parent && global.parent !== global) {
                    global.parent.postMessage({ source: 'module', type: 'theme', theme: next }, '*');
                }
            });
        }

        applyState();
        updateThemeLabel();
        bindEvents();
        renderResults(els.genResults, []);
        renderResults(els.inspectResults, []);
        doGenerate();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
