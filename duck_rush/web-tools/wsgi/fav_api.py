#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/fav_api.py —— duck-fav 文件收藏夹接口（GET/POST）。

对外 API 路径 ``/api/fav``，与 ``duck-fav`` CLI 共用
``duck_utils.server.fav_util`` 数据层（JSONL，每行 ``{"id":..., "path":...}``）：

- ``GET ?action=list&q=&mode=auto|regex|contains&filter=all|dir|file|missing`` 列出/搜索
- ``GET ?action=search&...`` 列出/搜索的别名
- ``GET ?action=get&id=<id>`` 按 id 精确读取一条
- ``GET ?action=defaults`` 返回路径与上限等默认配置
- ``POST {"action":"add","paths":["..."]}` 收藏一个或多个路径（按绝对路径去重）
- ``POST {"action":"remove","id":N}` / `{"ids":[...]}` / `{"paths":[...]}` 取消收藏
- ``POST {"action":"clear"}` 清空收藏
- ``POST {"action":"open","id":N}` 用系统默认程序打开已收藏且存在的文件/目录

仅允许本机访问；响应统一为 ``{success, code, data, message}``。
"""

import json
import os
import platform
import subprocess
import sys
from typing import Any, Dict, Iterable, List, Optional

from duck_utils.server.fav_util import (
    FAV_FILE_ENV,
    FavError,
    MAX_PATH_BYTES,
    MAX_RECORDS,
    VALID_FILTERS,
    VALID_MODES,
    add_paths,
    clear_records,
    get_item,
    list_items,
    new_store,
    normalize_paths,
    remove_records,
    summarize,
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


def _to_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None or str(value).strip() == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _open_path(path: str) -> None:
    """调用系统默认程序打开路径（无 shell，路径必须来自收藏夹且已存在）。"""
    system = platform.system()
    if system == "Windows":
        starter = getattr(os, "startfile", None)
        if starter is None:
            raise FavError("当前平台不支持直接打开")
        starter(path)
    elif system == "Darwin":
        subprocess.Popen(["open", path])
    elif system == "Linux":
        subprocess.Popen(["xdg-open", path])
    else:
        raise FavError("不支持的操作系统: %s" % system)


class FavHandler:
    """收藏夹业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """收藏夹属于本机个人数据，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise FavError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise FavError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise FavError("请求体必须是 JSON 对象")
        return data

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """列出、搜索、读取单条或返回默认配置。"""
        denied = self._check_client()
        if denied:
            return denied
        query = request.query
        action = str(query.get("action") or "list").strip().lower()
        store = new_store()
        try:
            if action == "defaults":
                return ok({
                    "path": store.path,
                    "env": FAV_FILE_ENV,
                    "max_path_bytes": MAX_PATH_BYTES,
                    "max_records": MAX_RECORDS,
                    "modes": list(VALID_MODES),
                    "filters": list(VALID_FILTERS),
                })
            if action == "get":
                item_id = _to_int(query.get("id"))
                if item_id is None:
                    raise FavError("缺少 id 参数")
                item = get_item(store, item_id)
                if item is None:
                    raise FavError("未找到收藏 #%d" % item_id)
                return ok({"item": item})
            if action in ("list", "search"):
                q = str(query.get("q") or query.get("keyword") or "")
                mode = str(query.get("mode") or "auto").strip().lower()
                filter_kind = str(query.get("filter") or "all").strip().lower()
                items = list_items(store, q, mode, filter_kind)
                all_items = list_items(store)
                return ok({
                    "items": items,
                    "total": len(items),
                    "stats": summarize(all_items),
                    "path": store.path,
                    "q": q,
                    "mode": mode,
                    "filter": filter_kind,
                })
            raise FavError("未知操作: %s" % action)
        except (FavError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """添加、删除、清空与打开收藏项。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "").strip().lower()
            store = new_store()

            if action == "add":
                paths = normalize_paths(data.get("paths"))
                added = add_paths(store, paths)
                all_items = list_items(store)
                return ok({
                    "added": added,
                    "added_count": len(added),
                    "skipped_count": len(paths) - len(added),
                    "stats": summarize(all_items),
                }, message="已收藏 %d 项" % len(added))

            if action == "remove":
                ids = data.get("ids")
                id_list: Optional[List[int]] = None
                if ids is not None:
                    if not isinstance(ids, list):
                        raise FavError("ids 必须是整数数组")
                    id_list = []
                    for value in ids:
                        parsed = _to_int(value)
                        if parsed is None:
                            raise FavError("id 必须是整数")
                        id_list.append(parsed)
                elif data.get("id") is not None:
                    parsed = _to_int(data.get("id"))
                    if parsed is None:
                        raise FavError("id 必须是整数")
                    id_list = [parsed]
                path_list = normalize_paths(data.get("paths")) if data.get("paths") is not None else None
                if not id_list and not path_list:
                    raise FavError("请指定 id / ids / paths")
                removed = remove_records(store, path_list, id_list)
                return ok({"removed": removed, "stats": summarize(list_items(store))},
                          message="已取消收藏 %d 项" % removed)

            if action == "clear":
                removed = clear_records(store)
                return ok({"removed": removed, "stats": summarize([])},
                          message="已清空收藏")

            if action == "open":
                item_id = _to_int(data.get("id"))
                if item_id is None:
                    raise FavError("缺少 id 参数")
                item = get_item(store, item_id)
                if item is None:
                    raise FavError("未找到收藏 #%d" % item_id)
                if not item["exists"]:
                    raise FavError("路径不存在: %s" % item["path"])
                try:
                    _open_path(item["path"])
                except OSError as exc:
                    raise FavError("无法打开路径: %s" % exc) from exc
                return ok({"opened": item["path"]}, message="已打开")

            raise FavError("未知操作: %s" % action)
        except (FavError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))


_BASE_APP = make_app(FavHandler, "/api/fav")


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
