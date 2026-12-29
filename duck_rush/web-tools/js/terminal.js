/**
 * 基于 xterm.js 的 Web 终端：通过 /api/terminal/* 进程内接口维持持久化 shell 会话。
 *
 * - 左侧会话列表展示后端全部会话，支持新建、切换、单独关闭，以及折叠/隐藏面板；
 * - 输出按字节游标 seq 长轮询增量拉取，输入经串行队列保证顺序；
 * - 会话 id / shell / cwd 同步到 URL 查询参数，刷新页面可自动重连；
 * - 支持 FitAddon 自适应尺寸、WebLinksAddon、明暗主题与字号调节；
 * - ConPTY 与 POSIX PTY 原生回显按键；仅匿名管道降级模式由前端做本地回显。
 *
 * 纯逻辑函数同时导出到 window.TerminalApp 与 module.exports，便于 Node 单元测试。
 */
(function (global) {
    'use strict';

    var API_BASE = '/api/terminal';
    var DEFAULT_FONT_SIZE = 14;
    var MIN_FONT_SIZE = 10;
    var MAX_FONT_SIZE = 24;
    var POLL_TIMEOUT = 5;           // 秒，与后端 MAX_POLL_TIMEOUT 对应
    var POLL_RETRY_MS = 1500;
    var SESSION_REFRESH_MS = 3000;
    var INPUT_FLUSH_MS = 25;        // 毫秒，合并同一输入突发，避免每键一个 HTTP 请求
    var INPUT_TIMEOUT_MS = 8000;    // 毫秒，单次输入请求超时后置为失败并继续后续输入

    /** 内置 SVG 图标路径（24x24 viewBox，线性描边，继承 currentColor）。 */
    var ICONS = {
        terminal: '<rect x="3" y="4" width="18" height="16" rx="2"/>' +
            '<path d="M7 9l3 3-3 3"/><path d="M12 15h5"/>',
        menu: '<path d="M4 6h16"/><path d="M4 12h16"/><path d="M4 18h16"/>',
        plus: '<path d="M12 5v14"/><path d="M5 12h14"/>',
        moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
        sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/>' +
            '<path d="M4.9 4.9l1.4 1.4"/><path d="M17.7 17.7l1.4 1.4"/>' +
            '<path d="M2 12h2"/><path d="M20 12h2"/>' +
            '<path d="M4.9 19.1l1.4-1.4"/><path d="M17.7 6.3l1.4-1.4"/>',
        close: '<path d="M18 6L6 18"/><path d="M6 6l12 12"/>',
        clear: '<path d="M4 7h16"/><path d="M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>' +
            '<path d="M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12"/>',
        chevronLeft: '<path d="M15 18l-6-6 6-6"/>',
        chevronRight: '<path d="M9 18l6-6-6-6"/>'
    };

    /** 生成 currentColor 线性 SVG 图标（纯函数，便于 Node 单测）。 */
    function iconSvg(name, cls) {
        var paths = Object.prototype.hasOwnProperty.call(ICONS, name) ? ICONS[name] : '';
        if (!paths) { return ''; }
        return '<svg class="' + (cls || 'term-svg') + '" viewBox="0 0 24 24" fill="none" ' +
            'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" ' +
            'stroke-linejoin="round" aria-hidden="true" focusable="false">' + paths + '</svg>';
    }

    /** 把图标与文字一起写入按钮，保留原有文字标签。 */
    function setButtonContent(el, iconName, label) {
        if (!el) { return; }
        el.innerHTML = iconSvg(iconName) + (label ? '<span class="term-btn-label">' + label + '</span>' : '');
    }

    function clampFontSize(value) {
        var num = parseInt(value, 10);
        if (isNaN(num)) { return DEFAULT_FONT_SIZE; }
        return Math.max(MIN_FONT_SIZE, Math.min(MAX_FONT_SIZE, num));
    }

    /** 解析 URL 中的会话定位状态。 */
    function parseState(search) {
        var params = new URLSearchParams(String(search || '').replace(/^\?/, ''));
        return {
            session: params.get('session') || '',
            shell: params.get('shell') || 'auto',
            cwd: params.get('cwd') || ''
        };
    }

    /** 由状态构造稳定的查询串（不含前置 ?），省略默认值。 */
    function buildQuery(state) {
        var s = state || {};
        var params = new URLSearchParams();
        if (s.session) { params.set('session', s.session); }
        if (s.shell && s.shell !== 'auto') { params.set('shell', s.shell); }
        if (s.cwd) { params.set('cwd', s.cwd); }
        return params.toString();
    }

    function bytesToBase64(bytes) {
        var binary = '';
        for (var i = 0; i < bytes.length; i++) { binary += String.fromCharCode(bytes[i]); }
        return global.btoa(binary);
    }

    function base64ToBytes(b64) {
        var binary = global.atob(String(b64 || ''));
        var out = new Uint8Array(binary.length);
        for (var i = 0; i < binary.length; i++) { out[i] = binary.charCodeAt(i); }
        return out;
    }

    /** 把前端字符串编码成 UTF-8 base64（xterm onData 可能包含多字节中文）。 */
    function encodeText(text) {
        var bytes = new TextEncoder().encode(String(text === null || text === undefined ? '' : text));
        return bytesToBase64(bytes);
    }

    /** 解码一段增量输出；传入同一个 decoder 可正确处理跨包截断的多字节字符。 */
    function decodeChunk(b64, decoder) {
        var bytes = base64ToBytes(b64);
        if (decoder) { return decoder.decode(bytes, { stream: true }); }
        return new TextDecoder('utf-8').decode(bytes);
    }

    /** 返回 xterm.js 的明暗主题配色。 */
    function themeFor(mode) {
        if (mode === 'dark') {
            return {
                background: '#0d1017',
                foreground: '#dbe4f3',
                cursor: '#9b84ff',
                cursorAccent: '#0d1017',
                selectionBackground: 'rgba(155, 132, 255, 0.32)',
                black: '#1c2230',
                red: '#f87171',
                green: '#4ade80',
                yellow: '#facc15',
                blue: '#60a5fa',
                magenta: '#c084fc',
                cyan: '#22d3ee',
                white: '#e2e8f0',
                brightBlack: '#64748b',
                brightRed: '#fb923c',
                brightGreen: '#86efac',
                brightYellow: '#fde047',
                brightBlue: '#93c5fd',
                brightMagenta: '#d8b4fe',
                brightCyan: '#67e8f9',
                brightWhite: '#f8fafc'
            };
        }
        return {
            background: '#141820',
            foreground: '#d7e0f0',
            cursor: '#a78bfa',
            cursorAccent: '#141820',
            selectionBackground: 'rgba(167, 139, 250, 0.35)',
            black: '#1e2430',
            red: '#f87171',
            green: '#4ade80',
            yellow: '#facc15',
            blue: '#60a5fa',
            magenta: '#c084fc',
            cyan: '#22d3ee',
            white: '#e2e8f0',
            brightBlack: '#64748b',
            brightRed: '#fb923c',
            brightGreen: '#86efac',
            brightYellow: '#fde047',
            brightBlue: '#93c5fd',
            brightMagenta: '#d8b4fe',
            brightCyan: '#67e8f9',
            brightWhite: '#f8fafc'
        };
    }

    /** 依据 navigator 粗略判断是否为 Windows 平台（供 shell 选项与默认回显策略使用）。 */
    function isWindows(win) {
        var nav = win && win.navigator;
        var info = nav ? String(nav.platform || '') + ' ' + String(nav.userAgent || '') :
            String(typeof navigator !== 'undefined' ? navigator.userAgent || '' : '');
        return /win/i.test(info);
    }

    /** 仅匿名管道降级模式没有终端回显；ConPTY 与 POSIX PTY 均由内核/伪终端回显。 */
    function shouldLocalEcho(backend) {
        return backend === 'pipe';
    }

    /**
     * 计算本地回显内容，并原地维护当前行字符数（line 为长度数组，便于测试）。
     * 返回需要写入 xterm 的字符串，空串表示不回显。
     */
    function localEcho(data, line) {
        var s = String(data === null || data === undefined ? '' : data);
        var buf = Array.isArray(line) ? line : [];
        if (s === '\r' || s === '\r\n' || s === '\n') {
            buf.length = 0;
            return '\r\n';
        }
        if (s === '\x03') {
            buf.length = 0;
            return '^C\r\n';
        }
        if (s === '\x7f' || s === '\b') {
            if (buf.length > 0) { buf.pop(); return '\b \b'; }
            return '';
        }
        // 转义序列、Tab 与控制键由 shell 自行处理，不本地回显
        if (!s || s.indexOf('\x1b') >= 0 || /[\x00-\x1f]/.test(s)) { return ''; }
        var chars = Array.from(s);
        for (var i = 0; i < chars.length; i++) { buf.push(chars[i]); }
        return s;
    }

    /** 把失焦场景下的 keydown 映射为终端按键流；返回空串表示不接管。 */
    function keyToTerminalData(event) {
        var e = event || {};
        if (e.ctrlKey || e.metaKey || e.altKey) { return ''; }
        if (e.key === 'Enter') { return '\r'; }
        if (e.key === 'Backspace') { return '\x7f'; }
        if (e.key === 'Tab') { return '\t'; }
        if (typeof e.key === 'string' && e.key.length === 1) { return e.key; }
        return '';
    }

    /** 判断元素是否为可编辑表单控件。 */
    function isEditableElement(el) {
        if (!el) { return false; }
        var tag = String(el.tagName || '').toUpperCase();
        return tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA';
    }

    /** 把 idle_seconds 格式化为简短中文相对时间。 */
    function formatIdle(seconds) {
        var n = Math.max(0, Number(seconds) || 0);
        if (n < 10) { return '刚刚活跃'; }
        if (n < 60) { return Math.floor(n) + ' 秒前活跃'; }
        if (n < 3600) { return Math.floor(n / 60) + ' 分钟前活跃'; }
        return Math.floor(n / 3600) + ' 小时前活跃';
    }

    /** 取工作目录的最后一段作为会话标题；无法解析时使用原路径。 */
    function shortCwd(cwd) {
        var text = String(cwd || '').replace(/[\\/]+$/, '');
        if (!text) { return '默认目录'; }
        var parts = text.split(/[\\/]/);
        return parts[parts.length - 1] || text;
    }

    function sessionTitle(item) {
        var shell = (item && item.shell) || 'auto';
        var base = (shell === 'auto' ? '终端' : shell) + ' · ' + shortCwd(item && item.cwd);
        var number = Number(item && item.number);
        return isFinite(number) && number > 0 ? '#' + number + ' ' + base : base;
    }

    /**
     * 会话列表按创建编号升序排列，保证顺序稳定（不随活跃时间跳动，
     * 否则选中项会一直滑到第一行）；缺少编号时退回最近活跃优先。
     */
    function sortSessions(sessions) {
        return (Array.isArray(sessions) ? sessions : []).map(function (item, index) {
            return { item: item || {}, index: index };
        }).sort(function (a, b) {
            var na = Number(a.item.number);
            var nb = Number(b.item.number);
            var hasA = isFinite(na) && na > 0;
            var hasB = isFinite(nb) && nb > 0;
            if (hasA && hasB && na !== nb) { return na - nb; }
            if (hasA !== hasB) { return hasA ? -1 : 1; }
            var idle = (Number(a.item.idle_seconds) || 0) - (Number(b.item.idle_seconds) || 0);
            return idle !== 0 ? idle : a.index - b.index;
        }).map(function (wrap) { return wrap.item; });
    }

    /** 按最近活跃优先排序（idle_seconds 升序）。 */
    function sortByRecent(sessions) {
        return (Array.isArray(sessions) ? sessions : []).slice().sort(function (a, b) {
            return (Number(a.idle_seconds) || 0) - (Number(b.idle_seconds) || 0);
        });
    }

    /** 归一化目录路径用于比较（去掉尾部斜杠并忽略 Windows 大小写差异）。 */
    function normalizeCwd(cwd) {
        return String(cwd || '').replace(/[\\/]+$/, '').toLowerCase();
    }

    /** 从已有未退出会话中挑选工作目录与目标一致的最近活跃会话。 */
    function pickSessionByCwd(sessions, cwd) {
        var target = normalizeCwd(cwd);
        if (!target) { return ''; }
        var list = sortByRecent(sessions);
        for (var i = 0; i < list.length; i++) {
            var item = list[i];
            if (item && item.session && !item.exited && normalizeCwd(item.cwd) === target) {
                return item.session;
            }
        }
        return '';
    }

    /** 在排除当前会话后挑选下一个可附着的会话（优先未退出）。 */
    function pickFallbackSession(sessions, excludeId) {
        var list = (Array.isArray(sessions) ? sessions : []).filter(function (s) {
            return s && s.session && s.session !== excludeId;
        }).sort(function (a, b) {
            return (Number(a.idle_seconds) || 0) - (Number(b.idle_seconds) || 0);
        });
        var alive = list.filter(function (s) { return !s.exited; });
        return (alive[0] || list[0] || {}).session || '';
    }

    /** 读取侧栏折叠/隐藏状态；存储不可用时回退默认展开。 */
    function sidebarStateFrom(storage) {
        var get = function (key) {
            try { return storage ? storage.getItem(key) : null; } catch (e) { return null; }
        };
        return {
            collapsed: get('term_sidebar_collapsed') === '1',
            hidden: get('term_sidebar_hidden') === '1'
        };
    }

    function createController(options) {
        var opts = options || {};
        var win = opts.win || global;
        var doc = opts.doc || (win && win.document);
        var api = opts.api || (win && win.DuckCgi);
        var TerminalCtor = opts.TerminalCtor || (win && win.Terminal);
        var FitCtor = opts.FitAddonCtor || (win && win.FitAddon && win.FitAddon.FitAddon);
        var WebLinksCtor = opts.WebLinksAddonCtor ||
            (win && win.WebLinksAddon && win.WebLinksAddon.WebLinksAddon);
        var byId = function (id) { return doc.getElementById(id); };

        var state = parseState(win.location && win.location.search);
        var fontSize = clampFontSize(opts.fontSize || DEFAULT_FONT_SIZE);
        var themeMode = opts.theme ||
            (doc.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light');
        var term = null;
        var fitAddon = null;
        var sessionId = '';
        var seq = 0;
        var closed = false;
        var polling = false;
        var autoReopened = false;
        var opening = false;
        var pollGen = 0;
        var sessions = [];
        var knownSessionIds = {};
        var refreshing = false;
        var refreshTimer = null;
        var decoder = new TextDecoder('utf-8');
        var lineChars = [];
        var inputQueue = Promise.resolve();
        var pendingInput = '';
        var inputTimer = null;
        var resizeTimer = null;
        var lastResizeKey = '';
        var lastPollAt = 0;
        var sidebar = sidebarStateFrom(opts.storage || (function () {
            try { return win.localStorage; } catch (e) { return null; }
        })());

        var els = {
            viewport: byId('terminal'),
            container: byId('termContainer'),
            workspace: byId('termWorkspace'),
            sidebar: byId('termSidebar'),
            sidebarTitle: byId('termSidebarTitle'),
            sessionList: byId('termSessionList'),
            sidebarFoot: byId('termSidebarFoot'),
            status: byId('termStatus'),
            meta: byId('termMeta'),
            error: byId('termError'),
            shell: byId('selShell'),
            cwd: byId('inpCwd'),
            btnOpen: byId('btnOpen'),
            btnTheme: byId('btnTheme'),
            btnNewSession: byId('btnNewSession'),
            btnCloseSession: byId('btnCloseSession'),
            btnClear: byId('btnClear'),
            btnFontMinus: byId('btnFontMinus'),
            btnFontPlus: byId('btnFontPlus'),
            btnToggleSidebar: byId('btnToggleSidebar'),
            btnSidebarAdd: byId('btnSidebarAdd'),
            btnSidebarCollapse: byId('btnSidebarCollapse'),
            btnSidebarClose: byId('btnSidebarClose')
        };

        function setStatus(text) {
            if (els.status) { els.status.textContent = text; }
        }
        function showError(message, kind) {
            if (els.error) {
                els.error.textContent = message || '';
                els.error.hidden = !message;
                els.error.className = 'term-error' + (kind === 'info' ? ' is-info' : '');
            }
        }
        function syncUrl() {
            if (!win.history || !win.history.replaceState || !win.location) { return; }
            state.session = sessionId;
            var params = new URLSearchParams(buildQuery(state));
            // 仅保留免登录 URL 自身携带的 token，避免 replaceState 抹掉后
            // Cookie 不可用时被拦截；干净地址不主动把缓存令牌写回地址栏
            var hadToken = /[?&]token=/.test((win.location && win.location.search) || '');
            var token = hadToken && api && api.currentToken ? api.currentToken(win) : '';
            if (token) { params.set('token', token); }
            var qs = params.toString();
            var path = win.location.pathname || '';
            try {
                win.history.replaceState(null, '', path + (qs ? '?' + qs : ''));
            } catch (e) {}
        }
        function updateMeta(backend, cols, rows) {
            if (els.meta) {
                var parts = [];
                if (backend) { parts.push('后端: ' + backend); }
                if (cols && rows) { parts.push(cols + '×' + rows); }
                if (sessions.length) { parts.push('会话 ' + sessions.length); }
                els.meta.textContent = parts.join(' · ');
            }
        }
        function call(action, method, params, body) {
            var url = API_BASE + '/' + action;
            if (params) {
                var query = new URLSearchParams();
                Object.keys(params).forEach(function (key) {
                    if (params[key] !== null && params[key] !== undefined) {
                        query.append(key, params[key]);
                    }
                });
                var qs = query.toString();
                if (qs) { url += '?' + qs; }
            }
            var spec = { url: url, method: method || 'POST' };
            if (body !== undefined) { spec.body = body; }
            return api.call(spec);
        }
        function applyTheme(mode) {
            themeMode = mode === 'dark' ? 'dark' : 'light';
            if (doc.documentElement) {
                doc.documentElement.setAttribute('data-theme', themeMode);
            }
            if (term) { term.options.theme = themeFor(themeMode); }
            if (els.btnTheme) {
                var dark = themeMode === 'dark';
                setButtonContent(els.btnTheme, dark ? 'sun' : 'moon', dark ? '浅色' : '深色');
            }
        }
        function fit() {
            if (!term || !fitAddon || !els.viewport) { return; }
            if (!els.viewport.clientWidth || !els.viewport.clientHeight) { return; }
            try {
                fitAddon.fit();
                resize(term.cols, term.rows);
            } catch (e) {}
        }
        function resize(cols, rows) {
            if (!sessionId || closed) { return Promise.resolve(); }
            var key = sessionId + ':' + cols + 'x' + rows;
            if (key === lastResizeKey) { return Promise.resolve(); }
            lastResizeKey = key;
            return call('resize', 'POST', null, {
                session: sessionId, cols: cols, rows: rows
            }).then(function (data) {
                updateMeta(null, data.cols, data.rows);
            }).catch(function () { lastResizeKey = ''; });
        }
        function scheduleResize() {
            if (resizeTimer) { win.clearTimeout(resizeTimer); }
            resizeTimer = win.setTimeout(fit, 120);
        }
        function persistSidebar() {
            try {
                var storage = win.localStorage;
                if (storage) {
                    storage.setItem('term_sidebar_collapsed', sidebar.collapsed ? '1' : '0');
                    storage.setItem('term_sidebar_hidden', sidebar.hidden ? '1' : '0');
                }
            } catch (e) {}
        }
        function applySidebarMode() {
            if (els.sidebar) {
                if (els.sidebar.classList) {
                    els.sidebar.classList.toggle('is-collapsed', sidebar.collapsed);
                    els.sidebar.classList.toggle('is-hidden', sidebar.hidden);
                }
            }
            if (els.btnSidebarCollapse) {
                els.btnSidebarCollapse.innerHTML = iconSvg(sidebar.collapsed ? 'chevronRight' : 'chevronLeft');
                els.btnSidebarCollapse.title = sidebar.collapsed ? '展开会话列表' : '折叠会话列表';
                els.btnSidebarCollapse.setAttribute('aria-label', els.btnSidebarCollapse.title);
            }
            if (els.btnToggleSidebar) {
                setButtonContent(els.btnToggleSidebar, 'menu', sidebar.hidden ? '显示列表' : '会话列表');
            }
            persistSidebar();
            scheduleResize();
        }
        function makeEl(tag, className, text) {
            var el = doc.createElement(tag);
            if (className) { el.className = className; }
            if (text !== undefined && text !== null) { el.textContent = String(text); }
            return el;
        }
        function renderSessionList() {
            if (!els.sessionList) { return; }
            if (els.sidebarTitle) {
                els.sidebarTitle.textContent = '会话列表 (' + sessions.length + ')';
            }
            if (els.sidebarFoot) {
                els.sidebarFoot.textContent = '点击会话切换 · 可关闭单个会话';
            }
            els.sessionList.textContent = '';
            if (!sessions.length) {
                els.sessionList.appendChild(makeEl('div', 'term-session-empty', '暂无会话，点击「新会话」新建'));
                return;
            }
            sessions.forEach(function (item) {
                var active = item.session === sessionId;
                var li = makeEl('div', 'term-session-item' +
                    (active ? ' is-active' : '') + (item.exited ? ' is-exited' : ''));
                li.setAttribute('role', 'listitem');

                var select = makeEl('button', 'term-session-select');
                select.type = 'button';
                select.title = item.cwd || '';
                select.appendChild(makeEl('span', 'term-session-dot'));
                var info = makeEl('span', 'term-session-info');
                info.appendChild(makeEl('span', 'term-session-name', sessionTitle(item)));
                info.appendChild(makeEl('span', 'term-session-sub',
                    (item.exited ? '已退出 · ' : (item.backend || '') + ' · ') +
                    formatIdle(item.idle_seconds)));
                select.appendChild(info);
                select.addEventListener('click', function () {
                    if (item.session !== sessionId) { attachSession(item.session); }
                    else if (term) { term.focus(); }
                });
                li.appendChild(select);

                var closeBtn = makeEl('button', 'term-session-close');
                closeBtn.type = 'button';
                closeBtn.title = '关闭此会话';
                closeBtn.setAttribute('aria-label', '关闭此会话');
                closeBtn.innerHTML = iconSvg('close');
                closeBtn.addEventListener('click', function (e) {
                    if (e && e.stopPropagation) { e.stopPropagation(); }
                    closeSessionById(item.session);
                });
                li.appendChild(closeBtn);
                els.sessionList.appendChild(li);
            });
            updateMeta(null, term && term.cols, term && term.rows);
        }

        function attachOrCreate(preferredId) {
            if (preferredId) {
                sessionId = String(preferredId);
                return searchExistingSession();
            }
            var candidate = (sessions.filter(function (s) { return !s.exited; })[0] || {}).session || '';
            if (candidate) {
                attachSession(candidate);
                return Promise.resolve();
            }
            return openSession();
        }

        function refreshSessions() {
            if (closed || refreshing) { return Promise.resolve(); }
            // 内嵌面板尺寸变化偶尔不会触发 ResizeObserver，定期兜底校正终端尺寸
            fit();
            refreshing = true;
            return call('stats', 'GET').then(function (data) {
                refreshing = false;
                if (closed) { return; }
                var list = sortSessions(data && data.sessions);
                var before = Object.keys(knownSessionIds);
                sessions = list;
                knownSessionIds = {};
                list.forEach(function (s) { knownSessionIds[s.session] = true; });
                renderSessionList();
                if (sessionId && before.length && !knownSessionIds[sessionId] && !opening) {
                    var next = pickFallbackSession(sessions, sessionId);
                    showError('当前会话已失效，已自动切换。', 'info');
                    if (next) { attachSession(next); }
                    else { openSession(); }
                }
            }).catch(function () {
                refreshing = false;
            });
        }

        function scheduleNextPoll() {
            // 防止异常快速的轮询响应形成微任务饥饿（正常长轮询耗时 > 30ms 不受影响）
            var wait = 30 - (Date.now() - lastPollAt);
            if (wait > 0) { win.setTimeout(poll, wait); }
            else { poll(); }
        }

        function poll() {
            if (closed || polling || !sessionId) { return; }
            polling = true;
            var gen = pollGen;
            lastPollAt = Date.now();
            call('poll', 'GET', {
                session: sessionId, seq: seq, timeout: POLL_TIMEOUT
            }).then(function (data) {
                polling = false;
                if (closed || gen !== pollGen) { return; }
                if (data.overflow && els.error) {
                    showError('输出缓冲溢出，已跳过部分最旧输出');
                } else if (!data.exited) {
                    showError('');
                }
                if (data.data_b64 && term) {
                    var text = decodeChunk(data.data_b64, decoder);
                    if (text) {
                        // 远端重绘清屏时重置本地行缓冲，避免退格误删
                        if (text.indexOf('\x1b[2J') >= 0 || text.indexOf('\x1b[H') >= 0) {
                            lineChars.length = 0;
                        }
                        term.write(text);
                    }
                }
                seq = data.seq;
                if (data.exited) {
                    setStatus('会话已退出' +
                        (data.exit_code === null || data.exit_code === undefined
                            ? '' : ' (' + data.exit_code + ')'));
                    showError('终端进程已退出，可点击「新会话」重新打开。', 'info');
                    refreshSessions();
                    return;
                }
                setStatus('已连接');
                scheduleNextPoll();
            }).catch(function (err) {
                polling = false;
                if (closed || gen !== pollGen) { return; }
                var msg = String(err && err.message || err || '');
                if (msg.indexOf('会话不存在') >= 0 || msg.indexOf('404') >= 0) {
                    if (!autoReopened && state.session) {
                        autoReopened = true;
                        showError('原会话已过期，正在重新连接…', 'info');
                        attachOrCreate();
                        return;
                    }
                    sessionId = '';
                    syncUrl();
                    showError('终端会话已失效，请点击「新会话」。');
                    refreshSessions();
                    return;
                }
                setStatus('重连中…');
                showError('连接异常: ' + msg);
                win.setTimeout(poll, POLL_RETRY_MS);
            });
        }

        function cancelPendingInput() {
            if (inputTimer) {
                win.clearTimeout(inputTimer);
                inputTimer = null;
            }
            pendingInput = '';
        }

        /** 单次输入请求带超时，避免某个请求挂起后阻塞整个输入队列。 */
        function callInputWithTimeout(payload) {
            var request = call('input', 'POST', null, payload);
            var timer = null;
            var guard = new Promise(function (resolve, reject) {
                timer = win.setTimeout(function () {
                    reject(new Error('输入请求超时'));
                }, INPUT_TIMEOUT_MS);
            });
            return Promise.race([request, guard]).then(function (data) {
                win.clearTimeout(timer);
                return data;
            }, function (err) {
                win.clearTimeout(timer);
                throw err;
            });
        }

        /** 将缓冲的按键按序发送到当前会话；Enter 立即冲刷，普通字符短时合并。 */
        function flushInput() {
            if (inputTimer) {
                win.clearTimeout(inputTimer);
                inputTimer = null;
            }
            var text = pendingInput;
            if (!text) { return inputQueue; }
            pendingInput = '';
            var sid = sessionId;
            if (!sid || closed) { return inputQueue; }
            var payload = { session: sid, data_b64: encodeText(text) };
            inputQueue = inputQueue.then(function () {
                if (closed || sessionId !== sid) { return; }
                return callInputWithTimeout(payload);
            }).catch(function (err) {
                showError('输入发送失败: ' + String(err && err.message || err));
            });
            return inputQueue;
        }

        function sendData(data) {
            if (!sessionId || closed) { return Promise.resolve(); }
            var text = String(data === null || data === undefined ? '' : data);
            if (!text) { return Promise.resolve(); }
            if (shouldLocalEcho(term && term._duckBackend) && term) {
                var echoed = localEcho(text, lineChars);
                if (echoed) { term.write(echoed); }
            }
            pendingInput += text;
            if (inputTimer) { win.clearTimeout(inputTimer); }
            // Enter / 控制字符立即发送，保证交互手感与命令顺序
            if (text.indexOf('\r') >= 0 || text.indexOf('\n') >= 0 ||
                    text.indexOf('\x03') >= 0 || text.indexOf('\x1b') >= 0) {
                return flushInput();
            }
            inputTimer = win.setTimeout(flushInput, INPUT_FLUSH_MS);
            return inputQueue;
        }

        /** 附着到已存在的后端会话（从输出起始游标回看历史）。 */
        function attachSession(sid) {
            var item = sessions.filter(function (s) { return s.session === sid; })[0] || {};
            return activateSession({
                session: String(sid),
                backend: item.backend || '',
                cols: item.cols,
                rows: item.rows
            });
        }

        function activateSession(data) {
            cancelPendingInput();
            pollGen += 1;
            polling = false;
            lastResizeKey = '';
            sessionId = data.session;
            seq = 0;
            decoder = new TextDecoder('utf-8');
            lineChars.length = 0;
            autoReopened = false;
            if (term) {
                term._duckBackend = data.backend || term._duckBackend;
                term.reset();
                term.focus();
            }
            fit();
            updateMeta(data.backend, data.cols || (term && term.cols), data.rows || (term && term.rows));
            syncUrl();
            setStatus('已连接');
            showError(data.evicted ? '已达会话上限，已自动关闭较早的会话。' : '', 'info');
            renderSessionList();
            refreshSessions();
            poll();
            return data;
        }

        /** 创建新会话并切换过去；不关闭其他会话。 */
        function openSession() {
            showError('');
            setStatus('连接中…');
            var shell = els.shell ? els.shell.value : state.shell;
            var cwd = els.cwd ? els.cwd.value.trim() : state.cwd;
            state.shell = shell || 'auto';
            state.cwd = cwd;
            fit();
            var payload = {
                cols: term ? term.cols : 100,
                rows: term ? term.rows : 28,
                shell: state.shell,
                cwd: cwd
            };
            return doOpen(payload, true);
        }

        function doOpen(payload, allowRetry) {
            opening = true;
            return call('open', 'POST', null, payload).then(function (data) {
                opening = false;
                return activateSession(data);
            }).catch(function (err) {
                opening = false;
                var msg = String(err && err.message || err || '');
                if (allowRetry && (msg.indexOf('上限') >= 0 || msg.indexOf('429') >= 0)) {
                    return refreshSessions().then(function () { return doOpen(payload, false); });
                }
                setStatus('连接失败');
                showError('无法启动终端: ' + msg);
                refreshSessions();
                return null;
            });
        }

        /** 终止指定会话；若关闭的是当前会话则自动切换到其他会话或新建。 */
        function closeSessionById(sid) {
            var target = String(sid || '');
            if (!target) { return Promise.resolve(); }
            return call('close', 'POST', null, { session: target })
                .catch(function () {}).then(function () {
                    if (closed) { return; }
                    sessions = sessions.filter(function (s) { return s.session !== target; });
                    delete knownSessionIds[target];
                    renderSessionList();
                    if (target !== sessionId) { return; }
                    cancelPendingInput();
                    pollGen += 1;
                    polling = false;
                    lastResizeKey = '';
                    sessionId = '';
                    syncUrl();
                    var next = pickFallbackSession(sessions, target);
                    showError('会话已关闭。', 'info');
                    if (next) { attachSession(next); }
                    else { openSession(); }
                });
        }

        function closeSession() {
            return closeSessionById(sessionId);
        }

        /** 离开页面时尽力关闭会话，避免遗留孤儿会话；刷新保留会话以便重连。 */
        function handlePageHide() {
            if (!sessionId || !win.navigator || !win.navigator.sendBeacon) { return; }
            var nav = win.performance && win.performance.getEntriesByType
                ? win.performance.getEntriesByType('navigation')[0] : null;
            if (nav && nav.type === 'reload') { return; }
            try {
                var blob = new Blob([JSON.stringify({ session: sessionId })],
                    { type: 'application/json' });
                var beaconUrl = api && api.appendToken
                    ? api.appendToken(API_BASE + '/close', win) : API_BASE + '/close';
                win.navigator.sendBeacon(beaconUrl, blob);
            } catch (e) {}
        }

        function start() {
            if (!TerminalCtor || !els.viewport) {
                showError('xterm.js 资源未加载或终端容器缺失');
                return;
            }
            term = new TerminalCtor({
                fontFamily: 'Cascadia Code, Consolas, "Courier New", monospace',
                fontSize: fontSize,
                lineHeight: 1.2,
                cursorBlink: true,
                scrollback: 5000,
                allowProposedApi: false,
                theme: themeFor(themeMode)
            });
            if (FitCtor) {
                fitAddon = new FitCtor();
                term.loadAddon(fitAddon);
            }
            if (WebLinksCtor) {
                term.loadAddon(new WebLinksCtor());
            }
            term.open(els.viewport);
            term.onData(sendData);
            term._duckBackend = isWindows(win) ? 'conpty' : 'pty';
            // 内嵌预览面板中 iframe/WebView 的焦点策略可能导致 xterm 隐藏输入框失焦，
            // 点击终端区域时主动聚焦；失焦回车/字符由下方 keydown 兜底转发。
            term.focus();
            if (els.viewport && els.viewport.addEventListener) {
                els.viewport.addEventListener('mousedown', function () { term.focus(); });
            }

            if (els.shell) {
                var shells = isWindows(win) ? ['auto', 'cmd', 'powershell'] :
                    ['auto', 'bash', 'sh', 'zsh'];
                shells.forEach(function (name) {
                    var option = doc.createElement('option');
                    option.value = name;
                    option.textContent = name === 'auto' ? '自动 (auto)' : name;
                    els.shell.appendChild(option);
                });
                els.shell.value = shells.indexOf(state.shell) >= 0 ? state.shell : 'auto';
            }
            if (els.cwd) { els.cwd.value = state.cwd; }
            // topbar 会转义声明式文本，故在此集中注入品牌与工具栏 SVG 图标
            var brandEl = doc.querySelector ? doc.querySelector('.tb-brand') : null;
            if (brandEl) {
                brandEl.innerHTML = iconSvg('terminal', 'term-brand-svg') + '<span>Web 终端</span>';
            }
            setButtonContent(els.btnNewSession, 'plus', '新会话');
            setButtonContent(els.btnClear, 'clear', '清屏');
            setButtonContent(els.btnCloseSession, 'close', '关闭会话');
            if (els.btnSidebarAdd) {
                els.btnSidebarAdd.innerHTML = iconSvg('plus');
                els.btnSidebarAdd.setAttribute('aria-label', '新建会话');
            }
            if (els.btnSidebarClose) {
                els.btnSidebarClose.innerHTML = iconSvg('close');
                els.btnSidebarClose.setAttribute('aria-label', '关闭会话列表');
            }
            applySidebarMode();

            if (els.btnOpen) { els.btnOpen.addEventListener('click', openSession); }
            if (els.btnNewSession || els.btnSidebarAdd) {
                var newHandler = function () { openSession(); };
                if (els.btnNewSession) { els.btnNewSession.addEventListener('click', newHandler); }
                if (els.btnSidebarAdd) { els.btnSidebarAdd.addEventListener('click', newHandler); }
            }
            if (els.btnCloseSession) {
                els.btnCloseSession.addEventListener('click', function () {
                    closeSession();
                });
            }
            if (els.btnToggleSidebar) {
                els.btnToggleSidebar.addEventListener('click', function () {
                    sidebar.hidden = !sidebar.hidden;
                    applySidebarMode();
                });
            }
            if (els.btnSidebarCollapse) {
                els.btnSidebarCollapse.addEventListener('click', function () {
                    sidebar.collapsed = !sidebar.collapsed;
                    applySidebarMode();
                });
            }
            if (els.btnSidebarClose) {
                els.btnSidebarClose.addEventListener('click', function () {
                    sidebar.hidden = true;
                    applySidebarMode();
                });
            }
            if (els.btnClear) {
                els.btnClear.addEventListener('click', function () {
                    if (term) { term.clear(); term.focus(); }
                });
            }
            if (els.btnFontMinus || els.btnFontPlus) {
                var changeFont = function (delta) {
                    fontSize = clampFontSize(fontSize + delta);
                    if (term) { term.options.fontSize = fontSize; }
                    fit();
                    if (term) { term.focus(); }
                };
                if (els.btnFontMinus) {
                    els.btnFontMinus.addEventListener('click', function () { changeFont(-1); });
                }
                if (els.btnFontPlus) {
                    els.btnFontPlus.addEventListener('click', function () { changeFont(1); });
                }
            }
            if (els.btnTheme) {
                els.btnTheme.addEventListener('click', function () {
                    var next = themeMode === 'dark' ? 'light' : 'dark';
                    applyTheme(next);
                    try { global.localStorage.setItem('shell_theme', next); } catch (e) {}
                    if (win.parent && win.parent !== win) {
                        win.parent.postMessage({ source: 'module', type: 'theme', theme: next }, '*');
                    }
                });
            }
            applyTheme(themeMode);

            if (win.addEventListener) {
                win.addEventListener('message', function (e) {
                    var d = e.data;
                    if (d && d.source === 'workbench' && d.type === 'theme' && d.theme) {
                        applyTheme(d.theme);
                    }
                });
                win.addEventListener('resize', scheduleResize);
                win.addEventListener('pagehide', handlePageHide);
                win.addEventListener('focus', function () {
                    var active = doc.activeElement;
                    if (!active || active === doc.body || active === doc.documentElement) {
                        term.focus();
                    }
                });
                if (doc.addEventListener) {
                    doc.addEventListener('keydown', function (e) {
                        if (!term || !sessionId || closed) { return; }
                        // xterm 隐藏 textarea 为焦点时走 onData 正常路径，避免重复发送
                        if (term.textarea && doc.activeElement === term.textarea) { return; }
                        if (isEditableElement(e.target) || isEditableElement(doc.activeElement)) {
                            return;
                        }
                        var data = keyToTerminalData(e);
                        if (!data) { return; }
                        if (e.preventDefault) { e.preventDefault(); }
                        sendData(data);
                    }, true);
                }
            }
            if (global.ResizeObserver && els.viewport) {
                new global.ResizeObserver(scheduleResize).observe(els.viewport);
            }
            fit();
            var setIntervalFn = win.setInterval || global.setInterval;
            refreshTimer = setIntervalFn(refreshSessions, SESSION_REFRESH_MS);
            refreshSessions().then(function () {
                if (closed) { return; }
                if (state.session) {
                    sessionId = state.session;
                    searchExistingSession();
                } else if (state.cwd) {
                    // 带 cwd 进入时优先复用同目录会话，否则以该目录新建，避免附着到无关目录
                    var matched = pickSessionByCwd(sessions, state.cwd);
                    if (matched) { attachSession(matched); }
                    else { openSession(); }
                } else {
                    attachOrCreate();
                }
            });
        }

        /** 页面刷新后先探测 URL 中的会话是否仍存活，不存在则附着已有或新建。 */
        function searchExistingSession() {
            return call('poll', 'GET', { session: sessionId, seq: 0, timeout: 0.1 })
                .then(function (data) {
                    if (closed) { return; }
                    if (data.data_b64 && term) { term.write(decodeChunk(data.data_b64, decoder)); }
                    seq = data.seq;
                    if (data.exited) {
                        sessionId = '';
                        attachOrCreate();
                    } else {
                        setStatus('已连接');
                        renderSessionList();
                        fit();
                        poll();
                    }
                }).catch(function () {
                    sessionId = '';
                    attachOrCreate();
                });
        }

        return {
            start: start,
            openSession: openSession,
            closeSession: closeSession,
            closeSessionById: closeSessionById,
            attachSession: attachSession,
            refreshSessions: refreshSessions,
            toggleSidebarCollapse: function () {
                sidebar.collapsed = !sidebar.collapsed;
                applySidebarMode();
            },
            toggleSidebarHidden: function () {
                sidebar.hidden = !sidebar.hidden;
                applySidebarMode();
            },
            sendData: sendData,
            resize: resize,
            setFontSize: function (px) {
                fontSize = clampFontSize(px);
                if (term) { term.options.fontSize = fontSize; }
                fit();
            },
            setTheme: applyTheme,
            getState: function () {
                return {
                    session: sessionId, seq: seq, shell: state.shell,
                    cwd: state.cwd, fontSize: fontSize, theme: themeMode,
                    sessions: sessions.map(function (s) { return s.session; }),
                    sidebar: { collapsed: sidebar.collapsed, hidden: sidebar.hidden }
                };
            },
            dispose: function () {
                if (refreshTimer && win.clearInterval) { win.clearInterval(refreshTimer); }
                return closeSession().then(function () { closed = true; });
            }
        };
    }

    var TerminalApp = {
        API_BASE: API_BASE,
        DEFAULT_FONT_SIZE: DEFAULT_FONT_SIZE,
        MIN_FONT_SIZE: MIN_FONT_SIZE,
        MAX_FONT_SIZE: MAX_FONT_SIZE,
        POLL_TIMEOUT: POLL_TIMEOUT,
        INPUT_FLUSH_MS: INPUT_FLUSH_MS,
        INPUT_TIMEOUT_MS: INPUT_TIMEOUT_MS,
        keyToTerminalData: keyToTerminalData,
        isEditableElement: isEditableElement,
        clampFontSize: clampFontSize,
        parseState: parseState,
        buildQuery: buildQuery,
        encodeText: encodeText,
        decodeChunk: decodeChunk,
        themeFor: themeFor,
        isWindows: isWindows,
        shouldLocalEcho: shouldLocalEcho,
        localEcho: localEcho,
        formatIdle: formatIdle,
        shortCwd: shortCwd,
        sessionTitle: sessionTitle,
        sortSessions: sortSessions,
        normalizeCwd: normalizeCwd,
        pickSessionByCwd: pickSessionByCwd,
        pickFallbackSession: pickFallbackSession,
        sidebarStateFrom: sidebarStateFrom,
        ICONS: ICONS,
        iconSvg: iconSvg,
        createController: createController
    };

    global.TerminalApp = TerminalApp;
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = TerminalApp;
    }

    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', function () { createController().start(); });
        } else {
            createController().start();
        }
    }
})(typeof window !== 'undefined' ? window : globalThis);
