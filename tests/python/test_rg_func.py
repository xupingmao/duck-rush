# -*- coding: utf-8 -*-
"""rg-func 单元测试。

直接运行: python tests/python/test_rg_func.py
"""

import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from types import ModuleType
from typing import List, Optional
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "code", "code-tools", "rg-func.py")


def load_mod() -> ModuleType:
    """以 importlib 加载带连字符的脚本模块。"""
    spec = importlib.util.spec_from_file_location("rg_func_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_cli(args: List[str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run([sys.executable, SCRIPT] + args, capture_output=True, text=True)


class TestPattern(unittest.TestCase):
    def test_build_pattern_default_go(self) -> None:
        m = load_mod()
        self.assertEqual(m.build_pattern("HandleRequest"), r"\bfunc\b.+\bHandleRequest\b")

    def test_escape_metachars(self) -> None:
        m = load_mod()
        self.assertEqual(m.build_pattern("foo.bar"), r"\bfunc\b.+\bfoo\.bar\b")

    def test_language_gap(self) -> None:
        m = load_mod()
        self.assertEqual(m.build_pattern("foo", "python"), r"\bdef\b\s+\bfoo\b")
        self.assertEqual(m.build_pattern("foo", "javascript"), r"\bfunction\b.+\bfoo\b")
        self.assertEqual(m.build_pattern("foo", "rust"), r"\bfn\b\s+\bfoo\b")

    def test_language_aliases(self) -> None:
        m = load_mod()
        self.assertEqual(m.resolve_lang("py"), "python")
        self.assertEqual(m.resolve_lang("JS"), "javascript")
        self.assertEqual(m.resolve_lang("golang"), "go")
        self.assertEqual(m.resolve_lang(None), "go")
        self.assertEqual(m.build_pattern("foo", "py"), m.build_pattern("foo", "python"))

    def test_cfamily_keyword(self) -> None:
        m = load_mod()
        pattern = m.build_pattern("foo", "java")
        self.assertTrue(pattern.startswith(r"\b(?:void|int|"))
        self.assertIn(r"\bfoo\b", pattern)

    def test_build_pattern_list_all(self) -> None:
        m = load_mod()
        self.assertEqual(m.build_pattern(None, list_all=True), r"\bfunc\b.+\b\w+\b")
        self.assertEqual(m.build_pattern(None, "python", list_all=True), r"\bdef\b\s+\b\w+\b")
        self.assertEqual(m.build_pattern(None, "rust", list_all=True), r"\bfn\b\s+\b\w+\b")

    def test_list_all_ignores_func_name(self) -> None:
        m = load_mod()
        self.assertEqual(m.build_pattern("anything", list_all=True),
                         m.build_pattern(None, list_all=True))


class TestFindRg(unittest.TestCase):
    def test_explicit_path(self) -> None:
        m = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "rg.exe" if os.name == "nt" else "rg")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("")
            os.chmod(path, 0o755)
            self.assertEqual(m.find_rg(path), path)
            self.assertIsNone(m.find_rg(os.path.join(tmp, "missing-rg")))

    def test_env_var(self) -> None:
        m = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "rg.exe" if os.name == "nt" else "rg")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("")
            os.chmod(path, 0o755)
            with mock.patch.dict(os.environ, {"RG": path, "DUCK_RG": ""}):
                self.assertEqual(m.find_rg(), path)


class TestBuildCommand(unittest.TestCase):
    def test_basic_args(self) -> None:
        m = load_mod()
        opts = m.SearchOptions(after=5, before=2)
        cmd = m.build_command("/bin/rg", r"func.+\bFoo\b", ["src", "."], opts)
        self.assertEqual(cmd, [
            "/bin/rg", "--color=never", "--line-number",
            "--after-context", "5", "--before-context", "2",
            "-e", r"func.+\bFoo\b", "--", "src", ".",
        ])

    def test_command_preview_truncates_paths(self) -> None:
        m = load_mod()
        cmd = ["rg", "-e", "PATTERN", "--"] + ["f%d" % i for i in range(20)]
        preview = m.format_command_preview(cmd)
        self.assertIn("f0", preview)
        self.assertIn("(+15 files)", preview)
        self.assertNotIn("f19", preview)

    def test_all_options(self) -> None:
        m = load_mod()
        opts = m.SearchOptions(
            after=1, before=0, ignore_case=True, line_number=False,
            hidden=True, no_ignore=True, files_with_matches=True,
            with_filename=True, color=True, globs=["*.go", "!vendor/**"],
        )
        cmd = m.build_command("rg", "PATTERN", ["-"], opts)
        self.assertEqual(cmd, [
            "rg", "--color=always", "--ignore-case", "--hidden", "--no-ignore",
            "--files-with-matches", "--with-filename",
            "--after-context", "1", "--before-context", "0",
            "--glob", "*.go", "--glob", "!vendor/**", "-e", "PATTERN", "--", "-",
        ])


class TestMinified(unittest.TestCase):
    def test_name_and_content(self) -> None:
        m = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            name_min = os.path.join(tmp, "jquery.min.js")
            long_line = os.path.join(tmp, "bundle.js")
            normal = os.path.join(tmp, "main.js")
            long_source = os.path.join(tmp, "embed.py")
            with open(name_min, "w", encoding="utf-8") as fp:
                fp.write("function test() {}\n")
            with open(long_line, "w", encoding="utf-8") as fp:
                fp.write("function test(a){" + "x" * (m.MINIFIED_LINE_LEN + 1) + "}\n")
            with open(normal, "w", encoding="utf-8") as fp:
                fp.write("function test() {\n  pass\n}\n")
            with open(long_source, "w", encoding="utf-8") as fp:
                fp.write("DATA = '''" + "x" * (m.MINIFIED_LINE_LEN + 1) + "'''\n")
            self.assertTrue(m.is_minified(name_min))
            self.assertTrue(m.is_minified(long_line))
            self.assertFalse(m.is_minified(normal))
            self.assertFalse(m.is_minified(long_source))

    def test_filter_minified_files(self) -> None:
        m = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            minified = os.path.join(tmp, "a.min.js")
            normal = os.path.join(tmp, "b.js")
            for path in (minified, normal):
                with open(path, "w", encoding="utf-8") as fp:
                    fp.write("function test() {}\n")
            with mock.patch.object(m, "list_search_files", return_value=[minified, normal]):
                kept, dropped = m.filter_minified_files("rg", ["."], m.SearchOptions())
        self.assertEqual(kept, [normal])
        self.assertEqual(dropped, [minified])


class TestMain(unittest.TestCase):
    def test_context_args_and_exit_code(self) -> None:
        m = load_mod()
        proc: subprocess.CompletedProcess[List[str]] = subprocess.CompletedProcess(args=["rg"], returncode=1)
        with mock.patch.object(m, "find_rg", return_value="/fake/rg"), \
                mock.patch.object(m.subprocess, "run", return_value=proc) as run_mock:
            code = m.main(["Foo", "src", "-A", "7", "-B", "3", "-C", "9", "--no-line-number"])
        self.assertEqual(code, 1)
        cmd = run_mock.call_args.args[0]
        self.assertIn("--after-context", cmd)
        self.assertEqual(cmd[cmd.index("--after-context") + 1], "7")
        self.assertEqual(cmd[cmd.index("--before-context") + 1], "3")
        self.assertNotIn("--line-number", cmd)
        self.assertEqual(cmd[-2:], ["--", "src"])
        self.assertEqual(cmd[cmd.index("-e") + 1], r"\bfunc\b.+\bFoo\b")

    def test_context_flag_applies_to_both(self) -> None:
        m = load_mod()
        proc: subprocess.CompletedProcess[List[str]] = subprocess.CompletedProcess(args=["rg"], returncode=0)
        with mock.patch.object(m, "find_rg", return_value="/fake/rg"), \
                mock.patch.object(m.subprocess, "run", return_value=proc) as run_mock:
            code = m.main(["Foo", "-C", "4"])
        self.assertEqual(code, 0)
        cmd = run_mock.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--after-context") + 1], "4")
        self.assertEqual(cmd[cmd.index("--before-context") + 1], "4")
        self.assertEqual(cmd[-1], ".")

    def test_options_and_paths_intermixed(self) -> None:
        m = load_mod()
        proc: subprocess.CompletedProcess[List[str]] = subprocess.CompletedProcess(args=["rg"], returncode=0)
        with mock.patch.object(m, "find_rg", return_value="/fake/rg"), \
                mock.patch.object(m.subprocess, "run", return_value=proc) as run_mock:
            code = m.main(["Foo", "--lang", "python", "src", "-C", "2"])
        self.assertEqual(code, 0)
        cmd = run_mock.call_args.args[0]
        self.assertEqual(cmd[-1], "src")
        self.assertEqual(cmd[cmd.index("-e") + 1], r"\bdef\b\s+\bFoo\b")

    def test_lang_option_changes_pattern(self) -> None:
        m = load_mod()
        proc: subprocess.CompletedProcess[List[str]] = subprocess.CompletedProcess(args=["rg"], returncode=0)
        with mock.patch.object(m, "find_rg", return_value="/fake/rg"), \
                mock.patch.object(m.subprocess, "run", return_value=proc) as run_mock:
            code = m.main(["Foo", "--lang", "py"])
        self.assertEqual(code, 0)
        cmd = run_mock.call_args.args[0]
        self.assertEqual(cmd[cmd.index("-e") + 1], r"\bdef\b\s+\bFoo\b")

    def test_list_all_uses_wildcard_pattern_and_path(self) -> None:
        m = load_mod()
        proc: subprocess.CompletedProcess[List[str]] = subprocess.CompletedProcess(args=["rg"], returncode=0)
        with mock.patch.object(m, "find_rg", return_value="/fake/rg"), \
                mock.patch.object(m.subprocess, "run", return_value=proc) as run_mock:
            code = m.main(["--all", "--lang", "python", "src"])
        self.assertEqual(code, 0)
        cmd = run_mock.call_args.args[0]
        self.assertEqual(cmd[cmd.index("-e") + 1], r"\bdef\b\s+\b\w+\b")
        self.assertEqual(cmd[-1], "src")

    def test_missing_func_name_without_all_rejected(self) -> None:
        m = load_mod()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as ctx:
                m.main(["--lang", "python"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("func_name", stderr.getvalue())

    def test_unsupported_lang(self) -> None:
        m = load_mod()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as ctx:
                m.main(["Foo", "--lang", "brainfuck"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("不支持的语言", stderr.getvalue())

    def test_all_minified_returns_one(self) -> None:
        m = load_mod()
        with mock.patch.object(m, "find_rg", return_value="/fake/rg"), \
                mock.patch.object(m, "list_search_files", return_value=["a.min.js"]), \
                mock.patch.object(m.subprocess, "run") as run_mock:
            code = m.main(["Foo", "."])
        self.assertEqual(code, 1)
        run_mock.assert_not_called()

    def test_negative_context_rejected(self) -> None:
        m = load_mod()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as ctx:
                m.main(["Foo", "-A", "-1"])
        self.assertEqual(ctx.exception.code, 2)

    def test_missing_rg(self) -> None:
        m = load_mod()
        stderr = io.StringIO()
        with mock.patch.object(m, "find_rg", return_value=None), \
                contextlib.redirect_stderr(stderr):
            code = m.main(["Foo"])
        self.assertEqual(code, 2)
        self.assertIn("未找到 rg", stderr.getvalue())


class TestCLI(unittest.TestCase):
    def test_help_has_no_side_effect(self) -> None:
        proc = run_cli(["--help"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn("\\b{func_name}\\b", proc.stdout)
        self.assertIn("--lang", proc.stdout)
        self.assertIn("python", proc.stdout)
        self.assertIn("-A", proc.stdout)
        self.assertIn("-B", proc.stdout)
        self.assertIn("--all", proc.stdout)
        self.assertIn("--include-minified", proc.stdout)
        self.assertEqual(proc.stderr, "")

    def test_real_rg_end_to_end(self) -> None:
        m = load_mod()
        rg: Optional[str] = m.find_rg()
        if rg is None:
            self.skipTest("本机未找到 rg")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "main.go")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write(
                    "package main\n"
                    "// before line\n"
                    "func HandleRequest(x int) int {\n"
                    "    return x\n"
                    "}\n"
                    "// after line\n"
                    "func Other() {}\n")
            proc = run_cli(["HandleRequest", path, "--rg", rg, "-A", "1", "-B", "1"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("func HandleRequest", proc.stdout)
            self.assertIn("before line", proc.stdout)
            self.assertIn("return x", proc.stdout)
            self.assertNotIn("func Other", proc.stdout)

            miss = run_cli(["NotFound", path, "--rg", rg])
            self.assertEqual(miss.returncode, 1, miss.stderr)

    def test_real_rg_python_lang(self) -> None:
        m = load_mod()
        rg: Optional[str] = m.find_rg()
        if rg is None:
            self.skipTest("本机未找到 rg")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.py")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write(
                    "def helper():\n"
                    "    pass\n"
                    "\n"
                    "async def handle_request(req):\n"
                    "    return helper()\n")
            proc = run_cli(["handle_request", path, "--rg", rg, "--lang", "python"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("async def handle_request", proc.stdout)
            self.assertNotIn("def helper", proc.stdout)

    def test_real_rg_list_all(self) -> None:
        m = load_mod()
        rg: Optional[str] = m.find_rg()
        if rg is None:
            self.skipTest("本机未找到 rg")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "main.go")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write(
                    "package main\n"
                    "func HandleRequest(x int) int {\n"
                    "    return x\n"
                    "}\n"
                    "func (s *Server) Serve() {}\n"
                    "func helper() {}\n")
            proc = run_cli(["--all", path, "--rg", rg])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("func HandleRequest", proc.stdout)
            self.assertIn("func (s *Server) Serve", proc.stdout)
            self.assertIn("func helper", proc.stdout)

            miss = run_cli(["--all", tmp, "--rg", rg, "--lang", "python"])
            self.assertEqual(miss.returncode, 1, miss.stderr)

    def test_real_rg_skips_minified(self) -> None:
        m = load_mod()
        rg: Optional[str] = m.find_rg()
        if rg is None:
            self.skipTest("本机未找到 rg")
        with tempfile.TemporaryDirectory() as tmp:
            normal = os.path.join(tmp, "main.js")
            name_min = os.path.join(tmp, "vendor.min.js")
            long_line = os.path.join(tmp, "bundle.js")
            with open(normal, "w", encoding="utf-8") as fp:
                fp.write("function test(name, fn) {\n  return name;\n}\n")
            with open(name_min, "w", encoding="utf-8") as fp:
                fp.write("!function(a){function test(b){return b}}(this);\n")
            with open(long_line, "w", encoding="utf-8") as fp:
                fp.write("!function(a){function test(b){" + "x" * (m.MINIFIED_LINE_LEN + 1) + "}}\n")

            proc = run_cli(["test", tmp, "--rg", rg, "--lang", "javascript"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("main.js", proc.stdout)
            self.assertNotIn("vendor.min.js", proc.stdout)
            self.assertNotIn("bundle.js", proc.stdout)

            included = run_cli(["test", tmp, "--rg", rg, "--lang", "javascript", "--include-minified"])
            self.assertEqual(included.returncode, 0, included.stderr)
            self.assertIn("vendor.min.js", included.stdout)


if __name__ == "__main__":
    unittest.main()
