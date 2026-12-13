"""Revoking a delegated read during a bounded wait cannot disclose its result."""
from dataclasses import replace
import threading
import time

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceError
from .test_creator_production_delegation import prepared


def test_delegated_wait_rechecks_real_permission_after_the_worker_finishes(tmp_path):
    runtime, provider, manager, render, owner, human, request, fabric = prepared(tmp_path)
    observer = replace(human, principal=ApplicationPrincipal.internal('observer', human.principal.scopes))
    fabric.grant_visibility(grant_id='wait-observer-read', subject_capsule_id='rocko', grantee_kind='user',
        grantee_id='observer', scope_kind='capsule', scope_id='rocko', permissions=['read_content'],
        expires_at_ns=None, command_id='wait-observer-read')
    provider.hold = True
    timer = None
    try:
        runtime.start(owner, request)
        assert provider.entered.wait(3)

        def revoke_and_finish():
            fabric.revoke_visibility(grant_id='wait-observer-read', command_id='revoke-wait-observer')
            provider.hold = False

        timer = threading.Timer(0.15, revoke_and_finish)
        timer.start()
        with pytest.raises(ApplicationServiceError) as error:
            runtime.binding(fabric=fabric).handler(observer, dict(action='status',
                production_id='production-one', wait_seconds=3, summary=True))
        assert error.value.status == 404
        deadline = time.monotonic() + 3.0
        status = runtime.status('production-one', owner.principal.principal_id)
        while status['state'] == 'running' and time.monotonic() < deadline:
            time.sleep(0.02)
            status = runtime.status('production-one', owner.principal.principal_id)
        assert status['state'] == 'awaiting_review'
        assert len(provider.jobs) == 2 and not render.calls
    finally:
        if timer is not None:
            timer.join(1)
        provider.hold = False
        runtime.shutdown()
        runtime.speech.shutdown()
