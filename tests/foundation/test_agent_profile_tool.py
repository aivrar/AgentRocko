"""Exact profile requests are validated before a human sees an effect card."""
from copy import deepcopy
import json
import pytest
from agent_rocko.mediated_application_services import application_service_tool_catalog,_typed_request
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_mediated_application_services import _specialist_service
from .test_orchestrator_tool_route_catalog import _context
from .test_agent_profiles import profile


def registry(calls):
    services=_specialist_service('orchestrators.manage',calls,result={'revision':2})
    return default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services,principal_id='capsule/rocko',discovery_version=88),discovery_version=88)


def request():
    p=profile();p['template'].pop('model_route_ref')
    return dict(profiles=[p],expected_revision=1,command_id='save-profile')


def test_typed_profile_save_keeps_the_exact_service_and_effect_boundary(tmp_path):
    calls=[];tool=registry(calls)._entries['application.orchestrators.save_agent_profiles']
    assert tool.definition.effect=='external_effect' and tool.definition.approval_required
    tool.handler(_context(tmp_path),tool.validate_arguments(request()))
    from agent_rocko.agent_profiles import profile_tool_payload
    assert calls[-1]['payload']=={'action':'profiles_save','preserve_existing':True,**profile_tool_payload(request())}
    assert _typed_request(tool.definition.tool_id,discovery_version=87) is None


@pytest.mark.parametrize('change', ['observed_bad_envelope','extra_reasoning','invalid_default','boolean_revision'])
def test_invalid_profile_never_reaches_the_service_or_effect_review(change):
    calls=[];r=registry(calls)
    bad=request()
    if change=='observed_bad_envelope':
        bad={'profile':{'name':'Suite coding coordinator','reasoning_effort':'none'},'command_id':'bad'}
    elif change=='extra_reasoning':bad['profiles'][0]['template']['reasoning_effort']='none'
    elif change=='invalid_default':bad['default_profile_id']='absent'
    else:bad['expected_revision']=True
    with pytest.raises(ValueError):
        r._entries['application.orchestrators.save_agent_profiles'].validate_arguments(bad)
    generic=r._entries['application.orchestrators.manage']
    with pytest.raises(ValueError):generic.validate_arguments({'payload':{'action':'profiles_save',**bad}})
    assert not calls
