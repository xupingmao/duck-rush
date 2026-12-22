# -*- coding: utf-8 -*-
"""duck-curl 共享核心：模拟 curl 基本功能的 HTTP 客户端。

CLI（``duck_rush/network/duck-curl.py``）与 Web/WSGI（``duck_rush/web-tools/wsgi/curl.py``）
共用本模块，保证两种交互方式的行为一致：

- 支持 GET/POST/PUT/PATCH/DELETE/HEAD/OPTIONS 等任意方法；
- 支持自定义请求头、查询参数、raw/JSON/form-urlencoded/multipart 请求体；
- 支持 Basic Auth、Cookie、Referer、User-Agent、gzip/deflate 解压；
- 支持 -L 重定向跟随、-k 跳过 TLS 校验、-m 超时、-f HTTP 错误退出码；
- 仅允许 http/https 协议，避免 file:// 等本地资源被访问。

仅依赖 Python 标准库。
"""

import base64
import gzip
import mimetypes
import os
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from email.message import Message
from http import HTTPStatus
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_USER_AGENT = "duck-curl/1.0"
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_REDIRECTS = 30
MAX_ERROR_BODY = 4096

# curl 风格的退出码
EXIT_OK = 0
EXIT_USAGE = 1
EXIT_FAILED_INIT = 2
EXIT_COULDNT_RESOLVE_HOST = 6
EXIT_COULDNT_CONNECT = 7
EXIT_OPERATION_TIMEOUTED = 28
EXIT_HTTP_RETURNED_ERROR = 22


class CurlError(Exception):
    """请求构造或传输过程中的错误，携带 curl 风格退出码。"""

    def __init__(self, message: str, code: int = EXIT_USAGE) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class CurlOptions:
    """一次 HTTP 请求的全部选项（调用方一律使用关键字参数）。"""

    url: str
    method: Optional[str] = None
    headers: List[str] = field(default_factory=list)
    query: List[str] = field(default_factory=list)
    data: Optional[str] = None
    data_raw: Optional[str] = None
    data_binary: Optional[str] = None
    data_urlencode: List[str] = field(default_factory=list)
    json_data: Optional[str] = None
    form: List[str] = field(default_factory=list)
    get: bool = False
    head: bool = False
    user_agent: Optional[str] = None
    referer: Optional[str] = None
    cookie: Optional[str] = None
    cookie_jar: Optional[str] = None
    basic_auth: Optional[str] = None
    timeout: float = DEFAULT_TIMEOUT
    connect_timeout: Optional[float] = None
    follow_redirects: bool = False
    max_redirects: int = DEFAULT_MAX_REDIRECTS
    insecure: bool = False
    compressed: bool = False
    fail: bool = False
    max_bytes: Optional[int] = None
    verbose: bool = False
    trace: Optional[Callable[[str], None]] = None


@dataclass
class CurlResult:
    """一次 HTTP 请求的完整结果。"""

    url: str
    status: int
    reason: str
    headers: List[Tuple[str, str]] = field(default_factory=list)
    body: bytes = b""
    elapsed: float = 0.0
    redirects: List[str] = field(default_factory=list)
    truncated: bool = False
    exit_code: int = EXIT_OK
    error: Optional[str] = None

    @property
    def content_type(self) -> str:
        """响应 Content-Type（不含 charset 等参数）。"""
        value = self.get_header("Content-Type")
        return value.split(";")[0].strip()

    @property
    def text(self) -> str:
        """按响应字符集解码响应体；无法识别时回退 UTF-8。"""
        encoding = "utf-8"
        content_type = self.get_header("Content-Type")
        if "charset=" in content_type.lower():
            idx = content_type.lower().find("charset=")
            candidate = content_type[idx + len("charset="):].split(";")[0].strip().strip('"')
            if candidate:
                encoding = candidate
        try:
            return self.body.decode(encoding, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")

    def get_header(self, name: str) -> str:
        """获取最后一个同名响应头的值（大小写不敏感）。"""
        target = name.lower()
        found = ""
        for key, value in self.headers:
            if key.lower() == target:
                found = value
        return found

    def to_dict(self, max_text_chars: int = 200000) -> Dict[str, Any]:
        """转成 Web/WSGI 便于消费的字典；二进制响应体用 base64 表示。"""
        text = self.text
        is_binary = _looks_binary(self.body)
        payload: Dict[str, Any] = {
            "url": self.url,
            "status": self.status,
            "reason": self.reason,
            "headers": [{"key": k, "value": v} for k, v in self.headers],
            "body": text[:max_text_chars],
            "body_base64": base64.b64encode(self.body[:max_text_chars * 2]).decode("ascii")
            if is_binary else None,
            "binary": is_binary,
            "truncated": self.truncated,
            "size": len(self.body),
            "elapsed": round(self.elapsed, 4),
            "redirects": list(self.redirects),
            "content_type": self.content_type,
            "error": self.error,
        }
        return payload


def _looks_binary(raw: bytes) -> bool:
    """根据前若干字节判断是否二进制内容。"""
    sample = raw[:4096]
    if b"\x00" in sample:
        return True
    try:
        sample.decode("utf-8")
        return False
    except UnicodeDecodeError:
        return True


def _emit(options: CurlOptions, message: str) -> None:
    """输出 verbose 跟踪信息。"""
    if options.verbose and options.trace is not None:
        options.trace(message)


def reason_phrase(status: int) -> str:
    """返回状态码对应的英文短语，未知状态码留空。"""
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return ""


def normalize_url(url: str) -> str:
    """补全缺失的协议前缀，并校验只允许 http/https。"""
    cleaned = str(url or "").strip()
    if not cleaned:
        raise CurlError("缺少请求 URL", EXIT_USAGE)
    if "://" not in cleaned:
        cleaned = "http://" + cleaned.lstrip("/")
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise CurlError("仅支持 http/https 协议: %s" % parsed.scheme, EXIT_USAGE)
    if not parsed.netloc or not parsed.hostname:
        raise CurlError("URL 缺少主机名: %s" % cleaned, EXIT_USAGE)
    return cleaned


def _parse_headers(header_list: List[str]) -> Tuple[Dict[str, str], List[str]]:
    """解析 ``-H "K: V"`` 列表；值为空表示删除该默认头。返回 (头字典, 删除的键)。"""
    headers: Dict[str, str] = {}
    removed: List[str] = []
    for item in header_list:
        if ":" not in item:
            raise CurlError("请求头格式错误（应为 'Key: Value'）: %s" % item, EXIT_USAGE)
        key, value = item.split(":", 1)
        key = key.strip()
        if not key:
            raise CurlError("请求头名称不能为空: %s" % item, EXIT_USAGE)
        value = value.strip()
        if not value:
            # curl 约定：-H "Header:" 表示移除该头
            for existing in list(headers.keys()):
                if existing.lower() == key.lower():
                    del headers[existing]
            removed.append(key.lower())
        else:
            for existing in list(headers.keys()):
                if existing.lower() == key.lower():
                    del headers[existing]
            headers[key] = value
    return headers, removed


def _merge_query(url: str, extra: List[str]) -> str:
    """把 ``--query`` / ``-G`` 的参数合并到 URL 查询串。"""
    if not extra:
        return url
    parsed = urllib.parse.urlsplit(url)
    existing = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    pairs: List[Tuple[str, str]] = list(existing)
    for item in extra:
        if "=" in item:
            key, value = item.split("=", 1)
            pairs.append((key, value))
        else:
            pairs.append((item, ""))
    query = urllib.parse.urlencode(pairs)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, parsed.fragment))


def _build_multipart(form: List[str]) -> Tuple[bytes, str]:
    """构造 multipart/form-data 请求体，返回 (body, Content-Type)。"""
    boundary = "----DuckCurlBoundary" + os.urandom(8).hex()
    chunks: List[bytes] = []
    for item in form:
        if "=" not in item:
            raise CurlError("表单项格式错误（应为 'key=value'）: %s" % item, EXIT_USAGE)
        key, value = item.split("=", 1)
        chunks.append(("--%s\r\n" % boundary).encode("utf-8"))
        if value.startswith("@") and len(value) > 1:
            fpath = value[1:]
            try:
                with open(fpath, "rb") as fp:
                    file_data = fp.read()
            except OSError as exc:
                raise CurlError("读取表单文件失败 %s: %s" % (fpath, exc), EXIT_USAGE)
            filename = os.path.basename(fpath)
            ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            chunks.append(
                ('Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
                 'Content-Type: %s\r\n\r\n' % (key, filename, ctype)).encode("utf-8")
            )
            chunks.append(file_data)
        else:
            chunks.append(
                ('Content-Disposition: form-data; name="%s"\r\n\r\n' % key).encode("utf-8")
            )
            chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")
    chunks.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(chunks), "multipart/form-data; boundary=" + boundary


def build_request(options: CurlOptions) -> Tuple[str, str, Dict[str, str], Optional[bytes]]:
    """根据选项构造最终 (url, method, headers, body)。"""
    url = normalize_url(options.url)
    headers, removed = _parse_headers(options.headers)
    has_lower = {key.lower() for key in headers}

    # body 来源（优先级与 curl 一致：多个 -d 用 & 拼接）
    data_parts: List[str] = []
    for candidate in (options.data, options.data_raw, options.data_binary):
        if candidate is None:
            continue
        if isinstance(candidate, (list, tuple)):
            data_parts.extend(str(part) for part in candidate)
        else:
            data_parts.append(str(candidate))
    data_parts.extend(options.data_urlencode)

    body: Optional[bytes] = None
    if options.get:
        query_items = list(options.query)
        if data_parts:
            query_items.extend(part for part in "&".join(data_parts).split("&") if part)
        url = _merge_query(url, query_items)
    else:
        url = _merge_query(url, options.query)
        if options.json_data is not None:
            body = options.json_data.encode("utf-8")
            if "content-type" not in has_lower and "content-type" not in removed:
                headers["Content-Type"] = "application/json; charset=utf-8"
        elif options.form:
            body, form_type = _build_multipart(options.form)
            if "content-type" not in has_lower and "content-type" not in removed:
                headers["Content-Type"] = form_type
        elif data_parts:
            joined = "&".join(data_parts)
            if options.data_urlencode and not (options.data or options.data_raw or options.data_binary):
                joined = urllib.parse.urlencode(urllib.parse.parse_qsl(joined, keep_blank_values=True))
            body = joined.encode("utf-8")
            if "content-type" not in has_lower and "content-type" not in removed:
                headers["Content-Type"] = "application/x-www-form-urlencoded"

    if options.head:
        method = "HEAD"
    elif options.method:
        method = options.method.upper()
    elif body is not None:
        method = "POST"
    else:
        method = "GET"

    # 默认请求头，仅在未显式提供或未显式删除时填充
    ua = options.user_agent if options.user_agent is not None else DEFAULT_USER_AGENT
    if "user-agent" not in has_lower and "user-agent" not in removed:
        headers["User-Agent"] = ua
    if options.referer is not None and "referer" not in has_lower and "referer" not in removed:
        headers["Referer"] = options.referer
    if options.cookie is not None and "cookie" not in has_lower and "cookie" not in removed:
        headers["Cookie"] = options.cookie
    if options.basic_auth is not None and "authorization" not in has_lower and "authorization" not in removed:
        token = base64.b64encode(options.basic_auth.encode("utf-8")).decode("ascii")
        headers["Authorization"] = "Basic " + token
    if options.compressed and "accept-encoding" not in has_lower and "accept-encoding" not in removed:
        headers["Accept-Encoding"] = "gzip, deflate"

    return url, method, headers, body


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁用 urllib 自动重定向，由 execute_curl 自行控制以精确实现 -L。"""

    def redirect_request(
        self, req: urllib.request.Request, fp: Any, code: int, msg: str,
        headers: Message, newurl: str,
    ) -> Optional[urllib.request.Request]:
        return None


def _make_opener(insecure: bool) -> urllib.request.OpenerDirector:
    """构造 urllib opener；insecure=True 时跳过 TLS 证书校验。"""
    handlers: List[Any] = [_NoRedirectHandler()]
    if insecure:
        ctx = ssl._create_unverified_context()
        handlers.append(urllib.request.HTTPSHandler(context=ctx))
    opener = urllib.request.build_opener(*handlers)
    # 清空 urllib 默认头（User-Agent / Accept-Encoding），由 build_request 完全控制
    opener.addheaders = []
    return opener


def _decompress(raw: bytes, encoding: str) -> bytes:
    """按 Content-Encoding 解压响应体；失败时原样返回。"""
    enc = encoding.strip().lower()
    try:
        if enc == "gzip":
            return gzip.decompress(raw)
        if enc == "deflate":
            try:
                return zlib.decompress(raw)
            except zlib.error:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
    except (OSError, zlib.error, EOFError):
        return raw
    return raw


def _read_limited(stream: Any, max_bytes: Optional[int]) -> Tuple[bytes, bool]:
    """分块读取响应体，受 max_bytes 限制时截断并标记。"""
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        if max_bytes is not None and total + len(chunk) > max_bytes:
            chunks.append(chunk[:max(0, max_bytes - total)])
            total = max_bytes
            return b"".join(chunks), True
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks), False


def save_cookie_jar(path: str, headers: List[Tuple[str, str]], url: str) -> None:
    """把响应里的 Set-Cookie 以 Netscape cookie jar 格式写入文件。"""
    parsed = urllib.parse.urlsplit(url)
    lines = ["# Netscape HTTP Cookie File", "# Generated by duck-curl", ""]
    for key, value in headers:
        if key.lower() != "set-cookie":
            continue
        pair = value.split(";", 1)[0]
        if "=" not in pair:
            continue
        name, cookie_value = pair.split("=", 1)
        domain = parsed.hostname or ""
        lines.append("\t".join([
            domain, "FALSE", parsed.path or "/", "FALSE", "0",
            name.strip(), cookie_value.strip(),
        ]))
    with open(path, "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines) + "\n")


def _classify_error(exc: Exception) -> CurlError:
    """把传输层异常映射为 curl 风格错误。"""
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return CurlError("操作超时", EXIT_OPERATION_TIMEOUTED)
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, socket.gaierror):
            return CurlError("无法解析主机: %s" % reason, EXIT_COULDNT_RESOLVE_HOST)
        return CurlError("连接失败: %s" % reason, EXIT_COULDNT_CONNECT)
    if isinstance(exc, OSError):
        return CurlError("请求失败: %s" % exc, EXIT_COULDNT_CONNECT)
    return CurlError("请求失败: %s" % exc, EXIT_USAGE)


def execute_curl(options: CurlOptions) -> CurlResult:
    """执行一次 HTTP 请求，返回 ``CurlResult``；不抛网络异常，错误记入 result.error。"""
    start = time.monotonic()
    redirects: List[str] = []
    opener = _make_opener(options.insecure)
    timeout = options.timeout if options.timeout > 0 else DEFAULT_TIMEOUT

    try:
        url, method, headers, body = build_request(options)
        current_url = url
        current_method = method
        current_body = body
        current_headers = dict(headers)

        for _ in range(max(1, options.max_redirects) + 1):
            _emit(options, "* 请求 %s %s" % (current_method, current_url))
            req = urllib.request.Request(
                current_url, data=current_body, headers=current_headers,
                method=current_method,
            )
            for key, value in current_headers.items():
                _emit(options, "> %s: %s" % (key, value))

            try:
                resp = opener.open(req, timeout=timeout)
                status = int(resp.status)
                resp_headers = list(resp.headers.items())
                stream = resp
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                resp_headers = list(exc.headers.items())
                stream = exc

            try:
                raw, truncated = _read_limited(stream, options.max_bytes)
            finally:
                try:
                    stream.close()
                except OSError:
                    pass

            for key, value in resp_headers:
                _emit(options, "< %s: %s" % (key, value))
            _emit(options, "< HTTP/1.1 %d %s" % (status, reason_phrase(status)))

            location = ""
            for key, value in resp_headers:
                if key.lower() == "location":
                    location = value
            is_redirect = status in (301, 302, 303, 307, 308) and bool(location)

            if not is_redirect:
                encoding = ""
                for key, value in resp_headers:
                    if key.lower() == "content-encoding":
                        encoding = value
                if encoding:
                    raw = _decompress(raw, encoding)
                result = CurlResult(
                    url=current_url,
                    status=status,
                    reason=reason_phrase(status),
                    headers=resp_headers,
                    body=raw,
                    elapsed=time.monotonic() - start,
                    redirects=redirects,
                    truncated=truncated,
                    exit_code=EXIT_HTTP_RETURNED_ERROR
                    if options.fail and status >= 400 else EXIT_OK,
                )
                if options.cookie_jar:
                    save_cookie_jar(options.cookie_jar, resp_headers, current_url)
                return result

            if not options.follow_redirects:
                return CurlResult(
                    url=current_url, status=status, reason=reason_phrase(status),
                    headers=resp_headers, body=raw, elapsed=time.monotonic() - start,
                    redirects=redirects, truncated=truncated,
                )

            if len(redirects) >= options.max_redirects:
                raise CurlError("重定向次数超过上限: %d" % options.max_redirects, EXIT_USAGE)

            next_url = urllib.parse.urljoin(current_url, location)
            next_url = normalize_url(next_url)
            redirects.append("%s -> %s (%d)" % (current_url, next_url, status))
            _emit(options, "* 重定向到 %s" % next_url)

            # 与 curl -L 一致：301/302/303 时 POST 改为 GET 并丢弃请求体；307/308 保留
            if status in (301, 302, 303) and current_method.upper() == "POST":
                current_method = "GET"
                current_body = None
                for key in list(current_headers.keys()):
                    if key.lower() in ("content-type", "content-length", "transfer-encoding"):
                        del current_headers[key]
            current_url = next_url

        raise CurlError("重定向次数超过上限: %d" % options.max_redirects, EXIT_USAGE)
    except CurlError as exc:
        return CurlResult(
            url=options.url, status=0, reason="", elapsed=time.monotonic() - start,
            redirects=redirects, error=str(exc), exit_code=exc.code,
        )
    except Exception as exc:
        wrapped = _classify_error(exc)
        return CurlResult(
            url=options.url, status=0, reason="", elapsed=time.monotonic() - start,
            redirects=redirects, error=str(wrapped), exit_code=wrapped.code,
        )


def format_write_out(template: str, result: CurlResult) -> str:
    """展开 ``-w/--write-out`` 常用变量。"""
    values = {
        "http_code": str(result.status),
        "time_total": "%.3f" % result.elapsed,
        "size_download": str(len(result.body)),
        "url_effective": result.url,
        "content_type": result.content_type,
        "num_redirects": str(len(result.redirects)),
        "method": "",
    }
    output: List[str] = []
    index = 0
    while index < len(template):
        if template.startswith("%{", index):
            end = template.find("}", index + 2)
            if end >= 0:
                key = template[index + 2:end]
                output.append(values.get(key, ""))
                index = end + 1
                continue
        output.append(template[index])
        index += 1
    return "".join(output)
