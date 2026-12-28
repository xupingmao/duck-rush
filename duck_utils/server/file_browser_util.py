# -*- coding: utf-8 -*-
"""通用文件浏览器的公共能力（仅依赖标准库）。

路径校验、文件分类、限额常量、读取/保存逻辑集中在此；各 WSGI 接口只负责
参数解析与响应包装，放在 ``web-tools/wsgi/files_*.py`` 中。

复用 ``duck_utils.server.markdown_util`` 的编码探测、十六进制预览、本机访问
校验与响应构造器，避免重复实现。
"""

import os
import re
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from .markdown_util import (
    MarkdownBaseHandler, decode_text_bytes, fail, hex_preview,
    image_mime_type, is_allowed_client, normalize_path, ok,
)

# ── 资源限额（集中定义，单位见行尾注释） ─────────────────────────
# 单目录条目数：本地项目目录常超过基线 200 条（如依赖/资源目录），
# 故放宽到 2000 条并硬截断，避免一次列出无限条目。
MAX_ENTRIES: int = 2000
MAX_TEXT_BYTES: int = 2 * 1024 * 1024      # 文本预览最大 2 MB
MAX_TEXT_LINES: int = 2000                # 文本预览最大 2000 行（基线 500 行，源码/日志常超）
MAX_HEX_BYTES: int = 4096                 # 二进制十六进制预览最多读取 4 KB
MAX_RAW_BYTES: int = 50 * 1024 * 1024     # 媒体/附件直出最大 50 MB（音视频、PDF 需要）
MAX_SAVE_BYTES: int = 2 * 1024 * 1024     # 保存文本正文最大 2 MB
MAX_PATH_LEN: int = 4096                  # 路径最大长度（字节）
MAX_NAME_LEN: int = 255                   # 新建文件/目录名称最大长度
MAX_FILENAME_COMPONENT_LEN: int = 255     # 单段路径名最大长度
READ_CHUNK_BYTES: int = 64 * 1024         # 分块读取单位 64 KB

# ── 常见格式分类 ───────────────────────────────────────────────
IMAGE_EXTENSIONS: Tuple[str, ...] = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico", ".avif",
)
AUDIO_EXTENSIONS: Tuple[str, ...] = (
    ".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac", ".opus",
)
VIDEO_EXTENSIONS: Tuple[str, ...] = (
    ".mp4", ".webm", ".mov", ".m4v", ".avi", ".mkv", ".ogv",
)
MARKDOWN_EXTENSIONS: Tuple[str, ...] = (".md", ".markdown", ".mdx")
JSON_EXTENSIONS: Tuple[str, ...] = (".json", ".jsonl", ".ndjson", ".geojson")
CSV_EXTENSIONS: Tuple[str, ...] = (".csv", ".tsv")
HTML_EXTENSIONS: Tuple[str, ...] = (".html", ".htm", ".xhtml")
PDF_EXTENSIONS: Tuple[str, ...] = (".pdf",)
TEXT_EXTENSIONS: Tuple[str, ...] = (
    ".txt", ".log", ".ini", ".conf", ".cfg", ".toml", ".yaml", ".yml",
    ".xml", ".sql", ".env", ".properties", ".gitignore", ".editorconfig",
    ".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".java", ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb",
    ".php", ".sh", ".bash", ".zsh", ".bat", ".cmd", ".ps1", ".lua",
    ".css", ".scss", ".less", ".vue", ".svelte", ".jsonc", ".gradle",
    ".dockerfile", ".makefile", ".cmake", ".diff", ".patch", ".rtf",
)

EXTRA_MIME_TYPES: Dict[str, str] = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".mdx": "text/markdown",
    ".json": "application/json",
    ".jsonl": "application/x-ndjson",
    ".ndjson": "application/x-ndjson",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".yaml": "text/yaml",
    ".yml": "text/yaml",
    ".toml": "text/plain",
    ".log": "text/plain",
    ".py": "text/x-python",
    ".js": "text/javascript",
    ".ts": "text/typescript",
    ".html": "text/html",
    ".pdf": "application/pdf",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
}

RAW_API_PATH: str = "/api/files/raw"
_INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_PAREN_DIRS = frozenset({".", ".."})


def file_mime_type(path: str) -> str:
    """按扩展名返回 MIME，未知时回退 mimetypes。"""
    ext = os.path.splitext(path)[1].lower()
    return EXTRA_MIME_TYPES.get(ext) or image_mime_type(path)


def raw_url(path: str) -> str:
    """生成文件二进制直出地址；统一正斜杠，避免 Windows 反斜杠被改写。"""
    from urllib.parse import quote
    return RAW_API_PATH + "?path=" + quote(path.replace("\\", "/"), safe="")


def allowed_roots() -> List[str]:
    """返回允许访问的根目录列表；未配置时表示不限制本机绝对路径。

    可通过 ``DUCK_FILE_BROWSER_ROOTS`` 以分号分隔配置多个根目录，收紧访问范围。
    """
    raw = str(os.environ.get("DUCK_FILE_BROWSER_ROOTS", "") or "").strip()
    if not raw:
        return []
    roots: List[str] = []
    for item in raw.split(";"):
        item = item.strip()
        if item:
            roots.append(os.path.normcase(os.path.realpath(os.path.expanduser(item))))
    return roots


def resolve_browser_path(raw: str) -> str:
    """规范化并校验文件浏览器路径，返回 realpath 后的绝对路径。"""
    value = str(raw or "").strip()
    if not value:
        raise ValueError("路径不能为空")
    if "\x00" in value:
        raise ValueError("路径包含非法字符")
    if len(value.encode("utf-8", "replace")) > MAX_PATH_LEN:
        raise ValueError("路径超过 %d 字节上限" % MAX_PATH_LEN)
    # 拒绝显式 .. 段，避免目录穿越；normalize 后再用 realpath 解析符号链接
    normalized = value.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part]
    if ".." in parts:
        raise ValueError("路径不允许包含 ..")
    path = os.path.realpath(normalize_path(value))
    roots = allowed_roots()
    if roots:
        norm_path = os.path.normcase(path)
        if not any(
            norm_path == root or norm_path.startswith(root.rstrip(os.sep) + os.sep)
            for root in roots
        ):
            raise ValueError("路径超出允许的访问根目录")
    return path


def ensure_browser_file(raw: str, must_exist: bool = True) -> str:
    """校验普通文件路径；可选要求文件已存在。"""
    path = resolve_browser_path(raw)
    if must_exist and not os.path.isfile(path):
        raise ValueError("文件不存在: %s" % path)
    return path


def ensure_writable_file(raw: str) -> str:
    """校验待写入文件：拒绝符号链接，要求父目录存在且不是符号链接。"""
    path = resolve_browser_path(raw)
    if os.path.islink(path):
        raise ValueError("不允许覆盖符号链接: %s" % path)
    if os.path.isdir(path):
        raise ValueError("目标是目录，无法保存: %s" % path)
    parent = os.path.dirname(path)
    if not parent or not os.path.isdir(parent):
        raise ValueError("目录不存在: %s" % parent)
    if os.path.islink(parent):
        raise ValueError("不允许写入符号链接目录: %s" % parent)
    return path


def validate_name(name: str) -> str:
    """校验新建文件/目录的单段名称。"""
    value = str(name or "").strip()
    if not value or value in _PAREN_DIRS:
        raise ValueError("名称不能为空或为 . / ..")
    if len(value) > MAX_NAME_LEN or len(value.encode("utf-8")) > MAX_FILENAME_COMPONENT_LEN * 3:
        raise ValueError("名称过长（最多 %d 字符）" % MAX_NAME_LEN)
    if value.startswith("."):
        raise ValueError("不允许以 . 开头的隐藏名称")
    if _INVALID_NAME_CHARS.search(value):
        raise ValueError("名称包含非法字符")
    return value


def classify_file(path: str) -> str:
    """按扩展名把文件归入前端可识别的展示类别。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    if ext in PDF_EXTENSIONS:
        return "pdf"
    if ext in MARKDOWN_EXTENSIONS:
        return "markdown"
    if ext in JSON_EXTENSIONS:
        return "json"
    if ext in CSV_EXTENSIONS:
        return "csv"
    if ext in HTML_EXTENSIONS:
        return "html"
    if ext in TEXT_EXTENSIONS or ext in (".svg",):
        return "text"
    return "unknown"


def describe_entry(path: str, is_dir: bool) -> Dict[str, Any]:
    """生成目录条目的元信息。"""
    try:
        stat = os.stat(path)
        size = int(stat.st_size)
        mtime = float(stat.st_mtime)
    except OSError:
        size, mtime = 0, 0.0
    name = os.path.basename(path)
    ext = "" if is_dir else os.path.splitext(name)[1].lower()
    return {
        "name": name,
        "path": path,
        "isDir": is_dir,
        "isHidden": name.startswith("."),
        "ext": ext,
        "size": size,
        "mtime": mtime,
        "category": "dir" if is_dir else classify_file(path),
    }


def list_directory(
    dir_path: str, show_hidden: bool = False, sort: str = "name"
) -> Dict[str, Any]:
    """列出目录内容并给出类型统计；超过 MAX_ENTRIES 时截断。"""
    if not os.path.isdir(dir_path):
        raise ValueError("目录不存在: %s" % dir_path)
    entries: List[Dict[str, Any]] = []
    truncated = False
    with os.scandir(dir_path) as scanner:
        for entry in scanner:
            if entry.name.startswith(".") and not show_hidden:
                continue
            try:
                is_dir = entry.is_dir()
                is_file = entry.is_file()
            except OSError:
                continue
            if not is_dir and not is_file:
                continue
            if len(entries) >= MAX_ENTRIES:
                truncated = True
                continue
            entries.append(describe_entry(entry.path, is_dir))
    if sort == "size":
        entries.sort(key=lambda item: (not item["isDir"], -int(item["size"]), str(item["name"]).lower()))
    elif sort == "mtime":
        entries.sort(key=lambda item: (not item["isDir"], -float(item["mtime"]), str(item["name"]).lower()))
    else:
        entries.sort(key=lambda item: (not item["isDir"], str(item["name"]).lower()))

    stats: Dict[str, int] = {"dirs": 0, "files": 0, "bytes": 0}
    for item in entries:
        key = "dirs" if item["isDir"] else "files"
        stats[key] += 1
        stats["bytes"] += int(item["size"])
    parent = os.path.dirname(dir_path.rstrip(os.sep))
    if not parent or parent == dir_path:
        parent = dir_path
    return {
        "dir": dir_path,
        "parent": parent,
        "entries": entries,
        "truncated": truncated,
        "maxEntries": MAX_ENTRIES,
        "stats": stats,
    }


def _read_text_bounded(path: str) -> Dict[str, Any]:
    """按行有界读取文本，返回内容、编码与截断标记。"""
    chunks: List[bytes] = []
    total = 0
    truncated = False
    with open(path, "rb") as fp:
        while True:
            line = fp.readline(MAX_TEXT_BYTES + 1)
            if not line:
                break
            total += len(line)
            if total > MAX_TEXT_BYTES or len(chunks) >= MAX_TEXT_LINES:
                truncated = True
                break
            chunks.append(line)
    raw = b"".join(chunks)
    decoded = decode_text_bytes(raw)
    if decoded is None:
        return {"kind": "binary", "preview": hex_preview(raw, MAX_HEX_BYTES), "truncated": truncated}
    content, encoding = decoded
    return {
        "kind": "text",
        "content": content,
        "encoding": encoding,
        "lines": content.count("\n") + (0 if content.endswith("\n") or not content else 1),
        "truncated": truncated,
    }


def read_file(path: str) -> Dict[str, Any]:
    """按文件类别读取预览数据，所有读取均有明确上限。"""
    target = ensure_browser_file(path)
    try:
        size = os.path.getsize(target)
        mtime = os.path.getmtime(target)
    except OSError as e:
        raise ValueError("无法读取文件信息: %s" % e)
    ext = os.path.splitext(target)[1].lower()
    category = classify_file(target)
    result: Dict[str, Any] = {
        "path": target,
        "name": os.path.basename(target),
        "ext": ext,
        "category": category,
        "size": size,
        "mtime": mtime,
        "mime": file_mime_type(target),
        "rawUrl": raw_url(target),
        "editable": category in ("markdown", "json", "csv", "html", "text", "unknown"),
        "truncated": False,
    }
    if category in ("image", "audio", "video", "pdf"):
        result["kind"] = "media"
        result["url"] = raw_url(target)
        if size > MAX_RAW_BYTES:
            result["tooLarge"] = True
            result["message"] = "文件超过 %d MB 直出上限" % (MAX_RAW_BYTES // (1024 * 1024))
        return result

    if size > MAX_TEXT_BYTES:
        # 超过文本读取上限的大文件只给下载/元信息，不做无界读取
        result["kind"] = "oversize"
        result["truncated"] = True
        result["message"] = "文件超过 %d MB 预览上限，请下载查看" % (MAX_TEXT_BYTES // (1024 * 1024))
        return result

    with open(target, "rb") as fp:
        head = fp.read(MAX_HEX_BYTES)
    decoded_head: Optional[Tuple[str, str]] = decode_text_bytes(head)
    if category == "unknown" and decoded_head is None:
        result["kind"] = "binary"
        result["editable"] = False
        result["preview"] = hex_preview(head, MAX_HEX_BYTES)
        result["truncated"] = size > MAX_HEX_BYTES
        return result

    result.update(_read_text_bounded(target))
    if result.get("kind") == "binary":
        result["editable"] = False
        result["category"] = "binary"
    return result


def save_text_file(path: str, content: str) -> Dict[str, Any]:
    """原子保存文本文件；拒绝符号链接与超限内容。"""
    if not isinstance(content, str):
        raise ValueError("文件内容必须是字符串")
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_SAVE_BYTES:
        raise ValueError("内容超过 %d MB 保存上限" % (MAX_SAVE_BYTES // (1024 * 1024)))
    target = ensure_writable_file(path)
    parent = os.path.dirname(target)
    fd, tmp_path = tempfile.mkstemp(prefix=".fb-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(encoded)
        os.replace(tmp_path, target)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return {"path": target, "size": len(encoded)}


def create_directory(dir_path: str, name: str) -> str:
    """在指定目录下新建子目录。"""
    parent = resolve_browser_path(dir_path)
    if not os.path.isdir(parent):
        raise ValueError("目录不存在: %s" % parent)
    if os.path.islink(parent):
        raise ValueError("不允许在符号链接目录中新建: %s" % parent)
    clean = validate_name(name)
    target = os.path.join(parent, clean)
    if os.path.exists(target) or os.path.islink(target):
        raise FileExistsError("名称已存在: %s" % clean)
    os.mkdir(target)
    return target


class FileBrowserBaseHandler(MarkdownBaseHandler):
    """通用文件浏览处理器基类：复用本机访问限制与 JSON 请求体解析。"""


# 兼容别名，便于旧式调用
FileBrowserBase = FileBrowserBaseHandler
__all__ = [
    "AUDIO_EXTENSIONS", "CSV_EXTENSIONS", "EXTRA_MIME_TYPES", "FileBrowserBase",
    "FileBrowserBaseHandler", "HTML_EXTENSIONS", "IMAGE_EXTENSIONS", "JSON_EXTENSIONS",
    "MARKDOWN_EXTENSIONS", "MAX_ENTRIES", "MAX_HEX_BYTES", "MAX_NAME_LEN",
    "MAX_PATH_LEN", "MAX_RAW_BYTES", "MAX_SAVE_BYTES", "MAX_TEXT_BYTES",
    "MAX_TEXT_LINES", "PDF_EXTENSIONS", "RAW_API_PATH", "READ_CHUNK_BYTES",
    "TEXT_EXTENSIONS", "VIDEO_EXTENSIONS", "classify_file", "create_directory",
    "describe_entry", "ensure_browser_file", "ensure_writable_file", "fail",
    "file_mime_type", "is_allowed_client", "list_directory", "ok", "raw_url",
    "read_file", "resolve_browser_path", "save_text_file", "validate_name",
]
