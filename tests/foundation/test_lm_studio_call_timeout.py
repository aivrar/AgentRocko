"""Saved call limits reach real managed HTTP execution without relaxing cancellation."""
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import model_provider
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.harness_settings import HarnessSettingsStore, defaults, startup_environment
from agent_rocko.lm_studio_lifecycle import LMStudioLifecycle
from agent_rocko.mediated_model_tools import _TaskBudget
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
from agent_rocko.orchestration_workflow import _Cancellation
from agent_rocko.resource_contracts import ResourceBudget
from .test_lm_studio_lifecycle import SDK, load, vector
from .test_model_provider_deadlines import peer, request


def managed_route(tmp_path, http_peer, environment):
    sdk = SDK()
    sdk.endpoint = sdk.api_endpoint = http_peer.route.endpoint.removesuffix('/v1')
    broker = GlobalResourceBroker(tmp_path / 'broker.sqlite3',
        ResourceBudget(vector(16 * 1024**3, 12 * 1024**3), vector(), vector()))
    manager = LMStudioLifecycle.from_environment(tmp_path, sdk, broker, 'timeout-test', environment=environment)
    loaded = load(manager)
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.lm_studio_manager = manager
    executor = resolver.resolve('model-route:lmstudio/' + loaded['instance_id'],
                                capsule_id='worker', dispatch_id='deadline-test')
    return manager, broker, executor


@pytest.mark.parametrize('saved,override,expected', [(240, None, 240), (240, '180', 180), (None, None, 120)])
def test_saved_timeout_reaches_complete_managed_http_route(tmp_path, monkeypatch, saved, override, expected):
    settings = HarnessSettingsStore(tmp_path)
    settings.save({**defaults(), 'model_timeout_seconds': saved},
                  expected_revision=0, command_id='save-limit', actor_id='operator')
    launch = {} if override is None else {'AR_HARNESS_MODEL_TIMEOUT_SECONDS': override}
    environment = {**launch, **startup_environment(HarnessSettingsStore(tmp_path).snapshot(), launch)}
    controls = []
    original = model_provider.HTTPExecutionControl

    class ObservedControl(original):
        def __init__(self, seconds, cancellation, *rest):  # the control also takes the call watch now
            controls.append(seconds)
            super().__init__(seconds, cancellation, *rest)

    monkeypatch.setattr(model_provider, 'HTTPExecutionControl', ObservedControl)
    with peer('success') as http_peer:
        manager, broker, executor = managed_route(tmp_path, http_peer, environment)
        try:
            # Later environment changes cannot alter already composed executors.
            environment['AR_HARNESS_MODEL_TIMEOUT_SECONDS'] = '1'
            result = executor.execute(request(stream=False))
            assert result.content == 'ok'
            assert controls == [expected] and manager._active == {}
            assert len(http_peer.requests) == 1 and http_peer.disconnected.wait(1)
        finally:
            manager.stop()
        assert not broker.active_leases()


@pytest.mark.parametrize('invalid', ['not-a-number', 'nan', 'inf', '0', '3601'])
def test_invalid_startup_limit_refuses_before_ownership_or_sdk_work(tmp_path, invalid):
    sdk = SDK()
    with pytest.raises(ValueError):
        LMStudioLifecycle.from_environment(tmp_path, sdk, None, 'invalid',
            environment={'AR_HARNESS_MODEL_TIMEOUT_SECONDS': invalid})
    assert sdk.loads == 0 and not (tmp_path / 'lm-studio').exists()


@pytest.mark.parametrize('cause', ['call', 'task', 'workflow', 'user'])
def test_long_configured_call_still_obeys_shorter_deadlines_and_releases_slot(tmp_path, cause):
    with peer('headers') as http_peer:
        manager, broker, executor = managed_route(tmp_path, http_peer,
            {'AR_HARNESS_MODEL_TIMEOUT_SECONDS': '0.2' if cause == 'call' else '240'})
        setter = None
        budget = None
        try:
            now = time.time_ns()
            caller = threading.Event()
            parent = _Cancellation(SimpleNamespace(cancellation_requested=lambda: False),
                                   caller, now + (200_000_000 if cause == 'workflow' else 5_000_000_000))
            budget = _TaskBudget(parent, time.time_ns,
                deadline_ns=now + (200_000_000 if cause == 'task' else 5_000_000_000),
                observed_wall_ns=now, attached_wall_ns=now, attached_monotonic_ns=time.monotonic_ns())
            if cause == 'user':
                def cancel_after_request():
                    assert http_peer.entered.wait(2)
                    caller.set()
                setter = threading.Thread(target=cancel_after_request)
                setter.start()
            started = time.monotonic()
            with pytest.raises(ModelProviderError) as error:
                executor.execute(request(stream=False), cancellation=budget)
            assert error.value.code == ('timeout' if cause == 'call' else 'cancelled')
            assert time.monotonic() - started < 2
            assert manager._active == {} and http_peer.disconnected.wait(1)
            if cause != 'call':
                with pytest.raises(ModelProviderError) as classified:
                    budget.check()
                assert classified.value.code == {'task': 'task_timeout', 'workflow': 'workflow_timeout',
                                                  'user': 'cancelled'}[cause]
        finally:
            if setter is not None:
                setter.join(2)
                assert not setter.is_alive()
            manager.stop()
        assert not broker.active_leases()
