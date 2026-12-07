# -*- coding: utf-8 -*-
"""duck-find-cmd 的命令索引: 发现命令, 合并简介/docstring/别名并持久化。

索引保存在 ~/.duck-rush/data/duck-find-cmd/catalog.json, 不污染仓库。
简介来源优先级: 安装时生成的 command_desc.jsonl -> 源文件 docstring -> 空串。
两者都经常只有 `usage: xxx [-h]` 这类文本, 所以还会叠加手工别名与 `@keyword` 声明。
"""
import ast
import json
import os
import re
import tempfile
import warnings
from typing import Dict, List, NamedTuple, Set, Tuple

from duck_utils.find_cmd.keywords import CATEGORY_KEYWORDS, COMMAND_KEYWORDS
from duck_utils.duck_meta import InstallMeta
from duck_utils.os_util import get_command_data_dir

INDEX_VERSION = 3
INDEX_FILENAME = "catalog.json"
SELF_NAME = "duck-find-cmd"
COMMAND_EXT_SET = {".py", ".sh", ".bat", ".cmd"}
SKIP_DIRS = {"web-tools", "gui-tools", "lib", "data", "local", "__pycache__"}
_USAGE_RE = re.compile(r"^\s*usage\s*:", re.I)
_META_RE = re.compile(
    r"^@?(author|email|date|since|filename|lasteditors|lastedittime|filepath)\b", re.I)
_DESC_RE = re.compile(r"^@description\s*:\s*(.+)$", re.I)
_KEYWORD_RE = re.compile(r"^\s*@keyword\s+(.+)$", re.I)
_SYNONYM_RE = re.compile(r"^\s*@synonym\s+(.+)$", re.I)


class CommandRecord(NamedTuple):
    """索引中的一条命令记录。category_keywords 权重低于 keywords。"""

    name: str
    desc: str
    keywords: List[str]
    category: str
    path: str
    category_keywords: List[str]

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "desc": self.desc,
            "keywords": list(self.keywords),
            "category": self.category,
            "path": self.path,
            "category_keywords": list(self.category_keywords),
        }

    @classmethod
    def from_dict(cls, obj: dict) -> "CommandRecord":
        keywords = obj.get("keywords") or []
        category_keywords = obj.get("category_keywords") or []
        return cls(
            name=str(obj.get("name", "")),
            desc=str(obj.get("desc", "")),
            keywords=[str(k) for k in keywords],
            category=str(obj.get("category", "")),
            path=str(obj.get("path", "")),
            category_keywords=[str(k) for k in category_keywords],
        )


def get_repo_root() -> str:
    """定位仓库根目录: 优先读安装元数据, 否则从本文件向上找 duck_rush/。"""
    meta = InstallMeta.load()
    if meta.src_dir and os.path.isdir(meta.src_dir):
        return os.path.dirname(os.path.abspath(meta.src_dir))
    cur = os.path.dirname(os.path.abspath(__file__))
    for _ in range(6):
        if os.path.isdir(os.path.join(cur, "duck_rush")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_index_path() -> str:
    """返回索引文件路径 ~/.duck-rush/data/duck-find-cmd/catalog.json。"""
    return os.path.join(get_command_data_dir("duck-find-cmd"), INDEX_FILENAME)


def _discover_from_root(src_root: str, is_main: bool, seen: Set[str],
                        out: List[Tuple[str, str, str, str]]) -> None:
    """扫描一个源码根目录, 追加 (name, fpath, ext, category) 到 out。"""
    if not os.path.isdir(src_root):
        return
    for root, dirs, files in os.walk(src_root):
        if is_main:
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fname in files:
            if fname == "duck.py" or fname.startswith("__") or fname.startswith("test_"):
                continue
            name, ext = os.path.splitext(fname)
            ext = ext.lower()
            if ext not in COMMAND_EXT_SET or fname.endswith("_util.py"):
                continue
            if name == SELF_NAME or name in seen:
                continue
            rel = os.path.relpath(root, src_root)
            category = "root" if rel == "." else rel.replace("\\", "/")
            out.append((name, os.path.abspath(os.path.join(root, fname)), ext, category))
            seen.add(name)


def discover_commands() -> List[Tuple[str, str, str, str]]:
    """发现全部 duck 命令, 含外部源码目录与 `duck add` 登记的单脚本。"""
    meta = InstallMeta.load()
    main_src = meta.src_dir if meta.src_dir and os.path.isdir(meta.src_dir) else \
        os.path.join(get_repo_root(), "duck_rush")
    out: List[Tuple[str, str, str, str]] = []
    seen: Set[str] = set()
    _discover_from_root(main_src, True, seen, out)
    for src_root in meta.get_external_src_dirs():
        _discover_from_root(src_root, False, seen, out)
    for fpath in meta.get_external_tools():
        name, ext = os.path.splitext(os.path.basename(fpath))
        ext = ext.lower()
        if ext not in COMMAND_EXT_SET or name == SELF_NAME or name in seen:
            continue
        out.append((name, os.path.abspath(fpath), ext, "external"))
        seen.add(name)
    out.sort(key=lambda item: item[0].lower())
    return out


def load_desc_cache() -> Dict[str, str]:
    """读取 data/install/command_desc.jsonl (安装时生成的简介缓存)。"""
    cache: Dict[str, str] = {}
    path = os.path.join(get_repo_root(), "data", "install", "command_desc.jsonl")
    if not os.path.isfile(path):
        return cache
    try:
        with open(path, "r", encoding="utf-8") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                name = obj.get("name")
                if name:
                    cache[str(name)] = str(obj.get("desc", ""))
    except (OSError, ValueError):
        return {}
    return cache


def clean_desc(text: str) -> str:
    """取第一段有语义的文本, 跳过 usage / @Author 等无信息量的行。"""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if _USAGE_RE.match(line) or _META_RE.match(line):
            continue
        match = _DESC_RE.match(line)
        if match:
            return match.group(1).strip()[:200]
        return line[:200]
    return ""


def extract_doc_text(fpath: str, ext: str) -> str:
    """用 ast 读取 .py 的模块 docstring; 不执行命令, 无副作用。"""
    if ext != ".py" or not os.path.isfile(fpath):
        return ""
    try:
        with open(fpath, "r", encoding="utf-8", errors="replace") as fp:
            source = fp.read()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            doc = ast.get_docstring(ast.parse(source))
    except (OSError, SyntaxError, ValueError):
        return ""
    return (doc or "").strip()


def _unique_keywords(raw: List[str]) -> List[str]:
    """去重并忽略大小写差异, 保留原有书写形式。"""
    result: List[str] = []
    seen: Set[str] = set()
    for kw in raw:
        kw = kw.strip()
        key = kw.lower()
        if key and key not in seen:
            seen.add(key)
            result.append(kw)
    return result


def build_keywords(name: str, doc: str, category: str) -> Tuple[List[str], List[str]]:
    """返回 (命令专属别名, 分类别名); 后者在打分时权重更低。"""
    explicit: List[str] = list(COMMAND_KEYWORDS.get(name, []))
    for line in doc.splitlines():
        for pattern in (_KEYWORD_RE, _SYNONYM_RE):
            match = pattern.match(line)
            if match:
                explicit.extend(re.findall(r"[^\s,，;；]+", match.group(1)))
    category_kws = _unique_keywords(list(CATEGORY_KEYWORDS.get(category, [])))
    return _unique_keywords(explicit), category_kws


def _save_index(index: dict) -> None:
    """原子写索引, 避免半写文件导致下次加载失败。"""
    index_dir = os.path.dirname(get_index_path())
    os.makedirs(index_dir, exist_ok=True)
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=index_dir,
                prefix=".catalog-", suffix=".tmp", delete=False) as fp:
            tmp_path = fp.name
            json.dump(index, fp, ensure_ascii=False, indent=2)
        os.replace(tmp_path, get_index_path())
    except OSError:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


def build_index() -> dict:
    """重新扫描全部命令并写入索引, 返回索引对象。"""
    desc_cache = load_desc_cache()
    records: List[dict] = []
    for name, fpath, ext, category in discover_commands():
        desc = clean_desc(desc_cache.get(name, ""))
        doc = extract_doc_text(fpath, ext)
        if not desc:
            desc = clean_desc(doc)
        keywords, category_keywords = build_keywords(name, doc, category)
        if not desc and keywords:
            # 老脚本可能既无 docstring 也无有效简介, 用别名兜底便于阅读输出
            desc = "相关关键词: " + ", ".join(keywords[:6])
        record = CommandRecord(
            name=name,
            desc=desc,
            keywords=keywords,
            category=category,
            path=fpath,
            category_keywords=category_keywords,
        )
        records.append(record.to_dict())
    index = {"version": INDEX_VERSION, "commands": records}
    _save_index(index)
    return index


def load_index(refresh: bool = False) -> dict:
    """读取索引; 不存在、损坏或 refresh=True 时重建。"""
    path = get_index_path()
    if not refresh and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fp:
                obj = json.load(fp)
            if isinstance(obj, dict) and obj.get("version") == INDEX_VERSION \
                    and isinstance(obj.get("commands"), list):
                return obj
        except (OSError, ValueError):
            pass
    return build_index()
