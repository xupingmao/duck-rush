#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/userdata_api.py —— duck-rush 用户数据管理接口。

对外 API 路径 ``/api/userdata``，与 ``duck-userdata`` CLI 共用
``duck_utils.server.userdata_util`` 数据层，管理 ``~/.duck-rush/data``：

- ``GET ?action=overview`` 概览统计（默认）
- ``GET ?action=browse&path=<rel>&limit=N`` 浏览目录
- ``GET ?action=preview&path=<rel>&lines=N`` 安全预览文件内容
- ``GET ?action=search&keyword=&content=1&path=&limit=N`` 文件名/内容搜索
- ``GET ?action=backup-info&file=<zip_path>`` 检查备份包
- ``POST {"action":"backup", "targets":[...], "out_file":"..."}`` 打包备份
- ``POST {"action":"restore", "file":"...", "targets":[...], "overwrite":true, "confirm":true}`` 恢复
- ``POST {"action":"write", "path":"...", "content":"...", "expected_mtime":...}`` 编辑文本文件
- ``POST {"action":"delete", "path":"...", "confirm":true}`` 删除文件或命令目录

仅允许本机访问；所有目标路径经数据根目录越界校验，危险操作要求 confirm。
响应统一为 ``{success, code, data, message}``。
"""

import json
import os
import sys
from typing import Any, Dict, Iterable, Optional

from duck_utils.server.userdata_util import (
    MAX_BACKUP_BYTES, MAX_PREVIEW_BYTES, UserDataError, backup, browse,
    get_data_root, get_home_dir, inspect_backup, overview, preview, remove,
    restore, search, write_text,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
MAX_REQUEST_BYTES = MAX_PREVIEW_BYTES + 1024 * 1024


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


def _to_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default


def _to_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None or str(value).strip() == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_float(value: Any) -> Optional[float]:
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_list(value: Any) -> Optional[list]:
    if value is None or value == "":
        return None
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    raise UserDataError("targets 必须是路径数组")


def _out_path(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text:
        return None
    full = os.path.abspath(os.path.expanduser(text))
    if not full.lower().endswith(".zip"):
        raise UserDataError("备份文件必须以 .zip 结尾")
    root = get_data_root()
    try:
        inside_root = os.path.commonpath([os.path.realpath(full), root]) == root
    except ValueError:
        inside_root = False
    if inside_root:
        raise UserDataError("备份文件不能写入用户数据目录内")
    return full


class UserdataHandler:
    """用户数据管理业务处理器：协议无关，只依赖 Request。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """用户数据属于本机隐私内容，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise UserDataError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise UserDataError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise UserDataError("请求体必须是 JSON 对象")
        return data

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """概览、浏览、预览、搜索与备份包检查。"""
        denied = self._check_client()
        if denied:
            return denied
        query = request.query
        action = str(query.get("action") or "overview").strip().lower()
        try:
            if action == "overview":
                return ok(overview())
            if action == "browse":
                return ok(browse(str(query.get("path") or ""),
                                 limit=_to_int(query.get("limit"), 500) or 500))
            if action == "preview":
                return ok(preview(str(query.get("path") or ""),
                                  lines=_to_int(query.get("lines"), 200) or 200))
            if action == "search":
                return ok(search(str(query.get("keyword") or ""),
                                 content=_to_bool(query.get("content")),
                                 rel_path=str(query.get("path") or ""),
                                 limit=_to_int(query.get("limit"), 200) or 200))
            if action == "backup-info":
                return ok(inspect_backup(str(query.get("file") or "")))
            raise UserDataError("未知操作: %s" % action)
        except (UserDataError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """备份、恢复、文本编辑与删除。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "").strip().lower()
            if action == "backup":
                return ok(backup(_to_list(data.get("targets")),
                                 _out_path(data.get("out_file"))), message="备份完成")
            if action == "restore":
                if not _to_bool(data.get("confirm")):
                    raise UserDataError("恢复会覆盖本地数据，请显式确认")
                return ok(restore(str(data.get("file") or ""),
                                  targets=_to_list(data.get("targets")),
                                  overwrite=_to_bool(data.get("overwrite"), True)),
                          message="恢复完成")
            if action == "write":
                content = data.get("content")
                if not isinstance(content, str):
                    raise UserDataError("content 必须是字符串")
                return ok(write_text(str(data.get("path") or ""), content,
                                     expected_mtime=_to_float(data.get("expected_mtime"))),
                          message="已保存")
            if action == "delete":
                if not _to_bool(data.get("confirm")):
                    raise UserDataError("删除操作需显式确认")
                return ok(remove(str(data.get("path") or "")), message="已删除")
            raise UserDataError("未知操作: %s" % action)
        except (UserDataError, ValueError, TypeError, OSError) as exc:
            return fail(str(exc))


_BASE_APP = make_app(UserdataHandler, "/api/userdata")


def app(environ: Dict[str, Any], start_response: Any) -> Iterable[bytes]:
    """限制 POST 请求体大小，避免超大请求直接读入内存。"""
    try:
        length = int(str(environ.get("CONTENT_LENGTH", "0") or "0"))
    except ValueError:
        length = 0
    if length > MAX_REQUEST_BYTES:
        start_response("413 Payload Too Large", [
            ("Content-Type", "application/json; charset=utf-8"),
        ])
        body = fail("请求体过大（上限 %d 字节，备份体积上限 %d 字节）"
                    % (MAX_REQUEST_BYTES, MAX_BACKUP_BYTES))
        return [json.dumps(body, ensure_ascii=False).encode("utf-8")]
    return _BASE_APP(environ, start_response)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
