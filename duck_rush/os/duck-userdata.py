#!/usr/bin/env python3
"""管理 duck-rush 的用户数据（CLI 端，Web 界面用 ``duck-userdata web``）。

数据根目录默认为 ``~/.duck-rush/data``，可用 ``DUCK_USERDATA_ROOT`` 覆盖。

Usage:
    duck-userdata [overview] [--json] [--sort size|name|time]   查看各命令数据概览（默认）
    duck-userdata list [PATH] [--json]                          浏览目录内容
    duck-userdata show PATH [--lines N] [--json]                安全预览文件（文本/JSON/CSV/SQLite）
    duck-userdata search KEYWORD [--content] [--path DIR]       按文件名或内容搜索
    duck-userdata edit PATH (--content TEXT | --file F | --stdin)  编辑文本类数据文件
    duck-userdata backup [PATH...] [-o FILE] [--json]           打包备份（默认整个 data 目录）
    duck-userdata restore ZIP [--cmd CMD]... [--no-overwrite] [--yes]  从备份恢复
    duck-userdata delete PATH --yes                             删除指定文件或命令目录
    duck-userdata web [--port N] [--no-browser]                 打开 Web 管理界面
    duck-userdata -h | --help                                   显示帮助

Options:
    --json            以 JSON 格式输出结果
    --sort FIELD      概览排序字段：size（默认）/ name / time
    --lines N         预览行数上限（默认 200，最大 500）
    --content         搜索文本内容（默认仅匹配文件名）
    --path DIR        搜索起始目录（相对数据根目录）
    --limit N         搜索结果上限（默认 200）
    --out FILE        备份 ZIP 输出路径（默认 ~/.duck-rush/backup-时间戳.zip）
    --cmd CMD         恢复时仅恢复指定命令目录，可重复指定
    --no-overwrite    恢复时遇到已存在文件则报错，不覆盖
    --yes             删除/恢复的显式确认开关
    --port N          HTTP 端口（默认继承 DUCK_SERVER_PORT 或 8000）
    --no-browser      只启动服务，不打开浏览器

Examples:
    duck-userdata
    duck-userdata list duck-todo
    duck-userdata show duck-todo/todos.json --lines 50
    duck-userdata search calendar --content
    duck-userdata backup duck-todo duck-calendar -o ~/my-backup.zip
    duck-userdata restore ~/my-backup.zip --cmd duck-todo --yes
    duck-userdata delete duck-todo/old.json --yes
    duck-userdata web
"""

import argparse
import datetime
import json
import os
import platform
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence

try:
    from duck_utils.server import server_launcher
    from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port
    from duck_utils.server.userdata_util import (
        UserDataError, backup, browse, format_size, overview, preview, remove,
        restore, search, write_text,
    )
except ImportError:
    sys.stderr.write("无法导入 duck_utils 模块, 请先执行 `python install.py` 安装后重试。\n")
    sys.exit(1)


def _fmt_time(ts: float) -> str:
    try:
        return datetime.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError, OverflowError):
        return "-"


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    """按东亚全角宽度对齐输出终端表格。"""
    from unicodedata import east_asian_width

    def width(text: str) -> int:
        return sum(2 if east_asian_width(ch) in ("F", "W") else 1 for ch in text)

    matrix = [list(headers)] + [list(row) for row in rows]
    widths = [max(width(row[i]) for row in matrix) for i in range(len(headers))]

    def pad(text: str, col: int) -> str:
        return text + " " * max(0, widths[col] - width(text))

    for idx, row in enumerate(matrix):
        print("  ".join(pad(cell, i).rstrip() for i, cell in enumerate(row)).rstrip())
        if idx == 0:
            print("  ".join("-" * w for w in widths))


def cmd_overview(args: argparse.Namespace) -> int:
    """输出数据根目录与命令目录统计。"""
    info = overview()
    if args.json:
        _print_json(info)
        return 0
    print("用户数据根目录: %s%s" % (info["root"], "（环境变量覆盖）" if info["env_overridden"] else ""))
    print("总计: %d 个命令目录 · %d 个文件 · %d 个子目录 · %s"
          % (info["command_count"], info["total_files"], info["total_dirs"],
             format_size(info["total_bytes"])))
    if info["bin_count"]:
        print("已安装命令包装脚本: %d 个" % info["bin_count"])
    items = list(info["commands"])
    if args.sort == "name":
        items.sort(key=lambda x: x["name"].lower())
    elif args.sort == "time":
        items.sort(key=lambda x: -x["mtime"])
    if not items and not info["loose_files"]:
        print("（暂无数据）")
        return 0
    print("")
    _table(["命令目录", "大小", "文件", "子目录", "最近修改"],
           [[item["name"], format_size(item["size"]), str(item["file_count"]),
             str(item["dir_count"]), _fmt_time(item["mtime"])] for item in items])
    for loose in info["loose_files"]:
        print("根目录文件: %s (%s)" % (loose["name"], format_size(loose["size"])))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    """列出目录内容。"""
    result = browse(args.path or "", limit=args.limit or 500)
    if args.json:
        _print_json(result)
        return 0
    print("目录: %s（%d 项）" % (result["path"] or "/", result["total"]))
    rows = []
    for item in result["entries"]:
        size = "-" if item["is_dir"] else format_size(item["size"])
        if item["is_dir"] and item["dir_size"]:
            size = format_size(item["dir_size"]) + " (目录)"
        rows.append([
            "DIR " if item["is_dir"] else item["kind"].upper(),
            size,
            _fmt_time(item["mtime"]),
            item["path"],
        ])
    if rows:
        _table(["类型", "大小", "修改时间", "相对路径"], rows)
    else:
        print("（空目录）")
    if result["truncated"]:
        print("... 结果已截断，仅显示前 %d 项" % len(result["entries"]))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    """预览文件内容。"""
    result = preview(args.path, lines=args.lines or 200)
    if args.json:
        _print_json(result)
        return 0
    fmt = result.get("format")
    print("文件: %s  |  %s  |  %s"
          % (result["path"], format_size(result["size"]), _fmt_time(result["mtime"])))
    if fmt == "too_large" or fmt == "binary":
        print(result.get("message", "无法预览"))
        return 0
    if fmt == "sqlite":
        tables = result.get("tables", [])
        if not tables:
            print("（空数据库）")
            return 0
        for table in tables:
            print("\n[表] %s (%s) · %s 行" % (table["name"], table.get("type", ""),
                                              table.get("row_count", 0)))
            if table.get("error"):
                print("  错误: %s" % table["error"])
                continue
            cols = table.get("columns", [])
            rows = [[("NULL" if cell is None else str(cell)) for cell in row]
                    for row in table.get("rows", [])]
            if cols or rows:
                _table(cols or ["列"], rows)
        return 0
    print("编码: %s  |  行数: %d%s"
          % (result.get("encoding", "-"), result.get("line_count", 0),
             "（已截断）" if result.get("truncated") else ""))
    if fmt == "json":
        print(json.dumps(result.get("parsed"), ensure_ascii=False, indent=2, default=str))
        return 0
    if fmt == "jsonl":
        for idx, rec in enumerate(result.get("records", []), start=1):
            print("--- 第 %d 条 ---" % idx)
            print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))
        return 0
    for idx, line in enumerate(result.get("lines", []), start=1):
        print("%4d | %s" % (idx, line))
    if result.get("truncated"):
        print("... 使用 --lines 增加显示行数（上限 500）")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    """按文件名或内容搜索。"""
    result = search(args.keyword, content=args.content, rel_path=args.path or "",
                    limit=args.limit or 200)
    if args.json:
        _print_json(result)
        return 0
    print("搜索: %s（%s，扫描 %d 个文件）"
          % (args.keyword, "文件名 + 内容" if args.content else "仅文件名", result["visited"]))
    if not result["matches"]:
        print("（无匹配）")
        return 0
    rows = []
    for item in result["matches"]:
        detail = ""
        if item.get("match_type") == "content":
            detail = "L%s: %s" % (item.get("line"), item.get("snippet", ""))
        rows.append([item["path"], item["kind"].upper(), format_size(item["size"]), detail])
    _table(["路径", "类型", "大小", "匹配内容"], rows)
    if result["truncated"]:
        print("... 结果已截断")
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    """编辑文本类用户数据文件。"""
    if args.content is not None:
        content = args.content
    elif args.file:
        with open(os.path.expanduser(args.file), "r", encoding="utf-8") as fp:
            content = fp.read()
    elif args.stdin:
        content = sys.stdin.read()
    else:
        raise UserDataError("请通过 --content / --file / --stdin 提供新内容")
    result = write_text(args.path, content, expected_mtime=args.expected_mtime)
    if args.json:
        _print_json(result)
    else:
        print("已保存 %s（%s）" % (result["path"], format_size(result["size"])))
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    """打包备份指定路径或整个数据目录。"""
    result = backup(args.paths or None, args.out)
    if args.json:
        _print_json(result)
    else:
        print("备份完成: %s" % result["path"])
        print("目标: %s · 条目: %d · 原始大小: %s · 压缩包: %s"
              % (", ".join(result["targets"]) or "整个 data 目录", result["entries"],
                 format_size(result["bytes"]), format_size(result["size"])))
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    """从备份 ZIP 恢复。"""
    if not args.yes:
        raise UserDataError("恢复会写入用户数据目录，请追加 --yes 确认")
    result = restore(args.zip, targets=args.cmd or None, overwrite=not args.no_overwrite)
    if args.json:
        _print_json(result)
    else:
        print("恢复完成: %d 个文件 · %s · 命令目录: %s"
              % (result["extracted"], format_size(result["bytes"]),
                 ", ".join(result["commands"]) or "（无）"))
        if result["skipped"]:
            print("跳过 %d 个未选中条目" % result["skipped"])
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    """删除文件或命令目录。"""
    if not args.yes:
        raise UserDataError("删除用户数据不可撤销，请追加 --yes 确认；可先用 `duck-userdata show` 核对")
    result = remove(args.path)
    if args.json:
        _print_json(result)
    else:
        print("已删除 %s（%s · %s）"
              % (result["path"], "目录" if result["is_dir"] else "文件",
                 format_size(result["removed_bytes"])))
    return 0


def _tool_dir() -> str:
    """返回 web-tools 目录。"""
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
    except (OSError, subprocess.CalledProcessError) as exc:
        print("无法打开浏览器: %s" % exc, file=sys.stderr)
        return False
    return True


def cmd_web(args: argparse.Namespace) -> int:
    """复用 duck-server 打开用户数据 Web 管理界面。"""
    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/userdata.html" % port
    tool_dir = _tool_dir()
    server_script = os.path.join(tool_dir, "duck-server.py")

    if server_launcher.is_port_in_use(port):
        print("复用已运行的 duck-server (端口 %d)，直接打开浏览器: %s" % (port, url))
        return 0 if (args.no_browser or _open_browser(url)) else 1

    proc = server_launcher.start_server(port, server_script, cwd=tool_dir)
    if proc is None:
        if server_launcher.is_port_in_use(port):
            print("复用已运行的 duck-server (端口 %d)，直接打开浏览器: %s" % (port, url))
            return 0 if (args.no_browser or _open_browser(url)) else 1
        return 1
    if not args.no_browser and not _open_browser(url):
        server_launcher.stop_server(proc)
        return 1

    print("用户数据管理地址: " + url)
    print("按 Ctrl+C 停止服务")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止 Web 服务...")
        server_launcher.stop_server(proc)
        print("服务已停止")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog="duck-userdata",
        description="管理 duck-rush 用户数据（CLI + Web 界面）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Examples:")[-1].strip(),
    )
    sub = parser.add_subparsers(dest="command")

    p_ov = sub.add_parser("overview", aliases=["stats"], help="查看数据概览（默认）")
    p_ov.add_argument("--json", action="store_true", help="JSON 输出")
    p_ov.add_argument("--sort", choices=("size", "name", "time"), default="size", help="排序字段")
    p_ov.set_defaults(func=cmd_overview)

    p_ls = sub.add_parser("list", aliases=["ls"], help="浏览目录内容")
    p_ls.add_argument("path", nargs="?", default="", help="相对数据根目录的路径")
    p_ls.add_argument("--limit", type=int, default=500, help="最多显示条目数")
    p_ls.add_argument("--json", action="store_true", help="JSON 输出")
    p_ls.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", aliases=["cat"], help="安全预览文件")
    p_show.add_argument("path", help="相对数据根目录的文件路径")
    p_show.add_argument("--lines", type=int, default=200, help="最多显示行数（默认 200）")
    p_show.add_argument("--json", action="store_true", help="输出完整预览 JSON")
    p_show.set_defaults(func=cmd_show)

    p_search = sub.add_parser("search", aliases=["find"], help="搜索文件名或内容")
    p_search.add_argument("keyword", help="关键字（不区分大小写）")
    p_search.add_argument("--content", action="store_true", help="同时搜索文本内容")
    p_search.add_argument("--path", default="", help="搜索起始目录")
    p_search.add_argument("--limit", type=int, default=200, help="结果上限")
    p_search.add_argument("--json", action="store_true", help="JSON 输出")
    p_search.set_defaults(func=cmd_search)

    p_edit = sub.add_parser("edit", help="编辑文本类数据文件")
    p_edit.add_argument("path", help="相对数据根目录的文件路径")
    p_edit.add_argument("--content", default=None, help="新内容")
    p_edit.add_argument("--file", default=None, help="从本地文件读取新内容")
    p_edit.add_argument("--stdin", action="store_true", help="从标准输入读取新内容")
    p_edit.add_argument("--expected-mtime", type=float, default=None, help="冲突检测：原文件 mtime")
    p_edit.add_argument("--json", action="store_true", help="JSON 输出")
    p_edit.set_defaults(func=cmd_edit)

    p_bak = sub.add_parser("backup", help="打包备份")
    p_bak.add_argument("paths", nargs="*", help="要备份的命令目录或文件（省略则备份全部）")
    p_bak.add_argument("-o", "--out", default=None, help="ZIP 输出路径")
    p_bak.add_argument("--json", action="store_true", help="JSON 输出")
    p_bak.set_defaults(func=cmd_backup)

    p_res = sub.add_parser("restore", help="从备份 ZIP 恢复")
    p_res.add_argument("zip", help="备份 ZIP 文件路径")
    p_res.add_argument("--cmd", action="append", default=[], help="仅恢复指定顶层命令目录，可重复")
    p_res.add_argument("--no-overwrite", action="store_true", help="遇到已存在文件则报错")
    p_res.add_argument("--yes", action="store_true", help="显式确认恢复")
    p_res.add_argument("--json", action="store_true", help="JSON 输出")
    p_res.set_defaults(func=cmd_restore)

    p_del = sub.add_parser("delete", aliases=["rm"], help="删除文件或命令目录")
    p_del.add_argument("path", help="相对数据根目录的路径")
    p_del.add_argument("--yes", action="store_true", help="显式确认删除")
    p_del.add_argument("--json", action="store_true", help="JSON 输出")
    p_del.set_defaults(func=cmd_delete)

    p_web = sub.add_parser("web", help="打开 Web 管理界面")
    p_web.add_argument("--port", "-p", type=int, default=None,
                       help="HTTP 端口（默认继承 %s 或 %d）" % (PORT_ENV_VAR, DEFAULT_PORT))
    p_web.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")
    p_web.set_defaults(func=cmd_web)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args_list: List[str] = list(sys.argv[1:] if argv is None else argv)
    known = ("overview", "stats", "list", "ls", "show", "cat", "search", "find",
             "edit", "backup", "restore", "delete", "rm", "web")
    if args_list and not args_list[0].startswith("-") and args_list[0] not in known:
        args_list.insert(0, "overview")
    args = parser.parse_args(args_list)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except (UserDataError, OSError) as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(main())
