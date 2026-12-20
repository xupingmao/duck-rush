# -*- coding: utf-8 -*-
"""通用 CGI 协议工具（仅依赖标准库，可被任意 duck 命令复用）。

包含 CGI 通信两侧的公共能力：

- 服务端：``parse_cgi_output`` 解析 CGI 子进程的 ``Status:``/响应头/空行/body；
- CGI 进程侧：``read_body`` / ``parse_query`` 还原请求，``CgiResponse`` 兼容
  ``send_json`` / ``send_text`` / ``send_error`` / ``wfile`` 等常见响应接口，
  ``write_cgi_output`` 把响应序列化到 stdout，``run_cgi`` 完成一次完整分发；
- 两侧共用 ``Request`` / ``ApiResult`` / ``APIResponse`` 数据对象；
- ``ApiResult`` 是 CGI 通用响应结构 ``{success, code, data, message}``。

Python 3.13 已移除标准库 ``cgi`` 模块，本模块不依赖它，仍可跨版本使用。

典型用法（CGI 入口脚本）::

    from duck_utils.server.cgi_util import run_cgi
    sys.exit(run_cgi({"/api/status": StatusHandler}))
"""

import io
import json
import os
import sys
import logging
from email.message import Message
from http import HTTPStatus
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs

log: logging.Logger = logging.getLogger("duck-cgi")


class Request:
    """纯数据对象 — 承载请求输入，不含响应方法。"""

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


class ApiResult:
    """CGI 通用响应结构：``{"success", "code", "data", "message"}``。

    ``code`` 用字符串表示业务状态码（成功为 ``"200"``），``data`` 为命令 stdout
    解析后的 JSON 对象（解析失败时保留原始文本）。
    """

    success: bool
    code: str
    data: Any
    message: str

    def __init__(
        self,
        success: bool = True,
        code: str = "200",
        data: Any = None,
        message: str = "ok",
    ) -> None:
        self.success = success
        self.code = code
        self.data = data
        self.message = message

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "code": self.code,
            "data": self.data,
            "message": self.message,
        }

    @staticmethod
    def ok(data: Any = None, message: str = "ok") -> 'ApiResult':
        return ApiResult(success=True, code="200", data=data, message=message)

    @staticmethod
    def error(
        message: str, code: str = "500", data: Any = None
    ) -> 'ApiResult':
        return ApiResult(success=False, code=code, data=data, message=message)


class APIResponse:
    """旧版响应结构 ``{"code", "message", "data"}``，保留兼容既有调用方。"""

    def __init__(self, code: int = 0, message: str = "ok", data: Any = None) -> None:
        self.code = code
        self.message = message
        self.data = data

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, "data": self.data}

    @staticmethod
    def ok(data: Any = None, message: str = "ok") -> 'APIResponse':
        return APIResponse(code=0, message=message, data=data)

    @staticmethod
    def error(message: str, code: int = 1) -> 'APIResponse':
        return APIResponse(code=code, message=message, data=None)


def read_body(env: Dict[str, str]) -> bytes:
    """按 CGI 的 CONTENT_LENGTH 从 stdin 读取请求体。"""
    raw_length = str(env.get("CONTENT_LENGTH", "") or "0").strip()
    try:
        length = int(raw_length)
    except ValueError:
        length = 0
    if length <= 0:
        return b""
    return sys.stdin.buffer.read(length)


def parse_query(raw_query: str) -> Dict[str, str]:
    """把 QUERY_STRING 解析为单值字典；重复参数取第一个值。"""
    parsed = parse_qs(raw_query, keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items() if values}


def reason_phrase(status: int) -> str:
    """返回状态码对应的英文短语，未知状态码留空。"""
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return ""


class CgiResponse:
    """CGI 进程内的响应对象：实现业务处理器常用的 ``send_*`` 接口与 ``wfile``。"""

    def __init__(self, client_address: Tuple[str, int]) -> None:
        self.status: int = 200
        self.headers: Dict[str, str] = {}
        self.wfile: io.BytesIO = io.BytesIO()
        self.client_address: Tuple[str, int] = client_address

    def send_response(self, code: int, message: Optional[str] = None) -> None:
        self.status = code

    def send_header(self, key: str, value: str) -> None:
        self.headers[key] = value

    def end_headers(self) -> None:
        """CGI 头在最终序列化时统一输出，这里无需动作。"""
        return None

    def send_json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.status = status
        self.headers["Content-Type"] = "application/json; charset=utf-8"
        self.wfile.write(body)

    def send_text(
        self,
        text: str,
        status: int = 200,
        content_type: str = "text/plain; charset=utf-8",
    ) -> None:
        self.status = status
        self.headers["Content-Type"] = content_type
        self.wfile.write(text.encode("utf-8"))

    def send_error(self, code: int, message: Optional[str] = None) -> None:
        text = message or reason_phrase(code) or "Error"
        self.send_text(text, status=code)

    def to_output(self) -> Tuple[int, Dict[str, str], bytes]:
        """返回 (状态码, 响应头, body)；Content-Length 在此统一计算。"""
        headers = dict(self.headers)
        headers["Content-Length"] = str(len(self.wfile.getvalue()))
        return self.status, headers, self.wfile.getvalue()


def write_cgi_output(status: int, headers: Dict[str, str], body: bytes) -> None:
    """按 CGI 规范把响应写到 stdout：状态行 + 头 + 空行 + body。"""
    lines = [("Status: %d %s" % (status, reason_phrase(status))).rstrip()]
    for key, value in headers.items():
        if key.lower() == "status":
            continue
        safe_value = str(value).replace("\r", " ").replace("\n", " ")
        lines.append("%s: %s" % (key, safe_value))
    head = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")
    out = sys.stdout.buffer
    out.write(head)
    out.write(body)
    out.flush()


def parse_cgi_output(raw: bytes) -> Tuple[int, Dict[str, str], bytes]:
    """解析 CGI 子进程 stdout：Status 行、响应头、空行、body。"""
    head, separator, body = raw.partition(b"\r\n\r\n")
    if not separator:
        head, separator, body = raw.partition(b"\n\n")
    if not separator:
        return 500, {}, b""

    status = 200
    headers: Dict[str, str] = {}
    for line in head.decode("utf-8", errors="replace").replace("\r\n", "\n").split("\n"):
        if not line.strip():
            continue
        key, mark, value = line.partition(":")
        if not mark:
            continue
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if key.lower() == "status":
            try:
                code = int(value.split()[0])
            except (IndexError, ValueError):
                status = 500
            else:
                status = code if 100 <= code <= 599 else 500
        else:
            headers[key] = value
    return status, headers, body


def dispatch(
    handlers: Dict[str, Any],
    method: str,
    path: str,
    query: Dict[str, str],
    body: bytes,
    response: CgiResponse,
) -> None:
    """把一次请求交给业务处理器；处理器的返回值统一转成响应。"""
    handler_class = handlers.get(path.rstrip("/") or "/")
    if handler_class is None:
        response.send_error(404, "Not Found")
        return

    try:
        handler = handler_class()
        setattr(handler, "_res", response)
        request = Request(path, query, body, method, Message(), response.client_address)
        action = getattr(handler, "do_" + method, None)
        if action is None:
            response.send_error(405, "Method Not Allowed")
            return
        result = action(request)
    except Exception as exc:
        log.exception("CGI 路由处理失败: %s %s - %s", method, path, exc)
        if response.wfile.tell() == 0:
            response.send_error(500, "Internal Server Error")
        return

    if result is None:
        return
    if isinstance(result, (APIResponse, ApiResult)):
        response.send_json(result.to_dict())
    elif isinstance(result, dict):
        response.send_json(result)
    else:
        response.send_text(str(result))


def build_request_from_env(env: Optional[Dict[str, str]] = None) -> Request:
    """从 CGI 环境变量还原一个 ``Request``（脚本 CGI 入口使用）。"""
    environ: Dict[str, str] = dict(os.environ if env is None else env)
    method = str(environ.get("REQUEST_METHOD", "GET") or "GET").upper()
    path = str(environ.get("PATH_INFO", "") or "").rstrip("/") or "/"
    query = parse_query(str(environ.get("QUERY_STRING", "") or ""))
    body = read_body(environ)
    host = str(environ.get("REMOTE_ADDR", "") or "")
    try:
        port = int(str(environ.get("REMOTE_PORT", "0") or "0"))
    except ValueError:
        port = 0
    return Request(path, query, body, method, Message(), (host, port))


def normalize_result(result: Any) -> ApiResult:
    """把业务处理器的返回值归一为 ``ApiResult``。

    兼容三种返回：``ApiResult``、旧版 ``{"code", "message", "data"}``（code=0 为
    成功）、以及其它值（作为 data 直接放入成功结果）。
    """
    if isinstance(result, ApiResult):
        return result
    if isinstance(result, APIResponse):
        success = int(result.code) == 0
        return ApiResult(
            success=success,
            code="200" if success else str(result.code),
            data=result.data,
            message=result.message,
        )
    if isinstance(result, dict) and "code" in result:
        raw_code = result.get("code", 0)
        try:
            code = int(raw_code)
        except (TypeError, ValueError):
            code = 1
        success = code in (0, 200)
        return ApiResult(
            success=success,
            code="200" if success else str(raw_code),
            data=result.get("data"),
            message=str(result.get("message") or ("ok" if success else "接口执行失败")),
        )
    return ApiResult.ok(data=result)


def run_handler(
    handler_class: Any,
    api_path: str,
    env: Optional[Dict[str, str]] = None,
) -> int:
    """脚本 CGI 入口：单次请求 -> 指定 handler -> 输出统一 ApiResult 响应。

    业务脚本只需调用本函数并传入自己的 handler 与对外 API 路径；请求上下文全部
    从 CGI 环境变量还原，响应统一写成 ``{success, code, data, message}``。
    """
    request = build_request_from_env(env)
    request.path = api_path
    response = CgiResponse(request.client_address)
    try:
        handler = handler_class()
        setattr(handler, "_res", response)
        action = getattr(handler, "do_" + request.method, None)
        if action is None:
            response.send_error(405, "Method Not Allowed")
        else:
            result = action(request)
            if result is not None:
                response.send_json(normalize_result(result).to_dict())
    except Exception as exc:
        log.exception("CGI handler 执行失败: %s - %s", api_path, exc)
        if response.wfile.tell() == 0:
            response.send_error(500, "Internal Server Error")
    status, headers, output = response.to_output()
    write_cgi_output(status, headers, output)
    return 0


def run_cgi(handlers: Dict[str, Any]) -> int:
    """CGI 入口主流程：还原请求 -> 分发 -> 输出响应。"""
    env: Dict[str, str] = dict(os.environ)
    method = str(env.get("REQUEST_METHOD", "GET") or "GET").upper()
    path = str(env.get("PATH_INFO", "") or "").rstrip("/") or "/"
    query = parse_query(str(env.get("QUERY_STRING", "") or ""))
    body = read_body(env)
    host = str(env.get("REMOTE_ADDR", "") or "")
    try:
        port = int(str(env.get("REMOTE_PORT", "0") or "0"))
    except ValueError:
        port = 0
    response = CgiResponse((host, port))
    dispatch(handlers, method, path, query, body, response)
    status, headers, output = response.to_output()
    write_cgi_output(status, headers, output)
    return 0
