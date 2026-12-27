# -*- coding: utf-8 -*-
"""duck-code —— 二维码 / 一维码生成 CLI（与 Web 界面共用 duck_utils.barcode_util）。

用法:
  duck-code qr "https://example.com" -o qr.png          生成二维码 PNG
  duck-code qr "你好，冲鸭" -f svg -o qr.svg --error H   高纠错 SVG 二维码
  duck-code barcode "HELLO-123" -o bar.png --sym code128 生成 Code 128 一维码
  duck-code barcode 5901234123457 --sym ean13 -f svg --show-text -o ean.svg
  duck-code "https://example.com" -o qr.png             省略子命令时默认生成二维码
  duck-code qr "DUCK" --stdout > code.png               原始图像数据输出到 stdout
  duck-code list                                        查看支持的码制与限额
  duck-code web [--port 8000] [--no-browser]            打开条码生成器 Web 界面

默认参数: 二维码 PNG / 纠错 M / 缩放 6 / 静区 4；一维码 PNG / code128 / 缩放 2 / 静区 10 / 条高 80px。
-h/--help 必须无副作用（不读写文件、不启动服务），在 main 最开头直接退出。
"""
import argparse
import json
import os
import platform
import subprocess
import sys
from typing import Any, List, Optional, Sequence
from urllib.parse import quote

_server_process: Optional[subprocess.Popen[Any]] = None


def _core() -> Any:
    """按需加载共享核心（避免 -h/--help 依赖第三方库与安装态）。"""
    from duck_utils import barcode_util
    return barcode_util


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


def _print_meta(result: Any, output: Optional[str] = None) -> None:
    """打印生成结果的元信息。"""
    info = {
        "kind": result["kind"],
        "format": result["format"],
        "width": result["width"],
        "height": result["height"],
        "meta": result["meta"],
    }
    if output:
        info["output"] = output
    print(json.dumps(info, ensure_ascii=False))


def cmd_list(args: argparse.Namespace) -> int:
    """列出支持的码制、纠错级别与限额。"""
    print(json.dumps(_core().defaults(), ensure_ascii=False, indent=2))
    return 0


def cmd_generate(args: argparse.Namespace, kind: str) -> int:
    """生成二维码或一维码。"""
    core = _core()
    try:
        result = core.generate(
            args.text,
            kind=kind,
            fmt=args.format,
            error=getattr(args, "error", "M"),
            sym=getattr(args, "sym", "code128"),
            scale=args.scale,
            border=args.border,
            dark=args.dark,
            light=args.light,
            show_text=getattr(args, "show_text", False),
            bar_height=getattr(args, "bar_height", None),
        )
    except core.CodeError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 2

    data = result["data"]
    if args.stdout:
        if isinstance(data, bytes):
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        else:
            sys.stdout.write(data)
        return 0

    if args.output:
        path = os.path.abspath(args.output)
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        try:
            if isinstance(data, bytes):
                with open(path, "wb") as f:
                    f.write(data)
            else:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(data)
        except OSError as exc:
            print("错误: 写入文件失败: %s" % exc, file=sys.stderr)
            return 1
        if args.json:
            _print_meta(result, path)
        else:
            print("已生成 %s 码: %s (%dx%d, %s)" % (
                "二维码" if kind == "qr" else "一维码", path,
                result["width"], result["height"], result["meta"]))
        return 0

    if args.json:
        _print_meta(result)
    elif result["format"] == "svg":
        sys.stdout.write(data)
    else:
        print("已生成二维码/一维码: %dx%d, %s" % (
            result["width"], result["height"], result["meta"]))
        print("提示: 使用 -o <文件> 保存图片，或 --stdout 输出原始图像数据")
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    """复用 duck-server 打开条码生成器 Web 界面。"""
    global _server_process

    from duck_utils.server import server_launcher
    from duck_utils.server.duck_server import resolve_port

    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/barcode.html?kind=%s" % (port, args.kind)
    if args.text:
        url += "&text=" + quote(args.text, safe="")
    if args.format != "png":
        url += "&format=" + args.format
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
    print("条码生成器已打开: %s" % url)
    return 0


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-o", "--output", default=None, help="输出文件路径（PNG/SVG）")
    parser.add_argument("--stdout", action="store_true", help="将原始图像数据写到 stdout")
    parser.add_argument("-f", "--format", choices=("png", "svg"), default="png",
                        help="输出格式（默认 png）")
    parser.add_argument("--scale", type=int, default=None,
                        help="模块/条宽像素（1~20，二维码默认 6，一维码默认 2）")
    parser.add_argument("--border", type=int, default=None,
                        help="静区宽度/模块数（0~20，二维码默认 4，一维码默认 10）")
    parser.add_argument("--dark", default=None, help="前景色，如 #000000")
    parser.add_argument("--light", default=None, help="背景色，如 #FFFFFF")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出元信息")


def build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog="duck-code",
        description="二维码（QR Code）与一维条码生成工具（CLI 与 Web 界面共用核心）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    p_qr = sub.add_parser("qr", help="生成二维码（默认子命令）")
    p_qr.add_argument("text", help="二维码内容（文本、URL 等）")
    p_qr.add_argument("--error", choices=("L", "M", "Q", "H"), default="M",
                      help="纠错级别（默认 M）")
    _add_common_options(p_qr)

    p_bar = sub.add_parser("barcode", aliases=["1d", "bar"], help="生成一维条码")
    p_bar.add_argument("text", help="条码内容")
    p_bar.add_argument("--sym", default="code128",
                       help="码制（默认 code128，用 duck-code list 查看全部）")
    p_bar.add_argument("--show-text", action="store_true",
                       help="SVG 格式时在条码下方显示可读文字")
    p_bar.add_argument("--bar-height", "--height", dest="bar_height", type=int, default=None,
                       help="一维码条高像素（10~400，默认 80）")
    _add_common_options(p_bar)

    p_list = sub.add_parser("list", help="列出支持的码制、纠错级别与限额")

    p_web = sub.add_parser("web", help="打开条码生成器 Web 界面")
    p_web.add_argument("--kind", choices=("qr", "barcode"), default="qr",
                       help="默认打开的标签页（默认 qr）")
    p_web.add_argument("--text", default="", help="预填内容（通过 URL 传递）")
    p_web.add_argument("--format", choices=("png", "svg"), default="png",
                       help="默认输出格式（默认 png）")
    p_web.add_argument("--port", type=int, default=8000, help="HTTP 服务端口（默认 8000）")
    p_web.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI 入口；-h/--help 在最开头处理，保证零副作用。"""
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if not args_list:
        print(__doc__)
        return 1
    if args_list[0] == "list":
        return cmd_list(argparse.Namespace())

    # 省略子命令时默认按二维码处理：duck-code "内容" -o out.png
    if args_list[0].startswith("-") or args_list[0] not in ("qr", "barcode", "1d", "bar", "web"):
        args_list = ["qr"] + args_list

    parser = build_parser()
    args = parser.parse_args(args_list)
    if args.command in ("qr", "barcode", "1d", "bar"):
        kind = "qr" if args.command == "qr" else "barcode"
        return cmd_generate(args, kind)
    if args.command == "web":
        return cmd_web(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
