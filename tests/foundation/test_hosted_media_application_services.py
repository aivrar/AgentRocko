from threading import Event
import json
import time

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.hosted_media_application_services import (
    HostedMediaShutdownParticipant, build_hosted_media_application_service_binding,
)
from agent_rocko.hosted_media_contracts import normalize_request
from .test_hosted_media_protocol import request
from .test_hosted_media_runtime import runtime, wait_job


def test_public_jobs_require_scope_owner_and_live_request(tmp_path):
    service = runtime(tmp_path)
    registry = build_application_service_registry((build_hosted_media_application_service_binding(service),))
    def context(owner='user', scopes=('media:hosted',), cancel=None):
        return ApplicationServiceContext(request_id='hosted-test',
            principal=ApplicationPrincipal.internal(owner, scopes), cancel_event=cancel)
    try:
        body = {'action':'submit','request':request(),'idempotency_key':'same'}
        assert registry.invoke('media.hosted', context(scopes=()), body).status == 403
        event = Event(); event.set()
        assert not registry.invoke('media.hosted', context(cancel=event), body).ok
        assert not service.runner.calls
        reply = registry.invoke('media.hosted', context(), body)
        assert reply.ok, reply
        ident = reply.result['operation']['operation_id']
        done = wait_job(service, ident)
        for action in ['status','cancel','resume','remove']:
            payload = {'action':action,'operation_id':ident}
            if action == 'remove': payload['removal_token'] = done['removal_token']
            assert registry.invoke('media.hosted', context('another'), payload).status == 404
        assert not registry.invoke('media.hosted', context('another'), {'action':'list'}).result['jobs']
        desktop = context('desktop', scopes=('media:hosted','media:hosted:manage-all'))
        assert registry.invoke('media.hosted', desktop, {'action':'status','operation_id':ident}).result['operation']['operation_id'] == ident
        assert len(registry.invoke('media.hosted', desktop, {'action':'list'}).result['jobs']) == 1
        assert registry.invoke('media.hosted', context(), body).result['operation']['state'] == 'completed'
        assert len(service.runner.calls) == 1
        assert registry.invoke('media.hosted', desktop, {'action':'remove','operation_id':ident,'removal_token':done['removal_token']}).ok
        assert HostedMediaShutdownParticipant(service).stop() == {'stopped':True}
    finally:
        service.close()


def test_video_modes_reject_controls_the_provider_ignores():
    source = ['sha256:'+'a'*64]
    normalized = normalize_request(request(kind='video',mode='edit',source_artifact_ids=source))
    assert normalized['settings'] == {}
    for settings in [{'duration':5},{'resolution':'720p'},{'aspect_ratio':'16:9'}]:
        with pytest.raises(ValueError, match='unsupported'):
            normalize_request(request(kind='video',mode='edit',source_artifact_ids=source,settings=settings))
    assert normalize_request(request(kind='video',mode='extend',source_artifact_ids=source))['settings'] == {'duration':6}
    with pytest.raises(ValueError, match='mode'):
        normalize_request(request(kind='video',model='grok-imagine-video-1.5',mode='edit',source_artifact_ids=source))


def test_native_cookie_scope_and_model_tool_effect_split(tmp_path):
    from agent_rocko.first_party_ui import (
        FIRST_PARTY_UI_INITIAL_SCOPES, FirstPartyUiSessionAuthority, FirstPartyUiHttpAdapter, load_first_party_ui_owner,
    )
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    from .test_first_party_ui import _open_session, _service_headers, _request, ORIGIN
    service = runtime(tmp_path)
    services = build_application_service_registry((build_hosted_media_application_service_binding(service),))
    try:
        authority = FirstPartyUiSessionAuthority(FIRST_PARTY_UI_INITIAL_SCOPES, owner_principal_id=load_first_party_ui_owner(tmp_path))
        adapter = FirstPartyUiHttpAdapter(services, authority, ORIGIN)
        _, issued, token = _open_session(adapter)
        response = adapter.handle(_request('POST','/api/ui/v1/media/hosted',
            headers=_service_headers(token,issued['csrf_token'],'hosted-cookie',mutation=True),body=b'{"action":"capabilities"}'))
        assert response.status == 200, response.body
        assert json.loads(response.body)['result']['available']
        tools = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(services,principal_id='capsule/rocko'))
        read = tools.resolve('application.media.hosted','1.0.0')
        effects = tools.resolve('application.media.hosted.effects','1.0.0')
        assert not read.definition.approval_required and effects.definition.approval_required
        context = MediatedToolContext(workspace_root=tmp_path,operation_id='hosted-tool',workload_id='work',
            invocation_id='call',lease_id='lease',fencing_token=1,started_at_ns=time.time_ns())
        assert read.handler(context,{'payload_json':'{"action":"capabilities"}'})['result']['schema_version'] == 1
        with pytest.raises(ValueError,match='not permitted'):
            read.handler(context,{'payload_json':json.dumps({'action':'submit','request':request(),'idempotency_key':'forbidden'})})
        assert not service.runner.calls
    finally:
        service.close()
