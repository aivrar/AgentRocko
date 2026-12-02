"""Regression: first-party UI must not set CSP-blocked inline style attributes."""
import re
import subprocess
import unittest
from pathlib import Path

from agent_rocko.javascript_runtime import javascript_test_command

PACKAGE = Path(__file__).resolve().parents[1]
UI = PACKAGE / "ui"
SERVED_UI = PACKAGE / "served_ui.py"
INLINE_STYLE_ATTR = re.compile(r"setAttribute\s*\(\s*['\"`]style['\"`]")


def _rule_body(css, selector):
    start = css.find(selector + " {")
    if start < 0:
        return None
    end = css.find("}", start)
    return None if end < 0 else css[start:end]


def _declarations(body):
    decls = {}
    brace = body.find("{")
    text = body[brace + 1:] if brace >= 0 else body
    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue
        name, _, value = part.partition(":")
        if _:
            decls[name.strip()] = value.strip()
    return decls


class B8UiCspNoInlineStyleAttrTests(unittest.TestCase):
    def test_no_inline_style_setattribute_in_ui_js(self):
        hits = []
        js_files = sorted(UI.glob("*.js"))
        self.assertTrue(js_files, "expected first-party UI JavaScript files")
        for path in js_files:
            text = path.read_text(encoding="utf-8")
            for match in INLINE_STYLE_ATTR.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                hits.append("%s:%s:%s" % (path.name, line, match.group(0)))
        self.assertEqual(hits, [], "inline style attributes remain: %s" % hits)

    def test_governance_choice_uses_scoped_class(self):
        source = (UI / "governance-workspaces.js").read_text(encoding="utf-8")
        self.assertRegex(
            source,
            r"const choice = button\(file\.path\);\s*choice\.classList\.add\(\"ar-choice-wrap\"\);",
        )
        self.assertNotRegex(source, r"choice\.className\s*=")
        self.assertNotRegex(source, r"choice\.setAttribute\(\s*['\"`]class['\"`]")
        self.assertNotRegex(source, r"choice\.setAttribute\(\s*['\"`]style['\"`]")

    def test_model_card_uses_scoped_class(self):
        source = (UI / "model-workspaces.js").read_text(encoding="utf-8")
        self.assertRegex(
            source,
            r'const card=el\("pre","creator-field-help".*?\);\s*card\.classList\.add\("ar-model-card-scroll"\);',
        )
        self.assertIn('el("pre","creator-field-help"', source)
        self.assertNotRegex(source, r"card\.className\s*=")
        self.assertNotRegex(source, r"card\.setAttribute\(\s*['\"`]class['\"`]")
        self.assertNotRegex(source, r"card\.setAttribute\(\s*['\"`]style['\"`]")

    def test_app_css_defines_scoped_classes(self):
        css = (UI / "app.css").read_text(encoding="utf-8")
        choice_body = _rule_body(css, ".ar-choice-wrap")
        if choice_body is None:
            self.fail(".ar-choice-wrap rule missing")
        choice = _declarations(choice_body)
        self.assertEqual(choice.get("overflow-wrap"), "anywhere")
        self.assertEqual(choice.get("white-space"), "normal")

        card_body = _rule_body(css, ".ar-model-card-scroll")
        if card_body is None:
            self.fail(".ar-model-card-scroll rule missing")
        card = _declarations(card_body)
        self.assertEqual(card.get("max-height"), "24rem")
        self.assertEqual(card.get("overflow"), "auto")
        self.assertEqual(card.get("white-space"), "pre-wrap")
        self.assertEqual(card.get("overflow-wrap"), "anywhere")

    def test_served_ui_enforces_style_src_self(self):
        source = SERVED_UI.read_text(encoding="utf-8")
        self.assertIn("style-src 'self'", source)
        self.assertNotIn("style-src 'unsafe-inline'", source)

    def test_replaced_javascript_syntax(self):
        for name in ("governance-workspaces.js", "model-workspaces.js"):
            with self.subTest(file=name):
                self._check_javascript_syntax(UI / name)

    def _check_javascript_syntax(self, js_path):
        try:
            command = javascript_test_command() + ["--check", str(js_path)]
        except (ValueError, OSError, FileNotFoundError):
            return
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (FileNotFoundError, OSError):
            return
        except subprocess.TimeoutExpired:
            self.fail("JavaScript syntax check timed out for %s" % js_path.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
