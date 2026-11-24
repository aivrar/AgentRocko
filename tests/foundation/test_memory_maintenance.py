"""Explicit automatic archival remains atomic, scoped and bounded across restart."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
import time
import pytest
from agent_rocko.capsule_memory import CapsuleMemoryStore, MemoryConflict, MemoryCapacityError
from agent_rocko.memory_maintenance import DEFAULT_POLICY, read_policy, save_policy, run_due
from .test_capsule_memory import save, search, context


def configure(store, *, revision=0, command='enable', **policy):
    return save_policy(store=store,capsule_id='rocko',policy={**DEFAULT_POLICY,'enabled':True,'interval_seconds':60,'batch_size':2,**policy},
        expected_revision=revision,command_id=command,actor='user',check=lambda:None,now_ms=1000)


def read(store):return read_policy(store=store,capsule_id='rocko',check=lambda:None)
def due(store, at=61000, check=lambda actor,capsule:None):return run_due(store=store,now_ms=at,check=check)


def test_atomic_bounded_pass_reopen_and_old_policy_retry_do_not_repeat(tmp_path):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3')
    assert due(store) is None and not store.database_path.exists()
    for name in ('a','b','c','locked'):
        save(store,memory_id=name,command_id=name,attributes={'valid_to_ms':100,'read_only':name=='locked'})
    save(store,capsule_id='other',memory_id='elsewhere',command_id='other',attributes={'valid_to_ms':100})
    original=store.get(capsule_id='rocko',memory_id='a',check=lambda:None)
    first=configure(store)
    assert due(store,60999) is None
    result=due(store)
    assert [row['memory_id'] for row in result['records']]==['a','b'] and result['more_pending']
    assert read(store)['next_due_ms']==121000
    reopened=CapsuleMemoryStore(store.database_path)
    assert due(reopened) is None
    assert [row['memory_id'] for row in due(reopened,121000)['records']]==['c']
    history=read(reopened)['runs']
    assert len(history)==2 and [row['memory_id'] for row in history[1]['records']]==['a','b']
    assert history[0]['policy_sha256']==first['record']['sha256']
    assert read_policy(store=reopened,capsule_id='rocko',check=lambda:None,before_sequence=history[0]['sequence'])['runs']==history[1:]
    assert [row['memory_id'] for row in search(reopened)['hits']]==['locked']
    assert search(reopened,capsule_id='other')['hits'][0]['memory_id']=='elsewhere'
    assert reopened.get(capsule_id='rocko',memory_id='a',revision=1,check=lambda:None)==original
    configure(reopened,revision=1,command='disable',enabled=False)
    assert configure(reopened)==dict(first,replayed=True)
    assert read(reopened)['policy']['enabled'] is False and due(reopened,9999999) is None
    with pytest.raises(MemoryConflict):configure(reopened,batch_size=3)


def test_simultaneous_clocks_commit_one_pass(tmp_path):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3')
    save(store,attributes={'invalidated':True});configure(store,attention='invalidated')
    barrier=threading.Barrier(2)
    def tick(_):barrier.wait();return due(CapsuleMemoryStore(store.database_path))
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(tick,range(2)))
    assert sum(result is not None for result in results)==1
    assert store.get(capsule_id='rocko',memory_id='fact',check=lambda:None)['revision']==2


@pytest.mark.parametrize('bound', ['bytes', 'revisions'])
def test_full_store_preserves_stop_capacity_for_every_enabled_policy(tmp_path, bound):
    from agent_rocko.capsule_memory import MAX_REVISIONS
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    save(store)
    configure(store)
    save_policy(store=store, capsule_id='other', policy={**DEFAULT_POLICY, 'enabled': True},
        expected_revision=0, command_id='enable-other', actor='user', check=lambda: None, now_ms=1000)
    capacity = search(store)['capacity']
    assert capacity['reserved_bytes'] == 4096 and capacity['reserved_revisions'] == 2
    if bound == 'bytes':
        store = CapsuleMemoryStore(store.database_path, max_retained_bytes=capacity['bytes'] + 4096)
    else:
        with sqlite3.connect(store.database_path) as db:
            db.execute('UPDATE capacity SET revisions=?', (MAX_REVISIONS - 2,))
    with pytest.raises(MemoryCapacityError):save(store, memory_id='extra', command_id='extra')
    with pytest.raises(MemoryCapacityError):configure(store, revision=1, command='edit')
    configure(store, revision=1, command='stop', enabled=False)
    save_policy(store=store, capsule_id='other', policy=DEFAULT_POLICY,
        expected_revision=1, command_id='stop-other', actor='user', check=lambda: None)
    capacity = search(store)['capacity']
    assert capacity['reserved_bytes'] == capacity['reserved_revisions'] == 0
    assert capacity['bytes'] <= store.max_retained_bytes and capacity['revisions'] <= MAX_REVISIONS
    assert due(store, 99999999) is None


@pytest.mark.parametrize('failure',['revoked','capacity'])
def test_failed_pass_rolls_back_revisions_index_capacity_then_reports_blocked(tmp_path,failure):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3')
    for name in ('a','b'):save(store,memory_id=name,command_id=name,attributes={'invalidated':True})
    configure(store,attention='invalidated')
    before=search(store)['capacity'];calls=[]
    def check(actor,capsule):
        calls.append(1)
        if failure=='revoked' and len(calls)==4:raise PermissionError('grant revoked before commit')
    if failure=='capacity':store=CapsuleMemoryStore(store.database_path,max_retained_bytes=before['bytes']+700)
    result=due(store,check=check)
    assert result['status']=='blocked' and read(store)['last_run']['status']=='blocked'
    assert [row['revision'] for row in search(store)['hits']]==[1,1]
    assert all(search(store)['capacity'][key]==before[key] for key in ('bytes','revisions','records'))
    assert len(search(store,query='Portable')['hits'])==2


def test_schema_upgrade_preserves_notes_commands_and_capacity(tmp_path):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3');original=save(store)['record'];capacity=search(store)['capacity']
    with sqlite3.connect(store.database_path) as db:
        db.execute('DROP TABLE cleanup_policies');db.execute('DROP TABLE cleanup_policy_revisions');db.execute('DROP TABLE cleanup_runs');db.execute('PRAGMA user_version=2')
    assert read(store)['revision']==0
    assert save(store)['record']==original and search(store)['capacity']==capacity
    with sqlite3.connect(store.database_path) as db:assert db.execute('PRAGMA user_version').fetchone()[0]==2


def test_policy_corruption_blocks_before_any_note_change(tmp_path):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3');save(store,attributes={'invalidated':True});configure(store,attention='invalidated')
    with sqlite3.connect(store.database_path) as db:db.execute("UPDATE cleanup_policy_revisions SET sha256=?",('0'*64,))
    with pytest.raises(RuntimeError,match='integrity'):due(store)
    assert search(store)['hits'][0]['revision']==1


@pytest.mark.parametrize('policy',[{'batch_size':True},{'batch_size':9},{'interval_seconds':59},
    {'enabled':1},{'attention':'delete'},{'max_confidence':0.3},{'attention':'low_confidence','max_confidence':float('nan')}])
def test_invalid_policy_does_not_create_state(tmp_path,policy):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3')
    with pytest.raises((TypeError,ValueError)):configure(store,**policy)
    assert not store.database_path.exists()


def test_service_and_existing_clock_use_scoped_effect_authority(tmp_path):
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_services import _registry
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service
    scenario=_Scenario(tmp_path);fabric=scenario.fabric;registry=_registry(scenario)
    save(fabric.memory,attributes={'invalidated':True})
    request=dict(action='memory_cleanup_configure',capsule_id='rocko',expected_revision=0,command_id='policy',
        policy={'enabled':True,'attention':'invalidated','interval_seconds':60,'batch_size':1})
    assert registry.invoke('orchestrators.manage',context('capsule/unowned'),request).status==403
    result=registry.invoke('orchestrators.manage',context(),request)
    assert result.status==200,result.error_code
    response=registry.invoke('history.read',context(),dict(action='memory_cleanup_policy',capsule_id='rocko'))
    assert response.status==200,response.error_code
    next_due=response.result['next_due_ms']
    dispatched=fabric.dispatch_due_schedules(observed_at_ns=next_due*1000000,max_dispatches=1)
    assert dispatched['memory_cleanup']['records'][0]['memory_id']=='fact'
    assert not scenario.counts() and scenario.broker.snapshot()['active_count']==0
    catalog=application_service_tool_catalog(_specialist_service('orchestrators.manage',[]),principal_id='capsule/rocko',discovery_version=20)
    tool=default_mediated_tool_registry(application_tool_catalog=catalog,discovery_version=20).resolve('application.orchestrators.memory_cleanup_configure','1.0.0').definition
    assert tool.approval_required and tool.effect=='external_effect'
