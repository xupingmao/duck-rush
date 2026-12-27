"""SVG 编辑器 Web 页面与静态资源契约测试（纯前端工具，无后端接口）。"""
import html.parser
import http.client
import json
import os
import re
import socket
import time
import unittest
from typing import Any, Dict, List

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
WEB_TOOLS = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")
PAGE_PATH = os.path.join(WEB_TOOLS, "pages", "svg-editor.html")
CONFIG_PATH = os.path.join(WEB_TOOLS, "js", "index.config.js")


class AssetCollector(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.refs: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Any]) -> None:
        if tag not in ("link", "script"):
            return
        for name, value in attrs:
            if name in ("href", "src") and value and not value.startswith(("http:", "https:", "data:")):
                self.refs.append(value)


class SvgEditorWebTest(unittest.TestCase):
    def test_page_asset_paths_exist(self) -> None:
        with open(PAGE_PATH, "r", encoding="utf-8") as fp:
            content = fp.read()
        collector = AssetCollector()
        collector.feed(content)
        self.assertGreaterEqual(len(collector.refs), 4)
        page_dir = os.path.dirname(PAGE_PATH)
        for ref in collector.refs:
            resolved = os.path.normpath(os.path.join(page_dir, ref))
            self.assertTrue(os.path.isfile(resolved), "静态资源不存在: %s -> %s" % (ref, resolved))
        self.assertIn("../js/svg-editor-core.js", collector.refs)
        self.assertIn("../js/svg-editor.js", collector.refs)
        self.assertIn("../js/components/topbar.js", collector.refs)
        self.assertIn("../css/svg-editor.css", collector.refs)

    def test_declarative_topbar_is_valid_json(self) -> None:
        with open(PAGE_PATH, "r", encoding="utf-8") as fp:
            content = fp.read()
        match = re.search(r"data-topbar='([^']+)'", content)
        self.assertIsNotNone(match)
        assert match is not None
        cfg = json.loads(match.group(1))
        self.assertEqual(cfg["brand"], "✏️ SVG 编辑器")
        action_ids = [a["id"] for a in cfg["actions"]]
        for expected in ("btnTheme", "btnNew", "btnOpen", "btnSource", "btnExportPng", "btnDownload"):
            self.assertIn(expected, action_ids)

    def test_registered_in_index_config(self) -> None:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fp:
            cfg = fp.read()
        self.assertIn('"pages/svg-editor.html"', cfg)
        self.assertIn('id: "svg-editor"', cfg)
        self.assertEqual(cfg.count('"pages/svg-editor.html"'), 1)


class SvgEditorHttpTest(unittest.TestCase):
    @staticmethod
    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    def test_static_resources_over_http(self) -> None:
        from duck_utils.server import duck_server as ds

        port = self._free_port()
        server = ds.DuckServer(
            host="127.0.0.1", port=port, directory=WEB_TOOLS,
            handler_class=ds.WebToolsRequestHandler,
        )
        server.start_in_thread()
        for _ in range(100):
            if server.is_running:
                break
            time.sleep(0.01)

        def fetch(path: str) -> Any:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request("GET", path)
                resp = conn.getresponse()
                return resp.status, resp.read().decode("utf-8")
            finally:
                conn.close()

        try:
            status, body = fetch("/pages/svg-editor.html")
            self.assertEqual(status, 200)
            self.assertIn('href="../css/svg-editor.css?v=', body)
            for asset in ("/css/svg-editor.css", "/js/svg-editor-core.js",
                          "/js/svg-editor.js", "/js/components/topbar.js"):
                status, text = fetch(asset + "?v=1")
                self.assertEqual(status, 200, asset)
                self.assertTrue(text)
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
