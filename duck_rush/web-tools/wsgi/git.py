#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/git.py —— duck-git 的 Web 数据接口。

对外 API 路径 ``/api/git``，与 ``duck-git`` CLI 共用 ``duck_utils.server.git_util``：

- ``GET /api/wsgi/git.py?endpoint=overview&repo=<path>`` 只读查询；
- ``POST /api/wsgi/git.py`` JSON ``{"endpoint": "action", "action": "fetch", ...}``
  执行白名单内的 git 操作，返回 ``{success, code, data, message}``。

支持的 endpoint：overview / status / log / branches / diff / commit_files /
remotes / tags / stashes / contributors / tools / repos / action。

仅允许本机访问；不接受任意 git 命令行，分支名、引用与文件路径均经校验。
"""

import json
import sys
from typing import Any, Dict, Optional

from duck_utils.server.cgi_util import ApiResult
from duck_utils.server.git_util import (
    ALLOWED_CLIENT_HOSTS,
    ENDPOINTS,
    GitError,
    dispatch,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    return ApiResult.ok(data, message).to_dict()


def fail(message: str, code: str = "400") -> Dict[str, Any]:
    return ApiResult.error(message, code).to_dict()


class GitHandler:
    """git 业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code="403")
        return None

    def _parse_json(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            return {}
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise GitError("请求体不是合法 JSON: %s" % exc)
        if not isinstance(data, dict):
            raise GitError("请求体必须是 JSON 对象")
        return data

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        endpoint = str(request.query.get("endpoint") or "overview")
        try:
            if endpoint not in ENDPOINTS:
                raise GitError("不支持的接口: %s" % endpoint, code=404)
            return ok(dispatch(endpoint, request.query))
        except GitError as exc:
            return fail(str(exc), code=str(exc.code))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._parse_json(request)
            endpoint = str(data.get("endpoint") or request.query.get("endpoint") or "action")
            if endpoint not in ENDPOINTS:
                raise GitError("不支持的接口: %s" % endpoint, code=404)
            return ok(dispatch(endpoint, request.query, data))
        except GitError as exc:
            return fail(str(exc), code=str(exc.code))


app = make_app(GitHandler, "/api/git")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
