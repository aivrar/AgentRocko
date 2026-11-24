"""Unstarted deliveries follow a new selection; admitted work remains pinned."""
from contextlib import contextmanager
from dataclasses import replace

import pytest

from agent_rocko.model_harness_runtime import HarnessNotificationDeferred
from agent_rocko.model_route_switching import read_pin
from .test_notification_model_admission import env
from .test_notification_mediated_admission import _Host
from .test_model_route_switching import choose, metadata
from .test_orchestrator_fabric import _Executor, _ModelRouteResolver


@pytest.mark.parametrize('boundary', ['conversation_busy', 'resource_capacity'])
def test_deferred_notice_can_follow_switch_even_if_original_model_disappears(env, monkeypatch, boundary):
    host = _Host(env.fabric, env.provider)
    second = _Executor(env.provider.route.provider_id, 'second-model', 'delivered on selected model', 18002)
    second.route = replace(second.route, privacy=env.provider.route.privacy)
    resolver = _ModelRouteResolver({'endpoint:second': second})
    resolver.configured_model_routes = lambda: [metadata('endpoint:second', second)]
    host.fabric.model_route_execution_resolver = resolver
    arguments = dict(capsule_id='rocko', notice=host.notice, validate_notice=host.validate)
    # Inject each real deferral boundary after canonical notice validation.
    with monkeypatch.context() as patch:
        if boundary == 'conversation_busy':
            def deferred(*args, **kwargs):
                raise HarnessNotificationDeferred(boundary)
            patch.setattr(host.runtime, '_notify_locked', deferred)
        else:
            @contextmanager
            def deferred(*args, **kwargs):
                raise HarnessNotificationDeferred(boundary)
                yield  # pragma: no cover
            patch.setattr(host.fabric, '_notification_model_admission', deferred)
        with pytest.raises(HarnessNotificationDeferred, match=boundary):
            host.fabric.notify(**arguments)
    assert env.provider.requests == second.requests == []
    assert read_pin(host.fabric, host.capsule, host.notice.request_id) is None
    choose(host.fabric, 'endpoint:second')
    host.runtime.worker = None  # The old inherited provider is no longer available.
    completed = host.fabric.notify(**arguments)
    assert completed['status'] == 'completed'
    assert completed['result']['requested_model'] == 'second-model'
    assert len(second.requests) == 1 and env.provider.requests == []
    saved = read_pin(host.fabric, host.capsule, host.notice.request_id)
    assert saved['model_route_ref'] == 'endpoint:second'
    assert host.fabric.notify(**arguments)['replayed'] is True
    assert len(second.requests) == 1
    assert env.broker.snapshot()['active_count'] == 0
