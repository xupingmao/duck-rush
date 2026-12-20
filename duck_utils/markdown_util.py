# -*- coding: utf-8 -*-
"""兼容转发层：``duck_utils.markdown_util`` 已迁移到 ``duck_utils.server.markdown_util``。

Markdown 接口公共能力（路径校验、编码探测、处理器基类）
新代码请使用::

    from duck_utils.server.markdown_util import ...

本模块把旧路径直接指向新模块对象（sys.modules 别名），既保持旧导入可用，
也避免同一实现被加载成两个模块对象导致类身份不一致。
"""

import sys
from duck_utils.server import markdown_util as _impl

sys.modules[__name__] = _impl
