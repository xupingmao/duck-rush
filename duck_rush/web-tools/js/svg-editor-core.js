/*
 * SVG 编辑器纯逻辑核心（不依赖 DOM / Canvas，可在 Node 中直接单测）
 *
 * 负责：文档模型、SVG 序列化与解析、几何包围盒/平移/缩放/命中检测、
 * 限额夹逼与内置模板。渲染与交互由 js/svg-editor.js 实现。
 */
(function (global) {
    'use strict';

    // 与项目「资源限额与保护」基线一致，集中定义并夹逼所有可配置上限
    var LIMITS = {
        MAX_SVG_BYTES: 2 * 1024 * 1024, // 2MB 导入/源码上限
        MAX_SHAPES: 2000,               // 单文档最多图形数
        MAX_POINTS: 1000,               // 单个折线/多边形最多顶点数
        MIN_CANVAS: 16,
        MAX_CANVAS: 10000,
        MIN_SIZE: 1,
        MAX_STROKE: 200,
        MAX_FONT: 400,
        MAX_TEXT_LEN: 2000,
        MAX_NAME_LEN: 120,
        MAX_HISTORY: 80
    };

    var SHAPE_LABELS = {
        rect: '矩形',
        ellipse: '椭圆',
        line: '直线',
        polyline: '折线',
        polygon: '多边形',
        text: '文本'
    };

    var DEFAULT_STYLE = {
        fill: '#4a90d9',
        stroke: '#2c3e50',
        strokeWidth: 2,
        fillOpacity: 1,
        strokeOpacity: 1,
        opacity: 1
    };

    function clamp(value, min, max) {
        var n = Number(value);
        if (!isFinite(n)) { return min; }
        return Math.min(max, Math.max(min, n));
    }

    function num(value, fallback) {
        if (value === null || value === undefined || value === '') { return fallback; }
        var n = parseFloat(String(value).replace(/px$/i, '').trim());
        return isFinite(n) ? n : fallback;
    }

    function round2(value) {
        var n = Number(value);
        return isFinite(n) ? Math.round(n * 100) / 100 : 0;
    }

    function escapeXml(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&apos;');
    }

    function decodeXml(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&apos;/g, "'").replace(/&quot;/g, '"')
            .replace(/&lt;/g, '<').replace(/&gt;/g, '>')
            .replace(/&#x([0-9a-f]+);/gi, function (_, hex) {
                var cp = parseInt(hex, 16);
                return isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : '';
            })
            .replace(/&#(\d+);/g, function (_, dec) {
                var cp = parseInt(dec, 10);
                return isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : '';
            })
            .replace(/&amp;/g, '&');
    }

    function safeName(value, fallback) {
        var text = String(value === null || value === undefined ? '' : value).trim();
        if (!text) { return fallback; }
        return text.slice(0, LIMITS.MAX_NAME_LEN);
    }

    function safeColor(value, fallback) {
        var text = String(value === null || value === undefined ? '' : value).trim();
        if (!text) { return fallback; }
        // 仅接受常见颜色字面量，避免注入非法 CSS/URL
        if (/^(#[0-9a-f]{3,8}|none|transparent|[a-z]{3,20}|rgba?\([0-9.,%\s]+\)|hsla?\([0-9.,%\s]+\))$/i.test(text)) {
            return text.slice(0, 60);
        }
        return fallback;
    }

    function attrsToObject(raw) {
        var result = {};
        var re = /([a-zA-Z_:][\w:.-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')/g;
        var match;
        while ((match = re.exec(raw)) !== null) {
            result[match[1].toLowerCase()] = decodeXml(match[2] !== undefined ? match[2] : match[3]);
        }
        if (result.style) {
            result.style.split(';').forEach(function (part) {
                var idx = part.indexOf(':');
                if (idx > 0) {
                    result[part.slice(0, idx).trim().toLowerCase()] = part.slice(idx + 1).trim();
                }
            });
        }
        return result;
    }

    function normalizeShape(shape) {
        var s = Object.assign({}, DEFAULT_STYLE, shape || {});
        s.id = safeName(s.id, 's' + Math.random().toString(36).slice(2, 8));
        s.name = safeName(s.name, SHAPE_LABELS[s.type] || '图形');
        s.type = SHAPE_LABELS[s.type] ? s.type : 'rect';
        s.visible = s.visible !== false;
        s.locked = !!s.locked;
        s.fill = safeColor(s.fill, DEFAULT_STYLE.fill);
        s.stroke = safeColor(s.stroke, DEFAULT_STYLE.stroke);
        s.strokeWidth = clamp(s.strokeWidth, 0, LIMITS.MAX_STROKE);
        s.fillOpacity = clamp(s.fillOpacity, 0, 1);
        s.strokeOpacity = clamp(s.strokeOpacity, 0, 1);
        s.opacity = clamp(s.opacity, 0, 1);
        if (s.type === 'rect' || s.type === 'ellipse') {
            s.x = round2(num(s.x, 0));
            s.y = round2(num(s.y, 0));
            s.width = round2(Math.max(LIMITS.MIN_SIZE, num(s.width, 100)));
            s.height = round2(Math.max(LIMITS.MIN_SIZE, num(s.height, 80)));
            if (s.type === 'rect') { s.rx = round2(clamp(num(s.rx, 0), 0, Math.min(s.width, s.height) / 2)); }
        } else if (s.type === 'line') {
            s.x1 = round2(num(s.x1, 0));
            s.y1 = round2(num(s.y1, 0));
            s.x2 = round2(num(s.x2, 100));
            s.y2 = round2(num(s.y2, 100));
        } else if (s.type === 'polyline' || s.type === 'polygon') {
            var pts = Array.isArray(s.points) ? s.points : [];
            s.points = pts.slice(0, LIMITS.MAX_POINTS).map(function (p) {
                return [round2(num(p && p[0], 0)), round2(num(p && p[1], 0))];
            });
            if (s.points.length < 2) { s.points = [[0, 0], [10, 10]]; }
            s.closed = s.type === 'polygon' || !!s.closed;
        } else if (s.type === 'text') {
            s.x = round2(num(s.x, 0));
            s.y = round2(num(s.y, 40));
            s.text = String(s.text === undefined ? '' : s.text).slice(0, LIMITS.MAX_TEXT_LEN);
            s.fontSize = round2(clamp(num(s.fontSize, 24), 4, LIMITS.MAX_FONT));
            s.fontFamily = safeName(s.fontFamily, 'sans-serif');
            s.fontWeight = safeName(s.fontWeight, 'normal');
            s.textAnchor = ['start', 'middle', 'end'].indexOf(s.textAnchor) >= 0 ? s.textAnchor : 'start';
        }
        return s;
    }

    function createDocument(opts) {
        var o = opts || {};
        return {
            width: Math.round(clamp(num(o.width, 800), LIMITS.MIN_CANVAS, LIMITS.MAX_CANVAS)),
            height: Math.round(clamp(num(o.height, 600), LIMITS.MIN_CANVAS, LIMITS.MAX_CANVAS)),
            background: safeColor(o.background, '#ffffff'),
            shapes: []
        };
    }

    function formatNum(value) {
        return String(round2(value));
    }

    function commonAttrs(shape) {
        var parts = [];
        if (shape.fill !== DEFAULT_STYLE.fill || shape.type === 'text') { parts.push('fill="' + escapeXml(shape.fill) + '"'); }
        if (shape.stroke !== DEFAULT_STYLE.stroke) { parts.push('stroke="' + escapeXml(shape.stroke) + '"'); }
        if (shape.strokeWidth !== DEFAULT_STYLE.strokeWidth) { parts.push('stroke-width="' + formatNum(shape.strokeWidth) + '"'); }
        if (shape.fillOpacity !== 1) { parts.push('fill-opacity="' + formatNum(shape.fillOpacity) + '"'); }
        if (shape.strokeOpacity !== 1) { parts.push('stroke-opacity="' + formatNum(shape.strokeOpacity) + '"'); }
        if (shape.opacity !== 1) { parts.push('opacity="' + formatNum(shape.opacity) + '"'); }
        if (!shape.visible) { parts.push('display="none"'); }
        if (shape.dataId) { parts.push('data-id="' + escapeXml(shape.dataId) + '"'); }
        if (shape.dataName) { parts.push('data-name="' + escapeXml(shape.dataName) + '"'); }
        return parts;
    }

    function shapeToSvg(shape) {
        var s = normalizeShape(shape);
        var attrs = [];
        var tag = s.type;
        if (s.type === 'rect') {
            attrs.push('x="' + formatNum(s.x) + '"', 'y="' + formatNum(s.y) + '"',
                'width="' + formatNum(s.width) + '"', 'height="' + formatNum(s.height) + '"');
            if (s.rx) { attrs.push('rx="' + formatNum(s.rx) + '"'); }
        } else if (s.type === 'ellipse') {
            attrs.push('cx="' + formatNum(s.x + s.width / 2) + '"',
                'cy="' + formatNum(s.y + s.height / 2) + '"',
                'rx="' + formatNum(s.width / 2) + '"', 'ry="' + formatNum(s.height / 2) + '"');
        } else if (s.type === 'line') {
            attrs.push('x1="' + formatNum(s.x1) + '"', 'y1="' + formatNum(s.y1) + '"',
                'x2="' + formatNum(s.x2) + '"', 'y2="' + formatNum(s.y2) + '"');
        } else if (s.type === 'polyline' || s.type === 'polygon') {
            attrs.push('points="' + s.points.map(function (p) {
                return formatNum(p[0]) + ',' + formatNum(p[1]);
            }).join(' ') + '"');
        } else if (s.type === 'text') {
            attrs.push('x="' + formatNum(s.x) + '"', 'y="' + formatNum(s.y) + '"');
            if (s.fontSize !== 24) { attrs.push('font-size="' + formatNum(s.fontSize) + '"'); }
            if (s.fontFamily !== 'sans-serif') { attrs.push('font-family="' + escapeXml(s.fontFamily) + '"'); }
            if (s.fontWeight !== 'normal') { attrs.push('font-weight="' + escapeXml(s.fontWeight) + '"'); }
            if (s.textAnchor !== 'start') { attrs.push('text-anchor="' + s.textAnchor + '"'); }
        }
        var all = attrs.concat(commonAttrs(s));
        var open = '<' + tag + ' ' + all.join(' ');
        if (s.type === 'text') {
            return open + '>' + escapeXml(s.text) + '</text>';
        }
        return open + '/>';
    }

    /** 将文档序列化为标准 SVG 字符串。 */
    function documentToSvg(doc, options) {
        var d = doc || createDocument();
        var opts = options || {};
        var width = Math.round(clamp(num(d.width, 800), LIMITS.MIN_CANVAS, LIMITS.MAX_CANVAS));
        var height = Math.round(clamp(num(d.height, 600), LIMITS.MIN_CANVAS, LIMITS.MAX_CANVAS));
        var lines = [
            '<svg xmlns="http://www.w3.org/2000/svg" width="' + width + '" height="' + height +
                '" viewBox="0 0 ' + width + ' ' + height + '">'
        ];
        var bg = safeColor(d.background, 'transparent');
        if (bg && bg !== 'transparent' && bg !== 'none') {
            lines.push('  <rect data-bg="1" x="0" y="0" width="' + width + '" height="' + height +
                '" fill="' + escapeXml(bg) + '"/>');
        }
        (d.shapes || []).slice(0, LIMITS.MAX_SHAPES).forEach(function (shape) {
            lines.push('  ' + shapeToSvg(shape));
        });
        lines.push('</svg>');
        return opts.pretty === false ? lines.join('') : lines.join('\n');
    }

    function byteLength(text) {
        if (typeof TextEncoder !== 'undefined') {
            return new TextEncoder().encode(String(text)).length;
        }
        return String(text).length;
    }

    function pointsFromString(raw) {
        var tokens = String(raw || '').match(/-?\d*\.?\d+(?:e[-+]?\d+)?/gi) || [];
        var pts = [];
        for (var i = 0; i + 1 < tokens.length && pts.length < LIMITS.MAX_POINTS; i += 2) {
            pts.push([round2(num(tokens[i], 0)), round2(num(tokens[i + 1], 0))]);
        }
        return pts;
    }

    function shapeFromAttrs(tag, rawAttrs, textContent, state) {
        var a = attrsToObject(rawAttrs);
        var base = {
            id: safeName(a['data-id'] || a.id, 's' + (++state.seq)),
            name: safeName(a['data-name'], tag === 'circle' ? '圆形' : (SHAPE_LABELS[tag] || '图形')),
            fill: a.fill,
            stroke: a.stroke,
            strokeWidth: num(a['stroke-width'], DEFAULT_STYLE.strokeWidth),
            fillOpacity: num(a['fill-opacity'], 1),
            strokeOpacity: num(a['stroke-opacity'], 1),
            opacity: num(a.opacity, 1),
            visible: a.display !== 'none' && a.visibility !== 'hidden'
        };
        var s;
        if (tag === 'rect') {
            s = Object.assign(base, {
                type: 'rect',
                x: num(a.x, 0), y: num(a.y, 0),
                width: num(a.width, 100), height: num(a.height, 100),
                rx: num(a.rx, 0)
            });
        } else if (tag === 'circle') {
            var r = Math.max(LIMITS.MIN_SIZE, num(a.r, 40));
            var cx = num(a.cx, 0), cy = num(a.cy, 0);
            s = Object.assign(base, { type: 'ellipse', x: cx - r, y: cy - r, width: 2 * r, height: 2 * r });
        } else if (tag === 'ellipse') {
            var rx = Math.max(LIMITS.MIN_SIZE, num(a.rx, 50));
            var ry = Math.max(LIMITS.MIN_SIZE, num(a.ry, 40));
            s = Object.assign(base, {
                type: 'ellipse', x: num(a.cx, 0) - rx, y: num(a.cy, 0) - ry, width: 2 * rx, height: 2 * ry
            });
        } else if (tag === 'line') {
            s = Object.assign(base, {
                type: 'line', x1: num(a.x1, 0), y1: num(a.y1, 0), x2: num(a.x2, 100), y2: num(a.y2, 100)
            });
        } else if (tag === 'polyline' || tag === 'polygon') {
            s = Object.assign(base, {
                type: tag, points: pointsFromString(a.points), closed: tag === 'polygon'
            });
            s.fill = a.fill === undefined ? (tag === 'polygon' ? DEFAULT_STYLE.fill : 'none') : a.fill;
        } else if (tag === 'text') {
            s = Object.assign(base, {
                type: 'text', x: num(a.x, 0), y: num(a.y, 40),
                text: decodeXml(textContent || ''),
                fontSize: num(a['font-size'], 24),
                fontFamily: safeName(a['font-family'], 'sans-serif'),
                fontWeight: safeName(a['font-weight'], 'normal'),
                textAnchor: a['text-anchor'] || 'start'
            });
            s.fill = a.fill === undefined ? '#2c3e50' : a.fill;
            s.stroke = a.stroke === undefined ? 'none' : a.stroke;
        } else {
            return null;
        }
        return normalizeShape(s);
    }

    /**
     * 解析 SVG 文本为文档模型（轻量词法解析，不加载外部实体，纯前端/Node 通用）。
     * 仅支持 rect / circle / ellipse / line / polyline / polygon / text，其余元素忽略。
     */
    function parseSvgDocument(source) {
        var text = String(source === null || source === undefined ? '' : source);
        if (byteLength(text) > LIMITS.MAX_SVG_BYTES) {
            throw new Error('SVG 超过 ' + Math.round(LIMITS.MAX_SVG_BYTES / 1024 / 1024) + 'MB 上限');
        }
        text = text.replace(/<\?[\s\S]*?\?>/g, '')
            .replace(/<!DOCTYPE[\s\S]*?>/gi, '')
            .replace(/<!--[\s\S]*?-->/g, '')
            .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, '$1')
            .replace(/<(defs|style|metadata|title|desc|script)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, '');

        var state = { seq: 0, background: 'transparent', skipped: 0, inRoot: false };
        var doc = createDocument();
        var tagRe = /<\s*(\/?)\s*([a-zA-Z][\w:.-]*)([^>]*?)(\/?)>/g;
        var match;
        var lower;

        while ((match = tagRe.exec(text)) !== null) {
            lower = match[2].toLowerCase();
            if (lower === 'svg' && !match[1]) {
                var root = attrsToObject(match[3]);
                var vb = String(root.viewbox || '').trim().split(/[\s,]+/).map(Number);
                if (vb.length === 4 && isFinite(vb[2]) && isFinite(vb[3]) && vb[2] > 0 && vb[3] > 0) {
                    doc.width = Math.round(clamp(vb[2], LIMITS.MIN_CANVAS, LIMITS.MAX_CANVAS));
                    doc.height = Math.round(clamp(vb[3], LIMITS.MIN_CANVAS, LIMITS.MAX_CANVAS));
                } else {
                    doc.width = Math.round(clamp(num(root.width, doc.width), LIMITS.MIN_CANVAS, LIMITS.MAX_CANVAS));
                    doc.height = Math.round(clamp(num(root.height, doc.height), LIMITS.MIN_CANVAS, LIMITS.MAX_CANVAS));
                }
                if (root['background-color']) {
                    state.background = safeColor(root['background-color'], 'transparent');
                }
                if (root.style) {
                    var bgMatch = root.style.match(/background(?:-color)?\s*:\s*([^;]+)/i);
                    if (bgMatch) { state.background = safeColor(bgMatch[1], 'transparent'); }
                }
                state.inRoot = true;
                continue;
            }
            if (lower === 'svg' && match[1]) { state.inRoot = false; continue; }
            if (!state.inRoot || match[1]) { continue; }

            var selfClosing = !!match[4];
            var innerText = '';
            if (lower === 'text' && !selfClosing) {
                var closeRe = /<\/text\s*>/gi;
                closeRe.lastIndex = tagRe.lastIndex;
                var close = closeRe.exec(text);
                if (close) {
                    innerText = text.slice(tagRe.lastIndex, close.index);
                    tagRe.lastIndex = close.index + close[0].length;
                }
            }
            var attrs = attrsToObject(match[3]);
            if (lower === 'rect' && attrs['data-bg']) {
                state.background = safeColor(attrs.fill, state.background);
                continue;
            }
            if (doc.shapes.length >= LIMITS.MAX_SHAPES) { state.skipped++; continue; }
            var shape = shapeFromAttrs(lower, match[3], innerText, state);
            if (shape) {
                shape.dataId = attrs['data-id'] || attrs.id || undefined;
                shape.dataName = attrs['data-name'] || undefined;
                doc.shapes.push(shape);
            } else if (['path', 'use', 'image', 'foreignobject', 'g'].indexOf(lower) < 0) {
                state.skipped++;
            }
        }

        if (!/<svg\b/i.test(text)) {
            throw new Error('未找到有效的 <svg> 根元素');
        }
        doc.background = state.background;
        return { doc: doc, skipped: state.skipped };
    }

    /** 计算图形的轴对齐包围盒（统一为 x, y, w, h）。 */
    function getShapeBounds(shape) {
        if (!shape) { return { x: 0, y: 0, w: 0, h: 0 }; }
        var s = normalizeShape(shape);
        if (s.type === 'line') {
            return normalizeBounds(s.x1, s.y1, s.x2, s.y2);
        }
        if (s.type === 'polyline' || s.type === 'polygon') {
            var xs = s.points.map(function (p) { return p[0]; });
            var ys = s.points.map(function (p) { return p[1]; });
            return normalizeBounds(Math.min.apply(null, xs), Math.min.apply(null, ys),
                Math.max.apply(null, xs), Math.max.apply(null, ys));
        }
        if (s.type === 'text') {
            var width = 0;
            for (var i = 0; i < s.text.length; i++) {
                width += s.text.charCodeAt(i) > 255 ? s.fontSize : s.fontSize * 0.58;
            }
            var anchorShift = s.textAnchor === 'middle' ? -width / 2 : (s.textAnchor === 'end' ? -width : 0);
            return { x: s.x + anchorShift, y: s.y - s.fontSize, w: Math.max(s.fontSize, width), h: s.fontSize * 1.35 };
        }
        return normalizeBounds(s.x, s.y, s.x + s.width, s.y + s.height);
    }

    function normalizeBounds(x1, y1, x2, y2) {
        return {
            x: Math.min(x1, x2), y: Math.min(y1, y2),
            w: Math.abs(x2 - x1), h: Math.abs(y2 - y1)
        };
    }

    function boundsIntersect(a, b) {
        return a.x <= b.x + b.w && a.x + a.w >= b.x && a.y <= b.y + b.h && a.y + a.h >= b.y;
    }

    function translateShape(shape, dx, dy) {
        var s = Object.assign({}, normalizeShape(shape));
        if (s.type === 'line') {
            s.x1 = round2(s.x1 + dx); s.y1 = round2(s.y1 + dy);
            s.x2 = round2(s.x2 + dx); s.y2 = round2(s.y2 + dy);
        } else if (s.type === 'polyline' || s.type === 'polygon') {
            s.points = s.points.map(function (p) { return [round2(p[0] + dx), round2(p[1] + dy)]; });
        } else {
            s.x = round2(s.x + dx);
            s.y = round2(s.y + dy);
        }
        return s;
    }

    /** 将图形从 from 包围盒等比映射到 to 包围盒，用于拖拽手柄缩放。 */
    function transformShapeBounds(shape, from, to) {
        var s = Object.assign({}, normalizeShape(shape));
        var sx = from.w > 1e-6 ? to.w / from.w : 1;
        var sy = from.h > 1e-6 ? to.h / from.h : 1;
        var mapX = function (x) { return round2(to.x + (x - from.x) * sx); };
        var mapY = function (y) { return round2(to.y + (y - from.y) * sy); };
        if (s.type === 'line') {
            s.x1 = mapX(s.x1); s.y1 = mapY(s.y1);
            s.x2 = mapX(s.x2); s.y2 = mapY(s.y2);
        } else if (s.type === 'polyline' || s.type === 'polygon') {
            s.points = s.points.map(function (p) { return [mapX(p[0]), mapY(p[1])]; });
        } else {
            var b = getShapeBounds(s);
            s.x = mapX(b.x);
            s.y = mapY(b.y);
            if (s.type === 'text') {
                s.fontSize = round2(clamp(s.fontSize * Math.min(sx, sy), 4, LIMITS.MAX_FONT));
            } else {
                s.width = round2(Math.max(LIMITS.MIN_SIZE, b.w * sx));
                s.height = round2(Math.max(LIMITS.MIN_SIZE, b.h * sy));
                if (s.type === 'rect') { s.rx = round2(clamp(s.rx * Math.min(sx, sy), 0, Math.min(s.width, s.height) / 2)); }
            }
        }
        return s;
    }

    function distanceToSegment(px, py, x1, y1, x2, y2) {
        var dx = x2 - x1, dy = y2 - y1;
        var len2 = dx * dx + dy * dy;
        if (len2 < 1e-9) { return Math.hypot(px - x1, py - y1); }
        var t = clamp(((px - x1) * dx + (py - y1) * dy) / len2, 0, 1);
        return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
    }

    function pointInPolygon(px, py, points) {
        var inside = false;
        for (var i = 0, j = points.length - 1; i < points.length; j = i++) {
            var xi = points[i][0], yi = points[i][1];
            var xj = points[j][0], yj = points[j][1];
            if ((yi > py) !== (yj > py) && px < (xj - xi) * (py - yi) / (yj - yi) + xi) {
                inside = !inside;
            }
        }
        return inside;
    }

    /** 判断点是否命中图形；tolerance 为屏幕容差换算到用户坐标后的数值。 */
    function hitTestShape(shape, px, py, tolerance) {
        if (!shape || shape.visible === false || shape.locked) { return false; }
        var tol = Math.max(1, num(tolerance, 4));
        var s = normalizeShape(shape);
        var hasFill = s.fill && s.fill !== 'none' && s.fill !== 'transparent' && s.fillOpacity > 0;
        var b = getShapeBounds(s);
        if (s.type === 'rect') {
            if (s.rx > 0) {
                var rx = Math.min(s.rx, s.width / 2), ry = Math.min(s.rx, s.height / 2);
                var cx = s.x + s.width / 2, cy = s.y + s.height / 2;
                var qx = Math.abs(px - cx) - (s.width / 2 - rx);
                var qy = Math.abs(py - cy) - (s.height / 2 - ry);
                if (qx <= 0 || qy <= 0) {
                    if (hasFill && qx <= tol && qy <= tol) { return true; }
                    if (s.stroke && s.stroke !== 'none' &&
                        (Math.abs(qx) <= tol + s.strokeWidth / 2 || Math.abs(qy) <= tol + s.strokeWidth / 2)) {
                        return true;
                    }
                } else {
                    var cornerDist = Math.hypot(qx, qy);
                    if (hasFill && cornerDist <= rx - tol) { return true; }
                    if (s.stroke && s.stroke !== 'none' &&
                        Math.abs(cornerDist - rx) <= tol + s.strokeWidth / 2) { return true; }
                }
                return false;
            }
            if (hasFill && px >= b.x - tol && px <= b.x + b.w + tol && py >= b.y - tol && py <= b.y + b.h + tol) {
                return true;
            }
            if (s.stroke && s.stroke !== 'none') {
                var edge = Math.min(
                    distanceToSegment(px, py, b.x, b.y, b.x + b.w, b.y),
                    distanceToSegment(px, py, b.x + b.w, b.y, b.x + b.w, b.y + b.h),
                    distanceToSegment(px, py, b.x + b.w, b.y + b.h, b.x, b.y + b.h),
                    distanceToSegment(px, py, b.x, b.y + b.h, b.x, b.y)
                );
                return edge <= tol + s.strokeWidth / 2;
            }
            return false;
        }
        if (s.type === 'ellipse') {
            var ecx = b.x + b.w / 2, ecy = b.y + b.h / 2;
            var erx = Math.max(1, b.w / 2), ery = Math.max(1, b.h / 2);
            var d = Math.hypot((px - ecx) / erx, (py - ecy) / ery);
            if (hasFill && d <= 1 + tol / Math.min(erx, ery)) { return true; }
            return s.stroke !== 'none' && Math.abs(d - 1) <= (tol + s.strokeWidth / 2) / Math.min(erx, ery);
        }
        if (s.type === 'line') {
            return distanceToSegment(px, py, s.x1, s.y1, s.x2, s.y2) <= tol + s.strokeWidth / 2;
        }
        if (s.type === 'polyline' || s.type === 'polygon') {
            if (hasFill && s.closed && pointInPolygon(px, py, s.points)) { return true; }
            var count = s.points.length - 1 + (s.closed ? 1 : 0);
            for (var i = 0; i < count; i++) {
                var p1 = s.points[i], p2 = s.points[(i + 1) % s.points.length];
                if (distanceToSegment(px, py, p1[0], p1[1], p2[0], p2[1]) <= tol + s.strokeWidth / 2) {
                    return true;
                }
            }
            return false;
        }
        if (s.type === 'text') {
            return px >= b.x - tol && px <= b.x + b.w + tol && py >= b.y - tol && py <= b.y + b.h + tol;
        }
        return false;
    }

    /** 内置模板：blank / welcome / icon / flow。 */
    var TEMPLATES = {
        blank: function () { return createDocument(); },
        welcome: function () {
            var doc = createDocument({ width: 800, height: 520, background: '#f7f9ff' });
            doc.shapes = [
                normalizeShape({ id: 's1', name: '背景圆', type: 'ellipse', x: 250, y: 70, width: 300, height: 300,
                    fill: '#e8f0ff', stroke: 'none', dataId: 's1', dataName: '背景圆' }),
                normalizeShape({ id: 's2', name: '身体', type: 'ellipse', x: 300, y: 140, width: 200, height: 180,
                    fill: '#ffd84d', stroke: '#2c3e50', strokeWidth: 4, dataId: 's2', dataName: '身体' }),
                normalizeShape({ id: 's3', name: '左眼', type: 'ellipse', x: 345, y: 190, width: 26, height: 32,
                    fill: '#2c3e50', stroke: 'none', dataId: 's3', dataName: '左眼' }),
                normalizeShape({ id: 's4', name: '右眼', type: 'ellipse', x: 430, y: 190, width: 26, height: 32,
                    fill: '#2c3e50', stroke: 'none', dataId: 's4', dataName: '右眼' }),
                normalizeShape({ id: 's5', name: '嘴巴', type: 'polygon', closed: true,
                    points: [[370, 240], [430, 240], [400, 275]],
                    fill: '#ff8a3d', stroke: '#2c3e50', strokeWidth: 3, dataId: 's5', dataName: '嘴巴' }),
                normalizeShape({ id: 's6', name: '标题', type: 'text', x: 400, y: 430, text: '冲鸭 · SVG 编辑器',
                    fontSize: 36, fontWeight: 'bold', textAnchor: 'middle', fill: '#4a4fd9', stroke: 'none',
                    dataId: 's6', dataName: '标题' }),
                normalizeShape({ id: 's7', name: '副标题', type: 'text', x: 400, y: 475,
                    text: '点击图形可编辑属性，拖拽手柄调整大小', fontSize: 16, textAnchor: 'middle',
                    fill: '#5b6472', stroke: 'none', dataId: 's7', dataName: '副标题' })
            ];
            return doc;
        },
        icon: function () {
            var doc = createDocument({ width: 256, height: 256, background: 'transparent' });
            doc.shapes = [
                normalizeShape({ id: 's1', name: '底板', type: 'rect', x: 16, y: 16, width: 224, height: 224, rx: 48,
                    fill: '#6d4bff', stroke: 'none', dataId: 's1', dataName: '底板' }),
                normalizeShape({ id: 's2', name: '闪电', type: 'polygon', closed: true,
                    points: [[142, 48], [82, 138], [126, 138], [110, 208], [176, 112], [132, 112]],
                    fill: '#ffd84d', stroke: '#ffffff', strokeWidth: 4, dataId: 's2', dataName: '闪电' })
            ];
            return doc;
        },
        flow: function () {
            var doc = createDocument({ width: 800, height: 400, background: '#ffffff' });
            var boxes = [
                { id: 's1', name: '开始', x: 60, y: 150, fill: '#dbeafe' },
                { id: 's2', name: '处理', x: 300, y: 150, fill: '#e0f2fe' },
                { id: 's3', name: '完成', x: 540, y: 150, fill: '#dcfce7' }
            ];
            boxes.forEach(function (b) {
                doc.shapes.push(normalizeShape({ id: b.id, name: b.name, type: 'rect', x: b.x, y: b.y,
                    width: 180, height: 90, rx: 12, fill: b.fill, stroke: '#334155', strokeWidth: 2,
                    dataId: b.id, dataName: b.name }));
                doc.shapes.push(normalizeShape({ id: b.id + 't', name: b.name + '文字', type: 'text',
                    x: b.x + 90, y: b.y + 56, text: b.name, fontSize: 22, fontWeight: 'bold',
                    textAnchor: 'middle', fill: '#1e293b', stroke: 'none' }));
            });
            doc.shapes.push(normalizeShape({ id: 'a1', name: '箭头 1', type: 'line', x1: 245, y1: 195, x2: 292, y2: 195,
                fill: 'none', stroke: '#64748b', strokeWidth: 3 }));
            doc.shapes.push(normalizeShape({ id: 'a2', name: '箭头 2', type: 'line', x1: 485, y1: 195, x2: 532, y2: 195,
                fill: 'none', stroke: '#64748b', strokeWidth: 3 }));
            return doc;
        }
    };

    function loadTemplate(name) {
        var fn = TEMPLATES[name] || TEMPLATES.welcome;
        return fn();
    }

    var api = {
        LIMITS: LIMITS,
        SHAPE_LABELS: SHAPE_LABELS,
        DEFAULT_STYLE: DEFAULT_STYLE,
        TEMPLATES: TEMPLATES,
        clamp: clamp,
        num: num,
        round2: round2,
        escapeXml: escapeXml,
        decodeXml: decodeXml,
        byteLength: byteLength,
        normalizeShape: normalizeShape,
        createDocument: createDocument,
        shapeToSvg: shapeToSvg,
        documentToSvg: documentToSvg,
        parseSvgDocument: parseSvgDocument,
        normalizeBounds: normalizeBounds,
        boundsIntersect: boundsIntersect,
        getShapeBounds: getShapeBounds,
        translateShape: translateShape,
        transformShapeBounds: transformShapeBounds,
        distanceToSegment: distanceToSegment,
        pointInPolygon: pointInPolygon,
        hitTestShape: hitTestShape,
        loadTemplate: loadTemplate
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else if (typeof global !== 'undefined') {
        global.SvgEditorCore = api;
    }
})(typeof window !== 'undefined' ? window : globalThis);
