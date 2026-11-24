"""Keep the actual research failure when its owned browser already stopped."""
from dataclasses import replace
import threading
import time

import pytest

from agent_rocko.browser_control import (
    BrowserControlCancelled, BrowserControlDriverFailure,
    BrowserControlNotFound, BrowserControlTimeout,
)
from agent_rocko.web_research import BrowserResearch
from .test_browser_control import _context, _runtime, _FakeDriver, _FakeFactory, _FakeResourceBroker
from .test_web_research import Pages


@pytest.mark.parametrize('ending', ['cancel', 'timeout'])
def test_runtime_stopped_research_keeps_original_failure_and_releases_resources(tmp_path, ending):
    entered, release, stopping = (threading.Event() for _ in range(3))
    cancel = threading.Event()
    events = []

    class Driver(_FakeDriver):
        def navigate(self, *args, **kwargs):
            entered.set()
            assert release.wait(5), 'driver release handshake timed out'
            return super().navigate(*args, **kwargs)

    class Factory(_FakeFactory):
        def open_session(self, **kwargs):
            driver = Driver(events=events)
            self.drivers.append(driver)
            return driver

    factory = Factory()
    runtime = _runtime(tmp_path, factory, resource_broker=_FakeResourceBroker(events=events))
    original_stop = runtime._stop_record
    def stopping_record(*args, **kwargs):
        stopping.set()
        return original_stop(*args, **kwargs)
    runtime._stop_record = stopping_record
    original_navigate = runtime.navigate
    def navigate(context, **kwargs):
        return original_navigate(context, **{**kwargs, 'timeout_seconds': 1})
    runtime.navigate = navigate
    context = replace(_context(), cancel_event=cancel,
                      deadline_monotonic_ns=time.monotonic_ns() + 30_000_000_000)
    errors = []
    def read():
        try:
            BrowserResearch(runtime)._page(context, 'https://example.com/')
        except BaseException as exc:
            errors.append(exc)
    thread = threading.Thread(target=read)
    thread.start()
    try:
        assert entered.wait(3)
        if ending == 'cancel':
            cancel.set()
        assert stopping.wait(3)
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert len(errors) == 1
    expected = BrowserControlCancelled if ending == 'cancel' else BrowserControlTimeout
    assert isinstance(errors[0], expected), repr(errors[0])
    assert events[-3:] == ['driver.close', 'activity.stop', 'lease.release']
    assert runtime.list_sessions(_context())['sessions'] == []
    assert factory.drivers[0].closed


@pytest.mark.parametrize('inside_outer_error', [False, True])
def test_successful_page_with_missing_session_cleanup_never_becomes_success(inside_outer_error):
    class MissingOnClose(Pages):
        def close_session(self, context, sid):
            super().close_session(context, sid)
            raise BrowserControlNotFound('browser session was not found')

    browser = MissingOnClose(occupied=1)
    context = replace(_context(), deadline_monotonic_ns=time.monotonic_ns()+30_000_000_000)
    def check():
        with pytest.raises(BrowserControlNotFound):
            BrowserResearch(browser)._page(context, 'https://one.example/article')
    if inside_outer_error:
        try:
            raise ValueError('unrelated handled caller error')
        except ValueError:
            check()
    else:
        check()
    assert browser.closed == ['1'] and not browser.sessions


def test_other_cleanup_failure_remains_visible_after_failed_navigation():
    class FailedCleanup(Pages):
        def navigate(self, context, **kwargs):
            raise BrowserControlTimeout('browser operation timed out')

        def close_session(self, context, sid):
            raise BrowserControlDriverFailure('browser cleanup is incomplete')

    context = replace(_context(), deadline_monotonic_ns=time.monotonic_ns()+30_000_000_000)
    with pytest.raises(BrowserControlDriverFailure, match='cleanup is incomplete'):
        BrowserResearch(FailedCleanup(occupied=1))._page(context, 'https://one.example/article')
