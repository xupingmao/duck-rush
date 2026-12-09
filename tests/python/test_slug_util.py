# -*- coding: utf-8 -*-
"""slug_util 单元测试(仅依赖 pypinyin 与标准库)。"""
import os
import sys
import unittest

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils import slug_util


class SlugUtilTest(unittest.TestCase):

    def test_special_symbols_to_underscore(self):
        self.assertEqual(slug_util.slugify_basename("hello world!!.txt"),
                         "hello_world.txt")
        self.assertEqual(slug_util.slugify_basename("  a---b  .jpg"),
                         "a_b.jpg")

    def test_chinese_to_pinyin(self):
        self.assertEqual(slug_util.slugify_basename("中文文件名.txt"),
                         "zhongwenwenjianming.txt")
        self.assertEqual(slug_util.slugify_basename("café 照片.jpg"),
                         "cafe_zhaopian.jpg")

    def test_pinyin_separator(self):
        opts = slug_util.SlugOptions(pinyin_sep="_")
        self.assertEqual(slug_util.slugify_basename("中文.txt", opts),
                         "zhong_wen.txt")

    def test_keep_case(self):
        opts = slug_util.SlugOptions(keep_case=True)
        self.assertEqual(slug_util.slugify_basename("Hello 中文.TXT", opts),
                         "Hello_zhongwen.TXT")

    def test_extension_kept(self):
        self.assertEqual(slug_util.slugify_basename("中文.tar.gz"),
                         "zhongwen_tar.gz")

    def test_empty_slug(self):
        self.assertEqual(slug_util.slugify_basename("!!!.txt"), "")

    def test_already_slug(self):
        self.assertEqual(slug_util.slugify_basename("already_slug.txt"),
                         "already_slug.txt")

    def test_slugify_text_does_not_split_extension(self):
        self.assertEqual(slug_util.slugify_text("中文 标题!!.txt"),
                         "zhongwen_biaoti_txt")
        self.assertEqual(slug_util.slugify_text("hello world!!"),
                         "hello_world")

    def test_slugify_text_options(self):
        opts = slug_util.SlugOptions(keep_case=True, pinyin_sep="_")
        self.assertEqual(slug_util.slugify_text("Hello 世界", opts),
                         "Hello_shi_jie")

    def test_slugify_text_empty(self):
        self.assertEqual(slug_util.slugify_text("!!!"), "")

    def test_needs_truncation(self):
        self.assertTrue(slug_util.needs_truncation("a" * 256))
        self.assertFalse(slug_util.needs_truncation("a" * 255))

    def test_truncate_preserves_extension(self):
        result = slug_util.truncate_basename("a" * 300 + ".txt")
        self.assertEqual(len(result), 255)
        self.assertTrue(result.endswith(".txt"))

    def test_truncate_short_name(self):
        self.assertEqual(slug_util.truncate_basename("a.txt", 255), "a.txt")

    def test_truncate_long_extension(self):
        result = slug_util.truncate_basename("a." + "b" * 300, 10)
        self.assertEqual(len(result), 10)


if __name__ == "__main__":
    unittest.main()
