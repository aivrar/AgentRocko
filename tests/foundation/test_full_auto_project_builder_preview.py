"""A live mixed-project preview must preserve finite and legacy permissions."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from tests.foundation.test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from tests.foundation.test_workflow_task_requirements import create_from_user
from tests.foundation.test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('legacy', [True, False], ids=['legacy', 'current'])
def test_preview_replay_limit_and_revocation(task, monkeypatch, legacy):  # noqa: F811
    scenario, runtime, authority = task
    if legacy:
        monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', 27)
    grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, action='production_preview', tool='application.vme.projects')
            approval = authority.authorize(call)
            if legacy:
                assert approval is None
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            else:
                assert approval is not None
                assert authority.authorize(call, previous=approval) == approval
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
                    authority.authorize(invocation(scenario, document, action='production_preview',
                        tool='application.vme.projects', nonce='another-preview'))
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(call, previous=approval)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_only_existing_project_preview_added():
    from agent_rocko.task_execution_authorization import _ACTIONS_V26, _ACTIONS_V28
    from agent_rocko.mediated_application_services import _VME_PROJECT_READ_ACTIONS
    assert 'production_preview' in _VME_PROJECT_READ_ACTIONS
    assert set(_ACTIONS_V28) == set(_ACTIONS_V26)
    for tool, actions in _ACTIONS_V26.items():
        assert _ACTIONS_V28[tool] == actions | (
            frozenset({'production_preview'}) if tool == 'application.vme.projects' else frozenset())


def test_guided_preview_still_asks(task):  # noqa: F811
    scenario, runtime, authority = task
    authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
        options={'mode':'approval_guided','max_effects':0})
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            assert authority.authorize(invocation(scenario, document, action='production_preview',
                tool='application.vme.projects')) is None
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)
