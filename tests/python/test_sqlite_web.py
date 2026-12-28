# -*- coding: utf-8 -*-
"""SQLite Web 共享数据层、WSGI 接口与前端页面契约测试。

直接运行: python tests/python/test_sqlite_web.py
"""

import contextlib
import html.parser
import importlib.util
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from typing import Any, Dict, Optional

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import sqlite_web_util as su  # noqa: E402
from duck_utils.server.wsgi_util import run_wsgi  # noqa: E402

WSGI_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "sqlite_api.py")
WEB_PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "sqlite.html")
WEB_JS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "sqlite.js")
WEB_CSS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "css", "sqlite.css")
INDEX_CONFIG_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "index.config.js")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/sqlite_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_sqlite_under_test", WSGI_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_environ(method: str = "GET", query: str = "", body: Optional[bytes] = None,
                 addr: str = "127.0.0.1") -> Dict[str, Any]:
    raw = body or b""
    return {
        "REQUEST_METHOD": method,
        "QUERY_STRING": query,
        "REMOTE_ADDR": addr,
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
    }


class AssetParser(html.parser.HTMLParser):
    """收集页面中的本地静态资源引用。"""

    def __init__(self) -> None:
        super().__init__()
        self.assets = []  # type: list

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        for key, value in attrs:
            if key in ("src", "href") and value and not value.startswith(("http:", "https:", "data:", "#")):
                self.assets.append(value.split("?")[0])


class SqliteUtilTest(unittest.TestCase):
    """共享数据层测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = os.path.join(self.tmp.name, "sample.db")
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                         "name TEXT NOT NULL, age INTEGER, note TEXT)")
            conn.executemany("INSERT INTO users (name, age, note) VALUES (?, ?, ?)", [
                ("张三", 28, "alpha"), ("李四", 30, "beta"), ("王五;", 22, "gamma"),
            ])
            conn.execute("CREATE TABLE logs (msg TEXT)")
            conn.execute("INSERT INTO logs VALUES ('hello')")
            conn.execute("CREATE VIEW adults AS SELECT name, age FROM users WHERE age >= 18")
            conn.execute("CREATE INDEX idx_users_name ON users (name)")
            conn.commit()

    def test_browse_and_schema(self) -> None:
        browse = su.browse_dir(self.tmp.name)
        names = [e["name"] for e in browse["entries"]]
        self.assertIn("sample.db", names)
        self.assertTrue(all(e["name"].endswith(".db") or e["is_dir"] for e in browse["entries"]))
        browse["entries"]  # 确保可 JSON 序列化
        json.dumps(browse)

        schema = su.get_schema(self.db_path)
        self.assertEqual([t["name"] for t in schema["tables"]], ["logs", "users"])
        self.assertEqual([v["name"] for v in schema["views"]], ["adults"])
        users = [t for t in schema["tables"] if t["name"] == "users"][0]
        self.assertEqual(users["row_count"], 3)
        self.assertEqual([c["name"] for c in users["columns"]], ["id", "name", "age", "note"])
        self.assertTrue(any(i["name"] == "idx_users_name" for i in schema["indexes"]))

    def test_get_rows_paging_sort_filter(self) -> None:
        first = su.get_rows(self.db_path, "users", limit=2, offset=0)
        self.assertEqual(first["columns"], ["id", "name", "age", "note"])
        self.assertEqual(first["total"], 3)
        self.assertEqual(len(first["rows"]), 2)
        self.assertFalse(first["truncated"])

        page2 = su.get_rows(self.db_path, "users", limit=2, offset=2)
        self.assertEqual(len(page2["rows"]), 1)

        desc = su.get_rows(self.db_path, "users", order_column="age", desc=True)
        self.assertEqual([r[1] for r in desc["rows"]], ["李四", "张三", "王五;"])

        filtered = su.get_rows(self.db_path, "users", search_column="name", search_text="王五")
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["rows"][0][1], "王五;")

        # LIKE 通配符被转义，不会匹配任意行
        wildcard = su.get_rows(self.db_path, "users", search_column="name", search_text="%")
        self.assertEqual(wildcard["total"], 0)

        # 无主键表自动附加 _rowid_，便于定位编辑
        no_pk = su.get_rows(self.db_path, "logs")
        self.assertEqual(no_pk["columns"][0], "_rowid_")
        self.assertEqual(no_pk["rows"][0][1], "hello")

        # 限制参数被夹逼
        clamped = su.get_rows(self.db_path, "users", limit=999999)
        self.assertEqual(clamped["limit"], su.MAX_LIMIT)

    def test_row_crud(self) -> None:
        info = su.insert_row(self.db_path, "users", {"name": "赵六", "age": 40})
        self.assertEqual(info["affected_rows"], 1)
        row_id = info["lastrowid"]

        su.update_row(self.db_path, "users", ["id"], {"id": row_id}, {"age": 41, "note": None})
        rows = su.get_rows(self.db_path, "users", search_column="name", search_text="赵六")
        self.assertEqual(rows["rows"][0][2], 41)
        self.assertIsNone(rows["rows"][0][3])

        su.delete_row(self.db_path, "users", ["id"], {"id": row_id})
        self.assertEqual(su.get_rows(self.db_path, "users")["total"], 3)
        with self.assertRaises(su.SqliteWebError):
            su.delete_row(self.db_path, "users", ["id"], {"id": row_id})

        # 无主键表按 rowid 定位删除
        su.delete_row(self.db_path, "logs", ["rowid"], {"rowid": 1})
        self.assertEqual(su.get_rows(self.db_path, "logs")["total"], 0)

    def test_sql_execute_and_security(self) -> None:
        read = su.execute_sql(self.db_path, "SELECT COUNT(*) AS cnt FROM users")
        self.assertTrue(read["readonly"])
        self.assertEqual(read["rows"], [[3]])
        self.assertEqual(read["columns"], ["cnt"])

        pragma = su.execute_sql(self.db_path, "PRAGMA table_info('users')")
        self.assertTrue(pragma["readonly"])
        self.assertEqual(len(pragma["rows"]), 4)

        write = su.execute_sql(self.db_path, "INSERT INTO users (name, age) VALUES ('a;b', 1)")
        self.assertFalse(write["readonly"])
        self.assertEqual(write["affected_rows"], 1)

        for bad in (
            "SELECT 1; DROP TABLE users;",
            "ATTACH DATABASE 'other.db' AS other",
            "PRAGMA writable_schema = ON",
            "PRAGMA journal_mode = OFF",
            "LOAD_EXTENSION('x.dll')",
            "VACUUM",
            "SELECT " + "1" * (su.MAX_SQL_CHARS + 1),
        ):
            with self.assertRaises(su.SqliteWebError, msg=bad[:40]):
                su.execute_sql(self.db_path, bad)
        # 确认危险语句没有执行
        self.assertEqual(su.get_rows(self.db_path, "users")["total"], 4)

    def test_path_limits(self) -> None:
        with self.assertRaises(su.SqliteWebError):
            su.resolve_path(os.path.join(self.tmp.name, "note.txt"))
        with self.assertRaises(su.SqliteWebError):
            su.resolve_path(os.path.join(self.tmp.name, "missing.db"))
        created = su.create_database(os.path.join(self.tmp.name, "fresh.sqlite3"))
        self.assertTrue(os.path.isfile(created["path"]))
        with self.assertRaises(su.SqliteWebError):
            su.create_database(created["path"])


class SqliteApiTest(unittest.TestCase):
    """WSGI 接口测试。"""

    module: Any

    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load_wsgi_app()  # type: ignore

    def setUp(self) -> None:
        self.wsgi_app = self.module.app
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "api.db")
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, title TEXT)")
            conn.execute("INSERT INTO items VALUES (1, 'first')")
            conn.commit()

    def _post(self, payload: Dict[str, Any], addr: str = "127.0.0.1") -> Dict[str, Any]:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        _, _, body = run_wsgi(self.wsgi_app, make_environ("POST", body=raw, addr=addr))
        return json.loads(body)

    def test_get_defaults_browse_schema_rows(self) -> None:
        status, _, body = run_wsgi(self.wsgi_app, make_environ())
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["data"]["defaults"]["max_rows"], su.MAX_ROWS)

        status, _, body = run_wsgi(self.wsgi_app, make_environ(query="browse=" + self.tmp.name))
        self.assertEqual(status, 200)
        self.assertTrue(any(e["name"] == "api.db" for e in json.loads(body)["data"]["entries"]))

        status, _, body = run_wsgi(self.wsgi_app, make_environ(query="schema=" + self.db))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["data"]["tables"][0]["name"], "items")

        query = "rows=%s&table=items&limit=10&order=id&desc=1" % self.db
        status, _, body = run_wsgi(self.wsgi_app, make_environ(query=query))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["data"]["rows"], [[1, "first"]])

    def test_post_actions(self) -> None:
        created = self._post({"action": "create", "path": os.path.join(self.tmp.name, "new.db")})
        self.assertTrue(created["success"])

        inserted = self._post({"action": "insert", "path": self.db, "table": "items",
                               "values": {"title": "second"}})
        self.assertTrue(inserted["success"])
        row_id = inserted["data"]["lastrowid"]

        updated = self._post({"action": "update", "path": self.db, "table": "items",
                              "keys": ["id"], "key_values": {"id": row_id},
                              "values": {"title": "second-v2"}})
        self.assertTrue(updated["success"])

        queried = self._post({"action": "sql", "path": self.db,
                              "sql": "SELECT title FROM items WHERE id=%d" % row_id})
        self.assertEqual(queried["data"]["rows"], [["second-v2"]])

        deleted = self._post({"action": "delete", "path": self.db, "table": "items",
                              "keys": ["id"], "key_values": {"id": row_id}})
        self.assertTrue(deleted["success"])

        rows = self._post({"action": "rows", "path": self.db, "table": "items"})
        self.assertEqual(rows["data"]["total"], 1)

    def test_host_and_payload_guards(self) -> None:
        denied = self._post({"action": "schema", "path": self.db}, addr="192.168.1.9")
        self.assertFalse(denied["success"])
        self.assertEqual(denied["code"], "403")

        big = b"x" * (load_wsgi_app().MAX_REQUEST_BYTES + 1)
        status, _, body = run_wsgi(self.wsgi_app, make_environ("POST", body=big))
        self.assertEqual(status, 413)
        self.assertFalse(json.loads(body)["success"])

        bad = self._post({"action": "sql", "path": self.db,
                          "sql": "SELECT 1; DROP TABLE items"})
        self.assertFalse(bad["success"])

    def test_cli_help_no_side_effects(self) -> None:
        import subprocess
        env = dict(os.environ, PYTHONPATH=PROJECT_ROOT)
        for flag in ("-h", "--help"):
            proc = subprocess.run([sys.executable, WSGI_PATH, flag], env=env,
                                  capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(proc.returncode, 0)
            self.assertIn("sqlite_api.py", proc.stdout)
            self.assertEqual(proc.stderr, "")


class WebAssetsTest(unittest.TestCase):
    """前端静态资源与菜单注册契约测试。"""

    def test_assets_and_registration(self) -> None:
        with open(WEB_PAGE_PATH, "r", encoding="utf-8") as f:
            page = f.read()
        parser = AssetParser()
        parser.feed(page)
        for asset in parser.assets:
            target = os.path.normpath(os.path.join(os.path.dirname(WEB_PAGE_PATH), asset))
            self.assertTrue(os.path.exists(target), "缺失静态资源: %s" % asset)
        self.assertIn("data-topbar", page)
        self.assertIn('id="inpSql"', page)
        self.assertIn('role="dialog"', page)
        with open(WEB_JS_PATH, encoding="utf-8") as f:
            js = f.read()
        self.assertIn("sqlite_api.py", js)
        with open(WEB_CSS_PATH, encoding="utf-8") as f:
            css = f.read()
        self.assertIn("--sq-accent", css)
        self.assertIn('data-theme="dark"', css)
        with open(INDEX_CONFIG_PATH, encoding="utf-8") as f:
            config = f.read()
        self.assertIn("pages/sqlite.html", config)
        self.assertIn("SQLite 工作台", config)


if __name__ == "__main__":
    unittest.main()
