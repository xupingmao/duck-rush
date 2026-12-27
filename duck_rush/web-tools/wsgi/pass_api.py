#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/pass_api.py —— 加密账号密码保险箱接口（GET/POST）。

与 ``duck-pass`` CLI 共用 ``duck_utils.server.pass_util``（加密文件 + 访问日志）。
所有需要保险箱内容的请求必须携带请求头 ``X-Duck-Vault-Key``，
其值为 UTF-8 口令的 base64 编码；口令既不落盘也不出现在 URL 中。
查看密码（GET action=get / POST action=reveal）会记录访问日志。

- ``GET ?action=status|defaults`` 保险箱状态与限额（无需口令）
- ``GET ?action=list&q=&tag=&sort=&limit=&offset=`` 列出账号（不含密码）
- ``GET ?action=get&id=<id>`` 读取密码并记录访问日志
- ``GET ?action=stats`` 访问频率统计与最近日志
- ``GET ?action=logs&limit=`` 访问日志明细
- ``GET ?action=generate&length=`` 生成随机强密码（无需口令）
- ``POST {"action":"init"}`` 用口令头中的口令创建保险箱
- ``POST {"action":"add"|"update"|"delete"|"reveal"}`` 账号增删改与查看密码
- ``POST {"action":"chpass", "new_passphrase": ...}`` 修改口令重新加密
- ``POST {"action":"generate", ...}`` 生成随机强密码

仅允许本机访问；响应统一为 ``{success, code, data, message}``，禁止缓存。
"""

import base64
import json
import sys
from typing import Any, Dict, Iterable, Optional

from duck_utils.server.cgi_util import ApiResult
from duck_utils.server.pass_util import (
    AuthError, VaultError, VaultStore, generate_password, get_pass_path,
    limits_dict, MAX_LOG_LIMIT, MAX_LIST_LIMIT, MIN_LIST_LIMIT,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
MAX_REQUEST_BYTES = 256 * 1024
KEY_HEADER = "X-Duck-Vault-Key"
NEW_KEY_HEADER = "X-Duck-Vault-New-Key"


def ok(data: Any = None, message: str = "ok") -> ApiResult:
    return ApiResult.ok(data, message)


def fail(message: str, code: str = "500") -> ApiResult:
    return ApiResult.error(message, code=code)


def _to_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None or str(value).strip() == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    raise VaultError("布尔参数无效: %s" % value)


def _clamp(value: Any, low: int, high: int, default: int) -> int:
    num = _to_int(value, default)
    assert num is not None
    return max(low, min(high, num))


def _decode_key(value: Any, header: str = KEY_HEADER) -> str:
    if not value:
        raise AuthError("请先在页面输入保险箱口令", code="401")
    try:
        raw = base64.b64decode(str(value).encode("ascii"), validate=True)
        return raw.decode("utf-8")
    except (UnicodeDecodeError, ValueError) as exc:
        raise AuthError("%s 格式无效（需为 UTF-8 口令的 base64）" % header) from exc


class PassHandler:
    """保险箱业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[ApiResult]:
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", "403")
        return None

    def _header(self, request: Any, name: str) -> str:
        return str(request.headers.get(name) or "").strip()

    def _unlock(self, request: Any) -> Any:
        from duck_utils.server import pass_util
        phrase = _decode_key(self._header(request, KEY_HEADER))
        return pass_util.VaultStore().open(phrase)

    def _require_id(self, data: Dict[str, Any]) -> int:
        rid = _to_int(data.get("id"))
        if rid is None or rid <= 0:
            raise VaultError("缺少有效的 id 参数")
        return rid

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise VaultError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise VaultError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise VaultError("请求体必须是 JSON 对象")
        return data

    def _status(self) -> ApiResult:
        status = VaultStore().status()
        status.update(limits_dict())
        status["max_list_limit"] = MAX_LIST_LIMIT
        status["max_log_limit"] = MAX_LOG_LIMIT
        status["max_request_bytes"] = MAX_REQUEST_BYTES
        return ok(status)

    def do_GET(self, request: Any) -> ApiResult:
        """查询保险箱状态、账号列表、密码（记日志）、统计与访问日志。"""
        self._res.headers["Cache-Control"] = "no-store"
        denied = self._check_client()
        if denied:
            return denied
        query = request.query
        action = str(query.get("action") or "list").strip().lower()
        try:
            if action in ("status", "defaults"):
                return self._status()
            if action == "generate":
                return ok({"password": generate_password(
                    length=_clamp(query.get("length"), 8, 128, 16),
                    use_symbols=_to_bool(query.get("symbols"), True),
                    exclude_ambiguous=_to_bool(query.get("ambiguous"), False),
                )})
            vault = self._unlock(request)
            if action == "list":
                items = vault.list_items(
                    query=str(query.get("q") or query.get("query") or ""),
                    tag=str(query.get("tag") or "").strip() or None,
                    order=str(query.get("sort") or "site"),
                )
                limit = _clamp(query.get("limit"), MIN_LIST_LIMIT, MAX_LIST_LIMIT, MAX_LIST_LIMIT)
                offset = max(0, _to_int(query.get("offset"), 0) or 0)
                return ok({
                    "items": items[offset:offset + limit],
                    "total": len(items),
                    "limit": limit,
                    "offset": offset,
                    "tags": vault.all_tags(),
                    "summary": vault.summary(),
                    "q": str(query.get("q") or ""),
                    "tag": str(query.get("tag") or ""),
                    "sort": str(query.get("sort") or "site"),
                })
            if action == "get":
                item = vault.get_item(self._require_id(query), reveal=True)
                return ok({"entry": item, "stats": vault.get_stats()})
            if action == "stats":
                return ok({"stats": vault.get_stats(), "summary": vault.summary()})
            if action == "logs":
                limit = _clamp(query.get("limit"), MIN_LIST_LIMIT, MAX_LOG_LIMIT, 50)
                logs = vault.get_logs(limit)
                return ok({"logs": logs, "total": len(logs)})
            raise VaultError("未知操作: %s" % action)
        except AuthError as exc:
            return fail(str(exc), "401")
        except (VaultError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> ApiResult:
        """创建保险箱、账号增删改、查看密码（记日志）与修改口令。"""
        self._res.headers["Cache-Control"] = "no-store"
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "").strip().lower()
            if action == "generate":
                return ok({"password": generate_password(
                    length=_clamp(data.get("length"), 8, 128, 16),
                    use_symbols=_to_bool(data.get("symbols"), True),
                    exclude_ambiguous=_to_bool(data.get("ambiguous"), False),
                )})
            if action == "init":
                from duck_utils.server import pass_util
                phrase = _decode_key(self._header(request, KEY_HEADER))
                vault = pass_util.VaultStore().init(phrase)
                return ok({"summary": vault.summary()}, message="保险箱已创建，请妥善保管口令")
            vault = self._unlock(request)
            if action == "add":
                entry = vault.add_item(
                    site=str(data.get("site") or ""),
                    account=str(data.get("account") or ""),
                    password=str(data.get("password") or ""),
                    registered=str(data.get("registered") or ""),
                    tags=data.get("tags"),
                    note=str(data.get("note") or ""),
                )
                return ok({"entry": entry}, message="已添加账号 #%d" % entry["id"])
            if action == "chpass":
                new_header = self._header(request, NEW_KEY_HEADER)
                new_phrase = _decode_key(new_header, NEW_KEY_HEADER) if new_header else str(
                    data.get("new_passphrase") or "")
                vault.change_passphrase(new_phrase)
                return ok({"changed": True}, message="已用新口令重新加密保险箱")

            rid = self._require_id(data)
            if action == "reveal":
                entry = vault.get_item(rid, reveal=True)
                return ok({"entry": entry, "stats": vault.get_stats()}, message="已记录访问日志")
            if action == "delete":
                if not vault.delete_item(rid):
                    raise VaultError("未找到账号 #%d" % rid)
                return ok({"id": rid, "deleted": True}, message="已删除账号 #%d" % rid)
            if action == "update":
                fields: Dict[str, Any] = {}
                for key in ("site", "account", "password", "registered", "tags", "note"):
                    if key in data and data[key] is not None:
                        fields[key] = data[key]
                if not fields:
                    raise VaultError("未提供任何要更新的字段")
                entry = vault.update_item(rid, **fields)
                return ok({"entry": entry}, message="已更新账号 #%d" % rid)
            raise VaultError("未知操作: %s" % action)
        except AuthError as exc:
            return fail(str(exc), "401")
        except (VaultError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))


_BASE_APP = make_app(PassHandler, "/api/pass")


def app(environ: Dict[str, Any], start_response: Any) -> Iterable[bytes]:
    """限制 POST 请求体大小，避免超大请求直接读入内存。"""
    try:
        length = int(str(environ.get("CONTENT_LENGTH", "0") or "0"))
    except ValueError:
        length = 0
    if length > MAX_REQUEST_BYTES:
        start_response("413 Payload Too Large", [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Cache-Control", "no-store"),
        ])
        body = fail("请求体过大（上限 %d 字节）" % MAX_REQUEST_BYTES).to_dict()
        return [json.dumps(body, ensure_ascii=False).encode("utf-8")]
    return _BASE_APP(environ, start_response)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
