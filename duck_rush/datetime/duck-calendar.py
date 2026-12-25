# -*- coding:utf-8 -*-
# @author xupingmao <578749341@qq.com>
# @since 2026/07/19
# @modified 2026/12/25
'''
命令行日历工具 (duck-calendar) —— 展示与管理日程

用法:
    python duck-calendar.py add <日期> <标题> [--time 时:分] [--desc 说明] [--location 地点]
    python duck-calendar.py list [--date 日期 | --month 年月 | --upcoming [N] | --all]
    python duck-calendar.py show [YYYY-MM | YYYY-MM-DD]       查看月历(标注有日程的日期)
    python duck-calendar.py today                                    查看今天日程
    python duck-calendar.py update <id> [--date ..] [--time ..] [--title ..] [--desc ..] [--location ..]
    python duck-calendar.py delete <id>                            删除日程
    python duck-calendar.py web [--port 3000] [--no-browser]      打开 Web 日历界面

日期格式:
    today / tomorrow
    YYYY-MM-DD / YYYY/MM/DD / YYYY.MM.DD
    MM-DD / MM/DD            (取当前年)

数据:
    所有日程以 SQLite 存储于 ~/.duck-rush/data/duck-calendar/calendar.db
    (可用 DUCK_CALENDAR_DB 覆盖; 旧版 data/calendar/calendar.db 会自动迁移)
    Web 页面与 CLI 共用 duck_utils.server.calendar_util 数据层
    端口优先级: --port > 环境变量 DUCK_SERVER_PORT > 默认值 8000 (与 duck-server 一致)
'''
import os
import re
import sys
import argparse
import calendar
import platform
import subprocess
import time
from typing import Any, Optional, Sequence

try:
    from duck_utils.server import server_launcher
    from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port
    from duck_utils.server.calendar_util import (
        CalendarDao, CalendarError, CalendarEvent,
        parse_date, parse_month, resolve_calendar_path, today_str,
    )
except ImportError:
    sys.stderr.write("无法导入 duck_utils 模块, 请先执行 `python install.py` 安装后重试。\n")
    sys.exit(1)

_server_process: Optional[subprocess.Popen[Any]] = None


# ---------------------------------------------------------------------------
# 展示
# ---------------------------------------------------------------------------
def _disp_width(s: str) -> int:
    """按东亚全角宽度计算字符串的显示列数 (CJK/全角=2, 其余=1)"""
    from unicodedata import east_asian_width
    w = 0
    for ch in s:
        w += 2 if east_asian_width(ch) in ("F", "W") else 1
    return w


def _pad(s: str, width: int, align: str = "left") -> str:
    """按显示宽度把字符串补空格到指定列宽, 支持中文全角对齐"""
    gap = width - _disp_width(s)
    if gap < 0:
        gap = 0
    if align == "right":
        return " " * gap + s
    if align == "center":
        left = gap // 2
        return " " * left + s + " " * (gap - left)
    return s + " " * gap


# 月历每格显示列宽(全角表头占 2 列, 补 1 空格凑成 3)
CELL_W = 3
WEEK_HDR = ["一", "二", "三", "四", "五", "六", "日"]


def _print_event(ev: CalendarEvent, title_w: int = 20) -> None:
    when = ev.date + (" " + ev.time if ev.time else "")
    when = _pad(when, 16)
    title = _pad(ev.title, title_w)
    loc = (" @%s" % ev.location) if ev.location else ""
    desc = ("  - %s" % ev.description) if ev.description else ""
    print("[%d] %s  %s%s%s" % (ev.id, when, title, loc, desc))


def show_month(year: int, month: int) -> None:
    """打印月历, 有日程的日期以 * 标注, 并在下方列出本月日程"""
    with CalendarDao() as dao:
        events = dao.list_by_month(year, month)
    event_days = set()
    for e in events:
        try:
            event_days.add(int(e.date.split("-")[2]))
        except (IndexError, ValueError):
            pass

    cal = calendar.monthcalendar(year, month)
    print("")
    print("      %d 年 %d 月" % (year, month))
    # 表头每格固定 CELL_W 列宽, 与下方日期格对齐
    print("  " + " ".join(_pad(h, CELL_W, align="right") for h in WEEK_HDR))
    for week in cal:
        cells = []
        for day in week:
            if day == 0:
                cells.append(_pad("", CELL_W))
            else:
                txt = str(day) + ("*" if day in event_days else "")
                cells.append(_pad(txt, CELL_W, align="right"))
        print("  " + " ".join(cells))
    print("  (* 表示该日有日程)")
    print("")
    if events:
        # 标题列宽按本月最长标题自适应, 使列表也对齐
        title_w = max([_disp_width(e.title) for e in events] + [20])
        print("本月日程 (%d 条):" % len(events))
        for e in events:
            _print_event(e, title_w=title_w)
    else:
        print("本月暂无日程")


# ---------------------------------------------------------------------------
# Web 界面
# ---------------------------------------------------------------------------
def _tool_dir() -> str:
    """返回 web-tools 目录（页面与 WSGI 脚本所在目录）。"""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web-tools")


def _open_browser(url: str) -> bool:
    """跨平台打开浏览器。"""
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
    """复用 duck-server 打开日历 Web 页面（端口未监听时按 duck-server 规则拉起）。"""
    global _server_process
    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/calendar/calendar.html" % port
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

    print("日历页面地址: " + url)
    print("数据文件: " + resolve_calendar_path())
    print("按 Ctrl+C 停止服务")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止日历 Web 服务...")
        server_launcher.stop_server(_server_process)
        _server_process = None
        print("服务已停止")
    return 0


# ---------------------------------------------------------------------------
# CLI 子命令
# ---------------------------------------------------------------------------
def cmd_add(args: argparse.Namespace) -> None:
    ev = CalendarEvent(
        date=parse_date(args.date),
        title=args.title,
        time=(args.time or ""),
        description=(args.desc or ""),
        location=(args.location or ""),
        created_time=time.time(),
    )
    with CalendarDao() as dao:
        ev = dao.add(ev)
    print("已添加日程 #%d: %s %s" % (ev.id, ev.date, ev.title))


def cmd_list(args: argparse.Namespace) -> None:
    with CalendarDao() as dao:
        if args.all:
            items = dao.list_all()
        elif args.month:
            y, m = parse_month(args.month)
            items = dao.list_by_month(y, m)
        elif args.date:
            items = dao.list_by_date(parse_date(args.date))
        elif args.upcoming is not None:
            n = args.upcoming if args.upcoming > 0 else 10
            items = dao.list_upcoming(today_str(), limit=n)
        else:
            items = dao.list_by_date(today_str())

    if not items:
        print("没有日程")
        return
    print("共 %d 条日程:" % len(items))
    for e in items:
        _print_event(e)


def cmd_show(args: argparse.Namespace) -> None:
    target = (args.target or "").strip()
    if re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}$", target):
        d = parse_date(target)
        y, m = int(d[:4]), int(d[5:7])
    else:
        y, m = parse_month(target)
    show_month(y, m)


def cmd_today(args: argparse.Namespace) -> None:
    with CalendarDao() as dao:
        items = dao.list_by_date(today_str())
    if not items:
        print("今天没有日程")
        return
    print("今日日程 (%s):" % today_str())
    for e in items:
        _print_event(e)


def cmd_update(args: argparse.Namespace) -> None:
    changes = {}
    if args.date:
        changes["date"] = parse_date(args.date)
    if args.time is not None:
        changes["time"] = args.time
    if args.title:
        changes["title"] = args.title
    if args.desc is not None:
        changes["description"] = args.desc
    if args.location is not None:
        changes["location"] = args.location
    if not changes:
        print("没有任何修改")
        return
    with CalendarDao() as dao:
        ok = dao.update(args.id, **changes)
    if ok:
        print("已更新日程 #%d" % args.id)
    else:
        print("未找到日程 #%d" % args.id)


def cmd_delete(args: argparse.Namespace) -> None:
    with CalendarDao() as dao:
        ok = dao.delete(args.id)
    if ok:
        print("已删除日程 #%d" % args.id)
    else:
        print("未找到日程 #%d" % args.id)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="命令行日历工具 (展示与管理日程)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=("示例:\n"
                 "  duck-calendar.py add 2026-07-20 团队周会 --time 14:30 --location 会议室A\n"
                 "  duck-calendar.py add today 健身 --time 19:00\n"
                 "  duck-calendar.py list --upcoming        # 查看未来日程\n"
                 "  duck-calendar.py show 2026-07          # 查看 7 月月历\n"
                 "  duck-calendar.py today                 # 查看今天\n"
                 "  duck-calendar.py update 3 --time 15:00  # 修改 ID=3 的时间\n"
                 "  duck-calendar.py delete 3              # 删除 ID=3\n"
                 "  duck-calendar.py web                   # 打开 Web 日历界面"))
    sub = parser.add_subparsers(dest="command")

    p_add = sub.add_parser("add", help="添加日程",
                           formatter_class=argparse.RawDescriptionHelpFormatter,
                           description=("添加日程。\n"
                                        "日期格式: today / 2026-07-20 / 07-20 等\n"
                                        "示例:\n"
                                        "  duck-calendar.py add 2026-07-20 团队周会 --time 14:30 --location 会议室A\n"
                                        "  duck-calendar.py add today 健身 --time 19:00"))
    p_add.add_argument("date", help="日期(支持 today / 2026-07-20 / 07-20)")
    p_add.add_argument("title", help="日程标题")
    p_add.add_argument("--time", default="", help="时间 HH:MM (可选)")
    p_add.add_argument("--desc", default="", help="说明 (可选)")
    p_add.add_argument("--location", default="", help="地点 (可选)")
    p_add.set_defaults(func=cmd_add)

    p_list = sub.add_parser("list", help="列出日程",
                            formatter_class=argparse.RawDescriptionHelpFormatter,
                            description=("列出日程。默认列出今天; 可用以下选项筛选:\n"
                                         "  --date 指定某天  --month 指定某月  --upcoming [N] 未来 N 条  --all 全部"))
    p_list.add_argument("--date", help="按日期筛选 (如 2026-07-20)")
    p_list.add_argument("--month", help="按月份筛选 (如 2026-07)")
    p_list.add_argument("--upcoming", nargs="?", type=int, const=10, default=None,
                        help="列出从今天起未来的日程, 可跟数量(默认 10)")
    p_list.add_argument("--all", action="store_true", help="列出全部日程")
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="查看月历(标注有日程的日期)",
                            formatter_class=argparse.RawDescriptionHelpFormatter,
                            description=("查看月历, 有日程的日期以 * 标注。\n"
                                         "示例: duck-calendar.py show 2026-07"))
    p_show.add_argument("target", nargs="?", default="",
                        help="年月(如 2026-07)或日期(如 2026-07-20), 缺省为当前月")
    p_show.set_defaults(func=cmd_show)

    p_today = sub.add_parser("today", help="查看今天日程")
    p_today.set_defaults(func=cmd_today)

    p_upd = sub.add_parser("update", help="修改日程",
                            formatter_class=argparse.RawDescriptionHelpFormatter,
                            description=("修改指定 ID 的日程, 仅更新给定的字段。\n"
                                         "示例: duck-calendar.py update 3 --time 15:00 --title 改个名"))
    p_upd.add_argument("id", type=int, help="日程 ID(可用 list 查看)")
    p_upd.add_argument("--date", help="新日期")
    p_upd.add_argument("--time", help="新时间 HH:MM")
    p_upd.add_argument("--title", help="新标题")
    p_upd.add_argument("--desc", help="新说明")
    p_upd.add_argument("--location", help="新地点")
    p_upd.set_defaults(func=cmd_update)

    p_del = sub.add_parser("delete", help="删除日程",
                           formatter_class=argparse.RawDescriptionHelpFormatter,
                           description=("删除指定 ID 的日程。\n"
                                        "示例: duck-calendar.py list    # 先查看 ID\n"
                                        "       duck-calendar.py delete 3"))
    p_del.add_argument("id", type=int, help="日程 ID(可用 list 查看)")
    p_del.set_defaults(func=cmd_delete)

    p_web = sub.add_parser("web", help="打开 Web 日历界面",
                           formatter_class=argparse.RawDescriptionHelpFormatter,
                           description=("启动/复用 duck-server 并在浏览器打开日历页面。\n"
                                        "端口优先级: --port > 环境变量 %s > 默认值 %d\n"
                                        "示例: duck-calendar.py web --port 3000" % (PORT_ENV_VAR, DEFAULT_PORT)))
    p_web.add_argument("--port", "-p", type=int, default=None,
                       help="HTTP 端口 (默认继承 %s 或 %d)" % (PORT_ENV_VAR, DEFAULT_PORT))
    p_web.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")
    p_web.set_defaults(func=cmd_web)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        result = args.func(args)
        return int(result or 0)
    except CalendarError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(main())
