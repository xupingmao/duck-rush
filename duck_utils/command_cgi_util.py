# -*- coding: utf-8 -*-
"""兼容转发层：``duck_utils.command_cgi_util`` 已迁移到 ``duck_utils.server.command_cgi_util``。

通用命令 CGI（base64 命令执行、超时 kill）
新代码请使用::

    from duck_utils.server.command_cgi_util import ...

本模块把旧路径直接指向新模块对象（sys.modules 别名），既保持旧导入可用，
也避免同一实现被加载成两个模块对象导致类身份不一致。
"""

import sys
from duck_utils.server import command_cgi_util as _impl

sys.modules[__name__] = _impl
