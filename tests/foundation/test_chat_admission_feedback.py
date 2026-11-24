"""A busy foreground must be distinguishable from a failed model invocation."""
from dataclasses import replace
import time

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_provider import ModelProviderError, ModelMessage, ModelRequest
from agent_rocko.orchestrator_application_services import _translate
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


def test_chat_that_can_never_fit_records_no_model_dispatch_and_new_request_can_run_after_release(tmp_path):
    worker = _ToolExecutor([('Ready after capacity became available.', ())])
    fabric, broker, effects = _mediated_chat_fabric(tmp_path, worker)
    governor = fabric.harness.runtime.resource_governor
    request = governor.resource_request(worker,
        ModelRequest('occupy', (ModelMessage('user', 'fixture'),), max_output_tokens=16),
        phase='chat', operation_id='occupied', workload_id='occupied', submitted_at_ns=time.time_ns())
    request = replace(request, requested=broker.budget.total)
    held = broker.admit(request, now_ns=time.time_ns()).receipt
    assert held is not None
    can_ever_admit = broker.can_ever_admit
    broker.can_ever_admit = lambda request: False
    try:
        with pytest.raises(ModelProviderError) as error:
            fabric.chat(capsule_id='rocko', request_id='busy-chat', prompt='Read system health.')
        assert error.value.code == 'resource_not_admitted'
        assert worker.requests == [] and effects == []
        events = fabric.event_store.read_correlation(
            session_stream_id(fabric._chat_capsule('rocko').session), 'busy-chat')
        failed = next(row for row in events if row.event_type == 'model.execution.failed')
        assert failed.payload['error_code'] == 'resource_not_admitted'
        assert broker.snapshot()['active_count'] == 1
        operation_id, _, _ = fabric._chat_tool_operation_ids('rocko', 'busy-chat')
        pending, = fabric._operation_authority(operation_id).snapshot().workloads
        assert pending.state == 'pending' and pending.attempt == 0 and pending.lease_id is None
    finally:
        broker.can_ever_admit = can_ever_admit
        broker.release(lease_id=held.lease_id, fencing_token=held.fencing_token,
            owner_instance_id=held.request.owner_instance_id, operation_id=held.request.operation_id,
            now_ns=time.time_ns(), reason='test_complete')
    # Releasing capacity never silently replays the failed user request.
    with pytest.raises(RuntimeError, match='already reached a terminal failure'):
        fabric.chat(capsule_id='rocko', request_id='busy-chat', prompt='Read system health.')
    assert worker.requests == []
    fabric.chat(capsule_id='rocko', request_id='fresh-chat', prompt='Read system health.')
    assert len(worker.requests) == 1 and effects == []
    assert broker.snapshot()['active_count'] == 0


def test_chat_resource_refusal_has_safe_actionable_transport_message():
    error = _translate(ModelProviderError('resource_not_admitted', 'PRIVATE internal details'), 'orchestrators.chat')
    assert error.status == 429
    assert error.code == 'orchestrators.chat.resource_not_admitted'
    assert 'PRIVATE' not in str(error)
    assert 'capacity' in str(error) and 'saved' in str(error)
