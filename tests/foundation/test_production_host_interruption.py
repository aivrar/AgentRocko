"""Durable host interruption differs from user Stop without granting a retry."""
# ruff: noqa: F811 -- pytest resolves the imported canonical scenario fixture
from threading import Event

import pytest

from agent_rocko.model_cancellation import CombinedCancellationSignal, HostShutdownSignal
from agent_rocko.model_provider import ModelExecutionCancelled
from agent_rocko.production_stage_delivery import ProductionStageDelivery
from agent_rocko.harness_event_store import session_stream_id
from .test_production_stage_delivery import scenario, USER  # noqa: F401
from .test_production_delivery_status import read


def test_nested_host_shutdown_keeps_explicit_stop_precedence():
    host, user = HostShutdownSignal(), Event()
    signal = CombinedCancellationSignal(CombinedCancellationSignal(host), user)
    assert not signal.is_set() and signal.reason is None
    host.set()
    assert signal.is_set() and signal.reason == 'host_stopping'
    user.set()
    assert signal.reason == 'cancelled'


@pytest.mark.parametrize('source', ['delivery', 'harness', 'both', 'user_stop', 'revoke'])
def test_actual_notification_cancellation_records_cause_and_preserves_user_intent(scenario, source):
    s = scenario
    calls = []
    def interrupted(request, **kwargs):
        calls.append(request.request_id)
        if source in {'delivery', 'both', 'user_stop', 'revoke'}:
            s.delivery.request_stop()
        if source in {'harness', 'both'}:
            s.fabric.harness.runtime.stop_active()
        if source == 'user_stop':
            s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
        elif source == 'revoke':
            s.fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='stage-task')
        assert kwargs['cancellation'].is_set()
        raise ModelExecutionCancelled()
    s.worker.execute = interrupted
    saved = s.delivery.deliver_one(s.saved, s.notice)
    events = s.delivery.store.read_correlation(session_stream_id(s.fabric._chat_capsule('rocko').session), s.notice.request_id)
    cancellation = [e for e in events if e.event_type == 'model.execution.cancelled']
    assert len(cancellation) == 1
    explicit = source in {'user_stop', 'revoke'}
    assert cancellation[0].payload['reason'] == ('cancelled' if explicit else 'host_stopping')
    assert saved.document['state'] == ('cancelled' if explicit else 'indeterminate')
    assert bool(s.producer._load('stage-story', 'capsule/rocko').document.get('stage_auto_stopped')) is explicit
    if not explicit:
        diagnostic = read(s)['automatic_continuation']['delivery']
        assert diagnostic['reason'] == 'host_interrupted'
        assert read(s)['follow_up']['action'] == 'report_state'
    restarted = ProductionStageDelivery(s.workflow, s.producer)
    assert restarted.deliver_one(saved, s.notice) == saved
    assert calls == [s.notice.request_id]


def test_lost_settlement_reconciles_saved_host_cause_without_rerunning(scenario, monkeypatch):
    s = scenario
    calls = []
    def interrupted(request, **kwargs):
        calls.append(request.request_id)
        s.delivery.request_stop()
        assert kwargs['cancellation'].is_set()
        raise ModelExecutionCancelled()
    s.worker.execute = interrupted
    def lost(*_args, **_kwargs):
        raise OSError('test settlement write lost')
    monkeypatch.setattr(s.delivery, '_save_delivery', lost)
    with pytest.raises(OSError, match='settlement write lost'):
        s.delivery.deliver_one(s.saved, s.notice)
    assert s.producer.store.load(s.saved.document_id) == s.saved
    restarted = ProductionStageDelivery(s.workflow, s.producer)
    result = restarted.deliver_one(s.saved, s.notice)
    assert result.document['state'] == 'indeterminate' and result.document['reason'] == 'host_interrupted'
    assert not s.producer._load('stage-story', 'capsule/rocko').document.get('stage_auto_stopped')
    assert calls == [s.notice.request_id]


def test_explicit_revoke_after_host_receipt_still_wins_at_settlement(scenario, monkeypatch):
    s = scenario
    def interrupted(_request, **kwargs):
        s.delivery.request_stop()
        assert kwargs['cancellation'].is_set()
        raise ModelExecutionCancelled()
    s.worker.execute = interrupted
    settle = s.delivery._cancel_settlement
    def revoked(row, root, events):
        assert any(e.payload.get('reason') == 'host_stopping' for e in events if e.event_type == 'model.execution.cancelled')
        s.fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='stage-task')
        return settle(row, root, events)
    monkeypatch.setattr(s.delivery, '_cancel_settlement', revoked)
    saved = s.delivery.deliver_one(s.saved, s.notice)
    assert saved.document['state'] == 'cancelled'
    assert s.producer._load('stage-story', 'capsule/rocko').document['stage_auto_stopped']
