# -*- coding: utf-8 -*-
"""CGI 协议层的兼容转发模块。

实现已迁入 ``duck_utils.cgi_util`` 供其他模块复用；本文件仅保留原有导入路径，
避免既有调用方与测试被打破。

新代码请直接写::

    from duck_utils.cgi_util import CgiResponse, run_cgi
"""

from duck_utils.cgi_util import (
    APIResponse,
    ApiResult,
    CgiResponse,
    Request,
    dispatch,
    parse_cgi_output,
    parse_query,
    read_body,
    reason_phrase,
    run_cgi,
    write_cgi_output,
)

__all__ = [
    "APIResponse",
    "ApiResult",
    "CgiResponse",
    "Request",
    "dispatch",
    "parse_cgi_output",
    "parse_query",
    "read_body",
    "reason_phrase",
    "run_cgi",
    "write_cgi_output",
]
