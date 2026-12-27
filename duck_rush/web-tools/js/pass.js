/**
 * duck-pass Web 界面逻辑：通过 /api/wsgi/pass_api.py 与 CLI 共享加密保险箱。
 *
 * 口令仅保存在当前标签页 sessionStorage（编码为 UTF-8 base64），
 * 作为 X-Duck-Vault-Key 请求头发送；不写入 localStorage、磁盘或 URL。
 * 查看密码调用 POST action=reveal，服务端记录访问日志并用于频率统计。
 * 资源定位由 URL 查询参数表达：?id=&q=&tag=&sort=&view=。
 * 纯逻辑函数同时导出到 window.PassApp 与 module.exports，便于 Node 单测。
 */
(function (global) {
    'use strict';

    var SCRIPT = 'pass_api.py';
    var KEY_STORAGE = 'duck_pass_key';
    var REVEAL_TTL_MS = 60000;
    var MAX_TAGS = 20;
    var ORDERS = ['site', 'usage', 'last_access', 'recent', 'id'];
    var VIEWS = ['items', 'stats'];

    /** 把口令编码为 UTF-8 base64，供 X-Duck-Vault-Key 请求头使用。 */
    function encodeKey(text) {
        var str = String(text === null || text === undefined ? '' : text);
        if (typeof TextEncoder !== 'undefined' && typeof btoa !== 'undefined') {
            var bytes = new TextEncoder().encode(str);
            var binary = '';
            for (var i = 0; i < bytes.length; i++) {
                binary += String.fromCharCode(bytes[i]);
            }
            return btoa(binary);
        }
        return btoa(unescape(encodeURIComponent(str)));
    }

    /** 解析 URL 定位状态。 */
    function parseState(search) {
        var params = new URLSearchParams(String(search || '').replace(/^\?/, ''));
        var id = parseInt(params.get('id') || '0', 10);
        var sort = params.get('sort') || 'site';
        var view = params.get('view') || 'items';
        return {
            id: isNaN(id) || id < 0 ? 0 : id,
            q: params.get('q') || '',
            tag: params.get('tag') || '',
            sort: ORDERS.indexOf(sort) >= 0 ? sort : 'site',
            view: VIEWS.indexOf(view) >= 0 ? view : 'items'
        };
    }

    /** 由状态构造稳定查询串（省略默认值）。 */
    function buildQuery(state) {
        var params = new URLSearchParams();
        if (state && state.id) { params.set('id', String(state.id)); }
        if (state && state.q) { params.set('q', state.q); }
        if (state && state.tag) { params.set('tag', state.tag); }
        if (state && state.sort && state.sort !== 'site') { params.set('sort', state.sort); }
        if (state && state.view && state.view !== 'items') { params.set('view', state.view); }
        return params.toString();
    }

    /** 转义 HTML 文本，避免站点/备注中的特殊字符破坏 DOM。 */
    function escapeHtml(text) {
        return String(text === null || text === undefined ? '' : text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    /** 把逗号/换行分隔的输入解析为去重后的标签列表。 */
    function parseTags(text) {
        var seen = {};
        return String(text || '').split(/[,，\n]+/)
            .map(function (s) { return s.trim(); })
            .filter(function (s) {
                if (!s || seen[s]) { return false; }
                seen[s] = true;
                return true;
            })
            .slice(0, MAX_TAGS);
    }

    /** 格式化 epoch 时间为本地字符串；0 返回短横线。 */
    function formatTime(ts) {
        var value = Number(ts) || 0;
        if (!value) { return '-'; }
        var d = new Date(value * 1000);
        function pad(n) { return n < 10 ? '0' + n : String(n); }
        return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) +
            ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
    }

    /** 构造统计概览卡片数据。 */
    function summarizeStats(stats) {
        var s = stats || {};
        return [
            { label: '账号总数', value: s.total_items || 0 },
            { label: '累计查看', value: s.total_access || 0 },
            { label: '近 7 天', value: s.last_7_days || 0 },
            { label: '近 30 天', value: s.last_30_days || 0 },
            { label: '从未查看', value: s.never_accessed || 0 }
        ];
    }

    /** 计算条形图宽度百分比（夹逼 0~100）。 */
    function barWidth(count, max) {
        var c = Math.max(0, Number(count) || 0);
        var m = Math.max(0, Number(max) || 0);
        if (!c || !m) { return 0; }
        return Math.max(2, Math.min(100, Math.round(c * 100 / m)));
    }

    var pure = {
        SCRIPT: SCRIPT,
        KEY_STORAGE: KEY_STORAGE,
        REVEAL_TTL_MS: REVEAL_TTL_MS,
        MAX_TAGS: MAX_TAGS,
        encodeKey: encodeKey,
        parseState: parseState,
        buildQuery: buildQuery,
        escapeHtml: escapeHtml,
        parseTags: parseTags,
        formatTime: formatTime,
        summarizeStats: summarizeStats,
        barWidth: barWidth
    };

    global.PassApp = pure;
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = pure;
        return;
    }

    var state = parseState(global.location ? global.location.search : '');
    var keyB64 = '';
    var initialized = false;
    var items = [];
    var tags = [];
    var stats = null;
    var selected = null;
    var revealedId = 0;
    var revealedPassword = '';
    var revealTimer = null;
    var toastTimer = null;
    var editingId = null;
    var confirmResolve = null;
    var els = {};
    var topbar = null;

    function byId(id) { return document.getElementById(id); }

    function showError(message) {
        els.passError.textContent = String(message || '操作失败');
        els.passError.hidden = false;
    }

    function clearError() {
        els.passError.textContent = '';
        els.passError.hidden = true;
    }

    function toast(message) {
        els.passToast.textContent = String(message || '');
        els.passToast.hidden = false;
        if (toastTimer) { clearTimeout(toastTimer); }
        toastTimer = setTimeout(function () { els.passToast.hidden = true; }, 2600);
    }

    function setKey(phrase) {
        keyB64 = encodeKey(phrase);
        try { global.sessionStorage.setItem(KEY_STORAGE, keyB64); } catch (e) {}
    }

    function getStoredKey() {
        try { return global.sessionStorage.getItem(KEY_STORAGE) || ''; } catch (e) { return ''; }
    }

    function clearKey() {
        keyB64 = '';
        try { global.sessionStorage.removeItem(KEY_STORAGE); } catch (e) {}
    }

    /** 发起 API 调用；可传入临时口令（解锁/改口令）覆盖当前会话密钥。 */
    function callApi(method, query, body, keyOverride, extraHeaders) {
        if (!global.DuckCgi) {
            return Promise.reject(new Error('DuckCgi 未加载'));
        }
        var headers = {};
        var key = keyOverride || keyB64;
        if (key) { headers['X-Duck-Vault-Key'] = key; }
        if (extraHeaders) {
            Object.keys(extraHeaders).forEach(function (k) { headers[k] = extraHeaders[k]; });
        }
        var spec = { script: SCRIPT, method: method, headers: headers };
        if (query) { spec.query = query; }
        if (body !== undefined) { spec.body = body; }
        return global.DuckCgi.call(spec);
    }

    function isAuthError(err) {
        var msg = String(err && err.message || '');
        return msg.indexOf('口令') >= 0 || msg.indexOf('解锁') >= 0;
    }

    function syncState() {
        if (!global.history || !global.history.replaceState) { return; }
        var params = new URLSearchParams(buildQuery(state));
        var current = new URLSearchParams(global.location.search || '');
        var token = current.get('token');
        if (token) { params.set('token', token); }
        var qs = params.toString();
        var url = global.location.pathname + (qs ? '?' + qs : '');
        try { global.history.replaceState(null, '', url); } catch (e) {}
    }

    function updateTopbarStatus() {
        if (!topbar) { return; }
        if (!initialized) {
            topbar.setText('passStatus', '尚未初始化');
        } else if (keyB64) {
            topbar.setText('passStatus', '已解锁 · ' + items.length + ' 条账号');
        } else {
            topbar.setText('passStatus', '已锁定');
        }
        topbar.setDisabled('btnChpass', !keyB64);
        topbar.setDisabled('btnStats', !keyB64);
        topbar.setDisabled('btnRefresh', !keyB64);
    }

    function showLock(message) {
        hideReveal();
        els.lockView.hidden = false;
        els.mainView.hidden = true;
        els.lockTitle.textContent = initialized ? '解锁账号保险箱' : '初始化加密保险箱';
        els.lockDesc.textContent = initialized
            ? '请输入保险箱口令以解密数据；口令不会写入磁盘或 URL。'
            : '首次使用请设置保险箱口令（至少 6 个字符），数据将以该口令加密保存，遗忘口令无法找回。';
        els.confirmRow.hidden = initialized;
        els.btnUnlock.textContent = initialized ? '解锁' : '创建保险箱';
        els.inpPassphrase.value = '';
        els.inpConfirm.value = '';
        if (message) { showError(message); }
        updateTopbarStatus();
        setTimeout(function () { els.inpPassphrase.focus(); }, 0);
    }

    function showMain() {
        clearError();
        els.lockView.hidden = true;
        els.mainView.hidden = false;
        updateTopbarStatus();
    }

    function renderLockMeta(status) {
        if (!status) { return; }
        if (!status.initialized) {
            els.lockMeta.textContent = '数据文件: ' + status.path + '（尚未创建）';
        } else {
            els.lockMeta.textContent = '数据文件: ' + status.path +
                ' · ' + Math.ceil(status.size / 1024) + ' KB · PBKDF2 ' + status.kdf_iterations + ' 次迭代';
        }
    }

    function loadStatus() {
        return callApi('GET', { action: 'status' }).then(function (data) {
            initialized = !!data.initialized;
            renderLockMeta(data);
            if (!initialized) { clearKey(); }
            keyB64 = getStoredKey();
            if (keyB64 && initialized) {
                return loadAll();
            }
            if (!initialized) { clearKey(); }
            showLock();
        }).catch(function (err) {
            showError(err.message || '无法读取保险箱状态');
        });
    }

    function loadAll() {
        return Promise.all([
            callApi('GET', {
                action: 'list', q: state.q, tag: state.tag,
                sort: state.sort, limit: 200
            }),
            callApi('GET', { action: 'stats' })
        ]).then(function (results) {
            var listData = results[0] || {};
            var statsData = results[1] || {};
            items = listData.items || [];
            tags = listData.tags || [];
            stats = statsData.stats || null;
            if (state.id && !items.some(function (it) { return it.id === state.id; })) {
                state.id = items.length ? items[0].id : 0;
            }
            if (!state.id && items.length) { state.id = items[0].id; }
            selected = findSelected();
            renderTagOptions();
            renderList();
            renderStats();
            renderView();
            syncState();
            showMain();
        }).catch(handleError);
    }

    function handleError(err) {
        var msg = String(err && err.message || '操作失败');
        if (isAuthError(err)) {
            clearKey();
            showLock('口令已失效，请重新输入：' + msg);
            return;
        }
        showError(msg);
    }

    function findSelected() {
        for (var i = 0; i < items.length; i++) {
            if (items[i].id === state.id) { return items[i]; }
        }
        return null;
    }

    function renderView() {
        var isStats = state.view === 'stats';
        els.tabItems.classList.toggle('active', !isStats);
        els.tabStats.classList.toggle('active', isStats);
        els.tabItems.setAttribute('aria-selected', isStats ? 'false' : 'true');
        els.tabStats.setAttribute('aria-selected', isStats ? 'true' : 'false');
        els.sidebarFilters.hidden = isStats;
        els.entryList.hidden = isStats;
        els.statsView.hidden = !isStats;
        if (isStats) {
            els.emptyState.hidden = true;
            els.detailView.hidden = true;
        } else {
            renderDetail();
        }
    }

    function renderTagOptions() {
        var current = state.tag;
        var html = '<option value="">全部标签</option>';
        tags.forEach(function (t) {
            html += '<option value="' + escapeHtml(t.tag) + '">' + escapeHtml(t.tag) +
                ' (' + t.count + ')</option>';
        });
        els.selTag.innerHTML = html;
        els.selTag.value = current;
        if (els.selTag.value !== current) {
            state.tag = '';
            els.selTag.value = '';
        }
    }

    function renderList() {
        els.listMeta.textContent = items.length + ' 条账号';
        if (!items.length) {
            els.entryList.innerHTML = '<div class="pass-list-empty">没有符合条件的账号</div>';
            return;
        }
        var html = items.map(function (it) {
            var tagHtml = (it.tags || []).slice(0, 4).map(function (t) {
                return '<span class="pass-tag">' + escapeHtml(t) + '</span>';
            }).join('');
            var count = it.access_count || 0;
            return '<button type="button" class="pass-entry' +
                (it.id === state.id ? ' active' : '') + '" data-id="' + it.id + '">' +
                '<div class="pass-entry-top"><span class="pass-entry-site">' +
                escapeHtml(it.site) + '</span>' +
                (count ? '<span class="pass-entry-count" title="查看次数">' + count + ' 次</span>' : '') +
                '</div>' +
                '<div class="pass-entry-account">' + escapeHtml(it.account) + '</div>' +
                (tagHtml ? '<div class="pass-entry-tags">' + tagHtml + '</div>' : '') +
                '</button>';
        }).join('');
        els.entryList.innerHTML = html;
    }

    function renderDetail() {
        if (state.view === 'stats') { return; }
        if (!selected) {
            els.emptyState.hidden = false;
            els.detailView.hidden = true;
            return;
        }
        els.emptyState.hidden = true;
        els.detailView.hidden = false;
        els.detailSite.textContent = selected.site;
        var last = selected.last_access ? ' · 最近 ' + formatTime(selected.last_access) : ' · 从未查看';
        els.detailMeta.textContent = '#' + selected.id + ' · 查看 ' +
            (selected.access_count || 0) + ' 次' + last;
        els.detailAccount.textContent = selected.account;
        els.detailRegistered.textContent = selected.registered || '-';
        els.detailTags.innerHTML = (selected.tags || []).length
            ? selected.tags.map(function (t) {
                return '<span class="pass-tag">' + escapeHtml(t) + '</span>';
            }).join(' ')
            : '-';
        els.detailNote.textContent = selected.note || '-';

        var freqRow = null;
        if (stats && Array.isArray(stats.frequency)) {
            stats.frequency.forEach(function (row) {
                if (row.item_id === selected.id) { freqRow = row; }
            });
        }
        els.detailUsage.textContent = freqRow
            ? ('累计查看 ' + freqRow.access_count + ' 次（占比 ' + freqRow.share + '%）')
            : ('累计查看 ' + (selected.access_count || 0) + ' 次');

        var shown = revealedId === selected.id;
        els.detailPassword.textContent = shown ? revealedPassword : '••••••••••';
        els.detailPassword.classList.toggle('pass-secret', !shown);
        els.btnReveal.hidden = shown;
        els.btnHide.hidden = !shown;
        els.btnCopyPass.hidden = !shown;
    }

    function renderStats() {
        var s = stats || { total_items: 0, total_access: 0, last_7_days: 0,
            last_30_days: 0, never_accessed: 0, most_used: [], daily: [], recent_logs: [] };
        els.statsCards.innerHTML = summarizeStats(s).map(function (card) {
            return '<div class="pass-stat-card"><span class="pass-stat-label">' +
                escapeHtml(card.label) + '</span><span class="pass-stat-value">' +
                card.value + '</span></div>';
        }).join('');

        var top = (s.most_used || []).slice(0, 10);
        var maxCount = top.length ? Math.max.apply(null, top.map(function (r) {
            return r.access_count || 0;
        })) : 0;
        els.statsBars.innerHTML = top.length ? top.map(function (r) {
            return '<div class="pass-bar-row"><span class="pass-bar-name" title="' +
                escapeHtml(r.site) + '">' + escapeHtml(r.site) + '</span>' +
                '<div class="pass-bar-track"><div class="pass-bar-fill" style="width:' +
                barWidth(r.access_count, maxCount) + '%"></div></div>' +
                '<span class="pass-bar-meta">' + (r.access_count || 0) + ' 次 · ' +
                (r.share || 0) + '%</span></div>';
        }).join('') : '<div class="pass-stats-empty">暂无访问记录，查看任意账号密码后即可生成使用频率统计</div>';

        var daily = s.daily || [];
        var maxDaily = daily.length ? Math.max.apply(null, daily.map(function (d) {
            return d.count || 0;
        })) : 0;
        els.statsDaily.innerHTML = daily.map(function (d) {
            var h = maxDaily ? Math.max(2, Math.round((d.count || 0) * 74 / maxDaily)) : 2;
            return '<div class="pass-daily-col" title="' + escapeHtml(d.date) + ': ' +
                (d.count || 0) + ' 次">' +
                '<span class="pass-daily-count">' + (d.count || 0) + '</span>' +
                '<div class="pass-daily-bar" style="height:' + h + 'px"></div>' +
                '<span class="pass-daily-date">' + escapeHtml(String(d.date || '').slice(5)) +
                '</span></div>';
        }).join('');

        var logs = s.recent_logs || [];
        els.statsLogs.innerHTML = logs.length ? logs.map(function (log) {
            return '<div class="pass-log-row"><span><span class="pass-log-site">' +
                escapeHtml(log.site) + '</span> · ' + escapeHtml(log.account) +
                '（#' + log.item_id + '）</span><span class="pass-log-time">' +
                escapeHtml(formatTime(log.time)) + '</span></div>';
        }).join('') : '<div class="pass-stats-empty">暂无访问日志</div>';
    }

    function scheduleHide() {
        if (revealTimer) { clearTimeout(revealTimer); }
        revealTimer = setTimeout(hideReveal, REVEAL_TTL_MS);
    }

    function hideReveal() {
        if (revealTimer) { clearTimeout(revealTimer); revealTimer = null; }
        revealedId = 0;
        revealedPassword = '';
        if (els.detailPassword) {
            els.detailPassword.textContent = '••••••••••';
            els.detailPassword.classList.add('pass-secret');
            els.btnReveal.hidden = false;
            els.btnHide.hidden = true;
            els.btnCopyPass.hidden = true;
        }
    }

    function revealSelected() {
        if (!selected) { return; }
        callApi('POST', {}, { action: 'reveal', id: selected.id }).then(function (data) {
            var entry = data.entry || {};
            revealedId = selected.id;
            revealedPassword = entry.password || '';
            selected.access_count = entry.access_count;
            selected.last_access = entry.last_access;
            if (data.stats) {
                stats = data.stats;
            }
            renderList();
            renderStats();
            renderDetail();
            scheduleHide();
            toast('已查看密码并记录访问日志');
        }).catch(handleError);
    }

    function copyText(text, label) {
        if (!text) { return; }
        var done = function () { toast('已复制' + (label || '')); };
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(done).catch(function () { fallbackCopy(text, done); });
        } else {
            fallbackCopy(text, done);
        }
    }

    function fallbackCopy(text, done) {
        var ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand('copy'); done(); } catch (e) { showError('复制失败，请手动选择文本'); }
        document.body.removeChild(ta);
    }

    function openEdit(item) {
        editingId = item ? item.id : null;
        els.editTitle.textContent = item ? '编辑账号 #' + item.id : '新增账号';
        els.editError.hidden = true;
        els.inpSite.value = item ? item.site : '';
        els.inpAccount.value = item ? item.account : '';
        els.inpPassword.value = '';
        els.inpPassword.placeholder = item ? '留空则不修改密码；输入新密码则覆盖' : '输入密码或点击生成';
        els.inpPassword.required = !item;
        els.inpRegistered.value = item ? (item.registered || '') : '';
        els.inpTags.value = item ? (item.tags || []).join(', ') : '';
        els.inpNote.value = item ? (item.note || '') : '';
        els.editModal.hidden = false;
        setTimeout(function () { els.inpSite.focus(); }, 0);
    }

    function closeEdit() {
        els.editModal.hidden = true;
        editingId = null;
        els.editError.hidden = true;
    }

    function submitEdit(e) {
        e.preventDefault();
        var site = els.inpSite.value.trim();
        var account = els.inpAccount.value.trim();
        var password = els.inpPassword.value;
        if (!site || !account || (editingId === null && !password)) {
            els.editError.textContent = '网站、账号与密码不能为空';
            els.editError.hidden = false;
            return;
        }
        var payload = {
            action: editingId === null ? 'add' : 'update',
            site: site,
            account: account,
            registered: els.inpRegistered.value || '',
            tags: parseTags(els.inpTags.value),
            note: els.inpNote.value || ''
        };
        if (password || editingId === null) { payload.password = password; }
        if (editingId !== null) { payload.id = editingId; }
        var wasEdit = editingId !== null;
        callApi('POST', {}, payload).then(function () {
            closeEdit();
            state.id = wasEdit ? (payload.id || 0) : 0;
            return loadAll();
        }).then(function () {
            toast(wasEdit ? '已保存修改' : '已新增账号');
        }).catch(function (err) {
            els.editError.textContent = String(err && err.message || '保存失败');
            els.editError.hidden = false;
        });
    }

    function openConfirm(title, message, okText) {
        return new Promise(function (resolve) {
            confirmResolve = resolve;
            els.confirmTitle.textContent = title || '确认';
            els.confirmMessage.textContent = message || '';
            els.btnConfirmOk.textContent = okText || '确定';
            els.confirmModal.hidden = false;
        });
    }

    function closeConfirm(result) {
        els.confirmModal.hidden = true;
        if (confirmResolve) {
            var resolve = confirmResolve;
            confirmResolve = null;
            resolve(result);
        }
    }

    function deleteSelected() {
        if (!selected) { return; }
        var item = selected;
        openConfirm('删除账号', '确定删除「' + item.site + ' / ' + item.account +
            '」及其全部访问日志吗？此操作不可恢复。', '删除').then(function (ok) {
            if (!ok) { return; }
            return callApi('POST', {}, { action: 'delete', id: item.id }).then(function () {
                if (revealedId === item.id) { hideReveal(); }
                state.id = 0;
                return loadAll();
            }).then(function () { toast('已删除账号 #' + item.id); });
        }).catch(handleError);
    }

    function openChpass() {
        els.chpassError.hidden = true;
        els.inpNewPass.value = '';
        els.inpNewPassConfirm.value = '';
        els.chpassModal.hidden = false;
        setTimeout(function () { els.inpNewPass.focus(); }, 0);
    }

    function closeChpass() {
        els.chpassModal.hidden = true;
        els.chpassError.hidden = true;
    }

    function submitChpass(e) {
        e.preventDefault();
        var first = els.inpNewPass.value;
        var second = els.inpNewPassConfirm.value;
        if (first.length < 6) {
            els.chpassError.textContent = '新口令至少需要 6 个字符';
            els.chpassError.hidden = false;
            return;
        }
        if (first !== second) {
            els.chpassError.textContent = '两次输入的新口令不一致';
            els.chpassError.hidden = false;
            return;
        }
        callApi('POST', {}, { action: 'chpass' }, '', {
            'X-Duck-Vault-New-Key': encodeKey(first)
        }).then(function () {
            setKey(first);
            closeChpass();
            toast('已用新口令重新加密保险箱');
        }).catch(function (err) {
            els.chpassError.textContent = String(err && err.message || '修改口令失败');
            els.chpassError.hidden = false;
        });
    }

    function submitUnlock(e) {
        e.preventDefault();
        var phrase = els.inpPassphrase.value;
        clearError();
        if (!phrase) { showError('请输入保险箱口令'); return; }
        var encoded = encodeKey(phrase);
        if (!initialized) {
            if (phrase.length < 6) { showError('口令至少需要 6 个字符'); return; }
            if (phrase !== els.inpConfirm.value) { showError('两次输入的口令不一致'); return; }
            return callApi('POST', {}, { action: 'init' }, encoded).then(function () {
                initialized = true;
                setKey(phrase);
                state.id = 0;
                return loadAll();
            }).then(function () { toast('保险箱已创建，请妥善保管口令'); })
                .catch(function (err) {
                    showError(String(err && err.message || '创建保险箱失败'));
                });
        }
        return callApi('GET', { action: 'list', limit: 1 }, undefined, encoded)
            .then(function () {
                setKey(phrase);
                return loadAll();
            }).catch(function (err) {
                showError(err.message || '口令错误');
            });
    }

    function generateInto(target, label) {
        return callApi('GET', { action: 'generate', length: 16 }).then(function (data) {
            if (target) { target.value = data.password || ''; }
            if (label) { label.textContent = '已生成: ' + data.password; }
        }).catch(handleError);
    }

    function toggleTheme() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        var next = current === 'dark' ? 'light' : 'dark';
        document.documentElement.setAttribute('data-theme', next);
        try { localStorage.setItem('shell_theme', next); } catch (e) {}
        els.btnTheme.textContent = next === 'dark' ? '☀️ 浅色' : '🌙 深色';
        if (global.parent && global.parent !== global.self) {
            global.parent.postMessage({ source: 'module', type: 'theme', theme: next }, '*');
        }
    }

    function updateThemeLabel() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        els.btnTheme.textContent = current === 'dark' ? '☀️ 浅色' : '🌙 深色';
    }

    function bindEvents() {
        els.unlockForm.addEventListener('submit', submitUnlock);
        els.btnLockGenerate.addEventListener('click', function () {
            generateInto(null, els.lockGenOutput);
        });
        els.tabItems.addEventListener('click', function () {
            state.view = 'items'; renderView(); syncState();
        });
        els.tabStats.addEventListener('click', function () {
            state.view = 'stats'; renderView(); syncState();
        });
        var searchTimer = null;
        els.inpSearch.addEventListener('input', function () {
            state.q = els.inpSearch.value;
            if (searchTimer) { clearTimeout(searchTimer); }
            searchTimer = setTimeout(function () { loadAll(); }, 220);
        });
        els.selTag.addEventListener('change', function () {
            state.tag = els.selTag.value; loadAll();
        });
        els.selSort.addEventListener('change', function () {
            state.sort = els.selSort.value; loadAll();
        });
        els.entryList.addEventListener('click', function (e) {
            var btn = e.target && e.target.closest ? e.target.closest('.pass-entry') : null;
            if (!btn) { return; }
            hideReveal();
            state.id = parseInt(btn.getAttribute('data-id') || '0', 10) || 0;
            selected = findSelected();
            renderList();
            renderDetail();
            syncState();
        });
        els.btnNew.addEventListener('click', function () { openEdit(null); });
        els.btnEdit.addEventListener('click', function () { if (selected) { openEdit(selected); } });
        els.btnDelete.addEventListener('click', deleteSelected);
        els.btnReveal.addEventListener('click', revealSelected);
        els.btnHide.addEventListener('click', hideReveal);
        els.btnCopyAccount.addEventListener('click', function () {
            if (selected) { copyText(selected.account, '账号'); }
        });
        els.btnCopyPass.addEventListener('click', function () {
            if (revealedPassword) { copyText(revealedPassword, '密码'); }
        });
        els.btnGenPassword.addEventListener('click', function () {
            generateInto(els.inpPassword, null);
        });
        els.editForm.addEventListener('submit', submitEdit);
        els.btnEditClose.addEventListener('click', closeEdit);
        els.btnEditCancel.addEventListener('click', closeEdit);
        els.editModal.addEventListener('click', function (e) {
            if (e.target === els.editModal) { closeEdit(); }
        });
        els.btnConfirmClose.addEventListener('click', function () { closeConfirm(false); });
        els.btnConfirmCancel.addEventListener('click', function () { closeConfirm(false); });
        els.btnConfirmOk.addEventListener('click', function () { closeConfirm(true); });
        els.confirmModal.addEventListener('click', function (e) {
            if (e.target === els.confirmModal) { closeConfirm(false); }
        });
        els.btnChpassClose.addEventListener('click', closeChpass);
        els.btnChpassCancel.addEventListener('click', closeChpass);
        els.chpassForm.addEventListener('submit', submitChpass);
        els.chpassModal.addEventListener('click', function (e) {
            if (e.target === els.chpassModal) { closeChpass(); }
        });
        document.addEventListener('keydown', function (e) {
            if (e.key !== 'Escape') { return; }
            if (!els.editModal.hidden) { closeEdit(); }
            else if (!els.confirmModal.hidden) { closeConfirm(false); }
            else if (!els.chpassModal.hidden) { closeChpass(); }
            else if (keyB64) { hideReveal(); }
        });
        topbar.on('action', function (e) {
            if (e.id === 'btnTheme') { toggleTheme(); }
            else if (e.id === 'btnStats') {
                state.view = state.view === 'stats' ? 'items' : 'stats';
                renderView(); syncState();
            } else if (e.id === 'btnChpass') { openChpass(); }
            else if (e.id === 'btnRefresh') { loadAll(); }
            else if (e.id === 'btnLock') {
                clearKey();
                showLock('保险箱已锁定');
            }
        });
    }

    function init() {
        if (global.top === global.self) { document.body.classList.add('standalone'); }
        topbar = new global.Topbar(byId('passTopbar'), {
            brand: '🔐 账号密码管理',
            items: [{ id: 'passStatus', text: '加载中…', variant: 'subtitle' }],
            actions: [
                { id: 'btnTheme', text: '🌙 深色', title: '切换明暗主题', variant: 'ghost', standalone: true },
                { id: 'btnStats', text: '📊 使用统计', title: '查看访问频率统计', variant: 'ghost' },
                { id: 'btnChpass', text: '🔑 修改口令', title: '重新加密保险箱', variant: 'ghost' },
                { id: 'btnRefresh', text: '↻ 刷新', title: '刷新数据', variant: 'ghost' },
                { id: 'btnLock', text: '🔒 锁定', title: '清除会话口令并锁定', variant: 'ghost' }
            ]
        });
        els = {
            passError: byId('passError'), passToast: byId('passToast'),
            lockView: byId('lockView'), lockTitle: byId('lockTitle'),
            lockDesc: byId('lockDesc'), lockMeta: byId('lockMeta'),
            lockGenOutput: byId('lockGenOutput'), unlockForm: byId('unlockForm'),
            inpPassphrase: byId('inpPassphrase'), inpConfirm: byId('inpConfirm'),
            confirmRow: byId('confirmRow'), btnUnlock: byId('btnUnlock'),
            btnLockGenerate: byId('btnLockGenerate'),
            mainView: byId('mainView'), tabItems: byId('tabItems'), tabStats: byId('tabStats'),
            sidebarFilters: byId('sidebarFilters'), inpSearch: byId('inpSearch'),
            selTag: byId('selTag'), selSort: byId('selSort'),
            listMeta: byId('listMeta'), btnNew: byId('btnNew'), entryList: byId('entryList'),
            emptyState: byId('emptyState'), detailView: byId('detailView'),
            detailSite: byId('detailSite'), detailMeta: byId('detailMeta'),
            detailAccount: byId('detailAccount'), detailPassword: byId('detailPassword'),
            detailRegistered: byId('detailRegistered'), detailTags: byId('detailTags'),
            detailNote: byId('detailNote'), detailUsage: byId('detailUsage'),
            btnEdit: byId('btnEdit'), btnDelete: byId('btnDelete'),
            btnReveal: byId('btnReveal'), btnHide: byId('btnHide'),
            btnCopyAccount: byId('btnCopyAccount'), btnCopyPass: byId('btnCopyPass'),
            statsView: byId('statsView'), statsCards: byId('statsCards'),
            statsBars: byId('statsBars'), statsDaily: byId('statsDaily'), statsLogs: byId('statsLogs'),
            editModal: byId('editModal'), editTitle: byId('editTitle'), editForm: byId('editForm'),
            editError: byId('editError'), inpSite: byId('inpSite'), inpAccount: byId('inpAccount'),
            inpPassword: byId('inpPassword'), inpRegistered: byId('inpRegistered'),
            inpTags: byId('inpTags'), inpNote: byId('inpNote'),
            btnGenPassword: byId('btnGenPassword'), btnEditClose: byId('btnEditClose'),
            btnEditCancel: byId('btnEditCancel'), btnEditSave: byId('btnEditSave'),
            confirmModal: byId('confirmModal'), confirmTitle: byId('confirmTitle'),
            confirmMessage: byId('confirmMessage'), btnConfirmOk: byId('btnConfirmOk'),
            btnConfirmCancel: byId('btnConfirmCancel'), btnConfirmClose: byId('btnConfirmClose'),
            chpassModal: byId('chpassModal'), chpassForm: byId('chpassForm'),
            chpassError: byId('chpassError'), inpNewPass: byId('inpNewPass'),
            inpNewPassConfirm: byId('inpNewPassConfirm'), btnChpassClose: byId('btnChpassClose'),
            btnChpassCancel: byId('btnChpassCancel'), btnChpassSave: byId('btnChpassSave'),
            btnTheme: byId('btnTheme')
        };
        els.inpSearch.value = state.q;
        els.selSort.value = state.sort;
        updateThemeLabel();
        bindEvents();
        updateTopbarStatus();
        loadStatus();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
