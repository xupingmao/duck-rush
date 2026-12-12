# -*- coding:utf-8 -*-
"""
按字段切分输入并按模板输出, 功能类似 cut, 但默认按任意空白字符切分。

用法示例:
    cat a.txt | duck-cut "{f1},{f2}"       # 按空白切分, 输出第1、2列(逗号连接)
    cat a.txt | duck-cut -d, "{f1},{f3}"   # 按逗号切分
    cat a.txt | duck-cut                   # 默认输出第1列

模板中 {fN} 表示第 N 个字段(从 1 开始), 其余字符按字面输出,
字段不存在时输出空字符串。可用 -E 指定输入编码(如 gbk)。
"""

# @author xupingmao
# @since 2026/12/12
# @filename duck-cut.py

import argparse
import io
import re
import sys
from typing import BinaryIO, List, Match, Optional, TextIO, cast

FIELD_PATTERN = re.compile(r"\{f(\d+)\}")


def ensure_utf8_output() -> None:
    """强制以 UTF-8 输出, 避免 Windows 控制台代码页导致中文乱码"""
    stream = cast(io.TextIOWrapper, sys.stdout)
    try:
        stream.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        buffer = getattr(stream, "buffer", None)
        assert buffer is not None
        sys.stdout = io.TextIOWrapper(
            buffer, encoding="utf-8", errors="replace", newline="\n")


def split_fields(line: str, delimiter: Optional[str]) -> List[str]:
    """按分隔符切分一行; delimiter 为 None 时按任意空白切分并丢弃空串"""
    if delimiter is None:
        return line.split()
    return line.split(delimiter)


def render_line(fields: List[str], template: str) -> str:
    """把模板中的 {fN} 替换为第 N 个字段(从 1 开始), 越界字段输出空串"""
    def replace(match: Match[str]) -> str:
        index = int(match.group(1)) - 1
        if 0 <= index < len(fields):
            return fields[index]
        return ""
    return FIELD_PATTERN.sub(replace, template)


def transform_line(line: str, template: str, delimiter: Optional[str]) -> str:
    """切分单行并按模板渲染"""
    fields = split_fields(line, delimiter)
    return render_line(fields, template)


def process_stream(in_stream: BinaryIO, out_stream: TextIO,
                   template: str, delimiter: Optional[str], encoding: str) -> None:
    """逐行处理输入流并写入输出流"""
    for raw_line in in_stream:
        line = raw_line.decode(encoding, errors="replace").rstrip("\r\n")
        out_stream.write(transform_line(line, template, delimiter) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__.strip() if __doc__ else "按字段切分并格式化输出",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("template", nargs="?", default="{f1}",
                        help="输出模板, {fN} 表示第N个字段(从1开始), 默认 {f1}")
    parser.add_argument("-d", "--delimiter", default=None,
                        help="分隔符(默认按任意空白字符切分, 类似 str.split())")
    parser.add_argument("-E", "--encoding", default="utf-8",
                        help="输入编码(默认 utf-8, GBK 文件可传 gbk)")
    args = parser.parse_args()

    ensure_utf8_output()
    raw_stdin = getattr(sys.stdin, "buffer", None)
    assert raw_stdin is not None
    in_buffer: BinaryIO = raw_stdin
    process_stream(in_buffer, sys.stdout, args.template, args.delimiter, args.encoding)


if __name__ == "__main__":
    main()
