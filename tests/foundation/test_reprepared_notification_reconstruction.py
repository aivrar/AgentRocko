"""A re-prepared notice resumes its started guidance, never its queued context."""
from contextlib import contextmanager
from agent_rocko.model_harness_runtime import HarnessNotificationDeferred
import pytest
from .test_notification_mediated_admission import make_host, _approve
from .test_fabric_workflow_notification import _notify, _legacy_notification_context


def test_reprepared_paused_notice_reconstructs_started_legacy_guidance(make_host, monkeypatch):
    host, broker, calls = make_host(effect=True)
    queued = _legacy_notification_context(host, 'base')
    started = _legacy_notification_context(host, 'reader_guidance')
    assert queued != started
    @contextmanager
    def defer(*args, **kwargs):
        raise HarnessNotificationDeferred('resource_capacity')
        yield  # pragma: no cover
    with monkeypatch.context() as patch:
        patch.setattr(host.fabric, '_chat_request_system_context', lambda *args, **kwargs: queued)
        patch.setattr(host.fabric, '_notification_model_admission', defer)
        with pytest.raises(HarnessNotificationDeferred):
            _notify(host)
    with monkeypatch.context() as patch:
        patch.setattr(host.fabric, '_chat_request_system_context', lambda *args, **kwargs: started)
        paused = _notify(host)
    assert paused['status'] == 'waiting_approval'
    assert host.fabric._chat_request_system_context(
        host.capsule, host.notice.request_id, notice=host.notice) == started
    pending = paused['pause']['details']['tool']['pending']
    assert _approve(host, pending)['resume_required']
    result = _notify(host)
    assert result['status'] == 'completed'
    assert len(calls) == 1 and broker.snapshot()['active_count'] == 0
    before = len(host.worker.requests)
    assert _notify(host)['replayed'] and len(host.worker.requests) == before
