# -*- coding: utf-8 -*-
"""web-tools 业务接口的 shell shim：把 /api/* 处理器包装成命令行调用。

命令格式::

    python -m duck_utils.server.api_cli_util <base64(JSON spec)>

spec 形如 ``{"path": "/api/md/browse", "method": "GET", "query": {"dir": "..."}}``。
成功时把业务 ``data`` 以 JSON 写到 stdout 并以 0 退出；失败时把原因写到 stderr
并以业务码退出，由通用 CGI 层包装成统一的 ``ApiResult`` 响应。
"""

import base64
import json
import sys
from email.message import Message
from typing import Any, Dict, NamedTuple, Optional

from duck_utils.server.cgi_util import Request

USAGE = """Usage:
    duck-web-api <base64-json-spec>   执行 web-tools 业务接口
    duck-web-api -h | --help          显示帮助

spec 示例: {"path": "/api/md/browse", "method": "GET", "query": {"dir": ""}}
"""


class _ResponseStub:
    """业务处理器通过 self._res 输出响应；CLI 模式只需提供地址与空实现。"""

    client_address = ("127.0.0.1", 0)

    def send_response(self, code: int, message: Optional[str] = None) -> None:
        return None

    def send_header(self, key: str, value: str) -> None:
        return None

    def end_headers(self) -> None:
        return None

    def send_json(self, data: Any, status: int = 200) -> None:
        return None

    def send_text(self, text: str, status: int = 200) -> None:
        return None

    def send_error(self, code: int, message: Optional[str] = None) -> None:
        return None


def get_handlers() -> Dict[str, Any]:
    """汇总 Markdown 与脚本文工作台的业务处理器。"""
    from .markdown_api import HANDLERS as MARKDOWN_HANDLERS
    from .scripts_api import HANDLERS as SCRIPTS_HANDLERS

    handlers = dict(MARKDOWN_HANDLERS)
    handlers.update(SCRIPTS_HANDLERS)
    # 附件是二进制直出，走 HTTP 静态路由，不经 CLI
    handlers.pop("/api/md/asset", None)
    return handlers


def decode_spec(raw: str) -> Dict[str, Any]:
    """还原 base64 编码的请求描述。"""
    normalized = str(raw or "").strip().replace("-", "+").replace("_", "/")
    padded = normalized + "=" * (-len(normalized) % 4)
    data = base64.b64decode(padded).decode("utf-8")
    spec = json.loads(data)
    if not isinstance(spec, dict):
        raise ValueError("spec 必须是 JSON 对象")
    return spec


def build_request(spec: Dict[str, Any]) -> Request:
    """从 spec 构造 duck_utils.server.cgi_util.Request。"""
    raw_query = spec.get("query") or {}
    query = {str(k): str(v) for k, v in dict(raw_query).items()}
    if "body_base64" in spec:
        body = base64.b64decode(str(spec["body_base64"]))
    elif "body" in spec and spec["body"] is not None:
        body = json.dumps(spec["body"], ensure_ascii=False).encode("utf-8")
    else:
        body = b""
    method = str(spec.get("method") or "GET").upper()
    path = str(spec.get("path") or "/")
    return Request(path, query, body, method, Message(), ("127.0.0.1", 0))


class CliOutcome(NamedTuple):
    """一次业务执行的原始输出，供 CLI 与进程内 CGI 复用。"""

    stdout: bytes
    stderr: bytes
    returncode: int


def execute_spec(raw: str) -> CliOutcome:
    """执行 base64 spec 对应的业务接口，返回 (stdout, stderr, returncode)。

    不直接写 sys.stdout/stderr，便于 CGI 内联执行时捕获输出，也便于单测。
    """
    try:
        spec = decode_spec(raw)
        request = build_request(spec)
    except Exception as exc:
        return CliOutcome(b"", ("请求参数无效: %s" % exc).encode("utf-8"), 2)

    handler_class = get_handlers().get(request.path.rstrip("/") or "/")
    if handler_class is None:
        return CliOutcome(b"", ("未知接口: %s" % request.path).encode("utf-8"), 404)

    try:
        handler = handler_class()
        handler._res = _ResponseStub()
        action = getattr(handler, "do_" + request.method, None)
        if action is None:
            return CliOutcome(
                b"", ("不支持的方法: %s" % request.method).encode("utf-8"), 405
            )
        result = action(request)
    except Exception as exc:
        return CliOutcome(b"", ("接口执行失败: %s" % exc).encode("utf-8"), 500)

    if not isinstance(result, dict):
        return CliOutcome(b"", "接口返回格式无效".encode("utf-8"), 500)
    code = result.get("code", 0)
    if code not in (0, "0", 200, "200"):
        detail = str(result.get("message") or "接口执行失败")
        try:
            returncode = int(code)
        except (TypeError, ValueError):
            returncode = 1
        return CliOutcome(b"", detail.encode("utf-8"), returncode)

    data = result.get("data")
    stdout = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
    return CliOutcome(stdout, b"", 0)


def write_outcome(outcome: CliOutcome) -> None:
    """把执行结果写到真实 stdout/stderr（CLI 入口使用）。"""
    if outcome.stdout:
        sys.stdout.buffer.write(outcome.stdout)
        sys.stdout.buffer.write(b"\n")
        sys.stdout.buffer.flush()
    if outcome.stderr:
        sys.stderr.buffer.write(outcome.stderr)
        sys.stderr.buffer.write(b"\n")
        sys.stderr.buffer.flush()


def main(argv: Optional[list] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help"):
        print(USAGE.strip())
        return 0
    if len(args) != 1:
        print(USAGE.strip(), file=sys.stderr)
        return 2

    outcome = execute_spec(args[0])
    write_outcome(outcome)
    return outcome.returncode


if __name__ == "__main__":
    sys.exit(main())
