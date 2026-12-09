# -*- coding: utf-8 -*-
"""duck-web-tools 启动器单元测试（仅依赖标准库）。

直接运行: python tests/python/test_duck_web_tools.py
"""

import importlib.util
import os
import socket
import sys
import unittest
from typing import Any, List
from unittest.mock import patch

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
HERE = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")
SCRIPT = os.path.join(HERE, "duck-web-tools.py")


def load_mod() -> Any:
    """以 importlib 加载带连字符的启动器脚本。"""
    spec = importlib.util.spec_from_file_location("duck_web_tools_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mod = load_mod()


def record_opened(opened: List[str]) -> Any:
    """构造一个记录 URL 并返回成功的浏览器打开桩。"""
    def record(url: str) -> bool:
        opened.append(url)
        return True
    return record


class DuckWebToolsTest(unittest.TestCase):
    def test_is_port_in_use(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        try:
            self.assertTrue(mod.is_port_in_use(port))
        finally:
            listener.close()
        self.assertFalse(mod.is_port_in_use(port))

    def test_occupied_port_opens_browser_without_starting_server(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        opened: List[str] = []
        try:
            with patch.object(mod, "open_browser", side_effect=record_opened(opened)), \
                    patch.object(mod, "start_http_server") as start, \
                    patch.object(sys, "argv", ["duck-web-tools.py", "--port", str(port)]):
                rc = mod.main()
            self.assertEqual(rc, 0)
            self.assertEqual(opened, ["http://localhost:%d/index.html" % port])
            start.assert_not_called()
        finally:
            listener.close()

    def test_file_mode_still_available(self) -> None:
        opened: List[str] = []
        with patch.object(mod, "open_browser", side_effect=record_opened(opened)), \
                patch.object(mod, "start_http_server") as start, \
                patch.object(sys, "argv", ["duck-web-tools.py", "--file"]):
            rc = mod.main()
        self.assertEqual(rc, 0)
        self.assertTrue(opened[0].startswith("file://"))
        start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
