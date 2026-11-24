"""Source207: in Full auto, a project-copy write from outside the project's workers is refused with its reason, not
turned into a card. Every other call the grant does not cover keeps the person's card."""
import json
from dataclasses import replace

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolExecutionError
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.task_workspace_authorization import TaskApprovalRouter
from .test_mediated_tool_execution import _environment
from .test_start_change import _chat_binding, _registry
from .test_task_execution_authorization import task, grant, invocation, PROMPT, USER  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear

WRITE = {'payload': {'action': 'experiment_file_write', 'experiment_id': 'new-project-' + 'b' * 40,
                     'path': 'report.md', 'content': '# Report\n', 'expected_sha256': None}}


@pytest.mark.parametrize('full_auto,action,refused', [
    (True, 'experiment_file_write', True),
    (True, 'experiment_file_replace', True),
    (True, 'experiment_run', True),
    (True, 'write_back', False),      # Always the person's approval of the exact call.
    (True, 'folder_allow', False),    # Always the person's click in chat.
    (True, 'promotion_prepare', False),
    (False, 'experiment_file_write', False),  # Ask mode: the card is the person's choice, as before.
    ('revoked', 'experiment_file_write', False),  # A revoked grant refuses nothing on its behalf.
])
def test_full_auto_refuses_a_project_write_from_outside_its_workers_and_keeps_other_cards(
        task, full_auto, action, refused):  # noqa: F811
    scenario, runtime, authority = task
    if full_auto:
        grant(task)
    if full_auto == 'revoked':
        authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
    create_from_user(scenario, runtime, PROMPT)
    original, seen = scenario.worker.reply, []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, action, 'application.workspaces.manage')
            call.arguments = {'payload_json': json.dumps({'action': action, 'path': 'report.md'})}
            seen.append((authority.authorize(call), authority.full_auto_refusal(call)))
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    [(approval, reason)] = seen
    assert approval is None  # The grant still never covers it.
    if refused:
        assert 'written and tested only by a worker under the project' in reason and 'writer stage' in reason
        assert reason.next_step == {'tool_id': 'application.orchestrators.start_change', 'action': 'start_change',
                                    'covered': True}  # Source243: the covered way forward, as data.
    else:
        assert reason is None
    _clear(scenario.broker)


class _Authority:
    def __init__(self, reason):
        self.reason, self.asked = reason, []

    def authorize(self, invocation, *, previous=None):
        return None

    def full_auto_refusal(self, invocation):
        self.asked.append(invocation.tool_id)
        return self.reason


def _with_step(text):
    from agent_rocko.task_execution_authorization import _refusal
    return _refusal(text, {'tool_id': 'application.orchestrators.start_change', 'action': 'start_change',
                           'covered': True})


@pytest.mark.parametrize('reason', ['Files in a project copy are written by a worker. Add a writer stage.', None,
                                    _with_step('Files in a project copy are written by a worker. Use start_change.')])
def test_a_refused_call_ends_with_its_reason_and_no_card(tmp_path, reason):
    calls = []
    environment = replace(_environment(tmp_path), binding=_chat_binding())
    registry = _registry(calls)
    authority = _Authority(reason)
    executor = MediatedToolExecutor(registry, environment.graph, environment.broker, workspace_root=environment.root,
                                    task_approval_authority=authority)
    tool = 'application.workspaces.manage'
    call = environment.invocation('write-1', tool_id=tool, tool_version=registry._entries[tool].definition.version,
                                  arguments=WRITE)
    if reason is None:
        with pytest.raises(MediatedToolApprovalRequired):  # Nothing to refuse with: the card, as before.
            executor.execute(call, environment.binding)
    else:
        with pytest.raises(MediatedToolExecutionError) as refused:
            executor.execute(call, environment.binding)
        assert reason in json.dumps(refused.value.failure_detail)
        named = json.loads(refused.value.failure_detail).get('next_step')  # Source243: typed into the saved detail.
        assert named == getattr(reason, 'next_step', None)
    assert authority.asked == [tool] and calls == []  # The service never ran.


def test_the_router_asks_only_the_execution_authority():
    execution = _Authority('a reason')
    router = TaskApprovalRouter(None, None, execution)
    call = type('Call', (), {'tool_id': 'application.workspaces.manage'})()
    assert router.full_auto_refusal(call) == 'a reason'
    for tool in ('application.workspaces.write_file', 'application.self_build.manage.effects'):
        call.tool_id = tool  # Workspace and build tools keep their own authorities' answers.
        assert router.full_auto_refusal(call) is None
    assert execution.asked == ['application.workspaces.manage']
