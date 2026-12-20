#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/scripts_run.py —— 运行脚本"""

import sys

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.scripts_api import ScriptsRunHandler


app = make_app(ScriptsRunHandler, "/api/scripts/run")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
