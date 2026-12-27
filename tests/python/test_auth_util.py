# -*- coding: utf-8 -*-
"""Web 服务 Token 校验（参考 duck-files）的单元测试与真实 HTTP 端到端测试。

直接运行: python tests/python/test_auth_util.py
"""

import http.client
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from typing import Any, Dict, Optional
from unittest import mock
from urllib.parse import quote

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
WEB_TOOLS_DIR = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")

from duck_utils.server import auth_util, duck_server, terminal_util

TEST_TOKEN = "test-token-12345678"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class AuthUtilTest(unittest.TestCase):
    def test_resolve_auth_generates_and_persists_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            enabled, token_value = auth_util.resolve_auth(config_dir=tmpdir)
            self.assertTrue(enabled)
            self.assertGreaterEqual(len(token_value), auth_util.MIN_TOKEN_LEN)
            self.assertEqual(auth_util.load_config(tmpdir)["token"], token_value)
            # 重启复用持久化令牌
            self.assertEqual(auth_util.resolve_auth(config_dir=tmpdir), (True, token_value))
            # CLI 令牌覆盖配置（仅本次生效）
            self.assertEqual(
                auth_util.resolve_auth("cli-token-value", config_dir=tmpdir),
                (True, "cli-token-value"),
            )
            self.assertEqual(auth_util.load_config(tmpdir)["token"], token_value)
            # --no-auth 与环境变量关闭校验
            self.assertEqual(auth_util.resolve_auth(no_auth=True, config_dir=tmpdir), (False, ""))
            with mock.patch.dict(os.environ, {auth_util.NO_AUTH_ENV_VAR: "1"}):
                self.assertEqual(auth_util.resolve_auth(config_dir=tmpdir), (False, ""))
            with mock.patch.dict(os.environ, {auth_util.TOKEN_ENV_VAR: "env-token-value"}):
                self.assertEqual(auth_util.resolve_auth(config_dir=tmpdir),
                                 (True, "env-token-value"))

    def test_resolve_auth_writes_token_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            enabled, token_value = auth_util.resolve_auth(config_dir=tmpdir)
            self.assertTrue(enabled)
            self.assertEqual(auth_util.read_token_file(tmpdir), token_value)
            with open(auth_util.token_file_path(tmpdir), "r", encoding="utf-8") as fp:
                self.assertEqual(fp.read().strip(), token_value)
            # CLI 覆盖的生效令牌同样落盘，供 duck-web-tools 读取拼接免登录 URL
            self.assertEqual(
                auth_util.resolve_auth("cli-token-value", config_dir=tmpdir),
                (True, "cli-token-value"),
            )
            self.assertEqual(auth_util.read_token_file(tmpdir), "cli-token-value")
            # 纯文本文件缺失时回退到 auth.json
            os.unlink(auth_util.token_file_path(tmpdir))
            self.assertEqual(auth_util.read_token_file(tmpdir), token_value)
            # 符号链接保护
            with mock.patch("os.path.islink", return_value=True):
                self.assertFalse(auth_util.save_token_file("new-token", tmpdir))
            self.assertEqual(auth_util.read_token_file(tmpdir), token_value)

    def test_config_disabled_and_symbolic_link_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            self.assertTrue(auth_util.save_config({"enabled": False, "token": ""}, tmpdir))
            self.assertEqual(auth_util.resolve_auth(config_dir=tmpdir), (False, ""))
            with mock.patch("os.path.islink", return_value=True):
                self.assertFalse(auth_util.save_config({"enabled": True}, tmpdir))
            with open(auth_util.config_path(tmpdir), "r", encoding="utf-8") as fp:
                self.assertFalse(json.load(fp)["enabled"])

    def test_extract_token_channels_and_validation(self) -> None:
        headers = {
            auth_util.HEADER_NAME: "hdr-token",
            "Authorization": "Bearer bearer-token",
        }
        self.assertEqual(
            auth_util.extract_request_token(headers, "duck_token=cookie-token", {"token": "q-token"}),
            "hdr-token",
        )
        self.assertEqual(
            auth_util.extract_request_token(
                {"Authorization": "bearer bearer-token"}, "duck_token=cookie-token"
            ),
            "bearer-token",
        )
        self.assertEqual(
            auth_util.extract_request_token({}, "foo=bar; duck_token=cookie-token"),
            "cookie-token",
        )
        self.assertEqual(auth_util.extract_request_token({}, "", {"token": "q-token"}), "q-token")
        self.assertEqual(auth_util.extract_request_token({}, ""), "")
        self.assertTrue(auth_util.is_valid(TEST_TOKEN, TEST_TOKEN))
        self.assertFalse(auth_util.is_valid("wrong", TEST_TOKEN))
        self.assertFalse(auth_util.is_valid("", ""))
        self.assertFalse(auth_util.is_valid(TEST_TOKEN, ""))
        self.assertEqual(
            auth_util.extract_request_tokens(headers, "duck_token=cookie-token",
                                             {"token": "q-token"}),
            ["hdr-token", "bearer-token", "cookie-token", "q-token"],
        )
        self.assertTrue(auth_util.is_valid_any(["stale-cookie", TEST_TOKEN], TEST_TOKEN))
        self.assertFalse(auth_util.is_valid_any(["stale-cookie", "bad"], TEST_TOKEN))
        self.assertTrue(auth_util.is_public_path("/login"))
        self.assertFalse(auth_util.is_public_path("/pages/terminal.html"))

    def test_url_helpers_and_login_page(self) -> None:
        self.assertEqual(auth_util.safe_next("/pages/terminal.html?session=abc"),
                         "/pages/terminal.html?session=abc")
        for bad in ("https://evil.example", "//evil.example", "/\\evil", "/a\r\nb"):
            self.assertEqual(auth_util.safe_next(bad), "/")
        self.assertEqual(
            auth_util.strip_token("/pages/terminal.html?session=abc&token=secret"),
            "/pages/terminal.html?session=abc",
        )
        self.assertEqual(
            auth_util.browser_url("http://localhost:8000/index.html", TEST_TOKEN),
            "http://localhost:8000/index.html?token=" + TEST_TOKEN,
        )
        status, page = auth_util.render_login_page("https://evil.example", "<script>")
        self.assertEqual(status, 200)
        self.assertIn('value="/"', page)
        self.assertIn('<div class="error" role="alert">&lt;script&gt;</div>', page)
        header = auth_util.set_cookie_header(TEST_TOKEN)
        self.assertNotIn("HttpOnly", header)
        self.assertIn("SameSite=Lax", header)
        self.assertIn("Max-Age=0", auth_util.set_cookie_header("", clear=True))

    def test_login_limiter(self) -> None:
        limiter = auth_util.LoginLimiter()
        limiter.MAX_FAILURES = 2
        self.assertFalse(limiter.blocked("127.0.0.1"))
        limiter.fail("127.0.0.1")
        self.assertFalse(limiter.blocked("127.0.0.1"))
        limiter.fail("127.0.0.1")
        self.assertTrue(limiter.blocked("127.0.0.1"))
        limiter.success("127.0.0.1")
        self.assertFalse(limiter.blocked("127.0.0.1"))


class WebAuthIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.port = free_port()
        auth_util.LIMITER = auth_util.LoginLimiter()
        terminal_util._manager = None
        self.old_cwd = os.getcwd()
        os.chdir(PROJECT_ROOT)
        self.server = duck_server.DuckServer(
            port=self.port, host="127.0.0.1", directory=WEB_TOOLS_DIR,
            handler_class=duck_server.WebToolsRequestHandler,
            auth_required=True, auth_token=TEST_TOKEN,
        )
        self.server.start_in_thread()
        for _ in range(100):
            if self.server.is_running:
                break
            time.sleep(0.02)
        self.assertTrue(self.server.is_running)

    def tearDown(self) -> None:
        self.server.stop()
        os.chdir(self.old_cwd)
        if terminal_util._manager is not None:
            terminal_util._manager.close_all()
        terminal_util._manager = None
        auth_util.LIMITER = auth_util.LoginLimiter()

    def request(self, method: str, path: str, body: Optional[str] = None,
                headers: Optional[Dict[str, str]] = None) -> Any:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def test_full_auth_flow(self) -> None:
        # 未授权：页面 303 跳登录，API 401 JSON
        status, headers, _ = self.request("GET", "/pages/terminal.html")
        self.assertEqual(status, 303)
        self.assertEqual(headers.get("Location"),
                         "/login?next=%2Fpages%2Fterminal.html")
        status, _, body = self.request("GET", "/api/terminal/stats")
        self.assertEqual(status, 401)
        payload = json.loads(body.decode("utf-8"))
        self.assertFalse(payload["success"])
        self.assertEqual(payload["code"], "401")

        # 登录页可访问，错误令牌被拒
        status, _, body = self.request("GET", "/login?next=/pages/terminal.html")
        self.assertEqual(status, 200)
        self.assertIn("需要访问令牌", body.decode("utf-8"))
        form = "next=%2Fpages%2Fterminal.html&token=wrong"
        status, _, body = self.request(
            "POST", "/login", form, {"Content-Type": "application/x-www-form-urlencoded"}
        )
        self.assertEqual(status, 401)
        self.assertIn("访问令牌不正确", body.decode("utf-8"))

        # 正确令牌写入普通 Cookie 并跳回目标页
        form = "next=%2Fpages%2Fterminal.html&token=" + TEST_TOKEN
        status, headers, _ = self.request(
            "POST", "/login", form, {"Content-Type": "application/x-www-form-urlencoded"}
        )
        self.assertEqual(status, 303)
        self.assertEqual(headers.get("Location"), "/pages/terminal.html")
        cookie = headers.get("Set-Cookie", "")
        self.assertIn("duck_token=" + TEST_TOKEN, cookie)
        self.assertNotIn("HttpOnly", cookie)
        cookie_pair = cookie.split(";", 1)[0]

        # 带 Cookie 可访问页面与 API，且能打开任意目录的终端
        status, _, body = self.request("GET", "/pages/terminal.html",
                                       headers={"Cookie": cookie_pair})
        self.assertEqual(status, 200)
        self.assertIn("xterm", body.decode("utf-8"))
        status, _, body = self.request("GET", "/api/terminal/stats",
                                       headers={"Cookie": cookie_pair})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body.decode("utf-8"))["success"])

        outside_cwd = os.path.realpath(os.path.dirname(PROJECT_ROOT))
        status, _, body = self.request(
            "POST", "/api/terminal/open",
            json.dumps({"cols": 80, "rows": 24, "cwd": outside_cwd}),
            {"Cookie": cookie_pair, "Content-Type": "application/json"},
        )
        self.assertEqual(status, 200, body)
        sid = json.loads(body.decode("utf-8"))["data"]["session"]
        self.assertEqual(json.loads(body.decode("utf-8"))["data"]["cwd"], outside_cwd)
        status, _, _ = self.request(
            "POST", "/api/terminal/close", json.dumps({"session": sid}),
            {"Cookie": cookie_pair, "Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)

        # 头部令牌通道
        for hdr in ({"X-Duck-Token": TEST_TOKEN},
                    {"Authorization": "Bearer " + TEST_TOKEN}):
            status, _, body = self.request("GET", "/api/terminal/stats", headers=hdr)
            self.assertEqual(status, 200, hdr)
            self.assertTrue(json.loads(body.decode("utf-8"))["success"])

        # 查询参数令牌：写 Cookie 后 303 到剥离 token 的干净 URL
        status, headers, _ = self.request(
            "GET", "/pages/terminal.html?session=abc&token=" + TEST_TOKEN
        )
        self.assertEqual(status, 303)
        self.assertEqual(headers.get("Location"), "/pages/terminal.html?session=abc")
        cookie = headers.get("Set-Cookie", "")
        self.assertIn("duck_token=" + TEST_TOKEN, cookie)
        self.assertNotIn("HttpOnly", cookie)
        status, _, body = self.request(
            "GET", "/pages/terminal.html?session=abc",
            headers={"Cookie": cookie.split(";", 1)[0]},
        )
        self.assertEqual(status, 200)
        self.assertIn("Web 终端", body.decode("utf-8"))
        status, _, body = self.request("GET", "/api/terminal/stats?token=" + TEST_TOKEN)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body.decode("utf-8"))["success"])

        # 浏览器残留旧/无效 Cookie 时，正确的免登录 URL 仍应覆盖旧 Cookie 并剥离 token
        status, headers, _ = self.request(
            "GET", "/pages/terminal.html?token=" + TEST_TOKEN,
            headers={"Cookie": "duck_token=stale-old-token"},
        )
        self.assertEqual(status, 303)
        self.assertEqual(headers.get("Location"), "/pages/terminal.html")
        self.assertIn("duck_token=" + TEST_TOKEN, headers.get("Set-Cookie", ""))

        # /login 的 next 若携带 token，重定向时同样剥离
        next_path = quote("/pages/terminal.html?token=" + TEST_TOKEN, safe="")
        status, headers, _ = self.request(
            "GET", "/login?next=" + next_path + "&token=" + TEST_TOKEN
        )
        self.assertEqual(status, 303)
        self.assertEqual(headers.get("Location"), "/pages/terminal.html")
        form = "next=" + next_path + "&token=" + TEST_TOKEN
        status, headers, _ = self.request(
            "POST", "/login", form, {"Content-Type": "application/x-www-form-urlencoded"}
        )
        self.assertEqual(status, 303)
        self.assertEqual(headers.get("Location"), "/pages/terminal.html")

        # 退出清除 Cookie
        status, headers, _ = self.request("GET", "/logout")
        self.assertEqual(status, 303)
        self.assertEqual(headers.get("Location"), "/login")
        self.assertIn("Max-Age=0", headers.get("Set-Cookie", ""))

    def test_auth_disabled_allows_anonymous(self) -> None:
        setattr(self.server._server, "auth_required", False)
        status, _, body = self.request("GET", "/api/terminal/stats")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body.decode("utf-8"))["success"])
        status, _, _ = self.request("GET", "/pages/terminal.html")
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
