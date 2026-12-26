# -*- coding: utf-8 -*-
"""交互式终端的跨平台进程通道。

优先级：
- POSIX：标准库 ``pty`` 打开伪终端，支持颜色、Ctrl+C、窗口大小与全屏程序；
- Windows：通过 ctypes 调用 ConPTY（Windows 10 1809+），能力等价于 POSIX PTY；
- Windows ConPTY 不可用时降级为匿名管道 + ``cmd.exe`` / ``powershell.exe``
  （基本命令可交互，但无真正的控制台信号与窗口大小通知）。

对外只暴露 :func:`spawn_shell` 返回的 :class:`PtyTransport`，上层会话逻辑
无需关心平台差异。所有句柄/文件描述符由 transport 负责回收。
"""

import ctypes
import logging
import os
import shutil
import struct
import subprocess
import sys
from typing import Any, Dict, List, Optional

from .command_cgi_util import kill_process_tree

log: logging.Logger = logging.getLogger("duck-terminal-pty")

DEFAULT_COLS: int = 100
DEFAULT_ROWS: int = 28

WINDOWS_SHELLS: Dict[str, List[str]] = {
    "cmd": ["cmd.exe", "/D", "/Q"],
    "powershell": ["powershell.exe", "-NoLogo", "-NoProfile", "-NoExit"],
}
POSIX_SHELLS: Dict[str, List[str]] = {
    "bash": ["/bin/bash", "-i"],
    "sh": ["/bin/sh", "-i"],
    "zsh": ["/bin/zsh", "-i"],
}


class PtyError(Exception):
    """启动交互式 shell 失败。"""


class PtyTransport:
    """单个终端进程的读写与尺寸控制通道。"""

    backend: str = "unknown"

    def read_chunk(self, size: int) -> bytes:
        """读取一段输出；返回空字节串表示 EOF。"""
        raise NotImplementedError

    def write(self, data: bytes) -> None:
        """向 stdin 写入字节。"""
        raise NotImplementedError

    def resize(self, cols: int, rows: int) -> None:
        """通知终端尺寸变化。"""
        raise NotImplementedError

    def returncode(self) -> Optional[int]:
        """进程已退出时返回退出码，否则返回 None。"""
        raise NotImplementedError

    def close(self) -> None:
        """终止进程并释放全部句柄。"""
        raise NotImplementedError


class PosixPtyTransport(PtyTransport):
    """POSIX ``pty`` 实现。"""

    backend = "pty"

    def __init__(self, master_fd: int, proc: "subprocess.Popen[Any]") -> None:
        self._fd = master_fd
        self._proc = proc

    def read_chunk(self, size: int) -> bytes:
        try:
            return os.read(self._fd, size)
        except OSError:
            return b""

    def write(self, data: bytes) -> None:
        try:
            os.write(self._fd, data)
        except OSError as exc:
            raise PtyError("写入终端失败: %s" % exc) from exc

    def resize(self, cols: int, rows: int) -> None:
        fcntl: Any = __import__("fcntl")
        termios: Any = __import__("termios")
        try:
            fcntl.ioctl(
                self._fd,
                termios.TIOCSWINSZ,
                struct.pack("HHHH", rows, cols, 0, 0),
            )
        except OSError:
            pass

    def returncode(self) -> Optional[int]:
        return self._proc.poll()

    def close(self) -> None:
        kill_process_tree(self._proc)
        try:
            os.close(self._fd)
        except OSError:
            pass


class PipeTransport(PtyTransport):
    """Windows 降级实现：匿名管道 + 子进程（不支持真正的 PTY 信号）。"""

    backend = "pipe"

    def __init__(self, proc: "subprocess.Popen[Any]") -> None:
        self._proc = proc
        self._closed = False

    def read_chunk(self, size: int) -> bytes:
        stream = self._proc.stdout
        if stream is None:
            return b""
        try:
            return os.read(stream.fileno(), size)
        except (OSError, ValueError):
            return b""

    def write(self, data: bytes) -> None:
        stream = self._proc.stdin
        if stream is None:
            raise PtyError("终端 stdin 已关闭")
        try:
            stream.write(data)
            stream.flush()
        except (OSError, ValueError) as exc:
            raise PtyError("写入终端失败: %s" % exc) from exc

    def resize(self, cols: int, rows: int) -> None:
        # 匿名管道没有终端窗口尺寸概念，安全忽略
        return

    def returncode(self) -> Optional[int]:
        return self._proc.poll()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        kill_process_tree(self._proc)
        for stream in (self._proc.stdin, self._proc.stdout):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


# ── Windows ConPTY ────────────────────────────────────────────

if os.name == "nt":
    from ctypes import wintypes

    class _Coord(ctypes.Structure):
        _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

    class _SecurityAttributes(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    class _StartupInfoW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", ctypes.c_ushort),
            ("cbReserved2", ctypes.c_ushort),
            ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class _StartupInfoExW(ctypes.Structure):
        _fields_ = [("StartupInfo", _StartupInfoW), ("lpAttributeList", ctypes.c_void_p)]

    class _ProcessInformation(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    _PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
    _EXTENDED_STARTUPINFO_PRESENT = 0x00080000
    _CREATE_UNICODE_ENVIRONMENT = 0x00000400
    _STARTF_USESTDHANDLES = 0x00000100
    _STARTF_USESHOWWINDOW = 0x00000001
    _SW_HIDE = 0

    def _kernel32() -> Any:
        return getattr(ctypes, "windll").kernel32

    def _configure_kernel32(k32: Any) -> None:
        k32.CreatePipe.argtypes = [
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.POINTER(_SecurityAttributes),
            wintypes.DWORD,
        ]
        k32.CreatePipe.restype = wintypes.BOOL
        k32.CreatePseudoConsole.argtypes = [
            _Coord, wintypes.HANDLE, wintypes.HANDLE, wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        k32.CreatePseudoConsole.restype = ctypes.c_long
        k32.ResizePseudoConsole.argtypes = [wintypes.HANDLE, _Coord]
        k32.ResizePseudoConsole.restype = ctypes.c_long
        k32.ClosePseudoConsole.argtypes = [wintypes.HANDLE]
        k32.ClosePseudoConsole.restype = None
        k32.InitializeProcThreadAttributeList.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
        k32.UpdateProcThreadAttribute.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t,
            ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k32.UpdateProcThreadAttribute.restype = wintypes.BOOL
        k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        k32.DeleteProcThreadAttributeList.restype = None
        k32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.c_void_p, ctypes.POINTER(_ProcessInformation),
        ]
        k32.CreateProcessW.restype = wintypes.BOOL
        k32.ReadFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.ReadFile.restype = wintypes.BOOL
        k32.WriteFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.WriteFile.restype = wintypes.BOOL
        k32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        k32.CancelIoEx.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL

    def _env_block(env: Dict[str, str]) -> ctypes.Array[Any]:
        text = "".join("%s=%s\0" % (key, value) for key, value in env.items()) + "\0"
        return ctypes.create_unicode_buffer(text)

    class ConPtyTransport(PtyTransport):
        """Windows ConPTY 实现：按键流直达伪控制台，回显与行编辑由 ConPTY 处理。"""

        backend = "conpty"

        def __init__(
            self, k32: Any, h_pc: Any, h_in: Any, h_out: Any, proc_info: Any
        ) -> None:
            self._k32 = k32
            self._pc = h_pc
            self._in = h_in
            self._out = h_out
            self._pid = int(proc_info.dwProcessId)
            self._h_process = proc_info.hProcess
            self._h_thread = proc_info.hThread
            self._closed = False

        def read_chunk(self, size: int) -> bytes:
            buf = ctypes.create_string_buffer(size)
            read = wintypes.DWORD(0)
            ok = self._k32.ReadFile(self._out, buf, size, ctypes.byref(read), None)
            if not ok or read.value == 0:
                return b""
            return buf.raw[:read.value]

        def write(self, data: bytes) -> None:
            written = wintypes.DWORD(0)
            ok = self._k32.WriteFile(
                self._in, data, len(data), ctypes.byref(written), None
            )
            if not ok or written.value != len(data):
                raise PtyError("写入 ConPTY 失败")

        def resize(self, cols: int, rows: int) -> None:
            self._k32.ResizePseudoConsole(self._pc, _Coord(cols, rows))

        def returncode(self) -> Optional[int]:
            if self._k32.WaitForSingleObject(self._h_process, 0) != 0:
                return None
            code = wintypes.DWORD(0)
            if self._k32.GetExitCodeProcess(self._h_process, ctypes.byref(code)):
                return int(code.value)
            return 0

        def close(self) -> None:
            if self._closed:
                return
            self._closed = True
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(self._pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError:
                pass
            self._k32.CancelIoEx(self._out, None)
            self._k32.ClosePseudoConsole(self._pc)
            for handle in (self._in, self._out, self._h_thread, self._h_process):
                if handle:
                    self._k32.CloseHandle(handle)

    def spawn_conpty(
        argv: List[str], env: Dict[str, str], cwd: str, cols: int, rows: int
    ) -> ConPtyTransport:
        """建立 ConPTY 并直接拉起 shell；任何 Win32 调用失败都抛出 PtyError。

        参考 xnote：管道句柄不可继承、bInheritHandles=False、STARTUPINFO 的
        标准句柄全为 NULL，由 ConPTY 代理子进程控制台 I/O；直接把 xterm 的
        按键流写入输入管道即可获得原生回显、行编辑与 UTF-8 输出。
        """
        k32 = _kernel32()
        _configure_kernel32(k32)
        h_in_r = wintypes.HANDLE()
        h_in_w = wintypes.HANDLE()
        h_out_r = wintypes.HANDLE()
        h_out_w = wintypes.HANDLE()
        h_pc = wintypes.HANDLE()
        attr_buf: Optional[ctypes.Array[Any]] = None
        proc_info = _ProcessInformation()
        created = False
        pcon_ready = False

        if not k32.CreatePipe(ctypes.byref(h_in_r), ctypes.byref(h_in_w), None, 0):
            raise PtyError("ConPTY 输入管道创建失败")
        if not k32.CreatePipe(ctypes.byref(h_out_r), ctypes.byref(h_out_w), None, 0):
            k32.CloseHandle(h_in_r)
            k32.CloseHandle(h_in_w)
            raise PtyError("ConPTY 输出管道创建失败")
        try:
            hr = k32.CreatePseudoConsole(
                _Coord(cols, rows), h_in_r, h_out_w, 0, ctypes.byref(h_pc)
            )
            if hr != 0:
                raise PtyError("CreatePseudoConsole 失败: HRESULT=0x%08X" % (hr & 0xFFFFFFFF))
            pcon_ready = True
            # ConPTY 已接管这两个句柄，父进程只保留管道外端
            k32.CloseHandle(h_in_r)
            h_in_r = wintypes.HANDLE()
            k32.CloseHandle(h_out_w)
            h_out_w = wintypes.HANDLE()

            attr_size = ctypes.c_size_t(0)
            k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(attr_size))
            attr_buf = ctypes.create_string_buffer(attr_size.value)
            if not k32.InitializeProcThreadAttributeList(
                attr_buf, 1, 0, ctypes.byref(attr_size)
            ):
                raise PtyError("InitializeProcThreadAttributeList 失败")
            if not k32.UpdateProcThreadAttribute(
                attr_buf, 0, _PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
                h_pc, ctypes.sizeof(h_pc), None, None,
            ):
                raise PtyError("UpdateProcThreadAttribute 失败")

            si_ex = _StartupInfoExW()
            si_ex.StartupInfo.cb = ctypes.sizeof(_StartupInfoExW)
            # STARTF_USESTDHANDLES + 空 std 句柄避免父进程控制台被子进程继承；
            # STARTF_USESHOWWINDOW + SW_HIDE 防止 ConPTY 拉起可见终端窗口。
            si_ex.StartupInfo.dwFlags = _STARTF_USESTDHANDLES | _STARTF_USESHOWWINDOW
            si_ex.StartupInfo.wShowWindow = _SW_HIDE
            si_ex.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)

            cmd_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
            env_buf = _env_block(env)
            flags = _EXTENDED_STARTUPINFO_PRESENT | _CREATE_UNICODE_ENVIRONMENT
            ok = k32.CreateProcessW(
                None, cmd_line, None, None, False, flags, env_buf, cwd,
                ctypes.byref(si_ex), ctypes.byref(proc_info),
            )
            if not ok:
                raise PtyError("CreateProcessW 失败: %s" % ctypes.get_last_error())
            created = True
            k32.CloseHandle(proc_info.hThread)
            proc_info.hThread = None
            return ConPtyTransport(k32, h_pc, h_in_w, h_out_r, proc_info)
        finally:
            if attr_buf is not None:
                k32.DeleteProcThreadAttributeList(attr_buf)
            if not created:
                for handle in (h_in_r, h_in_w, h_out_r, h_out_w):
                    if handle:
                        k32.CloseHandle(handle)
                if pcon_ready and h_pc.value:
                    k32.ClosePseudoConsole(h_pc)


def resolve_shell(name: str) -> List[str]:
    """把 shell 名称（含 auto）解析为 argv；未知名称回退平台默认。"""
    requested = (name or "auto").strip().lower()
    shells = WINDOWS_SHELLS if os.name == "nt" else POSIX_SHELLS
    if requested in shells:
        return list(shells[requested])
    if requested == "auto":
        if os.name == "nt":
            return list(WINDOWS_SHELLS["cmd"])
        current = os.path.basename(os.environ.get("SHELL", "") or "")
        if current in POSIX_SHELLS and shutil.which(current):
            return list(POSIX_SHELLS[current])
        for candidate in ("bash", "sh", "zsh"):
            if shutil.which(candidate):
                return list(POSIX_SHELLS[candidate])
        return list(POSIX_SHELLS["sh"])
    raise PtyError("不支持的 shell: %s" % name)


def supported_shells() -> List[str]:
    """当前平台可用的 shell 选项（供前端展示与参数校验）。"""
    return list(WINDOWS_SHELLS if os.name == "nt" else POSIX_SHELLS)


def spawn_shell(
    shell: str, cwd: str, cols: int, rows: int, env: Optional[Dict[str, str]] = None
) -> PtyTransport:
    """按平台启动交互式 shell，返回读写通道。"""
    argv = resolve_shell(shell)
    child_env: Dict[str, str] = dict(os.environ if env is None else env)
    child_env.update({
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "CLICOLOR_FORCE": "1",
        "FORCE_COLOR": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    })
    if os.name == "nt" and argv[0].lower().startswith("cmd"):
        child_env["PROMPT"] = "$P$G"

    if os.name == "nt":
        try:
            return spawn_conpty(argv, child_env, cwd, cols, rows)
        except (PtyError, OSError, ValueError) as exc:
            log.warning("ConPTY 不可用，降级为管道模式: %s", exc)

        kwargs: Dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "cwd": cwd,
            "env": child_env,
            "shell": False,
            "creationflags": (
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            ),
        }
        try:
            proc = subprocess.Popen(argv, **kwargs)
        except OSError as exc:
            raise PtyError("启动 shell 失败: %s" % exc) from exc
        return PipeTransport(proc)

    pty: Any = __import__("pty")
    fcntl: Any = __import__("fcntl")
    termios: Any = __import__("termios")

    master_fd, slave_fd = pty.openpty()
    try:
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        proc = subprocess.Popen(
            argv,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=cwd,
            env=child_env,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        os.close(master_fd)
        os.close(slave_fd)
        raise PtyError("启动 shell 失败: %s" % exc) from exc
    os.close(slave_fd)
    return PosixPtyTransport(master_fd, proc)
