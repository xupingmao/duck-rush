#!/usr/bin/env python3
"""CGI 脚本：/api/run_shell.py?command=<base64> —— 执行 base64 编码的 shell 命令。

保留通用命令执行能力（shell=True + 超时杀进程树），以独立 Python 脚本形式提供；
服务端以 shell=False 直接拉起本脚本，命令本身由脚本内部的通用层执行。
"""

import sys

from duck_utils.command_cgi_util import run_command_cgi

if __name__ == "__main__":
    sys.exit(run_command_cgi())
