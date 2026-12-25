const assert = require('assert');
const fs = require('fs');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const HERE = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js');
const core = require(path.resolve(HERE, 'csv.js'));

let passed = 0;
function test(name, fn) {
    try {
        fn();
        passed++;
        console.log('  ok  - ' + name);
    } catch (e) {
        console.error('  FAIL- ' + name);
        console.error('       ' + e.message);
        process.exitCode = 1;
    }
}

console.log('csv.test.js');

function sample() {
    return { headers: ['姓名', '年龄'], rows: [['张三', '28'], ['李四', '30']] };
}

test('esc escapes html special chars', () => {
    assert.strictEqual(core.esc('<a href="x">&\''), '&lt;a href=&quot;x&quot;&gt;&amp;&#39;');
    assert.strictEqual(core.esc(null), '');
});

test('formatSize renders B / KB / MB', () => {
    assert.strictEqual(core.formatSize(512), '512 B');
    assert.strictEqual(core.formatSize(2048), '2.0 KB');
    assert.strictEqual(core.formatSize(2 * 1024 * 1024), '2.00 MB');
});

test('delimiterLabel maps common delimiters', () => {
    assert.strictEqual(core.delimiterLabel(','), '逗号');
    assert.strictEqual(core.delimiterLabel(';'), '分号');
    assert.strictEqual(core.delimiterLabel('\t'), 'Tab');
    assert.strictEqual(core.delimiterLabel('|'), '竖线');
});

test('filterRows matches all columns or a single column', () => {
    const t = sample();
    assert.deepStrictEqual(core.filterRows(t.headers, t.rows, ''), [0, 1]);
    assert.deepStrictEqual(core.filterRows(t.headers, t.rows, '30'), [1]);
    assert.deepStrictEqual(core.filterRows(t.headers, t.rows, '张三', 0), [0]);
    assert.deepStrictEqual(core.filterRows(t.headers, t.rows, '张三', 1), []);
    assert.deepStrictEqual(core.filterRows(t.headers, t.rows, 'none'), []);
});

test('setCell returns a new immutable table', () => {
    const t = sample();
    const next = core.setCell(t, 0, 0, '张三丰');
    assert.strictEqual(t.rows[0][0], '张三');
    assert.strictEqual(next.rows[0][0], '张三丰');
    assert.deepStrictEqual(core.setCell(t, 99, 0, 'x'), t);
});

test('insertRow and deleteRow keep width consistent', () => {
    const t = sample();
    const added = core.insertRow(t, 1, ['王五']);
    assert.deepStrictEqual(added.rows, [['张三', '28'], ['王五', ''], ['李四', '30']]);
    assert.strictEqual(t.rows.length, 2);
    const appended = core.insertRow(t, null, ['赵六', '26']);
    assert.deepStrictEqual(appended.rows[2], ['赵六', '26']);
    assert.deepStrictEqual(core.deleteRow(added, 1).rows, t.rows);
});

test('insertCol, renameCol and deleteCol operate on headers and rows', () => {
    const t = sample();
    let next = core.insertCol(t, '城市', 2, ['北京', '上海']);
    assert.deepStrictEqual(next.headers, ['姓名', '年龄', '城市']);
    assert.deepStrictEqual(next.rows[0], ['张三', '28', '北京']);
    next = core.renameCol(next, 2, '所在地');
    assert.strictEqual(next.headers[2], '所在地');
    assert.deepStrictEqual(core.deleteCol(next, 2), t);
    assert.strictEqual(t.headers.length, 2);
});

test('toCsvText escapes quotes, commas and newlines', () => {
    const text = core.toCsvText(['a', 'b'], [['x,y', 'he said "hi"'], ['line1\nline2', 'z']], ',', true);
    assert.strictEqual(text, 'a,b\r\n"x,y","he said ""hi"""\r\n"line1\nline2",z\r\n');
    const noHeader = core.toCsvText(['a', 'b'], [['1', '2']], ';', false);
    assert.strictEqual(noHeader, '1;2\r\n');
});

test('buildSavePayload resolves auto encoding/delimiter and mtime', () => {
    const t = sample();
    const payload = core.buildSavePayload({
        path: 'C:/tmp/data.csv', headers: t.headers, rows: t.rows,
        encoding: 'auto', delimiter: 'auto', hasHeader: true, mtime: 1234.5
    });
    assert.strictEqual(payload.action, 'save');
    assert.strictEqual(payload.encoding, 'utf-8');
    assert.strictEqual(payload.delimiter, ',');
    assert.strictEqual(payload.expected_mtime, 1234.5);
    assert.deepStrictEqual(payload.rows, t.rows);
});

test('html and config wire up csv editor assets', () => {
    const html = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/pages/csv.html'), 'utf8');
    assert.ok(html.includes('cgi-api.js'));
    assert.ok(html.includes('js/csv.js'));
    assert.ok(html.includes('css/csv.css'));
    const cfg = fs.readFileSync(path.resolve(HERE, 'index.config.js'), 'utf8');
    assert.ok(cfg.includes('pages/csv.html'));
    const js = fs.readFileSync(path.resolve(HERE, 'csv.js'), 'utf8');
    assert.ok(js.includes('csv_api.py'));
});

test('html wires up the reusable DirPanel component', () => {
    const html = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/pages/csv.html'), 'utf8');
    const css = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/css/csv.css'), 'utf8');
    const js = fs.readFileSync(path.resolve(HERE, 'csv.js'), 'utf8');
    assert.ok(html.includes('id="csvDirPanel"'));
    assert.ok(html.includes('js/components/dir-panel.js'));
    assert.ok(html.includes('css/dir-panel.css'));
    assert.ok(html.includes('csv-columns'));
    assert.ok(html.includes('css/topbar.css'));
    assert.ok(html.includes('js/components/topbar.js'));
    assert.ok(html.includes('id="csvTopbar"'));
    assert.ok(!css.includes('.csv-topbar'));
    assert.ok(js.includes('new DirPanel('));
});

test('column width supports 10/20/30 chars with 20 as default', () => {
    assert.deepStrictEqual(core.COL_CHARS_OPTIONS, [10, 20, 30]);
    assert.strictEqual(core.DEFAULT_COL_CHARS, 20);
    assert.strictEqual(core.normalizeColChars(10), 10);
    assert.strictEqual(core.normalizeColChars(20), 20);
    assert.strictEqual(core.normalizeColChars(30), 30);
    assert.strictEqual(core.normalizeColChars('20'), 20);
    assert.strictEqual(core.normalizeColChars(15), 20);
    assert.strictEqual(core.normalizeColChars(null), 20);
    const group = core.buildColgroup(20, 3);
    assert.ok(group.startsWith('<colgroup>'));
    assert.ok(group.endsWith('</colgroup>'));
    assert.strictEqual((group.match(/<col /g) || []).length, 4);
    assert.strictEqual((group.match(/class="csv-col-width"/g) || []).length, 3);
    assert.ok(group.includes('csv-rownum-col'));
});

test('html and css wire up fixed cell width selector', () => {
    const html = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/pages/csv.html'), 'utf8');
    const css = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/css/csv.css'), 'utf8');
    const js = fs.readFileSync(path.resolve(HERE, 'csv.js'), 'utf8');
    assert.ok(html.includes('id="selColWidth"'));
    assert.ok(html.includes('<option value="10">10 字符</option>'));
    assert.ok(html.includes('<option value="20" selected>20 字符</option>'));
    assert.ok(html.includes('<option value="30">30 字符</option>'));
    assert.ok(css.includes('table-layout: fixed;'));
    assert.ok(css.includes('calc(54px + var(--csv-col-count, 0) * (var(--csv-col-chars, 20) * 1ch + 20px))'));
    assert.ok(js.includes('buildColgroup(state.colChars'));
    assert.ok(js.includes("setProperty('--csv-col-chars'"));
    assert.ok(js.includes("setProperty('--csv-col-count'"));
    assert.ok(!js.includes('lockColumnWidths'));
});

console.log('  ' + passed + ' passed');
