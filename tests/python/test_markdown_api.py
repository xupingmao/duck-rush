# -*- coding: utf-8 -*-
"""Markdown 工具后端单元测试（仅依赖标准库）。

直接运行: python tests/python/test_markdown_api.py
"""

import codecs
import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest
from typing import Any, Dict
from urllib.parse import unquote

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import markdown_api as api  # noqa: E402
import duck_utils.server.markdown_util as shared  # noqa: E402


def load_script(name: str) -> Any:
    """复用兼容层的加载器，保证测试与业务拿到同一个模块实例。"""
    return api.load_script(name)


class FakeRequest:
    def __init__(self, query: Dict[str, str], body: bytes = b"") -> None:
        self.query = query
        self.body = body


class FakeResponse:
    def __init__(self) -> None:
        self.client_address = ("127.0.0.1", 12345)
        self.status = 0

    def send_error(self, code: int, message: str = "") -> None:
        self.status = code


class MarkdownApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp(prefix="duck-md-test-")
        self.md_path = os.path.join(self.tmpdir, "demo.md")
        with open(self.md_path, "w", encoding="utf-8") as fp:
            fp.write("# 标题\n")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_timestamp_naming(self) -> None:
        now = datetime.datetime(2026, 12, 9, 21, 18, 3)
        target = api.build_attachment_path(self.md_path, "截图.png", now)
        self.assertEqual(os.path.basename(target), "20261209_211803.png")
        self.assertEqual(os.path.dirname(target), os.path.join(self.tmpdir, "assets"))

    def test_upload_conflict_raises(self) -> None:
        now = datetime.datetime(2026, 12, 9, 21, 18, 3)
        first = api.upload_attachment(self.md_path, "a.png", b"one", now)
        self.assertEqual(first["name"], "20261209_211803.png")
        self.assertEqual(first["url"], "assets/20261209_211803.png")
        with self.assertRaises(FileExistsError):
            api.upload_attachment(self.md_path, "b.png", b"two", now)
        with open(first["path"], "rb") as fp:
            self.assertEqual(fp.read(), b"one")

    def test_upload_handler_conflict_response(self) -> None:
        handler = api.MarkdownUploadHandler()
        handler._res = FakeResponse()
        request = FakeRequest({"path": self.md_path, "name": "b.png"}, b"two")

        def raise_conflict(*args: Any, **kwargs: Any) -> None:
            raise FileExistsError("文件名冲突: 20261209_211803.png 已存在")

        md_upload = load_script("md_upload")
        original = md_upload.upload_attachment
        md_upload.upload_attachment = raise_conflict
        try:
            result = handler.do_POST(request)
        finally:
            md_upload.upload_attachment = original
        self.assertEqual(result["code"], 2)
        self.assertIn("文件名冲突", result["message"])

    def test_path_validation(self) -> None:
        with self.assertRaises(ValueError):
            api.ensure_md_path(os.path.join(self.tmpdir, "demo.txt"))
        with self.assertRaises(ValueError):
            api.ensure_md_path(os.path.join(self.tmpdir, "missing.md"), must_exist=True)

    def test_list_directory(self) -> None:
        os.mkdir(os.path.join(self.tmpdir, "sub"))
        with open(os.path.join(self.tmpdir, "b.txt"), "w", encoding="utf-8") as fp:
            fp.write("x")
        with open(os.path.join(self.tmpdir, ".hidden.md"), "w", encoding="utf-8") as fp:
            fp.write("x")
        entries = api.list_directory(self.tmpdir)
        names = [e["name"] for e in entries]
        self.assertEqual(names, ["sub", "b.txt", "demo.md"])
        self.assertTrue(entries[0]["isDir"])
        self.assertTrue(entries[1]["isMd"] is False)

    def test_create_directory(self) -> None:
        target = api.create_directory(self.tmpdir, "  新目录  ")
        self.assertEqual(target, os.path.join(self.tmpdir, "新目录"))
        self.assertTrue(os.path.isdir(target))
        self.assertIn("新目录", [entry["name"] for entry in api.list_directory(self.tmpdir)])

    def test_create_directory_rejects_invalid_names(self) -> None:
        for name in ("", "  ", ".", "..", "a/b", "a\\b", ".hidden", "a\x00b"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    api.create_directory(self.tmpdir, name)
        with self.assertRaises(ValueError):
            api.create_directory(os.path.join(self.tmpdir, "missing"), "ok")

    def test_create_directory_conflict(self) -> None:
        os.mkdir(os.path.join(self.tmpdir, "exists"))
        for name in ("exists", "demo.md"):
            with self.subTest(name=name):
                with self.assertRaises(FileExistsError):
                    api.create_directory(self.tmpdir, name)
        handler = api.MarkdownMkdirHandler()
        handler._res = FakeResponse()
        body = json.dumps({"path": self.tmpdir, "name": "演示"}).encode("utf-8")
        api.create_directory(self.tmpdir, "演示")
        result = handler.do_POST(FakeRequest({}, body))
        self.assertEqual(result["code"], 2)

    def test_mkdir_handler(self) -> None:
        handler = api.MarkdownMkdirHandler()
        handler._res = FakeResponse()
        body = json.dumps({"path": self.tmpdir, "name": "ok"}).encode("utf-8")
        result = handler.do_POST(FakeRequest({}, body))
        self.assertEqual(result["code"], 0)
        self.assertEqual(result["data"]["path"], os.path.join(self.tmpdir, "ok"))
        self.assertTrue(os.path.isdir(result["data"]["path"]))

    def test_describe_path(self) -> None:
        self.assertEqual(api.describe_path(self.tmpdir),
                         {"path": api.normalize_path(self.tmpdir), "isDir": True, "isFile": False})
        self.assertEqual(api.describe_path(self.md_path),
                         {"path": api.normalize_path(self.md_path), "isDir": False, "isFile": True})
        with self.assertRaises(ValueError):
            api.describe_path(os.path.join(self.tmpdir, "missing.md"))

        handler = api.MarkdownStatHandler()
        handler._res = FakeResponse()
        result = handler.do_GET(FakeRequest({"path": self.md_path}))
        self.assertEqual(result["code"], 0)
        self.assertTrue(result["data"]["isFile"])

    def test_read_text_and_image(self) -> None:
        txt_path = os.path.join(self.tmpdir, "notes.txt")
        with open(txt_path, "w", encoding="utf-8") as fp:
            fp.write("纯文本内容\n第二行")
        text_result = api.read_other_file(txt_path)
        self.assertEqual(text_result["kind"], "text")
        self.assertEqual(text_result["content"].replace("\r\n", "\n"), "纯文本内容\n第二行")

        image_path = os.path.join(self.tmpdir, "shot.png")
        with open(image_path, "wb") as fp:
            fp.write(b"PNG")
        image_result = api.read_other_file(image_path)
        self.assertEqual(image_result["kind"], "image")
        self.assertEqual(image_result["mime"], "image/png")
        self.assertTrue(image_result["url"].startswith("/api/md/asset?path="))
        self.assertTrue(unquote(image_result["url"]).endswith("shot.png"))

    def test_read_utf16_with_bom(self) -> None:
        target = os.path.join(self.tmpdir, "duck-enc-check.txt")
        with open(target, "wb") as fp:
            fp.write("gbk False\r\n".encode("utf-16"))
        result = api.read_other_file(target)
        self.assertEqual(result["kind"], "text")
        self.assertEqual(result["encoding"], "utf-16")
        self.assertEqual(result["content"].replace("\r\n", "\n"), "gbk False\n")

    def test_read_utf16_without_bom(self) -> None:
        target = os.path.join(self.tmpdir, "no-bom.txt")
        with open(target, "wb") as fp:
            fp.write("hello world".encode("utf-16-le"))
        result = api.read_other_file(target)
        self.assertEqual(result["encoding"], "utf-16-le")
        self.assertEqual(result["content"], "hello world")

    def test_read_binary_returns_preview(self) -> None:
        binary_path = os.path.join(self.tmpdir, "blob.bin")
        with open(binary_path, "wb") as fp:
            fp.write(bytes(range(256)) * 4)
        result = api.read_other_file(binary_path)
        self.assertEqual(result["kind"], "binary")
        self.assertIn("00000000", result["preview"])
        self.assertTrue(result["url"].startswith("/api/md/asset?path="))

    def test_save_with_original_encoding(self) -> None:
        target = os.path.join(self.tmpdir, "enc.txt")
        saved = api.write_text_file(target, "中文内容", "utf-16")
        with open(saved, "rb") as fp:
            self.assertTrue(fp.read().startswith(codecs.BOM_UTF16_LE))
        with open(saved, "r", encoding="utf-16") as fp:
            self.assertEqual(fp.read(), "中文内容")

    def test_save_text_file(self) -> None:
        target = os.path.join(self.tmpdir, "notes.txt")
        saved = api.write_text_file(target, "新内容")
        self.assertEqual(saved, target)
        with open(target, "r", encoding="utf-8") as fp:
            self.assertEqual(fp.read(), "新内容")

    def test_save_conflict(self) -> None:
        with self.assertRaises(FileExistsError):
            api.write_markdown(self.md_path, "new", overwrite=False)
        api.write_markdown(self.md_path, "new", overwrite=True)
        with open(self.md_path, "r", encoding="utf-8") as fp:
            self.assertEqual(fp.read(), "new")

    def test_client_guard(self) -> None:
        handler = api.MarkdownBrowseHandler()
        response = FakeResponse()
        response.client_address = ("192.168.1.10", 12345)
        handler._res = response
        result = handler.do_GET(FakeRequest({}))
        self.assertEqual(result["code"], 403)
        self.assertEqual(response.status, 0)


class MarkdownSplitTest(unittest.TestCase):
    """拆分后的职责边界：公共能力在 duck_utils，处理器在各自 CGI 脚本。"""

    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp(prefix="duck-md-split-")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_shared_module_has_no_handlers(self) -> None:
        for name in ("MarkdownBrowseHandler", "MarkdownSaveHandler",
                     "MarkdownUploadHandler", "list_directory", "upload_attachment"):
            self.assertFalse(hasattr(shared, name), name)

    def test_shared_helpers_available(self) -> None:
        self.assertEqual(shared.normalize_path("  %s  " % self.tmpdir), self.tmpdir)
        self.assertEqual(shared.ok({"x": 1})["data"], {"x": 1})
        self.assertEqual(shared.fail("boom")["message"], "boom")
        self.assertEqual(shared.decode_text_bytes("中文".encode("utf-16")),
                         ("中文", "utf-16"))

    def test_asset_mime_and_client_guard(self) -> None:
        self.assertEqual(shared.image_mime_type("C:/notes/a.JPG"), "image/jpeg")
        self.assertEqual(shared.image_mime_type("a.webp"), "image/webp")
        self.assertEqual(shared.image_mime_type("a.bin"), "application/octet-stream")
        self.assertTrue(shared.is_allowed_client("127.0.0.1"))
        self.assertTrue(shared.is_allowed_client("::1"))
        self.assertTrue(shared.is_allowed_client("::ffff:127.0.0.1"))
        self.assertFalse(shared.is_allowed_client("192.168.1.10"))
        self.assertIn("C%3A%2Fnotes%2Fassets%2Fpic.png", shared.asset_url("C:\\notes\\assets\\pic.png"))

    def test_handlers_live_in_scripts(self) -> None:
        cases = {
            "md_browse": "MarkdownBrowseHandler",
            "md_stat": "MarkdownStatHandler",
            "md_file": "MarkdownFileHandler",
            "md_save": "MarkdownSaveHandler",
            "md_mkdir": "MarkdownMkdirHandler",
            "md_raw": "MarkdownRawHandler",
            "md_upload": "MarkdownUploadHandler",
            "md_asset": "MarkdownAssetHandler",
        }
        handlers = api.HANDLERS
        for script, class_name in cases.items():
            module = load_script(script)
            self.assertTrue(hasattr(module, class_name), script)
            self.assertIs(handlers["/api/md/" + script[3:]], getattr(module, class_name))

    def test_script_calls_shared_base(self) -> None:
        for script in ("md_browse", "md_save", "md_upload", "md_asset"):
            module = load_script(script)
            handler = next(
                value for name, value in vars(module).items()
                if name.startswith("Markdown") and isinstance(value, type)
                and value.__module__ == module.__name__
            )
            self.assertIs(handler.__mro__[1], shared.MarkdownBaseHandler, script)

    def test_asset_handler_writes_bytes(self) -> None:
        import io

        class AssetResponse:
            def __init__(self) -> None:
                self.client_address = ("127.0.0.1", 1)
                self.wfile = io.BytesIO()
                self.status = 0
                self.headers: Dict[str, str] = {}

            def send_response(self, code: int, message: str = "") -> None:
                self.status = code

            def send_header(self, key: str, value: str) -> None:
                self.headers[key] = value

            def end_headers(self) -> None:
                return None

            def send_error(self, code: int, message: str = "") -> None:
                self.status = code

        asset = os.path.join(self.tmpdir, "pic.png")
        with open(asset, "wb") as fp:
            fp.write(b"\x89PNG")
        module = load_script("md_asset")
        handler = module.MarkdownAssetHandler()
        res = AssetResponse()
        handler._res = res
        result = handler.do_GET(FakeRequest({"path": asset}))
        self.assertIsNone(result)
        self.assertEqual(res.status, 200)
        self.assertEqual(res.wfile.getvalue(), b"\x89PNG")
        self.assertEqual(res.headers["Content-Type"], "image/png")


if __name__ == "__main__":
    unittest.main()
