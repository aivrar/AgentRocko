"""Native lock intent may select Python libraries, never install native payloads."""

from __future__ import annotations

import copy
import hashlib
import json

import pytest

from agent_rocko.mixed_rootfs_runtime import validate_mixed_dependency_observation
from agent_rocko.optional_components import OptionalComponentStateError, load_optional_component_catalog
from agent_rocko.rootfs_component_replacement import (
    RootfsComponentReplacementError,
    validate_rootfs_component_replacement_request,
)
from agent_rocko.rootfs_dependency_identity import collect_dependency_identities

from .test_mixed_rootfs_runtime import ROOT, _copy_repository, _request, _verify


NATIVE = 'vme.audio.fluidsynth'
CONTENT = 'vme.audio.soundfont'


@pytest.mark.parametrize('already_installed', [False, True])
def test_native_dependencies_project_only_python_preserving_payload_state(tmp_path, already_installed):
    bundle = _request(tmp_path, [NATIVE])
    request = bundle.request
    assert request['resolved_component_ids'] == [CONTENT, NATIVE]
    assert request['rootfs_component_ids'] == []
    assert request['shared_python_group_ids'] == ['python.media-core', 'python.vme-midi']
    report = _verify(bundle)
    identity = next(row for row in report['dependency_identities'] if row['entry_id'] == NATIVE)
    assert identity['kind'] == 'native_archive_lock'
    assert identity['sha256'] == hashlib.sha256((ROOT / identity['source']).read_bytes()).hexdigest()
    assert report['native_executables'] == []
    assert not bundle.state.path.exists()
    state = bundle.state.load()
    if already_installed:
        for component_id in (NATIVE, CONTENT):
            component = next(item for item in bundle.catalog['components'] if item['id'] == component_id)
            state = bundle.state.record_component_state(
                component_id, status='installed', expected_revision=state['revision'],
                installed_version=component['target']['version'], installed_ref=component['target']['ref'],
                shared_dependency_groups=component['shared_dependency_groups'],
                operation_id='prior-payload-' + component_id,
            )
    before = copy.deepcopy(state)
    projected = bundle.state.reconcile_rootfs_projection(
        expected_revision=state['revision'], operation_id='dependency-only',
        installed_component_ids=[], installed_dependency_group_ids=request['shared_python_group_ids'],
        dependency_component_ids=request['resolved_component_ids'],
        verified_native_dependency_identities=[],
    )
    for component_id in (NATIVE, CONTENT):
        assert projected['components'].get(component_id) == before['components'].get(component_id)
    for group_id in request['shared_python_group_ids']:
        assert projected['shared_dependency_groups'][group_id]['status'] == 'installed'
    snapshot = bundle.state.path.read_bytes()
    with pytest.raises(OptionalComponentStateError):
        bundle.state.reconcile_rootfs_projection(
            expected_revision=projected['revision'], operation_id='forged-native-install',
            installed_component_ids=[NATIVE], installed_dependency_group_ids=request['shared_python_group_ids'],
            dependency_component_ids=request['resolved_component_ids'],
        )
    assert bundle.state.path.read_bytes() == snapshot
    forged = copy.deepcopy(request)
    forged['rootfs_component_ids'] = [NATIVE]
    with pytest.raises(ValueError, match='non-rootfs'):
        validate_rootfs_component_replacement_request(forged)
    forged_report = copy.deepcopy(report)
    forged_report['native_executables'] = [{
        'entry_id': NATIVE, 'name': 'fluidsynth', 'path': '/usr/bin/fluidsynth',
        'size_bytes': 1, 'sha256': '0' * 64,
    }]
    with pytest.raises(ValueError, match='unsupported native executable'):
        validate_mixed_dependency_observation(forged_report)


@pytest.mark.parametrize('defect', ['component_id', 'version', 'ref', 'qualification', 'payload_path'])
def test_native_lock_must_match_qualified_component_without_reading_payload(tmp_path, defect):
    catalog = load_optional_component_catalog()
    component = next(copy.deepcopy(item) for item in catalog['components'] if item['id'] == NATIVE)
    relative = component['target']['source']
    lock = json.loads((ROOT / relative).read_bytes())
    if defect == 'component_id':
        lock['component_id'] = 'different.component'
    elif defect in {'version', 'ref'}:
        lock['target'][defect] = 'different'
    elif defect == 'qualification':
        lock['qualification']['status'] = 'pending_ar_qualification'
    else:
        lock['payloads'][0]['install_path'] = '../escape'
    path = tmp_path / relative
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(lock), encoding='utf-8')
    with pytest.raises(ValueError, match='native archive lock'):
        collect_dependency_identities(tmp_path, [component], [])


def test_native_dependency_reverification_rejects_changed_lock_and_pending_component(tmp_path):
    bundle = _request(tmp_path / 'approval', [NATIVE])
    repository = tmp_path / 'source'
    _copy_repository(bundle.request, repository)
    bundle.repository = repository
    assert _verify(bundle)['native_executables'] == []
    identity = next(row for row in bundle.request['dependency_identities'] if row['entry_id'] == NATIVE)
    lock_path = repository / identity['source']
    lock_path.write_bytes(lock_path.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='identities differ'):
        _verify(bundle)
    catalog = copy.deepcopy(bundle.catalog)
    component = next(item for item in catalog['components'] if item['id'] == NATIVE)
    component['target']['qualification_status'] = 'pending_ar_qualification'
    with pytest.raises(RootfsComponentReplacementError, match='not qualified'):
        _request(tmp_path / 'pending', [NATIVE], catalog=catalog)


def test_native_archive_remains_outside_legacy_python_component_install(tmp_path):
    with pytest.raises(RootfsComponentReplacementError, match='rootfs lifecycle'):
        _request(tmp_path, [NATIVE], legacy=True)


@pytest.mark.parametrize('defect', ['environment', 'source', 'activation'])
def test_legacy_donor_transfer_accepts_only_exact_managed_content_lock(tmp_path, defect):
    catalog = load_optional_component_catalog()
    component = next(copy.deepcopy(row) for row in catalog['components'] if row['id'] == CONTENT)
    relative = component['target']['source']
    path = tmp_path / relative
    path.parent.mkdir(parents=True)
    lock = json.loads((ROOT / relative).read_bytes())
    if defect == 'environment':
        component['compatibility']['environment'] = 'shared_python'
    elif defect == 'source':
        component['target']['source'] = 'https://example.invalid/donor'
    else:
        lock['activation'] = 'immutable_rootfs_replacement'
    path.write_text(json.dumps(lock), encoding='utf-8')
    with pytest.raises(ValueError):
        collect_dependency_identities(tmp_path, [component], [])
