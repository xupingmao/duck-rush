# -*- coding: utf-8 -*-
"""文件名 slug 转换的纯逻辑模块。

规则:
* 中文字符转成拼音(默认无声调、小写), 有多音字时按 pypinyin 常用词库处理
* 空格、标点等非 ASCII 字母数字字符转成下划线, 连续下划线合并为一个
* 文件扩展名保持不变

pypinyin 为可选依赖, 按需导入: 未安装时只在真正调用转换函数时报错,
这样 `-h/--help` 等只读操作不依赖该库也能正常工作。
"""
import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

DEFAULT_MAX_LENGTH = 255
REPLACE_SEP = "_"
MARKING_RE = re.compile(r"[\u0300-\u036f]")
UNDERSCORE_RE = re.compile(r"_+")


class SlugDependencyError(RuntimeError):
    """缺少 slug 转换所需的第三方依赖。"""


@dataclass
class SlugOptions:
    """slug 转换选项。"""

    keep_case: bool = False
    pinyin_sep: str = ""
    max_length: int = DEFAULT_MAX_LENGTH


def _to_pinyin(text: str, sep: str) -> str:
    """把中文转成拼音, 其余字符原样保留后由调用方统一做符号替换。"""
    try:
        from pypinyin import Style, lazy_pinyin  # type: ignore[import-untyped]
    except ImportError as ex:
        raise SlugDependencyError(
            "缺少依赖 pypinyin, 请先执行 `python install.py` 或 `pip install pypinyin`"
        ) from ex
    syllables = lazy_pinyin(text, style=Style.NORMAL, errors=lambda part: part)
    return sep.join(str(item) for item in syllables)


def _slugify_core(text: str, opts: SlugOptions) -> str:
    """把任意文本转成 slug 主体(不含扩展名处理)。"""
    converted = _to_pinyin(text, opts.pinyin_sep)
    decomposed = unicodedata.normalize("NFKD", converted)

    pieces: list = []
    for char in decomposed:
        if MARKING_RE.match(char):
            # é -> e + 附加符号, 附加符号直接丢弃
            continue
        if char.isascii() and char.isalnum():
            pieces.append(char if opts.keep_case else char.lower())
        else:
            pieces.append(REPLACE_SEP)

    return UNDERSCORE_RE.sub(REPLACE_SEP, "".join(pieces)).strip(REPLACE_SEP)


def slugify_basename(name: str, options: Optional[SlugOptions] = None) -> str:
    """把文件名(不含目录)转换成 slug 形式。

    扩展名保持原样; 转换后主名部分为空时返回空字符串, 由调用方决定如何处理。
    """
    opts = options if options is not None else SlugOptions()
    namepart, ext = os.path.splitext(name)
    slug = _slugify_core(namepart, opts)
    if not slug:
        return ""
    return slug + ext


def slugify_text(text: str, options: Optional[SlugOptions] = None) -> str:
    """把普通文本转成 slug。

    与 slugify_basename 不同, 不按扩展名切分: 文本里的点号等符号也转成下划线。
    结果为空时返回空字符串, 由调用方决定如何处理。
    """
    opts = options if options is not None else SlugOptions()
    return _slugify_core(text, opts)


def needs_truncation(name: str, max_length: int = DEFAULT_MAX_LENGTH) -> bool:
    """文件名是否超过长度上限。"""
    return len(name) > max_length


def truncate_basename(name: str, max_length: int = DEFAULT_MAX_LENGTH) -> str:
    """截断超长文件名, 尽量保留扩展名与完整的主名末尾边界。

    * 优先只截断主名部分, 保留扩展名
    * 截断后末尾的 `_`/`-`/`.` 会被去掉, 避免出现难看的尾部符号
    * 扩展名本身就超过上限时, 退化为直接截断整串
    """
    if len(name) <= max_length:
        return name
    namepart, ext = os.path.splitext(name)
    keep = max_length - len(ext)
    if keep <= 0:
        return name[:max_length]
    trimmed = namepart[:keep].rstrip(REPLACE_SEP + "-.")
    if not trimmed:
        trimmed = namepart[:keep]
    return trimmed + ext
