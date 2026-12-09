# -*- coding:utf-8 -*-
"""duck-open 的单元测试(仅依赖标准库)。

运行: python tests/python/test_duck_open.py
"""
import importlib.util
import io
import os
import unittest
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
HERE = os.path.join(PROJECT_ROOT, "duck_rush", "os")
SCRIPT = os.path.join(HERE, "duck-open.py")


def load_mod():
    """以 importlib 加载带连字符的脚本模块。"""
    spec = importlib.util.spec_from_file_location("duck_open_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mod = load_mod()


class TestReadTargets(unittest.TestCase):

    def test_ignore_blank_and_comment_lines(self):
        stream = io.StringIO("  a.txt  \n\n# comment\nb.txt\n")
        self.assertEqual(mod.read_targets(stream, 5), ["a.txt", "b.txt"])

    def test_stop_at_max(self):
        stream = io.StringIO("a.txt\nb.txt\nc.txt\n")
        self.assertEqual(mod.read_targets(stream, 2), ["a.txt", "b.txt"])

    def test_keep_spaces_inside_target(self):
        stream = io.StringIO('  "C:/my files/a.txt"  \n')
        self.assertEqual(mod.read_targets(stream, 1), ['"C:/my files/a.txt"'])


class TestMain(unittest.TestCase):

    def run_main(self, argv, stdin_text):
        with mock.patch.object(mod.sys, "argv", ["duck-open"] + argv), \
             mock.patch.object(mod.sys, "stdin", io.StringIO(stdin_text)), \
             mock.patch.object(mod, "open_file", return_value=True) as opener:
            try:
                mod.main()
            except SystemExit as e:
                code = e.code
            else:
                self.fail("main() 未以 SystemExit 结束")
        return code, opener

    def test_pipe_default_max_one(self):
        code, opener = self.run_main([], "a.txt\nb.txt\n")
        self.assertEqual(code, 0)
        opener.assert_called_once_with("a.txt")

    def test_pipe_respects_max_targets(self):
        code, opener = self.run_main(["-n", "2"], "a.txt\nb.txt\nc.txt\n")
        self.assertEqual(code, 0)
        self.assertEqual(opener.call_args_list, [mock.call("a.txt"), mock.call("b.txt")])

    def test_explicit_target_ignores_stdin(self):
        code, opener = self.run_main(["c.txt"], "a.txt\nb.txt\n")
        self.assertEqual(code, 0)
        opener.assert_called_once_with("c.txt")

    def test_empty_stdin_is_error(self):
        code, opener = self.run_main([], "\n# only comment\n")
        self.assertEqual(code, 2)
        opener.assert_not_called()


if __name__ == "__main__":
    unittest.main()
