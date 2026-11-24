"""Candidate retention is bounded, owner-scoped and cannot activate learning."""
import json
import hashlib
from dataclasses import replace

import pytest

from agent_rocko.skill_candidate_inventory import archive_candidate, read_candidates
from .test_workflow_revision_evidence import _ready
from .test_workflow_skill_candidates import _request
from .test_orchestration_workflow_services import MANAGE, READ, _context, _invoke, _ok, _plain, _registry


def _captured(tmp_path):
    scenario, _ = _ready(tmp_path)
    registry = _registry(scenario)
    result = _plain(_ok(_invoke(registry, MANAGE, _request(scenario))))
    return scenario, registry, result


def test_inventory_inspection_and_archive_preserve_exact_evidence_across_restart(tmp_path):
    scenario, registry, captured = _captured(tmp_path)
    request = dict(action='skill_candidates', capsule_id='rocko')
    listing = _plain(_ok(_invoke(registry, READ, request)))
    assert listing['retained_count'] == 1
    assert listing['candidates'][0]['package_id'] == captured['package_id']
    inspect = _plain(_ok(_invoke(registry, READ,
        dict(action='skill_candidate', capsule_id='rocko', package_id=captured['package_id']))))
    assert 'Read the original file' in inspect['candidates'][0]['instructions']
    metadata = json.loads(inspect['candidates'][0]['metadata_json'])
    assert metadata['output_sha256'] == captured['output_sha256']
    archive = dict(action='archive_skill_candidate', capsule_id='rocko', package_id=captured['package_id'],
                   expected_package_sha256=captured['package_sha256'])
    result = _plain(_ok(_invoke(registry, MANAGE, archive)))
    assert result['archived'] and result['evidence_retained'] and not result['activation_changed']
    assert not _plain(_ok(_invoke(registry, READ, request)))['candidates']
    assert _plain(_ok(_invoke(registry, MANAGE, archive)))['replayed']
    # Use the actual stored root, independent of the test scenario layout.
    authority = type(scenario.fabric.skill_packages)(scenario.fabric.state_root,
        scenario.fabric.skill_packages.learned_artifacts)
    retained = read_candidates(authority, 'rocko', include_archived=True)
    assert retained['candidates'][0]['archived']
    assert authority.load(captured['package_id']).package_manifest_sha256 == captured['package_sha256']
    assert authority.resolve_published_metadata(captured['skill_name']) is None


def test_candidate_ownership_and_exact_hash_are_enforced(tmp_path):
    scenario, registry, captured = _captured(tmp_path)
    assert not _invoke(registry, READ, dict(action='skill_candidates', capsule_id='rocko'),
                       _context(principal='capsule/private-observer')).ok
    with pytest.raises(ValueError, match="owner's inbox"):
        read_candidates(scenario.fabric.skill_packages, 'other', package_id=captured['package_id'])
    with pytest.raises(ValueError, match='changed'):
        archive_candidate(scenario.fabric.skill_packages, 'rocko', package_id=captured['package_id'],
                          expected_package_sha256='0' * 64)
    assert not read_candidates(scenario.fabric.skill_packages, 'rocko')['candidates'][0]['archived']


def test_retention_limit_refuses_before_copy_and_exact_replay_still_works(tmp_path):
    scenario, registry, captured = _captured(tmp_path)
    packages = scenario.fabric.skill_packages
    connection = packages._connect()
    try:
        connection.executemany('INSERT INTO skill_candidate_inbox VALUES (?,?,0)',
            [('reserved-' + str(i), 'rocko') for i in range(127)])
    finally:
        connection.close()
    before = set(packages.content_root.iterdir())
    request = _request(scenario)
    assert _plain(_ok(_invoke(registry, MANAGE, request)))['replayed']
    refused = _invoke(registry, MANAGE, {**request, 'procedure': 'A new unqualified proposal.'})
    assert not refused.ok
    assert set(packages.content_root.iterdir()) == before
    assert not list(packages.root.glob('.skill-candidate-*'))


def test_archiving_does_not_free_retention_or_change_source_workflow(tmp_path):
    scenario, registry, captured = _captured(tmp_path)
    before = scenario.controller._journal(scenario.workflow_id).snapshot()
    archive_candidate(scenario.fabric.skill_packages, 'rocko', package_id=captured['package_id'],
                      expected_package_sha256=captured['package_sha256'])
    assert read_candidates(scenario.fabric.skill_packages, 'rocko')['retained_count'] == 1
    assert scenario.controller._journal(scenario.workflow_id).snapshot() == before


def test_legacy_capture_is_indexed_once_and_corrupt_record_does_not_break_startup(tmp_path):
    scenario, registry, captured = _captured(tmp_path)
    packages = scenario.fabric.skill_packages
    connection = packages._connect()
    try:
        connection.execute('DELETE FROM skill_candidate_inbox')
        connection.execute('DELETE FROM skill_candidate_index_state')
        connection.execute('INSERT INTO skill_packages VALUES (?,?,?,?)',
                           ('bad-record', 'bad', hashlib.sha256(b'{}').hexdigest(), b'{}'))
    finally:
        connection.close()
    reopened = type(packages)(scenario.fabric.state_root, packages.learned_artifacts)
    listing = read_candidates(reopened, 'rocko')
    assert listing['candidates'][0]['package_id'] == captured['package_id']
    assert listing['legacy_index_complete'] is False
    assert listing['retained_count'] == 1
    assert not read_candidates(reopened, 'different-owner')['candidates']


def test_get_query_boolean_and_missing_inspection_id(tmp_path):
    scenario, registry, captured = _captured(tmp_path)
    query = dict(action='skill_candidates', capsule_id='rocko', include_archived='false')
    assert _plain(_ok(_invoke(registry, READ, query)))['retained_count'] == 1
    assert not _invoke(registry, READ, {**query, 'include_archived':'sometimes'}).ok
    assert not _invoke(registry, READ, dict(action='skill_candidate', capsule_id='rocko')).ok


def test_model_disposes_candidates_through_its_effect_tool_never_through_coordination(tmp_path):
    # parity-1: the page's Archive and Delete are open to a model's approved effect call; a coordination call is not.
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    scenario, registry, captured = _captured(tmp_path)
    request = dict(action='archive_skill_candidate', capsule_id='rocko', package_id=captured['package_id'],
                   expected_package_sha256=captured['package_sha256'])

    def model(**extra):
        return ApplicationServiceContext('model-call', ApplicationPrincipal.internal(
            'capsule/rocko', ('orchestrators:manage', 'orchestrators:read')), operation_id='operation-test',
            mediated_workload_id='w-1', mediated_lease_id='l-1', mediated_fencing_token=1, **extra)
    # A coordination call, a model call the executor did not approve, or any other model execution: refused, as before.
    for refused_context in (model(coordination_action='create'), model(),
                            replace(_context(), operation_id='operation-test')):
        response = _invoke(registry, MANAGE, request, refused_context)
        assert not response.ok and 'agents cannot dispose candidates' in response.error_message
    assert not read_candidates(scenario.fabric.skill_packages, 'rocko')['candidates'][0]['archived']
    for context in (replace(_context(), operation_id='operation-test'), _context()):
        capabilities = _plain(_ok(_invoke(registry, MANAGE, {'action':'capabilities'}, context)))
        assert 'user_only_actions' not in capabilities
        assert {'archive_skill_candidate','delete_skill_candidate'} <= set(capabilities['actions'])
    archived = _plain(_ok(_invoke(registry, MANAGE, request, model(mediated_tool_call=True))))
    assert archived['archived'] and not archived['activation_changed']


def test_candidate_pages_cover_exact_inventory_without_partial_or_duplicate_rows(tmp_path):
    scenario, registry, captured = _captured(tmp_path)
    request = _request(scenario)
    expected = {captured['package_id']}
    for index in range(18):
        result = _plain(_ok(_invoke(registry, MANAGE,
            {**request, 'procedure': f'Proposed page item {index}. Read exact saved evidence.'})))
        expected.add(result['package_id'])
    packages = scenario.fabric.skill_packages
    first = read_candidates(packages, 'rocko')
    assert len(first['candidates']) == 16 and first['next_after_package_id']
    second = read_candidates(packages, 'rocko', after_package_id=first['next_after_package_id'])
    assert len(second['candidates']) == 3 and second['next_after_package_id'] is None
    actual = [row['package_id'] for page in (first, second) for row in page['candidates']]
    assert actual == sorted(expected)
    assert first['retained_count'] == second['retained_count'] == 19
    assert not read_candidates(packages, 'other-owner')['candidates']
