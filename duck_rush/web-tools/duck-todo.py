#!/usr/bin/env python3
"""duck-todo — 待办清单：启动 Web 页面，或通过 CLI 查看与修改待办。

Web 页面与 CLI 共用 ``duck_utils.server.todo_util.TodoStore`` 持久化数据，
Web 页面通过 WSGI 接口 ``/api/wsgi/todo.py`` 读写同一份数据。

Usage:
    duck-todo                            # 启动 Web 页面（复用 duck-server，默认端口 8000）
    duck-todo web [--port 3000] [--no-browser]
    duck-todo list [--todo|--done|--all] [-q KEYWORD] [--priority P] [--json]
    duck-todo add "任务内容" [--priority high|normal|low] [--tag 工作 --tag 紧急]
    duck-todo done ID [ID ...]           # 标记完成
    duck-todo undone ID [ID ...]         # 标记未完成
    duck-todo edit ID [--title T] [--priority P] [--tag TAG ...]
                      [--clear-tags] [--done|--undone]
    duck-todo delete ID [ID ...]         # 删除（别名 rm）
    duck-todo clear [--done]             # 清空全部，或仅清空已完成
    duck-todo projects                   # 列出项目（ID / 名称 / 状态 / 任务数）
    duck-todo project-rename 旧名或ID 新名 # 重命名项目（别名 rename-project）
    duck-todo stats                      # 显示统计

端口优先级：--port > 环境变量 DUCK_SERVER_PORT > 默认值 8000（与 duck-server 一致）。
数据文件：~/.duck-rush/data/duck-todo/todos.json（可用 DUCK_TODO_FILE 覆盖）。
"""

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence

from duck_utils.server import server_launcher
from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port
from duck_utils.server.todo_util import (
    PRIORITIES, TODO_COMMAND, TodoError, TodoStore, resolve_todo_path,
)

_server_process: Optional[subprocess.Popen[Any]] = None


def _tool_dir() -> str:
    """返回 web-tools 目录（页面与 WSGI 脚本所在目录）。"""
    return os.path.dirname(os.path.abspath(__file__))


def _server_script() -> str:
    """返回通用 HTTP 服务入口脚本。"""
    return os.path.join(_tool_dir(), "duck-server.py")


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
    """复用 duck-server 打开 todo 页面（端口未监听时按 duck-server 规则拉起）。"""
    global _server_process
    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/todo/pc.html" % port

    if server_launcher.is_port_in_use(port):
        print("复用已运行的 duck-server (端口 %d)，直接打开浏览器: %s" % (port, url))
        return 0 if (args.no_browser or _open_browser(url)) else 1

    _server_process = server_launcher.start_server(
        port, _server_script(), cwd=_tool_dir()
    )
    if _server_process is None:
        if server_launcher.is_port_in_use(port):
            print("复用已运行的 duck-server (端口 %d)，直接打开浏览器: %s" % (port, url))
            return 0 if (args.no_browser or _open_browser(url)) else 1
        return 1

    if not args.no_browser and not _open_browser(url):
        server_launcher.stop_server(_server_process)
        _server_process = None
        return 1

    print("Todo 页面地址: " + url)
    print("数据文件: " + resolve_todo_path())
    print("按 Ctrl+C 停止服务")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止 Todo 服务...")
        server_launcher.stop_server(_server_process)
        _server_process = None
        print("服务已停止")
    return 0


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _format_item(item: Dict[str, Any]) -> str:
    """把单条待办格式化为终端可读行。"""
    mark = "✓" if item.get("done") else "○"
    priority = str(item.get("priority", "normal"))
    tag_text = " ".join("#" + str(tag) for tag in item.get("tags", []))
    parts = ["[%s] %s %s" % (item.get("id"), mark, item.get("title"))]
    if priority != "normal":
        parts.append("(%s)" % priority)
    if tag_text:
        parts.append(tag_text)
    return "  ".join(parts)


def cmd_list(args: argparse.Namespace) -> int:
    """列出待办。"""
    status = "todo" if args.todo else ("done" if args.done else "all")
    store = TodoStore()
    items = store.list_items(
        status=status, query=args.query or "", priority=args.priority
    )
    if args.json:
        _print_json({"items": items, "stats": store.stats()})
        return 0
    if not items:
        print("暂无待办事项")
        return 0
    for item in items:
        print(_format_item(item))
    stats = store.stats()
    print("--- 共 %d 条：待办 %d，已完成 %d ---" % (
        stats["total"], stats["todo"], stats["done"]
    ))
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    """新增待办。"""
    item = TodoStore().add_item(
        " ".join(args.title), priority=args.priority, tags=args.tag
    )
    if args.json:
        _print_json(item)
    else:
        print("已添加 %s" % _format_item(item))
    return 0


def cmd_done(args: argparse.Namespace) -> int:
    """标记一条或多条待办为完成。"""
    store = TodoStore()
    results = [store.update_item(item_id, done=True) for item_id in args.ids]
    if args.json:
        _print_json(results)
    else:
        for item in results:
            print("已完成 %s" % _format_item(item))
    return 0


def cmd_undone(args: argparse.Namespace) -> int:
    """标记一条或多条待办为未完成。"""
    store = TodoStore()
    results = [store.update_item(item_id, done=False) for item_id in args.ids]
    if args.json:
        _print_json(results)
    else:
        for item in results:
            print("已恢复 %s" % _format_item(item))
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    """修改待办标题、优先级、标签或完成状态。"""
    tags: Optional[List[str]] = None
    if args.clear_tags:
        tags = []
    elif args.tag:
        tags = args.tag
    done: Any = True if args.done else (False if args.undone else None)
    item = TodoStore().update_item(
        args.id,
        title=" ".join(args.title) if args.title else None,
        done=done,
        priority=args.priority,
        tags=tags,
    )
    if args.json:
        _print_json(item)
    else:
        print("已更新 %s" % _format_item(item))
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    """删除一条或多条待办。"""
    store = TodoStore()
    deleted = [item_id for item_id in args.ids if store.delete_item(item_id)]
    if args.json:
        _print_json({"deleted": len(deleted), "ids": deleted})
    else:
        print("已删除 %d 条: %s" % (len(deleted), ", ".join(deleted)))
    return 0


def cmd_clear(args: argparse.Namespace) -> int:
    """清空待办，或仅清空已完成。"""
    count = TodoStore().clear_items(done_only=args.done)
    if args.json:
        _print_json({"deleted": count})
    else:
        scope = "已完成" if args.done else "全部"
        print("已清空 %s %d 条待办" % (scope, count))
    return 0


def cmd_projects(args: argparse.Namespace) -> int:
    """列出项目 ID、名称、状态与任务数。"""
    projects = TodoStore().get_projects()
    if args.json:
        _print_json({"projects": projects})
        return 0
    if not projects:
        print("暂无项目")
        return 0
    for project in projects:
        status = "归档" if project.get("status") == "archived" else "进行中"
        print("[%s] %s (%s) · %d 个任务" % (
            project["id"], project["name"], status, len(project.get("tasks", []))
        ))
    return 0


def cmd_project_rename(args: argparse.Namespace) -> int:
    """重命名项目（按项目 ID 或当前名称匹配）。"""
    project = TodoStore().rename_project(args.target, " ".join(args.name))
    if args.json:
        _print_json(project)
    else:
        print("已将项目重命名为「%s」" % project["name"])
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    """显示待办统计。"""
    stats = TodoStore().stats()
    if args.json:
        _print_json(stats)
    else:
        print("共 %d 条：待办 %d，已完成 %d" % (
            stats["total"], stats["todo"], stats["done"]
        ))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog=TODO_COMMAND,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="待办清单：启动 Web 页面，或通过 CLI 查看与修改待办",
        epilog="示例:\n"
               "  duck-todo                       # 启动 Web 页面\n"
               "  duck-todo add '写周报' -p high   # 添加高优先级待办\n"
               "  duck-todo list --todo           # 查看未完成待办\n"
               "  duck-todo done 1                # 标记完成\n"
               "  duck-todo projects              # 列出项目\n"
               "  duck-todo project-rename 旧名 新名 # 重命名项目\n",
    )
    sub = parser.add_subparsers(dest="command")

    p_web = sub.add_parser("web", help="打开 Web 页面（复用 duck-server，默认行为）")
    p_web.add_argument("--port", "-p", type=int, default=None,
                       help="HTTP 端口 (优先级: 参数 > %s > 默认值 %d)" % (
                           PORT_ENV_VAR, DEFAULT_PORT))
    p_web.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    p_web.set_defaults(handler=cmd_web)

    p_list = sub.add_parser("list", aliases=["ls"], help="列出待办")
    group = p_list.add_mutually_exclusive_group()
    group.add_argument("--todo", action="store_true", help="只显示未完成")
    group.add_argument("--done", action="store_true", help="只显示已完成")
    group.add_argument("--all", action="store_true", help="显示全部（默认）")
    p_list.add_argument("-q", "--query", default="", help="按标题或标签搜索")
    p_list.add_argument("--priority", choices=PRIORITIES, help="按优先级筛选")
    p_list.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_list.set_defaults(handler=cmd_list)

    p_add = sub.add_parser("add", help="新增待办")
    p_add.add_argument("title", nargs="+", help="待办内容")
    p_add.add_argument("--priority", "-p", choices=PRIORITIES, default="normal",
                       help="优先级 (默认: normal)")
    p_add.add_argument("--tag", "-t", action="append", default=[],
                       help="标签，可多次指定或用逗号分隔")
    p_add.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_add.set_defaults(handler=cmd_add)

    for name, done_value, help_text in (
        ("done", True, "标记完成"),
        ("undone", False, "标记未完成"),
    ):
        p_flag = sub.add_parser(name, help=help_text)
        p_flag.add_argument("ids", nargs="+", help="待办 ID")
        p_flag.add_argument("--json", action="store_true", help="以 JSON 输出")
        p_flag.set_defaults(handler=cmd_done if done_value else cmd_undone)

    p_edit = sub.add_parser("edit", aliases=["update"], help="修改待办")
    p_edit.add_argument("id", help="待办 ID")
    p_edit.add_argument("--title", nargs="+", help="新标题")
    p_edit.add_argument("--priority", "-p", choices=PRIORITIES, help="新优先级")
    p_edit.add_argument("--tag", "-t", action="append", default=[], help="替换标签")
    p_edit.add_argument("--clear-tags", action="store_true", help="清空标签")
    state = p_edit.add_mutually_exclusive_group()
    state.add_argument("--done", action="store_true", help="标记完成")
    state.add_argument("--undone", action="store_true", help="标记未完成")
    p_edit.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_edit.set_defaults(handler=cmd_edit)

    p_delete = sub.add_parser("delete", aliases=["rm"], help="删除待办")
    p_delete.add_argument("ids", nargs="+", help="待办 ID")
    p_delete.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_delete.set_defaults(handler=cmd_delete)

    p_clear = sub.add_parser("clear", help="清空待办")
    p_clear.add_argument("--done", action="store_true", help="仅清空已完成")
    p_clear.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_clear.set_defaults(handler=cmd_clear)

    p_projects = sub.add_parser("projects", aliases=["project-list"], help="列出项目")
    p_projects.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_projects.set_defaults(handler=cmd_projects)

    p_rename = sub.add_parser("project-rename", aliases=["rename-project"],
                              help="重命名项目（按项目 ID 或旧名称匹配）")
    p_rename.add_argument("target", help="项目 ID 或当前项目名称")
    p_rename.add_argument("name", nargs="+", help="新的项目名称")
    p_rename.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_rename.set_defaults(handler=cmd_project_rename)

    p_stats = sub.add_parser("stats", help="显示待办统计")
    p_stats.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_stats.set_defaults(handler=cmd_stats)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI 主入口。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        args = argparse.Namespace(port=None, no_browser=False)
        return cmd_web(args)
    try:
        return int(handler(args))
    except TodoError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
