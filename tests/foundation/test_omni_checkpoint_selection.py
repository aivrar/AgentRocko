"""Cold admission follows the native local checkpoint resolver's precedence."""
import json

import pytest

from tests.foundation.test_omni_cold_memory import estimate, model_root, GIB


def test_unrelated_safetensors_do_not_hide_the_canonical_bin(tmp_path, monkeypatch):
    root = model_root(tmp_path, monkeypatch)
    original = estimate(root)
    (root / 'extra.safetensors').write_bytes(b'aux')
    (root / 'nested').mkdir()
    (root / 'nested/model.safetensors').write_bytes(b'nested')
    (root / 'unrelated.safetensors.index.json').write_text('{broken')
    assert estimate(root) == original
    assert original['checkpoint_bytes'] == 26 * GIB


def test_canonical_safe_precedes_bin_and_indexes(tmp_path, monkeypatch):
    root = model_root(tmp_path, monkeypatch)
    (root / 'model.safetensors').write_bytes(b'safe-checkpoint')
    (root / 'model.safetensors.index.json').write_text('{broken')
    (root / 'pytorch_model.bin.index.json').write_text('{broken')
    assert estimate(root)['checkpoint_bytes'] == len(b'safe-checkpoint')
    assert estimate(root)['weight_files'] == 1


def test_selected_index_binds_mapping_and_requires_all_shards(tmp_path, monkeypatch):
    root = model_root(tmp_path, monkeypatch)
    mapping = {'layer.a': 'part-a.safetensors', 'layer.b': 'part-b.safetensors'}
    index = root / 'model.safetensors.index.json'
    index.write_text(json.dumps({'weight_map': mapping}))
    with pytest.raises(ValueError, match='incomplete'):
        estimate(root)
    for name in mapping.values():
        (root / name).write_bytes(b'checkpoint')
    original = estimate(root)
    assert original['checkpoint_bytes'] == 20
    index.write_text(json.dumps({'weight_map': dict(reversed(list(mapping.items())))}))
    assert estimate(root) == original
    mapping['layer.a'], mapping['layer.b'] = mapping['layer.b'], mapping['layer.a']
    index.write_text(json.dumps({'weight_map': mapping}))
    assert estimate(root)['inventory_sha256'] != original['inventory_sha256']
    (root / 'part-b.safetensors').unlink()
    with pytest.raises(ValueError, match='incomplete'):
        estimate(root)


@pytest.mark.parametrize('name', ['chosen.safetensors', 'chosen.safetensors.index.json', 'adapter_model.bin'])
def test_explicit_checkpoint_overrides_canonical_files(tmp_path, monkeypatch, name):
    root = model_root(tmp_path, monkeypatch)
    (root / 'config.json').write_text(json.dumps({'transformers_weights': name}))
    with pytest.raises(ValueError, match='loader checkpoint'):
        estimate(root)
    if name.endswith('.index.json'):
        (root / name).write_text(json.dumps({'weight_map': {'layer': 'chosen.safetensors'}}))
        (root / 'chosen.safetensors').write_bytes(b'choice')
    else:
        (root / name).write_bytes(b'choice')
    assert estimate(root)['checkpoint_bytes'] == 6


@pytest.mark.parametrize('name', ['', '../escape.safetensors', 'nested/model.safetensors',
                                'C:bad.safetensors', 'bad\n.safetensors', 'other.bin', 4])
def test_unsupported_explicit_layout_refuses_instead_of_estimating_another_file(tmp_path, monkeypatch, name):
    root = model_root(tmp_path, monkeypatch)
    (root / 'config.json').write_text(json.dumps({'transformers_weights': name}))
    with pytest.raises(ValueError, match='explicit checkpoint'):
        estimate(root)
