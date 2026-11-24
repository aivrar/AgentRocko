"""An identity-check failure undoes only an exact, never-dispatched reservation."""
import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest

from .test_tts_transcription_gateway import runtime as runtime, upload
from .test_tts_transcription_receipts import TOKEN, NAMESPACE, binding


@pytest.mark.parametrize('failure', ['observation_error', 'inconclusive_observation'])
def test_transient_identity_failure_releases_original_unstarted_worker(runtime, monkeypatch, failure):
    ns, module, store, registry, worker, calls = runtime
    observations = []

    def observe(pid, **kwargs):
        observations.append(pid)
        if len(observations) == 1:
            if failure == 'observation_error':
                raise OSError('temporary process observation failure')
            return SimpleNamespace(state='unknown', process_start_token=None)
        return SimpleNamespace(state='running', process_start_token='start:42')

    monkeypatch.setattr('agent_rocko.process_identity.observe_process_identity', observe)
    with pytest.raises((OSError, __import__('fastapi').HTTPException)):
        asyncio.run(ns['transcribe_upload'](upload(), submission_id=TOKEN,
                                           binding_json=json.dumps(binding(module))))
    saved = store.observe(TOKEN, NAMESPACE)
    assert saved['state'] == 'failed' and saved['reason_code'] == 'asr.not_dispatched'
    assert saved['worker_identity_sha256'] is None and not calls
    assert worker.status == 'ready' and worker.current_job is None
    assert observations == [42, 42]
    assert not (store.root / (TOKEN + '.wav')).exists()
    # Exact replay cannot acquire the released worker or perform inference.
    assert asyncio.run(ns['transcribe_upload'](upload(), submission_id=TOKEN,
                                             binding_json=json.dumps(binding(module)))) == saved
    assert not calls and observations == [42, 42]


@pytest.mark.parametrize('change', ['port', 'process_start', 'registered_worker', 'dead', 'persistent_observation'])
def test_unstarted_cleanup_keeps_replaced_or_unverifiable_reservation_busy(runtime, monkeypatch, change):
    ns, module, store, registry, worker, calls = runtime
    count = 0

    def observe(pid, **kwargs):
        nonlocal count
        count += 1
        if count == 1:
            if change == 'port':
                worker.port += 1
            elif change == 'process_start':
                worker.process_start_token = 'start:replacement'
            elif change == 'registered_worker':
                registry.register(type(worker)(worker.worker_id, 'whisper', 19000, 'cpu',
                    process=worker.process, process_start_token='start:42', status='busy', current_job=TOKEN))
            elif change == 'dead':
                worker.process.poll = lambda: 1
            raise OSError('first identity check failed')
        if change == 'persistent_observation':
            raise OSError('still unobservable')
        return SimpleNamespace(state='running', process_start_token=worker.process_start_token)

    monkeypatch.setattr('agent_rocko.process_identity.observe_process_identity', observe)
    with pytest.raises(OSError):
        asyncio.run(ns['transcribe_upload'](upload(), submission_id=TOKEN,
                                           binding_json=json.dumps(binding(module))))
    saved = store.observe(TOKEN, NAMESPACE)
    assert saved['state'] == 'failed' and saved['reason_code'] == 'asr.not_dispatched'
    assert saved['worker_identity_sha256'] is None and not calls
    current = registry.get(worker.worker_id)
    assert current.status == 'busy' and current.current_job == TOKEN
    assert not (store.root / (TOKEN + '.wav')).exists()


def test_unstarted_release_requires_durable_no_dispatch_settlement(runtime, monkeypatch):
    ns, module, store, registry, worker, calls = runtime
    count = 0

    def observe(pid, **kwargs):
        nonlocal count
        count += 1
        raise OSError('unverified process')

    def fail_note(*args, **kwargs):
        raise OSError('durable outcome unavailable')

    monkeypatch.setattr('agent_rocko.process_identity.observe_process_identity', observe)
    monkeypatch.setattr(store, 'unsettled', fail_note)
    with pytest.raises(OSError):
        asyncio.run(ns['transcribe_upload'](upload(), submission_id=TOKEN,
                                           binding_json=json.dumps(binding(module))))
    assert store.observe(TOKEN, NAMESPACE)['state'] == 'accepted'
    assert worker.status == 'busy' and worker.current_job == TOKEN and count == 1 and not calls
    assert (store.root / (TOKEN + '.wav')).exists()
    with sqlite3.connect(store.path) as connection:
        assert connection.execute('SELECT input_retained FROM attempts WHERE submission_id=?', (TOKEN,)).fetchone()[0] == 1
