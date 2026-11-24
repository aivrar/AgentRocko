"""Regressions for relocation, legacy discovery and bounded verification costs."""
import shutil
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.agent_skill_packages import AgentSkillPackageAuthority, AgentSkillPackageError
from agent_rocko.learned_artifact_authority import LearnedArtifactAuthority
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.skill_candidate_inventory import archive_candidate, delete_candidate, read_candidates
from agent_rocko.skill_catalog import _reference_library, skill_catalog_page
from .test_agent_skill_packages import _write_skill
from .test_skill_discovery import _packages


def test_exact_proposal_reimport_after_move_preserves_identity_and_original_record(tmp_path):
    packages, saved = _packages(tmp_path)
    original = saved[0]
    source = tmp_path / 'import-0' / original.skill_name
    moved = tmp_path / 'moved-state'
    shutil.copytree(tmp_path / 'state', moved)
    authority = AgentSkillPackageAuthority(moved, LearnedArtifactAuthority(moved))
    with authority._connect() as connection:
        before = bytes(connection.execute('SELECT package_json FROM skill_packages').fetchone()[0])
    result, replayed = authority.import_package(source, allowed_root=source.parent,
        importer_id='user', imported_at_ns=99, candidate_owner='rocko')
    assert replayed and result == authority.load(original.package_id)
    assert result.promotion_dict() == original.promotion_dict()
    assert result.imported_at_ns == original.imported_at_ns
    assert Path(result.immutable_root).is_relative_to(moved)
    with authority._connect() as connection:
        assert bytes(connection.execute('SELECT package_json FROM skill_packages').fetchone()[0]) == before
    assert packages.load(original.package_id) == original


def _legacy_packages(tmp_path, count=130):
    state = tmp_path / 'state'
    authority = AgentSkillPackageAuthority(state, LearnedArtifactAuthority(state))
    saved = []
    for index in range(count):
        source_root = tmp_path / f'import-{index}'
        folder = _write_skill(source_root)
        name = f'legacy-{index:03d}'
        text = (folder / 'SKILL.md').read_text().replace('exact-verification', name)
        text = text.replace('  author: agent-rocko-test',
            '  owner_capsule_id: rocko\n  status: inert_candidate\n  captured_by: first-party-ui:test\n  author: agent-rocko-test')
        (folder / 'SKILL.md').write_text(text)
        destination = folder.with_name(name)
        folder.rename(destination)
        item, _ = authority.import_package(destination, allowed_root=source_root,
            importer_id='user', imported_at_ns=index + 1)
        saved.append(item)
    with authority._connect() as connection:
        connection.execute('DELETE FROM skill_candidate_index_state')
    return AgentSkillPackageAuthority(state, authority.learned_artifacts), saved


def test_legacy_owner_over_quota_can_page_search_and_reclaim_without_widening_capture_quota(tmp_path):
    authority, packages = _legacy_packages(tmp_path)
    expected = sorted(package.package_id for package in packages)
    page, actual = read_candidates(authority, 'rocko'), []
    for _ in range(12):
        actual.extend(row['package_id'] for row in page['candidates'])
        assert len(page['candidates']) <= 16 and page['retained_count'] == 130
        after = page['next_after_package_id']
        if after is None:
            break
        page = read_candidates(authority, 'rocko', after_package_id=after)
    else:
        pytest.fail('Legacy inbox never exhausted')
    assert actual == expected
    fabric = SimpleNamespace(harness=None, skill_packages=authority)
    first = skill_catalog_page(fabric, 'rocko', source='candidate', query='legacy-129')
    assert first['entries'] == [] and first['next_cursor']
    last = skill_catalog_page(fabric, 'rocko', source='candidate', query='legacy-129', cursor=first['next_cursor'])
    assert [row['skill_id'] for row in last['entries']] == ['legacy-129']
    assert last['next_cursor'] is None
    assert read_candidates(authority, 'other')['candidates'] == []
    source = tmp_path / 'import-0' / packages[0].skill_name
    (source / 'SKILL.md').write_text((source / 'SKILL.md').read_text() + '\nA distinct proposal.\n')
    with pytest.raises(AgentSkillPackageError, match='limit reached'):
        authority.import_package(source, allowed_root=source.parent, importer_id='user',
            imported_at_ns=999, candidate_owner='rocko')
    for package in packages[-3:]:
        arguments = dict(package_id=package.package_id, expected_package_sha256=package.package_manifest_sha256)
        assert read_candidates(authority, 'rocko', package_id=package.package_id)['candidates'][0]['content_verified']
        archive_candidate(authority, 'rocko', **arguments)
        assert delete_candidate(authority, 'rocko', **arguments)['cleanup_complete']
    assert read_candidates(authority, 'rocko', include_archived=True)['retained_count'] == 127
    assert not authority.import_package(source, allowed_root=source.parent, importer_id='user',
        imported_at_ns=999, candidate_owner='rocko')[1]


@pytest.mark.parametrize('query', [None, 'music', 'deletion'])
def test_pending_cleanup_count_is_owner_wide_and_independent_of_query(tmp_path, query):
    authority, saved = _packages(tmp_path)
    item = saved[0]
    with authority._connect() as connection:
        connection.execute('UPDATE skill_candidate_inbox SET archived=1 WHERE package_id=?', (item.package_id,))
        connection.execute('INSERT INTO skill_candidate_deletions VALUES (?,?,?,0)',
            (item.package_id, 'rocko', item.package_manifest_sha256))
    fabric = SimpleNamespace(harness=None, skill_packages=authority)
    assert skill_catalog_page(fabric, 'rocko', source='candidate', query=query)['pending_cleanup_count'] == 1
    assert skill_catalog_page(fabric, 'other', source='candidate', query=query)['pending_cleanup_count'] == 0


def test_longest_reference_cursor_can_continue_under_the_existing_byte_bound():
    names = ['a', 'x' * 128, 'z']
    entries = [SimpleNamespace(entry_id='maintained-skill.' + name, kind='maintained_skill',
        name=name, description='Reference.', required_tool_ids=(), instruction_sha256='a' * 64) for name in names]
    fabric = SimpleNamespace(harness=None, skill_packages=None,
        harness_behavior_library=SimpleNamespace(entries=entries))
    found, cursor = [], None
    for _ in range(3):
        page = skill_catalog_page(fabric, 'rocko', source='reference', limit=1, cursor=cursor)
        found.extend(row['skill_id'] for row in page['entries'])
        cursor = page['next_cursor']
        if cursor:
            assert len(cursor.encode()) <= 256
    assert found == names and cursor is None


@pytest.mark.parametrize('limit', [1, 2, 8])
def test_publication_checks_stop_at_the_available_catalog_page_space(limit):
    calls = []
    class Packages:
        def published_page(self, **arguments):
            calls.append(arguments)
            return {'entries': [], 'next_after_package_id': 'package.more'}
    fabric = SimpleNamespace(harness=None, skill_packages=Packages())
    skill_catalog_page(fabric, 'rocko', source='published', limit=limit)
    assert calls[0]['limit'] == limit
    # One builtin consumes one place on a mixed-source page.
    skill = SimpleNamespace(skill_id='only', enabled=True, qualified=True, description='Builtin.',
        allowed_roles=(), required_authorities=(), instruction_sha256='a' * 64)
    policy = SimpleNamespace(role_map={}, phase_routes=(), skills=(skill,), policy_sha256='b' * 64, version='fixture')
    fabric.harness = SimpleNamespace(runtime=SimpleNamespace(routing_policy=policy))
    fabric.harness_behavior_library = SimpleNamespace(entries=())
    calls.clear()
    skill_catalog_page(fabric, 'rocko', limit=limit)
    assert not calls if limit == 1 else calls[0]['limit'] == limit - 1


def test_lazy_library_failure_clears_on_success_and_full_loader_reuses_verified_library(tmp_path, monkeypatch):
    import agent_rocko.harness_behavior_library as behavior
    import agent_rocko.orchestrator_fabric as orchestration
    calls = []
    verified = object()
    def load(root):
        calls.append(root)
        if len(calls) == 1:
            raise OSError('Temporarily unavailable')
        return verified
    monkeypatch.setattr(behavior, 'HarnessBehaviorLibrary', load)
    monkeypatch.setattr(orchestration, 'HarnessBehaviorLibrary', load)
    fabric = SimpleNamespace(source_root=tmp_path, harness_behavior_library=None,
        harness_behavior_library_error=None, _donor_library_lock=threading.Lock(), _donor_libraries_loaded=False)
    assert _reference_library(fabric) is None
    assert fabric.harness_behavior_library_error == 'OSError'
    assert _reference_library(fabric) is verified
    assert fabric.harness_behavior_library_error is None
    for name in ('HarnessToolSourceLibrary', 'HarnessRequiredToolSourceLibrary', 'HarnessBehaviorDispositionLedger',
                 'HarnessRequiredToolDispositionLedger', 'DonorSourceArchive', 'DonorFeatureDispositionLedger'):
        monkeypatch.setattr(orchestration, name, lambda *args, **kwargs: object())
    OrchestratorFabric._ensure_donor_libraries(fabric)
    assert fabric.harness_behavior_library is verified and len(calls) == 2
    assert fabric.harness_behavior_library_error is None and fabric._donor_libraries_loaded


def test_full_loader_clears_an_earlier_behavior_error_on_success(tmp_path, monkeypatch):
    import agent_rocko.orchestrator_fabric as orchestration
    fabric = SimpleNamespace(source_root=tmp_path, harness_behavior_library=None,
        harness_behavior_library_error='OSError', _donor_library_lock=threading.Lock(), _donor_libraries_loaded=False)
    for name in ('HarnessBehaviorLibrary', 'HarnessToolSourceLibrary', 'HarnessRequiredToolSourceLibrary',
                 'HarnessBehaviorDispositionLedger', 'HarnessRequiredToolDispositionLedger',
                 'DonorSourceArchive', 'DonorFeatureDispositionLedger'):
        monkeypatch.setattr(orchestration, name, lambda *args, **kwargs: object())
    OrchestratorFabric._ensure_donor_libraries(fabric)
    assert fabric.harness_behavior_library is not None and fabric.harness_behavior_library_error is None
