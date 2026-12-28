#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/leveldb_api.py —— LevelDB 浏览器接口（GET/POST）。

对外 API 路径 ``/api/leveldb``，基于 ``duck_utils.server.leveldb_util``：

- ``GET ?action=defaults`` 返回编码、限额与根目录限制
- ``GET ?action=browse&path=<dir>`` 浏览本机目录并标注 LevelDB 数据库
- ``GET ?action=recent`` 返回最近打开的数据库列表
- ``GET ?action=stats&path=<db>`` 统计条目数与体积
- ``GET ?action=list&path=<db>&prefix=&key_regex=&value_regex=&offset=&limit=&encoding=``
  按键有序扫描并分页
- ``GET ?action=get&path=<db>&key=<key>&encoding=`` 精确读取单个 key
- ``POST {"action":"put", "path":..., "key":..., "value":..., "encoding":...}`` 写入
- ``POST {"action":"delete", "path":..., "key":..., "encoding":...}`` 删除
- ``POST {"action":"create", "path":...}`` 创建并打开一个新的 LevelDB 数据库
- ``POST {"action":"recent_clear"}`` 清空最近列表

仅允许本机访问；响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
from typing import Any, Dict, Iterable, Optional

from duck_utils.server.leveldb_util import (
    DEFAULT_ENCODING, DEFAULT_LIST_LIMIT, MAX_BROWSE_ENTRIES, MAX_KEY_BYTES,
    MAX_LIST_LIMIT, MAX_PATH_BYTES, MAX_PATTERN_BYTES, MAX_RECENT,
    MAX_SCAN_ROWS, MAX_VALUE_BYTES, MIN_LIST_LIMIT,
    SUPPORTED_ENCODINGS, LeveldbError, LevelDBStore, add_recent, browse_dir,
    clear_recent, list_recent, normalize_encoding,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
MAX_REQUEST_BYTES = 2 * 1024 * 1024


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 web-tools 的 APIResponse 结构）。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


def _defaults() -> Dict[str, Any]:
    return {
        "encodings": list(SUPPORTED_ENCODINGS),
        "default_encoding": DEFAULT_ENCODING,
        "max_key_bytes": MAX_KEY_BYTES,
        "max_value_bytes": MAX_VALUE_BYTES,
        "max_path_bytes": MAX_PATH_BYTES,
        "max_pattern_bytes": MAX_PATTERN_BYTES,
        "max_scan_rows": MAX_SCAN_ROWS,
        "max_browse_entries": MAX_BROWSE_ENTRIES,
        "max_recent": MAX_RECENT,
        "min_list_limit": MIN_LIST_LIMIT,
        "max_list_limit": MAX_LIST_LIMIT,
        "default_list_limit": DEFAULT_LIST_LIMIT,
        "max_request_bytes": MAX_REQUEST_BYTES,
    }


class LeveldbHandler:
    """LevelDB 业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """LevelDB 属于本机数据，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise LeveldbError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise LeveldbError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise LeveldbError("请求体必须是 JSON 对象")
        return data

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """查询数据库、扫描条目、浏览目录或返回默认配置。"""
        denied = self._check_client()
        if denied:
            return denied
        query = request.query
        action = str(query.get("action") or "list").strip().lower()
        try:
            if action == "defaults":
                return ok(_defaults())
            if action == "browse":
                return ok(browse_dir(query.get("path")))
            if action == "recent":
                return ok({"items": list_recent(), "max_recent": MAX_RECENT})
            if action == "get":
                encoding = normalize_encoding(query.get("encoding"))
                store = LevelDBStore(query.get("path"), create=False)
                result = store.get(query.get("key"), encoding,
                                   key_encoding=query.get("key_encoding") or DEFAULT_ENCODING)
                if not result["found"]:
                    raise LeveldbError("未找到 key: %s" % query.get("key"))
                return ok(result)
            if action == "stats":
                store = LevelDBStore(query.get("path"), create=False)
                return ok(store.stats())
            if action == "list":
                store = LevelDBStore(query.get("path"), create=False)
                return ok(store.scan(
                    prefix=query.get("prefix"),
                    key_regex=query.get("key_regex"),
                    value_regex=query.get("value_regex"),
                    offset=query.get("offset"),
                    limit=query.get("limit"),
                    encoding=query.get("encoding"),
                    key_encoding=query.get("key_encoding") or DEFAULT_ENCODING,
                ))
            raise LeveldbError("未知操作: %s" % action)
        except (LeveldbError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """写入、删除、创建数据库或管理最近列表。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "").strip().lower()
            if action == "recent_clear":
                return ok({"items": clear_recent()}, message="已清空最近列表")
            if action == "browse":
                return ok(browse_dir(data.get("path")))

            encoding = normalize_encoding(data.get("encoding"))
            key_encoding = normalize_encoding(data.get("key_encoding") or DEFAULT_ENCODING)
            store = LevelDBStore(data.get("path"), create=(action == "create"))
            if action == "put":
                result = store.put(data.get("key"), data.get("value"), encoding,
                                   key_encoding=key_encoding)
                add_recent(store.path)
                return ok(result, message="已写入")
            if action == "delete":
                result = store.delete(data.get("key"), encoding, key_encoding=key_encoding)
                add_recent(store.path)
                return ok(result, message="已删除")
            if action == "create":
                result = store.stats()
                add_recent(store.path)
                return ok(result, message="已打开数据库")
            raise LeveldbError("未知操作: %s" % action)
        except (LeveldbError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))


_BASE_APP = make_app(LeveldbHandler, "/api/leveldb")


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
