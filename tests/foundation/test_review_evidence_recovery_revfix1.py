"""revfix1: an approval refused because changed files were not read in full is a failed reviewer attempt.

Through the real workflow controller with the stand-in fabric: the attempt fails with review_evidence_incomplete and
its row, recovery retries it on a paid or unlabelled route or backs it up from a free one, the next attempt is told
which files, reads them and approves, and the workflow is accepted. A page that stops early says so."""
import json

from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.harness_event_store import operation_stream_id
from .test_task_workspace_authorization import setup_task, Adapter
from .test_orchestration_workflow import _payload
from .test_orchestration_workflow_runtime import _clear
from .test_orchestrator_fabric import _ToolExecutor
from .test_workflow_failure_recovery import _policy

NOTE = 'not accepted because these files were not read in full: pyproject.toml'


def _reviewer(env, adapter, *, partial):
    """Each attempt reads pyproject.toml (the first attempts in `partial` read only line 1) and then approves."""
    attempts = []

    def execute(request, **kwargs):
        document = _payload(request)
        tool_results = [m for m in request.messages if m.role == 'tool']
        if not tool_results:
            attempts.append('\n'.join(m.content for m in request.messages if isinstance(m.content, str)))
            args = {'experiment_id': 'copy', 'path': 'pyproject.toml'}
            if len(attempts) in partial:
                args.update(start_line=1, line_count=1)
            adapter.responses.append(('', (ModelToolCall(f'read-{id(adapter)}-{len(attempts)}',
                                                         'application_workspaces_file', args),)))
        else:
            adapter.seen.append(json.loads(tool_results[-1].content))
            adapter.responses.append((json.dumps({'schema_version': 2, 'plan_sha256': document['plan_sha256'],
                'verdict': 'approved', 'summary': 'Read the changed file.',
                'evidence_sha256': [d['artifact_sha256'] for d in document['dependencies']],
                'blocking_findings': [], 'suggested_tasks': []}), ()))
        return _ToolExecutor.execute(adapter, request, **kwargs)
    adapter.execute = execute
    return attempts


def _routes(env, labels):
    resolver = env.fabric.model_route_execution_resolver
    for adapter in resolver.executors.values():
        adapter.native_tool_owner, adapter.host_only_exchange, adapter.context_tokens = False, True, 32768
    resolver.configured_model_routes = lambda: [
        {'route_ref': ref, 'provider_id': ex.route.provider_id, 'model': ex.route.model, 'privacy': 'local',
         'context_tokens': 32768, 'supported_roles': ['worker', 'reviewer'],
         **({'usage_policy': labels[ref]} if ref in labels else {})} for ref, ex in resolver.executors.items()]
    resolver.route_statuses = lambda: [{'route_ref': ref, 'published': True, 'available_capacity': 2,
                                        'active_health': None} for ref in resolver.executors]


def _rows(env, monkeypatch):
    rows = []
    emit = env.fabric.operation_log.emit
    monkeypatch.setattr(env.fabric.operation_log, 'emit',
                        lambda **row: rows.append(row) or emit(**row))
    return rows


def _run(env, recovery):
    original = env.controller._journal('workspace-task').snapshot()['config']
    env.controller.create(workflow_id='scoped', owner_capsule_id='owner',
        workloads=original['original_workloads'],
        policy={'max_workers': 1, 'max_repair_rounds': 1, 'file_scopes': {'edit': ['pyproject.toml']},
                'failure_recovery': recovery},
        command_id='create-scoped', _continuation={'origin': original['original_request']['origin']})
    return env.controller.run(workflow_id='scoped', run_id='run-scoped')


def _failed_record(env, result):
    capsule = next(c for c in env.fabric.agent_graph.snapshot().capsules if c.capsule_id == 'reviewer')
    events = env.fabric.event_store.read_stream(operation_stream_id(capsule.session, result['rounds'][0]['operation_id']))
    return [e.payload for e in events if e.event_type == 'recursive.model.failed']


def _refused_row(rows):
    refused = [r for r in rows if r['event_type'] == 'orchestrator.review.evidence_incomplete']
    assert len(refused) == 1, refused
    details = refused[0]['details']
    assert details['code'] == 'review_evidence_incomplete' and details['unread_count'] == 1
    assert details['paths'] == ['pyproject.toml'] and details['route_kind'] == 'hosted'
    assert refused[0]['correlation']['workload_id'] == 'review'
    assert refused[0]['correlation']['workflow_id'] == 'scoped'


def test_paid_route_partial_read_approval_is_retried_told_why_and_accepted(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    _routes(env, {})
    rows = _rows(env, monkeypatch)
    attempts = _reviewer(env, env.reviewer, partial={1})
    result = _run(env, _policy(privacy='local_only'))
    assert result['status'] == 'accepted', result.get('reason', result)
    decision, = result['rounds'][1]['recovery']['decisions']
    assert decision['code'] == 'review_evidence_incomplete' and decision['action'] == 'retry'
    assert decision['to_capsule_id'] == 'reviewer'
    failed, = _failed_record(env, result)
    assert failed['error_code'] == 'review_evidence_incomplete' and failed['unread_paths'] == ['pyproject.toml']
    assert failed['provider_failure']['code'] == 'review_evidence_incomplete'
    _refused_row(rows)
    assert len(attempts) == 2 and NOTE not in attempts[0] and NOTE in attempts[1]
    # The first, partial page said that more lines follow and how to read on.
    page = env.reviewer.seen[0]['result']['result']
    assert page['full_content'] is False and page['more'] == 'Lines 1-1 of 2 shown; 1 more lines follow. Read on with start_line=2.'
    assert 'more' not in env.reviewer.seen[1]['result']['result']
    assert len(env.native.calls) == 1  # The worker's work stands; only the reviewer ran again.
    _clear(env.broker)


def test_free_route_is_not_retried_and_its_backup_is_told_why_and_accepted(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    from dataclasses import replace
    backup = Adapter('reviewer')
    backup.route = replace(backup.route, provider_id='fixture.backup-reviewer', model='backup-model')
    env.fabric.model_route_execution_resolver.executors['model-route:review-backup'] = backup
    env.fabric.create_capsule(capsule_id='review-backup', parent_capsule_id='owner', capsule_kind='reviewer',
        origin='delegated', name='review-backup', objective='Review.', isolation_level='logical', project_ids=[],
        capability_ids=['workspaces.read'], can_create_children=False, max_descendant_depth=0,
        command_id='create-review-backup', model_route_ref='model-route:review-backup')
    _routes(env, {'model-route:reviewer': 'free_tier'})
    rows = _rows(env, monkeypatch)
    first = _reviewer(env, env.reviewer, partial={1, 2})
    second = _reviewer(env, backup, partial=set())
    result = _run(env, _policy(privacy='local_only', fallback_capsules={'review': ['review-backup']}))
    assert result['status'] == 'accepted', result.get('reason', result)
    decision, = result['rounds'][1]['recovery']['decisions']
    assert decision['code'] == 'review_evidence_incomplete' and decision['action'] == 'fallback'
    assert decision['to_capsule_id'] == 'review-backup'
    assert len(first) == 1  # The user's rule: a free route is backed up, never retried.
    assert len(second) == 1 and NOTE in second[0]
    _refused_row(rows)
    _clear(env.broker)


def test_a_full_read_approval_writes_no_refusal_and_needs_no_recovery(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    _routes(env, {})
    rows = _rows(env, monkeypatch)
    attempts = _reviewer(env, env.reviewer, partial=set())
    result = _run(env, _policy(privacy='local_only'))
    assert result['status'] == 'accepted', result.get('reason', result)
    assert len(result['rounds']) == 1 and len(attempts) == 1 and NOTE not in attempts[0]
    assert not [r for r in rows if r['event_type'] == 'orchestrator.review.evidence_incomplete']
    _clear(env.broker)


def test_an_integrity_refusal_is_not_turned_into_a_retry(tmp_path, monkeypatch):
    # A refusal that is not "files not read in full" stays with the check after the call, as before: blocked.
    env = setup_task(tmp_path, monkeypatch)
    _routes(env, {})
    rows = _rows(env, monkeypatch)
    attempts = _reviewer(env, env.reviewer, partial=set())
    from agent_rocko import workflow_workspace_review as review
    def lost(*args, **kwargs):
        raise ValueError('source review lost its original workspace grant')
    monkeypatch.setattr(review, 'validate_approval', lost)
    result = _run(env, _policy(privacy='local_only'))
    assert result['status'] == 'blocked' and len(attempts) == 1 and len(result['rounds']) == 1
    assert not [r for r in rows if r['event_type'] == 'orchestrator.review.evidence_incomplete']
    _clear(env.broker)

