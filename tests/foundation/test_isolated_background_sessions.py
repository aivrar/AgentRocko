"""Independent owners share admission; a transient sampler denial needs no prompt."""
import threading
from types import SimpleNamespace

from agent_rocko.global_resource_contracts import GlobalResourceAdmissionOutcome
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _accepted, _clear


def test_two_private_coordinators_recover_transient_admission_and_finish_concurrently(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved', create_capsules=False)
    fabric = scenario.fabric
    for ident in ('alpha', 'beta'):
        fabric.create_capsule(capsule_id=ident, parent_capsule_id='rocko', capsule_kind='sub_orchestrator',
            origin='delegated', name=ident, objective='Independent assigned project', isolation_level='logical',
            project_ids=[], capability_ids=[], can_create_children=True, max_descendant_depth=1,
            model_route_ref='model-route:worker', command_id='create-' + ident)
    for spec in scenario.workloads:
        ident = spec['capsule_id']
        owner = 'alpha' if spec['workload_id'].endswith('a') else 'beta'
        fabric.create_capsule(capsule_id=ident, parent_capsule_id=owner, capsule_kind=spec['role'],
            origin='delegated', name=ident, objective=spec['prompt'], isolation_level='logical',
            project_ids=[], capability_ids=[], can_create_children=False, max_descendant_depth=0,
            model_route_ref='model-route:' + spec['role'], command_id='create-' + ident)
    roots = [fabric.capsule_workspace_root(name) for name in ('alpha', 'beta')]
    assert roots[0] != roots[1] and fabric.source_root not in roots
    for owner, suffix in (('alpha', 'a'), ('beta', 'b')):
        scenario.controller.create(workflow_id=owner, owner_capsule_id=owner,
            workloads=[row for row in scenario.workloads if row['workload_id'].endswith(suffix)],
            policy={'max_workers':2}, command_id='plan-' + owner)
    admit = scenario.broker.admit
    rejected = []
    admission_lock = threading.Lock()
    def sampler_busy_once(request, **kwargs):
        with admission_lock:
            if request.workload_id in {'wa', 'wb'} and not rejected:
                rejected.append(request.request_id)
                return GlobalResourceAdmissionOutcome(1, False,
                    'host_pressure_sampling: another resource check is in progress; retry shortly', None, False)
        return admit(request, **kwargs)
    monkeypatch.setattr(scenario.broker, 'admit', sampler_busy_once)
    execute = scenario.worker.reply
    overlap = threading.Barrier(2, timeout=15)
    def concurrent_worker(document):
        overlap.wait()
        return execute(document)
    monkeypatch.setattr(scenario.worker, 'reply', concurrent_worker)
    def independent_review(document):
        suffix = document['assignment']['workload_id'][-1]
        view = SimpleNamespace(workloads=[s for s in scenario.workloads if s['workload_id'].endswith(suffix)],
            mode='approved', rejection_kind='repairable')
        return _Scenario.review_reply(view, document)
    monkeypatch.setattr(scenario.reviewer, 'reply', independent_review)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    try:
        runtime.start()
        runtime.submit('alpha', 'start-alpha')
        runtime.submit('beta', 'start-beta')
        for owner in ('alpha', 'beta'):
            _accepted(runtime, owner)
        assert len(rejected) == 1
        assert len(scenario.worker.requests) == len(scenario.reviewer.requests) == 2
        assert {p['assignment']['workload_id'] for p in scenario.worker.payloads} == {'wa','wb'}
        for owner in ('alpha', 'beta'):
            assert len(scenario.controller._journal(owner).snapshot()['run_requests']) == 1
    finally:
        assert runtime.stop(timeout_seconds=10)['clean']
    _clear(scenario.broker)
