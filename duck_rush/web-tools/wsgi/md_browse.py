#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/md_browse.py?dir=<path> —— 浏览 Markdown 目录。"""

import os
import sys
from typing import Any, Dict, List

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.markdown_util import (
    IMAGE_EXTENSIONS, MD_EXTENSIONS, MarkdownBaseHandler, fail, normalize_path, ok,
)


def list_directory(dir_path: str) -> List[Dict[str, Any]]:
    """列出目录下的子目录与所有文件（目录排前，按名称排序）。

    不按扩展名过滤：图片和纯文本文件也可以从目录里直接打开。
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


class MarkdownBrowseHandler(MarkdownBaseHandler):
    """GET /api/md/browse?dir=... — 列出目录下的文件夹与 md 文件。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            raw_dir = request.query.get("dir", "")
            # 未指定目录时默认打开当前工作目录（服务进程的工作目录）。
            dir_path = normalize_path(raw_dir) if raw_dir else os.getcwd()
            return ok({"dir": dir_path, "entries": list_directory(dir_path)})
        except (OSError, ValueError) as e:
            return fail(str(e))



app = make_app(MarkdownBrowseHandler, "/api/md/browse")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
