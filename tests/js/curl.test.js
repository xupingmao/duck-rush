const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const HERE = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js');
const core = require(path.resolve(HERE, 'curl.js'));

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

console.log('curl.test.js');

const baseState = {
    method: 'GET',
    url: 'https://httpbin.org/get',
    params: [{ key: 'a', value: '1' }, { key: '', value: 'ignored' }],
    headers: [{ key: 'Accept', value: 'application/json' }],
    bodyType: 'none',
    body: '',
    form: [],
    authUser: '',
    authPass: '',
    cookie: '',
    referer: '',
    userAgent: '',
    follow: true,
    compressed: true,
    insecure: false,
    timeout: 15,
    maxRedirs: 10
};

test('compactKv drops empty keys', () => {
    assert.deepStrictEqual(core.compactKv(baseState.params), [{ key: 'a', value: '1' }]);
});

test('buildPayload maps GET params and headers', () => {
    const payload = core.buildPayload(baseState);
    assert.strictEqual(payload.url, 'https://httpbin.org/get');
    assert.strictEqual(payload.method, 'GET');
    assert.deepStrictEqual(payload.params, [{ key: 'a', value: '1' }]);
    assert.deepStrictEqual(payload.headers, [{ key: 'Accept', value: 'application/json' }]);
    assert.strictEqual(payload.body_type, 'none');
    assert.strictEqual(payload.follow_redirects, true);
    assert.strictEqual(payload.compressed, true);
    assert.strictEqual(payload.insecure, false);
    assert.strictEqual(payload.timeout, 15);
});

test('buildPayload maps json body, auth and options', () => {
    const payload = core.buildPayload(Object.assign({}, baseState, {
        method: 'POST',
        bodyType: 'json',
        body: '{"name":"duck"}',
        authUser: 'u',
        authPass: 'p',
        cookie: 'sid=1',
        referer: 'https://example.com',
        userAgent: 'duck-test',
        insecure: true
    }));
    assert.strictEqual(payload.body_type, 'json');
    assert.strictEqual(payload.body, '{"name":"duck"}');
    assert.deepStrictEqual(payload.auth, { username: 'u', password: 'p' });
    assert.strictEqual(payload.cookie, 'sid=1');
    assert.strictEqual(payload.referer, 'https://example.com');
    assert.strictEqual(payload.user_agent, 'duck-test');
    assert.strictEqual(payload.insecure, true);
});

test('buildPayload maps multipart form rows', () => {
    const payload = core.buildPayload(Object.assign({}, baseState, {
        method: 'POST',
        bodyType: 'multipart',
        body: 'ignored',
        form: [{ key: 'file', value: '@test.txt' }]
    }));
    assert.strictEqual(payload.body_type, 'multipart');
    assert.deepStrictEqual(payload.body, [{ key: 'file', value: '@test.txt' }]);
});

test('appendQuery handles existing query string', () => {
    assert.strictEqual(
        core.appendQuery('https://example.com/x?a=0', [{ key: 'b', value: 'hello world' }]),
        'https://example.com/x?a=0&b=hello%20world'
    );
    assert.strictEqual(core.appendQuery('https://example.com/x', []), 'https://example.com/x');
});

test('buildCurlCommand quotes values and includes flags', () => {
    const cmd = core.buildCurlCommand(Object.assign({}, baseState, {
        method: 'POST',
        bodyType: 'json',
        body: "{'a': 1}",
        insecure: true
    }));
    assert.ok(cmd.startsWith("curl -X POST 'https://httpbin.org/get?a=1'"));
    assert.ok(cmd.includes("-H 'Accept: application/json'"));
    assert.ok(cmd.includes("-H 'Content-Type: application/json'"));
    assert.ok(cmd.includes("-d '"));
    assert.ok(cmd.includes('-k'));
    assert.ok(cmd.includes('-m 15'));
});

test('statusClass and formatBytes', () => {
    assert.strictEqual(core.statusClass(200), 'ok');
    assert.strictEqual(core.statusClass(302), 'warn');
    assert.strictEqual(core.statusClass(404), 'err');
    assert.strictEqual(core.statusClass(0), 'err');
    assert.strictEqual(core.formatBytes(512), '512 B');
    assert.strictEqual(core.formatBytes(2048), '2.0 KB');
});

test('response formatting helpers', () => {
    const data = {
        status: 200,
        body: '{"a":1}',
        binary: false,
        size: 7,
        headers: [{ key: 'Content-Type', value: 'application/json' }],
        redirects: ['http://a -> http://b (302)']
    };
    assert.strictEqual(core.bodyTextFromData(data, true), '{\n  "a": 1\n}');
    assert.strictEqual(core.headersTextFromData(data), 'Content-Type: application/json');
    assert.strictEqual(core.redirectsTextFromData(data), 'http://a -> http://b (302)');
    assert.strictEqual(core.redirectsTextFromData({ redirects: [] }), '（无重定向）');
    assert.ok(core.bodyTextFromData({ binary: true, size: 10, body_base64: 'AAEC' }, false).includes('二进制响应'));
});

console.log('passed: ' + passed);
