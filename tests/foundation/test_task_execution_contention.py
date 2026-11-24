"""Parallel effects share one finite durable grant without transient lock failure."""
# ruff: noqa: F811 -- imported pytest fixture intentionally names test parameters
from concurrent.futures import ThreadPoolExecutor
from threading import Event, current_thread
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from . import test_task_execution_authorization as support
from .test_task_execution_authorization import task  # noqa: F401
from .test_workflow_task_requirements import create_from_user


@pytest.mark.parametrize('case', ['two_effects', 'last_slot', 'revalidate', 'revoked'])
def test_parallel_grant_access_is_serialized_without_renewing_permission(task, monkeypatch, case):
    scenario, runtime, authority = task
    support.grant(task, maximum=1 if case == 'last_slot' else 2)
    create_from_user(scenario, runtime, support.PROMPT)
    original = scenario.worker.reply
    results = []

    def worker(document):
        if document['assignment']['workload_id'] != 'wa':
            return original(document)
        first = support.invocation(scenario, document, nonce='first')
        second = support.invocation(scenario, document, nonce='second')
        previous = authority.authorize(second) if case in {'revalidate', 'revoked'} else None
        held, contended, release = Event(), Event(), Event()
        correlation = authority._correlation('rocko', 'requirements-user')
        read = authority._records
        acquire = authority.store.acquire_execution_lease

        def blocked_records(*args):
            if current_thread().name.startswith('holder') and not held.is_set():
                held.set()
                assert release.wait(5), 'test did not release the real grant lock'
            return read(*args)

        def observed_acquire(key):
            try:
                return acquire(key)
            except HarnessExecutionLeaseUnavailable:
                if key == correlation:
                    contended.set()
                raise

        with monkeypatch.context() as patch:
            patch.setattr(authority, '_records', blocked_records)
            patch.setattr(authority.store, 'acquire_execution_lease', observed_acquire)
            with ThreadPoolExecutor(1, thread_name_prefix='holder') as a, ThreadPoolExecutor(1) as b:
                winner = (a.submit(authority.revoke, support.USER, capsule_id='rocko', request_id='requirements-user')
                          if case == 'revoked' else a.submit(authority.authorize, first))
                try:
                    assert held.wait(5)
                    waiter = b.submit(TaskExecutionAuthorization(runtime).authorize, second, previous=previous)
                    assert contended.wait(5), 'fixture must actually collide on the OS lease'
                finally:
                    release.set()
                approval = winner.result(timeout=5)
                if case in {'last_slot', 'revoked'}:
                    with pytest.raises(MediatedToolPermissionDenied, match='revoked' if case == 'revoked' else 'limit reached'):
                        waiter.result(timeout=5)
                else:
                    received = waiter.result(timeout=5)
                    if previous is not None:
                        assert received == previous
                if case != 'revoked':
                    assert authority.authorize(first, previous=approval) == approval
                count = authority.status(support.USER, capsule_id='rocko')['grants'][0]['effects_used']
                assert count == (1 if case in {'last_slot', 'revoked'} else 2)
                results.append(count)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert results == [1 if case in {'last_slot', 'revoked'} else 2]
    support._clear(scenario.broker)


def test_busy_grant_has_finite_wait_and_does_not_retry_body(task, monkeypatch):
    import agent_rocko.task_execution_authorization as policy
    authority = task[2]
    ticks = [0.0]
    attempts = []

    def busy(key):
        attempts.append(key)
        raise HarnessExecutionLeaseUnavailable('busy fixture')

    monkeypatch.setattr(authority.store, 'acquire_execution_lease', busy)
    monkeypatch.setattr(policy, '_lock_clock', lambda: ticks[0])
    monkeypatch.setattr(policy, '_lock_sleep', lambda seconds: ticks.__setitem__(0, ticks[0] + seconds))
    with pytest.raises(HarnessExecutionLeaseUnavailable, match='busy fixture'):
        with authority._effect_lease('test-grant'):
            pytest.fail('busy grant entered its body')
    assert 0 < ticks[0] <= 5.001 and len(attempts) <= 502

    closed = []
    monkeypatch.setattr(authority.store, 'acquire_execution_lease',
        lambda key: SimpleNamespace(close=lambda: closed.append(key)))
    with pytest.raises(HarnessExecutionLeaseUnavailable, match='body failure'):
        with authority._effect_lease('acquired'):
            raise HarnessExecutionLeaseUnavailable('body failure')
    assert closed == ['acquired']


def test_cancellation_during_last_approval_check_never_prepares_effect(tmp_path, monkeypatch):
    from dataclasses import replace
    from agent_rocko.model_tool_contracts import ModelToolCall
    from .test_public_research_workflow import setup

    scenario, runtime, transport = setup(tmp_path, monkeypatch)
    authority = scenario.fabric.task_execution_authority
    authority.grant(support.USER, capsule_id='rocko', request_id='requirements-user', prompt=support.PROMPT,
        options={'mode': 'full_auto', 'max_effects': 1, 'allow_public_research': True})
    create_from_user(scenario, runtime, support.PROMPT)
    cancellation = Event()
    original_execute = scenario.worker.execute
    original_authorize = authority.authorize
    checks = []

    def authorize(invocation, *, previous=None):
        result = original_authorize(invocation, previous=previous)
        if previous is not None:
            checks.append(invocation.invocation_id)
            # First revalidation precedes approve's lock; second is the final
            # revalidation inside execute, immediately before preparation.
            if len(checks) == 2:
                cancellation.set()
        return result

    def execute(request, **kwargs):
        result = original_execute(request, **kwargs)
        return replace(result, content='', finish_reason='tool_calls', tool_calls=(
            ModelToolCall('research-one', 'web_search', {'query': 'public reference'}),))

    from agent_rocko.mediated_tool_execution import MediatedToolExecutor
    dispatch = MediatedToolExecutor.execute
    monkeypatch.setattr(MediatedToolExecutor, 'execute',
        lambda executor, invocation, binding, **kwargs: dispatch(executor, invocation, binding, cancellation=cancellation))
    monkeypatch.setattr(authority, 'authorize', authorize)
    scenario.worker.execute = execute
    assert scenario.run()['status'] == 'blocked'
    assert len(checks) == 2 and not transport.calls
    operation = scenario.controller.read(scenario.workflow_id)['current_operation_id']
    graph = scenario.fabric._operation_authority(operation)
    events = graph.event_store.read_stream(graph.stream_id)
    assert not any(e.event_type == 'mediated_tool.prepared' for e in events)
    assert authority.status(support.USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
    support._clear(scenario.broker)
