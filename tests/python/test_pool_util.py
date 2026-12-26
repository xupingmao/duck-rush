# -*- coding: utf-8 -*-
"""worker 池管理接口与 duck-pool CLI 测试。

覆盖：业务层动作分发、进程内 HTTP 路由鉴权与错误处理、真实 worker 池管理、
HTTP 端到端链路与 CLI 输出。

直接运行: python tests/python/test_pool_util.py
"""

import http.client
import importlib.util
import io
import json
import os
import socket
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock
from typing import Any, Dict, Optional

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
WEB_TOOLS_DIR = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")

from duck_utils.server import duck_server, pool_util
from duck_utils.server.cgi_worker_pool import WsgiWorkerPool

_CLI_PATH = os.path.join(WEB_TOOLS_DIR, "duck-pool.py")
_spec = importlib.util.spec_from_file_location("duck_pool_cli", _CLI_PATH)
assert _spec is not None and _spec.loader is not None
duck_pool_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(duck_pool_cli)


def make_env(query: str = "") -> Dict[str, str]:
    return {
        "GATEWAY_INTERFACE": "CGI/1.1",
        "REQUEST_METHOD": "GET",
        "SCRIPT_NAME": "/api/wsgi/md_browse.py",
        "PATH_INFO": "/api/wsgi/md_browse.py",
        "QUERY_STRING": query,
        "REMOTE_ADDR": "127.0.0.1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }


class _ReqStub:
    client_address = ("127.0.0.1", 0)


class FakePool:
    """记录调用参数的轻量桩，用于验证业务层分发。"""

    def __init__(self) -> None:
        self.calls: list = []

    def stats(self) -> Dict[str, Any]:
        return {"workers": 2, "workers_alive": 2, "slots": []}

    def restart_worker(self, index: Optional[int] = None) -> list:
        if index is not None and not (0 <= index < 2):
            raise IndexError("worker 序号越界: %s" % index)
        self.calls.append(("restart_worker", index))
        return [index] if index is not None else [0, 1]

    def reap_idle(self, force: bool = False) -> int:
        self.calls.append(("reap_idle", force))
        return 1

    def clear_cache(self, index: Optional[int] = None,
                    path: Optional[str] = None) -> Dict[str, Any]:
        self.calls.append(("clear_cache", index, path))
        return {"workers": 1, "removed": 1}

    def resize(self, workers: int) -> int:
        self.calls.append(("resize", workers))
        return workers

    def configure(self, idle_seconds: Optional[float] = None,
                  max_entries: Optional[int] = None,
                  timeout: Optional[float] = None,
                  auto_scale: Optional[bool] = None) -> Dict[str, Any]:
        self.calls.append(("configure", idle_seconds, max_entries, timeout, auto_scale))
        return {
            "idle_seconds": idle_seconds, "max_entries": max_entries,
            "timeout": timeout, "auto_scale": auto_scale,
        }


class PoolUtilUnitTest(unittest.TestCase):
    """业务层分发与 HTTP 协议层校验。"""

    def test_status_payload(self) -> None:
        stub = FakePool()
        payload = pool_util.status_payload(stub)
        self.assertTrue(payload["available"])
        self.assertEqual(payload["stats"]["workers"], 2)

    def test_status_payload_when_disabled(self) -> None:
        old = os.environ.get("DUCK_CGI_POOL")
        os.environ["DUCK_CGI_POOL"] = "0"
        try:
            with mock.patch.object(pool_util, "get_worker_pool", return_value=None):
                payload = pool_util.status_payload()
            self.assertFalse(payload["available"])
            self.assertTrue(payload["config"]["pool_disabled"])
        finally:
            if old is None:
                os.environ.pop("DUCK_CGI_POOL", None)
            else:
                os.environ["DUCK_CGI_POOL"] = old

    def test_manage_actions(self) -> None:
        stub = FakePool()
        self.assertEqual(pool_util.manage("restart", {}, stub)["restarted"], [0, 1])
        self.assertEqual(pool_util.manage("restart", {"slot": "1"}, stub)["restarted"], [1])
        self.assertEqual(pool_util.manage("reap_idle", {"force": "true"}, stub)["reaped"], 1)
        self.assertEqual(pool_util.manage("clear_cache", {"slot": "0", "path": "a.py"}, stub)["removed"], 1)
        self.assertEqual(pool_util.manage("resize", {"workers": "3"}, stub)["workers"], 3)
        result = pool_util.manage("configure", {
            "idle_seconds": "120", "max_entries": "16", "timeout": "30",
        }, stub)
        self.assertEqual(result["max_entries"], 16)
        self.assertEqual(stub.calls[-1], ("configure", 120.0, 16, 30.0, None))
        self.assertEqual(pool_util.manage("configure", {"auto_scale": "false"}, stub)[
            "auto_scale"], False)
        self.assertEqual(stub.calls[-1], ("configure", None, None, None, False))
        self.assertEqual(stub.calls[0], ("restart_worker", None))
        self.assertEqual(stub.calls[1], ("restart_worker", 1))
        self.assertEqual(stub.calls[2], ("reap_idle", True))
        self.assertEqual(stub.calls[3], ("clear_cache", 0, "a.py"))

    def test_manage_invalid_params(self) -> None:
        stub = FakePool()
        with self.assertRaises(pool_util.PoolError):
            pool_util.manage("resize", {"workers": "abc"}, stub)
        with self.assertRaises(pool_util.PoolError):
            pool_util.manage("resize", {"workers": "0"}, stub)
        with self.assertRaises(pool_util.PoolError):
            pool_util.manage("configure", {}, stub)
        with self.assertRaises(pool_util.PoolError):
            pool_util.manage("restart", {"slot": "99"}, stub)
        with self.assertRaises(pool_util.PoolError):
            pool_util.manage("unknown", {}, stub)

    def test_handle_request_get_post_and_errors(self) -> None:
        stub = FakePool()
        with mock.patch.object(pool_util, "get_worker_pool", return_value=stub):
            status, body = pool_util.handle_request(_ReqStub(), "GET", {}, b"")
            self.assertEqual(status, 200)
            self.assertTrue(body["success"])
            self.assertTrue(body["data"]["available"])

            status, body = pool_util.handle_request(
                _ReqStub(), "POST", {}, b'{"action":"resize","workers":3}'
            )
            self.assertEqual(status, 200)
            self.assertEqual(body["data"]["workers"], 3)

            status, body = pool_util.handle_request(_ReqStub(), "POST", {}, b"{bad")
            self.assertEqual(status, 400)
            self.assertFalse(body["success"])

            status, body = pool_util.handle_request(_ReqStub(), "POST", {}, b'{"action":"nope"}')
            self.assertEqual(status, 400)

            status, body = pool_util.handle_request(_ReqStub(), "PUT", {}, b"")
            self.assertEqual(status, 405)

            remote = _ReqStub()
            remote.client_address = ("10.0.0.1", 1234)
            status, body = pool_util.handle_request(remote, "GET", {}, b"")
            self.assertEqual(status, 403)
            self.assertFalse(body["success"])


class PoolManagerIntegrationTest(unittest.TestCase):
    """真实 WsgiWorkerPool：执行脚本、缓存管理、回收与扩缩容。"""

    def setUp(self) -> None:
        self.pool = WsgiWorkerPool(
            workers=1, timeout=20, idle_seconds=300, max_entries=4,
            preload=["duck_utils.server.wsgi_util"],
        )

    def tearDown(self) -> None:
        self.pool.shutdown()

    def test_stats_and_manage_lifecycle(self) -> None:
        script = os.path.join(WEB_TOOLS_DIR, "wsgi", "md_browse.py")
        status, _headers, output = self.pool.execute(
            script, make_env(), b"", WEB_TOOLS_DIR
        )
        self.assertEqual(status, 200, output[:200])

        payload = pool_util.status_payload(self.pool)
        stats = payload["stats"]
        self.assertTrue(payload["available"])
        self.assertEqual(stats["requests"], 1)
        self.assertEqual(stats["workers_alive"], 1)
        self.assertEqual(len(stats["slots"]), 1)
        self.assertIsNotNone(stats["slots"][0]["pid"])
        self.assertGreaterEqual(stats["slots"][0]["requests"], 1)
        self.assertIn(script, stats["paths"])

        cleared = pool_util.manage("clear_cache", {"path": script}, self.pool)
        self.assertGreaterEqual(cleared["removed"], 1)
        self.assertEqual(self.pool.stats()["entries"], 0)

        self.assertEqual(pool_util.manage("resize", {"workers": 3}, self.pool)["workers"], 3)
        self.assertEqual(self.pool.stats()["workers_alive"], 3)

        config = pool_util.manage("configure", {"max_entries": 2, "idle_seconds": 60}, self.pool)
        self.assertEqual(config["max_entries"], 2)
        self.assertEqual(self.pool.stats()["max_entries"], 2)

        self.assertGreaterEqual(pool_util.manage("reap_idle", {"force": True}, self.pool)["reaped"], 1)
        self.assertEqual(self.pool.stats()["workers_alive"], 0)

        self.assertEqual(pool_util.manage("restart", {"slot": "0"}, self.pool)["restarted"], [0])


class PoolHttpAndCliTest(unittest.TestCase):
    """真实 HTTP 服务进程内路由 + duck-pool CLI 端到端。"""

    def test_http_api_and_cli(self) -> None:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        old_cwd = os.getcwd()
        srv = duck_server.DuckServer(
            port=port, host="127.0.0.1", directory=WEB_TOOLS_DIR,
            handler_class=duck_server.WebToolsRequestHandler,
        )
        try:
            srv.start_in_thread()
            for _ in range(100):
                if srv.is_running:
                    break
                time.sleep(0.02)
            self.assertTrue(srv.is_running)

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            try:
                conn.request("GET", pool_util.API_PATH)
                response = conn.getresponse()
                payload = json.loads(response.read().decode("utf-8"))
                self.assertEqual(response.status, 200)
                self.assertTrue(payload["success"])
                self.assertTrue(payload["data"]["available"])
                self.assertIn("slots", payload["data"]["stats"])

                body = json.dumps({"action": "resize", "workers": 1}).encode("utf-8")
                conn.request("POST", pool_util.API_PATH, body=body,
                             headers={"Content-Type": "application/json"})
                response = conn.getresponse()
                payload = json.loads(response.read().decode("utf-8"))
                self.assertEqual(response.status, 200)
                self.assertEqual(payload["data"]["workers"], 1)
            finally:
                conn.close()

            url = "http://127.0.0.1:%d" % port
            out = io.StringIO()
            with redirect_stdout(out):
                code = duck_pool_cli.main(["--url", url, "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out.getvalue())
            self.assertTrue(data["available"])
            self.assertEqual(data["stats"]["workers"], 1)

            out = io.StringIO()
            with redirect_stdout(out):
                code = duck_pool_cli.main(["restart", "0", "--url", url])
            self.assertEqual(code, 0)
            self.assertIn("已重启 worker", out.getvalue())
        finally:
            if srv.is_running:
                srv.stop()
            os.chdir(old_cwd)

    def test_http_server_threading(self) -> None:
        """HTTP 服务器使用多线程模式，避免快速连点时在 HTTP 层串行排队。"""
        from socketserver import ThreadingMixIn

        srv = duck_server.DuckServer(host="127.0.0.1", port=0)
        server = srv._create_server()
        try:
            self.assertIsInstance(server, ThreadingMixIn)
            self.assertTrue(getattr(server, "daemon_threads", False))
        finally:
            server.server_close()

    def test_cli_help_has_no_side_effect(self) -> None:
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = duck_pool_cli.main(["-h"])
        self.assertEqual(code, 0)
        self.assertIn("duck-pool", out.getvalue())
        self.assertEqual(err.getvalue(), "")

    def test_cli_global_options_before_command(self) -> None:
        calls = []

        def fake_request(url: str, method: str, payload: Optional[Dict[str, Any]] = None,
                         timeout: float = 10.0) -> Dict[str, Any]:
            calls.append((url, method, payload))
            return {"available": True, "stats": {"workers": 1}}

        with mock.patch.object(duck_pool_cli, "request_api", side_effect=fake_request):
            out = io.StringIO()
            with redirect_stdout(out):
                code = duck_pool_cli.main(["-p", "18077", "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(calls[-1], ("http://127.0.0.1:18077", "GET", None))
            self.assertTrue(json.loads(out.getvalue())["available"])

            calls.clear()
            out = io.StringIO()
            with redirect_stdout(out):
                code = duck_pool_cli.main(["-p", "18077", "resize", "3"])
            self.assertEqual(code, 0)
            self.assertEqual(calls[-1], ("http://127.0.0.1:18077", "POST",
                                         {"action": "resize", "workers": 3}))

    def test_cli_format_action_clear_cache(self) -> None:
        text = duck_pool_cli.format_action("clear-cache", {"workers": 2, "removed": 3})
        self.assertIn("已清理 2 个 worker", text)
        self.assertIn("移除 3 条", text)


if __name__ == "__main__":
    unittest.main()
