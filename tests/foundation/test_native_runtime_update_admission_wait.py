"""Transient sampler contention must not retry an installer or bypass pressure."""
from types import SimpleNamespace

import pytest

from agent_rocko.native_runtime_update import NativeRuntimeUpdate


class Cancellation:
    def __init__(self, *, cancelled=False, cancel_on_wait=False):
        self.cancelled=cancelled;self.cancel_on_wait=cancel_on_wait;self.waits=[]
    def is_set(self):return self.cancelled
    def wait(self,seconds):
        self.waits.append(seconds)
        self.cancelled=self.cancel_on_wait
        return self.cancelled


def fixture(outcomes):
    calls=[]
    def admit(request,**kwargs):
        calls.append((request,kwargs))
        return outcomes[min(len(calls)-1,len(outcomes)-1)]
    return NativeRuntimeUpdate(SimpleNamespace(resource_broker=SimpleNamespace(admit=admit))),calls


def refused(reason):return SimpleNamespace(admitted=False,receipt=None,reason=reason)


def test_busy_check_is_followed_by_one_fresh_admission_without_changing_request():
    accepted=SimpleNamespace(admitted=True,receipt=object(),reason=None)
    runner,calls=fixture([refused('host_pressure_sampling: another resource check is in progress; retry shortly'),accepted])
    request=object();cancel=Cancellation()
    assert runner._admit(request,cancel)is accepted
    assert len(calls)==2 and all(row[0]is request for row in calls)
    assert cancel.waits==[0.25]
    assert all(row[1]['now_ns']>0 for row in calls)


@pytest.mark.parametrize('reason',['host_pressure_ram: wait for memory','host_pressure_cpu: busy','host_pressure_loading: model starting','host_pressure_unknown: counters failed','request_id_is_terminal'])
def test_real_pressure_or_uncertainty_is_not_retried(reason):
    outcome=refused(reason);runner,calls=fixture([outcome]);cancel=Cancellation()
    assert runner._admit(object(),cancel)is outcome
    assert len(calls)==1 and not cancel.waits


def test_repeated_busy_checks_end_after_bounded_wait_without_admitting():
    outcome=refused('host_pressure_sampling: busy');runner,calls=fixture([outcome]);cancel=Cancellation()
    assert runner._admit(object(),cancel)is outcome
    assert len(calls)==10 and sum(cancel.waits)==13.75


@pytest.mark.parametrize('already_cancelled',[True,False])
def test_cancellation_does_not_start_another_admission(already_cancelled):
    runner,calls=fixture([refused('host_pressure_sampling: busy')])
    cancel=Cancellation(cancelled=already_cancelled,cancel_on_wait=True)
    with pytest.raises(RuntimeError,match='cancelled before resource admission'):
        runner._admit(object(),cancel)
    assert len(calls)==(0 if already_cancelled else 1)
