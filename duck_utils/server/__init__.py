# -*- coding: utf-8 -*-
"""web-tools 服务端实现（标准 Python 包）。

本包随 ``duck_utils`` 一起安装，调用方使用标准导入即可，无需修改 sys.path::

    from duck_utils.server import duck_server
    from duck_utils.server.api_cli_util import execute_spec

通用 HTTP/CGI 协议在 ``duck_utils.webserver_util`` / ``duck_utils.cgi_util``；
本包只负责 web-tools 的业务路由、处理器与兼容 CLI/CGI 入口。
"""
