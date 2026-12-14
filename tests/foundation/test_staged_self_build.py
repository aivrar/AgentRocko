"""Real mediated preparation crosses a durable, separately bounded validation stage."""
import json
import sys
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, build_application_service_registry
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.staged_self_build import AUTHOR_PHASE, VALIDATION_PHASE, COMBINED_PHASE, validate_build_stages, validate_stage_output, _candidate_id
from .test_orchestrator_fabric import _ModelRouteResolver, _ToolExecutor, _route_execution_fabric
from .test_self_build_resource_composition import constrained_resources
from .test_task_build_workflow import CandidateAdapter
from .test_orchestration_workflow import _payload
from .test_orchestration_workflow_runtime import _clear
from .test_workflow_task_requirements import create_from_user


def plan():
    return [
        dict(workload_id='author', capsule_id='candidate-author', role='worker',
             routing_phase=AUTHOR_PHASE, prompt='Prepare one candidate; return only candidate_id JSON.',
             depends_on=[], max_output_tokens=4096),
        dict(workload_id='validation', capsule_id='candidate-validator', role='worker',
             routing_phase=VALIDATION_PHASE, prompt='Qualify the exact prepared candidate.',
             depends_on=['author'], max_output_tokens=1024),
        dict(workload_id='review', capsule_id='candidate-reviewer', role='reviewer',
             routing_phase='operation.repository-analysis.reviewer', prompt='Review both stages and exact candidate.',
             depends_on=['author', 'validation'], max_output_tokens=4096),
    ]


@pytest.mark.parametrize('fault', ['missing_validation', 'wrong_dependency', 'same_capsule', 'early_review', 'duplicate_validation'])
def test_bad_stage_plans_reject_before_execution(fault):
    rows = plan()
    if fault == 'missing_validation':
        rows.pop(1)
    elif fault == 'wrong_dependency':
        rows[1]['depends_on'] = ['review']
    elif fault == 'same_capsule':
        rows[1]['capsule_id'] = rows[0]['capsule_id']
    elif fault == 'early_review':
        rows[2]['depends_on'] = ['author']
    else:
        rows.append({**rows[1], 'workload_id': 'duplicate'})
    with pytest.raises(ValueError):
        validate_build_stages(rows)


@pytest.mark.parametrize('content', ['{}', '[]', '{"candidate_id":null}',
    '{"candidate_id":"one","candidate_id":"two"}', '{"candidate_id":"one","qualified":true}', 'x' * 4097])
def test_untrusted_handoff_is_not_a_candidate_receipt(content):
    with pytest.raises(ValueError):
        _candidate_id(content)


@pytest.mark.parametrize('content, valid', [
    ('{"candidate_id":"saved-one"}', True),
    ('{"candidate_id":"saved-one","qualified":true}', True),
    ('{"candidate_id":"saved-one","tree":"abc","changed_paths":["app.js"]}', False),
    ('Saved candidate saved-one passed qualification.', False),
])
def test_combined_saved_evidence_handoff_is_checked_before_dependent_review(content, valid):
    reads = []
    def candidate(candidate_id):
        reads.append(candidate_id)
        return {'candidate_id': candidate_id}
    fabric = SimpleNamespace(self_build=SimpleNamespace(candidate=candidate))
    args = dict(operation_id='saved-review', content=content, outputs={})
    spec = dict(routing_phase=COMBINED_PHASE)
    if valid:
        validate_stage_output(fabric, spec, **args)
        assert reads == ['saved-one']
    else:
        with pytest.raises(ValueError, match='candidate handoff'):
            validate_stage_output(fabric, spec, **args)
        assert reads == []


class Author(CandidateAdapter):
    def __init__(self):
        super().__init__('worker', typed=True)

    def execute(self, request, **kwargs):
        # The existing author fixture drafts/prepares through the actual tools.
        # Discover only tools available in the new author's restricted phase.
        if not self.requests:
            self.responses.append(('', tuple(ModelToolCall('discover-' + action, 'tool_schema',
                {'tool_id': 'application.self_build.' + action})
                for action in ('assess', 'propose', 'prepare_saved'))))
            return _ToolExecutor.execute(self, request, **kwargs)
        if len(self.requests) == 4:
            result = json.loads(next(m for m in reversed(request.messages) if m.role == 'tool').content)
            assert result['status'] == 'succeeded', result
            self.candidate_id = result['result']['result']['candidate_id']
            self.responses.append((json.dumps({'candidate_id': self.candidate_id}), ()))
            return _ToolExecutor.execute(self, request, **kwargs)
        return super().execute(request, **kwargs)


class Validator(CandidateAdapter):
    def __init__(self, *, forge=False):
        super().__init__('worker')
        self.forge = forge

    def execute(self, request, **kwargs):
        document = _payload(request)
        self.candidate_id = json.loads(document['dependencies'][0]['output'])['candidate_id']
        step = len(self.requests)
        if self.forge:
            self.responses.append((json.dumps({'candidate_id': self.candidate_id}), ()))
        elif step == 0:
            self.responses.append(('', (ModelToolCall('validation-schema', 'tool_schema',
                {'tool_id': 'application.self_build.qualify'}),)))
        elif step == 1:
            self.responses.append(('', (ModelToolCall('validation-run', 'application_self_build_qualify',
                {'candidate_id': self.candidate_id}),)))
        else:
            assert step == 2
            result = json.loads(next(m for m in reversed(request.messages) if m.role == 'tool').content)
            assert result['status'] == 'succeeded', result
            assert result['result']['result']['accepted'] is True
            self.responses.append((json.dumps({'candidate_id': self.candidate_id}), ()))
        return _ToolExecutor.execute(self, request, **kwargs)


class Reviewer(CandidateAdapter):
    def __init__(self):
        super().__init__('reviewer')

    def execute(self, request, **kwargs):
        if len(self.requests) == 4:
            document = _payload(request)
            self.responses.append((json.dumps(dict(schema_version=2,
                plan_sha256=document['plan_sha256'], verdict='approved', summary='Both stages verified.',
                evidence_sha256=list(dict.fromkeys(d['artifact_sha256'] for d in document['dependencies'])),
                blocking_findings=[], suggested_tasks=[])), ()))
            return _ToolExecutor.execute(self, request, **kwargs)
        return super().execute(request, **kwargs)


def scenario(tmp_path, *, forge=False):
    author, validator, reviewer = Author(), Validator(forge=forge), Reviewer()
    budget, phases = constrained_resources()
    fabric, broker, _, _ = _route_execution_fabric(tmp_path,
        _ModelRouteResolver({'model-route:author': author, 'model-route:validator': validator,
                             'model-route:reviewer': reviewer}), budget=budget, phase_resources=phases)
    controller = OrchestrationWorkflowController(fabric)
    runtime = BoundedWorkflowRuntime(controller)
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric, workflow_runtime=runtime))
    from dataclasses import replace as _replace
    fabric.implementation_graph.policy = _replace(
        fabric.implementation_graph.policy, max_refresh_seconds=600)
    fabric.reconcile_capabilities(registry)
    for name, kind, role in [('candidate-author', 'sub_orchestrator', 'author'),
                             ('candidate-validator', 'worker', 'validator'),
                             ('candidate-reviewer', 'reviewer', 'reviewer')]:
        fabric.create_capsule(capsule_id=name, parent_capsule_id='rocko', capsule_kind=kind,
            origin='delegated', name=name, objective='Staged candidate test', isolation_level='logical',
            project_ids=(), capability_ids=('self_build.manage',), can_create_children=False,
            max_descendant_depth=0, command_id='create-' + name, model_route_ref='model-route:' + role)
    return SimpleNamespace(fabric=fabric, broker=broker, controller=controller, runtime=runtime,
        author=author, validator=validator, reviewer=reviewer, workflow_id='staged-build', workloads=plan())


def test_stage_catalogs_enforce_the_split_and_discovery_version(tmp_path):
    from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
    env = scenario(tmp_path)
    effects = {}
    for phase, name in [(AUTHOR_PHASE, 'candidate-author'), (VALIDATION_PHASE, 'candidate-validator')]:
        binding = default_harness_routing_policy().bind(phase, env.author.route, core_system_prompt='Fixture')
        assert tool_discovery_version_for_binding(binding) >= 42
        _, manifest = env.fabric._recursive_tool_manifest(env.fabric._retained_capsule(name), binding)
        assert 'application.self_build.review_provenance' not in {
            row['tool_id'] for row in manifest['tools']}
        effects[phase] = {row['tool_id'] for row in manifest['tools'] if row['approval_required']}
    assert effects[AUTHOR_PHASE] == {'application.self_build.assess', 'application.self_build.propose',
        'application.self_build.prepare', 'application.self_build.prepare_saved', 'application.self_build.author'}
    assert effects[VALIDATION_PHASE] == {'application.self_build.baseline', 'application.self_build.qualify'}


@pytest.mark.skipif(sys.platform != 'linux', reason='real candidate containment requires Linux')
@pytest.mark.parametrize('forge', [False, True])
def test_staged_candidate_checks_and_review_use_durable_handoff(tmp_path, monkeypatch, forge):
    env = scenario(tmp_path, forge=forge)
    prompt = 'Create an isolated tested VALUE39 candidate and obtain independent review.'
    env.fabric.task_build_authority.grant(ApplicationPrincipal.internal('user', ('orchestrators:chat',)),
        capsule_id='rocko', request_id='requirements-user', prompt=prompt, options={'max_candidates': 1})
    create_from_user(env, env.runtime, prompt)
    interrupted = []
    class Interrupted(BaseException):
        pass
    if not forge:
        from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
        release = RecursiveOperationSupervisor._release

        def interrupt_after_saved_author(supervisor, state, *, reason):
            release(supervisor, state, reason=reason)
            if state.workload_id == 'author' and reason == 'workload_completed' and not interrupted:
                interrupted.append(True)
                raise Interrupted()

        monkeypatch.setattr(RecursiveOperationSupervisor, '_release', interrupt_after_saved_author)
    if not forge:
        try:
            early = env.controller.run(workflow_id=env.workflow_id, run_id='staged-run')
        except Interrupted:
            pass
        else:
            pytest.fail(f"expected Interrupted after author save; got {json.dumps(early)}")
        assert interrupted and len(env.author.requests) == 5
        assert not env.validator.requests and not env.reviewer.requests
        _clear(env.broker)
        env.controller = OrchestrationWorkflowController(env.fabric)
        env.controller.delivery_journal = env.runtime.delivery.journal
        result = env.controller.run(workflow_id=env.workflow_id, run_id='staged-resumed')
    else:
        result = env.controller.run(workflow_id=env.workflow_id, run_id='staged-run')
    assert result['status'] == ('blocked' if forge else 'accepted'), json.dumps(result)
    assert len(env.author.requests) == 5
    assert env.validator.candidate_id == env.author.candidate_id
    journal = env.fabric.self_build.candidate(env.author.candidate_id)
    if forge:
        assert journal['qualification_outcome'] is None
        assert not env.reviewer.requests
        assert result['reason'] == 'workload_execution_failed:validation'  # Not hidden by recovery (Source136).
    else:
        assert len(env.validator.requests) == 3 and len(env.reviewer.requests) == 5
        assert journal['qualification_outcome']['accepted'] is True
        assert journal['candidate_qualification']['review']['reviewer_id'] == 'capsule/candidate-reviewer'
    counts = [len(model.requests) for model in (env.author, env.validator, env.reviewer)]
    reopened = OrchestrationWorkflowController(env.fabric)
    reopened.delivery_journal = env.runtime.delivery.journal
    again = reopened.run(workflow_id=env.workflow_id, run_id='staged-reopen')
    assert again['status'] == result['status']
    assert [len(model.requests) for model in (env.author, env.validator, env.reviewer)] == counts
    _clear(env.broker)
