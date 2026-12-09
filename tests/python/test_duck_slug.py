# -*- coding: utf-8 -*-
"""duck-slug 命令的端到端测试: 只读预览、确认执行与超长截断。"""
import os
import subprocess
import sys
import tempfile
import unittest
from typing import Optional

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
HERE = os.path.join(PROJECT_ROOT, "duck_rush", "fs")
SCRIPT = os.path.join(HERE, "duck-slug.py")
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))


class DuckSlugCLITest(unittest.TestCase):

    def run_cli(
        self,
        *args: str,
        cwd: str,
        input_text: Optional[str] = None,
        input_bytes: Optional[bytes] = None,
    ) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        # 直接运行脚本时从源码目录导入 duck_utils, 不依赖是否已安装
        env["PYTHONPATH"] = REPO_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        if input_bytes is not None:
            return subprocess.run(
                [sys.executable, SCRIPT, *args],
                cwd=cwd,
                env=env,
                capture_output=True,
                input=input_bytes,
            )
        return subprocess.run(
            [sys.executable, SCRIPT, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            input=input_text,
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

    def test_text_option_outputs_slug_only(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            proc = self.run_cli("-t", "中文 标题!!", cwd=tmpdir)
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.strip(), "zhongwen_biaoti")
            self.assertNotIn("预览", proc.stdout)
            self.assertEqual(os.listdir(tmpdir), [])

    def test_text_option_multiple_with_options(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            proc = self.run_cli(
                "-t", "Hello 世界", "-t", "中文 标题",
                "--keep-case", "--pinyin-sep", "_", cwd=tmpdir,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.splitlines(),
                             ["Hello_shi_jie", "zhong_wen_biao_ti"])

    def test_text_stdin(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            proc = self.run_cli(
                "-T", input_text="中文 标题\nHello 世界\n\n!!!\n", cwd=tmpdir,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.splitlines(),
                             ["zhongwen_biaoti", "hello_shijie"])

    def test_text_stdin_gbk_bytes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            proc = self.run_cli(
                "-T", input_bytes="中文 标题\n".encode("gbk"), cwd=tmpdir,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.decode("utf-8").strip(), "zhongwen_biaoti")

    def test_text_mode_rejects_path(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            proc = self.run_cli("-t", "abc", tmpdir, cwd=tmpdir)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("文本模式", proc.stderr)

    def test_text_mode_does_not_rename_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old_path = os.path.join(tmpdir, "中文 文件!!.txt")
            with open(old_path, "w", encoding="utf-8"):
                pass
            proc = self.run_cli("-t", "中文 文件!!.txt", cwd=tmpdir)
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.strip(), "zhongwen_wenjian_txt")
            self.assertEqual(os.listdir(tmpdir), ["中文 文件!!.txt"])

    def test_text_truncation_and_skip(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            proc = self.run_cli("-t", "abcdefgh", "--max-length", "5", cwd=tmpdir)
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.strip(), "abcde")
            self.assertIn("已截断", proc.stderr)

            proc = self.run_cli(
                "-t", "abcdefgh", "--max-length", "5", "--long", "skip", cwd=tmpdir,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.strip(), "")
            self.assertIn("跳过超长文本", proc.stderr)

    def test_help_mentions_text_mode(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            proc = self.run_cli("-h", cwd=tmpdir)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("文本模式", proc.stdout)
            self.assertIn("duck-slug -t", proc.stdout)


if __name__ == "__main__":
    unittest.main()
