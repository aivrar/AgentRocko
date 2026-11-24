"""Provider memory is disposable; reported cache facts survive AR replay."""
from dataclasses import replace
import json
import sys

import pytest

from agent_rocko.harness_bootstrap import _cli_environment
from agent_rocko.model_harness_runtime import _model_result
from agent_rocko.model_provider import ModelExecutionResult
from agent_rocko.native_cli_provider import GrokCliModelAdapter, _environment
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from .test_native_cli_cache_observation import _execute, _response
from .test_native_cli_provider import _request


def test_grok_has_explicit_memory_off_without_resuming_an_older_session(tmp_path):
    adapter = GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    command = adapter._command(_request(), tmp_path / 'prompt')
    assert '--no-memory' in command
    assert '--resume' not in command and '--continue' not in command
    env = _cli_environment('AR_HARNESS_WORKER', transport='grok_cli', cli_root=tmp_path,
                           scratch_root=tmp_path)
    assert _environment(env)['GROK_MEMORY'] == '0'


def test_cache_measurements_do_not_change_the_rollback_readable_core_result(tmp_path, monkeypatch):
    result, _ = _execute(tmp_path, monkeypatch,
        _response({'input_tokens': 11, 'cached_input_tokens': 7, 'output_tokens': 3}))
    assert result.cached_prompt_tokens == 7
    encoded = result.as_dict()
    assert ModelExecutionResult.from_dict(encoded) == result
    assert _model_result(encoded) == result
    assert ModelExecutionResult.from_dict(encoded).cached_prompt_tokens is None
    assert 'cached_prompt_tokens' not in encoded
    from agent_rocko.model_context_budget import usage_observation
    assert usage_observation(result)['cached_prompt_tokens'] == 7
    assert 'cache_write_tokens' not in encoded  # never invent an unreported counter


@pytest.mark.parametrize('bad', [True, -1, 12, '7'])
def test_cache_counter_cannot_exceed_reported_input(tmp_path, monkeypatch, bad):
    result, _ = _execute(tmp_path, monkeypatch,
        _response({'input_tokens': 11, 'cached_input_tokens': 7, 'output_tokens': 3}))
    with pytest.raises(ValueError, match='cached_prompt_tokens'):
        replace(result, cached_prompt_tokens=bad)
    assert 'cached_prompt_tokens' not in json.loads(json.dumps(result.as_dict()))


def test_cli_worker_rejects_oversize_encoded_context_before_starting_a_process(tmp_path, monkeypatch):
    import agent_rocko.native_cli_provider as native
    from agent_rocko.native_cli_provider import CodexCliModelAdapter
    adapter = CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    adapter.context_tokens = 4096
    monkeypatch.setattr(native, '_run_bounded_process', lambda *a, **k: pytest.fail('provider started'))
    request = ModelRequest('small-worker', (ModelMessage('user', 'x' * 16000),), max_output_tokens=512)
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(request)
    assert caught.value.code == 'context_budget_exhausted'
    assert not list(tmp_path.glob('agent-rocko-*'))


def test_mediated_cache_event_survives_replay_without_changing_result_artifacts(tmp_path):
    from agent_rocko.model_provider import ModelUsage
    from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
    from .test_mediated_context_rollover import _request
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('done', ())])
    execute = provider.execute
    def observed(request, **kwargs):
        return replace(execute(request, **kwargs), usage=ModelUsage(100, 5, 105), cached_prompt_tokens=80)
    provider.execute = observed
    runner, _ = _turn_runner(env, provider)
    request = _request('cache-event')
    runner.run(request)
    events = [event for event in runner._events(request.request_id) if event.event_type == 'model.usage.observed']
    assert len(events) == 1 and events[0].payload['cached_prompt_tokens'] == 80
    assert runner.run(request).replayed
    assert len(provider.requests) == 1


def test_codex_prefix_is_dispatch_private_keeps_role_order_and_cleans_up(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from pathlib import Path
    import agent_rocko.native_cli_provider as native
    barrier = threading.Barrier(2)
    observed = []
    def run(command, **kwargs):
        setting = next(value for value in command if value.startswith('model_instructions_file='))
        path = Path(json.loads(setting.split('=', 1)[1]))
        prefix = path.read_bytes()
        body = json.loads(kwargs['stdin_bytes'])
        observed.append((path, prefix, body, len(kwargs['stdin_bytes'])))
        barrier.wait(timeout=5)
        assert path.exists()
        return _response({'input_tokens':100,'cached_input_tokens':80,'output_tokens':3})
    monkeypatch.setattr(native, '_run_bounded_process', run)
    adapter = native.CodexCliModelAdapter(executable=sys.executable,
        workspace_root=tmp_path, scratch_root=tmp_path).bind_mediated()
    def request(name):
        return ModelRequest(name, (ModelMessage('system', 'PRIVATE-'+name),
            ModelMessage('user', 'current task '+name), ModelMessage('system', 'later status')))
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda name: adapter.execute(request(name)), ['alpha','beta']))
    assert len({row[0] for row in observed}) == 2
    for path, prefix, body, body_bytes in observed:
        name = 'alpha' if b'PRIVATE-alpha' in prefix else 'beta'
        assert ('PRIVATE-'+('beta' if name == 'alpha' else 'alpha')).encode() not in prefix
        assert [m['role'] for m in body['messages']] == ['user','system']
        assert body['messages'][0]['content'] == 'current task '+name
        assert not path.exists()
        result = next(r for r in results if r.request_id == name)
        assert result.request_bytes == len(prefix) + body_bytes


def test_split_prefix_cannot_bypass_the_combined_request_byte_limit(tmp_path, monkeypatch):
    import agent_rocko.native_cli_provider as native
    adapter = native.CodexCliModelAdapter(executable=sys.executable,
        workspace_root=tmp_path, scratch_root=tmp_path).bind_mediated()
    quarter = native.MAX_MODEL_REQUEST_BYTES // 4
    request = ModelRequest('oversize-split', (ModelMessage('system','x'*quarter),
        ModelMessage('system','x'*quarter), ModelMessage('user','y'*quarter), ModelMessage('user','y'*quarter)))
    monkeypatch.setattr(native, '_run_bounded_process', lambda *a, **k: pytest.fail('provider started'))
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(request)
    assert caught.value.code == 'request_too_large'
    assert not list(tmp_path.glob('agent-rocko-*'))
