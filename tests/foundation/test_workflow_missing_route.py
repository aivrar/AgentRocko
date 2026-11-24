"""Recovery audits canonical route metadata without inventing an executor."""
from dataclasses import replace

import pytest

from agent_rocko.model_provider import ModelProviderError
from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
from agent_rocko.provider_failure_receipts import capture_provider_failure, restore_provider_failure
from agent_rocko.workflow_failure_recovery import failure_action
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from .test_workflow_failure_recovery import _scenario, _policy


def vanished_scenario(tmp_path, *, cause='route_unhealthy', native=False, changed=False):
    scenario=_scenario(tmp_path,backup=True)
    scenario.workloads=[spec for spec in scenario.workloads if spec['workload_id'] in {'wa','ra'}]
    assert len(scenario.workloads)==2
    scenario.worker.native_tool_owner=native
    available=True
    resolve=scenario.resolver.resolve
    worker_id=next(spec['capsule_id'] for spec in scenario.workloads if spec['workload_id']=='wa')
    primary=next(c for c in scenario.fabric.agent_graph.snapshot().capsules
        if c.capsule_id==worker_id).model_route_ref
    def resolution(ref,**kwargs):
        if ref==primary and not available:
            raise ModelRouteExecutionUnavailable('route_missing','Exact instance disappeared')
        return resolve(ref,**kwargs)
    scenario.resolver.resolve=resolution
    def work(_document):
        nonlocal available
        if changed:
            scenario.worker.route=replace(scenario.worker.route,model='unapproved-replacement')
        else:
            available=False
        if cause=='transport_error':raise ModelProviderError(cause,'Transport closed')
        raise ModelRouteExecutionUnavailable(cause,'Actual production route failure type')
    scenario.worker.reply=work
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa':['backup']}))
    return scenario


@pytest.mark.parametrize('cause',['route_unhealthy','generation_changed','transport_error'])
def test_vanished_original_route_falls_back_using_exact_historical_binding(tmp_path,cause):
    scenario=vanished_scenario(tmp_path,cause=cause)
    result=scenario.run()
    assert result['status']=='accepted',result['reason']
    assert result['outputs']['wa']['capsule_id']=='backup'
    assert result['rounds'][1]['recovery']['decisions'][0]['action']=='fallback'
    assert scenario.counts()['wa']==1 and len(scenario.backup.payloads)==1
    assert result['resource_status']=='clear'
    before=scenario.counts()
    assert scenario.run()['status']=='accepted'
    assert scenario.counts()==before


def test_historical_metadata_does_not_allow_native_effect_replay(tmp_path):
    scenario=vanished_scenario(tmp_path,native=True)
    result=scenario.run()
    # tfix1: a not-recoverable failure now leaves the workload's own failure standing (its safe_terminal reason
    # goes to a workflow.recovery.not_attempted row); still blocked, and the backup is never called.
    assert result['status']=='blocked' and result['reason']=='workload_execution_failed:wa'
    assert not scenario.backup.payloads


def test_restart_recovers_missing_route_from_canonical_receipts(tmp_path,monkeypatch):
    scenario=vanished_scenario(tmp_path)
    prepare=scenario.controller._prepare
    class Interrupted(BaseException):pass
    def interrupt(*args,**kwargs):
        if kwargs.get('recovery'):raise Interrupted()
        return prepare(*args,**kwargs)
    monkeypatch.setattr(scenario.controller,'_prepare',interrupt)
    with pytest.raises(Interrupted):scenario.run()
    assert scenario.counts()['wa']==1 and not scenario.backup.payloads
    result=scenario.run(OrchestrationWorkflowController(scenario.fabric))
    assert result['status']=='accepted',result['reason']
    assert scenario.counts()['wa']==1 and len(scenario.backup.payloads)==1
    assert result['resource_status']=='clear'


def test_production_external_adapter_unload_preserves_recoverable_type():
    from types import SimpleNamespace
    from agent_rocko.model_route_execution import _ExternalModelExecutor
    from agent_rocko.model_provider import ModelRoute
    def unloaded(*args,**kwargs):raise ModelProviderError('model_unloaded','Exact instance disappeared')
    delegate=SimpleNamespace(route=ModelRoute('lmstudio','http://127.0.0.1:1234/v1','owned-instance'),
        context_tokens=16384,execute=unloaded)
    with pytest.raises(ModelRouteExecutionUnavailable) as failed:
        _ExternalModelExecutor(delegate).execute(None)
    facts=capture_provider_failure(failed.value)
    assert facts['category']=='route' and facts['code']=='route_unhealthy'
    assert failure_action(facts)=='fallback'


def test_changed_live_route_cannot_be_hidden_by_historical_metadata(tmp_path):
    scenario=vanished_scenario(tmp_path,changed=True)
    result=scenario.run()
    assert result['status']=='blocked' and 'authority_changed' in result['reason']
    assert not scenario.backup.payloads


def test_every_route_missing_before_any_accepted_attempt_moves_nothing_sends_nothing_and_ends_as_recovery_says(
        tmp_path):
    # Source330a (decision 5), on purpose: before, this blocked at the workflow's own check, before round 0
    # (authority_unavailable:historical_route_missing_or_ambiguous). Now the routes saved when the workflow was made
    # carry the check and the steps: wa's call is refused inside its record, nothing sent, and with every route gone
    # (its backup too) recovery has nowhere to move it, so the workflow ends with recovery's own reason.
    from agent_rocko.model_harness_runtime import operation_stream_id
    scenario=_scenario(tmp_path,backup=True)
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa':['backup']}))
    def absent(*args,**kwargs):raise ModelRouteExecutionUnavailable('route_missing','Never admitted')
    scenario.resolver.resolve=absent
    result=scenario.run()
    assert result['status']=='blocked'
    assert result['reason']=='model_recovery_blocked:recovery_candidates_exhausted:wa'
    assert not scenario.worker.payloads and not scenario.backup.payloads
    assert not scenario.worker.requests and not scenario.backup.requests
    capsule=next(row for row in scenario.fabric.agent_graph.snapshot().capsules if row.capsule_id=='workflow-wa')
    events=scenario.fabric.harness.runtime.store.read_correlation(
        operation_stream_id(capsule.session,result['rounds'][0]['operation_id']),'recursive-model/wa/1')
    failed,=[event.payload for event in events if event.event_type=='recursive.model.failed']
    assert (failed['error_code'],failed['host_tools_only'],failed['route_gone'])==('route_missing',True,True)


def test_used_backup_resolution_failure_reports_recovery_blocked(tmp_path):
    scenario = _scenario(tmp_path, code='output_budget_exhausted', backup=True)
    broken = False
    resolve = scenario.resolver.resolve
    def resolution(ref, **kwargs):
        if ref == 'model-route:backup' and broken:
            raise ModelRouteExecutionUnavailable('invalid_resolution', 'Private resolver diagnostic')
        return resolve(ref, **kwargs)
    def fail_backup(_document):
        nonlocal broken
        broken = True
        raise ModelProviderError('transport_error', 'Backup request failed')
    scenario.resolver.resolve = resolution
    scenario.backup.reply = fail_backup
    scenario.create(max_repair_rounds=3, failure_recovery=_policy(fallback_capsules={'wa':['backup']}))
    result = scenario.run()
    assert result['status'] == 'blocked'
    assert result['reason'] == 'model_recovery_blocked:invalid_resolution'
    assert len(scenario.backup.payloads) == 1 and scenario.counts()['wa'] == 1
    assert result['resource_status'] == 'clear'


@pytest.mark.parametrize('code',['capacity_exhausted','route_missing','route_unhealthy','generation_changed'])
def test_route_failure_has_closed_versioned_typed_evidence(code):
    captured=capture_provider_failure(ModelRouteExecutionUnavailable(code,'Do not persist private diagnostic'))
    assert captured['version']==2 and captured['category']=='route'
    restored=restore_provider_failure(captured)
    assert isinstance(restored,ModelRouteExecutionUnavailable) and restored.code==code
    assert failure_action(captured)==('retry' if code=='capacity_exhausted' else 'fallback')
    for changes in ({'version':1},{'category':'provider'},{'status_code':500},{'code':'invalid_resolution'}):
        with pytest.raises(ValueError):restore_provider_failure({**captured,**changes})


@pytest.mark.parametrize('code',['invalid_resolution','resolver_unavailable','resolution_failed'])
def test_unknown_authority_failure_is_not_provider_availability(code):
    assert capture_provider_failure(ModelRouteExecutionUnavailable(code,'No inference allowed')) is None
