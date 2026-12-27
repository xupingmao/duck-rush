# -*- coding: utf-8 -*-
"""生词本共享数据层：供 ``duck-vocab`` CLI 与 Web 界面共用。

记录以 JSONL（每行一条生词）持久化到 ``~/.duck-rush/data/duck-vocab/vocab.jsonl``，
支持 ``DUCK_VOCAB_FILE`` 覆盖路径。写入采用临时文件 + ``os.replace`` 原子替换，
避免并发读写入损坏文件；所有公开方法按 UTF-8 字节数限制字段与文件规模，
仅依赖 Python 标准库。
"""

import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from duck_utils.os_util import get_command_data_dir

COMMAND_NAME: str = "duck-vocab"
DATA_FILENAME: str = "vocab.jsonl"
VOCAB_FILE_ENV: str = "DUCK_VOCAB_FILE"

# 资源限额（字节 / 条目数），读取前先验后读，避免外部数据导致无界内存占用
MAX_FILE_BYTES: int = 10 * 1024 * 1024
MAX_ENTRIES: int = 50000
MAX_WORD_BYTES: int = 512
MAX_TEXT_BYTES: int = 8 * 1024
MAX_TAGS: int = 20
MAX_TAG_BYTES: int = 128
UPDATABLE_FIELDS = ("word", "meaning", "example", "note", "tags", "mastered")


class VocabError(Exception):
    """生词本读写或参数校验错误。"""


@dataclass
class VocabEntry:
    """一条生词记录。"""

    word: str
    meaning: str = ""
    example: str = ""
    note: str = ""
    tags: List[str] = field(default_factory=list)
    mastered: bool = False
    review_count: int = 0
    created_time: float = 0.0
    id: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "word": self.word,
            "meaning": self.meaning,
            "example": self.example,
            "note": self.note,
            "tags": list(self.tags),
            "mastered": self.mastered,
            "review_count": self.review_count,
            "created_time": self.created_time,
        }

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "VocabEntry":
        raw_tags = d.get("tags") or []
        if isinstance(raw_tags, str):
            # 兼容旧格式: 标签以逗号拼接成字符串
            raw_tags = [t for t in raw_tags.split(",") if t]
        return VocabEntry(
            id=int(d.get("id", 0) or 0),
            word=str(d.get("word", "") or ""),
            meaning=str(d.get("meaning", "") or ""),
            example=str(d.get("example", "") or ""),
            note=str(d.get("note", "") or ""),
            tags=[str(t) for t in raw_tags],
            mastered=bool(d.get("mastered", False)),
            review_count=int(d.get("review_count", 0) or 0),
            created_time=float(d.get("created_time", 0.0) or 0.0),
        )


def get_vocab_dir() -> str:
    """返回 duck-vocab 命令专属数据目录 ``~/.duck-rush/data/duck-vocab``。"""
    return get_command_data_dir(COMMAND_NAME)


def get_vocab_path() -> str:
    """返回生词本数据文件路径，支持 ``DUCK_VOCAB_FILE`` 覆盖。"""
    custom = os.environ.get(VOCAB_FILE_ENV, "").strip()
    if custom:
        return os.path.abspath(os.path.expanduser(custom))
    return os.path.join(get_vocab_dir(), DATA_FILENAME)


def _check_text(value: Any, name: str, max_bytes: int, allow_empty: bool = True) -> str:
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value
    else:
        raise VocabError("%s 必须是字符串" % name)
    if not allow_empty and not text.strip():
        raise VocabError("%s 不能为空" % name)
    if "\n" in text or "\r" in text or "\x00" in text:
        raise VocabError("%s 包含非法字符" % name)
    if len(text.encode("utf-8")) > max_bytes:
        raise VocabError("%s 超过 %d 字节上限" % (name, max_bytes))
    return text


def normalize_tags(value: Any) -> List[str]:
    """归一化标签：允许字符串数组或中英文逗号分隔字符串，校验数量与长度。"""
    if value is None:
        raw: List[Any] = []
    elif isinstance(value, str):
        raw = re.split(r"[,，]", value)
    elif isinstance(value, list):
        raw = value
    else:
        raise VocabError("tags 必须是字符串数组或逗号分隔的字符串")
    result: List[str] = []
    for item in raw:
        if item is None:
            continue
        if not isinstance(item, str):
            raise VocabError("标签必须是字符串")
        tag = item.strip()
        if not tag:
            continue
        _check_text(tag, "标签", MAX_TAG_BYTES, allow_empty=False)
        if tag not in result:
            result.append(tag)
    if len(result) > MAX_TAGS:
        raise VocabError("单个生词最多允许 %d 个标签" % MAX_TAGS)
    return result


def _validate_entry(entry: VocabEntry) -> None:
    entry.word = _check_text(entry.word, "单词", MAX_WORD_BYTES, allow_empty=False).strip()
    entry.meaning = _check_text(entry.meaning, "释义", MAX_TEXT_BYTES)
    entry.example = _check_text(entry.example, "例句", MAX_TEXT_BYTES)
    entry.note = _check_text(entry.note, "笔记", MAX_TEXT_BYTES)
    entry.tags = normalize_tags(entry.tags)


class VocabStore:
    """生词本的 JSONL 持久化层。"""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or get_vocab_path()

    def _ensure_dir(self) -> None:
        d = os.path.dirname(self.path)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)

    def _check_size(self) -> None:
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return
        if size > MAX_FILE_BYTES:
            raise VocabError("生词本文件超过 %d 字节上限" % MAX_FILE_BYTES)

    def _read_all(self) -> List[VocabEntry]:
        """读取全部记录，跳过空行与损坏行。"""
        self._check_size()
        if not os.path.exists(self.path):
            return []
        result: List[VocabEntry] = []
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        if not isinstance(obj, dict):
                            continue
                        result.append(VocabEntry.from_dict(obj))
                    except (ValueError, TypeError, AttributeError):
                        continue
                    if len(result) > MAX_ENTRIES:
                        raise VocabError("生词条数超过 %d 上限" % MAX_ENTRIES)
        except OSError:
            return []
        return result

    def _write_all(self, items: List[VocabEntry]) -> None:
        """整体重写文件（先校验，再临时文件 + 原子替换）。"""
        if len(items) > MAX_ENTRIES:
            raise VocabError("生词条数超过 %d 上限" % MAX_ENTRIES)
        lines: List[str] = []
        total_bytes = 0
        for item in items:
            _validate_entry(item)
            line = json.dumps(item.to_dict(), ensure_ascii=False,
                              separators=(",", ":")) + "\n"
            total_bytes += len(line.encode("utf-8"))
            if total_bytes > MAX_FILE_BYTES:
                raise VocabError("生词本大小超过 %d 字节上限" % MAX_FILE_BYTES)
            lines.append(line)
        self._ensure_dir()
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(lines)
        os.replace(tmp, self.path)

    def add(self, word: str, meaning: str = "", example: str = "", note: str = "",
            tags: Optional[Sequence[Any]] = None) -> VocabEntry:
        items = self._read_all()
        new_id = max([it.id for it in items], default=0) + 1
        entry = VocabEntry(
            id=new_id,
            word=word,
            meaning=meaning,
            example=example,
            note=note,
            tags=normalize_tags(tags),
            mastered=False,
            review_count=0,
            created_time=time.time(),
        )
        _validate_entry(entry)
        items.append(entry)
        self._write_all(items)
        return entry

    def list_all(self) -> List[VocabEntry]:
        return sorted(self._read_all(), key=lambda x: x.id)

    def get_by_id(self, rid: int) -> Optional[VocabEntry]:
        for e in self._read_all():
            if e.id == rid:
                return e
        return None

    def find_by_word(self, word: str) -> List[VocabEntry]:
        """按单词字段查询（大小写不敏感、包含匹配），返回按 ID 排序的结果。"""
        q = str(word or "").lower()
        items = [e for e in self._read_all() if q in e.word.lower()]
        items.sort(key=lambda x: x.id)
        return items

    def search(self, query: str = "", tag: Optional[str] = None,
               unmastered_only: bool = False) -> List[VocabEntry]:
        """按关键词 / 标签 / 掌握状态过滤，返回按 ID 排序的结果。"""
        items = self._read_all()
        if unmastered_only:
            items = [e for e in items if not e.mastered]
        if tag:
            items = [e for e in items if tag in e.tags]
        if query:
            q = str(query).lower()
            def _match(e: VocabEntry) -> bool:
                blob = (e.word + e.meaning + e.example + e.note + ",".join(e.tags)).lower()
                return q in blob
            items = [e for e in items if _match(e)]
        items.sort(key=lambda x: x.id)
        return items

    def remove(self, rid: int) -> bool:
        items = self._read_all()
        new_items = [e for e in items if e.id != rid]
        if len(new_items) == len(items):
            return False
        self._write_all(new_items)
        return True

    def update(self, rid: int, **fields: Any) -> Optional[VocabEntry]:
        """按 ID 更新给定字段（仅修改传入的键），返回更新后的记录或 None。"""
        unknown = set(fields.keys()) - set(UPDATABLE_FIELDS)
        if unknown:
            raise VocabError("不支持的字段: %s" % ", ".join(sorted(unknown)))
        items = self._read_all()
        for e in items:
            if e.id == rid:
                for key in UPDATABLE_FIELDS:
                    if key in fields and fields[key] is not None:
                        if key == "tags":
                            setattr(e, key, normalize_tags(fields[key]))
                        elif key == "mastered":
                            setattr(e, key, bool(fields[key]))
                        elif key == "word":
                            setattr(e, key, _check_text(fields[key], "单词",
                                                        MAX_WORD_BYTES, allow_empty=False).strip())
                        else:
                            setattr(e, key, _check_text(fields[key], key, MAX_TEXT_BYTES))
                _validate_entry(e)
                self._write_all(items)
                return e
        return None

    def set_mastered(self, rid: int, value: bool) -> bool:
        items = self._read_all()
        for e in items:
            if e.id == rid:
                e.mastered = bool(value)
                if e.mastered:
                    # 掌握后清空复习计数, 重新学习时可重新累计
                    e.review_count = 0
                self._write_all(items)
                return True
        return False

    def increment_review(self, rid: int) -> bool:
        items = self._read_all()
        for e in items:
            if e.id == rid:
                e.review_count += 1
                self._write_all(items)
                return True
        return False

    def all_tags(self) -> List[Dict[str, Any]]:
        """统计所有标签及词条数（按数量倒序、名称升序）。"""
        counts: Dict[str, int] = {}
        for e in self._read_all():
            for tag in e.tags:
                counts[tag] = counts.get(tag, 0) + 1
        return [{"tag": k, "count": counts[k]} for k in
                sorted(counts.keys(), key=lambda t: (-counts[t], t))]

    def stats(self) -> Dict[str, int]:
        """返回总数、未掌握、已掌握与标签种类统计。"""
        items = self._read_all()
        mastered = sum(1 for e in items if e.mastered)
        tag_set = set()
        for e in items:
            tag_set.update(e.tags)
        return {
            "total": len(items),
            "mastered": mastered,
            "unmastered": len(items) - mastered,
            "tags": len(tag_set),
        }


# 兼容旧 CLI 中的类名
VocabDao = VocabStore
