# -*- coding:utf-8 -*-
# @author xupingmao <578749341@qq.com>
# @since 2026/07/15
'''
命令行提醒工具 (duck-remind)

用法:
    duck-remind add <time> <message> [--snooze N] [--json]   设置提醒
    duck-remind list [--all] [--json]                        列出提醒
    duck-remind done <id>                                    标记完成
    duck-remind snooze <id> [分钟]                            稍后提醒
    duck-remind remove <id>                                  删除提醒
    duck-remind clear [--done]                               清空提醒
    duck-remind web [--port N] [--no-browser]                打开 Web 页面(复用 duck-server)
    duck-remind status [--json]                              查看服务与通知模式
    duck-remind stop                                         关闭后台守护进程
    duck-remind daemon                                       后台调度(内部, add 自动拉起)

端口优先级: --port > 环境变量 DUCK_SERVER_PORT > 默认值 8000 (与 duck-server 一致)

时间格式:
    相对: +10s / +5m / +1h / +1d / 5分钟   (数字+单位)
    绝对: 14:30 / 2026-07-15 14:30 / 2026-07-15 14:30:00 / 2026/07/15 14:30 ...

说明:
    - add 仅把提醒写入数据库并立即返回, 后台守护进程到期自动弹出提醒
    - Windows 使用 Tkinter 悬浮弹窗; Linux 使用 libnotify(notify-send), macOS 使用系统通知
    - 开启浏览器通知模式后, 由 Web 页面轮询到期提醒并弹出浏览器通知;
      若页面未打开导致通知超时未处理, 守护进程会自动以桌面弹窗兜底
    - 提醒支持「关闭」与「稍后提醒」交互, 同一时刻最多只展示一个桌面弹窗
    - Web 页面与 CLI 共用 duck_utils.server.remind_util 持久化数据
'''
import argparse
import json
import os
import platform
import subprocess
import sys
import time
from typing import Any, Dict, Optional, Sequence

try:
    from duck_utils.os_util import is_windows, is_mac, is_linux
    from duck_utils.server import server_launcher
    from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port
    from duck_utils.server.remind_util import (
        CHANNEL_DAEMON, CLAIM_TIMEOUT, DEFAULT_SNOOZE_MIN,
        RemindError, Reminder, ReminderDao, daemon_running, format_time,
        get_daemon_log_path, get_daemon_pid_path, get_popup_lock_path,
        ensure_remind_dir, is_process_alive, kill_process, parse_absolute,
        parse_relative, parse_time, read_pid_file, resolve_remind_dir,
        resolve_remind_path, start_daemon, stop_daemon,
    )
except ImportError:
    sys.stderr.write("无法导入 duck_utils 模块, 请先执行 `python install.py` 安装后重试。\n")
    sys.exit(1)

POLL_INTERVAL: int = 2  # 守护进程轮询间隔(秒)
_server_process: Optional[subprocess.Popen[Any]] = None


def get_dao() -> ReminderDao:
    """按需构造 DAO，避免 -h 时产生数据目录/文件写入等副作用。"""
    return ReminderDao()


# ---------------------------------------------------------------------------
# 提醒展示 (Windows 用 Tkinter 弹窗, Linux/macOS 用系统原生通知)
# ---------------------------------------------------------------------------
NOTIFY_TITLE = "提醒"


def _ask_macos(message: str, snooze_min: int) -> str:
    """macOS: 通知中心无操作按钮, 用原生 Aqua 对话框获取选择(非 tkinter)"""
    snooze_label = "稍后提醒(%d分)" % snooze_min
    text = message.replace("\\", "\\\\").replace('"', '\\"')
    script = ('display dialog "%s" with title "%s" '
              'buttons {"关闭", "%s"} default button "%s" '
              'giving up after 3600' % (text, NOTIFY_TITLE, snooze_label, snooze_label))
    proc = subprocess.run(["osascript", "-e", script],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
    out = proc.stdout.decode("utf-8", "ignore")
    return "snooze" if snooze_label in out else "close"


def _ask_linux(message: str, snooze_min: int) -> str:
    """Linux: libnotify 通知 + 操作按钮(notify-send --action)"""
    snooze_label = "稍后提醒(%d分)" % snooze_min
    proc = subprocess.run(
        ["notify-send", "--action=close=关闭",
         "--action=snooze=" + snooze_label,
         "--expire-time=60000", NOTIFY_TITLE, message],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
    out = proc.stdout.decode("utf-8", "ignore").strip()
    return "snooze" if out == "snooze" else "close"


class RemindWindow:
    """置顶悬浮提醒弹窗(Tkinter), 返回 'close' 或 'snooze'"""

    def __init__(self, message: str, snooze_min: int) -> None:
        import tkinter as tk
        self.tk = tk
        self.result: Optional[str] = None

        root = tk.Tk()
        self.root = root
        root.title(NOTIFY_TITLE)
        root.resizable(False, False)

        # 置顶悬浮
        root.attributes("-topmost", True)
        root.update()
        root.lift()
        root.focus_force()

        # 窗口尺寸 & 居中偏上
        width, height = 360, 180
        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()
        x = (screen_w - width) // 2
        y = max(40, screen_h // 4)
        root.geometry("%dx%d+%d+%d" % (width, height, x, y))

        # 文案
        msg_label = tk.Label(
            root,
            text=message,
            font=("Microsoft YaHei", 13),
            wraplength=width - 40,
            justify="center",
            padx=10,
            pady=10,
        )
        msg_label.pack(expand=True, fill=tk.BOTH)

        # 按钮区
        btn_frame = tk.Frame(root)
        btn_frame.pack(side=tk.BOTTOM, pady=12)

        snooze_btn = tk.Button(
            btn_frame,
            text="稍后提醒 (%d分钟)" % snooze_min,
            width=14,
            command=self._on_snooze,
        )
        snooze_btn.pack(side=tk.LEFT, padx=8)

        close_btn = tk.Button(
            btn_frame,
            text="关闭",
            width=14,
            command=self._on_close,
        )
        close_btn.pack(side=tk.LEFT, padx=8)

        # 回车=关闭, Esc=稍后提醒
        root.bind("<Return>", lambda e: self._on_close())
        root.bind("<Escape>", lambda e: self._on_snooze())

    def _on_close(self) -> None:
        self.result = "close"
        self.root.destroy()

    def _on_snooze(self) -> None:
        self.result = "snooze"
        self.root.destroy()

    def run(self) -> str:
        self.root.mainloop()
        return self.result or "close"


def _ask_windows(message: str, snooze_min: int) -> str:
    """Windows: 使用 Tkinter 悬浮弹窗获取选择(关闭 / 稍后提醒)"""
    try:
        return RemindWindow(message, snooze_min).run()
    except Exception as e:  # pragma: no cover - Tkinter 异常兜底
        print("[提醒] %s" % message, file=sys.stderr)
        print("  (Tkinter 不可用: %s)" % e, file=sys.stderr)
        print("  输入 s 稍后提醒, 其他键关闭:", end=" ", flush=True)
        try:
            ans = input().strip().lower()
        except EOFError:
            return "close"
        return "snooze" if ans == "s" else "close"


def show_reminder(message: str, snooze_min: int) -> str:
    """弹出提醒并获取用户选择('close' / 'snooze')。"""
    try:
        if is_mac():
            return _ask_macos(message, snooze_min)
        if is_linux():
            return _ask_linux(message, snooze_min)
        if is_windows():
            return _ask_windows(message, snooze_min)
    except Exception as e:  # pragma: no cover - 系统通知异常兜底
        print("[提醒] %s" % message, file=sys.stderr)
        print("  (系统通知不可用: %s)" % e, file=sys.stderr)
    print("[提醒] %s" % message)
    print("  输入 s 稍后提醒, 其他键关闭:", end=" ", flush=True)
    try:
        ans = input().strip().lower()
    except EOFError:
        return "close"
    return "snooze" if ans == "s" else "close"


# ---------------------------------------------------------------------------
# 弹窗锁 (跨进程保证同一时刻只有一个弹窗)
# ---------------------------------------------------------------------------
def acquire_popup_lock() -> bool:
    lock_path = get_popup_lock_path()
    pid = read_pid_file(lock_path)
    if pid is not None and is_process_alive(pid):
        return False
    try:
        ensure_remind_dir()
        with open(lock_path, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        return True
    except OSError:
        return False


def release_popup_lock() -> None:
    try:
        lock_path = get_popup_lock_path()
        if os.path.exists(lock_path):
            os.remove(lock_path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 守护进程
# ---------------------------------------------------------------------------
def write_daemon_pid() -> None:
    ensure_remind_dir()
    with open(get_daemon_pid_path(), "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))


def run_daemon() -> None:
    """调度循环: 原子认领到期提醒并弹窗, 同一时刻只弹一个窗。

    浏览器通知模式下不主动认领 ``pending`` 提醒，让 Web 页面先处理；
    仅当浏览器认领后超时未处理（如页面已关闭），才由桌面弹窗兜底。
    """
    dao = get_dao()
    write_daemon_pid()
    print("[daemon] 提醒守护进程已启动 (pid=%d)" % os.getpid(), flush=True)
    try:
        while True:
            try:
                browser_mode = dao.get_browser_notify()
                item = dao.claim_due(
                    channel=CHANNEL_DAEMON,
                    include_pending=not browser_mode,
                )
            except RemindError as exc:
                print("[daemon] 读取提醒失败: %s" % exc, file=sys.stderr, flush=True)
                time.sleep(POLL_INTERVAL)
                continue
            if item is not None:
                if not acquire_popup_lock():
                    time.sleep(POLL_INTERVAL)
                    continue
                try:
                    choice = show_reminder(item.message, item.snooze_min)
                finally:
                    release_popup_lock()
                dao.resolve(item.id, choice)
            else:
                time.sleep(POLL_INTERVAL)
    except KeyboardInterrupt:
        pass
    finally:
        pid_path = get_daemon_pid_path()
        if read_pid_file(pid_path) == os.getpid():
            try:
                os.remove(pid_path)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_add(args: argparse.Namespace) -> None:
    ts = parse_time(args.time)
    item = get_dao().add(ts, args.message, args.snooze)
    start_daemon()
    if args.json:
        _print_json({"item": item.to_dict(), "daemon_running": daemon_running()})
        return
    print("已设置提醒 #%d: [%s] %s" % (item.id, format_time(ts), item.message))
    print("  (后台守护进程将在到期时弹窗提醒)")


def cmd_list(args: argparse.Namespace) -> None:
    dao = get_dao()
    items = dao.list_all("all" if args.all else "active")
    if args.json:
        _print_json({
            "items": [it.to_dict() for it in items],
            "stats": dao.stats(),
            "daemon_running": daemon_running(),
            "browser_notify": dao.get_browser_notify(),
        })
        return
    if not items:
        print("当前没有提醒")
        return
    print("%-4s %-19s %-10s %-6s %s" % ("ID", "时间", "状态", "稍后", "文案"))
    for it in items:
        label = {"pending": "待提醒", "triggered": "提醒中", "done": "已完成"}.get(
            it.status, it.status)
        print("%-4d %-19s %-10s %-6d %s" % (
            it.id, format_time(it.remind_time), label, it.snooze_min, it.message))
    stats = dao.stats()
    print("--- 共 %d 条: 待提醒 %d, 提醒中 %d, 已完成 %d ---" % (
        stats["total"], stats["pending"], stats["triggered"], stats["done"]))


def cmd_remove(args: argparse.Namespace) -> None:
    if get_dao().remove(args.id):
        print("已删除提醒 #%d" % args.id)
    else:
        print("未找到提醒 #%d" % args.id)


def cmd_done(args: argparse.Namespace) -> None:
    dao = get_dao()
    item = dao.get_by_id(args.id)
    if item is None:
        print("未找到提醒 #%d" % args.id)
        return
    dao.resolve(args.id, "close")
    print("已完成提醒 #%d: %s" % (item.id, item.message))


def cmd_snooze(args: argparse.Namespace) -> None:
    dao = get_dao()
    item = dao.get_by_id(args.id)
    if item is None:
        print("未找到提醒 #%d" % args.id)
        return
    minutes = args.minutes if args.minutes is not None else item.snooze_min
    updated = dao.resolve(args.id, "snooze", minutes)
    print("提醒 #%d 已顺延至: [%s] %s" % (
        updated.id, format_time(updated.remind_time), updated.message))


def cmd_clear(args: argparse.Namespace) -> None:
    if args.done:
        count = get_dao().clear_done()
        print("已清空 %d 条已完成提醒" % count)
    else:
        dao = get_dao()
        items = dao.list_all()
        for item in items:
            dao.remove(item.id)
        print("已清空 %d 条提醒" % len(items))


def cmd_status(args: argparse.Namespace) -> None:
    dao = get_dao()
    info: Dict[str, Any] = {
        "data_file": resolve_remind_path(),
        "daemon_running": daemon_running(),
        "browser_notify": dao.get_browser_notify(),
        "stats": dao.stats(),
        "claim_timeout": CLAIM_TIMEOUT,
    }
    if args.json:
        _print_json(info)
        return
    print("数据文件: " + info["data_file"])
    print("守护进程: " + ("运行中" if info["daemon_running"] else "未运行"))
    print("通知模式: " + ("浏览器通知" if info["browser_notify"] else "桌面弹窗"))
    stats = info["stats"]
    print("提醒统计: 共 %d 条 (待提醒 %d / 提醒中 %d / 已完成 %d)" % (
        stats["total"], stats["pending"], stats["triggered"], stats["done"]))


def _tool_dir() -> str:
    """返回 web-tools 目录（页面与 WSGI 脚本所在目录）。"""
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(repo_root, "duck_rush", "web-tools")


def _open_browser(url: str) -> bool:
    system = platform.system()
    try:
        if system == "Windows":
            subprocess.run(["start", "", url], shell=True, check=True)
        elif system == "Darwin":
            subprocess.run(["open", url], check=True)
        elif system == "Linux":
            subprocess.run(["xdg-open", url], check=True)
        else:
            print("错误: 不支持的操作系统 %s" % system, file=sys.stderr)
            return False
        print("已打开浏览器: " + url)
        return True
    except (subprocess.CalledProcessError, OSError) as exc:
        print("错误: 打开浏览器失败 - %s" % exc, file=sys.stderr)
        return False


def cmd_web(args: argparse.Namespace) -> int:
    """复用 duck-server 打开提醒页面（端口未监听时按 duck-server 规则拉起）。"""
    global _server_process
    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/remind.html" % port
    tool_dir = _tool_dir()
    server_script = os.path.join(tool_dir, "duck-server.py")

    if server_launcher.is_port_in_use(port):
        print("复用已运行的 duck-server (端口 %d)，直接打开浏览器: %s" % (port, url))
        return 0 if (args.no_browser or _open_browser(url)) else 1

    _server_process = server_launcher.start_server(port, server_script, cwd=tool_dir)
    if _server_process is None:
        if server_launcher.is_port_in_use(port):
            print("复用已运行的 duck-server (端口 %d)，直接打开浏览器: %s" % (port, url))
            return 0 if (args.no_browser or _open_browser(url)) else 1
        return 1

    if not args.no_browser and not _open_browser(url):
        server_launcher.stop_server(_server_process)
        _server_process = None
        return 1

    print("提醒页面地址: " + url)
    print("数据文件: " + resolve_remind_path())
    print("按 Ctrl+C 停止服务")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止提醒 Web 服务...")
        server_launcher.stop_server(_server_process)
        _server_process = None
        print("服务已停止")
    return 0


def cmd_stop(args: argparse.Namespace) -> None:
    stop_daemon(verbose=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="命令行提醒工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=("示例:\n"
                "  duck-remind add +5m 开会            # 5 分钟后提醒\n"
                "  duck-remind add 14:30 喝水           # 今天 14:30 提醒\n"
                "  duck-remind add 2026-07-15 14:30 提交周报 --snooze 10\n"
                "  duck-remind list                     # 列出待提醒(含 ID)\n"
                "  duck-remind done 3                   # 标记完成\n"
                "  duck-remind snooze 3 10              # 推迟 10 分钟\n"
                "  duck-remind remove 3                 # 删除 ID 为 3 的提醒\n"
                "  duck-remind web                      # 启动 Web 页面(支持浏览器通知)\n"
                "  duck-remind stop                     # 关闭后台守护进程\n"
                "各子命令加 -h 可查看详细时间格式与参数, 如: duck-remind.py add -h"))
    sub = parser.add_subparsers(dest="command")

    p_add = sub.add_parser(
        "add", help="设置提醒",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=("设置提醒。\n"
                     "时间格式:\n"
                     "  相对: +10s / +5m / +1h / +1d / 5分钟     (数字+单位)\n"
                     "  绝对: 14:30 / 2026-07-15 14:30 / 2026/07/15 14:30 / 2026-07-15T14:30\n"
                     "示例:\n"
                     "  duck-remind.py add +5m 开会\n"
                     "  duck-remind.py add 14:30 喝水\n"
                     "  duck-remind.py add 2026-07-15 14:30 提交周报 --snooze 10"))
    p_add.add_argument("time", help="提醒时间(支持相对 +5m / 绝对 14:30 等, 详见命令说明)")
    p_add.add_argument("message", help="提醒文案")
    p_add.add_argument("--snooze", type=int, default=DEFAULT_SNOOZE_MIN,
                       help="稍后提醒推迟分钟数(默认 %d)" % DEFAULT_SNOOZE_MIN)
    p_add.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_add.set_defaults(func=cmd_add)

    p_list = sub.add_parser("list", aliases=["ls"], help="列出提醒")
    p_list.add_argument("--all", action="store_true", help="包含已完成的提醒")
    p_list.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_list.set_defaults(func=cmd_list)

    p_done = sub.add_parser("done", help="标记提醒完成")
    p_done.add_argument("id", type=int, help="提醒 ID")
    p_done.set_defaults(func=cmd_done)

    p_snooze = sub.add_parser("snooze", help="稍后提醒")
    p_snooze.add_argument("id", type=int, help="提醒 ID")
    p_snooze.add_argument("minutes", type=int, nargs="?", default=None,
                          help="推迟分钟数(默认沿用该提醒的设置)")
    p_snooze.set_defaults(func=cmd_snooze)

    p_rm = sub.add_parser(
        "remove", aliases=["rm"], help="删除提醒",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=("删除指定 ID 的提醒。\n"
                     "示例:\n"
                     "  duck-remind.py list     # 先查看提醒列表与 ID\n"
                     "  duck-remind.py remove 3  # 删除 ID 为 3 的提醒"))
    p_rm.add_argument("id", type=int, help="提醒 ID(可用 list 命令查看)")
    p_rm.set_defaults(func=cmd_remove)

    p_clear = sub.add_parser("clear", help="清空提醒")
    p_clear.add_argument("--done", action="store_true", help="仅清空已完成")
    p_clear.set_defaults(func=cmd_clear)

    p_web = sub.add_parser("web", help="打开 Web 页面（复用 duck-server，支持浏览器通知）")
    p_web.add_argument("--port", "-p", type=int, default=None,
                       help="HTTP 端口 (优先级: 参数 > %s > 默认值 %d)" % (
                           PORT_ENV_VAR, DEFAULT_PORT))
    p_web.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    p_web.set_defaults(func=cmd_web)

    p_status = sub.add_parser("status", help="查看服务与通知模式")
    p_status.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_status.set_defaults(func=cmd_status)

    p_daemon = sub.add_parser("daemon", help="后台调度(内部)")
    p_daemon.set_defaults(func=lambda a: run_daemon())

    p_stop = sub.add_parser("stop", help="关闭后台守护进程")
    p_stop.set_defaults(func=cmd_stop)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        result = args.func(args)
        return int(result) if result is not None else 0
    except RemindError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
