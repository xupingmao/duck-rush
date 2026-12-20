#!/usr/bin/env python3
"""CGI 脚本：/api/cgi-bin/md_stat.py?path=<path> —— 判断路径是目录还是文件。"""

import os
import sys
from typing import Any, Dict

from duck_utils.cgi_util import run_handler
from duck_utils.markdown_util import (
    MarkdownBaseHandler, fail, normalize_path, ok,
)


def describe_path(raw: str) -> Dict[str, Any]:
    """识别 URL 中统一的 path 参数指向目录还是文件。"""
    path = normalize_path(raw)
    if not os.path.exists(path):
        raise ValueError("路径不存在: %s" % path)
    is_dir = os.path.isdir(path)
    return {"path": path, "isDir": is_dir, "isFile": not is_dir}


class MarkdownStatHandler(MarkdownBaseHandler):
    """GET /api/md/stat?path=... — 判断统一 path 参数是目录还是文件。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            return ok(describe_path(request.query.get("path", "")))
        except (OSError, ValueError) as e:
            return fail(str(e))


if __name__ == "__main__":
    sys.exit(run_handler(MarkdownStatHandler, "/api/md/stat"))
