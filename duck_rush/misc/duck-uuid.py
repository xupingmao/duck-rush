# -*- coding: utf-8 -*-
"""duck-uuid —— UUID 生成与解析 CLI（与 Web 界面共用 duck_utils.uuid_util）。

用法:
  duck-uuid                                  生成一个 v4 UUID（默认）
  duck-uuid -n 5 -v 7 -f hex                 生成 5 个 v7 UUID，32 位十六进制输出
  duck-uuid -v 5 --namespace dns --name example.com
  duck-uuid -v 1 --node 00:1a:2b:3c:4d:5e    指定 MAC 节点生成 v1 UUID
  duck-uuid -n 3 --json                      以 JSON 数组输出
  duck-uuid inspect <uuid> [uuid...]         解析/校验 UUID（不传参数时从 stdin 读取）
  duck-uuid web [--port 8000] [--no-browser] 打开 UUID 生成器 Web 界面

版本: 1, 3, 4, 5, 7（v7 遵循 RFC 9562，同毫秒单调递增）
格式: canonical, upper, urn, hex, braces
命名空间: dns, url, oid, x500 或自定义 UUID；数量上限 1000，解析上限 1000 条 / 128KB。
-h/--help 必须无副作用（不读写文件、不启动服务），放 main 最开头直接退出。
"""
import argparse
import json
import os
import platform
import subprocess
import sys
from typing import Any, List, Optional, Sequence
from urllib.parse import quote

# 与 duck_utils.uuid_util 保持一致；-h/--help 不依赖已安装的 egg，保证零副作用且始终可用
VERSIONS = (1, 3, 4, 5, 7)
FORMATS = ("canonical", "upper", "urn", "hex", "braces")
MAX_TEXT_CHARS = 128 * 1024

_server_process: Optional[subprocess.Popen[Any]] = None


def _core() -> Any:
    """按需加载共享核心（避免 -h/--help 依赖安装态）。"""
    from duck_utils import uuid_util
    return uuid_util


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
    except (OSError, subprocess.CalledProcessError) as exc:
        print("无法打开浏览器: %s" % exc, file=sys.stderr)
        return False
    return True


def cmd_gen(args: argparse.Namespace) -> int:
    """生成 UUID 并逐行输出。"""
    core = _core()
    try:
        values = core.generate_uuids(
            version=args.version,
            count=args.count,
            fmt=args.format,
            namespace=args.namespace,
            name=args.name,
            node=args.node,
        )
    except core.UUIDError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(values, ensure_ascii=False))
    else:
        for value in values:
            print(value)
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    """解析并校验一个或多个 UUID。"""
    values: List[str] = list(args.values or [])
    if not values:
        raw = sys.stdin.read(MAX_TEXT_CHARS + 1)
        if len(raw) > MAX_TEXT_CHARS:
            print("错误: 输入文本过长（上限 %d 字符）" % MAX_TEXT_CHARS, file=sys.stderr)
            return 2
        values = [line.strip() for line in raw.splitlines() if line.strip()]
    if not values:
        print("错误: 请提供至少一个 UUID 或通过 stdin 输入", file=sys.stderr)
        return 2
    if len(values) > 1000:
        print("错误: 待解析条目过多（上限 1000 条）", file=sys.stderr)
        return 2

    result = _core().inspect_text("\n".join(values))
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return 0 if not result["errors"] else 1

    for item in result["items"]:
        parts = [item["canonical"], "v%s" % item["version"], item["format"]]
        if item["timestamp"]:
            parts.append("time=%s" % item["timestamp"])
        if item["node"]:
            parts.append("node=%s" % item["node"])
        if not item["rfc4122"]:
            parts.append("variant=%s" % item["variant"])
        print(" | ".join(parts))
    for err in result["errors"]:
        print("错误: %s -> %s" % (err["input"], err["message"]), file=sys.stderr)
    return 0 if not result["errors"] else 1


def cmd_web(args: argparse.Namespace) -> int:
    """复用 duck-server 打开 UUID 生成器 Web 界面（参数通过 URL 携带）。"""
    global _server_process

    from duck_utils.server import server_launcher
    from duck_utils.server.duck_server import resolve_port

    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/uuid.html?version=%d&format=%s&count=%d&namespace=%s" % (
        port, args.version, args.format, args.count, args.namespace,
    )
    if args.name:
        url += "&name=" + quote(args.name, safe="")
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
    print("UUID 生成器已打开: %s" % url)
    return 0


def _add_gen_options(parser: argparse.ArgumentParser, default_count: int = 1) -> None:
    parser.add_argument("-n", "--count", default=default_count,
                        help="生成数量（1~1000，默认 %d）" % default_count)
    parser.add_argument("-v", "--version", type=int, choices=VERSIONS, default=4,
                        help="UUID 版本（默认 4）")
    parser.add_argument("-f", "--format", choices=FORMATS, default="canonical",
                        help="输出格式（默认 canonical）")
    parser.add_argument("--namespace", default="dns",
                        help="v3/v5 命名空间：dns/url/oid/x500 或自定义 UUID（默认 dns）")
    parser.add_argument("--name", default="", help="v3/v5 名称（必填）")
    parser.add_argument("--node", default=None,
                        help="v1 节点 MAC，如 00:1a:2b:3c:4d:5e（默认取本机）")


def build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog="duck-uuid",
        description="UUID 生成与解析工具（CLI 与 Web 界面共用核心）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    p_gen = sub.add_parser("gen", aliases=["generate"], help="生成 UUID（默认子命令）")
    _add_gen_options(p_gen)
    p_gen.add_argument("--json", action="store_true", help="以 JSON 数组输出")

    p_inspect = sub.add_parser("inspect", aliases=["parse"], help="解析/校验 UUID")
    p_inspect.add_argument("values", nargs="*", help="待解析的 UUID（不传则从 stdin 逐行读取）")
    p_inspect.add_argument("--json", action="store_true", help="以 JSON 输出完整解析结果")

    p_web = sub.add_parser("web", help="打开 UUID 生成器 Web 界面")
    _add_gen_options(p_web)
    p_web.add_argument("--port", type=int, default=8000, help="HTTP 服务端口（默认 8000）")
    p_web.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI 入口；-h/--help 在最开头处理，保证零副作用。"""
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if not args_list or args_list[0].startswith("-"):
        args_list = ["gen"] + args_list

    parser = build_parser()
    args = parser.parse_args(args_list)
    if args.command in ("gen", "generate"):
        return cmd_gen(args)
    if args.command in ("inspect", "parse"):
        return cmd_inspect(args)
    if args.command == "web":
        return cmd_web(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
