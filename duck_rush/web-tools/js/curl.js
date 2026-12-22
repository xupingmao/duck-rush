/**
 * curl.js — duck-curl Web 请求调试器
 *
 * 纯函数部分挂到 DuckCurlCore（同时支持 Node 单测），UI 初始化仅在浏览器执行。
 */
(function (global) {
    'use strict';

    var HISTORY_KEY = 'duck_curl_history';
    var STATE_KEY = 'duck_curl_state';
    var MAX_HISTORY = 30;

    function compactKv(rows) {
        return (rows || []).filter(function (row) {
            return row && String(row.key || '').trim() !== '';
        }).map(function (row) {
            return { key: String(row.key), value: String(row.value == null ? '' : row.value) };
        });
    }

    /** 把界面状态转换为 /api/wsgi/curl.py 的 POST JSON 配置。 */
    function buildPayload(state) {
        var payload = {
            url: String(state.url || '').trim(),
            method: state.method || 'GET',
            params: compactKv(state.params),
            headers: compactKv(state.headers),
            body_type: state.bodyType || 'none',
            follow_redirects: !!state.follow,
            compressed: !!state.compressed,
            insecure: !!state.insecure,
            timeout: Number(state.timeout) || 15,
            max_redirects: Number(state.maxRedirs) || 10
        };
        var bodyType = payload.body_type;
        if (bodyType === 'form' || bodyType === 'multipart') {
            payload.body = compactKv(state.form);
        } else if (bodyType === 'raw' || bodyType === 'json') {
            payload.body = state.body || '';
        }
        if (state.authUser || state.authPass) {
            payload.auth = { username: state.authUser || '', password: state.authPass || '' };
        }
        if (state.cookie) { payload.cookie = state.cookie; }
        if (state.referer) { payload.referer = state.referer; }
        if (state.userAgent) { payload.user_agent = state.userAgent; }
        return payload;
    }

    function shellQuote(value) {
        return "'" + String(value == null ? '' : value).replace(/'/g, "'\\''") + "'";
    }

    function appendQuery(url, params) {
        var items = compactKv(params);
        if (!items.length) { return url; }
        var parts = items.map(function (item) {
            return encodeURIComponent(item.key) + '=' + encodeURIComponent(item.value);
        });
        return url + (url.indexOf('?') >= 0 ? '&' : '?') + parts.join('&');
    }

    /** 生成等效的 curl 命令，便于复制到终端执行。 */
    function buildCurlCommand(state) {
        var parts = ['curl', '-X', (state.method || 'GET').toUpperCase()];
        parts.push(shellQuote(appendQuery(String(state.url || '').trim(), state.params)));
        compactKv(state.headers).forEach(function (item) {
            parts.push('-H', shellQuote(item.key + ': ' + item.value));
        });
        if (state.authUser || state.authPass) {
            parts.push('-u', shellQuote((state.authUser || '') + ':' + (state.authPass || '')));
        }
        if (state.cookie) { parts.push('-b', shellQuote(state.cookie)); }
        if (state.referer) { parts.push('-e', shellQuote(state.referer)); }
        if (state.userAgent) { parts.push('-A', shellQuote(state.userAgent)); }
        if (state.follow) { parts.push('-L'); }
        if (state.compressed) { parts.push('--compressed'); }
        if (state.insecure) { parts.push('-k'); }
        if (state.timeout) { parts.push('-m', String(state.timeout)); }
        if (state.maxRedirs) { parts.push('--max-redirs', String(state.maxRedirs)); }
        var bodyType = state.bodyType || 'none';
        if (bodyType === 'raw' || bodyType === 'json') {
            if (bodyType === 'json') { parts.push('-H', shellQuote('Content-Type: application/json')); }
            parts.push('-d', shellQuote(state.body || ''));
        } else if (bodyType === 'form') {
            compactKv(state.form).forEach(function (item) {
                parts.push('-d', shellQuote(item.key + '=' + item.value));
            });
        } else if (bodyType === 'multipart') {
            compactKv(state.form).forEach(function (item) {
                parts.push('-F', shellQuote(item.key + '=' + item.value));
            });
        }
        return parts.join(' ');
    }

    function statusClass(status) {
        var code = Number(status) || 0;
        if (code >= 200 && code < 300) { return 'ok'; }
        if (code >= 300 && code < 400) { return 'warn'; }
        return 'err';
    }

    function formatBytes(size) {
        var n = Number(size) || 0;
        if (n < 1024) { return n + ' B'; }
        if (n < 1024 * 1024) { return (n / 1024).toFixed(1) + ' KB'; }
        return (n / (1024 * 1024)).toFixed(2) + ' MB';
    }

    function bodyTextFromData(data, pretty) {
        if (!data) { return ''; }
        if (data.binary) {
            return '[二进制响应，共 ' + (data.size || 0) + ' 字节，请点击「下载」保存]\n' +
                (data.body_base64 || '').slice(0, 800);
        }
        var text = data.body || '';
        if (pretty) {
            try {
                return JSON.stringify(JSON.parse(text), null, 2);
            } catch (e) {
                return text;
            }
        }
        return text;
    }

    function headersTextFromData(data) {
        if (!data || !Array.isArray(data.headers)) { return ''; }
        return data.headers.map(function (item) {
            return item.key + ': ' + item.value;
        }).join('\n');
    }

    function redirectsTextFromData(data) {
        if (!data || !Array.isArray(data.redirects) || !data.redirects.length) {
            return '（无重定向）';
        }
        return data.redirects.join('\n');
    }

    var core = {
        HISTORY_KEY: HISTORY_KEY,
        STATE_KEY: STATE_KEY,
        compactKv: compactKv,
        buildPayload: buildPayload,
        buildCurlCommand: buildCurlCommand,
        appendQuery: appendQuery,
        statusClass: statusClass,
        formatBytes: formatBytes,
        bodyTextFromData: bodyTextFromData,
        headersTextFromData: headersTextFromData,
        redirectsTextFromData: redirectsTextFromData
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = core;
    }
    global.DuckCurlCore = core;

    if (typeof document === 'undefined') { return; }

    document.addEventListener('DOMContentLoaded', function () {
        var app = document.getElementById('curlApp');
        if (!app) { return; }

        var $ = function (id) { return document.getElementById(id); };
        var els = {
            form: $('requestForm'), method: $('selMethod'), url: $('inputUrl'), send: $('btnSend'),
            paramsList: $('paramsList'), headersList: $('headersList'), formList: $('formList'),
            btnAddParam: $('btnAddParam'), btnAddHeader: $('btnAddHeader'), btnAddForm: $('btnAddForm'),
            bodyType: $('selBodyType'), body: $('txtBody'), formFieldsWrap: $('formFieldsWrap'),
            authUser: $('inputAuthUser'), authPass: $('inputAuthPass'), cookie: $('inputCookie'),
            referer: $('inputReferer'), userAgent: $('inputUA'),
            follow: $('chkFollow'), compressed: $('chkCompressed'), insecure: $('chkInsecure'),
            timeout: $('inputTimeout'), maxRedirs: $('inputMaxRedirs'),
            respStatus: $('respStatus'), respMeta: $('respMeta'), respNotice: $('respNotice'),
            respContent: $('respContent'), historyList: $('historyList'),
            btnCurlCmd: $('btnCurlCmd'), btnFormatJson: $('btnFormatJson'),
            btnCopyBody: $('btnCopyBody'), btnDownload: $('btnDownload'),
            btnClearHistory: $('btnClearHistory'), btnTheme: $('btnTheme'),
            reqTabs: $('reqTabs'), respTabs: $('respTabs')
        };

        var lastResponse = null;
        var activeRespTab = 'body';
        var history = [];

        function readStorage(key, fallback) {
            try {
                var raw = localStorage.getItem(key);
                return raw ? JSON.parse(raw) : fallback;
            } catch (e) { return fallback; }
        }
        function writeStorage(key, value) {
            try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) {}
        }

        function kvRows(container, rows) {
            container.innerHTML = '';
            (rows || []).forEach(function (item) { addKvRow(container, item.key, item.value); });
            if (!container.children.length) { addKvRow(container, '', ''); }
        }
        function addKvRow(container, key, value) {
            var row = document.createElement('div');
            row.className = 'curl-kv-row';
            var k = document.createElement('input');
            k.className = 'curl-input';
            k.type = 'text';
            k.placeholder = 'Key';
            k.value = key || '';
            var v = document.createElement('input');
            v.className = 'curl-input';
            v.type = 'text';
            v.placeholder = 'Value';
            v.value = value || '';
            var del = document.createElement('button');
            del.className = 'curl-btn small';
            del.type = 'button';
            del.textContent = '×';
            del.title = '删除';
            del.addEventListener('click', function () {
                row.remove();
                if (!container.children.length) { addKvRow(container, '', ''); }
            });
            row.appendChild(k);
            row.appendChild(v);
            row.appendChild(del);
            container.appendChild(row);
        }
        function readKvRows(container) {
            return Array.prototype.map.call(container.querySelectorAll('.curl-kv-row'), function (row) {
                var inputs = row.querySelectorAll('input');
                return { key: inputs[0] ? inputs[0].value : '', value: inputs[1] ? inputs[1].value : '' };
            });
        }

        function readState() {
            return {
                method: els.method.value,
                url: els.url.value.trim(),
                params: readKvRows(els.paramsList),
                headers: readKvRows(els.headersList),
                bodyType: els.bodyType.value,
                body: els.body.value,
                form: readKvRows(els.formList),
                authUser: els.authUser.value,
                authPass: els.authPass.value,
                cookie: els.cookie.value,
                referer: els.referer.value,
                userAgent: els.userAgent.value,
                follow: els.follow.checked,
                compressed: els.compressed.checked,
                insecure: els.insecure.checked,
                timeout: Number(els.timeout.value) || 15,
                maxRedirs: Number(els.maxRedirs.value) || 10
            };
        }

        function applyState(state) {
            if (!state) { return; }
            els.method.value = state.method || 'GET';
            els.url.value = state.url || '';
            kvRows(els.paramsList, state.params || []);
            kvRows(els.headersList, state.headers || []);
            kvRows(els.formList, state.form || []);
            els.bodyType.value = state.bodyType || 'none';
            els.body.value = state.body || '';
            els.authUser.value = state.authUser || '';
            els.authPass.value = state.authPass || '';
            els.cookie.value = state.cookie || '';
            els.referer.value = state.referer || '';
            els.userAgent.value = state.userAgent || '';
            els.follow.checked = state.follow !== false;
            els.compressed.checked = state.compressed !== false;
            els.insecure.checked = !!state.insecure;
            els.timeout.value = state.timeout || 15;
            els.maxRedirs.value = state.maxRedirs || 10;
            syncBodyType();
        }

        function syncBodyType() {
            var type = els.bodyType.value;
            var isForm = type === 'form' || type === 'multipart';
            els.body.hidden = isForm || type === 'none';
            els.formFieldsWrap.hidden = !isForm;
        }

        function setNotice(message, isError) {
            if (!message) {
                els.respNotice.hidden = true;
                els.respNotice.textContent = '';
                return;
            }
            els.respNotice.hidden = false;
            els.respNotice.className = 'curl-notice' + (isError ? ' error' : '');
            els.respNotice.textContent = message;
        }

        function renderResponse() {
            var data = lastResponse;
            if (!data) { return; }
            var text = activeRespTab === 'headers' ? headersTextFromData(data)
                : activeRespTab === 'redirects' ? redirectsTextFromData(data)
                    : bodyTextFromData(data, false);
            els.respContent.textContent = text;
        }

        function showResponse(data) {
            lastResponse = data;
            els.respStatus.textContent = 'HTTP ' + data.status + ' ' + (data.reason || '');
            els.respStatus.className = 'curl-status ' + statusClass(data.status);
            els.respMeta.textContent = core.formatBytes(data.size) + ' · ' +
                Number(data.elapsed || 0).toFixed(3) + 's · ' + (data.content_type || 'unknown');
            if (data.truncated) {
                setNotice('响应体超过大小上限，已截断显示/保存。', false);
            } else {
                setNotice('');
            }
            renderResponse();
        }

        function renderHistory() {
            els.historyList.innerHTML = '';
            if (!history.length) {
                els.historyList.innerHTML = '<div class="curl-empty">暂无历史记录</div>';
                return;
            }
            history.forEach(function (entry) {
                var item = document.createElement('div');
                item.className = 'curl-history-item';
                var method = document.createElement('span');
                method.className = 'curl-history-method';
                method.textContent = entry.method;
                var url = document.createElement('span');
                url.className = 'curl-history-url';
                url.textContent = entry.url;
                url.title = entry.url;
                var status = document.createElement('span');
                status.className = 'curl-history-status';
                status.textContent = entry.status || '';
                item.appendChild(method);
                item.appendChild(url);
                item.appendChild(status);
                item.addEventListener('click', function () { applyState(entry.state); });
                els.historyList.appendChild(item);
            });
        }

        function pushHistory(state, status) {
            history = history.filter(function (item) {
                return !(item.method === state.method && item.url === state.url);
            });
            history.unshift({ method: state.method, url: state.url, status: status ? 'HTTP ' + status : '', state: state });
            history = history.slice(0, MAX_HISTORY);
            writeStorage(HISTORY_KEY, history);
            renderHistory();
        }

        async function copyText(text) {
            try {
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    await navigator.clipboard.writeText(text);
                } else {
                    var ta = document.createElement('textarea');
                    ta.value = text;
                    document.body.appendChild(ta);
                    ta.select();
                    document.execCommand('copy');
                    ta.remove();
                }
                return true;
            } catch (e) { return false; }
        }

        function switchTab(container, attr, target) {
            container.querySelectorAll('[' + attr + ']').forEach(function (btn) {
                btn.classList.toggle('active', btn.getAttribute(attr) === target);
            });
        }

        // 事件绑定
        els.reqTabs.addEventListener('click', function (event) {
            var btn = event.target.closest('[data-tab]');
            if (!btn) { return; }
            switchReqTab(btn.getAttribute('data-tab'));
        });
        els.respTabs.addEventListener('click', function (event) {
            var btn = event.target.closest('[data-rtab]');
            if (!btn) { return; }
            activeRespTab = btn.getAttribute('data-rtab');
            switchTab(els.respTabs, 'data-rtab', activeRespTab);
            renderResponse();
        });

        els.btnAddParam.addEventListener('click', function () { addKvRow(els.paramsList, '', ''); });
        els.btnAddHeader.addEventListener('click', function () { addKvRow(els.headersList, '', ''); });
        els.btnAddForm.addEventListener('click', function () { addKvRow(els.formList, '', ''); });
        els.bodyType.addEventListener('change', syncBodyType);

        els.form.addEventListener('submit', async function (event) {
            event.preventDefault();
            var state = readState();
            if (!state.url) { setNotice('请输入请求 URL', true); return; }
            writeStorage(STATE_KEY, state);
            els.send.disabled = true;
            els.respStatus.textContent = '请求中…';
            els.respStatus.className = 'curl-status';
            els.respMeta.textContent = state.method + ' ' + state.url;
            setNotice('');
            try {
                var data = await global.DuckCgi.call({
                    path: '/api/curl',
                    method: 'POST',
                    body: core.buildPayload(state)
                });
                showResponse(data);
                pushHistory(state, data.status);
            } catch (err) {
                els.respStatus.textContent = '请求失败';
                els.respStatus.className = 'curl-status err';
                els.respMeta.textContent = state.method + ' ' + state.url;
                setNotice(err.message || String(err), true);
                els.respContent.textContent = '';
                pushHistory(state, 0);
            } finally {
                els.send.disabled = false;
            }
        });

        els.btnFormatJson.addEventListener('click', function () {
            if (!lastResponse) { return; }
            activeRespTab = 'body';
            switchTab(els.respTabs, 'data-rtab', 'body');
            els.respContent.textContent = bodyTextFromData(lastResponse, true);
        });
        els.btnCopyBody.addEventListener('click', async function () {
            var ok = await copyText(els.respContent.textContent || '');
            if (!ok) { setNotice('复制失败，请手动选择文本复制', true); }
        });
        els.btnCurlCmd.addEventListener('click', async function () {
            var ok = await copyText(core.buildCurlCommand(readState()));
            setNotice(ok ? '已复制等效 curl 命令到剪贴板' : '复制失败，请检查浏览器剪贴板权限', !ok);
        });
        els.btnDownload.addEventListener('click', function () {
            if (!lastResponse) { return; }
            var blob;
            if (lastResponse.binary && lastResponse.body_base64) {
                var raw = atob(lastResponse.body_base64);
                var bytes = new Uint8Array(raw.length);
                for (var i = 0; i < raw.length; i++) { bytes[i] = raw.charCodeAt(i); }
                blob = new Blob([bytes], { type: lastResponse.content_type || 'application/octet-stream' });
            } else {
                blob = new Blob([lastResponse.body || ''], { type: lastResponse.content_type || 'text/plain;charset=utf-8' });
            }
            var url = URL.createObjectURL(blob);
            var link = document.createElement('a');
            link.href = url;
            link.download = 'curl-response.bin';
            document.body.appendChild(link);
            link.click();
            link.remove();
            setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
        });
        els.btnClearHistory.addEventListener('click', function () {
            history = [];
            writeStorage(HISTORY_KEY, history);
            renderHistory();
        });

        function switchReqTab(tab) {
            switchTab(els.reqTabs, 'data-tab', tab);
            app.querySelectorAll('.curl-pane').forEach(function (pane) {
                pane.classList.toggle('active', pane.getAttribute('data-pane') === tab);
            });
        }

        app.querySelectorAll('[data-example]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var kind = btn.getAttribute('data-example');
                if (kind === 'get') {
                    applyState({ method: 'GET', url: 'https://httpbin.org/get', params: [{ key: 'a', value: '1' }] });
                    switchReqTab('params');
                } else if (kind === 'post-json') {
                    applyState({
                        method: 'POST', url: 'https://httpbin.org/post', bodyType: 'json',
                        body: '{"name": "duck", "ok": true}'
                    });
                    switchReqTab('body');
                } else {
                    applyState({
                        method: 'GET', url: 'https://httpbin.org/headers',
                        headers: [{ key: 'Accept', value: 'application/json' }, { key: 'X-Duck', value: 'rush' }]
                    });
                    switchReqTab('headers');
                }
            });
        });

        if (els.btnTheme) {
            var syncThemeLabel = function () {
                var current = document.documentElement.getAttribute('data-theme') || 'light';
                els.btnTheme.textContent = current === 'light' ? '🌙 深色' : '☀️ 浅色';
            };
            syncThemeLabel();
            els.btnTheme.addEventListener('click', function () {
                var current = document.documentElement.getAttribute('data-theme') || 'light';
                var next = current === 'light' ? 'dark' : 'light';
                document.documentElement.setAttribute('data-theme', next);
                try { localStorage.setItem('shell_theme', next); } catch (e) {}
                syncThemeLabel();
            });
        }

        history = readStorage(HISTORY_KEY, []);
        renderHistory();
        applyState(readStorage(STATE_KEY, {
            method: 'GET', url: '', params: [], headers: [], form: [],
            bodyType: 'none', body: '', follow: true, compressed: true, timeout: 15, maxRedirs: 10
        }));
    });
})(typeof window !== 'undefined' ? window : globalThis);
