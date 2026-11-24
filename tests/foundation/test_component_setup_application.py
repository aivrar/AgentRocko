"""Public setup admissions retain exact requests and authenticated ownership."""
import copy
import time
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.component_setup_jobs import ComponentSetupJobs
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.optional_components import OptionalComponentStateAuthority
from tests.foundation.test_component_setup_jobs import Manager, finish
from tests.foundation.test_mediated_application_services import _specialist_service


class PublicManager(Manager):
    qualified_pack_ids=()
    acquisition_available=True
    def review(self, component_ids, **kwargs):
        if self.changed:
            raise RuntimeError('completed request must not re-review changed state')
        assert component_ids==self.bundle['component_plan']['selected_components']
        return copy.deepcopy(self.bundle)
    def recover(self): raise AssertionError('unexpected recovery')
    def verify(self, *_): raise AssertionError('unexpected verification')
    def set_enabled(self, *_): raise AssertionError('unexpected enable')
    def release(self, *_): raise AssertionError('unexpected release')


def context(owner='capsule/owner'):
    return ApplicationServiceContext('setup-api',ApplicationPrincipal.internal(owner,('components:manage','components:read')))


def test_api_setup_replays_after_install_and_derives_owner_from_context(tmp_path):
    manager=PublicManager(hold=True)
    jobs=ComponentSetupJobs(tmp_path/'jobs',pack_manager=manager)
    service_manager=SimpleNamespace(**{name:getattr(manager,name) for name in
        ('review','acquire','install','recover','verify','set_enabled','qualified_pack_ids','acquisition_available')},
        release=lambda *_: None)
    bindings={b.capability_id:b for b in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path/'components'),pack_manager=service_manager,component_setup_jobs=jobs)}
    manage=bindings['components.manage'].handler
    payload={'action':'setup_start','confirmed':True,'operation_id':'my-setup',
        'review_reference':{'component_ids':['inference.fixture'],'review_sha256':'a'*64,
            'confirm_expensive':True,'repair_components':[]},
        'accepted_license_sha256':manager.bundle['required_license_acceptances']}
    try:
        with pytest.raises(ApplicationServiceError):
            manage(context(),{**payload,'owner_id':'user'})
        assert not manager.calls
        admitted=manage(context(),payload)
        assert admitted['owner_id']=='capsule/owner'
        with pytest.raises(ApplicationServiceError):
            manage(context('capsule/other'),{'action':'setup_cancel','job_id':admitted['job_id']})
        manager.release.set();completed=finish(jobs,admitted['job_id'])
        replay=manage(context(),payload)
        assert replay['receipt_sha256']==completed['receipt_sha256'] and len(manager.calls)==2
        changed={**payload,'review_reference':{**payload['review_reference'],'component_ids':['other']}}
        with pytest.raises(ApplicationServiceError):manage(context(),changed)
        observed=bindings['components.read'].handler(context(),{'action':'setup_status','job_id':admitted['job_id']})
        assert observed['state']=='completed' and not observed['cleanup']['required']
    finally:
        manager.release.set();jobs.stop()


def test_new_typed_review_is_compact_and_setup_requires_approval(tmp_path):
    calls=[];services=_specialist_service('components.manage',calls)
    catalog=application_service_tool_catalog(services,principal_id='capsule/rocko',discovery_version=63)
    registry=default_mediated_tool_registry(application_tool_catalog=catalog,discovery_version=63)
    ctx=MediatedToolContext(workspace_root=tmp_path,operation_id='op',workload_id='work',
        invocation_id='call',lease_id='lease',fencing_token=1,started_at_ns=time.time_ns())
    review=registry.resolve('application.components.review_installation','1.1.0')
    assert not review.definition.approval_required
    review.handler(ctx,review.definition.validate_arguments({'component_ids':['inference.sglang']}))
    assert calls[-1]['payload']['summary'] is True
    for name in ('setup_start','setup_cancel','setup_remove'):
        assert registry.resolve('application.components.'+name,'1.0.0').definition.approval_required
    assert not registry.resolve('application.components.setup_status','1.0.0').definition.approval_required
    old=application_service_tool_catalog(services,principal_id='capsule/rocko',discovery_version=62)
    previous=default_mediated_tool_registry(application_tool_catalog=old,discovery_version=62)
    previous.resolve('application.components.review_installation','1.0.0')
    with pytest.raises(Exception):previous.resolve('application.components.setup_start','1.0.0')
