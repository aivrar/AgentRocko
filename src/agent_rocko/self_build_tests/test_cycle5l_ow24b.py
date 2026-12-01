import inspect
import unittest

from agent_rocko import model_call_watch as w
from agent_rocko.model_provider import OpenAICompatibleModelAdapter


class Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


class Ow24b(unittest.TestCase):
    def setUp(self):
        self.saved = w._log
        self.log = Log()
        w.use_log(self.log)

    def tearDown(self):
        w.use_log(self.saved)

    def details(self, **kw):
        try:
            w.record_call(w.CallWatch(w.HOSTED_LIMITS), provider_id="colab", request_id="r1", model="m", **kw)
        except TypeError as error:
            self.fail(str(error))
        rows = [r for r in self.log.rows if r["event_type"] == "model_call.watched"]
        self.assertEqual(len(rows), 1)
        return rows[0]["details"]

    def test_room_left(self):
        d = self.details(prompt_tokens=700, context_tokens=1000)
        self.assertEqual((d["prompt_tokens"], d["room_left"]), (700, 300))

    def test_count_without_context(self):
        d = self.details(prompt_tokens=700, context_tokens=None)
        self.assertEqual(d["prompt_tokens"], 700)
        self.assertNotIn("room_left", d)

    def test_no_count(self):
        d = self.details(prompt_tokens=None, context_tokens=1000)
        self.assertNotIn("prompt_tokens", d)
        self.assertNotIn("room_left", d)

    def test_http_route_passes_both(self):
        src = inspect.getsource(OpenAICompatibleModelAdapter)
        start = src.find("record_call(watch")
        self.assertGreaterEqual(start, 0)
        call = src[start:src.find("record_shadow", start)]
        self.assertIn("prompt_tokens=", call)
        self.assertIn("context_tokens=self.context_tokens", call)
