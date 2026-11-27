"""Saved proposals remove retransmission without adding authority or weakening evidence."""
from dataclasses import replace
import hashlib
import json

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore, operation_stream_id
from agent_rocko.harness_request_schemas import harness_request_schemas
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import (
    MediatedToolGrantRefused, MediatedToolInvalidArguments, MediatedToolPermissionDenied,
)
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.production_self_build import _hash
from agent_rocko.self_build_task_tools import saved_proposal_projection
from agent_rocko.self_build_workspace import SelfBuildProposalReferenceError
from agent_rocko.task_build_authorization import TaskBuildAuthorization
from .test_production_behavioral_gate import authority as authority, change, publish_fixture_revision
from .test_task_build_authorization import task as task, _grant, _invocation
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


def proposal_arguments(authority, *, author='rocko', timestamp=1):
    return dict(operation_id='candidate-operation', proposer_capsule_id=author,
        gap_assessment_sha256=authority[1], proposed_at_ns=timestamp,
        changes=[change('src/agent_rocko/value.py', 'VALUE = "caf\u00e9"\n'),
                 change('src/agent_rocko/self_build_tests/test_value.py',
                        'def test_value():\n    from agent_rocko.value import VALUE\n    assert VALUE == "caf\u00e9"\n')])


SCOPE = dict(request_operation_id='owned-operation', request_workload_id='owned-workload')


def test_saved_reference_reopens_exact_bytes_and_deduplicates_publication(authority):
    owner, _ = authority
    arguments = proposal_arguments(authority)
    manual = owner.propose(**arguments)
    assert 'proposal_ref' not in manual and saved_proposal_projection(manual) == manual
    result = owner.propose(**arguments, **SCOPE)
    assert owner.propose(**arguments, **SCOPE) == result
    assert result['proposal_ref'] == manual['request_sha256']
    owner.event_store = HarnessEventStore(owner.state_root / 'events.sqlite3')
    owner.artifact_store = ImmutableHarnessArtifactStore(owner.state_root / 'artifacts')
    observed = owner.saved_proposal(result['proposal_ref'], proposer_capsule_id='rocko', **SCOPE)
    assert observed == manual['proposal']
    observed['arguments']['changes'][0]['after_content'] = 'tampered'
    assert owner.saved_proposal(result['proposal_ref'], proposer_capsule_id='rocko', **SCOPE) == manual['proposal']
    compact = saved_proposal_projection(result)
    assert 'proposal' not in compact and compact['change_count'] == 2
    assert compact['next_tool'] == 'application.self_build.prepare_saved'
    assert len(json.dumps(compact)) < len(json.dumps(result)) / 2
    assert not (owner.source_root / arguments['changes'][0]['path']).exists()


@pytest.mark.parametrize('foreign', [dict(request_operation_id='other-operation'),
    dict(request_workload_id='other-workload'), dict(proposer_capsule_id='other-author')])
def test_reference_cannot_cross_owning_scope(authority, foreign):
    owner, _ = authority
    result = owner.propose(**proposal_arguments(authority), **SCOPE)
    with pytest.raises(SelfBuildProposalReferenceError, match='caller and workload'):
        owner.saved_proposal(result['proposal_ref'], **{**SCOPE, 'proposer_capsule_id':'rocko', **foreign})


@pytest.mark.parametrize('reference', [None, 'invented', 'f' * 64, 'sha256:' + 'f' * 64])
def test_missing_or_malformed_reference_is_input_feedback(authority, reference):
    with pytest.raises(SelfBuildProposalReferenceError):
        authority[0].saved_proposal(reference, proposer_capsule_id='rocko', **SCOPE)


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_corrupt_saved_artifact_is_a_hard_integrity_failure(authority):
    owner, _ = authority
    result = owner.propose(**proposal_arguments(authority), **SCOPE)
    key = hashlib.sha256(json.dumps([SCOPE['request_workload_id'], 'rocko', result['proposal_ref']],
        separators=(',', ':')).encode()).hexdigest()
    event, = owner.event_store.read_correlation(operation_stream_id(owner.event_session,
        SCOPE['request_operation_id']), 'self-build-proposal:' + key, limit=1)
    path = owner.artifact_store.root / event.payload['artifact']['relative_path']
    path.chmod(0o600)
    path.write_bytes(b'corrupt')
    with pytest.raises(ValueError, match='integrity') as caught:
        owner.saved_proposal(result['proposal_ref'], proposer_capsule_id='rocko', **SCOPE)
    assert not isinstance(caught.value, SelfBuildProposalReferenceError)


@pytest.mark.parametrize('refused', ['legacy', 'revision-changed', 'unknown'])
def test_real_task_saved_prepare_binds_approval_quota_and_exact_service_bytes(task, authority, monkeypatch, refused):
    scenario, runtime, grants = task
    _grant(task, maximum=1)
    _create_route_bound_capsule(scenario.fabric, capsule_id='build-author',
        capsule_kind='sub_orchestrator', model_route_ref='model-route:worker')
    scenario.workloads = [dict(w, capsule_id='build-author') if w['workload_id'] == 'wa' else w
                          for w in scenario.workloads]
    create_from_user(scenario, runtime, 'Build a tested isolated candidate.')
    owner, digest = authority
    monkeypatch.setattr(scenario.fabric, 'self_build', owner)
    monkeypatch.setattr(scenario.fabric, 'implementation_graph', owner.implementation_graph)
    services = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    calls = []
    def prepare(proposal, **kwargs):
        calls.append((proposal, kwargs))
        return {'candidate_id':'prepared-fixture'}
    monkeypatch.setattr(owner, 'prepare', prepare)
    original = scenario.worker.reply
    def worker(document):
        if document['assignment']['workload_id'] != 'wa':
            return original(document)
        invocation = _invocation(scenario, document, {'action':'assess'})
        context = ApplicationServiceContext('proposal-service',
            ApplicationPrincipal.internal('capsule/build-author', ('self-build:manage',)),
            operation_id=invocation.operation_id, mediated_workload_id=invocation.workload_id,
            mediated_lease_id=invocation.lease_id, mediated_fencing_token=invocation.fencing_token)
        payload = proposal_arguments(authority, author='build-author')
        payload.pop('proposed_at_ns')
        if refused in {'legacy', 'unknown'}:
            saved = owner.assessment(digest)
            if refused == 'legacy':
                for field in ('source_revision', 'unknown_reason', 'requirements_verified', 'guidance'):
                    saved.pop(field)
            else:
                saved.update(observed_status='unknown', gap_present=False, source_revision=None,
                             unknown_reason='index_behind', guidance='Refresh before deciding.')
            old_digest = _hash(saved)
            owner.record_assessment(saved, assessment_sha256=old_digest)
            # Recreate the already saved artifact without applying current proposal admission.
            with monkeypatch.context() as historical:
                historical.setattr(owner, 'require_current_gap', owner.assessment)
                old = services.invoke('self_build.manage', context,
                    {'action': 'propose', **payload, 'gap_assessment_sha256': old_digest})
        else:
            old = services.invoke('self_build.manage', context, {'action': 'propose', **payload})
            publish_fixture_revision(owner.implementation_graph, 'new-fixture-revision')
        assert old.ok, old.as_dict()
        with pytest.raises(MediatedToolGrantRefused, match='Refresh the implementation index'):
            grants.authorize(_invocation(scenario, document, {
                'action': 'prepare_saved', 'proposal_ref': old.result['proposal_ref'], 'approval_id': 'old-approval',
            }))
        assert len(grants._records(scenario.fabric._chat_capsule('rocko'), 'requirements-user')) == 1

        assessed = services.invoke('self_build.manage', context, {
            'action': 'assess', 'assessment_id': 'reassessment', 'capability_id': 'harness.regression-fixture',
            'requirement_ids': ['fixture-works'],
        })
        assert assessed.ok and assessed.result['gap_present'] is True, assessed.as_dict()
        payload['gap_assessment_sha256'] = assessed.result['assessment_sha256']
        proposed = services.invoke('self_build.manage', context, {'action':'propose', **payload})
        assert proposed.ok, proposed.as_dict()
        proposal = json.loads(json.dumps(proposed.as_dict()['result']['proposal']))
        ref = proposed.result['proposal_ref']
        request = dict(action='prepare_saved', proposal_ref=ref, approval_id='saved-approval')
        validator = Draft202012Validator(harness_request_schemas()['self-build-request.schema.json'])
        validator.validate(request)
        assert not validator.is_valid({**request, 'proposal':proposal})
        for bad in ('0' * 64, 'invalid'):
            invalid = _invocation(scenario, document, {**request, 'proposal_ref':bad})
            with pytest.raises(MediatedToolInvalidArguments, match='Nothing was approved'):
                grants.authorize(invalid)
        assert len(grants._records(scenario.fabric._chat_capsule('rocko'), 'requirements-user')) == 1
        invocation = _invocation(scenario, document, request)
        invocation.tool_id = 'application.self_build.prepare_saved'
        invocation.arguments = {k:v for k,v in request.items() if k != 'action'}
        approval = grants.authorize(invocation)
        assert TaskBuildAuthorization(runtime).authorize(invocation, previous=approval) == approval
        prepared = services.invoke('self_build.manage', context, request)
        assert prepared.ok, prepared.as_dict()
        assert calls == [(proposal, dict(expected_request_sha256=ref, approval_id='saved-approval',
                                        approved_by='capsule/build-author'))]
        assert len(grants._records(scenario.fabric._chat_capsule('rocko'), 'requirements-user')) == 2
        # Another exact proposal still consumes a new candidate, even when code is identical.
        extra = owner.propose(**proposal_arguments((owner, payload['gap_assessment_sha256']),
                                                   author='build-author', timestamp=2),
            request_operation_id=context.operation_id, request_workload_id=context.mediated_workload_id)
        second = _invocation(scenario, document, {**request, 'proposal_ref':extra['proposal_ref']})
        with pytest.raises(MediatedToolPermissionDenied, match='candidate limit'):
            grants.authorize(second)
        with pytest.raises(MediatedToolPermissionDenied, match='unavailable proposal'):
            grants.authorize(invalid, previous=approval)
        # The public API cannot supply or replace the trusted workload or author.
        for bad_context in (replace(context, mediated_workload_id=None, mediated_lease_id=None,
                mediated_fencing_token=None), replace(context,
                principal=ApplicationPrincipal.internal('user', ('self-build:manage',)))):
            assert services.invoke('self_build.manage', bad_context, request).status == 403
        assert services.invoke('self_build.manage', context, {**request, 'proposal':proposal}).status == 400
        assert services.invoke('self_build.manage', context,
            {'action':'propose', **payload, 'proposer_capsule_id':'rocko'}).status == 403
        return original(document)
    failures = []
    def checked_worker(document):
        try:
            return worker(document)
        except Exception as error:
            # The production supervisor intentionally converts adapter failures
            # into workflow state. Preserve this fixture's original traceback.
            failures.append(error)
            raise
    scenario.worker.reply = checked_worker
    outcome = scenario.run()
    if failures:
        raise failures[0]
    assert outcome['status'] == 'accepted'
    assert len(calls) == 1
    _clear(scenario.broker)


def test_saved_prepare_tool_has_closed_input_and_existing_author_role_requirements(task):
    scenario, runtime, _ = task
    services = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/rocko'))
    saved = registry.resolve('application.self_build.prepare_saved', '1.0.0').definition
    legacy = registry.resolve('application.self_build.prepare', '1.0.0').definition
    assert saved.required_authorities == legacy.required_authorities
    assert saved.required_skill_ids == legacy.required_skill_ids
    assert saved.approval_required and saved.effect == 'external_effect'
    assert len(json.dumps(saved.as_dict()['argument_schema'])) < len(json.dumps(legacy.as_dict()['argument_schema'])) / 4
    saved.validate_arguments({'proposal_ref':'a' * 64, 'approval_id':'prepare-one'})
    for extra in ('proposal', 'proposer_capsule_id', 'workload_id'):
        with pytest.raises(ValueError):
            saved.validate_arguments({'proposal_ref':'a' * 64, 'approval_id':'prepare-one', extra:'injected'})
    _clear(scenario.broker)
