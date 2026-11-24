"""An old plan stays protected and has a usable exact-approval recovery path."""
import time

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.model_provider import ModelToolCall
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_orchestrator_fabric import _ToolExecutor
from .test_workflow_completion_delivery import _done


def test_later_chat_uses_exact_approval_without_recreating_plan_or_resetting_root(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    request = {'action': 'run_workflow', 'workflow_id': scenario.workflow_id,
               'run_id': 'same-saved-run'}
    worker = _ToolExecutor((
        ('Discover create.', (ModelToolCall('create-schema', 'tool_schema',
            {'tool_id': 'application.orchestrators.create_workflow'}),)),
        ('Save a plan.', (ModelToolCall('create', 'application_orchestrators_create_workflow',
            {'workflow_id': scenario.workflow_id, 'workloads': scenario.workloads,
             'policy': {'max_workers': 2}, 'command_id': 'save-plan'}),)),
        ('Plan saved, not started.', ()),
        ('Discover run.', (ModelToolCall('run-schema', 'tool_schema',
            {'tool_id': 'application.orchestrators.run_workflow'}),)),
        ('Try the retained plan.', (ModelToolCall('scoped-run', 'application_orchestrators_run_workflow',
            {k: v for k, v in request.items() if k != 'action'}),)),
        ('Discover exact approval.', (ModelToolCall('approval-schema', 'tool_schema',
            {'tool_id': 'application.orchestrators.manage'}),)),
        ('Request exact approval.', (ModelToolCall('approved-run', 'application_orchestrators_manage',
            {'payload': request}),)),
        ('The saved team is running.', ()),
        ('The team completed and passed review.', ()),
    ))
    from .test_recommendations_kept import answers_reminders  # Source312a: the lead never decides here.
    answers_reminders(worker)
    scenario.fabric.harness.runtime.worker = worker
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    scenario.fabric.reconcile_capabilities(registry, refresh_source=False)
    try:
        runtime.start()
        first = scenario.fabric.chat(capsule_id='rocko', request_id='original-task', prompt='Prepare the work.')
        assert first['status'] == 'completed'
        original = scenario.controller._journal(scenario.workflow_id).snapshot()
        root_before = runtime.delivery.journal.validate_workflow(original['config'])
        later = scenario.fabric.chat(capsule_id='rocko', request_id='later-task', prompt='Run that saved work.')
        assert later['status'] == 'waiting_approval', later
        unchanged = scenario.controller._journal(scenario.workflow_id).snapshot()
        assert unchanged == original
        assert not scenario.counts()
        # The real denied result tells the model the available effect route.
        received = '\n'.join(message.content for call in worker.requests for message in call.messages)
        assert 'application.orchestrators.manage with payload containing' in received
        assert 'Keep the original IDs' in received
        pending, = scenario.fabric.chat_tool_control(capsule_id='rocko',
            request_id='later-task', action='pending')['pending']
        invocation = pending['invocation']
        assert invocation['tool_id'] == 'application.orchestrators.manage'
        assert invocation['arguments']['payload'] == request
        scenario.fabric.chat_tool_control(capsule_id='rocko', request_id='later-task', action='approve',
            invocation_id=invocation['invocation_id'],
            expected_invocation_sha256=pending['invocation_sha256'],
            approval_id='approve-exact-old-plan', approved_by='user',
            expires_at_ns=time.time_ns() + 30_000_000_000)
        resumed = scenario.fabric.chat(capsule_id='rocko', request_id='later-task', prompt='Run that saved work.')
        assert resumed['status'] == 'completed', resumed
        assert _done(runtime, scenario.workflow_id)['state'] == 'delivered'
        final = scenario.controller._journal(scenario.workflow_id).snapshot()
        assert final['status'] == 'accepted'
        assert final['config'] == original['config']
        root_after = runtime.delivery.journal.validate_workflow(final['config'])
        assert root_after['root_id'] == root_before['root_id']
        assert root_after['origin'] == root_before['origin']
        # Source309c: the request's time follows its progress. The root is the same one, not a new one: its time
        # only moved forward, and stays under the request's ceiling.
        from agent_rocko.workflow_delivery_journal import MAX_ROOT_LIFETIME_SECONDS
        assert root_before['expires_at_ns'] <= root_after['expires_at_ns'] <= (
            root_before['expires_at_ns'] + MAX_ROOT_LIFETIME_SECONDS * 10**9)
        assert len(root_after['workflows']) == 1
        assert len(final['rounds']) == 1
    finally:
        _stop(runtime)
    _clear(scenario.broker)
