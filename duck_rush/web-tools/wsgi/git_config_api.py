#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/git_config_api.py —— Git 配置管理接口。

对外 API 路径 ``/api/git-config``，共享 ``duck_utils.server.git_config_util``：

- ``GET ?action=overview&scope=global|system|local&repo=<path>`` 获取配置总览
- ``GET ?action=raw&scope=...&repo=<path>`` 读取原始配置文件
- ``POST {"action":"set", "scope":..., "key":..., "value":..., "repo":...}`` 写入配置项
- ``POST {"action":"unset", "scope":..., "key":..., "repo":..., "all":true}`` 删除配置项
- ``POST {"action":"save_raw", "scope":..., "content":..., "repo":...}`` 保存原始配置文件

仅允许本机访问；响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
from typing import Any, Dict, Optional

from duck_utils.server.cgi_util import ApiResult
from duck_utils.server.git_config_util import (
    ALLOWED_CLIENT_HOSTS,
    MAX_REQUEST_BYTES,
    GitConfigError,
    get_overview,
    get_raw_config,
    save_raw_config,
    set_entry,
    unset_entry,
    validate_scope,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    return ApiResult.ok(data, message).to_dict()


def fail(message: str, code: str = "400") -> Dict[str, Any]:
    return ApiResult.error(message, code).to_dict()


class GitConfigHandler:
    """git config 业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code="403")
        return None

    def _check_size(self, request: Any) -> Optional[Dict[str, Any]]:
        if len(request.body or b"") > MAX_REQUEST_BYTES:
            return fail("请求体超过上限 %d 字节" % MAX_REQUEST_BYTES, code="413")
        return None

    def _parse_json(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            return {}
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise GitConfigError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise GitConfigError("请求体必须是 JSON 对象")
        return data

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        params = dict(request.query)
        action = str(params.pop("action", "overview") or "overview")
        try:
            scope = validate_scope(str(params.get("scope") or "global"))
            repo = params.get("repo") or None
            if action == "overview":
                return ok(get_overview(scope, repo))
            if action == "raw":
                return ok(get_raw_config(scope, repo))
            raise GitConfigError("不支持的接口: %s" % action, code=404)
        except GitConfigError as exc:
            return fail(str(exc), code=str(exc.code))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        too_large = self._check_size(request)
        if too_large:
            return too_large
        try:
            data = self._parse_json(request)
            action = str(data.get("action") or "set")
            scope = str(data.get("scope") or "global")
            repo = data.get("repo") or None
            if action == "set":
                result = set_entry(
                    scope,
                    str(data.get("key") or ""),
                    str(data.get("value") or ""),
                    repo=repo,
                    replace_all=bool(data.get("replace_all", True)),
                )
                return ok(result, "配置已保存")
            if action == "unset":
                result = unset_entry(
                    scope,
                    str(data.get("key") or ""),
                    repo=repo,
                    all_values=bool(data.get("all", True)),
                )
                return ok(result, "配置已删除")
            if action == "save_raw":
                result = save_raw_config(scope, str(data.get("content") or ""), repo=repo)
                return ok(result, "配置文件已保存")
            raise GitConfigError("不支持的操作: %s" % action, code=404)
        except GitConfigError as exc:
            return fail(str(exc), code=str(exc.code))


app = make_app(GitConfigHandler, "/api/git-config")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
