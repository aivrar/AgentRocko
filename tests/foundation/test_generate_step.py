"""Source258: a host generate step keeps a command's output files, through the ordinary write path."""
import base64
import hashlib
import json
import time

import pytest

from agent_rocko import orchestration_workflow
from agent_rocko.self_build_behavioral_qualification import _kept_reply
from agent_rocko.workflow_test_stage import validate_test_stage, verified_result
from .test_no_progress_and_run_wording import first_round_only, two_repair_rounds
from .test_orchestration_workflow_runtime import _clear
from .test_task_workspace_authorization import COMMAND, OPTIONS, setup_task
from .test_workflow_host_test_stage import _author_edits, host_workflow

PAGE = 'docs/page.md'
GEN = {'runtime': 'python', 'arguments': ['tools/make_page.py'], 'timeout_seconds': 5}
GENERATE = {**GEN, 'keep_paths': [PAGE]}
GRANT = {**OPTIONS, 'editable_paths': ['pyproject.toml', PAGE], 'commands': [COMMAND, GEN],
         'max_writes': 8, 'max_runs': 6}


def keeping(env, monkeypatch, content=lambda: '# Page\n'):
    """The native fixture, plus a generate run's reply: the kept files the sandbox would send back."""
    real = env.native.run

    def run(request, argv, **kwargs):
        if '--keep' not in argv:
            return real(request, argv, **kwargs)
        keep = json.loads(argv[argv.index('--keep') + 1])
        env.native.calls.append((request, argv, kwargs))
        value = {'schema_version': 1, 'outcome': 'completed', 'returncode': 0, 'log_tail': 'generated',
                 'kept_files': {path: base64.b64encode(content().encode()).decode() for path in keep}}
        raw = json.dumps(value).encode()
        path = env.native.log_root / f'{len(env.native.calls)}.log'
        path.write_bytes(raw)
        from types import SimpleNamespace
        return SimpleNamespace(status='completed', log_path=str(path), log_bytes=len(raw),
                               log_sha256=hashlib.sha256(raw).hexdigest())
    monkeypatch.setattr(env.native, 'run', run)


def with_generate(env, monkeypatch, generate=GENERATE):
    real = env.controller.create

    def create(**kw):
        rows = [dict(row, generate=json.loads(json.dumps(generate))) if 'test_command' in row else row
                for row in kw['workloads']]
        return real(**{**kw, 'workloads': rows})
    monkeypatch.setattr(env.controller, 'create', create)


def generate_env(tmp_path, monkeypatch, **kwargs):
    env = setup_task(tmp_path, monkeypatch, options=GRANT)
    keeping(env, monkeypatch, **kwargs)
    with_generate(env, monkeypatch)
    return env


def stage_receipt(env):
    snapshot = env.controller._journal('host-tests').snapshot()
    return next(outputs['tests'] for outputs in (env.fabric._operation_outputs(row['operation_id'])
                                                 for row in reversed(snapshot['rounds'])) if 'tests' in outputs)


def test_generate_writes_the_page_the_test_runs_on_it_and_the_reviewer_approves(tmp_path, monkeypatch):
    env = generate_env(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch, author=True)
    _author_edits(env, monkeypatch)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'accepted', result
    assert (env.root / PAGE).read_text() == '# Page\n'
    assert ['--keep' in argv for _, argv, _ in env.native.calls] == [True, False]  # Generate, then the test.
    receipt = stage_receipt(env)
    saved = verified_result(env.fabric, receipt)
    assert saved['returncode'] == 0 and saved['generated_from_sha256'] != saved['source_sha256']
    from agent_rocko.harness_artifacts import ImmutableHarnessArtifact
    body = json.loads(env.fabric.artifact_store.read(ImmutableHarnessArtifact(**receipt['artifact'])))
    assert body['generated']['files'] == [{'path': PAGE, 'sha256': hashlib.sha256(b'# Page\n').hexdigest(),
                                           'size_bytes': 7}]
    assert body['generated']['note'].startswith('Host-generated')
    reviewed = [m.content for r in env.reviewer.requests for m in r.messages if isinstance(m.content, str)]
    assert any('Host-generated files: ["docs/page.md"]' in text for text in reviewed)
    edited = [m.content for r in env.worker.requests for m in r.messages if isinstance(m.content, str)]
    assert any('An entry with generate first runs that command' in text for text in edited)
    _clear(env.broker)


def test_an_editor_write_to_a_keep_path_is_refused_as_the_hosts(tmp_path, monkeypatch):
    env = generate_env(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch, author=True)
    from agent_rocko.model_tool_contracts import ModelToolCall
    from .test_orchestrator_fabric import _ToolExecutor

    def author(request, **kwargs):
        if len(env.worker.requests) % 2 == 0:
            env.worker.responses.append(('', (ModelToolCall('hand-written', 'application_workspaces_create_file',
                dict(experiment_id='copy', path=PAGE, content='typed by hand\n')),)))
        else:
            env.worker.responses.append(('Done.', ()))
        return _ToolExecutor.execute(env.worker, request, **kwargs)
    monkeypatch.setattr(env.worker, 'execute', author)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    seen = [m.content for r in env.worker.requests for m in r.messages if m.role == 'tool']
    assert any("written by the host's generate step in tests" in text for text in seen), seen
    assert (env.root / PAGE).read_text() == '# Page\n', result  # The host's page, not the hand-written one.
    _clear(env.broker)


def test_a_change_after_generate_and_test_cannot_be_approved(tmp_path, monkeypatch):
    env = generate_env(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch, author=True)
    _author_edits(env, monkeypatch)
    import agent_rocko.workflow_test_stage as stage
    check = stage.validate_approval

    refused = []

    def edited_after_the_test(*args, **kwargs):  # As in the fast path's changed_after_test case.
        (env.root / 'pyproject.toml').write_text('[tool.test]\nvalue = "changed after its test"\n')
        try:
            return check(*args, **kwargs)
        except stage.ReviewApprovedFailedTest as error:
            refused.append(error)
            raise
    monkeypatch.setattr(stage, 'validate_approval', edited_after_the_test)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    # The approval names the generated and edited tree the test ran on; a later change makes it stale.
    assert refused and result['status'] == 'blocked', result
    _clear(env.broker)


def test_a_generator_that_writes_a_timestamp_still_ends_as_no_progress(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, options=GRANT)
    keeping(env, monkeypatch, content=lambda: f'built {time.time_ns()}\n')
    with_generate(env, monkeypatch)
    two_repair_rounds(env, monkeypatch)
    host_workflow(env, monkeypatch, author=True)
    first_round_only(env, monkeypatch)
    env.native.returncode = 1  # The test fails every round; the generator writes new bytes every round.
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked' and result['reason'] == 'no_progress:tests', result
    assert len(env.native.calls) == 4  # Generate and test in round 0 and in the one repair round.
    _clear(env.broker)


def test_a_failed_generate_goes_back_to_the_editor_and_no_test_runs(tmp_path, monkeypatch):
    env = generate_env(tmp_path, monkeypatch)
    real = env.native.run

    def refuse(request, argv, **kwargs):
        if '--keep' in argv:
            env.native.calls.append((request, argv, kwargs))
            value = {'schema_version': 1, 'outcome': 'failed', 'returncode': 0, 'log_tail': '',
                     'reason': 'kept output refused: kept file docs/page.md is 40000 bytes; each kept file is at most '
                               '32768 bytes of UTF-8 text', 'kept_files': None}
            raw = json.dumps(value).encode()
            path = env.native.log_root / f'{len(env.native.calls)}.log'
            path.write_bytes(raw)
            from types import SimpleNamespace
            return SimpleNamespace(status='completed', log_path=str(path), log_bytes=len(raw),
                                   log_sha256=hashlib.sha256(raw).hexdigest())
        return real(request, argv, **kwargs)
    monkeypatch.setattr(env.native, 'run', refuse)
    host_workflow(env, monkeypatch, author=True)
    _author_edits(env, monkeypatch)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked', result
    assert all('--keep' in argv for _, argv, _ in env.native.calls)  # No test ran on a tree without its page.
    assert not (env.root / PAGE).exists()
    seen = [m.content for r in env.worker.requests for m in r.messages if isinstance(m.content, str)]
    assert any('Host generate step of tests ended failed' in text and '40000 bytes' in text for text in seen)
    _clear(env.broker)


def test_keep_paths_can_be_no_editors_file(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, options=GRANT)
    with_generate(env, monkeypatch, {**GEN, 'keep_paths': ['pyproject.toml']})
    with pytest.raises(ValueError, match="file_scopes may list them"):
        host_workflow(env, monkeypatch, author=True)
    _clear(env.broker)


def spec(**generate):
    return dict(workload_id='tests', capsule_id='worker', role='worker', routing_phase='operation.workspace-edit.worker',
                prompt='Run.', depends_on=['edit'], max_output_tokens=100,
                test_command={'runtime': 'python', 'arguments': ['-m', 'unittest', 'discover', 'tests'],
                              'timeout_seconds': 60}, generate={**GENERATE, **generate})


def test_the_plan_refuses_a_keep_path_the_test_or_generator_runs_and_oversized_timeouts():
    validate_test_stage(spec())
    for bad in ({'keep_paths': ['tools/make_page.py']}, {'keep_paths': ['tests/test_page.py']},
                {'keep_paths': []}, {'keep_paths': [PAGE, PAGE]}, {'timeout_seconds': 1750}):
        with pytest.raises(ValueError):
            validate_test_stage(spec(**bad))
    with pytest.raises(ValueError, match='keep_paths'):
        validate_test_stage({**spec(), 'generate': {'runtime': 'python', 'arguments': ['x.py'], 'timeout_seconds': 5}})


def test_the_host_checks_the_kept_reply_and_names_the_file_size_and_bound():
    good = json.dumps({'files': {PAGE: base64.b64encode(b'ok\n').decode()}}).encode()
    assert _kept_reply(good, [PAGE]) == ({PAGE: base64.b64encode(b'ok\n').decode()}, None)
    big = json.dumps({'files': {PAGE: base64.b64encode(b'x' * 32769).decode()}}).encode()
    assert _kept_reply(big, [PAGE]) == (None, f'kept file {PAGE} is 32769 bytes; each kept file is at most 32768 '
                                              'bytes of UTF-8 text')
    assert _kept_reply(json.dumps({'files': {'other.md': 'b2sK'}}).encode(), [PAGE])[1].startswith('the generate step')
    assert 'not UTF-8' in _kept_reply(json.dumps({'files': {PAGE: base64.b64encode(b'\xff').decode()}}).encode(),
                                      [PAGE])[1]
    assert _kept_reply(b'', [PAGE])[0] is None


def test_start_change_offers_generate_from_108_and_scopes_the_editor_out_of_its_files():
    from agent_rocko.start_change import START_CHANGE_SCHEMA_V3, START_CHANGE_TOOL_ID, plan
    from .test_start_change import _registry
    arguments = {'command_id': 'c1', 'project': 'page', 'editable_paths': ['tools/make_page.py', PAGE],
                 'goal': 'Write the page tool; the host keeps its page.',
                 'test_command': {'runtime': 'python', 'arguments': ['-m', 'unittest'], 'timeout_seconds': 60},
                 'generate': GENERATE}
    steps = dict((name, args) for name, _, args in plan(arguments, None))
    tests = next(row for row in steps['workflow']['workloads'] if row['workload_id'] == 'test')
    assert tests['generate'] == GENERATE and steps['workflow']['policy']['file_scopes'] == {'edit': ['tools/make_page.py']}
    task = steps['owner']['conversation']['project_task']
    # Source305: no round cap, so the grant covers the 17-round storage guard: a test and a generate run in each.
    assert task['commands'] == [arguments['test_command'], GEN] and task['max_runs'] == 34
    for bad in ({'generate': {**GENERATE, 'keep_paths': ['elsewhere.md']}},
                {'editable_paths': [PAGE]}, {'test_command': None}):
        with pytest.raises(ValueError):
            plan({key: value for key, value in {**arguments, **bad}.items() if value is not None}, None)
    new = _registry([], discovery=108)._entries[START_CHANGE_TOOL_ID].definition
    old = _registry([], discovery=107)._entries[START_CHANGE_TOOL_ID].definition
    assert new.version == '1.3.0' and 'generate' in new.argument_schema['properties']
    assert old.version == '1.2.0' and set(old.argument_schema['properties']) == set(START_CHANGE_SCHEMA_V3['properties'])
    from agent_rocko.mediated_application_services import _typed_request

    def workload(discovery):
        request = _typed_request('application.orchestrators.create_workflow', 'capsule/rocko', discovery_version=discovery)
        return request['schema']['properties']['workloads']['items']['properties']
    # create_workflow's schema is unchanged at 108: it already fills most of the 24 KiB optional tool page, and 1 KB
    # more pushed a discovered run_workflow off a 32k-context owner's page (test_nested_workflow_evidence).
    assert workload(108) == workload(107) and 'generate' not in workload(108)
