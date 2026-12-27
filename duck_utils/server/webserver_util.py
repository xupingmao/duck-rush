# -*- coding: utf-8 -*-
"""通用轻量 HTTP 服务器（仅依赖标准库，可被任意 duck 命令复用）。

能力：
- 静态文件服务（含 HTML 静态资源 cache-bust 注入）与统一 CORS 响应；
- ``/api/wsgi/<name>.py?<query>`` 脚本 WSGI：每个 .py 一个 API，允许子目录
  （``/api/wsgi/<group>/<name>.py`` 对应 ``<服务目录>/wsgi/<group>/<name>.py``）；
  旧前缀 ``/api/cgi-bin/`` 仍兼容指向同一目录。查询参数经 WSGI environ 传入；
- ``/api/run_shell?command=<base64>`` 通用命令 CGI：base64 命令交给独立 CGI
  进程执行（保留原能力，仅改路径）；
- ``/api/*`` 自定义路由：只做白名单判定，业务处理交给按请求拉起的 CGI 进程；
- 端口解析（参数 > 环境变量 > 默认值）、``DuckServer`` 生命周期封装。

复用方只需三步::

    from duck_utils.server import webserver_util as ws

    ws.DuckRequestHandler.CUSTOM_ROUTES.update({"/api/foo": FooHandler})
    ws.DuckRequestHandler.CGI_MODULE_RESOLVER = my_resolver
    ws.DuckServer(port=8000, directory="/my/web").start()

``CGI_MODULE_RESOLVER`` 是可选的 ``(path) -> module_name`` 回调：返回 None 表示
该路径不走 CGI。路由表仍然由复用方自行注册，通用层不内置任何业务路由。
"""

import os
import re
import sys
import json
import time
import socket
import logging
import threading
import subprocess
from typing import Any, Callable, ClassVar, Dict, List, Optional, Tuple, Type
from http.server import HTTPServer, SimpleHTTPRequestHandler
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, urlparse, unquote, quote

from . import auth_util
from .cgi_util import APIResponse, Request, parse_cgi_output

DEFAULT_PORT: int = 8000
PORT_ENV_VAR: str = "DUCK_SERVER_PORT"
DEFAULT_HOST: str = "0.0.0.0"
CGI_TIMEOUT_SECONDS: int = 60
# 自定义路由请求体硬上限 20MB（CSV 上传 10MB + 2MB 余量；防无界 rfile.read）
MAX_REQUEST_BYTES: int = 20 * 1024 * 1024
MAX_LOGIN_BODY_BYTES: int = 64 * 1024  # 登录表单请求体 64 KB
POOL_DISABLED_ENV_VAR: str = "DUCK_CGI_POOL"
SCRIPT_IDLE_ENV_VAR: str = "DUCK_CGI_SCRIPT_IDLE"
SCRIPT_MAX_ENV_VAR: str = "DUCK_CGI_SCRIPT_MAX"

CgiModuleResolver = Callable[[str], Optional[str]]


class _AuthHandled(Exception):
    """内部信号：鉴权已发送拒绝/重定向响应，结束本次请求处理。"""

# worker 池单例（懒加载）：默认启用，设置 DUCK_CGI_POOL=0 可关闭并回退到
# 每请求独立子进程的兼容路径。进程内执行把 CGI 延迟从数百毫秒降到毫秒级。
_worker_pool: Optional[Any] = None
_worker_pool_lock = threading.Lock()


def get_worker_pool() -> Any:
    """返回共享 worker 池；首次调用时按配置创建。"""
    global _worker_pool
    if os.environ.get(POOL_DISABLED_ENV_VAR, "").strip() in ("0", "false", "no"):
        return None
    if _worker_pool is None:
        with _worker_pool_lock:
            if _worker_pool is None:
                from .cgi_worker_pool import CgiWorkerPool

                try:
                    idle_seconds = float(os.environ.get(SCRIPT_IDLE_ENV_VAR, "300"))
                except ValueError:
                    idle_seconds = 300.0
                try:
                    max_entries = int(os.environ.get(SCRIPT_MAX_ENV_VAR, "32"))
                except ValueError:
                    max_entries = 32
                _worker_pool = CgiWorkerPool(
                    workers=2,
                    timeout=CGI_TIMEOUT_SECONDS,
                    preload=["duck_utils.server.wsgi_util", "duck_utils.server.cgi_util",
                             "duck_utils.server.markdown_util",
                             "duck_utils.server.scripts_api",
                             "duck_utils.server.command_cgi_util"],
                    idle_seconds=idle_seconds,
                    max_entries=max_entries,
                )
                log.info("WSGI worker 池已启动 (2 workers, idle=%ss, max=%s)",
                         idle_seconds, max_entries)
    return _worker_pool


def shutdown_worker_pool() -> None:
    """关闭共享 worker 池（服务停止时调用）。"""
    global _worker_pool
    with _worker_pool_lock:
        if _worker_pool is not None:
            try:
                _worker_pool.shutdown()
            except Exception:
                log.exception("关闭 CGI worker 池失败")
            _worker_pool = None


class DualStackHTTPServer(HTTPServer):
    """同时监听 IPv4/IPv6 的 HTTPServer。

    Windows 上 ``localhost`` 会优先解析到 ``::1``；若服务只绑在 0.0.0.0（IPv4），
    浏览器要等 IPv6 连接失败后再回落到 IPv4，实测约 2 秒。绑定 ``::`` 并关闭
    IPV6_V6ONLY 可同时接受两种地址，消除这段回落延迟。不支持时由调用方回退。
    """

    address_family = socket.AF_INET6

    def server_bind(self) -> None:
        if hasattr(socket, "IPV6_V6ONLY"):
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except OSError:
                pass
        super().server_bind()


class _ThreadingMixIn(ThreadingMixIn):
    """每请求一个守护线程；未处理完的请求不会阻止服务退出。"""

    daemon_threads = True
    request_queue_size = 128


class ThreadingDualStackHTTPServer(_ThreadingMixIn, DualStackHTTPServer):
    """双栈 + 多线程 HTTP 服务：允许并发请求同时进入 worker 池。"""


class ThreadingHTTPServer(_ThreadingMixIn, HTTPServer):
    """IPv4 + 多线程 HTTP 服务（双栈不可用时的回退）。"""


logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
log: logging.Logger = logging.getLogger("duck-server")


class ServerConfig:
    debug_log: bool = False


def safe_reason_phrase(message: Optional[str]) -> str:
    """把错误信息转成可安全写入 HTTP 状态行的文本。

    BaseHTTPRequestHandler 用 latin-1 编码状态行，中文异常文案直接传进去会抛
    UnicodeEncodeError，反而把真正的错误淹没掉。
    """
    if not message:
        return ""
    return message.encode("latin-1", "replace").decode("latin-1")


# 进程启动时间戳，用作静态资源缓存破坏版本号；每次启动都会变化。
START_TS: int = int(time.time())
CACHE_BUST_PARAM: str = "v"
_CACHE_ASSET_EXTENSIONS = (
    ".js", ".mjs", ".css", ".png", ".jpg", ".jpeg", ".gif",
    ".webp", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".eot",
)
_RESOURCE_ATTR_RE = re.compile(r"\b(src|href)\s*=\s*([\"'])(.*?)\2", re.IGNORECASE)
_EXTERNAL_URL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:", re.IGNORECASE)


def append_cache_param(url: str, key: str, value: str) -> str:
    """给 URL 追加查询参数；已有同名参数或片段时保持结构。"""
    base, hash_mark, fragment = url.partition("#")
    if "?" in base:
        pairs = base.split("?", 1)[1].split("&")
        if any(pair.split("=", 1)[0] == key for pair in pairs):
            return url
        base += "&" + key + "=" + value
    else:
        base += "?" + key + "=" + value
    return base + ("#" + fragment if hash_mark else "")


def add_cache_bust(
    html: str,
    ts: Optional[int] = None,
    version_of: Optional[Callable[[str], Optional[str]]] = None,
) -> str:
    """给 HTML 中的本地静态资源引用追加 ``?v=<版本号>``。

    默认使用进程启动时间戳；传入 ``version_of`` 时按资源路径逐个解析版本号
    （通常取文件 mtime_ns），使文件改动无需重启服务即可绕过浏览器缓存。
    """
    fallback = str(START_TS if ts is None else ts)

    def replace(match: "re.Match[str]") -> str:
        url = match.group(3)
        stripped = url.strip()
        if not stripped or stripped.startswith(("#", "//", "data:", "javascript:", "mailto:")):
            return match.group(0)
        if _EXTERNAL_URL_RE.match(stripped):
            return match.group(0)
        path = stripped.split("?", 1)[0].split("#", 1)[0]
        if not path.lower().endswith(_CACHE_ASSET_EXTENSIONS):
            return match.group(0)
        version = fallback
        if version_of is not None:
            resolved = version_of(path)
            if resolved:
                version = resolved
        return match.group(1) + "=" + match.group(2) + append_cache_param(
            url, CACHE_BUST_PARAM, version
        ) + match.group(2)

    return _RESOURCE_ATTR_RE.sub(replace, html)


def resolve_port(port: Optional[int] = None) -> int:
    """按优先级解析监听端口：参数 > 环境变量 > 默认值。"""
    if port is not None:
        return port

    raw_value = os.environ.get(PORT_ENV_VAR)
    if raw_value:
        try:
            env_port = int(raw_value.strip())
        except ValueError:
            log.warning(
                "环境变量 %s=%r 不是有效端口，使用默认值 %d",
                PORT_ENV_VAR, raw_value, DEFAULT_PORT,
            )
        else:
            if 1 <= env_port <= 65535:
                return env_port
            log.warning(
                "环境变量 %s=%d 超出端口范围，使用默认值 %d",
                PORT_ENV_VAR, env_port, DEFAULT_PORT,
            )
    return DEFAULT_PORT


class BaseBizHandler:
    """业务处理器基类 — 通过 self.send_*() 输出响应，request 参数为输入。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def do_GET(self, request: Request) -> Any:
        self.send_error(405)

    def do_POST(self, request: Request) -> Any:
        self.send_error(405)

    def do_PUT(self, request: Request) -> Any:
        self.send_error(405)

    def do_DELETE(self, request: Request) -> Any:
        self.send_error(405)

    def send_json(self, data: Any, status: int = 200) -> None:
        self._res.send_json(data, status)

    def send_text(
        self,
        text: str,
        status: int = 200,
        content_type: str = "text/plain; charset=utf-8",
    ) -> None:
        self._res.send_text(text, status, content_type)

    def send_error(self, code: int, message: Optional[str] = None) -> None:
        self._res.send_error(code, message)

    def get_json_body(self, request: Request) -> Any:
        return json.loads(request.body) if request.body else None


class DuckRequestHandler(SimpleHTTPRequestHandler):
    """HTTP 请求处理器 — 静态文件服务 + CGI 路由分发。"""

    CORS_ORIGINS: ClassVar[List[str]] = ["*"]

    # 需要指定 charset=utf-8 的文本文件扩展名
    _TEXT_EXTENSIONS: ClassVar[set] = {
        ".js", ".css", ".html", ".htm", ".json", ".svg",
        ".xml", ".txt", ".md", ".mjs", ".cjs", ".vue",
    }

    # 自定义路由表：{path: BaseBizHandler 子类}，由复用方注册
    CUSTOM_ROUTES: ClassVar[Dict[str, Type[BaseBizHandler]]] = {}
    # 由复用方注入的路径 -> CGI 模块解析器；返回 None 表示不走 CGI
    CGI_MODULE_RESOLVER: ClassVar[Optional[CgiModuleResolver]] = None
    # 通用命令 CGI：固定路径 + 固定入口模块，不依赖 CUSTOM_ROUTES
    COMMAND_CGI_PATH: ClassVar[str] = "/api/run_shell"
    COMMAND_CGI_MODULE: ClassVar[str] = "duck_utils.server.command_cgi_util"
    # 脚本 WSGI：/api/wsgi/<name>.py?<query> -> <服务目录>/wsgi/<name>.py
    # 允许子目录：/api/wsgi/<group>/<name>.py -> wsgi/<group>/<name>.py
    SCRIPT_CGI_PREFIX: ClassVar[str] = "/api/wsgi/"
    # 兼容旧前缀：仍指向同一个 wsgi 目录，避免已有调用方失效
    LEGACY_SCRIPT_CGI_PREFIXES: ClassVar[Tuple[str, ...]] = ("/api/cgi-bin/",)
    SCRIPT_CGI_DIR: ClassVar[str] = "wsgi"
    # 段名合法字符 + 以 .py 结尾；拒绝 . .. 空段与反斜杠，防路径穿越
    SCRIPT_NAME_RE: ClassVar["re.Pattern[str]"] = re.compile(
        r"^[A-Za-z0-9_][A-Za-z0-9_-]*(?:/[A-Za-z0-9_][A-Za-z0-9_-]*)*\.py$"
    )
    # 路径别名：把简洁路径映射到 wsgi 下的脚本（如 /api/run_shell -> run_shell.py）
    SCRIPT_ALIASES: ClassVar[Dict[str, str]] = {}
    # 进程内直连路由：{path: (handler, method, query, body) -> (status, payload)}
    # 在 HTTP 服务主线程执行，适用于需要访问主进程单例（如 worker 池）的接口。
    IN_PROCESS_ROUTES: ClassVar[
        Dict[str, Callable[[Any, str, Dict[str, str], bytes], Tuple[int, Any]]]
    ] = {}
    # Token 校验：默认关闭以保持通用库与既有测试兼容；服务入口可显式开启，
    # 也可在 DuckServer 上按实例注入 auth_required / auth_token。
    AUTH_REQUIRED: ClassVar[bool] = False
    AUTH_TOKEN: ClassVar[str] = ""

    def handle_one_request(self) -> None:
        """鉴权拦截 + 统一兜住客户端提前断开连接的异常。

        浏览器取消导航、刷新或预加载页面时会在响应体写完前关闭 socket，
        Windows 上表现为 ConnectionAbortedError [WinError 10053]（也可能是
        ConnectionResetError / BrokenPipeError）。这类异常无需向上抛给
        socketserver 打印整段 traceback，直接结束当前连接即可。
        """
        try:
            super().handle_one_request()
        except _AuthHandled:
            return
        except ConnectionError as e:
            log.debug("客户端已断开连接: %s", e)
            self.close_connection = True

    # ── Token 校验 ────────────────────────────

    def parse_request(self) -> bool:
        """解析请求行/头后立即鉴权，避免业务路由产生副作用。"""
        if not super().parse_request():
            return False
        self._pending_auth_headers: Dict[str, str] = {}
        if not self._check_auth():
            raise _AuthHandled()
        return True

    def _auth_config(self) -> Tuple[bool, str]:
        enabled = bool(getattr(self.server, "auth_required", type(self).AUTH_REQUIRED))
        token_value = str(getattr(self.server, "auth_token", type(self).AUTH_TOKEN) or "")
        return enabled, token_value

    def _read_bounded_body(self, limit: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except (TypeError, ValueError):
            length = 0
        if length <= 0:
            return b""
        if length > limit:
            self.send_error(413, "Request Entity Too Large")
            return b""
        return self.rfile.read(length)

    def _send_html(self, html_text: str, status: int = 200,
                   extra_headers: Optional[Dict[str, str]] = None) -> None:
        body = html_text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_redirect(self, location: str,
                       extra_headers: Optional[Dict[str, str]] = None) -> None:
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def _handle_auth_endpoint(self, method: str, parsed: Any,
                              expected_token: str) -> bool:
        """处理 /login、/logout；返回 True 表示本请求已响应完毕。"""
        path = parsed.path.rstrip("/") or "/"
        if path == "/logout":
            headers = {"Set-Cookie": auth_util.set_cookie_header("", clear=True)}
            self._send_redirect("/login", headers)
            return True
        if path != "/login":
            return False
        query = {key: values[0] for key, values in
                 parse_qs(parsed.query, keep_blank_values=True).items() if values}
        secure = str(self.headers.get("X-Forwarded-Proto", "")).lower() == "https"
        if method == "GET":
            target = auth_util.safe_next(query.get("next", auth_util.DEFAULT_NEXT))
            tokens = auth_util.extract_request_tokens(
                self.headers, str(self.headers.get("Cookie", "") or ""), query
            )
            if auth_util.is_valid_any(tokens, expected_token):
                self._send_redirect(target)
                return True
            status, page = auth_util.render_login_page(target)
            self._send_html(page, status)
            return True
        if method == "POST":
            body = self._read_bounded_body(MAX_LOGIN_BODY_BYTES)
            if self.command == "HEAD" or (len(body) == 0 and
                                          int(self.headers.get("Content-Length", 0) or 0) > MAX_LOGIN_BODY_BYTES):
                return True
            form = {key: values[0] for key, values in
                    parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True).items() if values}
            target = auth_util.safe_next(form.get("next", auth_util.DEFAULT_NEXT))
            client = str(self.client_address[0]) if self.client_address else "unknown"
            if auth_util.LIMITER.blocked(client):
                status, page = auth_util.render_login_page(
                    target, "尝试次数过多，请 1 分钟后再试", 429
                )
                self._send_html(page, status)
                return True
            provided = str(form.get("token", "") or "").strip()
            if not auth_util.is_valid(provided, expected_token):
                auth_util.LIMITER.fail(client)
                status, page = auth_util.render_login_page(target, "访问令牌不正确", 401)
                self._send_html(page, status)
                return True
            auth_util.LIMITER.success(client)
            headers = {"Set-Cookie": auth_util.set_cookie_header(expected_token, secure=secure)}
            self._send_redirect(target, headers)
            return True
        return False

    def _check_auth(self) -> bool:
        """校验访问令牌；返回 False 表示已发送登录/401 响应，不再分发业务路由。"""
        enabled, expected = self._auth_config()
        if not enabled or not expected:
            return True
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        method = str(self.command or "GET").upper()
        if auth_util.is_public_path(path):
            return not self._handle_auth_endpoint(method, parsed, expected)
        query = {key: values[0] for key, values in
                 parse_qs(parsed.query, keep_blank_values=True).items() if values}
        tokens = auth_util.extract_request_tokens(
            self.headers, str(self.headers.get("Cookie", "") or ""), query
        )
        if auth_util.is_valid_any(tokens, expected):
            # 查询参数首次登录：写 HttpOnly Cookie，但不重定向去掉 token。
            # 内嵌预览面板等受限环境可能不保存 Cookie，需保留 URL 中的令牌供
            # 前端在后续 API 请求中通过 X-Duck-Token 携带。
            if (query.get("token") and method in ("GET", "HEAD")
                    and not path.startswith("/api/")):
                secure = str(self.headers.get("X-Forwarded-Proto", "")).lower() == "https"
                self._pending_auth_headers["Set-Cookie"] = (
                    auth_util.set_cookie_header(expected, secure=secure)
                )
            return True

        # 拒绝前消费有界请求体，避免客户端在收到响应时遇到连接重置
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except (TypeError, ValueError):
            length = 0
        if 0 < length <= MAX_REQUEST_BYTES:
            self.rfile.read(length)
        self.close_connection = True
        if path.startswith("/api/") or method not in ("GET", "HEAD"):
            self.send_json(
                {"success": False, "code": "401", "data": None,
                 "message": "未授权：缺少或无效的访问令牌，请先登录"},
                401,
            )
        else:
            next_path = path + (("?" + parsed.query) if parsed.query else "")
            self._send_redirect("/login?next=" + quote(next_path, safe=""))
        return False

    def send_error(
        self,
        code: int,
        message: Optional[str] = None,
        explain: Optional[str] = None,
    ) -> None:
        """状态行只接受 latin-1，中文文案先转义，避免二次异常。"""
        super().send_error(code, safe_reason_phrase(message), explain)

    def guess_type(self, path) -> str:
        ctype = super().guess_type(path)
        if ctype and ctype.startswith("text/"):
            return ctype + "; charset=utf-8"
        if ctype == "application/javascript":
            return "application/javascript; charset=utf-8"
        ext = os.path.splitext(path)[1].lower()
        if ext in self._TEXT_EXTENSIONS:
            return f"{ctype or 'application/octet-stream'}; charset=utf-8"
        return ctype or "application/octet-stream"

    # ── HTTP 方法 ─────────────────────────────

    def do_OPTIONS(self) -> None:
        self.send_cors_headers()
        self.send_response(204)
        self.end_headers()

    def _serve_html_with_cache_bust(self) -> bool:
        """直接输出 HTML，给静态资源引用注入启动时间戳并禁止缓存 HTML 本身。"""
        path = self.translate_path(self.path)
        if not (os.path.isfile(path) and path.lower().endswith(".html")):
            return False
        try:
            with open(path, "rb") as fp:
                html = fp.read().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        def version_of(asset_path: str) -> str:
            try:
                if asset_path.startswith("/"):
                    full_path = self.translate_path(asset_path)
                else:
                    full_path = os.path.normpath(
                        os.path.join(os.path.dirname(path), asset_path)
                    )
                return str(os.stat(full_path).st_mtime_ns)
            except OSError:
                return str(START_TS)

        body = add_cache_bust(html, version_of=version_of).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        return True

    def do_GET(self) -> None:
        if self.handle_custom_route("GET"):
            return
        if self._serve_html_with_cache_bust():
            return
        super().do_GET()

    def do_POST(self) -> None:
        if self.handle_custom_route("POST"):
            return
        self.send_error(405, "Method Not Allowed")

    def do_PUT(self) -> None:
        if self.handle_custom_route("PUT"):
            return
        self.send_error(405, "Method Not Allowed")

    def do_PATCH(self) -> None:
        if self.handle_custom_route("PATCH"):
            return
        self.send_error(405, "Method Not Allowed")

    def do_DELETE(self) -> None:
        if self.handle_custom_route("DELETE"):
            return
        self.send_error(405, "Method Not Allowed")

    # ── CORS ──────────────────────────────────

    def send_cors_headers(self) -> None:
        origins = self.CORS_ORIGINS
        if origins and len(origins) > 0:
            origin = origins[0] if origins != ["*"] else "*"
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers",
                             "Content-Type, Authorization, X-Duck-Token, "
                             "X-Duck-Vault-Key, X-Duck-Vault-New-Key")
            self.send_header("Access-Control-Max-Age", "86400")

    def end_headers(self) -> None:
        self.send_cors_headers()
        # 在标准状态行与常规响应头之后注入鉴权阶段产生的头（如 Set-Cookie）
        pending = getattr(self, "_pending_auth_headers", None)
        if pending:
            self._pending_auth_headers = {}
            for key, value in pending.items():
                self.send_header(key, value)
        super().end_headers()

    # ── CGI 派发 ──────────────────────────────

    def _cgi_environ(
        self, path: str, raw_query: str, method: str, body: bytes, script_name: str
    ) -> Dict[str, str]:
        """构造 CGI 子进程环境变量（脚本 CGI 与模块 CGI 共用）。"""
        env: Dict[str, str] = dict(os.environ)
        # 保证 CGI 子进程能从源码树导入 duck_utils（安装版与源码版都适用）
        package_parent = os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__))
        ))
        current_pythonpath = str(env.get("PYTHONPATH", "") or "")
        paths = [p for p in current_pythonpath.split(os.pathsep) if p]
        if package_parent not in paths:
            paths.insert(0, package_parent)
        env["PYTHONPATH"] = os.pathsep.join(paths)
        host_header = str(self.headers.get("Host", "") or "localhost")
        # 双栈监听下 IPv4 客户端地址是 ::ffff:127.0.0.1，归一成点分十进制，
        # 否则 CGI 侧的本机白名单判定会把它当成外网地址拒绝。
        client_host = str(self.client_address[0])
        if client_host.startswith("::ffff:"):
            client_host = client_host[len("::ffff:"):]
        env.update({
            "GATEWAY_INTERFACE": "CGI/1.1",
            "SERVER_SOFTWARE": "duck-server",
            "SERVER_NAME": host_header.split(":")[0],
            "SERVER_PORT": str(getattr(self.server, "server_port", "")),
            "SCRIPT_NAME": script_name,
            "PATH_INFO": path,
            "QUERY_STRING": raw_query,
            "REQUEST_METHOD": method,
            "CONTENT_LENGTH": str(len(body)),
            "CONTENT_TYPE": str(self.headers.get("Content-Type", "") or ""),
            "REMOTE_ADDR": client_host,
            "REMOTE_HOST": client_host,
            "REMOTE_PORT": str(self.client_address[1]),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        })
        # 透传业务自定义头（如保险箱 X-Duck-Vault-Key）为 CGI HTTP_* 环境变量。
        # 先清除父进程继承的 HTTP_*，避免串入无关环境；只放行业务需要的头，
        # 不把 Cookie 等敏感头写进子进程环境。
        for key in list(env):
            if key.startswith("HTTP_"):
                del env[key]
        for name, value in self.headers.items():
            lower = str(name).lower()
            if lower != "authorization" and not lower.startswith("x-duck-"):
                continue
            norm = re.sub(r"[^A-Za-z0-9-]", "_", str(name).upper())
            if norm:
                env["HTTP_" + norm.replace("-", "_")] = str(value)
        return env

    def _run_cgi_process(
        self, argv: List[str], env: Dict[str, str], body: bytes,
        method: str, path: str, label: str,
    ) -> Tuple[int, Dict[str, str], bytes]:
        """优先在常驻 WSGI worker 池内执行脚本；不可用时回退独立子进程。"""
        cwd = os.path.abspath(getattr(self, "directory", None) or os.getcwd())
        pool = get_worker_pool()
        if pool is not None and len(argv) >= 2 and argv[1] != "-m":
            # 脚本 CGI：argv = [python, script_path]，worker 用 importlib 加载 app。
            script_path = os.path.abspath(argv[1])
            status, headers, output = pool.execute(script_path, env, body, cwd)
            if ServerConfig.debug_log:
                log.debug("WSGI pool = %s -> %d", label, status)
            return status, headers, output
        # -m 模块模式（兼容层）走独立子进程的 CGI 文本输出。
        return self._run_cgi_subprocess(argv, env, body, method, path, label, cwd)

    def _run_cgi_subprocess(
        self, argv: List[str], env: Dict[str, str], body: bytes,
        method: str, path: str, label: str, cwd: str,
    ) -> Tuple[int, Dict[str, str], bytes]:
        """降级路径：以 shell=False 启动 CGI 子进程并解析输出。"""
        try:
            proc = subprocess.run(
                argv,
                input=body,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=cwd,
                env=env,
                timeout=CGI_TIMEOUT_SECONDS,
                shell=False,
            )
        except subprocess.TimeoutExpired:
            log.error("CGI 超时: %s %s", method, path)
            return 504, {}, b"CGI timeout"
        except OSError as e:
            log.error("CGI 启动失败: %s - %s", label, e)
            return 500, {}, b"CGI launch failed"

        if proc.stderr:
            detail = proc.stderr.decode("utf-8", errors="replace").strip()
            if detail:
                if proc.returncode != 0:
                    log.error("CGI %s 退出码 %d: %s", label, proc.returncode, detail)
                elif ServerConfig.debug_log:
                    log.debug("CGI %s stderr: %s", label, detail)

        if proc.returncode != 0 and not proc.stdout:
            return 500, {}, proc.stderr[-512:]
        return parse_cgi_output(proc.stdout)

    def _invoke_cgi(
        self,
        module: str,
        path: str,
        raw_query: str,
        method: str,
        body: bytes,
    ) -> Tuple[int, Dict[str, str], bytes]:
        """为一个 API 请求拉起独立模块 CGI 进程，返回解析后的响应。"""
        env = self._cgi_environ(
            path, raw_query, method, body, "/" + module.replace(".", "/") + ".py"
        )
        if ServerConfig.debug_log:
            log.debug("CGI module = %s", module)
        return self._run_cgi_process(
            [sys.executable, "-m", module], env, body, method, path, module
        )

    def _invoke_script(
        self, script_path: str, script_name: str, path: str,
        raw_query: str, method: str, body: bytes,
    ) -> Tuple[int, Dict[str, str], bytes]:
        """以 shell=False 直接执行单个 Python 脚本文件，返回 CGI 响应。"""
        env = self._cgi_environ(path, raw_query, method, body, script_name)
        if ServerConfig.debug_log:
            log.debug("CGI script = %s", script_path)
        return self._run_cgi_process(
            [sys.executable, script_path], env, body, method, path, script_path
        )

    def _resolve_script_path(self, path: str) -> Optional[Tuple[str, str]]:
        """把脚本路径解析为 ``(脚本绝对路径, SCRIPT_NAME)``。

        支持：``/api/wsgi/<name>.py``（含子目录 ``<group>/<name>.py``）、兼容旧
        前缀 ``/api/cgi-bin/...``，以及 ``SCRIPT_ALIASES`` 登记的简洁别名。
        段名经正则校验后再做 realpath  containment 检查，拒绝 ``..``、反斜杠、
        符号链接逃逸与任意文件执行；返回 None 表示不是有效的脚本请求。
        """
        aliases = type(self).SCRIPT_ALIASES
        if path in aliases:
            script_name = aliases[path]
            script_url = path
        else:
            prefixes = (str(type(self).SCRIPT_CGI_PREFIX),) + tuple(
                str(p) for p in type(self).LEGACY_SCRIPT_CGI_PREFIXES
            )
            matched = next((p for p in prefixes if path.startswith(p)), None)
            if matched is None:
                return None
            script_name = unquote(path[len(matched):])
            script_url = path
        pattern = type(self).SCRIPT_NAME_RE
        if not pattern.match(script_name):
            return None
        if "\\" in script_name:
            return None
        base_dir = os.path.abspath(
            getattr(self, "directory", None) or os.getcwd()
        )
        script_dir = os.path.abspath(os.path.join(base_dir, str(type(self).SCRIPT_CGI_DIR)))
        script_path = os.path.abspath(os.path.join(script_dir, *script_name.split("/")))
        # 双保险：realpath 后仍须位于 wsgi 目录内（挡住 .. 与符号链接逃逸）
        try:
            if os.path.commonpath(
                [os.path.realpath(script_path), os.path.realpath(script_dir)]
            ) != os.path.realpath(script_dir):
                return None
        except ValueError:
            return None
        if not os.path.isfile(script_path):
            return None
        return script_path, script_url

    def handle_custom_route(self, method: str) -> bool:
        """命中脚本 CGI / 命令 CGI / 已注册路由时走 CGI；否则交回静态服务。"""
        parsed = urlparse(self.path)
        path: str = parsed.path.rstrip("/") or "/"

        try:
            content_length = int(self.headers.get("Content-Length", 0) or 0)
        except (TypeError, ValueError):
            content_length = 0
        if content_length < 0 or content_length > MAX_REQUEST_BYTES:
            self.send_error(413, "Request Entity Too Large")
            return True
        body: bytes = self.rfile.read(content_length) if content_length > 0 else b""

        direct = type(self).IN_PROCESS_ROUTES.get(path)
        if direct is not None:
            query = {key: values[0] for key, values in
                     parse_qs(parsed.query, keep_blank_values=True).items() if values}
            status, payload = direct(self, method, query, body)
            self.send_json(payload, status)
            return True

        script = self._resolve_script_path(path)
        cgi_module: Optional[str] = None
        if script is not None:
            script_path, script_name = script
        else:
            command_path = str(type(self).COMMAND_CGI_PATH).rstrip("/") or "/"
            if path == command_path:
                cgi_module = str(type(self).COMMAND_CGI_MODULE)
            else:
                if path not in self.CUSTOM_ROUTES:
                    return False
                # 用类访问，避免普通函数作为类属性时被绑定成实例方法（多传一个 self）
                resolver = type(self).CGI_MODULE_RESOLVER
                cgi_module = resolver(path) if resolver is not None else None
                if cgi_module is None:
                    return False

        if ServerConfig.debug_log:
            log.debug("CGI path = %s, script = %s, module = %s", path, script, cgi_module)

        if script is not None:
            status, headers, output = self._invoke_script(
                script_path, script_name, path, parsed.query, method, body
            )
        else:
            assert cgi_module is not None
            status, headers, output = self._invoke_cgi(
                cgi_module, path, parsed.query, method, body
            )
        self.send_response(status)
        for key, value in headers.items():
            if key.lower() not in ("status", "content-length"):
                self.send_header(key, value)
        self.send_header("Content-Length", str(len(output)))
        self.end_headers()
        if output:
            self.wfile.write(output)
        return True

    # ── 响应辅助 ──────────────────────────────

    def send_json(self, data: Any, status: int = 200) -> None:
        body: bytes = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_text(
        self,
        text: str,
        status: int = 200,
        content_type: str = "text/plain; charset=utf-8",
    ) -> None:
        body: bytes = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ── 日志 ──────────────────────────────────

    def log_message(self, format: str, *args: Any) -> None:
        log.info(f"{self.client_address[0]} - {format % args}")


class DuckServer:
    """封装 HTTPServer，提供 start / stop 接口。"""

    host: str
    port: int
    directory: str
    handler_class: Type[DuckRequestHandler]
    _server: Optional[HTTPServer]
    _thread: Optional[threading.Thread]

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        directory: Optional[str] = None,
        handler_class: Optional[Type[DuckRequestHandler]] = None,
        auth_required: Optional[bool] = None,
        auth_token: Optional[str] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.directory = directory or os.getcwd()
        self.handler_class = handler_class or DuckRequestHandler
        self.auth_required: bool = bool(
            handler_class.AUTH_REQUIRED if auth_required is None and handler_class is not None
            else auth_required
        )
        self.auth_token: str = str(
            auth_token if auth_token is not None else
            (handler_class.AUTH_TOKEN if handler_class is not None else "")
        )
        self._server = None
        self._thread = None

    def start(self) -> None:
        os.chdir(self.directory)
        self._server = self._create_server()
        log.info(f"服务器已启动: http://localhost:{self.port}/")
        log.info(f"服务目录: {self.directory}")
        self._server.serve_forever()

    def _create_server(self) -> HTTPServer:
        """默认地址走双栈，失败（系统无 IPv6/端口冲突语义差异）回退 IPv4。

        显式指定非通配地址（如 127.0.0.1）时尊重调用方选择，不强行改双栈。
        """
        server: HTTPServer
        if self.host in (DEFAULT_HOST, "::", ""):
            try:
                server = ThreadingDualStackHTTPServer(("::", self.port), self.handler_class)
            except OSError as e:
                log.warning("双栈监听失败，回退 IPv4 %s: %s", DEFAULT_HOST, e)
                server = ThreadingHTTPServer((self.host or DEFAULT_HOST, self.port),
                                             self.handler_class)
        else:
            server = ThreadingHTTPServer((self.host or DEFAULT_HOST, self.port),
                                         self.handler_class)
        setattr(server, "auth_required", self.auth_required)
        setattr(server, "auth_token", self.auth_token)
        return server

    def start_in_thread(self) -> threading.Thread:
        self._thread = threading.Thread(target=self.start, daemon=True)
        self._thread.start()
        log.info(f"服务器已在后台线程启动 (端口 {self.port})")
        return self._thread

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
            log.info("服务器已停止")
        shutdown_worker_pool()

    @property
    def is_running(self) -> bool:
        return self._server is not None

    def get_url(self) -> str:
        return f"http://localhost:{self.port}/"


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    directory: Optional[str] = None,
    handler_class: Optional[Type[DuckRequestHandler]] = None,
) -> DuckServer:
    """快捷创建 DuckServer 实例。"""
    return DuckServer(
        host=host, port=port, directory=directory, handler_class=handler_class
    )
