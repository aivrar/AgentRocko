from __future__ import annotations

import itertools
import json
from urllib.parse import urlencode

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.api_contracts import _OPENAPI_QUERY_PARAMETER_SCHEMAS
from agent_rocko.application_service_http import (
    ApplicationServiceHttpAdapter,
    application_service_http_payload,
)
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressBindPolicy

from .test_application_service_http import _request


_CANARY = "h14-private-canary"


@pytest.fixture
def log_http(tmp_path, monkeypatch):
    log = OperationDebugLog(tmp_path / "logs")
    receipts = []
    for request_id, provider_id in (
        ("qa-one", "xai.grok-cli"),
        ("qa-two", "openai.codex-cli"),
    ):
        receipts.append(log.emit(
            level="ERROR",
            event_type="native_cli.exit_error",
            component="harness.native-cli",
            message="Fixed QA event",
            correlation={"request_id": request_id, "provider_id": provider_id},
            details={"returncode": 17},
            durable=True,
        ))

    calls = []
    original_tail = log.tail

    def observed_tail(*args, **kwargs):
        calls.append(kwargs)
        return original_tail(*args, **kwargs)

    monkeypatch.setattr(log, "tail", observed_tail)
    binding = build_log_application_service_binding(log)
    registry = build_application_service_registry((binding,))
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    authorized = authority.issue_credential(
        "client.one", "operator-one", ("logs:read",),
    )
    wrong_scope = authority.issue_credential(
        "client.two", "operator-two", ("capabilities:read",),
    )
    adapter = ApplicationServiceHttpAdapter(
        registry, authority, RemoteIngressBindPolicy(),
    )
    sequence = itertools.count(1)

    def send(query="", *, access="authorized"):
        token = (
            wrong_scope.bearer_token
            if access == "wrong_scope"
            else authorized.bearer_token
        )
        request = _request(
            token,
            path="/api/v1/logs",
            query=query,
            request_id=f"h14-http-{next(sequence)}",
        )
        if access == "anonymous":
            headers = dict(request.headers)
            headers.pop("authorization")
            request = _request(
                token,
                path="/api/v1/logs",
                query=query,
                request_id=f"h14-http-{next(sequence)}",
                headers=headers,
            )
        return adapter.handle(request)

    return send, receipts, calls


@pytest.mark.parametrize("index", [0, 1])
def test_authorized_exact_request_filter(log_http, index):
    send, receipts, calls = log_http
    expected = receipts[index]
    correlation = {"request_id": expected["correlation"]["request_id"]}
    response = send(urlencode({"correlation": json.dumps(correlation)}))
    assert response.status == 200
    result = json.loads(response.body)["result"]
    assert result["record_count"] == 1
    assert [record["event_id"] for record in result["records"]] == [expected["event_id"]]
    assert calls[-1]["correlation"] == correlation


def test_request_and_provider_filters_are_conjunctive(log_http):
    send, receipts, calls = log_http
    correlation = {"request_id": "qa-one", "provider_id": "xai.grok-cli"}
    response = send(urlencode({
        "correlation": json.dumps(correlation),
        "event_type": "native_cli.exit_error",
        "limit": "1000",
        "maximum_bytes": "12582912",
    }))
    assert response.status == 200
    records = json.loads(response.body)["result"]["records"]
    assert [record["event_id"] for record in records] == [receipts[0]["event_id"]]
    assert records[0]["correlation"] == correlation
    assert calls[-1]["correlation"] == correlation

    correlation["provider_id"] = "openai.codex-cli"
    response = send(urlencode({"correlation": json.dumps(correlation)}))
    assert response.status == 200
    assert json.loads(response.body)["result"]["records"] == []


def test_empty_object_and_absent_filter_are_allowed(log_http):
    send, receipts, calls = log_http
    for query in ("", urlencode({"correlation": "{}"})):
        response = send(query)
        assert response.status == 200
        records = json.loads(response.body)["result"]["records"]
        assert {record["event_id"] for record in records} == {
            record["event_id"] for record in receipts
        }
    assert len(calls) == 2


_INVALID_FILTERS = [
    "",
    " ",
    _CANARY,
    '{"request_id":"' + _CANARY + '"',
    json.dumps(_CANARY),
    json.dumps([_CANARY]),
    json.dumps({"request_id": [_CANARY]}),
    json.dumps({"request_id": {"value": _CANARY}}),
    json.dumps({"request_id": _CANARY, "other": 1}),
    json.dumps({"request_id": _CANARY, "other": True}),
    json.dumps({"request_id": _CANARY, "other": None}),
    json.dumps({"": _CANARY}),
    json.dumps({"request_id": "", "other": _CANARY}),
    '{"request_id":"' + _CANARY + '","request_id":"qa-one"}',
    '{"request_id":"' + _CANARY + '","other":NaN}',
    '{"request_id":"' + _CANARY + '","other":Infinity}',
    '{"request_id":"' + _CANARY + '","other":-Infinity}',
    '{"request_id":' + '[' * 1200 + json.dumps(_CANARY) + ']' * 1200 + '}',
    json.dumps({"request_id": _CANARY + "x" * 4096}),
    json.dumps({"request_id": _CANARY + "é" * 2050}, ensure_ascii=False),
]


@pytest.mark.parametrize("value", _INVALID_FILTERS, ids=[
    "empty", "whitespace", "invalid", "incomplete", "string", "array",
    "array-value", "nested", "number", "boolean", "null", "empty-key",
    "empty-value", "duplicate-key", "nan", "infinity", "negative-infinity",
    "deep", "oversized-ascii", "oversized-utf8",
])
def test_invalid_filters_fail_safely_without_log_access(log_http, value):
    send, _, calls = log_http
    response = send(urlencode({"correlation": value}))
    assert response.status == 400
    body = json.loads(response.body)
    assert isinstance(body, dict)
    assert _CANARY not in json.dumps(body, ensure_ascii=False)
    assert calls == []


def test_repeated_filter_fails_without_log_access(log_http):
    send, _, calls = log_http
    response = send(urlencode([
        ("correlation", json.dumps({"request_id": "qa-one"})),
        ("correlation", json.dumps({"request_id": _CANARY})),
    ]))
    assert response.status == 400
    assert _CANARY not in json.dumps(json.loads(response.body))
    assert calls == []


@pytest.mark.parametrize("access,status", [("wrong_scope", 403), ("anonymous", 401)])
def test_logs_require_authenticated_logs_scope(log_http, access, status):
    send, _, calls = log_http
    response = send(
        urlencode({"correlation": json.dumps({"request_id": "qa-one"})}),
        access=access,
    )
    assert response.status == status
    assert calls == []


def test_payload_parser_only_decodes_declared_correlation():
    ordinary = '{"nested":{"value":"leave-as-text"}}'
    payload = application_service_http_payload(
        _request(
            "fixture",
            path="/api/v1/logs",
            query=urlencode({
                "correlation": '{"request_id":"qa-one"}',
                "ordinary": ordinary,
                "limit": "10",
            }),
        ),
        {},
        "logs.read",
    )
    assert payload["correlation"] == {"request_id": "qa-one"}
    assert payload["ordinary"] == ordinary
    assert payload["limit"] == "10"


def test_openapi_log_query_declarations():
    schemas = {
        name: dict(_OPENAPI_QUERY_PARAMETER_SCHEMAS[("logs.read", name)])
        for name in ("limit", "maximum_bytes", "event_type", "correlation")
    }
    assert schemas["limit"] == {"type": "integer", "minimum": 1, "maximum": 1000}
    assert schemas["maximum_bytes"] == {
        "type": "integer", "minimum": 1024, "maximum": 12582912,
    }
    assert schemas["event_type"] == {
        "type": "string", "pattern": "^[a-z0-9][a-z0-9._-]{0,127}$",
    }
    correlation = schemas["correlation"]
    assert correlation["type"] == "string"
    assert correlation["maxLength"] == 4096
    description = correlation["description"]
    for phrase in ("URL-encoded JSON", "string-to-string", "4096 UTF-8 bytes", "{}"):
        assert phrase in description
    assert "not a native query object" in description
    assert "automatic nested query decoding is not supported" in description
    validator = Draft202012Validator(correlation)
    assert validator.is_valid('{"request_id":"qa-one"}')
    assert not validator.is_valid({"request_id": "qa-one"})
    assert not validator.is_valid("x" * 4097)
    for schema in schemas.values():
        Draft202012Validator.check_schema(schema)
