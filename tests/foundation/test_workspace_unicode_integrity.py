"""Exercise non-ASCII workspace text through the saved mediated result path."""
import json

from agent_rocko.harness_artifacts import ImmutableHarnessArtifact
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.model_tool_contracts import ModelToolCall
from . import test_task_workspace_authorization as tasks
from .test_orchestrator_fabric import _ToolExecutor


def test_workspace_unicode_survives_file_artifact_and_next_model_request(tmp_path, monkeypatch):
    expected = 'caf\u00e9 \u00b7 \u65e5\u672c \u00b7 \u2014 \U0001f415\n'

    class ReadOnlyAdapter(tasks.Adapter):
        def execute(self, request, **kwargs):
            step = len(self.requests)
            if self.role == 'worker' and step == 0:
                self.responses.append(('', (ModelToolCall('unicode-read', 'application_workspaces_file',
                    {'experiment_id': 'copy', 'path': 'pyproject.toml'}),)))
            elif self.role == 'worker':
                received = json.loads(next(m.content for m in reversed(request.messages) if m.role == 'tool'))
                assert received['result']['result']['content'] == expected
                wire = json.loads(encode_http_model_request(self.route, request))
                tool_message = next(m for m in reversed(wire['messages']) if m['role'] == 'tool')
                assert json.loads(tool_message['content'])['result']['result']['content'] == expected
                self.responses.append(('Read the saved file.', ()))
            else:
                # The integrity check ends after the worker read; no review pass is claimed.
                raise RuntimeError('intentional reviewer stop after unicode read')
            return _ToolExecutor.execute(self, request, **kwargs)

    monkeypatch.setattr(tasks, 'Adapter', ReadOnlyAdapter)
    env = tasks.setup_task(tmp_path, monkeypatch, options={**tasks.OPTIONS, 'commands': [], 'max_runs': 0})
    fixture = env.root / 'pyproject.toml'
    fixture.write_bytes(expected.encode('utf-8'))
    result = tasks.run(env)
    assert result['status'] == 'blocked' and result['reason'] == 'model_recovery_blocked:recovery_budget_exhausted'
    assert fixture.read_bytes() == expected.encode('utf-8')
    operation_id = result['current_operation_id']
    streams = env.fabric.event_store.enumerate_streams(
        operation_id=operation_id, required_event_type='mediated_tool.succeeded')
    assert len(streams) == 1
    events = env.fabric.event_store.read_stream(streams[0].stream_id)
    success = next(event for event in events if event.event_type == 'mediated_tool.succeeded')
    artifact = ImmutableHarnessArtifact(**dict(success.payload['result_artifact']))
    saved = json.loads(env.fabric.artifact_store.read(artifact))
    assert saved['result']['content'] == expected
    assert len(env.worker.requests) == 2
    tasks._clear(env.broker)
