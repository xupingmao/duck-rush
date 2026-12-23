/**
 * cron.js — duck-cron Web 交互页面（定时任务管理）
 *
 * 纯函数挂在 DuckCronCore（支持 Node 单测），UI 仅在浏览器环境初始化。
 * 数据通过 DuckCgi.call 访问 /api/cron（WSGI 脚本 wsgi/cron.py）。
 */
(function (global) {
    'use strict';

    var API_PATH = '/api/cron';
    var POLL_MS = 2000;
    var RUN_LIMIT = 20;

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

    /** 相对时间：刚刚 / N 秒前 / N 分钟后 / N 小时前 等。 */
    function formatRelative(ts, nowSec) {
        var value = Number(ts || 0);
        if (!value) { return '-'; }
        var now = nowSec === undefined || nowSec === null ? Date.now() / 1000 : Number(nowSec);
        var diff = value - now;
        var future = diff > 0;
        var abs = Math.abs(diff);
        if (abs < 5) { return '刚刚'; }
        var text;
        if (abs < 60) { text = Math.floor(abs) + ' 秒'; }
        else if (abs < 3600) { text = Math.floor(abs / 60) + ' 分钟'; }
        else if (abs < 86400) { text = Math.floor(abs / 3600) + ' 小时'; }
        else if (abs < 86400 * 30) { text = Math.floor(abs / 86400) + ' 天'; }
        else { return formatDateTime(value).slice(0, 10); }
        return future ? (text + '后') : (text + '前');
    }

    /** 耗时秒数 -> "0.12s" / "1.5s" / "2m3.4s" / "1h2m"。 */
    function formatDuration(seconds) {
        var value = Number(seconds || 0);
        if (isNaN(value) || value < 0) { value = 0; }
        if (value < 60) { return (value < 10 ? value.toFixed(2) : value.toFixed(1)) + 's'; }
        var minutes = Math.floor(value / 60);
        if (minutes < 60) { return minutes + 'm' + (value - minutes * 60).toFixed(1) + 's'; }
        return Math.floor(minutes / 60) + 'h' + (minutes % 60) + 'm';
    }

    /** 执行状态 -> 展示文案与样式类。 */
    function statusInfo(status) {
        var map = {
            never: { label: '未运行', cls: 'never' },
            success: { label: '成功', cls: 'success' },
            failed: { label: '失败', cls: 'failed' },
            timeout: { label: '超时', cls: 'timeout' },
            error: { label: '错误', cls: 'error' }
        };
        return map[status] || { label: String(status || '-'), cls: 'never' };
    }

    /** 截断文本并折叠空白。 */
    function truncate(text, limit) {
        var single = String(text === undefined || text === null ? '' : text).replace(/\s+/g, ' ').trim();
        if (single.length <= limit) { return single; }
        return single.slice(0, Math.max(0, limit - 1)) + '…';
    }

    /** 折叠调度表达式的多余空白。 */
    function normalizeSchedule(text) {
        return String(text || '').trim().split(/\s+/).filter(Boolean).join(' ');
    }

    /** 把表单原始值整理为 API 提交负载。 */
    function buildJobPayload(form) {
        var raw = form || {};
        var timeoutRaw = String(raw.timeout === undefined || raw.timeout === null ? '' : raw.timeout).trim();
        var timeout = timeoutRaw === '' ? null : Number(timeoutRaw);
        if (timeout !== null && (isNaN(timeout) || timeout <= 0)) { timeout = null; }
        return {
            name: String(raw.name || '').trim(),
            schedule: normalizeSchedule(raw.schedule),
            command: String(raw.command || '').trim(),
            cwd: String(raw.cwd || '').trim(),
            timeout: timeout,
            enabled: raw.enabled === undefined ? true : !!raw.enabled
        };
    }

    function escapeHtml(value) {
        return String(value === undefined || value === null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    var core = {
        formatDateTime: formatDateTime,
        formatRelative: formatRelative,
        formatDuration: formatDuration,
        statusInfo: statusInfo,
        truncate: truncate,
        normalizeSchedule: normalizeSchedule,
        buildJobPayload: buildJobPayload,
        escapeHtml: escapeHtml
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = core;
    }
    global.DuckCronCore = core;

    if (typeof document === 'undefined' || !global.DuckCgi) { return; }

    // ==================== 浏览器 UI ====================
    var state = {
        jobs: [],
        stats: { total: 0, enabled: 0, disabled: 0, running: 0, failed: 0 },
        daemonRunning: false,
        daemonPid: null,
        now: 0,
        runs: [],
        runJobFilter: '',
        editingId: null,
        auto: true,
        busy: false,
        jobsSignature: ''
    };
    var els = {};
    var toastTimer = null;
    var validateTimer = null;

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

    function scheduleDialog() {
        return apiPost({ action: 'validate', schedule: els.inputSchedule.value });
    }

    function updateScheduleHint(data) {
        var hint = els.scheduleHint;
        if (!data) {
            hint.textContent = '支持 5 段 cron（分 时 日 月 周）或 @every 30s / 5m / 2h';
            hint.className = 'cron-hint';
            return;
        }
        if (data.valid) {
            hint.textContent = '✓ ' + (data.text || '') + ' · 下次执行 ' + (data.next_run_text || '-');
            hint.className = 'cron-hint valid';
        } else {
            hint.textContent = '✖ ' + (data.message || '调度表达式无效');
            hint.className = 'cron-hint invalid';
        }
    }

    function validateSchedule() {
        var schedule = normalizeSchedule(els.inputSchedule.value);
        if (!schedule) {
            updateScheduleHint(null);
            return Promise.resolve(null);
        }
        return scheduleDialog().then(function (data) {
            updateScheduleHint(data);
            return data;
        }).catch(function () {
            updateScheduleHint({ valid: false, message: '校验请求失败' });
            return null;
        });
    }

    function load(silent) {
        if (state.busy) { return Promise.resolve(); }
        state.busy = true;
        var query = { view: 'runs', limit: RUN_LIMIT };
        if (state.runJobFilter) { query.job_id = state.runJobFilter; }
        return Promise.all([apiGet({}), apiGet(query)]).then(function (results) {
            var data = results[0] || {};
            var runData = results[1] || {};
            state.jobs = data.jobs || [];
            state.stats = data.stats || state.stats;
            state.daemonRunning = !!data.daemon_running;
            state.daemonPid = data.daemon_pid || null;
            state.now = Number(data.now || (Date.now() / 1000));
            state.runs = runData.runs || [];
            render();
        }).catch(function (err) {
            if (!silent) { toast((err && err.message) || '加载失败', true); }
        }).then(function () {
            state.busy = false;
        });
    }

    function renderHeader() {
        var stats = state.stats || {};
        els.cronStats.textContent =
            '共 ' + stats.total + ' 个任务 · 启用 ' + stats.enabled + ' · 停用 ' + stats.disabled +
            ' · 运行中 ' + stats.running + ' · 调度器' + (state.daemonRunning ? '运行中' : '未运行');
        els.daemonBanner.hidden = state.daemonRunning;
    }

    function renderJobs() {
        var jobs = state.jobs || [];
        els.jobMeta.textContent = '共 ' + jobs.length + ' 个任务';
        if (!jobs.length) {
            els.jobList.innerHTML = '<div class="cron-empty">还没有定时任务。点击右上角「新建任务」创建，或执行 <code>duck-cron import-crontab</code> 导入现有 crontab。</div>';
            return;
        }
        var now = state.now || Date.now() / 1000;
        els.jobList.innerHTML = jobs.map(function (job) {
            var info = statusInfo(job.last_status);
            var cls = 'cron-job' + (job.enabled ? '' : ' disabled') + (job.running ? ' running' : '');
            var nextText = job.enabled
                ? ('<span title="' + escapeHtml(job.next_run_text || '') + '">' + escapeHtml(formatRelative(job.next_run_at, now)) + ' · ' + escapeHtml(formatDateTime(job.next_run_at)) + '</span>')
                : '<span class="cron-dim">已停用</span>';
            var lastText = job.last_run_at
                ? ('<span class="cron-badge ' + info.cls + '">' + escapeHtml(info.label) + '</span>' +
                   '<span>' + escapeHtml(formatRelative(job.last_run_at, now)) + ' · ' + escapeHtml(formatDuration(job.last_duration)) + '</span>')
                : '<span class="cron-dim">尚未运行</span>';
            var toggleLabel = job.enabled ? '⏸ 停用' : '▶ 启用';
            var runLabel = job.running ? '⏳ 运行中' : '▶ 运行';
            return '<div class="' + cls + '" data-id="' + job.id + '">' +
                '<div class="cron-job-top">' +
                    '<div class="cron-job-name">' +
                        '<span class="cron-dot ' + (job.running ? 'running' : (job.enabled ? 'on' : 'off')) + '"></span>' +
                        '<strong>' + escapeHtml(job.name) + '</strong>' +
                        '<span class="cron-id">#' + job.id + '</span>' +
                        (job.running ? '<span class="cron-badge running">运行中</span>' : '') +
                    '</div>' +
                    '<div class="cron-job-actions">' +
                        '<button class="cron-btn small primary" data-act="run" type="button"' + (job.running ? ' disabled' : '') + '>' + runLabel + '</button>' +
                        '<button class="cron-btn small" data-act="toggle" type="button">' + toggleLabel + '</button>' +
                        '<button class="cron-btn small" data-act="edit" type="button">✎ 编辑</button>' +
                        '<button class="cron-btn small" data-act="runs" type="button">记录</button>' +
                        '<button class="cron-btn small danger" data-act="delete" type="button">删除</button>' +
                    '</div>' +
                '</div>' +
                '<div class="cron-job-sched">' +
                    '<code>' + escapeHtml(job.schedule) + '</code>' +
                    '<span class="cron-dim">' + escapeHtml(job.schedule_text || '') + '</span>' +
                '</div>' +
                '<div class="cron-job-cmd" title="' + escapeHtml(job.command) + '">' + escapeHtml(truncate(job.command, 120)) + '</div>' +
                '<div class="cron-job-meta">' +
                    '<span class="cron-meta-item"><em>下次</em>' + nextText + '</span>' +
                    '<span class="cron-meta-item"><em>上次</em>' + lastText + '</span>' +
                    '<span class="cron-meta-item"><em>累计</em>' + Number(job.run_count || 0) + ' 次 / 失败 ' + Number(job.fail_count || 0) + '</span>' +
                '</div>' +
            '</div>';
        }).join('');
    }

    function renderRunFilter() {
        var select = els.selRunJob;
        var current = state.runJobFilter;
        var html = '<option value="">全部任务</option>';
        state.jobs.forEach(function (job) {
            html += '<option value="' + job.id + '"' + (String(job.id) === String(current) ? ' selected' : '') + '>' +
                escapeHtml('#' + job.id + ' ' + job.name) + '</option>';
        });
        select.innerHTML = html;
        if (current && !state.jobs.some(function (job) { return String(job.id) === String(current); })) {
            state.runJobFilter = '';
            select.value = '';
        }
    }

    function renderRuns() {
        var runs = state.runs || [];
        els.runMeta.textContent = '最近 ' + runs.length + ' 条';
        if (!runs.length) {
            els.runList.innerHTML = '<div class="cron-empty">暂无执行记录</div>';
            return;
        }
        var now = state.now || Date.now() / 1000;
        els.runList.innerHTML = runs.map(function (run) {
            var info = statusInfo(run.status);
            var triggerLabel = run.trigger === 'manual' ? '手动' : '定时';
            var exitText = run.exit_code === null || run.exit_code === undefined ? '' : ' · 退出码 ' + run.exit_code;
            return '<div class="cron-run" data-run-id="' + run.id + '" tabindex="0" title="点击查看完整输出">' +
                '<div class="cron-run-top">' +
                    '<span class="cron-badge ' + info.cls + '">' + escapeHtml(info.label) + '</span>' +
                    '<span class="cron-run-job">#' + run.job_id + ' ' + escapeHtml(run.job_name || '') + '</span>' +
                    '<span class="cron-run-trigger">' + triggerLabel + '</span>' +
                    '<span class="cron-run-time" title="' + escapeHtml(formatDateTime(run.started_at)) + '">' +
                        escapeHtml(formatRelative(run.started_at, now)) + '</span>' +
                '</div>' +
                '<div class="cron-run-meta">耗时 ' + escapeHtml(formatDuration(run.duration)) + exitText + '</div>' +
            '</div>';
        }).join('');
    }

    function render() {
        renderHeader();
        renderJobs();
        renderRunFilter();
        renderRuns();
    }

    function resetForm() {
        state.editingId = null;
        els.inputName.value = '';
        els.inputSchedule.value = '';
        els.inputCommand.value = '';
        els.inputCwd.value = '';
        els.inputTimeout.value = '';
        els.inputEnabled.checked = true;
        els.formTitle.textContent = '➕ 新建任务';
        els.btnCancelEdit.hidden = true;
        updateScheduleHint(null);
        els.jobModal.hidden = true;
    }

    function openJobModal() {
        resetForm();
        els.jobModal.hidden = false;
        els.inputSchedule.focus();
    }

    function startEdit(jobId) {
        var job = state.jobs.find(function (item) { return item.id === jobId; });
        if (!job) { return; }
        resetForm();
        state.editingId = jobId;
        els.inputName.value = job.name || '';
        els.inputSchedule.value = job.schedule || '';
        els.inputCommand.value = job.command || '';
        els.inputCwd.value = job.cwd || '';
        els.inputTimeout.value = job.timeout ? String(job.timeout) : '';
        els.inputEnabled.checked = !!job.enabled;
        els.formTitle.textContent = '✎ 编辑任务 #' + job.id;
        els.btnCancelEdit.hidden = false;
        els.jobModal.hidden = false;
        validateSchedule();
        els.inputCommand.focus();
    }

    function submitForm(event) {
        if (event) { event.preventDefault(); }
        var payload = buildJobPayload({
            name: els.inputName.value,
            schedule: els.inputSchedule.value,
            command: els.inputCommand.value,
            cwd: els.inputCwd.value,
            timeout: els.inputTimeout.value,
            enabled: els.inputEnabled.checked
        });
        if (!payload.schedule) { toast('请填写调度表达式', true); return; }
        if (!payload.command) { toast('请填写执行命令', true); return; }
        var request = state.editingId
            ? Object.assign({ action: 'update', id: state.editingId }, payload)
            : Object.assign({ action: 'add' }, payload);
        els.btnSubmit.disabled = true;
        apiPost(request).then(function (data) {
            var job = data.job || {};
            toast(state.editingId ? ('已更新任务 #' + job.id) : ('已创建任务 #' + job.id));
            resetForm();
            return load(true);
        }).catch(function (err) {
            toast((err && err.message) || '保存失败', true);
        }).then(function () {
            els.btnSubmit.disabled = false;
        });
    }

    function jobAction(jobId, act) {
        var job = state.jobs.find(function (item) { return item.id === jobId; });
        if (!job) { return Promise.resolve(); }
        if (act === 'run') {
            return apiPost({ action: 'run', id: jobId }).then(function () {
                toast('已触发执行：' + job.name);
                setTimeout(function () { load(true); }, 350);
                setTimeout(function () { load(true); }, 1300);
            }).catch(function (err) {
                toast((err && err.message) || '触发失败', true);
            });
        }
        if (act === 'toggle') {
            var body = { action: job.enabled ? 'disable' : 'enable', id: jobId };
            return apiPost(body).then(function () {
                toast((job.enabled ? '已停用：' : '已启用：') + job.name);
                return load(true);
            }).catch(function (err) {
                toast((err && err.message) || '操作失败', true);
            });
        }
        if (act === 'delete') {
            if (!global.confirm('确定删除任务 #' + job.id + '「' + job.name + '」吗？')) { return Promise.resolve(); }
            return apiPost({ action: 'delete', id: jobId }).then(function () {
                toast('已删除任务 #' + job.id);
                if (state.editingId === jobId) { resetForm(); }
                if (String(state.runJobFilter) === String(jobId)) { state.runJobFilter = ''; }
                return load(true);
            }).catch(function (err) {
                toast((err && err.message) || '删除失败', true);
            });
        }
        if (act === 'edit') {
            startEdit(jobId);
            return Promise.resolve();
        }
        if (act === 'runs') {
            state.runJobFilter = String(jobId);
            els.selRunJob.value = String(jobId);
            return load(true).then(function () {
                if (els.runList && els.runList.scrollIntoView) {
                    els.runList.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
                }
            });
        }
        return Promise.resolve();
    }

    function openRunModal(runId) {
        apiGet({ view: 'run', run_id: runId }).then(function (data) {
            var run = data.run || {};
            var info = statusInfo(run.status);
            els.runModalTitle.textContent = '执行 #' + run.id + ' · #' + run.job_id + ' ' + (run.job_name || '');
            els.runModalMeta.innerHTML =
                '<span class="cron-badge ' + info.cls + '">' + escapeHtml(info.label) + '</span>' +
                '<span>触发：' + (run.trigger === 'manual' ? '手动' : '定时') + '</span>' +
                '<span>耗时：' + escapeHtml(formatDuration(run.duration)) + '</span>' +
                '<span>退出码：' + (run.exit_code === null || run.exit_code === undefined ? '-' : run.exit_code) + '</span>' +
                '<span>开始：' + escapeHtml(formatDateTime(run.started_at)) + '</span>' +
                '<span>结束：' + escapeHtml(formatDateTime(run.finished_at)) + '</span>' +
                '<span class="cron-modal-cmd">命令：<code>' + escapeHtml(run.command || '') + '</code></span>';
            els.runModalStdout.textContent = run.stdout || '（无输出）';
            els.runModalStderr.textContent = run.stderr || '（无输出）';
            els.runModal.hidden = false;
        }).catch(function (err) {
            toast((err && err.message) || '加载执行详情失败', true);
        });
    }

    function closeRunModal() {
        els.runModal.hidden = true;
    }

    function toggleDaemon() {
        var body = { action: state.daemonRunning ? 'stop_daemon' : 'start_daemon' };
        apiPost(body).then(function (data) {
            state.daemonRunning = !!data.daemon_running;
            renderHeader();
            toast(state.daemonRunning ? '调度守护进程已启动' : '调度守护进程已停止');
            return load(true);
        }).catch(function (err) {
            toast((err && err.message) || '操作失败', true);
        });
    }

    function bindEvents() {
        els.btnRefresh.addEventListener('click', function () { load(false); });

        els.btnNewJob.addEventListener('click', openJobModal);
        els.jobForm.addEventListener('submit', submitForm);
        els.btnCancelEdit.addEventListener('click', resetForm);
        els.btnCloseJobModal.addEventListener('click', resetForm);
        els.jobModal.addEventListener('click', function (event) {
            if (event.target === els.jobModal) { resetForm(); }
        });

        els.inputSchedule.addEventListener('input', function () {
            if (validateTimer) { clearTimeout(validateTimer); }
            validateTimer = setTimeout(function () { validateSchedule(); }, 350);
        });
        els.inputSchedule.addEventListener('blur', function () {
            if (validateTimer) { clearTimeout(validateTimer); }
            validateSchedule();
        });

        Array.prototype.forEach.call(document.querySelectorAll('.cron-preset'), function (btn) {
            btn.addEventListener('click', function () {
                els.inputSchedule.value = btn.getAttribute('data-schedule') || '';
                validateSchedule();
                els.inputSchedule.focus();
            });
        });

        els.jobList.addEventListener('click', function (event) {
            var btn = event.target.closest('[data-act]');
            if (!btn) { return; }
            var card = event.target.closest('.cron-job');
            if (!card) { return; }
            jobAction(Number(card.getAttribute('data-id')), btn.getAttribute('data-act'));
        });

        els.selRunJob.addEventListener('change', function () {
            state.runJobFilter = els.selRunJob.value;
            load(true);
        });
        els.btnClearRuns.addEventListener('click', function () {
            if (!global.confirm('确定清空执行记录吗？')) { return; }
            var body = { action: 'clear_runs' };
            if (state.runJobFilter) { body.job_id = Number(state.runJobFilter); }
            apiPost(body).then(function (data) {
                toast('已清空 ' + (data.removed || 0) + ' 条执行记录');
                return load(true);
            }).catch(function (err) {
                toast((err && err.message) || '清空失败', true);
            });
        });

        els.runList.addEventListener('click', function (event) {
            var node = event.target.closest('[data-run-id]');
            if (node) { openRunModal(Number(node.getAttribute('data-run-id'))); }
        });
        els.runList.addEventListener('keydown', function (event) {
            if (event.key !== 'Enter' && event.key !== ' ') { return; }
            var node = event.target.closest('[data-run-id]');
            if (node) {
                event.preventDefault();
                openRunModal(Number(node.getAttribute('data-run-id')));
            }
        });

        els.btnCloseModal.addEventListener('click', closeRunModal);
        els.runModal.addEventListener('click', function (event) {
            if (event.target === els.runModal) { closeRunModal(); }
        });
        document.addEventListener('keydown', function (event) {
            if (event.key !== 'Escape') { return; }
            if (!els.jobModal.hidden) { resetForm(); }
            else if (!els.runModal.hidden) { closeRunModal(); }
        });

        els.btnBannerStart.addEventListener('click', toggleDaemon);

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
            cronStats: byId('cronStats'),
            daemonBanner: byId('daemonBanner'),
            btnBannerStart: byId('btnBannerStart'),
            btnRefresh: byId('btnRefresh'),
            btnTheme: byId('btnTheme'),
            btnNewJob: byId('btnNewJob'),
            jobModal: byId('jobModal'),
            btnCloseJobModal: byId('btnCloseJobModal'),
            formTitle: byId('formTitle'),
            btnCancelEdit: byId('btnCancelEdit'),
            jobForm: byId('jobForm'),
            inputName: byId('inputName'),
            inputSchedule: byId('inputSchedule'),
            scheduleHint: byId('scheduleHint'),
            inputCommand: byId('inputCommand'),
            inputCwd: byId('inputCwd'),
            inputTimeout: byId('inputTimeout'),
            inputEnabled: byId('inputEnabled'),
            btnSubmit: byId('btnSubmit'),
            jobMeta: byId('jobMeta'),
            jobList: byId('jobList'),
            runMeta: byId('runMeta'),
            selRunJob: byId('selRunJob'),
            btnClearRuns: byId('btnClearRuns'),
            runList: byId('runList'),
            runModal: byId('runModal'),
            runModalTitle: byId('runModalTitle'),
            runModalMeta: byId('runModalMeta'),
            runModalStdout: byId('runModalStdout'),
            runModalStderr: byId('runModalStderr'),
            btnCloseModal: byId('btnCloseModal'),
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
