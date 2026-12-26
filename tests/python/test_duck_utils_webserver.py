# -*- coding: utf-8 -*-
"""验证 duck_utils 的 HTTP/CGI 能力可被 web-tools 之外的模块独立复用。

直接运行: python tests/python/test_duck_utils_webserver.py
"""

import base64
import http.client
from http.server import SimpleHTTPRequestHandler
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from typing import Any, Optional
from unittest import mock
from urllib.parse import urlencode

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import cgi_util, webserver_util as ws


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


PING_CGI = '''\
import sys
from duck_utils.server.cgi_util import run_cgi

class PingHandler:
    def do_GET(self, request):
        return {"pong": True}

if __name__ == "__main__":
    sys.exit(run_cgi({"/api/ping": PingHandler}))
'''


class DuckUtilsWebServerTest(unittest.TestCase):
    def test_resolve_port_priority(self) -> None:
        with mock.patch.dict(os.environ, {ws.PORT_ENV_VAR: "4321"}):
            self.assertEqual(ws.resolve_port(), 4321)
            self.assertEqual(ws.resolve_port(3000), 3000)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(ws.resolve_port(), ws.DEFAULT_PORT)

    def test_cache_bust_only_touches_local_assets(self) -> None:
        html = '<script src="a.js"></script><a href="https://x/b.js">x</a>'
        out = ws.add_cache_bust(html, 123)
        self.assertIn('src="a.js?v=123"', out)
        self.assertIn('href="https://x/b.js"', out)

    def test_standalone_command_cgi(self) -> None:
        """不依赖 web-tools：直接用 duck_utils 的默认命令 CGI 路径。"""
        old_cwd = os.getcwd()
        saved_module = ws.DuckRequestHandler.COMMAND_CGI_MODULE
        ws.DuckRequestHandler.COMMAND_CGI_MODULE = "duck_utils.server.command_cgi_util"
        with tempfile.TemporaryDirectory() as tmpdir:
            server: Optional[ws.DuckServer] = None
            try:
                server = ws.DuckServer(port=free_port(), directory=tmpdir)
                server.start_in_thread()
                for _ in range(100):
                    if server.is_running:
                        break
                    time.sleep(0.01)
                command = base64.b64encode(b'echo {"reused":true}').decode("ascii")
                path = "/api/run_shell?" + urlencode({"command": command})
                conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=15)
                try:
                    conn.request("GET", path)
                    reply = conn.getresponse()
                    body = reply.read()
                finally:
                    conn.close()
                self.assertEqual(reply.status, 200)
                payload = json.loads(body.decode("utf-8"))
                self.assertEqual(payload["success"], True)
                self.assertEqual(payload["code"], "200")
                self.assertEqual(payload["data"], {"reused": True})
            finally:
                if server is not None:
                    server.stop()
                ws.DuckRequestHandler.COMMAND_CGI_MODULE = saved_module
                os.chdir(old_cwd)

    def test_dual_stack_server_accepts_ipv4_and_ipv6(self) -> None:
        """双栈监听可直接接受 IPv4 映射地址，避免 localhost 回落 2 秒。"""
        server: Optional[ws.DualStackHTTPServer] = None
        try:
            server = ws.DualStackHTTPServer(("::", 0), ws.DuckRequestHandler)
            port = int(server.server_address[1])
            for host in ("127.0.0.1", "::1"):
                with socket.create_connection((host, port), timeout=2):
                    pass
        except OSError as exc:
            self.skipTest("当前环境不支持双栈监听: %s" % exc)
        finally:
            if server is not None:
                server.server_close()

    def test_cgi_response_is_protocol_compatible(self) -> None:
        response = cgi_util.CgiResponse(("127.0.0.1", 1))
        response.send_json({"code": 0})
        status, headers, body = response.to_output()
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Length"], str(len(body)))
        self.assertEqual(json.loads(body.decode("utf-8")), {"code": 0})
        raw = (
            ("Status: 200 OK\r\nContent-Type: application/json; charset=utf-8\r\n"
             "Content-Length: %d\r\n\r\n" % len(body)).encode("utf-8") + body
        )
        status, parsed_headers, parsed_body = ws.parse_cgi_output(raw)
        self.assertEqual(status, 200)
        self.assertEqual(parsed_headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(parsed_body, body)

    def test_standalone_server_with_injected_resolver(self) -> None:
        """不依赖 server/ 包：任意模块注册路由+解析器即可复用 CGI 服务器。"""
        old_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmpdir:
            pkg_dir = os.path.join(tmpdir, "cgibin")
            os.mkdir(pkg_dir)
            with open(os.path.join(pkg_dir, "__init__.py"), "w", encoding="utf-8") as fp:
                fp.write("")
            with open(os.path.join(pkg_dir, "ping_cgi_util.py"), "w", encoding="utf-8") as fp:
                fp.write(PING_CGI)

            saved_routes = ws.DuckRequestHandler.CUSTOM_ROUTES
            saved_resolver: Optional[Any] = ws.DuckRequestHandler.CGI_MODULE_RESOLVER
            env_patch = mock.patch.dict(
                os.environ,
                {"PYTHONPATH": PROJECT_ROOT + os.pathsep + os.environ.get("PYTHONPATH", "")},
            )
            env_patch.start()
            server: Optional[ws.DuckServer] = None
            try:
                ws.DuckRequestHandler.CUSTOM_ROUTES = {"/api/ping": ws.BaseBizHandler}
                ws.DuckRequestHandler.CGI_MODULE_RESOLVER = lambda path: (
                    "cgibin.ping_cgi_util" if path == "/api/ping" else None
                )
                server = ws.DuckServer(port=free_port(), directory=tmpdir)
                server.start_in_thread()
                for _ in range(100):
                    if server.is_running:
                        break
                    time.sleep(0.01)

                conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=15)
                try:
                    conn.request("GET", "/api/ping")
                    reply = conn.getresponse()
                    body = reply.read()
                finally:
                    conn.close()
                self.assertEqual(reply.status, 200)
                self.assertEqual(json.loads(body.decode("utf-8")), {"pong": True})
            finally:
                if server is not None:
                    server.stop()
                os.chdir(old_cwd)
                ws.DuckRequestHandler.CUSTOM_ROUTES = saved_routes
                ws.DuckRequestHandler.CGI_MODULE_RESOLVER = saved_resolver
                env_patch.stop()

    def test_client_disconnect_is_swallowed(self) -> None:
        """浏览器取消导航导致写响应失败时，不应向 socketserver 抛异常打印栈。"""
        for exc in (
            ConnectionAbortedError(10053, "software caused connection abort"),
            ConnectionResetError(10054, "connection reset by peer"),
            BrokenPipeError(32, "broken pipe"),
        ):
            with self.subTest(exc=type(exc).__name__):
                handler = ws.DuckRequestHandler.__new__(ws.DuckRequestHandler)
                handler.close_connection = False
                with mock.patch.object(
                    SimpleHTTPRequestHandler, "handle_one_request", side_effect=exc
                ):
                    handler.handle_one_request()
                self.assertTrue(handler.close_connection)


if __name__ == "__main__":
    unittest.main()
