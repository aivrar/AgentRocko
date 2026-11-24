"""Host tests use real grants, journals, mediation and sandbox admission."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workflow_test_stage import verified_result
from .test_task_workspace_authorization import setup_task, COMMAND, OPTIONS, USER, _payload, _ToolExecutor, _clear


def host_workflow(env, monkeypatch, *, verdict='approved', command=None, workflow_id='host-tests', author=False,
                  reviewer=True, second_test=False):
    config = env.controller._journal('workspace-task').snapshot()['config']
    event = next(e for e in env.fabric.event_store.read_stream(session_stream_id(env.owner.session))
                 if e.event_type == 'chat.user.message' and e.correlation_id == 'task')
    origin = dict(kind='user_message', stream_id=event.stream_id, event_id=event.event_id,
                  event_hash=event.event_hash, capsule_id='owner')
    workloads = [dict(config['original_workloads'][0]), dict(config['original_workloads'][1])]
    worker = next(row for row in workloads if row['role'] == 'worker')
    worker['test_command'] = COMMAND if command is None else command
    worker['prompt'] = 'Execute the exact granted test and report its canonical receipt.'
    if author:
        worker['workload_id'] = 'tests'
        worker['depends_on'] = ['edit']
        workloads.append(dict(next(row for row in config['original_workloads'] if row['role'] == 'worker')))
        next(row for row in workloads if row['role'] == 'reviewer')['depends_on'] = ['edit', 'tests']
        if second_test:  # Source199: a plan with two test stages of the one editor.
            workloads.append({**worker, 'workload_id': 'tests2'})
            next(row for row in workloads if row['role'] == 'reviewer')['depends_on'] = ['edit', 'tests', 'tests2']
    if not reviewer:
        workloads = [row for row in workloads if row['role'] != 'reviewer']  # Source196: the fast path's shape.
    original_resolver = env.fabric._capsule_model_executor
    def resolve(capsule, **kwargs):
        if capsule.capsule_id == 'worker' and not author:
            raise AssertionError('Host test must not resolve a worker model')
        return original_resolver(capsule, **kwargs)
    monkeypatch.setattr(env.fabric, '_capsule_model_executor', resolve)
    def review(request, **kwargs):
        payload = _payload(request)
        selected = verdict if not callable(verdict) else verdict(payload)
        if author and selected == 'approved' and not any(m.role == 'tool' for m in request.messages):
            # Approving a scoped edit needs a complete read of the file.
            env.reviewer.responses.append(('', (ModelToolCall('review-read', 'application_workspaces_file',
                dict(experiment_id='copy', path='pyproject.toml')),)))
            return _ToolExecutor.execute(env.reviewer, request, **kwargs)
        env.reviewer.responses.append((json.dumps(dict(schema_version=2,
            plan_sha256=payload['plan_sha256'], verdict=selected,
            summary='Independent test review.',
            evidence_sha256=[d['artifact_sha256'] for d in payload['dependencies']],
            blocking_findings=[] if selected == 'approved' else [dict(workload_id='edit',
                kind='repairable', detail='The test failed; repair the implementation.')],
            suggested_tasks=[])), ()))
        return _ToolExecutor.execute(env.reviewer, request, **kwargs)
    monkeypatch.setattr(env.reviewer, 'execute', review)
    env.controller.create(workflow_id=workflow_id, owner_capsule_id='owner', workloads=workloads,
        policy={'max_workers': 1, 'max_repair_rounds': 1 if author else 0,
                **({'file_scopes': {'edit': ['pyproject.toml']}} if author else {})}, command_id='create-' + workflow_id,
        _continuation={'origin': origin})
    return workloads


def test_host_command_runs_without_resolving_worker_model_and_is_reviewed(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'accepted', result
    snapshot = env.controller._journal('host-tests').snapshot()
    operation_id = snapshot['rounds'][0]['operation_id']
    receipt = env.fabric._operation_outputs(operation_id)['edit']
    saved = verified_result(env.fabric, receipt)
    assert saved['returncode'] == 0
    assert receipt['execution_kind'] == 'workspace_test'
    assert 'model_result_sha256' not in receipt
    assert not env.worker.requests
    events = env.fabric.event_store.read_stream(env.fabric._operation_authority(operation_id).stream_id)
    assert not any(e.event_type.startswith('recursive.model.') and e.payload.get('workload_id') == 'edit' for e in events)
    request = next(w.request for w in env.fabric._operation_authority(operation_id).snapshot().graph.items
                   if w.request.workload_id == 'edit')
    assert not request.provider_token_budget_by_provider
    _clear(env.broker)


@pytest.mark.parametrize('failure', ['revoked', 'expired', 'source_changed', 'failed_test'])
def test_grant_and_fresh_test_requirements_cannot_be_overridden_by_reviewer(tmp_path, monkeypatch, failure):
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch)
    if failure == 'revoked':
        env.auth.revoke(USER, capsule_id='owner', request_id='task')
    elif failure == 'expired':
        expires = env.auth._records(env.owner, 'task')[0].payload['expires_at_ns']
        monkeypatch.setattr('agent_rocko.task_workspace_authorization.time', SimpleNamespace(time_ns=lambda: expires))
    elif failure == 'failed_test':
        env.native.returncode = 1
    else:
        # An edit after test execution is not covered, even if the reviewer says yes.
        original = env.reviewer.execute
        def changed(request, **kwargs):
            (env.root/'pyproject.toml').write_text('different source\n')
            return original(request, **kwargs)
        monkeypatch.setattr(env.reviewer, 'execute', changed)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked', result
    assert len(env.native.calls) == (0 if failure in {'revoked', 'expired'} else 1)
    if failure in {'revoked', 'expired'}:
        assert not env.reviewer.requests
    _clear(env.broker)


def test_failed_test_is_reviewable_negative_evidence(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch, verdict='rejected')
    env.native.returncode = 1
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked'
    assert len(env.reviewer.requests) == 1
    snapshot = env.controller._journal('host-tests').snapshot()
    receipt = env.fabric._operation_outputs(snapshot['rounds'][0]['operation_id'])['edit']
    assert verified_result(env.fabric, receipt)['state'] == 'failed'
    assert result['reason'] == 'repair_budget_exhausted'
    _clear(env.broker)


def test_lost_tool_return_reuses_exact_committed_test_once(tmp_path, monkeypatch):
    from agent_rocko.mediated_tool_execution import MediatedToolExecutor
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch)
    original = MediatedToolExecutor.execute
    def lost(self, invocation, binding, **kwargs):
        result = original(self, invocation, binding, **kwargs)
        if invocation.tool_id == 'application.workspaces.run_tests':
            raise OSError('simulated outer return loss after canonical command commit')
        return result
    monkeypatch.setattr(MediatedToolExecutor, 'execute', lost)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'accepted', result
    assert len(env.native.calls) == 1
    assert len([e for e in env.auth._records(env.owner, 'task')
                if e.event_type == 'task.workspace.effect_reserved' and e.payload['effect'] == 'run']) == 1
    _clear(env.broker)


@pytest.mark.parametrize('completed', [True, False])
def test_outer_commit_loss_recovers_only_canonical_completed_test(tmp_path, monkeypatch, completed):
    from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch)
    original = RecursiveOperationSupervisor._record_outcome
    def lose(self, snapshot, context, outcome, **kwargs):
        if context.workload.request.workload_id == 'edit':
            raise OSError('simulated supervisor commit loss')
        return original(self, snapshot, context, outcome, **kwargs)
    monkeypatch.setattr(RecursiveOperationSupervisor, '_record_outcome', lose)
    original_finish = env.controller._finish
    def process_lost(*args, **kwargs):
        raise RuntimeError('simulated process loss before workflow terminal commit')
    monkeypatch.setattr(env.controller, '_finish', process_lost)
    with pytest.raises(RuntimeError, match='simulated process loss'):
        env.controller.run(workflow_id='host-tests', run_id='run-host')
    operation_id = env.controller._journal('host-tests').snapshot()['rounds'][0]['operation_id']
    if not completed:
        connection = env.fabric.workspace_experiments._connect()
        try:
            connection.execute('UPDATE workspace_command_runs SET result_json=NULL')
        finally:
            connection.close()
    monkeypatch.setattr(RecursiveOperationSupervisor, '_record_outcome', original)
    monkeypatch.setattr(env.controller, '_finish', original_finish)
    # The normal workflow driver reconstructs its supervisor from saved state.
    # No already-terminal workflow is rewritten or test dispatched again.
    second = env.controller.run(workflow_id='host-tests', run_id='recover-host')
    assert second['status'] == ('accepted' if completed else 'cleanup_required'), second
    assert len(env.native.calls) == 1
    assert not env.worker.requests
    if completed:
        _clear(env.broker)


def test_host_preview_and_schema_are_explicit_without_model_resolution(tmp_path, monkeypatch):
    from agent_rocko.mediated_application_services import _typed_request
    env = setup_task(tmp_path, monkeypatch)
    workloads = host_workflow(env, monkeypatch)
    preview = env.controller.preview_context(owner_capsule_id='owner', workloads=workloads)
    # Workload field name is asserted below from the public projection.
    rows = preview['workloads']
    row = next(r for r in rows if r['workload_id'] == 'edit')
    assert row['model_call'] is False and row['execution_kind'] == 'workspace_test'
    assert row['workspace_permission']['state'] == 'original_request_required'
    old = _typed_request('application.orchestrators.create_workflow', discovery_version=69)
    new = _typed_request('application.orchestrators.create_workflow', discovery_version=70)
    assert 'test_command' not in old['schema']['properties']['workloads']['items']['properties']
    assert 'test_command' in new['schema']['properties']['workloads']['items']['properties']
    _clear(env.broker)


def test_full_test_history_does_not_consume_original_attempt(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch)
    monkeypatch.setattr('agent_rocko.workspace_commands.MAX_RETAINED_RUNS', 0)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked'
    assert not env.native.calls
    assert not any(e.event_type == 'task.workspace.effect_reserved'
                   for e in env.auth._records(env.owner, 'task'))
    _clear(env.broker)


def test_a_run_owned_by_another_actor_cannot_be_adopted(tmp_path, monkeypatch):
    from agent_rocko import workflow_test_stage as stage
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch)
    original = stage.recorded_run
    def wrong_actor(fabric, experiment_id, run_id, command, actor, origin):
        value = original(fabric, experiment_id, run_id, command, actor, origin)
        if value is not None:
            connection = fabric.workspace_experiments._connect()
            try:
                row = connection.execute('SELECT request_json FROM workspace_command_runs WHERE run_id=?', (run_id,)).fetchone()
                request = json.loads(row[0]); request['actor'] = 'user'
                from agent_rocko.workspace_commands import _canonical_bytes
                connection.execute('UPDATE workspace_command_runs SET request_json=? WHERE run_id=?', (_canonical_bytes(request), run_id))
            finally:
                connection.close()
            return original(fabric, experiment_id, run_id, command, actor, origin)
        return value
    monkeypatch.setattr(stage, 'recorded_run', wrong_actor)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked'
    assert len(env.native.calls) == 1 and not env.reviewer.requests
    _clear(env.broker)


def test_repair_preserves_host_command_and_uses_new_round_identity():
    from agent_rocko.orchestration_workflow_plan import select_repairs
    from agent_rocko.orchestrator_fabric import OrchestratorFabric
    from agent_rocko.workflow_test_stage import run_identity
    source = dict(workload_id='code', capsule_id='worker', role='worker', routing_phase='operation.workspace-edit.worker',
                  prompt='Implement.', depends_on=[], max_output_tokens=2048)
    test = {**source, 'workload_id': 'tests', 'depends_on': ['code'], 'test_command': COMMAND}
    review = {**source, 'workload_id': 'review', 'capsule_id': 'reviewer', 'role': 'reviewer',
              'routing_phase': 'operation.repository-tool.reviewer', 'depends_on': ['code', 'tests']}
    originals = OrchestratorFabric._normalize_workload_specs([source, test, review])
    selected, _ = select_repairs(list(originals), {'review': {'blocking_findings': [
        dict(workload_id='code', kind='repairable', detail='Repair the implementation, then run tests.')]}})
    assert next(s for s in selected if s['workload_id'] == 'tests')['test_command'] == COMMAND
    assert run_identity('workflow-r0', 'tests') != run_identity('workflow-r1', 'tests')
    assert 'test_command' not in next(s for s in originals if s['workload_id'] == 'code')


def test_author_repair_runs_fresh_host_test_with_original_shared_permission(tmp_path, monkeypatch):
    import hashlib
    from agent_rocko.model_tool_contracts import ModelToolCall
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 2, 'max_runs': 2})
    host_workflow(env, monkeypatch, author=True,
                  verdict=lambda _: 'approved' if len(env.native.calls) == 2 else 'rejected')
    def author(request, **kwargs):
        step = len(env.worker.requests)
        assert 'application_workspaces_run_tests' not in {t.name for t in request.tools}
        if step % 2 == 0:
            previous = (env.root/'pyproject.toml').read_bytes()
            content = '[tool.test]\nvalue = ' + ('1' if step == 0 else '2') + '\n'
            call = ModelToolCall('edit-' + str(step), 'application_workspaces_write_file',
                dict(experiment_id='copy', path='pyproject.toml', content=content,
                     expected_sha256=hashlib.sha256(previous).hexdigest()))
            env.worker.responses.append(('', (call,)))
        else:
            env.worker.responses.append(('Implementation saved; independent host stage runs the granted test.', ()))
        return _ToolExecutor.execute(env.worker, request, **kwargs)
    monkeypatch.setattr(env.worker, 'execute', author)
    env.native.before_result = lambda: setattr(env.native, 'returncode', 1 if len(env.native.calls) == 1 else 0)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'accepted', result
    rounds = env.controller._journal('host-tests').snapshot()['rounds']
    assert len(rounds) == 2 and len(env.native.calls) == 2
    tests = [verified_result(env.fabric, env.fabric._operation_outputs(r['operation_id'])['tests']) for r in rounds]
    assert tests[0]['state'] == 'failed' and tests[1]['state'] == 'completed'
    assert tests[0]['run_id'] != tests[1]['run_id']
    assert tests[0]['source_sha256'] != tests[1]['source_sha256']
    uses = [e for e in env.auth._records(env.owner, 'task') if e.event_type == 'task.workspace.effect_reserved']
    assert sum(e.payload['effect'] == 'run' for e in uses) == 2
    assert sum(e.payload['effect'] == 'write' for e in uses) == 2
    _clear(env.broker)


def test_host_command_rejects_outside_original_grant_before_any_execution(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    with pytest.raises(PermissionError, match='original workspace grant'):
        host_workflow(env, monkeypatch, command={**COMMAND, 'arguments': ['-c', 'print("different")']})
    assert not env.worker.requests and not env.reviewer.requests
    _clear(env.broker)


def test_author_cannot_spend_attempt_assigned_to_dependent_host_test(tmp_path, monkeypatch):
    from agent_rocko.model_tool_contracts import ModelToolCall
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch, author=True)
    def author(request, **kwargs):
        if not env.worker.requests and any(t.name == 'application_workspaces_run_tests' for t in request.tools):
            env.worker.responses.append(('', (ModelToolCall('unneeded-author-test',
                'application_workspaces_run_tests', dict(experiment_id='copy', run_id='author-tests', **COMMAND)),)))
        else:
            env.worker.responses.append(('Implementation ready for the automatic test stage.', ()))
        return _ToolExecutor.execute(env.worker, request, **kwargs)
    monkeypatch.setattr(env.worker, 'execute', author)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'accepted', result
    assert len(env.native.calls) == 1
    operation = env.controller._journal('host-tests').snapshot()['rounds'][0]['operation_id']
    receipt = verified_result(env.fabric, env.fabric._operation_outputs(operation)['tests'])
    assert receipt['run_id'] != 'author-tests'
    _clear(env.broker)


def test_host_author_preview_discovery_and_legacy_catalogs_agree(tmp_path, monkeypatch):
    from dataclasses import replace
    import time
    from agent_rocko.mediated_tool_contracts import MediatedToolContext, MediatedToolPermissionDenied
    env = setup_task(tmp_path, monkeypatch)
    workloads = host_workflow(env, monkeypatch, author=True)
    capsule = env.fabric._retained_capsule('worker')
    binding = env.fabric._recursive_routing_binding(capsule, 'operation.workspace-edit.worker', 'worker', provider=env.worker)
    config = env.controller._journal('host-tests').snapshot()['config']
    grant = env.auth.assignment_context('worker', config['original_request'])
    for version, scheduled in [('2.94.0', True), ('2.95.0', False), ('2.95.0', True)]:
        selected = replace(binding, policy_version=version)
        registry, manifest = env.fabric._recursive_tool_manifest(capsule, selected,
            workspace_task=grant, host_test_scheduled=scheduled)
        context = MediatedToolContext(workspace_root=tmp_path, operation_id='op', workload_id='edit',
            invocation_id='lookup', lease_id='lease', fencing_token=1, started_at_ns=time.time_ns(), routing_binding=selected)
        hidden = version == '2.95.0' and scheduled
        ids = {t['tool_id'] for t in manifest['tools']}
        assert ('application.workspaces.run_tests' not in ids) == hidden
        if hidden:
            with pytest.raises(MediatedToolPermissionDenied):
                registry.model_schema('application.workspaces.run_tests', selected)
            with pytest.raises(LookupError, match='No tool schema is available'):
                registry._entries['tool.schema'].handler(context, {'tool_id': 'application.workspaces.run_tests'})
            page = registry._entries['tool.catalog_page'].handler(context, {'query':'run_tests', 'limit':16})
            assert 'application.workspaces.run_tests' not in {t['tool_id'] for t in page['tools']}
            assert page['catalog_sha256'] == registry.catalog_sha256
            assert 'application.workspaces.write_file' in ids
            expected_count = len(ids - {'tool.schema','tool.catalog_page'})
        else:
            _, ordinary = env.fabric._recursive_tool_manifest(capsule, selected, workspace_task=grant)
            assert manifest == ordinary
    preview = env.controller._validate_initial_context(config, preview=True)
    author = next(r for r in preview if r['workload_id']=='edit')
    assert author['tool_access']['mediated_tool_count'] == expected_count
    assert author['tool_access']['test_execution'] == 'dependent_host_stage'
    assert next(r for r in preview if r['workload_id']=='tests')['model_call'] is False
    # Planning without an original grant still identifies host ownership of testing.
    preview = env.controller.preview_context(owner_capsule_id='owner', workloads=workloads)
    assert next(r for r in preview['workloads'] if r['workload_id']=='edit')['tool_access']['test_execution'] == 'dependent_host_stage'
    assert not env.native.calls and len(env.auth._records(env.owner,'task')) == 1
    _clear(env.broker)


def test_host_test_ownership_follows_dependencies_not_other_branches():
    from agent_rocko.workflow_test_stage import has_dependent_host_test
    def worker(name, deps=(), **extra):
        return dict(workload_id=name, depends_on=list(deps), role='worker', **extra)
    source = worker('source')
    integration = worker('integration', ['source'])
    host = worker('host', ['integration'], test_command=COMMAND)
    unrelated = worker('other')
    reviewer = dict(workload_id='review', depends_on=['host','source','integration','other'], role='reviewer')
    plan = [source,integration,host,unrelated,reviewer]
    assert [has_dependent_host_test(s,plan) for s in plan] == [True,True,False,False,False]
    assert not has_dependent_host_test(source,[source,integration,unrelated,reviewer])


def _author_edits(env, monkeypatch):
    """The worker writes pyproject.toml once per round, then says it is done."""
    import hashlib
    def author(request, **kwargs):
        step = len(env.worker.requests)
        if step % 2 == 0:
            previous = (env.root/'pyproject.toml').read_bytes()
            env.worker.responses.append(('', (ModelToolCall('edit-' + str(step), 'application_workspaces_write_file',
                dict(experiment_id='copy', path='pyproject.toml', content='[tool.test]\nvalue = ' + str(step) + '\n',
                     expected_sha256=hashlib.sha256(previous).hexdigest())),)))
        else:
            env.worker.responses.append(('Saved; the host test runs next.', ()))
        return _ToolExecutor.execute(env.worker, request, **kwargs)
    monkeypatch.setattr(env.worker, 'execute', author)


# The command names a file in the starting copy that the worker never changes (the floor's kept file).
KEPT_FILE = 'src/agent_rocko/__init__.py'
KEPT = {'runtime': 'python', 'arguments': ['-c', 'print("test fixture")', KEPT_FILE], 'timeout_seconds': 5}


def _fast_env(tmp_path, monkeypatch, command=KEPT):
    monkeypatch.delenv('AR_HARNESS_FAST_PATH', raising=False)
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'commands': [command], 'max_writes': 2, 'max_runs': 2},
                     seed_paths=(KEPT_FILE,))
    workloads = host_workflow(env, monkeypatch, command=command, author=True, reviewer=False)
    assert not any(row['role'] == 'reviewer' for row in workloads)
    _author_edits(env, monkeypatch)
    return env


def test_a_small_change_with_no_reviewer_is_accepted_on_its_own_passing_test(tmp_path, monkeypatch):
    # Source196, the fast path: one editing worker and its host test, no reviewer.
    env = _fast_env(tmp_path, monkeypatch)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert (result['status'], result['reason']) == ('accepted', 'host_test_accepted_unreviewed'), result
    assert len(env.native.calls) == 1 and not env.reviewer.requests
    assert (env.root/'pyproject.toml').read_text() == '[tool.test]\nvalue = 0\n'
    _clear(env.broker)


def test_the_worker_is_told_which_test_the_host_runs_after_it(tmp_path, monkeypatch):
    # Source200: the assignment carries the plan's own test command as data, so the worker need not hunt for it.
    env = _fast_env(tmp_path, monkeypatch)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'accepted', result
    texts = [m.content for r in env.worker.requests for m in r.messages
             if isinstance(m.content, str) and '{"assignment"' in m.content]
    assert texts
    for text in texts:
        payload, _ = json.JSONDecoder().raw_decode(text, text.index('{"assignment"'))
        assert payload['host_tests_after_you'] == [{'workload_id': 'tests', 'test_command': KEPT}]
        assert 'the host runs on this copy after you finish' in text
    _clear(env.broker)


def test_only_the_workers_a_test_stage_checks_are_told_about_it():
    from agent_rocko.orchestration_workflow_plan import evidence_prompt, make_context
    def spec(workload_id, depends_on=(), **extra):
        return dict(workload_id=workload_id, capsule_id='worker', role='worker',
                    routing_phase='operation.workspace-edit.worker', prompt='Do the work.',
                    depends_on=list(depends_on), max_output_tokens=100, **extra)
    plan = [spec('edit'), spec('other'), spec('tests', ['edit'], test_command=KEPT)]
    context = make_context('told', 0, plan, {}, [])
    def told(workload_id):
        text, _ = evidence_prompt(next(row for row in plan if row['workload_id'] == workload_id), {}, context,
                                  read_artifact=None)
        return json.JSONDecoder().raw_decode(text, text.index('{"assignment"'))[0].get('host_tests_after_you')
    assert told('edit') == [{'workload_id': 'tests', 'test_command': KEPT}]
    assert told('other') is None


def test_a_failed_test_on_the_fast_path_goes_back_to_the_worker(tmp_path, monkeypatch):
    env = _fast_env(tmp_path, monkeypatch)
    env.native.before_result = lambda: setattr(env.native, 'returncode', 1 if len(env.native.calls) == 1 else 0)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert (result['status'], result['reason']) == ('accepted', 'host_test_accepted_unreviewed'), result
    rounds = env.controller._journal('host-tests').snapshot()['rounds']
    assert len(rounds) == 2 and len(env.native.calls) == 2 and not env.reviewer.requests
    _clear(env.broker)


@pytest.mark.parametrize('case', ['setting_off', 'grew', 'changed_after_test', 'no_kept_test', 'named_file_changed'])
def test_the_fast_path_refuses_what_it_cannot_vouch_for(tmp_path, monkeypatch, case):
    # no_kept_test: the command names no file from the starting copy, so its pass proves nothing the worker didn't write.
    # named_file_changed: the command names pyproject.toml, which the worker rewrites.
    command = {'no_kept_test': COMMAND, 'named_file_changed': {**KEPT, 'arguments': ['-c', 'print(1)', 'pyproject.toml']}}
    env = _fast_env(tmp_path, monkeypatch, command=command.get(case, KEPT))
    if case == 'setting_off':
        monkeypatch.setenv('AR_HARNESS_FAST_PATH', '0')  # Turned off after the workflow was created.
    elif case == 'grew':
        monkeypatch.setattr('agent_rocko.workflow_test_stage.FAST_PATH_MAX_FILES', 0)
    elif case == 'changed_after_test':
        import agent_rocko.workflow_test_stage as stage
        check = stage.fast_path
        def edited_after_the_test(*args, **kwargs):
            (env.root/'pyproject.toml').write_text('[tool.test]\nvalue = "changed after its test"\n')
            return check(*args, **kwargs)
        monkeypatch.setattr(stage, 'fast_path', edited_after_the_test)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    # Off after creation (the setting applies on restart): the next round's operation is refused like any other plan.
    expected = {'setting_off': 'operation_creation_failed:ValueError:operation requires worker and independent reviewer',
                'grew': 'fast_path_grew:1 files',
                'changed_after_test': 'fast_path_test_stale:tests',
                'no_kept_test': 'fast_path_test_unproven:tests runs no test file',
                'named_file_changed': 'fast_path_test_unproven:tests runs no test file'}[case]
    assert result['status'] == 'blocked' and result['reason'].startswith(expected), result['reason']
    # Off: the first round's operation is refused before its test runs.
    assert len(env.native.calls) == (0 if case == 'setting_off' else 1) and not env.reviewer.requests
    _clear(env.broker)


@pytest.mark.parametrize('shape', ['two_editors', 'no_test', 'test_not_after_the_editor'])
def test_only_one_editor_with_its_own_test_takes_the_fast_path(monkeypatch, shape):
    from agent_rocko.workflow_test_stage import fast_path, fast_path_shape
    monkeypatch.delenv('AR_HARNESS_FAST_PATH', raising=False)
    edit = lambda wid, deps=(): dict(workload_id=wid, role='worker', routing_phase='operation.workspace-edit.worker',
                                     depends_on=list(deps))
    test = lambda wid, deps: {**edit(wid, deps), 'test_command': COMMAND}
    plan = {'two_editors': [edit('a'), edit('b'), test('t', ['a'])],  # The second editor's work is never tested.
            'no_test': [edit('a'), edit('b', ['a'])],
            'test_not_after_the_editor': [edit('a'), test('t', [])]}[shape]
    assert fast_path_shape([edit('a'), test('t', ['a'])])  # The one shape that may skip the reviewer.
    # These plans never reach the fabric: the shape alone says the reviewer is still required.
    assert fast_path(None, plan, {}) == 'required_review_coverage_missing'


@pytest.mark.parametrize('arguments,kept,runs', [
    (['src/test_wordcount.py'], {'src/test_wordcount.py', 'src/wordcount.py'}, True),
    (['src/test_wordcount.py'], {'src/wordcount.py'}, False),  # The worker changed or added the test.
    (['-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_doc*.py'], {'tests/test_doc_links.py'}, True),
    (['-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_doc*.py'], {'tests/test_other.py'}, False),
    (['-m', 'pytest', '.'], {'pkg/tests/test_core.py'}, True),
    (['-c', 'pytest -q tests'], {'tests/test_core.py'}, True),
    (['-c', 'print("ok")'], {'tests/test_core.py'}, False),
])
def test_the_fast_path_gate_must_be_a_test_that_was_there_before(arguments, kept, runs):
    from agent_rocko.workflow_test_stage import runs_kept_test
    assert runs_kept_test({'runtime': 'python', 'arguments': arguments}, kept) is runs


@pytest.mark.parametrize('case', ['small', 'grew', 'no_kept_test', 'setting_off'])
def test_a_planned_review_waits_and_is_skipped_only_when_the_fast_path_check_passes(tmp_path, monkeypatch, case):
    # Source199: the plan has a reviewer. A small change with a kept, passing test never starts it; anything else
    # gets its review, and with the setting off the review runs in the first round as planned.
    monkeypatch.delenv('AR_HARNESS_FAST_PATH', raising=False)
    if case == 'setting_off':
        monkeypatch.setenv('AR_HARNESS_FAST_PATH', '0')
    command = COMMAND if case == 'no_kept_test' else KEPT
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'commands': [command], 'max_writes': 2, 'max_runs': 2},
                     seed_paths=(KEPT_FILE,))
    workloads = host_workflow(env, monkeypatch, command=command, author=True)
    assert any(row['role'] == 'reviewer' for row in workloads)
    _author_edits(env, monkeypatch)
    if case == 'grew':
        monkeypatch.setattr('agent_rocko.workflow_test_stage.FAST_PATH_MAX_FILES', 0)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    rounds = env.controller._journal('host-tests').snapshot()['rounds']
    first = {row['role'] for row in rounds[0]['workloads']}
    assert len(env.native.calls) == 1, result['reason']
    if case == 'small':
        assert (result['status'], result['reason']) == ('accepted', 'host_test_accepted_unreviewed'), result['reason']
        assert not env.reviewer.requests and len(rounds) == 1 and first == {'worker'}
    elif case == 'setting_off':
        assert (result['status'], result['reason']) == ('accepted', 'reviews_accepted'), result['reason']
        assert env.reviewer.requests and len(rounds) == 1 and first == {'worker', 'reviewer'}
    else:
        assert (result['status'], result['reason']) == ('accepted', 'reviews_accepted'), result['reason']
        assert env.reviewer.requests and len(rounds) == 2 and first == {'worker'}
        assert {row['role'] for row in rounds[1]['workloads']} == {'reviewer'}
    _clear(env.broker)


def test_round_zero_may_leave_out_only_the_waiting_reviewers(tmp_path, monkeypatch):
    # Source199: the fabric's round-zero rule widens for held-back reviewers only. Round 0 below has the fast path's
    # shape (the editor and one test stage) but also leaves out the plan's second test stage, so it is refused.
    import time
    from agent_rocko.orchestration_workflow_plan import make_context
    monkeypatch.delenv('AR_HARNESS_FAST_PATH', raising=False)
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'commands': [KEPT], 'max_writes': 2, 'max_runs': 2},
                     seed_paths=(KEPT_FILE,))
    host_workflow(env, monkeypatch, command=KEPT, author=True, second_test=True)
    journal = env.controller._journal('host-tests')
    config = journal.snapshot()['config']
    first = [row for row in config['original_workloads'] if row['workload_id'] in ('edit', 'tests')]
    journal.prepare_round(0, first, make_context('host-tests', 0, config['original_workloads'], {}, [],
        original_request=config.get('original_request'), context_version=config.get('context_version')),
        created_at_ns=time.time_ns())
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked' and 'round zero requires full review' in result['reason'], result['reason']
    assert not env.worker.requests and not env.native.calls
    _clear(env.broker)


def test_a_failed_test_while_the_review_waits_is_repaired_with_the_review(tmp_path, monkeypatch):
    monkeypatch.delenv('AR_HARNESS_FAST_PATH', raising=False)
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'commands': [KEPT], 'max_writes': 2, 'max_runs': 2},
                     seed_paths=(KEPT_FILE,))
    host_workflow(env, monkeypatch, command=KEPT, author=True,
                  verdict=lambda _: 'approved' if len(env.native.calls) == 2 else 'rejected')
    _author_edits(env, monkeypatch)
    env.native.before_result = lambda: setattr(env.native, 'returncode', 1 if len(env.native.calls) == 1 else 0)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    rounds = env.controller._journal('host-tests').snapshot()['rounds']
    assert (result['status'], result['reason']) == ('accepted', 'reviews_accepted'), result['reason']
    assert len(rounds) == 2 and 'reviewer' in {row['role'] for row in rounds[1]['workloads']} and env.reviewer.requests
    _clear(env.broker)


def test_with_the_setting_off_a_plan_without_a_reviewer_is_refused_at_creation(tmp_path, monkeypatch):
    monkeypatch.setenv('AR_HARNESS_FAST_PATH', '0')
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 2, 'max_runs': 2})
    with pytest.raises(ValueError, match='independent reviewer'):
        host_workflow(env, monkeypatch, author=True, reviewer=False)
    assert not env.worker.requests and not env.native.calls
    _clear(env.broker)


def test_exhausted_original_test_allowance_is_precise_and_never_reexecuted(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    # Another ordinary branch legitimately spends the one shared original run.
    prior = env.controller.run(workflow_id='workspace-task', run_id='consume-original')
    assert prior['status'] == 'accepted', prior
    assert len(env.native.calls) == 1
    records_before = list(env.auth._records(env.owner, 'task'))
    host_workflow(env, monkeypatch)
    result = env.controller.run(workflow_id='host-tests', run_id='refuse-exhausted')
    assert result['status'] == 'blocked', result
    op = env.controller._journal('host-tests').snapshot()['rounds'][0]['operation_id']
    authority = env.fabric._operation_authority(op)
    state = next(row for row in authority.snapshot().workloads if row.workload_id == 'edit')
    assert state.failure_reason == 'host_test_original_run_allowance_exhausted'
    assert len(env.native.calls) == 1
    assert list(env.auth._records(env.owner, 'task')) == records_before
    connection = env.fabric.workspace_experiments._connect()
    try:
        runs = connection.execute('SELECT run_id FROM workspace_command_runs').fetchall()
    finally:
        connection.close()
    assert len(runs) == 1
    assert not env.fabric._operation_outputs(op)
    events = env.fabric.event_store.read_stream(authority.stream_id)
    assert not any(e.event_type == 'mediated_tool.prepared' for e in events)
    _clear(env.broker)
