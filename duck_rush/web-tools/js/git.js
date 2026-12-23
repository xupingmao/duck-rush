/**
 * git.js — duck-git Web 工作台
 *
 * 纯函数部分挂到 DuckGitCore（同时支持 Node 单测），UI 初始化仅在浏览器执行。
 * 所有数据来自 /api/git（DuckCgi.call 统一封装）。
 */
(function (global) {
    'use strict';

    var REPO_KEY = 'duck_git_repo';

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    /** 解析 porcelain v1 的两位状态码。 */
    function classifyStatus(code) {
        var c = String(code || '??');
        var x = c.charAt(0);
        var y = c.charAt(1);
        if (c.indexOf('U') >= 0 || c === 'AA' || c === 'DD') {
            return { state: 'conflicted', label: '冲突', badgeClass: 'conflicted' };
        }
        if (c === '??') {
            return { state: 'untracked', label: '未跟踪', badgeClass: 'untracked' };
        }
        if (x === 'R' || y === 'R') {
            return { state: 'staged', label: '重命名', badgeClass: 'staged' };
        }
        if (x !== ' ' && y !== ' ') {
            return { state: 'both', label: '暂存+修改', badgeClass: 'staged' };
        }
        if (x !== ' ') {
            return { state: 'staged', label: '已暂存', badgeClass: 'staged' };
        }
        if (y !== ' ') {
            return { state: 'unstaged', label: '未暂存', badgeClass: 'unstaged' };
        }
        return { state: 'clean', label: '干净', badgeClass: '' };
    }

    /** 解析 diff-tree --name-status 的单字符状态（A/M/D/R/C/T）。 */
    function commitFileBadge(kind) {
        var k = String(kind || 'M').charAt(0);
        if (k === 'A') { return { label: '新增', badgeClass: 'added' }; }
        if (k === 'D') { return { label: '删除', badgeClass: 'deleted' }; }
        if (k === 'R') { return { label: '重命名', badgeClass: 'modified' }; }
        if (k === 'C') { return { label: '复制', badgeClass: 'added' }; }
        return { label: '修改', badgeClass: 'modified' };
    }

    function summarizeStatus(entries) {
        var list = entries || [];
        return {
            total: list.length,
            staged: list.filter(function (e) { return e.staged; }).length,
            unstaged: list.filter(function (e) { return e.unstaged; }).length,
            untracked: list.filter(function (e) { return e.untracked; }).length,
            conflicted: list.filter(function (e) { return e.conflicted; }).length
        };
    }

    function filterStatus(entries, filter) {
        var f = filter || 'all';
        if (f === 'all') { return (entries || []).slice(); }
        return (entries || []).filter(function (e) {
            if (f === 'staged') { return e.staged; }
            if (f === 'unstaged') { return e.unstaged; }
            if (f === 'untracked') { return e.untracked; }
            if (f === 'conflicted') { return e.conflicted; }
            return true;
        });
    }

    function shortSha(sha) {
        return String(sha || '').slice(0, 8);
    }

    function formatDate(iso) {
        var s = String(iso || '');
        if (s.length >= 16) { return s.slice(0, 10) + ' ' + s.slice(11, 16); }
        return s;
    }

    /** 把 unified diff 渲染为带增删高亮的 HTML（先转义再分类，防 XSS）。 */
    function formatDiffHtml(diffText) {
        var lines = String(diffText || '').split('\n');
        return lines.map(function (line) {
            var cls = 'diff-line';
            if (line.indexOf('+++') === 0 || line.indexOf('---') === 0 ||
                line.indexOf('diff ') === 0 || line.indexOf('index ') === 0) {
                cls = 'diff-meta';
            } else if (line.indexOf('@@') === 0) {
                cls = 'diff-hunk';
            } else if (line.charAt(0) === '+') {
                cls = 'diff-add';
            } else if (line.charAt(0) === '-') {
                cls = 'diff-del';
            }
            return '<span class="' + cls + '">' + escapeHtml(line) + '</span>';
        }).join('');
    }

    /** 组装写操作请求体。 */
    function buildActionPayload(action, data) {
        var payload = { endpoint: 'action', action: String(action || '') };
        var extra = data || {};
        Object.keys(extra).forEach(function (key) {
            if (extra[key] !== undefined && extra[key] !== null) {
                payload[key] = extra[key];
            }
        });
        return payload;
    }

    /** 组装只读查询的 query 参数。 */
    function buildQuery(endpoint, repo, extra) {
        var query = Object.assign({ endpoint: endpoint }, extra || {});
        if (repo) { query.repo = repo; }
        Object.keys(query).forEach(function (key) {
            if (query[key] === undefined || query[key] === null || query[key] === '') {
                delete query[key];
            }
        });
        return query;
    }

    function buildCommitLabel(commit) {
        return shortSha(commit.sha) + ' · ' + (commit.author || '') + ' · ' + formatDate(commit.date);
    }

    var core = {
        escapeHtml: escapeHtml,
        classifyStatus: classifyStatus,
        commitFileBadge: commitFileBadge,
        summarizeStatus: summarizeStatus,
        filterStatus: filterStatus,
        shortSha: shortSha,
        formatDate: formatDate,
        formatDiffHtml: formatDiffHtml,
        buildActionPayload: buildActionPayload,
        buildQuery: buildQuery,
        buildCommitLabel: buildCommitLabel
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = core;
    }
    global.DuckGitCore = core;

    if (typeof document === 'undefined' || !global.DuckCgi) { return; }

    // ==================== 浏览器 UI ====================

    var state = {
        repo: '',
        tab: 'workspace',
        overview: null,
        status: { entries: [], summary: {} },
        log: [],
        branches: { local: [], remote: [], current: '' },
        remotes: [],
        tags: [],
        stashes: [],
        tools: [],
        selectedPaths: {},
        wsDiff: null,
        historyCommit: null,
        historyFiles: [],
        historyFile: null,
        histDiff: null,
        history: []
    };
    var els = {};
    var busy = false;

    function byId(id) { return document.getElementById(id); }

    function setText(id, text) {
        if (els[id]) { els[id].textContent = text; }
    }

    function setHtml(id, html) {
        if (els[id]) { els[id].innerHTML = html; }
    }

    function get(endpoint, extra) {
        return global.DuckCgi.call({
            path: '/api/git',
            method: 'GET',
            query: buildQuery(endpoint, state.repo, extra)
        });
    }

    function post(payload) {
        return global.DuckCgi.call({
            path: '/api/git',
            method: 'POST',
            body: Object.assign({ repo: state.repo }, payload)
        });
    }

    function showError(err) {
        var msg = (err && err.message) ? err.message : String(err);
        setText('wsDiffMeta', '加载失败');
        setText('wsDiffContent', msg);
        showResult('错误', { success: false, stderr: msg, command: '' });
    }

    function setBusy(flag) {
        busy = flag;
        document.querySelectorAll('.git-btn').forEach(function (btn) {
            if (btn.id !== 'btnTheme' && btn.id !== 'btnCloseResult') {
                btn.disabled = flag;
            }
        });
        if (els.selBranch) { els.selBranch.disabled = flag; }
    }

    function renderOverview() {
        var o = state.overview;
        if (!o) { return; }
        setText('statBranch', o.branch || '-');
        setText('statHead', o.short_head + ' · ' + (o.detached ? 'detached HEAD' : (o.subject || '')));
        setText('statDirty', o.dirty ? (o.summary.total + ' 项改动') : '工作区干净');
        setText('statBreakdown',
            '暂存 ' + o.summary.staged + ' · 未暂存 ' + o.summary.unstaged +
            ' · 未跟踪 ' + o.summary.untracked + (o.summary.conflicted ? ' · 冲突 ' + o.summary.conflicted : ''));
        setText('statSync',
            o.ahead || o.behind ? ('↑' + o.ahead + ' / ↓' + o.behind) : '已同步');
        setText('statSyncSub', o.remotes.length ? ('远端: ' + o.remotes.join(', ')) : '未配置远端');
        setText('statRepoInfo', o.remotes.length + ' / ' + o.tag_count + ' / ' + o.stash_count);
        setText('statLastCommit', o.author ? (o.author + ' · ' + core.formatDate(o.date)) : '无提交');
        setText('cntStatus', String(o.summary.total));
        if (els.inputRepo && els.inputRepo.value !== o.repo) {
            els.inputRepo.value = o.repo;
        }
        renderRecent(o.recent_repos || []);
        renderBranchSelect();
    }

    function renderRecent(repos) {
        if (!els.recentRepos) { return; }
        var html = '<span class="git-recent-label">最近仓库:</span>';
        repos.forEach(function (path) {
            var active = path === state.repo ? ' active' : '';
            html += '<button type="button" class="git-recent-chip' + active +
                '" data-repo="' + core.escapeHtml(path) + '" title="' + core.escapeHtml(path) + '">' +
                core.escapeHtml(path) + '</button>';
        });
        setHtml('recentRepos', html);
    }

    function renderBranchSelect() {
        if (!els.selBranch) { return; }
        var b = state.branches || {};
        var local = b.local || [];
        var current = b.current || '';
        var html = '<option value="">选择分支…</option>';
        local.forEach(function (item) {
            var sel = item.name === current ? ' selected' : '';
            html += '<option value="' + core.escapeHtml(item.name) + '"' + sel + '>' +
                core.escapeHtml(item.name) + (item.is_current ? ' (当前)' : '') + '</option>';
        });
        els.selBranch.innerHTML = html;
        setText('branchMeta',
            '本地 ' + local.length + ' · 远端 ' + (b.remote || []).length +
            (b.detached ? ' · detached HEAD' : ''));
    }

    function renderStatus() {
        var entries = core.filterStatus(state.status.entries, els.selStatusFilter.value);
        setText('cntStatus', String(state.status.summary.total || 0));
        if (!entries.length) {
            setHtml('statusList', '<div class="git-empty">工作区没有匹配的改动</div>');
            return;
        }
        var html = entries.map(function (e) {
            var info = core.classifyStatus(e.status);
            var checked = state.selectedPaths[e.path] ? ' checked' : '';
            var selected = state.wsDiff && state.wsDiff.path === e.path ? ' selected' : '';
            var oldLine = e.old_path ? ('<span class="git-item-sub">原路径: ' + core.escapeHtml(e.old_path) + '</span>') : '';
            return '<div class="git-item clickable' + selected + '" data-path="' + core.escapeHtml(e.path) + '">' +
                '<input type="checkbox" class="git-check" data-check-path="' + core.escapeHtml(e.path) + '"' + checked + '>' +
                '<span class="git-badge ' + info.badgeClass + '">' + core.escapeHtml(e.status) + '</span>' +
                '<div class="git-item-main">' +
                '<span class="git-item-title">' + core.escapeHtml(e.path) + '</span>' +
                '<span class="git-item-sub">' + info.label + (e.staged ? ' · 已暂存' : '') + '</span>' +
                oldLine + '</div></div>';
        }).join('');
        setHtml('statusList', html);
    }

    function renderDiff(prefix, d, emptyMeta) {
        if (!d) {
            setText(prefix + 'DiffTitle', '文件差异');
            setText(prefix + 'DiffMeta', emptyMeta);
            els[prefix + 'DiffStat'].hidden = true;
            setText(prefix + 'DiffContent', emptyMeta);
            return;
        }
        setText(prefix + 'DiffTitle', d.title || '差异');
        setText(prefix + 'DiffMeta', d.meta || '');
        if (d.stat) {
            els[prefix + 'DiffStat'].textContent = d.stat;
            els[prefix + 'DiffStat'].hidden = false;
        } else {
            els[prefix + 'DiffStat'].hidden = true;
        }
        var text = d.diff || d.untracked_content || '(无改动)';
        if (d.untracked_content && !d.diff) {
            text = '(未跟踪文件内容)\n' + text;
        }
        setHtml(prefix + 'DiffContent', core.formatDiffHtml(text));
    }

    function renderWsDiff() {
        renderDiff('ws', state.wsDiff, '点击左侧「文件列表」中的文件，查看详细改动。');
    }

    function renderHistDiff() {
        renderDiff('hist', state.histDiff, '点击中间「文件列表」中的文件，查看该提交中的改动。');
    }

    function renderLog() {
        setText('cntCommits', String(state.log.length));
        if (!state.log.length) {
            setHtml('logList', '<div class="git-empty">暂无提交记录</div>');
            return;
        }
        var html = state.log.map(function (c) {
            var pushedBadge = c.pushed === true ? '<span class="git-badge synced">已推送</span>' :
                (c.pushed === false ? '<span class="git-badge unstaged">未推送</span>' : '');
            var refs = (c.refs || []).map(function (r) {
                return '<span class="git-badge current">' + core.escapeHtml(r) + '</span>';
            }).join(' ');
            var selected = state.historyCommit === c.sha ? ' selected' : '';
            return '<div class="git-item clickable' + selected + '" data-commit="' + core.escapeHtml(c.sha) + '">' +
                '<span class="git-badge current">' + core.escapeHtml(c.short) + '</span>' +
                '<div class="git-item-main">' +
                '<span class="git-item-title">' + core.escapeHtml(c.subject) + '</span>' +
                '<span class="git-item-sub">' + core.escapeHtml(core.buildCommitLabel(c)) + '</span>' +
                '</div>' + pushedBadge + refs + '</div>';
        }).join('');
        setHtml('logList', html);
    }

    function renderCommitFiles() {
        var files = state.historyFiles || [];
        if (!files.length) {
            setHtml('commitFilesList', '<div class="git-empty">该提交无文件改动</div>');
            return;
        }
        setHtml('commitFilesList', files.map(function (f) {
            var info = core.commitFileBadge(f.kind);
            var selected = state.historyFile === f.path ? ' selected' : '';
            return '<div class="git-item clickable' + selected + '" data-commit-path="' +
                core.escapeHtml(f.path) + '" title="' + core.escapeHtml(f.path) + '">' +
                '<span class="git-badge ' + info.badgeClass + '">' + core.escapeHtml(f.status) + '</span>' +
                '<div class="git-item-main"><span class="git-item-title">' + core.escapeHtml(f.path) + '</span>' +
                '<span class="git-item-sub">' + info.label +
                (f.old_path ? ' · 原路径: ' + core.escapeHtml(f.old_path) : '') + '</span></div></div>';
        }).join(''));
    }

    function renderExtras() {
        var remotes = (state.remotes || []).map(function (r) {
            return '<div class="git-item"><div class="git-item-main">' +
                '<span class="git-item-title">' + core.escapeHtml(r.name) + '</span>' +
                '<span class="git-item-sub">fetch: ' + core.escapeHtml(r.fetch || '-') + '</span>' +
                '<span class="git-item-sub">push: ' + core.escapeHtml(r.push || '-') + '</span>' +
                '</div></div>';
        }).join('');
        var tags = (state.tags || []).map(function (t) {
            return '<div class="git-item"><span class="git-badge current">tag</span>' +
                '<span class="git-item-title">' + core.escapeHtml(t) + '</span></div>';
        }).join('');
        var stashes = (state.stashes || []).map(function (s) {
            return '<div class="git-item"><span class="git-badge unstaged">' + core.escapeHtml(s.ref) + '</span>' +
                '<span class="git-item-title">' + core.escapeHtml(s.subject) + '</span></div>';
        }).join('');
        setHtml('remoteList', remotes || '<div class="git-empty">未配置远端</div>');
        setHtml('tagList', tags || '<div class="git-empty">暂无标签</div>');
        setHtml('stashList', stashes || '<div class="git-empty">暂存栈为空</div>');
    }

    function renderTools() {
        var html = (state.tools || []).map(function (t) {
            var action = t.web
                ? '<button type="button" class="git-btn small primary" data-run-tool="' + core.escapeHtml(t.name) + '">▶ 运行</button>'
                : '<button type="button" class="git-btn small" data-copy-cmd="' + core.escapeHtml(t.name) + '">📋 复制命令</button>';
            return '<div class="git-item"><span class="git-badge ' + (t.web ? 'staged' : '') + '">' +
                (t.web ? 'Web 可运行' : core.escapeHtml(t.kind)) + '</span>' +
                '<div class="git-item-main"><span class="git-item-title">' + core.escapeHtml(t.name) + '</span>' +
                '<span class="git-item-sub">' + core.escapeHtml(t.desc) + '</span></div>' +
                '<div class="git-item-actions">' + action + '</div></div>';
        }).join('');
        setHtml('toolsList', html);
    }

    function renderHistory() {
        if (!state.history.length) {
            setHtml('actionHistory', '<div class="git-empty">暂无操作记录</div>');
            return;
        }
        setHtml('actionHistory', state.history.map(function (h) {
            return '<div class="git-history-item"><span class="git-history-action">' +
                core.escapeHtml(h.action) + '</span><span class="' +
                (h.ok ? 'git-history-ok' : 'git-history-err') + '">' +
                (h.ok ? '✓ 成功' : '✕ 失败') + '</span></div>';
        }).join(''));
    }

    function recordHistory(action, result) {
        var payload = {
            action: action,
            ok: !!(result && result.success),
            command: (result && result.command) || ''
        };
        state.history.unshift(payload);
        state.history = state.history.slice(0, 20);
        renderHistory();
    }

    function showResult(title, result) {
        recordHistory(title, result);
        setText('resultTitle', title);
        setText('resultCommand', (result && result.command) || '');
        var out = [];
        if (result && result.stdout) { out.push(result.stdout); }
        if (result && result.stderr) { out.push('[stderr]\n' + result.stderr); }
        if (result && result.truncated) { out.push('[输出已截断]'); }
        if (!out.length) {
            out.push(result && result.success ? '✓ 执行成功（无输出）' : '✕ 执行失败');
        }
        setText('resultOutput', out.join('\n\n'));
        els.resultOverlay.hidden = false;
    }

    function selectWorkspaceFile(path, staged) {
        return get('diff', { path: path, staged: staged ? '1' : undefined }).then(function (d) {
            d.title = path;
            d.meta = (staged ? '[已暂存] ' : '[工作区] ') + (d.truncated ? ' · 输出已截断' : '');
            state.wsDiff = d;
            renderStatus();
            renderWsDiff();
        }).catch(showError);
    }

    function selectHistoryFile(path) {
        state.historyFile = path;
        return get('diff', { ref: state.historyCommit, path: path }).then(function (d) {
            d.title = path;
            d.meta = '[' + core.shortSha(state.historyCommit) + '] ' + (d.truncated ? ' · 输出已截断' : '');
            state.histDiff = d;
            renderCommitFiles();
            renderHistDiff();
        }).catch(showError);
    }

    function selectHistoryCommit(sha) {
        state.historyCommit = sha;
        state.historyFiles = [];
        state.historyFile = null;
        state.histDiff = null;
        renderLog();
        renderHistDiff();
        setText('commitFilesTitle', '加载中…');
        setHtml('commitFilesList', '<div class="git-empty">加载中…</div>');
        return get('commit_files', { ref: sha }).then(function (d) {
            state.historyFiles = d.files || [];
            var commit = (state.log || []).filter(function (c) { return c.sha === sha; })[0];
            setText('commitFilesTitle', (commit ? commit.short : core.shortSha(sha)) +
                ' · ' + state.historyFiles.length + ' 个文件');
            renderCommitFiles();
            if (state.historyFiles.length) {
                return selectHistoryFile(state.historyFiles[0].path);
            }
            setText('histDiffTitle', '文件差异');
            setText('histDiffMeta', '该提交没有文件改动');
            setHtml('histDiffContent', '(无文件改动)');
            els.histDiffStat.hidden = true;
            return undefined;
        }).catch(showError);
    }

    function syncSelection() {
        if (state.tab === 'workspace') {
            var entries = state.status.entries || [];
            if (entries.length && !state.wsDiff) {
                var e = entries[0];
                return selectWorkspaceFile(e.path, !!(e.staged && !e.unstaged));
            }
            renderWsDiff();
        } else if (state.tab === 'history') {
            if (state.log.length && !state.historyCommit) {
                return selectHistoryCommit(state.log[0].sha);
            }
            renderCommitFiles();
            renderHistDiff();
        }
        return undefined;
    }

    function refreshAll() {
        return Promise.all([
            get('overview'),
            get('status'),
            get('log', { limit: els.selLogLimit ? els.selLogLimit.value : 30 }),
            get('branches'),
            get('remotes'),
            get('tags'),
            get('stashes'),
            get('tools')
        ]).then(function (values) {
            state.overview = values[0];
            state.status = values[1];
            state.log = values[2].commits || [];
            state.branches = values[3];
            state.remotes = values[4].remotes || [];
            state.tags = values[5].tags || [];
            state.stashes = values[6].stashes || [];
            state.tools = values[7].tools || [];
            state.selectedPaths = {};
            state.wsDiff = null;
            state.historyCommit = null;
            state.historyFiles = [];
            state.historyFile = null;
            state.histDiff = null;
            renderOverview();
            renderStatus();
            renderLog();
            renderExtras();
            renderTools();
            return syncSelection();
        });
    }

    function selectedPaths() {
        return Object.keys(state.selectedPaths).filter(function (p) { return state.selectedPaths[p]; });
    }

    function runAction(action, data, confirmMsg) {
        if (busy) { return undefined; }
        if (confirmMsg && !global.confirm(confirmMsg)) { return undefined; }
        setBusy(true);
        return post(buildActionPayload(action, data)).then(function (result) {
            showResult(action, result);
            if (result.success) { return refreshAll(); }
            return undefined;
        }).catch(showError).finally(function () { setBusy(false); });
    }

    function switchTab(tab) {
        state.tab = tab;
        document.querySelectorAll('#mainTabs .git-tab').forEach(function (btn) {
            btn.classList.toggle('active', btn.getAttribute('data-tab') === tab);
        });
        document.querySelectorAll('.git-pane').forEach(function (pane) {
            pane.classList.toggle('active', pane.getAttribute('data-pane') === tab);
        });
        syncSelection();
    }

    function switchRepo(path) {
        state.repo = String(path || '').trim();
        if (state.repo) {
            try { localStorage.setItem(REPO_KEY, state.repo); } catch (e) {}
        }
        refreshAll().catch(showError);
    }

    function copyText(text) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).catch(function () {});
        }
    }

    function init() {
        var ids = [
            'inputRepo', 'repoForm', 'btnRefresh', 'btnTheme', 'btnSwitchRepo', 'recentRepos',
            'statBranch', 'statHead', 'statDirty', 'statBreakdown', 'statSync', 'statSyncSub',
            'statRepoInfo', 'statLastCommit', 'cntStatus', 'cntCommits', 'mainTabs',
            'selBranch', 'branchMeta', 'inputNewBranch', 'btnNewBranch',
            'selStatusFilter', 'statusList', 'btnSelectAll', 'btnSelectNone',
            'wsDiffTitle', 'wsDiffMeta', 'wsDiffStat', 'wsDiffContent',
            'btnCopyWsDiff', 'btnCloseWsDiff',
            'btnQuickFetch', 'btnQuickPull', 'btnQuickPush', 'btnQuickStatus',
            'btnStage', 'btnUnstage', 'btnDiscard', 'inputCommitMsg', 'btnCommit',
            'inputStashMsg', 'btnStash', 'btnStashPop', 'actionHistory',
            'selLogLimit', 'logList', 'commitFilesTitle', 'commitFilesList',
            'histDiffTitle', 'histDiffMeta', 'histDiffStat', 'histDiffContent', 'btnCopyHistDiff',
            'remoteList', 'tagList', 'stashList', 'toolsList',
            'selContribLimit', 'btnContrib', 'contribList',
            'resultOverlay', 'resultTitle', 'resultCommand', 'resultOutput', 'btnCloseResult'
        ];
        ids.forEach(function (id) { els[id] = byId(id); });

        if (global.self === global.top) {
            document.body.classList.add('standalone');
            var syncThemeLabel = function () {
                var theme = document.documentElement.getAttribute('data-theme') || 'light';
                els.btnTheme.textContent = theme === 'light' ? '🌙 深色' : '☀️ 浅色';
            };
            syncThemeLabel();
            els.btnTheme.addEventListener('click', function () {
                var theme = document.documentElement.getAttribute('data-theme') || 'light';
                var next = theme === 'light' ? 'dark' : 'light';
                document.documentElement.setAttribute('data-theme', next);
                try { localStorage.setItem('shell_theme', next); } catch (e) {}
                syncThemeLabel();
            });
        }

        // Tab 切换
        els.mainTabs.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-tab]');
            if (btn) { switchTab(btn.getAttribute('data-tab')); }
        });

        // 仓库切换
        els.repoForm.addEventListener('submit', function (e) {
            e.preventDefault();
            switchRepo(els.inputRepo.value);
        });
        els.recentRepos.addEventListener('click', function (e) {
            var chip = e.target.closest('[data-repo]');
            if (chip) { switchRepo(chip.getAttribute('data-repo')); }
        });
        els.btnRefresh.addEventListener('click', function () { refreshAll().catch(showError); });

        // 分支切换与新建
        els.selBranch.addEventListener('change', function () {
            var name = els.selBranch.value;
            if (!name || name === state.branches.current) { return; }
            runAction('checkout', { branch: name });
        });
        els.btnNewBranch.addEventListener('click', function () {
            var name = els.inputNewBranch.value.trim();
            if (!name) { return global.alert('请输入新分支名称'); }
            runAction('branch', { name: name }).then(function () { els.inputNewBranch.value = ''; });
        });

        // 工作区：文件列表与勾选
        els.selStatusFilter.addEventListener('change', renderStatus);
        els.statusList.addEventListener('change', function (e) {
            var box = e.target.closest('[data-check-path]');
            if (!box) { return; }
            var path = box.getAttribute('data-check-path');
            if (box.checked) { state.selectedPaths[path] = true; }
            else { delete state.selectedPaths[path]; }
        });
        els.statusList.addEventListener('click', function (e) {
            var item = e.target.closest('[data-path]');
            if (!item || e.target.closest('[data-check-path]')) { return; }
            var path = item.getAttribute('data-path');
            var entry = (state.status.entries || []).filter(function (x) { return x.path === path; })[0];
            selectWorkspaceFile(path, !!(entry && entry.staged && !entry.unstaged));
        });
        els.btnSelectAll.addEventListener('click', function () {
            core.filterStatus(state.status.entries, els.selStatusFilter.value).forEach(function (e) {
                state.selectedPaths[e.path] = true;
            });
            renderStatus();
        });
        els.btnSelectNone.addEventListener('click', function () {
            state.selectedPaths = {};
            renderStatus();
        });
        els.btnCopyWsDiff.addEventListener('click', function () {
            if (state.wsDiff) { copyText(state.wsDiff.diff || state.wsDiff.untracked_content || ''); }
        });
        els.btnCloseWsDiff.addEventListener('click', function () {
            state.wsDiff = null;
            renderStatus();
            renderWsDiff();
        });

        // 工作区右侧快捷操作
        els.btnStage.addEventListener('click', function () {
            var paths = selectedPaths();
            if (!paths.length) { return global.alert('请先勾选要暂存的文件'); }
            runAction('stage', { paths: paths });
        });
        els.btnUnstage.addEventListener('click', function () {
            var paths = selectedPaths();
            if (!paths.length) { return global.alert('请先勾选要取消暂存的文件'); }
            runAction('unstage', { paths: paths });
        });
        els.btnDiscard.addEventListener('click', function () {
            var paths = selectedPaths();
            if (!paths.length) { return global.alert('请先勾选要放弃改动的文件'); }
            runAction('discard', { paths: paths },
                '确定放弃所选 ' + paths.length + ' 个文件的本地改动吗？此操作不可撤销。');
        });
        els.btnCommit.addEventListener('click', function () {
            var msg = els.inputCommitMsg.value.trim();
            if (!msg) { return global.alert('请填写提交说明'); }
            runAction('commit', { message: msg }).then(function () {
                els.inputCommitMsg.value = '';
            });
        });
        els.btnQuickFetch.addEventListener('click', function () { runAction('fetch'); });
        els.btnQuickPull.addEventListener('click', function () { runAction('pull'); });
        els.btnQuickPush.addEventListener('click', function () {
            runAction('push', {}, '确定推送当前分支到远端吗？');
        });
        els.btnQuickStatus.addEventListener('click', function () {
            get('status').then(function (d) {
                var lines = (d.entries || []).map(function (x) { return x.status + ' ' + x.path; });
                showResult('git status', {
                    success: true,
                    command: 'git status --porcelain=v1 -uall',
                    stdout: lines.length ? lines.join('\n') : '(工作区干净)'
                });
            }).catch(showError);
        });
        els.btnStash.addEventListener('click', function () {
            var msg = els.inputStashMsg.value.trim();
            runAction('stash', msg ? { message: msg } : {}).then(function () { els.inputStashMsg.value = ''; });
        });
        els.btnStashPop.addEventListener('click', function () {
            runAction('stash_pop', {}, '确定弹出最近一次 stash 并合并到工作区吗？');
        });

        // 历史：commit 列表 -> 文件列表 -> 文件 diff
        els.logList.addEventListener('click', function (e) {
            var item = e.target.closest('[data-commit]');
            if (item) { selectHistoryCommit(item.getAttribute('data-commit')); }
        });
        els.commitFilesList.addEventListener('click', function (e) {
            var item = e.target.closest('[data-commit-path]');
            if (item && state.historyCommit) { selectHistoryFile(item.getAttribute('data-commit-path')); }
        });
        els.selLogLimit.addEventListener('change', function () {
            get('log', { limit: els.selLogLimit.value }).then(function (d) {
                state.log = d.commits || [];
                renderLog();
                if (state.tab === 'history' && state.log.length) {
                    return selectHistoryCommit(state.log[0].sha);
                }
                return undefined;
            }).catch(showError);
        });
        els.btnCopyHistDiff.addEventListener('click', function () {
            if (state.histDiff) { copyText(state.histDiff.diff || ''); }
        });

        // 仓库信息
        els.toolsList.addEventListener('click', function (e) {
            var run = e.target.closest('[data-run-tool]');
            if (run) {
                runAction('tool', { tool: run.getAttribute('data-run-tool') });
                return;
            }
            var copy = e.target.closest('[data-copy-cmd]');
            if (copy) { copyText(copy.getAttribute('data-copy-cmd')); }
        });
        els.btnContrib.addEventListener('click', function () {
            get('contributors', { limit: els.selContribLimit.value }).then(function (d) {
                var items = d.contributors || [];
                setHtml('contribList', items.length
                    ? items.map(function (c) {
                        return '<div class="git-item"><div class="git-item-main">' +
                            '<span class="git-item-title">' + core.escapeHtml(c.author || '(未知)') + '</span>' +
                            '<span class="git-item-sub">' + c.commits + ' 次提交 · +' + c.added + ' / -' + c.deleted +
                            '</span></div></div>';
                    }).join('')
                    : '<div class="git-empty">暂无提交数据</div>');
            }).catch(showError);
        });

        els.btnCloseResult.addEventListener('click', function () { els.resultOverlay.hidden = true; });
        els.resultOverlay.addEventListener('click', function (e) {
            if (e.target === els.resultOverlay) { els.resultOverlay.hidden = true; }
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && !els.resultOverlay.hidden) { els.resultOverlay.hidden = true; }
        });

        // 初始仓库：URL 参数 > localStorage > 服务端默认
        var urlRepo = new URLSearchParams(global.location.search).get('repo');
        var savedRepo = null;
        try { savedRepo = localStorage.getItem(REPO_KEY); } catch (e) {}
        var start = urlRepo || savedRepo;
        if (start) {
            state.repo = start;
            refreshAll().catch(function (err) {
                showError(err);
                return get('repos').then(function (d) {
                    if (d.default) { switchRepo(d.default); }
                });
            });
        } else {
            get('repos').then(function (d) {
                state.repo = d.default || '';
                return refreshAll();
            }).catch(showError);
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
