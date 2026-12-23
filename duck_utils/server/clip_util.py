# -*- coding: utf-8 -*-
"""剪贴板历史数据层：供 ``duck-clip`` CLI / 守护进程与 WSGI 接口共用（仅标准库）。

数据存放于 ``~/.duck-rush/data/duck-clip/``（由 ``get_command_data_dir`` 决定）：

- ``history.db``  —— SQLite 历史库（文本去重、固定、搜索、自动修剪）
- ``config.json`` —— 采集间隔 / 最大条数 / 单条最大字符数
- ``daemon.pid`` / ``daemon.log`` —— 守护进程状态与日志

可用环境变量 ``DUCK_CLIP_DB`` 覆盖数据库路径（配置/日志随之落在同目录），方便测试。

典型用法::

    from duck_utils.server.clip_util import ClipStore, run_scan_once

    store = ClipStore()
    result = run_scan_once(store=store)   # 读取一次系统剪贴板并入库
    store.list_items(query="def ", limit=20)
"""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import ctypes

from duck_utils.os_util import get_command_data_dir, is_linux, is_mac, is_windows
from duck_utils.server import daemon_util

CLIP_COMMAND: str = "duck-clip"
CLIP_DB_ENV: str = "DUCK_CLIP_DB"
DATA_FILENAME: str = "history.db"
CONFIG_FILENAME: str = "config.json"

DEFAULT_INTERVAL: float = 1.0
MIN_INTERVAL: float = 0.2
MAX_INTERVAL: float = 3600.0
DEFAULT_MAX_ENTRIES: int = 500
MIN_MAX_ENTRIES: int = 10
MAX_MAX_ENTRIES: int = 100000
DEFAULT_MAX_CHARS: int = 200000
MIN_MAX_CHARS: int = 1000
MAX_MAX_CHARS: int = 5000000
HARD_MAX_CHARS: int = MAX_MAX_CHARS
MAX_DB_CHARS: int = 20000000
MAX_REQUEST_BYTES: int = 64 * 1024
MAX_READ_CHUNK: int = 65536
PREVIEW_CHARS: int = 160
PREVIEW_SCAN_CHARS: int = 4096
MAX_LIST_LIMIT: int = 200

CF_UNICODETEXT: int = 13
GMEM_MOVEABLE: int = 0x0002


class ClipError(ValueError):
    """剪贴板读写或历史存储错误。"""


class ClipboardLimitError(ClipError):
    """剪贴板内容超过大小上限，读取已中止。"""


def resolve_read_limit(max_chars: Optional[int]) -> int:
    """把外部传入的字符上限夹到允许范围，作为读取阶段的硬预算。"""
    try:
        value = int(max_chars) if max_chars is not None else DEFAULT_MAX_CHARS
    except (TypeError, ValueError):
        value = DEFAULT_MAX_CHARS
    return max(MIN_MAX_CHARS, min(value, HARD_MAX_CHARS))


def _check_write_size(text: str) -> None:
    if len(text) > HARD_MAX_CHARS:
        raise ClipError("内容超过 %d 字符上限，无法写回剪贴板" % HARD_MAX_CHARS)


def _kill_process(proc: "subprocess.Popen[bytes]") -> None:
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def format_time(ts: float) -> str:
    """时间戳转本地时间字符串。"""
    if not ts:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def hash_text(text: str) -> str:
    """计算文本内容哈希（去重依据）；分块编码避免大文本产生成倍内存峰值。"""
    digest = hashlib.sha256()
    for start in range(0, len(text), MAX_READ_CHUNK):
        digest.update(text[start:start + MAX_READ_CHUNK].encode("utf-8"))
    return digest.hexdigest()


def preview_text(text: str, limit: int = PREVIEW_CHARS) -> str:
    """生成单行预览：只扫描开头部分，超长截断加省略号。"""
    sample = text[:PREVIEW_SCAN_CHARS]
    normalized = sample.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    first_idx = -1
    for idx, line in enumerate(lines):
        if line.strip():
            first_idx = idx
            break
    first_line = " ".join(lines[first_idx].split()) if first_idx >= 0 else ""
    terminated = first_idx >= 0 and first_idx < len(lines) - 1
    if len(first_line) > limit:
        return first_line[: limit - 1] + "…"
    if len(text) > PREVIEW_SCAN_CHARS and not terminated:
        return (first_line[: limit - 1] + "…") if len(first_line) >= limit else (first_line + "…")
    return first_line


def count_lines(text: str) -> int:
    """统计行数（空串为 0）；不构造替换后的整串副本。"""
    if not text:
        return 0
    # 与 text.replace("\r\n", "\n").replace("\r", "\n").count("\n") + 1 等价
    return text.count("\n") + text.count("\r") - text.count("\r\n") + 1


def _decode_bytes(data: Optional[bytes]) -> str:
    """尽量以 UTF-8 解码；失败时回退系统首选编码。"""
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        import locale
        return data.decode(locale.getpreferredencoding(False) or "utf-8", errors="replace")
    except (LookupError, UnicodeDecodeError):
        return data.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# 剪贴板读写后端
# ---------------------------------------------------------------------------
class ClipboardBackend:
    """剪贴板后端接口。``read_text`` 返回 None 表示当前剪贴板没有文本。"""

    name: str = "base"

    def read_text(self, max_chars: Optional[int] = None) -> Optional[str]:
        """读取文本；超过 max_chars 时抛 ClipboardLimitError，避免撑爆内存。"""
        raise NotImplementedError

    def write_text(self, text: str) -> None:
        raise NotImplementedError

    def sequence(self) -> Optional[int]:
        """返回剪贴板变更序号（可用时用于跳过无变化的轮询）；不支持返回 None。"""
        return None


class CommandClipboardBackend(ClipboardBackend):
    """通过系统命令读写剪贴板（pbcopy/pbpaste、wl-clipboard、xclip、xsel、PowerShell）。"""

    def __init__(self, name: str, read_cmd: List[str], write_cmd: List[str]) -> None:
        self.name = name
        self.read_cmd = read_cmd
        self.write_cmd = write_cmd

    def read_text(self, max_chars: Optional[int] = None) -> Optional[str]:
        limit = resolve_read_limit(max_chars)
        max_bytes = limit * 4 + 4096  # UTF-8 最坏 4 字节/字符 + 命令行尾随换行
        try:
            proc = subprocess.Popen(
                self.read_cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            raise ClipError("剪贴板读取命令不可用: %s" % exc)
        chunks: List[bytes] = []
        total = 0
        read_error: Optional[BaseException] = None

        def _read_stream() -> None:
            nonlocal total, read_error
            assert proc.stdout is not None
            try:
                while True:
                    chunk = proc.stdout.read(MAX_READ_CHUNK)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        read_error = ClipboardLimitError(
                            "剪贴板内容超过 %d 字符（读取已中止，约 %d 字节）" % (limit, total))
                        return
                    chunks.append(chunk)
            except OSError as exc:
                read_error = exc

        reader = threading.Thread(target=_read_stream, daemon=True)
        reader.start()
        reader.join(timeout=5.0)
        try:
            if reader.is_alive():
                _kill_process(proc)
                return None
            if read_error is not None:
                _kill_process(proc)
                raise read_error
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _kill_process(proc)
            return None
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
        if proc.returncode != 0:
            # 空剪贴板或非文本内容时命令通常返回非 0
            return None
        return _decode_bytes(b"".join(chunks))

    def write_text(self, text: str) -> None:
        _check_write_size(text)
        try:
            subprocess.run(
                self.write_cmd, input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=5, check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ClipError("写入剪贴板失败: %s" % exc)


class WindowsClipboardBackend(ClipboardBackend):
    """Windows 原生剪贴板（ctypes 调 user32/kernel32，无需启动 PowerShell）。"""

    name: str = "windows-ctypes"

    def __init__(self) -> None:
        self._user32: Any = None
        self._kernel32: Any = None
        self._setup()

    def _setup(self) -> None:
        from ctypes import wintypes
        user32: Any = ctypes.windll.user32
        kernel32: Any = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.CloseClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
        kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
        kernel32.GlobalSize.restype = ctypes.c_size_t
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p
        self._user32 = user32
        self._kernel32 = kernel32

    def _open(self) -> bool:
        """打开剪贴板；被其他程序占用时短暂重试。"""
        for _ in range(10):
            if self._user32.OpenClipboard(None):
                return True
            time.sleep(0.02)
        return False

    def sequence(self) -> Optional[int]:
        return int(self._user32.GetClipboardSequenceNumber())

    def read_text(self, max_chars: Optional[int] = None) -> Optional[str]:
        limit = resolve_read_limit(max_chars)
        max_bytes = (limit + 1) * 2 + 64  # UTF-16LE + NUL + GlobalSize 对齐余量
        if not self._open():
            return None
        try:
            if not self._user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                return None
            handle = self._user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            size = int(self._kernel32.GlobalSize(handle))
            if size > max_bytes:
                raise ClipboardLimitError(
                    "剪贴板内容超过 %d 字符（约 %d 字节，上限 %d 字符）"
                    % (limit, size // 2, limit))
            addr = self._kernel32.GlobalLock(handle)
            if not addr:
                return None
            try:
                # 有界读取，绝不无界扫描剪贴板内存
                count = max(1, min(size // 2, limit + 32)) if size > 0 else limit + 1
                raw: str = ctypes.wstring_at(addr, count)
            finally:
                self._kernel32.GlobalUnlock(handle)
            nul = raw.find("\x00")
            if nul < 0:
                raise ClipboardLimitError("剪贴板内容超过 %d 字符" % limit)
            return raw[:nul]
        finally:
            self._user32.CloseClipboard()

    def write_text(self, text: str) -> None:
        _check_write_size(text)
        if not self._open():
            raise ClipError("无法打开剪贴板（可能被其他程序占用）")
        try:
            if not self._user32.EmptyClipboard():
                raise ClipError("清空剪贴板失败")
            data = text.encode("utf-16-le") + b"\x00\x00"
            handle = self._kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not handle:
                raise ClipError("剪贴板内存分配失败")
            addr = self._kernel32.GlobalLock(handle)
            if not addr:
                self._kernel32.GlobalFree(handle)
                raise ClipError("剪贴板内存锁定失败")
            try:
                ctypes.memmove(addr, data, len(data))
            finally:
                self._kernel32.GlobalUnlock(handle)
            if not self._user32.SetClipboardData(CF_UNICODETEXT, handle):
                self._kernel32.GlobalFree(handle)
                raise ClipError("写入剪贴板失败")
        finally:
            self._user32.CloseClipboard()


def create_backend() -> ClipboardBackend:
    """按当前平台创建剪贴板后端。"""
    if is_windows():
        try:
            return WindowsClipboardBackend()
        except Exception:
            return CommandClipboardBackend(
                "powershell",
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                ["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"],
            )
    if is_mac():
        return CommandClipboardBackend("pbcopy/pbpaste", ["pbpaste"], ["pbcopy"])
    if is_linux():
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
            return CommandClipboardBackend(
                "wl-clipboard", ["wl-paste", "--no-newline"], ["wl-copy"])
        candidates: List[Tuple[str, Optional[str], List[str], List[str]]] = [
            ("xclip", "xclip", ["xclip", "-selection", "clipboard", "-o"],
             ["xclip", "-selection", "clipboard"]),
            ("xsel", "xsel", ["xsel", "--clipboard", "--output"],
             ["xsel", "--clipboard", "--input"]),
            ("wl-clipboard", "wl-paste", ["wl-paste", "--no-newline"], ["wl-copy"]),
        ]
        for name, exe, read_cmd, write_cmd in candidates:
            if exe and shutil.which(exe):
                return CommandClipboardBackend(name, read_cmd, write_cmd)
        raise ClipError("未找到可用的剪贴板工具，请安装 wl-clipboard / xclip / xsel")
    raise ClipError("当前操作系统暂不支持剪贴板访问")


# ---------------------------------------------------------------------------
# 路径与配置
# ---------------------------------------------------------------------------
def resolve_clip_db_path(db_path: Optional[str] = None) -> str:
    """数据库路径优先级：参数 > 环境变量 DUCK_CLIP_DB > 命令专属数据目录。"""
    chosen = db_path or os.environ.get(CLIP_DB_ENV, "").strip()
    if chosen:
        return os.path.abspath(os.path.expanduser(chosen))
    return os.path.join(get_command_data_dir(CLIP_COMMAND), DATA_FILENAME)


def resolve_clip_dir(db_path: Optional[str] = None) -> str:
    return os.path.dirname(resolve_clip_db_path(db_path))


def get_daemon_pid_path(db_path: Optional[str] = None) -> str:
    return os.path.join(resolve_clip_dir(db_path), "daemon.pid")


def get_daemon_log_path(db_path: Optional[str] = None) -> str:
    return os.path.join(resolve_clip_dir(db_path), "daemon.log")


def default_config() -> Dict[str, Any]:
    return {
        "interval": DEFAULT_INTERVAL,
        "max_entries": DEFAULT_MAX_ENTRIES,
        "max_text_chars": DEFAULT_MAX_CHARS,
    }


def _clamp(value: Any, low: float, high: float, fallback: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return fallback
    if num != num:  # NaN
        return fallback
    return max(low, min(high, num))


def normalize_config(raw: Any) -> Dict[str, Any]:
    """把任意来源的配置规整为合法值。"""
    data = raw if isinstance(raw, dict) else {}
    return {
        "interval": round(_clamp(data.get("interval"), MIN_INTERVAL, MAX_INTERVAL,
                                 DEFAULT_INTERVAL), 3),
        "max_entries": int(_clamp(data.get("max_entries"), MIN_MAX_ENTRIES, MAX_MAX_ENTRIES,
                                  float(DEFAULT_MAX_ENTRIES))),
        "max_text_chars": int(_clamp(data.get("max_text_chars"), MIN_MAX_CHARS, MAX_MAX_CHARS,
                                     float(DEFAULT_MAX_CHARS))),
    }


# ---------------------------------------------------------------------------
# 历史存储
# ---------------------------------------------------------------------------
class ClipStore:
    """剪贴板历史 SQLite 存储；每次操作独立连接，可被 CLI / 守护进程 / Web 并发使用。"""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = resolve_clip_db_path(db_path)
        self.config_path = os.path.join(os.path.dirname(self.db_path), CONFIG_FILENAME)
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._init_db()

    # -- 基础 --
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            try:
                conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.DatabaseError:
                pass
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    hash TEXT NOT NULL UNIQUE,
                    text TEXT NOT NULL,
                    preview TEXT NOT NULL DEFAULT '',
                    size INTEGER NOT NULL DEFAULT 0,
                    lines INTEGER NOT NULL DEFAULT 0,
                    pin INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_entries_created ON entries(created_at DESC);
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                """
            )
            columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(entries)")}
            if "lines" not in columns:
                conn.execute("ALTER TABLE entries ADD COLUMN lines INTEGER NOT NULL DEFAULT 0")
                conn.execute(
                    "UPDATE entries SET lines = "
                    "(length(text) - length(replace(text, char(10), ''))) + 1"
                )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _get_meta(conn: sqlite3.Connection, key: str) -> Optional[str]:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    @staticmethod
    def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    # -- 配置 --
    def get_config(self) -> Dict[str, Any]:
        raw: Any = {}
        if os.path.isfile(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as fp:
                    raw = json.load(fp)
            except (OSError, ValueError):
                raw = {}
        return normalize_config(raw)

    def update_config(self, **changes: Any) -> Dict[str, Any]:
        config = self.get_config()
        for key, value in changes.items():
            if value is None:
                continue
            if key not in ("interval", "max_entries", "max_text_chars"):
                raise ClipError("未知配置项: %s" % key)
            config[key] = value
        merged = normalize_config(config)
        parent = os.path.dirname(self.config_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".clip-cfg-", suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                json.dump(merged, fp, ensure_ascii=False, indent=2)
                fp.write("\n")
            os.replace(tmp_path, self.config_path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        return merged

    # -- 记录转换 --
    @staticmethod
    def _row_to_item(row: sqlite3.Row, with_text: bool = True) -> Dict[str, Any]:
        fields = row.keys()
        text = str(row["text"]) if with_text and "text" in fields else ""
        lines = int(row["lines"]) if "lines" in fields else count_lines(text)
        item: Dict[str, Any] = {
            "id": int(row["id"]),
            "hash": str(row["hash"]),
            "preview": str(row["preview"]),
            "size": int(row["size"]),
            "lines": lines,
            "pin": bool(row["pin"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }
        if with_text:
            item["text"] = text
        return item

    # -- 写操作 --
    @staticmethod
    def _trim_entries(conn: sqlite3.Connection, max_entries: int) -> None:
        """按条数与总字符数修剪未固定记录（固定项始终保留）。"""
        conn.execute(
            "DELETE FROM entries WHERE pin = 0 AND id NOT IN ("
            "SELECT id FROM entries WHERE pin = 0 "
            "ORDER BY created_at DESC, id DESC LIMIT ?)",
            (max_entries,),
        )
        row = conn.execute("SELECT COALESCE(SUM(size), 0) AS c FROM entries").fetchone()
        total_chars = int(row["c"]) if row is not None else 0
        if total_chars <= MAX_DB_CHARS:
            return
        victims = conn.execute(
            "SELECT id, size FROM entries WHERE pin = 0 ORDER BY created_at ASC, id ASC"
        ).fetchall()
        for victim in victims:
            if total_chars <= MAX_DB_CHARS:
                break
            conn.execute("DELETE FROM entries WHERE id = ?", (int(victim["id"]),))
            total_chars -= int(victim["size"])

    def capture_text(self, text: str, now: Optional[float] = None) -> Dict[str, Any]:
        """记录一次剪贴板文本：与上次相同则跳过，已存在则置顶，新内容则插入并修剪。"""
        self._init_db()
        ts = time.time() if now is None else float(now)
        if not text or not text.strip():
            return {"status": "skipped", "reason": "空白内容", "item": None}
        config = self.get_config()
        max_chars = int(config["max_text_chars"])
        max_entries = int(config["max_entries"])
        # 先分块计算哈希（峰值 ~64KB），超限时在构造预览/入库前直接中止
        digest = hash_text(text)

        conn = self._connect()
        try:
            with conn:
                last_hash = self._get_meta(conn, "last_hash")
                if last_hash == digest:
                    return {"status": "duplicate", "reason": "与上次内容相同", "item": None}
                self._set_meta(conn, "last_hash", digest)
                if len(text) > max_chars:
                    return {
                        "status": "skipped",
                        "reason": "内容超过最大长度 %d 字符（实际 %d）" % (max_chars, len(text)),
                        "item": None,
                    }
                row = conn.execute("SELECT id FROM entries WHERE hash = ?", (digest,)).fetchone()
                if row is not None:
                    conn.execute(
                        "UPDATE entries SET created_at = ?, updated_at = ? WHERE id = ?",
                        (ts, ts, int(row["id"])),
                    )
                    status = "bumped"
                    entry_id = int(row["id"])
                else:
                    cur = conn.execute(
                        "INSERT INTO entries"
                        "(hash, text, preview, size, lines, pin, created_at, updated_at) "
                        "VALUES(?, ?, ?, ?, ?, 0, ?, ?)",
                        (digest, text, preview_text(text), len(text), count_lines(text), ts, ts),
                    )
                    entry_id = int(cur.lastrowid or 0)
                    status = "added"
                    self._trim_entries(conn, max_entries)
                new_row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
                item = self._row_to_item(new_row, with_text=True) if new_row is not None else None
                return {"status": status, "reason": "", "item": item}
        finally:
            conn.close()

    def get_item(self, item_id: int) -> Optional[Dict[str, Any]]:
        self._init_db()
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM entries WHERE id = ?", (int(item_id),)).fetchone()
            return None if row is None else self._row_to_item(row, with_text=True)
        finally:
            conn.close()

    def list_items(
        self,
        query: str = "",
        pinned: Optional[bool] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """分页列出历史（固定项优先，其余按最近时间倒序）。返回 (列表, 总数)。"""
        self._init_db()
        limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        offset = max(0, int(offset))
        where: List[str] = []
        params: List[Any] = []
        keyword = (query or "").strip()
        if keyword:
            escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("text LIKE ? ESCAPE '\\'")
            params.append("%" + escaped + "%")
        if pinned is not None:
            where.append("pin = ?")
            params.append(1 if pinned else 0)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        conn = self._connect()
        try:
            total_row = conn.execute(
                "SELECT COUNT(*) AS c FROM entries" + clause, params).fetchone()
            total = int(total_row["c"]) if total_row is not None else 0
            # 只取元数据列，不把大段 text 从 SQLite 读进 Python
            rows = conn.execute(
                "SELECT id, hash, preview, size, lines, pin, created_at, updated_at "
                "FROM entries" + clause +
                " ORDER BY pin DESC, created_at DESC, id DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
            return [self._row_to_item(r, with_text=False) for r in rows], total
        finally:
            conn.close()

    def set_pin(self, item_id: int, pinned: bool) -> Dict[str, Any]:
        self._init_db()
        conn = self._connect()
        try:
            with conn:
                cur = conn.execute(
                    "UPDATE entries SET pin = ?, updated_at = ? WHERE id = ?",
                    (1 if pinned else 0, time.time(), int(item_id)),
                )
                if cur.rowcount == 0:
                    raise ClipError("记录不存在: #%s" % item_id)
            row = conn.execute(
                "SELECT id, hash, preview, size, lines, pin, created_at, updated_at "
                "FROM entries WHERE id = ?", (int(item_id),)
            ).fetchone()
            if row is None:
                raise ClipError("记录不存在: #%s" % item_id)
            return self._row_to_item(row, with_text=False)
        finally:
            conn.close()

    def delete(self, item_id: int) -> bool:
        self._init_db()
        conn = self._connect()
        try:
            with conn:
                cur = conn.execute("DELETE FROM entries WHERE id = ?", (int(item_id),))
                return cur.rowcount > 0
        finally:
            conn.close()

    def clear(self, keep_pinned: bool = False) -> int:
        self._init_db()
        conn = self._connect()
        try:
            with conn:
                if keep_pinned:
                    cur = conn.execute("DELETE FROM entries WHERE pin = 0")
                else:
                    cur = conn.execute("DELETE FROM entries")
                return cur.rowcount
        finally:
            conn.close()

    def copy_item(self, item_id: int, backend: ClipboardBackend) -> Dict[str, Any]:
        """把历史记录写回系统剪贴板并置顶（同时更新 last_hash 避免被再次采集）。"""
        item = self.get_item(item_id)
        if item is None:
            raise ClipError("记录不存在: #%s" % item_id)
        backend.write_text(str(item["text"]))
        now = time.time()
        conn = self._connect()
        try:
            with conn:
                self._set_meta(conn, "last_hash", str(item["hash"]))
                conn.execute(
                    "UPDATE entries SET created_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, int(item_id)),
                )
        finally:
            conn.close()
        return item

    def stats(self) -> Dict[str, Any]:
        """统计信息：总数、固定数、占用字节等。"""
        self._init_db()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(pin), 0) AS pinned, "
                "COALESCE(SUM(size), 0) AS chars FROM entries").fetchone()
            total = int(row["total"]) if row is not None else 0
            pinned = int(row["pinned"]) if row is not None else 0
            chars = int(row["chars"]) if row is not None else 0
            return {
                "total": total,
                "pinned": pinned,
                "chars": chars,
                "db_size": os.path.getsize(self.db_path) if os.path.isfile(self.db_path) else 0,
            }
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# 采集与守护进程
# ---------------------------------------------------------------------------
def run_scan_once(
    store: Optional[ClipStore] = None,
    backend: Optional[ClipboardBackend] = None,
) -> Dict[str, Any]:
    """读取一次系统剪贴板并写入历史；返回 scan 结果字典。"""
    store = store or ClipStore()
    max_chars = int(store.get_config()["max_text_chars"])
    try:
        backend = backend or create_backend()
        text = backend.read_text(max_chars=max_chars)
    except ClipboardLimitError as exc:
        return {"status": "skipped", "reason": str(exc), "item": None}
    except ClipError as exc:
        return {"status": "error", "reason": str(exc), "item": None}
    if text is None:
        return {"status": "skipped", "reason": "剪贴板为空或非文本内容", "item": None}
    return store.capture_text(text)


def daemon_running(db_path: Optional[str] = None) -> bool:
    return daemon_util.is_daemon_running(get_daemon_pid_path(db_path))


def daemon_pid(db_path: Optional[str] = None) -> Optional[int]:
    return daemon_util.get_daemon_pid(get_daemon_pid_path(db_path))


def get_daemon_script() -> str:
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(repo_root, "duck_rush", "os", "duck-clip.py")


def start_daemon(db_path: Optional[str] = None) -> bool:
    """后台启动采集守护进程；已在运行返回 False。"""
    if daemon_running(db_path):
        return False
    script = get_daemon_script()
    if not os.path.isfile(script):
        raise ClipError("找不到 duck-clip.py: %s" % script)
    pid = daemon_util.spawn_detached(script, ["daemon"], get_daemon_log_path(db_path))
    # 等待 PID 文件出现，便于调用方立即查询状态
    pid_path = get_daemon_pid_path(db_path)
    for _ in range(25):
        if daemon_util.read_pid_file(pid_path) == pid:
            return True
        time.sleep(0.04)
    return True


def stop_daemon(db_path: Optional[str] = None, verbose: bool = False) -> bool:
    return daemon_util.stop_daemon_process(
        get_daemon_pid_path(db_path), label="剪贴板采集守护进程", verbose=verbose)


def daemon_loop(
    db_path: Optional[str] = None,
    poll_interval: Optional[float] = None,
    once: bool = False,
) -> int:
    """守护进程主循环：定时读取剪贴板并记录变化。``once=True`` 时只扫描一次。"""
    store = ClipStore(db_path)
    if once:
        result = run_scan_once(store=store)
        return 0 if result.get("status") != "error" else 1

    pid_path = get_daemon_pid_path(db_path)
    daemon_util.write_pid_file(pid_path, os.getpid())
    last_seq: Optional[int] = None
    backend: Optional[ClipboardBackend] = None
    try:
        while True:
            config = store.get_config()
            interval = float(poll_interval if poll_interval is not None else config["interval"])
            try:
                if backend is None:
                    backend = create_backend()
                seq = backend.sequence()
                if seq is None or seq != last_seq:
                    text = backend.read_text(max_chars=int(config["max_text_chars"]))
                    last_seq = seq
                    if text is not None:
                        store.capture_text(text)
            except ClipboardLimitError as exc:
                sys.stderr.write("[duck-clip] %s %s\n" % (format_time(time.time()), exc))
                sys.stderr.flush()
            except (ClipError, OSError, subprocess.SubprocessError) as exc:
                sys.stderr.write("[duck-clip] %s %s\n" % (format_time(time.time()), exc))
                sys.stderr.flush()
                backend = None
            time.sleep(max(MIN_INTERVAL, interval))
    except KeyboardInterrupt:
        pass
    finally:
        if daemon_util.read_pid_file(pid_path) == os.getpid():
            daemon_util.remove_pid_file(pid_path)
    return 0
