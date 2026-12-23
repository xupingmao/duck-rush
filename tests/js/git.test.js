const assert = require('assert');
const fs = require('fs');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const HERE = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js');
const core = require(path.resolve(HERE, 'git.js'));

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

console.log('git.test.js');

const entries = [
    { status: 'M ', path: 'a.py', staged: true, unstaged: false, untracked: false, conflicted: false },
    { status: ' M', path: 'b.py', staged: false, unstaged: true, untracked: false, conflicted: false },
    { status: '??', path: 'c.py', staged: false, unstaged: false, untracked: true, conflicted: false },
    { status: 'UU', path: 'd.py', staged: false, unstaged: false, untracked: false, conflicted: true }
];

test('classifyStatus maps porcelain codes', () => {
    assert.deepStrictEqual(core.classifyStatus('M '), { state: 'staged', label: '已暂存', badgeClass: 'staged' });
    assert.deepStrictEqual(core.classifyStatus(' M'), { state: 'unstaged', label: '未暂存', badgeClass: 'unstaged' });
    assert.deepStrictEqual(core.classifyStatus('??'), { state: 'untracked', label: '未跟踪', badgeClass: 'untracked' });
    assert.deepStrictEqual(core.classifyStatus('UU'), { state: 'conflicted', label: '冲突', badgeClass: 'conflicted' });
    assert.strictEqual(core.classifyStatus('MM').state, 'both');
    assert.strictEqual(core.classifyStatus('R ').label, '重命名');
});

test('summarizeStatus counts each category', () => {
    assert.deepStrictEqual(core.summarizeStatus(entries), {
        total: 4, staged: 1, unstaged: 1, untracked: 1, conflicted: 1
    });
});

test('filterStatus filters by category', () => {
    assert.strictEqual(core.filterStatus(entries, 'all').length, 4);
    assert.deepStrictEqual(core.filterStatus(entries, 'staged').map(e => e.path), ['a.py']);
    assert.deepStrictEqual(core.filterStatus(entries, 'unstaged').map(e => e.path), ['b.py']);
    assert.deepStrictEqual(core.filterStatus(entries, 'untracked').map(e => e.path), ['c.py']);
    assert.deepStrictEqual(core.filterStatus(entries, 'conflicted').map(e => e.path), ['d.py']);
});

test('formatDiffHtml escapes HTML and highlights lines', () => {
    const html = core.formatDiffHtml('--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new<script>');
    assert(html.includes('<span class="diff-meta">--- a/x</span>'));
    assert(html.includes('<span class="diff-hunk">@@ -1 +1 @@</span>'));
    assert(html.includes('<span class="diff-del">-old</span>'));
    assert(html.includes('<span class="diff-add">+new&lt;script&gt;</span>'));
    assert(!html.includes('<script>'));
});

test('buildActionPayload and buildQuery', () => {
    assert.deepStrictEqual(core.buildActionPayload('stage', { paths: ['a.py'] }), {
        endpoint: 'action', action: 'stage', paths: ['a.py']
    });
    assert.deepStrictEqual(core.buildQuery('overview', '/repo', { limit: 10 }), {
        endpoint: 'overview', repo: '/repo', limit: 10
    });
    assert.deepStrictEqual(core.buildQuery('status', ''), { endpoint: 'status' });
});

test('shortSha, formatDate and buildCommitLabel', () => {
    assert.strictEqual(core.shortSha('0123456789abcdef'), '01234567');
    assert.strictEqual(core.formatDate('2026-12-23T01:59:42+08:00'), '2026-12-23 01:59');
    const label = core.buildCommitLabel({
        sha: '0123456789abcdef', author: 'Alice', date: '2026-12-23T01:59:42+08:00'
    });
    assert.strictEqual(label, '01234567 · Alice · 2026-12-23 01:59');
});

test('commitFileBadge maps diff-tree status letters', () => {
    assert.deepStrictEqual(core.commitFileBadge('A'), { label: '新增', badgeClass: 'added' });
    assert.deepStrictEqual(core.commitFileBadge('D'), { label: '删除', badgeClass: 'deleted' });
    assert.deepStrictEqual(core.commitFileBadge('R100'), { label: '重命名', badgeClass: 'modified' });
    assert.deepStrictEqual(core.commitFileBadge('M'), { label: '修改', badgeClass: 'modified' });
});

test('tab-driven three-column layout markup is present', () => {
    const html = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/pages/git.html'), 'utf8');
    const css = fs.readFileSync(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/css/git.css'), 'utf8');
    const topRow = html.slice(html.indexOf('class="git-card git-top-row"'), html.indexOf('<!-- select: 分支切换 -->'));
    const extrasPane = html.slice(html.indexOf('data-pane="extras"'), html.indexOf('id="resultOverlay"'));
    assert(!topRow.includes('id="statusStrip"'));
    assert(extrasPane.includes('id="statusStrip"'));
    assert(html.includes('id="selBranch"'));
    assert(html.includes('data-tab="workspace"'));
    assert(html.includes('data-tab="history"'));
    assert(html.includes('id="statusList"') && html.includes('id="wsDiffContent"') && html.includes('id="actionHistory"'));
    assert(html.includes('id="logList"') && html.includes('id="commitFilesList"') && html.includes('id="histDiffContent"'));
    assert(/\.git-cols-workspace\s*\{[^}]*grid-template-columns:[^}]*\}/.test(css));
    assert(/\.git-cols-history\s*\{[^}]*grid-template-columns:[^}]*\}/.test(css));
});

console.log('  passed: ' + passed);
