"""Only new bounded Full auto grants cover the existing beat observations."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from tests.foundation.test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from tests.foundation.test_workflow_task_requirements import create_from_user
from tests.foundation.test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('mode', ['current', 'legacy30', 'guided'])
@pytest.mark.parametrize('action', ['capabilities', 'dry_run', 'events', 'manual_preview', 'operation'])
def test_beat_reads_remain_scoped_replayable_bounded_and_revocable(task, monkeypatch, mode, action):  # noqa: F811
    scenario, runtime, authority = task
    if mode == 'legacy30':
        monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', 30)
    if mode == 'guided':
        authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
            options={'mode':'approval_guided', 'max_effects':0})
    else:
        grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, action=action, tool='application.vme.beats')
            approval = authority.authorize(call)
            if mode != 'current':
                assert approval is None
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            else:
                assert approval is not None
                assert authority.authorize(call, previous=approval) == approval
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                # A status read never grants authority to unload a shared worker.
                assert authority.authorize(invocation(scenario, document,
                    action='whisper_unload', tool='application.tts.manage')) is None
                with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
                    authority.authorize(invocation(scenario, document, action=action,
                        tool='application.vme.beats', nonce='another-read'))
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(call, previous=approval)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)
