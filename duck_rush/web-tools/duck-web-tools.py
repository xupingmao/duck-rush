#!/usr/bin/env python3
"""
Duck Web Tools Launcher
跨平台命令行工具，用于启动 HTTP 服务器并打开 web-tools-index.html 文件
支持 Windows、Linux 和 MacOS 三大系统

Usage:
    duck-web-tools.py         # 默认启动 HTTP 服务器并打开工具中心
    duck-web-tools.py --file  # 使用文件协议打开（附件读写不可用）
    duck-web-tools.py --restart  # 停止旧服务器后重新启动（仅 HTTP 模式）
    duck-web-tools.py --help  # 显示帮助信息
    duck-web-tools.py --version  # 显示版本信息

端口优先级：参数 --port > 环境变量 DUCK_SERVER_PORT > 默认值 8000。
端口被占用时不再启动新服务器，直接打开浏览器并退出；
使用 --restart 可先停止该端口上的旧服务器再启动（仅停止可识别的 duck-web-tools 服务器）。

Examples:
    # 默认：启动 8000 端口的 HTTP 服务器并打开浏览器
    duck-web-tools.py

    # 指定 HTTP 端口
    duck-web-tools.py --port 3000

    # 通过环境变量指定 HTTP 端口
    DUCK_SERVER_PORT=3000 duck-web-tools.py

    # 重启已有服务器（停止旧进程后用同一端口重新启动）
    duck-web-tools.py --restart
    duck-web-tools.py --restart --port 3000

    # 使用文件协议打开
    duck-web-tools.py --file
"""

import os
import platform
import re
import subprocess
import sys
import argparse
import time
import signal
import socket
from typing import Any, List, Optional

# 服务端实现在 web-tools/server/ 下；兼容直接执行与测试加载两种路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port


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


def get_web_tools_dir() -> str:
    return os.path.dirname(os.path.abspath(__file__))


def get_server_script() -> str:
    return os.path.join(get_web_tools_dir(), "duck-server.py")


def _unique_pids(pids: List[int]) -> List[int]:
    """去重并排序 PID。"""
    return sorted(set(pid for pid in pids if pid > 0))


def _run_command(cmd: List[str]) -> str:
    """执行只读命令并返回标准输出；命令不存在或超时返回空字符串。"""
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            errors="replace",
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout or ""


def parse_windows_netstat_pids(text: str, port: int) -> List[int]:
    """解析 Windows `netstat -ano -p TCP`，返回监听指定端口的 PID。"""
    suffix = ":%d" % port
    pids: List[int] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].lower() != "tcp":
            continue
        if parts[3].upper() != "LISTENING" or not parts[1].endswith(suffix):
            continue
        if parts[4].isdigit():
            pids.append(int(parts[4]))
    return _unique_pids(pids)


def parse_lsof_pids(text: str) -> List[int]:
    """解析 `lsof -t` 的输出（每行一个 PID）。"""
    pids: List[int] = []
    for line in text.splitlines():
        token = line.strip()
        if token.isdigit():
            pids.append(int(token))
    return _unique_pids(pids)


def parse_ss_pids(text: str, port: int) -> List[int]:
    """解析 Linux `ss -n -p -l -t` 的输出，返回监听指定端口的 PID。"""
    suffix = ":%d" % port
    pids: List[int] = []
    for line in text.splitlines():
        if not any(":" in part and part.endswith(suffix) for part in line.split()):
            continue
        for match in re.finditer(r"pid=(\d+)", line):
            pids.append(int(match.group(1)))
    return _unique_pids(pids)


def parse_fuser_pids(text: str) -> List[int]:
    """解析 `fuser -n tcp <port>` 的输出。"""
    pids: List[int] = []
    for token in text.replace("\n", " ").split():
        if token.isdigit():
            pids.append(int(token))
    return _unique_pids(pids)


def find_server_pids(port: int) -> List[int]:
    """查找本机监听指定端口的进程 PID（跨平台）。"""
    system = platform.system()
    if system == "Windows":
        return parse_windows_netstat_pids(_run_command(["netstat", "-ano", "-p", "TCP"]), port)

    lsof_cmd = ["lsof", "-nP", "-iTCP:%d" % port, "-sTCP:LISTEN", "-t"]
    pids = parse_lsof_pids(_run_command(lsof_cmd))
    if pids:
        return pids

    if system == "Darwin":
        return []

    pids = parse_ss_pids(_run_command(["ss", "-H", "-n", "-p", "-l", "-t"]), port)
    if pids:
        return pids
    return parse_fuser_pids(_run_command(["fuser", "-n", "tcp", str(port)]))


def read_command_line(pid: int) -> str:
    """读取进程命令行；无法读取时返回空字符串。"""
    system = platform.system()
    if system == "Windows":
        script = "(Get-CimInstance Win32_Process -Filter 'ProcessId=%d').CommandLine" % pid
        cmdline = _run_command(["powershell", "-NoProfile", "-NonInteractive", "-Command", script]).strip()
        if not cmdline:
            cmdline = _run_command(
                ["wmic", "process", "where", "ProcessId=%d" % pid, "get", "CommandLine"]
            ).strip()
        return cmdline
    if system == "Linux":
        try:
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                return f.read().replace(b"\0", b" ").decode("utf-8", errors="replace")
        except OSError:
            return ""
    return _run_command(["ps", "-p", str(pid), "-o", "command="]).strip()


def is_duck_server_command(cmdline: str) -> bool:
    """确认命令行属于 duck-web-tools 的服务器进程。"""
    lowered = cmdline.lower().replace("\\", "/")
    return "duck-server.py" in lowered or "duck_server" in lowered


def terminate_server_process(pid: int, force: bool = False) -> None:
    """终止指定进程；跳过当前进程及无效 PID。"""
    if pid <= 0 or pid == os.getpid():
        return
    if platform.system() == "Windows":
        if force:
            _run_command(["taskkill", "/F", "/T", "/PID", str(pid)])
        else:
            _run_command(["taskkill", "/T", "/PID", str(pid)])
        return
    try:
        # Windows 的 signal 模块没有 SIGKILL，用 getattr 保持跨平台类型检查通过
        sig = getattr(signal, "SIGKILL", signal.SIGTERM) if force else signal.SIGTERM
        os.kill(pid, sig)
    except OSError:
        pass


def wait_for_port_release(port: int, timeout: float = 3.0) -> bool:
    """等待端口释放。"""
    deadline = time.time() + timeout
    while is_port_in_use(port):
        if time.time() >= deadline:
            return False
        time.sleep(0.1)
    return True


def stop_existing_server(port: int) -> bool:
    """停止占用端口的旧 duck-web-tools 服务器；没有旧服务器时返回 True。"""
    pids = find_server_pids(port)
    if not pids:
        return True

    targets: List[int] = []
    for pid in pids:
        cmdline = read_command_line(pid)
        if not cmdline or not is_duck_server_command(cmdline):
            print(
                "错误: 端口 %d 上的进程 %d 不是 duck-web-tools 服务器，未停止（命令行: %s）"
                % (port, pid, cmdline or "未知"),
                file=sys.stderr,
            )
            return False
        targets.append(pid)

    pid_text = ", ".join(str(pid) for pid in targets)
    print("正在停止端口 %d 上的旧服务器（PID: %s）..." % (port, pid_text))
    for pid in targets:
        terminate_server_process(pid)
    if wait_for_port_release(port):
        print("旧服务器已停止")
        return True

    for pid in targets:
        terminate_server_process(pid, force=True)
    if wait_for_port_release(port):
        print("旧服务器已停止")
        return True

    print("错误: 无法停止端口 %d 上的旧服务器（PID: %s）" % (port, pid_text), file=sys.stderr)
    return False


_server_process: Optional[subprocess.Popen[Any]] = None


def start_http_server(
    port: int = DEFAULT_PORT, extra_args: Optional[List[str]] = None
) -> Optional[subprocess.Popen[Any]]:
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


def open_browser(url: str) -> bool:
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


def main(argv: Optional[List[str]] = None) -> int:
    """
    主函数
    """
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description='跨平台命令行工具，默认启动 HTTP 服务器并打开 Web 工具中心',
        epilog=(
            '示例:\n'
            '  duck-web-tools.py  # 默认启动 HTTP 服务器并打开浏览器\n'
            '  duck-web-tools.py --port 3000  # 指定 HTTP 端口\n'
            '  duck-web-tools.py --restart  # 停止旧服务器后重新启动\n'
            '  duck-web-tools.py --file  # 使用文件协议打开\n'
            '  duck-web-tools.py --debug-log  # 传入额外参数给 duck-server'
        ),
    )

    # 添加可选参数
    parser.add_argument('--version', action='version', version='duck-web-tools 1.2')
    parser.add_argument('--verbose', '-v', action='store_true', help='启用详细输出模式')
    parser.add_argument('--http', action='store_true', help='使用 HTTP 协议打开（默认行为，保留兼容）')
    parser.add_argument('--file', action='store_true', help='使用文件协议打开（附件读写不可用）')
    parser.add_argument(
        '--port', '-p', type=int, default=None,
        help=f'HTTP 服务器端口 (优先级: 参数 > 环境变量 {PORT_ENV_VAR} > 默认值 {DEFAULT_PORT})',
    )
    parser.add_argument(
        '--restart', action='store_true',
        help='停止该端口上的旧服务器后重新启动（仅 HTTP 模式，不会停止其他程序）',
    )

    args, extra_args = parser.parse_known_args(argv)
    port = resolve_port(args.port)

    if args.file:
        if args.restart:
            print("错误: --restart 仅支持 HTTP 模式，不能与 --file 同时使用", file=sys.stderr)
            return 2
        web_tools_dir = get_web_tools_dir()
        index_file = os.path.join(web_tools_dir, "index.html")
        if platform.system() == "Windows":
            url = f"file:///{index_file.replace(os.sep, '/')}"
        else:
            url = f"file://{index_file}"
        print(f"使用文件协议打开: {url}")
        return 0 if open_browser(url) else 1

    url = f"http://localhost:{port}/index.html"
    if args.restart:
        if not stop_existing_server(port):
            return 1
    elif is_port_in_use(port):
        print(f"端口 {port} 已被占用，直接打开浏览器并退出: {url}")
        return 0 if open_browser(url) else 1

    server = start_http_server(port, extra_args=extra_args)
    if not server:
        # 启动与端口检测之间若被其他进程抢先占用，仍按“已占用”处理
        if is_port_in_use(port):
            print(f"端口 {port} 已被占用，直接打开浏览器并退出: {url}")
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


def _stop_server() -> None:
    global _server_process
    process = _server_process
    if process is None:
        return
    if platform.system() == "Windows":
        _run_command(["taskkill", "/F", "/T", "/PID", str(process.pid)])
    else:
        try:
            process.send_signal(signal.SIGTERM)
        except OSError:
            pass
    _server_process = None


if __name__ == "__main__":
    sys.exit(main())
