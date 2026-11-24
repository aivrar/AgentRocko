"""A definitive no-dispatch refusal stays terminal during later recovery."""
from agent_rocko.tts_private_api import TtsPrivateApiError
from .test_tts_application_services import _context
from .test_tts_transcription_recovery import setup as setup, recover
from .test_tts_transcription_receipts import receipts as receipts


def test_definitively_rejected_original_recovers_known_no_dispatch_without_rewriting_reason(setup):
    registry, artifacts, operations, private, payload, state = setup
    state.fail_before_dispatch = True

    def definitive_refusal():
        raise TtsPrivateApiError("audio validation refused before dispatch", status=422)

    state.before_upload_return = definitive_refusal
    assert not registry.invoke("tts.transcribe", _context(), payload).ok
    original = operations.load("tts:original-asr")
    assert original.document["state"] == "rejected"
    assert original.document["failure_code"] == "tts.private_rejected"
    first = recover(registry, "first-known-rejection")
    assert first.ok, first.error_message
    assert first.result["recovery"]["status"] == "known_rejected"
    assert operations.load("tts:original-asr") == original
    second = recover(registry, "second-known-rejection")
    assert second.ok and second.result == first.result
    calls = list(state.calls)
    assert recover(registry, "second-known-rejection").result == second.result
    assert calls == state.calls and state.posts == 1
