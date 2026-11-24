import json
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.endpoint_configuration import normalize_endpoint_configurations
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.endpoint_key_intake import import_chat_keys
from agent_rocko.endpoint_model_pool import EndpointModelPool
from agent_rocko.hosted_providers import hosted_providers
from .test_endpoint_model_discovery import manager, context, request, transport
from .test_endpoint_configuration_service import route

SECRET = 'synthetic-key-for-chat-intake'

def test_current_policy_enrolls_real_available_tools_with_bounded_descriptions():
    from agent_rocko.application_services import load_application_service_catalog
    from agent_rocko.mediated_application_services import _all_tool_projections
    definitions=load_application_service_catalog()
    ids=tuple(sorted(row.capability_id for row in definitions))
    tools=[tool for definition in definitions for tool,_,_ in _all_tool_projections(definition,ids,'capsule/rocko',recursive_coordination=True,discovery_version=74)]
    assert len(tools)>100 and max(len(tool.description) for tool in tools)<=4096
    fleet=[tool for tool in tools if tool.tool_id in ('application.models.fleet','application.models.fleet.effects')]
    assert fleet and all('usage_policy' in tool.description and 'credential_ref' in tool.description for tool in fleet)

def local_context(**changes):
    result = context(**changes)
    result.principal = SimpleNamespace(principal_id='first-party-ui:test', authenticated=True, remote=False, transport='http')
    return result

def test_explicit_chat_key_is_vaulted_and_not_returned_and_retry_does_not_rotate(tmp_path):
    m = manager(tmp_path)
    prompt = 'Set up Groq using this Groq API key: ' + SECRET
    payload = {'action':'endpoints.chat_keys','prompt':prompt}
    result = handle_endpoint_configuration(m, local_context(), payload)
    assert SECRET not in json.dumps(result)
    assert 'API key:' not in result['prompt'] and 'GROQ_API_KEY=' not in result['prompt']
    assert result['credentials'] == [{'provider_id':'groq','endpoint':'https://api.groq.com/openai/v1','credential_ref':'groq:chat'}]
    before = m.credentials.list()
    assert handle_endpoint_configuration(m, local_context(), payload) == result
    assert m.credentials.list() == before
    assert m.credentials.get_for_endpoint('groq:chat', provider='groq', base_url='https://api.groq.com/openai/v1') == SECRET
    assert m.store.snapshot()['routes'] == []
    different=handle_endpoint_configuration(m, local_context(), {**payload,'prompt':prompt+'different'})
    assert different['credentials'][0]['credential_ref']=='groq:chat2'
    assert len(m.credentials.list())==2 and m.credentials.list()[0]==before[0]
    assert handle_endpoint_configuration(m, local_context(), {**payload,'prompt':prompt+'different'})==different

@pytest.mark.parametrize('change', [{'mediated_workload_id':'worker'}, {'remote':True}, {'principal_id':'agent:one'}])
def test_chat_key_intake_is_only_direct_local_user(tmp_path, change):
    ctx = local_context()
    if 'mediated_workload_id' in change:
        ctx.mediated_workload_id = change['mediated_workload_id']
    else:
        for key,value in change.items():
            setattr(ctx.principal,key,value)
    m = manager(tmp_path)
    with pytest.raises(ApplicationServiceError):
        import_chat_keys(m,ctx,'GROQ_API_KEY='+SECRET)
    assert not m.credentials.list()

def test_user_selected_env_file_import_is_bounded_and_does_not_send_file_to_model(tmp_path):
    source=tmp_path/'accounts.env'
    source.write_text('GROQ_API_KEY='+SECRET+'\nGEMINI_API_KEY='+SECRET+'-gemini\nGITHUB_MODELS_TOKEN='+SECRET+'-github\n')
    m=manager(tmp_path/'state')
    result=import_chat_keys(m,local_context(),'Please connect these.\nAPI keys file: '+str(source))
    assert len(result['credentials'])==2
    assert result['unavailable_providers'][0]['provider_id']=='github'
    assert SECRET not in json.dumps(result) and str(source) not in result['prompt']
    source.write_bytes(b'x'*50000)
    with pytest.raises(ValueError,match='48 KiB'):
        import_chat_keys(m,local_context(),'API keys file: '+str(source))

def test_custom_compatible_provider_uses_explicit_https_origin(tmp_path):
    m=manager(tmp_path)
    prompt='Connect this provider.\nProvider: newcompany\nEndpoint: https://api.newcompany.test/v1\nAPI key: '+SECRET
    result=import_chat_keys(m,local_context(),prompt)
    assert result['credentials'][0]['credential_ref']=='newcompany:chat'
    assert result['credentials'][0]['endpoint']=='https://api.newcompany.test/v1'
    assert SECRET not in json.dumps(result) and 'API key:' not in result['prompt']
    with pytest.raises(ValueError,match='HTTPS'):
        import_chat_keys(m,local_context(),prompt.replace('https://','http://'))

def test_free_route_cooldown_preserves_permits_and_expires_without_a_probe(tmp_path,monkeypatch):
    from agent_rocko.model_provider import ModelProviderError
    from agent_rocko.endpoint_model_pool import _PoolExecutor
    from agent_rocko.model_route_selection import select_model_route
    now=[10.0]
    monkeypatch.setattr('agent_rocko.endpoint_model_pool.time.monotonic',lambda:now[0])
    calls=[]
    class Adapter:
        route=SimpleNamespace()
        context_tokens=32768
        rate_limit_observation={'retry_after_seconds':60,'balance':None}
        def execute(self,*args,**kwargs):
            calls.append(1)
            raise ModelProviderError('upstream_status','rate limited',status_code=429)
    executor=_PoolExecutor(Adapter(),2)
    for _ in range(2):
        with pytest.raises(ModelProviderError):
            executor.execute(None)
    assert len(calls)==1
    status=executor.status('endpoint:free')
    assert status['available_capacity']==0 and status['active_invocation_count']==0 and status['cooldown_seconds']==60
    catalog=[{'route_ref':'endpoint:free','privacy':'remote_allowed','context_tokens':32768,'supported_roles':['worker']}]
    selected=select_model_route({'candidate_route_refs':['endpoint:free'],'role':'worker','minimum_context_tokens':16384,'privacy':'remote_allowed'},routes=catalog,statuses=[status])
    assert selected['selected_route_ref'] is None
    now[0]=71
    assert executor.status('endpoint:free')['available_capacity']==2
    assert len(calls)==1

@pytest.mark.parametrize(('provider','endpoint','value','expected_path','expected_id','tokens'), [
 ('gemini','https://generativelanguage.googleapis.com/v1beta/openai',{'models':[{'name':'models/test-chat','inputTokenLimit':1048576,'outputTokenLimit':32768,'supportedGenerationMethods':['generateContent']},{'name':'models/embed','supportedGenerationMethods':['embedContent']}]},'/v1beta/models?pageSize=1000','test-chat',1048576),
 ('cohere','https://api.cohere.com/compatibility/v1',{'models':[{'name':'test-command','context_length':262144,'endpoints':['chat']}]},'/v1/models?page_size=1000','test-command',262144),
 ('cloudflare','https://api.cloudflare.com/client/v4/accounts/'+'a'*32+'/ai/v1',{'result':[{'id':'internal-id','name':'@cf/test/chat','task':{'name':'Text Generation'},'properties':[{'property_id':'context_window','value':'32768'}]}]},'/client/v4/accounts/'+'a'*32+'/ai/models/search?per_page=100','@cf/test/chat',32768),
])
def test_native_advertised_context_uses_same_credential_origin_and_filters_non_chat(tmp_path,monkeypatch,provider,endpoint,value,expected_path,expected_id,tokens):
    m=manager(tmp_path)
    m.credentials.save(provider,'test',SECRET,base_url=endpoint)
    seen=transport(monkeypatch,value)
    result=handle_endpoint_configuration(m,context(),request(provider_id=provider,endpoint=endpoint,credential_ref=provider+':test'))
    assert seen['requests'][0][:2]==('GET',expected_path)
    headers=seen['requests'][0][2]
    assert headers.get('x-goog-api-key' if provider=='gemini' else 'Authorization') == (SECRET if provider=='gemini' else 'Bearer '+SECRET)
    assert result['models'][0]['id']==expected_id and result['models'][0]['context_tokens']==tokens
    assert len(result['models'])==1 and SECRET not in json.dumps(result)
    assert result['verification']=='advertised_only'

def test_usage_is_explicit_and_old_routes_keep_canonical_shape(tmp_path):
    legacy=normalize_endpoint_configurations([route()])[0]
    assert 'usage_policy' not in legacy
    seen=[]
    def adapter(model_route, **options):
        seen.append(options)
        return SimpleNamespace(route=model_route,context_tokens=options['context_tokens'])
    pool=EndpointModelPool([{**legacy,'usage_policy':'free_tier'}],manager(tmp_path).credentials,provider_limits={'example':2},adapter_factory=adapter)
    assert seen[0]['max_rate_limit_retries']==0
    assert pool.configured_model_routes()[0]['usage_policy']=='free_tier'
    from agent_rocko.inference_team_specs import normalize_inference_model_routes
    assert normalize_inference_model_routes(pool.configured_model_routes())[0]['route_ref']==legacy['route_ref']
    with pytest.raises(ValueError,match='Usage policy'):
        normalize_endpoint_configurations([{**legacy,'usage_policy':'unlimited'}])
    directory=hosted_providers()
    assert all(row['balance']=={'status':'unknown','remaining':None} for row in directory)
    assert not next(row for row in directory if row['provider_id']=='github')['available']

def test_connection_status_exposes_owned_loaded_pool_quota_without_a_probe(tmp_path):
    m=manager(tmp_path)
    m.store.replace([route()],expected_revision=0,command_id='save',actor_id='user')
    pool=m.load_pool()
    pool.executor('endpoint:example').adapter.rate_limit_observation={'source':'response_headers','balance':None,'remaining_tokens':900}
    status=handle_endpoint_configuration(m,context(),{'action':'endpoints.status'})
    assert status['running_routes'][0]['rate_limits']['remaining_tokens']==900
    assert status['running_routes'][0]['rate_limits']['balance'] is None

def test_native_inventory_pages_are_same_origin_and_continuation_is_only_an_encoded_token(tmp_path,monkeypatch):
    from .test_endpoint_model_discovery import Response
    from agent_rocko.model_http_control import HTTPExecutionControl
    pages=[Response(json.dumps({'models':[{'name':'models/first','supportedGenerationMethods':['generateContent']}],
                               'nextPageToken':'https://evil.test/?x=1'}).encode()),
           Response(json.dumps({'models':[{'name':'models/second','supportedGenerationMethods':['generateContent']}]}).encode())]
    calls=[]
    class Connection:
        def request(self,method,path,*,headers):
            calls.append((method,path))
        def getresponse(self):return pages.pop(0)
        def close(self):pass
    def connect(control,host,port,**kwargs):
        assert host=='generativelanguage.googleapis.com' and kwargs['secure'] is True
        return Connection()
    monkeypatch.setattr(HTTPExecutionControl,'connection',connect)
    result=handle_endpoint_configuration(manager(tmp_path),context(),request(provider_id='gemini',endpoint='https://generativelanguage.googleapis.com/v1beta/openai'))
    assert [row['id'] for row in result['models']]==['first','second']
    assert calls==[('GET','/v1beta/models?pageSize=1000'),('GET','/v1beta/models?pageSize=1000&pageToken=https%3A%2F%2Fevil.test%2F%3Fx%3D1')]

def test_observed_quota_is_not_balance_and_http_date_backoff_is_respected(monkeypatch):
    from agent_rocko.endpoint_quota import response_limits
    monkeypatch.setattr('agent_rocko.endpoint_quota.time.time',lambda:0)
    class Response:
        def getheader(self,name):
            return {'Retry-After':'Thu, 01 Jan 1970 00:02:00 GMT','x-ratelimit-remaining-tokens':'900','x-ratelimit-limit-requests':'unsafe echo'}.get(name)
    observed=response_limits(Response())
    assert observed['balance'] is None and observed['remaining_tokens']==900 and observed['retry_after_seconds']==120
    assert 'limit_requests' not in observed

def test_rate_limited_worker_uses_explicit_smaller_backup_without_replaying_completed_peer(tmp_path):
    from agent_rocko.model_provider import ModelProviderError
    from .test_workflow_failure_recovery import _scenario, _policy
    scenario=_scenario(tmp_path,backup=True)
    def work(document):
        if document['assignment']['workload_id']=='wa':
            raise ModelProviderError('upstream_status','rate limited',status_code=429)
        return json.dumps({'worker':'wb','ok':True})
    scenario.worker.reply=work
    scenario.backup.context_tokens=16384
    scenario.create(failure_recovery=_policy(retry_once=False,fallback_capsules={'wa':['backup']}))
    result=scenario.run()
    assert result['status']=='accepted', result['reason']
    decision=result['rounds'][1]['recovery']['decisions'][0]
    assert decision['action']=='fallback' and decision['to_capsule_id']=='backup'
    assert scenario.counts()['wa']==scenario.counts()['wb']==scenario.counts()['rb']==1
    assert len(scenario.backup.payloads)==1 and scenario.backup.context_tokens==16384
    assert result['outputs']['wa']['capsule_id']=='backup' and result['resource_status']=='clear'
