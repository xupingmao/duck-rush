#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/files_read.py?path=<path> —— 按格式读取文件预览。"""

import sys
from typing import Any, Dict

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.file_browser_util import (
    FileBrowserBaseHandler, fail, ok, read_file,
)


class FileReadHandler(FileBrowserBaseHandler):
    """GET /api/files/read?path=... — 返回文本/媒体/二进制预览数据。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            return ok(read_file(request.query.get("path", "")))
        except (OSError, ValueError) as e:
            return fail(str(e))


app = make_app(FileReadHandler, "/api/files/read")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
