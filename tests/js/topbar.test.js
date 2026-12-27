/**
 * topbar.js 组件纯逻辑与页面接入单元测试（仅依赖标准库）
 * 运行: node tests/js/topbar.test.js
 */
const fs = require('fs');
const path = require('path');
const assert = require('assert');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const WEB = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools');
const Topbar = require(path.resolve(WEB, 'js/components/topbar.js'));

let passed = 0;
function test(name, fn) {
    try { fn(); passed++; console.log('  ok  - ' + name); }
    catch (e) { console.error('  FAIL- ' + name); console.error('       ' + e.message); process.exitCode = 1; }
}

console.log('topbar.test.js');

test('escapeHtml neutralizes HTML special characters', () => {
    assert.strictEqual(Topbar.escapeHtml('<b>"a" & \'b\'</b>'),
        '&lt;b&gt;&quot;a&quot; &amp; &#39;b&#39;&lt;/b&gt;');
    assert.strictEqual(Topbar.escapeHtml(null), '');
});

test('buildItemHtml renders chip by default with id, title and hidden', () => {
    const html = Topbar.buildItemHtml({ id: 'mdFileName', text: '未打开文件', title: '文件名', hidden: true });
    assert.strictEqual(html,
        '<span id="mdFileName" class="tb-chip" title="文件名" hidden>未打开文件</span>');
});

test('buildItemHtml supports subtitle, badge and tone variants', () => {
    assert.strictEqual(
        Topbar.buildItemHtml({ id: 'dictStats', text: '3 个 key', variant: 'subtitle' }),
        '<span id="dictStats" class="tb-subtitle">3 个 key</span>');
    assert.strictEqual(
        Topbar.buildItemHtml({ id: 'csvDirty', text: '未保存', variant: 'badge', tone: 'warn', hidden: true }),
        '<span id="csvDirty" class="tb-badge warn" hidden>未保存</span>');
    assert.strictEqual(
        Topbar.buildItemHtml({ text: 'x', variant: 'unknown' }),
        '<span class="tb-chip">x</span>');
});

test('buildItemHtml escapes text and attributes', () => {
    const html = Topbar.buildItemHtml({ id: 'a"b', text: '<img src=x>', title: '"t"' });
    assert.ok(html.includes('id="a&quot;b"'));
    assert.ok(html.includes('title="&quot;t&quot;"'));
    assert.ok(html.includes('&lt;img src=x&gt;'));
    assert.ok(!html.includes('<img'));
});

test('buildActionHtml renders button variants, standalone and disabled', () => {
    assert.strictEqual(
        Topbar.buildActionHtml({ id: 'btnEdit', text: '编辑' }),
        '<button id="btnEdit" type="button" class="tb-btn">编辑</button>');
    assert.strictEqual(
        Topbar.buildActionHtml({ id: 'btnSave', text: '保存', variant: 'primary' }),
        '<button id="btnSave" type="button" class="tb-btn primary">保存</button>');
    assert.strictEqual(
        Topbar.buildActionHtml({ id: 'btnTheme', text: '🌙 深色', title: '切换明暗主题', variant: 'ghost', standalone: true }),
        '<button id="btnTheme" type="button" class="tb-btn ghost standalone-only" title="切换明暗主题">🌙 深色</button>');
    assert.strictEqual(
        Topbar.buildActionHtml({ id: 'btnRun', text: '运行', disabled: true, hidden: true }),
        '<button id="btnRun" type="button" class="tb-btn" disabled hidden>运行</button>');
});

test('buildTopbarHtml keeps brand, items, spacer and actions order', () => {
    const html = Topbar.buildTopbarHtml({
        brand: '📝 Markdown',
        items: [{ id: 'mdFileName', text: '未打开文件' }],
        actions: [{ id: 'btnEdit', text: '编辑' }, { id: 'btnSave', text: '保存', variant: 'active' }]
    });
    assert.ok(html.startsWith('<header class="tb-root" role="banner">'));
    assert.ok(html.includes('<span class="tb-brand">📝 Markdown</span>'));
    assert.ok(html.indexOf('tb-brand') < html.indexOf('mdFileName'));
    assert.ok(html.indexOf('mdFileName') < html.indexOf('class="tb-spacer"'));
    assert.ok(html.indexOf('class="tb-spacer"') < html.indexOf('btnEdit'));
    assert.ok(html.indexOf('btnEdit') < html.indexOf('btnSave'));
    assert.ok(html.includes('<div class="tb-actions">'));
    assert.ok(html.endsWith('</header>'));
    assert.ok(html.includes('<button id="btnEdit" type="button" class="tb-btn">编辑</button>'));
});

test('Topbar exposes component API including declarative initAll', () => {
    assert.strictEqual(typeof Topbar, 'function');
    assert.strictEqual(typeof Topbar.create, 'function');
    assert.strictEqual(typeof Topbar.initAll, 'function');
    const src = fs.readFileSync(path.resolve(WEB, 'js/components/topbar.js'), 'utf8');
    assert.ok(src.includes('DOMContentLoaded'), 'auto-initializes declarative mounts');
    for (const m of ['getItem', 'getButton', 'setText', 'setVisible', 'setDisabled', 'setActive', 'on', 'off', 'trigger', 'destroy']) {
        assert.strictEqual(typeof Topbar.prototype[m], 'function', 'missing ' + m);
    }
});

const PAGES = [
    {
        html: 'pages/markdown.html', js: 'js/markdown.js', css: 'css/markdown.css',
        mount: 'mdTopbar', brand: '📝 Markdown',
        ids: ['mdFileName', 'btnEdit', 'btnPreview', 'btnUpload', 'btnSave']
    },
    {
        html: 'pages/csv.html', js: 'js/csv.js', css: 'css/csv.css',
        mount: 'csvTopbar', brand: '📊 CSV 编辑器',
        ids: ['csvFileName', 'csvDirty', 'btnTheme', 'btnNew', 'btnExport', 'btnSave']
    },
    {
        html: 'pages/dict.html', js: 'js/dict.js', css: 'css/dict.css',
        mount: 'dictTopbar', brand: '📖 字典',
        ids: ['dictStats', 'btnTheme', 'btnRefresh']
    },
    {
        html: 'pages/scripts/scripts.html', js: 'js/scripts.js', css: 'css/scripts.css',
        mount: 'rsTopbar', brand: '📜 运行脚本', level: 2,
        ids: ['rsLangBadge', 'rsFileName', 'btnNew', 'btnRefresh', 'btnSave']
    },
    {
        html: 'pages/userdata.html', js: 'js/userdata.js', css: 'css/userdata.css',
        mount: 'udTopbar', brand: '🗂️ 用户数据管理',
        ids: ['udRoot', 'btnTheme', 'btnRefresh']
    }
];

for (const page of PAGES) {
    test('page wires up Topbar: ' + page.html, () => {
        const prefix = page.level === 2 ? '../../' : '../';
        const html = fs.readFileSync(path.resolve(WEB, page.html), 'utf8');
        const js = fs.readFileSync(path.resolve(WEB, page.js), 'utf8');
        const css = fs.readFileSync(path.resolve(WEB, page.css), 'utf8');
        assert.ok(html.includes(prefix + 'css/topbar.css'), 'missing topbar.css');
        assert.ok(html.includes(prefix + 'js/components/topbar.js'), 'missing topbar.js');
        assert.ok(html.includes('id="' + page.mount + '"'), 'missing mount');
        assert.ok(js.includes(page.mount), 'missing Topbar construction');
        assert.ok(js.includes(page.brand), 'missing brand');
        for (const id of page.ids) {
            assert.ok(js.includes("'" + id + "'") || js.includes('"' + id + '"'), 'missing id ' + id);
        }
        assert.ok(!/linear-gradient\(135deg,\s*#667eea/.test(css), 'legacy topbar gradient still in page css');
        assert.ok(!/class="[a-z]+-topbar"/.test(html), 'legacy topbar markup still in page html');
    });
}

const DECLARATIVE_PAGES = [
    ['pages/home.html', '🦆 Web工具索引', []],
    ['pages/text/text-convert.html', '文本分割工具', []],
    ['pages/text/text-codec.html', '文本编解码工具', []],
    ['pages/text/text-shell.html', '⌨ Shell文本处理', []],
    ['pages/text/text-diff.html', '文本 Diff 对比工具', []],
    ['pages/json.html', 'JSON 工具', []],
    ['pages/json/json-diff.html', 'JSON Diff 对比工具', []],
    ['pages/image-diff.html', '图片像素对比工具', []],
    ['pages/pixel-editor.html', '像素编辑器', []],
    ['pages/localstorage-manager.html', 'LocalStorage管理器', []],
    ['pages/calculator/math-calculator.html', '数学计算器', []],
    ['pages/calculator/investment-calculator.html', '投资计算器', []],
    ['pages/calculator/calorie-calculator.html', '🔥 热量计算器', []],
    ['pages/projects/awesome-projects.html', 'Awesome GitHub 项目导航', []],
    ['pages/calendar/calendar.html', 'Duck日历', ['btn-new', 'btn-theme', 'btn-refresh']],
    ['pages/timestamp.html', '时间戳转换器', []],
    ['pages/emoji.html', '😃 Emoji 表情选择器', []],
    ['pages/calculator/portfolio-calculator.html', '投资组合计算器', []],
    ['pages/install-user-scripts.html', '用户脚本安装工具', []]
];

for (const [rel, brand, actionIds] of DECLARATIVE_PAGES) {
    test('declarative Topbar: ' + rel, () => {
        const html = fs.readFileSync(path.resolve(WEB, rel), 'utf8');
        const prefix = '../'.repeat(rel.split('/').length - 1);
        assert.ok(html.includes(prefix + 'css/topbar.css'), 'missing topbar.css');
        assert.ok(html.includes(prefix + 'js/components/topbar.js'), 'missing topbar.js');
        const m = html.match(/data-topbar='([^']+)'/);
        assert.ok(m, 'missing data-topbar config');
        const cfg = Topbar.optionsFromAttributes(mockNode({
            'data-topbar': m[1].replace(/&#39;/g, "'").replace(/&amp;/g, '&')
        }));
        assert.strictEqual(cfg.brand, brand, 'brand mismatch');
        const rendered = Topbar.buildTopbarHtml(cfg);
        assert.ok(rendered.includes('<span class="tb-brand">' + brand + '</span>'), 'brand not rendered');
        for (const id of actionIds) {
            assert.ok(rendered.includes('id="' + id + '"'), 'missing action id ' + id);
        }
        assert.ok(!/<header[^>]*>|<div class="app-header">/.test(html.split('<body>')[1]), 'legacy header markup remains');
    });
}

function mockNode(attrs) {
    return {
        attributes: Object.keys(attrs).map(name => ({ name, value: attrs[name] })),
        getAttribute(name) {
            return Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name] : null;
        }
    };
}

test('optionsFromAttributes reads flat data-topbar-* attributes', () => {
    const opts = Topbar.optionsFromAttributes(mockNode({
        'data-topbar': '',
        'data-topbar-brand': 'JSON 工具',
        'data-topbar-subtitle': '格式化 / 树形展开'
    }));
    assert.strictEqual(opts.brand, 'JSON 工具');
    assert.deepStrictEqual(opts.items, [{ text: '格式化 / 树形展开', variant: 'subtitle' }]);
    const html = Topbar.buildTopbarHtml(opts);
    assert.ok(html.includes('<span class="tb-brand">JSON 工具</span>'));
    assert.ok(html.includes('<span class="tb-subtitle">格式化 / 树形展开</span>'));
});

test('optionsFromAttributes gives data-topbar-* precedence over data-topbar JSON', () => {
    const opts = Topbar.optionsFromAttributes(mockNode({
        'data-topbar': '{"brand":"旧标题","className":"base","items":[{"text":"旧副标题","variant":"subtitle"},{"text":"文件名"}]}',
        'data-topbar-brand': '新标题',
        'data-topbar-subtitle': '新副标题'
    }));
    assert.strictEqual(opts.brand, '新标题');
    assert.strictEqual(opts.className, 'base');
    assert.strictEqual(opts.items.length, 2);
    assert.deepStrictEqual(opts.items[0], { text: '新副标题', variant: 'subtitle' });
    assert.strictEqual(opts.items[1].text, '文件名');
});

test('optionsFromAttributes supports flush switch and className override', () => {
    const added = Topbar.optionsFromAttributes(mockNode({
        'data-topbar': '{"brand":"日历"}',
        'data-topbar-flush': ''
    }));
    assert.strictEqual(added.className, 'tb-flush');

    const merged = Topbar.optionsFromAttributes(mockNode({
        'data-topbar': '{"brand":"日历","className":"base"}',
        'data-topbar-flush': ''
    }));
    assert.strictEqual(merged.className, 'base tb-flush');

    const removed = Topbar.optionsFromAttributes(mockNode({
        'data-topbar': '{"brand":"日历","className":"base tb-flush"}',
        'data-topbar-flush': 'false'
    }));
    assert.strictEqual(removed.className, 'base');

    const overridden = Topbar.optionsFromAttributes(mockNode({
        'data-topbar': '{"brand":"日历","className":"base"}',
        'data-topbar-class-name': 'custom'
    }));
    assert.strictEqual(overridden.className, 'custom');
});

test('optionsFromAttributes parses JSON arrays and nested JSON values', () => {
    const opts = Topbar.optionsFromAttributes(mockNode({
        'data-topbar': '{"brand":"日历"}',
        'data-topbar-items': '[{"id":"cur","text":"2026年12月"}]',
        'data-topbar-actions': '[{"id":"btn-new","text":"新建","variant":"primary"}]',
        'data-topbar-delay': '{"show":0,"hide":150}'
    }));
    assert.deepStrictEqual(opts.items, [{ id: 'cur', text: '2026年12月' }]);
    assert.deepStrictEqual(opts.actions, [{ id: 'btn-new', text: '新建', variant: 'primary' }]);
    assert.deepStrictEqual(opts.delay, { show: 0, hide: 150 });
    assert.ok(Topbar.buildTopbarHtml(opts).includes('id="btn-new"'));
});

test('optionsFromAttributes warns on invalid JSON instead of failing silently', () => {
    const origWarn = console.warn;
    const messages = [];
    console.warn = (msg) => messages.push(msg);
    try {
        const bad = Topbar.optionsFromAttributes(mockNode({
            'data-topbar': '{"brand":',
            'data-topbar-actions': '[invalid]'
        }));
        assert.deepStrictEqual(bad.actions, []);
        assert.strictEqual(bad.brand, undefined);
        assert.ok(messages.length >= 2, 'expected warnings for both broken attributes');
        assert.ok(messages[0].includes('[Topbar]'));
    } finally {
        console.warn = origWarn;
    }
    const clean = Topbar.optionsFromAttributes(mockNode({ 'data-topbar': '' }));
    assert.deepStrictEqual(clean, {});
});

test('topbar pages are flush: no body padding or calc(100vh - Npx) in page styles', () => {
    const pages = PAGES.map(p => p.html).concat(DECLARATIVE_PAGES.map(p => p[0]));
    for (const rel of pages) {
        const html = fs.readFileSync(path.resolve(WEB, rel), 'utf8');
        const styles = (html.match(/<style[^>]*>[\s\S]*?<\/style>/g) || [])
            .concat(rel === 'pages/calendar/calendar.html'
                ? [fs.readFileSync(path.resolve(WEB, 'css/calendar.css'), 'utf8')] : []);
        for (const css of styles) {
            const bodies = css.match(/(?:^|\n)\s*body\s*\{[^}]*\}/g) || [];
            for (const rule of bodies) {
                assert.ok(!/(?<![\w-])padding\s*:/.test(rule), rel + ' has body padding: ' + rule.trim());
            }
            assert.ok(!/min-height\s*:\s*calc\(100vh\s*-\s*\d+px\)/.test(css), rel + ' has viewport padding math');
        }
    }
});

test('migrated page styles keep balanced braces and main padding', () => {
    const pages = PAGES.map(p => p.html).concat(DECLARATIVE_PAGES.map(p => p[0]));
    const mainPadded = [
        'pages/calculator/calorie-calculator.html',
        'pages/calculator/investment-calculator.html',
        'pages/calculator/math-calculator.html',
        'pages/home.html',
        'pages/install-user-scripts.html',
        'pages/localstorage-manager.html',
        'pages/projects/awesome-projects.html',
        'pages/text/text-codec.html',
        'pages/text/text-convert.html',
        'pages/text/text-shell.html'
    ];
    for (const rel of pages) {
        const html = fs.readFileSync(path.resolve(WEB, rel), 'utf8');
        for (const block of html.match(/<style[^>]*>[\s\S]*?<\/style>/g) || []) {
            const css = block.replace(/^<style[^>]*>/, '').replace(/<\/style>$/, '');
            let depth = 0;
            for (const line of css.split(/\r?\n/)) {
                depth += (line.match(/\{/g) || []).length - (line.match(/\}/g) || []).length;
                assert.ok(depth >= 0, rel + ' has an unmatched closing brace');
            }
            assert.strictEqual(depth, 0, rel + ' has unbalanced braces');
        }
        if (mainPadded.includes(rel)) {
            const mainRule = (html.match(/(?:^|\n)[ \t]*main\s*\{[^}]*\}/) || [])[0] || '';
            assert.ok(/padding\s*:\s*(?!0\b)/.test(mainRule), rel + ' lost main padding');
        }
    }
});

test('topbar.css defines shared gradient and button states', () => {
    const css = fs.readFileSync(path.resolve(WEB, 'css/topbar.css'), 'utf8');
    for (const token of ['.tb-root', '.tb-brand', '.tb-chip', '.tb-subtitle', '.tb-badge.warn',
        '.tb-spacer', '.tb-actions', '.tb-btn', '.tb-btn.primary', '.tb-btn.active',
        '.tb-btn.ghost', '.standalone-only', 'linear-gradient']) {
        assert.ok(css.includes(token), 'missing ' + token);
    }
});

console.log('  ' + passed + ' passed');
