"""Saved public ASR text must match the verified, sanitized transcript blob."""
import pytest

from agent_rocko.application_services import _clone_json
from .test_tts_application_services import _context
from .test_tts_transcription_recovery import recover, setup as setup
from .test_tts_transcription_receipts import receipts as receipts


@pytest.mark.parametrize('recovery_command', [False, True])
@pytest.mark.parametrize('damage', [
    'words', 'timestamps', 'missing', 'redactions', 'missing_redactions', 'boolean_redactions',
])
def test_saved_public_projection_damage_is_refused_locally(setup, recovery_command, damage):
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
    result = document['result']
    if damage == 'words':
        result['transcription']['text'] = 'Different words.'
    elif damage == 'timestamps':
        # True must not compare equal to the verified numeric 1.0 timestamp.
        result['transcription']['words'][0]['start'] = True
    elif damage == 'missing':
        del result['transcription']
    elif damage == 'redactions':
        result['private_fields_redacted'] += 1
    elif damage == 'missing_redactions':
        del result['private_fields_redacted']
    else:
        result['private_fields_redacted'] = False
    changed = operations.save(completed.document_id, document,
        expected_revision=completed.revision, command_id='fixture-damaged-public-projection')
    attempt = original.document['private_transcription_attempt']
    namespace = attempt['binding']['authority_namespace']
    private_before = private.observe(attempt['submission_id'], namespace, include_result=True)
    calls = list(state.calls)
    history = operations.history(completed.document_id)
    blob = artifacts.verify(first.result['transcript_artifact']['artifact_id'])
    replay = recover(registry) if recovery_command else registry.invoke('tts.transcribe', _context(), payload)
    assert not replay.ok and replay.status == 409
    assert replay.error_code == 'tts.transcription_identity_conflict'
    assert operations.load(completed.document_id) == changed
    assert operations.history(completed.document_id) == history
    if recovery_command:
        assert operations.load('tts:original-asr') == original
    assert state.calls == calls and state.posts == 1
    assert private.observe(attempt['submission_id'], namespace, include_result=True) == private_before
    assert artifacts.verify(blob.artifact_id) == blob


@pytest.mark.parametrize('recovery_command', [False, True])
def test_legitimately_redacted_public_projection_replays_without_private_calls(setup, recovery_command, monkeypatch):
    registry, artifacts, operations, private, payload, state = setup
    complete = private.complete

    def complete_with_private_fields(submission_id, namespace, worker_identity, raw):
        return complete(submission_id, namespace, worker_identity, {
            **raw, 'source_path': '/private/fixture.wav',
            'diagnostic': {'worker_token': 'fixture-private-token'},
        })

    monkeypatch.setattr(private, 'complete', complete_with_private_fields)
    state.lose_response = recovery_command
    state.acknowledgment_fails = True
    first = registry.invoke('tts.transcribe', _context(), payload)
    if recovery_command:
        assert not first.ok
        first = recover(registry)
    assert first.ok
    assert first.result['private_fields_redacted'] == 2
    assert _clone_json(first.result['transcription']) == {
        'text': 'Luciferin makes light.',
        'words': [{'word': 'light', 'start': 1.0, 'end': 2.0}], 'diagnostic': {},
    }
    calls = list(state.calls)
    replay = recover(registry) if recovery_command else registry.invoke('tts.transcribe', _context(), payload)
    assert replay.ok and replay.result == first.result
    assert state.calls == calls and state.posts == 1
