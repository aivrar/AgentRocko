"""Workflow-return renders report to their verified original user task."""
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.render_completion_delivery import MEDIA_EVENT, RenderCompletionDelivery
from agent_rocko.vme_application_services import build_vme_render_application_service_binding
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear
from .test_render_completion_delivery import _wait_terminal
from .test_vme_render_runtime import _text_render_runtime
from .test_workflow_completion_delivery import _execution_context


@pytest.mark.parametrize('user_origin', [True, False])
def test_return_render_uses_user_root_once_but_never_enrolls_manual_root(
        tmp_path, monkeypatch, user_origin):
    scenario = _Scenario(tmp_path/'workflow', mode='approved')
    workflow = BoundedWorkflowRuntime(scenario.controller)
    stream = session_stream_id(scenario.fabric._chat_capsule('rocko').session)
    if user_origin:
        scenario.fabric.chat(capsule_id='rocko', request_id='render-request',
                             prompt='Make a short video and save it in my library.')
        source, = [e for e in scenario.fabric.event_store.read_correlation(stream, 'render-request')
                   if e.event_type == 'chat.user.message']
        origin = dict(kind='user_message', capsule_id='rocko', stream_id=stream,
                      event_id=source.event_id, event_hash=source.event_hash)
    else:
        origin = dict(kind='manual_workflow', command_id='manual-render-request')
    scenario.controller.create(workflow_id=scenario.workflow_id, owner_capsule_id='rocko',
        workloads=scenario.workloads, policy={'max_workers': 2}, command_id='create-render-workflow',
        _continuation={'origin': origin})
    assert scenario.run()['status'] == 'accepted'
    workflow._complete(scenario.controller._journal(scenario.workflow_id))
    render, _, project = _text_render_runtime(tmp_path/'render', owner_instance_id='workflow-render-test')
    delivery = RenderCompletionDelivery(workflow, render)
    binding = build_vme_render_application_service_binding(render, fabric=scenario.fabric,
                                                           completion_delivery=delivery)
    original = scenario.bootstrap_worker.execute
    calls_before = len(scenario.bootstrap_worker.requests)
    contexts = []

    def execute(request, **kwargs):
        context = _execution_context(scenario, request)
        contexts.append(context)
        resolved = delivery.origin(context)
        if user_origin:
            assert resolved == dict(capsule_id='rocko', request_id='render-request', stream_id=stream,
                                    event_id=source.event_id, event_hash=source.event_hash)
        else:
            assert resolved is None
        binding.handler(context, dict(action='submit', project={'kind': 'named', 'name': 'Title'},
            expected_revision=project['revision'], operation_id='workflow-render',
            idempotency_key='workflow-render'))
        _wait_terminal(render, 'workflow-render')
        return original(request, **kwargs)

    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', execute)
    try:
        result = workflow.delivery.deliver_one(scenario.workflow_id)
        assert result['state'] == 'delivered', result
        assert len(contexts) == 1
        assert len(scenario.bootstrap_worker.requests) == calls_before + 1
        delivery.scan_page()
        restarted = RenderCompletionDelivery(workflow, render)
        restarted.scan_page()
        notes = [e for e in scenario.fabric.event_store.read_stream(stream) if e.event_type == MEDIA_EVENT]
        assert len(notes) == int(user_origin)
        row = render.operations.store.load('vme-render:workflow-render')
        if user_origin:
            assert notes[0].correlation_id == 'render-request'
            assert row.document['chat_delivery_receipt']['event_hash'] == notes[0].event_hash
            turn, = [t for t in scenario.fabric.transcript(capsule_id='rocko')['turns']
                     if t['request_id'] == 'render-request']
            assert len(turn['media_results']) == 1
        else:
            assert 'chat_delivery_origin' not in row.document
        assert len(scenario.bootstrap_worker.requests) == calls_before + 1, 'Notice must not call a model'
        with pytest.raises(PermissionError):
            delivery.origin(contexts[0])  # A completed return turn cannot acquire a new origin.
    finally:
        assert render.shutdown()['clean']
        _clear(scenario.broker)


def test_workflow_root_never_substitutes_missing_canonical_user_evidence(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    workflow = BoundedWorkflowRuntime(scenario.controller)
    scenario.fabric.chat(capsule_id='rocko', request_id='render-request', prompt='Make a video.')
    stream = session_stream_id(scenario.fabric._chat_capsule('rocko').session)
    event, = [e for e in scenario.fabric.event_store.read_correlation(stream, 'render-request')
              if e.event_type == 'chat.user.message']
    source = dict(kind='user_message', capsule_id='rocko', stream_id=stream,
                  event_id=event.event_id, event_hash=event.event_hash)
    scenario.controller.create(workflow_id=scenario.workflow_id, owner_capsule_id='rocko',
        workloads=scenario.workloads, policy={'max_workers': 2}, command_id='create-render-workflow',
        _continuation={'origin': source})
    assert scenario.run()['status'] == 'accepted'
    workflow._complete(scenario.controller._journal(scenario.workflow_id))
    delivery = RenderCompletionDelivery(workflow, SimpleNamespace())
    original = scenario.bootstrap_worker.execute
    read_event = scenario.fabric.event_store.read_event
    checked = []

    def execute(request, **kwargs):
        context = _execution_context(scenario, request)
        with monkeypatch.context() as missing:
            missing.setattr(scenario.fabric.event_store, 'read_event',
                lambda stream, event: None if (stream, event) == (
                    source['stream_id'], source['event_id']) else read_event(stream, event))
            with pytest.raises(PermissionError, match='source is missing or changed'):
                delivery.origin(context)
        checked.append(True)
        return original(request, **kwargs)

    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', execute)
    try:
        assert workflow.delivery.deliver_one(scenario.workflow_id)['state'] == 'delivered'
        assert checked == [True]
    finally:
        _clear(scenario.broker)
