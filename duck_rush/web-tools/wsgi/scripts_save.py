#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/scripts_save.py —— 保存脚本文件"""

import sys

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.scripts_api import ScriptsSaveHandler


app = make_app(ScriptsSaveHandler, "/api/scripts/save")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
