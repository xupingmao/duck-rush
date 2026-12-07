"""防止 macOS/Windows 系统进入睡眠状态

默认行为：阻止系统休眠**且阻止屏幕息屏**（保持屏幕常亮）；
加 `--no-screen` 时只阻止系统休眠、允许屏幕息屏。
`-s`/`--screen` 是默认行为的显式写法，可省略。

Windows 下每 30 秒重新申请一次执行状态，防止电源请求中途被系统清理。
日志只在状态变化/异常时写盘（启动、停止、请求丢失、调用失败），
不做周期性磁盘写入；同时限制文件大小并轮转，避免无限膨胀。

日志体积边界：主日志最多 MAX_LOG_BYTES，另保留一个同上限的 .1 备份，
且 60 秒内内容相同的事件只写一次（其余计 suppressed_duplicates）。

用法:
    duck-prevent-sleep [-h] [-d DURATION] [-s] [--allow-screen-off] [--no-log]
"""

import argparse
import ctypes
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

DEFAULT_DURATION = 60 * 24 * 100  # minutes
SLEEP_INTERVAL = 1  # 单位秒
REASSERT_INTERVAL = 30  # 单位秒：重新申请执行状态的间隔
KEEP_SCREEN_DEFAULT = True  # 默认阻止屏幕息屏；只有显式 --allow-screen-off 才允许息屏

# Windows API 执行状态标志
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
UINT32_MASK = 0xFFFFFFFF

# 日志体积控制
MAX_LOG_BYTES = 256 * 1024  # 单个日志文件上限（含 .1 备份，总计最多约 512KB）
LOG_BACKUP_COUNT = 1  # 保留的轮转备份数量
DUPLICATE_SUPPRESS_SECONDS = 60  # 相同事件在该窗口内只写一次，避免异常刷屏


def format_remaining(seconds: float) -> str:
    """
    将剩余秒数格式化为可读文本

    注意：必须使用 total_seconds()，timedelta.seconds 只表示「天以内」的零头，
    超过 1 天时会丢失天数导致倒计时显示错误。

    参数:
        seconds: 剩余秒数（负数会被截断为 0）

    返回:
        形如 "99 天 23:59:12"（超过一天）或 "23:59:12"（一天以内）的文本
    """
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days > 0:
        return f"{days} 天 {hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_duration_minutes(minutes: float) -> str:
    """将分钟数格式化为可读文本，例如 144000 -> "100 天 00:00:00" """
    return format_remaining(minutes * 60)


def windows_execution_flags(keep_screen: bool = KEEP_SCREEN_DEFAULT) -> int:
    """
    构造 SetThreadExecutionState 的标志位

    参数:
        keep_screen: 为 True（默认）时附加 ES_DISPLAY_REQUIRED 阻止息屏，
                     为 False 时只阻止系统休眠、允许屏幕息屏
    """
    flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    if keep_screen:
        flags |= ES_DISPLAY_REQUIRED
    return flags


def mac_caffeinate_args(keep_screen: bool = KEEP_SCREEN_DEFAULT) -> List[str]:
    """
    构造 caffeinate 命令参数

    参数:
        keep_screen: 为 True（默认）时附加 -d/-u 阻止显示器睡眠，
                     为 False 时只阻止系统休眠（-i）、允许屏幕息屏
    """
    if keep_screen:
        return ['caffeinate', '-d', '-i', '-m', '-u']
    return ['caffeinate', '-i', '-m']


def print_banner(duration: float, keep_screen: bool = KEEP_SCREEN_DEFAULT) -> None:
    """打印启动信息，明确当前是否阻止息屏"""
    screen_desc = "阻止屏幕息屏" if keep_screen else "允许屏幕息屏"
    print(f"已启动防睡眠模式（{screen_desc}），将持续 {duration} 分钟"
          f"（{format_duration_minutes(duration)}）, 按 Ctrl+C 停止...")


def default_log_path() -> str:
    """返回事件日志的默认路径（用户目录下，不写项目源码树）"""
    base = (os.environ.get("LOCALAPPDATA")
            or os.environ.get("TEMP")
            or os.path.expanduser("~"))
    return os.path.join(base, "duck-rush", "duck-prevent-sleep.log")


class EventLogger:
    """状态变化/异常时追加一行 JSON；限制体积、轮转备份、抑制重复事件。"""

    def __init__(self,
                 path: Optional[str] = None,
                 enabled: bool = True,
                 max_bytes: int = MAX_LOG_BYTES,
                 backup_count: int = LOG_BACKUP_COUNT) -> None:
        self.path = path or default_log_path()
        self.enabled = enabled
        self.max_bytes = max_bytes
        self.backup_count = max(0, backup_count)
        self._last_key: Optional[Tuple[str, str]] = None
        self._last_time = 0.0
        self._suppressed = 0

    def _prepare_for_write(self, incoming_bytes: int) -> bool:
        """写盘前确保不会超过上限；返回 False 表示本条跳过（日志失败不影响主逻辑）。"""
        try:
            current = os.path.getsize(self.path) if os.path.exists(self.path) else 0
        except OSError:
            return False
        if current + incoming_bytes <= self.max_bytes:
            return True

        try:
            if self.backup_count == 0:
                # 不保留备份：清空后重写，体积同样有界
                with open(self.path, "w", encoding="utf-8"):
                    pass
                return True
            # 从最旧的备份开始递补：.1 <- 主日志，.2 <- .1 ...
            for i in range(self.backup_count, 0, -1):
                src = self.path if i == 1 else f"{self.path}.{i - 1}"
                dst = f"{self.path}.{i}"
                if not os.path.exists(src):
                    continue
                if os.path.exists(dst):
                    os.remove(dst)
                os.replace(src, dst)
            return True
        except OSError:
            return False

    def log(self, event: str, **fields: object) -> None:
        if not self.enabled or not self.path:
            return

        now = time.monotonic()
        key = (event, json.dumps(fields, sort_keys=True, ensure_ascii=False, default=str))
        if key == self._last_key and now - self._last_time < DUPLICATE_SUPPRESS_SECONDS:
            # 例如请求持续丢失时每 30 秒都会触发，这里只在内存中计数
            self._suppressed += 1
            return
        self._last_key, self._last_time = key, now

        record: Dict[str, object] = {"ts": datetime.now().isoformat(timespec="seconds"),
                                     "event": event}
        record.update(fields)
        lines = [json.dumps(record, ensure_ascii=False, default=str)]
        if self._suppressed:
            lines.append(json.dumps({
                "ts": record["ts"],
                "event": "suppressed_duplicates",
                "count": self._suppressed,
            }, ensure_ascii=False))
            self._suppressed = 0
        payload = "\n".join(lines) + "\n"

        try:
            directory = os.path.dirname(self.path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            if not self._prepare_for_write(len(payload.encode("utf-8"))):
                return
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(payload)
        except OSError:
            # 日志失败不能影响防睡眠主逻辑
            pass


def make_reasserter(set_state: Callable[[int], int],
                    flags: int,
                    logger: EventLogger,
                    interval: float = REASSERT_INTERVAL) -> Tuple[Callable[[], bool], Callable[[], None]]:
    """
    构造「重新申请执行状态」的回调。

    每次调用 set_state 都会重置系统空闲计时器；若上一次申请的标志
    已不在返回值里，说明电源请求曾被系统清掉，写一条事件日志。
    返回 (reassert, release)：
      - reassert: 距上次不足 interval 秒时直接跳过（纯内存），到期才调用 API
      - release: 恢复默认电源行为
    """
    last_call = [0.0]
    acquired = [False]

    def reassert() -> bool:
        now = time.monotonic()
        if acquired[0] and now - last_call[0] < interval:
            return True
        previous = set_state(flags)
        last_call[0] = now
        if not previous:
            logger.log("set_state_failed", flags=hex(flags))
            return False
        previous_u = previous & UINT32_MASK
        if acquired[0] and (previous_u & flags) != flags:
            logger.log("power_request_lost",
                       previous=hex(previous_u), expected=hex(flags),
                       reacquired=True)
        acquired[0] = True
        return True

    def release() -> None:
        set_state(ES_CONTINUOUS)
        acquired[0] = False
        last_call[0] = 0.0

    return reassert, release


def countdown(end_time: datetime,
              interval: float = SLEEP_INTERVAL,
              on_tick: Optional[Callable[[], object]] = None) -> None:
    """
    倒计时等待直到 end_time，持续打印剩余时间

    参数:
        end_time: 结束时刻
        interval: 检查间隔（秒）
        on_tick: 每次检查时调用的回调（用于周期性重新申请执行状态）
    """
    while True:
        # 检查是否已达到指定的持续时间
        if datetime.now() >= end_time:
            break

        if on_tick:
            on_tick()

        # 间隔检查一次
        time.sleep(interval)

        # 输出剩余时间（如果指定了持续时间）
        remaining = (end_time - datetime.now()).total_seconds()
        line = f"剩余时间: {format_remaining(remaining)}"
        # 补空格覆盖上一次更长的输出，避免残留字符
        print(f"\r{line.ljust(40)}", end='', flush=True)


def prevent_sleep_windows(duration: Optional[float] = None,
                          keep_screen: bool = KEEP_SCREEN_DEFAULT,
                          enable_log: bool = True) -> int:
    """
    防止 Windows 系统进入睡眠状态或锁定屏幕

    参数:
        duration: 防止睡眠的持续时间（分钟），如果为 None 则无限期防止
        keep_screen: 是否同时阻止屏幕息屏，默认 True（阻止息屏）
        enable_log: 是否写事件日志（仅状态变化/异常时写）
    """
    logger = EventLogger(enabled=enable_log)
    try:
        if duration is None:
            duration = DEFAULT_DURATION

        flags = windows_execution_flags(keep_screen)
        set_state = ctypes.windll.kernel32.SetThreadExecutionState
        reassert, release = make_reasserter(set_state, flags, logger)

        # 首次申请：失败则直接报错退出
        if not reassert():
            raise RuntimeError("无法设置系统执行状态")

        end_time = datetime.now() + timedelta(minutes=duration)
        print_banner(duration, keep_screen)
        logger.log("start", duration_minutes=duration,
                   flags=hex(flags), log_path=logger.path)

        # 主循环
        try:
            countdown(end_time, on_tick=reassert)

        except KeyboardInterrupt:
            print("\n收到停止信号，正在退出防睡眠模式...")
            logger.log("stopped_by_user")

        finally:
            # 恢复默认的系统行为
            release()
            logger.log("stop")
            print("已成功退出防睡眠模式。")

        return 0

    except Exception as e:
        logger.log("error", error=str(e))
        print(f"发生错误: {e}")
        return 1


def prevent_sleep_mac(duration: Optional[float] = None,
                      keep_screen: bool = KEEP_SCREEN_DEFAULT,
                      enable_log: bool = True) -> int:
    """
    使用 caffeinate 命令防止 macOS 进入睡眠状态

    参数:
        duration: 防止睡眠的持续时间（分钟），如果为 None 则无限期防止
        keep_screen: 是否同时阻止屏幕息屏，默认 True（阻止息屏）
        enable_log: 是否写事件日志
    """
    logger = EventLogger(enabled=enable_log)
    process: Optional[subprocess.Popen] = None
    try:
        if duration is None:
            duration = DEFAULT_DURATION

        # 后台启动 caffeinate
        cmd = mac_caffeinate_args(keep_screen)
        print_banner(duration, keep_screen)
        logger.log("start", duration_minutes=duration, command=" ".join(cmd),
                   log_path=logger.path)

        process = subprocess.Popen(cmd)

        end_time = datetime.now() + timedelta(minutes=duration)
        countdown(end_time)

        logger.log("stop")
        return 0

    except KeyboardInterrupt:
        print("\n收到停止信号，正在退出防睡眠模式...")
        logger.log("stopped_by_user")
        return 0
    except Exception as e:
        logger.log("error", error=str(e))
        print(f"发生错误: {e}")
        return 1
    finally:
        if process:
            process.terminate()
            process.wait()
        print("已成功退出防睡眠模式。")


def resolve_keep_screen(screen: bool, allow_screen_off: bool) -> bool:
    """
    由命令行选项推导是否阻止息屏

    参数:
        screen: 是否显式指定 -s/--screen（阻止息屏）
        allow_screen_off: 是否指定 --allow-screen-off（允许息屏）

    返回:
        默认阻止息屏；--allow-screen-off 优先（更明确地要求允许息屏）
    """
    if allow_screen_off:
        return False
    return KEEP_SCREEN_DEFAULT or screen


def prevent_sleep(duration: Optional[float] = None,
                  keep_screen: bool = KEEP_SCREEN_DEFAULT,
                  enable_log: bool = True) -> int:
    if os.name == "nt":
        return prevent_sleep_windows(duration, keep_screen, enable_log)
    if platform.system() == "Darwin":
        return prevent_sleep_mac(duration, keep_screen, enable_log)
    print("不支持的操作系统", file=sys.stderr)
    return 1


if __name__ == "__main__":
    # 设置命令行参数解析
    parser = argparse.ArgumentParser(
        description="防止 macOS/Windows 系统睡眠（默认阻止屏幕息屏，"
                    "--allow-screen-off 才允许息屏；每 30 秒重新申请执行状态）")
    parser.add_argument("-d", "--duration", type=float, help="指定防睡眠的持续时间（分钟）")
    parser.add_argument("-s", "--screen", "--keep-screen", action="store_true",
                        help="阻止屏幕息屏/关闭（默认行为，写出来只是更明确）")
    parser.add_argument("--allow-screen-off", "--no-screen", dest="allow_screen_off",
                        action="store_true",
                        help="允许屏幕息屏（只阻止系统休眠，屏幕可正常关闭）")
    parser.add_argument("--no-log", dest="enable_log", action="store_false",
                        help="不写事件日志（日志仅在状态变化/异常时写盘，且有大小上限）")

    args = parser.parse_args()

    # 运行防睡眠函数
    sys.exit(prevent_sleep(args.duration,
                           resolve_keep_screen(args.screen, args.allow_screen_off),
                           args.enable_log))
