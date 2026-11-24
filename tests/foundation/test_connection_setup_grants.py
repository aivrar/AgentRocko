"""Real task lineage, finite reservations and historical permission isolation."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolActionLimitReached, MediatedToolPermissionDenied
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from .test_task_build_authorization import _invocation
from .test_task_execution_authorization import USER, PROMPT, grant
from .test_orchestration_workflow import _Scenario
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.fixture
def task(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    return scenario, runtime, TaskExecutionAuthorization(runtime)


def snapshot():
    return {'credentials': [{'credential_ref': 'groq:chat', 'provider': 'groq',
        'base_url': 'https://api.groq.com/openai/v1', 'configured': True}],
        'routes': {'revision': 0, 'routes': []},
        'harness': {'revision': 0, 'settings': {'schema_version': 1,
            'provider_limits': {}, 'cli': {}, 'background_slots': None}}}


def check(scenario, document, number=0):
    current = _invocation(scenario, document, {'action': 'endpoints.check',
        'provider_id': 'groq', 'credential_ref': 'groq:chat',
        'endpoint': 'https://api.groq.com/openai/v1', 'privacy': 'remote_allowed',
        'model_ids': [f'advertised-model-{number}']})
    current.tool_id = 'application.models.fleet.effects'
    return current


def test_four_checks_share_the_request_budget_and_exact_replay_is_free(task):
    scenario, runtime, authority = task
    scenario.fabric.connection_setup_snapshot = snapshot
    grant(task, maximum=10)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply
    verified = []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            for number in range(4):
                current = check(scenario, document, number)
                approval = authority.authorize(current)
                assert approval is not None
                assert authority.authorize(current, previous=approval) == approval
            with pytest.raises(MediatedToolActionLimitReached, match='Connection check limit'):
                authority.authorize(check(scenario, document, 4))
            assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 4
            authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
            with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                authority.authorize(current, previous=approval)
            verified.append(True)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert verified == [True]
    _clear(scenario.broker)


@pytest.mark.parametrize('version, reader', [(39, snapshot), (40, None), (40, lambda: {})])
def test_historical_or_unavailable_setup_authority_keeps_exact_approval(task, monkeypatch, version, reader):
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    scenario.fabric.connection_setup_snapshot = reader
    grant(task)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply
    verified = []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            assert authority.authorize(check(scenario, document)) is None
            assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            verified.append(True)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert verified == [True]
    _clear(scenario.broker)


@pytest.mark.parametrize('version, expected', [(40, False), (41, True)])
def test_optional_remote_privacy_matches_handler_only_on_new_grants(task, monkeypatch, version, expected):
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    scenario.fabric.connection_setup_snapshot = snapshot
    grant(task)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply
    verified = []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            invocation = _invocation(scenario, document, {'action': 'endpoints.models',
                'provider_id': 'groq', 'credential_ref': 'groq:chat',
                'endpoint': 'https://api.groq.com/openai/v1'})
            invocation.tool_id = 'application.models.fleet.effects'
            assert (authority.authorize(invocation) is not None) is expected
            verified.append(True)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert verified == [True]
    _clear(scenario.broker)



@pytest.mark.parametrize('version, expected', [(43, False), (44, True)])
def test_worker_context_growth_is_versioned_and_uses_shared_cap(task, monkeypatch, version, expected):
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    from .test_task_connection_setup import route
    value = snapshot()
    value['routes']['routes'] = [{**route(), 'context_tokens': 8192}]
    value['primary_route_refs'] = []
    scenario.fabric.connection_setup_snapshot = lambda: value
    grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply
    verified = []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            invocation = _invocation(scenario, document, {'action': 'endpoints.update',
                'route': route(), 'expected_revision': 0})
            invocation.tool_id = 'application.models.fleet.effects'
            approval = authority.authorize(invocation)
            assert (approval is not None) is expected
            assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == int(expected)
            if expected:
                assert authority.authorize(invocation, previous=approval) == approval
                with pytest.raises(MediatedToolPermissionDenied, match='Automatic action limit'):
                    authority.authorize(check(scenario, document))
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(invocation, previous=approval)
            verified.append(True)
        return original(document)

    scenario.worker.reply = worker
    outcome = scenario.run()
    assert outcome['status'] == 'accepted', outcome
    assert verified == [True]
    _clear(scenario.broker)
