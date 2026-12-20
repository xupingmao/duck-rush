# -*- coding: utf-8 -*-
"""后台 HTTP 服务的统一启动器（仅依赖标准库）。

把「拉起服务脚本 → 等待端口就绪 → 失败时清理进程」这一整套流程集中在这里，
供 ``duck-web-tools`` / ``duck-md`` 等命令行入口复用，避免每个脚本各写一份。

典型用法::

    from duck_utils.server import server_launcher
    proc = server_launcher.start_server(port, script_path, cwd=web_tools_dir)
    ...
    server_launcher.stop_server(proc)
"""

import platform
import signal
import socket
import subprocess
import sys
import time
from typing import Any, List, Optional, Sequence

DEFAULT_START_TIMEOUT: float = 5.0


def is_port_in_use(port: int, host: str = "127.0.0.1", timeout: float = 0.3) -> bool:
    """检测本机端口是否已有服务监听。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_for_server(
    port: int,
    process: Optional[subprocess.Popen[Any]] = None,
    timeout: float = DEFAULT_START_TIMEOUT,
    host: str = "127.0.0.1",
) -> bool:
    """等待服务开始监听端口；传入的进程提前退出时立即返回失败。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if is_port_in_use(port, host=host):
            return True
        if process is not None and process.poll() is not None:
            return False
        time.sleep(0.1)
    return False


def build_server_command(
    script_path: str,
    port: int,
    extra_args: Optional[Sequence[str]] = None,
) -> List[str]:
    """构造启动命令；使用当前解释器绝对路径，避免 shell 与 PATH 差异。"""
    cmd = [sys.executable, script_path, "--port", str(port)]
    if extra_args:
        cmd.extend(str(arg) for arg in extra_args)
    return cmd


def start_server(
    port: int,
    script_path: str,
    cwd: Optional[str] = None,
    extra_args: Optional[Sequence[str]] = None,
    timeout: float = DEFAULT_START_TIMEOUT,
) -> Optional[subprocess.Popen[Any]]:
    """启动后台 HTTP 服务，成功且端口就绪时返回进程对象。

    失败（无法创建进程或端口迟迟未就绪）时输出原因并清理刚启动的进程，返回 None。
    """
    cmd = build_server_command(script_path, port, extra_args)
    print("服务器命令: " + " ".join(cmd))
    try:
        process = subprocess.Popen(cmd, cwd=cwd)
    except OSError as e:
        print("错误: 启动 HTTP 服务器失败 - %s" % e, file=sys.stderr)
        return None

    if not wait_for_server(port, process=process, timeout=timeout):
        print(
            "错误: 服务器启动后端口 %d 未就绪，可能已被占用或启动失败" % port,
            file=sys.stderr,
        )
        stop_server(process)
        return None

    print("HTTP 服务器已启动，端口: %d" % port)
    return process


def stop_server(process: Optional[subprocess.Popen[Any]]) -> None:
    """停止后台服务进程；Windows 上按 PID 强制终止。"""
    if process is None:
        return
    if platform.system() == "Windows":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True
        )
    else:
        process.send_signal(signal.SIGTERM)
