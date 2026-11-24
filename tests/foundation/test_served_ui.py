"""Production-contract checks for the bounded served UI projection."""

from __future__ import annotations

import json
import re
import socket
import sqlite3
import ssl
import threading
import time
from email.message import Message
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urljoin, urlsplit

import pytest

from agent_rocko.application_service_http import (
    ApplicationServiceHttpAdapter,
    ApplicationServiceHttpRequest,
)
from agent_rocko.contract_spine import (
    CONNECTION_SCHEMA_VERSION,
    SESSION_IDENTITY_SCHEMA_VERSION,
    ConnectionCursor,
    ConnectionEvent,
    SessionIdentity,
)
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation
from agent_rocko.served_ui import (
    INGRESS_CONNECTION_TIMEOUT_SECONDS,
    LEGACY_LOOPBACK_REQUEST_HEADER,
    MAX_EVENT_BYTES,
    MAX_INGRESS_HANDLER_THREADS,
    MAX_REQUEST_BYTES,
    _BoundedThreadingHTTPServer,
    make_server,
    make_server_from_checkpoint,
    project_connection,
)
from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceDefinition,
    ApplicationServiceRegistry,
    ApplicationServiceRoute,
    ApplicationServiceStreamEvent,
    build_application_service_registry,
)
from agent_rocko.product_application_services import (
    build_core_product_application_services,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressBindPolicy
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore, empty_vme_project
from agent_rocko.model_provider import ModelProviderError


def _session() -> SessionIdentity:
    return SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "tq",
        "build",
        "instance",
        "served-ui-session",
    )


def _harness_session() -> SessionIdentity:
    return SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "agent_rocko",
        "build",
        "instance",
        "harness-session",
    )


class HarnessRuntimeStub:
    def __init__(self):
        self.calls = []

    @staticmethod
    def _chat_outcome(session, request_id, *, replayed=False):
        return SimpleNamespace(
            session_id=session.session_id,
            request_id=request_id,
            status="completed",
            result=SimpleNamespace(
                as_dict=lambda: {
                    "schema_version": "1.0.0",
                    "request_id": request_id,
                    "content": "hello from harness",
                }
            ),
            context=SimpleNamespace(
                selected_event_ids=("event-1",),
                source_heads={"session": "a" * 64},
                projected_bytes=42,
                loss_receipt=None,
            ),
            replayed=replayed,
        )

    def chat(self, session, **kwargs):
        self.calls.append(("chat", session, kwargs))
        callback = kwargs.get("on_stream_event")
        if callback is not None:
            callback(
                SimpleNamespace(
                    sequence=1,
                    delta="hello ",
                    observed_model="model",
                    finish_reason=None,
                )
            )
            callback(
                SimpleNamespace(
                    sequence=2,
                    delta="from harness",
                    observed_model="model",
                    finish_reason="stop",
                )
            )
        return self._chat_outcome(session, kwargs["request_id"])

    def analyze_repository(self, session, **kwargs):
        self.calls.append(("operation", session, kwargs))
        return SimpleNamespace(
            as_dict=lambda: {
                "session_id": session.session_id,
                "operation_id": kwargs["operation_id"],
                "status": "completed",
            }
        )

    def steer_operation(self, session, **kwargs):
        self.calls.append(("steer", session, kwargs))
        return {"status": "accepted"}

    def pause_operation(self, session, **kwargs):
        self.calls.append(("pause", session, kwargs))
        return {"status": "pause_requested"}

    def cancel_operation(self, session, **kwargs):
        self.calls.append(("cancel", session, kwargs))
        return {"status": "cancel_requested"}


def _event(driver: RepositoryVerticalSliceOperation, **changes):
    connection = driver.state.connection
    return ConnectionEvent(
        schema_version=CONNECTION_SCHEMA_VERSION,
        session=connection.session,
        cursor=ConnectionCursor(
            schema_version=CONNECTION_SCHEMA_VERSION,
            generation=connection.cursor.generation,
            sequence=connection.cursor.sequence + 1,
        ),
        event_type="projection.updated",
        changes=changes,
    ).as_dict()


class RunningServer:
    def __init__(self, server):
        self.server = server
        self.thread = threading.Thread(target=server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        if self.thread.is_alive():
            self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def request_with_headers(self, method, path, body=None, headers=None):
        connection = HTTPConnection(*self.server.server_address, timeout=2)
        data = None if body is None else json.dumps(body).encode()
        request_headers = dict(headers or {})
        if (
            method.upper() in {"POST", "PUT", "DELETE"}
            and not path.startswith("/api/ui/")
            and not path.startswith("/api/v")
        ):
            request_headers.setdefault(LEGACY_LOOPBACK_REQUEST_HEADER, "1")
        if data:
            request_headers.setdefault("Content-Type", "application/json")
        connection.request(method, path, data, request_headers)
        response = connection.getresponse()
        result = response.status, response.read(), {
            name.casefold(): value for name, value in response.getheaders()
        }
        connection.close()
        return result

    def request(self, method, path, body=None, headers=None):
        status, response_body, _response_headers = self.request_with_headers(
            method, path, body, headers
        )
        return status, response_body


def _ui_headers(
    running: RunningServer,
    request_id: str,
    *,
    cookie: str | None = None,
    csrf: str | None = None,
    mutation: bool = False,
) -> dict[str, str]:
    host, port = running.server.server_address[:2]
    headers = {
        "X-Agent-Rocko-UI-Request": "1",
        "X-Agent-Rocko-Request-Id": request_id,
        "Sec-Fetch-Site": "same-origin",
    }
    if cookie is not None:
        headers["Cookie"] = cookie
    if csrf is not None:
        headers["X-Agent-Rocko-CSRF"] = csrf
    if mutation:
        headers["Origin"] = f"http://{host}:{port}"
    return headers


def _open_ui_session(running: RunningServer, request_id: str = "ui-session-open"):
    status, body, headers = running.request_with_headers(
        "GET",
        "/api/ui/session",
        headers=_ui_headers(running, request_id),
    )
    assert status == 200
    payload = json.loads(body)
    cookie = headers["set-cookie"].split(";", 1)[0]
    return body, payload, cookie, headers["set-cookie"]


def _driver(tmp_path):
    return RepositoryVerticalSliceOperation.create(
        tmp_path / "repository-slice.json",
        _session(),
        repository_root="E:/AgentRocko",
    )


def test_durable_ui_owner_passes_through_checkpoint_server_restarts(tmp_path):
    from agent_rocko.first_party_ui import load_first_party_ui_owner

    _driver(tmp_path)
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "system.echo",
            "Return the authenticated caller for ownership verification.",
            routes=(ApplicationServiceRoute("GET", "/api/v1/echo"),),
            required_scopes=("system:read",),
        ),
        lambda context, _payload: {"principal_id": context.principal.principal_id},
        lambda: ApplicationCapabilityStatus("system.echo", "available", "ready", "verified", True),
    )
    registry.freeze()
    owner = load_first_party_ui_owner(tmp_path / "state")
    observed = []
    previous_cookie = None
    for index in range(2):
        with RunningServer(make_server_from_checkpoint(
            tmp_path / "repository-slice.json", port=0,
            application_services=registry,
            ui_owner_principal_id=load_first_party_ui_owner(tmp_path / "state"),
        )) as running:
            _, session, cookie, _ = _open_ui_session(running)
            if previous_cookie is not None:
                status, _, _ = running.request_with_headers(
                    "GET", "/api/ui/v1/echo",
                    headers=_ui_headers(running, "stale-cookie", cookie=previous_cookie, csrf=session["csrf_token"]),
                )
                assert status == 401
            status, payload, _ = running.request_with_headers(
                "GET", "/api/ui/v1/echo",
                headers=_ui_headers(running, f"echo-{index}", cookie=cookie, csrf=session["csrf_token"]),
            )
            assert status == 200
            assert json.loads(payload)["result"]["principal_id"] == owner
            observed.append(session["session_id"])
            previous_cookie = cookie
    assert observed[0] != observed[1]


def test_legacy_mutations_reject_blind_browser_posts_before_dispatch(tmp_path):
    driver = _driver(tmp_path)
    event = _event(driver, summary="must-not-apply")
    with RunningServer(
        make_server(driver, port=0, allow_projection_updates=True)
    ) as running:
        body = json.dumps({"event": event}).encode("utf-8")

        def raw_post(headers):
            connection = HTTPConnection(*running.server.server_address, timeout=2)
            connection.request("POST", "/api/update", body, headers)
            response = connection.getresponse()
            result = response.status, json.loads(response.read())
            connection.close()
            return result

        status, payload = raw_post(
            {
                "Content-Type": "text/plain",
                "Origin": "https://hostile.example",
                "Sec-Fetch-Site": "cross-site",
            }
        )
        assert status == 403
        assert payload["error"] == "legacy.fetch_site_invalid"

        status, payload = raw_post(
            {
                "Content-Type": "application/json",
                "Origin": "https://hostile.example",
                "Sec-Fetch-Site": "same-origin",
                LEGACY_LOOPBACK_REQUEST_HEADER: "1",
            }
        )
        assert status == 403
        assert payload["error"] == "legacy.origin_invalid"

        status, payload = raw_post({"Content-Type": "application/json"})
        assert status == 403
        assert payload["error"] == "legacy.marker_required"

        status, payload = raw_post(
            {
                "Content-Type": "text/plain",
                LEGACY_LOOPBACK_REQUEST_HEADER: "1",
            }
        )
        assert status == 415
        assert payload["error"] == "legacy.json_required"

        state_status, state_body = running.request("GET", "/api/state")
        assert state_status == 200
        assert json.loads(state_body)["sequence"] == 0

        accepted_status, accepted_body = running.request(
            "POST", "/api/update", {"event": event}
        )
        assert accepted_status == 200
        assert json.loads(accepted_body)["sequence"] == 1


def test_legacy_tts_proxy_prefixes_require_a_path_boundary(tmp_path):
    driver = _driver(tmp_path)
    with RunningServer(make_server(driver, port=0)) as running:
        assert running.request("GET", "/api/modelsXYZ")[0] == 404
        assert running.request("GET", "/api/jobs-elsewhere")[0] == 404


def test_real_repository_projection_and_page_are_read_only(tmp_path):
    driver = _driver(tmp_path)
    before = driver.checkpoint_path.read_bytes()
    expected = project_connection(driver)

    assert project_connection(driver.state) == expected
    assert project_connection(driver.state.connection) == expected
    with pytest.raises((TypeError, ValueError)):
        project_connection(object())

    with RunningServer(make_server(driver, port=0)) as running:
        status, body = running.request("GET", "/api/state")
        assert status == 200
        assert json.loads(body) == expected
        status, page = running.request("GET", "/")
        assert status == 200
        assert b'aria-label="Agent Rocko navigation"' in page
        assert b'id="workspace-panel"' in page
        assert b'id="route-announcer"' in page
        assert b"Unified AI workspace" in page
        status, health = running.request("GET", "/health")
        assert status == 200
        assert json.loads(health) == {
            "status": "ready",
            "service_id": "agent_rocko",
        }
        status, product = running.request("GET", "/api/product")
        assert status == 200
        assert json.loads(product)["product"]["ingress"]["port"] == 10190
        assert running.request("POST", "/api/update", {"event": {}})[0] == 405

    assert driver.checkpoint_path.read_bytes() == before


def test_context_memory_module_is_served_with_its_importer(tmp_path):
    with RunningServer(make_server(_driver(tmp_path), port=0)) as running:
        status, importer, _ = running.request_with_headers("GET", "/ui/orchestrator-workspaces.js")
        assert status == 200 and b'from "./capsule-memory-panel.js"' in importer
        status, module, headers = running.request_with_headers("GET", "/ui/capsule-memory-panel.js")
        assert status == 200
        assert headers["content-type"] == "text/javascript; charset=utf-8"
        assert headers["cache-control"] == "no-store"
        assert b"export function createCapsuleMemoryPanel" in module
        assert b'"/orchestrators/actions"' in module


def test_browser_module_dependency_graph_is_served(tmp_path):
    """A valid on-disk module must also be reachable by the actual browser."""
    imports = re.compile(
        rb"(?:\bfrom\s*|\bimport\s*\(\s*|\bimport\s*)['\"](\./[^'\"]+\.js)['\"]"
    )
    with RunningServer(make_server(_driver(tmp_path), port=0)) as running:
        pending, visited = ["/ui/app.js"], set()
        while pending:
            path = pending.pop()
            if path in visited:
                continue
            visited.add(path)
            status, module, headers = running.request_with_headers("GET", path)
            assert status == 200, f"Browser module is not served: {path}"
            assert headers["content-type"] == "text/javascript; charset=utf-8"
            pending.extend(urljoin(path, match.decode("ascii")) for match in imports.findall(module))
        assert "/ui/workflow-directory-panel.js" in visited
        assert "/ui/skill-candidate-panel.js" in visited
        assert "/ui/canvas-managed-preview.js" in visited
        assert "/ui/conversation-routing-preflight.js" in visited
        assert "/ui/session-context-status.js" in visited


def test_ui_shell_assets_are_bounded_same_origin_and_security_hardened(tmp_path):
    driver = _driver(tmp_path)

    with RunningServer(make_server(driver, port=0)) as running:
        status, page, page_headers = running.request_with_headers("GET", "/")
        assert status == 200
        assert page_headers["content-type"] == "text/html; charset=utf-8"
        assert page_headers["cache-control"] == "no-store"
        assert page_headers["x-content-type-options"] == "nosniff"
        assert "script-src 'self'" in page_headers["content-security-policy"]
        assert b'<link rel="stylesheet" href="/ui/app.css">' in page
        assert b'<script type="module" src="/ui/app.js"></script>' in page
        assert b"__SHUTDOWN_TOKEN__" not in page
        assert b"agent-rocko-shutdown-token" not in page

        status, css, css_headers = running.request_with_headers(
            "GET", "/ui/app.css"
        )
        assert status == 200
        assert css_headers["content-type"] == "text/css; charset=utf-8"
        assert b"--canvas" in css
        assert b"height: 100vh;\n  height: 100dvh;" in css.replace(b"\r\n", b"\n")
        assert b".service-state span:last-child {\n    position: absolute;" in css.replace(b"\r\n", b"\n")
        assert b".shutdown-button" in css
        assert b"font-size: 0.8125rem;" in css
        assert not re.search(rb"font-size:\s*(?:7|8|9|10)px", css)
        assert b".workspace-feedback {" in css
        assert b"toast-region" not in page
        assert b'[hidden]:not([hidden="until-found"]) { display: none !important; }' in css
        assert b".work-card-meta {" in css
        assert b".capsule-depth-8" in css
        assert b".conversation-panel {" in css
        assert b".conversation-transcript {" in css
        assert b".conversation-current-truth.unresolved {" in css

        status, javascript, javascript_headers = running.request_with_headers(
            "GET", "/ui/app.js"
        )
        assert status == 200
        assert javascript_headers["content-type"] == "text/javascript; charset=utf-8"
        assert b"const NAVIGATION" in javascript
        assert b"MOUNTED_WORKSPACE_RENDERERS" in javascript
        assert b"COMING LATER" in javascript
        assert b'"welcome.start", welcomeWorkspaceRenderer' in javascript
        assert b'"work.active", renderWorkActive' in javascript
        assert b'"work.orchestrators", renderWorkOrchestrators' in javascript
        assert b'"models.install", renderModelsInstall' in javascript
        assert b"Review installation" in javascript
        assert b"Download files" in javascript
        assert b'"Install"' in javascript
        assert b'"Remove"' in javascript
        assert b"packAcquisition.start" in javascript
        assert b"componentsClient.releaseNative" in javascript
        assert b'"create.studio", renderCreateStudio' in javascript
        assert b'"api.routes", renderApiRoutes' in javascript
        assert b'"api.documentation", renderApiDocumentation' in javascript
        assert b'"media.library", renderMediaLibrary' in javascript
        assert b'"media.player", renderMediaPlayer' in javascript
        assert b'"media.lineage", renderMediaLineage' in javascript
        assert b'"settings.general", renderGeneralSettings' in javascript
        assert b'"chat.conversation", renderConversationFoundation' in javascript
        assert b"CONVERSATION" in javascript
        assert b"Refresh to check before sending again" in javascript
        assert b'transcript.setAttribute("role", "log")' in javascript
        assert b'element("button", "button danger", "Stop response")' in javascript
        assert b'agent-rocko.show-welcome' in javascript
        welcome_status, welcome, _ = running.request_with_headers("GET", "/ui/welcome-workspace.js")
        assert welcome_status == 200
        assert b"Hide Welcome" in welcome
        assert b"Connect an API" in welcome
        assert b"/resources?action=hardware" in welcome
        for module in ("setup-hardware.js", "rocko-brand.js", "ui-presentation.js", "media-thumbnails.js"):
            assert running.request_with_headers("GET", "/ui/" + module)[0] == 200
        assert b"Show Welcome" in javascript
        assert b'id: "conversation", label: "Chat"' in javascript
        assert b'id: "canvas", label: "Canvas"' in javascript
        assert b'id: "process", label: "Process"' in javascript
        assert b'short: "CV"' not in javascript
        assert b'id: "intelligence", label: "Intelligence"' in javascript
        assert b'id: "creation", label: "Creation"' in javascript
        assert b"productStateClient.start()" in javascript
        assert b"new WorkspaceRegistry" in javascript
        assert b"MAX_FEEDBACK_ENTRIES = 30" in javascript
        assert b"suspendBrowserFoundation" in javascript
        assert b"disposeActiveMount" in javascript
        assert b"controller.abort()" in javascript
        assert b'from "./application-client.js"' in javascript
        assert b'from "./api-client.js"' in javascript
        assert b'from "./artifact-client.js"' in javascript
        assert b'from "./comfy-client.js"' in javascript
        assert b'from "./components-client.js"' in javascript
        assert b'import("./creative-workspaces.js")' in javascript
        assert b'import("./finish-workspace.js")' in javascript
        assert b'from "./governance-client.js"' in javascript
        assert b'from "./media-library-view-model.js"' in javascript
        assert b'from "./media-process-client.js"' in javascript
        assert b'import("./model-workspaces.js")' in javascript
        assert b'import("./canvas-workspace.js")' in javascript
        assert b'from "./conversation-client.js"' in javascript
        assert b'import("./orchestrator-workspaces.js")' in javascript
        assert b'from "./operations-client.js"' in javascript
        assert b'from "./omni-client.js"' in javascript
        assert b'from "./product-state-client.js"' in javascript
        assert b'import("./project-workspaces.js")' in javascript
        assert b'from "./settings-client.js"' in javascript
        assert b'import("./settings-workspaces.js")' in javascript
        assert b'from "./tts-client.js"' in javascript
        assert b'from "./vme-client.js"' in javascript
        assert b'import("./work-operations-workspaces.js")' in javascript
        assert b'from "./workspace-registry.js"' in javascript
        assert b'fetchJson("/api/state")' not in javascript
        assert b'fetchJson("/api/product")' not in javascript
        assert b"window.setInterval(updateTime, 1000)" in javascript
        assert b"window.clearInterval(timer)" in javascript
        assert b"function currentWorkspaceFocusKey()" in javascript
        assert b"rerenderCurrentWorkspace({ focusKey: null });" in javascript
        assert b"rerenderCurrentWorkspace({ focusKey: restoreFocusKey });" in javascript
        assert b"X-Agent-Rocko-Shutdown-Token" not in javascript
        assert b'fetch("/api/shutdown"' not in javascript

        status, client, client_headers = running.request_with_headers(
            "GET", "/ui/application-client.js"
        )
        assert status == 200
        assert client_headers["content-type"] == "text/javascript; charset=utf-8"
        assert b'const SESSION_PATH = "/api/ui/session"' in client
        assert b'const API_PREFIX = "/api/ui/v1"' in client
        assert b"FirstPartyApplicationClient" in client

        status, components_client, components_client_headers = running.request_with_headers(
            "GET", "/ui/components-client.js"
        )
        assert status == 200
        assert components_client_headers["content-type"] == (
            "text/javascript; charset=utf-8"
        )
        assert b'const COMPONENTS_ACTIONS_PATH = "/components/actions"' in components_client
        assert b'action: "pack_acquire"' in components_client
        assert b'action: "pack_install"' in components_client
        assert b'action: "native_install"' in components_client
        assert b'action: "native_release"' in components_client
        assert b"idempotency_key" not in components_client

        browser_modules = {
            "api-client.js": b"ApiClient",
            "artifact-client.js": b"ArtifactClient",
            "curation-unicode.js": b"curationCasefold",
            "canvas-client.js": b"CanvasClient",
            "canvas-workspace.js": b"createCanvasWorkspaceRenderer",
            "chat-canvas.js": b"mountChatCanvas",
            "comfy-client.js": b"ComfyClient",
            "components-client.js": b"ComponentsClient",
            "creative-workspaces.js": b"createCreativeWorkspaceRenderers",
            "finish-workspace.js": b"createFinishWorkspaceRenderer",
            "governance-client.js": b"GovernanceClient",
            "governance-workspaces.js": b"buildSelfAwarenessWorkbench",
            "media-library-view-model.js": b"commitMediaSearchQuery",
            "media-process-client.js": b"MediaProcessClient",
            "model-workspaces.js": b"createModelWorkspaceRenderers",
            "conversation-client.js": b"ConversationClient",
            "operations-client.js": b"OperationsClient",
            "omni-client.js": b"OmniClient",
            "operations-view-model.js": b"validateOperationReadResult",
            "orchestrator-client.js": b"OrchestratorClient",
            "orchestrator-workspaces.js": b"createOrchestratorWorkspaceRenderers",
            "orchestration-workflow-panel.js": b"export function createWorkflowPanel",
            "orchestration-run-panel.js": b"export function createOrchestrationRunPanel",
            "poll-scheduler.js": b"RecursivePollScheduler",
            "product-state-client.js": b"ProductStateClient",
            "project-workspaces.js": b"createProjectWorkspaceRenderers",
            "settings-client.js": b"SettingsClient",
            "settings-workspaces.js": b"createSettingsWorkspaceRenderers",
            "tts-client.js": b"TTSClient",
            "vme-client.js": b"VMEClient",
            "vme-creator-workspaces.js": b"createVMECreatorWorkspaceRenderers",
            "work-operations-workspaces.js": b"createWorkOperationsWorkspaceRenderers",
            "work-view-model.js": b"buildCapsuleHierarchy",
            "workspace-registry.js": b"WorkspaceRegistry",
        }
        for filename, exported_name in browser_modules.items():
            status, module, module_headers = running.request_with_headers(
                "GET", f"/ui/{filename}"
            )
            assert status == 200
            assert module_headers["content-type"] == (
                "text/javascript; charset=utf-8"
            )
            assert exported_name in module

        static_ids = re.findall(rb'\bid="([^"]+)"', page)
        direct_id_references = re.findall(
            rb'getElementById\(\s*["\']([^"\']+)["\']\s*\)', javascript
        )
        assert len(static_ids) == len(set(static_ids))
        assert set(direct_id_references) <= set(static_ids)

        assert running.request("GET", "/ui/not-an-asset.js")[0] == 404


def test_ingress_rejects_non_loopback_without_authentication(tmp_path):
    driver = _driver(tmp_path)
    with pytest.raises(ValueError, match="requires authentication"):
        make_server(driver, host="0.0.0.0", port=0)


def test_authenticated_v1_discovery_runs_on_the_same_ingress(tmp_path):
    driver = _driver(tmp_path)
    authority = RemoteIngressAuthority(tmp_path / "remote-ingress.sqlite3")
    issued = authority.issue_credential(
        "client.one",
        "operator-one",
        ("capabilities:read",),
    )
    registry = build_application_service_registry()
    headers = {
        "Authorization": f"Bearer {issued.bearer_token}",
        "X-Agent-Rocko-Request-Id": "request-discovery",
        "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
    }

    with RunningServer(
        make_server(
            driver,
            port=0,
            application_services=registry,
            remote_ingress_authority=authority,
        )
    ) as running:
        status, body = running.request(
            "GET",
            "/api/v1/capabilities?include_unavailable=false",
            headers=headers,
        )
        assert status == 200
        value = json.loads(body)
        assert value["capability_id"] == "capabilities.discover"
        assert value["result"]["capabilities"][0]["authorized"] is True

        anonymous_headers = {
            "X-Agent-Rocko-Request-Id": "request-anonymous",
            "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
        }
        status, body = running.request(
            "GET",
            "/api/v1/capabilities",
            headers=anonymous_headers,
        )
        assert status == 401
        assert json.loads(body)["error"]["code"] == (
            "ingress.authentication_required"
        )


def test_loopback_ui_can_use_registry_without_enabling_remote_credentials(tmp_path):
    driver = _driver(tmp_path)
    registry = build_application_service_registry()
    authority = RemoteIngressAuthority(tmp_path / "remote-ingress.sqlite3")

    with RunningServer(
        make_server(driver, port=0, application_services=registry)
    ) as running:
        assert _open_ui_session(running)[1]["api_prefix"] == "/api/ui/v1"
        assert running.request("GET", "/api/v1/capabilities")[0] == 503
    with pytest.raises(ValueError, match="requires application services"):
        make_server(driver, port=0, remote_ingress_authority=authority)


def test_direct_tls_mode_wraps_the_same_authenticated_listener(tmp_path):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server = make_server(
        _driver(tmp_path),
        port=0,
        application_services=build_application_service_registry(),
        remote_ingress_authority=RemoteIngressAuthority(
            tmp_path / "remote-ingress.sqlite3"
        ),
        remote_ingress_policy=RemoteIngressBindPolicy("direct_tls"),
        tls_context=context,
    )
    try:
        assert server._tls_context is context
        assert not isinstance(server.socket, ssl.SSLSocket)
        assert server._connection_timeout_seconds == INGRESS_CONNECTION_TIMEOUT_SECONDS
    finally:
        server.server_close()


def test_ingress_rejects_connections_beyond_its_handler_thread_bound():
    started = threading.Event()
    release = threading.Event()

    class BlockingHandler(BaseHTTPRequestHandler):
        def handle(self):
            started.set()
            release.wait(timeout=2)

        def log_message(self, *_args):
            return

    server = _BoundedThreadingHTTPServer(
        ("127.0.0.1", 0),
        BlockingHandler,
        max_handler_threads=1,
        connection_timeout_seconds=1,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    first = second = None
    try:
        thread.start()
        first = socket.create_connection(server.server_address, timeout=1)
        assert started.wait(timeout=1)
        second = socket.create_connection(server.server_address, timeout=1)
        second.settimeout(1)
        try:
            rejected = second.recv(1) == b""
        except ConnectionResetError:
            rejected = True
        assert rejected
        assert MAX_INGRESS_HANDLER_THREADS >= 1
    finally:
        release.set()
        if first is not None:
            first.close()
        if second is not None:
            second.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize(
    "exception_type",
    (
        BrokenPipeError,
        ConnectionAbortedError,
        ConnectionResetError,
        ssl.SSLEOFError,
    ),
)
def test_normal_client_disconnect_during_final_flush_is_quiet(
    tmp_path, monkeypatch, exception_type
):
    server = make_server(_driver(tmp_path), port=0)
    handler = server.RequestHandlerClass.__new__(server.RequestHandlerClass)
    handler.close_connection = False

    def disconnect(_handler):
        raise exception_type("client disconnected")

    monkeypatch.setattr(BaseHTTPRequestHandler, "handle_one_request", disconnect)
    try:
        handler.handle_one_request()
    finally:
        server.server_close()

    assert handler.close_connection is True


def test_non_transport_handler_failures_are_not_hidden(tmp_path, monkeypatch):
    server = make_server(_driver(tmp_path), port=0)
    handler = server.RequestHandlerClass.__new__(server.RequestHandlerClass)
    handler.close_connection = False

    def fail(_handler):
        raise RuntimeError("handler defect")

    monkeypatch.setattr(BaseHTTPRequestHandler, "handle_one_request", fail)
    try:
        with pytest.raises(RuntimeError, match="handler defect"):
            handler.handle_one_request()
    finally:
        server.server_close()


def test_authenticated_v1_health_and_confirmed_shutdown_use_product_authorities(
    tmp_path,
):
    driver = _driver(tmp_path)
    stopped = threading.Event()
    registry = build_core_product_application_services(
        lambda: {"status": "ready", "service_id": "agent_rocko"},
        shutdown_provider=lambda: stopped.set()
        or {"status": "ready_to_close", "survivors": 0},
    )
    authority = RemoteIngressAuthority(tmp_path / "remote-ingress.sqlite3")
    issued = authority.issue_credential(
        "client.one",
        "operator-one",
        ("system:read", "system:shutdown"),
    )

    with RunningServer(
        make_server(
            driver,
            port=0,
            application_services=registry,
            remote_ingress_authority=authority,
        )
    ) as running:
        health_headers = {
            "Authorization": f"Bearer {issued.bearer_token}",
            "X-Agent-Rocko-Request-Id": "request-health",
            "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
        }
        status, body = running.request(
            "GET", "/api/v1/system/health", headers=health_headers
        )
        assert status == 200
        assert json.loads(body)["result"]["status"] == "ready"

        shutdown_headers = {
            "Authorization": f"Bearer {issued.bearer_token}",
            "X-Agent-Rocko-Request-Id": "request-shutdown",
            "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
        }
        status, body = running.request(
            "POST",
            "/api/v1/system/shutdown",
            {"confirmation": "shutdown-agent-rocko"},
            shutdown_headers,
        )
        assert status == 200
        assert json.loads(body)["result"]["survivors"] == 0
        assert stopped.wait(1)


def test_authenticated_v1_sse_streams_ordered_events_and_terminal_result(tmp_path):
    driver = _driver(tmp_path)
    registry = ApplicationServiceRegistry()

    def stream_handler(_context, _payload, emit):
        assert emit(
            ApplicationServiceStreamEvent(1, "content.delta", {"delta": "hello"})
        )
        assert emit(
            ApplicationServiceStreamEvent(2, "content.delta", {"delta": " world"})
        )
        return {"finish_reason": "stop"}

    registry.register(
        ApplicationServiceDefinition(
            "harness.chat",
            "Stream one chat turn.",
            routes=(ApplicationServiceRoute("POST", "/api/v1/harness/chat"),),
            required_scopes=("harness:chat",),
            execution_boundaries=("external_provider",),
            operation_modes=("streaming",),
        ),
        lambda _context, _payload: {},
        lambda: ApplicationCapabilityStatus(
            "harness.chat", "available", "ready", "verified", True
        ),
        stream_handler,
    )
    registry.freeze()
    authority = RemoteIngressAuthority(tmp_path / "remote-ingress.sqlite3")
    token = authority.issue_credential(
        "client.one", "operator-one", ("harness:chat",)
    ).bearer_token
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Agent-Rocko-Request-Id": "request-stream",
        "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
        "Accept": "text/event-stream",
    }

    with RunningServer(
        make_server(
            driver,
            port=0,
            application_services=registry,
            remote_ingress_authority=authority,
        )
    ) as running:
        status, body = running.request(
            "POST", "/api/v1/harness/chat", {}, headers
        )
    assert status == 200
    assert body.count(b"event: content.delta") == 2
    assert b"id: 1" in body and b"id: 2" in body
    assert b"event: response.completed" in body
    assert b'"finish_reason":"stop"' in body


def test_native_guardian_copy_identity_matches_native_window_header(tmp_path, monkeypatch):
    monkeypatch.setenv('AGENT_ROCKO_COPY_DISTRO','linbox-Agent_Rocko_Tester')
    with RunningServer(make_server(_driver(tmp_path),port=0,build_id='build-1',instance_id='distro-1')) as running:
        connection=HTTPConnection(*running.server.server_address,timeout=5)
        try:
            connection.request('GET','/api/runtime-identity')
            response=connection.getresponse()
            assert response.status==200
            assert response.getheader('X-Agent-Rocko-Runtime')=='build-1;linbox-Agent_Rocko_Tester'
            assert json.loads(response.read())['copy_distro']=='linbox-Agent_Rocko_Tester'
        finally:connection.close()


def test_native_guardian_runtime_identity_is_exact_and_optional(tmp_path):
    driver = _driver(tmp_path)
    with RunningServer(
        make_server(
            driver,
            port=0,
            build_id="build-runtime-1",
            instance_id="distro-instance-1",
        )
    ) as running:
        status, body = running.request("GET", "/api/runtime-identity")
        assert status == 200
        assert json.loads(body) == {
            "service_id": "agent_rocko",
            "build_id": "build-runtime-1",
            "instance_id": "distro-instance-1",
        }
        status, body = running.request("GET", "/health")
        assert status == 200
        assert json.loads(body)["build_id"] == "build-runtime-1"

        status, body = running.request(
            "GET", "/api/runtime-identity", headers={"Host": "127.0.0.1"}
        )
        assert status == 200
        assert json.loads(body)["build_id"] == "build-runtime-1"
        assert running.request(
            "GET", "/health", headers={"Host": "127.0.0.1"}
        )[0] == 403
        assert running.request(
            "GET", "/api/runtime-identity", headers={"Host": "localhost"}
        )[0] == 403
        bound_port = running.server.server_address[1]
        status, body = running.request(
            "GET",
            "/api/runtime-identity",
            headers={"Host": f"localhost:{bound_port}"},
        )
        assert status == 200
        assert json.loads(body)["build_id"] == "build-runtime-1"

    with RunningServer(make_server(driver, port=0)) as running:
        assert running.request("GET", "/api/runtime-identity")[0] == 503
    with pytest.raises(ValueError, match="provided together"):
        make_server(driver, port=0, build_id="build-runtime-1")
    with pytest.raises(ValueError, match="identity is invalid"):
        make_server(driver, port=0, build_id="bad build", instance_id="instance")


def test_ordered_events_advance_only_the_local_client_projection(tmp_path):
    driver = _driver(tmp_path)
    before = driver.checkpoint_path.read_bytes()
    event = _event(driver, operation_status="running")

    with RunningServer(
        make_server(driver, port=0, allow_projection_updates=True)
    ) as running:
        status, body = running.request("POST", "/api/update", {"event": event})
        payload = json.loads(body)
        assert status == 200
        assert payload["sequence"] == driver.state.connection.cursor.sequence + 1
        assert payload["operation"] == "running"
        assert payload["events"] == [event]

        status, body = running.request("POST", "/api/update", {"event": event})
        assert status == 409
        assert json.loads(body)["error"] == "duplicate"

    assert driver.state.connection.cursor.sequence == 0
    assert driver.checkpoint_path.read_bytes() == before


def test_checkpoint_restart_discards_uncommitted_ui_projection_events(tmp_path):
    driver = _driver(tmp_path)
    before = driver.checkpoint_path.read_bytes()
    with RunningServer(
        make_server_from_checkpoint(
            driver.checkpoint_path, port=0, allow_projection_updates=True
        )
    ) as running:
        assert running.request(
            "POST", "/api/update", {"event": _event(driver, summary="local only")}
        )[0] == 200

    with RunningServer(
        make_server_from_checkpoint(driver.checkpoint_path, port=0)
    ) as running:
        status, body = running.request("GET", "/api/state")
        payload = json.loads(body)
        assert status == 200
        assert payload["sequence"] == driver.state.connection.cursor.sequence
        assert payload["summary"] == ""
        assert payload["events"] == []

    assert driver.checkpoint_path.read_bytes() == before


def test_rejects_gaps_cross_generation_malformed_and_oversized_events(tmp_path):
    driver = _driver(tmp_path)
    event = _event(driver, operation_status="running")
    event["cursor"]["sequence"] += 1
    cross_generation = _event(driver, operation_status="running")
    cross_generation["cursor"]["generation"] += 1

    with RunningServer(
        make_server(driver, port=0, allow_projection_updates=True)
    ) as running:
        assert running.request("POST", "/api/update", {"event": event})[0] == 409
        assert running.request(
            "POST", "/api/update", {"event": cross_generation}
        )[0] == 409
        assert running.request("POST", "/api/update", "bad")[0] == 400

        oversized = _event(driver, summary="x" * MAX_EVENT_BYTES)
        assert running.request(
            "POST", "/api/update", {"event": oversized}
        )[0] == 400


def test_bad_routes_methods_and_request_bounds(tmp_path):
    driver = _driver(tmp_path)
    with RunningServer(
        make_server(driver, port=0, allow_projection_updates=True)
    ) as running:
        assert running.request("GET", "/etc/passwd")[0] == 404
        status, body = running.request("HEAD", "/api/state")
        assert status == 405
        assert body == b""
        assert running.request("PUT", "/api/state")[0] == 405

        connection = HTTPConnection(*running.server.server_address, timeout=2)
        connection.putrequest("POST", "/api/update")
        connection.putheader("Content-Length", str(MAX_REQUEST_BYTES + 1))
        connection.putheader("Content-Type", "application/json")
        connection.putheader(LEGACY_LOOPBACK_REQUEST_HEADER, "1")
        connection.endheaders()
        assert connection.getresponse().status == 413
        connection.close()


def test_tts_routes_are_tokenized_and_proxied_through_the_single_ingress(tmp_path):
    observed = []

    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def _respond(self):
            size = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(size) if size else b""
            observed.append((self.command, self.path, self.headers.get("X-TTS-API-Token"), body))
            payload = json.dumps({"route": self.path, "method": self.command}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = _respond
        do_POST = _respond
        do_PUT = _respond
        do_DELETE = _respond

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    runtime = SimpleNamespace(
        endpoint=f"http://127.0.0.1:{upstream.server_address[1]}",
        status=lambda: SimpleNamespace(ready=True, running=True),
        proxy_headers=lambda: {"X-TTS-API-Token": "private-engine-token"},
    )
    with RunningServer(upstream), RunningServer(
        make_server(_driver(tmp_path), port=0, tts_runtime=runtime)
    ) as running:
        status, body = running.request("GET", "/api/models?kind=tts")
        assert status == 200
        assert json.loads(body)["route"] == "/api/models?kind=tts"
        status, body = running.request(
            "POST", "/api/tts/kokoro/dryrun", {"text": "hello"}
        )
        assert status == 200
        assert json.loads(body)["method"] == "POST"
        status, body = running.request("GET", "/api/ready?model=speecht5&timeout=2")
        assert status == 200
        assert json.loads(body)["route"] == "/api/ready?model=speecht5&timeout=2"
        status, body = running.request("GET", "/api/engines/tts")
        assert status == 200
        assert json.loads(body) == {
            "status": "ready",
            "ready": True,
            "running": True,
        }
        status, health = running.request("GET", "/health")
        assert status == 200
        assert json.loads(health)["engines"]["tts"]["ready"] is True
        assert running.request("GET", "/api/setup/status")[0] == 404
        assert running.request("POST", "/api/shutdown")[0] == 404

    assert [entry[2] for entry in observed] == [
        "private-engine-token",
        "private-engine-token",
        "private-engine-token",
    ]
    assert json.loads(observed[1][3]) == {"text": "hello"}


def test_minimax_routes_share_ingress_and_serve_only_managed_artifact(tmp_path):
    artifact = tmp_path / "01.wav"
    artifact.write_bytes(b"RIFF" + b"\0" * 60)
    calls = []

    class Runtime:
        @staticmethod
        def minimax_status():
            return {"engine": "minimax_music3", "running": False}

        @staticmethod
        def minimax_load(payload):
            calls.append(("load", dict(payload)))
            return {"running": True}

        @staticmethod
        def minimax_generate(payload):
            calls.append(("generate", dict(payload)))
            return {
                "job_id": "job_123456",
                "output_url": "/api/minimax_music3/outputs/job_123456/01.wav",
            }

        @staticmethod
        def minimax_unload():
            calls.append(("unload", {}))
            return {"running": False, "unloaded": True}

        @staticmethod
        def minimax_output_path(job_id, filename):
            if (job_id, filename) != ("job_123456", "01.wav"):
                raise FileNotFoundError
            return artifact

    with RunningServer(
        make_server(_driver(tmp_path), port=0, omni_runtime=Runtime())
    ) as running:
        status, body = running.request("GET", "/api/minimax_music3/status")
        assert status == 200
        assert json.loads(body)["engine"] == "minimax_music3"
        status, health = running.request("GET", "/health")
        assert status == 200
        assert json.loads(health)["engines"]["minimax_music3"]["running"] is False
        assert running.request(
            "POST", "/api/minimax_music3/load", {"device": "GPU-stable"}
        )[0] == 200
        status, body = running.request(
            "POST",
            "/api/minimax_music3/generate",
            {"prompt": "warm folk", "lyrics": "hello"},
        )
        assert status == 200
        assert json.loads(body)["job_id"] == "job_123456"
        status, body = running.request(
            "GET", "/api/minimax_music3/outputs/job_123456/01.wav"
        )
        assert status == 200
        assert body == artifact.read_bytes()
        assert running.request(
            "POST", "/api/minimax_music3/unload", {}
        )[0] == 200
        assert running.request(
            "GET", "/api/minimax_music3/outputs/invalid/other.wav"
        )[0] == 404

    assert calls == [
        ("load", {"device": "GPU-stable"}),
        ("generate", {"prompt": "warm folk", "lyrics": "hello"}),
        ("unload", {}),
    ]


def test_vme_project_domain_uses_single_ingress_and_revision_conflicts(tmp_path):
    runtime = AgentRockoVmeProjectStore(tmp_path / "ar-state")
    with RunningServer(
        make_server(_driver(tmp_path), port=0, vme_runtime=runtime)
    ) as running:
        status, body = running.request("GET", "/api/project/schema")
        schema = json.loads(body)
        assert status == 200
        assert schema["schema"] == "vme.project"
        assert schema["full_timeline_semantics_qualified"] is True
        assert schema["artifact_identity_required"] is True

        status, body = running.request("GET", "/api/project/current")
        current = json.loads(body)
        assert status == 200
        assert current["project"]["revision"] == 0
        project = empty_vme_project()
        project["label"] = "public-ingress"
        status, body = running.request(
            "POST",
            "/api/project/current",
            {
                "project": project,
                "expected_change_token": current["change_token"],
            },
        )
        saved_current = json.loads(body)
        assert status == 200
        assert saved_current["project"]["label"] == "public-ingress"

        status, body = running.request(
            "POST",
            "/api/project/save",
            {"name": "Film One", "expected_revision": 0, "project": project},
        )
        named = json.loads(body)
        assert status == 200
        assert named["revision"] == 1
        assert "path" not in named

        status, body = running.request(
            "POST",
            "/api/project/save",
            {"name": "Film One", "expected_revision": 0, "project": project},
        )
        assert status == 409
        assert json.loads(body) == {
            "error": "project_conflict",
            "current_revision": 1,
        }

        status, body = running.request(
            "POST", "/api/project/load", {"name": "Film One"}
        )
        assert status == 200
        assert json.loads(body)["project"]["label"] == "public-ingress"
        status, body = running.request("GET", "/api/project/files")
        assert status == 200
        listing = json.loads(body)
        assert [row["name"] for row in listing["projects"]] == [
            "current",
            "Film One",
        ]
        assert all("path" not in row for row in listing["projects"])

        assert running.request(
            "POST",
            "/api/project/delete",
            {"name": "Film One", "expected_revision": 1, "confirm": False},
        )[0] == 400
        assert running.request(
            "POST",
            "/api/project/delete",
            {"name": "Film One", "expected_revision": 1, "confirm": True},
        )[0] == 200
        assert running.request(
            "POST", "/api/project/load", {"name": "Film One"}
        )[0] == 404


def test_ui_session_runs_confirmed_cleanup_and_stops_ingress(tmp_path):
    driver = _driver(tmp_path)
    cleaned_up = threading.Event()
    server = make_server(driver, port=0, shutdown_callback=cleaned_up.set)

    with RunningServer(server) as running:
        status, page = running.request("GET", "/")
        assert status == 200
        assert b"Shut down Agent Rocko" in page
        assert b"agent-rocko-shutdown-token" not in page

        session_body, session, cookie, set_cookie = _open_ui_session(running)
        cookie_token = cookie.split("=", 1)[1]
        assert cookie_token.encode() not in session_body
        assert "HttpOnly" in set_cookie
        assert "SameSite=Strict" in set_cookie
        assert "Path=/api/ui" in set_cookie

        status, health = running.request(
            "GET",
            "/api/ui/v1/system/health",
            headers=_ui_headers(
                running,
                "ui-health",
                cookie=cookie,
                csrf=session["csrf_token"],
            ),
        )
        assert status == 200
        assert json.loads(health)["result"]["status"] == "ready"
        assert running.request(
            "GET",
            "/api/ui/v1/system/health",
            headers=_ui_headers(running, "ui-health-no-csrf", cookie=cookie),
        )[0] == 403

        status, body = running.request(
            "POST",
            "/api/ui/v1/system/shutdown",
            {"confirmation": "shutdown-agent-rocko"},
            headers=_ui_headers(
                running,
                "ui-shutdown",
                cookie=cookie,
                csrf=session["csrf_token"],
                mutation=True,
            ),
        )
        assert status == 200
        assert json.loads(body)["result"] == {"status": "ready_to_close"}
        assert cleaned_up.wait(timeout=1)
        running.thread.join(timeout=2)
        assert not running.thread.is_alive()
        assert server.first_party_ui_session_authority.active_session_count == 0


def test_ui_session_serves_native_media_and_bounded_ranges_without_query_tokens(
    tmp_path,
):
    content = b"RIFF" + bytes(range(64))
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    manifest = artifacts.put_bytes(
        content,
        media_type="audio/wav",
        producer="served-ui-test",
    )
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "artifacts.content",
            "Serve one authorized artifact body.",
            routes=(
                ApplicationServiceRoute(
                    "GET", "/api/v1/artifacts/{artifact_id}/content"
                ),
            ),
            required_scopes=("system:read",),
        ),
        lambda _context, payload: dict(payload),
        lambda: ApplicationCapabilityStatus(
            "artifacts.content", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    ui_events = []

    with RunningServer(
        make_server(
            _driver(tmp_path),
            port=0,
            application_services=registry,
            artifact_store=artifacts,
            ui_session_audit_sink=lambda event: ui_events.append(dict(event)),
        )
    ) as running:
        _session_body, session, cookie, _set_cookie = _open_ui_session(running)
        path = f"/api/ui/v1/artifacts/{manifest.artifact_id}/content"
        native_headers = {
            "Cookie": cookie,
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-Mode": "no-cors",
            "Sec-Fetch-Dest": "audio",
        }
        status, body, headers = running.request_with_headers(
            "GET", path, headers=native_headers
        )
        assert status == 200
        assert body == content
        assert headers["content-type"] == "audio/wav"
        assert headers["accept-ranges"] == "bytes"
        assert "?token=" not in path

        # A same-origin anchor download navigates, unlike an audio/video element.
        # It still needs the UI cookie, loopback host and Fetch Metadata checks.
        for destination in ("document", "empty"):
            status, body, headers = running.request_with_headers(
                "GET",
                path,
                headers={
                    "Cookie": cookie,
                    "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": destination,
                    "Accept": "text/html,application/xhtml+xml",
                },
            )
            assert status == 200
            assert body == content
            assert headers["content-type"] == "audio/wav"
        assert running.request(
            "GET", path,
            headers={
                "Cookie": cookie,
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
            },
        )[0] == 403

        range_headers = _ui_headers(
            running,
            "ui-artifact-range",
            cookie=cookie,
            csrf=session["csrf_token"],
        )
        range_headers.update(
            {"Accept": "application/octet-stream", "Range": "bytes=0-3"}
        )
        status, body, headers = running.request_with_headers(
            "GET", path, headers=range_headers
        )
        assert status == 206
        assert body == content[:4]
        assert headers["content-range"] == f"bytes 0-3/{len(content)}"

        not_modified_headers = _ui_headers(
            running,
            "ui-artifact-not-modified",
            cookie=cookie,
            csrf=session["csrf_token"],
        )
        not_modified_headers["If-None-Match"] = f'"{manifest.sha256}"'
        not_modified_headers["Accept"] = "application/octet-stream"
        status, body, headers = running.request_with_headers(
            "GET", path, headers=not_modified_headers
        )
        assert status == 304
        assert body == b""
        assert headers["etag"] == f'"{manifest.sha256}"'
        assert headers["content-length"] == str(len(content))

        invalid_range_headers = _ui_headers(
            running,
            "ui-artifact-invalid-range",
            cookie=cookie,
            csrf=session["csrf_token"],
        )
        invalid_range_headers["Range"] = "bytes=999-1000"
        status, body, headers = running.request_with_headers(
            "GET", path, headers=invalid_range_headers
        )
        assert status == 416
        assert json.loads(body)["error"]["code"] == (
            "artifacts.range_unsatisfiable"
        )
        assert headers["content-range"] == f"bytes */{len(content)}"

        malformed_query_headers = _ui_headers(
            running,
            "ui-artifact-malformed-query",
            cookie=cookie,
            csrf=session["csrf_token"],
        )
        malformed_query_headers["Accept"] = "application/octet-stream"
        status, body = running.request(
            "GET",
            path + "?start=not-an-integer",
            headers=malformed_query_headers,
        )
        assert status == 400
        assert json.loads(body)["error"]["code"] == "ui.invalid_request"

        missing_headers = _ui_headers(
            running,
            "ui-artifact-missing",
            cookie=cookie,
            csrf=session["csrf_token"],
        )
        missing_headers["Accept"] = "application/octet-stream"
        status, body = running.request(
            "GET",
            "/api/ui/v1/artifacts/not-a-content-id/content",
            headers=missing_headers,
        )
        assert status == 404
        assert json.loads(body)["error"]["code"] == "artifacts.not_found"

        invalid_marker = dict(native_headers)
        invalid_marker["X-Agent-Rocko-UI-Request"] = "0"
        status, body = running.request("GET", path, headers=invalid_marker)
        assert status == 403
        assert json.loads(body)["error"]["code"] == "ui.marker_required"

    completed = {
        event["request_id"]: event
        for event in ui_events
        if event["event_type"] == "ui.request.completed"
    }
    assert any(
        event["request_id"].startswith("ui-native-")
        and event["outcome"] == "completed"
        and event["details"]["status"] == 200
        for event in completed.values()
    )
    assert completed["ui-artifact-range"]["details"]["status"] == 206
    assert completed["ui-artifact-range"]["outcome"] == "completed"
    assert completed["ui-artifact-not-modified"]["details"]["status"] == 304
    assert completed["ui-artifact-not-modified"]["outcome"] == "completed"
    assert completed["ui-artifact-invalid-range"]["details"]["status"] == 416
    assert completed["ui-artifact-invalid-range"]["outcome"] == "rejected"
    assert completed["ui-artifact-malformed-query"]["details"]["status"] == 400
    assert completed["ui-artifact-malformed-query"]["outcome"] == "rejected"
    assert completed["ui-artifact-missing"]["details"]["status"] == 404
    assert completed["ui-artifact-missing"]["outcome"] == "rejected"


def test_remote_native_artifact_transport_reports_exact_response_statuses(
    tmp_path,
    monkeypatch,
):
    content = b"RIFF" + bytes(range(64))
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    manifest = artifacts.put_bytes(
        content,
        media_type="audio/wav",
        producer="served-ui-test",
    )
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "artifacts.content",
            "Serve one authorized artifact body.",
            routes=(
                ApplicationServiceRoute(
                    "GET", "/api/v1/artifacts/{artifact_id}/content"
                ),
            ),
            required_scopes=("system:read",),
        ),
        lambda _context, payload: dict(payload),
        lambda: ApplicationCapabilityStatus(
            "artifacts.content", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    ingress_events = []
    authority = RemoteIngressAuthority(
        tmp_path / "remote-ingress.sqlite3",
        audit_sink=lambda event: ingress_events.append(dict(event)),
    )
    credential = authority.issue_credential(
        "artifact.client",
        "artifact-operator",
        ("system:read",),
    )
    monkeypatch.setattr(
        "agent_rocko.served_ui.MAX_REMOTE_BINARY_ARTIFACT_RANGE_BYTES",
        4,
    )

    def headers(request_id, **extra):
        return {
            "Authorization": f"Bearer {credential.bearer_token}",
            "X-Agent-Rocko-Request-Id": request_id,
            "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
            **extra,
        }

    with RunningServer(
        make_server(
            _driver(tmp_path),
            port=0,
            application_services=registry,
            artifact_store=artifacts,
            remote_ingress_authority=authority,
        )
    ) as running:
        path = f"/api/v1/artifacts/{manifest.artifact_id}/content"
        status, body, response_headers = running.request_with_headers(
            "GET",
            path,
            headers=headers("remote-artifact-range", Range="bytes=0-3"),
        )
        assert status == 206
        assert body == content[:4]
        assert response_headers["content-range"] == f"bytes 0-3/{len(content)}"

        status, body = running.request(
            "GET",
            path,
            headers=headers("remote-artifact-too-large", Range="bytes=0-4"),
        )
        assert status == 413
        assert json.loads(body)["error"]["code"] == "artifacts.range_too_large"

        status, body = running.request(
            "GET",
            path,
            headers=headers("remote-artifact-invalid", Range="bytes=999-1000"),
        )
        assert status == 416
        assert json.loads(body)["error"]["code"] == (
            "artifacts.range_unsatisfiable"
        )

        status, body = running.request(
            "GET",
            "/api/v1/artifacts/not-a-content-id/content",
            headers=headers(
                "remote-artifact-missing",
                Accept="application/octet-stream",
            ),
        )
        assert status == 404
        assert json.loads(body)["error"]["code"] == "artifacts.not_found"

        status, body = running.request(
            "GET",
            path + "?start=not-an-integer",
            headers=headers(
                "remote-artifact-malformed-query",
                Accept="application/octet-stream",
            ),
        )
        assert status == 400
        assert json.loads(body)["error"]["code"] == "ingress.invalid_request"

    completed = {
        event["request_id"]: event
        for event in ingress_events
        if event["event_type"] == "ingress.request.completed"
    }
    assert completed["remote-artifact-range"]["details"]["status"] == 206
    assert completed["remote-artifact-range"]["outcome"] == "completed"
    assert completed["remote-artifact-too-large"]["details"]["status"] == 413
    assert completed["remote-artifact-too-large"]["outcome"] == "rejected"
    assert completed["remote-artifact-invalid"]["details"]["status"] == 416
    assert completed["remote-artifact-invalid"]["outcome"] == "rejected"
    assert completed["remote-artifact-missing"]["details"]["status"] == 404
    assert completed["remote-artifact-missing"]["outcome"] == "rejected"
    assert completed["remote-artifact-malformed-query"]["details"]["status"] == 400
    assert completed["remote-artifact-malformed-query"]["outcome"] == "rejected"


def test_remote_normal_path_rejects_duplicate_selectors_and_raw_header_bloat(
    tmp_path,
):
    registry = build_application_service_registry()
    authority = RemoteIngressAuthority(tmp_path / "remote-headers.sqlite3")
    credential = authority.issue_credential(
        "headers.client",
        "headers-operator",
        ("capabilities:read",),
    )

    with RunningServer(
        make_server(
            _driver(tmp_path),
            port=0,
            application_services=registry,
            remote_ingress_authority=authority,
        )
    ) as running:
        def raw_request(request_id, extra_headers):
            connection = HTTPConnection(
                *running.server.server_address,
                timeout=2,
            )
            connection.putrequest("GET", "/api/v1/capabilities")
            connection.putheader(
                "Authorization",
                f"Bearer {credential.bearer_token}",
            )
            connection.putheader("X-Agent-Rocko-Request-Id", request_id)
            connection.putheader(
                "X-Agent-Rocko-Timestamp-Ns",
                str(time.time_ns()),
            )
            for name, value in extra_headers:
                connection.putheader(name, value)
            connection.endheaders()
            response = connection.getresponse()
            result = response.status, json.loads(response.read())
            connection.close()
            return result

        for request_id, selector, first, second in (
            (
                "duplicate-range",
                "Range",
                "bytes=0-3",
                "bytes=4-7",
            ),
            (
                "duplicate-etag",
                "If-None-Match",
                '"first"',
                '"second"',
            ),
        ):
            status, payload = raw_request(
                request_id,
                ((selector, first), (selector, second)),
            )
            assert status == 400
            assert payload["error"]["code"] == (
                "ingress.duplicate_security_header"
            )

        status, payload = raw_request(
            "aggregate-headers",
            tuple(
                (f"X-Fill-{index:02d}", "x" * 1024)
                for index in range(64)
            ),
        )
        assert status == 431
        assert payload["error"]["code"] == "ingress.headers_too_large"


def test_remote_native_deadline_is_refreshed_after_full_verification(
    tmp_path,
    monkeypatch,
):
    artifacts = ProductArtifactStore(tmp_path / "deadline-artifacts")
    manifest = artifacts.put_bytes(
        b"RIFF" + bytes(range(64)),
        media_type="audio/wav",
        producer="served-ui-test",
    )
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "artifacts.content",
            "Serve one authorized artifact body.",
            routes=(
                ApplicationServiceRoute(
                    "GET", "/api/v1/artifacts/{artifact_id}/content"
                ),
            ),
            required_scopes=("system:read",),
        ),
        lambda _context, payload: dict(payload),
        lambda: ApplicationCapabilityStatus(
            "artifacts.content", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    events = []
    authority = RemoteIngressAuthority(
        tmp_path / "deadline-ingress.sqlite3",
        audit_sink=lambda event: events.append(dict(event)),
    )
    credential = authority.issue_credential(
        "deadline.client",
        "deadline-operator",
        ("system:read",),
    )

    def delayed_verify(_artifact_id, *, cancel_check=None):
        assert cancel_check is not None
        time.sleep(0.08)
        return manifest

    monkeypatch.setattr(artifacts, "verify", delayed_verify)
    with RunningServer(
        make_server(
            _driver(tmp_path),
            port=0,
            application_services=registry,
            artifact_store=artifacts,
            remote_ingress_authority=authority,
        )
    ) as running:
        status, body = running.request(
            "GET",
            f"/api/v1/artifacts/{manifest.artifact_id}/content",
            headers={
                "Authorization": f"Bearer {credential.bearer_token}",
                "X-Agent-Rocko-Request-Id": "deadline-after-verify",
                "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
                "X-Agent-Rocko-Timeout-Ms": "50",
                "Accept": "application/octet-stream",
            },
        )
        assert status == 504
        assert json.loads(body)["error"]["code"] == (
            "artifacts.delivery_cancelled"
        )

    completed = [
        event
        for event in events
        if event["event_type"] == "ingress.request.completed"
        and event["request_id"] == "deadline-after-verify"
    ]
    assert len(completed) == 1
    assert completed[0]["details"]["status"] == 504
    assert completed[0]["outcome"] == "failed"


@pytest.mark.parametrize("failure_stage", ("verify_storage", "stream_deleted"))
def test_native_artifact_failures_return_safe_accounted_responses(
    tmp_path,
    monkeypatch,
    failure_stage,
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    manifest = artifacts.put_bytes(
        b"RIFF" + bytes(range(64)),
        media_type="audio/wav",
        producer="served-ui-test",
    )
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "artifacts.content",
            "Serve one authorized artifact body.",
            routes=(
                ApplicationServiceRoute(
                    "GET", "/api/v1/artifacts/{artifact_id}/content"
                ),
            ),
            required_scopes=("system:read",),
        ),
        lambda _context, payload: dict(payload),
        lambda: ApplicationCapabilityStatus(
            "artifacts.content", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    if failure_stage == "verify_storage":

        def fail_verify(*_args, **_kwargs):
            raise sqlite3.OperationalError("private storage detail")

        monkeypatch.setattr(artifacts, "verify", fail_verify)
        expected_status = 500
        expected_code = "artifacts.integrity_failed"
        expected_outcome = "failed"
    else:

        def fail_stream(*_args, **_kwargs):
            raise KeyError("deleted between verify and stream")
            yield b""  # pragma: no cover - preserve generator shape

        monkeypatch.setattr(artifacts, "iter_verified_range", fail_stream)
        expected_status = 404
        expected_code = "artifacts.not_found"
        expected_outcome = "rejected"
    events = []

    with RunningServer(
        make_server(
            _driver(tmp_path),
            port=0,
            application_services=registry,
            artifact_store=artifacts,
            ui_session_audit_sink=lambda event: events.append(dict(event)),
        )
    ) as running:
        _session_body, _session, cookie, _set_cookie = _open_ui_session(running)
        status, body = running.request(
            "GET",
            f"/api/ui/v1/artifacts/{manifest.artifact_id}/content",
            headers={
                "Cookie": cookie,
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "no-cors",
                "Sec-Fetch-Dest": "audio",
            },
        )
        assert status == expected_status
        assert json.loads(body)["error"]["code"] == expected_code
        assert b"private" not in body
        assert b"deleted between" not in body

    completed = [
        event
        for event in events
        if event["event_type"] == "ui.request.completed"
        and event["request_id"].startswith("ui-native-")
    ]
    assert len(completed) == 1
    assert completed[0]["details"]["status"] == expected_status
    assert completed[0]["outcome"] == expected_outcome


def test_normal_remote_disconnect_is_finalized_after_the_body_write(tmp_path):
    events = []
    authority = RemoteIngressAuthority(
        tmp_path / "normal-disconnect.sqlite3",
        audit_sink=lambda event: events.append(dict(event)),
    )
    credential = authority.issue_credential(
        "normal.client",
        "normal-operator",
        ("capabilities:read",),
    )
    registry = build_application_service_registry()
    adapter = ApplicationServiceHttpAdapter(
        registry,
        authority,
        RemoteIngressBindPolicy(),
    )
    response = adapter.handle(
        ApplicationServiceHttpRequest(
            "GET",
            "/api/v1/capabilities",
            "",
            {
                "Authorization": f"Bearer {credential.bearer_token}",
                "X-Agent-Rocko-Request-Id": "normal-body-disconnect",
                "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
            },
            b"",
            "127.0.0.1",
        ),
        defer_completion=True,
    )
    server = make_server(
        _driver(tmp_path),
        port=0,
        application_services=registry,
        remote_ingress_authority=authority,
    )
    handler = server.RequestHandlerClass.__new__(server.RequestHandlerClass)
    sent_statuses = []
    handler.send_response = lambda status: sent_statuses.append(status)
    handler.send_header = lambda *_args: None
    handler.end_headers = lambda: None

    class DisconnectedWriter:
        @staticmethod
        def write(_body):
            raise ConnectionAbortedError("client disconnected")

        @staticmethod
        def flush():  # pragma: no cover - write always fails first
            raise AssertionError("flush must not follow a failed body write")

    handler.wfile = DisconnectedWriter()
    handler.close_connection = False
    try:
        handler._send_application_response(response)
    finally:
        server.server_close()

    assert sent_statuses == [200]
    assert handler.close_connection is True
    completed = [
        event
        for event in events
        if event["event_type"] == "ingress.request.completed"
        and event["request_id"] == "normal-body-disconnect"
    ]
    assert len(completed) == 1
    assert completed[0]["details"]["status"] == 499
    assert completed[0]["outcome"] == "disconnected"
    assert authority.cancel_active_requests() == 0


@pytest.mark.parametrize(
    ("exception_type", "expected_status", "expected_outcome"),
    (
        (socket.timeout, 200, "failed"),
        (ConnectionAbortedError, 499, "disconnected"),
    ),
)
def test_native_partial_transport_failure_is_single_response_and_exactly_accounted(
    tmp_path,
    exception_type,
    expected_status,
    expected_outcome,
):
    artifacts = ProductArtifactStore(tmp_path / "transport-artifacts")
    manifest = artifacts.put_bytes(
        b"RIFF" + bytes(range(64)),
        media_type="audio/wav",
        producer="served-ui-test",
    )
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "artifacts.content",
            "Serve one authorized artifact body.",
            routes=(
                ApplicationServiceRoute(
                    "GET", "/api/v1/artifacts/{artifact_id}/content"
                ),
            ),
            required_scopes=("system:read",),
        ),
        lambda _context, payload: dict(payload),
        lambda: ApplicationCapabilityStatus(
            "artifacts.content", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    events = []
    authority = RemoteIngressAuthority(
        tmp_path / f"transport-{exception_type.__name__}.sqlite3",
        audit_sink=lambda event: events.append(dict(event)),
    )
    credential = authority.issue_credential(
        "transport.client",
        "transport-operator",
        ("system:read",),
    )
    adapter = ApplicationServiceHttpAdapter(
        registry,
        authority,
        RemoteIngressBindPolicy(),
    )
    server = make_server(
        _driver(tmp_path),
        port=0,
        application_services=registry,
        artifact_store=artifacts,
        remote_ingress_authority=authority,
    )
    handler = server.RequestHandlerClass.__new__(server.RequestHandlerClass)
    path = f"/api/v1/artifacts/{manifest.artifact_id}/content"
    headers = Message()
    headers["Authorization"] = f"Bearer {credential.bearer_token}"
    headers["X-Agent-Rocko-Request-Id"] = (
        f"native-{exception_type.__name__}"
    )
    headers["X-Agent-Rocko-Timestamp-Ns"] = str(time.time_ns())
    headers["Accept"] = "application/octet-stream"
    handler.headers = headers
    handler.client_address = ("127.0.0.1", 12345)
    sent_statuses = []
    handler.send_response = lambda status: sent_statuses.append(status)
    handler.send_header = lambda *_args: None
    handler.end_headers = lambda: None

    class Connection:
        timeout = 30.0

        def gettimeout(self):
            return self.timeout

        def settimeout(self, value):
            self.timeout = value

    class FailingWriter:
        @staticmethod
        def write(_body):
            raise exception_type("transport failed")

        @staticmethod
        def flush():  # pragma: no cover - write always fails first
            raise AssertionError("flush must not follow a failed body write")

    handler.connection = Connection()
    handler.wfile = FailingWriter()
    handler.close_connection = False
    try:
        handler._send_product_artifact(
            urlsplit(path),
            adapter=adapter,
        )
    finally:
        server.server_close()

    assert sent_statuses == [200]
    completed = [
        event
        for event in events
        if event["event_type"] == "ingress.request.completed"
        and event["request_id"] == f"native-{exception_type.__name__}"
    ]
    assert len(completed) == 1
    assert completed[0]["details"]["status"] == expected_status
    assert completed[0]["outcome"] == expected_outcome
    assert authority.cancel_active_requests() == 0


@pytest.mark.parametrize(
    ("selector_headers", "expected_status"),
    (
        ({}, 200),
        ({"Range": "bytes=0-3"}, 206),
        ({"If-None-Match": "{etag}"}, 304),
    ),
)
def test_native_header_timeout_keeps_attempted_status_and_never_sends_json(
    tmp_path,
    selector_headers,
    expected_status,
):
    artifacts = ProductArtifactStore(tmp_path / f"header-timeout-{expected_status}")
    manifest = artifacts.put_bytes(
        b"RIFF" + bytes(range(64)),
        media_type="audio/wav",
        producer="served-ui-test",
    )
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "artifacts.content",
            "Serve one authorized artifact body.",
            routes=(
                ApplicationServiceRoute(
                    "GET", "/api/v1/artifacts/{artifact_id}/content"
                ),
            ),
            required_scopes=("system:read",),
        ),
        lambda _context, payload: dict(payload),
        lambda: ApplicationCapabilityStatus(
            "artifacts.content", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    events = []
    authority = RemoteIngressAuthority(
        tmp_path / f"header-timeout-{expected_status}.sqlite3",
        audit_sink=lambda event: events.append(dict(event)),
    )
    credential = authority.issue_credential(
        "header.client",
        "header-operator",
        ("system:read",),
    )
    adapter = ApplicationServiceHttpAdapter(
        registry,
        authority,
        RemoteIngressBindPolicy(),
    )
    server = make_server(
        _driver(tmp_path),
        port=0,
        application_services=registry,
        artifact_store=artifacts,
        remote_ingress_authority=authority,
    )
    handler = server.RequestHandlerClass.__new__(server.RequestHandlerClass)
    path = f"/api/v1/artifacts/{manifest.artifact_id}/content"
    headers = Message()
    headers["Authorization"] = f"Bearer {credential.bearer_token}"
    headers["X-Agent-Rocko-Request-Id"] = f"native-header-{expected_status}"
    headers["X-Agent-Rocko-Timestamp-Ns"] = str(time.time_ns())
    headers["Accept"] = "application/octet-stream"
    etag = f'"{manifest.sha256}"'
    for name, raw_value in selector_headers.items():
        headers[name] = raw_value.format(etag=etag)
    handler.headers = headers
    handler.client_address = ("127.0.0.1", 12345)
    sent_statuses = []
    handler.send_response = lambda status: sent_statuses.append(status)
    handler.send_header = lambda *_args: None

    def timeout_headers():
        raise socket.timeout("header transport timed out")

    handler.end_headers = timeout_headers

    class Connection:
        timeout = 30.0

        def gettimeout(self):
            return self.timeout

        def settimeout(self, value):
            self.timeout = value

    class UnexpectedWriter:
        @staticmethod
        def write(_body):  # pragma: no cover - header completion fails first
            raise AssertionError("body write must not follow failed headers")

        @staticmethod
        def flush():  # pragma: no cover - header completion fails first
            raise AssertionError("flush must not follow failed headers")

    handler.connection = Connection()
    handler.wfile = UnexpectedWriter()
    handler.close_connection = False
    try:
        handler._send_product_artifact(
            urlsplit(path),
            adapter=adapter,
        )
    finally:
        server.server_close()

    assert sent_statuses == [expected_status]
    completed = [
        event
        for event in events
        if event["event_type"] == "ingress.request.completed"
        and event["request_id"] == f"native-header-{expected_status}"
    ]
    assert len(completed) == 1
    assert completed[0]["details"]["status"] == expected_status
    assert completed[0]["outcome"] == "failed"
    assert authority.cancel_active_requests() == 0


def test_server_close_cancels_remote_compute_and_leaves_no_active_signal(tmp_path):
    started = threading.Event()
    cancellation_seen = threading.Event()
    allow_return = threading.Event()
    events = []
    authority = RemoteIngressAuthority(
        tmp_path / "shutdown-ingress.sqlite3",
        audit_sink=lambda event: events.append(dict(event)),
    )
    credential = authority.issue_credential(
        "shutdown.client",
        "shutdown-operator",
        ("system:read",),
    )
    registry = ApplicationServiceRegistry()

    def blocking_handler(context, _payload):
        started.set()
        assert context.cancel_event is not None
        assert context.cancel_event.wait(2)
        cancellation_seen.set()
        assert allow_return.wait(2)
        return {"cancelled": context.cancelled()}

    registry.register(
        ApplicationServiceDefinition(
            "system.read",
            "Block until server shutdown cancellation.",
            routes=(ApplicationServiceRoute("GET", "/api/v1/system/block"),),
            required_scopes=("system:read",),
        ),
        blocking_handler,
        lambda: ApplicationCapabilityStatus(
            "system.read", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    server = make_server(
        _driver(tmp_path),
        port=0,
        application_services=registry,
        remote_ingress_authority=authority,
    )
    with RunningServer(server) as running:
        request_finished = threading.Event()

        def request():
            try:
                running.request(
                    "GET",
                    "/api/v1/system/block",
                    headers={
                        "Authorization": f"Bearer {credential.bearer_token}",
                        "X-Agent-Rocko-Request-Id": "shutdown-active",
                        "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
                    },
                )
            except OSError:
                pass
            finally:
                request_finished.set()

        request_thread = threading.Thread(target=request, daemon=True)
        request_thread.start()
        assert started.wait(1)
        running.server.shutdown()
        assert cancellation_seen.wait(1)
        running.server.server_close()
        allow_return.set()
        assert request_finished.wait(2)
        request_thread.join(timeout=2)
        deadline = time.monotonic() + 1
        while authority.cancel_active_requests() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert authority.cancel_active_requests() == 0

    completed = [
        event
        for event in events
        if event["event_type"] == "ingress.request.completed"
        and event["request_id"] == "shutdown-active"
    ]
    assert len(completed) == 1
    assert completed[0]["details"]["status"] == 499
    assert completed[0]["outcome"] == "disconnected"


def test_shutdown_fails_closed_when_runtime_cleanup_fails(tmp_path):
    driver = _driver(tmp_path)

    def fail_cleanup():
        raise RuntimeError("sensitive cleanup detail")

    with RunningServer(
        make_server(driver, port=0, shutdown_callback=fail_cleanup)
    ) as running:
        _session_body, session, cookie, _set_cookie = _open_ui_session(running)
        status, body = running.request(
            "POST",
            "/api/ui/v1/system/shutdown",
            {"confirmation": "shutdown-agent-rocko"},
            headers=_ui_headers(
                running,
                "ui-shutdown-failed",
                cookie=cookie,
                csrf=session["csrf_token"],
                mutation=True,
            ),
        )
        assert status == 500
        assert json.loads(body)["error"]["code"] == "capability.internal_error"
        assert b"sensitive" not in body
        assert running.thread.is_alive()


def test_harness_uses_the_shared_ingress_for_chat_streaming_operations_and_control(
    tmp_path,
):
    driver = _driver(tmp_path)
    harness = HarnessRuntimeStub()
    session = _harness_session().as_dict()
    server = make_server(
        driver,
        port=0,
        harness_runtime=harness,
        harness_repository_root=tmp_path,
    )

    with RunningServer(server) as running:
        status, body = running.request("GET", "/health")
        assert status == 200
        assert json.loads(body)["harness"] == {"status": "enabled"}

        status, body = running.request(
            "POST",
            "/api/harness/chat",
            {
                "session": session,
                "request_id": "chat-1",
                "prompt": "hello",
                "stream": False,
            },
        )
        assert status == 200
        chat = json.loads(body)
        assert chat["result"]["content"] == "hello from harness"
        assert "messages" not in chat["context_receipt"]

        status, body = running.request(
            "POST",
            "/api/harness/chat",
            {
                "session": session,
                "request_id": "chat-2",
                "prompt": "stream this",
                "stream": True,
            },
        )
        assert status == 200
        stream_events = [
            json.loads(line.removeprefix("data: "))
            for line in body.decode().splitlines()
            if line.startswith("data: ")
        ]
        assert [event["type"] for event in stream_events] == [
            "content.delta",
            "content.delta",
            "response.completed",
        ]
        assert "".join(event.get("delta", "") for event in stream_events) == (
            "hello from harness"
        )

        status, body = running.request(
            "POST",
            "/api/harness/operations/repository-analysis",
            {
                "session": session,
                "operation_id": "operation-1",
                "request_id": "request-1",
                "objective": "Inspect the repository",
                "inspection_paths": ["src"],
                "start": True,
            },
        )
        assert status == 200
        assert json.loads(body)["status"] == "completed"
        operation_call = next(call for call in harness.calls if call[0] == "operation")
        assert operation_call[2]["repository_root"] == tmp_path.resolve()

        controls = (
            (
                "steer",
                {
                    "steer_id": "steer-1",
                    "instruction": "Focus on tests",
                },
            ),
            ("pause", {"pause_id": "pause-1"}),
            ("cancel", {"cancellation_id": "cancel-1"}),
        )
        for action, extra in controls:
            status, _ = running.request(
                "POST",
                f"/api/harness/operations/{action}",
                {"session": session, "operation_id": "operation-1", **extra},
            )
            assert status == 202


def test_harness_ingress_requires_fixed_repository_scope_and_ar_session(tmp_path):
    driver = _driver(tmp_path)
    harness = HarnessRuntimeStub()
    with pytest.raises(ValueError, match="harness_repository_root"):
        make_server(driver, port=0, harness_runtime=harness)

    with RunningServer(
        make_server(
            driver,
            port=0,
            harness_runtime=harness,
            harness_repository_root=tmp_path,
        )
    ) as running:
        status, body = running.request(
            "POST",
            "/api/harness/chat",
            {
                "session": _session().as_dict(),
                "request_id": "chat-1",
                "prompt": "hello",
            },
        )
        assert status == 400
        assert json.loads(body) == {"error": "invalid_harness_request"}


def test_harness_provider_failure_is_projected_without_private_detail(tmp_path):
    class FailingHarness(HarnessRuntimeStub):
        def chat(self, session, **kwargs):
            raise ModelProviderError(
                "transport_error", "private upstream failure detail"
            )

    with RunningServer(
        make_server(
            _driver(tmp_path),
            port=0,
            harness_runtime=FailingHarness(),
            harness_repository_root=tmp_path,
        )
    ) as running:
        status, body = running.request(
            "POST",
            "/api/harness/chat",
            {
                "session": _harness_session().as_dict(),
                "request_id": "chat-1",
                "prompt": "hello",
            },
        )
        assert status == 502
        assert json.loads(body) == {"error": "model_provider_unavailable"}
        assert b"private" not in body
