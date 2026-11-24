"""Durable ASR outcomes, not local flags, determine cleanup and quota."""
import asyncio
from pathlib import Path
import sqlite3

import pytest

from .test_tts_transcription_receipts import AUDIO, GEN, NAMESPACE, TOKEN, binding, gateway, pages, receipts as receipts


def input_retained(store):
    with sqlite3.connect(store.path) as connection:
        return connection.execute('SELECT input_retained FROM attempts WHERE submission_id=?', (TOKEN,)).fetchone()[0]


@pytest.mark.parametrize('failure', ['observe_after_completion', 'dispatch_commit_return', 'note_persistence'])
def test_cleanup_follows_committed_outcome_and_keeps_uncertainty(tmp_path, receipts, monkeypatch, failure):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    service, events = gateway(receipts, store)
    if failure == 'observe_after_completion':
        observe = store.observe
        raised = []

        def failing_observe(*args, **kwargs):
            if kwargs.get('include_result') and not raised:
                raised.append(True)
                raise OSError('committed result read failed')
            return observe(*args, **kwargs)

        monkeypatch.setattr(store, 'observe', failing_observe)
    else:
        dispatch = store.dispatch

        def failed_dispatch(*args):
            if failure == 'dispatch_commit_return':
                dispatch(*args)
            raise OSError('dispatch return/persistence uncertain')

        monkeypatch.setattr(store, 'dispatch', failed_dispatch)
        if failure == 'note_persistence':
            monkeypatch.setattr(store, 'unsettled', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('note failed')))
    with pytest.raises(OSError):
        asyncio.run(service.submit(TOKEN, binding(receipts), '.wav', pages()))
    observed = store.observe(TOKEN, NAMESPACE, include_result=True)
    if failure == 'observe_after_completion':
        assert observed['state'] == 'completed' and observed['result']['text']
        assert [event[0] for event in events] == ['acquire', 'infer', 'release']
        assert not input_retained(store) and not (tmp_path / (TOKEN + '.wav')).exists()
    else:
        assert observed['state'] == ('dispatched' if failure == 'dispatch_commit_return' else 'accepted')
        assert [event[0] for event in events] == ['acquire']
        assert input_retained(store) and (tmp_path / (TOKEN + '.wav')).read_bytes() == AUDIO


@pytest.mark.parametrize('foreign_file', [False, True])
def test_exclusive_creation_refusal_releases_only_logical_input_charge(tmp_path, receipts, monkeypatch, foreign_file):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    service, events = gateway(receipts, store)
    target = tmp_path / (TOKEN + '.wav')
    if foreign_file:
        target.write_bytes(b'foreign-file')
    else:
        original_open = Path.open

        def refuse_open(path, mode='r', *args, **kwargs):
            if path == target and mode == 'xb':
                raise OSError('creation refused')
            return original_open(path, mode, *args, **kwargs)

        monkeypatch.setattr(Path, 'open', refuse_open)
    with pytest.raises(OSError):
        asyncio.run(service.submit(TOKEN, binding(receipts), '.wav', pages()))
    observed = store.observe(TOKEN, NAMESPACE)
    assert observed['state'] == 'failed' and not input_retained(store) and not events
    assert target.read_bytes() == b'foreign-file' if foreign_file else not target.exists()


def test_failed_old_generation_capacity_is_reusable_but_retired_ids_cannot_dispatch(tmp_path, receipts, monkeypatch):
    monkeypatch.setattr(receipts, 'MAX_ATTEMPTS', 2)
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    tokens = [TOKEN, 'asr-' + GEN + '-' + 'd' * 32]
    for token in tokens:
        assert store.admit(token, binding(receipts))
        assert store.unsettled(token, NAMESPACE, before_dispatch=True)
        store.release_input(token, NAMESPACE)
    with pytest.raises(receipts.ReceiptError, match='receipt_capacity'):
        store.admit('asr-' + GEN + '-' + 'f' * 32, binding(receipts))
    restarted = receipts.TranscriptionReceiptStore(tmp_path, 'e' * 32)
    assert restarted.admit('asr-' + 'e' * 32 + '-' + 'f' * 32, binding(receipts))
    for token in tokens:
        with pytest.raises(receipts.ReceiptError, match='origin_unavailable'):
            restarted.admit(token, binding(receipts))
