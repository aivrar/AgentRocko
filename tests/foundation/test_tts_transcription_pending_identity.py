"""Changing IDs/deadlines cannot duplicate new unresolved uploaded ASR work."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import threading
import time

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.tts_application_services import TtsApplicationOperationAuthority, _canonical_hash
from .test_tts_application_services import _Runtime, _context, _registry
from .test_tts_transcription_lifetime import Clock, Stop, Transport, submit


@pytest.fixture
def clock(monkeypatch):
    value = Clock()
    monkeypatch.setattr(time, 'monotonic_ns', lambda: value.monotonic)
    monkeypatch.setattr(time, 'time_ns', lambda: value.unix)
    return value


@pytest.mark.parametrize('restart', [False, True])
def test_renamed_retry_is_refused_before_post_even_after_restart(tmp_path, monkeypatch, clock, restart):
    transport = Transport(clock, {'response': 9})
    first, registry, _, store, _, payload = submit(tmp_path, monkeypatch, clock, transport,
        context=replace(_context(), deadline_monotonic_ns=clock.monotonic + 8 * 10**9))
    assert not first.ok and store.load('tts:cold-transcript').document['state'] == 'indeterminate'
    if restart:
        registry, _, store = _registry(tmp_path, _Runtime(18190))
    second = registry.invoke('tts.transcribe', _context(),
        {**payload, 'operation_id': 'renamed', 'idempotency_key': 'renamed'})
    assert second.error_code == 'tts.transcription_pending'
    assert 'Original transcription request ID: cold-transcript.' in second.error_message
    assert transport.transmissions == 1
    with pytest.raises(KeyError):
        store.load('tts:renamed')


def test_effective_default_settings_share_one_pending_identity(tmp_path, monkeypatch, clock):
    transport = Transport(clock, {'response': 9})
    monkeypatch.setattr('agent_rocko.tts_private_api.http.client.HTTPConnection', transport.connection)
    registry, artifacts, store = _registry(tmp_path, _Runtime(18190))
    from .test_tts_application_services import _wav_bytes
    audio = artifacts.put_bytes(_wav_bytes(320), media_type='audio/wav', producer='fixture')
    payload = dict(action='transcribe', operation_id='first', idempotency_key='first', input_artifact_id=audio.artifact_id)
    result = registry.invoke('tts.transcribe', replace(_context(), deadline_monotonic_ns=clock.monotonic + 8*10**9), payload)
    assert not result.ok
    equivalent = {**payload, 'operation_id': 'defaults', 'idempotency_key': 'defaults',
                  'whisper_size': 'base', 'word_timestamps': False, 'task': 'transcribe'}
    assert registry.invoke('tts.transcribe', _context(), equivalent).error_code == 'tts.transcription_pending'
    assert transport.transmissions == 1
    metadata = store.load('tts:first').document['transcription_identity']
    assert metadata['input_artifact_id'] == audio.artifact_id
    assert metadata['settings'] == dict(size='base', word_timestamps=False, language='', task='transcribe')


def test_completed_work_allows_new_authorized_check_and_exact_replay_posts_nothing(tmp_path, monkeypatch, clock):
    transport = Transport(clock)
    first, registry, _, _, _, payload = submit(tmp_path, monkeypatch, clock, transport)
    assert first.ok
    assert registry.invoke('tts.transcribe', _context(), payload).result == first.result
    assert transport.transmissions == 1
    second = registry.invoke('tts.transcribe', _context(), {**payload, 'operation_id': 'new-check', 'idempotency_key': 'new-check'})
    assert second.ok and transport.transmissions == 2
    assert second.result['transcript_artifact']['operation_id'] == 'new-check'


def test_known_pre_submission_rejection_does_not_block_later_work(tmp_path, monkeypatch, clock):
    transport = Transport(clock)
    stop = Stop()
    stop.stopped = True
    first, registry, _, store, _, payload = submit(tmp_path, monkeypatch, clock, transport,
        context=replace(_context(), cancel_signal=stop))
    assert not first.ok
    with pytest.raises(KeyError):
        store.load('tts:cold-transcript')  # The registry rejected cancellation before any reservation.
    assert transport.transmissions == 0
    assert registry.invoke('tts.transcribe', _context(), {**payload, 'operation_id': 'later', 'idempotency_key': 'later'}).ok
    assert transport.transmissions == 1


@pytest.mark.parametrize('changed', ['owner', 'settings'])
def test_unrelated_owner_or_effective_settings_are_not_deduplicated(tmp_path, monkeypatch, clock, changed):
    transport = Transport(clock, {'response': 9})
    first, registry, _, _, _, payload = submit(tmp_path, monkeypatch, clock, transport,
        context=replace(_context(), deadline_monotonic_ns=clock.monotonic + 8*10**9))
    assert not first.ok
    next_payload = {**payload, 'operation_id': 'different', 'idempotency_key': 'different'}
    context = _context()
    if changed == 'owner':
        context = replace(context, principal=replace(context.principal, principal_id='another-owner'))
    else:
        next_payload['language'] = 'fr'
    assert registry.invoke('tts.transcribe', context, next_payload).ok
    assert transport.transmissions == 2


def test_different_authorities_admit_only_one_same_work_reservation(tmp_path):
    _, _, store = _registry(tmp_path, _Runtime(18190))
    authorities = [TtsApplicationOperationAuthority(store), TtsApplicationOperationAuthority(store)]
    gate = threading.Barrier(2)
    identity = dict(schema_version=1, input_artifact_id='sha256:'+'a'*64, input_sha256='a'*64,
                    size_bytes=100, media_type='audio/wav', settings={})
    identity['semantic_sha256'] = _canonical_hash(identity)

    def reserve(index):
        gate.wait(5)
        try:
            _, fresh = authorities[index].reserve(operation_id='asr-'+str(index), owner_id='owner',
                idempotency_key='asr-'+str(index), capability_id='tts.transcribe', action='transcribe',
                request={'index': index}, model='whisper', transcription_identity=identity)
            return 'fresh' if fresh else 'replay'
        except ApplicationServiceError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(reserve, range(2)))
    assert sorted(results) == ['fresh', 'tts.transcription_pending']
    assert len(store.enumerate_current(document_schema='creator.tts.operation')) == 1


def test_known_rejected_reservation_releases_fence_and_legacy_identity_is_not_rewritten(tmp_path):
    _, _, store = _registry(tmp_path, _Runtime(18190))
    authority = TtsApplicationOperationAuthority(store)
    identity = dict(schema_version=1, input_artifact_id='sha256:'+'a'*64, input_sha256='a'*64,
                    size_bytes=100, media_type='audio/wav', settings={})
    identity['semantic_sha256'] = _canonical_hash(identity)

    def reserve(ident, metadata):
        return authority.reserve(operation_id=ident, owner_id='owner', idempotency_key=ident,
            capability_id='tts.transcribe', action='transcribe', request={'id': ident},
            model='whisper', transcription_identity=metadata)

    first, _ = reserve('first', identity)
    authority.transition(first, 'rejected', failure_code='tts.cancelled_before_effect')
    assert reserve('second', identity)[1]
    legacy, _ = reserve('legacy', None)
    legacy = authority.transition(legacy, 'indeterminate', failure_code='tts.private_outcome_unknown')
    replay, fresh = reserve('legacy', identity)
    assert not fresh and replay == legacy and 'transcription_identity' not in replay.document


def test_forgetting_a_new_uncertain_operation_does_not_allow_duplicate_work(tmp_path):
    _, _, store = _registry(tmp_path, _Runtime(18190))
    authority = TtsApplicationOperationAuthority(store)
    identity = dict(schema_version=1, input_artifact_id='sha256:'+'a'*64, input_sha256='a'*64,
                    size_bytes=100, media_type='audio/wav', settings={})
    identity['semantic_sha256'] = _canonical_hash(identity)
    first, _ = authority.reserve(operation_id='first', owner_id='owner', idempotency_key='first',
        capability_id='tts.transcribe', action='transcribe', request={'id': 'first'},
        model='whisper', transcription_identity=identity)
    first = authority.transition(first, 'indeterminate', failure_code='tts.private_outcome_unknown')
    store.delete(first.document_id, expected_revision=first.revision,
                 command_id='forget-first', confirmation=f'delete:{first.document_id}:{first.revision}')
    with pytest.raises(ApplicationServiceError, match='unresolved attempt'):
        authority.reserve(operation_id='renamed', owner_id='owner', idempotency_key='renamed',
            capability_id='tts.transcribe', action='transcribe', request={'id': 'renamed'},
            model='whisper', transcription_identity=identity)
    assert store.load(first.document_id, include_deleted=True).document['state'] == 'indeterminate'


@pytest.mark.parametrize("collision", ["durable", "directory"])
def test_registration_collision_rejects_without_inference_and_unique_id_remains_usable(
    tmp_path, monkeypatch, clock, collision
):
    from agent_rocko.application_services import (
        ApplicationServiceRegistry,
        declare_application_service_catalog,
        load_application_service_catalog,
    )
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.product_artifacts import ProductArtifactStore
    from agent_rocko.tts_application_services import build_tts_application_service_bindings
    from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory
    from agent_rocko.product_operation_identity import ProductOperationIdentityRegistry
    from .test_product_operation_identity import _ProjectionSource
    from .test_tts_application_services import _wav_bytes

    identities = ProductOperationIdentityRegistry(tmp_path / "identities.sqlite3")
    directory = ProductOperationProjectionDirectory(identity_registry=identities)
    foreign = _ProjectionSource("collision", "foreign.operation", "foreign:collision")
    if collision == "durable":
        identities.claim(foreign.operation_id, source_authority=foreign.source_authority,
                         source_locator=foreign.source_locator)
    else:
        directory.register(foreign)
    store = DurableJobDocumentStore(tmp_path / "tts.sqlite3")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_tts_application_service_bindings(
        _Runtime(18190), artifacts, store, operation_directory=directory
    ):
        registry.bind(binding.capability_id, binding.handler, binding.status_provider,
                      binding.stream_handler)
    registry.freeze()
    transport = Transport(clock)
    monkeypatch.setattr('agent_rocko.tts_private_api.http.client.HTTPConnection', transport.connection)
    audio = artifacts.put_bytes(_wav_bytes(320), media_type='audio/wav', producer='fixture')
    payload = dict(action='transcribe', operation_id='collision', idempotency_key='collision',
                   input_artifact_id=audio.artifact_id)
    first = registry.invoke('tts.transcribe', _context(), payload)
    assert not first.ok
    expected = ('tts.operation_identity_conflict' if collision == 'durable'
                else 'tts.operation_registration_failed')
    assert first.error_code == expected
    assert transport.transmissions == 0
    rejected = store.load('tts:collision', include_deleted=True)
    assert rejected.deleted and rejected.document['state'] == 'rejected'
    assert rejected.document['failure_code'] == expected
    assert [entry.action for entry in store.history(rejected.document_id)] == ['create', 'save', 'delete']
    assert registry.invoke('tts.transcribe', _context(), payload).error_code == 'tts.operation_identity_conflict'
    assert transport.transmissions == 0
    # The global collision stays owned by its original source.
    assert identities.require('collision').source_authority == 'foreign.operation'
    later = registry.invoke('tts.transcribe', _context(),
        {**payload, 'operation_id': 'unique', 'idempotency_key': 'unique'})
    assert later.ok and transport.transmissions == 1
    assert later.result['transcript_artifact']['operation_id'] == 'unique'
