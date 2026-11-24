"""A pre-dispatch CLI busy refusal must retain exact recovery evidence."""
import json
import threading
import time
import pytest
from agent_rocko.model_provider import ModelRouteBusy
from agent_rocko.harness_event_store import operation_stream_id
from agent_rocko.model_route_execution import _ExternalModelExecutor
from agent_rocko.workflow_failure_recovery import failure_action
from .test_workflow_failure_recovery import _scenario, _policy
from .test_orchestration_workflow import _payload


@pytest.mark.parametrize('repair_rounds', [0, 1])
def test_cli_busy_reaches_workflow_as_pre_dispatch_route_failure(tmp_path, repair_rounds):
    scenario = _scenario(tmp_path)
    worker = scenario.worker
    worker.reply = lambda doc: json.dumps({'worker':doc['assignment']['workload_id'], 'ok':True})
    class BusyBeforeDispatch:
        native_tool_owner = False
        host_only_exchange = True
        def __init__(self):
            self.route = worker.route
            self.context_tokens = worker.context_tokens
            self.lock = threading.Lock()
            self.refusals = 0
        def execute(self, request, **kwargs):
            doc = _payload(request)
            with self.lock:
                if doc['assignment']['workload_id'] == 'wa' and self.refusals == 0:
                    self.refusals += 1
                    raise ModelRouteBusy('Owned profile is at capacity before dispatch')
            return worker.execute(request, **kwargs)
    delegate = BusyBeforeDispatch()
    scenario.resolver.executors['model-route:worker'] = _ExternalModelExecutor(delegate)
    scenario.create(max_repair_rounds=repair_rounds, failure_recovery=_policy())
    result = scenario.run()
    assert delegate.refusals == 1
    first = result['rounds'][0]['operation_id']
    capsule = scenario.fabric._retained_capsule('workflow-wa')
    events = scenario.fabric.event_store.read_stream_events_by_type(
        operation_stream_id(capsule.session, first), 'recursive.model.failed')
    busy = [e.payload for e in events if e.payload.get('error_code') == 'capacity_exhausted']
    assert len(busy) == 1 and busy[0]['provider_failure']['version'] == 2
    assert busy[0]['provider_failure']['category'] == 'route'
    assert failure_action(busy[0]['provider_failure']) == 'retry'
    if repair_rounds == 0:
        assert result['status'] == 'blocked'
        assert scenario.counts().get('wa', 0) == 0, 'No provider call occurred for the refused assignment.'
    else:
        assert result['status'] == 'accepted', result['reason']
        assert result['rounds'][1]['recovery']['decisions'][0]['action'] == 'retry'
        assert scenario.counts()['wa'] == 1, 'Only the successful retry called the provider.'
    assert result['resource_status'] == 'clear'


def test_mediated_runner_records_and_replays_pre_dispatch_route_busy(tmp_path):
    from types import SimpleNamespace
    from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
    from .test_mediated_task_budget import _compose, _events, _one, _request
    from .test_mediated_tool_execution import _environment
    env = _environment(tmp_path)
    calls = []
    def refuse(*_args, **_kwargs):
        calls.append('pre-dispatch')
        raise ModelRouteBusy('Owned profile is at capacity before dispatch')
    gateway = SimpleNamespace(route=env.binding.route, context_tokens=32768,
                              host_only_exchange=True, execute=refuse)
    wrapped = _ExternalModelExecutor(gateway)
    runner = _compose(env, wrapped).runner
    with pytest.raises(ModelRouteExecutionUnavailable) as failed:
        runner.run(_request())
    assert failed.value.code == 'capacity_exhausted'
    before = _events(env)
    facts = _one(before, 'mediated_model_turn.model_failed').payload['provider_failure']
    assert facts['version'] == 2 and facts['category'] == 'route'
    assert facts['code'] == 'capacity_exhausted' and failure_action(facts) == 'retry'
    with pytest.raises(ModelRouteExecutionUnavailable):
        runner.run(_request())
    assert calls == ['pre-dispatch'], 'A durable failed model turn must not call again on replay.'
    assert _events(env) == before


def test_gateway_cli_full_slot_waits_in_line_without_spending_a_repair_round(tmp_path):
    from types import SimpleNamespace
    from agent_rocko.gateway_cli_routes import _CliExecutor
    from agent_rocko.route_call_line import RouteCallLine
    scenario = _scenario(tmp_path)
    scenario.workloads = [s for s in scenario.workloads if s['workload_id'] in {'wa', 'ra'}]
    worker = scenario.worker
    worker.reply = lambda doc: json.dumps({'worker': doc['assignment']['workload_id'], 'ok': True})
    row = {'id': 'fixture', 'transport': 'grok_cli', 'profile': 'worker', 'capacity': 1,
           'context_tokens': 32768, 'timeout_seconds': 1}
    key = ('grok_cli', 'worker')
    class BusyOnce(dict):
        def __init__(self):
            super().__init__({key: 0})
            self.refusals = 0
        def get(self, k, default=None):
            if k == key and self.refusals == 0:
                self.refusals += 1
                return 1  # Simulate another owner in the single slot before dispatch.
            return super().get(k, default)
    occupied = BusyOnce()
    owner = SimpleNamespace(_lock=threading.RLock(), _stop=threading.Event(), _rows=[row], _active=occupied,
                            line=RouteCallLine())
    scenario.resolver.executors['model-route:worker'] = _ExternalModelExecutor(_CliExecutor(owner, row, worker, key))
    scenario.create(max_repair_rounds=1, failure_recovery=_policy())
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    assert len(result['rounds']) == 1
    first = result['rounds'][0]['operation_id']
    capsule = scenario.fabric._retained_capsule('workflow-wa')
    assert not scenario.fabric.event_store.read_stream_events_by_type(
        operation_stream_id(capsule.session, first), 'recursive.model.failed')
    assert occupied.refusals == 1 and scenario.counts()['wa'] == 1
    assert occupied[key] == 0 and result['resource_status'] == 'clear'


def test_lease_exit_from_the_line_retries_through_the_real_route_and_finishes(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agent_rocko.gateway_cli_routes import _CliExecutor
    from agent_rocko.route_call_line import RouteCallLine
    scenario = _scenario(tmp_path)
    scenario.workloads = [s for s in scenario.workloads if s['workload_id'] in {'wa', 'ra'}]
    worker = scenario.worker
    worker.reply = lambda doc: json.dumps({'worker': doc['assignment']['workload_id'], 'ok': True})
    row = {'id': 'fixture', 'transport': 'grok_cli', 'profile': 'worker', 'capacity': 1,
           'context_tokens': 32768, 'timeout_seconds': 1}
    key = ('grok_cli', 'worker')
    lease_spent = [True]  # The first round finds no lease time left; the retry has a fresh lease.
    monkeypatch.setattr('agent_rocko.route_call_line.time',
                        SimpleNamespace(time_ns=lambda: time.time_ns() + (10 ** 15 if lease_spent[0] else 0)))
    class FullTwice(dict):
        def __init__(self):
            super().__init__({key: 0})
            self.refusals = 0
        def get(self, k, default=None):
            if k == key and self.refusals < 2:
                self.refusals += 1
                lease_spent[0] = self.refusals == 1
                return 1
            return super().get(k, default)
    occupied = FullTwice()
    owner = SimpleNamespace(_lock=threading.RLock(), _stop=threading.Event(), _rows=[row], _active=occupied,
                            line=RouteCallLine())
    scenario.resolver.executors['model-route:worker'] = _ExternalModelExecutor(_CliExecutor(owner, row, worker, key))
    fixed = scenario.fabric.harness.fixed_route_statuses
    scenario.resolver.route_statuses = lambda: [  # The real fixed status. Still full at recovery: why the call left.
        {**status, 'available_capacity': 0} if status['route_ref'] == 'model-route:worker' else status
        for status in fixed()]
    scenario.create(max_repair_rounds=1, failure_recovery=_policy())
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    first = result['rounds'][0]['operation_id']
    capsule = scenario.fabric._retained_capsule('workflow-wa')
    events = scenario.fabric.event_store.read_stream_events_by_type(
        operation_stream_id(capsule.session, first), 'recursive.model.failed')
    assert len(events) == 1 and events[0].payload['provider_failure']['code'] == 'capacity_exhausted'
    assert failure_action(events[0].payload['provider_failure']) == 'retry'
    assert result['rounds'][1]['recovery']['decisions'][0]['action'] == 'retry'
    assert occupied.refusals == 2, 'The retry had to wait in the line again.'
    assert scenario.counts()['wa'] == 1 and result['resource_status'] == 'clear'


@pytest.mark.parametrize('through_external_wrapper', [False, True])
def test_mediated_recursive_workflow_preserves_gateway_busy_type(tmp_path, through_external_wrapper):
    from types import SimpleNamespace
    from agent_rocko.gateway_cli_routes import _CliExecutor
    from .test_orchestration_workflow_services import _registry
    scenario = _scenario(tmp_path)
    registry = _registry(scenario)
    scenario.fabric.reconcile_capabilities(registry, refresh_source=False)
    scenario.fabric.create_capsule(capsule_id='workflow-tool-worker', parent_capsule_id='rocko',
        capsule_kind='worker', origin='delegated', name='Tool worker', objective='Bounded fixture',
        isolation_level='logical', project_ids=(), capability_ids=('orchestrators.read',),
        can_create_children=False, max_descendant_depth=0, command_id='tool-worker-create',
        model_route_ref='model-route:worker')
    scenario.workloads = [{**spec, 'capsule_id':'workflow-tool-worker', 'routing_phase':'operation.application-service.worker'} if spec['workload_id']=='wa' else spec
                          for spec in scenario.workloads if spec['workload_id'] in {'wa', 'ra'}]
    worker = scenario.worker
    # Source276: a full saved row, as the real owner has; route values resolve from it.
    row = {'id':'fixture','transport':'grok_cli','profile':'worker','capacity':1,'context_tokens':32768,
           'timeout_seconds':180}
    key = ('grok_cli','worker')
    owner = SimpleNamespace(_lock=threading.RLock(), _stop=threading.Event(), _rows=[row], _active={key:1})
    class Refusing(_CliExecutor):
        """The refusal itself, without the line, which now ends in it only when a lease runs short."""
        def _invoke(self, call, request, *, cancellation=None, **kwargs):
            return self._enter(lambda: None, call, request, cancellation, kwargs)
    gateway = Refusing(owner, row, worker, key)
    scenario.resolver.executors['model-route:worker'] = _ExternalModelExecutor(gateway) if through_external_wrapper else gateway
    scenario.create(max_repair_rounds=0, failure_recovery=_policy())
    result = scenario.run()
    assert result['status'] == 'blocked'
    first = result['rounds'][0]['operation_id']
    capsule = scenario.fabric._retained_capsule('workflow-tool-worker')
    stream = operation_stream_id(capsule.session, first)
    mediated = scenario.fabric.event_store.read_stream_events_by_type(
        scenario.fabric._operation_authority(first).stream_id, 'mediated_model_turn.model_failed')
    recursive = scenario.fabric.event_store.read_stream_events_by_type(stream,'recursive.model.failed')
    assert len(mediated) == len(recursive) == 1
    for event in [mediated[0],recursive[0]]:
        facts = event.payload['provider_failure']
        assert facts['version'] == 2 and facts['category'] == 'route' and facts['code'] == 'capacity_exhausted'
    assert scenario.counts().get('wa',0) == 0 and result['resource_status'] == 'clear'


@pytest.mark.parametrize('mediated', [True, False])
def test_a_real_grok_failure_records_the_host_only_exchange_that_really_ran(tmp_path, monkeypatch, mediated):
    """P123T: a Grok reviewer's 402 blocked recovery because the row read the unbound adapter (Source124)."""
    import sys
    from agent_rocko.native_cli_provider import GrokCliModelAdapter
    scenario = _scenario(tmp_path)
    worker = scenario.worker
    calls = tmp_path / 'grok-calls'
    program = ("import json, pathlib, sys\n"
               f"path=pathlib.Path({str(calls)!r})\n"
               "path.write_text(str(int(path.read_text()) + 1) if path.exists() else '1')\n"
               "print(json.dumps({'type':'error','message':'Insufficient balance'}),flush=True)\n"
               "sys.exit(1)\n")
    grok = GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path, timeout_seconds=30)
    monkeypatch.setattr(grok, '_command', lambda *_: [sys.executable, '-c', program])
    grok.route, grok.context_tokens = worker.route, 32768
    assert grok.native_tool_owner is False and grok.host_only_exchange is False  # As configured: unbound.
    if mediated:
        from .test_orchestration_workflow_services import _registry
        scenario.fabric.reconcile_capabilities(_registry(scenario), refresh_source=False)
        scenario.fabric.create_capsule(capsule_id='workflow-tool-worker', parent_capsule_id='rocko',
            capsule_kind='worker', origin='delegated', name='Tool worker', objective='Bounded fixture',
            isolation_level='logical', project_ids=(), capability_ids=('orchestrators.read',),
            can_create_children=False, max_descendant_depth=0, command_id='tool-worker-create',
            model_route_ref='model-route:worker')
        scenario.workloads = [{**spec, 'capsule_id':'workflow-tool-worker',
            'routing_phase':'operation.application-service.worker'} if spec['workload_id']=='wa' else spec
            for spec in scenario.workloads]
        capsule_id = 'workflow-tool-worker'
    else:
        capsule_id = 'workflow-wa'
    scenario.workloads = [spec for spec in scenario.workloads if spec['workload_id'] in {'wa', 'ra'}]
    scenario.resolver.executors['model-route:worker'] = grok
    scenario.create(max_repair_rounds=0, failure_recovery=_policy())
    result = scenario.run()
    # The mediated runner sends one CLI exit again (host-only, so nothing repeats); the direct path does not.
    assert result['status'] == 'blocked' and calls.read_text() == ('2' if mediated else '1')
    capsule = scenario.fabric._retained_capsule(capsule_id)
    stream = operation_stream_id(capsule.session, result['rounds'][0]['operation_id'])
    rows = [e.payload for e in scenario.fabric.event_store.read_stream_events_by_type(stream, 'recursive.model.failed')]
    assert len(rows) == 1 and rows[0]['host_tools_only'] is True
    assert rows[0]['exchange_host_only'] is mediated, rows[0]
