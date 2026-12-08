"""Listing uses one verified snapshot set and preserves active/private fields."""
import json
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.runtime_update_jobs import MAX_JOBS,SCHEMA,RuntimeUpdateJobs


def fixture(tmp_path):
    job='runtime-update-'+'a'*40
    store=DurableJobDocumentStore(tmp_path/'jobs.sqlite3')
    document={'job_id':job,'state':'running','message':'original','owner_id':'user','created_at_ns':1,
        'request':{'action':'native_install','component_id':'inference.vllm','reviewed_bundle':{'schema_version':3}},
        'chat_delivery_origin':{'private_marker':'not public'},'chat_delivery_receipt':{'private_marker':'not public'}}
    store.create(job,document,document_schema=SCHEMA,document_schema_version=1,command_id=job+':fixture')
    (tmp_path/(job+'.progress.json')).write_text(json.dumps({'schema_version':1,'operation_id':job,
        'component_id':'inference.vllm','phase':'downloading','bytes_received':1024**2,'total_bytes':2*1024**2}))
    jobs=object.__new__(RuntimeUpdateJobs)
    jobs.store=store;jobs.root=tmp_path;jobs._lock=threading.RLock();jobs._closed=False
    jobs._active=(job,threading.Event(),None);jobs._unsaved_receipts={};jobs.operation_log=None
    return jobs,store,job


def test_list_uses_one_enumeration_without_reloading_each_job(tmp_path):
    jobs,store,job=fixture(tmp_path)
    expected={k:v for k,v in jobs.status(job).items()if k not in {'chat_delivery_origin','chat_delivery_receipt'}}
    calls=[]
    def enumerate_current_checked(**kwargs):  # CLI25: the checked page, so one damaged row never hides the rest.
        calls.append(kwargs);return store.enumerate_current_checked(**kwargs)
    def forbidden_load(*args,**kwargs):raise AssertionError('List must not reload an enumerated snapshot')
    jobs.store=SimpleNamespace(enumerate_current_checked=enumerate_current_checked,load=forbidden_load)
    result=jobs.list()
    assert result['jobs']==[expected]and result['available']is True and result['maximum_active']==1
    assert calls==[{'document_schema':SCHEMA,'limit':MAX_JOBS}]
    assert expected['active']is True and expected['revision']==1
    assert expected['message'].endswith('1.0 MiB received of 2.0 MiB.')
    assert 'private_marker'not in json.dumps(result)


def test_single_status_still_reads_current_authoritative_snapshot(tmp_path):
    jobs,store,job=fixture(tmp_path);calls=[]
    def load(job_id):calls.append(job_id);return store.load(job_id)
    jobs.store=SimpleNamespace(load=load)
    assert jobs.status(job)['active']is True
    assert calls==[job]


def test_wrong_schema_snapshot_still_refused(tmp_path):
    jobs,store,job=fixture(tmp_path)
    row=store.load(job)
    wrong=SimpleNamespace(document_id=row.document_id,document_schema='wrong',document=row.document,revision=1)
    checked=SimpleNamespace(document_id=row.document_id,snapshot=wrong,error=None)
    jobs.store=SimpleNamespace(enumerate_current_checked=lambda **kwargs:[checked],load=lambda job_id:wrong)
    # CLI25: the list notes and skips the wrong record (it is never listed); status() still refuses it exactly.
    assert jobs.list()['jobs']==[]
    with pytest.raises(ValueError,match='Wrong runtime update record'):jobs.status(job)
