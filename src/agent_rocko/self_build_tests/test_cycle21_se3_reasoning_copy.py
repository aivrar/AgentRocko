import unittest
from pathlib import Path
from agent_rocko.endpoint_configuration import normalize_endpoint_configurations as N

JS = Path(__file__).resolve().parents[1] / "ui" / "endpoint-settings.js"


def cfg(provider, endpoint, privacy, effort):
    return N([dict(route_ref="endpoint:t", provider_id=provider, endpoint=endpoint, model="m",
                   privacy=privacy, context_tokens=4096, reasoning_effort=effort)])[0]


class SE3ReasoningCopy(unittest.TestCase):
    def test_generic_accepts_low(self):
        self.assertEqual(cfg("custom", "https://g.example.com/v1", "remote_allowed", "low")["reasoning_effort"], "low")

    def test_generic_rejects_bogus(self):
        with self.assertRaises(ValueError) as c:
            cfg("custom", "https://g.example.com/v1", "remote_allowed", "bogus")
        self.assertIn("reasoning_effort", str(c.exception))
        self.assertNotIn("DeepSeek", str(c.exception))

    def test_deepseek_official_bogus(self):
        with self.assertRaises(ValueError) as c:
            cfg("deepseek", "https://api.deepseek.com", "remote_allowed", "bogus")
        self.assertIn("must be none, low, high or max", str(c.exception))
        self.assertNotIn("official", str(c.exception))

    def test_deepseek_unofficial(self):
        with self.assertRaises(ValueError) as c:
            cfg("deepseek", "https://other.example.com", "remote_allowed", "low")
        self.assertIn("official API", str(c.exception))

    def test_lmstudio_local(self):
        with self.assertRaises(ValueError) as c:
            cfg("lmstudio", "http://127.0.0.1:1234/v1", "local_only", "low")
        self.assertIn("local routes", str(c.exception))

    def test_ui_copy(self):
        s = JS.read_text(encoding="utf-8")
        self.assertNotIn('provider.value !== "deepseek") reasoning.value = ""', s)
        self.assertIn('["agent-rocko-local", "lmstudio"].includes(provider.value)) reasoning.value = ""', s)
        self.assertNotIn('"DeepSeek reasoning"', s)
        self.assertIn('"Reasoning effort"', s)
        self.assertIn("tool continuity is not qualified", s)
        self.assertIn("Provider default preserves existing behavior", s)
