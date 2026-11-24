"""Lux keeps speed finishing common and reuses exactly one reference encoding."""
from contextlib import nullcontext
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import numpy as np
import pytest


def test_lux_applies_speed_once_and_caches_only_the_current_prompt(tmp_path,monkeypatch):
    path=Path('engines/tts_server/server/speech_adapters/lux.py')
    spec=importlib.util.spec_from_file_location('test_lux_adapter',path)
    module=importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules,spec.name,module)
    spec.loader.exec_module(module)
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(inference_mode=nullcontext))
    info=SimpleNamespace(duration=3.0)
    monkeypatch.setitem(sys.modules,'soundfile',SimpleNamespace(info=lambda path:info))
    reference=tmp_path/'voice.wav'
    reference.write_bytes(b'first-owned-voice')
    encodings=[]
    speeds=[]
    def encode(*args,**kwargs):
        encodings.append(kwargs)
        return {'encoding':len(encodings)}
    def generate(*args,**kwargs):
        speeds.append(kwargs['speed'])
        return np.zeros(16,dtype=np.float32)
    state=module.LuxState(SimpleNamespace(encode_prompt=encode,generate_speech=generate))
    ctx=SimpleNamespace(reference_audio=lambda params,**kwargs:nullcontext(str(reference)))
    params={'reference_text':'A reference transcript.','speed':1.2}
    module.ADAPTER.infer(ctx,state,'First chunk.',params)
    module.ADAPTER.infer(ctx,state,'Second chunk.',params)
    assert len(encodings)==1 and speeds==[1.0,1.0]
    reference.write_bytes(b'another-owned-voice')
    module.ADAPTER.infer(ctx,state,'Third chunk.',params)
    assert len(encodings)==2
    info.duration=13
    with pytest.raises(ValueError,match='12 seconds or less'):
        module.ADAPTER.infer(ctx,state,'Too long.',params)
    module.ADAPTER.teardown(ctx,state)
    assert state.encoded is None and state.prompt_key is None
