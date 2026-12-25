/* userdata.js — duck-rush 用户数据管理页面（CLI 与 Web 共用后端）
 *
 * URL 唯一标识：
 *   ?tab=overview                  概览
 *   ?path=<命令目录/子目录>         目录浏览
 *   ?path=<目录>&file=<文件相对路径> 目录浏览并预览指定文件
 *   ?tab=search&q=<关键字>&content=1 搜索
 *   ?tab=backup                    备份 / 恢复
 * 所有导航通过 URLSearchParams 读取并 history.replaceState 同步。
 */
(function (global, factory) {
    var api = factory(global);
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        global.UserdataPage = api;
    }
    if (typeof document !== 'undefined' && document.getElementById('udApp')) {
        api.init();
    }
})(typeof window !== 'undefined' ? window : globalThis, function (global) {
    'use strict';

    var TABS = ['overview', 'browse', 'search', 'backup'];

    function escapeHtml(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function formatSize(num) {
        var v = Math.max(0, Number(num) || 0);
        var units = ['B', 'KB', 'MB', 'GB', 'TB'];
        var i = 0;
        while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
        return i === 0 ? Math.floor(v) + ' B' : v.toFixed(1) + ' ' + units[i];
    }

    function formatTime(ts) {
        if (!ts) return '-';
        var d = new Date(Number(ts) * 1000);
        if (isNaN(d.getTime())) return '-';
        return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' +
            String(d.getDate()).padStart(2, '0') + ' ' + String(d.getHours()).padStart(2, '0') + ':' +
            String(d.getMinutes()).padStart(2, '0');
    }

    function parentDir(relPath) {
        var parts = String(relPath || '').replace(/\\/g, '/').split('/').filter(Boolean);
        parts.pop();
        return parts.join('/');
    }

    /** 从 location.search 还原页面状态（含旧参数兼容）。 */
    function stateFromSearch(search) {
        var qs = new URLSearchParams(String(search || '').replace(/^\?/, ''));
        var path = qs.get('path') || '';
        var tab = qs.get('tab') || '';
        if (TABS.indexOf(tab) < 0) tab = path ? 'browse' : 'overview';
        var q = qs.get('q') || qs.get('keyword') || '';
        var content = ['1', 'true', 'yes', 'on'].indexOf((qs.get('content') || '').toLowerCase()) >= 0;
        return {
            tab: tab,
            path: path,
            file: qs.get('file') || '',
            q: q,
            content: content
        };
    }

    /** 把页面状态序列化为唯一 URL 查询串（不含前导 ?）。 */
    function buildSearch(state) {
        var params = new URLSearchParams();
        var tab = TABS.indexOf(state.tab) >= 0 ? state.tab : 'overview';
        if (tab === 'overview') {
            return '';
        }
        params.append('tab', tab);
        if (tab === 'browse') {
            if (state.path) params.append('path', state.path);
            if (state.file) params.append('file', state.file);
        } else if (tab === 'search') {
            if (state.q) params.append('q', state.q);
            if (state.content) params.append('content', '1');
        }
        return params.toString();
    }

    function breadcrumbHtml(items) {
        var html = '';
        (items || []).forEach(function (item, idx) {
            if (idx) html += '<span class="sep">/</span>';
            html += '<button type="button" data-crumb="' + escapeHtml(item.path) + '">' +
                escapeHtml(item.name) + '</button>';
        });
        return html;
    }

    function overviewRowsHtml(info) {
        var commands = (info && info.commands) || [];
        var max = commands.reduce(function (m, c) { return Math.max(m, c.size || 0); }, 1);
        if (!commands.length) {
            return '<tr><td colspan="6" class="ud-empty">暂无命令数据目录</td></tr>';
        }
        return commands.map(function (item) {
            var pct = Math.max(2, Math.round((item.size / max) * 100));
            return '<tr data-open-dir="' + escapeHtml(item.path) + '">' +
                '<td><a href="javascript:void(0)" class="ud-btn link" data-open-dir="' + escapeHtml(item.path) + '">' +
                escapeHtml(item.name) + '</a></td>' +
                '<td class="col-num">' + escapeHtml(formatSize(item.size)) +
                ' <span class="ud-bar"><i style="width:' + pct + '%"></i></span></td>' +
                '<td class="col-num">' + item.file_count + '</td>' +
                '<td class="col-num">' + item.dir_count + '</td>' +
                '<td>' + escapeHtml(formatTime(item.mtime)) + '</td>' +
                '<td class="col-actions"><button type="button" class="ud-btn link danger" data-del-path="' +
                escapeHtml(item.path) + '">删除</button></td></tr>';
        }).join('');
    }

    function fileRowsHtml(entries) {
        if (!entries || !entries.length) {
            return '<tr><td colspan="5" class="ud-empty">空目录</td></tr>';
        }
        return entries.map(function (item) {
            var badge = item.is_dir ? '<span class="ud-badge dir">DIR</span>' :
                '<span class="ud-badge">' + escapeHtml(String(item.kind || 'file').toUpperCase()) + '</span>';
            var size = item.is_dir ? (item.dir_size ? formatSize(item.dir_size) + ' (目录)' : '-') : formatSize(item.size);
            var actions = item.is_dir
                ? '<button type="button" class="ud-btn link" data-open-dir="' + escapeHtml(item.path) + '">打开</button>' +
                  '<button type="button" class="ud-btn link danger" data-del-path="' + escapeHtml(item.path) + '">删除</button>'
                : '<button type="button" class="ud-btn link" data-open-file="' + escapeHtml(item.path) + '">预览</button>' +
                  '<button type="button" class="ud-btn link danger" data-del-path="' + escapeHtml(item.path) + '">删除</button>';
            return '<tr data-row="' + escapeHtml(item.path) + '" data-is-dir="' + (item.is_dir ? '1' : '0') + '">' +
                '<td>' + badge + '</td>' +
                '<td class="cell-path" title="' + escapeHtml(item.name) + '">' + escapeHtml(item.name) + '</td>' +
                '<td class="col-num">' + escapeHtml(size) + '</td>' +
                '<td>' + escapeHtml(formatTime(item.mtime)) + '</td>' +
                '<td class="col-actions">' + actions + '</td></tr>';
        }).join('');
    }

    function searchRowsHtml(matches) {
        if (!matches || !matches.length) {
            return '<tr><td colspan="5" class="ud-empty">无匹配结果</td></tr>';
        }
        return matches.map(function (item) {
            var detail = item.match_type === 'content'
                ? 'L' + item.line + ': ' + String(item.snippet || '')
                : '文件名匹配';
            return '<tr data-open-file="' + escapeHtml(item.path) + '">' +
                '<td class="cell-path" title="' + escapeHtml(item.path) + '">' + escapeHtml(item.path) + '</td>' +
                '<td>' + escapeHtml(item.kind) + '</td>' +
                '<td class="col-num">' + escapeHtml(formatSize(item.size)) + '</td>' +
                '<td class="cell-snippet" title="' + escapeHtml(detail) + '">' + escapeHtml(detail) + '</td>' +
                '<td class="col-actions"><button type="button" class="ud-btn link" data-open-file="' +
                escapeHtml(item.path) + '">预览</button></td></tr>';
        }).join('');
    }

    /** 渲染只读预览区域（全部文本转义）。 */
    function previewHtml(result) {
        if (!result) return '<div class="ud-empty">选择文件查看内容</div>';
        var fmt = result.format;
        if (fmt === 'too_large' || fmt === 'binary') {
            return '<div class="ud-empty">' + escapeHtml(result.message || '无法预览') + '</div>';
        }
        if (fmt === 'sqlite') {
            var tables = result.tables || [];
            if (!tables.length) return '<div class="ud-empty">（空数据库）</div>';
            return '<div class="ud-sqlite">' + tables.map(function (t) {
                var head = '<h4>' + escapeHtml(t.name) + ' <span class="ud-meta">(' +
                    escapeHtml(t.type || '') + ' · ' + (t.row_count || 0) + ' 行)</span></h4>';
                if (t.error) return head + '<div class="ud-empty">' + escapeHtml(t.error) + '</div>';
                var thead = '<thead><tr>' + (t.columns || []).map(function (c) {
                    return '<th>' + escapeHtml(c) + '</th>';
                }).join('') + '</tr></thead>';
                var rows = (t.rows || []).map(function (row) {
                    return '<tr>' + row.map(function (cell) {
                        return '<td class="cell-path">' + escapeHtml(cell === null ? 'NULL' : cell) + '</td>';
                    }).join('') + '</tr>';
                }).join('');
                return head + '<div class="ud-table-wrap"><table class="ud-table">' +
                    thead + '<tbody>' + rows + '</tbody></table></div>';
            }).join('') + '</div>';
        }
        var text = result.content || (result.lines || []).join('\n');
        var note = result.truncated ? '\n\n... 内容已截断（仅显示前 ' + (result.lines || []).length + ' 行）' : '';
        return '<pre class="ud-code">' + escapeHtml(text + note) + '</pre>';
    }

    // ---------- 浏览器端状态与交互 ----------
    var els = {};
    var state = { tab: 'overview', path: '', file: '', q: '', content: false };
    var overviewData = null;
    var previewData = null;
    var editMode = false;
    var confirmCallback = null;
    var toastTimer = null;

    function byId(id) { return document.getElementById(id); }

    function api(method, query, body) {
        var spec = { script: 'userdata_api.py', method: method, query: query || {} };
        if (body !== undefined) spec.body = body;
        return global.DuckCgi.call(spec);
    }

    function toast(message) {
        if (!els.toast) return;
        els.toast.textContent = message;
        els.toast.hidden = false;
        if (toastTimer) clearTimeout(toastTimer);
        toastTimer = setTimeout(function () { els.toast.hidden = true; }, 3200);
    }

    function showError(message) {
        els.bannerText.textContent = message || '请求失败';
        els.banner.hidden = false;
        toast(message || '请求失败');
    }

    function hideError() { els.banner.hidden = true; }

    function status(text) { els.statusLeft.textContent = text; }

    function syncUrl() {
        var qs = buildSearch(state);
        var url = location.pathname + (qs ? '?' + qs : '');
        if (location.search.replace(/^\?/, '') !== qs) {
            history.replaceState(null, '', url);
        }
    }

    function renderTabs() {
        ['overview', 'browse', 'search', 'backup'].forEach(function (tab) {
            var btn = byId('tab' + tab.charAt(0).toUpperCase() + tab.slice(1));
            if (btn) btn.classList.toggle('active', state.tab === tab);
            var view = byId('view' + tab.charAt(0).toUpperCase() + tab.slice(1));
            if (view) view.hidden = state.tab !== tab;
        });
        var cmd = state.path.split('/')[0];
        Array.prototype.forEach.call(els.cmdList.querySelectorAll('.ud-side-item'), function (btn) {
            btn.classList.toggle('active', state.tab === 'browse' && btn.getAttribute('data-dir') === cmd);
        });
    }

    function renderOverview(info) {
        overviewData = info;
        els.root.textContent = info.root || '~/.duck-rush/data';
        els.root.title = info.root || '';
        els.dirCount.textContent = info.command_count + ' 个';
        els.summary.textContent = '共 ' + info.total_files + ' 个文件 · ' +
            info.total_dirs + ' 个子目录 · ' + formatSize(info.total_bytes) +
            (info.env_overridden ? '（环境变量覆盖）' : '');
        els.cmdList.innerHTML = (info.commands || []).map(function (item) {
            return '<button type="button" class="ud-side-item" data-dir="' + escapeHtml(item.name) + '">' +
                '<span class="ud-side-name">' + escapeHtml(item.name) + '</span>' +
                '<span class="ud-side-size">' + escapeHtml(formatSize(item.size)) + '</span></button>';
        }).join('') || '<div class="ud-empty">暂无数据目录</div>';

        var stats = [
            { label: '数据总量', value: formatSize(info.total_bytes) },
            { label: '命令目录', value: String(info.command_count) },
            { label: '文件总数', value: String(info.total_files) },
            { label: '已安装命令', value: String(info.bin_count || 0) }
        ];
        els.statGrid.innerHTML = stats.map(function (s) {
            return '<div class="ud-stat"><div class="label">' + s.label +
                '</div><div class="value">' + escapeHtml(s.value) + '</div></div>';
        }).join('');
        els.overviewTable.innerHTML = '<thead><tr><th>命令目录</th><th>占用</th><th>文件</th>' +
            '<th>子目录</th><th>最近修改</th><th class="col-actions">操作</th></tr></thead><tbody>' +
            overviewRowsHtml(info) + '</tbody>';

        var meta = info.meta;
        if (meta && meta.content) {
            els.metaCard.hidden = false;
            els.metaContent.textContent = JSON.stringify(meta.content, null, 2);
        } else {
            els.metaCard.hidden = true;
        }

        // 同步备份目标勾选框
        var names = (info.commands || []).map(function (c) { return c.name; });
        els.backupTargets.innerHTML = names.map(function (name) {
            return '<label><input type="checkbox" value="' + escapeHtml(name) + '" checked> ' +
                escapeHtml(name) + '</label>';
        }).join('') || '<span class="ud-meta">暂无命令目录</span>';
    }

    function loadOverview(silent) {
        return api('GET', { action: 'overview' }).then(function (info) {
            renderOverview(info);
            hideError();
            status('概览已更新 · ' + formatSize(info.total_bytes));
            return info;
        }).catch(function (err) {
            if (!silent) showError(err.message);
        });
    }

    function setPreview(data) {
        previewData = data;
        editMode = false;
        els.previewMeta.textContent = data ? (data.path + ' · ' + formatSize(data.size)) : '选择文件查看';
        els.previewBody.innerHTML = previewHtml(data);
        var editable = data && ['text', 'json', 'jsonl', 'csv'].indexOf(data.format) >= 0;
        els.btnEditFile.hidden = !editable;
        els.btnSaveFile.hidden = true;
        els.btnCancelEdit.hidden = true;
    }

    function loadPreview(relPath) {
        status('正在读取 ' + relPath + ' …');
        return api('GET', { action: 'preview', path: relPath, lines: 200 }).then(function (data) {
            setPreview(data);
            status('已加载 ' + relPath);
            hideError();
        }).catch(function (err) {
            setPreview(null);
            showError(err.message);
        });
    }

    /** 处理 ?path= 指向文件的情形：回退到所在目录并自动选中该文件。 */
    function resolveBrowsePath(path) {
        return api('GET', { action: 'browse', path: path, limit: 500 }).then(function (data) {
            return { browse: data, dir: path };
        }).catch(function (err) {
            if (path && /不是目录/.test(err.message || '')) {
                var dir = parentDir(path);
                return api('GET', { action: 'browse', path: dir, limit: 500 }).then(function (data) {
                    state.path = dir;
                    state.file = path;
                    syncUrl();
                    return { browse: data, dir: dir };
                });
            }
            throw err;
        });
    }

    function loadBrowse() {
        var path = state.path || '';
        return resolveBrowsePath(path).then(function (res) {
            state.path = res.dir;
            els.breadcrumb.innerHTML = breadcrumbHtml(res.browse.breadcrumb);
            els.listMeta.textContent = '(' + res.browse.total + ' 项' +
                (res.browse.truncated ? '，已截断' : '') + ')';
            els.fileTable.innerHTML = '<thead><tr><th>类型</th><th>名称</th>' +
                '<th class="col-num">大小</th><th>修改时间</th><th class="col-actions">操作</th></tr></thead><tbody>' +
                fileRowsHtml(res.browse.entries) + '</tbody>';
            els.btnDeleteDir.hidden = !state.path;
            hideError();
            syncUrl();
            status('目录 ' + (res.dir || '/') + ' · ' + res.browse.total + ' 项');
            if (state.file) {
                return loadPreview(state.file);
            }
            setPreview(null);
            return undefined;
        }).catch(function (err) {
            showError(err.message);
        });
    }

    function loadSearch() {
        if (!state.q) {
            els.searchMeta.textContent = '(请输入关键字)';
            els.searchTable.innerHTML = '<tbody><tr><td class="ud-empty">输入关键字开始搜索</td></tr></tbody>';
            return Promise.resolve();
        }
        status('正在搜索 ' + state.q + ' …');
        return api('GET', {
            action: 'search', keyword: state.q,
            content: state.content ? '1' : '0', limit: 200
        }).then(function (data) {
            els.searchMeta.textContent = '(' + data.matches.length + ' 条 · 扫描 ' + data.visited + ' 个文件' +
                (data.truncated ? ' · 已截断' : '') + ')';
            els.searchTable.innerHTML = '<thead><tr><th>路径</th><th>类型</th>' +
                '<th class="col-num">大小</th><th>匹配</th><th class="col-actions">操作</th></tr></thead><tbody>' +
                searchRowsHtml(data.matches) + '</tbody>';
            hideError();
            status('搜索完成 · ' + data.matches.length + ' 条匹配');
        }).catch(function (err) {
            showError(err.message);
        });
    }

    function loadView() {
        renderTabs();
        if (state.tab === 'overview') return loadOverview();
        if (state.tab === 'browse') return loadBrowse();
        if (state.tab === 'search') return loadSearch();
        return loadOverview(true);
    }

    function navigate(next) {
        state = Object.assign({ tab: 'overview', path: '', file: '', q: '', content: false }, next);
        syncUrl();
        return loadView();
    }

    function askConfirm(title, text, callback) {
        els.confirmTitle.textContent = title;
        els.confirmText.textContent = text;
        els.confirmModal.hidden = false;
        confirmCallback = callback;
    }

    function closeConfirm() {
        els.confirmModal.hidden = true;
        confirmCallback = null;
    }

    function doDelete(path) {
        askConfirm('确认删除', '将永久删除用户数据：' + path + '（不可撤销）。确定继续吗？', function () {
            api('POST', {}, { action: 'delete', path: path, confirm: true }).then(function (res) {
                toast('已删除 ' + res.path);
                if (state.file === path || state.file.indexOf(path + '/') === 0) state.file = '';
                if (state.path === path || state.path.indexOf(path + '/') === 0) state.path = parentDir(path);
                return Promise.all([loadOverview(true), loadView()]);
            }).catch(function (err) { showError(err.message); });
        });
    }

    function checkedValues(container) {
        return Array.prototype.map.call(container.querySelectorAll('input[type=checkbox]:checked'),
            function (box) { return box.value; });
    }

    function renderBackupCheckboxes(commands, container) {
        container.innerHTML = (commands || []).map(function (name) {
            return '<label><input type="checkbox" value="' + escapeHtml(name) + '" checked> ' +
                escapeHtml(name) + '</label>';
        }).join('') || '<span class="ud-meta">该备份包无命令目录</span>';
    }

    function toggleTheme() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        var next = current === 'dark' ? 'light' : 'dark';
        document.documentElement.setAttribute('data-theme', next);
        try { localStorage.setItem('shell_theme', next); } catch (e) {}
        updateThemeLabel();
        if (global.parent && global.parent !== global) {
            global.parent.postMessage({ source: 'module', type: 'theme', theme: next }, '*');
        }
    }

    function updateThemeLabel() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        els.btnTheme.textContent = current === 'dark' ? '☀️ 浅色' : '🌙 深色';
    }

    function bindEvents() {
        els.btnTheme.addEventListener('click', toggleTheme);
        els.btnRefresh.addEventListener('click', function () {
            if (state.tab === 'backup') loadOverview(true).then(function () { toast('已刷新'); });
            else loadView().then(function () { toast('已刷新'); });
        });
        els.btnBannerRetry.addEventListener('click', function () { loadView(); });
        els.btnNavBackup.addEventListener('click', function () { navigate({ tab: 'backup' }); });

        ['overview', 'browse', 'search', 'backup'].forEach(function (tab) {
            byId('tab' + tab.charAt(0).toUpperCase() + tab.slice(1)).addEventListener('click', function () {
                navigate({ tab: tab, path: state.path, file: tab === 'browse' ? state.file : '' });
            });
        });

        els.cmdList.addEventListener('click', function (e) {
            var btn = e.target.closest('.ud-side-item');
            if (btn) navigate({ tab: 'browse', path: btn.getAttribute('data-dir'), file: '' });
        });
        els.overviewTable.addEventListener('click', function (e) {
            var del = e.target.closest('[data-del-path]');
            if (del) { doDelete(del.getAttribute('data-del-path')); return; }
            var open = e.target.closest('[data-open-dir]');
            if (open) navigate({ tab: 'browse', path: open.getAttribute('data-open-dir'), file: '' });
        });
        els.breadcrumb.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-crumb]');
            if (btn) navigate({ tab: 'browse', path: btn.getAttribute('data-crumb'), file: '' });
        });
        els.fileTable.addEventListener('click', function (e) {
            var del = e.target.closest('[data-del-path]');
            if (del) { doDelete(del.getAttribute('data-del-path')); return; }
            var dir = e.target.closest('[data-open-dir]');
            if (dir) { navigate({ tab: 'browse', path: dir.getAttribute('data-open-dir'), file: '' }); return; }
            var file = e.target.closest('[data-open-file]');
            if (file) {
                var rel = file.getAttribute('data-open-file');
                state.file = rel;
                syncUrl();
                loadPreview(rel);
                return;
            }
            var row = e.target.closest('tr[data-row]');
            if (row) {
                var p = row.getAttribute('data-row');
                if (row.getAttribute('data-is-dir') === '1') navigate({ tab: 'browse', path: p, file: '' });
                else { state.file = p; syncUrl(); loadPreview(p); }
            }
        });
        els.btnDeleteDir.addEventListener('click', function () {
            if (state.path) doDelete(state.path);
        });

        els.btnEditFile.addEventListener('click', function () {
            if (!previewData) return;
            var text = previewData.content || (previewData.lines || []).join('\n');
            els.previewBody.innerHTML = '<textarea class="ud-editor" id="udTextEditor"></textarea>';
            byId('udTextEditor').value = text;
            editMode = true;
            els.btnEditFile.hidden = true;
            els.btnSaveFile.hidden = false;
            els.btnCancelEdit.hidden = false;
            byId('udTextEditor').focus();
        });
        els.btnCancelEdit.addEventListener('click', function () { setPreview(previewData); });
        els.btnSaveFile.addEventListener('click', function () {
            if (!previewData || !editMode) return;
            var text = byId('udTextEditor').value;
            api('POST', {}, {
                action: 'write', path: previewData.path,
                content: text, expected_mtime: previewData.mtime
            }).then(function () {
                toast('已保存 ' + previewData.path);
                return loadPreview(previewData.path);
            }).catch(function (err) { showError(err.message); });
        });

        els.btnSearch.addEventListener('click', function () {
            navigate({ tab: 'search', q: els.inpKeyword.value.trim(), content: els.chkContent.checked });
        });
        els.inpKeyword.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') els.btnSearch.click();
        });
        els.searchTable.addEventListener('click', function (e) {
            var file = e.target.closest('[data-open-file]');
            if (file) {
                var path = file.getAttribute('data-open-file');
                navigate({ tab: 'browse', path: parentDir(path), file: path });
            }
        });

        els.btnBackup.addEventListener('click', function () {
            var targets = checkedValues(els.backupTargets);
            var out = els.inpBackupOut.value.trim();
            status('正在创建备份…');
            api('POST', {}, {
                action: 'backup', targets: targets.length ? targets : null,
                out_file: out || null
            }).then(function (res) {
                els.backupResult.hidden = false;
                els.backupResult.textContent = JSON.stringify(res, null, 2);
                toast('备份完成: ' + res.path);
                status('备份完成 · ' + formatSize(res.size));
            }).catch(function (err) { showError(err.message); });
        });

        els.btnInspectBackup.addEventListener('click', function () {
            var file = els.inpRestoreFile.value.trim();
            if (!file) { toast('请输入备份 ZIP 路径'); return; }
            api('GET', { action: 'backup-info', file: file }).then(function (info) {
                els.backupInfo.hidden = false;
                els.backupInfo.textContent = '条目 ' + info.entries + ' · 原始 ' +
                    formatSize(info.bytes) + ' · 命令: ' + (info.commands.join(', ') || '无') +
                    (info.valid ? '' : ' · 校验失败: ' + info.errors.join('; '));
                renderBackupCheckboxes(info.commands, els.restoreTargets);
                status('备份包检查完成');
            }).catch(function (err) { showError(err.message); });
        });

        els.btnRestore.addEventListener('click', function () {
            var file = els.inpRestoreFile.value.trim();
            if (!file) { toast('请输入备份 ZIP 路径'); return; }
            var targets = checkedValues(els.restoreTargets);
            askConfirm('确认恢复', '将从 ' + file + ' 恢复用户数据' +
                (targets.length ? '（仅 ' + targets.join(', ') + '）' : '') +
                (els.chkOverwrite.checked ? '，并覆盖同名文件。' : '，不覆盖已存在文件。') + ' 确定继续吗？',
                function () {
                    api('POST', {}, {
                        action: 'restore', file: file,
                        targets: targets.length ? targets : null,
                        overwrite: els.chkOverwrite.checked,
                        confirm: true
                    }).then(function (res) {
                        els.restoreResult.hidden = false;
                        els.restoreResult.textContent = JSON.stringify(res, null, 2);
                        toast('恢复完成 · ' + res.extracted + ' 个文件');
                        return loadOverview(true);
                    }).catch(function (err) { showError(err.message); });
                });
        });

        els.btnConfirmOk.addEventListener('click', function () {
            var cb = confirmCallback;
            closeConfirm();
            if (cb) cb();
        });
        els.btnConfirmCancel.addEventListener('click', closeConfirm);
        els.btnConfirmClose.addEventListener('click', closeConfirm);
        els.confirmModal.addEventListener('click', function (e) {
            if (e.target === els.confirmModal) closeConfirm();
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && !els.confirmModal.hidden) closeConfirm();
        });
        global.addEventListener('message', function (e) {
            var d = e.data;
            if (d && d.source === 'workbench' && d.type === 'theme' && d.theme) {
                document.documentElement.setAttribute('data-theme', d.theme);
                updateThemeLabel();
            }
        });
        global.addEventListener('popstate', function () {
            state = stateFromSearch(location.search);
            els.inpKeyword.value = state.q;
            els.chkContent.checked = state.content;
            loadView();
        });
    }

    function init() {
        if (global.top === global.self) document.body.classList.add('standalone');
        new global.Topbar(byId('udTopbar'), {
            brand: '🗂️ 用户数据管理',
            items: [
                { id: 'udRoot', text: '~/.duck-rush/data', title: '数据根目录' }
            ],
            actions: [
                { id: 'btnTheme', text: '🌙 深色', title: '切换明暗主题', variant: 'ghost', standalone: true },
                { id: 'btnRefresh', text: '↻ 刷新' }
            ]
        });
        els = {
            root: byId('udRoot'), banner: byId('udBanner'), bannerText: byId('udBannerText'),
            btnBannerRetry: byId('btnBannerRetry'), btnTheme: byId('btnTheme'),
            btnRefresh: byId('btnRefresh'), btnNavBackup: byId('btnNavBackup'),
            dirCount: byId('udDirCount'), summary: byId('udSummary'), cmdList: byId('udCmdList'),
            statGrid: byId('udStatGrid'), overviewTable: byId('udOverviewTable'),
            metaCard: byId('udMetaCard'), metaContent: byId('udMetaContent'),
            breadcrumb: byId('udBreadcrumb'), listMeta: byId('udListMeta'),
            fileTable: byId('udFileTable'), btnDeleteDir: byId('btnDeleteDir'),
            previewMeta: byId('udPreviewMeta'), previewBody: byId('udPreviewBody'),
            btnEditFile: byId('btnEditFile'), btnSaveFile: byId('btnSaveFile'),
            btnCancelEdit: byId('btnCancelEdit'),
            inpKeyword: byId('inpKeyword'), chkContent: byId('chkContent'),
            btnSearch: byId('btnSearch'), searchMeta: byId('udSearchMeta'),
            searchTable: byId('udSearchTable'),
            backupTargets: byId('udBackupTargets'), inpBackupOut: byId('inpBackupOut'),
            btnBackup: byId('btnBackup'), backupResult: byId('udBackupResult'),
            inpRestoreFile: byId('inpRestoreFile'), btnInspectBackup: byId('btnInspectBackup'),
            backupInfo: byId('udBackupInfo'), restoreTargets: byId('udRestoreTargets'),
            chkOverwrite: byId('chkOverwrite'), btnRestore: byId('btnRestore'),
            restoreResult: byId('udRestoreResult'), statusLeft: byId('statusLeft'),
            toast: byId('udToast'), confirmModal: byId('confirmModal'),
            confirmTitle: byId('confirmTitle'), confirmText: byId('confirmText'),
            btnConfirmOk: byId('btnConfirmOk'), btnConfirmCancel: byId('btnConfirmCancel'),
            btnConfirmClose: byId('btnConfirmClose')
        };
        state = stateFromSearch(location.search);
        els.inpKeyword.value = state.q;
        els.chkContent.checked = state.content;
        var themeParam = new URLSearchParams(location.search).get('theme');
        if (themeParam === 'dark' || themeParam === 'light') {
            document.documentElement.setAttribute('data-theme', themeParam);
        }
        updateThemeLabel();
        bindEvents();
        return loadOverview(true).then(function () { return loadView(); });
    }

    return {
        init: init,
        escapeHtml: escapeHtml,
        formatSize: formatSize,
        formatTime: formatTime,
        parentDir: parentDir,
        stateFromSearch: stateFromSearch,
        buildSearch: buildSearch,
        breadcrumbHtml: breadcrumbHtml,
        overviewRowsHtml: overviewRowsHtml,
        fileRowsHtml: fileRowsHtml,
        searchRowsHtml: searchRowsHtml,
        previewHtml: previewHtml
    };
});
