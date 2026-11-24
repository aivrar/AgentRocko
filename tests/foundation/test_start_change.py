"""Source206: start_change runs the one-editor chain in one call, every step an ordinary mediated tool call."""
import json
import time
from dataclasses import replace

import pytest

from agent_rocko.application_services import (ApplicationServiceDefinition, ApplicationServiceError,
                                              ApplicationServiceRegistry)
from agent_rocko.harness_routing import ModelRoute, default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolApproval, _canonical_json
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.start_change import START_CHANGE_DISCOVERY, START_CHANGE_TOOL_ID, plan
from .test_mediated_tool_execution import CORE_SYSTEM_PROMPT, _environment
from .test_mediated_application_services import _status

SEED = 'workspace-checkpoint:' + 'a' * 64
TEST = {'runtime': 'python', 'arguments': ['src/test_wordcount.py'], 'timeout_seconds': 60}
ARGS = {'command_id': 'wordcount-206', 'project': 'wordcount-fix-206', 'folder': r'E:\scratch-repo',
        'paths': ['src/wordcount.py', 'src/test_wordcount.py'], 'editable_paths': ['src/wordcount.py'],
        'goal': 'Fix count_words to split on any whitespace.', 'worker_route': 'model-route:cli/grok',
        'test_command': TEST}


def _services(calls, *, refuse=None):
    registry = ApplicationServiceRegistry()
    for capability in ('orchestrators.manage', 'workspaces.manage', 'workspaces.read'):
        registry.declare(ApplicationServiceDefinition(capability, f'Test {capability}.',
                                                      required_scopes=('fixture:read',)))

        def handler(context, payload, capability=capability):
            payload = json.loads(_canonical_json(payload, name='fixture payload'))
            calls.append(payload)
            if refuse is not None and payload.get('action') == refuse:
                raise ApplicationServiceError('fixture.refused', 'refused by the fixture for ' + refuse, status=403)
            if payload.get('action') == 'checkpoint_capture':
                return {'snapshot_id': SEED}
            return {'done': payload.get('action')}
        registry.bind(capability, handler, lambda capability=capability: _status(capability))
    registry.freeze()
    return registry


def _registry(calls, *, discovery=START_CHANGE_DISCOVERY, refuse=None, worker=False):
    # The main chat's catalog is the non-recursive one (orchestrator_fabric._chat_application_catalog).
    catalog = application_service_tool_catalog(_services(calls, refuse=refuse), principal_id='capsule/rocko',
                                               recursive_coordination=worker, discovery_version=discovery)
    return default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=discovery)


def _chat_binding():
    return default_harness_routing_policy().bind(
        'chat', ModelRoute('fixture', 'https://example.test/v1', 'worker', 'remote_allowed'),
        core_system_prompt=CORE_SYSTEM_PROMPT)


def test_only_the_new_chat_catalog_offers_start_change():
    registry = _registry([])
    entry = registry._entries[START_CHANGE_TOOL_ID]
    assert entry.definition.effect == 'coordination' and not entry.definition.approval_required
    assert START_CHANGE_TOOL_ID in {t['tool_id'] for t in registry.manifest(_chat_binding())['tools']}
    assert START_CHANGE_TOOL_ID not in _registry([], worker=True)._entries  # A worker's coordination catalog.
    assert START_CHANGE_TOOL_ID not in _registry([], discovery=START_CHANGE_DISCOVERY - 1)._entries


@pytest.mark.parametrize('reviewers', [(), ('model-route:cli/codex',)])
def test_every_planned_step_is_a_call_the_real_tool_accepts(reviewers):
    # The steps are P199F's calls (no reviewer) and P197F's (with one); the real schemas and validators accept each.
    registry = _registry([])
    args = {**ARGS, **({'reviewer_routes': list(reviewers)} if reviewers else {})}
    steps = plan(args, SEED)
    for name, tool_id, arguments in steps:
        registry._entries[tool_id].validate_arguments(arguments)
    names = [name for name, _, _ in steps]
    assert names == ['owner', 'worker', *(['reviewer1'] if reviewers else []), 'workflow', 'run']
    owner = steps[0][2]
    assert owner['conversation']['mode'] == 'new_project' and owner['conversation']['seed_checkpoint_id'] == SEED
    assert owner['conversation']['project_task']['commands'] == [TEST]
    assert owner['conversation']['project_task']['editable_paths'] == ['src/wordcount.py']
    assert steps[1][2]['parent_capsule_id'] == 'wordcount-fix-206-owner'
    assert steps[1][2]['model_route_ref'] == 'model-route:cli/grok'
    workloads = steps[-2][2]['workloads']
    assert [w['workload_id'] for w in workloads] == ['edit', 'test', *(['review1'] if reviewers else [])]
    assert workloads[1]['test_command'] == TEST and workloads[1]['depends_on'] == ['edit']
    if reviewers:
        assert workloads[2]['depends_on'] == ['edit', 'test'] and workloads[2]['role'] == 'reviewer'
        assert steps[2][2]['capability_ids'] == ['workspaces.read']
    assert steps[-1][2] == {'workflow_id': 'wordcount-fix-206', 'run_id': 'wordcount-fix-206-run'}


class _Authority:
    """Stands in for the Full auto authority: a read-only preflight and a grant for the capture only."""
    def __init__(self, *, preflight_error=None, in_use=(), workflows=()):
        self.preflight_error, self.authorized, self.execution = preflight_error, [], self
        self.in_use, self.workflows = set(in_use), set(workflows)

    def identities_in_use(self, capsule_ids):
        return sorted(set(capsule_ids) & self.in_use)

    def workflows_in_use(self, workflow_ids):
        return sorted(set(workflow_ids) & self.workflows)

    def preflight_start_change(self, invocation):
        if self.preflight_error:
            raise PermissionError(self.preflight_error)
        return {'effects_remaining': 3}

    def authorize(self, invocation, *, previous=None):
        self.authorized.append(invocation.tool_id)
        now = time.time_ns()
        return MediatedToolApproval('task-approval-' + invocation.invocation_sha256[:24], invocation.invocation_sha256,
                                    'user', now, now + 60 * 10**9)


def _run(tmp_path, calls, *, authority=None, refuse=None, arguments=None, invocation_id='start-1', environment=None,
         later_ns=0, discovery=START_CHANGE_DISCOVERY):
    environment = environment or replace(_environment(tmp_path), binding=_chat_binding())
    registry = _registry(calls, refuse=refuse, discovery=discovery)  # Source217: 105 offers the stage plan.
    executor = MediatedToolExecutor(registry, environment.graph, environment.broker, workspace_root=environment.root,
                                    task_approval_authority=authority or _Authority())
    invocation = environment.invocation(invocation_id, tool_id=START_CHANGE_TOOL_ID,
        tool_version=registry._entries[START_CHANGE_TOOL_ID].definition.version, arguments=arguments or ARGS)
    if later_ns:  # A later call in the same request: its own time, while its finished steps keep theirs.
        invocation = replace(invocation, created_at_ns=invocation.created_at_ns + later_ns)
    return environment, executor, executor.execute(invocation, environment.binding)


def test_start_change_runs_each_step_as_its_own_mediated_call(tmp_path):
    calls, authority = [], _Authority()
    environment, executor, outcome = _run(tmp_path, calls, authority=authority)
    result = outcome.result
    assert result['status'] == 'started', result
    assert [s['step'] for s in result['steps_done']] == ['capture', 'owner', 'worker', 'workflow', 'run']
    assert [c['action'] for c in calls] == ['checkpoint_capture', 'create', 'create', 'create_workflow', 'run_workflow']
    assert calls[0]['root'] == ARGS['folder'] and calls[1]['conversation']['seed_checkpoint_id'] == SEED
    assert authority.authorized == ['application.workspaces.manage']  # Only the capture is an approval-path effect.
    for step in result['steps_done']:  # Each step has its own durable terminal receipt.
        assert len(step['receipt']) == 64 and step['replayed'] is False


def test_the_same_call_again_replays_every_step_and_makes_nothing_new(tmp_path):
    calls = []
    environment, _, first = _run(tmp_path, calls)
    count = len(calls)
    _, _, again = _run(tmp_path, calls, invocation_id='start-2', environment=environment, later_ns=10**6)
    assert len(calls) == count  # No service ran again.
    assert [s['receipt'] for s in again.result['steps_done']] == [s['receipt'] for s in first.result['steps_done']]
    assert all(s['replayed'] for s in again.result['steps_done'])


@pytest.mark.parametrize('refuse,done', [('checkpoint_capture', []), ('create', ['capture']),
                                         ('create_workflow', ['capture', 'owner', 'worker']),
                                         ('run_workflow', ['capture', 'owner', 'worker', 'workflow'])])
def test_the_first_refusal_stops_the_chain_with_its_own_reason(tmp_path, refuse, done):
    calls = []
    _, _, outcome = _run(tmp_path, calls, refuse=refuse)
    result = outcome.result
    assert result['status'] == 'stopped' and [s['step'] for s in result['steps_done']] == done
    assert 'refused by the fixture for ' + refuse in json.dumps(result['refused']['reason'])
    assert [c['action'] for c in calls][-1] == refuse  # Nothing after the refused step ran.


def test_a_corrected_step_runs_while_the_finished_ones_replay(tmp_path):
    calls = []
    environment, _, first = _run(tmp_path, calls, refuse='create_workflow')
    assert first.result['status'] == 'stopped'
    fixed = {**ARGS, 'deadline_seconds': 600}  # Changes only the workflow step.
    _, _, second = _run(tmp_path, calls, invocation_id='start-2', environment=environment, arguments=fixed,
                        later_ns=10**6)
    assert second.result['status'] == 'started', second.result
    replayed = {s['step']: s['replayed'] for s in second.result['steps_done']}
    assert replayed == {'capture': True, 'owner': True, 'worker': True, 'workflow': False, 'run': False}


@pytest.mark.parametrize('reason', ['start_change runs under a Full auto message', 'copying in is switched off'])
def test_a_preflight_refusal_comes_before_any_step(tmp_path, reason):
    from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
    calls = []
    with pytest.raises(MediatedToolExecutionError) as refused:
        _run(tmp_path, calls, authority=_Authority(preflight_error=reason))
    assert reason in json.dumps(refused.value.failure_detail) and calls == []


@pytest.mark.parametrize('bad', [{'project': 'Bad Name'}, {'reviewer_routes': ['model-route:cli/grok']},
                                 {'editable_paths': ['../outside.py']}])
def test_a_knowable_mistake_is_refused_before_any_step(tmp_path, bad):
    from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
    calls = []
    with pytest.raises(MediatedToolExecutionError):
        _run(tmp_path, calls, arguments={**ARGS, **bad})
    assert calls == []
