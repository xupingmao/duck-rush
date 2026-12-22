# -*- coding: utf-8 -*-
"""duck_utils.syntax_util 单元测试 + duck-cat 最大行数参数测试。

直接运行:  python tests/python/test_syntax_util.py
"""

import importlib.util
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

# 优先测试本地源码(而非可能过期的 egg)
PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
HERE = os.path.join(PROJECT_ROOT, "duck_rush", "text")
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from duck_utils.syntax_util import (  # noqa: E402
    SyntaxTokenizer,
    Token,
    TOKEN_KINDS,
    detect_lang,
    tokenize,
)

DUCK_CAT = os.path.join(HERE, "duck-cat.py")


def load_duck_cat():
    """以 importlib 加载带连字符的 duck-cat 脚本模块。"""
    spec = importlib.util.spec_from_file_location("duck_cat_test", DUCK_CAT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cat_lines_capture(mod, lines, number=False, highlight=False,
                      lang="default", max_lines=0):
    """调用 duck-cat 的 cat_lines 并捕获 stdout 输出。"""
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        mod.cat_lines(list(lines), number, highlight, lang, max_lines)
    finally:
        sys.stdout = old
    return buf.getvalue()


class TestDetectLang(unittest.TestCase):

    def test_known_extensions(self):
        self.assertEqual(detect_lang("a.py"), "python")
        self.assertEqual(detect_lang("a.ts"), "typescript")
        self.assertEqual(detect_lang("a.go"), "go")
        self.assertEqual(detect_lang("a.sql"), "sql")

    def test_unknown_and_empty(self):
        self.assertEqual(detect_lang("a.unknown"), "default")
        self.assertEqual(detect_lang("noext"), "default")
        self.assertEqual(detect_lang(""), "default")


class TestTokenize(unittest.TestCase):

    def test_returns_tokens(self):
        toks = list(tokenize('def f(): pass', "python"))
        self.assertTrue(toks)
        for t in toks:
            self.assertIsInstance(t, Token)
            self.assertIn(t.kind, TOKEN_KINDS)

    def test_python_kinds(self):
        kinds = [t.kind for t in tokenize('def foo(x):  # c', "python")]
        self.assertIn("keyword", kinds)
        self.assertIn("comment", kinds)
        self.assertIn("symbol", kinds)
        self.assertIn("text", kinds)

    def test_string_and_number(self):
        kinds = [t.kind for t in tokenize('s = "hi"; n = 42', "python")]
        self.assertIn("string", kinds)
        self.assertIn("number", kinds)

    def test_symbols(self):
        kinds = [t.kind for t in tokenize("a + b * (c - 1)", "python")]
        self.assertIn("symbol", kinds)
        self.assertIn("number", kinds)

    def test_single_quoted_containing_triple(self):
        # 修复: 普通字符串内部的 """ 不应被误判为三引号边界
        toks = list(tokenize("'\"\"\"'", "python"))
        self.assertEqual([(t.kind, t.text) for t in toks], [("string", "'\"\"\"'")])

    def test_triple_inside_double_string_not_split(self):
        # 双引号字符串内部用转义包含三个双引号, 整体应是一个 string 而非被拆成三引号边界
        s = '"' + '\\"' * 3 + '"'  # 形如 "\"\""\"
        toks = list(tokenize(s, "python"))
        self.assertEqual([(t.kind, t.text) for t in toks], [("string", s)])

    def test_block_comment_spanning_lines(self):
        tk = SyntaxTokenizer("c")
        out = []
        for line in ["/* a\n", "b */ x = 1\n"]:
            out.extend((t.kind, t.text) for t in tk.tokenize(line))
        self.assertIn(("comment", "/* a\n"), out)
        self.assertIn(("comment", "b */"), out)
        self.assertIn(("number", "1"), out)

    def test_default_lang_no_keyword_or_comment(self):
        # default 规则不识别关键字/注释, 但仍切分字符串/数字/符号
        kinds = [t.kind for t in tokenize('def x = "hi" # note', "default")]
        self.assertNotIn("keyword", kinds)
        self.assertNotIn("comment", kinds)
        self.assertIn("string", kinds)
        self.assertIn("symbol", kinds)

    def test_roundtrip_python(self):
        text = 'def foo(x):\n    s = "hello"  # inline\n    return x * 2\n'
        self.assertEqual("".join(t.text for t in tokenize(text, "python")), text)

    def test_roundtrip_javascript(self):
        text = 'const x = "hi"; // c\nfunction f() { return 1; }\n'
        self.assertEqual("".join(t.text for t in tokenize(text, "javascript")), text)

    def test_roundtrip_c_block_comment(self):
        text = 'int x = 1; /* block\ncomment */ y = 2;\n'
        self.assertEqual("".join(t.text for t in tokenize(text, "c")), text)

    def test_token_kinds_complete(self):
        self.assertEqual(TOKEN_KINDS,
                         {"comment", "string", "number", "keyword", "symbol", "text"})


class TestTripleQuote(unittest.TestCase):

    def test_one_shot_spanning_text(self):
        text = '"""multi\nline\nbody""" x = 1'
        toks = list(tokenize(text, "python"))
        self.assertEqual("".join(t.text for t in toks), text)
        # 三引号内部整体为 string
        joined = "".join(t.text for t in toks if t.kind == "string")
        self.assertIn('"""multi\nline\nbody"""', joined)
        # 结束后恢复普通分词
        kinds = [t.kind for t in toks]
        self.assertIn("number", kinds)

    def test_streaming_cross_line_state(self):
        tk = SyntaxTokenizer("python")
        collected = []
        for line in ['"""multi\n', 'body\n', 'end""" x = 1\n']:
            collected.extend(tokenize_line_kind(tk, line))
        self.assertIn(("string", '"""multi\n'), collected)
        self.assertIn(("string", "body\n"), collected)
        self.assertIn(("string", 'end"""'), collected)
        # 三引号关闭后, 后续标识符/数字正常分词
        self.assertIn(("number", "1"), collected)

    def test_unterminated_triple_keeps_state(self):
        tk = SyntaxTokenizer("python")
        toks = list(tk.tokenize('"""unterminated'))
        self.assertEqual([(t.kind, t.text) for t in toks],
                         [("string", '"""unterminated')])


def tokenize_line_kind(tk, line):
    return [(t.kind, t.text) for t in tk.tokenize(line)]


class TestDuckCatMaxLines(unittest.TestCase):

    def setUp(self):
        self.m = load_duck_cat()

    def test_no_limit(self):
        out = cat_lines_capture(self.m, ["l1\n", "l2\n", "l3\n"])
        self.assertEqual(out, "l1\nl2\nl3\n")

    def test_max_lines_limits(self):
        out = cat_lines_capture(self.m, ["l1\n", "l2\n", "l3\n", "l4\n"],
                                 max_lines=2)
        self.assertEqual(out, "l1\nl2\n")

    def test_max_lines_with_number(self):
        out = cat_lines_capture(self.m, ["a\n", "b\n", "c\n"], number=True,
                                 max_lines=2)
        # 行号保留原始编号
        self.assertEqual(out, "     1\ta\n     2\tb\n")

    def test_max_lines_with_highlight(self):
        out = cat_lines_capture(self.m,
                                 ['def f():\n', '    return 1\n', 'x = 2\n'],
                                 highlight=True, lang="python", max_lines=2)
        self.assertEqual(out, "def f():\n    return 1\n")

    def test_max_lines_zero_means_unlimited(self):
        out = cat_lines_capture(self.m, ["a\n", "b\n"], max_lines=0)
        self.assertEqual(out, "a\nb\n")


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def run_cat_cli(args, env_extra=None, input_text=None):
    """以子进程方式运行 duck-cat CLI，隔离颜色相关环境变量。"""
    env = os.environ.copy()
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
    for key in ("NO_COLOR", "ANSI_COLORS_DISABLED", "FORCE_COLOR"):
        env.pop(key, None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, DUCK_CAT] + list(args),
        input=input_text if input_text is not None else "",
        capture_output=True, text=True, env=env,
    )


class TestDuckCatHighlight(unittest.TestCase):

    def setUp(self):
        self.m = load_duck_cat()

    def test_bright_palette(self):
        for kind, (color, _attrs) in self.m.TOKEN_COLORS.items():
            self.assertTrue(color.startswith("light_"), kind)
        self.assertTrue(self.m._LINE_NUMBER_COLOR.startswith("light_"))

    def test_default_highlight_with_force_color(self):
        with mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            out = cat_lines_capture(self.m, ["def f():\n", "    return 1  # c\n"],
                                    highlight=True, lang="python")
        self.assertIn("\x1b[", out)
        self.assertEqual(ANSI_RE.sub("", out), "def f():\n    return 1  # c\n")
        self.assertIn("\x1b[95m", out)  # light_magenta 关键字

    def test_no_highlight_disables_color(self):
        with mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            out = cat_lines_capture(self.m, ["def f():\n"], highlight=False,
                                    lang="python")
        self.assertEqual(out, "def f():\n")

    def test_no_color_env_disables_color(self):
        with mock.patch.dict(os.environ, {"FORCE_COLOR": "1", "NO_COLOR": "1"}):
            out = cat_lines_capture(self.m, ["def f():\n"], highlight=True,
                                    lang="python")
        self.assertEqual(out, "def f():\n")

    def test_pipe_output_stays_plain(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in ("FORCE_COLOR", "NO_COLOR", "ANSI_COLORS_DISABLED"):
                os.environ.pop(key, None)
            out = cat_lines_capture(self.m, ["x = 1\n"], highlight=True,
                                    lang="python")
        self.assertEqual(out, "x = 1\n")

    def test_cli_default_highlight_on_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "demo.py")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("def f():\n    return 1\n")
            res = run_cat_cli([path], {"FORCE_COLOR": "1"})
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("\x1b[", res.stdout)
            self.assertEqual(ANSI_RE.sub("", res.stdout),
                             "def f():\n    return 1\n")
            res_plain = run_cat_cli([path, "--no-highlight"], {"FORCE_COLOR": "1"})
            self.assertEqual(res_plain.returncode, 0, res_plain.stderr)
            self.assertEqual(res_plain.stdout, "def f():\n    return 1\n")
            res_legacy = run_cat_cli([path, "-H"], {"FORCE_COLOR": "1"})
            self.assertEqual(res_legacy.returncode, 0, res_legacy.stderr)
            self.assertEqual(res_legacy.stdout, res.stdout)

    def test_cli_default_highlight_on_stdin(self):
        res = run_cat_cli(["--lang", "python"], {"FORCE_COLOR": "1"},
                          input_text="x = 1\n")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("\x1b[", res.stdout)
        self.assertEqual(ANSI_RE.sub("", res.stdout), "x = 1\n")
        res_no = run_cat_cli(["--no-highlight"], {"FORCE_COLOR": "1"},
                             input_text="x = 1\n")
        self.assertEqual(res_no.stdout, "x = 1\n")

    def test_cli_number_and_max_lines_with_color(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "demo.py")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("a = 1\nb = 2\nc = 3\n")
            res = run_cat_cli(["-n", "-L", "2", path], {"FORCE_COLOR": "1"})
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("\x1b[", res.stdout)
            self.assertEqual(ANSI_RE.sub("", res.stdout),
                             "     1\ta = 1\n     2\tb = 2\n")

    def test_cli_pipe_without_force_color_plain(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "demo.py")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("def f():\n    return 1\n")
            res = run_cat_cli([path])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout, "def f():\n    return 1\n")

    def test_cli_help_no_side_effects(self):
        res = run_cat_cli(["-h"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--no-highlight", res.stdout)
        self.assertIn("默认", res.stdout)
        self.assertEqual(run_cat_cli(["--help"]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
