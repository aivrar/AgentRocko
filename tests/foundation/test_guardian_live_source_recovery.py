"""Old receipts reuse a proved image; current/uncertain edits retain export."""
import json
from pathlib import Path

import pytest

from agent_rocko.catalog_overlay import additive_overlay_receipt, overlay_fingerprint

ROOT = Path(__file__).resolve().parents[2]
CODE = (ROOT / 'src/agent_rocko/catalog_overlay.py').read_text(encoding='utf-8') + '\n' + (
    ROOT / 'native/windows_guardian/src/live_source_recovery.py').read_text(encoding='utf-8')
SCOPE = {'__name__': 'guardian_live_source_test'}
exec(compile(CODE, 'embedded_live_source_recovery', 'exec'), SCOPE)
BUILD = 'build-' + 'a' * 64


def fixture(tmp_path, *, active=False, overlay=False):
    state = tmp_path / 'state'
    current = tmp_path / 'catalog.json'
    request = tmp_path / 'request.json'
    catalog = {'components': [{'id': 'old', 'default_installed': True}]}
    expanded = {'components': catalog['components'] + [
        {'id': 'new', 'default_installed': False, 'install_method': 'download'}]}
    receipt = additive_overlay_receipt(catalog, expanded,
        {'catalog_fingerprint': overlay_fingerprint(catalog)}, source_revision='c' * 64)
    paths = {'active': state / 'application-updates/active.json',
             'overlay': state / 'components/catalog-overlay.json'}
    active_value = {'schema': 1, 'base_build_id': 'build-' + 'b' * 64,
        'source_revision': 'c' * 64, 'record_sha256': 'd' * 64,
        'dependency_install_performed': False, 'rootfs_export_performed': False}
    for name, value in [('active', active_value), ('overlay', receipt)]:
        if (name == 'active' and active) or (name == 'overlay' and overlay):
            paths[name].parent.mkdir(parents=True, exist_ok=True)
            paths[name].write_text(json.dumps(value), encoding='utf-8')
    current.write_text(json.dumps(expanded), encoding='utf-8')
    request.write_text(json.dumps({'component_request': {
        'catalog_fingerprint': overlay_fingerprint(expanded)}}), encoding='utf-8')
    options = {'state_root': state, 'image_request': request, 'live_catalog': current}
    return paths, options


@pytest.mark.parametrize('active,overlay', [(False, False), (True, False), (False, True), (True, True)])
def test_stale_receipts_require_no_export_and_are_untouched(tmp_path, active, overlay):
    paths, options = fixture(tmp_path, active=active, overlay=overlay)
    before = {name: path.read_bytes() for name, path in paths.items() if path.exists()}
    assert SCOPE['requires_live_export'](BUILD, **options) is False
    assert before == {name: path.read_bytes() for name, path in paths.items() if path.exists()}


def test_current_source_update_requires_live_export_even_with_incorporated_catalog(tmp_path):
    paths, options = fixture(tmp_path, active=True, overlay=True)
    value = json.loads(paths['active'].read_bytes())
    value['base_build_id'] = BUILD
    paths['active'].write_text(json.dumps(value), encoding='utf-8')
    assert SCOPE['requires_live_export'](BUILD, **options) is True


@pytest.mark.parametrize('changed', ['catalog', 'request', 'overlay'])
def test_catalog_not_proved_in_image_requires_live_export(tmp_path, changed):
    paths, options = fixture(tmp_path, overlay=True)
    path = {'catalog': options['live_catalog'], 'request': options['image_request'],
            'overlay': paths['overlay']}[changed]
    value = json.loads(path.read_bytes())
    if changed == 'catalog':
        value['components'][0]['description'] = 'Live edit'
    elif changed == 'request':
        value['component_request']['catalog_fingerprint'] = 'e' * 64
    else:
        value['target_catalog_fingerprint'] = 'e' * 64
    path.write_text(json.dumps(value), encoding='utf-8')
    assert SCOPE['requires_live_export'](BUILD, **options) is True


@pytest.mark.parametrize('broken', ['json', 'shape', 'missing_base', 'invalid_base', 'oversize', 'unknown_schema'])
def test_uncertain_source_metadata_keeps_live_export(tmp_path, broken):
    paths, options = fixture(tmp_path, active=True)
    path = paths['active']
    value = json.loads(path.read_bytes())
    if broken in ('json', 'oversize', 'shape'):
        path.write_text({'json': '{', 'oversize': ' ' * 8193, 'shape': '[]'}[broken], encoding='utf-8')
    else:
        if broken == 'missing_base':
            del value['base_build_id']
        elif broken == 'invalid_base':
            value['base_build_id'] = 'unknown'
        else:
            value['schema'] = 2
        path.write_text(json.dumps(value), encoding='utf-8')
    assert SCOPE['requires_live_export'](BUILD, **options) is True


def test_unknown_runtime_identity_keeps_live_export(tmp_path):
    _, options = fixture(tmp_path, active=True)
    assert SCOPE['requires_live_export']('', **options) is True


def test_missing_image_request_keeps_live_export(tmp_path):
    _, options = fixture(tmp_path, overlay=True)
    options['image_request'].unlink()
    assert SCOPE['requires_live_export'](BUILD, **options) is True


def test_interrupted_source_update_keeps_live_export_without_active_receipt(tmp_path):
    _, options = fixture(tmp_path)
    pending = options['state_root'] / 'application-updates/pending.json'
    pending.parent.mkdir(parents=True)
    pending.write_text('{}', encoding='utf-8')
    assert SCOPE['requires_live_export'](BUILD, **options) is True


def test_missing_embedded_validator_keeps_live_export(tmp_path):
    _, options = fixture(tmp_path, overlay=True)
    scope = {'__name__': 'guardian_live_source_test'}
    exec(compile((ROOT / 'native/windows_guardian/src/live_source_recovery.py').read_text(
        encoding='utf-8'), 'missing_validator', 'exec'), scope)
    assert scope['requires_live_export'](BUILD, **options) is True


def test_unexpected_reader_failure_keeps_live_export(tmp_path, monkeypatch):
    _, options = fixture(tmp_path, active=True)

    def fail_read(*_args):
        raise RuntimeError('Unexpected read failure')

    monkeypatch.setitem(SCOPE, '_read_recovery_json', fail_read)
    assert SCOPE['requires_live_export'](BUILD, **options) is True


def test_nonregular_metadata_keeps_live_export(tmp_path):
    paths, options = fixture(tmp_path, active=True)
    paths['active'].unlink()
    paths['active'].mkdir()
    assert SCOPE['requires_live_export'](BUILD, **options) is True
