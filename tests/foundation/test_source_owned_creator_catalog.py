"""Small creator resources remain available after source-only delivery."""
import json
from pathlib import Path

import pytest

import agent_rocko.omni_engine_catalog as catalog
from agent_rocko.component_packs import load_component_pack_locks, QualifiedPackCacheProvider
from agent_rocko.optional_components import load_optional_component_catalog


ROOT = Path(__file__).resolve().parents[2]
RESOURCES = ROOT / 'src/agent_rocko/creator_data'


def test_default_engine_catalog_adds_source_owned_data_without_overriding(tmp_path, monkeypatch):
    base = json.loads((ROOT / 'config/product/omni-engines.json').read_text())
    base['engines'] = [row for row in base['engines'] if row['engine_id'] != 'yue2']
    path = tmp_path / 'old-image-catalog.json'
    path.write_text(json.dumps(base))
    monkeypatch.setattr(catalog, 'DEFAULT_OMNI_ENGINE_CATALOG_PATH', path)
    assert catalog.load_omni_engine_catalog().require('yue2').dependency_policy == 'shared_native'
    assert 'yue2' not in {row.engine_id for row in catalog.load_omni_engine_catalog(path).list()}
    conflict = json.loads((RESOURCES / 'omni-engines-additions.json').read_text())['engines'][0]
    conflict['display_name'] = 'A conflicting row'
    base['engines'].append(conflict)
    path.write_text(json.dumps(base))
    with pytest.raises(ValueError, match='conflicts'):
        catalog.load_omni_engine_catalog()


def test_all_source_owned_locks_are_catalog_anchored_and_bundled_assets_resolve(tmp_path):
    components = {row['id']: row for row in load_optional_component_catalog()['components']}
    locks = load_component_pack_locks()
    provider = QualifiedPackCacheProvider(tmp_path / 'cache', bundled_roots=(ROOT,))
    for path in (RESOURCES / 'component-packs').glob('*.json'):
        lock = json.loads(path.read_text())
        mirror = ROOT / 'config/product/component-packs' / path.name
        assert not mirror.exists() or json.loads(mirror.read_text()) == lock
        identity = lock['entry_id']
        assert identity in components
        assert components[identity]['target']['source'] == path.relative_to(ROOT).as_posix()
        assert locks[identity] == lock
        for row in lock['files']:
            if row['source_uri'].startswith('ar-bundled:'):
                supplied = provider.resolve(row)
                assert supplied.is_file()
                assert supplied.stat().st_size == row['size_bytes']
    base = json.loads((ROOT / 'config/product/omni-engines.json').read_text())
    mirrored = {row['engine_id']: row for row in base['engines']}
    for row in json.loads((RESOURCES / 'omni-engines-additions.json').read_text())['engines']:
        assert row['engine_id'] not in mirrored or mirrored[row['engine_id']] == row
