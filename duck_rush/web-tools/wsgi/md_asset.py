#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/md_asset.py?path=<path> —— 输出附件原始字节。

HTTP 服务仍保留 ``/api/md/asset`` 的二进制直出路由供 <img src> 使用；本脚本
提供等价的 CGI 实现，便于脱离 HTTP 服务单独调用。
"""

import mimetypes
import os
import sys
from typing import Any

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.markdown_util import (
    ALLOWED_CLIENT_HOSTS, MarkdownBaseHandler, normalize_path,
)


class MarkdownAssetHandler(MarkdownBaseHandler):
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



app = make_app(MarkdownAssetHandler, "/api/md/asset")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
