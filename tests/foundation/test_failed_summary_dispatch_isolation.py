import errno
import sqlite3

import pytest

import agent_rocko.workflow_completion_delivery as delivery_module
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _until, _clear
from .test_workflow_completion_delivery import _completed_without_delivery, _create


@pytest.mark.parametrize('fault', ['io', 'busy', 'size', 'identity'])
def test_optional_result_note_cannot_halt_independent_dispatch(tmp_path, monkeypatch, fault):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    delivery = runtime.delivery
    delivery.max_parallel = 1
    _completed_without_delivery(scenario, runtime)
    first = scenario.workflow_id
    original = scenario.controller.read(first)
    _create(scenario, runtime, name='independent-completion')
    scenario.controller.run(workflow_id='independent-completion', run_id='second-run')
    runtime._complete(scenario.controller._journal('independent-completion'))
    first_notice = runtime.completion_notice(first)
    model = scenario.bootstrap_worker.execute
    calls = []

    def model_response(request, **kwargs):
        calls.append(request.request_id)
        if request.request_id == first_notice.request_id:
            raise ModelProviderError('timeout', 'simulated summary timeout')
        return model(request, **kwargs)

    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', model_response)
    save_note = delivery._save_failed_summary_result
    append = runtime.store.append_command
    failures = []

    def fail_note(workflow_id, config, notice):
        if workflow_id == first:
            if fault == 'size':
                failures.append('size')
                raise delivery_module._ResultReceiptTooLarge('simulated optional encoding bound')
            if fault == 'identity':
                failures.append('identity')
                return save_note(workflow_id, {**config, 'owner_capsule_id': 'wrong-owner'}, notice)
        return save_note(workflow_id, config, notice)

    def append_note(**kwargs):
        if kwargs['command_id'].startswith('workflow-result-saved-') and fault in {'io', 'busy'}:
            failures.append(fault)
            if fault == 'io':
                raise OSError(errno.EIO, 'private note path must not be exposed')
            error = sqlite3.OperationalError('database is locked')
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise error
        return append(**kwargs)

    monkeypatch.setattr(delivery, '_save_failed_summary_result', fail_note)
    monkeypatch.setattr(runtime.store, 'append_command', append_note)
    try:
        delivery.start()
        _until(lambda: (delivery.journal.delivery('independent-completion') or {}).get('state') == 'delivered')
        assert delivery.snapshot()['state'] == 'running'
        assert failures
        if fault == 'identity':
            _until(lambda: delivery.snapshot()['skipped_record_count'] == 1)
            assert (delivery.journal.delivery(first) or {}).get('state') != 'failed'
            monkeypatch.setattr(delivery, '_save_failed_summary_result', save_note)
            delivery.enqueue(first)
        settled = _until(lambda: (value if (value := delivery.journal.delivery(first))
                                  and value['state'] == 'failed' else None))
        expected = ('provider_timeout' if fault == 'identity' else
                    'provider_timeout:result_context_' + ('too_large' if fault == 'size' else 'unavailable'))
        assert settled['reason'] == expected
        capsule = scenario.fabric._chat_capsule('rocko')
        events = runtime.store.read_correlation(session_stream_id(capsule.session), first_notice.request_id)
        notes = [event for event in events if event.event_type == 'chat.work.saved']
        assert bool(notes) == (fault == 'identity')
        assert any(event.event_type == 'model.execution.failed' for event in events)
        assert not any(event.event_type == 'model.execution.completed' for event in events)
        assert calls.count(first_notice.request_id) == 1 and len(calls) == 2
        # Source309c: request_limits is a live count of the whole request, which the second workflow rightly moves.
        # The failed return must leave the first workflow's own record as it was.
        def own(read):
            return {key: value for key, value in read.items() if key != 'request_limits'}
        assert own(scenario.controller.read(first)) == own(original)
    finally:
        assert delivery.stop()['thread_count'] == 0
    # Terminal reconciliation remains exact; repairing the optional sink never reruns models.
    assert delivery.deliver_one(first) == settled
    assert calls.count(first_notice.request_id) == 1 and len(calls) == 2
    _clear(scenario.broker)
