"""A proven generation cap ends the chunk once, without quality retries."""
import logging
from types import SimpleNamespace
import time
import threading
import httpx
import pytest

from agent_rocko.speech_effect_wait import SpeechGenerationLimitError
from agent_rocko.speech_effect_wait import SpeechResourceWaitError
from tests.foundation.test_speech_effect_pressure import _definitions
from tests.foundation.test_speech_transport_cleanup import gateway as gateway


@pytest.mark.parametrize('failure,code', [(SpeechGenerationLimitError, 'generation_limit'),
                                       (SpeechResourceWaitError, 'resource_unavailable')])
def test_generation_limit_does_not_repeat_chunk(tmp_path, failure, code):
    calls, updates = [], []
    def infer(*args, **kwargs):
        calls.append(1)
        raise failure('shorten the chunk')
    ns = dict(time=time, logger=logging.getLogger(__name__),
              _infer_via_worker=infer,
              job_manager=SimpleNamespace(is_cancelled=lambda _: False,
                  update_chunk=lambda *a, **kw: updates.append(kw)))
    _definitions('engines/tts_server/server/tts_api_server.py', {'_process_single_chunk'}, ns)
    result = ns['_process_single_chunk']('drama3', 'job', 0, 'hello', {}, {},
        tmp_path, 44100, 1., 0., 0., 90, False, True, 3, object())
    assert len(calls) == 1
    assert result['error'] == code
    assert updates == [{'status': 'failed', 'error': 'shorten the chunk'}]


def test_worker_reports_typed_generation_limit(tmp_path):
    class HttpError(Exception):
        def __init__(self, status_code, detail):
            self.status_code, self.detail = status_code, detail
    def infer(*args):
        raise SpeechGenerationLimitError('shorten the chunk')
    from agent_rocko.speech_worker_resources import SpeechEffectDeferred
    ns = dict(_loaded=True, _model_name='drama3', infer=infer,
              _load_lock=threading.Lock(),
              require_observed_runtime_content=lambda _: None,
              TtsRuntimeContentError=type('ContentError', (Exception,), {}),
              SpeechGenerationLimitError=SpeechGenerationLimitError,
              SpeechEffectDeferred=SpeechEffectDeferred,
              VibeVoiceReferenceError=type('OtherError', (Exception,), {}),
              HTTPException=HttpError, time=time, logger=logging.getLogger(__name__),
              gc=SimpleNamespace(collect=lambda: None))
    _definitions('engines/tts_server/server/tts_worker.py', {'api_infer'}, ns)
    with pytest.raises(HttpError) as error:
        ns['api_infer'](SimpleNamespace(text='hello', params={}))
    assert error.value.status_code == 422
    assert error.value.detail['code'] == 'speech_generation_limit'


def test_gateway_limit_keeps_exact_worker_reusable(gateway, monkeypatch):
    calls = []
    def post(*args, **kwargs):
        calls.append(1)
        return httpx.Response(422, json={'detail': {'code': 'speech_generation_limit'}})
    monkeypatch.setattr(httpx.Client, 'post', staticmethod(post))
    with pytest.raises(SpeechGenerationLimitError):
        gateway.call('synthesis')
    assert len(calls) == 1 and gateway.cleanups == 0
    assert gateway.registry.get(gateway.worker.worker_id) is gateway.worker
    assert gateway.worker.status == 'ready' and gateway.worker.current_job is None


def test_gateway_capacity_proof_does_not_repeat_or_retire_worker(gateway, monkeypatch):
    calls = []
    def post(*args, **kwargs):
        calls.append(1)
        return httpx.Response(503, json={'detail': {'code': 'speech_resource_deferred',
            'worker_id': gateway.worker.worker_id, 'native_effect_started': False,
            'reason': 'insufficient_resources'}})
    monkeypatch.setattr(httpx.Client, 'post', staticmethod(post))
    with pytest.raises(SpeechResourceWaitError):
        gateway.call('synthesis')
    assert len(calls) == 1 and gateway.cleanups == 0
    assert gateway.worker.status == 'ready' and gateway.worker.current_job is None
