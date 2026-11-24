import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_rocko import model_route_cooling as cooling


class CoolingSavedExpiryTest(unittest.TestCase):
    def test_read_drops_expired_marks_but_keeps_live_marks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cooling.json'
            path.write_text(json.dumps({
                'expired': {'state': 'out', 'reason': 'account', 'until': 99, 'seen_at': 1},
                'at_boundary': {'state': 'out', 'reason': 'account', 'until': 100, 'seen_at': 1},
                'live': {'state': 'out', 'reason': 'account', 'until': 110, 'seen_at': 1},
            }), encoding='utf-8')
            with patch.object(cooling, '_path', None), patch.object(cooling, '_rows', {}), \
                    patch.object(cooling, '_last_failure', {}), patch.object(cooling.time, 'time', return_value=100):
                cooling.use_path(path)
                self.assertEqual(set(cooling._rows), {'live'})
                self.assertEqual(cooling.left('expired'), 0.0)
                self.assertIsNone(cooling.out_note('expired'))
                self.assertEqual(cooling.left('at_boundary'), 0.0)
                self.assertEqual(cooling.left('live'), 10)
                self.assertIsNotNone(cooling.out_note('live'))
