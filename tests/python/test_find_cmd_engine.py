# -*- coding: utf-8 -*-
"""duck-find-cmd 匹配引擎与索引构建逻辑的单元测试 (仅依赖标准库)。"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from typing import List, Optional
from unittest.mock import patch

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.find_cmd.catalog import CommandRecord, build_keywords, clean_desc
from duck_utils.find_cmd.engine import _pinyin, search, tokenize_query
from duck_utils.find_cmd.synonyms import (
    SYNONYM_ENV_VAR,
    SYNONYM_FILENAME,
    build_synonym_map,
    get_synonyms,
    get_synonyms_path,
    load_synonym_groups,
)


def make_record(name: str, keywords: Optional[List[str]] = None,
                category_keywords: Optional[List[str]] = None,
                desc: str = "") -> CommandRecord:
    """构造测试用命令记录。"""
    return CommandRecord(
        name=name,
        desc=desc,
        keywords=list(keywords or []),
        category="fs",
        path="",
        category_keywords=list(category_keywords or []),
    )


COMMANDS = [
    make_record("clean-my-mac",
                ["clean", "disk", "cache", "清理", "磁盘"],
                ["file", "磁盘"],
                "相关关键词: clean, disk"),
    make_record("duck-du",
                ["disk", "usage", "磁盘", "占用"],
                ["file", "磁盘"],
                "统计目录磁盘占用"),
    make_record("duck-disk-health",
                ["disk", "smart", "磁盘", "健康"],
                ["system"],
                "磁盘健康检查"),
    make_record("duck-rm-dup",
                ["duplicate", "dup", "重复", "去重"],
                ["file", "磁盘"]),
    make_record("duck-rm",
                ["delete", "remove", "删除"],
                ["file", "磁盘"]),
    make_record("duck-json-to-csv",
                ["json", "csv", "转换"],
                ["文档"],
                "将 JSONL 文件转换为 CSV 文件"),
    make_record("duck-csv-to-json",
                ["csv", "json", "转换"],
                ["文档"],
                "将 CSV 转换为 JSON"),
    make_record("duck-json",
                ["json", "格式化"],
                ["文档"],
                "JSON 处理工具"),
]


class EngineTest(unittest.TestCase):

    def test_tokenize_removes_stopwords(self) -> None:
        self.assertEqual(["clean", "disk"], tokenize_query("clean my disk"))

    def test_tokenize_chinese_and_pinyin(self) -> None:
        tokens = tokenize_query("清理磁盘")
        self.assertIn("清理", tokens)
        self.assertIn("磁盘", tokens)
        if _pinyin("清理"):
            self.assertIn("qing", tokens)

    def test_english_query_ranks_clean_first(self) -> None:
        results = search("clean my disk", COMMANDS)
        self.assertTrue(results)
        self.assertEqual("clean-my-mac", results[0].name)
        self.assertIn("duck-du", [item.name for item in results])

    def test_chinese_query_ranks_clean_first(self) -> None:
        results = search("清理磁盘", COMMANDS)
        self.assertTrue(results)
        self.assertEqual("clean-my-mac", results[0].name)

    @unittest.skipUnless(_pinyin("清理"), "pypinyin 不可用")
    def test_pinyin_query_ranks_clean_first(self) -> None:
        results = search("qing li ci pan", COMMANDS)
        self.assertTrue(results)
        self.assertEqual("clean-my-mac", results[0].name)

    def test_json_csv_query_prefers_full_conversion_command(self) -> None:
        results = search("json 转 csv", COMMANDS)
        self.assertTrue(results)
        names = [item.name for item in results]
        self.assertLess(names.index("duck-json-to-csv"), names.index("duck-json"))

    def test_exact_full_name_matches(self) -> None:
        results = search("duck-json", COMMANDS)
        self.assertTrue(results)
        self.assertEqual("duck-json", results[0].name)

    def test_limit(self) -> None:
        self.assertEqual(2, len(search("disk", COMMANDS, limit=2)))

    def test_no_match(self) -> None:
        self.assertEqual([], search("qqqzzz nonsense", COMMANDS))

    def test_empty_query(self) -> None:
        self.assertEqual([], search("   ", COMMANDS))


class SynonymTest(unittest.TestCase):

    def test_synonym_map_is_bidirectional(self) -> None:
        self.assertIn("remove", get_synonyms("delete"))
        self.assertIn("delete", get_synonyms("remove"))
        self.assertIn("delete", get_synonyms("删除"))
        self.assertIn("硬盘", get_synonyms("disk"))
        self.assertEqual(set(), get_synonyms("qqqzzz"))

    def test_synonym_map_supports_custom_groups(self) -> None:
        mapping = build_synonym_map([["alpha", "beta"]])
        self.assertEqual({"beta"}, mapping["alpha"])
        self.assertEqual({"alpha"}, mapping["beta"])

    def test_english_plural_normalization(self) -> None:
        self.assertIn("duplicate", get_synonyms("duplicates"))
        self.assertEqual(set(), get_synonyms("status"))

    def test_english_synonym_query(self) -> None:
        results = search("delete duplicates", COMMANDS)
        self.assertTrue(results)
        self.assertEqual("duck-rm-dup", results[0].name)
        self.assertTrue(any("同义词" in item.reason for item in results))

    def test_chinese_synonym_query(self) -> None:
        results = search("移除 副本", COMMANDS)
        self.assertTrue(results)
        self.assertEqual("duck-rm-dup", results[0].name)

    def test_drive_is_synonym_of_disk(self) -> None:
        results = search("hard drive usage", COMMANDS)
        self.assertTrue(results)
        self.assertEqual("duck-du", results[0].name)

    def test_synonym_score_is_below_direct_match(self) -> None:
        record = [make_record("duck-rm", ["删除"])]
        direct = search("删除", record, threshold=1)
        indirect = search("移除", record, threshold=1)
        self.assertTrue(direct and indirect)
        self.assertGreater(direct[0].score, indirect[0].score)

    def test_synonym_does_not_match_unrelated_word(self) -> None:
        self.assertEqual([], search("banana", COMMANDS))


class SynonymConfigTest(unittest.TestCase):

    def test_default_config_file_is_loaded(self) -> None:
        path = get_synonyms_path()
        self.assertEqual(SYNONYM_FILENAME, os.path.basename(path))
        self.assertTrue(os.path.isfile(path), path)
        groups = load_synonym_groups()
        self.assertTrue(groups)
        self.assertTrue(any("disk" in group and "硬盘" in group for group in groups))
        self.assertIn("硬盘", get_synonyms("disk"))

    def test_load_custom_groups_from_jsonl_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "my-synonyms.jsonl")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write('["alpha","beta"]\n["gamma","delta"]\n')
            groups = load_synonym_groups(path)
        self.assertEqual([["alpha", "beta"], ["gamma", "delta"]], groups)

    def test_jsonl_ignores_blank_lines_and_keeps_valid_ones(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "blank.jsonl")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write('\n["alpha","beta"]\n\n["gamma","delta"]\n')
            groups = load_synonym_groups(path)
        self.assertEqual([["alpha", "beta"], ["gamma", "delta"]], groups)

    def test_bad_jsonl_lines_are_skipped_with_warning(self) -> None:
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(err):
            path = os.path.join(tmp, "mixed.jsonl")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write('{ not json\n["alpha","beta"]\n{"groups":[]}\n')
            groups = load_synonym_groups(path)
        self.assertEqual([["alpha", "beta"]], groups)
        self.assertIn("第 1 行无法解析", err.getvalue())
        self.assertIn("第 3 行不是数组", err.getvalue())

    def test_load_skips_empty_and_non_string_words(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "words.jsonl")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write(json.dumps(["  alpha  ", "", 3, "beta"]) + "\n[]\n")
            groups = load_synonym_groups(path)
        self.assertEqual([["  alpha  ", "beta"]], groups)

    def test_missing_file_returns_empty(self) -> None:
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(err):
            groups = load_synonym_groups(os.path.join(tmp, "missing.jsonl"))
        self.assertEqual([], groups)
        self.assertIn("按空词表处理", err.getvalue())

    def test_env_override_path(self) -> None:
        custom = "~/custom-synonyms.jsonl"
        with patch.dict(os.environ, {SYNONYM_ENV_VAR: custom}):
            path = get_synonyms_path()
        self.assertEqual(os.path.abspath(os.path.expanduser(custom)), path)

    def test_env_override_affects_default_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "custom.jsonl")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write('["foo","bar"]\n')
            with patch.dict(os.environ, {SYNONYM_ENV_VAR: path}):
                groups = load_synonym_groups()
        self.assertEqual([["foo", "bar"]], groups)


class CatalogHelperTest(unittest.TestCase):

    def test_clean_desc_skips_usage_and_metadata(self) -> None:
        text = "usage: duck-x [-h]\n@Author: xupingmao\n@Description: 磁盘清理工具\n"
        self.assertEqual("磁盘清理工具", clean_desc(text))

    def test_build_keywords_separates_explicit_and_category(self) -> None:
        doc = "说明\n@keyword junk 缓存\n"
        explicit, category = build_keywords("clean-my-mac", doc, "fs")
        self.assertIn("junk", explicit)
        self.assertIn("缓存", explicit)
        self.assertIn("clean", explicit)
        self.assertIn("磁盘", category)
        self.assertIn("文件", category)
        self.assertNotIn("文件", explicit)

    def test_build_keywords_reads_synonym_declaration(self) -> None:
        doc = "说明\n@synonym hard drive 存储空间\n"
        explicit, category = build_keywords("duck-du", doc, "fs")
        self.assertIn("hard", explicit)
        self.assertIn("drive", explicit)
        self.assertIn("存储空间", explicit)
        self.assertNotIn("hard", category)


if __name__ == "__main__":
    unittest.main()
