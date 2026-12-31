"""TQ connector transfer: vaulted tokens, operator-owned accounts, typed invoke."""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.connector_application_services import (
    CONNECTOR_EFFECT_ACTIONS,
    CONNECTOR_OAUTH_CALLBACK_PATH,
    CONNECTOR_OPERATIONS,
    CONNECTOR_READ_ACTIONS,
    build_connector_invoke_binding,
    build_connector_manage_binding,
    build_connector_manager,
)
from agent_rocko.connectors.core import AuthTokens, ConnectorAuthError
from agent_rocko.connectors.providers import CONNECTOR_TOOL_EFFECTS, GitHubAdapter, GmailAdapter

TOKEN = "ghp_" + "S" * 36
INGRESS = "http://127.0.0.1:10190"


class FakeGitHub(GitHubAdapter):
    def __init__(self):
        super().__init__()
        self.calls = []

    def identity(self, access_token):
        assert access_token == TOKEN
        return {"external_subject": "42", "display_name": "Octo Cat", "account_label": "octo",
                "metadata": {"login": "octo"}}

    def execute(self, operation, access_token, args):
        assert access_token == TOKEN
        self.calls.append((operation, dict(args)))
        return {"operation": operation, "echo": dict(args)}


class FakeGmail(GmailAdapter):
    def __init__(self):
        super().__init__()
        self.exchanged = []

    def exchange_code(self, registration, code, redirect_uri, verifier, client_secret):
        self.exchanged.append((code, redirect_uri, client_secret))
        return AuthTokens("gmail-access-" + "x" * 20, "gmail-refresh-" + "y" * 20,
                          expires_in=3600, scopes=list(registration.get("requested_scopes") or []))

    def identity(self, access_token):
        return {"external_subject": "g-1", "display_name": "Mail User", "account_label": "me@example.com"}


def _ui(name="op"):
    principal = ApplicationPrincipal("first-party-ui:owner-" + "a" * 32, "http", ("connectors:manage",), True, False)
    return ApplicationServiceContext(f"connectors-{name}", principal)


def _model(name="call"):
    return ApplicationServiceContext(f"connectors-{name}", ApplicationPrincipal.internal("orchestrator", ("connectors:invoke",)))


def _access():
    return {"principals": ["orchestrator"], "github_repositories": ["o/r", "fixture/fixture"]}


def _allow(manager, connection_id):
    manager.set_policy(connection_id, {"agent_access": _access()})


@pytest.fixture
def setup(tmp_path):
    manager = build_connector_manager(tmp_path / "state", ingress_origin=INGRESS)
    github, gmail = FakeGitHub(), FakeGmail()
    manager.adapters = {**manager.adapters, "github": github, "gmail": gmail}
    return tmp_path, manager, github, gmail, build_connector_manage_binding(manager), build_connector_invoke_binding(manager)


def _all_bytes(root: Path) -> bytes:
    return b"".join(path.read_bytes() for path in root.rglob("*") if path.is_file())


def test_operation_catalog_preserves_donor_effects_and_retires_workspace_publisher():
    assert "github.publish_workspace_changes" not in CONNECTOR_OPERATIONS
    for action, (provider, operation, effect, tool) in CONNECTOR_OPERATIONS.items():
        assert action == f"{provider}.{operation}"
        assert CONNECTOR_TOOL_EFFECTS[tool] == effect
    assert CONNECTOR_READ_ACTIONS.isdisjoint(CONNECTOR_EFFECT_ACTIONS)
    assert {"accounts", "health", "github.list_issues", "gmail.search_messages"} <= CONNECTOR_READ_ACTIONS
    assert {"github.merge_pull_request", "gmail.send_draft", "x.create_post"} <= CONNECTOR_EFFECT_ACTIONS
    assert len(CONNECTOR_OPERATIONS) == len(CONNECTOR_TOOL_EFFECTS) - 3


def test_token_is_vaulted_encrypted_and_never_returned(setup):
    root, manager, github, _gmail, manage, invoke = setup
    connected = manage.handler(_ui(), {"action": "connect_token", "provider": "github", "token": TOKEN})
    _allow(manager, connected["id"])
    assert connected["status"] == "ready" and connected["account_label"] == "octo"
    assert TOKEN.encode() not in _all_bytes(root / "state"), "Token must be encrypted at rest"
    for response in (connected, manage.handler(_ui(), {"action": "status"}),
                     invoke.handler(_model(), {"action": "accounts"})):
        assert TOKEN not in json.dumps(response)
    summary = invoke.handler(_model(), {"action": "accounts", "provider": "github"})
    assert summary["ready_count"] == 1 and summary["automatic_selection_available"] is True


def test_reads_work_writes_need_policy_and_destructive_needs_both(setup):
    _root, _manager, github, _gmail, manage, invoke = setup
    connection = manage.handler(_ui(), {"action": "connect_token", "provider": "github", "token": TOKEN})
    _allow(_manager, connection["id"])
    listed = invoke.handler(_model(), {"action": "github.list_issues",
                                       "arguments": {"owner": "o", "repo": "r", "state": None}})
    assert listed["result"] == {"operation": "list_issues", "echo": {"owner": "o", "repo": "r"}}
    with pytest.raises(ApplicationServiceError) as denied:
        invoke.handler(_model(), {"action": "github.create_issue", "arguments": {"owner": "o", "repo": "r", "title": "t"}})
    assert denied.value.code == "connectors.policy_denied" and denied.value.status == 403
    manage.handler(_ui(), {"action": "set_policy", "connection_id": connection["id"],
                           "policy": {"allow_read": True, "allow_write": True, "agent_access": _access()}})
    created = invoke.handler(_model(), {"action": "github.create_issue", "connection_id": connection["id"],
                                        "arguments": {"owner": "o", "repo": "r", "title": "t"}})
    assert created["effect"] == "write"
    with pytest.raises(ApplicationServiceError, match="destructive"):
        invoke.handler(_model(), {"action": "github.merge_pull_request",
                                  "arguments": {"owner": "o", "repo": "r", "pull_number": 1}})
    assert [call[0] for call in github.calls] == ["list_issues", "create_issue"]


def test_account_management_is_local_ui_only_and_requests_are_strict(setup):
    _root, _manager, _github, _gmail, manage, invoke = setup
    with pytest.raises(ApplicationServiceError) as remote:
        manage.handler(_model(), {"action": "connect_token", "provider": "github", "token": TOKEN})
    assert remote.value.code == "connectors.local_ui_required"
    for bad in ({"action": "nope"}, {"action": "github.list_issues", "extra": 1},
                {"action": "github.list_issues", "arguments": []}):
        with pytest.raises(ApplicationServiceError) as error:
            invoke.handler(_model(), bad)
        assert error.value.code == "connectors.invalid_request"
    with pytest.raises(ApplicationServiceError) as missing:
        invoke.handler(_model(), {"action": "github.list_issues", "arguments": {"owner": "o", "repo": "r"}})
    assert missing.value.code == "connectors.failed", "No connected account is a safe conflict"


def test_oauth_redirect_uses_ar_ingress_and_state_is_single_use(setup):
    _root, manager, _github, gmail, manage, invoke = setup
    assert manager.oauth_redirect_uri == INGRESS + CONNECTOR_OAUTH_CALLBACK_PATH
    manage.handler(_ui(), {"action": "configure", "provider": "gmail", "client_id": "client.apps.example",
                           "client_secret": "gmail-client-secret-value",
                           "config": {"redirect_uri": "http://attacker.example/cb"}})
    flow = manage.handler(_ui(), {"action": "begin", "provider": "gmail"})
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(flow["authorization_url"]).query)
    assert query["redirect_uri"] == [INGRESS + CONNECTOR_OAUTH_CALLBACK_PATH], "UI data cannot redirect"
    state = query["state"][0]
    assert manager.oauth_callback("wrong-" + state, "code", "") is False
    assert manager.oauth_callback(state, "auth-code", "") is True
    deadline = time.monotonic() + 5
    while manage.handler(_ui(), {"action": "flow", "flow_id": flow["id"]})["status"] != "complete":
        assert time.monotonic() < deadline, "OAuth completion did not finish"
        time.sleep(0.02)
    assert gmail.exchanged == [("auth-code", INGRESS + CONNECTOR_OAUTH_CALLBACK_PATH, "gmail-client-secret-value")]
    assert manager.oauth_callback(state, "replayed", "") is False, "State is single use"
    # The callback publishes "complete" just before its final SQLite audit write.
    # Observe that commit before starting the independent policy transaction.
    while not any(event["connection_id"] == flow["connection_id"] and event["operation"] == "authorize_complete"
                  and event["outcome"] == "success" for event in manage.handler(_ui(), {"action": "audit"})["events"]):
        assert time.monotonic() < deadline, "OAuth success was not audited"
        time.sleep(0.02)
    _allow(manager, flow["connection_id"])
    assert invoke.handler(_model(), {"action": "accounts", "provider": "gmail"})["ready_count"] == 1


def test_refresh_token_flag_reports_stored_tokens_and_expired_flows_end_their_record(setup):
    _root, manager, _github, _gmail, manage, _invoke = setup
    connected = manage.handler(_ui(), {"action": "connect_token", "provider": "github", "token": TOKEN})
    assert connected["has_refresh_token"] is False, "A PAT import has no refresh token"
    manage.handler(_ui(), {"action": "configure", "provider": "gmail", "client_id": "client.apps.example",
                           "client_secret": "gmail-client-secret-value"})
    flow = manage.handler(_ui(), {"action": "begin", "provider": "gmail"})
    assert manager.store.get_connection(flow["connection_id"])["status"] == "authorizing"
    with manager._flow_lock:
        manager._flows[flow["id"]].expires_at = time.time() - 1
    assert manage.handler(_ui(), {"action": "flow", "flow_id": flow["id"]})["status"] == "expired"
    stored = manager.store.get_connection(flow["connection_id"])
    assert stored["status"] == "error" and stored["last_error"] == "Authorization expired"


def test_disconnecting_a_pending_sign_in_ends_its_flow_before_expiry(setup):
    _root, manager, _github, _gmail, manage, _invoke = setup
    manage.handler(_ui(), {"action": "configure", "provider": "gmail", "client_id": "client.apps.example",
                           "client_secret": "gmail-client-secret-value"})
    flow = manage.handler(_ui(), {"action": "begin", "provider": "gmail"})
    with manager._flow_lock:
        state = manager._flows[flow["id"]].state
    manager.disconnect(flow["connection_id"])
    with manager._flow_lock:
        manager._flows[flow["id"]].expires_at = time.time() - 1
    ended = manage.handler(_ui(), {"action": "flow", "flow_id": flow["id"]})
    assert ended["status"] == "cancelled", "expiry after disconnect no longer raises"
    assert manager.provider_status() is not None
    assert manager.oauth_callback(state, "late-code", "") is False, "a late callback cannot revive it"
    assert manager.store.get_connection(flow["connection_id"]) is None


def test_outlook_send_draft_returns_the_draft_id_it_was_given():
    from agent_rocko.connectors.providers import MicrosoftMailAdapter

    class Api:
        def __init__(self):
            self.urls = []

        def request(self, method, url, **_kwargs):
            self.urls.append((method, url))
            return 202, {}, {}

    adapter = MicrosoftMailAdapter()
    adapter.api = Api()
    draft_id = "AAMkAGI2T/abc+def="
    result = adapter.execute("send_draft", "access-token", {"draft_id": draft_id})
    assert result == {"sent": True, "draft_id": draft_id}
    assert adapter.api.urls == [(
        "POST", f"{MicrosoftMailAdapter.GRAPH}/me/messages/AAMkAGI2T%2Fabc%2Bdef%3D/send"
    )]


@pytest.mark.parametrize("trigger", ["expiry", "auth_error"])
@pytest.mark.parametrize("authority_change", [
    "disconnect", "disconnect_error", "deny", "deny_tool", "rotate", "rotate_error", "unchanged",
])
def test_refresh_rechecks_current_authority(setup, monkeypatch, trigger, authority_change):
    _root, manager, github, _gmail, manage, invoke = setup
    manage.handler(_ui(), {"action": "configure", "provider": "github", "client_id": "fixture"})
    connected = manage.handler(_ui(), {"action": "connect_token", "provider": "github",
                                      "token": TOKEN, "refresh_token": "old-refresh-fixture"})
    connection_id = connected["id"]
    connection = manager.store.get_connection(connection_id, include_refs=True)
    manage.handler(_ui(), {"action": "set_policy", "connection_id": connection_id,
                           "policy": {"allow_write": True, "agent_access": _access()}})
    if trigger == "expiry":
        manager.store.update_connection(connection_id, expires_at=time.time() - 1)
    entered, release = threading.Event(), threading.Event()
    calls = []
    refresh_calls = []

    def refresh(_registration, refresh_token, _client_secret):
        assert refresh_token == "old-refresh-fixture"
        refresh_calls.append(refresh_token)
        entered.set()
        assert release.wait(5), "fixture refresh was not released"
        if authority_change.endswith("_error"):
            raise ConnectorAuthError("fixture refresh failed")
        return AuthTokens("new-access-fixture", "new-refresh-fixture", expires_in=3600)

    def execute(operation, access_token, arguments):
        calls.append((operation, access_token, dict(arguments)))
        if trigger == "auth_error" and len(calls) == 1:
            raise ConnectorAuthError("fixture expired credential")
        return {"created": True}

    monkeypatch.setattr(github, "refresh", refresh)
    monkeypatch.setattr(github, "execute", execute)
    payload = {"action": "github.create_issue", "connection_id": connection_id,
               "arguments": {"owner": "fixture", "repo": "fixture", "title": "fixture"}}
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(invoke.handler, _model(), payload)
        try:
            assert entered.wait(5), "operation did not reach refresh"
            if authority_change.startswith("disconnect"):
                manager.disconnect(connection_id)
                assert manager._get_secret(connection["access_ref"]) is None
                assert manager._get_secret(connection["refresh_ref"]) is None
            elif authority_change == "deny":
                manage.handler(_ui(), {"action": "set_policy", "connection_id": connection_id,
                                       "policy": {"allow_write": False, "agent_access": _access()}})
            elif authority_change == "deny_tool":
                manage.handler(_ui(), {"action": "set_policy", "connection_id": connection_id,
                                       "policy": {"allow_write": True, "allowed_tools": ["github_list_issues"], "agent_access": _access()}})
            elif authority_change.startswith("rotate"):
                rotated = manage.handler(_ui(), {"action": "connect_token", "provider": "github",
                                                 "token": TOKEN, "refresh_token": "rotated-refresh-fixture"})
                assert rotated["id"] == connection_id, "rotation must exercise reused account identity"
        finally:
            release.set()
        error = future.exception(timeout=5)
    assert len(refresh_calls) == 1, "refresh failures must not trigger another refresh"
    initial_calls = 1 if trigger == "auth_error" else 0
    if authority_change == "unchanged":
        assert error is None
        assert future.result()["ok"] is True
        assert len(calls) == initial_calls + 1
        assert calls[-1][1] == "new-access-fixture"
        assert manager._get_secret(connection["refresh_ref"]) == "new-refresh-fixture"
    elif authority_change.startswith("disconnect"):
        assert isinstance(error, ApplicationServiceError)
        assert len(calls) == initial_calls
        assert manager.store.get_connection(connection_id) is None
        assert manager._get_secret(connection["access_ref"]) is None, "disconnect must remain final"
        assert manager._get_secret(connection["refresh_ref"]) is None, "refresh must not restore credentials"
        if authority_change.endswith("_error"):
            assert error.code == "connectors.reauthorize", "late failure must not be masked by a missing-row update"
    elif authority_change.startswith("rotate"):
        assert isinstance(error, ApplicationServiceError)
        assert error.code == "connectors.reauthorize"
        assert len(calls) == initial_calls
        assert manager._get_secret(connection["access_ref"]) == TOKEN
        assert manager._get_secret(connection["refresh_ref"]) == "rotated-refresh-fixture"
        assert manager.store.get_connection(connection_id)["status"] == "ready"
    else:
        assert isinstance(error, ApplicationServiceError)
        assert error.code == "connectors.policy_denied"
        assert len(calls) == initial_calls
        policy = manager.store.get_connection(connection_id)["policy"]
        if authority_change == "deny":
            assert policy["allow_write"] is False
        else:
            assert policy["allowed_tools"] == ["github_list_issues"]


@pytest.mark.parametrize("authority_change", ["disconnect", "rotate"])
def test_health_refresh_does_not_overwrite_changed_authority(setup, monkeypatch, authority_change):
    _root, manager, github, _gmail, manage, invoke = setup
    manage.handler(_ui(), {"action": "configure", "provider": "github", "client_id": "fixture"})
    connected = manage.handler(_ui(), {"action": "connect_token", "provider": "github",
                                      "token": TOKEN, "refresh_token": "old-refresh-fixture"})
    connection_id = connected["id"]
    _allow(manager, connection_id)
    connection = manager.store.get_connection(connection_id, include_refs=True)
    manager.store.update_connection(connection_id, expires_at=time.time() - 1)

    def refresh(_registration, _refresh_token, _client_secret):
        if authority_change == "disconnect":
            manager.disconnect(connection_id)
        else:
            rotated = manage.handler(_ui(), {"action": "connect_token", "provider": "github",
                                             "token": TOKEN, "refresh_token": "rotated-refresh-fixture"})
            assert rotated["id"] == connection_id
        return AuthTokens("new-access-fixture", "new-refresh-fixture", expires_in=3600)

    monkeypatch.setattr(github, "refresh", refresh)
    if authority_change == "disconnect":
        with pytest.raises(ApplicationServiceError, match="Connection not found"):
            invoke.handler(_model(), {"action": "health", "connection_id": connection_id})
        assert manager.store.get_connection(connection_id) is None
        assert manager._get_secret(connection["access_ref"]) is None
        assert manager._get_secret(connection["refresh_ref"]) is None
    else:
        result = invoke.handler(_model(), {"action": "health", "connection_id": connection_id})
        assert result["ok"] is False
        assert result["connection"]["status"] == "ready"
        assert manager._get_secret(connection["refresh_ref"]) == "rotated-refresh-fixture"


@pytest.mark.parametrize("identity_fails", [False, True])
def test_health_response_preserves_same_access_credential_rotation(setup, monkeypatch, identity_fails):
    _root, manager, github, _gmail, manage, invoke = setup
    connected = manage.handler(_ui(), {"action": "connect_token", "provider": "github",
                                      "token": TOKEN, "refresh_token": "old-refresh-fixture"})
    connection_id = connected["id"]
    _allow(manager, connection_id)
    original_identity = github.identity

    def identity(access_token):
        assert access_token == TOKEN
        monkeypatch.setattr(github, "identity", original_identity)
        rotated = manage.handler(_ui(), {"action": "connect_token", "provider": "github",
                                         "token": TOKEN, "refresh_token": "rotated-refresh-fixture"})
        assert rotated["id"] == connection_id
        if identity_fails:
            raise ConnectorAuthError("fixture stale health failure")
        return {"display_name": "stale", "account_label": "stale"}

    monkeypatch.setattr(github, "identity", identity)
    result = invoke.handler(_model(), {"action": "health", "connection_id": connection_id})
    assert result["ok"] is False
    assert result["connection"]["status"] == "ready"
    assert result["connection"]["account_label"] == "octo"
    connection = manager.store.get_connection(connection_id, include_refs=True)
    assert manager._get_secret(connection["access_ref"]) == TOKEN
    assert manager._get_secret(connection["refresh_ref"]) == "rotated-refresh-fixture"


def test_missing_access_credential_uses_one_refresh(setup, monkeypatch):
    _root, manager, github, _gmail, manage, invoke = setup
    manage.handler(_ui(), {"action": "configure", "provider": "github", "client_id": "fixture"})
    connected = manage.handler(_ui(), {"action": "connect_token", "provider": "github",
                                      "token": TOKEN, "refresh_token": "old-refresh-fixture"})
    _allow(manager, connected["id"])
    connection = manager.store.get_connection(connected["id"], include_refs=True)
    manager.store.update_connection(connection["id"], expires_at=time.time() + 3600)
    manager._delete_secret(connection["access_ref"])
    refresh_calls = []

    def refresh(_registration, refresh_token, _client_secret):
        refresh_calls.append(refresh_token)
        return AuthTokens(TOKEN, "new-refresh-fixture", expires_in=3600)

    monkeypatch.setattr(github, "refresh", refresh)
    result = invoke.handler(_model(), {"action": "github.list_issues", "connection_id": connection["id"],
                                      "arguments": {"owner": "fixture", "repo": "fixture"}})
    assert result["ok"] is True
    assert refresh_calls == ["old-refresh-fixture"]
    assert len(github.calls) == 1
    assert manager._get_secret(connection["access_ref"]) == TOKEN


def test_concurrent_refresh_success_survives_losing_refresh_failure(setup, monkeypatch):
    _root, manager, github, _gmail, manage, invoke = setup
    manage.handler(_ui(), {"action": "configure", "provider": "github", "client_id": "fixture"})
    connected = manage.handler(_ui(), {"action": "connect_token", "provider": "github",
                                      "token": TOKEN, "refresh_token": "old-refresh-fixture"})
    _allow(manager, connected["id"])
    connection = manager.store.get_connection(connected["id"], include_refs=True)
    manager.store.update_connection(connection["id"], expires_at=time.time() - 1)
    entered = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]
    refresh_calls = []
    call_lock = threading.Lock()

    def refresh(_registration, refresh_token, _client_secret):
        with call_lock:
            index = len(refresh_calls)
            refresh_calls.append(refresh_token)
        entered[index].set()
        assert release[index].wait(5), "fixture refresh was not released"
        if index == 1:
            raise ConnectorAuthError("fixture duplicate refresh rejected")
        return AuthTokens(TOKEN, "new-refresh-fixture", expires_in=3600)

    monkeypatch.setattr(github, "refresh", refresh)
    payload = {"action": "github.list_issues", "connection_id": connection["id"],
               "arguments": {"owner": "fixture", "repo": "fixture"}}
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(invoke.handler, _model("first"), payload)
        try:
            assert entered[0].wait(5)
            second = pool.submit(invoke.handler, _model("second"), payload)
            assert entered[1].wait(5)
            release[1].set()
            error = second.exception(timeout=5)
            assert isinstance(error, ApplicationServiceError)
            assert error.code == "connectors.reauthorize"
            assert manager.store.get_connection(connection["id"])["status"] == "reauthorize"
        finally:
            for event in release:
                event.set()
        assert first.result(timeout=5)["ok"] is True
    assert refresh_calls == ["old-refresh-fixture", "old-refresh-fixture"]
    assert len(github.calls) == 1
    assert manager.store.get_connection(connection["id"])["status"] == "ready"
    assert manager._get_secret(connection["refresh_ref"]) == "new-refresh-fixture"


def test_github_issue_summary_marks_pull_requests_and_page_info_clears_exhausted_cursors():
    from agent_rocko.connectors.providers import github_page_info, issue_summary

    issue = issue_summary({"id": 1, "number": 1, "title": "Real issue", "state": "open"})
    assert issue["is_pull_request"] is False

    pr_as_issue = issue_summary({
        "id": 2,
        "number": 2,
        "title": "Bump dep",
        "state": "open",
        "pull_request": {"url": "https://api.github.com/repos/o/r/pulls/2"},
    })
    assert pr_as_issue["is_pull_request"] is True

    exhausted = github_page_info({
        "hasNextPage": False,
        "endCursor": "Y3Vyc29yOjM=",
        "hasPreviousPage": False,
        "startCursor": "Y3Vyc29yOjE=",
    })
    assert exhausted == {
        "has_next_page": False,
        "next_cursor": "",
        "has_previous_page": False,
        "previous_cursor": "",
    }

    more = github_page_info({
        "hasNextPage": True,
        "endCursor": "Y3Vyc29yOjM=",
        "hasPreviousPage": True,
        "startCursor": "Y3Vyc29yOjE=",
    })
    assert more == {
        "has_next_page": True,
        "next_cursor": "Y3Vyc29yOjM=",
        "has_previous_page": True,
        "previous_cursor": "Y3Vyc29yOjE=",
    }
