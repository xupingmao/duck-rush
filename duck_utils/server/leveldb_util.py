# -*- coding: utf-8 -*-
"""LevelDB 共享数据层：供 Web 界面与 CLI 共用的安全访问封装。

基于 ``duck_leveldb.LevelDB``（ctypes / plyvel 后端），每次请求短打开并立即关闭，
避免长期持有 LevelDB 文件锁导致 CLI 无法访问同一数据库。

所有外部输入均有明确上限，集中定义在文件顶部 ``MAX_*`` 常量中。
最近打开的数据库列表保存在 ``~/.duck-rush/data/duck-leveldb/recent.json``。
"""

import json
import os
import re
import tempfile
import threading
from typing import Any, Dict, List, Optional, Tuple

from duck_utils.os_util import get_command_data_dir

COMMAND_NAME = "duck-leveldb"
RECENT_FILENAME = "recent.json"
ROOT_ENV = "DUCK_LEVELDB_ROOT"

MAX_KEY_BYTES = 4096                 # 单个 key 字节上限
MAX_VALUE_BYTES = 1024 * 1024        # 单个 value 字节上限（1 MB）
MAX_PATH_BYTES = 4096                # 数据库目录路径长度上限
MAX_PATTERN_BYTES = 1024             # 前缀/正则模式长度上限
MAX_SCAN_ROWS = 2000                 # 单次扫描最多遍历的条目数
MAX_BROWSE_ENTRIES = 500             # 目录浏览最多返回条目数
MAX_RECENT = 20                      # 最近数据库条数上限
MIN_LIST_LIMIT = 1
MAX_LIST_LIMIT = 200
DEFAULT_LIST_LIMIT = 50

SUPPORTED_ENCODINGS: Tuple[str, ...] = ("utf-8", "hex", "latin-1")
DEFAULT_ENCODING = "utf-8"

_OPEN_LOCK = threading.RLock()


class LeveldbError(Exception):
    """LevelDB 路径、参数或读写错误。"""


def normalize_encoding(value: Any) -> str:
    """校验并返回受支持的编码名。"""
    name = str(value or DEFAULT_ENCODING).strip().lower().replace("_", "-")
    if name not in SUPPORTED_ENCODINGS:
        raise LeveldbError("不支持的编码: %s（可选 %s）" %
                           (value, "/".join(SUPPORTED_ENCODINGS)))
    return name


def clamp_int(value: Any, default: int, low: int, high: int) -> int:
    """把用户传入的整数夹逼到 [low, high]。"""
    if value is None or str(value).strip() == "":
        return default
    try:
        num = int(value)
    except (TypeError, ValueError) as exc:
        raise LeveldbError("整数参数无效: %s" % value) from exc
    return max(low, min(high, num))


def _allowed_root() -> Optional[str]:
    raw = os.environ.get(ROOT_ENV, "").strip()
    if not raw:
        return None
    return os.path.realpath(os.path.abspath(os.path.expanduser(raw)))


def resolve_db_path(path: Any, create: bool = False) -> str:
    """规范化数据库目录路径并做越界/类型校验。

    若设置了 ``DUCK_LEVELDB_ROOT``，则只允许访问该根目录内的目录。
    """
    raw = str(path or "").strip()
    if not raw:
        raise LeveldbError("缺少数据库目录路径")
    if len(raw.encode("utf-8")) > MAX_PATH_BYTES:
        raise LeveldbError("路径超过 %d 字节上限" % MAX_PATH_BYTES)
    full = os.path.abspath(os.path.expanduser(raw))
    real = os.path.realpath(full)
    root = _allowed_root()
    if root and real != root and not real.startswith(root + os.sep):
        raise LeveldbError("路径超出允许的根目录: %s" % root)
    if os.path.dirname(full) == full:
        raise LeveldbError("不允许直接打开磁盘根目录")
    if os.path.exists(full) and not os.path.isdir(full):
        raise LeveldbError("路径不是目录: %s" % full)
    if not os.path.isdir(full):
        if not create:
            raise LeveldbError("数据库目录不存在: %s" % full)
        try:
            os.makedirs(full, exist_ok=True)
        except OSError as exc:
            raise LeveldbError("无法创建目录: %s" % exc) from exc
    return full


def is_leveldb_dir(path: str) -> bool:
    """通过 CURRENT 文件判断目录是否为 LevelDB 数据库。"""
    try:
        return os.path.isfile(os.path.join(path, "CURRENT"))
    except OSError:
        return False


def encode_text(text: Any, encoding: str = DEFAULT_ENCODING) -> bytes:
    """按指定编码把输入文本转换为 bytes。"""
    encoding = normalize_encoding(encoding)
    raw = "" if text is None else str(text)
    try:
        if encoding == "utf-8":
            return raw.encode("utf-8")
        if encoding == "latin-1":
            return raw.encode("latin-1")
        compact = raw.replace(" ", "").replace("\n", "")
        if len(compact) % 2 != 0:
            raise LeveldbError("HEX 内容必须是偶数个十六进制字符")
        return bytes.fromhex(compact)
    except (UnicodeError, ValueError) as exc:
        raise LeveldbError("按 %s 编码失败: %s" % (encoding, exc)) from exc


def decode_bytes(raw: bytes, encoding: str = DEFAULT_ENCODING) -> Dict[str, Any]:
    """解码字节为可展示文本，同时保留 HEX 形式与二进制标记。"""
    encoding = normalize_encoding(encoding)
    hex_text = raw.hex()
    if encoding == "hex":
        text, binary = hex_text, False
    elif encoding == "utf-8":
        try:
            text, binary = raw.decode("utf-8"), False
        except UnicodeDecodeError:
            text, binary = hex_text, True
    else:
        text, binary = raw.decode("latin-1"), False
    return {
        "text": text,
        "hex": hex_text,
        "size": len(raw),
        "binary": binary,
    }


def _validate_bytes(raw: bytes, label: str, limit: int) -> None:
    if len(raw) > limit:
        raise LeveldbError("%s 超过 %d 字节上限（当前 %d 字节）" %
                           (label, limit, len(raw)))


def _compile_pattern(value: Any, label: str) -> Optional[re.Pattern]:
    text = str(value or "")
    if not text:
        return None
    if len(text.encode("utf-8")) > MAX_PATTERN_BYTES:
        raise LeveldbError("%s 超过 %d 字节上限" % (label, MAX_PATTERN_BYTES))
    try:
        return re.compile(text)
    except re.error as exc:
        raise LeveldbError("%s 正则表达式无效: %s" % (label, exc)) from exc


def browse_dir(path: Optional[str] = None) -> Dict[str, Any]:
    """列出目录中的子目录，标注哪些是 LevelDB 数据库，供 Web 端选择。"""
    raw = str(path or "").strip()
    full = resolve_db_path(raw) if raw else os.path.abspath(os.path.expanduser("~"))
    try:
        names = os.listdir(full)
    except OSError as exc:
        raise LeveldbError("无法读取目录: %s" % exc) from exc
    entries: List[Dict[str, Any]] = []
    for name in sorted(names, key=lambda n: n.lower()):
        if len(entries) >= MAX_BROWSE_ENTRIES:
            break
        if name.startswith("."):
            continue
        child = os.path.join(full, name)
        try:
            if not os.path.isdir(child):
                continue
            stat = os.stat(child)
        except OSError:
            continue
        entries.append({
            "name": name,
            "path": child,
            "is_dir": True,
            "is_leveldb": is_leveldb_dir(child),
            "mtime": stat.st_mtime,
        })
    entries.sort(key=lambda e: (not e["is_leveldb"], e["name"].lower()))
    parent = os.path.dirname(full)
    return {
        "dir": full,
        "parent": parent if parent != full else "",
        "entries": entries,
        "truncated": len(names) > MAX_BROWSE_ENTRIES,
        "max_entries": MAX_BROWSE_ENTRIES,
    }


def get_recent_path() -> str:
    return os.path.join(get_command_data_dir(COMMAND_NAME), RECENT_FILENAME)


def list_recent() -> List[Dict[str, Any]]:
    """读取最近打开的数据库列表，自动清理已不存在的目录。"""
    path = get_recent_path()
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fp:
            raw = json.load(fp)
        items = raw.get("items", []) if isinstance(raw, dict) else []
    except (OSError, ValueError):
        return []
    if not isinstance(items, list):
        return []
    result: List[Dict[str, Any]] = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        db_path = str(item.get("path") or "")
        if not db_path or db_path in seen or not os.path.isdir(db_path):
            continue
        seen.add(db_path)
        result.append({"path": db_path, "mtime": item.get("mtime")})
        if len(result) >= MAX_RECENT:
            break
    return result


def _write_recent(items: List[Dict[str, Any]]) -> None:
    path = get_recent_path()
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".recent-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump({"items": items}, fp, ensure_ascii=False)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def add_recent(path: Any) -> List[Dict[str, Any]]:
    """把数据库目录添加到最近列表头部（去重、原子写入）。"""
    full = resolve_db_path(path)
    items = [{"path": full, "mtime": os.path.getmtime(full)}]
    for item in list_recent():
        if item["path"] != full:
            items.append(item)
        if len(items) >= MAX_RECENT:
            break
    _write_recent(items)
    return items


def clear_recent() -> List[Dict[str, Any]]:
    """清空最近数据库列表。"""
    _write_recent([])
    return []


class LevelDBStore:
    """单次请求的 LevelDB 访问封装：打开 -> 操作 -> 关闭。"""

    def __init__(self, path: Any, create: bool = False) -> None:
        self.path = resolve_db_path(path, create=create)
        self.create = create
        self.is_leveldb = True if create else is_leveldb_dir(self.path)
        if not self.is_leveldb:
            raise LeveldbError("不是有效的 LevelDB 数据库目录（缺少 CURRENT 文件）: %s" %
                               self.path)

    def _open(self) -> Any:
        try:
            from duck_leveldb import LevelDB  # type: ignore[import-untyped]
        except ImportError as exc:
            raise LeveldbError("请先安装 duck_leveldb: pip install duck_leveldb") from exc
        with _OPEN_LOCK:
            try:
                db = LevelDB(self.path, self.create)
                self.is_leveldb = is_leveldb_dir(self.path)
                return db
            except Exception as exc:
                raise LeveldbError("打开 LevelDB 失败（目录可能被其他进程占用或不是有效数据库）: %s" %
                                   exc) from exc

    def get(self,
            key: Any,
            encoding: str = DEFAULT_ENCODING,
            key_encoding: str = DEFAULT_ENCODING) -> Dict[str, Any]:
        """读取单个 key；不存在时返回 ``found: False``。"""
        encoding = normalize_encoding(encoding)
        key_encoding = normalize_encoding(key_encoding)
        key_bytes = encode_text(key, key_encoding)
        _validate_bytes(key_bytes, "key", MAX_KEY_BYTES)
        db = self._open()
        try:
            raw = db.get(key_bytes)
        except Exception as exc:
            raise LeveldbError("读取失败: %s" % exc) from exc
        finally:
            db.close()
        if raw is None:
            return {"found": False, "path": self.path, "encoding": encoding}
        decoded = decode_bytes(raw, encoding)
        key_decoded = decode_bytes(key_bytes, key_encoding)
        return {
            "found": True,
            "path": self.path,
            "encoding": encoding,
            "key_encoding": key_encoding,
            "key": key_decoded["text"],
            "key_hex": key_bytes.hex(),
            "value": decoded["text"],
            "value_hex": decoded["hex"],
            "value_size": decoded["size"],
            "binary": decoded["binary"],
        }

    def put(self,
            key: Any,
            value: Any,
            encoding: str = DEFAULT_ENCODING,
            key_encoding: str = DEFAULT_ENCODING) -> Dict[str, Any]:
        """写入一个 key-value；key 与 value 可分别指定编码。"""
        encoding = normalize_encoding(encoding)
        key_encoding = normalize_encoding(key_encoding)
        key_bytes = encode_text(key, key_encoding)
        value_bytes = encode_text(value, encoding)
        _validate_bytes(key_bytes, "key", MAX_KEY_BYTES)
        _validate_bytes(value_bytes, "value", MAX_VALUE_BYTES)
        db = self._open()
        try:
            db.put(key_bytes, value_bytes)
        except Exception as exc:
            raise LeveldbError("写入失败: %s" % exc) from exc
        finally:
            db.close()
        return {"path": self.path, "key": str(key), "key_hex": key_bytes.hex(),
                "value_size": len(value_bytes), "encoding": encoding,
                "key_encoding": key_encoding}

    def delete(self,
               key: Any,
               encoding: str = DEFAULT_ENCODING,
               key_encoding: str = DEFAULT_ENCODING) -> Dict[str, Any]:
        """删除一个 key（LevelDB 删除不存在的 key 也不会报错）。"""
        normalize_encoding(encoding)
        key_encoding = normalize_encoding(key_encoding)
        key_bytes = encode_text(key, key_encoding)
        _validate_bytes(key_bytes, "key", MAX_KEY_BYTES)
        db = self._open()
        try:
            db.delete(key_bytes)
        except Exception as exc:
            raise LeveldbError("删除失败: %s" % exc) from exc
        finally:
            db.close()
        return {"path": self.path, "key": str(key), "deleted": True}

    def scan(self,
             prefix: Any = "",
             key_regex: Any = "",
             value_regex: Any = "",
             offset: Any = 0,
             limit: Any = DEFAULT_LIST_LIMIT,
             encoding: str = DEFAULT_ENCODING,
             key_encoding: str = DEFAULT_ENCODING) -> Dict[str, Any]:
        """按键有序扫描，支持前缀快速定位、正则过滤与分页。"""
        encoding = normalize_encoding(encoding)
        key_encoding = normalize_encoding(key_encoding)
        offset = clamp_int(offset, 0, 0, MAX_SCAN_ROWS)
        limit = clamp_int(limit, DEFAULT_LIST_LIMIT, MIN_LIST_LIMIT, MAX_LIST_LIMIT)
        prefix_text = str(prefix or "")
        prefix_bytes = encode_text(prefix_text, key_encoding)
        _validate_bytes(prefix_bytes, "前缀", MAX_KEY_BYTES)
        key_pattern = _compile_pattern(key_regex, "key 正则")
        value_pattern = _compile_pattern(value_regex, "value 正则")

        db = self._open()
        items: List[Dict[str, Any]] = []
        scanned = 0
        matched = 0
        truncated = False
        has_more = False
        try:
            with db.iterator() as it:
                if prefix_bytes:
                    it.seek(prefix_bytes)
                else:
                    it.seek_to_first()
                while it.valid() and scanned < MAX_SCAN_ROWS:
                    k = it.key()
                    v = it.value()
                    scanned += 1
                    if prefix_bytes and not k.startswith(prefix_bytes):
                        break
                    kd = decode_bytes(k, key_encoding)
                    vd = decode_bytes(v, encoding)
                    if key_pattern and not key_pattern.search(kd["text"]):
                        it.next()
                        continue
                    if value_pattern and not value_pattern.search(vd["text"]):
                        it.next()
                        continue
                    if matched >= offset and len(items) < limit:
                        items.append({
                            "key": kd["text"],
                            "key_hex": kd["hex"],
                            "value": vd["text"],
                            "value_hex": vd["hex"],
                            "value_size": vd["size"],
                            "key_size": kd["size"],
                            "binary": vd["binary"],
                        })
                    matched += 1
                    it.next()
                if scanned >= MAX_SCAN_ROWS and it.valid():
                    # 仅当仍有匹配前缀的后续数据时才视为截断
                    truncated = not prefix_bytes or it.key().startswith(prefix_bytes)
                has_more = truncated or matched > offset + len(items)
        except Exception as exc:
            raise LeveldbError("扫描失败: %s" % exc) from exc
        finally:
            db.close()

        return {
            "path": self.path,
            "encoding": encoding,
            "key_encoding": key_encoding,
            "items": items,
            "total": matched,
            "offset": offset,
            "limit": limit,
            "scanned": scanned,
            "truncated": truncated,
            "has_more": has_more,
            "max_scan_rows": MAX_SCAN_ROWS,
            "prefix": prefix_text,
            "key_regex": str(key_regex or ""),
            "value_regex": str(value_regex or ""),
        }

    def stats(self) -> Dict[str, Any]:
        """统计条目数与体积；超过 MAX_SCAN_ROWS 时标记 truncated。"""
        db = self._open()
        count = 0
        key_bytes = 0
        value_bytes = 0
        truncated = False
        try:
            with db.iterator() as it:
                it.seek_to_first()
                while it.valid() and count < MAX_SCAN_ROWS:
                    key_bytes += len(it.key())
                    value_bytes += len(it.value())
                    count += 1
                    it.next()
                if count >= MAX_SCAN_ROWS and it.valid():
                    truncated = True
        except Exception as exc:
            raise LeveldbError("统计失败: %s" % exc) from exc
        finally:
            db.close()
        return {
            "path": self.path,
            "is_leveldb": self.is_leveldb,
            "count": count,
            "key_bytes": key_bytes,
            "value_bytes": value_bytes,
            "total_bytes": key_bytes + value_bytes,
            "truncated": truncated,
            "max_scan_rows": MAX_SCAN_ROWS,
        }
