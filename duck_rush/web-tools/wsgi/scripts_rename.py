#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/scripts_rename.py —— 重命名脚本"""

import sys

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.scripts_api import ScriptsRenameHandler


app = make_app(ScriptsRenameHandler, "/api/scripts/rename")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
