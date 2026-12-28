#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/files_save.py —— 原子保存文本文件。"""

import sys
from typing import Any, Dict

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.file_browser_util import (
    FileBrowserBaseHandler, fail, ok, save_text_file,
)


class FileSaveHandler(FileBrowserBaseHandler):
    """POST /api/files/save — JSON 请求体 {path, content}。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            body = self._get_json_body(request)
            path = body.get("path", "")
            content = body.get("content", "")
            return ok(save_text_file(path, content))
        except (OSError, ValueError, UnicodeDecodeError) as e:
            return fail(str(e))


app = make_app(FileSaveHandler, "/api/files/save")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
