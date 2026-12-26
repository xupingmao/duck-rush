# -*- coding: utf-8 -*-
"""duck-uuid 共享核心、WSGI 接口、CLI 与 Web 页面契约测试。

直接运行: python tests/python/test_uuid_web.py
"""

import importlib.util
import html.parser
import io
import json
import os
import subprocess
import sys
import time
import unittest
import uuid
from typing import Any, Dict, Optional
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils import uuid_util as uu
from duck_utils.server.wsgi_util import run_wsgi

WSGI_UUID_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "uuid_api.py")
CLI_UUID_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "misc", "duck-uuid.py")
WEB_PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "uuid.html")
WEB_JS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "uuid.js")
WEB_CSS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "css", "uuid.css")
INDEX_CONFIG_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "index.config.js")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/uuid_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_uuid_under_test", WSGI_UUID_PATH)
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


class UuidUtilTest(unittest.TestCase):
    """共享数据层测试。"""

    def test_generate_v4_all_formats(self) -> None:
        values = uu.generate_uuids(4, 5, "canonical")
        self.assertEqual(len(values), 5)
        self.assertEqual(len(set(values)), 5)
        for raw in values:
            value = uuid.UUID(raw)
            self.assertEqual(value.version, 4)
            self.assertEqual(value.variant, uuid.RFC_4122)
        canonical = values[0]
        parsed = uuid.UUID(canonical)
        self.assertEqual(uu.format_uuid(parsed, "upper"), canonical.upper())
        self.assertEqual(uu.format_uuid(parsed, "urn"), "urn:uuid:" + canonical)
        self.assertEqual(uu.format_uuid(parsed, "hex"), canonical.replace("-", ""))
        self.assertEqual(uu.format_uuid(parsed, "braces"), "{" + canonical + "}")
        self.assertEqual(uu.detect_format(uu.format_uuid(parsed, "upper")), "upper")
        self.assertEqual(uu.detect_format(uu.format_uuid(parsed, "urn")), "urn")
        self.assertEqual(uu.detect_format(uu.format_uuid(parsed, "hex")), "hex")
        self.assertEqual(uu.detect_format(uu.format_uuid(parsed, "braces")), "braces")

    def test_generate_v7_monotonic_and_timestamp(self) -> None:
        before = int(time.time() * 1000)
        values = uu.generate_uuids(7, 4)
        after = int(time.time() * 1000)
        self.assertEqual(len(set(values)), 4)
        self.assertEqual(values, sorted(values))
        for raw in values:
            parsed = uuid.UUID(raw)
            self.assertEqual(parsed.version, 7)
            self.assertEqual(parsed.variant, uuid.RFC_4122)
            ts_ms, ts_iso = uu._timestamp_info(parsed)
            assert ts_ms is not None and ts_iso is not None
            self.assertGreaterEqual(ts_ms, before - 1000)
            self.assertLessEqual(ts_ms, after + 1000)
            self.assertIn("T", ts_iso)

    def test_v1_and_name_based_versions(self) -> None:
        v1 = uu.generate_uuids(1, 1, "upper", node="00:1a:2b:3c:4d:5e")[0]
        self.assertTrue(v1.endswith("001A2B3C4D5E"))
        info = uu.inspect_uuid(v1)
        self.assertEqual(info["version"], 1)
        self.assertEqual(info["node"], "001a2b3c4d5e")
        self.assertIsNotNone(info["timestamp_ms"])
        self.assertAlmostEqual(info["timestamp_ms"] / 1000.0, time.time(), delta=60)

        self.assertEqual(
            uu.generate_uuids(5, 1, namespace="dns", name="example.com")[0],
            "cfbff0d1-9375-5685-968c-48ce8b15ae17",
        )
        self.assertEqual(
            uu.generate_uuids(3, 1, namespace="dns", name="python.org")[0],
            "6fa459ea-ee8a-3ca4-894e-db77e160355e",
        )
        custom_ns = "6ba7b810-9dad-11d1-80b4-00c04fd430c8"
        self.assertEqual(
            uu.generate_uuids(5, 1, namespace=custom_ns, name="example.com")[0],
            "cfbff0d1-9375-5685-968c-48ce8b15ae17",
        )

    def test_limit_clamping_and_validation(self) -> None:
        self.assertEqual(uu.resolve_count(0), uu.MIN_COUNT)
        self.assertEqual(uu.resolve_count(-3), uu.MIN_COUNT)
        self.assertEqual(uu.resolve_count(99999), uu.MAX_COUNT)
        self.assertEqual(uu.resolve_version("v7"), 7)
        self.assertEqual(len(uu.generate_uuids(4, 5000)), uu.MAX_COUNT)
        with self.assertRaises(uu.UUIDError):
            uu.resolve_count("abc")
        with self.assertRaises(uu.UUIDError):
            uu.resolve_version(6)
        with self.assertRaises(uu.UUIDError):
            uu.resolve_format("binary")
        with self.assertRaises(uu.UUIDError):
            uu.resolve_namespace("not-a-namespace")
        with self.assertRaises(uu.UUIDError):
            uu.generate_uuids(5, 1, name="")
        with self.assertRaises(uu.UUIDError):
            uu.generate_uuids(5, 1, name="x" * (uu.MAX_NAME_CHARS + 1))
        with self.assertRaises(uu.UUIDError):
            uu.resolve_node("zz:01:02:03:04:05")
        self.assertEqual(uu.resolve_node("001A2B3C4D5E"), 0x001A2B3C4D5E)

    def test_inspect_text_mixed_and_limits(self) -> None:
        valid = "cfbff0d1-9375-5685-968c-48ce8b15ae17"
        result = uu.inspect_text("\n".join([valid.upper(), "urn:uuid:" + valid, "{" + valid + "}", valid.replace("-", ""), "bad"]))
        self.assertEqual(result["total"], 5)
        self.assertEqual(len(result["items"]), 4)
        self.assertEqual(len(result["errors"]), 1)
        self.assertTrue(all(item["canonical"] == valid for item in result["items"]))
        self.assertEqual([item["format"] for item in result["items"]],
                         ["upper", "urn", "braces", "hex"])
        with self.assertRaises(uu.UUIDError):
            uu.inspect_text("x\n" * (uu.MAX_INSPECT_ITEMS + 1))
        with self.assertRaises(uu.UUIDError):
            uu.inspect_text("a" * (uu.MAX_TEXT_CHARS + 1))


class UuidApiTest(unittest.TestCase):
    """WSGI 接口契约测试。"""

    module: Any

    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load_wsgi_app()

    def request(self, method: str = "GET", query: str = "", body: Optional[Dict[str, Any]] = None,
                length: Optional[int] = None, host: str = "127.0.0.1") -> Dict[str, Any]:
        raw = b"" if body is None else json.dumps(body).encode("utf-8")
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw) if length is None else length),
            "REMOTE_ADDR": host,
            "wsgi.input": io.BytesIO(raw),
        }
        status, _headers, output = run_wsgi(self.module.app, environ)
        return {"status": status, "payload": json.loads(output.decode("utf-8"))}

    def test_defaults_and_get_generate(self) -> None:
        defaults = self.request(query="action=defaults")["payload"]["data"]
        self.assertEqual(defaults["versions"], [1, 3, 4, 5, 7])
        self.assertEqual(defaults["limits"]["max_count"], 1000)

        res = self.request(query="action=generate&version=7&count=3&format=hex")
        self.assertEqual(res["status"], 200)
        data = res["payload"]["data"]
        self.assertEqual(len(data["uuids"]), 3)
        self.assertEqual(data["version"], 7)
        self.assertEqual(data["format"], "hex")
        self.assertEqual(len(data["items"]), 3)
        self.assertEqual(data["items"][0]["canonical"], uuid.UUID(data["uuids"][0]).__str__())

    def test_post_generate_and_inspect(self) -> None:
        res = self.request("POST", body={
            "action": "generate", "version": 5, "count": 1,
            "namespace": "dns", "name": "example.com", "format": "urn"
        })
        self.assertEqual(res["payload"]["data"]["uuids"], ["urn:uuid:cfbff0d1-9375-5685-968c-48ce8b15ae17"])
        ins = self.request("POST", body={
            "action": "inspect", "text": "cfbff0d1-9375-5685-968c-48ce8b15ae17\nbad"
        })
        data = ins["payload"]["data"]
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(len(data["errors"]), 1)
        self.assertEqual(data["items"][0]["version"], 5)
        single = self.request(query="action=inspect&uuid=cfbff0d1-9375-5685-968c-48ce8b15ae17")
        self.assertEqual(single["payload"]["data"]["total"], 1)

    def test_security_and_error_cases(self) -> None:
        self.assertEqual(self.request(host="192.168.1.10")["payload"]["code"], "403")
        self.assertFalse(self.request(query="action=unknown")["payload"]["success"])
        self.assertFalse(self.request(query="action=generate&version=9")["payload"]["success"])
        self.assertFalse(self.request(query="action=generate&version=5&name=")["payload"]["success"])
        self.assertFalse(self.request(query="action=inspect")["payload"]["success"])
        self.assertFalse(self.request("POST", body={"action": "bad"})["payload"]["success"])
        self.assertEqual(self.request("POST", body={"action": "generate"}, length=self.module.MAX_REQUEST_BYTES + 1)["status"], 413)
        self.assertEqual(len(self.request(query="action=generate&count=99999")["payload"]["data"]["uuids"]), 1000)


class UuidCliTest(unittest.TestCase):
    """CLI 契约与 Web 命令测试。"""

    def _cli_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        return env

    def _run_cli(self, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, CLI_UUID_PATH] + list(args),
            input=stdin,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=self._cli_env(), encoding="utf-8", check=False,
        )

    def test_help_no_side_effect(self) -> None:
        for flag in ("-h", "--help"):
            proc = self._run_cli(flag)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("duck-uuid", proc.stdout)
            self.assertIn("inspect", proc.stdout)
            self.assertIn("web", proc.stdout)

    def test_generate_and_inspect(self) -> None:
        proc = self._run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(uuid.UUID(proc.stdout.strip()).version, 4)

        proc = self._run_cli("-n", "3", "-v", "7", "-f", "hex", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        values = json.loads(proc.stdout)
        self.assertEqual(len(values), 3)
        self.assertTrue(all(len(v) == 32 for v in values))

        proc = self._run_cli("-v", "5", "--namespace", "dns", "--name", "example.com")
        self.assertEqual(proc.stdout.strip(), "cfbff0d1-9375-5685-968c-48ce8b15ae17")

        proc = self._run_cli("inspect", "cfbff0d1-9375-5685-968c-48ce8b15ae17", "bad")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("v5", proc.stdout)
        self.assertIn("无效的 UUID", proc.stderr)

        proc = self._run_cli("inspect", "--json", stdin="cfbff0d1-9375-5685-968c-48ce8b15ae17\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["items"][0]["version"], 5)

        self.assertNotEqual(self._run_cli("-v", "9").returncode, 0)
        self.assertNotEqual(self._run_cli("-v", "5").returncode, 0)

    def test_web_command_reuses_running_server(self) -> None:
        import argparse
        from duck_utils.server import server_launcher

        spec = importlib.util.spec_from_file_location("duck_uuid_cli_port_test", CLI_UUID_PATH)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module._tool_dir(), os.path.join(PROJECT_ROOT, "duck_rush", "web-tools"))
        args = argparse.Namespace(port=8123, version=7, format="hex", count=2,
                                  namespace="dns", name="", node=None, no_browser=False)
        with mock.patch.object(server_launcher, "is_port_in_use", return_value=True), \
                mock.patch.object(module, "_open_browser", return_value=True) as opener:
            self.assertEqual(module.cmd_web(args), 0)
            opener.assert_called_once_with(
                "http://localhost:8123/pages/uuid.html?version=7&format=hex&count=2&namespace=dns")


class UuidPageTest(unittest.TestCase):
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
        self.assertIn("pages/uuid.html", config)

    def test_theme_variables_and_no_native_dialogs(self) -> None:
        with open(WEB_CSS_PATH, "r", encoding="utf-8") as fp:
            css = fp.read()
        self.assertIn("--uuid-accent:", css)
        self.assertIn(':root[data-theme="dark"]', css)
        with open(WEB_JS_PATH, "r", encoding="utf-8") as fp:
            js = fp.read()
        self.assertIn("uuid_api.py", js)
        self.assertIn("history.replaceState", js)
        for forbidden in ("window.alert(", "window.confirm(", "window.prompt("):
            self.assertNotIn(forbidden, js)


if __name__ == "__main__":
    unittest.main()
