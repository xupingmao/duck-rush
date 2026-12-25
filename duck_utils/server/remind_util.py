# -*- coding: utf-8 -*-
"""提醒数据层：供 ``duck-remind`` CLI / 守护进程与 WSGI 接口共用（仅依赖标准库）。

数据统一存放在 ``~/.duck-rush/data/duck-remind/reminders.jsonl``（由
``duck_utils.os_util.get_command_data_dir`` 决定），可用环境变量
``DUCK_REMIND_FILE`` 覆盖以方便测试或自定义位置。

每次读写都加跨平台文件锁并重新读取磁盘，保证 CLI / 守护进程 / WSGI worker
多进程并发访问时不会互相覆盖。提醒状态机：

    pending --claim_due()--> triggered --resolve(close)--> done
                                      --resolve(snooze)--> pending

``triggered`` 表示已被某个通知通道（桌面弹窗或浏览器通知）认领，避免重复提醒；
若认领方在 ``CLAIM_TIMEOUT`` 秒内未处理结果，其他通道可重新认领兜底。

典型用法::

    from duck_utils.server.remind_util import ReminderDao, parse_time

    dao = ReminderDao()
    dao.add(parse_time("+5m"), "开会")
    due = dao.claim_due(channel="browser")
    if due:
        dao.resolve(due.id, "close")
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from duck_utils.os_util import get_command_data_dir, is_windows

REMIND_COMMAND: str = "duck-remind"
REMIND_FILE_ENV: str = "DUCK_REMIND_FILE"
DATA_FILENAME: str = "reminders.jsonl"
CONFIG_FILENAME: str = "config.json"
DEFAULT_SNOOZE_MIN: int = 5
MAX_MESSAGE_LENGTH: int = 500
CLAIM_TIMEOUT: float = 120.0
LOCK_TIMEOUT: float = 5.0

STATUS_PENDING: str = "pending"
STATUS_TRIGGERED: str = "triggered"
STATUS_DONE: str = "done"
STATUS_OPTIONS: Tuple[str, ...] = ("all", "active", STATUS_PENDING, STATUS_TRIGGERED, STATUS_DONE)
CHANNEL_DAEMON: str = "daemon"
CHANNEL_BROWSER: str = "browser"
VALID_CHANNELS: Tuple[str, ...] = (CHANNEL_DAEMON, CHANNEL_BROWSER)

# 支持的绝对时间格式
DATE_FORMATS: List[str] = [
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%H:%M:%S",
    "%H:%M",
]

# 相对时间单位换算(秒)，兼容中文单位
UNIT_SECONDS: Dict[str, float] = {
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "秒": 1,
    "分": 60,
    "分钟": 60,
    "时": 3600,
    "小时": 3600,
    "天": 86400,
}


class RemindError(ValueError):
    """提醒输入校验或存储错误。"""


def format_time(ts: float) -> str:
    """把时间戳格式化为本地时间字符串。"""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def parse_relative(text: str) -> Optional[float]:
    """解析相对时间，如 +10m / 5分钟 / +1h。返回未来时间戳，无法解析返回 None。"""
    t = text.strip()
    if t.startswith("+"):
        t = t[1:]
    num = ""
    unit = ""
    for ch in t:
        if ch.isdigit() or ch == ".":
            num += ch
        else:
            unit += ch
    if not num:
        return None
    unit = unit.strip().lower()
    if unit not in UNIT_SECONDS:
        return None
    try:
        delta = float(num) * UNIT_SECONDS[unit]
    except ValueError:
        return None
    if delta <= 0:
        return None
    return time.time() + delta


def parse_absolute(text: str) -> Optional[float]:
    """解析绝对时间字符串。返回时间戳，无法解析返回 None。"""
    t = text.strip()
    for fmt in DATE_FORMATS:
        try:
            dt = datetime.strptime(t, fmt)
        except ValueError:
            continue
        if fmt in ("%H:%M", "%H:%M:%S"):
            # 仅时分/时分秒: 拼接今天的日期, 已过则顺延到明天
            now = datetime.now()
            dt = now.replace(hour=dt.hour, minute=dt.minute,
                             second=dt.second, microsecond=0)
            if dt <= now:
                dt += timedelta(days=1)
        return dt.timestamp()
    return None


def parse_time(text: str) -> float:
    """解析提醒时间，先尝试相对再尝试绝对。失败抛出 RemindError。"""
    value = str(text or "").strip()
    if not value:
        raise RemindError("时间不能为空")
    ts = parse_relative(value)
    if ts is None:
        ts = parse_absolute(value)
    if ts is None:
        raise RemindError("无法解析时间: %r (支持 +5m / 14:30 / 2026-07-15 14:30 等)" % value)
    return ts


def normalize_message(raw: Any) -> str:
    """校验提醒文案。"""
    message = str(raw or "").strip()
    if not message:
        raise RemindError("提醒内容不能为空")
    if len(message) > MAX_MESSAGE_LENGTH:
        raise RemindError("提醒内容不能超过 %d 个字符" % MAX_MESSAGE_LENGTH)
    return message


def normalize_snooze(raw: Any) -> int:
    """校验稍后提醒的分钟数。"""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise RemindError("稍后提醒分钟数必须是整数")
    if value < 1 or value > 1440:
        raise RemindError("稍后提醒分钟数必须在 1 ~ 1440 之间")
    return value


@dataclass
class Reminder:
    """一条提醒记录。"""
    message: str
    remind_time: float
    snooze_min: int = DEFAULT_SNOOZE_MIN
    status: str = STATUS_PENDING
    created_time: float = 0.0
    id: int = 0
    notified_at: float = 0.0
    channel: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "message": self.message,
            "remind_time": self.remind_time,
            "snooze_min": self.snooze_min,
            "status": self.status,
            "created_time": self.created_time,
            "notified_at": self.notified_at,
            "channel": self.channel,
            "time_text": format_time(self.remind_time),
        }

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Reminder":
        try:
            remind_time = float(d.get("remind_time", 0.0))
        except (TypeError, ValueError):
            remind_time = 0.0
        try:
            snooze_min = int(d.get("snooze_min", DEFAULT_SNOOZE_MIN))
        except (TypeError, ValueError):
            snooze_min = DEFAULT_SNOOZE_MIN
        try:
            created_time = float(d.get("created_time", 0.0))
        except (TypeError, ValueError):
            created_time = 0.0
        try:
            notified_at = float(d.get("notified_at", 0.0))
        except (TypeError, ValueError):
            notified_at = 0.0
        return Reminder(
            id=int(d.get("id", 0) or 0),
            message=str(d.get("message", "")),
            remind_time=remind_time,
            snooze_min=snooze_min,
            status=str(d.get("status", STATUS_PENDING)),
            created_time=created_time,
            notified_at=notified_at,
            channel=str(d.get("channel", "")),
        )


def resolve_remind_path(path: Optional[str] = None) -> str:
    """决定提醒数据文件路径：参数 > 环境变量 > 命令专属数据目录。"""
    chosen = path or os.environ.get(REMIND_FILE_ENV, "").strip()
    if chosen:
        return os.path.abspath(os.path.expanduser(chosen))
    return os.path.join(get_command_data_dir(REMIND_COMMAND), DATA_FILENAME)


def resolve_remind_dir(path: Optional[str] = None) -> str:
    """返回提醒数据所在目录（PID / 日志 / 锁文件也放这里）。"""
    return os.path.dirname(resolve_remind_path(path))


def _apply_lock(fd: int, unlock: bool = False) -> None:
    """对文件首字节加/解锁（Windows msvcrt / Unix fcntl）。"""
    os.lseek(fd, 0, os.SEEK_SET)
    if is_windows():
        import msvcrt
        mode = msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK
        msvcrt.locking(fd, mode, 1)
    else:
        import fcntl
        flock = getattr(fcntl, "flock", None)
        assert callable(flock)
        if unlock:
            flock(fd, getattr(fcntl, "LOCK_UN"))
        else:
            flock(fd, getattr(fcntl, "LOCK_EX") | getattr(fcntl, "LOCK_NB"))


@contextmanager
def _file_lock(lock_path: str, timeout: float = LOCK_TIMEOUT) -> Iterator[None]:
    """跨平台阻塞式文件锁，超时抛 RemindError。"""
    parent = os.path.dirname(lock_path)
    os.makedirs(parent, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    try:
        deadline = time.monotonic() + timeout
        while not locked:
            try:
                _apply_lock(fd)
                locked = True
            except OSError:
                if time.monotonic() >= deadline:
                    raise RemindError("提醒数据文件正被其他进程占用，请稍后重试")
                time.sleep(0.02)
        try:
            yield
        finally:
            _apply_lock(fd, unlock=True)
    finally:
        os.close(fd)


def _read_items(path: str) -> List[Reminder]:
    """读取全部提醒，跳过空行与损坏行。"""
    if not os.path.isfile(path):
        return []
    result: List[Reminder] = []
    with open(path, "r", encoding="utf-8") as fp:
        for line in fp:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            try:
                result.append(Reminder.from_dict(rec))
            except (AttributeError, TypeError, ValueError):
                continue
    return result


def _write_items(path: str, items: List[Reminder]) -> None:
    """整体重写 JSONL（同目录临时文件 + os.replace，避免半写损坏）。"""
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".reminders-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            for item in items:
                fp.write(json.dumps(item.to_dict(), ensure_ascii=False) + "\n")
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


class ReminderDao:
    """提醒持久化仓库；所有操作自带文件锁，可直接被多进程共享。"""

    path: str
    lock_path: str
    config_path: str

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = resolve_remind_path(path)
        self.lock_path = self.path + ".lock"
        self.config_path = os.path.join(os.path.dirname(self.path), CONFIG_FILENAME)

    def _run(self, action: Callable[[List[Reminder]], Any], write: bool = True) -> Any:
        """在文件锁保护下读取最新数据、执行动作并按需写回。"""
        with _file_lock(self.lock_path):
            items = _read_items(self.path)
            result = action(items)
            if write:
                _write_items(self.path, items)
            return result

    def add(self, remind_time: float, message: str, snooze_min: int = DEFAULT_SNOOZE_MIN) -> Reminder:
        """新增一条提醒。"""
        clean_message = normalize_message(message)
        clean_snooze = normalize_snooze(snooze_min)
        try:
            ts = float(remind_time)
        except (TypeError, ValueError):
            raise RemindError("无效的提醒时间")
        if ts <= 0:
            raise RemindError("提醒时间必须大于 0")

        def action(items: List[Reminder]) -> Reminder:
            new_id = max((it.id for it in items), default=0) + 1
            item = Reminder(
                id=new_id,
                message=clean_message,
                remind_time=ts,
                snooze_min=clean_snooze,
                status=STATUS_PENDING,
                created_time=time.time(),
            )
            items.append(item)
            return item

        return self._run(action)

    def list_all(self, status: str = "all") -> List[Reminder]:
        """按提醒时间倒序返回提醒，可按状态筛选。"""
        if status not in STATUS_OPTIONS:
            raise RemindError("状态必须是 all / active / pending / triggered / done 之一")

        def action(items: List[Reminder]) -> List[Reminder]:
            if status == "active":
                selected = [it for it in items if it.status != STATUS_DONE]
            elif status != "all":
                selected = [it for it in items if it.status == status]
            else:
                selected = list(items)
            return sorted(selected, key=lambda x: (x.remind_time, x.id), reverse=True)

        return self._run(action, write=False)

    def list_pending(self) -> List[Reminder]:
        return self.list_all(STATUS_PENDING)

    def get_by_id(self, rid: int) -> Optional[Reminder]:
        for item in self._run(lambda items: list(items), write=False):
            if item.id == rid:
                return item
        return None

    def get_due(self) -> Optional[Reminder]:
        """返回最早到期的待提醒（兼容旧接口，不修改状态）。"""
        now = time.time()

        def action(items: List[Reminder]) -> Optional[Reminder]:
            due = [it for it in items
                   if it.status == STATUS_PENDING and it.remind_time <= now]
            due.sort(key=lambda x: x.remind_time)
            return due[0] if due else None

        return self._run(action, write=False)

    def claim_due(
        self,
        channel: str = CHANNEL_DAEMON,
        include_pending: bool = True,
        now: Optional[float] = None,
    ) -> Optional[Reminder]:
        """原子认领一条到期提醒，避免桌面弹窗与浏览器通知重复触发。

        ``include_pending=False`` 时只回收超时未处理的 ``triggered`` 记录，
        用于浏览器通知模式下守护进程兜底。
        """
        if channel not in VALID_CHANNELS:
            raise RemindError("通知通道必须是 daemon 或 browser")
        current = time.time() if now is None else now

        def action(items: List[Reminder]) -> Optional[Reminder]:
            candidates: List[Reminder] = []
            for it in items:
                if it.status == STATUS_TRIGGERED and it.notified_at > 0:
                    if current - it.notified_at >= CLAIM_TIMEOUT:
                        candidates.append(it)
                elif (include_pending and it.status == STATUS_PENDING
                      and it.remind_time <= current):
                    candidates.append(it)
            if not candidates:
                return None
            candidates.sort(key=lambda x: x.remind_time)
            chosen = candidates[0]
            chosen.status = STATUS_TRIGGERED
            chosen.notified_at = current
            chosen.channel = channel
            return chosen

        return self._run(action)

    def resolve(self, rid: int, choice: str, snooze_min: Optional[int] = None) -> Reminder:
        """处理已认领提醒：``close`` 标记完成，``snooze`` 顺延后重新待提醒。"""
        if choice not in ("close", "snooze"):
            raise RemindError("处理结果必须是 close 或 snooze")

        def action(items: List[Reminder]) -> Reminder:
            for it in items:
                if it.id != rid:
                    continue
                if choice == "close":
                    it.status = STATUS_DONE
                    it.notified_at = 0.0
                    it.channel = ""
                else:
                    minutes = normalize_snooze(
                        snooze_min if snooze_min is not None else it.snooze_min
                    )
                    it.status = STATUS_PENDING
                    it.remind_time = time.time() + minutes * 60
                    it.snooze_min = minutes
                    it.notified_at = 0.0
                    it.channel = ""
                return it
            raise RemindError("提醒不存在: #%d" % rid)

        return self._run(action)

    def update(self, rid: int, **changes: Any) -> bool:
        """更新提醒字段（兼容旧接口）。"""
        allowed = {"message", "remind_time", "snooze_min", "status"}
        unknown = set(changes) - allowed
        if unknown:
            raise RemindError("不支持更新字段: %s" % ", ".join(sorted(unknown)))
        clean: Dict[str, Any] = {}
        if "message" in changes:
            clean["message"] = normalize_message(changes["message"])
        if "remind_time" in changes:
            try:
                ts = float(changes["remind_time"])
            except (TypeError, ValueError):
                raise RemindError("无效的提醒时间")
            if ts <= 0:
                raise RemindError("提醒时间必须大于 0")
            clean["remind_time"] = ts
        if "snooze_min" in changes:
            clean["snooze_min"] = normalize_snooze(changes["snooze_min"])
        if "status" in changes:
            if changes["status"] not in (STATUS_PENDING, STATUS_TRIGGERED, STATUS_DONE):
                raise RemindError("无效的提醒状态")
            clean["status"] = changes["status"]

        def action(items: List[Reminder]) -> bool:
            for it in items:
                if it.id == rid:
                    for key, value in clean.items():
                        setattr(it, key, value)
                    return True
            return False

        return self._run(action)

    def mark_done(self, rid: int) -> None:
        self.update(rid, status=STATUS_DONE)

    def snooze(self, rid: int, snooze_min: int) -> None:
        self.update(rid, remind_time=time.time() + normalize_snooze(snooze_min) * 60)

    def remove(self, rid: int) -> bool:
        def action(items: List[Reminder]) -> bool:
            before = len(items)
            items[:] = [it for it in items if it.id != rid]
            return len(items) < before

        return self._run(action)

    def clear_done(self) -> int:
        def action(items: List[Reminder]) -> int:
            before = len(items)
            items[:] = [it for it in items if it.status != STATUS_DONE]
            return before - len(items)

        return self._run(action)

    def stats(self) -> Dict[str, int]:
        items = self._run(lambda data: list(data), write=False)
        pending = sum(1 for it in items if it.status == STATUS_PENDING)
        triggered = sum(1 for it in items if it.status == STATUS_TRIGGERED)
        done = sum(1 for it in items if it.status == STATUS_DONE)
        return {
            "total": len(items),
            "active": pending + triggered,
            "pending": pending,
            "triggered": triggered,
            "done": done,
        }

    def _read_config(self) -> Dict[str, Any]:
        if not os.path.isfile(self.config_path):
            return {}
        try:
            with open(self.config_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def get_browser_notify(self) -> bool:
        """是否启用浏览器通知代替桌面弹窗。"""
        with _file_lock(self.config_path + ".lock"):
            return bool(self._read_config().get("browser_notify", False))

    def set_browser_notify(self, enabled: bool) -> bool:
        """设置浏览器通知模式，返回当前值。"""
        with _file_lock(self.config_path + ".lock"):
            config = self._read_config()
            config["browser_notify"] = bool(enabled)
            parent = os.path.dirname(self.config_path)
            os.makedirs(parent, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".remind-cfg-", suffix=".tmp", dir=parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fp:
                    json.dump(config, fp, ensure_ascii=False, indent=2)
                    fp.write("\n")
                os.replace(tmp_path, self.config_path)
            except BaseException:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            return bool(config["browser_notify"])


# ---------------------------------------------------------------------------
# 守护进程生命周期（CLI 与 WSGI 共用）
# ---------------------------------------------------------------------------
def get_daemon_pid_path(path: Optional[str] = None) -> str:
    return os.path.join(resolve_remind_dir(path), "daemon.pid")


def get_popup_lock_path(path: Optional[str] = None) -> str:
    return os.path.join(resolve_remind_dir(path), "popup.lock")


def get_daemon_log_path(path: Optional[str] = None) -> str:
    return os.path.join(resolve_remind_dir(path), "daemon.log")


def ensure_remind_dir(path: Optional[str] = None) -> str:
    """确保提醒数据目录存在并返回路径。"""
    directory = resolve_remind_dir(path)
    os.makedirs(directory, exist_ok=True)
    return directory


def read_pid_file(path: str) -> Optional[int]:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fp:
            content = fp.read().strip()
        return int(content) if content else None
    except (ValueError, OSError):
        return None


def is_process_alive(pid: int) -> bool:
    """检查进程是否存活（跨平台，不真正发送信号）。"""
    if pid <= 0:
        return False
    if is_windows():
        return _win_process_alive(pid)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _win_process_alive(pid: int) -> bool:
    """Windows 下用 OpenProcess + GetExitCodeProcess 判断进程是否存活。
    os.kill(pid, 0) 在部分 Windows Python 构建上会直接崩溃，故不使用。
    """
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        # 兜底: 无法判断时保守认为存活, 避免重复拉起守护进程
        return True


def daemon_running(path: Optional[str] = None) -> bool:
    pid = read_pid_file(get_daemon_pid_path(path))
    return pid is not None and is_process_alive(pid)


def kill_process(pid: int) -> bool:
    """向指定进程发送终止信号，成功返回 True。跨平台实现。"""
    if pid <= 0:
        return False
    if is_windows():
        proc = subprocess.run(
            ["taskkill", "/PID", str(pid), "/F", "/T"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        return proc.returncode == 0
    try:
        import signal
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


def stop_daemon(path: Optional[str] = None, verbose: bool = False) -> bool:
    """关闭后台守护进程（若存在）。返回是否真正发起了终止。"""
    pid_path = get_daemon_pid_path(path)
    pid = read_pid_file(pid_path)
    if pid is None:
        if verbose:
            print("守护进程未运行(无 pid 文件)")
        return False
    if not is_process_alive(pid):
        if verbose:
            print("守护进程已退出(pid=%d), 清理残留 pid 文件" % pid)
        try:
            os.remove(pid_path)
        except OSError:
            pass
        return False
    if kill_process(pid):
        for _ in range(25):
            if not is_process_alive(pid):
                break
            time.sleep(0.2)
        try:
            os.remove(pid_path)
        except OSError:
            pass
        if verbose:
            print("已关闭守护进程(pid=%d)" % pid)
        return True
    if verbose:
        print("无法关闭守护进程(pid=%d), 请手动结束该进程" % pid)
    return False


def _resolve_real_python_exe() -> str:
    """返回当前进程真实加载的解释器路径（避开 Windows Store 别名）。"""
    if not is_windows():
        return sys.executable
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetModuleFileNameW(0, buf, 1024)
        if n > 0 and os.path.exists(buf.value):
            return buf.value
    except Exception:
        pass
    return sys.executable


def _get_python_exe() -> str:
    """返回用于拉起守护进程的解释器，优先无控制台窗口的 pythonw。"""
    if not is_windows():
        return sys.executable
    exe = _resolve_real_python_exe()
    d = os.path.dirname(exe)
    stem, _ = os.path.splitext(os.path.basename(exe))
    if stem.endswith("w"):
        return exe
    for candidate in ("pythonw.exe", stem + "w.exe"):
        p = os.path.join(d, candidate)
        if os.path.exists(p):
            return p
    return exe


def get_daemon_script() -> str:
    """返回 duck-remind.py 的绝对路径。"""
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(repo_root, "duck_rush", "datetime", "duck-remind.py")


def start_daemon(path: Optional[str] = None) -> None:
    """如果守护进程未运行则拉起一个（后台，无控制台）。"""
    if daemon_running(path):
        return
    script = get_daemon_script()
    if not os.path.isfile(script):
        return
    python_exe = _get_python_exe()
    ensure_remind_dir(path)
    log_path = get_daemon_log_path(path)
    logf = open(log_path, "a", encoding="utf-8")
    try:
        if is_windows():
            DETACHED = 0x00000008 | 0x00000200  # CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS
            subprocess.Popen(
                [python_exe, script, "daemon"],
                stdout=logf, stderr=logf,
                creationflags=DETACHED, close_fds=True,
            )
        else:
            subprocess.Popen(
                [python_exe, script, "daemon"],
                stdout=logf, stderr=logf,
                start_new_session=True, close_fds=True,
            )
    finally:
        logf.close()
