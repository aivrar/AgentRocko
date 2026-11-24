"""Real ingress qualification for larger read-only workflow planning payloads."""

import json
import time
from urllib.parse import urlencode

import pytest

from agent_rocko.application_service_http import MAX_APPLICATION_SERVICE_QUERY_BYTES
from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceDefinition,
    ApplicationServiceRegistry,
    ApplicationServiceRoute,
)
from agent_rocko.first_party_ui_probe import FirstPartyUiProbe
from agent_rocko.remote_ingress import RemoteIngressAuthority
from agent_rocko.served_ui import make_server
from tests.foundation.test_served_ui import RunningServer, _driver, _open_ui_session, _ui_headers


@pytest.fixture
def planning_server(tmp_path):
    calls = []
    registry = ApplicationServiceRegistry()

    def preview(context, payload):
        calls.append((context, dict(payload)))
        return {"workloads": json.loads(payload["workloads"])}

    registry.register(
        ApplicationServiceDefinition(
            "orchestrators.read", "Read-only transport probe.",
            routes=(ApplicationServiceRoute("GET", "/api/v1/orchestrators"),),
            required_scopes=("orchestrators:read",),
        ),
        preview,
        lambda: ApplicationCapabilityStatus(
            "orchestrators.read", "available", "ready", "verified", True),
    )
    registry.freeze()
    with RunningServer(make_server(_driver(tmp_path), port=0, application_services=registry)) as running:
        yield running, calls


def _query():
    workloads = [{"workload_id": "analysis", "prompt": "complete source\n" * 500}]
    query = urlencode({"action": "workload_context", "workloads": json.dumps(workloads)})
    assert 4096 < len(query) < MAX_APPLICATION_SERVICE_QUERY_BYTES
    return query, workloads


def test_large_preview_reaches_handler_exactly_through_probe(planning_server):
    running, calls = planning_server
    host, port = running.server.server_address[:2]
    client = FirstPartyUiProbe(f"http://{host}:{port}")
    query, expected = _query()
    status, result = client.invoke("GET", "/orchestrators?" + query)
    assert status == 200
    assert result["result"]["workloads"] == expected
    assert len(calls) == 1 and calls[0][0].principal.authenticated
    assert calls[0][1]["action"] == "workload_context"


def test_large_preview_keeps_cookie_and_csrf_checks(planning_server):
    running, calls = planning_server
    _, session, cookie, _ = _open_ui_session(running)
    query, expected = _query()
    path = "/api/ui/v1/orchestrators?" + query
    headers = _ui_headers(running, "long-no-csrf", cookie=cookie)
    assert running.request("GET", path, headers=headers)[0] == 403
    assert not calls
    headers = _ui_headers(running, "long-allowed", cookie=cookie, csrf=session["csrf_token"])
    status, body = running.request("GET", path, headers=headers)
    assert status == 200 and json.loads(body)["result"]["workloads"] == expected
    assert len(calls) == 1


def test_large_remote_query_still_requires_its_bearer_credential(tmp_path):
    authority = RemoteIngressAuthority(tmp_path / "remote.sqlite3")
    issued = authority.issue_credential("reader", "reader-user", ("orchestrators:read",))
    registry = ApplicationServiceRegistry()
    calls = []

    def echo(context, payload):
        calls.append(context.principal.principal_id)
        return dict(payload)

    registry.register(
        ApplicationServiceDefinition(
            "orchestrators.read", "Read-only transport probe.",
            routes=(ApplicationServiceRoute("GET", "/api/v1/orchestrators"),),
            required_scopes=("orchestrators:read",),
        ), echo,
        lambda: ApplicationCapabilityStatus(
            "orchestrators.read", "available", "ready", "verified", True),
    )
    registry.freeze()
    query, expected = _query()
    with RunningServer(make_server(_driver(tmp_path), port=0, application_services=registry,
                                   remote_ingress_authority=authority)) as running:
        target = "/api/v1/orchestrators?" + query
        headers = {"X-Agent-Rocko-Request-Id": "remote-long-refused",
                   "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns())}
        assert running.request("GET", target, headers=headers)[0] == 401
        assert not calls
        headers.update({"X-Agent-Rocko-Request-Id": "remote-long-allowed",
                        "Authorization": f"Bearer {issued.bearer_token}"})
        status, body = running.request("GET", target, headers=headers)
        assert status == 200
        assert json.loads(json.loads(body)["result"]["workloads"]) == expected
        assert len(calls) == 1


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE"])
def test_oversized_path_and_legacy_query_still_refused(planning_server, method):
    running, calls = planning_server
    for target in ("/api/ui/v1/" + "x" * 4096, "/api/state?x=" + "x" * 4096,
                   "/api/ui/v1/orchestrators?x=" + "x" * (MAX_APPLICATION_SERVICE_QUERY_BYTES + 1)):
        assert running.request(method, target)[0] == 414
    assert not calls


@pytest.mark.parametrize("target", ["/" + "x" * 4096, "/orchestrators?x=" + "x" * (MAX_APPLICATION_SERVICE_QUERY_BYTES + 1)], ids=["path", "query"])
def test_probe_refuses_oversized_parts_before_opening_session(target, monkeypatch):
    client = FirstPartyUiProbe("http://127.0.0.1:1")
    monkeypatch.setattr(client, "open_session", lambda: pytest.fail("invalid target opened session"))
    with pytest.raises(ValueError, match="path|query"):
        client.invoke("GET", target)
