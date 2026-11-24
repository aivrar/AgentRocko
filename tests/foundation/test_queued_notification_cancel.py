"""Cancellation before inference preserves conversation ownership and history."""
import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from .test_workflow_notification_runtime import host
from .test_orchestration_workflow import _Scenario
from .test_workflow_completion_delivery import _completed_without_delivery
from .test_orchestration_workflow_runtime import _clear


def test_queued_cancel_is_durable_idempotent_and_never_changes_newer_conversation(host):
    host.defer()
    original = host.prior()[0]
    host.runtime.chat(host.session, request_id='later-user', prompt='A newer request.')
    before = host.state()
    requests = len(host.worker.requests)
    result = host.runtime.cancel_chat_turn(host.session, request_id=host.notice.request_id)
    assert result == {'request_id': host.notice.request_id, 'status': 'cancelled', 'changed': True}
    assert host.state() == before
    assert host.types() == ['chat.notification.message', 'chat.notification.cancelled']
    assert host.prior()[0] == original
    assert host.prior()[1].payload['notice_event_hash'] == original.event_hash
    assert OrchestratorFabric._chat_turn(host.prior())['status'] == 'cancelled'
    saved = host.history()
    assert host.runtime.cancel_chat_turn(host.session, request_id=host.notice.request_id)['changed'] is False
    with pytest.raises(ModelHarnessRuntimeError, match='cancelled before model start'):
        host.call()
    assert host.history() == saved and len(host.worker.requests) == requests
    host.assert_released()


def test_delivery_reconciles_cancelled_queue_without_dispatch_or_repeating_work(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    capsule = scenario.fabric._chat_capsule('rocko')
    notice = runtime.completion_notice(scenario.workflow_id)
    # Admit the canonical notice but defer before entering a provider. The real
    # runtime holds H1 and records the notice; no execution event is fabricated.
    from contextlib import contextmanager
    from agent_rocko.model_harness_runtime import HarnessNotificationDeferred
    @contextmanager
    def unavailable(*args, **kwargs):
        raise HarnessNotificationDeferred('resource_capacity')
        yield
    with monkeypatch.context() as patch:
        patch.setattr(scenario.fabric, '_notification_model_admission', unavailable)
        deferred = runtime.delivery.deliver_one(scenario.workflow_id)
    assert deferred['state'] == 'deferred'
    source = scenario.controller.read(scenario.workflow_id)
    assert scenario.bootstrap_worker.requests == []
    result = scenario.fabric.cancel_chat(capsule_id='rocko', request_id=notice.request_id)
    assert result['status'] == 'cancelled' and result['accepted'] is True
    runtime.delivery.clock = lambda: deferred['next_attempt_at_ns'] + 1
    cancelled = runtime.delivery.deliver_one(scenario.workflow_id)
    assert cancelled['state'] == 'cancelled'
    assert cancelled['reason'] == 'user_cancelled_before_model_start'
    assert runtime.delivery.deliver_one(scenario.workflow_id) == cancelled
    assert scenario.fabric.cancel_chat(capsule_id='rocko', request_id=notice.request_id)['accepted'] is False
    assert scenario.controller.read(scenario.workflow_id) == source
    assert scenario.bootstrap_worker.requests == []
    events = runtime.store.read_correlation(session_stream_id(capsule.session), notice.request_id)
    assert [e.event_type for e in events] == ['chat.notification.message', 'turn.context.stored',
                                              'chat.notification.cancelled']  # Source244: stored at acceptance.
    _clear(scenario.broker)
