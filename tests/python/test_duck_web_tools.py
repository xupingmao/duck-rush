# -*- coding: utf-8 -*-
"""duck-web-tools 启动器单元测试（仅依赖标准库）。

直接运行: python tests/python/test_duck_web_tools.py
"""

import importlib.util
import os
import socket
import sys
import tempfile
import unittest
from typing import Any, List
from unittest.mock import call, patch

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
HERE = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")
SCRIPT = os.path.join(HERE, "duck-web-tools.py")

from duck_utils.server import server_launcher  # noqa: E402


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
    def setUp(self) -> None:
        # 隔离本机 token 文件，保证 URL 断言确定性
        patcher = patch.object(mod.auth_util, "read_token_file", return_value="")
        patcher.start()
        self.addCleanup(patcher.stop)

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

    def test_occupied_port_appends_token_from_file(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        opened: List[str] = []
        try:
            with patch.object(mod.auth_util, "read_token_file",
                              return_value="file-token-123456"), \
                    patch.object(mod, "open_browser", side_effect=record_opened(opened)), \
                    patch.object(mod, "start_http_server") as start, \
                    patch.object(sys, "argv", ["duck-web-tools.py", "--port", str(port)]):
                rc = mod.main()
            self.assertEqual(rc, 0)
            self.assertEqual(opened,
                             ["http://localhost:%d/index.html?token=file-token-123456" % port])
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
        fake_proc = type("P", (), {"pid": 6000})()
        with patch.object(mod, "stop_existing_server", return_value=True) as stop, \
                patch.object(mod, "is_port_in_use", return_value=False), \
                patch.object(mod, "start_http_server", return_value=fake_proc) as start, \
                patch.object(mod, "open_browser", side_effect=record_opened(opened)), \
                patch.object(mod, "write_pid_file") as write_pid, \
                patch.object(mod, "_stop_server"), \
                patch.object(mod.time, "sleep", side_effect=KeyboardInterrupt), \
                patch.object(sys, "argv", ["duck-web-tools.py", "restart", "--port", "8123"]):
            rc = mod.main()
        self.assertEqual(rc, 0)
        stop.assert_called_once_with(8123)
        start.assert_called_once_with(8123, extra_args=[])
        self.assertEqual(opened, ["http://localhost:8123/index.html"])
        # 启动器把自己的 PID 与服务器 PID 一起写入 PID 文件
        write_pid.assert_called_once_with(8123, os.getpid(), 6000)

    def test_launcher_stays_resident_and_writes_own_and_server_pid(self) -> None:
        # 启动后进入常驻循环，把启动器自身 PID 与服务器 PID 写入文件；Ctrl+C 时清理服务器
        opened: List[str] = []
        fake_proc = type("P", (), {"pid": 6001})()
        with patch.object(mod, "is_port_in_use", return_value=False), \
                patch.object(mod, "start_http_server", return_value=fake_proc), \
                patch.object(mod, "open_browser", side_effect=record_opened(opened)), \
                patch.object(mod, "write_pid_file") as write_pid, \
                patch.object(mod, "_stop_server") as stop_server, \
                patch.object(mod.time, "sleep", side_effect=KeyboardInterrupt), \
                patch.object(sys, "argv", ["duck-web-tools.py", "--port", "8123"]):
            rc = mod.main()
        self.assertEqual(rc, 0)
        write_pid.assert_called_once_with(8123, os.getpid(), 6001)
        stop_server.assert_called_once_with()  # Ctrl+C 清理服务器
        self.assertEqual(opened, ["http://localhost:8123/index.html"])

    def test_browser_failure_stops_newly_started_server(self) -> None:
        # 浏览器打开失败时应清理刚启动的服务器，避免残留后台进程
        with patch.object(mod, "is_port_in_use", return_value=False), \
                patch.object(mod, "start_http_server", return_value=object()), \
                patch.object(mod, "open_browser", return_value=False), \
                patch.object(mod, "_stop_server") as stop_server, \
                patch.object(sys, "argv", ["duck-web-tools.py", "--port", "8123"]):
            rc = mod.main()
        self.assertEqual(rc, 1)
        stop_server.assert_called_once_with()

    def test_restart_aborts_when_old_server_cannot_be_stopped(self) -> None:
        with patch.object(mod, "stop_existing_server", return_value=False) as stop, \
                patch.object(mod, "start_http_server") as start, \
                patch.object(mod, "open_browser") as browser, \
                patch.object(sys, "argv", ["duck-web-tools.py", "restart", "--port", "8123"]):
            rc = mod.main()
        self.assertEqual(rc, 1)
        stop.assert_called_once_with(8123)
        start.assert_not_called()
        browser.assert_not_called()

    def test_restart_rejected_in_file_mode(self) -> None:
        with patch.object(mod, "stop_existing_server") as stop, \
                patch.object(mod, "open_browser") as browser, \
                patch.object(sys, "argv", ["duck-web-tools.py", "restart", "--file"]):
            rc = mod.main()
        self.assertEqual(rc, 2)
        stop.assert_not_called()
        browser.assert_not_called()

    def test_stop_existing_server_terminates_duck_server(self) -> None:
        # PID 文件不可用（返回空 PidInfo），回退到端口扫描路径
        with patch.object(mod, "read_pid_file", return_value=mod.PidInfo(None, None)), \
                patch.object(mod, "find_server_pids", return_value=[4242]), \
                patch.object(mod, "read_command_line", return_value="python duck-server.py --port 8000"), \
                patch.object(mod, "terminate_server_process") as terminate, \
                patch.object(mod, "wait_for_port_release", return_value=True):
            result = mod.stop_existing_server(8000)
        self.assertTrue(result)
        terminate.assert_called_once_with(4242)

    def test_stop_existing_server_refuses_foreign_process(self) -> None:
        with patch.object(mod, "read_pid_file", return_value=mod.PidInfo(None, None)), \
                patch.object(mod, "find_server_pids", return_value=[9999]), \
                patch.object(mod, "read_command_line", return_value="nginx: master process"), \
                patch.object(mod, "terminate_server_process") as terminate:
            result = mod.stop_existing_server(8000)
        self.assertFalse(result)
        terminate.assert_not_called()

    def test_pid_file_write_read_remove(self) -> None:
        # 用临时目录隔离 PID 文件，验证写-读-删完整链路（两个 PID）
        with tempfile.TemporaryDirectory() as tmpdir:
            pid_path = os.path.join(tmpdir, "server-8123.pid")
            with patch.object(mod, "get_pid_file_path", return_value=pid_path):
                self.assertEqual(mod.read_pid_file(8123), mod.PidInfo(None, None))
                mod.write_pid_file(8123, 4321, 5555)
                self.assertEqual(mod.read_pid_file(8123), mod.PidInfo(4321, 5555))
                with open(pid_path, "r") as f:
                    content = f.read()
                self.assertIn("launcher=4321", content)
                self.assertIn("server=5555", content)
                mod.remove_pid_file(8123)
                self.assertEqual(mod.read_pid_file(8123), mod.PidInfo(None, None))
                # 重复删除不报错
                mod.remove_pid_file(8123)

    def test_read_pid_file_accepts_legacy_single_pid(self) -> None:
        # 旧格式：单个纯数字，视为 launcher 候选（终止时按命令行判定角色）
        with tempfile.TemporaryDirectory() as tmpdir:
            pid_path = os.path.join(tmpdir, "server-8123.pid")
            with open(pid_path, "w") as f:
                f.write("4321\n")
            with patch.object(mod, "get_pid_file_path", return_value=pid_path):
                info = mod.read_pid_file(8123)
        self.assertEqual(info, mod.PidInfo(4321, None))
        self.assertEqual(info.candidates(), [4321])

    def test_read_pid_file_rejects_invalid_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            pid_path = os.path.join(tmpdir, "server-8123.pid")
            with open(pid_path, "w") as f:
                f.write("not-a-pid")
            with patch.object(mod, "get_pid_file_path", return_value=pid_path):
                self.assertEqual(mod.read_pid_file(8123), mod.PidInfo(None, None))

    def test_pid_info_candidates_dedup_and_filter(self) -> None:
        info = mod.PidInfo(4242, 5555)
        self.assertEqual(info.candidates(), [4242, 5555])
        # 两个 PID 相同只保留一个；非正数被过滤
        self.assertEqual(mod.PidInfo(4242, 4242).candidates(), [4242])
        self.assertEqual(mod.PidInfo(0, -1).candidates(), [])

    def test_get_pid_file_path_per_port(self) -> None:
        p1 = mod.get_pid_file_path(8000)
        p2 = mod.get_pid_file_path(3000)
        self.assertNotEqual(p1, p2)
        self.assertTrue(p1.endswith("server-8000.pid"))
        self.assertTrue(p2.endswith("server-3000.pid"))

    def test_stop_existing_server_kills_both_launcher_and_server(self) -> None:
        # PID 文件同时命中启动器与服务器且都存活：两个进程都要终止，不做端口扫描
        with patch.object(mod, "read_pid_file", return_value=mod.PidInfo(4242, 5555)), \
                patch.object(mod, "is_process_alive", return_value=True), \
                patch.object(mod, "read_command_line",
                             side_effect=lambda pid: "python duck-web-tools.py --port 8000"
                             if pid == 4242 else "python duck-server.py --port 8000"), \
                patch.object(mod, "terminate_server_process") as terminate, \
                patch.object(mod, "wait_for_port_release", return_value=True), \
                patch.object(mod, "remove_pid_file") as remove, \
                patch.object(mod, "find_server_pids") as scan:
            result = mod.stop_existing_server(8000)
        self.assertTrue(result)
        self.assertEqual(terminate.call_args_list, [call(4242), call(5555)])
        remove.assert_called_once_with(8000)
        scan.assert_not_called()

    def test_stop_existing_server_accepts_legacy_server_pid(self) -> None:
        # 兼容旧格式：PID 文件只记录服务器子进程 PID，同样能终止
        with patch.object(mod, "read_pid_file", return_value=mod.PidInfo(4242, None)), \
                patch.object(mod, "is_process_alive", return_value=True), \
                patch.object(mod, "read_command_line", return_value="python duck-server.py --port 8000"), \
                patch.object(mod, "terminate_server_process") as terminate, \
                patch.object(mod, "wait_for_port_release", return_value=True), \
                patch.object(mod, "remove_pid_file"), \
                patch.object(mod, "find_server_pids") as scan:
            result = mod.stop_existing_server(8000)
        self.assertTrue(result)
        terminate.assert_called_once_with(4242)
        scan.assert_not_called()

    def test_stop_existing_server_scans_if_port_still_busy_after_kill(self) -> None:
        # 两个 PID 都终止后端口未释放：回退端口扫描补杀
        with patch.object(mod, "read_pid_file", return_value=mod.PidInfo(4242, 5555)), \
                patch.object(mod, "is_process_alive", return_value=True), \
                patch.object(mod, "read_command_line",
                             side_effect=lambda pid: "python duck-web-tools.py --port 8000"
                             if pid in (4242, 5555) else "python duck-server.py --port 8000"), \
                patch.object(mod, "terminate_server_process"), \
                patch.object(mod, "wait_for_port_release", return_value=False), \
                patch.object(mod, "remove_pid_file"), \
                patch.object(mod, "find_server_pids", return_value=[7777]) as scan, \
                patch.object(mod, "_kill_pids_and_wait", side_effect=[False, True]) as kill_wait:
            result = mod.stop_existing_server(8000)
        self.assertTrue(result)
        scan.assert_called_once_with(8000)
        # 第一次终止 PID 文件中的进程未释放端口，第二次在端口扫描补杀成功
        self.assertEqual(kill_wait.call_count, 2)
        kill_wait.assert_any_call(8000, [7777], "7777")

    def test_stop_existing_server_cleans_stale_pid_file_then_scans(self) -> None:
        # PID 文件记录的进程已退出：清理残留文件，回退端口扫描
        with patch.object(mod, "read_pid_file", return_value=mod.PidInfo(4242, None)), \
                patch.object(mod, "is_process_alive", return_value=False), \
                patch.object(mod, "remove_pid_file") as remove, \
                patch.object(mod, "find_server_pids", return_value=[]) as scan:
            result = mod.stop_existing_server(8000)
        self.assertTrue(result)
        remove.assert_called_once_with(8000)
        scan.assert_called_once_with(8000)

    def test_stop_existing_server_rejects_foreign_pid_file(self) -> None:
        # PID 文件命中的进程不是我们的：不终止、清理文件
        with patch.object(mod, "read_pid_file", return_value=mod.PidInfo(9999, None)), \
                patch.object(mod, "is_process_alive", return_value=True), \
                patch.object(mod, "read_command_line", return_value="nginx: master process"), \
                patch.object(mod, "terminate_server_process") as terminate, \
                patch.object(mod, "remove_pid_file") as remove, \
                patch.object(mod, "find_server_pids", return_value=[]):
            result = mod.stop_existing_server(8000)
        self.assertTrue(result)
        terminate.assert_not_called()
        remove.assert_called_once_with(8000)

    def test_start_http_server_does_not_write_pid_file(self) -> None:
        # PID 文件由 main 写入启动器/服务器 PID，start_http_server 自身不写
        fake_proc = type("P", (), {"pid": 5555})()
        with patch.object(mod, "_server_process", None), \
                patch.object(mod, "_server_port", None), \
                patch.object(server_launcher.subprocess, "Popen", return_value=fake_proc), \
                patch.object(server_launcher, "wait_for_server", return_value=True), \
                patch.object(mod, "write_pid_file") as write:
            proc = mod.start_http_server(8123)
        self.assertIs(proc, fake_proc)
        write.assert_not_called()

    def test_terminate_uses_force_without_tree_kill_on_windows(self) -> None:
        # 后台 python 服务无窗口，温和 taskkill 不生效；显式 PID 逐个终止，不依赖 /T 进程树
        with patch.object(mod.platform, "system", return_value="Windows"), \
                patch.object(mod, "_run_command") as run:
            mod.terminate_server_process(4242)
        run.assert_called_once_with(["taskkill", "/F", "/PID", "4242"])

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

    def test_is_duck_web_tools_command(self) -> None:
        self.assertTrue(mod.is_duck_web_tools_command(
            "C:\\Python\\python.exe D:\\web-tools\\duck-web-tools.py --port 8000"))
        self.assertTrue(mod.is_duck_web_tools_command(
            "python duck-web-tools.py restart --port 3000"))
        self.assertFalse(mod.is_duck_web_tools_command("python duck-server.py --port 8000"))
        self.assertFalse(mod.is_duck_web_tools_command("nginx: master process"))


if __name__ == "__main__":
    unittest.main()
