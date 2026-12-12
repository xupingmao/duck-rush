# -*- coding:utf-8 -*-
# @author xupingmao
# @since 2026/12/12
# @filename rg-ref.py
# @description 基于 ripgrep 搜索函数引用, 支持 -A/-B 上下文

"""在代码中查找函数引用(调用点), 底层调用 ripgrep(rg)。

默认正则为 ``\\b{func_name}\\b\\s*\\(``, 匹配 ``foo(`` / ``obj.foo(`` 等调用形式。
``--exclude-def`` 时用 PCRE2 的 ``(*SKIP)(*F)`` 排除 --lang 对应语言的函数定义行。
``--all`` 则匹配所有提及(含赋值、传参、注释与字符串)。

用法示例:
    rg-ref HandleRequest -A 20 -B 5 .
    rg-ref foo --lang python --exclude-def src/
    rg-ref Serve --all -g '*.go' src/
    rg-ref Serve --include-minified dist/     # 连压缩文件一起搜
"""

import argparse
import io
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

EXIT_ERROR = 2

# 与 rg-func 一致的压缩代码判定阈值
MINIFIED_LINE_LEN = 10000
MINIFIED_SAMPLE_BYTES = 128 * 1024
# 只有常见前端资源才按行长判定; 源码文件里的长字符串(如内嵌 base64)不算压缩代码
MINIFIED_EXTS = {".js", ".jsx", ".css", ".html", ".htm", ".json", ".map", ".svg"}

# 语言 -> (函数定义关键字正则, 关键字与函数名之间的间隔正则)
# 仅用于 --exclude-def: 先从匹配结果中跳过的定义形式
LANG_RULES = {
    "go": (r"func", r".+"),
    "python": (r"def", r"\s+"),
    "javascript": (r"function", r".+"),
    "typescript": (r"function", r".+"),
    "rust": (r"fn", r"\s+"),
    "ruby": (r"def", r"\s+"),
    "php": (r"function", r".+"),
    "shell": (r"function", r"\s+"),
    "lua": (r"function", r".+"),
    # C 家族没有函数关键字, 退而用常见类型/修饰符作为关键字
    "cfamily": (
        r"(?:void|int|char|float|double|long|short|unsigned|signed|bool|boolean|"
        r"auto|var|string|static|public|private|protected|final|inline|const|"
        r"virtual|async|new|extern)",
        r".+",
    ),
}
LANG_ALIASES = {
    "golang": "go", "py": "python", "js": "javascript", "ts": "typescript",
    "rs": "rust", "rb": "ruby", "sh": "shell", "bash": "shell", "zsh": "shell",
    "c": "cfamily", "cpp": "cfamily", "c++": "cfamily", "cc": "cfamily",
    "java": "cfamily", "cs": "cfamily", "csharp": "cfamily",
    "swift": "cfamily", "kt": "cfamily", "kotlin": "cfamily",
}
# 语言 -> ripgrep 内置文件类型(--type), 用于 --lang 时只搜该语言的文件。
# 这里用用户可传入的原始名字(含别名), 因为归一化后的 cfamily 无法区分 C/C++/Java。
LANG_TYPES = {
    "go": "go", "golang": "go",
    "python": "py", "py": "py",
    "javascript": "js", "js": "js",
    "typescript": "ts", "ts": "ts",
    "rust": "rust", "rs": "rust",
    "ruby": "ruby", "rb": "ruby",
    "php": "php", "shell": "sh", "sh": "sh", "bash": "sh", "zsh": "sh",
    "lua": "lua", "c": "c", "cpp": "cpp", "c++": "cpp", "cc": "cpp",
    "java": "java", "cs": "cs", "csharp": "cs",
    "swift": "swift", "kt": "kotlin", "kotlin": "kotlin",
}


@dataclass
class SearchOptions:
    """透传给 ripgrep 的常用选项。"""

    after: int = 0
    before: int = 0
    ignore_case: bool = False
    line_number: bool = True
    hidden: bool = False
    no_ignore: bool = False
    files_with_matches: bool = False
    with_filename: bool = False
    color: bool = False
    globs: List[str] = field(default_factory=list)
    rg_type: Optional[str] = None


def ensure_utf8_output() -> None:
    """尽量强制 UTF-8 输出, 避免 Windows 控制台代码页导致中文乱码。"""
    out = sys.stdout
    reconf = getattr(out, "reconfigure", None)
    if callable(reconf):
        try:
            reconf(encoding="utf-8")
            return
        except (AttributeError, ValueError):
            pass
    buf = getattr(out, "buffer", None)
    if buf is not None:
        sys.stdout = io.TextIOWrapper(buf, encoding="utf-8", errors="replace")


def resolve_lang(lang: Optional[str]) -> str:
    """把别名归一到 LANG_RULES 中的语言名; 不传时默认 go。"""
    if not lang:
        return "go"
    name = lang.lower()
    return LANG_ALIASES.get(name, name)


def resolve_rg_type(lang: Optional[str]) -> Optional[str]:
    """把 --lang 映射为 rg 内置文件类型; 不传时返回 None(不过滤)。"""
    if not lang:
        return None
    return LANG_TYPES.get(lang.lower())


def build_pattern(func_name: str, lang: Optional[str] = None,
                  exclude_def: bool = False, all_refs: bool = False) -> str:
    """构造引用匹配正则。

    默认 ``\\b{name}\\b\\s*\\(``; ``all_refs`` 时放宽为 ``\\b{name}\\b``。
    ``exclude_def`` 时用 PCRE2 的 ``(*SKIP)(*F)`` 先跳过该语言的函数定义形式。
    函数名中的正则元字符按字面处理。
    """
    name = re.escape(func_name)
    if all_refs:
        return r"\b" + name + r"\b"
    call = r"\b" + name + r"\b\s*\("
    if not exclude_def:
        return call
    lang_name = resolve_lang(lang)
    keyword, gap = LANG_RULES[lang_name]
    definition = r"\b" + keyword + r"\b" + gap + r"\b" + name + r"\b\s*\("
    return r"(?:" + definition + r")(*SKIP)(*F)|" + call


def find_rg(explicit: Optional[str] = None) -> Optional[str]:
    """定位 ripgrep 可执行文件。

    优先级: 命令行 --rg > 环境变量 RG / DUCK_RG > PATH >
    常见工具内置 ripgrep 的安装位置(适用于未加入 PATH 的 Windows 环境)。
    """
    def resolve(candidate: str) -> Optional[str]:
        found = shutil.which(candidate) if os.sep not in candidate and "/" not in candidate else None
        if found:
            return found
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
        return None

    # 显式指定(命令行/环境变量)具有最高优先级, 失败时直接报错, 不静默回退到其它位置
    if explicit:
        return resolve(explicit)
    for key in ("RG", "DUCK_RG"):
        value = os.environ.get(key)
        if value:
            return resolve(value)

    found = shutil.which("rg")
    if found:
        return found

    home = os.path.expanduser("~")
    suffix = ".exe" if os.name == "nt" else ""
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    known_dirs = [
        os.path.join(home, ".cargo", "bin"),
        os.path.join(home, ".cache", "opencode", "bin"),
        os.path.join(local_app_data, "trae-cli", "ripgrep") if local_app_data else "",
    ]
    for directory in known_dirs:
        if not directory:
            continue
        path = os.path.join(directory, "rg" + suffix)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def is_minified(path: str) -> bool:
    """判断文件是否是压缩/打包后的代码: 看文件名, 再看开头一段的超长行。"""
    name = os.path.basename(path).lower()
    if ".min." in name or "-min." in name:
        return True
    if os.path.splitext(name)[1] not in MINIFIED_EXTS:
        return False
    try:
        with open(path, "rb") as fp:
            head = fp.read(MINIFIED_SAMPLE_BYTES)
    except OSError:
        # 读不到(如特殊文件)时交给 rg 自己处理, 不在这里误杀
        return False
    if not head:
        return False
    lines = head.splitlines()
    if not lines:
        return False
    longest = max(len(line) for line in lines)
    if longest > MINIFIED_LINE_LEN:
        return True
    # 行数极少但单行较长, 也多半是打包产物
    return len(lines) <= 4 and longest > 2000


def list_search_files(rg: str, paths: List[str],
                      opts: SearchOptions) -> Optional[List[str]]:
    """用 rg --files 枚举实际会搜索的文件(沿用 ignore/glob/hidden 规则)。

    返回 None 表示枚举失败(例如路径不存在), 此时调用方应跳过过滤, 让正式搜索去报错。
    """
    cmd = [rg, "--files"]
    if opts.rg_type:
        cmd.extend(["--type", opts.rg_type])
    if opts.hidden:
        cmd.append("--hidden")
    if opts.no_ignore:
        cmd.append("--no-ignore")
    for glob in opts.globs:
        cmd.extend(["--glob", glob])
    cmd.extend(["--"])
    cmd.extend(paths)
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, errors="replace", check=False)
    except OSError:
        return None
    if proc.returncode not in (0, 1) or proc.stdout is None:
        return None
    return [line for line in proc.stdout.splitlines() if line]


def filter_minified_files(rg: str, paths: List[str],
                          opts: SearchOptions) -> Tuple[List[str], List[str]]:
    """剔除压缩文件, 返回 (保留的路径, 被剔除的路径)。"""
    listed = list_search_files(rg, paths, opts)
    if listed is None:
        return (paths, [])
    kept: List[str] = []
    dropped: List[str] = []
    for path in listed:
        if is_minified(path):
            dropped.append(path)
        else:
            kept.append(path)
    return (kept, dropped)


def build_command(rg: str, pattern: str, paths: List[str], opts: SearchOptions,
                  pcre: bool = False) -> List[str]:
    """拼装 rg 命令行参数。"""
    argv = [rg, "--color=always" if opts.color else "--color=never"]
    if pcre:
        # (*SKIP)(*F) 属于 PCRE2 语法, 需要显式开启
        argv.append("--pcre2")
    if opts.rg_type:
        argv.extend(["--type", opts.rg_type])
    if opts.line_number:
        argv.append("--line-number")
    if opts.ignore_case:
        argv.append("--ignore-case")
    if opts.hidden:
        argv.append("--hidden")
    if opts.no_ignore:
        argv.append("--no-ignore")
    if opts.files_with_matches:
        argv.append("--files-with-matches")
    if opts.with_filename:
        argv.append("--with-filename")
    argv.extend(["--after-context", str(opts.after)])
    argv.extend(["--before-context", str(opts.before)])
    for glob in opts.globs:
        argv.extend(["--glob", glob])
    # -e 显式给出 pattern, 避免函数名以 '-' 开头时被当作选项;
    # -- 之后全部视为路径, 兼容以 '-' 开头的文件名。
    argv.extend(["-e", pattern, "--"])
    argv.extend(paths)
    return argv


def format_command_preview(cmd: List[str], max_paths: int = 5) -> str:
    """verbose 日志里截断文件列表, 避免展开目录后输出几百个路径。"""
    if "--" not in cmd:
        return " ".join(cmd)
    index = cmd.index("--")
    files = cmd[index + 1:]
    if len(files) <= max_paths:
        return " ".join(cmd)
    head = cmd[:index + 1]
    tail = ["... (+%d files)" % (len(files) - max_paths)]
    return " ".join(head + files[:max_paths] + tail)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="基于 ripgrep 搜索函数引用, 正则为 \\b{func_name}\\b\\s*\\(",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "默认正则: \\b<函数名>\\b\\s*\\( (匹配 foo( / obj.foo( 等调用形式)。\n"
            "--all 放宽为 \\b<函数名>\\b, 连赋值、传参、注释与字符串里的提及一起找。\n"
            "--exclude-def 用 PCRE2 排除 --lang 对应语言的函数定义行(只留调用点)。\n"
            "--lang 同时限定只搜该语言的文件(通过 rg --type), 如 python 只搜 *.py/*.pyi。\n"
            "支持语言(默认 go): " + ", ".join(sorted(LANG_RULES)) + "\n"
            "别名: " + ", ".join("%s=%s" % kv for kv in sorted(LANG_ALIASES.items())) + "\n\n"
            "默认跳过 minified 代码文件(文件名含 .min. / -min., 或 js/css/html 等资源文件\n"
            "单行超过 10000 字节); 源码文件里的长字符串不算压缩代码。\n\n"
            "示例:\n"
            "  rg-ref HandleRequest -A 20 -B 5 .     # 显示调用点前后各若干行\n"
            "  rg-ref foo --lang python --exclude-def src/\n"
            "  rg-ref Serve --all -g '*.go' src/\n"
            "  rg-ref Serve --rg /path/to/rg\n"
            "  rg-ref Serve --include-minified dist/\n\n"
            "退出码与 rg 一致: 0=有命中, 1=无命中, 2=错误。\n"
        ),
    )
    parser.add_argument("func_name", help="要搜索的函数名(按字面匹配)")
    parser.add_argument("--lang", default=None, metavar="LANG",
                        help="限定搜索的语言文件(默认不过滤); 也用于 --exclude-def 的定义正则: "
                             + ", ".join(sorted(LANG_RULES)))
    parser.add_argument("paths", nargs="*", default=None,
                        help="搜索的文件或目录(默认当前目录 '.')")
    parser.add_argument("-A", "--after-context", type=int, default=None, metavar="N",
                        help="显示匹配行之后的 N 行")
    parser.add_argument("-B", "--before-context", type=int, default=None, metavar="N",
                        help="显示匹配行之前的 N 行")
    parser.add_argument("-C", "--context", type=int, default=None, metavar="N",
                        help="同时设置 -A 与 -B (可再被显式 -A/-B 覆盖)")
    parser.add_argument("-i", "--ignore-case", action="store_true", help="忽略大小写")
    parser.add_argument("-g", "--glob", action="append", default=None, metavar="GLOB",
                        help="只包含/排除匹配 GLOB 的文件(可重复, 与 rg -g 一致)")
    parser.add_argument("--hidden", action="store_true", help="同时搜索隐藏文件与目录")
    parser.add_argument("--no-ignore", action="store_true", help="不忽略 .gitignore 等规则")
    parser.add_argument("--no-line-number", action="store_true", help="不显示行号")
    parser.add_argument("-l", "--files-with-matches", action="store_true",
                        help="只打印含匹配的文件名")
    parser.add_argument("--all", dest="all_refs", action="store_true",
                        help="匹配函数名的所有提及(含赋值/传参/注释), 不只是调用")
    parser.add_argument("--exclude-def", action="store_true",
                        help="排除函数定义行, 只保留调用点(需要 rg 支持 PCRE2)")
    parser.add_argument("--include-minified", action="store_true",
                        help="连压缩/打包文件也一起搜索(默认跳过)")
    parser.add_argument("--rg", default=None, metavar="PATH",
                        help="指定 rg 可执行文件(也可用环境变量 RG / DUCK_RG)")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="在 stderr 打印实际执行的 rg 命令及跳过的压缩文件")
    return parser


def parse_cli_args(parser: argparse.ArgumentParser,
                   argv: Optional[List[str]] = None) -> argparse.Namespace:
    """支持选项与路径混排(如 'rg-ref foo --lang python src/')。"""
    intermixed = getattr(parser, "parse_intermixed_args", None)
    if callable(intermixed):
        return intermixed(argv)
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parse_cli_args(parser, argv)

    values = [args.after_context, args.before_context, args.context]
    if any(v is not None and v < 0 for v in values):
        parser.error("上下文行数不能为负数")
    if args.all_refs and args.exclude_def:
        parser.error("--all 与 --exclude-def 不能同时使用")

    after = args.after_context if args.after_context is not None else (args.context or 0)
    before = args.before_context if args.before_context is not None else (args.context or 0)

    lang = resolve_lang(args.lang)
    if lang not in LANG_RULES:
        parser.error("不支持的语言 '%s'; 支持: %s"
                     % (args.lang, ", ".join(sorted(set(LANG_RULES) | set(LANG_ALIASES)))))

    ensure_utf8_output()
    pattern = build_pattern(args.func_name, lang, args.exclude_def, args.all_refs)
    rg = find_rg(args.rg)
    if rg is None:
        sys.stderr.write(
            "rg-ref: 未找到 rg 可执行文件; 请安装 ripgrep, 或用 --rg / RG 环境变量指定路径\n")
        return EXIT_ERROR

    opts = SearchOptions(
        after=after,
        before=before,
        ignore_case=args.ignore_case,
        line_number=not args.no_line_number,
        hidden=args.hidden,
        no_ignore=args.no_ignore,
        files_with_matches=args.files_with_matches,
        color=sys.stdout.isatty(),
        globs=args.glob or [],
        rg_type=resolve_rg_type(args.lang),
    )

    search_paths = args.paths or ["."]
    if not args.include_minified:
        kept, dropped = filter_minified_files(rg, search_paths, opts)
        if dropped:
            if args.verbose:
                preview = ", ".join(dropped[:5])
                if len(dropped) > 5:
                    preview += " ..."
                sys.stderr.write("rg-ref: 跳过 %d 个 minified 文件: %s\n"
                                 % (len(dropped), preview))
            if not kept:
                return 1
            # 从目录展开成具体文件后, 显式带上文件名, 保持原来的输出格式
            search_paths = kept
            opts.with_filename = True

    cmd = build_command(rg, pattern, search_paths, opts, pcre=args.exclude_def)
    if args.verbose:
        sys.stderr.write("rg-ref: " + format_command_preview(cmd) + "\n")

    try:
        proc = subprocess.run(cmd, check=False)
    except OSError as e:
        sys.stderr.write("rg-ref: 无法执行 %s: %s\n" % (rg, e))
        return EXIT_ERROR
    return proc.returncode


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(build_parser().format_help())
        sys.exit(0)
    sys.exit(main())
