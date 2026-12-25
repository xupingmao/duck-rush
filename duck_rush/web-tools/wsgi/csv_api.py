#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/csv_api.py —— CSV 查看与编辑接口（GET/POST）。

对外 API 路径 ``/api/csv``，与 ``duck-csv`` CLI 共用
``duck_utils.server.csv_util`` 数据层：

- ``GET ?path=<file>&encoding=&delimiter=&header=1&offset=0&limit=N``
  读取 CSV 文件，返回表头、数据行、编码与分隔符等元信息；无 path 时返回默认配置。
- ``GET ?browse=<dir>`` 列出指定目录（省略时为用户主目录）下的子目录与 CSV/TSV 文件。
- ``POST`` JSON ``{"action": "save", ...}`` 原子保存整张表：
  ``path``, ``headers``, ``rows``, ``encoding``, ``delimiter``, ``has_header``，
  可选 ``expected_mtime`` 用于冲突检测；``{"action": "browse", "path": ...}`` 浏览目录；
  ``{"action": "mkdir", "path": ..., "name": ...}`` 新建子目录。

仅允许本机访问，仅允许读写 .csv / .tsv 文件，响应统一为
``{success, code, data, message}``。
"""

import json
import sys
from typing import Any, Dict, Iterable, Optional

from duck_utils.server.csv_util import (
    CSV_EXTENSIONS, MAX_COLS, MAX_FILE_BYTES, MAX_ROWS, SUPPORTED_DELIMITERS,
    SUPPORTED_ENCODINGS, CsvError, browse_dir, make_dir, normalize_delimiter,
    normalize_encoding, read_csv, resolve_path, write_csv,
)
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
MAX_REQUEST_BYTES = MAX_FILE_BYTES + 2 * 1024 * 1024


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 web-tools 的 APIResponse 结构）。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


def _to_bool(value: Any, default: bool = True) -> bool:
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


def _defaults() -> Dict[str, Any]:
    return {
        "encodings": list(SUPPORTED_ENCODINGS),
        "delimiters": [{"label": "逗号 ,", "value": ","},
                       {"label": "分号 ;", "value": ";"},
                       {"label": "制表符 Tab", "value": "\t"},
                       {"label": "竖线 |", "value": "|"}],
        "extensions": list(CSV_EXTENSIONS),
        "max_file_bytes": MAX_FILE_BYTES,
        "max_rows": MAX_ROWS,
        "max_cols": MAX_COLS,
    }


class CsvHandler:
    """CSV 业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """CSV 文件属于本机个人数据，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise CsvError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise CsvError("请求体不是合法 JSON: %s" % exc) from exc
        if not isinstance(data, dict):
            raise CsvError("请求体必须是 JSON 对象")
        return data

    def _check_extension(self, path: str) -> str:
        full = resolve_path(path)
        ext = full.lower().rsplit(".", 1)[-1] if "." in full else ""
        if "." + ext not in CSV_EXTENSIONS:
            raise CsvError("仅支持 .csv / .tsv 文件")
        return full

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """读取 CSV 文件或浏览目录。"""
        denied = self._check_client()
        if denied:
            return denied
        query = request.query
        try:
            browse = query.get("browse")
            if browse is not None:
                return ok(browse_dir(browse))

            path = str(query.get("path") or "").strip()
            if not path:
                return ok({"defaults": _defaults()})
            self._check_extension(path)
            limit = _to_int(query.get("limit"))
            offset = _to_int(query.get("offset"), 0) or 0
            table = read_csv(
                path,
                encoding=query.get("encoding") or "auto",
                delimiter=query.get("delimiter") or "auto",
                has_header=_to_bool(query.get("header"), True),
                limit=limit,
                offset=offset,
            )
            payload = table.to_dict()
            payload["defaults"] = _defaults()
            return ok(payload)
        except (CsvError, ValueError, TypeError) as exc:
            return fail(str(exc))

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """保存表格或浏览目录。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            action = str(data.get("action") or "").strip().lower()
            if action == "browse":
                return ok(browse_dir(data.get("path")))
            if action == "mkdir":
                return ok(make_dir(data.get("path"), str(data.get("name") or "")))
            if action != "save":
                raise CsvError("未知操作: %s" % action)

            path = str(data.get("path") or "").strip()
            full = self._check_extension(path)
            headers = data.get("headers")
            rows = data.get("rows")
            if not isinstance(headers, list) or not isinstance(rows, list):
                raise CsvError("headers 与 rows 必须是数组")
            if any(not isinstance(row, list) for row in rows):
                raise CsvError("rows 的每一项必须是数组")
            header_list = ["" if v is None else str(v) for v in headers]
            row_list = [
                ["" if cell is None else str(cell) for cell in row]
                for row in rows
            ]
            expected_raw = _to_float(data.get("expected_mtime"))
            info = write_csv(
                full,
                header_list,
                row_list,
                encoding=normalize_encoding(data.get("encoding")),
                delimiter=normalize_delimiter(data.get("delimiter")),
                has_header=_to_bool(data.get("has_header"), True),
                expected_mtime=expected_raw,
            )
            return ok(info, message="已保存")
        except (CsvError, ValueError, TypeError) as exc:
            return fail(str(exc))


_BASE_APP = make_app(CsvHandler, "/api/csv")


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
        body = fail("请求体过大（上限 %d 字节）" % MAX_REQUEST_BYTES)
        return [json.dumps(body, ensure_ascii=False).encode("utf-8")]
    return _BASE_APP(environ, start_response)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
