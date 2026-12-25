/**
 * CSV 查看与编辑页面：/api/wsgi/csv_api.py 接口（与 duck-csv CLI 共用后端）。
 * 核心纯函数导出到 module.exports，便于 node 单测。
 */
(function (global) {
    'use strict';

    var SCRIPT = 'csv_api.py';
    var COL_CHARS_OPTIONS = [10, 20, 30];
    var DEFAULT_COL_CHARS = 20;
    var core = {};

    /** 规范化单元格固定宽度（字符数），仅允许三档。 */
    function normalizeColChars(value) {
        var n = Number(value);
        return COL_CHARS_OPTIONS.indexOf(n) >= 0 ? n : DEFAULT_COL_CHARS;
    }

    /** 生成固定列宽的 colgroup：行号列固定，其余列按字符数等宽。 */
    function buildColgroup(colChars, colCount) {
        var chars = normalizeColChars(colChars);
        var html = '<colgroup><col class="csv-rownum-col">';
        for (var c = 0; c < colCount; c++) {
            html += '<col class="csv-col-width">';
        }
        return html + '</colgroup>';
    }

    function esc(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    /** 字节数格式化。 */
    function formatSize(bytes) {
        var n = Number(bytes) || 0;
        if (n < 1024) { return n + ' B'; }
        if (n < 1024 * 1024) { return (n / 1024).toFixed(1) + ' KB'; }
        return (n / (1024 * 1024)).toFixed(2) + ' MB';
    }

    /** 分隔符的可读名称。 */
    function delimiterLabel(value) {
        if (value === '\t') { return 'Tab'; }
        if (value === ',') { return '逗号'; }
        if (value === ';') { return '分号'; }
        if (value === '|') { return '竖线'; }
        return String(value === null || value === undefined ? '' : value);
    }

    /** 返回匹配搜索关键字的数据行下标；col >= 0 时只搜索该列。 */
    function filterRows(headers, rows, keyword, col) {
        var q = String(keyword || '').trim().toLowerCase();
        var result = [];
        var colIndex = typeof col === 'number' ? col : -1;
        var limit = colIndex >= 0 ? [colIndex] : null;
        if (!limit) {
            limit = [];
            for (var c = 0; c < Math.max(headers.length, 1); c++) { limit.push(c); }
        }
        for (var i = 0; i < rows.length; i++) {
            var row = rows[i] || [];
            var hit = !q;
            if (q) {
                for (var k = 0; k < limit.length; k++) {
                    var cell = row[limit[k]];
                    if (cell !== undefined && String(cell).toLowerCase().indexOf(q) >= 0) {
                        hit = true;
                        break;
                    }
                }
            }
            if (hit) { result.push(i); }
        }
        return result;
    }

    /** 生成表格快照（用于撤销栈）。 */
    function snapshot(table) {
        return {
            headers: (table.headers || []).slice(),
            rows: (table.rows || []).map(function (row) { return row.slice(); })
        };
    }

    /** 修改单元格，返回新表格（row/col 为 0-based）。 */
    function setCell(table, row, col, value) {
        var next = snapshot(table);
        if (row < 0 || row >= next.rows.length || col < 0 || col >= next.headers.length) {
            return next;
        }
        next.rows[row][col] = String(value === null || value === undefined ? '' : value);
        return next;
    }

    /** 插入数据行（at 为 0-based 插入位置，null/undefined 表示末尾）。 */
    function insertRow(table, at, values) {
        var next = snapshot(table);
        var row = [];
        for (var c = 0; c < next.headers.length; c++) {
            row.push(values && values[c] !== undefined ? String(values[c]) : '');
        }
        var pos = (typeof at === 'number' && at >= 0 && at <= next.rows.length) ? at : next.rows.length;
        next.rows.splice(pos, 0, row);
        return next;
    }

    /** 删除数据行（0-based）。 */
    function deleteRow(table, at) {
        var next = snapshot(table);
        if (at >= 0 && at < next.rows.length) { next.rows.splice(at, 1); }
        return next;
    }

    /** 插入列（at 为 0-based 插入位置，null/undefined 表示末尾）。 */
    function insertCol(table, name, at, values) {
        var next = snapshot(table);
        var pos = (typeof at === 'number' && at >= 0 && at <= next.headers.length) ? at : next.headers.length;
        var colName = String(name || '').trim() || ('列' + (next.headers.length + 1));
        next.headers.splice(pos, 0, colName);
        for (var r = 0; r < next.rows.length; r++) {
            var v = values && values[r] !== undefined ? String(values[r]) : '';
            next.rows[r].splice(pos, 0, v);
        }
        return next;
    }

    /** 删除列（0-based）。 */
    function deleteCol(table, col) {
        var next = snapshot(table);
        if (col >= 0 && col < next.headers.length) {
            next.headers.splice(col, 1);
            for (var r = 0; r < next.rows.length; r++) { next.rows[r].splice(col, 1); }
        }
        return next;
    }

    /** 重命名列（0-based）。 */
    function renameCol(table, col, name) {
        var next = snapshot(table);
        if (col >= 0 && col < next.headers.length) { next.headers[col] = String(name || ''); }
        return next;
    }

    /** 按 RFC 4180 规则把表格序列化为 CSV 文本。 */
    function toCsvText(headers, rows, delimiter, hasHeader) {
        var delim = delimiter === '\t' ? '\t' : (delimiter || ',');
        function field(value) {
            var text = String(value === null || value === undefined ? '' : value);
            if (text.indexOf('"') >= 0 || text.indexOf(delim) >= 0 ||
                text.indexOf('\n') >= 0 || text.indexOf('\r') >= 0) {
                return '"' + text.replace(/"/g, '""') + '"';
            }
            return text;
        }
        var lines = [];
        if (hasHeader !== false && headers && headers.length) {
            lines.push(headers.map(field).join(delim));
        }
        (rows || []).forEach(function (row) {
            lines.push(row.map(field).join(delim));
        });
        return lines.join('\r\n') + (lines.length ? '\r\n' : '');
    }

    /** 构造保存请求体。 */
    function buildSavePayload(state) {
        return {
            action: 'save',
            path: state.path,
            headers: state.headers.slice(),
            rows: state.rows.map(function (row) { return row.slice(); }),
            encoding: state.encoding === 'auto' ? 'utf-8' : state.encoding,
            delimiter: state.delimiter === 'auto' ? ',' : state.delimiter,
            has_header: !!state.hasHeader,
            expected_mtime: state.mtime || undefined
        };
    }

    core.COL_CHARS_OPTIONS = COL_CHARS_OPTIONS;
    core.DEFAULT_COL_CHARS = DEFAULT_COL_CHARS;
    core.normalizeColChars = normalizeColChars;
    core.buildColgroup = buildColgroup;
    core.esc = esc;
    core.formatSize = formatSize;
    core.delimiterLabel = delimiterLabel;
    core.filterRows = filterRows;
    core.snapshot = snapshot;
    core.setCell = setCell;
    core.insertRow = insertRow;
    core.deleteRow = deleteRow;
    core.insertCol = insertCol;
    core.deleteCol = deleteCol;
    core.renameCol = renameCol;
    core.toCsvText = toCsvText;
    core.buildSavePayload = buildSavePayload;

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = core;
    }
    if (typeof document === 'undefined' || typeof global.DuckCgi === 'undefined') {
        return;
    }

    var state = {
        path: '',
        dir: '',
        encoding: 'utf-8',
        delimiter: ',',
        hasHeader: true,
        headers: [],
        rows: [],
        mtime: 0,
        size: 0,
        truncated: false,
        dirty: false,
        saved: null,
        keyword: '',
        colChars: DEFAULT_COL_CHARS,
        selected: { row: -1, col: -1 },
        undo: [],
        redo: []
    };
    var els = {};
    var toastTimer = null;
    var promptCallback = null;
    var editing = null;
    var dirPanel = null;

    function byId(id) { return document.getElementById(id); }

    function toast(message, isError) {
        if (!els.toast) { return; }
        els.toast.textContent = message;
        els.toast.className = 'csv-toast' + (isError ? ' error' : '');
        els.toast.hidden = false;
        if (toastTimer) { clearTimeout(toastTimer); }
        toastTimer = setTimeout(function () { els.toast.hidden = true; }, 3200);
    }

    function showBanner(message) {
        els.bannerText.textContent = message;
        els.banner.hidden = false;
    }

    function hideBanner() { els.banner.hidden = true; }

    function apiCall(spec) {
        return global.DuckCgi.call(Object.assign({ script: SCRIPT }, spec));
    }

    function updateToolbar() {
        els.selEncoding.value = state.encoding;
        els.selDelimiter.value = state.delimiter;
        els.selColWidth.value = String(state.colChars);
        els.csvTable.style.setProperty('--csv-col-chars', String(state.colChars));
        els.csvTable.style.setProperty('--csv-col-count', String(state.headers.length));
        els.chkHeader.checked = state.hasHeader;
        els.inpPath.value = state.path;
        els.btnSave.disabled = !state.path || !state.dirty || state.truncated;
        els.btnUndo.disabled = state.undo.length === 0;
        els.btnRedo.disabled = state.redo.length === 0;
        els.dirty.hidden = !state.dirty;
        els.btnExport.disabled = state.headers.length === 0 && state.rows.length === 0;
        var hasTable = state.headers.length > 0 || state.rows.length > 0;
        els.csvTable.hidden = !hasTable;
        els.csvEmpty.hidden = hasTable;
        els.tableMeta.textContent = state.path
            ? (state.rows.length + ' 行 × ' + state.headers.length + ' 列 · ' +
               formatSize(state.size) + ' · ' + state.encoding)
            : '尚未打开';
        els.fileName.textContent = state.path
            ? (state.path.split(/[\\/]/).pop() || state.path)
            : '未打开文件';
        els.subtitle.textContent = state.path
            ? ('当前文件: ' + state.path)
            : '查看与编辑本机 CSV / TSV 文件，与 duck-csv CLI 共用核心';
        if (state.truncated) {
            showBanner('文件较大，当前仅加载了部分行；为避免覆盖原文件，已禁止保存。');
        } else {
            hideBanner();
        }
    }

    function pushUndo() {
        state.undo.push(snapshot(state));
        if (state.undo.length > 50) { state.undo.shift(); }
        state.redo = [];
    }

    /** 依据上次保存的快照刷新未保存标记。 */
    function updateDirty() {
        state.dirty = !state.saved ||
            JSON.stringify(snapshot(state)) !== JSON.stringify(state.saved);
    }

    function applyTable(next) {
        pushUndo();
        state.headers = next.headers;
        state.rows = next.rows;
        state.dirty = true;
        render();
    }

    function render() {
        els.csvTable.classList.add('csv-fixed');
        updateToolbar();
        var indices = filterRows(state.headers, state.rows, state.keyword);
        els.searchMeta.textContent = state.keyword
            ? ('匹配 ' + indices.length + ' / ' + state.rows.length + ' 行')
            : '';
        var html = buildColgroup(state.colChars, state.headers.length) +
            '<thead><tr><th class="csv-rownum" data-rownum="1">#</th>';
        for (var c = 0; c < state.headers.length; c++) {
            var cls = c === state.selected.col ? ' class="csv-col-selected"' : '';
            html += '<th' + cls + ' data-col="' + c + '" title="点击选中该列">' +
                esc(state.headers[c]) + '</th>';
        }
        html += '</tr></thead><tbody>';
        if (!indices.length) {
            html += '<tr><td class="csv-empty" colspan="' + (state.headers.length + 1) + '">' +
                (state.rows.length ? '没有匹配的单元格' : '（空表格）') + '</td></tr>';
        } else {
            for (var i = 0; i < indices.length; i++) {
                var ri = indices[i];
                var row = state.rows[ri] || [];
                html += '<tr><td class="csv-rownum" data-row="' + ri + '">' + (ri + 1) + '</td>';
                for (var j = 0; j < state.headers.length; j++) {
                    var cellCls = 'csv-cell';
                    if (ri === state.selected.row && j === state.selected.col) { cellCls += ' csv-focus'; }
                    html += '<td class="' + cellCls + '" data-row="' + ri + '" data-col="' + j +
                        '" title="' + esc(row[j]) + '">' + esc(row[j]) + '</td>';
                }
                html += '</tr>';
            }
        }
        html += '</tbody>';
        els.csvTable.innerHTML = html;
        els.statusLeft.textContent = state.path
            ? ('光标: ' + (state.selected.row >= 0 ? ('第 ' + (state.selected.row + 1) + ' 行') : '-') +
               ' / ' + (state.selected.col >= 0 ? esc(state.headers[state.selected.col]) : '-') +
               ' · ' + state.rows.length + ' 行 × ' + state.headers.length + ' 列')
            : '就绪';
    }

    function loadFile(path, options) {
        var opts = options || {};
        var query = {
            path: path,
            encoding: opts.encoding || els.selEncoding.value,
            delimiter: opts.delimiter || els.selDelimiter.value,
            header: els.chkHeader.checked ? '1' : '0'
        };
        apiCall({ method: 'GET', query: query }).then(function (data) {
            state.path = data.path;
            state.encoding = els.selEncoding.value === 'auto' ? data.encoding : els.selEncoding.value;
            state.delimiter = data.delimiter;
            if (els.selDelimiter.value !== 'auto') { state.delimiter = els.selDelimiter.value; }
            state.hasHeader = els.chkHeader.checked;
            state.headers = data.headers || [];
            state.rows = data.rows || [];
            state.mtime = data.mtime || 0;
            state.size = data.size || 0;
            state.truncated = !!data.truncated;
            state.saved = snapshot(state);
            state.dirty = false;
            state.selected = { row: -1, col: -1 };
            state.keyword = '';
            els.inpSearch.value = '';
            state.undo = [];
            state.redo = [];
            hideBanner();
            render();
            syncDir(parentDir(data.path));
        }).catch(function (err) {
            showBanner('打开失败: ' + err.message);
            toast('打开失败: ' + err.message, true);
        });
    }

    function saveFile() {
        if (!state.path || state.truncated) { return; }
        if (state.encoding === 'auto') { state.encoding = 'utf-8'; }
        if (state.delimiter === 'auto') { state.delimiter = ','; }
        apiCall({ method: 'POST', body: buildSavePayload(state) }).then(function (info) {
            state.mtime = info.mtime || 0;
            state.size = info.size || 0;
            state.saved = snapshot(state);
            state.dirty = false;
            render();
            syncDir(parentDir(info.path || state.path));
            toast('已保存: ' + info.name);
        }).catch(function (err) {
            showBanner('保存失败: ' + err.message);
            toast('保存失败: ' + err.message, true);
        });
    }

    function exportCsv() {
        var text = toCsvText(state.headers, state.rows, state.delimiter, state.hasHeader);
        var blob = new Blob([text], { type: 'text/csv;charset=utf-8' });
        var url = URL.createObjectURL(blob);
        var a = document.createElement('a');
        a.href = url;
        a.download = state.path ? (state.path.split(/[\\/]/).pop() || 'export.csv') : 'export.csv';
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
        toast('已导出 CSV');
    }

    function updateSelection() {
        var prev = els.csvTable.querySelector('.csv-focus');
        if (prev) { prev.classList.remove('csv-focus'); }
        var prevCol = els.csvTable.querySelector('.csv-col-selected');
        if (prevCol) { prevCol.classList.remove('csv-col-selected'); }
        if (state.selected.col >= 0) {
            var th = els.csvTable.querySelector('th[data-col="' + state.selected.col + '"]');
            if (th) { th.classList.add('csv-col-selected'); }
        }
        if (state.selected.row >= 0 && state.selected.col >= 0) {
            var td = els.csvTable.querySelector(
                'td.csv-cell[data-row="' + state.selected.row + '"][data-col="' + state.selected.col + '"]');
            if (td) { td.classList.add('csv-focus'); }
        }
        els.statusLeft.textContent = state.path
            ? ('光标: ' + (state.selected.row >= 0 ? ('第 ' + (state.selected.row + 1) + ' 行') : '-') +
               ' / ' + (state.selected.col >= 0 ? esc(state.headers[state.selected.col]) : '-') +
               ' · ' + state.rows.length + ' 行 × ' + state.headers.length + ' 列')
            : '就绪';
    }

    function startEdit(td, row, col) {
        if (editing) { finishEdit(true); }
        var current = (state.rows[row] && state.rows[row][col]) || '';
        var input = document.createElement('input');
        input.type = 'text';
        input.className = 'csv-cell-input';
        input.value = current;
        td.textContent = '';
        td.appendChild(input);
        editing = { td: td, row: row, col: col, input: input, original: current };
        input.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                finishEdit(false);
                state.selected = { row: Math.min(row + 1, state.rows.length - 1), col: col };
                render();
            } else if (e.key === 'Escape') {
                e.preventDefault();
                finishEdit(true);
                td.focus();
            }
        });
        input.addEventListener('blur', function () { finishEdit(false); });
        input.focus();
        input.select();
    }

    function finishEdit(cancel) {
        if (!editing) { return; }
        var ed = editing;
        editing = null;
        var value = ed.input.value;
        if (cancel || value === ed.original) {
            ed.td.textContent = ed.original;
            return;
        }
        applyTable(setCell(state, ed.row, ed.col, value));
    }

    function parentDir(path) {
        return String(path || '').replace(/[\\/][^\\/]*$/, '');
    }

    function syncDir(dir) {
        if (!dirPanel) { return; }
        dirPanel.setActive(state.path);
        dirPanel.browse(dir).then(function () { dirPanel.setActive(state.path); });
    }

    function openPrompt(title, label, initial, callback) {
        els.promptTitle.textContent = title;
        els.promptLabel.textContent = label;
        els.inpPrompt.value = initial || '';
        promptCallback = callback;
        els.promptModal.hidden = false;
        els.inpPrompt.focus();
        els.inpPrompt.select();
    }

    function closePrompt(confirm) {
        var value = els.inpPrompt.value;
        els.promptModal.hidden = true;
        var cb = promptCallback;
        promptCallback = null;
        if (confirm && cb) { cb(value); }
    }

    function createDir() {
        openPrompt('新建文件夹', '文件夹名称', '', function (name) {
            var clean = String(name || '').trim();
            if (!clean) { return; }
            apiCall({ method: 'POST', body: { action: 'mkdir', path: state.dir, name: clean } })
                .then(function () {
                    syncDir(state.dir);
                    toast('已创建文件夹: ' + clean);
                })
                .catch(function (err) { toast('创建失败: ' + err.message, true); });
        });
    }

    function newFile() {
        openPrompt('新建 CSV 文件', '文件路径（.csv / .tsv）', '', function (path) {
            var p = path.trim();
            if (!p) { return; }
            if (!/^[a-zA-Z]:[\\/]|^[\\/]/.test(p) && state.dir) {
                p = state.dir.replace(/[\\/]$/, '') + (/\\/.test(state.dir) ? '\\' : '/') + p;
            }
            if (!/\.(csv|tsv)$/i.test(p)) { p += '.csv'; }
            var headers = [];
            for (var c = 0; c < 4; c++) { headers.push('列' + (c + 1)); }
            state.path = p;
            state.encoding = els.selEncoding.value === 'auto' ? 'utf-8' : els.selEncoding.value;
            state.delimiter = els.selDelimiter.value === 'auto' ? ',' : els.selDelimiter.value;
            state.hasHeader = els.chkHeader.checked;
            state.headers = headers;
            state.rows = [];
            state.mtime = 0;
            state.size = 0;
            state.truncated = false;
            state.saved = null;
            state.dirty = true;
            state.selected = { row: -1, col: -1 };
            state.undo = [];
            state.redo = [];
            render();
            syncDir(parentDir(p));
            toast('新表格已就绪，点击「保存」写入文件');
        });
    }

    function bindEvents() {
        els.btnOpen.addEventListener('click', function () {
            var path = els.inpPath.value.trim();
            if (!path) { toast('请输入文件路径', true); return; }
            loadFile(path);
        });
        els.inpPath.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { els.btnOpen.click(); }
        });
        els.btnNew.addEventListener('click', newFile);
        els.btnSave.addEventListener('click', saveFile);
        els.btnExport.addEventListener('click', exportCsv);
        els.inpSearch.addEventListener('input', function () {
            state.keyword = els.inpSearch.value;
            render();
        });
        els.selColWidth.addEventListener('change', function () {
            state.colChars = normalizeColChars(els.selColWidth.value);
            render();
        });
        els.btnBannerRetry.addEventListener('click', function () {
            if (state.path) { loadFile(state.path); } else { hideBanner(); }
        });
        els.btnPromptClose.addEventListener('click', function () { closePrompt(false); });
        els.btnPromptCancel.addEventListener('click', function () { closePrompt(false); });
        els.btnPromptOk.addEventListener('click', function () { closePrompt(true); });
        els.inpPrompt.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { closePrompt(true); } else if (e.key === 'Escape') { closePrompt(false); }
        });

        els.csvTable.addEventListener('click', function (e) {
            if (editing) { finishEdit(false); }
            var cell = e.target.closest('td.csv-cell');
            if (cell) {
                state.selected = { row: Number(cell.dataset.row), col: Number(cell.dataset.col) };
                updateSelection();
                return;
            }
            var th = e.target.closest('th[data-col]');
            if (th) {
                state.selected = { row: -1, col: Number(th.dataset.col) };
                updateSelection();
                return;
            }
            var rownum = e.target.closest('td.csv-rownum');
            if (rownum) {
                state.selected = { row: Number(rownum.dataset.row), col: 0 };
                updateSelection();
            }
        });
        els.csvTable.addEventListener('dblclick', function (e) {
            var cell = e.target.closest('td.csv-cell');
            if (cell) { startEdit(cell, Number(cell.dataset.row), Number(cell.dataset.col)); }
        });
        els.csvTable.addEventListener('keydown', function (e) {
            if (editing) { return; }
            if (e.key === 'Enter' && state.selected.row >= 0 && state.selected.col >= 0) {
                var td = els.csvTable.querySelector(
                    'td.csv-cell[data-row="' + state.selected.row + '"][data-col="' + state.selected.col + '"]');
                if (td) { startEdit(td, state.selected.row, state.selected.col); }
            }
        });

        els.btnAddRow.addEventListener('click', function () {
            var at = state.selected.row >= 0 ? state.selected.row + 1 : state.rows.length;
            applyTable(insertRow(state, at));
            state.selected = { row: at, col: Math.max(0, state.selected.col) };
            render();
        });
        els.btnDelRow.addEventListener('click', function () {
            if (state.selected.row < 0) { toast('请先选中一行', true); return; }
            var at = state.selected.row;
            applyTable(deleteRow(state, at));
            state.selected = { row: Math.min(at, state.rows.length - 1), col: state.selected.col };
            render();
        });
        els.btnAddCol.addEventListener('click', function () {
            var at = state.selected.col >= 0 ? state.selected.col + 1 : state.headers.length;
            openPrompt('插入列', '新列名', '列' + (state.headers.length + 1), function (name) {
                applyTable(insertCol(state, name, at));
                state.selected = { row: state.selected.row, col: at };
                render();
            });
        });
        els.btnDelCol.addEventListener('click', function () {
            if (state.selected.col < 0) { toast('请先选中一列', true); return; }
            var at = state.selected.col;
            applyTable(deleteCol(state, at));
            state.selected = { row: state.selected.row, col: Math.min(at, state.headers.length - 1) };
            render();
        });
        els.btnRenameCol.addEventListener('click', function () {
            if (state.selected.col < 0) { toast('请先选中一列', true); return; }
            var at = state.selected.col;
            openPrompt('重命名列', '新列名', state.headers[at], function (name) {
                if (!String(name).trim()) { toast('列名不能为空', true); return; }
                applyTable(renameCol(state, at, name));
            });
        });
        els.btnUndo.addEventListener('click', function () {
            if (!state.undo.length) { return; }
            state.redo.push(snapshot(state));
            var prev = state.undo.pop();
            state.headers = prev.headers;
            state.rows = prev.rows;
            updateDirty();
            render();
        });
        els.btnRedo.addEventListener('click', function () {
            if (!state.redo.length) { return; }
            state.undo.push(snapshot(state));
            var next = state.redo.pop();
            state.headers = next.headers;
            state.rows = next.rows;
            updateDirty();
            render();
        });
        document.addEventListener('keydown', function (e) {
            if (!(e.ctrlKey || e.metaKey)) { return; }
            if (e.key.toLowerCase() === 'z' && !e.shiftKey) { els.btnUndo.click(); }
            else if (e.key.toLowerCase() === 'y' || (e.key.toLowerCase() === 'z' && e.shiftKey)) {
                els.btnRedo.click();
            } else if (e.key.toLowerCase() === 's') {
                e.preventDefault();
                saveFile();
            }
        });
        els.btnTheme.addEventListener('click', function () {
            var current = document.documentElement.getAttribute('data-theme') || 'light';
            var next = current === 'dark' ? 'light' : 'dark';
            document.documentElement.setAttribute('data-theme', next);
            try { localStorage.setItem('shell_theme', next); } catch (err) {}
            updateThemeLabel();
        });
    }

    function updateThemeLabel() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        els.btnTheme.textContent = current === 'dark' ? '☀️ 浅色' : '🌙 深色';
    }

    function init() {
        if (window.top === window.self) { document.body.classList.add('standalone'); }
        new global.Topbar(byId('csvTopbar'), {
            brand: '📊 CSV 编辑器',
            items: [
                { id: 'csvFileName', text: '未打开文件' },
                { id: 'csvDirty', text: '未保存', variant: 'badge', tone: 'warn', hidden: true }
            ],
            actions: [
                { id: 'btnTheme', text: '🌙 深色', title: '切换明暗主题', variant: 'ghost', standalone: true },
                { id: 'btnNew', text: '＋ 新建' },
                { id: 'btnExport', text: '⬇ 导出' },
                { id: 'btnSave', text: '💾 保存', variant: 'primary' }
            ]
        });
        els = {
            fileName: byId('csvFileName'), subtitle: byId('csvSubtitle'), banner: byId('csvBanner'),
            bannerText: byId('csvBannerText'), btnBannerRetry: byId('btnBannerRetry'),
            dirty: byId('csvDirty'), btnTheme: byId('btnTheme'), btnNew: byId('btnNew'),
            btnExport: byId('btnExport'), btnSave: byId('btnSave'),
            inpPath: byId('inpPath'), btnOpen: byId('btnOpen'), selEncoding: byId('selEncoding'),
            selDelimiter: byId('selDelimiter'), chkHeader: byId('chkHeader'),
            tableMeta: byId('tableMeta'), inpSearch: byId('inpSearch'), searchMeta: byId('searchMeta'),
            selColWidth: byId('selColWidth'),
            btnAddRow: byId('btnAddRow'), btnDelRow: byId('btnDelRow'),
            btnAddCol: byId('btnAddCol'), btnDelCol: byId('btnDelCol'),
            btnRenameCol: byId('btnRenameCol'), btnUndo: byId('btnUndo'), btnRedo: byId('btnRedo'),
            tableWrap: byId('tableWrap'), csvTable: byId('csvTable'), csvEmpty: byId('csvEmpty'),
            statusLeft: byId('statusLeft'), toast: byId('csvToast'),
            promptModal: byId('promptModal'), promptTitle: byId('promptTitle'),
            promptLabel: byId('promptLabel'), inpPrompt: byId('inpPrompt'),
            btnPromptClose: byId('btnPromptClose'), btnPromptCancel: byId('btnPromptCancel'),
            btnPromptOk: byId('btnPromptOk')
        };
        var DirPanel = global.DirPanel;
        dirPanel = new DirPanel(byId('csvDirPanel'), {
            autoLoad: false,
            activePath: state.path,
            list: function (dir) {
                return apiCall({ method: 'GET', query: { browse: dir || '' } });
            },
            emptyText: '该目录下没有 CSV 文件'
        });
        dirPanel.on('dir', function (e) { state.dir = e.dir; });
        dirPanel.on('open', function (e) { loadFile(e.path); });
        dirPanel.on('newFile', newFile);
        dirPanel.on('newDir', createDir);
        bindEvents();
        updateThemeLabel();
        render();
        var params = new URLSearchParams(window.location.search);
        var initial = params.get('path');
        if (initial) { loadFile(initial); } else { syncDir(''); }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
