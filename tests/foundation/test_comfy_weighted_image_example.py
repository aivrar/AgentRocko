"""Native SD1.5 guidance compiles against captured live Comfy node contracts."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.comfy_symbolic_compiler import ComfyPlanCompilationError, compile_comfy_symbolic_plan
from agent_rocko.task_execution_authorization import _context_text

ROOT = Path(__file__).resolve().parents[2]


def example():
    return deepcopy(next(e['payload'] for e in load_api_examples()['examples']
        if e['id'] == 'comfy-sd15-symbolic-image'))


def schemas():
    return json.loads((ROOT / 'tests/fixtures/comfy_sd15_routes.json').read_bytes())


@pytest.mark.parametrize('auxiliary', ['primary', 'auxiliary:1'])
def test_native_plan_wires_one_checkpoint_and_the_requested_component_routes(auxiliary):
    payload = example()
    assert 'plan' in payload and 'workflow' not in payload
    for n in payload['plan']['nodes']:
        if n['key'] in {'clip_route', 'vae_route'}:
            n['params']['device'] = auxiliary
    compiled = compile_comfy_symbolic_plan(payload['plan'], schemas())['workflow']
    routes = {n['class_type']: n['inputs'] for n in compiled.values() if n['class_type'].startswith('OmniRoute')}
    assert routes['OmniRouteModel']['device'] == 'primary'
    assert routes['OmniRouteCLIP']['device'] == routes['OmniRouteVAE']['device'] == auxiliary
    loader, = [(id, n) for id, n in compiled.items() if n['class_type'] == 'CheckpointLoaderSimple']
    assert routes['OmniRouteModel']['model'] == [loader[0], 0]
    assert routes['OmniRouteCLIP']['clip'] == [loader[0], 1]
    assert routes['OmniRouteVAE']['vae'] == [loader[0], 2]
    assert len(compiled) == 10


def test_requested_auxiliary_never_silently_falls_back_when_not_in_live_contract():
    payload, live = example(), schemas()
    for n in payload['plan']['nodes']:
        if n['key'] == 'clip_route':
            n['params']['device'] = 'auxiliary:1'
    live['OmniRouteCLIP']['input']['required']['device'][0] = ['default', 'primary', 'cpu']
    with pytest.raises(ComfyPlanCompilationError):
        compile_comfy_symbolic_plan(payload['plan'], live)


def test_saved_recipe_seven_retains_its_exact_text_and_eight_has_focused_guidance():
    assert hashlib.sha256(_context_text(32, 7).encode()).hexdigest() == 'cb60c73d8a3265e9aa0fce7e3f2d3062f418a0d98f69d9e9855adae05d99e81c'
    assert 'comfy-sd15-symbolic-image' not in _context_text(32, 7)
    assert 'comfy-sd15-symbolic-image' in _context_text(32, 8)
