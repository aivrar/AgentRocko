"""Wave 8 regressions covering protocols, browser runtime, secret guard, live browser, preview, and connectors."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace
from unittest import mock

import pytest

from agent_rocko.acp_server import (
    ACP_JSONRPC_ERRORS,
    ACP_PROTOCOL_VERSION,
    AcpSessionRegistry,
    AgentRockoAcpServer,
)
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko import browser_isolated_runtime
from agent_rocko.browser_control import (
    BrowserControlRuntime,
    _PlaywrightSessionDriver,
    build_browser_control_application_service_binding,
)
from agent_rocko.browser_download import download_once
from agent_rocko.canvas_application_services import (
    CanvasLiveBrowserShutdownParticipant,
    build_canvas_application_service_bindings,
    close_canvas_live_browser,
)
from agent_rocko.canvas_authority import CanvasAuthority
from agent_rocko.canvas_preview import CanvasConflict
from agent_rocko.chat_secret_guard import detect_unvaulted_secret
from agent_rocko.connector_application_services import build_connector_manager
from agent_rocko.connectors.access_rules import ConnectorCaller, scoped_arguments
from agent_rocko.connectors.core import AuthTokens, ConnectorError, ConnectorPolicyError
from agent_rocko.connectors.providers import GmailAdapter, MicrosoftMailAdapter
from agent_rocko.headless_harness_api import HeadlessHarnessResponse
from agent_rocko import mcp_server as mcp
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.protocol_stdio import JsonLineWriter, compose_acp_stdio
from agent_rocko.server_access import ServerAccessManager
from agent_rocko.windows_live_browser import (
    WindowsLiveBrowserController,
    _attach_navigation_guards,
    _begin_invoke_if_alive,
    _is_blocked_navigation_uri,
    _is_local_control_host,
    validate_live_browser_url,
)

from .test_acp_server import _server as _acp_server
from .test_browser_control import _FakeDriver, _FakeFactory, _context as _browser_context, _runtime as _browser_runtime
from .test_canvas_managed_preview import publish_and_open, setup as preview_setup
from .test_connector_application_services import FakeGitHub, FakeGmail, INGRESS, TOKEN as GH_TOKEN


# ---------------------------------------------------------------------------
# 1. Frozen registry payloads in browser_control.py & browser_recipes.py
# ---------------------------------------------------------------------------

class _UploadRouteDriver(_FakeDriver):
    def __init__(self) -> None:
        super().__init__()
        self.uploads: list[dict] = []
        self.blocks: tuple[str, ...] = ()

    def upload(self, handle_key: str, files, *, timeout_ms: int):
        self.uploads.append({"handle_key": handle_key, "files": list(files), "timeout_ms": timeout_ms})
        return {"url": "https://example.com/", "refs_invalidated": False}

    def set_route_blocks(self, patterns):
        self.blocks = tuple(patterns)
        return {"route_blocks": list(self.blocks)}


class _UploadRouteFactory(_FakeFactory):
    def open_session(self, *, viewport, navigation_policy, device=None, record_video=False, startup_trace=None):
        driver = _UploadRouteDriver()
        self.drivers.append(driver)
        return driver


def test_frozen_registry_payloads_accepted_by_browser_upload_route_and_recipe_preview(tmp_path: Path) -> None:
    factory = _UploadRouteFactory()
    runtime = _browser_runtime(tmp_path, factory)
    registry = build_application_service_registry(
        (build_browser_control_application_service_binding(runtime),)
    )
    ctx = ApplicationServiceContext(
        "wave8-frozen",
        ApplicationPrincipal.internal("alice", ("browser:control", "artifacts:read")),
    )
    try:
        opened = registry.invoke("browser.control", ctx, {"action": "session.open"})
        assert opened.ok, opened.as_dict()
        session_id = opened.result["session_id"]

        snap = registry.invoke("browser.control", ctx, {"action": "snapshot", "session_id": session_id})
        assert snap.ok, snap.as_dict()
        ref = snap.result["nodes"][0]["ref"]

        art = runtime.artifact_store.put_bytes(
            b"hello upload",
            media_type="text/plain",
            producer="test",
            provenance={"principal_id": "alice"},
            metadata={},
        )
        uploaded = registry.invoke(
            "browser.control",
            ctx,
            {
                "action": "upload",
                "session_id": session_id,
                "ref": ref,
                "artifact_ids": [art.artifact_id],
                "file_names": ["note.txt"],
                "confirm": True,
            },
        )
        assert uploaded.ok, uploaded.as_dict()
        assert uploaded.result["uploaded"][0]["name"] == "note.txt"

        routed = registry.invoke(
            "browser.control",
            ctx,
            {
                "action": "route.set",
                "session_id": session_id,
                "block_hosts": ["ads.example.com", "*.tracker.test"],
            },
        )
        assert routed.ok, routed.as_dict()
        assert list(routed.result["route_blocks"]) == ["ads.example.com", "*.tracker.test"]

        har = runtime.artifact_store.put_bytes(
            json.dumps(
                {
                    "log": {
                        "entries": [
                            {"request": {"url": "https://example.com/search?q=old", "method": "GET"}}
                        ]
                    }
                }
            ).encode("utf-8"),
            media_type="application/json",
            producer="browser.control",
            metadata={"format": "har"},
        )
        derived = registry.invoke(
            "browser.control",
            ctx,
            {
                "action": "recipe.derive",
                "har_artifact_id": har.artifact_id,
                "title": "Search",
                "origin": "https://example.com",
            },
        )
        assert derived.ok, derived.as_dict()
        recipe_id = derived.result["artifact"]["artifact_id"]
        op_id = derived.result["recipe"]["operations"][0]["id"]

        preview = registry.invoke(
            "browser.control",
            ctx,
            {
                "action": "recipe.preview",
                "artifact_id": recipe_id,
                "operation_id": op_id,
                "inputs": {"q": "hello"},
            },
        )
        assert preview.ok, preview.as_dict()
        assert preview.result["url"] == "https://example.com/search?q=hello"
    finally:
        runtime.stop_all()


# ---------------------------------------------------------------------------
# 2. chat_secret_guard.py + ui/chat-token-vault.js alignment
# ---------------------------------------------------------------------------

def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def test_secret_guard_catches_json_unclosed_quotes_brackets_and_dedupes_urls() -> None:
    a20 = "Ab1Cd2Ef3Gh4Ij5Kl6Mn"
    openai_proj = "sk-proj-" + a20 + "_tail"
    custom = "Zq9Wx8Ec7Rv6Tb5Yn4Um"
    strong_pw = "Correct-Horse_Battery:Staple"
    db_base = "postgres://admin:" + "Secr3tPass!" + "@db.example.com:5432"
    db_full = db_base + "/mydb"

    cases = [
        (f'{{"api_key": "{custom}"}}', "labeled credential", custom),
        (f'{{"password": "{strong_pw}"}}', "labeled credential", strong_pw),
        (f'{{"access_token": "{custom}"}}', "labeled credential", custom),
        (f"{{'secret': '{custom}'}}", "labeled credential", custom),
        (f'{{"api_key":"short","password":"{custom}"}}', "labeled credential", custom),
        (f'token: "{custom}', "labeled credential", custom),
        (f'token: "{openai_proj} more text', "OpenAI API key", openai_proj),
        (f"token: ({openai_proj})", "OpenAI API key", openai_proj),
        (f"token: [{openai_proj}]", "OpenAI API key", openai_proj),
        (f'token: ("{openai_proj}")', "OpenAI API key", openai_proj),
        (f'{{"token": ["{openai_proj}"]}}', "OpenAI API key", openai_proj),
        (f"DB_PASSWORD={db_full}", "credentialed URL", db_base),
        (f'{{"password": "{db_full}"}}', "credentialed URL", db_base),
    ]
    for prompt, expected_label, expected_secret in cases:
        assert detect_unvaulted_secret(prompt) == expected_label, prompt
        assert detect_unvaulted_secret(prompt, (_sha(expected_secret),)) is None, prompt

    # Cross-check exact JS -> Python reviewed_secret_sha256 parity using node when available.
    node_bin = shutil.which("node")
    if node_bin:
        js_path = (
            Path(__file__).resolve().parents[2]
            / "src"
            / "agent_rocko"
            / "ui"
            / "chat-token-vault.js"
        ).as_uri()
        prompts = [prompt for prompt, _, _ in cases]
        script = (
            f"import {{detectChatSecrets}} from {json.dumps(js_path)};\n"
            f"const prompts = {json.dumps(prompts)};\n"
            "console.log(JSON.stringify(prompts.map(p => detectChatSecrets(p).map(r => r.token))));\n"
        )
        proc = subprocess.run(
            [node_bin, "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        token_lists = json.loads(proc.stdout)
        for prompt, tokens in zip(prompts, token_lists):
            assert tokens, f"JS missed secret in: {prompt}"
            digests = tuple(_sha(tok) for tok in tokens)
            assert detect_unvaulted_secret(prompt, digests) is None, (prompt, tokens)


# ---------------------------------------------------------------------------
# 3 & Defect #10. Windows Live Browser isolation & lifecycle
# ---------------------------------------------------------------------------

def test_windows_live_browser_nat64_frame_guard_disposed_form_and_single_cold_nav(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # NAT64 & IPv4-compatible IPv6 unwrapping
    for blocked_host in (
        "64:ff9b::127.0.0.1",
        "64:ff9b::0.0.0.0",
        "64:ff9b:1::1",
        "::127.0.0.1",
        "::ffff:127.0.0.1",
    ):
        assert _is_local_control_host(blocked_host) is True, blocked_host
        with pytest.raises(ValueError, match="control origin"):
            validate_live_browser_url(f"http://[{blocked_host}]:10190/")
        assert _is_blocked_navigation_uri(f"http://[{blocked_host}]:10190/") is True

    assert _is_local_control_host("64:ff9b::93.184.216.34") is False
    assert validate_live_browser_url("http://[64:ff9b::93.184.216.34]:10190/") == "http://[64:ff9b::93.184.216.34]:10190/"

    # FrameNavigationStarting guard attachment & subframe blocking
    class _EventSlot:
        def __init__(self) -> None:
            self.handlers = []

        def __iadd__(self, fn):
            self.handlers.append(fn)
            return self

    core = SimpleNamespace(NavigationStarting=_EventSlot(), FrameNavigationStarting=_EventSlot())
    top_urls: list[str] = []

    def on_top(_s, args) -> None:
        if _is_blocked_navigation_uri(args.Uri):
            args.Cancel = True
            return
        top_urls.append(args.Uri)

    def on_frame(_s, args) -> None:
        if _is_blocked_navigation_uri(args.Uri):
            args.Cancel = True

    _attach_navigation_guards(core, on_top, on_frame)
    assert len(core.NavigationStarting.handlers) == 1
    assert len(core.FrameNavigationStarting.handlers) == 1

    for blocked_iframe in ("http://127.0.0.1:10190/api/ui/session", "file:///C:/Windows/win.ini"):
        ev = SimpleNamespace(Uri=blocked_iframe, Cancel=False)
        core.FrameNavigationStarting.handlers[0](core, ev)
        assert ev.Cancel is True
    ok_iframe = SimpleNamespace(Uri="https://example.com/embed", Cancel=False)
    core.FrameNavigationStarting.handlers[0](core, ok_iframe)
    assert ok_iframe.Cancel is False and top_urls == []

    # Disposed / uncreated form guard before BeginInvoke
    for form in (
        SimpleNamespace(IsDisposed=True, Disposing=False, IsHandleCreated=True, BeginInvoke=lambda a: None),
        SimpleNamespace(IsDisposed=False, Disposing=True, IsHandleCreated=True, BeginInvoke=lambda a: None),
        SimpleNamespace(IsDisposed=False, Disposing=False, IsHandleCreated=False, BeginInvoke=lambda a: None),
    ):
        with pytest.raises(RuntimeError, match="closed"):
            _begin_invoke_if_alive(form, lambda: None)

    invoked = []
    alive_form = SimpleNamespace(
        IsDisposed=False, Disposing=False, IsHandleCreated=True, BeginInvoke=invoked.append
    )
    _begin_invoke_if_alive(alive_form, "action-ok")
    assert invoked == ["action-ok"]

    # Avoid duplicate cold-open navigation in open_url
    spawned_cmds: list[list[str]] = []
    ipc_calls: list[dict] = []

    class _FakeProc:
        def __init__(self) -> None:
            self.stdin = io.StringIO()
            self.stdout = io.StringIO('{"event":"ready","pid":123}\n')
            self.stderr = None

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    fake_py = tmp_path / "python.exe"
    fake_py.write_bytes(b"")
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: (spawned_cmds.append(list(cmd)), _FakeProc())[1])

    ctrl = WindowsLiveBrowserController(
        windows_python=str(fake_py),
        profile_dir=str(tmp_path / "prof"),
        control_ports=(18190,),
    )
    monkeypatch.setattr(
        ctrl,
        "_call",
        lambda payload: (ipc_calls.append(dict(payload)), {"url": payload.get("url", ""), "title": "OK"})[1],
    )
    opened = ctrl.open_url("https://example.com/start")
    assert opened["open"] is True
    assert "--url" not in spawned_cmds[0], "cold open must not pass --url AND send navigate"
    assert "--control-port" in spawned_cmds[0] and "18190" in spawned_cmds[0]
    assert ipc_calls == [{"action": "navigate", "url": "https://example.com/start"}]
    ctrl._terminate_proc()

    # Bound control_ports & clean shutdown hook in canvas_application_services
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3")
    bindings = build_canvas_application_service_bindings(authority, control_ports=(18190,))
    by_id = {b.capability_id: b for b in bindings}
    ui_ctx = ApplicationServiceContext(
        "live-ui",
        ApplicationPrincipal("first-party-ui:op", "http", ("canvases:manage", "canvases:read"), True, False),
    )
    with pytest.raises(ApplicationServiceError) as blocked_port:
        by_id["canvases.manage"].handler(
            ui_ctx, {"action": "live_browser.open", "url": "http://127.0.0.1:18190/"}
        )
    assert blocked_port.value.status == 400

    # Inject a fake controller to verify shutdown participant closes it cleanly
    closed_flag = []
    fake_ctrl = SimpleNamespace(
        status=lambda: {"open": True},
        close=lambda: (closed_flag.append(True), {"closed": True, "clean": True})[1],
    )
    bound_with_ctrl = build_canvas_application_service_bindings(authority, live_browser=fake_ctrl)
    assert CanvasLiveBrowserShutdownParticipant(bound_with_ctrl).stop() == {"closed": True, "clean": True}
    assert closed_flag == [True]
    # Second close is a clean no-op
    assert close_canvas_live_browser(bound_with_ctrl) == {"closed": True, "clean": True}
    assert closed_flag == [True]


# ---------------------------------------------------------------------------
# 4. connectors/access_rules.py: Telegram ack_updates_through
# ---------------------------------------------------------------------------

def test_telegram_ack_updates_through_blocked_for_non_local_ui_even_with_empty_chats() -> None:
    connection = {
        "policy": {
            "agent_access": {
                "principals": ["capsule/rocko"],
                "telegram_chats": [],
            }
        }
    }
    with pytest.raises(ConnectorPolicyError, match="account-wide"):
        scoped_arguments(
            connection,
            ConnectorCaller("capsule/rocko", local_ui=False),
            "telegram",
            "ack_updates_through",
            "write",
            {"update_id": 42},
        )
    # Trusted local UI operator may still acknowledge updates.
    allowed = scoped_arguments(
        connection,
        ConnectorCaller("first-party-ui:op", local_ui=True),
        "telegram",
        "ack_updates_through",
        "write",
        {"update_id": 42},
    )
    assert allowed == {"update_id": 42}


# ---------------------------------------------------------------------------
# 5. connectors/runtime.py: scope validation, reuse preservation, cancel fence
# ---------------------------------------------------------------------------

def test_connect_with_token_validates_scopes_and_preserves_reused_account_on_late_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = build_connector_manager(tmp_path / "state", ingress_origin=INGRESS)
    manager.adapters = {**manager.adapters, "github": FakeGitHub(), "gmail": FakeGmail()}
    try:
        # Unsupported scopes rejected before creating any connection.
        with pytest.raises(ConnectorError, match="Unsupported scopes"):
            manager.connect_with_token("github", GH_TOKEN, scopes=["repo", "read:user"])
        with pytest.raises(ConnectorError, match="Unsupported scopes"):
            manager.connect_with_token("gmail", "tok-1", scopes=["https://mail.google.com/"])
        assert manager.store.list_connections("github") == []

        # Valid Gmail scope passes.
        gmail_conn = manager.connect_with_token(
            "gmail", "tok-1", scopes=["https://www.googleapis.com/auth/gmail.readonly"]
        )
        assert gmail_conn["status"] == "ready"

        # Establish a healthy GitHub connection with refresh token.
        existing = manager.connect_with_token("github", GH_TOKEN, refresh_token="old-refresh")
        existing_full = manager.store.get_connection(existing["id"], include_refs=True)
        assert existing_full["status"] == "ready"

        # Case A: _save_tokens fails on refresh write during rotation -> existing stays ready with original tokens!
        real_set = manager._set_secret

        def fail_refresh(ref: str, value: str) -> None:
            if ref == existing_full["refresh_ref"]:
                raise OSError("vault refresh write failed")
            real_set(ref, value)

        monkeypatch.setattr(manager, "_set_secret", fail_refresh)
        with pytest.raises(OSError, match="vault refresh write failed"):
            manager.connect_with_token("github", GH_TOKEN, refresh_token="new-refresh")
        monkeypatch.setattr(manager, "_set_secret", real_set)

        after_save_fail = manager.store.get_connection(existing["id"], include_refs=True)
        assert after_save_fail["status"] == "ready"
        assert manager._get_secret(after_save_fail["access_ref"]) == GH_TOKEN
        assert manager._get_secret(after_save_fail["refresh_ref"]) == "old-refresh"

        # Case B: _mark_ready fails during rotation -> existing stays ready with original tokens!
        monkeypatch.setattr(manager, "_mark_ready", mock.Mock(side_effect=RuntimeError("db write failed")))
        with pytest.raises(RuntimeError, match="db write failed"):
            manager.connect_with_token("github", GH_TOKEN, refresh_token="rotated-refresh")

        after_ready_fail = manager.store.get_connection(existing["id"], include_refs=True)
        assert after_ready_fail["status"] == "ready"
        assert manager._get_secret(after_ready_fail["access_ref"]) == GH_TOKEN
        assert manager._get_secret(after_ready_fail["refresh_ref"]) == "old-refresh"
    finally:
        manager.close()


def test_complete_tokens_honors_cancellation_and_never_marks_reused_account_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = build_connector_manager(tmp_path / "state", ingress_origin=INGRESS)
    gmail = FakeGmail()
    manager.adapters = {**manager.adapters, "gmail": gmail}
    try:
        manager.configure_provider("gmail", "client-id", client_secret="client-secret")
        existing = manager.connect_with_token("gmail", "original-access", refresh_token="original-refresh")
        existing_full = manager.store.get_connection(existing["id"], include_refs=True)

        # Case 1: flow cancelled while identity() is in flight -> must not touch existing account.
        flow_public = manager.begin_authorization("gmail")
        flow = manager._flows[flow_public["id"]]
        orig_identity = gmail.identity

        def cancel_during_identity(access_token: str):
            manager.cancel_flow(flow.id)
            return orig_identity(access_token)

        monkeypatch.setattr(gmail, "identity", cancel_during_identity)
        manager._complete_tokens(flow, AuthTokens("late-access", "late-refresh", expires_in=3600))
        assert flow.status == "cancelled"
        assert manager._get_secret(existing_full["access_ref"]) == "original-access"
        assert manager._get_secret(existing_full["refresh_ref"]) == "original-refresh"
        assert manager.store.get_connection(existing["id"])["status"] == "ready"

        # Case 2: _mark_ready fails during OAuth rotation -> _fail_flow must not mark existing as error!
        monkeypatch.setattr(gmail, "identity", orig_identity)
        flow2_public = manager.begin_authorization("gmail")
        flow2 = manager._flows[flow2_public["id"]]
        monkeypatch.setattr(manager, "_mark_ready", mock.Mock(side_effect=RuntimeError("ready failed")))
        with pytest.raises(RuntimeError, match="ready failed"):
            manager._complete_tokens(flow2, AuthTokens("new-access", "new-refresh", expires_in=3600))
        manager._fail_flow(flow2.id, "ready failed")
        assert flow2.status == "error"
        assert flow2.connection_id != existing["id"]
        assert manager.store.get_connection(existing["id"])["status"] == "ready"
        assert manager._get_secret(existing_full["access_ref"]) == "original-access"
        assert manager._get_secret(existing_full["refresh_ref"]) == "original-refresh"
    finally:
        manager.close()


# ---------------------------------------------------------------------------
# 6. canvas_preview.py: lock ordering, stage readiness, closing_failed state
# ---------------------------------------------------------------------------

def test_canvas_preview_rejects_unready_and_closing_failed_and_locks_interact(tmp_path: Path) -> None:
    values, identity = publish_and_open(tmp_path)
    _, _, _, context, browser, previews, services, _, factory = values
    selected = next(iter(previews._sessions.values()))
    try:
        # Unready preview raises CanvasConflict in view() and interact().
        selected.stage = "opening_app"
        with pytest.raises(CanvasConflict):
            previews.view(context, identity["canvas_id"], identity["artifact_id"], identity["preview_id"])
        with pytest.raises(CanvasConflict):
            previews.interact(
                context,
                {**identity, "interaction": "click", "ref": "ref-1"},
            )
        selected.stage = "ready"

        # Concurrent close while interact() waits on selected.lock must raise CanvasConflict, not hit browser.action.
        entered_lock = threading.Event()
        interact_exc: list[BaseException] = []

        def hold_and_close() -> None:
            with selected.lock:
                entered_lock.set()
                time.sleep(0.05)
                previews._close(selected)

        closer = threading.Thread(target=hold_and_close)
        closer.start()
        assert entered_lock.wait(2)
        try:
            previews.interact(context, {**identity, "interaction": "click", "ref": "ref-1"})
        except BaseException as exc:
            interact_exc.append(exc)
        closer.join(timeout=5)
        assert interact_exc and isinstance(interact_exc[0], CanvasConflict)
        assert len(factory.drivers[0].actions) == 0
    finally:
        previews.stop_all()
        browser.stop_all()


def test_canvas_preview_failed_close_sets_closing_failed_and_never_reports_starting(tmp_path: Path) -> None:
    values, identity = publish_and_open(tmp_path)
    _, _, _, context, browser, previews, services, _, factory = values
    selected = next(iter(previews._sessions.values()))
    factory.drivers[0].close_clean = False
    try:
        result = services.invoke("canvases.manage", context, {"action": "preview.close", **identity})
        assert result.status == 502
        assert selected.stage == "closing_failed"
        assert previews._summary(selected)["state"] == "closed"
        lookup = previews.lookup(context, identity["canvas_id"], identity["artifact_id"])
        assert lookup["state"] == "closed"
        with pytest.raises(CanvasConflict):
            previews.view(context, identity["canvas_id"], identity["artifact_id"], identity["preview_id"])
        with pytest.raises(CanvasConflict):
            previews.interact(context, {**identity, "interaction": "click", "ref": "ref-1"})
    finally:
        for orphan in browser._orphans.values():
            orphan.browser_closed_cleanly = True
        assert browser.stop_all()["clean"]
        assert previews.stop_all()["clean"]


# ---------------------------------------------------------------------------
# 7. connectors/providers.py: Gmail/Outlook message_id & Graph $search next_link
# ---------------------------------------------------------------------------

def test_mail_adapters_reject_dot_and_slash_message_ids_and_send_consistency_header() -> None:
    gmail = GmailAdapter()
    outlook = MicrosoftMailAdapter()
    gmail_calls: list[tuple] = []
    outlook_calls: list[tuple] = []
    gmail.api.request = lambda method, url, **kw: (gmail_calls.append((method, url, kw)), (200, {"id": "ok"}, {}))[1]
    outlook.api.request = lambda method, url, **kw: (
        outlook_calls.append((method, url, kw)),
        (200, {"value": [], "id": "ok", "body": {"contentType": "Text", "content": ""}}, {}),
    )[1]

    for bad_id in ("", " ", ".", "..", "../profile", "a/b", "a\\b", "%2e%2e", "%2e", "a%2fb", None):
        with pytest.raises(ConnectorError):
            gmail.execute("get_message", "tok", {"message_id": bad_id})
        with pytest.raises(ConnectorError):
            outlook.execute("get_message", "tok", {"message_id": bad_id})
    assert gmail_calls == [] and outlook_calls == []

    # Valid IDs (including containing a non-traversal dot) succeed.
    gmail.execute("get_message", "tok", {"message_id": "msg.123"})
    outlook.execute("get_message", "tok", {"message_id": "AAMkAGI2.1="})
    assert len(gmail_calls) == 1 and len(outlook_calls) == 1

    # Outlook search_messages continuation with $search= includes ConsistencyLevel: eventual.
    outlook_calls.clear()
    outlook.execute(
        "search_messages",
        "tok",
        {"next_link": "https://graph.microsoft.com/v1.0/me/messages?$top=20&$search=%22invoice%22&$skiptoken=abc"},
    )
    assert outlook_calls[-1][2]["headers"].get("ConsistencyLevel") == "eventual"

    outlook.execute(
        "search_messages",
        "tok",
        {"next_link": "https://graph.microsoft.com/v1.0/me/messages?$top=20&%24search=%22invoice%22&$skiptoken=abc"},
    )
    assert outlook_calls[-1][2]["headers"].get("ConsistencyLevel") == "eventual"

    outlook.execute(
        "search_messages",
        "tok",
        {"next_link": "https://graph.microsoft.com/v1.0/me/messages?$top=20&$skip=20"},
    )
    assert "ConsistencyLevel" not in outlook_calls[-1][2]["headers"]


# ---------------------------------------------------------------------------
# 8. browser_download.py & BrowserControlRuntime.download watchdog buffer
# ---------------------------------------------------------------------------

class _FakeCdp:
    def __init__(self, *, send_handler=None) -> None:
        self.listeners: dict[str, list] = {}
        self.detached = False
        self.calls: list[tuple[str, dict]] = []
        self._send_handler = send_handler

    def on(self, event: str, fn) -> None:
        self.listeners.setdefault(event, []).append(fn)

    def remove_listener(self, event: str, fn) -> None:
        if event in self.listeners and fn in self.listeners[event]:
            self.listeners[event].remove(fn)

    def emit(self, event: str, payload: dict) -> None:
        for fn in list(self.listeners.get(event, ())):
            fn(payload)

    def send(self, method: str, params: dict | None = None):
        self.calls.append((method, dict(params or {})))
        if self._send_handler:
            return self._send_handler(method, params or {})
        return {}

    def detach(self) -> None:
        self.detached = True


def test_download_once_detaches_control_ignores_missing_guid_and_isolates_cancel_errors(tmp_path: Path) -> None:
    # 1) Control session is detached even if context.new_cdp_session(page) fails.
    control_1 = _FakeCdp()
    browser_1 = SimpleNamespace(new_browser_cdp_session=lambda: control_1)
    context_1 = SimpleNamespace(new_cdp_session=mock.Mock(side_effect=RuntimeError("target failed")), close=mock.Mock())
    with pytest.raises(RuntimeError, match="target failed"):
        download_once(browser_1, context_1, SimpleNamespace(), lambda ms: None, max_bytes=1024, timeout_ms=200, temp_dir=tmp_path)
    assert control_1.detached is True

    # 2) Missing guid on downloadProgress before downloadWillBegin does not crash with Path / None,
    #    and cancel(guid) errors in finally do not close the context when setDownloadBehavior(deny) succeeded.
    guid = "12345678-1234-1234-1234-1234567890ab"
    download_dir_box: list[str] = []

    def send_handler(method: str, params: dict):
        if method == "Browser.setDownloadBehavior" and params.get("behavior") == "allowAndName":
            download_dir_box.append(params["downloadPath"])
        if method == "Browser.cancelDownload":
            raise RuntimeError("Unknown download guid")
        return {}

    control_2 = _FakeCdp(send_handler=send_handler)
    target_2 = _FakeCdp(send_handler=lambda m, p: {"targetInfo": {"browserContextId": "ctx-1"}})
    browser_2 = SimpleNamespace(new_browser_cdp_session=lambda: control_2)
    context_2 = SimpleNamespace(new_cdp_session=lambda page: target_2, close=mock.Mock())

    def click(_ms: int) -> None:
        # Malformed event with no guid before any download began must be ignored.
        control_2.emit("Browser.downloadProgress", {"state": "completed"})
        # Start a real download and leave an extra active guid that fails on cancel.
        control_2.emit("Browser.downloadWillBegin", {"guid": guid, "suggestedFilename": "ok.txt"})
        Path(download_dir_box[0], guid).write_bytes(b"hello")
        # Leave another guid in active by simulating cancel failure on a second download.
        control_2.emit("Browser.downloadProgress", {"guid": guid, "state": "completed"})

    page_2 = SimpleNamespace(wait_for_timeout=lambda ms: None)
    result = download_once(browser_2, context_2, page_2, click, max_bytes=1024, timeout_ms=500, temp_dir=tmp_path)
    assert result == {"content": b"hello", "filename": "ok.txt"}
    assert context_2.close.call_count == 0
    assert control_2.detached and target_2.detached

    # 3) Cancel error during timeout cleanup still does NOT close context when deny succeeded.
    control_3 = _FakeCdp(send_handler=send_handler)
    target_3 = _FakeCdp(send_handler=lambda m, p: {"targetInfo": {"browserContextId": "ctx-1"}})
    browser_3 = SimpleNamespace(new_browser_cdp_session=lambda: control_3)
    context_3 = SimpleNamespace(new_cdp_session=lambda page: target_3, close=mock.Mock())
    with pytest.raises(TimeoutError):
        download_once(
            browser_3,
            context_3,
            SimpleNamespace(wait_for_timeout=lambda ms: time.sleep(0.01)),
            lambda _ms: control_3.emit("Browser.downloadWillBegin", {"guid": guid, "suggestedFilename": "slow.bin"}),
            max_bytes=1024,
            timeout_ms=30,
            temp_dir=tmp_path,
        )
    assert context_3.close.call_count == 0

    # 4) Failure of setDownloadBehavior("deny") DOES close context.
    def fail_deny(method: str, params: dict):
        if method == "Browser.setDownloadBehavior" and params.get("behavior") == "deny":
            raise RuntimeError("deny failed")
        return {}

    control_4 = _FakeCdp(send_handler=fail_deny)
    target_4 = _FakeCdp(send_handler=lambda m, p: {"targetInfo": {"browserContextId": "ctx-1"}})
    context_4 = SimpleNamespace(new_cdp_session=lambda page: target_4, close=mock.Mock())
    with pytest.raises(TimeoutError):
        download_once(
            SimpleNamespace(new_browser_cdp_session=lambda: control_4),
            context_4,
            SimpleNamespace(wait_for_timeout=lambda ms: time.sleep(0.01)),
            lambda _ms: None,
            max_bytes=1024,
            timeout_ms=20,
            temp_dir=tmp_path,
        )
    assert context_4.close.call_count == 1


def test_browser_control_download_leaves_watchdog_buffer() -> None:
    runtime = object.__new__(BrowserControlRuntime)
    submitted: list[dict] = []
    runtime._submit = lambda ctx, sid, op, payload, *, timeout_seconds: (
        submitted.append({"payload": payload, "timeout_seconds": timeout_seconds}),
        {"content": b"ok", "filename": "a.bin"},
    )[1]
    runtime._store_export = lambda ctx, content, **kw: {"artifact_id": "sha256:" + "0" * 64}
    ctx = SimpleNamespace(principal=SimpleNamespace(principal_id="alice"))
    runtime.download(ctx, session_id="s1", reference="ref-1", max_bytes=1024, timeout_seconds=10)
    assert submitted[0]["timeout_seconds"] == 10
    assert submitted[0]["payload"]["timeout_ms"] == 8500


# ---------------------------------------------------------------------------
# 9. Isolated ffmpeg in export_video & normalized is_loaded_from_here
# ---------------------------------------------------------------------------

def test_export_video_uses_isolated_ffmpeg_and_is_loaded_from_here_normalizes_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_ffmpeg = str(tmp_path / "isolated-ffmpeg.exe")
    driver = object.__new__(_PlaywrightSessionDriver)
    driver.backend_id = "playwright"
    driver._record_video = True
    driver._viewport = (1280, 720)
    driver._isolated_ffmpeg = fake_ffmpeg
    driver._video_dir = tmp_path / "video"
    driver._video_dir.mkdir()
    driver._allowing_new_page = False

    class _FakeVideo:
        def save_as(self, dst: str) -> None:
            Path(dst).write_bytes(b"WEBM-DATA")

        def delete(self) -> None:
            pass

    class _FakePage:
        def __init__(self) -> None:
            self.video = _FakeVideo()

        def close(self) -> None:
            pass

    driver._page = _FakePage()
    driver._context = SimpleNamespace(new_page=lambda: _FakePage())
    driver._attach_page_listeners = lambda p: None

    monkeypatch.setattr(shutil, "which", lambda name: None)
    ran_cmd: list[list[str]] = []

    def fake_run(cmd, **kw):
        ran_cmd.append(list(cmd))
        Path(cmd[-1]).write_bytes(b"MP4-DATA")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    exported = driver.export_video(format="mp4", timeout_ms=10_000)
    assert exported["format"] == "mp4"
    assert exported["bytes"] == b"MP4-DATA"
    assert ran_cmd[0][0] == fake_ffmpeg

    # Path normalization in browser_isolated_runtime.is_loaded_from_here()
    site = tmp_path / "Site-Packages"
    sibling = tmp_path / "Site-Packages-Other"
    origin = site / "playwright" / "__init__.py"
    sibling_origin = sibling / "playwright" / "__init__.py"
    monkeypatch.setattr(browser_isolated_runtime, "_appended_site", str(site).replace("\\", "/"))
    assert browser_isolated_runtime.is_loaded_from_here(str(origin)) is True
    if os.name == "nt":
        assert browser_isolated_runtime.is_loaded_from_here(str(origin).lower()) is True
        assert browser_isolated_runtime.is_loaded_from_here(str(origin).upper()) is True
    assert browser_isolated_runtime.is_loaded_from_here(str(sibling_origin)) is False
    assert browser_isolated_runtime.is_loaded_from_here(None) is False


# ---------------------------------------------------------------------------
# 10. ACP log OSError, MCP 2x amplification, protocol_stdio cleanup, server_access CA
# ---------------------------------------------------------------------------

def test_acp_emit_log_oserror_does_not_crash_internal_error_reply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, _registry, _runtime, _worker, _emitted = _acp_server(tmp_path)
    op_log = OperationDebugLog(tmp_path / "acp-logs")
    server.operation_log = op_log
    monkeypatch.setattr(op_log, "emit", mock.Mock(side_effect=OSError("disk full")))
    monkeypatch.setattr(server, "_initialize", mock.Mock(side_effect=RuntimeError("boom")))

    raw = server.handle_json(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 99,
                "method": "initialize",
                "params": {"protocolVersion": ACP_PROTOCOL_VERSION},
            }
        )
    )
    assert raw is not None
    reply = json.loads(raw)
    assert reply["id"] == 99
    assert reply["error"]["code"] == ACP_JSONRPC_ERRORS["internal_error"]


def test_mcp_avoids_2x_response_amplification_while_keeping_small_responses_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = object.__new__(mcp.AgentRockoMcpServer)
    server.api = mock.MagicMock()
    server.api.authority.caller_id = "test-caller"
    server.api.authority.allowed_methods = ("agent_graph.list",)
    server.api.authority_resolver = None
    server.operation_log = None
    server._protocol_version = "2025-11-25"
    server._client_name = "test"
    server._lock = threading.RLock()

    monkeypatch.setattr(mcp, "MAX_MCP_RESPONSE_BYTES", 4096)

    # Large valid bounded payload (~70% of wire cap): would blow past 4096 if duplicated in content[0].text.
    large_payload = {"capsules": [{"id": f"c-{i}", "note": "x" * 80} for i in range(25)]}
    server.api.handle.return_value = HeadlessHarnessResponse(1, "req-1", True, large_payload, None, None)
    raw = server.handle_json(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "ar.agent_graph.list", "arguments": {}},
            }
        )
    )
    assert len(raw) <= 4096
    parsed = json.loads(raw)
    assert "result" in parsed and parsed["result"]["isError"] is False
    assert parsed["result"]["structuredContent"] == large_payload
    summary = json.loads(parsed["result"]["content"][0]["text"])
    assert summary["truncated"] is True

    # Small normal payload keeps full canonical JSON in content[0].text.
    small_payload = {"capsules": [{"id": "c-1"}]}
    server.api.handle.return_value = HeadlessHarnessResponse(1, "req-2", True, small_payload, None, None)
    raw_small = server.handle_json(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "ar.agent_graph.list", "arguments": {}},
            }
        )
    )
    parsed_small = json.loads(raw_small)
    assert json.loads(parsed_small["result"]["content"][0]["text"]) == small_payload


def test_compose_acp_stdio_cleans_up_lifecycle_sqlite_on_startup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_rocko.protocol_stdio as ps

    state_root = tmp_path / "state"
    log_root = tmp_path / "logs"
    monkeypatch.setenv("AR_STATE_ROOT", str(state_root))
    monkeypatch.setenv("AR_LOG_ROOT", str(log_root))
    monkeypatch.setattr(
        ps,
        "model_harness_from_environment",
        mock.Mock(side_effect=RuntimeError("startup exploded")),
    )
    writer = JsonLineWriter(io.BytesIO(), max_message_bytes=4096)
    with pytest.raises(RuntimeError, match="startup exploded"):
        compose_acp_stdio(writer)
    lifecycle_dir = state_root / "lifecycle"
    leftovers = list(lifecycle_dir.glob("acp-stdio-*.sqlite3*")) if lifecycle_dir.exists() else []
    assert leftovers == []


def test_server_access_windows_command_requires_regular_network_ca(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WSL_DISTRO_NAME", "linbox-Agent_Rocko")
    manager = ServerAccessManager(tmp_path)
    manager.config = {"enabled": False, "listen_address": "192.168.1.20", "public_host": "192.168.1.20"}

    # Missing CA raises clear ValueError instead of FileNotFoundError.
    with pytest.raises(ValueError, match="Enable HTTPS network access first to generate the network CA"):
        manager.windows_command()

    # Symlink CA is also rejected (when symlinks are supported on this host).
    target = tmp_path / "other.pem"
    target.write_bytes(b"CERT")
    ca = manager.root / "network-ca.pem"
    ca.parent.mkdir(parents=True, exist_ok=True)
    try:
        ca.symlink_to(target)
    except OSError:
        pass
    else:
        with pytest.raises(ValueError, match="Enable HTTPS network access first to generate the network CA"):
            manager.windows_command()
