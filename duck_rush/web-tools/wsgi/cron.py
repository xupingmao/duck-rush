#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/cron.py —— 定时任务（cronjob）接口（GET/POST）。

对外 API 路径 ``/api/cron``，通过 ``duck_utils.server.cron_util.CronStore``
与 ``duck-cron`` CLI / 调度守护进程共享同一份任务与执行记录：

- ``GET``（默认 list）：返回 ``{jobs, stats, daemon_running, daemon_pid, now}``；
  ``?view=job&id=<id>`` 获取单个任务；
  ``?view=runs&job_id=&limit=20`` 获取执行记录（倒序）；
  ``?view=run&run_id=<id>`` 获取某次执行的完整输出。
- ``POST`` JSON ``{"action": ...}``：
  - ``add`` + ``schedule`` / ``command`` / ``name`` / ``cwd`` / ``timeout`` / ``enabled``；
  - ``update`` + ``id`` 及待修改字段；
  - ``delete`` + ``id``；``enable`` / ``disable`` + ``id``；
  - ``run`` + ``id`` 后台触发一次手动执行（不阻塞请求，进度见任务 running 与执行记录）；
  - ``clear_runs``（可选 ``job_id``）；
  - ``validate`` + ``schedule`` 校验调度表达式并返回下次执行时间与中文说明；
  - ``start_daemon`` / ``stop_daemon`` 启停调度守护进程。

仅允许本机访问，响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
import time
from typing import Any, Dict, Optional

from duck_utils.server import daemon_util
from duck_utils.server.cron_util import (
    CronError,
    CronStore,
    daemon_pid,
    daemon_running,
    describe_schedule,
    format_timestamp,
    get_daemon_script,
    next_run_at,
    parse_schedule,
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


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_bool(value: Any, default: bool = True) -> bool:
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


class CronHandler:
    """定时任务业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """任务可执行任意命令，属于本机敏感数据，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise CronError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise CronError("请求体不是合法 JSON: %s" % exc)
        if not isinstance(data, dict):
            raise CronError("请求体必须是 JSON 对象")
        return data

    def _base_payload(self, store: CronStore) -> Dict[str, Any]:
        return {
            "stats": store.stats(),
            "daemon_running": daemon_running(),
            "daemon_pid": daemon_pid(),
            "now": time.time(),
        }

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """返回任务列表、单个任务、执行记录或单条执行详情。"""
        denied = self._check_client()
        if denied:
            return denied
        store = CronStore()
        query = request.query
        try:
            view = str(query.get("view") or "list").lower()
            if view == "job":
                job = store.get_job(_to_int(query.get("id"), 0))
                return ok({"job": job.to_dict()})
            if view == "runs":
                job_id_raw = query.get("job_id")
                job_id = _to_int(job_id_raw, 0) if job_id_raw not in (None, "") else None
                limit = max(1, min(_to_int(query.get("limit"), 20), 100))
                return ok({"runs": store.list_runs(limit=limit, job_id=job_id)})
            if view == "run":
                record = store.get_run(_to_int(query.get("run_id"), 0))
                if record is None:
                    raise CronError("执行记录不存在: #%s" % query.get("run_id"))
                return ok({"run": record})
            payload: Dict[str, Any] = {
                "jobs": [job.to_dict() for job in store.list_jobs()],
            }
            payload.update(self._base_payload(store))
            return ok(payload)
        except CronError as exc:
            return fail(str(exc))

    def _action_run(self, store: CronStore, data: Dict[str, Any]) -> Dict[str, Any]:
        """后台触发一次手动执行（独立子进程，不阻塞当前请求）。"""
        job = store.get_job(_to_int(data.get("id"), 0))
        if job.running:
            raise CronError("任务 #%s 正在运行中，请稍后再试" % job.id)
        script = get_daemon_script()
        daemon_util.spawn_detached(script, ["run", str(job.id), "--quiet"], store.log_path)
        return ok({"started": True, "job_id": job.id})

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """新增、修改、删除、启停、执行任务以及启停守护进程。"""
        denied = self._check_client()
        if denied:
            return denied
        store = CronStore()
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "").strip().lower()
            if action == "add":
                job = store.add_job(
                    schedule=str(data.get("schedule") or ""),
                    command=str(data.get("command") or ""),
                    name=data.get("name") or "",
                    cwd=data.get("cwd") or "",
                    timeout=data.get("timeout"),
                    enabled=_to_bool(data.get("enabled"), True),
                )
                return ok({"job": job.to_dict()})
            if action == "update":
                job = store.update_job(
                    _to_int(data.get("id"), 0),
                    name=data.get("name") if "name" in data else None,
                    schedule=data.get("schedule") if "schedule" in data else None,
                    command=data.get("command") if "command" in data else None,
                    cwd=data.get("cwd") if "cwd" in data else None,
                    timeout=data.get("timeout") if "timeout" in data else None,
                    enabled=_to_bool(data.get("enabled"), True) if "enabled" in data else None,
                )
                return ok({"job": job.to_dict()})
            if action == "delete":
                job_id = _to_int(data.get("id"), 0)
                if not store.remove_job(job_id):
                    raise CronError("任务不存在: #%s" % job_id)
                return ok({"deleted": 1})
            if action in ("enable", "disable"):
                job = store.update_job(_to_int(data.get("id"), 0), enabled=(action == "enable"))
                return ok({"job": job.to_dict()})
            if action == "run":
                return self._action_run(store, data)
            if action == "clear_runs":
                job_id_raw = data.get("job_id")
                filter_job_id: Optional[int] = (
                    _to_int(job_id_raw, 0) if job_id_raw not in (None, "") else None)
                removed = store.clear_runs(job_id=filter_job_id)
                return ok({"removed": removed})
            if action == "validate":
                schedule = " ".join(str(data.get("schedule") or "").split())
                try:
                    parse_schedule(schedule)
                    next_ts = next_run_at(schedule, time.time())
                    return ok({
                        "valid": True,
                        "schedule": schedule,
                        "text": describe_schedule(schedule),
                        "next_run_at": next_ts,
                        "next_run_text": format_timestamp(next_ts),
                    })
                except CronError as exc:
                    return ok({"valid": False, "schedule": schedule, "message": str(exc)})
            if action == "start_daemon":
                started = start_daemon()
                time.sleep(0.1)
                return ok({"started": started, "daemon_running": daemon_running()})
            if action == "stop_daemon":
                stopped = stop_daemon()
                return ok({"stopped": stopped, "daemon_running": daemon_running()})
            raise CronError("未知操作: %s" % action)
        except CronError as exc:
            return fail(str(exc))


app = make_app(CronHandler, "/api/cron")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
