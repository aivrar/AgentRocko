"""A new user grant selects a finite profile before real resource admission."""
import hashlib
import json
import time

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.model_harness_runtime import HarnessChatToolTurnLimit, ModelHarnessRuntimeError
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization, _context_text, _POLICY_VERSION
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
from .test_task_execution_authorization import PROMPT, USER, grant, task  # noqa: F401


def user_input(authority, capsule, content=PROMPT, request_id='requirements-user', index=1):
    authority.store.append_command(command_id=f'user-profile-{index}', command={},
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id=request_id,
        events=(HarnessEventSpec('chat.user.message', {'content': content}),))


@pytest.mark.parametrize('version', [1, 17, 18, 19, 20, 21, 42, 43, 44, pytest.param(_POLICY_VERSION, id='current')])
def test_only_new_version_selects_larger_allowance_and_older_context_is_exact(task, monkeypatch, version):  # noqa: F811
    scenario, _, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    grant(task)
    capsule = scenario.fabric._chat_capsule('rocko')
    before = authority._records(capsule, 'requirements-user')
    assert authority.owner_chat_limits(capsule, 'requirements-user') == {}
    user_input(authority, capsule)
    expected = ({'max_turns': 48, 'max_total_tool_calls': 128, 'task_budget_seconds': 1740} if version >= 61 else
                {'max_turns': 24 if version >= 21 else 12, 'task_budget_seconds': 900} if version >= 19 and version not in {43, 44} else {})
    assert authority.owner_chat_limits(capsule, 'requirements-user') == expected
    assert authority._records(capsule, 'requirements-user') == before
    assert authority.context_suffix(capsule, 'requirements-user') == _context_text(2, version)


@pytest.mark.parametrize('case', ['absent', 'guided', 'notification', 'other_request', 'duplicate', 'changed'])
def test_profile_needs_exact_single_owner_user_input(task, case):  # noqa: F811
    scenario, _, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    if case == 'guided':
        authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
            options={'mode': 'approval_guided', 'max_effects': 0})
    elif case != 'absent':
        grant(task)
    if case == 'notification':
        authority.store.append_command(command_id='notification-profile', command={},
            stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
            operation_id=None, correlation_id='requirements-user',
            events=(HarnessEventSpec('chat.notification.message', {'content': PROMPT}),))
    else:
        user_input(authority, capsule, 'Changed input' if case == 'changed' else PROMPT,
            'another-request' if case == 'other_request' else 'requirements-user')
    if case == 'duplicate':
        user_input(authority, capsule, index=2)
    if case == 'changed':
        with pytest.raises(MediatedToolPermissionDenied, match='original request'):
            authority.owner_chat_limits(capsule, 'requirements-user')
    else:
        assert authority.owner_chat_limits(capsule, 'requirements-user') == {}


@pytest.mark.parametrize('version', [18, 19, 20, 21, pytest.param(_POLICY_VERSION, id='current')])
def test_real_chat_reserves_selected_turns_and_persists_budget_without_replenishing(tmp_path, monkeypatch, version):
    worker = _ToolExecutor([
        ('', (ModelToolCall(f'health-{index}', 'application_system_health', {'payload': {}}),))
        for index in range(17 if version >= 20 else 10)
    ] + [('Done.', ())] * 2)  # Source313a: a look-only turn is told once, so the answer is sent again.
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    # Scripted calls do not discover tools; advertise this already authorized fixture.
    monkeypatch.setattr(fabric, "_recent_chat_tool_ids", lambda *_: ["application.system.health"])
    governor = fabric.harness.runtime.resource_governor
    governor.lease_duration_ns = 1800 * 10**9
    runtime = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    authority = fabric.task_execution_authority = TaskExecutionAuthorization(runtime)
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    authority.grant(USER, capsule_id='rocko', request_id='owner-profile', prompt=PROMPT,
        options={'mode': 'full_auto', 'max_effects': 2})
    reserved = []
    original = governor.resource_request
    def record(*args, **kwargs):
        reserved.append(kwargs['additional_input_bytes'])
        return original(*args, **kwargs)
    monkeypatch.setattr(governor, 'resource_request', record)
    if version in {18, 20}:
        with pytest.raises(HarnessChatToolTurnLimit):
            fabric.chat(capsule_id='rocko', request_id='owner-profile', prompt=PROMPT)
        turns = 12 if version == 20 else 8
        assert len(worker.requests) == turns and len(calls) == turns - 1
    else:
        result = fabric.chat(capsule_id='rocko', request_id='owner-profile', prompt=PROMPT)
        # Source313a: the look-only turn is told once where a tool call can still follow. At version 19 the
        # answer comes on the turn before the last (12 turns), so it goes out with the host's sentence on top.
        from agent_rocko.owner_turn_record import NOTHING_RAN
        told = version != 19
        assert (result['result']['content'].startswith('Done.\n\nHost record for this turn:') if told
                else result['result']['content'] == NOTHING_RAN + '\n\nDone.')
        completed_calls = 17 if version >= 21 else 10
        assert len(worker.requests) == completed_calls + 1 + told and len(calls) == completed_calls
        authority.revoke(USER, capsule_id='rocko', request_id='owner-profile')
        assert fabric.chat(capsule_id='rocko', request_id='owner-profile', prompt=PROMPT)['replayed']
        assert len(worker.requests) == completed_calls + 1 + told and len(reserved) == 1
    from agent_rocko.mediated_model_tools import mediated_tool_schema_reservation_bytes
    turns, seconds = (48, 1740) if version >= 61 else (24, 900) if version >= 21 else (12, 900) if version in {19, 20} else (8, 300)
    assert reserved == [mediated_tool_schema_reservation_bytes(worker,
        max_output_tokens=worker.requests[0].max_output_tokens) * turns]
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', 'owner-profile')
    events = fabric._operation_authority(operation).event_store.read_stream(
        fabric._operation_authority(operation).stream_id)
    policy = [event for event in events if event.event_type == 'mediated_model_turn.context_policy']
    budget = [event for event in events if event.event_type == 'mediated_model_turn.budget_started']
    assert len(policy) == len(budget) == 1
    assert policy[0].payload['run_limits']['max_turns'] == turns
    assert policy[0].payload['run_limits']['max_total_tool_calls'] == (128 if version >= 61 else 64)
    assert budget[0].payload['duration_ns'] == seconds * 10**9
    assert budget[0].payload['deadline_ns'] - budget[0].payload['started_at_ns'] == seconds * 10**9
    assert broker.snapshot()['active_count'] == 0


def test_short_resource_lease_refuses_new_profile_and_releases_exact_admission(tmp_path):
    worker = _ToolExecutor([('Must not run.', ())])
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    runtime = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    authority = fabric.task_execution_authority = TaskExecutionAuthorization(runtime)
    authority.grant(USER, capsule_id='rocko', request_id='short-profile', prompt=PROMPT,
        options={'mode': 'full_auto', 'max_effects': 2})
    with pytest.raises(ModelHarnessRuntimeError) as failure:
        fabric.chat(capsule_id='rocko', request_id='short-profile', prompt=PROMPT)
    assert 'resource lease is shorter' in str(failure.value.__cause__)
    assert worker.requests == [] and calls == []
    assert broker.snapshot()['active_count'] == 0
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', 'short-profile')
    saved = fabric._operation_authority(operation).snapshot()
    assert saved.status == 'failed'
    assert all(workload.state == 'failed' for workload in saved.workloads)
    capsule = fabric._chat_capsule('rocko')
    grant = authority._records(capsule, 'short-profile')[0]
    assert grant.payload['prompt_sha256'] == hashlib.sha256(PROMPT.encode()).hexdigest()
    assert grant.payload['options']['max_effects'] == 2


@pytest.mark.parametrize('action', ['approve', 'cancel'])
def test_existing_control_paths_keep_exact_saved_profile_and_effect_permission(tmp_path, monkeypatch, action):
    worker = _ToolExecutor([
        ('', (ModelToolCall('guarded-write', 'application_fixture_write', {'payload': {}}),)),
        ('Finished.', ()),
    ])
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    # Scripted calls do not discover tools; advertise this already authorized fixture.
    monkeypatch.setattr(fabric, "_recent_chat_tool_ids", lambda *_: ["application.fixture.write"])
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    runtime = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    authority = fabric.task_execution_authority = TaskExecutionAuthorization(runtime)
    authority.grant(USER, capsule_id='rocko', request_id='control-profile', prompt=PROMPT,
        options={'mode': 'full_auto', 'max_effects': 2})
    request = dict(capsule_id='rocko', request_id='control-profile', prompt=PROMPT)
    waiting = fabric.chat(**request)
    assert waiting['status'] == 'waiting_approval' and calls == []
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', 'control-profile')
    graph = fabric._operation_authority(operation)
    before = [event for event in graph.event_store.read_stream(graph.stream_id)
        if event.event_type in {'mediated_model_turn.context_policy', 'mediated_model_turn.budget_started'}]
    original = authority.owner_chat_limits
    monkeypatch.setattr(authority, 'owner_chat_limits', lambda *_args:
        pytest.fail('request-less control selected new task limits'))
    if action == 'approve':
        pending = waiting['pause']['details']['tool']['pending']
        fabric.chat_tool_control(capsule_id='rocko', request_id='control-profile', action='approve',
            invocation_id=pending['invocation']['invocation_id'],
            expected_invocation_sha256=pending['invocation_sha256'],
            approval_id='explicit-fixture-approval', approved_by='user',
            expires_at_ns=time.time_ns() + 60 * 10**9)
        monkeypatch.setattr(authority, 'owner_chat_limits', original)
        assert fabric.chat(**request)['result']['content'].startswith('Finished.\n\nHost record for this turn:')
        assert len(calls) == 1
    else:
        assert fabric.cancel_chat(capsule_id='rocko', request_id='control-profile')['status'] == 'cancelled'
        assert calls == [] and len(worker.requests) == 1
    after = [event for event in graph.event_store.read_stream(graph.stream_id)
        if event.event_type in {'mediated_model_turn.context_policy', 'mediated_model_turn.budget_started'}]
    assert before == after and len(before) == 2
    assert broker.snapshot()['active_count'] == 0


LONG_LEASE = 1800 * 10**9


@pytest.mark.parametrize('case, expected', [('absent', True), ('guided', True), ('notification', False), ('other_request', False),
                                            ('duplicate', False), ('full_auto', False), ('old_full_auto', False), ('short_lease', False)])
def test_a_persons_plain_message_gets_the_owner_limits_and_nothing_else_does(task, monkeypatch, case, expected):  # noqa: F811
    scenario, _, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    if case == 'guided':
        authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
            options={'mode': 'approval_guided', 'max_effects': 0})
    if case in ('full_auto', 'old_full_auto'):
        if case == 'old_full_auto':
            monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', 43)
        grant(task)
    if case == 'notification':
        authority.store.append_command(command_id='notification-plain', command={},
            stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
            operation_id=None, correlation_id='requirements-user',
            events=(HarnessEventSpec('chat.notification.message', {'content': PROMPT}),))
    else:
        user_input(authority, capsule, PROMPT, 'another-request' if case == 'other_request' else 'requirements-user')
    if case == 'duplicate':
        user_input(authority, capsule, index=2)
    lease = 1739 * 10**9 if case == 'short_lease' else 1740 * 10**9
    assert authority.plain_chat_limits(capsule, 'requirements-user', lease_duration_ns=lease) == (
        {'max_turns': 48, 'max_total_tool_calls': 128, 'task_budget_seconds': 1740} if expected else {})


def _plain_chat(tmp_path, monkeypatch, worker, lease, *tools):
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    monkeypatch.setattr(fabric, "_recent_chat_tool_ids", lambda *_: list(tools))
    if lease is not None:
        fabric.harness.runtime.resource_governor.lease_duration_ns = lease
    runtime = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    authority = fabric.task_execution_authority = TaskExecutionAuthorization(runtime)
    return fabric, broker, calls, authority


def _saved_limits(fabric, request_id):
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', request_id)
    graph = fabric._operation_authority(operation)
    events = graph.event_store.read_stream(graph.stream_id)
    return ([event for event in events if event.event_type == 'mediated_model_turn.context_policy'],
            [event for event in events if event.event_type == 'mediated_model_turn.budget_started'])


def test_a_plain_chat_runs_past_the_old_limit_and_saves_the_new_one(tmp_path, monkeypatch):
    worker = _ToolExecutor([('', (ModelToolCall(f'health-{index}', 'application_system_health', {'payload': {}}),))
                            for index in range(12)] + [('Done.', ())] * 2)  # Source313a: a look-only turn is told once, so the answer is sent again.
    fabric, broker, calls, _ = _plain_chat(tmp_path, monkeypatch, worker, LONG_LEASE, 'application.system.health')
    result = fabric.chat(capsule_id='rocko', request_id='plain-long', prompt=PROMPT)
    assert result['result']['content'].startswith('Done.\n\nHost record for this turn:') and len(calls) == 12
    policy, budget = _saved_limits(fabric, 'plain-long')
    assert policy[0].payload['run_limits']['max_turns'] == 48
    assert policy[0].payload['run_limits']['max_total_tool_calls'] == 128
    assert budget[0].payload['duration_ns'] == 1740 * 10**9
    assert broker.snapshot()['active_count'] == 0


def test_a_short_lease_keeps_the_old_limit_instead_of_refusing_the_chat(tmp_path, monkeypatch):
    worker = _ToolExecutor([('', (ModelToolCall(f'health-{index}', 'application_system_health', {'payload': {}}),))
                            for index in range(10)] + [('Done.', ())])
    fabric, broker, calls, _ = _plain_chat(tmp_path, monkeypatch, worker, None, 'application.system.health')
    with pytest.raises(HarnessChatToolTurnLimit):
        fabric.chat(capsule_id='rocko', request_id='plain-short', prompt=PROMPT)
    assert len(worker.requests) == 8 and broker.snapshot()['active_count'] == 0


def test_a_plain_turn_saved_under_the_old_limits_keeps_them(tmp_path, monkeypatch):
    worker = _ToolExecutor([('', (ModelToolCall('guarded-write', 'application_fixture_write', {'payload': {}}),))]
                           + [('', (ModelToolCall(f'health-{index}', 'application_system_health', {'payload': {}}),))
                              for index in range(10)] + [('Finished.', ())])
    fabric, broker, calls, authority = _plain_chat(tmp_path, monkeypatch, worker, LONG_LEASE,
                                                   'application.fixture.write', 'application.system.health')
    original = authority.plain_chat_limits
    monkeypatch.setattr(authority, 'plain_chat_limits', lambda *_args, **_kwargs: {})
    request = dict(capsule_id='rocko', request_id='plain-saved', prompt=PROMPT)
    waiting = fabric.chat(**request)
    assert waiting['status'] == 'waiting_approval'
    before = _saved_limits(fabric, 'plain-saved')
    assert before[0][0].payload['run_limits']['max_turns'] == 8 and before[1][0].payload['duration_ns'] == 300 * 10**9
    monkeypatch.setattr(authority, 'plain_chat_limits', original)
    pending = waiting['pause']['details']['tool']['pending']
    fabric.chat_tool_control(capsule_id='rocko', request_id='plain-saved', action='approve',
        invocation_id=pending['invocation']['invocation_id'],
        expected_invocation_sha256=pending['invocation_sha256'],
        approval_id='explicit-fixture-approval', approved_by='user',
        expires_at_ns=time.time_ns() + 60 * 10**9)
    with pytest.raises(HarnessChatToolTurnLimit):
        fabric.chat(**request)
    assert _saved_limits(fabric, 'plain-saved') == before and len(worker.requests) == 8
    assert broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('version', [19, 21])
def test_new_owner_profile_is_not_inherited_by_workflow_notification(tmp_path, monkeypatch, version):
    from .test_workflow_full_auto_context import completed
    scenario, _, authority, notice = completed(tmp_path, monkeypatch, version=version)
    capsule = scenario.fabric._chat_capsule('rocko')
    assert authority.workflow_continuation_context(capsule, notice.request_id,
        scenario.workflow_id).startswith(_context_text(3, version))
    assert authority.owner_chat_limits(capsule, notice.request_id) == {}


def test_generic_composition_failure_terminalizes_saved_graph_without_model_call(tmp_path, monkeypatch):
    worker = _ToolExecutor([('Must not run.', ())])
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    def refuse(*_args, **_kwargs):
        raise ValueError('Exact constructor refusal')
    monkeypatch.setattr('agent_rocko.orchestrator_fabric.compose_mediated_harness_operation', refuse)
    with pytest.raises(ModelHarnessRuntimeError) as failure:
        fabric.chat(capsule_id='rocko', request_id='constructor-refusal', prompt='Check health.')
    assert isinstance(failure.value.__cause__, ValueError)
    assert str(failure.value.__cause__) == 'Exact constructor refusal'
    rows = [json.loads(line) for line in (tmp_path / 'logs/operations.jsonl').read_text().splitlines()]
    record = next(row for row in reversed(rows) if row['event_type'] == 'orchestrator.chat.failed')
    detail = json.loads(record['details']['failure_detail'])
    assert record['details']['error_type'] == 'ModelHarnessRuntimeError'
    assert detail == {'type': 'ValueError', 'message': 'Exact constructor refusal'}
    assert worker.requests == [] and calls == []
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', 'constructor-refusal')
    saved = fabric._operation_authority(operation).snapshot()
    assert saved.status == 'failed'
    assert all(workload.state == 'failed' for workload in saved.workloads)
    assert broker.snapshot()['active_count'] == 0


def test_owner_round_ceiling_does_not_change_worker_profiles():
    from types import SimpleNamespace
    from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner, mediated_model_turn_limit
    from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
    # These profiles control resource reservation and saved worker replay.
    for minor in range(82):
        version = f'2.{minor}.0'
        binding = SimpleNamespace(policy_id='agent-rocko.default', policy_version=version,
            phase='operation.repository-author.worker')
        expected = 12 if 34 <= minor <= 42 or minor >= 58 else 8
        assert mediated_model_turn_limit(binding) == expected
        binding.phase = 'operation.repository-inspector.worker'
        assert mediated_model_turn_limit(binding) == 8
        binding.phase = 'operation.repository-author.worker'
        binding.policy_id = 'another-policy'
        assert mediated_model_turn_limit(binding) == 8
    limits = {'max_turns': 24, 'max_total_tool_calls': 64, 'feedback_version': 3}
    assert MediatedModelToolTurnRunner._validated_run_limits(limits) == limits
    for field, value in [('max_turns', 49), ('max_total_tool_calls', 129)]:
        with pytest.raises(MediatedModelToolTurnIndeterminate):
            MediatedModelToolTurnRunner._validated_run_limits({**limits, field: value})
