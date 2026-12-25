# -*- coding: utf-8 -*-
"""duck-userdata 共享数据层、WSGI 接口与 CLI 契约测试。

直接运行: python tests/python/test_duck_userdata.py
"""

import html.parser
import importlib.util
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, Optional
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import userdata_util as uu
from duck_utils.server.wsgi_util import run_wsgi

WSGI_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "userdata_api.py")
CLI_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "os", "duck-userdata.py")
PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "userdata.html")
JS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "userdata.js")
MENU_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "index.config.js")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/userdata_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_userdata_under_test", WSGI_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FixtureMixin:
    """为每个用例构造隔离的 ~/.duck-rush 目录结构。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "duck_home")
        self.root = os.path.join(self.home, "data")
        os.makedirs(self.root)
        self.env_patcher = mock.patch.dict(os.environ, {uu.DATA_ROOT_ENV: self.root})
        self.env_patcher.start()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self.tmp.cleanup()

    def make_file(self, rel: str, content: Any) -> str:
        full = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if isinstance(content, bytes):
            with open(full, "wb") as fp:
                fp.write(content)
        elif isinstance(content, str):
            with open(full, "w", encoding="utf-8") as fp:
                fp.write(content)
        else:
            with open(full, "w", encoding="utf-8") as fp:
                json.dump(content, fp, ensure_ascii=False)
        return full


class UserdataUtilTest(FixtureMixin, unittest.TestCase):
    """共享数据层测试。"""

    def test_overview_and_browse(self) -> None:
        self.make_file("duck-todo/todos.json", {"todos": [1, 2]})
        self.make_file("duck-todo/notes.txt", "hello\n")
        self.make_file("duck-todo/sub/a.jsonl", '{"a":1}\n')
        with open(os.path.join(self.home, "duck.json"), "w", encoding="utf-8") as fp:
            json.dump({"version": "1.0"}, fp)
        info = uu.overview()
        self.assertEqual(uu.get_data_root(), os.path.realpath(self.root))
        self.assertEqual(uu.get_home_dir(), os.path.realpath(self.home))
        self.assertEqual(info["command_count"], 1)
        self.assertEqual(info["total_files"], 3)
        self.assertEqual(info["total_dirs"], 2)
        self.assertEqual(info["commands"][0]["name"], "duck-todo")
        self.assertIn("content", info["meta"])
        self.assertEqual(info["meta"]["content"]["version"], "1.0")
        self.assertTrue(info["env_overridden"])

        listing = uu.browse("duck-todo")
        self.assertEqual([e["name"] for e in listing["entries"]], ["sub", "notes.txt", "todos.json"])
        self.assertTrue(listing["entries"][0]["is_dir"])
        self.assertEqual([c["path"] for c in listing["breadcrumb"]], ["", "duck-todo"])
        self.assertEqual(uu.kind_of("todos.json"), "json")
        self.assertEqual(uu.kind_of("sub", True), "dir")
        self.assertIn("KB", uu.format_size(2048))

    def test_preview_text_json_jsonl_csv_sqlite_binary(self) -> None:
        self.make_file("cmd/a.json", {"k": "中文"})
        self.make_file("cmd/b.jsonl", '{"x":1}\n{"x":2}\n')
        self.make_file("cmd/c.csv", "name,age\n张三,28\n")
        self.make_file("cmd/d.txt", "line1\nline2\nline3\n")
        self.make_file("cmd/e.bin", b"\x00\x01\x02\xff\xfe")
        db_path = os.path.join(self.root, "cmd", "f.db")
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE items (id INTEGER, name TEXT)")
        conn.execute("INSERT INTO items VALUES (1, 'apple')")
        conn.commit()
        conn.close()

        self.assertEqual(uu.preview("cmd/a.json")["format"], "json")
        self.assertEqual(uu.preview("cmd/a.json")["parsed"], {"k": "中文"})
        self.assertEqual(len(uu.preview("cmd/b.jsonl")["records"]), 2)
        self.assertEqual(uu.preview("cmd/c.csv")["lines"], ["name,age", "张三,28"])
        p = uu.preview("cmd/d.txt", lines=2)
        self.assertEqual(p["lines"], ["line1", "line2"])
        self.assertTrue(p["truncated"])
        self.assertEqual(p["line_count"], 3)
        self.assertEqual(uu.preview("cmd/e.bin")["format"], "binary")
        sq = uu.preview("cmd/f.db")
        self.assertEqual(sq["format"], "sqlite")
        self.assertEqual(sq["tables"][0]["rows"], [[1, "apple"]])
        self.assertEqual(sq["tables"][0]["row_count"], 1)

        with mock.patch.object(uu, "MAX_PREVIEW_BYTES", 4):
            self.assertEqual(uu.preview("cmd/d.txt")["format"], "too_large")

    def test_search_name_and_content(self) -> None:
        self.make_file("duck-todo/todos.json", {"task": "买牛奶"})
        self.make_file("duck-todo/readme.md", "牛奶和面包\n")
        self.make_file("duck-calendar/calendar.db", b"\x00\x01")
        by_name = uu.search("todos")
        self.assertEqual([m["path"] for m in by_name["matches"]], ["duck-todo/todos.json"])
        by_content = uu.search("牛奶", content=True)
        paths = sorted(m["path"] for m in by_content["matches"])
        self.assertEqual(paths, ["duck-todo/readme.md", "duck-todo/todos.json"])
        self.assertEqual(uu.search("牛奶", content=True, rel_path="duck-calendar")["matches"], [])
        with self.assertRaises(uu.UserDataError):
            uu.search(" ")

    def test_write_text_and_conflict(self) -> None:
        path = self.make_file("duck-todo/config.json", {"a": 1})
        mtime = os.path.getmtime(path)
        res = uu.write_text("duck-todo/config.json", '{"a": 2}', expected_mtime=mtime)
        self.assertEqual(res["size"], 8)
        with open(path, "r", encoding="utf-8") as fp:
            self.assertEqual(fp.read(), '{"a": 2}')
        with self.assertRaises(uu.UserDataError):
            uu.write_text("duck-todo/config.json", '{"a": 3}', expected_mtime=mtime - 10)
        with self.assertRaises(uu.UserDataError):
            uu.write_text("duck-todo/data.db", "text")

    def test_backup_inspect_restore_and_remove(self) -> None:
        self.make_file("duck-todo/todos.json", {"todos": []})
        self.make_file("duck-calendar/notes.txt", "hello")
        self.make_file("duck-todo/cache.lock", "skip me")
        out = os.path.join(self.home, "bak.zip")
        res = uu.backup(out_file=out)
        self.assertEqual(res["entries"], 2)
        self.assertTrue(os.path.isfile(out))
        info = uu.inspect_backup(out)
        self.assertTrue(info["valid"])
        self.assertEqual(info["commands"], ["duck-calendar", "duck-todo"])

        # 删除两个命令目录后按 targets 恢复单个命令目录
        uu.remove("duck-todo")
        uu.remove("duck-calendar")
        self.assertFalse(os.path.exists(os.path.join(self.root, "duck-todo")))
        restored = uu.restore(out, targets=["duck-todo"])
        self.assertEqual(restored["extracted"], 1)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "duck-todo", "todos.json")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "duck-calendar", "notes.txt")))
        restored_again = uu.restore(out, targets=["duck-todo"], overwrite=True)
        self.assertEqual(restored_again["extracted"], 1)
        with self.assertRaises(uu.UserDataError):
            uu.restore(out, targets=["duck-todo"], overwrite=False)
        with self.assertRaises(uu.UserDataError):
            uu.backup(out_file=os.path.join(self.root, "inside.zip"))

    def test_path_traversal_and_symlink_guard(self) -> None:
        outside = os.path.join(self.tmp.name, "outside.txt")
        with open(outside, "w", encoding="utf-8") as fp:
            fp.write("secret")
        with self.assertRaises(uu.UserDataError):
            uu.safe_resolve("../outside.txt")
        with self.assertRaises(uu.UserDataError):
            uu.safe_resolve(outside)
        link = os.path.join(self.root, "escape.txt")
        try:
            os.symlink(outside, link)
        except OSError as exc:
            self.skipTest("当前环境无创建符号链接权限: %s" % exc)
        with self.assertRaises(uu.UserDataError):
            uu.preview("escape.txt")
        with self.assertRaises(uu.UserDataError):
            uu.remove("")
        uu.remove("escape.txt")  # 删除链接本身不会触碰外部文件
        self.assertTrue(os.path.isfile(outside))


class UserdataWsgiTest(FixtureMixin, unittest.TestCase):
    """WSGI 接口测试。"""

    def setUp(self) -> None:
        super().setUp()
        self.module = load_wsgi_app()

    def request(self, method: str, query: str = "", body: Optional[Dict[str, Any]] = None,
                remote: str = "127.0.0.1") -> Dict[str, Any]:
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw)),
            "REMOTE_ADDR": remote,
            "wsgi.input": io.BytesIO(raw),
        }
        status, _headers, output = run_wsgi(self.module.app, environ)
        return {"status": status, "payload": json.loads(output.decode("utf-8"))}

    def test_get_actions(self) -> None:
        self.make_file("duck-todo/todos.json", {"hello": "world"})
        ov = self.request("GET", "action=overview")
        self.assertTrue(ov["payload"]["success"])
        self.assertEqual(ov["payload"]["data"]["command_count"], 1)
        ls = self.request("GET", "action=browse&path=duck-todo")
        self.assertEqual(ls["payload"]["data"]["total"], 1)
        pv = self.request("GET", "action=preview&path=duck-todo/todos.json")
        self.assertEqual(pv["payload"]["data"]["parsed"]["hello"], "world")
        se = self.request("GET", "action=search&keyword=world&content=1")
        self.assertEqual(se["payload"]["data"]["matches"][0]["path"], "duck-todo/todos.json")
        bad = self.request("GET", "action=preview&path=../outside")
        self.assertFalse(bad["payload"]["success"])
        remote = self.request("GET", "action=overview", remote="192.168.1.10")
        self.assertEqual(str(remote["payload"]["code"]), "403")

    def test_post_actions_and_confirm(self) -> None:
        self.make_file("duck-todo/todos.json", '{"v":1}')
        no_confirm = self.request("POST", body={"action": "delete", "path": "duck-todo"})
        self.assertFalse(no_confirm["payload"]["success"])
        self.assertTrue(os.path.isfile(os.path.join(self.root, "duck-todo", "todos.json")))
        deleted = self.request("POST", body={"action": "delete", "path": "duck-todo", "confirm": True})
        self.assertTrue(deleted["payload"]["success"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "duck-todo")))

        created = self.request("POST", body={"action": "write", "path": "duck-todo/a.json", "content": "{}"})
        self.assertTrue(created["payload"]["success"])
        bak = self.request("POST", body={"action": "backup", "targets": ["duck-todo"],
                                         "out_file": os.path.join(self.home, "x.zip")})
        self.assertTrue(bak["payload"]["success"])
        insp = self.request("GET", "action=backup-info&file=" + os.path.join(self.home, "x.zip"))
        self.assertTrue(insp["payload"]["data"]["valid"])
        lost = self.request("POST", body={"action": "delete", "path": "duck-todo", "confirm": True})
        self.assertTrue(lost["payload"]["success"])
        res = self.request("POST", body={"action": "restore", "file": os.path.join(self.home, "x.zip"),
                                         "confirm": True})
        self.assertTrue(res["payload"]["success"])
        self.assertEqual(res["payload"]["data"]["extracted"], 1)

    def test_payload_too_large(self) -> None:
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": "POST", "QUERY_STRING": "",
            "CONTENT_LENGTH": str(self.module.MAX_REQUEST_BYTES + 1),
            "REMOTE_ADDR": "127.0.0.1", "wsgi.input": io.BytesIO(b""),
        }
        status, _headers, _body = run_wsgi(self.module.app, environ)
        self.assertEqual(status, 413)


class UserdataCliTest(FixtureMixin, unittest.TestCase):
    """CLI 契约测试（子进程执行，校验 -h 无副作用）。"""

    def run_cli(self, *args: str, env_extra: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, CLI_PATH] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
            encoding="utf-8", errors="replace",
        )

    def test_help_no_side_effects(self) -> None:
        res = self.run_cli("-h")
        self.assertEqual(res.returncode, 0)
        self.assertIn("duck-userdata", res.stdout)
        self.assertEqual(os.listdir(self.root), [])
        res2 = self.run_cli("--help")
        self.assertEqual(res2.returncode, 0)
        self.assertEqual(os.listdir(self.root), [])

    def test_cli_workflow(self) -> None:
        self.make_file("duck-todo/todos.json", {"task": "牛奶"})
        ov = self.run_cli("overview", "--json")
        self.assertEqual(ov.returncode, 0, ov.stderr)
        self.assertEqual(json.loads(ov.stdout)["command_count"], 1)
        ls = self.run_cli("list", "duck-todo", "--json")
        self.assertEqual(len(json.loads(ls.stdout)["entries"]), 1)
        show = self.run_cli("show", "duck-todo/todos.json", "--json")
        self.assertEqual(json.loads(show.stdout)["parsed"]["task"], "牛奶")
        se = self.run_cli("search", "牛奶", "--content", "--json")
        self.assertEqual(len(json.loads(se.stdout)["matches"]), 1)
        edit = self.run_cli("edit", "duck-todo/note.txt", "--content", "ok")
        self.assertEqual(edit.returncode, 0, edit.stderr)
        bak = self.run_cli("backup", "duck-todo", "-o", os.path.join(self.home, "cli.zip"), "--json")
        self.assertEqual(bak.returncode, 0, bak.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.home, "cli.zip")))
        no_yes = self.run_cli("delete", "duck-todo/note.txt")
        self.assertNotEqual(no_yes.returncode, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "duck-todo", "note.txt")))
        yes = self.run_cli("delete", "duck-todo/note.txt", "--yes", "--json")
        self.assertEqual(yes.returncode, 0, yes.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.root, "duck-todo", "note.txt")))
        res = self.run_cli("restore", os.path.join(self.home, "cli.zip"), "--yes", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "duck-todo", "note.txt")))


class WebPageTest(unittest.TestCase):
    """Web 页面资源、菜单与 URL 标识测试。"""

    def test_asset_paths_exist(self) -> None:
        class Parser(html.parser.HTMLParser):
            def __init__(self) -> None:
                super().__init__()
                self.refs: list = []

            def handle_starttag(self, tag: str, attrs: Any) -> None:
                for key, value in attrs:
                    if key in ("src", "href") and value and not value.startswith(("data:", "http")):
                        self.refs.append(value)

        parser = Parser()
        with open(PAGE_PATH, "r", encoding="utf-8") as fp:
            parser.feed(fp.read())
        self.assertTrue(parser.refs)
        for ref in parser.refs:
            full = os.path.normpath(os.path.join(os.path.dirname(PAGE_PATH), ref.split("?")[0]))
            self.assertTrue(os.path.isfile(full), "资源不存在: %s -> %s" % (ref, full))

    def test_menu_registration_and_url_params(self) -> None:
        with open(MENU_PATH, "r", encoding="utf-8") as fp:
            menu = fp.read()
        self.assertIn("pages/userdata.html", menu)
        with open(JS_PATH, "r", encoding="utf-8") as fp:
            js = fp.read()
        for token in ("URLSearchParams", "history.replaceState", "stateFromSearch", "buildSearch",
                      "userdata_api.py", "window", "module.exports"):
            if token == "window":
                continue
            self.assertIn(token, js)


if __name__ == "__main__":
    unittest.main()
