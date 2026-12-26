#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/uuid_api.py —— duck-uuid UUID 生成与解析接口（GET/POST）。

与 ``duck-uuid`` CLI 共用 ``duck_utils.uuid_util`` 核心：

- ``GET ?action=defaults`` 返回版本、格式、命名空间与限额配置
- ``GET ?action=generate&version=4&count=1&format=canonical&namespace=dns&name=&node=``
- ``POST {"action":"generate", ...}`` 同上（参数放 JSON 请求体）
- ``GET ?action=inspect&uuid=<uuid>`` 或 ``?action=inspect&text=<多行文本>`` 解析/校验
- ``POST {"action":"inspect","text":"..."}` 批量解析（上限 1000 条 / 128KB）

仅允许本机访问；响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
from typing import Any, Dict, Iterable, Optional

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.uuid_util import (
    MAX_COUNT,
    UUIDError,
    defaults,
    generate_uuids,
    inspect_text,
    inspect_uuid,
    resolve_count,
    resolve_format,
    resolve_version,
)

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
MAX_REQUEST_BYTES = 512 * 1024  # 512KB，远大于解析文本上限，留足 JSON 转义开销


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


class UuidHandler:
    """UUID 业务处理器：协议无关，只依赖 Request。"""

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
            raise UUIDError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise UUIDError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise UUIDError("请求体必须是 JSON 对象")
        return data

    def _do_generate(self, params: Dict[str, Any]) -> Dict[str, Any]:
        version = resolve_version(params.get("version"))
        count = resolve_count(params.get("count"))
        fmt = resolve_format(params.get("format"))
        values = generate_uuids(
            version=version,
            count=count,
            fmt=fmt,
            namespace=params.get("namespace"),
            name=params.get("name"),
            node=params.get("node"),
        )
        return ok({
            "uuids": values,
            "items": [inspect_uuid(v) for v in values],
            "count": len(values),
            "version": version,
            "format": fmt,
            "limits": {"max_count": MAX_COUNT},
        }, message="已生成 %d 个 UUID" % len(values))

    def _do_inspect(self, params: Dict[str, Any]) -> Dict[str, Any]:
        if params.get("text") is not None:
            result = inspect_text(str(params.get("text")))
        elif params.get("uuid"):
            result = {
                "items": [inspect_uuid(str(params.get("uuid")))],
                "errors": [],
                "total": 1,
            }
        else:
            raise UUIDError("缺少 uuid / text 参数")
        return ok(result, message="解析完成：%d 条有效，%d 条错误" % (
            len(result["items"]), len(result["errors"])))

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """查询默认配置、生成或解析 UUID。"""
        denied = self._check_client()
        if denied:
            return denied
        query = request.query
        action = str(query.get("action") or "generate").strip().lower()
        try:
            if action == "defaults":
                return ok(defaults())
            if action == "generate":
                return self._do_generate(query)
            if action == "inspect":
                return self._do_inspect(query)
            raise UUIDError("未知操作: %s" % action)
        except (UUIDError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """通过 JSON 请求体生成或批量解析 UUID。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "generate").strip().lower()
            if action == "generate":
                return self._do_generate(data)
            if action == "inspect":
                return self._do_inspect(data)
            raise UUIDError("未知操作: %s" % action)
        except (UUIDError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))


_BASE_APP = make_app(UuidHandler, "/api/uuid")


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
        body = fail("请求体过大（上限 %d 字节）" % MAX_REQUEST_BYTES)
        return [json.dumps(body, ensure_ascii=False).encode("utf-8")]
    return _BASE_APP(environ, start_response)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
