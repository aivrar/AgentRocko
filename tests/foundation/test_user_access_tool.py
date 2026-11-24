"""Sharing is an exact approved projection, never an arbitrary grant envelope."""
import pytest
from agent_rocko.mediated_application_services import _typed_request,typed_application_payload,application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_orchestrator_tool_route_catalog import _context
from .test_mediated_application_services import _specialist_service

TOOL='application.orchestrators.share_agent_with_user'


@pytest.mark.parametrize('access',['chat','read'])
def test_share_projection_keeps_exact_user_scope_and_approval(tmp_path,access):
    calls=[];services=_specialist_service('orchestrators.manage',calls)
    catalog=application_service_tool_catalog(services,principal_id='capsule/rocko',discovery_version=86)
    registry=default_mediated_tool_registry(application_tool_catalog=catalog,discovery_version=86)
    tool=registry.resolve(TOOL,'1.0.0')
    assert tool.definition.approval_required is True
    args={'capsule_id':'child','access':access}
    tool.handler(_context(tmp_path),tool.definition.validate_arguments(args))
    p=calls[-1]['payload']
    assert p['subject_capsule_id']==p['scope_id']=='child'
    assert p['grantee_kind']==p['grantee_id']=='user' and p['scope_kind']=='capsule'
    assert p['expires_at_ns'] is None
    assert ('publish_content' in p['permissions'])==(access=='chat')
    assert ('send_messages' in p['permissions'])==(access=='chat')
    assert not set(p['permissions'])&{'change_authority','control_lifecycle','adjust_budget','delegate_objective','archive_export'}
    request=_typed_request(TOOL,'capsule/rocko',discovery_version=86)
    assert typed_application_payload(request,args,capability_id='orchestrators.manage')==p
    for key in ['permissions','grantee_id','scope_id','grant_id','command_id']:
        with pytest.raises(ValueError):typed_application_payload(request,{**args,key:'override'},capability_id='orchestrators.manage')


def test_historical_catalog_keeps_its_old_shape():
    assert _typed_request(TOOL,'capsule/rocko',discovery_version=85) is None
    for version in [78,84,85]:
        old=_typed_request('application.orchestrators.create','capsule/rocko',discovery_version=version)
        assert 'deletable_paths' not in old['schema']['properties']['conversation']['properties']['project_task']['properties']
    current=_typed_request('application.orchestrators.create','capsule/rocko',discovery_version=86)
    assert 'deletable_paths' in current['schema']['properties']['conversation']['properties']['project_task']['properties']
