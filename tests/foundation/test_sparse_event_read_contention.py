"""Sparse verified reads must not block commits while decoding captured rows."""
import threading
import sqlite3
from concurrent.futures import ThreadPoolExecutor
import pytest
from agent_rocko.harness_event_store import HarnessEventStore,HarnessEventSpec,HarnessEventStoreIntegrityError,session_stream_id
from .test_harness_event_store import _session


@pytest.mark.parametrize('reader_kind',['correlation','ids','id','hash','type'])
def test_sparse_snapshot_releases_database_before_payload_verification(tmp_path,monkeypatch,reader_kind):
    store=HarnessEventStore(tmp_path/'events.sqlite3')
    session=_session();stream=session_stream_id(session)
    def append(index):
        return store.append_command(command_id=f'item-{index}',command={'index':index},stream_id=stream,
            stream_kind='session',session=session,operation_id=None,correlation_id=f'correlation-{index}',
            events=(HarnessEventSpec('fixture.recorded',{'index':index}),))[0]
    append(1);before=append(2)
    reads={'correlation':lambda:store.read_correlation(stream,'correlation-2'),
           'ids':lambda:store.read_events(stream,[before.event_id]),
           'id':lambda:store.read_event(stream,before.event_id),
           'hash':lambda:store.read_event_by_hash(stream,before.event_hash),
           'type':lambda:store.read_stream_events_by_type(stream,'fixture.recorded',after_sequence=1)}
    decoding,release=threading.Event(),threading.Event()
    original=store._event_from_row;reader_thread=None
    def slow(*args):
        if threading.get_ident()==reader_thread:
            decoding.set();assert release.wait(5)
        return original(*args)
    monkeypatch.setattr(store,'_event_from_row',slow)
    def read():
        nonlocal reader_thread
        reader_thread=threading.get_ident()
        return reads[reader_kind]()
    with ThreadPoolExecutor(max_workers=2) as pool:
        reader=pool.submit(read)
        try:
            assert decoding.wait(3)
            writer=pool.submit(append,3)
            assert writer.result(timeout=2).sequence==3
        finally:release.set()
        captured=reader.result(timeout=3)
    expected=before if reader_kind in {'id','hash'} else (before,)
    assert captured==expected
    assert len(store.read_stream(stream))==3


@pytest.mark.parametrize('damage',['missing_predecessor','changed_predecessor','changed_head'])
def test_sparse_capture_keeps_all_chain_and_head_checks(tmp_path,damage):
    store=HarnessEventStore(tmp_path/'events.sqlite3')
    session=_session();stream=session_stream_id(session)
    for index in (1,2):
        store.append_command(command_id=f'item-{index}',command={'index':index},stream_id=stream,
            stream_kind='session',session=session,operation_id=None,correlation_id=f'correlation-{index}',
            events=(HarnessEventSpec('fixture.recorded',{'index':index}),))
    with sqlite3.connect(store.database_path) as db:
        if damage=='missing_predecessor':
            db.execute('DELETE FROM harness_events WHERE stream_id=? AND sequence=1',(stream,))
        elif damage=='changed_predecessor':
            db.execute('UPDATE harness_events SET event_hash=? WHERE stream_id=? AND sequence=1',('0'*64,stream))
        else:
            db.execute('UPDATE harness_streams SET head_hash=? WHERE stream_id=?',('0'*64,stream))
    with pytest.raises(HarnessEventStoreIntegrityError):
        store.read_correlation(stream,'correlation-2')
