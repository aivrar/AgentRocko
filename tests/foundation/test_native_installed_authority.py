"""Installed native proof survives changes to the offered package files."""
import copy
import json

import pytest

from agent_rocko.component_transaction import ComponentDriverError
from agent_rocko.native_installed_authority import NativeInstalledAuthorityStore
from .test_native_component_installation import _archive, _catalog, _lock


def fixture(tmp_path):
    payload = b"old installed executable\n"
    lock = _lock(_archive(payload), payload)
    catalog = _catalog(lock)
    store = NativeInstalledAuthorityStore(tmp_path / 'runtime')
    digest = store.retain(catalog=catalog, lock=lock, transaction_id='tx-'+'a'*32,
                          operation_id='install-a')
    entry = {'status':'installed','installed_version':lock.target_version,
             'installed_ref':lock.target_ref,'shared_dependency_groups':[],
             'last_operation_id':'install-a','installed_native_authority_sha256':digest}
    return store, digest, lock, catalog, entry


def test_installed_proof_is_detached_from_new_offer_and_survives_recomposition(tmp_path):
    store, digest, lock, catalog, entry = fixture(tmp_path)
    next(row for row in catalog['components'] if row['id']==lock.component_id)['target']['ref']='new-offer'
    reopened = NativeInstalledAuthorityStore(store.install_root)
    value, component, selected = reopened.selected(lock.component_id,entry)
    assert selected.lock_sha256 == lock.lock_sha256
    assert component['target']['ref'] == lock.target_ref
    assert value['operation_id'] == 'install-a'
    assert reopened.retain(catalog=value['catalog'],lock=selected,
                           transaction_id=value['transaction_id'],operation_id='install-a') == digest


@pytest.mark.parametrize('mutation', ['body','component','generation','operation'])
def test_wrong_installed_authority_is_refused(tmp_path,mutation):
    store,digest,lock,catalog,entry = fixture(tmp_path)
    component_id = lock.component_id
    if mutation=='body':
        path=store.root/(digest+'.json')
        value=json.loads(path.read_bytes());value['operation_id']='different-operation'
        path.write_text(json.dumps(value))
    elif mutation=='component':
        component_id='cli.grok'
    elif mutation=='generation':
        entry['installed_ref']='different-ref'
    else:
        entry['last_operation_id']='different-operation'
    with pytest.raises(ComponentDriverError):
        store.selected(component_id,entry)


def test_same_version_different_locked_payload_keeps_distinct_authority(tmp_path):
    store,digest,old,catalog,entry=fixture(tmp_path)
    payload=b'different executable, same public version\n'
    new=_lock(_archive(payload),payload)
    other=store.retain(catalog=_catalog(new),lock=new,transaction_id='tx-'+'b'*32,operation_id='install-b')
    assert old.target_version==new.target_version and old.target_ref==new.target_ref
    assert other != digest
    assert store.selected(old.component_id,entry)[2].lock_sha256==old.lock_sha256
    changed=copy.deepcopy(entry);changed.update(installed_native_authority_sha256=other,last_operation_id='install-b')
    assert store.selected(new.component_id,changed)[2].lock_sha256==new.lock_sha256
