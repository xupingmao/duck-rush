# -*- coding: utf-8 -*-
"""WSGI worker 进程池：常驻执行、脚本热加载、空闲进程回收释放 RSS。

每个 worker 是一个常驻子进程，预加载公共模块后从 Pipe 取任务。脚本以标准
WSGI ``app(environ, start_response)`` 暴露接口，worker 用 ``importlib`` 加载
脚本模块并直接调用 app——不再替换 stdin/stdout、不再解析 ``Status:`` 头、
不再 monkeypatch handler，协议层由 :mod:`duck_utils.server.wsgi_util` 统一承担。

- 热加载：每次请求比对脚本文件的 ``(mtime_ns, size)`` 指纹，变化则重新加载
  模块并替换缓存的 app，改文件即时生效。
- 缓存复用：同一脚本的 app 在 worker 内复用；超过 ``max_entries`` 按最久未
  访问淘汰（并从 ``sys.modules`` 移除，便于回收）。
- 空闲回收（真释放内存）：worker 空闲超过 ``idle_seconds`` 后由池主进程
  **终止该子进程**，OS 回收其全部内存（RSS 下降）；下次请求自动重建 worker
  并重新加载脚本。这与进程内 gc 不同——gc 不会把内存归还操作系统。
- 按需扩缩容：优先分配空闲 worker；全部忙碌时在 ``MAX_WORKERS`` 内自动新增
  槽位并发处理，空闲超时后缩回 ``min_workers``。可用 ``auto_scale=False`` 关闭；
- 请求经 Pipe 分配（每槽独立通讯锁）；worker 崩溃或超时时自动重建。spawn 上下文跨平台。
"""

import importlib.util
import json
import logging
import multiprocessing
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from .wsgi_util import run_wsgi

log: logging.Logger = logging.getLogger("duck-wsgi-pool")

# 请求：(任务 ID, 脚本路径, WSGI environ, body bytes, cwd)
# body 单独以 bytes 传递（BytesIO 不可 pickle），worker 侧再包成流。
WorkerRequest = Tuple[int, str, Dict[str, Any], bytes, str]
WorkerResponse = Tuple[int, int, Dict[str, str], bytes, str]

_DEFAULT_WORKERS = 2
_DEFAULT_TIMEOUT = 60.0
_DEFAULT_IDLE_SECONDS = 300.0
_DEFAULT_MAX_ENTRIES = 32
_SHUTDOWN = -1
_STATS = -2
_CLEAR_CACHE = -3
_CONFIG = -4
MAX_WORKERS = 16


class CachedScript:
    """一个已加载脚本的缓存条目。"""

    def __init__(
        self,
        app: Any,
        fingerprint: Tuple[int, int],
        modules: Set[str],
        last_access: float,
    ) -> None:
        self.app = app
        self.fingerprint = fingerprint
        self.modules = modules
        self.last_access = last_access


class ScriptCache:
    """worker 进程内的脚本 app 缓存：指纹热加载 + LRU 上限 + 模块回收。"""

    def __init__(
        self,
        max_entries: int = _DEFAULT_MAX_ENTRIES,
        module_prefix: str = "_duck_wsgi_",
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.module_prefix = module_prefix
        self._entries: Dict[str, CachedScript] = {}
        self.loads = 0
        self.reloads = 0
        self.evictions = 0

    @staticmethod
    def fingerprint(path: str) -> Tuple[int, int]:
        """文件指纹：纳秒级修改时间 + 大小；无法 stat 返回哨兵值。"""
        try:
            st = os.stat(path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return (-1, -1)

    def _load(self, path: str) -> Tuple[Any, Set[str]]:
        """用 importlib 加载脚本模块，返回 ``(app, 新增模块名集合)``。"""
        before = set(sys.modules)
        module_name = self.module_prefix + str(abs(hash(os.path.abspath(path))))
        # 同名旧模块先移除，保证拿到最新代码
        sys.modules.pop(module_name, None)
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:  # pragma: no cover - 异常路径
            raise ImportError("无法加载脚本: %s" % path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(module_name, None)
            raise
        app = getattr(module, "app", None)
        if app is None or not callable(app):
            raise ValueError("脚本未导出可调用的 app: %s" % path)
        return app, set(sys.modules) - before

    def _drop_modules(self, names: Set[str]) -> None:
        for name in names:
            sys.modules.pop(name, None)

    def get_or_load(self, path: str, now: Optional[float] = None) -> CachedScript:
        """返回缓存条目；指纹变化时热加载替换 app。"""
        now = time.monotonic() if now is None else now
        fp = self.fingerprint(path)
        entry = self._entries.get(path)
        if entry is not None and entry.fingerprint == fp:
            entry.last_access = now
            return entry

        if entry is not None:
            self._drop_modules(entry.modules)
            self.evictions += 1
        app, modules = self._load(path)
        new_entry = CachedScript(app, fp, modules, now)
        self._entries[path] = new_entry
        # 已存在条目（指纹变化）算重载；首次加载算 loads。
        if entry is not None:
            self.reloads += 1
        else:
            self.loads += 1
        self._evict_lru(now)
        return new_entry

    def _evict_lru(self, now: float) -> None:
        while len(self._entries) > self.max_entries:
            victim = min(self._entries, key=lambda p: self._entries[p].last_access)
            entry = self._entries.pop(victim)
            self._drop_modules(entry.modules)
            self.evictions += 1

    def stats(self) -> Dict[str, Any]:
        return {
            "entries": len(self._entries),
            "paths": sorted(self._entries),
            "loads": self.loads,
            "reloads": self.reloads,
            "evictions": self.evictions,
        }

    def drop(self, path: str) -> bool:
        """丢弃单个脚本的缓存条目，使下次请求重新加载。"""
        entry = self._entries.pop(path, None)
        if entry is None:
            return False
        self._drop_modules(entry.modules)
        self.evictions += 1
        return True

    def clear(self) -> int:
        """清空全部缓存，返回被移除的条目数。"""
        count = len(self._entries)
        for entry in self._entries.values():
            self._drop_modules(entry.modules)
        self._entries.clear()
        return count


def _worker_stats(cache: ScriptCache, started_at: float, pid: int) -> Dict[str, Any]:
    """worker 侧统计快照（供父进程读取）。"""
    data: Dict[str, Any] = cache.stats()
    data["pid"] = pid
    data["uptime"] = max(0.0, time.time() - started_at)
    return data


def _worker_loop(
    conn: Any,
    preload: List[str],
    max_entries: int,
    repo_root: str,
) -> None:
    """worker 主循环：加载脚本 app 并在进程内驱动 WSGI 调用。"""
    if repo_root and repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    for module in preload:
        try:
            __import__(module)
        except Exception as exc:  # pragma: no cover - 预热失败不致命
            log.warning("worker 预热失败 %s: %s", module, exc)

    started_at = time.time()
    pid = os.getpid()
    cache = ScriptCache(max_entries=max_entries)
    while True:
        try:
            task: WorkerRequest = conn.recv()
        except (EOFError, OSError):
            break
        if task[0] == _SHUTDOWN:
            break
        if task[0] == _STATS:
            payload = _worker_stats(cache, started_at, pid)
            try:
                conn.send((_STATS, 200, {}, json.dumps(payload).encode("utf-8"), ""))
            except (EOFError, OSError):
                break
            continue
        if task[0] == _CLEAR_CACHE:
            target = str(task[1] or "")
            removed = cache.drop(target) if target else cache.clear()
            payload = _worker_stats(cache, started_at, pid)
            payload["cleared"] = int(removed)
            try:
                conn.send((_CLEAR_CACHE, 200, {}, json.dumps(payload).encode("utf-8"), ""))
            except (EOFError, OSError):
                break
            continue
        if task[0] == _CONFIG:
            try:
                cache.max_entries = max(1, int(task[1]))
                cache._evict_lru(time.monotonic())
            except (TypeError, ValueError):  # pragma: no cover - 协议防守
                pass
            payload = _worker_stats(cache, started_at, pid)
            try:
                conn.send((_CONFIG, 200, {}, json.dumps(payload).encode("utf-8"), ""))
            except (EOFError, OSError):
                break
            continue
        if len(task) < 5:  # pragma: no cover - 协议防守
            continue

        task_id, script_path, environ, body, cwd = task
        status = 500
        headers: Dict[str, str] = {}
        output = b""
        error = ""
        old_cwd = os.getcwd()
        # 子目录脚本可 import 同目录的 helper：执行期间临时把脚本目录加入 sys.path。
        script_dir = os.path.dirname(os.path.abspath(script_path))
        path_added = bool(script_dir) and script_dir not in sys.path
        if path_added:
            sys.path.insert(0, script_dir)
        try:
            if cwd and os.path.isdir(cwd):
                os.chdir(cwd)
            entry = cache.get_or_load(script_path)
            from io import BytesIO
            environ = dict(environ)
            environ["wsgi.input"] = BytesIO(body)
            status, headers, output = run_wsgi(entry.app, environ)
        except SystemExit:
            status, headers, output = 500, {}, b""
        except Exception as exc:
            error = "%s: %s" % (type(exc).__name__, exc)
            log.exception("worker 执行 WSGI app 失败: %s", script_path)
        finally:
            if path_added:
                try:
                    sys.path.remove(script_dir)
                except ValueError:
                    pass
            try:
                os.chdir(old_cwd)
            except OSError:
                pass
        response: WorkerResponse = (task_id, status, headers, output, error)
        try:
            conn.send(response)
        except (EOFError, OSError):
            break

    cache.clear()
    conn.close()


class WorkerSlot:
    """一个 worker 槽：Pipe + 进程对象 + 忙碌标记 + 最后活动时间与累计计数。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        """槽级通讯锁：serialize 该槽的 send/recv，避免管理请求与业务请求交错。"""
        self.conn: Any = None
        self.proc: Any = None
        self.busy = False
        self.last_active = time.monotonic()
        self.pid: Optional[int] = None
        self.spawned_at: float = 0.0
        self.requests = 0
        self.errors = 0

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.is_alive()


class WsgiWorkerPool:
    """常驻 worker 进程池：脚本 app 复用 + 热加载 + 空闲进程回收。"""

    def __init__(
        self,
        workers: int = _DEFAULT_WORKERS,
        timeout: float = _DEFAULT_TIMEOUT,
        preload: Optional[List[str]] = None,
        repo_root: Optional[str] = None,
        idle_seconds: float = _DEFAULT_IDLE_SECONDS,
        max_entries: int = _DEFAULT_MAX_ENTRIES,
        *,
        auto_scale: bool = True,
    ) -> None:
        self.workers = max(1, min(int(workers), MAX_WORKERS))
        self.min_workers = self.workers
        self.max_workers = MAX_WORKERS
        self.auto_scale = bool(auto_scale)
        self.timeout = timeout
        self.preload = list(preload or [])
        self.idle_seconds = max(0.0, float(idle_seconds))
        self.max_entries = max(1, int(max_entries))
        self.repo_root = os.path.abspath(
            repo_root
            or os.path.dirname(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            )
        )
        self._ctx = multiprocessing.get_context("spawn")
        self._slots: List[WorkerSlot] = [WorkerSlot() for _ in range(self.workers)]
        self._next = 0
        self._lock = threading.Lock()
        self._task_id = 0
        self._started_at = time.time()
        self._requests = 0
        self._errors = 0
        self._timeouts = 0
        self._total_duration = 0.0
        self._last_request_at: Optional[float] = None
        self._spawn_all()

    def _spawn_slot(self, slot: WorkerSlot) -> None:
        parent_conn, child_conn = self._ctx.Pipe(duplex=True)
        env = dict(os.environ)
        pythonpath = self.repo_root + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = pythonpath
        child = self._ctx.Process(
            target=_worker_loop,
            args=(child_conn, self.preload, self.max_entries, self.repo_root),
            daemon=True,
        )
        old_env = dict(os.environ)
        try:
            os.environ.clear()
            os.environ.update(env)
            child.start()
        finally:
            os.environ.clear()
            os.environ.update(old_env)
        parent_conn.poll(0.1)
        slot.conn = parent_conn
        slot.proc = child
        slot.pid = child.pid
        slot.spawned_at = time.time()
        slot.last_active = time.monotonic()

    def _spawn_all(self) -> None:
        for slot in self._slots:
            self._spawn_slot(slot)

    def _kill_slot(self, slot: WorkerSlot) -> None:
        if slot.conn is not None:
            try:
                slot.conn.close()
            except OSError:
                pass
            slot.conn = None
        proc = slot.proc
        if proc is not None:
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=2)
            if proc.is_alive():  # pragma: no cover - terminate 失败兜底
                proc.kill()
                proc.join(timeout=2)
            slot.proc = None
        slot.pid = None
        slot.spawned_at = 0.0
        slot.busy = False

    def _reap_idle(self, now: float) -> int:
        """终止空闲超时且未被占用的 worker，返回回收数量。

        由池主进程调用，被终止的进程由 OS 回收全部内存（RSS 真正下降）；
        下次请求时 :meth:`_acquire` 会重建。自动扩容模式下，超出
        ``min_workers`` 的多余槽位在空闲超时后一并移除，避免槽数长期停在峰值。
        只在 ``idle_seconds > 0`` 时生效。
        """
        if self.idle_seconds <= 0:
            return 0
        reaped = 0
        keep = self.min_workers if self.auto_scale else len(self._slots)
        # 从尾部向前遍历，保证优先移除自动扩容出来的多余槽位。
        for index in range(len(self._slots) - 1, -1, -1):
            slot = self._slots[index]
            if slot.busy or not slot.alive:
                continue
            if now - slot.last_active > self.idle_seconds:
                self._kill_slot(slot)
                if index >= keep:
                    self._slots.pop(index)
                    self._next = 0
                reaped += 1
        if reaped:
            log.info("已回收 %d 个空闲 worker，释放其内存（当前 %d 槽）",
                     reaped, len(self._slots))
        return reaped

    def _acquire(self) -> Tuple[int, WorkerSlot]:
        """取一个空闲 worker；全忙时按需自动扩容，达上限则轮转排队。"""
        now = time.monotonic()
        self._reap_idle(now)
        total = len(self._slots)
        start = self._next % total
        for offset in range(total):
            index = (start + offset) % total
            slot = self._slots[index]
            if slot.busy:
                continue
            if not slot.alive:
                self._spawn_slot(slot)
            self._next = (index + 1) % total
            slot.busy = True
            slot.last_active = time.monotonic()
            return index, slot

        # 所有槽都忙碌：在硬上限内按需扩容，避免快速连点被排队阻塞。
        if self.auto_scale and total < self.max_workers:
            slot = WorkerSlot()
            self._slots.append(slot)
            self._spawn_slot(slot)
            index = len(self._slots) - 1
            self._next = (index + 1) % len(self._slots)
            slot.busy = True
            slot.last_active = time.monotonic()
            return index, slot

        index = start
        slot = self._slots[index]
        if not slot.alive:
            self._spawn_slot(slot)
        self._next = (index + 1) % total
        slot.busy = True
        slot.last_active = time.monotonic()
        return index, slot

    def execute(
        self,
        script_path: str,
        environ: Dict[str, Any],
        body: bytes,
        cwd: str,
    ) -> Tuple[int, Dict[str, str], bytes]:
        """向 worker 提交一次 WSGI 调用，返回 ``(status, headers, body)``。"""
        started = time.perf_counter()
        with self._lock:
            self._requests += 1
            self._task_id += 1
            task_id = self._task_id
            index, slot = self._acquire()
        status = 500
        headers: Dict[str, str] = {}
        output = b""
        error = ""
        timed_out = False
        try:
            with slot.lock:
                assert slot.conn is not None
                slot.conn.send((task_id, script_path, dict(environ), body, cwd))
                if not slot.conn.poll(self.timeout):
                    log.error("WSGI worker 超时，重建 worker %d", index)
                    with self._lock:
                        self._kill_slot(slot)
                    timed_out = True
                    status, headers, output = 504, {}, b"WSGI worker timeout"
                else:
                    response: WorkerResponse = slot.conn.recv()
                    rid, status, headers, output, error = response
                    if rid != task_id:
                        log.error("WSGI worker 任务 ID 不匹配: %s != %s", rid, task_id)
                        with self._lock:
                            self._kill_slot(slot)
                        status, headers, output = 500, {}, b"WSGI worker protocol error"
                        error = "protocol error"
                    elif error:
                        log.error("WSGI worker 错误: %s", error)
                        if status == 500 and not output:
                            output = error.encode("utf-8", "replace")
                    if status >= 500:
                        error = error or str(status)
        except (EOFError, OSError) as exc:
            log.error("WSGI worker 通信失败，重建 worker %d: %s", index, exc)
            with self._lock:
                self._kill_slot(slot)
            status, headers = 500, {}
            output = ("WSGI worker error: %s" % exc).encode("utf-8", "replace")
            error = str(exc)
        finally:
            slot.busy = False
            slot.last_active = time.monotonic()
            with self._lock:
                slot.requests += 1
                if error:
                    slot.errors += 1
                self._errors += 1 if error else 0
                self._timeouts += 1 if timed_out else 0
                self._total_duration += time.perf_counter() - started
                self._last_request_at = time.time()
        return status, headers, output

    def _slot_stats(self, index: int, slot: WorkerSlot, now: float) -> Dict[str, Any]:
        """读取单个 worker 槽的存活、忙碌与缓存统计。"""
        data: Dict[str, Any] = {
            "index": index,
            "pid": slot.pid,
            "alive": slot.alive,
            "busy": slot.busy,
            "responsive": False,
            "idle_seconds": round(max(0.0, now - slot.last_active), 2),
            "uptime": round(max(0.0, time.time() - slot.spawned_at), 2)
            if slot.spawned_at else 0.0,
            "requests": slot.requests,
            "errors": slot.errors,
            "entries": 0,
            "paths": [],
            "loads": 0,
            "reloads": 0,
            "evictions": 0,
        }
        if slot.conn is None or not slot.alive:
            return data
        if not slot.lock.acquire(blocking=False):
            return data
        try:
            with self._lock:
                slot.conn.send((_STATS, "", {}, b"", ""))
                if not slot.conn.poll(min(self.timeout, 0.5)):
                    return data
                response: WorkerResponse = slot.conn.recv()
            payload = json.loads(response[3].decode("utf-8"))
            for key in ("pid", "uptime", "entries", "paths", "loads", "reloads", "evictions"):
                if key in payload:
                    data[key] = payload[key]
            data["uptime"] = round(float(data["uptime"]), 2)
            data["responsive"] = True
        except (EOFError, OSError, ValueError, TypeError) as exc:
            log.warning("读取 worker 统计失败: %s", exc)
        finally:
            slot.lock.release()
        return data

    def stats(self) -> Dict[str, Any]:
        """汇总池配置、请求指标与各 worker 的脚本缓存统计（兼容旧字段）。"""
        now = time.monotonic()
        slots = [self._slot_stats(i, slot, now) for i, slot in enumerate(self._slots)]
        paths = sorted(str(p) for slot in slots for p in slot["paths"])
        return {
            "entries": sum(int(slot["entries"]) for slot in slots),
            "paths": paths,
            "loads": sum(int(slot["loads"]) for slot in slots),
            "reloads": sum(int(slot["reloads"]) for slot in slots),
            "evictions": sum(int(slot["evictions"]) for slot in slots),
            "workers_alive": sum(1 for slot in slots if slot["alive"]),
            "workers": len(self._slots),
            "workers_busy": sum(1 for slot in slots if slot["busy"]),
            "requests": self._requests,
            "errors": self._errors,
            "timeouts": self._timeouts,
            "avg_ms": round(self._total_duration / self._requests * 1000, 2)
            if self._requests else 0.0,
            "started_at": self._started_at,
            "uptime": round(max(0.0, time.time() - self._started_at), 2),
            "last_request_at": self._last_request_at,
            "idle_seconds": self.idle_seconds,
            "max_entries": self.max_entries,
            "timeout": self.timeout,
            "auto_scale": self.auto_scale,
            "min_workers": self.min_workers,
            "max_workers": self.max_workers,
            "slots": slots,
        }

    def restart_worker(self, index: Optional[int] = None) -> List[int]:
        """终止指定 worker（或全部），下次请求自动重建；返回被重启的槽位号。"""
        with self._lock:
            if index is None:
                targets = list(range(len(self._slots)))
            else:
                if not (0 <= index < len(self._slots)):
                    raise IndexError("worker 序号越界: %s" % index)
                targets = [index]
            for i in targets:
                self._kill_slot(self._slots[i])
        return targets

    def reap_idle(self, force: bool = False) -> int:
        """手动触发空闲回收；force=True 时回收所有非忙碌 worker。"""
        with self._lock:
            if not force:
                return self._reap_idle(time.monotonic())
            reaped = 0
            for slot in self._slots:
                if slot.busy or not slot.alive:
                    continue
                self._kill_slot(slot)
                reaped += 1
            if reaped:
                log.info("已强制回收 %d 个空闲 worker", reaped)
            return reaped

    def clear_cache(
        self,
        index: Optional[int] = None,
        path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """清空 worker 内的脚本 app 缓存（可指定槽位与脚本路径）。"""
        workers = 0
        removed = 0
        with self._lock:
            if index is None:
                targets = list(enumerate(self._slots))
            else:
                if not (0 <= index < len(self._slots)):
                    raise IndexError("worker 序号越界: %s" % index)
                targets = [(index, self._slots[index])]
            for i, slot in targets:
                if slot.conn is None or not slot.alive:
                    continue
                if not slot.lock.acquire(blocking=False):
                    continue
                try:
                    slot.conn.send((_CLEAR_CACHE, path or "", {}, b"", ""))
                    if not slot.conn.poll(min(self.timeout, 2.0)):
                        log.warning("清空 worker %d 缓存超时，重建", i)
                        self._kill_slot(slot)
                        continue
                    response: WorkerResponse = slot.conn.recv()
                    data = json.loads(response[3].decode("utf-8"))
                    removed += int(data.get("cleared", 0))
                    workers += 1
                except (EOFError, OSError, ValueError, TypeError) as exc:
                    log.warning("清空 worker %d 缓存失败: %s", i, exc)
                    self._kill_slot(slot)
                finally:
                    slot.lock.release()
        return {"workers": workers, "removed": removed}

    def resize(self, workers: int) -> int:
        """动态调整 worker 槽数量（1..MAX_WORKERS）。"""
        count = max(1, min(int(workers), MAX_WORKERS))
        with self._lock:
            self.min_workers = count
            self.workers = count
            current = len(self._slots)
            if count > current:
                for _ in range(count - current):
                    slot = WorkerSlot()
                    self._slots.append(slot)
                    self._spawn_slot(slot)
            elif count < current:
                for slot in self._slots[count:]:
                    self._kill_slot(slot)
                self._slots = self._slots[:count]
                self._next = 0
            return len(self._slots)

    def configure(
        self,
        idle_seconds: Optional[float] = None,
        max_entries: Optional[int] = None,
        timeout: Optional[float] = None,
        auto_scale: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """运行时调整空闲回收时长、脚本缓存上限、请求超时与自动扩容开关。"""
        with self._lock:
            if idle_seconds is not None:
                value = float(idle_seconds)
                if not (0 <= value <= 86400):
                    raise ValueError("idle_seconds 需在 0~86400 之间")
                self.idle_seconds = value
            if max_entries is not None:
                entries = int(max_entries)
                if not (1 <= entries <= 512):
                    raise ValueError("max_entries 需在 1~512 之间")
                self.max_entries = entries
            if timeout is not None:
                value_t = float(timeout)
                if not (0 < value_t <= 600):
                    raise ValueError("timeout 需在 0~600 之间")
                self.timeout = value_t
            if auto_scale is not None:
                self.auto_scale = bool(auto_scale)
            if max_entries is not None:
                for i, slot in enumerate(self._slots):
                    if slot.conn is None or not slot.alive:
                        continue
                    if not slot.lock.acquire(blocking=False):
                        continue
                    try:
                        slot.conn.send((_CONFIG, str(self.max_entries), {}, b"", ""))
                        if slot.conn.poll(min(self.timeout, 1.0)):
                            slot.conn.recv()
                    except (EOFError, OSError) as exc:
                        log.warning("同步 worker %d 缓存上限失败: %s", i, exc)
                        self._kill_slot(slot)
                    finally:
                        slot.lock.release()
            return {
                "workers": len(self._slots),
                "idle_seconds": self.idle_seconds,
                "max_entries": self.max_entries,
                "timeout": self.timeout,
                "auto_scale": self.auto_scale,
            }

    def shutdown(self) -> None:
        for slot in self._slots:
            with self._lock:
                self._kill_slot(slot)


# 兼容别名：外部代码/测试仍可用旧类名。
CgiWorkerPool = WsgiWorkerPool
