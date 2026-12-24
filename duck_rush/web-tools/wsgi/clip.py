#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/clip.py —— 剪贴板历史接口（GET/POST）。

对外 API 路径 ``/api/clip``，通过 ``duck_utils.server.clip_util.ClipStore``
与 ``duck-clip`` CLI / 采集守护进程共享同一份 SQLite 历史库：

- ``GET ?id=<id>`` 获取单条完整内容（文本 / 文件列表 / 图片元数据）；
- ``GET ?id=<id>&raw=1`` 直接返回图片 PNG 二进制；
- ``GET ?q=&pinned=1&kind=image&limit=50&offset=0`` 列出历史（默认），同时返回统计、
  配置与守护进程状态：``{items, total, stats, config, daemon_running, daemon_pid, now}``；
- ``POST`` JSON ``{"action": ...}``：
  - ``scan`` 立即扫描一次系统剪贴板；
  - ``copy`` + ``id`` 把某条历史写回剪贴板；
  - ``pin`` + ``id`` + ``pinned`` 固定 / 取消固定；
  - ``delete`` + ``id`` 删除单条；
  - ``clear`` + ``keep_pinned`` 清空历史；
  - ``start_daemon`` / ``stop_daemon`` 启停采集守护进程；
  - ``config`` + ``interval`` / ``max_entries`` / ``max_text_chars`` / ``max_image_bytes`` 修改配置。

仅允许本机访问，响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
import time
from typing import Any, Dict, Iterable, Optional

from duck_utils.server.clip_util import (
    MAX_REQUEST_BYTES,
    ClipError,
    ClipStore,
    create_backend,
    daemon_pid,
    daemon_running,
    run_scan_once,
    start_daemon,
    stop_daemon,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 web-tools 的 APIResponse 结构）。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


def _to_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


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


class ClipHandler:
    """剪贴板历史业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """剪贴板历史属于本机个人数据，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise ClipError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ClipError("请求体不是合法 JSON: %s" % exc)
        if not isinstance(data, dict):
            raise ClipError("请求体必须是 JSON 对象")
        return data

    def _status_payload(self, store: ClipStore) -> Dict[str, Any]:
        return {
            "stats": store.stats(),
            "config": store.get_config(),
            "daemon_running": daemon_running(),
            "daemon_pid": daemon_pid(),
            "now": time.time(),
        }

    def do_GET(self, request: Any) -> Optional[Dict[str, Any]]:
        """列出历史或按 ID 获取单条完整内容。"""
        denied = self._check_client()
        if denied:
            return denied
        store = ClipStore()
        query = request.query
        try:
            if query.get("id"):
                item_id = _to_int(query.get("id"), 0)
                item = store.get_item(item_id)
                if item is None:
                    raise ClipError("记录不存在: #%s" % query.get("id"))
                if query.get("raw") in ("1", "true", "yes"):
                    png = store.get_blob(item_id)
                    if png is None:
                        raise ClipError("该记录没有图片内容")
                    self._res.send_response(200)
                    self._res.send_header("Content-Type", "image/png")
                    self._res.send_header("Cache-Control", "private, max-age=3600")
                    self._res.wfile.write(png)
                    return None
                return ok({"item": item})
            pinned_raw = query.get("pinned")
            pinned: Optional[bool] = None
            if pinned_raw not in (None, ""):
                pinned = _to_bool(pinned_raw, False)
            limit = _to_int(query.get("limit"), 50)
            offset = max(0, _to_int(query.get("offset"), 0))
            items, total = store.list_items(
                query=query.get("q") or "",
                pinned=pinned,
                limit=limit,
                offset=offset,
                kind=query.get("kind") or None,
            )
            payload: Dict[str, Any] = {
                "items": items,
                "total": total,
                "limit": max(1, min(limit, 200)),
                "offset": offset,
            }
            payload.update(self._status_payload(store))
            return ok(payload)
        except (ClipError, ValueError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """执行扫描、复制、固定、删除、清空、启停守护进程、修改配置等操作。"""
        denied = self._check_client()
        if denied:
            return denied
        store = ClipStore()
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "").strip().lower()
            if action == "scan":
                result = run_scan_once(store=store)
                payload: Dict[str, Any] = {"result": result}
                payload.update(self._status_payload(store))
                return ok(payload)
            if action == "copy":
                backend = create_backend()
                item = store.copy_item(_to_int(data.get("id"), 0), backend)
                payload = {"copied": True, "item": item}
                payload.update(self._status_payload(store))
                return ok(payload)
            if action == "pin":
                pinned = _to_bool(data.get("pinned"), True)
                item = store.set_pin(_to_int(data.get("id"), 0), pinned)
                return ok({"item": item})
            if action == "delete":
                removed = store.delete(_to_int(data.get("id"), 0))
                if not removed:
                    raise ClipError("记录不存在: #%s" % data.get("id"))
                return ok({"deleted": 1})
            if action == "clear":
                keep_pinned = _to_bool(data.get("keep_pinned"), False)
                deleted = store.clear(keep_pinned=keep_pinned)
                payload = {"deleted": deleted}
                payload.update(self._status_payload(store))
                return ok(payload)
            if action == "start_daemon":
                started = start_daemon()
                time.sleep(0.1)
                payload = {"started": started}
                payload.update(self._status_payload(store))
                return ok(payload)
            if action == "stop_daemon":
                stopped = stop_daemon()
                payload = {"stopped": stopped}
                payload.update(self._status_payload(store))
                return ok(payload)
            if action == "config":
                config = store.update_config(
                    interval=data.get("interval"),
                    max_entries=data.get("max_entries"),
                    max_text_chars=data.get("max_text_chars"),
                    max_image_bytes=data.get("max_image_bytes"),
                )
                payload = {"config": config}
                payload.update(self._status_payload(store))
                return ok(payload)
            raise ClipError("未知操作: %s" % action)
        except ClipError as exc:
            return fail(str(exc))


_BASE_APP = make_app(ClipHandler, "/api/clip")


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
