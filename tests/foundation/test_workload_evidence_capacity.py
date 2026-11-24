"""Read-only sizing must expose source room and real owned-task overhead."""
from copy import deepcopy

import pytest

from .test_orchestration_workflow import _Scenario
from .test_task_workspace_authorization import setup_task


@pytest.mark.parametrize('capacity', [8192, 16384, 32768])
def test_reply_reserve_changes_evidence_room_without_admission(tmp_path, capacity):
    scenario = _Scenario(tmp_path)
    scenario.worker.context_tokens = capacity
    for spec in scenario.workloads:
        if spec['role'] == 'worker':
            spec['max_output_tokens'] = 7000
    large = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    small_specs = deepcopy(scenario.workloads)
    for spec in small_specs:
        if spec['role'] == 'worker':
            spec['max_output_tokens'] = 2500
    small = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=small_specs)
    for big, little in zip(large['workloads'], small['workloads'], strict=True):
        if big['status'] != 'estimated':
            assert 'evidence_capacity' not in big
            continue
        assert little['evidence_capacity']['available_result_bytes'] > big['evidence_capacity']['available_result_bytes']
        assert little['evidence_capacity']['requested_reply_tokens'] == 2500
        assert not little['evidence_capacity']['original_request_included']
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None


def test_owned_preview_includes_exact_request_grant_without_mutating_existing_state(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    env.worker.context_tokens = 16384
    config = env.controller._journal('workspace-task').snapshot()['config']
    specs = config['original_workloads']
    plain = env.controller.preview_context(owner_capsule_id='owner', workloads=specs)
    before = {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    broker = env.broker.snapshot()
    owned = env.controller.preview_context(owner_capsule_id='owner', workloads=specs,
        policy=config['policy'],
        _continuation={'origin': config['original_request']['origin']})
    worker = owned['workloads'][0]['evidence_capacity']
    assert worker['original_request_included'] and worker['workspace_grant_included']
    assert worker['available_result_bytes'] < plain['workloads'][0]['evidence_capacity']['available_result_bytes']
    assert owned['workloads'][0]['tool_access']['canonical_workspace_task_attached']
    after = {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    assert all(after.get(path) == contents for path, contents in before.items())
    added = {path: data for path, data in after.items() if path not in before}
    # Lock files carry their holder after the leading NUL (pid, thread, since).
    assert all(path.parent.name == 'harness-execution-locks' and path.suffix == '.lock' and data[:1] == b'\0'
               for path, data in added.items())
    assert env.broker.snapshot() == broker
    assert not env.worker.requests and not env.reviewer.requests and not env.native.calls


def test_owned_preview_refuses_forged_original_event(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    env.worker.context_tokens = 16384
    config = env.controller._journal('workspace-task').snapshot()['config']
    origin = {**config['original_request']['origin'], 'event_hash': '0' * 64}
    before = {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    with pytest.raises(ValueError, match='canonical event differs'):
        env.controller.preview_context(owner_capsule_id='owner', workloads=config['original_workloads'],
            _continuation={'origin': origin})
    assert {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()} == before
    assert not env.worker.requests and not env.reviewer.requests


@pytest.mark.parametrize('reply', [2500, 6500])
@pytest.mark.parametrize('owned', [False, True], ids=['ordinary-read', 'owned-workspace-task'])
def test_preview_evidence_room_equals_runtime_budget_for_same_request(tmp_path, monkeypatch, reply, owned):
    from types import SimpleNamespace
    from agent_rocko.mediated_context_rollover import CURRENT_CONTEXT_VERSION
    from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
    from agent_rocko.mediated_model_tools import (
        CURRENT_HOST_FEEDBACK_VERSION, DEFAULT_MEDIATED_MODEL_TASK_BUDGET_SECONDS,
        MAX_MEDIATED_MODEL_TOTAL_TOOL_CALLS,
        MediatedModelToolTurnRunner, MediatedModelToolWorkload, context_encoded,
        mediated_model_turn_limit,
    )
    from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
    from agent_rocko.workspace_task_tools import workspace_task_tool_prerequisites

    scenario = setup_task(tmp_path, monkeypatch) if owned else _Scenario(tmp_path)
    scenario.worker.context_tokens = 16384
    fabric, controller = scenario.fabric, scenario.controller
    if owned:
        config = controller._journal('workspace-task').snapshot()['config']
        specs = deepcopy(config['original_workloads'])
        origin = {'origin': config['original_request']['origin']}
        worker_id, owner = 'worker', 'owner'
    else:
        specs, origin, worker_id, owner = deepcopy(scenario.workloads), None, 'workflow-wa', 'rocko'
    worker_spec = next(s for s in specs if s['capsule_id'] == worker_id)
    if not owned:
        worker_spec['routing_phase'] = 'operation.repository-tool.worker'
    worker_spec['max_output_tokens'] = reply
    captured = {}
    original = fabric.harness.runtime._recursive_model_request

    def capture(**kwargs):
        result = original(**kwargs)
        captured[kwargs['workload_id']] = (result, kwargs['executor'])
        return result

    monkeypatch.setattr(fabric.harness.runtime, '_recursive_model_request', capture)
    feedback_versions = []
    make_note = MediatedModelToolTurnRunner._execution_host_note

    def capture_note(limits, *args, **kwargs):
        feedback_versions.append(limits['feedback_version'])
        return make_note(limits, *args, **kwargs)

    monkeypatch.setattr(MediatedModelToolTurnRunner, '_execution_host_note', staticmethod(capture_note))
    result = controller.preview_context(owner_capsule_id=owner, workloads=specs, _continuation=origin,
        **({'policy': config['policy']} if owned else {}))
    assert feedback_versions and set(feedback_versions) == {CURRENT_HOST_FEEDBACK_VERSION}
    row = next(r for r in result['workloads'] if r['workload_id'] == worker_spec['workload_id'])
    (_unused, base, routed), provider = captured[worker_spec['workload_id']]
    capsule = fabric._retained_capsule(worker_id)
    task = fabric.task_workspace_authority.assignment_context(worker_id, config['original_request']) if owned else None
    registry, manifest = fabric._recursive_tool_manifest(capsule, routed.binding, workspace_task=task)
    required = workspace_task_tool_prerequisites(task,
        discovery_version=tool_discovery_version_for_binding(routed.binding),
        visible_tool_ids=tuple(t['tool_id'] for t in manifest['tools']))
    runner = compose_mediated_harness_operation(provider, fabric._operation_authority('preview-budget'),
        scenario.broker, routed.binding,
        MediatedModelToolWorkload('preview-budget', worker_spec['workload_id'], 1, 'preview-lease', 1),
        workspace_root=fabric.capsule_workspace_root(worker_id), registry=registry,
        required_tool_ids=required).runner
    note = MediatedModelToolTurnRunner._execution_host_note({'feedback_version': CURRENT_HOST_FEEDBACK_VERSION},
        1, mediated_model_turn_limit(routed.binding), MAX_MEDIATED_MODEL_TOTAL_TOOL_CALLS,
        SimpleNamespace(feedback_started_ns=0,
            deadline_ns=DEFAULT_MEDIATED_MODEL_TASK_BUDGET_SECONDS * 10**9,
            feedback_parent_deadline_ns=1800 * 10**9), [], CURRENT_CONTEXT_VERSION,
        request_target={'provider_id': provider.route.provider_id, 'requested_model': provider.route.model})
    if owned:
        note = MediatedModelToolTurnRunner._discovery_host_note(note)
    actual = runner._context_message_budget(base, list(base.messages), set(),
        context_version=CURRENT_CONTEXT_VERSION, host_note=note) - len(context_encoded(
            [message.as_dict() for message in base.messages]))
    assert row['evidence_capacity']['available_result_bytes'] == max(0, actual)
    assert row['evidence_capacity']['host_note_bytes'] == len(context_encoded([note.as_dict()]))
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0
