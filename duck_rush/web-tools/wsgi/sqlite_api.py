#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/sqlite_api.py —— 本机 SQLite 数据库 Web 操作接口。

与 ``duck_utils.server.sqlite_web_util`` 共享数据层，仅允许本机访问：

- ``GET ?browse=<dir>`` 浏览目录中的 SQLite 文件；无参数返回限额配置。
- ``GET ?schema=<path>&count_rows=1`` 获取表、视图、索引、触发器与列信息。
- ``GET ?rows=<path>&table=<name>&limit=&offset=&order=&desc=&column=&keyword=``
  分页读取数据。
- ``POST`` JSON ``{"action": ..., ...}`` 支持 ``browse`` / ``create`` /
  ``schema`` / ``rows`` / ``sql`` / ``insert`` / ``update`` / ``delete``。

响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
from typing import Any, Dict, Iterable, Optional

from duck_utils.server.sqlite_web_util import (
    SqliteWebError, browse_dir, create_database, defaults, delete_row,
    execute_sql, get_rows, get_schema, insert_row, update_row,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
MAX_REQUEST_BYTES = 512 * 1024  # 512 KB


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


def _to_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default


class SqliteHandler:
    """SQLite 业务处理器：协议无关，只依赖 ``Request``。"""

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
            raise SqliteWebError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise SqliteWebError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise SqliteWebError("请求体必须是 JSON 对象")
        return data

    @staticmethod
    def _require_str(params: Dict[str, Any], key: str, alt: Optional[str] = None) -> str:
        value = params.get(key)
        if value is None and alt is not None:
            value = params.get(alt)
        if value is None or str(value).strip() == "":
            raise SqliteWebError("缺少参数: %s" % key)
        return str(value)

    @staticmethod
    def _require_dict(params: Dict[str, Any], key: str) -> Dict[str, Any]:
        value = params.get(key)
        if not isinstance(value, dict):
            raise SqliteWebError("参数 %s 必须是对象" % key)
        return value

    def _dispatch(self, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if action == "browse":
            return ok(browse_dir(params.get("dir") or params.get("path")))
        if action == "create":
            return ok(create_database(self._require_str(params, "path")), message="已创建数据库")
        if action == "schema":
            return ok(get_schema(self._require_str(params, "path", "schema"),
                                 count_rows=_to_bool(params.get("count_rows"), True)))
        if action == "rows":
            return ok(get_rows(
                self._require_str(params, "path", "rows"),
                self._require_str(params, "table"),
                limit=params.get("limit"),
                offset=params.get("offset"),
                order_column=params.get("order") or params.get("order_column"),
                desc=_to_bool(params.get("desc")),
                search_column=params.get("column") or params.get("search_column"),
                search_text=params.get("keyword") or params.get("search_text"),
            ))
        if action == "sql":
            return ok(execute_sql(self._require_str(params, "path"),
                                  self._require_str(params, "sql")))
        if action == "insert":
            return ok(insert_row(self._require_str(params, "path"),
                                 self._require_str(params, "table"),
                                 self._require_dict(params, "values")),
                      message="已插入一行")
        if action == "update":
            return ok(update_row(self._require_str(params, "path"),
                                 self._require_str(params, "table"),
                                 params.get("keys"),
                                 self._require_dict(params, "key_values"),
                                 self._require_dict(params, "values")),
                      message="已更新一行")
        if action == "delete":
            return ok(delete_row(self._require_str(params, "path"),
                                 self._require_str(params, "table"),
                                 params.get("keys"),
                                 self._require_dict(params, "key_values")),
                      message="已删除一行")
        raise SqliteWebError("未知操作: %s" % action)

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        query = request.query
        try:
            if query.get("browse") is not None:
                return ok(browse_dir(query.get("browse")))
            if query.get("schema"):
                return ok(get_schema(query.get("schema"),
                                     count_rows=_to_bool(query.get("count_rows"), True)))
            if query.get("rows") and query.get("table"):
                return self._dispatch("rows", query)
            return ok({"defaults": defaults()})
        except (SqliteWebError, ValueError, TypeError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "").strip().lower()
            return self._dispatch(action, data)
        except (SqliteWebError, ValueError, TypeError) as exc:
            return fail(str(exc))


_BASE_APP = make_app(SqliteHandler, "/api/sqlite")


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
        body["success"] = False
        return [json.dumps(body, ensure_ascii=False).encode("utf-8")]
    return _BASE_APP(environ, start_response)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
