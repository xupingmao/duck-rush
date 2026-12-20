#!/usr/bin/env python3
"""duck-md — 在 Markdown 编辑器中打开当前目录。

Usage:
    duck-md                       # 启动（或复用）工具中心，打开 Markdown 编辑器并把当前目录设为 path
    duck-md --port 3000           # 通过参数指定 HTTP 端口
    DUCK_SERVER_PORT=3000 duck-md # 通过环境变量指定 HTTP 端口
    duck-md --help                # 显示帮助信息

端口优先级：参数 > 环境变量 DUCK_SERVER_PORT > 默认值 8000。
端口已被占用时不再启动第二个服务器，直接打开浏览器后退出。
"""

import argparse
import os
import platform
import subprocess
import sys
import time
from typing import Any, List, Optional
from urllib.parse import urlencode

# 服务端实现已迁入 duck_utils.server，按标准包路径导入
from duck_utils.server import server_launcher
from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port

_server_process: Optional[subprocess.Popen[Any]] = None


def is_port_in_use(port: int) -> bool:
    """检测本机端口是否已有服务监听（共享实现）。"""
    return server_launcher.is_port_in_use(port)


def wait_for_server(port: int, timeout: float = 5.0) -> bool:
    """等待服务器开始监听端口；本脚本启动的进程提前退出时立即失败。"""
    return server_launcher.wait_for_server(port, process=_server_process, timeout=timeout)


def get_web_tools_dir() -> str:
    return os.path.dirname(os.path.abspath(__file__))


def get_server_script() -> str:
    return os.path.join(get_web_tools_dir(), "duck-server.py")


def build_editor_url(port: int, directory: str) -> str:
    """生成带当前目录的 Markdown 编辑器地址。"""
    query = urlencode({"path": directory})
    return "http://localhost:%d/pages/markdown.html?%s" % (port, query)


def start_http_server(port: int, extra_args: Optional[List[str]] = None) -> Optional[subprocess.Popen[Any]]:
    """启动工具中心的 HTTP 服务（统一走 duck_utils.server.server_launcher）。"""
    global _server_process
    _server_process = server_launcher.start_server(
        port,
        get_server_script(),
        cwd=get_web_tools_dir(),
        extra_args=extra_args,
    )
    return _server_process


def open_browser(url: str) -> bool:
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
        print("成功打开浏览器: " + url)
        return True
    except (subprocess.CalledProcessError, OSError) as e:
        print("错误: 打开浏览器失败 - %s" % e, file=sys.stderr)
        return False


def _stop_server() -> None:
    global _server_process
    server_launcher.stop_server(_server_process)
    _server_process = None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="打开 Markdown 编辑器，并把当前目录设为 path 参数",
        epilog="示例:\n  duck-md  # 打开当前目录\n  duck-md --port 3000  # 指定 HTTP 端口",
    )
    parser.add_argument("--version", action="version", version="duck-md 1.0")
    parser.add_argument(
        "--port", "-p", type=int, default=None,
        help=f"HTTP 服务器端口 (优先级: 参数 > 环境变量 {PORT_ENV_VAR} > 默认值 {DEFAULT_PORT})",
    )
    args, extra_args = parser.parse_known_args(argv)
    port = resolve_port(args.port)

    url = build_editor_url(port, os.getcwd())
    if is_port_in_use(port):
        print("端口 %d 已被占用，直接打开浏览器并退出: %s" % (port, url))
        return 0 if open_browser(url) else 1

    server = start_http_server(port, extra_args=extra_args)
    if server is None:
        # 启动与端口检测之间若被其他进程抢先占用，仍按“已占用”处理
        if is_port_in_use(port):
            print("端口 %d 已被占用，直接打开浏览器并退出: %s" % (port, url))
            return 0 if open_browser(url) else 1
        return 1

    if not open_browser(url):
        _stop_server()
        return 1

    print("\n提示: 服务器将在您关闭终端时停止；按 Ctrl+C 可手动停止")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止 HTTP 服务器...")
        _stop_server()
        print("HTTP 服务器已停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
