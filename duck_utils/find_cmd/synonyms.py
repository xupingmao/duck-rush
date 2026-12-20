# -*- coding: utf-8 -*-
"""duck-find-cmd 的同义词表。

词表放在仓库 config/synonyms.jsonl, JSONL 格式: 每行一个 JSON 数组, 表示
一组互为同义的词 (中英文混排, 组内任意两词互为同义词)。编辑词表后无需改
代码或重建索引, 下次查询即生效 (同义词在查询时展开)。

查询词与命令名/别名做精确匹配之外, 还会检查同义词: 例如用户说 `删除`,
而命令只声明了 `remove` 别名时, 依然能够命中。同义词命中的权重低于直接
命中, 也不计入"全部关键词命中"奖励, 避免把无关命令一起捞出来。

可用环境变量 DUCK_SYNONYMS_FILE 指定另一个词表文件 (覆盖仓库默认文件),
便于用户自定义或测试。
"""
import json
import os
import sys
from typing import Dict, List, Optional, Set

from duck_utils.find_cmd.catalog import get_repo_root

SYNONYM_FILENAME = "synonyms.jsonl"
SYNONYM_ENV_VAR = "DUCK_SYNONYMS_FILE"


def get_synonyms_path() -> str:
    """返回词表路径: 环境变量 DUCK_SYNONYMS_FILE 优先, 否则用仓库 config/。"""
    override = os.environ.get(SYNONYM_ENV_VAR)
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(get_repo_root(), "config", SYNONYM_FILENAME)


def load_synonym_groups(path: Optional[str] = None) -> List[List[str]]:
    """从 JSONL 词表读取同义词组: 每行一个 JSON 数组。

    空行跳过; 无法解析或非数组的行跳过并写 stderr (不中断其余行); 组内只
    保留非空字符串, 空组丢弃。文件缺失或没有有效行时返回空列表。
    """
    target = path or get_synonyms_path()
    try:
        with open(target, "r", encoding="utf-8") as fp:
            lines = fp.readlines()
    except OSError as ex:
        sys.stderr.write("同义词词表无法读取, 按空词表处理: %s (%s)\n" % (target, ex))
        return []
    groups: List[List[str]] = []
    for lineno, line in enumerate(lines, 1):
        text = line.strip()
        if not text:
            continue
        try:
            item = json.loads(text)
        except ValueError as ex:
            sys.stderr.write("同义词词表第 %d 行无法解析, 已跳过: %s (%s)\n"
                             % (lineno, target, ex))
            continue
        if not isinstance(item, list):
            sys.stderr.write("同义词词表第 %d 行不是数组, 已跳过: %s\n" % (lineno, target))
            continue
        group = [str(word) for word in item if isinstance(word, str) and word.strip()]
        if group:
            groups.append(group)
    return groups


# 精选的常用同义词组在 config/synonyms.jsonl 中维护; 词表过宽会放大误命中,
# 新增时请保持组内语义紧凑。
SYNONYM_GROUPS: List[List[str]] = load_synonym_groups()


def build_synonym_map(groups: Optional[List[List[str]]] = None) -> Dict[str, Set[str]]:
    """构建 词 -> 同义词集合 的双向映射 (可自定义词表, 便于测试)。"""
    source = SYNONYM_GROUPS if groups is None else groups
    mapping: Dict[str, Set[str]] = {}
    for group in source:
        words = [word.strip().lower() for word in group if word.strip()]
        for word in words:
            bucket = mapping.setdefault(word, set())
            bucket.update(other for other in words if other != word)
    return mapping


SYNONYM_MAP: Dict[str, Set[str]] = build_synonym_map()


def get_synonyms(token: str) -> Set[str]:
    """返回 token 的同义词 (小写); 未收录时返回空集合。

    英文复数做简单还原 (duplicates -> duplicate), 只处理长度大于 3 且不以
    ss 结尾的词, 避免 status -> statu 这类误还原。
    """
    word = token.strip().lower()
    synonyms = SYNONYM_MAP.get(word)
    if synonyms is not None:
        return synonyms
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        base = word[:-1]
        found = SYNONYM_MAP.get(base, set())
        if found:
            # 还原后的原形也要带上, 否则命中不了直接以原形声明的别名
            return found | {base}
    return set()
