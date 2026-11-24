"""An advertised SGLang model is not ready until its own warmup has finished."""
from dataclasses import replace
import json

import pytest

import agent_rocko.inference_model_worker as worker_module
from agent_rocko.inference_model_worker import InferenceModelWorkerProtocolError, InferenceModelWorkerSupervisor
from .test_inference_model_worker import _owners, _runtime_and_model
from .test_sglang_inference_contracts import _sglang_config


@pytest.mark.parametrize('starting_status', [503, 500])
def test_models_cannot_publish_sglang_before_warmup(tmp_path, monkeypatch, starting_status):
    config = replace(_sglang_config(), served_model_id='test/model')
    runtime, model = _runtime_and_model(tmp_path, config)
    owner, containment, lifecycle, broker = _owners(tmp_path)
    supervisor = InferenceModelWorkerSupervisor(config, runtime=runtime, model=model,
        cache_root=tmp_path/'cache', run_root=tmp_path/'run', log_root=tmp_path/'log',
        containment=containment, worker_lifecycle=lifecycle, resource_broker=broker,
        resource_owner_instance_id=owner, require_linux=False)
    state={'health': starting_status, 'opened': 0, 'closed': 0, 'paths': []}

    class Connection:
        def __init__(self, *args, **kwargs): state['opened'] += 1
        def request(self, method, path, **kwargs):
            self.path=path; state['paths'].append(path)
        def getresponse(self):
            self.status=state['health'] if self.path=='/health' else 200
            return self
        def read(self, _):
            return b'' if self.path=='/health' else json.dumps({'data':[{'id':'test/model'}]}).encode()
        def close(self): state['closed'] += 1

    monkeypatch.setattr(worker_module.http.client, 'HTTPConnection', Connection)
    with pytest.raises(InferenceModelWorkerProtocolError, match='HTTP'):
        supervisor._client.models()
    assert not supervisor._client.ready()
    state['health']=200
    assert supervisor._client.models()['model_ids']==('test/model',)
    assert supervisor._client.ready()
    assert state['opened']==state['closed']
    assert state['paths'][-2:]==['/health','/v1/models']
