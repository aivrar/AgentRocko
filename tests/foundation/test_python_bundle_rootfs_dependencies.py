"""Library bundles prove a full exact root set without qualifying model engines."""

from __future__ import annotations

import copy

import pytest

from agent_rocko.optional_components import OptionalComponentStateError, load_optional_component_catalog
from agent_rocko.rootfs_component_replacement import (
    RootfsComponentReplacementError, _review_digest,
    validate_rootfs_component_replacement_review,
)

from .test_mixed_rootfs_replacement import _authority, _review
from .test_mixed_rootfs_runtime import _request, _verify


BUNDLES = ['creative.libraries', 'comfy.libraries']


def test_actual_library_bundle_review_binds_all_roots_and_projects_no_engines_or_weights(tmp_path):
    bundle = _request(tmp_path, BUNDLES)
    request = bundle.request
    assert request['resolved_component_ids'] == BUNDLES
    assert request['rootfs_component_ids'] == BUNDLES
    report = _verify(bundle)
    assert [row['name'] for row in report['native_executables']] == ['ffmpeg', 'ffprobe']
    assert {row['entry_id'] for row in report['dependency_identities']} == {'system.media-core'}
    assert len(bundle.graph.roots['python.creative-libraries']) == 91
    assert len(bundle.graph.roots['python.comfy-stack']) == 55
    plan = bundle.graph.plan(request['shared_python_group_ids'])
    assert plan['execution_ready']
    assert plan['plan_digest'] == request['shared_python_plan_digest']
    state = bundle.state.load()
    before = copy.deepcopy(state['components'])
    # The direct projection API consumes caller-proved state, and must require
    # the full explicit bundle closure rather than accepting a legacy shortcut.
    with pytest.raises(OptionalComponentStateError, match='explicit mixed'):
        bundle.state.reconcile_rootfs_projection(
            expected_revision=state['revision'], operation_id='legacy-shortcut',
            installed_component_ids=BUNDLES, installed_dependency_group_ids=request['shared_python_group_ids'],
        )
    with pytest.raises(OptionalComponentStateError, match='complete rootfs projection'):
        bundle.state.reconcile_rootfs_projection(
            expected_revision=state['revision'], operation_id='missing-library-group',
            installed_component_ids=BUNDLES,
            installed_dependency_group_ids=[group for group in request['shared_python_group_ids'] if group != 'python.comfy-stack'],
            dependency_component_ids=BUNDLES,
        )
    assert bundle.state.load()['components'] == before
    projected = bundle.state.reconcile_rootfs_projection(
        expected_revision=state['revision'], operation_id='proved-libraries',
        installed_component_ids=BUNDLES, installed_dependency_group_ids=request['shared_python_group_ids'],
        dependency_component_ids=BUNDLES,
        verified_native_dependency_identities=report['dependency_identities'],
    )
    expected_versions = {'creative.libraries': '2026.10.27.1', 'comfy.libraries': '2026.09.19'}
    for component_id in BUNDLES:
        assert projected['components'][component_id]['status'] == 'installed'
        assert projected['components'][component_id]['installed_version'] == expected_versions[component_id]
    catalog = {row['id']: row for row in bundle.catalog['components']}
    for component_id, entry in projected['components'].items():
        if component_id not in BUNDLES:
            if catalog[component_id]['install_method'] == 'python_package' or before.get(component_id) is None:
                assert entry['status'] == 'absent'
                assert entry['installed_version'] is None
                assert entry['installed_ref'] is None
            else:
                assert entry == before.get(component_id)
    assert catalog['omni.comfyui']['target']['qualification_status'] == 'qualified'
    # A library bundle never installs model content: engine weights stay
    # separate managed-content packs that the bundle does not project.
    for engine in ('tts.bark', 'tts.voxcpm2'):
        assert catalog[engine]['install_method'] == 'managed_content'
        assert projected['components'].get(engine, {}).get('status', 'absent') == 'absent'


@pytest.mark.parametrize('defect', ['ref', 'source', 'qualification'])
def test_bundle_cannot_borrow_an_unowned_lock_or_unqualified_target(tmp_path, defect):
    catalog = copy.deepcopy(load_optional_component_catalog())
    target = next(row for row in catalog['components'] if row['id'] == 'creative.libraries')['target']
    if defect == 'ref':
        target['ref'] = 'sha256:' + '0' * 64
    elif defect == 'source':
        group = next(row for row in catalog['shared_dependency_groups'] if row['id'] == 'python.media-core')
        target['source'], target['ref'] = group['target']['source'], group['target']['ref']
    else:
        target['qualification_status'] = 'pending_ar_qualification'
    with pytest.raises(RootfsComponentReplacementError):
        _request(tmp_path, ['creative.libraries'], catalog=catalog)


@pytest.mark.parametrize('defect', ['singleton', 'ref', 'source'])
def test_review_bundle_shape_cannot_claim_a_single_package_or_different_exact_lock(tmp_path, defect):
    _state, authority = _authority(tmp_path)
    review = _review(authority, ['creative.libraries'])
    row = next(item for item in review['components'] if item['id'] == 'creative.libraries')
    assert row['runtime_root_group_id'] == 'python.creative-libraries'
    assert row['runtime_root_requirement'] is None
    if defect == 'singleton':
        row['runtime_root_requirement'] = 'librosa==0.11.0'
    else:
        row['target'][defect] = 'sha256:' + '0' * 64 if defect == 'ref' else 'requirements/unrelated.txt'
    review['review_sha256'] = _review_digest(review)
    with pytest.raises(ValueError, match='bundle'):
        validate_rootfs_component_replacement_review(review)


def test_python_bundle_is_not_a_legacy_single_package_install(tmp_path):
    with pytest.raises(RootfsComponentReplacementError, match='rootfs lifecycle'):
        _request(tmp_path, ['creative.libraries'], legacy=True)
