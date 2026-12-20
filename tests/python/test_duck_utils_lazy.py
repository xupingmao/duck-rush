# -*- coding: utf-8 -*-
"""验证 duck_utils 顶层导出为惰性加载，import 时不拉起重型子模块。"""

import os
import subprocess
import sys
import unittest

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


class DuckUtilsLazyImportTest(unittest.TestCase):
    def test_import_does_not_load_heavy_modules(self) -> None:
        code = (
            "import sys, duck_utils; "
            "print([m in sys.modules for m in "
            "('duck_utils.sqlite_util', 'duck_utils.jsonl_util', 'duck_utils.duck_meta')])"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[False, False, False]", proc.stdout)

    def test_lazy_exports_still_work(self) -> None:
        import duck_utils

        self.assertTrue(hasattr(duck_utils, "SqliteTableManager"))
        self.assertTrue(hasattr(duck_utils, "JsonlStore"))
        self.assertTrue(hasattr(duck_utils, "InstallMeta"))
        self.assertIn("JsonlStore", dir(duck_utils))
        self.assertEqual(duck_utils.JsonlStore.__name__, "JsonlStore")
        with self.assertRaises(AttributeError):
            duck_utils.not_exists

    def test_from_import_compatibility(self) -> None:
        code = (
            "from duck_utils import SqliteTableManager, JsonlStore, InstallMeta; "
            "print(SqliteTableManager.__name__, JsonlStore.__name__, InstallMeta.__name__)"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("SqliteTableManager JsonlStore InstallMeta", proc.stdout)


if __name__ == "__main__":
    unittest.main()
