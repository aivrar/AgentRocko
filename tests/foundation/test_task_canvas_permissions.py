"""Finite task approval and real project/Canvas bounds for chat delivery."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.canvas_authority import CanvasAuthority
from agent_rocko.canvas_preview import CanvasPreviewRuntime
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.task_canvas_permissions import permits
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_chat_new_project import project_fixture, create, _followup_origin
from .test_task_execution_authorization import grant, invocation, USER, PROMPT
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear
from .test_workflow_task_requirements import create_from_user


def test_real_new_project_paths_and_canvas_permission_not_blanket_publication(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    created = create(fixture)
    fabric = fixture[0]
    canvas = CanvasAuthority(tmp_path / 'canvas.sqlite3', artifact_store=fabric.workspace_experiments.artifact_store)
    canvas.create(owner_capsule_id='rocko', session_id='session', name='App',
        principal_id='capsule/rocko', command_id='create', canvas_id='app')
    fabric.canvas_preview_runtime = CanvasPreviewRuntime(canvas, None)
    context = ApplicationServiceContext('attach', ApplicationPrincipal.internal('capsule/rocko', ('tool:invoke',)))
    assert permits(fabric, context, {'action': 'create_current'}, fixture[-1])
    other = replace(context, principal=ApplicationPrincipal.internal('capsule/branch', ('tool:invoke',)))
    assert not permits(fabric, other, {'action': 'create_current'}, fixture[-1])
    experiment = created['conversation']['workspace']['experiment_id']
    payload = dict(action='preview.publish', canvas_id='app', experiment_id=experiment,
        entrypoint='index.html', files=[{'path': 'index.html', 'sha256': 'a' * 64}])
    assert permits(fabric, context, payload, fixture[-1])
    # A project an agent made can show a page nobody listed. A preview stays on this machine (`canvas_preview.py:40-43`, `:286`).
    assert permits(fabric, context, {**payload, 'files': [{'path': 'new.html', 'sha256': 'a'*64}], 'entrypoint': 'new.html'}, fixture[-1])
    # The preview's own path check takes this one, so only the project rule can refuse it (`canvas_preview.py:46-51`).
    for changes in ({'experiment_id': 'unbound'}, {'files': [{'path': 'pages/.git/page.html', 'sha256': 'a'*64}], 'entrypoint': 'pages/.git/page.html'}):
        try:
            allowed = permits(fabric, context, {**payload, **changes}, fixture[-1])
        except (PermissionError, RuntimeError):
            allowed = False
        assert not allowed
    # A fresh task from the same conversation may continue its original exact copy.
    fresh = _followup_origin(fixture)
    assert permits(fabric, context, payload, fresh)
    foreign = replace(context, principal=ApplicationPrincipal.internal('other', ('tool:invoke',)))
    with pytest.raises(PermissionError):
        permits(fabric, foreign, payload, fresh)
    fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='project-followup')
    with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
        permits(fabric, context, payload, fresh)


def test_manual_project_keeps_explicit_publication_approval(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=False)
    created = create(fixture)
    fabric = fixture[0]
    canvas = CanvasAuthority(tmp_path/'canvas.sqlite3', artifact_store=fabric.workspace_experiments.artifact_store)
    canvas.create(owner_capsule_id='rocko', session_id='session', name='App',
        principal_id='capsule/rocko', command_id='create', canvas_id='app')
    fabric.canvas_preview_runtime = CanvasPreviewRuntime(canvas, None)
    fresh = _followup_origin(fixture)
    context = ApplicationServiceContext('attach', ApplicationPrincipal.internal('capsule/rocko', ('tool:invoke',)))
    assert not permits(fabric, context, dict(action='attach', canvas_id='app',
        experiment_id=created['conversation']['workspace']['experiment_id'], workspace_path='index.html'), fresh)


@pytest.mark.parametrize('version', [47, 48])
def test_actual_shared_grant_reserves_once_and_old_grants_gain_nothing(tmp_path, monkeypatch, version):
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    authority = TaskExecutionAuthorization(runtime)
    task = scenario, runtime, authority
    grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT)
    checks = []
    monkeypatch.setattr('agent_rocko.task_canvas_permissions.permits', lambda *_args: checks.append(True) or True)
    original = scenario.worker.reply
    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            current = invocation(scenario, document, tool='application.canvases.preview_open')
            current.arguments = {'canvas_id': 'app', 'artifact_id': 'sha256:'+'a'*64}
            approval = authority.authorize(current)
            if version == 47:
                assert approval is None and checks == []
            else:
                assert approval is not None
                assert authority.authorize(current, previous=approval) == approval
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                another = invocation(scenario, document, tool=current.tool_id, nonce='second')
                another.arguments = current.arguments
                with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
                    authority.authorize(another)
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(current, previous=approval)
        return original(document)
    scenario.worker.reply = worker
    try:
        assert scenario.run()['status'] == 'accepted'
    finally:
        _clear(scenario.broker)
