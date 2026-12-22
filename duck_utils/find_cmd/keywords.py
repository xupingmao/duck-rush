# -*- coding: utf-8 -*-
"""duck-find-cmd 的手工关键词表。

命令名与简介缓存中大量条目只有 `usage: xxx.py [-h] ...` 这类文本, 缺少语义;
这里为常用命令补充中英文别名, 让 `clean my disk` / `清理磁盘` 这类模糊查询
能够命中 `clean-my-mac` / `duck-du` 等真正相关的命令。

新命令可在对应脚本的 docstring 中加 `@keyword k1 k2` 或 `@synonym s1 s2`,
索引构建时会自动读取; 这张表主要用来覆盖没有 docstring 的老脚本。查询时还会
展开 config/synonyms.jsonl 中的全局同义词表 (改同义词无需重建索引)。
"""
from typing import Dict, List

# 按命令全名索引 (与 duck list 展示的命令名一致)
COMMAND_KEYWORDS: Dict[str, List[str]] = {
    "clean-my-mac": ["clean", "disk", "cache", "junk", "xcode", "simulator",
                     "清理", "磁盘", "垃圾", "缓存", "空间"],
    "duck-du": ["disk", "usage", "space", "size", "磁盘", "占用", "空间", "大小"],
    "duck-disk-health": ["disk", "smart", "health", "磁盘", "健康"],
    "duck-rm-dup": ["duplicate", "dup", "重复", "去重"],
    "duck-rm": ["delete", "remove", "删除"],
    "duck-find": ["find", "file", "search", "查找", "文件"],
    "duck-grep": ["search", "text", "regex", "搜索", "文本", "正则"],
    "duck-list-cmd": ["list", "commands", "列出", "命令"],
    "duck-help": ["help", "search", "查找", "搜索", "帮助"],
    "duck-json-to-csv": ["json", "csv", "convert", "转换", "导出"],
    "duck-csv-to-json": ["csv", "json", "convert", "转换", "导入"],
    "duck-json": ["json", "format", "parse", "格式化", "解析", "转换"],
    "duck-calc": ["calculate", "math", "计算", "算术"],
    "duck-time": ["time", "timestamp", "date", "时间", "时间戳"],
    "duck-calendar": ["calendar", "date", "日历", "日期"],
    "duck-translate": ["translate", "翻译"],
    "duck-video-resize": ["video", "resize", "compress", "视频", "压缩", "分辨率"],
    "duck-zip": ["zip", "compress", "压缩", "打包"],
    "duck-unzip": ["zip", "extract", "解压"],
    "duck-port-scan": ["port", "scan", "network", "端口", "占用", "扫描"],
    "duck-netscan": ["scan", "network", "port", "扫描", "网络", "端口"],
    "duck-copy": ["clipboard", "copy", "复制"],
    "duck-paste": ["clipboard", "paste", "粘贴"],
    "duck-chdir": ["navigate", "directory", "目录", "跳转", "选择"],
    "duck-fav": ["favorite", "bookmark", "收藏", "跳转"],
    "duck-open": ["open", "launch", "打开"],
    "duck-download": ["download", "下载"],
    "duck-wget": ["download", "下载"],
    "duck-to-utf8": ["encoding", "utf8", "编码", "转码"],
    "duck-slug": ["slug", "pinyin", "filename", "text", "重命名", "拼音", "文本"],
    "duck-rename": ["rename", "重命名"],
    "duck-fix-portrait": ["photo", "image", "rotate", "图片", "照片", "旋转"],
    "duck-count-lines": ["lines", "count", "代码行", "统计"],
    "duck-git": ["git", "版本", "提交"],
    "duck-llm-benchmark": ["llm", "model", "benchmark", "模型", "评测"],
    "duck-llm-chatbench": ["llm", "model", "chat", "模型", "评测"],
}

# 按源码分类目录补充关键词 (category 来自脚本所在的相对目录)
CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "fs": ["file", "filesystem", "文件", "磁盘"],
    "text": ["text", "文本"],
    "network": ["network", "网络"],
    "os": ["system", "系统"],
    "code": ["code", "代码"],
    "datetime": ["time", "date", "时间", "日期"],
    "shell": ["shell", "终端", "命令行"],
    "encode": ["encode", "编码"],
    "document": ["document", "文档"],
    "linux": ["linux", "系统"],
    "database": ["database", "数据库"],
    "editor": ["editor", "编辑器"],
    "build-tools": ["build", "构建"],
    "math-tools": ["math", "数学"],
    "image": ["image", "图片"],
    "video": ["video", "视频"],
    "git": ["git", "版本控制"],
}
