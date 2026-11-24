import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_rocko import model_route_cooling as cooling


class CoolingCeilingTest(unittest.TestCase):
    def test_learned_ceilings_are_independent_per_login(self):
        with patch.dict(cooling._ceilings, {}, clear=True):
            self.assertIsNone(cooling.ceiling('login-a'))
            self.assertIsNone(cooling.ceiling('login-b'))
            cooling.learn_ceiling('login-a', 1234)
            self.assertEqual(cooling.ceiling('login-a'), 1234)
            cooling.learn_ceiling('login-b', 5678)
            self.assertEqual(cooling.ceiling('login-a'), 1234)
            self.assertEqual(cooling.ceiling('login-a'), 1234)
            self.assertEqual(cooling.ceiling('login-b'), 5678)
            cooling.learn_ceiling('login-a', 900)
            self.assertEqual(cooling.ceiling('login-a'), 900)
            self.assertEqual(cooling.ceiling('login-b'), 5678)
            cooling.learn_ceiling('login-b', 4000)
            self.assertEqual(cooling.ceiling('login-b'), 4000)
            self.assertEqual(cooling.ceiling('login-a'), 900)
            self.assertIsNone(cooling.ceiling('login-c'))

    def test_ceiling_is_not_saved_with_cooling_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cooling.json'
            with patch.object(cooling, '_path', None), \
                 patch.dict(cooling._rows, {}, clear=True), \
                 patch.dict(cooling._last_failure, {}, clear=True), \
                 patch.dict(cooling._ceilings, {}, clear=True):
                cooling.use_path(path)
                cooling.learn_ceiling('login-a', 1234)
                self.assertEqual(cooling.ceiling('login-a'), 1234)
                self.assertFalse(path.exists())
                cooling._save()
                self.assertTrue(path.exists())
                cooling._ceilings.clear()
                cooling.use_path(path)
                self.assertIsNone(cooling.ceiling('login-a'))


if __name__ == '__main__':
    unittest.main()
