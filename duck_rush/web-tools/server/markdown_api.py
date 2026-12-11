#!/usr/bin/env python3
"""Duck Markdown 工具的后端处理器（仅依赖标准库）。

负责：目录浏览、Markdown/纯文本读写、图片与附件读取。
注册到 duck-server.py 的 /api/md/* 路由上，供 web-tools 的 Markdown 页面调用。

上传规则：
- 附件保存在 Markdown 文件同级的 assets 目录下；
- 文件名 = yyyyMMdd_HHmmss + 原扩展名；
- 目标文件已存在时直接报错，不覆盖、不改名。
"""

import codecs
import datetime
import json
import mimetypes
import os
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

# 允许编辑的 Markdown 扩展名；图片扩展名用于区分预览方式
MD_EXTENSIONS = (".md", ".markdown")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico")
# 读取文本时依次尝试的编码；latin-1 用于兜底，但会再做可打印性检查
FALLBACK_TEXT_ENCODINGS = ("utf-8", "gbk", "big5", "cp1252", "latin-1")
# 保存文本时允许的编码，避免把客户端传入的任意编码名交给 open()
SAVABLE_ENCODINGS = ("utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be",
                     "utf-32", "gbk", "big5", "cp1252", "latin-1")
ASSETS_DIR = "assets"
ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 duck-server 的 APIResponse 结构）。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


def normalize_path(raw: str) -> str:
    """把用户输入的路径规范化为绝对路径，并拒绝空路径。"""
    if not raw or not raw.strip():
        raise ValueError("路径不能为空")
    return os.path.abspath(os.path.expanduser(raw.strip()))


def ensure_md_path(raw: str, must_exist: bool = False) -> str:
    """校验 Markdown 文件路径；可选要求文件已存在。"""
    path = normalize_path(raw)
    if os.path.splitext(path)[1].lower() not in MD_EXTENSIONS:
        raise ValueError("文件必须是 .md 或 .markdown 格式")
    if must_exist and not os.path.isfile(path):
        raise ValueError("Markdown 文件不存在: %s" % path)
    return path


def list_directory(dir_path: str) -> List[Dict[str, Any]]:
    """列出目录下的子目录与所有文件（目录排前，按名称排序）。

    不再过滤非 Markdown 文件：图片和纯文本文件也可以从目录里直接打开。
    仍跳过点开头的隐藏项，避免 .git 等噪声。
    """
    if not os.path.isdir(dir_path):
        raise ValueError("目录不存在: %s" % dir_path)

    entries: List[Dict[str, Any]] = []
    with os.scandir(dir_path) as scanner:
        for entry in scanner:
            if entry.name.startswith("."):
                continue
            try:
                is_dir = entry.is_dir()
                is_file = entry.is_file()
            except OSError:
                continue
            if not is_dir and not is_file:
                continue
            lower_name = entry.name.lower()
            stat = entry.stat()
            entries.append({
                "name": entry.name,
                "path": entry.path,
                "isDir": is_dir,
                "isMd": is_file and lower_name.endswith(MD_EXTENSIONS),
                "isImage": is_file and lower_name.endswith(IMAGE_EXTENSIONS),
                "size": stat.st_size,
                "mtime": stat.st_mtime,
            })
    entries.sort(key=lambda item: (not item["isDir"], str(item["name"]).lower()))
    return entries


def create_directory(parent_path: str, name: str) -> str:
    """在已有目录下创建文件夹；拒绝非法名称与已存在项。

    隐藏目录（点开头）会被目录列表跳过，创建后看不见，因此直接拒绝。
    """
    parent = normalize_path(parent_path) if parent_path else os.path.expanduser("~")
    if not os.path.isdir(parent):
        raise ValueError("目录不存在: %s" % parent)
    folder = str(name or "").strip()
    if not folder or folder in (".", ".."):
        raise ValueError("文件夹名称无效")
    if "/" in folder or "\\" in folder or "\x00" in folder:
        raise ValueError("文件夹名称不能包含路径分隔符")
    if folder.startswith("."):
        raise ValueError("文件夹名称不能以点开头（这类目录不会显示在列表中）")
    target = os.path.join(parent, folder)
    if os.path.exists(target):
        raise FileExistsError("名称已存在: %s" % folder)
    os.mkdir(target)
    return target


def describe_path(raw: str) -> Dict[str, Any]:
    """识别 URL 中统一的 path 参数指向目录还是文件。"""
    path = normalize_path(raw)
    if not os.path.exists(path):
        raise ValueError("路径不存在: %s" % path)
    is_dir = os.path.isdir(path)
    return {"path": path, "isDir": is_dir, "isFile": not is_dir}


def build_attachment_path(
    md_path: str,
    original_name: str,
    now: Optional[datetime.datetime] = None,
) -> str:
    """按 yyyyMMdd_HHmmss + 原扩展名生成附件绝对路径。"""
    md_file = ensure_md_path(md_path)
    base = os.path.basename(str(original_name).replace("\\", "/").strip())
    if not base or base in (".", ".."):
        raise ValueError("上传文件名无效")

    _, ext = os.path.splitext(base)
    if ext and not re.match(r"^\.[A-Za-z0-9]{1,10}$", ext):
        ext = ""

    moment = now or datetime.datetime.now()
    dir_path = os.path.join(os.path.dirname(md_file), ASSETS_DIR)
    return os.path.join(dir_path, moment.strftime("%Y%m%d_%H%M%S") + ext)


def upload_attachment(
    md_path: str,
    original_name: str,
    data: bytes,
    now: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    """写入附件；若同名文件已存在则报错（不覆盖、不自动改名）。"""
    target = build_attachment_path(md_path, original_name, now)
    if os.path.exists(target):
        raise FileExistsError("文件名冲突: %s 已存在，请稍后重试" % os.path.basename(target))

    os.makedirs(os.path.dirname(target), exist_ok=True)
    # 独占创建，防止并发请求在同一秒内互相覆盖
    with open(target, "xb") as fp:
        fp.write(data)

    name = os.path.basename(target)
    return {
        "name": name,
        "path": target,
        "url": ASSETS_DIR + "/" + name,
        "originalName": os.path.basename(str(original_name).replace("\\", "/")),
        "size": len(data),
    }


def read_markdown(path: str) -> str:
    """读取 Markdown 文件内容。"""
    target = ensure_md_path(path, must_exist=True)
    with open(target, "r", encoding="utf-8") as fp:
        return fp.read()


def write_markdown(path: str, content: str, overwrite: bool = True) -> str:
    """保存 Markdown 文件；overwrite=False 时拒绝覆盖已有文件。"""
    target = ensure_md_path(path)
    if not overwrite and os.path.exists(target):
        raise FileExistsError("文件名冲突: %s 已存在" % os.path.basename(target))
    parent = os.path.dirname(target)
    if not os.path.isdir(parent):
        raise ValueError("目录不存在: %s" % parent)
    with open(target, "w", encoding="utf-8") as fp:
        fp.write(content)
    return target


def looks_like_text(text: str) -> bool:
    """粗略判断解码结果是否像文本：控制字符占比过高视为二进制。"""
    sample = text[:4096]
    if not sample:
        return True
    bad = sum(1 for ch in sample if ord(ch) < 32 and ch not in "\t\n\r")
    return bad / len(sample) < 0.05


def decode_text_bytes(raw: bytes) -> Optional[Tuple[str, str]]:
    """识别 BOM 并尝试常见编码，返回 (文本, 编码名)；无法识别时返回 None。"""
    if raw.startswith(codecs.BOM_UTF32_LE) or raw.startswith(codecs.BOM_UTF32_BE):
        return raw.decode("utf-32"), "utf-32"
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return raw.decode("utf-16"), "utf-16"
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig"), "utf-8-sig"

    # 无 BOM 的 UTF-16：用 NUL 分布判断字节序，避免把文本误判为二进制
    if len(raw) >= 4:
        even_nuls = raw[0::2].count(0)
        odd_nuls = raw[1::2].count(0)
        if max(even_nuls, odd_nuls) >= len(raw) // 4:
            encoding = "utf-16-be" if even_nuls > odd_nuls else "utf-16-le"
            try:
                text = raw.decode(encoding)
                if looks_like_text(text):
                    return text, encoding
            except UnicodeDecodeError:
                pass

    for encoding in FALLBACK_TEXT_ENCODINGS:
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        if looks_like_text(text):
            return text, encoding
    return None


def hex_preview(raw: bytes, limit: int = 512) -> str:
    """生成十六进制 + ASCII 预览，便于打开无法按文本解码的文件。"""
    chunk = raw[:limit]
    lines: List[str] = []
    for offset in range(0, len(chunk), 16):
        piece = chunk[offset:offset + 16]
        hex_part = " ".join("%02X" % byte for byte in piece)
        ascii_part = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in piece)
        lines.append("%08X  %-47s  %s" % (offset, hex_part, ascii_part))
    return "\n".join(lines)


def read_other_file(path: str) -> Dict[str, Any]:
    """读取图片、文本或二进制文件，返回给前端统一展示。

    图片返回 asset 接口 URL，由浏览器自行解码；
    文本按 BOM / 常见编码探测并保留编码名，保存时沿用；
    无法按文本解码的文件返回二进制预览与下载地址，而不是报错。
    """
    target = normalize_path(path)
    if not os.path.isfile(target):
        raise ValueError("文件不存在: %s" % target)
    lower_path = target.lower()
    if lower_path.endswith(IMAGE_EXTENSIONS):
        mime = mimetypes.guess_type(target)[0] or "application/octet-stream"
        return {
            "path": target,
            "kind": "image",
            "mime": mime,
            "url": "/api/md/asset?path=" + quote(target, safe=""),
            "size": os.path.getsize(target),
        }
    with open(target, "rb") as fp:
        raw = fp.read()
    decoded = decode_text_bytes(raw)
    if decoded is None:
        mime = mimetypes.guess_type(target)[0] or "application/octet-stream"
        return {
            "path": target,
            "kind": "binary",
            "mime": mime,
            "url": "/api/md/asset?path=" + quote(target, safe=""),
            "size": len(raw),
            "preview": hex_preview(raw),
        }
    content, encoding = decoded
    return {
        "path": target,
        "kind": "text",
        "content": content,
        "encoding": encoding,
        "size": len(raw),
    }


def write_text_file(path: str, content: str, encoding: Optional[str] = None) -> str:
    """保存文本文件；沿用读取时探测到的编码，未知编码回退 UTF-8。"""
    target = normalize_path(path)
    parent = os.path.dirname(target)
    if not os.path.isdir(parent):
        raise ValueError("目录不存在: %s" % parent)
    chosen = encoding if encoding in SAVABLE_ENCODINGS else "utf-8"
    with open(target, "w", encoding=chosen) as fp:
        fp.write(content)
    return target


class _MarkdownBase:
    """处理器公共能力：本地访问限制与请求体解析。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """Markdown 接口可读写本地文件，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise ValueError("请求体为空")
        data = json.loads(request.body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data


class MarkdownBrowseHandler(_MarkdownBase):
    """GET /api/md/browse?dir=... — 列出目录下的文件夹与 md 文件。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            raw_dir = request.query.get("dir", "")
            dir_path = normalize_path(raw_dir) if raw_dir else os.path.expanduser("~")
            return ok({"dir": dir_path, "entries": list_directory(dir_path)})
        except (OSError, ValueError) as e:
            return fail(str(e))


class MarkdownStatHandler(_MarkdownBase):
    """GET /api/md/stat?path=... — 判断统一 path 参数是目录还是文件。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            return ok(describe_path(request.query.get("path", "")))
        except (OSError, ValueError) as e:
            return fail(str(e))


class MarkdownFileHandler(_MarkdownBase):
    """GET /api/md/file?path=... — 读取 Markdown 文件。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            path = ensure_md_path(request.query.get("path", ""), must_exist=True)
            return ok({"path": path, "content": read_markdown(path)})
        except (OSError, ValueError) as e:
            return fail(str(e))


class MarkdownSaveHandler(_MarkdownBase):
    """POST /api/md/save — 保存 Markdown 或纯文本文件（默认覆盖）。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            raw_path = str(data.get("path", ""))
            content = str(data.get("content", ""))
            overwrite = bool(data.get("overwrite", True))
            if normalize_path(raw_path).lower().endswith(MD_EXTENSIONS):
                path = write_markdown(raw_path, content, overwrite)
            else:
                path = write_text_file(raw_path, content, str(data.get("encoding", "") or ""))
            return ok({"path": path})
        except (OSError, ValueError) as e:
            return fail(str(e))


class MarkdownMkdirHandler(_MarkdownBase):
    """POST /api/md/mkdir — 在当前目录下创建文件夹（JSON: path=父目录, name=名称）。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            path = create_directory(str(data.get("path", "")), str(data.get("name", "")))
            return ok({"path": path})
        except FileExistsError as e:
            return fail(str(e), code=2)
        except (OSError, ValueError) as e:
            return fail(str(e))


class MarkdownRawHandler(_MarkdownBase):
    """GET /api/md/raw?path=... — 读取非 Markdown 文件（图片或纯文本）。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            return ok(read_other_file(request.query.get("path", "")))
        except (OSError, ValueError) as e:
            return fail(str(e))


class MarkdownUploadHandler(_MarkdownBase):
    """POST /api/md/upload?path=<md>&name=<原文件名> — 上传附件（body 为原始字节）。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            md_path = ensure_md_path(request.query.get("path", ""))
            original_name = request.query.get("name", "")
            if not original_name:
                return fail("缺少上传文件名")
            result = upload_attachment(md_path, original_name, request.body)
            return ok(result)
        except FileExistsError as e:
            return fail(str(e), code=2)
        except (OSError, ValueError) as e:
            return fail(str(e))


class MarkdownAssetHandler(_MarkdownBase):
    """GET /api/md/asset?path=... — 读取附件（图片等），返回原始字节。"""

    def do_GET(self, request: Any) -> None:
        denied = self._check_client()
        if denied:
            self._res.send_error(403, "Forbidden")
            return
        try:
            path = normalize_path(request.query.get("path", ""))
            if not os.path.isfile(path):
                self._res.send_error(404, "File not found")
                return
            with open(path, "rb") as fp:
                data = fp.read()
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            self._res.send_response(200)
            self._res.send_header("Content-Type", ctype)
            self._res.send_header("Content-Length", str(len(data)))
            self._res.send_header("Cache-Control", "no-cache")
            self._res.end_headers()
            self._res.wfile.write(data)
        except (OSError, ValueError):
            self._res.send_error(404, "File not found")


HANDLERS: Dict[str, Any] = {
    "/api/md/browse": MarkdownBrowseHandler,
    "/api/md/stat": MarkdownStatHandler,
    "/api/md/file": MarkdownFileHandler,
    "/api/md/raw": MarkdownRawHandler,
    "/api/md/save": MarkdownSaveHandler,
    "/api/md/mkdir": MarkdownMkdirHandler,
    "/api/md/upload": MarkdownUploadHandler,
    "/api/md/asset": MarkdownAssetHandler,
}
