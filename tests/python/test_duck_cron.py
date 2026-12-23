# -*- coding: utf-8 -*-
"""duck-cron 测试：调度表达式、下次执行时间、任务存储、命令执行、CLI 与 WSGI（仅标准库 + unittest）。

直接运行: python tests/python/test_duck_cron.py
"""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from typing import Any, Dict, List, Optional

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import cron_util  # noqa: E402
from duck_utils.server.cron_util import (  # noqa: E402
    CronError,
    CronStore,
    STATUS_NEVER,
    describe_schedule,
    execute_command,
    import_crontab_entries,
    next_run_at,
    parse_crontab_text,
    parse_schedule,
    run_due_once,
    run_job_now,
)
from duck_utils.server.wsgi_util import run_wsgi  # noqa: E402

CLI_SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "datetime", "duck-cron.py")
WSGI_SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "cron.py")


def local_ts(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> float:
    return datetime(year, month, day, hour, minute).timestamp()


def load_wsgi_module() -> Any:
    spec = importlib.util.spec_from_file_location("cron_wsgi_under_test", WSGI_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def wsgi_call(
    app: Any,
    method: str,
    query: str = "",
    body: Optional[Dict[str, Any]] = None,
    remote: str = "127.0.0.1",
) -> Dict[str, Any]:
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
    environ: Dict[str, Any] = {
        "REQUEST_METHOD": method,
        "PATH_INFO": "/api/cron",
        "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(raw)),
        "CONTENT_TYPE": "application/json",
        "wsgi.input": io.BytesIO(raw),
        "REMOTE_ADDR": remote,
        "REMOTE_PORT": 12345,
    }
    status, _, payload = run_wsgi(app, environ)
    assert status == 200, payload
    return json.loads(payload.decode("utf-8"))


class TestSchedule(unittest.TestCase):
    def test_parse_cron_fields(self) -> None:
        sch = parse_schedule("*/15 1-3 * jan,feb mon-fri")
        self.assertEqual(sch.kind, "cron")
        self.assertEqual(sch.minutes, {0, 15, 30, 45})
        self.assertEqual(sch.hours, {1, 2, 3})
        self.assertEqual(sch.months, {1, 2})
        self.assertEqual(sch.weekdays, {1, 2, 3, 4, 5})
        self.assertTrue(sch.day_any)
        self.assertFalse(sch.weekday_any)
        # 日字段为 *、周字段受限时：只能按周过滤
        self.assertTrue(parse_schedule("0 0 * * 1").day_any)
        self.assertFalse(parse_schedule("0 0 1 * *").day_any)
        # 星期日 7 与 0 等价
        self.assertEqual(parse_schedule("0 0 * * 7").weekdays, {0})
        # 宏展开
        self.assertEqual(parse_schedule("@daily").minutes, {0})
        self.assertEqual(parse_schedule("@hourly").raw, "0 * * * *")
        # 单值+步长：从该值到上限
        self.assertEqual(parse_schedule("5/20 * * * *").minutes, {5, 25, 45})

    def test_parse_every(self) -> None:
        self.assertEqual(parse_schedule("@every 30s").interval, 30)
        self.assertEqual(parse_schedule("@every 5m").interval, 300)
        self.assertEqual(parse_schedule("@every 2h").interval, 7200)
        self.assertEqual(parse_schedule("@every 1d").interval, 86400)
        self.assertEqual(parse_schedule("@every 10分钟").interval, 600)
        self.assertEqual(parse_schedule("every 45s").interval, 45)

    def test_invalid_schedules(self) -> None:
        for bad in [
            "", "   ", "* * * *", "* * * * * *", "60 * * * *", "* 24 * * *",
            "* * 0 * *", "* * * 13 *", "* * * * 8", "*/0 * * * *", "5-1 * * * *",
            "@reboot", "@every 0s", "@every abc", "a * * * *",
        ]:
            with self.assertRaises(CronError, msg=bad):
                parse_schedule(bad)

    def test_next_run_at(self) -> None:
        self.assertEqual(next_run_at("0 3 * * *", local_ts(2026, 1, 1, 4, 0)),
                         local_ts(2026, 1, 2, 3, 0))
        self.assertEqual(next_run_at("* * * * *", local_ts(2026, 1, 1, 10, 0) + 30),
                         local_ts(2026, 1, 1, 10, 1))
        self.assertEqual(next_run_at("*/5 * * * *", local_ts(2026, 1, 1, 10, 2)),
                         local_ts(2026, 1, 1, 10, 5))
        # 2026-12-23 是周三，下一个周一为 12-28
        self.assertEqual(next_run_at("0 9 * * 1", local_ts(2026, 12, 23, 10, 0)),
                         local_ts(2026, 12, 28, 9, 0))
        self.assertEqual(next_run_at("0 0 1 * *", local_ts(2026, 12, 23, 10, 0)),
                         local_ts(2027, 1, 1, 0, 0))
        # 日与星期同时限定时任一命中（Vixie cron 语义）：先命中 12-04 周五
        self.assertEqual(next_run_at("0 0 13 * 5", local_ts(2026, 12, 1, 0, 0)),
                         local_ts(2026, 12, 4, 0, 0))
        self.assertEqual(next_run_at("@every 10m", 1000.0), 1600.0)
        # 严格晚于给定时间：正好在整分边界时取下一分钟
        self.assertEqual(next_run_at("* * * * *", local_ts(2026, 1, 1, 10, 0)),
                         local_ts(2026, 1, 1, 10, 1))

    def test_describe_schedule(self) -> None:
        self.assertEqual(describe_schedule("* * * * *"), "每分钟")
        self.assertEqual(describe_schedule("*/5 * * * *"), "每 5 分钟")
        self.assertEqual(describe_schedule("0 */2 * * *"), "每 2 小时（第 0 分）")
        self.assertEqual(describe_schedule("0 3 * * *"), "每天 03:00")
        self.assertEqual(describe_schedule("@daily"), "每天 00:00")
        self.assertEqual(describe_schedule("0 9 * * 1"), "每周一 09:00")
        self.assertEqual(describe_schedule("0 0 1 * *"), "每月 1 日 00:00")
        self.assertEqual(describe_schedule("0 0 1 1 *"), "每年 1 月 1 日 00:00")
        self.assertEqual(describe_schedule("@every 30s"), "每 30 秒")
        self.assertEqual(describe_schedule("@every 5m"), "每 5 分钟")
        self.assertEqual(describe_schedule("@every 2h"), "每 2 小时")
        self.assertEqual(describe_schedule("@every 1d"), "每 1 天")
        self.assertTrue(describe_schedule("1,2 * * * *").startswith("自定义"))
        self.assertEqual(describe_schedule("not valid"), "not valid")


class TestExecute(unittest.TestCase):
    def test_success_and_failure(self) -> None:
        ok = execute_command("echo hello")
        self.assertEqual(ok.status, "success")
        self.assertEqual(ok.exit_code, 0)
        self.assertIn("hello", ok.stdout)
        self.assertGreaterEqual(ok.duration, 0.0)

        failed = execute_command("exit 3")
        self.assertEqual(failed.status, "failed")
        self.assertEqual(failed.exit_code, 3)

    def test_timeout(self) -> None:
        script = '"%s" -c "import time; time.sleep(5)"' % sys.executable
        result = execute_command(script, timeout=1.0)
        self.assertEqual(result.status, "timeout")
        self.assertIsNone(result.exit_code)
        self.assertIn("超时", result.stderr)
        self.assertLess(result.duration, 4.5)

    def test_output_truncated_and_bad_cwd(self) -> None:
        script = '"%s" -c "print(\'x\' * 5000)"' % sys.executable
        result = execute_command(script)
        self.assertEqual(result.status, "success")
        self.assertLess(len(result.stdout), 4100)
        self.assertTrue(result.stdout.startswith("…"))

        bad_cwd = execute_command("echo hi", cwd=os.path.join(tempfile.gettempdir(), "no-such-dir-duck-xyz"))
        self.assertEqual(bad_cwd.status, "error")
        self.assertIn("工作目录不存在", bad_cwd.stderr)


class CronTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="duck-cron-test-")
        self.path = os.path.join(self.tmp, "jobs.json")
        self.old_env = os.environ.get("DUCK_CRON_FILE")
        os.environ["DUCK_CRON_FILE"] = self.path
        self.store = CronStore(self.path)

    def tearDown(self) -> None:
        if self.old_env is None:
            os.environ.pop("DUCK_CRON_FILE", None)
        else:
            os.environ["DUCK_CRON_FILE"] = self.old_env
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestCronStore(CronTestBase):
    def test_add_list_update_remove(self) -> None:
        job = self.store.add_job("*/5 * * * *", "echo hello")
        self.assertEqual(job.id, 1)
        self.assertEqual(job.name, "echo hello")
        self.assertTrue(job.enabled)
        self.assertEqual(job.last_status, STATUS_NEVER)
        self.assertGreater(job.next_run_at, 0)
        data = job.to_dict()
        self.assertEqual(data["schedule_text"], "每 5 分钟")
        self.assertIn("next_run_text", data)

        job2 = self.store.add_job("@every 10m", "echo world", name="世界", cwd=self.tmp, timeout=12)
        self.assertEqual(job2.id, 2)
        self.assertEqual(job2.name, "世界")
        self.assertEqual(job2.cwd, os.path.abspath(self.tmp))
        self.assertEqual(job2.timeout, 12)

        # 持久化：新实例读到相同数据
        again = CronStore(self.path)
        jobs = again.list_jobs()
        self.assertEqual([j.id for j in jobs], [1, 2])
        self.assertEqual(jobs[0].schedule, "*/5 * * * *")

        updated = self.store.update_job(1, schedule="@daily", command="echo changed", name="改")
        self.assertEqual(updated.schedule, "@daily")
        self.assertEqual(updated.command, "echo changed")
        self.assertEqual(updated.name, "改")

        disabled = self.store.update_job(1, enabled=False)
        self.assertFalse(disabled.enabled)
        self.assertEqual(disabled.next_run_at, 0.0)
        enabled = self.store.update_job(1, enabled=True)
        self.assertTrue(enabled.enabled)
        self.assertGreater(enabled.next_run_at, 0)

        self.assertTrue(self.store.remove_job(1))
        self.assertFalse(self.store.remove_job(1))
        self.assertEqual([j.id for j in self.store.list_jobs()], [2])
        self.assertEqual(self.store.clear_jobs(), 1)
        self.assertEqual(self.store.list_jobs(), [])

    def test_validation(self) -> None:
        with self.assertRaises(CronError):
            self.store.add_job("bad schedule", "echo x")
        with self.assertRaises(CronError):
            self.store.add_job("* * * * *", "   ")
        with self.assertRaises(CronError):
            self.store.add_job("* * * * *", "echo x", cwd=os.path.join(self.tmp, "missing"))
        with self.assertRaises(CronError):
            self.store.add_job("* * * * *", "echo x", timeout=0)
        with self.assertRaises(CronError):
            self.store.add_job("* * * * *", "echo x", timeout=999999)
        with self.assertRaises(CronError):
            self.store.add_job("* * * * *", "echo x", name="x" * 200)
        with self.assertRaises(CronError):
            self.store.get_job(999)
        with self.assertRaises(CronError):
            self.store.update_job(999, name="nope")

    def test_claim_finish_and_manual_run(self) -> None:
        job = self.store.add_job("@every 60s", "echo scheduled", name="定时", timeout=10)
        due_time = job.next_run_at + 0.1
        claimed = self.store.claim_due_jobs(now=due_time)
        self.assertEqual([j.id for j in claimed], [job.id])
        self.assertTrue(claimed[0].running)
        # 已推进到下一次且不会重复认领
        after_claim = self.store.get_job(job.id)
        self.assertTrue(after_claim.running)
        self.assertAlmostEqual(after_claim.next_run_at, due_time + 60, delta=0.01)
        self.assertEqual(self.store.claim_due_jobs(now=due_time + 0.5), [])

        result = execute_command("echo ran")
        record = self.store.finish_run(job.id, result, trigger="schedule", advance_next=False)
        self.assertEqual(record["job_id"], job.id)
        self.assertEqual(record["status"], "success")
        self.assertEqual(record["trigger"], "schedule")
        self.assertIn("ran", record["stdout"])
        finished_job = self.store.get_job(job.id)
        self.assertFalse(finished_job.running)
        self.assertEqual(finished_job.last_status, "success")
        self.assertEqual(finished_job.last_exit_code, 0)
        self.assertEqual(finished_job.run_count, 1)
        self.assertEqual(finished_job.fail_count, 0)

        # 手动立即执行
        manual = run_job_now(self.store, job.id, trigger="manual")
        self.assertEqual(manual["trigger"], "manual")
        self.assertEqual(manual["status"], "success")
        runs = self.store.list_runs(limit=10)
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0]["id"], manual["id"])  # 最新在前
        self.assertEqual(self.store.list_runs(limit=10, job_id=job.id)[0]["id"], manual["id"])
        fetched = self.store.get_run(manual["id"])
        assert fetched is not None
        self.assertIn("scheduled", fetched["stdout"])

    def test_manual_run_busy_and_failure_count(self) -> None:
        job = self.store.add_job("@every 5m", "exit 5", name="失败任务")
        record = run_job_now(self.store, job.id)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["exit_code"], 5)
        updated = self.store.get_job(job.id)
        self.assertEqual(updated.run_count, 1)
        self.assertEqual(updated.fail_count, 1)

        snapshot = self.store.begin_manual_run(job.id)
        self.assertTrue(snapshot.running)
        with self.assertRaises(CronError):
            self.store.begin_manual_run(job.id)
        self.store.reset_running()
        self.assertFalse(self.store.get_job(job.id).running)

    def test_run_due_once(self) -> None:
        job = self.store.add_job("@every 30s", "echo due-run", name="到期")
        records = run_due_once(self.store, now=job.next_run_at + 0.01)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "success")
        self.assertIn("due-run", records[0]["stdout"])
        # 同一时间点不会重复执行
        self.assertEqual(run_due_once(self.store, now=job.next_run_at + 0.02), [])
        # 停用任务不会被认领（此时只有任务 #1 到期，停用的 #2 不在其中）
        disabled = self.store.add_job("* * * * *", "echo never", enabled=False)
        self.assertEqual(disabled.next_run_at, 0.0)
        far_future = disabled.created_at + 3600
        claimed = self.store.claim_due_jobs(now=far_future)
        self.assertEqual([job.id for job in claimed], [job.id])
        self.assertNotIn(disabled.id, [job.id for job in claimed])

    def test_clear_runs(self) -> None:
        job = self.store.add_job("* * * * *", "echo x")
        run_job_now(self.store, job.id)
        run_job_now(self.store, job.id)
        self.assertEqual(len(self.store.list_runs()), 2)
        self.assertEqual(self.store.clear_runs(job_id=job.id), 2)
        self.assertEqual(self.store.list_runs(), [])

    def test_import_crontab(self) -> None:
        text = "\n".join([
            "# comment",
            "SHELL=/bin/bash",
            "MAILTO=\"\"",
            "*/5 * * * * echo five >> out.log",
            "0 3 * * * /usr/bin/backup.sh --flag",
            "@daily echo daily",
            "@every 10m echo every",
            "0 9 * * 1-5 echo weekday",
            "this is not cron",
            "61 * * * * echo invalid",
            "",
        ])
        entries = parse_crontab_text(text)
        self.assertEqual(len(entries), 5)
        self.assertEqual(entries[0], ("*/5 * * * *", "echo five >> out.log"))
        self.assertEqual(entries[3], ("@every 10m", "echo every"))
        added, skipped = import_crontab_entries(self.store, entries)
        self.assertEqual((added, skipped), (5, 0))
        added2, skipped2 = import_crontab_entries(self.store, entries)
        self.assertEqual((added2, skipped2), (0, 5))
        self.assertEqual(len(self.store.list_jobs()), 5)


class TestCronCli(CronTestBase):
    def cli(self, *args: str, path: Optional[str] = None) -> subprocess.CompletedProcess[bytes]:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        env["DUCK_CRON_FILE"] = path or self.path
        return subprocess.run(
            [sys.executable, CLI_SCRIPT] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, cwd=PROJECT_ROOT, timeout=30,
        )

    def test_help_no_side_effect(self) -> None:
        fresh = os.path.join(self.tmp, "fresh", "jobs.json")
        proc = self.cli("-h", path=fresh)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("duck-cron", proc.stdout.decode("utf-8"))
        self.assertEqual(proc.stderr, b"")
        self.assertFalse(os.path.exists(fresh))
        proc = self.cli("add", "-h", path=fresh)
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(os.path.exists(fresh))

    def test_cli_workflow(self) -> None:
        out = self.cli("add", "*/5 * * * *", "echo hello", "--name", "打招呼", "--timeout", "15", "--json")
        self.assertEqual(out.returncode, 0, out.stderr.decode("utf-8", "replace"))
        job = json.loads(out.stdout.decode("utf-8"))
        self.assertEqual(job["id"], 1)
        self.assertEqual(job["name"], "打招呼")
        self.assertEqual(job["schedule_text"], "每 5 分钟")

        listed = self.cli("list", "--json")
        payload = json.loads(listed.stdout.decode("utf-8"))
        self.assertEqual(payload["stats"]["total"], 1)
        self.assertFalse(payload["daemon_running"])

        shown = json.loads(self.cli("show", "1", "--json").stdout.decode("utf-8"))
        self.assertEqual(shown["command"], "echo hello")

        edited = self.cli("edit", "1", "--schedule", "@every 10m", "--disable", "--json")
        self.assertEqual(edited.returncode, 0, edited.stderr.decode("utf-8", "replace"))
        edited_job = json.loads(edited.stdout.decode("utf-8"))
        self.assertFalse(edited_job["enabled"])
        self.assertEqual(edited_job["next_run_at"], 0)

        enabled = self.cli("enable", "1", "--json")
        self.assertTrue(json.loads(enabled.stdout.decode("utf-8"))["enabled"])

        run = self.cli("run", "1", "--json")
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
        record = json.loads(run.stdout.decode("utf-8"))
        self.assertEqual(record["status"], "success")
        self.assertIn("hello", record["stdout"])
        run_id = record["id"]

        runs = json.loads(self.cli("runs", "--json").stdout.decode("utf-8"))
        self.assertEqual(len(runs["runs"]), 1)
        shown_run = json.loads(self.cli("run-show", str(run_id), "--json").stdout.decode("utf-8"))
        self.assertEqual(shown_run["id"], run_id)

        nxt = self.cli("next", "*/5 * * * *", "-n", "3", "--json")
        self.assertEqual(nxt.returncode, 0, nxt.stderr.decode("utf-8", "replace"))
        times = json.loads(nxt.stdout.decode("utf-8"))["times"]
        self.assertEqual(len(times), 3)
        self.assertTrue(times[0] < times[1] < times[2])

        # 失败命令返回退出码 1
        self.assertEqual(self.cli("add", "@daily", "exit 4", "--name", "失败").returncode, 0)
        failed = self.cli("run", "2", "--json")
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(json.loads(failed.stdout.decode("utf-8"))["status"], "failed")

        crontab_file = os.path.join(self.tmp, "crontab.txt")
        with open(crontab_file, "w", encoding="utf-8") as fp:
            fp.write("# demo\n*/10 * * * * echo imported\n@daily echo daily-imported\n")
        dry = self.cli("import-crontab", "-f", crontab_file, "--dry-run", "--json")
        self.assertEqual(dry.returncode, 0)
        self.assertEqual(len(json.loads(dry.stdout.decode("utf-8"))["entries"]), 2)
        imp = self.cli("import-crontab", "-f", crontab_file, "--json")
        self.assertEqual(imp.returncode, 0, imp.stderr.decode("utf-8", "replace"))
        imp_data = json.loads(imp.stdout.decode("utf-8"))
        self.assertEqual(imp_data["added"], 2)
        again = json.loads(self.cli("import-crontab", "-f", crontab_file, "--json").stdout.decode("utf-8"))
        self.assertEqual(again["added"], 0)
        self.assertEqual(again["skipped"], 2)

        status = json.loads(self.cli("status", "--json").stdout.decode("utf-8"))
        self.assertEqual(status["stats"]["total"], 4)
        self.assertFalse(status["daemon_running"])

        removed = self.cli("remove", "1", "2", "--json")
        self.assertEqual(json.loads(removed.stdout.decode("utf-8"))["deleted"], 2)
        cleared = self.cli("clear", "--json")
        self.assertEqual(json.loads(cleared.stdout.decode("utf-8"))["deleted"], 2)

    def test_cli_text_output_and_errors(self) -> None:
        self.assertEqual(self.cli("add", "* * * * *", "echo hi", "--name", "文本任务").returncode, 0)
        listed = self.cli("list")
        out = listed.stdout.decode("utf-8")
        self.assertIn("文本任务", out)
        self.assertIn("调度守护进程", out)
        bad = self.cli("add", "not a cron", "echo x")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("错误", bad.stderr.decode("utf-8", "replace"))
        missing = self.cli("show", "999")
        self.assertEqual(missing.returncode, 1)


class TestCronWsgi(CronTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.module = load_wsgi_module()
        self.app = self.module.app
        self.spawned: List[Any] = []
        original = cron_util.daemon_util.spawn_detached

        def fake_spawn(script: str, args: List[str], log_path: str, cwd: Optional[str] = None) -> int:
            self.spawned.append((script, args, log_path))
            return 12345

        self.addCleanup(setattr, cron_util.daemon_util, "spawn_detached", original)
        cron_util.daemon_util.spawn_detached = fake_spawn

    def test_crud_validate_run_and_runs(self) -> None:
        res = wsgi_call(self.app, "GET")
        self.assertTrue(res["success"])
        self.assertEqual(res["data"]["jobs"], [])
        self.assertIn("stats", res["data"])
        self.assertIn("daemon_running", res["data"])

        res = wsgi_call(self.app, "POST", body={
            "action": "add", "schedule": "*/5 * * * *", "command": "echo web", "name": "网页任务",
        })
        self.assertTrue(res["success"], res)
        job_id = res["data"]["job"]["id"]

        res = wsgi_call(self.app, "POST", body={"action": "add", "schedule": "bad", "command": "echo"})
        self.assertFalse(res["success"])

        res = wsgi_call(self.app, "GET", query="view=job&id=%d" % job_id)
        self.assertEqual(res["data"]["job"]["name"], "网页任务")

        res = wsgi_call(self.app, "POST", body={"action": "validate", "schedule": "*/10 * * * *"})
        self.assertTrue(res["data"]["valid"])
        self.assertEqual(res["data"]["text"], "每 10 分钟")
        res = wsgi_call(self.app, "POST", body={"action": "validate", "schedule": "nope"})
        self.assertFalse(res["data"]["valid"])
        self.assertIn("5 个字段", res["data"]["message"])

        res = wsgi_call(self.app, "POST", body={
            "action": "update", "id": job_id, "command": "echo web2", "timeout": 20,
        })
        self.assertTrue(res["success"], res)
        self.assertEqual(res["data"]["job"]["command"], "echo web2")
        self.assertEqual(res["data"]["job"]["timeout"], 20)

        res = wsgi_call(self.app, "POST", body={"action": "disable", "id": job_id})
        self.assertFalse(res["data"]["job"]["enabled"])
        res = wsgi_call(self.app, "POST", body={"action": "enable", "id": job_id})
        self.assertTrue(res["data"]["job"]["enabled"])

        # 立即执行：后台拉起独立子进程，不阻塞请求
        res = wsgi_call(self.app, "POST", body={"action": "run", "id": job_id})
        self.assertTrue(res["success"], res)
        self.assertEqual(len(self.spawned), 1)
        self.assertTrue(self.spawned[0][0].endswith("duck-cron.py"))
        self.assertEqual(self.spawned[0][1], ["run", str(job_id), "--quiet"])

        # 用核心层产生两条执行记录，再通过接口读取与清空
        record = run_job_now(CronStore(), job_id, trigger="manual")
        res = wsgi_call(self.app, "GET", query="view=runs&limit=10")
        self.assertEqual(len(res["data"]["runs"]), 1)
        res = wsgi_call(self.app, "GET", query="view=run&run_id=%d" % record["id"])
        self.assertEqual(res["data"]["run"]["job_id"], job_id)
        res = wsgi_call(self.app, "POST", body={"action": "clear_runs"})
        self.assertEqual(res["data"]["removed"], 1)

        res = wsgi_call(self.app, "POST", body={"action": "delete", "id": job_id})
        self.assertTrue(res["success"])
        res = wsgi_call(self.app, "POST", body={"action": "delete", "id": job_id})
        self.assertFalse(res["success"])

    def test_daemon_actions_and_security(self) -> None:
        # 启停守护进程走 CLI 子进程真实逻辑，这里只验证未知动作与非法请求
        res = wsgi_call(self.app, "POST", body={"action": "unknown"})
        self.assertFalse(res["success"])
        res = wsgi_call(self.app, "GET", remote="10.0.0.8")
        self.assertFalse(res["success"])
        self.assertEqual(str(res["code"]), "403")
        res = wsgi_call(self.app, "POST", body={"action": "run", "id": 999})
        self.assertFalse(res["success"])


if __name__ == "__main__":
    unittest.main()
