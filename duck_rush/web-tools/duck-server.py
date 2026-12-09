#!/usr/bin/env python3
"""HTTP 服务兼容入口。

服务端实现已迁移到 ``server/`` 目录；保留本文件是为了兼容
``duck-web-tools.py`` 中写死的启动路径，以及直接执行
``python duck-server.py`` 的用法。
"""

import os
import runpy
import sys


def main() -> None:
    web_tools_dir = os.path.dirname(os.path.abspath(__file__))
    if web_tools_dir not in sys.path:
        sys.path.insert(0, web_tools_dir)
    runpy.run_module("server.duck_server", run_name="__main__")


if __name__ == "__main__":
    main()
