"""Routine current-policy status verifies history without one long read lock."""
import sqlite3
import threading
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import pytest
from agent_rocko.harness_event_store import HarnessEventSpec,session_stream_id
from .test_model_harness_runtime import _runtime,_session


def prepared(tmp_path):
    runtime,worker,_=_runtime(tmp_path,[])
    session=_session();runtime._ensure_session(session)
    stream=session_stream_id(session)
    for batch in range(10):
        runtime.store.append_command(command_id=f'history-{batch}',command={'batch':batch},stream_id=stream,
            stream_kind='session',session=session,operation_id=None,correlation_id='history',
            events=tuple(HarnessEventSpec('fixture.recorded',{'n':batch*32+i}) for i in range(32)))
    runtime.context_checkpoint_store.history_windows.prefixes.clear()
    return runtime,worker,session,stream


def test_current_status_uses_cold_verified_pages_and_permits_a_concurrent_commit(tmp_path,monkeypatch):
    runtime,worker,session,stream=prepared(tmp_path)
    def forbidden(*args,**kwargs):raise AssertionError('Routine policy status cannot hold an unpaged session read')
    monkeypatch.setattr(runtime.store,'read_stream',forbidden)
    monkeypatch.setattr(runtime.context_checkpoint_store.history_windows,'read',forbidden)
    captured,release=threading.Event(),threading.Event()
    original=runtime.store.read_stream_page;page_sizes=[]
    def page(*args,**kwargs):
        result=original(*args,**kwargs)
        page_sizes.append(kwargs.get('limit'))
        if kwargs.get('limit')==256 and not captured.is_set():
            captured.set();assert release.wait(5)
        return result
    monkeypatch.setattr(runtime.store,'read_stream_page',page)
    with ThreadPoolExecutor(max_workers=2) as pool:
        reader=pool.submit(runtime.session_routing_policy_status,session)
        try:
            assert captured.wait(3)
            other_session=replace(session,session_id='parallel-new-agent')
            writer=pool.submit(runtime.store.append_command,command_id='parallel-create',command={'append':True},
                stream_id=session_stream_id(other_session),stream_kind='session',session=other_session,operation_id=None,correlation_id='parallel-create',
                events=(HarnessEventSpec('fixture.recorded',{'n':321}),))
            assert writer.result(timeout=2)
        finally:release.set()
        status=reader.result(timeout=5)
    assert status['status']=='current' and not status['rebind_required'] and not status['blockers']
    assert 256 in page_sizes and sum(size>1 for size in page_sizes)>=2 and not worker.requests


def test_current_policy_status_still_verifies_old_unrelated_history(tmp_path):
    from agent_rocko.context_checkpoint import ContextCheckpointIntegrityError
    from agent_rocko.harness_event_store import HarnessEventStoreIntegrityError
    runtime,_worker,session,stream=prepared(tmp_path)
    with sqlite3.connect(runtime.store.database_path) as db:
        db.execute('UPDATE harness_events SET payload_json=? WHERE stream_id=? AND sequence=4',(b'{"n":999}',stream))
    with pytest.raises((ContextCheckpointIntegrityError,HarnessEventStoreIntegrityError)):
        runtime.session_routing_policy_status(session)
