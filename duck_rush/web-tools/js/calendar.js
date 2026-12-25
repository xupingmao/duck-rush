/**
 * calendar.js — Duck 日历 Web 界面
 *
 * 通过 /api/wsgi/calendar_api.py 与 duck-calendar CLI 共享 SQLite 日程数据。
 * 日程新增/编辑统一在弹窗中完成；纯 ES6，不依赖外部库，不调用原生 alert/confirm/prompt。
 */
(function () {
    'use strict';

    const state = {
        year: new Date().getFullYear(),
        month: new Date().getMonth() + 1,
        selectedDate: formatDate(new Date()),
        monthEvents: [],
        today: formatDate(new Date()),
        editingId: null,
        currentTab: 'month'
    };

    function pad2(n) {
        return String(n).padStart(2, '0');
    }

    function formatDate(d) {
        return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
    }

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function el(id) {
        return document.getElementById(id);
    }

    function showToast(message) {
        const toast = document.createElement('div');
        toast.className = 'toast';
        toast.textContent = message;
        document.body.appendChild(toast);
        requestAnimationFrame(() => toast.classList.add('show'));
        setTimeout(() => {
            toast.classList.remove('show');
            setTimeout(() => toast.remove(), 320);
        }, 2600);
    }

    function showModal(title, message) {
        el('modal-title').textContent = title;
        el('modal-message').textContent = message;
        el('modal-overlay').classList.add('show');
    }

    function closeModal() {
        el('modal-overlay').classList.remove('show');
    }

    function showConfirm(message, onConfirm) {
        const overlay = document.createElement('div');
        overlay.className = 'modal-overlay show';
        const modal = document.createElement('div');
        modal.className = 'modal';
        modal.innerHTML =
            '<div class="modal-title">确认</div>' +
            '<div class="modal-message">' + escapeHtml(message) + '</div>' +
            '<div class="modal-buttons">' +
            '<button class="modal-btn modal-btn-secondary" data-action="cancel">取消</button>' +
            '<button class="modal-btn modal-btn-primary" data-action="ok">确定</button>' +
            '</div>';
        overlay.appendChild(modal);
        document.body.appendChild(overlay);
        modal.querySelector('[data-action="cancel"]').addEventListener('click', () => overlay.remove());
        modal.querySelector('[data-action="ok"]').addEventListener('click', () => {
            overlay.remove();
            onConfirm();
        });
    }

    function api(spec) {
        if (!window.DuckCgi) {
            return Promise.reject(new Error('缺少通用接口模块 cgi-api.js'));
        }
        return window.DuckCgi.call(Object.assign({ path: '/api/calendar', script: 'calendar_api.py' }, spec));
    }

    function handleError(exc) {
        const message = exc && exc.message ? exc.message : String(exc);
        el('notice').textContent = '无法连接日程服务：' + message +
            '。请通过 HTTP 模式启动工具中心，或运行 duck-calendar web。';
        el('notice').classList.add('show');
        showToast(message);
    }

    function clearError() {
        el('notice').classList.remove('show');
    }

    function loadMonth() {
        return api({ method: 'GET', query: { year: state.year, month: state.month } })
            .then(data => {
                clearError();
                state.monthEvents = Array.isArray(data.items) ? data.items : [];
                if (data.today) {
                    state.today = data.today;
                }
                renderCalendar();
                renderDayChips();
                if (state.currentTab === 'month') {
                    renderMonthEvents();
                } else {
                    renderJsonContent();
                }
            })
            .catch(handleError);
    }

    function initSelects() {
        const yearSelect = el('year-select');
        const currentYear = new Date().getFullYear();
        for (let y = currentYear - 10; y <= currentYear + 10; y++) {
            const opt = document.createElement('option');
            opt.value = y;
            opt.textContent = y;
            yearSelect.appendChild(opt);
        }
        const monthSelect = el('month-select');
        for (let m = 1; m <= 12; m++) {
            const opt = document.createElement('option');
            opt.value = m;
            opt.textContent = m;
            monthSelect.appendChild(opt);
        }
    }

    function eventsByDate() {
        const map = {};
        state.monthEvents.forEach(ev => {
            if (!map[ev.date]) {
                map[ev.date] = [];
            }
            map[ev.date].push(ev);
        });
        return map;
    }

    function renderCalendar() {
        const year = state.year;
        const month = state.month;
        el('year-select').value = year;
        el('month-select').value = month;

        const firstWeekday = new Date(year, month - 1, 1).getDay();
        const totalDays = new Date(year, month, 0).getDate();
        const prevDays = new Date(year, month - 1, 0).getDate();
        const byDate = eventsByDate();
        const tbody = el('calendar-body');
        tbody.innerHTML = '';

        let day = 1;
        const totalRows = Math.ceil((firstWeekday + totalDays) / 7);
        for (let r = 0; r < totalRows; r++) {
            const row = document.createElement('tr');
            for (let c = 0; c < 7; c++) {
                const cell = document.createElement('td');
                const index = r * 7 + c;
                if (index < firstWeekday) {
                    cell.classList.add('other-month');
                    cell.textContent = prevDays - firstWeekday + index + 1;
                } else if (day > totalDays) {
                    cell.classList.add('other-month');
                    cell.textContent = day - totalDays;
                    day++;
                } else {
                    const dateKey = year + '-' + pad2(month) + '-' + pad2(day);
                    const dayEvents = byDate[dateKey] || [];
                    const shown = dayEvents.slice(0, 2);
                    cell.classList.add('day-cell');
                    if (dateKey === state.today) {
                        cell.classList.add('today');
                    }
                    if (dateKey === state.selectedDate) {
                        cell.classList.add('selected');
                    }
                    let html = '<div class="day-number">' + day + '</div>';
                    if (dayEvents.length) {
                        html += '<div class="day-events">';
                        shown.forEach(ev => {
                            html += '<div class="day-event" title="' + escapeHtml(ev.title) + '">' +
                                (ev.time ? '<span class="day-event-time">' + escapeHtml(ev.time) + '</span>' : '') +
                                escapeHtml(ev.title) + '</div>';
                        });
                        if (dayEvents.length > 2) {
                            html += '<div class="day-event-more">等 ' + dayEvents.length + ' 条</div>';
                        }
                        html += '</div>';
                    }
                    cell.innerHTML = html;
                    cell.addEventListener('click', () => selectDate(dateKey));
                    cell.querySelectorAll('.day-event').forEach((node, i) => {
                        node.addEventListener('click', event => {
                            event.stopPropagation();
                            openEditor(shown[i]);
                        });
                    });
                    day++;
                }
                row.appendChild(cell);
            }
            tbody.appendChild(row);
        }
    }

    function selectDate(dateKey) {
        state.selectedDate = dateKey;
        el('selected-date-label').textContent = dateKey;
        renderCalendar();
        renderDayChips();
    }

    function renderDayChips() {
        const container = el('day-chips');
        const dayEvents = state.monthEvents.filter(ev => ev.date === state.selectedDate);
        container.innerHTML = '';

        const addBtn = document.createElement('button');
        addBtn.type = 'button';
        addBtn.className = 'day-chip day-chip-add';
        addBtn.textContent = '＋ 在 ' + state.selectedDate + ' 新建';
        addBtn.addEventListener('click', () => openEditorForDate(state.selectedDate));
        container.appendChild(addBtn);

        dayEvents.forEach(ev => {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'day-chip' + (state.editingId === ev.id ? ' active' : '');
            btn.textContent = (ev.time ? ev.time + ' ' : '') + ev.title;
            btn.addEventListener('click', () => openEditor(ev));
            container.appendChild(btn);
        });
    }

    function showEditor() {
        el('editor-overlay').classList.add('show');
        el('event-title').focus();
    }

    function closeEditor() {
        el('editor-overlay').classList.remove('show');
        state.editingId = null;
        renderDayChips();
    }

    function openEditor(ev) {
        state.editingId = ev.id;
        state.selectedDate = ev.date;
        el('selected-date-label').textContent = ev.date;
        el('editor-title').textContent = '编辑日程 #' + ev.id;
        el('edit-hint').textContent = ev.date;
        el('event-date').value = ev.date;
        el('event-time').value = ev.time || '';
        el('event-title').value = ev.title || '';
        el('event-location').value = ev.location || '';
        el('event-description').value = ev.description || '';
        el('btn-save').textContent = '更新日程';
        renderCalendar();
        renderDayChips();
        showEditor();
    }

    function openEditorForDate(dateKey) {
        state.editingId = null;
        const date = dateKey || state.selectedDate;
        el('editor-title').textContent = '新增日程';
        el('edit-hint').textContent = date;
        el('event-date').value = date;
        el('event-time').value = '';
        el('event-title').value = '';
        el('event-location').value = '';
        el('event-description').value = '';
        el('btn-save').textContent = '添加日程';
        renderDayChips();
        showEditor();
    }

    function saveEvent(event) {
        if (event) {
            event.preventDefault();
        }
        const date = el('event-date').value.trim();
        const time = el('event-time').value.trim();
        const title = el('event-title').value.trim();
        const location = el('event-location').value.trim();
        const description = el('event-description').value;

        if (!date) {
            showModal('提示', '请选择日期');
            return;
        }
        if (!title) {
            showModal('提示', '请输入日程标题');
            return;
        }
        const payload = {
            date: date, time: time, title: title,
            location: location, description: description
        };
        const isUpdate = state.editingId !== null;
        const request = isUpdate
            ? api({ method: 'PATCH', body: Object.assign({ id: state.editingId }, payload) })
            : api({ method: 'POST', body: payload });

        request.then(() => {
            const d = new Date(date + 'T00:00:00');
            if (!isNaN(d.getTime())) {
                state.year = d.getFullYear();
                state.month = d.getMonth() + 1;
            }
            state.selectedDate = date;
            el('selected-date-label').textContent = date;
            closeEditor();
            return loadMonth();
        }).then(() => {
            showToast(isUpdate ? '日程已更新' : '日程已添加');
        }).catch(handleError);
    }

    function deleteEvent(ev) {
        showConfirm('确定要删除「' + ev.title + '」吗？', () => {
            api({ method: 'DELETE', query: { id: ev.id } })
                .then(() => {
                    if (state.editingId === ev.id) {
                        closeEditor();
                    }
                    return loadMonth();
                })
                .then(() => showToast('日程已删除'))
                .catch(handleError);
        });
    }

    function renderMonthEvents() {
        const list = el('month-event-list');
        list.innerHTML = '';
        if (!state.monthEvents.length) {
            list.innerHTML = '<li class="no-events">本月暂无日程</li>';
            return;
        }
        state.monthEvents.forEach(ev => {
            const li = document.createElement('li');
            li.className = 'event-item';
            const meta = [ev.date, ev.time].filter(Boolean).join(' ');
            let html = '<div class="event-header">' +
                '<span class="event-date">#' + ev.id + ' ' + escapeHtml(meta) + '</span>' +
                '<div class="item-actions">' +
                '<button class="small-btn edit-btn" type="button">编辑</button>' +
                '<button class="small-btn delete-btn" type="button">删除</button>' +
                '</div></div>' +
                '<div class="event-title">' + escapeHtml(ev.title) + '</div>';
            if (ev.location) {
                html += '<div class="event-meta">📍 ' + escapeHtml(ev.location) + '</div>';
            }
            if (ev.description) {
                html += '<div class="event-description">' + escapeHtml(ev.description) + '</div>';
            }
            li.innerHTML = html;
            li.querySelector('.edit-btn').addEventListener('click', () => openEditor(ev));
            li.querySelector('.delete-btn').addEventListener('click', () => deleteEvent(ev));
            list.appendChild(li);
        });
    }

    function renderJsonContent() {
        el('json-content').textContent = JSON.stringify(state.monthEvents, null, 2);
    }

    function switchTab(tab) {
        state.currentTab = tab;
        ['month', 'json'].forEach(name => {
            el('tab-' + name).classList.toggle('active', name === tab);
            el('tab-content-' + name).classList.toggle('active', name === tab);
        });
        if (tab === 'month') {
            renderMonthEvents();
        } else {
            renderJsonContent();
        }
    }

    function setMonth(year, month) {
        const d = new Date(year, month - 1, 1);
        state.year = d.getFullYear();
        state.month = d.getMonth() + 1;
        state.selectedDate = state.year + '-' + pad2(state.month) + '-01';
        el('selected-date-label').textContent = state.selectedDate;
        closeEditor();
        renderCalendar();
        loadMonth();
    }

    function previousMonth() {
        setMonth(state.year, state.month - 1);
    }

    function nextMonth() {
        setMonth(state.year, state.month + 1);
    }

    function goToToday() {
        const now = new Date();
        state.today = formatDate(now);
        state.selectedDate = formatDate(now);
        setMonth(now.getFullYear(), now.getMonth() + 1);
    }

    function onYearChange() {
        setMonth(parseInt(el('year-select').value, 10), state.month);
    }

    function onMonthChange() {
        setMonth(state.year, parseInt(el('month-select').value, 10));
    }

    function applyTheme(theme) {
        document.documentElement.setAttribute('data-theme', theme);
        el('btn-theme').textContent = theme === 'dark' ? '☀️ 浅色' : '🌙 深色';
    }

    function initTheme() {
        let theme = 'light';
        try {
            theme = localStorage.getItem('shell_theme') || 'light';
        } catch (e) {}
        applyTheme(theme);
        el('btn-theme').addEventListener('click', () => {
            const next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
            try {
                localStorage.setItem('shell_theme', next);
            } catch (e) {}
            applyTheme(next);
            if (window.parent && window.parent !== window) {
                window.parent.postMessage({ source: 'module', type: 'theme', theme: next }, '*');
            }
        });
        window.addEventListener('message', event => {
            const data = event.data;
            if (data && data.source === 'workbench' && data.type === 'theme' && data.theme) {
                applyTheme(data.theme);
            }
        });
    }

    function init() {
        initTheme();
        initSelects();
        el('btn-new').addEventListener('click', () => openEditorForDate(state.selectedDate));
        el('event-form').addEventListener('submit', saveEvent);
        el('btn-editor-close').addEventListener('click', closeEditor);
        el('btn-editor-cancel').addEventListener('click', closeEditor);
        el('editor-overlay').addEventListener('click', e => {
            if (e.target === el('editor-overlay')) {
                closeEditor();
            }
        });
        el('btn-refresh').addEventListener('click', loadMonth);
        el('btn-prev').addEventListener('click', previousMonth);
        el('btn-today').addEventListener('click', goToToday);
        el('btn-next').addEventListener('click', nextMonth);
        el('year-select').addEventListener('change', onYearChange);
        el('month-select').addEventListener('change', onMonthChange);
        el('modal-close').addEventListener('click', closeModal);
        el('modal-overlay').addEventListener('click', e => {
            if (e.target === el('modal-overlay')) {
                closeModal();
            }
        });
        document.addEventListener('keydown', e => {
            if (e.key !== 'Escape') {
                return;
            }
            if (el('modal-overlay').classList.contains('show')) {
                closeModal();
            } else if (el('editor-overlay').classList.contains('show')) {
                closeEditor();
            }
        });
        document.querySelectorAll('.tab-btn').forEach(btn => {
            btn.addEventListener('click', () => switchTab(btn.dataset.tab));
        });
        el('selected-date-label').textContent = state.selectedDate;
        renderCalendar();
        renderDayChips();
        loadMonth();
    }

    window.addEventListener('load', init);
})();
