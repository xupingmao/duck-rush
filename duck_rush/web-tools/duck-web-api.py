#!/usr/bin/env python3
"""duck-web-api — 以 shell 命令方式调用 web-tools 的业务接口。

实际实现位于 ``duck_utils.server.api_cli_util``，本文件仅作为独立 CLI 入口，
便于 CGI 直接以 ``duck-web-api <base64-spec>`` 调用。

Usage:
    duck-web-api <base64-json-spec>    执行 web-tools 业务接口
    duck-web-api -h | --help           显示帮助信息
"""

import sys

from duck_utils.server.api_cli_util import main


if __name__ == "__main__":
    sys.exit(main())
