import re
import unittest
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "ui"


def rule_body(css, selector):
    start = css.find(selector + " {")
    if start < 0:
        return None
    end = css.find("}", start)
    return None if end < 0 else css[start:end]


class Cycle5kWf5(unittest.TestCase):
    def setUp(self):
        self.css = (UI / "app.css").read_text(encoding="utf-8")
        self.js = (UI / "setup-options.js").read_text(encoding="utf-8")

    def test_header_no_midword_break(self):
        body = rule_body(self.css, ".chat-markdown .chat-markdown-table th")
        if body is None:
            self.fail("th rule missing")
        self.assertIn("overflow-wrap: normal", body)
        self.assertIn("word-break: keep-all", body)

    def test_first_column_min_width(self):
        body = rule_body(self.css, ".chat-markdown .chat-markdown-table :is(th, td):first-child")
        if body is None:
            self.fail("first-column rule missing")
        self.assertIn("min-width: 8ch", body)

    def test_codex_none(self):
        match = re.search(r"const allowed = (.*?);", self.js, re.S)
        if match is None:
            self.fail("allowed expression missing")
        arrays = re.findall(r"\[([^\]]*)\]", match.group(1))
        if len(arrays) < 3:
            self.fail("expected codex, claude and fallback lists")
        codex, claude, fallback = arrays[:3]
        self.assertIn('"none"', codex)
        self.assertNotIn('"none"', claude)
        self.assertNotIn('"none"', fallback)
