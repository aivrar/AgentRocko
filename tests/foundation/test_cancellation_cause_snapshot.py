"""Host interruption remains distinct across unwind; explicit controls still win."""
# ruff: noqa: F811 -- pytest supplies imported canonical scenario fixture
from types import SimpleNamespace

import pytest

from agent_rocko.model_cancellation import model_cancellation_cause, raise_model_cancellation
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError
from agent_rocko.production_stage_delivery import _StageCancellation, _StageDeadline
from agent_rocko.harness_event_store import session_stream_id
from .test_production_stage_delivery import scenario, USER  # noqa: F401


def test_classifier_reads_the_deciding_cause_once():
    class ChangingCause:
        reads = 0
        def is_set(self):
            return True
        @property
        def reason(self):
            self.reads += 1
            return 'host_stopping' if self.reads == 1 else 'workflow_deadline'
    signal = ChangingCause()
    with pytest.raises(ModelExecutionCancelled) as caught:
        raise_model_cancellation(signal)
    assert signal.reads == 1
    assert caught.value.cancellation_reason == 'host_stopping'
    assert caught.value.code == 'cancelled'
    assert str(caught.value) == 'model execution was cancelled'
    assert model_cancellation_cause(caught.value, signal) == 'host_stopping'


@pytest.mark.parametrize('current,expected', [('workflow_deadline','host_stopping'),
    ('application_deadline','host_stopping'),('cancelled','cancelled')])
def test_captured_host_ignores_later_deadline_but_not_explicit_stop(current, expected):
    assert model_cancellation_cause(ModelExecutionCancelled(cancellation_reason='host_stopping'),
        SimpleNamespace(reason=current, is_set=lambda: True)) == expected


@pytest.mark.parametrize('reason,code', [('workflow_deadline','workflow_timeout'),('application_deadline','task_timeout')])
def test_deadline_observed_at_classification_still_uses_existing_timeout(reason, code):
    with pytest.raises(ModelProviderError) as caught:
        raise_model_cancellation(SimpleNamespace(reason=reason))
    assert caught.value.code == code


@pytest.mark.parametrize('control', ['none','stop','revoke'])
def test_actual_notification_unwind_preserves_host_cause_and_fresh_user_controls(scenario, monkeypatch, control):
    s = scenario
    calls=[]
    def interrupted(request, **kwargs):
        calls.append(request.request_id)
        s.delivery.request_stop()
        signal=kwargs['cancellation']
        assert signal.is_set()
        try:
            signal.check()
        except ModelExecutionCancelled as error:
            check_grant=s.delivery._check_grant
            def expired(*args, **kw):
                check_grant(*args, **kw)
                raise _StageDeadline('expiry occurred after host classification')
            monkeypatch.setattr(s.delivery,'_check_grant',expired)
            import agent_rocko.production_stage_delivery as stages
            clock=stages.time.monotonic()+1
            monkeypatch.setattr(stages.time,'monotonic',lambda:clock)
            if control=='stop':
                s.producer._latch_stage_stop('stage-story','capsule/rocko')
            elif control=='revoke':
                s.fabric.task_execution_authority.revoke(USER,capsule_id='rocko',request_id='stage-task')
            assert signal.explicit.reason == ('workflow_deadline' if control=='none' else 'cancelled')
            raise error
    s.worker.execute=interrupted
    saved=s.delivery.deliver_one(s.saved,s.notice)
    explicit=control!='none'
    assert saved.document['state']==('cancelled' if explicit else 'indeterminate'), (saved.document, [(e.event_type, dict(e.payload)) for e in s.delivery.store.read_correlation(session_stream_id(s.fabric._chat_capsule('rocko').session),s.notice.request_id) if e.event_type in {'model.execution.failed','model.execution.cancelled'}])
    assert bool(s.producer._load('stage-story','capsule/rocko').document.get('stage_auto_stopped')) is explicit
    events=s.delivery.store.read_correlation(session_stream_id(s.fabric._chat_capsule('rocko').session),s.notice.request_id)
    cancelled=[e for e in events if e.event_type=='model.execution.cancelled']
    assert len(cancelled)==1 and cancelled[0].payload['reason']==('cancelled' if explicit else 'host_stopping')
    assert s.delivery.deliver_one(saved,s.notice)==saved
    assert calls==[s.notice.request_id]


def test_host_forces_one_control_read_then_uses_existing_throttle_and_rechecks(scenario, monkeypatch):
    s=scenario
    row,root=s.delivery._state(s.notice)
    signal=_StageCancellation(s.delivery,row,root)
    checks=[]
    check=s.delivery._check_grant
    def counted(*args,**kwargs):
        checks.append(True)
        return check(*args,**kwargs)
    monkeypatch.setattr(s.delivery,'_check_grant',counted)
    reads=[]
    validate=s.delivery.journal.validate_production
    def counted_read(*args,**kwargs):
        reads.append(True)
        return validate(*args,**kwargs)
    monkeypatch.setattr(s.delivery.journal,'validate_production',counted_read)
    import agent_rocko.production_stage_delivery as stages
    clock=[stages.time.monotonic()]
    monkeypatch.setattr(stages.time,'monotonic',lambda:clock[0])
    s.delivery.request_stop()
    assert all(signal.is_set() for _ in range(8))
    # One control read: the root validated once, its grant checked twice (Source309c: the read's own check, then the
    # deadline that follows the root, production_stage_delivery.py:65-67); the throttle then holds for the other seven.
    assert signal.reason=='host_stopping' and len(reads)==1 and len(checks)==2
    s.producer._latch_stage_stop('stage-story','capsule/rocko')
    clock[0]+=.3
    assert signal.is_set() and signal.reason=='caller_cancelled'
