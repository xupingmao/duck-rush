# -*- coding: utf-8 -*-
"""duck-dict 共享数据层：供 ``duck-dict`` CLI 与 Web 界面共用。

每个 key 对应一个字符串列表，以紧凑 JSONL（每行 ``{"key":..., "values":[...]}``）
持久化到 ``~/.duck-rush/data/duck-dict/dict.jsonl``，并支持 ``DUCK_DICT_FILE``
覆盖路径与旧仓库位置 ``data/dict/dict.jsonl`` 的一次性迁移。

写入采用临时文件 + ``os.replace`` 原子替换，避免并发读写入损坏文件；
所有公开方法按 UTF-8 字节数限制 key/value 大小，仅依赖 Python 标准库。
"""

import json
import os
import re
import shutil
from typing import Any, Dict, List, Optional, Sequence

from duck_utils.os_util import get_command_data_dir

COMMAND_NAME: str = "duck-dict"
DATA_FILENAME: str = "dict.jsonl"
DICT_FILE_ENV: str = "DUCK_DICT_FILE"
REPO_ROOT: str = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LEGACY_DICT_PATH: str = os.path.join(REPO_ROOT, "data", "dict", "dict.jsonl")

MAX_KEY_BYTES: int = 1024
MAX_VALUE_BYTES: int = 64 * 1024
MAX_KEYS: int = 50000
MAX_VALUES_PER_KEY: int = 5000


class DictError(Exception):
    """字典读写或参数校验错误。"""


def get_dict_dir() -> str:
    """返回 duck-dict 命令专属数据目录 ``~/.duck-rush/data/duck-dict``。"""
    return get_command_data_dir(COMMAND_NAME)


def get_dict_path() -> str:
    """返回字典数据文件路径，首次使用时从旧仓库位置迁移历史数据。"""
    custom = os.environ.get(DICT_FILE_ENV, "").strip()
    if custom:
        return os.path.abspath(os.path.expanduser(custom))
    target = os.path.join(get_dict_dir(), DATA_FILENAME)
    if not os.path.exists(target) and os.path.isfile(LEGACY_DICT_PATH):
        try:
            shutil.copy2(LEGACY_DICT_PATH, target)
        except OSError:
            # 复制失败不阻断启动；下一次仍会重试
            pass
    return target


def _validate_key(key: Any) -> str:
    if not isinstance(key, str):
        raise DictError("key 必须是字符串")
    if not key.strip():
        raise DictError("key 不能为空")
    if "\n" in key or "\r" in key or "\x00" in key:
        raise DictError("key 包含非法字符")
    if len(key.encode("utf-8")) > MAX_KEY_BYTES:
        raise DictError("key 超过 %d 字节上限" % MAX_KEY_BYTES)
    return key


def _validate_values(values: Sequence[Any]) -> List[str]:
    items = ["" if v is None else str(v) for v in values]
    if len(items) > MAX_VALUES_PER_KEY:
        raise DictError("单个 key 最多允许 %d 条值" % MAX_VALUES_PER_KEY)
    for item in items:
        if len(item.encode("utf-8")) > MAX_VALUE_BYTES:
            raise DictError("单条值超过 %d 字节上限" % MAX_VALUE_BYTES)
    return items


def normalize_values(values: Any) -> List[str]:
    """归一化接口传入的 values：允许字符串列表或单个字符串。"""
    if isinstance(values, str):
        raw = [values]
    elif isinstance(values, list):
        raw = values
    else:
        raise DictError("values 必须是字符串数组")
    return _validate_values(raw)


class DictStore:
    """键值字典的 JSONL 持久化层，每个 key 对应一个字符串列表。"""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or get_dict_path()

    def _ensure_dir(self) -> None:
        d = os.path.dirname(self.path)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)

    def load(self) -> Dict[str, List[str]]:
        """逐行读取 JSONL, 规整为 {key: [str, ...]} 形式, 跳过空行与损坏行。"""
        if not os.path.exists(self.path):
            return {}
        result: Dict[str, List[str]] = {}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    k = obj.get("key")
                    v = obj.get("values", [])
                    if not isinstance(k, str) or not k:
                        continue
                    if isinstance(v, list):
                        result[k] = [str(x) for x in v]
                    else:
                        result[k] = [str(v)]
        except OSError:
            return {}
        return result

    def save(self, data: Dict[str, List[str]]) -> None:
        """整体写回为紧凑 JSONL(每行一条, 无缩进, 先写临时文件再原子替换)。"""
        if len(data) > MAX_KEYS:
            raise DictError("key 总数超过 %d 上限" % MAX_KEYS)
        for k, v in data.items():
            _validate_key(k)
            _validate_values(v)
        self._ensure_dir()
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for k, v in data.items():
                entry = {"key": k, "values": v}
                f.write(json.dumps(entry, ensure_ascii=False,
                                   separators=(",", ":")) + "\n")
        os.replace(tmp, self.path)

    def get(self, key: str) -> Optional[List[str]]:
        return self.load().get(key)

    def set_replace(self, key: str, values: Sequence[Any]) -> int:
        """update 模式: 用 values 覆盖该 key。"""
        k = _validate_key(key)
        items = _validate_values(values)
        data = self.load()
        data[k] = items
        self.save(data)
        return len(data[k])

    def append(self, key: str, values: Sequence[Any]) -> int:
        """append 模式: 在 key 的列表末尾追加 values。"""
        k = _validate_key(key)
        items = _validate_values(values)
        data = self.load()
        data.setdefault(k, []).extend(items)
        self.save(data)
        return len(data[k])

    def set_item(self, key: str, index: int, value: Any) -> int:
        """替换 key 下第 index 条值（index 从 0 开始），返回该 key 的值总数。"""
        data = self.load()
        items = data.get(key)
        if items is None:
            raise DictError("未找到 key: %s" % key)
        if not isinstance(index, int) or index < 0 or index >= len(items):
            raise DictError("索引越界: %s 共 %d 条" % (key, len(items)))
        items[index] = _validate_values([value])[0]
        self.save(data)
        return len(items)

    def rename(self, key: str, new_key: str) -> bool:
        """重命名 key，保持原有顺序；目标 key 已存在时报错。"""
        old = _validate_key(key)
        new = _validate_key(new_key)
        data = self.load()
        if old not in data:
            return False
        if old == new:
            return True
        if new in data:
            raise DictError("目标 key 已存在: %s" % new)
        rebuilt: Dict[str, List[str]] = {}
        for k, v in data.items():
            rebuilt[new if k == old else k] = v
        self.save(rebuilt)
        return True

    def remove(self, key: str) -> bool:
        data = self.load()
        if key in data:
            data.pop(key)
            self.save(data)
            return True
        return False

    def remove_item(self, key: str, index: int) -> bool:
        data = self.load()
        items = data.get(key)
        if not items or index < 0 or index >= len(items):
            return False
        items.pop(index)
        self.save(data)
        return True

    def items(self) -> List[Dict[str, Any]]:
        """按 key 排序返回全部条目。"""
        data = self.load()
        return [{"key": k, "values": data[k]} for k in sorted(data.keys())]

    def search(self, pattern: str, mode: str = "auto") -> List[Dict[str, Any]]:
        """按 key 搜索；mode 支持 auto(正则失败退化为子串)、regex、contains。"""
        data = self.load()
        text = str(pattern or "")
        if mode == "contains":
            return [{"key": k, "values": v} for k, v in sorted(data.items()) if text in k]
        try:
            rx = re.compile(text)
        except re.error as exc:
            if mode == "regex":
                raise DictError("正则表达式无效: %s" % exc) from exc
            return [{"key": k, "values": v} for k, v in sorted(data.items()) if text in k]
        return [{"key": k, "values": v} for k, v in sorted(data.items())
                if rx.search(k) is not None]

    def keys(self) -> List[str]:
        return sorted(self.load().keys())
