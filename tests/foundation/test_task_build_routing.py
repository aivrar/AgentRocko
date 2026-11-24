"""Delegated candidate work uses explicit tools, not general effect authority."""
import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


@pytest.fixture
def fabric(tmp_path):
    value, _, _ = _mediated_chat_fabric(tmp_path, _ToolExecutor(()))
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(value))
    value.reconcile_capabilities(registry)
    for name, kind in (('candidate-author', 'sub_orchestrator'), ('candidate-reviewer', 'reviewer')):
        value.create_capsule(capsule_id=name, parent_capsule_id='rocko', capsule_kind=kind,
            origin='delegated', name=name, objective='Bounded candidate test', isolation_level='logical',
            project_ids=(), capability_ids=('self_build.manage',), can_create_children=False,
            max_descendant_depth=0, command_id='create-' + name)
    return value


def test_production_coding_phase_has_only_task_scoped_candidate_effects(fabric):
    policy = default_harness_routing_policy()
    assert 'operation.repository-self-build.worker' in policy.phase_map
    binding = policy.bind('operation.repository-self-build.worker', fabric.harness.runtime.worker.route,
        core_system_prompt='Fixture core')
    _, manifest = fabric._recursive_tool_manifest(fabric._retained_capsule('candidate-author'), binding)
    effects = {tool['tool_id'] for tool in manifest['tools'] if tool['approval_required']}
    assert 'application.self_build.qualification_log' in {tool['tool_id'] for tool in manifest['tools']}
    assert effects == {'application.self_build.author', 'application.self_build.qualify',
        'application.self_build.baseline',
        'application.self_build.assess', 'application.self_build.propose', 'application.self_build.prepare',
        'application.self_build.prepare_saved'}
    assert 'application.service.invoke' not in binding.role.authorities


def test_independent_workflow_reviewer_can_read_candidate_and_record_only_its_review(fabric):
    binding = default_harness_routing_policy().bind('operation.repository-analysis.reviewer',
        fabric.harness.runtime.reviewer.route, core_system_prompt='Fixture core', review_contract='orchestration.v2')
    _, manifest = fabric._recursive_tool_manifest(fabric._retained_capsule('candidate-reviewer'), binding)
    tools = {tool['tool_id'] for tool in manifest['tools']}
    assert 'application.self_build.qualification_log' in tools
    assert {'application.self_build.review', 'application.self_build.review_state',
            'application.self_build.review_summary', 'application.self_build.review_file',
            'application.self_build.review_diff', 'application.self_build.review_search'} <= tools
    assert 'application.self_build.baseline' not in tools
    assert {tool['tool_id'] for tool in manifest['tools'] if tool['approval_required']} == {'application.self_build.review'}
    assert 'application.service.invoke' not in binding.role.authorities


def test_coding_workflow_rejects_plain_worker_before_saving_or_running(fabric):
    fabric.create_capsule(capsule_id='plain-worker', parent_capsule_id='rocko', capsule_kind='worker',
        origin='delegated', name='Plain worker', objective='Candidate author', isolation_level='logical',
        project_ids=(), capability_ids=('self_build.manage',), can_create_children=False,
        max_descendant_depth=0, command_id='create-plain-worker')
    controller = OrchestrationWorkflowController(fabric)
    workloads = [
        dict(workload_id='author', capsule_id='plain-worker', role='worker',
             routing_phase='operation.repository-self-build.worker', prompt='Build a candidate.',
             depends_on=[], max_output_tokens=4096),
        dict(workload_id='review', capsule_id='candidate-reviewer', role='reviewer',
             routing_phase='operation.repository-analysis.reviewer', prompt='Review actual evidence.',
             depends_on=['author'], max_output_tokens=2000),
    ]
    with pytest.raises(ValueError, match='requires capsule_kind sub_orchestrator'):
        controller.create(workflow_id='wrong-author-kind', owner_capsule_id='rocko',
            workloads=workloads, policy={}, command_id='wrong-author-kind-create')
    assert controller._journal('wrong-author-kind')._read() is None
    assert fabric.harness.runtime.worker.requests == []
    snapshot = fabric.resource_broker.snapshot()
    assert snapshot['active_count'] == snapshot['active_process_count'] == 0

    # Saved checks use this same phase without an author dependency. The capsule
    # kind is required, but it needs no permission to create descendants.
    workloads[0].update(capsule_id='candidate-author', prompt='Check the exact saved candidate; no authoring.')
    capsule = fabric._retained_capsule('candidate-author')
    assert capsule.can_create_children is False and capsule.max_descendant_depth == 0
    controller.create(workflow_id='saved-check-kind', owner_capsule_id='rocko',
        workloads=workloads, policy={'max_repair_rounds': 0}, command_id='saved-check-kind-create')
    assert controller.read('saved-check-kind')['status'] == 'ready'
    assert fabric.harness.runtime.worker.requests == []
