"""Task tools reach small-context workers without wider authority or budgets."""
import json

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.mediated_model_tools import MAX_MEDIATED_MODEL_TURNS, MAX_SUPPORTED_MEDIATED_MODEL_TURNS
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workspace_task_tools import WORKSPACE_EFFECT_TOOLS
from . import test_task_workspace_authorization as tasks
from .test_orchestrator_fabric import _ToolExecutor


@pytest.mark.parametrize('context_tokens', [16384, 65536])
@pytest.mark.parametrize('prompt_shape', ['short', 'live'])
def test_actual_task_prefers_read_and_localized_edit_without_extra_discovery(tmp_path, monkeypatch, context_tokens, prompt_shape):
    class Adapter(tasks.Adapter):
        def __init__(self, role):
            super().__init__(role)
            self.context_tokens = context_tokens
            self.phase = 'read'
            self.lookups = []
            self.tool_pages = []

        def execute(self, request, **kwargs):
            names = {tool.name for tool in request.tools}
            self.tool_pages.append(sorted(names))
            assert estimate_http_context_tokens(encode_http_model_request(self.route, request), request.max_output_tokens) <= context_tokens
            assert 'application_workspaces_run_tests' not in names
            step = len(self.requests)
            if self.role == 'reviewer':
                assert not {tool.replace('.', '_') for tool in WORKSPACE_EFFECT_TOOLS}.intersection(names)
            if self.phase in {'read', 'edit'}:
                tool = 'application.workspaces.file' if self.phase == 'read' else 'application.workspaces.replace_text'
                if tool.replace('.', '_') not in names:
                    pytest.fail(f'Core schema is absent from this task page: {tool}; {names}')
                elif self.phase == 'read':
                    calls = (ModelToolCall('read-' + str(step), 'application_workspaces_file',
                        {'experiment_id': 'copy', 'path': 'pyproject.toml'}),)
                    self.phase = 'edit' if self.role == 'worker' else 'verdict'
                else:
                    value = next(json.loads(m.content)['result']['result'] for m in reversed(request.messages)
                        if m.role == 'tool' and 'content' in json.loads(m.content).get('result', {}).get('result', {}))
                    calls = (ModelToolCall('edit-' + str(step), 'application_workspaces_replace_text',
                        {'experiment_id': 'copy', 'path': 'pyproject.toml', 'expected_sha256': value['sha256'],
                         'find': value['content'], 'replacement': tasks.CONTENT}),)
                    self.phase = 'done'
                self.responses.append(('', calls))
            elif self.role == 'worker':
                assert self.phase == 'done'
                self.responses.append(('Saved the exact authorized replacement. No tests were run.', ()))
            else:
                assert self.phase == 'verdict'
                document = tasks._payload(request)
                saved = json.loads(next(m.content for m in reversed(request.messages) if m.role == 'tool'))['result']['result']
                assert saved['content'] == tasks.CONTENT
                self.responses.append((json.dumps(dict(schema_version=2, plan_sha256=document['plan_sha256'],
                    verdict='approved', summary='Read the exact file independently; no tests claimed.',
                    evidence_sha256=[row['artifact_sha256'] for row in document['dependencies']],
                    blocking_findings=[], suggested_tasks=[])), ()))
            return _ToolExecutor.execute(self, request, **kwargs)

    monkeypatch.setattr(tasks, 'Adapter', Adapter)
    # Live guide vocabulary ranked write/list tools above the needed reader.
    monkeypatch.setattr(tasks, 'PROMPT', 'Finish the existing newcomer guide with accurate worked examples '
        'and important invalid-input caveats. Continue completed work. No tests or commands.')
    if prompt_shape == 'live':
        # Frozen shape of C378's first worker request; not a model simulation.
        # File paths map to the isolated fixture; all source/edit grant checks stay real.
        monkeypatch.setattr(tasks, 'PROMPT', 'Continue the saved newcomer guide in experiment copy. '
            'Read pyproject.toml and the source. Preserve all completed improvements. '
            'Make a localized correction to the parse_minutes("45 m") example: strip() leaves "45 m"; '
            'the trailing lowercase m IS removed, leaving "45 "; the remaining space fails ASCII digit validation. '
            'The current comment incorrectly says m is not trailing and not removed. Check source before editing. '
            'Prefer replace_text if exposed; otherwise use write_file with the freshly read full-file SHA-256 '
            'and preserve unrelated content. Exact grant: editable_paths=["pyproject.toml"], commands=[], '
            'max_runs=0, max_writes=3 across this continuation. No commands, tests, builds, dependencies '
            'or other files. Completed source must remain byte-for-byte unchanged. Read back the saved guide. '
            'Return a concise completion report with saved GUIDE SHA-256 and the actual correction; '
            'no test run IDs because tests are prohibited. Do not reproduce the guide in the final report.')
    env = tasks.setup_task(tmp_path, monkeypatch, options={**tasks.OPTIONS, 'commands': [], 'max_runs': 0})
    before = (env.fabric.source_root / 'pyproject.toml').read_bytes()
    result = tasks.run(env)
    assert result['status'] == 'accepted', (result, env.worker.tool_pages, env.reviewer.tool_pages)
    assert len(env.worker.requests) == 3 + len(env.worker.lookups)
    assert len(env.reviewer.requests) == 2 + len(env.reviewer.lookups)
    assert not (env.worker.lookups or env.reviewer.lookups)
    assert not env.native.calls
    assert (env.fabric.source_root / 'pyproject.toml').read_bytes() == before
    assert (env.root / 'pyproject.toml').read_text() == tasks.CONTENT
    assert [row.payload['effect'] for row in env.auth._records(env.owner, 'task')[1:]] == ['write']
    graph = env.fabric._operation_authority(result['current_operation_id'])
    markers = env.fabric.event_store.read_stream_events_by_type(graph.stream_id, POLICY_EVENT)
    assert markers and sorted(row.payload['run_limits']['max_turns'] for row in markers) == [
        MAX_MEDIATED_MODEL_TURNS, MAX_SUPPORTED_MEDIATED_MODEL_TURNS]
    assert any(row.payload.get('preferred_tool_ids', [])[:2] ==
        ['application.workspaces.file', 'application.workspaces.replace_text'] for row in markers)
    assert tasks.run(env)['status'] == 'accepted'
    assert len(env.worker.requests) == 3 + len(env.worker.lookups)
    assert len(env.auth._records(env.owner, 'task')) == 2
    tasks._clear(env.broker)
