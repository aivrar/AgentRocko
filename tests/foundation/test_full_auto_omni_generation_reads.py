"""Existing Omni generation reads must not pause new bounded Full auto tasks."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from .test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('legacy', [False, True])
@pytest.mark.parametrize('action', ['schema', 'status', 'dry_run'])
def test_omni_generation_reads_are_prospective_exact_bounded_and_revocable(task, monkeypatch, legacy, action):  # noqa: F811
    scenario, runtime, authority = task
    if legacy:
        monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', 25)
    grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, action=action, tool='application.omni.generate')
            approval = authority.authorize(call)
            if legacy:
                assert approval is None
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            else:
                assert approval is not None
                assert authority.authorize(call, previous=approval) == approval
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
                    authority.authorize(invocation(scenario, document, action=action,
                        tool='application.omni.generate', nonce='second-read'))
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(call, previous=approval)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_new_generation_allowlist_adds_only_its_existing_pure_reads():
    from agent_rocko.task_execution_authorization import _ACTIONS_V24, _ACTIONS_V26
    from agent_rocko.mediated_application_services import _OMNI_GENERATE_READ_ACTIONS
    for tool, actions in _ACTIONS_V24.items():
        assert _ACTIONS_V26[tool] == actions | (
            _OMNI_GENERATE_READ_ACTIONS if tool == 'application.omni.generate' else frozenset())
    assert set(_ACTIONS_V26) == set(_ACTIONS_V24)
