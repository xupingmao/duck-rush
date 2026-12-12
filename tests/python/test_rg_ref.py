# -*- coding: utf-8 -*-
"""rg-ref 单元测试。

直接运行: python tests/python/test_rg_ref.py
"""

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from types import ModuleType
from typing import List
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "code", "code-tools", "rg-ref.py")


def load_mod() -> ModuleType:
    """以 importlib 加载带连字符的脚本模块。"""
    spec = importlib.util.spec_from_file_location("rg_ref_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_cli(args: List[str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run([sys.executable, SCRIPT] + args, capture_output=True, text=True)


class TestPattern(unittest.TestCase):
    def test_default_call_pattern(self) -> None:
        m = load_mod()
        self.assertEqual(m.build_pattern("HandleRequest"), r"\bHandleRequest\b\s*\(")

    def test_escape_metachars(self) -> None:
        m = load_mod()
        self.assertEqual(m.build_pattern("foo.bar"), r"\bfoo\.bar\b\s*\(")

    def test_all_refs_pattern(self) -> None:
        m = load_mod()
        self.assertEqual(m.build_pattern("foo", all_refs=True), r"\bfoo\b")

    def test_exclude_def_go(self) -> None:
        m = load_mod()
        pattern = m.build_pattern("HandleRequest", "go", exclude_def=True)
        expected = (r"(?:\bfunc\b.+\bHandleRequest\b\s*\()(*SKIP)(*F)|"
                    r"\bHandleRequest\b\s*\(")
        self.assertEqual(pattern, expected)

    def test_exclude_def_python(self) -> None:
        m = load_mod()
        pattern = m.build_pattern("foo", "python", exclude_def=True)
        self.assertEqual(
            pattern,
            r"(?:\bdef\b\s+\bfoo\b\s*\()(*SKIP)(*F)|\bfoo\b\s*\(")

    def test_exclude_def_via_alias(self) -> None:
        m = load_mod()
        self.assertEqual(m.build_pattern("foo", "py", exclude_def=True),
                         m.build_pattern("foo", "python", exclude_def=True))

    def test_language_aliases(self) -> None:
        m = load_mod()
        self.assertEqual(m.resolve_lang("js"), "javascript")
        self.assertEqual(m.resolve_lang("golang"), "go")
        self.assertEqual(m.resolve_lang(None), "go")

    def test_resolve_rg_type(self) -> None:
        m = load_mod()
        self.assertEqual(m.resolve_rg_type("python"), "py")
        self.assertEqual(m.resolve_rg_type("py"), "py")
        self.assertEqual(m.resolve_rg_type("javascript"), "js")
        self.assertEqual(m.resolve_rg_type("ts"), "ts")
        self.assertEqual(m.resolve_rg_type("c"), "c")
        self.assertEqual(m.resolve_rg_type("cpp"), "cpp")
        self.assertEqual(m.resolve_rg_type("JAVA"), "java")
        self.assertIsNone(m.resolve_rg_type(None))

    def test_cfamily_keyword(self) -> None:
        m = load_mod()
        pattern = m.build_pattern("foo", "java", exclude_def=True)
        self.assertTrue(pattern.startswith(r"(?:\b(?:void|int|"))
        self.assertIn(r"\bfoo\b", pattern)


class TestFindRg(unittest.TestCase):
    def test_explicit_path(self) -> None:
        m = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "rg.exe" if os.name == "nt" else "rg")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("")
            self.assertEqual(m.find_rg(path), path)

    def test_explicit_not_found(self) -> None:
        m = load_mod()
        self.assertIsNone(m.find_rg(os.path.join("no", "such", "rg")))

    def test_environment_variable(self) -> None:
        m = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "rg.exe" if os.name == "nt" else "rg")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("")
            with mock.patch.dict(os.environ, {"RG": path}):
                self.assertEqual(m.find_rg(), path)


class TestBuildCommand(unittest.TestCase):
    def test_pcre_flag_only_when_requested(self) -> None:
        m = load_mod()
        opts = m.SearchOptions()
        with_pcre = m.build_command("rg", "pat", ["src"], opts, pcre=True)
        without = m.build_command("rg", "pat", ["src"], opts)
        self.assertIn("--pcre2", with_pcre)
        self.assertNotIn("--pcre2", without)

    def test_pattern_after_minus_e(self) -> None:
        m = load_mod()
        opts = m.SearchOptions(after=2, before=3, globs=["*.go"])
        cmd = m.build_command("rg", r"\bfoo\b\s*\(", ["src"], opts)
        self.assertEqual(cmd[cmd.index("-e") + 1], r"\bfoo\b\s*\(")
        self.assertEqual(cmd[cmd.index("--after-context") + 1], "2")
        self.assertEqual(cmd[cmd.index("--before-context") + 1], "3")
        self.assertEqual(cmd[-2:], ["--", "src"])

    def test_rg_type_flag(self) -> None:
        m = load_mod()
        opts = m.SearchOptions(rg_type="py")
        cmd = m.build_command("rg", "pat", ["src"], opts)
        self.assertEqual(cmd[cmd.index("--type") + 1], "py")
        plain = m.build_command("rg", "pat", ["src"], m.SearchOptions())
        self.assertNotIn("--type", plain)

    def test_verbose_preview_truncates_paths(self) -> None:
        m = load_mod()
        cmd = ["rg", "-e", "pat", "--"] + ["f%d" % i for i in range(20)]
        preview = m.format_command_preview(cmd)
        self.assertIn("(+15 files)", preview)
        self.assertNotIn("f19", preview)


class TestMinifiedFilter(unittest.TestCase):
    def test_name_and_content(self) -> None:
        m = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            name_min = os.path.join(tmp, "jquery.min.js")
            long_line = os.path.join(tmp, "bundle.js")
            normal = os.path.join(tmp, "main.js")
            with open(name_min, "w", encoding="utf-8") as fp:
                fp.write("function foo() {}\n")
            with open(long_line, "w", encoding="utf-8") as fp:
                fp.write("var x = '" + "x" * (m.MINIFIED_LINE_LEN + 1) + "';\n")
            with open(normal, "w", encoding="utf-8") as fp:
                fp.write("function foo() {\n  return 1;\n}\n")
            self.assertTrue(m.is_minified(name_min))
            self.assertTrue(m.is_minified(long_line))
            self.assertFalse(m.is_minified(normal))

    def test_python_long_line_not_minified(self) -> None:
        m = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "data.py")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("BLOB = '" + "x" * (m.MINIFIED_LINE_LEN + 1) + "'\n")
            self.assertFalse(m.is_minified(path))


class TestCli(unittest.TestCase):
    def test_help_has_no_side_effect(self) -> None:
        proc = run_cli(["--help"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn("搜索函数引用", proc.stdout)
        self.assertIn("-A", proc.stdout)
        self.assertIn("--exclude-def", proc.stdout)

    def test_unknown_language(self) -> None:
        proc = run_cli(["foo", "--lang", "brainfuck"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("不支持的语言", proc.stderr)

    def test_all_and_exclude_def_are_exclusive(self) -> None:
        proc = run_cli(["foo", "--all", "--exclude-def"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("不能同时使用", proc.stderr)


class TestRealRg(unittest.TestCase):
    def setUp(self) -> None:
        self.rg = load_mod().find_rg()
        if self.rg is None:
            self.skipTest("本机未找到 rg")

    def write_sample(self, tmp: str) -> str:
        path = os.path.join(tmp, "main.go")
        with open(path, "w", encoding="utf-8") as fp:
            fp.write(
                "package main\n\n"
                "func helper() {}\n\n"
                "func main() {\n"
                "    helper()\n"
                "    go helper()\n"
                "}\n")
        return path

    def test_default_finds_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_sample(tmp)
            proc = run_cli(["helper", path, "--rg", self.rg])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("helper()", proc.stdout)
            self.assertIn("go helper()", proc.stdout)

    def test_exclude_def_removes_definition(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_sample(tmp)
            proc = run_cli(["helper", path, "--rg", self.rg, "--exclude-def"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("go helper()", proc.stdout)
            self.assertNotIn("func helper()", proc.stdout)

    def test_all_finds_assignment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "main.go")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("package main\nvar handler = helper\n")
            proc = run_cli(["helper", path, "--rg", self.rg, "--all"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("var handler = helper", proc.stdout)

    def test_lang_filters_other_file_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            py = os.path.join(tmp, "main.py")
            js = os.path.join(tmp, "main.js")
            with open(py, "w", encoding="utf-8") as fp:
                fp.write("result = resolve('x')\n")
            with open(js, "w", encoding="utf-8") as fp:
                fp.write("const p = path.resolve(__dirname);\n")
            proc = run_cli(["resolve", tmp, "--rg", self.rg, "--lang", "python"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("main.py", proc.stdout)
            self.assertNotIn("main.js", proc.stdout)


if __name__ == "__main__":
    unittest.main()
