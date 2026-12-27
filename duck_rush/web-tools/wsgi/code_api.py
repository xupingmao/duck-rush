#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/code_api.py —— 二维码 / 一维码生成接口（GET/POST）。

与 ``duck-code`` CLI 共用 ``duck_utils.barcode_util`` 核心：

- ``GET ?action=defaults`` 返回码制、纠错级别、默认参数与限额
- ``POST {"action":"generate", "kind":"qr"|"barcode", "text":"...", ...}``
  返回 JSON（PNG 为 base64 编码，SVG 为源码字符串），含 ``download_url``
- ``GET ?action=generate&kind=qr&text=...`` 同上，参数放查询串
- ``GET ?action=download&kind=qr&text=...&format=png`` 直接返回原始图片流，
  便于浏览器下载与 ``<img src>`` 预览

仅允许本机访问；响应统一为 ``{success, code, data, message}``（download 除外）。
"""

import base64
import json
import re
import sys
from typing import Any, Dict, Iterable, Optional
from urllib.parse import urlencode

from duck_utils.barcode_util import (
    CodeError,
    defaults,
    generate,
    resolve_bar_height,
    resolve_border,
    resolve_color,
    resolve_error,
    resolve_format,
    resolve_kind,
    resolve_scale,
    resolve_symbol,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
MAX_REQUEST_BYTES = 256 * 1024  # 256KB，远大于文本上限，留足 JSON 转义开销


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


def normalize_params(params: Dict[str, Any]) -> Dict[str, Any]:
    """校验并规范化生成参数，返回可直接传给核心的选项字典。"""
    kind = resolve_kind(params.get("kind"))
    fmt = resolve_format(params.get("format"))
    dark = resolve_color(params.get("dark"), "dark", "#000000")
    light = resolve_color(params.get("light"), "light", "#FFFFFF")
    if dark == light:
        raise CodeError("前景色与背景色不能相同")
    opts: Dict[str, Any] = {
        "kind": kind,
        "fmt": fmt,
        "dark": dark,
        "light": light,
        "show_text": bool(params.get("show_text") or params.get("showText")),
    }
    if kind == "qr":
        opts["error"] = resolve_error(params.get("error"))
        opts["scale"] = resolve_scale(params.get("scale"), 6)
        opts["border"] = resolve_border(params.get("border"), 4)
    else:
        opts["sym"] = resolve_symbol(params.get("sym"))
        opts["scale"] = resolve_scale(params.get("scale"), 2)
        opts["border"] = resolve_border(params.get("border"), 10)
        raw_height = params.get("bar_height")
        if raw_height is None or raw_height == "":
            raw_height = params.get("barHeight")
        opts["bar_height"] = resolve_bar_height(raw_height)
    return opts


def build_query(params: Dict[str, Any], opts: Dict[str, Any]) -> str:
    """构造 download / img 预览用的查询串。"""
    query: Dict[str, str] = {
        "action": "download",
        "kind": opts["kind"],
        "text": str(params.get("text") or ""),
        "format": opts["fmt"],
        "scale": str(opts["scale"]),
        "border": str(opts["border"]),
        "dark": opts["dark"],
        "light": opts["light"],
    }
    if opts["kind"] == "qr":
        query["error"] = opts["error"]
    else:
        query["sym"] = opts["sym"]
        query["bar_height"] = str(opts["bar_height"])
        if opts["show_text"]:
            query["show_text"] = "1"
    return urlencode(query)


def safe_filename(content: str, extension: str) -> str:
    """生成 ASCII 安全的文件名。"""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", content).strip("_")[:32] or "code"
    return "%s.%s" % (slug, extension)


class CodeHandler:
    """条码业务处理器：协议无关，只依赖 Request。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise CodeError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise CodeError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise CodeError("请求体必须是 JSON 对象")
        return data

    def _generate_data(self, params: Dict[str, Any]) -> Dict[str, Any]:
        opts = normalize_params(params)
        result = generate(params.get("text"), **opts)
        data = result["data"]
        if result["format"] == "png":
            encoded: Any = base64.b64encode(data).decode("ascii")
        else:
            encoded = data
        return {
            "kind": result["kind"],
            "format": result["format"],
            "mime": result["mime"],
            "extension": result["extension"],
            "width": result["width"],
            "height": result["height"],
            "image": encoded,
            "imageEncoding": "base64" if result["format"] == "png" else "plain",
            "meta": result["meta"],
            "filename": safe_filename(result["content"], result["extension"]),
            "download_url": "/api/wsgi/code_api.py?" + build_query(params, opts),
        }

    def do_GET(self, request: Any) -> Optional[Dict[str, Any]]:
        """查询默认配置、生成或直接下载条码图片。"""
        denied = self._check_client()
        if denied:
            return denied
        query = request.query
        action = str(query.get("action") or "defaults").strip().lower()
        try:
            if action == "defaults":
                return ok(defaults())
            if action == "generate":
                return ok(self._generate_data(query), message="生成成功")
            if action == "download":
                opts = normalize_params(query)
                result = generate(query.get("text"), **opts)
                filename = safe_filename(result["content"], result["extension"])
                self._res.send_response(200)
                self._res.send_header("Content-Type", result["mime"])
                self._res.send_header("Content-Disposition",
                                      'attachment; filename="%s"' % filename)
                self._res.send_header("Cache-Control", "no-store")
                self._res.end_headers()
                self._res.wfile.write(result["data"])
                return None
            raise CodeError("未知操作: %s" % action)
        except (CodeError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """通过 JSON 请求体生成条码。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "generate").strip().lower()
            if action == "generate":
                return ok(self._generate_data(data), message="生成成功")
            raise CodeError("未知操作: %s" % action)
        except (CodeError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))


_BASE_APP = make_app(CodeHandler, "/api/code")


def app(environ: Dict[str, Any], start_response: Any) -> Iterable[bytes]:
    """限制 POST 请求体大小，避免超大请求直接读入内存。"""
    try:
        length = int(str(environ.get("CONTENT_LENGTH", "0") or "0"))
    except ValueError:
        length = 0
    if length > MAX_REQUEST_BYTES:
        start_response("413 Payload Too Large", [
            ("Content-Type", "application/json; charset=utf-8"),
        ])
        body = dict(fail("请求体过大（上限 %d 字节）" % MAX_REQUEST_BYTES), success=False)
        return [json.dumps(body, ensure_ascii=False).encode("utf-8")]
    return _BASE_APP(environ, start_response)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
