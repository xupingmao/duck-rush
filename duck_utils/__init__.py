# -*- coding:utf-8 -*-
# @author xupingmao <578749341@qq.com>
# @since 2020/11/21 11:35:05
# @modified 2020/12/06 16:42:50
"""duck_utils 公共工具包。

``SqliteTableManager`` / ``JsonlStore`` / ``InstallMeta`` 三个常用导出通过
PEP 562 的模块级 ``__getattr__`` 惰性加载：只有真正访问时才 import 对应子模块，
避免 ``import duck_utils`` 就把 sqlite/jsonl/安装元数据等依赖全部拉起来。
原有 ``from duck_utils import SqliteTableManager`` 写法保持不变。
"""

from typing import Any, Dict, Tuple

# 导出名 -> (子模块, 子模块内的名字)
_LAZY_EXPORTS: Dict[str, Tuple[str, str]] = {
    "SqliteTableManager": ("duck_utils.sqlite_util", "SqliteTableManager"),
    "JsonlStore": ("duck_utils.jsonl_util", "JsonlStore"),
    "InstallMeta": ("duck_utils.duck_meta", "InstallMeta"),
}


def __getattr__(name: str) -> Any:
    """首次访问惰性导出时加载子模块，并缓存到模块全局避免重复查找。"""
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError("module %r has no attribute %r" % (__name__, name))
    module_name, attr_name = target
    value: Any = getattr(__import__(module_name, fromlist=[attr_name]), attr_name)
    globals()[name] = value
    return value


def __dir__() -> Any:
    """让 dir(duck_utils) 与自动补全也能看到惰性导出。"""
    return sorted(set(globals()) | set(_LAZY_EXPORTS))
