"""Real durable workflows, deterministic providers; no external model calls."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.model_provider import ModelProviderError
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.workflow_failure_recovery import failure_action
from agent_rocko.provider_failure_receipts import capture_provider_failure
from .test_orchestration_workflow import _Scenario, _Adapter
from .test_orchestrator_fabric import _create_route_bound_capsule


def test_read_only_fallback_does_not_require_shared_private_scratch(tmp_path):
    scenario = _scenario(tmp_path, code="unsupported_tool_calls", persistent=True, backup=True)
    assert scenario.fabric.capsule_workspace_root("workflow-wa") != scenario.fabric.capsule_workspace_root("backup")
    scenario.create(failure_recovery=_policy(fallback_capsules={"wa":["backup"]}))
    result = scenario.run()
    assert result["status"] == "accepted", result["reason"]
    assert scenario.counts()["wa"] == 1
    assert len(scenario.backup.requests) == 1

@pytest.mark.parametrize("source,target", [
    (None, {"experiment_id":"copy-a"}),
    ({"experiment_id":"copy-a"}, None),
    ({"experiment_id":"copy-a"}, {"experiment_id":"copy-b"}),
])
def test_fallback_cannot_change_assigned_project(monkeypatch,source,target):
    from agent_rocko.workflow_failure_recovery import WorkflowFailureRecovery
    def capsule(cid):
        return SimpleNamespace(capsule_id=cid, capability_ids=(), project_ids=(),
            capsule_kind="worker", isolation_level="logical", max_descendant_depth=0,
            can_create_children=False, as_dict=lambda:{"capsule_id":cid})
    capsules={cid:capsule(cid) for cid in ("source","backup")}
    fabric=SimpleNamespace(_validated_operation_capsules=lambda *_args:capsules,
        capsule_workspace_root=lambda cid:cid)
    recovery=WorkflowFailureRecovery(SimpleNamespace(fabric=fabric))
    monkeypatch.setattr("agent_rocko.workspace_session_bindings.capsule_workspace_reference",
        lambda _fabric,cid: target if cid=="backup" else source)
    with pytest.raises(ValueError, match="preserve the workspace"):
        recovery.authority("owner",[{"workload_id":"wa","capsule_id":"source"}],
            {"failure_recovery":_policy(fallback_capsules={"wa":["backup"]})})



def _scenario(tmp_path, *, code='transport_error', persistent=False, backup=False):
    scenario = _Scenario(tmp_path, mode='approved')
    for adapter in (scenario.worker, scenario.reviewer):
        adapter.native_tool_owner = False
        adapter.host_only_exchange = True
        adapter.context_tokens = 32768
    seen = []
    def work(document):
        wid = document['assignment']['workload_id']; seen.append(wid)
        if wid == 'wa' and (persistent or seen.count(wid) == 1):
            raise ModelProviderError(code, 'test failure')
        return json.dumps({'worker':wid,'ok':True})
    def review(document):
        return json.dumps({'schema_version':2,'plan_sha256':document['plan_sha256'],
            'verdict':'approved','summary':'Verified saved outputs',
            'evidence_sha256':list(dict.fromkeys(row['artifact_sha256'] for row in document['dependencies'])),
            'blocking_findings':[],'suggested_tasks':[]})
    scenario.worker.reply = work; scenario.reviewer.reply = review
    if backup:
        adapter = _Adapter('worker', lambda doc:json.dumps({'worker':doc['assignment']['workload_id'],'ok':True}))
        adapter.route = replace(adapter.route, model='backup-model')
        adapter.native_tool_owner=False;adapter.context_tokens=32768
        adapter.host_only_exchange=True
        scenario.resolver.executors['model-route:backup']=adapter
        scenario.backup=adapter
        _create_route_bound_capsule(scenario.fabric,capsule_id='backup',capsule_kind='worker',model_route_ref='model-route:backup')
    scenario.resolver.configured_model_routes = lambda:[{'route_ref':ref,'provider_id':executor.route.provider_id,
        'model':executor.route.model,'privacy':executor.route.privacy,'context_tokens':executor.context_tokens,
        'supported_roles':['worker','reviewer']} for ref,executor in scenario.resolver.executors.items()]
    scenario.resolver.route_statuses = lambda:[{'route_ref':ref,'published':True,'available_capacity':2,'active_health':None}
                                              for ref in scenario.resolver.executors]
    return scenario


def _policy(**changes):
    return {'retry_once':True,'fallback_capsules':{},'minimum_context_tokens':16384,'privacy':'local_only',**changes}


def _own_provider_backup(tmp_path, code, persistent, usage=None):
    """A connected route at another provider that no workload names: the pool, not a planner's backup."""
    scenario = _scenario(tmp_path, code=code, persistent=persistent, backup=True)
    # Another provider. The test adapter reports its endpoint from a provider name ending in "worker".
    scenario.backup.route = replace(scenario.backup.route, provider_id='resolved.other-worker')
    rows = scenario.resolver.configured_model_routes
    scenario.resolver.configured_model_routes = lambda: [
        {**row, 'usage_policy': usage} if usage and row['route_ref'] == 'model-route:worker' else row for row in rows()]
    return scenario


def test_the_same_agent_moves_to_the_next_connected_route(tmp_path):
    scenario = _own_provider_backup(tmp_path, 'unsupported_tool_calls', True)
    scenario.create(failure_recovery=_policy(retry_once=False))
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    decision, = result['rounds'][1]['recovery']['decisions']
    assert decision == {'workload_id': 'wa', 'from_capsule_id': 'workflow-wa', 'to_capsule_id': 'workflow-wa',
                        'code': 'unsupported_tool_calls', 'action': 'fallback', 'to_route_ref': 'model-route:backup'}
    assert len(scenario.backup.requests) == 1 and result['outputs']['wa']['capsule_id'] == 'workflow-wa'
    snapshot = scenario.controller._journal(scenario.workflow_id).snapshot()
    moved = next(row for row in snapshot['rounds'][1]['workloads'] if row['workload_id'] == 'wa')
    assert moved['model_route_ref'] == 'model-route:backup'
    capsule = next(row for row in scenario.fabric.agent_graph.snapshot().capsules if row.capsule_id == 'workflow-wa')
    assert capsule.model_route_ref == 'model-route:worker'  # Only that workload moved; the agent's own route is kept.
    before = scenario.counts().copy()
    assert scenario.run()['status'] == 'accepted' and scenario.counts() == before


def test_a_held_login_is_left_out_of_the_pool(tmp_path, monkeypatch):
    monkeypatch.setenv('AR_HARNESS_BACKUP_HELD_PROVIDERS', 'resolved.other-worker')
    scenario = _own_provider_backup(tmp_path, 'unsupported_tool_calls', True)
    scenario.create(failure_recovery=_policy(retry_once=False))
    result = scenario.run()
    assert result['status'] == 'blocked' and not scenario.backup.requests


def test_a_route_whose_learned_ceiling_is_too_small_is_left_out_of_the_pool(tmp_path, monkeypatch):
    from agent_rocko import model_route_cooling
    monkeypatch.setattr(model_route_cooling, '_ceilings', {})
    scenario = _own_provider_backup(tmp_path, 'unsupported_tool_calls', True)
    # Source332a review F5: a ceiling is learned for one route's model, by its whole key.
    route = scenario.backup.route
    model_route_cooling.learn_ceiling(route.provider_id, 8000, origin=route.endpoint_origin, model=route.model)
    scenario.create(failure_recovery=_policy(retry_once=False))  # Needs 16384; the route takes 8000 a minute.
    result = scenario.run()
    assert result['status'] == 'blocked' and not scenario.backup.requests


def test_a_route_whose_learned_ceiling_is_big_enough_stays_in_the_pool(tmp_path, monkeypatch):
    from agent_rocko import model_route_cooling
    monkeypatch.setattr(model_route_cooling, '_ceilings', {})
    scenario = _own_provider_backup(tmp_path, 'unsupported_tool_calls', True)
    # Source332a review F5: a ceiling is learned for one route's model, by its whole key.
    route = scenario.backup.route
    model_route_cooling.learn_ceiling(route.provider_id, 60000, origin=route.endpoint_origin, model=route.model)
    scenario.create(failure_recovery=_policy(retry_once=False))
    result = scenario.run()
    assert result['status'] == 'accepted' and scenario.backup.requests


def test_agents_recovering_together_take_different_pool_routes(tmp_path):
    scenario = _own_provider_backup(tmp_path, 'unsupported_tool_calls', True)
    extra = _Adapter('worker', lambda doc: json.dumps({'worker': doc['assignment']['workload_id'], 'ok': True}))
    extra.route = replace(extra.route, provider_id='resolved.third-worker', model='third-model')
    extra.native_tool_owner = False
    extra.context_tokens = 32768
    extra.host_only_exchange = True
    scenario.resolver.executors['model-route:third'] = extra

    def work(document):  # Both workers fail together on their own route.
        raise ModelProviderError('unsupported_tool_calls', 'test failure')
    scenario.worker.reply = work
    scenario.create(failure_recovery=_policy(retry_once=False))
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    moved = {row['workload_id']: row.get('to_route_ref') for row in result['rounds'][1]['recovery']['decisions']}
    assert sorted(moved) == ['wa', 'wb'] and sorted(moved.values()) == ['model-route:backup', 'model-route:third']
    assert len(scenario.backup.requests) == 1 and len(extra.requests) == 1


def test_a_free_route_gets_the_next_route_not_a_retry(tmp_path):
    scenario = _own_provider_backup(tmp_path, 'transport_error', False, usage='free_tier')
    scenario.create(failure_recovery=_policy(retry_once=True))
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    decision, = result['rounds'][1]['recovery']['decisions']
    assert decision['action'] == 'fallback' and decision['to_route_ref'] == 'model-route:backup'
    assert scenario.counts()['wa'] == 1 and len(scenario.backup.requests) == 1


def test_a_free_route_with_nowhere_else_to_go_stops_without_a_retry(tmp_path):
    scenario = _scenario(tmp_path)
    rows = scenario.resolver.configured_model_routes
    scenario.resolver.configured_model_routes = lambda: [
        {**row, 'usage_policy': 'free_tier'} if row['route_ref'] == 'model-route:worker' else row for row in rows()]
    scenario.create(failure_recovery=_policy(retry_once=True))
    result = scenario.run()
    assert result['status'] == 'blocked', result
    assert scenario.counts()['wa'] == 1


def test_omitted_recovery_is_on_and_null_turns_it_off():
    from agent_rocko.orchestration_workflow_plan import normalize_policy
    from agent_rocko.workflow_failure_recovery import DEFAULT_RECOVERY
    assert normalize_policy({})['failure_recovery'] == DEFAULT_RECOVERY
    assert normalize_policy({'failure_recovery': None})['failure_recovery'] is None
    assert normalize_policy(normalize_policy({'failure_recovery': None}))['failure_recovery'] is None
    assert normalize_policy({'failure_recovery': _policy()})['failure_recovery'] == _policy()
    with pytest.raises(ValueError):
        normalize_policy({'failure_recovery': _policy(privacy='anywhere')})


@pytest.mark.parametrize('named', [False, True])
def test_a_workflow_that_names_no_recovery_retries_and_finishes(tmp_path, named):
    scenario = _scenario(tmp_path)
    scenario.create(**({'failure_recovery': None} if named else {}))
    result = scenario.run()
    if named:  # null: off, as an omitted policy was before.
        assert result['status'] == 'blocked' and scenario.counts()['wa'] == 1
        return
    assert result['status'] == 'accepted', result['reason']
    decision, = result['rounds'][1]['recovery']['decisions']
    assert decision['action'] == 'retry' and scenario.counts()['wa'] == 2


@pytest.mark.parametrize('backup_privacy', ['remote_allowed', 'local_only'])
def test_default_recovery_keeps_the_failed_routes_own_privacy(tmp_path, backup_privacy):
    scenario = _own_provider_backup(tmp_path, 'unsupported_tool_calls', True)
    assert scenario.worker.route.privacy == 'local_only'
    scenario.backup.route = replace(scenario.backup.route, privacy=backup_privacy)
    scenario.create()
    result = scenario.run()
    if backup_privacy == 'remote_allowed':  # Local work never moves to a remote route.
        assert result['status'] == 'blocked' and not scenario.backup.requests
        return
    assert result['status'] == 'accepted', result['reason']
    decision, = result['rounds'][1]['recovery']['decisions']
    assert decision['to_route_ref'] == 'model-route:backup' and len(scenario.backup.requests) == 1


def test_a_review_behind_a_host_test_is_compared_with_the_tested_work():
    from agent_rocko.workflow_failure_recovery import require_independent_reviews, reviewed_authors
    plan = [{'workload_id': 'w', 'role': 'worker', 'depends_on': []},
            {'workload_id': 't', 'role': 'worker', 'depends_on': ['w'], 'test_command': ['pytest']},
            {'workload_id': 'r', 'role': 'reviewer', 'depends_on': ['t']}]
    by_id = {row['workload_id']: row for row in plan}
    assert reviewed_authors(['t'], by_id) == ['w']
    own, other = (('m1',), ('p1', 'm1')), (('m2',), ('p2', 'm2'))
    require_independent_reviews(plan, lambda spec: {'w': own, 'r': other}[spec['workload_id']])
    with pytest.raises(ValueError, match='recovery_reviewer_not_independent'):
        require_independent_reviews(plan, lambda spec: own)


def test_a_rate_limited_reviewer_retries_then_moves_to_the_next_connected_route(tmp_path):
    """P108's lost review: HTTP 429 on the reviewer, no backup named. It retries once, then reviews elsewhere."""
    scenario = _scenario(tmp_path)
    good = scenario.reviewer.reply

    def review(document):
        if document['assignment']['workload_id'] == 'ra':
            raise ModelProviderError('upstream_status', 'rate limited', status_code=429)
        return good(document)

    scenario.reviewer.reply = review
    other = _Adapter('reviewer', good)
    other.route = replace(other.route, provider_id='resolved.other-reviewer', model='other-review-model')
    other.native_tool_owner, other.context_tokens, other.host_only_exchange = False, 32768, True
    scenario.resolver.executors['model-route:other-review'] = other
    scenario.create(max_repair_rounds=4, failure_recovery=_policy(retry_once=True))
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    decisions = [row for entry in result['rounds'] for row in entry.get('recovery', {}).get('decisions', [])
                 if row['workload_id'] == 'ra']
    assert [row['action'] for row in decisions] == ['retry', 'fallback']
    assert decisions[-1]['to_route_ref'] == 'model-route:other-review' and decisions[-1]['to_capsule_id'] == 'workflow-ra'
    assert len(other.requests) == 1


def test_a_route_move_is_a_fallback_of_the_same_agent():
    from agent_rocko.workflow_failure_recovery import validate_receipt
    row = {'workload_id': 'wa', 'from_capsule_id': 'a', 'to_capsule_id': 'a', 'code': 'timeout', 'action': 'fallback',
           'to_route_ref': 'model-route:backup'}
    validate_receipt({'source_operation_id': 'op', 'decisions': [row]})
    for bad in ({**row, 'action': 'retry'}, {**row, 'to_capsule_id': 'b'}, {**row, 'to_route_ref': 'bad ref!'}):
        with pytest.raises(ValueError):
            validate_receipt({'source_operation_id': 'op', 'decisions': [bad]})


def test_a_route_override_needs_a_recovery_receipt_from_this_round_or_before():
    from agent_rocko.workflow_failure_recovery import WorkflowFailureRecovery
    recovery = WorkflowFailureRecovery(SimpleNamespace(fabric=None))
    source = {'workload_id': 'wa', 'capsule_id': 'a', 'role': 'worker'}
    config = {'original_workloads': [source], 'policy': {}}
    entry = {'round_index': 1, 'context': {'original_workloads': [{**source, 'model_route_ref': 'model-route:backup'}]}}
    receipt = {'round_index': 1, 'recovery': {'source_operation_id': 'op', 'decisions': [
        {'workload_id': 'wa', 'from_capsule_id': 'a', 'to_capsule_id': 'a', 'code': 'timeout', 'action': 'fallback',
         'to_route_ref': 'model-route:backup'}]}}
    with pytest.raises(ValueError, match='unapproved'):
        recovery.validate_plan(config, entry)
    recovery.validate_plan(config, entry, [receipt])
    with pytest.raises(ValueError, match='unapproved'):
        recovery.validate_plan(config, {**entry, 'round_index': 0}, [receipt])
    other = {**entry, 'context': {'original_workloads': [{**source, 'model_route_ref': 'model-route:other'}]}}
    with pytest.raises(ValueError, match='unapproved'):
        recovery.validate_plan(config, other, [receipt])


def test_a_caller_cannot_set_a_route_override(tmp_path):
    scenario = _scenario(tmp_path)
    workloads = [dict(row) for row in scenario.workloads]
    workloads[0]['model_route_ref'] = 'model-route:backup'
    with pytest.raises(ValueError, match='exact operation contract'):
        scenario.fabric._normalize_workload_specs(workloads)
    assert scenario.fabric._normalize_workload_specs(workloads, allow_route_override=True)[0]['model_route_ref'] == 'model-route:backup'


def test_retry_preserves_completed_work_and_survives_restart(tmp_path, monkeypatch):
    scenario=_scenario(tmp_path)
    scenario.create(failure_recovery=_policy())
    original=scenario.controller._prepare
    class Crash(BaseException): pass
    def prepare(*args,**kwargs):
        result=original(*args,**kwargs)
        if kwargs.get('recovery'):raise Crash()
        return result
    monkeypatch.setattr(scenario.controller,'_prepare',prepare)
    with pytest.raises(Crash):scenario.run()
    counts=scenario.counts().copy()
    assert counts['wa']==counts['wb']==1
    controller=OrchestrationWorkflowController(scenario.fabric)
    result=scenario.run(controller)
    assert result['status']=='accepted',result['reason']
    assert scenario.counts()['wa']==2 and scenario.counts()['wb']==scenario.counts()['rb']==1
    assert result['rounds'][1]['recovery']['decisions'][0]['action']=='retry'
    assert result['resource_status']=='clear'
    before=scenario.counts();assert scenario.run(controller)['status']=='accepted';assert scenario.counts()==before


def test_incompatible_model_switches_to_explicit_backup_with_new_binding(tmp_path):
    scenario=_scenario(tmp_path,code='output_budget_exhausted',backup=True)
    review=scenario.reviewer.reply
    advice={'title':'Follow-up check','reason':'Advisory after recovery','workload_ids':['wa']}
    def with_advice(document):
        result=json.loads(review(document))
        if document['round_index']==1:
            result['suggested_tasks']=[advice]
        return json.dumps(result)
    scenario.reviewer.reply=with_advice
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa':['backup']}))
    result=scenario.run()
    assert result['status']=='accepted',result['reason']
    assert scenario.counts()['wa']==1 and len(scenario.backup.payloads)==1
    receipt=result['rounds'][1]['recovery']['decisions'][0]
    assert receipt['action']=='fallback' and receipt['to_capsule_id']=='backup'
    operation=scenario.fabric.operation(result['rounds'][1]['operation_id'])
    assert operation['outputs']['wa']['capsule_id']=='backup'
    assert result['outputs']['wa']['capsule_id']=='backup'
    assert scenario.counts()['wb']==scenario.counts()['rb']==1
    assert result['resource_status']=='clear'
    assert result['suggested_tasks']==[advice]
    snapshot=scenario.controller._journal(scenario.workflow_id).snapshot()
    assert scenario.controller._projection(snapshot,strict_suggestions=True)['suggested_tasks']==[advice]


@pytest.mark.parametrize('limit,expected',[(0,'recovery_budget_exhausted'),(4,'recovery_candidates_exhausted')])
def test_recovery_is_bounded_and_cannot_reset_on_resume(tmp_path,limit,expected):
    scenario=_scenario(tmp_path,persistent=True)
    scenario.create(max_repair_rounds=limit,failure_recovery=_policy())
    result=scenario.run()
    assert result['status']=='blocked' and expected in result['reason']
    assert scenario.counts()['wa']==(1 if limit==0 else 2)
    before=scenario.counts();assert scenario.run()['status']=='blocked';assert before==scenario.counts()


@pytest.mark.parametrize('kind',['native','missing_receipt','effect','unsettled_read','cancelled'])
def test_unproven_or_unsafe_effects_never_replay(tmp_path,monkeypatch,kind):
    scenario=_scenario(tmp_path,code='cancelled' if kind=='cancelled' else 'transport_error')
    if kind=='native':scenario.worker.native_tool_owner=True
    if kind=='missing_receipt':del scenario.worker.native_tool_owner
    scenario.create(failure_recovery=_policy())
    if kind in {'effect','unsettled_read'}:
        real=scenario.controller.failure_recovery._safe_failure
        def inspect(entry,spec,state,events):
            definition=SimpleNamespace(effect='write' if kind=='effect' else 'read_only',definition_sha256='test')
            manifest=scenario.fabric._recursive_tool_manifest
            with monkeypatch.context() as patch:
                patch.setattr(scenario.fabric,'_recursive_tool_manifest',lambda *a:(SimpleNamespace(resolve=lambda *a:SimpleNamespace(definition=definition)),{}))
                fake=SimpleNamespace(event_type='mediated_tool.prepared',event_hash='test',payload={
                    'invocation':{'workload_id':spec['workload_id'],'operation_id':entry['operation_id'],
                        'workload_attempt':state['attempt'],'invocation_id':'tool','tool_id':'test','tool_version':'1.0.0'},
                    'definition_sha256':'test'})
                return real(entry,spec,state,[*events,fake])
            assert manifest  # never dispatch any fake tool
        monkeypatch.setattr(scenario.controller.failure_recovery,'_safe_failure',inspect)
    result=scenario.run()
    assert result['status']=='blocked',result
    assert len(result['rounds'])==1 and scenario.counts()['wa']==1
    assert result['resource_status']=='clear'
    if kind in {'effect','unsettled_read'}:
        assert ('prior_tool_effect_prevents_replay' if kind=='effect' else 'prior_tool_outcome_uncertain') in result['reason']


@pytest.mark.parametrize('hazard',['privacy','reviewer','alias'])
def test_backup_cannot_widen_privacy_or_review_its_own_model(tmp_path,hazard):
    scenario=_scenario(tmp_path,code='output_budget_exhausted',backup=True)
    if hazard=='privacy':scenario.backup.route=replace(scenario.backup.route,privacy='remote_allowed')
    elif hazard=='reviewer':scenario.backup.route=scenario.reviewer.route
    else:scenario.backup.route=scenario.worker.route
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa':['backup']}))
    result=scenario.run()
    expected={'privacy':'recovery_no_eligible_route','reviewer':'recovery_reviewer_not_independent','alias':'recovery_candidates_exhausted'}[hazard]
    assert expected in result['reason'];assert not scenario.backup.payloads


@pytest.mark.parametrize('unavailable',[False,True])
def test_ineligible_first_backup_does_not_hide_later_independent_backup(tmp_path,unavailable):
    scenario=_scenario(tmp_path,code='output_budget_exhausted',backup=True)
    good=scenario.backup
    scenario.resolver.executors['model-route:good']=good
    _create_route_bound_capsule(scenario.fabric,capsule_id='good',capsule_kind='worker',model_route_ref='model-route:good')
    scenario.resolver.executors['model-route:backup']=scenario.reviewer
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa':['backup','good']}))
    if unavailable:
        from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
        resolve=scenario.resolver.resolve
        def without_first(ref,**kwargs):
            if ref=='model-route:backup':
                raise ModelRouteExecutionUnavailable('route_missing','First backup is not available')
            return resolve(ref,**kwargs)
        scenario.resolver.resolve=without_first
    outcome=scenario.run()
    assert outcome['status']=='accepted',outcome['reason']
    assert outcome['rounds'][1]['recovery']['decisions'][0]['to_capsule_id']=='good'
    assert len(good.payloads)==1


def test_existing_and_new_typed_workflow_schemas_stay_distinct():
    from agent_rocko.mediated_application_services import _typed_request
    before=_typed_request('application.orchestrators.create_workflow',discovery_version=30)
    after=_typed_request('application.orchestrators.create_workflow',discovery_version=31)
    assert 'failure_recovery' not in before['schema']['properties']['policy']['properties']
    recovery=after['schema']['properties']['policy']['properties']['failure_recovery']
    assert recovery['additionalProperties'] is False


def test_recovery_turned_off_blocks_at_the_first_failure(tmp_path):
    scenario=_scenario(tmp_path)
    scenario.create(failure_recovery=None)
    result=scenario.run()
    assert result['status']=='blocked';assert scenario.counts()['wa']==1


def test_missing_exchange_proof_cannot_be_inferred_from_mediated_ar_tools(tmp_path):
    scenario=_scenario(tmp_path,code='provider_server_error',backup=True)
    del scenario.worker.host_only_exchange
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa':['backup']}))
    result=scenario.run()
    assert result['status']=='blocked'
    # Source167: recovery is not attempted, and the user sees the workload's own failure, not the recovery code.
    assert result['reason']=='workload_execution_failed:wa'
    assert scenario.counts()['wa']==1 and not scenario.backup.requests


@pytest.mark.parametrize('code,status,expected',[('upstream_status',429,'retry'),('upstream_status',401,'fallback'),
    ('upstream_status',400,'fallback'),('upstream_status',422,'fallback'),('upstream_status',418,'fallback'),('output_budget_exhausted',None,'fallback'),('cancelled',None,None),
    ('resource_release_failed',None,None),('provider_failed',None,'fallback'),('capacity_exhausted',None,'fallback')])
def test_closed_failure_classification(code,status,expected):
    assert failure_action(capture_provider_failure(ModelProviderError(code,'private error text',status_code=status)))==expected


def test_proven_pre_dispatch_busy_is_retryable_but_route_unhealthy_falls_back():
    from agent_rocko.model_provider import ModelRouteBusy
    from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
    assert failure_action(capture_provider_failure(ModelRouteBusy('busy'))) == 'retry'
    assert failure_action(capture_provider_failure(ModelRouteExecutionUnavailable('route_unhealthy', 'load failed'))) == 'fallback'


def test_external_route_does_not_reclassify_an_unproven_capacity_error():
    from types import SimpleNamespace
    from agent_rocko.model_route_execution import _ExternalModelExecutor
    from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable

    def fail(code):
        raise ModelProviderError(code, 'provider reported a failure')

    delegate = SimpleNamespace(route=object(), execute=lambda request: fail('capacity_exhausted'))
    with pytest.raises(ModelProviderError) as error:
        _ExternalModelExecutor(delegate).execute(None)
    # Never a repeat on the same route, since nothing proves the call didn't reach the provider.
    assert failure_action(capture_provider_failure(error.value)) == 'fallback'
    delegate.execute = lambda request: fail('route_unhealthy')
    with pytest.raises(ModelRouteExecutionUnavailable) as error:
        _ExternalModelExecutor(delegate).execute(None)
    assert failure_action(capture_provider_failure(error.value)) == 'fallback'


def test_a_login_marked_out_is_not_called_and_its_agent_moves_to_the_pool(tmp_path, monkeypatch):
    """P123T: Grok was called again 8 minutes after its 402 marked the login out (Source125)."""
    from agent_rocko import model_route_cooling as cooling
    monkeypatch.setattr(cooling, '_rows', {})
    scenario = _own_provider_backup(tmp_path, 'unsupported_tool_calls', False)
    # Nothing is sent, so the receipt can't rest on the adapter's own flags.
    scenario.worker.host_only_exchange, scenario.worker.native_tool_owner = False, True
    cooling.mark_out(scenario.worker.route.provider_id)
    scenario.create(failure_recovery=_policy(retry_once=False))
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    assert scenario.counts().get('wa', 0) == 0, 'The marked-out login was never called.'
    decision = next(row for row in result['rounds'][1]['recovery']['decisions'] if row['workload_id'] == 'wa')
    assert decision['code'] == 'route_unhealthy' and decision['to_route_ref'] == 'model-route:backup'


@pytest.mark.parametrize('paid,role', [(False, 'reviewer'), (True, 'reviewer'), (True, 'worker')])
def test_paid_routes_back_up_a_reviewer_first_only_when_switched_on(tmp_path, monkeypatch, paid, role):
    """P123T: DeepSeek, the funded route, was never offered to the failed Grok reviewer (Source126)."""
    from agent_rocko.model_provider import ModelProviderError
    from agent_rocko.workflow_failure_recovery import PAID_REVIEWER_ENV
    from .test_orchestration_workflow import _Adapter
    scenario = _scenario(tmp_path)
    scenario.workloads = [s for s in scenario.workloads if s['workload_id'] in {'wa', 'ra'}]
    scenario.worker.reply = lambda doc: json.dumps({'worker': doc['assignment']['workload_id'], 'ok': True})
    review = scenario.reviewer.reply
    def fail(_document):
        raise ModelProviderError('unsupported_tool_calls', 'test failure')
    (scenario.reviewer if role == 'reviewer' else scenario.worker).reply = fail
    class _Hosted(_Adapter):
        def execute(self, request, **kwargs):  # The double answers as a local route; keep this one's privacy.
            return replace(super().execute(request, **kwargs), privacy=self.route.privacy)
    usage = {}
    for ref, provider, policy in (('endpoint:free', 'hosted.free-reviewer', 'free_tier'),
                                  ('endpoint:paid', 'hosted.paid-reviewer', 'metered')):
        adapter = _Hosted('reviewer', review)
        adapter.route = replace(adapter.route, provider_id=provider, model=provider, privacy='remote_allowed')
        adapter.native_tool_owner, adapter.context_tokens, adapter.host_only_exchange = False, 32768, True
        scenario.resolver.executors[ref], usage[ref] = adapter, policy
    rows = scenario.resolver.configured_model_routes
    scenario.resolver.configured_model_routes = lambda: [
        {**row, 'usage_policy': usage[row['route_ref']]} if row['route_ref'] in usage else row for row in rows()]
    if paid:  # On is the default: nothing is exported.
        monkeypatch.delenv(PAID_REVIEWER_ENV, raising=False)
    else:
        monkeypatch.setenv(PAID_REVIEWER_ENV, '0')
    scenario.create(failure_recovery=_policy(retry_once=False, privacy='remote_allowed'))
    result = scenario.run()
    # The switch's whole effect is this choice. Either way the fixture then doesn't admit work on a remote route,
    # so the round after the move stays pending; that's the fixture, and it's the same with the switch off.
    decision, = result['rounds'][1]['recovery']['decisions']
    assert decision['workload_id'] == ('ra' if role == 'reviewer' else 'wa') and decision['action'] == 'fallback'
    # A worker's order is unchanged: a paid route only after a paid failure.
    assert decision['to_route_ref'] == ('endpoint:paid' if paid and role == 'reviewer' else 'endpoint:free')


def test_only_an_unexpired_out_mark_skips_a_route(monkeypatch):
    import time
    from agent_rocko import model_route_cooling as cooling
    monkeypatch.setattr(cooling, '_rows', {})
    cooling.mark_out('xai.grok-cli', seconds=600)
    assert cooling.out_note('xai.grok-cli', 'grok-4.6').startswith('grok-4.6 (xai.grok-cli) is out until ')
    cooling.cool('groq')  # A rate limit waits its turn; it isn't out.
    assert cooling.out_note('groq') is None and cooling.out_note('cohere') is None
    cooling._rows['xai.grok-cli']['until'] = time.time() - 1
    assert cooling.out_note('xai.grok-cli') is None
