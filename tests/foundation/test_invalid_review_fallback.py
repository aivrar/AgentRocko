"""Malformed review output can switch only its approved reviewer, once and safely."""
from dataclasses import replace
import json

import pytest

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from .test_workflow_failure_recovery import _scenario, _policy
from .test_orchestration_workflow import _Adapter
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_orchestration_workflow_runtime import _clear


BAD = '{"name":"search_tool","arguments":{"query":"saved hardware","limit":10}}'
HOST_TEST = {'runtime': 'python', 'arguments': ['-m', 'unittest', 'discover', '-s', 'tests'], 'timeout_seconds': 60}


def _row(wid, role, depends_on=(), test=False):
    row = dict(workload_id=wid, role=role, depends_on=list(depends_on))
    if test:
        row['test_command'] = dict(HOST_TEST)
    return row


def _identities(models):
    from agent_rocko.model_provider import ModelRoute
    def identity_of(row):
        if 'test_command' in row:
            # What asking a finished host test for its model receipt does (P108's fourth job).
            raise ValueError('recorded_output_receipt_invalid')
        model = models[row['workload_id']]
        return ModelRoute('provider-' + model, 'https://' + model + '.example', model, 'remote_allowed').review_identity
    return identity_of


def test_a_finished_host_test_does_not_block_recovering_its_reviewer():
    from agent_rocko.workflow_failure_recovery import require_independent_reviews
    effective = [_row('suite', 'worker', test=True), _row('sample', 'worker', ['suite'], test=True),
                 _row('review', 'reviewer', ['suite', 'sample'])]
    require_independent_reviews(effective, _identities({'review': 'b'}))


def test_a_reviewer_on_its_workers_model_is_still_refused_beside_a_host_test():
    from agent_rocko.workflow_failure_recovery import require_independent_reviews
    effective = [_row('edit', 'worker'), _row('suite', 'worker', ['edit'], test=True),
                 _row('review', 'reviewer', ['edit', 'suite'])]
    with pytest.raises(ValueError, match='recovery_reviewer_not_independent'):
        require_independent_reviews(effective, _identities({'edit': 'a', 'review': 'a'}))
    require_independent_reviews(effective, _identities({'edit': 'a', 'review': 'b'}))


def review(document, *, reject=False):
    return json.dumps(dict(schema_version=2, plan_sha256=document['plan_sha256'],
        verdict='rejected' if reject else 'approved', summary='Checked exact supplied outputs.',
        evidence_sha256=[row['artifact_sha256'] for row in document['dependencies']],
        blocking_findings=[dict(workload_id='wa',kind='repairable',detail='Content defect.')] if reject else [],
        suggested_tasks=[]))


def setup(tmp_path, monkeypatch, *, policy=True, legacy=False, backup_bad=False, reject=False, rounds=2):
    scenario=_scenario(tmp_path)
    scenario.workloads=[row for row in scenario.workloads if row['workload_id'] in {'wa','ra'}]
    scenario.worker.reply=lambda doc:json.dumps(dict(worker='wa',ok=True))
    scenario.reviewer.reply=lambda doc: review(doc,reject=True) if reject else BAD
    backup=_Adapter('reviewer', lambda doc:BAD if backup_bad else review(doc))
    backup.route=replace(backup.route,model='independent-backup-reviewer')
    backup.native_tool_owner=False;backup.context_tokens=32768;backup.host_only_exchange=True
    scenario.resolver.executors['model-route:review-backup']=backup
    _create_route_bound_capsule(scenario.fabric,capsule_id='review-backup',
        capsule_kind='reviewer',model_route_ref='model-route:review-backup')
    with monkeypatch.context() as patch:
        if legacy:
            patch.setattr('agent_rocko.orchestration_workflow.CURRENT_WORKFLOW_CONTEXT_VERSION',17)
        options={'max_repair_rounds':rounds}
        if policy:
            options['failure_recovery']=_policy(retry_once=False,fallback_capsules={'ra':['review-backup']})
        else:
            options['failure_recovery']=None  # Off: an omitted policy now means on.
        scenario.create(**options)
    return scenario,backup


def test_malformed_review_uses_only_backup_and_preserves_workers_and_rejected_result(tmp_path,monkeypatch):
    scenario,backup=setup(tmp_path,monkeypatch)
    result=scenario.run()
    assert result['status']=='accepted',result
    assert scenario.counts()['wa']==1 and len(scenario.reviewer.payloads)==len(backup.payloads)==1
    decision,=result['rounds'][1]['recovery']['decisions']
    assert decision['action']=='fallback' and decision['code']=='review_contract_invalid'
    assert decision['to_capsule_id']=='review-backup'
    snapshot=scenario.controller._journal(scenario.workflow_id).snapshot()
    assert [row['workload_id'] for row in snapshot['rounds'][1]['workloads']]==['ra']
    first=scenario.fabric.operation(result['rounds'][0]['operation_id'])
    assert result['outputs']['wa']==first['outputs']['wa']
    config=scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    assert config['context_version']==20
    capsule=next(row for row in scenario.fabric.agent_graph.snapshot().capsules
                 if row.capsule_id=='workflow-ra')
    from agent_rocko.harness_event_store import operation_stream_id
    events=scenario.fabric.event_store.read_stream(operation_stream_id(capsule.session,first['operation']['operation_id']))
    rejected=[event for event in events if event.event_type=='recursive.model.output-rejected']
    assert len(rejected)==1 and rejected[0].payload['result']['content']==BAD
    assert any(event.event_type=='recursive.model.failed' and event.payload['host_tools_only'] is True for event in events)
    before=scenario.counts().copy()
    assert scenario.run()['status']=='accepted' and scenario.counts()==before and len(backup.payloads)==1
    _clear(scenario.broker)


@pytest.mark.parametrize('legacy,policy',[(True,True),(False,False)])
def test_legacy_or_no_recovery_keeps_the_original_invalid_review_block(tmp_path,monkeypatch,legacy,policy):
    scenario,backup=setup(tmp_path,monkeypatch,legacy=legacy,policy=policy)
    result=scenario.run()
    assert result['status']=='blocked'
    assert result['reason']=='review_or_output_invalid:review fields differ from exact v2 contract'
    assert scenario.counts()['wa']==1 and len(backup.payloads)==0
    _clear(scenario.broker)


def test_valid_rejection_never_switches_reviewer(tmp_path,monkeypatch):
    scenario,backup=setup(tmp_path,monkeypatch,reject=True,rounds=0)
    result=scenario.run()
    assert result['status']=='blocked' and result['reason']=='repair_budget_exhausted'
    assert len(backup.payloads)==0 and scenario.counts()['wa']==1
    _clear(scenario.broker)


def test_invalid_backup_is_bounded_without_repeating_workers(tmp_path,monkeypatch):
    scenario,backup=setup(tmp_path,monkeypatch,backup_bad=True)
    result=scenario.run()
    assert result['status']=='blocked' and 'recovery_candidates_exhausted' in result['reason']
    assert len(result['rounds'])==2 and len(backup.payloads)==1 and scenario.counts()['wa']==1
    _clear(scenario.broker)


def test_evidence_integrity_failure_never_becomes_review_contract_recovery(tmp_path,monkeypatch):
    scenario,backup=setup(tmp_path,monkeypatch)
    def corrupted(*_args, **_kwargs):raise ValueError('Corrupted observation snapshot')
    monkeypatch.setattr('agent_rocko.workflow_observation_evidence.observation_evidence',corrupted)
    result=scenario.run()
    assert result['status']=='blocked' and len(result['rounds'])==1
    assert len(scenario.reviewer.payloads)==len(backup.payloads)==0 and scenario.counts()['wa']==1
    _clear(scenario.broker)


def test_restart_reuses_committed_backup_choice(tmp_path,monkeypatch):
    scenario,backup=setup(tmp_path,monkeypatch)
    prepare=scenario.controller._prepare
    class Crash(BaseException):pass
    def after_commit(*args,**kwargs):
        result=prepare(*args,**kwargs)
        if kwargs.get('recovery'):raise Crash()
        return result
    monkeypatch.setattr(scenario.controller,'_prepare',after_commit)
    with pytest.raises(Crash):scenario.run()
    result=scenario.run(OrchestrationWorkflowController(scenario.fabric))
    assert result['status']=='accepted',result
    assert scenario.counts()['wa']==1 and len(backup.payloads)==1 and len(result['rounds'])==2
    _clear(scenario.broker)
