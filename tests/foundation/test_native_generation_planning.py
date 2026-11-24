"""Native review must select an exact generation, not just its version label."""
import copy
import json

import pytest

from agent_rocko.component_transaction import ComponentPlanRejectedError, ComponentTransactionError
from agent_rocko.native_component_installation import QualifiedNativeComponentInstaller
from agent_rocko.native_component_product import NativeComponentProductService
from agent_rocko.native_installed_authority import NativeInstalledAuthorityStore, retain_legacy_native
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.qualified_native_component import validate_qualified_native_component_lock
from .test_native_generation_continuity import COMPONENT, setup, generation, runtime
from .test_native_component_installation import _Probe, _request


@pytest.mark.parametrize('equal_size,fail_probe',[(False,False),(True,False),(False,True)])
def test_same_version_lock_replacement_uses_normal_review_and_install(tmp_path,monkeypatch,equal_size,fail_probe):
    t=setup(tmp_path); before=runtime(t)
    payload=b'new native executable\n'
    archive,new,catalog=generation(payload,t.old.target_version)
    if equal_size:
        # A qualified metadata change can have the exact same artifact size.
        data=copy.deepcopy(t.old.as_dict());data['qualification']['evidence'].append('new exact qualification')
        new=validate_qualified_native_component_lock(data);catalog=copy.deepcopy(t.catalog)
        archive=t.installer.acquirer.downloader.archive;payload=t.payload
    state=OptionalComponentStateAuthority(t.state.state_root,catalog=catalog,operation_log=t.log)
    # Same definition except size: this fixture tests normal installation rather
    # than the independently tested reviewed catalog-adoption boundary.
    saved=json.loads(state.path.read_bytes());saved['catalog_fingerprint']=state.catalog_fingerprint
    state.path.write_text(json.dumps(saved))
    installer=QualifiedNativeComponentInstaller(state_authority=state,operation_log=t.log,
        acquirer=t.installer.acquirer,install_root=t.root,probe=_Probe(payload,fail=fail_probe),
        lock_resolver=lambda _: (tmp_path/'lock.json',new))
    installer.acquirer.downloader.archive=archive
    import agent_rocko.native_component_product as product
    resolve_lock = product.resolve_qualified_native_component_lock
    monkeypatch.setattr(product, 'resolve_qualified_native_component_lock',
        lambda source: (tmp_path/'lock.json', new) if source.endswith('/fixture.json') else resolve_lock(source))
    monkeypatch.setattr(product,'load_optional_component_catalog',lambda:catalog)
    service=NativeComponentProductService(state_root=t.state.state_root,cache_root=tmp_path/'cache',
        log_root=tmp_path/'logs',install_root=t.root,
        lock_resolver=product.resolve_qualified_native_component_lock)  # Source236: bound as a default argument
    reviewed=service.plan(COMPONENT)['reviewed_plan']
    assert reviewed==installer.plan(new)
    assert reviewed['components'][0]['action']=='update'
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.component_application_services import build_component_application_service_bindings
    read = next(item for item in build_component_application_service_bindings(state, native_manager=service)
                if item.capability_id == 'components.read')
    context = ApplicationServiceContext('native-read', ApplicationPrincipal.internal('user', ('components:read',)))
    generic = read.handler(context, {'action': 'plan', 'component_ids': [COMPONENT]})
    assert generic['components'][0]['action'] == 'update'
    assert generic['native_generations'] == reviewed['native_generations']
    updates = read.handler(context, {'action': 'updates', 'component_ids': [COMPONENT]})
    assert updates['requirements'][0]['action'] == 'update'
    assert updates['checked_components'] == [COMPONENT]
    binding=reviewed['native_generations'][COMPONENT]
    assert binding['installed_lock_sha256']==t.old.lock_sha256
    assert binding['offered_lock_sha256']==new.lock_sha256
    if fail_probe:
        with pytest.raises(ComponentTransactionError):
            installer.install(new,reviewed,_request('same-version-b',2),confirmed=True,
                operation_id='same-version-b',timeout_seconds=30)
        assert runtime(t,state)==before
    else:
        installer.install(new,reviewed,_request('same-version-b',2),confirmed=True,
            operation_id='same-version-b',timeout_seconds=30)
        selected=NativeInstalledAuthorityStore(t.root).selected(COMPONENT,state.observe()['components'][COMPONENT])
        assert selected[2].lock_sha256==new.lock_sha256
        assert (t.root/'components'/COMPONENT/'bin/fixture').read_bytes()==payload
        assert installer.plan(new)['components'][0]['action']=='unchanged'
        with pytest.raises(ComponentPlanRejectedError,match='stale'):
            installer.install(new,reviewed,_request('stale-b',3),confirmed=True,
                operation_id='stale-b',timeout_seconds=30)
    assert t.broker.snapshot()['active_count']==0


def test_first_legacy_capture_syncs_new_store_parent_before_state_selection(tmp_path,monkeypatch):
    import agent_rocko.native_installed_authority as authority
    t=setup(tmp_path)
    saved=json.loads(t.state.path.read_bytes())
    saved['components'][COMPONENT].pop('installed_native_authority_sha256')
    t.state.path.write_text(json.dumps(saved))
    # Reproduce the pre-feature tree: it never had an authority directory.
    store=NativeInstalledAuthorityStore(t.root)
    for path in store.root.iterdir(): path.unlink()
    store.root.rmdir()
    events=[]
    real_sync=authority._fsync_directory
    def sync(path):
        events.append(('sync',path));return real_sync(path)
    monkeypatch.setattr(authority,'_fsync_directory',sync)
    apply=t.state.apply_install_transaction
    def select(**kwargs):
        assert ('sync',t.root) in events
        assert store.root.is_dir()
        return apply(**kwargs)
    monkeypatch.setattr(t.state,'apply_install_transaction',select)
    retain_legacy_native(t.state,COMPONENT,t.root,lock_resolver=lambda _: (tmp_path/'lock.json',t.old),
        operation_id='legacy-first-capture')
