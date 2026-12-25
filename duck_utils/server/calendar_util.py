# -*- coding: utf-8 -*-
"""日程数据层：供 ``duck-calendar`` CLI 与 Web WSGI 接口共用（仅依赖标准库 + duck_utils）。

数据统一存放在 ``~/.duck-rush/data/duck-calendar/calendar.db``（由
``duck_utils.os_util.get_command_data_dir`` 决定），可用环境变量
``DUCK_CALENDAR_DB`` 覆盖以方便测试或自定义位置。旧版存放在仓库
``data/calendar/calendar.db`` 的数据会在首次访问时自动复制到新目录，避免丢失。

典型用法::

    from duck_utils.server.calendar_util import CalendarDao, CalendarEvent, parse_date

    dao = CalendarDao()
    ev = dao.add(CalendarEvent(date=parse_date("today"), title="团队周会", time="14:30"))
    dao.update(ev.id, title="周会")
    dao.delete(ev.id)
"""

import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from duck_utils.os_util import get_command_data_dir
from duck_utils.sqlite_util import SqliteTableManager

CALENDAR_COMMAND: str = "duck-calendar"
CALENDAR_DB_ENV: str = "DUCK_CALENDAR_DB"
DATA_FILENAME: str = "calendar.db"
TABLE_NAME: str = "events"

MAX_TITLE_LENGTH: int = 200
MAX_DESCRIPTION_LENGTH: int = 2000
MAX_LOCATION_LENGTH: int = 200
ALLOWED_COLUMNS: Tuple[str, ...] = ("date", "time", "title", "description", "location")

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LEGACY_DB_PATH: str = os.path.join(_REPO_ROOT, "data", "calendar", "calendar.db")


class CalendarError(ValueError):
    """日程输入校验或存储错误。"""


@dataclass
class CalendarEvent:
    """一条日程记录"""
    date: str                       # YYYY-MM-DD
    title: str
    time: str = ""                  # HH:MM, 可空
    description: str = ""
    location: str = ""
    created_time: float = 0.0
    id: int = 0

    @staticmethod
    def from_row(row: Dict[str, Any]) -> "CalendarEvent":
        """由 SqliteTableManager 返回的字段字典构造对象(仅在 DAO 边界使用 dict)"""
        return CalendarEvent(
            id=int(row.get("id", 0)),
            date=row.get("date", ""),
            time=(row.get("time", "") or ""),
            title=(row.get("title", "") or ""),
            description=(row.get("description", "") or ""),
            location=(row.get("location", "") or ""),
            created_time=float(row.get("created_time", 0.0) or 0.0),
        )

    def to_dict(self) -> Dict[str, Any]:
        """转为可直接 JSON 序列化的字典（Web 接口使用）。"""
        return {
            "id": self.id,
            "date": self.date,
            "time": self.time,
            "title": self.title,
            "description": self.description,
            "location": self.location,
            "created_time": self.created_time,
        }


def ensure_calendar_dir() -> str:
    """返回日程数据目录 ``~/.duck-rush/data/duck-calendar``（自动创建）。"""
    return get_command_data_dir(CALENDAR_COMMAND)


def resolve_calendar_path() -> str:
    """返回日程数据库路径，首次使用时从旧仓库位置迁移历史数据。"""
    custom = os.environ.get(CALENDAR_DB_ENV)
    if custom and custom.strip():
        return os.path.abspath(custom.strip())

    target = os.path.join(ensure_calendar_dir(), DATA_FILENAME)
    if not os.path.exists(target) and os.path.isfile(LEGACY_DB_PATH):
        try:
            shutil.copy2(LEGACY_DB_PATH, target)
        except OSError:
            # 复制失败不阻断启动；下一次仍会重试
            pass
    return target


def validate_date(date_str: str) -> str:
    """校验并返回标准 ``YYYY-MM-DD``，非法时抛 CalendarError。"""
    text = str(date_str or "").strip()
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError as exc:
        raise CalendarError("日期格式不正确，应为 YYYY-MM-DD: %r" % date_str) from exc


def validate_time(time_str: str) -> str:
    """校验并返回标准 ``HH:MM``（允许空串），非法时抛 CalendarError。"""
    text = str(time_str or "").strip()
    if not text:
        return ""
    if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", text):
        raise CalendarError("时间格式不正确，应为 HH:MM: %r" % time_str)
    return text


def validate_changes(changes: Dict[str, Any]) -> Dict[str, Any]:
    """校验待写入字段，返回归一化后的字段字典。"""
    result: Dict[str, Any] = {}
    for col, value in changes.items():
        if col not in ALLOWED_COLUMNS:
            raise CalendarError("不允许修改的字段: %s" % col)
        if value is None:
            result[col] = ""
            continue
        text = str(value).strip() if col != "description" else str(value)
        if col == "date":
            result[col] = validate_date(text)
        elif col == "time":
            result[col] = validate_time(text)
        elif col == "title":
            if not text:
                raise CalendarError("日程标题不能为空")
            if len(text) > MAX_TITLE_LENGTH:
                raise CalendarError("日程标题不能超过 %d 个字符" % MAX_TITLE_LENGTH)
            result[col] = text
        elif col == "description":
            if len(text) > MAX_DESCRIPTION_LENGTH:
                raise CalendarError("日程说明不能超过 %d 个字符" % MAX_DESCRIPTION_LENGTH)
            result[col] = text
        elif col == "location":
            if len(text) > MAX_LOCATION_LENGTH:
                raise CalendarError("日程地点不能超过 %d 个字符" % MAX_LOCATION_LENGTH)
            result[col] = text
    return result


class CalendarDao:
    """日程数据的 SQLite 持久化层(DAO)，CLI 与 WSGI 共用。"""

    TABLE = TABLE_NAME

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or resolve_calendar_path()
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        # pkName=None -> 自动创建 id integer primary key autoincrement
        # SqliteTableManager.execute 默认 debug=False(静默, 不打印 SQL), 直接复用即可
        self.manager = SqliteTableManager(self.db_path, self.TABLE)
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        m = self.manager
        m.add_column("date", "text", "")
        m.add_column("time", "text", "")
        m.add_column("title", "text", "")
        m.add_column("description", "text", "")
        m.add_column("location", "text", "")
        m.add_column("created_time", "real", 0.0)
        m.add_index(["date", "time"])

    # ---- 写 ----
    def add(self, ev: CalendarEvent) -> CalendarEvent:
        fields = validate_changes({
            "date": ev.date, "time": ev.time, "title": ev.title,
            "description": ev.description, "location": ev.location,
        })
        if not ev.created_time:
            ev.created_time = time.time()
        sql = ("INSERT INTO %s (date, time, title, description, location, created_time) "
                "VALUES (:date, :time, :title, :description, :location, :created_time)") % self.TABLE
        params = dict(fields)
        params["created_time"] = ev.created_time
        self.manager.execute(sql, parameters=params)
        rows = self.manager.execute("SELECT last_insert_rowid() AS id")
        ev.id = int(rows[0]["id"]) if rows else 0
        return ev

    def update(self, eid: int, **changes: Any) -> bool:
        # 仅允许固定白名单列; 列名来自代码常量(非用户输入), 值全部参数化
        fields = validate_changes(changes)
        if not fields:
            return False
        sets, params = [], {}
        for col in ALLOWED_COLUMNS:
            if col in fields:
                sets.append("%s = :%s" % (col, col))
                params[col] = fields[col]
        params["id"] = int(eid)
        sql = "UPDATE %s SET %s WHERE id = :id" % (self.TABLE, ", ".join(sets))
        self.manager.execute(sql, parameters=params)
        return self.get_by_id(int(eid)) is not None

    def delete(self, eid: int) -> bool:
        if self.get_by_id(int(eid)) is None:
            return False
        self.manager.execute("DELETE FROM %s WHERE id = :id" % self.TABLE,
                             parameters={"id": int(eid)})
        return True

    # ---- 读 ----
    def get_by_id(self, eid: int) -> Optional[CalendarEvent]:
        sql = "SELECT * FROM %s WHERE id = :id" % self.TABLE
        rows = self.manager.execute(sql, parameters={"id": int(eid)})
        return CalendarEvent.from_row(rows[0]) if rows else None

    def list_by_date(self, date_str: str) -> List[CalendarEvent]:
        sql = "SELECT * FROM %s WHERE date = :date ORDER BY time, id" % self.TABLE
        return [CalendarEvent.from_row(r) for r in
                self.manager.execute(sql, parameters={"date": date_str})]

    def list_by_month(self, year: int, month: int) -> List[CalendarEvent]:
        # 通配符 % 作为绑定参数的值传入, 不拼进 SQL 文本
        prefix = "%04d-%02d-" % (year, month)
        sql = "SELECT * FROM %s WHERE date LIKE :pat ORDER BY date, time, id" % self.TABLE
        return [CalendarEvent.from_row(r) for r in
                self.manager.execute(sql, parameters={"pat": prefix + "%"})]

    def list_range(self, start: str, end: str) -> List[CalendarEvent]:
        sql = "SELECT * FROM %s WHERE date >= :start AND date <= :end ORDER BY date, time, id" % self.TABLE
        return [CalendarEvent.from_row(r) for r in
                self.manager.execute(sql, parameters={"start": start, "end": end})]

    def list_upcoming(self, from_date: str, limit: int = 10) -> List[CalendarEvent]:
        sql = "SELECT * FROM %s WHERE date >= :from_date ORDER BY date, time, id LIMIT :lim" % self.TABLE
        return [CalendarEvent.from_row(r) for r in
                self.manager.execute(sql, parameters={"from_date": from_date, "lim": limit})]

    def list_all(self) -> List[CalendarEvent]:
        sql = "SELECT * FROM %s ORDER BY date, time, id" % self.TABLE
        return [CalendarEvent.from_row(r) for r in self.manager.execute(sql)]

    def close(self) -> None:
        self.manager.close()

    def __enter__(self) -> "CalendarDao":
        return self

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        self.close()


def today_str() -> str:
    """返回今天的 ``YYYY-MM-DD``。"""
    return date.today().strftime("%Y-%m-%d")


def parse_date(text: str) -> str:
    """解析为 'YYYY-MM-DD', 失败抛 CalendarError"""
    t = (text or "").strip().lower()
    if t in ("today", "t", "今", "今天"):
        return today_str()
    if t in ("tomorrow", "tmr", "明", "明天"):
        return (date.today() + timedelta(days=1)).strftime("%Y-%m-%d")
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(t, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    # 仅 月-日, 取当前年（显式补年份，避免 Python 3.13+ 的无年份解析弃用警告）
    for sep in ("-", "/"):
        parts = t.split(sep)
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            try:
                return datetime.strptime(
                    "%04d-%02d-%02d" % (date.today().year, int(parts[0]), int(parts[1])),
                    "%Y-%m-%d",
                ).strftime("%Y-%m-%d")
            except ValueError:
                continue
    raise CalendarError("无法解析日期: %r (支持 today / 2026-07-19 / 07-19 等)" % text)


def parse_month(text: str) -> Tuple[int, int]:
    """解析为 (year, month), 空串表示当前月；失败抛 CalendarError。"""
    t = (text or "").strip()
    if not t:
        d = date.today()
        return d.year, d.month
    m = re.match(r"^(\d{4})[-/](\d{1,2})$", t)
    if not m:
        raise CalendarError("无法解析月份: %r (支持 2026-07)" % text)
    year, month = int(m.group(1)), int(m.group(2))
    if not 1 <= month <= 12:
        raise CalendarError("月份必须在 1-12 之间: %r" % text)
    return year, month
