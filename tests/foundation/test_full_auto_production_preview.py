"""The observed mixed-tool preview pause must not widen older task grants."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from .test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('version', [22, 23])
@pytest.mark.parametrize('action', ['preview', 'status', 'list'])
def test_production_preview_is_new_policy_only_bounded_and_revocable(task, monkeypatch, version, action):  # noqa: F811
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, action=action, tool='application.vme.production')
            approved = authority.authorize(call)
            if version == 22:
                assert approved is None
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            else:
                assert approved is not None
                assert authority.authorize(call, previous=approved) == approved
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
                    authority.authorize(invocation(scenario, document, action=action,
                        tool='application.vme.production', nonce='another-preview'))
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(call, previous=approved)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_guided_production_preview_still_requires_exact_approval(task):  # noqa: F811
    scenario, runtime, authority = task
    authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
        options={'mode': 'approval_guided', 'max_effects': 0})
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            assert authority.authorize(invocation(scenario, document, action='preview',
                tool='application.vme.production')) is None
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_new_allowlist_adds_only_existing_production_reads():
    from agent_rocko.task_execution_authorization import _ACTIONS_V22, _ACTIONS_V23
    for tool, actions in _ACTIONS_V22.items():
        assert _ACTIONS_V23[tool] == actions | (
            frozenset({'preview', 'status', 'list'}) if tool == 'application.vme.production' else frozenset())
    assert set(_ACTIONS_V23) == set(_ACTIONS_V22)
    assert 'forget' not in _ACTIONS_V23['application.vme.production']
