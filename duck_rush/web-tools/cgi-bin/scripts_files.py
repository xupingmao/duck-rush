#!/usr/bin/env python3
"""CGI 脚本：/api/cgi-bin/scripts_files.py —— 列出脚本文件"""

import sys

from duck_utils.cgi_util import run_handler
from duck_utils.server.scripts_api import ScriptsFilesHandler

if __name__ == "__main__":
    sys.exit(run_handler(ScriptsFilesHandler, "/api/scripts/files"))
