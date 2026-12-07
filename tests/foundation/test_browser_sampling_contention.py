"""Cold browser allocations wait only for sampling contention, never pressure."""
import threading

import pytest

from agent_rocko import browser_control as browser, host_resource_pressure as pressure
from agent_rocko.application_services import ApplicationServiceContext
from tests.foundation.test_browser_admission_concurrency import _call, _gate
from tests.foundation.test_browser_control import _context, _FakeFactory, _real_resource_broker, _runtime
from tests.foundation.test_host_pressure_admission import sample


def test_two_owners_get_distinct_fresh_observations_without_blocking_existing_browser(tmp_path, monkeypatch):
    # Wave 5: admission checks queue boundedly for the sampling lock; keep the
    # wait short so this test still observes the browser's contention retry.
    monkeypatch.setattr(pressure, '_SAMPLING_WAIT_SECONDS', 0.05)
    broker = _real_resource_broker(tmp_path)
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker, maximum_sessions=3)
    existing = runtime.open_session(_context('existing'), viewport=(1280, 800))['session_id']
    entered, release, contended = threading.Event(), threading.Event(), threading.Event()
    reads, requests = [], []
    def observe():
        reads.append(threading.get_ident())
        if len(reads) == 1:
            entered.set()
            assert release.wait(2)
        return sample()
    guard = pressure.HostResourcePressureGuard(host_observer=observe)
    def check(request):
        requests.append(request)
        reason = guard(request)
        if reason and reason.startswith('host_pressure_sampling:'):
            contended.set()
        return reason
    broker.pressure_guard = check
    first, _, a = _call(lambda: runtime.open_session(_context('alice'), viewport=(1280, 800)))
    second = None
    try:
        assert entered.wait(2)
        second, done, b = _call(lambda: runtime.open_session(_context('bob'), viewport=(1280, 800)))
        assert contended.wait(2)
        runtime.snapshot(_context('existing'), session_id=existing, include_text=False,
                         max_nodes=5, max_text_bytes=4096, timeout_seconds=1)
        with pytest.raises(browser.BrowserControlBusy, match='session capacity'):
            runtime.open_session(_context('third'), viewport=(1280, 800))
        release.set()
        assert done.wait(2)
        first.join(2)
        assert not isinstance(a[0], BaseException), a
        assert not isinstance(b[0], BaseException), b
        assert len(reads) == 2, 'each cold allocation needs its own fresh observation'
        assert len(broker.active_leases()) == 3
        assert len(broker.activity_bindings(active_only=True)) == 3
        per_id = {}
        for request in requests:
            encoded = request.to_json()
            assert per_id.setdefault(request.request_id, encoded) == encoded
        assert len(per_id) == 2
    finally:
        release.set()
        first.join(5)
        if second: second.join(5)
        assert runtime.stop_all()['clean']
    assert not broker.active_leases() and not broker.activity_bindings(active_only=True)


@pytest.mark.parametrize('ending', ['cancel', 'deadline', 'drain', 'bound'])
def test_sampling_wait_respects_lifetime_and_never_launches(tmp_path, monkeypatch, ending):
    broker = _real_resource_broker(tmp_path)
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker)
    sampled, cancellation = threading.Event(), threading.Event()
    calls = []
    def check(request):
        calls.append(request)
        sampled.set()
        return 'host_pressure_sampling: another fresh collection'
    broker.pressure_guard = check
    context = ApplicationServiceContext('sample-wait', _context().principal,
                                        cancel_event=cancellation if ending == 'cancel' else None)
    if ending == 'deadline':
        monkeypatch.setattr(ApplicationServiceContext, 'deadline_expired', lambda self: cancellation.is_set())
    if ending == 'bound':
        monkeypatch.setattr(browser, 'MAX_BROWSER_ADMISSION_CONTENTION_SECONDS', .15, raising=False)
    opening, done, result = _call(lambda: runtime.open_session(context, viewport=(1280, 800)))
    try:
        assert sampled.wait(2)
        if ending in ('cancel', 'deadline'):
            cancellation.set()
        elif ending == 'drain':
            assert runtime.stop_all()['clean']
        assert done.wait(2)
        expected = {'cancel': browser.BrowserControlCancelled,
                    'deadline': browser.BrowserControlTimeout,
                    'drain': browser.BrowserControlUnavailable,
                    'bound': browser.BrowserControlBusy}[ending]
        assert isinstance(result[0], expected), result
        if ending == 'bound':
            assert 2 <= len(calls) <= 5
    finally:
        cancellation.set()
        opening.join(5)
        assert runtime.stop_all()['clean']
    assert not factory.drivers and not broker.active_leases()


@pytest.mark.parametrize('reason', [
    'host_pressure_unknown: unavailable', 'host_pressure_stale: old',
    'host_pressure_ram: full', 'host_pressure_cpu: busy',
    'host_pressure_loading: pending', 'insufficient_resources',
    'host_pressure_sampling_extra: not a recognized refusal',
])
def test_only_exact_sampling_refusal_is_retried(tmp_path, reason):
    broker = _real_resource_broker(tmp_path)
    calls = []
    def check(request):
        calls.append(request)
        return reason
    broker.pressure_guard = check
    runtime = _runtime(tmp_path, resource_broker=broker)
    with pytest.raises(browser.BrowserControlBusy):
        runtime.open_session(_context(), viewport=(1280, 800))
    assert len(calls) == 1 and not broker.active_leases()
    assert runtime.stop_all()['clean']


def test_retry_rechecks_fresh_pressure_instead_of_admitting_after_contention(tmp_path):
    broker = _real_resource_broker(tmp_path)
    reasons = iter(['host_pressure_sampling: busy', 'host_pressure_ram: now full'])
    calls = []
    def check(request):
        calls.append(request)
        return next(reasons)
    broker.pressure_guard = check
    runtime = _runtime(tmp_path, resource_broker=broker)
    with pytest.raises(browser.BrowserControlBusy, match='host_pressure_ram'):
        runtime.open_session(_context(), viewport=(1280, 800))
    assert len(calls) == 2 and not broker.active_leases()
    assert runtime.stop_all()['clean']


def test_sweeping_pending_orphan_keeps_lease_until_admission_returns(tmp_path, monkeypatch):
    broker = _real_resource_broker(tmp_path)
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker)
    entered, release = _gate(broker, monkeypatch, stage='bind_activity')
    monkeypatch.setattr(browser, 'MAX_BROWSER_SESSION_CLOSE_SECONDS', .02)
    opening, _, result = _call(lambda: runtime.open_session(_context(), viewport=(1280, 800)))
    try:
        assert entered.wait(2)
        assert not runtime.stop_all()['clean']
        runtime._sweep_expired()
        assert len(broker.active_leases()) == 1
        assert len(runtime._orphans) == 1 and not factory.drivers
    finally:
        release.set()
        opening.join(5)
        assert runtime.stop_all()['clean']
    assert isinstance(result[0], browser.BrowserControlUnavailable)
    assert not broker.active_leases()


def test_admission_finishing_at_timeout_does_not_resurrect_clean_orphan(tmp_path, monkeypatch):
    broker = _real_resource_broker(tmp_path)
    runtime = _runtime(tmp_path, resource_broker=broker)
    entered, release = _gate(broker, monkeypatch)
    opening, done, result = _call(lambda: runtime.open_session(_context(), viewport=(1280, 800)))
    try:
        assert entered.wait(2)
        session = next(iter(runtime._reservations.values()))
        def completes_just_after_wait_timeout(timeout):
            release.set()
            assert done.wait(2)
            return False
        monkeypatch.setattr(session.admission_done, 'wait', completes_just_after_wait_timeout)
        assert runtime.stop_all()['clean'], 'already completed cleanup was put back into orphan map'
        assert not runtime._orphans and not broker.active_leases()
    finally:
        release.set()
        opening.join(5)
        runtime.stop_all()
    assert isinstance(result[0], browser.BrowserControlUnavailable)
