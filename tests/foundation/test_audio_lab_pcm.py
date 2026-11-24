"""Real PCM round-trips for Audio Lab's shared waveform writer (no models)."""
from __future__ import annotations

import importlib.util
import io
from pathlib import Path
import sys
import unittest


class AudioLabPcmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(importlib.util.find_spec(name) for name in ('numpy', 'torch', 'soundfile')):
            raise unittest.SkipTest('Requires the installed creative audio dependencies')
        root = Path(__file__).resolve().parents[2]
        cls.saved_config = sys.modules.get('config')
        cls.module_names = ('config', '_ar_audio_lab_pcm_test')
        for name, filename in zip(cls.module_names, ('config.py', 'audio_lab_loaders.py')):
            spec = importlib.util.spec_from_file_location(name, root/'engines/omni/server'/filename)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
        cls.loader = module

    @classmethod
    def tearDownClass(cls):
        for name in cls.module_names:
            sys.modules.pop(name, None)
        if cls.saved_config is not None:
            sys.modules['config'] = cls.saved_config

    def encode(self, waveform):
        import soundfile as sf
        payload, duration = self.loader._waveform_to_wav_bytes(waveform, 44100)
        pcm, rate = sf.read(io.BytesIO(payload), dtype='int16', always_2d=True)
        self.assertEqual(rate, 44100)
        self.assertAlmostEqual(duration, len(pcm)/44100)
        return pcm

    def test_overrange_stereo_keeps_ratios_without_flattening_peaks(self):
        import numpy as np
        source = np.array([[2.0, 1.5, 1.0, -2.0], [1.0, .75, .5, -1.0]], dtype='float32')
        pcm = self.encode(source)
        self.assertLess(int(np.abs(pcm.astype('int32')).max()), 32767)
        ratios = pcm[:, 0].astype('float64') / source[0]
        np.testing.assert_allclose(ratios, ratios[0], rtol=0, atol=1)
        np.testing.assert_allclose(pcm[:, 0], pcm[:, 1].astype('int32')*2, atol=1)
        np.testing.assert_array_equal(source[0], [2, 1.5, 1, -2])

    def test_safe_audio_retains_its_original_gain(self):
        import numpy as np
        source = np.array([0, .125, -.25, .5], dtype='float32')
        np.testing.assert_array_equal(self.encode(source)[:, 0], [0, 4096, -8192, 16384])

    def test_tensor_and_numpy_paths_encode_identically(self):
        import numpy as np
        import torch
        source = np.array([[1.8, -1.2, .4], [.9, -.6, .2]], dtype='float32')
        np.testing.assert_array_equal(self.encode(torch.tensor(source)), self.encode(source))

    def test_silence_stays_silent(self):
        import numpy as np
        np.testing.assert_array_equal(self.encode(np.zeros((2, 30), dtype='float32')), 0)

    def test_nonfinite_output_is_refused(self):
        import numpy as np
        for value in (float('nan'), float('inf'), -float('inf')):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'finite'):
                self.encode(np.array([0, value], dtype='float32'))

    def test_empty_output_is_refused(self):
        import numpy as np
        with self.assertRaisesRegex(ValueError, 'empty'):
            self.encode(np.array([], dtype='float32'))


if __name__ == '__main__':
    unittest.main()
