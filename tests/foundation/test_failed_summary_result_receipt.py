"""Failed model summaries still expose exact accepted work, without effect replay."""
import json

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.harness_context import project_harness_context
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_workflow_completion_delivery import _completed_without_delivery
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('lost_delivery_receipt,prior_work', [(False, False), (True, False), (False, True)])
def test_summary_timeout_retains_exact_results_once_across_restart(tmp_path, monkeypatch, lost_delivery_receipt, prior_work):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    original = scenario.controller.read(scenario.workflow_id)
    model_calls = []

    def timeout(request, **kwargs):
        model_calls.append(request.request_id)
        if prior_work:
            capsule = scenario.fabric._chat_capsule('rocko')
            runtime.store.append_command(command_id='prior-effect-receipt', command={'fixture': True},
                stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
                operation_id=None, correlation_id=request.request_id,
                events=(HarnessEventSpec('chat.work.saved', {'content': 'exact earlier effect receipt'}),))
        raise ModelProviderError('timeout', 'fixture failure')

    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', timeout)
    write = runtime.delivery.journal.update_delivery
    refused = []

    def fail_write(*args, **kwargs):
        if args[2] == 'failed' and lost_delivery_receipt and not refused:
            refused.append(True)
            raise OSError('lost terminal receipt after saved result')
        return write(*args, **kwargs)

    monkeypatch.setattr(runtime.delivery.journal, 'update_delivery', fail_write)
    if lost_delivery_receipt:
        with pytest.raises(OSError, match='lost terminal'):
            runtime.delivery.deliver_one(scenario.workflow_id)
    else:
        assert runtime.delivery.deliver_one(scenario.workflow_id)['state'] == 'failed'
    restarted = BoundedWorkflowRuntime(scenario.controller)
    failed = restarted.delivery.deliver_one(scenario.workflow_id)
    assert failed['state'] == 'failed' and failed['reason'] == 'provider_timeout'
    assert len(model_calls) == 1
    capsule = scenario.fabric._chat_capsule('rocko')
    events = runtime.store.read_correlation(session_stream_id(capsule.session), failed['request_id'])
    notes = [event for event in events if event.event_type == 'chat.work.saved'
             and event.payload.get('workflow_result_notice') == failed['request_id']]
    assert len(notes) == 1
    note = json.loads(notes[0].payload['content'])
    assert note['status'] == 'accepted' and note['summary_status'] == 'failed'
    assert note['instruction_authority'] is False
    assert note['output_count'] == 2 and note['omitted_output_count'] == 0
    if prior_work:
        assert note['summary_turn_saved_work'] == 'exact earlier effect receipt'
    for ref in note['output_references']:
        exact = original['outputs'][ref['workload_id']]
        assert ref['operation_id'] == exact['operation_id']
        assert ref['artifact']['sha256'] == exact['artifact']['sha256']
    turn = scenario.fabric.transcript(capsule_id='rocko')['turns'][-1]
    assert turn['status'] == 'failed' and turn['assistant'] is None
    assert turn['saved_work']['content'] == notes[0].payload['content']
    context = project_harness_context(events)
    assert any(notes[0].payload['content'] in message.content for message in context.messages)
    assert scenario.controller.read(scenario.workflow_id) == {
        **original,
        'request_limits': {
            **original['request_limits'],
            'automatic_turns': original['request_limits']['automatic_turns'] + 1,
        },
    }
    _clear(scenario.broker)


def test_saved_notice_rejects_owner_mismatch_and_requires_canonical_failure(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = _completed_without_delivery(scenario, runtime)
    config = journal.snapshot()['config']
    notice = runtime.completion_notice(scenario.workflow_id)
    with pytest.raises(ValueError, match='recipient'):
        runtime.delivery._save_failed_summary_result(scenario.workflow_id,
            {**config, 'owner_capsule_id': 'unrelated-owner'}, notice)
    # No canonical failed notification exists; do not create a chat turn or claim delivery.
    runtime.delivery._save_failed_summary_result(scenario.workflow_id, config, notice)
    assert scenario.fabric.transcript(capsule_id='rocko')['turns'] == []
    assert scenario.bootstrap_worker.requests == []
    _clear(scenario.broker)
