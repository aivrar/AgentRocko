"""Selections survive restart; a later choice cannot retarget admitted work."""
from dataclasses import replace
from types import SimpleNamespace
import time
import threading

import pytest

from agent_rocko.durable_agent_graph import DurableAgentGraphConflict
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.model_route_switching import (read_pin, pin_request_executor, request_capsule,
                                              verify_request_executor, select_route, selection_status)
from .test_durable_agent_graph import _authority, _root_and_child
from .test_orchestrator_fabric import (_Executor, _ModelRouteResolver, _route_execution_fabric,
                                      _ToolExecutor, _mediated_chat_fabric)


@pytest.mark.parametrize('version,accepted', [(81,False),(82,True)])
def test_model_selection_reaches_mediated_management_only_on_new_catalog(tmp_path,version,accepted):
    from .test_mediated_application_services import _specialist_service
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    from agent_rocko.harness_routing import default_harness_routing_policy
    calls=[]
    registry=default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service('orchestrators.manage',calls),principal_id='capsule/rocko',discovery_version=version),
        discovery_version=version)
    tool=registry._entries['application.orchestrators.manage']
    payload={'action':'model_select','capsule_id':'rocko','model_route_ref':'endpoint:a',
             'expected_graph_revision':2,'expected_capsule_revision':0,
             'observed_at_ns':'1792526994213124898','command_id':'future-model'}
    if not accepted:
        with pytest.raises(ValueError,match='unsupported'):
            tool.validate_arguments({'payload':payload})
        assert not calls
        return
    arguments=tool.validate_arguments({'payload':payload})
    context=MediatedToolContext(workspace_root=tmp_path,operation_id='selection-op',workload_id='selection-work',
        invocation_id='selection-call',lease_id='lease',fencing_token=1,started_at_ns=time.time_ns())
    tool.handler(context,arguments)
    assert calls==[{'principal_id':'capsule/rocko','payload':payload}]
    assert tool.definition.version=='1.7.1'  # structured-object wrapper patch version
    binding=default_harness_routing_policy().bind('chat',_Executor('provider.a','model-a','a',18001).route,
        core_system_prompt='Verify future model selection without changing task permissions.')
    assert tool_discovery_version_for_binding(binding)>=97  # Source152: new enough; not a pin.


@pytest.mark.parametrize('version', ['1.7.0','1.7.1'])
def test_new_management_version_keeps_existing_schema_recovery(tmp_path,version):
    from .test_corrective_tool_schema import rejected_receipt, environment, registry_for, BAD, TARGET
    from agent_rocko.corrective_tool_schema import corrective_tool_id, SOURCE_TOOL
    receipt=rejected_receipt(environment(tmp_path),registry_for(42,[]))
    arguments={'payload':{'action':'create_workflow','tasks':[]}} if version.endswith('.1') else BAD
    assert corrective_tool_id(SOURCE_TOOL,version,arguments,receipt,{TARGET})==TARGET
    assert corrective_tool_id(SOURCE_TOOL,version,arguments,receipt,set()) is None


def test_model_selection_invalid_envelopes_are_refused_before_approval_or_dispatch(tmp_path):
    from .test_mediated_application_services import _specialist_service
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    calls=[]
    registry=default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service('orchestrators.manage',calls),principal_id='capsule/rocko',discovery_version=88),discovery_version=88)
    tool=registry._entries['application.orchestrators.manage']
    good={'action':'model_select','capsule_id':'child','model_route_ref':'local.owned',
          'expected_graph_revision':1,'expected_capsule_revision':0,
          'observed_at_ns':'1793315850916503156','command_id':'exact-selection'}
    for route in ('local.owned',None):
        tool.validate_arguments({'payload':{**good,'model_route_ref':route}})
    for payload in (
        {**good,'route_ref':'local.owned'},
        {**good,'expected_graph_revision':True},
        {k:v for k,v in good.items() if k!='model_route_ref'},
        {**good,'capsule_revision':0,'graph_revision':1},
        {**good,'observed_at_ns':'not-a-timestamp'},
        {**good,'capsule_id':'bad\nidentity'},
        {**good,'model_route_ref':' invalid route'},
        {**good,'command_id':'bad\ncommand'},
    ):
        with pytest.raises(ValueError,match='Nothing was approved or executed'):
            tool.validate_arguments({'payload':payload})
    assert not calls and tool.definition.approval_required


def metadata(ref, executor):
    return {'route_ref':ref,'provider_id':executor.route.provider_id,'model':executor.route.model,
            'supported_roles':['orchestrator','worker','reviewer'],'context_tokens':getattr(executor,'context_tokens',None)}


def setup(tmp_path):
    authority = _authority(tmp_path)
    _root_and_child(authority)
    a = _Executor('provider.a','model-a','a',18001)
    b = _Executor('provider.b','model-b','b',18002)
    routes = [metadata('endpoint:a',a),metadata('endpoint:b',b)]
    fabric = SimpleNamespace(agent_graph=authority, event_store=authority.event_store,
                             harness=SimpleNamespace(runtime=SimpleNamespace(worker=a,reviewer=b)),
                             model_route_execution_resolver=SimpleNamespace(configured_model_routes=lambda:routes))
    fabric._retained_capsule = lambda key: next(c for c in authority.snapshot().capsules if c.capsule_id==key)
    # The low-level graph fixture doesn't run the harness session state machine.
    fabric.harness.runtime._ensure_session=lambda *args,**kwargs:None
    return fabric,a,b,routes


def choose(fabric, ref, command='choose'):
    state = fabric.agent_graph.snapshot()
    capsule = fabric._retained_capsule('rocko')
    return select_route(fabric,capsule_id='rocko',model_route_ref=ref,command_id=command,
        expected_graph_revision=state.revision,expected_capsule_revision=capsule.revision,
        observed_at_ns=max(time.time_ns(),capsule.updated_at_ns))


def append_input(fabric, capsule, request='turn', *, started=False):
    fabric.event_store.append_command(command_id='input-'+request,command={'request':request},
        stream_id=session_stream_id(capsule.session),stream_kind='session',session=capsule.session,
        operation_id=None,correlation_id=request,events=(HarnessEventSpec('chat.user.message',{'content':'work'}),
            *((HarnessEventSpec('model.execution.started',{'legacy':True}),) if started else ())))


def test_picker_metadata_includes_reasoning_but_excludes_private_owner_fields(tmp_path):
    fabric, a, b, routes = setup(tmp_path)
    fabric.model_route_execution_resolver.model_route_display_metadata = lambda: {
        'endpoint:a': {'reasoning_effort':'high', 'context_budget_source':'endpoint_setting',
                       'context_tokens':8192, 'model':'spoofed-model', 'provider_id':'spoofed-provider',
                       'credential_ref':'private-reference',
                       'environment':{'TOKEN':'private-value'}}}
    status = selection_status(fabric, 'rocko')
    assert status['routes'][0]['reasoning_effort'] == 'high'
    assert status['routes'][0]['context_budget_source'] == 'endpoint_setting'
    assert status['routes'][0]['context_tokens'] == 8192
    assert status['routes'][0]['model'] == a.route.model
    assert status['routes'][0]['provider_id'] == a.route.provider_id
    assert 'credential_ref' not in status['routes'][0]
    assert 'environment' not in status['routes'][0]
    assert 'reasoning_effort' not in status['routes'][1]
    assert not a.requests and not b.requests
    assert fabric._retained_capsule('rocko').model_route_ref is None


def test_picker_projects_active_account_reasoning_and_builtin_gateway_default(tmp_path):
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver

    fabric, worker, _, _ = setup(tmp_path)
    worker.route = replace(worker.route, provider_id="anthropic.claude-sdk", model="opus", native_cli=True)
    worker.effort_sent = "high"
    worker.last_answering_model = "claude-opus-5-5"
    resolver = ProductionModelRouteExecutionResolver(fabric.harness, None)
    resolver.cli_routes = GatewayCliRoutes(tmp_path, installed=lambda transport: transport == "claude_agent_sdk")
    fabric.model_route_execution_resolver = resolver

    status = selection_status(fabric, "rocko")
    assert status["default_model"] == "opus"
    assert status["default_display_model"] == "claude-opus-5-5"
    assert status["default_provider_id"] == "anthropic.claude-sdk"
    assert status["default_reasoning_effort"] == "high"
    assert status["default_reasoning_source"] == "configured"
    routes = {row["route_ref"]: row for row in status["routes"]}
    assert routes["model-route:worker"]["reasoning_effort"] == "high"
    built_in = routes["model-route:cli/claude"]
    assert (built_in["model"], built_in["reasoning_effort"], built_in["built_in_default"]) == ("sonnet", "medium", True)
    assert not worker.requests


def test_the_selection_read_names_the_switch_call_and_that_call_works(tmp_path):  # Source227
    from agent_rocko.orchestrator_application_services import decode_model_selection_request
    fabric, a, b, routes = setup(tmp_path)
    step = selection_status(fabric, 'rocko')['switch']
    assert step['tool_id'] == 'application.orchestrators.manage' and step['payload']['action'] == 'model_select'
    payload = {**step['payload'], 'model_route_ref': 'endpoint:b', 'command_id': 'switch-from-read'}
    selection = decode_model_selection_request(payload)  # The read's payload is a valid request as it stands.
    result = select_route(fabric, **selection)
    assert result['selected_route_ref'] == 'endpoint:b' and result['restart_required'] is False
    assert fabric._retained_capsule('rocko').model_route_ref == 'endpoint:b'


def test_graph_selection_is_durable_cas_and_exact_replay_not_a_runtime_reload(tmp_path):
    fabric,a,b,routes = setup(tmp_path)
    state = fabric.agent_graph.snapshot()
    args = dict(capsule_id='rocko',model_route_ref='endpoint:b',expected_graph_revision=state.revision,
                expected_capsule_revision=0,observed_at_ns=time.time_ns(),command_id='select-b')
    result = select_route(fabric,**args)
    assert result['selected_route_ref']=='endpoint:b' and not result['restart_required'] and not result['model_load_started']
    restored = _authority(tmp_path)
    assert next(c for c in restored.snapshot().capsules if c.capsule_id=='rocko').model_route_ref=='endpoint:b'
    routes.clear()
    assert select_route(fabric,**args)['capsule_revision']==1, 'replay does not need to revalidate an unloaded route'
    with pytest.raises(DurableAgentGraphConflict):
        select_route(fabric,**{**args,'command_id':'stale-new-command'})
    assert not a.requests and not b.requests


def test_other_chats_moving_the_graph_do_not_refuse_a_model_change(tmp_path):
    fabric,a,b,routes = setup(tmp_path)
    opened = fabric.agent_graph.snapshot()
    capsule = fabric._retained_capsule('rocko')
    args = dict(capsule_id='rocko',model_route_ref='endpoint:b',expected_graph_revision=opened.revision,
                expected_capsule_revision=capsule.revision,observed_at_ns=max(time.time_ns(),capsule.updated_at_ns),
                command_id='select-b')
    child = fabric._retained_capsule('child-1')
    select_route(fabric,capsule_id='child-1',model_route_ref='endpoint:a',expected_graph_revision=opened.revision,
                 expected_capsule_revision=child.revision,observed_at_ns=max(time.time_ns(),child.updated_at_ns),
                 command_id='select-child')
    assert fabric.agent_graph.snapshot().revision > opened.revision
    assert select_route(fabric,**args)['selected_route_ref']=='endpoint:b'
    moved = fabric.agent_graph.snapshot().revision
    select_route(fabric,capsule_id='child-1',model_route_ref='endpoint:b',expected_graph_revision=opened.revision,
                 expected_capsule_revision=child.revision+1,observed_at_ns=time.time_ns(),command_id='select-child-2')
    assert fabric.agent_graph.snapshot().revision > moved
    assert select_route(fabric,**args)['capsule_revision']==capsule.revision+1, 'a lost response replays exactly'


def test_a_chat_landing_during_the_change_does_not_refuse_it(tmp_path, monkeypatch):
    fabric,a,b,routes = setup(tmp_path)
    stale = fabric.agent_graph.snapshot()
    child = fabric._retained_capsule('child-1')
    select_route(fabric,capsule_id='child-1',model_route_ref='endpoint:a',expected_graph_revision=stale.revision,
                 expected_capsule_revision=child.revision,observed_at_ns=max(time.time_ns(),child.updated_at_ns),
                 command_id='select-child')
    real = fabric.agent_graph.snapshot
    reads = []
    def first_read_is_stale():
        reads.append(1)
        return stale if len(reads) == 1 else real()
    capsule = fabric._retained_capsule('rocko')
    monkeypatch.setattr(fabric.agent_graph,'snapshot',first_read_is_stale)
    assert select_route(fabric,capsule_id='rocko',model_route_ref='endpoint:b',expected_graph_revision=stale.revision,
                        expected_capsule_revision=capsule.revision,observed_at_ns=max(time.time_ns(),capsule.updated_at_ns),
                        command_id='choose-at')['selected_route_ref']=='endpoint:b'


def test_this_agent_moving_still_refuses_a_stale_model_change(tmp_path):
    fabric,a,b,routes = setup(tmp_path)
    state = fabric.agent_graph.snapshot()
    capsule = fabric._retained_capsule('rocko')
    choose(fabric,'endpoint:a','first')
    with pytest.raises(DurableAgentGraphConflict,match='capsule revision mismatch'):
        select_route(fabric,capsule_id='rocko',model_route_ref='endpoint:b',expected_graph_revision=state.revision,
                     expected_capsule_revision=capsule.revision,observed_at_ns=time.time_ns(),command_id='second')
    assert fabric._retained_capsule('rocko').model_route_ref=='endpoint:a'


def test_a_lead_moving_an_agent_by_tool_is_not_refused_by_other_agents_starting(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    executor = _Executor('next.worker', 'next-model', 'next', 18123)
    resolver = _ModelRouteResolver({'endpoint:next': executor})
    resolver.configured_model_routes = lambda: [metadata('endpoint:next', executor)]
    fabric, broker, first, reviewer = _route_execution_fabric(tmp_path, resolver)
    for cid, parent, caps, children, depth in (('branch-owner', 'rocko', ('orchestrators.manage',), True, 1),
                                               ('private-child', 'branch-owner', (), False, 0)):
        fabric.create_capsule(capsule_id=cid, parent_capsule_id=parent, capsule_kind='sub_orchestrator',
            origin='delegated', name=cid, objective='Future model metadata only.', isolation_level='logical',
            project_ids=(), capability_ids=caps, can_create_children=children,
            max_descendant_depth=depth, command_id='create-'+cid)
    fabric.grant_visibility(grant_id='fixture-content', subject_capsule_id='private-child',
        grantee_kind='capsule', grantee_id='branch-owner', scope_kind='capsule', scope_id='private-child',
        permissions=('publish_content',), expires_at_ns=None, command_id='fixture-content')
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext('select-by-tool', ApplicationPrincipal.internal('capsule/branch-owner', ('orchestrators:manage',)))
    read = fabric.agent_graph.snapshot()
    capsule = fabric._retained_capsule('private-child')
    fabric.create_capsule(capsule_id='started-meanwhile', parent_capsule_id='rocko', capsule_kind='sub_orchestrator',
        origin='delegated', name='started-meanwhile', objective='Moves the graph.', isolation_level='logical',
        project_ids=(), capability_ids=(), can_create_children=False, max_descendant_depth=0, command_id='create-meanwhile')
    assert fabric.agent_graph.snapshot().revision > read.revision
    result = services.invoke('orchestrators.manage', context, {'action':'model_select', 'capsule_id':'private-child',
        'model_route_ref':'endpoint:next', 'expected_graph_revision':read.revision, 'expected_capsule_revision':capsule.revision,
        'command_id':'tool-select', 'observed_at_ns':str(time.time_ns())})
    assert result.ok, result.as_dict()


def test_active_request_and_paused_approval_keep_the_original_executor_after_selection(tmp_path):
    fabric,a,b,routes = setup(tmp_path)
    original = fabric._retained_capsule('rocko')
    append_input(fabric,original)
    with fabric.event_store.acquire_execution_lease(session_stream_id(original.session)):
        pin_request_executor(fabric,original,'turn',a)
    choose(fabric,'endpoint:b')
    current = fabric._retained_capsule('rocko')
    pinned = request_capsule(fabric,current,'turn')
    assert current.model_route_ref=='endpoint:b' and pinned.model_route_ref is None
    verify_request_executor(fabric,pinned,'turn',a)
    with pytest.raises(ValueError,match='pending tool'):
        verify_request_executor(fabric,pinned,'turn',b)
    assert request_capsule(fabric,current,'next-turn').model_route_ref=='endpoint:b'
    # Permissions are live: only the route is restored, not old capability grants.
    reduced = replace(current,capability_ids=())
    assert request_capsule(fabric,reduced,'turn').capability_ids==()
    status = selection_status(fabric,'rocko')
    assert status['selected_route_ref']=='endpoint:b' and status['existing_requests'][0]['model']=='model-a'


def test_legacy_unfinished_turn_is_not_silently_moved_and_unknown_routes_make_no_graph_event(tmp_path):
    fabric,a,b,routes = setup(tmp_path)
    before = fabric.agent_graph.snapshot()
    with pytest.raises(ValueError,match='not currently configured'):
        choose(fabric,'endpoint:missing')
    assert fabric.agent_graph.snapshot()==before
    append_input(fabric,fabric._retained_capsule('rocko'),started=True)
    with pytest.raises(ValueError,match='legacy request'):
        choose(fabric,'endpoint:b')
    assert fabric.agent_graph.snapshot()==before


def test_changed_owner_configuration_cannot_receive_a_saved_request(tmp_path):
    fabric,a,b,routes = setup(tmp_path)
    capsule = fabric._retained_capsule('rocko')
    pin_request_executor(fabric,capsule,'turn',a)
    a.context_tokens=4096
    with pytest.raises(ValueError,match='original request model changed'):
        verify_request_executor(fabric,capsule,'turn',a)


def test_role_restriction_and_reset_to_inherited_selection(tmp_path):
    fabric,a,b,routes = setup(tmp_path)
    routes[1]['supported_roles']=['worker']
    with pytest.raises(ValueError,match='agent role'):
        choose(fabric,'endpoint:b')
    choose(fabric,'endpoint:a')
    assert choose(fabric,None,'reset')['selected_route_ref'] is None


def test_real_chat_uses_new_selection_and_preserves_previous_reply_replay(tmp_path):
    second = _Executor('switched.worker','switched-model','second reply',18121)
    second.context_tokens=16384
    resolver = _ModelRouteResolver({'endpoint:second':second})
    resolver.configured_model_routes=lambda:[metadata('endpoint:second',second)]
    fabric,broker,first,_reviewer = _route_execution_fabric(tmp_path,resolver)
    before = fabric.chat(capsule_id='rocko',request_id='before',prompt='First request')
    assert before['result']['provider_id']=='bootstrap.worker'
    choose(fabric,'endpoint:second')
    after = fabric.chat(capsule_id='rocko',request_id='after',prompt='Second request')
    assert after['result']['provider_id']=='switched.worker'
    replay = fabric.chat(capsule_id='rocko',request_id='before',prompt='First request')
    assert replay['replayed'] and replay['result']['provider_id']=='bootstrap.worker'
    assert len(first.requests)==1 and len(second.requests)==1
    assert read_pin(fabric,fabric._retained_capsule('rocko'),'after')['model_route_ref']=='endpoint:second'


def test_real_paused_effect_resumes_on_original_model_then_new_request_uses_new_model(tmp_path):
    from agent_rocko.model_tool_contracts import ModelToolCall
    first = _ToolExecutor([('Discover exact effect',(ModelToolCall('schema','tool_schema',{'tool_id':'application.fixture.write'}),)),
                          ('Approval required',(ModelToolCall('write','application_fixture_write',
                                  {'payload':{'value':7}}),)),('Original model finished',())])
    fabric,broker,calls = _mediated_chat_fabric(tmp_path,first)
    second = _Executor('new.worker','new-model','New model finished',18121)
    resolver = _ModelRouteResolver({'endpoint:next':second})
    resolver.configured_model_routes=lambda:[metadata('endpoint:next',second)]
    fabric.model_route_execution_resolver=resolver
    waiting = fabric.chat(capsule_id='rocko',request_id='paused',prompt='Make one effect')
    assert waiting['status']=='waiting_approval', str(first.requests[-1].messages[-1])[:1000]
    pending=waiting['pause']['details']['tool']['pending']
    choose(fabric,'endpoint:next')
    # Expiry/recovery reads must reconstruct the old authority without resolving
    # the newly selected provider or losing the pending tool's exact receipt.
    operation,_,_=fabric._chat_tool_operation_ids('rocko','paused')
    control=fabric._saved_chat_work_control(fabric._chat_capsule('rocko'),'paused',
        fabric._operation_authority(operation),fabric.event_store.read_correlation(
            session_stream_id(fabric._retained_capsule('rocko').session),'paused'))
    assert control.pending()[0].as_dict()['invocation_sha256']==pending['invocation_sha256']
    approved=fabric.chat_tool_control(capsule_id='rocko',request_id='paused',action='approve',
        invocation_id=pending['invocation']['invocation_id'],expected_invocation_sha256=pending['invocation_sha256'],
        approval_id='approve-original',approved_by='user',expires_at_ns=time.time_ns()+30_000_000_000)
    assert approved['resume_required']
    completed=fabric.chat(capsule_id='rocko',request_id='paused',prompt='Make one effect')
    assert completed['result']['content'].startswith('Original model finished\n\nHost record for this turn:')
    assert len(first.requests)==3 and second.requests==[]
    assert calls==[{'principal_id':'capsule/rocko','payload':{'value':7}}]
    following=fabric.chat(capsule_id='rocko',request_id='next',prompt='Use the selected model')
    assert following['result']['provider_id']=='new.worker' and len(second.requests)==1
    assert len(calls)==1 and broker.snapshot()['active_count']==0


def test_selecting_during_a_running_request_does_not_interrupt_or_retarget_it(tmp_path):
    entered,release=threading.Event(),threading.Event()
    class Running(_Executor):
        def execute(self,request,**kwargs):
            entered.set()
            assert release.wait(10)
            return super().execute(request,**kwargs)
    active=Running('active.worker','active-model','original finished',18122)
    following=_Executor('next.worker','next-model','next finished',18123)
    resolver=_ModelRouteResolver({'endpoint:next':following})
    resolver.configured_model_routes=lambda:[metadata('endpoint:next',following)]
    fabric,broker,_old,_reviewer=_route_execution_fabric(tmp_path,resolver)
    fabric.harness.runtime.worker=active
    result,errors=[],[]
    def run():
        try:result.append(fabric.chat(capsule_id='rocko',request_id='running',prompt='Run'))
        except BaseException as exc:errors.append(exc)
    thread=threading.Thread(target=run)
    thread.start()
    try:
        assert entered.wait(10)
        choose(fabric,'endpoint:next')
        assert following.requests==[]
    finally:
        release.set();thread.join(timeout=10)
    assert not thread.is_alive() and errors==[]
    assert result[0]['result']['provider_id']=='active.worker'
    assert fabric.chat(capsule_id='rocko',request_id='following',prompt='Next')['result']['provider_id']=='next.worker'
    assert len(active.requests)==1 and len(following.requests)==1
    assert broker.snapshot()['active_count']==0


def test_selection_api_honors_target_permissions_and_decimal_clock(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal,ApplicationServiceContext,build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from .test_orchestrator_fabric import _create_route_bound_capsule
    executor=_Executor('next.worker','next-model','next',18123)
    resolver=_ModelRouteResolver({'endpoint:next':executor})
    resolver.configured_model_routes=lambda:[metadata('endpoint:next',executor)]
    fabric,_broker,_first,_reviewer=_route_execution_fabric(tmp_path,resolver)
    _create_route_bound_capsule(fabric,capsule_id='child',capsule_kind='sub_orchestrator',model_route_ref='endpoint:next')
    services=build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    scopes=('orchestrators:read','orchestrators:manage')
    user=ApplicationServiceContext('select',ApplicationPrincipal.internal('user',scopes))
    read=services.invoke('orchestrators.read',user,{'action':'model_selection','capsule_id':'rocko'})
    assert read.ok,read.as_dict()
    capabilities=services.invoke('orchestrators.read',user,{'action':'capabilities'})
    assert capabilities.ok and 'model_selection' in capabilities.result['actions']
    choice={'action':'model_select','capsule_id':'rocko','model_route_ref':'endpoint:next',
            'expected_graph_revision':read.result['graph_revision'],'expected_capsule_revision':read.result['capsule_revision'],
            'command_id':'api-select','observed_at_ns':str(time.time_ns())}
    child=ApplicationServiceContext('forbidden',ApplicationPrincipal.internal('capsule/child',scopes))
    assert services.invoke('orchestrators.manage',child,choice).status==403
    saved=services.invoke('orchestrators.manage',user,choice)
    assert saved.ok and saved.result['restart_required'] is False,saved.as_dict()
    assert not executor.requests


@pytest.mark.parametrize('principal,grant,allowed', [
    ('user', False, True), ('first-party-ui:test', False, True),
    ('capsule/rocko', False, False), ('capsule/branch-owner', False, False),
    ('capsule/branch-owner', True, True), ('capsule/outsider', True, False),
    ('capsule/nonmanager', True, False), ('observe-user', False, False),
])
def test_user_picker_preserves_agent_model_selection_content_boundary(tmp_path, principal, grant, allowed):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    executor = _Executor('next.worker', 'next-model', 'next', 18123)
    resolver = _ModelRouteResolver({'endpoint:next': executor})
    resolver.configured_model_routes = lambda: [metadata('endpoint:next', executor)]
    fabric, broker, first, reviewer = _route_execution_fabric(tmp_path, resolver)
    for cid, parent, caps, children, depth in (
        ('branch-owner', 'rocko', ('orchestrators.manage',), True, 1),
        ('private-child', 'branch-owner', (), False, 0),
        ('outsider', 'rocko', ('orchestrators.manage',), True, 1),
        ('nonmanager', 'rocko', (), False, 0),
    ):
        fabric.create_capsule(capsule_id=cid, parent_capsule_id=parent, capsule_kind='sub_orchestrator',
            origin='delegated', name=cid, objective='Future model metadata only.', isolation_level='logical',
            project_ids=(), capability_ids=caps, can_create_children=children,
            max_descendant_depth=depth, command_id='create-'+cid)
    assert not fabric.capsule_permission_allowed(principal_id='user', capsule_id='private-child', permission='publish_content')
    if grant:
        # Isolated fixture only. The live native UI test receives no new grant.
        fabric.grant_visibility(grant_id='fixture-content', subject_capsule_id='private-child',
            grantee_kind='capsule', grantee_id=principal.removeprefix('capsule/'),
            scope_kind='capsule', scope_id='private-child', permissions=('publish_content',),
            expires_at_ns=None, command_id='fixture-content')
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    scopes = ('orchestrators:read',) if principal == 'observe-user' else ('orchestrators:manage',)
    context = ApplicationServiceContext('select-private', ApplicationPrincipal.internal(principal, scopes))
    before = fabric.agent_graph.snapshot()
    capsule = fabric._retained_capsule('private-child')
    choice = {'action':'model_select', 'capsule_id':'private-child', 'model_route_ref':'endpoint:next',
        'expected_graph_revision':before.revision, 'expected_capsule_revision':capsule.revision,
        'command_id':'private-future-model', 'observed_at_ns':str(time.time_ns())}
    result = services.invoke('orchestrators.manage', context, choice)
    assert result.ok is allowed, result.as_dict()
    after = fabric.agent_graph.snapshot()
    assert after.grants == before.grants
    assert fabric._retained_capsule('private-child').capability_ids == capsule.capability_ids
    if allowed:
        assert result.result['selected_route_ref'] == 'endpoint:next'
        assert result.result['applies_to'] == 'future_requests' and not result.result['model_load_started']
    else:
        assert result.status == 403 and after == before
    assert not executor.requests and not first.requests and not reviewer.requests
    assert broker.snapshot()['active_activity_count'] == 0


def test_selection_exposes_only_safe_current_capacity_observation(tmp_path):
    fabric, a, b, routes = setup(tmp_path)
    fabric.model_route_execution_resolver.model_route_display_metadata = lambda: {
        'endpoint:a': {'capacity_group':'cli-0123456789abcdef01234567', 'credential_ref':'private'}}
    fabric.model_route_execution_resolver.route_statuses = lambda: [
        {'route_ref':'endpoint:a','available_capacity':0,'capacity_state':'saturated','profile':'private'},
        {'route_ref':'endpoint:b','available_capacity':True,'capacity_state':'invented'}]
    result = selection_status(fabric, 'rocko')['routes']
    assert result[0]['available_capacity'] == 0 and result[0]['capacity_state'] == 'saturated'
    assert result[0]['capacity_group'].startswith('cli-') and 'profile' not in result[0] and 'credential_ref' not in result[0]
    assert 'available_capacity' not in result[1] and 'capacity_state' not in result[1]
    assert not a.requests and not b.requests


def test_selection_distinguishes_idle_cooling_from_busy_saturation(tmp_path):
    fabric, *_ = setup(tmp_path)
    saturated = dict(available_capacity=0, capacity_state='saturated')
    hold = dict(cooldown_scope='this_login', cooldown_state='cooling', cooldown_reason='repeated_failures',
                cooldown_seconds=30.25, cooldown_until=1800000000.25)
    fabric.model_route_execution_resolver.route_statuses = lambda: [
        dict(saturated, route_ref='endpoint:a', active_invocation_count=0, shared_login_active_count=0, **hold),
        dict(saturated, route_ref='endpoint:b', active_invocation_count=1)]
    idle, busy = selection_status(fabric, 'rocko')['routes']
    assert idle['capacity_state'] == busy['capacity_state'] == 'saturated'
    assert hold.items() <= idle.items() and idle['cooldown_note'] and idle['held_note']
    assert not hold.keys() & busy.keys() and 'held_note' not in busy


def test_selection_cooling_metadata_does_not_expose_private_status_fields(tmp_path):
    fabric, *_ = setup(tmp_path)
    fabric.model_route_execution_resolver.route_statuses = lambda: [
        dict(route_ref='endpoint:a', cooldown_seconds=12, cooldown_until=float('inf'), cooldown_state='private',
             cooldown_reason='private', cooldown_scope='private', cooldown_note='private', held_note='private',
             credential_ref='private', endpoint='private', profile='private'),
        dict(route_ref='endpoint:b', cooldown_seconds=True, cooldown_until=1234, cooldown_state='cooling')]
    first, second = selection_status(fabric, 'rocko')['routes']
    assert 'private' not in str(first) and 'cooldown_until' not in first
    assert 'cooldown_seconds' not in second and 'cooldown_state' not in second
