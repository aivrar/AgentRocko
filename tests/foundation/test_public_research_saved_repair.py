"""An exhausted fetch grant does not prevent correcting already recorded evidence."""
from dataclasses import replace
from types import SimpleNamespace
import json

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workflow_public_source_evidence import public_source_evidence
from . import test_task_execution_authorization as permissions
from .test_public_research_workflow import setup
from .test_workflow_task_requirements import create_from_user


def test_worker_view_keeps_exact_text_and_completeness_without_repeating_navigation():
    from agent_rocko.workflow_public_repair_evidence import worker_source_view
    result = dict(url='https://example.org/a', text='Exact \"quoted\"\nsource \u03c0',
        text_sha256='a'*64, source_text_sha256='b'*64, start_char=20, next_start_char=44,
        extracted_chars=300, html_truncated=True, truncated=True,
        untrusted_external_content=True, section_index={'headings':[{'title':'Navigation'}]})
    source = dict(tool_id='web.read_page', tool_version='1.0.0', status='succeeded',
                  error_code=None, result=result)
    failure = dict(tool_id='web.read_page',tool_version='1.0.0',status='failed',
                   error_code='blocked',failure_detail='Exact refusal')
    bundle = dict(sources=[source,failure],prior_evidence=[{'evidence':{'sources':[
        source, {**source,'result':{**result,'url':'https://example.org/b'}}]}}])
    before = json.dumps(bundle,sort_keys=True)
    view = worker_source_view('c'*64,bundle)
    assert len(view['sources']) == 3 and view['source_receipt_count'] == 4
    assert view['sources'][0]['result'] == {k:v for k,v in result.items() if k!='section_index'}
    assert view['sources'][1] == failure
    assert view['sources'][2]['result']['url'] == 'https://example.org/b'
    assert view['instruction_authority'] is False and view['source_bundle_sha256']=='c'*64
    assert json.dumps(bundle,sort_keys=True) == before


def _case(tmp_path, monkeypatch, *, version=None, rounds=1, extra_read=False, interrupt=None):
    scenario, runtime, transport = setup(tmp_path, monkeypatch)
    scenario.mode = 'always_reject'
    authority = scenario.fabric.task_execution_authority
    authority.grant(permissions.USER, capsule_id='rocko', request_id='requirements-user',
        prompt=permissions.PROMPT,
        options={'mode':'full_auto', 'max_effects':1, 'allow_public_research':True})
    with monkeypatch.context() as patch:
        if version is not None:
            patch.setattr('agent_rocko.orchestration_workflow.CURRENT_WORKFLOW_CONTEXT_VERSION', version)
        create_from_user(scenario, runtime, permissions.PROMPT)
    execute = scenario.worker.execute
    calls = []
    def worker(request, **kwargs):
        result = execute(request, **kwargs)
        calls.append(request)
        if len(calls) == 1:
            return replace(result, content='', finish_reason='tool_calls', tool_calls=(
                ModelToolCall('first-search', 'web_search', {'query':'public reference', 'max_results':1}),))
        if extra_read and len(calls) == 3:
            return replace(result, content='', finish_reason='tool_calls', tool_calls=(
                ModelToolCall('extra-search', 'web_search', {'query':'unnecessary extra search', 'max_results':1}),))
        if scenario.worker.payloads[-1]['round_index'] == rounds:
            return replace(result, content=json.dumps({'worker':'wa', 'ok':True}))
        return result
    scenario.worker.execute = worker
    review = scenario.reviewer.reply
    def inspect(document):
        result = review(document)
        if interrupt and document['round_index'] == 0:
            if interrupt == 'revoke':
                authority.revoke(permissions.USER, capsule_id='rocko', request_id='requirements-user')
            else:
                monkeypatch.setattr('agent_rocko.task_execution_authorization.time',
                                    SimpleNamespace(time_ns=lambda:10**20))
        return result
    scenario.reviewer.reply = inspect
    return scenario, transport, calls


@pytest.mark.parametrize('rounds,extra_read', [(1,False), (2,False), (1,True)])
def test_exhausted_research_grant_repairs_from_exact_saved_sources(tmp_path, monkeypatch, rounds, extra_read):
    scenario, transport, calls = _case(tmp_path, monkeypatch, rounds=rounds, extra_read=extra_read)
    authority = scenario.fabric.task_execution_authority
    result = scenario.run()
    assert result['status'] == 'accepted', result
    expected_calls = 2 + rounds + int(extra_read)
    assert len(transport.calls) == 1 and len(calls) == expected_calls
    repair = next(row for row in scenario.worker.payloads if row['round_index'] == 1)['previous_own_output']['public_source_evidence']
    original = scenario.reviewer.payloads[0]['dependencies'][0]['public_source_evidence']
    assert repair['source_bundle_sha256'] == scenario.reviewer.payloads[0]['dependencies'][0]['artifact_sha256']
    assert repair['sources'][0]['result'] == original['sources'][0]['result']
    assert repair['source_receipt_count'] == len(original['sources'])
    reviewed = scenario.reviewer.payloads[-1]['dependencies'][0]['public_source_evidence']
    assert reviewed['sources'] == []  # A denied, unprepared call is not source evidence.
    if extra_read:
        stream = scenario.fabric._operation_authority(result['outputs']['wa']['operation_id']).stream_id
        denied = [event for event in scenario.fabric.event_store.read_stream(stream)
                  if event.event_type == 'mediated_tool.failed' and event.payload.get('decision') == 'deny']
        assert len(denied) == 1 and denied[0].payload.get('prepared_event_hash') is None
    assert len(reviewed['prior_evidence']) == rounds
    assert reviewed['prior_evidence'][-1]['evidence'] == original
    assert reviewed['prior_evidence'][-1]['evidence_sha256'] == scenario.reviewer.payloads[0]['dependencies'][0]['artifact_sha256']
    assert 'docs.example.org/guide' in json.dumps(repair)
    assert authority.status(permissions.USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
    assert scenario.run()['status'] == 'accepted' and len(calls) == expected_calls
    snapshot = scenario.controller._journal(scenario.workflow_id).snapshot()
    last = snapshot['rounds'][-1]
    saved = scenario.fabric.operation(last['operation_id'])
    assert scenario.controller._suggestions(snapshot['config'], [(last,saved)], strict=True)
    # The citation is reconstructed from canonical attempts, never the model's text.
    digest, rebuilt = public_source_evidence(scenario.fabric, result['outputs']['wa'],
        workflow_context=last['context'], owner_capsule_id='rocko')
    assert rebuilt == reviewed
    assert digest == scenario.reviewer.payloads[-1]['dependencies'][0]['artifact_sha256']
    stream = scenario.fabric._operation_authority(result['outputs']['wa']['operation_id']).stream_id
    policy = next(e.payload for e in scenario.fabric.event_store.read_stream(stream)
                  if e.event_type == 'mediated_model_turn.context_policy' and e.payload['workload_id']=='wa')
    assert policy['base_evidence_reply_budget'] == 1
    with monkeypatch.context() as patch:
        patch.setattr('agent_rocko.workflow_public_repair_evidence.EVIDENCE_LIMIT', 100)
        with pytest.raises(ValueError, match='byte bound'):
            public_source_evidence(scenario.fabric, result['outputs']['wa'],
                workflow_context=last['context'], owner_capsule_id='rocko')
    permissions._clear(scenario.broker)


@pytest.mark.parametrize('version,interrupt', [(8,None), (9,'revoke'), (9,'expire')])
def test_saved_repair_keeps_legacy_exhaustion_and_live_permission_checks(tmp_path, monkeypatch, version, interrupt):
    scenario, transport, calls = _case(tmp_path, monkeypatch, version=version, interrupt=interrupt)
    result = scenario.run()
    assert result['status'] == 'blocked', result
    assert len(transport.calls) == 1 and len(calls) == 2
    assert len(scenario.reviewer.payloads) == 1
    permissions._clear(scenario.broker)


def test_source_lineage_refuses_foreign_owner_origin_round_and_altered_receipts(tmp_path, monkeypatch):
    scenario, _, _ = _case(tmp_path, monkeypatch)
    result = scenario.run()
    assert result['status'] == 'accepted'
    context = scenario.controller._journal(scenario.workflow_id).snapshot()['rounds'][-1]['context']
    receipt = result['outputs']['wa']
    read_plan = scenario.fabric._operation_plan
    from agent_rocko.orchestration_workflow_plan import canonical_bytes, make_context
    for problem in ('owner', 'origin', 'round', 'receipt'):
        def tamper(operation_id):
            plan = json.loads(canonical_bytes(read_plan(operation_id)))
            if operation_id == receipt['operation_id']:
                if problem == 'owner':
                    plan['owner_capsule_id'] = 'other-owner'
                else:
                    ctx = plan['workflow_context']
                    if problem == 'origin':
                        ctx['original_request']['origin']['event_hash'] = 'f'*64
                    elif problem == 'round':
                        ctx['round_index'] = 0
                    else:
                        ctx['prior_outputs']['wa']['attempt'] += 1
                    plan['workflow_context'] = make_context(ctx['workflow_id'], ctx['round_index'],
                        ctx['original_workloads'], ctx['prior_outputs'], ctx['blocking_findings'],
                        original_request=ctx['original_request'], context_version=9)
            return plan
        with monkeypatch.context() as patch:
            patch.setattr(scenario.fabric, '_operation_plan', tamper)
            with pytest.raises(ValueError, match='verification'):
                public_source_evidence(scenario.fabric, receipt,
                    workflow_context=context, owner_capsule_id='rocko')
    permissions._clear(scenario.broker)


def test_saved_evidence_requires_exact_prepared_consumer_and_source_plan(tmp_path, monkeypatch):
    from agent_rocko.orchestration_workflow_plan import canonical_bytes, make_context
    scenario, _, _ = _case(tmp_path, monkeypatch)
    result = scenario.run()
    assert result['status'] == 'accepted'
    context = scenario.controller._journal(scenario.workflow_id).snapshot()['rounds'][-1]['context']
    previous = context['prior_outputs']['wa']
    # This is canonical and has the right owner/task, but was never prepared.
    invented = make_context(context['workflow_id'], context['round_index'],
        context['original_workloads'], context['prior_outputs'], [],
        original_request=context['original_request'], context_version=context['schema_version'])
    assert invented != context
    with pytest.raises(ValueError, match='verification'):
        public_source_evidence(scenario.fabric, previous, workflow_context=invented, owner_capsule_id='rocko')
    read_plan = scenario.fabric._operation_plan
    def changed_plan(operation_id):
        plan = json.loads(canonical_bytes(read_plan(operation_id)))
        if operation_id == previous['operation_id']:
            plan['workloads'][0]['prompt'] += ' Unprepared change.'
        return plan
    monkeypatch.setattr(scenario.fabric, '_operation_plan', changed_plan)
    with pytest.raises(ValueError, match='verification'):
        public_source_evidence(scenario.fabric, previous, workflow_context=context, owner_capsule_id='rocko')
    permissions._clear(scenario.broker)
