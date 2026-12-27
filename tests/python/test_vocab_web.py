# -*- coding: utf-8 -*-
"""生词本共享数据层、WSGI 接口、CLI 与 Web 页面契约测试。

直接运行: PYTHONPATH=. python tests/python/test_vocab_web.py
"""

import importlib.util
import html.parser
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, Optional
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import vocab_util as vu
from duck_utils.server.wsgi_util import run_wsgi

WSGI_VOCAB_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "vocab_api.py")
CLI_VOCAB_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "dict", "duck-vocab.py")
WEB_PAGE_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "pages", "vocab.html")
WEB_JS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "vocab.js")
WEB_CSS_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "css", "vocab.css")
INDEX_CONFIG_PATH = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "js", "index.config.js")


def load_wsgi_app() -> Any:
    """按文件路径加载 wsgi/vocab_api.py（wsgi 目录不是 Python 包）。"""
    spec = importlib.util.spec_from_file_location("wsgi_vocab_under_test", WSGI_VOCAB_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AssetParser(html.parser.HTMLParser):
    """收集页面中的本地静态资源引用。"""

    def __init__(self) -> None:
        super().__init__()
        self.assets = []  # type: list

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        for key, value in attrs:
            if key in ("src", "href") and value and not value.startswith(("http:", "https:", "data:")):
                self.assets.append(value.split("?")[0])


class VocabUtilTest(unittest.TestCase):
    """共享数据层测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "vocab.jsonl")
        self.store = vu.VocabStore(self.path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_crud_search_and_stats(self) -> None:
        e1 = self.store.add("hello", "你好", "say hello", "greeting", ["greet", "common"])
        e2 = self.store.add("shell", "外壳", note="与 hello 区分", tags=["shell"])
        e3 = self.store.add("HELLO", "你好（大写）", tags=["greet"])
        self.assertEqual([e.id for e in self.store.list_all()], [e1.id, e2.id, e3.id])
        found = self.store.get_by_id(e1.id)
        assert found is not None
        self.assertEqual(found.word, "hello")
        self.assertIsNone(self.store.get_by_id(999))

        self.assertEqual([e.id for e in self.store.find_by_word("hello")], [e1.id, e3.id])
        self.assertEqual([e.id for e in self.store.search("区分")], [e2.id])
        self.assertEqual([e.id for e in self.store.search("", "greet")], [e1.id, e3.id])
        # hello 同时命中 e2 的笔记 "与 hello 区分"
        self.assertEqual([e.id for e in self.store.search("hello", None, True)], [e1.id, e2.id, e3.id])
        self.assertEqual([e.id for e in self.store.search("你好", None, True)], [e1.id, e3.id])

        updated = self.store.update(e1.id, meaning="你好呀")
        assert updated is not None
        self.assertEqual(updated.meaning, "你好呀")
        self.assertEqual(updated.example, "say hello")
        self.assertIsNone(self.store.update(999, meaning="x"))

        self.assertTrue(self.store.set_mastered(e1.id, True))
        mastered_entry = self.store.get_by_id(e1.id)
        assert mastered_entry is not None
        self.assertEqual(mastered_entry.review_count, 0)
        self.assertTrue(self.store.increment_review(e2.id))
        reviewed_entry = self.store.get_by_id(e2.id)
        assert reviewed_entry is not None
        self.assertEqual(reviewed_entry.review_count, 1)
        self.assertTrue(self.store.set_mastered(e1.id, False))

        self.assertEqual(self.store.stats(), {"total": 3, "mastered": 0, "unmastered": 3, "tags": 3})
        tag_names = [item["tag"] for item in self.store.all_tags()]
        self.assertEqual(tag_names, ["greet", "common", "shell"])

        self.assertTrue(self.store.remove(e3.id))
        self.assertFalse(self.store.remove(e3.id))
        self.assertEqual(len(self.store.list_all()), 2)
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_validation_and_limits(self) -> None:
        with self.assertRaises(vu.VocabError):
            self.store.add("   ")
        with self.assertRaises(vu.VocabError):
            self.store.add("bad\nword")
        with self.assertRaises(vu.VocabError):
            self.store.add("ok", "m" * (vu.MAX_TEXT_BYTES + 1))
        with self.assertRaises(vu.VocabError):
            self.store.add("ok", tags=["t%d" % i for i in range(vu.MAX_TAGS + 1)])
        with self.assertRaises(vu.VocabError):
            self.store.add("ok", tags=["t" * (vu.MAX_TAG_BYTES + 1)])
        with self.assertRaises(vu.VocabError):
            self.store.update(1, unsupported="x")
        self.assertEqual(vu.normalize_tags("a, b,,a，c"), ["a", "b", "c"])

        with mock.patch.object(vu, "MAX_FILE_BYTES", 80):
            with self.assertRaises(vu.VocabError):
                self.store.add("hello", "这是一个很长的释义用来触发文件大小上限检查")
            with open(self.path, "w", encoding="utf-8") as fp:
                fp.write("x" * 100)
            with self.assertRaises(vu.VocabError):
                self.store.list_all()

    def test_compact_jsonl_and_env_override(self) -> None:
        self.store.add("中文词条", "释义", tags=["标签"])
        with open(self.path, "r", encoding="utf-8") as fp:
            raw = fp.read()
        self.assertEqual(len(raw.splitlines()), 1)
        self.assertNotIn(": ", raw)
        self.assertEqual(json.loads(raw)["word"], "中文词条")
        self.assertEqual(vu.VocabEntry.from_dict(json.loads(raw)).tags, ["标签"])

        with mock.patch.dict(os.environ, {vu.VOCAB_FILE_ENV: self.path}):
            self.assertEqual(vu.get_vocab_path(), self.path)


class VocabWsgiTest(unittest.TestCase):
    """WSGI 接口测试。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "vocab.jsonl")
        self.env_patcher = mock.patch.dict(os.environ, {vu.VOCAB_FILE_ENV: self.path})
        self.env_patcher.start()
        self.module = load_wsgi_app()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self.tmp.cleanup()

    def request(self, method: str, query: str = "", body: Optional[Dict[str, Any]] = None,
                remote: str = "127.0.0.1", length: Optional[int] = None) -> Dict[str, Any]:
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw) if length is None else length),
            "REMOTE_ADDR": remote,
            "wsgi.input": io.BytesIO(raw),
        }
        status, _headers, output = run_wsgi(self.module.app, environ)
        return {"status": status, "payload": json.loads(output.decode("utf-8"))}

    def test_crud_via_wsgi(self) -> None:
        created = self.request("POST", body={
            "action": "add", "word": "hello", "meaning": "你好", "tags": "greet,common"
        })
        self.assertEqual(created["status"], 200)
        entry = created["payload"]["data"]["entry"]
        self.assertEqual(entry["word"], "hello")
        self.assertEqual(entry["tags"], ["greet", "common"])
        rid = entry["id"]

        self.assertEqual(self.request("GET", "action=get&id=%d" % rid)["payload"]["data"]["entry"]["meaning"],
                         "你好")
        listed = self.request("GET", "action=list&q=你好&limit=1")["payload"]["data"]
        self.assertEqual(listed["total"], 1)
        self.assertEqual(len(listed["items"]), 1)
        self.assertEqual(listed["stats"]["total"], 1)
        self.assertEqual(listed["tags"][0]["tag"], "common")

        updated = self.request("POST", body={"action": "update", "id": rid, "meaning": "你好呀"})
        self.assertEqual(updated["payload"]["data"]["entry"]["meaning"], "你好呀")
        self.assertEqual(updated["payload"]["data"]["entry"]["word"], "hello")

        mastered = self.request("POST", body={"action": "master", "id": rid, "mastered": True})
        self.assertTrue(mastered["payload"]["data"]["entry"]["mastered"])
        self.assertEqual(self.request("GET", "action=list&unmastered=1")["payload"]["data"]["total"], 0)
        self.assertEqual(self.request("POST", body={"action": "review", "id": rid})["status"], 200)

        self.assertTrue(self.request("POST", body={"action": "remove", "id": rid})["payload"]["success"])
        self.assertEqual(self.request("GET", "action=list")["payload"]["data"]["total"], 0)

    def test_defaults_security_and_errors(self) -> None:
        defaults = self.request("GET", "action=defaults")["payload"]["data"]
        self.assertEqual(defaults["max_entries"], vu.MAX_ENTRIES)
        self.assertEqual(defaults["max_list_limit"], self.module.MAX_LIST_LIMIT)

        denied = self.request("GET", remote="192.168.1.10")
        self.assertEqual(denied["payload"]["message"], "仅允许本机访问")
        self.assertEqual(denied["payload"]["code"], "403")
        self.assertFalse(self.request("POST", body={"action": "unknown"})["payload"]["success"])
        self.assertFalse(self.request("POST", body={"action": "add", "word": ""})["payload"]["success"])
        self.assertFalse(self.request("POST", body={"action": "remove", "id": 999})["payload"]["success"])
        self.assertFalse(self.request("GET", "action=get&id=999")["payload"]["success"])
        # limit 被夹逼到 [1, 200]
        self.assertEqual(self.request("GET", "action=list&limit=9999")["payload"]["data"]["limit"], 200)
        self.assertEqual(self.request("GET", "action=list&limit=0")["payload"]["data"]["limit"], 1)
        too_large = self.request("POST", body={"action": "add", "word": "x"},
                                 length=self.module.MAX_REQUEST_BYTES + 1)
        self.assertEqual(too_large["status"], 413)


class VocabCliTest(unittest.TestCase):
    """CLI 契约与 Web 数据共享测试。"""

    def _cli_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env[vu.VOCAB_FILE_ENV] = os.path.join(self.tmp.name, "vocab.jsonl")
        return env

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, CLI_VOCAB_PATH] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self._cli_env(), check=False)

    def test_help_has_no_side_effect(self) -> None:
        proc = self._run_cli("-h")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertIn("duck-vocab", proc.stdout.decode("utf-8", "replace"))
        self.assertFalse(os.path.exists(self._cli_env()[vu.VOCAB_FILE_ENV]))

    def test_cli_and_wsgi_share_data(self) -> None:
        proc = self._run_cli("add", "hello", "-m", "你好", "-t", "greet")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        store = vu.VocabStore(self._cli_env()[vu.VOCAB_FILE_ENV])
        self.assertEqual(store.list_all()[0].word, "hello")

        with mock.patch.dict(os.environ, {vu.VOCAB_FILE_ENV: self._cli_env()[vu.VOCAB_FILE_ENV]}):
            module = load_wsgi_app()
            environ: Dict[str, Any] = {
                "REQUEST_METHOD": "POST", "QUERY_STRING": "", "CONTENT_LENGTH": "0",
                "REMOTE_ADDR": "127.0.0.1", "wsgi.input": io.BytesIO(b""),
            }
            raw = json.dumps({"action": "add", "word": "world", "meaning": "世界"}).encode("utf-8")
            environ["CONTENT_LENGTH"] = str(len(raw))
            environ["wsgi.input"] = io.BytesIO(raw)
            _status, _headers, output = run_wsgi(module.app, environ)
            self.assertTrue(json.loads(output.decode("utf-8"))["success"])

        out = self._run_cli("list").stdout.decode("utf-8", "replace")
        self.assertIn("hello", out)
        self.assertIn("world", out)


class VocabPageTest(unittest.TestCase):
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

    def test_registered_in_dict_tabs(self) -> None:
        with open(INDEX_CONFIG_PATH, "r", encoding="utf-8") as fp:
            config = fp.read()
        self.assertIn('id: "dict"', config)
        self.assertIn('name: "生词本"', config)
        self.assertIn("pages/vocab.html", config)
        self.assertIn("pages/dict.html", config)

    def test_theme_variables_and_no_native_dialogs(self) -> None:
        with open(WEB_CSS_PATH, "r", encoding="utf-8") as fp:
            css = fp.read()
        self.assertIn("--vocab-accent:", css)
        self.assertIn(':root[data-theme="dark"]', css)
        with open(WEB_JS_PATH, "r", encoding="utf-8") as fp:
            js = fp.read()
        self.assertIn("vocab_api.py", js)
        self.assertIn("history.replaceState", js)
        for forbidden in ("window.alert(", "window.confirm(", "window.prompt("):
            self.assertNotIn(forbidden, js)


if __name__ == "__main__":
    unittest.main()
