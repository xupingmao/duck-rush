# -*- coding: utf-8 -*-
"""服务器相关能力的统一实现类包（标准 Python 包）。

所有 HTTP / CGI / WSGI 协议、worker 池、启动器与 web-tools 业务接口都集中在本包。
本包随 ``duck_utils`` 一起安装，调用方使用标准导入即可，无需修改 sys.path::

    from duck_utils.server import duck_server
    from duck_utils.server.webserver_util import DuckServer
    from duck_utils.server.api_cli_util import execute_spec

分层：

- 基础设施：``webserver_util``（HTTP + 路由）、``cgi_util``（CGI 协议）、
  ``wsgi_util``（WSGI 适配）、``cgi_worker_pool``（worker 池 + 热加载）、
  ``command_cgi_util``（命令执行）、``server_launcher``（启动/停止）；
- 业务接口：``duck_server``、``scripts_api``、``markdown_api``、``markdown_util``；
- 兼容入口：``api_cli_util``、``cgibin/``。

``duck_utils.<模块名>`` 的旧路径保留为薄转发层，仅用于兼容既有调用方。
"""
