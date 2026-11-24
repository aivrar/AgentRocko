"""A missing upload becomes retryable only after a durable no-dispatch fence."""
import ast
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import sys
import threading

import pytest

from agent_rocko.tts_private_api import TtsPrivateApiError
from .test_tts_application_services import _context
from .test_tts_transcription_gateway import runtime as runtime, upload
from .test_tts_transcription_receipts import GEN, NAMESPACE, TOKEN, binding, gateway, pages, receipts as receipts
from .test_tts_transcription_recovery import setup as setup, recover


def test_unadmitted_fence_is_durable_and_delayed_upload_never_stages_or_runs(tmp_path, receipts):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    bound = binding(receipts)
    assert store.fence_unadmitted(TOKEN, bound)
    first = store.observe(TOKEN, NAMESPACE)
    assert first['state'] == 'failed' and first['reason_code'] == 'asr.not_dispatched'
    assert first['worker_identity_sha256'] is None and not first['result_retained']
    assert not store.fence_unadmitted(TOKEN, bound)
    for generation in (GEN, 'e' * 32):
        restarted = receipts.TranscriptionReceiptStore(tmp_path, generation)
        service, calls = gateway(receipts, restarted)
        assert asyncio.run(service.submit(TOKEN, bound, '.wav', pages())) == first
        assert not calls and not (tmp_path/(TOKEN+'.wav')).exists()
    with sqlite3.connect(store.path) as connection:
        assert connection.execute('SELECT input_retained FROM attempts WHERE submission_id=?', (TOKEN,)).fetchone()[0] == 0
    # Normal later-generation retirement can drop the row, but never reopen its ID.
    assert restarted.admit('asr-'+'e'*32+'-'+'f'*32, bound)
    with pytest.raises(receipts.ReceiptError, match='origin_unavailable'):
        asyncio.run(service.submit(TOKEN, bound, '.wav', pages()))
    assert not calls


@pytest.mark.parametrize('state', ['accepted', 'dispatched', 'unknown', 'completed'])
def test_existing_attempt_is_never_cancelled_or_released_by_fencing(tmp_path, receipts, state):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    bound = binding(receipts)
    assert store.admit(TOKEN, bound)
    if state != 'accepted':
        store.dispatch(TOKEN, NAMESPACE, 'd'*64)
    if state == 'unknown':
        store.unsettled(TOKEN, NAMESPACE, before_dispatch=False)
    if state == 'completed':
        store.complete(TOKEN, NAMESPACE, 'd'*64, {'text': 'One light.'})
    before = store.path.read_bytes()
    assert not store.fence_unadmitted(TOKEN, bound)
    assert store.path.read_bytes() == before
    assert store.observe(TOKEN, NAMESPACE)['state'] == state


def test_fence_refuses_foreign_namespace_changed_binding_old_origin_and_full_capacity(tmp_path, receipts, monkeypatch):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    bound = binding(receipts)
    assert store.fence_unadmitted(TOKEN, bound)
    with pytest.raises(receipts.ReceiptError, match='attempt_unavailable'):
        store.fence_unadmitted(TOKEN, {**bound, 'authority_namespace': 'e'*64})
    with pytest.raises(receipts.ReceiptError, match='identity_conflict'):
        store.fence_unadmitted(TOKEN, {**bound, 'operation_id': 'changed'})
    with pytest.raises(receipts.ReceiptError, match='origin_unavailable'):
        store.fence_unadmitted('asr-'+'e'*32+'-'+'f'*32, bound)
    monkeypatch.setattr(receipts, 'MAX_ATTEMPTS', 1)
    monkeypatch.setattr(receipts, 'MAX_UNADMITTED_FENCES', 0)
    with pytest.raises(receipts.ReceiptError, match='receipt_capacity'):
        store.fence_unadmitted('asr-'+GEN+'-'+'f'*32, bound)
    assert store.observe(TOKEN, NAMESPACE)['state'] == 'failed'


def test_upload_admission_and_fence_share_one_atomic_winner(tmp_path, receipts):
    stores = [receipts.TranscriptionReceiptStore(tmp_path, GEN) for _ in range(2)]
    gate = threading.Barrier(2)
    def attempt(index):
        gate.wait(5)
        return (stores[index].admit if index == 0 else stores[index].fence_unadmitted)(TOKEN, binding(receipts))
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, (0,1)))
    assert sorted(outcomes) == [False, True]
    assert stores[0].observe(TOKEN, NAMESPACE)['state'] == ('accepted' if outcomes[0] else 'failed')


@pytest.fixture
def fence_route(runtime, monkeypatch):
    ns, module, store, registry, worker, calls = runtime
    path = Path('engines/tts_server/server/tts_api_server.py')
    node = next(n for n in ast.parse(path.read_text()).body
        if isinstance(n, ast.AsyncFunctionDef) and n.name == 'fence_unadmitted_transcription')
    node.decorator_list = []
    monkeypatch.setitem(sys.modules, 'transcription_receipts', module)
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'), ns)
    return runtime


def request_body(payload, namespace=NAMESPACE):
    class Request:
        headers = {'X-AR-ASR-Namespace': namespace}
        async def stream(self):
            yield json.dumps(payload).encode()
    return Request()


def test_real_private_fence_route_blocks_late_upload_and_rejects_foreign_owner(fence_route):
    from fastapi import HTTPException
    ns, module, store, registry, worker, calls = fence_route
    bound = binding(module)
    with pytest.raises(HTTPException) as error:
        asyncio.run(ns['fence_unadmitted_transcription'](TOKEN,request_body(bound,'e'*64)))
    assert error.value.status_code == 404
    result = asyncio.run(ns['fence_unadmitted_transcription'](TOKEN,request_body(bound)))
    assert result['state'] == 'failed'
    delayed = asyncio.run(ns['transcribe_upload'](upload(),submission_id=TOKEN,binding_json=json.dumps(bound)))
    assert delayed == result and not calls and worker.status == 'ready'


@pytest.mark.parametrize('invalid, status', [([],422), ({'operation_id':'incomplete'},422), ({'extra':'x'*5000},413)])
def test_private_fence_route_refuses_invalid_or_oversized_binding_without_admission(fence_route, invalid, status):
    from fastapi import HTTPException
    ns, module, store, registry, worker, calls = fence_route
    with pytest.raises(HTTPException) as error:
        asyncio.run(ns['fence_unadmitted_transcription'](TOKEN,request_body(invalid)))
    assert error.value.status_code == status
    with pytest.raises(module.ReceiptError, match='attempt_unavailable'):
        store.observe(TOKEN,NAMESPACE)
    assert not calls and worker.status == 'ready'


def test_lost_upload_before_private_admission_recovers_fence_and_allows_a_new_attempt(setup, monkeypatch):
    registry, artifacts, operations, private, payload, state = setup
    from agent_rocko.tts_private_api import TtsPrivateApiClient
    original_request = TtsPrivateApiClient.request_json
    def lost_upload(client, path, **kwargs):
        state.posts += 1
        raise TtsPrivateApiError('headers may have been sent, not admitted', ambiguous=True)
    def request(client, method, path, *, payload=None, maximum=None):
        if path == '/api/transcribe/attempts/protocol':
            return {**original_request(client,method,path,payload=payload,maximum=maximum), 'unadmitted_fencing': True}
        token = path.split('/attempts/',1)[1].split('?',1)[0].split('/',1)[0]
        namespace = client.headers['X-AR-ASR-Namespace']
        state.calls.append((method,path))
        try:
            if path.endswith('/fence-unadmitted'):
                private.fence_unadmitted(token,payload)
            return private.observe(token,namespace,include_result=True)
        except Exception as exc:
            raise TtsPrivateApiError(str(exc),status=getattr(exc,'status',500)) from exc
    monkeypatch.setattr(TtsPrivateApiClient,'upload_audio_artifact',lost_upload)
    monkeypatch.setattr(TtsPrivateApiClient,'request_json',request)
    assert not registry.invoke('tts.transcribe',_context(),payload).ok
    original = operations.load('tts:original-asr')
    assert original.document['state'] == 'indeterminate'
    assert recover(registry).result['recovery']['status'] == 'known_rejected'
    after = operations.load('tts:original-asr')
    assert after.document['state'] == 'rejected' and after.document['failure_code'] == 'tts.private_not_dispatched'
    calls = list(state.calls)
    assert recover(registry).ok and state.calls == calls and state.posts == 1
    bound = original.document['private_transcription_attempt']
    # Check the delayed upload's admission, without inferring anything about exit.
    assert not private.admit(bound['submission_id'],bound['binding'])
    renamed = {**payload,'operation_id':'new-safe-asr','idempotency_key':'new-safe-asr'}
    reply = registry.invoke('tts.transcribe',_context(),renamed)
    assert reply.error_code != 'tts.transcription_pending' and state.posts == 2


@pytest.mark.parametrize('support', [False, 'old_generation', 'missing_protocol'])
def test_unavailable_receipt_without_same_generation_feature_stays_unresolved(setup, monkeypatch, support):
    registry, artifacts, operations, private, payload, state = setup
    from agent_rocko.tts_private_api import TtsPrivateApiClient
    original_request = TtsPrivateApiClient.request_json
    assert not registry.invoke('tts.transcribe',_context(),payload).ok
    state.get_error = 404
    def request(client, method, path, *, payload=None, maximum=None):
        if path == '/api/transcribe/attempts/protocol':
            if support == 'missing_protocol':
                raise TtsPrivateApiError('unsupported legacy protocol', status=404)
            response = original_request(client,method,path,payload=payload,maximum=maximum)
            return {**response,'unadmitted_fencing': support is not False,
                'gateway_generation': 'e'*32 if support == 'old_generation' else GEN}
        assert method == 'GET', 'Unsupported/old gateway must not receive a fence write'
        return original_request(client,method,path,payload=payload,maximum=maximum)
    monkeypatch.setattr(TtsPrivateApiClient,'request_json',request)
    before = operations.load('tts:original-asr')
    result = recover(registry)
    assert result.ok and result.result['recovery']['status'] == 'unresolved'
    assert operations.load('tts:original-asr') == before and state.posts == 1
