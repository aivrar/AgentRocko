"""Wave 19.5 Area 4a optional numpy/scipy echo-comb tests (kept out of stdlib-only self_build_tests)."""

from __future__ import annotations

import importlib.util
import time
import unittest

_HAS_NUMPY = importlib.util.find_spec("numpy") is not None
_HAS_SOUNDFILE = importlib.util.find_spec("soundfile") is not None
_HAS_SCIPY = _HAS_NUMPY and _HAS_SOUNDFILE and importlib.util.find_spec("scipy") is not None


@unittest.skipUnless(_HAS_SCIPY, "numpy, scipy, and soundfile are required for the lfilter reference")
class Area4aEchoCombTests(unittest.TestCase):
    def _reference(self, signal, delay, feedback):
        import numpy as np
        from scipy.signal import lfilter

        a = np.zeros(delay + 1, dtype=np.float64)
        a[0], a[delay] = 1.0, -feedback
        return lfilter([1.0], a, signal).astype(np.float32)

    def test_block_recurrence_matches_lfilter_exactly(self):
        import numpy as np
        from tts_audio_core.audio_editor import _echo_comb

        rng = np.random.default_rng(19)
        for length, delay, feedback in (
            (1000, 7, 0.4),
            (1000, 1, 0.95),
            (50, 200, 0.5),
            (4801, 480, 0.0),
            (1000, 333, 0.9),
            (2400, 2400, 0.5),
            (2401, 1200, 0.95),
        ):
            with self.subTest(length=length, delay=delay, feedback=feedback):
                signal = rng.standard_normal(length).astype(np.float32)
                got = _echo_comb(signal, delay, feedback)
                self.assertEqual(got.dtype, np.float32)
                np.testing.assert_array_equal(got, self._reference(signal, delay, feedback))

    def test_op_echo_matches_lfilter_mono_and_stereo(self):
        import numpy as np
        from tts_audio_core.audio_editor import _op_echo, apply_edits

        rate = 8000
        rng = np.random.default_rng(5)
        params = {"delay_sec": 0.05, "feedback": 0.6, "wet": 0.5}
        mono = (0.2 * rng.standard_normal(rate // 2)).astype(np.float32)
        delay = int(0.05 * rate)
        padded = np.concatenate([mono, np.zeros(int(rate * 0.05 * 4), dtype=np.float32)])
        expected = (
            0.5 * np.concatenate([mono, np.zeros(len(padded) - len(mono), dtype=np.float32)])
            + 0.5 * self._reference(padded, delay, 0.6)
        )
        np.testing.assert_array_equal(_op_echo(mono, rate, params), expected)
        stereo = np.stack([mono, -mono[::-1]], axis=1)
        out = apply_edits(stereo, rate, [{"type": "echo", "params": params}], strict=True)
        self.assertEqual(out.shape, (len(padded), 2))
        self.assertLessEqual(float(np.max(np.abs(out))), 1.0)
        np.testing.assert_array_equal(out[:, 0], _op_echo(stereo[:, 0], rate, params))
        np.testing.assert_array_equal(out[:, 1], _op_echo(stereo[:, 1].copy(), rate, params))

    def test_long_delay_on_long_signal_is_linear_time(self):
        import numpy as np
        from tts_audio_core.audio_editor import _op_echo

        signal = np.random.default_rng(1).standard_normal(48000 * 30).astype(np.float32)
        started = time.monotonic()
        _op_echo(signal, 48000, {"delay_sec": 2.0, "feedback": 0.5, "wet": 0.5})
        self.assertLess(time.monotonic() - started, 5.0)

    @unittest.skipUnless(_HAS_NUMPY, "numpy not installed")
    def test_p2_11_echo_comb_validates_delay_and_matches_scipy_on_nonfinite_input(self):
        import numpy as np
        from tts_audio_core.audio_editor import _echo_comb

        for bad in (0, -3, True, False):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _echo_comb(np.zeros(8, dtype=np.float32), bad, 0.5)
        x = np.array([float("nan"), 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7], dtype=np.float32)
        got = _echo_comb(x, 3, 0.5)
        if _HAS_SCIPY:
            from scipy.signal import lfilter

            a = np.zeros(4, dtype=np.float64)
            a[0] = 1.0
            a[3] = -0.5
            expected = lfilter([1.0], a, x.astype(np.float64)).astype(np.float32)
            np.testing.assert_array_equal(np.isnan(got), np.isnan(expected))
        else:
            self.assertTrue(np.isnan(got[0]) and np.isnan(got[3]))
