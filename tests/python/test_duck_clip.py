# -*- coding: utf-8 -*-
"""duck-clip 测试：剪贴板历史存储、扫描逻辑、CLI 与 WSGI 接口（仅标准库 + unittest）。

直接运行: python tests/python/test_duck_clip.py
"""

import ctypes
import hashlib
import importlib.util
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Optional
from unittest import mock

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.server import clip_util  # noqa: E402
from duck_utils.server.clip_image_util import (  # noqa: E402
    ImageFormatError,
    dib_to_png,
    encode_png,
    png_info,
    png_to_dib,
)
from duck_utils.server.clip_util import (  # noqa: E402
    CF_DIB,
    CF_HDROP,
    MAX_READ_CHUNK,
    CommandClipboardBackend,
    ClipError,
    ClipStore,
    ClipboardBackend,
    ClipboardLimitError,
    count_lines,
    files_content,
    hash_text,
    image_content,
    normalize_config,
    preview_text,
    run_scan_once,
)
from duck_utils.server.wsgi_util import run_wsgi  # noqa: E402

CLI_SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "os", "duck-clip.py")
WSGI_SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "web-tools", "wsgi", "clip.py")


class FakeBackend(ClipboardBackend):
    """内存剪贴板，避免测试读写真实系统剪贴板。"""

    name = "fake"

    def __init__(self, text: Optional[str] = None) -> None:
        self.text: Optional[str] = text
        self.written: List[str] = []
        self.written_files: List[str] = []
        self.written_image: Optional[bytes] = None
        self.seq = 0

    def read_text(self, max_chars: Optional[int] = None) -> Optional[str]:
        if max_chars is not None and self.text is not None and len(self.text) > max_chars:
            raise ClipboardLimitError("模拟剪贴板内容超过 %d 字符" % max_chars)
        return self.text

    def write_text(self, text: str) -> None:
        self.text = text
        self.written.append(text)
        self.seq += 1

    def sequence(self) -> Optional[int]:
        return self.seq

    def write_files(self, paths: List[str]) -> None:
        self.written_files = paths
        self.seq += 1

    def write_image(self, png: bytes) -> None:
        self.written_image = png
        self.seq += 1


def make_test_png(width: int = 6, height: int = 4, seed: int = 0) -> bytes:
    rows = bytes((x * 20 + y * 7 + seed) % 256 for y in range(height)
                 for x in range(width * 3))
    return encode_png(width, height, rows)


def make_test_dib(width: int = 3, height: int = 2) -> bytes:
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, 0, 0, 0, 0, 0)
    stride = ((width * 24 + 31) // 32) * 4
    rows = []
    for y in range(height):
        row = bytearray()
        for x in range(width):
            row += bytes([10 + x, 20 + y, 30])
        row += b"\x00" * (stride - len(row))
        rows.append(bytes(row))
    return header + b"".join(reversed(rows))


def load_wsgi_app() -> Any:
    spec = importlib.util.spec_from_file_location("clip_wsgi_under_test", WSGI_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def wsgi_call(
    app: Any,
    method: str,
    query: str = "",
    body: Optional[Dict[str, Any]] = None,
    remote: str = "127.0.0.1",
) -> Dict[str, Any]:
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
    environ: Dict[str, Any] = {
        "REQUEST_METHOD": method,
        "PATH_INFO": "/api/clip",
        "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(raw)),
        "CONTENT_TYPE": "application/json",
        "wsgi.input": io.BytesIO(raw),
        "REMOTE_ADDR": remote,
        "REMOTE_PORT": 12345,
    }
    status, _, payload = run_wsgi(app, environ)
    assert status == 200, payload
    return json.loads(payload.decode("utf-8"))


class ClipTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="duck-clip-test-")
        self.db_path = os.path.join(self.tmp, "history.db")
        self.old_env = os.environ.get("DUCK_CLIP_DB")
        os.environ["DUCK_CLIP_DB"] = self.db_path
        self.store = ClipStore(self.db_path)

    def tearDown(self) -> None:
        if self.old_env is None:
            os.environ.pop("DUCK_CLIP_DB", None)
        else:
            os.environ["DUCK_CLIP_DB"] = self.old_env
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestClipHelpers(unittest.TestCase):
    def test_preview_and_count_lines(self) -> None:
        self.assertEqual(preview_text("  \n\n  hello world  \nsecond"), "hello world")
        self.assertEqual(count_lines("a\nb\nc"), 3)
        self.assertEqual(count_lines(""), 0)
        self.assertEqual(count_lines("a\r\nb"), 2)
        long_text = "x" * 300
        preview = preview_text(long_text)
        self.assertEqual(len(preview), 160)
        self.assertTrue(preview.endswith("…"))

    def test_normalize_config_clamps(self) -> None:
        cfg = normalize_config({"interval": 0.01, "max_entries": 999999, "max_text_chars": 5})
        self.assertEqual(cfg["interval"], 0.2)
        self.assertEqual(cfg["max_entries"], 100000)
        self.assertEqual(cfg["max_text_chars"], 1000)
        bad = normalize_config({"interval": "abc", "max_entries": None, "max_text_chars": -1})
        self.assertEqual(bad["interval"], 1.0)
        self.assertEqual(bad["max_entries"], 500)
        self.assertEqual(bad["max_text_chars"], 1000)
        self.assertEqual(normalize_config("not-a-dict")["interval"], 1.0)

    def test_hash_text_stable_and_chunked(self) -> None:
        self.assertEqual(hash_text("abc"), hash_text("abc"))
        self.assertNotEqual(hash_text("abc"), hash_text("abd"))
        large = ("你好world\n" * (MAX_READ_CHUNK // 5 + 10))
        self.assertEqual(hash_text(large), hashlib.sha256(large.encode("utf-8")).hexdigest())

    def test_count_lines_matches_normalized(self) -> None:
        for text in ["", "a", "a\nb\nc", "a\r\nb", "a\rb", "\r\n\r\n", "x" * 10000]:
            normalized = text.replace("\r\n", "\n").replace("\r", "\n")
            expected = 0 if not text else normalized.count("\n") + 1
            self.assertEqual(count_lines(text), expected)

    def test_preview_text_truncates_without_full_scan(self) -> None:
        self.assertEqual(preview_text("\n" * 10 + "  hello  \nworld"), "hello")
        self.assertEqual(preview_text("\n" * 10000 + "hello"), "…")
        preview = preview_text("x" * 100000)
        self.assertEqual(len(preview), 160)
        self.assertTrue(preview.endswith("…"))
        self.assertEqual(preview_text("a\n" + "b" * 100000), "a")

    def test_dib_png_roundtrip(self) -> None:
        dib = make_test_dib(3, 2)
        png, width, height = dib_to_png(dib)
        self.assertEqual((width, height), (3, 2))
        self.assertEqual(png_info(png), (3, 2))
        dib2 = png_to_dib(png)
        self.assertEqual(len(dib2), 40 + 3 * 2 * 4)
        self.assertEqual(list(dib2[40:44]), [10, 21, 30, 0])
        self.assertEqual(list(dib2[-4:]), [12, 20, 30, 0])
        with self.assertRaises(ImageFormatError):
            dib_to_png(b"short")
        with self.assertRaises(ImageFormatError):
            png_info(b"not-a-png")


class TestClipStore(ClipTestBase):
    def test_capture_dedupe_and_bump(self) -> None:
        first = self.store.capture_text("hello", now=100.0)
        self.assertEqual(first["status"], "added")
        item = first["item"]
        assert item is not None
        self.assertEqual(item["id"], 1)
        self.assertEqual(item["text"], "hello")
        self.assertEqual(item["preview"], "hello")
        self.assertEqual(item["size"], 5)

        again = self.store.capture_text("hello", now=101.0)
        self.assertEqual(again["status"], "duplicate")
        self.assertIsNone(again["item"])

        second = self.store.capture_text("world", now=102.0)
        self.assertEqual(second["status"], "added")
        # 同一内容再次复制：不重复入库，而是置顶
        bumped = self.store.capture_text("hello", now=200.0)
        self.assertEqual(bumped["status"], "bumped")
        assert bumped["item"] is not None
        self.assertEqual(bumped["item"]["id"], 1)
        self.assertEqual(bumped["item"]["created_at"], 200.0)
        items, total = self.store.list_items()
        self.assertEqual(total, 2)
        self.assertEqual([it["id"] for it in items], [1, 2])
        self.assertNotIn("text", items[0])

        skipped = self.store.capture_text("   \n\t ")
        self.assertEqual(skipped["status"], "skipped")

    def test_too_long_text_is_skipped(self) -> None:
        self.store.update_config(max_text_chars=1000)
        result = self.store.capture_text("a" * 1001, now=10.0)
        self.assertEqual(result["status"], "skipped")
        self.assertIn("超过最大长度", result["reason"])
        # 再次出现同一超长内容时应因 last_hash 相同而跳过（不重复尝试入库）
        again = self.store.capture_text("a" * 1001, now=11.0)
        self.assertEqual(again["status"], "duplicate")
        items, total = self.store.list_items()
        self.assertEqual(total, 0)
        self.assertEqual(items, [])

    def test_total_chars_budget_trims_oldest_unpinned(self) -> None:
        self.store.update_config(max_entries=1000, max_text_chars=1000)
        with mock.patch.object(clip_util, "MAX_DB_CHARS", 1000):
            first = self.store.capture_text("a" * 400, now=1.0)["item"]
            second = self.store.capture_text("b" * 400, now=2.0)["item"]
            assert first is not None and second is not None
            self.store.set_pin(int(second["id"]), True)
            self.store.capture_text("c" * 400, now=3.0)
            self.assertEqual(self.store.get_item(int(first["id"])), None)
            self.assertEqual(self.store.stats()["chars"], 800)
            remain, total = self.store.list_items(limit=100)
            self.assertEqual(total, 2)
            self.assertTrue(all(it["pin"] or it["preview"].startswith("c") for it in remain))
            self.assertNotIn("text", remain[0])

    def test_lines_stored_and_set_pin_returns_metadata_only(self) -> None:
        added = self.store.capture_text("a\nb\nc", now=1.0)
        assert added["item"] is not None
        item_id = int(added["item"]["id"])
        self.assertEqual(added["item"]["lines"], 3)
        items, _ = self.store.list_items()
        self.assertEqual(items[0]["lines"], 3)
        self.assertNotIn("text", items[0])
        pinned = self.store.set_pin(item_id, True)
        self.assertTrue(pinned["pin"])
        self.assertNotIn("text", pinned)

    def test_pin_clear_and_trim(self) -> None:
        self.store.update_config(max_entries=10)
        for i in range(12):
            self.store.capture_text("item-%02d" % i, now=float(i))
        items, total = self.store.list_items(limit=100)
        self.assertEqual(total, 10)
        self.assertEqual(items[0]["preview"], "item-11")
        # 固定最老的一条后清空：固定项保留
        pinned_id = self.store.capture_text("pinned-one", now=30.0)["item"]["id"]
        self.store.set_pin(pinned_id, True)
        pinned = self.store.list_items(pinned=True)
        self.assertEqual(pinned[1], 1)
        pinned_first, _ = self.store.list_items(limit=100)
        self.assertEqual(pinned_first[0]["id"], pinned_id)
        deleted = self.store.clear(keep_pinned=True)
        self.assertGreater(deleted, 0)
        remain, total = self.store.list_items()
        self.assertEqual(total, 1)
        self.assertEqual(remain[0]["id"], pinned_id)
        self.assertTrue(remain[0]["pin"])
        self.assertEqual(self.store.clear(), 1)
        self.assertEqual(self.store.list_items()[1], 0)

    def test_search_and_pagination(self) -> None:
        for text in ["def foo():\n    pass", "SELECT * FROM t WHERE a = '100%'", "plain text"]:
            self.store.capture_text(text, now=float(len(text)))
        items, total = self.store.list_items(query="foo")
        self.assertEqual(total, 1)
        self.assertIn("def foo", items[0]["preview"])
        # % 和 _ 按字面量搜索，不当通配符
        items, total = self.store.list_items(query="100%")
        self.assertEqual(total, 1)
        items, total = self.store.list_items(query="%")
        self.assertEqual(total, 1)
        items, total = self.store.list_items(query="_")
        self.assertEqual(total, 0)
        page1, total = self.store.list_items(limit=2, offset=0)
        page2, _ = self.store.list_items(limit=2, offset=2)
        self.assertEqual(total, 3)
        self.assertEqual(len(page1), 2)
        self.assertEqual(len(page2), 1)
        self.assertFalse({it["id"] for it in page1} & {it["id"] for it in page2})

    def test_copy_item_writes_backend_and_prevents_recapture(self) -> None:
        added = self.store.capture_text("copy me", now=50.0)
        assert added["item"] is not None
        item_id = added["item"]["id"]
        self.store.capture_text("other", now=60.0)
        backend = FakeBackend("other")
        copied = self.store.copy_item(item_id, backend)
        self.assertEqual(copied["text"], "copy me")
        self.assertEqual(backend.written, ["copy me"])
        # 写回后 daemon 再次读到同一内容应判为 duplicate
        scanned = run_scan_once(store=self.store, backend=backend)
        self.assertEqual(scanned["status"], "duplicate")
        with self.assertRaises(ClipError):
            self.store.copy_item(9999, backend)
        with self.assertRaises(ClipError):
            self.store.set_pin(9999, True)
        self.assertFalse(self.store.delete(9999))

    def test_config_roundtrip(self) -> None:
        cfg = self.store.get_config()
        self.assertEqual(cfg["interval"], 1.0)
        updated = self.store.update_config(interval=2.5, max_entries=20)
        self.assertEqual(updated["interval"], 2.5)
        self.assertEqual(updated["max_entries"], 20)
        self.assertEqual(self.store.get_config()["interval"], 2.5)
        with self.assertRaises(ClipError):
            self.store.update_config(unknown=1)

    def test_scan_once_with_fake_backend(self) -> None:
        backend = FakeBackend(None)
        result = run_scan_once(store=self.store, backend=backend)
        self.assertEqual(result["status"], "skipped")
        backend.text = "from clipboard"
        result = run_scan_once(store=self.store, backend=backend)
        self.assertEqual(result["status"], "added")
        result = run_scan_once(store=self.store, backend=FakeBackend("from clipboard"))
        self.assertEqual(result["status"], "duplicate")

    def test_stats(self) -> None:
        self.store.capture_text("abc", now=1.0)
        self.store.capture_text("defg", now=2.0)
        stats = self.store.stats()
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["pinned"], 0)
        self.assertEqual(stats["chars"], 7)


class TestClipMedia(ClipTestBase):
    def test_capture_files_dedupe_search_and_copy(self) -> None:
        paths = ["C:\\work\\report.txt", "D:\\pictures\\截图.png"]
        first = self.store.capture_content(files_content(paths), now=10.0)
        self.assertEqual(first["status"], "added")
        item = first["item"]
        assert item is not None
        self.assertEqual(item["kind"], "files")
        self.assertEqual(item["lines"], 2)
        self.assertIn("report.txt", item["preview"])
        self.assertEqual(self.store.capture_content(files_content(paths), now=11.0)["status"],
                         "duplicate")
        self.assertEqual(self.store.capture_content(files_content(["C:\\other.md"]), now=12.0)
                         ["status"], "added")
        bumped = self.store.capture_content(files_content(paths), now=20.0)
        self.assertEqual(bumped["status"], "bumped")
        files_items, total = self.store.list_items(kind="files")
        self.assertEqual(total, 2)
        self.assertEqual(len(files_items), 2)
        found, found_total = self.store.list_items(query="截图")
        self.assertEqual(found_total, 1)
        backend = FakeBackend("other")
        self.store.copy_item(int(item["id"]), backend)
        self.assertEqual(backend.written_files, paths)

    def test_capture_image_blob_and_copy(self) -> None:
        png = make_test_png(6, 4)
        first = self.store.capture_content(image_content(png, 6, 4), now=10.0)
        self.assertEqual(first["status"], "added")
        item = first["item"]
        assert item is not None
        self.assertEqual(item["kind"], "image")
        self.assertEqual((item["width"], item["height"]), (6, 4))
        self.assertEqual(item["blob_size"], len(png))
        self.assertTrue(item["has_blob"])
        self.assertIn("id=%d&raw=1" % int(item["id"]), item["image_url"])
        self.assertEqual(self.store.get_blob(int(item["id"])), png)
        self.assertEqual(self.store.capture_content(image_content(png), now=11.0)["status"],
                         "duplicate")
        items, total = self.store.list_items(kind="image")
        self.assertEqual(total, 1)
        self.assertNotIn("text", items[0])
        self.assertNotIn("blob", items[0])
        backend = FakeBackend("other")
        self.store.copy_item(int(item["id"]), backend)
        self.assertEqual(backend.written_image, png)
        stats = self.store.stats()
        self.assertEqual(stats["kinds"]["image"], 1)
        self.assertEqual(stats["blob_bytes"], len(png))
        self.assertTrue(self.store.delete(int(item["id"])))
        self.assertIsNone(self.store.get_blob(int(item["id"])))
        self.assertEqual(os.listdir(self.store.blob_dir), [])

    def test_image_size_limit_and_trim_blobs(self) -> None:
        self.store.update_config(max_image_bytes=64 * 1024)
        big = encode_png(200, 200, os.urandom(200 * 200 * 3))
        skipped = self.store.capture_content(image_content(big, 200, 200), now=1.0)
        self.assertEqual(skipped["status"], "skipped")
        self.assertIn("图片超过", skipped["reason"])
        self.assertEqual(self.store.stats()["total"], 0)
        small1 = make_test_png(8, 8, seed=1)
        small2 = make_test_png(8, 8, seed=2)
        with mock.patch.object(clip_util, "MAX_DB_BYTES", 40):
            self.store.capture_content(image_content(small1, 8, 8), now=2.0)
            self.store.capture_content(image_content(small2, 8, 8), now=3.0)
        self.assertEqual(self.store.stats()["total"], 0)
        self.assertEqual(os.listdir(self.store.blob_dir), [])


class TestClipLimits(ClipTestBase):
    def test_scan_respects_configured_read_limit(self) -> None:
        self.store.update_config(max_text_chars=1000)
        backend = FakeBackend("x" * 1001)
        result = run_scan_once(store=self.store, backend=backend)
        self.assertEqual(result["status"], "skipped")
        self.assertIn("超过", result["reason"])
        self.assertEqual(self.store.stats()["total"], 0)
        backend.text = "small"
        result = run_scan_once(store=self.store, backend=backend)
        self.assertEqual(result["status"], "added")

    def test_command_backend_streaming_limit(self) -> None:
        backend = CommandClipboardBackend(
            "fake-cmd",
            [sys.executable, "-c", "import sys; sys.stdout.write('a' * 10000)"],
            [],
        )
        with self.assertRaises(ClipboardLimitError):
            backend.read_text(max_chars=1000)
        small = CommandClipboardBackend(
            "fake-cmd-small",
            [sys.executable, "-c", "import sys; sys.stdout.write('ok')"],
            [],
        )
        self.assertEqual(small.read_text(max_chars=1000), "ok")

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows 剪贴板后端")
    def test_windows_backend_rejects_oversized_global_size(self) -> None:
        backend = clip_util.WindowsClipboardBackend.__new__(clip_util.WindowsClipboardBackend)
        user32 = mock.MagicMock()
        kernel32 = mock.MagicMock()
        user32.OpenClipboard.return_value = 1
        user32.IsClipboardFormatAvailable.return_value = 1
        user32.GetClipboardData.return_value = 12345
        kernel32.GlobalSize.return_value = 10 * 1024 * 1024
        backend._user32 = user32
        backend._kernel32 = kernel32
        with self.assertRaises(ClipboardLimitError):
            backend.read_text(max_chars=1000)
        kernel32.GlobalLock.assert_not_called()
        user32.CloseClipboard.assert_called_once()

    @staticmethod
    def _mock_windows_backend(available: int, payload: bytes) -> Any:
        backend = clip_util.WindowsClipboardBackend.__new__(clip_util.WindowsClipboardBackend)
        user32 = mock.MagicMock()
        kernel32 = mock.MagicMock()
        buffer = ctypes.create_string_buffer(max(len(payload), 256 * 1024))
        ctypes.memmove(buffer, payload, len(payload))
        user32.OpenClipboard.return_value = 1
        user32.IsClipboardFormatAvailable.side_effect = lambda fmt: 1 if fmt == available else 0
        user32.GetClipboardData.return_value = 4242
        user32.SetClipboardData.return_value = 4242
        kernel32.GlobalSize.return_value = len(payload)
        kernel32.GlobalLock.return_value = ctypes.addressof(buffer)
        kernel32.GlobalUnlock.return_value = 1
        kernel32.GlobalAlloc.return_value = 4242
        backend._user32 = user32
        backend._kernel32 = kernel32
        # 保留缓冲区引用，避免 mock 只持有整数地址时对象被提前回收
        setattr(backend, "_buffer", buffer)
        return backend

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows 剪贴板后端")
    def test_windows_backend_read_files_and_dib(self) -> None:
        paths = ["C:\\a.txt", "D:\\b.png"]
        header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
        payload = header + ("\x00".join(paths) + "\x00\x00").encode("utf-16-le")
        backend = self._mock_windows_backend(CF_HDROP, payload)
        content = backend.read_content(max_chars=1000)
        self.assertEqual(content.kind, "files")
        self.assertEqual(json.loads(content.text), paths)

        dib = make_test_dib(3, 2)
        backend = self._mock_windows_backend(CF_DIB, dib)
        content = backend.read_content(max_chars=1000, max_image_bytes=1024 * 1024)
        self.assertEqual(content.kind, "image")
        self.assertEqual((content.width, content.height), (3, 2))
        self.assertEqual(png_info(content.png or b""), (3, 2))

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows 剪贴板后端")
    def test_windows_backend_write_files_and_image(self) -> None:
        backend = self._mock_windows_backend(CF_HDROP, b"")
        backend.write_files(["C:\\a.txt"])
        fmt, handle = backend._user32.SetClipboardData.call_args[0]
        self.assertEqual(fmt, CF_HDROP)
        self.assertEqual(handle, 4242)
        png = make_test_png(3, 2)
        backend.write_image(png)
        fmt, _ = backend._user32.SetClipboardData.call_args[0]
        self.assertEqual(fmt, CF_DIB)


class TestClipCli(ClipTestBase):
    def cli(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        env["DUCK_CLIP_DB"] = self.db_path
        return subprocess.run(
            [sys.executable, CLI_SCRIPT] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, cwd=PROJECT_ROOT, timeout=25,
        )

    def test_help_no_side_effect(self) -> None:
        fresh_db = os.path.join(self.tmp, "fresh", "history.db")
        env = dict(os.environ)
        env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        env["DUCK_CLIP_DB"] = fresh_db
        proc = subprocess.run(
            [sys.executable, CLI_SCRIPT, "-h"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, cwd=PROJECT_ROOT, timeout=25,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("duck-clip", proc.stdout.decode("utf-8"))
        self.assertEqual(proc.stderr, b"")
        self.assertFalse(os.path.exists(fresh_db))
        proc = subprocess.run(
            [sys.executable, CLI_SCRIPT, "list", "-h"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, cwd=PROJECT_ROOT, timeout=25,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(os.path.exists(fresh_db))

    def test_cli_crud_json(self) -> None:
        store = ClipStore(self.db_path)
        store.capture_text("alpha line\nsecond", now=100.0)
        store.capture_text("beta line", now=200.0)

        listed = self.cli("list", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr.decode("utf-8", "replace"))
        payload = json.loads(listed.stdout.decode("utf-8"))
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["items"][0]["preview"], "beta line")

        shown = self.cli("show", "1")
        self.assertEqual(shown.returncode, 0)
        self.assertEqual(shown.stdout.decode("utf-8").replace("\r\n", "\n"), "alpha line\nsecond\n")

        pinned = self.cli("pin", "1", "--json")
        self.assertEqual(pinned.returncode, 0)
        self.assertTrue(json.loads(pinned.stdout.decode("utf-8"))["pin"])
        pinned_list = json.loads(self.cli("list", "--pinned", "--json").stdout.decode("utf-8"))
        self.assertEqual([it["id"] for it in pinned_list["items"]], [1])

        text_list = self.cli("list", "-q", "beta")
        self.assertEqual(text_list.returncode, 0)
        self.assertIn("beta line", text_list.stdout.decode("utf-8"))

        cfg = self.cli("config", "--interval", "2.5", "--max-entries", "50", "--json")
        self.assertEqual(cfg.returncode, 0)
        cfg_data = json.loads(cfg.stdout.decode("utf-8"))
        self.assertEqual(cfg_data["interval"], 2.5)
        self.assertEqual(cfg_data["max_entries"], 50)

        status = self.cli("status", "--json")
        self.assertEqual(status.returncode, 0, status.stderr.decode("utf-8", "replace"))
        status_data = json.loads(status.stdout.decode("utf-8"))
        self.assertEqual(status_data["stats"]["total"], 2)
        self.assertFalse(status_data["daemon_running"])

        removed = self.cli("remove", "2", "--json")
        self.assertEqual(removed.returncode, 0)
        self.assertEqual(json.loads(removed.stdout.decode("utf-8"))["deleted"], 1)
        # 此时只剩固定的 #1；再写入一条未固定记录，验证 --keep-pinned 只删未固定项
        store.capture_text("gamma line", now=300.0)
        cleared = self.cli("clear", "--keep-pinned", "--json")
        self.assertEqual(cleared.returncode, 0)
        self.assertEqual(json.loads(cleared.stdout.decode("utf-8"))["deleted"], 1)
        self.assertEqual(ClipStore(self.db_path).stats()["total"], 1)

        missing = self.cli("show", "999")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("记录不存在", missing.stderr.decode("utf-8", "replace"))

    def test_cli_text_output(self) -> None:
        ClipStore(self.db_path).capture_text("hello world", now=1700000000.0)
        listed = self.cli("list")
        self.assertEqual(listed.returncode, 0)
        out = listed.stdout.decode("utf-8")
        self.assertIn("#1", out)
        self.assertIn("hello world", out)
        status = self.cli("status")
        self.assertEqual(status.returncode, 0)
        self.assertIn("剪贴板后端", status.stdout.decode("utf-8"))

    def test_cli_files_and_image(self) -> None:
        store = ClipStore(self.db_path)
        png = make_test_png(6, 4)
        files_item = store.capture_content(files_content(["C:\\a.txt", "D:\\b.png"]))["item"]
        image_item = store.capture_content(image_content(png, 6, 4))["item"]
        assert files_item is not None and image_item is not None
        files_id, image_id = int(files_item["id"]), int(image_item["id"])

        listed = self.cli("list")
        self.assertEqual(listed.returncode, 0)
        out = listed.stdout.decode("utf-8")
        self.assertIn("文件", out)
        self.assertIn("图片", out)

        shown_files = self.cli("show", str(files_id))
        self.assertEqual(shown_files.returncode, 0)
        self.assertEqual(shown_files.stdout.decode("utf-8").replace("\r\n", "\n"),
                         "C:\\a.txt\nD:\\b.png\n")
        shown_image = self.cli("show", str(image_id))
        self.assertEqual(shown_image.returncode, 0)
        self.assertIn("6×4", shown_image.stdout.decode("utf-8"))

        out_png = os.path.join(self.tmp, "export.png")
        exported = self.cli("show", str(image_id), "-o", out_png)
        self.assertEqual(exported.returncode, 0, exported.stderr.decode("utf-8", "replace"))
        with open(out_png, "rb") as fp:
            self.assertEqual(fp.read(), png)

        status = self.cli("status", "--json")
        self.assertEqual(status.returncode, 0)
        status_data = json.loads(status.stdout.decode("utf-8"))
        self.assertEqual(status_data["stats"]["kinds"], {"text": 0, "files": 1, "image": 1})


class TestClipWsgi(ClipTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.module = load_wsgi_app()
        self.app = self.module.app
        self.backend = FakeBackend("clip wsgi")
        original = clip_util.create_backend
        self.addCleanup(setattr, clip_util, "create_backend", original)
        clip_util.create_backend = lambda: self.backend
        self.module.create_backend = lambda: self.backend  # type: ignore[assignment]

    def test_list_scan_pin_copy_delete(self) -> None:
        res = wsgi_call(self.app, "GET")
        self.assertTrue(res["success"])
        self.assertEqual(res["data"]["total"], 0)
        self.assertIn("stats", res["data"])
        self.assertIn("daemon_running", res["data"])

        res = wsgi_call(self.app, "POST", body={"action": "scan"})
        self.assertTrue(res["success"], res)
        self.assertEqual(res["data"]["result"]["status"], "added")
        item_id = res["data"]["result"]["item"]["id"]

        res = wsgi_call(self.app, "GET", query="q=wsgi")
        self.assertEqual(res["data"]["total"], 1)

        res = wsgi_call(self.app, "POST", body={"action": "pin", "id": item_id, "pinned": True})
        self.assertTrue(res["success"])
        self.assertTrue(res["data"]["item"]["pin"])

        self.backend.text = "second"
        wsgi_call(self.app, "POST", body={"action": "scan"})
        res = wsgi_call(self.app, "POST", body={"action": "copy", "id": item_id})
        self.assertTrue(res["success"], res)
        self.assertEqual(self.backend.written, ["clip wsgi"])

        res = wsgi_call(self.app, "GET", query="id=%d" % item_id)
        self.assertEqual(res["data"]["item"]["text"], "clip wsgi")

        res = wsgi_call(self.app, "POST", body={"action": "config", "interval": 3})
        self.assertTrue(res["success"])
        self.assertEqual(res["data"]["config"]["interval"], 3)
        self.assertEqual(res["data"]["stats"]["total"], 2)

        res = wsgi_call(self.app, "POST", body={"action": "delete", "id": item_id})
        self.assertTrue(res["success"])
        res = wsgi_call(self.app, "POST", body={"action": "clear", "keep_pinned": True})
        self.assertTrue(res["success"])
        self.assertEqual(res["data"]["deleted"], 1)

        res = wsgi_call(self.app, "POST", body={"action": "unknown"})
        self.assertFalse(res["success"])
        self.assertIn("未知操作", res["message"])

    def test_local_only_and_bad_input(self) -> None:
        res = wsgi_call(self.app, "GET", remote="10.0.0.8")
        self.assertFalse(res["success"])
        self.assertEqual(str(res["code"]), "403")
        res = wsgi_call(self.app, "POST", body={"action": "pin", "id": 999})
        self.assertFalse(res["success"])
        res = wsgi_call(self.app, "GET", query="id=999")
        self.assertFalse(res["success"])

    def test_request_body_too_large(self) -> None:
        raw = json.dumps({"action": "scan", "pad": "x" * (clip_util.MAX_REQUEST_BYTES + 100)}).encode("utf-8")
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": "POST",
            "PATH_INFO": "/api/clip",
            "QUERY_STRING": "",
            "CONTENT_LENGTH": str(len(raw)),
            "CONTENT_TYPE": "application/json",
            "wsgi.input": io.BytesIO(raw),
            "REMOTE_ADDR": "127.0.0.1",
            "REMOTE_PORT": 12345,
        }
        status, _, payload = run_wsgi(self.app, environ)
        self.assertEqual(status, 413)
        self.assertIn("请求体过大", json.loads(payload.decode("utf-8"))["message"])

    def test_raw_image_and_kind_filter(self) -> None:
        png = make_test_png(6, 4)
        added = self.store.capture_content(image_content(png, 6, 4))
        assert added["item"] is not None
        item_id = int(added["item"]["id"])
        self.store.capture_text("plain text")
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": "GET",
            "PATH_INFO": "/api/clip",
            "QUERY_STRING": "id=%d&raw=1" % item_id,
            "CONTENT_LENGTH": "0",
            "wsgi.input": io.BytesIO(b""),
            "REMOTE_ADDR": "127.0.0.1",
            "REMOTE_PORT": 12345,
        }
        status, headers, payload = run_wsgi(self.app, environ)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertEqual(payload, png)
        res = wsgi_call(self.app, "GET", query="kind=image")
        self.assertTrue(res["success"])
        self.assertEqual(res["data"]["total"], 1)
        self.assertEqual(res["data"]["items"][0]["kind"], "image")
        res = wsgi_call(self.app, "GET", query="id=%d&raw=1" % (item_id + 1))
        self.assertFalse(res["success"])


if __name__ == "__main__":
    unittest.main()
