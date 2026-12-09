#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对文件名或输入文本进行 slug 处理: 特殊符号转下划线, 中文转拼音。

文件模式:
  duck-slug -n ./photos                 # 只读预览, 不修改任何文件
  duck-slug ./photos -r                 # 递归处理, 打印计划后确认再改名
  duck-slug ./photos -r -y              # 跳过整体确认, 直接改名
  duck-slug ./photos --long truncate    # 超过 255 字符时自动截断后改名
  duck-slug ./a.txt ./b.txt -n          # 处理指定的多个文件
  duck-find . -name "*.txt" | duck-slug -i -n

文本模式(只输出到 stdout, 不读写文件):
  duck-slug -t "中文 标题!!"            # 输出 zhongwen_biaoti
  duck-slug -t "Hello 世界" -t "另一个 文本"  # 每行输出一个结果
  echo "中文 标题" | duck-slug -T       # 从标准输入逐行读取文本

规则:
  * 中文按 pypinyin 常用词库转成拼音(无声调、小写), 可用 --pinyin-sep 加分隔符
  * 非 ASCII 字母数字(空格、标点等)统一转成 _, 连续的 _ 合并为一个
  * 文件模式保留扩展名、只处理文件不重命名目录; 文本模式整段文本都参与转换
  * 默认小写 ASCII 字母, --keep-case 可保留原大小写
  * 默认忽略隐藏文件, -H 可一并处理

长度处理:
  * 新文件名超过 --max-length(默认 255)时, 默认先询问是否截断:
    确认截断则改名, 否则跳过该文件; --long truncate/skip 可免交互指定策略
  * 文本模式无需确认, 默认直接截断; --long skip 可跳过超长结果
  * 截断去掉末尾多余的 _/-/., 文件模式还会尽量保留扩展名
"""
import argparse
import locale
import os
import stat
import sys
from typing import List, NamedTuple, Optional, Sequence, Tuple

try:
    from duck_utils import slug_util
except ImportError:
    sys.stderr.write("无法导入 duck_utils 模块, 请先执行 `python install.py` 安装后重试。\n")
    sys.exit(1)

LONG_POLICIES = ("ask", "truncate", "skip")


class Plan(NamedTuple):
    """一条重命名计划。"""

    old_path: str
    old_name: str
    new_name: str
    final_name: str
    too_long: bool


def is_hidden(path: str) -> bool:
    """判断是否为隐藏文件: 名称以 . 开头, 或 Windows 下带隐藏属性。"""
    basename = os.path.basename(path.rstrip(os.sep))
    if basename.startswith("."):
        return True
    if os.name == "nt":
        try:
            if os.stat(path).st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN:
                return True
        except OSError:
            pass
    return False


def read_stdin_text() -> str:
    """读取标准输入, 兼容 UTF-8 与中文 Windows 的 GBK 管道输出。"""
    buffer = getattr(sys.stdin, "buffer", None)
    if buffer is None:
        return sys.stdin.read()
    data = buffer.read()
    encodings = ["utf-8"]
    for encoding in (locale.getpreferredencoding(False), "gbk"):
        if encoding and encoding.lower() not in [e.lower() for e in encodings]:
            encodings.append(encoding)
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def read_stdin_files() -> List[str]:
    """从标准输入按行读取文件路径, 忽略空行与 # 开头的注释行。"""
    lines: Sequence[str] = read_stdin_text().splitlines()
    files: List[str] = []
    for line in lines:
        path = line.strip().lstrip("\ufeff").strip()
        if path and not path.startswith("#"):
            files.append(path)
    return files


def collect_files(
    paths: Sequence[str],
    recursive: bool,
    use_stdin: bool,
    include_hidden: bool,
) -> List[str]:
    """收集待处理的文件路径(去重后按路径排序)。"""
    candidates: List[str] = []
    if use_stdin:
        candidates = read_stdin_files()
    else:
        for path in paths:
            if os.path.isfile(path):
                candidates.append(path)
            elif os.path.isdir(path):
                if recursive:
                    for dirpath, _, filenames in os.walk(path):
                        for fname in filenames:
                            candidates.append(os.path.join(dirpath, fname))
                else:
                    for fname in os.listdir(path):
                        candidates.append(os.path.join(path, fname))
            else:
                print("警告: 路径不存在或不是文件/目录: %s" % path, file=sys.stderr)

    files: List[str] = []
    seen = set()
    for path in candidates:
        if not os.path.isfile(path):
            continue
        if not include_hidden and is_hidden(path):
            continue
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            continue
        seen.add(key)
        files.append(path)
    files.sort()
    return files


def build_plans(
    files: Sequence[str],
    options: slug_util.SlugOptions,
) -> Tuple[List[Plan], int]:
    """构造重命名计划, 返回 (计划列表, 跳过数量)。"""
    plans: List[Plan] = []
    skipped = 0
    claimed = set()
    for old_path in files:
        old_name = os.path.basename(old_path)
        new_name = slug_util.slugify_basename(old_name, options)
        if not new_name or new_name == old_name:
            skipped += 1
            continue

        too_long = slug_util.needs_truncation(new_name, options.max_length)
        final_name = (slug_util.truncate_basename(new_name, options.max_length)
                      if too_long else new_name)
        new_path = os.path.join(os.path.dirname(old_path), final_name)
        key = os.path.normcase(os.path.abspath(new_path))
        if key in claimed or os.path.exists(new_path):
            print("警告: 跳过(目标文件名已被占用): %s -> %s" % (old_path, final_name),
                  file=sys.stderr)
            skipped += 1
            continue
        claimed.add(key)
        plans.append(Plan(old_path, old_name, new_name, final_name, too_long))
    return plans, skipped


def print_plans(plans: Sequence[Plan], skipped: int, max_length: int) -> None:
    """打印转换计划(纯只读输出)。"""
    if not plans:
        print("没有需要重命名的文件(跳过 %s 个)" % skipped)
        return
    print("计划处理 %s 个文件(跳过 %s 个):" % (len(plans), skipped))
    for index, plan in enumerate(plans, start=1):
        print("  [%02d] %s" % (index, plan.old_path))
        if plan.too_long:
            print("       -> %s (%s 字符, 超过 %s)" %
                  (plan.new_name, len(plan.new_name), max_length))
            print("       => 截断: %s (%s 字符)" %
                  (plan.final_name, len(plan.final_name)))
        else:
            print("       -> %s" % plan.new_name)


def confirm(prompt: str) -> bool:
    """交互确认。stdin 非交互终端时不做任何假设, 一律返回 False。"""
    if not sys.stdin.isatty():
        print("标准输入非交互终端, 无法确认; 请使用 -y 或指定 --long 策略",
              file=sys.stderr)
        return False
    sys.stderr.write(prompt)
    sys.stderr.flush()
    try:
        answer = sys.stdin.readline()
    except (KeyboardInterrupt, EOFError):
        return False
    return answer.strip().lower() in ("y", "yes")


def read_text_stdin() -> List[str]:
    """从标准输入按行读取待转换文本, 去掉行尾换行符。"""
    return read_stdin_text().splitlines()


def run_text_mode(
    texts: Sequence[str],
    options: slug_util.SlugOptions,
    long_policy: str,
) -> int:
    """把输入文本逐行转成 slug 输出到 stdout, 不读写任何文件。"""
    for text in texts:
        if not text.strip():
            continue
        try:
            slug = slug_util.slugify_text(text, options)
        except slug_util.SlugDependencyError as ex:
            print("错误: %s" % ex, file=sys.stderr)
            return 1
        if not slug:
            continue
        if slug_util.needs_truncation(slug, options.max_length):
            if long_policy == "skip":
                print("跳过超长文本: %s" % text[:40], file=sys.stderr)
                continue
            slug = slug_util.truncate_basename(slug, options.max_length)
            print("提示: 超长结果已截断到 %s 字符" % options.max_length,
                  file=sys.stderr)
        print(slug)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="文件名或输入文本 slug 处理: 特殊符号转下划线, 中文转拼音",
        epilog="示例: duck-slug -t '中文 标题!!' | echo '中文' | duck-slug -T | "
               "duck-slug ./photos -r -y",
    )
    parser.add_argument("paths", nargs="*", default=None, metavar="PATH",
                        help="待处理的文件或目录(默认当前目录; -i 与文本模式时忽略)")
    parser.add_argument("-t", "--text", action="append", default=[], metavar="TEXT",
                        help="转换输入文本(可重复), 只输出结果到 stdout, 不处理文件")
    parser.add_argument("-T", "--text-stdin", "--text-from-stdin", action="store_true",
                        help="从标准输入按行读取待转换文本(与 -i 互斥)")
    parser.add_argument("-r", "--recursive", action="store_true",
                        help="递归处理子目录中的文件")
    parser.add_argument("-n", "--dry-run", action="store_true",
                        help="只读预览名称转换结果, 不修改文件")
    parser.add_argument("-y", "--yes", action="store_true",
                        help="跳过整体确认直接执行(超长文件仍按 --long 策略处理)")
    parser.add_argument("-i", "--stdin", action="store_true",
                        help="从标准输入按行读取文件路径, 代替 PATH 参数")
    parser.add_argument("-H", "--include-hidden", action="store_true",
                        help="一并处理隐藏文件(默认忽略)")
    parser.add_argument("--max-length", type=int, default=slug_util.DEFAULT_MAX_LENGTH,
                        help="文件名/文本结果长度上限, 默认 %(default)s")
    parser.add_argument("--long", choices=LONG_POLICIES, default="ask",
                        help="超长处理策略: ask=询问是否截断(文本模式直接截断), "
                             "truncate=自动截断, skip=跳过")
    parser.add_argument("--keep-case", action="store_true",
                        help="保留 ASCII 字母原大小写(默认转小写)")
    parser.add_argument("--pinyin-sep", default="", metavar="SEP",
                        help="拼音音节之间的分隔符, 默认无分隔符")
    args = parser.parse_args(argv)

    if args.max_length < 1:
        parser.error("--max-length 必须大于 0")

    text_mode = bool(args.text) or args.text_stdin
    if text_mode and (args.stdin or args.paths):
        parser.error("文本模式(-t/-T)不能与文件路径参数或 -i 同时使用")
    if args.text_stdin and sys.stdin.isatty():
        parser.error("-T 需要从标准输入读取文本, 请通过管道传入")

    options = slug_util.SlugOptions(
        keep_case=args.keep_case,
        pinyin_sep=args.pinyin_sep,
        max_length=args.max_length,
    )
    if text_mode:
        texts = list(args.text)
        if args.text_stdin:
            texts.extend(read_text_stdin())
        return run_text_mode(texts, options, args.long)

    paths = args.paths if args.paths is not None else ["./"]
    files = collect_files(paths, args.recursive, args.stdin, args.include_hidden)
    try:
        plans, skipped = build_plans(files, options)
    except slug_util.SlugDependencyError as ex:
        print("错误: %s" % ex, file=sys.stderr)
        return 1

    print_plans(plans, skipped, options.max_length)
    if not plans or args.dry_run:
        if args.dry_run and plans:
            print("预览模式(dry-run), 未修改任何文件")
        return 0

    long_plans = [plan for plan in plans if plan.too_long]
    if long_plans:
        if args.long == "truncate":
            print("将截断 %s 个超长文件名" % len(long_plans))
        elif args.long == "skip":
            plans = [plan for plan in plans if not plan.too_long]
            print("已跳过 %s 个超长文件名" % len(long_plans))
        elif confirm("发现 %s 个超长文件名, 是否截断后重命名? (y/n): " % len(long_plans)):
            print("将截断 %s 个超长文件名" % len(long_plans))
        else:
            plans = [plan for plan in plans if not plan.too_long]
            print("已跳过 %s 个超长文件名" % len(long_plans))

    if not plans:
        print("没有需要重命名的文件")
        return 0

    if not args.yes and not confirm("是否执行以上 %s 项重命名? (y/n): " % len(plans)):
        print("操作已取消")
        return 0

    changed = 0
    failed = 0
    for plan in plans:
        new_path = os.path.join(os.path.dirname(plan.old_path), plan.final_name)
        if not os.path.isfile(plan.old_path):
            print("跳过(文件已不存在): %s" % plan.old_path, file=sys.stderr)
            failed += 1
            continue
        if os.path.exists(new_path):
            print("跳过(目标已存在): %s" % new_path, file=sys.stderr)
            failed += 1
            continue
        try:
            os.rename(plan.old_path, new_path)
            print("%s -> %s" % (plan.old_path, new_path))
            changed += 1
        except OSError as ex:
            print("重命名失败: %s -> %s: %s" % (plan.old_path, new_path, ex),
                  file=sys.stderr)
            failed += 1
    print("处理完成: 重命名 %s 个文件, 失败/跳过 %s 个" % (changed, failed))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(main())
