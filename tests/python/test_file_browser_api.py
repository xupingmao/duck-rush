# -*- coding: utf-8 -*-
"""通用文件浏览器后端单元测试（仅依赖标准库）。

直接运行: .venv/Scripts/python.exe tests/python/test_file_browser_api.py
"""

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

from duck_utils.server import file_browser_util as fb
from duck_utils.server.wsgi_util import run_wsgi

WSGI_DIR = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi")


def load_wsgi(name: str) -> Any:
    """按文件路径加载 wsgi/files_*.py（wsgi 目录不是 Python 包）。"""
    path = os.path.join(WSGI_DIR, name + ".py")
    spec = importlib.util.spec_from_file_location("wsgi_fb_" + name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FileBrowserUtilTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, name: str, content: Any, binary: bool = False) -> str:
        path = os.path.join(self.root, name)
        mode = "wb" if binary else "w"
        kwargs: Dict[str, Any] = {} if binary else {"encoding": "utf-8", "newline": ""}
        with open(path, mode, **kwargs) as fp:
            fp.write(content)
        return path

    def test_path_validation(self) -> None:
        self.assertEqual(fb.resolve_browser_path(self.root), self.root)
        for bad in ("", "   ", os.path.join(self.root, "..", "evil"), "a\x00b"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fb.resolve_browser_path(bad)
        with mock.patch.dict(os.environ, {"DUCK_FILE_BROWSER_ROOTS": self.root}):
            self.assertEqual(fb.resolve_browser_path(os.path.join(self.root, "a.txt")),
                             os.path.join(self.root, "a.txt"))
            outside = os.path.join(os.path.dirname(self.root), "outside.txt")
            with self.assertRaises(ValueError):
                fb.resolve_browser_path(outside)

    def test_classify_and_mime(self) -> None:
        cases = {
            "a.png": "image", "a.svg": "image", "a.mp3": "audio", "a.mp4": "video",
            "a.pdf": "pdf", "a.md": "markdown", "a.json": "json", "a.csv": "csv",
            "a.html": "html", "a.py": "text", "a.txt": "text", "a.bin": "unknown",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(fb.classify_file(name), expected)
        self.assertEqual(fb.file_mime_type("a.pdf"), "application/pdf")
        self.assertTrue(fb.raw_url("C:\\dir\\a.png").startswith("/api/files/raw?path="))

    def test_validate_name(self) -> None:
        self.assertEqual(fb.validate_name("  demo.txt "), "demo.txt")
        for bad in ("", "..", ".", ".hidden", "a/b", "a\\b", "a:b", "a\x00b", "x" * 300):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fb.validate_name(bad)

    def test_list_directory(self) -> None:
        self.write("b.txt", "hello")
        self.write("a.md", "# title")
        self.write(".hidden.txt", "hidden")
        os.mkdir(os.path.join(self.root, "sub"))
        result = fb.list_directory(self.root)
        self.assertEqual([e["name"] for e in result["entries"]], ["sub", "a.md", "b.txt"])
        self.assertEqual(result["stats"]["dirs"], 1)
        self.assertEqual(result["stats"]["files"], 2)
        self.assertEqual(result["entries"][1]["category"], "markdown")
        shown = fb.list_directory(self.root, show_hidden=True)
        self.assertIn(".hidden.txt", [e["name"] for e in shown["entries"]])
        by_size = fb.list_directory(self.root, sort="size")
        self.assertEqual(by_size["entries"][0]["name"], "sub")

    def test_list_directory_truncates(self) -> None:
        for i in range(5):
            self.write("f%d.txt" % i, "x")
        with mock.patch.object(fb, "MAX_ENTRIES", 3):
            result = fb.list_directory(self.root)
        self.assertEqual(len(result["entries"]), 3)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["maxEntries"], 3)

    def test_read_text_and_encoding(self) -> None:
        path = self.write("cn.txt", "你好，世界\n第二行")
        data = fb.read_file(path)
        self.assertEqual(data["kind"], "text")
        self.assertEqual(data["content"], "你好，世界\n第二行")
        self.assertEqual(data["encoding"], "utf-8")
        self.assertEqual(data["lines"], 2)
        self.assertTrue(data["editable"])
        self.assertEqual(data["rawUrl"], fb.raw_url(path))

    def test_read_media_and_binary(self) -> None:
        png = self.write("pic.png", b"\x89PNG\r\n\x1a\n\x00\x00", binary=True)
        data = fb.read_file(png)
        self.assertEqual(data["kind"], "media")
        self.assertEqual(data["category"], "image")
        self.assertEqual(data["mime"], "image/png")
        self.assertEqual(data["url"], fb.raw_url(png))
        blob = self.write("data.bin", bytes(range(256)) * 4, binary=True)
        binary = fb.read_file(blob)
        self.assertEqual(binary["kind"], "binary")
        self.assertIn("00000000", binary["preview"])
        self.assertFalse(binary["editable"])
        self.assertFalse(binary["truncated"])
        with mock.patch.object(fb, "MAX_HEX_BYTES", 64):
            self.assertTrue(fb.read_file(blob)["truncated"])

    def test_read_oversize(self) -> None:
        path = self.write("big.txt", "abc" * 100)
        with mock.patch.object(fb, "MAX_TEXT_BYTES", 10):
            data = fb.read_file(path)
        self.assertEqual(data["kind"], "oversize")
        self.assertTrue(data["truncated"])
        self.assertIn("下载", data["message"])

    def test_save_and_mkdir(self) -> None:
        target = os.path.join(self.root, "notes.txt")
        res = fb.save_text_file(target, "第一行\n第二行")
        self.assertEqual(res["size"], len("第一行\n第二行".encode("utf-8")))
        with open(target, "r", encoding="utf-8") as fp:
            self.assertEqual(fp.read(), "第一行\n第二行")
        created = fb.create_directory(self.root, "新目录")
        self.assertTrue(os.path.isdir(created))
        with self.assertRaises(FileExistsError):
            fb.create_directory(self.root, "新目录")
        with mock.patch.object(fb, "MAX_SAVE_BYTES", 2):
            with self.assertRaises(ValueError):
                fb.save_text_file(target, "超过上限")
        if hasattr(os, "symlink"):
            link = os.path.join(self.root, "link.txt")
            try:
                os.symlink(target, link)
            except OSError:
                pass  # Windows 无开发者模式/管理员权限时无法创建符号链接
            else:
                with self.assertRaises(ValueError):
                    fb.save_text_file(link, "x")


class FileBrowserWsgiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.apps = {name: load_wsgi(name).app for name in
                     ("files_browse", "files_read", "files_save", "files_mkdir")}
        self.sample = os.path.join(self.root, "demo.md")
        with open(self.sample, "w", encoding="utf-8", newline="") as fp:
            fp.write("# Hello\n")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def request(self, app_name: str, method: str, query: Optional[Dict[str, str]] = None,
                body: Optional[Dict[str, Any]] = None, remote: str = "127.0.0.1") -> Dict[str, Any]:
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        qs = "&".join("%s=%s" % (k, quote(str(v), safe="")) for k, v in (query or {}).items())
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": qs,
            "CONTENT_LENGTH": str(len(raw)),
            "REMOTE_ADDR": remote,
            "wsgi.input": io.BytesIO(raw),
        }
        status, _headers, output = run_wsgi(self.apps[app_name], environ)
        return {"status": status, "payload": json.loads(output.decode("utf-8"))}

    def test_browse_and_read(self) -> None:
        browse = self.request("files_browse", "GET", {"dir": self.root})
        self.assertEqual(browse["status"], 200)
        self.assertTrue(browse["payload"]["success"])
        self.assertEqual(browse["payload"]["data"]["entries"][0]["name"], "demo.md")
        read = self.request("files_read", "GET", {"path": self.sample})
        self.assertEqual(read["payload"]["data"]["content"], "# Hello\n")
        self.assertEqual(read["payload"]["data"]["category"], "markdown")

    def test_save_and_mkdir_via_wsgi(self) -> None:
        target = os.path.join(self.root, "out.txt")
        saved = self.request("files_save", "POST", body={"path": target, "content": "saved"})
        self.assertTrue(saved["payload"]["success"])
        with open(target, "r", encoding="utf-8") as fp:
            self.assertEqual(fp.read(), "saved")
        created = self.request("files_mkdir", "POST", body={"dir": self.root, "name": "folder"})
        self.assertTrue(created["payload"]["success"])
        self.assertTrue(os.path.isdir(os.path.join(self.root, "folder")))

    def test_reject_non_local_client(self) -> None:
        for app_name, method in (("files_browse", "GET"), ("files_read", "GET"),
                                 ("files_save", "POST"), ("files_mkdir", "POST")):
            with self.subTest(app=app_name):
                res = self.request(app_name, method, remote="192.168.1.99")
                self.assertFalse(res["payload"]["success"])
                self.assertEqual(res["payload"]["code"], "403")


if __name__ == "__main__":
    unittest.main()
