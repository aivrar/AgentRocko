"""Completed history must not make a currently damaged transcript a success."""
import pytest

from .test_tts_application_services import _context
from .test_tts_transcription_recovery import recover, setup as setup
from .test_tts_transcription_receipts import receipts as receipts
from agent_rocko.application_services import _clone_json


@pytest.mark.parametrize('missing', [False, True])
def test_damage_at_original_ack_is_also_refused_on_exact_replay(setup, monkeypatch, missing):
    registry, artifacts, operations, private, payload, state = setup
    state.lose_response = False
    from agent_rocko.tts_transcription_operations import TranscriptionOperations
    original_ack = TranscriptionOperations._acknowledge

    def damage_before_ack(self, context, lifetime, attempt, result):
        _, path = artifacts.resolve_verified_path(result['transcript_artifact']['artifact_id'])
        if missing:
            path.unlink()
        else:
            path.write_bytes(b'x' * path.stat().st_size)
        return original_ack(self, context, lifetime, attempt, result)

    monkeypatch.setattr(TranscriptionOperations, '_acknowledge', damage_before_ack)
    first = registry.invoke('tts.transcribe', _context(), payload)
    assert not first.ok and first.error_code == 'tts.transcription_identity_conflict'
    completed = operations.load('tts:original-asr')
    assert completed.document['state'] == 'completed'
    attempt = completed.document['private_transcription_attempt']
    calls = list(state.calls)
    replay = registry.invoke('tts.transcribe', _context(), payload)
    assert not replay.ok and replay.error_code == first.error_code
    assert operations.load('tts:original-asr') == completed
    assert state.calls == calls and state.posts == 1
    assert private.observe(attempt['submission_id'], attempt['binding']['authority_namespace'])['result_retained']


@pytest.mark.parametrize('recovery_command', [False, True])
def test_correlated_completed_replay_requires_the_transcript_pointer(setup, recovery_command):
    registry, artifacts, operations, private, payload, state = setup
    state.acknowledgment_fails = True
    state.lose_response = recovery_command
    first = registry.invoke('tts.transcribe', _context(), payload)
    if recovery_command:
        assert not first.ok
        first = recover(registry)
    assert first.ok
    original = operations.load('tts:original-asr')
    completed = operations.load('tts:recover-1') if recovery_command else original
    document = _clone_json(completed.document)
    del document['result']['transcript_artifact']
    changed = operations.save(completed.document_id, document,
        expected_revision=completed.revision, command_id='fixture-remove-transcript-pointer')
    calls = list(state.calls)
    replay = recover(registry) if recovery_command else registry.invoke('tts.transcribe', _context(), payload)
    assert not replay.ok and replay.error_code == 'tts.transcription_identity_conflict'
    assert operations.load(completed.document_id) == changed
    if recovery_command:
        assert operations.load('tts:original-asr') == original
    assert state.calls == calls and state.posts == 1
    attempt = original.document['private_transcription_attempt']
    assert private.observe(attempt['submission_id'], attempt['binding']['authority_namespace'])['result_retained']


def test_exact_original_replay_cannot_skip_verification_when_receipt_metadata_is_missing(setup):
    registry, artifacts, operations, private, payload, state = setup
    state.lose_response = False
    state.acknowledgment_fails = True
    first = registry.invoke('tts.transcribe', _context(), payload)
    assert first.ok
    original = operations.load('tts:original-asr')
    document = _clone_json(original.document)
    del document['result']['retained_result']
    changed = operations.save(original.document_id, document,
        expected_revision=original.revision, command_id='fixture-remove-receipt-metadata')
    calls = list(state.calls)
    replay = registry.invoke('tts.transcribe', _context(), payload)
    assert not replay.ok and replay.error_code == 'tts.transcription_identity_conflict'
    assert operations.load('tts:original-asr') == changed
    assert state.calls == calls and state.posts == 1
    attempt = changed.document['private_transcription_attempt']
    assert private.observe(attempt['submission_id'], attempt['binding']['authority_namespace'])['result_retained']


@pytest.mark.parametrize('missing', [False, True])
def test_completed_recovery_exact_replay_refuses_subsequent_damage(setup, missing):
    registry, artifacts, operations, private, payload, state = setup
    state.acknowledgment_fails = True
    assert not registry.invoke('tts.transcribe', _context(), payload).ok
    first = recover(registry)
    assert first.ok
    original = operations.load('tts:original-asr')
    command = operations.load('tts:recover-1')
    _, path = artifacts.resolve_verified_path(first.result['transcript_artifact']['artifact_id'])
    if missing:
        path.unlink()
    else:
        path.write_bytes(b'x' * path.stat().st_size)
    calls = list(state.calls)
    replay = recover(registry)
    assert not replay.ok and replay.error_code == 'tts.transcription_identity_conflict'
    assert operations.load('tts:original-asr') == original
    assert operations.load('tts:recover-1') == command
    assert state.calls == calls and state.posts == 1
    attempt = original.document['private_transcription_attempt']
    assert private.observe(attempt['submission_id'], attempt['binding']['authority_namespace'])['result_retained']


@pytest.mark.parametrize('field', ['status', 'private_state'])
@pytest.mark.parametrize('invalid', [[], {}])
def test_malformed_saved_no_transcript_recovery_is_a_conflict_without_private_calls(setup, field, invalid):
    from agent_rocko.tts_private_api import TtsPrivateApiError
    registry, artifacts, operations, private, payload, state = setup
    state.fail_before_dispatch = True

    def refusal():
        raise TtsPrivateApiError('audio validation refused before dispatch', status=422)

    state.before_upload_return = refusal
    assert not registry.invoke('tts.transcribe', _context(), payload).ok
    assert recover(registry).ok
    command = operations.load('tts:recover-1')
    document = _clone_json(command.document)
    document['result']['recovery'][field] = invalid
    changed = operations.save(command.document_id, document,
        expected_revision=command.revision, command_id='fixture-malformed-no-transcript')
    calls = list(state.calls)
    replay = recover(registry)
    assert not replay.ok and replay.error_code == 'tts.transcription_identity_conflict'
    assert operations.load(command.document_id) == changed
    assert state.calls == calls and state.posts == 1
