"""Opt-in recall, bounded data projection and exact paused-turn continuity."""
import json
import sqlite3
import threading
from dataclasses import replace

import pytest

from agent_rocko.capsule_memory import CapsuleMemoryStore, MAX_RECALL_BYTES
from agent_rocko.harness_context import project_harness_context, ContextCapacityError
from agent_rocko.harness_event_store import session_stream_id, HarnessExecutionLeaseUnavailable
from agent_rocko.model_harness_runtime import HarnessChatExecutionPaused
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from .test_capsule_memory import save
from .test_model_harness_runtime import _runtime, _session
from .test_orchestration_workflow import _Scenario
from .test_priority_context_recovery import _checkpoint


def recall(store, **overrides):
    return store.recall(**{'capsule_id':'rocko', 'prompt':'portable café', 'observed_at_ms':1500,
        'check':lambda: None, **overrides})


def test_recall_is_opt_in_valid_scoped_and_preserves_previous_documents(tmp_path):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3')
    assert recall(store) is None and not store.database_path.exists()
    original=save(store)['record']
    assert recall(store) is None
    new=save(store,expected_revision=1,command_id='opt-in',attributes={'recall_mode':'pinned'})['record']
    assert new['schema_version']==3
    assert store.get(capsule_id='rocko',memory_id='fact',revision=1,check=lambda:None)==original
    latest=save(store,expected_revision=2,command_id='legacy-edit',content='Same metadata')['record']
    assert latest['attributes']==new['attributes']
    for name,attrs,extras in [
        ('expired',{'valid_to_ms':1500},{}), ('future',{'valid_from_ms':1501},{}),
        ('invalidated',{'invalidated':True},{}), ('archived',{}, {'archived':True}),
        ('sibling',{}, {'capsule_id':'sibling'}),
    ]:
        save(store,memory_id=name,command_id=name,attributes={'recall_mode':'pinned',**attrs},**extras)
    captured=json.loads(recall(store))
    assert [row['memory_id'] for row in captured['records']]==['fact']
    assert captured['records'][0]['revision']==3 and captured['instruction_authority'] is False
    assert save(store)['record']==original, 'Old creation retry must not overwrite recall preference'
    save(store,expected_revision=3,command_id='opt-out',attributes={'recall_mode':'off'})
    assert recall(store) is None


def test_ranked_recall_has_explicit_utf8_excerpts_and_capacity_bound(tmp_path):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3')
    save(store,memory_id='pin',command_id='pin',title='First',content='Pinned always',attributes={'recall_mode':'pinned'})
    save(store,memory_id='irrelevant',command_id='irrelevant',title='Astronomy',content='Nebula',tags=[],attributes={'recall_mode':'relevant'})
    for i in range(10):
        save(store,memory_id=f'match-{i}',command_id=f'match-{i}',content='portable '+'é'*2000,attributes={'recall_mode':'relevant'})
    text=recall(store)
    result=json.loads(text)
    assert len(text.encode('utf-8'))<=MAX_RECALL_BYTES and result['omitted']
    assert result['records'][0]['memory_id']=='pin'
    assert any(row['truncated'] for row in result['records'])
    assert all(row['memory_id']!='irrelevant' for row in result['records'])
    assert text==recall(store)
    assert [row['memory_id'] for row in json.loads(recall(store,prompt='unknown'))['records']]==['pin']
    with sqlite3.connect(store.database_path) as db:
        db.execute("UPDATE records SET attributes=replace(attributes,'pinned','relevant') WHERE memory_id='pin'")
    with pytest.raises(RuntimeError,match='projection differs'):
        recall(store,prompt='Pinned')


def test_recall_rechecks_permission_after_selection_and_before_capture(tmp_path):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3')
    save(store,attributes={'recall_mode':'pinned'})
    calls=[]
    def check():
        calls.append(True)
        if len(calls)==2: raise PermissionError('revoked')
    with pytest.raises(PermissionError,match='revoked'): recall(store,check=check)
    assert len(calls)==2


def test_accepted_recall_survives_pause_edits_restart_and_exact_replay(tmp_path):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3')
    save(store,attributes={'recall_mode':'pinned'})
    runtime,worker,_=_runtime(tmp_path,['resumed'])
    calls=[]
    prompt='A user request '+ 'x'*1024
    def capture():
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            runtime.store.acquire_execution_lease(session_stream_id(_session()))
        calls.append(True)
        return recall(store)
    requests=[]
    def pause(request,binding,**kwargs):
        requests.append(request)
        raise HarnessChatExecutionPaused('memory-approval','Exact approval',{})
    with pytest.raises(HarnessChatExecutionPaused):
        runtime.chat(_session(),request_id='memory-turn',prompt=prompt,recall_memory=capture,model_execution=pause)
    save(store,expected_revision=1,command_id='new',content='Later edit',attributes={'recall_mode':'off'})
    # Reopen the runtime: selection must come from the accepted event, not today's database.
    runtime,worker,_=_runtime(tmp_path,['resumed'])
    def forbidden(): raise AssertionError('Paused/completed request must not reselect memory')
    result=runtime.chat(_session(),request_id='memory-turn',prompt=prompt,recall_memory=forbidden)
    assert result.status=='completed' and len(calls)==1
    assert worker.requests[0].messages==requests[0].messages
    assert any('Portable café repository' in msg.content and msg.role=='user' for msg in worker.requests[0].messages)
    assert not any('Portable café repository' in msg.content for msg in worker.requests[0].messages if msg.role=='system')
    prior=runtime.store.read_correlation(session_stream_id(_session()),'memory-turn')
    event=next(e for e in prior if e.event_type=='chat.user.message')
    assert event.payload['content']==prompt and json.loads(event.payload['memory_context'])['records'][0]['revision']==1
    checkpoint=_checkpoint(runtime.store.read_stream(session_stream_id(_session())), max_projected_bytes=8192,
        required_event_ids=(event.event_id,))
    assert any('Portable café repository' in msg.content and msg.role=='user' for msg in checkpoint.messages)
    with pytest.raises(ContextCapacityError):
        project_harness_context([event],max_bytes=1024)
    assert runtime.chat(_session(),request_id='memory-turn',prompt=prompt,recall_memory=forbidden).replayed
    assert len(worker.requests)==1


def test_fabric_auto_recall_uses_own_read_permission_and_respects_capability(tmp_path):
    scenario=_Scenario(tmp_path)
    fabric=scenario.fabric
    capsule=fabric._chat_capsule('rocko')
    save(fabric.memory,attributes={'recall_mode':'pinned'})
    captured=fabric._chat_memory_context(capsule,'hello',threading.Event())
    assert json.loads(captured)['capsule_id']=='rocko'
    assert fabric._chat_memory_context(replace(capsule,capsule_id='no-memory-scope',capability_ids=()),'hello',threading.Event()) is None
    transcript=OrchestratorFabric._chat_turn
    runtime,_,_=_runtime(tmp_path/'chat',['ok'])
    runtime.chat(_session(),request_id='exposed',prompt='hello',recall_memory=lambda:captured)
    events=runtime.store.read_correlation(session_stream_id(_session()),'exposed')
    assert transcript(events)['user']['memory_context']==captured


def test_recall_descriptor_does_not_modify_v11_registry(tmp_path):
    from agent_rocko.mediated_application_services import _typed_request, application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service
    for version in range(1,12):
        old=_typed_request('application.orchestrators.memory_save','capsule/rocko',discovery_version=version)
        assert 'recall_mode' not in old['schema']['properties'].get('attributes',{}).get('properties',{})
    catalog=application_service_tool_catalog(_specialist_service('orchestrators.manage',[]),principal_id='capsule/rocko',discovery_version=12)
    registry=default_mediated_tool_registry(application_tool_catalog=catalog,discovery_version=12)
    definition=registry.resolve('application.orchestrators.memory_save','1.0.0').definition
    assert definition.approval_required
    assert definition.as_dict()['argument_schema']['properties']['attributes']['properties']['recall_mode']['enum']==['off','pinned','relevant']
