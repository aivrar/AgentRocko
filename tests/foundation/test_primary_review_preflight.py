"""Reject known self-review before work while preserving generic endpoint names."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import harness_bootstrap
from agent_rocko.endpoint_model_pool import EndpointModelPool
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelRoute, OpenAICompatibleModelAdapter
from .test_local_model_review_identity import _local
from .test_orchestration_workflow import _Scenario


@pytest.mark.parametrize('model', ['qwen-generic', 'ar-lms-user-model'])
def test_fixed_bootstrap_accepts_user_named_lmstudio(tmp_path, monkeypatch, model):
    for key, value in {
        'TRANSPORT': 'openai_compatible', 'PROVIDER_ID': 'lmstudio',
        'ENDPOINT': 'http://127.0.0.1:1234/v1', 'MODEL': model,
        'PRIVACY': 'local_only',
    }.items():
        monkeypatch.setenv('AR_HARNESS_WORKER_' + key, value)
    monkeypatch.setattr(harness_bootstrap, '_api_key', lambda *args: None)
    worker = harness_bootstrap._adapter('AR_HARNESS_WORKER', timeout_seconds=60, state_root=tmp_path)
    reviewer = SimpleNamespace(route=ModelRoute('other', 'http://127.0.0.1:4321', 'independent'),
                               execute=lambda *args, **kwargs: pytest.fail('No inference'))
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path / 'events.db'), worker,
                                  reviewer=reviewer, artifact_root=tmp_path / 'artifacts')
    assert runtime.worker.route.review_identity[0] == ('http://127.0.0.1:1234', model)


def test_real_endpoint_pool_named_lmstudio_can_preview_create_and_compare_recovery(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    pool = EndpointModelPool([{
        'route_ref': 'endpoint:qwen', 'provider_id': 'lmstudio',
        'endpoint': 'http://127.0.0.1:1234/v1', 'model': 'qwen-generic',
        'privacy': 'local_only', 'context_tokens': 32768, 'capacity': 2,
    }], SimpleNamespace(get_for_endpoint=lambda *a, **k: pytest.fail('No credentials')),
        provider_limits={'lmstudio': 2}, adapter_factory=OpenAICompatibleModelAdapter)
    worker = pool.executor('endpoint:qwen')
    scenario.resolver.executors['model-route:worker'] = worker
    assert scenario.controller.failure_recovery._review_identity(worker.route)[0] == (
        'http://127.0.0.1:1234', 'qwen-generic')
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    assert result['review_independence']['status'] == 'compatible'
    assert scenario.create()['has_run_request'] is False
    assert pool.route_statuses()[0]['active_invocation_count'] == 0
    assert not scenario.worker.requests and not scenario.reviewer.requests


@pytest.mark.parametrize('managed', [False, True])
def test_preview_and_creation_refuse_primary_self_review_before_work(tmp_path, managed):
    scenario = _Scenario(tmp_path, mode='approved')
    if managed:
        scenario.worker.route = _local('qwen', 'ar-lms-first')
        scenario.reviewer.route = _local('qwen', 'ar-lms-second')
    else:
        scenario.reviewer.route = replace(scenario.worker.route, provider_id='alias')
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    check = result['review_independence']
    assert check['status'] == 'conflicts' and check['conflict_count'] == 2
    assert check['conflicts'][0] == {'workload_id': 'wa', 'reviewer_workload_id': 'ra'}
    with pytest.raises(ValueError, match='reviewer_not_independent.*ra.*wa'):
        scenario.create()
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert scenario.broker.snapshot()['active_count'] == 0
    assert not scenario.worker.requests and not scenario.reviewer.requests


def test_managed_and_generic_same_endpoint_model_are_not_independent(tmp_path):
    managed = _local('qwen', 'ar-lms-first')
    generic = ModelRoute('lmstudio', managed.endpoint, 'qwen')
    with pytest.raises(ValueError, match='independently identified'):
        ModelHarnessRuntime(HarnessEventStore(tmp_path / 'events.db'),
            SimpleNamespace(route=managed, execute=lambda *args: None),
            reviewer=SimpleNamespace(route=generic, execute=lambda *args: None))


def test_missing_managed_identity_is_visible_without_inference(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.worker.route = replace(_local('qwen', 'ar-lms-' + 'a' * 32), model_key=None)
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    assert result['review_independence']['status'] == 'unavailable'
    with pytest.raises(ValueError, match='review_identity_unavailable'):
        scenario.create()
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    with pytest.raises(ValueError, match='lmstudio_model_identity_unavailable'):
        scenario.worker.route.review_identity
    assert not scenario.worker.requests and not scenario.reviewer.requests


def test_missing_managed_identity_in_backup_preview_is_unknown_not_approved(tmp_path):
    from .test_workflow_failure_recovery import _scenario, _policy
    scenario = _scenario(tmp_path, backup=True)
    scenario.worker.route = replace(_local('qwen', 'ar-lms-' + 'a' * 32), model_key=None)
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads,
        policy={'failure_recovery': _policy(fallback_capsules={'wa': ['backup']})})
    assert result['review_independence']['status'] == 'unavailable'
    assert result['recovery']['backup_independence']['status'] == 'unavailable'
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert not scenario.worker.requests and not scenario.backup.requests
