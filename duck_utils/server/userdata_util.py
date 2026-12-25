# -*- coding: utf-8 -*-
"""duck-rush 用户数据共享层：供 ``duck-userdata`` CLI 与 Web 界面共用。

管理 ``~/.duck-rush/data/`` 下各命令的持久化数据，提供概览统计、目录浏览、
内容安全预览（文本 / JSON / JSONL / CSV / SQLite / 二进制识别）、搜索、
ZIP 备份与恢复、受控删除。

设计要点：

- 所有外部路径统一按数据根目录做 ``realpath`` 越界校验，拒绝 ``..``、绝对路径越界
  与指向目录外的符号链接；
- 预览只读且有大小/行数上限，SQLite 以只读 URI 打开，绝不改动业务数据；
- 备份与恢复均跳过符号链接、临时锁文件，并限制总体积与条目数；
- 仅依赖 Python 标准库，可用 ``DUCK_USERDATA_ROOT`` 覆盖根目录（便于测试）。
"""

import datetime
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import quote

from duck_utils.os_util import get_data_dir, get_duck_rush_home

DATA_ROOT_ENV: str = "DUCK_USERDATA_ROOT"
MAX_PREVIEW_BYTES: int = 2 * 1024 * 1024
MAX_PREVIEW_LINES: int = 500
MAX_SEARCH_BYTES: int = 1024 * 1024
MAX_SEARCH_FILES: int = 4000
MAX_BACKUP_BYTES: int = 200 * 1024 * 1024
MAX_RESTORE_BYTES: int = 200 * 1024 * 1024
MAX_RESTORE_ENTRIES: int = 20000

TEXT_EXTENSIONS: Tuple[str, ...] = (
    ".txt", ".log", ".md", ".json", ".jsonl", ".ndjson", ".csv", ".tsv",
    ".ini", ".cfg", ".conf", ".toml", ".yaml", ".yml", ".xml", ".html",
    ".htm", ".js", ".css", ".py", ".sh", ".bat", ".ps1", ".sql", ".env",
    ".jsonl.bak", ".list", ".text",
)
SQLITE_EXTENSIONS: Tuple[str, ...] = (".db", ".sqlite", ".sqlite3")
SKIP_BACKUP_NAMES: Tuple[str, ...] = (".lock", ".tmp", ".swp")
SKIP_BACKUP_SUFFIXES: Tuple[str, ...] = (".lock", ".tmp", "-wal", "-shm", ".swp")


class UserDataError(Exception):
    """用户数据读写或校验错误。"""


def get_data_root() -> str:
    """返回用户数据根目录（支持 DUCK_USERDATA_ROOT 覆盖）。"""
    override = os.environ.get(DATA_ROOT_ENV, "").strip()
    root = os.path.abspath(os.path.expanduser(override)) if override else get_data_dir()
    return os.path.realpath(root)


def get_home_dir() -> str:
    """返回 ~/.duck-rush 安装根目录（数据根目录的父目录）。"""
    override = os.environ.get(DATA_ROOT_ENV, "").strip()
    if override:
        return os.path.dirname(os.path.abspath(os.path.expanduser(override)))
    return get_duck_rush_home()


def _norm_rel(rel_path: str) -> str:
    """把相对路径统一成以 / 分隔的规范形式。"""
    text = str(rel_path or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.strip("/")


def _is_within(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:
        return False


def safe_resolve(rel_path: str, *, must_exist: bool = False,
                 allow_root: bool = True) -> str:
    """把用户给定的相对（或根内绝对）路径解析为受控绝对路径。

    拒绝空字节、越界路径、指向根目录之外的符号链接；当 ``allow_root`` 为 False
    时还拒绝数据根目录本身（用于删除/替换操作）。
    """
    raw = str(rel_path or "").strip()
    if "\x00" in raw:
        raise UserDataError("路径包含非法字符")
    root = get_data_root()
    expanded = os.path.abspath(os.path.expanduser(raw))
    if os.path.isabs(raw):
        full = os.path.realpath(expanded)
        if not _is_within(full, root):
            raise UserDataError("路径超出用户数据目录: %s" % raw)
    else:
        rel = _norm_rel(raw)
        if rel in (".", ""):
            full = root
        else:
            parts = [p for p in rel.split("/") if p]
            if any(p == ".." for p in parts):
                raise UserDataError("路径不允许包含 ..")
            full = os.path.realpath(os.path.join(root, *parts))
            if not _is_within(full, root):
                raise UserDataError("路径超出用户数据目录: %s" % raw)
    if not allow_root and full == root:
        raise UserDataError("不允许直接操作用户数据根目录")
    if must_exist and not os.path.exists(full):
        raise UserDataError("路径不存在: %s" % to_rel_path(full))
    return full


def to_rel_path(full_path: str) -> str:
    """把根目录内的绝对路径转换为 Web/CLI 统一的 / 分隔相对路径。"""
    root = get_data_root()
    real = os.path.realpath(full_path)
    if not _is_within(real, root):
        raise UserDataError("路径超出用户数据目录")
    return _norm_rel(os.path.relpath(real, root))


def kind_of(name: str, is_dir: bool = False) -> str:
    """根据文件名推断展示类型。"""
    if is_dir:
        return "dir"
    lower = name.lower()
    ext = os.path.splitext(lower)[1]
    if ext in SQLITE_EXTENSIONS:
        return "sqlite"
    if ext in (".json",):
        return "json"
    if ext in (".jsonl", ".ndjson"):
        return "jsonl"
    if ext in (".csv", ".tsv"):
        return "csv"
    if ext in (".zip", ".tar", ".gz", ".7z", ".rar"):
        return "archive"
    if ext in TEXT_EXTENSIONS or lower in ("duck.json", "dockerfile", "makefile"):
        return "text"
    return "binary"


def _stat_mtime(path: str) -> float:
    try:
        return float(os.stat(path).st_mtime)
    except OSError:
        return 0.0


def _scan_tree(path: str) -> Tuple[int, int, int, float]:
    """统计目录总字节数、文件数、子目录数与最近修改时间（不跟随符号链接）。"""
    total = 0
    files = 0
    dirs = 0
    latest = _stat_mtime(path)
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        mtime = float(entry.stat(follow_symlinks=False).st_mtime)
                        latest = max(latest, mtime)
                        if entry.is_dir(follow_symlinks=False):
                            dirs += 1
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            files += 1
                            total += int(entry.stat(follow_symlinks=False).st_size)
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files, dirs, latest


def _read_meta() -> Optional[Dict[str, Any]]:
    """读取 ~/.duck-rush/duck.json 安装元信息（只读）。"""
    meta_path = os.path.join(get_home_dir(), "duck.json")
    if not os.path.isfile(meta_path):
        return None
    try:
        size = os.path.getsize(meta_path)
        if size > MAX_PREVIEW_BYTES:
            return {"path": meta_path, "size": size, "error": "文件过大，未读取内容"}
        with open(meta_path, "r", encoding="utf-8") as fp:
            content = json.load(fp)
        return {"path": meta_path, "size": size, "mtime": _stat_mtime(meta_path),
                "content": content}
    except (OSError, ValueError) as exc:
        return {"path": meta_path, "size": os.path.getsize(meta_path),
                "error": "解析失败: %s" % exc}


def overview() -> Dict[str, Any]:
    """返回数据根目录与各命令数据目录的统计概览。"""
    root = get_data_root()
    commands: List[Dict[str, Any]] = []
    loose_files: List[Dict[str, Any]] = []
    total_bytes = 0
    total_files = 0
    total_dirs = 0

    if os.path.isdir(root):
        with os.scandir(root) as it:
            entries = list(it)
        for entry in sorted(entries, key=lambda e: e.name.lower()):
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    size, files, dirs, latest = _scan_tree(entry.path)
                    commands.append({
                        "name": entry.name,
                        "path": entry.name,
                        "size": size,
                        "file_count": files,
                        "dir_count": dirs,
                        "mtime": latest,
                        "kind": "dir",
                    })
                    total_bytes += size
                    total_files += files
                    total_dirs += 1 + dirs
                elif entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    loose_files.append({
                        "name": entry.name,
                        "path": entry.name,
                        "size": int(st.st_size),
                        "mtime": float(st.st_mtime),
                        "kind": kind_of(entry.name),
                    })
                    total_bytes += int(st.st_size)
                    total_files += 1
            except OSError:
                continue

    commands.sort(key=lambda item: (-item["size"], item["name"].lower()))
    bin_dir = os.path.join(get_home_dir(), "bin")
    bin_count = 0
    if os.path.isdir(bin_dir):
        try:
            bin_count = sum(1 for e in os.scandir(bin_dir) if not e.is_symlink())
        except OSError:
            bin_count = 0

    return {
        "root": root,
        "total_bytes": total_bytes,
        "total_files": total_files,
        "total_dirs": total_dirs,
        "command_count": len(commands),
        "bin_count": bin_count,
        "commands": commands,
        "loose_files": loose_files,
        "meta": _read_meta(),
        "env_overridden": bool(os.environ.get(DATA_ROOT_ENV, "").strip()),
    }


def breadcrumb(rel_path: str) -> List[Dict[str, str]]:
    """构造从根目录到指定目录/文件的面包屑。"""
    rel = _norm_rel(rel_path)
    items: List[Dict[str, str]] = [{"name": "data", "path": ""}]
    if not rel:
        return items
    parts = rel.split("/")
    for idx, part in enumerate(parts):
        items.append({"name": part, "path": "/".join(parts[:idx + 1])})
    return items


def browse(rel_path: str = "", limit: int = 500) -> Dict[str, Any]:
    """列出指定目录下的一级子目录与文件。"""
    full = safe_resolve(rel_path, must_exist=True)
    if not os.path.isdir(full):
        raise UserDataError("不是目录: %s" % to_rel_path(full))
    rel = to_rel_path(full)
    entries: List[Dict[str, Any]] = []
    with os.scandir(full) as it:
        raw = list(it)
    for entry in raw:
        try:
            if entry.is_symlink():
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            if not is_dir and not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
            child_rel = "/".join(filter(None, [rel, entry.name]))
            entries.append({
                "name": entry.name,
                "path": child_rel,
                "is_dir": is_dir,
                "size": int(st.st_size) if not is_dir else 0,
                "dir_size": _scan_tree(entry.path)[0] if is_dir else 0,
                "mtime": float(st.st_mtime),
                "kind": kind_of(entry.name, is_dir),
            })
        except OSError:
            continue
    entries.sort(key=lambda item: (0 if item["is_dir"] else 1, item["name"].lower()))
    limit = max(1, min(int(limit or 500), 2000))
    truncated = len(entries) > limit
    return {
        "path": rel,
        "breadcrumb": breadcrumb(rel),
        "entries": entries[:limit],
        "total": len(entries),
        "truncated": truncated,
    }


def _decode_text(raw: bytes) -> Tuple[str, str]:
    """依次按 utf-8-sig / gb18030 / latin-1 解码文本。"""
    for enc in ("utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _looks_binary(raw: bytes) -> bool:
    if b"\x00" in raw:
        return True
    sample = raw[:8192]
    if not sample:
        return False
    controls = sum(1 for b in sample if b < 32 and b not in (9, 10, 13))
    return controls / len(sample) > 0.2


def _preview_sqlite(full: str) -> Optional[Dict[str, Any]]:
    """以只读方式预览 SQLite 库的表结构与前若干行。"""
    if os.name == "nt":
        uri = "file:///" + quote(full.replace("\\", "/"), safe="/:") + "?mode=ro"
    else:
        uri = "file://" + quote(full, safe="/") + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
    except sqlite3.Error:
        return None
    try:
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table','view') "
            "ORDER BY name LIMIT 100"
        ).fetchall()
        tables: List[Dict[str, Any]] = []
        for name, obj_type in rows:
            if not isinstance(name, str) or not name or name.startswith("sqlite_"):
                continue
            quoted = '"' + name.replace('"', '""') + '"'
            try:
                columns = [str(r[1]) for r in cur.execute("PRAGMA table_info(%s)" % quoted).fetchall()]
                count = int(cur.execute("SELECT COUNT(*) FROM %s" % quoted).fetchone()[0])
                data = cur.execute("SELECT * FROM %s LIMIT 50" % quoted).fetchall()
                tables.append({
                    "name": name,
                    "type": obj_type,
                    "columns": columns,
                    "row_count": count,
                    "rows": [list(r) for r in data],
                })
            except sqlite3.Error as exc:
                tables.append({"name": name, "type": obj_type, "error": str(exc)})
        return {"format": "sqlite", "tables": tables}
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def preview(rel_path: str, lines: int = 200) -> Dict[str, Any]:
    """安全预览数据文件（只读，受体积与行数限制）。"""
    full = safe_resolve(rel_path, must_exist=True)
    if not os.path.isfile(full):
        raise UserDataError("不是文件: %s" % to_rel_path(full))
    rel = to_rel_path(full)
    st = os.stat(full)
    size = int(st.st_size)
    base: Dict[str, Any] = {
        "path": rel,
        "name": os.path.basename(full),
        "size": size,
        "mtime": float(st.st_mtime),
        "kind": kind_of(os.path.basename(full)),
    }
    if size > MAX_PREVIEW_BYTES:
        base.update({"format": "too_large", "message":
                     "文件超过 %d 字节预览上限，请使用 CLI 或外部工具查看" % MAX_PREVIEW_BYTES})
        return base

    with open(full, "rb") as fp:
        raw = fp.read()

    ext = os.path.splitext(full.lower())[1]
    if ext in SQLITE_EXTENSIONS:
        sqlite_info = _preview_sqlite(full)
        if sqlite_info is not None:
            base.update(sqlite_info)
            return base

    if _looks_binary(raw):
        base.update({"format": "binary", "message": "二进制文件，无法作为文本预览"})
        return base

    text, encoding = _decode_text(raw)
    all_lines = text.splitlines()
    limit = max(1, min(int(lines or 200), MAX_PREVIEW_LINES))
    shown = all_lines[:limit]
    truncated = len(all_lines) > limit
    base.update({
        "format": "text",
        "encoding": encoding,
        "line_count": len(all_lines),
        "lines": shown,
        "content": "\n".join(shown),
        "truncated": truncated,
    })

    if ext == ".json":
        try:
            base["format"] = "json"
            base["parsed"] = json.loads(text)
        except ValueError as exc:
            base["json_error"] = str(exc)
    elif ext in (".jsonl", ".ndjson"):
        records: List[Any] = []
        for idx, line in enumerate(shown):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except ValueError:
                records.append({"line": idx + 1, "raw": line})
        base["format"] = "jsonl"
        base["records"] = records
    return base


def _iter_files(root: str) -> Any:
    """非跟随符号链接地遍历 root 下所有普通文件。"""
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    yield entry
            except OSError:
                continue


def search(keyword: str, *, content: bool = False, rel_path: str = "",
           limit: int = 200) -> Dict[str, Any]:
    """按文件名搜索，可选同时搜索文本文件内容。"""
    needle = str(keyword or "").strip().lower()
    if not needle:
        raise UserDataError("请输入搜索关键字")
    root = safe_resolve(rel_path, must_exist=True)
    if not os.path.isdir(root):
        raise UserDataError("搜索路径不是目录: %s" % to_rel_path(root))
    limit = max(1, min(int(limit or 200), 1000))
    matches: List[Dict[str, Any]] = []
    visited = 0
    truncated = False

    for entry in _iter_files(root):
        visited += 1
        if visited > MAX_SEARCH_FILES:
            truncated = True
            break
        try:
            rel = to_rel_path(entry.path)
            name_hit = needle in entry.name.lower()
            file_size = int(entry.stat(follow_symlinks=False).st_size)
            if not name_hit and content:
                ext = os.path.splitext(entry.name.lower())[1]
                if ext in TEXT_EXTENSIONS and file_size <= MAX_SEARCH_BYTES:
                    with open(entry.path, "rb") as fp:
                        raw = fp.read(MAX_SEARCH_BYTES)
                    if not _looks_binary(raw):
                        text, _ = _decode_text(raw)
                        for line_no, line in enumerate(text.splitlines(), start=1):
                            if needle in line.lower():
                                matches.append({
                                    "path": rel, "name": entry.name, "size": file_size,
                                    "kind": kind_of(entry.name), "is_dir": False,
                                    "match_type": "content", "line": line_no,
                                    "snippet": line.strip()[:240],
                                })
                                if len(matches) >= limit:
                                    truncated = True
                                    break
                        if truncated:
                            break
            if name_hit:
                matches.append({
                    "path": rel, "name": entry.name, "size": file_size,
                    "kind": kind_of(entry.name), "is_dir": False,
                    "match_type": "name",
                })
                if len(matches) >= limit:
                    truncated = True
                    break
        except OSError:
            continue

    return {"keyword": keyword, "content": content, "path": to_rel_path(root),
            "matches": matches, "visited": visited, "truncated": truncated}


def _should_skip_entry(name: str) -> bool:
    lower = name.lower()
    return lower in SKIP_BACKUP_NAMES or lower.endswith(SKIP_BACKUP_SUFFIXES)


def backup(targets: Optional[Sequence[str]] = None,
           out_file: Optional[str] = None) -> Dict[str, Any]:
    """将指定命令/文件打包成 ZIP；省略 targets 时备份整个数据根目录。

    归档内路径统一相对数据根目录（如 ``duck-todo/todos.json``），默认输出到
    ``~/.duck-rush/backup-YYYYmmdd-HHMMSS.zip``，避免把备份文件写入数据根目录。
    """
    root = get_data_root()
    selected: List[str] = []
    if targets:
        for item in targets:
            full = safe_resolve(item, must_exist=True)
            selected.append(to_rel_path(full))
    else:
        selected = [""]

    if not out_file:
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        out_file = os.path.join(get_home_dir(), "backup-%s.zip" % stamp)
    out_path = os.path.abspath(os.path.expanduser(out_file))
    if os.path.isdir(out_path):
        raise UserDataError("备份目标必须是文件路径: %s" % out_path)
    try:
        inside_root = os.path.commonpath([os.path.realpath(out_path), root]) == root
    except ValueError:
        inside_root = False
    if inside_root:
        raise UserDataError("备份文件不能写入用户数据目录内")
    out_dir = os.path.dirname(out_path) or "."
    os.makedirs(out_dir, exist_ok=True)

    planned: List[Tuple[str, str]] = []
    seen: Set[str] = set()
    total_size = 0
    for item in selected:
        full = safe_resolve(item, must_exist=True)
        if os.path.isfile(full):
            planned.append((full, to_rel_path(full)))
            total_size += int(os.path.getsize(full))
        elif os.path.isdir(full):
            for entry in _iter_files(full):
                try:
                    if _should_skip_entry(entry.name):
                        continue
                    arcname = to_rel_path(entry.path)
                    if arcname in seen:
                        continue
                    seen.add(arcname)
                    size = int(entry.stat(follow_symlinks=False).st_size)
                    total_size += size
                    planned.append((entry.path, arcname))
                except OSError:
                    continue
    if total_size > MAX_BACKUP_BYTES:
        raise UserDataError("备份总大小超过 %d 字节上限" % MAX_BACKUP_BYTES)

    fd, tmp_path = tempfile.mkstemp(prefix=".backup-", suffix=".zip", dir=out_dir)
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for src, arcname in planned:
                zf.write(src, arcname)
        os.replace(tmp_path, out_path)
    except (OSError, zipfile.BadZipFile) as exc:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise UserDataError("备份失败: %s" % exc) from exc

    return {
        "path": out_path,
        "size": int(os.path.getsize(out_path)),
        "entries": len(planned),
        "bytes": total_size,
        "targets": selected,
    }


def inspect_backup(zip_path: str) -> Dict[str, Any]:
    """检查备份 ZIP 的条目、顶层命令与安全检查结果（只读）。"""
    path = os.path.abspath(os.path.expanduser(str(zip_path or "")))
    if not os.path.isfile(path):
        raise UserDataError("备份文件不存在: %s" % path)
    try:
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
    except zipfile.BadZipFile as exc:
        raise UserDataError("无效的 ZIP 文件: %s" % exc) from exc
    errors: List[str] = []
    commands: Set[str] = set()
    total = 0
    for info in infos:
        name = info.filename.replace("\\", "/")
        parts = [p for p in name.split("/") if p]
        if info.is_dir() or not parts:
            continue
        if name.startswith("/") or ":" in parts[0] or ".." in parts:
            errors.append("非法路径: %s" % name)
        mode = (info.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            errors.append("包含符号链接: %s" % name)
        total += int(info.file_size)
        commands.add(parts[0])
    return {
        "path": path,
        "size": int(os.path.getsize(path)),
        "entries": len(infos),
        "bytes": total,
        "commands": sorted(commands),
        "errors": errors,
        "valid": not errors and total <= MAX_RESTORE_BYTES and len(infos) <= MAX_RESTORE_ENTRIES,
    }


def restore(zip_path: str, *, targets: Optional[Sequence[str]] = None,
            overwrite: bool = True) -> Dict[str, Any]:
    """从 ZIP 恢复到用户数据根目录，逐条校验路径与体积。"""
    info = inspect_backup(zip_path)
    if not info["valid"]:
        raise UserDataError("备份校验失败: %s" % ("; ".join(info["errors"]) or "超出体积/条目上限"))
    selected = set(str(t).strip().strip("/") for t in targets) if targets else None
    root = get_data_root()
    os.makedirs(root, exist_ok=True)
    extracted = 0
    skipped = 0
    written = 0
    commands: Set[str] = set()

    with zipfile.ZipFile(info["path"], "r") as zf:
        for entry in zf.infolist():
            name = entry.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p]
            if entry.is_dir() or not parts:
                continue
            if selected is not None and parts[0] not in selected:
                skipped += 1
                continue
            dest = safe_resolve("/".join(parts))
            if os.path.exists(dest) and not overwrite:
                raise UserDataError("目标已存在且未允许覆盖: %s" % to_rel_path(dest))
            parent = os.path.dirname(dest)
            os.makedirs(parent, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".restore-", dir=parent)
            try:
                with zf.open(entry, "r") as src, os.fdopen(fd, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(tmp_path, dest)
            except (OSError, zipfile.BadZipFile) as exc:
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
                raise UserDataError("恢复失败: %s" % exc) from exc
            extracted += 1
            written += int(os.path.getsize(dest))
            commands.add(parts[0])

    return {"extracted": extracted, "skipped": skipped, "bytes": written,
            "commands": sorted(commands), "overwrite": overwrite}


def remove(rel_path: str) -> Dict[str, Any]:
    """删除指定的数据文件或命令目录（禁止删除数据根目录本身）。"""
    full = safe_resolve(rel_path, must_exist=True, allow_root=False)
    rel = to_rel_path(full)
    if os.path.isdir(full):
        size, files, _, _ = _scan_tree(full)
        shutil.rmtree(full)
        return {"path": rel, "is_dir": True, "removed_bytes": size, "removed_files": files}
    st = os.stat(full)
    os.remove(full)
    return {"path": rel, "is_dir": False, "removed_bytes": int(st.st_size), "removed_files": 1}


def write_text(rel_path: str, content: str, *,
               expected_mtime: Optional[float] = None) -> Dict[str, Any]:
    """原子写入文本类用户数据文件（拒绝数据库/二进制与超长内容）。"""
    full = safe_resolve(rel_path, allow_root=False)
    if os.path.isdir(full):
        raise UserDataError("目标是目录，不能覆盖写入: %s" % to_rel_path(full))
    ext = os.path.splitext(full.lower())[1]
    if ext in SQLITE_EXTENSIONS or kind_of(os.path.basename(full)) not in ("text", "json", "jsonl", "csv"):
        raise UserDataError("仅允许编辑文本、JSON、JSONL 与 CSV 文件")
    raw = str(content).encode("utf-8")
    if len(raw) > MAX_PREVIEW_BYTES:
        raise UserDataError("内容超过 %d 字节上限" % MAX_PREVIEW_BYTES)
    if os.path.exists(full) and expected_mtime is not None:
        current = _stat_mtime(full)
        if abs(current - float(expected_mtime)) > 0.001:
            raise UserDataError("文件已被其他程序修改，请刷新后重试")
    parent = os.path.dirname(full)
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".edit-", dir=parent)
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(raw)
        os.replace(tmp_path, full)
    except OSError as exc:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise UserDataError("写入失败: %s" % exc) from exc
    return {"path": to_rel_path(full), "size": len(raw), "mtime": _stat_mtime(full)}


def format_size(num_bytes: int) -> str:
    """把字节数格式化为易读字符串。"""
    value = float(max(0, int(num_bytes)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return "%d %s" % (int(value), unit) if unit == "B" else "%.1f %s" % (value, unit)
        value /= 1024
    return "%.1f TB" % value
