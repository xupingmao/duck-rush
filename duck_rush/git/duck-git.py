# -*- coding: utf-8 -*-
"""
Duck Git — git 工具启动器（终端列表 + Web 界面，样式参考 duck-fav）

终端模式本身不执行任何 git 操作，仅以列表形式汇总常用的 git 子命令与本项目
自带的 git 类小工具；选中某项后在终端中启动对应工具，结束后自动回到菜单。

用法:
  duck-git                       启动 git 工具列表
  duck-git --web [--port PORT]   启动/复用 Web 工具中心并打开 Git 工作台
  duck-git --no-browser          Web 模式只启动服务不打开浏览器
  duck-git -h | --help           显示本帮助

列表项分类 (顺序: tui → web → tool → git):
  [tui]   启动交互式 TUI 工具 (duck-git-log-tui / duck-git-diff-tui)
  [web]   打开 Git 工作台 Web 界面
  [tool]  启动 duck_rush/git 下的 git 小工具脚本 (git-push-all 等)
  [git]   直接启动 git 子命令 (status / log / branch / diff / fetch ...)

快捷键(列表界面):
  ↑/↓       在列表内移动
  输入字符  按名称/说明实时过滤 (r 刷新仓库信息)
  Backspace 删除过滤字符
  Enter     启动选中的工具 (结束后自动回到菜单, 不清屏)
  q / Esc   退出启动器 (有过滤词时 Esc 先清空过滤)
"""

import argparse
import os
import subprocess
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, List, Optional

from prompt_toolkit import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.styles import Style

GIT_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_TOOLS_DIR = os.path.join(os.path.dirname(GIT_DIR), "web-tools")
SERVER_SCRIPT = os.path.join(WEB_TOOLS_DIR, "duck-server.py")


@dataclass
class ToolEntry:
    """列表中的一条 git 工具/操作。"""
    name: str                       # 列表展示名, 带 [git]/[tool]/[tui]/[web] 前缀
    desc: str                       # 列表副标题
    kind: str                       # "git" | "tool" | "tui" | "web" | "quit"
    argv: List[str] = field(default_factory=list)  # 直接执行的参数列表 (shell=False)


def script_path(name: str) -> str:
    return os.path.join(GIT_DIR, name)


def build_tools() -> List[ToolEntry]:
    """构造左侧列表的数据源 (顺序: tui → web → tool → git → quit)。"""
    tools: List[ToolEntry] = []

    # ---- 交互式 TUI 工具 ----
    tui_tools = [
        ("duck-git-log-tui", "提交历史三栏查看器"),
        ("duck-git-diff-tui", "工作区改动查看器"),
    ]
    for name, desc in tui_tools:
        tools.append(ToolEntry(
            name="[tui] " + name, desc=desc, kind="tui",
            argv=[sys.executable, script_path(name + ".py")],
        ))

    # ---- Web 界面 ----
    tools.append(ToolEntry(
        name="[web] Git 工作台", desc="浏览器查看状态/历史/分支/Diff (也可 duck-git --web)",
        kind="web", argv=["--web"],
    ))

    # ---- 本项目的 git 小工具脚本 ----
    tool_scripts = [
        ("git-count-lines", "统计各作者提交行数"),
        ("git-push-all", "推送到所有远端"),
        ("git-pull-remote", "拉取当前分支远端更新"),
        ("git-pull-force", "强制从 origin/master 同步"),
        ("git-checkout", "checkout 指定分支"),
        ("git-delete-other-branches", "删除其他本地分支"),
        ("git-try-fix", "清理缓存 / 删除 lock 文件"),
    ]
    for name, desc in tool_scripts:
        tools.append(ToolEntry(
            name="[tool] " + name, desc=desc, kind="tool",
            argv=[sys.executable, script_path(name + ".py")],
        ))

    # ---- 直接启动 git 子命令 ----
    git_ops = [
        ("status", "查看工作区状态", ["status"]),
        ("log", "最近提交记录 (oneline)", ["log", "--oneline", "-n", "30"]),
        ("branch", "本地与远端分支", ["branch", "-a"]),
        ("diff", "未暂存的改动", ["diff"]),
        ("diff --cached", "已暂存的改动", ["diff", "--cached"]),
        ("stash list", "暂存栈列表", ["stash", "list"]),
        ("remote -v", "远端仓库", ["remote", "-v"]),
        ("fetch --all", "抓取所有远端", ["fetch", "--all"]),
        ("pull", "拉取当前分支", ["pull"]),
        ("push", "推送当前分支", ["push"]),
    ]
    for name, desc, args in git_ops:
        tools.append(ToolEntry(
            name="[git] " + name, desc=desc, kind="git",
            argv=["git"] + args,
        ))

    # ---- 退出选项 (选中即退出; 也可按 q/Esc) ----
    tools.append(ToolEntry(
        name="[quit] 退出", desc="退出启动器 (或按 q/Esc)", kind="quit",
    ))
    return tools


def _git_output(args: List[str]) -> str:
    """在可能非 git 仓库的目录下安全读取 git 信息。"""
    try:
        result = subprocess.run(
            ["git"] + args,
            capture_output=True, encoding="utf-8", errors="replace", check=False,
            timeout=5,
        )
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def find_repo_root() -> Optional[str]:
    path = _git_output(["rev-parse", "--show-toplevel"])
    return os.path.normpath(path) if path else None


def find_current_branch() -> str:
    return _git_output(["symbolic-ref", "--short", "-q", "HEAD"]) or _git_output(
        ["rev-parse", "--short", "HEAD"]) or "(未知)"


def repo_badge() -> str:
    """一行仓库状态摘要 (变更数 / 领先 / 落后)。"""
    dirty = len([x for x in _git_output(["status", "--porcelain=v1", "-uall"]).splitlines() if x])
    parts: List[str] = []
    if dirty:
        parts.append("%d 项改动" % dirty)
    else:
        parts.append("工作区干净")
    counts = _git_output(["rev-list", "--left-right", "--count", "@{upstream}...HEAD"]).split()
    if len(counts) == 2:
        ahead, behind = counts[1], counts[0]
        if ahead != "0":
            parts.append("↑%s" % ahead)
        if behind != "0":
            parts.append("↓%s" % behind)
    return " · ".join(parts)


_STYLE = Style.from_dict(
    {
        "title": "ansibrightgreen bold",
        "git": "ansibrightcyan",
        "tool": "ansibrightblue",
        "tui": "ansibrightyellow",
        "web": "ansibrightmagenta bold",
        "quit": "ansibrightmagenta",
        "selected": "reverse",
        "hint": "ansibrightblack",
        "filter": "ansibrightyellow bold",
    }
)


class GitLauncherApp:
    """基于 prompt_toolkit 的 git 工具选择器 (样式参考 duck-fav)。"""

    def __init__(self, tools: List[ToolEntry]) -> None:
        self.tools: List[ToolEntry] = tools
        self.index: int = 0
        self.query: str = ""
        self.result: Optional[List[str]] = None  # 选中的 argv; None 表示取消退出
        self._repo: Optional[str] = None
        self._branch: str = ""
        self._badge: str = ""
        self.refresh_repo_info()
        self._pt_app: Optional[Application] = None

    def refresh_repo_info(self) -> None:
        """缓存仓库信息，避免每次按键都起 git 子进程。"""
        self._repo = find_repo_root()
        self._branch = find_current_branch()
        self._badge = repo_badge() if self._repo else "非 git 仓库"

    def visible_tools(self) -> List[ToolEntry]:
        if not self.query:
            return self.tools
        needle = self.query.lower()
        return [e for e in self.tools if needle in (e.name + " " + e.desc).lower()]

    def _get_text(self) -> FormattedText:
        ft = FormattedText()
        repo = self._repo or os.getcwd()
        ft.append(("class:title",
                   "Duck Git 启动器 — %s (%s) %s\n\n" % (repo, self._branch, self._badge)))

        items = self.visible_tools()
        if not items:
            ft.append(("class:filter", "  没有匹配的工具: %s\n" % self.query))
        else:
            avail = 1 << 30
            try:
                from prompt_toolkit.application import get_app
                avail = max(1, get_app().output.get_size().rows - 6)
            except Exception:  # noqa: 非运行期(如单测)退化为全部显示
                pass

            self.index = max(0, min(self.index, len(items) - 1))
            n = len(items)
            top = 0
            if n > avail:
                top = max(0, min(self.index - avail // 2, n - avail))
            for i in range(top, min(n, top + avail)):
                e = items[i]
                style = ("class:selected," if i == self.index else "class:") + e.kind
                marker = "> " if i == self.index else "  "
                ft.append((style, marker + e.name + "  " + e.desc))
                ft.append(("", "\n"))
            if n > avail:
                ft.append(("class:hint", "... 更多项, 用 ↑/↓ 浏览 ...\n"))

        filter_line = ("class:filter", "过滤: %s" % self.query) if self.query else ("class:hint", "")
        ft.append(filter_line)
        ft.append(("", "\n"))
        ft.append(("class:hint",
                   "↑/↓ 选择, 输入过滤, r 刷新, Enter 启动, q/Esc 退出 (结束后自动回到菜单)"))
        return ft

    def _emit(self, value: Optional[List[str]]) -> None:
        self.result = value
        if self._pt_app is not None:
            self._pt_app.exit()

    def _launch(self) -> None:
        items = self.visible_tools()
        if not items:
            return
        e = items[min(self.index, len(items) - 1)]
        if e.kind == "quit" or (e.kind != "web" and not e.argv):
            self._emit(None)
        else:
            self._emit(e.argv)

    def _build(self) -> Application:
        bindings = KeyBindings()

        # <any> 先注册，保证具体按键绑定优先命中
        @bindings.add("<any>")
        def _type(event: object) -> None:  # noqa: 参数由 prompt_toolkit 注入
            seq = getattr(event, "key_sequence", None)
            key = seq[0].key if seq else ""
            if isinstance(key, str) and len(key) == 1 and key.isprintable():
                self.query += key
                self.index = 0

        @bindings.add("up")
        def _up(event: object) -> None:  # noqa
            items = self.visible_tools()
            if items:
                self.index = (self.index - 1) % len(items)

        @bindings.add("down")
        def _down(event: object) -> None:  # noqa
            items = self.visible_tools()
            if items:
                self.index = (self.index + 1) % len(items)

        @bindings.add("enter")
        def _enter(event: object) -> None:  # noqa
            self._launch()

        @bindings.add("backspace")
        def _backspace(event: object) -> None:  # noqa
            self.query = self.query[:-1]
            self.index = 0

        @bindings.add("r")
        def _refresh(event: object) -> None:  # noqa
            self.refresh_repo_info()

        @bindings.add("q")
        def _quit(event: object) -> None:  # noqa
            self._emit(None)

        @bindings.add("escape")
        def _escape(event: object) -> None:  # noqa
            if self.query:
                self.query = ""
                self.index = 0
            else:
                self._emit(None)

        @bindings.add("c-c")
        def _ctrl_c(event: object) -> None:  # noqa: Ctrl+C 不崩溃, 等同退出
            self._emit(None)

        control = FormattedTextControl(self._get_text, focusable=True)
        layout = Layout(Window(control))
        return Application(
            layout=layout,
            key_bindings=bindings,
            style=_STYLE,
            full_screen=False,
            mouse_support=False,
        )

    def run(self) -> None:
        if self._pt_app is None:
            self._pt_app = self._build()
        self._pt_app.run()


def _open_browser(url: str) -> bool:
    """跨平台打开浏览器。"""
    try:
        if sys.platform == "win32":
            startfile = getattr(os, "startfile")
            startfile(url)
        elif sys.platform == "darwin":
            subprocess.run(["open", url], check=True)
        else:
            subprocess.run(["xdg-open", url], check=True)
        print("已打开浏览器: " + url)
        return True
    except (subprocess.CalledProcessError, OSError, AttributeError) as exc:
        print("打开浏览器失败: %s，请手动访问 %s" % (exc, url), file=sys.stderr)
        return False


def cmd_web(args: argparse.Namespace) -> int:
    """复用 duck-server 打开 Git 工作台页面。"""
    from duck_utils.server import server_launcher
    from duck_utils.server.duck_server import resolve_port

    port = resolve_port(args.port)
    repo = find_repo_root()
    query = ("?repo=" + urllib.parse.quote(repo)) if repo else ""
    url = "http://localhost:%d/pages/git.html%s" % (port, query)
    process: Optional[subprocess.Popen[Any]] = None

    if not server_launcher.is_port_in_use(port):
        process = server_launcher.start_server(port, SERVER_SCRIPT, cwd=WEB_TOOLS_DIR)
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
    parser = argparse.ArgumentParser(
        description="git 工具启动器 (列表选择 / Web 工作台, 结束后回到菜单)",
        add_help=True,
    )
    parser.add_argument("--web", action="store_true", help="启动/复用 Web 工具中心并打开 Git 工作台")
    parser.add_argument("--port", type=int, default=None, help="Web 模式端口")
    parser.add_argument("--no-browser", action="store_true", help="Web 模式不打开浏览器")
    return parser


def main() -> None:
    # -h/--help 必须无副作用, 放最开头直接退出
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)

    args = build_parser().parse_args()
    if args.web:
        sys.exit(cmd_web(args))

    tools = build_tools()
    # 选中工具后在终端启动; 结束后不清屏, 直接回到菜单继续选择, q/Esc 退出
    while True:
        app = GitLauncherApp(tools)
        app.run()
        argv = app.result
        if not argv:
            break
        try:
            subprocess.run(argv, check=False)
        except (OSError, KeyboardInterrupt) as exc:
            print("执行失败: %s" % exc, file=sys.stderr)
        if argv[:1] == ["--web"]:
            break  # Web 入口已处理, 不回到菜单
        try:
            input("\n按 Enter 返回菜单...")
        except EOFError:
            break


if __name__ == "__main__":
    main()
