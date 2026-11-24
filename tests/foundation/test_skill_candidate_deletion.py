"""Explicit deletion cannot erase qualification evidence or break retry safety."""
import hashlib
from pathlib import Path

import pytest

from agent_rocko.agent_skill_packages import AgentSkillPackageError
from agent_rocko.skill_candidate_inventory import archive_candidate, delete_candidate, read_candidates
from .test_skill_candidate_inventory import _captured
from .test_workflow_skill_candidates import _request
from .test_orchestration_workflow_services import MANAGE, _invoke


def _args(captured):
    return dict(package_id=captured['package_id'], expected_package_sha256=captured['package_sha256'])


def test_delete_frees_quota_preserves_source_and_replays_after_restart(tmp_path):
    scenario, registry, captured = _captured(tmp_path)
    packages = scenario.fabric.skill_packages
    args = _args(captured)
    package = packages.load(captured['package_id'])
    source = scenario.controller._journal(scenario.workflow_id).snapshot()
    with pytest.raises(ValueError, match='Archive'):
        delete_candidate(packages, 'rocko', **args)
    archive_candidate(packages, 'rocko', **args)
    assert delete_candidate(packages, 'rocko', **args)['cleanup_complete']
    assert not Path(package.immutable_root).exists()
    assert read_candidates(packages, 'rocko', include_archived=True)['retained_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id).snapshot() == source
    reopened = type(packages)(scenario.fabric.state_root, packages.learned_artifacts)
    assert delete_candidate(reopened, 'rocko', **args)['replayed']
    assert read_candidates(reopened, 'rocko', package_id=package.package_id)['deleted']
    # Exact capture is explicitly deleted, rather than silently resurrected.
    assert not _invoke(registry, MANAGE, _request(scenario)).ok
    assert not Path(package.immutable_root).exists()
    assert _invoke(registry, MANAGE, {**_request(scenario), 'procedure':'New distinct proposal.'}).ok


def test_delete_requires_owner_hash_and_refuses_qualified_candidate(tmp_path):
    scenario, _, captured = _captured(tmp_path)
    packages = scenario.fabric.skill_packages
    args = _args(captured)
    archive_candidate(packages, 'rocko', **args)
    with pytest.raises(ValueError):
        delete_candidate(packages, 'another-owner', **args)
    with pytest.raises(ValueError, match='changed'):
        delete_candidate(packages, 'rocko', **{**args, 'expected_package_sha256':'0'*64})
    package = packages.load(captured['package_id'])
    packages.learned_artifacts.propose(artifact_id='retained-candidate', artifact_type='skill',
        scope_id=package.skill_name, version=1, content=package.promotion_content(), proposer_id='owner',
        provenance_sha256=(package.package_manifest_sha256,), baseline_artifact_id=None, created_at_ns=1)
    with pytest.raises(ValueError, match='qualification'):
        delete_candidate(packages, 'rocko', **args)
    assert packages.load(package.package_id) == package


def test_interrupted_cleanup_stays_fenced_and_retries_without_losing_quota(tmp_path, monkeypatch):
    scenario, _, captured = _captured(tmp_path)
    packages = scenario.fabric.skill_packages
    args = _args(captured)
    archive_candidate(packages, 'rocko', **args)
    original = Path.unlink
    calls = []
    def interrupted(path, *a, **kw):
        if path.parent.parent == packages.content_root:
            calls.append(path)
            if len(calls) == 2:
                raise OSError('simulated disk failure')
        return original(path, *a, **kw)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', interrupted)
        with pytest.raises(OSError, match='simulated'):
            delete_candidate(packages, 'rocko', **args)
    retained = read_candidates(packages, 'rocko', include_archived=True)
    assert retained['retained_count'] == 1 and retained['candidates'][0]['cleanup_pending']
    with pytest.raises(AgentSkillPackageError, match='deleted'):
        packages.load(captured['package_id'])
    assert delete_candidate(packages, 'rocko', **args)['cleanup_complete']
    assert read_candidates(packages, 'rocko')['retained_count'] == 0


def test_delete_refuses_unexpected_files_without_marking_package(tmp_path):
    scenario, _, captured = _captured(tmp_path)
    packages = scenario.fabric.skill_packages
    args = _args(captured)
    package = packages.load(captured['package_id'])
    archive_candidate(packages, 'rocko', **args)
    extra = Path(package.immutable_root) / 'unexpected.txt'
    extra.write_text('Keep me')
    with pytest.raises(AgentSkillPackageError, match='unexpected'):
        delete_candidate(packages, 'rocko', **args)
    assert extra.read_text() == 'Keep me'
    extra.unlink()
    assert packages.load(package.package_id) == package


def test_delete_refuses_unexpected_directory_and_model_initiated_disposition(tmp_path):
    from dataclasses import replace
    from .test_orchestration_workflow_services import _context
    scenario, registry, captured = _captured(tmp_path)
    packages = scenario.fabric.skill_packages
    args = _args(captured)
    package = packages.load(captured['package_id'])
    archive_candidate(packages, 'rocko', **args)
    request = dict(action='delete_skill_candidate', capsule_id='rocko', **args)
    refused = _invoke(registry, MANAGE, request, replace(_context(), operation_id='model-operation'))
    assert not refused.ok
    extra = Path(package.immutable_root)/'keep-directory'
    extra.mkdir()
    with pytest.raises(AgentSkillPackageError, match='unexpected directory'):
        delete_candidate(packages, 'rocko', **args)
    assert extra.is_dir()
    extra.rmdir()
    assert packages.load(package.package_id) == package


def test_publication_reference_blocks_even_without_a_learned_record(tmp_path):
    scenario, _, captured = _captured(tmp_path)
    packages = scenario.fabric.skill_packages
    args = _args(captured)
    archive_candidate(packages, 'rocko', **args)
    connection = packages._connect()
    try:
        connection.execute('INSERT INTO published_skills VALUES (?,?,?,?,?,?,?)',
            (captured['package_id'], captured['skill_name'], 'prior-skill', hashlib.sha256(b'{}').hexdigest(),
             hashlib.sha256(b'{}').hexdigest(), b'{}', b'{}'))
    finally:
        connection.close()
    with pytest.raises(ValueError, match='publication'):
        delete_candidate(packages, 'rocko', **args)
