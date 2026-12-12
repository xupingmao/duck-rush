#!/usr/bin/env python3
"""运行脚本工具后端接口单元测试（仅依赖标准库）。

直接运行: python tests/python/test_scripts_api.py
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from typing import Any, Dict
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
WEB_TOOLS_DIR = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")
if WEB_TOOLS_DIR not in sys.path:
    sys.path.insert(0, WEB_TOOLS_DIR)

from server import duck_server as ds
from server import scripts_api as api


def has_lupa() -> bool:
    """检测 lupa 是否可用（未安装时跳过 Lua 相关测试）。"""
    try:
        import importlib
        importlib.import_module("lupa")
        return True
    except ImportError:
        return False


def make_request(query: Dict[str, str], body: Any = None, host: str = "127.0.0.1") -> Any:
    """构造处理器需要的简化请求对象。"""
    raw = b"" if body is None else json.dumps(body).encode("utf-8")
    return SimpleNamespace(query=query, body=raw, client_address=(host, 12345))


def make_handler(cls: Any, request: Any) -> Any:
    """实例化处理器并挂上简化的响应对象（提供 client_address）。"""
    handler = cls()
    handler._res = SimpleNamespace(client_address=request.client_address)
    return handler


class PathValidationTest(unittest.TestCase):
    def test_normalize_lang_aliases(self) -> None:
        self.assertEqual(api.normalize_lang("js"), "js")
        self.assertEqual(api.normalize_lang(" JavaScript "), "js")
        self.assertEqual(api.normalize_lang("py"), "python")
        self.assertEqual(api.normalize_lang("LUA"), "lua")
        with self.assertRaises(ValueError):
            api.normalize_lang("ruby")

    def test_filename_rejects_traversal_and_wrong_extension(self) -> None:
        self.assertEqual(api.normalize_filename("js", "demo.js"), "demo.js")
        with self.assertRaises(ValueError):
            api.normalize_filename("js", "../demo.js")
        with self.assertRaises(ValueError):
            api.normalize_filename("js", "demo.py")
        with self.assertRaises(ValueError):
            api.normalize_filename("python", ".hidden.py")


class OutputParseTest(unittest.TestCase):
    def test_parse_parts_in_order_with_fallback(self) -> None:
        stdout = (
            api.TEXT_MARKER + json.dumps("first") + "\n"
            + api.HTML_MARKER + json.dumps("<b>bold</b>") + "\n"
            + "raw line\n"
            + api.TEXT_MARKER + "not-json\n"
        ).encode("utf-8")
        result = api.parse_process_output(stdout, b"", 0)
        self.assertEqual(result["parts"], [
            {"type": "text", "content": "first"},
            {"type": "html", "content": "<b>bold</b>"},
            {"type": "text", "content": "raw line"},
            {"type": "text", "content": api.TEXT_MARKER + "not-json"},
        ])

    def test_stderr_becomes_text_part(self) -> None:
        result = api.parse_process_output(b"", b"Traceback...", 1)
        self.assertEqual(result["parts"], [
            {"type": "text", "content": "[stderr] Traceback..."}
        ])
        self.assertEqual(result["returncode"], 1)


class ScriptFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.patch = mock.patch.dict(
            os.environ, {"DUCK_SCRIPTS_DIR": self.temp_dir.name}
        )
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.temp_dir.cleanup()

    def test_save_read_list_delete(self) -> None:
        path = api.save_script("python", "hello.py", "print('hi')\n")
        self.assertTrue(os.path.isfile(path))
        self.assertIn(os.path.join("python", "hello.py"), path)

        data = api.read_script("python", "hello.py")
        self.assertEqual(data["content"], "print('hi')\n")

        listing = api.list_scripts("python")
        self.assertEqual([item["name"] for item in listing["files"]], ["hello.py"])

        with self.assertRaises(FileExistsError):
            api.save_script("python", "hello.py", "other", overwrite=False)

        api.delete_script("python", "hello.py")
        self.assertEqual(api.list_scripts("python")["files"], [])

    def test_save_handler_and_file_handler(self) -> None:
        save_cls = api.HANDLERS["/api/scripts/save"]
        file_cls = api.HANDLERS["/api/scripts/file"]
        files_cls = api.HANDLERS["/api/scripts/files"]

        saved = make_handler(save_cls, make_request({})).do_POST(make_request(
            {}, {"lang": "js", "name": "demo.js", "content": "print(1)"}
        ))
        self.assertEqual(saved["code"], 0)

        listed = make_handler(files_cls, make_request({"lang": "js"})).do_GET(make_request({"lang": "js"}))
        self.assertEqual([f["name"] for f in listed["data"]["files"]], ["demo.js"])

        loaded = make_handler(file_cls, make_request({"lang": "js", "name": "demo.js"})).do_GET(make_request({"lang": "js", "name": "demo.js"}))
        self.assertEqual(loaded["data"]["content"], "print(1)")

        deleted = make_handler(file_cls, make_request({"lang": "js", "name": "demo.js"})).do_DELETE(make_request({"lang": "js", "name": "demo.js"}))
        self.assertEqual(deleted["code"], 0)

    def test_handlers_reject_remote_client(self) -> None:
        save_cls = api.HANDLERS["/api/scripts/save"]
        remote_request = make_request(
            {}, {"lang": "js", "name": "a.js", "content": ""}, host="10.0.0.1"
        )
        result = make_handler(save_cls, remote_request).do_POST(remote_request)
        self.assertEqual(result["code"], 403)

    def test_rename_script(self) -> None:
        api.save_script("js", "old.js", "print('hi')")
        path = api.rename_script("js", "old.js", "new.js")
        self.assertTrue(os.path.isfile(path))
        self.assertIn("new.js", path)
        self.assertEqual(api.read_script("js", "new.js")["content"], "print('hi')")
        self.assertEqual([f["name"] for f in api.list_scripts("js")["files"]], ["new.js"])

        with self.assertRaises(FileExistsError):
            api.save_script("js", "other.js", "x")
            api.rename_script("js", "new.js", "other.js")

        with self.assertRaises(ValueError):
            api.rename_script("js", "missing.js", "whatever.js")
        with self.assertRaises(ValueError):
            api.rename_script("js", "new.js", "../escape.js")
        with self.assertRaises(ValueError):
            api.rename_script("js", "new.js", "bad.py")

    def test_rename_handler(self) -> None:
        api.save_script("js", "demo.js", "print(1)")
        rename_cls = api.HANDLERS["/api/scripts/rename"]
        request = make_request({}, {"lang": "js", "old_name": "demo.js", "new_name": "renamed.js"})
        result = make_handler(rename_cls, request).do_POST(request)
        self.assertEqual(result["code"], 0)
        self.assertEqual(result["data"]["name"], "renamed.js")


class RunScriptTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.patch = mock.patch.dict(
            os.environ, {"DUCK_SCRIPTS_DIR": self.temp_dir.name}
        )
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.temp_dir.cleanup()

    def test_python_output_parts_in_order(self) -> None:
        result = api.run_script(
            "python",
            "print('A'); print_html('<b>B</b>'); print('C'); print_html('<i>D</i>')",
        )
        self.assertEqual(result["returncode"], 0)
        self.assertEqual(result["parts"], [
            {"type": "text", "content": "A\n"},
            {"type": "html", "content": "<b>B</b>"},
            {"type": "text", "content": "C\n"},
            {"type": "html", "content": "<i>D</i>"},
        ])

    def test_python_print_sep_end(self) -> None:
        result = api.run_script("python", "print('x', 'y'); print('z', end='!')")
        self.assertEqual(result["parts"], [
            {"type": "text", "content": "x y\n"},
            {"type": "text", "content": "z!"},
        ])

    @unittest.skipUnless(shutil.which("node"), "Node.js 未安装")
    def test_js_output_parts_in_order(self) -> None:
        result = api.run_script(
            "js", "print('A'); print_html('<b>B</b>'); print('C'); print('hello', input)", "duck"
        )
        self.assertEqual(result["returncode"], 0)
        self.assertEqual(result["parts"], [
            {"type": "text", "content": "A"},
            {"type": "html", "content": "<b>B</b>"},
            {"type": "text", "content": "C"},
            {"type": "text", "content": "hello duck"},
        ])

    @unittest.skipUnless(has_lupa(), "lupa 未安装")
    def test_lua_output_parts_in_order(self) -> None:
        result = api.run_script(
            "lua",
            "print('A', '中文'); print_html('<b>B</b>'); print('C', input)",
            "duck",
        )
        self.assertEqual(result["returncode"], 0)
        self.assertEqual(result["parts"], [
            {"type": "text", "content": "A\t中文"},
            {"type": "html", "content": "<b>B</b>"},
            {"type": "text", "content": "C\tduck"},
        ])
        self.assertEqual(result["lang"], "lua")

    @unittest.skipUnless(has_lupa(), "lupa 未安装")
    def test_lua_error_and_sandbox(self) -> None:
        result = api.run_script("lua", "error('boom')")
        self.assertEqual(result["returncode"], 1)
        self.assertTrue(result["parts"][0]["content"].startswith("[error] "))

        sandbox = api.run_script("lua", "print(type(os.execute), type(io), type(python))")
        self.assertEqual(sandbox["parts"], [
            {"type": "text", "content": "nil\tnil\tnil"}
        ])

    def test_run_handler(self) -> None:
        handler_cls = api.HANDLERS["/api/scripts/run"]
        run_request = make_request(
            {}, {"lang": "python", "code": "print('from-handler')"}
        )
        result = make_handler(handler_cls, run_request).do_POST(run_request)
        self.assertEqual(result["code"], 0)
        self.assertEqual(result["data"]["parts"], [
            {"type": "text", "content": "from-handler\n"}
        ])


class RuntimeInfoTest(unittest.TestCase):
    def test_runtime_engines(self) -> None:
        js = api.get_runtime("js")
        self.assertEqual(js["engine"], "browser")
        self.assertTrue(js["available"])

        py = api.get_runtime("py")
        self.assertEqual(py["engine"], "python")
        self.assertTrue(py["available"])

        lua = api.get_runtime("lua")
        self.assertEqual(lua["engine"], "lupa")
        self.assertEqual(lua["available"], has_lupa())


class RouteRegistrationTest(unittest.TestCase):
    def test_routes_registered_in_core(self) -> None:
        ds._register_core_routes()
        routes = ds.DuckRequestHandler.CUSTOM_ROUTES
        for path in (
            "/api/scripts/files",
            "/api/scripts/file",
            "/api/scripts/save",
            "/api/scripts/run",
            "/api/scripts/rename",
        ):
            self.assertIn(path, routes)


if __name__ == "__main__":
    unittest.main()
