#!/usr/bin/env python3
"""单元测试 — duck-server"""

import io
import os
import sys
import json
import time
import http.client
import socket
import subprocess
import unittest
import tempfile
import threading
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
WEB_TOOLS_DIR = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")

# 服务端实现已迁入 duck_utils.server，按标准包路径导入
from duck_utils.server import webserver_util as ws  # noqa: E402
from duck_utils.server import duck_server as ds  # noqa: E402

Request = ds.Request
BaseBizHandler = ds.BaseBizHandler
DuckRequestHandler = ds.DuckRequestHandler
DuckServer = ds.DuckServer
create_server = ds.create_server
DEFAULT_HOST = ds.DEFAULT_HOST
DEFAULT_PORT = ds.DEFAULT_PORT
PORT_ENV_VAR = ds.PORT_ENV_VAR
resolve_port = ds.resolve_port


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


class TestRequest(unittest.TestCase):
    def test_create(self):
        req = Request("/test", {"k": "v"}, b"hello", "GET", {}, ("127.0.0.1", 12345))
        self.assertEqual(req.path, "/test")
        self.assertEqual(req.query, {"k": "v"})
        self.assertEqual(req.body, b"hello")
        self.assertEqual(req.method, "GET")
        self.assertEqual(req.headers, {})
        self.assertEqual(req.client_address, ("127.0.0.1", 12345))

    def test_empty_body(self):
        req = Request("/", {}, b"", "POST", {}, ("::1", 0))
        self.assertEqual(req.body, b"")

    def test_none_body(self):
        req = Request("/path", {"x": "1"}, None, "GET", {}, ("0.0.0.0", 0))
        self.assertIsNone(req.body)

    def test_empty_query(self):
        req = Request("/path", {}, b"", "GET", {}, ("0.0.0.0", 0))
        self.assertEqual(req.query, {})


class TestResolvePort(unittest.TestCase):
    """端口解析优先级：参数 > 环境变量 > 默认值"""

    def setUp(self) -> None:
        self._old_value = os.environ.get(PORT_ENV_VAR)

    def tearDown(self) -> None:
        if self._old_value is None:
            os.environ.pop(PORT_ENV_VAR, None)
        else:
            os.environ[PORT_ENV_VAR] = self._old_value

    def test_default_when_nothing_set(self) -> None:
        os.environ.pop(PORT_ENV_VAR, None)
        self.assertEqual(resolve_port(), DEFAULT_PORT)

    def test_param_wins_over_env(self) -> None:
        os.environ[PORT_ENV_VAR] = "4000"
        self.assertEqual(resolve_port(3000), 3000)

    def test_explicit_zero_wins_over_env(self) -> None:
        os.environ[PORT_ENV_VAR] = "4000"
        self.assertEqual(resolve_port(0), 0)

    def test_env_used_without_param(self) -> None:
        os.environ[PORT_ENV_VAR] = "4000"
        self.assertEqual(resolve_port(), 4000)

    def test_env_value_is_trimmed(self) -> None:
        os.environ[PORT_ENV_VAR] = "  4000  "
        self.assertEqual(resolve_port(), 4000)

    def test_invalid_env_falls_back_to_default(self) -> None:
        for value in ("abc", "", "0", "-1", "65536"):
            with self.subTest(value=value):
                os.environ[PORT_ENV_VAR] = value
                self.assertEqual(resolve_port(), DEFAULT_PORT)


class TestMainPortPriority(unittest.TestCase):
    def setUp(self) -> None:
        self._old_value = os.environ.get(PORT_ENV_VAR)

    def tearDown(self) -> None:
        if self._old_value is None:
            os.environ.pop(PORT_ENV_VAR, None)
        else:
            os.environ[PORT_ENV_VAR] = self._old_value

    def _run_main(self, argv: list) -> mock.Mock:
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(ds, "DuckServer") as server_cls:
            ds.main()
        return server_cls

    def test_main_uses_env_when_no_port_arg(self) -> None:
        os.environ[PORT_ENV_VAR] = "4321"
        server_cls = self._run_main(["duck-server.py"])
        self.assertEqual(server_cls.call_args.kwargs["port"], 4321)

    def test_main_arg_overrides_env(self) -> None:
        os.environ[PORT_ENV_VAR] = "4321"
        server_cls = self._run_main(["duck-server.py", "--port", "3000"])
        self.assertEqual(server_cls.call_args.kwargs["port"], 3000)

    def test_main_uses_web_tools_handler(self) -> None:
        server_cls = self._run_main(["duck-server.py"])
        self.assertIs(
            server_cls.call_args.kwargs["handler_class"], ds.WebToolsRequestHandler
        )


class TestDuckServer(unittest.TestCase):
    def test_default_host_port(self):
        srv = DuckServer()
        self.assertEqual(srv.host, DEFAULT_HOST)
        self.assertEqual(srv.port, DEFAULT_PORT)

    def test_custom_host_port(self):
        srv = DuckServer(host="127.0.0.1", port=9999)
        self.assertEqual(srv.host, "127.0.0.1")
        self.assertEqual(srv.port, 9999)

    def test_custom_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            srv = DuckServer(directory=tmpdir)
            self.assertEqual(srv.directory, tmpdir)

    def test_default_directory(self):
        srv = DuckServer()
        self.assertEqual(srv.directory, os.getcwd())

    def test_is_running_initially_false(self):
        srv = DuckServer()
        self.assertFalse(srv.is_running)

    def test_get_url(self):
        srv = DuckServer(port=3000)
        self.assertEqual(srv.get_url(), "http://localhost:3000/")

    def test_stop_when_not_running(self):
        srv = DuckServer()
        srv.stop()
        self.assertFalse(srv.is_running)

    def test_custom_handler_class(self):
        srv = DuckServer(handler_class=ds.WebToolsRequestHandler)
        self.assertIs(srv.handler_class, ds.WebToolsRequestHandler)


class TestDuckServerStartStop(unittest.TestCase):
    def setUp(self):
        self.port = _free_port()
        self.srv = DuckServer(port=self.port, host="127.0.0.1")

    def tearDown(self):
        if self.srv.is_running:
            self.srv.stop()

    def test_start_in_thread_and_stop(self):
        thread = self.srv.start_in_thread()
        self.assertIsInstance(thread, threading.Thread)
        for _ in range(20):
            if self.srv.is_running:
                break
            time.sleep(0.01)
        self.assertTrue(self.srv.is_running)
        self.srv.stop()
        self.assertFalse(self.srv.is_running)

    def test_double_stop(self):
        self.srv.start_in_thread()
        time.sleep(0.05)
        self.srv.stop()
        self.srv.stop()
        self.assertFalse(self.srv.is_running)

    def test_start_stop_multiple_times(self):
        self.srv.start_in_thread()
        time.sleep(0.05)
        self.srv.stop()
        self.assertFalse(self.srv.is_running)

        self.srv.start_in_thread()
        time.sleep(0.05)
        self.assertTrue(self.srv.is_running)
        self.srv.stop()
        self.assertFalse(self.srv.is_running)


class TestBaseBizHandler(unittest.TestCase):
    def test_init_res_is_none(self):
        h = BaseBizHandler()
        self.assertIsNone(h._res)

    def test_do_GET_raises_without_res(self):
        h = BaseBizHandler()
        req = Request("/", {}, b"", "GET", {}, ("127.0.0.1", 0))
        with self.assertRaises(AttributeError):
            h.do_GET(req)

    def test_do_POST_raises_without_res(self):
        h = BaseBizHandler()
        req = Request("/", {}, b"", "POST", {}, ("127.0.0.1", 0))
        with self.assertRaises(AttributeError):
            h.do_POST(req)

    def test_do_PUT_raises_without_res(self):
        h = BaseBizHandler()
        req = Request("/", {}, b"", "PUT", {}, ("127.0.0.1", 0))
        with self.assertRaises(AttributeError):
            h.do_PUT(req)

    def test_do_DELETE_raises_without_res(self):
        h = BaseBizHandler()
        req = Request("/", {}, b"", "DELETE", {}, ("127.0.0.1", 0))
        with self.assertRaises(AttributeError):
            h.do_DELETE(req)

    def test_get_json_body(self):
        h = BaseBizHandler()
        req = Request("/", {}, b'{"a":1}', "POST", {}, ("127.0.0.1", 0))
        self.assertEqual(h.get_json_body(req), {"a": 1})

    def test_get_json_body_empty(self):
        h = BaseBizHandler()
        req = Request("/", {}, b"", "POST", {}, ("127.0.0.1", 0))
        self.assertIsNone(h.get_json_body(req))

    def test_get_json_body_none(self):
        h = BaseBizHandler()
        req = Request("/", {}, None, "POST", {}, ("127.0.0.1", 0))
        self.assertIsNone(h.get_json_body(req))

    def test_get_json_body_invalid(self):
        h = BaseBizHandler()
        req = Request("/", {}, b"not json", "POST", {}, ("127.0.0.1", 0))
        with self.assertRaises(json.JSONDecodeError):
            h.get_json_body(req)


class TestDuckRequestHandlerClassVars(unittest.TestCase):
    def setUp(self):
        self._saved_routes = DuckRequestHandler.CUSTOM_ROUTES.copy()
        self._saved_origins = DuckRequestHandler.CORS_ORIGINS.copy()

    def tearDown(self):
        DuckRequestHandler.CUSTOM_ROUTES = self._saved_routes
        DuckRequestHandler.CORS_ORIGINS = self._saved_origins

    def test_default_cors_origins(self):
        self.assertEqual(DuckRequestHandler.CORS_ORIGINS, ["*"])

    def test_default_custom_routes(self):
        self.assertIsInstance(DuckRequestHandler.CUSTOM_ROUTES, dict)

    def test_register_and_reset_routes(self):
        class Dummy(BaseBizHandler):
            def do_GET(self, request):
                return {"ok": True}

        DuckRequestHandler.CUSTOM_ROUTES = {"/api/dummy": Dummy}
        self.assertIn("/api/dummy", DuckRequestHandler.CUSTOM_ROUTES)
        self.assertIs(DuckRequestHandler.CUSTOM_ROUTES["/api/dummy"], Dummy)

    def test_cors_origins_custom(self):
        DuckRequestHandler.CORS_ORIGINS = ["http://localhost:3000"]
        self.assertEqual(
            DuckRequestHandler.CORS_ORIGINS,
            ["http://localhost:3000"],
        )

    def test_command_cgi_route_constants(self):
        self.assertEqual(DuckRequestHandler.COMMAND_CGI_PATH, "/api/run_shell")
        self.assertEqual(
            DuckRequestHandler.COMMAND_CGI_MODULE, "duck_utils.server.command_cgi_util"
        )
        self.assertEqual(DuckRequestHandler.SCRIPT_CGI_PREFIX, "/api/wsgi/")
        self.assertEqual(DuckRequestHandler.SCRIPT_CGI_DIR, "wsgi")
        self.assertIn("/api/run_shell", DuckRequestHandler.SCRIPT_ALIASES)
        self.assertEqual(DuckRequestHandler.SCRIPT_ALIASES["/api/run_shell"], "run_shell.py")


class TestCreateServer(unittest.TestCase):
    def test_create_defaults(self):
        srv = create_server()
        self.assertIsInstance(srv, DuckServer)
        self.assertEqual(srv.host, DEFAULT_HOST)
        self.assertEqual(srv.port, DEFAULT_PORT)

    def test_create_with_args(self):
        srv = create_server(host="127.0.0.1", port=8080, directory="/tmp")
        self.assertEqual(srv.host, "127.0.0.1")
        self.assertEqual(srv.port, 8080)
        self.assertEqual(srv.directory, "/tmp")

    def test_create_server_is_duck_server(self):
        srv = create_server()
        self.assertIsInstance(srv, DuckServer)


class TestHandleCustomRoute(unittest.TestCase):
    def test_no_route_found(self):
        DummyHandler = type("DummyHandler", (DuckRequestHandler,), {})
        instance = DummyHandler.__new__(DummyHandler)
        instance.path = "/not-registered"
        instance.headers = {}
        instance.client_address = ("127.0.0.1", 0)
        instance.command = "GET"
        result = DuckRequestHandler.handle_custom_route(instance, "GET")
        self.assertFalse(result)


class TestCgiDispatch(unittest.TestCase):
    """CGI 模式：路由只负责派发，业务执行全部在独立 CGI 进程中。"""

    def setUp(self):
        # 本类验证的是 subprocess 降级路径，显式禁用 worker 池
        self._pool_patch = mock.patch.object(ws, "get_worker_pool", return_value=None)
        self._pool_patch.start()

    def tearDown(self):
        self._pool_patch.stop()

    def _instance(self, path: str = "/api/run_shell?command=abc"):
        instance = DuckRequestHandler.__new__(DuckRequestHandler)
        setattr(instance, "path", path)
        setattr(instance, "headers", {})
        setattr(instance, "client_address", ("127.0.0.1", 14081))
        setattr(instance, "server", SimpleNamespace(server_port=8123))
        setattr(instance, "directory", ds.WEB_TOOLS_ROOT)
        setattr(instance, "rfile", io.BytesIO(b""))
        setattr(instance, "wfile", io.BytesIO())
        return instance

    def test_parse_cgi_output(self):
        raw = (
            b"Status: 201 Created\r\n"
            b"Content-Type: application/json\r\n"
            b"X-Test: yes\r\n\r\n"
            b'{"ok":true}'
        )
        status, headers, body = ds.parse_cgi_output(raw)
        self.assertEqual(status, 201)
        self.assertEqual(headers, {
            "Content-Type": "application/json",
            "X-Test": "yes",
        })
        self.assertEqual(body, b'{"ok":true}')

    def test_parse_cgi_output_without_header_separator(self):
        status, headers, body = ds.parse_cgi_output(b"garbage")
        self.assertEqual(status, 500)
        self.assertEqual(headers, {})
        self.assertEqual(body, b"")

    def test_invoke_cgi_passes_cgi_environment(self):
        instance = self._instance()
        setattr(instance, "headers", {"Host": "localhost:8123", "Content-Type": "text/plain"})
        fake_proc = SimpleNamespace(
            stdout=b"Status: 200 OK\r\nContent-Type: application/json\r\n\r\n{}",
            stderr=b"",
            returncode=0,
        )
        with mock.patch.object(ws.subprocess, "run", return_value=fake_proc) as run:
            status, _headers, body = instance._invoke_cgi(
                "duck_utils.server.command_cgi_util", "/api/run_shell", "command=abc", "POST", b"hi"
            )
        self.assertEqual(status, 200)
        self.assertEqual(body, b"{}")
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["cwd"], ds.WEB_TOOLS_ROOT)
        self.assertEqual(kwargs["input"], b"hi")
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(run.call_args.args[0][:2], [sys.executable, "-m"])
        env = kwargs["env"]
        self.assertEqual(env["REQUEST_METHOD"], "POST")
        self.assertEqual(env["PATH_INFO"], "/api/run_shell")
        self.assertEqual(env["QUERY_STRING"], "command=abc")
        self.assertEqual(env["CONTENT_LENGTH"], "2")
        self.assertEqual(env["REMOTE_ADDR"], "127.0.0.1")
        self.assertEqual(env["GATEWAY_INTERFACE"], "CGI/1.1")
        self.assertIn("duck-rush", env["PYTHONPATH"])

    def test_invoke_cgi_timeout_and_failure(self):
        instance = self._instance()
        with mock.patch.object(
            ws.subprocess, "run",
            side_effect=subprocess.TimeoutExpired(cmd=["python"], timeout=1),
        ):
            status, _headers, body = instance._invoke_cgi("m", "/api/run_shell", "", "GET", b"")
        self.assertEqual(status, 504)
        self.assertIn(b"timeout", body)

        with mock.patch.object(ws.subprocess, "run", side_effect=OSError("boom")):
            status, _headers, _body = instance._invoke_cgi("m", "/api/run_shell", "", "GET", b"")
        self.assertEqual(status, 500)

    def test_handle_custom_route_writes_cgi_response(self):
        instance = self._instance()
        with mock.patch.object(
            instance, "_invoke_script",
            return_value=(200, {"Content-Type": "application/json"}, b'{"ok":1}'),
        ) as invoke, \
                mock.patch.object(instance, "send_response"), \
                mock.patch.object(instance, "send_header") as send_header, \
                mock.patch.object(instance, "end_headers"):
            handled = DuckRequestHandler.handle_custom_route(instance, "GET")
        self.assertTrue(handled)
        args = invoke.call_args.args
        self.assertTrue(args[0].endswith("wsgi" + os.sep + "run_shell.py"))
        self.assertEqual(args[1], "/api/run_shell")
        self.assertEqual(args[3], "command=abc")
        send_header.assert_any_call("Content-Type", "application/json")
        self.assertEqual(instance.wfile.getvalue(), b'{"ok":1}')

    def test_resolve_script_path_valid(self):
        instance = self._instance(path="/api/wsgi/md_browse.py?dir=x")
        resolved = DuckRequestHandler._resolve_script_path(instance, "/api/wsgi/md_browse.py")
        self.assertIsNotNone(resolved)
        script_path, script_name = resolved
        self.assertTrue(script_path.endswith("wsgi" + os.sep + "md_browse.py"))
        self.assertEqual(script_name, "/api/wsgi/md_browse.py")

    def test_resolve_script_path_alias(self):
        instance = self._instance(path="/api/run_shell?command=abc")
        resolved = DuckRequestHandler._resolve_script_path(instance, "/api/run_shell")
        self.assertIsNotNone(resolved)
        self.assertTrue(resolved[0].endswith("wsgi" + os.sep + "run_shell.py"))
        self.assertEqual(resolved[1], "/api/run_shell")

    def test_resolve_script_path_subdirectory(self):
        """允许子目录：/api/wsgi/<group>/<name>.py -> wsgi/<group>/<name>.py。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            group_dir = os.path.join(tmpdir, "wsgi", "group")
            os.makedirs(group_dir)
            script = os.path.join(group_dir, "nested.py")
            with open(script, "w", encoding="utf-8") as fp:
                fp.write("app = None\n")
            instance = self._instance()
            setattr(instance, "directory", tmpdir)
            resolved = DuckRequestHandler._resolve_script_path(
                instance, "/api/wsgi/group/nested.py"
            )
            self.assertIsNotNone(resolved)
            self.assertEqual(os.path.normcase(resolved[0]), os.path.normcase(script))
            self.assertEqual(resolved[1], "/api/wsgi/group/nested.py")

    def test_resolve_script_path_legacy_prefix(self):
        """旧 /api/cgi-bin/ 前缀仍指向同一 wsgi 目录。"""
        instance = self._instance(path="/api/cgi-bin/md_browse.py?dir=x")
        resolved = DuckRequestHandler._resolve_script_path(
            instance, "/api/cgi-bin/md_browse.py"
        )
        self.assertIsNotNone(resolved)
        self.assertTrue(resolved[0].endswith("wsgi" + os.sep + "md_browse.py"))
        self.assertEqual(resolved[1], "/api/cgi-bin/md_browse.py")

    def test_resolve_script_path_rejects_traversal(self):
        instance = self._instance()
        for bad in (
            "/api/wsgi/../duck-server.py",
            "/api/wsgi/nested/md_browse.py",
            "/api/wsgi/no_such.py",
            "/api/wsgi/md_browse.txt",
            "/api/other/md_browse.py",
        ):
            self.assertIsNone(
                DuckRequestHandler._resolve_script_path(instance, bad), bad
            )

    def test_invoke_script_uses_shell_false(self):
        instance = self._instance(path="/api/wsgi/md_browse.py?dir=x")
        fake_proc = SimpleNamespace(
            stdout=b"Status: 200 OK\r\nContent-Type: application/json\r\n\r\n{}",
            stderr=b"", returncode=0,
        )
        script_path = os.path.join(ds.WEB_TOOLS_ROOT, "wsgi", "md_browse.py")
        with mock.patch.object(ws.subprocess, "run", return_value=fake_proc) as run:
            status, _headers, body = instance._invoke_script(
                script_path, "/api/wsgi/md_browse.py",
                "/api/wsgi/md_browse.py", "dir=x", "GET", b"",
            )
        self.assertEqual(status, 200)
        self.assertEqual(body, b"{}")
        kwargs = run.call_args.kwargs
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(run.call_args.args[0], [sys.executable, script_path])
        env = kwargs["env"]
        self.assertEqual(env["SCRIPT_NAME"], "/api/wsgi/md_browse.py")
        self.assertEqual(env["QUERY_STRING"], "dir=x")

    def test_safe_reason_phrase(self):
        self.assertEqual(ds.safe_reason_phrase(None), "")
        self.assertEqual(ds.safe_reason_phrase("Internal Server Error"), "Internal Server Error")
        phrase = ds.safe_reason_phrase("连接被中止：中文")
        self.assertTrue(all(ord(ch) < 256 for ch in phrase))


class TestCacheBusting(unittest.TestCase):
    def test_append_cache_param(self):
        self.assertEqual(ds.append_cache_param("a.js", "v", "123"), "a.js?v=123")
        self.assertEqual(ds.append_cache_param("a.js?x=1#top", "v", "123"), "a.js?x=1&v=123#top")
        self.assertEqual(ds.append_cache_param("a.js?v=9", "v", "123"), "a.js?v=9")

    def test_add_cache_bust(self):
        html = (
            '<link rel="stylesheet" href="../css/markdown.css">'
            '<script src="../js/markdown.js?v=1"></script>'
            '<img src="pic.png#frag">'
            '<a href="https://example.com/a.js">x</a>'
            '<a href="other.html">x</a>'
        )
        out = ds.add_cache_bust(html, 123)
        self.assertIn('href="../css/markdown.css?v=123"', out)
        self.assertIn('src="../js/markdown.js?v=1"', out)
        self.assertIn('src="pic.png?v=123#frag"', out)
        self.assertIn('href="https://example.com/a.js"', out)
        self.assertIn('href="other.html"', out)

    def test_add_cache_bust_per_asset_version(self):
        html = '<script src="../../js/calendar.js"></script><link rel="stylesheet" href="../../css/calendar.css">'
        out = ds.add_cache_bust(html, version_of=lambda p: "mtime-" + os.path.basename(p))
        self.assertIn('src="../../js/calendar.js?v=mtime-calendar.js"', out)
        self.assertIn('href="../../css/calendar.css?v=mtime-calendar.css"', out)

    def test_html_response_injects_ts(self):
        old_cwd = os.getcwd()
        port = _free_port()
        srv = DuckServer(
            port=port, host="127.0.0.1", directory=WEB_TOOLS_DIR,
            handler_class=ds.WebToolsRequestHandler,
        )
        try:
            srv.start_in_thread()
            for _ in range(50):
                if srv.is_running:
                    break
                time.sleep(0.01)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", "/pages/markdown.html")
                response = conn.getresponse()
                body = response.read().decode("utf-8")
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                js_mtime = os.stat(os.path.join(WEB_TOOLS_DIR, "js", "markdown.js")).st_mtime_ns
                css_mtime = os.stat(os.path.join(WEB_TOOLS_DIR, "css", "markdown.css")).st_mtime_ns
                self.assertIn("js/markdown.js?v=" + str(js_mtime), body)
                self.assertIn("css/markdown.css?v=" + str(css_mtime), body)
            finally:
                conn.close()
        finally:
            if srv.is_running:
                srv.stop()
            os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
