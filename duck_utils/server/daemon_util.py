# -*- coding: utf-8 -*-
"""守护进程与跨平台进程/文件锁辅助（仅依赖标准库）。

供 ``clip_util``、``cron_util`` 等需要「CLI 后台拉起 + Web 状态查询」的工具复用：
PID 文件读写、进程存活检测、后台脱离启动、停止守护进程，以及跨平台文件锁。
"""

import os
import subprocess
import sys
import time
from contextlib import contextmanager
from typing import Iterator, List, Optional

from duck_utils.os_util import is_windows

LOCK_TIMEOUT: float = 5.0


# ---------------------------------------------------------------------------
# 跨平台文件锁（Windows msvcrt / Unix fcntl）
# ---------------------------------------------------------------------------
def _apply_lock(fd: int, unlock: bool = False) -> None:
    """对文件首字节加/解锁。"""
    os.lseek(fd, 0, os.SEEK_SET)
    if is_windows():
        import msvcrt
        mode = msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK
        msvcrt.locking(fd, mode, 1)
    else:
        import fcntl
        flock = getattr(fcntl, "flock", None)
        assert callable(flock)
        if unlock:
            flock(fd, getattr(fcntl, "LOCK_UN"))
        else:
            flock(fd, getattr(fcntl, "LOCK_EX") | getattr(fcntl, "LOCK_NB"))


@contextmanager
def file_lock(lock_path: str, timeout: float = LOCK_TIMEOUT) -> Iterator[None]:
    """跨平台阻塞式文件锁，超时抛 ``TimeoutError``。"""
    parent = os.path.dirname(lock_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    try:
        deadline = time.monotonic() + timeout
        while not locked:
            try:
                _apply_lock(fd)
                locked = True
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("数据文件正被其他进程占用，请稍后重试")
                time.sleep(0.02)
        try:
            yield
        finally:
            _apply_lock(fd, unlock=True)
    finally:
        os.close(fd)


# ---------------------------------------------------------------------------
# PID 文件与进程存活
# ---------------------------------------------------------------------------
def read_pid_file(path: str) -> Optional[int]:
    """读取 PID 文件，不存在或内容无效返回 None。"""
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fp:
            content = fp.read().strip()
        return int(content) if content else None
    except (ValueError, OSError):
        return None


def write_pid_file(path: str, pid: int) -> None:
    """写入当前进程 PID。"""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        fp.write(str(pid))


def remove_pid_file(path: str) -> None:
    """删除 PID 文件（忽略不存在）。"""
    try:
        os.remove(path)
    except OSError:
        pass


def _win_process_alive(pid: int) -> bool:
    """Windows 下用 OpenProcess + GetExitCodeProcess 判断进程存活。

    ``os.kill(pid, 0)`` 在部分 Windows Python 构建上会直接崩溃，故不使用。
    """
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        # 无法判断时保守认为存活，避免重复拉起守护进程
        return True


def is_process_alive(pid: int) -> bool:
    """检查进程是否存活（跨平台，不发送信号）。"""
    if pid <= 0:
        return False
    if is_windows():
        return _win_process_alive(pid)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def get_daemon_pid(pid_path: str) -> Optional[int]:
    """返回存活的守护进程 PID；未运行或为残留 PID 文件时返回 None。"""
    pid = read_pid_file(pid_path)
    if pid is not None and is_process_alive(pid):
        return pid
    return None


def is_daemon_running(pid_path: str) -> bool:
    """守护进程是否在运行。"""
    return get_daemon_pid(pid_path) is not None


def kill_process(pid: int) -> bool:
    """终止指定进程（Windows 用 taskkill，Unix 用 SIGTERM）。"""
    if pid <= 0:
        return False
    if is_windows():
        proc = subprocess.run(
            ["taskkill", "/PID", str(pid), "/F", "/T"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        return proc.returncode == 0
    try:
        import signal
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


def stop_daemon_process(pid_path: str, label: str = "守护进程", verbose: bool = False) -> bool:
    """停止守护进程并清理 PID 文件；返回是否真正终止了进程。"""
    pid = read_pid_file(pid_path)
    if pid is None:
        if verbose:
            print("%s未运行（无 PID 文件）" % label)
        return False
    if not is_process_alive(pid):
        if verbose:
            print("%s已退出（pid=%d），清理残留 PID 文件" % (label, pid))
        remove_pid_file(pid_path)
        return False
    if kill_process(pid):
        for _ in range(25):
            if not is_process_alive(pid):
                break
            time.sleep(0.2)
        remove_pid_file(pid_path)
        if verbose:
            print("已关闭%s（pid=%d）" % (label, pid))
        return True
    if verbose:
        print("无法关闭%s（pid=%d），请手动结束该进程" % (label, pid))
    return False


# ---------------------------------------------------------------------------
# 后台拉起
# ---------------------------------------------------------------------------
def resolve_python_exe() -> str:
    """返回用于拉起后台进程的解释器路径（Windows 优先无控制台窗口的 pythonw）。"""
    if not is_windows():
        return sys.executable
    exe = sys.executable
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        # GetModuleFileNameW(0, ...) 取当前进程真实可执行文件，避开 Store 别名
        n = ctypes.windll.kernel32.GetModuleFileNameW(0, buf, 1024)
        if n > 0 and os.path.exists(buf.value):
            exe = buf.value
    except Exception:
        pass
    directory = os.path.dirname(exe)
    stem, _ = os.path.splitext(os.path.basename(exe))
    if stem.endswith("w"):
        return exe
    for candidate in ("pythonw.exe", stem + "w.exe"):
        path = os.path.join(directory, candidate)
        if os.path.exists(path):
            return path
    return exe


def spawn_detached(script: str, args: List[str], log_path: str, cwd: Optional[str] = None) -> int:
    """后台脱离终端启动 ``script args``，stdout/stderr 追加到 ``log_path``，返回子进程 PID。"""
    parent = os.path.dirname(log_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    python_exe = resolve_python_exe()
    env = dict(os.environ)
    # 保证模块从当前仓库加载，而不是旧版安装包
    logf = open(log_path, "a", encoding="utf-8")
    try:
        if is_windows():
            DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            proc = subprocess.Popen(
                [python_exe, script] + args,
                stdout=logf, stderr=logf, stdin=subprocess.DEVNULL,
                cwd=cwd, env=env, creationflags=DETACHED, close_fds=True,
            )
        else:
            proc = subprocess.Popen(
                [python_exe, script] + args,
                stdout=logf, stderr=logf, stdin=subprocess.DEVNULL,
                cwd=cwd, env=env, start_new_session=True, close_fds=True,
            )
        return proc.pid
    finally:
        logf.close()
