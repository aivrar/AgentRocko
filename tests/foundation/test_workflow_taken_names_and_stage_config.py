"""Source303 (auditor, after trial 3-ter): a workflow id that earlier work holds is a taken project name, and a refused
create reserves nothing under this request (bug A); a generate step that exits 0 without writing its keep path is the
stage's own config, so it goes back to the lead with the host's message instead of into a repair round (gap C)."""
import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from .test_generate_step import generate_env
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear
from .test_start_change import ARGS, _Authority, _run
from .test_workflow_completion_delivery import _create
from .test_workflow_host_test_stage import _author_edits, host_workflow

# The real run makes its own cgroup under /sys/fs/cgroup: root, as AR's distro service is (a hosted CI runner is not).
needs_sandbox = pytest.mark.skipif(sys.platform != 'linux' or not Path('/usr/bin/bwrap').exists()
                                   or os.geteuid() != 0, reason='needs Linux bubblewrap and root')


def test_an_earlier_requests_workflow_holds_its_name_and_is_never_reserved_here(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = scenario.controller.delivery_journal
    earlier = {'origin': {'kind': 'manual_workflow', 'command_id': 'earlier-task'}}
    this = {'origin': {'kind': 'manual_workflow', 'command_id': 'this-task'}}
    _create(scenario, runtime, 'plan-status-6', **earlier)
    # The real check start_change makes: the earlier request's workflow holds the name; a free one doesn't.
    assert TaskExecutionAuthorization(runtime).workflows_in_use(['plan-status-6', 'plan-status-7']) == ['plan-status-6']
    # This request's create with that id is refused before anything is reserved under this request (3-ter: the
    # reservation stayed, and the repeat guard counted the earlier workflow's block as this request's).
    with pytest.raises(ValueError, match='belongs to earlier work'):
        _create(scenario, runtime, 'plan-status-6', **this)
    assert len(journal._events('root', journal.root_id(this['origin']))) == 0
    # The earlier request's own exact retry still replays.
    assert scenario.controller.read('plan-status-6')['workflow_id'] == 'plan-status-6'
    assert _create(scenario, runtime, 'plan-status-6', **earlier)['workflow_id'] == 'plan-status-6'


def test_start_change_names_a_free_project_when_earlier_workflows_hold_the_name(tmp_path):
    calls = []
    held = {ARGS['project'], ARGS['project'] + '-2'}
    with pytest.raises(MediatedToolExecutionError) as error:
        _run(tmp_path, calls, authority=_Authority(workflows=held))
    detail = json.loads(error.value.failure_detail)
    text = json.dumps(detail)
    assert [call['action'] for call in calls] == ['checkpoint_capture']  # No agent, workflow or reservation made.
    assert 'workflow ' + ARGS['project'] in text and repr(ARGS['project'] + '-3') in text, text
    assert detail['next_step']['covered'] is True


@needs_sandbox
def test_a_generator_that_prints_its_page_instead_of_writing_it_goes_back_to_the_lead(tmp_path, monkeypatch):
    from agent_rocko.self_build_behavioral_qualification import qualify
    # The real sandbox's record of trial 3-ter's mistake: the generate command prints the page and writes nothing.
    project = tmp_path / 'generator'
    (project / 'docs').mkdir(parents=True)
    (project / 'gen.sh').write_text('printf "# Page\\n"\n', encoding='utf-8')
    real = qualify(project, workspace_command=['bash', 'gen.sh'], workspace_keep=['docs/page.md'])
    assert real['outcome'] == 'failed' and real['returncode'] == 0 and real['kept_files'] is None, real
    env = generate_env(tmp_path / 'task', monkeypatch)
    replay = env.native.run

    def printed(request, argv, **kwargs):
        if '--keep' not in argv:
            return replay(request, argv, **kwargs)
        env.native.calls.append((request, argv, kwargs))
        raw = json.dumps({key: real.get(key) for key in ('schema_version', 'outcome', 'returncode', 'log_tail',
                                                        'reason', 'kept_files')} | {'schema_version': 1}).encode()
        path = env.native.log_root / f'{len(env.native.calls)}.log'
        path.write_bytes(raw)
        return SimpleNamespace(status='completed', log_path=str(path), log_bytes=len(raw),
                               log_sha256=hashlib.sha256(raw).hexdigest())
    monkeypatch.setattr(env.native, 'run', printed)
    host_workflow(env, monkeypatch, author=True)
    _author_edits(env, monkeypatch)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked', result
    assert result['reason'].startswith('test_stage_config_failed:tests: kept output refused: the generate step did '
                                       'not write docs/page.md'), result['reason']
    assert len(result['rounds']) == 1 and len(env.native.calls) == 1  # One generate run: no repair round, no test.
    seen = [m.content for r in env.worker.requests for m in r.messages if isinstance(m.content, str)]
    assert not any('Host generate step of tests ended' in text for text in seen)  # The editor got no repair.
    _clear(env.broker)
