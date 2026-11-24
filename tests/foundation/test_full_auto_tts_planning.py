"""A static Speech plan uses only prospective finite automatic permissions."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from .test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('version,action,allowed', [(56, 'dry_run', False), (57, 'dry_run', True),
    (57, 'history', False), (58, 'dry_run', True), (58, 'history', True)])
def test_speech_planning_grant_is_prospective_bounded_and_revocable(task, monkeypatch, version, action, allowed):  # noqa: F811
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, action=action, tool='application.tts.synthesize')
            approval = authority.authorize(call)
            if not allowed:
                assert approval is None
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            else:
                assert approval is not None
                assert authority.authorize(call, previous=approval) == approval
                with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
                    authority.authorize(invocation(scenario, document, action=action,
                        tool='application.tts.synthesize', nonce='another-plan'))
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(call, previous=approval)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_new_policy_adds_only_the_existing_static_speech_plan():
    from agent_rocko.task_execution_authorization import _ACTIONS_V56, _ACTIONS_V57
    assert set(_ACTIONS_V57) == set(_ACTIONS_V56)
    for tool, actions in _ACTIONS_V56.items():
        assert _ACTIONS_V57[tool] == actions | (frozenset({'dry_run'})
            if tool == 'application.tts.synthesize' else frozenset())


def test_v58_adds_only_the_existing_history_read():
    from agent_rocko.task_execution_authorization import _ACTIONS_V57, _ACTIONS_V58
    assert set(_ACTIONS_V58) == set(_ACTIONS_V57)
    for tool, actions in _ACTIONS_V57.items():
        assert _ACTIONS_V58[tool] == actions | (frozenset({'history'})
            if tool == 'application.tts.synthesize' else frozenset())
