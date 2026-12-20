#!/usr/bin/env python3
"""WSGI 脚本：/api/run_shell.py?command=<base64> —— 执行 base64 编码的 shell 命令。

保留通用命令执行能力（shell=True + 超时杀进程树），以独立 Python 脚本形式提供；
服务端以 shell=False 直接拉起本脚本，命令本身由脚本内部的通用层执行。
"""

import sys

from duck_utils.server.command_cgi_util import execute_command_request
from duck_utils.server.wsgi_util import make_command_app, run_wsgi_cgi


app = make_command_app(execute_command_request)

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
