import unittest
from types import SimpleNamespace
import agent_rocko.model_thinking as mt
T = mt.STANDARD_TAGS


class Strip(unittest.TestCase):
    def test_stray_close(self):
        s = "abc\n</think>\nanswer"
        self.assertEqual(mt.strip_thinking(s, T), ("answer", len(s) - 6, False))
        s = "abc</think> answer"  # SE1: a closing tag inside a line is a mention, never a preamble's end.
        self.assertEqual(mt.strip_thinking(s, T), (s, 0, False))

    def test_leading_block(self):
        self.assertEqual(mt.strip_thinking("<think>x</think>y", T), ("y", 16, False))

    def test_unchanged(self):
        self.assertEqual(mt.strip_thinking("<think>x", T), ("<think>x", 0, True))
        for s in ("plain", "a<think>b</think>c"):
            self.assertEqual(mt.strip_thinking(s, T), (s, 0, False))
        self.assertEqual(mt.strip_thinking("abc</think>x", None), ("abc</think>x", 0, False))

    def test_probe_seen_chars(self):
        self.assertEqual(mt.probe_reply("abc\n</think>\nanswer", [], None).seen_chars, 4)


class Adapter(unittest.TestCase):
    def ad(self, privacy="local_only"):
        from agent_rocko.model_provider import OpenAICompatibleModelAdapter as A
        a = object.__new__(A)
        a.route = SimpleNamespace(privacy=privacy, provider_id="t", endpoint="http://127.0.0.1:9", model="m")
        return a

    def test_local_stray(self):
        self.assertEqual(self.ad()._strip_thinking_text({"content": "abc\n</think>\nanswer"})["content"], "answer")
        r = {"content": "abc</think>answer"}  # SE1: a mid-line mention is left as it came.
        self.assertEqual(self.ad()._strip_thinking_text(r), r)

    def test_unchanged(self):
        for a, r in ((self.ad("remote_allowed"), {"content": "abc</think>answer"}),
                     (self.ad(), {"content": "abc</think>answer", "reasoning": "r"}),
                     (self.ad(), {"content": "<think>x</think>y"})):
            self.assertEqual(a._strip_thinking_text(r), r)

    def test_learned_unclosed_tool_calls(self):
        a = self.ad()
        a.text_thinking_tags = T
        r = {"content": "<think>x", "tool_calls": [{"id": "1"}]}
        self.assertEqual(a._strip_thinking_text(r), r)
