import json
from types import SimpleNamespace

import pytest

from agent_rocko.artifact_budget import budget_status, budget_update, CATEGORIES
from agent_rocko.artifact_staging import ImportStaging, staging_preview, staging_apply
from agent_rocko.product_artifacts import ProductArtifactStore


def configure(store, *, total=None, categories=None, minimum=0):
    current = budget_status(store)
    return budget_update(store, {'total_bytes':total,'minimum_free_bytes':minimum,
        'categories':{**dict.fromkeys(CATEGORIES),**(categories or {})}}, expected_policy_sha256=current['policy_sha256'])


def test_persistent_total_and_category_limits_count_saved_and_active_imports(tmp_path):
    store = ProductArtifactStore(tmp_path/'cas')
    image = store.put_bytes(b'first',media_type='image/png',producer='test')
    configure(store,total=12,categories={'image':8})
    with pytest.raises(ValueError,match='image budget'):
        store.put_bytes(b'second',media_type='image/png',producer='test')
    active = ImportStaging(store,6,category='audio')
    try:
        reopened = ProductArtifactStore(store.root)
        with pytest.raises(ValueError,match='total budget'):
            reopened.put_bytes(b'12',media_type='text/plain',producer='test')
        current = budget_status(reopened)
        assert current['used_bytes']['image'] == 5 and current['reserved_bytes']['audio'] == 6
        with pytest.raises(ValueError,match='total budget'):
            configure(reopened,total=10)
    finally:
        active.close()
    store.put_bytes(b'12',media_type='text/plain',producer='test')
    assert store.verify(image.artifact_id)
    assert budget_status(ProductArtifactStore(store.root))['policy']['total_bytes'] == 12


def test_concurrent_instances_share_admission_and_failed_import_releases_reservation(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    store = ProductArtifactStore(tmp_path/'cas'); configure(store,total=10)
    other = ProductArtifactStore(store.root)
    first = ImportStaging(store,7,category='video')
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(ImportStaging,other,7,category='video')
            with pytest.raises(ValueError,match='budget'):
                future.result(timeout=5)
        assert budget_status(store)['reserved_bytes']['video'] == 7
    finally:
        first.close()
    source = tmp_path/'input'; source.write_bytes(b'1234')
    with pytest.raises(Exception):
        store.put_file(source,media_type='text/plain',producer='test',expected_sha256='0'*64)
    assert sum(budget_status(store)['reserved_bytes'].values()) == 0


def test_free_floor_uses_unwritten_reservations_without_double_counting_bytes(tmp_path,monkeypatch):
    store = ProductArtifactStore(tmp_path/'cas'); configure(store,minimum=20)
    monkeypatch.setattr('agent_rocko.artifact_budget.shutil.disk_usage',lambda _:SimpleNamespace(free=100))
    active = ImportStaging(store,70)
    try:
        with pytest.raises(ValueError,match='disk space'):
            ImportStaging(store,11)
        active.output.write(b'a'*40); active.output.flush()
        monkeypatch.setattr('agent_rocko.artifact_budget.shutil.disk_usage',lambda _:SimpleNamespace(free=60))
        allowed = ImportStaging(store,10)
        allowed.close()
    finally:
        active.close()


def test_stale_policy_and_legacy_reservations_fail_conservatively(tmp_path):
    store = ProductArtifactStore(tmp_path/'cas')
    before = budget_status(store)
    configure(store,total=50,categories={'video':40})
    with pytest.raises(ValueError,match='changed'):
        budget_update(store,before['policy'],expected_policy_sha256=before['policy_sha256'])
    owner = store.temporary_root/'.import-legacy123.owner'
    temporary = owner.with_suffix('.tmp'); temporary.write_bytes(b'x')
    owner.write_text(json.dumps({'schema_version':1,'temporary':temporary.name,'reserved_bytes':39}))
    with pytest.raises(ValueError,match='video budget'):
        ImportStaging(store,2,category='video')
    review = staging_preview(store)
    assert review['candidate_count'] == 1
    staging_apply(store,review['review_sha256'])
    assert budget_status(store)['reserved_bytes']['legacy'] == 0
    orphan = store.temporary_root/'.import-untracked.tmp'; orphan.write_bytes(b'x')
    with pytest.raises(ValueError,match='Untracked'):
        ImportStaging(store,1)
    assert orphan.is_file()


def test_public_policy_read_is_read_only_and_save_requires_manage(tmp_path):
    from agent_rocko.product_application_services import build_core_product_application_services
    from .test_product_application_services import _context
    store = ProductArtifactStore(tmp_path/'cas')
    registry = build_core_product_application_services(lambda: {'status':'ready'}, artifact_store=store)
    result = registry.invoke('artifacts.read',_context('inspect','artifacts:read'),{'action':'storage_budget'})
    assert result.ok, result
    payload = {'action':'storage_budget_update', 'policy':{'total_bytes':1000,'minimum_free_bytes':0,'categories':dict.fromkeys(CATEGORIES)},
               'expected_policy_sha256':result.result['policy_sha256']}
    assert not registry.invoke('artifacts.read',_context('read','artifacts:read'),payload).ok
    assert registry.invoke('artifacts.manage',_context('denied','artifacts:read'),payload).status == 403
    changed = registry.invoke('artifacts.manage',_context('save','artifacts:manage'),payload)
    assert changed.ok and changed.result['saved'], changed
    assert budget_status(ProductArtifactStore(store.root))['policy']['total_bytes'] == 1000
