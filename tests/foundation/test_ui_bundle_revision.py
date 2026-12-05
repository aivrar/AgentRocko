"""Every response names the UI bundle this server start serves, so an older open tab can tell it is stale."""
from http.client import HTTPConnection
import json
import re
import time

import pytest

from agent_rocko.application_services import (
    ApplicationCapabilityStatus, ApplicationServiceDefinition, ApplicationServiceRegistry, ApplicationServiceRoute,
    ApplicationServiceStreamEvent,
)
from agent_rocko.first_party_ui import load_first_party_ui_owner
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.remote_ingress import RemoteIngressAuthority
from agent_rocko.served_ui import UI_REVISION_HEADER, make_server_from_checkpoint, ui_bundle_revision
from .test_served_ui import RunningServer, _driver, _open_ui_session, _ui_headers

HEX64 = re.compile(r"[0-9a-f]{64}")
HEADER = UI_REVISION_HEADER.casefold()


def _registry():
    registry = ApplicationServiceRegistry()

    def emit_echo(context, _payload, emit):
        assert emit(ApplicationServiceStreamEvent(1, "content.delta", {"delta": "hello"}))
        return {"principal_id": context.principal.principal_id}

    registry.register(
        ApplicationServiceDefinition(
            "system.echo", "Return the authenticated caller.",
            routes=(ApplicationServiceRoute("GET", "/api/v1/echo"),), required_scopes=("system:read",),
            operation_modes=("streaming",),
        ),
        lambda context, _payload: {"principal_id": context.principal.principal_id},
        lambda: ApplicationCapabilityStatus("system.echo", "available", "ready", "verified", True),
        emit_echo,
    )
    registry.register(
        ApplicationServiceDefinition(
            "artifacts.content", "Return one artifact.",
            routes=(ApplicationServiceRoute("GET", "/api/v1/artifacts/{artifact_id}/content"),),
            required_scopes=("system:read",),
        ),
        lambda _context, payload: dict(payload),
        lambda: ApplicationCapabilityStatus("artifacts.content", "available", "ready", "verified", True),
    )
    registry.freeze()
    return registry


def _server(tmp_path, **options):
    return RunningServer(make_server_from_checkpoint(
        tmp_path / "repository-slice.json", port=0, application_services=_registry(),
        ui_owner_principal_id=load_first_party_ui_owner(tmp_path / "state"),
        **options,
    ))


def test_session_api_and_page_responses_carry_one_revision_without_new_session_fields(tmp_path):
    _driver(tmp_path)
    revisions = []
    for _start in range(2):
        with _server(tmp_path) as running:
            raw, session, cookie, _ = _open_ui_session(running)
            status, _, session_headers = running.request_with_headers(
                "GET", "/api/ui/session", headers=_ui_headers(running, "session-again"))
            assert status == 200
            revision = session_headers[HEADER]
            assert HEX64.fullmatch(revision)
            # The revision travels only as a header; the strict session document gains nothing.
            assert revision.encode() not in raw
            assert not any("revision" in key for key in json.loads(raw))
            status, _, api_headers = running.request_with_headers(
                "GET", "/api/ui/v1/echo",
                headers=_ui_headers(running, "echo", cookie=cookie, csrf=session["csrf_token"]))
            assert status == 200 and api_headers[HEADER] == revision
            status, page, page_headers = running.request_with_headers("GET", "/")
            assert status == 200 and page_headers[HEADER] == revision
            assert f'<meta name="agent-rocko-ui-revision" content="{revision}">'.encode() in page
            revisions.append(revision)
    # The same bundle restarted keeps its identity; only a changed bundle or source changes it.
    assert revisions[0] == revisions[1]


@pytest.mark.parametrize("remote", [False, True], ids=["first-party", "remote"])
def test_sse_open_carries_ui_revision(tmp_path, remote):
    _driver(tmp_path)
    authority = RemoteIngressAuthority(tmp_path / "remote-ingress.sqlite3")
    token = authority.issue_credential("revision.client", "revision-operator", ("system:read",)).bearer_token
    with _server(tmp_path, remote_ingress_authority=authority) as running:
        _, session, cookie, _ = _open_ui_session(running)
        _, _, page_headers = running.request_with_headers("GET", "/")
        if remote:
            path = "/api/v1/echo"
            headers = {
                "Authorization": f"Bearer {token}",
                "X-Agent-Rocko-Request-Id": "revision-stream",
                "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
            }
        else:
            path = "/api/ui/v1/echo"
            headers = _ui_headers(running, "revision-stream", cookie=cookie, csrf=session["csrf_token"])
        headers["Accept"] = "text/event-stream"
        connection = HTTPConnection(*running.server.server_address, timeout=2)
        try:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            assert response.status == 200
            assert response.getheader("Content-Type").startswith("text/event-stream")
            assert response.getheader(UI_REVISION_HEADER) == page_headers[HEADER]
            assert b"event: content.delta" in response.read()
        finally:
            connection.close()


def test_errors_and_artifact_responses_carry_ui_revision(tmp_path):
    _driver(tmp_path)
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    content = b"RIFF" + bytes(range(32))
    artifact = artifacts.put_bytes(content, media_type="audio/wav", producer="revision-test")
    with _server(tmp_path, artifact_store=artifacts) as running:
        _, _, page_headers = running.request_with_headers("GET", "/")
        revision = page_headers[HEADER]
        for method, path, expected in [
            ("GET", "/api/ui/v1/echo", 401),
            ("GET", "/api/runtime-identity", 503),
            ("OPTIONS", "/", 501),
        ]:
            status, _, headers = running.request_with_headers(method, path, headers=_ui_headers(running, "error"))
            assert status == expected and headers[HEADER] == revision

        _, session, cookie, _ = _open_ui_session(running)
        path = f"/api/ui/v1/artifacts/{artifact.artifact_id}/content"
        headers = _ui_headers(running, "artifact", cookie=cookie, csrf=session["csrf_token"])
        headers.update({"Accept": "application/octet-stream", "Range": "bytes=0-3"})
        status, body, response_headers = running.request_with_headers("GET", path, headers=headers)
        assert status == 206 and body == content[:4] and response_headers[HEADER] == revision
        headers.pop("Range")
        headers["X-Agent-Rocko-Request-Id"] = "artifact-cached"
        headers["If-None-Match"] = response_headers["etag"]
        status, body, response_headers = running.request_with_headers("GET", path, headers=headers)
        assert status == 304 and body == b"" and response_headers[HEADER] == revision


def test_revision_is_deterministic_and_covers_every_bundle_part():
    page = b"<!doctype html>"
    assets = {"/app.js": (b"console.log(1)", "text/javascript"), "/app.css": (b"body{}", "text/css")}
    base = ui_bundle_revision(page, assets, None, None)
    assert HEX64.fullmatch(base)
    assert ui_bundle_revision(page, dict(reversed(list(assets.items()))), None, None) == base
    changed = [
        ui_bundle_revision(page + b" ", assets, None, None),
        ui_bundle_revision(page, {**assets, "/app.js": (b"console.log(2)", "text/javascript")}, None, None),
        ui_bundle_revision(page, {**assets, "/app.css": (b"body{}", "text/plain")}, None, None),
        ui_bundle_revision(page, {**assets, "/vault.js": (b"", "text/javascript")}, None, None),
        ui_bundle_revision(page, assets, "a" * 64, None),
        ui_bundle_revision(page, assets, None, "b" * 64),
    ]
    assert base not in changed and len(set(changed)) == len(changed)
