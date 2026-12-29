# -*- coding: utf-8 -*-
"""Web 终端会话层与 HTTP 路由测试。

覆盖：限额与参数夹逼、cwd 无根目录限制、输入归一化、有界缓冲与增量轮询、
访问控制、进程内路由分发，以及真实 HTTP 服务的端到端链路。

直接运行: python tests/python/test_terminal_util.py
"""

import base64
import http.client
import json
import os
import socket
import sys
import threading
import time
import unittest
from typing import Any, Dict, List, Optional
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
WEB_TOOLS_DIR = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")

from duck_utils.server import duck_server, terminal_pty, terminal_util


class FakeTransport(terminal_pty.PtyTransport):
    """可编排输出的假传输层，便于确定性地测试会话逻辑。"""

    backend = "pty"

    def __init__(self, chunks: Optional[List[bytes]] = None) -> None:
        self.inbox: List[bytes] = []
        self.chunks: List[bytes] = list(chunks or [])
        self.resizes: List[tuple] = []
        self.closed = False
        self._cond = threading.Condition()
        self._signal = False

    def push(self, data: bytes) -> None:
        with self._cond:
            self.chunks.append(data)
            self._signal = True
            self._cond.notify_all()

    def read_chunk(self, size: int) -> bytes:
        while True:
            with self._cond:
                if self.chunks:
                    return self.chunks.pop(0)
                if self.closed and not self._signal:
                    return b""
                self._signal = False
                self._cond.wait(0.05)

    def write(self, data: bytes) -> None:
        self.inbox.append(data)

    def resize(self, cols: int, rows: int) -> None:
        self.resizes.append((cols, rows))

    def returncode(self) -> Optional[int]:
        return 0 if self.closed else None

    def close(self) -> None:
        self.closed = True
        with self._cond:
            self._signal = True
            self._cond.notify_all()


class ReqStub:
    def __init__(self, path: str, host: str = "127.0.0.1") -> None:
        self.path = path
        self.client_address = (host, 12345)


class TerminalUtilTest(unittest.TestCase):
    def setUp(self) -> None:
        terminal_util._manager = None

    def tearDown(self) -> None:
        if terminal_util._manager is not None:
            terminal_util._manager.close_all()
        terminal_util._manager = None

    def test_clamp_and_parse(self) -> None:
        self.assertEqual(terminal_util.clamp_int("abc", 80, 20, 300), 80)
        self.assertEqual(terminal_util.clamp_int("1", 80, 20, 300), 20)
        self.assertEqual(terminal_util.clamp_int("999", 80, 20, 300), 300)
        self.assertEqual(terminal_util.clamp_float("0", 5.0, 0.1, 10.0), 0.1)
        self.assertEqual(terminal_util.clamp_float("x", 5.0, 0.1, 10.0), 5.0)
        self.assertEqual(terminal_util.parse_json_body(b""), {})
        self.assertEqual(terminal_util.parse_json_body(b'{"a":1}'), {"a": 1})
        with self.assertRaises(terminal_util.TerminalError):
            terminal_util.parse_json_body(b"not-json")
        with self.assertRaises(terminal_util.TerminalError):
            terminal_util.parse_json_body(b"[]")
        with self.assertRaises(terminal_util.TerminalError) as ctx:
            terminal_util.parse_json_body(b"x" * (terminal_util.MAX_REQUEST_BYTES + 1))
        self.assertEqual(ctx.exception.code, 413)

    def test_decode_input_and_normalize(self) -> None:
        self.assertEqual(terminal_util.decode_input({"data": "你好"}), "你好".encode("utf-8"))
        raw = b"\x1b[A\r"
        encoded = base64.b64encode(raw).decode("ascii")
        self.assertEqual(terminal_util.decode_input({"data_b64": encoded}),
                         terminal_util.normalize_input(raw))
        if os.name == "nt":
            self.assertEqual(terminal_util.normalize_input(b"echo hi\r", "pipe"), b"echo hi\r\n")
            self.assertEqual(terminal_util.normalize_input(b"echo hi\r\n", "pipe"), b"echo hi\r\n")
            # ConPTY 按键流以单独 CR 作为 Enter，不得转成 CRLF
            self.assertEqual(terminal_util.normalize_input(b"echo hi\r", "conpty"), b"echo hi\r")
            self.assertEqual(terminal_util.decode_input({"data": "echo hi\r"}, "conpty"), b"echo hi\r")
        else:
            self.assertEqual(terminal_util.normalize_input(b"echo hi\r"), b"echo hi\r")
        with self.assertRaises(terminal_util.TerminalError):
            terminal_util.decode_input({})
        with self.assertRaises(terminal_util.TerminalError) as ctx:
            terminal_util.decode_input({"data": "a" * (terminal_util.MAX_INPUT_BYTES + 1)})
        self.assertEqual(ctx.exception.code, 413)
        with self.assertRaises(terminal_util.TerminalError):
            terminal_util.decode_input({"data_b64": "!!!"})

    def test_resolve_cwd_without_root_restriction(self) -> None:
        root = PROJECT_ROOT
        outside = os.path.realpath(os.path.dirname(root))
        self.assertEqual(terminal_util.resolve_cwd("", root), root)
        self.assertEqual(terminal_util.resolve_cwd("tests", root),
                         os.path.realpath(os.path.join(root, "tests")))
        # 不再限制在允许根目录内：任意存在的绝对路径与 ~ 路径均可作为初始目录
        self.assertEqual(terminal_util.resolve_cwd(outside, root), outside)
        self.assertEqual(terminal_util.resolve_cwd("~", root),
                         os.path.realpath(os.path.expanduser("~")))
        with self.assertRaises(terminal_util.TerminalError) as ctx:
            terminal_util.resolve_cwd("definitely-not-exists-dir-xyz", root)
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(terminal_util.TerminalError):
            terminal_util.resolve_cwd("a\0b", root)
        with self.assertRaises(terminal_util.TerminalError) as ctx:
            terminal_util.resolve_cwd("x" * (terminal_util.MAX_CWD_BYTES + 1), root)
        self.assertEqual(ctx.exception.code, 400)

    def test_session_poll_and_overflow(self) -> None:
        transport = FakeTransport([b"hello ", b"world"])
        session = terminal_util.TerminalSession("s1", transport, PROJECT_ROOT, "cmd", 100, 28)
        result = session.poll(0, 0.5)
        self.assertEqual(base64.b64decode(result["data_b64"]), b"hello world")
        self.assertEqual(result["seq"], 11)
        self.assertFalse(result["exited"])
        # 游标之后无新输出，短超时返回空串
        empty = session.poll(result["seq"], 0.1)
        self.assertEqual(base64.b64decode(empty["data_b64"]), b"")
        self.assertEqual(session.write(b"echo hi\r"), 11)
        self.assertEqual(transport.inbox, [b"echo hi\r"])
        transport.push(b"done")
        more = session.poll(11, 0.5)
        self.assertEqual(base64.b64decode(more["data_b64"]), b"done")
        session.resize(120, 30)
        self.assertEqual(transport.resizes, [(120, 30)])

        with mock.patch.object(terminal_util, "MAX_OUTPUT_BUFFER_BYTES", 8):
            transport.push(b"0123456789")
            time.sleep(0.1)
            over = session.poll(0, 0.2)
            self.assertTrue(over["overflow"])
            self.assertIn(b"overflow", base64.b64decode(over["data_b64"]))
        session.close()
        self.assertTrue(transport.closed)

    def test_dispatch_and_access_control(self) -> None:
        manager = terminal_util.TerminalManager(allowed_roots=[PROJECT_ROOT])
        fake = FakeTransport([b"> "])
        with mock.patch.object(terminal_util, "spawn_shell", return_value=fake):
            with mock.patch.object(terminal_util, "get_manager", return_value=manager):
                status, body = terminal_util.handle_request(
                    ReqStub("/api/terminal/open"), "POST", {},
                    json.dumps({"cols": 80, "rows": 24, "shell": "cmd"}).encode("utf-8"),
                )
                self.assertEqual(status, 200)
                self.assertTrue(body["success"])
                sid = body["data"]["session"]
                self.assertEqual(body["data"]["backend"], "pty")

                status, body = terminal_util.handle_request(
                    ReqStub("/api/terminal/poll"), "GET",
                    {"session": sid, "seq": "0", "timeout": "0.1"}, b"",
                )
                self.assertEqual(status, 200)
                self.assertEqual(base64.b64decode(body["data"]["data_b64"]), b"> ")

                status, body = terminal_util.handle_request(
                    ReqStub("/api/terminal/input"), "POST", {},
                    json.dumps({"session": sid, "data": "ls\r"}).encode("utf-8"),
                )
                self.assertEqual(status, 200)
                self.assertEqual(fake.inbox[-1], terminal_util.normalize_input(b"ls\r", fake.backend))

                status, body = terminal_util.handle_request(
                    ReqStub("/api/terminal/resize"), "POST", {},
                    json.dumps({"session": sid, "cols": 120, "rows": 40}).encode("utf-8"),
                )
                self.assertEqual(status, 200)
                self.assertEqual(body["data"]["cols"], 120)

                status, body = terminal_util.handle_request(
                    ReqStub("/api/terminal/stats"), "GET", {}, b"",
                )
                self.assertEqual(status, 200)
                self.assertEqual(body["data"]["count"], 1)

                status, body = terminal_util.handle_request(
                    ReqStub("/api/terminal/close"), "POST", {},
                    json.dumps({"session": sid}).encode("utf-8"),
                )
                self.assertEqual(status, 200)
                self.assertTrue(body["data"]["closed"])

                # 仅允许本机访问
                status, body = terminal_util.handle_request(
                    ReqStub("/api/terminal/stats", "192.168.1.9"), "GET", {}, b"",
                )
                self.assertEqual(status, 403)
                self.assertFalse(body["success"])
                # 双栈 IPv4-mapped 地址需归一化
                status, body = terminal_util.handle_request(
                    ReqStub("/api/terminal/stats", "::ffff:127.0.0.1"), "GET", {}, b"",
                )
                self.assertEqual(status, 200)
                # 方法校验与未知 action
                status, _ = terminal_util.handle_request(
                    ReqStub("/api/terminal/open"), "GET", {}, b"",
                )
                self.assertEqual(status, 405)
                status, _ = terminal_util.handle_request(
                    ReqStub("/api/terminal/unknown"), "POST", {}, b"",
                )
                self.assertEqual(status, 404)

    def test_session_limit_auto_evicts_lru(self) -> None:
        """满额时自动淘汰已退出 / 最久未活动的会话，不再直接报上限错误。"""
        manager = terminal_util.TerminalManager(allowed_roots=[PROJECT_ROOT])
        transports: List[FakeTransport] = []

        def fake_spawn(*_args: Any, **_kwargs: Any) -> FakeTransport:
            transport = FakeTransport([b"> "])
            transports.append(transport)
            return transport

        with mock.patch.object(terminal_util, "spawn_shell", side_effect=fake_spawn):
            ids: List[str] = []
            for _ in range(terminal_util.MAX_SESSIONS):
                ids.append(manager.create(80, 24, shell="cmd").id)
                time.sleep(0.01)
            self.assertEqual(manager.stats()["count"], terminal_util.MAX_SESSIONS)
            self.assertEqual(
                [manager._sessions[sid].number for sid in ids],
                list(range(1, terminal_util.MAX_SESSIONS + 1)),
            )

            # 最旧会话长时间无活动 → 创建新会话时优先淘汰它
            manager._sessions[ids[0]].last_active -= 120
            fresh = manager.create(80, 24, shell="cmd")
            self.assertEqual(fresh.evicted, ids[0])
            self.assertEqual(fresh.summary()["number"], terminal_util.MAX_SESSIONS + 1)
            self.assertTrue(transports[0].closed)
            self.assertNotIn(ids[0], manager._sessions)
            self.assertEqual(manager.stats()["count"], terminal_util.MAX_SESSIONS)
            self.assertEqual(manager.stats()["evictions"], 1)
            self.assertIn("idle_seconds", fresh.summary())
            self.assertEqual(fresh.summary()["evicted"], ids[0])
            self.assertNotIn(ids[0], [s["session"] for s in manager.stats()["sessions"]])

            # 已退出的会话比活跃会话更优先被淘汰
            manager._sessions[ids[1]].close()
            newer = manager.create(80, 24, shell="cmd")
            self.assertEqual(newer.evicted, ids[1])
            self.assertEqual(manager.stats()["evictions"], 2)
            self.assertEqual(newer.summary()["evicted"], ids[1])

    def test_real_http_roundtrip(self) -> None:
        """真实 HTTP 服务 + 真实 shell 子进程：打开 → 输入 → 轮询输出 → 关闭。"""
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        srv = duck_server.DuckServer(
            port=port, host="127.0.0.1", directory=WEB_TOOLS_DIR,
            handler_class=duck_server.WebToolsRequestHandler,
        )
        old_cwd = os.getcwd()
        os.chdir(PROJECT_ROOT)
        try:
            srv.start_in_thread()
            for _ in range(100):
                if srv.is_running:
                    break
                time.sleep(0.02)
            self.assertTrue(srv.is_running)

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            try:
                def post(action: str, data: Dict[str, Any]) -> Dict[str, Any]:
                    conn.request("POST", "/api/terminal/" + action,
                                 json.dumps(data), {"Content-Type": "application/json"})
                    resp = conn.getresponse()
                    payload = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(resp.status, 200, payload)
                    self.assertTrue(payload["success"], payload)
                    return payload["data"]

                outside_cwd = os.path.realpath(os.path.dirname(PROJECT_ROOT))
                opened = post("open", {"cols": 100, "rows": 28, "shell": "auto",
                                       "cwd": outside_cwd})
                self.assertEqual(opened["cwd"], outside_cwd)
                sid = opened["session"]
                try:
                    # 等待 shell 初始提示符输出
                    time.sleep(0.5)
                    conn.request("GET", "/api/terminal/poll?session=%s&seq=0&timeout=0.2" % sid)
                    resp = conn.getresponse()
                    first = json.loads(resp.read().decode("utf-8"))["data"]
                    self.assertTrue(first["seq"] > 0)
                    post("input", {"session": sid, "data_b64":
                                   base64.b64encode(b"echo DuckTerminalHttpOK\r").decode("ascii")})
                    time.sleep(0.7)
                    conn.request("GET", "/api/terminal/poll?session=%s&seq=%d&timeout=0.2"
                                 % (sid, first["seq"]))
                    resp = conn.getresponse()
                    chunk = json.loads(resp.read().decode("utf-8"))["data"]
                    self.assertIn("DuckTerminalHttpOK",
                                  base64.b64decode(chunk["data_b64"]).decode("utf-8", "replace"))
                finally:
                    post("close", {"session": sid})

                # 静态页面与 xterm 资源可访问
                for path in ("/pages/terminal.html", "/js/terminal.js",
                             "/lib/@xterm/xterm/5.5.0/xterm.js",
                             "/lib/@xterm/addon-fit/0.10.0/addon-fit.js"):
                    conn.request("GET", path)
                    resp = conn.getresponse()
                    body = resp.read()
                    self.assertEqual(resp.status, 200, path)
                    self.assertTrue(len(body) > 0, path)
            finally:
                conn.close()
        finally:
            srv.stop()
            os.chdir(old_cwd)
            terminal_util._manager = None


if __name__ == "__main__":
    unittest.main()
