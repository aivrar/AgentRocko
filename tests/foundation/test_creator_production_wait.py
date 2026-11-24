"""A bounded progress read never holds up or controls its background producer."""
from dataclasses import replace
import threading
import time

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceError
from .test_creator_production import act, production


@pytest.fixture
def running(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    provider.hold = True
    runtime.start(context, request)
    assert provider.entered.wait(3)
    try:
        yield runtime, provider, render, context
    finally:
        provider.hold = False
        runtime.shutdown()
        runtime.speech.shutdown()


def test_wait_returns_review_checkpoint_without_blocking_the_worker(running):
    runtime, provider, render, context = running
    release = threading.Timer(0.15, lambda: setattr(provider, 'hold', False))
    release.start()
    try:
        result = act(runtime, context, 'status', summary=True, wait_seconds=3)
        assert result['state'] == 'awaiting_review', result
        assert not result['active'] and result['review_token']
        assert result['output_artifact'] is None
        assert len(provider.jobs) == 2 and not render.calls
    finally:
        release.join(1)


def test_wait_limit_returns_running_and_does_not_cancel_or_restart(running):
    runtime, provider, render, context = running
    immediate = act(runtime, context, 'status', summary=True)
    started = time.monotonic()
    result = act(runtime, context, 'status', summary=True, wait_seconds=1)
    elapsed = time.monotonic() - started
    assert 0.9 <= elapsed < 3
    assert result == immediate
    assert result['active'] and provider.hold
    assert not render.calls
    assert not any(call['action'] == 'cancel' for call in provider.calls)


@pytest.mark.parametrize('reason', ['cancelled', 'deadline_exceeded'])
def test_wait_honors_caller_stop_without_stopping_the_producer(running, reason):
    runtime, provider, render, context = running
    event = threading.Event()
    context = replace(context, cancel_event=event) if reason == 'cancelled' else replace(
        context, deadline_monotonic_ns=time.monotonic_ns()+150_000_000)
    timer = threading.Timer(0.15, event.set)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(ApplicationServiceError) as error:
            act(runtime, context, 'status', wait_seconds=20)
        assert error.value.code == 'capability.'+reason
        assert time.monotonic() - started < 2
        assert runtime.status('production-one', 'vme-owner')['active']
        assert provider.hold and not render.calls
        assert not any(call['action'] == 'cancel' for call in provider.calls)
    finally:
        timer.join(1)


@pytest.mark.parametrize('value', [True, -1, 21, 1.5, None, '20'])
def test_invalid_wait_is_refused_without_controlling_work(running, value):
    runtime, provider, render, context = running
    with pytest.raises(ApplicationServiceError, match='wait_seconds'):
        act(runtime, context, 'status', wait_seconds=value)
    assert provider.hold and not render.calls


def test_wrong_owner_is_denied_before_wait(running):
    runtime, provider, render, context = running
    other = replace(context, principal=ApplicationPrincipal.internal('other', context.principal.scopes))
    started = time.monotonic()
    with pytest.raises(ApplicationServiceError) as error:
        act(runtime, other, 'status', wait_seconds=20)
    assert error.value.status == 404 and time.monotonic()-started < 1
    assert provider.hold and not render.calls
