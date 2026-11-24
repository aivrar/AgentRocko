"""Exact native project data survives delegation; prose cannot stand in for it."""
import hashlib
import json
import time
from copy import deepcopy
from dataclasses import replace

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, operation_stream_id
from agent_rocko.mediated_tool_contracts import MediatedToolInvocation
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_plan import canonical_bytes, evidence_prompt, make_context
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.workflow_project_evidence import capture, read_result, verify
from .test_orchestration_workflow import _Scenario
from .test_workflow_completion_delivery import _execution_context
from .test_orchestration_workflow_services import READ, MANAGE, _registry, _invoke, _ok, _plain


SELECTED = dict(project={'name': 'Exact project'}, revision=3, change_token='named:fixture-token')


def test_native_preview_identifies_the_creation_wrapper_that_accepts_its_field(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    scenario._native_runtime = runtime
    registry = _registry(scenario, runtime)
    def check(context):
        _record(scenario, context)
        ordinary = _plain(_ok(_invoke(registry, READ, dict(action='workload_context',
            owner_capsule_id='rocko', workloads=scenario.workloads), context)))
        assert 'project_evidence_creation' not in ordinary
        preview = _plain(_ok(_invoke(registry, READ, dict(action='workload_context',
            owner_capsule_id='rocko', workloads=scenario.workloads, project_evidence=SELECTED), context)))
        creation = preview['project_evidence_creation']
        assert creation['tool_id'] == 'application.orchestrators.create_workflow'
        assert creation['argument_field'] is None
        assert creation['action'] == 'create_workflow'
        assert creation['project_evidence'] == SELECTED
        payload = dict(action=creation['action'], workflow_id=scenario.workflow_id,
            owner_capsule_id='rocko', workloads=scenario.workloads, command_id='preview-guided-create',
            project_evidence=creation['project_evidence'])
        _ok(_invoke(registry, MANAGE, payload, context))
        assert scenario.controller.read(scenario.workflow_id)['status'] == 'ready'
        assert not scenario.worker.requests and not scenario.reviewer.requests
    _calling(scenario, monkeypatch, check)


def _record(scenario, context, *, action='load', status='succeeded', corrupt=None, suffix='one'):
    """Host fixture publishes authentic-format H2 events inside a real active H3 chat."""
    fabric = scenario.fabric
    authority = fabric._operation_authority(context.operation_id)
    graph = authority.snapshot()
    workload, = graph.workloads
    inv = MediatedToolInvocation('project-load-' + suffix, context.operation_id, workload.workload_id,
        workload.attempt, 'application.vme.projects.observe', '1.0.0',
        {'payload_json': json.dumps({'action': action, 'project': SELECTED['project']})},
        'a' * 64, 'orchestrator.main', ('vme-media-observer',), workload.lease_id,
        workload.fencing_token, time.time_ns())
    record = dict(ok=True, status=200, capability_id='vme.projects', result=dict(
        project={'clips': [{'kind': 'text', 'text': '灯 ' + str(i)} for i in range(10)]},
        revision=SELECTED['revision'], change_token=SELECTED['change_token']))
    artifact = fabric.artifact_store.put_bytes(canonical_bytes(record),
        media_type='application/vnd.agent-rocko.mediated-tool-result+json')
    prepared = dict(approval_id=None, catalog_sha256='b' * 64, decision='allow',
        definition_sha256='c' * 64, invocation=inv.as_dict(), invocation_sha256=inv.invocation_sha256,
        routing_receipt_sha256=inv.routing_receipt_sha256, schema_version=inv.schema_version)
    stream = operation_stream_id(authority.session, context.operation_id)
    common = dict(stream_id=stream, stream_kind='operation', session=authority.session,
        operation_id=context.operation_id, correlation_id=MediatedToolExecutor._correlation_id(inv.invocation_id))
    event, = fabric.event_store.append_command(command_id='prepared-' + suffix, command=prepared,
        events=(HarnessEventSpec('mediated_tool.prepared', prepared),), **common)
    terminal = dict(approval_id=None, catalog_sha256='b' * 64, completed_at_ns=time.time_ns(),
        decision='allow', definition_sha256='c' * 64, error_code=None, fencing_token=inv.fencing_token,
        invocation_sha256=inv.invocation_sha256, lease_id=inv.lease_id, operation_id=inv.operation_id,
        prepared_event_hash=event.event_hash, result_artifact=artifact.as_dict(),
        routing_receipt_sha256=inv.routing_receipt_sha256, schema_version=inv.schema_version,
        started_at_ns=inv.created_at_ns, status=status, workload_attempt=inv.workload_attempt,
        workload_id=inv.workload_id)
    if corrupt:
        terminal.update(corrupt)
    fabric.event_store.append_command(command_id='terminal-' + suffix, command=terminal,
        events=(HarnessEventSpec('mediated_tool.' + status, terminal),), **common)
    return record, artifact


def _calling(scenario, monkeypatch, callback):
    runtime = getattr(scenario, '_native_runtime', None) or BoundedWorkflowRuntime(scenario.controller)
    scenario.fabric.reconcile_capabilities(_registry(scenario, runtime), refresh_source=False)
    for spec in scenario.workloads:
        scenario.fabric.grant_visibility(grant_id='owner-' + spec['workload_id'],
            subject_capsule_id=spec['capsule_id'], grantee_kind='capsule', grantee_id='rocko',
            scope_kind='capsule', scope_id=spec['capsule_id'], permissions=('read_content',),
            expires_at_ns=None, command_id='share-' + spec['workload_id'])
    original = scenario.bootstrap_worker.execute
    def execute(request, **kwargs):
        context = _execution_context(scenario, request)
        context = replace(context, principal=replace(context.principal,
            scopes=('orchestrators:read', 'orchestrators:manage')))
        callback(context)
        return original(request, **kwargs)
    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', execute)
    scenario.fabric.chat(capsule_id='rocko', request_id='native-evidence-owner-task',
        prompt='Check the actual saved project, not a summary.')
    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', original)


def test_actual_prepared_inputs_contain_native_ten_and_review_rejects_false_eleven(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.worker.context_tokens = 16384
    runtime = BoundedWorkflowRuntime(scenario.controller)
    scenario._native_runtime = runtime
    registry = _registry(scenario, runtime)
    saved = {}
    def build(context):
        saved['record'], saved['artifact'] = _record(scenario, context)
        without = _plain(_ok(_invoke(registry, READ, dict(action='workload_context',
            owner_capsule_id='rocko', workloads=scenario.workloads), context)))
        preview = _plain(_ok(_invoke(registry, READ, dict(action='workload_context',
            owner_capsule_id='rocko', workloads=scenario.workloads, project_evidence=SELECTED), context)))
        saved['preview'] = preview
        selected_row = next(row for row in preview['workloads'] if row['workload_id'] == 'wa')
        plain_row = next(row for row in without['workloads'] if row['workload_id'] == 'wa')
        assert selected_row['minimum_input_tokens'] > plain_row['minimum_input_tokens']
        payload = dict(action='create_workflow', workflow_id=scenario.workflow_id,
            owner_capsule_id='rocko', workloads=scenario.workloads,
            policy={'max_repair_rounds': 0}, command_id='native-create',
            project_evidence=SELECTED)
        _ok(_invoke(registry, MANAGE, payload, context))
        _ok(_invoke(registry, MANAGE, payload, context))  # Exact replay, no reread or dispatch.
        config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
        assert preview['project_evidence'] == config['project_evidence']
    _calling(scenario, monkeypatch, build)
    assert not scenario.worker.requests and not scenario.reviewer.requests
    scenario.worker.reply = lambda doc: json.dumps({'worker': doc['assignment']['workload_id'], 'caption_count': 11})
    def reject(doc):
        native = doc['native_project']
        assert native['record'] == saved['record']
        assert len(native['record']['result']['project']['clips']) == 10
        assert json.loads(doc['dependencies'][0]['output'])['caption_count'] == 11
        return json.dumps(dict(schema_version=2, plan_sha256=doc['plan_sha256'], verdict='rejected',
            summary='Native project has ten; worker falsely claims eleven.',
            evidence_sha256=[doc['dependencies'][0]['artifact_sha256'], native['reference']['artifact']['sha256']],
            blocking_findings=[dict(workload_id=doc['assignment']['depends_on'][0], kind='repairable',
                detail='Correct eleven to the native ten captions.')], suggested_tasks=[]))
    scenario.reviewer.reply = reject
    # Reopen after the source chat finishes: its lease is expired/released, not renewed.
    reopened = OrchestrationWorkflowController(scenario.fabric)
    reopened.delivery_journal = runtime.delivery.journal
    outcome = reopened.run(workflow_id=scenario.workflow_id, run_id='exact-project-run')
    assert outcome['status'] == 'blocked', outcome
    assert outcome['reason'] == 'repair_budget_exhausted'
    for doc in scenario.worker.payloads + scenario.reviewer.payloads:
        assert doc['native_project']['record'] == saved['record']
        assert doc['native_project']['reference']['artifact'] == saved['artifact'].as_dict()
    request = scenario.worker.requests[0]
    # Preview asks for streaming; execution's adapter is non-streaming. Compare
    # the same wire option so the one-byte bool difference cannot skew rounding.
    estimated = estimate_http_context_tokens(encode_http_model_request(scenario.worker.route, replace(request, stream=True)),
        request.max_output_tokens) - request.max_output_tokens
    row = next(row for row in saved['preview']['workloads'] if row['workload_id'] == 'wa')
    assert estimated == row['minimum_input_tokens']
    before = reopened._journal(scenario.workflow_id).snapshot()
    reopened.run(workflow_id=scenario.workflow_id, run_id='exact-project-run')
    assert reopened._journal(scenario.workflow_id).snapshot() == before


@pytest.mark.parametrize('case', ['foreign-owner', 'wrong-fence', 'wrong-task', 'wrong-action',
    'failed', 'receipt-hash', 'receipt-workload', 'newer-failed', 'missing', 'wrong-revision'])
def test_capture_refuses_unproven_or_different_native_reads(tmp_path, monkeypatch, case):
    scenario = _Scenario(tmp_path, mode='approved')
    def check(context):
        if case != 'missing':
            _record(scenario, context, action='status' if case == 'wrong-action' else 'load',
                status='failed' if case == 'failed' else 'succeeded',
                corrupt={'invocation_sha256': 'd' * 64} if case == 'receipt-hash'
                else {'workload_id': 'other-workload'} if case == 'receipt-workload' else None)
        if case == 'newer-failed':
            _record(scenario, context, status='failed', suffix='newer')
        if case == 'foreign-owner':
            context = replace(context, principal=replace(context.principal, principal_id='capsule/other'))
        if case == 'wrong-fence':
            context = replace(context, mediated_fencing_token=context.mediated_fencing_token + 1)
        if case == 'wrong-task':
            context = replace(context, operation_id='different-task')
        with pytest.raises((PermissionError, ValueError)):
            capture(scenario.controller, owner='rocko',
                requested={**SELECTED, 'revision': 4} if case == 'wrong-revision' else SELECTED, context=context)
    _calling(scenario, monkeypatch, check)


def test_reference_tampering_and_oversize_unicode_fail_before_delegation(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    saved = {}
    def capture_valid(context):
        _record(scenario, context)
        saved['ref'] = capture(scenario.controller, owner='rocko', requested=SELECTED, context=context)
    _calling(scenario, monkeypatch, capture_valid)
    reference = saved['ref']
    assert verify(scenario.controller, owner='rocko', reference=reference) == reference
    for key, value in [('owner_capsule_id', 'other'), ('workload_id', 'other'), ('operation_id', 'other')]:
        changed = deepcopy(reference)
        changed[key] = value
        with pytest.raises((ValueError, PermissionError)):
            verify(scenario.controller, owner=value if key == 'owner_capsule_id' else 'rocko', reference=changed)
    changed = deepcopy(reference)
    changed['succeeded']['event_hash'] = '0' * 64
    with pytest.raises(ValueError):
        verify(scenario.controller, owner='rocko', reference=changed)
    for body in ('changed', '灯' * 11000):
        changed = deepcopy(reference)
        raw = body.encode()
        digest = hashlib.sha256(raw).hexdigest()
        changed['artifact'] = dict(artifact_id='sha256:' + digest, sha256=digest,
            relative_path=f'blobs/sha256/{digest[:2]}/{digest}', size_bytes=len(raw),
            media_type='application/vnd.agent-rocko.mediated-tool-result+json')
        with pytest.raises(ValueError):
            read_result(changed, lambda _: body)
    with pytest.raises(ValueError):
        read_result(reference, lambda _: 'x' * reference['artifact']['size_bytes'])


def test_no_native_opt_in_preserves_old_context_bytes_and_requires_both_review_hashes(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    context = make_context('old-workflow', 0, scenario.workloads, {}, [])
    expected = dict(schema_version=1, workflow_id='old-workflow', round_index=0,
        original_workloads=scenario.workloads, prior_outputs={}, blocking_findings=[])
    expected['plan_sha256'] = hashlib.sha256(canonical_bytes(expected)).hexdigest()
    assert canonical_bytes(context) == canonical_bytes(expected)
    worker = next(spec for spec in scenario.workloads if spec['workload_id'] == 'wa')
    doc, hashes = evidence_prompt(worker, {}, context,
        read_artifact=lambda _: pytest.fail('Legacy context must not read native data'))
    assert 'native_project' not in doc and hashes == []
    def check(context):
        _record(scenario, context)
        reference = capture(scenario.controller, owner='rocko', requested=SELECTED, context=context)
        plan = make_context('new-workflow', 0, scenario.workloads, {}, [], project_evidence=reference)
        native, _ = evidence_prompt(worker, {}, plan, read_artifact=scenario.controller._text_artifact)
        assert '灯' in native and '\\u706f' not in native
        changed = deepcopy(plan)
        changed['project_evidence']['selection']['revision'] += 1
        with pytest.raises(ValueError, match='hash mismatch'):
            evidence_prompt(worker, {}, changed, read_artifact=scenario.controller._text_artifact)
    _calling(scenario, monkeypatch, check)
