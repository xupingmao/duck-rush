#!/usr/bin/env python3
"""CGI 入口：执行 base64 编码的 shell 命令，返回统一 ApiResult 结构。

web-tools 的业务命令（``python -m duck_utils.server.api_cli_util <spec>``）会被内联
执行器接管，直接在 CGI 进程内调用业务处理器，省掉一层 shell 与 Python 冷启动；
其它任意 shell 命令仍由通用层通过 shell=True 执行。
"""

import re
import sys
from typing import Optional

from duck_utils.server.command_cgi_util import CommandOutcome, run_command_cgi

# 兼容旧命令 ``-m server.api_cli_util`` 与新标准包路径
_INLINE_RE = re.compile(
    r"^\s*(?:\S*python\w*(?:\.exe)?|\S*py)\s+-m\s+"
    r"(?:server|duck_utils\.server)\.api_cli_util\s+(\S+)\s*$",
    re.IGNORECASE,
)


def inline_business_command(command: str) -> Optional[CommandOutcome]:
    """识别业务 shim 命令并在进程内执行；不认识的命令交回 shell。"""
    match = _INLINE_RE.match(command)
    if match is None:
        return None
    from duck_utils.server import api_cli_util

    outcome = api_cli_util.execute_spec(match.group(1))
    return CommandOutcome(outcome.stdout, outcome.stderr, outcome.returncode, False)


if __name__ == "__main__":
    sys.exit(run_command_cgi(inline_runner=inline_business_command))
