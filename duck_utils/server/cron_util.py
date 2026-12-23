# -*- coding: utf-8 -*-
"""定时任务（cronjob）数据层：供 ``duck-cron`` CLI / 调度守护进程与 WSGI 接口共用（仅标准库）。

数据存放于 ``~/.duck-rush/data/duck-cron/``（由 ``get_command_data_dir`` 决定）：

- ``jobs.json``   —— 任务定义与运行状态（带文件锁，CLI / Web / 守护进程并发安全）
- ``runs.jsonl``  —— 最近执行记录（stdout/stderr 截断保存，最多保留 ``MAX_RUNS`` 条）
- ``daemon.pid`` / ``daemon.log`` —— 调度守护进程状态与日志

可用环境变量 ``DUCK_CRON_FILE`` 覆盖 ``jobs.json`` 路径（运行记录/日志随之落在同目录）。

调度表达式支持两种形式：

- 标准 5 段 cron：``分 时 日 月 周``，支持 ``*``、列表 ``a,b``、区间 ``a-b``、步长 ``*/n`` / ``a-b/n``、
  月/周英文缩写（``jan``、``mon``），以及 ``@hourly`` / ``@daily`` / ``@weekly`` / ``@monthly`` / ``@yearly``；
- 间隔形式：``@every 30s`` / ``@every 5m`` / ``@every 2h``。

典型用法::

    from duck_utils.server.cron_util import CronStore, next_run_at

    store = CronStore()
    job = store.add_job("*/10 * * * *", "echo hello", name="打招呼")
    print(next_run_at(job.schedule, time.time()))
"""

import copy
import json
import locale
import os
import subprocess
import tempfile
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from duck_utils.os_util import get_command_data_dir, is_windows
from duck_utils.server import daemon_util

CRON_COMMAND: str = "duck-cron"
CRON_FILE_ENV: str = "DUCK_CRON_FILE"
JOBS_FILENAME: str = "jobs.json"
RUNS_FILENAME: str = "runs.jsonl"
STORAGE_VERSION: int = 1

DEFAULT_TIMEOUT: float = 300.0
MIN_TIMEOUT: float = 1.0
MAX_TIMEOUT: float = 86400.0
MAX_NAME_LENGTH: int = 80
MAX_COMMAND_LENGTH: int = 4000
MAX_RUNS: int = 500
MAX_OUTPUT_CHARS: int = 4000
LOCK_TIMEOUT: float = 5.0
MAX_PARALLEL: int = 4
DAEMON_POLL_INTERVAL: float = 0.5

STATUS_NEVER: str = "never"
STATUS_SUCCESS: str = "success"
STATUS_FAILED: str = "failed"
STATUS_TIMEOUT: str = "timeout"
STATUS_ERROR: str = "error"
RUN_STATUSES: Tuple[str, ...] = (STATUS_SUCCESS, STATUS_FAILED, STATUS_TIMEOUT, STATUS_ERROR)

MONTH_ALIASES: Dict[str, str] = {
    "jan": "1", "feb": "2", "mar": "3", "apr": "4", "may": "5", "jun": "6",
    "jul": "7", "aug": "8", "sep": "9", "oct": "10", "nov": "11", "dec": "12",
}
WEEKDAY_ALIASES: Dict[str, str] = {
    "sun": "0", "mon": "1", "tue": "2", "wed": "3", "thu": "4", "fri": "5", "sat": "6",
}
WEEKDAY_NAMES: List[str] = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]
MACROS: Dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}
DURATION_UNITS: Dict[str, float] = {
    "s": 1, "sec": 1, "秒": 1,
    "m": 60, "min": 60, "分": 60, "分钟": 60,
    "h": 3600, "hour": 3600, "小时": 3600, "时": 3600,
    "d": 86400, "day": 86400, "天": 86400,
}


class CronError(ValueError):
    """定时任务输入校验或存储错误。"""


def format_timestamp(ts: Optional[float]) -> str:
    """时间戳转本地时间字符串，0/None 显示为 '-'。"""
    if not ts:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))


# ---------------------------------------------------------------------------
# 调度表达式解析
# ---------------------------------------------------------------------------
@dataclass
class CronSchedule:
    """解析后的调度表达式。kind 为 ``cron`` 或 ``every``。"""

    raw: str
    kind: str
    minutes: Set[int] = field(default_factory=set)
    hours: Set[int] = field(default_factory=set)
    days: Set[int] = field(default_factory=set)
    months: Set[int] = field(default_factory=set)
    weekdays: Set[int] = field(default_factory=set)
    day_any: bool = False
    weekday_any: bool = False
    interval: float = 0.0


def normalize_schedule_text(schedule: Any) -> str:
    """折叠多余空白，去掉首尾空白。"""
    return " ".join(str(schedule or "").strip().split())


def _replace_aliases(expr: str, aliases: Dict[str, str]) -> str:
    text = expr
    for name, value in aliases.items():
        text = text.replace(name, value)
    return text


def parse_duration(text: str) -> float:
    """解析间隔时长，如 ``30s`` / ``5m`` / ``2h`` / ``1d`` / ``10分钟``，返回秒。"""
    raw = str(text or "").strip().lower()
    number = ""
    unit = ""
    for ch in raw:
        if ch.isdigit() or ch == ".":
            number += ch
        else:
            unit += ch
    unit = unit.strip()
    if not number or unit not in DURATION_UNITS:
        raise CronError("无法解析间隔时长: %r（示例: 30s / 5m / 2h / 1d）" % text)
    try:
        value = float(number) * DURATION_UNITS[unit]
    except ValueError:
        raise CronError("无法解析间隔时长: %r" % text)
    if value < 1:
        raise CronError("间隔不能小于 1 秒")
    if value > 366 * 86400:
        raise CronError("间隔不能超过 366 天")
    return value


def _parse_field(
    raw: str,
    low: int,
    high: int,
    label: str,
    aliases: Optional[Dict[str, str]] = None,
    allow_seven: bool = False,
) -> Set[int]:
    """解析单个 cron 字段为取值集合。"""
    text = str(raw or "").strip().lower()
    if aliases:
        text = _replace_aliases(text, aliases)
    if not text:
        raise CronError("%s字段为空" % label)
    values: Set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise CronError("%s字段格式错误: %r" % (label, raw))
        step = 1
        base = part
        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2 or not pieces[1].isdigit():
                raise CronError("%s字段步长格式错误: %r" % (label, raw))
            base = pieces[0].strip()
            step = int(pieces[1])
            if step <= 0:
                raise CronError("%s字段步长必须大于 0: %r" % (label, raw))
        if base == "*":
            start, end = low, high
        elif "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2 or not bounds[0].isdigit() or not bounds[1].isdigit():
                raise CronError("%s字段区间格式错误: %r" % (label, raw))
            start, end = int(bounds[0]), int(bounds[1])
        elif base.isdigit():
            start = int(base)
            end = high if step > 1 else start
        else:
            raise CronError("无法解析%s字段: %r" % (label, raw))
        if start < low or end > high or start > end:
            raise CronError("%s字段超出范围 %d-%d: %r" % (label, low, high, raw))
        values.update(range(start, end + 1, step))
    if allow_seven and 7 in values:
        values.discard(7)
        values.add(0)
    if not values:
        raise CronError("%s字段没有有效取值: %r" % (label, raw))
    return values


def parse_schedule(schedule: str) -> CronSchedule:
    """解析调度表达式，非法时抛出 CronError。"""
    raw = normalize_schedule_text(schedule)
    if not raw:
        raise CronError("调度表达式不能为空")
    lowered = raw.lower()
    if lowered.startswith("@every ") or lowered.startswith("every "):
        rest = raw[7:] if lowered.startswith("@every ") else raw[6:]
        interval = parse_duration(rest)
        return CronSchedule(raw=raw, kind="every", interval=interval)
    if lowered.startswith("@"):
        expanded = MACROS.get(lowered)
        if expanded is None:
            raise CronError("不支持的调度宏: %s（支持 @hourly/@daily/@weekly/@monthly/@yearly/@every）" % raw)
        raw = expanded
    fields = raw.split(" ")
    if len(fields) != 5:
        raise CronError("cron 表达式需要 5 个字段（分 时 日 月 周），如 '*/5 * * * *'，或使用 @every 5m")
    minutes = _parse_field(fields[0], 0, 59, "分钟")
    hours = _parse_field(fields[1], 0, 23, "小时")
    days = _parse_field(fields[2], 1, 31, "日期")
    months = _parse_field(fields[3], 1, 12, "月份", MONTH_ALIASES)
    weekdays = _parse_field(fields[4], 0, 7, "星期", WEEKDAY_ALIASES, allow_seven=True)
    return CronSchedule(
        raw=raw,
        kind="cron",
        minutes=minutes,
        hours=hours,
        days=days,
        months=months,
        weekdays=weekdays,
        day_any=fields[2].strip() == "*",
        weekday_any=fields[4].strip() == "*",
    )


def describe_schedule(schedule: str) -> str:
    """把调度表达式翻译为易读中文说明；无法解析时返回原字符串。"""
    try:
        sch = parse_schedule(schedule)
    except CronError:
        return str(schedule or "")
    if sch.kind == "every":
        interval = sch.interval
        if interval >= 86400 and interval % 86400 == 0:
            return "每 %d 天" % int(interval // 86400)
        if interval >= 3600 and interval % 3600 == 0:
            return "每 %d 小时" % int(interval // 3600)
        if interval >= 60 and interval % 60 == 0:
            return "每 %d 分钟" % int(interval // 60)
        return "每 %g 秒" % interval
    fields = sch.raw.split(" ")
    if len(fields) != 5:
        return sch.raw
    minute, hour, dom, mon, dow = fields
    if minute == "*" and hour == "*" and dom == "*" and mon == "*" and dow == "*":
        return "每分钟"
    if minute.startswith("*/") and minute[2:].isdigit() and hour == "*" and dom == "*" and mon == "*" and dow == "*":
        return "每 %s 分钟" % minute[2:]
    if minute.isdigit() and hour.startswith("*/") and hour[2:].isdigit() and dom == "*" and mon == "*" and dow == "*":
        return "每 %s 小时（第 %s 分）" % (hour[2:], minute)
    if minute.isdigit() and hour.isdigit():
        hm = "%02d:%02d" % (int(hour), int(minute))
        if dom == "*" and mon == "*" and dow == "*":
            return "每天 " + hm
        if dom == "*" and mon == "*" and dow.isdigit():
            return "每%s %s" % (WEEKDAY_NAMES[int(dow) % 7], hm)
        if dom.isdigit() and mon == "*" and dow == "*":
            return "每月 %s 日 %s" % (dom, hm)
        if dom.isdigit() and mon.isdigit() and dow == "*":
            return "每年 %s 月 %s 日 %s" % (mon, dom, hm)
    return "自定义（%s）" % sch.raw


def next_run_at(schedule: str, after_ts: float) -> float:
    """计算严格晚于 ``after_ts`` 的下一次执行时间戳（本地时区）。"""
    sch = parse_schedule(schedule)
    if sch.kind == "every":
        return float(after_ts) + sch.interval
    base = datetime.fromtimestamp(float(after_ts)).replace(second=0, microsecond=0) + timedelta(minutes=1)
    start_date = base.date()
    sorted_hours = sorted(sch.hours)
    sorted_minutes = sorted(sch.minutes)
    for day_offset in range(0, 367):
        current_date = start_date + timedelta(days=day_offset)
        if current_date.month not in sch.months:
            continue
        dom_ok = current_date.day in sch.days
        cron_weekday = (current_date.weekday() + 1) % 7  # Python: 周一=0；cron: 周日=0
        weekday_ok = cron_weekday in sch.weekdays
        if sch.day_any and sch.weekday_any:
            day_ok = True
        elif sch.day_any:
            day_ok = weekday_ok
        elif sch.weekday_any:
            day_ok = dom_ok
        else:
            # Vixie cron 语义：日和星期都限定时，任一命中即可
            day_ok = dom_ok or weekday_ok
        if not day_ok:
            continue
        for hour in sorted_hours:
            for minute in sorted_minutes:
                candidate = datetime(
                    current_date.year, current_date.month, current_date.day, hour, minute)
                if candidate >= base:
                    return candidate.timestamp()
    raise CronError("无法计算下次执行时间，调度表达式可能永远不会命中: %s" % schedule)


# ---------------------------------------------------------------------------
# 任务与执行记录
# ---------------------------------------------------------------------------
@dataclass
class Job:
    """一条定时任务定义及其最近运行状态。"""

    id: int = 0
    name: str = ""
    schedule: str = ""
    command: str = ""
    cwd: str = ""
    timeout: float = DEFAULT_TIMEOUT
    enabled: bool = True
    created_at: float = 0.0
    updated_at: float = 0.0
    next_run_at: float = 0.0
    last_run_at: float = 0.0
    last_status: str = STATUS_NEVER
    last_exit_code: Optional[int] = None
    last_duration: float = 0.0
    run_count: int = 0
    fail_count: int = 0
    running: bool = False
    running_since: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "schedule": self.schedule,
            "schedule_text": describe_schedule(self.schedule),
            "command": self.command,
            "cwd": self.cwd,
            "timeout": self.timeout,
            "enabled": self.enabled,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "next_run_at": self.next_run_at,
            "next_run_text": format_timestamp(self.next_run_at),
            "last_run_at": self.last_run_at,
            "last_run_text": format_timestamp(self.last_run_at),
            "last_status": self.last_status,
            "last_exit_code": self.last_exit_code,
            "last_duration": self.last_duration,
            "run_count": self.run_count,
            "fail_count": self.fail_count,
            "running": self.running,
            "running_since": self.running_since,
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "Job":
        def as_float(key: str, default: float) -> float:
            try:
                return float(data.get(key, default) or 0.0)
            except (TypeError, ValueError):
                return default

        def as_int(key: str, default: int) -> int:
            try:
                return int(data.get(key, default) or 0)
            except (TypeError, ValueError):
                return default

        exit_code = data.get("last_exit_code")
        try:
            parsed_exit: Optional[int] = int(exit_code) if exit_code is not None else None
        except (TypeError, ValueError):
            parsed_exit = None
        timeout_val = as_float("timeout", DEFAULT_TIMEOUT)
        if timeout_val <= 0:
            timeout_val = DEFAULT_TIMEOUT
        return Job(
            id=as_int("id", 0),
            name=str(data.get("name", "")),
            schedule=str(data.get("schedule", "")),
            command=str(data.get("command", "")),
            cwd=str(data.get("cwd", "") or ""),
            timeout=timeout_val,
            enabled=bool(data.get("enabled", True)),
            created_at=as_float("created_at", 0.0),
            updated_at=as_float("updated_at", 0.0),
            next_run_at=as_float("next_run_at", 0.0),
            last_run_at=as_float("last_run_at", 0.0),
            last_status=str(data.get("last_status", STATUS_NEVER)),
            last_exit_code=parsed_exit,
            last_duration=as_float("last_duration", 0.0),
            run_count=as_int("run_count", 0),
            fail_count=as_int("fail_count", 0),
            running=bool(data.get("running", False)),
            running_since=as_float("running_since", 0.0),
        )


@dataclass
class RunResult:
    """一次命令执行的结果。"""

    status: str
    exit_code: Optional[int]
    stdout: str
    stderr: str
    started_at: float
    finished_at: float
    duration: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration": round(self.duration, 3),
        }


def _decode_output(data: Optional[bytes]) -> str:
    """解码子进程输出：优先系统首选编码（Windows 控制台多为 GBK），再尝试 UTF-8。"""
    if not data:
        return ""
    encodings: List[str] = []
    try:
        preferred = locale.getpreferredencoding(False)
        if preferred:
            encodings.append(preferred)
    except LookupError:
        pass
    encodings.append("utf-8")
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _truncate_output(text: str) -> str:
    """过长输出只保留末尾部分，避免撑爆执行记录。"""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    omitted = len(text) - MAX_OUTPUT_CHARS
    return "…（已省略前 %d 个字符）\n%s" % (omitted, text[-MAX_OUTPUT_CHARS:])


def _terminate_process_tree(proc: "subprocess.Popen[bytes]") -> None:
    """强制结束子进程及其派生的整棵进程树（超时终止用）。

    只 kill shell 本身时，shell 派生的子进程仍持有输出管道，会让等待方一直卡到
    子进程自然结束，因此 Windows 用 ``taskkill /T``、类 Unix 用进程组信号。
    """
    if is_windows():
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=0x08000000, timeout=10, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        import signal
        killpg = getattr(os, "killpg", None)
        getpgid = getattr(os, "getpgid", None)
        sigkill = getattr(signal, "SIGKILL", None)
        try:
            if killpg is not None and getpgid is not None and sigkill is not None:
                killpg(getpgid(proc.pid), sigkill)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def execute_command(
    command: str,
    cwd: str = "",
    timeout: float = DEFAULT_TIMEOUT,
) -> RunResult:
    """用系统 shell 执行命令并收集输出（超时终止整棵进程树），不抛异常。"""
    started = time.time()
    workdir = os.path.expanduser(cwd) if cwd else os.path.expanduser("~")
    if not os.path.isdir(workdir):
        finished = time.time()
        return RunResult(
            status=STATUS_ERROR, exit_code=None, stdout="",
            stderr="工作目录不存在: %s" % workdir,
            started_at=started, finished_at=finished, duration=finished - started,
        )
    kwargs: Dict[str, Any] = {}
    if is_windows():
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW：后台执行不弹控制台
    else:
        kwargs["start_new_session"] = True  # 独立进程组，超时可整组结束
    timeout_val: Optional[float] = timeout if timeout and timeout > 0 else None
    try:
        proc = subprocess.Popen(
            command, shell=True, cwd=workdir,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            **kwargs,
        )
    except OSError as exc:
        finished = time.time()
        return RunResult(
            status=STATUS_ERROR, exit_code=None, stdout="", stderr=_truncate_output(str(exc)),
            started_at=started, finished_at=finished, duration=finished - started,
        )

    timed_out = False
    out_bytes: bytes = b""
    err_bytes: bytes = b""
    try:
        out_bytes, err_bytes = proc.communicate(timeout=timeout_val)
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate_process_tree(proc)
        try:
            out_bytes, err_bytes = proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            # 极端情况下管道仍被继承占用：放弃收集剩余输出，避免无限等待
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass

    finished = time.time()
    stdout = _decode_output(out_bytes)
    stderr = _decode_output(err_bytes)
    if timed_out:
        note = "\n[执行超时：超过 %g 秒，进程已被终止]" % (timeout_val or 0)
        return RunResult(
            status=STATUS_TIMEOUT, exit_code=None,
            stdout=_truncate_output(stdout), stderr=_truncate_output(stderr + note),
            started_at=started, finished_at=finished, duration=finished - started,
        )
    status = STATUS_SUCCESS if proc.returncode == 0 else STATUS_FAILED
    return RunResult(
        status=status, exit_code=proc.returncode,
        stdout=_truncate_output(stdout), stderr=_truncate_output(stderr),
        started_at=started, finished_at=finished, duration=finished - started,
    )


def _error_result(exc: BaseException) -> RunResult:
    now = time.time()
    return RunResult(
        status=STATUS_ERROR, exit_code=None, stdout="",
        stderr=_truncate_output(str(exc)), started_at=now, finished_at=now, duration=0.0,
    )


# ---------------------------------------------------------------------------
# 校验辅助
# ---------------------------------------------------------------------------
def normalize_command(raw: Any) -> str:
    command = str(raw or "").strip()
    if not command:
        raise CronError("命令不能为空")
    if len(command) > MAX_COMMAND_LENGTH:
        raise CronError("命令不能超过 %d 个字符" % MAX_COMMAND_LENGTH)
    return command


def normalize_name(raw: Any, command: str) -> str:
    name = str(raw or "").strip()
    if not name:
        first_line = command.strip().splitlines()[0] if command.strip() else ""
        name = first_line[:40] or "未命名任务"
    if len(name) > MAX_NAME_LENGTH:
        raise CronError("任务名称不能超过 %d 个字符" % MAX_NAME_LENGTH)
    return name


def normalize_cwd(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    path = os.path.abspath(os.path.expanduser(text))
    if not os.path.isdir(path):
        raise CronError("工作目录不存在: %s" % path)
    return path


def normalize_timeout(raw: Any) -> float:
    if raw is None or raw == "":
        return DEFAULT_TIMEOUT
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise CronError("超时时间必须是数字（秒）")
    if value < MIN_TIMEOUT or value > MAX_TIMEOUT:
        raise CronError("超时时间必须在 %g ~ %g 秒之间" % (MIN_TIMEOUT, MAX_TIMEOUT))
    return value


# ---------------------------------------------------------------------------
# 存储
# ---------------------------------------------------------------------------
def resolve_cron_path(path: Optional[str] = None) -> str:
    """任务文件路径优先级：参数 > 环境变量 DUCK_CRON_FILE > 命令专属数据目录。"""
    chosen = path or os.environ.get(CRON_FILE_ENV, "").strip()
    if chosen:
        return os.path.abspath(os.path.expanduser(chosen))
    return os.path.join(get_command_data_dir(CRON_COMMAND), JOBS_FILENAME)


class CronStore:
    """定时任务持久化仓库；所有读写都在跨平台文件锁内完成，多进程共享安全。"""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = resolve_cron_path(path)
        self.data_dir = os.path.dirname(self.path)
        self.lock_path = self.path + ".lock"
        self.runs_path = os.path.join(self.data_dir, RUNS_FILENAME)
        self.pid_path = os.path.join(self.data_dir, "daemon.pid")
        self.log_path = os.path.join(self.data_dir, "daemon.log")
        if self.data_dir:
            os.makedirs(self.data_dir, exist_ok=True)

    # -- 底层读写（调用方须持有文件锁） --
    def _empty_state(self) -> Dict[str, Any]:
        return {"version": STORAGE_VERSION, "next_id": 1, "next_run_id": 1, "jobs": []}

    def _load_state(self) -> Dict[str, Any]:
        if not os.path.isfile(self.path):
            return self._empty_state()
        try:
            with open(self.path, "r", encoding="utf-8") as fp:
                raw = json.load(fp)
        except (OSError, ValueError):
            return self._empty_state()
        if not isinstance(raw, dict):
            return self._empty_state()
        state = self._empty_state()
        for key in ("version", "next_id", "next_run_id"):
            try:
                value = int(raw.get(key, state[key]))
                state[key] = max(1, value)
            except (TypeError, ValueError):
                pass
        jobs: List[Job] = []
        raw_jobs = raw.get("jobs")
        if isinstance(raw_jobs, list):
            for item in raw_jobs:
                if isinstance(item, dict):
                    try:
                        jobs.append(Job.from_dict(item))
                    except (TypeError, ValueError):
                        continue
        state["jobs"] = jobs
        max_id = max((job.id for job in jobs), default=0)
        state["next_id"] = max(int(state["next_id"]), max_id + 1)
        return state

    def _save_state(self, state: Dict[str, Any]) -> None:
        payload = {
            "version": STORAGE_VERSION,
            "next_id": state["next_id"],
            "next_run_id": state["next_run_id"],
            "jobs": [job.to_dict() for job in state["jobs"]],
        }
        # to_dict 里的展示字段对读取无影响，from_dict 只取已知字段
        fd, tmp_path = tempfile.mkstemp(prefix=".cron-jobs-", suffix=".tmp", dir=self.data_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                json.dump(payload, fp, ensure_ascii=False, indent=2)
                fp.write("\n")
            os.replace(tmp_path, self.path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def _read_runs(self) -> List[Dict[str, Any]]:
        if not os.path.isfile(self.runs_path):
            return []
        records: List[Dict[str, Any]] = []
        try:
            with open(self.runs_path, "r", encoding="utf-8") as fp:
                for line in fp:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(record, dict):
                        records.append(record)
        except OSError:
            return records
        return records

    def _write_runs(self, records: List[Dict[str, Any]]) -> None:
        fd, tmp_path = tempfile.mkstemp(prefix=".cron-runs-", suffix=".tmp", dir=self.data_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                for record in records:
                    fp.write(json.dumps(record, ensure_ascii=False) + "\n")
            os.replace(tmp_path, self.runs_path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def _append_run_locked(self, record: Dict[str, Any]) -> None:
        records = self._read_runs()
        records.append(record)
        if len(records) > MAX_RUNS:
            records = records[-MAX_RUNS:]
        self._write_runs(records)

    def _locked(self, action: Callable[[Dict[str, Any]], Any], write: bool = True) -> Any:
        try:
            with daemon_util.file_lock(self.lock_path, timeout=LOCK_TIMEOUT):
                state = self._load_state()
                result = action(state)
                if write:
                    self._save_state(state)
                return result
        except TimeoutError as exc:
            raise CronError(str(exc))

    @staticmethod
    def _find(state: Dict[str, Any], job_id: int) -> Job:
        for job in state["jobs"]:
            if job.id == int(job_id):
                return job
        raise CronError("任务不存在: #%s" % job_id)

    # -- 任务 CRUD --
    def list_jobs(self) -> List[Job]:
        jobs: List[Job] = self._locked(lambda state: list(state["jobs"]), write=False)
        return jobs

    def get_job(self, job_id: int) -> Job:
        job: Job = self._locked(lambda state: copy.deepcopy(self._find(state, job_id)), write=False)
        return job

    def add_job(
        self,
        schedule: str,
        command: str,
        name: str = "",
        cwd: str = "",
        timeout: Any = None,
        enabled: bool = True,
    ) -> Job:
        schedule_norm = normalize_schedule_text(schedule)
        parse_schedule(schedule_norm)
        clean_command = normalize_command(command)
        clean_name = normalize_name(name, clean_command)
        clean_cwd = normalize_cwd(cwd)
        clean_timeout = normalize_timeout(timeout)
        now = time.time()

        def action(state: Dict[str, Any]) -> Job:
            job = Job(
                id=int(state["next_id"]),
                name=clean_name,
                schedule=schedule_norm,
                command=clean_command,
                cwd=clean_cwd,
                timeout=clean_timeout,
                enabled=bool(enabled),
                created_at=now,
                updated_at=now,
                next_run_at=next_run_at(schedule_norm, now) if enabled else 0.0,
                last_status=STATUS_NEVER,
            )
            state["next_id"] = job.id + 1
            state["jobs"].append(job)
            return copy.deepcopy(job)

        job_result: Job = self._locked(action)
        return job_result

    def update_job(
        self,
        job_id: int,
        *,
        name: Optional[str] = None,
        schedule: Optional[str] = None,
        command: Optional[str] = None,
        cwd: Optional[str] = None,
        timeout: Optional[Any] = None,
        enabled: Optional[bool] = None,
    ) -> Job:
        def action(state: Dict[str, Any]) -> Job:
            job = self._find(state, job_id)
            now = time.time()
            schedule_changed = False
            if schedule is not None:
                job.schedule = normalize_schedule_text(schedule)
                parse_schedule(job.schedule)
                schedule_changed = True
            if command is not None:
                job.command = normalize_command(command)
            if name is not None:
                job.name = normalize_name(name, job.command)
            elif command is not None and not job.name:
                job.name = normalize_name("", job.command)
            if cwd is not None:
                job.cwd = normalize_cwd(cwd)
            if timeout is not None:
                job.timeout = normalize_timeout(timeout)
            enable_changed = False
            if enabled is not None:
                job.enabled = bool(enabled)
                enable_changed = True
            if job.enabled:
                if schedule_changed or enable_changed or job.next_run_at <= 0:
                    job.next_run_at = next_run_at(job.schedule, now)
            else:
                job.next_run_at = 0.0
            job.updated_at = now
            return copy.deepcopy(job)

        job_result: Job = self._locked(action)
        return job_result

    def remove_job(self, job_id: int) -> bool:
        def action(state: Dict[str, Any]) -> bool:
            before = len(state["jobs"])
            state["jobs"] = [job for job in state["jobs"] if job.id != int(job_id)]
            return len(state["jobs"]) < before

        removed: bool = self._locked(action)
        return removed

    def clear_jobs(self) -> int:
        def action(state: Dict[str, Any]) -> int:
            count = len(state["jobs"])
            state["jobs"] = []
            return count

        deleted: int = self._locked(action)
        return deleted

    def reset_running(self) -> int:
        """清理残留的运行标记（守护进程启动时调用）。"""
        def action(state: Dict[str, Any]) -> int:
            count = 0
            for job in state["jobs"]:
                if job.running:
                    job.running = False
                    job.running_since = 0.0
                    count += 1
            return count

        cleared: int = self._locked(action)
        return cleared

    # -- 调度 --
    def claim_due_jobs(self, now: Optional[float] = None) -> List[Job]:
        """认领所有到期且启用的任务：标记 running 并推进 next_run_at。"""
        ts = time.time() if now is None else float(now)

        def action(state: Dict[str, Any]) -> List[Job]:
            claimed: List[Job] = []
            for job in state["jobs"]:
                if not job.enabled or job.running or job.next_run_at <= 0:
                    continue
                if job.next_run_at <= ts:
                    job.running = True
                    job.running_since = ts
                    job.next_run_at = next_run_at(job.schedule, ts)
                    claimed.append(copy.deepcopy(job))
            return claimed

        jobs: List[Job] = self._locked(action)
        return jobs

    def begin_manual_run(self, job_id: int, now: Optional[float] = None) -> Job:
        """手动执行前占位：标记 running，避免与调度器重复执行。"""
        ts = time.time() if now is None else float(now)

        def action(state: Dict[str, Any]) -> Job:
            job = self._find(state, job_id)
            if job.running:
                raise CronError("任务 #%s 正在运行中，请稍后再试" % job_id)
            job.running = True
            job.running_since = ts
            job.updated_at = ts
            return replace(job)

        job_snapshot: Job = self._locked(action)
        return job_snapshot

    def finish_run(
        self,
        job_id: int,
        result: RunResult,
        trigger: str = "schedule",
        advance_next: bool = True,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """记录一次执行结果：更新任务状态并追加执行记录。"""
        ts = time.time() if now is None else float(now)

        def action(state: Dict[str, Any]) -> Dict[str, Any]:
            job = self._find(state, job_id)
            job.running = False
            job.running_since = 0.0
            job.last_run_at = result.started_at or ts
            job.last_status = result.status
            job.last_exit_code = result.exit_code
            job.last_duration = round(result.duration, 3)
            job.run_count += 1
            if result.status != STATUS_SUCCESS:
                job.fail_count += 1
            job.updated_at = ts
            if not job.enabled:
                job.next_run_at = 0.0
            elif advance_next and (job.next_run_at <= ts or job.next_run_at <= 0):
                job.next_run_at = next_run_at(job.schedule, ts)
            record: Dict[str, Any] = {
                "id": int(state["next_run_id"]),
                "job_id": job.id,
                "job_name": job.name,
                "command": job.command,
                "trigger": trigger,
                "status": result.status,
                "exit_code": result.exit_code,
                "started_at": result.started_at,
                "finished_at": result.finished_at,
                "duration": round(result.duration, 3),
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
            state["next_run_id"] = record["id"] + 1
            self._append_run_locked(record)
            return record

        record: Dict[str, Any] = self._locked(action)
        return record

    # -- 执行记录 --
    def list_runs(self, limit: int = 20, job_id: Optional[int] = None) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        records: List[Dict[str, Any]] = self._locked(lambda state: self._read_runs(), write=False)
        if job_id is not None:
            records = [r for r in records if int(r.get("job_id", 0) or 0) == int(job_id)]
        return list(reversed(records[-limit:]))

    def get_run(self, run_id: int) -> Optional[Dict[str, Any]]:
        records: List[Dict[str, Any]] = self._locked(lambda state: self._read_runs(), write=False)
        for record in reversed(records):
            if int(record.get("id", 0) or 0) == int(run_id):
                return record
        return None

    def clear_runs(self, job_id: Optional[int] = None) -> int:
        def action(state: Dict[str, Any]) -> int:
            records = self._read_runs()
            if job_id is None:
                removed = len(records)
                self._write_runs([])
                return removed
            kept = [r for r in records if int(r.get("job_id", 0) or 0) != int(job_id)]
            removed = len(records) - len(kept)
            self._write_runs(kept)
            return removed

        count: int = self._locked(action, write=False)
        return count

    def stats(self) -> Dict[str, Any]:
        jobs = self.list_jobs()
        return {
            "total": len(jobs),
            "enabled": sum(1 for job in jobs if job.enabled),
            "disabled": sum(1 for job in jobs if not job.enabled),
            "running": sum(1 for job in jobs if job.running),
            "never_run": sum(1 for job in jobs if job.last_status == STATUS_NEVER),
            "failed": sum(1 for job in jobs if job.last_status in (STATUS_FAILED, STATUS_TIMEOUT, STATUS_ERROR)),
        }


# ---------------------------------------------------------------------------
# 手动/调度执行
# ---------------------------------------------------------------------------
def run_job_now(store: CronStore, job_id: int, trigger: str = "manual") -> Dict[str, Any]:
    """立即执行指定任务（同步等待），返回执行记录。"""
    job = store.begin_manual_run(job_id)
    try:
        result = execute_command(job.command, job.cwd, job.timeout)
    except Exception as exc:  # pragma: no cover - execute_command 已捕获常见异常
        result = _error_result(exc)
    return store.finish_run(job.id, result, trigger=trigger, advance_next=True)


def _run_claimed_job(store: CronStore, job: Job) -> Optional[Dict[str, Any]]:
    try:
        result = execute_command(job.command, job.cwd, job.timeout)
    except Exception as exc:  # pragma: no cover
        result = _error_result(exc)
    try:
        return store.finish_run(job.id, result, trigger="schedule", advance_next=False)
    except CronError:
        return None


def run_due_once(store: Optional[CronStore] = None, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """认领并同步执行所有到期任务一次，返回本次产生的执行记录。"""
    store = store or CronStore()
    jobs = store.claim_due_jobs(now)
    records: List[Dict[str, Any]] = []
    for job in jobs:
        record = _run_claimed_job(store, job)
        if record is not None:
            records.append(record)
    return records


def daemon_running(path: Optional[str] = None) -> bool:
    return daemon_util.is_daemon_running(CronStore(path).pid_path)


def daemon_pid(path: Optional[str] = None) -> Optional[int]:
    return daemon_util.get_daemon_pid(CronStore(path).pid_path)


def get_daemon_script() -> str:
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(repo_root, "duck_rush", "datetime", "duck-cron.py")


def start_daemon(path: Optional[str] = None) -> bool:
    """后台启动调度守护进程；已在运行返回 False。"""
    if daemon_running(path):
        return False
    script = get_daemon_script()
    if not os.path.isfile(script):
        raise CronError("找不到 duck-cron.py: %s" % script)
    store = CronStore(path)
    pid = daemon_util.spawn_detached(script, ["daemon"], store.log_path)
    for _ in range(25):
        if daemon_util.read_pid_file(store.pid_path) == pid:
            return True
        time.sleep(0.04)
    return True


def stop_daemon(path: Optional[str] = None, verbose: bool = False) -> bool:
    store = CronStore(path)
    return daemon_util.stop_daemon_process(store.pid_path, label="任务调度守护进程", verbose=verbose)


def daemon_loop(
    path: Optional[str] = None,
    once: bool = False,
    poll_interval: float = DAEMON_POLL_INTERVAL,
) -> int:
    """调度守护进程主循环：不断认领到期任务并放到线程池执行。``once=True`` 只跑一轮。"""
    store = CronStore(path)
    if once:
        records = run_due_once(store)
        return len(records)

    daemon_util.write_pid_file(store.pid_path, os.getpid())
    store.reset_running()
    pool = ThreadPoolExecutor(max_workers=MAX_PARALLEL)
    futures: List[Future[Optional[Dict[str, Any]]]] = []
    try:
        while True:
            due_jobs = store.claim_due_jobs(time.time())
            for job in due_jobs:
                futures.append(pool.submit(_run_claimed_job, store, job))
            futures = [future for future in futures if not future.done()]
            time.sleep(poll_interval)
    except KeyboardInterrupt:
        pass
    finally:
        pool.shutdown(wait=False)
        if daemon_util.read_pid_file(store.pid_path) == os.getpid():
            daemon_util.remove_pid_file(store.pid_path)
    return 0


# ---------------------------------------------------------------------------
# crontab 导入
# ---------------------------------------------------------------------------
def parse_crontab_text(text: str) -> List[Tuple[str, str]]:
    """解析 crontab 文本，返回 ``(schedule, command)`` 列表。

    跳过空行、注释、环境变量行；支持 ``@daily cmd`` / ``@every 5m cmd`` 等宏；
    不符合 5 段 cron 格式的扩展行（如 systemd 语法）会被忽略。
    """
    entries: List[Tuple[str, str]] = []
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        eq = line.find("=")
        if eq > 0 and not any(ch.isspace() for ch in line[:eq]):
            prefix = line[:eq]
            if prefix and all(ch.isalnum() or ch == "_" for ch in prefix):
                continue  # KEY=VALUE 环境变量行
        lowered = line.lower()
        if lowered.startswith("@"):
            if lowered.startswith("@every"):
                parts = line.split(None, 2)
                if len(parts) < 3:
                    continue
                schedule = "@every " + parts[1]
                command = parts[2].strip()
            else:
                parts = line.split(None, 1)
                if len(parts) < 2:
                    continue
                schedule = parts[0]
                command = parts[1].strip()
        else:
            parts = line.split(None, 5)
            if len(parts) < 6:
                continue
            schedule = " ".join(parts[:5])
            command = parts[5].strip()
        if not command:
            continue
        try:
            parse_schedule(schedule)
        except CronError:
            continue
        entries.append((normalize_schedule_text(schedule), command))
    return entries


def import_crontab_entries(
    store: CronStore,
    entries: List[Tuple[str, str]],
    default_cwd: str = "",
    timeout: Any = None,
) -> Tuple[int, int]:
    """把解析出的 crontab 条目导入仓库，返回 ``(新增数, 跳过重复数)``。"""
    existing = {(job.schedule, job.command) for job in store.list_jobs()}
    seen: Set[Tuple[str, str]] = set()
    added = 0
    skipped = 0
    for schedule, command in entries:
        key = (normalize_schedule_text(schedule), normalize_command(command))
        if key in existing or key in seen:
            skipped += 1
            continue
        seen.add(key)
        store.add_job(key[0], key[1], cwd=default_cwd, timeout=timeout)
        added += 1
    return added, skipped
