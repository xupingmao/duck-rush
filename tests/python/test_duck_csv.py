# -*- coding: utf-8 -*-
"""duck-csv 共享数据层、WSGI 接口与 CLI 契约测试。

直接运行: python tests/python/test_duck_csv.py
"""

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, Optional

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import csv_util as cu
from duck_utils.server.wsgi_util import run_wsgi

WSGI_CSV_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "csv_api.py")
CLI_CSV_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "document", "duck-csv.py")
WEB_PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "csv.html")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/csv_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_csv_api_under_test", WSGI_CSV_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CsvUtilTest(unittest.TestCase):
    """共享数据层测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "data.csv")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write(self, text: str, name: str = "data.csv", encoding: str = "utf-8") -> str:
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as fp:
            fp.write(text.encode(encoding))
        return path

    def test_detect_encoding_and_delimiter(self) -> None:
        self.assertEqual(cu.detect_encoding("姓名,年龄\n张三,28\n".encode("utf-8-sig")), "utf-8-sig")
        self.assertEqual(cu.detect_encoding("姓名,年龄\n张三,28\n".encode("gb18030")), "gb18030")
        with self.assertRaises(cu.CsvError):
            cu.detect_encoding(b"\xff\xfe\x00\x81")
        self.assertEqual(cu.detect_delimiter("a,b,c\n1,2,3\n"), ",")
        self.assertEqual(cu.detect_delimiter("a;b;c\n1;2;3\n"), ";")
        self.assertEqual(cu.detect_delimiter("a\tb\tc\n1\t2\t3\n"), "\t")
        self.assertEqual(cu.detect_delimiter("single\nvalue\n"), ",")
        self.assertEqual(cu.normalize_delimiter("tab"), "\t")
        self.assertEqual(cu.normalize_encoding("utf8"), "utf-8")

    def test_read_and_normalize_width(self) -> None:
        path = self._write("姓名,年龄,城市\n张三,28\n李四,30,上海,额外\n")
        table = cu.read_csv(path)
        self.assertEqual(table.headers, ["姓名", "年龄", "城市"])
        self.assertEqual(table.rows, [["张三", "28", ""], ["李四", "30", "上海"]])
        self.assertEqual(table.encoding, "utf-8-sig")
        self.assertEqual(table.delimiter, ",")

        no_header = cu.read_csv(path, has_header=False)
        self.assertEqual(no_header.headers, ["列1", "列2", "列3", "列4"])
        self.assertEqual(len(no_header.rows), 3)

        paged = cu.read_csv(path, limit=1, offset=0)
        self.assertEqual(paged.rows, [["张三", "28", ""]])
        self.assertTrue(paged.truncated)
        paged2 = cu.read_csv(path, limit=1, offset=1)
        self.assertEqual(paged2.rows, [["李四", "30", "上海"]])
        self.assertFalse(paged2.truncated)

    def test_gb18030_and_semicolon(self) -> None:
        path = self._write("姓名;年龄\n张三;28\n", encoding="gb18030")
        table = cu.read_csv(path)
        self.assertEqual(table.encoding, "gb18030")
        self.assertEqual(table.delimiter, ";")
        self.assertEqual(table.headers, ["姓名", "年龄"])
        self.assertEqual(table.rows[0], ["张三", "28"])

    def test_table_edits(self) -> None:
        table = cu.read_csv(self._write("姓名,年龄\n张三,28\n李四,30\n"))
        self.assertEqual(table.set_cell(1, "姓名", "张三丰"), "张三")
        table.insert_row(None, ["王五", "35"])
        table.insert_row(2, ["赵六", "26"])
        self.assertEqual([r[0] for r in table.rows], ["张三丰", "赵六", "李四", "王五"])
        table.delete_row(2)
        self.assertEqual([r[0] for r in table.rows], ["张三丰", "李四", "王五"])

        table.insert_col("城市", None, ["北京", "上海", "广州"])
        self.assertEqual(table.headers, ["姓名", "年龄", "城市"])
        self.assertEqual([r[2] for r in table.rows], ["北京", "上海", "广州"])
        self.assertEqual(table.rename_col("城市", "所在地"), "城市")
        self.assertEqual(table.delete_col(3), "所在地")
        self.assertEqual(table.headers, ["姓名", "年龄"])

        with self.assertRaises(cu.CsvError):
            table.set_cell(99, 1, "x")
        with self.assertRaises(cu.CsvError):
            table.insert_col("姓名")

    def test_write_and_conflict_detection(self) -> None:
        info = cu.write_csv(self.path, ["姓名", "年龄"], [["张三", "28"]])
        self.assertEqual(info["row_count"], 1)
        self.assertEqual(info["col_count"], 2)
        old_mtime = info["mtime"]
        with self.assertRaises(cu.CsvError):
            cu.write_csv(self.path, ["姓名"], [["x"]], expected_mtime=old_mtime - 10)
        info2 = cu.write_csv(self.path, ["姓名"], [["李四"]], expected_mtime=old_mtime)
        self.assertEqual(info2["size"] > 0, True)

        bad = os.path.join(self.tmp.name, "evil.py")
        with self.assertRaises(cu.CsvError):
            cu.write_csv(bad, ["a"], [["b"]])
        self.assertFalse(os.path.exists(bad))

    def test_browse_dir(self) -> None:
        cu.write_csv(self.path, ["a"], [["1"]])
        os.makedirs(os.path.join(self.tmp.name, "sub"))
        self._write("x,y\n1,2\n", "other.tsv")
        self._write("secret", "ignore.txt")
        result = cu.browse_dir(self.tmp.name)
        names = [e["name"] for e in result["entries"]]
        self.assertEqual(names[0], "sub")
        self.assertIn("data.csv", names)
        self.assertIn("other.tsv", names)
        self.assertNotIn("ignore.txt", names)

    def test_make_dir(self) -> None:
        created = cu.make_dir(self.tmp.name, "新建目录")
        self.assertEqual(created["name"], "新建目录")
        self.assertTrue(os.path.isdir(created["path"]))
        self.assertEqual(cu.browse_dir(self.tmp.name)["entries"][0]["name"], "新建目录")
        with self.assertRaises(cu.CsvError):
            cu.make_dir(self.tmp.name, "新建目录")
        for bad in ("", "..", "a/b", ".hidden"):
            with self.assertRaises(cu.CsvError):
                cu.make_dir(self.tmp.name, bad)


class CsvWsgiTest(unittest.TestCase):
    """WSGI 接口测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "data.csv")
        cu.write_csv(self.path, ["姓名", "年龄"], [["张三", "28"]])
        self.module = load_wsgi_app()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def request(self, method: str, query: str = "", body: Optional[Dict[str, Any]] = None,
                remote: str = "127.0.0.1") -> Dict[str, Any]:
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw)),
            "REMOTE_ADDR": remote,
            "wsgi.input": io.BytesIO(raw),
        }
        status, _headers, output = run_wsgi(self.module.app, environ)
        return {"status": status, "payload": json.loads(output.decode("utf-8"))}

    def test_get_defaults_read_and_browse(self) -> None:
        defaults = self.request("GET")["payload"]["data"]["defaults"]
        self.assertIn("utf-8", defaults["encodings"])
        self.assertEqual(defaults["max_file_bytes"], cu.MAX_FILE_BYTES)

        from urllib.parse import quote
        data = self.request("GET", "path=" + quote(self.path, safe=""))["payload"]["data"]
        self.assertEqual(data["headers"], ["姓名", "年龄"])
        self.assertEqual(data["rows"], [["张三", "28"]])
        self.assertIn("defaults", data)

        browse = self.request("GET", "browse=" + quote(self.tmp.name, safe=""))["payload"]["data"]
        self.assertEqual(browse["dir"], self.tmp.name)
        self.assertEqual([e["name"] for e in browse["entries"]], ["data.csv"])

    def test_save_with_conflict_check(self) -> None:
        from urllib.parse import quote
        read = self.request("GET", "path=" + quote(self.path, safe=""))["payload"]["data"]
        saved = self.request("POST", body={
            "action": "save", "path": self.path,
            "headers": ["姓名", "年龄", "城市"],
            "rows": [["张三", "28", "北京"], ["李四", "30", "上海"]],
            "encoding": "utf-8", "delimiter": ",", "has_header": True,
            "expected_mtime": read["mtime"],
        })
        self.assertTrue(saved["payload"]["success"], saved["payload"])
        self.assertEqual(saved["payload"]["data"]["row_count"], 2)
        again = cu.read_csv(self.path)
        self.assertEqual(again.headers, ["姓名", "年龄", "城市"])
        self.assertEqual(len(again.rows), 2)

        conflict = self.request("POST", body={
            "action": "save", "path": self.path,
            "headers": ["x"], "rows": [["y"]],
            "expected_mtime": read["mtime"],
        })
        self.assertFalse(conflict["payload"]["success"])
        self.assertIn("已被其他程序修改", conflict["payload"]["message"])

    def test_reject_remote_invalid_path_and_oversize(self) -> None:
        from urllib.parse import quote
        self.assertEqual(self.request("GET", remote="192.168.1.10")["payload"]["message"], "仅允许本机访问")
        bad = self.request("GET", "path=" + quote(os.path.join(self.tmp.name, "secret.py"), safe=""))
        self.assertFalse(bad["payload"]["success"])
        self.assertIn(".csv", bad["payload"]["message"])
        unknown = self.request("POST", body={"action": "unknown"})
        self.assertFalse(unknown["payload"]["success"])

    def test_mkdir_api(self) -> None:
        created = self.request("POST", body={
            "action": "mkdir", "path": self.tmp.name, "name": "reports",
        })
        self.assertTrue(created["payload"]["success"], created["payload"])
        self.assertTrue(os.path.isdir(os.path.join(self.tmp.name, "reports")))
        denied = self.request("POST", body={
            "action": "mkdir", "path": self.tmp.name, "name": "x",
        }, remote="192.168.1.10")
        self.assertEqual(denied["payload"]["message"], "仅允许本机访问")
        invalid = self.request("POST", body={
            "action": "mkdir", "path": self.tmp.name, "name": "../escape",
        })
        self.assertFalse(invalid["payload"]["success"])

        raw = json.dumps({"action": "save", "padding": "x" * (2 * 1024 * 1024)}).encode("utf-8")
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": "POST", "QUERY_STRING": "",
            "CONTENT_LENGTH": str(self.module.MAX_REQUEST_BYTES + 1),
            "REMOTE_ADDR": "127.0.0.1", "wsgi.input": io.BytesIO(raw),
        }
        status, _headers, output = run_wsgi(self.module.app, environ)
        self.assertEqual(status, 413)
        self.assertIn("请求体过大", json.loads(output.decode("utf-8"))["message"])


class CsvCliTest(unittest.TestCase):
    """CLI 契约与 Web 数据共享测试。"""

    def _cli_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        return env

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, CLI_CSV_PATH] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=self._cli_env(), check=False,
        )

    def test_help_has_no_side_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "new.csv")
            proc = self._run_cli("-h")
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            self.assertIn("duck-csv", proc.stdout.decode("utf-8", "replace"))
            self.assertFalse(os.path.exists(target))

    def test_cli_crud_and_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "data.csv")
            created = self._run_cli("create", path, "--headers", "姓名,年龄",
                                    "--rows", "张三,28", "--rows", "李四,30")
            self.assertEqual(created.returncode, 0, created.stderr.decode("utf-8", "replace"))

            viewed = self._run_cli("view", path)
            self.assertEqual(viewed.returncode, 0)
            out = viewed.stdout.decode("utf-8", "replace")
            self.assertIn("张三", out)
            self.assertIn("年龄", out)

            as_json = self._run_cli("view", path, "--json")
            payload = json.loads(as_json.stdout.decode("utf-8"))
            self.assertEqual(payload["headers"], ["姓名", "年龄"])
            self.assertEqual(payload["rows"], [["张三", "28"], ["李四", "30"]])

            as_md = self._run_cli("view", path, "--format", "md")
            self.assertIn("| 姓名 | 年龄 |", as_md.stdout.decode("utf-8", "replace"))

            info = self._run_cli("info", path)
            self.assertIn("数据行数: 2", info.stdout.decode("utf-8", "replace"))

            self.assertEqual(self._run_cli("set", path, "1", "姓名", "张三丰").returncode, 0)
            self.assertEqual(self._run_cli("insert-row", path, "--values", "王五,35").returncode, 0)
            self.assertEqual(self._run_cli("insert-col", path, "城市", "--values", "北京,上海,广州").returncode, 0)
            self.assertEqual(self._run_cli("rename-col", path, "城市", "所在地").returncode, 0)
            self.assertEqual(self._run_cli("delete-col", path, "所在地").returncode, 0)
            self.assertEqual(self._run_cli("delete-row", path, "3").returncode, 0)

            final = cu.read_csv(path)
            self.assertEqual(final.headers, ["姓名", "年龄"])
            self.assertEqual(final.rows, [["张三丰", "28"], ["李四", "30"]])

    def test_cli_and_wsgi_share_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "shared.csv")
            created = self._run_cli("create", path, "--headers", "name,score", "--rows", "Alice,90")
            self.assertEqual(created.returncode, 0, created.stderr.decode("utf-8", "replace"))

            from urllib.parse import quote
            module = load_wsgi_app()
            environ: Dict[str, Any] = {
                "REQUEST_METHOD": "GET", "QUERY_STRING": "path=" + quote(path, safe=""),
                "CONTENT_LENGTH": "0", "REMOTE_ADDR": "127.0.0.1",
                "wsgi.input": io.BytesIO(b""),
            }
            _status, _headers, output = run_wsgi(module.app, environ)
            data = json.loads(output.decode("utf-8"))["data"]
            self.assertEqual(data["rows"], [["Alice", "90"]])

            body = json.dumps({
                "action": "save", "path": path,
                "headers": ["name", "score"], "rows": [["Alice", "90"], ["Bob", "85"]],
                "encoding": "utf-8", "delimiter": ",", "has_header": True,
                "expected_mtime": data["mtime"],
            }).encode("utf-8")
            environ.update({
                "REQUEST_METHOD": "POST", "QUERY_STRING": "",
                "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body),
            })
            _status, _headers, output = run_wsgi(module.app, environ)
            self.assertTrue(json.loads(output.decode("utf-8"))["success"])

            viewed = self._run_cli("view", path, "--json")
            self.assertEqual(len(json.loads(viewed.stdout.decode("utf-8"))["rows"]), 2)

    def test_web_page_uses_wsgi(self) -> None:
        with open(WEB_PAGE_PATH, "r", encoding="utf-8") as fp:
            html = fp.read()
        self.assertIn("cgi-api.js", html)
        self.assertIn("js/csv.js", html)
        self.assertIn("css/csv.css", html)
        index_cfg = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "index.config.js")
        with open(index_cfg, "r", encoding="utf-8") as fp:
            self.assertIn("pages/csv.html", fp.read())


if __name__ == "__main__":
    unittest.main()
