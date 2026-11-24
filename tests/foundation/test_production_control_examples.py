"""Published producer controls restore a completed notice without repeating work."""
import json

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.application_services import ApplicationServiceContext, ApplicationPrincipal
from .test_production_stage_delivery import scenario, USER, _completed_saved_production  # noqa: F401


def test_status_exposes_saved_continuation_facts_without_mutation_or_notice_drift(scenario):  # noqa: F811
    s = scenario
    context = ApplicationServiceContext('continuation-status', ApplicationPrincipal.internal(
        'capsule/rocko', ('tts:invoke', 'tts:manage', 'vme:projects', 'vme:render', 'vme:timeline')))
    initial = s.producer._load('stage-story', 'capsule/rocko')
    snapshot = s.notice.as_dict()['stage']['snapshot']

    def check(enrolled, stopped):
        before = s.producer._load('stage-story', 'capsule/rocko')
        for summary in (False, True):
            result = s.registry.invoke('vme.production', context,
                {'action': 'status', 'production_id': 'stage-story', 'summary': summary})
            assert result.ok, result
            continuation = result.result['automatic_continuation']
            assert continuation['enrolled'] is enrolled
            assert continuation['stop_requested'] is stopped
            if enrolled:
                delivery = continuation['delivery']
                assert delivery['schema_version'] == 1
                assert delivery['production_id'] == 'stage-story'
                assert delivery['root_id'] == before.document['stage_delivery']['root_id']
                assert delivery['request_id'] == s.notice.request_id
                assert delivery['project_revision'] == snapshot['review']['revision']
                assert delivery['project_change_token'] == snapshot['review']['change_token']
            else:
                assert 'delivery' not in continuation
        assert s.producer._load('stage-story', 'capsule/rocko') == before
        assert s.delivery._snapshot(before) == snapshot, 'Saved callback identity must stay exact'

    check(True, False)
    stopped = s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    check(True, True)
    resumed = s.producer._save(stopped, stage_auto_stopped=False)
    check(True, False)
    s.producer._save(resumed, stage_delivery=None)
    check(False, False)
    assert s.producer._load('stage-story', 'capsule/rocko').document['receipts'] == initial.document['receipts']


def test_published_cancel_resume_controls_restore_only_completion_notice(scenario):  # noqa: F811
    s = scenario
    original = _completed_saved_production(s)
    examples = load_api_examples()['examples']
    requests = []
    for action in ('cancel', 'resume'):
        example = next(item for item in examples if item['id'] == 'creator-production-' + action)
        assert example['method'] == 'POST' and example['path'] == '/api/v1/vme/production'
        requests.append({**example['payload'], 'production_id': 'stage-story'})
    s.worker.responses.extend([
        ('', (ModelToolCall('schema-control', 'tool_schema', {'tool_id': 'application.vme.production'}),)),
        ('', (ModelToolCall('stop-notices', 'application_vme_production', {'payload': (requests[0])}),)),
        ('', (ModelToolCall('resume-notices', 'application_vme_production', {'payload': (requests[1])}),)),
        ('Completion notice restored; saved work was reused.', ())])
    result = s.registry.invoke('orchestrators.chat', ApplicationServiceContext('control-example-send', USER),
        dict(action='send', capsule_id='rocko', request_id='control-example-task', stream=False,
            prompt='Stop then restore the completed notice; keep saved media unchanged.',
            execution_policy={'mode': 'full_auto', 'max_effects': 8}))
    assert result.ok and result.result['status'] == 'completed', result
    current = s.producer._load('stage-story', 'capsule/rocko')
    assert current.document['state'] == 'completed' and not current.document['stage_auto_stopped']
    assert current.document['stage_delivery'] != original.document['stage_delivery']
    excluded = {'stage_delivery', 'stage_auto_stopped'}
    assert {k:v for k,v in current.document.items() if k not in excluded} == {k:v for k,v in original.document.items() if k not in excluded}
    saved, notice = s.delivery._publish(current)
    s.worker.responses.append(('The exact saved video is available.', ()))
    assert s.delivery.deliver_one(saved, notice).document['state'] == 'delivered'
    assert s.producer._load('stage-story', 'capsule/rocko') == current
