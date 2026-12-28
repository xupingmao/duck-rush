/**
 * duck-fav Web 界面逻辑：通过 /api/wsgi/fav_api.py 与 CLI 共享 JSONL 收藏数据。
 *
 * 资源定位统一由 URL 查询参数表达：?q=<关键词>&mode=auto|regex|contains&filter=all|dir|file|missing&id=<id>
 * 纯逻辑函数同时导出到 window.FavApp 与 module.exports，便于 Node 单元测试。
 */
(function (global) {
    'use strict';

    var VALID_MODES = ['auto', 'regex', 'contains'];
    var VALID_FILTERS = ['all', 'dir', 'file', 'missing'];

    /** 解析 URL 查询参数中的资源定位状态。 */
    function parseState(search) {
        var params = new URLSearchParams(String(search || '').replace(/^\?/, ''));
        var mode = String(params.get('mode') || 'auto').toLowerCase();
        if (VALID_MODES.indexOf(mode) < 0) { mode = 'auto'; }
        var filter = String(params.get('filter') || 'all').toLowerCase();
        if (VALID_FILTERS.indexOf(filter) < 0) { filter = 'all'; }
        var rawId = parseInt(params.get('id') || '0', 10);
        return {
            q: params.get('q') || '',
            mode: mode,
            filter: filter,
            id: isNaN(rawId) || rawId < 0 ? 0 : rawId
        };
    }

    /** 由状态构造稳定的查询串（不含前置 ?），省略默认值。 */
    function buildQuery(state) {
        var params = new URLSearchParams();
        if (state && state.q) { params.set('q', state.q); }
        if (state && state.mode && state.mode !== 'auto') { params.set('mode', state.mode); }
        if (state && state.filter && state.filter !== 'all') { params.set('filter', state.filter); }
        if (state && state.id) { params.set('id', String(state.id)); }
        return params.toString();
    }

    /** 近似 Python re.compile 的括号平衡检查（JS 会把未闭合的 [ 当作字面量）。 */
    function hasBalancedDelimiters(text) {
        var pairs = { '[': ']', '(': ')', '{': '}' };
        var stack = [];
        for (var i = 0; i < text.length; i++) {
            var ch = text[i];
            if (ch === '\\') { i++; continue; }
            if (pairs[ch]) { stack.push(pairs[ch]); }
            else if (ch === ']' || ch === ')' || ch === '}') {
                if (stack.pop() !== ch) { return false; }
            }
        }
        return stack.length === 0;
    }

    /** 与后端一致的条目过滤逻辑（auto 模式下正则失败退化为子串匹配）。 */
    function filterItems(items, q, mode, filter) {
        var list = Array.isArray(items) ? items : [];
        var m = VALID_MODES.indexOf(mode) >= 0 ? mode : 'auto';
        var f = VALID_FILTERS.indexOf(filter) >= 0 ? filter : 'all';
        if (f !== 'all') {
            list = list.filter(function (item) { return item.kind === f; });
        }
        var text = String(q || '');
        if (!text) { return list; }
        if (m === 'contains') {
            return list.filter(function (item) {
                return String(item.path).toLowerCase().indexOf(text.toLowerCase()) >= 0;
            });
        }
        try {
            if (m === 'auto' && !hasBalancedDelimiters(text)) {
                throw new Error('unbalanced regex');
            }
            var rx = new RegExp(text, 'i');
            return list.filter(function (item) { return rx.test(String(item.path)); });
        } catch (e) {
            return list.filter(function (item) {
                return String(item.path).toLowerCase().indexOf(text.toLowerCase()) >= 0;
            });
        }
    }

    /** 转义 HTML 文本，避免路径中的特殊字符破坏 DOM。 */
    function escapeHtml(text) {
        return String(text === null || text === undefined ? '' : text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    /** 把多行输入拆成路径列表：每行一条，忽略空行。 */
    function splitPaths(text) {
        return String(text || '').split(/\r?\n/)
            .map(function (line) { return line.trim(); })
            .filter(function (line) { return line.length > 0; });
    }

    /** 格式化文件字节数。 */
    function formatSize(bytes) {
        if (typeof bytes !== 'number' || bytes < 0) { return ''; }
        if (bytes < 1024) { return bytes + ' B'; }
        var units = ['KB', 'MB', 'GB', 'TB'];
        var value = bytes / 1024;
        var i = 0;
        while (value >= 1024 && i < units.length - 1) { value /= 1024; i++; }
        return value.toFixed(1) + ' ' + units[i];
    }

    /** 按条目类型返回图标。 */
    function iconFor(kind) {
        if (kind === 'dir') { return '📁'; }
        if (kind === 'missing') { return '⚠️'; }
        return '📄';
    }

    /** 构造以指定目录为工作目录的 Web 终端页面地址。 */
    function terminalUrl(path) {
        return 'pages/terminal.html?cwd=' + encodeURIComponent(String(path || ''));
    }

    /** 构造相对于工具中心根目录的文件浏览器地址（供外壳 postMessage 导航）。 */
    function fileBrowserUrl(path) {
        return 'pages/file-browser.html?path=' + encodeURIComponent(String(path || ''));
    }

    /** 构造相对于收藏夹页面本身的文件浏览器 href（供 <a> 直接跳转 / 新标签打开）。 */
    function fileBrowserHref(path) {
        return fileBrowserUrl(path).replace(/^pages\//, '');
    }

    /**
     * 跳转到工具中心内的其他模块：
     * 内嵌于工具中心时由外壳 postMessage 驱动导航（target 相对工具中心根目录），
     * 独立打开时按当前页面所在目录修正相对路径后直接跳转。
     */
    function navigateToModule(win, target) {
        var top = win && win.top ? win.top : null;
        if (top && top !== win && top.postMessage) {
            top.postMessage({ source: 'module', type: 'navigate', url: target }, '*');
            return 'message';
        }
        if (win && win.location) {
            var href = String(win.location.href || '').replace(/[?#].*$/, '');
            var next = target;
            if (/^https?:\/\//i.test(href) && /^pages\//.test(target)) {
                var root = href.replace(/\/pages\/[^/]*$/, '/');
                if (root.charAt(root.length - 1) !== '/') { root += '/'; }
                next = root + target;
            }
            win.location.href = next;
            return 'location';
        }
        return 'none';
    }

    /** 跳转到 Web 终端并打开指定目录。 */
    function navigateToTerminal(win, path) {
        return navigateToModule(win, terminalUrl(path));
    }

    /** 跳转到文件浏览器并打开指定文件或目录。 */
    function navigateToFileBrowser(win, path) {
        return navigateToModule(win, fileBrowserUrl(path));
    }

    var Api = {
        call: function (method, query, body) {
            if (!global.DuckCgi) {
                return Promise.reject(new Error('DuckCgi 未加载'));
            }
            var spec = { script: 'fav_api.py', method: method };
            if (query) { spec.query = query; }
            if (body !== undefined) { spec.body = body; }
            return global.DuckCgi.call(spec);
        }
    };

    var pure = {
        VALID_MODES: VALID_MODES,
        VALID_FILTERS: VALID_FILTERS,
        parseState: parseState,
        buildQuery: buildQuery,
        filterItems: filterItems,
        escapeHtml: escapeHtml,
        splitPaths: splitPaths,
        formatSize: formatSize,
        iconFor: iconFor,
        terminalUrl: terminalUrl,
        fileBrowserUrl: fileBrowserUrl,
        fileBrowserHref: fileBrowserHref,
        navigateToModule: navigateToModule,
        navigateToTerminal: navigateToTerminal,
        navigateToFileBrowser: navigateToFileBrowser
    };

    global.FavApp = pure;
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = pure;
    }

    if (typeof document === 'undefined') { return; }

    // -----------------------------------------------------------------------
    // 页面交互
    // -----------------------------------------------------------------------
    var byId = function (id) { return document.getElementById(id); };
    var initial = parseState(global.location ? global.location.search : '');
    var state = {
        items: [],
        stats: { total: 0, dirs: 0, files: 0, missing: 0 },
        path: '',
        q: initial.q,
        mode: initial.mode,
        filter: initial.filter,
        id: initial.id
    };
    var els = {};
    var toastTimer = null;
    var searchTimer = null;
    var modalResolve = null;

    function showToast(message) {
        els.toast.textContent = message;
        els.toast.hidden = false;
        if (toastTimer) { clearTimeout(toastTimer); }
        toastTimer = setTimeout(function () { els.toast.hidden = true; }, 2600);
    }

    function showError(message) {
        els.error.textContent = message;
        els.error.hidden = false;
    }

    function clearError() {
        els.error.hidden = true;
        els.error.textContent = '';
    }

    function syncUrl() {
        if (!global.history || !global.history.replaceState) { return; }
        var query = buildQuery(state);
        var url = global.location.pathname + (query ? '?' + query : '');
        try { global.history.replaceState(null, '', url); } catch (e) {}
    }

    function closeModal(result) {
        if (modalResolve) {
            var resolve = modalResolve;
            modalResolve = null;
            resolve(result);
        }
        els.confirmModal.hidden = true;
    }

    function openConfirm(title, message, okText) {
        return new Promise(function (resolve) {
            modalResolve = resolve;
            els.confirmTitle.textContent = title || '确认';
            els.confirmMessage.textContent = message || '';
            els.btnConfirmOk.textContent = okText || '确定';
            els.confirmModal.hidden = false;
            setTimeout(function () { els.btnConfirmOk.focus(); }, 0);
        });
    }

    function renderList() {
        var items = filterItems(state.items, state.q, state.mode, state.filter);
        els.listMeta.textContent = items.length + ' / ' + state.stats.total + ' 项';
        els.favStats.textContent = state.stats.total + ' 项收藏 · ' +
            state.stats.dirs + ' 目录 / ' + state.stats.files + ' 文件' +
            (state.stats.missing ? ' · ' + state.stats.missing + ' 不存在' : '');
        if (!items.length) {
            els.list.innerHTML = '<div class="fav-empty">' +
                '<div class="fav-empty-icon">🦆</div><p>' +
                (state.stats.total ? '没有匹配的收藏项' : '收藏夹为空，在上方输入路径开始收藏') +
                '</p></div>';
            return;
        }
        els.list.innerHTML = items.map(function (item) {
            var selected = item.id === state.id ? ' selected' : '';
            var meta = item.kind === 'dir' ? '目录' : (item.kind === 'missing' ? '不存在' : formatSize(item.size));
            var path = escapeHtml(item.path);
            return '<div class="fav-row' + selected + (item.kind === 'missing' ? ' missing' : '') +
                '" data-id="' + escapeHtml(item.id) + '">' +
                '<span class="fav-icon">' + iconFor(item.kind) + '</span>' +
                '<div class="fav-info">' +
                '<div class="fav-name-line"><span class="fav-name" title="' + path + '">' +
                escapeHtml(item.name) + '</span></div>' +
                '<div class="fav-path" title="' + path + '">' + path + '</div>' +
                '</div>' +
                '<span class="fav-meta">' + escapeHtml(meta) + '</span>' +
                '<span class="fav-badge">#' + escapeHtml(item.id) + '</span>' +
                '<div class="fav-actions">' +
                (item.kind === 'dir' ? '<button class="fav-btn small" type="button" data-action="terminal" title="在 Web 终端中打开此文件夹">&gt;_ 终端</button>' : '') +
                (item.exists ? '<a class="fav-btn small" href="' + escapeHtml(fileBrowserHref(item.path)) +
                    '" data-action="browser" title="在文件浏览器中查看此文件或目录">📂 浏览器</a>' : '') +
                (item.exists ? '<button class="fav-btn small" type="button" data-action="open" title="用系统默认程序打开">打开</button>' : '') +
                '<button class="fav-btn small" type="button" data-action="copy" title="复制绝对路径">复制</button>' +
                '<button class="fav-btn danger small" type="button" data-action="remove">删除</button>' +
                '</div></div>';
        }).join('');
    }

    function loadItems() {
        clearError();
        return Api.call('GET', { action: 'list', q: state.q, mode: state.mode, filter: state.filter })
            .then(function (data) {
                state.items = Array.isArray(data.items) ? data.items : [];
                state.stats = data.stats || state.stats;
                state.path = data.path || '';
                renderList();
            })
            .catch(function (err) {
                showError(err.message || '加载失败');
            });
    }

    function runAction(body, message) {
        clearError();
        return Api.call('POST', null, body)
            .then(function (data) {
                if (data && data.stats) { state.stats = data.stats; }
                if (message) { showToast(message); }
                return loadItems().then(function () { return data; });
            })
            .catch(function (err) {
                showError(err.message || '操作失败');
                return null;
            });
    }

    function copyText(text) {
        if (global.navigator && global.navigator.clipboard && global.navigator.clipboard.writeText) {
            return global.navigator.clipboard.writeText(text).then(function () {
                showToast('已复制路径');
            }).catch(function () {
                showToast('复制失败，请手动选中路径复制');
            });
        }
        return Promise.resolve(showToast('当前环境不支持剪贴板 API'));
    }

    function updateThemeLabel() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        els.btnTheme.textContent = current === 'dark' ? '☀️ 浅色' : '🌙 深色';
    }

    function bindEvents() {
        els.addForm.addEventListener('submit', function (e) {
            e.preventDefault();
            var paths = splitPaths(els.inpPaths.value);
            if (!paths.length) { showToast('请输入至少一个路径'); return; }
            runAction({ action: 'add', paths: paths }).then(function (data) {
                if (!data) { return; }
                els.inpPaths.value = '';
                var msg = '已收藏 ' + data.added_count + ' 项';
                if (data.skipped_count) { msg += '，跳过重复 ' + data.skipped_count + ' 项'; }
                showToast(msg);
            });
        });

        els.inpSearch.addEventListener('input', function () {
            state.q = els.inpSearch.value;
            syncUrl();
            if (searchTimer) { clearTimeout(searchTimer); }
            searchTimer = setTimeout(function () { loadItems(); }, 180);
        });
        els.selMode.addEventListener('change', function () {
            state.mode = els.selMode.value;
            syncUrl();
            loadItems();
        });
        els.selFilter.addEventListener('change', function () {
            state.filter = els.selFilter.value;
            syncUrl();
            loadItems();
        });
        els.btnRefresh.addEventListener('click', function () { loadItems(); });
        els.btnBrowser.addEventListener('click', function () {
            navigateToModule(global, 'pages/file-browser.html');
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

        els.btnClear.addEventListener('click', function () {
            if (!state.stats.total) { showToast('收藏夹已经是空的'); return; }
            openConfirm('清空收藏', '确定清空全部 ' + state.stats.total +
                ' 项收藏吗？此操作不可撤销。', '清空').then(function (confirmed) {
                if (!confirmed) { return; }
                state.id = 0;
                syncUrl();
                runAction({ action: 'clear' }, '已清空收藏');
            });
        });

        els.list.addEventListener('click', function (e) {
            var btn = e.target.closest ? e.target.closest('button[data-action], a[data-action]') : null;
            var row = e.target.closest ? e.target.closest('.fav-row') : null;
            if (!row) { return; }
            var id = parseInt(row.getAttribute('data-id'), 10);
            if (isNaN(id)) { return; }
            var item = null;
            for (var i = 0; i < state.items.length; i++) {
                if (state.items[i].id === id) { item = state.items[i]; break; }
            }
            if (!item) { return; }
            if (!btn) {
                state.id = id;
                syncUrl();
                renderList();
                return;
            }
            var action = btn.getAttribute('data-action');
            if (action === 'terminal') {
                navigateToTerminal(global, item.path);
            } else if (action === 'browser') {
                if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button !== 0) { return; }
                e.preventDefault();
                navigateToFileBrowser(global, item.path);
            } else if (action === 'open') {
                runAction({ action: 'open', id: id }, '已打开 ' + item.name);
            } else if (action === 'copy') {
                copyText(item.path);
            } else if (action === 'remove') {
                runAction({ action: 'remove', id: id }, '已取消收藏「' + item.name + '」')
                    .then(function (data) {
                        if (data && state.id === id) { state.id = 0; syncUrl(); }
                    });
            }
        });

        els.btnConfirmCancel.addEventListener('click', function () { closeModal(false); });
        els.btnConfirmClose.addEventListener('click', function () { closeModal(false); });
        els.btnConfirmOk.addEventListener('click', function () { closeModal(true); });
        els.confirmModal.addEventListener('click', function (e) {
            if (e.target === els.confirmModal) { closeModal(false); }
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && modalResolve) { closeModal(false); }
        });
    }

    function init() {
        if (global.top === global.self) { document.body.classList.add('standalone'); }
        var tbNode = document.querySelector('[data-topbar]');
        if (tbNode && !tbNode.querySelector('.tb-root') && global.Topbar) {
            new global.Topbar(tbNode, global.Topbar.optionsFromAttributes(tbNode));
        }
        els = {
            favStats: byId('favStats'), error: byId('favError'), toast: byId('favToast'),
            btnTheme: byId('btnTheme'), btnRefresh: byId('btnRefresh'), btnBrowser: byId('btnBrowser'),
            addForm: byId('addForm'), inpPaths: byId('inpPaths'), btnAdd: byId('btnAdd'),
            inpSearch: byId('inpSearch'), selMode: byId('selMode'), selFilter: byId('selFilter'),
            listMeta: byId('listMeta'), btnClear: byId('btnClear'), list: byId('favList'),
            confirmModal: byId('confirmModal'), confirmTitle: byId('confirmTitle'),
            confirmMessage: byId('confirmMessage'), btnConfirmOk: byId('btnConfirmOk'),
            btnConfirmCancel: byId('btnConfirmCancel'), btnConfirmClose: byId('btnConfirmClose')
        };
        els.inpSearch.value = state.q;
        els.selMode.value = state.mode;
        els.selFilter.value = state.filter;
        updateThemeLabel();
        bindEvents();
        loadItems();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
