# -*- coding: utf-8 -*-
"""duck-find-cmd - 用自然语言或关键词模糊查找 duck 命令。

用法:
  duck-find-cmd clean my disk       查找与磁盘清理相关的命令
  duck-find-cmd json 转 csv          中文查询
  duck-find-cmd qing li ci pan       拼音查询
  duck-find-cmd delete duplicates    同义词查询 (delete ≈ remove, duplicate ≈ 重复)
  duck-find-cmd --refresh            重建命令索引
  duck-find-cmd -h                   显示本帮助

选项:
  -n, --limit N       最多返回 N 条结果 (默认 5)
  --threshold N       最低相关度分数 (默认 20)
  --json             以 JSON 输出结果
  --verbose          显示命中原因与命令源文件路径
  --refresh          强制重新扫描并重建索引

说明:
  纯离线匹配, 不调用 LLM、不联网。支持中文、拼音与中英文同义词
  (如 磁盘≈硬盘、delete≈remove), 脚本也可用 @synonym 声明自己的同义词。
  索引保存在 ~/.duck-rush/data/duck-find-cmd/catalog.json, 新增命令后可用
  --refresh 更新。同义词表在仓库 config/synonyms.jsonl (JSONL, 每行一组),
  查询时展开 (改词表无需重建索引); 可用 DUCK_SYNONYMS_FILE 指向自定义词表。
  找到结果退出码为 0, 无结果或参数错误为 1。
"""
import argparse
import json
import sys
from typing import TYPE_CHECKING, List

# 延迟导入 duck_utils: 保证 -h 在没有安装 duck_utils 的解释器下也能打印帮助,
# 这样 `duck list` 采集简介时不会得到空描述。
if TYPE_CHECKING:
    from duck_utils.find_cmd.catalog import CommandRecord
    from duck_utils.find_cmd.engine import SearchResult


def _print_results(query: str, results: List["SearchResult"], verbose: bool) -> None:
    """以人类可读格式输出结果。"""
    if not results:
        print("未找到匹配命令: %s" % query)
        print("可尝试更短的关键词, 或用 duck list 查看全部命令")
        return
    print("找到 %d 个匹配命令 (查询: %s):" % (len(results), query))
    width = min(24, max(len(item.name) for item in results))
    for item in results:
        print("")
        print("  %-*s  %5.1f  %s" % (width, item.name, item.score, item.desc))
        if verbose:
            print("  %s命中: %s" % (" " * width, item.reason))
            print("  %s源码: %s" % (" " * width, _command_path(item.name)))
    print("")
    print("查看完整帮助: duck %s -h" % results[0].name)


def _command_path(name: str) -> str:
    """根据命令名回查源文件路径 (仅 --verbose 使用)。"""
    from duck_utils.find_cmd.catalog import load_index
    index = load_index()
    for obj in index.get("commands", []):
        if isinstance(obj, dict) and obj.get("name") == name:
            return str(obj.get("path", ""))
    return ""


def _print_json(results: List["SearchResult"]) -> None:
    """以 JSON 数组输出结果, 便于脚本消费。"""
    items = [
        {"name": item.name, "score": item.score,
         "desc": item.desc, "reason": item.reason}
        for item in results
    ]
    print(json.dumps(items, ensure_ascii=False, indent=2))


def main() -> None:
    # -h/--help 必须无副作用: 不建索引、不写文件, 放在最开头直接退出
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__.strip())
        sys.exit(0)

    from duck_utils.find_cmd.catalog import CommandRecord, load_index
    from duck_utils.find_cmd.engine import search

    parser = argparse.ArgumentParser(
        description="用自然语言或关键词模糊查找 duck 命令",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例: duck-find-cmd clean my disk",
    )
    parser.add_argument("query", nargs="*", help="模糊查询词, 如 clean my disk")
    parser.add_argument("-n", "--limit", type=int, default=5, help="最多返回条数 (默认 5)")
    parser.add_argument("--threshold", type=float, default=20.0,
                        help="最低相关度分数 (默认 20)")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument("--verbose", action="store_true", help="显示命中原因与源码路径")
    parser.add_argument("--refresh", action="store_true", help="强制重建命令索引")
    args = parser.parse_args()

    index = load_index(refresh=args.refresh)
    records = [CommandRecord.from_dict(obj) for obj in index.get("commands", [])
               if isinstance(obj, dict)]
    if args.refresh:
        sys.stderr.write("索引已重建: %d 条命令 -> %s\n"
                         % (len(records), _index_path()))

    query = " ".join(args.query).strip()
    if not query:
        if not args.refresh:
            parser.print_usage(sys.stderr)
            sys.stderr.write("请提供查询词, 或使用 --refresh 仅重建索引\n")
            sys.exit(1)
        return

    results = search(query, records, limit=args.limit, threshold=args.threshold)
    if args.json:
        _print_json(results)
    else:
        _print_results(query, results, args.verbose)
    sys.exit(0 if results else 1)


def _index_path() -> str:
    """返回索引文件路径, 仅用于提示信息。"""
    from duck_utils.find_cmd.catalog import get_index_path
    return get_index_path()


if __name__ == "__main__":
    main()
