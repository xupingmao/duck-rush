# -*- coding: utf-8 -*-
# @description 模拟 curl 基本功能的 CLI 工具（同时提供 Web 交互页面）
"""duck-curl —— 模拟 curl 基本功能的命令行 HTTP 客户端，也提供 Web 交互页面。

用法:
  duck-curl <URL> [选项]
  duck-curl --web [--port PORT] [--no-browser]   打开 Web 交互页面

请求选项:
  -X, --request METHOD       请求方法（默认 GET，有请求体时默认 POST）
  -H, --header "K: V"        请求头，可重复；-H "Key:" 表示删除默认头
  -d, --data DATA            请求体（可重复，用 & 拼接；默认 POST）
      --data-raw DATA        同 -d，不做 URL 编码
      --data-binary DATA     同 -d，保留二进制原文
      --data-urlencode K=V   URL 编码的表单字段，可重复
      --json TEXT            JSON 请求体（自动设置 Content-Type）
  -F, --form "k=v"           multipart 表单，值以 @ 开头表示上传文件
  -G, --get                  把 -d/--data-urlencode 数据追加到 URL 查询串
      --query "k=v"          追加查询参数，可重复
  -u, --user USER:PASS       HTTP Basic 认证
  -b, --cookie "k=v; ..."    请求 Cookie
  -c, --cookie-jar FILE      把响应 Set-Cookie 写入文件
  -e, --referer URL          请求 Referer
  -A, --user-agent UA        自定义 User-Agent（默认 duck-curl/1.0）
      --compressed           发送 Accept-Encoding 并自动解压 gzip/deflate

输出选项:
  -i, --include              输出中包含响应头
  -I, --head                 只发送 HEAD 请求并输出响应头
  -o, --output FILE          把响应体写入文件
  -O, --remote-name          使用 URL 末段作为保存文件名
  -s, --silent               静默模式
  -S, --show-error           静默模式下仍显示错误
  -v, --verbose              输出请求/响应调试信息到 stderr
  -w, --write-out FORMAT     输出格式化信息，如 %{http_code} %{time_total}
      --pretty               JSON 响应自动格式化

行为选项:
  -L, --location             跟随 3xx 重定向
      --max-redirs N         最大重定向次数（默认 30）
  -k, --insecure             跳过 HTTPS 证书校验
  -m, --max-time SEC         总超时秒数（默认 30）
      --connect-timeout SEC  连接超时秒数
  -f, --fail                 HTTP >= 400 时以退出码 22 结束
      --max-bytes N          响应体最大字节数（超出截断）
      --web                  启动/复用 Web 工具中心并打开 curl 页面
      --port PORT            Web 模式端口
      --no-browser           Web 模式只启动服务不打开浏览器
  -h, --help                 显示本帮助

示例:
  duck-curl https://httpbin.org/get -H "Accept: application/json"
  duck-curl https://httpbin.org/post -d "a=1&b=2" -i
  duck-curl https://httpbin.org/post --json '{"name":"duck"}' --pretty
  duck-curl https://example.com -L -I
  duck-curl https://example.com/a.zip -o a.zip -w "HTTP %{http_code}, %{size_download} bytes\\n"
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.parse
from typing import Any, List, Optional

from duck_utils.curl_util import (
    DEFAULT_MAX_REDIRECTS,
    DEFAULT_TIMEOUT,
    CurlOptions,
    CurlResult,
    execute_curl,
    format_write_out,
)
from duck_utils.server import server_launcher
from duck_utils.server.duck_server import resolve_port

_TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
_WEB_TOOLS_DIR = os.path.join(os.path.dirname(_TOOL_DIR), "web-tools")
_SERVER_SCRIPT = os.path.join(_WEB_TOOLS_DIR, "duck-server.py")


def _write_out(text: str) -> None:
    """写文本到 stdout（不额外追加换行）。"""
    sys.stdout.write(text)
    sys.stdout.flush()


def _write_bytes(raw: bytes) -> None:
    """尽量以二进制写 stdout；无 buffer 时回退文本解码。"""
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(raw)
        buffer.flush()
    else:
        _write_out(raw.decode("utf-8", errors="replace"))


def _write_err(text: str) -> None:
    sys.stderr.write(text)
    sys.stderr.flush()


def _pretty_json(text: str) -> str:
    """JSON 文本格式化，失败时原样返回。"""
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except ValueError:
        return text


def _remote_filename(url: str) -> str:
    """从 URL 提取保存文件名。"""
    name = os.path.basename(urllib.parse.unquote(urllib.parse.urlsplit(url).path))
    return name or "curl-response.bin"


def _print_headers(result: CurlResult) -> None:
    """打印 HTTP 状态行与响应头。"""
    lines = ["HTTP/1.1 %d %s" % (result.status, result.reason)]
    lines.extend("%s: %s" % (key, value) for key, value in result.headers)
    _write_out("\n".join(lines) + "\n\n")


def _open_browser(url: str) -> bool:
    """跨平台打开浏览器。"""
    system = sys.platform
    try:
        if system == "win32":
            os.startfile(url)  # type: ignore[attr-defined]
        elif system == "darwin":
            subprocess.run(["open", url], check=True)
        else:
            subprocess.run(["xdg-open", url], check=True)
        print("已打开浏览器: " + url)
        return True
    except (subprocess.CalledProcessError, OSError) as exc:
        print("打开浏览器失败: %s，请手动访问 %s" % (exc, url), file=sys.stderr)
        return False


def cmd_web(args: argparse.Namespace) -> int:
    """复用 duck-server 打开 curl 页面。"""
    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/curl.html" % port
    process: Optional[Any] = None

    if not server_launcher.is_port_in_use(port):
        process = server_launcher.start_server(port, _SERVER_SCRIPT, cwd=_WEB_TOOLS_DIR)
        if process is None and not server_launcher.is_port_in_use(port):
            return 1
    else:
        print("复用已运行的服务 (端口 %d)" % port)

    if not args.no_browser:
        if not _open_browser(url):
            if process is not None:
                server_launcher.stop_server(process)
            return 1

    print("Web 交互页面: " + url)
    if process is None:
        return 0
    print("按 Ctrl+C 停止服务")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止服务...")
        server_launcher.stop_server(process)
        print("服务已停止")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """构造命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        prog="duck-curl", description="模拟 curl 基本功能的 HTTP 客户端", add_help=False,
    )
    parser.add_argument("url", nargs="?", default=None, help="请求 URL")
    parser.add_argument("-X", "--request", default=None, help="请求方法")
    parser.add_argument("-H", "--header", action="append", default=[], help="请求头，可重复")
    parser.add_argument("-d", "--data", action="append", default=[], help="请求体，可重复")
    parser.add_argument("--data-raw", action="append", default=[], help="同 -d")
    parser.add_argument("--data-binary", action="append", default=[], help="同 -d")
    parser.add_argument("--data-urlencode", action="append", default=[], help="URL 编码表单项")
    parser.add_argument("--json", dest="json_data", default=None, help="JSON 请求体")
    parser.add_argument("-F", "--form", action="append", default=[], help="multipart 表单项")
    parser.add_argument("-G", "--get", action="store_true", help="把请求体数据放入查询串")
    parser.add_argument("--query", action="append", default=[], help="追加查询参数")
    parser.add_argument("-u", "--user", default=None, help="Basic 认证 user:pass")
    parser.add_argument("-b", "--cookie", default=None, help="请求 Cookie")
    parser.add_argument("-c", "--cookie-jar", default=None, help="保存响应 Cookie")
    parser.add_argument("-e", "--referer", default=None, help="Referer")
    parser.add_argument("-A", "--user-agent", default=None, help="User-Agent")
    parser.add_argument("--compressed", action="store_true", help="自动解压 gzip/deflate")
    parser.add_argument("-i", "--include", action="store_true", help="包含响应头")
    parser.add_argument("-I", "--head", action="store_true", help="HEAD 请求，仅显示响应头")
    parser.add_argument("-o", "--output", default=None, help="响应体写入文件")
    parser.add_argument("-O", "--remote-name", action="store_true", help="按 URL 文件名保存")
    parser.add_argument("-s", "--silent", action="store_true", help="静默模式")
    parser.add_argument("-S", "--show-error", action="store_true", help="静默模式下显示错误")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试信息")
    parser.add_argument("-L", "--location", action="store_true", help="跟随重定向")
    parser.add_argument("--max-redirs", type=int, default=DEFAULT_MAX_REDIRECTS, help="最大重定向次数")
    parser.add_argument("-k", "--insecure", action="store_true", help="跳过 TLS 校验")
    parser.add_argument("-m", "--max-time", type=float, default=DEFAULT_TIMEOUT, help="超时秒数")
    parser.add_argument("--connect-timeout", type=float, default=None, help="连接超时秒数")
    parser.add_argument("-f", "--fail", action="store_true", help="HTTP >= 400 返回错误码")
    parser.add_argument("--max-bytes", type=int, default=None, help="响应体最大字节数")
    parser.add_argument("-w", "--write-out", default=None, help="格式化输出变量")
    parser.add_argument("--pretty", action="store_true", help="格式化 JSON 响应")
    parser.add_argument("--web", action="store_true", help="打开 Web 交互页面")
    parser.add_argument("--port", type=int, default=None, help="Web 模式端口")
    parser.add_argument("--no-browser", action="store_true", help="Web 模式不打开浏览器")
    return parser


def options_from_args(args: argparse.Namespace) -> CurlOptions:
    """把 argparse 结果转换成共享的 CurlOptions。"""
    data_parts = list(args.data) + list(args.data_raw) + list(args.data_binary)
    return CurlOptions(
        url=args.url or "",
        method=args.request,
        headers=list(args.header),
        query=list(args.query),
        data="&".join(data_parts) if data_parts else None,
        data_urlencode=list(args.data_urlencode),
        json_data=args.json_data,
        form=list(args.form),
        get=args.get,
        head=args.head,
        user_agent=args.user_agent,
        referer=args.referer,
        cookie=args.cookie,
        cookie_jar=args.cookie_jar,
        basic_auth=args.user,
        timeout=args.max_time,
        connect_timeout=args.connect_timeout,
        follow_redirects=args.location,
        max_redirects=args.max_redirs,
        insecure=args.insecure,
        compressed=args.compressed,
        fail=args.fail,
        max_bytes=args.max_bytes,
        verbose=args.verbose or bool(args.show_error),
        trace=_write_err if args.verbose else None,
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.web:
        return cmd_web(args)
    if not args.url:
        _write_err("错误: 缺少请求 URL（使用 -h 查看用法）\n")
        return 1

    options = options_from_args(args)
    result = execute_curl(options)

    if result.error is not None:
        if not args.silent or args.show_error:
            _write_err("curl: (%d) %s\n" % (result.exit_code, result.error))
        return result.exit_code

    if args.verbose:
        _write_err("* 耗时 %.3fs，响应大小 %d 字节\n" % (result.elapsed, len(result.body)))
        for item in result.redirects:
            _write_err("* 重定向: %s\n" % item)

    out_path = args.output or (_remote_filename(result.url) if args.remote_name else None)
    if out_path:
        try:
            with open(out_path, "wb") as fp:
                fp.write(result.body)
        except OSError as exc:
            if not args.silent or args.show_error:
                _write_err("curl: 写入文件失败 %s: %s\n" % (out_path, exc))
            return 1
        if args.verbose and not args.silent:
            _write_err("已保存 %d 字节 -> %s\n" % (len(result.body), out_path))
    else:
        if args.include or args.head:
            _print_headers(result)
        if not args.head:
            text = result.text
            if args.pretty:
                text = _pretty_json(text)
            if args.pretty or not _is_binary(result.body):
                _write_out(text)
            else:
                _write_bytes(result.body)

    if args.write_out:
        _write_out(format_write_out(args.write_out, result))

    return result.exit_code


def _is_binary(raw: bytes) -> bool:
    """判断响应体是否应按二进制直出。"""
    sample = raw[:4096]
    return b"\x00" in sample


if __name__ == "__main__":
    # -h/--help 必须无副作用：不启动服务器、不发请求、不写文件
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__.strip())
        sys.exit(0)
    sys.exit(main())
