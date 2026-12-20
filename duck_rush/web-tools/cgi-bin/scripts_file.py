#!/usr/bin/env python3
"""CGI 脚本：/api/cgi-bin/scripts_file.py —— 读取/删除脚本文件"""

import sys

from duck_utils.cgi_util import run_handler
from duck_utils.server.scripts_api import ScriptsFileHandler

if __name__ == "__main__":
    sys.exit(run_handler(ScriptsFileHandler, "/api/scripts/file"))
