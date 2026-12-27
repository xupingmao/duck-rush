/**
 * SVG 编辑器核心逻辑单元测试与页面/菜单契约校验（仅依赖标准库）
 * 运行: node tests/js/svg-editor.test.js
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const WEB_TOOLS = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools');
const C = require(path.resolve(WEB_TOOLS, 'js/svg-editor-core.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('svg-editor.test.js');

test('createDocument clamps size and keeps sane defaults', () => {
    const doc = C.createDocument({ width: 0, height: 999999, background: 'transparent' });
    assert.strictEqual(doc.width, C.LIMITS.MIN_CANVAS);
    assert.strictEqual(doc.height, C.LIMITS.MAX_CANVAS);
    assert.deepStrictEqual(doc.shapes, []);
    assert.strictEqual(C.createDocument().width, 800);
});

test('documentToSvg / parseSvgDocument round-trip preserves all built-in templates', () => {
    Object.keys(C.TEMPLATES).forEach(name => {
        const doc = C.loadTemplate(name);
        const svg = C.documentToSvg(doc);
        const parsed = C.parseSvgDocument(svg);
        assert.strictEqual(parsed.skipped, 0, name);
        assert.strictEqual(parsed.doc.width, doc.width, name);
        assert.strictEqual(parsed.doc.height, doc.height, name);
        assert.strictEqual(parsed.doc.background, doc.background, name);
        assert.strictEqual(parsed.doc.shapes.length, doc.shapes.length, name);
        assert.strictEqual(C.documentToSvg(parsed.doc), svg, name);
    });
});

test('parseSvgDocument converts standard SVG shapes, style attrs and entities', () => {
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="120" viewBox="0 0 240 120">' +
        '<rect data-bg="1" width="240" height="120" fill="#fafafa"/>' +
        '<circle cx="50" cy="50" r="20" style="fill:#ff0000;stroke:#000;stroke-width:3"/>' +
        '<ellipse cx="100" cy="60" rx="30" ry="15" fill="none" stroke="blue"/>' +
        '<line x1="10" y1="10" x2="90" y2="60" stroke="#333"/>' +
        '<polyline points="1,2 3,4 5,6" fill="none" stroke="green"/>' +
        '<polygon points="0,0 10,0 5,10" fill="orange"/>' +
        '<text x="12" y="30" font-size="18" text-anchor="middle">A &amp; B &lt;C&gt;</text>' +
        '<path d="M0 0 L1 1"/><defs><linearGradient id="g"/></defs><!-- comment -->' +
        '</svg>';
    const { doc, skipped } = C.parseSvgDocument(svg);
    assert.strictEqual(doc.width, 240);
    assert.strictEqual(doc.height, 120);
    assert.strictEqual(doc.background, '#fafafa');
    assert.strictEqual(doc.shapes.length, 6);
    assert.strictEqual(skipped, 0); // defs 已剥离，path 属于已知忽略元素
    assert.strictEqual(doc.shapes[0].type, 'ellipse');
    assert.deepStrictEqual([doc.shapes[0].x, doc.shapes[0].y, doc.shapes[0].width, doc.shapes[0].height], [30, 30, 40, 40]);
    assert.strictEqual(doc.shapes[0].fill, '#ff0000');
    assert.strictEqual(doc.shapes[0].strokeWidth, 3);
    assert.strictEqual(doc.shapes[1].fill, 'none');
    assert.strictEqual(doc.shapes[2].type, 'line');
    assert.strictEqual(doc.shapes[3].type, 'polyline');
    assert.strictEqual(doc.shapes[3].closed, false);
    assert.strictEqual(doc.shapes[4].type, 'polygon');
    assert.strictEqual(doc.shapes[4].closed, true);
    assert.strictEqual(doc.shapes[5].type, 'text');
    assert.strictEqual(doc.shapes[5].text, 'A & B <C>');
    assert.strictEqual(doc.shapes[5].textAnchor, 'middle');
});

test('parseSvgDocument rejects oversized input and missing root', () => {
    assert.throws(() => C.parseSvgDocument('<svg>' + 'a'.repeat(C.LIMITS.MAX_SVG_BYTES + 1) + '</svg>'), /MB/);
    assert.throws(() => C.parseSvgDocument('<div>not svg</div>'), /svg/);
});

test('parseSvgDocument caps shape count and sanitizes dangerous color values', () => {
    const many = '<svg width="100" height="100">' +
        Array.from({ length: 30 }, () => '<rect x="1" y="1" width="2" height="2" fill="url(javascript:alert(1))"/>').join('') +
        '</svg>';
    const { doc } = C.parseSvgDocument(many);
    assert.strictEqual(doc.shapes.length, 30);
    assert.strictEqual(doc.shapes[0].fill, C.DEFAULT_STYLE.fill);
    const escaped = C.shapeToSvg({ type: 'text', x: 0, y: 10, text: '<img src=x onerror=alert(1)>', fill: 'red' });
    assert(!escaped.includes('<img'));
    assert(escaped.includes('&lt;img'));
});

test('getShapeBounds handles every shape type', () => {
    assert.deepStrictEqual(C.getShapeBounds(C.normalizeShape({ type: 'rect', x: 10, y: 20, width: 30, height: 40 })),
        { x: 10, y: 20, w: 30, h: 40 });
    assert.deepStrictEqual(C.getShapeBounds(C.normalizeShape({ type: 'line', x1: 80, y1: 60, x2: 20, y2: 10 })),
        { x: 20, y: 10, w: 60, h: 50 });
    assert.deepStrictEqual(C.getShapeBounds(C.normalizeShape({ type: 'polygon', points: [[5, 5], [-5, 15], [10, 20]] })),
        { x: -5, y: 5, w: 15, h: 15 });
    const tb = C.getShapeBounds(C.normalizeShape({ type: 'text', x: 100, y: 50, text: 'hi', fontSize: 20, textAnchor: 'middle' }));
    assert(tb.x < 100 && tb.y === 30 && tb.h > 0);
});

test('translateShape and transformShapeBounds move and scale all geometry', () => {
    const line = C.translateShape(C.normalizeShape({ type: 'line', x1: 1, y1: 2, x2: 3, y2: 4 }), 10, -5);
    assert.deepStrictEqual([line.x1, line.y1, line.x2, line.y2], [11, -3, 13, -1]);
    const poly = C.translateShape(C.normalizeShape({ type: 'polygon', points: [[0, 0], [10, 0], [5, 10]] }), 2, 3);
    assert.deepStrictEqual(poly.points, [[2, 3], [12, 3], [7, 13]]);

    const rect = C.normalizeShape({ type: 'rect', x: 10, y: 20, width: 40, height: 20, rx: 4 });
    const scaled = C.transformShapeBounds(rect, { x: 10, y: 20, w: 40, h: 20 }, { x: 0, y: 0, w: 80, h: 40 });
    assert.deepStrictEqual([scaled.x, scaled.y, scaled.width, scaled.height, scaled.rx], [0, 0, 80, 40, 8]);
});

test('hitTestShape respects fill, stroke, visibility, lock and tolerance', () => {
    const filled = C.normalizeShape({ type: 'rect', x: 0, y: 0, width: 50, height: 50, fill: '#fff', stroke: 'none' });
    assert.strictEqual(C.hitTestShape(filled, 25, 25, 2), true);
    assert.strictEqual(C.hitTestShape(filled, 60, 25, 2), false);

    const outline = C.normalizeShape({ type: 'rect', x: 0, y: 0, width: 50, height: 50, fill: 'none', stroke: '#000', strokeWidth: 2 });
    assert.strictEqual(C.hitTestShape(outline, 25, 25, 2), false);
    assert.strictEqual(C.hitTestShape(outline, 0, 25, 2), true);

    const hidden = Object.assign({}, filled, { visible: false });
    const locked = Object.assign({}, filled, { locked: true });
    assert.strictEqual(C.hitTestShape(hidden, 25, 25, 2), false);
    assert.strictEqual(C.hitTestShape(locked, 25, 25, 2), false);

    const line = C.normalizeShape({ type: 'line', x1: 0, y1: 0, x2: 100, y2: 0, fill: 'none' });
    assert.strictEqual(C.hitTestShape(line, 50, 3, 2), true);
    assert.strictEqual(C.hitTestShape(line, 50, 20, 2), false);

    const poly = C.normalizeShape({ type: 'polygon', points: [[0, 0], [100, 0], [100, 100], [0, 100]], fill: '#ff0' });
    assert.strictEqual(C.hitTestShape(poly, 50, 50, 2), true);
    assert.strictEqual(C.hitTestShape(poly, 150, 50, 2), false);
});

test('geometry helpers distanceToSegment, pointInPolygon and boundsIntersect', () => {
    assert.strictEqual(C.distanceToSegment(5, 3, 0, 0, 10, 0), 3);
    assert.strictEqual(C.pointInPolygon(5, 5, [[0, 0], [10, 0], [10, 10], [0, 10]]), true);
    assert.strictEqual(C.pointInPolygon(15, 5, [[0, 0], [10, 0], [10, 10], [0, 10]]), false);
    assert.strictEqual(C.boundsIntersect({ x: 0, y: 0, w: 10, h: 10 }, { x: 5, y: 5, w: 10, h: 10 }), true);
    assert.strictEqual(C.boundsIntersect({ x: 0, y: 0, w: 10, h: 10 }, { x: 20, y: 20, w: 5, h: 5 }), false);
});

test('index.config registers svg-editor with a unique page path', () => {
    const cfgSrc = fs.readFileSync(path.resolve(WEB_TOOLS, 'js/index.config.js'), 'utf8');
    const ctx = { module: { exports: {} } };
    vm.runInNewContext(cfgSrc + '\n;globalThis.__menu = menuConfig;', ctx);
    const entries = [];
    (ctx.__menu || []).forEach(item => {
        if (item.url) { entries.push(item.url); }
        (item.tabs || []).forEach(tab => entries.push(tab.url));
    });
    const svgEntries = entries.filter(url => url === 'pages/svg-editor.html');
    assert.strictEqual(svgEntries.length, 1);
    assert(cfgSrc.includes('id: "svg-editor"'));
});

test('page references existing local resources and required scripts', () => {
    const html = fs.readFileSync(path.resolve(WEB_TOOLS, 'pages/svg-editor.html'), 'utf8');
    const refs = [...html.matchAll(/(?:href|src)="(\.\.\/[^"]+)"/g)].map(m => m[1]);
    assert(refs.length >= 4);
    refs.forEach(ref => {
        assert(fs.existsSync(path.resolve(WEB_TOOLS, 'pages', ref)), 'missing resource: ' + ref);
    });
    assert(html.includes('../js/svg-editor-core.js'));
    assert(html.includes('../js/components/topbar.js'));
    assert(html.includes('../js/svg-editor.js'));
    assert(html.includes('../css/svg-editor.css'));
    assert(fs.existsSync(path.resolve(WEB_TOOLS, 'js/svg-editor.js')));
    assert(fs.existsSync(path.resolve(WEB_TOOLS, 'css/svg-editor.css')));
    assert(html.includes('data-topbar'));
});

console.log(passed + ' tests passed');
