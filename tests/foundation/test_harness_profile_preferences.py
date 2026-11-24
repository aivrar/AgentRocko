"""Saved API sampling reaches requests; role limits survive policy evolution."""
import json

import pytest

from agent_rocko.harness_bootstrap import model_harness_from_environment
from agent_rocko.harness_settings import HarnessSettingsStore, defaults, normalize_settings, startup_environment
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_model_tools import mediated_model_turn_limit
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_request_context import encode_http_model_request
from .test_harness_bootstrap import _configure
from .test_model_harness_runtime import FakeExecutor, _session


@pytest.mark.parametrize('value', [True, -0.01, 2.01, float('nan'), float('inf'), '0.7'])
def test_sampling_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), 'model_temperature':value})


def test_saved_sampling_reopens_and_reaches_http_chat_and_recursive_worker(tmp_path, monkeypatch):
    store = HarnessSettingsStore(tmp_path)
    saved = store.save({**defaults(), 'model_temperature':0.7}, expected_revision=0,
                       command_id='sampling', actor_id='operator')
    assert HarnessSettingsStore(tmp_path).snapshot() == saved
    assert 'AR_HARNESS_MODEL_TEMPERATURE' not in startup_environment(saved, {'AR_HARNESS_MODEL_TEMPERATURE':'0.1'})
    _configure(monkeypatch, tmp_path)
    for key, value in startup_environment(saved, {}).items():
        monkeypatch.setenv(key, value)
    assert model_harness_from_environment().runtime.model_temperature == 0.7
    worker = FakeExecutor('worker.test', 'worker', ['answer'], port=18001)
    reviewer = FakeExecutor('reviewer.test', 'reviewer', [], port=18002)
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path/'sampling.sqlite3'), worker,
                                  reviewer=reviewer, model_temperature=0.7)
    result = runtime.chat(_session('sampling'), request_id='chat', prompt='Hi')
    assert result.status == 'completed'
    assert json.loads(encode_http_model_request(worker.route, worker.requests[0]))['temperature'] == 0.7
    _, request, _ = runtime._recursive_model_request(operation_id='op', workload_id='work',
        attempt=1, role='worker', routing_phase='operation.reasoning.worker', prompt='Think',
        max_output_tokens=512, stream=False)
    assert json.loads(encode_http_model_request(worker.route, request))['temperature'] == 0.7


def test_current_policy_preserves_author_turn_budget_and_other_roles_stay_bounded():
    from agent_rocko.model_provider import ModelRoute
    from dataclasses import replace
    policy = default_harness_routing_policy()
    binding = policy.bind('operation.repository-author.worker', ModelRoute('test', 'http://127.0.0.1:8000/v1', 'model'), core_system_prompt='core')
    assert mediated_model_turn_limit(binding) == 24
    assert mediated_model_turn_limit(replace(binding, policy_version='2.120.0')) == 12
    assert mediated_model_turn_limit(replace(binding, policy_version='2.33.0')) == 8
    assert mediated_model_turn_limit(replace(binding, phase='operation.reasoning.worker')) == 8
