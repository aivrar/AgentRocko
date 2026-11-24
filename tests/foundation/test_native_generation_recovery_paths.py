"""Operator-facing recovery and native metadata interruption boundaries."""
from types import SimpleNamespace
import pytest

from agent_rocko.native_component_product import NativeComponentProductService
from agent_rocko.native_component_release import NativeComponentReleaser, NativeComponentReleaseError
from agent_rocko.resource_contracts import ResourceVector, ResourceBudget
from agent_rocko.global_resource_broker import GlobalResourceBroker
from .test_native_generation_continuity import COMPONENT, setup, offer, adopt
from .test_component_catalog_transition import approval


@pytest.mark.parametrize('finish',['replay','abort'])
def test_native_metadata_recovers_after_state_cas(tmp_path,monkeypatch,finish):
    t=setup(tmp_path);original=t.state.path.read_bytes()
    _,_,state,manager=offer(t,tmp_path)
    reviewed=manager.review_native_catalog_upgrade(t.catalog,expected_active_build_id='installed-test',
        operation_id='adopt-b',created_at_ns=10)
    apply=state._apply_catalog_transition
    def crash(*args,**kwargs):
        apply(*args,**kwargs)
        raise SystemExit('after CAS')
    monkeypatch.setattr(state,'_apply_catalog_transition',crash)
    with pytest.raises(SystemExit):
        manager.apply_native_catalog_upgrade(t.catalog,reviewed,approval(reviewed),observed_at_ns=12)
    monkeypatch.setattr(state,'_apply_catalog_transition',apply)
    if finish=='replay':
        assert manager.apply_native_catalog_upgrade(t.catalog,reviewed,approval(reviewed),observed_at_ns=13)['replayed']
    else:
        manager.abort_catalog_transition(t.catalog,reviewed,approval(reviewed),observed_at_ns=13)
        assert t.state.path.read_bytes()==original


def test_product_fresh_release_review_recovers_committed_old_generation(tmp_path,monkeypatch):
    import agent_rocko.native_component_product as product
    t=setup(tmp_path);_,new,state,manager=offer(t,tmp_path);adopt(t,manager)
    releaser=NativeComponentReleaser(state_authority=state,operation_log=t.log,install_root=t.root)
    old_review=releaser.plan(t.old)
    def crash(*args):raise SystemExit('after release state commit')
    monkeypatch.setattr(releaser,'_complete',crash)
    with pytest.raises(SystemExit):
        releaser.release(t.old,old_review,confirmed=True,operation_id='release-a')
    monkeypatch.setattr(product,'load_optional_component_catalog',lambda:state.catalog)
    monkeypatch.setattr(product,'resolve_qualified_native_component_lock',lambda _: (tmp_path/'lock.json',new))
    monkeypatch.setattr(product,'sys',SimpleNamespace(platform='linux'))
    resources=ResourceVector(100,16*1024**2,0,0,0,{})
    zero=ResourceVector(0,0,0,0,0,{})
    release_broker=GlobalResourceBroker(tmp_path/'release-resources.db',ResourceBudget(resources,zero,zero))
    monkeypatch.setattr(product,'global_resource_broker_from_environment',lambda **_:SimpleNamespace(
        broker=release_broker,configuration=SimpleNamespace(activity_resources={'component_release':resources},
            owner_instance_id='fixture-owner',lease_duration_seconds=30)))
    service=NativeComponentProductService(state_root=t.state.state_root,cache_root=tmp_path/'cache',
        log_root=tmp_path/'logs',install_root=t.root,
        lock_resolver=product.resolve_qualified_native_component_lock)  # Source236: bound as a default argument
    with pytest.raises(NativeComponentReleaseError,match='lock'):
        service.release(COMPONENT,old_review,confirmed=True,operation_id='old-review-retry')
    fresh=service.plan_release(COMPONENT)
    assert fresh['action']=='no_changes'
    result=service.release(COMPONENT,fresh,confirmed=True,operation_id='recover-committed-release')
    assert result.status=='no_changes' and len(result.recovered_release_ids)==1
    assert not (t.root/'.component-releases'/result.recovered_release_ids[0]).exists()
    assert not t.broker.active_leases()
    assert not release_broker.active_leases()
