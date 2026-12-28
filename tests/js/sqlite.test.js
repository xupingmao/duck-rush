const assert = require('assert');
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const core = require(path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js/sqlite.js'));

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

console.log('sqlite.test.js');

test('escapeHtml escapes special chars and null', () => {
    assert.strictEqual(core.escapeHtml('<a href="x">&\''), '&lt;a href=&quot;x&quot;&gt;&amp;&#39;');
    assert.strictEqual(core.escapeHtml(null), '');
    assert.strictEqual(core.escapeHtml(undefined), '');
});

test('formatCell renders NULL and primitives', () => {
    assert.strictEqual(core.formatCell(null), 'NULL');
    assert.strictEqual(core.formatCell(undefined), 'NULL');
    assert.strictEqual(core.formatCell(42), '42');
    assert.strictEqual(core.formatCell('hi'), 'hi');
});

test('quoteIdent escapes double quotes', () => {
    assert.strictEqual(core.quoteIdent('users'), '"users"');
    assert.strictEqual(core.quoteIdent('a"b'), '"a""b"');
});

test('buildCsv quotes commas, quotes and newlines', () => {
    const csv = core.buildCsv(['name', 'note'], [['张三', 'a,b'], ['李四', 'say "hi"\nnext']]);
    assert.strictEqual(csv, [
        'name,note',
        '张三,"a,b"',
        '李四,"say ""hi""\nnext"'
    ].join('\r\n'));
    assert.strictEqual(core.buildCsv(['a'], []), 'a');
});

test('buildInsertSql uses placeholders', () => {
    assert.strictEqual(core.buildInsertSql('users', ['id', 'name']),
        'INSERT INTO "users" ("id", "name") VALUES (?, ?);');
});

test('buildCreateTableSql assembles column definitions', () => {
    const sql = core.buildCreateTableSql('users', [
        { name: 'id', type: 'INTEGER', pk: true },
        { name: 'name', type: 'TEXT', notnull: true },
        { name: 'age', type: 'INTEGER' }
    ]);
    assert.strictEqual(sql, [
        'CREATE TABLE "users" (',
        '  "id" INTEGER PRIMARY KEY,',
        '  "name" TEXT NOT NULL,',
        '  "age" INTEGER',
        ');'
    ].join('\n'));
});

test('stripSqlLiterals removes comments and keeps structure', () => {
    assert.strictEqual(core.stripSqlLiterals("SELECT '--x' -- comment\n FROM t /* block */"),
        'SELECT    \n FROM t  ');
});

test('isWriteSql distinguishes read and write statements', () => {
    assert.strictEqual(core.isWriteSql('SELECT * FROM users'), false);
    assert.strictEqual(core.isWriteSql("SELECT 'DROP TABLE' FROM users"), false);
    assert.strictEqual(core.isWriteSql('PRAGMA table_info("users")'), false);
    assert.strictEqual(core.isWriteSql('-- note\nWITH c AS (SELECT 1) SELECT * FROM c'), false);
    assert.strictEqual(core.isWriteSql('DELETE FROM users WHERE id=1'), true);
    assert.strictEqual(core.isWriteSql('WITH c AS (SELECT 1) DELETE FROM users'), true);
    assert.strictEqual(core.isWriteSql('CREATE TABLE t (id INTEGER)'), true);
});

test('parseUrlState reads and sanitizes tab', () => {
    assert.deepStrictEqual(core.parseUrlState('?path=C%3A%5Ct.db&tab=sql&table=items'),
        { path: 'C:\\t.db', tab: 'sql', table: 'items' });
    assert.deepStrictEqual(core.parseUrlState(''), { path: '', tab: 'data', table: '' });
    assert.strictEqual(core.parseUrlState('?tab=unknown').tab, 'data');
});

test('buildUrlQuery encodes resource state', () => {
    assert.strictEqual(core.buildUrlQuery({ path: 'a.db', tab: 'data', table: 'users' }),
        '?path=a.db&table=users');
    assert.strictEqual(core.buildUrlQuery({ path: 'a.db', tab: 'sql', table: '' }),
        '?path=a.db&tab=sql');
    assert.strictEqual(core.buildUrlQuery({}), '');
});

console.log('passed: ' + passed);
