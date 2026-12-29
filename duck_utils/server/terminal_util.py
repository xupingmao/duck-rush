# -*- coding: utf-8 -*-
"""Web 终端会话管理（供 HTTP 服务主进程的 ``IN_PROCESS_ROUTES`` 调用）。

设计要点：
- 会话位于 HTTP 服务主进程，由 ``duck_server`` 注册为进程内路由，不经过
  WSGI worker 池（worker 无法跨请求保持 shell 子进程）；
- 输出经独立读取线程写入有界环形缓冲（超出丢弃最旧字节），前端按字节游标
  ``seq`` 长轮询增量拉取，避免无界内存增长与重复输出；
- 仅允许本机访问（``ALLOWED_CLIENT_HOSTS``），会话 id 使用随机令牌，初始
  工作目录不做根目录限制（仅校验存在性与长度），所有输入/输出/会话数/超时均有
  明确 ``MAX_*`` / ``MIN_*`` 上限。
"""

import base64
import binascii
import json
import logging
import os
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from .cgi_util import ApiResult
from .terminal_pty import DEFAULT_COLS, DEFAULT_ROWS, PtyError, spawn_shell, supported_shells

log: logging.Logger = logging.getLogger("duck-terminal")

API_PATH: str = "/api/terminal"
API_PATHS: Tuple[str, ...] = tuple(
    API_PATH + "/" + action
    for action in ("open", "input", "poll", "resize", "close", "stats")
)

ALLOWED_CLIENT_HOSTS: Tuple[str, ...] = ("127.0.0.1", "::1", "localhost")

# ── 资源限额（含单位） ──────────────────────────────────────────
MAX_REQUEST_BYTES: int = 32 * 1024          # 单次请求体 32 KB
MAX_INPUT_BYTES: int = 16 * 1024            # 单次写入 stdin 16 KB
MAX_OUTPUT_BUFFER_BYTES: int = 512 * 1024   # 单会话输出缓冲 512 KB
MAX_POLL_BYTES: int = 128 * 1024            # 单次拉取输出 128 KB
MAX_SESSIONS: int = 16                      # 并发终端会话数（满额自动淘汰最旧会话）
MAX_CWD_BYTES: int = 4096                   # cwd 参数长度 4096 字节

MIN_COLS: int = 20
MAX_COLS: int = 300
MIN_ROWS: int = 5
MAX_ROWS: int = 120

MIN_POLL_TIMEOUT: float = 0.1               # 秒
MAX_POLL_TIMEOUT: float = 10.0              # 秒
DEFAULT_POLL_TIMEOUT: float = 5.0           # 秒

SESSION_IDLE_SECONDS: float = 900.0         # 15 分钟无读写自动回收
SESSION_MAX_SECONDS: float = 4 * 3600.0     # 单会话最长存活 4 小时
EXITED_RETENTION_SECONDS: float = 60.0      # 进程退出后保留 60 秒供读取剩余输出
EVICT_IDLE_SECONDS: float = 60.0            # 满额时超过 60 秒无活动的会话优先淘汰

OVERFLOW_NOTICE: bytes = (
    b"\r\n[terminal output buffer overflow: skipped oldest output]\r\n"
)


class TerminalError(Exception):
    """终端接口业务错误，携带 HTTP/业务状态码。"""

    def __init__(self, message: str, code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def normalize_client_host(raw: str) -> str:
    """把双栈监听下的 ``::ffff:127.0.0.1`` 归一化为点分十进制。"""
    host = str(raw or "").strip()
    if host.startswith("::ffff:"):
        return host[len("::ffff:"):]
    return host


def clamp_int(raw: Any, default: int, minimum: int, maximum: int) -> int:
    """把用户参数夹逼到 [minimum, maximum]；非法值回退默认值。"""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def clamp_float(raw: Any, default: float, minimum: float, maximum: float) -> float:
    """把浮点参数夹逼到 [minimum, maximum]；非法值回退默认值。"""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def parse_json_body(body: bytes) -> Dict[str, Any]:
    """解析 JSON 请求体；超限或非法 JSON 抛出 TerminalError。"""
    if len(body) > MAX_REQUEST_BYTES:
        raise TerminalError("请求体超过 %d 字节上限" % MAX_REQUEST_BYTES, 413)
    if not body:
        return {}
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise TerminalError("请求体不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise TerminalError("请求体必须是 JSON 对象")
    return data


def decode_input(payload: Dict[str, Any], backend: str = "pipe") -> bytes:
    """从 ``data_b64`` 或 ``data`` 还原输入字节，并施加硬上限。"""
    if "data_b64" in payload and payload["data_b64"] is not None:
        raw = str(payload["data_b64"])
        if len(raw) > MAX_INPUT_BYTES * 2:
            raise TerminalError("输入超过 %d 字节上限" % MAX_INPUT_BYTES, 413)
        try:
            data = base64.b64decode(raw, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise TerminalError("data_b64 不是合法 base64") from exc
    else:
        text = payload.get("data")
        if text is None:
            raise TerminalError("缺少 data 或 data_b64 参数")
        if not isinstance(text, str):
            raise TerminalError("data 必须是字符串")
        try:
            data = text.encode("utf-8")
        except UnicodeError as exc:
            raise TerminalError("输入不是合法 UTF-8 文本") from exc
    if len(data) > MAX_INPUT_BYTES:
        raise TerminalError("输入超过 %d 字节上限" % MAX_INPUT_BYTES, 413)
    return normalize_input(data, backend)


def normalize_input(data: bytes, backend: str = "pipe") -> bytes:
    """仅管道降级模式需要把 Enter 的 ``\\r`` 补成 ``\\r\\n``。

    ConPTY 与 POSIX PTY 都把 xterm 的按键流直接送给 shell：ConPTY 以 ``\\r``
    作为 Enter（若转成 CRLF 会产生多余空行并破坏命令行），POSIX PTY 由内核
    ICRNL 处理 ``\\r``；只有匿名管道模式下的 cmd.exe 需要 CRLF。
    """
    if os.name != "nt" or backend != "pipe" or b"\r" not in data:
        return data
    return data.replace(b"\r\n", b"\r").replace(b"\r", b"\r\n")


def resolve_cwd(raw: str, default_cwd: str) -> str:
    """解析初始工作目录：不做根目录限制，只校验长度、非法字符与目录存在性。"""
    text = str(raw or "").strip()
    if len(text.encode("utf-8", errors="replace")) > MAX_CWD_BYTES:
        raise TerminalError("工作目录超过 %d 字节上限" % MAX_CWD_BYTES)
    if not text:
        return default_cwd
    if "\0" in text:
        raise TerminalError("工作目录包含非法字符")
    expanded = os.path.expanduser(text)
    candidate = os.path.realpath(expanded if os.path.isabs(expanded)
                                 else os.path.join(default_cwd, expanded))
    if not os.path.isdir(candidate):
        raise TerminalError("工作目录不存在: %s" % text, 404)
    return candidate


class TerminalSession:
    """一条持久的 shell 会话与有界输出缓冲。"""

    def __init__(
        self,
        session_id: str,
        transport: Any,
        cwd: str,
        shell: str,
        cols: int,
        rows: int,
    ) -> None:
        self.id = session_id
        self.number: int = 0    # 会话编号（按创建顺序递增，用于稳定展示与切换）
        self.transport = transport
        self.backend: str = getattr(transport, "backend", "unknown")
        self.cwd = cwd
        self.shell = shell
        self.cols = cols
        self.rows = rows
        self.created_at = time.monotonic()
        self.last_active = self.created_at
        self.exit_at: Optional[float] = None
        self.evicted: Optional[str] = None    # 创建本会话时因满额被自动回收的旧会话 id

        self._buffer = bytearray()
        self._base_offset = 0
        self._exited = False
        self._exit_code: Optional[int] = None
        self._cond = threading.Condition()
        self._reader = threading.Thread(
            target=self._read_loop, name="duck-terminal-reader-%s" % session_id[:8],
            daemon=True,
        )
        self._reader.start()

    def _read_loop(self) -> None:
        while True:
            try:
                chunk = self.transport.read_chunk(4096)
            except Exception as exc:  # pragma: no cover - 传输层异常视作 EOF
                log.debug("终端读取结束: %s", exc)
                chunk = b""
            if not chunk:
                break
            with self._cond:
                self._buffer.extend(chunk)
                overflow = len(self._buffer) - MAX_OUTPUT_BUFFER_BYTES
                if overflow > 0:
                    del self._buffer[:overflow]
                    self._base_offset += overflow
                self._cond.notify_all()
        code: Optional[int] = None
        try:
            code = self.transport.returncode()
        except Exception:  # pragma: no cover
            pass
        with self._cond:
            self._exited = True
            self._exit_code = code
            self.exit_at = time.monotonic()
            self._cond.notify_all()

    @property
    def exited(self) -> bool:
        with self._cond:
            return self._exited

    def tell(self) -> int:
        """当前输出游标（下一个字节的绝对偏移）。"""
        with self._cond:
            return self._base_offset + len(self._buffer)

    def write(self, data: bytes) -> int:
        """写入 stdin 并返回当前输出游标。"""
        if len(data) > MAX_INPUT_BYTES:
            raise TerminalError("输入超过 %d 字节上限" % MAX_INPUT_BYTES, 413)
        with self._cond:
            self.last_active = time.monotonic()
            if self._exited:
                raise TerminalError("终端会话已退出", 410)
        try:
            self.transport.write(data)
        except PtyError as exc:
            raise TerminalError(str(exc), 410) from exc
        return self.tell()

    def resize(self, cols: int, rows: int) -> None:
        self.cols = cols
        self.rows = rows
        self.last_active = time.monotonic()
        self.transport.resize(cols, rows)

    def poll(self, offset: int, timeout: float) -> Dict[str, Any]:
        """按字节游标拉取增量输出（长轮询，有数据或退出立即返回）。"""
        offset = max(0, int(offset))
        self.last_active = time.monotonic()
        with self._cond:
            end = self._base_offset + len(self._buffer)
            if offset > end:
                offset = end
            overflow = offset < self._base_offset
            if not overflow:
                deadline = time.monotonic() + timeout
                while self._base_offset + len(self._buffer) <= offset and not self._exited:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._cond.wait(remaining)
                end = self._base_offset + len(self._buffer)
            start = max(offset, self._base_offset)
            limit = min(start + MAX_POLL_BYTES, self._base_offset + len(self._buffer))
            data = OVERFLOW_NOTICE + bytes(
                self._buffer[start - self._base_offset:limit - self._base_offset]
            ) if overflow else bytes(
                self._buffer[start - self._base_offset:limit - self._base_offset]
            )
            truncated = limit < self._base_offset + len(self._buffer)
            return {
                "data_b64": base64.b64encode(data).decode("ascii"),
                "seq": limit,
                "exited": self._exited,
                "exit_code": self._exit_code,
                "truncated": truncated,
                "overflow": overflow,
            }

    def close(self) -> None:
        """终止 shell 与读取线程并释放底层句柄。"""
        with self._cond:
            self._exited = True
            self._cond.notify_all()
        try:
            self.transport.close()
        except Exception as exc:  # pragma: no cover
            log.debug("关闭终端传输层异常: %s", exc)

    def summary(self) -> Dict[str, Any]:
        return {
            "session": self.id,
            "number": self.number,
            "shell": self.shell,
            "backend": self.backend,
            "cwd": self.cwd,
            "cols": self.cols,
            "rows": self.rows,
            "seq": self.tell(),
            "exited": self._exited,
            "age_seconds": round(time.monotonic() - self.created_at, 1),
            "idle_seconds": round(time.monotonic() - self.last_active, 1),
            "evicted": self.evicted,
        }


class TerminalManager:
    """管理所有活跃终端会话，负责限额、过期回收与统一关闭。"""

    def __init__(self, allowed_roots: Optional[List[str]] = None) -> None:
        # allowed_roots 仅保留参数兼容，不再限制初始工作目录范围。
        cwd = os.path.realpath(os.getcwd())
        env_roots = str(os.environ.get("DUCK_TERMINAL_ROOT", "") or "")
        default_override = ""
        for part in env_roots.replace(";", os.pathsep).split(os.pathsep):
            if part.strip():
                candidate = os.path.realpath(os.path.expanduser(part.strip()))
                if os.path.isdir(candidate):
                    default_override = default_override or candidate
        if allowed_roots:
            for path in allowed_roots:
                candidate = os.path.realpath(path)
                if os.path.isdir(candidate):
                    default_override = default_override or candidate
        self.default_cwd: str = default_override or cwd
        self._lock = threading.RLock()
        self._sessions: Dict[str, TerminalSession] = {}
        self.evictions: int = 0
        self._next_number: int = 1

    def _cleanup_expired(self) -> None:
        now = time.monotonic()
        expired: List[str] = []
        for sid, session in self._sessions.items():
            idle = now - session.last_active
            age = now - session.created_at
            exited_age = (now - session.exit_at) if session.exit_at is not None else None
            if (idle > SESSION_IDLE_SECONDS or age > SESSION_MAX_SECONDS
                    or (exited_age is not None and exited_age > EXITED_RETENTION_SECONDS)):
                expired.append(sid)
        for sid in expired:
            if sid in self._sessions:
                self._sessions.pop(sid).close()

    def _pick_eviction_victim(self) -> Optional[str]:
        """按「已退出 → 长时间无活动 → 最久未活动」的优先级挑选淘汰对象。"""
        now = time.monotonic()
        candidates: List[Tuple[int, float, str]] = []
        for sid, session in self._sessions.items():
            idle = now - session.last_active
            if session.exited:
                rank = 0
            elif idle > EVICT_IDLE_SECONDS:
                rank = 1
            else:
                rank = 2
            # 同优先级内 idle 越大越优先淘汰（用 -idle 参与 min 比较）
            candidates.append((rank, -idle, sid))
        if not candidates:
            return None
        return min(candidates)[2]

    def create(
        self, cols: int, rows: int, cwd: str = "", shell: str = "auto"
    ) -> TerminalSession:
        with self._lock:
            self._cleanup_expired()
            if not self._sessions:
                self._next_number = 1
            target = resolve_cwd(cwd, self.default_cwd)
            session_id = secrets.token_urlsafe(18)
            try:
                transport = spawn_shell(shell, target, cols, rows)
            except PtyError as exc:
                raise TerminalError(str(exc), 500) from exc
            evicted: Optional[str] = None
            if len(self._sessions) >= MAX_SESSIONS:
                victim = self._pick_eviction_victim()
                if victim is None:
                    transport.close()
                    raise TerminalError("终端会话数已达上限 %d" % MAX_SESSIONS, 429)
                log.info("终端会话已达上限 %d，自动回收最久未活动会话 %s", MAX_SESSIONS, victim)
                self._sessions.pop(victim).close()
                self.evictions += 1
                evicted = victim
            session = TerminalSession(session_id, transport, target, shell or "auto", cols, rows)
            session.number = self._next_number
            self._next_number += 1
            session.evicted = evicted
            self._sessions[session_id] = session
            return session

    def get(self, session_id: str) -> TerminalSession:
        with self._lock:
            self._cleanup_expired()
            session = self._sessions.get(str(session_id or ""))
        if session is None:
            raise TerminalError("终端会话不存在或已过期", 404)
        return session

    def close(self, session_id: str) -> bool:
        with self._lock:
            session = self._sessions.pop(str(session_id or ""), None)
        if session is None:
            return False
        session.close()
        return True

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            self._cleanup_expired()
            ordered = sorted(
                self._sessions.values(),
                key=lambda item: item.last_active,
                reverse=True,
            )
            sessions = [session.summary() for session in ordered]
            evictions = self.evictions
        return {
            "count": len(sessions),
            "max_sessions": MAX_SESSIONS,
            "evictions": evictions,
            "shells": supported_shells(),
            "backend": sessions[0]["backend"] if sessions else None,
            "sessions": sessions,
        }

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.close()


_manager: Optional[TerminalManager] = None
_manager_lock = threading.Lock()


def get_manager() -> TerminalManager:
    """获取进程内单例会话管理器。"""
    global _manager
    if _manager is None:
        with _manager_lock:
            if _manager is None:
                _manager = TerminalManager()
    return _manager


def _require_session(payload: Dict[str, Any]) -> TerminalSession:
    sid = str(payload.get("session", "") or "").strip()
    if not sid:
        raise TerminalError("缺少 session 参数")
    return get_manager().get(sid)


def _dispatch(handler: Any, method: str, path: str, query: Dict[str, str],
              body: bytes) -> Tuple[int, Dict[str, Any]]:
    """具体路由分发；返回 ``(HTTP 状态码, ApiResult dict)``。"""
    host = normalize_client_host(
        handler.client_address[0] if getattr(handler, "client_address", None) else ""
    )
    if host not in ALLOWED_CLIENT_HOSTS:
        raise TerminalError("仅允许本机访问", 403)
    action = path.rsplit("/", 1)[-1]
    known = set(API_PATHS) | {API_PATH}
    if path not in known:
        raise TerminalError("未知接口: %s" % path, 404)
    manager = get_manager()

    if action == "stats":
        if method != "GET":
            raise TerminalError("仅支持 GET", 405)
        return 200, ApiResult.ok(manager.stats()).to_dict()

    if method != "POST":
        raise TerminalError("仅支持 POST", 405)
    payload = parse_json_body(body)

    if action == "open":
        cols = clamp_int(payload.get("cols"), DEFAULT_COLS, MIN_COLS, MAX_COLS)
        rows = clamp_int(payload.get("rows"), DEFAULT_ROWS, MIN_ROWS, MAX_ROWS)
        shell = str(payload.get("shell", "auto") or "auto").strip().lower()
        if shell != "auto" and shell not in supported_shells():
            raise TerminalError("不支持的 shell: %s" % shell)
        session = manager.create(cols, rows, str(payload.get("cwd", "") or ""), shell)
        return 200, ApiResult.ok(session.summary()).to_dict()

    session = _require_session(payload)
    if action == "input":
        seq = session.write(decode_input(payload, session.backend))
        return 200, ApiResult.ok({"seq": seq, "exited": session.exited}).to_dict()

    if action == "resize":
        cols = clamp_int(payload.get("cols"), session.cols, MIN_COLS, MAX_COLS)
        rows = clamp_int(payload.get("rows"), session.rows, MIN_ROWS, MAX_ROWS)
        session.resize(cols, rows)
        return 200, ApiResult.ok({"cols": cols, "rows": rows}).to_dict()

    if action == "close":
        manager.close(session.id)
        return 200, ApiResult.ok({"closed": True}).to_dict()

    raise TerminalError("未知接口: %s" % path, 404)


def handle_request(
    handler: Any, method: str, query: Dict[str, str], body: bytes
) -> Tuple[int, Dict[str, Any]]:
    """进程内路由入口：统一异常转换与响应结构。"""
    path = str(getattr(handler, "path", "") or "").split("?", 1)[0].rstrip("/") or "/"
    try:
        if path == API_PATH + "/poll":
            host = normalize_client_host(
                handler.client_address[0] if getattr(handler, "client_address", None) else ""
            )
            if host not in ALLOWED_CLIENT_HOSTS:
                raise TerminalError("仅允许本机访问", 403)
            if method != "GET":
                raise TerminalError("仅支持 GET", 405)
            session = get_manager().get(str(query.get("session", "") or ""))
            seq = clamp_int(query.get("seq"), 0, 0, 1 << 60)
            timeout = clamp_float(
                query.get("timeout"), DEFAULT_POLL_TIMEOUT,
                MIN_POLL_TIMEOUT, MAX_POLL_TIMEOUT,
            )
            return 200, ApiResult.ok(session.poll(seq, timeout)).to_dict()
        return _dispatch(handler, method.upper(), path, query, body)
    except TerminalError as exc:
        return exc.code, ApiResult.error(exc.message, code=str(exc.code)).to_dict()
    except Exception as exc:  # pragma: no cover - 兜底，避免服务线程崩溃
        log.exception("终端接口异常: %s", exc)
        return 500, ApiResult.error("终端服务内部错误", code="500").to_dict()
