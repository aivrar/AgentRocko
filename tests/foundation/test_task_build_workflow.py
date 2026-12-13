"""A real delegated candidate crosses H1/H2/H4 and independent review."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, build_application_service_registry
from agent_rocko.model_provider import ModelRoute
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.self_build_task_tools import candidate_review_projection
from .test_self_build_resource_composition import constrained_resources
from .test_orchestrator_fabric import _ModelRouteResolver, _ToolExecutor, _route_execution_fabric
from .test_orchestration_workflow import _payload
from .test_orchestration_workflow_runtime import _clear
from .test_workflow_task_requirements import create_from_user


CHANGES = [
    {'path': 'src/agent_rocko/task_workflow_fixture.py', 'action': 'add', 'after_content': 'VALUE = 39\n'},
    {'path': 'src/agent_rocko/self_build_tests/test_task_workflow_fixture.py', 'action': 'add',
     'after_content': 'import unittest\nclass Check(unittest.TestCase):\n'
         '    def test_value(self):\n'
         '        from agent_rocko.task_workflow_fixture import VALUE\n'
         '        self.assertEqual(VALUE, 39)\n'},
]


@pytest.mark.parametrize('passed', [None, False, True])
def test_review_projection_preserves_unqualified_and_failed_evidence(passed):
    """An easier-to-read result must never turn execution into approval."""
    outcome = None if passed is None else dict(
        accepted=passed, candidate_id='candidate-one', build_id='build-one',
        plan_sha256='a' * 64, started_at_ns=1, completed_at_ns=2,
        check_results=[{'check_id': 'fixed-check', 'status': 'passed' if passed else 'failed'}],
        native_results=[dict(command_sha256='b' * 64, started_at_ns=1, completed_at_ns=2,
            status='completed', returncode=0 if passed else 1,
            log_path='/logs/check.log', log_sha256='c' * 64, log_bytes=4,
            log_truncated=False, receipt={'internal': 'lease bookkeeping'})],
    )
    qualification = None if passed is None else {
        'evaluations': [{'evidence_ids': ['qualification-exact'], 'passed': passed}],
        'review': None,
    }
    journal = dict(candidate_id='candidate-one', operation_id='operation-one',
        journal_sha256='d' * 64, candidate_qualification=qualification,
        qualification_outcome=outcome,
        prepared=dict(candidate_plan={'changes': CHANGES}, plan_sha256='a' * 64,
            candidate_manifest_sha256='e' * 64, candidate_tree_sha256='f' * 64))
    before = json.dumps(journal, sort_keys=True)
    view = candidate_review_projection(journal)
    assert json.dumps(journal, sort_keys=True) == before
    assert view['review_inputs'] == {'candidate_id': 'candidate-one',
        'evidence_ids': [] if passed is None else ['qualification-exact']}
    assert view['prepared'] == journal['prepared']
    assert view['candidate_qualification'] == qualification
    if passed is None:
        assert view['qualification_outcome'] is None
    else:
        assert view['qualification_outcome']['accepted'] is passed
        assert view['qualification_outcome']['check_results'] == outcome['check_results']
        execution = view['qualification_outcome']['native_results'][0]
        assert execution['returncode'] == outcome['native_results'][0]['returncode']
        assert execution['log_sha256'] == outcome['native_results'][0]['log_sha256']
        assert 'receipt' not in execution


class CandidateAdapter(_ToolExecutor):
    def __init__(self, role, *, typed=False):
        super().__init__(())
        self.role = role
        self.typed = typed
        self.route = ModelRoute('fixture.' + role, 'http://127.0.0.1:18001/v1', role + '-model')
        self.observed = []

    def execute(self, request, **kwargs):
        step = len(self.requests)
        document = _payload(request)
        if step:
            results = []
            for message in reversed(request.messages):
                if not results and message.role == 'user' and message.content.startswith('Host execution limits:'):
                    continue  # The host's status note follows the tool results; it is not a request.
                if message.role != 'tool':
                    break
                results.append(json.loads(message.content))
            results.reverse()
            assert results and all(r['status'] == 'succeeded' for r in results), results
            result = results[-1]
            self.observed.extend(results)
        if self.role == 'worker':
            if self.typed and step == 0:
                self.responses.append(('', tuple(ModelToolCall('author-discover-' + action, 'tool_schema',
                    {'tool_id': 'application.self_build.' + action})
                    for action in ('assess', 'propose', 'prepare_saved', 'qualify'))))
                return super().execute(request, **kwargs)
            # The typed path already disclosed qualify in the initial batch.
            if self.typed and step >= 4:
                if step == 4:
                    self.candidate_id = result['result']['result']['candidate_id']
                step += 1
            if step == 0:
                tool_id, args = 'tool.schema', {'tool_id': 'application.self_build.author'}
            elif step == 1:
                tool_id, args = 'application.self_build.author', {'payload_json': json.dumps({
                    'action': 'assess', 'assessment_id': 'workflow39-assessment',
                    'capability_id': 'fixture.workflow39', 'requirement_ids': ['fixture.value39']})}
            elif step == 2:
                actual = result['result']['result']
                tool_id, args = 'application.self_build.author', {'payload_json': json.dumps({
                    'action': 'propose', 'operation_id': 'workflow39-candidate',
                    'proposer_capsule_id': 'candidate-author', 'gap_assessment_sha256': actual['assessment_sha256'],
                    'changes': CHANGES})}
            elif step == 3:
                actual = result['result']['result']
                if self.typed:
                    tool_id, args = 'application.self_build.prepare_saved', {
                        'proposal_ref': actual['proposal_ref'], 'approval_id': 'workflow39-prepare'}
                else:
                    tool_id, args = 'application.self_build.author', {'payload_json': json.dumps({
                        'action': 'prepare', 'proposal': actual['proposal'],
                        'expected_request_sha256': actual['request_sha256'], 'approval_id': 'workflow39-prepare'})}
            elif step == 4:
                self.candidate_id = result['result']['result']['candidate_id']
                tool_id, args = 'tool.schema', {'tool_id': 'application.self_build.qualify'}
            elif step == 5:
                tool_id, args = 'application.self_build.qualify', {'candidate_id': self.candidate_id}
            else:
                assert step == 6
                assert result['result']['result']['accepted'] is True
                self.responses.append((json.dumps({'candidate_id': self.candidate_id, 'qualified': True}), ()))
                return super().execute(request, **kwargs)
            if self.typed and tool_id == 'application.self_build.author':
                args = json.loads(args['payload_json'])
                tool_id = 'application.self_build.' + args.pop('action')
                args.pop('proposer_capsule_id', None)  # Supplied by the actual calling principal.
        else:
            dependency = document['dependencies'][0]
            output = json.loads(dependency['output']) if isinstance(dependency['output'], str) else dependency['output']
            if step == 0:
                self.responses.append(('', tuple(ModelToolCall('review-discover-' + suffix, 'tool_schema',
                    {'tool_id': 'application_self_build_' + suffix})
                    for suffix in ('review_state', 'review_file', 'review'))))
                return super().execute(request, **kwargs)
            elif step == 1:
                tool_id, args = 'application.self_build.review_state', {'candidate_id': output['candidate_id']}
            elif step == 2:
                journal = result['result']['result']
                assert journal['qualification_outcome']['accepted'] is True
                inputs = journal['review_inputs']
                assert inputs['candidate_id'] == output['candidate_id']
                self.evidence_ids = inputs['evidence_ids']
                assert self.evidence_ids == journal['candidate_qualification']['evaluations'][0]['evidence_ids']
                assert journal['prepared']['candidate_plan']['changes']
                assert all(row['status'] == 'passed' for row in journal['qualification_outcome']['check_results'])
                assert all(row['returncode'] == 0 and row['log_sha256']
                           for row in journal['qualification_outcome']['native_results'])
                assert all('receipt' not in row for row in journal['qualification_outcome']['native_results'])
                self.responses.append(('', tuple(ModelToolCall('review-file-' + str(index),
                    'application_self_build_review_file', dict(candidate_id=output['candidate_id'], path=change['path']))
                    for index, change in enumerate(CHANGES))))
                return super().execute(request, **kwargs)
            elif step == 3:
                pages = {r['result']['result']['path']: r['result']['result'] for r in results}
                assert set(pages) == {change['path'] for change in CHANGES}
                for change in CHANGES:
                    assert pages[change['path']]['content'] == change['after_content']
                    assert pages[change['path']]['complete'] is True
                tool_id, args = 'application.self_build.review', dict(candidate_id=output['candidate_id'],
                    review_id='workflow39-independent-review', verdict='approved', evidence_ids=self.evidence_ids)
            else:
                assert step == 4 and result['result']['result']['review_status'] == 'applied'
                self.responses.append((json.dumps(dict(schema_version=2, plan_sha256=document['plan_sha256'],
                    verdict='approved', summary='Read exact candidate and passing qualification, recorded independent review.',
                    evidence_sha256=[dependency['artifact_sha256']], blocking_findings=[], suggested_tasks=[])), ()))
                return super().execute(request, **kwargs)
        self.responses.append(('', (ModelToolCall(f'{self.role}-{step}', tool_id.replace('.', '_'), args),)))
        return super().execute(request, **kwargs)


@pytest.mark.skipif(sys.platform != 'linux', reason='real qualification requires Linux bubblewrap')
@pytest.mark.parametrize('granted', [False, True, 'manual'])
# Only typed self-build tools exist at the current tool version; the generic payload_json tool is not offered.
@pytest.mark.parametrize('typed', [True])
def test_delegated_candidate_is_qualified_and_independently_reviewed_without_operator(tmp_path, granted, typed):
    worker, reviewer = CandidateAdapter('worker', typed=typed), CandidateAdapter('reviewer')
    budget, phases = constrained_resources()
    fabric, broker, _, _ = _route_execution_fabric(tmp_path,
        _ModelRouteResolver({'model-route:worker': worker, 'model-route:reviewer': reviewer}),
        budget=budget, phase_resources=phases)
    controller = OrchestrationWorkflowController(fabric)
    runtime = BoundedWorkflowRuntime(controller)
    services = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric, workflow_runtime=runtime))
    from dataclasses import replace as _replace
    fabric.implementation_graph.policy = _replace(
        fabric.implementation_graph.policy, max_refresh_seconds=600)
    fabric.reconcile_capabilities(services)
    workloads = []
    for name, role, kind, phase, deps in (
        ('candidate-author', 'worker', 'sub_orchestrator', 'operation.repository-self-build.worker', []),
        ('candidate-reviewer', 'reviewer', 'reviewer', 'operation.repository-analysis.reviewer', ['candidate-author']),
    ):
        fabric.create_capsule(capsule_id=name, parent_capsule_id='rocko', capsule_kind=kind,
            origin='delegated', name=name, objective='Bounded candidate acceptance', isolation_level='logical',
            project_ids=(), capability_ids=('self_build.manage',), can_create_children=False,
            max_descendant_depth=0, command_id='create-' + name, model_route_ref='model-route:' + role)
        workloads.append(dict(workload_id=name, capsule_id=name, role=role, routing_phase=phase,
            prompt='Prepare and test VALUE39.' if role == 'worker' else 'Independently review exact candidate and qualification.',
            depends_on=deps, max_output_tokens=4096))
    prompt = 'Create one isolated tested candidate for VALUE39 and have an independent reviewer assess it.'
    if granted is True:
        fabric.task_build_authority.grant(ApplicationPrincipal.internal('user', ('orchestrators:chat',)),
            capsule_id='rocko', request_id='requirements-user', prompt=prompt, options={'max_candidates': 1})
    scenario = SimpleNamespace(fabric=fabric, controller=controller, workflow_id='task-candidate39', workloads=workloads)
    if granted == 'manual':
        from .test_manual_workflow_builds import create_manual
        create_manual(scenario, runtime)
        fabric.task_build_authority.grant_workflow(
            ApplicationPrincipal.internal('user', ('orchestrators:manage',)),
            workflow_id=scenario.workflow_id, options={'max_candidates': 1})
    else:
        create_from_user(scenario, runtime, prompt)
    outcome = controller.run(workflow_id=scenario.workflow_id, run_id='task-candidate39-run')
    if not granted:
        assert outcome['status'] == 'blocked', json.dumps(outcome, indent=2)
        assert len(worker.requests) == 2 and not reviewer.requests
        operation_id = outcome['rounds'][0]['operation_id']
        events = fabric.event_store.read_stream(fabric._operation_authority(operation_id).stream_id)
        assert not any(e.event_type == 'mediated_tool.approved' for e in events)
        assert not fabric.task_build_authority._records(fabric._chat_capsule('rocko'), 'requirements-user')
        _clear(broker)
        return
    assert outcome['status'] == 'accepted', json.dumps(outcome, indent=2)
    assert len(worker.requests) == (6 if typed else 7) and len(reviewer.requests) == 5
    journal = fabric.self_build.candidate(worker.candidate_id)
    assert journal['prepared']['candidate_plan']['proposer_capsule_id'] == 'candidate-author'
    assert journal['qualification_outcome']['accepted'] is True
    assert journal['candidate_qualification']['review']['reviewer_id'] == 'capsule/candidate-reviewer'
    sealed = fabric.self_build.assembler.load_candidate(worker.candidate_id)
    for change in CHANGES:
        assert not (fabric.source_root / change['path']).exists()
        assert (Path(sealed.immutable_path) / change['path']).read_text() == change['after_content']
    operation_id = outcome['rounds'][0]['operation_id']
    events = fabric.event_store.read_stream(fabric._operation_authority(operation_id).stream_id)
    approvals = [e for e in events if e.event_type == 'mediated_tool.approved']
    assert len(approvals) == 5
    assert all(e.payload['approval']['task_grant'] for e in approvals)
    replay = controller.run(workflow_id=scenario.workflow_id, run_id='task-candidate39-run')
    assert replay['status'] == 'accepted'
    assert len(worker.requests) == (6 if typed else 7) and len(reviewer.requests) == 5
    assert fabric.event_store.read_stream(fabric._operation_authority(operation_id).stream_id) == events
    _clear(broker)
