# -*- coding: utf-8 -*-
"""duck-md 启动器单元测试（仅依赖标准库）。

直接运行: python tests/python/test_duck_md.py
"""

import importlib.util
import io
import os
import socket
import unittest
from typing import Any, List
from unittest.mock import patch

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
HERE = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")
SCRIPT = os.path.join(HERE, "duck-md.py")


def load_mod() -> Any:
    """以 importlib 加载带连字符的启动器脚本。"""
    spec = importlib.util.spec_from_file_location("duck_md_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mod = load_mod()


def record_opened(opened: List[str]) -> Any:
    def record(url: str) -> bool:
        opened.append(url)
        return True
    return record


class DuckMdTest(unittest.TestCase):
    def test_build_editor_url_encodes_current_dir(self) -> None:
        url = mod.build_editor_url(8000, r"C:\notes\我的文档")
        self.assertTrue(url.startswith("http://localhost:8000/pages/markdown.html?"))
        self.assertIn("path=C%3A%5Cnotes%5C%E6%88%91%E7%9A%84%E6%96%87%E6%A1%A3", url)

    def test_occupied_port_opens_editor_with_cwd(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        opened: List[str] = []
        try:
            with patch.object(mod, "open_browser", side_effect=record_opened(opened)), \
                    patch.object(mod, "start_http_server") as start, \
                    patch.object(mod.os, "getcwd", return_value=r"C:\notes"):
                rc = mod.main(["--port", str(port)])
            self.assertEqual(rc, 0)
            self.assertEqual(opened, ["http://localhost:%d/pages/markdown.html?path=C%%3A%%5Cnotes" % port])
            start.assert_not_called()
        finally:
            listener.close()

    def test_help_has_no_side_effects(self) -> None:
        with patch.object(mod, "open_browser") as browser, \
                patch.object(mod, "start_http_server") as start, \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            with self.assertRaises(SystemExit) as caught:
                mod.main(["--help"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("duck-md", out.getvalue())
        browser.assert_not_called()
        start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
