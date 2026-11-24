"""A concurrent resumed executor keeps its reservation until it stops."""
import time

from agent_rocko.harness_event_store import session_stream_id
from .test_paused_chat_deadline_settlement import paused


def test_cancel_that_loses_h1_race_never_releases_running_foreground(tmp_path, monkeypatch):
    fabric, broker, worker, calls, pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline - 1)
    capsule = fabric._chat_capsule('rocko')
    stream = session_stream_id(capsule.session)
    before = fabric.event_store.read_correlation(stream, 'paused-deadline')
    lease = fabric.event_store.acquire_execution_lease(stream)
    try:
        result = fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')
        assert result['status'] == 'working' and not result['accepted']
        assert broker.snapshot()['active_count'] == 1
        assert fabric.event_store.read_correlation(stream, 'paused-deadline') == before
        assert not calls and len(worker.requests) == 2
    finally:
        lease.close()
    assert fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')['status'] == 'cancelled'
    assert broker.snapshot()['active_count'] == 0
