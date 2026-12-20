#!/usr/bin/env python3
"""HTTP 服务兼容入口。

服务端实现已迁移到 ``duck_utils.server`` 标准包；保留本文件是为了兼容
``python duck-server.py`` 的直接执行用法。
"""

import sys

from duck_utils.server.duck_server import main as server_main


if __name__ == "__main__":
    sys.exit(server_main())
