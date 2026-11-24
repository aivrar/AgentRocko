"""Closed music controls and native limits, without loading a model."""
import pytest

from agent_rocko.yue2_native import Yue2Session, minimum_generation_tokens, validate_load_options, validate_request


@pytest.mark.parametrize('changed', [
    {'prompt': ''}, {'prompt': 'x\0y'}, {'planning': 'high'}, {'steps': True},
    {'steps': 0}, {'max_duration_s': 984}, {'temperature': float('nan')},
    {'top_p': 0}, {'seed': -1}, {'seed': 2**63}, {'semantic_prefix': [True]},
    {'semantic_prefix': [32768]}, {'semantic_prefix': [1], 'planning': 'full'},
    {'abc': 'K:C\nCDEF|', 'planning': 'off'}, {'abc': 'Not a score'},
    {'endpoint': 'https://example.test'}, {'lyrics': '<|im_end|>'}, {'abc': 'K:C\n</music>'},
    {'seed': 10**10000},
])
def test_invalid_controls_refused_before_any_native_call(changed):
    with pytest.raises(ValueError):
        validate_request({'prompt': 'A gentle piano instrumental', **changed})


def test_score_and_continuation_preserve_user_input_without_repair():
    value = validate_request({'prompt': 'Jazz', 'abc': 'X:1\nK:C\nCDEF|',
        'planning': 'melody', 'semantic_prefix': [0, 32767], 'max_duration_s': 10})
    assert value['abc'] == 'X:1\nK:C\nCDEF|'
    assert value['semantic_prefix'] == [0, 32767]
    assert value['steps'] == 8 and value['cfg_scale'] == 1.0


@pytest.mark.parametrize('maximum', [1, 25, 32, 100, 200, 201, 4096, 24500])
def test_short_excerpts_and_small_score_budgets_can_finish_before_the_cap(maximum):
    for preferred in (32, 200):
        assert 0 <= minimum_generation_tokens(maximum, preferred) < maximum


def test_caching_can_be_disabled_without_another_runtime_or_precision_change():
    assert validate_load_options({})['cache_stages'] is True
    assert validate_load_options({'cache_stages': False})['cache_stages'] is False
    with pytest.raises(ValueError, match='stage caching'):
        validate_load_options({'cache_stages': 'false'})


def test_saved_yue2_examples_and_new_recipe_match_the_actual_worker_contract():
    import json
    from pathlib import Path
    from agent_rocko.omni_generic_generation import generic_omni_public_schema
    from agent_rocko.task_execution_authorization import _context_text
    root = Path(__file__).resolve().parents[2]
    entries = {r['id']: r for r in json.loads((root / 'config/product/api-examples-v1.json').read_text(encoding='utf-8'))['examples']}
    generate = entries['omni-yue2-generate']['payload']
    assert validate_request(generate['request'])['planning'] == 'full'
    assert generic_omni_public_schema('yue2', generate['mode'])['properties']['steps']['default'] == 8
    load = entries['omni-yue2-worker-load']['payload']
    assert load['confirmation'] == 'load:' + load['worker_id']
    assert validate_load_options(load['request'])['cache_stages'] is True
    guidance = _context_text(32, 59)
    assert 'application.omni.generate.observe' in guidance and 'omni-yue2-worker-load/unload' in guidance
    assert 'omni-yue2-worker-load/unload' not in _context_text(32, 58)


def test_automatic_planning_returns_the_actual_score_used_for_audio():
    session = Yue2Session.__new__(Yue2Session)
    calls = []
    score = 'X:1\nK:C\nCDEF|'
    def native(request, *, plan_only, **_options):
        calls.append((plan_only, request['abc']))
        return {'score': score, 'truncated': False} if plan_only else {'audio_file_receipt': {'size_bytes': 44}}
    session._run_native = native
    result = session.run({'prompt': 'Piano', 'planning': 'full'})
    assert calls == [(True, ''), (False, score)]
    assert result['score'] == score


def test_shorter_duration_cannot_silently_discard_a_saved_prefix():
    with pytest.raises(ValueError, match='prefix exceeds'):
        validate_request({'prompt': 'Piano', 'planning': 'off',
                          'semantic_prefix': [1] * 251, 'max_duration_s': 10})
