#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/scripts_file.py —— 读取/删除脚本文件"""

import sys

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.scripts_api import ScriptsFileHandler


app = make_app(ScriptsFileHandler, "/api/scripts/file")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
