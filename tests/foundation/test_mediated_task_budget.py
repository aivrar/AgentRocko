from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
from agent_rocko.mediated_model_tools import (
    MediatedModelToolApprovalPending,
    MediatedModelToolTurnIndeterminate,
    MediatedModelToolWorkload,
)
from agent_rocko.mediated_tool_execution import (
    MediatedToolApproval,
    MediatedToolExecutionError,
    default_mediated_tool_registry,
)
from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
)
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import (
    _ScriptedProvider,
    _environment,
    _executor,
    _fixture_registry,
)


# Behavioral regressions use the real graph, durable events, broker, and executor.
# Provider progress assertions distinguish cancellation from an observed result.
# These corrections require external execution; native transport and clock edge
# regressions remain separate work.
NS = 1_000_000_000
_DEFAULT = object()


class _Clock:
    def __init__(self):
        self.wall = time.time_ns()
        self.monotonic = time.monotonic_ns()

    def time_ns(self):
        return self.wall

    def monotonic_ns(self):
        return self.monotonic

    def advance(self, nanoseconds):
        assert nanoseconds >= 0
        self.wall += nanoseconds
        self.monotonic += nanoseconds


@pytest.fixture
def clock(monkeypatch):
    value = _Clock()
    # Patch before creating any durable events. An executor-only fake clock can
    # otherwise lag the event store and accidentally test rollback instead.
    monkeypatch.setattr(time, 'time_ns', value.time_ns)
    monkeypatch.setattr(time, 'monotonic_ns', value.monotonic_ns)
    return value


def _compose(environment, provider, registry=None, *, seconds=_DEFAULT):
    options = {} if seconds is _DEFAULT else {'task_budget_seconds': seconds}
    return compose_mediated_harness_operation(
        provider,
        environment.graph,
        environment.broker,
        environment.binding,
        MediatedModelToolWorkload(
            'operation-tool-1',
            'tool-workload-1',
            1,
            environment.lease_id,
            environment.fencing_token,
        ),
        workspace_root=environment.root,
        registry=default_mediated_tool_registry() if registry is None else registry,
        max_turns=8,
        **options,
    )


def _request(text='Execute the fixture.'):
    return ModelRequest(
        'model-task-budget-regression',
        (ModelMessage('user', text),),
        stream=False,
    )


def _events(environment):
    return environment.event_store.read_correlation(
        environment.graph.stream_id,
        'model-tools/model-task-budget-regression',
    )


def _of_type(events, event_type):
    return tuple(event for event in events if event.event_type == event_type)


def _one(events, event_type):
    matches = _of_type(events, event_type)
    assert len(matches) == 1, (event_type, matches)
    return matches[0]


def _assert_timeout(environment):
    events = _events(environment)
    _one(events, 'mediated_model_turn.budget_started')
    timeout = _one(events, 'mediated_model_turn.task_timeout')
    assert timeout.payload['error_code'] == 'task_timeout'
    assert timeout.payload['reason'] == 'deadline_exhausted'
    assert not _of_type(events, 'mediated_model_turn.completed')
    return events


def _assert_model_activity(events, status, *, error_code=None):
    assert events
    assert [event.sequence for event in events] == list(range(1, len(events) + 1))
    activities = [
        event.activity for event in events
        if event.activity is not None and event.activity['kind'] == 'model'
    ]
    terminal = [
        activity for activity in activities
        if activity['status'] in ('completed', 'failed')
    ]
    assert len(terminal) == 1
    assert terminal[0]['status'] == status
    if error_code is not None:
        detail = json.loads(terminal[0]['detail'])
        assert detail['error_code'] == error_code


def _approve(environment, composition, invocation):
    now = time.time_ns()
    approval = MediatedToolApproval(
        'approval-budget-fixture',
        invocation.invocation_sha256,
        'operator-test',
        now - 1_000_000,
        now + 30 * NS,
    )
    composition.executor.approve(invocation, environment.binding, approval)
    return approval


class _AdvancingProvider(_ScriptedProvider):
    def __init__(self, route, responses, clock, advances):
        super().__init__(route, responses)
        self.clock = clock
        self.advances = iter(advances)
        self.signals = []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        assert cancellation is not None
        self.signals.append(cancellation)
        self.clock.advance(next(self.advances))
        # Deliberately return an observed result even if the deadline elapsed.
        return super().execute(
            request, cancellation=cancellation, on_stream_event=on_stream_event
        )


@pytest.mark.parametrize('seconds', [True, False, None, '3', 0, 0.999, 86401, float('nan'), float('inf'), -float('inf')])
def test_composer_rejects_invalid_task_budget(tmp_path: Path, clock, seconds):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [])
    with pytest.raises(ValueError, match='task_budget_seconds'):
        _compose(environment, provider, seconds=seconds)
    assert provider.requests == []
    assert not _of_type(_events(environment), 'mediated_model_turn.budget_started')


@pytest.mark.parametrize('seconds, duration', [(_DEFAULT, 300 * NS), (1, NS), (1.25, 1_250_000_000), (900, 900 * NS)])
def test_budget_persists_validated_duration_and_request_identity(tmp_path: Path, clock, seconds, duration):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [('Finished.', ())])
    composition = _compose(environment, provider, seconds=seconds)
    outcome = composition.runner.run(_request())
    assert outcome.final_result.content == 'Finished.'
    budget = _one(_events(environment), 'mediated_model_turn.budget_started').payload
    assert budget['duration_ns'] == duration
    assert budget['started_at_ns'] == clock.wall
    assert budget['deadline_ns'] == clock.wall + duration
    for field in ('base_request_sha256', 'catalog_sha256', 'routing_receipt_sha256'):
        digest = budget[field]
        assert isinstance(digest, str)
        assert len(digest) == 64
        assert set(digest) <= set('0123456789abcdef')
    assert 'schema_version' in budget


def test_model_and_tool_time_share_one_budget_and_stop_next_dispatch(tmp_path: Path, clock):
    environment = _environment(tmp_path)
    calls = []
    signals = []

    def handler(context, arguments):
        calls.append(arguments['value'])
        signals.append(context.cancellation)
        assert context.cancellation is not None
        assert not context.cancellation.is_set()
        clock.advance(400_000_000)
        return {'accepted': arguments['value']}

    provider = _AdvancingProvider(
        environment.binding.route,
        [('', (
            ModelToolCall('first-budget-call', 'fixture_operation', {'value': 1}),
            ModelToolCall('second-budget-call', 'fixture_operation', {'value': 2}),
        )), ('Must not run.', ())],
        clock,
        [700_000_000, 0],
    )
    composition = _compose(environment, provider, _fixture_registry(handler), seconds=1)
    request = _request()
    with pytest.raises(ModelProviderError):
        composition.runner.run(request)
    assert calls == [1]
    assert len(provider.requests) == 1
    assert signals[0] is provider.signals[0]
    assert signals[0].is_set()
    _assert_timeout(environment)
    with pytest.raises(ModelProviderError):
        composition.runner.run(request)
    assert calls == [1]
    assert len(provider.requests) == 1
    _assert_timeout(environment)


@pytest.mark.parametrize('explicit_cancel', [False, True])
def test_cooperative_provider_stop_distinguishes_budget_from_user_cancel(tmp_path: Path, clock, explicit_cancel):
    environment = _environment(tmp_path)
    explicit = threading.Event()

    class Provider(_ScriptedProvider):
        def execute(self, request, *, cancellation=None, on_stream_event=None):
            self.requests.append(request)
            assert cancellation is not None
            assert not cancellation.is_set()
            clock.advance(NS)
            if explicit_cancel:
                explicit.set()
            assert cancellation.is_set()
            raise ModelExecutionCancelled()

    provider = Provider(environment.binding.route, [])
    composition = _compose(environment, provider, seconds=1)
    request = replace(_request(), stream=True)
    progress = []
    if explicit_cancel:
        with pytest.raises(ModelExecutionCancelled):
            composition.runner.run(
                request, cancellation=explicit, on_stream_event=progress.append
            )
        events = _events(environment)
        assert not _of_type(events, 'mediated_model_turn.task_timeout')
        assert not _of_type(events, 'mediated_model_turn.completed')
        expected_code = 'cancelled'
    else:
        with pytest.raises(ModelProviderError) as stopped:
            composition.runner.run(
                request, cancellation=explicit, on_stream_event=progress.append
            )
        assert not isinstance(stopped.value, ModelExecutionCancelled)
        events = _assert_timeout(environment)
        expected_code = 'task_timeout'
    failed = _one(events, 'mediated_model_turn.model_failed')
    assert failed.payload['error_code'] == expected_code
    assert not _of_type(events, 'mediated_model_turn.model_observed')
    _assert_model_activity(progress, 'failed', error_code=expected_code)
    assert len(provider.requests) == 1


def test_result_observed_after_expiry_is_recorded_without_final_success(tmp_path: Path, clock):
    environment = _environment(tmp_path)
    provider = _AdvancingProvider(
        environment.binding.route,
        [('Observed but too late.', ())],
        clock,
        [NS],
    )
    composition = _compose(environment, provider, seconds=1)
    progress = []
    with pytest.raises(ModelProviderError):
        composition.runner.run(
            replace(_request(), stream=True), on_stream_event=progress.append
        )
    events = _assert_timeout(environment)
    observed = _one(events, 'mediated_model_turn.model_observed')
    timeout = _one(events, 'mediated_model_turn.task_timeout')
    assert events.index(observed) < events.index(timeout)
    assert not _of_type(events, 'mediated_model_turn.model_failed')
    _assert_model_activity(progress, 'completed')
    assert any(event.event_type == 'content.delta' for event in progress)
    resource_events = [event['event_type'] for event in environment.broker.events()]
    assert resource_events.count('activity_bound') == 1
    assert resource_events.count('activity_stopped') == 1
    assert len(provider.requests) == 1


def test_successful_effect_crossing_deadline_keeps_receipt_and_never_reexecutes(tmp_path: Path, clock):
    environment = _environment(tmp_path)
    calls = []

    def handler(context, arguments):
        assert not context.cancellation.is_set()
        calls.append(arguments['value'])
        clock.advance(NS)
        return {'accepted': arguments['value']}

    registry = _fixture_registry(handler, effect='workspace_write')
    provider = _ScriptedProvider(
        environment.binding.route,
        [('', (ModelToolCall('effect-budget-call', 'fixture_operation', {'value': 5}),)),
         ('Must not run.', ())],
    )
    composition = _compose(environment, provider, registry, seconds=1)
    request = _request()
    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        composition.runner.run(request)
    invocation = pending.value.invocation
    approval = _approve(environment, composition, invocation)
    with pytest.raises(ModelProviderError):
        composition.runner.run(request)
    assert calls == [5]
    assert len(provider.requests) == 1
    _assert_timeout(environment)
    receipt = composition.executor.terminal_receipt(invocation.invocation_id)
    assert receipt is not None
    assert receipt.status == 'succeeded'
    assert receipt.error_code is None
    assert receipt.approval_id == approval.approval_id
    assert receipt.result_artifact is not None
    assert receipt.replayed is True

    reconstructed = _compose(environment, provider, registry, seconds=900)
    with pytest.raises(ModelProviderError):
        reconstructed.runner.run(request)
    assert calls == [5]
    assert len(provider.requests) == 1

    # A receipt lookup through the real executor returns the already-recorded
    # effect result. The handler must not run again, even with cancellation set.
    cancelled = threading.Event()
    cancelled.set()
    receipt_replay = reconstructed.executor.execute(
        invocation, environment.binding, cancellation=cancelled
    )
    assert receipt_replay.result == {'accepted': 5}
    assert calls == [5]
    assert len(provider.requests) == 1
    assert reconstructed.executor.terminal_receipt(invocation.invocation_id) == receipt
    _assert_timeout(environment)


@pytest.mark.parametrize('elapsed', [NS, 2 * NS])
def test_approval_wait_and_reconstructed_config_cannot_replenish_budget(tmp_path: Path, clock, elapsed):
    environment = _environment(tmp_path)
    calls = []

    def handler(_context, arguments):
        calls.append(arguments['value'])
        return {'accepted': arguments['value']}

    registry = _fixture_registry(handler, effect='workspace_write')
    provider = _ScriptedProvider(
        environment.binding.route,
        [('', (ModelToolCall('waiting-budget-call', 'fixture_operation', {'value': 5}),)),
         ('Must not run.', ())],
    )
    composition = _compose(environment, provider, registry, seconds=1)
    request = _request()
    original_deadline = clock.wall + NS
    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        composition.runner.run(request)
    assert calls == []
    clock.advance(elapsed)
    _approve(environment, composition, pending.value.invocation)
    reconstructed = _compose(environment, provider, registry, seconds=900)
    with pytest.raises(ModelProviderError):
        reconstructed.runner.run(request)
    assert calls == []
    assert len(provider.requests) == 1
    events = _assert_timeout(environment)
    budget = _one(events, 'mediated_model_turn.budget_started').payload
    assert budget['duration_ns'] == NS
    assert budget['deadline_ns'] == original_deadline


def test_completed_outcome_replays_after_expiry_without_loading_new_budget(tmp_path: Path, clock):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [('Completed in time.', ())])
    composition = _compose(environment, provider, seconds=1)
    request = _request()
    outcome = composition.runner.run(request)
    assert not outcome.replayed
    clock.advance(2 * NS)
    reconstructed = _compose(environment, provider, seconds=900)
    replay = reconstructed.runner.run(request)
    assert replay.replayed
    assert replay.transcript_sha256 == outcome.transcript_sha256
    assert replay.final_result.content == 'Completed in time.'
    assert len(provider.requests) == 1
    events = _events(environment)
    _one(events, 'mediated_model_turn.completed')
    assert not _of_type(events, 'mediated_model_turn.task_timeout')
    budget = _one(events, 'mediated_model_turn.budget_started').payload
    assert budget['duration_ns'] == NS


def test_changed_exact_request_is_rejected_on_approval_resume(tmp_path: Path, clock):
    environment = _environment(tmp_path)
    calls = []

    def handler(_context, arguments):
        calls.append(arguments['value'])
        return {'accepted': arguments['value']}

    registry = _fixture_registry(handler, effect='workspace_write')
    provider = _ScriptedProvider(
        environment.binding.route,
        [('', (ModelToolCall('identity-budget-call', 'fixture_operation', {'value': 5}),)),
         ('Original request completed.', ())],
    )
    composition = _compose(environment, provider, registry, seconds=5)
    original = _request()
    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        composition.runner.run(original)
    _approve(environment, composition, pending.value.invocation)
    reconstructed = _compose(environment, provider, registry, seconds=900)
    with pytest.raises(MediatedModelToolTurnIndeterminate):
        reconstructed.runner.run(_request('A different instruction under the same request ID.'))
    assert calls == []
    assert len(provider.requests) == 1
    assert not _of_type(_events(environment), 'mediated_model_turn.completed')
    outcome = reconstructed.runner.run(original)
    assert outcome.final_result.content == 'Original request completed.'
    assert calls == [5]
    assert len(provider.requests) == 2


@pytest.mark.parametrize('effect', ['read_only', 'workspace_write'])
def test_precancelled_fresh_tool_never_reaches_approval_or_preparation(tmp_path: Path, clock, effect):
    environment = _environment(tmp_path)
    calls = []

    def handler(_context, arguments):
        calls.append(arguments['value'])
        return {'accepted': arguments['value']}

    executor = _executor(environment, _fixture_registry(handler, effect=effect))
    cancelled = threading.Event()
    cancelled.set()
    invocation_id = 'precancelled-budget-tool'
    with pytest.raises(ModelExecutionCancelled):
        executor.execute(
            environment.invocation(
                invocation_id,
                tool_id='fixture.operation',
                arguments={'value': 5},
            ),
            environment.binding,
            cancellation=cancelled,
        )
    assert calls == []
    assert executor.events_for_invocation(invocation_id) == ()
    assert executor.terminal_receipt(invocation_id) is None


def test_cancellation_after_real_preparation_records_failure_without_handler(tmp_path: Path, clock, monkeypatch):
    environment = _environment(tmp_path)
    calls = []
    cancelled = threading.Event()

    def handler(_context, arguments):
        calls.append(arguments['value'])
        return {'accepted': arguments['value']}

    executor = _executor(environment, _fixture_registry(handler))
    real_append = executor._append
    prepared_observed = []
    invocation_id = 'preparation-race-budget-tool'

    def append(*args, **kwargs):
        event = real_append(*args, **kwargs)
        if event.event_type == 'mediated_tool.prepared':
            # Set cancellation only after the actual durable preparation.
            assert event in executor.events_for_invocation(invocation_id)
            prepared_observed.append(event.event_hash)
            cancelled.set()
        return event

    monkeypatch.setattr(executor, '_append', append)
    with pytest.raises(MediatedToolExecutionError) as stopped:
        executor.execute(
            environment.invocation(
                invocation_id,
                tool_id='fixture.operation',
                arguments={'value': 5},
            ),
            environment.binding,
            cancellation=cancelled,
        )
    assert stopped.value.code == 'cancelled'
    assert isinstance(stopped.value.__cause__, ModelExecutionCancelled)
    assert stopped.value.receipt is not None
    assert stopped.value.receipt.status == 'failed'
    assert stopped.value.receipt.error_code == 'cancelled'
    assert len(prepared_observed) == 1
    assert calls == []
    events = executor.events_for_invocation(invocation_id)
    assert [event.event_type for event in events] == [
        'mediated_tool.prepared', 'mediated_tool.failed',
    ]
    assert events[0].event_hash == prepared_observed[0]
    receipt = executor.terminal_receipt(invocation_id)
    assert receipt is not None
    assert receipt.status == 'failed'
    assert receipt.error_code == 'cancelled'
    assert receipt.result_artifact is None
    assert receipt.replayed is True
