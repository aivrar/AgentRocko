"""A slow optional browser must not be reported as a user cancellation."""
import threading
import time
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import (
    BrowserControlTimeout, build_browser_control_application_service_binding,
)
from .test_browser_control import _context, _runtime, _FakeFactory, _FakeResourceBroker


def test_initialization_timeout_remains_timeout_and_releases_its_lease(tmp_path):
    factory=_FakeFactory(open_error=BrowserControlTimeout('browser session initialization timed out'))
    broker=_FakeResourceBroker()
    runtime=_runtime(tmp_path,factory,resource_broker=broker)
    binding=build_browser_control_application_service_binding(runtime)
    with pytest.raises(ApplicationServiceError) as error:
        binding.handler(_context(), {'action':'session.open'})
    assert error.value.code=='browser.timeout' and error.value.status==408
    assert not factory.drivers
    assert broker.events==['lease.admit','activity.bind','activity.stop','lease.release']
    assert runtime.stop_all()['clean']


@pytest.mark.parametrize('cancelled', [False, True])
def test_caller_deadline_and_stop_take_precedence_over_startup_ceiling(tmp_path, cancelled):
    stop=threading.Event()
    context=replace(_context(), cancel_event=stop, deadline_monotonic_ns=time.monotonic_ns()-1)
    if cancelled:stop.set()
    factory=_FakeFactory()
    runtime=_runtime(tmp_path,factory)
    binding=build_browser_control_application_service_binding(runtime)
    with pytest.raises(ApplicationServiceError) as error:
        binding.handler(context, {'action':'session.open'})
    assert error.value.code==('browser.cancelled' if cancelled else 'browser.timeout')
    assert not factory.drivers and not runtime.list_sessions(_context())['sessions']
