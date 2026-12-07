#!/usr/bin/env python3
"""
Duck Open Tool
跨平台文件/程序打开工具，支持 Windows、Linux 和 MacOS 三大系统

Usage:
    duck-open <target>                  # 打开指定文件、目录或URL
    <cmd> | duck-open [-n N]            # 从管道按行读取目标并打开，默认最多 1 个
    duck-open -n 3 < targets.txt        # 最多打开前 3 个目标

管道输入: 每行一个目标，空行与 # 开头的注释行会被忽略；
          显式指定 <target> 时优先使用位置参数，不再读取标准输入。

Options:
    -n, --max-targets N    管道输入最多打开 N 个目标（默认 1）

Examples:
    duck-open "C:/Users/User/Desktop/file.txt"
    duck-open "/home/user/Documents"
    duck-open "https://www.baidu.com"
    duck-find . --name "*.txt" | duck-open
    duck-find . --name "*.txt" | duck-open -n 5
"""

import argparse
import platform
import subprocess
import sys
from typing import List, TextIO

DEFAULT_MAX_TARGETS = 1


def open_file(path: str) -> bool:
    """
    跨平台打开文件/目录/URL
    """
    try:
        system = platform.system()

        if system == "Windows":
            # Windows 系统使用 start 命令
            subprocess.run(["start", "", path], shell=True, check=True)
        elif system == "Darwin":
            # MacOS 系统使用 open 命令
            subprocess.run(["open", path], check=True)
        elif system == "Linux":
            # Linux 系统使用 xdg-open 命令
            subprocess.run(["xdg-open", path], check=True)
        else:
            print(f"错误: 不支持的操作系统 {system}", file=sys.stderr)
            return False

        print(f"成功打开: {path}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"错误: 打开失败 - {e}", file=sys.stderr)
        return False
    except Exception as e:
        print(f"错误: {e}", file=sys.stderr)
        return False


def positive_int(value: str) -> int:
    """argparse 用的正整数校验器"""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"必须是正整数: {value}")
    if number < 1:
        raise argparse.ArgumentTypeError(f"必须是正整数: {value}")
    return number


def read_targets(stream: TextIO, max_targets: int) -> List[str]:
    """按行读取目标，忽略空行与注释行，最多读取 max_targets 个"""
    targets: List[str] = []
    for line in stream:
        target = line.strip()
        if not target or target.startswith("#"):
            continue
        targets.append(target)
        if len(targets) >= max_targets:
            break
    return targets


def main() -> None:
    """
    主函数
    """
    parser = argparse.ArgumentParser(
        description='跨平台文件/程序打开工具，支持 Windows、Linux 和 MacOS 三大系统',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='示例:\n'
               '  duck-open "C:/Users/User/Desktop/file.txt"\n'
               '  duck-open "/home/user/Documents"\n'
               '  duck-open "https://www.baidu.com"\n'
               '  duck-find . --name "*.txt" | duck-open -n 5'
    )

    # 位置参数可选：未提供时从标准输入读取
    parser.add_argument('target', nargs='*', help='要打开的文件、目录或URL（可省略，改用管道输入）')
    parser.add_argument('-n', '--max-targets', type=positive_int, default=DEFAULT_MAX_TARGETS,
                        help=f'管道输入最多打开的目标数（默认 {DEFAULT_MAX_TARGETS}）')
    parser.add_argument('--version', action='version', version='duck-open 1.1')
    parser.add_argument('-v', '--verbose', action='store_true', help='启用详细输出模式')

    args = parser.parse_args()

    if args.target:
        targets: List[str] = args.target
    else:
        try:
            is_tty = sys.stdin.isatty()
        except (AttributeError, ValueError):
            is_tty = True
        if is_tty:
            parser.error('请指定 <target>，或通过管道传入目标（每行一个）')
        targets = read_targets(sys.stdin, args.max_targets)
        if not targets:
            parser.error('标准输入中没有可打开的目标')

    success = True
    for path in targets:
        if not open_file(path):
            success = False
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
