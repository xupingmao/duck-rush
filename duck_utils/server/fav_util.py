# -*- coding: utf-8 -*-
"""duck-fav 共享数据层：供 ``duck-fav`` CLI 与 Web 界面共用。

收藏夹以紧凑 JSONL（每行 ``{"id":整数,"path":"绝对路径"}``）持久化到
``~/.duck-rush/data/duck-fav/bookmarks.jsonl``，并支持 ``DUCK_FAV_FILE``
覆盖数据文件路径（便于测试与多实例隔离）。

所有写入经 ``JsonlStore`` 的 ``atomic=True`` 整体重写或追加，保证并发场景下
不会因半写损坏文件；路径规范化、去重与 id 分配规则与 CLI 完全一致，仅依赖
Python 标准库。
"""

import os
import re
from typing import Any, Dict, List, Optional, Sequence

from duck_utils.jsonl_util import JsonlStore
from duck_utils.os_util import get_command_data_dir

COMMAND_NAME: str = "duck-fav"
DATA_FILENAME: str = "bookmarks.jsonl"
FAV_FILE_ENV: str = "DUCK_FAV_FILE"

MAX_PATH_BYTES: int = 4096
MAX_RECORDS: int = 20000
VALID_MODES: Sequence[str] = ("auto", "regex", "contains")
VALID_FILTERS: Sequence[str] = ("all", "dir", "file", "missing")


class FavError(Exception):
    """收藏夹读写或参数校验错误。"""


def get_fav_dir() -> str:
    """返回 duck-fav 命令专属数据目录 ``~/.duck-rush/data/duck-fav``。"""
    return get_command_data_dir(COMMAND_NAME)


def get_fav_path() -> str:
    """返回收藏夹数据文件路径，支持 ``DUCK_FAV_FILE`` 覆盖。"""
    custom = os.environ.get(FAV_FILE_ENV, "").strip()
    if custom:
        return os.path.abspath(os.path.expanduser(custom))
    return os.path.join(get_fav_dir(), DATA_FILENAME)


def new_store(path: Optional[str] = None) -> JsonlStore:
    """创建指向收藏夹文件的 JsonlStore。"""
    return JsonlStore(path or get_fav_path())


def fav_key(path: str) -> str:
    """去重 / 匹配键：展开 ~、规范化并统一大小写（Windows 大小写不敏感）。"""
    return os.path.normcase(os.path.abspath(os.path.expanduser(path)))


def fav_display(path: str) -> str:
    """存储用的展示路径：保留原始大小写。"""
    return os.path.abspath(os.path.expanduser(path))


def validate_path(path: Any) -> str:
    """校验单个收藏路径，返回去空白后的字符串。"""
    if not isinstance(path, str):
        raise FavError("路径必须是字符串")
    text = path.strip()
    if not text:
        raise FavError("路径不能为空")
    if "\x00" in text:
        raise FavError("路径包含非法字符")
    if len(text.encode("utf-8")) > MAX_PATH_BYTES:
        raise FavError("路径超过 %d 字节上限" % MAX_PATH_BYTES)
    return text


def normalize_paths(paths: Any) -> List[str]:
    """归一化接口传入的 paths：允许字符串列表或单个字符串。"""
    if isinstance(paths, str):
        raw: List[Any] = [paths]
    elif isinstance(paths, list):
        raw = paths
    else:
        raise FavError("paths 必须是字符串数组")
    return [validate_path(p) for p in raw]


def read_records(store: JsonlStore) -> List[Dict[str, Any]]:
    """读取全部收藏记录，并为缺少 id 的旧记录补齐顺序 id（原地写回）。"""
    recs = store.read_all()
    if any("id" not in r for r in recs):
        used: set = set()
        nxt = 1
        for r in recs:
            rid = r.get("id")
            if isinstance(rid, int):
                used.add(rid)
        for r in recs:
            if "id" not in r:
                while nxt in used:
                    nxt += 1
                r["id"] = nxt
                used.add(nxt)
        store.write_all(recs, atomic=True)
    return recs


def next_id(recs: Sequence[Dict[str, Any]]) -> int:
    """在已有记录基础上返回下一个未被占用的整型 id。"""
    used = set(r.get("id") for r in recs if isinstance(r.get("id"), int))
    nxt = 1
    while nxt in used:
        nxt += 1
    return nxt


def add_paths(store: JsonlStore, paths: Sequence[str]) -> List[Dict[str, Any]]:
    """收藏一个或多个路径，按规范化绝对路径去重；返回实际新增的记录。"""
    recs = read_records(store)
    existing = set(fav_key(str(r.get("path", ""))) for r in recs)
    nxt = next_id(recs)
    added: List[Dict[str, Any]] = []
    for p in paths:
        key = fav_key(p)
        if key in existing:
            continue
        disp = fav_display(p)
        if len(recs) + len(added) >= MAX_RECORDS:
            raise FavError("收藏总数超过 %d 上限" % MAX_RECORDS)
        record = {"id": nxt, "path": disp}
        store.append(record)
        added.append(record)
        existing.add(key)
        nxt += 1
    return added


def remove_records(
    store: JsonlStore,
    paths: Optional[Sequence[str]] = None,
    ids: Optional[Sequence[int]] = None,
) -> int:
    """按路径或 id 取消收藏，返回实际删除条数。"""
    recs = read_records(store)
    if ids:
        idset = set(ids)
        kept = [r for r in recs if r.get("id") not in idset]
    else:
        targets = set(fav_key(p) for p in (paths or []))
        kept = [r for r in recs if fav_key(str(r.get("path", ""))) not in targets]
    removed = len(recs) - len(kept)
    if removed:
        store.write_all(kept, atomic=True)
    return removed


def clear_records(store: JsonlStore) -> int:
    """清空全部收藏，返回清空前条数。"""
    count = len(read_records(store))
    if count:
        store.write_all([], atomic=True)
    return count


def _enrich(rec: Dict[str, Any]) -> Dict[str, Any]:
    """为单条记录补充名称、类型、存在性与大小等展示信息。"""
    path = str(rec.get("path", ""))
    is_dir = os.path.isdir(path)
    exists = os.path.exists(path)
    kind = "dir" if is_dir else ("file" if exists else "missing")
    name = os.path.basename(path.rstrip(os.sep)) or path
    size: Optional[int] = None
    mtime: Optional[float] = None
    if exists:
        try:
            mtime = os.path.getmtime(path)
            if not is_dir:
                size = os.path.getsize(path)
        except OSError:
            pass
    return {
        "id": rec.get("id"),
        "path": path,
        "name": name,
        "kind": kind,
        "exists": exists,
        "size": size,
        "mtime": mtime,
    }


def _match(item: Dict[str, Any], pattern: str, mode: str) -> bool:
    """按路径匹配搜索词；auto 模式下正则失败退化为子串匹配。"""
    text = str(item["path"])
    if not pattern:
        return True
    if mode == "contains":
        return pattern.lower() in text.lower()
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        if mode == "regex":
            raise FavError("正则表达式无效: %s" % exc) from exc
        return pattern.lower() in text.lower()
    return rx.search(text) is not None


def list_items(
    store: JsonlStore,
    q: str = "",
    mode: str = "auto",
    filter_kind: str = "all",
) -> List[Dict[str, Any]]:
    """返回按路径排序、带展示元信息的收藏条目，支持搜索与类型过滤。"""
    if mode not in VALID_MODES:
        raise FavError("未知的搜索模式: %s" % mode)
    if filter_kind not in VALID_FILTERS:
        raise FavError("未知的类型筛选: %s" % filter_kind)
    recs = read_records(store)
    items = [_enrich(r) for r in recs if r.get("path")]
    items.sort(key=lambda item: os.path.normcase(item["path"]))
    if filter_kind != "all":
        items = [item for item in items if item["kind"] == filter_kind]
    if q:
        items = [item for item in items if _match(item, q, mode)]
    return items


def get_item(store: JsonlStore, item_id: int) -> Optional[Dict[str, Any]]:
    """按 id 精确读取一条收藏。"""
    for rec in read_records(store):
        if rec.get("id") == item_id:
            return _enrich(rec)
    return None


def summarize(items: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    """统计条目类型分布。"""
    return {
        "total": len(items),
        "dirs": sum(1 for x in items if x.get("kind") == "dir"),
        "files": sum(1 for x in items if x.get("kind") == "file"),
        "missing": sum(1 for x in items if x.get("kind") == "missing"),
    }
