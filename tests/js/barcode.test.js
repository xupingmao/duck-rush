/**
 * barcode.js 纯逻辑与页面契约单元测试（仅依赖标准库）
 * 运行: node tests/js/barcode.test.js
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const BarcodeApp = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/barcode.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('barcode.test.js');

test('normalizeOptions clamps scale/border and validates enums', () => {
    const opts = BarcodeApp.normalizeOptions({
        kind: '1d', text: 'x'.repeat(2000), format: 'SVG', error: 'h',
        sym: 'unknown', scale: '999', border: '-5', dark: '#abc', light: 'bad', showText: '1'
    });
    assert.strictEqual(opts.kind, 'qr');
    assert.strictEqual(opts.format, 'svg');
    assert.strictEqual(opts.error, 'H');
    assert.strictEqual(opts.sym, 'code128');
    assert.strictEqual(opts.text.length, 1024);
    assert.strictEqual(opts.scale, 20);
    assert.strictEqual(opts.border, 0);
    assert.strictEqual(opts.dark, '#AABBCC');
    assert.strictEqual(opts.light, '#FFFFFF');
    assert.strictEqual(opts.showText, true);

    const fallback = BarcodeApp.normalizeOptions({ kind: 'bad', format: 'jpeg', error: 'X', scale: 'abc' });
    assert.strictEqual(fallback.kind, 'qr');
    assert.strictEqual(fallback.format, 'png');
    assert.strictEqual(fallback.error, 'M');
    assert.strictEqual(fallback.scale, 6);
    assert.strictEqual(fallback.border, 4);
});

test('normalizeOptions uses barcode defaults and 128 char limit', () => {
    const opts = BarcodeApp.normalizeOptions({ kind: 'barcode', text: 'y'.repeat(500), scale: '', border: '' });
    assert.strictEqual(opts.scale, 2);
    assert.strictEqual(opts.border, 10);
    assert.strictEqual(opts.barHeight, 80);
    assert.strictEqual(opts.text.length, 128);

    const tall = BarcodeApp.normalizeOptions({ kind: 'barcode', barHeight: '999' });
    assert.strictEqual(tall.barHeight, 400);
    const short = BarcodeApp.normalizeOptions({ kind: 'barcode', bar_height: '-5' });
    assert.strictEqual(short.barHeight, 10);
});

test('parseState and buildQuery roundtrip with kind-specific defaults', () => {
    assert.strictEqual(BarcodeApp.buildQuery(BarcodeApp.DEFAULT_STATE), '');
    const state = BarcodeApp.parseState(
        '?kind=barcode&text=HELLO-123&format=svg&sym=ean13&scale=3&border=8&bar_height=120&dark=%23112233&light=%23FFFFFF&show_text=1'
    );
    assert.strictEqual(state.kind, 'barcode');
    assert.strictEqual(state.text, 'HELLO-123');
    assert.strictEqual(state.format, 'svg');
    assert.strictEqual(state.sym, 'ean13');
    assert.strictEqual(state.scale, 3);
    assert.strictEqual(state.border, 8);
    assert.strictEqual(state.barHeight, 120);
    assert.strictEqual(state.dark, '#112233');
    assert.strictEqual(state.showText, true);
    assert.deepStrictEqual(BarcodeApp.parseState('?' + BarcodeApp.buildQuery(state)), state);

    const qr = BarcodeApp.parseState('?kind=qr&text=https%3A%2F%2Fexample.com&error=H');
    assert.strictEqual(BarcodeApp.buildQuery(qr), 'text=https%3A%2F%2Fexample.com&error=H');
});

test('buildPayload includes only kind-relevant options', () => {
    const qr = BarcodeApp.buildPayload(BarcodeApp.parseState('?error=Q&text=duck'));
    assert.strictEqual(qr.action, 'generate');
    assert.strictEqual(qr.error, 'Q');
    assert.strictEqual(qr.sym, undefined);
    const bar = BarcodeApp.buildPayload(BarcodeApp.parseState('?kind=barcode&text=1234&sym=itf&bar_height=150&show_text=1'));
    assert.strictEqual(bar.sym, 'itf');
    assert.strictEqual(bar.bar_height, 150);
    assert.strictEqual(bar.show_text, true);
    assert.strictEqual(bar.error, undefined);
});

test('previewSrc builds data URI for png and svg', () => {
    assert.strictEqual(BarcodeApp.previewSrc('AAAA', 'png'), 'data:image/png;base64,AAAA');
    assert.strictEqual(BarcodeApp.previewSrc('<svg/>', 'svg'),
        'data:image/svg+xml;charset=utf-8,' + encodeURIComponent('<svg/>'));
    assert.strictEqual(BarcodeApp.previewSrc('', 'png'), '');
});

test('formatMeta and findSymbol summarize result', () => {
    const line = BarcodeApp.formatMeta({
        width: 198, height: 198, kind: 'qr', format: 'png', meta: { version: 2, error: 'M' }
    });
    assert.ok(line.includes('198 × 198 px'));
    assert.ok(line.includes('版本 2'));
    assert.ok(line.includes('纠错 M'));
    const bar = BarcodeApp.formatMeta({
        width: 300, height: 60, kind: 'barcode', format: 'svg',
        meta: { symName: 'Code 128', bars: 134, fullcode: 'HELLO' }
    });
    assert.ok(bar.includes('Code 128'));
    assert.ok(bar.includes('编码 HELLO'));
    assert.strictEqual(BarcodeApp.formatMeta(null), '');
    assert.strictEqual(BarcodeApp.findSymbol(BarcodeApp.SYMBOLS, 'ean13').example, '5901234123457');
    assert.strictEqual(BarcodeApp.findSymbol(BarcodeApp.SYMBOLS, 'missing'), null);
});

test('escapeHtml protects rendered text', () => {
    assert.strictEqual(BarcodeApp.escapeHtml('<a href="x">&\'</a>'),
        '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
    assert.strictEqual(BarcodeApp.escapeHtml(null), '');
});

test('page markup and index.config registration', () => {
    const html = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/pages/barcode.html'), 'utf8');
    const js = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/barcode.js'), 'utf8');
    const config = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/index.config.js'), 'utf8');
    assert.ok(html.includes('data-topbar'));
    assert.ok(html.includes('id="inpText"'));
    assert.ok(html.includes('id="inpBarHeight"'));
    assert.ok(html.includes('id="previewImg"'));
    assert.ok(html.includes('../js/barcode.js'));
    assert.ok(js.includes('code_api.py'));
    assert.ok(config.includes('pages/barcode.html'));
    assert.ok(config.includes('duck-code'));
});

console.log('  passed: ' + passed);
