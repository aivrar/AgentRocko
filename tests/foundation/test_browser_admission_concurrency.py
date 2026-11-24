"""Admission may wait; existing sessions and bounded drain must remain usable."""
import threading

import pytest

import agent_rocko.browser_control as browser_module
from agent_rocko.application_services import ApplicationServiceContext
from agent_rocko.browser_control import (
    BrowserControlBusy, BrowserControlCancelled, BrowserControlTimeout,
    BrowserControlUnavailable,
)
from tests.foundation.test_browser_control import _context, _FakeFactory, _real_resource_broker, _runtime


def _call(action):
    done = threading.Event()
    result = []
    def run():
        try:
            result.append(action())
        except BaseException as error:
            result.append(error)
        finally:
            done.set()
    thread = threading.Thread(target=run)
    thread.start()
    return thread, done, result


def _gate(broker, monkeypatch, *, stage='admit'):
    entered, release = threading.Event(), threading.Event()
    original = getattr(broker, stage)
    def delayed(*args, **kwargs):
        entered.set()
        if not release.wait(10):
            raise RuntimeError('test admission gate not released')
        return original(*args, **kwargs)
    monkeypatch.setattr(broker, stage, delayed)
    return entered, release


@pytest.mark.parametrize('action', ['snapshot', 'close', 'capacity'])
def test_another_admission_does_not_block_existing_session(tmp_path, monkeypatch, action):
    broker = _real_resource_broker(tmp_path)
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker)
    context = _context()
    first = runtime.open_session(context, viewport=(1280, 800))['session_id']
    entered, release = _gate(broker, monkeypatch)
    opening, opened, result = _call(lambda: runtime.open_session(context, viewport=(1280, 800)))
    other = None
    try:
        assert entered.wait(2)
        if action == 'snapshot':
            work = lambda: runtime.snapshot(context, session_id=first, include_text=False,
                max_nodes=10, max_text_bytes=4096, timeout_seconds=3)
        elif action == 'close':
            work = lambda: runtime.close_session(context, first)
        else:
            work = lambda: runtime.open_session(context, viewport=(1280, 800))
        other, finished, value = _call(work)
        assert finished.wait(2), 'independent session entry waited for resource admission'
        if action == 'capacity':
            assert isinstance(value[0], BrowserControlBusy)
            assert 'owner session capacity' in str(value[0])
        else:
            assert not isinstance(value[0], BaseException), value
        assert not opened.is_set()
    finally:
        release.set()
        opening.join(5)
        if other: other.join(5)
        assert runtime.stop_all()['clean']
    assert not isinstance(result[0], BaseException), result
    assert not broker.activity_bindings(active_only=True)
    assert not broker.active_leases()


@pytest.mark.parametrize('stage', ['admit', 'bind_activity'])
def test_bounded_shutdown_during_admission_never_launches_late(tmp_path, monkeypatch, stage):
    broker = _real_resource_broker(tmp_path)
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker)
    entered, release = _gate(broker, monkeypatch, stage=stage)
    monkeypatch.setattr(browser_module, 'MAX_BROWSER_SESSION_CLOSE_SECONDS', 0.1)
    opening, _, value = _call(lambda: runtime.open_session(_context(), viewport=(1280, 800)))
    stopping = None
    try:
        assert entered.wait(2)
        stopping, done, stopped = _call(runtime.stop_all)
        assert done.wait(2), 'shutdown blocked on the shared admission lock'
        assert stopped[0]['clean'] is False
        assert stopped[0]['remaining_cleanup_count'] == 1
        assert stopped[0]['remaining_worker_count'] == 0
        assert not factory.drivers
    finally:
        release.set()
        opening.join(5)
        if stopping: stopping.join(5)
    assert isinstance(value[0], BrowserControlUnavailable), value
    assert not factory.drivers
    assert not broker.activity_bindings(active_only=True)
    assert runtime.stop_all()['clean']
    assert not runtime._reservations and not runtime._orphans
    assert not broker.active_leases()


@pytest.mark.parametrize('refusal', ['cancel', 'deadline'])
def test_admission_rechecks_cancellation_and_deadline_before_launch(tmp_path, monkeypatch, refusal):
    broker = _real_resource_broker(tmp_path)
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker)
    event = threading.Event()
    context = ApplicationServiceContext('request-late-cancel', _context().principal, cancel_event=event)
    if refusal == 'deadline':
        monkeypatch.setattr(ApplicationServiceContext, 'deadline_expired', lambda self: event.is_set())
        context = _context()
    entered, release = _gate(broker, monkeypatch)
    opening, _, value = _call(lambda: runtime.open_session(context, viewport=(1280, 800)))
    try:
        assert entered.wait(2)
        event.set()
    finally:
        release.set()
        opening.join(5)
    expected = BrowserControlCancelled if refusal == 'cancel' else BrowserControlTimeout
    assert isinstance(value[0], expected), value
    assert not factory.drivers, 'expired request launched a browser before refusal'
    assert not broker.activity_bindings(active_only=True)
    assert runtime.stop_all()['clean']
    assert not broker.active_leases()


def test_admitted_but_unstarted_lease_release_failure_stays_tracked(tmp_path, monkeypatch):
    broker = _real_resource_broker(tmp_path)
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker)
    entered, release = _gate(broker, monkeypatch)
    cancel = threading.Event()
    context = ApplicationServiceContext('request-failed-release', _context().principal, cancel_event=cancel)
    original = broker.release
    def fail_release(**kwargs):
        raise RuntimeError('test release unavailable')
    monkeypatch.setattr(broker, 'release', fail_release)
    opening, _, value = _call(lambda: runtime.open_session(context, viewport=(1280, 800)))
    try:
        assert entered.wait(2)
        cancel.set()
    finally:
        release.set()
        opening.join(5)
    assert isinstance(value[0], BrowserControlCancelled), value
    assert not factory.drivers
    assert runtime.stop_all()['clean'] is False
    assert runtime.availability()['orphaned_resource_count'] == 1
    assert not broker.activity_bindings(active_only=True)
    monkeypatch.setattr(broker, 'release', original)
    assert runtime.stop_all()['clean']
    assert not broker.active_leases()


def test_shutdown_finishes_when_admission_returns_within_close_bound(tmp_path, monkeypatch):
    broker = _real_resource_broker(tmp_path)
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker)
    entered, release = _gate(broker, monkeypatch)
    stopped_signal = threading.Event()
    original = runtime._signal_stop
    def signal(session, *, reason):
        original(session, reason=reason)
        stopped_signal.set()
    monkeypatch.setattr(runtime, '_signal_stop', signal)
    opening, _, value = _call(lambda: runtime.open_session(_context(), viewport=(1280, 800)))
    stopping = None
    try:
        assert entered.wait(2)
        stopping, _, stopped = _call(runtime.stop_all)
        assert stopped_signal.wait(2)
    finally:
        release.set()
        opening.join(5)
        if stopping: stopping.join(5)
    assert isinstance(value[0], BrowserControlUnavailable), value
    assert stopped[0]['clean'] and stopped[0]['stopped_session_count'] == 1
    assert not factory.drivers and not broker.active_leases()
    assert not broker.activity_bindings(active_only=True)
    assert not runtime._orphans and not runtime._reservations


@pytest.mark.parametrize('stage', ['thread', 'bind'])
def test_startup_failure_before_worker_releases_exact_lease(tmp_path, monkeypatch, stage):
    broker = _real_resource_broker(tmp_path)
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker)
    if stage == 'thread':
        original = threading.Thread.start
        def start(thread):
            if thread.name.startswith('ar-browser-'):
                raise RuntimeError('test thread start failed')
            return original(thread)
        monkeypatch.setattr(threading.Thread, 'start', start)
        error = RuntimeError
    else:
        def bind(*args, **kwargs):
            raise RuntimeError('test bind failed')
        monkeypatch.setattr(broker, 'bind_activity', bind)
        error = BrowserControlUnavailable
    with pytest.raises(error):
        runtime.open_session(_context(), viewport=(1280, 800))
    assert not factory.drivers and not broker.active_leases()
    assert not broker.activity_bindings(active_only=True)
    assert runtime.stop_all()['clean']
