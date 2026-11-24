"""Render access follows explicit capsule grants without changing job ownership."""
from dataclasses import replace
import inspect
import threading
import time

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.vme_application_services import build_vme_render_application_service_binding
from .test_orchestrator_fabric import _fabric
from .test_vme_render_runtime import _text_render_runtime


def prepared(tmp_path, *, owner='capsule/rocko'):
    runtime, _, _ = _text_render_runtime(tmp_path, owner_instance_id='render-access-test')
    runtime.operations.reserve(operation_id='saved-render', owner_id=owner,
        idempotency_key='saved-render', request_sha256='1'*64,
        selector={'kind': 'named', 'name': 'Title'}, project_sha256='2'*64,
        project_revision=1, project_change_token='saved-change-token',
        input_artifact_ids=(), estimated_working_bytes=1)
    fabric = _fabric(tmp_path/'graph')
    context = ApplicationServiceContext('render-access', ApplicationPrincipal(
        'first-party-ui:owner-test', 'http', ('vme:render',), True, False))
    # Exercise the old handler for the before-fix reproduction too: its 404 is
    # the observed defect, rather than a missing keyword-argument exception.
    options = {'fabric': fabric} if 'fabric' in inspect.signature(build_vme_render_application_service_binding).parameters else {}
    binding = build_vme_render_application_service_binding(runtime, **options)
    return runtime, fabric, context, binding


def grant(fabric, actor, permissions, grant_id='observer-render'):
    fabric.grant_visibility(grant_id=grant_id, subject_capsule_id='rocko', grantee_kind='user',
        grantee_id=actor, scope_kind='capsule', scope_id='rocko', permissions=permissions,
        expires_at_ns=None, command_id=grant_id)


def test_human_can_inspect_model_render_and_events_with_existing_grants(tmp_path):
    runtime, _, context, binding = prepared(tmp_path)
    try:
        status = binding.handler(context, {'action': 'operation', 'operation_id': 'saved-render'})
        assert status['operation']['project_revision'] == 1
        assert status['operation']['state'] == 'reserved'
        events = binding.handler(context, {'action': 'events', 'operation_id': 'saved-render'})
        assert events['event_page']['events']
        assert runtime.operations.require_owned('saved-render', 'capsule/rocko').document['owner_id'] == 'capsule/rocko'
        assert not runtime.process_runner.calls
    finally:
        runtime.shutdown()


def test_read_grant_does_not_cancel_or_recover_and_revocation_hides_render(tmp_path):
    runtime, fabric, context, binding = prepared(tmp_path)
    observer = replace(context, principal=ApplicationPrincipal.internal('observer', context.principal.scopes))
    grant(fabric, 'observer', ['read_content'])
    try:
        assert binding.handler(observer, {'action': 'operation', 'operation_id': 'saved-render'})['operation']['state'] == 'reserved'
        for action in ('cancel', 'recover'):
            with pytest.raises(ApplicationServiceError) as refused:
                binding.handler(observer, {'action': action, 'operation_id': 'saved-render'})
            assert refused.value.status == 404
        fabric.revoke_visibility(grant_id='observer-render', command_id='observer-render-revoke')
        with pytest.raises(ApplicationServiceError) as refused:
            binding.handler(observer, {'action': 'operation', 'operation_id': 'saved-render'})
        assert refused.value.status == 404
        assert runtime.operation('saved-render', 'capsule/rocko')['state'] == 'reserved'
        assert not runtime.process_runner.calls
    finally:
        runtime.shutdown()


@pytest.mark.parametrize('action', ['cancel', 'recover'])
def test_control_uses_saved_owner_and_preserves_stop_and_deadline(tmp_path, monkeypatch, action):
    runtime, _, context, binding = prepared(tmp_path)
    context = replace(context, cancel_event=threading.Event(), deadline_monotonic_ns=time.monotonic_ns()+10**9)
    calls = []
    def control(operation_id, owner_id, **options):
        calls.append((operation_id, owner_id, options))
        return runtime.operation(operation_id, owner_id)
    monkeypatch.setattr(runtime, action, control)
    try:
        assert binding.handler(context, {'action': action, 'operation_id': 'saved-render'})['operation']['state'] == 'reserved'
        assert calls[0][:2] == ('saved-render', 'capsule/rocko')
        if action == 'recover':
            assert calls[0][2]['deadline_monotonic_ns'] == context.deadline_monotonic_ns
            stop = calls[0][2]['request_cancellation']
            assert not stop.is_set()
            context.cancel_event.set()
            assert stop.is_set()
        assert runtime.operations.require_owned('saved-render', 'capsule/rocko').document['owner_id'] == 'capsule/rocko'
    finally:
        runtime.shutdown()


@pytest.mark.parametrize('actor,authenticated', [('capsule/other', True), ('unknown', True), ('first-party-ui:unknown', False)])
@pytest.mark.parametrize('action', ['operation', 'events', 'cancel', 'recover'])
def test_other_model_and_ungranted_or_unauthenticated_user_get_no_access(tmp_path, actor, authenticated, action):
    runtime, fabric, context, binding = prepared(tmp_path)
    if actor == 'capsule/other':
        fabric.create_capsule(capsule_id='other', parent_capsule_id='rocko', capsule_kind='sub_orchestrator',
            origin='user', name='Other', objective='Separate authority', isolation_level='logical',
            project_ids=(), capability_ids=('history.read',), can_create_children=False,
            max_descendant_depth=0, command_id='other-create')
        fabric.grant_visibility(grant_id='other-render', subject_capsule_id='rocko', grantee_kind='capsule',
            grantee_id='other', scope_kind='capsule', scope_id='rocko', permissions=['read_content', 'control_lifecycle'],
            expires_at_ns=None, command_id='other-render')
    other = replace(context, principal=ApplicationPrincipal(actor, 'http', context.principal.scopes, authenticated, False))
    try:
        with pytest.raises(ApplicationServiceError) as refused:
            binding.handler(other, {'action': action, 'operation_id': 'saved-render'})
        assert refused.value.status == 404
        assert runtime.operation('saved-render', 'capsule/rocko')['state'] == 'reserved'
        assert not runtime.process_runner.calls
    finally:
        runtime.shutdown()


def test_human_cancel_changes_only_the_saved_model_job(tmp_path):
    runtime, _, context, binding = prepared(tmp_path)
    try:
        result = binding.handler(context, {'action': 'cancel', 'operation_id': 'saved-render'})
        assert result['operation']['state'] == 'cancelled'
        saved = runtime.operations.require_owned('saved-render', 'capsule/rocko')
        assert saved.document['owner_id'] == 'capsule/rocko'
        assert not runtime.process_runner.calls
    finally:
        runtime.shutdown()


def test_same_owner_still_works_without_fabric_and_cannot_borrow_a_user_job(tmp_path):
    runtime, _, context, binding = prepared(tmp_path, owner='private-user')
    try:
        own = replace(context, principal=ApplicationPrincipal.internal('private-user', context.principal.scopes))
        direct = build_vme_render_application_service_binding(runtime)
        assert direct.handler(own, {'action': 'operation', 'operation_id': 'saved-render'})['operation']['state'] == 'reserved'
        for selected in (direct, binding):
            with pytest.raises(ApplicationServiceError) as refused:
                selected.handler(context, {'action': 'operation', 'operation_id': 'saved-render'})
            assert refused.value.status == 404
    finally:
        runtime.shutdown()
