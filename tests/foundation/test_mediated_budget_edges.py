from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

import agent_rocko.native_cli_provider as native
from agent_rocko.mediated_model_tools import _TaskBudget
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_task_budget import (
    NS,
    clock as clock,
    _compose,
    _request,
    _events,
    _one,
    _of_type,
    _assert_timeout,
)
from .test_mediated_tool_execution import (
    _environment,
    _ScriptedProvider,
    _fixture_registry,
)


# These tests require external execution. The controlled subprocess exercises
# native cancellation and cleanup, not application API routing. Legacy prepared
# event migration is intentionally left to the existing crash regressions until
# its exact preparation payload and request-hash contract are supplied.


def _attached_budget(clock, explicit=None, *, duration=NS):
    return _TaskBudget(
        explicit,
        clock.time_ns,
        deadline_ns=clock.wall + duration,
        observed_wall_ns=clock.wall,
        attached_wall_ns=clock.wall,
        attached_monotonic_ns=clock.monotonic,
    )


def _assert_budget_error(budget, reason):
    with pytest.raises(ModelProviderError) as stopped:
        budget.check()
    assert not isinstance(stopped.value, ModelExecutionCancelled)
    assert stopped.value.code == 'task_timeout'
    assert budget.reason == reason


def _tool_failure(progress, code):
    assert progress
    assert [event.sequence for event in progress] == list(range(1, len(progress) + 1))
    activities = [
        event.activity for event in progress
        if event.activity is not None and event.activity['kind'] == 'tool'
    ]
    terminal = [
        activity for activity in activities
        if activity['status'] in ('completed', 'failed')
    ]
    assert len(terminal) == 1
    assert terminal[0]['status'] == 'failed'
    assert json.loads(terminal[0]['detail'])['error_code'] == code
    assert all(activity['status'] != 'waiting' for activity in activities)
    return terminal[0]


def test_real_native_child_stops_at_task_budget_and_cleans_up(tmp_path, monkeypatch):
    # Do not request the fake clock fixture: both deadline bounds are real here.
    started_wall = time.time_ns()
    started_mono = time.monotonic_ns()
    budget = _TaskBudget(
        None,
        time.time_ns,
        deadline_ns=started_wall + 3 * NS,
        observed_wall_ns=started_wall,
        attached_wall_ns=started_wall,
        attached_monotonic_ns=started_mono,
    )
    children = []
    original_popen = subprocess.Popen

    def capture_popen(*args, **kwargs):
        child = original_popen(*args, **kwargs)
        command = args[0] if args else kwargs['args']
        if isinstance(command, (list, tuple)) and command and command[0] == sys.executable:
            children.append(child)
            assert not kwargs.get('shell', False)
        return child

    monkeypatch.setattr(subprocess, 'Popen', capture_popen)
    try:
        with pytest.raises(ModelExecutionCancelled):
            native._run_bounded_process(
                [sys.executable, '-I', '-c', 'import time; time.sleep(30)'],
                stdin_bytes=b'',
                cwd=tmp_path,
                environment=os.environ.copy(),
                timeout_seconds=30,
                cancellation=budget,
            )
        elapsed = (time.monotonic_ns() - started_mono) / NS
        _assert_budget_error(budget, 'deadline_exhausted')
        assert len(children) == 1
        child = children[0]
        assert child.poll() is not None
        assert not any(
            thread.is_alive() and thread.name.startswith(f'ar-native-cli-{child.pid}-')
            for thread in threading.enumerate()
        )
        assert elapsed < 12
    finally:
        # Cleanup on assertion or implementation failure must not leave the
        # controlled sleeping child alive. Assertions above precede this fallback.
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
            for pipe in (child.stdin, child.stdout, child.stderr):
                if pipe is not None and not pipe.closed:
                    pipe.close()
            for thread in threading.enumerate():
                if thread.name.startswith(f'ar-native-cli-{child.pid}-'):
                    thread.join(timeout=2)


def test_concurrent_budget_polling_serializes_delayed_clock_sample(clock):
    first_sampled = threading.Event()
    sample_lock = threading.Lock()
    sample_count = 0
    base = clock.wall

    def sampled_clock():
        nonlocal sample_count
        with sample_lock:
            sample_count += 1
            ordinal = sample_count
            sample = base + ordinal
        if ordinal == 1:
            first_sampled.set()
            # Without serialized observation, later samples can update the high
            # water mark before this older sample returns. No barrier is placed
            # inside the budget's observation lock.
            time.sleep(0.05)
        return sample

    budget = _TaskBudget(
        None,
        sampled_clock,
        deadline_ns=base + NS,
        observed_wall_ns=base,
        attached_wall_ns=base,
        attached_monotonic_ns=clock.monotonic,
    )
    with ThreadPoolExecutor(max_workers=8) as pool:
        first = pool.submit(budget.is_set)
        assert first_sampled.wait(timeout=2)
        rest = [pool.submit(budget.is_set) for _ in range(31)]
        results = [future.result(timeout=2) for future in [first, *rest]]
    assert results == [False] * 32
    assert sample_count == 32
    assert budget.wall_high_water_ns == base + 32
    assert budget.reason is None
    budget.check()
    assert budget.reason is None


@pytest.mark.parametrize('reattach', [False, True], ids=['attached', 'reattached'])
def test_wall_rollback_latches_and_explicit_cancellation_wins(clock, reattach):
    explicit = threading.Event()
    budget = _attached_budget(clock, explicit)
    deadline = budget.deadline_ns
    clock.advance(NS // 4)
    assert not budget.is_set()
    retained_wall = budget.wall_high_water_ns
    clock.wall -= NS // 8
    if reattach:
        budget = _TaskBudget(
            explicit,
            clock.time_ns,
            deadline_ns=deadline,
            observed_wall_ns=retained_wall,
            attached_wall_ns=clock.wall,
            attached_monotonic_ns=clock.monotonic,
        )
    assert budget.is_set()
    _assert_budget_error(budget, 'clock_rollback')
    assert budget.deadline_ns == deadline
    assert budget.wall_high_water_ns == retained_wall

    # Recovery of wall time cannot erase an already-observed rollback.
    clock.wall = retained_wall
    _assert_budget_error(budget, 'clock_rollback')
    explicit.set()
    with pytest.raises(ModelExecutionCancelled):
        budget.check()
    assert budget.reason == 'clock_rollback'


def test_monotonic_deadline_expires_while_wall_clock_stands_still(clock):
    budget = _attached_budget(clock)
    wall = clock.wall
    clock.monotonic += NS - 1
    assert not budget.is_set()
    clock.monotonic += 1
    assert clock.wall == wall
    assert clock.wall < budget.deadline_ns
    assert budget.is_set()
    _assert_budget_error(budget, 'deadline_exhausted')


@pytest.mark.parametrize('explicit_cancel', [False, True], ids=['budget', 'explicit'])
def test_runner_preparation_race_preserves_receipt_and_truthful_progress(
    tmp_path, clock, monkeypatch, explicit_cancel,
):
    environment = _environment(tmp_path)
    explicit = threading.Event()
    calls = []

    def handler(_context, arguments):
        calls.append(arguments['value'])
        return {'accepted': arguments['value']}

    provider = _ScriptedProvider(
        environment.binding.route,
        [('', (ModelToolCall('edge-prepared', 'fixture_operation', {'value': 5}),)),
         ('Must not run.', ())],
    )
    composition = _compose(environment, provider, _fixture_registry(handler), seconds=1)
    executor = composition.executor
    original_append = executor._append
    prepared = []

    def append(invocation, **kwargs):
        event = original_append(invocation, **kwargs)
        if event.event_type == 'mediated_tool.prepared':
            assert event in executor.events_for_invocation(invocation.invocation_id)
            prepared.append((invocation.invocation_id, event.event_hash))
            clock.advance(NS)
            if explicit_cancel:
                explicit.set()
        return event

    monkeypatch.setattr(executor, '_append', append)
    progress = []
    request = replace(_request(), stream=True)
    if explicit_cancel:
        with pytest.raises(ModelExecutionCancelled):
            composition.runner.run(
                request, cancellation=explicit, on_stream_event=progress.append,
            )
        code = 'cancelled'
    else:
        with pytest.raises(ModelProviderError) as stopped:
            composition.runner.run(
                request, cancellation=explicit, on_stream_event=progress.append,
            )
        assert not isinstance(stopped.value, ModelExecutionCancelled)
        assert stopped.value.code == 'task_timeout'
        code = 'task_timeout'

    assert calls == []
    assert len(provider.requests) == 1
    assert len(prepared) == 1
    invocation_id, prepared_hash = prepared[0]
    tool_events = executor.events_for_invocation(invocation_id)
    assert [event.event_type for event in tool_events] == [
        'mediated_tool.prepared', 'mediated_tool.failed',
    ]
    assert tool_events[0].event_hash == prepared_hash
    receipt = executor.terminal_receipt(invocation_id)
    assert receipt is not None
    assert receipt.status == 'failed'
    assert receipt.error_code == 'cancelled'
    assert receipt.result_artifact is None
    assert receipt.terminal_event_hash == tool_events[-1].event_hash
    activity = _tool_failure(progress, code)
    assert json.loads(activity['detail'])['receipt'] == receipt.terminal_event_hash

    events = _events(environment)
    _one(events, 'mediated_model_turn.budget_started')
    _one(events, 'mediated_model_turn.model_observed')
    assert not _of_type(events, 'mediated_model_turn.completed')
    if explicit_cancel:
        assert not _of_type(events, 'mediated_model_turn.task_timeout')
    else:
        _assert_timeout(environment)


def test_deadline_after_durable_approval_required_emits_failure_without_waiting(
    tmp_path, clock, monkeypatch,
):
    environment = _environment(tmp_path)
    calls = []

    def handler(_context, arguments):
        calls.append(arguments['value'])
        return {'accepted': arguments['value']}

    provider = _ScriptedProvider(
        environment.binding.route,
        [('', (ModelToolCall('edge-approval', 'fixture_operation', {'value': 5}),)),
         ('Must not run.', ())],
    )
    composition = _compose(
        environment, provider,
        _fixture_registry(handler, effect='workspace_write'), seconds=1,
    )
    executor = composition.executor
    original_append = executor._append
    approvals = []

    def append(invocation, **kwargs):
        event = original_append(invocation, **kwargs)
        if event.event_type == 'mediated_tool.approval_required':
            assert event in executor.events_for_invocation(invocation.invocation_id)
            approvals.append((invocation.invocation_id, event.event_hash))
            clock.advance(NS)
        return event

    monkeypatch.setattr(executor, '_append', append)
    progress = []
    with pytest.raises(ModelProviderError) as stopped:
        composition.runner.run(
            replace(_request(), stream=True), on_stream_event=progress.append,
        )
    assert not isinstance(stopped.value, ModelExecutionCancelled)
    assert stopped.value.code == 'task_timeout'
    assert calls == []
    assert len(provider.requests) == 1
    assert len(approvals) == 1
    invocation_id, approval_hash = approvals[0]
    tool_events = executor.events_for_invocation(invocation_id)
    assert [event.event_type for event in tool_events] == [
        'mediated_tool.approval_required',
    ]
    assert tool_events[0].event_hash == approval_hash
    assert executor.terminal_receipt(invocation_id) is None
    _tool_failure(progress, 'task_timeout')
    events = _assert_timeout(environment)
    _one(events, 'mediated_model_turn.model_observed')
