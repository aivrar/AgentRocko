"""Advertised zero temperature must disable both Qwen sampling stages."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.tts_engine_registry import TTS_ENGINES

np = pytest.importorskip('numpy')


@pytest.mark.parametrize('model_id',[
    name for name,entry in TTS_ENGINES.items() if entry.get('adapter')=='qwen3_tts'
])
@pytest.mark.parametrize('temperature',[0.0,0.9])
def test_qwen_advertised_temperature_reaches_generation(monkeypatch,model_id,temperature):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/'engines/tts_server/server'))
    from speech_adapters.qwen3_tts import ADAPTER
    calls=[]
    def generate(**kwargs):
        calls.append(kwargs)
        return [np.zeros(8,dtype=np.float32)],24000
    model=SimpleNamespace(generate_voice_clone=generate,generate_custom_voice=generate,
                          generate_voice_design=generate)
    context=SimpleNamespace(model=model_id,reference_audio=lambda params:nullcontext('fixture.wav'))
    audio,rate=ADAPTER.infer(context,model,'A clear short message.',{
        'temperature':temperature,'seed':0,'voice_description':'A calm clear adult voice.',
        'reference_text':'The reference speaker.'})
    assert audio.shape==(8,) and rate==24000 and len(calls)==1
    options=calls[0]
    if temperature==0:
        assert options.get('do_sample') is False
        assert options.get('subtalker_dosample') is False
        assert options['temperature']>0
        assert options['subtalker_temperature']>0
    else:
        # Preserve the already-qualified native defaults and residual sampler.
        assert options['temperature']==temperature
        assert 'do_sample' not in options and 'subtalker_dosample' not in options
        assert 'subtalker_temperature' not in options
