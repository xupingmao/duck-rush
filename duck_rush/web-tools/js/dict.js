/**
 * duck-dict Web 界面逻辑：通过 /api/wsgi/dict_api.py 与 CLI 共享 JSONL 数据。
 *
 * 资源定位统一由 URL 查询参数表达：?key=<key>&q=<keyword>&mode=auto|regex|contains
 * 纯逻辑函数同时导出到 window.DictApp 与 module.exports，便于 Node 单元测试。
 */
(function (global) {
    'use strict';

    var VALID_MODES = ['auto', 'regex', 'contains'];

    /** 解析 URL 查询参数中的资源定位状态。 */
    function parseState(search) {
        var params = new URLSearchParams(String(search || '').replace(/^\?/, ''));
        var mode = String(params.get('mode') || 'auto').toLowerCase();
        if (VALID_MODES.indexOf(mode) < 0) { mode = 'auto'; }
        return {
            key: params.get('key') || '',
            q: params.get('q') || '',
            mode: mode
        };
    }

    /** 由状态构造稳定的查询串（不含前置 ?），省略默认值。 */
    function buildQuery(state) {
        var params = new URLSearchParams();
        if (state && state.key) { params.set('key', state.key); }
        if (state && state.q) { params.set('q', state.q); }
        if (state && state.mode && state.mode !== 'auto') { params.set('mode', state.mode); }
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

    /** 与后端一致的 key 过滤逻辑（auto 模式下正则失败退化为子串匹配）。 */
    function filterItems(items, q, mode) {
        var list = Array.isArray(items) ? items : [];
        var text = String(q || '');
        var sortKey = function (a, b) { return String(a.key).localeCompare(String(b.key)); };
        if (!text) { return list.slice().sort(sortKey); }
        var m = VALID_MODES.indexOf(mode) >= 0 ? mode : 'auto';
        if (m === 'contains') {
            return list.filter(function (item) { return String(item.key).indexOf(text) >= 0; })
                .sort(sortKey);
        }
        try {
            if (m === 'auto' && !hasBalancedDelimiters(text)) {
                throw new Error('unbalanced regex');
            }
            var rx = new RegExp(text);
            return list.filter(function (item) { return rx.test(String(item.key)); })
                .sort(sortKey);
        } catch (e) {
            return list.filter(function (item) { return String(item.key).indexOf(text) >= 0; })
                .sort(sortKey);
        }
    }

    /** 转义 HTML 文本，避免 key/value 中的特殊字符破坏 DOM。 */
    function escapeHtml(text) {
        return String(text === null || text === undefined ? '' : text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    /** 把多行输入拆成值列表：每行一条，忽略空行。 */
    function splitValues(text) {
        return String(text || '').split(/\r?\n/)
            .map(function (line) { return line.replace(/\r$/, ''); })
            .filter(function (line) { return line.length > 0; });
    }

    var Api = {
        call: function (method, query, body) {
            if (!global.DuckCgi) {
                return Promise.reject(new Error('DuckCgi 未加载'));
            }
            var spec = { script: 'dict_api.py', method: method };
            if (query) { spec.query = query; }
            if (body !== undefined) { spec.body = body; }
            return global.DuckCgi.call(spec);
        }
    };

    var pure = {
        VALID_MODES: VALID_MODES,
        parseState: parseState,
        buildQuery: buildQuery,
        filterItems: filterItems,
        escapeHtml: escapeHtml,
        splitValues: splitValues
    };

    global.DictApp = pure;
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
        key: initial.key,
        q: initial.q,
        mode: initial.mode,
        loading: false
    };
    var els = {};
    var toastTimer = null;
    var searchTimer = null;
    var modalResolve = null;
    var detailSeq = 0;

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
        els.promptModal.hidden = true;
        els.confirmModal.hidden = true;
    }

    function openPrompt(opts) {
        return new Promise(function (resolve) {
            modalResolve = resolve;
            els.promptTitle.textContent = opts.title || '输入';
            els.promptLabel.textContent = opts.label || '内容';
            els.inpPrompt.value = opts.value || '';
            els.btnPromptOk.textContent = opts.okText || '确定';
            els.promptModal.hidden = false;
            setTimeout(function () { els.inpPrompt.focus(); els.inpPrompt.select(); }, 0);
        });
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

    function findItem(key) {
        for (var i = 0; i < state.items.length; i++) {
            if (state.items[i].key === key) { return state.items[i]; }
        }
        return null;
    }

    function renderKeyList() {
        var items = filterItems(state.items, state.q, state.mode);
        els.listMeta.textContent = items.length + ' / ' + state.items.length + ' 个 key';
        if (!items.length) {
            els.keyList.innerHTML = '<div class="dict-list-empty">' +
                (state.items.length ? '没有匹配的 key' : '字典为空，点击「＋ 新建 key」开始') +
                '</div>';
            return;
        }
        var html = items.map(function (item) {
            var values = Array.isArray(item.values) ? item.values : [];
            var active = item.key === state.key ? ' active' : '';
            return '<button type="button" class="dict-key-item' + active + '" data-key="' +
                escapeHtml(item.key) + '" title="' + escapeHtml(item.key) + '">' +
                '<span class="dict-key-name">' + escapeHtml(item.key) + '</span>' +
                '<span class="dict-badge">' + values.length + '</span></button>';
        }).join('');
        els.keyList.innerHTML = html;
    }

    function renderDetail(item) {
        if (!item) {
            els.emptyState.hidden = false;
            els.detailView.hidden = true;
            return;
        }
        els.emptyState.hidden = true;
        els.detailView.hidden = false;
        var values = Array.isArray(item.values) ? item.values : [];
        els.detailKey.textContent = item.key;
        els.detailCount.textContent = values.length + ' 条';
        els.btnDeleteKey.disabled = false;
        if (!values.length) {
            els.valueList.innerHTML = '<div class="dict-values-empty">该 key 暂无值，在下方添加吧</div>';
            return;
        }
        els.valueList.innerHTML = values.map(function (value, index) {
            return '<div class="dict-value-row" data-index="' + index + '">' +
                '<span class="dict-value-index">' + (index + 1) + '.</span>' +
                '<input class="dict-input dict-value-input" type="text" data-index="' + index +
                '" value="' + escapeHtml(value) + '" aria-label="第 ' + (index + 1) + ' 条值">' +
                '<button class="dict-btn primary small" type="button" data-action="save-value" data-index="' +
                index + '">保存</button>' +
                '<button class="dict-btn danger small" type="button" data-action="delete-value" data-index="' +
                index + '">删除</button>' +
                '</div>';
        }).join('');
    }

    function render() {
        var seq = ++detailSeq;
        renderKeyList();
        var totalValues = state.items.reduce(function (sum, item) {
            return sum + (Array.isArray(item.values) ? item.values.length : 0);
        }, 0);
        els.dictStats.textContent = state.items.length + ' 个 key · ' + totalValues + ' 条值';
        if (state.key) {
            var found = findItem(state.key);
            if (found) {
                renderDetail(found);
            } else if (!state.loading) {
                // 粘贴 URL 中带 key 但被搜索条件过滤掉时，仍按 key 精确加载
                Api.call('GET', { action: 'get', key: state.key }).then(function (data) {
                    if (seq !== detailSeq || state.key !== data.key) { return; }
                    renderDetail(data);
                }).catch(function (err) {
                    if (seq !== detailSeq) { return; }
                    state.key = '';
                    syncUrl();
                    renderDetail(null);
                    showError(err.message);
                });
            }
        } else {
            renderDetail(null);
        }
    }

    function loadItems() {
        clearError();
        state.loading = true;
        detailSeq++;
        return Api.call('GET', { action: 'list', q: state.q, mode: state.mode })
            .then(function (data) {
                state.items = Array.isArray(data.items) ? data.items : [];
                state.loading = false;
                render();
            })
            .catch(function (err) {
                state.loading = false;
                showError(err.message || '加载失败');
            });
    }

    function selectKey(key) {
        state.key = key || '';
        syncUrl();
        if (!state.loading) { render(); }
    }

    function runAction(body, message) {
        clearError();
        return Api.call('POST', null, body)
            .then(function (data) {
                if (message) { showToast(message); }
                return loadItems().then(function () { return data; });
            })
            .catch(function (err) {
                showError(err.message || '操作失败');
                return null;
            });
    }

    function updateThemeLabel() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        els.btnTheme.textContent = current === 'dark' ? '☀️ 浅色' : '🌙 深色';
    }

    function bindEvents() {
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
        els.btnRefresh.addEventListener('click', function () { loadItems(); });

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

        els.keyList.addEventListener('click', function (e) {
            var row = e.target.closest ? e.target.closest('.dict-key-item') : null;
            if (row) { selectKey(row.getAttribute('data-key')); }
        });

        els.btnNewKey.addEventListener('click', function () {
            openPrompt({ title: '新建 key', label: 'key 名称', okText: '创建' })
                .then(function (key) {
                    if (!key || !key.trim()) { return; }
                    return runAction({ action: 'set', key: key.trim(), values: [] }, '已创建 ' + key.trim())
                        .then(function () { selectKey(key.trim()); });
                });
        });

        els.btnRenameKey.addEventListener('click', function () {
            if (!state.key) { return; }
            openPrompt({ title: '重命名 key', label: '新的 key 名称', value: state.key, okText: '保存' })
                .then(function (newKey) {
                    if (!newKey || !newKey.trim() || newKey.trim() === state.key) { return; }
                    var oldKey = state.key;
                    return runAction({ action: 'rename', key: oldKey, new_key: newKey.trim() }, '已重命名')
                        .then(function (result) { if (result) { selectKey(newKey.trim()); } });
                });
        });

        els.btnDeleteKey.addEventListener('click', function () {
            if (!state.key) { return; }
            var key = state.key;
            openConfirm('删除 key', '确定删除「' + key + '」及其全部值吗？此操作不可撤销。', '删除')
                .then(function (confirmed) {
                    if (!confirmed) { return; }
                    return runAction({ action: 'remove', key: key }, '已删除 ' + key)
                        .then(function (result) { if (result) { selectKey(''); } });
                });
        });

        els.valueList.addEventListener('click', function (e) {
            var btn = e.target.closest ? e.target.closest('button[data-action]') : null;
            if (!btn || !state.key) { return; }
            var index = parseInt(btn.getAttribute('data-index'), 10);
            if (isNaN(index)) { return; }
            var action = btn.getAttribute('data-action');
            if (action === 'save-value') {
                var input = els.valueList.querySelector('.dict-value-input[data-index="' + index + '"]');
                if (!input) { return; }
                runAction({ action: 'set_item', key: state.key, index: index, value: input.value }, '已保存');
            } else if (action === 'delete-value') {
                runAction({ action: 'pop', key: state.key, index: index }, '已删除第 ' + (index + 1) + ' 条');
            }
        });

        els.valueList.addEventListener('keydown', function (e) {
            if (e.key === 'Enter' && e.target.classList.contains('dict-value-input')) {
                e.preventDefault();
                var btn = els.valueList.querySelector('button[data-action="save-value"][data-index="' +
                    e.target.getAttribute('data-index') + '"]');
                if (btn) { btn.click(); }
            }
        });

        els.addValueForm.addEventListener('submit', function (e) {
            e.preventDefault();
            if (!state.key) { return; }
            var values = splitValues(els.inpNewValue.value);
            if (!values.length) { showToast('请输入至少一个值'); return; }
            runAction({ action: 'append', key: state.key, values: values }, '已追加 ' + values.length + ' 条')
                .then(function (result) { if (result) { els.inpNewValue.value = ''; } });
        });

        els.btnReplace.addEventListener('click', function () {
            if (!state.key) { return; }
            var values = splitValues(els.inpNewValue.value);
            var item = findItem(state.key);
            var oldCount = item && Array.isArray(item.values) ? item.values.length : 0;
            var message = values.length
                ? '覆盖写入将用 ' + values.length + ' 条新值替换现有 ' + oldCount + ' 条，确认继续吗？'
                : '覆盖为空将清空「' + state.key + '」下的 ' + oldCount + ' 条值，确认继续吗？';
            openConfirm('覆盖写入', message, '覆盖')
                .then(function (confirmed) {
                    if (!confirmed) { return; }
                    return runAction({ action: 'set', key: state.key, values: values }, '已覆盖写入')
                        .then(function (result) { if (result) { els.inpNewValue.value = ''; } });
                });
        });

        els.promptForm.addEventListener('submit', function (e) {
            e.preventDefault();
            closeModal(els.inpPrompt.value);
        });
        els.btnPromptCancel.addEventListener('click', function () { closeModal(null); });
        els.btnPromptClose.addEventListener('click', function () { closeModal(null); });
        els.btnConfirmCancel.addEventListener('click', function () { closeModal(false); });
        els.btnConfirmClose.addEventListener('click', function () { closeModal(false); });
        els.btnConfirmOk.addEventListener('click', function () { closeModal(true); });

        els.promptModal.addEventListener('click', function (e) {
            if (e.target === els.promptModal) { closeModal(null); }
        });
        els.confirmModal.addEventListener('click', function (e) {
            if (e.target === els.confirmModal) { closeModal(false); }
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && modalResolve) { closeModal(null); }
        });
    }

    function init() {
        if (global.top === global.self) { document.body.classList.add('standalone'); }
        new global.Topbar(byId('dictTopbar'), {
            brand: '📖 字典',
            items: [
                { id: 'dictStats', text: '加载中…', variant: 'subtitle' }
            ],
            actions: [
                { id: 'btnTheme', text: '🌙 深色', title: '切换明暗主题', variant: 'ghost', standalone: true },
                { id: 'btnRefresh', text: '↻ 刷新', title: '刷新数据', variant: 'ghost' }
            ]
        });
        els = {
            dictStats: byId('dictStats'), error: byId('dictError'), toast: byId('dictToast'),
            btnTheme: byId('btnTheme'), btnRefresh: byId('btnRefresh'),
            inpSearch: byId('inpSearch'), selMode: byId('selMode'),
            listMeta: byId('listMeta'), btnNewKey: byId('btnNewKey'), keyList: byId('keyList'),
            emptyState: byId('emptyState'), detailView: byId('detailView'),
            detailKey: byId('detailKey'), detailCount: byId('detailCount'),
            btnRenameKey: byId('btnRenameKey'), btnDeleteKey: byId('btnDeleteKey'),
            valueList: byId('valueList'), addValueForm: byId('addValueForm'),
            inpNewValue: byId('inpNewValue'), btnReplace: byId('btnReplace'),
            promptModal: byId('promptModal'), promptTitle: byId('promptTitle'),
            promptLabel: byId('promptLabel'), promptForm: byId('promptForm'),
            inpPrompt: byId('inpPrompt'), btnPromptOk: byId('btnPromptOk'),
            btnPromptCancel: byId('btnPromptCancel'), btnPromptClose: byId('btnPromptClose'),
            confirmModal: byId('confirmModal'), confirmTitle: byId('confirmTitle'),
            confirmMessage: byId('confirmMessage'), btnConfirmOk: byId('btnConfirmOk'),
            btnConfirmCancel: byId('btnConfirmCancel'), btnConfirmClose: byId('btnConfirmClose')
        };
        els.inpSearch.value = state.q;
        els.selMode.value = state.mode;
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
