#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""duck add 对 .sh/.command/.bat/.cmd 脚本的注册、移除与启动器生成测试。

运行: python tests/python/test_duck_add_scripts.py
"""
import argparse
import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import duck_rush.duck as duck_mod  # noqa: E402
import install as install_mod  # noqa: E402


class FakeMeta:
    """记录 duck.json 写操作的假元数据对象。"""

    def __init__(self) -> None:
        self.external_src_dirs: list = []
        self.external_tools: list = []
        self.saved = 0

    def add_external_src_dir(self, d: str) -> bool:
        d = os.path.abspath(d)
        if d in self.external_src_dirs:
            return False
        self.external_src_dirs.append(d)
        return True

    def add_external_tool(self, p: str) -> bool:
        p = os.path.abspath(p)
        if p in self.external_tools:
            return False
        self.external_tools.append(p)
        return True

    def remove_external_src_dir(self, d: str) -> bool:
        d = os.path.abspath(d)
        if d not in self.external_src_dirs:
            return False
        self.external_src_dirs.remove(d)
        return True

    def remove_external_tool(self, p: str) -> bool:
        if p not in self.external_tools:
            return False
        self.external_tools.remove(p)
        return True

    def save(self) -> None:
        self.saved += 1


class DuckAddScriptTest(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.home = os.path.join(self.root, "home")
        self.src_dir = os.path.join(self.root, "src")
        os.makedirs(self.home)
        os.makedirs(self.src_dir)
        self.bat = os.path.join(self.src_dir, "my-tool.bat")
        self.sh = os.path.join(self.src_dir, "my-sh.sh")
        self.command = os.path.join(self.src_dir, "my-mac.command")
        with open(self.bat, "w") as fp:
            fp.write("@echo off\necho hi\n")
        with open(self.sh, "w") as fp:
            fp.write("#!/bin/bash\necho hi\n")
        with open(self.command, "w") as fp:
            fp.write("#!/bin/bash\necho hi\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _add(self, paths, platform="nt"):
        """在隔离的 HOME/元数据、无副作用的子进程调用下执行 duck add。"""
        meta = FakeMeta()
        with patch.object(duck_mod.InstallMeta, "load", return_value=meta), \
                patch.object(duck_mod, "get_duck_rush_home", return_value=self.home), \
                patch.object(duck_mod.os, "name", platform), \
                patch.object(duck_mod.subprocess, "run") as run, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            run.return_value.returncode = 0
            # 全部脚本被跳过时函数以退出码 1 结束, 属于预期行为
            try:
                duck_mod.add_tool_func(argparse.Namespace(args=list(paths)))
            except SystemExit:
                pass
        return meta, run

    def test_add_bat_and_sh_register_original_paths_without_copy(self) -> None:
        meta, run = self._add([self.bat, self.sh])
        ext_dir = os.path.join(self.home, "external-tools")
        # 不再复制脚本, 也不再登记 external-tools 源码目录
        self.assertEqual(meta.external_src_dirs, [])
        self.assertEqual(
            sorted(os.path.abspath(p) for p in meta.external_tools),
            sorted([os.path.abspath(self.bat), os.path.abspath(self.sh)]),
        )
        self.assertFalse(os.path.exists(os.path.join(ext_dir, "my-tool.bat")))
        self.assertFalse(os.path.exists(os.path.join(ext_dir, "my-sh.sh")))
        # 仅安装这两个命令的包装脚本
        cmdline = run.call_args[0][0]
        self.assertIn("install.py", cmdline[1])
        self.assertIn("my-tool", cmdline)
        self.assertIn("my-sh", cmdline)

    def test_add_command_script_registered_as_shell(self) -> None:
        meta, run = self._add([self.command])
        self.assertIn(os.path.abspath(self.command), meta.external_tools)
        self.assertIn("my-mac", run.call_args[0][0])

    def test_add_bat_skipped_on_unix(self) -> None:
        meta, run = self._add([self.bat], platform="posix")
        self.assertEqual(meta.external_tools, [])
        run.assert_not_called()

    def test_rm_removes_registration_for_no_copy_script(self) -> None:
        meta = FakeMeta()
        meta.external_tools.append(self.bat)
        with patch.object(duck_mod.InstallMeta, "load", return_value=meta), \
                patch.object(duck_mod, "get_duck_rush_home", return_value=self.home), \
                patch.object(duck_mod, "_run_full_install") as reinstall, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            duck_mod.rm_tool_func(argparse.Namespace(args=["my-tool"]))
        self.assertEqual(meta.external_tools, [])
        reinstall.assert_called_once()

    def test_rm_removes_legacy_bat_copy(self) -> None:
        ext_dir = os.path.join(self.home, "external-tools")
        os.makedirs(ext_dir)
        copied = os.path.join(ext_dir, "my-tool.bat")
        with open(copied, "w") as fp:
            fp.write("@echo off\n")
        meta = FakeMeta()
        meta.external_src_dirs.append(ext_dir)
        with patch.object(duck_mod.InstallMeta, "load", return_value=meta), \
                patch.object(duck_mod, "get_duck_rush_home", return_value=self.home), \
                patch.object(duck_mod, "_run_full_install") as reinstall, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            duck_mod.rm_tool_func(argparse.Namespace(args=["my-tool"]))
        self.assertFalse(os.path.exists(copied))
        self.assertNotIn(ext_dir, meta.external_src_dirs)
        reinstall.assert_called_once()

    def test_desc_help_runs_bat_via_cmd(self) -> None:
        with patch.object(duck_mod.os, "name", "nt"), \
                patch.object(duck_mod.subprocess, "run") as run:
            run.return_value.stdout = b"Usage: my-tool\n"
            desc = duck_mod.get_desc_by_help(duck_mod.DuckCommand(self.bat))
        self.assertEqual(desc, "Usage: my-tool")
        cmdline = run.call_args[0][0]
        self.assertEqual(cmdline[0].lower(), "cmd")
        self.assertEqual(cmdline[1].lower(), "/c")


class WindowsWrapperTest(unittest.TestCase):

    def test_build_windows_start_code(self) -> None:
        fpath = r"C:\tools\my-tool.bat"
        escaped = fpath.replace("\\", "\\\\")
        bat = install_mod.build_windows_start_code(fpath, ".bat", "python.exe")
        sh = install_mod.build_windows_start_code(fpath, ".sh", "python.exe")
        command = install_mod.build_windows_start_code(fpath, ".command", "python.exe")
        py = install_mod.build_windows_start_code(fpath, ".py", "python.exe")
        self.assertIn('call "%s" %%*' % escaped, bat)
        self.assertIn('bash "%s" %%*' % escaped, sh)
        self.assertIn('bash "%s" %%*' % escaped, command)
        self.assertIn('"python.exe" "%s" %%*' % escaped, py)
        self.assertIn("set \"PYTHONPATH=%s;%%PYTHONPATH%%\"" % PROJECT_ROOT, py)
        self.assertEqual(install_mod.build_windows_start_code(fpath, ".md", "python.exe"), "")

    def test_build_unix_start_code_sets_pythonpath(self) -> None:
        code = install_mod.build_unix_start_code("tool.py", ".py", "python3")
        self.assertIn("export PYTHONPATH=", code)
        self.assertIn(PROJECT_ROOT, code)
        self.assertIn("python3", code)
        self.assertIn("bash 'tool.command'", install_mod.build_unix_start_code(
            "tool.command", ".command", "python3"))
        self.assertEqual(install_mod.build_unix_start_code("tool.bat", ".bat", "python3"), "")
        self.assertEqual(install_mod.build_unix_start_code("tool.md", ".md", "python3"), "")

    def test_create_file_generates_bat_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src_dir = os.path.join(td, "src")
            bin_dir = os.path.join(td, "bin")
            os.makedirs(src_dir)
            os.makedirs(bin_dir)
            src = os.path.join(src_dir, "my-tool.cmd")
            with open(src, "w") as fp:
                fp.write("@echo off\necho hi\n")
            installer = install_mod.WindowsInstaller(bin_dir, "python.exe")
            installer.create_file(src)
            wrapper = os.path.join(bin_dir, "my-tool.bat")
            self.assertTrue(os.path.isfile(wrapper))
            with open(wrapper, newline="") as fp:
                content = fp.read()
            self.assertIn("call ", content)
            self.assertIn("my-tool.cmd", content)


if __name__ == "__main__":
    unittest.main()
