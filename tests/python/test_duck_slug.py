# -*- coding: utf-8 -*-
"""duck-slug 命令的端到端测试: 只读预览、确认执行与超长截断。"""
import os
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
HERE = os.path.join(PROJECT_ROOT, "duck_rush", "fs")
SCRIPT = os.path.join(HERE, "duck-slug.py")
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))


class DuckSlugCLITest(unittest.TestCase):

    def run_cli(self, *args: str, cwd: str) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        # 直接运行脚本时从源码目录导入 duck_utils, 不依赖是否已安装
        env["PYTHONPATH"] = REPO_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [sys.executable, SCRIPT, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )

    def test_help_has_no_side_effect(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old_path = os.path.join(tmpdir, "中文 文件!!.txt")
            with open(old_path, "w", encoding="utf-8"):
                pass
            proc = self.run_cli("-h", cwd=tmpdir)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("只读预览", proc.stdout)
            self.assertTrue(os.path.exists(old_path))

    def test_dry_run_does_not_rename(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old_path = os.path.join(tmpdir, "中文 文件!!.txt")
            with open(old_path, "w", encoding="utf-8"):
                pass
            proc = self.run_cli("-n", tmpdir, cwd=tmpdir)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("zhongwen_wenjian.txt", proc.stdout)
            self.assertIn("dry-run", proc.stdout)
            self.assertTrue(os.path.exists(old_path))
            self.assertEqual(os.listdir(tmpdir), ["中文 文件!!.txt"])

    def test_apply_with_yes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old_path = os.path.join(tmpdir, "中文 文件!!.txt")
            with open(old_path, "w", encoding="utf-8"):
                pass
            proc = self.run_cli(tmpdir, "-y", cwd=tmpdir)
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(os.listdir(tmpdir), ["zhongwen_wenjian.txt"])

    def test_long_name_ask_skips_when_non_interactive(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old_path = os.path.join(tmpdir, "中" * 90 + ".txt")
            with open(old_path, "w", encoding="utf-8"):
                pass
            proc = self.run_cli(tmpdir, "-y", cwd=tmpdir)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("已跳过 1 个超长文件名", proc.stdout)
            self.assertEqual(os.listdir(tmpdir), ["中" * 90 + ".txt"])

    def test_long_name_truncate(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old_path = os.path.join(tmpdir, "中" * 90 + ".txt")
            with open(old_path, "w", encoding="utf-8"):
                pass
            preview = self.run_cli("-n", tmpdir, cwd=tmpdir)
            self.assertIn("超过 255", preview.stdout)

            proc = self.run_cli(tmpdir, "-y", "--long", "truncate", cwd=tmpdir)
            self.assertEqual(proc.returncode, 0)
            names = os.listdir(tmpdir)
            self.assertEqual(len(names), 1)
            self.assertLessEqual(len(names[0]), 255)
            self.assertTrue(names[0].endswith(".txt"))


if __name__ == "__main__":
    unittest.main()
