"""Project caller-proved runtime state without implying payload installation.

These tests do not prove an installed immutable generation.
"""

import copy
import json

import pytest

from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    OptionalComponentStateError,
    load_optional_component_catalog,
)


WHISPER_CLOSURE = ['tts.core', 'tts.whisper']
WHISPER_GROUPS = [
    'python.media-core',
    'python.service-core',
    'python.accelerated-inference',
    'python.speech-transcription',
]


def _bytes(entry):
    return json.dumps(entry, sort_keys=True, separators=(',', ':')).encode()


def _file_bytes(authority):
    return authority.path.read_bytes() if authority.path.exists() else None


def _fixture_payloads(authority):
    state = authority.load()
    components = {item['id']: item for item in authority.catalog['components']}
    for component_id in ('tts.whisper', 'cli.codex', 'vme.audio.soundfont'):
        component = components[component_id]
        state = authority.record_component_state(
            component_id,
            status='installed',
            expected_revision=state['revision'],
            installed_version=component['target']['version'],
            installed_ref=component['target']['ref'],
            shared_dependency_groups=component['shared_dependency_groups'],
            operation_id='fixture-' + component_id,
        )
    return state


def _project(authority, state, *, closure=WHISPER_CLOSURE, components=(), groups=WHISPER_GROUPS):
    return authority.reconcile_rootfs_projection(
        expected_revision=state['revision'],
        operation_id='runtime-projection',
        installed_component_ids=list(components),
        installed_dependency_group_ids=list(groups),
        dependency_component_ids=closure,
    )


@pytest.mark.parametrize('payloads_installed', [False, True])
def test_whisper_runtime_preserves_payloads_and_ordinary_lean_clears_groups(tmp_path, payloads_installed):
    root = tmp_path / 'state'
    authority = OptionalComponentStateAuthority(root)
    initial = _fixture_payloads(authority) if payloads_installed else authority.load()
    python_component_ids = {
        item['id'] for item in authority.catalog['components']
        if item['install_method'] in {'python_package', 'python_bundle'}
    }
    python_group_ids = {
        item['id'] for item in authority.catalog['shared_dependency_groups']
        if item['kind'] == 'python'
    }
    preserved = {
        component_id: _bytes(entry)
        for component_id, entry in initial['components'].items()
        if component_id not in python_component_ids
    }
    nonpython_groups = {
        group_id: _bytes(entry)
        for group_id, entry in initial['shared_dependency_groups'].items()
        if group_id not in python_group_ids
    }

    def unchanged(state):
        # Compare membership as well as every original entry's exact contents.
        assert {
            component_id: _bytes(entry)
            for component_id, entry in state['components'].items()
            if component_id not in python_component_ids
        } == preserved
        assert {
            group_id: _bytes(entry)
            for group_id, entry in state['shared_dependency_groups'].items()
            if group_id not in python_group_ids
        } == nonpython_groups
        if payloads_installed:
            assert state['components']['tts.whisper']['status'] == 'installed'
            assert _bytes(state['components']['tts.whisper']) == preserved['tts.whisper']
        else:
            assert 'tts.whisper' not in state['components']

    unchanged(initial)
    active = _project(authority, initial)
    unchanged(active)
    assert {
        group_id for group_id, entry in active['shared_dependency_groups'].items()
        if entry['status'] == 'installed'
    } == set(WHISPER_GROUPS)
    assert all(
        active['components'][item['id']]['status'] == 'absent'
        for item in authority.catalog['components']
        if item['install_method'] in {'python_package', 'python_bundle'}
    )
    groups = {item['id']: item for item in authority.catalog['shared_dependency_groups']}
    for group_id in WHISPER_GROUPS:
        entry = active['shared_dependency_groups'][group_id]
        assert entry['installed_version'] == groups[group_id]['target']['version']
        assert entry['installed_ref'] == groups[group_id]['target']['ref']

    active_bytes = _file_bytes(authority)
    authority = OptionalComponentStateAuthority(root)
    restarted = authority.load()
    unchanged(restarted)
    replay = _project(authority, restarted)
    assert replay['revision'] == active['revision']
    assert _file_bytes(authority) == active_bytes
    unchanged(replay)

    lean = authority.reconcile_rootfs_projection(
        expected_revision=replay['revision'],
        operation_id='ordinary-lean',
        installed_component_ids=[],
        installed_dependency_group_ids=[],
    )
    unchanged(lean)
    for group_id in WHISPER_GROUPS:
        entry = lean['shared_dependency_groups'][group_id]
        assert entry['status'] == 'absent'
        assert entry['installed_version'] is None
        assert entry['installed_ref'] is None
    lean_bytes = _file_bytes(authority)
    authority = OptionalComponentStateAuthority(root)
    restarted = authority.load()
    unchanged(restarted)
    replay = _project(authority, restarted, closure=[], groups=[])
    assert replay['revision'] == lean['revision']
    assert _file_bytes(authority) == lean_bytes
    unchanged(replay)


def test_mixed_whisper_vllm_requires_exact_python_component_set(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path / 'state')
    initial = authority.load()
    closure = WHISPER_CLOSURE + ['inference.vllm']
    groups = WHISPER_GROUPS + ['python.vllm-runtime']
    before = _file_bytes(authority)
    with pytest.raises(OptionalComponentStateError, match='installed components differ'):
        _project(authority, initial, closure=closure, groups=groups)
    assert _file_bytes(authority) == before
    assert authority.observe()['revision'] == initial['revision']
    active = _project(
        authority, initial, closure=closure, components=['inference.vllm'], groups=groups,
    )
    assert active['components']['inference.vllm']['status'] == 'installed'
    assert 'tts.whisper' not in initial['components']
    assert 'tts.whisper' not in active['components']
    assert active['components']['tts.core'] == initial['components']['tts.core']
    assert {
        group_id for group_id, entry in active['shared_dependency_groups'].items()
        if entry['status'] == 'installed'
    } == set(groups)


@pytest.mark.parametrize('closure,components,groups,reason', [
    (['tts.whisper'], [], WHISPER_GROUPS, 'incomplete dependency'),
    (WHISPER_CLOSURE, [], WHISPER_GROUPS + ['python.vllm-runtime'], 'complete rootfs projection'),
    (WHISPER_CLOSURE, [], WHISPER_GROUPS[:-1], 'complete rootfs projection'),
    (WHISPER_CLOSURE, [], WHISPER_GROUPS + ['system.media-core'], 'not rootfs managed'),
    (WHISPER_CLOSURE, ['tts.whisper'], WHISPER_GROUPS, 'not rootfs managed'),
    (WHISPER_CLOSURE + ['tts.core'], [], WHISPER_GROUPS, 'duplicates'),
    (['unknown.component'], [], [], 'unknown dependency component'),
    # ComfyUI is now a supported Python bundle; this input omits omni.core.
    (['omni.comfyui'], [], [], 'incomplete dependency component closure'),
    (WHISPER_CLOSURE, ['inference.vllm'], WHISPER_GROUPS, 'installed components differ'),
    ('tts.whisper', [], WHISPER_GROUPS, 'must be an array'),
    ([123], [], [], 'must contain identifiers'),
    (None, [], WHISPER_GROUPS, 'complete rootfs projection'),
])
def test_invalid_projection_preserves_revision_and_bytes(tmp_path, closure, components, groups, reason):
    authority = OptionalComponentStateAuthority(tmp_path / 'state')
    initial = _fixture_payloads(authority)
    before = _file_bytes(authority)
    with pytest.raises(OptionalComponentStateError, match=reason):
        _project(authority, initial, closure=closure, components=components, groups=groups)
    assert _file_bytes(authority) == before
    assert authority.observe()['revision'] == initial['revision']


@pytest.mark.parametrize('defect,reason', [
    ('component_qualification', 'dependency component is not qualified'),
    ('group_qualification', 'unqualified installed target'),
    ('conflict', 'conflicting dependency components'),
    ('git_checkout', 'unsupported dependency component method'),
    ('source_build', 'unsupported dependency component method'),
])
def test_explicit_closure_rejects_unqualified_conflicting_or_unsupported_catalog_targets(tmp_path, defect, reason):
    catalog = copy.deepcopy(load_optional_component_catalog())
    whisper = next(item for item in catalog['components'] if item['id'] == 'tts.whisper')
    if defect == 'component_qualification':
        whisper['target']['qualification_status'] = 'pending_ar_qualification'
    elif defect == 'group_qualification':
        group = next(
            item for item in catalog['shared_dependency_groups']
            if item['id'] == 'python.speech-transcription'
        )
        group['target']['qualification_status'] = 'pending_ar_qualification'
    elif defect == 'conflict':
        whisper['conflicts_with'] = ['inference.vllm']
    else:
        whisper['install_method'] = defect
    authority = OptionalComponentStateAuthority(tmp_path / 'state', catalog=catalog)
    initial = authority.load()
    before = _file_bytes(authority)
    closure = WHISPER_CLOSURE + (['inference.vllm'] if defect == 'conflict' else [])
    with pytest.raises(OptionalComponentStateError, match=reason):
        _project(authority, initial, closure=closure)
    assert _file_bytes(authority) == before
    assert authority.observe()['revision'] == initial['revision']


def test_dependency_closure_is_bounded_before_projection(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path / 'state')
    initial = authority.observe()
    before = _file_bytes(authority)
    with pytest.raises(OptionalComponentStateError, match='exceeds catalog bound'):
        _project(authority, initial, closure=['tts.core'] * (len(authority.catalog['components']) + 1))
    assert _file_bytes(authority) == before
    assert authority.observe()['revision'] == initial['revision']


@pytest.mark.parametrize('defect', [
    'sha256', 'source', 'kind', 'entry_id', 'missing', 'duplicate', 'v1', 'unselected',
])
def test_native_identity_mismatch_cannot_partially_project_python(tmp_path, defect):
    authority = OptionalComponentStateAuthority(tmp_path / 'state')
    initial = _fixture_payloads(authority)
    target = next(
        group['target'] for group in authority.catalog['shared_dependency_groups']
        if group['id'] == 'system.media-core'
    )
    identity = {
        'entry_id': 'system.media-core', 'kind': 'native_lock',
        'source': target['source'], 'sha256': target['ref'].removeprefix('sha256:'),
    }
    identities = [identity]
    closure = WHISPER_CLOSURE
    groups = WHISPER_GROUPS
    if defect == 'sha256':
        identity['sha256'] = '0' * 64
    elif defect in {'source', 'kind', 'entry_id'}:
        identity[defect] = 'unproved-' + identity[defect]
    elif defect == 'missing':
        identities = []
    elif defect == 'duplicate':
        identities = [identity, identity]
    elif defect == 'v1':
        closure, groups = None, []
    else:
        closure, groups = [], []
    before = _file_bytes(authority)
    with pytest.raises(OptionalComponentStateError, match='native'):
        authority.reconcile_rootfs_projection(
            expected_revision=initial['revision'], operation_id='rejected-native',
            installed_component_ids=[], installed_dependency_group_ids=groups,
            dependency_component_ids=closure,
            verified_native_dependency_identities=identities,
        )
    assert _file_bytes(authority) == before
    assert authority.observe()['revision'] == initial['revision']
