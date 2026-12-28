#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/files_browse.py?dir=<path> —— 浏览本机目录。"""

import os
import sys
from typing import Any, Dict

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.file_browser_util import (
    FileBrowserBaseHandler, fail, list_directory, ok, resolve_browser_path,
)


class FileBrowseHandler(FileBrowserBaseHandler):
    """GET /api/files/browse?dir=...&showHidden=0&sort=name — 列出目录条目。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            raw_dir = request.query.get("dir", "")
            dir_path = resolve_browser_path(raw_dir) if raw_dir else os.path.realpath(os.getcwd())
            show_hidden = str(request.query.get("showHidden", "0")).lower() in ("1", "true", "yes")
            sort = str(request.query.get("sort", "name")).lower()
            if sort not in ("name", "size", "mtime"):
                sort = "name"
            return ok(list_directory(dir_path, show_hidden=show_hidden, sort=sort))
        except (OSError, ValueError) as e:
            return fail(str(e))


app = make_app(FileBrowseHandler, "/api/files/browse")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
