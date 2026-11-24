"""Ordinary owner returns inherit only a new request's finite work profile."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
import agent_rocko.task_execution_authorization as policy
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
from .test_workflow_full_auto_context import completed
from .test_orchestration_workflow_runtime import _clear
from .test_task_execution_authorization import USER


def attach_reader(scenario, tmp_path, responses):
    worker = _ToolExecutor(responses)
    services, _, _ = _mediated_chat_fabric(tmp_path / 'read-services', worker)
    scenario.fabric.harness.runtime.worker = worker
    # Match the source app's work lease; the generic fixture uses only 60s.
    scenario.fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    scenario.fabric.reconcile_capabilities(services._application_services, refresh_source=False)
    return worker


def execution_events(scenario, notice):
    operation, _, _ = scenario.fabric._chat_tool_operation_ids('rocko', notice.request_id)
    authority = scenario.fabric._operation_authority(operation)
    return authority.event_store.read_stream(authority.stream_id)


def test_owner_return_can_finish_after_eight_rounds_without_new_grants(tmp_path, monkeypatch):
    scenario, runtime, authority, notice = completed(tmp_path / 'workflow', monkeypatch,
        version=policy._POLICY_VERSION)
    capsule = scenario.fabric._chat_capsule('rocko')
    grants = authority._records(capsule, 'requirements-user')
    worker = attach_reader(scenario, tmp_path, [
        ('', (ModelToolCall(f'health-{i}', 'application_system_health', {'payload': {}}),))
        for i in range(9)
    ] + [('Measured and finished the saved output.', ())])
    result = runtime.delivery.deliver_one(scenario.workflow_id)
    assert result['state'] == 'delivered', result
    assert len(worker.requests) == 10
    events = execution_events(scenario, notice)
    context = next(e for e in events if e.event_type == 'mediated_model_turn.context_policy')
    budget = next(e for e in events if e.event_type == 'mediated_model_turn.budget_started')
    assert context.payload['run_limits']['max_turns'] == 48
    assert context.payload['run_limits']['max_total_tool_calls'] == 128
    assert budget.payload['duration_ns'] == 1740 * 10**9
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    root = runtime.delivery.journal.validate_workflow(config)
    assert budget.payload['parent_deadline_unix_ns'] <= root['expires_at_ns']
    assert len(root['turns']) == 1
    assert authority._records(capsule, 'requirements-user') == grants
    assert authority._records(capsule, notice.request_id) == ()
    assert runtime.delivery.deliver_one(scenario.workflow_id) == result
    assert len(worker.requests) == 10
    _clear(scenario.broker)


@pytest.mark.parametrize('case', ['legacy', 'guided', 'manual'])
def test_old_guided_and_manual_returns_keep_their_saved_profile(tmp_path, monkeypatch, case):
    scenario, runtime, _, notice = completed(tmp_path / 'workflow', monkeypatch,
        version=28 if case == 'legacy' else policy._POLICY_VERSION,
        mode='approval_guided' if case == 'guided' else 'full_auto', manual=case == 'manual')
    attach_reader(scenario, tmp_path, [('The existing result is reported.', ())])
    assert runtime.delivery.deliver_one(scenario.workflow_id)['state'] == 'delivered'
    events = execution_events(scenario, notice)
    context = next(e for e in events if e.event_type == 'mediated_model_turn.context_policy')
    budget = next(e for e in events if e.event_type == 'mediated_model_turn.budget_started')
    assert context.payload['run_limits']['max_turns'] == 8
    assert budget.payload['duration_ns'] == 300 * 10**9
    _clear(scenario.broker)


@pytest.mark.parametrize('condition', ['revoked', 'expired', 'stopped'])
def test_inactive_request_does_not_get_extra_followup_work(tmp_path, monkeypatch, condition):
    from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
    scenario, runtime, authority, notice = completed(tmp_path / 'workflow', monkeypatch,
        version=policy._POLICY_VERSION)
    capsule = scenario.fabric._chat_capsule('rocko')
    if condition == 'revoked':
        authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
    elif condition == 'expired':
        grant = authority._records(capsule, 'requirements-user')[0]
        # Source309c: the permission's time follows its request's progress; it ends where grant_expiry says.
        root = runtime.delivery.journal.validate_workflow(
            scenario.controller._journal(scenario.workflow_id).snapshot()['config'])
        ends = policy.grant_expiry(grant.payload, root)
        monkeypatch.setattr(policy, 'time', SimpleNamespace(time_ns=lambda: ends))
    else:
        scenario.fabric.event_store.append_command(command_id='stop-original', command={},
            stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
            operation_id=None, correlation_id='requirements-user',
            events=(HarnessEventSpec('chat.turn.cancelled', {'reason': 'user_cancelled'}),))
    attach_reader(scenario, tmp_path, [('Only reporting the saved result.', ())])
    assert runtime.delivery.deliver_one(scenario.workflow_id)['state'] == 'delivered'
    context = next(e for e in execution_events(scenario, notice)
        if e.event_type == 'mediated_model_turn.context_policy')
    assert context.payload['run_limits']['max_turns'] == 8
    _clear(scenario.broker)


def test_previously_admitted_pause_keeps_original_profile_and_owner(tmp_path, monkeypatch):
    from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
    scenario, runtime, authority, notice = completed(tmp_path / 'workflow', monkeypatch,
        version=policy._POLICY_VERSION)
    capsule = scenario.fabric._chat_capsule('rocko')
    worker = attach_reader(scenario, tmp_path, [('', (ModelToolCall('needs-human',
        'application_fixture_write', {'payload': {"value":7}}),))])
    with monkeypatch.context() as old:
        old.setattr(authority, 'workflow_chat_limits', lambda *_: {})
        assert runtime.delivery.deliver_one(scenario.workflow_id)['state'] == 'waiting_approval'
    try:
        before = execution_events(scenario, notice)
        assert authority.workflow_chat_limits(capsule, notice.request_id) == {}
        assert execution_events(scenario, notice) == before
        with pytest.raises(MediatedToolPermissionDenied, match='another owner'):
            authority.workflow_chat_limits(replace(capsule, capsule_id='other-owner'), notice.request_id)
        assert len(worker.requests) == 1
    finally:
        scenario.fabric.cancel_chat(capsule_id='rocko', request_id=notice.request_id)
    _clear(scenario.broker)


@pytest.mark.parametrize("inactive", ["revoked", "expired"])
def test_pre_context_admission_reuses_exact_lease_after_grant_ends(tmp_path, monkeypatch, inactive):
    import hashlib
    from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
    from agent_rocko.model_provider import ModelMessage, ModelRequest
    scenario, runtime, authority, notice = completed(tmp_path / "workflow", monkeypatch,
        version=policy._POLICY_VERSION)
    fabric = scenario.fabric
    capsule = fabric._chat_capsule("rocko")
    worker = attach_reader(scenario, tmp_path, [])
    context = fabric._chat_request_system_context(capsule, notice.request_id, notice=notice)
    fabric.event_store.append_command(command_id="accepted-undispatched-notice", command={},
        stream_id=session_stream_id(capsule.session), stream_kind="session", session=capsule.session,
        operation_id=None, correlation_id=notice.request_id,
        events=(HarnessEventSpec("chat.notification.message", {"content": notice.content,
            "system_context_sha256": hashlib.sha256(context.encode()).hexdigest()}),))
    binding = fabric.harness.runtime.routing_policy.bind("chat", worker.route,
        core_system_prompt=fabric.harness.runtime.system_prompt + "\n\n" + context)
    request = ModelRequest(notice.request_id, (ModelMessage("system", fabric.harness.runtime.system_prompt + "\n\n" + context),
        ModelMessage("user", notice.content)), max_output_tokens=16, stream=True)
    first = fabric._chat_tool_composition(capsule, notice.request_id, binding, worker,
        request=request, allow_pending_retry=True)
    graph = first.executor.operation_graph
    before = graph.snapshot()
    lease_id = before.workloads[0].lease_id
    receipt = scenario.broker.lease_view(lease_id).receipt
    assert first.runner.max_turns == 48 and worker.requests == []
    assert not any(e.event_type == "mediated_model_turn.context_policy"
                   for e in graph.event_store.read_stream(graph.stream_id))
    if inactive == "revoked":
        authority.revoke(USER, capsule_id="rocko", request_id="requirements-user")
    else:
        grant = authority._records(capsule, "requirements-user")[0]
        # Source309c: the permission's time follows its request's progress; it ends where grant_expiry says.
        root = runtime.delivery.journal.validate_workflow(
            scenario.controller._journal(scenario.workflow_id).snapshot()["config"])
        ends = policy.grant_expiry(grant.payload, root)
        monkeypatch.setattr(policy, "time", SimpleNamespace(time_ns=lambda: ends))
    try:
        # Recreate composition from durable admission before its context marker.
        second = fabric._chat_tool_composition(capsule, notice.request_id, binding, worker,
            request=request, allow_pending_retry=True)
        assert second.runner.max_turns == 8  # Historical reporting, never revived effects.
        assert graph.snapshot() == before
        assert scenario.broker.lease_view(lease_id).receipt == receipt
        assert worker.requests == []
    finally:
        current = graph.snapshot().workloads[0]
        fabric._finish_chat_resource_operation(graph, workload_id=current.workload_id,
            lease_id=current.lease_id, fencing_token=current.fencing_token,
            succeeded=False, failure_reason="undispatched_probe_settled")
    _clear(scenario.broker)
