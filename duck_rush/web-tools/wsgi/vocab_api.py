#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/vocab_api.py —— 生词本接口（GET/POST）。

对外 API 路径 ``/api/vocab``，与 ``duck-vocab`` CLI 共用
``duck_utils.server.vocab_util`` 数据层（JSONL）：

- ``GET ?action=list&q=&tag=&unmastered=0|1&limit=&offset=`` 列出并过滤生词（默认 action=list）
- ``GET ?action=search&...`` 与 list 等价的别名
- ``GET ?action=get&id=<id>`` 读取单条生词
- ``GET ?action=defaults`` 返回路径与长度限制等默认配置
- ``POST {"action":"add", "word":..., "meaning":..., "tags":...}`` 新增生词
- ``POST {"action":"update", "id":..., ...}`` 仅更新给定字段
- ``POST {"action":"remove", "id":...}`` 删除生词
- ``POST {"action":"master", "id":..., "mastered":true|false}`` 标记/取消掌握
- ``POST {"action":"review", "id":...}`` 累计复习次数

仅允许本机访问；响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
from typing import Any, Dict, Iterable, Optional

from duck_utils.server.vocab_util import (
    MAX_ENTRIES, MAX_FILE_BYTES, MAX_TAG_BYTES, MAX_TAGS, MAX_TEXT_BYTES,
    MAX_WORD_BYTES, VocabError, VocabStore, get_vocab_path,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
MAX_REQUEST_BYTES = 1024 * 1024
MIN_LIST_LIMIT = 1
MAX_LIST_LIMIT = 200
DEFAULT_LIST_LIMIT = 200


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


def _to_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    raise VocabError("布尔参数无效: %s" % value)


def _clamp_limit(value: Any) -> int:
    num = _to_int(value, DEFAULT_LIST_LIMIT)
    assert num is not None
    return max(MIN_LIST_LIMIT, min(MAX_LIST_LIMIT, num))


def _clamp_offset(value: Any) -> int:
    num = _to_int(value, 0)
    assert num is not None
    return max(0, num)


class VocabHandler:
    """生词本业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """生词本属于本机个人数据，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise VocabError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise VocabError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise VocabError("请求体必须是 JSON 对象")
        return data

    def _require_id(self, data: Dict[str, Any]) -> int:
        rid = _to_int(data.get("id"))
        if rid is None or rid <= 0:
            raise VocabError("缺少有效的 id 参数")
        return rid

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """列出、搜索、读取单条生词或返回默认配置。"""
        denied = self._check_client()
        if denied:
            return denied
        query = request.query
        action = str(query.get("action") or "list").strip().lower()
        store = VocabStore(get_vocab_path())
        try:
            if action == "defaults":
                return ok({
                    "path": store.path,
                    "max_file_bytes": MAX_FILE_BYTES,
                    "max_entries": MAX_ENTRIES,
                    "max_word_bytes": MAX_WORD_BYTES,
                    "max_text_bytes": MAX_TEXT_BYTES,
                    "max_tags": MAX_TAGS,
                    "max_tag_bytes": MAX_TAG_BYTES,
                    "max_request_bytes": MAX_REQUEST_BYTES,
                    "min_list_limit": MIN_LIST_LIMIT,
                    "max_list_limit": MAX_LIST_LIMIT,
                })
            if action == "get":
                rid = self._require_id(query)
                entry = store.get_by_id(rid)
                if entry is None:
                    raise VocabError("未找到生词 #%d" % rid)
                return ok({"entry": entry.to_dict()})
            if action in ("list", "search"):
                q = str(query.get("q") or query.get("query") or "")
                tag = str(query.get("tag") or "").strip() or None
                unmastered_only = _to_bool(query.get("unmastered"), False)
                limit = _clamp_limit(query.get("limit"))
                offset = _clamp_offset(query.get("offset"))
                items = store.search(q, tag, unmastered_only)
                page = [e.to_dict() for e in items[offset:offset + limit]]
                return ok({
                    "items": page,
                    "total": len(items),
                    "limit": limit,
                    "offset": offset,
                    "tags": store.all_tags(),
                    "stats": store.stats(),
                    "path": store.path,
                    "q": q,
                    "tag": tag or "",
                    "unmastered": unmastered_only,
                })
            raise VocabError("未知操作: %s" % action)
        except (VocabError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """新增、修改与删除生词，以及掌握状态与复习计数。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "").strip().lower()
            store = VocabStore(get_vocab_path())

            if action == "add":
                created = store.add(
                    word=str(data.get("word") or ""),
                    meaning=str(data.get("meaning") or ""),
                    example=str(data.get("example") or ""),
                    note=str(data.get("note") or ""),
                    tags=data.get("tags"),
                )
                return ok({"entry": created.to_dict()}, message="已添加生词 #%d" % created.id)

            rid = self._require_id(data)
            if action == "remove":
                if not store.remove(rid):
                    raise VocabError("未找到生词 #%d" % rid)
                return ok({"id": rid, "removed": True}, message="已删除生词 #%d" % rid)

            if action == "master":
                value = _to_bool(data.get("mastered"), True)
                if not store.set_mastered(rid, value):
                    raise VocabError("未找到生词 #%d" % rid)
                entry = store.get_by_id(rid)
                assert entry is not None
                return ok({"entry": entry.to_dict()},
                          message="已标记为掌握" if value else "已取消掌握")

            if action == "review":
                if not store.increment_review(rid):
                    raise VocabError("未找到生词 #%d" % rid)
                entry = store.get_by_id(rid)
                assert entry is not None
                return ok({"entry": entry.to_dict()}, message="已累计复习次数")

            if action == "update":
                fields: Dict[str, Any] = {}
                for key in ("word", "meaning", "example", "note", "tags", "mastered"):
                    if key in data and data[key] is not None:
                        fields[key] = data[key]
                if not fields:
                    raise VocabError("未提供任何要更新的字段")
                entry = store.update(rid, **fields)
                if entry is None:
                    raise VocabError("未找到生词 #%d" % rid)
                return ok({"entry": entry.to_dict()}, message="已更新生词 #%d" % rid)

            raise VocabError("未知操作: %s" % action)
        except (VocabError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))


_BASE_APP = make_app(VocabHandler, "/api/vocab")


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
