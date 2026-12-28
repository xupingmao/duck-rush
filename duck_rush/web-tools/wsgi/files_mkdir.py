#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/files_mkdir.py —— 新建文件夹。"""

import sys
from typing import Any, Dict

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.file_browser_util import (
    FileBrowserBaseHandler, create_directory, fail, ok,
)


class FileMkdirHandler(FileBrowserBaseHandler):
    """POST /api/files/mkdir — JSON 请求体 {dir, name}。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            body = self._get_json_body(request)
            target = create_directory(body.get("dir", ""), body.get("name", ""))
            return ok({"path": target, "name": body.get("name", "")})
        except (OSError, ValueError, UnicodeDecodeError) as e:
            return fail(str(e))


app = make_app(FileMkdirHandler, "/api/files/mkdir")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
