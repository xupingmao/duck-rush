#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/remind.py —— 提醒事项接口（GET/POST/PUT/PATCH/DELETE）。

对外 API 路径 ``/api/remind``，通过 ``duck_utils.server.remind_util.ReminderDao``
与 ``duck-remind`` CLI / 守护进程共享同一份持久化数据：

- ``GET /api/wsgi/remind.py?status=active|pending|triggered|done|all`` 列出提醒与统计；
  ``GET ?id=<id>`` 获取单条；
  ``GET ?due=1&channel=browser`` 原子认领一条到期提醒（供浏览器通知去重）。
- ``POST`` JSON ``{"time": "+5m", "message": "开会", "snooze": 5}`` 新增提醒，
  也支持直接传 ``remind_time`` 时间戳。
- ``PUT`` / ``PATCH`` JSON ``{"id": "1", "action": "close"|"snooze", "snooze": 5}``
  处理提醒；``{"message": "...", "remind_time": ..., "snooze_min": ...}`` 更新字段；
  ``{"browser_notify": true}`` 切换浏览器通知模式（关闭桌面弹窗）。
- ``DELETE ?id=<id>`` 删除单条；``?done=1`` 清空已完成；``?all=1`` 清空全部。

仅允许本机访问，响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
from typing import Any, Dict, Optional

from duck_utils.server.remind_util import (
    CHANNEL_BROWSER, CHANNEL_DAEMON, DEFAULT_SNOOZE_MIN,
    RemindError, ReminderDao, daemon_running, parse_time, start_daemon,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 web-tools 的 APIResponse 结构）。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


class RemindHandler:
    """提醒业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """提醒数据属于本机个人数据，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise RemindError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise RemindError("请求体不是合法 JSON: %s" % exc)
        if not isinstance(data, dict):
            raise RemindError("请求体必须是 JSON 对象")
        return data

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """列出提醒、查询单条，或认领一条到期提醒。"""
        denied = self._check_client()
        if denied:
            return denied
        dao = ReminderDao()
        query = request.query
        try:
            if query.get("due") == "1":
                channel = query.get("channel") or CHANNEL_BROWSER
                item = dao.claim_due(channel=channel)
                return ok({"item": item.to_dict() if item else None})
            if query.get("id"):
                item = dao.get_by_id(int(query["id"]))
                if item is None:
                    raise RemindError("提醒不存在: %s" % query["id"])
                return ok(item.to_dict())
            status = query.get("status") or "active"
            items = dao.list_all(status)
            return ok({
                "items": [it.to_dict() for it in items],
                "stats": dao.stats(),
                "daemon_running": daemon_running(),
                "browser_notify": dao.get_browser_notify(),
            })
        except (RemindError, ValueError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """新增一条提醒。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            remind_time = data.get("remind_time")
            if remind_time is None:
                remind_time = parse_time(str(data.get("time") or ""))
            item = ReminderDao().add(
                float(remind_time),
                str(data.get("message") or ""),
                data.get("snooze", DEFAULT_SNOOZE_MIN),
            )
            if data.get("start_daemon", True):
                start_daemon()
            return ok(item.to_dict())
        except (RemindError, ValueError, TypeError) as exc:
            return fail(str(exc))

    def do_PUT(self, request: Any) -> Dict[str, Any]:
        """处理或更新提醒，或切换浏览器通知模式。"""
        return self._update(request)

    def do_PATCH(self, request: Any) -> Dict[str, Any]:
        """处理或更新提醒，或切换浏览器通知模式。"""
        return self._update(request)

    def _update(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            dao = ReminderDao()
            if "browser_notify" in data and data.get("id") is None:
                enabled = dao.set_browser_notify(bool(data["browser_notify"]))
                if enabled:
                    start_daemon()
                return ok({"browser_notify": enabled})

            raw_id = data.get("id") or request.query.get("id")
            if raw_id is None or not str(raw_id).strip():
                raise RemindError("缺少提醒 id")
            rid = int(raw_id)
            choice = data.get("action") or data.get("choice")
            if choice in ("close", "snooze"):
                item = dao.resolve(rid, str(choice), data.get("snooze"))
                return ok(item.to_dict())

            changes: Dict[str, Any] = {}
            if "message" in data:
                changes["message"] = data["message"]
            if "remind_time" in data:
                changes["remind_time"] = float(data["remind_time"])
            elif "time" in data:
                changes["remind_time"] = parse_time(data["time"])
            if "snooze_min" in data:
                changes["snooze_min"] = data["snooze_min"]
            elif "snooze" in data:
                changes["snooze_min"] = data["snooze"]
            if "status" in data:
                changes["status"] = data["status"]
            if not changes:
                raise RemindError("没有需要更新的字段")
            if not dao.update(rid, **changes):
                raise RemindError("提醒不存在: #%d" % rid)
            updated = dao.get_by_id(rid)
            return ok(updated.to_dict() if updated else None)
        except (RemindError, ValueError, TypeError) as exc:
            return fail(str(exc))

    def do_DELETE(self, request: Any) -> Dict[str, Any]:
        """删除单条提醒，或按参数清空已完成/全部。"""
        denied = self._check_client()
        if denied:
            return denied
        dao = ReminderDao()
        query = request.query
        try:
            if query.get("all") == "1":
                items = dao.list_all()
                for item in items:
                    dao.remove(item.id)
                return ok({"deleted": len(items)})
            if query.get("done") == "1":
                return ok({"deleted": dao.clear_done()})
            raw_id = query.get("id")
            if not raw_id and request.body:
                raw_id = self._get_json_body(request).get("id")
            if not raw_id:
                raise RemindError("缺少提醒 id 或清空参数")
            rid = int(raw_id)
            if not dao.remove(rid):
                raise RemindError("提醒不存在: #%d" % rid)
            return ok({"deleted": 1, "id": rid})
        except (RemindError, ValueError, TypeError) as exc:
            return fail(str(exc))


app = make_app(RemindHandler, "/api/remind")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
