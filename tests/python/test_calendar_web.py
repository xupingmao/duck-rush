# -*- coding: utf-8 -*-
"""duck-calendar 共享数据层、WSGI 接口与 CLI 契约测试。

直接运行: python tests/python/test_calendar_web.py
"""

import importlib.util
import html.parser
import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from typing import Any, Dict, Optional
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import calendar_util as cu
from duck_utils.server.wsgi_util import run_wsgi

WSGI_CALENDAR_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "calendar_api.py")
CLI_CALENDAR_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "datetime", "duck-calendar.py")
WEB_PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "calendar", "calendar.html")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/calendar_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_calendar_under_test", WSGI_CALENDAR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CalendarUtilTest(unittest.TestCase):
    """共享数据层与路径迁移测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "calendar.db")
        self.dao = cu.CalendarDao(self.db_path)

    def tearDown(self) -> None:
        self.dao.close()
        self.tmp.cleanup()

    def test_parse_date_and_month(self) -> None:
        self.assertEqual(cu.parse_date("2026-07-19"), "2026-07-19")
        self.assertEqual(cu.parse_date("2026/07/19"), "2026-07-19")
        self.assertEqual(cu.parse_date("today"), cu.today_str())
        self.assertEqual(cu.parse_month("2026-07"), (2026, 7))
        with self.assertRaises(cu.CalendarError):
            cu.parse_date("not-a-date")
        with self.assertRaises(cu.CalendarError):
            cu.parse_month("2026-13")

    def test_crud_and_queries(self) -> None:
        first = self.dao.add(cu.CalendarEvent(date="2026-12-25", title="周会", time="10:00", location="会议室A"))
        second = self.dao.add(cu.CalendarEvent(date="2026-12-26", title="健身", time="19:00"))
        self.assertEqual(first.id, 1)
        self.assertEqual(second.id, 2)
        self.assertEqual(first.to_dict()["location"], "会议室A")
        self.assertEqual([e.id for e in self.dao.list_by_month(2026, 12)], [1, 2])
        self.assertEqual([e.id for e in self.dao.list_by_date("2026-12-25")], [1])
        self.assertEqual([e.id for e in self.dao.list_range("2026-12-26", "2026-12-31")], [2])
        self.assertEqual([e.id for e in self.dao.list_upcoming("2026-12-25", limit=1)], [1])

        self.assertTrue(self.dao.update(1, title="团队周会", time="14:30"))
        updated = self.dao.get_by_id(1)
        assert updated is not None
        self.assertEqual(updated.title, "团队周会")
        self.assertEqual(updated.time, "14:30")
        self.assertTrue(self.dao.delete(2))
        self.assertFalse(self.dao.delete(2))
        self.assertEqual([e.id for e in self.dao.list_all()], [1])

    def test_validation(self) -> None:
        with self.assertRaises(cu.CalendarError):
            self.dao.add(cu.CalendarEvent(date="bad", title="x"))
        with self.assertRaises(cu.CalendarError):
            self.dao.add(cu.CalendarEvent(date="2026-12-25", title=""))
        with self.assertRaises(cu.CalendarError):
            self.dao.add(cu.CalendarEvent(date="2026-12-25", title="x", time="25:00"))
        with self.assertRaises(cu.CalendarError):
            self.dao.update(1, unknown="x")

    def test_resolve_path_env_and_legacy_migration(self) -> None:
        with mock.patch.dict(os.environ, {cu.CALENDAR_DB_ENV: self.db_path}):
            self.assertEqual(cu.resolve_calendar_path(), self.db_path)

        # 模拟旧版仓库数据文件存在、新目录尚无数据库时的一次性复制
        legacy_dir = os.path.join(self.tmp.name, "legacy")
        new_dir = os.path.join(self.tmp.name, "new-data")
        os.makedirs(legacy_dir)
        os.makedirs(new_dir)
        self.dao.add(cu.CalendarEvent(date="2026-12-25", title="历史日程"))
        legacy_path = os.path.join(legacy_dir, "calendar.db")
        shutil.copy2(self.db_path, legacy_path)
        with mock.patch.object(cu, "LEGACY_DB_PATH", legacy_path), \
                mock.patch.object(cu, "ensure_calendar_dir", return_value=new_dir), \
                mock.patch.dict(os.environ, {cu.CALENDAR_DB_ENV: ""}):
            resolved = cu.resolve_calendar_path()
            self.assertEqual(resolved, os.path.join(new_dir, "calendar.db"))
            self.assertTrue(os.path.isfile(resolved))
            with cu.CalendarDao(resolved) as dao:
                self.assertEqual(len(dao.list_all()), 1)


class CalendarWsgiTest(unittest.TestCase):
    """WSGI 接口测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "calendar.db")
        self.env_patcher = mock.patch.dict(os.environ, {cu.CALENDAR_DB_ENV: self.db_path})
        self.env_patcher.start()
        self.module = load_wsgi_app()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self.tmp.cleanup()

    def request(self, method: str, query: str = "", body: Optional[Dict[str, Any]] = None,
                remote: str = "127.0.0.1") -> Dict[str, Any]:
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw)),
            "REMOTE_ADDR": remote,
            "wsgi.input": io.BytesIO(raw),
        }
        status, _headers, output = run_wsgi(self.module.app, environ)
        return {"status": status, "payload": json.loads(output.decode("utf-8"))}

    def test_crud_via_wsgi(self) -> None:
        created = self.request("POST", body={
            "date": "2026-12-25", "time": "14:30", "title": "团队周会",
            "description": "Q4 复盘", "location": "会议室A",
        })
        self.assertTrue(created["payload"]["success"])
        eid = created["payload"]["data"]["id"]

        self.assertEqual(self.request("GET", "id=%d" % eid)["payload"]["data"]["title"], "团队周会")
        month = self.request("GET", "year=2026&month=12")["payload"]["data"]
        self.assertEqual(len(month["items"]), 1)
        self.assertEqual(self.request("GET", "date=2026-12-25")["payload"]["data"]["date"], "2026-12-25")
        self.assertEqual(len(self.request("GET", "all=1")["payload"]["data"]["items"]), 1)

        updated = self.request("PATCH", body={"id": eid, "title": "周会改期", "time": "15:00"})
        self.assertEqual(updated["payload"]["data"]["title"], "周会改期")
        self.assertEqual(updated["payload"]["data"]["time"], "15:00")

        deleted = self.request("DELETE", "id=%d" % eid)
        self.assertEqual(deleted["payload"]["data"]["deleted"], 1)
        self.assertFalse(self.request("GET", "all=1")["payload"]["data"]["items"])

    def test_reject_remote_client_and_invalid_input(self) -> None:
        denied = self.request("GET", remote="192.168.1.10")
        self.assertEqual(denied["payload"]["message"], "仅允许本机访问")
        bad = self.request("POST", body={"date": "bad", "title": "x"})
        self.assertFalse(bad["payload"]["success"])


class CalendarCliTest(unittest.TestCase):
    """CLI 契约与 Web 数据共享测试。"""

    def _cli_env(self, tmp: str) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env[cu.CALENDAR_DB_ENV] = os.path.join(tmp, "calendar.db")
        return env

    def _run_cli(self, env: Dict[str, str], *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, CLI_CALENDAR_PATH] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, check=False)

    def test_help_has_no_side_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = self._cli_env(tmp)
            proc = self._run_cli(env, "-h")
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            self.assertIn("duck-calendar", proc.stdout.decode("utf-8", "replace"))
            self.assertFalse(os.path.exists(env[cu.CALENDAR_DB_ENV]))

    def test_web_port_inherits_duck_server(self) -> None:
        from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port

        spec = importlib.util.spec_from_file_location("duck_calendar_cli_port_test", CLI_CALENDAR_PATH)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.DEFAULT_PORT, DEFAULT_PORT)
        self.assertEqual(module.PORT_ENV_VAR, PORT_ENV_VAR)
        self.assertIs(module.resolve_port, resolve_port)
        self.assertFalse(hasattr(module, "WEB_PORT_ENV"))
        self.assertEqual(resolve_port(None), DEFAULT_PORT)

        with tempfile.TemporaryDirectory() as tmp:
            env = self._cli_env(tmp)
            proc = self._run_cli(env, "web", "-h")
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            output = proc.stdout.decode("utf-8", "replace")
            self.assertIn(PORT_ENV_VAR, output)
            self.assertNotIn("DUCK_CALENDAR_PORT", output)

    def test_cli_and_wsgi_share_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = self._cli_env(tmp)
            added = self._run_cli(env, "add", "2026-12-25", "CLI日程", "--time", "09:30")
            self.assertEqual(added.returncode, 0, added.stderr.decode("utf-8", "replace"))
            self.assertIn("已添加日程 #1", added.stdout.decode("utf-8", "replace"))

            with mock.patch.dict(os.environ, {cu.CALENDAR_DB_ENV: env[cu.CALENDAR_DB_ENV]}):
                module = load_wsgi_app()
                environ: Dict[str, Any] = {
                    "REQUEST_METHOD": "GET", "QUERY_STRING": "date=2026-12-25",
                    "CONTENT_LENGTH": "0", "REMOTE_ADDR": "127.0.0.1",
                    "wsgi.input": io.BytesIO(b""),
                }
                _status, _headers, output = run_wsgi(module.app, environ)
                items = json.loads(output.decode("utf-8"))["data"]["items"]
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["title"], "CLI日程")

                body = json.dumps({"date": "2026-12-26", "title": "Web日程"}).encode("utf-8")
                environ.update({
                    "REQUEST_METHOD": "POST", "QUERY_STRING": "",
                    "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body),
                })
                _status, _headers, output = run_wsgi(module.app, environ)
                self.assertTrue(json.loads(output.decode("utf-8"))["success"])

            listed = self._run_cli(env, "list", "--all")
            self.assertEqual(listed.returncode, 0)
            output_text = listed.stdout.decode("utf-8", "replace")
            self.assertIn("CLI日程", output_text)
            self.assertIn("Web日程", output_text)

    def test_web_page_uses_wsgi(self) -> None:
        with open(WEB_PAGE_PATH, "r", encoding="utf-8") as fp:
            html = fp.read()
        self.assertIn("cgi-api.js", html)
        self.assertIn("js/calendar.js", html)
        self.assertNotIn("localStorage.setItem", html)
        self.assertIn('id="editor-overlay"', html)
        self.assertIn('id="event-form"', html)
        # 顶栏改为 Topbar 声明式配置，btn-new 等按钮 id 在运行时由组件生成
        self.assertIn('"btn-new"', html)
        self.assertIn('js/components/topbar.js', html)
        right_panel = html.split('class="right-panel"', 1)[1].split('</div>\n    </div>', 1)[0]
        self.assertNotIn('id="event-form"', right_panel)
        self.assertNotIn('id="event-title"', right_panel)

    def test_web_page_asset_paths_exist(self) -> None:
        """页面在 pages/calendar/ 下，相对资源路径必须能解析到 web-tools 根目录的真实文件。"""
        class AssetCollector(html.parser.HTMLParser):
            def __init__(self) -> None:
                super().__init__()
                self.refs: list = []

            def handle_starttag(self, tag: str, attrs: list) -> None:
                if tag not in ("link", "script"):
                    return
                for name, value in attrs:
                    if name in ("href", "src") and value and not value.startswith(("http:", "https:", "data:")):
                        self.refs.append(value)

        with open(WEB_PAGE_PATH, "r", encoding="utf-8") as fp:
            collector = AssetCollector()
            collector.feed(fp.read())
        self.assertTrue(collector.refs)
        page_dir = os.path.dirname(WEB_PAGE_PATH)
        for ref in collector.refs:
            resolved = os.path.normpath(os.path.join(page_dir, ref))
            self.assertTrue(os.path.isfile(resolved), "静态资源不存在: %s -> %s" % (ref, resolved))


class CalendarHttpTest(unittest.TestCase):
    """HTTP 端到端：静态资源、页面与 PATCH 编辑链路。"""

    @staticmethod
    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    def test_page_assets_and_crud_over_http(self) -> None:
        from duck_utils.server import duck_server as ds

        tmp = tempfile.TemporaryDirectory()
        db_path = os.path.join(tmp.name, "calendar.db")
        port = self._free_port()
        server = ds.DuckServer(
            host="127.0.0.1", port=port,
            directory=os.path.join(PROJECT_ROOT, "duck_rush", "web-tools"),
            handler_class=ds.WebToolsRequestHandler,
        )
        with mock.patch.dict(os.environ, {cu.CALENDAR_DB_ENV: db_path, "DUCK_CGI_POOL": "0"}):
            server.start_in_thread()
            for _ in range(100):
                if server.is_running:
                    break
                time.sleep(0.01)

            def request(path: str, method: str = "GET",
                        payload: Optional[Dict[str, Any]] = None) -> Any:
                raw = json.dumps(payload).encode("utf-8") if payload is not None else b""
                headers = {"Content-Type": "application/json"} if raw else {}
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                try:
                    conn.request(method, path, body=raw, headers=headers)
                    response = conn.getresponse()
                    return response.status, response.read().decode("utf-8")
                finally:
                    conn.close()

            try:
                status, html = request("/pages/calendar/calendar.html")
                self.assertEqual(status, 200)
                self.assertIn('href="../../css/calendar.css', html)
                self.assertIn('id="editor-overlay"', html)
                for asset in ("/css/calendar.css", "/js/cgi-api.js", "/js/calendar.js"):
                    status, body = request(asset + "?v=1798133151")
                    self.assertEqual(status, 200, asset)
                    self.assertTrue(body)

                api_path = "/api/wsgi/calendar_api.py"
                status, body = request(api_path, "POST", {"date": "2026-12-25", "title": "http新增"})
                self.assertEqual(status, 200)
                eid = json.loads(body)["data"]["id"]
                status, body = request(api_path, "PATCH", {"id": eid, "title": "http编辑"})
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["data"]["title"], "http编辑")
                status, body = request(api_path + "?date=2026-12-25")
                self.assertEqual(json.loads(body)["data"]["items"][0]["title"], "http编辑")
                status, body = request(api_path + "?id=%d" % eid, "DELETE")
                self.assertEqual(json.loads(body)["data"]["deleted"], 1)
            finally:
                server.stop()
                tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
