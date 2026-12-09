# -*- coding: utf-8 -*-
"""duck-tree 树形符号单元测试（仅依赖标准库）。

直接运行: python tests/python/test_duck_tree.py
"""

import importlib.util
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from typing import Any

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
HERE = os.path.join(PROJECT_ROOT, "duck_rush", "fs")
SCRIPT = os.path.join(HERE, "duck-tree.py")


def load_mod() -> Any:
    """以 importlib 加载带连字符的 CLI 脚本。"""
    spec = importlib.util.spec_from_file_location("duck_tree_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mod = load_mod()


class DuckTreeSymbolsTest(unittest.TestCase):
    def test_connectors_match_tree_command(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            subdir = os.path.join(root, "dir")
            os.mkdir(subdir)
            with open(os.path.join(subdir, "nested.txt"), "w"):
                pass
            with open(os.path.join(root, "file.txt"), "w"):
                pass

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mod.main([root, "--no-color"])
            output = buf.getvalue()

        self.assertEqual(rc, 0)
        self.assertIn("├── dir/", output)
        self.assertIn("│   └── nested.txt", output)
        self.assertIn("└── file.txt", output)
        self.assertNotIn("|--", output)
        self.assertNotIn("`--", output)


if __name__ == "__main__":
    unittest.main()
