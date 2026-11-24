import pytest

from agent_rocko.product_artifacts import ProductArtifactStore, ProductArtifactConflict
from agent_rocko.media_library_filters import media_name, media_sort_key


def test_titled_outputs_keep_their_name_in_the_media_projection_and_filter(tmp_path):
    store = ProductArtifactStore(tmp_path / 'media')
    artifact = store.put_bytes(b'titled output', media_type='audio/wav', producer='speech',
                               metadata={'title': 'Welcome to the lighthouse'})
    assert media_name(artifact) == 'Welcome to the lighthouse'
    page, _ = store.enumerate_media_page('owner', prefix='Welcome', sort='name')
    assert [row.artifact_id for row in page.manifests] == [artifact.artifact_id]


def test_media_filters_page_the_full_inventory_with_stable_ties(tmp_path):
    store = ProductArtifactStore(tmp_path/'media')
    records = []
    for index, (name, size, created, folder) in enumerate([
        ('Zebra.png', 8, 100, 'art'), ('Alpha.png', 4, 300, 'art/sub'),
        ('Alpha.png', 4, 300, 'art'), ('other.png', 2, 200, 'artist'),
        ('%_quote.png', 3, 400, ''),
    ]):
        records.append(store.put_bytes(bytes([index])*size, media_type='image/png', producer='comfyui',
            created_at_ns=created*10**9, provenance={'prompt_id':'p-1' if index<3 else 'p-2',
            'descriptor': {'filename':name, 'subfolder':folder}}))
    for sort in ('newest','oldest','name','size'):
        found, cursor = [], None
        while True:
            page, _ = store.enumerate_media_page('owner', sort=sort, limit=1, after_artifact_id=cursor)
            if not page.manifests:
                break
            found.extend(page.manifests)
            cursor = found[-1].artifact_id
        assert found == sorted(records, key=lambda row: media_sort_key(row, sort), reverse=sort in ('newest','size'))
        assert len({row.artifact_id for row in found}) == 5
    page, _ = store.enumerate_media_page('owner', source='COMFY', subdir='art', prefix='Alpha', prompt_id='p-1', since=300, sort='name')
    assert {row.artifact_id for row in page.manifests} == {r.artifact_id for r in records[1:3]}
    assert media_name(store.enumerate_media_page('owner', prefix='%_')[0].manifests[0]) == '%_quote.png'
    assert not store.enumerate_media_page('owner', source="' OR 1=1 --")[0].manifests
    initial, _ = store.enumerate_media_page('owner', sort='size')
    store.put_bytes(b'changed', media_type='text/plain', producer='fixture')
    with pytest.raises(ProductArtifactConflict):
        store.enumerate_media_page('owner', sort='size', expected_artifact_inventory_revision=initial.revision)


@pytest.mark.parametrize('kwargs', [{'sort':'DROP TABLE'}, {'subdir':'../private'}, {'source':'bad\nsource'}, {'since':float('inf')}, {'since':True}])
def test_media_rejects_invalid_filters_before_search(tmp_path, kwargs):
    with pytest.raises((TypeError, ValueError)):
        ProductArtifactStore(tmp_path/'media').enumerate_media_page('owner', **kwargs)


def test_media_http_filters_reach_scoped_service_and_names_stay_bounded(tmp_path):
    from agent_rocko.application_service_http import ApplicationServiceHttpRequest, application_service_http_payload
    from agent_rocko.application_services import ApplicationServiceContext, ApplicationPrincipal
    from agent_rocko.product_application_services import build_core_product_application_services
    store = ProductArtifactStore(tmp_path/'media')
    saved = store.put_bytes(b'one', media_type='image/png', producer='comfyui', created_at_ns=200*10**9,
        provenance={'prompt_id':'exact', 'descriptor':{'subfolder':'art', 'filename':'Alpha.png'}})
    request = ApplicationServiceHttpRequest(method='GET', path='/api/v1/artifacts/curation',
        headers={}, body=b'', peer_host='127.0.0.1',
        query='action=media_page&source=comfy&subdir=art&prefix=Alpha&prompt_id=exact&since=100&sort=name')
    payload = application_service_http_payload(request, {}, 'artifacts.read')
    assert payload['since'] == 100
    registry = build_core_product_application_services(lambda: {'status':'ready'}, artifact_store=store)
    result = registry.invoke('artifacts.read', ApplicationServiceContext('filters',
        ApplicationPrincipal('owner', 'http', ('artifacts:read',), True, True)), payload)
    assert result.ok
    assert result.result['names'][saved.artifact_id] == 'Alpha.png'
    assert len(result.result['artifacts']) == 1
