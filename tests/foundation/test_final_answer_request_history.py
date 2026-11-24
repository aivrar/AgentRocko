"""No-tools final answers retain exact complete tool history without authority."""
from http.server import BaseHTTPRequestHandler
import json

import pytest

from agent_rocko.model_provider import (
    ModelMessage, ModelRequest, ModelProviderError, OpenAICompatibleModelAdapter,
)
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_model_provider import RunningServer, _route


@pytest.fixture(autouse=True)
def _calls_sent_as_asked(monkeypatch):
    """Source306: these tests pin the wire of a call sent as asked, as on a route that doesn't stream. Calls sent
    streaming on the wire are tested in test_hosted_calls_stream.py."""
    monkeypatch.setattr("agent_rocko.model_request_context.streams", lambda route: False)


def history():
    call=ModelToolCall('past','fixture_operation',{'value':1})
    return (ModelMessage('user','Report the saved result.'),
            ModelMessage('assistant','',(call,)),
            ModelMessage('tool','{"accepted":1}',tool_call_id='past'))


@pytest.mark.parametrize('new_call',[False,True])
def test_http_final_answer_has_exact_history_but_no_tools_and_rejects_new_calls(new_call):
    observed=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            return
        def do_POST(self):
            observed.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            message={'content':'Saved result: 1.'}
            if new_call:
                message={'content':None,'tool_calls':[{'id':'new','type':'function',
                    'function':{'name':'fixture_operation','arguments':'{"value":2}'}}]}
            body=json.dumps({'model':'tool-model','choices':[{'message':message,
                'finish_reason':'tool_calls' if new_call else 'stop'}]}).encode()
            self.send_response(200)
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    with RunningServer(Handler) as server:
        request=ModelRequest('final-history',history(),stream=False)
        adapter=OpenAICompatibleModelAdapter(_route(server))
        if new_call:
            with pytest.raises(ModelProviderError,match='none were authorized'):
                adapter.execute(request)
        else:
            assert adapter.execute(request).content=='Saved result: 1.'
    assert observed[0]['messages']==[m.as_dict() for m in history()]
    assert 'tools' not in observed[0]


@pytest.mark.parametrize('messages',[
    history()[:-1],
    (history()[-1],),
    (*history()[:-1],ModelMessage('user','unfinished')),
    (*history(),*history()[1:]),
    (*history()[:-1],ModelMessage('tool','{}',tool_call_id='wrong')),
])
def test_no_tool_history_must_be_complete_paired_and_unique(messages):
    with pytest.raises(ValueError,match='complete historical exchanges'):
        ModelRequest('bad-history',messages)
