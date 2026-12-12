#!/usr/bin/env python3
"""
Duck HTTP Server - 基于 http.server 的可扩展 Web 服务器
提供 CORS 支持、请求日志、静态文件服务等基础功能，方便后续扩展。

本文件位于 web-tools/server/，由 web-tools/duck-server.py 兼容入口转发启动。

Usage:
    python duck-server.py                        # 启动服务器（默认端口 8000）
    python duck-server.py --port 3000            # 通过参数指定端口
    DUCK_SERVER_PORT=3000 python duck-server.py  # 通过环境变量指定端口
    python duck-server.py --help                 # 显示帮助信息

端口优先级：命令行参数 > 环境变量 DUCK_SERVER_PORT > 默认值 8000。
"""

import os
import re
import sys
import json
import time
import logging
import argparse
import threading
import subprocess
from email.message import Message
from typing import Any, ClassVar, Dict, List, Optional, Tuple, Type
from http.server import HTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

from .markdown_api import HANDLERS as MARKDOWN_HANDLERS
from .scripts_api import HANDLERS as SCRIPTS_HANDLERS

# ──────────────────────────────────────────────
#  配置
# ──────────────────────────────────────────────
DEFAULT_PORT: int = 8000
PORT_ENV_VAR: str = "DUCK_SERVER_PORT"
DEFAULT_HOST: str = "0.0.0.0"

class ServerConfig:
    debug_log = False

# ──────────────────────────────────────────────
#  日志
# ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
log: logging.Logger = logging.getLogger("duck-server")


def safe_reason_phrase(message: Optional[str]) -> str:
    """把错误信息转成可安全写入 HTTP 状态行的文本。

    BaseHTTPRequestHandler 用 latin-1 编码状态行，中文异常文案直接传进去会抛
    UnicodeEncodeError，反而把真正的错误淹没掉。
    """
    if not message:
        return ""
    return message.encode("latin-1", "replace").decode("latin-1")


# 进程启动时间戳：与 duck-files 一致，用作静态资源缓存破坏版本号。
# 每次（重新）启动服务都会变化，避免改了 js/css 后浏览器仍用旧缓存。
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


def add_cache_bust(html: str, ts: Optional[int] = None) -> str:
    """给 HTML 中的本地静态资源引用追加 ?v=<启动时间戳>。

    只处理 src/href 中指向 js/css/图片/字体等静态文件的本地路径，
    外链、data:、锚点和页面跳转链接保持原样。
    """
    version = str(START_TS if ts is None else ts)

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
        return match.group(1) + "=" + match.group(2) + append_cache_param(
            url, CACHE_BUST_PARAM, version
        ) + match.group(2)

    return _RESOURCE_ATTR_RE.sub(replace, html)


def resolve_port(port: Optional[int] = None) -> int:
    """按优先级解析监听端口：参数 > 环境变量 > 默认值。

    环境变量的值必须是 1~65535 的整数；非法值记录警告后回退到默认值。
    """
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


class Request:
    """纯数据对象 — 承载请求输入，不含响应方法"""

    path: str
    query: Dict[str, str]
    body: bytes
    method: str
    headers: Message
    client_address: Tuple[str, int]

    def __init__(
        self,
        path: str,
        query: Dict[str, str],
        body: bytes,
        method: str,
        headers: Message,
        client_address: Tuple[str, int],
    ) -> None:
        self.path = path
        self.query = query
        self.body = body
        self.method = method
        self.headers = headers
        self.client_address = client_address


class APIResponse:
    """统一 API 响应结构

    所有 /api/* 接口返回值统一包装为此结构，
    handle_custom_route 会自动序列化为 JSON 发送。
    """

    def __init__(self, code: int = 0, message: str = "ok", data: Any = None) -> None:
        self.code = code        # 0=成功, 非0=错误码
        self.message = message  # 可读消息
        self.data = data        # 业务数据

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, "data": self.data}

    @staticmethod
    def ok(data: Any = None, message: str = "ok") -> 'APIResponse':
        return APIResponse(code=0, message=message, data=data)

    @staticmethod
    def error(message: str, code: int = 1) -> 'APIResponse':
        return APIResponse(code=code, message=message, data=None)


class BaseBizHandler:
    """业务处理器基类 — 通过 self.send_*() 输出响应，request 参数为输入"""

    _res: 'DuckRequestHandler'

    def __init__(self) -> None:
        self._res = None  # type: ignore[assignment]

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
    """HTTP 请求处理器 — 静态文件服务 + 自定义路由分发"""

    CORS_ORIGINS: ClassVar[List[str]] = ["*"]

    # 需要指定 charset=utf-8 的文本文件扩展名
    _TEXT_EXTENSIONS: ClassVar[set] = {
        ".js", ".css", ".html", ".htm", ".json", ".svg",
        ".xml", ".txt", ".md", ".mjs", ".cjs", ".vue",
    }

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

    # 自定义路由表：{path: BaseBizHandler 子类}
    CUSTOM_ROUTES: ClassVar[Dict[str, Type[BaseBizHandler]]] = {}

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
        body = add_cache_bust(html).encode("utf-8")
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
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Access-Control-Max-Age", "86400")

    def end_headers(self) -> None:
        self.send_cors_headers()
        super().end_headers()

    # ── 自定义路由 ────────────────────────────

    def handle_custom_route(self, method: str) -> bool:
        parsed = urlparse(self.path)
        path: str = parsed.path.rstrip("/") or "/"
        query: Dict[str, str] = dict(
            (k, v[0]) for k, v in parse_qs(parsed.query).items()
        )
        
        if ServerConfig.debug_log:
            log.debug("path = %s", path)

        handler_class: Optional[Type[BaseBizHandler]] = self.CUSTOM_ROUTES.get(path)
        if handler_class is None:
            return False

        content_length: int = int(self.headers.get("Content-Length", 0))
        body: bytes = self.rfile.read(content_length) if content_length > 0 else b""

        try:
            handler: BaseBizHandler = handler_class()
            handler._res = self
            req = Request(path, query, body, method, self.headers, self.client_address)
            fn = getattr(handler, f"do_{method}", None)
            if fn is None:
                # 业务处理器不一定继承 BaseBizHandler，统一由请求对象回错误
                self.send_error(405, "Method Not Allowed")
                return True
            result: Any = fn(req)
            if result is None:
                return True
            if isinstance(result, APIResponse):
                self.send_json(result.to_dict())
            elif isinstance(result, dict):
                self.send_json(result)
            else:
                self.send_text(str(result))
        except ConnectionError as e:
            # 浏览器取消导航/刷新时会主动断开连接，这属于正常现象：
            # 连接已断，不能再写错误响应，否则会二次抛错污染日志。
            log.debug("客户端已断开连接: %s", e)
        except Exception as e:
            log.error("路由处理错误: %s", e)
            self.send_error(500, "Internal Server Error")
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
    """封装 HTTPServer，提供 start / stop 接口"""

    host: str
    port: int
    directory: str
    _server: Optional[HTTPServer]
    _thread: Optional[threading.Thread]

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        directory: Optional[str] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.directory = directory or os.getcwd()
        self._server = None
        self._thread = None

    def start(self) -> None:
        os.chdir(self.directory)
        self._server = HTTPServer((self.host, self.port), DuckRequestHandler)
        log.info(f"服务器已启动: http://localhost:{self.port}/")
        log.info(f"服务目录: {self.directory}")
        self._server.serve_forever()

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

    @property
    def is_running(self) -> bool:
        return self._server is not None

    def get_url(self) -> str:
        return f"http://localhost:{self.port}/"


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    directory: Optional[str] = None,
) -> DuckServer:
    """快捷创建 DuckServer 实例"""
    return DuckServer(host=host, port=port, directory=directory)


# ── 注册自定义路由示例 ────────────────────────
class _StatusHandler(BaseBizHandler):
    def do_GET(self, request: Request) -> APIResponse:
        return APIResponse.ok(
            data={"status": "ok", "time": time.time(), "version": "1.0"}
        )

    def do_POST(self, request: Request) -> APIResponse:
        data = self.get_json_body(request)
        return APIResponse.ok(data={"received": data, "method": "POST"})


class _InfoHandler(BaseBizHandler):
    def do_GET(self, request: Request) -> APIResponse:
        return APIResponse.ok(data={
            "name": "Duck Server",
            "description": "基于 http.server 的可扩展 Web 服务器",
        })


class _ShellHandler(BaseBizHandler):
    """处理 Shell 文本处理命令 — 将输入文本通过管道传给指定命令"""

    ALLOWED_COMMANDS: List[str] = [
        "grep", "sort", "uniq", "head", "tail", "sed", "awk", "wc",
        "cut", "tr", "rev", "cat", "tac", "nl", "fmt", "pr", "fold",
        "paste", "join", "comm", "diff", "expand", "unexpand", "duck-replace",
    ]

    def _check_command(self, cmd: str) -> str:
        """按管道拆分，逐个检查命令是否在白名单中"""
        segments = cmd.split("|")
        for seg in segments:
            seg = seg.strip()
            if not seg:
                continue
            first_word = seg.split()[0] if seg else ""
            base = os.path.basename(first_word)
            if base not in self.ALLOWED_COMMANDS:
                raise ValueError(f"命令 \"{base}\" 不在允许列表中")
        return cmd

    def do_POST(self, request: Request) -> APIResponse:
        data = self.get_json_body(request)
        if not data:
            return APIResponse.error("请求体为空")

        text = data.get("text", "")
        command = data.get("command", "")

        if ServerConfig.debug_log:
            log.debug("command = %s", command)

        if not text:
            return APIResponse.error("输入文本为空")
        if not command:
            return APIResponse.error("命令为空")

        try:
            command = self._check_command(command)
        except ValueError as e:
            return APIResponse.error(str(e))

        proc = None
        try:
            proc = subprocess.Popen(
                command,
                shell=True,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            stdout, stderr = proc.communicate(
                input=text.encode('utf-8'),
                timeout=30,
            )
            return APIResponse.ok(data={
                "output": stdout.decode('utf-8', errors='replace'),
                "stderr": stderr.decode('utf-8', errors='replace'),
                "returncode": proc.returncode,
            })
        except subprocess.TimeoutExpired:
            if proc:
                proc.kill()
                proc.communicate()
            return APIResponse.error("命令执行超时，已终止")
        except Exception as e:
            return APIResponse.error(f"执行失败: {e}")


def _register_core_routes() -> None:
    DuckRequestHandler.CUSTOM_ROUTES.update({
        "/api/run-shell": _ShellHandler,
    })
    DuckRequestHandler.CUSTOM_ROUTES.update(SCRIPTS_HANDLERS)


def _register_markdown_routes() -> None:
    """注册 Markdown 工具的文件浏览、读写与附件上传接口"""
    DuckRequestHandler.CUSTOM_ROUTES.update(MARKDOWN_HANDLERS)


def _register_example_routes() -> None:
    DuckRequestHandler.CUSTOM_ROUTES.update({
        "/api/status": _StatusHandler,
        "/api/info": _InfoHandler,
    })


# ── 命令行入口 ────────────────────────────────
def main() -> int:
    parser = argparse.ArgumentParser(description="Duck HTTP Server")
    parser.add_argument(
        "--port", "-p", type=int, default=None,
        help=f"端口号 (优先级: 参数 > 环境变量 {PORT_ENV_VAR} > 默认值 {DEFAULT_PORT})",
    )
    parser.add_argument("--host", type=str, default=DEFAULT_HOST, help=f"监听地址 (默认: {DEFAULT_HOST})")
    parser.add_argument("--directory", "-d", type=str, default=None, help="服务目录 (默认: 当前目录)")
    parser.add_argument("--example-routes", action="store_true", help="注册示例 API 路由")
    parser.add_argument("--debug-log", action="store_true", help="开启调试日志")
    args = parser.parse_args()

    _register_core_routes()
    _register_markdown_routes()
    if args.example_routes:
        _register_example_routes()
        
    ServerConfig.debug_log = args.debug_log
    if args.debug_log:
        logging.getLogger().setLevel(logging.DEBUG)

    server = DuckServer(
        host=args.host,
        port=resolve_port(args.port),
        directory=args.directory,
    )

    try:
        server.start()
    except KeyboardInterrupt:
        print()
        log.info("正在停止服务器...")
        server.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
