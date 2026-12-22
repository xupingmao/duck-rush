#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/curl.py —— duck-curl 的 Web 请求接口。

对外 API 路径 ``/api/curl``，与 ``duck-curl`` CLI 共用
``duck_utils.curl_util.execute_curl`` 核心：

- ``GET`` 返回接口说明与限制；
- ``POST`` JSON 请求配置并发起 HTTP 请求，返回 ``{success, code, data, message}``，
  其中 ``data`` 包含 status、reason、headers、body/body_base64、size、elapsed、
  url、redirects、content_type 等字段。

请求体示例::

    {
      "url": "https://httpbin.org/get",
      "method": "GET",
      "params": [{"key": "a", "value": "1"}],
      "headers": [{"key": "Accept", "value": "application/json"}],
      "body_type": "none|raw|json|form|multipart",
      "body": "...",
      "auth": {"username": "u", "password": "p"},
      "follow_redirects": true,
      "insecure": false,
      "compressed": true,
      "timeout": 15
    }

仅允许本机访问；仅允许 http/https 协议；限制响应体与超时，并阻止请求自身造成递归。
"""

import json
import sys
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from duck_utils.curl_util import (
    CurlError,
    CurlOptions,
    DEFAULT_MAX_REDIRECTS,
    DEFAULT_TIMEOUT,
    execute_curl,
)
from duck_utils.server.duck_server import resolve_port
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_TIMEOUT = 30.0
MAX_TEXT_CHARS = 200000
ALLOWED_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 web-tools 的 APIResponse 结构）。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


def _as_pairs(value: Any) -> List[str]:
    """把 dict / list[dict] / list[str] 统一转成 ``k=v`` 字符串列表。"""
    if value is None:
        return []
    if isinstance(value, dict):
        return ["%s=%s" % (k, v) for k, v in value.items()]
    if isinstance(value, list):
        result: List[str] = []
        for item in value:
            if isinstance(item, dict):
                key = item.get("key") or item.get("name") or ""
                val = item.get("value") or ""
                result.append("%s=%s" % (key, val))
            elif isinstance(item, str):
                result.append(item)
        return result
    return []


def _as_headers(value: Any) -> List[str]:
    """把 dict / list[dict] / list[str] 统一转成 ``Key: Value`` 列表。"""
    if value is None:
        return []
    if isinstance(value, dict):
        return ["%s: %s" % (k, v) for k, v in value.items()]
    if isinstance(value, list):
        result: List[str] = []
        for item in value:
            if isinstance(item, dict):
                key = item.get("key") or item.get("name") or ""
                val = item.get("value") or ""
                result.append("%s: %s" % (key, val))
            elif isinstance(item, str):
                result.append(item)
        return result
    return []


def _self_port() -> int:
    """返回当前 duck-server 监听端口，用于阻止对自身 API 的递归请求。"""
    try:
        return int(resolve_port(None))
    except (TypeError, ValueError):
        return 8000


def _is_self_recursion(url: str) -> bool:
    """阻止通过 Web 页面调用当前服务的 curl 接口形成递归。"""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_CLIENT_HOSTS:
        return False
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return False
    if port != _self_port():
        return False
    path = parsed.path.rstrip("/")
    return path == "/api/curl" or path.endswith("/wsgi/curl.py")


def _clamp_float(value: Any, default: float, low: float, high: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def _build_options(data: Dict[str, Any]) -> CurlOptions:
    """把前端 JSON 配置转换为共享的 CurlOptions。"""
    body_type = str(data.get("body_type") or "none").lower()
    body_text = data.get("body")
    raw_data: Optional[str] = None
    json_data: Optional[str] = None
    form: List[str] = []

    if body_type == "json":
        if isinstance(body_text, (dict, list)):
            json_data = json.dumps(body_text, ensure_ascii=False)
        elif body_text is not None and str(body_text) != "":
            json_data = str(body_text)
    elif body_type == "raw":
        if body_text is not None:
            raw_data = str(body_text)
    elif body_type in ("form", "multipart"):
        form = _as_pairs(body_text if body_text is not None else data.get("form"))
    elif body_type == "none":
        pass
    else:
        raise CurlError("不支持的 body_type: %s" % body_type)

    auth = data.get("auth")
    basic_auth: Optional[str] = None
    if isinstance(auth, dict) and (auth.get("username") or auth.get("password")):
        basic_auth = "%s:%s" % (auth.get("username") or "", auth.get("password") or "")

    method = str(data.get("method") or "").upper() or None
    if method and method not in ALLOWED_METHODS:
        raise CurlError("不支持的请求方法: %s" % method)

    return CurlOptions(
        url=str(data.get("url") or ""),
        method=method,
        headers=_as_headers(data.get("headers")),
        query=_as_pairs(data.get("params")),
        data=raw_data,
        json_data=json_data,
        form=form,
        basic_auth=basic_auth,
        cookie=data.get("cookie") or None,
        referer=data.get("referer") or None,
        user_agent=data.get("user_agent") or None,
        follow_redirects=bool(data.get("follow_redirects", True)),
        max_redirects=_clamp_int(data.get("max_redirects"), DEFAULT_MAX_REDIRECTS, 0, 30),
        insecure=bool(data.get("insecure", False)),
        compressed=bool(data.get("compressed", True)),
        timeout=_clamp_float(data.get("timeout"), DEFAULT_TIMEOUT, 0.1, MAX_TIMEOUT),
        max_bytes=_clamp_int(data.get("max_bytes"), MAX_RESPONSE_BYTES, 1024, MAX_RESPONSE_BYTES),
        fail=False,
    )


class CurlHandler:
    """curl 业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise CurlError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise CurlError("请求体不是合法 JSON: %s" % exc)
        if not isinstance(data, dict):
            raise CurlError("请求体必须是 JSON 对象")
        return data

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """返回接口说明与限制。"""
        denied = self._check_client()
        if denied:
            return denied
        return ok({
            "usage": "POST JSON 配置发起 HTTP 请求，详见 WSGI 脚本文档",
            "methods": list(ALLOWED_METHODS),
            "body_types": ["none", "raw", "json", "form", "multipart"],
            "max_timeout": MAX_TIMEOUT,
            "max_response_bytes": MAX_RESPONSE_BYTES,
        })

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """执行一次 HTTP 请求并返回完整响应信息。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            url = str(data.get("url") or "").strip()
            if not url:
                raise CurlError("缺少请求 URL")
            if _is_self_recursion(url):
                raise CurlError("禁止通过 Web 接口递归请求自身")
            options = _build_options(data)
            result = execute_curl(options)
            if result.error is not None:
                return fail(result.error, code=result.exit_code)
            return ok(result.to_dict(max_text_chars=MAX_TEXT_CHARS))
        except CurlError as exc:
            return fail(str(exc), code=exc.code)


app = make_app(CurlHandler, "/api/curl")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
