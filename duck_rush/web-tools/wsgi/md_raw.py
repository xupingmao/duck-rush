#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/md_raw.py?path=<path> —— 读取非 Markdown 文件。"""

import mimetypes
import os
import sys
from typing import Any, Dict, Optional, Tuple

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.markdown_util import (
    IMAGE_EXTENSIONS, MarkdownBaseHandler, asset_url, decode_text_bytes, fail,
    hex_preview, normalize_path, ok,
)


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
            "url": asset_url(target),
            "size": os.path.getsize(target),
        }
    with open(target, "rb") as fp:
        raw = fp.read()
    decoded: Optional[Tuple[str, str]] = decode_text_bytes(raw)
    if decoded is None:
        mime = mimetypes.guess_type(target)[0] or "application/octet-stream"
        return {
            "path": target,
            "kind": "binary",
            "mime": mime,
            "url": asset_url(target),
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


class MarkdownRawHandler(MarkdownBaseHandler):
    """GET /api/md/raw?path=... — 读取非 Markdown 文件（图片或纯文本）。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            return ok(read_other_file(request.query.get("path", "")))
        except (OSError, ValueError) as e:
            return fail(str(e))



app = make_app(MarkdownRawHandler, "/api/md/raw")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
