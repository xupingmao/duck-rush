const assert = require('assert');
const fs = require('fs');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const HERE = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js');
const core = require(path.resolve(HERE, 'cron.js'));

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

console.log('cron.test.js');

test('formatDateTime handles empty and formats timestamp', () => {
    assert.strictEqual(core.formatDateTime(0), '-');
    assert.strictEqual(core.formatDateTime(''), '-');
    const value = core.formatDateTime(1700000000);
    assert.ok(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(value), value);
});

test('formatRelative covers past and future', () => {
    assert.strictEqual(core.formatRelative(0, 1000), '-');
    assert.strictEqual(core.formatRelative(1000, 1002), '刚刚');
    assert.strictEqual(core.formatRelative(1010, 1000), '10 秒后');
    assert.strictEqual(core.formatRelative(900, 1000), '1 分钟前');
    assert.strictEqual(core.formatRelative(1000 + 7200, 1000), '2 小时后');
    assert.strictEqual(core.formatRelative(1000 - 90000, 1000), '1 天前');
    const old = core.formatRelative(1000 - 86400 * 40, 1000);
    assert.ok(/^\d{4}-\d{2}-\d{2}$/.test(old), old);
});

test('formatDuration renders seconds / minutes / hours', () => {
    assert.strictEqual(core.formatDuration(0), '0.00s');
    assert.strictEqual(core.formatDuration(0.123), '0.12s');
    assert.strictEqual(core.formatDuration(1.5), '1.50s');
    assert.strictEqual(core.formatDuration(12.34), '12.3s');
    assert.strictEqual(core.formatDuration(90), '1m30.0s');
    assert.strictEqual(core.formatDuration(3725), '1h2m');
    assert.strictEqual(core.formatDuration(-3), '0.00s');
    assert.strictEqual(core.formatDuration('abc'), '0.00s');
});

test('statusInfo maps statuses', () => {
    assert.deepStrictEqual(core.statusInfo('success'), { label: '成功', cls: 'success' });
    assert.deepStrictEqual(core.statusInfo('timeout'), { label: '超时', cls: 'timeout' });
    assert.deepStrictEqual(core.statusInfo('weird'), { label: 'weird', cls: 'never' });
    assert.deepStrictEqual(core.statusInfo(''), { label: '-', cls: 'never' });
});

test('truncate collapses whitespace and shortens', () => {
    assert.strictEqual(core.truncate('  a   b\nc  ', 10), 'a b c');
    assert.strictEqual(core.truncate('abcdefghij', 5), 'abcd…');
    assert.strictEqual(core.truncate(null, 5), '');
});

test('normalizeSchedule collapses whitespace', () => {
    assert.strictEqual(core.normalizeSchedule('  */5   * * * * '), '*/5 * * * *');
    assert.strictEqual(core.normalizeSchedule('@every   10m'), '@every 10m');
    assert.strictEqual(core.normalizeSchedule(''), '');
});

test('buildJobPayload trims values and validates timeout', () => {
    const payload = core.buildJobPayload({
        name: ' 同步任务 ',
        schedule: ' @every  10m ',
        command: ' echo hi ',
        cwd: ' /tmp ',
        timeout: ' 15 ',
        enabled: false
    });
    assert.deepStrictEqual(payload, {
        name: '同步任务',
        schedule: '@every 10m',
        command: 'echo hi',
        cwd: '/tmp',
        timeout: 15,
        enabled: false
    });
    const defaults = core.buildJobPayload({ schedule: '* * * * *', command: 'echo x' });
    assert.strictEqual(defaults.timeout, null);
    assert.strictEqual(defaults.enabled, true);
    assert.strictEqual(defaults.name, '');
    assert.strictEqual(defaults.cwd, '');
    assert.strictEqual(core.buildJobPayload({ timeout: 'abc' }).timeout, null);
    assert.strictEqual(core.buildJobPayload({ timeout: '0' }).timeout, null);
    assert.strictEqual(core.buildJobPayload({ timeout: -5 }).timeout, null);
    assert.strictEqual(core.buildJobPayload().command, '');
});

test('escapeHtml escapes special chars', () => {
    assert.strictEqual(core.escapeHtml('<b>"x"&\'</b>'),
        '&lt;b&gt;&quot;x&quot;&amp;&#39;&lt;/b&gt;');
    assert.strictEqual(core.escapeHtml(undefined), '');
});

test('job form lives in a modal opened by a button', () => {
    const html = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/pages/cron.html'), 'utf8');
    const css = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/css/cron.css'), 'utf8');
    const script = fs.readFileSync(path.resolve(HERE, 'cron.js'), 'utf8');
    assert(html.includes('id="btnNewJob"'), 'missing new-job button');
    assert(html.includes('id="jobModal"'), 'missing job modal');
    const modal = html.slice(html.indexOf('id="jobModal"'), html.indexOf('id="runModal"'));
    for (const id of ['id="jobForm"', 'id="inputName"', 'id="inputSchedule"', 'id="inputCommand"',
        'id="inputCwd"', 'id="inputTimeout"', 'id="inputEnabled"', 'id="btnSubmit"',
        'id="btnCancelEdit"', 'id="btnCloseJobModal"', 'id="schedulePresets"']) {
        assert(modal.includes(id), 'missing ' + id + ' inside job modal');
    }
    assert(!html.includes('cron-form-card'), 'inline form card should be removed');
    assert(css.includes('.cron-form {') && css.includes('grid-template-columns: repeat(2'), 'form grid missing');
    assert(script.includes("btnNewJob.addEventListener('click', openJobModal)"), 'button binding missing');
});

console.log('passed ' + passed);
