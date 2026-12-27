/**
 * duck-code Web 界面逻辑：通过 /api/wsgi/code_api.py 与 CLI 共用核心。
 *
 * 资源定位由 URL 查询参数表达：?kind=qr&text=...&format=png&error=M&sym=code128&scale=6&border=4&bar_height=80&dark=#000000&light=#FFFFFF&show_text=1
 * 纯逻辑函数同时导出到 window.BarcodeApp 与 module.exports，便于 Node 单元测试。
 */
(function (global) {
    'use strict';

    var KINDS = ['qr', 'barcode'];
    var FORMATS = ['png', 'svg'];
    var ERROR_LEVELS = ['L', 'M', 'Q', 'H'];
    var MIN_SCALE = 1;
    var MAX_SCALE = 20;
    var MIN_BORDER = 0;
    var MAX_BORDER = 20;
    var MIN_BAR_HEIGHT = 10;
    var MAX_BAR_HEIGHT = 400;
    var DEFAULT_BAR_HEIGHT = 80;
    var MAX_TEXT_CHARS = 1024;
    var MAX_BARCODE_CHARS = 128;
    var DEFAULT_DARK = '#000000';
    var DEFAULT_LIGHT = '#FFFFFF';

    var SYMBOLS = [
        { id: 'code128', name: 'Code 128', hint: '全 ASCII 字符，密度高，通用首选', example: 'DUCK-2026' },
        { id: 'code39', name: 'Code 39', hint: '大写字母、数字与 - . $ / + % 空格', example: 'DUCK123' },
        { id: 'codabar', name: 'Codabar', hint: '数字与 A-D、- . $ / : +', example: 'A12345B' },
        { id: 'itf', name: 'ITF (Interleaved 2 of 5)', hint: '仅偶数位数字', example: '12345678' },
        { id: 'ean13', name: 'EAN-13', hint: '12 或 13 位数字（自动补校验位）', example: '5901234123457' },
        { id: 'ean8', name: 'EAN-8', hint: '7 或 8 位数字（自动补校验位）', example: '96385074' },
        { id: 'upca', name: 'UPC-A', hint: '11 或 12 位数字（自动补校验位）', example: '036000291452' },
        { id: 'ean14', name: 'EAN-14', hint: '13 或 14 位数字（自动补校验位）', example: '1234567890128' },
        { id: 'isbn13', name: 'ISBN-13', hint: '978/979 开头的 13 位数字', example: '9783161484100' },
        { id: 'isbn10', name: 'ISBN-10', hint: '9 或 10 位数字/ISBN-10', example: '0306406152' },
        { id: 'issn', name: 'ISSN', hint: '8 位数字（自动补前缀与校验位）', example: '03178471' }
    ];

    var KIND_DEFAULTS = {
        qr: { scale: 6, border: 4 },
        barcode: { scale: 2, border: 10, barHeight: DEFAULT_BAR_HEIGHT }
    };

    var DEFAULT_STATE = {
        kind: 'qr',
        text: '',
        format: 'png',
        error: 'M',
        sym: 'code128',
        scale: 6,
        border: 4,
        barHeight: DEFAULT_BAR_HEIGHT,
        dark: DEFAULT_DARK,
        light: DEFAULT_LIGHT,
        showText: false
    };

    var COLOR_RE = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;

    function clampInt(value, fallback, low, high) {
        var num = parseInt(value, 10);
        if (isNaN(num)) { return fallback; }
        return Math.max(low, Math.min(high, num));
    }

    function normalizeColor(value, fallback) {
        var raw = String(value || '').trim();
        if (!COLOR_RE.test(raw)) { return fallback; }
        if (raw.length === 4) {
            raw = '#' + raw[1] + raw[1] + raw[2] + raw[2] + raw[3] + raw[3];
        }
        return raw.toUpperCase();
    }

    /** 夹逼并规范化所有参数，防止非法值被发送到后端。 */
    function normalizeOptions(state) {
        var src = state || {};
        var rawKind = String(src.kind || 'qr').trim().toLowerCase();
        var rawFormat = String(src.format || 'png').trim().toLowerCase();
        var rawError = String(src.error || 'M').trim().toUpperCase();
        var kind = KINDS.indexOf(rawKind) >= 0 ? rawKind : 'qr';
        var format = FORMATS.indexOf(rawFormat) >= 0 ? rawFormat : 'png';
        var error = ERROR_LEVELS.indexOf(rawError) >= 0 ? rawError : 'M';
        var symId = String(src.sym || 'code128').toLowerCase();
        var sym = findSymbol(SYMBOLS, symId) ? symId : 'code128';
        var maxChars = kind === 'qr' ? MAX_TEXT_CHARS : MAX_BARCODE_CHARS;
        var defaults = KIND_DEFAULTS[kind];
        return {
            kind: kind,
            text: String(src.text === null || src.text === undefined ? '' : src.text).slice(0, maxChars),
            format: format,
            error: error,
            sym: sym,
            scale: clampInt(src.scale, defaults.scale, MIN_SCALE, MAX_SCALE),
            border: clampInt(src.border, defaults.border, MIN_BORDER, MAX_BORDER),
            barHeight: clampInt(
                src.barHeight === undefined ? src.bar_height : src.barHeight,
                DEFAULT_BAR_HEIGHT, MIN_BAR_HEIGHT, MAX_BAR_HEIGHT),
            dark: normalizeColor(src.dark, DEFAULT_DARK),
            light: normalizeColor(src.light, DEFAULT_LIGHT),
            showText: !!(src.showText || src.show_text)
        };
    }

    /** 解析 URL 查询参数中的当前状态。 */
    function parseState(search) {
        var params = new URLSearchParams(String(search || '').replace(/^\?/, ''));
        return normalizeOptions({
            kind: params.get('kind'),
            text: params.get('text'),
            format: params.get('format'),
            error: params.get('error'),
            sym: params.get('sym'),
            scale: params.get('scale'),
            border: params.get('border'),
            bar_height: params.get('bar_height') || params.get('barHeight'),
            dark: params.get('dark'),
            light: params.get('light'),
            showText: params.get('show_text') === '1' || params.get('showText') === '1'
        });
    }

    /** 由状态构造稳定的查询串（不含前置 ?），省略默认值。 */
    function buildQuery(state) {
        var opts = normalizeOptions(state);
        var defaultsForKind = KIND_DEFAULTS[opts.kind];
        var params = new URLSearchParams();
        if (opts.kind !== 'qr') { params.set('kind', opts.kind); }
        if (opts.text) { params.set('text', opts.text); }
        if (opts.format !== 'png') { params.set('format', opts.format); }
        if (opts.kind === 'qr' && opts.error !== 'M') { params.set('error', opts.error); }
        if (opts.kind === 'barcode' && opts.sym !== 'code128') { params.set('sym', opts.sym); }
        if (opts.scale !== defaultsForKind.scale) { params.set('scale', String(opts.scale)); }
        if (opts.border !== defaultsForKind.border) { params.set('border', String(opts.border)); }
        if (opts.kind === 'barcode' && opts.barHeight !== KIND_DEFAULTS.barcode.barHeight) {
            params.set('bar_height', String(opts.barHeight));
        }
        if (opts.dark !== DEFAULT_DARK) { params.set('dark', opts.dark); }
        if (opts.light !== DEFAULT_LIGHT) { params.set('light', opts.light); }
        if (opts.showText && opts.kind === 'barcode') { params.set('show_text', '1'); }
        return params.toString();
    }

    /** 构造 POST /api/wsgi/code_api.py 的请求体。 */
    function buildPayload(state) {
        var opts = normalizeOptions(state);
        var payload = {
            action: 'generate',
            kind: opts.kind,
            text: opts.text,
            format: opts.format,
            scale: opts.scale,
            border: opts.border,
            dark: opts.dark,
            light: opts.light
        };
        if (opts.kind === 'qr') {
            payload.error = opts.error;
        } else {
            payload.sym = opts.sym;
            payload.bar_height = opts.barHeight;
            payload.show_text = opts.showText;
        }
        return payload;
    }

    /** 由接口返回的 image 构造可直接用于 <img src> 的 data URI。 */
    function previewSrc(image, format) {
        if (!image) { return ''; }
        if (format === 'svg') {
            return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(image);
        }
        return 'data:image/png;base64,' + image;
    }

    /** 查找码制说明。 */
    function findSymbol(symbols, id) {
        var list = symbols || SYMBOLS;
        for (var i = 0; i < list.length; i++) {
            if (list[i].id === id) { return list[i]; }
        }
        return null;
    }

    /** 把生成结果元信息拼成一行简洁描述。 */
    function formatMeta(result) {
        if (!result) { return ''; }
        var parts = [result.width + ' × ' + result.height + ' px'];
        var meta = result.meta || {};
        if (result.kind === 'qr') {
            parts.push('版本 ' + meta.version);
            parts.push('纠错 ' + (meta.error || ''));
        } else {
            parts.push(meta.symName || meta.sym || '');
            parts.push('条数 ' + (meta.bars || 0));
            if (meta.fullcode) { parts.push('编码 ' + meta.fullcode); }
        }
        parts.push(result.format.toUpperCase());
        return parts.join(' · ');
    }

    /** 转义 HTML 文本。 */
    function escapeHtml(text) {
        return String(text === null || text === undefined ? '' : text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    var api = {
        SYMBOLS: SYMBOLS,
        KIND_DEFAULTS: KIND_DEFAULTS,
        DEFAULT_STATE: DEFAULT_STATE,
        normalizeOptions: normalizeOptions,
        parseState: parseState,
        buildQuery: buildQuery,
        buildPayload: buildPayload,
        previewSrc: previewSrc,
        findSymbol: findSymbol,
        formatMeta: formatMeta,
        escapeHtml: escapeHtml
    };

    global.BarcodeApp = api;
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }

    if (typeof document === 'undefined') { return; }

    /** 浏览器侧交互。 */
    function init() {
        function byId(id) { return document.getElementById(id); }
        var state = parseState(global.location && global.location.search);
        var symbols = SYMBOLS.slice();
        var lastResult = null;
        var timer = null;
        var toastTimer = null;
        var requestSeq = 0;

        var els = {
            subtitle: byId('bcSubtitle'),
            error: byId('bcError'),
            toast: byId('bcToast'),
            btnTheme: byId('btnTheme'),
            btnReset: byId('btnReset'),
            form: byId('bcForm'),
            kindTabs: document.querySelectorAll('.bc-kind-tabs .bc-tab'),
            levelTabs: document.querySelectorAll('.bc-level-tabs .bc-tab'),
            formatTabs: document.querySelectorAll('.bc-format-tabs .bc-tab'),
            inpText: byId('inpText'),
            charCounter: byId('charCounter'),
            qrPresets: byId('qrPresets'),
            qrOptions: byId('qrOptions'),
            barcodeOptions: byId('barcodeOptions'),
            selSym: byId('selSym'),
            btnExample: byId('btnExample'),
            symHint: byId('symHint'),
            chkShowText: byId('chkShowText'),
            inpScale: byId('inpScale'),
            inpBorder: byId('inpBorder'),
            inpBarHeight: byId('inpBarHeight'),
            inpDark: byId('inpDark'),
            inpDarkHex: byId('inpDarkHex'),
            inpLight: byId('inpLight'),
            inpLightHex: byId('inpLightHex'),
            btnGenerate: byId('btnGenerate'),
            btnDownload: byId('btnDownload'),
            btnCopyImg: byId('btnCopyImg'),
            btnCopySvg: byId('btnCopySvg'),
            previewStatus: byId('previewStatus'),
            previewImg: byId('previewImg'),
            previewPlaceholder: byId('previewPlaceholder'),
            bcMeta: byId('bcMeta'),
            svgCodeBox: byId('svgCodeBox'),
            svgCode: byId('svgCode'),
            btnCopyCode: byId('btnCopyCode')
        };

        if (global.top === global.self) {
            document.body.classList.add('standalone');
        }

        var tbNode = document.querySelector('[data-topbar]');
        if (tbNode && !tbNode.querySelector('.tb-root') && global.Topbar) {
            new global.Topbar(tbNode, global.Topbar.optionsFromAttributes(tbNode));
        }

        function showToast(message, isError) {
            els.toast.textContent = message;
            els.toast.className = 'bc-toast' + (isError ? ' error' : '');
            els.toast.hidden = false;
            if (toastTimer) { clearTimeout(toastTimer); }
            toastTimer = setTimeout(function () { els.toast.hidden = true; }, 2600);
        }

        function showError(message) {
            els.error.textContent = message || '';
            els.error.hidden = !message;
        }

        function setActive(tabs, attr, value) {
            for (var i = 0; i < tabs.length; i++) {
                var isActive = tabs[i].getAttribute(attr) === value;
                tabs[i].classList.toggle('active', isActive);
                tabs[i].setAttribute('aria-selected', isActive ? 'true' : 'false');
            }
        }

        function syncUrl() {
            try {
                var qs = buildQuery(state);
                var target = global.location.pathname + (qs ? '?' + qs : '') + (global.location.hash || '');
                global.history.replaceState(null, '', target);
            } catch (e) {}
        }

        function renderSymbols() {
            els.selSym.innerHTML = '';
            symbols.forEach(function (sym) {
                var option = document.createElement('option');
                option.value = sym.id;
                option.textContent = sym.name;
                els.selSym.appendChild(option);
            });
        }

        function renderState() {
            var opts = normalizeOptions(state);
            var isQr = opts.kind === 'qr';
            var maxChars = isQr ? MAX_TEXT_CHARS : MAX_BARCODE_CHARS;

            setActive(els.kindTabs, 'data-kind', opts.kind);
            setActive(els.levelTabs, 'data-error', opts.error);
            setActive(els.formatTabs, 'data-format', opts.format);

            els.qrOptions.hidden = !isQr;
            els.qrPresets.hidden = !isQr;
            els.barcodeOptions.hidden = isQr;
            if (els.subtitle) {
                els.subtitle.textContent = (isQr ? '二维码' : '一维码') + ' · ' + opts.format.toUpperCase();
            }

            if (els.inpText.value !== opts.text) { els.inpText.value = opts.text; }
            els.charCounter.textContent = opts.text.length + ' / ' + maxChars;
            els.charCounter.classList.toggle('over', opts.text.length > maxChars);
            if (document.activeElement !== els.inpScale) { els.inpScale.value = String(opts.scale); }
            if (document.activeElement !== els.inpBorder) { els.inpBorder.value = String(opts.border); }
            if (document.activeElement !== els.inpBarHeight) { els.inpBarHeight.value = String(opts.barHeight); }
            els.inpDark.value = opts.dark.toLowerCase();
            if (document.activeElement !== els.inpDarkHex) { els.inpDarkHex.value = opts.dark; }
            els.inpLight.value = opts.light.toLowerCase();
            if (document.activeElement !== els.inpLightHex) { els.inpLightHex.value = opts.light; }
            els.selSym.value = opts.sym;
            els.chkShowText.checked = opts.showText;
            var sym = findSymbol(symbols, opts.sym);
            els.symHint.textContent = sym ? (sym.hint + '（示例：' + sym.example + '）') : '';
            if (els.btnCopySvg) { els.btnCopySvg.disabled = opts.format !== 'svg' || !lastResult; }
            if (els.btnCopyImg) { els.btnCopyImg.disabled = opts.format !== 'png' || !lastResult; }
            syncUrl();
        }

        function collectState() {
            state = normalizeOptions({
                kind: state.kind,
                text: els.inpText.value,
                format: state.format,
                error: state.error,
                sym: els.selSym.value,
                scale: els.inpScale.value,
                border: els.inpBorder.value,
                barHeight: els.inpBarHeight.value,
                dark: els.inpDarkHex.value,
                light: els.inpLightHex.value,
                showText: els.chkShowText.checked
            });
            return state;
        }

        function resetResult() {
            lastResult = null;
            els.previewImg.hidden = true;
            els.previewImg.removeAttribute('src');
            els.previewPlaceholder.hidden = false;
            els.previewStatus.textContent = '等待输入内容';
            els.bcMeta.textContent = '';
            els.svgCodeBox.hidden = true;
            els.btnDownload.setAttribute('href', '#');
            els.btnDownload.setAttribute('aria-disabled', 'true');
            els.btnCopyImg.disabled = true;
            els.btnCopySvg.disabled = true;
        }

        function scheduleGenerate(delay) {
            if (timer) { clearTimeout(timer); }
            requestSeq++;  // 使在途请求失效，避免旧错误覆盖新输入状态
            showError('');
            timer = setTimeout(function () { timer = null; generate(); }, delay || 300);
        }

        function generate() {
            if (timer) { clearTimeout(timer); timer = null; }
            var opts = collectState();
            renderState();
            if (!opts.text.trim()) {
                showError('');
                resetResult();
                return;
            }
            var seq = ++requestSeq;
            els.btnGenerate.disabled = true;
            els.previewStatus.textContent = '正在生成…';
            global.DuckCgi.call({
                script: 'code_api.py',
                method: 'POST',
                body: buildPayload(opts)
            }).then(function (data) {
                if (seq !== requestSeq) { return; }
                lastResult = data;
                showError('');
                els.previewImg.src = previewSrc(data.image, data.format);
                els.previewImg.hidden = false;
                els.previewPlaceholder.hidden = true;
                els.previewStatus.textContent = '生成成功';
                els.bcMeta.textContent = formatMeta(data);
                els.btnDownload.setAttribute('href', data.download_url || '#');
                els.btnDownload.setAttribute('download', data.filename || ('code.' + data.extension));
                els.btnDownload.setAttribute('aria-disabled', data.download_url ? 'false' : 'true');
                els.btnCopyImg.disabled = data.format !== 'png';
                els.btnCopySvg.disabled = data.format !== 'svg';
                if (data.format === 'svg') {
                    els.svgCode.textContent = data.image;
                    els.svgCodeBox.hidden = false;
                } else {
                    els.svgCode.textContent = '';
                    els.svgCodeBox.hidden = true;
                }
            }).catch(function (err) {
                if (seq !== requestSeq) { return; }
                showError(err.message || '生成失败');
                resetResult();
            }).then(function () {
                if (seq === requestSeq) { els.btnGenerate.disabled = false; }
            });
        }

        function copyText(text, okMessage) {
            if (!global.navigator || !global.navigator.clipboard) {
                showToast('当前环境不支持剪贴板访问', true);
                return;
            }
            global.navigator.clipboard.writeText(text).then(function () {
                showToast(okMessage);
            }).catch(function () {
                showToast('复制失败', true);
            });
        }

        function copyImage() {
            if (!lastResult || lastResult.format !== 'png' || !global.ClipboardItem ||
                !global.navigator || !global.navigator.clipboard || !global.navigator.clipboard.write) {
                showToast('当前环境不支持复制图片', true);
                return;
            }
            var bin = atob(lastResult.image);
            var bytes = new Uint8Array(bin.length);
            for (var i = 0; i < bin.length; i++) { bytes[i] = bin.charCodeAt(i); }
            var blob = new Blob([bytes], { type: 'image/png' });
            global.navigator.clipboard.write([new global.ClipboardItem({ 'image/png': blob })])
                .then(function () { showToast('图片已复制'); })
                .catch(function () { showToast('复制图片失败', true); });
        }

        function updateThemeButton() {
            var dark = document.documentElement.getAttribute('data-theme') === 'dark';
            els.btnTheme.textContent = dark ? '☀️ 浅色' : '🌙 深色';
        }

        // 事件绑定
        els.kindTabs.forEach(function (tab) {
            tab.addEventListener('click', function () {
                var kind = tab.getAttribute('data-kind');
                if (kind === state.kind) { return; }
                var prevDefaults = KIND_DEFAULTS[state.kind];
                var nextDefaults = KIND_DEFAULTS[kind];
                var scale = Number(state.scale) === prevDefaults.scale ? nextDefaults.scale : state.scale;
                var border = Number(state.border) === prevDefaults.border ? nextDefaults.border : state.border;
                state = normalizeOptions(Object.assign({}, state, {
                    kind: kind, scale: scale, border: border,
                    text: kind === 'barcode' ? String(state.text).slice(0, MAX_BARCODE_CHARS) : state.text
                }));
                renderState();
                generate();
            });
        });
        els.levelTabs.forEach(function (tab) {
            tab.addEventListener('click', function () {
                state.error = tab.getAttribute('data-error');
                renderState();
                generate();
            });
        });
        els.formatTabs.forEach(function (tab) {
            tab.addEventListener('click', function () {
                state.format = tab.getAttribute('data-format');
                renderState();
                if (state.text.trim()) { generate(); }
            });
        });
        els.form.addEventListener('submit', function (e) { e.preventDefault(); generate(); });
        els.inpText.addEventListener('input', function () {
            collectState();
            renderState();
            scheduleGenerate(300);
        });
        [els.inpScale, els.inpBorder, els.inpBarHeight, els.inpDarkHex, els.inpLightHex].forEach(function (input) {
            input.addEventListener('input', function () {
                collectState();
                renderState();
                scheduleGenerate(300);
            });
        });
        els.inpDark.addEventListener('input', function () {
            els.inpDarkHex.value = els.inpDark.value.toUpperCase();
            collectState();
            renderState();
            scheduleGenerate(200);
        });
        els.inpLight.addEventListener('input', function () {
            els.inpLightHex.value = els.inpLight.value.toUpperCase();
            collectState();
            renderState();
            scheduleGenerate(200);
        });
        els.selSym.addEventListener('change', function () {
            collectState();
            renderState();
            generate();
        });
        els.chkShowText.addEventListener('change', function () {
            collectState();
            renderState();
            generate();
        });
        els.qrPresets.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-preset]');
            if (!btn) { return; }
            var preset = btn.getAttribute('data-preset');
            if (preset === 'url') { state.text = 'https://example.com'; }
            else if (preset === 'text') { state.text = '冲鸭，Duck Rush！'; }
            else if (preset === 'wifi') { state.text = 'WIFI:T:WPA;S:duck-rush;P:12345678;;'; }
            renderState();
            generate();
        });
        els.btnExample.addEventListener('click', function () {
            var sym = findSymbol(symbols, state.sym);
            state.text = sym ? sym.example : 'DUCK-2026';
            renderState();
            generate();
        });
        els.btnCopyImg.addEventListener('click', copyImage);
        els.btnCopySvg.addEventListener('click', function () {
            if (lastResult) { copyText(lastResult.image, 'SVG 源码已复制'); }
        });
        els.btnCopyCode.addEventListener('click', function () {
            if (lastResult) { copyText(lastResult.image, 'SVG 源码已复制'); }
        });
        els.btnTheme.addEventListener('click', function () {
            var dark = document.documentElement.getAttribute('data-theme') === 'dark';
            var next = dark ? 'light' : 'dark';
            document.documentElement.setAttribute('data-theme', next);
            try { localStorage.setItem('shell_theme', next); } catch (e) {}
            updateThemeButton();
        });
        els.btnReset.addEventListener('click', function () {
            var kind = state.kind;
            state = normalizeOptions(Object.assign({}, DEFAULT_STATE, { kind: kind }));
            renderState();
            showError('');
            resetResult();
            showToast('参数已重置');
        });

        renderSymbols();
        updateThemeButton();
        renderState();
        if (state.text.trim()) { generate(); }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
