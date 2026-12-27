# -*- coding: utf-8 -*-
"""WSGI 适配层：让业务脚本以标准 ``app(environ, start_response)`` 暴露接口。

设计目标是消除 CGI 协议模拟（stdin/stdout 替换、``Status:`` 文本解析、
monkeypatch 捕获 handler）。业务 handler 的接口保持协议无关::

    def do_GET(self, request: Request) -> ApiResult | dict

本模块提供两层适配：

- :func:`request_from_environ` 把 WSGI ``environ`` 还原成 :class:`Request`；
- :func:`make_app` 把一个 handler 类包装成标准 WSGI app，输出统一
  ``{success, code, data, message}`` 结构；
- :func:`run_wsgi` 在进程内驱动任意 WSGI app，捕获 ``start_response`` 的
  状态/响应头并拼接 body，返回 ``(status, headers, body)``——worker 与测试
  共用它，不需要真实的 HTTP 服务器。

仅依赖标准库；WSGI 规范见 PEP 3333。
"""

import json
import logging
from email.message import Message
from http import HTTPStatus
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs

from .cgi_util import ApiResult, Request, normalize_result

log: logging.Logger = logging.getLogger("duck-wsgi")

# WSGI 的 start_response(status, headers, exc_info=None)；exc_info 可省略
StartResponse = Callable[..., Any]
WsgiApp = Callable[[Dict[str, Any], StartResponse], Iterable[bytes]]

JSON_CONTENT_TYPE: str = "application/json; charset=utf-8"


def reason_phrase(status: int) -> str:
    """返回状态码的英文短语，未知码留空。"""
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return ""


def request_from_environ(
    environ: Dict[str, Any], api_path: Optional[str] = None
) -> Request:
    """从 WSGI environ 还原 :class:`Request`。

    ``wsgi.input`` 为文件对象，按 ``CONTENT_LENGTH`` 读取；缺失时读空。
    ``api_path`` 给定时覆盖 ``PATH_INFO``——脚本对外的 API 路径由脚本自身
    声明，与 URL 前缀解耦。
    """
    method = str(environ.get("REQUEST_METHOD", "GET") or "GET").upper()
    raw_query = str(environ.get("QUERY_STRING", "") or "")
    parsed = parse_qs(raw_query, keep_blank_values=True)
    query = {key: values[0] for key, values in parsed.items() if values}

    body = b""
    stream = environ.get("wsgi.input")
    if stream is not None:
        try:
            length = int(str(environ.get("CONTENT_LENGTH", "0") or "0"))
        except ValueError:
            length = 0
        try:
            body = stream.read(length) if length > 0 else b""
        except (OSError, ValueError):  # pragma: no cover - 损坏的 input 流
            body = b""
    if isinstance(body, str):  # 允许测试传入字符串流
        body = body.encode("utf-8")

    host = str(environ.get("REMOTE_ADDR", "") or "")
    try:
        port = int(str(environ.get("REMOTE_PORT", "0") or "0"))
    except ValueError:
        port = 0
    path = api_path if api_path is not None else (
        str(environ.get("PATH_INFO", "") or "").rstrip("/") or "/"
    )
    headers = Message()
    for key, value in environ.items():
        if key.startswith("HTTP_") and isinstance(value, str):
            headers[key[5:].replace("_", "-").title()] = value
    if environ.get("CONTENT_TYPE"):
        headers["Content-Type"] = str(environ["CONTENT_TYPE"])
    return Request(path, query, body, method, headers, (host, port))


def _result_body(result: Any) -> bytes:
    """把 handler 返回值序列化为统一响应 JSON。"""
    normalized = normalize_result(result)
    return json.dumps(
        normalized.to_dict(), ensure_ascii=False, default=str
    ).encode("utf-8")


def make_app(handler_class: Any, api_path: str) -> WsgiApp:
    """把一个 handler 类包装成标准 WSGI app。

    handler 实例沿用 CGI 侧的 ``_res`` 约定（供 ``_check_client`` 等读取
    ``client_address``）；若 handler 直接写 ``_res.wfile`` 产生二进制响应，
    则优先输出该内容，否则把 ``do_<METHOD>`` 的返回值归一为 JSON。
    """
    def app(environ: Dict[str, Any], start_response: StartResponse) -> Iterable[bytes]:
        request = request_from_environ(environ, api_path)
        status = 200
        headers: Dict[str, str] = {}
        output: bytes = b""

        try:
            handler = handler_class()
            # 轻量响应上下文：只提供 handler 需要的 client_address / send_* 接口
            from .cgi_util import CgiResponse

            response = CgiResponse(request.client_address)
            setattr(handler, "_res", response)
            action = getattr(handler, "do_" + request.method, None)
            if action is None:
                response.send_error(405, "Method Not Allowed")
            else:
                result = action(request)
                if result is not None:
                    response.send_json(normalize_result(result).to_dict())
            status, headers, output = response.to_output()
        except Exception as exc:
            log.exception("WSGI handler 执行失败: %s - %s", api_path, exc)
            status = 500
            output = json.dumps(
                ApiResult.error("Internal Server Error", code="500").to_dict(),
                ensure_ascii=False,
            ).encode("utf-8")
            headers = {"Content-Type": JSON_CONTENT_TYPE}

        headers.setdefault("Content-Type", JSON_CONTENT_TYPE)
        header_list = [(key, value) for key, value in headers.items()
                       if key.lower() != "status"]
        status_line = ("%d %s" % (status, reason_phrase(status))).rstrip()
        start_response(status_line, header_list)
        return [output]

    return app


def make_command_app(command_handler: Callable[[Dict[str, str]], ApiResult]) -> WsgiApp:
    """把命令型入口包装成 WSGI app。

    ``command_handler`` 接收 environ 的字符串视图，返回 :class:`ApiResult`；
    这样 shell 执行逻辑（含超时/进程树清理）仍复用 command_cgi_util。
    """
    def app(environ: Dict[str, Any], start_response: StartResponse) -> Iterable[bytes]:
        string_env = {key: str(value) for key, value in environ.items()
                      if not key.startswith("wsgi.") and key != "wsgi.input"}
        try:
            result = command_handler(string_env)
        except Exception as exc:  # pragma: no cover - 兜底
            log.exception("WSGI command 执行失败: %s", exc)
            result = ApiResult.error("Internal Server Error", code="500")
        output = json.dumps(result.to_dict(), ensure_ascii=False, default=str).encode("utf-8")
        start_response("200 OK", [("Content-Type", JSON_CONTENT_TYPE),
                                  ("Content-Length", str(len(output)))])
        return [output]

    return app


def run_wsgi(
    app: WsgiApp, environ: Dict[str, Any]
) -> Tuple[int, Dict[str, str], bytes]:
    """在进程内驱动 WSGI app，返回 ``(status, headers, body)``。

    捕获 ``start_response`` 传入的状态行与响应头，拼接 app 产出的字节片段。
    worker 与单测共用，避免为每次脚本调用都起真实 HTTP server。
    """
    captured: Dict[str, Any] = {"status": 200, "headers": []}

    def start_response(
        status: str,
        headers: List[Tuple[str, str]],
        exc_info: Optional[Any] = None,
    ) -> Any:
        try:
            captured["status"] = int(str(status).split()[0])
        except (IndexError, ValueError):
            captured["status"] = 500
        captured["headers"] = list(headers)
        return lambda exc_info=None: None

    chunks = app(environ, start_response)
    body = b"".join(part if isinstance(part, bytes) else str(part).encode("utf-8")
                    for part in chunks)
    headers = {key: str(value) for key, value in captured["headers"]}
    headers.setdefault("Content-Length", str(len(body)))
    return int(captured["status"]), headers, body


def run_wsgi_cgi(app: WsgiApp) -> int:
    """把 WSGI app 适配成 CGI 入口（降级路径用）。

    从 ``os.environ``/stdin 还原 WSGI environ，调用 app 后按 CGI 规范把
    ``Status:`` 头 + body 写到 stdout，使脚本在没有 worker 池时仍可作为
    独立 CGI 子进程运行。
    """
    import os
    import sys
    from io import BytesIO

    from .cgi_util import write_cgi_output

    environ: Dict[str, Any] = dict(os.environ)
    try:
        length = int(str(environ.get("CONTENT_LENGTH", "0") or "0"))
    except ValueError:
        length = 0
    body = sys.stdin.buffer.read(length) if length > 0 else b""
    environ["wsgi.input"] = BytesIO(body)
    status, headers, output = run_wsgi(app, environ)
    write_cgi_output(status, headers, output)
    return 0
