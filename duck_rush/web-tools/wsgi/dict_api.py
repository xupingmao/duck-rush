#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/dict_api.py —— duck-dict 键值字典接口（GET/POST）。

对外 API 路径 ``/api/dict``，与 ``duck-dict`` CLI 共用
``duck_utils.server.dict_util`` 数据层（JSONL，每个 key 对应一个字符串列表）：

- ``GET ?action=list&q=&mode=auto|regex|contains`` 列出或过滤全部 key（默认 action=list）
- ``GET ?action=search&q=&mode=`` 按 key 搜索的别名
- ``GET ?action=get&key=<key>`` 精确读取某个 key
- ``GET ?action=defaults`` 返回路径与长度限制等默认配置
- ``POST {"action":"set"|"update", "key":..., "values":[...]}` 覆盖写入
- ``POST {"action":"append", "key":..., "values":[...]}` 追加写入
- ``POST {"action":"set_item", "key":..., "index":0, "value":...}` 修改单条值（index 从 0 开始）
- ``POST {"action":"pop", "key":..., "index":0}` 删除单条值（省略 index 则删除最后一条）
- ``POST {"action":"rename", "key":..., "new_key":...}` 重命名 key
- ``POST {"action":"remove", "key":...}` 删除 key

仅允许本机访问；响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
from typing import Any, Dict, Iterable, Optional

from duck_utils.server.dict_util import (
    DictError, DictStore, MAX_KEY_BYTES, MAX_KEYS, MAX_VALUES_PER_KEY,
    MAX_VALUE_BYTES, get_dict_path, normalize_values,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
MAX_REQUEST_BYTES = 2 * 1024 * 1024
VALID_MODES = ("auto", "regex", "contains")


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 web-tools 的 APIResponse 结构）。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


def _to_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None or str(value).strip() == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class DictHandler:
    """字典业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """字典内容属于本机个人数据，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise DictError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise DictError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise DictError("请求体必须是 JSON 对象")
        return data

    def _values_from(self, data: Dict[str, Any]) -> Any:
        if "values" in data:
            return normalize_values(data.get("values"))
        if "value" in data:
            return normalize_values(data.get("value"))
        raise DictError("缺少 values 参数")

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """列出、搜索、读取单个 key 或返回默认配置。"""
        denied = self._check_client()
        if denied:
            return denied
        query = request.query
        action = str(query.get("action") or "list").strip().lower()
        store = DictStore(get_dict_path())
        try:
            if action == "defaults":
                return ok({
                    "path": store.path,
                    "max_key_bytes": MAX_KEY_BYTES,
                    "max_value_bytes": MAX_VALUE_BYTES,
                    "max_keys": MAX_KEYS,
                    "max_values_per_key": MAX_VALUES_PER_KEY,
                    "modes": list(VALID_MODES),
                })
            if action == "get":
                key = str(query.get("key") or "")
                values = store.get(key)
                if values is None:
                    raise DictError("未找到 key: %s" % key)
                return ok({"key": key, "values": values})
            if action in ("list", "search"):
                pattern = str(query.get("q") or query.get("pattern") or "")
                mode = str(query.get("mode") or "auto").strip().lower()
                if mode not in VALID_MODES:
                    raise DictError("未知的搜索模式: %s" % mode)
                items = store.search(pattern, mode) if pattern else store.items()
                return ok({"items": items, "total": len(items), "path": store.path,
                           "q": pattern, "mode": mode})
            raise DictError("未知操作: %s" % action)
        except (DictError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """写入、修改与删除字典条目。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "").strip().lower()
            store = DictStore(get_dict_path())
            key = str(data.get("key") or "")

            if action in ("set", "update"):
                values = self._values_from(data)
                count = store.set_replace(key, values)
                return ok({"key": key, "values": values, "count": count}, message="已保存")
            if action == "append":
                values = self._values_from(data)
                count = store.append(key, values)
                return ok({"key": key, "values": store.get(key) or [], "count": count},
                          message="已追加")
            if action == "set_item":
                index = _to_int(data.get("index"))
                if index is None:
                    raise DictError("缺少 index 参数")
                value = data.get("value")
                if value is None:
                    values = self._values_from(data)
                    value = values[0] if values else ""
                count = store.set_item(key, index, value)
                return ok({"key": key, "values": store.get(key) or [], "count": count},
                          message="已更新")
            if action == "remove":
                if not store.remove(key):
                    raise DictError("未找到 key: %s" % key)
                return ok({"key": key, "removed": True}, message="已删除 key")
            if action == "pop":
                values = store.get(key)
                if values is None:
                    raise DictError("未找到 key: %s" % key)
                index = _to_int(data.get("index"))
                if index is None:
                    index = len(values) - 1
                if not store.remove_item(key, index):
                    raise DictError("索引越界: %s 共 %d 条" % (key, len(values)))
                return ok({"key": key, "values": store.get(key) or [],
                           "count": max(0, len(values) - 1)}, message="已删除条目")
            if action == "rename":
                new_key = str(data.get("new_key") or "")
                if not store.rename(key, new_key):
                    raise DictError("未找到 key: %s" % key)
                return ok({"key": new_key, "values": store.get(new_key) or []},
                          message="已重命名")
            raise DictError("未知操作: %s" % action)
        except (DictError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))


_BASE_APP = make_app(DictHandler, "/api/dict")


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
