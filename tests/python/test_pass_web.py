# -*- coding: utf-8 -*-
"""账号密码保险箱加密核心、WSGI 接口、CLI 与 Web 页面契约测试。

直接运行: PYTHONPATH=. python tests/python/test_pass_web.py
"""

import base64
import functools
import html.parser
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from typing import Any, Dict, Optional
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import pass_util as pu
from duck_utils.server.wsgi_util import run_wsgi

WSGI_PASS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "pass_api.py")
CLI_PASS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "misc", "duck-pass.py")
WEB_PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "pass.html")
WEB_JS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "pass.js")
WEB_CSS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "css", "pass.css")
INDEX_CONFIG_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "index.config.js")
WSGI_UTIL_PATH = os.path.join(PROJECT_ROOT, "duck_utils", "server", "wsgi_util.py")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/pass_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_pass_under_test", WSGI_PASS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def key_header(passphrase: str) -> Dict[str, str]:
    return {"HTTP_X_DUCK_VAULT_KEY": base64.b64encode(passphrase.encode("utf-8")).decode("ascii")}


class AssetParser(html.parser.HTMLParser):
    """收集页面中的本地静态资源引用。"""

    def __init__(self) -> None:
        super().__init__()
        self.assets = []  # type: list

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        for key, value in attrs:
            if key in ("src", "href") and value and not value.startswith(("http:", "https:", "data:")):
                self.assets.append(value.split("?")[0])


class PassCryptoTest(unittest.TestCase):
    """加密封装与参数校验测试。"""

    def test_encrypt_decrypt_and_tamper_detection(self) -> None:
        payload = {"version": 1, "items": [{"id": 1, "site": "中文网站", "password": "P@ss!"}],
                   "access_log": []}
        text = pu.encrypt_payload(payload, "my-passphrase", iterations=pu.MIN_KDF_ITERATIONS)
        self.assertNotIn("中文网站", text)
        self.assertNotIn("P@ss!", text)
        decoded = json.loads(text)
        self.assertEqual(decoded["magic"], pu.MAGIC)
        self.assertEqual(decoded["kdf"]["name"], pu.KDF_NAME)
        self.assertEqual(decoded["cipher"]["name"], pu.CIPHER_NAME)
        restored, salt, iterations = pu.decrypt_payload(text, "my-passphrase")
        self.assertEqual(restored, payload)
        self.assertEqual(len(salt), pu.SALT_BYTES)
        self.assertEqual(iterations, pu.MIN_KDF_ITERATIONS)

        with self.assertRaises(pu.AuthError):
            pu.decrypt_payload(text, "wrong-passphrase")
        decoded["tag"] = base64.b64encode(b"\x00" * pu.BLOCK_BYTES).decode("ascii")
        with self.assertRaises(pu.AuthError):
            pu.decrypt_payload(json.dumps(decoded), "my-passphrase")

        # 篡改密文同样被 EtM 拦截
        text2 = pu.encrypt_payload(payload, "my-passphrase", iterations=pu.MIN_KDF_ITERATIONS)
        bad = json.loads(text2)
        raw = bytearray(base64.b64decode(bad["data"]))
        raw[0] ^= 1
        bad["data"] = base64.b64encode(bytes(raw)).decode("ascii")
        with self.assertRaises(pu.AuthError):
            pu.decrypt_payload(json.dumps(bad), "my-passphrase")

        with self.assertRaises(pu.VaultError):
            pu.encrypt_payload(payload, "short")
        with self.assertRaises(pu.VaultError):
            pu.encrypt_payload(payload, "my-passphrase", iterations=pu.MIN_KDF_ITERATIONS - 1)
        with self.assertRaises(pu.VaultError):
            pu.decrypt_payload("not json", "my-passphrase")
        with self.assertRaises(pu.VaultError):
            pu.decrypt_payload(json.dumps({"magic": "OTHER"}), "my-passphrase")

    def test_default_iterations_and_password_generation(self) -> None:
        text = pu.encrypt_payload({"items": []}, "secret123")
        self.assertEqual(json.loads(text)["kdf"]["iterations"], pu.KDF_ITERATIONS)
        for length in (1, 8, 24, 500):
            pwd = pu.generate_password(length)
            self.assertEqual(len(pwd), max(pu.MIN_PASSWORD_LEN, min(pu.MAX_PASSWORD_LEN, length)))
            self.assertTrue(any(c.islower() for c in pwd))
            self.assertTrue(any(c.isupper() for c in pwd))
            self.assertTrue(any(c.isdigit() for c in pwd))
            self.assertTrue(any(c in "!@#$%^&*()-_=+[]{}:,.?/" for c in pwd))
        plain = pu.generate_password(40, use_symbols=False, exclude_ambiguous=True)
        self.assertEqual(len(plain), 40)
        self.assertFalse(any(c in "!@#$%^&*()-_=+[]{}:,.?/" for c in plain))
        self.assertFalse(any(c in "lIO0o1" for c in plain))

    def test_field_validation(self) -> None:
        self.assertEqual(pu.normalize_tags("工作, 开发,,工作，dev"), ["工作", "开发", "dev"])
        self.assertEqual(pu.normalize_registered("2024-02-29"), "2024-02-29")
        self.assertEqual(pu.normalize_registered(""), "")
        for bad in ("2024-13-01", "2023-02-29", "2024/01/02"):
            with self.assertRaises(pu.VaultError):
                pu.normalize_registered(bad)
        with self.assertRaises(pu.VaultError):
            pu.normalize_tags(["t" * (pu.MAX_TAG_BYTES + 1)])
        with self.assertRaises(pu.VaultError):
            pu.normalize_tags(["t%d" % i for i in range(pu.MAX_TAGS + 1)])
        with self.assertRaises(pu.VaultError):
            pu.validate_item({"site": "a\nb", "account": "u", "password": "p"})
        with self.assertRaises(pu.VaultError):
            pu.validate_item({"site": "a", "account": "u", "password": "p",
                              "note": "x" * (pu.MAX_NOTE_BYTES + 1)})
        with self.assertRaises(pu.VaultError):
            pu.check_passphrase("123")


class PassStoreTest(unittest.TestCase):
    """加密文件与访问日志统计测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "vault.enc")
        self.store = pu.VaultStore(self.path)
        self.kdf_patcher = mock.patch.object(pu, "KDF_ITERATIONS", pu.MIN_KDF_ITERATIONS)
        self.kdf_patcher.start()
        self.vault = self.store.init("secret123")

    def tearDown(self) -> None:
        self.kdf_patcher.stop()
        self.tmp.cleanup()

    def test_crud_access_logs_and_frequency_stats(self) -> None:
        self.assertTrue(self.store.exists())
        self.assertFalse(os.path.exists(self.path + ".tmp"))
        with open(self.path, "r", encoding="utf-8") as fp:
            raw = fp.read()
        self.assertNotIn("github.com", raw)
        self.assertNotIn("alice", raw)

        e1 = self.vault.add_item("github.com", "alice", "pw-1", "2023-05-01",
                                 ["dev", "work"], "主账号")
        e2 = self.vault.add_item("mail.example", "alice@example.com", "pw-2",
                                 tags=["work"], note="可含\n换行")
        self.assertEqual(e1["access_count"], 0)
        listed = self.vault.list_items()
        self.assertEqual([i["id"] for i in listed], [e1["id"], e2["id"]])
        self.assertNotIn("password", listed[0])

        self.assertEqual(self.vault.list_items(query="主账号"), [e1])
        self.assertEqual([i["id"] for i in self.vault.list_items(tag="work")], [e1["id"], e2["id"]])
        self.assertEqual([i["id"] for i in self.vault.list_items(order="usage")], [e1["id"], e2["id"]])

        got = self.vault.get_item(e1["id"], reveal=True)
        self.assertEqual(got["password"], "pw-1")
        self.assertEqual(got["access_count"], 1)
        self.vault.record_access(e1["id"])
        self.vault.get_item(e2["id"], reveal=True)
        stats = self.vault.get_stats()
        self.assertEqual(stats["total_items"], 2)
        self.assertEqual(stats["total_access"], 3)
        self.assertEqual(stats["last_7_days"], 3)
        self.assertEqual(stats["never_accessed"], 0)
        self.assertEqual(stats["frequency"][0]["item_id"], e1["id"])
        self.assertEqual(stats["frequency"][0]["access_count"], 2)
        self.assertEqual(stats["frequency"][0]["share"], 66.7)
        self.assertEqual(len(stats["daily"]), 14)
        self.assertEqual(sum(d["count"] for d in stats["daily"]), 3)
        self.assertEqual(stats["recent_logs"][0]["site"], "mail.example")

        logs = self.vault.get_logs(limit=2)
        self.assertEqual(len(logs), 2)
        self.assertEqual(logs[1]["item_id"], e1["id"])
        self.assertEqual(logs[1]["site"], "github.com")
        self.assertEqual(sorted(t["tag"] for t in self.vault.all_tags()), ["dev", "work"])

        updated = self.vault.update_item(e1["id"], password="new-pw", tags=["dev"])
        self.assertEqual(updated["tags"], ["dev"])
        self.assertEqual(self.vault.get_item(e1["id"], reveal=False)["password"], "new-pw")
        with self.assertRaises(pu.VaultError):
            self.vault.update_item(e1["id"], unknown="x")

        self.assertTrue(self.vault.delete_item(e1["id"]))
        self.assertFalse(self.vault.delete_item(e1["id"]))
        after = self.vault.get_stats()
        self.assertEqual(after["total_items"], 1)
        self.assertEqual(after["total_access"], 1)
        self.assertEqual(after["recent_logs"][0]["item_id"], e2["id"])

    def test_change_passphrase_and_reopen(self) -> None:
        self.vault.add_item("github.com", "alice", "pw")
        self.vault.get_item(1, reveal=True)
        self.vault.change_passphrase("brand-new-pass")
        with self.assertRaises(pu.AuthError):
            self.store.open("secret123")
        reopened = self.store.open("brand-new-pass")
        self.assertEqual(reopened.list_items()[0]["site"], "github.com")
        self.assertEqual(reopened.get_stats()["total_access"], 1)
        with self.assertRaises(pu.VaultError):
            self.store.init("another-pass")

    def test_limits_and_symlink_protection(self) -> None:
        with self.assertRaises(pu.VaultError):
            self.vault.add_item("", "a", "p")
        with self.assertRaises(pu.VaultError):
            self.vault.add_item("site", "a", "x" * (pu.MAX_PASSWORD_BYTES + 1))
        self.vault.add_item("github.com", "alice", "pw")
        with mock.patch.object(pu, "MAX_ACCESS_LOGS", 3):
            for _ in range(5):
                self.vault.record_access(1)
            self.assertEqual(len(self.vault._logs()), 3)

        other = os.path.join(self.tmp.name, "target.enc")
        with open(other, "w", encoding="utf-8") as fp:
            fp.write("x")
        link = os.path.join(self.tmp.name, "link.enc")
        try:
            os.symlink(other, link)
        except OSError:
            pass  # Windows 无 SeCreateSymbolicLinkPrivilege 时跳过符号链接场景
        else:
            linked = pu.VaultStore(link)
            with self.assertRaises(pu.VaultError):
                linked.open("secret123")
        self.assertEqual(pu.get_pass_path(), os.path.join(
            os.path.expanduser("~"), ".duck-rush", "data", "duck-pass", "vault.enc"))
        with mock.patch.dict(os.environ, {pu.PASS_FILE_ENV: self.path}):
            self.assertEqual(pu.get_pass_path(), self.path)


class PassWsgiTest(unittest.TestCase):
    """WSGI 接口与请求头鉴权测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "vault.enc")
        self.env_patcher = mock.patch.dict(os.environ, {
            pu.PASS_FILE_ENV: self.path,
        })
        self.env_patcher.start()
        self.kdf_patcher = mock.patch.object(pu, "KDF_ITERATIONS", pu.MIN_KDF_ITERATIONS)
        self.kdf_patcher.start()
        self.module = load_wsgi_app()
        self.key = key_header("secret123")

    def tearDown(self) -> None:
        self.kdf_patcher.stop()
        self.env_patcher.stop()
        self.tmp.cleanup()

    def request(self, method: str, query: str = "", body: Optional[Dict[str, Any]] = None,
                remote: str = "127.0.0.1", headers: Optional[Dict[str, str]] = None,
                length: Optional[int] = None) -> Dict[str, Any]:
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw) if length is None else length),
            "REMOTE_ADDR": remote,
            "wsgi.input": io.BytesIO(raw),
        }
        if headers:
            environ.update(headers)
        status, resp_headers, output = run_wsgi(self.module.app, environ)
        return {"status": status, "headers": resp_headers,
                "payload": json.loads(output.decode("utf-8"))}

    def test_status_init_crud_reveal_and_stats(self) -> None:
        status = self.request("GET", "action=status")
        self.assertFalse(status["payload"]["data"]["initialized"])
        self.assertEqual(status["payload"]["data"]["min_passphrase_len"], pu.MIN_PASSPHRASE_LEN)

        created = self.request("POST", body={"action": "init"}, headers=self.key)
        self.assertTrue(created["payload"]["success"])
        self.assertEqual(created["headers"].get("Cache-Control"), "no-store")

        added = self.request("POST", body={
            "action": "add", "site": "GitHub", "account": "alice", "password": "pw123",
            "registered": "2024-05-01", "tags": "dev,work", "note": "主账号"
        }, headers=self.key)
        rid = added["payload"]["data"]["entry"]["id"]
        self.assertEqual(added["payload"]["data"]["entry"]["tags"], ["dev", "work"])
        self.assertNotIn("password", added["payload"]["data"]["entry"])

        listed = self.request("GET", "action=list&q=GitHub&limit=1", headers=self.key)
        self.assertEqual(listed["payload"]["data"]["total"], 1)
        self.assertEqual(listed["payload"]["data"]["summary"]["total_items"], 1)
        self.assertNotIn("password", listed["payload"]["data"]["items"][0])

        revealed = self.request("POST", body={"action": "reveal", "id": rid}, headers=self.key)
        self.assertEqual(revealed["payload"]["data"]["entry"]["password"], "pw123")
        self.assertEqual(revealed["payload"]["data"]["entry"]["access_count"], 1)
        self.assertEqual(revealed["payload"]["data"]["stats"]["total_access"], 1)
        self.assertEqual(self.request("GET", "action=get&id=%d" % rid,
                                      headers=self.key)["payload"]["data"]["entry"]["access_count"], 2)
        stats = self.request("GET", "action=stats", headers=self.key)["payload"]["data"]["stats"]
        self.assertEqual(stats["total_access"], 2)
        self.assertEqual(stats["frequency"][0]["access_count"], 2)
        self.assertEqual(len(self.request("GET", "action=logs&limit=10",
                                          headers=self.key)["payload"]["data"]["logs"]), 2)

        updated = self.request("POST", body={"action": "update", "id": rid, "note": "已更新"},
                               headers=self.key)
        self.assertEqual(updated["payload"]["data"]["entry"]["note"], "已更新")
        gen = self.request("GET", "action=generate&length=20")
        self.assertEqual(len(gen["payload"]["data"]["password"]), 20)

        changed = self.request("POST", body={"action": "chpass",
                                             "new_passphrase": "newsecret456"},
                               headers=self.key)
        self.assertTrue(changed["payload"]["data"]["changed"])
        self.assertFalse(self.request("GET", "action=list",
                                      headers=self.key)["payload"]["success"])
        new_key = key_header("newsecret456")
        self.assertTrue(self.request("POST", body={"action": "delete", "id": rid},
                                     headers=new_key)["payload"]["data"]["deleted"])
        self.assertEqual(self.request("GET", "action=stats",
                                      headers=new_key)["payload"]["data"]["stats"]["total_access"], 0)

    def test_security_and_error_cases(self) -> None:
        self.assertEqual(self.request("GET", remote="192.168.1.10")["payload"]["code"], "403")
        self.assertEqual(self.request("GET", "action=list")["payload"]["code"], "401")
        self.assertEqual(self.request("GET", "action=list",
                                      headers={"HTTP_X_DUCK_VAULT_KEY": "!!!"})["payload"]["code"], "401")
        self.assertTrue(self.request("POST", body={"action": "init"}, headers=self.key)["payload"]["success"])
        self.assertEqual(self.request("GET", "action=list",
                                      headers=key_header("short"))["payload"]["code"], "401")
        self.assertFalse(self.request("POST", body={"action": "add", "site": "",
                                                    "account": "u", "password": "p"},
                                      headers=self.key)["payload"]["success"])
        self.assertFalse(self.request("POST", body={"action": "unknown"},
                                      headers=self.key)["payload"]["success"])
        self.assertFalse(self.request("POST", body={"action": "reveal", "id": 999},
                                      headers=self.key)["payload"]["success"])
        self.assertEqual(self.request("GET", "action=list&limit=9999",
                                      headers=self.key)["payload"]["data"]["limit"], 200)
        self.assertEqual(self.request("GET", "action=list&limit=0",
                                      headers=self.key)["payload"]["data"]["limit"], 1)
        too_large = self.request("POST", body={"action": "init"},
                                 length=self.module.MAX_REQUEST_BYTES + 1)
        self.assertEqual(too_large["status"], 413)

    def test_wsgi_util_populates_http_headers(self) -> None:
        """HTTP_* 请求头应被还原到 Request.headers，供口令头鉴权使用。"""
        from duck_utils.server import wsgi_util as module
        request = module.request_from_environ({
            "REQUEST_METHOD": "GET", "QUERY_STRING": "",
            "HTTP_X_DUCK_VAULT_KEY": "YWJj", "CONTENT_TYPE": "application/json"
        })
        self.assertEqual(request.headers.get("X-Duck-Vault-Key"), "YWJj")
        self.assertEqual(request.headers.get("Content-Type"), "application/json")


class PassCliTest(unittest.TestCase):
    """CLI 契约与 Web / CLI 数据共享测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "vault.enc")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _cli_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env[pu.PASS_FILE_ENV] = self.path
        env["DUCK_PASS_PHRASE"] = "secret123"
        return env

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, CLI_PASS_PATH] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self._cli_env(), check=False)

    def test_help_has_no_side_effect(self) -> None:
        proc = self._run_cli("-h")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertIn("duck-pass", proc.stdout.decode("utf-8", "replace"))
        self.assertFalse(os.path.exists(self.path))

    def test_cli_full_flow_and_wsgi_share(self) -> None:
        self.assertIn("已创建", self._run_cli("init").stdout.decode("utf-8", "replace"))
        add = self._run_cli("add", "GitHub", "alice", "-P", "P@ss1234",
                            "-t", "dev,work", "--registered", "2024-03-01", "--note", "主账号")
        self.assertEqual(add.returncode, 0, add.stderr.decode("utf-8", "replace"))
        self.assertIn("#1", add.stdout.decode("utf-8", "replace"))

        listed = self._run_cli("list").stdout.decode("utf-8", "replace")
        self.assertIn("GitHub", listed)
        self.assertNotIn("P@ss1234", listed)
        self.assertEqual(self._run_cli("stats", "--json").returncode, 0)

        # 通过 WSGI 查看同一加密文件，印证 CLI/Web 共享数据与访问日志
        with mock.patch.dict(os.environ, {pu.PASS_FILE_ENV: self.path}):
            module = load_wsgi_app()
            environ: Dict[str, Any] = {
                "REQUEST_METHOD": "POST", "QUERY_STRING": "", "CONTENT_LENGTH": "24",
                "REMOTE_ADDR": "127.0.0.1", "wsgi.input": io.BytesIO(b'{"action":"reveal","id":1}')
            }
            environ["CONTENT_LENGTH"] = str(len(environ["wsgi.input"].getvalue()))
            environ.update(key_header("secret123"))
            _s, _h, output = run_wsgi(module.app, environ)
            self.assertTrue(json.loads(output.decode("utf-8"))["success"])

        got = self._run_cli("get", "1").stdout.decode("utf-8", "replace")
        self.assertIn("P@ss1234", got)
        self.assertIn("已记录本次访问日志", got)
        stats = json.loads(self._run_cli("stats", "--json").stdout.decode("utf-8", "replace"))
        self.assertEqual(stats["total_access"], 2)
        self.assertEqual(stats["frequency"][0]["access_count"], 2)
        self.assertEqual(len(json.loads(self._run_cli("logs", "--json").stdout.decode(
            "utf-8", "replace"))["logs"]), 2)

        self.assertEqual(self._run_cli("edit", "1", "--note", "新备注").returncode, 0)
        self.assertEqual(self._run_cli("chpass", "--new-pass", "newpass123").returncode, 0)
        env2 = self._cli_env()
        env2["DUCK_PASS_PHRASE"] = "newpass123"
        proc = subprocess.run([sys.executable, CLI_PASS_PATH, "delete", "1"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=env2, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertNotEqual(self._run_cli("list").returncode, 0)  # 旧口令已失效
        gen = self._run_cli("generate", "--length", "20")
        self.assertEqual(len(gen.stdout.decode("utf-8", "replace").strip()), 20)


class PassPageTest(unittest.TestCase):
    """Web 页面静态资源与工具中心入口校验。"""

    def test_page_assets_exist(self) -> None:
        with open(WEB_PAGE_PATH, "r", encoding="utf-8") as fp:
            html_text = fp.read()
        parser = AssetParser()
        parser.feed(html_text)
        self.assertTrue(parser.assets)
        for asset in parser.assets:
            target = os.path.normpath(os.path.join(os.path.dirname(WEB_PAGE_PATH), asset))
            self.assertTrue(os.path.isfile(target), "missing asset: " + asset)

    def test_registered_in_menu_and_ui_conventions(self) -> None:
        with open(INDEX_CONFIG_PATH, "r", encoding="utf-8") as fp:
            config = fp.read()
        self.assertIn('id: \'pass-manager\'', config)
        self.assertIn('name: \'账号密码管理\'', config)
        self.assertIn("pages/pass.html", config)
        with open(WEB_CSS_PATH, "r", encoding="utf-8") as fp:
            css = fp.read()
        self.assertIn("--pass-accent:", css)
        self.assertIn(':root[data-theme="dark"]', css)
        with open(WEB_JS_PATH, "r", encoding="utf-8") as fp:
            js = fp.read()
        self.assertIn("pass_api.py", js)
        self.assertIn("sessionStorage", js)
        self.assertIn("X-Duck-Vault-Key", js)
        self.assertIn("action: 'reveal'", js)
        self.assertIn("history.replaceState", js)
        for forbidden in ("window.alert(", "window.confirm(", "window.prompt("):
            self.assertNotIn(forbidden, js)
        with open(WEB_PAGE_PATH, "r", encoding="utf-8") as fp:
            page = fp.read()
        self.assertIn('role="dialog"', page)
        self.assertIn('aria-modal="true"', page)
        self.assertIn('id="inpRegistered"', page)
        self.assertIn('id="inpTags"', page)
        self.assertIn('id="inpNote"', page)


class PassRealHttpTest(unittest.TestCase):
    """经真实 duck-server HTTP 入口初始化并访问保险箱（回归自定义请求头透传）。"""

    def setUp(self) -> None:
        from duck_utils.server import webserver_util as ws

        self.ws = ws
        self.tmp = tempfile.TemporaryDirectory()
        pass_file = os.path.join(self.tmp.name, "vault.enc")
        self._old_pass_file = os.environ.get(pu.PASS_FILE_ENV)
        os.environ[pu.PASS_FILE_ENV] = pass_file
        web_root = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools")
        handler = functools.partial(ws.DuckRequestHandler, directory=web_root)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.ws.shutdown_worker_pool()
        if self._old_pass_file is None:
            os.environ.pop(pu.PASS_FILE_ENV, None)
        else:
            os.environ[pu.PASS_FILE_ENV] = self._old_pass_file
        self.tmp.cleanup()

    def _request(
        self, path: str, body: Optional[Dict[str, Any]] = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        headers = dict(extra_headers or {})
        data: Optional[bytes] = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers)
        try:
            with self.opener.open(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
        return json.loads(raw)

    def test_init_and_access_through_http_server(self) -> None:
        """浏览器经真实 HTTP 服务创建保险箱时，X-Duck-Vault-Key 必须到达接口。"""
        status = self._request("/api/wsgi/pass_api.py?action=status")
        self.assertTrue(status["success"])
        self.assertFalse(status["data"]["initialized"])

        # 无口令头必须明确报 401，且提示与前端一致
        missing = self._request("/api/wsgi/pass_api.py?action=list")
        self.assertFalse(missing["success"])
        self.assertEqual(missing["code"], "401")
        self.assertIn("请先在页面输入保险箱口令", missing["message"])

        headers = {"X-Duck-Vault-Key": base64.b64encode(b"123456").decode("ascii")}
        created = self._request("/api/wsgi/pass_api.py", body={"action": "init"},
                                extra_headers=headers)
        self.assertTrue(created["success"], created.get("message"))

        added = self._request("/api/wsgi/pass_api.py", body={
            "action": "add", "site": "GitHub", "account": "alice", "password": "pw123"
        }, extra_headers=headers)
        self.assertTrue(added["success"], added.get("message"))

        listed = self._request("/api/wsgi/pass_api.py?action=list", extra_headers=headers)
        self.assertTrue(listed["success"], listed.get("message"))
        self.assertEqual(len(listed["data"]["items"]), 1)
        self.assertEqual(listed["data"]["items"][0]["site"], "GitHub")

        revealed = self._request("/api/wsgi/pass_api.py", body={"action": "reveal", "id": 1},
                                 extra_headers=headers)
        self.assertTrue(revealed["success"], revealed.get("message"))
        self.assertEqual(revealed["data"]["entry"]["password"], "pw123")
        self.assertEqual(revealed["data"]["stats"]["total_access"], 1)


if __name__ == "__main__":
    unittest.main()
