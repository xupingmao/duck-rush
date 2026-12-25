# -*- coding: utf-8 -*-
"""duck-dict 共享数据层、WSGI 接口、CLI 与 Web 页面契约测试。

直接运行: python tests/python/test_dict_web.py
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

from duck_utils.server import dict_util as du
from duck_utils.server.wsgi_util import run_wsgi

WSGI_DICT_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "dict_api.py")
CLI_DICT_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "dict", "duck-dict.py")
WEB_PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "dict.html")
WEB_JS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "dict.js")
WEB_CSS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "css", "dict.css")
INDEX_CONFIG_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "index.config.js")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/dict_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_dict_under_test", WSGI_DICT_PATH)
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


class DictUtilTest(unittest.TestCase):
    """共享数据层测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "dict.jsonl")
        self.store = du.DictStore(self.path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_crud_and_search(self) -> None:
        self.assertEqual(self.store.set_replace("pkg", ["a", "b"]), 2)
        self.assertEqual(self.store.append("pkg", ["c"]), 3)
        self.assertEqual(self.store.append("pkg-status", ["ok"]), 1)
        self.assertEqual(self.store.get("pkg"), ["a", "b", "c"])
        self.assertEqual(self.store.keys(), ["pkg", "pkg-status"])
        self.assertEqual([x["key"] for x in self.store.search("pkg-")], ["pkg-status"])
        self.assertEqual([x["key"] for x in self.store.search("^pkg", "regex")],
                         ["pkg", "pkg-status"])
        self.assertEqual([x["key"] for x in self.store.search("[", "auto")], [])
        self.assertEqual(self.store.append("a[b", ["x"]), 1)
        self.assertEqual([x["key"] for x in self.store.search("[", "auto")], ["a[b"])
        self.assertEqual([x["key"] for x in self.store.search("[", "contains")], ["a[b"])
        with self.assertRaises(du.DictError):
            self.store.search("[", "regex")
        self.assertTrue(self.store.remove("a[b"))

        self.assertEqual(self.store.set_item("pkg", 1, "B"), 3)
        self.assertEqual(self.store.get("pkg"), ["a", "B", "c"])
        self.assertTrue(self.store.rename("pkg-status", "build-status"))
        self.assertFalse(self.store.rename("missing", "x"))
        with self.assertRaises(du.DictError):
            self.store.rename("build-status", "pkg")
        self.assertTrue(self.store.remove_item("pkg", 1))
        self.assertEqual(self.store.get("pkg"), ["a", "c"])
        self.assertTrue(self.store.remove("build-status"))
        self.assertFalse(self.store.remove("build-status"))

    def test_validation_and_compact_jsonl(self) -> None:
        with self.assertRaises(du.DictError):
            self.store.set_replace("   ", ["x"])
        with self.assertRaises(du.DictError):
            self.store.set_replace("bad\nkey", ["x"])
        with self.assertRaises(du.DictError):
            self.store.set_replace("k", ["v" * (du.MAX_VALUE_BYTES + 1)])
        with self.assertRaises(du.DictError):
            self.store.set_item("missing", 0, "x")

        self.store.set_replace("中文 key", ["值1", "值2"])
        with open(self.path, "r", encoding="utf-8") as fp:
            raw = fp.read()
        self.assertEqual(len(raw.splitlines()), 1)
        self.assertNotIn(": ", raw)
        self.assertEqual(json.loads(raw)["values"], ["值1", "值2"])
        self.assertEqual(self.store.load(), {"中文 key": ["值1", "值2"]})

    def test_env_override_and_legacy_migration(self) -> None:
        with mock.patch.dict(os.environ, {du.DICT_FILE_ENV: self.path}):
            self.assertEqual(du.get_dict_path(), self.path)

        legacy = os.path.join(self.tmp.name, "legacy")
        new_dir = os.path.join(self.tmp.name, "new-data")
        os.makedirs(legacy)
        os.makedirs(new_dir)
        legacy_path = os.path.join(legacy, "dict.jsonl")
        du.DictStore(legacy_path).set_replace("old", ["历史值"])
        with mock.patch.object(du, "LEGACY_DICT_PATH", legacy_path), \
                mock.patch.object(du, "get_command_data_dir", return_value=new_dir), \
                mock.patch.dict(os.environ, {du.DICT_FILE_ENV: ""}):
            resolved = du.get_dict_path()
            self.assertEqual(resolved, os.path.join(new_dir, "dict.jsonl"))
            self.assertEqual(du.DictStore(resolved).get("old"), ["历史值"])


class DictWsgiTest(unittest.TestCase):
    """WSGI 接口测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "dict.jsonl")
        self.env_patcher = mock.patch.dict(os.environ, {du.DICT_FILE_ENV: self.path})
        self.env_patcher.start()
        self.module = load_wsgi_app()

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
        created = self.request("POST", body={"action": "set", "key": "env", "values": ["dev", "prod"]})
        self.assertEqual(created["status"], 200)
        self.assertEqual(created["payload"]["data"]["count"], 2)
        self.assertEqual(self.request("GET", "action=get&key=env")["payload"]["data"]["values"],
                         ["dev", "prod"])

        appended = self.request("POST", body={"action": "append", "key": "env", "value": "stage"})
        self.assertEqual(appended["payload"]["data"]["values"], ["dev", "prod", "stage"])
        updated = self.request("POST", body={"action": "set_item", "key": "env", "index": 1, "value": "QA"})
        self.assertEqual(updated["payload"]["data"]["values"], ["dev", "QA", "stage"])
        renamed = self.request("POST", body={"action": "rename", "key": "env", "new_key": "envs"})
        self.assertEqual(renamed["payload"]["data"]["key"], "envs")
        self.assertEqual(self.request("GET", "action=list")["payload"]["data"]["total"], 1)
        self.assertEqual(self.request("GET", "action=list&q=^envs$&mode=regex")["payload"]["data"]["total"], 1)

        popped = self.request("POST", body={"action": "pop", "key": "envs", "index": 0})
        self.assertEqual(popped["payload"]["data"]["values"], ["QA", "stage"])
        self.assertEqual(self.request("POST", body={"action": "pop", "key": "envs"})["payload"]["data"]["values"], ["QA"])
        self.assertTrue(self.request("POST", body={"action": "remove", "key": "envs"})["payload"]["success"])
        self.assertEqual(self.request("GET", "action=list")["payload"]["data"]["total"], 0)

    def test_defaults_security_and_errors(self) -> None:
        defaults = self.request("GET", "action=defaults")["payload"]["data"]
        self.assertEqual(defaults["max_keys"], du.MAX_KEYS)
        self.assertIn("regex", defaults["modes"])

        denied = self.request("GET", remote="192.168.1.10")
        self.assertEqual(denied["payload"]["message"], "仅允许本机访问")
        self.assertEqual(denied["payload"]["code"], "403")
        self.assertFalse(self.request("POST", body={"action": "unknown"})["payload"]["success"])
        self.assertFalse(self.request("GET", "action=get&key=missing")["payload"]["success"])
        self.assertFalse(self.request("GET", "action=list&mode=bad")["payload"]["success"])
        self.assertFalse(self.request("POST", body={"action": "set", "key": "k"})["payload"]["success"])
        too_large = self.request("POST", body={"action": "set", "key": "k", "values": ["x"]},
                                 length=self.module.MAX_REQUEST_BYTES + 1)
        self.assertEqual(too_large["status"], 413)


class DictCliTest(unittest.TestCase):
    """CLI 契约与 Web 数据共享测试。"""

    def _cli_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env[du.DICT_FILE_ENV] = os.path.join(self.tmp.name, "dict.jsonl")
        return env

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, CLI_DICT_PATH] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self._cli_env(), check=False)

    def test_help_has_no_side_effect(self) -> None:
        proc = self._run_cli("-h")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertIn("duck-dict", proc.stdout.decode("utf-8", "replace"))
        self.assertIn("web", proc.stdout.decode("utf-8", "replace"))
        self.assertFalse(os.path.exists(self._cli_env()[du.DICT_FILE_ENV]))

    def test_cli_and_wsgi_share_data(self) -> None:
        proc = self._run_cli("update", "note", "hello", "world")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertIn("共 2 项", proc.stdout.decode("utf-8", "replace"))
        self.assertEqual(du.DictStore(self._cli_env()[du.DICT_FILE_ENV]).get("note"),
                         ["hello", "world"])
        self.assertEqual(self._run_cli("append", "note", "!").returncode, 0)
        self.assertIn("3. !", self._run_cli("get", "note").stdout.decode("utf-8", "replace"))

    def test_web_port_inherits_duck_server(self) -> None:
        from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port

        spec = importlib.util.spec_from_file_location("duck_dict_cli_port_test", CLI_DICT_PATH)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.DEFAULT_PORT, DEFAULT_PORT)
        self.assertEqual(module.PORT_ENV_VAR, PORT_ENV_VAR)
        self.assertIs(module.resolve_port, resolve_port)
        self.assertIn("web", module.SUBCOMMANDS)
        parser = module.build_parser()
        args = parser.parse_args(["web", "note", "--port", "8123", "--no-browser"])
        self.assertEqual(args.command, "web")
        self.assertEqual(args.key, "note")
        self.assertEqual(args.port, 8123)
        self.assertTrue(args.no_browser)


class DictPageTest(unittest.TestCase):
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
        self.assertIn("pages/dict.html", config)

    def test_theme_variables_and_no_native_dialogs(self) -> None:
        with open(WEB_CSS_PATH, "r", encoding="utf-8") as fp:
            css = fp.read()
        self.assertIn('--dict-accent:', css)
        self.assertIn(':root[data-theme="dark"]', css)
        with open(WEB_JS_PATH, "r", encoding="utf-8") as fp:
            js = fp.read()
        self.assertIn("dict_api.py", js)
        self.assertIn("history.replaceState", js)
        for forbidden in ("window.alert(", "window.confirm(", "window.prompt("):
            self.assertNotIn(forbidden, js)


if __name__ == "__main__":
    unittest.main()
