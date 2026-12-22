# -*- coding: utf-8 -*-
"""duck-curl 测试：共享核心、CLI 与 WSGI 接口（仅依赖标准库 + unittest）。

直接运行: python tests/python/test_duck_curl.py
"""

import gzip
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.curl_util import (  # noqa: E402
    CurlOptions,
    EXIT_COULDNT_CONNECT,
    EXIT_HTTP_RETURNED_ERROR,
    EXIT_OPERATION_TIMEOUTED,
    EXIT_USAGE,
    execute_curl,
    format_write_out,
)
from duck_utils.server.wsgi_util import run_wsgi  # noqa: E402

CLI_SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "network", "duck-curl.py")
WSGI_SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "curl.py")


class EchoHandler(BaseHTTPRequestHandler):
    """回显请求信息的本地测试服务器。"""

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _send(self, status: int, body: bytes, headers: Dict[str, str]) -> None:
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def _handle(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b""
        path = parsed.path

        if path == "/redirect":
            target = self.headers.get("X-Redirect-To", "/echo")
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/redirect307":
            self.send_response(307)
            self.send_header("Location", "/echo")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/status/404":
            self._send(404, b'{"error":"not found"}', {"Content-Type": "application/json"})
            return
        if path == "/gzip":
            payload = gzip.compress(b'{"compressed":true}')
            self._send(200, payload, {
                "Content-Type": "application/json", "Content-Encoding": "gzip",
            })
            return
        if path == "/cookie":
            self._send(200, b"ok", {"Set-Cookie": "sid=abc123; Path=/"})
            return
        if path == "/binary":
            self._send(200, b"\x00\x01\x02binary", {"Content-Type": "application/octet-stream"})
            return
        if path == "/slow":
            time.sleep(0.5)
            self._send(200, b"late", {"Content-Type": "text/plain"})
            return

        body = json.dumps({
            "method": self.command,
            "path": path,
            "query": dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)),
            "headers": dict(self.headers.items()),
            "body": raw.decode("utf-8", "replace"),
        }, ensure_ascii=False).encode("utf-8")
        self._send(200, body, {"Content-Type": "application/json; charset=utf-8"})

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_PATCH = _handle
    do_DELETE = _handle
    do_HEAD = _handle
    do_OPTIONS = _handle


def load_curl_app() -> Any:
    """加载 wsgi/curl.py 导出的 WSGI app。"""
    spec = importlib.util.spec_from_file_location("_duck_curl_wsgi_test", WSGI_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


def wsgi_request(app: Any, method: str, body: Any = None, remote: str = "127.0.0.1") -> Dict[str, Any]:
    """在进程内驱动一次 WSGI 请求并解析统一 JSON 响应。"""
    raw = b"" if body is None else (
        body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
    )
    environ: Dict[str, Any] = {
        "REQUEST_METHOD": method,
        "QUERY_STRING": "",
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
        "REMOTE_ADDR": remote,
    }
    status, headers, output = run_wsgi(app, environ)
    return {"status": status, "headers": headers, "payload": json.loads(output.decode("utf-8"))}


class DuckCurlTest(unittest.TestCase):
    server: ThreadingHTTPServer
    port: int
    base: str
    thread: threading.Thread

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), EchoHandler)
        cls.port = cls.server.server_address[1]
        cls.base = "http://127.0.0.1:%d" % cls.port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def cli(self, *args: str) -> Any:
        """以子进程运行 duck-curl CLI。"""
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, CLI_SCRIPT] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=PROJECT_ROOT,
            timeout=20,
        )

    # ── 核心库 ──────────────────────────────────

    def test_get_query_and_headers(self) -> None:
        result = execute_curl(CurlOptions(
            url=self.base + "/echo?a=0",
            query=["a=1", "b=hello world"],
            headers=["X-Duck: rush", "Accept: application/json"],
            user_agent="my-agent/2.0",
        ))
        self.assertEqual(result.status, 200)
        self.assertEqual(result.exit_code, 0)
        payload = json.loads(result.text)
        self.assertEqual(payload["method"], "GET")
        self.assertEqual(payload["query"]["a"], "1")
        self.assertEqual(payload["query"]["b"], "hello world")
        self.assertEqual(payload["headers"]["X-Duck"], "rush")
        self.assertEqual(payload["headers"]["User-Agent"], "my-agent/2.0")

    def test_header_removal(self) -> None:
        result = execute_curl(CurlOptions(
            url=self.base + "/echo", headers=["User-Agent:"],
        ))
        self.assertEqual(result.status, 200)
        self.assertNotIn("User-Agent", json.loads(result.text)["headers"])

    def test_post_data_json_and_form(self) -> None:
        raw = execute_curl(CurlOptions(url=self.base + "/echo", data="a=1&b=2"))
        self.assertEqual(json.loads(raw.text)["method"], "POST")
        self.assertEqual(json.loads(raw.text)["body"], "a=1&b=2")
        self.assertIn("application/x-www-form-urlencoded", json.loads(raw.text)["headers"]["Content-Type"])

        js = execute_curl(CurlOptions(url=self.base + "/echo", json_data='{"name":"duck"}'))
        self.assertEqual(json.loads(js.text)["body"], '{"name":"duck"}')
        self.assertIn("application/json", json.loads(js.text)["headers"]["Content-Type"])

        form = execute_curl(CurlOptions(url=self.base + "/echo", form=["k=v", "name=鸭"]))
        body = json.loads(form.text)["body"]
        self.assertIn("multipart/form-data", json.loads(form.text)["headers"]["Content-Type"])
        self.assertIn('name="k"', body)
        self.assertIn("鸭", body)

    def test_get_with_data_and_auth_cookie(self) -> None:
        result = execute_curl(CurlOptions(
            url=self.base + "/echo", get=True, data="a=1&b=2",
            basic_auth="user:pass", cookie="sid=1", referer=self.base + "/home",
        ))
        payload = json.loads(result.text)
        self.assertEqual(payload["method"], "GET")
        self.assertEqual(payload["query"], {"a": "1", "b": "2"})
        self.assertTrue(payload["headers"]["Authorization"].startswith("Basic "))
        self.assertEqual(payload["headers"]["Cookie"], "sid=1")
        self.assertEqual(payload["headers"]["Referer"], self.base + "/home")

    def test_redirects(self) -> None:
        no_follow = execute_curl(CurlOptions(url=self.base + "/redirect"))
        self.assertEqual(no_follow.status, 302)
        self.assertTrue(execute_curl(CurlOptions(url=self.base + "/redirect", follow_redirects=True)).status == 200)

        followed = execute_curl(CurlOptions(
            url=self.base + "/redirect", method="POST", data="a=1", follow_redirects=True,
        ))
        self.assertEqual(followed.status, 200)
        self.assertEqual(len(followed.redirects), 1)
        self.assertEqual(json.loads(followed.text)["method"], "GET")

        preserved = execute_curl(CurlOptions(
            url=self.base + "/redirect307", method="POST", data="a=1", follow_redirects=True,
        ))
        self.assertEqual(preserved.status, 200)
        self.assertEqual(json.loads(preserved.text)["method"], "POST")
        self.assertEqual(json.loads(preserved.text)["body"], "a=1")

    def test_compressed_and_cookie_jar_and_binary(self) -> None:
        gzip_resp = execute_curl(CurlOptions(url=self.base + "/gzip", compressed=True))
        self.assertEqual(json.loads(gzip_resp.text), {"compressed": True})

        with tempfile.TemporaryDirectory() as tmp:
            jar = os.path.join(tmp, "cookies.txt")
            execute_curl(CurlOptions(url=self.base + "/cookie", cookie_jar=jar))
            with open(jar, "r", encoding="utf-8") as fp:
                self.assertIn("sid\tabc123", fp.read())

        binary = execute_curl(CurlOptions(url=self.base + "/binary"))
        self.assertTrue(binary.to_dict()["binary"])
        self.assertEqual(binary.body, b"\x00\x01\x02binary")

    def test_error_codes(self) -> None:
        failed = execute_curl(CurlOptions(url=self.base + "/status/404", fail=True))
        self.assertEqual(failed.status, 404)
        self.assertEqual(failed.exit_code, EXIT_HTTP_RETURNED_ERROR)

        bad_scheme = execute_curl(CurlOptions(url="file:///etc/passwd"))
        self.assertEqual(bad_scheme.exit_code, EXIT_USAGE)
        self.assertIn("仅支持", bad_scheme.error or "")

        timeout = execute_curl(CurlOptions(url=self.base + "/slow", timeout=0.05))
        self.assertEqual(timeout.exit_code, EXIT_OPERATION_TIMEOUTED)

        dead_port = execute_curl(CurlOptions(url="http://127.0.0.1:1/", timeout=1))
        self.assertEqual(dead_port.exit_code, EXIT_COULDNT_CONNECT)

    def test_write_out(self) -> None:
        result = execute_curl(CurlOptions(url=self.base + "/echo", query=["a=1"]))
        text = format_write_out("%{http_code}|%{size_download}|%{url_effective}|%{x}", result)
        self.assertTrue(text.startswith("200|"))
        self.assertIn("/echo?a=1", text)
        self.assertTrue(text.endswith("|"))

    # ── CLI ─────────────────────────────────────

    def test_cli_help_no_side_effect(self) -> None:
        proc = self.cli("-h")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("duck-curl", proc.stdout.decode("utf-8"))
        self.assertEqual(proc.stderr, b"")

    def test_cli_include_head_output_and_write_out(self) -> None:
        proc = self.cli(self.base + "/echo", "-i", "-w", "CODE=%{http_code}\n")
        out = proc.stdout.decode("utf-8")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("HTTP/1.1 200 OK", out)
        self.assertIn("Content-Type:", out)
        self.assertIn('"method": "GET"', out)
        self.assertTrue(out.rstrip().endswith("CODE=200"))

        head = self.cli(self.base + "/echo", "-I")
        self.assertEqual(head.returncode, 0)
        self.assertIn("HTTP/1.1 200 OK", head.stdout.decode("utf-8"))
        self.assertNotIn('"method"', head.stdout.decode("utf-8"))

    def test_cli_post_pretty_and_save(self) -> None:
        proc = self.cli(
            self.base + "/echo", "--json", '{"name":"duck"}', "--pretty", "-s",
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout.decode("utf-8"))["body"], '{"name":"duck"}')

        with tempfile.TemporaryDirectory() as tmp:
            out_file = os.path.join(tmp, "resp.json")
            proc = self.cli(self.base + "/echo", "-o", out_file, "-w", "%{http_code} %{size_download}")
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.decode("utf-8"), "200 " + str(os.path.getsize(out_file)))
            with open(out_file, encoding="utf-8") as fp:
                self.assertIn('"method": "GET"', fp.read())

    def test_cli_fail_and_location_and_verbose(self) -> None:
        proc = self.cli(self.base + "/status/404", "-f", "-s")
        self.assertEqual(proc.returncode, EXIT_HTTP_RETURNED_ERROR)

        proc = self.cli(self.base + "/redirect", "-L", "-s")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout.decode("utf-8"))["path"], "/echo")

        proc = self.cli(self.base + "/echo", "-v", "-o", os.devnull)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("> ", proc.stderr.decode("utf-8"))

    # ── WSGI ────────────────────────────────────

    def setUp(self) -> None:
        self.app = load_curl_app()

    def test_wsgi_get_usage_and_local_only(self) -> None:
        res = wsgi_request(self.app, "GET")
        self.assertEqual(res["status"], 200)
        self.assertTrue(res["payload"]["success"])
        self.assertIn("POST", res["payload"]["data"]["usage"])

        denied = wsgi_request(self.app, "GET", remote="8.8.8.8")
        self.assertEqual(denied["payload"]["success"], False)
        self.assertEqual(denied["payload"]["code"], "403")

    def test_wsgi_post_request(self) -> None:
        res = wsgi_request(self.app, "POST", {
            "url": self.base + "/echo",
            "method": "POST",
            "params": [{"key": "p", "value": "1"}],
            "headers": [{"key": "X-Test", "value": "yes"}],
            "body_type": "json",
            "body": '{"hello":"world"}',
            "auth": {"username": "u", "password": "p"},
        })
        self.assertEqual(res["status"], 200)
        self.assertTrue(res["payload"]["success"], res["payload"])
        data = res["payload"]["data"]
        self.assertEqual(data["status"], 200)
        echoed = json.loads(data["body"])
        self.assertEqual(echoed["method"], "POST")
        self.assertEqual(echoed["query"], {"p": "1"})
        self.assertEqual(echoed["headers"]["X-Test"], "yes")
        self.assertEqual(echoed["body"], '{"hello":"world"}')
        self.assertTrue(echoed["headers"]["Authorization"].startswith("Basic "))

    def test_wsgi_404_still_success_transport(self) -> None:
        res = wsgi_request(self.app, "POST", {"url": self.base + "/status/404"})
        self.assertTrue(res["payload"]["success"])
        self.assertEqual(res["payload"]["data"]["status"], 404)
        self.assertEqual(json.loads(res["payload"]["data"]["body"]), {"error": "not found"})

    def test_wsgi_validation_and_self_recursion(self) -> None:
        bad_json = wsgi_request(self.app, "POST", b"not json")
        self.assertFalse(bad_json["payload"]["success"])

        bad_scheme = wsgi_request(self.app, "POST", {"url": "file:///etc/passwd"})
        self.assertFalse(bad_scheme["payload"]["success"])

        bad_method = wsgi_request(self.app, "POST", {"url": self.base + "/echo", "method": "TRACE"})
        self.assertFalse(bad_method["payload"]["success"])

        no_url = wsgi_request(self.app, "POST", {})
        self.assertFalse(no_url["payload"]["success"])

        # 默认端口 8000 上的自身接口应被拦截
        old_env = os.environ.get("DUCK_SERVER_PORT")
        os.environ["DUCK_SERVER_PORT"] = "8000"
        try:
            loop = wsgi_request(self.app, "POST", {"url": "http://127.0.0.1:8000/api/curl"})
            self.assertFalse(loop["payload"]["success"])
            self.assertIn("递归", loop["payload"]["message"])
        finally:
            if old_env is None:
                os.environ.pop("DUCK_SERVER_PORT", None)
            else:
                os.environ["DUCK_SERVER_PORT"] = old_env


if __name__ == "__main__":
    unittest.main()
