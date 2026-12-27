/**
 * git-config.js — Git 配置管理器
 *
 * 通过 /api/wsgi/git_config_api.py 读写 git config；页面定位状态由 URL 查询参数表达：
 * ?scope=global|system|local&repo=<path>&q=<keyword>&view=effective|scope
 * 纯逻辑函数同时导出到 window.DuckGitConfigCore 与 module.exports，便于 Node 单测。
 */
(function (global) {
    'use strict';

    var SCRIPT = 'git_config_api.py';
    var SCOPES = ['global', 'local', 'system'];
    var WRITABLE_SCOPES = ['global', 'local'];
    var GROUP_LABELS = {
        identity: '👤 身份与初始化',
        editor: '✏️ 编辑器与换行',
        sync: '🔄 拉取与推送',
        network: '🌐 代理与凭据',
        alias: '⌨️ 常用别名',
        tool: '🛠 外部工具'
    };
    var SCOPE_LABELS = { global: 'global', system: 'system', local: 'local' };
    var RECENT_KEY = 'duck_git_config_repos';

    function escapeHtml(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    /** 解析 URL 中的资源定位状态。 */
    function parseState(search) {
        var params = new URLSearchParams(String(search || '').replace(/^\?/, ''));
        var scope = params.get('scope') || 'global';
        var view = params.get('view') || 'effective';
        return {
            scope: SCOPES.indexOf(scope) >= 0 ? scope : 'global',
            repo: params.get('repo') || '',
            q: params.get('q') || '',
            view: view === 'scope' ? 'scope' : 'effective'
        };
    }

    /** 由状态构造稳定的查询串（不含前置 ?），省略默认值。 */
    function buildStateQuery(state) {
        var s = state || {};
        var params = new URLSearchParams();
        if (s.scope && s.scope !== 'global') { params.set('scope', s.scope); }
        if (s.repo) { params.set('repo', s.repo); }
        if (s.q) { params.set('q', s.q); }
        if (s.view && s.view !== 'effective') { params.set('view', s.view); }
        return params.toString();
    }

    /** 按 key / value 子串过滤配置项。 */
    function filterEntries(entries, q) {
        var keyword = String(q || '').trim().toLowerCase();
        var list = entries || [];
        if (!keyword) { return list.slice(); }
        return list.filter(function (item) {
            return String(item.key || '').toLowerCase().indexOf(keyword) >= 0 ||
                String(item.value || '').toLowerCase().indexOf(keyword) >= 0;
        });
    }

    /** 按分组组织常用配置（保持 COMMON_KEYS 原序）。 */
    function groupCommon(common) {
        var groups = [];
        var map = {};
        (common || []).forEach(function (item) {
            var key = item.group || 'other';
            if (!map[key]) {
                map[key] = { group: key, label: GROUP_LABELS[key] || key, items: [] };
                groups.push(map[key]);
            }
            map[key].items.push(item);
        });
        return groups;
    }

    /** 取原始来源路径中的文件名。 */
    function shortOrigin(file) {
        var path = String(file || '');
        if (!path) { return '命令行'; }
        var parts = path.split(/[\\/]/);
        return parts[parts.length - 1] || path;
    }

    /** 组装写入请求体。 */
    function buildSetPayload(scope, key, value, repo) {
        var payload = { action: 'set', scope: scope, key: key, value: value };
        if (repo) { payload.repo = repo; }
        return payload;
    }

    /** 组装删除请求体。 */
    function buildUnsetPayload(scope, key, repo) {
        var payload = { action: 'unset', scope: scope, key: key, all: true };
        if (repo) { payload.repo = repo; }
        return payload;
    }

    /** 前端 key 即时校验（与后端规则一致，防止无效输入）。 */
    function validateKeyClient(key) {
        var value = String(key || '').trim();
        if (!value) { return '请输入配置项 key'; }
        if (value.length > 256) { return '配置项 key 不能超过 256 字符'; }
        if (value.charAt(0) === '-' || /[\s\x00\n\r]/.test(value)) { return 'key 不能包含空白或以 - 开头'; }
        if (value.indexOf('..') >= 0) { return 'key 不能包含 ..'; }
        var parts = value.split('.');
        if (parts.length < 2) { return 'key 必须包含 section 和变量名，如 user.name'; }
        if (!/^[A-Za-z][A-Za-z0-9-]*$/.test(parts[0]) || !/^[A-Za-z][A-Za-z0-9-]*$/.test(parts[parts.length - 1])) {
            return 'section 与变量名需以字母开头，仅含字母、数字和 -';
        }
        return '';
    }

    /** 生成某个配置项的示例说明（含用途、示例值与命令行示例）。 */
    function describeKeyExample(key, common, scope) {
        var name = String(key || '').trim();
        var meta = (common || []).filter(function (c) { return c.key === name; })[0] || null;
        var local = scope === 'local';
        var flag = local ? '--local' : '--global';
        var example = meta && meta.example ? meta.example : (meta && meta.placeholder ? meta.placeholder : '示例值');
        var description = meta && meta.description
            ? meta.description
            : '自定义配置项：键名格式为 section.key，具体取值由对应 git 命令解释；可运行 git config --help 查看说明。';
        return {
            key: name,
            label: meta && meta.label ? meta.label : (name || '配置项'),
            description: description,
            example: example,
            placeholder: meta && meta.placeholder ? meta.placeholder : example,
            command: 'git config ' + flag + ' ' + (name || 'section.key') + ' "' + example + '"'
        };
    }

    var core = {
        escapeHtml: escapeHtml,
        parseState: parseState,
        buildStateQuery: buildStateQuery,
        filterEntries: filterEntries,
        groupCommon: groupCommon,
        shortOrigin: shortOrigin,
        buildSetPayload: buildSetPayload,
        buildUnsetPayload: buildUnsetPayload,
        validateKeyClient: validateKeyClient,
        describeKeyExample: describeKeyExample,
        GROUP_LABELS: GROUP_LABELS,
        SCOPE_LABELS: SCOPE_LABELS
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = core;
    }
    global.DuckGitConfigCore = core;

    if (typeof document === 'undefined' || !global.DuckCgi) { return; }

    // ==================== 浏览器 UI ====================

    var state = {
        scope: 'global',
        repo: '',
        q: '',
        view: 'effective',
        overview: null,
        editingKey: '',
        modalScope: 'global',
        exampleInfo: null,
        recentRepos: [],
        confirmAction: null
    };
    var els = {};
    var topbar = null;
    var toastTimer = null;
    var loading = false;

    function byId(id) { return document.getElementById(id); }

    function api(method, query, body) {
        var spec = { script: SCRIPT, method: method };
        if (query) { spec.query = query; }
        if (body !== undefined) { spec.body = body; }
        return global.DuckCgi.call(spec);
    }

    function showToast(message) {
        els.toast.textContent = message;
        els.toast.hidden = false;
        if (toastTimer) { clearTimeout(toastTimer); }
        toastTimer = setTimeout(function () { els.toast.hidden = true; }, 2800);
    }

    function showError(message) {
        els.error.textContent = String(message || '操作失败');
        els.error.hidden = false;
    }

    function clearError() {
        els.error.textContent = '';
        els.error.hidden = true;
    }

    function syncUrl() {
        var qs = buildStateQuery(state);
        var url = window.location.pathname + (qs ? '?' + qs : '');
        try {
            window.history.replaceState(null, '', url);
        } catch (e) {}
    }

    function loadRecentRepos() {
        try {
            var raw = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]');
            state.recentRepos = Array.isArray(raw) ? raw.slice(0, 5) : [];
        } catch (e) {
            state.recentRepos = [];
        }
        if (state.repo && state.recentRepos.indexOf(state.repo) < 0) {
            state.recentRepos.unshift(state.repo);
            state.recentRepos = state.recentRepos.slice(0, 5);
            saveRecentRepos();
        }
    }

    function saveRecentRepos() {
        try {
            localStorage.setItem(RECENT_KEY, JSON.stringify(state.recentRepos));
        } catch (e) {}
    }

    function renderRecentRepos() {
        els.recentRepos.innerHTML = state.recentRepos.map(function (repo) {
            return '<button type="button" class="gc-recent-chip" data-repo="' + escapeHtml(repo) + '" title="' +
                escapeHtml(repo) + '">' + escapeHtml(shortOrigin(repo) || repo) + '</button>';
        }).join('');
    }

    function updateScopeUi() {
        els.scopeTabs.querySelectorAll('.gc-tab').forEach(function (btn) {
            var active = btn.getAttribute('data-scope') === state.scope;
            btn.classList.toggle('active', active);
            btn.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        els.viewTabs.querySelectorAll('.gc-tab').forEach(function (btn) {
            var active = btn.getAttribute('data-view') === state.view;
            btn.classList.toggle('active', active);
            btn.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        els.repoRow.hidden = state.scope !== 'local';
        els.inpRepo.value = state.repo;
        var hints = {
            global: '全局配置（~/.gitconfig），对所有仓库生效',
            local: '仓库级配置（.git/config），仅对指定仓库生效',
            system: '系统级配置（只读），由安装目录的 gitconfig 提供'
        };
        els.scopeHint.textContent = hints[state.scope] || '';
        topbar.setText('gcScopeInfo', SCOPE_LABELS[state.scope] + (state.scope === 'local' && state.repo ? ' · ' + state.repo : ''));
        topbar.setDisabled('btnRaw', loading);
    }

    function renderCommon(common) {
        var groups = groupCommon(common || []);
        els.commonMeta.textContent = groups.length ? '点击「编辑」修改当前生效值' : '暂无常用配置';
        if (!groups.length) {
            els.commonList.innerHTML = '<div class="gc-empty">暂无常用配置</div>';
            return;
        }
        els.commonList.innerHTML = groups.map(function (group) {
            var items = group.items.map(function (item) {
                var value = item.configured ? (item.value || '（无值）') : '未设置';
                var cls = item.configured ? 'gc-common-value' : 'gc-common-value unset';
                var editBtn = '';
                if (WRITABLE_SCOPES.indexOf(item.scope) >= 0 || !item.configured) {
                    editBtn = '<button type="button" class="gc-btn small" data-common-key="' +
                        escapeHtml(item.key) + '" data-common-scope="' + escapeHtml(item.scope) + '">编辑</button>';
                } else {
                    editBtn = '<span class="gc-meta">只读</span>';
                }
                return '<div class="gc-common-item">' +
                    '<div class="gc-common-info">' +
                    '<span class="gc-common-label">' + escapeHtml(item.label) + '</span>' +
                    '<span class="gc-common-key">' + escapeHtml(item.key) + '</span>' +
                    '<span class="' + cls + '" title="' + escapeHtml(item.value || '') + '">' + escapeHtml(value) + '</span>' +
                    '</div>' +
                    '<div class="gc-common-actions">' + editBtn + '</div>' +
                    '</div>';
            }).join('');
            return '<section class="gc-group"><div class="gc-group-title">' + escapeHtml(group.label) +
                '</div>' + items + '</section>';
        }).join('');
    }

    function renderEntries(overview) {
        var all = overview && overview.effective ? overview.effective : [];
        var source = state.view === 'scope' ? all.filter(function (e) { return e.scope === state.scope; }) : all;
        var filtered = filterEntries(source, state.q);
        els.listMeta.textContent = filtered.length + ' / ' + source.length + ' 项';
        els.gitVersion.textContent = overview && overview.git_version ? overview.git_version : '';
        if (!filtered.length) {
            els.entryList.innerHTML = '<div class="gc-empty">' +
                (state.q ? '没有匹配的配置项' : '暂无配置项') + '</div>';
            return;
        }
        els.entryList.innerHTML = filtered.map(function (item) {
            var writable = WRITABLE_SCOPES.indexOf(item.scope) >= 0;
            var actions = writable
                ? '<button type="button" class="gc-btn small" data-edit-key="' + escapeHtml(item.key) +
                  '" data-edit-scope="' + escapeHtml(item.scope) + '" data-edit-value="' + escapeHtml(item.value) + '">编辑</button>' +
                  '<button type="button" class="gc-btn small danger" data-delete-key="' + escapeHtml(item.key) +
                  '" data-delete-scope="' + escapeHtml(item.scope) + '">删除</button>'
                : '<span class="gc-meta">只读</span>';
            return '<div class="gc-entry-row">' +
                '<span class="gc-entry-key" title="' + escapeHtml(item.key) + '">' + escapeHtml(item.key) + '</span>' +
                '<span class="gc-entry-value">' + escapeHtml(item.value || (item.implicit ? '（无值）' : '')) + '</span>' +
                '<span class="gc-entry-origin" title="' + escapeHtml(item.origin || '') + '">' +
                '<span class="gc-badge">' + escapeHtml(item.scope || '') + '</span>' +
                '<span class="gc-origin-file">' + escapeHtml(shortOrigin(item.file)) + '</span></span>' +
                '<span class="gc-row-actions">' + actions + '</span>' +
                '</div>';
        }).join('');
    }

    function renderOverview() {
        var overview = state.overview;
        if (!overview) { return; }
        renderCommon(overview.common);
        renderEntries(overview);
        var count = overview.effective ? overview.effective.length : 0;
        topbar.setText('gcCountInfo', count + ' 项生效配置');
    }

    function load() {
        if (loading) { return Promise.resolve(); }
        loading = true;
        updateScopeUi();
        clearError();
        var query = { action: 'overview', scope: state.scope };
        if (state.repo) { query.repo = state.repo; }
        return api('GET', query).then(function (data) {
            state.overview = data;
            renderOverview();
            loading = false;
            updateScopeUi();
        }).catch(function (err) {
            loading = false;
            updateScopeUi();
            showError(err && err.message ? err.message : String(err));
            state.overview = null;
            renderCommon([]);
            renderEntries(null);
        });
    }

    function changeScope(scope) {
        if (SCOPES.indexOf(scope) < 0) { return; }
        state.scope = scope;
        syncUrl();
        load();
    }

    function openEntryModal(key, value, scope, isEdit) {
        state.editingKey = isEdit ? key : '';
        state.modalScope = WRITABLE_SCOPES.indexOf(scope) >= 0 && (scope !== 'local' || state.repo) ? scope : 'global';
        els.entryModalTitle.textContent = isEdit ? '编辑配置' : '新增配置';
        els.inpKey.value = key || '';
        els.inpKey.readOnly = !!isEdit;
        els.inpKey.disabled = !!isEdit;
        els.inpValue.value = value || '';
        els.keyHint.textContent = isEdit
            ? '编辑模式不可修改 key；如需改名请先删除后新增'
            : '格式：section.key，如 user.name、alias.lg';
        els.inpKey.setCustomValidity('');
        updateModalScopeUi();
        updateExampleInfo();
        els.entryModal.hidden = false;
        (isEdit ? els.inpValue : els.inpKey).focus();
    }

    function updateModalScopeUi() {
        els.modalScopeTabs.querySelectorAll('.gc-tab').forEach(function (btn) {
            var active = btn.getAttribute('data-scope') === state.modalScope;
            btn.classList.toggle('active', active);
            btn.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        els.modalScopeField.hidden = !!state.editingKey;
        if (!els.entryExample.hidden) { updateExampleInfo(); }
    }

    function updateExampleInfo() {
        var info = describeKeyExample(els.inpKey.value, state.overview && state.overview.common, state.modalScope);
        state.exampleInfo = info;
        els.entryExampleDesc.textContent = info.label + '：' + info.description;
        els.entryExampleValue.textContent = info.example;
        els.entryExampleCmd.textContent = info.command;
        els.inpValue.placeholder = info.placeholder;
    }

    function closeEntryModal() {
        els.entryModal.hidden = true;
        state.editingKey = '';
    }

    function saveEntry() {
        var key = String(els.inpKey.value || '').trim();
        var invalid = validateKeyClient(key);
        if (invalid) {
            els.inpKey.setCustomValidity(invalid);
            els.inpKey.reportValidity();
            return;
        }
        els.inpKey.setCustomValidity('');
        var payload = buildSetPayload(state.modalScope, key, els.inpValue.value, state.repo || null);
        api('POST', null, payload).then(function () {
            closeEntryModal();
            showToast('配置已保存：' + key);
            return load();
        }).catch(function (err) {
            showError(err && err.message ? err.message : String(err));
        });
    }

    function openRawModal() {
        var query = { action: 'raw', scope: state.scope };
        if (state.repo) { query.repo = state.repo; }
        api('GET', query).then(function (data) {
            els.rawPath.textContent = data.path || '(未找到配置文件)';
            els.rawContent.value = data.content || '';
            els.rawContent.disabled = WRITABLE_SCOPES.indexOf(state.scope) < 0;
            els.btnRawSave.disabled = WRITABLE_SCOPES.indexOf(state.scope) < 0;
            els.rawModal.hidden = false;
        }).catch(function (err) {
            showError(err && err.message ? err.message : String(err));
        });
    }

    function closeRawModal() {
        els.rawModal.hidden = true;
    }

    function saveRaw() {
        var payload = { action: 'save_raw', scope: state.scope, content: els.rawContent.value };
        if (state.repo) { payload.repo = state.repo; }
        api('POST', null, payload).then(function () {
            closeRawModal();
            showToast('配置文件已保存（已自动备份）');
            return load();
        }).catch(function (err) {
            showError(err && err.message ? err.message : String(err));
        });
    }

    function openConfirm(key, scope) {
        state.confirmAction = { key: key, scope: scope };
        els.confirmMessage.innerHTML = '确定删除 <code>' + escapeHtml(key) + '</code>（作用域：' +
            escapeHtml(scope) + '）下的全部配置值吗？';
        els.confirmModal.hidden = false;
    }

    function closeConfirm() {
        els.confirmModal.hidden = true;
        state.confirmAction = null;
    }

    function doConfirm() {
        var action = state.confirmAction;
        if (!action) { return; }
        var payload = buildUnsetPayload(action.scope, action.key, state.repo || null);
        closeConfirm();
        api('POST', null, payload).then(function () {
            showToast('已删除：' + action.key);
            return load();
        }).catch(function (err) {
            showError(err && err.message ? err.message : String(err));
        });
    }

    function updateThemeLabel() {
        var theme = document.documentElement.getAttribute('data-theme') || 'light';
        topbar.setText('btnTheme', theme === 'dark' ? '☀️ 浅色' : '🌙 深色');
    }

    function toggleTheme() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        var next = current === 'dark' ? 'light' : 'dark';
        document.documentElement.setAttribute('data-theme', next);
        try { localStorage.setItem('shell_theme', next); } catch (e) {}
        updateThemeLabel();
    }

    function bindEvents() {
        els.scopeTabs.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-scope]');
            if (btn) { changeScope(btn.getAttribute('data-scope')); }
        });
        els.viewTabs.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-view]');
            if (btn) {
                state.view = btn.getAttribute('data-view') === 'scope' ? 'scope' : 'effective';
                syncUrl();
                renderEntries(state.overview);
                updateScopeUi();
            }
        });
        els.btnSwitchRepo.addEventListener('click', function () {
            state.repo = els.inpRepo.value.trim();
            syncUrl();
            loadRecentRepos();
            renderRecentRepos();
            load();
        });
        els.inpRepo.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { els.btnSwitchRepo.click(); }
        });
        els.recentRepos.addEventListener('click', function (e) {
            var chip = e.target.closest('[data-repo]');
            if (chip) {
                state.repo = chip.getAttribute('data-repo');
                syncUrl();
                load();
            }
        });
        els.inpSearch.addEventListener('input', function () {
            state.q = els.inpSearch.value;
            syncUrl();
            renderEntries(state.overview);
        });
        els.commonList.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-common-key]');
            if (!btn) { return; }
            var key = btn.getAttribute('data-common-key');
            var scope = btn.getAttribute('data-common-scope') || state.scope;
            var item = (state.overview && state.overview.common || []).filter(function (c) { return c.key === key; })[0];
            openEntryModal(key, item && item.configured ? item.value : '', scope, true);
        });
        els.entryList.addEventListener('click', function (e) {
            var edit = e.target.closest('[data-edit-key]');
            if (edit) {
                openEntryModal(edit.getAttribute('data-edit-key'), edit.getAttribute('data-edit-value') || '',
                    edit.getAttribute('data-edit-scope') || '', true);
                return;
            }
            var del = e.target.closest('[data-delete-key]');
            if (del) {
                openConfirm(del.getAttribute('data-delete-key'), del.getAttribute('data-delete-scope') || '');
            }
        });
        els.modalScopeTabs.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-scope]');
            if (btn) {
                state.modalScope = btn.getAttribute('data-scope') === 'local' ? 'local' : 'global';
                updateModalScopeUi();
            }
        });
        els.btnAdd.addEventListener('click', function () {
            openEntryModal('', '', state.scope, false);
        });
        els.entryForm.addEventListener('submit', function (e) {
            e.preventDefault();
            saveEntry();
        });
        els.inpKey.addEventListener('input', function () {
            els.inpKey.setCustomValidity('');
            updateExampleInfo();
        });
        els.btnFillExample.addEventListener('click', function () {
            if (state.exampleInfo) { els.inpValue.value = state.exampleInfo.example; }
            els.inpValue.focus();
        });
        els.btnEntryClose.addEventListener('click', closeEntryModal);
        els.btnEntryCancel.addEventListener('click', closeEntryModal);
        els.btnRawClose.addEventListener('click', closeRawModal);
        els.btnRawCancel.addEventListener('click', closeRawModal);
        els.btnRawSave.addEventListener('click', saveRaw);
        els.btnConfirmClose.addEventListener('click', closeConfirm);
        els.btnConfirmCancel.addEventListener('click', closeConfirm);
        els.btnConfirmOk.addEventListener('click', doConfirm);
        [els.entryModal, els.rawModal, els.confirmModal].forEach(function (overlay) {
            overlay.addEventListener('click', function (e) {
                if (e.target === overlay) {
                    if (overlay === els.entryModal) { closeEntryModal(); }
                    else if (overlay === els.rawModal) { closeRawModal(); }
                    else { closeConfirm(); }
                }
            });
        });
        document.addEventListener('keydown', function (e) {
            if (e.key !== 'Escape') { return; }
            if (!els.entryModal.hidden) { closeEntryModal(); }
            else if (!els.rawModal.hidden) { closeRawModal(); }
            else if (!els.confirmModal.hidden) { closeConfirm(); }
        });
    }

    function init() {
        if (global.top === global.self) { document.body.classList.add('standalone'); }
        var parsed = parseState(window.location.search);
        state.scope = parsed.scope;
        state.repo = parsed.repo;
        state.q = parsed.q;
        state.view = parsed.view;
        topbar = new global.Topbar(byId('gcTopbar'), {
            brand: '🌿 Git 配置',
            items: [
                { id: 'gcScopeInfo', text: '', variant: 'chip' },
                { id: 'gcCountInfo', text: '加载中…', variant: 'subtitle' }
            ],
            actions: [
                { id: 'btnTheme', text: '🌙 深色', title: '切换明暗主题', variant: 'ghost', standalone: true },
                { id: 'btnRaw', text: '📄 原始文件', title: '查看并编辑 git 配置文件', variant: 'ghost' },
                { id: 'btnRefresh', text: '↻ 刷新', title: '重新加载配置', variant: 'ghost' }
            ]
        });
        topbar.on('action', function (e) {
            if (e.id === 'btnTheme') { toggleTheme(); }
            else if (e.id === 'btnRaw') { openRawModal(); }
            else if (e.id === 'btnRefresh') { load(); }
        });
        els = {
            error: byId('gcError'), toast: byId('gcToast'),
            scopeTabs: byId('scopeTabs'), viewTabs: byId('viewTabs'), scopeHint: byId('scopeHint'),
            repoRow: byId('repoRow'), inpRepo: byId('inpRepo'), btnSwitchRepo: byId('btnSwitchRepo'),
            recentRepos: byId('recentRepos'), commonMeta: byId('commonMeta'), commonList: byId('commonList'),
            listMeta: byId('listMeta'), gitVersion: byId('gitVersion'),
            inpSearch: byId('inpSearch'), btnAdd: byId('btnAdd'), entryList: byId('entryList'),
            entryModal: byId('entryModal'), entryModalTitle: byId('entryModalTitle'),
            entryForm: byId('entryForm'), inpKey: byId('inpKey'), keyHint: byId('keyHint'),
            entryExample: byId('entryExample'), entryExampleDesc: byId('entryExampleDesc'),
            entryExampleValue: byId('entryExampleValue'), entryExampleCmd: byId('entryExampleCmd'),
            btnFillExample: byId('btnFillExample'),
            modalScopeField: byId('modalScopeField'), modalScopeTabs: byId('modalScopeTabs'),
            inpValue: byId('inpValue'), btnEntryClose: byId('btnEntryClose'), btnEntryCancel: byId('btnEntryCancel'),
            rawModal: byId('rawModal'), rawPath: byId('rawPath'), rawContent: byId('rawContent'),
            btnRawSave: byId('btnRawSave'), btnRawClose: byId('btnRawClose'), btnRawCancel: byId('btnRawCancel'),
            confirmModal: byId('confirmModal'), confirmMessage: byId('confirmMessage'),
            btnConfirmOk: byId('btnConfirmOk'), btnConfirmClose: byId('btnConfirmClose'),
            btnConfirmCancel: byId('btnConfirmCancel')
        };
        els.inpSearch.value = state.q;
        loadRecentRepos();
        renderRecentRepos();
        updateThemeLabel();
        bindEvents();
        load();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
