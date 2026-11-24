"""Recovery stays owner-scoped, finite and prospective under Full auto."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from .test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('version', [23, 24, 25])
@pytest.mark.parametrize('tool,action', [('application.tts.manage', 'transcription_status'),
    ('application.tts.transcribe', 'recover_result')])
def test_original_asr_recovery_uses_exact_new_grant_and_finite_revocable_cap(task, monkeypatch, version, tool, action):  # noqa: F811
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, action=action, tool=tool)
            approved = authority.authorize(call)
            if version == 23:
                assert approved is None
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            else:
                assert approved is not None and authority.authorize(call, previous=approved) == approved
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
                    authority.authorize(invocation(scenario, document, action=action, tool=tool, nonce='extra'))
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(call, previous=approved)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


@pytest.mark.parametrize('tool,action', [('application.tts.manage', 'transcription_status'),
    ('application.tts.transcribe', 'recover_result')])
def test_guided_mode_does_not_acquire_automatic_recovery_permission(task, tool, action):  # noqa: F811
    scenario, runtime, authority = task
    authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
        options={'mode': 'approval_guided', 'max_effects': 0})
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            assert authority.authorize(invocation(scenario, document, action=action, tool=tool)) is None
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)
