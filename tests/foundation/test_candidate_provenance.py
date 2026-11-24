"""Independent reviewers can recover exact preparation evidence without effects."""
from dataclasses import replace
import hashlib
import json

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from agent_rocko.production_self_build import _hash
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.harness_request_schemas import harness_request_schemas
from .test_production_behavioral_gate import authority as authority, change
from .test_mediated_application_services import _specialist_service, _chat_binding


@pytest.fixture
def prepared(authority):
    owner, assessment = authority
    for relative in ('config/fixture.json', 'contracts/fixture.json', 'engines/fixture.txt',
                     'native/windows_guardian/src/fixture.rs'):
        (owner.source_root / relative).write_text('{}\n')
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    owner.qualification_resources = ResourceVector(250, 256*1024*1024, 1, 0, 0, {})
    owner.resource_broker = GlobalResourceBroker(owner.state_root / 'resources.sqlite3',
        ResourceBudget(ResourceVector(1000, 512*1024*1024, 4, 0, 0, {}), zero, zero))
    proposed = owner.propose(operation_id='provenance-operation', proposer_capsule_id='author',
        gap_assessment_sha256=assessment, proposed_at_ns=1,
        changes=[change('src/agent_rocko/value.py', 'VALUE = "caf\u00e9"\n'),
                 change('src/agent_rocko/self_build_tests/test_value.py',
                     'def test_value():\n    from agent_rocko.value import VALUE\n    assert VALUE == "caf\u00e9"\n')])
    saved = owner.prepare(proposed['proposal'], expected_request_sha256=proposed['request_sha256'],
        approval_id='exact-preparation', approved_by='user')
    return owner, proposed, saved


def test_review_pages_expose_exact_bound_evidence_without_rerunning_or_writing(prepared, monkeypatch):
    owner, proposal, saved = prepared
    candidate = saved['candidate_id']
    journal_before = owner._journal_path(candidate).read_bytes()
    def forbidden(*args, **kwargs):
        raise AssertionError('Evidence read attempted an effect')
    for method in ('prepare', 'qualify', 'baseline', 'review'):
        monkeypatch.setattr(owner, method, forbidden)
    expected = dict(assessment=owner.assessment(proposal['proposal']['gap_assessment_sha256']),
        proposal=proposal['proposal'], preparation=owner.candidate(candidate)['prepared'])
    for document, body in expected.items():
        parts, offset = [], 0
        while True:
            page = owner.candidate_provenance(candidate, document=document, offset=offset, limit=997)
            assert page['available'] and page['proposal_ref'] == proposal['request_sha256']
            assert page['content_sha256'] == _hash(body)
            parts.append(page['content'])
            if page['complete']:
                assert page['next_offset'] is None
                break
            assert page['next_offset'] > offset
            offset = page['next_offset']
        assert json.loads(''.join(parts)) == body
    source = owner.candidate_provenance(candidate, document='source')
    assert json.loads(source['content'])['matches_prepared_base']
    (owner.source_root / 'src/agent_rocko/new.py').write_text('changed = True\n')
    source = owner.candidate_provenance(candidate, document='source')
    assert not json.loads(source['content'])['matches_prepared_base']
    assert owner.candidate_provenance(candidate, document='proposal')['available']
    assert owner._journal_path(candidate).read_bytes() == journal_before
    assert not owner.resource_broker.snapshot()['active_count']


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_legacy_saved_proposal_is_read_and_missing_manual_bytes_are_explicit(prepared):
    owner, proposal, saved = prepared
    candidate = saved['candidate_id']
    journal = owner.candidate(candidate)
    artifact = journal.pop('proposal_artifact')
    owner._write_journal(journal)
    assert owner.candidate_provenance(candidate, document='proposal')['content_sha256'] == proposal['request_sha256']
    (owner.artifact_store.root / artifact['relative_path']).unlink()
    assert owner.candidate_provenance(candidate, document='proposal')['available'] is False
    assert owner.candidate_provenance(candidate, document='assessment')['available']


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_legacy_saved_proposal_held_in_the_side_database_is_read(prepared):
    # Source278: the legacy fallback asks the store, so bytes held as a side row are found too.
    from .test_inline_artifact_reader import _inline
    owner, proposal, saved = prepared
    candidate = saved['candidate_id']
    journal = owner.candidate(candidate)
    artifact = journal.pop('proposal_artifact')
    owner._write_journal(journal)
    path = owner.artifact_store.root / artifact['relative_path']
    data = path.read_bytes()
    path.unlink()
    _inline(owner.artifact_store.root, data)
    assert owner.candidate_provenance(candidate, document='proposal')['content_sha256'] == proposal['request_sha256']


@pytest.mark.parametrize('document', ['assessment', 'proposal', 'preparation', 'source'])
def test_evidence_page_verifies_the_sealed_tree_once(prepared, monkeypatch, document):
    owner, _, saved = prepared
    verified = []
    real_verify = owner.assembler.verify_build

    def verify(build):
        verified.append(build.candidate_id)
        return real_verify(build)

    monkeypatch.setattr(owner.assembler, 'verify_build', verify)
    assert owner.candidate_provenance(saved['candidate_id'], document=document)['available']
    assert verified == [saved['candidate_id']]


@pytest.mark.parametrize('document', ['assessment', 'proposal', 'preparation'])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_tampered_evidence_fails_closed(prepared, document):
    owner, proposal, saved = prepared
    journal = owner.candidate(saved['candidate_id'])
    if document == 'assessment':
        target = owner._assessment_path(proposal['proposal']['gap_assessment_sha256'])
    else:
        target = owner.artifact_store.root / journal[document + '_artifact']['relative_path']
    target.write_bytes(b'corrupt')
    with pytest.raises(ValueError):
        owner.candidate_provenance(saved['candidate_id'], document=document)


@pytest.mark.parametrize('extra', [dict(document='../proposal'), dict(offset=True),
    dict(offset=-1), dict(offset=10**9), dict(limit=0), dict(limit=16385), dict(limit=True)])
def test_evidence_pages_reject_invalid_selection_and_bounds(prepared, extra):
    owner, _, saved = prepared
    with pytest.raises(ValueError):
        owner.candidate_provenance(saved['candidate_id'], **{'document': 'proposal', **extra})


def test_provenance_tool_is_new_read_only_discovery_and_schema():
    services = _specialist_service('self_build.manage', [])
    new_id = 'application.self_build.review_provenance'
    binding = default_harness_routing_policy().bind('operation.repository-analysis.reviewer',
        _chat_binding().route, core_system_prompt='Core', review_contract='orchestration.v2')
    for version in (23, 24):
        registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
            services, principal_id='capsule/reviewer', discovery_version=version), discovery_version=version)
        ids = {row['tool_id'] for row in registry.manifest(binding)['tools']}
        assert (new_id in ids) is (version == 24)
        if version == 24:
            tool = registry.resolve(new_id, '1.0.0').definition
            assert tool.effect == 'read_only'
            tool.validate_arguments(dict(candidate_id='candidate', document='proposal', limit=16384))
    Draft202012Validator(harness_request_schemas()['self-build-request.schema.json']).validate(
        dict(action='candidate_provenance', candidate_id='candidate', document='proposal', limit=16384))
    binding = _chat_binding()
    assert tool_discovery_version_for_binding(binding) >= 24  # Source151: new enough to carry the tool; not a pin.
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.31.0')) == 23
