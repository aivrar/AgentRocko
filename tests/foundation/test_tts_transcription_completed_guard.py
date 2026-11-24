"""A damaged completed artifact must never discard its retained ASR backup."""
from dataclasses import replace
import json

import pytest

from agent_rocko.application_services import _clone_json
from .test_tts_transcription_recovery import setup as setup, recover
from .test_tts_application_services import _context
from .test_tts_transcription_receipts import receipts as receipts


@pytest.mark.parametrize('damage', ['missing', 'corrupt', 'producer', 'lineage', 'wrapper', 'raw_result'])
def test_new_recovery_command_refuses_damaged_completed_artifact_before_ack(setup, monkeypatch, damage):
    registry, artifacts, operations, private, payload, state = setup
    state.acknowledgment_fails = True
    assert not registry.invoke('tts.transcribe', _context(), payload).ok
    first = recover(registry)
    assert first.ok
    before = operations.load('tts:original-asr')
    attempt = before.document['private_transcription_attempt']
    artifact_id = first.result['transcript_artifact']['artifact_id']
    manifest, path = artifacts.resolve_verified_path(artifact_id)
    if damage == 'missing':
        path.unlink()
    elif damage == 'corrupt':
        path.write_bytes(b'x' * manifest.size_bytes)
    elif damage in ('producer', 'lineage'):
        original_verify = artifacts.verify

        def altered_manifest(identity, **kwargs):
            value = original_verify(identity, **kwargs)
            if identity == artifact_id:
                return replace(value, **({'producer': 'wrong-producer'} if damage == 'producer' else {'parent_artifact_ids': ()}))
            return value

        monkeypatch.setattr(artifacts, 'verify', altered_manifest)
    else:
        raw = json.loads(path.read_bytes())
        if damage == 'wrapper':
            raw['_agent_rocko_operation_id'] = 'another-operation'
        else:
            raw['text'] = 'This is a changed result.'
        replacement = artifacts.put_bytes(json.dumps(raw, sort_keys=True, ensure_ascii=False,
            separators=(',', ':')).encode(), media_type=manifest.media_type, producer=manifest.producer,
            operation_id=manifest.operation_id, job_id=manifest.job_id,
            parent_artifact_ids=manifest.parent_artifact_ids, provenance=dict(manifest.provenance), metadata=dict(manifest.metadata))
        document = _clone_json(before.document)
        public = replacement.as_dict()
        public.pop('relative_path', None)
        document['result']['transcript_artifact'] = public
        before = operations.save(before.document_id, document, expected_revision=before.revision, command_id='isolated-damaged-pointer')
    state.acknowledgment_fails = False
    state.calls.clear()
    result = recover(registry, 'fresh-recovery-command')
    assert not result.ok
    assert operations.load('tts:original-asr') == before
    assert private.observe(attempt['submission_id'], attempt['binding']['authority_namespace'])['result_retained']
    assert not any(method == 'POST' for method, _ in state.calls) and state.posts == 1


def test_new_recovery_command_verifies_intact_completed_artifact_and_can_ack(setup):
    registry, artifacts, operations, private, payload, state = setup
    state.acknowledgment_fails = True
    assert not registry.invoke('tts.transcribe', _context(), payload).ok
    first = recover(registry)
    before = operations.load('tts:original-asr')
    attempt = before.document['private_transcription_attempt']
    state.acknowledgment_fails = False
    result = recover(registry, 'fresh-recovery-command')
    assert result.ok and result.result == first.result
    assert not private.observe(attempt['submission_id'], attempt['binding']['authority_namespace'])['result_retained']
    assert operations.load('tts:original-asr') == before and state.posts == 1
