"""Approved engine source can change; immutable libraries and ownership cannot."""
import copy
import json

import pytest

from agent_rocko.engine_source_updates import (
    engine_source_overrides, engine_source_path_owner, engine_source_roots,
    verified_engine_source_base_identities,
)


@pytest.fixture
def source_receipt():
    request = {'dependency_identities': [
        {'entry_id': 'tts.core', 'kind': 'bundled_source', 'source': 'engines/tts_server', 'sha256': 'a' * 64},
        {'entry_id': 'system.media-core', 'kind': 'native_lock', 'source': 'config/media.lock', 'sha256': 'b' * 64}]}
    actual = copy.deepcopy(request['dependency_identities'])
    actual[0]['sha256'] = 'c' * 64
    receipt = {'schema': 1, 'base_build_id': 'build-' + 'd' * 64,
        'source_revision': 'e' * 64, 'record_sha256': 'f' * 64,
        'immutable_request_file_sha256': '1' * 64,
        'dependency_install_performed': False, 'rootfs_export_performed': False,
        'bundled_source_overrides': engine_source_overrides(request, {'tts.core': 'c' * 64})}
    args = {'installed_build_id': receipt['base_build_id'], 'immutable_request_file_sha256': '1' * 64,
            'record_sha256': 'f' * 64}
    return request, actual, receipt, args


def test_approved_source_layer_preserves_base_dependency_observation_without_mutating_it(source_receipt):
    request, actual, receipt, args = source_receipt
    before = copy.deepcopy((request, actual, receipt))
    result = verified_engine_source_base_identities(request, actual, receipt, **args)
    assert result == request['dependency_identities']
    assert (request, actual, receipt) == before


@pytest.mark.parametrize('changed', ['engine', 'native', 'record', 'immutable', 'build', 'owner', 'path', 'base', 'duplicate', 'schema'])
def test_unproved_source_or_dependency_changes_are_refused(source_receipt, changed):
    request, actual, receipt, args = source_receipt
    if changed in {'engine', 'native'}:
        actual[0 if changed == 'engine' else 1]['sha256'] = '2' * 64
    elif changed == 'record':
        args['record_sha256'] = '2' * 64
    elif changed == 'immutable':
        args['immutable_request_file_sha256'] = '2' * 64
    elif changed == 'build':
        args['installed_build_id'] = 'build-' + '2' * 64
    elif changed == 'schema':
        receipt['schema'] = True
    else:
        row = receipt['bundled_source_overrides'][0]
        if changed == 'owner':
            row['entry_id'] = 'system.media-core'
        elif changed == 'path':
            row['source'] = 'engines/other'
        elif changed == 'base':
            row['base_sha256'] = '2' * 64
        else:
            receipt['bundled_source_overrides'].append(dict(row))
    with pytest.raises(ValueError, match='Engine source update'):
        verified_engine_source_base_identities(request, actual, receipt, **args)


def test_stale_receipt_is_ignored_only_when_the_actual_tree_matches_the_new_image(source_receipt):
    request, actual, receipt, args = source_receipt
    args['installed_build_id'] = 'build-' + '2' * 64
    base = request['dependency_identities']
    assert verified_engine_source_base_identities(request, base, receipt, **args) == base
    with pytest.raises(ValueError, match='without a current update receipt'):
        verified_engine_source_base_identities(request, actual, receipt, **args)


@pytest.mark.parametrize('path', ['engines/other/server/main.py', 'engines/tts_server/../outside.py',
    'engines/tts_server/server/__pycache__/x.py', 'engines/tts_server/.git/config.json',
    'engines/tts_server/server/model.safetensors', 'engines/tts_server/server/library.so',
    'engines/tts_server/requirements.txt', 'engines/tts_server/setup.py'])
def test_unowned_dependency_and_generated_paths_are_refused(source_receipt, path):
    roots = engine_source_roots(source_receipt[0])
    with pytest.raises(ValueError, match='Engine source update'):
        engine_source_path_owner(path, roots)


def test_owned_engine_code_and_ui_assets_are_accepted(source_receipt):
    roots = engine_source_roots(source_receipt[0])
    for path in ['engines/tts_server/server/worker_manager.py', 'engines/tts_server/server/static/app.js']:
        assert engine_source_path_owner(path, roots) == 'tts.core'


def test_receipt_size_stays_below_startup_bound_at_maximum_supported_owners():
    rows = [{'entry_id': chr(97 + index) + 'x' * 127, 'kind': 'bundled_source',
             'source': 'engines/' + chr(97 + index) + 'x' * 119 + '/' + 'y' * 127, 'sha256': 'a' * 64}
            for index in range(4)]
    request = {'dependency_identities': rows}
    receipt = {'schema': 1, 'base_build_id': 'build-' + 'd' * 64, 'source_revision': 'e' * 64,
        'record_sha256': 'f' * 64, 'immutable_request_file_sha256': '1' * 64,
        'changed_files': 20000, 'dependency_install_performed': False, 'rootfs_export_performed': False,
        'catalog_additions': ['a' + 'x' * 127] * 32, 'retained_difference_count': 20000,
        'bundled_source_overrides': engine_source_overrides(request, {row['entry_id']: 'b' * 64 for row in rows})}
    assert len(json.dumps(receipt, sort_keys=True).encode()) < 8192
