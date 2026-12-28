# -*- coding: utf-8 -*-
"""SQLite Web 共享数据层：目录浏览、表结构、分页数据、行编辑与受控 SQL 执行。

仅依赖 Python 标准库，供 ``web-tools/wsgi/sqlite_api.py`` 使用。
所有外部输入都经过白名单与限额校验：

- 路径仅允许 ``SQLITE_EXTENSIONS`` 内的本地文件，拒绝符号链接与超大文件；
- SQL 仅允许单条语句，禁止 ``ATTACH`` / ``DETACH`` / ``LOAD_EXTENSION`` /
  ``VACUUM`` 以及写类 ``PRAGMA``；
- 查询受超时、最大行数与结果体积约束，写操作使用参数化语句防止注入。
"""

import os
import re
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple

# ── 资源限额（集中定义） ────────────────────────────────────────────
SQLITE_EXTENSIONS: Tuple[str, ...] = (".db", ".sqlite", ".sqlite3", ".db3", ".s3db")
MAX_DB_BYTES: int = 200 * 1024 * 1024          # 单个数据库文件 200 MB
MAX_BROWSE_ENTRIES: int = 200                  # 单次目录浏览最多 200 条
MAX_SQL_CHARS: int = 10000                     # 单条 SQL 最长 10000 字符
MAX_ROWS: int = 500                            # 单次查询最多返回 500 行
MIN_LIMIT: int = 1                             # 分页 limit 下限
MAX_LIMIT: int = 500                           # 分页 limit 上限
DEFAULT_LIMIT: int = 50                        # 默认分页大小
MAX_RESULT_BYTES: int = 2 * 1024 * 1024        # 结果文本体积上限 2 MB
MAX_CELL_CHARS: int = 20000                    # 单个单元格最多 20000 字符
MAX_TABLES: int = 200                          # 单个库最多展示 200 个对象
MAX_COLUMNS: int = 200                         # 单张表最多展示 200 个字段
MAX_VALUES: int = 200                          # 单次行写入最多 200 个字段
SQL_TIMEOUT_MS: int = 5000                     # 单条 SQL 执行超时 5000 ms

ALLOWED_PRAGMAS: Tuple[str, ...] = (
    "table_info", "table_xinfo", "index_list", "index_info", "index_xinfo",
    "foreign_key_list", "database_list", "user_version", "application_id",
    "schema_version", "journal_mode", "page_count", "page_size",
    "freelist_count", "integrity_check", "quick_check", "encoding",
    "busy_timeout", "compile_options", "function_list",
)

_READ_HEADS: Set[str] = {"SELECT", "WITH", "VALUES", "EXPLAIN", "PRAGMA"}
_WRITE_WORDS: Set[str] = {
    "INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "REPLACE",
    "TRIGGER", "VACUUM", "ATTACH", "DETACH", "REINDEX", "ANALYZE",
    "BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE",
}
_FORBIDDEN_WORDS: Set[str] = {"ATTACH", "DETACH", "LOAD_EXTENSION", "VACUUM"}
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PRAGMA_RE = re.compile(r"^\s*PRAGMA\s+(?:([A-Za-z_][A-Za-z0-9_]*)\s*\.)?([A-Za-z_][A-Za-z0-9_]*)", re.I)


class SqliteWebError(Exception):
    """SQLite Web 操作中的可预期错误。"""


def defaults() -> Dict[str, Any]:
    """返回前端所需的扩展名与限额配置。"""
    return {
        "extensions": list(SQLITE_EXTENSIONS),
        "max_db_bytes": MAX_DB_BYTES,
        "max_browse_entries": MAX_BROWSE_ENTRIES,
        "max_sql_chars": MAX_SQL_CHARS,
        "max_rows": MAX_ROWS,
        "max_limit": MAX_LIMIT,
        "default_limit": DEFAULT_LIMIT,
        "max_cell_chars": MAX_CELL_CHARS,
        "sql_timeout_ms": SQL_TIMEOUT_MS,
    }


def quote_ident(name: str) -> str:
    """用双引号安全包裹 SQLite 标识符。"""
    text = str(name or "").strip()
    if not text or "\x00" in text:
        raise SqliteWebError("标识符不能为空")
    return '"' + text.replace('"', '""') + '"'


def _check_extension(path: str) -> None:
    ext = os.path.splitext(path)[1].lower()
    if ext not in SQLITE_EXTENSIONS:
        raise SqliteWebError("仅支持 SQLite 数据库文件: %s" % ", ".join(SQLITE_EXTENSIONS))


def resolve_path(path: Any, allow_create: bool = False) -> str:
    """校验数据库路径并返回绝对路径；拒绝符号链接与超限文件。"""
    raw = str(path or "").strip()
    if not raw:
        raise SqliteWebError("缺少数据库路径")
    if "\x00" in raw:
        raise SqliteWebError("数据库路径包含非法字符")
    full = os.path.abspath(os.path.expanduser(raw))
    _check_extension(full)
    if os.path.islink(full):
        raise SqliteWebError("拒绝操作符号链接指向的数据库")

    real = os.path.realpath(full)
    _check_extension(real)
    if os.path.isdir(full) or os.path.isdir(real):
        raise SqliteWebError("路径是目录，不是数据库文件: %s" % full)

    if os.path.exists(full):
        if not os.path.isfile(real):
            raise SqliteWebError("不是普通文件: %s" % full)
        size = os.path.getsize(real)
        if size > MAX_DB_BYTES:
            raise SqliteWebError("数据库文件超过 %d 字节上限" % MAX_DB_BYTES)
        return full

    if not allow_create:
        raise SqliteWebError("数据库文件不存在: %s" % full)
    parent = os.path.dirname(full)
    if not os.path.isdir(parent):
        raise SqliteWebError("父目录不存在: %s" % parent)
    return full


def browse_dir(dir_path: Optional[str] = None) -> Dict[str, Any]:
    """列出目录及 SQLite 数据库文件，最多返回 MAX_BROWSE_ENTRIES 条。"""
    raw = str(dir_path or "").strip() or os.path.expanduser("~")
    full = os.path.abspath(os.path.expanduser(raw))
    if not os.path.isdir(full):
        raise SqliteWebError("目录不存在: %s" % full)
    parent = os.path.dirname(full.rstrip("\\/")) or full
    entries: List[Dict[str, Any]] = []
    truncated = False
    try:
        with os.scandir(full) as it:
            for entry in it:
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir():
                        entries.append({"name": entry.name, "path": entry.path,
                                        "is_dir": True, "is_db": False, "size": 0})
                        continue
                    if not entry.is_file():
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext in SQLITE_EXTENSIONS:
                        stat = entry.stat()
                        entries.append({"name": entry.name, "path": entry.path,
                                        "is_dir": False, "is_db": True,
                                        "size": stat.st_size})
                    if len(entries) >= MAX_BROWSE_ENTRIES + 1:
                        truncated = True
                        break
                except OSError:
                    continue
    except OSError as exc:
        raise SqliteWebError("读取目录失败: %s" % exc) from exc

    entries.sort(key=lambda x: (not bool(x["is_dir"]), str(x["name"]).lower()))
    if truncated:
        entries = entries[:MAX_BROWSE_ENTRIES]
    return {"dir": full, "parent": parent, "entries": entries, "truncated": truncated}


@contextmanager
def _open_db(path: str, readonly: bool = False) -> Iterator[sqlite3.Connection]:
    """打开连接并施加超时保护，退出时清理 progress handler。"""
    try:
        conn = sqlite3.connect(path, timeout=SQL_TIMEOUT_MS / 1000.0,
                               isolation_level=None)
    except sqlite3.Error as exc:
        raise SqliteWebError("打开数据库失败: %s" % exc) from exc
    deadline = time.monotonic() + SQL_TIMEOUT_MS / 1000.0

    def _progress() -> int:
        return 1 if time.monotonic() > deadline else 0

    conn.set_progress_handler(_progress, 1000)
    try:
        if readonly:
            conn.execute("PRAGMA query_only = ON")
        yield conn
    except sqlite3.Error as exc:
        raise SqliteWebError("SQLite 执行失败: %s" % exc) from exc
    finally:
        try:
            conn.set_progress_handler(None, 0)
        finally:
            conn.close()


def _serialize_cell(value: Any) -> Any:
    """把单元格转成 JSON 可序列化值，超长 BLOB/文本做截断。"""
    if value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, bytes):
        raw = value[:MAX_CELL_CHARS // 2].hex()
        if len(value) > MAX_CELL_CHARS // 2:
            raw += "..."
        return "0x" + raw
    text = str(value)
    if len(text) > MAX_CELL_CHARS:
        return text[:MAX_CELL_CHARS] + "..."
    return text


def _fetch_rows(cursor: sqlite3.Cursor, max_rows: int = MAX_ROWS) -> Dict[str, Any]:
    """从 cursor 读取最多 max_rows 行并约束结果体积。"""
    columns = [str(desc[0]) for desc in (cursor.description or [])]
    if not columns:
        return {"columns": [], "rows": [], "truncated": False, "row_count": 0}
    rows: List[List[Any]] = []
    total_chars = 0
    truncated = False
    while True:
        raw = cursor.fetchone()
        if raw is None:
            break
        if len(rows) >= max_rows:
            truncated = True
            break
        row = [_serialize_cell(v) for v in raw]
        size = sum(len(str(v)) for v in row if v is not None)
        if rows and total_chars + size > MAX_RESULT_BYTES:
            truncated = True
            break
        rows.append(row)
        total_chars += size
    return {"columns": columns, "rows": rows, "truncated": truncated,
            "row_count": len(rows)}


def _strip_comments(sql: str) -> str:
    """去掉 SQL 注释，但保留字符串/标识符字面量中的内容。"""
    out: List[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        out.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "[":
            end = sql.find("]", i + 1)
            if end < 0:
                out.append(sql[i:])
                break
            out.append(sql[i:end + 1])
            i = end + 1
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            end = sql.find("\n", i + 2)
            i = n if end < 0 else end
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            i = n if end < 0 else end + 2
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _semicolon_positions(text: str) -> List[int]:
    """返回不在字符串/标识符字面量中的分号下标。"""
    positions: List[int] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            while i < n:
                if text[i] == quote:
                    if i + 1 < n and text[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "[":
            end = text.find("]", i + 1)
            i = n if end < 0 else end + 1
            continue
        if ch == ";":
            positions.append(i)
        i += 1
    return positions


def _single_statement(sql: str) -> str:
    """校验 SQL 为单条语句，返回去注释后的文本。"""
    text = _strip_comments(sql or "").strip()
    if not text:
        raise SqliteWebError("SQL 不能为空")
    if len(text) > MAX_SQL_CHARS:
        raise SqliteWebError("SQL 超过 %d 字符上限" % MAX_SQL_CHARS)
    positions = _semicolon_positions(text)
    if len(positions) > 1 or (len(positions) == 1 and positions[0] != len(text) - 1):
        raise SqliteWebError("一次只能执行一条 SQL 语句")
    probe = text if text.endswith(";") else text + ";"
    if not sqlite3.complete_statement(probe):
        raise SqliteWebError("SQL 语句不完整")
    return probe


def validate_sql(sql: str) -> Tuple[str, bool]:
    """校验 SQL 安全性，返回 ``(规范 SQL, 是否只读)``。"""
    text = _single_statement(sql)
    words = {w.upper() for w in _WORD_RE.findall(text)}
    if words & _FORBIDDEN_WORDS:
        raise SqliteWebError("禁止执行 %s 语句" % ", ".join(sorted(words & _FORBIDDEN_WORDS)))
    first = _WORD_RE.search(text)
    head = first.group(0).upper() if first else ""
    if head == "PRAGMA":
        match = _PRAGMA_RE.match(text)
        if not match or match.group(2).lower() not in ALLOWED_PRAGMAS:
            raise SqliteWebError("仅允许只读 PRAGMA: %s 等" % ", ".join(ALLOWED_PRAGMAS[:8]))
        if "=" in text:
            raise SqliteWebError("不允许修改 PRAGMA 配置")
        return text, True
    rest = words - {head}
    readonly = head in _READ_HEADS and not (rest & _WRITE_WORDS)
    return text, readonly


def create_database(path: str) -> Dict[str, Any]:
    """新建一个空的 SQLite 数据库文件。"""
    full = resolve_path(path, allow_create=True)
    if os.path.exists(full):
        raise SqliteWebError("数据库文件已存在: %s" % full)
    with _open_db(full) as conn:
        conn.execute("PRAGMA user_version = 0")
    return {"path": full, "size_bytes": os.path.getsize(full)}


def _get_objects(conn: sqlite3.Connection) -> List[Tuple[str, str, str, Optional[str]]]:
    cursor = conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name LIMIT ?",
        (MAX_TABLES,),
    )
    rows = cursor.fetchall()
    return [(str(r[0]), str(r[1]), str(r[2]), None if r[3] is None else str(r[3]))
            for r in rows]


def _get_columns(conn: sqlite3.Connection, table: str) -> List[Dict[str, Any]]:
    cursor = conn.execute("PRAGMA table_info(%s)" % quote_ident(table))
    cols: List[Dict[str, Any]] = []
    for row in cursor.fetchall():
        cols.append({
            "cid": row[0], "name": row[1], "type": row[2],
            "notnull": bool(row[3]), "default": row[4], "pk": int(row[5]),
        })
        if len(cols) >= MAX_COLUMNS:
            break
    return cols


def get_schema(path: str, count_rows: bool = True) -> Dict[str, Any]:
    """返回数据库中的表、视图、索引、触发器及表结构。"""
    full = resolve_path(path)
    with _open_db(full, readonly=True) as conn:
        objects = _get_objects(conn)
        tables: List[Dict[str, Any]] = []
        views: List[Dict[str, Any]] = []
        indexes: List[Dict[str, Any]] = []
        triggers: List[Dict[str, Any]] = []
        for kind, name, tbl_name, sql in objects:
            if kind == "table":
                info: Dict[str, Any] = {"name": name, "sql": sql,
                                        "columns": _get_columns(conn, name),
                                        "row_count": None}
                if count_rows:
                    try:
                        cur = conn.execute("SELECT COUNT(*) FROM %s" % quote_ident(name))
                        info["row_count"] = int(cur.fetchone()[0])
                    except sqlite3.Error:
                        pass
                tables.append(info)
                try:
                    for idx in conn.execute("PRAGMA index_list(%s)" % quote_ident(name)):
                        idx_name = str(idx[1])
                        idx_cols = [str(c[2]) for c in
                                    conn.execute("PRAGMA index_info(%s)" % quote_ident(idx_name))]
                        indexes.append({"name": idx_name, "table": name,
                                        "unique": bool(idx[2]), "columns": idx_cols})
                except sqlite3.Error:
                    pass
            elif kind == "view":
                views.append({"name": name, "sql": sql})
            elif kind == "trigger":
                triggers.append({"name": name, "table": tbl_name, "sql": sql})
    return {"path": full, "size_bytes": os.path.getsize(full),
            "tables": tables, "views": views, "indexes": indexes,
            "triggers": triggers, "limits": defaults()}


def _clamp_limit(value: Any) -> int:
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return max(MIN_LIMIT, min(MAX_LIMIT, limit))


def _clamp_offset(value: Any) -> int:
    try:
        offset = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, offset)


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _resolve_table(conn: sqlite3.Connection, table: str) -> str:
    name = str(table or "").strip()
    if not name:
        raise SqliteWebError("缺少表名")
    cursor = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ? AND type IN ('table', 'view') LIMIT 1",
        (name,),
    )
    row = cursor.fetchone()
    if row is None:
        raise SqliteWebError("表或视图不存在: %s" % name)
    return str(row[0])


def get_rows(
    path: str,
    table: str,
    *,
    limit: Any = DEFAULT_LIMIT,
    offset: Any = 0,
    order_column: Optional[str] = None,
    desc: bool = False,
    search_column: Optional[str] = None,
    search_text: Optional[str] = None,
) -> Dict[str, Any]:
    """分页读取表或视图的数据，支持按列筛选与排序。"""
    full = resolve_path(path)
    size = _clamp_limit(limit)
    skip = _clamp_offset(offset)
    with _open_db(full, readonly=True) as conn:
        kind = _resolve_table(conn, table)
        cols = {c["name"]: c for c in _get_columns(conn, table)}
        clauses: List[str] = []
        params: List[Any] = []
        if search_column and search_text is not None and str(search_text) != "":
            if search_column not in cols:
                raise SqliteWebError("排序列/筛选列不存在: %s" % search_column)
            clauses.append("%s LIKE ? ESCAPE '\\'" % quote_ident(search_column))
            params.append("%" + _escape_like(str(search_text)) + "%")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        order = ""
        if order_column:
            if order_column not in cols:
                raise SqliteWebError("排序列不存在: %s" % order_column)
            order = " ORDER BY %s %s" % (quote_ident(order_column),
                                         "DESC" if desc else "ASC")
        base = " FROM %s%s" % (quote_ident(table), where)
        total = int(conn.execute("SELECT COUNT(*)" + base, params).fetchone()[0])
        # 无主键的普通表附加 rowid，便于前端精确定位/编辑某一行
        select_cols = "SELECT *"
        if kind == "table" and not any(c["pk"] > 0 for c in cols.values()):
            select_cols = 'SELECT rowid AS "_rowid_", *'
        if order_column == "_rowid_" and kind == "table":
            order = " ORDER BY rowid %s" % ("DESC" if desc else "ASC")
        cursor = conn.execute(
            select_cols + base + order + " LIMIT ? OFFSET ?",
            params + [size, skip],
        )
        result = _fetch_rows(cursor, size)
    result.update({"table": table, "type": kind, "total": total,
                   "limit": size, "offset": skip})
    return result


def execute_sql(path: str, sql: str) -> Dict[str, Any]:
    """执行单条 SQL，返回结果集或影响行数。"""
    full = resolve_path(path)
    text, readonly = validate_sql(sql)
    start = time.monotonic()
    with _open_db(full, readonly=readonly) as conn:
        cursor = conn.execute(text)
        result = _fetch_rows(cursor)
        result.update({
            "readonly": readonly,
            "affected_rows": max(0, int(cursor.rowcount)),
            "lastrowid": cursor.lastrowid if not readonly else None,
        })
    result["elapsed_ms"] = int((time.monotonic() - start) * 1000)
    return result


def _table_columns(conn: sqlite3.Connection, table: str) -> List[Dict[str, Any]]:
    kind = _resolve_table(conn, table)
    if kind != "table":
        raise SqliteWebError("只能通过接口编辑普通表: %s" % table)
    return _get_columns(conn, table)


def _validate_values(values: Any, allowed: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(values, dict) or not values:
        raise SqliteWebError("字段值必须是非空对象")
    if len(values) > MAX_VALUES:
        raise SqliteWebError("单次写入字段超过 %d 个" % MAX_VALUES)
    for key in values:
        if key not in allowed:
            raise SqliteWebError("字段不存在: %s" % key)
    return values


def _primary_keys(cols: Sequence[Dict[str, Any]], explicit: Optional[Any]) -> List[str]:
    if explicit is not None:
        keys = explicit if isinstance(explicit, list) else [explicit]
        keys = [str(k) for k in keys]
        if not keys or any(k not in ("rowid",) and k not in {c["name"] for c in cols}
                           for k in keys):
            raise SqliteWebError("主键字段不存在")
        return keys
    pks = [c["name"] for c in sorted((c for c in cols if c["pk"] > 0),
                                     key=lambda c: c["pk"])]
    return pks or ["rowid"]


def _key_clause(keys: Sequence[str], key_values: Any) -> Tuple[str, List[Any]]:
    if not isinstance(key_values, dict) or any(k not in key_values for k in keys):
        raise SqliteWebError("缺少主键定位值: %s" % ", ".join(keys))
    clause = " AND ".join("%s = ?" % quote_ident(k) for k in keys)
    return clause, [key_values[k] for k in keys]


def insert_row(path: str, table: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """参数化插入一行。"""
    full = resolve_path(path)
    with _open_db(full) as conn:
        cols = _table_columns(conn, table)
        data = _validate_values(values, {c["name"]: c for c in cols})
        names = list(data.keys())
        sql = "INSERT INTO %s (%s) VALUES (%s)" % (
            quote_ident(table),
            ", ".join(quote_ident(n) for n in names),
            ", ".join("?" for _ in names),
        )
        cursor = conn.execute(sql, [data[n] for n in names])
        return {"lastrowid": cursor.lastrowid, "affected_rows": int(cursor.rowcount)}


def update_row(path: str, table: str, keys: Any, key_values: Dict[str, Any],
               values: Dict[str, Any]) -> Dict[str, Any]:
    """按主键参数化更新一行；位置参数不超过 5 个。"""
    full = resolve_path(path)
    with _open_db(full) as conn:
        cols = _table_columns(conn, table)
        allowed = {c["name"]: c for c in cols}
        data = _validate_values(values, allowed)
        pk_names = _primary_keys(cols, keys)
        updates = [n for n in data if n not in pk_names]
        if not updates:
            raise SqliteWebError("没有可更新的非主键字段")
        where, params = _key_clause(pk_names, key_values)
        sql = "UPDATE %s SET %s WHERE %s" % (
            quote_ident(table),
            ", ".join("%s = ?" % quote_ident(n) for n in updates),
            where,
        )
        cursor = conn.execute(sql, [data[n] for n in updates] + params)
        affected = int(cursor.rowcount)
        if affected == 0:
            raise SqliteWebError("未找到目标行，可能已被其他操作删除")
        return {"affected_rows": affected}


def delete_row(path: str, table: str, keys: Any,
               key_values: Dict[str, Any]) -> Dict[str, Any]:
    """按主键参数化删除一行。"""
    full = resolve_path(path)
    with _open_db(full) as conn:
        cols = _table_columns(conn, table)
        pk_names = _primary_keys(cols, keys)
        where, params = _key_clause(pk_names, key_values)
        cursor = conn.execute("DELETE FROM %s WHERE %s" % (quote_ident(table), where), params)
        affected = int(cursor.rowcount)
        if affected == 0:
            raise SqliteWebError("未找到目标行，可能已被其他操作删除")
        return {"affected_rows": affected}
