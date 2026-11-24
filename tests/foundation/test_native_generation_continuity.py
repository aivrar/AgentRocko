"""Real tiny archives exercise installed/offer separation and interrupted updates."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.component_transaction import ComponentTransactionExecutor, ComponentTransactionError
from agent_rocko.inference_model_resolution import InferenceRuntimeResolver
from agent_rocko.native_component_installation import QualifiedNativeComponentInstaller
from agent_rocko.native_component_release import NativeComponentReleaser
from agent_rocko.native_installed_authority import NativeInstalledAuthorityStore, retain_legacy_native
from agent_rocko.optional_components import OptionalComponentStateAuthority, OptionalComponentStateError, load_optional_component_catalog
from agent_rocko.qualified_native_component import QualifiedNativeArchiveInstallDriver, validate_qualified_native_component_lock
from agent_rocko.rootfs_component_replacement import RootfsComponentReplacementAuthority
from agent_rocko.shared_dependency_graph import SharedPythonGraph
from .test_component_catalog_transition import approval
from .test_inference_model_resolution import _llama_configuration
from .test_native_component_installation import _archive, _lock, _installer, _request, _Probe

COMPONENT = 'inference.llama-cpp.stock'
ROOT = Path(__file__).resolve().parents[2]


def generation(payload, version):
    archive = _archive(payload)
    data = _lock(archive, payload).as_dict()
    data['component_id'] = COMPONENT
    data['target'] = {'version': version, 'ref': 'fixture-' + version}
    lock = validate_qualified_native_component_lock(data)
    catalog = copy.deepcopy(load_optional_component_catalog())
    row = next(row for row in catalog['components'] if row['id'] == COMPONENT)
    row['target'].update(version=version, ref=lock.target_ref,
                         source='config/product/component-locks/fixture.json', qualification_status='qualified')
    row['estimate']['download_bytes'] = lock.artifact_bytes
    row['expensive'] = False
    row['requires_build'] = False
    return archive, lock, catalog


def setup(tmp_path):
    payload = b'old native executable\n'
    archive, lock, catalog = generation(payload, '1.2.3')
    installer, _, broker, downloader, log = _installer(tmp_path, lock, archive, payload)
    state = OptionalComponentStateAuthority(tmp_path/'state', catalog=catalog, operation_log=log)
    installer = QualifiedNativeComponentInstaller(state_authority=state,operation_log=log,
        acquirer=installer.acquirer,install_root=tmp_path/'installed',probe=_Probe(payload),
        lock_resolver=lambda _: (tmp_path/'lock.json',lock))
    installer.install(lock, installer.plan(lock), _request('install-a'),
                      confirmed=True, operation_id='install-a', timeout_seconds=30)
    return SimpleNamespace(installer=installer, state=state, broker=broker, log=log,
        root=tmp_path/'installed', old=lock, catalog=catalog, payload=payload)


def runtime(t, state=None):
    return InferenceRuntimeResolver(state or t.state, shared_python_graph=SharedPythonGraph(),
        component_root=t.root).resolve(_llama_configuration('sha256:'+'6'*64))


def offer(t, tmp_path, *, version='2.0.0', catalog_change=None):
    archive, lock, catalog = generation(b'new native executable with changed size\n', version)
    if catalog_change:
        catalog_change(next(row for row in catalog['components'] if row['id']==COMPONENT))
    state = OptionalComponentStateAuthority(t.state.state_root, catalog=catalog, operation_log=t.log)
    manager = RootfsComponentReplacementAuthority(state, shared_python_graph=SharedPythonGraph(),
        active_build_id_provider=lambda:'installed-test', journal_root=tmp_path/'requests',
        repository_root=ROOT, native_install_root=t.root, native_lock_resolver=lambda _: (tmp_path/'lock.json',lock))
    return archive,lock,state,manager


def adopt(t, manager):
    reviewed=manager.review_native_catalog_upgrade(t.catalog,expected_active_build_id='installed-test',
        operation_id='adopt-b',created_at_ns=10)
    result=manager.apply_native_catalog_upgrade(t.catalog,reviewed,approval(reviewed),observed_at_ns=12)
    return reviewed,result


def test_offer_adoption_preserves_installed_runtime_release_and_replay(tmp_path):
    t=setup(tmp_path)
    before=runtime(t)
    old_entry=t.state.observe()['components'][COMPONENT]
    _,new,state,manager=offer(t,tmp_path)
    reviewed,result=adopt(t,manager)
    assert not result['replayed']
    assert state.observe()['components'][COMPONENT]==old_entry
    assert runtime(t,state)==before
    assert manager.apply_native_catalog_upgrade(t.catalog,reviewed,approval(reviewed),observed_at_ns=13)['replayed']
    # A fresh resolver does not consult B's flags, version or payload.
    assert before.version_ref==t.old.target_version!=new.target_version
    selected=NativeInstalledAuthorityStore(t.root).selected(COMPONENT,old_entry)[2]
    releaser=NativeComponentReleaser(state_authority=state,operation_log=t.log,install_root=t.root)
    assert releaser.release(selected,releaser.plan(selected),confirmed=True,operation_id='release-a').status=='released'
    assert state.observe()['components'][COMPONENT]['status']=='absent'


def test_native_catalog_abort_is_exact_and_cannot_reapply(tmp_path):
    from agent_rocko.rootfs_component_replacement import RootfsComponentReplacementConflict
    t=setup(tmp_path); original=t.state.path.read_bytes(); before=runtime(t)
    _,_,_,manager=offer(t,tmp_path); reviewed,_=adopt(t,manager)
    manager.abort_catalog_transition(t.catalog,reviewed,approval(reviewed),observed_at_ns=101)
    assert t.state.path.read_bytes()==original and runtime(t)==before
    with pytest.raises(RootfsComponentReplacementConflict,match='aborted'):
        manager.apply_native_catalog_upgrade(t.catalog,reviewed,approval(reviewed),observed_at_ns=13)


@pytest.mark.parametrize('change',['owner','dependencies','capabilities','wrong_size'])
def test_native_offer_does_not_relax_unrelated_catalog_changes(tmp_path,change):
    t=setup(tmp_path)
    def edit(row):
        if change=='owner': row['owner']='different-owner'
        elif change=='dependencies': row['depends_on'].append('cli.codex')
        elif change=='capabilities': row['capabilities'].append('extra')
        else: row['estimate']['download_bytes']+=1
    with pytest.raises((ValueError,ComponentTransactionError,OptionalComponentStateError)):
        _,_,_,manager=offer(t,tmp_path,catalog_change=edit); adopt(t,manager)
    assert runtime(t).version_ref==t.old.target_version


def test_failed_replacement_restores_selected_a(tmp_path):
    t=setup(tmp_path);before=runtime(t);entry=t.state.observe()['components'][COMPONENT]
    archive,new,state,manager=offer(t,tmp_path);adopt(t,manager)
    installer=QualifiedNativeComponentInstaller(state_authority=state,operation_log=t.log,
        acquirer=t.installer.acquirer,install_root=t.root,probe=_Probe(b'new native executable with changed size\n',fail=True),
        lock_resolver=lambda _: (tmp_path/'lock.json',new))
    installer.acquirer.downloader.archive=archive
    with pytest.raises(ComponentTransactionError):
        installer.install(new,installer.plan(new),_request('install-b',2),confirmed=True,
                          operation_id='install-b',timeout_seconds=30)
    assert state.observe()['components'][COMPONENT]==entry
    assert runtime(t,state)==before
    assert t.broker.snapshot()['active_count']==0


@pytest.mark.parametrize('phase',['committed','state_committed'])
def test_interrupted_install_recovers_receipt_lock_after_offer_changes(tmp_path,monkeypatch,phase):
    t=setup(tmp_path);before=runtime(t)
    archive,new,state,manager=offer(t,tmp_path);adopt(t,manager)
    installer=QualifiedNativeComponentInstaller(state_authority=state,operation_log=t.log,
        acquirer=t.installer.acquirer,install_root=t.root,probe=_Probe(b'new native executable with changed size\n'),
        lock_resolver=lambda _: (tmp_path/'lock.json',new))
    installer.acquirer.downloader.archive=archive
    save=ComponentTransactionExecutor._save
    def crash(self,journal,**kw):
        result=save(self,journal,**kw)
        if kw.get('phase')==phase: raise SystemExit('crash')
        return result
    monkeypatch.setattr(ComponentTransactionExecutor,'_save',crash)
    with pytest.raises(SystemExit):
        installer.install(new,installer.plan(new),_request('install-b',2),confirmed=True,
                          operation_id='install-b',timeout_seconds=30)
    monkeypatch.setattr(ComponentTransactionExecutor,'_save',save)
    # The current offered lock differs. Recovery must take B from its receipt.
    _,third,_=generation(b'future offer', '3.0.0')
    driver=QualifiedNativeArchiveInstallDriver(lock=third,archive_path=tmp_path/'unused.tar.gz',
        install_root=t.root,probe=_Probe(b'new native executable with changed size\n'))
    executor=ComponentTransactionExecutor(state_authority=state,operation_log=t.log,drivers={driver.driver_key:driver})
    result=executor.recover_incomplete()
    assert len(result)==1
    after=runtime(t,state)
    if phase=='state_committed': assert after.version_ref==new.target_version
    else: assert after==before


@pytest.mark.parametrize('committed',[False,True])
def test_release_recovers_installed_lock_not_new_offer(tmp_path,monkeypatch,committed):
    t=setup(tmp_path);_,new,state,manager=offer(t,tmp_path);adopt(t,manager)
    releaser=NativeComponentReleaser(state_authority=state,operation_log=t.log,install_root=t.root)
    if committed:
        def crash(*args): raise SystemExit('crash')
        monkeypatch.setattr(releaser,'_complete',crash)
    else:
        save=releaser._save
        def crash(journal,phase):
            result=save(journal,phase)
            if phase=='staged': raise SystemExit('crash')
            return result
        monkeypatch.setattr(releaser,'_save',crash)
    with pytest.raises(SystemExit):
        releaser.release(t.old,releaser.plan(t.old),confirmed=True,operation_id='release-a')
    restarted=NativeComponentReleaser(state_authority=state,operation_log=t.log,install_root=t.root)
    assert len(restarted.recover(new))==1
    assert state.observe()['components'][COMPONENT]['status']==('absent' if committed else 'installed')
    if not committed: assert runtime(t,state).version_ref==t.old.target_version


def test_legacy_capture_keeps_exact_runtime_identity(tmp_path,monkeypatch):
    import agent_rocko.inference_model_resolution as resolution
    t=setup(tmp_path)
    saved=json.loads(t.state.path.read_bytes())
    saved['components'][COMPONENT].pop('installed_native_authority_sha256')
    t.state.path.write_text(json.dumps(saved))
    monkeypatch.setattr(resolution,'resolve_qualified_native_component_lock',lambda _: (tmp_path/'lock.json',t.old))
    before=runtime(t)
    captured=retain_legacy_native(t.state,COMPONENT,t.root,
        lock_resolver=lambda _: (tmp_path/'lock.json',t.old),operation_id='capture-a')
    assert not captured['already_retained'] and runtime(t)==before
    _,_,state,manager=offer(t,tmp_path);adopt(t,manager)
    assert runtime(t,state)==before


def test_offer_metadata_can_change_during_use_but_payload_cannot(tmp_path):
    from agent_rocko.native_component_usage import (
        claim_native_runtime_use, new_native_runtime_use, release_native_runtime_use,
        native_component_mutation_guard, NativeComponentInUse,
    )
    t=setup(tmp_path);before=runtime(t)
    use=new_native_runtime_use(before,_llama_configuration('sha256:'+'6'*64))
    claim_native_runtime_use(use,lambda:runtime(t).runtime_identity_sha256)
    try:
        _,_,state,manager=offer(t,tmp_path);adopt(t,manager)
        assert runtime(t,state)==before
        with pytest.raises(NativeComponentInUse):
            with native_component_mutation_guard(t.root,COMPONENT): pass
    finally:
        release_native_runtime_use(use)
