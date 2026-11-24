"""The first mandatory tool envelope must fit before a new workflow is saved."""
import copy
from dataclasses import replace

import pytest

from agent_rocko import orchestration_workflow as workflows
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from . import test_task_workspace_authorization as tasks


@pytest.mark.parametrize('mode', ['write_only', 'test_only', 'both'])
def test_discovery_only_fit_does_not_admit_oversized_required_workspace_tools(tmp_path, monkeypatch, mode):
    original = tasks.OrchestrationWorkflowController

    class Controller(original):
        def create(self, **kwargs):
            self.initial_arguments = copy.deepcopy(kwargs)
            return super().create(**kwargs)

    monkeypatch.setattr(tasks, 'OrchestrationWorkflowController', Controller)
    options = {**tasks.OPTIONS}
    if mode == 'write_only':
        options.update(commands=[], max_runs=0)
    elif mode == 'test_only':
        options.update(editable_paths=[], max_writes=0)
        # Source191: a tests-only grant cannot back an editing worker; it is refused at creation, in plain words.
        with pytest.raises(ValueError, match='allows no file edits'):
            tasks.setup_task(tmp_path, monkeypatch, options=options)
        return
    env = tasks.setup_task(tmp_path, monkeypatch, options=options)
    env.worker.context_tokens = 65536
    config = env.controller._journal('workspace-task').snapshot()['config']
    captured = []

    def capture(route, request):
        captured.append((route, request))
        return encode_http_model_request(route, request)

    monkeypatch.setattr(workflows, 'encode_http_model_request', capture)
    preview = env.controller._validate_initial_context(config, preview=True)[0]
    route, request = captured[0]
    discovery = tuple(t for t in request.tools if t.name in {'tool_catalog_page', 'tool_schema'})
    assert len(discovery) == 2
    bare = encode_http_model_request(route, replace(request, tools=discovery))
    # Deliberately fit only discovery plus the actual mandatory host cue.
    env.worker.context_tokens = estimate_http_context_tokens(bare, request.max_output_tokens) + (
        preview['evidence_capacity']['host_note_bytes'] + 2) // 3
    observed = env.controller._validate_initial_context(config, preview=True)[0]
    assert observed['fits_initial_minimum'] is False
    assert observed['minimum_total_tokens'] > env.worker.context_tokens
    args = copy.deepcopy(env.controller.initial_arguments)
    args.update(workflow_id='too-small', command_id='too-small-create')
    with pytest.raises(ValueError, match='No workflow was queued'):
        env.controller.create(**args)
    assert env.controller._journal('too-small')._read() is None
    assert not env.worker.requests and not env.reviewer.requests and not env.native.calls
    assert len(env.auth._records(env.owner, 'task')) == 1
    assert env.broker.snapshot()['active_count'] == 0
