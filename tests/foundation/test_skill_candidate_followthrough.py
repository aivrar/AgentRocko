"""Candidate discovery supplies a usable read without adding any authority."""
import json

from .test_skill_candidate_inventory import _captured
from .test_orchestration_workflow_services import READ, _context, _invoke, _ok, _plain


def test_discovered_candidate_can_be_inspected_but_not_by_another_principal(tmp_path):
    scenario, registry, captured = _captured(tmp_path)
    source_before = scenario.controller._journal(scenario.workflow_id).snapshot()
    catalog = _plain(_ok(_invoke(registry, READ,
        dict(action='skill_catalog', capsule_id='rocko', source='candidate', limit=1))))
    entry = catalog['entries'][0]
    assert catalog['instructions_included'] is False
    assert catalog['activation_performed'] is False
    request = entry['inspection_request']
    inspected = _plain(_ok(_invoke(registry, READ, request)))['candidates'][0]
    assert inspected['package_id'] == captured['package_id']
    assert inspected['package_sha256'] == entry['fingerprint'] == captured['package_sha256']
    assert inspected['content_verified'] is True
    assert 'Read the original file' in inspected['instructions']
    assert json.loads(inspected['metadata_json'])['output_sha256'] == captured['output_sha256']
    assert not inspected['activation_performed'] and not inspected['qualification_performed']
    assert not _invoke(registry, READ, request, _context(principal='capsule/private-observer')).ok
    assert scenario.controller._journal(scenario.workflow_id).snapshot() == source_before
    assert scenario.fabric.skill_packages.resolve_published_metadata(captured['skill_name']) is None
