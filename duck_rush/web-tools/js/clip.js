/**
 * clip.js — duck-clip Web 交互页面（剪贴板历史）
 *
 * 纯函数挂在 DuckClipCore（支持 Node 单测），UI 仅在浏览器环境初始化。
 * 数据通过 DuckCgi.call 访问 /api/clip（WSGI 脚本 wsgi/clip.py）。
 */
(function (global) {
    'use strict';

    var API_PATH = '/api/clip';
    var PAGE_SIZE = 50;
    var POLL_MS = 2000;

    function pad2(value) {
        return value < 10 ? '0' + value : String(value);
    }

    /** 时间戳(秒) -> 本地 "YYYY-MM-DD HH:MM:SS"；0/空返回 "-"。 */
    function formatDateTime(ts) {
        var value = Number(ts || 0);
        if (!value) { return '-'; }
        var d = new Date(value * 1000);
        if (isNaN(d.getTime())) { return '-'; }
        return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) +
            ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
    }

    /** 相对时间：刚刚 / N 秒前 / N 分钟前 / N 小时前 / N 天前，超过 30 天回退为日期。 */
    function formatRelative(ts, nowSec) {
        var value = Number(ts || 0);
        if (!value) { return '-'; }
        var now = nowSec === undefined || nowSec === null ? Date.now() / 1000 : Number(nowSec);
        var diff = Math.floor(now - value);
        if (diff < 5) { return '刚刚'; }
        if (diff < 60) { return diff + ' 秒前'; }
        if (diff < 3600) { return Math.floor(diff / 60) + ' 分钟前'; }
        if (diff < 86400) { return Math.floor(diff / 3600) + ' 小时前'; }
        if (diff < 86400 * 30) { return Math.floor(diff / 86400) + ' 天前'; }
        return formatDateTime(value).slice(0, 10);
    }

    /** 千分位数字：12345 -> "12,345"。 */
    function formatCount(value) {
        var num = Number(value || 0);
        if (isNaN(num)) { return '0'; }
        return String(Math.round(num)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    }

    /** 哈希前 8 位。 */
    function shortHash(hash) {
        return String(hash || '').slice(0, 8) || '-';
    }

    /** 内容类型标签。 */
    function kindLabel(kind) {
        return { text: '文本', files: '文件', image: '图片' }[kind] || '文本';
    }

    /** 列表项的大小 / 行数标签。 */
    function detailBadge(item) {
        var info = item || {};
        if (info.kind === 'image') {
            return (info.width && info.height ? info.width + '×' + info.height + ' · ' : '') +
                formatBytes(info.blob_size || 0);
        }
        if (info.kind === 'files') {
            return Number(info.lines || 0) + ' 个文件';
        }
        return Number(info.lines || 0) + ' 行 · ' + formatCount(info.size) + ' 字符';
    }

    /** 字节数转可读大小。 */
    function formatBytes(value) {
        var num = Number(value || 0);
        if (num < 1024) { return num + ' B'; }
        if (num < 1024 * 1024) { return (num / 1024).toFixed(1) + ' KB'; }
        return (num / 1024 / 1024).toFixed(2) + ' MB';
    }

    function escapeHtml(value) {
        return String(value === undefined || value === null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    /** 组装列表查询参数（去掉空值，过滤条件转 pinned=1）。 */
    function buildListQuery(state) {
        var query = {
            q: state && state.query ? state.query : '',
            limit: state && state.limit ? state.limit : PAGE_SIZE,
            offset: state && state.offset ? state.offset : 0
        };
        if (state && state.filter === 'pinned') {
            query.pinned = '1';
        } else if (state && ['text', 'files', 'image'].indexOf(state.filter) >= 0) {
            query.kind = state.filter;
        }
        if (!query.q) { delete query.q; }
        if (!query.offset) { delete query.offset; }
        return query;
    }

    var core = {
        formatDateTime: formatDateTime,
        formatRelative: formatRelative,
        formatCount: formatCount,
        shortHash: shortHash,
        formatBytes: formatBytes,
        kindLabel: kindLabel,
        detailBadge: detailBadge,
        escapeHtml: escapeHtml,
        buildListQuery: buildListQuery
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = core;
    }
    global.DuckClipCore = core;

    if (typeof document === 'undefined' || !global.DuckCgi) { return; }

    // ==================== 浏览器 UI ====================
    var state = {
        query: '',
        filter: 'all',
        limit: PAGE_SIZE,
        offset: 0,
        items: [],
        total: 0,
        stats: { total: 0, pinned: 0, chars: 0, db_size: 0 },
        config: { interval: 1, max_entries: 500, max_text_chars: 200000, max_image_bytes: 20 * 1024 * 1024 },
        daemonRunning: false,
        daemonPid: null,
        selectedId: null,
        selectedItem: null,
        auto: true,
        busy: false,
        serverNow: 0
    };
    var els = {};
    var toastTimer = null;
    var searchTimer = null;

    function byId(id) { return document.getElementById(id); }

    function toast(message, isError) {
        if (!els.toast) { return; }
        els.toast.textContent = message;
        els.toast.classList.toggle('error', !!isError);
        els.toast.hidden = false;
        if (toastTimer) { clearTimeout(toastTimer); }
        toastTimer = setTimeout(function () { els.toast.hidden = true; }, 2600);
    }

    function apiGet(query) {
        return global.DuckCgi.call({ path: API_PATH, method: 'GET', query: query || {} });
    }

    function apiPost(body) {
        return global.DuckCgi.call({ path: API_PATH, method: 'POST', body: body });
    }

    function applyListPayload(data) {
        state.items = data.items || [];
        state.total = Number(data.total || 0);
        state.stats = data.stats || state.stats;
        state.config = data.config || state.config;
        state.daemonRunning = !!data.daemon_running;
        state.daemonPid = data.daemon_pid || null;
        state.serverNow = Number(data.now || (Date.now() / 1000));
    }

    function load(silent) {
        if (state.busy) { return Promise.resolve(); }
        state.busy = true;
        return apiGet(buildListQuery(state)).then(function (data) {
            applyListPayload(data);
            render();
        }).catch(function (err) {
            if (!silent) { toast((err && err.message) || '加载失败', true); }
        }).then(function () {
            state.busy = false;
        });
    }

    function loadDetail(itemId, silent) {
        return apiGet({ id: itemId }).then(function (data) {
            if (state.selectedId !== itemId) { return; }
            state.selectedItem = data.item || null;
            renderDetail();
        }).catch(function (err) {
            if (!silent) { toast((err && err.message) || '加载详情失败', true); }
            state.selectedId = null;
            state.selectedItem = null;
            renderDetail();
        });
    }

    function renderHeader() {
        var cfg = state.config || {};
        var stats = state.stats || {};
        var interval = Number(cfg.interval || 1);
        els.clipStats.textContent =
            '共 ' + formatCount(stats.total) + ' 条 · 已固定 ' + formatCount(stats.pinned) +
            ' · 间隔 ' + interval + 's · 采集' + (state.daemonRunning ? '运行中' : '未运行');
        els.btnDaemon.textContent = state.daemonRunning ? '⏹ 停止采集' : '▶ 启动采集';
        els.btnDaemon.classList.toggle('active', state.daemonRunning);
        els.daemonBanner.hidden = state.daemonRunning;
    }

    function renderList() {
        var items = state.items || [];
        els.listMeta.textContent = '显示 ' + items.length + ' 条 / 共 ' + formatCount(state.total) + ' 条';
        if (!items.length) {
            var emptyText = state.query || state.filter !== 'all'
                ? '没有匹配的剪贴板记录'
                : '还没有剪贴板历史。启动采集后复制文本、文件或图片，等待几秒即可出现在这里。';
            els.clipList.innerHTML = '<div class="clip-empty">' + escapeHtml(emptyText) + '</div>';
        } else {
            var now = state.serverNow || Date.now() / 1000;
            els.clipList.innerHTML = items.map(function (item) {
                var active = item.id === state.selectedId ? ' selected' : '';
                var pinned = item.pin ? ' pinned' : '';
                var pinBadge = item.pin ? '<span class="clip-badge pin">★ 固定</span>' : '';
                return '<div class="clip-item' + active + pinned + '" data-id="' + item.id + '" tabindex="0">' +
                    '<div class="clip-item-top">' +
                        '<span class="clip-item-time" title="' + escapeHtml(formatDateTime(item.created_at)) + '">' +
                            escapeHtml(formatRelative(item.created_at, now)) + '</span>' +
                        '<span class="clip-item-tags">' + pinBadge +
                            '<span class="clip-badge kind-' + escapeHtml(item.kind || 'text') + '">' +
                            escapeHtml(kindLabel(item.kind)) + '</span>' +
                            '<span class="clip-badge">' + detailBadge(item) + '</span>' +
                        '</span>' +
                    '</div>' +
                    '<div class="clip-item-preview">' + escapeHtml(item.preview || '（空白内容）') + '</div>' +
                '</div>';
            }).join('');
        }
        var start = state.total ? state.offset + 1 : 0;
        var end = Math.min(state.offset + state.limit, state.total);
        var hasPrev = state.offset > 0;
        var hasNext = end < state.total;
        els.pager.hidden = !(hasPrev || hasNext);
        els.pageInfo.textContent = state.total ? (start + ' - ' + end + ' / ' + state.total) : '';
        els.btnPrev.disabled = !hasPrev;
        els.btnNext.disabled = !hasNext;
    }

    function renderDetail() {
        var item = state.selectedItem;
        var hasItem = !!(item && item.id);
        els.btnCopy.disabled = !hasItem;
        els.btnPin.disabled = !hasItem;
        els.btnDelete.disabled = !hasItem;
        els.btnSave.hidden = !(hasItem && item.kind === 'image' && item.image_url);
        if (!hasItem) {
            els.detailTitle.textContent = '详情';
            els.detailMeta.textContent = '点击左侧记录查看完整内容';
            els.detailContent.className = 'clip-content';
            els.detailContent.textContent = '点击左侧「历史记录」查看完整内容。';
            els.btnPin.textContent = '☆ 固定';
            return;
        }
        var kind = item.kind || 'text';
        els.detailTitle.textContent = '#' + item.id + ' · ' + kindLabel(kind) +
            (item.pin ? ' ★ 已固定' : '');
        els.detailMeta.textContent =
            formatDateTime(item.created_at) + ' · ' + detailBadge(item) +
            ' · hash ' + shortHash(item.hash);
        if (kind === 'image' && item.image_url) {
            els.detailContent.className = 'clip-content clip-image-view';
            els.detailContent.innerHTML =
                '<img src="' + escapeHtml(item.image_url) + '" alt="剪贴板图片">';
        } else if (kind === 'files') {
            var paths = [];
            try { paths = JSON.parse(item.text || '[]'); } catch (e) { paths = []; }
            els.detailContent.className = 'clip-content clip-files-view';
            els.detailContent.innerHTML = (Array.isArray(paths) ? paths : []).map(function (p) {
                return '<div class="clip-file-row" title="' + escapeHtml(p) + '">' +
                    '<span class="clip-file-icon">📄</span>' + escapeHtml(p) + '</div>';
            }).join('');
        } else {
            els.detailContent.className = 'clip-content';
            els.detailContent.textContent = item.text || '';
        }
        els.btnPin.textContent = item.pin ? '★ 取消固定' : '☆ 固定';
    }

    function render() {
        renderHeader();
        renderList();
        renderDetail();
    }

    function selectItem(itemId) {
        state.selectedId = itemId;
        renderList();
        els.btnCopy.disabled = true;
        els.btnPin.disabled = true;
        els.btnDelete.disabled = true;
        els.detailTitle.textContent = '加载中…';
        loadDetail(itemId, false);
    }

    function action(body, okMessage) {
        return apiPost(body).then(function (data) {
            if (okMessage) { toast(okMessage); }
            return data;
        }).catch(function (err) {
            toast((err && err.message) || '操作失败', true);
            throw err;
        });
    }

    function toggleDaemon() {
        var body = { action: state.daemonRunning ? 'stop_daemon' : 'start_daemon' };
        action(body).then(function (data) {
            applyListPayload(data);
            renderHeader();
            toast(state.daemonRunning ? '采集守护进程已启动' : '采集守护进程已停止');
            return load(true);
        }).catch(function () {});
    }

    function clearSelection() {
        state.selectedId = null;
        state.selectedItem = null;
    }

    function bindEvents() {
        els.btnRefresh.addEventListener('click', function () { load(false); });

        els.inputSearch.addEventListener('input', function () {
            if (searchTimer) { clearTimeout(searchTimer); }
            searchTimer = setTimeout(function () {
                state.query = els.inputSearch.value.trim();
                els.btnClearSearch.hidden = !state.query;
                state.offset = 0;
                load(false);
            }, 300);
        });
        els.btnClearSearch.addEventListener('click', function () {
            els.inputSearch.value = '';
            els.btnClearSearch.hidden = true;
            state.query = '';
            state.offset = 0;
            load(false);
        });

        Array.prototype.forEach.call(document.querySelectorAll('.clip-chip'), function (chip) {
            chip.addEventListener('click', function () {
                state.filter = chip.getAttribute('data-filter') || 'all';
                document.querySelectorAll('.clip-chip').forEach(function (el) {
                    el.classList.toggle('active', el === chip);
                });
                state.offset = 0;
                load(false);
            });
        });

        els.chkAuto.addEventListener('change', function () {
            state.auto = els.chkAuto.checked;
            toast(state.auto ? '已开启自动刷新' : '已关闭自动刷新');
        });

        els.btnScan.addEventListener('click', function () {
            action({ action: 'scan' }).then(function (data) {
                var result = data.result || {};
                applyListPayload(data);
                if (result.status === 'added' && result.item) {
                    toast('已记录新内容 #' + result.item.id);
                } else if (result.status === 'bumped' && result.item) {
                    toast('内容已存在，已置顶 #' + result.item.id);
                } else if (result.status === 'duplicate') {
                    toast('剪贴板内容与上次相同，无需记录');
                } else if (result.status === 'skipped') {
                    toast('已跳过：' + (result.reason || '非文本内容'));
                } else if (result.status === 'error') {
                    toast('扫描失败：' + (result.reason || '未知错误'), true);
                }
                render();
                return load(true);
            }).catch(function () {});
        });

        els.btnDaemon.addEventListener('click', toggleDaemon);
        els.btnBannerStart.addEventListener('click', toggleDaemon);

        els.btnClear.addEventListener('click', function () {
            if (!global.confirm('确定清空未固定的剪贴板历史吗？此操作不可撤销。')) { return; }
            action({ action: 'clear', keep_pinned: true }).then(function (data) {
                toast('已清空 ' + (data.deleted || 0) + ' 条记录（保留固定项）');
                if (state.selectedItem && !state.selectedItem.pin) { clearSelection(); }
                return load(true);
            }).catch(function () {});
        });

        els.clipList.addEventListener('click', function (event) {
            var node = event.target.closest('.clip-item');
            if (node) { selectItem(Number(node.getAttribute('data-id'))); }
        });
        els.clipList.addEventListener('keydown', function (event) {
            if (event.key !== 'Enter' && event.key !== ' ') { return; }
            var node = event.target.closest('.clip-item');
            if (node) {
                event.preventDefault();
                selectItem(Number(node.getAttribute('data-id')));
            }
        });

        els.btnSave.addEventListener('click', function () {
            var item = state.selectedItem;
            if (!item || !item.image_url) { return; }
            var link = document.createElement('a');
            link.href = item.image_url;
            link.download = 'clip-' + item.id + '.png';
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
        });

        els.btnCopy.addEventListener('click', function () {
            var item = state.selectedItem;
            if (!item) { return; }
            action({ action: 'copy', id: item.id }).then(function (data) {
                toast('已复制 #' + item.id + ' 到剪贴板');
                applyListPayload(data);
                return load(true).then(function () {
                    if (state.selectedId) { return loadDetail(state.selectedId, true); }
                    return undefined;
                });
            }).catch(function () {});
        });

        els.btnPin.addEventListener('click', function () {
            var item = state.selectedItem;
            if (!item) { return; }
            var next = !item.pin;
            action({ action: 'pin', id: item.id, pinned: next }).then(function () {
                toast(next ? '已固定 #' + item.id : '已取消固定 #' + item.id);
                state.selectedItem.pin = next;
                return load(true).then(function () { return loadDetail(item.id, true); });
            }).catch(function () {});
        });

        els.btnDelete.addEventListener('click', function () {
            var item = state.selectedItem;
            if (!item) { return; }
            if (!global.confirm('确定删除记录 #' + item.id + ' 吗？')) { return; }
            action({ action: 'delete', id: item.id }).then(function () {
                toast('已删除 #' + item.id);
                clearSelection();
                return load(true);
            }).catch(function () {});
        });

        els.btnPrev.addEventListener('click', function () {
            state.offset = Math.max(0, state.offset - state.limit);
            load(false);
        });
        els.btnNext.addEventListener('click', function () {
            if (state.offset + state.limit < state.total) {
                state.offset += state.limit;
                load(false);
            }
        });

        // 独立打开时启用主题切换（嵌入工具中心时由外壳控制主题）
        if (global.self === global.top) {
            document.body.classList.add('standalone');
            function syncThemeLabel() {
                var theme = document.documentElement.getAttribute('data-theme') || 'light';
                els.btnTheme.textContent = theme === 'light' ? '🌙 深色' : '☀️ 浅色';
            }
            syncThemeLabel();
            els.btnTheme.addEventListener('click', function () {
                var current = document.documentElement.getAttribute('data-theme') || 'light';
                var next = current === 'light' ? 'dark' : 'light';
                document.documentElement.setAttribute('data-theme', next);
                try { localStorage.setItem('shell_theme', next); } catch (e) {}
                syncThemeLabel();
            });
        }

        document.addEventListener('visibilitychange', function () {
            if (!document.hidden && state.auto) { load(true); }
        });
    }

    function init() {
        els = {
            clipStats: byId('clipStats'),
            daemonBanner: byId('daemonBanner'),
            btnBannerStart: byId('btnBannerStart'),
            inputSearch: byId('inputSearch'),
            btnClearSearch: byId('btnClearSearch'),
            chkAuto: byId('chkAuto'),
            btnScan: byId('btnScan'),
            btnDaemon: byId('btnDaemon'),
            btnClear: byId('btnClear'),
            btnRefresh: byId('btnRefresh'),
            btnTheme: byId('btnTheme'),
            clipList: byId('clipList'),
            listMeta: byId('listMeta'),
            pager: byId('pager'),
            btnPrev: byId('btnPrev'),
            btnNext: byId('btnNext'),
            pageInfo: byId('pageInfo'),
            detailTitle: byId('detailTitle'),
            detailMeta: byId('detailMeta'),
            detailContent: byId('detailContent'),
            btnCopy: byId('btnCopy'),
            btnSave: byId('btnSave'),
            btnPin: byId('btnPin'),
            btnDelete: byId('btnDelete'),
            toast: byId('toast')
        };
        bindEvents();
        load(false);
        setInterval(function () {
            if (state.auto && !document.hidden) { load(true); }
        }, POLL_MS);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
