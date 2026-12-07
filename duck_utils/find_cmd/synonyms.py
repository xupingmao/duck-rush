# -*- coding: utf-8 -*-
"""duck-find-cmd 的同义词表。

查询词与命令名/别名做精确匹配之外, 还会检查同义词: 例如用户说 `删除`,
而命令只声明了 `remove` 别名时, 依然能够命中。同义词命中的权重低于直接
命中, 也不计入"全部关键词命中"奖励, 避免把无关命令一起捞出来。

同义词组为中英文混排, 组内任意两词互为同义词。新增同义词直接往
SYNONYM_GROUPS 里加一组即可, 无需重建索引 (同义词在查询时展开)。
"""
from typing import Dict, List, Optional, Set

# 精选的常用同义词组; 词表过宽会放大误命中, 新增时请保持组内语义紧凑。
SYNONYM_GROUPS: List[List[str]] = [
    ["clean", "clear", "purge", "tidy", "清理", "清除", "清扫", "打扫"],
    ["delete", "remove", "rm", "del", "删除", "移除", "删掉", "删"],
    ["disk", "drive", "storage", "volume", "磁盘", "硬盘", "存储"],
    ["space", "usage", "occupy", "空间", "占用", "容量"],
    ["junk", "garbage", "trash", "rubbish", "cache", "temp", "垃圾", "废物", "缓存", "临时"],
    ["duplicate", "dup", "重复", "副本", "去重"],
    ["find", "search", "seek", "lookup", "locate", "查找", "搜索", "寻找", "检索", "找"],
    ["list", "enumerate", "列出", "列举"],
    ["convert", "transform", "change", "转换", "转化", "转"],
    ["compress", "zip", "archive", "压缩", "打包", "归档"],
    ["extract", "unzip", "decompress", "解压", "解包"],
    ["download", "fetch", "下载", "抓取"],
    ["open", "launch", "打开", "启动"],
    ["copy", "cp", "复制", "拷贝"],
    ["rename", "重命名", "改名"],
    ["encode", "encoding", "charset", "编码", "转码", "字符集"],
    ["time", "timestamp", "date", "时间", "时间戳", "日期"],
    ["calculate", "compute", "calc", "math", "计算", "算术", "运算"],
    ["translate", "翻译", "译"],
    ["port", "端口"],
    ["network", "net", "网络"],
    ["file", "files", "文件"],
    ["directory", "folder", "dir", "目录", "文件夹"],
    ["video", "视频", "影片"],
    ["image", "photo", "picture", "图片", "照片", "图像"],
    ["help", "usage", "帮助", "说明"],
    ["favorite", "bookmark", "收藏", "书签"],
    ["count", "statistics", "stats", "统计", "计数"],
    ["fix", "repair", "修复", "修理"],
    ["sort", "order", "排序", "排列"],
    ["filter", "过滤", "筛选"],
    ["split", "分割", "切分"],
    ["merge", "combine", "合并", "拼接"],
    ["line", "lines", "行"],
    ["history", "历史", "记录"],
]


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
