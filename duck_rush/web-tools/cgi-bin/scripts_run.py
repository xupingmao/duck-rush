#!/usr/bin/env python3
"""CGI 脚本：/api/cgi-bin/scripts_run.py —— 运行脚本"""

import sys

from duck_utils.cgi_util import run_handler
from duck_utils.server.scripts_api import ScriptsRunHandler

if __name__ == "__main__":
    sys.exit(run_handler(ScriptsRunHandler, "/api/scripts/run"))
