#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/calendar_api.py —— Duck 日历日程接口（GET/POST/PUT/PATCH/DELETE）。

对外 API 路径 ``/api/calendar``，通过 ``duck_utils.server.calendar_util.CalendarDao``
与 ``duck-calendar`` CLI 共享同一份 SQLite 数据：

- ``GET`` 查询日程：
  ``?id=<id>`` 单条；``?date=YYYY-MM-DD|today`` 某天；
  ``?month=YYYY-MM`` 或 ``?year=YYYY&month=M`` 某月；
  ``?upcoming[=N]`` 从今天起未来 N 条；``?all=1`` 全部；缺省为当月。
- ``POST`` JSON ``{"date": "2026-12-25", "title": "...", "time": "14:30",
  "description": "...", "location": "..."}`` 新增日程。
- ``PUT`` / ``PATCH`` JSON ``{"id": 1, "title": "新标题", ...}`` 更新指定字段。
- ``DELETE ?id=<id>`` 删除单条；``?all=1`` 清空全部。

仅允许本机访问，响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
from typing import Any, Dict, Optional

from duck_utils.server.calendar_util import (
    CalendarDao, CalendarError, CalendarEvent, parse_date, parse_month, today_str,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 web-tools 的 APIResponse 结构）。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


class CalendarHandler:
    """日历业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """日程数据属于本机个人数据，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise CalendarError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise CalendarError("请求体不是合法 JSON: %s" % exc)
        if not isinstance(data, dict):
            raise CalendarError("请求体必须是 JSON 对象")
        return data

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """按 id / 日期 / 月份 / upcoming / all 查询日程。"""
        denied = self._check_client()
        if denied:
            return denied
        dao = CalendarDao()
        query = request.query
        try:
            if query.get("id"):
                ev = dao.get_by_id(int(query["id"]))
                if ev is None:
                    raise CalendarError("日程不存在: %s" % query["id"])
                return ok(ev.to_dict())

            if query.get("date"):
                day = parse_date(query["date"])
                items = dao.list_by_date(day)
                return ok({"date": day, "items": [e.to_dict() for e in items],
                           "today": today_str()})

            if query.get("year"):
                year = int(query["year"])
                month = int(query.get("month") or 1)
                if not 1 <= month <= 12:
                    raise CalendarError("月份必须在 1-12 之间")
            elif query.get("month"):
                year, month = parse_month(query["month"])
            else:
                year, month = parse_month("")

            if query.get("all") == "1":
                items = dao.list_all()
            elif query.get("upcoming") is not None:
                raw_limit = str(query["upcoming"]).strip()
                limit = int(raw_limit) if raw_limit else 10
                items = dao.list_upcoming(today_str(), limit=max(limit, 1))
            else:
                items = dao.list_by_month(year, month)

            return ok({"year": year, "month": month, "today": today_str(),
                       "items": [e.to_dict() for e in items]})
        except (CalendarError, ValueError, TypeError) as exc:
            return fail(str(exc))
        finally:
            dao.close()

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """新增一条日程。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            if not data.get("date"):
                data["date"] = today_str()
            ev = CalendarEvent(
                date=parse_date(str(data["date"])),
                title=str(data.get("title") or ""),
                time=str(data.get("time") or ""),
                description=str(data.get("description") or ""),
                location=str(data.get("location") or ""),
            )
            dao = CalendarDao()
            try:
                added = dao.add(ev)
                return ok(added.to_dict(), message="日程已添加")
            finally:
                dao.close()
        except (CalendarError, ValueError, TypeError) as exc:
            return fail(str(exc))

    def do_PUT(self, request: Any) -> Dict[str, Any]:
        """更新指定日程（PUT 与 PATCH 行为一致）。"""
        return self._update(request)

    def do_PATCH(self, request: Any) -> Dict[str, Any]:
        """更新指定日程。"""
        return self._update(request)

    def _update(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            raw_id = data.get("id") or request.query.get("id")
            if raw_id is None or not str(raw_id).strip():
                raise CalendarError("缺少日程 id")
            eid = int(raw_id)
            allowed = ("date", "time", "title", "description", "location")
            changes: Dict[str, Any] = {}
            for col in allowed:
                if col in data:
                    changes[col] = data[col]
            if "date" in changes:
                changes["date"] = parse_date(str(changes["date"]))
            if not changes:
                raise CalendarError("没有需要更新的字段")
            dao = CalendarDao()
            try:
                if not dao.update(eid, **changes):
                    raise CalendarError("日程不存在: #%d" % eid)
                updated = dao.get_by_id(eid)
                return ok(updated.to_dict() if updated else None, message="日程已更新")
            finally:
                dao.close()
        except (CalendarError, ValueError, TypeError) as exc:
            return fail(str(exc))

    def do_DELETE(self, request: Any) -> Dict[str, Any]:
        """删除单条日程，或按参数清空全部。"""
        denied = self._check_client()
        if denied:
            return denied
        dao = CalendarDao()
        try:
            if request.query.get("all") == "1":
                items = dao.list_all()
                for ev in items:
                    dao.delete(ev.id)
                return ok({"deleted": len(items)})
            raw_id = request.query.get("id")
            if not raw_id and request.body:
                raw_id = self._get_json_body(request).get("id")
            if not raw_id:
                raise CalendarError("缺少日程 id 或清空参数")
            eid = int(raw_id)
            if not dao.delete(eid):
                raise CalendarError("日程不存在: #%d" % eid)
            return ok({"deleted": 1, "id": eid})
        except (CalendarError, ValueError, TypeError) as exc:
            return fail(str(exc))
        finally:
            dao.close()


app = make_app(CalendarHandler, "/api/calendar")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
