"""New Full auto setup actions keep old grants and destructive effects fenced."""
import pytest

from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_task_build_authorization import _invocation
from .test_task_execution_authorization import PROMPT, grant
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.fixture
def task(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    return scenario, runtime, TaskExecutionAuthorization(runtime)


@pytest.mark.parametrize('version, expected', [(41, False), (42, True)])
def test_model_setup_is_new_grant_only_and_never_includes_unload_or_download(task, monkeypatch, version, expected):
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    grant(task, maximum=8)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply
    verified = []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            for tool, payload in [
                ('application.models.hub.read', {'action': 'inventory', 'limit': 200}),
                ('application.models.hub.read', {}),
                ('application.models.fleet.effects', {'action': 'lmstudio.inventory'}),
                ('application.models.fleet.effects', {'action': 'lmstudio.load', 'confirmed': True}),
            ]:
                invocation = _invocation(scenario, document, payload)
                invocation.tool_id = tool
                assert (authority.authorize(invocation) is not None) is expected
            for tool, action in [
                ('application.models.hub.manage', 'download'),
                ('application.models.hub.read', 'credential_save'),
                ('application.models.fleet.effects', 'lmstudio.unload'),
                ('application.models.fleet.effects', 'lmstudio.recover'),
                ('application.models.fleet.effects', 'lmstudio.release_interrupted'),
            ]:
                invocation = _invocation(scenario, document, {'action': action})
                invocation.tool_id = tool
                assert authority.authorize(invocation) is None
            verified.append(True)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert verified == [True]
    _clear(scenario.broker)
