# -*- coding: utf-8 -*-
"""duck-count-lines 单元测试。

直接运行:  python tests/python/test_duck_count_lines.py
"""

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "code", "code-tools", "duck-count-lines.py")

spec = importlib.util.spec_from_file_location("duck_count_lines_test", SCRIPT)
assert spec is not None and spec.loader is not None
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def run_cli(args):
    """运行 CLI, 返回 (returncode, stdout, stderr)。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, SCRIPT] + args,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    return (proc.returncode,
            proc.stdout.decode("utf-8", errors="replace"),
            proc.stderr.decode("utf-8", errors="replace"))


class TestCountLinesHidden(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = self.tmpdir.name
        self._write("a.py", "x = 1\n")
        self._write("sub/c.py", "y = 2\n")
        self._write(".hidden.py", "z = 3\n")
        self._write(".hidden_dir/b.py", "w = 4\n")

    def tearDown(self):
        self.tmpdir.cleanup()

    def _write(self, relpath, content):
        fpath = os.path.join(self.root, relpath)
        os.makedirs(os.path.dirname(fpath), exist_ok=True)
        with open(fpath, "w", encoding="utf-8") as fp:
            fp.write(content)

    def test_is_hidden(self):
        self.assertTrue(mod.is_hidden(".hidden.py"))
        self.assertTrue(mod.is_hidden(os.path.join(self.root, ".hidden_dir")))
        self.assertFalse(mod.is_hidden(os.path.join(self.root, "a.py")))
        self.assertFalse(mod.is_hidden(os.path.join(self.root, "sub")))

    def test_default_skips_hidden_files_and_dirs(self):
        counter = mod.CodeCounter([self.root])
        counter.count()
        self.assertEqual(counter.files_dict.get("Python"), 2)
        self.assertEqual(counter.code_lines_dict.get("Python"), 2)

    def test_include_hidden_counts_all(self):
        counter = mod.CodeCounter([self.root], include_hidden=True)
        counter.count()
        self.assertEqual(counter.files_dict.get("Python"), 4)
        self.assertEqual(counter.code_lines_dict.get("Python"), 4)

    def test_explicit_hidden_root_is_counted(self):
        counter = mod.CodeCounter([os.path.join(self.root, ".hidden_dir")])
        counter.count()
        self.assertEqual(counter.files_dict.get("Python"), 1)
        self.assertEqual(counter.code_lines_dict.get("Python"), 1)

    def _sum_values(self, out):
        for line in out.splitlines():
            if line.startswith("SUM"):
                return [int(x) for x in line.split()[1:]]
        self.fail("未找到 SUM 行: " + out)

    def test_cli_default_skips_hidden(self):
        code, out, err = run_cli([self.root])
        self.assertEqual(code, 0, err)
        # SUM: files, blank, comment, code
        self.assertEqual(self._sum_values(out), [2, 2, 0, 2])

    def test_cli_include_hidden_flags(self):
        for flag in ("-H", "--include-hidden", "--hidden"):
            with self.subTest(flag=flag):
                code, out, err = run_cli([self.root, flag])
                self.assertEqual(code, 0, err)
                self.assertEqual(self._sum_values(out), [4, 4, 0, 4])

    def test_help_has_no_side_effects(self):
        code, out, err = run_cli(["-h"])
        self.assertEqual(code, 0, err)
        self.assertIn("--include-hidden", out)


if __name__ == "__main__":
    unittest.main()
