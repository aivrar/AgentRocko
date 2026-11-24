"""Useful bounded diagnostics must not change cancellation or lease ownership."""
import json
import threading
from dataclasses import replace

import pytest

from agent_rocko import browser_control
from agent_rocko.browser_startup import BrowserStartupTrace
from .test_browser_control import _context, _runtime, _FakeFactory, _FakeResourceBroker
from .test_browser_visible_launch import _backend


class Log(browser_control.OperationDebugLog):
    def __init__(self):
        self.records = []
        self.late_cleanup = threading.Event()

    def emit(self, **record):
        self.records.append(record)
        if record['event_type'] == 'browser.session.startup_cleanup':
            self.late_cleanup.set()


def test_trace_is_bounded_and_records_nested_live_and_failed_phases():
    tick = [1_000_000]
    trace = BrowserStartupTrace(clock=lambda: tick[0])
    with trace.measure('driver_init'):
        tick[0] += 2_000_000
        with pytest.raises(RuntimeError), trace.measure('launch'):
            tick[0] += 3_000_000
            live = trace.snapshot()
            assert live['stages']['driver_init']['active'] == 1
            assert live['stages']['launch']['active'] == 1
            raise RuntimeError('private backend error is not recorded')
    result = trace.snapshot()
    assert result['stages']['driver_init']['completed_ms'] == 5
    assert result['stages']['launch']['completed_ms'] == 3
    assert result['stages']['launch']['failed'] == 1
    assert not result['stages']['launch']['active']
    with pytest.raises(ValueError), trace.measure('https://secret.example/token'):
        pass
    assert len(json.dumps(result)) < 4096
    assert 'private' not in json.dumps(result) and 'secret' not in json.dumps(result)


def test_successful_old_signature_factory_keeps_admission_and_cleanup_order(tmp_path):
    log = Log();events = [];broker = _FakeResourceBroker(events=events)
    runtime = _runtime(tmp_path, _FakeFactory(events=events), operation_log=log, resource_broker=broker)
    opened = runtime.open_session(_context(), viewport=(800, 600))
    event = next(v for v in log.records if v['event_type'] == 'browser.session.opened')
    assert event['details']['session_id'] == opened['session_id']
    assert event['details']['owner_id'] == 'alice'
    phases = event['details']['startup']['stages']
    assert {'availability', 'admission', 'driver_init', 'ready_wait'} <= phases.keys()
    assert all(v['active'] == 0 for v in phases.values())
    assert events == ['lease.admit', 'activity.bind']
    assert runtime.close_session(_context(), opened['session_id'])['clean']
    assert events[-3:] == ['driver.close', 'activity.stop', 'lease.release']
    closed = next(v for v in log.records if v['event_type'] == 'browser.session.closed')
    assert {'stop_join', 'driver_close', 'resource_release'} <= closed['details']['startup']['stages'].keys()
    assert runtime.stop_all()['clean']


def test_admission_refusal_records_stage_without_starting_or_leaking_details(tmp_path):
    log = Log();factory = _FakeFactory();broker = _FakeResourceBroker(admitted=False)
    runtime = _runtime(tmp_path, factory, resource_broker=broker, operation_log=log)
    with pytest.raises(browser_control.BrowserControlBusy):
        runtime.open_session(_context(), viewport=(800, 600))
    event = next(v for v in log.records if v['event_type'] == 'browser.session.startup_failed')
    assert event['details']['startup']['stages']['admission']['failed'] == 1
    assert 'driver_init' not in event['details']['startup']['stages']
    assert not factory.drivers and runtime.stop_all()['clean']


@pytest.mark.parametrize('cancel', [False, True])
def test_timeout_and_cancel_keep_unfinished_driver_and_late_cleanup_distinct(tmp_path, monkeypatch, cancel):
    log = Log();stop = threading.Event();factory = _FakeFactory(block_open=True)
    original_open = factory.open_session
    def blocked_open(**kwargs):
        if cancel:stop.set()
        return original_open(**kwargs)
    factory.open_session = blocked_open
    broker = _FakeResourceBroker()
    runtime = _runtime(tmp_path, factory, resource_broker=broker, operation_log=log)
    monkeypatch.setattr(browser_control, 'MAX_BROWSER_SESSION_INIT_SECONDS', .05)
    monkeypatch.setattr(browser_control, 'MAX_BROWSER_SESSION_CLOSE_SECONDS', .01)
    context = replace(_context(), cancel_event=stop)
    try:
        expected = browser_control.BrowserControlCancelled if cancel else browser_control.BrowserControlTimeout
        with pytest.raises(expected):runtime.open_session(context, viewport=(800, 600))
        event = next(v for v in log.records if v['event_type'] == 'browser.session.startup_failed')
        assert event['details']['failure_type'] == expected.__name__
        assert event['details']['startup_at_failure']['stages']['driver_init']['active'] == 1
        assert event['details']['clean'] is False
        assert not broker.released
    finally:
        factory.open_release.set()
        assert log.late_cleanup.wait(5)
        assert runtime.stop_all()['clean']
    late = next(v for v in log.records if v['event_type'] == 'browser.session.startup_cleanup')
    assert late['details']['session_id'] == event['details']['session_id']
    assert late['details']['resource_clean'] is True and late['details']['browser_clean'] is True
    assert late['details']['startup']['stages']['driver_init']['active'] == 0
    assert len(broker.released) == 1


@pytest.mark.parametrize('backend', ['playwright', 'camoufox'])
def test_default_factory_exposes_real_stage_boundaries_without_adding_launch_options(monkeypatch, backend):
    browser, context, launch = _backend(monkeypatch, backend)
    factory = browser_control.DefaultBrowserDriverFactory(backend)
    monkeypatch.setattr(factory, 'availability', lambda: (
        browser_control.BrowserBackendAvailability(backend, True, 'test', True, 'ready'),))
    monkeypatch.setattr(browser_control, '_find_playwright_executable', lambda **kw: 'reviewed-browser')
    trace = BrowserStartupTrace()
    driver = factory.open_session(viewport=(800, 600), navigation_policy=browser_control.BrowserNavigationPolicy(), startup_trace=trace)
    try:
        phases = trace.snapshot()['stages']
        assert {'factory_availability', 'proxy', 'launch', 'context', 'page'} <= phases.keys()
        assert all(v['active'] == 0 for v in phases.values())
        if backend == 'playwright':assert 'api_start' in phases
        assert 'startup_trace' not in launch.call_args.kwargs
        assert context.route.call_count == 1
    finally:assert driver.close()
