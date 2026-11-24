"""Installed library targets require an exact qualified image, never metadata-only adoption."""
import copy
import json
from datetime import datetime, timezone

import pytest

from agent_rocko.optional_components import (
    OptionalComponentStateAuthority, OptionalComponentStateConflictError,
    OptionalComponentStateError, load_optional_component_catalog,
)
from agent_rocko.rootfs_component_lifecycle import (
    RootfsComponentLifecycleAuthority, RootfsComponentLifecycleConflict,
    create_portable_rootfs_build_request,
)
from agent_rocko.rootfs_component_replacement import (
    RootfsComponentReplacementApproval, RootfsComponentReplacementAuthority,
    RootfsComponentReplacementConflict, RootfsComponentReplacementError,
    RootfsComponentReplacementStale,
)
from agent_rocko.shared_dependency_graph import SharedPythonGraph
from tests.foundation.test_rootfs_component_lifecycle import ROOT, _candidate, _component_request


def fixture(tmp_path, *, selected=None):
    catalog = load_optional_component_catalog()
    previous = copy.deepcopy(catalog)
    component = next(row for row in previous['components'] if row['id'] == 'inference.vllm')
    component['target'].update(version='0.27.0', ref='sha256:' + 'a' * 64)
    group = next(row for row in previous['shared_dependency_groups'] if row['id'] == 'python.vllm-runtime')
    group['target'].update(version='2026.08.28', ref='sha256:' + 'b' * 64)
    prior = OptionalComponentStateAuthority(tmp_path / 'state', catalog=previous)
    prior.record_component_state('inference.vllm', status='installed', expected_revision=0,
        installed_version=component['target']['version'], installed_ref=component['target']['ref'],
        shared_dependency_groups=component['shared_dependency_groups'])
    prior.record_dependency_group_state('python.vllm-runtime', status='installed', expected_revision=1,
        installed_version=group['target']['version'], installed_ref=group['target']['ref'])
    original = prior.path.read_bytes()
    state = OptionalComponentStateAuthority(prior.state_root, catalog=catalog)
    active = {'build_id': 'build-prior'}
    graph = SharedPythonGraph()
    manager = RootfsComponentReplacementAuthority(state, shared_python_graph=graph,
        active_build_id_provider=lambda: active['build_id'], journal_root=tmp_path / 'reviews', repository_root=ROOT)
    reviewed = manager.review_rootfs_catalog_upgrade(previous, expected_active_build_id=active['build_id'],
        operation_id='upgrade-libraries', created_at_ns=10)
    approved = RootfsComponentReplacementApproval('catalog-upgrade', reviewed['review_sha256'], 'operator', 11, 1000)
    updated = datetime.fromtimestamp(0, timezone.utc).isoformat(timespec='seconds')
    prospective = state.prospective_rootfs_catalog_upgrade(previous, reviewed['transition'], updated_at=updated)
    shadow = OptionalComponentStateAuthority(tmp_path / 'prospective', catalog=catalog)
    shadow.path.parent.mkdir(parents=True)
    shadow.path.write_text(json.dumps(prospective), encoding='utf-8')
    request = create_portable_rootfs_build_request(_component_request(shadow, graph, tmp_path, active,
        component_ids=['inference.vllm'] if selected is None else selected,
        operation_id='image', time_base=20))
    receipt, evidence, _ = _candidate(tmp_path / 'candidate', request, graph, marker='upgrade', built_at_ns=40)
    lifecycle = RootfsComponentLifecycleAuthority(state, shared_python_graph=graph,
        replacement_authority=None, active_build_id_provider=lambda: active['build_id'],
        installed_build_id_provider=lambda: active['build_id'], journal_root=tmp_path / 'lifecycle', repository_root=ROOT)
    assert prior.path.read_bytes() == original
    return dict(old=previous, prior=prior, state=state, original=original, manager=manager,
        review=reviewed, approval=approved, prospective=prospective, request=request,
        receipt=receipt, evidence=evidence, lifecycle=lifecycle, active=active, graph=graph)


def apply(trial):
    return trial['manager'].apply_rootfs_catalog_upgrade(trial['old'], trial['review'], trial['approval'],
        lifecycle=trial['lifecycle'], build_request=trial['request'], build_receipt=trial['receipt'],
        qualification_evidence=trial['evidence'], observed_at_ns=50)


def test_qualified_upgrade_preserves_installed_rows_and_replays_then_aborts(tmp_path):
    trial = fixture(tmp_path)
    changed = trial['review']['transition']['rootfs_upgrade']
    assert changed == {'components': ['inference.vllm'], 'shared_dependency_groups': ['python.vllm-runtime']}
    assert trial['review']['transition']['changes']['components']['changed_uninstalled'] == []
    result = apply(trial)
    assert not result['replayed']
    persisted = json.loads(trial['state'].path.read_bytes())
    assert persisted == trial['prospective']
    original = json.loads(trial['original'])
    for collection in ('components', 'shared_dependency_groups'):
        assert persisted[collection] == original[collection]
    assert apply(trial)['replayed']
    assert list(trial['manager'].journal_root.glob('*.catalog-qualification.json'))
    assert not trial['manager'].abort_catalog_transition(trial['old'], trial['review'], trial['approval'],
        observed_at_ns=60)['replayed']
    assert trial['state'].path.read_bytes() == trial['original']
    with pytest.raises(RootfsComponentReplacementConflict, match='aborted'):
        apply(trial)


def test_metadata_entrypoints_cannot_commit_an_upgrade(tmp_path):
    trial = fixture(tmp_path)
    with pytest.raises(OptionalComponentStateError, match='retained definition'):
        trial['state'].review_catalog_transition(trial['old'])
    with pytest.raises(RootfsComponentReplacementError, match='qualified rootfs'):
        trial['manager'].apply_catalog_transition(trial['old'], trial['review'], trial['approval'], observed_at_ns=50)
    with pytest.raises(OptionalComponentStateError, match='retained definition'):
        trial['state'].apply_catalog_transition(trial['old'], trial['review']['transition'],
            updated_at=trial['prospective']['updated_at'])
    assert trial['state'].path.read_bytes() == trial['original']


@pytest.mark.parametrize('mutation', ['stale_state', 'wrong_request', 'wrong_image', 'failed_evidence', 'active_build'])
def test_upgrade_rejects_unproved_or_stale_replacement(tmp_path, mutation):
    trial = fixture(tmp_path)
    if mutation == 'stale_state':
        trial['prior'].record_component_state('cli.grok', status='absent', expected_revision=2)
    elif mutation == 'wrong_request':
        trial['request']['component_request']['state_revision'] += 1
    elif mutation == 'wrong_image':
        (tmp_path / 'candidate/linux/rootfs.tar.gz').write_bytes(b'changed image')
    elif mutation == 'failed_evidence':
        trial['evidence']['checks']['fresh_portable'] = False
    else:
        trial['active']['build_id'] = 'build-other'
    before = trial['state'].path.read_bytes()
    with pytest.raises((ValueError, OptionalComponentStateConflictError, RootfsComponentReplacementStale,
                        RootfsComponentLifecycleConflict)):
        apply(trial)
    assert trial['state'].path.read_bytes() == before


def test_qualified_lean_image_cannot_adopt_installed_library_targets(tmp_path):
    trial = fixture(tmp_path, selected=[])
    with pytest.raises(RootfsComponentReplacementError, match='cover changed installed'):
        apply(trial)
    assert trial['state'].path.read_bytes() == trial['original']


def test_upgrade_recovers_a_committed_state_write_interruption(tmp_path, monkeypatch):
    trial = fixture(tmp_path)
    original_write = trial['state']._atomic_write

    def interrupted(state):
        original_write(state)
        raise OSError('interrupted after catalog commit')

    with monkeypatch.context() as patch:
        patch.setattr(trial['state'], '_atomic_write', interrupted)
        with pytest.raises(OSError, match='after catalog commit'):
            apply(trial)
    assert json.loads(trial['state'].path.read_bytes()) == trial['prospective']
    restarted = OptionalComponentStateAuthority(trial['state'].state_root, catalog=trial['state'].catalog)
    trial['manager'].state_authority = restarted
    trial['lifecycle'].state_authority = restarted
    trial['state'] = restarted
    assert apply(trial)['replayed']
    assert json.loads(restarted.path.read_bytes()) == trial['prospective']


def test_upgrade_replay_is_bound_to_the_same_qualified_image(tmp_path):
    trial = fixture(tmp_path)
    apply(trial)
    before = trial['state'].path.read_bytes()
    receipt, evidence, _ = _candidate(tmp_path / 'other-candidate', trial['request'], trial['graph'],
        marker='another-image', built_at_ns=41)
    trial.update(receipt=receipt, evidence=evidence)
    with pytest.raises(RootfsComponentReplacementConflict, match='another qualified image'):
        apply(trial)
    assert trial['state'].path.read_bytes() == before


@pytest.mark.parametrize('mutation', ['builtin', 'structure', 'unqualified', 'native'])
def test_upgrade_does_not_relax_non_library_or_unqualified_changes(tmp_path, mutation):
    trial = fixture(tmp_path)
    target = copy.deepcopy(trial['state'].catalog)
    if mutation == 'builtin':
        next(row for row in target['components'] if row['install_method'] == 'built_in')['description'] += ' changed'
    elif mutation == 'native':
        next(row for row in target['shared_dependency_groups'] if row['id'] == 'system.media-core')['target']['ref'] = 'sha256:' + 'd' * 64
    else:
        entry = next(row for row in target['components'] if row['id'] == 'inference.vllm')
        if mutation == 'structure':
            entry['description'] += ' changed'
        else:
            entry['target']['qualification_status'] = 'pending_ar_qualification'
    state = OptionalComponentStateAuthority(trial['state'].state_root, catalog=target)
    with pytest.raises(OptionalComponentStateError):
        state.review_rootfs_catalog_upgrade(trial['old'])
    assert state.path.read_bytes() == trial['original']
