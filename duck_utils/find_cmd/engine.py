# -*- coding: utf-8 -*-
"""duck-find-cmd 的离线模糊匹配引擎。

不依赖 LLM 或网络: 用名称分词、人工别名、简介文本、pypinyin 与 difflib
做加权打分。pypinyin 不可用时自动降级为不使用拼音, 其余功能照常工作。
"""
import difflib
import re
from typing import List, NamedTuple, Sequence, Set, Tuple

from duck_utils.find_cmd.catalog import CommandRecord
from duck_utils.find_cmd.synonyms import get_synonyms

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+")
_HAN_RE = re.compile(r"^[\u4e00-\u9fff]+$")
# 同义词命中是间接证据, 分数低于名称 (20)/别名 (25) 的直接命中
_SYNONYM_SCORE = 12.0
_STOPWORDS = {
    "my", "me", "the", "a", "an", "please", "pls", "i", "want", "to",
    "of", "for", "帮我", "我的", "我想", "一下", "查找", "搜索", "查看",
    "命令", "工具",
}


class SearchResult(NamedTuple):
    """一条搜索结果。score 仅为相关度排序依据, 不是百分比。"""

    name: str
    score: float
    desc: str
    reason: str


def _pinyin(text: str) -> List[str]:
    """把中文转成拼音音节; pypinyin 缺失时返回空列表。"""
    try:
        from pypinyin import lazy_pinyin
        return [str(item) for item in lazy_pinyin(text)]
    except Exception:
        return []


def _pinyin_part(text: str) -> List[str]:
    """中文片段 -> 拼音音节 + 拼音连写。"""
    syllables = _pinyin(text)
    result = list(syllables)
    joined = "".join(syllables)
    if joined:
        result.append(joined)
    return result


def _han_tokens(text: str) -> List[str]:
    """中文片段 -> 整词 + 相邻二元组 + 拼音音节 + 拼音连写。"""
    out: List[str] = []
    if len(text) == 1:
        out.append(text)
    else:
        out.append(text)
        out.extend(text[i:i + 2] for i in range(len(text) - 1))
    out.extend(_pinyin_part(text))
    return out


def query_pinyin_tokens(text: str) -> Set[str]:
    """查询中由中文生成的拼音 token, 用于抑制单音节误命中名称片段。"""
    result: Set[str] = set()
    for match in _TOKEN_RE.finditer(text.lower()):
        if _HAN_RE.match(match.group(0)):
            result.update(_pinyin_part(match.group(0)))
    return result


def tokenize_query(text: str) -> List[str]:
    """查询文本 -> 去重后的小写 token 列表 (英文词 + 中文片段 + 拼音)。"""
    tokens: List[str] = []
    for match in _TOKEN_RE.finditer(text.lower()):
        token = match.group(0)
        if _HAN_RE.match(token):
            tokens.extend(_han_tokens(token))
        elif token not in _STOPWORDS and (len(token) > 1 or token.isdigit()):
            tokens.append(token)
    result: List[str] = []
    seen: Set[str] = set()
    for token in tokens:
        if token not in seen:
            seen.add(token)
            result.append(token)
    return result[:40]


def name_tokens(name: str) -> Tuple[List[str], str]:
    """命令名 -> (分词列表, 紧凑形式); 如 duck-json-to-csv -> ([json,to,csv], jsontocsv)。"""
    cleaned = re.sub(r"^duck-", "", name.lower())
    parts = [p for p in re.split(r"[^a-z0-9\u4e00-\u9fff]+", cleaned) if p]
    return parts, "".join(parts)


def _split_keywords(keywords: List[str]) -> Tuple[Set[str], Set[str]]:
    """别名 -> (字面 token 集合, 拼音 token 集合)。"""
    literal: Set[str] = set()
    pinyin: Set[str] = set()
    for kw in keywords:
        kw = kw.strip().lower()
        if not kw:
            continue
        literal.add(kw)
        if _HAN_RE.match(kw):
            literal.update(kw[i:i + 2] for i in range(len(kw) - 1))
            pinyin.update(_pinyin_part(kw))
    return literal, pinyin


def _keyword_sets(keywords: List[str],
                  category_keywords: List[str]) -> Tuple[Set[str], Set[str], Set[str], Set[str]]:
    """分别返回命令别名与分类别名的字面/拼音集合。"""
    literal, pinyin = _split_keywords(keywords)
    cat_literal, cat_pinyin = _split_keywords(category_keywords)
    return literal, pinyin, cat_literal, cat_pinyin


def _synonym_hit(token: str, parts: List[str], literal: Set[str]) -> str:
    """token 的同义词命中命令名分词或专属别名时, 返回首个命中的同义词。"""
    for synonym in get_synonyms(token):
        if synonym in parts or synonym in literal:
            return synonym
    return ""


def score_command(tokens: List[str], query_compact: str,
                  record: CommandRecord, pinyin_tokens: Set[str]) -> Tuple[float, List[str]]:
    """给单条命令打分, 返回 (分数, 命中原因列表)。

    pinyin_tokens 是查询中由中文生成的拼音 token; 它们不该再按名称片段加分,
    否则 `li` 会误命中所有含 line / list 的命令。
    """
    if not tokens:
        return 0.0, []
    parts, compact = name_tokens(record.name)
    # 精确/包含匹配必须用带 duck- 前缀的完整名字, 否则 `json` 会把
    # duck-json 排在 duck-json-to-csv 前面
    full_compact = re.sub(r"[^a-z0-9]", "", record.name.lower())
    literal, pinyin, cat_literal, cat_pinyin = _keyword_sets(
        record.keywords, record.category_keywords)
    desc = record.desc.lower()
    score = 0.0
    reasons: List[str] = []
    hits = 0

    if full_compact and (full_compact in tokens or full_compact in query_compact):
        score += 100.0
        reasons.append("名称精确:" + record.name)
    elif full_compact and full_compact in "".join(tokens):
        score += 40.0
        reasons.append("名称包含:" + record.name)

    for token in tokens:
        reason = ""
        syn_hit = ""
        if token in parts or token == compact:
            score += 20.0
            reason = "名称:" + token
        elif token in literal:
            score += 25.0
            reason = "别名:" + token
        elif token in cat_literal:
            score += 10.0
            reason = "分类:" + token
        elif token in pinyin:
            score += 8.0
            reason = "拼音:" + token
        elif token in cat_pinyin:
            score += 3.0
            reason = "分类拼音:" + token
        elif token not in pinyin_tokens and len(token) > 2 and token in compact:
            score += 12.0
            reason = "名称片段:" + token
        elif len(token) > 1 and token in desc:
            score += 8.0
            reason = "简介:" + token
        else:
            # 同义词只查名称与命令专属别名; 分类别名太宽泛, 不放进来
            syn_hit = _synonym_hit(token, parts, literal)
            if syn_hit:
                score += _SYNONYM_SCORE
                reason = "同义词:%s→%s" % (token, syn_hit)
        if reason:
            # 同义词是间接命中, 不计入"全部关键词命中"奖励
            if not syn_hit:
                hits += 1
            reasons.append(reason)

    if hits == len(tokens):
        score += 15.0
        reasons.append("全部关键词命中")
    if query_compact and compact:
        ratio = difflib.SequenceMatcher(None, query_compact, compact).ratio()
        score += 10.0 * ratio
    return score, reasons


def search(query: str, commands: Sequence[CommandRecord], limit: int = 5,
           threshold: float = 20.0) -> List[SearchResult]:
    """按相关度从高到低返回匹配命令, 过滤掉低于 threshold 的结果。"""
    tokens = tokenize_query(query)
    if not tokens:
        return []
    query_compact = "".join(t for t in tokens if re.match(r"^[a-z0-9]+$", t))
    pinyin_tokens = query_pinyin_tokens(query)
    results: List[SearchResult] = []
    for record in commands:
        score, reasons = score_command(tokens, query_compact, record, pinyin_tokens)
        if score >= threshold:
            results.append(SearchResult(
                name=record.name,
                score=round(score, 1),
                desc=record.desc,
                reason="; ".join(reasons[:4]),
            ))
    results.sort(key=lambda item: (-item.score, item.name))
    return results[:max(1, limit)]
