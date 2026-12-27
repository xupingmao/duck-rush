/*
 * SVG 编辑器 Web 界面交互层
 * 依赖 js/svg-editor-core.js（纯逻辑核心）与 js/components/topbar.js
 */
(function (global) {
    'use strict';

    var C = global.SvgEditorCore;
    var NS = 'http://www.w3.org/2000/svg';
    var STORAGE_KEY = 'svg-editor:doc';
    var HANDLES = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];
    var TYPE_ICONS = { rect: '▭', ellipse: '◯', line: '╱', polyline: '〰', polygon: '⬠', text: 'T' };

    var state = {
        doc: null,
        selection: [],
        tool: 'select',
        zoom: 1,
        panX: 40,
        panY: 40,
        grid: true,
        snap: false,
        gridSize: 20,
        undo: [],
        redo: [],
        drag: null,
        polygonDraft: null,
        spaceDown: false,
        topbar: null,
        propBefore: null,
        saveTimer: null,
        toastTimer: null
    };

    var els = {};

    function byId(id) { return document.getElementById(id); }
    function esc(value) { return C.escapeXml(value); }

    function svgEl(tag, attrs) {
        var el = document.createElementNS(NS, tag);
        if (attrs) {
            Object.keys(attrs).forEach(function (k) {
                if (attrs[k] !== undefined && attrs[k] !== null) { el.setAttribute(k, String(attrs[k])); }
            });
        }
        return el;
    }

    function clear(node) {
        while (node.firstChild) { node.removeChild(node.firstChild); }
    }

    function getShape(id) {
        for (var i = 0; i < state.doc.shapes.length; i++) {
            if (state.doc.shapes[i].id === id) { return state.doc.shapes[i]; }
        }
        return null;
    }

    function selectedShapes() {
        return state.selection.map(getShape).filter(Boolean);
    }

    function nextId() {
        var used = {};
        state.doc.shapes.forEach(function (s) { used[s.id] = true; });
        var n = state.doc.shapes.length + 1;
        while (used['s' + n]) { n++; }
        return 's' + n;
    }

    function snapValue(value) {
        return state.snap ? Math.round(value / state.gridSize) * state.gridSize : C.round2(value);
    }

    function clientToDoc(clientX, clientY) {
        var rect = els.svg.getBoundingClientRect();
        var scaleX = state.doc.width / (rect.width || 1);
        var scaleY = state.doc.height / (rect.height || 1);
        return { x: (clientX - rect.left) * scaleX, y: (clientY - rect.top) * scaleY };
    }

    function selectionBounds() {
        var shapes = selectedShapes();
        if (!shapes.length) { return null; }
        var boxes = shapes.map(C.getShapeBounds);
        var minX = Math.min.apply(null, boxes.map(function (b) { return b.x; }));
        var minY = Math.min.apply(null, boxes.map(function (b) { return b.y; }));
        var maxX = Math.max.apply(null, boxes.map(function (b) { return b.x + b.w; }));
        var maxY = Math.max.apply(null, boxes.map(function (b) { return b.y + b.h; }));
        return { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
    }

    function snapshot() { return JSON.stringify(state.doc); }

    function pushUndo(before) {
        if (!before || before === snapshot()) { return; }
        state.undo.push(before);
        if (state.undo.length > C.LIMITS.MAX_HISTORY) { state.undo.shift(); }
        state.redo = [];
        updateUndoRedo();
        scheduleSave();
    }

    function commitMutation(fn) {
        var before = snapshot();
        fn();
        pushUndo(before);
        renderAll();
    }

    function undo() {
        if (!state.undo.length) { return; }
        state.redo.push(snapshot());
        state.doc = JSON.parse(state.undo.pop());
        state.selection = state.selection.filter(function (id) { return !!getShape(id); });
        renderAll();
    }

    function redo() {
        if (!state.redo.length) { return; }
        state.undo.push(snapshot());
        state.doc = JSON.parse(state.redo.pop());
        state.selection = state.selection.filter(function (id) { return !!getShape(id); });
        renderAll();
    }

    function updateUndoRedo() {
        els.btnUndo.disabled = state.undo.length === 0;
        els.btnRedo.disabled = state.redo.length === 0;
        var canEdit = state.selection.length > 0;
        els.btnDuplicate.disabled = !canEdit;
        els.btnDelete.disabled = !canEdit;
    }

    function scheduleSave() {
        clearTimeout(state.saveTimer);
        state.saveTimer = setTimeout(function () {
            try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state.doc)); } catch (e) {}
        }, 300);
    }

    function toast(message) {
        els.toast.textContent = message;
        els.toast.hidden = false;
        clearTimeout(state.toastTimer);
        state.toastTimer = setTimeout(function () { els.toast.hidden = true; }, 2600);
    }

    function syncUrl(templateName) {
        try {
            var url = new URL(window.location.href);
            url.searchParams.delete('template');
            url.searchParams.delete('w');
            url.searchParams.delete('h');
            if (templateName) { url.searchParams.set('template', templateName); }
            url.searchParams.set('w', String(state.doc.width));
            url.searchParams.set('h', String(state.doc.height));
            global.history.replaceState(null, '', url.toString());
        } catch (e) {}
    }

    function applyTransform() {
        els.canvasWrap.style.width = state.doc.width + 'px';
        els.canvasWrap.style.height = state.doc.height + 'px';
        els.canvasWrap.style.transform = 'translate(' + state.panX + 'px, ' + state.panY + 'px) scale(' + state.zoom + ')';
        els.zoomLabel.textContent = Math.round(state.zoom * 100) + '%';
    }

    function setZoom(next, pivotClientX, pivotClientY) {
        var oldZoom = state.zoom;
        var z = C.clamp(next, 0.1, 8);
        if (Math.abs(z - oldZoom) < 1e-6) { return; }
        if (pivotClientX !== undefined) {
            var rect = els.viewport.getBoundingClientRect();
            var px = pivotClientX - rect.left, py = pivotClientY - rect.top;
            var docX = (px - state.panX) / oldZoom;
            var docY = (py - state.panY) / oldZoom;
            state.panX = px - docX * z;
            state.panY = py - docY * z;
        }
        state.zoom = z;
        applyTransform();
        renderOverlay();
    }

    function fitToView() {
        var vw = els.viewport.clientWidth || 800;
        var vh = els.viewport.clientHeight || 600;
        var z = Math.min((vw - 72) / state.doc.width, (vh - 72) / state.doc.height, 2);
        state.zoom = C.clamp(z, 0.1, 3);
        state.panX = Math.round((vw - state.doc.width * state.zoom) / 2);
        state.panY = Math.round((vh - state.doc.height * state.zoom) / 2);
        applyTransform();
        renderOverlay();
    }

    function applyShapeAttrs(el, shape) {
        var s = C.normalizeShape(shape);
        el.setAttribute('data-id', s.id);
        if (s.dataName) { el.setAttribute('data-name', s.dataName); }
        if (s.locked) { el.setAttribute('data-locked', 'true'); }
        el.setAttribute('fill', s.fill);
        el.setAttribute('stroke', s.stroke);
        el.setAttribute('stroke-width', String(s.strokeWidth));
        if (s.fillOpacity !== 1) { el.setAttribute('fill-opacity', String(s.fillOpacity)); }
        if (s.strokeOpacity !== 1) { el.setAttribute('stroke-opacity', String(s.strokeOpacity)); }
        if (s.opacity !== 1) { el.setAttribute('opacity', String(s.opacity)); }
        if (!s.visible) { el.setAttribute('display', 'none'); }
        if (s.type === 'rect') {
            el.setAttribute('x', String(s.x)); el.setAttribute('y', String(s.y));
            el.setAttribute('width', String(s.width)); el.setAttribute('height', String(s.height));
            if (s.rx) { el.setAttribute('rx', String(s.rx)); }
        } else if (s.type === 'ellipse') {
            el.setAttribute('cx', String(s.x + s.width / 2));
            el.setAttribute('cy', String(s.y + s.height / 2));
            el.setAttribute('rx', String(s.width / 2));
            el.setAttribute('ry', String(s.height / 2));
        } else if (s.type === 'line') {
            el.setAttribute('x1', String(s.x1)); el.setAttribute('y1', String(s.y1));
            el.setAttribute('x2', String(s.x2)); el.setAttribute('y2', String(s.y2));
        } else if (s.type === 'polyline' || s.type === 'polygon') {
            el.setAttribute('points', s.points.map(function (p) { return p[0] + ',' + p[1]; }).join(' '));
        } else if (s.type === 'text') {
            el.setAttribute('x', String(s.x)); el.setAttribute('y', String(s.y));
            el.setAttribute('font-size', String(s.fontSize));
            el.setAttribute('font-family', s.fontFamily);
            el.setAttribute('font-weight', s.fontWeight);
            el.setAttribute('text-anchor', s.textAnchor);
            el.textContent = s.text;
        }
    }

    function renderCanvas() {
        var d = state.doc;
        els.svg.setAttribute('width', String(d.width));
        els.svg.setAttribute('height', String(d.height));
        els.svg.setAttribute('viewBox', '0 0 ' + d.width + ' ' + d.height);
        els.bgRect.setAttribute('width', String(d.width));
        els.bgRect.setAttribute('height', String(d.height));
        els.bgRect.setAttribute('fill', d.background && d.background !== 'transparent' && d.background !== 'none' ? d.background : 'none');
        els.gridRect.setAttribute('width', String(d.width));
        els.gridRect.setAttribute('height', String(d.height));
        els.gridRect.style.display = state.grid ? '' : 'none';

        clear(els.shapeLayer);
        d.shapes.forEach(function (shape) {
            var el = svgEl(shape.type);
            applyShapeAttrs(el, shape);
            els.shapeLayer.appendChild(el);
        });
        applyTransform();
        renderOverlay();
    }

    function handlePos(handle, b) {
        var mx = b.x + b.w / 2, my = b.y + b.h / 2;
        if (handle === 'nw') { return [b.x, b.y]; }
        if (handle === 'n') { return [mx, b.y]; }
        if (handle === 'ne') { return [b.x + b.w, b.y]; }
        if (handle === 'e') { return [b.x + b.w, my]; }
        if (handle === 'se') { return [b.x + b.w, b.y + b.h]; }
        if (handle === 's') { return [mx, b.y + b.h]; }
        if (handle === 'sw') { return [b.x, b.y + b.h]; }
        return [b.x, my];
    }

    function renderOverlay() {
        clear(els.overlayLayer);
        var sel = selectedShapes();
        sel.forEach(function (s) {
            var b = C.getShapeBounds(s);
            els.overlayLayer.appendChild(svgEl('rect', {
                x: b.x, y: b.y, width: b.w, height: b.h, fill: 'none',
                class: 'se-sel-outline', 'pointer-events': 'none'
            }));
        });
        var b = selectionBounds();
        if (b && state.tool === 'select' && !sel.every(function (s) { return s.locked; })) {
            var hs = 9 / state.zoom;
            HANDLES.forEach(function (h) {
                var p = handlePos(h, b);
                els.overlayLayer.appendChild(svgEl('rect', {
                    x: p[0] - hs / 2, y: p[1] - hs / 2, width: hs, height: hs,
                    class: 'se-handle', 'data-handle': h, rx: 1 / state.zoom
                }));
            });
        }

        var draft = state.drag && state.drag.mode === 'draw' ? state.drag.draft :
            (state.drag && state.drag.mode === 'marquee' ? {
                type: 'rect', x: state.drag.start.x, y: state.drag.start.y,
                width: state.drag.current.x - state.drag.start.x,
                height: state.drag.current.y - state.drag.start.y,
                fill: 'none', stroke: 'var(--se-overlay)', strokeWidth: 1 / state.zoom
            } : null);
        if (draft && draft.type) {
            var preview = svgEl(draft.type);
            applyShapeAttrs(preview, draft);
            preview.removeAttribute('data-id');
            preview.setAttribute('class', 'se-draft');
            preview.setAttribute('pointer-events', 'none');
            els.overlayLayer.appendChild(preview);
        }

        if (state.polygonDraft && state.polygonDraft.points.length) {
            var pts = state.polygonDraft.points;
            var poly = svgEl(pts.length > 1 ? 'polyline' : 'circle');
            if (pts.length > 1) {
                poly.setAttribute('points', pts.map(function (p) { return p[0] + ',' + p[1]; }).join(' '));
            } else {
                poly.setAttribute('cx', pts[0][0]); poly.setAttribute('cy', pts[0][1]);
                poly.setAttribute('r', 3 / state.zoom);
            }
            poly.setAttribute('class', 'se-draft');
            poly.setAttribute('pointer-events', 'none');
            els.overlayLayer.appendChild(poly);
            if (state.polygonDraft.hover) {
                var last = pts[pts.length - 1], hv = state.polygonDraft.hover;
                els.overlayLayer.appendChild(svgEl('line', {
                    x1: last[0], y1: last[1], x2: hv.x, y2: hv.y,
                    class: 'se-draft', 'pointer-events': 'none'
                }));
            }
        }
    }

    function renderLayers() {
        els.layerCount.textContent = String(state.doc.shapes.length);
        clear(els.layerList);
        if (!state.doc.shapes.length) {
            var empty = document.createElement('p');
            empty.className = 'se-layer-empty';
            empty.textContent = '暂无图形，选择上方工具开始绘制';
            els.layerList.appendChild(empty);
            return;
        }
        for (var i = state.doc.shapes.length - 1; i >= 0; i--) {
            (function (shape) {
                var row = document.createElement('div');
                row.className = 'se-layer-item' +
                    (state.selection.indexOf(shape.id) >= 0 ? ' selected' : '') +
                    (!shape.visible ? ' is-hidden' : '');
                row.setAttribute('data-id', shape.id);
                row.innerHTML = '<span class="se-layer-icon">' + (TYPE_ICONS[shape.type] || '◇') + '</span>' +
                    '<span class="se-layer-name">' + esc(shape.name) + '</span>' +
                    '<button type="button" class="se-layer-toggle" data-action="vis" title="' +
                    (shape.visible ? '隐藏' : '显示') + '">' + (shape.visible ? '👁' : '◌') + '</button>' +
                    '<button type="button" class="se-layer-toggle" data-action="lock" title="' +
                    (shape.locked ? '解锁' : '锁定') + '">' + (shape.locked ? '🔒' : '🔓') + '</button>';
                els.layerList.appendChild(row);
            })(state.doc.shapes[i]);
        }
    }

    function field(label, html) {
        return '<div class="se-field-row"><label>' + label + '</label>' + html + '</div>';
    }

    function numInput(key, value, min, max, step) {
        return '<input type="number" data-prop="' + key + '" value="' + C.round2(value) + '"' +
            (min !== undefined ? ' min="' + min + '"' : '') +
            (max !== undefined ? ' max="' + max + '"' : '') +
            ' step="' + (step || 1) + '">';
    }

    function colorRow(fillKey, strokeKey, shape) {
        var fill = shape.fill || 'none';
        var stroke = shape.stroke || 'none';
        return field('填充', '<input type="color" data-prop="' + fillKey + '" value="' +
            (/^#[0-9a-f]{6}$/i.test(fill) ? fill : '#4a90d9') + '">' +
            '<input type="text" data-prop="' + fillKey + '" value="' + esc(fill) + '">' +
            '<button type="button" data-act="nofill">无</button>') +
            field('描边', '<input type="color" data-prop="' + strokeKey + '" value="' +
                (/^#[0-9a-f]{6}$/i.test(stroke) ? stroke : '#2c3e50') + '">' +
                '<input type="text" data-prop="' + strokeKey + '" value="' + esc(stroke) + '">' +
                '<button type="button" data-act="nostroke">无</button>');
    }

    function renderProps() {
        var d = state.doc;
        if (document.activeElement !== els.docWidth) { els.docWidth.value = String(d.width); }
        if (document.activeElement !== els.docHeight) { els.docHeight.value = String(d.height); }
        var isTransparent = !d.background || d.background === 'transparent' || d.background === 'none';
        els.chkTransparent.checked = isTransparent;
        els.docBg.value = isTransparent ? '' : d.background;
        if (!isTransparent && /^#[0-9a-f]{6}$/i.test(d.background)) { els.docBgColor.value = d.background; }

        var shapes = selectedShapes();
        els.selBadge.textContent = shapes.length === 1 ? shapes[0].name :
            (shapes.length ? '已选 ' + shapes.length + ' 个' : '未选中');
        var html = '';
        if (shapes.length === 0) {
            html = '<p class="se-empty">点击画布或图层中的图形以编辑属性</p>';
        } else if (shapes.length > 1) {
            html = '<div class="se-prop-title">多选操作 <span>已选 ' + shapes.length + ' 个图形</span></div>' +
                field('', '<button type="button" data-act="duplicate">复制所选</button>' +
                    '<button type="button" data-act="delete">删除所选</button>') +
                field('', '<button type="button" data-act="lockall">全部锁定</button>' +
                    '<button type="button" data-act="unlockall">全部解锁</button>');
        } else {
            var s = C.normalizeShape(shapes[0]);
            html = '<div class="se-prop-title">' + (TYPE_ICONS[s.type] || '◇') + ' ' + esc(s.name) +
                ' <span>' + esc(s.type) + '</span></div>';
            html += field('名称', '<input type="text" data-prop="name" value="' + esc(s.name) + '">');
            html += field('状态', '<label class="se-check"><input type="checkbox" data-prop="visible"' +
                (s.visible ? ' checked' : '') + '> 可见</label>' +
                '<label class="se-check"><input type="checkbox" data-prop="locked"' +
                (s.locked ? ' checked' : '') + '> 锁定</label>');

            if (s.type === 'rect' || s.type === 'ellipse') {
                html += field('位置', numInput('x', s.x) + numInput('y', s.y));
                html += field('尺寸', numInput('width', s.width, 1) + numInput('height', s.height, 1));
                if (s.type === 'rect') { html += field('圆角', numInput('rx', s.rx, 0, Math.min(s.width, s.height) / 2)); }
            } else if (s.type === 'line') {
                html += field('起点', numInput('x1', s.x1) + numInput('y1', s.y1));
                html += field('终点', numInput('x2', s.x2) + numInput('y2', s.y2));
            } else if (s.type === 'polyline' || s.type === 'polygon') {
                html += '<div class="se-prop-title">顶点 <span>' + s.points.length + ' 个</span></div>' +
                    field('', '<button type="button" data-act="toggleclosed">' +
                        (s.closed ? '改为开放折线' : '闭合为多边形') + '</button>' +
                        '<button type="button" data-act="reversepoints">反转顺序</button>');
            } else if (s.type === 'text') {
                html += field('位置', numInput('x', s.x) + numInput('y', s.y));
                html += field('内容', '<textarea data-prop="text">' + esc(s.text) + '</textarea>');
                html += field('字号', numInput('fontSize', s.fontSize, 4, C.LIMITS.MAX_FONT));
                html += field('字体', '<select data-prop="fontFamily">' +
                    ['sans-serif', 'serif', 'monospace', 'Microsoft YaHei', 'SimHei', 'Arial'].map(function (f) {
                        return '<option value="' + f + '"' + (s.fontFamily === f ? ' selected' : '') + '>' + f + '</option>';
                    }).join('') + '</select>');
                html += field('样式', '<select data-prop="fontWeight">' +
                    '<option value="normal"' + (s.fontWeight === 'normal' ? ' selected' : '') + '>常规</option>' +
                    '<option value="bold"' + (s.fontWeight === 'bold' ? ' selected' : '') + '>加粗</option></select>' +
                    '<select data-prop="textAnchor">' +
                    '<option value="start"' + (s.textAnchor === 'start' ? ' selected' : '') + '>左对齐</option>' +
                    '<option value="middle"' + (s.textAnchor === 'middle' ? ' selected' : '') + '>居中</option>' +
                    '<option value="end"' + (s.textAnchor === 'end' ? ' selected' : '') + '>右对齐</option></select>');
            }
            html += colorRow('fill', 'stroke', s);
            html += field('线宽', numInput('strokeWidth', s.strokeWidth, 0, C.LIMITS.MAX_STROKE, 0.5));
            html += field('透明度', numInput('opacity', s.opacity, 0, 1, 0.1));
            html += field('填充透明', numInput('fillOpacity', s.fillOpacity, 0, 1, 0.1));
            html += field('描边透明', numInput('strokeOpacity', s.strokeOpacity, 0, 1, 0.1));
        }
        els.shapeProps.innerHTML = html;
    }

    function updateTopbar() {
        if (!state.topbar) { return; }
        state.topbar.setText('seDocInfo', state.doc.width + ' × ' + state.doc.height + ' · ' +
            state.doc.shapes.length + ' 个图形');
    }

    function renderAll() {
        renderCanvas();
        renderLayers();
        renderProps();
        updateTopbar();
        updateUndoRedo();
        els.statusSel.textContent = state.selection.length
            ? '已选中 ' + state.selection.length + ' 个图形 / 共 ' + state.doc.shapes.length + ' 个'
            : '共 ' + state.doc.shapes.length + ' 个图形';
        scheduleSave();
    }

    function setTool(tool) {
        state.tool = tool;
        finishPolygon();
        document.querySelectorAll('#toolGroup .se-tool').forEach(function (btn) {
            btn.classList.toggle('active', btn.getAttribute('data-tool') === tool);
        });
        els.svg.setAttribute('class', 'tool-' + tool);
        els.statusHint.textContent = tool === 'polygon'
            ? '逐点点击添加顶点，双击或 Enter 闭合，Esc 取消'
            : (tool === 'text' ? '点击画布添加文本，双击现有文本可编辑'
                : '滚轮缩放 · 空格/中键拖拽平移 · Ctrl+Z 撤销');
    }

    function selectShapes(ids) {
        state.selection = ids.filter(function (id) { return !!getShape(id); });
        renderLayers();
        renderProps();
        renderOverlay();
        updateUndoRedo();
    }

    function deleteSelection() {
        if (!state.selection.length) { return; }
        var ids = state.selection.slice();
        commitMutation(function () {
            state.doc.shapes = state.doc.shapes.filter(function (s) { return ids.indexOf(s.id) < 0; });
            state.selection = [];
        });
    }

    function duplicateSelection() {
        var shapes = selectedShapes();
        if (!shapes.length) { return; }
        commitMutation(function () {
            var added = [];
            shapes.forEach(function (s) {
                var copy = C.translateShape(s, 16, 16);
                copy.id = nextId();
                copy.name = s.name + ' 副本';
                copy.dataId = copy.id;
                copy.dataName = copy.name;
                state.doc.shapes.push(copy);
                added.push(copy.id);
            });
            state.selection = added;
        });
        toast('已复制 ' + addedCount(shapes.length) + ' 个图形');
    }

    function addedCount(n) { return n; }

    function reorderSelection(direction) {
        if (!state.selection.length) { return; }
        commitMutation(function () {
            var shapes = state.doc.shapes;
            var chosen = shapes.filter(function (s) { return state.selection.indexOf(s.id) >= 0; });
            var rest = shapes.filter(function (s) { return state.selection.indexOf(s.id) < 0; });
            if (direction === 'top') { state.doc.shapes = rest.concat(chosen); }
            else if (direction === 'bottom') { state.doc.shapes = chosen.concat(rest); }
            else if (direction === 'up') {
                var minChosen = Math.min.apply(null, chosen.map(function (c) { return shapes.indexOf(c); }));
                var insertUp = rest.findIndex(function (r) { return shapes.indexOf(r) > minChosen; });
                if (insertUp < 0) { insertUp = rest.length; }
                state.doc.shapes = rest.slice(0, insertUp).concat(chosen, rest.slice(insertUp));
            } else if (direction === 'down') {
                var maxChosen = Math.max.apply(null, chosen.map(function (c) { return shapes.indexOf(c); }));
                var after = rest.filter(function (r) { return shapes.indexOf(r) > maxChosen; });
                var before = rest.filter(function (r) { return shapes.indexOf(r) <= maxChosen; });
                state.doc.shapes = after.concat(chosen, before);
            }
        });
    }

    /* ---------- 弹窗 ---------- */
    function openModal(title, bodyHtml, buttons) {
        els.modalTitle.textContent = title;
        els.modalBody.innerHTML = bodyHtml;
        clear(els.modalFoot);
        function close() { els.modalMask.hidden = true; els.modalBody.innerHTML = ''; clear(els.modalFoot); }
        (buttons || []).forEach(function (cfg) {
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.textContent = cfg.label;
            if (cfg.primary) { btn.className = 'primary'; }
            btn.addEventListener('click', function () {
                if (!cfg.onClick || cfg.onClick(els.modalBody, close) !== false) { close(); }
            });
            els.modalFoot.appendChild(btn);
        });
        els.modalMask.hidden = false;
        var focusable = els.modalBody.querySelector('input, textarea, select');
        if (focusable) { focusable.focus(); }
    }

    function closeModal() {
        els.modalMask.hidden = true;
        els.modalBody.innerHTML = '';
        clear(els.modalFoot);
    }

    function openNewModal() {
        openModal('新建 / 加载模板',
            field('模板', '<select id="newTemplate">' +
                '<option value="welcome">欢迎示例（小黄鸭）</option>' +
                '<option value="blank">空白画布</option>' +
                '<option value="icon">图标示例</option>' +
                '<option value="flow">流程图示例</option></select>') +
            field('画布', '<input type="number" id="newWidth" min="16" max="10000" value="800">' +
                '<input type="number" id="newHeight" min="16" max="10000" value="600">'),
            [
                { label: '取消' },
                {
                    label: '创建', primary: true,
                    onClick: function (body) {
                        var tpl = body.querySelector('#newTemplate').value;
                        var w = C.clamp(body.querySelector('#newWidth').value, C.LIMITS.MIN_CANVAS, C.LIMITS.MAX_CANVAS);
                        var h = C.clamp(body.querySelector('#newHeight').value, C.LIMITS.MIN_CANVAS, C.LIMITS.MAX_CANVAS);
                        state.doc = C.loadTemplate(tpl);
                        state.doc.width = Math.round(w);
                        state.doc.height = Math.round(h);
                        state.selection = [];
                        state.undo = [];
                        state.redo = [];
                        syncUrl(tpl);
                        fitToView();
                        renderAll();
                        toast('已加载模板：' + tpl);
                    }
                }
            ]);
        var sel = byId('newTemplate');
        var widthInput = byId('newWidth'), heightInput = byId('newHeight');
        function syncSize() {
            var tpl = C.loadTemplate(sel.value);
            widthInput.value = String(tpl.width);
            heightInput.value = String(tpl.height);
        }
        sel.addEventListener('change', syncSize);
        syncSize();
    }

    function openSourceModal() {
        openModal('SVG 源码',
            '<textarea id="svgSourceText" spellcheck="false" aria-label="SVG 源码">' +
            esc(C.documentToSvg(state.doc)) + '</textarea>',
            [
                { label: '取消' },
                {
                    label: '复制源码',
                    onClick: function (body) {
                        var text = body.querySelector('#svgSourceText').value;
                        copyText(text);
                        return false;
                    }
                },
                {
                    label: '应用源码', primary: true,
                    onClick: function (body) {
                        try {
                            var parsed = C.parseSvgDocument(body.querySelector('#svgSourceText').value);
                            commitMutation(function () {
                                state.doc = parsed.doc;
                                state.selection = [];
                            });
                            syncUrl(null);
                            fitToView();
                            toast(parsed.skipped ? '已应用（忽略 ' + parsed.skipped + ' 个不支持的元素）' : 'SVG 源码已应用');
                        } catch (err) {
                            toast('解析失败：' + err.message);
                            return false;
                        }
                    }
                }
            ]);
    }

    function openPngModal() {
        openModal('导出 PNG',
            field('倍率', '<select id="pngScale"><option value="1">1× 原尺寸</option>' +
                '<option value="2" selected>2× 高清</option><option value="3">3× 超清</option></select>'),
            [{ label: '取消' }, {
                label: '导出', primary: true,
                onClick: function (body) {
                    exportPng(Number(body.querySelector('#pngScale').value) || 2);
                }
            }]);
    }

    function openTextModal(pos, existing) {
        var s = existing || { text: '文本', fontSize: 24, fontFamily: 'sans-serif', fontWeight: 'normal', textAnchor: 'start' };
        openModal(existing ? '编辑文本' : '添加文本',
            field('内容', '<textarea id="textContent" rows="3">' + esc(s.text) + '</textarea>') +
            field('字号', '<input type="number" id="textSize" min="4" max="400" value="' + s.fontSize + '">') +
            field('对齐', '<select id="textAlign">' +
                '<option value="start"' + (s.textAnchor === 'start' ? ' selected' : '') + '>左对齐</option>' +
                '<option value="middle"' + (s.textAnchor === 'middle' ? ' selected' : '') + '>居中</option>' +
                '<option value="end"' + (s.textAnchor === 'end' ? ' selected' : '') + '>右对齐</option></select>'),
            [{ label: '取消' }, {
                label: existing ? '保存' : '添加', primary: true,
                onClick: function (body) {
                    var text = body.querySelector('#textContent').value.slice(0, C.LIMITS.MAX_TEXT_LEN);
                    if (!text.trim()) { toast('请输入文本内容'); return false; }
                    var fontSize = C.clamp(body.querySelector('#textSize').value, 4, C.LIMITS.MAX_FONT);
                    var anchor = body.querySelector('#textAlign').value;
                    if (existing) {
                        commitMutation(function () {
                            Object.assign(existing, { text: text, fontSize: fontSize, textAnchor: anchor });
                        });
                    } else {
                        commitMutation(function () {
                            var shape = C.normalizeShape({
                                id: nextId(), name: '文本', type: 'text', x: snapValue(pos.x), y: snapValue(pos.y),
                                text: text, fontSize: fontSize, textAnchor: anchor,
                                fill: '#2c3e50', stroke: 'none'
                            });
                            state.doc.shapes.push(shape);
                            state.selection = [shape.id];
                        });
                        setTool('select');
                    }
                }
            }]);
    }

    function copyText(text) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(function () { toast('已复制到剪贴板'); },
                function () { fallbackCopy(text); });
        } else { fallbackCopy(text); }
    }

    function fallbackCopy(text) {
        var ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand('copy'); toast('已复制到剪贴板'); } catch (e) { toast('复制失败，请手动选择复制'); }
        ta.remove();
    }

    function downloadBlob(blob, filename) {
        var url = URL.createObjectURL(blob);
        var a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
    }

    function exportSvg() {
        var svgStr = C.documentToSvg(state.doc);
        if (C.byteLength(svgStr) > C.LIMITS.MAX_SVG_BYTES) {
            toast('SVG 超过 2MB 上限，无法导出');
            return;
        }
        downloadBlob(new Blob([svgStr], { type: 'image/svg+xml;charset=utf-8' }), 'drawing.svg');
        toast('SVG 已下载');
    }

    function exportPng(scale) {
        var svgStr = C.documentToSvg(state.doc);
        var url = URL.createObjectURL(new Blob([svgStr], { type: 'image/svg+xml;charset=utf-8' }));
        var img = new Image();
        img.onload = function () {
            try {
                var canvas = document.createElement('canvas');
                canvas.width = Math.round(state.doc.width * scale);
                canvas.height = Math.round(state.doc.height * scale);
                var ctx = canvas.getContext('2d');
                if (!ctx) { throw new Error('无法获取 Canvas 上下文'); }
                ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
                canvas.toBlob(function (blob) {
                    if (!blob) { toast('PNG 导出失败'); return; }
                    downloadBlob(blob, 'drawing.png');
                    toast('PNG 已下载（' + canvas.width + ' × ' + canvas.height + '）');
                }, 'image/png');
            } catch (err) {
                toast('PNG 导出失败：' + err.message);
            } finally {
                URL.revokeObjectURL(url);
            }
        };
        img.onerror = function () { URL.revokeObjectURL(url); toast('PNG 导出失败：SVG 渲染异常'); };
        img.src = url;
    }

    function importSvgText(text) {
        try {
            var result = C.parseSvgDocument(text);
            commitMutation(function () {
                state.doc = result.doc;
                state.selection = [];
            });
            syncUrl(null);
            fitToView();
            toast(result.skipped ? '已导入（忽略 ' + result.skipped + ' 个不支持的元素）' : 'SVG 已导入');
        } catch (err) {
            toast('导入失败：' + err.message);
        }
    }

    /* ---------- 指针交互 ---------- */
    function finishPolygon() {
        var draft = state.polygonDraft;
        state.polygonDraft = null;
        if (!draft || draft.points.length < 3) { renderOverlay(); return; }
        var before = snapshot();
        var shape = C.normalizeShape({
            id: nextId(), name: '多边形', type: 'polygon', points: draft.points, closed: true
        });
        state.doc.shapes.push(shape);
        state.selection = [shape.id];
        pushUndo(before);
        renderAll();
    }

    function onPointerDown(e) {
        if (!els.modalMask.hidden) { return; }
        if (e.button === 1 || state.spaceDown || state.tool === 'hand') {
            state.drag = { mode: 'pan', clientX: e.clientX, clientY: e.clientY, panX: state.panX, panY: state.panY };
            els.svg.classList.add('panning');
            els.svg.setPointerCapture(e.pointerId);
            e.preventDefault();
            return;
        }
        if (e.button !== 0) { return; }
        var pos = clientToDoc(e.clientX, e.clientY);
        var snapped = { x: snapValue(pos.x), y: snapValue(pos.y) };

        if (state.tool === 'text') {
            if (e.detail >= 2) { return; }
            openTextModal(snapped, null);
            return;
        }
        if (state.tool === 'polygon') {
            if (e.detail >= 2) { finishPolygon(); return; }
            if (!state.polygonDraft) { state.polygonDraft = { points: [], hover: null }; }
            var pts = state.polygonDraft.points;
            if (pts.length >= 3 && Math.hypot(pts[0][0] - snapped.x, pts[0][1] - snapped.y) < 10 / state.zoom) {
                finishPolygon();
                return;
            }
            if (pts.length < C.LIMITS.MAX_POINTS) { pts.push([snapped.x, snapped.y]); }
            state.polygonDraft.hover = snapped;
            renderOverlay();
            return;
        }

        if (state.tool === 'select') {
            var handle = e.target && e.target.getAttribute ? e.target.getAttribute('data-handle') : null;
            if (handle && selectionBounds()) {
                state.drag = {
                    mode: 'resize', handle: handle, before: snapshot(),
                    bounds: selectionBounds(), start: snapped,
                    originals: selectedShapes().map(function (s) { return Object.assign({}, s); })
                };
                els.svg.setPointerCapture(e.pointerId);
                e.preventDefault();
                return;
            }
            var shapeEl = e.target && e.target.closest ? e.target.closest('#shapeLayer [data-id]') : null;
            var hit = shapeEl ? getShape(shapeEl.getAttribute('data-id')) : null;
            // 描边/细线按容差补充命中检测
            if (!hit) {
                var tol = 5 / state.zoom;
                for (var i = state.doc.shapes.length - 1; i >= 0; i--) {
                    if (C.hitTestShape(state.doc.shapes[i], pos.x, pos.y, tol)) {
                        hit = state.doc.shapes[i];
                        break;
                    }
                }
            }
            if (hit) {
                if (e.shiftKey) {
                    var idx = state.selection.indexOf(hit.id);
                    var nextSel = state.selection.slice();
                    if (idx >= 0) { nextSel.splice(idx, 1); } else { nextSel.push(hit.id); }
                    selectShapes(nextSel);
                } else if (state.selection.indexOf(hit.id) < 0) {
                    selectShapes([hit.id]);
                }
                if (!hit.locked) {
                    state.drag = {
                        mode: 'move', before: snapshot(), start: snapped,
                        ids: state.selection.slice(),
                        originals: selectedShapes().map(function (s) { return Object.assign({}, s); })
                    };
                    els.svg.setPointerCapture(e.pointerId);
                }
            } else {
                if (!e.shiftKey) { selectShapes([]); }
                state.drag = { mode: 'marquee', start: snapped, current: snapped, additive: e.shiftKey };
                els.svg.setPointerCapture(e.pointerId);
            }
            e.preventDefault();
            return;
        }

        // 绘制类工具
        var draftShape = null;
        if (state.tool === 'rect' || state.tool === 'ellipse') {
            draftShape = C.normalizeShape({
                id: '__draft', type: state.tool, x: snapped.x, y: snapped.y, width: 1, height: 1
            });
        } else if (state.tool === 'line') {
            draftShape = C.normalizeShape({
                id: '__draft', type: 'line', x1: snapped.x, y1: snapped.y, x2: snapped.x, y2: snapped.y,
                fill: 'none'
            });
        } else if (state.tool === 'pen') {
            draftShape = C.normalizeShape({
                id: '__draft', type: 'polyline', points: [[snapped.x, snapped.y]], fill: 'none'
            });
        }
        if (!draftShape) { return; }
        state.drag = {
            mode: 'draw', before: snapshot(), start: snapped, draft: draftShape, final: false
        };
        els.svg.setPointerCapture(e.pointerId);
        e.preventDefault();
    }

    function onPointerMove(e) {
        var pos = clientToDoc(e.clientX, e.clientY);
        var snapped = { x: snapValue(pos.x), y: snapValue(pos.y) };
        els.statusPos.textContent = 'x: ' + C.round2(pos.x) + '  y: ' + C.round2(pos.y);
        if (state.polygonDraft) { state.polygonDraft.hover = snapped; }

        var drag = state.drag;
        if (!drag) { renderOverlay(); return; }
        if (drag.mode === 'pan') {
            state.panX = drag.panX + (e.clientX - drag.clientX);
            state.panY = drag.panY + (e.clientY - drag.clientY);
            applyTransform();
            return;
        }
        if (drag.mode === 'marquee') {
            drag.current = snapped;
            renderOverlay();
            return;
        }
        if (drag.mode === 'move') {
            var dx = snapped.x - drag.start.x, dy = snapped.y - drag.start.y;
            drag.originals.forEach(function (orig) {
                var target = getShape(orig.id);
                if (target) {
                    var moved = C.translateShape(orig, dx, dy);
                    Object.assign(target, moved);
                }
            });
            renderCanvas();
            return;
        }
        if (drag.mode === 'resize') {
            var b = drag.bounds;
            var left = b.x, top = b.y, right = b.x + b.w, bottom = b.y + b.h;
            var h = drag.handle;
            if (h.indexOf('w') >= 0) { left = Math.min(snapped.x, right - 2); }
            if (h.indexOf('e') >= 0) { right = Math.max(snapped.x, left + 2); }
            if (h.indexOf('n') >= 0) { top = Math.min(snapped.y, bottom - 2); }
            if (h.indexOf('s') >= 0) { bottom = Math.max(snapped.y, top + 2); }
            var next = { x: left, y: top, w: right - left, h: bottom - top };
            drag.originals.forEach(function (orig) {
                var target = getShape(orig.id);
                if (target) { Object.assign(target, C.transformShapeBounds(orig, b, next)); }
            });
            renderCanvas();
            return;
        }
        if (drag.mode === 'draw') {
            var d = drag.draft;
            if (d.type === 'rect' || d.type === 'ellipse') {
                var x2 = snapped.x, y2 = snapped.y;
                if (e.shiftKey) {
                    var side = Math.max(Math.abs(x2 - drag.start.x), Math.abs(y2 - drag.start.y));
                    x2 = drag.start.x + (x2 >= drag.start.x ? side : -side);
                    y2 = drag.start.y + (y2 >= drag.start.y ? side : -side);
                }
                var nb = C.normalizeBounds(drag.start.x, drag.start.y, x2, y2);
                d.x = nb.x; d.y = nb.y; d.width = nb.w; d.height = nb.h;
            } else if (d.type === 'line') {
                d.x2 = snapped.x; d.y2 = snapped.y;
                if (e.shiftKey) {
                    var ang = Math.atan2(d.y2 - d.y1, d.x2 - d.x1);
                    var len = Math.hypot(d.x2 - d.x1, d.y2 - d.y1);
                    var snapAng = Math.round(ang / (Math.PI / 4)) * (Math.PI / 4);
                    d.x2 = C.round2(d.x1 + Math.cos(snapAng) * len);
                    d.y2 = C.round2(d.y1 + Math.sin(snapAng) * len);
                }
            } else if (d.type === 'polyline') {
                var last = d.points[d.points.length - 1];
                if (Math.hypot(snapped.x - last[0], snapped.y - last[1]) >= 3 / state.zoom &&
                    d.points.length < C.LIMITS.MAX_POINTS) {
                    d.points.push([snapped.x, snapped.y]);
                }
            }
            renderOverlay();
        }
    }

    function onPointerUp(e) {
        var drag = state.drag;
        if (!drag) { return; }
        state.drag = null;
        els.svg.classList.remove('panning');
        if (els.svg.hasPointerCapture && els.svg.hasPointerCapture(e.pointerId)) {
            els.svg.releasePointerCapture(e.pointerId);
        }
        if (drag.mode === 'marquee') {
            var box = C.normalizeBounds(drag.start.x, drag.start.y, drag.current.x, drag.current.y);
            if (box.w > 2 || box.h > 2) {
                var hits = state.doc.shapes.filter(function (s) {
                    return C.boundsIntersect(C.getShapeBounds(s), box);
                }).map(function (s) { return s.id; });
                selectShapes(drag.additive ? state.selection.concat(hits) : hits);
            }
            renderOverlay();
            return;
        }
        if (drag.mode === 'draw') {
            var d = drag.draft;
            var tiny = false;
            if (d.type === 'rect' || d.type === 'ellipse') {
                if (d.width < 2 && d.height < 2) { d.x = drag.start.x; d.y = drag.start.y; d.width = 100; d.height = 80; }
                else if (d.width < 2) { d.width = 2; }
                else if (d.height < 2) { d.height = 2; }
            } else if (d.type === 'line') {
                if (Math.hypot(d.x2 - d.x1, d.y2 - d.y1) < 2) { d.x2 = d.x1 + 100; d.y2 = d.y1; }
            } else if (d.type === 'polyline') {
                tiny = d.points.length < 2;
            }
            if (!tiny && state.doc.shapes.length >= C.LIMITS.MAX_SHAPES) {
                toast('图形数量已达 ' + C.LIMITS.MAX_SHAPES + ' 上限');
            } else if (!tiny) {
                d.id = nextId();
                d.name = { rect: '矩形', ellipse: '椭圆', line: '直线', polyline: '画笔' }[d.type] || '图形';
                d.dataId = d.id;
                d.dataName = d.name;
                state.doc.shapes.push(C.normalizeShape(d));
                state.selection = [d.id];
                pushUndo(drag.before);
                setTool('select');
            }
        } else if (drag.mode === 'move' || drag.mode === 'resize') {
            pushUndo(drag.before);
        }
        renderAll();
    }

    function onDblClick(e) {
        if (state.tool !== 'select') { return; }
        var el = e.target && e.target.closest ? e.target.closest('#shapeLayer [data-id]') : null;
        if (!el) { return; }
        var shape = getShape(el.getAttribute('data-id'));
        if (shape && shape.type === 'text' && !shape.locked) { openTextModal(null, shape); }
    }

    function onWheel(e) {
        e.preventDefault();
        var factor = e.deltaY < 0 ? 1.12 : 1 / 1.12;
        setZoom(state.zoom * factor, e.clientX, e.clientY);
    }

    /* ---------- 属性/图层事件 ---------- */
    function updateShapeProp(key, rawValue) {
        var shapes = selectedShapes();
        if (shapes.length !== 1) { return; }
        var s = shapes[0];
        var numKeys = ['x', 'y', 'width', 'height', 'rx', 'x1', 'y1', 'x2', 'y2',
            'strokeWidth', 'opacity', 'fillOpacity', 'strokeOpacity', 'fontSize'];
        var value = numKeys.indexOf(key) >= 0 ? C.num(rawValue, s[key]) : rawValue;
        if (key === 'name') { value = String(value).slice(0, C.LIMITS.MAX_NAME_LEN); }
        if (key === 'text') { value = String(value).slice(0, C.LIMITS.MAX_TEXT_LEN); }
        if (key === 'width' || key === 'height') { value = Math.max(1, value); }
        if (key === 'opacity' || key === 'fillOpacity' || key === 'strokeOpacity') { value = C.clamp(value, 0, 1); }
        if (key === 'strokeWidth') { value = C.clamp(value, 0, C.LIMITS.MAX_STROKE); }
        if (key === 'fontSize') { value = C.clamp(value, 4, C.LIMITS.MAX_FONT); }
        Object.assign(s, C.normalizeShape(Object.assign({}, s, { [key]: value })));
        if (key === 'name') { s.dataName = value; }
        renderCanvas();
        renderLayers();
        updateTopbar();
    }

    function bindPropsEvents() {
        els.shapeProps.addEventListener('focusin', function (e) {
            if (e.target.hasAttribute && e.target.hasAttribute('data-prop')) {
                state.propBefore = snapshot();
            }
        });
        els.shapeProps.addEventListener('input', function (e) {
            var key = e.target.getAttribute && e.target.getAttribute('data-prop');
            if (!key || e.target.type === 'checkbox') { return; }
            if (!state.propBefore) { state.propBefore = snapshot(); }
            updateShapeProp(key, e.target.value);
        });
        els.shapeProps.addEventListener('change', function (e) {
            var key = e.target.getAttribute && e.target.getAttribute('data-prop');
            if (!key) { return; }
            if (e.target.type === 'checkbox') {
                var before = snapshot();
                updateShapeProp(key, e.target.checked);
                pushUndo(before);
                renderProps();
            } else {
                pushUndo(state.propBefore);
                state.propBefore = null;
            }
            renderAll();
        });
        els.shapeProps.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-act]');
            if (!btn) { return; }
            var act = btn.getAttribute('data-act');
            var shapes = selectedShapes();
            if (act === 'duplicate') { duplicateSelection(); return; }
            if (act === 'delete') { deleteSelection(); return; }
            if (act === 'lockall' || act === 'unlockall') {
                commitMutation(function () {
                    shapes.forEach(function (s) { s.locked = act === 'lockall'; });
                });
                return;
            }
            if (shapes.length !== 1) { return; }
            var s = shapes[0];
            if (act === 'nofill') { commitMutation(function () { s.fill = 'none'; }); }
            else if (act === 'nostroke') { commitMutation(function () { s.stroke = 'none'; }); }
            else if (act === 'toggleclosed') {
                commitMutation(function () {
                    s.type = s.closed ? 'polyline' : 'polygon';
                    s.closed = !s.closed;
                });
            } else if (act === 'reversepoints') {
                commitMutation(function () { s.points = s.points.slice().reverse(); });
            }
        });

        function updateDocSize() {
            var w = Math.round(C.clamp(els.docWidth.value, C.LIMITS.MIN_CANVAS, C.LIMITS.MAX_CANVAS));
            var h = Math.round(C.clamp(els.docHeight.value, C.LIMITS.MIN_CANVAS, C.LIMITS.MAX_CANVAS));
            if (w === state.doc.width && h === state.doc.height) { return; }
            commitMutation(function () { state.doc.width = w; state.doc.height = h; });
            syncUrl(null);
        }
        els.docWidth.addEventListener('change', updateDocSize);
        els.docHeight.addEventListener('change', updateDocSize);
        els.chkTransparent.addEventListener('change', function () {
            commitMutation(function () { state.doc.background = els.chkTransparent.checked ? 'transparent' : els.docBgColor.value; });
        });
        els.docBgColor.addEventListener('input', function () {
            els.docBg.value = els.docBgColor.value;
            els.chkTransparent.checked = false;
            state.doc.background = els.docBgColor.value;
            renderCanvas();
            scheduleSave();
        });
        els.docBgColor.addEventListener('change', function () {
            pushUndo(state.propBefore);
            state.propBefore = null;
            renderAll();
        });
        els.docBgColor.addEventListener('focus', function () { state.propBefore = snapshot(); });
        els.docBg.addEventListener('change', function () {
            var val = els.docBg.value.trim() || 'transparent';
            commitMutation(function () { state.doc.background = val; });
        });
    }

    function bindLayerEvents() {
        els.layerList.addEventListener('click', function (e) {
            var row = e.target.closest('.se-layer-item');
            if (!row) { return; }
            var id = row.getAttribute('data-id');
            var btn = e.target.closest('[data-action]');
            if (btn) {
                var action = btn.getAttribute('data-action');
                var shape = getShape(id);
                if (!shape) { return; }
                commitMutation(function () {
                    if (action === 'vis') { shape.visible = !shape.visible; }
                    if (action === 'lock') { shape.locked = !shape.locked; }
                });
                return;
            }
            if (e.shiftKey) {
                var next = state.selection.slice();
                var idx = next.indexOf(id);
                if (idx >= 0) { next.splice(idx, 1); } else { next.push(id); }
                selectShapes(next);
            } else {
                selectShapes([id]);
            }
        });
    }

    function isEditingTarget(target) {
        if (!target) { return false; }
        var tag = (target.tagName || '').toLowerCase();
        return tag === 'input' || tag === 'textarea' || tag === 'select' || target.isContentEditable;
    }

    function onKeyDown(e) {
        if (!els.modalMask.hidden) {
            if (e.key === 'Escape') { closeModal(); }
            return;
        }
        if (e.key === ' ' && !isEditingTarget(e.target)) {
            state.spaceDown = true;
            els.svg.classList.add('tool-hand');
            e.preventDefault();
            return;
        }
        if (isEditingTarget(e.target)) { return; }
        var mod = e.ctrlKey || e.metaKey;
        var key = e.key.toLowerCase();
        if (mod && key === 'z') { e.preventDefault(); if (e.shiftKey) { redo(); } else { undo(); } return; }
        if (mod && key === 'y') { e.preventDefault(); redo(); return; }
        if (mod && key === 'd') { e.preventDefault(); duplicateSelection(); return; }
        if (mod && key === 'a') {
            e.preventDefault();
            selectShapes(state.doc.shapes.map(function (s) { return s.id; }));
            return;
        }
        if (mod && key === 's') { e.preventDefault(); exportSvg(); return; }
        if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); deleteSelection(); return; }
        if (e.key === 'Escape') {
            if (state.polygonDraft) { state.polygonDraft = null; renderOverlay(); }
            else { selectShapes([]); }
            return;
        }
        if (e.key === 'Enter' && state.polygonDraft) { finishPolygon(); return; }
        if (e.key.startsWith('Arrow') && state.selection.length) {
            e.preventDefault();
            var step = e.shiftKey ? 10 : 1;
            var dx = e.key === 'ArrowLeft' ? -step : (e.key === 'ArrowRight' ? step : 0);
            var dy = e.key === 'ArrowUp' ? -step : (e.key === 'ArrowDown' ? step : 0);
            var ids = state.selection.slice();
            commitMutation(function () {
                ids.forEach(function (id) {
                    var s = getShape(id);
                    if (s && !s.locked) { Object.assign(s, C.translateShape(s, dx, dy)); }
                });
            });
            return;
        }
        var toolKeys = { v: 'select', r: 'rect', e: 'ellipse', l: 'line', p: 'pen', g: 'polygon', t: 'text', h: 'hand' };
        if (!mod && toolKeys[key]) { setTool(toolKeys[key]); return; }
        if (e.key === '+' || e.key === '=') { setZoom(state.zoom * 1.2); }
        else if (e.key === '-') { setZoom(state.zoom / 1.2); }
        else if (e.key === '0') { fitToView(); }
    }

    function onKeyUp(e) {
        if (e.key === ' ') {
            state.spaceDown = false;
            if (state.tool !== 'hand') { els.svg.classList.remove('tool-hand'); }
        }
    }

    function initTheme() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        if (state.topbar) { state.topbar.setText('btnTheme', current === 'dark' ? '☀️ 浅色' : '🌙 深色'); }
        els.btnTheme.textContent = current === 'dark' ? '☀️ 浅色' : '🌙 深色';
    }

    function wireTopbar() {
        var mounted = document.querySelector('[data-topbar]');
        state.topbar = mounted && mounted._topbarInstance ? mounted._topbarInstance : global.Topbar.create(mounted, {});
        state.topbar.on('action', function (e) {
            if (e.id === 'btnTheme') {
                var next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
                document.documentElement.setAttribute('data-theme', next);
                try { localStorage.setItem('shell_theme', next); } catch (err) {}
                initTheme();
            } else if (e.id === 'btnNew') { openNewModal(); }
            else if (e.id === 'btnOpen') { els.fileInput.click(); }
            else if (e.id === 'btnSource') { openSourceModal(); }
            else if (e.id === 'btnExportPng') { openPngModal(); }
            else if (e.id === 'btnDownload') { exportSvg(); }
        });
        els.btnTheme = state.topbar.getButton('btnTheme');
        initTheme();
    }

    function loadInitialDocument() {
        var params = new URLSearchParams(window.location.search);
        var tpl = params.get('template');
        var loaded = false;
        if (tpl && C.TEMPLATES[tpl]) {
            state.doc = C.loadTemplate(tpl);
            loaded = true;
        } else {
            try {
                var saved = localStorage.getItem(STORAGE_KEY);
                if (saved) {
                    var parsed = C.parseSvgDocument(saved);
                    state.doc = parsed.doc;
                    loaded = true;
                }
            } catch (e) {}
            if (!loaded) { state.doc = C.loadTemplate('welcome'); }
        }
        var w = params.get('w'), h = params.get('h');
        if (w || h) {
            state.doc.width = Math.round(C.clamp(w || state.doc.width, C.LIMITS.MIN_CANVAS, C.LIMITS.MAX_CANVAS));
            state.doc.height = Math.round(C.clamp(h || state.doc.height, C.LIMITS.MIN_CANVAS, C.LIMITS.MAX_CANVAS));
        }
        if (tpl) { syncUrl(tpl); }
    }

    function init() {
        if (global.top === global.self) { document.body.classList.add('standalone'); }
        els = {
            svg: byId('svgCanvas'), canvasWrap: byId('canvasWrap'), viewport: byId('viewport'),
            bgRect: byId('bgRect'), gridRect: byId('gridRect'),
            shapeLayer: byId('shapeLayer'), overlayLayer: byId('overlayLayer'),
            layerList: byId('layerList'), layerCount: byId('layerCount'),
            shapeProps: byId('shapeProps'), selBadge: byId('selBadge'),
            docWidth: byId('docWidth'), docHeight: byId('docHeight'),
            docBg: byId('docBg'), docBgColor: byId('docBgColor'), chkTransparent: byId('chkTransparent'),
            zoomLabel: byId('zoomLabel'), statusPos: byId('statusPos'),
            statusSel: byId('statusSel'), statusHint: byId('statusHint'),
            btnUndo: byId('btnUndo'), btnRedo: byId('btnRedo'),
            btnZoomIn: byId('btnZoomIn'), btnZoomOut: byId('btnZoomOut'), btnZoomFit: byId('btnZoomFit'),
            btnDuplicate: byId('btnDuplicate'), btnDelete: byId('btnDelete'),
            chkGrid: byId('chkGrid'), chkSnap: byId('chkSnap'),
            fileInput: byId('fileInput'), modalMask: byId('modalMask'),
            modalTitle: byId('modalTitle'), modalBody: byId('modalBody'), modalFoot: byId('modalFoot'),
            modalClose: byId('modalClose'), toast: byId('toast')
        };

        loadInitialDocument();
        wireTopbar();

        document.querySelectorAll('#toolGroup .se-tool').forEach(function (btn) {
            btn.addEventListener('click', function () { setTool(btn.getAttribute('data-tool')); });
        });
        els.btnUndo.addEventListener('click', undo);
        els.btnRedo.addEventListener('click', redo);
        els.btnZoomIn.addEventListener('click', function () { setZoom(state.zoom * 1.2); });
        els.btnZoomOut.addEventListener('click', function () { setZoom(state.zoom / 1.2); });
        els.btnZoomFit.addEventListener('click', fitToView);
        els.zoomLabel.addEventListener('click', function () { setZoom(1); });
        els.btnDuplicate.addEventListener('click', duplicateSelection);
        els.btnDelete.addEventListener('click', deleteSelection);
        els.chkGrid.addEventListener('change', function () { state.grid = els.chkGrid.checked; renderCanvas(); });
        els.chkSnap.addEventListener('change', function () { state.snap = els.chkSnap.checked; });

        byId('btnLayerUp').addEventListener('click', function () { reorderSelection('up'); });
        byId('btnLayerDown').addEventListener('click', function () { reorderSelection('down'); });
        byId('btnLayerTop').addEventListener('click', function () { reorderSelection('top'); });
        byId('btnLayerBottom').addEventListener('click', function () { reorderSelection('bottom'); });

        els.modalClose.addEventListener('click', closeModal);
        els.modalMask.addEventListener('click', function (e) { if (e.target === els.modalMask) { closeModal(); } });
        els.fileInput.addEventListener('change', function () {
            var file = els.fileInput.files && els.fileInput.files[0];
            if (!file) { return; }
            if (file.size > C.LIMITS.MAX_SVG_BYTES) {
                toast('文件超过 2MB 上限');
            } else {
                var reader = new FileReader();
                reader.onload = function () { importSvgText(String(reader.result || '')); };
                reader.onerror = function () { toast('文件读取失败'); };
                reader.readAsText(file, 'utf-8');
            }
            els.fileInput.value = '';
        });

        els.svg.addEventListener('pointerdown', onPointerDown);
        els.svg.addEventListener('pointermove', onPointerMove);
        els.svg.addEventListener('pointerup', onPointerUp);
        els.svg.addEventListener('pointercancel', onPointerUp);
        els.svg.addEventListener('dblclick', onDblClick);
        els.svg.addEventListener('wheel', onWheel, { passive: false });

        els.viewport.addEventListener('dragover', function (e) { e.preventDefault(); });
        els.viewport.addEventListener('drop', function (e) {
            e.preventDefault();
            var file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
            if (!file) { return; }
            if (file.size > C.LIMITS.MAX_SVG_BYTES) { toast('文件超过 2MB 上限'); return; }
            var reader = new FileReader();
            reader.onload = function () { importSvgText(String(reader.result || '')); };
            reader.readAsText(file, 'utf-8');
        });

        bindPropsEvents();
        bindLayerEvents();
        document.addEventListener('keydown', onKeyDown);
        document.addEventListener('keyup', onKeyUp);

        setTool('select');
        fitToView();
        renderAll();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
