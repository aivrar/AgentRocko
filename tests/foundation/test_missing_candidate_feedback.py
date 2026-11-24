"""Missing references are recoverable input; corrupted evidence never gains that classification."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolInvalidArguments, MediatedToolPermissionDenied
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.production_self_build import ProductionSelfBuildAuthority
from agent_rocko.self_build_workspace import SelfBuildCandidateNotFound, SelfBuildInvalidCandidateId
from agent_rocko.task_build_authorization import TaskBuildAuthorization
from .test_mediated_context_rollover import _request
from .test_mediated_tool_execution import _turn_runner, _ScriptedProvider
from .test_task_input_rejection import setup
from .test_task_build_authorization import _grant, _invocation
from .test_orchestration_workflow import _Scenario
from .test_workflow_task_requirements import create_from_user
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_orchestration_workflow_runtime import _clear


MISSING = 'sha256:0478f8e2c6bc0f83dff244da0c9728ccad904e5b2d08fb4257bf9695a73b2343'


@pytest.fixture
def task(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    return scenario, runtime, TaskBuildAuthorization(runtime)


def journal_owner(tmp_path):
    owner = object.__new__(ProductionSelfBuildAuthority)
    owner.journal_root = tmp_path
    return owner


def test_only_absent_journal_is_classified_as_candidate_not_found(tmp_path):
    owner = journal_owner(tmp_path)
    with pytest.raises(SelfBuildCandidateNotFound):
        owner.candidate(MISSING)
    path = owner._journal_path(MISSING)
    path.write_text(json.dumps({'candidate_id':MISSING, 'journal_sha256':'f' * 64}))
    with pytest.raises(ValueError, match='integrity'):
        owner.candidate(MISSING)
    with pytest.raises(SelfBuildInvalidCandidateId, match='identifier'):
        owner.candidate('invalid candidate identifier')


def test_non_file_journal_is_not_reclassified_as_missing(tmp_path):
    owner = journal_owner(tmp_path)
    owner._journal_path(MISSING).mkdir()
    with pytest.raises(KeyError) as caught:
        owner.candidate(MISSING)
    assert not isinstance(caught.value, SelfBuildCandidateNotFound)


@pytest.mark.parametrize('action', ['qualify', 'review'])
def test_real_task_grant_does_not_authorize_unknown_candidate(task, monkeypatch, action):
    scenario, runtime, authority = task
    _grant(task)
    _create_route_bound_capsule(scenario.fabric, capsule_id='build-author',
        capsule_kind='sub_orchestrator', model_route_ref='model-route:worker')
    scenario.workloads = [dict(w, capsule_id='build-author') if w['workload_id'] == 'wa' else w
                          for w in scenario.workloads]
    create_from_user(scenario, runtime, 'Build a tested isolated candidate.')
    original = scenario.worker.reply
    checked = []
    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            previous = authority.authorize(_invocation(scenario, document, {'action':'assess'}))
            for candidate in (MISSING, 'invalid candidate identifier'):
                invocation = _invocation(scenario, document, {'action':action, 'candidate_id':candidate})
                with pytest.raises(MediatedToolInvalidArguments, match='prepared candidate'):
                    authority.authorize(invocation)
                with pytest.raises(MediatedToolPermissionDenied, match='unavailable candidate'):
                    authority.authorize(invocation, previous=previous)
            preparation = _invocation(scenario, document, {'action':'prepare',
                'proposal':{'proposer_capsule_id':'build-author', 'arguments':{'changes':[]}},
                'expected_request_sha256':'f' * 64})
            with pytest.raises(MediatedToolInvalidArguments, match='matching request_sha256'):
                authority.authorize(preparation)
            with pytest.raises(MediatedToolPermissionDenied, match='exact proposal'):
                authority.authorize(preparation, previous=previous)
            def corrupt(_candidate):
                raise KeyError('request_sha256')
            with monkeypatch.context() as context:
                context.setattr(scenario.fabric.self_build, 'candidate', corrupt)
                with pytest.raises(KeyError, match='request_sha256'):
                    authority.authorize(invocation)
            assert len(authority._records(scenario.fabric._chat_capsule('rocko'), 'requirements-user')) == 1
            checked.append(action)
        return original(document)
    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert checked == [action]
    _clear(scenario.broker)


@pytest.mark.parametrize('candidate', [MISSING, 'invalid candidate identifier'])
def test_model_gets_missing_candidate_feedback_and_terminal_replay_never_reauthorizes(tmp_path, candidate):
    env, registry, _, calls = setup(tmp_path)
    authority = object.__new__(TaskBuildAuthorization)
    owner = journal_owner(tmp_path / 'journals')
    capsule = SimpleNamespace(capsule_id='capsule-tool-worker', capsule_kind='sub_orchestrator')
    grant = SimpleNamespace(stream_id='session/test', event_id='grant', event_hash='a' * 64)
    decisions = []
    def owned_task(invocation):
        decisions.append(invocation.invocation_id)
        return capsule, 'owned-request', grant, capsule.capsule_id
    authority._task = owned_task
    authority.fabric = SimpleNamespace(self_build=owner, _retained_capsule=lambda _:capsule)
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('missing-candidate', 'application_self_build_qualify', {'candidate_id':candidate}),)),
        ('', (ModelToolCall('inspect', 'repository_file_hash', {'path':'sample.txt'}),)),
        ('Qualification rejected; preparation must precede qualification.', ()),
    ])
    provider.context_tokens = 16384
    runner, executor = _turn_runner(env, provider, registry)
    executor.task_approval_authority = authority
    request = _request('missing-candidate-feedback')
    result = runner.run(request)
    assert [receipt.status for receipt in result.tool_receipts] == ['failed', 'succeeded']
    receipt = result.tool_receipts[0]
    assert receipt.error_code == 'invalid_arguments' and receipt.decision == 'deny'
    assert receipt.approval_id is None and receipt.prepared_event_hash is None
    feedback = json.loads(next(m.content for m in provider.requests[1].messages if m.role == 'tool'))
    assert 'application.self_build.prepare' in feedback['failure']
    assert 'hashes are not candidate IDs' in feedback['failure']
    assert runner.run(request).replayed and len(provider.requests) == 3
    assert len(decisions) == 1 and calls == []
