"""Provider transport state must survive tool turns without granting authority."""
import io
import json
import time

import pytest

from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute, OpenAICompatibleModelAdapter, ModelProviderError
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.model_tool_contracts import ModelToolCall, ModelToolDefinition

SIGNATURE='opaque-google-signature-123'
TOOL=ModelToolDefinition('ping','Ping.',{'type':'object','properties':{'value':{'type':'integer'}},'required':['value'],'additionalProperties':False})
REQUEST=ModelRequest('signed-call',(ModelMessage('user','Call ping with value 7.'),),tools=(TOOL,),max_output_tokens=512)
def call(signature=SIGNATURE):
    return {'id':'call-one','type':'function','function':{'name':'ping','arguments':'{"value":7}'},
            'extra_content':{'google':{'thought_signature':signature}}}
class Response(io.BytesIO):
    def getheader(self,name,default=None):return str(len(self.getvalue())) if name=='Content-Length' else default
def stream(items, *, indexed=True):
    rows=[{'model':'gemini','choices':[{'index':0,'delta':{'tool_calls':[{**({'index':0} if indexed else {}),**item}]},'finish_reason':None}]} for item in items]
    rows.append({'model':'gemini','choices':[{'index':0,'delta':{},'finish_reason':'tool_calls'}]})
    return Response(b''.join(b'data: '+json.dumps(row).encode()+b'\n\n' for row in rows)+b'data: [DONE]\n\n')

@pytest.mark.parametrize('streaming',[False,True])
def test_signature_survives_normalization_persistence_and_exact_google_wire_only(streaming):
    if streaming:
        normalized=OpenAICompatibleModelAdapter._read_stream(stream([call()]),request=REQUEST,cancellation=None,
            on_stream_event=None,started_monotonic_ns=time.monotonic_ns(),allow_google_metadata=True)
    else:
        response=Response(json.dumps({'model':'gemini','choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,'tool_calls':[call()]}}]}).encode())
        normalized=OpenAICompatibleModelAdapter._read_response(response,request=REQUEST,allow_google_metadata=True)
    parsed=normalized['tool_calls'][0]
    assert parsed.name=='ping' and dict(parsed.arguments)=={'value':7} and parsed.thought_signature==SIGNATURE
    restored=ModelToolCall(**json.loads(json.dumps(parsed.as_dict())))
    request=ModelRequest('next-turn',(ModelMessage('assistant','',tool_calls=(restored,)),ModelMessage('tool','{"ok":true}',tool_call_id=restored.call_id)),tools=(TOOL,))
    google=ModelRoute('gemini','https://generativelanguage.googleapis.com/v1beta/openai','test','remote_allowed')
    wire=json.loads(encode_http_model_request(google,request))
    assert wire['messages'][0]['tool_calls'][0]['extra_content']['google']['thought_signature']==SIGNATURE
    other=ModelRoute('hosted','https://other.test/v1','test','remote_allowed')
    other_wire=json.loads(encode_http_model_request(other,request))
    assert 'extra_content' not in other_wire['messages'][0]['tool_calls'][0]
    legacy=ModelToolCall(restored.call_id,restored.name,restored.arguments)
    legacy_request=ModelRequest('next-turn',(ModelMessage('assistant','',tool_calls=(legacy,)),request.messages[1]),tools=(TOOL,))
    assert encode_http_model_request(other,request)==encode_http_model_request(other,legacy_request)
    assert set(legacy.as_dict())=={'call_id','name','arguments'}

def test_signature_does_not_allow_unknown_tools_and_cannot_change_mid_stream():
    bad=call()
    bad['function']['name']='ungranted'
    with pytest.raises(ModelProviderError) as refused:
        OpenAICompatibleModelAdapter._read_stream(stream([bad]),request=REQUEST,cancellation=None,
            on_stream_event=None,started_monotonic_ns=time.monotonic_ns(),allow_google_metadata=True)
    assert refused.value.code=='unauthorized_tool_call'
    with pytest.raises(ModelProviderError,match='signature changed'):
        OpenAICompatibleModelAdapter._read_stream(stream([call(),{'extra_content':{'google':{'thought_signature':'changed'}}}]),
            request=REQUEST,cancellation=None,on_stream_event=None,started_monotonic_ns=time.monotonic_ns(),allow_google_metadata=True)
    with pytest.raises(ValueError,match='bounded opaque'):
        ModelToolCall('id','ping',{},'a'*16385)

def test_google_complete_stream_calls_can_omit_index_but_anonymous_fragments_still_fail():
    normalized=OpenAICompatibleModelAdapter._read_stream(stream([call()],indexed=False),request=REQUEST,cancellation=None,
        on_stream_event=None,started_monotonic_ns=time.monotonic_ns(),allow_google_metadata=True)
    assert normalized['tool_calls'][0].call_id=='call-one'
    with pytest.raises(ModelProviderError,match='index is invalid'):
        OpenAICompatibleModelAdapter._read_stream(stream([{'function':{'arguments':'{}'}}],indexed=False),request=REQUEST,
            cancellation=None,on_stream_event=None,started_monotonic_ns=time.monotonic_ns(),allow_google_metadata=True)
    with pytest.raises(ModelProviderError):
        OpenAICompatibleModelAdapter._read_stream(stream([call()],indexed=False),request=REQUEST,cancellation=None,
            on_stream_event=None,started_monotonic_ns=time.monotonic_ns(),allow_google_metadata=False)
