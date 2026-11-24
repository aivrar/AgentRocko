"""B2: a call the task grant itself refuses (MediatedToolGrantRefused) ends with a saved refusal the model reads, not
the whole turn. Nothing is approved, prepared or run. Any other permission failure (identity, lineage, records) still
ends the turn, and a workspace attempt limit keeps its own typed error for the host stages."""
import json
from dataclasses import replace

import pytest

from agent_rocko.mediated_tool_contracts import (MediatedToolActionLimitReached, MediatedToolApproval,
                                                 MediatedToolExecutionError, MediatedToolGrantRefused,
                                                 MediatedToolPermissionDenied)
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.task_workspace_authorization import WorkspaceTaskAttemptLimitReached
from .test_full_auto_refusals import WRITE
from .test_mediated_tool_execution import _environment
from .test_start_change import _chat_binding, _registry

TOOL = 'application.workspaces.manage'


class _Refusing:
    """Refuses on the first check, or (second=True) approves first and refuses the saved approval's recheck."""

    def __init__(self, error, *, second=False, now_ns=None):
        self.error, self.second, self.now_ns, self.asked = error, second, now_ns, []

    def authorize(self, invocation, *, previous=None):
        self.asked.append(previous is not None)
        if self.second and previous is None:
            return MediatedToolApproval('task-approval-1', invocation.invocation_sha256, 'user', self.now_ns,
                                        self.now_ns + 10**12, task_grant={'stream_id': 'session-1',
                                        'event_id': 'grant-1', 'event_hash': 'a' * 64})
        raise self.error

    def full_auto_refusal(self, invocation):
        raise AssertionError('a refusal is not turned into a card')


def _run(tmp_path, authority):
    calls = []
    environment = replace(_environment(tmp_path), binding=_chat_binding())
    registry = _registry(calls)
    executor = MediatedToolExecutor(registry, environment.graph, environment.broker, workspace_root=environment.root,
                                    task_approval_authority=authority)
    if authority.now_ns is None:
        authority.now_ns = environment.now_ns
    call = environment.invocation('write-1', tool_id=TOOL, tool_version=registry._entries[TOOL].definition.version,
                                  arguments=WRITE)
    return executor, environment, call, calls


@pytest.mark.parametrize('error,code,words', [
    (MediatedToolGrantRefused('Execution grant expired'), 'invalid_arguments', 'Execution grant expired'),
    (MediatedToolGrantRefused('Execution grant revoked'), 'invalid_arguments', 'Execution grant revoked'),
    (MediatedToolGrantRefused('Action is outside this execution policy'), 'invalid_arguments', 'outside this execution'),
    # task_new_projects.py and task_build_authorization.py raise these at their grant-decision sites (round 3).
    (MediatedToolGrantRefused('Project task expired'), 'invalid_arguments', 'Project task expired'),
    (MediatedToolGrantRefused('candidate is outside this task grant'), 'invalid_arguments', 'outside this task grant'),
    (MediatedToolActionLimitReached('Automatic action limit reached. This call was not approved or run.'),
     'action_limit_reached', 'Automatic action limit reached'),
])
@pytest.mark.parametrize('second', [False, True])
def test_a_refused_task_permission_is_a_saved_refusal_not_a_failed_turn(tmp_path, error, code, words, second):
    authority = _Refusing(error, second=second)
    executor, environment, call, calls = _run(tmp_path, authority)
    with pytest.raises(MediatedToolExecutionError) as refused:
        executor.execute(call, environment.binding)
    receipt = refused.value.receipt
    assert receipt is not None and not receipt.replayed
    assert (receipt.decision, receipt.status, receipt.error_code) == ('deny', 'failed', code)
    assert receipt.approval_id is None and receipt.prepared_event_hash is None
    assert words in json.dumps(refused.value.failure_detail)
    assert calls == []  # The service never ran.
    types = [event.event_type for event in executor.events_for_invocation(call.invocation_id)]
    assert 'mediated_tool.prepared' not in types and 'mediated_tool.approved' not in types
    assert types[-1] == 'mediated_tool.failed'
    assert authority.asked == ([False, True] if second else [False])
    # The same call again answers from its saved refusal; the authority is not asked again.
    with pytest.raises(MediatedToolExecutionError) as again:
        executor.execute(call, environment.binding)
    assert again.value.receipt.replayed and again.value.receipt.error_code == code
    assert authority.asked == ([False, True] if second else [False]) and calls == []


def test_a_workspace_attempt_limit_still_raises_its_own_error(tmp_path):
    authority = _Refusing(WorkspaceTaskAttemptLimitReached('write'))
    executor, environment, call, calls = _run(tmp_path, authority)
    with pytest.raises(WorkspaceTaskAttemptLimitReached):
        executor.execute(call, environment.binding)
    assert calls == []
    assert 'mediated_tool.failed' not in [e.event_type for e in executor.events_for_invocation(call.invocation_id)]


@pytest.mark.parametrize('message', ['Execution origin differs from canonical user input',
                                     'New project workload changed', 'candidate requires an independent reviewer'])
@pytest.mark.parametrize('second', [False, True])
def test_an_integrity_failure_in_authorize_still_ends_the_turn(tmp_path, second, message):
    authority = _Refusing(MediatedToolPermissionDenied(message), second=second)
    executor, environment, call, calls = _run(tmp_path, authority)
    with pytest.raises(MediatedToolPermissionDenied, match=message) as raised:
        executor.execute(call, environment.binding)
    assert not isinstance(raised.value, (MediatedToolGrantRefused, MediatedToolExecutionError))
    assert calls == []
    types = [e.event_type for e in executor.events_for_invocation(call.invocation_id)]
    assert 'mediated_tool.failed' not in types and 'mediated_tool.prepared' not in types
