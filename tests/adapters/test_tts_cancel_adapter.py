from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.adapters.tts import TtsCancellationAdapter, TtsCancellationError, TtsCancellationResult


class Response:
    def __init__(self, payload=None, status_code=200, json_error=None):
        self.payload = payload
        self.status_code = status_code
        self.json_error = json_error

    def json(self):
        if self.json_error:
            raise self.json_error
        return self.payload


class Transport:
    def __init__(self, response=None, error=None):
        self.response = response or Response({"cancelled": True})
        self.error = error
        self.calls = []

    def post(self, url, json, **kwargs):
        self.calls.append((url, json))
        if self.error:
            raise self.error
        return self.response


def test_cancel_success_has_exact_route_and_body_with_and_without_job_id():
    for job_id, body in ((None, {}), ("job-7", {"job_id": "job-7"})):
        transport = Transport(Response({"cancelled": True, "job_id": job_id}))
        outcome = TtsCancellationAdapter("http://tts/", transport).cancel("voice-one", job_id)
        assert isinstance(outcome, TtsCancellationResult)
        assert outcome.model == "voice-one"
        assert outcome.job_id == job_id
        assert transport.calls == [("http://tts/api/tts/voice-one/cancel", body)]


@pytest.mark.parametrize("model", [None, 7, "", "/voice", "voice/one", "voice\\one", "voice?x", "voice#x", "voice%x"])
def test_invalid_or_route_unsafe_model_is_rejected_without_transport(model):
    transport = Transport()
    outcome = TtsCancellationAdapter("http://tts", transport).cancel(model)
    assert isinstance(outcome, TtsCancellationError)
    assert outcome.code == "invalid_input"
    assert transport.calls == []


@pytest.mark.parametrize("job_id", ["", 0, False, object()])
def test_invalid_job_id_is_rejected_without_transport(job_id):
    transport = Transport()
    outcome = TtsCancellationAdapter("http://tts", transport).cancel("voice", job_id)
    assert outcome.code == "invalid_input"
    assert transport.calls == []


def test_transport_exception_is_typed():
    transport = Transport(error=OSError("offline"))
    outcome = TtsCancellationAdapter("http://tts", transport).cancel("voice")
    assert (outcome.code, outcome.route) == ("transport_failure", "/api/tts/voice/cancel")


@pytest.mark.parametrize("status", [True, "200", None])
def test_invalid_status_is_typed(status):
    response = Response({}, status_code=status)
    outcome = TtsCancellationAdapter("http://tts", Transport(response)).cancel("voice")
    assert outcome.code == "http_error"
    assert outcome.status_code is None


def test_non_success_status_is_typed_and_preserves_status():
    outcome = TtsCancellationAdapter("http://tts", Transport(Response({}, 503))).cancel("voice")
    assert (outcome.code, outcome.status_code) == ("http_error", 503)


@pytest.mark.parametrize("response", [Response(json_error=ValueError("bad json")), Response([])])
def test_invalid_json_or_payload_shape_is_typed(response):
    outcome = TtsCancellationAdapter("http://tts", Transport(response)).cancel("voice")
    assert outcome.code == "malformed_response"


def test_response_without_usable_status_is_typed():
    class NoStatus:
        def json(self):
            return {}

    outcome = TtsCancellationAdapter("http://tts", Transport(NoStatus())).cancel("voice")
    assert outcome.code == "malformed_response"
