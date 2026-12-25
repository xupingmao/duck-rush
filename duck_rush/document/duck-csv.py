#!/usr/bin/env python3
"""查看与编辑 CSV 文件（命令行端，Web 界面用 ``duck-csv web``）。

Usage:
    duck-csv view FILE [options]               查看 CSV 内容（默认）
    duck-csv info FILE [options]               查看编码、分隔符与行列统计
    duck-csv set FILE ROW COL VALUE [options]  修改单元格（ROW 为 1-based 数据行）
    duck-csv insert-row FILE [--at N] [--values "a,b,c"]
    duck-csv delete-row FILE ROW
    duck-csv insert-col FILE NAME [--at N] [--values "a,b,c"]
    duck-csv delete-col FILE COL
    duck-csv rename-col FILE COL NAME
    duck-csv create FILE [--headers "a,b,c"] [--rows "1,2,3"]...
    duck-csv web [FILE] [--port N] [--no-browser]  打开 Web 表格编辑器
    duck-csv -h | --help                       显示帮助

Options:
    --encoding ENC    编码（auto / utf-8 / utf-8-sig / gb18030 / gbk / latin-1）
    --delimiter DELIM 分隔符（auto / comma / semicolon / tab / pipe 或单字符）
    --no-header       首行不作为表头
    --head N          仅查看前 N 行（默认最多 200 行，0 表示全部）
    --offset N        从第 N 行数据开始查看（从 1 开始，默认 1）
    --format FMT      输出格式：table / csv / json / md（默认 table）
    --json            等价于 --format json
    --at N            插入到第 N 行/列（从 1 开始，省略则追加到末尾）
    --values TEXT     以 CSV 语法给出的一行/一列值，如 "张三,28,北京"

Examples:
    duck-csv view data.csv
    duck-csv view data.csv --head 20 --format json
    duck-csv view data.csv --encoding gb18030 --delimiter ';'
    duck-csv info data.csv
    duck-csv set data.csv 1 姓名 李四
    duck-csv insert-row data.csv --values "王五,35,上海"
    duck-csv delete-row data.csv 2
    duck-csv insert-col data.csv 备注 --values "优秀,良好"
    duck-csv delete-col data.csv 备注
    duck-csv create new.csv --headers "姓名,年龄" --rows "张三,28"
    duck-csv web data.csv
"""

import argparse
import csv
import io
import json
import os
import platform
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence
from unicodedata import east_asian_width

try:
    from duck_utils.server import server_launcher
    from duck_utils.server.csv_util import (
        CsvError, CsvTable, browse_dir, normalize_delimiter, normalize_encoding,
        read_csv, write_csv,
    )
    from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port
except ImportError:
    sys.stderr.write("无法导入 duck_utils 模块, 请先执行 `python install.py` 安装后重试。\n")
    sys.exit(1)

_server_process: Optional[subprocess.Popen[Any]] = None


def _disp_width(text: str) -> int:
    """按东亚全角宽度计算显示列数。"""
    return sum(2 if east_asian_width(ch) in ("F", "W") else 1 for ch in text)


def _pad(text: str, width: int, align: str = "left") -> str:
    gap = max(0, width - _disp_width(text))
    if align == "right":
        return " " * gap + text
    return text + " " * gap


def _truncate(text: str, max_width: int = 40) -> str:
    """限制单个单元格在表格视图中的宽度，避免长文本撑破终端。"""
    if _disp_width(text) <= max_width:
        return text
    out: List[str] = []
    used = 0
    for ch in text:
        w = 2 if east_asian_width(ch) in ("F", "W") else 1
        if used + w > max_width - 1:
            break
        out.append(ch)
        used += w
    return "".join(out) + "…"


def _split_values(text: str) -> List[str]:
    """按 CSV 语法解析 --values 字符串，允许引号包裹逗号。"""
    row = next(csv.reader(io.StringIO(text)), [])
    return list(row)


def _read_options(args: argparse.Namespace) -> Dict[str, Any]:
    return {
        "encoding": getattr(args, "encoding", "auto"),
        "delimiter": getattr(args, "delimiter", "auto"),
        "has_header": not getattr(args, "no_header", False),
    }


def _load_table(args: argparse.Namespace) -> CsvTable:
    return read_csv(args.file, **_read_options(args))


def _save_table(table: CsvTable, args: argparse.Namespace) -> None:
    encoding = getattr(args, "encoding", None) or table.encoding
    write_csv(
        table.path,
        table.headers,
        table.rows,
        encoding=encoding,
        delimiter=table.delimiter,
        has_header=table.has_header,
    )


def cmd_view(args: argparse.Namespace) -> int:
    """查看 CSV 内容，支持表格 / CSV / JSON / Markdown 输出。"""
    head = args.head if args.head is not None else 200
    offset = max(1, args.offset)
    limit = None if head == 0 else head
    table = read_csv(args.file, offset=offset - 1, limit=limit, **_read_options(args))
    fmt = "json" if args.json else (args.format or "table")

    if fmt == "json":
        print(json.dumps(table.to_dict(), ensure_ascii=False, indent=2))
        return 0
    if fmt == "csv":
        writer = csv.writer(sys.stdout, delimiter=table.delimiter)
        if table.has_header:
            writer.writerow(table.headers)
        writer.writerows(table.rows)
        return 0
    if fmt == "md":
        cols = [_truncate(h, 80).replace("|", "\\|") for h in table.headers]
        print("| " + " | ".join(cols) + " |")
        print("| " + " | ".join(["---"] * len(cols)) + " |")
        for row in table.rows:
            cells = [_truncate(v, 80).replace("|", "\\|") for v in row]
            print("| " + " | ".join(cells) + " |")
        return 0
    if fmt != "table":
        raise CsvError("不支持的输出格式: %s" % fmt)

    print("文件: %s  |  编码: %s  |  分隔符: %s  |  %d 行 × %d 列"
          % (table.path, table.encoding, repr(table.delimiter), len(table.rows), len(table.headers)))
    if table.truncated:
        print("（仅显示前 %d 行，使用 --head 0 查看全部）" % (head if head else 0))
    if not table.headers and not table.rows:
        print("（空文件）")
        return 0

    shown = [["#"] + [_truncate(h) for h in table.headers]]
    for idx, row in enumerate(table.rows, start=offset):
        shown.append([str(idx)] + [_truncate(v) for v in row])
    widths = [max(_disp_width(row[i]) for row in shown) for i in range(len(shown[0]))]
    for ri, row in enumerate(shown):
        line = "  ".join(
            _pad(cell, widths[i], align="right" if i == 0 else "left")
            for i, cell in enumerate(row)
        )
        print(line.rstrip())
        if ri == 0:
            print("  ".join("-" * w for w in widths))
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    """输出 CSV 元信息。"""
    table = read_csv(args.file, **_read_options(args))
    stat = os.stat(table.path)
    print("文件:     %s" % table.path)
    print("大小:     %d 字节" % stat.st_size)
    print("编码:     %s" % table.encoding)
    print("分隔符:   %s" % repr(table.delimiter))
    print("表头:     %s" % ("是" if table.has_header else "否"))
    print("列数:     %d" % len(table.headers))
    print("数据行数: %d" % len(table.rows))
    print("列名:     %s" % (", ".join(table.headers) if table.headers else "（无）"))
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    """修改单元格并保存。"""
    table = _load_table(args)
    old = table.set_cell(args.row, args.col, args.value)
    _save_table(table, args)
    print("已修改 [%s, %s]: %s -> %s" % (args.row, args.col, repr(old), repr(args.value)))
    return 0


def cmd_insert_row(args: argparse.Namespace) -> int:
    """插入数据行并保存。"""
    table = _load_table(args)
    values = _split_values(args.values) if args.values else []
    table.insert_row(args.at, values)
    _save_table(table, args)
    print("已%s第 %d 行（共 %d 行数据）"
          % ("插入" if args.at else "追加", args.at or len(table.rows), len(table.rows)))
    return 0


def cmd_delete_row(args: argparse.Namespace) -> int:
    """删除数据行并保存。"""
    table = _load_table(args)
    removed = table.delete_row(args.row)
    _save_table(table, args)
    print("已删除第 %s 行: %s" % (args.row, ", ".join(removed)))
    return 0


def cmd_insert_col(args: argparse.Namespace) -> int:
    """插入列并保存。"""
    table = _load_table(args)
    values = _split_values(args.values) if args.values else []
    table.insert_col(args.name, args.at, values)
    _save_table(table, args)
    print("已%s列 %s（共 %d 列）"
          % ("插入" if args.at else "追加", repr(table.headers[args.at - 1 if args.at else -1]),
             len(table.headers)))
    return 0


def cmd_delete_col(args: argparse.Namespace) -> int:
    """删除列并保存。"""
    table = _load_table(args)
    name = table.delete_col(args.col)
    _save_table(table, args)
    print("已删除列: %s" % name)
    return 0


def cmd_rename_col(args: argparse.Namespace) -> int:
    """重命名列并保存。"""
    table = _load_table(args)
    old = table.rename_col(args.col, args.name)
    _save_table(table, args)
    print("已重命名列: %s -> %s" % (old, args.name))
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    """新建 CSV 文件。"""
    headers = _split_values(args.headers) if args.headers else []
    rows = [_split_values(item) for item in (args.rows or [])]
    info = write_csv(
        args.file,
        headers,
        rows,
        encoding=args.encoding or "utf-8",
        delimiter=normalize_delimiter(args.delimiter),
    )
    print("已创建 %s（%d 行 × %d 列）" % (info["path"], info["row_count"], info["col_count"]))
    return 0


def _tool_dir() -> str:
    """返回 web-tools 目录（页面与 WSGI 脚本所在目录）。"""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web-tools")


def _open_browser(url: str) -> bool:
    """跨平台打开浏览器。"""
    system = platform.system()
    try:
        if system == "Windows":
            subprocess.run(["start", "", url], shell=True, check=True)
        elif system == "Darwin":
            subprocess.run(["open", url], check=True)
        elif system == "Linux":
            subprocess.run(["xdg-open", url], check=True)
        else:
            print("错误: 不支持的操作系统 %s" % system, file=sys.stderr)
            return False
    except (OSError, subprocess.CalledProcessError) as exc:
        print("无法打开浏览器: %s" % exc, file=sys.stderr)
        return False
    return True


def cmd_web(args: argparse.Namespace) -> int:
    """复用 duck-server 打开 CSV Web 编辑器（可带文件路径参数）。"""
    global _server_process
    from urllib.parse import quote

    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/csv.html" % port
    if args.file:
        url += "?path=" + quote(os.path.abspath(os.path.expanduser(args.file)), safe="")
    tool_dir = _tool_dir()
    server_script = os.path.join(tool_dir, "duck-server.py")

    if server_launcher.is_port_in_use(port):
        print("复用已运行的 duck-server (端口 %d)，直接打开浏览器: %s" % (port, url))
        return 0 if (args.no_browser or _open_browser(url)) else 1

    _server_process = server_launcher.start_server(port, server_script, cwd=tool_dir)
    if _server_process is None:
        if server_launcher.is_port_in_use(port):
            print("复用已运行的 duck-server (端口 %d)，直接打开浏览器: %s" % (port, url))
            return 0 if (args.no_browser or _open_browser(url)) else 1
        return 1

    if not args.no_browser and not _open_browser(url):
        server_launcher.stop_server(_server_process)
        _server_process = None
        return 1

    print("CSV 编辑器地址: " + url)
    print("按 Ctrl+C 停止服务")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止 CSV Web 服务...")
        server_launcher.stop_server(_server_process)
        _server_process = None
        print("服务已停止")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog="duck-csv",
        description="查看与编辑 CSV 文件（CLI + Web 界面）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Examples:")[-1].strip(),
    )
    sub = parser.add_subparsers(dest="command")

    def add_read_opts(target: argparse.ArgumentParser) -> None:
        target.add_argument("--encoding", default="auto", help="编码（默认自动检测）")
        target.add_argument("--delimiter", default="auto", help="分隔符（默认自动检测）")
        target.add_argument("--no-header", action="store_true", help="首行不作为表头")

    p_view = sub.add_parser("view", aliases=["show"], help="查看 CSV 内容（默认命令）")
    p_view.add_argument("file", help="CSV 文件路径")
    p_view.add_argument("--head", type=int, default=None, help="最多显示前 N 行（默认 200，0 表示全部）")
    p_view.add_argument("--offset", type=int, default=1, help="从第 N 行数据开始（默认 1）")
    p_view.add_argument("--format", choices=("table", "csv", "json", "md"), default="table", help="输出格式")
    p_view.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    add_read_opts(p_view)
    p_view.set_defaults(func=cmd_view)

    p_info = sub.add_parser("info", help="查看文件元信息")
    p_info.add_argument("file", help="CSV 文件路径")
    add_read_opts(p_info)
    p_info.set_defaults(func=cmd_info)

    p_set = sub.add_parser("set", help="修改单元格")
    p_set.add_argument("file", help="CSV 文件路径")
    p_set.add_argument("row", type=int, help="数据行号（从 1 开始，不含表头）")
    p_set.add_argument("col", help="列名或 1-based 列号")
    p_set.add_argument("value", help="新值")
    add_read_opts(p_set)
    p_set.set_defaults(func=cmd_set)

    p_ir = sub.add_parser("insert-row", help="插入或追加数据行")
    p_ir.add_argument("file", help="CSV 文件路径")
    p_ir.add_argument("--at", type=int, default=None, help="插入位置（1-based，省略则追加）")
    p_ir.add_argument("--values", default="", help="按 CSV 语法给出的一行值")
    add_read_opts(p_ir)
    p_ir.set_defaults(func=cmd_insert_row)

    p_dr = sub.add_parser("delete-row", help="删除数据行")
    p_dr.add_argument("file", help="CSV 文件路径")
    p_dr.add_argument("row", type=int, help="数据行号（从 1 开始）")
    add_read_opts(p_dr)
    p_dr.set_defaults(func=cmd_delete_row)

    p_ic = sub.add_parser("insert-col", help="插入或追加列")
    p_ic.add_argument("file", help="CSV 文件路径")
    p_ic.add_argument("name", help="新列名")
    p_ic.add_argument("--at", type=int, default=None, help="插入位置（1-based，省略则追加）")
    p_ic.add_argument("--values", default="", help="按 CSV 语法给出的一列值")
    add_read_opts(p_ic)
    p_ic.set_defaults(func=cmd_insert_col)

    p_dc = sub.add_parser("delete-col", help="删除列")
    p_dc.add_argument("file", help="CSV 文件路径")
    p_dc.add_argument("col", help="列名或 1-based 列号")
    add_read_opts(p_dc)
    p_dc.set_defaults(func=cmd_delete_col)

    p_rc = sub.add_parser("rename-col", help="重命名列")
    p_rc.add_argument("file", help="CSV 文件路径")
    p_rc.add_argument("col", help="原列名或 1-based 列号")
    p_rc.add_argument("name", help="新列名")
    add_read_opts(p_rc)
    p_rc.set_defaults(func=cmd_rename_col)

    p_create = sub.add_parser("create", help="新建 CSV 文件")
    p_create.add_argument("file", help="CSV 文件路径")
    p_create.add_argument("--headers", default="", help="表头，按 CSV 语法给出")
    p_create.add_argument("--rows", action="append", default=[], help="初始数据行，可重复指定")
    p_create.add_argument("--encoding", default="utf-8", help="输出编码（默认 utf-8）")
    p_create.add_argument("--delimiter", default=",", help="分隔符（默认逗号）")
    p_create.set_defaults(func=cmd_create)

    p_web = sub.add_parser("web", help="打开 Web 表格编辑器")
    p_web.add_argument("file", nargs="?", default=None, help="打开时自动加载的 CSV 文件")
    p_web.add_argument("--port", "-p", type=int, default=None,
                       help="HTTP 端口（默认继承 %s 或 %d）" % (PORT_ENV_VAR, DEFAULT_PORT))
    p_web.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")
    p_web.set_defaults(func=cmd_web)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args_list: List[str] = list(sys.argv[1:] if argv is None else argv)
    # 省略子命令时默认执行 view
    if args_list and not args_list[0].startswith("-") and args_list[0] not in (
        "view", "show", "info", "set", "insert-row", "delete-row",
        "insert-col", "delete-col", "rename-col", "create", "web",
    ):
        args_list.insert(0, "view")
    args = parser.parse_args(args_list)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except CsvError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 1
    except OSError as exc:
        print("文件错误: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(main())
