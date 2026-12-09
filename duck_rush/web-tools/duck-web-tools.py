#!/usr/bin/env python3
"""
Duck Web Tools Launcher
跨平台命令行工具，用于启动 HTTP 服务器并打开 web-tools-index.html 文件
支持 Windows、Linux 和 MacOS 三大系统

Usage:
    duck-web-tools.py         # 默认启动 HTTP 服务器并打开工具中心
    duck-web-tools.py --file  # 使用文件协议打开（附件读写不可用）
    duck-web-tools.py --help  # 显示帮助信息
    duck-web-tools.py --version  # 显示版本信息

端口被占用时不再启动新服务器，直接打开浏览器并退出。

Examples:
    # 默认：启动 8000 端口的 HTTP 服务器并打开浏览器
    duck-web-tools.py

    # 指定 HTTP 端口
    duck-web-tools.py --port 3000

    # 使用文件协议打开
    duck-web-tools.py --file
"""

import os
import platform
import subprocess
import sys
import argparse
import time
import signal
import socket


def is_port_in_use(port: int) -> bool:
    """检测本机端口是否已有服务监听。"""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def wait_for_server(port: int, timeout: float = 5.0) -> bool:
    """等待服务器开始监听端口；进程提前退出时立即返回失败。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if is_port_in_use(port):
            return True
        if _server_process is not None and _server_process.poll() is not None:
            return False
        time.sleep(0.1)
    return False


def get_web_tools_dir():
    return os.path.dirname(os.path.abspath(__file__))


def get_server_script():
    return os.path.join(get_web_tools_dir(), "duck-server.py")


_server_process = None


def start_http_server(port=8000, extra_args=None):
    global _server_process
    web_tools_dir = get_web_tools_dir()
    
    cmd = [sys.executable, get_server_script(), "--port", str(port)]
    if extra_args:
        cmd.extend(extra_args)
    
    cmd_str = " ".join(cmd)
    print(f"服务器命令: {cmd_str}")
    
    try:
        _server_process = subprocess.Popen(cmd, cwd=web_tools_dir)
        if not wait_for_server(port):
            print(f"错误: 服务器启动后端口 {port} 未就绪，可能已被占用或启动失败", file=sys.stderr)
            _stop_server()
            return None
        print(f"HTTP 服务器已启动，端口: {port}")
        print(f"服务器目录: {web_tools_dir}")
        print(f"访问地址: http://localhost:{port}/index.html")
        return _server_process
    except Exception as e:
        print(f"错误: 启动 HTTP 服务器失败 - {e}", file=sys.stderr)
        return None

def open_browser(url):
    """
    跨平台打开浏览器
    """
    try:
        system = platform.system()
        
        if system == "Windows":
            # Windows 系统使用 start 命令
            subprocess.run(["start", "", url], shell=True, check=True)
        elif system == "Darwin":
            # MacOS 系统使用 open 命令
            subprocess.run(["open", url], check=True)
        elif system == "Linux":
            # Linux 系统使用 xdg-open 命令
            subprocess.run(["xdg-open", url], check=True)
        else:
            print(f"错误: 不支持的操作系统 {system}", file=sys.stderr)
            return False
        
        print(f"成功打开浏览器: {url}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"错误: 打开浏览器失败 - {e}", file=sys.stderr)
        return False
    except Exception as e:
        print(f"错误: {e}", file=sys.stderr)
        return False

def main():
    """
    主函数
    """
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description='跨平台命令行工具，默认启动 HTTP 服务器并打开 Web 工具中心',
        epilog='示例:\n  duck-web-tools.py  # 默认启动 HTTP 服务器并打开浏览器\n  duck-web-tools.py --port 3000  # 指定 HTTP 端口\n  duck-web-tools.py --file  # 使用文件协议打开\n  duck-web-tools.py --debug-log  # 传入额外参数给 duck-server'
    )

    # 添加可选参数
    parser.add_argument('--version', action='version', version='duck-web-tools 1.1')
    parser.add_argument('--verbose', '-v', action='store_true', help='启用详细输出模式')
    parser.add_argument('--http', action='store_true', help='使用 HTTP 协议打开（默认行为，保留兼容）')
    parser.add_argument('--file', action='store_true', help='使用文件协议打开（附件读写不可用）')
    parser.add_argument('--port', '-p', type=int, default=8000, help='HTTP 服务器端口 (默认: 8000)')
    
    args, extra_args = parser.parse_known_args()
    
    if args.file:
        web_tools_dir = get_web_tools_dir()
        index_file = os.path.join(web_tools_dir, "index.html")
        if platform.system() == "Windows":
            url = f"file:///{index_file.replace(os.sep, '/')}"
        else:
            url = f"file://{index_file}"
        print(f"使用文件协议打开: {url}")
        return 0 if open_browser(url) else 1

    url = f"http://localhost:{args.port}/index.html"
    if is_port_in_use(args.port):
        print(f"端口 {args.port} 已被占用，直接打开浏览器并退出: {url}")
        return 0 if open_browser(url) else 1

    server = start_http_server(args.port, extra_args=extra_args)
    if not server:
        # 启动与端口检测之间若被其他进程抢先占用，仍按“已占用”处理
        if is_port_in_use(args.port):
            print(f"端口 {args.port} 已被占用，直接打开浏览器并退出: {url}")
            return 0 if open_browser(url) else 1
        return 1

    success = open_browser(url)
    if success:
        print("\n提示: 服务器将在您关闭终端时停止")
        print("如果需要手动停止服务器，请按 Ctrl+C")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n正在停止 HTTP 服务器...")
            _stop_server()
            print("HTTP 服务器已停止")
    else:
        _stop_server()
        return 1

    return 0


def _stop_server():
    global _server_process
    if _server_process:
        if platform.system() == "Windows":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(_server_process.pid)], capture_output=True)
        else:
            _server_process.send_signal(signal.SIGTERM)
        _server_process = None

if __name__ == "__main__":
    sys.exit(main())
