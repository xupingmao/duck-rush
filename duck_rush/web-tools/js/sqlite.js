/**
 * SQLite 工作台 —— 表结构浏览、分页数据编辑与受控 SQL 执行。
 *
 * 后端统一走 DuckCgi.call({ script: 'sqlite_api.py', ... })；
 * 页面资源定位（path / tab / table）由 URL 查询参数表达，可直接粘贴复现。
 */
(function (global) {
    'use strict';

    function escapeHtml(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function formatCell(value) {
        if (value === null || value === undefined) { return 'NULL'; }
        if (typeof value === 'object') { return JSON.stringify(value); }
        return String(value);
    }

    function quoteIdent(name) {
        return '"' + String(name || '').replace(/"/g, '""') + '"';
    }

    /** 把二维结果导出为 CSV 文本（含 UTF-8 BOM 由调用方添加）。 */
    function buildCsv(columns, rows) {
        var cols = columns || [];
        function cell(value) {
            var text = formatCell(value);
            if (/[",\r\n]/.test(text)) {
                return '"' + text.replace(/"/g, '""') + '"';
            }
            return text;
        }
        var lines = [cols.map(cell).join(',')];
        (rows || []).forEach(function (row) {
            lines.push(cols.map(function (_, i) { return cell(row[i]); }).join(','));
        });
        return lines.join('\r\n');
    }

    /** 生成 INSERT 语句模板。 */
    function buildInsertSql(table, columns) {
        var cols = columns || [];
        return 'INSERT INTO ' + quoteIdent(table) + ' (' +
            cols.map(quoteIdent).join(', ') + ') VALUES (' +
            cols.map(function () { return '?'; }).join(', ') + ');';
    }

    /** 根据表单列定义生成 CREATE TABLE 语句。 */
    function buildCreateTableSql(name, columns) {
        var defs = (columns || []).map(function (col) {
            var parts = [quoteIdent(col.name), col.type || 'TEXT'];
            if (col.pk) { parts.push('PRIMARY KEY'); }
            if (col.notnull && !col.pk) { parts.push('NOT NULL'); }
            return parts.join(' ');
        });
        return 'CREATE TABLE ' + quoteIdent(name) + ' (\n  ' + defs.join(',\n  ') + '\n);';
    }

    /** 去掉 SQL 注释与字符串字面量，便于粗判读写类型。 */
    function stripSqlLiterals(sql) {
        var text = String(sql || '');
        var out = [];
        var i = 0;
        while (i < text.length) {
            var ch = text.charAt(i);
            if (ch === "'" || ch === '"' || ch === '`') {
                var quote = ch;
                out.push(' ');
                i++;
                while (i < text.length) {
                    if (text.charAt(i) === quote) {
                        if (text.charAt(i + 1) === quote) { i += 2; continue; }
                        i++;
                        break;
                    }
                    i++;
                }
                continue;
            }
            if (ch === '-' && text.charAt(i + 1) === '-') {
                var endLine = text.indexOf('\n', i + 2);
                i = endLine < 0 ? text.length : endLine;
                out.push(' ');
                continue;
            }
            if (ch === '/' && text.charAt(i + 1) === '*') {
                var endBlock = text.indexOf('*/', i + 2);
                i = endBlock < 0 ? text.length : endBlock + 2;
                out.push(' ');
                continue;
            }
            out.push(ch);
            i++;
        }
        return out.join('');
    }

    var WRITE_WORDS = ['INSERT', 'UPDATE', 'DELETE', 'CREATE', 'DROP', 'ALTER',
        'REPLACE', 'TRIGGER', 'VACUUM', 'ATTACH', 'DETACH', 'REINDEX',
        'ANALYZE', 'BEGIN', 'COMMIT', 'ROLLBACK', 'SAVEPOINT', 'RELEASE'];

    function isWriteSql(sql) {
        var clean = stripSqlLiterals(sql).trim();
        var first = /^[A-Za-z_]+/.exec(clean);
        var head = first ? first[0].toUpperCase() : '';
        if (head === 'PRAGMA') { return false; }
        if (WRITE_WORDS.indexOf(head) >= 0) { return true; }
        var words = (clean.match(/[A-Za-z_][A-Za-z0-9_]*/g) || []).map(function (w) {
            return w.toUpperCase();
        });
        return words.some(function (w) { return WRITE_WORDS.indexOf(w) >= 0; });
    }

    /** 解析 URL 查询参数中的资源定位状态。 */
    function parseUrlState(search) {
        var params = new URLSearchParams(String(search || ''));
        var tab = params.get('tab') || 'data';
        if (['data', 'schema', 'sql'].indexOf(tab) < 0) { tab = 'data'; }
        return {
            path: params.get('path') || '',
            tab: tab,
            table: params.get('table') || ''
        };
    }

    /** 生成可复现当前资源的查询串。 */
    function buildUrlQuery(state) {
        var params = new URLSearchParams();
        if (state.path) { params.set('path', state.path); }
        if (state.tab && state.tab !== 'data') { params.set('tab', state.tab); }
        if (state.table) { params.set('table', state.table); }
        var qs = params.toString();
        return qs ? '?' + qs : '';
    }

    var api = {
        escapeHtml: escapeHtml,
        formatCell: formatCell,
        quoteIdent: quoteIdent,
        buildCsv: buildCsv,
        buildInsertSql: buildInsertSql,
        buildCreateTableSql: buildCreateTableSql,
        stripSqlLiterals: stripSqlLiterals,
        isWriteSql: isWriteSql,
        parseUrlState: parseUrlState,
        buildUrlQuery: buildUrlQuery
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
    if (typeof document === 'undefined') { return; }
    global.SqliteView = api;

    var state = {
        path: '', tab: 'data', table: '', dir: '',
        schema: null, rowsData: null,
        limit: 50, offset: 0, order: '', desc: false,
        searchColumn: '', keyword: ''
    };
    var els = {};
    var dirPanel = null;
    var tabs = null;
    var toastTimer = null;
    var modalSubmit = null;
    var confirmCallback = null;

    function byId(id) { return document.getElementById(id); }

    /** 按 data-* 属性值精确查找元素，避免列名含引号/方括号破坏 CSS 选择器。 */
    function findByData(container, attr, value) {
        var nodes = container.querySelectorAll('[' + attr + ']');
        for (var i = 0; i < nodes.length; i++) {
            if (nodes[i].getAttribute(attr) === value) { return nodes[i]; }
        }
        return null;
    }

    function toast(message, isError) {
        if (!els.toast) { return; }
        els.toast.textContent = message;
        els.toast.className = 'sq-toast' + (isError ? ' error' : '');
        els.toast.hidden = false;
        if (toastTimer) { clearTimeout(toastTimer); }
        toastTimer = setTimeout(function () { els.toast.hidden = true; }, 4500);
    }

    function setStatus(text) {
        if (els.statusLeft) { els.statusLeft.textContent = text; }
    }

    function apiCall(action, extra) {
        var body = Object.assign({ action: action, path: state.path }, extra || {});
        return global.DuckCgi.call({ script: 'sqlite_api.py', method: 'POST', body: body });
    }

    function syncUrl() {
        if (!global.history || !global.history.replaceState) { return; }
        var url = window.location.pathname + buildUrlQuery(state) + window.location.hash;
        global.history.replaceState(null, '', url);
    }

    function parentDir(path) {
        return String(path || '').replace(/[\\/][^\\/]*$/, '');
    }

    function syncDir(dir) {
        if (!dirPanel) { return; }
        dirPanel.setActive(state.path);
        dirPanel.browse(dir || state.dir || '').then(function () {
            dirPanel.setActive(state.path);
        });
    }

    function openModal(title, bodyHtml, buttonText, onSubmit) {
        els.modalTitle.textContent = title;
        els.modalBody.innerHTML = bodyHtml;
        els.modalOk.textContent = buttonText || '保存';
        modalSubmit = onSubmit;
        els.modal.hidden = false;
        var first = els.modalBody.querySelector('input, textarea, select');
        if (first) { first.focus(); }
    }

    function closeModal() {
        els.modal.hidden = true;
        els.modalBody.innerHTML = '';
        modalSubmit = null;
    }

    function openConfirm(title, bodyHtml, buttonText, onConfirm) {
        els.confirmTitle.textContent = title;
        els.confirmBody.innerHTML = bodyHtml;
        els.confirmOk.textContent = buttonText || '确认';
        confirmCallback = onConfirm;
        els.confirm.hidden = false;
    }

    function closeConfirm() {
        els.confirm.hidden = true;
        els.confirmBody.innerHTML = '';
        confirmCallback = null;
    }

    function currentObject(name) {
        if (!state.schema) { return null; }
        var name2 = name || state.table;
        var objects = state.schema.tables.concat(state.schema.views);
        for (var i = 0; i < objects.length; i++) {
            if (objects[i].name === name2) { return objects[i]; }
        }
        return null;
    }

    function isEditableTable() {
        var obj = currentObject();
        return !!(obj && state.schema && state.schema.tables.some(function (t) {
            return t.name === obj.name;
        }));
    }

    function renderObjectList() {
        var schema = state.schema;
        var list = els.objectList;
        list.innerHTML = '';
        if (!schema || (!schema.tables.length && !schema.views.length)) {
            list.innerHTML = '<div class="sq-empty">空数据库，可在「SQL 执行」页创建表</div>';
            els.objectMeta.textContent = '';
            renderSearchColumns([]);
            return;
        }
        var html = '';
        schema.tables.forEach(function (t) {
            var count = t.row_count === null ? '?' : t.row_count;
            html += '<span class="sq-object' + (t.name === state.table ? ' active' : '') +
                '" data-name="' + escapeHtml(t.name) + '" title="表：' + escapeHtml(t.name) + '">' +
                '📋 ' + escapeHtml(t.name) + '<span class="sq-count">' + count + '</span></span>';
        });
        schema.views.forEach(function (v) {
            html += '<span class="sq-object is-view' + (v.name === state.table ? ' active' : '') +
                '" data-name="' + escapeHtml(v.name) + '" title="视图（只读）：' + escapeHtml(v.name) + '">' +
                '👁 ' + escapeHtml(v.name) + '<span class="sq-count">视图</span></span>';
        });
        list.innerHTML = html;
        els.objectMeta.textContent = schema.tables.length + ' 张表 · ' +
            schema.views.length + ' 个视图 · ' + schema.indexes.length + ' 个索引';
    }

    function renderSearchColumns(columns) {
        var current = state.searchColumn;
        var html = '<option value="">全部列</option>';
        (columns || []).forEach(function (col) {
            html += '<option value="' + escapeHtml(col) + '"' +
                (col === current ? ' selected' : '') + '>' + escapeHtml(col) + '</option>';
        });
        els.selSearchCol.innerHTML = html;
    }

    /** 通用结果表格渲染：用于数据浏览与 SQL 执行结果。 */
    function renderTable(tableEl, data, options) {
        var opts = options || {};
        var wrap = opts.wrap;
        var empty = opts.empty;
        var columns = (data && data.columns) || [];
        var rows = (data && data.rows) || [];
        var hasActions = !!opts.actions;
        if (!columns.length) {
            tableEl.hidden = true;
            tableEl.innerHTML = '';
            if (wrap && empty) {
                var msg = opts.emptyText ||
                    (data && data.affected_rows !== undefined && !data.readonly
                        ? '执行完成，影响 ' + data.affected_rows + ' 行'
                        : '暂无数据');
                empty.textContent = msg;
                empty.hidden = false;
            }
            return;
        }
        if (wrap && empty) { empty.hidden = true; }
        tableEl.hidden = false;
        var html = '<thead><tr><th class="sq-rownum">#</th>';
        columns.forEach(function (col) {
            var sorted = opts.orderColumn === col;
            var arrow = sorted ? (opts.desc ? ' ↓' : ' ↑') : '';
            html += '<th data-col="' + escapeHtml(col) + '">' + escapeHtml(col) + arrow + '</th>';
        });
        if (hasActions) { html += '<th>操作</th>'; }
        html += '</tr></thead><tbody>';
        var baseIndex = opts.offset || 0;
        rows.forEach(function (row, idx) {
            html += '<tr><td class="sq-rownum">' + (baseIndex + idx + 1) + '</td>';
            row.forEach(function (value) {
                var display = formatCell(value);
                if (value === null || value === undefined) {
                    html += '<td title="NULL"><span class="sq-null">NULL</span></td>';
                } else {
                    html += '<td title="' + escapeHtml(display) + '">' + escapeHtml(display) + '</td>';
                }
            });
            if (hasActions) {
                html += '<td class="sq-actions-cell">' +
                    '<button class="sq-row-btn" data-row="' + idx + '" data-op="edit">编辑</button>' +
                    '<button class="sq-row-btn danger" data-row="' + idx + '" data-op="delete">删除</button></td>';
            }
            html += '</tr>';
        });
        if (!rows.length) {
            html += '<tr><td colspan="' + (columns.length + 1 + (hasActions ? 1 : 0)) +
                '" class="sq-empty">（无匹配数据）</td></tr>';
        }
        html += '</tbody>';
        tableEl.innerHTML = html;
    }

    function renderRows() {
        var obj = currentObject();
        if (!state.path || !obj) {
            els.dataTable.hidden = true;
            els.dataEmpty.textContent = '选择一张表查看数据';
            els.dataEmpty.hidden = false;
            els.tableMeta.textContent = '';
            els.pageInfo.textContent = '';
            els.btnInsertRow.disabled = true;
            els.btnExportCsv.disabled = true;
            return;
        }
        els.btnInsertRow.disabled = !isEditableTable();
        els.btnExportCsv.disabled = false;
        els.tableMeta.textContent = obj.name + (isEditableTable() ? '' : '（视图，只读）');
        return apiCall('rows', {
            table: obj.name,
            limit: state.limit,
            offset: state.offset,
            order: state.order || null,
            desc: state.desc,
            column: state.searchColumn || null,
            keyword: state.keyword || null
        }).then(function (data) {
            state.rowsData = data;
            renderTable(els.dataTable, data, {
                wrap: els.dataWrap, empty: els.dataEmpty,
                actions: isEditableTable(), orderColumn: state.order,
                desc: state.desc, offset: data.offset
            });
            renderSearchColumns(data.columns || []);
            var start = data.total ? data.offset + 1 : 0;
            var end = Math.min(data.total, data.offset + data.row_count);
            els.pageInfo.textContent = '第 ' + start + '-' + end + ' 条 / 共 ' + data.total +
                ' 条' + (data.truncated ? '（结果已截断）' : '');
            els.btnPrevPage.disabled = data.offset <= 0;
            els.btnNextPage.disabled = data.offset + data.row_count >= data.total;
            setStatus(obj.name + '：' + data.row_count + ' 行 · ' + data.columns.length + ' 列');
        }).catch(function (err) {
            toast(err.message, true);
            setStatus('加载数据失败');
        });
    }

    function renderSchemaView() {
        var schema = state.schema;
        els.selSchemaObject.innerHTML = '';
        if (!schema) { return; }
        var names = schema.tables.map(function (t) { return t.name; })
            .concat(schema.views.map(function (v) { return v.name; }));
        names.forEach(function (name) {
            var opt = document.createElement('option');
            opt.value = name;
            opt.textContent = name;
            els.selSchemaObject.appendChild(opt);
        });
        if (names.indexOf(state.table) >= 0) { els.selSchemaObject.value = state.table; }
        renderSchemaDetail(els.selSchemaObject.value);
    }

    function renderSchemaDetail(name) {
        var obj = currentObject(name);
        if (!obj || !state.schema) {
            els.sqColumnsTable.innerHTML = '';
            els.schemaSql.textContent = '选择对象查看 SQL';
            els.indexList.innerHTML = '';
            return;
        }
        var cols = obj.columns || [];
        var html = '<thead><tr><th>列名</th><th>类型</th><th>非空</th><th>默认值</th><th>主键</th></tr></thead><tbody>';
        cols.forEach(function (c) {
            html += '<tr><td>' + escapeHtml(c.name) + '</td><td>' + escapeHtml(c.type || '') +
                '</td><td>' + (c.notnull ? '是' : '否') + '</td><td>' +
                (c.default === null || c.default === undefined ? '<span class="sq-null">NULL</span>' : escapeHtml(c.default)) +
                '</td><td>' + (c.pk ? 'PK(' + c.pk + ')' : '') + '</td></tr>';
        });
        if (!cols.length) {
            html += '<tr><td colspan="5" class="sq-empty">视图无直接列定义</td></tr>';
        }
        html += '</tbody>';
        els.sqColumnsTable.innerHTML = html;
        els.schemaSql.textContent = obj.sql || '(无建表语句)';
        var indexes = state.schema.indexes.filter(function (idx) { return idx.table === obj.name; });
        els.indexList.innerHTML = indexes.length
            ? indexes.map(function (idx) {
                return '<div class="sq-index-item">' + (idx.unique ? 'UNIQUE ' : '') +
                    escapeHtml(idx.name) + ' (' + idx.columns.map(escapeHtml).join(', ') + ')</div>';
            }).join('')
            : '<span class="sq-meta">无索引</span>';
    }

    function loadSchema(options) {
        var opts = options || {};
        if (!state.path) { return Promise.resolve(null); }
        return apiCall('schema', { count_rows: true }).then(function (data) {
            state.schema = data;
            els.dbMeta.textContent = data.path + ' · ' +
                (data.size_bytes / 1024).toFixed(1) + ' KB · ' +
                data.tables.length + ' 表 / ' + data.views.length + ' 视图';
            var names = data.tables.concat(data.views).map(function (o) { return o.name; });
            if (opts.preferTable && names.indexOf(opts.preferTable) >= 0) {
                state.table = opts.preferTable;
            } else if (names.indexOf(state.table) < 0) {
                state.table = names.length ? names[0] : '';
            }
            renderObjectList();
            renderSchemaView();
            syncUrl();
            return data;
        }).then(function (data) {
            return Promise.all([renderRows(), data]);
        }).then(function (pair) {
            return pair[1];
        }).catch(function (err) {
            toast(err.message, true);
            setStatus('读取结构失败');
            return null;
        });
    }

    function openDatabase(path, options) {
        var opts = options || {};
        var clean = String(path || '').trim();
        if (!clean) { toast('请输入数据库文件路径', true); return Promise.resolve(); }
        return apiCall('schema', { path: clean, count_rows: false }).then(function (data) {
            state.path = data.path;
            state.table = opts.table || '';
            state.offset = 0;
            state.order = '';
            state.desc = false;
            state.searchColumn = '';
            state.keyword = '';
            els.inpPath.value = state.path;
            els.inpKeyword.value = '';
            syncUrl();
            syncDir(parentDir(state.path));
            return loadSchema({ preferTable: opts.table });
        }).catch(function (err) {
            toast(err.message, true);
        });
    }

    function chooseTable(name) {
        state.table = name;
        state.offset = 0;
        state.order = '';
        state.desc = false;
        state.searchColumn = '';
        state.keyword = '';
        els.inpKeyword.value = '';
        renderObjectList();
        renderSchemaView();
        syncUrl();
        renderRows();
    }

    function getKeySpec(tableObj, rowValues) {
        var cols = tableObj.columns || [];
        var pks = cols.filter(function (c) { return c.pk > 0; })
            .sort(function (a, b) { return a.pk - b.pk; });
        if (pks.length) {
            var keyValues = {};
            var ok = true;
            pks.forEach(function (c) {
                if (rowValues[c.name] === undefined) { ok = false; }
                keyValues[c.name] = rowValues[c.name];
            });
            return ok ? { keys: pks.map(function (c) { return c.name; }),
                key_values: keyValues } : null;
        }
        if (rowValues._rowid_ !== undefined) {
            return { keys: ['rowid'], key_values: { rowid: rowValues._rowid_ } };
        }
        return null;
    }

    function rowObjectFromArray(columns, values) {
        var obj = {};
        columns.forEach(function (col, i) { obj[col] = values[i]; });
        return obj;
    }

    function openRowDialog(mode, rowIndex) {
        var obj = currentObject();
        if (!obj || !isEditableTable()) { toast('请先选择一张可编辑的表', true); return; }
        var data = state.rowsData;
        var rowValues = mode === 'edit' && data ? rowObjectFromArray(data.columns, data.rows[rowIndex]) : {};
        var cols = obj.columns || [];
        var html = '<div class="sq-form-grid">';
        cols.forEach(function (c) {
            var isPk = c.pk > 0;
            var value = rowValues[c.name];
            var isNull = value === null || value === undefined;
            var display = isNull ? '' : formatCell(value);
            var longText = /TEXT|CLOB|JSON|BLOB/i.test(c.type || '') || display.length > 120;
            var disabled = (mode === 'edit' && isPk);
            var autoPk = (mode === 'insert' && isPk && /INT/i.test(c.type || ''));
            var input = longText
                ? '<textarea class="sq-sql-input" style="min-height:64px" rows="3" data-col="' +
                  escapeHtml(c.name) + '"' + (disabled ? ' disabled' : '') + '>' + escapeHtml(display) + '</textarea>'
                : '<input class="sq-input" type="text" data-col="' + escapeHtml(c.name) +
                  '" value="' + escapeHtml(display) + '"' + (disabled ? ' disabled' : '') + '>';
            html += '<label class="sq-field"><span>' + escapeHtml(c.name) +
                (c.type ? ' · ' + escapeHtml(c.type) : '') + (isPk ? ' · 主键' : '') + '</span>' +
                input +
                '<label class="sq-check"><input type="checkbox" data-null="' + escapeHtml(c.name) + '"' +
                (isNull && !autoPk ? ' checked' : '') + (disabled ? ' disabled' : '') + '> NULL' +
                (autoPk ? '（自增可留空）' : '') + '</label></label>';
        });
        html += '</div>';
        openModal(mode === 'edit' ? '编辑行 · ' + obj.name : '新增行 · ' + obj.name,
            html, '保存', function () {
                var values = {};
                var inputs = els.modalBody.querySelectorAll('[data-col]');
                for (var i = 0; i < inputs.length; i++) {
                    var input = inputs[i];
                    var col = input.getAttribute('data-col');
                    var nullBox = findByData(els.modalBody, 'data-null', col);
                    if (nullBox && nullBox.checked) {
                        values[col] = null;
                    } else {
                        values[col] = input.value;
                    }
                }
                if (mode === 'edit') {
                    var keySpec = getKeySpec(obj, rowValues);
                    if (!keySpec) { toast('未找到主键，无法定位该行', true); return; }
                    var payload = { table: obj.name, keys: keySpec.keys,
                        key_values: keySpec.key_values, values: {} };
                    Object.keys(values).forEach(function (k) {
                        if (keySpec.keys.indexOf(k) < 0) { payload.values[k] = values[k]; }
                    });
                    if (!Object.keys(payload.values).length) { toast('没有可更新的字段', true); return; }
                    return apiCall('update', payload).then(function () {
                        closeModal();
                        toast('已更新一行');
                        return Promise.all([loadSchema(), renderRows()]);
                    });
                }
                var insertValues = {};
                Object.keys(values).forEach(function (k) {
                    var colDef = cols.filter(function (c) { return c.name === k; })[0];
                    if (colDef && colDef.pk > 0 && values[k] === null && /INT/i.test(colDef.type || '')) {
                        return;
                    }
                    insertValues[k] = values[k];
                });
                return apiCall('insert', { table: obj.name, values: insertValues }).then(function () {
                    closeModal();
                    toast('已插入一行');
                    return Promise.all([loadSchema(), renderRows()]);
                });
            });
        // 勾选 NULL 时禁用对应输入框
        var boxes = els.modalBody.querySelectorAll('[data-null]');
        Array.prototype.forEach.call(boxes, function (box) {
            box.addEventListener('change', function () {
                var col = box.getAttribute('data-null');
                var input = findByData(els.modalBody, 'data-col', col);
                if (input) {
                    input.disabled = box.checked || (mode === 'edit' && getPk(obj, col));
                }
            });
            box.dispatchEvent(new Event('change'));
        });
    }

    function getPk(obj, colName) {
        return (obj.columns || []).some(function (c) { return c.name === colName && c.pk > 0; });
    }

    function deleteRow(rowIndex) {
        var obj = currentObject();
        var data = state.rowsData;
        if (!obj || !data || !isEditableTable()) { return; }
        var rowValues = rowObjectFromArray(data.columns, data.rows[rowIndex]);
        var keySpec = getKeySpec(obj, rowValues);
        if (!keySpec) { toast('未找到主键，无法定位该行', true); return; }
        var summary = keySpec.keys.map(function (k) {
            return escapeHtml(k) + ' = ' + escapeHtml(formatCell(keySpec.key_values[k]));
        }).join(', ');
        openConfirm('删除确认', '确定删除 <strong>' + escapeHtml(obj.name) +
            '</strong> 中满足 <code>' + summary + '</code> 的这一行吗？此操作不可撤销。',
            '删除', function () {
                return apiCall('delete', { table: obj.name, keys: keySpec.keys,
                    key_values: keySpec.key_values }).then(function () {
                    closeConfirm();
                    toast('已删除一行');
                    return Promise.all([loadSchema(), renderRows()]);
                });
            });
    }

    function openCreateDbDialog(dir) {
        var html = '<label class="sq-field"><span>新数据库文件路径（.db / .sqlite / .sqlite3）</span>' +
            '<input class="sq-input" id="inpNewDbPath" type="text" value="' +
            escapeHtml((dir || state.dir || '') + '\\new.db') + '"></label>';
        openModal('新建 SQLite 数据库', html, '创建', function () {
            var p = byId('inpNewDbPath').value.trim();
            if (!p) { toast('请输入路径', true); return; }
            return apiCall('create', { path: p }).then(function (data) {
                closeModal();
                toast('已创建数据库');
                return openDatabase(data.path);
            });
        });
    }

    function addColumnRow(def) {
        var item = def || {};
        var row = document.createElement('div');
        row.className = 'sq-form-row';
        row.innerHTML =
            '<input class="sq-input" data-name placeholder="列名">' +
            '<select class="sq-select" data-type>' +
            ['TEXT', 'INTEGER', 'REAL', 'BLOB', 'NUMERIC'].map(function (t) {
                return '<option value="' + t + '">' + t + '</option>';
            }).join('') +
            '</select>' +
            '<label class="sq-check"><input type="checkbox" data-pk> 主键</label>' +
            '<label class="sq-check"><input type="checkbox" data-nn> 非空</label>' +
            '<button class="sq-btn small danger" type="button" data-remove>✕</button>';
        row.querySelector('[data-name]').value = item.name || '';
        row.querySelector('[data-type]').value = item.type || 'TEXT';
        row.querySelector('[data-pk]').checked = !!item.pk;
        row.querySelector('[data-nn]').checked = !!item.notnull;
        row.querySelector('[data-remove]').addEventListener('click', function () { row.remove(); });
        els.modalBody.appendChild(row);
    }

    function openCreateTableDialog() {
        if (!state.path) { toast('请先打开数据库', true); return; }
        var html = '<label class="sq-field"><span>表名</span>' +
            '<input class="sq-input" id="inpNewTableName" type="text" placeholder="例如 users"></label>' +
            '<div><span class="sq-meta">列定义</span><div id="sqNewTableCols"></div>' +
            '<button class="sq-btn small" id="btnAddColDef" type="button">＋ 添加列</button></div>';
        openModal('新建表', html, '生成 SQL 并执行', function () {
            var name = byId('inpNewTableName').value.trim();
            var rows = els.modalBody.querySelectorAll('.sq-form-row');
            var colDefs = [];
            Array.prototype.forEach.call(rows, function (row) {
                var colName = row.querySelector('[data-name]').value.trim();
                if (!colName) { return; }
                colDefs.push({
                    name: colName,
                    type: row.querySelector('[data-type]').value,
                    pk: row.querySelector('[data-pk]').checked,
                    notnull: row.querySelector('[data-nn]').checked
                });
            });
            if (!name || !colDefs.length) { toast('请填写表名与至少一个列名', true); return; }
            var sql = buildCreateTableSql(name, colDefs);
            closeModal();
            switchTab('sql');
            els.inpSql.value = sql;
            runSql();
        });
        byId('btnAddColDef').addEventListener('click', function () { addColumnRow(); });
        addColumnRow({ name: 'id', type: 'INTEGER', pk: true });
        addColumnRow({ name: 'name', type: 'TEXT', notnull: true });
    }

    function runSqlNow() {
        var sql = els.inpSql.value.trim();
        if (!state.path) { toast('请先打开数据库', true); return; }
        apiCall('sql', { sql: sql }).then(function (data) {
            renderTable(els.sqlTable, data, { wrap: els.sqlWrap, empty: els.sqlEmpty });
            var bits = [data.readonly ? '只读' : '写入', '耗时 ' + data.elapsed_ms + ' ms'];
            if (!data.readonly) { bits.push('影响 ' + data.affected_rows + ' 行'); }
            if (data.truncated) { bits.push('结果已截断'); }
            els.sqlMeta.textContent = bits.join(' · ');
            setStatus('SQL 执行完成：' + bits.join(' · '));
            if (!data.readonly) {
                toast('SQL 执行成功');
                return Promise.all([loadSchema(), renderRows()]);
            }
            return null;
        }).catch(function (err) {
            els.sqlMeta.textContent = '执行失败：' + err.message;
            toast(err.message, true);
        });
    }

    function runSql() {
        var sql = els.inpSql.value.trim();
        if (!sql) { toast('请输入 SQL 语句', true); return; }
        if (!state.path) { toast('请先打开数据库', true); return; }
        if (isWriteSql(sql)) {
            openConfirm('确认执行写操作',
                '<p>该 SQL 将修改数据库 <strong>' + escapeHtml(state.path) + '</strong>：</p>' +
                '<pre class="sq-code">' + escapeHtml(sql) + '</pre>',
                '执行', function () {
                    closeConfirm();
                    runSqlNow();
                });
        } else {
            runSqlNow();
        }
    }

    function switchTab(tab) {
        var idx = ['data', 'schema', 'sql'].indexOf(tab);
        if (idx < 0 || !tabs) { return; }
        state.tab = tab;
        tabs.activate(idx);
        syncUrl();
    }

    function exportCsv() {
        var data = state.rowsData;
        if (!data || !data.columns) { toast('当前没有可导出的数据', true); return; }
        var csv = '\ufeff' + buildCsv(data.columns, data.rows);
        var blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
        var link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = (state.table || 'result') + '.csv';
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        setTimeout(function () { URL.revokeObjectURL(link.href); }, 1000);
    }

    function bindEvents() {
        els.btnOpen.addEventListener('click', function () { openDatabase(els.inpPath.value); });
        els.inpPath.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { openDatabase(els.inpPath.value); }
        });
        els.btnNewDb.addEventListener('click', function () { openCreateDbDialog(state.dir); });
        els.btnRefresh.addEventListener('click', function () {
            loadSchema().then(function () { toast('已刷新结构'); });
        });
        els.btnSearch.addEventListener('click', function () {
            state.searchColumn = els.selSearchCol.value;
            state.keyword = els.inpKeyword.value.trim();
            state.offset = 0;
            renderRows();
        });
        els.inpKeyword.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { els.btnSearch.click(); }
        });
        els.btnClearSearch.addEventListener('click', function () {
            state.searchColumn = '';
            state.keyword = '';
            state.offset = 0;
            els.selSearchCol.value = '';
            els.inpKeyword.value = '';
            renderRows();
        });
        els.btnInsertRow.addEventListener('click', function () { openRowDialog('insert', -1); });
        els.btnExportCsv.addEventListener('click', exportCsv);
        els.btnPrevPage.addEventListener('click', function () {
            state.offset = Math.max(0, state.offset - state.limit);
            renderRows();
        });
        els.btnNextPage.addEventListener('click', function () {
            state.offset += state.limit;
            renderRows();
        });
        els.selPageSize.addEventListener('change', function () {
            state.limit = parseInt(els.selPageSize.value, 10) || 50;
            state.offset = 0;
            renderRows();
        });

        els.objectList.addEventListener('click', function (e) {
            var target = e.target.closest('.sq-object');
            if (target) { chooseTable(target.getAttribute('data-name')); }
        });
        els.dataTable.addEventListener('click', function (e) {
            var th = e.target.closest('thead th[data-col]');
            if (th && state.rowsData) {
                var col = th.getAttribute('data-col');
                if (state.order === col) { state.desc = !state.desc; }
                else { state.order = col; state.desc = false; }
                state.offset = 0;
                renderRows();
                return;
            }
            var btn = e.target.closest('button[data-op]');
            if (btn) {
                var idx = parseInt(btn.getAttribute('data-row'), 10);
                if (btn.getAttribute('data-op') === 'edit') { openRowDialog('edit', idx); }
                else { deleteRow(idx); }
            }
        });
        els.selSchemaObject.addEventListener('change', function () {
            renderSchemaDetail(els.selSchemaObject.value);
        });
        els.btnCopySql.addEventListener('click', function () {
            var text = els.schemaSql.textContent || '';
            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(text).then(function () { toast('已复制 SQL'); });
            } else {
                toast('当前环境不支持剪贴板写入，请手动选择复制', true);
            }
        });

        els.btnSqlRun.addEventListener('click', runSql);
        els.inpSql.addEventListener('keydown', function (e) {
            if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { runSql(); }
        });
        els.btnSqlClear.addEventListener('click', function () { els.inpSql.value = ''; });
        els.btnSqlTables.addEventListener('click', function () {
            els.inpSql.value = "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name;";
        });
        els.btnSqlSchema.addEventListener('click', function () {
            var obj = currentObject();
            els.inpSql.value = obj ? 'PRAGMA table_info(' + quoteIdent(obj.name) + ');' : '';
        });
        els.btnSqlSelect.addEventListener('click', function () {
            var obj = currentObject();
            els.inpSql.value = obj ? 'SELECT * FROM ' + quoteIdent(obj.name) + ' LIMIT 50;' : '';
        });
        els.btnCreateTable.addEventListener('click', openCreateTableDialog);

        els.modalOk.addEventListener('click', function () {
            if (!modalSubmit) { return; }
            try {
                var result = modalSubmit();
                if (result && typeof result.catch === 'function') {
                    result.catch(function (err) { toast(err.message, true); });
                }
            } catch (err) {
                toast(err.message, true);
            }
        });
        els.btnModalClose.addEventListener('click', closeModal);
        els.btnModalCancel.addEventListener('click', closeModal);
        els.modal.addEventListener('click', function (e) {
            if (e.target === els.modal) { closeModal(); }
        });
        els.confirmOk.addEventListener('click', function () {
            if (!confirmCallback) { return; }
            var result = confirmCallback();
            if (result && typeof result.catch === 'function') {
                result.catch(function (err) { toast(err.message, true); });
            }
        });
        els.btnConfirmClose.addEventListener('click', closeConfirm);
        els.btnConfirmCancel.addEventListener('click', closeConfirm);
        els.confirm.addEventListener('click', function (e) {
            if (e.target === els.confirm) { closeConfirm(); }
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') { closeModal(); closeConfirm(); }
        });
    }

    function init() {
        els = {
            dbMeta: byId('sqDbMeta'), inpPath: byId('inpPath'),
            btnOpen: byId('btnOpen'), btnNewDb: byId('btnNewDb'),
            btnRefresh: byId('btnRefresh'), objectList: byId('sqObjectList'),
            objectMeta: byId('sqObjectMeta'), tableMeta: byId('sqTableMeta'),
            selSearchCol: byId('selSearchCol'), inpKeyword: byId('inpKeyword'),
            btnSearch: byId('btnSearch'), btnClearSearch: byId('btnClearSearch'),
            btnInsertRow: byId('btnInsertRow'), btnExportCsv: byId('btnExportCsv'),
            dataWrap: byId('sqDataWrap'), dataEmpty: byId('sqDataEmpty'),
            dataTable: byId('sqDataTable'), btnPrevPage: byId('btnPrevPage'),
            btnNextPage: byId('btnNextPage'), selPageSize: byId('selPageSize'),
            pageInfo: byId('sqPageInfo'), selSchemaObject: byId('selSchemaObject'),
            btnCopySql: byId('btnCopySql'), sqColumnsTable: byId('sqColumnsTable'),
            schemaSql: byId('sqSchemaSql'), indexList: byId('sqIndexList'),
            inpSql: byId('inpSql'), sqlMeta: byId('sqSqlMeta'),
            sqlWrap: byId('sqSqlWrap'), sqlTable: byId('sqSqlTable'),
            btnSqlRun: byId('btnSqlRun'), btnSqlClear: byId('btnSqlClear'),
            btnSqlTables: byId('btnSqlTables'), btnSqlSchema: byId('btnSqlSchema'),
            btnSqlSelect: byId('btnSqlSelect'), btnCreateTable: byId('btnCreateTable'),
            statusLeft: byId('sqStatusLeft'), toast: byId('sqToast'),
            modal: byId('sqModal'), modalTitle: byId('sqModalTitle'),
            modalBody: byId('sqModalBody'), modalOk: byId('btnModalOk'),
            btnModalClose: byId('btnModalClose'), btnModalCancel: byId('btnModalCancel'),
            confirm: byId('sqConfirm'), confirmTitle: byId('sqConfirmTitle'),
            confirmBody: byId('sqConfirmBody'), confirmOk: byId('btnConfirmOk'),
            btnConfirmClose: byId('btnConfirmClose'), btnConfirmCancel: byId('btnConfirmCancel'),
            sqlEmpty: null
        };
        els.sqlEmpty = els.sqlWrap.querySelector('.sq-empty');
        tabs = new global.Tabs(byId('sqTabs'), { animate: false });
        tabs.on('change', function (e) {
            var names = ['data', 'schema', 'sql'];
            state.tab = names[e.index] || 'data';
            syncUrl();
        });

        dirPanel = new global.DirPanel(byId('sqDirPanel'), {
            autoLoad: false,
            activePath: '',
            actions: [
                { id: 'newFile', icon: 'newFile', title: '新建 SQLite 数据库' },
                { id: 'up', icon: 'up', title: '上一级', builtin: true },
                { id: 'refresh', icon: 'refresh', title: '刷新', builtin: true }
            ],
            list: function (dir) {
                return global.DuckCgi.call({
                    script: 'sqlite_api.py', method: 'GET', query: { browse: dir || '' }
                });
            },
            emptyText: '该目录下没有 SQLite 数据库'
        });
        dirPanel.on('dir', function (e) { state.dir = e.dir; });
        dirPanel.on('open', function (e) { openDatabase(e.path); });
        dirPanel.on('newFile', function () { openCreateDbDialog(state.dir); });
        bindEvents();

        var initial = parseUrlState(window.location.search);
        state.tab = initial.tab;
        var idx = ['data', 'schema', 'sql'].indexOf(initial.tab);
        if (idx > 0) { tabs.activate(idx); }
        if (initial.path) {
            els.inpPath.value = initial.path;
            openDatabase(initial.path, { table: initial.table });
        } else {
            syncDir('');
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : global);
