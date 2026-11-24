import io
import json
import time
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.endpoint_configuration_service import (
    EFFECT_ACTIONS, READ_ACTIONS, EndpointConfigurationManager, handle_endpoint_configuration,
)
from agent_rocko.endpoint_model_discovery import MAX_RESPONSE_BYTES
from agent_rocko.model_http_control import HTTPExecutionControl, HTTPExecutionStopped
from agent_rocko.provider_credentials import ProviderCredentialAuthority


SECRET = "synthetic-endpoint-key"


def context(**changes):
    return SimpleNamespace(principal=SimpleNamespace(principal_id="operator"),
        cancelled=lambda: False, deadline_expired=lambda: False, **changes)


def request(**changes):
    return {"action": "endpoints.models", "provider_id": "example", "endpoint": "https://example.test/v1",
        "credential_ref": None, "privacy": "remote_allowed", **changes}


def manager(tmp_path):
    return EndpointConfigurationManager(tmp_path, ProviderCredentialAuthority(tmp_path / "keys"), provider_limits={"example": 2})


class Response(io.BytesIO):
    def __init__(self, body, status=200, length=None):
        super().__init__(body)
        self.status, self.length = status, length

    def getheader(self, name):
        assert name == "Content-Length"
        return self.length


def transport(monkeypatch, payload=None, *, body=None, status=200, length=None, error=None, after_read=None):
    response = Response(body if body is not None else json.dumps(payload).encode(), status, length)
    original_read = response.read
    if after_read:
        def read(size):
            data = original_read(size)
            after_read()
            return data
        response.read = read
    seen = {"requests": [], "connections": [], "closed": False, "response": response}

    class Connection:
        def request(self, method, path, *, headers):
            seen["requests"].append((method, path, headers))
            if error:
                raise error

        def getresponse(self):
            return response

        def close(self):
            seen["closed"] = True

    def connect(control, host, port, *, secure, validate):
        seen["connections"].append((host, port, secure, validate, control.remaining()))
        return Connection()

    monkeypatch.setattr(HTTPExecutionControl, "connection", connect)
    return seen


def test_discovery_contacts_exact_endpoint_without_saving_or_inference(tmp_path, monkeypatch):
    m = manager(tmp_path)
    m.credentials.save("example", "one", SECRET, base_url="https://example.test/v1")
    before_routes, before_settings = m.store.snapshot(), m.harness_settings.snapshot()
    seen = transport(monkeypatch, {"data": [
        {"id": "model-a", "context_length": 32768, "description": "discard this"},
        {"id": "model-b"}, {"id": "model-c", "context_length": 8192, "context_window": 4096},
    ]})
    result = handle_endpoint_configuration(m, context(), request(endpoint="https://example.test/v1/", credential_ref="example:one"))
    assert seen["requests"] == [("GET", "/v1/models", {
        "Accept": "application/json", "User-Agent": "AgentRocko/1", "Authorization": f"Bearer {SECRET}"})]
    assert seen["connections"][0][:3] == ("example.test", None, True)
    assert result["models"] == [{"id": "model-a", "context_tokens": 32768},
        {"id": "model-b", "context_tokens": None}, {"id": "model-c", "context_tokens": None}]
    assert result["verification"] == "advertised_only"
    assert result["count"] == result["returned_count"] == 3 and not result["truncated"]
    assert SECRET not in json.dumps(result) and "discard this" not in json.dumps(result)
    assert m.store.snapshot() == before_routes and m.harness_settings.snapshot() == before_settings
    assert seen["closed"] and seen["response"].closed
    assert "endpoints.models" in EFFECT_ACTIONS and "endpoints.models" not in READ_ACTIONS


def test_local_discovery_does_not_send_key_and_validates_loopback_resolution(tmp_path, monkeypatch):
    seen = transport(monkeypatch, {"data": []})
    result = handle_endpoint_configuration(manager(tmp_path), context(), request(
        provider_id="lmstudio", endpoint="http://127.0.0.1:1234/v1", privacy="local_only"))
    assert result["count"] == 0 and not result["truncated"]
    assert "Authorization" not in seen["requests"][0][2]
    host, port, secure, validate, _ = seen["connections"][0]
    assert (host, port, secure) == ("127.0.0.1", 1234, False)
    validate([(0, 0, 0, "", ("127.0.0.1", 1234))])
    with pytest.raises(Exception, match="outside this machine"):
        validate([(0, 0, 0, "", ("203.0.113.1", 1234))])


@pytest.mark.parametrize("changes", [
    {"endpoint": "http://example.test/v1"},
    {"endpoint": "https://example.test/v1?key=secret"},
    {"endpoint": "https://user:pass@example.test/v1"},
    {"privacy": "local_only"}, {"credential_ref": "example:missing"},
    {"credential_ref": "different:one"},
    {"credential_ref": "example:one", "endpoint": "https://other.example/v1"},
    {"secret": "never-allowed"},
])
def test_invalid_or_mismatched_route_refused_before_network(tmp_path, monkeypatch, changes):
    m = manager(tmp_path)
    m.credentials.save("example", "one", SECRET, base_url="https://example.test/v1")
    seen = transport(monkeypatch, {"data": []})
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(m, context(), request(**changes))
    assert refused.value.code == "models.endpoints.invalid_request"
    assert not seen["requests"] and not seen["connections"]
    assert SECRET not in str(refused.value)


@pytest.mark.parametrize("status", [301, 302, 307, 308, 401, 403, 404, 503])
def test_redirects_and_http_failures_never_forward_keys_or_echo_response(tmp_path, monkeypatch, status):
    m = manager(tmp_path)
    m.credentials.save("example", "one", SECRET, base_url="https://example.test/v1")
    seen = transport(monkeypatch, body=SECRET.encode(), status=status)
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(m, context(), request(credential_ref="example:one"))
    assert refused.value.code == "models.endpoints.http_error"
    assert SECRET not in str(refused.value)
    assert len(seen["connections"]) == len(seen["requests"]) == 1
    assert seen["closed"] and seen["response"].closed


@pytest.mark.parametrize("body,length,code", [
    (b"", str(MAX_RESPONSE_BYTES + 1), "response_too_large"),
    (b"", "bad", "invalid_response"), (b"", "-1", "response_too_large"),
    (b"x" * (MAX_RESPONSE_BYTES + 1), None, "response_too_large"),
    (b'{"data":[],"data":[]}', None, "invalid_response"),
    (b'{"data":[{"id":"a"},{"id":"a"}]}', None, "invalid_response"),
    (b'{"data":[{"id":"\\ud800"}]}', None, "invalid_response"),
    (b'{"data":[{"id":"\\n"}]}', None, "invalid_response"),
    (b'{"models":[]}', None, "invalid_response"),
], ids=["declared-large", "bad-length", "negative-length", "body-large", "duplicate-key",
        "duplicate-model", "invalid-unicode", "control-character", "missing-data"])
def test_malformed_and_oversized_catalogs_are_bounded(tmp_path, monkeypatch, body, length, code):
    seen = transport(monkeypatch, body=body, length=length)
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(manager(tmp_path), context(), request())
    assert refused.value.code == "models.endpoints." + code
    assert seen["closed"] and seen["response"].closed


def test_large_advertised_catalog_reports_truncation_and_unknown_context(tmp_path, monkeypatch):
    rows = [{"id": str(i) + "a" * 490, "context_length": True} for i in range(200)]
    transport(monkeypatch, {"data": rows})
    result = handle_endpoint_configuration(manager(tmp_path), context(), request())
    assert result["count"] == 200 and 0 < result["returned_count"] <= 128 and result["truncated"]
    assert len(json.dumps(result, ensure_ascii=False).encode()) <= 64 * 1024
    assert all(item["context_tokens"] is None for item in result["models"])


def test_cancelled_discovery_does_not_connect(tmp_path, monkeypatch):
    seen = transport(monkeypatch, {"data": []})
    ctx = context()
    ctx.cancelled = lambda: True
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(manager(tmp_path), ctx, request())
    assert refused.value.code == "models.endpoints.cancelled" and not seen["connections"]


def test_cancellation_during_read_closes_owned_transport(tmp_path, monkeypatch):
    ctx = context()
    def cancel():
        ctx.cancelled = lambda: True
    seen = transport(monkeypatch, {"data": []}, after_read=cancel)
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(manager(tmp_path), ctx, request())
    assert refused.value.code == "models.endpoints.cancelled"
    assert seen["closed"] and seen["response"].closed


def test_application_deadline_caps_discovery_and_transport_failure_is_sanitized(tmp_path, monkeypatch):
    seen = transport(monkeypatch, error=OSError(SECRET))
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(manager(tmp_path), context(deadline_monotonic_ns=time.monotonic_ns() + 500_000_000), request())
    assert refused.value.code == "models.endpoints.transport_error" and SECRET not in str(refused.value)
    assert 0 < seen["connections"][0][4] <= 0.5 and seen["closed"]


def test_elapsed_http_deadline_is_not_retried(tmp_path, monkeypatch):
    seen = transport(monkeypatch, error=HTTPExecutionStopped("timeout"))
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(manager(tmp_path), context(), request())
    assert refused.value.code == "models.endpoints.timeout" and refused.value.status == 504
    assert len(seen["requests"]) == 1 and seen["closed"]


def test_endpoint_cannot_echo_secret_in_model_choices(tmp_path, monkeypatch):
    m = manager(tmp_path)
    m.credentials.save("example", "one", SECRET, base_url="https://example.test/v1")
    transport(monkeypatch, {"data": [{"id": SECRET}]})
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(m, context(), request(credential_ref="example:one"))
    assert refused.value.code == "models.endpoints.invalid_response" and SECRET not in str(refused.value)


def test_long_escaped_catalog_fits_mediated_result_envelope(tmp_path, monkeypatch):
    from agent_rocko.application_services import ApplicationServiceResult
    from agent_rocko.mediated_application_services import _bounded_tool_result
    from agent_rocko.mediated_tool_contracts import MAX_MEDIATED_TOOL_RESULT_BYTES, _canonical_json

    rows = [{"id": '"' * 490 + str(i)} for i in range(128)]
    rows[0]["id"] += "a" * 19
    transport(monkeypatch, {"data": rows})
    result = handle_endpoint_configuration(manager(tmp_path), context(), request())
    # This is the largest legal mediated invocation ID, plus its tool/ prefix.
    envelope = ApplicationServiceResult("tool/" + "a" * 192, "models.fleet", 200, result).as_dict()
    assert result["count"] == 128 and 0 < result["returned_count"] < 128 and result["truncated"]
    assert len(_canonical_json(envelope, name="tool result")) <= MAX_MEDIATED_TOOL_RESULT_BYTES
    assert _bounded_tool_result(envelope) == envelope
