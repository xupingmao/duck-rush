# -*- coding: utf-8 -*-
"""LevelDB 共享数据层、WSGI 接口与 Web 页面契约测试。

直接运行: .venv/Scripts/python.exe tests/python/test_leveldb_web.py
"""

import html.parser
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from typing import Any, Dict, Optional
from unittest import mock
from urllib.parse import quote

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import leveldb_util as lu
from duck_utils.server.wsgi_util import run_wsgi

WSGI_LEVELDB_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "leveldb_api.py")
WEB_PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "leveldb.html")
WEB_JS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "leveldb.js")
WEB_CSS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "css", "leveldb.css")
INDEX_CONFIG_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "index.config.js")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/leveldb_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_leveldb_under_test", WSGI_LEVELDB_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AssetParser(html.parser.HTMLParser):
    """收集页面中的本地静态资源引用。"""

    def __init__(self) -> None:
        super().__init__()
        self.assets = []  # type: list

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        for key, value in attrs:
            if key in ("src", "href") and value and not value.startswith(("http:", "https:", "data:")):
                self.assets.append(value.split("?")[0])


class LeveldbUtilTest(unittest.TestCase):
    """共享数据层测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "sample.db")
        self.recent_path = os.path.join(self.tmp.name, "recent.json")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_encoding_and_limits(self) -> None:
        self.assertEqual(lu.encode_text("你好", "utf-8"), "你好".encode("utf-8"))
        self.assertEqual(lu.encode_text("e4bda0", "hex"), b"\xe4\xbd\xa0")
        self.assertEqual(lu.encode_text("ab", "latin-1"), b"ab")
        self.assertEqual(lu.decode_bytes(b"\xe4\xbd\xa0", "utf-8")["text"], "你")
        binary = lu.decode_bytes(b"\xff\xfe", "utf-8")
        self.assertTrue(binary["binary"])
        self.assertEqual(binary["text"], "fffe")
        self.assertEqual(lu.decode_bytes(b"\xff\xfe", "hex")["text"], "fffe")
        with self.assertRaises(lu.LeveldbError):
            lu.normalize_encoding("utf-16")
        with self.assertRaises(lu.LeveldbError):
            lu.encode_text("xyz", "hex")
        with self.assertRaises(lu.LeveldbError):
            lu.encode_text("你", "latin-1")

    def test_store_crud_scan_and_stats(self) -> None:
        store = lu.LevelDBStore(self.db_path, create=True)
        self.assertTrue(store.is_leveldb)
        store.put("user:1", "你好")
        store.put("user:2", "hello world")
        store.put("order:1", "value")

        self.assertEqual(store.get("user:1")["value"], "你好")
        self.assertFalse(store.get("missing")["found"])
        listed = store.scan(prefix="user:")
        self.assertEqual([item["key"] for item in listed["items"]], ["user:1", "user:2"])
        self.assertEqual(listed["total"], 2)
        self.assertEqual([item["key"] for item in store.scan(key_regex="^order")["items"]], ["order:1"])
        self.assertEqual([item["key"] for item in store.scan(value_regex="hello")["items"]], ["user:2"])
        page = store.scan(offset=1, limit=1)
        self.assertEqual([item["key"] for item in page["items"]], ["user:1"])
        self.assertTrue(page["has_more"])
        stats = store.stats()
        self.assertEqual(stats["count"], 3)
        self.assertFalse(stats["truncated"])

        store.delete("user:1")
        self.assertFalse(store.get("user:1")["found"])
        self.assertEqual(store.stats()["count"], 2)

    def test_binary_hex_roundtrip(self) -> None:
        store = lu.LevelDBStore(self.db_path, create=True)
        store.put("bin:1", "00ff10", "hex")
        item = store.get("bin:1", "utf-8")
        self.assertTrue(item["binary"])
        self.assertEqual(item["value_hex"], "00ff10")
        item_hex = store.scan(prefix="bin:", encoding="hex")["items"][0]
        self.assertEqual(item_hex["value"], "00ff10")

    def test_validation_and_limits(self) -> None:
        store = lu.LevelDBStore(self.db_path, create=True)
        with self.assertRaises(lu.LeveldbError):
            store.put("k" * (lu.MAX_KEY_BYTES + 1), "v")
        with self.assertRaises(lu.LeveldbError):
            store.put("k", "v" * (lu.MAX_VALUE_BYTES + 1))
        with self.assertRaises(lu.LeveldbError):
            store.scan(key_regex="[")
        with self.assertRaises(lu.LeveldbError):
            lu.LevelDBStore("")
        with self.assertRaises(lu.LeveldbError):
            lu.LevelDBStore(self.tmp.name, create=False)
        with mock.patch.dict(os.environ, {lu.ROOT_ENV: self.tmp.name}):
            with self.assertRaises(lu.LeveldbError):
                lu.LevelDBStore(os.path.dirname(self.tmp.name))
        self.assertEqual(lu.clamp_int("999999", 50, 1, 200), 200)
        self.assertEqual(lu.clamp_int("0", 50, 1, 200), 1)

    def test_browse_and_recent(self) -> None:
        os.makedirs(os.path.join(self.tmp.name, "nested"))
        store = lu.LevelDBStore(os.path.join(self.tmp.name, "nested", "db"), create=True)
        store.put("a", "b")
        browsed = lu.browse_dir(os.path.join(self.tmp.name, "nested"))
        self.assertEqual(len(browsed["entries"]), 1)
        self.assertTrue(browsed["entries"][0]["is_dir"])
        self.assertTrue(browsed["entries"][0]["is_leveldb"])

        with mock.patch.object(lu, "get_recent_path", return_value=self.recent_path):
            self.assertEqual(lu.list_recent(), [])
            lu.add_recent(store.path)
            lu.add_recent(store.path)
            self.assertEqual([item["path"] for item in lu.list_recent()], [store.path])
            self.assertEqual(lu.clear_recent(), [])
            self.assertEqual(lu.list_recent(), [])


class LeveldbWsgiTest(unittest.TestCase):
    """WSGI 接口测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "leveldb_data")
        self.recent_path = os.path.join(self.tmp.name, "recent.json")
        self.recent_patcher = mock.patch.object(lu, "get_recent_path", return_value=self.recent_path)
        self.recent_patcher.start()
        self.module = load_wsgi_app()

    def tearDown(self) -> None:
        self.recent_patcher.stop()
        self.tmp.cleanup()

    def request(self, method: str, query: str = "", body: Optional[Dict[str, Any]] = None,
                remote: str = "127.0.0.1", length: Optional[int] = None) -> Dict[str, Any]:
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw) if length is None else length),
            "REMOTE_ADDR": remote,
            "wsgi.input": io.BytesIO(raw),
        }
        status, _headers, output = run_wsgi(self.module.app, environ)
        return {"status": status, "payload": json.loads(output.decode("utf-8"))}

    def test_crud_via_wsgi(self) -> None:
        created = self.request("POST", body={"action": "create", "path": self.db_path})
        self.assertEqual(created["status"], 200)
        self.assertTrue(created["payload"]["success"])
        self.assertTrue(created["payload"]["data"]["is_leveldb"])

        put = self.request("POST", body={"action": "put", "path": self.db_path,
                                         "key": "user:1", "value": "你好"})
        self.assertTrue(put["payload"]["success"])
        self.request("POST", body={"action": "put", "path": self.db_path,
                                   "key": "user:2", "value": "world"})
        q = quote(self.db_path, safe="")
        listed = self.request("GET", "action=list&path=%s&prefix=user:" % q)
        self.assertEqual([x["key"] for x in listed["payload"]["data"]["items"]], ["user:1", "user:2"])
        got = self.request("GET", "action=get&path=%s&key=user:1" % q)
        self.assertEqual(got["payload"]["data"]["value"], "你好")
        self.assertEqual(self.request("GET", "action=stats&path=%s" % q)["payload"]["data"]["count"], 2)
        self.assertEqual(len(self.request("GET", "action=recent")["payload"]["data"]["items"]), 1)

        deleted = self.request("POST", body={"action": "delete", "path": self.db_path, "key": "user:1"})
        self.assertTrue(deleted["payload"]["success"])
        self.assertFalse(self.request("GET", "action=get&path=%s&key=user:1" % q)["payload"]["success"])
        self.assertTrue(self.request("POST", body={"action": "recent_clear"})["payload"]["success"])
        self.assertEqual(self.request("GET", "action=recent")["payload"]["data"]["items"], [])

    def test_defaults_security_and_errors(self) -> None:
        defaults = self.request("GET", "action=defaults")["payload"]["data"]
        self.assertEqual(defaults["default_encoding"], lu.DEFAULT_ENCODING)
        self.assertEqual(defaults["max_scan_rows"], lu.MAX_SCAN_ROWS)

        denied = self.request("GET", remote="192.168.1.10")
        self.assertEqual(denied["payload"]["code"], "403")
        self.assertFalse(self.request("POST", body={"action": "unknown"})["payload"]["success"])
        self.assertFalse(self.request("GET", "action=unknown")["payload"]["success"])
        self.assertFalse(self.request("GET", "action=list&path=%s" % "missing")["payload"]["success"])
        too_large = self.request("POST", body={"action": "put", "path": self.db_path},
                                 length=self.module.MAX_REQUEST_BYTES + 1)
        self.assertEqual(too_large["status"], 413)

        browsed = self.request("GET", "action=browse&path=%s" % quote(self.tmp.name, safe=""))
        self.assertTrue(browsed["payload"]["success"])


class LeveldbPageTest(unittest.TestCase):
    """Web 页面静态资源与工具中心入口校验。"""

    def test_page_assets_exist(self) -> None:
        with open(WEB_PAGE_PATH, "r", encoding="utf-8") as fp:
            html_text = fp.read()
        parser = AssetParser()
        parser.feed(html_text)
        self.assertTrue(parser.assets)
        for asset in parser.assets:
            target = os.path.normpath(os.path.join(os.path.dirname(WEB_PAGE_PATH), asset))
            self.assertTrue(os.path.isfile(target), "missing asset: " + asset)

    def test_registered_in_menu_config(self) -> None:
        with open(INDEX_CONFIG_PATH, "r", encoding="utf-8") as fp:
            config = fp.read()
        self.assertIn('id: "leveldb"', config)
        self.assertIn("pages/leveldb.html", config)

    def test_theme_variables_and_no_native_dialogs(self) -> None:
        with open(WEB_CSS_PATH, "r", encoding="utf-8") as fp:
            css = fp.read()
        self.assertIn("--ldb-accent:", css)
        self.assertIn(':root[data-theme="dark"]', css)
        with open(WEB_JS_PATH, "r", encoding="utf-8") as fp:
            js = fp.read()
        self.assertIn("leveldb_api.py", js)
        self.assertIn("history.replaceState", js)
        for forbidden in ("window.alert(", "window.confirm(", "window.prompt("):
            self.assertNotIn(forbidden, js)


if __name__ == "__main__":
    unittest.main()
