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

test('Topbar exposes component API', () => {
    assert.strictEqual(typeof Topbar, 'function');
    assert.strictEqual(typeof Topbar.create, 'function');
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

test('topbar.css defines shared gradient and button states', () => {
    const css = fs.readFileSync(path.resolve(WEB, 'css/topbar.css'), 'utf8');
    for (const token of ['.tb-root', '.tb-brand', '.tb-chip', '.tb-subtitle', '.tb-badge.warn',
        '.tb-spacer', '.tb-actions', '.tb-btn', '.tb-btn.primary', '.tb-btn.active',
        '.tb-btn.ghost', '.standalone-only', 'linear-gradient']) {
        assert.ok(css.includes(token), 'missing ' + token);
    }
});

console.log('  ' + passed + ' passed');
