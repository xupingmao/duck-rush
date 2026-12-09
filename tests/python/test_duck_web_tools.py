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

    def test_restart_stops_old_server_before_starting(self) -> None:
        opened: List[str] = []
        with patch.object(mod, "stop_existing_server", return_value=True) as stop, \
                patch.object(mod, "is_port_in_use", return_value=False), \
                patch.object(mod, "start_http_server", return_value=object()) as start, \
                patch.object(mod, "open_browser", side_effect=record_opened(opened)), \
                patch.object(mod, "_stop_server"), \
                patch.object(mod.time, "sleep", side_effect=KeyboardInterrupt), \
                patch.object(sys, "argv", ["duck-web-tools.py", "--restart", "--port", "8123"]):
            rc = mod.main()
        self.assertEqual(rc, 0)
        stop.assert_called_once_with(8123)
        start.assert_called_once_with(8123, extra_args=[])
        self.assertEqual(opened, ["http://localhost:8123/index.html"])

    def test_restart_aborts_when_old_server_cannot_be_stopped(self) -> None:
        with patch.object(mod, "stop_existing_server", return_value=False) as stop, \
                patch.object(mod, "start_http_server") as start, \
                patch.object(mod, "open_browser") as browser, \
                patch.object(sys, "argv", ["duck-web-tools.py", "--restart", "--port", "8123"]):
            rc = mod.main()
        self.assertEqual(rc, 1)
        stop.assert_called_once_with(8123)
        start.assert_not_called()
        browser.assert_not_called()

    def test_restart_rejected_in_file_mode(self) -> None:
        with patch.object(mod, "stop_existing_server") as stop, \
                patch.object(mod, "open_browser") as browser, \
                patch.object(sys, "argv", ["duck-web-tools.py", "--restart", "--file"]):
            rc = mod.main()
        self.assertEqual(rc, 2)
        stop.assert_not_called()
        browser.assert_not_called()

    def test_stop_existing_server_terminates_duck_server(self) -> None:
        with patch.object(mod, "find_server_pids", return_value=[4242]), \
                patch.object(mod, "read_command_line", return_value="python duck-server.py --port 8000"), \
                patch.object(mod, "terminate_server_process") as terminate, \
                patch.object(mod, "wait_for_port_release", return_value=True):
            result = mod.stop_existing_server(8000)
        self.assertTrue(result)
        terminate.assert_called_once_with(4242)

    def test_stop_existing_server_refuses_foreign_process(self) -> None:
        with patch.object(mod, "find_server_pids", return_value=[9999]), \
                patch.object(mod, "read_command_line", return_value="nginx: master process"), \
                patch.object(mod, "terminate_server_process") as terminate:
            result = mod.stop_existing_server(8000)
        self.assertFalse(result)
        terminate.assert_not_called()

    def test_parse_windows_netstat_pids(self) -> None:
        text = (
            "  Proto  Local Address          Foreign Address        State           PID\n"
            "  TCP    0.0.0.0:8000           0.0.0.0:0              LISTENING       4242\n"
            "  TCP    [::]:8000              [::]:0                 LISTENING       4242\n"
            "  TCP    0.0.0.0:8001           0.0.0.0:0              LISTENING       1111\n"
            "  TCP    127.0.0.1:5555         127.0.0.1:8000         ESTABLISHED     9999\n"
        )
        self.assertEqual(mod.parse_windows_netstat_pids(text, 8000), [4242])

    def test_parse_lsof_and_ss_pids(self) -> None:
        self.assertEqual(mod.parse_lsof_pids("4242\n4242\n9999\n"), [4242, 9999])
        ss_text = (
            'LISTEN 0 128 0.0.0.0:8000 0.0.0.0:* users:(("python.exe",pid=4242,fd=3))\n'
            'LISTEN 0 128 0.0.0.0:8001 0.0.0.0:* users:(("python.exe",pid=7777,fd=3))\n'
        )
        self.assertEqual(mod.parse_ss_pids(ss_text, 8000), [4242])

    def test_is_duck_server_command(self) -> None:
        self.assertTrue(mod.is_duck_server_command(
            "C:\\Python\\python.exe D:\\web-tools\\duck-server.py --port 8000"))
        self.assertTrue(mod.is_duck_server_command("python -m server.duck_server --port 8000"))
        self.assertFalse(mod.is_duck_server_command("nginx: master process"))
        self.assertFalse(mod.is_duck_server_command(""))


if __name__ == "__main__":
    unittest.main()
