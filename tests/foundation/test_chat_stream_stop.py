"""A page going away stops the watching, never the turn, and never shows as an unrelated sequence error."""
import json

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.model_provider import ModelToolCall
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor


@pytest.mark.parametrize('stop_at', ['model-completed', 'tool-running', None])
def test_a_lost_stream_leaves_the_turn_running_to_its_end(tmp_path, monkeypatch, stop_at):
    worker = _ToolExecutor([
        ('', (ModelToolCall('health', 'application_system_health', {'payload': {}}),)),
        ('Health inspected.', ()), ('Health inspected.', ()),  # Source313a: a look-only turn is told once, so the answer is sent again.
    ])
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    # Scripted calls do not discover tools; advertise this already authorized fixture.
    monkeypatch.setattr(fabric, '_recent_chat_tool_ids', lambda *_: ['application.system.health'])
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    events = []

    def emit(event):
        events.append(event)
        activity = event.data.get('activity', {})
        return f"{activity.get('kind')}-{activity.get('status')}" != stop_at

    result = registry.stream('orchestrators.chat', ApplicationServiceContext('transport',
        ApplicationPrincipal.internal('user', ('orchestrators:chat',))), dict(action='send',
        capsule_id='rocko', request_id='stream-stop', prompt='Read health.', stream=True), emit)
    turn = fabric.transcript(capsule_id='rocko')['turns'][-1]
    assert broker.snapshot()['active_count'] == 0
    assert [event.sequence for event in events] == list(range(1, len(events) + 1))
    assert len(calls) == 1 and len(worker.requests) == 3
    assert turn['status'] == 'completed', json.dumps(turn)
    if stop_at is None:
        assert result.ok, result.as_dict()
    else:
        assert result.error_code == 'capability.stream_disconnected', result.as_dict()
        # The saved answer replays. Nothing runs twice.
        assert fabric.chat(capsule_id='rocko', request_id='stream-stop', prompt='Read health.')['replayed']
        assert len(calls) == 1 and len(worker.requests) == 3
