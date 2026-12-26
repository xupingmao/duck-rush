# -*- coding: utf-8 -*-
"""WSGI worker 进程池测试：脚本 app 执行、热加载、进程回收与延迟。

覆盖三类核心诉求：
- 复用：同一脚本的 app 在 worker 内复用；
- 热加载：脚本文件 mtime 变化后下次请求即时生效；
- 内存释放：worker 空闲超时后进程被终止（OS 级回收 RSS），下次请求重建。

直接运行: python tests/python/test_cgi_worker_pool.py
"""

import json
import os
import sys
import tempfile
import time
import unittest
from typing import Any, Optional
from urllib.parse import urlencode

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
WEB_TOOLS_DIR = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")

from duck_utils.server.cgi_worker_pool import CgiWorkerPool, WsgiWorkerPool


def make_env(query: str = "", method: str = "GET") -> dict:
    return {
        "GATEWAY_INTERFACE": "CGI/1.1",
        "REQUEST_METHOD": method,
        "SCRIPT_NAME": "/api/wsgi/app.py",
        "PATH_INFO": "/api/wsgi/app.py",
        "QUERY_STRING": query,
        "REMOTE_ADDR": "127.0.0.1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }


class WsgiWorkerPoolTest(unittest.TestCase):
    """真实脚本经 WSGI 池执行：复用、POST、超时恢复、毫秒级延迟。"""

    def setUp(self) -> None:
        self.pool: Optional[WsgiWorkerPool] = WsgiWorkerPool(
            workers=1, timeout=20,
            preload=["duck_utils.server.wsgi_util", "duck_utils.server.markdown_util"],
        )

    def tearDown(self) -> None:
        if self.pool is not None:
            self.pool.shutdown()
            self.pool = None

    def _call(self, script: str, query: str = "", body: bytes = b"",
              method: str = "GET") -> Any:
        assert self.pool is not None
        path = os.path.join(WEB_TOOLS_DIR, "wsgi", script)
        env = make_env(query, method)
        env["CONTENT_LENGTH"] = str(len(body))
        status, _headers, output = self.pool.execute(
            path, env, body, WEB_TOOLS_DIR
        )
        self.assertEqual(status, 200, output[:200])
        return json.loads(output.decode("utf-8"))

    def test_repeated_calls_no_state_leak(self) -> None:
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            open(os.path.join(d1, "a.md"), "w", encoding="utf-8").write("# a")
            open(os.path.join(d2, "b.md"), "w", encoding="utf-8").write("# b")
            for directory, name in ((d1, "a.md"), (d2, "b.md")):
                query = urlencode({"dir": directory.replace("\\", "\\\\")})
                payload = self._call("md_browse.py", query)
                self.assertTrue(payload["success"], payload)
                names = [e["name"] for e in payload["data"]["entries"]]
                self.assertIn(name, names)
                other = "b.md" if name == "a.md" else "a.md"
                self.assertNotIn(other, names)

    def test_post_body_passthrough(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = os.path.join(tmpdir, "note.md").replace("\\", "\\\\")
            body = json.dumps({
                "path": target, "content": "# hi\n", "encoding": "utf-8",
            }).encode("utf-8")
            payload = self._call("md_save.py", "", body, "POST")
            self.assertTrue(payload["success"], payload)
            query = urlencode({"path": target})
            payload = self._call("md_file.py", query)
            self.assertEqual(payload["data"]["content"], "# hi\n")

    def test_subdirectory_script_with_sibling_import(self) -> None:
        """子目录脚本可被 worker 加载，并可 import 同目录的 helper 模块。"""
        assert self.pool is not None
        with tempfile.TemporaryDirectory() as tmpdir:
            group = os.path.join(tmpdir, "group")
            os.makedirs(group)
            with open(os.path.join(group, "helper.py"), "w", encoding="utf-8") as fp:
                fp.write("VALUE = 'from-helper'\n")
            script = os.path.join(group, "nested.py")
            with open(script, "w", encoding="utf-8") as fp:
                fp.write(
                    "from duck_utils.server.wsgi_util import make_app, ApiResult\n"
                    "from helper import VALUE\n"
                    "class NestedHandler:\n"
                    "    def do_GET(self, request):\n"
                    "        return ApiResult.ok(data=VALUE)\n"
                    "app = make_app(NestedHandler, '/api/nested')\n"
                )
            stamp = time.time_ns() + 10 ** 7
            os.utime(script, ns=(stamp, stamp))
            status, _headers, output = self.pool.execute(
                script, make_env(), b"", tmpdir
            )
            self.assertEqual(status, 200, output[:200])
            payload = json.loads(output.decode("utf-8"))
            self.assertTrue(payload["success"], payload)
            self.assertEqual(payload["data"], "from-helper")

    def test_worker_restart_after_timeout(self) -> None:
        assert self.pool is not None
        self.pool.timeout = 0.2
        sleep_script = os.path.join(WEB_TOOLS_DIR, "wsgi", "run_shell.py")
        query = urlencode({
            "command": __import__("base64").b64encode(
                ('"%s" -c "import time; time.sleep(3)"' % sys.executable).encode()
            ).decode("ascii")
        })
        status, _headers, _output = self.pool.execute(
            sleep_script, make_env(query), b"", WEB_TOOLS_DIR
        )
        self.assertEqual(status, 504)

        self.pool.timeout = 20
        with tempfile.TemporaryDirectory() as tmpdir:
            query = urlencode({"dir": tmpdir.replace("\\", "\\\\")})
            status, _headers, output = self.pool.execute(
                os.path.join(WEB_TOOLS_DIR, "wsgi", "md_browse.py"),
                make_env(query), b"", WEB_TOOLS_DIR,
            )
            self.assertEqual(status, 200, output[:200])

    def test_latency_is_milliseconds(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            query = urlencode({"dir": tmpdir.replace("\\", "\\\\")})
            self._call("md_browse.py", query)  # warm up
            assert self.pool is not None
            path = os.path.join(WEB_TOOLS_DIR, "wsgi", "md_browse.py")
            times = []
            for _ in range(5):
                t = time.perf_counter()
                self.pool.execute(path, make_env(query), b"", WEB_TOOLS_DIR)
                times.append((time.perf_counter() - t) * 1000)
            self.assertLess(min(times), 100, "单次 WSGI 调用应在 100ms 内: %s" % times)


class ScriptLifecycleTest(unittest.TestCase):
    """脚本级缓存：app 复用、热加载、LRU 上限与 worker 进程回收。"""

    SCRIPT_TEMPLATE = (
        "from duck_utils.server.wsgi_util import make_app, ApiResult\n"
        "class HotHandler:\n"
        "    def do_GET(self, request):\n"
        "        return ApiResult.ok(data={'version': '__VERSION__'})\n"
        "app = make_app(HotHandler, '/api/hot')\n"
    )

    def _write_script(self, path: str, version: str) -> None:
        with open(path, "w", encoding="utf-8") as fp:
            fp.write(self.SCRIPT_TEMPLATE.replace("__VERSION__", version))
        stamp = time.time_ns() + 10 ** 7
        os.utime(path, ns=(stamp, stamp))

    def _make_pool(self, idle_seconds: float = 300,
                   max_entries: int = 32) -> WsgiWorkerPool:
        return WsgiWorkerPool(
            workers=1, timeout=20,
            preload=["duck_utils.server.wsgi_util"],
            idle_seconds=idle_seconds, max_entries=max_entries,
        )

    def _call(self, pool: WsgiWorkerPool, script: str) -> Any:
        status, _headers, output = pool.execute(
            script, make_env(), b"", os.getcwd()
        )
        self.assertEqual(status, 200, output[:200])
        return json.loads(output.decode("utf-8"))

    def test_app_cached_and_reused(self) -> None:
        pool = self._make_pool()
        try:
            with tempfile.TemporaryDirectory() as d:
                script = os.path.join(d, "hot.py")
                self._write_script(script, "v1")
                self.assertEqual(self._call(pool, script)["data"]["version"], "v1")
                self.assertEqual(pool.stats()["loads"], 1)
                self.assertEqual(pool.stats()["reloads"], 0)

                self.assertEqual(self._call(pool, script)["data"]["version"], "v1")
                stats = pool.stats()
                self.assertEqual(stats["loads"], 1, "复用不应重复加载")
                self.assertEqual(stats["reloads"], 0)
        finally:
            pool.shutdown()

    def test_hot_reload_on_file_change(self) -> None:
        pool = self._make_pool()
        try:
            with tempfile.TemporaryDirectory() as d:
                script = os.path.join(d, "hot.py")
                self._write_script(script, "v1")
                self.assertEqual(self._call(pool, script)["data"]["version"], "v1")

                self._write_script(script, "v2")
                payload = self._call(pool, script)
                self.assertEqual(payload["data"]["version"], "v2")
                self.assertEqual(pool.stats()["reloads"], 1, "文件变化应触发一次重载")
        finally:
            pool.shutdown()

    def test_idle_worker_reaped_frees_process(self) -> None:
        """worker 空闲超时后被终止（RSS 归还 OS），下次请求自动重建。"""
        pool = self._make_pool(idle_seconds=0.5)
        try:
            with tempfile.TemporaryDirectory() as d:
                script = os.path.join(d, "hot.py")
                self._write_script(script, "v1")
                self._call(pool, script)
                self.assertEqual(pool.stats()["workers_alive"], 1)

                time.sleep(0.8)
                reaped = pool.reap_idle()
                self.assertGreaterEqual(reaped, 1, "空闲 worker 应被回收")
                self.assertEqual(pool.stats()["workers_alive"], 0)

                self._call(pool, script)
                self.assertEqual(pool.stats()["workers_alive"], 1, "下次请求重建 worker")
        finally:
            pool.shutdown()

    def test_max_entries_lru_eviction(self) -> None:
        pool = self._make_pool(max_entries=1)
        try:
            with tempfile.TemporaryDirectory() as d:
                first = os.path.join(d, "first.py")
                second = os.path.join(d, "second.py")
                self._write_script(first, "a")
                self._write_script(second, "b")
                self._call(pool, first)
                self._call(pool, second)
                paths = pool.stats()["paths"]
                self.assertLessEqual(len(paths), 1)
        finally:
            pool.shutdown()

    def test_compat_alias(self) -> None:
        """旧类名 CgiWorkerPool 仍可用（兼容外部调用）。"""
        self.assertIs(CgiWorkerPool, WsgiWorkerPool)


class AutoScaleTest(unittest.TestCase):
    """并发请求下的按需扩容、缩容与自动扩容开关。"""

    SCRIPT_TEMPLATE = (
        "import time\n"
        "from duck_utils.server.wsgi_util import make_app, ApiResult\n"
        "class SlowHandler:\n"
        "    def do_GET(self, request):\n"
        "        time.sleep(__SLEEP__)\n"
        "        return ApiResult.ok(data='ok')\n"
        "app = make_app(SlowHandler, '/api/slow')\n"
    )

    def _write_script(self, directory: str, sleep: float = 0.4) -> str:
        path = os.path.join(directory, "slow.py")
        with open(path, "w", encoding="utf-8") as fp:
            fp.write(self.SCRIPT_TEMPLATE.replace("__SLEEP__", str(sleep)))
        stamp = time.time_ns() + 10 ** 7
        os.utime(path, ns=(stamp, stamp))
        return path

    def _make_pool(self, workers: int = 1, idle_seconds: float = 300,
                   auto_scale: bool = True) -> WsgiWorkerPool:
        return WsgiWorkerPool(
            workers=workers, timeout=20, idle_seconds=idle_seconds,
            preload=["duck_utils.server.wsgi_util"], auto_scale=auto_scale,
        )

    def _run_concurrent(self, pool: WsgiWorkerPool, script: str,
                        count: int) -> list:
        from concurrent.futures import ThreadPoolExecutor

        def call(_: int) -> int:
            status, _headers, output = pool.execute(
                script, make_env(), b"", os.path.dirname(script)
            )
            self.assertEqual(status, 200, output[:200])
            return status

        with ThreadPoolExecutor(max_workers=count) as executor:
            return list(executor.map(call, range(count)))

    def test_auto_scale_under_concurrency(self) -> None:
        """全部 worker 忙碌时自动扩容，并发请求全部成功。"""
        pool = self._make_pool()
        try:
            with tempfile.TemporaryDirectory() as d:
                # 执行时长需明显大于 Windows spawn 开销，确保并发请求同时处于忙碌态。
                script = self._write_script(d, 1.5)
                self._run_concurrent(pool, script, 4)
                stats = pool.stats()
                self.assertEqual(stats["workers"], 4)
                self.assertEqual(stats["min_workers"], 1)
                self.assertTrue(stats["auto_scale"])
                self.assertEqual(stats["requests"], 4)
        finally:
            pool.shutdown()

    def test_auto_scale_can_be_disabled(self) -> None:
        """关闭自动扩容时，槽数固定在初始值。"""
        pool = self._make_pool(auto_scale=False)
        try:
            with tempfile.TemporaryDirectory() as d:
                script = self._write_script(d, 0.05)
                self._run_concurrent(pool, script, 4)
                stats = pool.stats()
                self.assertEqual(stats["workers"], 1)
                self.assertFalse(stats["auto_scale"])
        finally:
            pool.shutdown()

    def test_scale_down_after_idle(self) -> None:
        """扩容出的多余槽位空闲超时后缩回 min_workers。"""
        pool = self._make_pool(idle_seconds=300)
        try:
            with tempfile.TemporaryDirectory() as d:
                script = self._write_script(d, 1.5)
                self._run_concurrent(pool, script, 3)
                self.assertEqual(pool.stats()["workers"], 3)
            pool.idle_seconds = 0.3
            time.sleep(0.5)
            self.assertGreaterEqual(pool.reap_idle(), 3)
            stats = pool.stats()
            self.assertEqual(stats["workers"], 1)
            self.assertEqual(stats["min_workers"], 1)
        finally:
            pool.shutdown()

    def test_stats_during_concurrent_requests(self) -> None:
        """并发请求期间读取统计不会造成协议错乱或异常。"""
        from concurrent.futures import ThreadPoolExecutor

        pool = self._make_pool()
        try:
            with tempfile.TemporaryDirectory() as d:
                script = self._write_script(d, 0.1)
                futures: list = []
                with ThreadPoolExecutor(max_workers=6) as executor:
                    for _ in range(4):
                        futures.append(executor.submit(
                            pool.execute, script, make_env(), b"", d
                        ))
                    for _ in range(4):
                        futures.append(executor.submit(pool.stats))
                    for future in futures:
                        result = future.result()
                        if isinstance(result, tuple):
                            self.assertEqual(result[0], 200, result[2][:200])
        finally:
            pool.shutdown()


if __name__ == "__main__":
    unittest.main()
