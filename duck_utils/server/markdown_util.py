# -*- coding: utf-8 -*-
"""Markdown 工具的公共能力（仅依赖标准库）。

这里只放跨接口复用的基础设施：路径校验、编码探测、响应构造、本机访问限制与
处理器基类。各接口自己的业务逻辑放在 ``web-tools/wsgi/md_*.py`` 中，避免
一个文件堆满所有路由。

典型用法（CGI 脚本）::

    from duck_utils.server.markdown_util import MarkdownBaseHandler, ok, fail
"""

import codecs
import json
import os
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

# 允许编辑的 Markdown 扩展名；图片扩展名用于区分预览方式
MD_EXTENSIONS: Tuple[str, ...] = (".md", ".markdown")
IMAGE_EXTENSIONS: Tuple[str, ...] = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico"
)
# 读取文本时依次尝试的编码；latin-1 用于兜底，但会再做可打印性检查
FALLBACK_TEXT_ENCODINGS: Tuple[str, ...] = (
    "utf-8", "gbk", "big5", "cp1252", "latin-1"
)
# 保存文本时允许的编码，避免把客户端传入的任意编码名交给 open()
SAVABLE_ENCODINGS: Tuple[str, ...] = (
    "utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be",
    "utf-32", "gbk", "big5", "cp1252", "latin-1",
)
ASSETS_DIR: str = "assets"
ALLOWED_CLIENT_HOSTS: Tuple[str, ...] = ("127.0.0.1", "::1", "localhost")
ASSET_API_PATH: str = "/api/md/asset"
# 显式图片 MIME 映射：避免部分系统 mimetypes 注册表缺失导致返回 octet-stream，
# 浏览器无法把附件当作 <img> 渲染。
IMAGE_MIME_TYPES: Dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
    ".avif": "image/avif",
}


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 web-tools 的 APIResponse 结构）。"""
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


def is_allowed_client(host: str) -> bool:
    """校验本机访问地址，兼容 IPv4 映射的 IPv6 环回地址（::ffff:127.0.0.1）。"""
    normalized = str(host or "").strip().lower()
    if normalized.startswith("::ffff:"):
        normalized = normalized[len("::ffff:"):]
    return normalized in ALLOWED_CLIENT_HOSTS


def image_mime_type(path: str) -> str:
    """优先按扩展名返回图片 MIME，缺失时回退 mimetypes 或二进制类型。"""
    import mimetypes

    ext = os.path.splitext(path)[1].lower()
    return IMAGE_MIME_TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"


def asset_url(path: str) -> str:
    """生成附件下载地址；统一用正斜杠，避免 Windows 反斜杠被代理或浏览器改写。"""
    return ASSET_API_PATH + "?path=" + quote(path.replace("\\", "/"), safe="")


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
    lines = []
    for offset in range(0, len(chunk), 16):
        piece = chunk[offset:offset + 16]
        hex_part = " ".join("%02X" % byte for byte in piece)
        ascii_part = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in piece)
        lines.append("%08X  %-47s  %s" % (offset, hex_part, ascii_part))
    return "\n".join(lines)


class MarkdownBaseHandler:
    """处理器公共能力：本地访问限制与请求体解析。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """Markdown 接口可读写本地文件，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if not is_allowed_client(host):
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise ValueError("请求体为空")
        data = json.loads(request.body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data


# 兼容旧代码里使用的下划线前缀名称
_MarkdownBase = MarkdownBaseHandler
