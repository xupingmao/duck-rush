const assert = require('assert');
const fs = require('fs');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const HERE = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js');
const core = require(path.resolve(HERE, 'pool.js'));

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

console.log('pool.test.js');

test('formatDuration renders seconds / minutes / hours', () => {
    assert.strictEqual(core.formatDuration(0), '0s');
    assert.strictEqual(core.formatDuration(-5), '0s');
    assert.strictEqual(core.formatDuration(45.9), '45s');
    assert.strictEqual(core.formatDuration(90), '1m30s');
    assert.strictEqual(core.formatDuration(3725), '1h02m');
    assert.strictEqual(core.formatDuration('abc'), '0s');
});

test('slotState maps status flags', () => {
    assert.deepStrictEqual(core.slotState({ alive: false, busy: true }), { label: '已回收', cls: 'off' });
    assert.deepStrictEqual(core.slotState({ alive: true, busy: true }), { label: '忙碌', cls: 'busy' });
    assert.deepStrictEqual(core.slotState({ alive: true, busy: false, responsive: false }),
        { label: '无响应', cls: 'warn' });
    assert.deepStrictEqual(core.slotState({ alive: true, busy: false, responsive: true }),
        { label: '空闲', cls: 'ok' });
});

test('snapshotView handles unavailable pool', () => {
    const view = core.snapshotView({ available: false, message: 'disabled' });
    assert.strictEqual(view.available, false);
    assert.deepStrictEqual(view.metrics, []);
    assert.deepStrictEqual(core.snapshotView(null), { available: false, metrics: [] });
});

test('snapshotView builds metric cards', () => {
    const view = core.snapshotView({
        available: true,
        stats: {
            workers_alive: 2, workers: 3, workers_busy: 1,
            requests: 10, errors: 1, timeouts: 0, avg_ms: 16.2,
            entries: 4, loads: 5, reloads: 1,
            idle_seconds: 300, max_entries: 32, uptime: 90, timeout: 60
        }
    });
    assert.strictEqual(view.available, true);
    assert.strictEqual(view.metrics.length, 6);
    assert.strictEqual(view.metrics[0].value, '2 / 3');
    assert.strictEqual(view.metrics[1].sub, '平均 16.2 ms');
    assert.strictEqual(view.metrics[2].cls, 'warn');
    assert.strictEqual(view.metrics[5].value, '1m30s');
});

test('esc escapes html special chars', () => {
    assert.strictEqual(core.esc('<a href="x">&\''), '&lt;a href=&quot;x&quot;&gt;&amp;&#39;');
    assert.strictEqual(core.esc(null), '');
});

test('cgi-api urlFor supports in-process route url', () => {
    const sandbox = { window: {} };
    const code = fs.readFileSync(path.resolve(HERE, 'cgi-api.js'), 'utf8');
    new Function('window', code)(sandbox.window);
    assert.strictEqual(sandbox.window.DuckCgi.urlFor({ url: '/api/pool' }), '/api/pool');
    assert.strictEqual(sandbox.window.DuckCgi.urlFor({ path: '/api/md/browse' }),
        '/api/wsgi/md_browse.py');
});

test('cgi-api carries token header for no-cookie environments', async () => {
    const store = {};
    const sandbox = {
        window: {
            location: { search: '?session=s1&token=secret-token' },
            sessionStorage: {
                getItem: k => (k in store ? store[k] : null),
                setItem: (k, v) => { store[k] = String(v); }
            }
        }
    };
    const calls = [];
    sandbox.fetch = (url, options) => {
        calls.push({ url, headers: options.headers });
        return Promise.resolve({
            status: 200,
            ok: true,
            json: () => Promise.resolve({ success: true, data: { ok: 1 } })
        });
    };
    const code = fs.readFileSync(path.resolve(HERE, 'cgi-api.js'), 'utf8');
    new Function('window', 'fetch', code)(sandbox.window, sandbox.fetch);
    const api = sandbox.window.DuckCgi;
    assert.strictEqual(api.currentToken(sandbox.window), 'secret-token');
    assert.strictEqual(store.duck_server_token, 'secret-token');
    assert.strictEqual(api.appendToken('/api/terminal/close', sandbox.window),
        '/api/terminal/close?token=secret-token');
    assert.strictEqual(api.appendToken('/api/terminal/close?a=1', sandbox.window),
        '/api/terminal/close?a=1&token=secret-token');

    const data = await api.call({ url: '/api/terminal/stats', method: 'GET' });
    assert.deepStrictEqual(data, { ok: 1 });
    assert.strictEqual(calls[0].headers['X-Duck-Token'], 'secret-token');

    // URL 中 token 被 replaceState 抹掉后，仍可从 sessionStorage 兜底
    sandbox.window.location.search = '?session=s1';
    assert.strictEqual(api.currentToken(sandbox.window), 'secret-token');
    await api.call({ url: '/api/terminal/stats', method: 'GET' });
    assert.strictEqual(calls[1].headers['X-Duck-Token'], 'secret-token');
});

console.log('  ' + passed + ' passed');
