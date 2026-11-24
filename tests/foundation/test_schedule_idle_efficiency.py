"""Idle scheduling must not decode previously verified history every tick."""
from dataclasses import replace

import pytest

from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority
from agent_rocko.durable_schedule_dispatcher import DurableScheduleDispatchIntegrityError
from agent_rocko.durable_schedule_dispatcher import DurableScheduleDispatcher, ScheduleDispatchEvidence
from agent_rocko.harness_event_store import HarnessEventStore
from .test_durable_schedule_dispatcher import _authority, _schedule


def test_idle_dispatch_reuses_verified_history_without_repeating_effect(tmp_path, monkeypatch):
    authority = _authority(tmp_path, (_schedule('once'),))
    calls = []
    dispatcher = DurableScheduleDispatcher(authority, {
        'once': lambda context: calls.append(context.dispatch_id) or ScheduleDispatchEvidence('a' * 64)},
        clock_ns=lambda: 30_000_000_000)
    first = dispatcher.dispatch_due(now_ns=20_000_000_000)
    assert len(first.receipts) == 1 and len(calls) == 1
    # Reconcile the append made by the first call, then observe a stable tick.
    dispatcher.dispatch_due(now_ns=40_000_000_000)
    decoded = []
    original = authority.event_store.read_stream_page
    def read(*args, **kwargs):
        page = original(*args, **kwargs)
        if args[0] == authority.stream_id:
            decoded.extend(page.events)
        return page
    monkeypatch.setattr(authority.event_store, 'read_stream_page', read)
    result = dispatcher.dispatch_due(now_ns=50_000_000_000)
    assert not result.receipts and len(calls) == 1
    assert not decoded, f'Idle scheduling decoded {len(decoded)} old events again'


def test_fabric_retains_dispatch_projection_between_ticks(tmp_path, monkeypatch):
    from .test_orchestrator_fabric import _fabric
    fabric = _fabric(tmp_path)
    fabric.dispatch_due_schedules(observed_at_ns=30_000_000_000, max_dispatches=1)
    decoded = []
    original = fabric.event_store.read_stream_page
    def read(*args, **kwargs):
        page = original(*args, **kwargs)
        if args[0] == fabric.agent_graph.stream_id:
            decoded.extend(page.events)
        return page
    monkeypatch.setattr(fabric.event_store, 'read_stream_page', read)
    result = fabric.dispatch_due_schedules(observed_at_ns=40_000_000_000, max_dispatches=1)
    assert not result['receipts']
    assert not decoded, f'Fabric idle tick decoded {len(decoded)} old events again'


def test_warm_dispatcher_observes_another_owners_completion_without_repeating_effect(tmp_path):
    authority = _authority(tmp_path, (_schedule('once'),))
    calls = []
    handlers = {'once': lambda context: calls.append(context.dispatch_id) or ScheduleDispatchEvidence('a' * 64)}
    warm = DurableScheduleDispatcher(authority, handlers, clock_ns=lambda: 30_000_000_000)
    assert not warm.dispatch_due(now_ns=5_000_000_000).receipts
    other = DurableAgentGraphAuthority(HarnessEventStore(tmp_path / 'events.sqlite3'),
        session=authority.session, graph_id=authority.graph_id)
    cold = DurableScheduleDispatcher(other, handlers, clock_ns=lambda: 30_000_000_000)
    assert len(cold.dispatch_due(now_ns=20_000_000_000).receipts) == 1
    assert not warm.dispatch_due(now_ns=40_000_000_000).receipts
    assert len(calls) == 1
    assert warm._dispatch_events() == cold._dispatch_events()


def test_warm_dispatcher_rejects_changed_head_before_using_cached_receipts(tmp_path, monkeypatch):
    authority = _authority(tmp_path, ())
    dispatcher = DurableScheduleDispatcher(authority, {})
    dispatcher._dispatch_events()
    original = authority.event_store.read_stream_page
    def changed_head(*args, **kwargs):
        return replace(original(*args, **kwargs), stream_head_hash='f' * 64)
    monkeypatch.setattr(authority.event_store, 'read_stream_page', changed_head)
    with pytest.raises(DurableScheduleDispatchIntegrityError, match='stream head'):
        dispatcher._dispatch_events()
    monkeypatch.setattr(authority.event_store, 'read_stream_page', original)
    assert dispatcher._dispatch_events() == {}


def test_failed_tail_read_does_not_publish_partial_dispatch_projection(tmp_path, monkeypatch):
    from agent_rocko import durable_schedule_dispatcher
    authority = _authority(tmp_path, (_schedule('once'),))
    handlers = {'once': lambda context: ScheduleDispatchEvidence('a' * 64)}
    warm = DurableScheduleDispatcher(authority, handlers)
    warm._dispatch_events()
    cold = DurableScheduleDispatcher(authority, handlers, clock_ns=lambda: 30_000_000_000)
    cold.dispatch_due(now_ns=20_000_000_000)
    monkeypatch.setattr(durable_schedule_dispatcher, 'SCHEDULE_DISPATCH_EVENT_PAGE_SIZE', 1)
    original = authority.event_store.read_stream_page
    reads = []
    def fail_tail(*args, **kwargs):
        reads.append(kwargs['after_sequence'])
        if len(reads) == 3:
            raise OSError('tail unavailable')
        return original(*args, **kwargs)
    monkeypatch.setattr(authority.event_store, 'read_stream_page', fail_tail)
    with pytest.raises(OSError, match='tail unavailable'):
        warm._dispatch_events()
    monkeypatch.setattr(authority.event_store, 'read_stream_page', original)
    assert warm._dispatch_events() == cold._dispatch_events()
