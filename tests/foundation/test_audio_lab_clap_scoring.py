"""CLAP scoring uses its stable tokenizer/extractor and joint output contract."""
import ast
from pathlib import Path
import threading
from types import SimpleNamespace

import numpy as np
import pytest

torch = pytest.importorskip("torch")


def _scorer():
    path = Path(__file__).resolve().parents[2]/'engines/omni/server/audio_lab_loaders.py'
    node = next(n for n in ast.parse(path.read_text()).body
                if isinstance(n, ast.FunctionDef) and n.name == 'infer_audio_score')
    scope = {'_AudioLabState': object}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), scope)
    return scope


@pytest.mark.parametrize('seconds', [1, 11])
def test_clap_joint_contract_scores_each_window_without_renamed_processor_arguments(seconds):
    scope = _scorer()
    scope['_decode_audio_base64'] = lambda _: (np.zeros(48000*seconds, dtype=np.float32), 48000)
    calls = []
    class Processor:
        def __call__(self, *, text=None, audio=None, **kwargs):
            # Current ProcessorMixin accepts singular audio; legacy AR sends audios.
            if text is None and audio is None:
                raise ValueError('You need to specify text or audio')
            return self.tokenizer(text=text, **kwargs)

        def tokenizer(self, text, return_tensors):
            assert text == ['bell'] and return_tensors == 'pt'
            return {'input_ids': torch.tensor([[1, 2]])}

        def feature_extractor(self, samples, *, sampling_rate, return_tensors):
            assert sampling_rate == 48000 and return_tensors == 'pt'
            assert samples.ndim == 1 and 0 < len(samples) <= 480000
            return {'input_features': torch.tensor([[3., 4.]])}

    class Model:
        def parameters(self):
            yield torch.tensor([0.], dtype=torch.float32)

        def __call__(self, *, input_ids, input_features):
            assert input_ids.shape == (1, 2) and input_features.shape == (1, 2)
            calls.append(1)
            return SimpleNamespace(text_embeds=torch.tensor([[1., 0.]]),
                                   audio_embeds=torch.tensor([[0.6, 0.8]]))

    state = SimpleNamespace(lock=threading.RLock(), clap_model=Model(), clap_processor=Processor(),
                            device='cpu', cancel_event=threading.Event())
    result = scope['infer_audio_score'](state, 'bell', 'fixture')
    assert result['score'] == pytest.approx(.6)
    assert result['windows'] == len(calls) == (1 if seconds == 1 else 2)
    state.cancel_event.set()
    with pytest.raises(RuntimeError, match='cancelled'):
        scope['infer_audio_score'](state, 'bell', 'fixture')
    assert len(calls) == result['windows']
