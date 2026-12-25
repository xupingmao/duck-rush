# -*- coding:utf-8 -*-
# @author xupingmao <578749341@qq.com>
# @since 2026/07/15
# @modified 2026/12/26
'''
命令行字典工具 (duck-dict)

快速查找与编辑键值字典, 每个 key 对应一个字符串列表, 支持 update / append 两种模式。

用法:
    python duck-dict.py get <key>               精确查找某个 key (也可直接 duck-dict <key>)
    python duck-dict.py search <pattern>        按 key 模糊/正则搜索
    python duck-dict.py update <key> <v>...     覆盖写入(update 模式): 用给定值替换该 key
    python duck-dict.py set <key> <v>...        update 的别名: 覆盖写入
    python duck-dict.py append <key> <v>...     追加写入(append 模式): 在列表末尾添加值
    python duck-dict.py list                    列出所有 key
    python duck-dict.py remove <key>            删除某个 key
    python duck-dict.py pop <key> [index]       删除某 key 下第 index 条(默认最后一条)
    python duck-dict.py edit <key>              用 $EDITOR 打开编辑该 key 的值
    python duck-dict.py web [key] [--port N] [--no-browser]  打开 Web 字典界面

说明:
    - 数据默认存放在 ~/.duck-rush/data/duck-dict/dict.jsonl(JSONL, 紧凑无缩进),
      首次使用自动迁移旧仓库路径 data/dict/dict.jsonl; 可用 -f/--file 或 DUCK_DICT_FILE 指定其它文件
    - update 与 append 均接受多个值参数, 每个参数作为列表中的一项
'''
import argparse
import os
import platform
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

try:
    from duck_utils.server import server_launcher
    from duck_utils.server.dict_util import DictError, DictStore, get_dict_path
    from duck_utils.server.duck_server import DEFAULT_PORT, PORT_ENV_VAR, resolve_port
except ImportError:
    sys.stderr.write("无法导入 duck_utils 模块, 请先执行 `python install.py` 安装后重试。\n")
    sys.exit(1)

_server_process: Optional[subprocess.Popen[Any]] = None


# ---------------------------------------------------------------------------
# CLI 命令
# ---------------------------------------------------------------------------
def _print_values(key: str, values: List[str]) -> None:
    if not values:
        print("[%s] (空)" % key)
        return
    print("[%s]" % key)
    for i, v in enumerate(values, 1):
        print("  %d. %s" % (i, v))


def cmd_get(args: argparse.Namespace) -> None:
    store: DictStore = args.store
    values = store.get(args.key)
    if values is None:
        print("未找到 key: %s" % args.key)
        print("(可用 `duck-dict search %s` 尝试模糊搜索)" % args.key)
        return
    _print_values(args.key, values)


def cmd_search(args: argparse.Namespace) -> None:
    store: DictStore = args.store
    hits = store.search(args.pattern)
    if not hits:
        print("没有匹配 key: %s" % args.pattern)
        return
    for hit in hits:
        _print_values(hit["key"], hit["values"])
        print()


def cmd_update(args: argparse.Namespace) -> None:
    store: DictStore = args.store
    n = store.set_replace(args.key, args.values)
    print("已(update)写入 %s, 共 %d 项" % (args.key, n))


def cmd_append(args: argparse.Namespace) -> None:
    store: DictStore = args.store
    n = store.append(args.key, args.values)
    print("已(append)追加到 %s, 现共 %d 项" % (args.key, n))


def cmd_list(args: argparse.Namespace) -> None:
    store: DictStore = args.store
    keys = store.keys()
    if not keys:
        print("字典为空")
        return
    print("共 %d 个 key:" % len(keys))
    for k in keys:
        print("  %s" % k)


def cmd_remove(args: argparse.Namespace) -> None:
    store: DictStore = args.store
    if store.remove(args.key):
        print("已删除 key: %s" % args.key)
    else:
        print("未找到 key: %s" % args.key)


def cmd_pop(args: argparse.Namespace) -> None:
    store: DictStore = args.store
    values = store.get(args.key)
    if values is None:
        print("未找到 key: %s" % args.key)
        return
    index = args.index if args.index is not None else len(values) - 1
    if store.remove_item(args.key, index):
        print("已删除 %s 的第 %d 条" % (args.key, index + 1))
    else:
        print("索引越界: %s 共 %d 条" % (args.key, len(values)))


def cmd_edit(args: argparse.Namespace) -> None:
    """用 $EDITOR 打开编辑该 key 的值(每行一条)"""
    store: DictStore = args.store
    values = store.get(args.key)
    if values is None:
        values = []
    editor = os.environ.get("EDITOR") or os.environ.get("VISUAL")
    if not editor:
        print("未设置 $EDITOR, 无法打开编辑器。可用 update/append 编辑。")
        print("当前值:")
        _print_values(args.key, values)
        return
    tmp = store.path + ".%s.edit.tmp" % args.key
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(values) + ("\n" if values else ""))
    try:
        subprocess.call([editor, tmp])
        with open(tmp, "r", encoding="utf-8") as f:
            new_values = [line.rstrip("\n") for line in f.read().splitlines()]
        store.set_replace(args.key, new_values)
        print("已更新 %s, 共 %d 项" % (args.key, len(new_values)))
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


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
    """复用 duck-server 打开字典 Web 界面（可带 key 参数定位）。"""
    global _server_process

    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/dict.html" % port
    if args.key:
        url += "?key=" + quote(args.key, safe="")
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

    print("字典 Web 界面地址: " + url)
    print("按 Ctrl+C 停止服务")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止字典 Web 服务...")
        server_launcher.stop_server(_server_process)
        _server_process = None
        print("服务已停止")
    return 0


# ---------------------------------------------------------------------------
# 解析 & 入口
# ---------------------------------------------------------------------------
SUBCOMMANDS = {"get", "search", "update", "set", "append", "list", "remove", "pop", "edit", "web"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="命令行字典工具（CLI + Web 界面）")
    parser.add_argument("-f", "--file", default=None,
                        help="字典文件路径(默认 ~/.duck-rush/data/duck-dict/dict.jsonl)")

    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("get", help="精确查找 key")
    p.add_argument("key")
    p.set_defaults(func=cmd_get)

    p = sub.add_parser("search", help="按 key 模糊/正则搜索")
    p.add_argument("pattern")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("update", help="覆盖写入(update 模式)")
    p.add_argument("key")
    p.add_argument("values", nargs="+", help="一个或多个值, 每个作为列表一项")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("set", help="update 的别名: 覆盖写入")
    p.add_argument("key")
    p.add_argument("values", nargs="+", help="一个或多个值, 每个作为列表一项")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("append", help="追加写入(append 模式)")
    p.add_argument("key")
    p.add_argument("values", nargs="+", help="一个或多个值, 每个作为列表一项")
    p.set_defaults(func=cmd_append)

    p = sub.add_parser("list", help="列出所有 key")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("remove", help="删除 key")
    p.add_argument("key")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("pop", help="删除 key 下某一条")
    p.add_argument("key")
    p.add_argument("index", nargs="?", type=int, default=None,
                   help="条目序号(从1开始, 默认最后一条)")
    p.set_defaults(func=cmd_pop)

    p = sub.add_parser("edit", help="用编辑器编辑 key")
    p.add_argument("key")
    p.set_defaults(func=cmd_edit)

    p = sub.add_parser("web", help="打开 Web 字典界面")
    p.add_argument("key", nargs="?", default=None, help="打开时自动选中的 key")
    p.add_argument("--port", "-p", type=int, default=None,
                   help="服务端口(默认继承 DUCK_SERVER_PORT/8000)")
    p.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")
    p.set_defaults(func=cmd_web)

    return parser


def main() -> None:
    argv = sys.argv[1:]
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)

    # 快速查找: 第一个参数既不是已知子命令, 也不是选项(-开头)时, 当作 key 直接 get
    if (argv and not argv[0].startswith("-")
            and argv[0] not in SUBCOMMANDS):
        key = " ".join(argv)
        store = DictStore(get_dict_path())
        cmd_get_type = argparse.Namespace(key=key, store=store)
        cmd_get(cmd_get_type)
        return

    parser = build_parser()
    args = parser.parse_args()
    if not getattr(args, "command", None):
        parser.print_help()
        return
    if args.command != "web":
        args.store = DictStore(args.file or get_dict_path())
    try:
        result = args.func(args)
        if isinstance(result, int) and result != 0:
            sys.exit(result)
    except DictError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
