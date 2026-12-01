import unittest
from types import SimpleNamespace as N

from agent_rocko import model_request_context as C
from agent_rocko import model_thinking as T


def _ex(p, v, f):
    return N(route=N(provider_id=p, privacy=v), thinking_forms=f)


class TightRoom(unittest.TestCase):
    def test_counted_overhead(self):
        self.assertTrue(hasattr(C, 'counted_overhead_tokens'))
        for n, w in ((4096, 64), (8192, 64), (8193, 512), (None, 512), (True, 512)):
            self.assertEqual(C.counted_overhead_tokens(n), w)

    def test_sendable_effort(self):
        self.assertTrue(hasattr(T, 'sendable_effort'))
        lo = _ex('lmstudio', 'local_only', {'low': 'effort_low'})
        self.assertEqual(T.sendable_effort(lo, 'none'), 'low')
        self.assertEqual(T.sendable_effort(_ex('lmstudio', 'local_only', {'none': 'template_off'}), 'none'), 'none')
        self.assertEqual(T.sendable_effort(_ex('lmstudio', 'local_only', None), 'none'), 'none')
        self.assertEqual(T.sendable_effort(_ex('deepseek', 'remote_allowed', None), 'none'), 'none')
        self.assertIsNone(T.sendable_effort(lo, None))
