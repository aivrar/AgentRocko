import json
import unittest
from unittest import mock
from agent_rocko.endpoint_configuration import normalize_endpoint_configurations as N
from agent_rocko.model_provider import ModelMessage as M,ModelProviderError as E,ModelRequest as Q,ModelRoute as R,ModelToolDefinition as T,OpenAICompatibleModelAdapter as A,sent_body as S
G=R('colab','https://g.example.com/v1','m',privacy='remote_allowed')
L=R('custom','http://127.0.0.1:8080/v1','m')
D=R('deepseek','https://api.deepseek.com','m',privacy='remote_allowed')
def q(**k):return Q(request_id='q',messages=(M('user','hi'),),max_output_tokens=64,stream=False,**k)
def c(r,e):return N([dict(route_ref='endpoint:t',provider_id=r.provider_id,endpoint=r.endpoint,model='m',privacy=r.privacy,context_tokens=4096,reasoning_effort=e)])[0]
class X(Exception):pass
class OW27(unittest.TestCase):
 def a(s,r):
  try:a=A(r,context_tokens=4096,reasoning_effort='low')
  except ValueError as x:s.fail(x)
  with mock.patch.object(a,'_encode_request',side_effect=X()):
   try:a._execute(q(tools=(T('f','d',{'type':'object','properties':{},'required':[],'additionalProperties':False}),)),cancellation=None,on_stream_event=None,caller_stream=False,control=None)
   except X:return a.reasoning_output_reserve
   except E as x:return x.code
 def test_config(s):
  for r in(G,L):
   try:s.assertEqual(c(r,'low')['reasoning_effort'],'low')
   except ValueError as x:s.fail(x)
  with s.assertRaises(ValueError):c(G,'banana')
 def test_body(s):
  for r in(G,L):
   for e in('low','none'):
    b=json.loads(S(r,q(),reasoning_effort=e));s.assertEqual(b.get('reasoning_effort'),e);s.assertNotIn('thinking',b)
 def test_adapter(s):
  s.assertEqual(s.a(G),0)
  s.assertEqual(s.a(D),'unsupported_tool_calls')