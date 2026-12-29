/**
 * terminal.js 纯逻辑与控制器流程单元测试（仅依赖 Node 标准库）
 * 运行: node tests/js/terminal.test.js
 */
const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const TerminalApp = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/terminal.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

async function testAsync(name, fn) {
    try { await fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.stack); process.exitCode = 1; }
}

const flush = () => new Promise(resolve => setTimeout(resolve, 20));

console.log('terminal.test.js');

test('parseState / buildQuery round-trip', () => {
    assert.deepStrictEqual(TerminalApp.parseState(''), { session: '', shell: 'auto', cwd: '' });
    const state = { session: 'abc_123', shell: 'cmd', cwd: 'C:\\work dir' };
    const qs = TerminalApp.buildQuery(state);
    assert.deepStrictEqual(TerminalApp.parseState('?' + qs), state);
    assert.strictEqual(TerminalApp.buildQuery({ session: '', shell: 'auto', cwd: '' }), '');
});

test('clampFontSize bounds invalid and out-of-range values', () => {
    assert.strictEqual(TerminalApp.clampFontSize('abc'), TerminalApp.DEFAULT_FONT_SIZE);
    assert.strictEqual(TerminalApp.clampFontSize(1), TerminalApp.MIN_FONT_SIZE);
    assert.strictEqual(TerminalApp.clampFontSize(99), TerminalApp.MAX_FONT_SIZE);
    assert.strictEqual(TerminalApp.clampFontSize(16), 16);
});

test('encodeText / decodeChunk handle UTF-8 and split multibyte sequences', () => {
    const text = '你好 🦆 echo';
    const encoded = TerminalApp.encodeText(text);
    const bytes = Buffer.from(encoded, 'base64');
    assert.strictEqual(new TextDecoder('utf-8').decode(bytes), text);
    const decoder = new TextDecoder('utf-8');
    const splitAt = 4; // 把「你」的 3 字节与「好」拆开
    const first = TerminalApp.decodeChunk(Buffer.from(bytes.slice(0, splitAt)).toString('base64'), decoder);
    const second = TerminalApp.decodeChunk(Buffer.from(bytes.slice(splitAt)).toString('base64'), decoder);
    assert.strictEqual(first + second, text);
});

test('themeFor returns xterm theme for light/dark', () => {
    assert.ok(TerminalApp.themeFor('light').background);
    assert.notStrictEqual(TerminalApp.themeFor('light').background,
        TerminalApp.themeFor('dark').background);
});

test('shouldLocalEcho only enables local echo for pipe fallback', () => {
    assert.strictEqual(TerminalApp.shouldLocalEcho('pty'), false);
    assert.strictEqual(TerminalApp.shouldLocalEcho('conpty'), false);
    assert.strictEqual(TerminalApp.shouldLocalEcho('pipe'), true);
    assert.strictEqual(TerminalApp.shouldLocalEcho(''), false);
    assert.strictEqual(TerminalApp.isWindows({ navigator: { userAgent: 'Windows NT 10.0' } }), true);
    assert.strictEqual(TerminalApp.isWindows({ navigator: { userAgent: 'Linux x86_64' } }), false);
});

test('localEcho handles printable chars, unicode, backspace, Enter and Ctrl+C', () => {
    const line = [];
    assert.strictEqual(TerminalApp.localEcho('echo ', line), 'echo ');
    assert.strictEqual(TerminalApp.localEcho('你好', line), '你好');
    assert.strictEqual(line.length, 7);
    assert.strictEqual(TerminalApp.localEcho('\x7f', line), '\b \b');
    assert.strictEqual(line.length, 6);
    assert.strictEqual(TerminalApp.localEcho('\x1b[A', line), '');
    assert.strictEqual(TerminalApp.localEcho('\t', line), '');
    assert.strictEqual(TerminalApp.localEcho('\r', line), '\r\n');
    assert.strictEqual(line.length, 0);
    assert.strictEqual(TerminalApp.localEcho('\x03', line), '^C\r\n');
    assert.strictEqual(line.length, 0);
});

test('keyToTerminalData maps embedded keydown fallback and ignores modifiers', () => {
    assert.strictEqual(TerminalApp.keyToTerminalData({ key: 'a' }), 'a');
    assert.strictEqual(TerminalApp.keyToTerminalData({ key: 'Enter' }), '\r');
    assert.strictEqual(TerminalApp.keyToTerminalData({ key: 'Backspace' }), '\x7f');
    assert.strictEqual(TerminalApp.keyToTerminalData({ key: 'Tab' }), '\t');
    assert.strictEqual(TerminalApp.keyToTerminalData({ key: 'a', ctrlKey: true }), '');
    assert.strictEqual(TerminalApp.keyToTerminalData({ key: 'ArrowUp' }), '');
    assert.strictEqual(TerminalApp.isEditableElement({ tagName: 'INPUT' }), true);
    assert.strictEqual(TerminalApp.isEditableElement({ tagName: 'DIV' }), false);
    assert.strictEqual(TerminalApp.isEditableElement(null), false);
});

test('session list pure helpers format, sort, pick fallback and read sidebar state', () => {
    assert.strictEqual(TerminalApp.formatIdle(2), '刚刚活跃');
    assert.strictEqual(TerminalApp.formatIdle(30), '30 秒前活跃');
    assert.strictEqual(TerminalApp.formatIdle(180), '3 分钟前活跃');
    assert.strictEqual(TerminalApp.shortCwd('C:\\work\\duck-rush\\'), 'duck-rush');
    assert.strictEqual(TerminalApp.sessionTitle({ shell: 'cmd', cwd: 'C:\\work\\app' }), 'cmd · app');
    assert.strictEqual(TerminalApp.sessionTitle({ number: 2, shell: 'cmd', cwd: 'C:\\work\\app' }), '#2 cmd · app');
    assert.strictEqual(TerminalApp.sessionTitle({ number: 3, shell: 'auto', cwd: '' }), '#3 终端 · 默认目录');
    const sessions = [
        { session: 'a', number: 1, idle_seconds: 120, exited: false },
        { session: 'b', number: 2, idle_seconds: 3, exited: false },
        { session: 'c', number: 3, idle_seconds: 10, exited: true }
    ];
    // 有编号时按编号稳定排序，不受 idle_seconds 影响
    assert.deepStrictEqual(TerminalApp.sortSessions(sessions).map(s => s.session), ['a', 'b', 'c']);
    assert.deepStrictEqual(TerminalApp.sortSessions([sessions[1], sessions[0]]).map(s => s.session),
        ['a', 'b']);
    // 无编号（旧数据）退回按最近活跃排序
    assert.deepStrictEqual(TerminalApp.sortSessions(
        sessions.map(s => ({ session: s.session, idle_seconds: s.idle_seconds, exited: s.exited }))
    ).map(s => s.session), ['b', 'c', 'a']);
    // 优先选择未退出且最近活跃的会话，跳过已退出的 c
    assert.strictEqual(TerminalApp.pickFallbackSession(sessions, 'b'), 'a');
    assert.strictEqual(TerminalApp.pickFallbackSession(sessions, 'a'), 'b');
    assert.strictEqual(TerminalApp.pickFallbackSession(sessions, 'nope'), 'b');
    // 全部已退出时退而求其次，按最近活跃选择
    assert.strictEqual(TerminalApp.pickFallbackSession(
        [{ session: 'c', idle_seconds: 10, exited: true },
         { session: 'a', idle_seconds: 120, exited: true }], 'none'), 'c');
    const storage = { getItem: k => (k === 'term_sidebar_collapsed' ? '1' : null) };
    assert.deepStrictEqual(TerminalApp.sidebarStateFrom(storage), { collapsed: true, hidden: false });
    assert.deepStrictEqual(TerminalApp.sidebarStateFrom(null), { collapsed: false, hidden: false });
});

function makeStubEnv(initialSessions, search) {
    const backend = new Map();
    let nextId = 1;
    let nextNumber = (initialSessions || []).length + 1;
    (initialSessions || []).forEach((s, idx) => backend.set(s.session, Object.assign({
        number: idx + 1, seq: 0, exited: false, exit_code: null, backend: 'conpty',
        shell: 'cmd', cwd: 'C:\\work', cols: 100, rows: 28, idle_seconds: 0
    }, s)));
    const calls = [];
    const written = [];
    const api = {
        call: spec => {
            calls.push(spec);
            const parts = spec.url.split('?');
            const action = parts[0].split('/').pop();
            const query = new URLSearchParams(parts[1] || '');
            const body = spec.body || {};
            if (action === 'stats') {
                return Promise.resolve({ count: backend.size, sessions: Array.from(backend.values()) });
            }
            if (action === 'open') {
                if (body.shell === 'fail-once' && nextId === 1) {
                    nextId++;
                    return Promise.reject(new Error('终端会话数已达上限 16'));
                }
                const id = 's-' + (nextId++);
                backend.set(id, {
                    session: id, number: nextNumber++, backend: 'conpty', shell: body.shell || 'cmd',
                    cwd: body.cwd || 'C:\\work', cols: body.cols || 100,
                    rows: body.rows || 28, seq: 0, exited: false, idle_seconds: 0
                });
                return Promise.resolve(Object.assign({}, backend.get(id)));
            }
            if (action === 'poll') {
                const s = backend.get(query.get('session'));
                if (!s) { return Promise.reject(new Error('终端会话不存在或已过期 (404)')); }
                return Promise.resolve({
                    seq: 10 + (s.seq || 0), exited: false, exit_code: null,
                    data_b64: TerminalApp.encodeText('> ')
                });
            }
            if (action === 'close') {
                backend.delete(body.session);
                return Promise.resolve({ closed: true });
            }
            return Promise.resolve({ ok: true });
        }
    };
    function FakeTerminal(opts) {
        this.options = Object.assign({}, opts);
        this.cols = 100;
        this.rows = 28;
        this._dataHandler = null;
        this.open = () => {};
        this.reset = () => written.push('RESET');
        this.clear = () => {};
        this.focus = () => {};
        this.write = text => written.push(text);
        this.loadAddon = () => {};
        this.onData = fn => { this._dataHandler = fn; };
    }
    function FakeFitAddon() { this.fit = () => {}; }
    function FakeWebLinksAddon() {}

    const elements = {};
    ['terminal', 'termContainer', 'termWorkspace', 'termSidebar', 'termSidebarTitle',
     'termSessionList', 'termSidebarFoot', 'termStatus', 'termMeta', 'termError',
     'selShell', 'inpCwd', 'btnOpen', 'btnTheme', 'btnNewSession', 'btnSidebarAdd',
     'btnCloseSession', 'btnClear', 'btnFontMinus', 'btnFontPlus', 'btnToggleSidebar',
     'btnSidebarCollapse', 'btnSidebarClose'].forEach(id => {
        const classes = new Set();
        const el = {
            id, value: '', hidden: true, className: '', clientWidth: 800,
            clientHeight: 500, children: [], attrs: {},
            addEventListener: (type, fn) => { el['on' + type] = fn; },
            appendChild: node => el.children.push(node),
            setAttribute: (key, val) => { el.attrs[key] = val; },
            focus: () => {},
            classList: {
                toggle: (cls, on) => { if (on) classes.add(cls); else classes.delete(cls); },
                contains: cls => classes.has(cls)
            }
        };
        let text = '';
        Object.defineProperty(el, 'textContent', {
            get: () => text,
            set: val => { text = String(val); if (text === '') { el.children.length = 0; } }
        });
        elements[id] = el;
    });
    const storageData = {};
    const storage = {
        getItem: k => (Object.prototype.hasOwnProperty.call(storageData, k) ? storageData[k] : null),
        setItem: (k, v) => { storageData[k] = String(v); }
    };
    const brandEl = { innerHTML: '', textContent: '', className: 'tb-brand' };
    const doc = {
        readyState: 'complete',
        activeElement: { tagName: 'BODY' },
        docListeners: {},
        querySelector: sel => (sel === '.tb-brand' ? brandEl : null),
        addEventListener: (type, fn) => { doc.docListeners[type] = fn; },
        documentElement: {
            attrs: {},
            getAttribute: () => 'light',
            setAttribute: (key, val) => { doc.documentElement.attrs[key] = val; }
        },
        getElementById: id => elements[id] || null,
        createElement: () => {
            const node = {
                value: '', textContent: '', className: '', attrs: {}, children: [],
                addEventListener(type, fn) { node['on' + type] = fn; },
                appendChild: child => node.children.push(child),
                setAttribute: (key, val) => { node.attrs[key] = val; }
            };
            return node;
        }
    };
    const win = {
        document: doc, location: { pathname: '/pages/terminal.html', search: search || '' },
        history: { replaceState: () => {} },
        navigator: { userAgent: 'Windows NT 10.0' },
        parent: null, localStorage: storage,
        addEventListener: () => {},
        setTimeout: (fn, ms) => {
            const id = setTimeout(fn, 0);
            if (id.unref) { id.unref(); }
            return id;
        },
        clearTimeout: id => clearTimeout(id),
        setInterval: fn => {
            const id = setTimeout(fn, 100000);
            if (id.unref) { id.unref(); }
            return id;
        },
        clearInterval: id => clearTimeout(id),
        TerminalApp: undefined
    };
    const controller = TerminalApp.createController({
        win, doc, api, storage, TerminalCtor: FakeTerminal,
        FitAddonCtor: FakeFitAddon, WebLinksAddonCtor: FakeWebLinksAddon
    });
    return { controller, calls, written, elements, win, doc, api, backend, storageData, brandEl };
}

test('normalizeCwd and pickSessionByCwd match existing non-exited session', () => {
    assert.strictEqual(TerminalApp.normalizeCwd('C:\\work\\app\\'), 'c:\\work\\app');
    assert.strictEqual(TerminalApp.normalizeCwd('/home/duck/'), '/home/duck');
    const sessions = [
        { session: 's-old', cwd: 'C:\\work\\app', idle_seconds: 60, exited: false },
        { session: 's-fresh', cwd: 'C:\\work\\app\\', idle_seconds: 2, exited: false },
        { session: 's-exited', cwd: 'C:\\work\\app', idle_seconds: 1, exited: true },
        { session: 's-other', cwd: 'C:\\work\\other', idle_seconds: 0, exited: false }
    ];
    assert.strictEqual(TerminalApp.pickSessionByCwd(sessions, 'C:\\work\\app'), 's-fresh');
    assert.strictEqual(TerminalApp.pickSessionByCwd(sessions, '/home/missing'), '');
    assert.strictEqual(TerminalApp.pickSessionByCwd(sessions, ''), '');
});

testAsync('controller reuses matching cwd session or opens new one for ?cwd=', async () => {
    const env = makeStubEnv([
        { session: 's-other', cwd: 'C:\\work\\other', idle_seconds: 2 },
        { session: 's-target', cwd: 'C:\\work\\dest', idle_seconds: 30 }
    ], '?cwd=' + encodeURIComponent('C:\\work\\dest'));
    env.controller.start();
    await flush();
    assert.strictEqual(env.controller.getState().session, 's-target');
    assert.strictEqual(env.elements.inpCwd.value, 'C:\\work\\dest');
    assert.ok(!env.calls.some(c => c.url.split('?')[0].endsWith('/open')));

    const env2 = makeStubEnv([
        { session: 's-other', cwd: 'C:\\work\\other', idle_seconds: 2 }
    ], '?cwd=' + encodeURIComponent('C:\\work\\new-dir'));
    env2.controller.start();
    await flush();
    const open = env2.calls.find(c => c.url.split('?')[0].endsWith('/open'));
    assert.ok(open, 'must open a new session with requested cwd');
    assert.strictEqual(open.body.cwd, 'C:\\work\\new-dir');
    assert.strictEqual(env2.controller.getState().session, 's-1');
});

testAsync('controller opens session, streams output, sends input, resizes and closes', async () => {
    const env = makeStubEnv();
    env.controller.start();
    await flush();
    const actions = () => env.calls.map(c => c.url.split('?')[0].split('/').pop());
    assert.ok(actions().includes('open'));
    assert.ok(actions().includes('poll'));
    assert.ok(env.calls.some(c => c.url.includes('/poll?session=s-1')));
    assert.strictEqual(env.controller.getState().session, 's-1');
    assert.ok(env.written.includes('> '));
    assert.strictEqual(env.elements.termSessionList.children.length, 1);
    await env.controller.sendData('echo hi\r');
    const inputCall = env.calls.find(c => c.url.split('?')[0].endsWith('/input'));
    assert.ok(inputCall);
    assert.strictEqual(new TextDecoder().decode(Buffer.from(inputCall.body.data_b64, 'base64')),
        'echo hi\r');
    await env.controller.resize(120, 36);
    assert.ok(env.calls.some(c => c.url.split('?')[0].endsWith('/resize') && c.body.cols === 120));
    await env.controller.closeSession();
    assert.ok(actions().includes('close'));
});

testAsync('session list reconnects preferred session, switches, closes items and creates new', async () => {
    const env = makeStubEnv([
        { session: 's-A', idle_seconds: 5, cwd: 'C:\\work\\alpha' },
        { session: 's-B', idle_seconds: 60, cwd: 'C:\\work\\beta' }
    ], '?session=s-B');
    env.controller.start();
    await flush();
    assert.strictEqual(env.controller.getState().session, 's-B');
    assert.strictEqual(env.elements.termSessionList.children.length, 2);
    assert.strictEqual(env.elements.termSidebarTitle.textContent, '会话列表 (2)');

    env.controller.attachSession('s-A');
    await flush();
    assert.strictEqual(env.controller.getState().session, 's-A');
    assert.ok(env.calls.some(c => c.url.includes('/poll?session=s-A')));

    await env.controller.closeSessionById('s-B');
    await flush();
    assert.strictEqual(env.backend.has('s-B'), false);
    assert.strictEqual(env.elements.termSessionList.children.length, 1);
    assert.strictEqual(env.controller.getState().session, 's-A');

    await env.controller.closeSessionById('s-A');
    await flush();
    assert.strictEqual(env.backend.size, 1); // 关闭最后一个后自动创建新会话
    assert.ok(env.controller.getState().session.startsWith('s-'));
});

testAsync('session list keeps number order and highlight follows switched session', async () => {
    const env = makeStubEnv([
        { session: 's-A', number: 1, idle_seconds: 5, cwd: 'C:\\work\\alpha' },
        { session: 's-B', number: 2, idle_seconds: 60, cwd: 'C:\\work\\beta' }
    ], '?session=s-A');
    env.controller.start();
    await flush();
    const items = () => env.elements.termSessionList.children;
    assert.strictEqual(env.controller.getState().session, 's-A');
    // 重连已有会话后应立即高亮当前会话
    assert.ok(items()[0].className.includes('is-active'));
    assert.ok(!items()[1].className.includes('is-active'));
    const names = items().map(li => li.children[0].children[1].children[0].textContent);
    assert.deepStrictEqual(names, ['#1 cmd · alpha', '#2 cmd · beta']);

    // 点击第二项切换终端：选中效果应移动到第二项
    items()[1].children[0].onclick();
    await flush();
    assert.strictEqual(env.controller.getState().session, 's-B');
    assert.ok(!items()[0].className.includes('is-active'));
    assert.ok(items()[1].className.includes('is-active'));

    // 当前会话变为最活跃（idle_seconds 最小）后刷新：列表顺序稳定，选中仍在第二项
    env.backend.get('s-B').idle_seconds = 0;
    await env.controller.refreshSessions();
    assert.deepStrictEqual(env.controller.getState().sessions, ['s-A', 's-B']);
    assert.ok(!items()[0].className.includes('is-active'));
    assert.ok(items()[1].className.includes('is-active'));
});

testAsync('sidebar supports collapse, hide and reopen via toolbar', async () => {
    const env = makeStubEnv();
    env.controller.start();
    await flush();
    assert.deepStrictEqual(env.controller.getState().sidebar, { collapsed: false, hidden: false });

    env.elements.btnSidebarCollapse.onclick();
    assert.strictEqual(env.elements.termSidebar.classList.contains('is-collapsed'), true);
    assert.ok(env.elements.btnSidebarCollapse.innerHTML.includes('<svg'), 'collapse button uses SVG icon');
    assert.ok(env.elements.btnSidebarCollapse.innerHTML.includes('M9 18l6-6-6-6'), 'uses chevronRight when collapsed');
    assert.strictEqual(env.elements.btnSidebarCollapse.title, '展开会话列表');
    assert.strictEqual(env.storageData.term_sidebar_collapsed, '1');

    env.elements.btnSidebarClose.onclick();
    assert.strictEqual(env.elements.termSidebar.classList.contains('is-hidden'), true);
    assert.strictEqual(env.storageData.term_sidebar_hidden, '1');

    env.elements.btnToggleSidebar.onclick();
    assert.strictEqual(env.elements.termSidebar.classList.contains('is-hidden'), false);
    assert.strictEqual(env.storageData.term_sidebar_hidden, '0');
});

testAsync('input batches printable keys, flushes Enter immediately and falls back when unfocused', async () => {
    const env = makeStubEnv();
    env.controller.start();
    await flush();
    const inputCalls = () => env.calls.filter(c => c.url.split('?')[0].endsWith('/input'));
    assert.strictEqual(inputCalls().length, 0);

    env.controller.sendData('e');
    env.controller.sendData('c');
    env.controller.sendData('h');
    assert.strictEqual(inputCalls().length, 0);
    await env.controller.sendData('o\r');
    const batched = inputCalls();
    assert.strictEqual(batched.length, 1);
    assert.strictEqual(new TextDecoder().decode(Buffer.from(batched[0].body.data_b64, 'base64')),
        'echo\r');

    // 模拟内嵌 WebView 未把焦点落在 xterm textarea 时的键盘事件
    let prevented = false;
    env.doc.docListeners.keydown({
        key: 'x', target: { tagName: 'BODY' }, preventDefault: () => { prevented = true; }
    });
    env.doc.docListeners.keydown({
        key: 'Enter', target: { tagName: 'BODY' }, preventDefault: () => { prevented = true; }
    });
    await new Promise(resolve => setTimeout(resolve, TerminalApp.INPUT_FLUSH_MS + 20));
    const all = inputCalls().map(c => new TextDecoder().decode(Buffer.from(c.body.data_b64, 'base64')));
    assert.strictEqual(prevented, true);
    assert.strictEqual(all[1], 'x\r');

    // 表单输入框中的按键不应被转发到终端
    env.doc.docListeners.keydown({ key: 'z', target: { tagName: 'INPUT' }, preventDefault: () => {} });
    await new Promise(resolve => setTimeout(resolve, TerminalApp.INPUT_FLUSH_MS + 20));
    assert.strictEqual(inputCalls().length, 2);
});

testAsync('openSession keeps other sessions and retries once on limit error', async () => {
    const env = makeStubEnv([{ session: 's-existing', idle_seconds: 3 }]);
    env.elements.selShell.value = 'fail-once';
    env.controller.start();
    await flush();
    assert.strictEqual(env.controller.getState().session, 's-existing');
    // 首次 open 报上限 → 刷新列表并重试成功，且不关闭已有会话
    const opened = await env.controller.openSession();
    assert.ok(opened && opened.session);
    assert.strictEqual(env.backend.has('s-existing'), true);
    assert.strictEqual(env.controller.getState().session, opened.session);
});

test('built-in SVG icons render with currentColor', () => {
    assert.ok(Object.keys(TerminalApp.ICONS).length >= 9);
    Object.keys(TerminalApp.ICONS).forEach(name => {
        const svg = TerminalApp.iconSvg(name);
        assert.ok(svg.startsWith('<svg'), 'icon ' + name + ' not svg');
        assert.ok(svg.includes('stroke="currentColor"'), 'icon ' + name + ' must inherit color');
    });
    assert.strictEqual(TerminalApp.iconSvg('unknown'), '');
});

testAsync('controller renders SVG icons in brand, toolbar, sidebar and theme toggle', async () => {
    const env = makeStubEnv([{ session: 's-1', idle_seconds: 1 }]);
    env.controller.start();
    await flush();
    assert.ok(env.brandEl.innerHTML.includes('<svg'), 'brand uses SVG');
    assert.ok(env.brandEl.innerHTML.includes('Web 终端'));
    ['btnToggleSidebar', 'btnNewSession', 'btnClear', 'btnCloseSession', 'btnTheme',
     'btnSidebarAdd', 'btnSidebarCollapse', 'btnSidebarClose'].forEach(id => {
        assert.ok(env.elements[id].innerHTML.includes('<svg'), id + ' uses SVG');
    });
    assert.ok(env.elements.btnTheme.innerHTML.includes('M21 12.8A9'), 'moon icon in light theme');
    assert.ok(env.elements.btnSidebarCollapse.innerHTML.includes('M15 18l-6-6'), 'chevronLeft when expanded');
    const closeBtn = env.elements.termSessionList.children[0].children[1];
    assert.ok(closeBtn.innerHTML.includes('<svg'), 'session close uses SVG');
    env.controller.setTheme('dark');
    assert.ok(env.elements.btnTheme.innerHTML.includes('circle cx="12" cy="12" r="4"'),
        'sun icon in dark theme');
});

test('terminal page uses SVG favicon and emoji-free topbar config', () => {
    const fs = require('fs');
    const html = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/pages/terminal.html'), 'utf8');
    assert.ok(html.includes('rel="icon" href="data:image/svg+xml,'), 'SVG favicon');
    const m = html.match(/data-topbar='([^']+)'/);
    assert.ok(m, 'data-topbar config');
    assert.ok(!/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(m[1]), 'no emoji in topbar config');
});
