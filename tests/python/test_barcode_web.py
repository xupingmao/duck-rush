# -*- coding: utf-8 -*-
"""二维码 / 一维码共享核心、CLI、WSGI 接口与 Web 页面契约测试。

直接运行: python tests/python/test_barcode_web.py
"""

import base64
import html.parser
import importlib.util
import io
import json
import os
import struct
import subprocess
import sys
import unittest
from typing import Any, Dict, Optional

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils import barcode_util as bu
from duck_utils.server.wsgi_util import run_wsgi

WSGI_CODE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "code_api.py")
CLI_CODE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "misc", "duck-code.py")
WEB_PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "barcode.html")
WEB_JS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "barcode.js")
WEB_CSS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "css", "barcode.css")
INDEX_CONFIG_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "index.config.js")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/code_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_code_under_test", WSGI_CODE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_environ(method: str = "GET", query: str = "", body: Optional[bytes] = None,
                 addr: str = "127.0.0.1") -> Dict[str, Any]:
    """构造最小 WSGI environ。"""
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


class BarcodeUtilTest(unittest.TestCase):
    """共享核心测试。"""

    def test_defaults_and_symbols(self) -> None:
        cfg = bu.defaults()
        self.assertEqual(cfg["formats"], ["png", "svg"])
        self.assertEqual(cfg["errorLevels"], ["L", "M", "Q", "H"])
        self.assertIn("code128", [s["id"] for s in cfg["symbols"]])
        self.assertGreaterEqual(len(cfg["symbols"]), 10)
        self.assertEqual(cfg["limits"]["maxTextChars"], bu.MAX_TEXT_CHARS)
        self.assertEqual(cfg["limits"]["defaultBarHeight"], bu.DEFAULT_BAR_HEIGHT)
        self.assertEqual(cfg["defaults"]["barcode"]["barHeight"], bu.DEFAULT_BAR_HEIGHT)

    def test_qr_png_and_svg(self) -> None:
        png = bu.generate("https://example.com", kind="qr", error="H", scale=4, border=4)
        self.assertEqual(png["mime"], "image/png")
        self.assertIsInstance(png["data"], bytes)
        self.assertEqual(png["data"][:8], b"\x89PNG\r\n\x1a\n")
        size = len(png["data"])
        w, h = struct.unpack(">II", png["data"][16:24])
        self.assertEqual((w, h), (png["width"], png["height"]))
        self.assertEqual(w, (png["meta"]["modules"] + 8) * 4)
        self.assertGreater(size, 100)

        svg = bu.generate("你好，冲鸭", kind="qr", fmt="svg", error="L", scale=3,
                          dark="#112233", light="#FFFFFF")
        self.assertEqual(svg["mime"], "image/svg+xml")
        self.assertIsInstance(svg["data"], str)
        self.assertIn('<svg xmlns="http://www.w3.org/2000/svg"', svg["data"])
        self.assertIn('fill="#112233"', svg["data"])
        self.assertIn('fill="#FFFFFF"', svg["data"])
        self.assertTrue(svg["data"].rstrip().endswith("</svg>"))

        # 纠错级别越高，相同内容的版本/尺寸不小于低纠错
        low = bu.qr_matrix("https://example.com", "L")
        high = bu.qr_matrix("https://example.com", "H")
        self.assertGreaterEqual(high[0].__len__(), low[0].__len__())

    def test_barcode_symbols_png_and_svg(self) -> None:
        samples = [
            ("code128", "DUCK-2026"),
            ("code39", "DUCK123"),
            ("codabar", "A12345B"),
            ("itf", "12345678"),
            ("ean13", "5901234123457"),
            ("ean8", "96385074"),
            ("upca", "036000291452"),
            ("ean14", "1234567890128"),
            ("isbn13", "9783161484100"),
            ("isbn10", "0306406152"),
            ("issn", "03178471"),
        ]
        for sym, text in samples:
            result = bu.generate(text, kind="barcode", sym=sym, fmt="svg", show_text=True)
            self.assertEqual(result["meta"]["sym"], sym)
            self.assertGreater(result["meta"]["bars"], 50)
            self.assertIn("<rect ", result["data"])
            self.assertIn("<text ", result["data"])
            self.assertIn(text[:4], result["data"] + result["meta"]["fullcode"])

        png = bu.generate("HELLO-123", kind="barcode")
        self.assertEqual(png["data"][:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", png["data"][16:24]), (png["width"], png["height"]))
        self.assertEqual(png["meta"]["barHeight"], bu.DEFAULT_BAR_HEIGHT)
        self.assertEqual(png["height"], bu.DEFAULT_BAR_HEIGHT + 2 * bu.BARCODE_PAD_Y)

    def test_barcode_independent_bar_height(self) -> None:
        short = bu.generate("DUCK-2026", kind="barcode", bar_height=40)
        tall = bu.generate("DUCK-2026", kind="barcode", bar_height=160)
        self.assertEqual(short["width"], tall["width"])
        self.assertEqual(short["height"], 40 + 2 * bu.BARCODE_PAD_Y)
        self.assertEqual(tall["height"], 160 + 2 * bu.BARCODE_PAD_Y)
        self.assertEqual(bu.resolve_bar_height("1"), bu.MIN_BAR_HEIGHT)
        self.assertEqual(bu.resolve_bar_height(9999), bu.MAX_BAR_HEIGHT)
        with self.assertRaises(bu.CodeError):
            bu.resolve_bar_height("abc")

        svg = bu.generate("DUCK-2026", kind="barcode", fmt="svg", bar_height=110)
        self.assertIn('height="110" fill="#000000"', svg["data"])
        self.assertEqual(svg["height"], 110 + 2 * bu.BARCODE_PAD_Y)

    def test_validation_and_limits(self) -> None:
        self.assertEqual(bu.resolve_scale(0), bu.MIN_SCALE)
        self.assertEqual(bu.resolve_scale(999), bu.MAX_SCALE)
        self.assertEqual(bu.resolve_border(-3, 4), bu.MIN_BORDER)
        self.assertEqual(bu.resolve_border(999, 4), bu.MAX_BORDER)
        self.assertEqual(bu.resolve_color("#abc", "dark", "#000000"), "#AABBCC")
        self.assertEqual(bu.resolve_error("m"), "M")
        self.assertEqual(bu.resolve_kind("1d"), "barcode")
        with self.assertRaises(bu.CodeError):
            bu.resolve_color("red;}" , "dark", "#000000")
        with self.assertRaises(bu.CodeError):
            bu.validate_text("   ", bu.MAX_TEXT_CHARS)
        with self.assertRaises(bu.CodeError):
            bu.generate("x" * (bu.MAX_TEXT_CHARS + 1))
        with self.assertRaises(bu.CodeError):
            bu.generate("x" * (bu.MAX_BARCODE_CHARS + 1), kind="barcode")
        with self.assertRaises(bu.CodeError):
            bu.generate("ABC", kind="barcode", sym="itf")
        with self.assertRaises(bu.CodeError):
            bu.generate("DUCK", dark="#000000", light="#000000")
        with self.assertRaises(bu.CodeError):
            bu.resolve_symbol("unknown")
        with self.assertRaises(bu.CodeError):
            bu.resolve_format("jpeg")
        with self.assertRaises(bu.CodeError):
            bu.resolve_error("X")

    def test_svg_text_escaped(self) -> None:
        result = bu.generate("A&B<C>", kind="barcode", fmt="svg", show_text=True)
        self.assertIn("A&amp;B&lt;C&gt;", result["data"])
        self.assertNotIn("<C>", result["data"])


class CodeApiTest(unittest.TestCase):
    """WSGI 接口测试。"""

    def setUp(self) -> None:
        self.app = load_wsgi_app().app

    def test_defaults_and_generate_post(self) -> None:
        status, _, body = run_wsgi(self.app, make_environ(query="action=defaults"))
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["success"])
        self.assertEqual(payload["data"]["limits"]["maxScale"], bu.MAX_SCALE)

        body_bytes = json.dumps({
            "action": "generate", "kind": "qr", "text": "冲鸭",
            "format": "png", "error": "Q", "scale": 3,
        }).encode("utf-8")
        status, _, body = run_wsgi(self.app, make_environ("POST", body=body_bytes))
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["success"])
        data = payload["data"]
        self.assertEqual(data["imageEncoding"], "base64")
        self.assertEqual(base64.b64decode(data["image"])[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn("action=download", data["download_url"])
        self.assertTrue(data["filename"].endswith(".png"))

    def test_download_binary_and_svg_get(self) -> None:
        status, headers, body = run_wsgi(self.app, make_environ(
            query="action=download&kind=barcode&text=HELLO-123&sym=code128&format=png"))
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertIn("attachment;", headers.get("Content-Disposition", ""))
        self.assertEqual(body[:8], b"\x89PNG\r\n\x1a\n")

        status, _, body = run_wsgi(self.app, make_environ(
            query="action=generate&kind=barcode&text=HELLO-123&format=svg&show_text=1"))
        self.assertEqual(status, 200)
        data = json.loads(body)["data"]
        self.assertEqual(data["format"], "svg")
        self.assertEqual(data["imageEncoding"], "plain")
        self.assertIn("<svg", data["image"])
        self.assertIn("HELLO-123", data["image"])
        # SVG 开启可读文字时额外增加 20px 文本区
        self.assertEqual(data["height"], bu.DEFAULT_BAR_HEIGHT + 2 * bu.BARCODE_PAD_Y + 20)
        self.assertIn("bar_height=", data["download_url"])

        status, _, body = run_wsgi(self.app, make_environ(
            query="action=generate&kind=barcode&text=HELLO-123&bar_height=150"))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["data"]["height"], 150 + 2 * bu.BARCODE_PAD_Y)

    def test_errors_host_and_payload_limit(self) -> None:
        status, _, body = run_wsgi(self.app, make_environ("POST", body=b'{"action":"generate","kind":"qr","text":""}'))
        self.assertFalse(json.loads(body)["success"])

        status, _, body = run_wsgi(self.app, make_environ(query="action=unknown"))
        self.assertFalse(json.loads(body)["success"])

        status, _, body = run_wsgi(self.app, make_environ(addr="192.168.1.9"))
        self.assertEqual(json.loads(body)["code"], "403")

        big = b"x" * (load_wsgi_app().MAX_REQUEST_BYTES + 1)
        status, _, body = run_wsgi(self.app, make_environ("POST", body=big))
        self.assertEqual(status, 413)
        self.assertFalse(json.loads(body)["success"])


class CliAndWebTest(unittest.TestCase):
    """CLI 与 Web 资源契约测试。"""

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        venv_python = os.path.join(PROJECT_ROOT, ".venv", "Scripts", "python.exe")
        python = venv_python if os.path.exists(venv_python) else sys.executable
        return subprocess.run(
            [python, CLI_CODE_PATH, *args],
            capture_output=True, text=True, encoding="utf-8",
        )

    def test_cli_help_no_side_effects(self) -> None:
        for flag in ("-h", "--help"):
            proc = self._run_cli(flag)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("duck-code", proc.stdout)
            self.assertEqual(proc.stderr, "")

    def test_cli_generate_and_list(self) -> None:
        proc = self._run_cli("list")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("code128", proc.stdout)

        proc = self._run_cli("qr", "https://example.com", "-f", "svg", "--error", "H")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("<svg", proc.stdout)

        proc = self._run_cli("barcode", "HELLO-123", "--sym", "code128", "-f", "svg", "--show-text")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("<svg", proc.stdout)
        self.assertIn("HELLO-123", proc.stdout)

        proc = self._run_cli("barcode", "HELLO-123", "--bar-height", "140", "--json")
        self.assertEqual(proc.returncode, 0)
        info = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(info["height"], 140 + 2 * bu.BARCODE_PAD_Y)

        proc = self._run_cli("qr", "BAD", "--error", "Z")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("error:", proc.stderr)

    def test_cli_output_file(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "sub", "qr.png")
            proc = self._run_cli("qr", "DUCK", "-o", out, "--json")
            self.assertEqual(proc.returncode, 0)
            self.assertTrue(os.path.exists(out))
            with open(out, "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
            info = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(info["output"], os.path.abspath(out))

    def test_web_assets_and_registration(self) -> None:
        with open(WEB_PAGE_PATH, "r", encoding="utf-8") as f:
            page = f.read()
        parser = AssetParser()
        parser.feed(page)
        for asset in parser.assets:
            target = os.path.normpath(os.path.join(os.path.dirname(WEB_PAGE_PATH), asset))
            self.assertTrue(os.path.exists(target), "缺失静态资源: %s" % asset)
        self.assertIn("data-topbar", page)
        self.assertIn('id="inpBarHeight"', page)
        self.assertIn("code_api.py", open(WEB_JS_PATH, encoding="utf-8").read())
        self.assertIn("--bc-accent", open(WEB_CSS_PATH, encoding="utf-8").read())
        self.assertIn('data-theme="dark"', open(WEB_CSS_PATH, encoding="utf-8").read())
        config = open(INDEX_CONFIG_PATH, encoding="utf-8").read()
        self.assertIn("pages/barcode.html", config)
        self.assertIn("duck-code", config)


if __name__ == "__main__":
    unittest.main()
