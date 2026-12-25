# -*- coding: utf-8 -*-
"""duck-remind 数据层、WSGI 接口与 CLI 契约测试。

直接运行: python tests/python/test_remind.py
"""

import importlib.util
import io
import json
import os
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

from duck_utils.server import remind_util as ru
from duck_utils.server.wsgi_util import run_wsgi

WSGI_REMIND_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "remind.py")
CLI_REMIND_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "datetime", "duck-remind.py")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/remind.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_remind_under_test", WSGI_REMIND_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RemindUtilTest(unittest.TestCase):
    """数据层与状态机测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "reminders.jsonl")
        self.dao = ru.ReminderDao(self.path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parse_time(self) -> None:
        ts = ru.parse_time("+5m")
        self.assertGreater(ts, time.time() + 290)
        self.assertLess(ts, time.time() + 310)
        self.assertGreater(ru.parse_time("2分钟"), time.time() + 110)
        self.assertGreater(ru.parse_time("+1h"), time.time() + 3590)
        self.assertGreater(ru.parse_time("14:30"), time.time() - 1)
        self.assertGreater(ru.parse_time("2026-07-15 14:30"), 0)
        with self.assertRaises(ru.RemindError):
            ru.parse_time("")
        with self.assertRaises(ru.RemindError):
            ru.parse_time("not-a-time")
        with self.assertRaises(ru.RemindError):
            ru.parse_time("+0m")

    def test_crud_and_stats(self) -> None:
        now = time.time()
        first = self.dao.add(now + 100, "开会", 10)
        second = self.dao.add(now + 50, "喝水")
        self.assertEqual(first.id, 1)
        self.assertEqual(second.id, 2)
        self.assertEqual([it.id for it in self.dao.list_all()], [1, 2])
        self.assertEqual(self.dao.get_by_id(1).message, "开会")  # type: ignore[union-attr]
        self.assertEqual(self.dao.stats()["active"], 2)

        self.assertTrue(self.dao.update(2, message="喝茶"))
        self.assertEqual(self.dao.get_by_id(2).message, "喝茶")  # type: ignore[union-attr]
        self.dao.mark_done(1)
        self.assertEqual(self.dao.stats()["done"], 1)
        self.assertEqual([it.id for it in self.dao.list_all("done")], [1])
        self.assertEqual(self.dao.clear_done(), 1)
        self.assertEqual(self.dao.stats()["total"], 1)
        self.assertTrue(self.dao.remove(2))
        self.assertFalse(self.dao.remove(2))

    def test_list_all_sorted_desc(self) -> None:
        """列表按提醒时间倒序，时间相同时按 ID 倒序。"""
        now = time.time()
        self.dao.add(now + 100, "最晚")
        self.dao.add(now + 50, "较早")
        self.dao.add(now + 100, "同时间")
        items = self.dao.list_all()
        self.assertEqual([it.id for it in items], [3, 1, 2])
        self.assertEqual([it.remind_time for it in items],
                         sorted((it.remind_time for it in items), reverse=True))
        # 到期认领仍取最早到期的一条，不受展示排序影响
        self.dao.update(1, remind_time=now - 10)
        self.dao.update(2, remind_time=now - 20)
        due = self.dao.get_due()
        assert due is not None
        self.assertEqual(due.id, 2)

    def test_claim_and_resolve(self) -> None:
        now = time.time()
        item = self.dao.add(now - 10, "到期提醒", 3)
        self.assertEqual(self.dao.get_due().id, item.id)  # type: ignore[union-attr]

        claimed = self.dao.claim_due(channel=ru.CHANNEL_BROWSER, now=now)
        self.assertIsNotNone(claimed)
        assert claimed is not None
        self.assertEqual(claimed.id, item.id)
        self.assertEqual(claimed.status, ru.STATUS_TRIGGERED)
        self.assertEqual(claimed.channel, ru.CHANNEL_BROWSER)
        # 已被认领，不能被另一通道重复认领
        self.assertIsNone(self.dao.claim_due(channel=ru.CHANNEL_DAEMON, now=now))

        # 浏览器模式：只回收超时未处理的 triggered 记录
        self.assertIsNone(self.dao.claim_due(
            channel=ru.CHANNEL_DAEMON, include_pending=False, now=now + 10))
        reclaimed = self.dao.claim_due(
            channel=ru.CHANNEL_DAEMON, include_pending=False,
            now=now + ru.CLAIM_TIMEOUT + 1)
        self.assertIsNotNone(reclaimed)
        assert reclaimed is not None
        self.assertEqual(reclaimed.channel, ru.CHANNEL_DAEMON)

        snoozed = self.dao.resolve(item.id, "snooze", 7)
        self.assertEqual(snoozed.status, ru.STATUS_PENDING)
        self.assertGreater(snoozed.remind_time, time.time() + 400)
        self.assertEqual(snoozed.channel, "")
        done = self.dao.resolve(item.id, "close")
        self.assertEqual(done.status, ru.STATUS_DONE)

    def test_browser_notify_config(self) -> None:
        self.assertFalse(self.dao.get_browser_notify())
        self.assertTrue(self.dao.set_browser_notify(True))
        self.assertTrue(self.dao.get_browser_notify())
        self.assertFalse(self.dao.set_browser_notify(False))
        self.assertFalse(self.dao.get_browser_notify())

    def test_resolve_remind_path(self) -> None:
        """路径统一到 ~/.duck-rush/data/duck-remind，环境变量与参数可覆盖。"""
        new_dir = os.path.join(self.tmp.name, "new")
        with mock.patch.object(ru, "get_command_data_dir", return_value=new_dir), \
                mock.patch.dict(os.environ, {ru.REMIND_FILE_ENV: ""}):
            self.assertEqual(
                ru.resolve_remind_path(), os.path.join(new_dir, "reminders.jsonl"))
            self.assertEqual(
                ru.resolve_remind_dir(), new_dir)
        custom = os.path.join(self.tmp.name, "custom.jsonl")
        self.assertEqual(ru.resolve_remind_path(custom), custom)
        with mock.patch.dict(os.environ, {ru.REMIND_FILE_ENV: custom}):
            self.assertEqual(ru.resolve_remind_path(), custom)
        self.assertFalse(hasattr(ru, "_legacy_remind_path"))


class RemindWsgiTest(unittest.TestCase):
    """WSGI 接口测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "reminders.jsonl")
        self.module = load_wsgi_app()
        self.app = self.module.app
        self.dao = ru.ReminderDao(self.path)
        self.env_patch = mock.patch.dict(os.environ, {ru.REMIND_FILE_ENV: self.path})
        self.env_patch.start()
        self.daemon_patch = mock.patch.object(self.module, "start_daemon")
        self.daemon_patch.start()

    def tearDown(self) -> None:
        self.daemon_patch.stop()
        self.env_patch.stop()
        self.tmp.cleanup()

    def request(self, method: str = "GET", query: str = "",
                body: Optional[Dict[str, Any]] = None,
                remote: str = "127.0.0.1") -> Dict[str, Any]:
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw)),
            "REMOTE_ADDR": remote,
            "wsgi.input": io.BytesIO(raw),
        }
        status, _, output = run_wsgi(self.app, environ)
        return {"status": status, "payload": json.loads(output.decode("utf-8"))}

    def test_crud_via_wsgi(self) -> None:
        result = self.request("POST", body={
            "time": "+5m", "message": "写周报", "snooze": 8, "start_daemon": False})
        self.assertEqual(result["status"], 200)
        self.assertTrue(result["payload"]["success"])
        rid = result["payload"]["data"]["id"]
        self.assertEqual(result["payload"]["data"]["snooze_min"], 8)

        listed = self.request("GET", "status=active")
        self.assertEqual(len(listed["payload"]["data"]["items"]), 1)
        self.assertEqual(listed["payload"]["data"]["stats"]["active"], 1)
        self.assertFalse(listed["payload"]["data"]["browser_notify"])

        updated = self.request("PUT", body={"id": rid, "message": "交周报"})
        self.assertEqual(updated["payload"]["data"]["message"], "交周报")

        closed = self.request("PATCH", body={"id": rid, "action": "close"})
        self.assertEqual(closed["payload"]["data"]["status"], ru.STATUS_DONE)
        self.assertEqual(self.request("DELETE", "done=1")["payload"]["data"]["deleted"], 1)

    def test_due_claim_and_browser_notify_config(self) -> None:
        self.dao.add(time.time() - 5, "已到期")
        config = self.request("PUT", body={"browser_notify": True})
        self.assertTrue(config["payload"]["data"]["browser_notify"])
        self.assertTrue(self.dao.get_browser_notify())

        due = self.request("GET", "due=1&channel=browser")
        self.assertEqual(due["payload"]["data"]["item"]["message"], "已到期")
        self.assertIsNone(self.request("GET", "due=1&channel=browser")["payload"]["data"]["item"])

        resolved = self.request("PUT", body={"id": 1, "action": "snooze", "snooze": 2})
        self.assertEqual(resolved["payload"]["data"]["status"], ru.STATUS_PENDING)
        self.assertIsNone(self.request("GET", "due=1&channel=browser")["payload"]["data"]["item"])

    def test_reject_remote_client(self) -> None:
        result = self.request("GET", remote="192.168.1.10")
        self.assertEqual(result["status"], 200)
        self.assertFalse(result["payload"]["success"])
        self.assertEqual(result["payload"]["message"], "仅允许本机访问")

    def test_invalid_input(self) -> None:
        result = self.request("POST", body={"time": "bad", "message": "x"})
        self.assertFalse(result["payload"]["success"])
        self.assertIn("无法解析时间", result["payload"]["message"])


class RemindCliTest(unittest.TestCase):
    """CLI 契约测试（-h 无副作用）。"""

    def test_help_has_no_side_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
            env[ru.REMIND_FILE_ENV] = os.path.join(tmp, "reminders.jsonl")
            proc = subprocess.run(
                [sys.executable, CLI_REMIND_PATH, "-h"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            self.assertIn("duck-remind", proc.stdout.decode("utf-8", "replace"))
            self.assertFalse(os.path.exists(env[ru.REMIND_FILE_ENV]))

    def test_web_port_inherits_duck_server(self) -> None:
        from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port

        spec = importlib.util.spec_from_file_location("duck_remind_cli_port_test", CLI_REMIND_PATH)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.DEFAULT_PORT, DEFAULT_PORT)
        self.assertEqual(module.PORT_ENV_VAR, PORT_ENV_VAR)
        self.assertIs(module.resolve_port, resolve_port)
        self.assertFalse(hasattr(module, "WEB_PORT_ENV"))
        self.assertEqual(resolve_port(None), DEFAULT_PORT)

        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env[PORT_ENV_VAR] = "9123"
        proc = subprocess.run(
            [sys.executable, CLI_REMIND_PATH, "web", "-h"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        output = proc.stdout.decode("utf-8", "replace")
        self.assertIn(PORT_ENV_VAR, output)
        self.assertNotIn("DUCK_REMIND_PORT", output)


if __name__ == "__main__":
    unittest.main()
