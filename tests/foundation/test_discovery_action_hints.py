"""Choose the correct observation projection even when descriptions are excerpted."""
from .test_compact_tool_discovery import catalog, encoded, page
from .test_mediated_discovery_versions import _context, _registry


def test_audio_and_comfy_actions_survive_discovery_excerpt(tmp_path):
    context = _context(tmp_path)
    registry = catalog(85)
    audio = page(registry, context, query='application.vme.audio')['tools'][0]
    observer = page(registry, context, query='application.vme.audio.observe')['tools'][0]
    assert observer['description_truncated']
    assert set(observer['allowed_actions']) == {'capabilities', 'dry_run', 'operation', 'styles'}
    assert audio['read_projections'] == [{
        'tool_id': observer['tool_id'], 'actions': observer['allowed_actions']}]
    comfy = page(registry, context, query='application.comfy.manage')['tools'][0]
    comfy_observer = page(registry, context, query='application.comfy.manage.observe')['tools'][0]
    assert 'model_assets' in comfy_observer['allowed_actions']
    assert 'model_bind' not in comfy_observer['allowed_actions']
    assert comfy['read_projections'][0]['tool_id'] == 'application.comfy.manage.observe'


def test_old_catalog_and_page_stay_exact(tmp_path):
    context = _context(tmp_path)
    old, new = catalog(84), catalog(85)
    assert old.catalog_sha256 == new.catalog_sha256
    old_page = page(old, context, query='vme.audio')
    new_page = page(new, context, query='vme.audio')
    assert all('allowed_actions' not in r and 'read_projections' not in r for r in old_page['tools'])
    assert {**new_page, 'tools': [
        {k: v for k, v in r.items() if k not in {'allowed_actions', 'read_projections'}}
        for r in new_page['tools']]} == old_page
    for row in new_page['tools']:
        original = next(r for r in old_page['tools'] if r['tool_id'] == row['tool_id'])
        assert row['effect'] == original['effect'] and row['definition_sha256'] == original['definition_sha256']


def test_visible_scope_and_complete_byte_bounded_paging(tmp_path):
    context = _context(tmp_path)
    restricted = _registry(85, allowed=('history.read',))
    assert page(restricted, context, query='vme.audio')['tools'] == []
    registry = catalog(85)
    found, offset = [], 0
    while True:
        result = page(registry, context, limit=64, offset=offset)
        assert result['tools'] and len(encoded(result)) <= 16 * 1024
        for row in result['tools']:
            for observer in row.get('read_projections', []):
                assert registry.schema(observer['tool_id'], context.routing_binding)['effect'] == 'read_only'
        found.extend(r['tool_id'] for r in result['tools'])
        if result['next_offset'] is None:
            break
        assert result['next_offset'] > offset
        offset = result['next_offset']
    assert found == [r['tool_id'] for r in registry.manifest(context.routing_binding)['tools']]
