/**
 * leveldb.js — LevelDB 浏览器
 *
 * 通过 /api/wsgi/leveldb_api.py 读写本机 LevelDB；页面定位状态由 URL 查询参数表达：
 * ?path=<db>&prefix=&key_regex=&value_regex=&offset=&limit=&encoding=utf-8|hex|latin-1
 * 纯逻辑函数同时导出到 window.DuckLeveldbCore 与 module.exports，便于 Node 单测。
 */
(function (global) {
    'use strict';

    var SCRIPT = 'leveldb_api.py';
    var ENCODINGS = ['utf-8', 'hex', 'latin-1'];
    var DEFAULT_ENCODING = 'utf-8';
    var DEFAULT_LIMIT = 50;
    var MAX_LIMIT = 200;

    function escapeHtml(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function clampInt(value, min, max, fallback) {
        var num = parseInt(value, 10);
        if (isNaN(num)) { return fallback; }
        return Math.max(min, Math.min(max, num));
    }

    /** 解析 URL 中的资源定位状态。 */
    function parseState(search) {
        var params = new URLSearchParams(String(search || '').replace(/^\?/, ''));
        var enc = params.get('encoding') || DEFAULT_ENCODING;
        return {
            path: params.get('path') || '',
            prefix: params.get('prefix') || '',
            key_regex: params.get('key_regex') || '',
            value_regex: params.get('value_regex') || '',
            offset: clampInt(params.get('offset'), 0, 1000000, 0),
            limit: clampInt(params.get('limit'), 1, MAX_LIMIT, DEFAULT_LIMIT),
            encoding: ENCODINGS.indexOf(enc) >= 0 ? enc : DEFAULT_ENCODING
        };
    }

    /** 由状态构造稳定的查询串（不含前置 ?），省略默认值。 */
    function buildStateQuery(state) {
        var s = state || {};
        var params = new URLSearchParams();
        if (s.path) { params.set('path', s.path); }
        if (s.prefix) { params.set('prefix', s.prefix); }
        if (s.key_regex) { params.set('key_regex', s.key_regex); }
        if (s.value_regex) { params.set('value_regex', s.value_regex); }
        if (s.offset && Number(s.offset) > 0) { params.set('offset', String(s.offset)); }
        if (s.limit && Number(s.limit) !== DEFAULT_LIMIT) { params.set('limit', String(s.limit)); }
        if (s.encoding && s.encoding !== DEFAULT_ENCODING) { params.set('encoding', s.encoding); }
        return params.toString();
    }

    /** 由状态构造列表查询参数（供 DuckCgi.call 使用）。 */
    function buildListQuery(state) {
        var s = state || {};
        var query = { action: 'list', path: s.path || '', encoding: s.encoding || DEFAULT_ENCODING };
        if (s.prefix) { query.prefix = s.prefix; }
        if (s.key_regex) { query.key_regex = s.key_regex; }
        if (s.value_regex) { query.value_regex = s.value_regex; }
        if (s.offset) { query.offset = s.offset; }
        if (s.limit) { query.limit = s.limit; }
        return query;
    }

    /** 构造写入/删除请求体。 */
    function buildPayload(action, path, extra) {
        var data = Object.assign({ action: action, path: path }, extra || {});
        if (!data.encoding) { data.encoding = DEFAULT_ENCODING; }
        return data;
    }

    function formatBytes(size) {
        var n = Number(size) || 0;
        if (n < 1024) { return n + ' B'; }
        if (n < 1024 * 1024) { return (n / 1024).toFixed(1) + ' KB'; }
        return (n / (1024 * 1024)).toFixed(2) + ' MB';
    }

    /** 生成单行预览文本，超长截断并保留 HEX 二进制提示。 */
    function previewValue(item, maxLen) {
        if (!item) { return ''; }
        var limit = maxLen || 120;
        var prefix = item.binary ? '[HEX] ' : '';
        var text = String(item.value === undefined || item.value === null ? '' : item.value);
        var flat = text.replace(/\r/g, '\\r').replace(/\n/g, '\\n').replace(/\t/g, '\\t');
        if (flat.length > limit) { flat = flat.slice(0, limit) + '…'; }
        return prefix + flat;
    }

    /** 把文本按 UTF-8 转为大写 HEX 字符串。 */
    function textToHex(text) {
        if (typeof TextEncoder !== 'undefined') {
            var bytes = new TextEncoder().encode(String(text || ''));
            return Array.prototype.map.call(bytes, function (b) {
                return ('0' + b.toString(16)).slice(-2);
            }).join('');
        }
        return unescape(encodeURIComponent(String(text || ''))).split('').map(function (ch) {
            return ('0' + ch.charCodeAt(0).toString(16)).slice(-2);
        }).join('');
    }

    /** 把 HEX 字符串解码为 UTF-8 文本；非法时返回 null。 */
    function hexToText(hex) {
        var compact = String(hex || '').replace(/[\s\n]/g, '');
        if (compact.length % 2 !== 0 || !/^[0-9a-fA-F]*$/.test(compact)) { return null; }
        try {
            var bytes = [];
            for (var i = 0; i < compact.length; i += 2) {
                bytes.push(parseInt(compact.slice(i, i + 2), 16));
            }
            if (typeof TextDecoder !== 'undefined') {
                return new TextDecoder('utf-8', { fatal: true }).decode(new Uint8Array(bytes));
            }
            return decodeURIComponent(escape(String.fromCharCode.apply(null, bytes)));
        } catch (e) {
            return null;
        }
    }

    var Core = {
        SCRIPT: SCRIPT,
        ENCODINGS: ENCODINGS,
        DEFAULT_ENCODING: DEFAULT_ENCODING,
        DEFAULT_LIMIT: DEFAULT_LIMIT,
        MAX_LIMIT: MAX_LIMIT,
        escapeHtml: escapeHtml,
        clampInt: clampInt,
        parseState: parseState,
        buildStateQuery: buildStateQuery,
        buildListQuery: buildListQuery,
        buildPayload: buildPayload,
        formatBytes: formatBytes,
        previewValue: previewValue,
        textToHex: textToHex,
        hexToText: hexToText
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = Core;
    }
    if (global) {
        global.DuckLeveldbCore = Core;
    }

    if (typeof document === 'undefined' || typeof window === 'undefined') {
        return;
    }

    var state = parseState(window.location.search);
    var topbar = null;
    var els = {};
    var entryMode = 'add';
    var entryView = 'text';
    var entryOriginal = null;
    var confirmAction = null;
    var filePicker = null;
    var toastTimer = null;

    function byId(id) { return document.getElementById(id); }

    function syncUrl() {
        var qs = buildStateQuery(state);
        var url = window.location.pathname + (qs ? '?' + qs : '') + window.location.hash;
        window.history.replaceState(null, '', url);
    }

    function showError(message) {
        els.error.textContent = message || '';
        els.error.hidden = !message;
    }

    function toast(message) {
        els.toast.textContent = message;
        els.toast.hidden = false;
        if (toastTimer) { clearTimeout(toastTimer); }
        toastTimer = setTimeout(function () { els.toast.hidden = true; }, 2600);
    }

    function callApi(spec) {
        var cfg = Object.assign({ script: SCRIPT }, spec);
        return window.DuckCgi.call(cfg).catch(function (err) {
            showError(err && err.message ? err.message : String(err));
            throw err;
        });
    }

    function updateThemeLabel() {
        var theme = document.documentElement.getAttribute('data-theme') || 'light';
        if (topbar) { topbar.setText('btnTheme', theme === 'dark' ? '☀️ 浅色' : '🌙 深色'); }
    }

    function toggleTheme() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        var next = current === 'dark' ? 'light' : 'dark';
        document.documentElement.setAttribute('data-theme', next);
        try { localStorage.setItem('shell_theme', next); } catch (e) {}
        updateThemeLabel();
    }

    function setEncoding(encoding) {
        state.encoding = encoding;
        state.offset = 0;
        syncUrl();
        Array.prototype.forEach.call(els.encTabs.querySelectorAll('.ldb-tab'), function (tab) {
            var active = tab.getAttribute('data-encoding') === encoding;
            tab.classList.toggle('active', active);
            tab.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        loadList();
    }

    function renderRows(items) {
        if (!items || !items.length) {
            els.kvList.innerHTML = '<div class="ldb-empty">当前筛选条件下没有数据</div>';
            return;
        }
        els.kvList.innerHTML = items.map(function (item, idx) {
            var key = escapeHtml(item.key);
            var val = escapeHtml(previewValue(item, 140));
            var binary = item.binary ? '<span class="ldb-binary-badge">HEX</span>' : '';
            return '<div class="ldb-row" data-index="' + idx + '">' +
                '<div class="ldb-cell-code ldb-cell-key" title="' + escapeHtml(item.key) + '">' + key + '</div>' +
                '<div class="ldb-cell-code ldb-cell-val" title="' + escapeHtml(item.value) + '">' + binary + val + '</div>' +
                '<div class="ldb-cell-size">' + escapeHtml(formatBytes(item.value_size)) + '</div>' +
                '<div class="ldb-row-ops">' +
                '<button class="ldb-btn small" data-op="edit" data-index="' + idx + '" type="button">查看 / 编辑</button>' +
                '<button class="ldb-btn danger small" data-op="delete" data-index="' + idx + '" type="button">删除</button>' +
                '</div></div>';
        }).join('');
    }

    var currentItems = [];

    function loadStats() {
        if (!state.path) {
            topbar.setText('ldbStatsInfo', '未打开数据库');
            return;
        }
        callApi({ method: 'GET', query: { action: 'stats', path: state.path } }).then(function (data) {
            topbar.setText('ldbStatsInfo', data.count + ' 条 · ' + formatBytes(data.total_bytes) +
                (data.truncated ? '（已截断统计）' : ''));
        }).catch(function () {});
    }

    function loadList() {
        showError('');
        topbar.setText('ldbPathInfo', state.path || '未打开数据库');
        els.inpPath.value = state.path;
        els.btnAdd.disabled = !state.path;
        if (!state.path) {
            currentItems = [];
            els.kvList.innerHTML = '<div class="ldb-empty">输入或选择一个 LevelDB 目录开始浏览</div>';
            els.listMeta.textContent = '0 条';
            els.pageInfo.textContent = '';
            els.btnPrev.disabled = true;
            els.btnNext.disabled = true;
            loadStats();
            return;
        }
        els.kvList.innerHTML = '<div class="ldb-empty">加载中…</div>';
        callApi({ method: 'GET', query: buildListQuery(state) }).then(function (data) {
            currentItems = data.items || [];
            renderRows(currentItems);
            var from = data.total ? data.offset + 1 : 0;
            var to = data.offset + currentItems.length;
            els.listMeta.textContent = '显示 ' + from + '–' + to + ' 条 · 匹配 ' + data.total +
                ' 条 · 扫描 ' + data.scanned + ' 条' + (data.truncated ? '（达到扫描上限）' : '');
            els.pageInfo.textContent = 'offset=' + data.offset + ' limit=' + data.limit;
            els.btnPrev.disabled = data.offset <= 0;
            els.btnNext.disabled = !data.has_more;
            renderRecentHighlight();
            loadStats();
        }).catch(function () {
            currentItems = [];
            els.kvList.innerHTML = '<div class="ldb-empty">加载失败，请检查数据库路径或是否被其他进程占用</div>';
            els.btnPrev.disabled = true;
            els.btnNext.disabled = true;
        });
    }

    function loadRecent() {
        callApi({ method: 'GET', query: { action: 'recent' } }).then(function (data) {
            var items = data.items || [];
            els.recentRow.hidden = items.length === 0;
            els.recentList.innerHTML = items.map(function (item) {
                var active = item.path === state.path ? ' active' : '';
                return '<button class="ldb-recent-chip' + active + '" data-path="' + escapeHtml(item.path) +
                    '" title="' + escapeHtml(item.path) + '" type="button">' +
                    escapeHtml(item.path.split(/[\\/]/).pop() || item.path) + '</button>';
            }).join('');
        }).catch(function () {});
    }

    function renderRecentHighlight() {
        Array.prototype.forEach.call(els.recentList.querySelectorAll('.ldb-recent-chip'), function (chip) {
            chip.classList.toggle('active', chip.getAttribute('data-path') === state.path);
        });
    }

    function openDatabase(path) {
        state.path = String(path || '').trim();
        state.offset = 0;
        syncUrl();
        loadList();
        loadRecent();
    }

    /* ---------------- 值编辑弹窗 ---------------- */

    function updateValueHint() {
        var text = els.inpValue.value;
        var bytes = entryView === 'hex' ? text.replace(/[\s\n]/g, '').length / 2 : textToHex(text).length / 2;
        els.valueHint.textContent = '约 ' + Math.ceil(bytes) + ' 字节 · 上限 1048576 字节';
    }

    function setEntryView(view) {
        if (view === entryView) { return; }
        var current = els.inpValue.value;
        if (entryView === 'text' && view === 'hex') {
            els.inpValue.value = textToHex(current);
        } else if (entryView === 'hex' && view === 'text') {
            var decoded = hexToText(current);
            if (decoded === null) {
                toast('HEX 内容无法按 UTF-8 解码，请保持 HEX 视图保存');
                return;
            }
            els.inpValue.value = decoded;
        }
        entryView = view;
        Array.prototype.forEach.call(els.viewTabs.querySelectorAll('.ldb-tab'), function (tab) {
            var active = tab.getAttribute('data-view') === view;
            tab.classList.toggle('active', active);
            tab.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        updateValueHint();
    }

    function openEntryModal(mode, item) {
        entryMode = mode;
        entryOriginal = item || null;
        els.entryModalTitle.textContent = mode === 'edit' ? '查看 / 编辑键值对' : '新增键值对';
        els.inpKey.value = item ? item.key : '';
        els.inpKey.readOnly = mode === 'edit';
        els.keyHint.textContent = mode === 'edit'
            ? '编辑时 key 不可修改；如需改名请新增后删除旧 key。'
            : '按当前编码写入，上限 4096 字节。';
        var initialHex = state.encoding === 'hex' || (item && item.binary);
        entryView = 'text';
        els.inpValue.value = '';
        setEntryView(initialHex ? 'hex' : 'text');
        if (item) {
            els.inpValue.value = initialHex ? item.value_hex : item.value;
        } else {
            els.inpValue.value = '';
        }
        updateValueHint();
        els.entryModal.hidden = false;
        setTimeout(function () { (mode === 'edit' ? els.inpValue : els.inpKey).focus(); }, 0);
    }

    function closeEntryModal() {
        els.entryModal.hidden = true;
        els.entryForm.reset();
        entryOriginal = null;
    }

    function saveEntry() {
        var key = els.inpKey.value;
        if (!key) { showError('key 不能为空'); els.inpKey.focus(); return; }
        var encoding = entryView === 'hex' ? 'hex' : state.encoding;
        var payload = buildPayload('put', state.path, {
            key: key, value: els.inpValue.value, encoding: encoding
        });
        callApi({ method: 'POST', body: payload }).then(function () {
            closeEntryModal();
            showError('');
            state.offset = 0;
            syncUrl();
            toast(entryMode === 'edit' ? '已更新 key' : '已新增 key');
            loadList();
        }).catch(function () {});
    }

    /* ---------------- 删除确认弹窗 ---------------- */

    function openConfirm(key, onOk) {
        confirmAction = onOk;
        els.confirmMessage.textContent = '确定要删除 key「' + key + '」吗？此操作不可撤销。';
        els.confirmModal.hidden = false;
    }

    function closeConfirm() {
        els.confirmModal.hidden = true;
        confirmAction = null;
    }

    /* ---------------- 目录选择（统一 FilePicker 组件） ---------------- */

    function createDatabase(picker, inpName) {
        var name = inpName.value.trim();
        if (!name) { showError('请输入新数据库目录名'); inpName.focus(); return; }
        var dir = picker.getCurrentDir();
        if (!dir) { showError('请先进入一个目录'); return; }
        var full = global.FilePicker.joinPath(dir, name);
        callApi({ method: 'POST', body: { action: 'create', path: full } }).then(function () {
            picker.close(full);
            showError('');
            toast('已创建并打开数据库');
            openDatabase(full);
        }).catch(function () {});
    }

    function initFilePicker() {
        if (!global.FilePicker) { return; }
        filePicker = new global.FilePicker({
            title: '选择 LevelDB 目录',
            mode: 'dir',
            confirmText: '选择当前目录',
            selectLabel: '选定',
            emptyText: '当前目录没有子目录',
            listOptions: { defaultIsDir: true },
            list: function (dir) {
                return callApi({ method: 'GET', query: { action: 'browse', path: dir || '' } });
            },
            badge: function (entry) {
                return entry.is_leveldb ? '<span class="dp-badge">🗄️ LevelDB</span>' : '';
            },
            extra: {
                html: '<div class="ldb-create-row"><label class="ldb-label" for="inpNewDbName">新建数据库</label>' +
                    '<input class="ldb-input" id="inpNewDbName" type="text" autocomplete="off" ' +
                    'placeholder="在当前目录下输入新目录名">' +
                    '<button class="ldb-btn primary" id="btnCreateDb" type="button">创建并打开</button></div>',
                onMount: function (root, picker) {
                    var inpName = root.querySelector('#inpNewDbName');
                    var btnCreate = root.querySelector('#btnCreateDb');
                    btnCreate.addEventListener('click', function () { createDatabase(picker, inpName); });
                    inpName.addEventListener('keydown', function (e) {
                        if (e.key === 'Enter') { e.preventDefault(); createDatabase(picker, inpName); }
                    });
                }
            }
        });
    }

    function openBrowse(path) {
        if (!filePicker) { initFilePicker(); }
        if (!filePicker) { return; }
        filePicker.open(path || state.path || '').then(function (chosen) {
            if (chosen) { openDatabase(chosen); }
        });
    }

    /* ---------------- 事件绑定 ---------------- */

    function bindEvents() {
        els.btnOpenPath.addEventListener('click', function () { openDatabase(els.inpPath.value); });
        els.inpPath.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { openDatabase(els.inpPath.value); }
        });
        els.btnBrowse.addEventListener('click', function () { openBrowse(els.inpPath.value); });
        els.btnSearch.addEventListener('click', function () {
            state.prefix = els.inpPrefix.value.trim();
            state.key_regex = els.inpKeyRegex.value.trim();
            state.value_regex = els.inpValueRegex.value.trim();
            state.offset = 0;
            syncUrl();
            loadList();
        });
        els.btnReset.addEventListener('click', function () {
            els.inpPrefix.value = '';
            els.inpKeyRegex.value = '';
            els.inpValueRegex.value = '';
            state.prefix = '';
            state.key_regex = '';
            state.value_regex = '';
            state.offset = 0;
            syncUrl();
            loadList();
        });
        els.encTabs.addEventListener('click', function (e) {
            var tab = e.target.closest('.ldb-tab');
            if (tab) { setEncoding(tab.getAttribute('data-encoding')); }
        });
        els.btnPrev.addEventListener('click', function () {
            state.offset = Math.max(0, state.offset - state.limit);
            syncUrl();
            loadList();
        });
        els.btnNext.addEventListener('click', function () {
            state.offset = state.offset + state.limit;
            syncUrl();
            loadList();
        });
        els.btnAdd.addEventListener('click', function () { openEntryModal('add', null); });

        els.kvList.addEventListener('click', function (e) {
            var btn = e.target.closest('button[data-op]');
            if (!btn) { return; }
            var item = currentItems[Number(btn.getAttribute('data-index'))];
            if (!item) { return; }
            if (btn.getAttribute('data-op') === 'edit') {
                openEntryModal('edit', item);
            } else {
                openConfirm(item.key, function () {
                    callApi({ method: 'POST', body: buildPayload('delete', state.path, {
                        key: item.key, encoding: state.encoding
                    }) }).then(function () {
                        closeConfirm();
                        showError('');
                        toast('已删除 key');
                        loadList();
                    }).catch(function () {});
                });
            }
        });

        els.recentList.addEventListener('click', function (e) {
            var chip = e.target.closest('.ldb-recent-chip');
            if (chip) { openDatabase(chip.getAttribute('data-path')); }
        });
        els.btnClearRecent.addEventListener('click', function () {
            callApi({ method: 'POST', body: { action: 'recent_clear' } }).then(function () {
                loadRecent();
                toast('已清空最近列表');
            }).catch(function () {});
        });

        els.entryForm.addEventListener('submit', function (e) { e.preventDefault(); saveEntry(); });
        els.btnEntryClose.addEventListener('click', closeEntryModal);
        els.btnEntryCancel.addEventListener('click', closeEntryModal);
        els.viewTabs.addEventListener('click', function (e) {
            var tab = e.target.closest('.ldb-tab');
            if (tab) { setEntryView(tab.getAttribute('data-view')); }
        });
        els.inpValue.addEventListener('input', updateValueHint);

        els.confirmOk.addEventListener('click', function () {
            if (confirmAction) { confirmAction(); }
        });
        els.btnConfirmClose.addEventListener('click', closeConfirm);
        els.btnConfirmCancel.addEventListener('click', closeConfirm);

        window.addEventListener('keydown', function (e) {
            if (e.key !== 'Escape') { return; }
            if (!els.entryModal.hidden) { closeEntryModal(); }
            else if (!els.confirmModal.hidden) { closeConfirm(); }
        });
    }

    function init() {
        if (global.top === global.self) { document.body.classList.add('standalone'); }
        topbar = new global.Topbar(byId('ldbTopbar'), {
            brand: '🗄️ LevelDB 浏览器',
            items: [
                { id: 'ldbPathInfo', text: '', variant: 'chip' },
                { id: 'ldbStatsInfo', text: '加载中…', variant: 'subtitle' }
            ],
            actions: [
                { id: 'btnTheme', text: '🌙 深色', title: '切换明暗主题', variant: 'ghost', standalone: true },
                { id: 'btnOpen', text: '📂 打开数据库', title: '浏览并选择 LevelDB 目录', variant: 'ghost' },
                { id: 'btnRefresh', text: '↻ 刷新', title: '重新加载数据', variant: 'ghost' }
            ]
        });
        topbar.on('action', function (e) {
            if (e.id === 'btnTheme') { toggleTheme(); }
            else if (e.id === 'btnOpen') { openBrowse(state.path); }
            else if (e.id === 'btnRefresh') { loadList(); loadRecent(); }
        });
        els = {
            error: byId('ldbError'), toast: byId('ldbToast'),
            inpPath: byId('inpPath'), btnBrowse: byId('btnBrowse'), btnOpenPath: byId('btnOpenPath'),
            recentRow: byId('recentRow'), recentList: byId('recentList'), btnClearRecent: byId('btnClearRecent'),
            encTabs: byId('encTabs'), inpPrefix: byId('inpPrefix'),
            inpKeyRegex: byId('inpKeyRegex'), inpValueRegex: byId('inpValueRegex'),
            btnSearch: byId('btnSearch'), btnReset: byId('btnReset'), btnAdd: byId('btnAdd'),
            kvList: byId('kvList'), listMeta: byId('listMeta'), pageInfo: byId('pageInfo'),
            btnPrev: byId('btnPrev'), btnNext: byId('btnNext'),
            entryModal: byId('entryModal'), entryModalTitle: byId('entryModalTitle'),
            entryForm: byId('entryForm'), inpKey: byId('inpKey'), keyHint: byId('keyHint'),
            inpValue: byId('inpValue'), valueHint: byId('valueHint'), viewTabs: byId('viewTabs'),
            btnEntryClose: byId('btnEntryClose'), btnEntryCancel: byId('btnEntryCancel'),
            confirmModal: byId('confirmModal'), confirmMessage: byId('confirmMessage'),
            confirmOk: byId('btnConfirmOk'), btnConfirmClose: byId('btnConfirmClose'),
            btnConfirmCancel: byId('btnConfirmCancel')
        };
        els.inpPrefix.value = state.prefix;
        els.inpKeyRegex.value = state.key_regex;
        els.inpValueRegex.value = state.value_regex;
        Array.prototype.forEach.call(els.encTabs.querySelectorAll('.ldb-tab'), function (tab) {
            var active = tab.getAttribute('data-encoding') === state.encoding;
            tab.classList.toggle('active', active);
            tab.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        updateThemeLabel();
        bindEvents();
        loadList();
        loadRecent();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
