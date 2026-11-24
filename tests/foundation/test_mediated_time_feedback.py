"""Saved time allowances reach models without changing replayed requests."""
from dataclasses import replace
from threading import Event

import pytest

from agent_rocko.mediated_model_tools import CURRENT_CONTEXT_VERSION, POLICY_EVENT, MediatedModelToolApprovalPending
from agent_rocko.model_cancellation import CombinedCancellationSignal
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_task_budget import NS, _approve, _compose, _events, _one, _request, clock as clock
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider


class Deadline:
    def __init__(self, deadline):
        self.deadline_unix_ns = deadline

    def is_set(self):
        return False


def _cue(request):
    return next(message.content for message in request.messages
                if message.content.startswith('Host execution limits:'))


def test_time_feedback_survives_approval_pause_and_reconstruction(tmp_path, clock):
    env = _environment(tmp_path)
    writes = []

    def write(_context, arguments):
        clock.advance(17 * NS)
        writes.append(arguments['value'])
        return {'accepted': arguments['value']}

    registry = _fixture_registry(write, effect='workspace_write')
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('time-write', 'fixture_operation', {'value': 5}),)),
        ('Complete.', ()),
    ])
    original = _compose(env, provider, registry)
    parent = CombinedCancellationSignal(Event(), Deadline(clock.wall + 120 * NS))
    with pytest.raises(MediatedModelToolApprovalPending) as waiting:
        original.runner.run(_request(), cancellation=parent)
    assert 'model phase 300s; enclosing work 120s' in _cue(provider.requests[0])
    clock.advance(11 * NS)
    _approve(env, original, waiting.value.invocation)
    # Reconstruction has a different caller signal and a later wall time.
    # It must retain the exact first request and the saved enclosing limit.
    outcome = _compose(env, provider, registry, seconds=900).runner.run(_request(), cancellation=Event())
    assert 'model phase 272s; enclosing work 92s' in _cue(provider.requests[1])
    assert writes == [5] and len(provider.requests) == 2
    clock.advance(1000 * NS)
    assert _compose(env, provider, registry).runner.run(_request()) == replace(outcome, replayed=True)
    assert writes == [5] and len(provider.requests) == 2


def test_time_feedback_with_no_declared_parent_deadline(tmp_path, clock):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('Complete.', ())])
    _compose(env, provider, seconds=12.75).runner.run(_request())
    assert 'model phase 12s' in _cue(provider.requests[0])
    assert 'enclosing work' not in _cue(provider.requests[0])
    cue = _cue(provider.requests[0])
    assert 'last saved step' in cue
    assert 'For owner chat, an authorized background workflow may finish after this turn ends' in cue
    assert 'Enqueue it before this turn expires' in cue
    assert 'workflow and root/ancestor deadlines' in cue
    assert 'No deadline or permission is extended' in cue
    marker = _one(_events(env), POLICY_EVENT)
    assert marker.payload['run_limits']['feedback_version'] == 10  # tfix1: the current feedback version is 10
    budget = _one(_events(env), 'mediated_model_turn.budget_started').payload
    assert budget['duration_ns'] == 12_750_000_000
    assert budget['deadline_ns'] == budget['started_at_ns'] + budget['duration_ns']


@pytest.mark.parametrize('feedback_version', [1, 2, 3])
def test_saved_feedback_remains_byte_compatible(tmp_path, clock, feedback_version):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('old-time-write', 'fixture_operation', {'value': 1}),)),
        ('Complete.', ()),
    ])
    registry = _fixture_registry(lambda _context, args: args, effect='workspace_write')
    original = _compose(env, provider, registry)

    def old_policy(run_id, request_hash):
        runner = original.runner
        runner._append(run_id, suffix='context-policy', event_type=POLICY_EVENT, payload={
            **runner._budget_binding(request_hash),
            'workload_id': runner.workload.workload_id,
            'workload_attempt': runner.workload.workload_attempt,
            'context_version': CURRENT_CONTEXT_VERSION,
            **({'host_note_placement': 'system_prefix'} if feedback_version == 3 else {}),
            'run_limits': {'max_turns': 8, 'max_total_tool_calls': 64, 'feedback_version': feedback_version},
            'read_tool_definition_sha256': runner._context_read_definitions[CURRENT_CONTEXT_VERSION].definition_sha256,
        }, occurred_at_ns=clock.wall)
        return CURRENT_CONTEXT_VERSION

    original.runner._initialize_context_policy = old_policy
    with pytest.raises(MediatedModelToolApprovalPending) as waiting:
        original.runner.run(_request(), cancellation=Deadline(clock.wall + 100 * NS))
    _approve(env, original, waiting.value.invocation)
    outcome = _compose(env, provider, registry).runner.run(_request())
    assert outcome.final_result.content == 'Complete.'
    if feedback_version < 3:
        assert all('current model/tool turn' not in _cue(request) and 'For owner chat' not in _cue(request)
                   for request in provider.requests)
    if feedback_version == 1:
        assert all('last saved step' not in _cue(request) for request in provider.requests)
        assert 'parent_deadline_unix_ns' not in _one(_events(env), 'mediated_model_turn.budget_started').payload
    else:
        scope = 'current model/tool turn' if feedback_version == 3 else 'task'
        assert all(f'{scope} 300s; enclosing work 100s' in _cue(request) for request in provider.requests)
        assert 'parent_deadline_unix_ns' in _one(_events(env), 'mediated_model_turn.budget_started').payload
    assert _one(_events(env), POLICY_EVENT).payload['run_limits']['feedback_version'] == feedback_version


def test_composed_deadlines_expose_the_earliest_declared_unix_time():
    signal = CombinedCancellationSignal(Event(), Deadline(200),
        CombinedCancellationSignal(Deadline(100), Deadline(300)))
    assert signal.deadline_unix_ns == 100


@pytest.mark.parametrize('invalid', [True, -1, 1.5, '200'])
def test_invalid_declared_deadline_is_rejected(invalid):
    with pytest.raises(ValueError, match='deadline_unix_ns'):
        _ = CombinedCancellationSignal(Deadline(invalid)).deadline_unix_ns


def test_monotonic_service_deadline_does_not_masquerade_as_a_unix_deadline():
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    context = ApplicationServiceContext('time-cue', ApplicationPrincipal.internal('user', ('system:read',)),
        deadline_monotonic_ns=50, cancel_signal=Deadline(200))
    assert context.effective_cancellation.deadline_unix_ns == 200


def test_workflow_exposes_its_earliest_enclosing_deadline():
    from agent_rocko.orchestration_workflow import _Cancellation
    assert _Cancellation(None, Deadline(100), 200).deadline_unix_ns == 100


def test_nested_workflow_exposes_its_saved_root_deadline(tmp_path):
    from .test_nested_workflow import _NestedScenario
    scenario = _NestedScenario(tmp_path)
    nested = scenario.runtime.nested
    config = scenario.controller._journal('parent-workflow').snapshot()['config']
    assert nested.cancellation(config, Event()).deadline_unix_ns == nested.deadline(config)
