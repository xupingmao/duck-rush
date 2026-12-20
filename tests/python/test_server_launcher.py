# -*- coding: utf-8 -*-
"""duck_utils.server.server_launcher 单元测试（仅依赖标准库）。

直接运行: python tests/python/test_server_launcher.py
"""

import os
import signal
import socket
import sys
import unittest
from typing import Any, List, cast
from unittest.mock import patch

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import server_launcher as launcher  # noqa: E402


class FakeProcess:
    """足够模拟 Popen 的最小对象。"""

    def __init__(self, pid: int = 1234, poll_result: Any = None) -> None:
        self.pid = pid
        self._poll_result = poll_result
        self.signals: List[int] = []

    def poll(self) -> Any:
        return self._poll_result

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)


class ServerLauncherTest(unittest.TestCase):
    def test_build_server_command(self) -> None:
        cmd = launcher.build_server_command(
            "/tmp/duck-server.py", 8123, ["--debug-log", "--host=127.0.0.1"]
        )
        self.assertEqual(cmd[1], "/tmp/duck-server.py")
        self.assertEqual(cmd[2:4], ["--port", "8123"])
        self.assertEqual(cmd[4:], ["--debug-log", "--host=127.0.0.1"])
        self.assertEqual(cmd[0], sys.executable)

    def test_is_port_in_use(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        try:
            self.assertTrue(launcher.is_port_in_use(port))
        finally:
            listener.close()
        self.assertFalse(launcher.is_port_in_use(port))

    def test_wait_for_server_detects_exited_process(self) -> None:
        with patch.object(launcher, "is_port_in_use", return_value=False), \
                patch.object(launcher.time, "sleep") as sleep:
            self.assertFalse(
                launcher.wait_for_server(
                    8123, process=cast(Any, FakeProcess(poll_result=1)), timeout=1
                )
            )
        sleep.assert_not_called()

    def test_wait_for_server_detects_listening_port(self) -> None:
        with patch.object(launcher, "is_port_in_use", return_value=True):
            self.assertTrue(
                launcher.wait_for_server(8123, process=cast(Any, FakeProcess()), timeout=1)
            )

    def test_start_server_success(self) -> None:
        proc = FakeProcess()
        with patch.object(launcher.subprocess, "Popen", return_value=proc) as popen, \
                patch.object(launcher, "wait_for_server", return_value=True) as wait:
            result = launcher.start_server(
                8123, "/tmp/duck-server.py", cwd="/tmp", extra_args=["--debug-log"]
            )
        self.assertIs(result, proc)
        args, kwargs = popen.call_args
        self.assertEqual(args[0][2:4], ["--port", "8123"])
        self.assertEqual(kwargs["cwd"], "/tmp")
        wait.assert_called_once_with(8123, process=proc, timeout=launcher.DEFAULT_START_TIMEOUT)

    def test_start_server_stops_process_when_port_not_ready(self) -> None:
        proc = FakeProcess()
        with patch.object(launcher.subprocess, "Popen", return_value=proc), \
                patch.object(launcher, "wait_for_server", return_value=False), \
                patch.object(launcher, "stop_server") as stop:
            result = launcher.start_server(8123, "/tmp/duck-server.py")
        self.assertIsNone(result)
        stop.assert_called_once_with(proc)

    def test_start_server_handles_spawn_error(self) -> None:
        with patch.object(launcher.subprocess, "Popen", side_effect=OSError("boom")):
            self.assertIsNone(launcher.start_server(8123, "/tmp/duck-server.py"))

    def test_stop_server_posix_sends_sigterm(self) -> None:
        proc = FakeProcess()
        with patch.object(launcher.platform, "system", return_value="Linux"):
            launcher.stop_server(cast(Any, proc))
        self.assertEqual(proc.signals, [signal.SIGTERM])

    def test_stop_server_windows_uses_taskkill(self) -> None:
        proc = FakeProcess(pid=4242)
        with patch.object(launcher.platform, "system", return_value="Windows"), \
                patch.object(launcher.subprocess, "run") as run:
            launcher.stop_server(cast(Any, proc))
        run.assert_called_once_with(
            ["taskkill", "/F", "/T", "/PID", "4242"], capture_output=True
        )

    def test_stop_server_accepts_none(self) -> None:
        launcher.stop_server(None)  # 不应抛异常


if __name__ == "__main__":
    unittest.main()
