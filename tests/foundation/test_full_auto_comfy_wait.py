"""A harmless progress wait must remain bounded by the exact new user grant."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.task_execution_authorization import _context_text
from .test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('tool,action', [('application.comfy.workflows', 'wait'),
    ('application.comfy.manage', 'instances'), ('application.comfy.manage', 'supervisor_status')])
@pytest.mark.parametrize('version', [19, 20, 21])
def test_wait_is_new_policy_only_and_exact_replay_never_spends_twice(task, monkeypatch, version, tool, action):  # noqa: F811
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    grant(task, maximum=1)
    capsule = scenario.fabric._chat_capsule('rocko')
    assert authority.context_suffix(capsule, 'requirements-user') == _context_text(1, 19)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            current = invocation(scenario, document, action=action, tool=tool)
            approval = authority.authorize(current)
            if version == 19:
                assert approval is None
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            else:
                assert approval is not None
                assert authority.authorize(current, previous=approval) == approval
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
                    authority.authorize(invocation(scenario, document, action=action, tool=tool, nonce='new-wait'))
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(current, previous=approval)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_guided_wait_still_requires_approval(task):  # noqa: F811
    scenario, runtime, authority = task
    authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
        options={'mode': 'approval_guided', 'max_effects': 0})
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            assert authority.authorize(invocation(scenario, document, action='wait')) is None
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)
