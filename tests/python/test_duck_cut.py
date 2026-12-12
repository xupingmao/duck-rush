# -*- coding: utf-8 -*-
"""duck-cut 单元测试。

直接运行:  python tests/python/test_duck_cut.py

内部函数通过 importlib 直接加载模块测试;
CLI 行为通过子进程运行 duck-cut.py 做端到端验证(含管道用法)。
"""

import importlib.util
import os
import subprocess
import sys
import unittest
from typing import Any

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "text", "duck-cut.py")


def load_mod() -> Any:
    """以 importlib 加载带连字符的脚本模块。"""
    spec = importlib.util.spec_from_file_location("duck_cut_test", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(args: list, stdin_text: bytes = b"") -> bytes:
    """运行 CLI 并返回 stdout 原始字节(便于校验 UTF-8 输出)。"""
    proc = subprocess.run(
        [sys.executable, SCRIPT] + args,
        input=stdin_text, capture_output=True)
    if proc.returncode != 0:
        raise AssertionError("CLI 失败(%s): %s" % (
            proc.returncode, proc.stderr.decode("utf-8", errors="replace")))
    return proc.stdout


class TestInternal(unittest.TestCase):
    """直接测试核心函数。"""

    def setUp(self) -> None:
        self.m = load_mod()

    def test_split_fields_default_whitespace(self) -> None:
        # 默认按任意空白切分: 连续空格压缩, 首尾空白丢弃
        self.assertEqual(self.m.split_fields("  a  b\tc ", None), ["a", "b", "c"])

    def test_split_fields_with_delimiter(self) -> None:
        self.assertEqual(self.m.split_fields("a,b,,c", ","), ["a", "b", "", "c"])

    def test_split_fields_empty_line(self) -> None:
        self.assertEqual(self.m.split_fields("", None), [])
        self.assertEqual(self.m.split_fields("", ","), [""])

    def test_render_line_basic(self) -> None:
        self.assertEqual(self.m.render_line(["a", "b", "c"], "{f1},{f2}"), "a,b")

    def test_render_line_reverse_and_repeat(self) -> None:
        self.assertEqual(self.m.render_line(["a", "b"], "{f2}->{f1}={f1}"), "b->a=a")

    def test_render_line_literal_text(self) -> None:
        self.assertEqual(self.m.render_line(["foo"], "key={f1};"), "key=foo;")

    def test_render_line_out_of_range(self) -> None:
        # 越界字段输出空串
        self.assertEqual(self.m.render_line(["a"], "{f1},{f3}"), "a,")
        self.assertEqual(self.m.render_line([], "{f1}"), "")

    def test_render_line_leave_unknown_placeholder(self) -> None:
        # 非 {fN} 形式的占位符按字面保留
        self.assertEqual(self.m.render_line(["a"], "{x}-{f1}"), "{x}-a")

    def test_transform_line(self) -> None:
        self.assertEqual(self.m.transform_line("  a   b  ", "{f2}|{f1}", None), "b|a")


class TestCLI(unittest.TestCase):
    """端到端验证命令行行为。"""

    def test_default_first_field(self) -> None:
        out = run([], "a b c\nx y z\n".encode("utf-8"))
        self.assertEqual(out, "a\nx\n".encode("utf-8"))

    def test_template_two_fields(self) -> None:
        out = run(["{f1},{f2}"], "alice 30\nBob 25\n".encode("utf-8"))
        self.assertEqual(out, "alice,30\nBob,25\n".encode("utf-8"))

    def test_pipeline_style(self) -> None:
        # cat a.txt | duck-cut "{f1},{f2}" 的核心行为
        out = run(["{f1},{f2}"], "foo\tbar\nbaz  qux\n".encode("utf-8"))
        self.assertEqual(out, "foo,bar\nbaz,qux\n".encode("utf-8"))

    def test_delimiter_comma(self) -> None:
        out = run(["-d", ",", "{f2}-{f1}"], "a,b,c\n1,2,3\n".encode("utf-8"))
        self.assertEqual(out, "b-a\n2-1\n".encode("utf-8"))

    def test_delimiter_long_option(self) -> None:
        out = run(["--delimiter", "|", "{f3}"], "a|b|c\nx|y|z\n".encode("utf-8"))
        self.assertEqual(out, "c\nz\n".encode("utf-8"))

    def test_out_of_range_field(self) -> None:
        out = run(["{f1},{f3}"], "only-one\n".encode("utf-8"))
        self.assertEqual(out, "only-one,\n".encode("utf-8"))

    def test_empty_line_passthrough(self) -> None:
        out = run(["{f1}"], "\n\n".encode("utf-8"))
        self.assertEqual(out, "\n\n".encode("utf-8"))

    def test_utf8_output(self) -> None:
        out = run(["{f2},{f1}"], "张三 北京\n李四 上海\n".encode("utf-8"))
        self.assertEqual(out.decode("utf-8"), "北京,张三\n上海,李四\n")

    def test_gbk_input(self) -> None:
        data = "张三 北京\n".encode("gbk")
        out = run(["-E", "gbk", "{f1}"], data)
        self.assertEqual(out.decode("utf-8"), "张三\n")

    def test_help_no_side_effect(self) -> None:
        # -h 与 --help 必须打印用法后以 0 退出, 且不读取 stdin
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                proc = subprocess.run([sys.executable, SCRIPT, flag],
                                      capture_output=True, timeout=10)
                self.assertEqual(proc.returncode, 0)
                self.assertIn(b"usage:", proc.stdout.lower())
                self.assertIn(b"{fN}", proc.stdout)
                self.assertEqual(proc.stderr, b"")


if __name__ == "__main__":
    unittest.main(verbosity=2)
