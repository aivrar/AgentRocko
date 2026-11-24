"""A harmless mixed timeline preview retains finite, prospective approval."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from .test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('version', [49, 50])
def test_preview_is_prospective_exact_bounded_and_revocable(task, monkeypatch, version):  # noqa: F811
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, action='preview', tool='application.vme.timeline')
            approval = authority.authorize(call)
            if version == 49:
                assert approval is None
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            else:
                assert approval is not None and authority.authorize(call, previous=approval) == approval
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
                    authority.authorize(invocation(scenario, document, action='preview',
                        tool='application.vme.timeline', nonce='second-preview'))
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(call, previous=approval)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_only_the_existing_pure_preview_is_added():
    from agent_rocko.task_execution_authorization import _ACTIONS_V42, _ACTIONS_V50
    from agent_rocko.mediated_application_services import _VME_TIMELINE_READ_ACTIONS
    assert 'preview' in _VME_TIMELINE_READ_ACTIONS
    assert set(_ACTIONS_V42) == set(_ACTIONS_V50)
    for tool, actions in _ACTIONS_V42.items():
        assert _ACTIONS_V50[tool] == actions | (
            frozenset({'preview'}) if tool == 'application.vme.timeline' else frozenset())


def test_guided_mode_still_requires_exact_approval(task):  # noqa: F811
    scenario, runtime, authority = task
    authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
        options={'mode': 'approval_guided', 'max_effects': 0})
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            assert authority.authorize(invocation(scenario, document, action='preview',
                tool='application.vme.timeline')) is None
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)
