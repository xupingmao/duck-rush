#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""duck-clip —— 剪贴板历史工具：定时扫描剪贴板并保存历史，支持 CLI 与 Web 两种交互方式。

用法:
  duck-clip list [-n N] [-q 关键词] [--pinned] [--json]
  duck-clip show <id> [--json] [-o 路径]       查看某条完整内容（图片可导出 PNG）
  duck-clip copy <id>                         把某条历史写回剪贴板
  duck-clip pin <id> / unpin <id>             固定 / 取消固定（固定项不会被自动清理）
  duck-clip remove <id> [<id> ...]            删除记录
  duck-clip clear [--keep-pinned]             清空历史
  duck-clip scan [--json]                     立即扫描一次剪贴板
  duck-clip start | stop | status             后台采集守护进程 启动 / 停止 / 状态
  duck-clip daemon [--once]                   前台运行采集循环（内部命令）
  duck-clip config [--interval 秒] [--max-entries N] [--max-chars N] [--max-image-mb MB] [--json]
  duck-clip web [--port PORT] [--no-browser]  打开 Web 交互页面（复用 duck-server）

说明:
  - 守护进程按 config.interval（默认 1 秒）轮询系统剪贴板，记录文本、文件列表
    与图片（Windows 原生后端支持 CF_HDROP / CF_DIB / PNG）；
    与上一条相同的内容自动跳过，已存在的内容会置顶而不是重复入库。
  - 图片以 PNG 存于数据目录 blobs/，不塞进 SQLite 主库；Web 页面可直接预览缩略图。
  - 历史保存在 ~/.duck-rush/data/duck-clip/history.db（SQLite），
    可用环境变量 DUCK_CLIP_DB 覆盖数据库路径。
  - 超过 max_entries 的旧记录会自动清理，但被 pin 的固定项始终保留。
  - 内存与存储保护：剪贴板读取在达到 max_text_chars 前即中止，超长内容只跳过不入库；
    历史库总字符数超过 2000 万时按时间淘汰未固定旧项；Web 接口限制请求体大小。
  - Web 页面与 CLI / 守护进程共用同一份数据，需要以 HTTP 模式运行 duck-server
    （duck-clip web 会自动启动）。

示例:
  duck-clip start                      # 启动后台采集
  duck-clip list -n 10                 # 查看最近 10 条
  duck-clip list -q "def "             # 搜索历史内容
  duck-clip copy 3                     # 把 #3 写回剪贴板
  duck-clip pin 5                      # 固定 #5
  duck-clip config --interval 0.5      # 每 0.5 秒扫描一次
  duck-clip web                        # 浏览器打开历史面板
"""

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

from duck_utils.server import server_launcher
from duck_utils.server.clip_util import (
    ClipError,
    ClipStore,
    create_backend,
    daemon_loop,
    daemon_pid,
    daemon_running,
    format_bytes,
    format_time,
    get_daemon_log_path,
    resolve_clip_db_path,
    run_scan_once,
    start_daemon,
    stop_daemon,
)
from duck_utils.server.duck_server import resolve_port

_TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
_WEB_TOOLS_DIR = os.path.join(os.path.dirname(_TOOL_DIR), "web-tools")
_SERVER_SCRIPT = os.path.join(_WEB_TOOLS_DIR, "duck-server.py")


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _error(message: str) -> int:
    print("错误: " + message, file=sys.stderr)
    return 1


def _short(text: str, limit: int) -> str:
    single = " ".join(str(text or "").split())
    if len(single) <= limit:
        return single
    return single[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------
def cmd_scan(args: argparse.Namespace) -> int:
    store = ClipStore()
    result = run_scan_once(store=store)
    if args.json:
        _print_json(result)
    else:
        status = result.get("status")
        item = result.get("item")
        if status == "added" and item:
            if item.get("kind") == "image":
                print("已新增图片记录 #%d（%s）" % (int(item["id"]), format_bytes(int(item["blob_size"]))))
            elif item.get("kind") == "files":
                print("已新增文件列表 #%d（%d 个文件）" % (int(item["id"]), int(item["lines"])))
            else:
                print("已新增记录 #%d（%d 字符）" % (int(item["id"]), int(item["size"])))
        elif status == "bumped" and item:
            print("已置顶记录 #%d" % int(item["id"]))
        elif status == "duplicate":
            print("剪贴板内容与上次相同，无需记录")
        elif status == "skipped":
            print("已跳过: %s" % result.get("reason", ""))
        else:
            return _error(str(result.get("reason", "扫描失败")))
    return 0 if result.get("status") != "error" else 1


def cmd_list(args: argparse.Namespace) -> int:
    store = ClipStore()
    items, total = store.list_items(
        query=args.search or "",
        pinned=True if args.pinned else None,
        limit=args.limit,
        offset=0,
    )
    if args.json:
        _print_json({"items": items, "total": total})
        return 0
    if not items:
        print("（暂无剪贴板历史）")
        return 0
    kind_labels = {"text": "文本", "files": "文件", "image": "图片"}
    print("%-6s %-19s %9s %-5s %-4s %s" % ("ID", "时间", "大小", "类型", "固定", "预览"))
    print("-" * 84)
    for item in items:
        kind = str(item.get("kind", "text"))
        amount = (format_bytes(int(item["blob_size"])) if kind == "image"
                  else "%d" % int(item["size"]))
        print("%-6s %-19s %9s %-5s %-4s %s" % (
            "#%d" % int(item["id"]),
            format_time(float(item["created_at"])),
            amount,
            kind_labels.get(kind, kind),
            "★" if item["pin"] else "",
            _short(str(item["preview"]), 42),
        ))
    print("-" * 84)
    print("共 %d 条（显示 %d 条）" % (total, len(items)))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    store = ClipStore()
    item = store.get_item(args.id)
    if item is None:
        return _error("记录不存在: #%s" % args.id)
    kind = str(item.get("kind", "text"))
    if args.output:
        try:
            if kind == "image":
                png = store.get_blob(args.id)
                if png is None:
                    return _error("图片文件已丢失: #%s" % args.id)
                with open(args.output, "wb") as fp:
                    fp.write(png)
                print("已保存图片到 %s" % args.output)
            elif kind == "files":
                paths = json.loads(str(item["text"]))
                with open(args.output, "w", encoding="utf-8") as fp:
                    fp.write("\n".join(str(p) for p in paths) + "\n")
                print("已保存文件路径列表到 %s" % args.output)
            else:
                with open(args.output, "w", encoding="utf-8") as fp:
                    fp.write(str(item["text"]))
                print("已保存文本到 %s" % args.output)
        except OSError as exc:
            return _error("导出失败: %s" % exc)
        return 0
    if args.json:
        _print_json(item)
        return 0
    if kind == "image":
        print("图片 #%d：%d×%d，%s" % (
            int(item["id"]), int(item["width"]), int(item["height"]),
            format_bytes(int(item["blob_size"]))))
        print("可用 duck-clip show %d -o out.png 保存；Web 页面可直接预览" % int(item["id"]))
        return 0
    if kind == "files":
        try:
            paths = json.loads(str(item["text"]))
        except ValueError:
            paths = []
        for path in paths:
            print(path)
        return 0
    text = str(item["text"])
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    return 0


def cmd_copy(args: argparse.Namespace) -> int:
    store = ClipStore()
    try:
        backend = create_backend()
        item = store.copy_item(args.id, backend)
    except ClipError as exc:
        return _error(str(exc))
    if args.json:
        _print_json({"copied": True, "item": item})
    else:
        print("已复制 #%d 到剪贴板（%d 字符）" % (int(item["id"]), int(item["size"])))
    return 0


def _cmd_set_pin(args: argparse.Namespace, pinned: bool) -> int:
    store = ClipStore()
    try:
        item = store.set_pin(args.id, pinned)
    except ClipError as exc:
        return _error(str(exc))
    if args.json:
        _print_json(item)
    else:
        print("%s #%d" % ("已固定" if pinned else "已取消固定", int(item["id"])))
    return 0


def cmd_pin(args: argparse.Namespace) -> int:
    return _cmd_set_pin(args, True)


def cmd_unpin(args: argparse.Namespace) -> int:
    return _cmd_set_pin(args, False)


def cmd_remove(args: argparse.Namespace) -> int:
    store = ClipStore()
    deleted = 0
    for item_id in args.ids:
        if store.delete(item_id):
            deleted += 1
    if args.json:
        _print_json({"deleted": deleted})
    else:
        print("已删除 %d 条记录" % deleted)
    return 0


def cmd_clear(args: argparse.Namespace) -> int:
    deleted = ClipStore().clear(keep_pinned=args.keep_pinned)
    if args.json:
        _print_json({"deleted": deleted, "keep_pinned": args.keep_pinned})
    else:
        print("已清空 %d 条记录%s" % (deleted, "（保留固定项）" if args.keep_pinned else ""))
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    store = ClipStore()
    max_image_bytes = (int(args.max_image_mb * 1024 * 1024)
                       if args.max_image_mb is not None else None)
    store.update_config(
        interval=args.interval,
        max_entries=args.max_entries,
        max_text_chars=args.max_chars,
        max_image_bytes=max_image_bytes,
    )
    config = store.get_config()
    if args.json:
        _print_json(config)
    else:
        print("扫描间隔: %gs" % float(config["interval"]))
        print("最大条数: %d" % int(config["max_entries"]))
        print("单条最大字符数: %d" % int(config["max_text_chars"]))
        print("单张最大图片: %s" % format_bytes(int(config["max_image_bytes"])))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    store = ClipStore()
    running = daemon_running()
    pid = daemon_pid()
    backend_name = ""
    backend_error = ""
    try:
        backend_name = create_backend().name
    except ClipError as exc:
        backend_error = str(exc)
    payload: Dict[str, Any] = {
        "daemon_running": running,
        "daemon_pid": pid,
        "stats": store.stats(),
        "config": store.get_config(),
        "backend": backend_name,
        "backend_error": backend_error,
        "db_path": resolve_clip_db_path(),
    }
    if args.json:
        _print_json(payload)
        return 0
    stats = payload["stats"]
    config = payload["config"]
    print("采集守护进程: %s" % (("运行中 (pid=%s)" % pid) if running else "未运行"))
    print("剪贴板后端: %s%s" % (backend_name or "不可用", (" - " + backend_error) if backend_error else ""))
    kinds = stats.get("kinds", {})
    print("历史记录: %d 条（固定 %d 条，共 %d 字符）" % (
        int(stats["total"]), int(stats["pinned"]), int(stats["chars"])))
    print("内容类型: 文本 %d 条，文件列表 %d 条，图片 %d 条（%s）" % (
        int(kinds.get("text", 0)), int(kinds.get("files", 0)),
        int(kinds.get("image", 0)), format_bytes(int(stats.get("blob_bytes", 0)))))
    print("采集配置: 间隔 %gs，最多 %d 条，单条最多 %d 字符，单张图片最多 %s" % (
        float(config["interval"]), int(config["max_entries"]),
        int(config["max_text_chars"]), format_bytes(int(config["max_image_bytes"]))))
    print("数据库: %s" % resolve_clip_db_path())
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    return daemon_loop(poll_interval=args.interval, once=args.once)


def cmd_start(args: argparse.Namespace) -> int:
    try:
        started = start_daemon()
    except ClipError as exc:
        return _error(str(exc))
    time.sleep(0.15)
    running = daemon_running()
    pid = daemon_pid()
    if args.json:
        _print_json({"started": started, "daemon_running": running, "daemon_pid": pid})
        return 0 if running else 1
    if not started:
        print("采集守护进程已在运行 (pid=%s)" % pid)
        return 0
    if running:
        print("已启动采集守护进程 (pid=%s)，日志: %s" % (pid, get_daemon_log_path()))
        return 0
    print("守护进程未能启动，请查看日志: %s" % get_daemon_log_path(), file=sys.stderr)
    return 1


def cmd_stop(args: argparse.Namespace) -> int:
    stopped = stop_daemon(verbose=not args.json)
    if args.json:
        _print_json({"stopped": stopped, "daemon_running": daemon_running()})
    elif not stopped:
        print("采集守护进程未运行")
    return 0


def _open_browser(url: str) -> bool:
    """跨平台打开浏览器。"""
    system = sys.platform
    try:
        if system == "win32":
            os.startfile(url)  # type: ignore[attr-defined]
        elif system == "darwin":
            subprocess.run(["open", url], check=True)
        else:
            subprocess.run(["xdg-open", url], check=True)
        print("已打开浏览器: " + url)
        return True
    except (subprocess.CalledProcessError, OSError) as exc:
        print("打开浏览器失败: %s，请手动访问 %s" % (exc, url), file=sys.stderr)
        return False


def cmd_web(args: argparse.Namespace) -> int:
    """复用 duck-server 打开剪贴板历史页面。"""
    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/clip.html" % port
    process: Optional[Any] = None
    if not server_launcher.is_port_in_use(port):
        process = server_launcher.start_server(port, _SERVER_SCRIPT, cwd=_WEB_TOOLS_DIR)
        if process is None and not server_launcher.is_port_in_use(port):
            return 1
    else:
        print("复用已运行的服务 (端口 %d)" % port)
    if not args.no_browser:
        if not _open_browser(url):
            if process is not None:
                server_launcher.stop_server(process)
            return 1
    print("Web 交互页面: " + url)
    if process is None:
        return 0
    print("按 Ctrl+C 停止服务")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止服务...")
        server_launcher.stop_server(process)
        print("服务已停止")
    return 0


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="duck-clip",
        description="剪贴板历史工具：定时扫描剪贴板并保存历史，支持 CLI 与 Web",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = parser.add_subparsers(dest="command")

    p_scan = sub.add_parser("scan", help="立即扫描一次剪贴板")
    p_scan.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_scan.set_defaults(func=cmd_scan)

    p_list = sub.add_parser("list", aliases=["ls"], help="列出剪贴板历史")
    p_list.add_argument("-n", "--limit", type=int, default=20, help="显示条数（默认 20）")
    p_list.add_argument("-q", "--search", default="", help="按关键词搜索内容")
    p_list.add_argument("--pinned", action="store_true", help="只看已固定的记录")
    p_list.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="查看某条记录的完整内容")
    p_show.add_argument("id", type=int, help="记录 ID")
    p_show.add_argument("-o", "--output", default=None, help="导出到文件（图片保存为 PNG）")
    p_show.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_show.set_defaults(func=cmd_show)

    p_copy = sub.add_parser("copy", help="把某条历史写回剪贴板")
    p_copy.add_argument("id", type=int, help="记录 ID")
    p_copy.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_copy.set_defaults(func=cmd_copy)

    p_pin = sub.add_parser("pin", help="固定记录（不被自动清理）")
    p_pin.add_argument("id", type=int, help="记录 ID")
    p_pin.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_pin.set_defaults(func=cmd_pin)

    p_unpin = sub.add_parser("unpin", help="取消固定")
    p_unpin.add_argument("id", type=int, help="记录 ID")
    p_unpin.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_unpin.set_defaults(func=cmd_unpin)

    p_remove = sub.add_parser("remove", aliases=["rm"], help="删除记录")
    p_remove.add_argument("ids", type=int, nargs="+", help="记录 ID，可多个")
    p_remove.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_remove.set_defaults(func=cmd_remove)

    p_clear = sub.add_parser("clear", help="清空历史")
    p_clear.add_argument("--keep-pinned", action="store_true", help="保留已固定的记录")
    p_clear.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_clear.set_defaults(func=cmd_clear)

    p_cfg = sub.add_parser("config", help="查看或修改采集配置")
    p_cfg.add_argument("--interval", type=float, default=None, help="扫描间隔秒数（0.2 ~ 3600）")
    p_cfg.add_argument("--max-entries", type=int, default=None, help="最大保留条数（10 ~ 100000）")
    p_cfg.add_argument("--max-chars", type=int, default=None,
                       help="单条最大字符数（1000 ~ 5000000）")
    p_cfg.add_argument("--max-image-mb", type=float, default=None,
                       help="单张最大图片 MB（0.06 ~ 50）")
    p_cfg.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_cfg.set_defaults(func=cmd_config)

    p_status = sub.add_parser("status", help="查看守护进程与存储状态")
    p_status.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_status.set_defaults(func=cmd_status)

    p_daemon = sub.add_parser("daemon", help="前台运行采集循环（内部命令）")
    p_daemon.add_argument("--once", action="store_true", help="只扫描一次后退出")
    p_daemon.add_argument("--interval", type=float, default=None, help="覆盖配置的扫描间隔")
    p_daemon.set_defaults(func=cmd_daemon)

    p_start = sub.add_parser("start", help="后台启动采集守护进程")
    p_start.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_start.set_defaults(func=cmd_start)

    p_stop = sub.add_parser("stop", help="停止采集守护进程")
    p_stop.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_stop.set_defaults(func=cmd_stop)

    p_web = sub.add_parser("web", help="打开 Web 交互页面（复用 duck-server）")
    p_web.add_argument("--port", type=int, default=None, help="服务端口（默认 8000 或 DUCK_SERVER_PORT）")
    p_web.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")
    p_web.set_defaults(func=cmd_web)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except ClipError as exc:
        return _error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
