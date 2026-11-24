"""Explicit inherited blocks preserve authority, local overrides and exact context."""
import json
import sqlite3
import threading

import pytest

from agent_rocko.capsule_memory import CapsuleMemoryStore, MemoryConflict
from agent_rocko.harness_context import recalled_user_content
from agent_rocko.model_harness_runtime import HarnessChatExecutionPaused
from .test_capsule_memory import save
from .test_memory_recall import recall
from .test_model_harness_runtime import _runtime, _session
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext


def link(store, **overrides):
    return save(store, **{'capsule_id': 'child', 'memory_id': 'core', 'kind': 'block',
        'command_id': 'link', 'content': '', 'attributes': {'recall_mode': 'pinned',
        'source_block': {'capsule_id': 'rocko', 'memory_id': 'fact'}},
        'check_source': lambda scope: None, **overrides})


def test_inheritance_uses_latest_valid_source_and_local_override(tmp_path):
    store = CapsuleMemoryStore(tmp_path/'memory.sqlite3')
    original = save(store, kind='block')['record']
    linked = link(store)['record']
    assert linked['schema_version'] == 4 and linked['content'] == ''
    def captured(): return json.loads(recall(store, capsule_id='child', check_source=lambda scope: None))
    row = captured()['records'][0]
    assert row['inherited_from']['revision'] == 1 and row['excerpt'] == original['content']
    save(store, expected_revision=1, command_id='source-edit', kind='block', content='Updated source')
    assert captured()['records'][0]['inherited_from']['revision'] == 2
    assert captured()['records'][0]['excerpt'] == 'Updated source'
    # Old clients preserve the reference, while nonblank local text overrides it.
    override = save(store, capsule_id='child', memory_id='core', expected_revision=1,
        command_id='override', kind='block', content='Local preference')['record']
    assert override['attributes'] == linked['attributes']
    overridden = json.loads(recall(store, capsule_id='child'))['records'][0]
    assert overridden['excerpt'] == 'Local preference' and 'inherited_from' not in overridden
    assert link(store)['record'] == linked, 'Old exact save retry must preserve newer override'
    assert store.get(capsule_id='rocko', memory_id='fact', revision=1, check=lambda:None) == original
    with pytest.raises(ValueError, match='Content is required'):
        save(store, memory_id='empty', command_id='empty', content='')
    with pytest.raises(ValueError, match='Off or Always'):
        link(store, command_id='relevant', attributes={'recall_mode':'relevant', 'source_block':{'capsule_id':'rocko','memory_id':'fact'}})


def test_revocation_inactive_source_and_chain_rejection_are_explicit(tmp_path):
    store = CapsuleMemoryStore(tmp_path/'memory.sqlite3')
    save(store, kind='block')
    with pytest.raises(PermissionError): link(store, check_source=None)
    link(store)
    def denied(scope): raise PermissionError('revoked')
    result=json.loads(recall(store, capsule_id='child', check_source=denied))
    assert result['records'] == [] and result['unavailable'] == [{'memory_id':'core','reason':'access_denied'}]
    assert 'Portable' not in json.dumps(result)
    save(store, expected_revision=1, command_id='expire', kind='block', attributes={'valid_to_ms':1500})
    result=json.loads(recall(store, capsule_id='child', check_source=lambda scope:None))
    assert result['unavailable'][0]['reason'] == 'inactive'
    with pytest.raises(ValueError, match='chains'):
        link(store, capsule_id='another', command_id='chain', attributes={'recall_mode':'pinned',
            'source_block':{'capsule_id':'child','memory_id':'core'}})
    with pytest.raises(ValueError, match='different named'):
        link(store, expected_revision=1, command_id='self', attributes={'recall_mode':'pinned',
            'source_block':{'capsule_id':'child','memory_id':'core'}})
    # Revocation never blocks archiving or disabling an already-owned reference.
    link(store, expected_revision=1, command_id='archive-link', archived=True, check_source=denied)
    assert recall(store, capsule_id='child', check_source=denied) is None


def test_source_access_is_rechecked_and_projection_is_verified(tmp_path):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3'); save(store,kind='block'); link(store)
    calls=[]
    def revoked(scope):
        calls.append(scope)
        if len(calls)>1: raise PermissionError('revoked during capture')
    with pytest.raises(PermissionError,match='during capture'):
        recall(store,capsule_id='child',check_source=revoked)
    assert calls == ['rocko','rocko']
    with sqlite3.connect(store.database_path) as db:
        db.execute("UPDATE records SET content='Substituted' WHERE capsule_id='rocko'")
    with pytest.raises(RuntimeError,match='projection differs'):
        recall(store,capsule_id='child',check_source=lambda scope:None)


def test_inherited_snapshot_survives_restart_source_edits_and_revocation(tmp_path):
    store=CapsuleMemoryStore(tmp_path/'memory.sqlite3'); save(store,kind='block'); link(store)
    captured=recall(store,capsule_id='child',check_source=lambda scope:None)
    runtime,_,_=_runtime(tmp_path/'runtime',['ok']); requests=[]
    def pause(request,binding,**kwargs):
        requests.append(request)
        raise HarnessChatExecutionPaused('block-approval','Exact approval',{})
    with pytest.raises(HarnessChatExecutionPaused):
        runtime.chat(_session(),request_id='inherited',prompt='Use saved data',recall_memory=lambda:captured,model_execution=pause)
    save(store,expected_revision=1,command_id='archive-source',kind='block',archived=True)
    runtime,worker,_=_runtime(tmp_path/'runtime',['ok'])
    def no_access(): raise PermissionError('No new source read is allowed on resume')
    runtime.chat(_session(),request_id='inherited',prompt='Use saved data',recall_memory=no_access)
    assert worker.requests[0].messages == requests[0].messages
    assert runtime.chat(_session(),request_id='inherited',prompt='Use saved data',recall_memory=no_access).replayed
    assert len(worker.requests)==1
    assert 'inherited_from' in recalled_user_content('Use saved data',captured)


def test_api_requires_both_actor_and_receiving_agent_source_access(tmp_path):
    scenario=_Scenario(tmp_path); fabric=scenario.fabric; registry=_registry(scenario)
    fabric.create_capsule(capsule_id='child',parent_capsule_id='rocko',capsule_kind='sub_orchestrator',
        origin='delegated',name='Child',objective='Read granted context.',isolation_level='logical',
        project_ids=(),capability_ids=('history.read',),can_create_children=False,max_descendant_depth=0,command_id='child')
    fabric.grant_visibility(grant_id='operator-child',subject_capsule_id='child',grantee_kind='user',grantee_id='user',
        scope_kind='capsule',scope_id='child',permissions=('read_content','publish_content'),expires_at_ns=None,command_id='operator-child')
    save(fabric.memory,kind='block')
    context=ApplicationServiceContext(request_id='inheritance', principal=ApplicationPrincipal.internal('user',('history:read','orchestrators:manage')))
    payload={'action':'memory_save','capsule_id':'child','memory_id':'core','kind':'block','expected_revision':0,
        'title':'Inherited core','content':'','command_id':'link','attributes':{'recall_mode':'pinned',
        'source_block':{'capsule_id':'rocko','memory_id':'fact'}}}
    denied=registry.invoke('orchestrators.manage',context,payload)
    assert denied.status==403
    fabric.grant_visibility(grant_id='child-source',subject_capsule_id='rocko',grantee_kind='capsule',grantee_id='child',
        scope_kind='capsule',scope_id='rocko',permissions=('read_content',),expires_at_ns=None,command_id='child-source')
    fabric.grant_visibility(grant_id='collaborator-child',subject_capsule_id='child',grantee_kind='user',grantee_id='collaborator',
        scope_kind='capsule',scope_id='child',permissions=('read_content','publish_content'),expires_at_ns=None,command_id='collaborator-child')
    collaborator=ApplicationServiceContext(request_id='collaborator-link',
        principal=ApplicationPrincipal.internal('collaborator',('history:read','orchestrators:manage')))
    assert registry.invoke('orchestrators.manage',collaborator,payload).status==403
    result=registry.invoke('orchestrators.manage',context,payload)
    assert result.status==200, result.error_code
    child=fabric._chat_capsule('child')
    assert json.loads(fabric._chat_memory_context(child,'hello',threading.Event()))['records'][0]['inherited_from']['capsule_id']=='rocko'
    fabric.revoke_visibility(grant_id='child-source',command_id='revoke-source')
    after=json.loads(fabric._chat_memory_context(child,'hello',threading.Event()))
    assert after['records']==[] and after['unavailable'][0]['reason']=='access_denied'


def test_inheritance_discovery_is_versioned_and_uses_the_actual_registry():
    from agent_rocko.mediated_application_services import _typed_request, application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service
    for version in range(1,13):
        request=_typed_request('application.orchestrators.memory_save','capsule/rocko',discovery_version=version)
        assert 'source_block' not in request['schema']['properties'].get('attributes',{}).get('properties',{})
        assert request['schema']['properties']['content']['minLength']==1
    catalog=application_service_tool_catalog(_specialist_service('orchestrators.manage',[]),
        principal_id='capsule/rocko',discovery_version=13)
    registry=default_mediated_tool_registry(application_tool_catalog=catalog,discovery_version=13)
    definition=registry.resolve('application.orchestrators.memory_save','1.0.0').definition
    assert definition.approval_required
    schema=definition.as_dict()['argument_schema']
    assert 'minLength' not in schema['properties']['content']
    assert set(schema['properties']['attributes']['properties']['source_block']['required'])=={'capsule_id','memory_id'}
