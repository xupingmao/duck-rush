# -*- coding: utf-8 -*-
"""duck-fav 共享数据层、WSGI 接口、CLI 与 Web 页面契约测试。

直接运行: python tests/python/test_fav_web.py
"""

import importlib.util
import html.parser
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, Optional
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import fav_util as fu
from duck_utils.server.wsgi_util import run_wsgi

WSGI_FAV_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "fav_api.py")
CLI_FAV_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "text", "duck-fav.py")
WEB_PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "fav.html")
WEB_JS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "fav.js")
WEB_CSS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "css", "fav.css")
INDEX_CONFIG_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "index.config.js")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/fav_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_fav_under_test", WSGI_FAV_PATH)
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


class FavUtilTest(unittest.TestCase):
    """共享数据层测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "bookmarks.jsonl")
        self.store = fu.new_store(self.path)
        self.dir_a = os.path.join(self.tmp.name, "dir_a")
        self.file_b = os.path.join(self.tmp.name, "file_b.txt")
        os.makedirs(self.dir_a)
        with open(self.file_b, "w", encoding="utf-8") as fp:
            fp.write("hello")
        self.missing = os.path.join(self.tmp.name, "gone.txt")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_add_dedup_and_ids(self) -> None:
        added = fu.add_paths(self.store, [self.dir_a, self.file_b])
        self.assertEqual([r["id"] for r in added], [1, 2])
        self.assertEqual(fu.add_paths(self.store, [self.dir_a]), [])
        # 大小写差异 / ~ / 相对路径应视为同一路径
        with mock.patch("os.path.expanduser", return_value=self.dir_a):
            self.assertEqual(fu.add_paths(self.store, ["~/dir_a"]), [])
        items = fu.list_items(self.store)
        self.assertEqual([x["id"] for x in items], [1, 2])
        self.assertEqual(items[0]["kind"], "dir")
        self.assertEqual(items[0]["name"], "dir_a")
        self.assertEqual(items[1]["kind"], "file")
        self.assertEqual(items[1]["size"], 5)
        self.assertEqual(fu.summarize(items),
                         {"total": 2, "dirs": 1, "files": 1, "missing": 0})

    def test_legacy_records_without_id_are_backfilled(self) -> None:
        with open(self.path, "w", encoding="utf-8") as fp:
            fp.write(json.dumps({"path": self.dir_a}, ensure_ascii=False) + "\n")
            fp.write(json.dumps({"id": 5, "path": self.file_b}, ensure_ascii=False) + "\n")
        recs = fu.read_records(self.store)
        self.assertEqual([r["id"] for r in recs], [1, 5])
        self.assertEqual(fu.next_id(recs), 2)
        added = fu.add_paths(self.store, [self.missing])
        self.assertEqual(added[0]["id"], 2)

    def test_search_filter_remove_and_clear(self) -> None:
        fu.add_paths(self.store, [self.dir_a, self.file_b, self.missing])
        self.assertEqual(fu.list_items(self.store, filter_kind="missing")[0]["path"], self.missing)
        self.assertEqual(fu.list_items(self.store, q=r"\.txt$", mode="regex"),
                         [x for x in fu.list_items(self.store) if x["path"].endswith(".txt")])
        self.assertEqual([x["path"] for x in fu.list_items(self.store, q="file_b", mode="contains")],
                         [self.file_b])
        self.assertEqual([x["path"] for x in fu.list_items(self.store, q="[", mode="auto")], [])
        self.assertIsNotNone(fu.get_item(self.store, 1))

        self.assertEqual(fu.remove_records(self.store, ids=[2]), 1)
        self.assertEqual(fu.remove_records(self.store, paths=[self.dir_a]), 1)
        self.assertEqual(fu.clear_records(self.store), 1)
        self.assertEqual(fu.list_items(self.store), [])

    def test_validation_and_env_override(self) -> None:
        with self.assertRaises(fu.FavError):
            fu.validate_path("   ")
        with self.assertRaises(fu.FavError):
            fu.validate_path("a\x00b")
        with self.assertRaises(fu.FavError):
            fu.validate_path("x" * (fu.MAX_PATH_BYTES + 1))
        with self.assertRaises(fu.FavError):
            fu.list_items(self.store, mode="bad")
        with self.assertRaises(fu.FavError):
            fu.list_items(self.store, filter_kind="bad")
        fu.add_paths(self.store, [self.file_b])
        with self.assertRaises(fu.FavError):
            fu.list_items(self.store, q="[", mode="regex")
        with mock.patch.dict(os.environ, {fu.FAV_FILE_ENV: self.path}):
            self.assertEqual(fu.get_fav_path(), self.path)
            self.assertEqual(fu.new_store().path, self.path)


class FavWsgiTest(unittest.TestCase):
    """WSGI 接口测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "bookmarks.jsonl")
        self.env_patcher = mock.patch.dict(os.environ, {fu.FAV_FILE_ENV: self.path})
        self.env_patcher.start()
        self.module = load_wsgi_app()
        self.dir_a = os.path.join(self.tmp.name, "dir_a")
        self.file_b = os.path.join(self.tmp.name, "note.txt")
        os.makedirs(self.dir_a)
        with open(self.file_b, "w", encoding="utf-8") as fp:
            fp.write("data")

    def tearDown(self) -> None:
        self.env_patcher.stop()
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
        created = self.request("POST", body={"action": "add", "paths": [self.dir_a, self.file_b]})
        self.assertEqual(created["status"], 200)
        self.assertEqual(created["payload"]["data"]["added_count"], 2)
        self.assertEqual(created["payload"]["data"]["stats"]["dirs"], 1)
        dup = self.request("POST", body={"action": "add", "paths": [self.dir_a]})
        self.assertEqual(dup["payload"]["data"]["added_count"], 0)
        self.assertEqual(dup["payload"]["data"]["skipped_count"], 1)

        listed = self.request("GET", "action=list")
        self.assertEqual(listed["payload"]["data"]["total"], 2)
        self.assertEqual(listed["payload"]["data"]["q"], "")
        item_id = listed["payload"]["data"]["items"][0]["id"]
        self.assertEqual(self.request("GET", "action=get&id=%d" % item_id)["payload"]["data"]["item"]["path"],
                         listed["payload"]["data"]["items"][0]["path"])
        filtered = self.request("GET", "action=search&q=note&mode=contains&filter=file")
        self.assertEqual(filtered["payload"]["data"]["total"], 1)

        with mock.patch.object(self.module, "_open_path") as opener:
            opened = self.request("POST", body={"action": "open", "id": 2})
            self.assertTrue(opened["payload"]["success"])
            opener.assert_called_once_with(self.file_b)

        removed = self.request("POST", body={"action": "remove", "id": item_id})
        self.assertEqual(removed["payload"]["data"]["removed"], 1)
        cleared = self.request("POST", body={"action": "clear"})
        self.assertEqual(cleared["payload"]["data"]["stats"]["total"], 0)

    def test_defaults_security_and_errors(self) -> None:
        defaults = self.request("GET", "action=defaults")["payload"]["data"]
        self.assertEqual(defaults["max_records"], fu.MAX_RECORDS)
        self.assertIn("regex", defaults["modes"])

        denied = self.request("GET", remote="192.168.1.10")
        self.assertEqual(denied["payload"]["message"], "仅允许本机访问")
        self.assertEqual(denied["payload"]["code"], "403")
        self.assertFalse(self.request("POST", body={"action": "unknown"})["payload"]["success"])
        self.assertFalse(self.request("POST", body={"action": "add"})["payload"]["success"])
        self.assertFalse(self.request("POST", body={"action": "remove"})["payload"]["success"])
        self.assertFalse(self.request("GET", "action=get&id=999")["payload"]["success"])
        self.assertFalse(self.request("GET", "action=list&mode=bad")["payload"]["success"])
        too_large = self.request("POST", body={"action": "add", "paths": ["x"]},
                                 length=self.module.MAX_REQUEST_BYTES + 1)
        self.assertEqual(too_large["status"], 413)


class FavCliTest(unittest.TestCase):
    """CLI 契约与 Web 数据共享测试。"""

    def _cli_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env[fu.FAV_FILE_ENV] = os.path.join(self.tmp.name, "bookmarks.jsonl")
        return env

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, CLI_FAV_PATH] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self._cli_env(),
            encoding="utf-8", check=False)

    def test_help_no_side_effect(self) -> None:
        proc = self._run_cli("-h")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("duck-fav", proc.stdout)
        self.assertIn("web", proc.stdout)
        self.assertFalse(os.path.exists(self._cli_env()[fu.FAV_FILE_ENV]))

    def test_cli_and_wsgi_share_data(self) -> None:
        target = os.path.join(self.tmp.name, "shared.txt")
        with open(target, "w", encoding="utf-8") as fp:
            fp.write("x")
        proc = self._run_cli("add", target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("已收藏 [#1]", proc.stdout)
        with mock.patch.dict(os.environ, {fu.FAV_FILE_ENV: self._cli_env()[fu.FAV_FILE_ENV]}):
            module = load_wsgi_app()
            environ: Dict[str, Any] = {
                "REQUEST_METHOD": "GET", "QUERY_STRING": "action=list",
                "CONTENT_LENGTH": "0", "REMOTE_ADDR": "127.0.0.1",
                "wsgi.input": io.BytesIO(b""),
            }
            _status, _headers, output = run_wsgi(module.app, environ)
            payload = json.loads(output.decode("utf-8"))
        self.assertEqual(payload["data"]["items"][0]["path"], target)
        self.assertEqual(self._run_cli("list").returncode, 0)
        self.assertIn(target, self._run_cli("list").stdout)

    def test_web_command_reuses_running_server(self) -> None:
        import argparse
        from duck_utils.server import server_launcher

        spec = importlib.util.spec_from_file_location("duck_fav_cli_port_test", CLI_FAV_PATH)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module._tool_dir(), os.path.join(PROJECT_ROOT, "duck_rush", "web-tools"))
        args = argparse.Namespace(port=8123, q="notes", no_browser=False)
        with mock.patch.object(server_launcher, "is_port_in_use", return_value=True), \
                mock.patch.object(module, "_open_browser", return_value=True) as opener:
            self.assertEqual(module.cmd_web(args), 0)
            opener.assert_called_once_with("http://localhost:8123/pages/fav.html?q=notes")


class FavPageTest(unittest.TestCase):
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

    def test_registered_in_index_config(self) -> None:
        with open(INDEX_CONFIG_PATH, "r", encoding="utf-8") as fp:
            config = fp.read()
        self.assertIn("pages/fav.html", config)

    def test_theme_variables_and_no_native_dialogs(self) -> None:
        with open(WEB_CSS_PATH, "r", encoding="utf-8") as fp:
            css = fp.read()
        self.assertIn("--fav-accent:", css)
        self.assertIn(':root[data-theme="dark"]', css)
        with open(WEB_JS_PATH, "r", encoding="utf-8") as fp:
            js = fp.read()
        self.assertIn("fav_api.py", js)
        self.assertIn("history.replaceState", js)
        for forbidden in ("window.alert(", "window.confirm(", "window.prompt("):
            self.assertNotIn(forbidden, js)


if __name__ == "__main__":
    unittest.main()
