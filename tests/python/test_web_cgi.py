# -*- coding: utf-8 -*-
"""脚本 CGI 契约测试：/api/wsgi/<name>.py、run_shell、统一响应结构与 HTTP 端到端。

直接运行: python tests/python/test_web_cgi.py
"""

import base64
import http.client
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from typing import Any, Dict
from urllib.parse import urlencode

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
WEB_TOOLS_DIR = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")
if WEB_TOOLS_DIR not in sys.path:
    sys.path.insert(0, WEB_TOOLS_DIR)

from duck_utils.server import cgi_util
from duck_utils.server import command_cgi_util as ccu
from duck_utils.server import duck_server as ds


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def encode_command(command: str) -> str:
    return base64.b64encode(command.encode("utf-8")).decode("ascii")


def run_shell_cgi(query: str, remote: str = "127.0.0.1",
                  timeout: str = "") -> Any:
    """以 CGI 环境变量启动 run_shell 脚本，返回 completed process。"""
    import subprocess
    env = dict(os.environ)
    env.update({
        "GATEWAY_INTERFACE": "CGI/1.1",
        "REQUEST_METHOD": "GET",
        "SCRIPT_NAME": "/api/run_shell",
        "PATH_INFO": "/api/run_shell",
        "QUERY_STRING": query,
        "CONTENT_LENGTH": "0",
        "REMOTE_ADDR": remote,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONPATH": PROJECT_ROOT + os.pathsep + WEB_TOOLS_DIR + os.pathsep
                      + env.get("PYTHONPATH", ""),
    })
    if timeout:
        env[ccu.TIMEOUT_ENV_VAR] = timeout
    script = os.path.join(WEB_TOOLS_DIR, "wsgi", "run_shell.py")
    return subprocess.run(
        [sys.executable, script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=WEB_TOOLS_DIR,
        env=env,
        timeout=30,
    )


def run_script(script: str, query: str = "", method: str = "GET",
               body: bytes = b"", content_type: str = "") -> Any:
    """直接以 CGI 环境变量执行 wsgi 下的脚本。"""
    import subprocess
    env = dict(os.environ)
    env.update({
        "GATEWAY_INTERFACE": "CGI/1.1",
        "REQUEST_METHOD": method,
        "SCRIPT_NAME": "/api/wsgi/" + script,
        "PATH_INFO": "/api/wsgi/" + script,
        "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(body)),
        "CONTENT_TYPE": content_type,
        "REMOTE_ADDR": "127.0.0.1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONPATH": PROJECT_ROOT + os.pathsep + WEB_TOOLS_DIR + os.pathsep
                      + env.get("PYTHONPATH", ""),
    })
    path = os.path.join(WEB_TOOLS_DIR, "wsgi", script)
    return subprocess.run(
        [sys.executable, path],
        input=body,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=WEB_TOOLS_DIR,
        env=env,
        timeout=30,
    )


def decode_cgi_json(raw: bytes) -> Dict[str, Any]:
    status, headers, body = cgi_util.parse_cgi_output(raw)
    assert status == 200, (status, body)
    assert "application/json" in headers.get("Content-Type", ""), headers
    return json.loads(body.decode("utf-8"))


class CgiProtocolTest(unittest.TestCase):
    def test_parse_query_keeps_first_value_and_blanks(self) -> None:
        self.assertEqual(
            cgi_util.parse_query("a=1&a=2&b=&c"),
            {"a": "1", "b": "", "c": ""},
        )

    def test_response_json_text_and_error(self) -> None:
        res = cgi_util.CgiResponse(("127.0.0.1", 1234))
        res.send_json({"code": 0})
        status, headers, body = res.to_output()
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(json.loads(body.decode("utf-8")), {"code": 0})
        self.assertEqual(headers["Content-Length"], str(len(body)))

        res = cgi_util.CgiResponse(("127.0.0.1", 1234))
        res.send_error(403, "仅允许本机访问")
        status, _headers, body = res.to_output()
        self.assertEqual(status, 403)
        self.assertEqual(body.decode("utf-8"), "仅允许本机访问")

    def test_script_name_mapping(self) -> None:
        """前端 path -> 脚本名的映射规则与磁盘脚本一致。"""
        cases = {
            "/api/md/browse": "md_browse.py",
            "/api/md/save": "md_save.py",
            "/api/scripts/files": "scripts_files.py",
            "/api/scripts/rename": "scripts_rename.py",
        }
        for path, expected in cases.items():
            name = path.replace("/api/", "", 1).replace("/", "_") + ".py"
            self.assertEqual(name, expected)
            self.assertTrue(os.path.isfile(os.path.join(WEB_TOOLS_DIR, "wsgi", name)))


class ApiResultTest(unittest.TestCase):
    def test_ok_structure(self) -> None:
        result = cgi_util.ApiResult.ok(data={"a": 1})
        self.assertEqual(result.to_dict(), {
            "success": True, "code": "200", "data": {"a": 1}, "message": "ok",
        })

    def test_error_structure(self) -> None:
        result = cgi_util.ApiResult.error("出错了", code="504")
        self.assertEqual(result.to_dict(), {
            "success": False, "code": "504", "data": None, "message": "出错了",
        })

    def test_normalize_result_legacy_dict(self) -> None:
        ok = cgi_util.normalize_result({"code": 0, "message": "ok", "data": {"x": 1}})
        self.assertTrue(ok.success)
        self.assertEqual(ok.code, "200")
        self.assertEqual(ok.data, {"x": 1})
        failed = cgi_util.normalize_result({"code": 7, "message": "boom", "data": None})
        self.assertFalse(failed.success)
        self.assertEqual(failed.code, "7")
        self.assertEqual(failed.message, "boom")


class CommandCgiUnitTest(unittest.TestCase):
    def test_decode_command_standard_and_urlsafe(self) -> None:
        raw = 'echo "中文"'
        encoded = encode_command(raw)
        self.assertEqual(ccu.decode_command(encoded), raw)
        urlsafe = base64.urlsafe_b64encode(b"echo hi").decode("ascii")
        self.assertEqual(ccu.decode_command(urlsafe), "echo hi")

    def test_decode_command_invalid(self) -> None:
        with self.assertRaises(ValueError):
            ccu.decode_command("")
        with self.assertRaises(ValueError):
            ccu.decode_command("!!!!not-base64!!!!")

    def test_build_api_result_success_error_timeout(self) -> None:
        ok = ccu.build_api_result(ccu.CommandOutcome(b'{"x":1}', b"", 0, False))
        self.assertTrue(ok.success)
        self.assertEqual(ok.data, {"x": 1})
        timed = ccu.build_api_result(ccu.CommandOutcome(b"", b"", -9, True))
        self.assertFalse(timed.success)
        self.assertEqual(timed.code, "504")


class ScriptCgiProcessTest(unittest.TestCase):
    def test_md_browse_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, "doc.md"), "w", encoding="utf-8") as fp:
                fp.write("# doc\n")
            query = urlencode({"dir": tmpdir.replace("\\", "\\\\")})
            proc = run_script("md_browse.py", query=query)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = decode_cgi_json(proc.stdout)
            self.assertTrue(payload["success"])
            names = [entry["name"] for entry in payload["data"]["entries"]]
            self.assertIn("doc.md", names)

    def test_md_browse_defaults_to_cwd(self) -> None:
        # 未传 dir 时默认打开当前工作目录（run_script 以 WEB_TOOLS_DIR 为 cwd）。
        proc = run_script("md_browse.py", query="")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = decode_cgi_json(proc.stdout)
        self.assertTrue(payload["success"])
        self.assertEqual(
            os.path.abspath(payload["data"]["dir"]),
            os.path.abspath(WEB_TOOLS_DIR),
        )

    def test_md_save_and_file_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = os.path.join(tmpdir, "note.md").replace("\\", "\\\\")
            body = json.dumps({"path": target, "content": "# hi\n", "encoding": "utf-8"}).encode()
            proc = run_script("md_save.py", method="POST", body=body,
                              content_type="application/json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = decode_cgi_json(proc.stdout)
            self.assertTrue(payload["success"], payload)

            query = urlencode({"path": target})
            proc = run_script("md_file.py", query=query)
            payload = decode_cgi_json(proc.stdout)
            self.assertTrue(payload["success"])
            self.assertEqual(payload["data"]["content"], "# hi\n")

    def test_run_shell_json_and_failure(self) -> None:
        proc = run_shell_cgi("command=" + encode_command('echo {"ok":123}'))
        payload = decode_cgi_json(proc.stdout)
        self.assertEqual(payload, {
            "success": True, "code": "200", "data": {"ok": 123}, "message": "ok",
        })

        proc = run_shell_cgi("command=" + encode_command("exit 7"))
        payload = decode_cgi_json(proc.stdout)
        self.assertFalse(payload["success"])
        self.assertEqual(payload["code"], "7")

    def test_run_shell_local_only_and_timeout(self) -> None:
        proc = run_shell_cgi("command=" + encode_command("echo hi"), remote="8.8.8.8")
        self.assertEqual(decode_cgi_json(proc.stdout)["code"], "403")

        script = '"%s" -c "import time; time.sleep(10)"' % sys.executable.replace("\\", "/")
        proc = run_shell_cgi("command=" + encode_command(script), timeout="1")
        self.assertEqual(decode_cgi_json(proc.stdout)["code"], "504")


class HttpCgiIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.port = free_port()
        self.server = ds.DuckServer(
            host="127.0.0.1", port=self.port, directory=WEB_TOOLS_DIR,
            handler_class=ds.WebToolsRequestHandler,
        )
        self.server.start_in_thread()
        for _ in range(100):
            if self.server.is_running:
                break
            time.sleep(0.01)

    def tearDown(self) -> None:
        self.server.stop()

    def request(self, path: str, method: str = "GET", body: bytes = b"",
                content_type: str = "") -> Any:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            headers = {}
            if content_type:
                headers["Content-Type"] = content_type
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def call(self, script: str, query: str = "") -> Any:
        path = "/api/wsgi/" + script
        if query:
            path += "?" + query
        status, headers, body = self.request(path)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
        return json.loads(body.decode("utf-8"))

    def test_script_cgi_via_http(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, "doc.md"), "w", encoding="utf-8") as fp:
                fp.write("# doc\n")
            query = urlencode({"dir": tmpdir.replace("\\", "\\\\")})
            payload = self.call("md_browse.py", query)
            self.assertTrue(payload["success"])
            names = [entry["name"] for entry in payload["data"]["entries"]]
            self.assertIn("doc.md", names)

    def test_run_shell_via_http(self) -> None:
        query = urlencode({"command": encode_command('echo {"from":"http"}')})
        payload = self.call("run_shell.py", query)
        # 走别名路径 /api/run_shell 效果相同
        status, _headers, body = self.request("/api/run_shell?" + query)
        self.assertEqual(status, 200)
        payload = json.loads(body.decode("utf-8"))
        self.assertTrue(payload["success"])
        self.assertEqual(payload["data"], {"from": "http"})

    def test_path_traversal_rejected(self) -> None:
        status, _headers, _body = self.request("/api/wsgi/../duck-server.py")
        self.assertNotEqual(status, 200)

    def test_asset_and_static_still_served(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            asset = os.path.join(tmpdir, "pic.png")
            with open(asset, "wb") as fp:
                fp.write(b"\x89PNG\x00\xff")
            status, _headers, body = self.request(
                "/api/md/asset?" + urlencode({"path": asset.replace("\\", "\\\\")})
            )
            self.assertEqual(status, 200)
            self.assertEqual(body, b"\x89PNG\x00\xff")

        status, headers, body = self.request("/index.html")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn(b"<html", body.lower())

    def test_md_asset_script_via_http(self) -> None:
        """md_asset.py 与 /api/md/asset 直出路由一样返回原始字节。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            asset = os.path.join(tmpdir, "pic.png")
            with open(asset, "wb") as fp:
                fp.write(b"\x89PNG\x00\xff")
            status, _headers, body = self.request(
                "/api/wsgi/md_asset.py?" + urlencode({"path": asset.replace("\\", "\\\\")})
            )
            self.assertEqual(status, 200)
            self.assertEqual(body, b"\x89PNG\x00\xff")


if __name__ == "__main__":
    unittest.main()
