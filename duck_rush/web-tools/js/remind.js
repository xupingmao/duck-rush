/**
 * 提醒事项前端：通过 WSGI 接口 /api/wsgi/remind.py（对外 /api/remind）读写数据。
 * 与 duck-remind CLI / 守护进程共享同一份服务端持久化数据。
 *
 * 浏览器通知：通过 Notification API 实现，需 http://localhost（或 HTTPS）与用户授权；
 * 到期时由 due=1 原子认领提醒，避免桌面弹窗与浏览器通知重复弹出。
 */
(function () {
    'use strict';

    var API_PATH = '/api/remind';
    var POLL_MS = 3000;
    var STATE_LABELS = { pending: '待提醒', triggered: '提醒中', done: '已完成' };

    var state = {
        status: 'active',
        query: '',
        items: [],
        stats: {},
        browserNotify: false,
        daemonRunning: false,
        activeItem: null
    };

    var els = {
        form: document.getElementById('createForm'),
        time: document.getElementById('inputTime'),
        message: document.getElementById('inputMessage'),
        snooze: document.getElementById('inputSnooze'),
        stats: document.getElementById('remindStats'),
        search: document.getElementById('inputSearch'),
        list: document.getElementById('remindList'),
        empty: document.getElementById('remindEmpty'),
        notice: document.getElementById('remindNotice'),
        daemon: document.getElementById('daemonStatus'),
        filters: document.querySelectorAll('.remind-filter'),
        chips: document.querySelectorAll('.remind-chip'),
        clearDone: document.getElementById('btnClearDone'),
        refresh: document.getElementById('btnRefresh'),
        theme: document.getElementById('btnTheme'),
        notifyStatus: document.getElementById('notifyStatus'),
        notifyHint: document.getElementById('notifyHint'),
        btnEnableNotify: document.getElementById('btnEnableNotify'),
        btnTestNotify: document.getElementById('btnTestNotify'),
        chkBrowserMode: document.getElementById('chkBrowserMode'),
        activeAlert: document.getElementById('activeAlert'),
        activeAlertText: document.getElementById('activeAlertText'),
        btnAlertClose: document.getElementById('btnAlertClose'),
        btnAlertSnooze: document.getElementById('btnAlertSnooze')
    };

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function showNotice(message) {
        els.notice.textContent = message;
        els.notice.hidden = false;
        if (showNotice.timer) clearTimeout(showNotice.timer);
        showNotice.timer = setTimeout(function () { els.notice.hidden = true; }, 4000);
    }

    function callApi(spec) {
        return window.DuckCgi.call(Object.assign({ path: API_PATH }, spec))
            .catch(function (err) {
                showNotice(err.message || '请求失败');
                return null;
            });
    }

    function formatCountdown(ts) {
        var diff = Math.floor(Number(ts || 0) - Date.now() / 1000);
        if (diff <= 0) return '已到期';
        if (diff < 60) return '还有 ' + diff + ' 秒';
        if (diff < 3600) return '还有 ' + Math.floor(diff / 60) + ' 分 ' + (diff % 60) + ' 秒';
        if (diff < 86400) return '还有 ' + Math.floor(diff / 3600) + ' 小时 ' + Math.floor((diff % 3600) / 60) + ' 分';
        return '还有 ' + Math.floor(diff / 86400) + ' 天 ' + Math.floor((diff % 86400) / 3600) + ' 小时';
    }

    function renderItem(item) {
        var status = item.status || 'pending';
        var due = status !== 'done' && Number(item.remind_time) <= Date.now() / 1000;
        var countdown = status === 'done' ? '' : formatCountdown(item.remind_time);
        var urgent = due ? ' urgent' : '';
        var actions = '';
        if (status !== 'done') {
            actions =
                '<button class="remind-btn small primary" type="button" data-action="close">完成</button>' +
                '<button class="remind-btn small" type="button" data-action="snooze">稍后</button>';
        }
        actions += '<button class="remind-btn small danger" type="button" data-action="delete">删除</button>';

        return '<li class="remind-item' + (status === 'done' ? ' done' : '') +
            (due ? ' due' : '') + '" data-id="' + escapeHtml(item.id) + '">' +
            '<div class="remind-item-main">' +
            '<div class="remind-item-title">' + escapeHtml(item.message) + '</div>' +
            '<div class="remind-item-meta">' +
            '<span class="remind-badge ' + escapeHtml(status) + '">' +
                escapeHtml(STATE_LABELS[status] || status) + '</span>' +
            '<span>' + escapeHtml(item.time_text || '') + '</span>' +
            (countdown ? '<span class="countdown' + urgent + '" data-countdown="' +
                escapeHtml(item.remind_time) + '">' + escapeHtml(countdown) + '</span>' : '') +
            '<span>稍后 ' + escapeHtml(item.snooze_min) + ' 分</span>' +
            (item.channel === 'browser' ? '<span>🔔 浏览器</span>' : '') +
            '</div></div>' +
            '<div class="remind-item-actions">' + actions + '</div></li>';
    }

    function render() {
        var s = state.stats || {};
        els.stats.textContent = '共 ' + (s.total || 0) + ' 条 · 待提醒 ' +
            (s.active || 0) + ' · 已完成 ' + (s.done || 0);
        els.daemon.textContent = '守护进程：' +
            (state.daemonRunning ? '运行中' : '未运行');
        if (document.activeElement !== els.chkBrowserMode) {
            els.chkBrowserMode.checked = state.browserNotify;
        }

        var keyword = state.query.toLowerCase();
        var items = state.items.filter(function (item) {
            return !keyword || String(item.message || '').toLowerCase().indexOf(keyword) >= 0;
        });
        els.list.innerHTML = items.map(renderItem).join('');
        els.empty.hidden = items.length > 0;
    }

    function updateCountdowns() {
        var nodes = els.list.querySelectorAll('[data-countdown]');
        for (var i = 0; i < nodes.length; i++) {
            var node = nodes[i];
            node.textContent = formatCountdown(node.getAttribute('data-countdown'));
            node.classList.toggle('urgent', Number(node.getAttribute('data-countdown')) <= Date.now() / 1000);
        }
    }

    function load() {
        return callApi({ method: 'GET', query: { status: state.status } }).then(function (data) {
            if (!data) return;
            state.items = data.items || [];
            state.stats = data.stats || {};
            state.browserNotify = !!data.browser_notify;
            state.daemonRunning = !!data.daemon_running;
            render();
            refreshNotifyUI();
        });
    }

    function showActiveAlert(item) {
        if (!item) return;
        state.activeItem = item;
        els.activeAlertText.textContent = item.message;
        els.activeAlert.hidden = false;
    }

    function hideActiveAlert() {
        state.activeItem = null;
        els.activeAlert.hidden = true;
    }

    function handleAction(id, action) {
        return callApi({
            method: 'PUT',
            body: { id: id, action: action, snooze: Number(els.snooze.value) || 5 }
        }).then(function (data) {
            if (!data) return;
            if (state.activeItem && String(state.activeItem.id) === String(id)) {
                hideActiveAlert();
            }
            return load();
        });
    }

    // ---- 浏览器通知 ----
    function notificationAvailable() {
        return 'Notification' in window && window.isSecureContext !== false;
    }

    function refreshNotifyUI() {
        if (!notificationAvailable()) {
            els.notifyStatus.textContent = '浏览器通知：当前环境不可用';
            els.notifyStatus.className = 'notify-title denied';
            els.notifyHint.textContent = '需通过 http://localhost 或 HTTPS 访问（file:// 下浏览器不允许通知）；在工具中心内嵌时可用「新 Tab 页打开」。';
            els.btnEnableNotify.disabled = true;
            els.btnEnableNotify.hidden = false;
            els.btnTestNotify.hidden = true;
            els.chkBrowserMode.disabled = true;
            return;
        }
        var permission = Notification.permission;
        els.btnEnableNotify.disabled = false;
        els.chkBrowserMode.disabled = false;
        if (permission === 'granted') {
            els.notifyStatus.textContent = '浏览器通知：已授权';
            els.notifyStatus.className = 'notify-title granted';
            els.btnEnableNotify.hidden = true;
            els.btnTestNotify.hidden = false;
            els.notifyHint.textContent = state.browserNotify
                ? '到期提醒将由浏览器通知弹出；若页面关闭超时，守护进程会自动用桌面弹窗兜底。'
                : '勾选「替代桌面弹窗」后，到期提醒改由浏览器通知推送。';
        } else if (permission === 'denied') {
            els.notifyStatus.textContent = '浏览器通知：已被拒绝';
            els.notifyStatus.className = 'notify-title denied';
            els.btnEnableNotify.disabled = true;
            els.btnEnableNotify.hidden = false;
            els.btnTestNotify.hidden = true;
            els.notifyHint.textContent = '请在浏览器地址栏左侧的站点权限设置中允许通知，然后刷新页面。';
        } else {
            els.notifyStatus.textContent = '浏览器通知：等待授权';
            els.notifyStatus.className = 'notify-title';
            els.btnEnableNotify.hidden = false;
            els.btnTestNotify.hidden = true;
            els.notifyHint.textContent = '点击「开启浏览器通知」授权；到期后即使切到其他标签页也能收到系统通知。';
        }
    }

    function requestNotifyPermission() {
        if (!notificationAvailable()) {
            showNotice('当前环境不支持浏览器通知，请使用 duck-remind web 打开页面');
            return Promise.resolve(false);
        }
        return Promise.resolve(Notification.requestPermission()).then(function (result) {
            refreshNotifyUI();
            return result === 'granted';
        }).catch(function (err) {
            showNotice('通知授权失败: ' + (err && err.message ? err.message : err));
            return false;
        });
    }

    function showNotification(title, body, tag) {
        if (!notificationAvailable() || Notification.permission !== 'granted') return;
        try {
            var notification = new Notification(title, {
                body: body,
                tag: tag,
                requireInteraction: true
            });
            notification.onclick = function () {
                window.focus();
                if (state.activeItem) showActiveAlert(state.activeItem);
                notification.close();
            };
        } catch (err) {
            showNotice('弹出浏览器通知失败: ' + (err && err.message ? err.message : err));
        }
    }

    function setBrowserMode(enabled) {
        if (enabled && (!notificationAvailable() || Notification.permission !== 'granted')) {
            requestNotifyPermission().then(function (granted) {
                if (granted) setBrowserMode(true);
                else els.chkBrowserMode.checked = false;
            });
            return;
        }
        return callApi({ method: 'PUT', body: { browser_notify: enabled } }).then(function (data) {
            if (!data) {
                els.chkBrowserMode.checked = !enabled;
                return;
            }
            state.browserNotify = !!data.browser_notify;
            els.chkBrowserMode.checked = state.browserNotify;
            refreshNotifyUI();
            showNotice(state.browserNotify ? '已切换为浏览器通知模式' : '已切换为桌面弹窗模式');
        });
    }

    function pollDue() {
        if (!state.browserNotify || !notificationAvailable() || Notification.permission !== 'granted') {
            return;
        }
        callApi({ method: 'GET', query: { due: '1', channel: 'browser' } }).then(function (data) {
            if (!data || !data.item) return;
            var item = data.item;
            if (state.activeItem && String(state.activeItem.id) === String(item.id)) return;
            showActiveAlert(item);
            showNotification('⏰ 提醒', item.message, 'duck-remind-' + item.id);
            return load();
        });
    }

    // ---- 事件绑定 ----
    els.form.addEventListener('submit', function (event) {
        event.preventDefault();
        var time = els.time.value.trim();
        var message = els.message.value.trim();
        if (!time || !message) return;
        callApi({
            method: 'POST',
            body: {
                time: time,
                message: message,
                snooze: Number(els.snooze.value) || 5
            }
        }).then(function (data) {
            if (!data) return;
            els.message.value = '';
            els.message.focus();
            return load();
        });
    });

    els.chips.forEach(function (chip) {
        chip.addEventListener('click', function () {
            els.time.value = chip.getAttribute('data-time');
            els.message.focus();
        });
    });

    els.list.addEventListener('click', function (event) {
        var target = event.target.closest('[data-action]');
        if (!target) return;
        var row = target.closest('.remind-item');
        if (!row) return;
        var id = row.getAttribute('data-id');
        var action = target.getAttribute('data-action');
        if (action === 'delete') {
            callApi({ method: 'DELETE', query: { id: id } }).then(function (data) {
                if (data) return load();
            });
        } else if (action === 'close' || action === 'snooze') {
            handleAction(id, action);
        }
    });

    els.btnAlertClose.addEventListener('click', function () {
        if (state.activeItem) handleAction(state.activeItem.id, 'close');
    });
    els.btnAlertSnooze.addEventListener('click', function () {
        if (state.activeItem) handleAction(state.activeItem.id, 'snooze');
    });

    els.filters.forEach(function (btn) {
        btn.addEventListener('click', function () {
            state.status = btn.getAttribute('data-status');
            els.filters.forEach(function (item) {
                item.classList.toggle('active', item === btn);
            });
            load();
        });
    });

    var searchTimer = null;
    els.search.addEventListener('input', function () {
        if (searchTimer) clearTimeout(searchTimer);
        searchTimer = setTimeout(function () {
            state.query = els.search.value.trim();
            render();
        }, 200);
    });

    els.clearDone.addEventListener('click', function () {
        callApi({ method: 'DELETE', query: { done: '1' } }).then(function (data) {
            if (!data) return;
            showNotice('已清空 ' + data.deleted + ' 条已完成提醒');
            return load();
        });
    });

    els.btnEnableNotify.addEventListener('click', function () {
        requestNotifyPermission().then(function (granted) {
            if (granted) setBrowserMode(true);
        });
    });

    els.btnTestNotify.addEventListener('click', function () {
        showNotification('⏰ 测试提醒', 'duck-remind 浏览器通知已正常工作', 'duck-remind-test');
    });

    els.chkBrowserMode.addEventListener('change', function () {
        setBrowserMode(els.chkBrowserMode.checked);
    });

    els.refresh.addEventListener('click', load);
    document.addEventListener('visibilitychange', function () {
        if (!document.hidden) load();
    });
    setInterval(updateCountdowns, 1000);
    setInterval(pollDue, POLL_MS);

    if (window.self === window.top) {
        document.body.classList.add('standalone');
        function syncThemeLabel() {
            var theme = document.documentElement.getAttribute('data-theme') || 'light';
            els.theme.textContent = theme === 'light' ? '🌙 深色' : '☀️ 浅色';
        }
        syncThemeLabel();
        els.theme.addEventListener('click', function () {
            var current = document.documentElement.getAttribute('data-theme') || 'light';
            var next = current === 'light' ? 'dark' : 'light';
            document.documentElement.setAttribute('data-theme', next);
            try { localStorage.setItem('shell_theme', next); } catch (e) {}
            syncThemeLabel();
        });
    }

    refreshNotifyUI();
    load();
})();
