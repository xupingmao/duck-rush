"""duck-prevent-sleep 的单元测试（仅依赖标准库）

运行: python tests/python/test_duck_prevent_sleep.py
"""

import os
import sys
import tempfile
import unittest
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
HERE = os.path.join(PROJECT_ROOT, "duck_rush", "os")
sys.path.insert(0, HERE)


def _load():
    """按文件名加载脚本（文件名带连字符，无法直接 import）"""
    import importlib.util

    path = os.path.join(HERE, "duck-prevent-sleep.py")
    spec = importlib.util.spec_from_file_location("duck_prevent_sleep", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dps = _load()


class TestWindowsFlags(unittest.TestCase):

    def test_default_keeps_screen_on(self):
        flags = dps.windows_execution_flags()
        self.assertEqual(
            flags,
            dps.ES_CONTINUOUS | dps.ES_SYSTEM_REQUIRED | dps.ES_DISPLAY_REQUIRED,
        )

    def test_allow_screen_off_drops_display_required(self):
        flags = dps.windows_execution_flags(False)
        self.assertEqual(flags, dps.ES_CONTINUOUS | dps.ES_SYSTEM_REQUIRED)
        self.assertEqual(flags & dps.ES_DISPLAY_REQUIRED, 0)

    def test_keep_screen_adds_display_required(self):
        flags = dps.windows_execution_flags(True)
        self.assertEqual(
            flags,
            dps.ES_CONTINUOUS | dps.ES_SYSTEM_REQUIRED | dps.ES_DISPLAY_REQUIRED,
        )


class TestMacArgs(unittest.TestCase):

    def test_default_keeps_screen_on(self):
        self.assertEqual(
            dps.mac_caffeinate_args(),
            ["caffeinate", "-d", "-i", "-m", "-u"],
        )

    def test_allow_screen_off_drops_display_flags(self):
        self.assertEqual(dps.mac_caffeinate_args(False), ["caffeinate", "-i", "-m"])

    def test_keep_screen_adds_display_flags(self):
        self.assertEqual(
            dps.mac_caffeinate_args(True),
            ["caffeinate", "-d", "-i", "-m", "-u"],
        )


class TestResolveKeepScreen(unittest.TestCase):

    def test_default_is_true(self):
        self.assertTrue(dps.resolve_keep_screen(False, False))

    def test_explicit_screen_flag(self):
        self.assertTrue(dps.resolve_keep_screen(True, False))

    def test_allow_screen_off_wins(self):
        self.assertFalse(dps.resolve_keep_screen(False, True))
        # 两个互斥选项同时给出时，允许息屏优先
        self.assertFalse(dps.resolve_keep_screen(True, True))


class TestFormatRemaining(unittest.TestCase):

    def test_within_one_day(self):
        self.assertEqual(dps.format_remaining(3661), "01:01:01")

    def test_over_one_day(self):
        self.assertEqual(dps.format_remaining(86400 * 2 + 62), "2 天 00:01:02")

    def test_negative_truncated(self):
        self.assertEqual(dps.format_remaining(-5), "00:00:00")

    def test_duration_minutes(self):
        self.assertEqual(dps.format_duration_minutes(144000), "100 天 00:00:00")


class FakeLogger:
    """记录事件但不写盘的假 logger"""

    def __init__(self):
        self.events = []

    def log(self, event, **fields):
        self.events.append((event, fields))


class TestReasserter(unittest.TestCase):

    def test_reassert_is_throttled_in_memory(self):
        flags = dps.ES_CONTINUOUS | dps.ES_SYSTEM_REQUIRED
        calls = []
        previous = iter([dps.ES_CONTINUOUS, flags])

        def set_state(value):
            calls.append(value)
            return next(previous)

        logger = FakeLogger()
        reassert, _ = dps.make_reasserter(set_state, flags, logger)
        with mock.patch.object(dps.time, "monotonic", side_effect=[0, 10, 20, 31]):
            results = [reassert() for _ in range(4)]

        self.assertEqual(results, [True, True, True, True])
        self.assertEqual(calls, [flags, flags])
        self.assertEqual(logger.events, [])

    def test_logs_when_power_request_was_lost(self):
        flags = dps.ES_CONTINUOUS | dps.ES_SYSTEM_REQUIRED

        def set_state(value):
            return dps.ES_CONTINUOUS  # 前值不含 SYSTEM_REQUIRED，说明请求被清掉

        logger = FakeLogger()
        reassert, _ = dps.make_reasserter(set_state, flags, logger)
        with mock.patch.object(dps.time, "monotonic", side_effect=[0, 31]):
            reassert()
            reassert()

        names = [event for event, _ in logger.events]
        self.assertEqual(names, ["power_request_lost"])

    def test_logs_failed_set_state(self):
        flags = dps.ES_CONTINUOUS | dps.ES_SYSTEM_REQUIRED
        reassert, _ = dps.make_reasserter(lambda value: 0, flags, FakeLogger())
        with mock.patch.object(dps.time, "monotonic", return_value=0):
            self.assertFalse(reassert())

    def test_release_restores_default_state(self):
        flags = dps.ES_CONTINUOUS | dps.ES_SYSTEM_REQUIRED
        calls = []
        set_state = lambda value: calls.append(value) or flags
        reassert, release = dps.make_reasserter(set_state, flags, FakeLogger())
        with mock.patch.object(dps.time, "monotonic", return_value=0):
            reassert()
        release()
        self.assertEqual(calls, [flags, dps.ES_CONTINUOUS])


class TestEventLogger(unittest.TestCase):

    def test_no_heartbeat_write_and_events_append(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "nested", "events.log")
            logger = dps.EventLogger(path=path)
            self.assertFalse(os.path.exists(path))
            logger.log("start", flags="0x80000001")
            logger.log("stop")
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertIn("start", lines[0])
            self.assertIn("stop", lines[1])

    def test_disabled_logger_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "events.log")
            logger = dps.EventLogger(path=path, enabled=False)
            logger.log("start")
            self.assertFalse(os.path.exists(path))

    def test_rotates_when_size_exceeded(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "events.log")
            logger = dps.EventLogger(path=path, max_bytes=150, backup_count=1)
            logger.log("start", marker="a")
            logger.log("power_request_lost", marker="b")
            logger.log("stop", marker="c")

            self.assertTrue(os.path.exists(path))
            self.assertTrue(os.path.exists(path + ".1"))
            # 单条日志可能略超上限，但主日志与备份都被限制在一条记录量级
            self.assertLess(os.path.getsize(path), 300)
            self.assertLess(os.path.getsize(path + ".1"), 300)
            with open(path, encoding="utf-8") as f:
                self.assertIn('"stop"', f.read())

    def test_suppresses_repeated_events_and_reports_count(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "events.log")
            logger = dps.EventLogger(path=path)
            with mock.patch.object(dps.time, "monotonic", side_effect=[0, 10, 61]):
                logger.log("set_state_failed")
                logger.log("set_state_failed")
                logger.log("set_state_failed")
            logger.log("stop")

            with open(path, encoding="utf-8") as f:
                lines = [dps.json.loads(line) for line in f.read().splitlines()]
            self.assertEqual([r["event"] for r in lines],
                             ["set_state_failed", "set_state_failed",
                              "suppressed_duplicates", "stop"])
            self.assertEqual(lines[2]["count"], 1)

    def test_zero_backup_truncates_instead_of_growing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "events.log")
            logger = dps.EventLogger(path=path, max_bytes=150, backup_count=0)
            for marker in ("a", "b", "c"):
                logger.log("event", marker=marker)

            self.assertFalse(os.path.exists(path + ".1"))
            self.assertLess(os.path.getsize(path), 300)
            with open(path, encoding="utf-8") as f:
                self.assertIn('"c"', f.read())


if __name__ == "__main__":
    unittest.main()
