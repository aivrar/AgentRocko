from __future__ import annotations

import itertools
import json
from urllib.parse import urlencode

import pytest
from jsonschema import Draft202012Validator

from agent_rocko import log_application_services as log_services
from agent_rocko.api_contracts import _OPENAPI_QUERY_PARAMETER_SCHEMAS
from agent_rocko.application_service_http import ApplicationServiceHttpAdapter
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressBindPolicy

from .test_application_service_http import _request


_CANARY = b'h14-partial-private-canary'


def _emit(log):
    return log.emit(
        level="ERROR",
        event_type="native_cli.exit_error",
        component="harness.native-cli",
        message="FixedQA",
        correlation={"request_id": "qa-one"},
        details={"returncode": 17},
        durable=True,
    )


def _append(log, data):
    with log.path.open("ab") as output:
        output.write(data)


@pytest.fixture
def log_http(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    issued = authority.issue_credential(
        "client.one", "operator-one", ("logs:read",),
    )
    sequence = itertools.count(1)

    def send(parameters=()):
        registry = build_application_service_registry((
            log_services.build_log_application_service_binding(log),
        ))
        adapter = ApplicationServiceHttpAdapter(
            registry, authority, RemoteIngressBindPolicy(),
        )
        return adapter.handle(_request(
            issued.bearer_token,
            path="/api/v1/logs",
            query=urlencode(parameters),
            request_id=f"h14-partial-{next(sequence)}",
        ))

    return log, send


def test_partial_read_is_explicit_and_does_not_change_bytes(log_http):
    log, send = log_http
    receipt = _emit(log)
    _append(log, b'{"broken":' + _CANARY + b'\n' + b'\xff' + _CANARY + b'\n')
    original = log.path.read_bytes()
    for parameters in ({}, {"allow_partial": "false"}):
        response = send(parameters)
        assert response.status == 500
        assert _CANARY.decode() not in json.dumps(json.loads(response.body))
        assert log.path.read_bytes() == original

    response = send({
        "allow_partial": "true",
        "correlation": json.dumps({"request_id": "qa-one"}),
    })
    assert response.status == 200
    body = json.loads(response.body)
    result = body["result"]
    assert result["state"] == "partial"
    assert result["skipped_records"] == 2
    assert result["record_count"] == 1
    assert [record["event_id"] for record in result["records"]] == [receipt["event_id"]]
    assert _CANARY.decode() not in json.dumps(body)
    assert log.path.read_bytes() == original


def test_empty_log_and_strict_result_shape(log_http):
    _, send = log_http
    response = send({"allow_partial": "true"})
    assert response.status == 200
    result = json.loads(response.body)["result"]
    assert result["records"] == []
    assert result["state"] == "available"
    assert result["skipped_records"] == 0
    expected_keys = {
        "schema_version", "records", "record_count", "requested_limit",
        "omitted_for_size", "has_more", "redaction",
        "searched",  # Source340a: every answer says what was searched.
    }
    strict_results = []
    for parameters in ({}, {"allow_partial": "false"}):
        response = send(parameters)
        assert response.status == 200
        strict = json.loads(response.body)["result"]
        assert set(strict) == expected_keys
        strict_results.append(strict)
    assert strict_results[0] == strict_results[1]


@pytest.mark.parametrize("values", [
    ["true", "true"],
    ["1"],
    ["True"],
    [""],
])
def test_invalid_boolean_query_does_not_read_log(log_http, monkeypatch, values):
    log, send = log_http
    calls = []
    original_tail = log.tail

    def observed_tail(**kwargs):
        calls.append(kwargs)
        return original_tail(**kwargs)

    monkeypatch.setattr(log, "tail", observed_tail)
    response = send([("allow_partial", value) for value in values])
    assert response.status == 400
    assert calls == []


@pytest.mark.parametrize("kind", ["array", "oversized"])
def test_partial_does_not_skip_structural_or_size_failures(log_http, kind):
    log, send = log_http
    _emit(log)
    invalid = b'[]\n' if kind == "array" else b'x' * (log.max_record_bytes + 1) + b'\n'
    _append(log, invalid)
    original = log.path.read_bytes()
    response = send({"allow_partial": "true"})
    assert response.status == 500
    assert log.path.read_bytes() == original


def test_stream_final_metadata_uses_real_http_context(log_http, monkeypatch):
    log, send = log_http
    _emit(log)
    _append(log, _CANARY + b'\n')
    original = log.path.read_bytes()
    captured = []
    constructor = log_services.ApplicationServiceBinding

    def capture_binding(capability_id, read, status, stream):
        def observed_read(context, payload):
            events = []

            def emit(event):
                events.append(event)
                return True

            final = stream(context, payload, emit)
            captured.append((final, events))
            return read(context, payload)

        return constructor(capability_id, observed_read, status, stream)

    monkeypatch.setattr(log_services, "ApplicationServiceBinding", capture_binding)
    response = send({"allow_partial": "true"})
    assert response.status == 200
    final, events = captured[0]
    assert final["state"] == "partial"
    assert final["skipped_records"] == 1
    assert final["delivered_records"] == final["selected_records"] == len(events) == 1
    assert _CANARY.decode() not in json.dumps(final)
    assert log.path.read_bytes() == original


def test_service_rejects_nonboolean_payloads(log_http, monkeypatch):
    log, send = log_http
    constructor = log_services.ApplicationServiceBinding
    checked = []

    def capture_binding(capability_id, read, status, stream):
        def observed_read(context, payload):
            for value in (None, 0, 1, "true", "false", [], {}):
                with pytest.raises(log_services.ApplicationServiceError) as caught:
                    read(context, {"allow_partial": value})
                assert str(caught.value) == "allow_partial must be a boolean"
                checked.append(value)
            return read(context, payload)

        return constructor(capability_id, observed_read, status, stream)

    monkeypatch.setattr(log_services, "ApplicationServiceBinding", capture_binding)
    response = send()
    assert response.status == 200
    assert len(checked) == 7


def test_openapi_partial_query_declaration():
    schema = dict(_OPENAPI_QUERY_PARAMETER_SCHEMAS[("logs.read", "allow_partial")])
    assert schema["type"] == "boolean"
    assert schema["default"] is False
    description = schema["description"]
    for phrase in ("Optional", "malformed-JSON-only", "strict", "skipped_records", "partial", "available", "stream final"):
        assert phrase in description
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    assert validator.is_valid(True)
    assert validator.is_valid(False)
    assert not validator.is_valid("true")
    assert not validator.is_valid(1)
