# -*- coding: utf-8 -*-
"""Git 配置管理器测试：共享核心、WSGI 接口与页面/菜单契约（仅标准库）。

直接运行: python tests/python/test_git_config_web.py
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
from typing import Any, Dict, List, Optional
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import git_config_util as gc  # noqa: E402
from duck_utils.server.wsgi_util import run_wsgi  # noqa: E402

WEB_TOOLS = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")
WSGI_PATH = os.path.join(WEB_TOOLS, "wsgi", "git_config_api.py")
PAGE_PATH = os.path.join(WEB_TOOLS, "pages", "git-config.html")
JS_PATH = os.path.join(WEB_TOOLS, "js", "git-config.js")
CSS_PATH = os.path.join(WEB_TOOLS, "css", "git-config.css")
INDEX_CONFIG_PATH = os.path.join(WEB_TOOLS, "js", "index.config.js")


def load_wsgi_app() -> Any:
    spec = importlib.util.spec_from_file_location("git_config_wsgi_under_test", WSGI_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


class AssetParser(html.parser.HTMLParser):
    """收集页面中的本地静态资源引用。"""

    def __init__(self) -> None:
        super().__init__()
        self.assets: List[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        for key, value in attrs:
            if key in ("src", "href") and value and not value.startswith(("http:", "https:", "data:")):
                self.assets.append(value.split("?")[0])


class GitConfigCoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.env_patch = mock.patch.dict(
            os.environ,
            {"HOME": self.home, "USERPROFILE": self.home, "XDG_CONFIG_HOME": ""},
        )
        self.env_patch.start()
        self.repo = os.path.join(self.home, "repo")
        os.makedirs(self.repo)
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def test_validate_key_scope_value(self) -> None:
        for key in ("user.name", "alias.st", "url.https://github.com/.insteadOf", "core.autocrlf"):
            self.assertEqual(gc.validate_key(key), key)
        for bad in ("", "-rf", "--global", "user..name", "user name", "user\nname", "user.name\x00", "a" * 300):
            with self.assertRaises(gc.GitConfigError, msg=bad):
                gc.validate_key(bad)
        self.assertEqual(gc.validate_scope(" GLOBAL "), "global")
        with self.assertRaises(gc.GitConfigError):
            gc.validate_scope("worktree")
        with self.assertRaises(gc.GitConfigError):
            gc.validate_writable_scope("system")
        with self.assertRaises(gc.GitConfigError):
            gc.validate_value("v" * (gc.MAX_VALUE_BYTES + 1))
        with self.assertRaises(gc.GitConfigError):
            gc.validate_value("a\x00b")

    def test_parse_config_null_with_and_without_scope(self) -> None:
        raw = "global\x00file:C:/tmp/.gitconfig\x00user.name\nAlice\x00" \
              "local\x00file:C:/tmp/repo/.git/config\x00alias.st\x00"
        entries = gc.parse_config_null(raw)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].key, "user.name")
        self.assertEqual(entries[0].value, "Alice")
        self.assertEqual(entries[0].scope, "global")
        self.assertEqual(entries[0].file, "C:/tmp/.gitconfig")
        self.assertTrue(entries[1].implicit)
        self.assertEqual(entries[1].scope, "local")

        plain = "file:C:/tmp/.gitconfig\x00user.email\na@b.c\x00"
        entries2 = gc.parse_config_null(plain, default_scope="global")
        self.assertEqual(entries2[0].scope, "global")
        self.assertEqual(entries2[0].value, "a@b.c")

    def test_set_unset_and_overview(self) -> None:
        gc.set_entry("global", "user.name", "Alice")
        gc.set_entry("global", "user.name", "Bob")
        gc.set_entry("global", "user.email", "bob@example.com")
        gc.set_entry("local", "core.autocrlf", "false", repo=self.repo)
        overview = gc.get_overview("global", repo=self.repo)
        self.assertEqual(overview["scope"], "global")
        self.assertEqual(overview["repo"], os.path.realpath(self.repo))
        global_keys = {e["key"]: e["value"] for e in overview["entries"]}
        self.assertEqual(global_keys["user.name"], "Bob")
        self.assertEqual(global_keys["user.email"], "bob@example.com")
        effective = {e["key"]: e for e in overview["effective"]}
        self.assertEqual(effective["core.autocrlf"]["scope"], "local")
        self.assertEqual(effective["core.autocrlf"]["value"], "false")
        common = {c["key"]: c for c in overview["common"]}
        self.assertEqual(common["user.name"]["value"], "Bob")
        self.assertTrue(common["user.name"]["configured"])

        gc.unset_entry("global", "user.email")
        overview2 = gc.get_overview("global")
        self.assertNotIn("user.email", {e["key"] for e in overview2["entries"]})

    def test_local_requires_valid_repo(self) -> None:
        with self.assertRaises(gc.GitConfigError):
            gc.get_overview("local")
        with self.assertRaises(gc.GitConfigError):
            gc.set_entry("local", "user.name", "X", repo=self.home)

    def test_raw_config_read_save_and_syntax_guard(self) -> None:
        gc.set_entry("global", "user.name", "Alice")
        raw = gc.get_raw_config("global")
        self.assertTrue(raw["exists"])
        self.assertIn("Alice", raw["content"])
        saved = gc.save_raw_config("global", raw["content"] + "[alias]\n\tst = status -sb\n")
        self.assertTrue(saved["backup"])
        self.assertTrue(os.path.isfile(saved["backup"]))
        overview = gc.get_overview("global")
        values = {e["key"]: e["value"] for e in overview["entries"]}
        self.assertEqual(values["alias.st"], "status -sb")
        before = gc.get_raw_config("global")["content"]
        with self.assertRaises(gc.GitConfigError):
            gc.save_raw_config("global", "[broken\n\tno = closing bracket\n")
        self.assertEqual(gc.get_raw_config("global")["content"], before)


class GitConfigWsgiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.env_patch = mock.patch.dict(
            os.environ,
            {"HOME": self.home, "USERPROFILE": self.home, "XDG_CONFIG_HOME": ""},
        )
        self.env_patch.start()
        self.repo = os.path.join(self.home, "repo")
        os.makedirs(self.repo)
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        self.app = load_wsgi_app()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def request(
        self,
        method: str = "GET",
        query: Optional[Dict[str, str]] = None,
        body: Optional[Dict[str, Any]] = None,
        remote: str = "127.0.0.1",
    ) -> Dict[str, Any]:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
        env: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": "&".join("%s=%s" % (k, v) for k, v in (query or {}).items()),
            "CONTENT_LENGTH": str(len(raw)),
            "REMOTE_ADDR": remote,
            "REMOTE_PORT": "12345",
            "wsgi.input": io.BytesIO(raw),
        }
        status, headers, payload = run_wsgi(self.app, env)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/json; charset=utf-8")
        result = json.loads(payload.decode("utf-8"))
        return result

    def test_local_host_only(self) -> None:
        res = self.request(query={"action": "overview"}, remote="192.168.1.20")
        self.assertFalse(res["success"])
        self.assertEqual(res["code"], "403")
        self.assertIsNone(res["data"])

    def test_overview_set_unset_raw(self) -> None:
        overview = self.request(query={"action": "overview", "scope": "global"})
        self.assertTrue(overview["success"], overview)
        self.assertEqual(overview["data"]["scope"], "global")

        saved = self.request(method="POST", body={
            "action": "set", "scope": "global", "key": "user.name", "value": "Alice",
        })
        self.assertTrue(saved["success"], saved)
        self.assertEqual(saved["message"], "配置已保存")

        raw = self.request(query={"action": "raw", "scope": "global"})
        self.assertTrue(raw["success"], raw)
        self.assertIn("Alice", raw["data"]["content"])

        raw_save = self.request(method="POST", body={
            "action": "save_raw", "scope": "global", "content": raw["data"]["content"] + "[alias]\n\tco = checkout\n",
        })
        self.assertTrue(raw_save["success"], raw_save)

        rejected = self.request(method="POST", body={
            "action": "set", "scope": "global", "key": "--global", "value": "bad",
        })
        self.assertFalse(rejected["success"])
        self.assertEqual(rejected["code"], "400")

        removed = self.request(method="POST", body={
            "action": "unset", "scope": "global", "key": "user.name",
        })
        self.assertTrue(removed["success"], removed)
        after = self.request(query={"action": "overview", "scope": "global"})
        keys = {e["key"] for e in after["data"]["entries"]}
        self.assertNotIn("user.name", keys)
        self.assertIn("alias.co", keys)

    def test_request_size_limit_and_system_readonly(self) -> None:
        too_large = self.request(method="POST", body={"action": "set", "value": "x" * (gc.MAX_REQUEST_BYTES + 10)})
        self.assertFalse(too_large["success"])
        self.assertEqual(too_large["code"], "413")
        readonly = self.request(method="POST", body={
            "action": "set", "scope": "system", "key": "user.name", "value": "X",
        })
        self.assertFalse(readonly["success"])
        self.assertEqual(readonly["code"], "403")


class GitConfigPageContractTest(unittest.TestCase):
    def test_assets_exist(self) -> None:
        parser = AssetParser()
        with open(PAGE_PATH, "r", encoding="utf-8") as fp:
            parser.feed(fp.read())
        self.assertTrue(parser.assets)
        for asset in parser.assets:
            full = os.path.normpath(os.path.join(WEB_TOOLS, "pages", asset))
            self.assertTrue(os.path.isfile(full), "missing asset: %s" % asset)
        for path in (JS_PATH, CSS_PATH, WSGI_PATH):
            self.assertTrue(os.path.isfile(path))

    def test_menu_config_registers_git_config_as_workbench_tab(self) -> None:
        with open(INDEX_CONFIG_PATH, "r", encoding="utf-8") as fp:
            src = fp.read()
        self.assertIn("pages/git-config.html", src)
        self.assertIn('id: "git-config"', src)
        self.assertIn('id: "git-workbench"', src)
        self.assertLess(src.index('id: "git-workbench"'), src.index('id: "git-config"'))

    def test_common_keys_carry_description_and_example(self) -> None:
        for item in gc.COMMON_KEYS:
            self.assertTrue(item.get("description"), "missing description: %s" % item["key"])
            self.assertTrue(item.get("example"), "missing example: %s" % item["key"])
            self.assertTrue(item.get("placeholder"), "missing placeholder: %s" % item["key"])


if __name__ == "__main__":
    unittest.main()
