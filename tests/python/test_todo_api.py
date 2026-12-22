# -*- coding: utf-8 -*-
"""Todo 功能测试：数据层、WSGI 接口与 duck-todo CLI（仅依赖标准库）。

直接运行: python tests/python/test_todo_api.py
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
from typing import Any, Dict, List

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import todo_util  # noqa: E402
from duck_utils.server.wsgi_util import run_wsgi  # noqa: E402

TODO_SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "todo.py")
TODO_CLI = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "duck-todo.py")


def load_todo_app() -> Any:
    """加载 todo.py 导出的 WSGI app。"""
    spec = importlib.util.spec_from_file_location("_duck_todo_wsgi_test", TODO_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


def wsgi_request(
    app: Any,
    method: str,
    query: str = "",
    body: Any = None,
    remote: str = "127.0.0.1",
) -> Dict[str, Any]:
    """在进程内驱动一次 WSGI 请求并解析统一 JSON 响应。"""
    raw = b"" if body is None else (
        body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
    )
    environ: Dict[str, Any] = {
        "REQUEST_METHOD": method,
        "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
        "REMOTE_ADDR": remote,
    }
    status, headers, output = run_wsgi(app, environ)
    text = output.decode("utf-8", "replace")
    try:
        payload: Any = json.loads(text)
    except ValueError:
        payload = text
    return {"status": status, "headers": headers, "payload": payload}


class TodoApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp(prefix="duck-todo-test-")
        self.data_file = os.path.join(self.tmpdir, "todos.json")
        self.old_env = os.environ.get(todo_util.TODO_FILE_ENV)
        os.environ[todo_util.TODO_FILE_ENV] = self.data_file
        self.app = load_todo_app()

    def tearDown(self) -> None:
        if self.old_env is None:
            os.environ.pop(todo_util.TODO_FILE_ENV, None)
        else:
            os.environ[todo_util.TODO_FILE_ENV] = self.old_env
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def cli(self, *args: str) -> str:
        """以子进程运行 duck-todo CLI，返回 stdout。"""
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [sys.executable, TODO_CLI] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=PROJECT_ROOT,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        return proc.stdout.decode("utf-8", "replace")

    # ── 数据层 ──────────────────────────────────

    def test_store_crud_and_persistence(self) -> None:
        store = todo_util.TodoStore()
        item = store.add_item("  写周报  ", priority="high", tags="工作, 紧急")
        self.assertEqual(item["id"], "1")
        self.assertEqual(item["title"], "写周报")
        self.assertEqual(item["priority"], "high")
        self.assertEqual(item["tags"], ["工作", "紧急"])
        self.assertFalse(item["done"])

        # 新实例从磁盘读取，验证持久化与 ID 递增
        reloaded = todo_util.TodoStore()
        second = reloaded.add_item("买牛奶")
        self.assertEqual(second["id"], "2")

        updated = reloaded.update_item("1", done=True, tags=[])
        self.assertTrue(updated["done"])
        self.assertEqual(updated["tags"], [])
        self.assertEqual(reloaded.stats(), {"total": 2, "todo": 1, "done": 1})
        self.assertTrue(reloaded.delete_item("2"))
        self.assertFalse(reloaded.delete_item("999"))
        self.assertEqual(reloaded.clear_items(done_only=True), 1)
        self.assertEqual(reloaded.stats()["total"], 0)

    def test_store_validation_and_corrupt_file(self) -> None:
        store = todo_util.TodoStore()
        with self.assertRaises(todo_util.TodoError):
            store.add_item("   ")
        with self.assertRaises(todo_util.TodoError):
            store.add_item("ok", priority="urgent")
        with self.assertRaises(todo_util.TodoError):
            store.update_item("missing", done=True)
        with self.assertRaises(todo_util.TodoError):
            store.list_items(status="invalid")

        with open(self.data_file, "w", encoding="utf-8") as fp:
            fp.write("{ broken json")
        self.assertEqual(store.list_items(), [])
        self.assertEqual(store.add_item("恢复后新增")["id"], "1")

    def test_store_list_filters_and_order(self) -> None:
        store = todo_util.TodoStore()
        store.add_item("低优先", priority="low", tags=["杂事"])
        store.add_item("高优先", priority="high", tags=["工作"])
        store.add_item("普通", priority="normal")
        store.update_item("2", done=True)

        todo_items = store.list_items(status="todo")
        self.assertEqual([item["title"] for item in todo_items], ["普通", "低优先"])
        self.assertEqual([item["title"] for item in store.list_items(status="done")], ["高优先"])
        self.assertEqual([item["title"] for item in store.list_items(query="工作")], ["高优先"])
        self.assertEqual([item["title"] for item in store.list_items(priority="low")], ["低优先"])

    # ── WSGI 接口 ────────────────────────────────

    def test_wsgi_crud_flow(self) -> None:
        created = wsgi_request(self.app, "POST", body={"title": "修复 bug", "priority": "high"})
        self.assertEqual(created["status"], 200)
        self.assertTrue(created["payload"]["success"])
        item_id = created["payload"]["data"]["id"]

        listed = wsgi_request(self.app, "GET", "status=todo&q=bug")
        self.assertEqual(len(listed["payload"]["data"]["items"]), 1)
        self.assertEqual(listed["payload"]["data"]["stats"]["todo"], 1)

        single = wsgi_request(self.app, "GET", "id=" + item_id)
        self.assertEqual(single["payload"]["data"]["title"], "修复 bug")

        updated = wsgi_request(self.app, "PUT", body={"id": item_id, "done": True})
        self.assertTrue(updated["payload"]["data"]["done"])
        patched = wsgi_request(self.app, "PATCH", body={"id": item_id, "title": "已修复"})
        self.assertEqual(patched["payload"]["data"]["title"], "已修复")

        deleted = wsgi_request(self.app, "DELETE", "id=" + item_id)
        self.assertEqual(deleted["payload"]["data"]["deleted"], 1)
        self.assertEqual(wsgi_request(self.app, "GET")["payload"]["data"]["stats"]["total"], 0)

    def test_wsgi_clear_and_errors(self) -> None:
        wsgi_request(self.app, "POST", body={"title": "A"})
        wsgi_request(self.app, "POST", body={"title": "B"})
        wsgi_request(self.app, "PUT", body={"id": "1", "done": True})

        bad_title = wsgi_request(self.app, "POST", body={"title": ""})
        self.assertFalse(bad_title["payload"]["success"])
        self.assertIn("不能为空", bad_title["payload"]["message"])

        bad_json = wsgi_request(self.app, "POST", body=b"not-json")
        self.assertFalse(bad_json["payload"]["success"])

        missing = wsgi_request(self.app, "DELETE", "id=999")
        self.assertFalse(missing["payload"]["success"])

        cleared = wsgi_request(self.app, "DELETE", "done=1")
        self.assertEqual(cleared["payload"]["data"]["deleted"], 1)
        self.assertEqual(wsgi_request(self.app, "GET")["payload"]["data"]["stats"]["total"], 1)

        all_cleared = wsgi_request(self.app, "DELETE", "all=1")
        self.assertEqual(all_cleared["payload"]["data"]["deleted"], 1)

    def test_wsgi_local_only_and_method(self) -> None:
        remote = wsgi_request(self.app, "GET", remote="8.8.8.8")
        self.assertFalse(remote["payload"]["success"])
        self.assertEqual(remote["payload"]["code"], "403")
        self.assertEqual(remote["status"], 200)

        method_not_allowed = wsgi_request(self.app, "OPTIONS")
        self.assertEqual(method_not_allowed["status"], 405)
        self.assertIn("Method Not Allowed", method_not_allowed["payload"])

    def test_wsgi_script_help_has_no_side_effects(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [sys.executable, TODO_SCRIPT, "--help"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=20,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("/api/wsgi/todo.py", proc.stdout.decode("utf-8", "replace"))
        self.assertFalse(os.path.exists(self.data_file))

    # ── CLI ──────────────────────────────────────

    def test_cli_workflow(self) -> None:
        out = self.cli("add", "写文档", "--priority", "high", "--tag", "工作", "--json")
        item = json.loads(out)
        self.assertEqual(item["id"], "1")
        self.assertEqual(item["priority"], "high")

        self.cli("add", "买菜")
        listed = json.loads(self.cli("list", "--json"))
        self.assertEqual(listed["stats"]["total"], 2)

        self.cli("done", "1")
        self.assertIn("✓ 写文档", self.cli("list", "--done"))
        self.cli("undone", "1")
        self.assertIn("○ 写文档", self.cli("list", "--todo"))

        self.cli("edit", "2", "--title", "买水果", "--tag", "生活")
        self.assertIn("买水果", self.cli("list", "-q", "生活"))

        self.assertIn("已删除 1 条", self.cli("delete", "1"))
        self.assertIn("共 1 条", self.cli("stats"))
        self.cli("clear")
        self.assertIn("暂无待办事项", self.cli("list"))

    def test_cli_and_wsgi_share_data(self) -> None:
        self.cli("add", "CLI 创建")
        payload = wsgi_request(self.app, "GET")["payload"]["data"]
        self.assertEqual(payload["items"][0]["title"], "CLI 创建")

        wsgi_request(self.app, "POST", body={"title": "WSGI 创建"})
        self.assertIn("WSGI 创建", self.cli("list"))

    # ── 项目树（Web 三栏页面） ────────────────────

    @staticmethod
    def _sample_projects() -> List[Dict[str, Any]]:
        return [{
            "id": "p-demo",
            "name": "官网改版",
            "desc": "Q4 重点项目",
            "color": "#7c5cff",
            "status": "active",
            "createdAt": 1700000000000,
            "tasks": [
                {
                    "id": "t1", "title": "首页视觉稿", "desc": "三版评审",
                    "status": "doing", "priority": "high", "due": None,
                    "createdAt": 1700000001000,
                    "comments": [{"id": "c1", "author": "林晓", "text": "用紫蓝渐变", "createdAt": 1700000002000}],
                },
                {
                    "id": "t2", "title": "组件库搭建", "desc": "",
                    "status": "done", "priority": "mid", "due": None,
                    "createdAt": 1700000003000, "comments": [],
                },
            ],
        }]

    def test_store_projects_and_cli_compat(self) -> None:
        store = todo_util.TodoStore()
        projects = store.replace_projects(self._sample_projects())
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0]["tasks"][0]["comments"][0]["author"], "林晓")
        self.assertEqual(store.get_projects(), projects)
        self.assertEqual(store.stats(), {"total": 2, "todo": 1, "done": 1})

        flat = store.list_items()
        self.assertEqual([item["title"] for item in flat], ["首页视觉稿", "组件库搭建"])
        self.assertFalse(flat[0]["done"])
        self.assertEqual(flat[0]["priority"], "high")
        self.assertTrue(flat[1]["done"])
        self.assertEqual(flat[1]["priority"], "normal")
        self.assertEqual(store.list_items(status="doing")[0]["title"], "首页视觉稿")

        done = store.update_item("t1", done=True)
        self.assertTrue(done["done"])
        self.assertEqual(store.stats()["done"], 2)
        self.assertTrue(store.delete_item("t2"))
        self.assertEqual(store.clear_items(done_only=True), 1)

    def test_wsgi_projects_tree_roundtrip(self) -> None:
        saved = wsgi_request(
            self.app, "PUT", body={"projects": self._sample_projects()}
        )
        self.assertTrue(saved["payload"]["success"])
        self.assertEqual(saved["payload"]["data"]["stats"]["total"], 2)

        fetched = wsgi_request(self.app, "GET")["payload"]["data"]
        self.assertEqual(fetched["projects"][0]["name"], "官网改版")
        self.assertEqual(len(fetched["items"]), 2)
        self.assertIn("首页视觉稿", self.cli("list"))

        bad = wsgi_request(self.app, "PUT", body={"projects": "not-a-list"})
        self.assertFalse(bad["payload"]["success"])

    def test_legacy_flat_data_migration(self) -> None:
        with open(self.data_file, "w", encoding="utf-8") as fp:
            json.dump({
                "next_id": 3,
                "items": [
                    {"id": "1", "title": "旧版任务", "done": True, "priority": "normal", "tags": ["工作"]},
                    {"id": "2", "title": "另一条", "done": False, "priority": "high", "tags": []},
                ],
            }, fp, ensure_ascii=False)

        store = todo_util.TodoStore()
        projects = store.get_projects()
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0]["name"], todo_util.DEFAULT_PROJECT_NAME)
        self.assertEqual(len(projects[0]["tasks"]), 2)
        self.assertEqual(projects[0]["tasks"][0]["status"], "done")
        self.assertEqual(projects[0]["tasks"][0]["priority"], "mid")
        self.assertIn("工作", projects[0]["tasks"][0]["desc"])
        self.assertEqual(store.stats(), {"total": 2, "todo": 1, "done": 1})
        self.assertEqual(store.add_item("新增")["id"], "3")

    def test_cli_help_has_no_side_effects(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        for flag in ("-h", "--help"):
            proc = subprocess.run(
                [sys.executable, TODO_CLI, flag],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=20,
            )
            self.assertEqual(proc.returncode, 0, flag)
            self.assertIn("duck-todo", proc.stdout.decode("utf-8", "replace"))
        self.assertFalse(os.path.exists(self.data_file))

    def test_web_port_inherits_duck_server(self) -> None:
        from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port

        spec = importlib.util.spec_from_file_location("duck_todo_cli_port_test", TODO_CLI)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.DEFAULT_PORT, DEFAULT_PORT)
        self.assertEqual(module.PORT_ENV_VAR, PORT_ENV_VAR)
        self.assertIs(module.resolve_port, resolve_port)
        self.assertFalse(hasattr(module, "DEFAULT_TODO_PORT"))
        self.assertEqual(resolve_port(None), DEFAULT_PORT)

    # ── 项目重命名 ─────────────────────────────

    def test_store_rename_project(self) -> None:
        store = todo_util.TodoStore()
        store.add_item("保留任务")
        projects = store.get_projects()
        self.assertEqual(len(projects), 1)
        project_id = projects[0]["id"]
        self.assertEqual(projects[0]["name"], todo_util.DEFAULT_PROJECT_NAME)

        renamed = store.rename_project(project_id, "  新项目名  ")
        self.assertEqual(renamed["name"], "新项目名")
        self.assertEqual(len(renamed["tasks"]), 1)
        self.assertEqual(renamed["tasks"][0]["title"], "保留任务")

        # 按旧名称匹配，并确认持久化
        renamed_again = todo_util.TodoStore().rename_project("新项目名", "最终项目名")
        self.assertEqual(renamed_again["name"], "最终项目名")
        self.assertEqual(todo_util.TodoStore().get_projects()[0]["name"], "最终项目名")

        with self.assertRaises(todo_util.TodoError):
            store.rename_project("最终项目名", "   ")
        with self.assertRaises(todo_util.TodoError):
            store.rename_project("不存在的项目", "新名字")

    def test_wsgi_rename_project(self) -> None:
        res = wsgi_request(self.app, "PUT", body={
            "action": "rename_project", "id": "p1", "name": "接口重命名",
        })
        self.assertEqual(res["status"], 200)
        self.assertEqual(res["payload"]["data"]["project"]["name"], "接口重命名")
        projects = wsgi_request(self.app, "GET")["payload"]["data"]["projects"]
        self.assertEqual(projects[0]["name"], "接口重命名")

        # POST 支持 project_id + 查询参数形式
        res = wsgi_request(self.app, "POST", body={
            "action": "rename_project", "name": "二次重命名",
        }, query="id=p1")
        self.assertEqual(res["status"], 200)
        self.assertEqual(res["payload"]["data"]["project"]["name"], "二次重命名")

        bad = wsgi_request(self.app, "PUT", body={
            "action": "rename_project", "id": "p1", "name": "",
        })
        self.assertEqual(bad["status"], 200)
        self.assertNotEqual(bad["payload"]["code"], 0)

    def test_cli_projects_and_rename(self) -> None:
        out = self.cli("projects")
        self.assertIn(todo_util.DEFAULT_PROJECT_NAME, out)
        self.assertIn("[p1]", out)

        out = self.cli("project-rename", todo_util.DEFAULT_PROJECT_NAME, "命令行项目")
        self.assertIn("命令行项目", out)
        data = json.loads(self.cli("projects", "--json"))
        self.assertEqual(data["projects"][0]["name"], "命令行项目")

        # 别名与 JSON 输出
        out = self.cli("rename-project", "p1", "别名项目", "--json")
        self.assertEqual(json.loads(out)["name"], "别名项目")


if __name__ == "__main__":
    unittest.main()
