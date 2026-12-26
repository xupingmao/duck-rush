/**
 * Worker 池管理页面：/api/pool 进程内接口（与 duck-pool CLI 共用后端）。
 */
(function (global) {
    'use strict';

    var API_URL = '/api/pool';
    var POLL_MS = 3000;
    var core = {};

    function esc(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    /** 秒数格式化为可读时长。 */
    function formatDuration(value) {
        var seconds = Math.max(0, Math.floor(Number(value) || 0));
        if (seconds < 60) { return seconds + 's'; }
        if (seconds < 3600) {
            return Math.floor(seconds / 60) + 'm' + String(seconds % 60).padStart(2, '0') + 's';
        }
        return Math.floor(seconds / 3600) + 'h' + String(Math.floor((seconds % 3600) / 60)).padStart(2, '0') + 'm';
    }

    /** 单个 worker 槽的展示状态。 */
    function slotState(slot) {
        if (!slot || !slot.alive) { return { label: '已回收', cls: 'off' }; }
        if (slot.busy) { return { label: '忙碌', cls: 'busy' }; }
        if (slot.responsive === false) { return { label: '无响应', cls: 'warn' }; }
        return { label: '空闲', cls: 'ok' };
    }

    /** 把接口快照整理成指标卡片数据。 */
    function snapshotView(payload) {
        var stats = payload && payload.stats ? payload.stats : null;
        if (!payload || !payload.available || !stats) {
            return { available: false, metrics: [] };
        }
        return {
            available: true,
            metrics: [
                { label: '存活 Worker', value: (stats.workers_alive || 0) + ' / ' + (stats.workers || 0),
                  sub: '忙碌 ' + (stats.workers_busy || 0), cls: 'ok' },
                { label: '累计请求', value: String(stats.requests || 0),
                  sub: '平均 ' + (stats.avg_ms || 0) + ' ms' },
                { label: '错误 / 超时', value: (stats.errors || 0) + ' / ' + (stats.timeouts || 0),
                  sub: '', cls: (stats.errors || 0) > 0 ? 'warn' : '' },
                { label: '缓存条目', value: String(stats.entries || 0),
                  sub: '加载 ' + (stats.loads || 0) + ' / 重载 ' + (stats.reloads || 0) },
                { label: '空闲回收', value: (stats.idle_seconds || 0) + 's',
                  sub: '缓存上限 ' + (stats.max_entries || 0) },
                { label: '运行时长', value: formatDuration(stats.uptime || 0),
                  sub: '请求超时 ' + (stats.timeout || 0) + 's' }
            ]
        };
    }

    core.esc = esc;
    core.formatDuration = formatDuration;
    core.slotState = slotState;
    core.snapshotView = snapshotView;
    core.API_URL = API_URL;

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = core;
    }
    if (typeof document === 'undefined' || typeof global.DuckCgi === 'undefined') {
        return;
    }

    var state = { payload: null, busy: false };
    var els = {};
    var toastTimer = null;

    function byId(id) { return document.getElementById(id); }

    function toast(message, isError) {
        if (!els.toast) { return; }
        els.toast.textContent = message;
        els.toast.className = 'pool-toast' + (isError ? ' error' : '');
        els.toast.hidden = false;
        if (toastTimer) { clearTimeout(toastTimer); }
        toastTimer = setTimeout(function () { els.toast.hidden = true; }, 3200);
    }

    function setBusy(busy) {
        state.busy = busy;
        var buttons = document.querySelectorAll('.pool-btn');
        for (var i = 0; i < buttons.length; i++) {
            if (buttons[i].id !== 'btnTheme') { buttons[i].disabled = busy; }
        }
    }

    function callApi(method, payload, quiet) {
        var spec = { url: API_URL, method: method };
        if (payload !== null && payload !== undefined) { spec.body = payload; }
        return global.DuckCgi.call(spec).catch(function (err) {
            if (!quiet) { toast(err.message || '请求失败', true); }
            throw err;
        });
    }

    function renderMetrics(view) {
        if (!view.available) {
            els.poolMetrics.innerHTML = '<div class="pool-card pool-empty">Worker 池不可用</div>';
            return;
        }
        var html = '';
        view.metrics.forEach(function (m) {
            html += '<div class="pool-metric">' +
                '<div class="pool-metric-label">' + esc(m.label) + '</div>' +
                '<div class="pool-metric-value ' + esc(m.cls || '') + '">' + esc(m.value) + '</div>' +
                (m.sub ? '<div class="pool-metric-sub">' + esc(m.sub) + '</div>' : '') +
                '</div>';
        });
        els.poolMetrics.innerHTML = html;
    }

    function renderSlot(slot) {
        var info = slotState(slot);
        var paths = slot.paths || [];
        var pathHtml = paths.length
            ? paths.map(function (p) {
                return '<div class="pool-path" title="' + esc(p) + '">' + esc(p) + '</div>';
            }).join('')
            : '<div class="pool-path">-</div>';
        var alive = !!slot.alive;
        return '<article class="pool-slot">' +
            '<div class="pool-slot-head">' +
              '<div><span class="pool-slot-name">#' + esc(slot.index) + '</span>' +
              '<span class="pool-slot-pid">PID ' + esc(slot.pid || '-') + '</span></div>' +
              '<span class="pool-badge ' + esc(info.cls) + '">' + esc(info.label) + '</span>' +
            '</div>' +
            '<div class="pool-slot-grid">' +
              kv('请求 / 错误', (slot.requests || 0) + ' / ' + (slot.errors || 0)) +
              kv('闲置 / 运行', (alive ? Number(slot.idle_seconds || 0).toFixed(1) + 's' : '-') + ' / ' + formatDuration(slot.uptime || 0)) +
              kv('缓存条目', String(slot.entries || 0)) +
              kv('加载 / 重载', (slot.loads || 0) + ' / ' + (slot.reloads || 0)) +
              kv('驱逐', String(slot.evictions || 0)) +
              kv('存活', alive ? '是' : '否') +
            '</div>' +
            '<div class="pool-slot-paths"><div class="pool-path-title">已缓存脚本 (' + paths.length + ')</div>' + pathHtml + '</div>' +
            '<div class="pool-slot-actions">' +
              '<button class="pool-btn small" type="button" data-action="restart" data-slot="' + esc(slot.index) + '">重启</button>' +
              '<button class="pool-btn small" type="button" data-action="clear_cache" data-slot="' + esc(slot.index) + '">清空缓存</button>' +
            '</div>' +
            '</article>';
    }

    function kv(label, value) {
        return '<div><div class="pool-kv-label">' + esc(label) + '</div>' +
            '<div class="pool-kv-value">' + esc(value) + '</div></div>';
    }

    function render(payload) {
        state.payload = payload;
        var view = snapshotView(payload);
        renderMetrics(view);

        var stats = payload.stats;
        if (!view.available) {
            els.poolBanner.hidden = false;
            els.poolBannerText.textContent = payload.message || '无法连接 HTTP 服务器';
            els.poolSubtitle.textContent = '需以 HTTP 模式启动服务（duck-web-tools）';
            els.slotList.innerHTML = '<div class="pool-empty">暂无 Worker 数据</div>';
            els.slotMeta.textContent = '-';
            return;
        }
        els.poolBanner.hidden = true;
        els.poolSubtitle.textContent = '服务主进程内的 WSGI worker 池 · ' + new Date().toLocaleTimeString();

        var slots = stats.slots || [];
        els.slotMeta.textContent = '共 ' + slots.length + ' 个槽，存活 ' + (stats.workers_alive || 0) + ' 个';
        els.slotList.innerHTML = slots.length
            ? slots.map(renderSlot).join('')
            : '<div class="pool-empty">暂无 Worker 槽位</div>';

        if (document.activeElement !== els.inpWorkers) { els.inpWorkers.value = stats.workers; }
        if (document.activeElement !== els.inpIdle) { els.inpIdle.value = stats.idle_seconds; }
        if (document.activeElement !== els.inpMaxEntries) { els.inpMaxEntries.value = stats.max_entries; }
        if (document.activeElement !== els.inpTimeout) { els.inpTimeout.value = stats.timeout; }
        if (typeof stats.auto_scale === 'boolean' &&
            document.activeElement !== els.chkAutoScale) {
            els.chkAutoScale.checked = stats.auto_scale;
        }
    }

    function load(silent) {
        if (state.busy) { return Promise.resolve(); }
        setBusy(true);
        return callApi('GET', null, !!silent).then(function (data) {
            render(data);
        }).catch(function () {}).then(function () {
            setBusy(false);
        });
    }

    function post(payload, successText) {
        if (state.busy) { return Promise.resolve(); }
        setBusy(true);
        return callApi('POST', payload, false).then(function (data) {
            toast(successText || '操作成功');
            return load(true);
        }).catch(function () {}).then(function () {
            setBusy(false);
        });
    }

    function bindEvents() {
        els.btnRefresh.addEventListener('click', function () { load(false); });
        els.btnBannerRetry.addEventListener('click', function () { load(false); });
        els.btnReapIdle.addEventListener('click', function () {
            post({ action: 'reap_idle' }, '已回收空闲 worker');
        });
        els.btnReapForce.addEventListener('click', function () {
            post({ action: 'reap_idle', force: true }, '已强制释放空闲 worker 内存');
        });
        els.btnClearCache.addEventListener('click', function () {
            post({ action: 'clear_cache' }, '已清空全部脚本缓存');
        });
        els.btnRestartAll.addEventListener('click', function () {
            if (!global.confirm('确定重启全部 worker？进行中的请求会中断。')) { return; }
            post({ action: 'restart' }, '已重启全部 worker');
        });
        els.configForm.addEventListener('submit', function (event) {
            event.preventDefault();
            var workers = parseInt(els.inpWorkers.value, 10);
            var idle = parseFloat(els.inpIdle.value);
            var maxEntries = parseInt(els.inpMaxEntries.value, 10);
            var timeout = parseFloat(els.inpTimeout.value);
            var configPayload = { action: 'configure' };
            if (!isNaN(idle)) { configPayload.idle_seconds = idle; }
            if (!isNaN(maxEntries)) { configPayload.max_entries = maxEntries; }
            if (!isNaN(timeout)) { configPayload.timeout = timeout; }
            var autoScale = !!els.chkAutoScale.checked;
            var autoScaleNeeded = state.payload && state.payload.stats &&
                typeof state.payload.stats.auto_scale === 'boolean' &&
                autoScale !== state.payload.stats.auto_scale;
            if (autoScaleNeeded) { configPayload.auto_scale = autoScale; }
            var resizeNeeded = !isNaN(workers) && state.payload && state.payload.stats &&
                workers !== state.payload.stats.workers;
            var configNeeded = Object.keys(configPayload).length > 1;
            if (!resizeNeeded && !configNeeded) {
                toast('请修改至少一项参数', true);
                return;
            }
            var chain = Promise.resolve();
            if (resizeNeeded) {
                chain = chain.then(function () {
                    return post({ action: 'resize', workers: workers }, 'worker 数量已调整为 ' + workers);
                });
            }
            if (configNeeded) {
                chain = chain.then(function () { return post(configPayload, '配置已更新'); });
            }
        });
        els.slotList.addEventListener('click', function (event) {
            var target = event.target;
            while (target && target !== els.slotList) {
                if (target.dataset && target.dataset.action) {
                    var slot = parseInt(target.dataset.slot, 10);
                    if (isNaN(slot)) { return; }
                    if (target.dataset.action === 'restart') {
                        post({ action: 'restart', slot: slot }, '已重启 #' + slot);
                    } else if (target.dataset.action === 'clear_cache') {
                        post({ action: 'clear_cache', slot: slot }, '已清空 #' + slot + ' 缓存');
                    }
                    return;
                }
                target = target.parentNode;
            }
        });
        els.chkAuto.addEventListener('change', function () {
            state.auto = els.chkAuto.checked;
        });
        state.auto = els.chkAuto.checked;

        var btnTheme = els.btnTheme;
        if (btnTheme) {
            function syncThemeLabel() {
                var theme = document.documentElement.getAttribute('data-theme') || 'light';
                btnTheme.textContent = theme === 'light' ? '🌙 深色' : '☀️ 浅色';
            }
            syncThemeLabel();
            btnTheme.addEventListener('click', function () {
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
            poolSubtitle: byId('poolSubtitle'),
            poolBanner: byId('poolBanner'),
            poolBannerText: byId('poolBannerText'),
            btnBannerRetry: byId('btnBannerRetry'),
            btnRefresh: byId('btnRefresh'),
            btnTheme: byId('btnTheme'),
            chkAuto: byId('chkAuto'),
            poolMetrics: byId('poolMetrics'),
            configForm: byId('configForm'),
            inpWorkers: byId('inpWorkers'),
            inpIdle: byId('inpIdle'),
            inpMaxEntries: byId('inpMaxEntries'),
            inpTimeout: byId('inpTimeout'),
            chkAutoScale: byId('chkAutoScale'),
            btnReapIdle: byId('btnReapIdle'),
            btnReapForce: byId('btnReapForce'),
            btnClearCache: byId('btnClearCache'),
            btnRestartAll: byId('btnRestartAll'),
            slotList: byId('slotList'),
            slotMeta: byId('slotMeta'),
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
