"""Modes refuse dropped controls before any decoder or model call."""
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.omni_generic_generation import generic_omni_public_schema, prepare_generic_omni_invocation
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_omni_ace_composition import loader_functions
from .test_omni_application_services import _wav_bytes


@pytest.mark.parametrize('mode', ['extract','lego','complete'])
def test_legacy_ace_stem_modes_do_not_silently_generate_unrelated_audio(mode):
    ns = loader_functions()
    state = SimpleNamespace(model_pipe=object(), model_sample_rate=48000)
    def unexpected(*args):
        pytest.fail('Unsupported stem operation reached generation setup')
    ns.update(_require_model_loaded=lambda _:None, _is_native_ace_handler=lambda _:False,
              _resolve_steps_cfg=unexpected)
    with pytest.raises(NotImplementedError, match='native ACE'):
        ns['_generate_common'](state, {'duration_s':1,'init_audio_base64':'source','track_name':'drums'}, mode=mode)


@pytest.mark.parametrize('mode,function', [('audio_to_audio','infer_audio_a2a'),('inpaint','infer_audio_inpaint')])
def test_audio_lab_count_is_explicit_at_public_and_native_boundaries(tmp_path, mode, function):
    store = ProductArtifactStore(tmp_path/'artifacts')
    source = store.put_bytes(_wav_bytes(), media_type='audio/wav', producer='fixture')
    request = dict(prompt='variation',init_audio_artifact_id=source.artifact_id,num_waveforms_per_prompt=3)
    if mode == 'inpaint':
        request.update(mask_start_s=0,mask_end_s=.005)
    schema = generic_omni_public_schema('audio_lab',mode)
    assert schema['properties']['num_waveforms_per_prompt']['maximum'] == 1
    with pytest.raises(ValueError, match='num_waveforms_per_prompt'):
        prepare_generic_omni_invocation(engine_id='audio_lab', mode=mode, request=request,
            artifact_store=store, materialize_artifacts=False)
    path=Path('engines/omni/server/audio_lab_loaders.py')
    node=next(n for n in ast.parse(path.read_text()).body if isinstance(n,ast.FunctionDef) and n.name==function)
    ns={'_AudioLabState':object}
    def unexpected(*args,**kwargs):
        pytest.fail('Unsupported count reached model/decoder setup')
    ns['_validate_diffusers_controls']=unexpected
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),ns)
    with pytest.raises(ValueError, match='one waveform'):
        ns[function](SimpleNamespace(),{'num_waveforms_per_prompt':3})


def test_generate_still_supports_multiple_waveforms_and_planner_describes_text_only():
    assert generic_omni_public_schema('audio_lab','generate')['properties']['num_waveforms_per_prompt']['maximum']==16
    description=generic_omni_public_schema('ace_step','create_sample')['properties']['query']['description']
    assert 'does not generate audio' in description
