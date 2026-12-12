import sqlite3
import pytest

from agent_rocko.execution_archive_sources import ExecutionSourceReader,ExecutionArchiveIntegrityError
from agent_rocko.mediated_tool_execution import MediatedToolExecutionError
from tests.foundation.test_execution_archive import _archive,_authority,_refresh
from tests.foundation.test_execution_archive_sources import _run,_output
from tests.foundation.test_mediated_tool_execution import _environment,_executor,_fixture_registry


def test_real_preflight_rejection_does_not_hide_later_tools_or_published_output(tmp_path):
    env=_environment(tmp_path)
    calls=[]
    executor=_executor(env,_fixture_registry(lambda context,args:calls.append(args)))
    with pytest.raises(MediatedToolExecutionError):
        executor.execute(env.invocation('invalid-before-archive',tool_id='fixture.operation',arguments={'value':'wrong'}),env.binding)
    assert calls==[]
    actual,_,_=_run(env)
    _output(env)
    index=_archive(env,tmp_path)
    _refresh(index)
    worker_hits=index.search(authority=_authority('capsule-tool-worker'))['hits']
    assert {(hit['event_type'],hit['selector']) for hit in worker_hits}=={
        ('mediated_tool.failed','receipt'),
        ('mediated_tool.prepared','arguments'),
        ('mediated_tool.succeeded','result'),
    }
    assert len(index.search(authority=_authority('capsule-rocko'),query='Published')['hits'])==1
    assert len(actual)==1
    with sqlite3.connect(index.database_path) as db:
        assert db.execute('SELECT COUNT(*) FROM execution_archive_deferred').fetchone()[0]==0
    reopened=_archive(env,tmp_path)
    _refresh(reopened)
    assert len(reopened.search(authority=_authority('capsule-rocko'))['hits'])==1


def test_deferred_source_is_retried_after_restart_without_losing_later_records(tmp_path,monkeypatch):
    env=_environment(tmp_path)
    _,prepared,_=_run(env)
    index=_archive(env,tmp_path)
    resolve=ExecutionSourceReader.resolve
    def unavailable(reader,stream,sequence):
        if stream==prepared.stream_id and sequence==prepared.sequence:
            raise ExecutionArchiveIntegrityError('temporarily unavailable proof')
        return resolve(reader,stream,sequence)
    monkeypatch.setattr(ExecutionSourceReader,'resolve',unavailable)
    index.refresh(operation_id=env.graph.operation_id)
    page=index.search(authority=_authority('capsule-tool-worker'))
    assert len(page['hits'])==1 and page['hits'][0]['selector']=='result'
    monkeypatch.setattr(ExecutionSourceReader,'resolve',resolve)
    reopened=_archive(env,tmp_path)
    reopened.refresh(operation_id=env.graph.operation_id)
    assert len(reopened.search(authority=_authority('capsule-tool-worker'))['hits'])==2
    with sqlite3.connect(index.database_path) as db:
        assert db.execute('SELECT COUNT(*) FROM execution_archive_deferred').fetchone()[0]==0


def test_oversized_tool_correlation_is_deferred_instead_of_rolling_back_the_refresh(tmp_path,monkeypatch):
    from agent_rocko.harness_event_store import HarnessEventStore,HarnessEventStoreIntegrityError
    env=_environment(tmp_path)
    _run(env)
    index=_archive(env,tmp_path)
    original=HarnessEventStore.read_correlation
    def oversized(store,*args,**kwargs):
        raise HarnessEventStoreIntegrityError('correlation event count exceeds its read bound')
    monkeypatch.setattr(HarnessEventStore,'read_correlation',oversized)
    index.refresh(operation_id=env.graph.operation_id)
    with sqlite3.connect(index.database_path) as db:
        assert db.execute('SELECT COUNT(*) FROM execution_archive_deferred').fetchone()[0]>=1
    monkeypatch.setattr(HarnessEventStore,'read_correlation',original)
    reopened=_archive(env,tmp_path)
    reopened.refresh(operation_id=env.graph.operation_id)
    assert len(reopened.search(authority=_authority('capsule-tool-worker'))['hits'])==2
