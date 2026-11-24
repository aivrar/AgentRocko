"""Search the displayed media name literally, without indexing hidden metadata."""
import pytest

from agent_rocko.product_artifacts import ProductArtifactStore


@pytest.mark.parametrize('placement', ['filename', 'display_name', 'title', 'label', 'descriptor'])
def test_search_finds_actual_display_name_and_keeps_literal_metacharacters(tmp_path, placement):
    store = ProductArtifactStore(tmp_path/'artifacts')
    name = "Story_50%_'boat'.mp4"
    metadata = {placement:name} if placement != 'descriptor' else {}
    provenance = {'descriptor': {'filename': name}} if placement == 'descriptor' else None
    wanted = store.put_bytes(b'wanted', media_type='video/mp4', producer='test',
                             metadata=metadata, provenance=provenance)
    store.put_bytes(b'hidden', media_type='video/mp4', producer='test',
                    metadata={'private_note': name, 'filename': 'different.mp4'})
    for query in ('story_', "_'boat'", '50%', name):
        assert store.enumerate_media_page('owner', query=query, limit=1)[0].manifests == (wanted,)
    assert not store.enumerate_media_page('owner', query='StoryX50')[0].manifests
    assert not store.enumerate_media_page('owner', query="' OR 1=1 --")[0].manifests


def test_search_uses_same_bounded_priority_as_the_display_name(tmp_path):
    store = ProductArtifactStore(tmp_path/'artifacts')
    store.put_bytes(b'prioritized', media_type='video/mp4', producer='test',
        metadata={'filename': 'hidden-original.mp4', 'display_name': 'shown.mp4'},
        provenance={'descriptor': {'filename': 'hidden-fallback.mp4'}})
    assert len(store.enumerate_media_page('owner', query='shown')[0].manifests) == 1
    assert not store.enumerate_media_page('owner', query='hidden')[0].manifests
    store.put_bytes(b'long', media_type='video/mp4', producer='test',
        metadata={'filename': 'a'*1024+'not-displayed'})
    assert not store.enumerate_media_page('owner', query='not-displayed')[0].manifests


@pytest.mark.parametrize('unusable', ['   ', '\t\u00a0\u202f\ufeff', 'a'*64, 'SHA256:'+'A'*64, ' \t'+'b'*64+'\u00a0',
    'ef2d127de37b942baad06145e54b0c61_00001_.mp4', 'a'*40+'.webp', 'b'*32, 'a'*64+'.json'])
def test_media_search_prefix_and_sort_ignore_non_display_names(tmp_path, unusable):
    from agent_rocko.media_library_filters import media_name, media_sort_key

    store = ProductArtifactStore(tmp_path/'artifacts')
    wanted = store.put_bytes(b'wanted', media_type='video/mp4', producer='test',
        metadata={'display_name': unusable, 'title': '\u00a0 Visible film.mp4 \t'})
    other = store.put_bytes(b'other', media_type='video/mp4', producer='test', metadata={'filename':'Another film.mp4'})
    assert media_name(wanted) == 'Visible film.mp4'
    assert store.enumerate_media_page('owner', query='Visible film')[0].manifests == (wanted,)
    assert store.enumerate_media_page('owner', prefix='Visible', sort='name')[0].manifests == (wanted,)
    assert store.enumerate_media_page('owner', sort='name')[0].manifests == tuple(sorted([wanted,other],key=lambda row:media_sort_key(row,'name')))
    if 'a'*64 in unusable.lower():
        assert not store.enumerate_media_page('owner', query='a'*64)[0].manifests
