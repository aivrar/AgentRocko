"""fullread1 (the user, 2026-11-05: in Full auto a read can never be a stop): through the real authorize, a Full auto
grant runs a mixed tool's own read without UNLOCK; folder_allow stays the person's; a policy 81 grant keeps its card."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from .test_full_auto_stop_switches import AT, WORKSPACE, _in_worker
from .test_task_execution_authorization import task, grant, invocation  # noqa: F401

COMFY = 'application.comfy.manage'


@pytest.mark.parametrize('tool,action', [(COMFY, 'start_options'), ('application.tts.manage', 'status'),
                                         ('application.omni.manage', 'worker_status'),
                                         ('application.comfy.workflows', 'catalog_search')])
def test_a_full_auto_grant_runs_a_tools_own_read_without_unlock(task, monkeypatch, tool, action):
    monkeypatch.setattr(AT, frozenset())  # No switch at all: the default.
    grant(task, maximum=2)

    def check(scenario, document, authority):
        call = invocation(scenario, document, action, tool)
        approval = authority.authorize(call)
        assert approval is not None
        assert TaskExecutionAuthorization(task[1]).authorize(call, previous=approval) == approval
        assert authority.authorize(invocation(scenario, document, 'folder_allow', WORKSPACE)) is None
        assert authority.authorize(invocation(scenario, document, 'stop', COMFY)) is None  # A stop stays a stop.
    _in_worker(task, check)


def test_a_read_shares_the_action_limit(task, monkeypatch):
    monkeypatch.setattr(AT, frozenset())
    grant(task, maximum=1)

    def check(scenario, document, authority):
        assert authority.authorize(invocation(scenario, document, 'start_options', COMFY)) is not None
        with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
            authority.authorize(invocation(scenario, document, 'start_options', COMFY, nonce='again'))
    _in_worker(task, check)


def test_a_policy_81_grant_still_stops_at_a_read_its_table_never_had(task, monkeypatch):
    monkeypatch.setattr(AT, frozenset())
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', 81)
    grant(task, maximum=2)
    monkeypatch.undo()
    monkeypatch.setattr(AT, frozenset())
    scenario, _, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    assert authority._records(capsule, 'requirements-user')[0].payload['policy_version'] == 81

    def check(scenario, document, authority):
        assert authority.authorize(invocation(scenario, document, 'start_options', COMFY)) is None
        assert authority.authorize(invocation(scenario, document, 'instances', COMFY)) is not None  # 81's own read.
    _in_worker(task, check)
