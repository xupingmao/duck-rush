#!/usr/bin/env python3
"""web-tools 的 HTTP 服务入口：通用能力 + 二进制附件直出路由。

所有 JSON 业务接口统一到 ``/api/wsgi/<name>.py?<query>``：每个接口一个独立
Python 脚本，放在 ``web-tools/wsgi/`` 下（可建子目录），由通用服务器交给 WSGI
worker 池执行；旧前缀 ``/api/cgi-bin/`` 仍兼容。命令接口
``/api/run_shell?command=<base64>`` 映射到 ``wsgi/run_shell.py``。
通用 HTTP/WSGI 能力在 ``duck_utils``。本文件只保留：

- 注册脚本 CGI 的简洁路径别名；
- Markdown 附件的二进制直出（图片 ``<img src>`` 无法消费 JSON）；
- 命令行入口。

为兼容既有调用方，仍从本模块转发 duck_utils 中的通用名字。

Usage:
    python -m duck_utils.server.duck_server       # 启动服务器（默认端口 8000）
    python -m duck_utils.server.duck_server --port 3000
    DUCK_SERVER_PORT=3000 python duck-server.py  # 通过兼容入口启动
"""

import os
import sys
import logging
import argparse
from typing import Any, Dict, Optional
from urllib.parse import urlparse, parse_qs

from duck_utils.server import webserver_util as _ws
from duck_utils.server import cgi_util as _cgi
from duck_utils.server import auth_util

# 兼容转发：外部代码/测试可直接从 duck_utils.server.duck_server 导入这些名字
Request = _cgi.Request
APIResponse = _cgi.APIResponse
ApiResult = _cgi.ApiResult
parse_cgi_output = _cgi.parse_cgi_output
DEFAULT_PORT = _ws.DEFAULT_PORT
PORT_ENV_VAR = _ws.PORT_ENV_VAR
DEFAULT_HOST = _ws.DEFAULT_HOST
CGI_TIMEOUT_SECONDS = _ws.CGI_TIMEOUT_SECONDS
ServerConfig = _ws.ServerConfig
log = _ws.log
safe_reason_phrase = _ws.safe_reason_phrase
START_TS = _ws.START_TS
CACHE_BUST_PARAM = _ws.CACHE_BUST_PARAM
append_cache_param = _ws.append_cache_param
add_cache_bust = _ws.add_cache_bust
resolve_port = _ws.resolve_port
BaseBizHandler = _ws.BaseBizHandler
DuckRequestHandler = _ws.DuckRequestHandler
DuckServer = _ws.DuckServer
create_server = _ws.create_server

# web-tools 脚本目录（wsgi 的父目录）。源码布局下从仓库根推导；
# 安装到 site-packages 后不存在该目录，回退到当前工作目录。
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEB_TOOLS_ROOT: str = os.path.join(_REPO_ROOT, "duck_rush", "web-tools")
if not os.path.isdir(WEB_TOOLS_ROOT):
    WEB_TOOLS_ROOT = os.getcwd()

ASSET_PATH: str = "/api/md/asset"
RAW_FILE_PATH: str = "/api/files/raw"


class WebToolsRequestHandler(DuckRequestHandler):
    """在通用服务器之上增加 Markdown 附件与通用文件二进制直出。"""

    def _serve_raw_file(self, query: Dict[str, str]) -> bool:
        """通用文件直出：本机访问 + 50MB 上限 + 分块流式输出。"""
        host = self.client_address[0] if self.client_address else ""
        from duck_utils.server.file_browser_util import (
            MAX_RAW_BYTES, READ_CHUNK_BYTES, file_mime_type, resolve_browser_path,
        )
        from duck_utils.server.markdown_util import is_allowed_client

        if not is_allowed_client(host):
            self.send_error(403, "Forbidden")
            return True
        try:
            file_path = resolve_browser_path(query.get("path", ""))
            if not os.path.isfile(file_path):
                self.send_error(404, "File not found")
                return True
            size = os.path.getsize(file_path)
            if size > MAX_RAW_BYTES:
                self.send_error(413, "File Too Large")
                return True
            from urllib.parse import quote
            name = quote(os.path.basename(file_path), safe="")
            self.send_response(200)
            self.send_header("Content-Type", file_mime_type(file_path))
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", "inline; filename*=UTF-8''" + name)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command != "HEAD":
                with open(file_path, "rb") as fp:
                    while True:
                        chunk = fp.read(READ_CHUNK_BYTES)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
        except (OSError, ValueError):
            self.send_error(404, "File not found")
        return True

    def _serve_asset(self) -> bool:
        """命中附件/通用文件直出接口时直接输出原始字节，其余路径返回 False。"""
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = {
            key: values[0] for key, values in parse_qs(parsed.query).items() if values
        }
        if path == RAW_FILE_PATH:
            return self._serve_raw_file(query)
        if path != ASSET_PATH:
            return False
        host = self.client_address[0] if self.client_address else ""
        from duck_utils.server.markdown_util import image_mime_type, is_allowed_client, normalize_path

        if not is_allowed_client(host):
            self.send_error(403, "Forbidden")
            return True
        try:
            file_path = normalize_path(query.get("path", ""))
            if not os.path.isfile(file_path):
                self.send_error(404, "File not found")
                return True
            with open(file_path, "rb") as fp:
                data = fp.read()
            self.send_response(200)
            self.send_header("Content-Type", image_mime_type(file_path))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
        except (OSError, ValueError):
            self.send_error(404, "File not found")
        return True

    def do_GET(self) -> None:
        if self._serve_asset():
            return
        super().do_GET()


# /api/run_shell 是 wsgi/run_shell.py 的简洁别名；脚本目录相对服务目录解析。
# 保留 COMMAND_CGI_* 转发名以兼容旧调用方，但本服务优先走 SCRIPT_ALIASES。
DuckRequestHandler.SCRIPT_ALIASES = {"/api/run_shell": "run_shell.py"}
DuckRequestHandler.COMMAND_CGI_PATH = "/api/run_shell"
DuckRequestHandler.COMMAND_CGI_MODULE = "duck_utils.server.command_cgi_util"

# 进程内管理接口：worker 池与交互式终端会话位于 HTTP 服务主进程，
# 不能在 WSGI worker 内调用。
from . import pool_util  # noqa: E402
from . import terminal_util  # noqa: E402

WebToolsRequestHandler.IN_PROCESS_ROUTES = {pool_util.API_PATH: pool_util.handle_request}
for _terminal_path in terminal_util.API_PATHS:
    WebToolsRequestHandler.IN_PROCESS_ROUTES[_terminal_path] = terminal_util.handle_request


# ── 命令行入口 ────────────────────────────────
def main() -> int:
    parser = argparse.ArgumentParser(description="Duck HTTP Server")
    parser.add_argument(
        "--port", "-p", type=int, default=None,
        help=f"端口号 (优先级: 参数 > 环境变量 {PORT_ENV_VAR} > 默认值 {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--host", type=str, default=DEFAULT_HOST, help=f"监听地址 (默认: {DEFAULT_HOST})"
    )
    parser.add_argument(
        "--directory", "-d", type=str, default=None, help="服务目录 (默认: 当前目录)"
    )
    parser.add_argument("--debug-log", action="store_true", help="开启调试日志")
    parser.add_argument(
        "--token", type=str, default=None,
        help=f"访问令牌，覆盖 {auth_util.config_path()}（仅本次启动生效）",
    )
    parser.add_argument(
        "--no-auth", action="store_true",
        help="本次启动关闭 Token 校验（仅限本机调试）",
    )
    args = parser.parse_args()

    ServerConfig.debug_log = args.debug_log
    if args.debug_log:
        logging.getLogger().setLevel(logging.DEBUG)

    auth_enabled, auth_token = auth_util.resolve_auth(args.token, args.no_auth)
    server = DuckServer(
        host=args.host,
        port=resolve_port(args.port),
        directory=args.directory,
        handler_class=WebToolsRequestHandler,
        auth_required=auth_enabled,
        auth_token=auth_token,
    )

    if auth_enabled and auth_token:
        print("访问令牌: " + auth_token)
        print("免登录入口: " + auth_util.browser_url(server.get_url(), auth_token))
    else:
        print("警告：Token 校验已关闭，任何能访问该端口的人都可调用 Web 接口。")

    try:
        server.start()
    except KeyboardInterrupt:
        print()
        log.info("正在停止服务器...")
        server.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
