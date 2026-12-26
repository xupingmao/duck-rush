# -*- coding: utf-8 -*-
"""
duck-fav —— 文件收藏夹 CLI（JSONL 存储，CLI 与 Web 界面共用数据）。

子命令:
  add <路径> [路径...]   收藏一个或多个文件 / 目录（按规范化绝对路径去重）
  rm  <路径> [路径...]    取消收藏（按规范化绝对路径匹配）
  rm  --id <id> [id...]  按记录 id 取消收藏（id 见 list 输出）
  list                   列出全部收藏（每行 "#id<TAB>路径"，按路径名称排序）
  clear                  清空收藏（-y 跳过确认）
  select                 进入 TUI 选择收藏项（参考 duck-chdir 协议）
  web [关键词]            打开 Web 收藏夹界面（--port / --no-browser）

无参数直接运行 `duck-fav` 等价于 `duck-fav select`，进入交互式选择模式
（结果通过 stdout 或 --result-file 输出，供 duck-cli 等调用方解析并切换目录）。

select 结果协议（供调用方 duck-cli 解析，与 duck-chdir 一致）:
    dir  <绝对路径>    选择了一个目录
    file <绝对路径>    选择了一个文件
    exit               直接退出（未选择）
  作为独立命令运行时，结果打印到 stdout；
  通过 --result-file 调用时（如 duck-cli 内 `duck-fav select`），结果写入该文件，
  由 duck-cli 据此切换当前目录或预览文件。

存储位置: get_command_data_dir("duck-fav")/bookmarks.jsonl，
每行一个 JSON 对象 {"id": 整数, "path": "绝对路径"}（id 为唯一整型编号，
旧记录（无 id）在首次 list/add/rm 时自动补齐）；可用 DUCK_FAV_FILE 覆盖路径。

用法:
  duck-fav add ./notes.txt
  duck-fav list
  duck-fav rm ./notes.txt
  duck-fav rm --id 3
  duck-fav clear -y
  duck-fav select
  duck-fav web

说明:
  -h/--help 必须无副作用（不读写文件、不启动 TUI），放 main 最开头直接退出。
"""
import argparse
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, List, Optional
from urllib.parse import quote

from prompt_toolkit import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.styles import Style

from duck_utils.jsonl_util import JsonlStore
from duck_utils.os_util import get_command_data_dir
from duck_utils.server.fav_util import (
    DATA_FILENAME,
    FAV_FILE_ENV,
    add_paths,
    clear_records,
    fav_display as _display,
    fav_key as _key,
    next_id as _next_id,
    new_store,
    read_records as _read_records,
    remove_records,
)


def _store() -> JsonlStore:
    """返回收藏夹的 JsonlStore（文件不存在时由 JsonlStore 自动创建）。

    设置 DUCK_FAV_FILE 时与 Web 接口指向同一文件；否则使用命令专属数据目录
    （保留 get_command_data_dir 可替换以便单测隔离）。
    """
    if os.environ.get(FAV_FILE_ENV, "").strip():
        return new_store()
    path = os.path.join(get_command_data_dir("duck-fav"), DATA_FILENAME)
    return JsonlStore(path)


def _all_paths(store: JsonlStore) -> List[str]:
    # 默认按路径名称排序 (大小写不敏感), 让 list / select 展示顺序稳定一致
    return sorted(
        (rec["path"] for rec in store.read_all() if rec.get("path")),
        key=lambda p: os.path.normcase(p),
    )


def cmd_add(store: JsonlStore, paths: List[str]) -> int:
    added = add_paths(store, paths)
    for rec in added:
        print("已收藏 [#%s]: %s" % (rec["id"], rec["path"]))
    if not added:
        print("无新增（全部已存在）")
    return 0


def cmd_rm(store: JsonlStore, paths: List[str], ids: Optional[List[int]] = None) -> int:
    removed = remove_records(store, paths, ids)
    if removed == 0:
        print("未找到匹配项")
        return 0
    print("已取消收藏 %d 项" % removed)
    return 0


def cmd_list(store: JsonlStore) -> int:
    recs = _read_records(store)
    if not recs:
        print("（空）")
        return 0
    for r in sorted(recs, key=lambda r: os.path.normcase(r.get("path", ""))):
        print("#%s\t%s" % (r.get("id"), r.get("path")))
    return 0


def cmd_clear(store: JsonlStore, yes: bool) -> int:
    if not yes:
        ans = input("确认清空全部收藏? [y/N] ").strip().lower()
        if ans != "y":
            print("已取消")
            return 0
    clear_records(store)
    print("已清空收藏")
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


_server_process: Optional[subprocess.Popen[Any]] = None


def cmd_web(args: argparse.Namespace) -> int:
    """复用 duck-server 打开收藏夹 Web 界面（可带搜索词定位）。"""
    global _server_process

    from duck_utils.server import server_launcher
    from duck_utils.server.duck_server import resolve_port

    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/fav.html" % port
    if args.q:
        url += "?q=" + quote(args.q, safe="")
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

    print("收藏夹 Web 界面地址: " + url)
    print("按 Ctrl+C 停止服务")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止 duck-fav Web 服务...")
        server_launcher.stop_server(_server_process)
        _server_process = None
        print("服务已停止")
    return 0


# ------------------------------------------------------------------ #
# select —— 基于 prompt_toolkit 的收藏项选择器（纯选择，不调用外部命令）
# ------------------------------------------------------------------ #
@dataclass
class FavEntry:
    """列表中的一项：path 为绝对路径，kind 区分目录 / 文件，missing 标记是否已不存在。"""

    path: str
    kind: str          # "dir" | "file"
    missing: bool


_STYLE_FAV = Style.from_dict(
    {
        "title": "ansibrightgreen bold",
        "dir": "ansibrightcyan",
        "file": "ansiwhite",
        "missing": "ansibrightred",
        "selected": "reverse",
        "toolbar": "ansibrightblack",
    }
)


class FavSelectApp:
    """基于 prompt_toolkit 的收藏项选择器（参考 duck-chdir 的纯选择器设计）。"""

    def __init__(self, paths: List[str], result_file: Optional[str] = None) -> None:
        self.result_file: Optional[str] = result_file
        self.entries: List[FavEntry] = []
        self.index: int = 0
        self.result: Optional[str] = None
        self._pt_app: Optional[Application] = None
        self._build_entries(paths)
        self._pt_app = self._build()

    def _build_entries(self, paths: List[str]) -> None:
        entries: List[FavEntry] = []
        for p in paths:
            kind = "dir" if os.path.isdir(p) else "file"
            entries.append(FavEntry(p, kind, missing=not os.path.exists(p)))
        self.entries = entries

    def _get_text(self) -> FormattedText:
        ft = FormattedText()
        ft.append(
            ("class:title", "duck-fav 收藏夹 — 选择一项"
             "（↑/↓ 移动，Enter 确认，q/Esc 取消）\n\n")
        )
        # 视口：内容超过一屏时围绕当前选中项居中显示
        avail = 1 << 30
        try:
            from prompt_toolkit.application import get_app
            avail = max(1, get_app().output.get_size().rows - 3)
        except Exception:  # noqa: 非运行期（如单测）时退化为全部显示
            pass

        n = len(self.entries)
        top = 0
        if n > avail:
            top = max(0, min(self.index - avail // 2, n - avail))
        for i in range(top, min(n, top + avail)):
            e = self.entries[i]
            cls = "missing" if e.missing else e.kind
            style = ("class:selected," if i == self.index else "class:") + cls
            marker = "> " if i == self.index else "  "
            icon = "[目录] " if e.kind == "dir" else "[文件] "
            label = e.path + ("  (不存在)" if e.missing else "")
            ft.append((style, marker + icon + label))
            ft.append(("", "\n"))
        if n > avail:
            ft.append(("class:toolbar", "... 更多项，用 ↑/↓ 浏览 ...\n"))
        return ft

    def _emit(self, line: str) -> None:
        """记录选择结果并退出 prompt_toolkit 应用。"""
        self.result = line
        if self._pt_app is not None:
            self._pt_app.exit()

    def _act(self, entry: FavEntry) -> None:
        if entry.kind == "dir":
            self._emit("dir %s" % entry.path)
        else:
            self._emit("file %s" % entry.path)

    def _build(self) -> Application:
        bindings = KeyBindings()

        @bindings.add("up")
        def _up(event: object) -> None:  # noqa: 参数由 prompt_toolkit 注入
            if self.entries:
                self.index = (self.index - 1) % len(self.entries)

        @bindings.add("down")
        def _down(event: object) -> None:  # noqa
            if self.entries:
                self.index = (self.index + 1) % len(self.entries)

        @bindings.add("enter")
        def _enter(event: object) -> None:  # noqa
            if self.entries:
                self._act(self.entries[self.index])

        @bindings.add("q")
        @bindings.add("escape")
        def _quit(event: object) -> None:  # noqa: 退出（未选择）
            self._emit("exit")

        @bindings.add("c-c")
        def _ctrl_c(event: object) -> None:  # noqa: Ctrl+C 不崩溃，等同退出
            self._emit("exit")

        control = FormattedTextControl(self._get_text, focusable=True)
        layout = Layout(Window(control))
        return Application(
            layout=layout,
            key_bindings=bindings,
            style=_STYLE_FAV,
            full_screen=True,
            mouse_support=False,
        )

    def run(self) -> None:
        assert self._pt_app is not None
        self._pt_app.run()


def _write_result(line: str, result_file: Optional[str]) -> None:
    """把选择结果输出（写文件或打印 stdout），与 duck-chdir 协议一致。"""
    if result_file:
        try:
            with open(result_file, "w", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError as e:
            sys.stderr.write("写入结果失败: %s\n" % e)
    else:
        print(line)


def cmd_select(store: JsonlStore, result_file: Optional[str] = None) -> int:
    paths = _all_paths(store)
    if not paths:
        sys.stderr.write("收藏夹为空，没有可选项\n")
        _write_result("exit", result_file)
        return 0
    try:
        app = FavSelectApp(paths, result_file=result_file)
        app.run()
    except Exception as e:  # noqa: 异常（如无终端）通过退出码 + stderr 暴露给调用方
        sys.stderr.write("duck-fav select 异常: %s\n" % e)
        return 1
    line = app.result if app.result is not None else "exit"
    _write_result(line, result_file)
    return 0


def main() -> None:
    # -h/--help 必须无副作用，放最开头直接退出
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)

    parser = argparse.ArgumentParser(
        description="文件收藏夹 CLI（JSONL 存储，CLI 与 Web 共用数据）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    p_add = sub.add_parser("add", help="收藏文件/目录")
    p_add.add_argument("paths", nargs="+", help="一个或多个路径")

    p_rm = sub.add_parser("rm", help="取消收藏（按路径或 --id）")
    p_rm.add_argument("paths", nargs="*", help="一个或多个路径（按规范化绝对路径匹配）")
    p_rm.add_argument("--id", nargs="+", type=int, default=None,
                      help="按记录 id 删除（与 paths 二选一）")

    sub.add_parser("list", help="列出收藏")

    p_clear = sub.add_parser("clear", help="清空收藏")
    p_clear.add_argument("-y", "--yes", action="store_true", help="跳过确认")

    p_select = sub.add_parser("select", help="进入 TUI 选择收藏项")
    p_select.add_argument("--result-file", default=None,
                          help="将选择结果写入该文件（供调用方读取）；不传则打印到 stdout")

    p_web = sub.add_parser("web", help="打开 Web 收藏夹界面")
    p_web.add_argument("q", nargs="?", default=None, help="打开时自动填入的搜索词")
    p_web.add_argument("--port", "-p", type=int, default=None,
                       help="服务端口(默认继承 DUCK_SERVER_PORT/8000)")
    p_web.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")

    args = parser.parse_args()
    if args.command == "web":
        sys.exit(cmd_web(args))

    store = _store()
    if not args.command:
        # 无参数直接运行等价于 `duck-fav select`：进入交互式选择（供 duck-cli 直接调用）
        sys.exit(cmd_select(store))

    if args.command == "add":
        sys.exit(cmd_add(store, args.paths))
    elif args.command == "rm":
        if not args.paths and not args.id:
            sys.stderr.write("duck-fav rm: 请指定路径或 --id\n")
            sys.exit(2)
        sys.exit(cmd_rm(store, args.paths, args.id))
    elif args.command == "list":
        sys.exit(cmd_list(store))
    elif args.command == "clear":
        sys.exit(cmd_clear(store, args.yes))
    elif args.command == "select":
        sys.exit(cmd_select(store, args.result_file))


if __name__ == "__main__":
    main()
