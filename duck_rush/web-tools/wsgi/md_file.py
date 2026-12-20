#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/md_file.py?path=<path> —— 读取 Markdown 文件。"""

import sys
from typing import Any, Dict

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.markdown_util import (
    MarkdownBaseHandler, ensure_md_path, fail, ok, read_markdown,
)


class MarkdownFileHandler(MarkdownBaseHandler):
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



app = make_app(MarkdownFileHandler, "/api/md/file")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
