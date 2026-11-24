"""Bounded render reads wait without starting, cancelling or recovering work."""
from dataclasses import replace
import threading
import time

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.vme_application_services import build_vme_render_application_service_binding
from .test_vme_render_runtime import _BlockingH2Runner, _text_render_runtime, _wait_idle


@pytest.fixture
def rendering(tmp_path):
    runtime, _, saved = _text_render_runtime(tmp_path, owner_instance_id='bounded-render-wait')
    runner = _BlockingH2Runner(tmp_path / 'gated-native')
    runtime.process_runner = runner
    runtime.render({'kind': 'named', 'name': 'Title'}, expected_revision=saved['revision'],
        expected_change_token=None, operation_id='one-render', owner_id='owner', idempotency_key='one-render')
    assert runner.entered.wait(3)
    context = ApplicationServiceContext('wait-read', ApplicationPrincipal.internal('owner', ('vme:render',)))
    try:
        yield runtime, runner, build_vme_render_application_service_binding(runtime), context
    finally:
        runner.release.set()
        runtime.shutdown()


def status(binding, context, **values):
    return binding.handler(context, dict(action='operation', operation_id='one-render', **values))['operation']


def test_wait_returns_finished_original_without_resubmitting(rendering):
    runtime, runner, binding, context = rendering
    release = threading.Timer(.05, runner.release.set)
    release.start()
    try:
        result = status(binding, context, wait_seconds=20)
    finally:
        release.join(1)
    assert result['state'] == 'completed'
    assert result['result']['output_artifact']['artifact_id'].startswith('sha256:')
    calls = tuple(runner.calls)
    assert status(binding, context, wait_seconds=20) == result
    assert tuple(runner.calls) == calls
    _wait_idle(runtime, 'one-render')


@pytest.mark.parametrize('reason', ['cancelled', 'deadline'])
def test_ending_read_does_not_cancel_the_background_render(rendering, reason):
    runtime, runner, binding, context = rendering
    cancel = threading.Event()
    context = replace(context, cancel_event=cancel,
        deadline_monotonic_ns=time.monotonic_ns() + (30_000_000 if reason == 'deadline' else 5_000_000_000))
    timer = threading.Timer(.03, cancel.set) if reason == 'cancelled' else None
    if timer:
        timer.start()
    try:
        with pytest.raises(ApplicationServiceError) as refused:
            status(binding, context, wait_seconds=20)
        assert refused.value.code == ('vme.request_cancelled' if reason == 'cancelled' else 'vme.deadline_exceeded')
        assert not runner.cancelled.is_set()
        assert runtime.operation('one-render', 'owner')['state'] == 'reserved'
    finally:
        if timer:
            timer.join(1)
    runner.release.set()
    _wait_idle(runtime, 'one-render')
    assert runtime.operation('one-render', 'owner')['state'] == 'completed'


def test_wait_bound_and_default_leave_job_running(rendering):
    runtime, runner, binding, context = rendering
    before = status(binding, context)
    assert before['state'] == 'reserved'  # The first native preflight is held.
    assert status(binding, context, wait_seconds=1) == before
    assert not runner.cancelled.is_set() and not runner.release.is_set()
    assert runtime.operation('one-render', 'owner')['state'] == 'reserved'


@pytest.mark.parametrize('value', [True, -1, 21, 1.5, '1'])
def test_wait_bounds_reject_before_any_work(rendering, value):
    runtime, _, binding, context = rendering
    before = runtime.operations.require_owned('one-render', 'owner')
    with pytest.raises(ApplicationServiceError) as refused:
        status(binding, context, wait_seconds=value)
    assert refused.value.code == 'vme.invalid_request'
    assert runtime.operations.require_owned('one-render', 'owner') == before


def test_wait_keeps_same_owner_boundary(rendering):
    runtime, _, binding, context = rendering
    other = replace(context, principal=ApplicationPrincipal.internal('someone-else', ('vme:render',)))
    with pytest.raises(ApplicationServiceError) as refused:
        status(binding, other, wait_seconds=20)
    assert refused.value.status == 404
    assert runtime.operation('one-render', 'owner')['state'] == 'reserved'


@pytest.mark.parametrize("change", ["revoked", "expired"])
def test_human_visibility_ending_during_wait_hides_finished_result(tmp_path, change):
    from types import SimpleNamespace
    runtime, _, saved = _text_render_runtime(tmp_path, owner_instance_id="human-wait")
    runner = _BlockingH2Runner(tmp_path / "gated-native")
    runtime.process_runner = runner
    runtime.render({"kind": "named", "name": "Title"}, expected_revision=saved["revision"],
        expected_change_token=None, operation_id="one-render", owner_id="capsule/owner",
        idempotency_key="one-render")
    assert runner.entered.wait(3)
    grant = SimpleNamespace(revoked=False, expires_at_ns=time.time_ns() + 5_000_000_000, checks=0)
    def allowed(**values):
        assert values == {"principal_id": "human", "capsule_id": "owner", "permission": "read_content"}
        grant.checks += 1
        return not grant.revoked and time.time_ns() < grant.expires_at_ns
    fabric = SimpleNamespace(capsule_permission_allowed=allowed)
    binding = build_vme_render_application_service_binding(runtime, fabric=fabric)
    context = ApplicationServiceContext("human-wait", ApplicationPrincipal.internal("human", ("vme:render",)))
    def end_visibility():
        assert grant.checks >= 1
        if change == "revoked":
            grant.revoked = True
        else:
            grant.expires_at_ns = time.time_ns()
        runner.release.set()
    timer = threading.Timer(.05, end_visibility)
    timer.start()
    try:
        with pytest.raises(ApplicationServiceError) as refused:
            status(binding, context, wait_seconds=20)
        assert refused.value.status == 404
        assert grant.checks >= 2 and not runner.cancelled.is_set()
        _wait_idle(runtime, "one-render")
        assert runtime.operation("one-render", "capsule/owner")["state"] == "completed"
    finally:
        timer.join(1)
        runner.release.set()
        runtime.shutdown()
