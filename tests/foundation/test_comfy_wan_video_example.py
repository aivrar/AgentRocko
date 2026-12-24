"""The weighted-video recipe must compile against its observed native node contract."""
from copy import deepcopy
from pathlib import Path
import json

from agent_rocko.comfy_symbolic_compiler import compile_comfy_symbolic_plan
from .test_rendered_speech_extraction_example import _example


def test_wan_video_example_connects_installed_weights_to_native_mp4_output():
    example = _example('comfy-wan22-symbolic-video')
    schemas = json.loads((Path(__file__).parent / 'fixtures/comfy-wan22-native-nodes.json').read_bytes())
    plan = deepcopy(example['payload']['plan'])
    by_key = {node['key']: node for node in plan['nodes']}
    for key, field, filename in (
        ('model', 'unet_name', 'wan2.2_ti2v_5B_fp16.safetensors'),
        ('clip', 'clip_name', 'umt5_xxl_fp8_e4m3fn_scaled.safetensors'),
        ('vae', 'vae_name', 'wan2.2_vae.safetensors'),
    ):
        # Bind the recipe placeholders to the exact choices in the saved live contract.
        by_key[key]['params'][field] = next(name for name in schemas[by_key[key]['class']]['input']['required'][field][0]
                                          if name.endswith('/' + filename))
    result = compile_comfy_symbolic_plan(plan, schemas)
    graph = result['workflow']
    ids = result['report']['id_map']
    assert graph[ids['sample']]['inputs']['model'] == [ids['sampling_model'], 0]
    assert graph[ids['sample']]['inputs']['latent_image'] == [ids['latent'], 0]
    assert graph[ids['decode']]['inputs']['samples'] == [ids['sample'], 0]
    assert graph[ids['video']]['inputs']['images'] == [ids['decode'], 0]
    assert graph[ids['save']]['inputs']['video'] == [ids['video'], 0]
    assert graph[ids['save']]['inputs']['format'] == 'mp4'
    assert graph[ids['save']]['inputs']['format.codec'] == 'h264'
    assert graph[ids['latent']]['inputs']['length'] == 17
    assert graph[ids['video']]['inputs']['fps'] == 16
    assert result['report']['loads_weights'] is False
    assert result['report']['executes_workflow'] is False
