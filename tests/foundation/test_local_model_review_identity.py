"""Model equivalence survives local reloads without changing instance ownership."""
from dataclasses import replace
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agent_rocko.lm_studio import LMStudioModelAdapter
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelProviderError
from .test_orchestration_workflow import _Adapter, _Scenario
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_workflow_failure_recovery import _policy, _scenario
from .test_workflow_sequential_recovery_preview import _with_review_backup


def _local(key, instance):
    # Use the real adapter construction; inspection is a deterministic SDK boundary.
    manager = SimpleNamespace(endpoint='http://127.0.0.1:18202',
        api_endpoint='http://127.0.0.1:18202', inspect=lambda identifier: {
            'modelKey': key, 'instanceReference': 'reference-' + identifier,
            'context_length': 32768})
    return LMStudioModelAdapter(manager, instance).route


@pytest.mark.parametrize('same_model', [True, False])
def test_reviewer_backup_compares_saved_model_not_loaded_instance(tmp_path, same_model):
    scenario, reviewer = _with_review_backup(tmp_path, shared=False)
    scenario.backup.route = _local('qwen-a', 'ar-lms-first')
    reviewer.route = _local('qwen-a' if same_model else 'qwen-b', 'ar-lms-second')
    scenario.create(max_repair_rounds=2, failure_recovery=_policy(
        retry_once=False, fallback_capsules={'wa': ['backup'], 'ra': ['review-backup']}))
    result = scenario.run()
    if same_model:
        assert result['status'] == 'blocked', result
        assert 'reviewer_not_independent' in result['reason']
        assert not reviewer.requests
    else:
        assert result['status'] == 'accepted', result['reason']
        assert len(reviewer.requests) == 1
    assert len(scenario.backup.requests) == 1
    assert result['resource_status'] == 'clear'


def test_reload_cannot_disguise_an_exhausted_fallback_model(tmp_path):
    scenario = _scenario(tmp_path, code='output_budget_exhausted', backup=True)
    scenario.backup.route = _local('qwen-a', 'ar-lms-first')

    def exhausted(document):
        raise ModelProviderError('output_budget_exhausted', 'No usable answer')

    scenario.backup.reply = exhausted
    alias = _Adapter('worker', lambda document: 'Must not run again')
    alias.route = _local('qwen-a', 'ar-lms-second')
    alias.native_tool_owner = False
    alias.context_tokens = 32768
    scenario.resolver.executors['model-route:reload'] = alias
    _create_route_bound_capsule(scenario.fabric, capsule_id='reload', capsule_kind='worker',
                               model_route_ref='model-route:reload')
    scenario.create(max_repair_rounds=2, failure_recovery=_policy(
        retry_once=False, fallback_capsules={'wa': ['backup', 'reload']}))
    result = scenario.run()
    assert result['status'] == 'blocked', result
    assert 'recovery_candidates_exhausted' in result['reason']
    assert len(scenario.backup.requests) == 1
    assert not alias.requests
    assert result['resource_status'] == 'clear'


def test_transient_failed_fallback_can_retry_same_model_after_reload(tmp_path):
    scenario = _scenario(tmp_path, code='output_budget_exhausted', backup=True)
    scenario.backup.route = _local('qwen-a', 'ar-lms-first')
    reply = scenario.backup.reply

    def retry(document):
        if len(scenario.backup.requests) == 1:
            raise ModelProviderError('transport_error', 'Transient failure')
        return reply(document)

    scenario.backup.reply = retry
    plan = scenario.controller.failure_recovery.plan

    def after_failure(config, entry, saved, rounds):
        if entry['round_index'] == 1:
            scenario.backup.route = _local('qwen-a', 'ar-lms-reloaded')
        return plan(config, entry, saved, rounds)

    scenario.controller.failure_recovery.plan = after_failure
    scenario.create(max_repair_rounds=2, failure_recovery=_policy(
        retry_once=True, fallback_capsules={'wa': ['backup']}))
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    assert len(scenario.backup.requests) == 2
    assert result['rounds'][-1]['recovery']['decisions'][0]['action'] == 'retry'
    assert result['resource_status'] == 'clear'


@pytest.mark.parametrize('local', [False, True])
def test_dynamic_primary_reviewer_cannot_review_its_own_model(tmp_path, monkeypatch, local):
    scenario = _Scenario(tmp_path, mode='approved')
    if local:
        scenario.worker.route = _local('qwen-a', 'ar-lms-first')
        scenario.reviewer.route = _local('qwen-a', 'ar-lms-second')
    else:
        # Preserve the deterministic adapter's result endpoint as well as its model.
        scenario.worker.route = replace(scenario.reviewer.route, model='same-model')
        scenario.reviewer.route = scenario.worker.route
    # Construct the saved plan as a pre-preflight release did. Only creation's
    # new check is omitted; actual route/author/dispatch checks run unchanged.
    with monkeypatch.context() as legacy:
        legacy.setattr(scenario.controller, '_primary_review_independence',
                       lambda *args: {'conflict_count': 0, 'unavailable_pair_count': 0})
        scenario.create(failure_recovery=None)  # A plan saved before recovery was on by default.
    result = scenario.run()
    assert result['status'] == 'blocked', result
    assert scenario.worker.requests
    assert result['reason'].startswith('workload_execution_failed:')
    from agent_rocko.recorded_model_identity import recorded_output_route
    author = recorded_output_route(scenario.fabric, result['outputs']['wa']).review_identity
    reviewer = scenario.reviewer.route.review_identity
    assert author[0] == reviewer[0] or author[1] == reviewer[1]
    assert not scenario.reviewer.requests
    assert result['resource_status'] == 'clear'


def test_fixed_runtime_refuses_two_instances_of_same_local_model(tmp_path):
    first = SimpleNamespace(route=_local('qwen-a', 'ar-lms-first'), execute=lambda request: None)
    second = SimpleNamespace(route=_local('qwen-a', 'ar-lms-second'), execute=lambda request: None)
    with pytest.raises(ValueError, match='independently identified'):
        ModelHarnessRuntime(HarnessEventStore(tmp_path / 'fixed.sqlite3'), first,
                            reviewer=second, artifact_root=tmp_path / 'artifacts')


def test_identity_metadata_keeps_transport_authority_and_instance_activity_unchanged(tmp_path):
    scenario = _scenario(tmp_path)
    first = _local('qwen-a', 'ar-lms-first')
    second = _local('qwen-a', 'ar-lms-second')
    scenario.worker.route = first
    controller = scenario.controller
    fingerprint = controller._fingerprint('rocko', scenario.workloads)
    scenario.worker.route = replace(first, model_key=None)
    assert controller._fingerprint('rocko', scenario.workloads) == fingerprint
    assert first.model_key == second.model_key == 'qwen-a'
    assert first.model != second.model
    runtime = scenario.fabric.harness.runtime
    runtime._begin_route_activity(first)
    try:
        assert runtime.route_activity(first)['active_invocation_count'] == 1
        assert runtime.route_activity(second)['active_invocation_count'] == 0
    finally:
        runtime._end_route_activity(first)
    assert runtime.route_activity(first)['active_invocation_count'] == 0


@pytest.mark.parametrize('key', [None, {}, ''])
def test_old_or_invalid_local_author_key_cannot_claim_independence(tmp_path, monkeypatch, key):
    scenario = _scenario(tmp_path, code='output_budget_exhausted', backup=True)
    scenario.backup.route = _local('qwen-a', 'ar-lms-' + 'a' * 32)
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa': ['backup']}))
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    receipt = result['outputs']['wa']
    recovery = scenario.controller.failure_recovery
    author = recovery.recorded_output_route(receipt)
    assert author.model_key == 'qwen-a'
    read = scenario.fabric.event_store.read_stream

    def legacy(stream):
        events = []
        for event in read(stream):
            if (event.event_type == 'recursive.model.accepted'
                    and event.payload.get('workload_id') == receipt['workload_id']):
                payload = deepcopy(event.payload)
                if key is None:
                    payload.pop('model_key')
                else:
                    payload['model_key'] = key
                event = SimpleNamespace(event_type=event.event_type, payload=payload)
            events.append(event)
        return events

    monkeypatch.setattr(scenario.fabric.event_store, 'read_stream', legacy)
    with pytest.raises(ValueError, match='model_receipt_invalid|model_identity_unavailable'):
        recovery._review_identity(recovery.recorded_output_route(receipt))
