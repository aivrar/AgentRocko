"""Closing a recovered own turn never invents a resource identity to release."""
from dataclasses import replace
import time

import pytest

from .test_paused_chat_deadline_settlement import paused


@pytest.mark.parametrize('expire', [False, True])
def test_already_finished_foreground_without_binding_can_close_conversation(tmp_path, monkeypatch, expire):
    fabric, broker, worker, calls, pending, deadline = paused(tmp_path)
    operation, workload_id, _ = fabric._chat_tool_operation_ids('rocko', 'paused-deadline')
    authority = fabric._operation_authority(operation)
    workload = authority.snapshot().workloads[0]
    fabric._finish_chat_resource_operation(authority, workload_id=workload_id, lease_id=workload.lease_id,
        fencing_token=workload.fencing_token, succeeded=False, failure_reason='fixture-recovered')
    closed = authority.snapshot()
    closed = replace(closed, workloads=(replace(closed.workloads[0], lease_id=None, fencing_token=None),))
    monkeypatch.setattr(authority, 'snapshot', lambda: closed)
    original_authority = fabric._operation_authority
    monkeypatch.setattr(fabric, '_operation_authority', lambda op: authority if op == operation else original_authority(op))
    monkeypatch.setattr(fabric, '_finish_chat_resource_operation', lambda *a, **k: pytest.fail('No resource identity may be invented'))
    monkeypatch.setattr(time, 'time_ns', lambda: deadline+1 if expire else deadline-1)
    if expire:
        fabric.chat_activity(capsule_id='rocko')
        assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'failed'
    else:
        assert fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')['status'] == 'cancelled'
    assert broker.snapshot()['active_count'] == 0 and not calls and len(worker.requests) == 2
