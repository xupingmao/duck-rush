# -*- coding: utf-8 -*-
"""duck-git Web 工作台测试：共享数据层、WSGI 接口与 CLI 入口（仅标准库 + unittest）。

直接运行: python tests/python/test_git_web_api.py
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Optional

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server.git_util import (  # noqa: E402
    GitError,
    dispatch,
    get_branches,
    get_commit_files,
    get_contributors,
    get_diff,
    get_log,
    get_overview,
    get_status,
    resolve_repo,
    run_action,
    validate_paths,
    validate_ref,
)
from duck_utils.server.wsgi_util import run_wsgi  # noqa: E402

CLI_SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "git", "duck-git.py")
WSGI_SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "git.py")


def load_wsgi_app() -> Any:
    spec = importlib.util.spec_from_file_location("git_wsgi_under_test", WSGI_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


def load_cli_module() -> Any:
    spec = importlib.util.spec_from_file_location("duck_git_under_test", CLI_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(repo: str, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", repo] + list(args),
        capture_output=True, encoding="utf-8", errors="replace", check=True,
    )
    return proc.stdout.strip()


class TempGitRepo:
    """创建带一次初始提交的临时 git 仓库。"""

    def __init__(self, branch: str = "master") -> None:
        self.root = tempfile.mkdtemp(prefix="duck-git-test-")
        self.recent_dir = tempfile.mkdtemp(prefix="duck-git-recent-")
        self._old_recent = os.environ.get("DUCK_GIT_RECENT_FILE")
        os.environ["DUCK_GIT_RECENT_FILE"] = os.path.join(self.recent_dir, "repos.json")
        git(self.root, "init", "-b", branch)
        git(self.root, "config", "user.name", "Tester")
        git(self.root, "config", "user.email", "tester@example.com")
        self.write("README.md", "hello\nworld\n")
        git(self.root, "add", "README.md")
        git(self.root, "commit", "-m", "init: hello")

    def write(self, rel: str, content: str) -> str:
        path = os.path.join(self.root, rel)
        parent = os.path.dirname(path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fp:
            fp.write(content)
        return path

    def close(self) -> None:
        if self._old_recent is None:
            os.environ.pop("DUCK_GIT_RECENT_FILE", None)
        else:
            os.environ["DUCK_GIT_RECENT_FILE"] = self._old_recent
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.recent_dir, ignore_errors=True)


class TestGitUtil(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = TempGitRepo()
        self.root = self.repo.root

    def tearDown(self) -> None:
        self.repo.close()

    def test_resolve_repo_and_invalid(self) -> None:
        self.assertEqual(os.path.normcase(resolve_repo(self.root)), os.path.normcase(self.root))
        # 子目录也能解析到仓库根
        sub = os.path.join(self.root, "sub")
        os.makedirs(sub, exist_ok=True)
        self.assertEqual(os.path.normcase(resolve_repo(sub)), os.path.normcase(self.root))
        with self.assertRaises(GitError):
            resolve_repo(tempfile.gettempdir())

    def test_validate_ref_and_paths(self) -> None:
        self.assertEqual(validate_ref("origin/master"), "origin/master")
        self.assertEqual(validate_ref("HEAD~2"), "HEAD~2")
        for bad in ("", "-rf", "a..b", "a;rm -rf /", "a b"):
            with self.assertRaises(GitError, msg=bad):
                validate_ref(bad)
        self.assertEqual(validate_paths(self.root, "README.md"), ["README.md"])
        self.assertEqual(validate_paths(self.root, ["sub/a.txt"]), ["sub/a.txt"])
        for bad in ("", "-x", "../outside.txt", os.path.join(self.root, "..", "escape.txt")):
            with self.assertRaises(GitError, msg=str(bad)):
                validate_paths(self.root, bad)
        with self.assertRaises(GitError):
            validate_paths(self.root, [])

    def test_status_and_summary(self) -> None:
        self.repo.write("staged.txt", "staged\n")
        git(self.root, "add", "staged.txt")
        self.repo.write("README.md", "hello\nchanged\n")
        self.repo.write("untracked.txt", "new\n")
        data = get_status(self.root)
        by_path = {e["path"]: e for e in data["entries"]}
        self.assertEqual(data["summary"]["total"], 3)
        self.assertEqual(data["summary"]["staged"], 1)
        self.assertEqual(data["summary"]["unstaged"], 1)
        self.assertEqual(data["summary"]["untracked"], 1)
        self.assertTrue(by_path["staged.txt"]["staged"])
        self.assertTrue(by_path["README.md"]["unstaged"])
        self.assertTrue(by_path["untracked.txt"]["untracked"])

    def test_overview_log_branches_and_contributors(self) -> None:
        overview = get_overview(self.root)
        self.assertEqual(overview["name"], os.path.basename(self.root))
        self.assertEqual(overview["branch"], "master")
        self.assertFalse(overview["dirty"])
        self.assertTrue(overview["short_head"])
        self.assertIn(self.root, overview["recent_repos"])

        log = get_log(self.root, limit=5)
        self.assertEqual(len(log["commits"]), 1)
        self.assertEqual(log["commits"][0]["subject"], "init: hello")
        self.assertIsNone(log["commits"][0]["pushed"])  # 无远端

        branches = get_branches(self.root)
        self.assertEqual(branches["current"], "master")
        self.assertEqual(len(branches["local"]), 1)
        self.assertTrue(branches["local"][0]["is_current"])

        contrib = get_contributors(self.root)
        self.assertEqual(contrib["contributors"][0]["author"], "Tester")
        self.assertEqual(contrib["contributors"][0]["commits"], 1)

    def test_diff_working_tree_and_untracked(self) -> None:
        self.repo.write("README.md", "hello\nchanged\n")
        data = get_diff(self.root, path="README.md")
        self.assertIn("+changed", data["diff"])
        self.assertIn("-world", data["diff"])
        self.assertFalse(data["empty"])

        self.repo.write("new.txt", "brand new\n")
        untracked = get_diff(self.root, path="new.txt")
        self.assertEqual(untracked["untracked_content"], "brand new\n")

    def test_commit_files_and_per_file_diff(self) -> None:
        head = get_log(self.root, limit=1)["commits"][0]["sha"]
        initial = get_commit_files(self.root, head)
        self.assertEqual(len(initial["files"]), 1)
        self.assertEqual(initial["files"][0]["kind"], "A")
        self.assertEqual(initial["files"][0]["path"], "README.md")

        self.repo.write("docs/next.txt", "next\n")
        git(self.root, "add", "docs/next.txt")
        git(self.root, "commit", "-m", "add docs")
        sha = get_log(self.root, limit=1)["commits"][0]["sha"]
        data = dispatch("commit_files", {"repo": self.root, "ref": sha})
        self.assertEqual([f["path"] for f in data["files"]], ["docs/next.txt"])
        diff = dispatch("diff", {"repo": self.root, "ref": sha, "path": "docs/next.txt"})
        self.assertIn("+next", diff["diff"])
        with self.assertRaises(GitError):
            get_commit_files(self.root, "--all")

    def test_actions_stage_unstage_commit_branch_checkout(self) -> None:
        self.repo.write("a.txt", "line1\n")
        stage = run_action(self.root, "stage", {"paths": ["a.txt"]})
        self.assertTrue(stage["success"], stage["stderr"])
        self.assertEqual(get_status(self.root)["summary"]["staged"], 1)

        unstage = run_action(self.root, "unstage", {"paths": ["a.txt"]})
        self.assertTrue(unstage["success"], unstage["stderr"])
        self.assertEqual(get_status(self.root)["summary"]["staged"], 0)

        run_action(self.root, "stage", {"paths": ["a.txt"]})
        commit = run_action(self.root, "commit", {"message": "add a.txt"})
        self.assertTrue(commit["success"], commit["stderr"])
        self.assertEqual(get_log(self.root, limit=1)["commits"][0]["subject"], "add a.txt")

        created = run_action(self.root, "branch", {"name": "feat/x"})
        self.assertTrue(created["success"], created["stderr"])
        self.assertIn("feat/x", [b["name"] for b in get_branches(self.root)["local"]])

        switched = run_action(self.root, "checkout", {"branch": "feat/x"})
        self.assertTrue(switched["success"], switched["stderr"])
        self.assertEqual(get_overview(self.root)["branch"], "feat/x")

        # 删掉刚建分支需先切回 master
        run_action(self.root, "checkout", {"branch": "master"})
        deleted = run_action(self.root, "delete_branch", {"name": "feat/x"})
        self.assertTrue(deleted["success"], deleted["stderr"])

    def test_actions_discard_and_stash(self) -> None:
        self.repo.write("README.md", "hello\ntemporary\n")
        stash = run_action(self.root, "stash", {"message": "wip"})
        self.assertTrue(stash["success"], stash["stderr"])
        self.assertEqual(len(dispatch("stashes", {"repo": self.root})["stashes"]), 1)
        popped = run_action(self.root, "stash_pop")
        self.assertTrue(popped["success"], popped["stderr"])
        self.assertIn("temporary", get_diff(self.root, path="README.md")["diff"])

        discard = run_action(self.root, "discard", {"paths": ["README.md"]})
        self.assertTrue(discard["success"], discard["stderr"])
        self.assertEqual(get_status(self.root)["summary"]["total"], 0)

    def test_disallowed_actions(self) -> None:
        with self.assertRaises(GitError):
            run_action(self.root, "reset_hard", {})
        with self.assertRaises(GitError):
            run_action(self.root, "tool", {"tool": "git-pull-force"})
        with self.assertRaises(GitError):
            run_action(self.root, "stage", {"paths": ["../outside.txt"]})
        with self.assertRaises(GitError):
            run_action(self.root, "commit", {"message": ""})
        self.assertEqual(dispatch("tools")["tools"][0]["name"], "duck-git-log-tui")


class TestGitWsgi(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = TempGitRepo()
        self.root = self.repo.root
        self.app = load_wsgi_app()

    def tearDown(self) -> None:
        self.repo.close()

    def _call(self, method: str, query: str = "", body: Optional[Dict[str, Any]] = None,
              addr: str = "127.0.0.1") -> Dict[str, Any]:
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": query,
            "wsgi.input": None,
            "REMOTE_ADDR": addr,
        }
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            environ["CONTENT_LENGTH"] = str(len(raw))
            from io import BytesIO
            environ["wsgi.input"] = BytesIO(raw)
        status, _, payload = run_wsgi(self.app, environ)
        self.assertEqual(status, 200)
        return json.loads(payload.decode("utf-8"))

    def test_get_overview_and_endpoints(self) -> None:
        res = self._call("GET", "endpoint=overview&repo=" + self.root.replace("\\", "%5C"))
        self.assertTrue(res["success"])
        self.assertEqual(res["data"]["branch"], "master")
        for endpoint in ("status", "log", "branches", "commit_files", "remotes", "tags", "stashes", "tools", "repos"):
            query = "endpoint=%s&repo=%s" % (endpoint, self.root.replace("\\", "%5C"))
            out = self._call("GET", query)
            self.assertTrue(out["success"], endpoint + ": " + str(out))

    def test_post_action(self) -> None:
        self.repo.write("hello.txt", "hi\n")
        res = self._call("POST", body={
            "endpoint": "action", "action": "stage", "repo": self.root, "paths": ["hello.txt"]
        })
        self.assertTrue(res["success"], str(res))
        self.assertTrue(res["data"]["success"])

    def test_localhost_only_and_validation(self) -> None:
        denied = self._call("GET", "endpoint=overview", addr="10.0.0.1")
        self.assertFalse(denied["success"])
        self.assertEqual(denied["code"], "403")
        bad = self._call("GET", "endpoint=unknown")
        self.assertFalse(bad["success"])
        bad_json = self._call("POST", body=None)
        self.assertFalse(bad_json["success"])  # 空体默认 endpoint=action -> 非法操作
        from io import BytesIO
        status, _, payload = run_wsgi(self.app, {
            "REQUEST_METHOD": "POST", "QUERY_STRING": "",
            "CONTENT_LENGTH": "5", "wsgi.input": BytesIO(b"hello"),
            "REMOTE_ADDR": "127.0.0.1",
        })
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(payload.decode("utf-8"))["success"])


class TestDuckGitCli(unittest.TestCase):
    def test_help_has_no_side_effects(self) -> None:
        proc = subprocess.run(
            [sys.executable, CLI_SCRIPT, "-h"],
            capture_output=True, encoding="utf-8", errors="replace", check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--web", proc.stdout)
        self.assertEqual(proc.stderr, "")

    def test_launcher_filter_and_web_entry(self) -> None:
        cli = load_cli_module()
        tools = cli.build_tools()
        names = [t.name for t in tools]
        self.assertIn("[web] Git 工作台", names)
        self.assertIn("[quit] 退出", names)
        app = cli.GitLauncherApp(tools)
        app.query = "web"
        self.assertEqual([e.name for e in app.visible_tools()], ["[web] Git 工作台"])
        app._launch()
        self.assertEqual(app.result, ["--web"])
        app.query = "zzz-not-found"
        self.assertEqual(app.visible_tools(), [])

    def test_web_port_inherits_duck_server(self) -> None:
        import inspect
        cli = load_cli_module()
        source = inspect.getsource(cli.cmd_web)
        self.assertIn("from duck_utils.server.duck_server import resolve_port", source)
        self.assertIn("resolve_port(args.port)", source)
        self.assertIn("duck-server.py", cli.SERVER_SCRIPT)


if __name__ == "__main__":
    unittest.main()
