"""Discovery scales without executing proposals or bypassing publication checks."""
import hashlib
import json
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.agent_skill_packages import AgentSkillPackageAuthority, SkillPublicationReview
from agent_rocko.harness_routing import HarnessSkill, default_harness_routing_policy
from agent_rocko.learned_artifact_authority import LearnedArtifactAuthority
from agent_rocko.skill_candidate_inventory import read_candidates
from agent_rocko.skill_catalog import skill_catalog_page
from .test_agent_skill_packages import _write_skill
from .test_skill_candidate_inventory import _captured
from .test_orchestration_workflow_services import READ, _context, _invoke, _ok, _plain


def _packages(tmp_path, count=1):
    state = tmp_path / 'state'
    authority = AgentSkillPackageAuthority(state, LearnedArtifactAuthority(state))
    packages = []
    for index in range(count):
        root = tmp_path / f'import-{index}'
        folder = _write_skill(root)
        name = f'music-check-{index:02d}'
        raw = (folder / 'SKILL.md').read_text().replace('exact-verification', name)
        raw = raw.replace('  author: agent-rocko-test', '  owner_capsule_id: rocko\n  status: inert_candidate\n  author: agent-rocko-test')
        (folder / 'SKILL.md').write_text(raw)
        destination = folder.with_name(name)
        folder.rename(destination)
        package, _ = authority.import_package(destination, allowed_root=root,
            importer_id='user', imported_at_ns=index + 1, candidate_owner='rocko')
        packages.append(package)
    return authority, packages


def test_candidate_search_is_metadata_only_but_inspection_still_detects_content_tamper(tmp_path, monkeypatch):
    authority, packages = _packages(tmp_path)
    package = packages[0]
    def unexpected(_package):
        raise AssertionError('A listing must not read package payloads')
    original = authority._verify_package
    monkeypatch.setattr(authority, '_verify_package', unexpected)
    assert read_candidates(authority, 'rocko', query='MUSIC CHECK')['candidates'][0]['content_verified'] is False
    assert read_candidates(authority, 'other', query='music')['candidates'] == []
    assert read_candidates(authority, 'rocko', query='missing')['candidates'] == []
    monkeypatch.setattr(authority, '_verify_package', original)
    assert read_candidates(authority, 'rocko', package_id=package.package_id)['candidates'][0]['content_verified'] is True
    path = Path(package.immutable_root) / 'SKILL.md'
    path.chmod(0o600)
    path.write_bytes(path.read_bytes().replace(b'Run the supplied', b'Run the altered'))
    assert read_candidates(authority, 'rocko')['candidates'][0]['content_verified'] is False
    with pytest.raises(RuntimeError, match='manifest mismatch'):
        read_candidates(authority, 'rocko', package_id=package.package_id)


def test_search_pages_cover_matching_candidates_and_refuse_corrupt_metadata(tmp_path):
    authority, packages = _packages(tmp_path, 19)
    page = read_candidates(authority, 'rocko', query='MUSIC')
    second = read_candidates(authority, 'rocko', query='music', after_package_id=page['next_after_package_id'])
    ids = [row['package_id'] for item in (page, second) for row in item['candidates']]
    assert ids == sorted(package.package_id for package in packages)
    assert second['next_after_package_id'] is None
    with authority._connect() as connection:
        connection.execute("UPDATE skill_packages SET package_sha256=? WHERE package_id=?", ('0' * 64, ids[0]))
    with pytest.raises(RuntimeError, match='hash mismatch'):
        read_candidates(authority, 'rocko')


@pytest.mark.parametrize('query', ['x' * 513, ' '.join('word' + str(i) for i in range(17)), '%', 7])
def test_queries_are_bounded_before_storage_work(tmp_path, query):
    authority, _ = _packages(tmp_path)
    with pytest.raises(ValueError):
        read_candidates(authority, 'rocko', query=query)


def test_unified_catalog_has_bounded_pages_role_filters_and_owner_bound_cursors(tmp_path):
    scenario, registry, captured = _captured(tmp_path)
    request = dict(action='skill_catalog', capsule_id='rocko', limit=3)
    seen = []
    page = _plain(_ok(_invoke(registry, READ, request)))
    first_cursor = page['next_cursor']
    for _ in range(80):
        assert len(page['entries']) <= 3
        assert len(json.dumps(page).encode()) <= 24 * 1024
        assert page['instructions_included'] is False and page['activation_performed'] is False
        seen.extend(page['entries'])
        if page['next_cursor'] is None:
            break
        page = _plain(_ok(_invoke(registry, READ, {**request, 'cursor': page['next_cursor']})))
    else:
        pytest.fail('Discovery did not exhaust its finite inventory')
    assert len({row['entry_id'] for row in seen}) == len(seen)
    assert {'builtin', 'reference', 'candidate'} <= {row['source'] for row in seen}
    candidate = next(row for row in seen if row['source'] == 'candidate')
    assert candidate['status'] == 'candidate' and candidate['fingerprint'] == captured['package_sha256']
    assert all(row['status'] == 'reference_only' for row in seen if row['source'] == 'reference')
    assert not _invoke(registry, READ, request, _context(principal='capsule/private-observer')).ok
    changed = _invoke(registry, READ, {**request, 'query': 'music', 'cursor': first_cursor})
    assert not changed.ok and changed.status == 400
    role = _plain(_ok(_invoke(registry, READ, {**request, 'role_id': 'reviewer.independent', 'limit': 16})))
    assert all('reviewer.independent' in row['allowed_roles'] for row in role['entries'])
    assert not any(row['source'] in {'reference', 'candidate'} for row in role['entries'])


def _publication_rows(authority, count):
    for index in range(count):
        name = f'music.task.{index:03d}'
        package_id = f'package.{index:03d}'
        skill = HarnessSkill(name, '1.0', 'Target melody' if index == count - 1 else 'Unrelated speech',
                             'Do not execute.', ('worker.repository-analysis',), ('repository.read',))
        review = SkillPublicationReview(1, package_id, f'artifact.{index}', 'reviewer', True,
            skill.allowed_roles, ('repository.read',), ('read_file',), ('a' * 64,), index + 1)
        encoded_skill = json.dumps(skill.as_dict()).encode()
        encoded_review = json.dumps(review.as_dict()).encode()
        with authority._connect() as connection:
            connection.execute('INSERT INTO published_skills VALUES (?,?,?,?,?,?,?)',
                (package_id, name, f'artifact.{index}', hashlib.sha256(encoded_review).hexdigest(),
                 hashlib.sha256(encoded_skill).hexdigest(), encoded_review, encoded_skill))


def test_publication_scan_can_reach_hits_after_256_without_verifying_unrelated_packages(tmp_path, monkeypatch):
    authority, _ = _packages(tmp_path)
    _publication_rows(authority, 260)
    monkeypatch.setattr(authority.learned_artifacts, 'resolve', lambda kind, name:
        SimpleNamespace(artifact_id='artifact.' + str(int(name.rsplit('.', 1)[1]))))
    verified = []
    def verify(row):
        verified.append(row['package_id'])
        assert row['package_id'] == 'package.259'
        return object()
    monkeypatch.setattr(authority, '_verified_publication', verify)
    monkeypatch.setattr(authority, '_publication_metadata', lambda item:
        SimpleNamespace(as_dict=lambda: {'skill_id': 'music.task.259', 'package_id': 'package.259'}))
    first = authority.published_page(query='target melody')
    assert first['entries'] == [] and first['scanned_count'] == 256
    assert verified == [] and first['next_after_package_id'] == 'package.255'
    second = authority.published_page(query='target melody', after_package_id=first['next_after_package_id'])
    assert second['entries'][0]['skill_id'] == 'music.task.259'
    assert second['next_after_package_id'] is None and verified == ['package.259']
    # The old ranked API also filters before checking payloads; matched hits still
    # go through exactly the existing verification method.
    authority.search_published('speech', role_id='reviewer.independent', role_authorities=())
    assert verified == ['package.259']


def test_cursor_and_unavailable_sources_do_not_manufacture_a_routing_decision():
    policy = default_harness_routing_policy()
    fabric = SimpleNamespace(harness=SimpleNamespace(runtime=SimpleNamespace(routing_policy=policy)),
                             skill_packages=None)
    page = skill_catalog_page(fabric, 'rocko', source='published')
    assert page['unavailable_sources'] == ['published'] and page['entries'] == []
    first = skill_catalog_page(fabric, 'rocko', source='builtin', limit=1)
    with pytest.raises(ValueError, match='restart'):
        skill_catalog_page(fabric, 'other', source='builtin', cursor=first['next_cursor'])
    fabric.harness.runtime.routing_policy = replace(policy, version='changed')
    with pytest.raises(ValueError, match='restart'):
        skill_catalog_page(fabric, 'rocko', source='builtin', cursor=first['next_cursor'])


def test_pending_cleanup_is_not_advertised_as_an_executable_skill(tmp_path):
    authority, packages = _packages(tmp_path)
    package = packages[0]
    with authority._connect() as connection:
        connection.execute('UPDATE skill_candidate_inbox SET archived=1 WHERE package_id=?', (package.package_id,))
        connection.execute('INSERT INTO skill_candidate_deletions VALUES (?,?,?,0)',
            (package.package_id, 'rocko', package.package_manifest_sha256))
    fabric = SimpleNamespace(harness=None, skill_packages=authority)
    page = skill_catalog_page(fabric, 'rocko', source='candidate', status='archived')
    assert page['entries'] == [] and page['pending_cleanup_count'] == 1
    assert read_candidates(authority, 'rocko', include_archived=True)['candidates'][0]['cleanup_pending']


def test_skill_package_inspection_and_candidate_cleanup_follow_a_moved_state_root(tmp_path):
    from agent_rocko.skill_candidate_inventory import archive_candidate, delete_candidate
    authority, packages = _packages(tmp_path)
    package = packages[0]
    authority.learned_artifacts.propose(artifact_id='skill.portable', artifact_type='skill', scope_id='portable', version=1,
        content=b'Portable skill test.', proposer_id='user', provenance_sha256=('a' * 64,),
        baseline_artifact_id=None, created_at_ns=1)
    original_record = authority.database_path.read_bytes()
    moved = tmp_path / 'portable-moved'
    shutil.copytree(tmp_path / 'state', moved)
    restarted = AgentSkillPackageAuthority(moved, LearnedArtifactAuthority(moved))
    assert restarted.learned_artifacts.state('skill.portable').status == 'shadow'
    inspected = read_candidates(restarted, 'rocko', package_id=package.package_id)
    assert inspected['candidates'][0]['content_verified'] is True
    assert restarted.load(package.package_id).immutable_root.startswith(str(moved))
    archive_candidate(restarted, 'rocko', package_id=package.package_id,
                      expected_package_sha256=package.package_manifest_sha256)
    assert delete_candidate(restarted, 'rocko', package_id=package.package_id,
        expected_package_sha256=package.package_manifest_sha256)['cleanup_complete']
    assert authority.database_path.read_bytes() == original_record
    assert Path(package.immutable_root).exists()
    content = restarted.learned_artifacts.content_root / hashlib.sha256(b'Portable skill test.').hexdigest()
    content.chmod(0o600)
    content.write_bytes(b'Modified skill test.')
    with pytest.raises(RuntimeError, match='hash mismatch'):
        restarted.learned_artifacts.state('skill.portable')
