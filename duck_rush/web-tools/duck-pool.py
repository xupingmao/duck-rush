#!/usr/bin/env python3
"""查看与管理 HTTP 服务器的 WSGI worker 池（CLI 端）。

通过服务器进程内接口 ``/api/pool`` 读取状态并执行管理操作，与 Web 管理页面
``pages/pool.html`` 共用同一套后端；需要服务器以 HTTP 模式运行（如
``duck-web-tools``）。

Usage:
    duck-pool [status] [options]                查看状态（默认）
    duck-pool restart [SLOT | --all] [options]  重启指定或全部 worker
    duck-pool reap [--force] [options]          回收空闲 worker
    duck-pool clear-cache [--slot N] [--path P] 清空脚本缓存
    duck-pool resize WORKERS [options]          调整 worker 数量 (1~16)
    duck-pool config [--idle-seconds N] [--max-entries N] [--timeout N]
                                                调整运行参数
    duck-pool open [options]                    在浏览器打开 Web 管理页面
    duck-pool -h | --help                       显示帮助

Options:
    -p, --port PORT       服务器端口（默认取 DUCK_SERVER_PORT 或 8000）
    --url URL             服务器地址，如 http://127.0.0.1:8000（优先于 --port）
    --json                以 JSON 格式输出
    --http-timeout SEC    HTTP 请求超时（默认 10 秒）

Examples:
    duck-pool status --json
    duck-pool restart 0
    duck-pool reap --force
    duck-pool clear-cache --path wsgi/cron.py
    duck-pool resize 4
    duck-pool config --idle-seconds 120 --max-entries 64
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import webbrowser
from typing import Any, Dict, List, Optional

API_PATH = "/api/pool"
PAGE_PATH = "/pages/pool.html"
COMMANDS = {"status", "restart", "reap", "clear-cache", "resize", "config", "open"}
VALUE_OPTIONS = {"-p", "--port", "--url", "--http-timeout"}


class PoolClientError(Exception):
    """CLI 与服务器通信或业务返回错误。"""


def default_port() -> int:
    """解析默认端口：环境变量 DUCK_SERVER_PORT > 8000。"""
    try:
        return int(os.environ.get("DUCK_SERVER_PORT", "8000").strip())
    except ValueError:
        return 8000


def build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    def add_common(target: argparse.ArgumentParser, default: Any) -> None:
        target.add_argument("-p", "--port", type=int, default=default, help="服务器端口")
        target.add_argument("--url", type=str, default=default, help="服务器地址，优先于 --port")
        target.add_argument("--json", action="store_true", default=default if default is not argparse.SUPPRESS else argparse.SUPPRESS,
                            help="以 JSON 格式输出")
        target.add_argument("--http-timeout", type=float, default=10.0 if default is not argparse.SUPPRESS else argparse.SUPPRESS,
                            help="HTTP 超时秒数")

    parser = argparse.ArgumentParser(
        prog="duck-pool",
        description="查看与管理 HTTP 服务器的 WSGI worker 池",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Examples:")[-1].strip(),
    )
    add_common(parser, None)
    # 子命令重复挂载公共参数，放在子命令之后也能生效；SUPPRESS 避免覆盖顶层已传入的值。
    sub_common = argparse.ArgumentParser(add_help=False)
    add_common(sub_common, argparse.SUPPRESS)

    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.add_parser("status", parents=[sub_common], help="查看池状态（默认）")
    restart = sub.add_parser("restart", parents=[sub_common], help="重启指定或全部 worker")
    restart.add_argument("slot", nargs="?", default="all", help="worker 序号或 all（默认 all）")
    restart.add_argument("--all", action="store_true", help="重启全部 worker")
    reap = sub.add_parser("reap", parents=[sub_common], help="回收空闲 worker")
    reap.add_argument("--force", action="store_true", help="忽略空闲时长，回收所有非忙碌 worker")
    clear = sub.add_parser("clear-cache", parents=[sub_common], help="清空脚本 app 缓存")
    clear.add_argument("--slot", type=int, default=None, help="仅清空指定 worker")
    clear.add_argument("--path", type=str, default=None, help="仅清空指定脚本路径")
    resize = sub.add_parser("resize", parents=[sub_common], help="调整 worker 数量")
    resize.add_argument("workers", type=int, help="目标 worker 数量 (1~16)")
    config = sub.add_parser("config", parents=[sub_common], help="调整运行参数")
    config.add_argument("--idle-seconds", type=float, default=None, help="空闲回收时长（秒）")
    config.add_argument("--max-entries", type=int, default=None, help="单 worker 脚本缓存上限")
    config.add_argument("--timeout", type=float, default=None, help="请求超时（秒）")
    scale = config.add_mutually_exclusive_group()
    scale.add_argument("--auto-scale", dest="auto_scale", action="store_true",
                       default=None, help="开启按需自动扩容（默认开启）")
    scale.add_argument("--no-auto-scale", dest="auto_scale", action="store_false",
                       help="关闭按需自动扩容，仅保留固定 worker 数")
    sub.add_parser("open", parents=[sub_common], help="在浏览器打开 Web 管理页面")
    return parser


def base_url(args: argparse.Namespace) -> str:
    """计算服务器基础地址。"""
    if args.url:
        return args.url.rstrip("/")
    return "http://127.0.0.1:%d" % (args.port if args.port is not None else default_port())


def request_api(
    url: str,
    method: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 10.0,
) -> Any:
    """调用 /api/pool 并返回 data 字段。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = urllib.request.Request(
        url.rstrip("/") + API_PATH, data=data, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            result = json.loads(exc.read().decode("utf-8"))
            raise PoolClientError(str(result.get("message") or exc)) from exc
        except (ValueError, UnicodeDecodeError) as parse_exc:
            raise PoolClientError("HTTP %s: %s" % (exc.code, exc.reason)) from parse_exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise PoolClientError(
            "无法连接服务器 %s，请先以 HTTP 模式启动（duck-web-tools）: %s" % (url, exc)
        ) from exc
    if not isinstance(result, dict) or not result.get("success"):
        raise PoolClientError(str((result or {}).get("message") or "接口执行失败"))
    return result.get("data")


def _slot_state(slot: Dict[str, Any]) -> str:
    if not slot.get("alive"):
        return "已回收"
    if slot.get("busy"):
        return "忙碌"
    if not slot.get("responsive", True):
        return "无响应"
    return "空闲"


def _format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%ds" % seconds
    if seconds < 3600:
        return "%dm%02ds" % (seconds // 60, seconds % 60)
    return "%dh%02dm" % (seconds // 3600, (seconds % 3600) // 60)


def format_status(data: Dict[str, Any], url: str) -> str:
    """把状态快照渲染成易读的终端表格。"""
    lines: List[str] = ["Worker 池 — %s" % url]
    if not data.get("available"):
        lines.append("状态: 不可用（%s）" % data.get("message"))
        return "\n".join(lines)

    stats = data.get("stats") or {}
    slots = stats.get("slots") or []
    lines.append(
        "状态: 运行中  |  worker: %s/%s  |  uptime: %s"
        % (stats.get("workers_alive", 0), stats.get("workers", 0),
           _format_duration(float(stats.get("uptime", 0))))
    )
    lines.append(
        "配置: idle=%ss  max_entries=%s  timeout=%ss"
        % (stats.get("idle_seconds"), stats.get("max_entries"), stats.get("timeout"))
    )
    lines.append(
        "请求: %s  errors=%s  timeouts=%s  avg=%sms"
        % (stats.get("requests", 0), stats.get("errors", 0),
           stats.get("timeouts", 0), stats.get("avg_ms", 0))
    )
    lines.append(
        "缓存: entries=%s  loads=%s  reloads=%s  evictions=%s"
        % (stats.get("entries", 0), stats.get("loads", 0),
           stats.get("reloads", 0), stats.get("evictions", 0))
    )
    lines.append("")
    lines.append(
        "%-6s %-9s %-8s %-9s %-7s %-5s %-5s %s"
        % ("槽位", "PID", "状态", "闲置", "请求", "错误", "缓存", "脚本")
    )
    for slot in slots:
        pid = slot.get("pid") or "-"
        idle = "-"
        if slot.get("alive"):
            idle = "%.1fs" % float(slot.get("idle_seconds", 0))
        paths = slot.get("paths") or []
        names = ", ".join(os.path.basename(str(p)) for p in paths[:3])
        if len(paths) > 3:
            names += " ...(+%d)" % (len(paths) - 3)
        lines.append(
            "%-6s %-9s %-8s %-9s %-7s %-5s %-5s %s"
            % ("#%s" % slot.get("index"), pid, _slot_state(slot), idle,
               slot.get("requests", 0), slot.get("errors", 0),
               slot.get("entries", 0), names or "-")
        )
    return "\n".join(lines)


def format_action(command: str, data: Dict[str, Any]) -> str:
    """把管理操作结果渲染成简短文案。"""
    command = command.replace("-", "_")
    if command == "restart":
        return "已重启 worker: %s（下次请求自动重建）" % ", ".join(
            "#%s" % i for i in data.get("restarted", [])
        )
    if command == "reap":
        return "已回收 %s 个空闲 worker" % data.get("reaped", 0)
    if command == "clear_cache":
        return "已清理 %s 个 worker 的缓存（移除 %s 条）" % (
            data.get("workers", 0), data.get("removed", 0)
        )
    if command == "resize":
        return "worker 数量已调整为 %s" % data.get("workers")
    if command == "config":
        return "配置已更新: idle_seconds=%s, max_entries=%s, timeout=%s" % (
            data.get("idle_seconds"), data.get("max_entries"), data.get("timeout")
        )
    return json.dumps(data, ensure_ascii=False)


def has_command(args_list: List[str]) -> bool:
    """判断参数中是否显式给出了子命令。"""
    index = 0
    while index < len(args_list):
        token = args_list[index]
        if token in COMMANDS:
            return True
        if token in VALUE_OPTIONS:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        return False
    return False


def main(argv: Optional[List[str]] = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    if args_list and args_list[0] in ("-h", "--help"):
        print(parser.format_help().strip())
        return 0
    if not has_command(args_list):
        args_list.append("status")
    args = parser.parse_args(args_list)
    url = base_url(args)

    if args.command == "open":
        target = url + PAGE_PATH
        print("打开: " + target)
        try:
            webbrowser.open(target)
        except Exception as exc:  # pragma: no cover - 无浏览器环境
            print("无法打开浏览器: %s" % exc, file=sys.stderr)
            return 1
        return 0

    method = "GET"
    payload: Optional[Dict[str, Any]] = None
    if args.command == "restart":
        method = "POST"
        payload = {"action": "restart"}
        if not args.all and args.slot != "all":
            payload["slot"] = args.slot
    elif args.command == "reap":
        method = "POST"
        payload = {"action": "reap_idle", "force": bool(args.force)}
    elif args.command == "clear-cache":
        method = "POST"
        payload = {"action": "clear_cache"}
        if args.slot is not None:
            payload["slot"] = args.slot
        if args.path is not None:
            payload["path"] = args.path
    elif args.command == "resize":
        method = "POST"
        payload = {"action": "resize", "workers": args.workers}
    elif args.command == "config":
        method = "POST"
        payload = {"action": "configure"}
        for key in ("idle_seconds", "max_entries", "timeout", "auto_scale"):
            value = getattr(args, key)
            if value is not None:
                payload[key] = value
    elif args.command != "status":  # pragma: no cover - argparse 已校验
        print("未知命令: %s" % args.command, file=sys.stderr)
        return 2

    try:
        data = request_api(url, method, payload, args.http_timeout)
    except PoolClientError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    elif args.command == "status":
        print(format_status(data, url))
    else:
        print(format_action(args.command, data))
    return 0


if __name__ == "__main__":
    sys.exit(main())
