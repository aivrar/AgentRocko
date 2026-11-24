"""Media names should match the query's Unicode lowercasing before paging."""
import pytest

from agent_rocko.product_artifacts import ProductArtifactStore


@pytest.mark.parametrize('name', ['\u00c9lan', '\u039f\u03a1\u0399\u039f\u039d', '\u041c\u043e\u0441\u043a\u0432\u0430'])
@pytest.mark.parametrize('placement', ['filename', 'display_name', 'descriptor'])
def test_unicode_display_names_are_case_insensitive_and_page_normally(tmp_path, name, placement):
    root = tmp_path / 'artifacts'
    store = ProductArtifactStore(root)
    metadata = {placement: name + '.png'} if placement != 'descriptor' else {}
    provenance = {'descriptor': {'filename': name + '.png'}} if placement == 'descriptor' else None
    first = store.put_bytes(b'older', media_type='image/png', metadata=metadata,
        provenance=provenance, producer='fixture', created_at_ns=1)
    second = store.put_bytes(b'newer', media_type='image/png', metadata=metadata,
        provenance=provenance, producer='fixture', created_at_ns=2)
    store.put_bytes(b'private', media_type='image/png', producer='fixture',
        metadata={'filename': 'other.png', 'private_note': name}, created_at_ns=3)
    for query in (name, name.lower(), name.upper()):
        page, _ = store.enumerate_media_page('owner', family='image', query=query, limit=1)
        assert page.manifests == (second,)
        # A fresh connection after reopening uses the same fold and cursor.
        store = ProductArtifactStore(root)
        next_page, _ = store.enumerate_media_page('owner', family='image', query=query,
            after_artifact_id=second.artifact_id, limit=1)
        assert next_page.manifests == (first,)
        assert not store.enumerate_media_page('owner', family='image', query=query,
            after_artifact_id=first.artifact_id, limit=1)[0].manifests
