"""Configured creative billing is still an explicit decision, including Full auto."""
import json
import time
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.first_party_ui import (
    FIRST_PARTY_UI_INITIAL_SCOPES, FirstPartyUiSessionAuthority,
    FirstPartyUiHttpAdapter, load_first_party_ui_owner,
)
from agent_rocko.hosted_media_application_services import build_hosted_media_application_service_binding
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from .test_first_party_ui import _open_session, _service_headers, _request, ORIGIN
from .test_hosted_media_protocol import request
from .test_hosted_media_runtime import runtime
from .test_task_execution_authorization import task, grant  # noqa: F401


def test_configured_hosted_video_still_refuses_unapproved_billing_in_ui_and_model_tools(tmp_path, task):  # noqa: F811 - imported pytest fixture
    class NoNetwork:
        def run(self, *args, **kwargs):
            pytest.fail("Unapproved hosted work reached the native/provider boundary")
    service = runtime(tmp_path, runner=NoNetwork())
    services = build_application_service_registry((build_hosted_media_application_service_binding(service),))
    try:
        authority = FirstPartyUiSessionAuthority(FIRST_PARTY_UI_INITIAL_SCOPES,
            owner_principal_id=load_first_party_ui_owner(tmp_path))
        adapter = FirstPartyUiHttpAdapter(services, authority, ORIGIN)
        _, issued, token = _open_session(adapter)
        def invoke(payload):
            return adapter.handle(_request('POST','/api/ui/v1/media/hosted',
                headers=_service_headers(token,issued['csrf_token'],'configured-billing-'+payload['action'],mutation=True),
                body=json.dumps(payload).encode()))
        info = invoke({'action':'capabilities'})
        assert info.status == 200
        caps = json.loads(info.body)['result']
        assert caps['available'] and caps['credentials']
        assert caps['cli_subscription_accepted'] is False
        assert next(p for p in caps['providers'] if p['id']=='xai')['video']['available']
        before = service.list()
        unapproved = {'action':'submit','request':request(kind='video', billing_confirmed=False),
                      'idempotency_key':'configured-not-approved'}
        refused = invoke(unapproved)
        assert refused.status == 400, refused.body
        assert 'charges' in json.loads(refused.body)['error']['message']
        assert service.list() == before
        tools = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
            services,principal_id='capsule/rocko'))
        read = tools.resolve('application.media.hosted','1.0.0')
        effects = tools.resolve('application.media.hosted.effects','1.0.0')
        assert effects.definition.approval_required
        context = MediatedToolContext(workspace_root=tmp_path,operation_id='hosted-test',workload_id='work',
            invocation_id='call',lease_id='lease',fencing_token=1,started_at_ns=time.time_ns())
        with pytest.raises(ValueError,match='not permitted'):
            read.handler(context,{'payload_json':json.dumps(unapproved)})
        # Non-auto-eligible tools exit before inspecting runtime or a saved grant.
        grant(task)
        auto = task[2]
        assert auto.authorize(SimpleNamespace(tool_id=effects.definition.tool_id,
            arguments={'payload_json':json.dumps(unapproved)})) is None
    finally:
        service.close()
