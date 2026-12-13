"""Community self-healing: upstream bug-fix PRs from the person's fork, with preferences, hygiene and card gating."""

from __future__ import annotations

import json
from dataclasses import replace
import os
import time
import urllib.parse
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

from agent_rocko import task_execution_authorization as authorization
from agent_rocko import upstream_bugfix_contribution as upstream
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceRegistry,
    load_application_service_catalog,
)
from agent_rocko.connector_application_services import (
    CONNECTOR_EFFECT_ACTIONS,
    CONNECTOR_OPERATIONS,
    CONNECTOR_READ_ACTIONS,
    build_connector_invoke_binding,
    build_connector_manage_binding,
    build_connector_manager,
)
from agent_rocko.connectors.access_rules import GITHUB_REPOSITORY_OPERATIONS, ConnectorCaller, scoped_arguments
from agent_rocko.connectors.core import ConnectorError, ConnectorPolicyError
from agent_rocko.connectors.providers import (
    GITHUB_TOOL_OPERATIONS,
    UPSTREAM_PREFERENCE_TOOLS,
    GitHubAdapter,
    connector_tool_effect,
)
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings

from .test_connector_account_access import CATALOG, EFFECT_TOOL, ROCKO, _agent, _call
from .test_connector_application_services import INGRESS, TOKEN, FakeGitHub, _ui
from .test_github_full_operations import _Response, adapter, sent
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric

SHA = "a" * 40
SHA2 = "b" * 40
UP = "/repos/aivrar/AgentRocko"
FORK = "/repos/alice/AgentRocko"
REPO_ROOT = str(Path(__file__).resolve().parents[2])
GOOD_FILES = [
    {"path": "src/agent_rocko/foo.py", "action": "upsert", "content": "VALUE = 2\n"},
    {"path": "tests/foundation/test_foo.py", "action": "upsert", "content": "def test_foo():\n    assert True\n"},
    {"path": "src/agent_rocko/old.py", "action": "delete"},
]


def fix_args(**overrides):
    args = {"title": "Fix crash when foo is empty", "summary": "Foo crashed on an empty list.",
            "root_cause": "An unchecked index.", "files": [dict(row) for row in GOOD_FILES],
            "verification_passed": True, "verification_summary": "pytest tests/foundation/test_foo.py: 1 passed"}
    args.update(overrides)
    return args


def prefs(**overrides):
    return {"mode": "auto_draft", "upstream_repository": "aivrar/AgentRocko", "upstream_base_branch": "main",
            "dedupe_open_prs": True, "include_verification_evidence": True, "account_id": "", **overrides}


class Hub:
    """A small stateful GitHub: upstream aivrar/AgentRocko, the person is alice."""

    def __init__(self, *, fork=None, open_pulls=(), sync=(200, {"message": "Synced", "merge_type": "fast-forward",
                                                              "base_branch": "aivrar:main"})):
        self.fork = fork
        self.open_pulls = list(open_pulls)
        self.login = "alice"
        self.branch_collisions = 0
        self.sync = sync
        self.requests = []

    def open(self, request, timeout=None):
        parsed = urllib.parse.urlsplit(request.full_url)
        path = urllib.parse.unquote(parsed.path)
        body = json.loads(request.data) if request.data else None
        method = request.get_method()
        self.requests.append((method, path, parsed.query, body))
        status, payload = self.route(method, path, body)
        return _Response(status, payload)

    def route(self, method, path, body):
        if (method, path) == ("GET", f"{UP}/pulls"):
            query = urllib.parse.parse_qs(self.requests[-1][2])
            page = int(query.get("page", ["1"])[0])
            return 200, self.open_pulls[(page - 1) * 100:page * 100]
        if (method, path) == ("GET", "/user"):
            return 200, {"login": self.login}
        if (method, path) == ("GET", UP):
            return 200, {"default_branch": "main"}
        if (method, path) == ("GET", FORK):
            return (200, self.fork) if self.fork else (404, {"message": "Not Found"})
        if (method, path) == ("POST", f"{UP}/forks"):
            self.fork = {"full_name": "alice/AgentRocko", "name": "AgentRocko", "owner": {"login": "alice"},
                         "fork": True, "private": False, "default_branch": "main",
                         "html_url": "https://github.com/alice/AgentRocko",
                         "parent": {"full_name": "aivrar/AgentRocko"}}
            return 202, self.fork
        if (method, path) == ("POST", f"{FORK}/merge-upstream"):
            return self.sync
        destination = UP if self.login.casefold() == "aivrar" else FORK
        if method == "GET" and path.startswith(f"{destination}/git/ref/heads/"):
            return 200, {"object": {"sha": SHA}}
        if (method, path) == ("POST", f"{destination}/git/refs"):
            if self.branch_collisions:
                self.branch_collisions -= 1
                return 422, {"message": "Reference already exists"}
            return 201, {"ref": body["ref"], "object": {"sha": SHA}}
        if method == "GET" and path.startswith(f"{destination}/branches/"):
            return 200, {"name": path.removeprefix(f"{destination}/branches/"), "commit": {"commit": {"tree": {"sha": SHA}}}}
        if method == "GET" and path.startswith(f"{destination}/git/trees/"):
            return 200, {"truncated": False, "tree": [
                {"path": "src", "type": "tree", "mode": "040000", "sha": SHA},
                {"path": "agent_rocko", "type": "tree", "mode": "040000", "sha": SHA},
                {"path": "foo.py", "type": "blob", "mode": "100644", "sha": SHA2},
                {"path": "old.py", "type": "blob", "mode": "100644", "sha": SHA2}]}
        if method in {"PUT", "DELETE"} and path.startswith(f"{destination}/contents/"):
            return 200, {"content": {"sha": SHA2}, "commit": {"sha": SHA2, "html_url": "https://github.com/c"}}
        if (method, path) == ("POST", f"{UP}/pulls"):
            return 201, {"number": 7, "title": body["title"], "state": "open", "draft": body["draft"],
                         "html_url": "https://github.com/aivrar/AgentRocko/pull/7", "user": {"login": "alice"}}
        return 404, {"message": "Not Found"}


class HubGitHub(GitHubAdapter):
    def __init__(self, hub):
        super().__init__(opener=hub)
        self._sleep = lambda _seconds: None

    def identity(self, access_token):
        return {"external_subject": "7", "display_name": "Alice", "account_label": "alice",
                "metadata": {"login": "alice"}}


@pytest.fixture(autouse=True)
def _reset_active_store():
    yield
    upstream.register_active_preferences_store(None)


@pytest.fixture
def hub_world(tmp_path):
    hub = Hub()
    manager = build_connector_manager(tmp_path / "state", ingress_origin=INGRESS)
    manager.adapters = {**manager.adapters, "github": HubGitHub(hub)}
    manage, invoke = build_connector_manage_binding(manager), build_connector_invoke_binding(manager)
    connection = manage.handler(_ui(), {"action": "connect_token", "provider": "github", "token": TOKEN})
    manager.set_policy(connection["id"], {"allow_write": True, "allow_destructive": True, "agent_access": {
        "principals": [ROCKO], "github_repositories": ["aivrar/AgentRocko", "alice/AgentRocko"]}})
    return SimpleNamespace(hub=hub, manager=manager, manage=manage, invoke=invoke, connection=connection)


def _card_agent():
    """A mediated call the person approved on its own card (no Full auto task grant)."""
    return replace(_agent(), local_ui_approved=True)


def _auto_agent():
    """A mediated call that a Full auto task grant approved (no card)."""
    context = _agent()
    return ApplicationServiceContext(context.request_id, context.principal, operation_id=context.operation_id,
                                     mediated_workload_id=context.mediated_workload_id,
                                     mediated_lease_id=context.mediated_lease_id,
                                     mediated_fencing_token=context.mediated_fencing_token,
                                     task_grant={"stream_id": "task-grants", "event_id": "event-1",
                                                 "event_hash": "c" * 64})


def _contribute(world, context, **overrides):
    return _call(world.invoke, context, {"action": "github.contribute_upstream_fix", "arguments": fix_args(**overrides)})


# --- registration ------------------------------------------------------------------------------------------------

def test_new_operations_are_registered_scoped_and_exposed_as_service_actions():
    registered = {tool: row for tool, row in GITHUB_TOOL_OPERATIONS.items()}
    assert registered["github_fork_repository"] == ("fork_repository", "write")
    assert registered["github_sync_fork"] == ("sync_fork", "write")
    assert registered["github_contribute_upstream_fix"] == ("contribute_upstream_fix", "write")
    assert {"fork_repository", "sync_fork", "contribute_upstream_fix"} <= GITHUB_REPOSITORY_OPERATIONS
    for action in ("github.fork_repository", "github.sync_fork", "github.contribute_upstream_fix",
                   "set_upstream_contribution_preferences"):
        assert action in CONNECTOR_EFFECT_ACTIONS
    assert {"upstream_contribution_preferences", "upstream_contribution_preview"} <= CONNECTOR_READ_ACTIONS
    assert CONNECTOR_READ_ACTIONS.isdisjoint(CONNECTOR_EFFECT_ACTIONS)
    assert CONNECTOR_OPERATIONS["github.contribute_upstream_fix"][3] == "github_contribute_upstream_fix"
    assert UPSTREAM_PREFERENCE_TOOLS == {
        "github_get_upstream_contribution_preferences": ("upstream_contribution_preferences", "read"),
        "github_set_upstream_contribution_preferences": ("set_upstream_contribution_preferences", "write")}
    assert connector_tool_effect("github_get_upstream_contribution_preferences") == "read"
    assert connector_tool_effect("github_set_upstream_contribution_preferences") == "write"


# --- fork_repository / sync_fork ---------------------------------------------------------------------------------

def test_fork_repository_posts_options_and_returns_a_normalized_summary():
    fork = {"full_name": "alice/Renamed", "name": "Renamed", "owner": {"login": "alice"}, "fork": True,
            "private": False, "default_branch": "main", "html_url": "https://github.com/alice/Renamed",
            "parent": {"full_name": "aivrar/AgentRocko"}, "extra": "dropped"}
    github, opener = adapter({("POST", f"{UP}/forks"): (202, fork)})
    result = github.execute("fork_repository", "token",
                            {"owner": "aivrar", "repo": "AgentRocko", "name": "Renamed"})
    assert result == {"full_name": "alice/Renamed", "owner": "alice", "name": "Renamed", "default_branch": "main",
                      "html_url": "https://github.com/alice/Renamed", "fork": True, "private": False,
                      "parent": "aivrar/AgentRocko", "created": True, "upstream_repository": "aivrar/AgentRocko"}
    [(_method, _path, _query, body)] = sent(opener.requests, "POST")
    assert body == {"default_branch_only": True, "name": "Renamed"}
    github, opener = adapter({("POST", f"{UP}/forks"): (202, fork)})
    github.execute("fork_repository", "token", {"owner": "aivrar", "repo": "AgentRocko",
                                                "organization": "my-org", "default_branch_only": False})
    assert opener.requests[0][3] == {"default_branch_only": False, "organization": "my-org"}


@pytest.mark.parametrize("bad", [
    {"owner": "aivrar"}, {"owner": "aivrar", "repo": "../x"}, {"owner": "aivrar", "repo": "r", "organization": "bad org"},
    {"owner": "aivrar", "repo": "r", "name": "a/b"}, {"owner": "aivrar", "repo": "r", "default_branch_only": "yes"},
    {"owner": "aivrar", "repo": "r", "surprise": 1},
])
def test_fork_repository_validates_before_any_request(bad):
    github, opener = adapter({})
    with pytest.raises(ConnectorError):
        github.execute("fork_repository", "token", bad)
    assert opener.requests == []


def test_sync_fork_merges_upstream_into_the_named_branch():
    github, opener = adapter({("POST", f"{FORK}/merge-upstream"): {
        "message": "Successfully fetched and fast-forwarded", "merge_type": "fast-forward", "base_branch": "aivrar:main"}})
    result = github.execute("sync_fork", "token", {"owner": "alice", "repo": "AgentRocko", "branch": "main"})
    assert result == {"synced": True, "repository": "alice/AgentRocko", "branch": "main",
                      "message": "Successfully fetched and fast-forwarded", "merge_type": "fast-forward",
                      "base_branch": "aivrar:main"}
    assert opener.requests[0][3] == {"branch": "main"}
    for bad in ({"owner": "alice", "repo": "AgentRocko"}, {"owner": "alice", "repo": "AgentRocko", "branch": "-x"},
                {"owner": "alice", "repo": "AgentRocko", "branch": "a..b"}):
        github, opener = adapter({})
        with pytest.raises(ConnectorError):
            github.execute("sync_fork", "token", bad)
        assert opener.requests == []


def test_fork_and_sync_follow_the_account_repository_policy(hub_world):
    for action, arguments in (("github.fork_repository", {"owner": "someone", "repo": "else"}),
                              ("github.sync_fork", {"owner": "someone", "repo": "else", "branch": "main"})):
        with pytest.raises(ApplicationServiceError) as error:
            _call(hub_world.invoke, _agent(), {"action": action, "arguments": arguments})
        assert error.value.code == "connectors.policy_denied"
    result = _call(hub_world.invoke, _agent(), {"action": "github.fork_repository",
                                                "arguments": {"owner": "aivrar", "repo": "AgentRocko"}})
    assert result["result"]["full_name"] == "alice/AgentRocko"
    hub_world.manager.set_policy(hub_world.connection["id"], {"allow_write": False, "agent_access": {
        "principals": [ROCKO], "github_repositories": ["aivrar/AgentRocko"]}})
    with pytest.raises(ApplicationServiceError) as error:
        _call(hub_world.invoke, _agent(), {"action": "github.fork_repository",
                                           "arguments": {"owner": "aivrar", "repo": "AgentRocko"}})
    assert error.value.status == 403


@pytest.mark.parametrize("extra", [{"organization": "outsiders"}, {"name": "different"}, {}])
def test_standalone_fork_cannot_write_outside_repository_scope(hub_world, extra):
    hub_world.manager.set_policy(hub_world.connection["id"], {"allow_write": True, "agent_access": {
        "principals": [ROCKO], "github_repositories": ["aivrar/AgentRocko"]}})
    with pytest.raises(ApplicationServiceError, match="outside the allowed repository list"):
        _call(hub_world.invoke, _agent(), {"action": "github.fork_repository",
                                           "arguments": {"owner": "aivrar", "repo": "AgentRocko", **extra}})
    assert all(method == "GET" for method, *_ in hub_world.hub.requests)


# --- preferences -------------------------------------------------------------------------------------------------

def test_preferences_store_defaults_persistence_and_atomic_file(tmp_path):
    store = upstream.UpstreamContributionPreferencesStore(tmp_path / "state", manifest_path=tmp_path / "missing.json")
    defaults = store.load()
    assert len(defaults.pop("revision")) == 64
    assert defaults == {"mode": "ask", "upstream_repository": "aivrar/AgentRocko", "upstream_base_branch": "main",
                            "dedupe_open_prs": True, "include_verification_evidence": True, "account_id": "",
                            "saved": False}
    saved = store.save(MappingProxyType({"mode": "auto_draft", "dedupe_open_prs": False}))
    assert saved["mode"] == "auto_draft" and saved["dedupe_open_prs"] is False and saved["saved"] is True
    path = tmp_path / "state" / "upstream_contribution_preferences.json"
    assert json.loads(path.read_text("utf-8"))["mode"] == "auto_draft"
    assert [p.name for p in (tmp_path / "state").iterdir()] == ["upstream_contribution_preferences.json"]
    again = upstream.UpstreamContributionPreferencesStore(tmp_path / "state", manifest_path=tmp_path / "missing.json")
    assert again.load()["mode"] == "auto_draft" and again.load()["dedupe_open_prs"] is False
    path.write_text("{not json", "utf-8")
    damaged = again.load()
    assert damaged["mode"] == "off" and damaged["load_error"] == "invalid", "a damaged file fails closed"


def test_preferences_defaults_come_from_the_artifact_manifest(tmp_path):
    manifest = tmp_path / "artifact-manifest.json"
    manifest.write_text(json.dumps({"upstream_repository": "community/AR-fork", "upstream_base_branch": "develop",
                                    "source_revision": "ABCDEF1234567"}), "utf-8")
    store = upstream.UpstreamContributionPreferencesStore(tmp_path / "state", manifest_path=manifest)
    assert store.defaults()["upstream_repository"] == "community/AR-fork"
    assert store.load()["upstream_base_branch"] == "develop"
    assert store.source_revision() == "abcdef1234567"
    manifest.write_text(json.dumps({"upstream_repository": "not a repo", "upstream_base_branch": "bad..branch"}), "utf-8")
    assert store.defaults()["upstream_repository"] == "aivrar/AgentRocko"
    assert store.defaults()["upstream_base_branch"] == "main"


@pytest.mark.parametrize("bad", [
    {"mode": "always"}, {"mode": None}, {"upstream_repository": "nope"}, {"upstream_repository": "a/b/c"},
    {"upstream_repository": "../x"}, {"upstream_base_branch": "-main"}, {"upstream_base_branch": "a b"},
    {"dedupe_open_prs": "true"}, {"include_verification_evidence": 1}, {"account_id": "has space"},
    {"surprise": True},
])
def test_preference_validation_refuses_bad_values(tmp_path, bad):
    store = upstream.UpstreamContributionPreferencesStore(tmp_path, manifest_path=tmp_path / "missing.json")
    with pytest.raises(upstream.UpstreamContributionError):
        store.save(bad)
    assert not (tmp_path / upstream.PREFERENCES_FILE).exists()


def test_preference_service_actions_read_and_save_frozen_payloads(hub_world):
    view = hub_world.manage.handler(_ui(), MappingProxyType({"action": "upstream_contribution_preferences"}))
    assert view["preferences"]["mode"] == "ask" and view["modes"] == ["off", "ask", "auto_draft", "auto_ready"]
    assert view["github_accounts"] == [{"id": hub_world.connection["id"], "account_label": "alice", "status": "ready"}]
    assert view["resolved_account_id"] == hub_world.connection["id"] and view["account_resolution"] == "automatic"
    saved = hub_world.manage.handler(_ui(), MappingProxyType({
        "action": "set_upstream_contribution_preferences", "mode": "auto_ready",
        "upstream_repository": "aivrar/AgentRocko", "account_id": hub_world.connection["id"],
        "include_verification_evidence": False}))
    assert saved["preferences"]["mode"] == "auto_ready" and saved["account_resolution"] == "selected"
    assert saved["preferences"]["include_verification_evidence"] is False
    for bad in ({"mode": "sometimes"}, {"account_id": "unknown-connection"}, {"extra": 1}):
        with pytest.raises(ApplicationServiceError) as error:
            hub_world.manage.handler(_ui(), MappingProxyType({"action": "set_upstream_contribution_preferences", **bad}))
        assert error.value.code == "connectors.invalid_request"
    read = _call(hub_world.invoke, _agent(), {"action": "upstream_contribution_preferences"})
    assert read["preferences"]["mode"] == "auto_ready"


def test_nested_preferences_and_stale_revision_conflict(hub_world):
    view = _call(hub_world.invoke, _agent(), {"action": "upstream_contribution_preferences",
                                             "connection_id": "ignored", "arguments": {"connection_id": "ignored"}})
    managed = hub_world.manage.handler(_ui(), {"action": "set_upstream_contribution_preferences",
                                               "expected_revision": view["revision"], "mode": "off"})
    assert managed["revision"] != view["revision"]
    request = {"action": "set_upstream_contribution_preferences", "connection_id": "ignored",
               "arguments": {"expected_revision": view["revision"], "mode": "auto_ready"}}
    with pytest.raises(ApplicationServiceError) as conflict:
        _call(hub_world.invoke, _card_agent(), request)
    assert conflict.value.status == 409 and conflict.value.code == "connectors.preferences_conflict"
    request["arguments"]["expected_revision"] = managed["revision"]
    assert _call(hub_world.invoke, _card_agent(), request)["preferences"]["mode"] == "auto_ready"


def test_preference_authorization_checks_current_transition_under_write_lock(hub_world, monkeypatch):
    store = hub_world.manager.upstream_preferences
    store.save({"mode": "auto_draft"})
    save = store.save

    def race(changes, **kwargs):
        save({"mode": "off"})
        return save(changes, **kwargs)

    monkeypatch.setattr(store, "save", race)
    with pytest.raises(ApplicationServiceError, match="approval"):
        _call(hub_world.invoke, _auto_agent(), {"action": "set_upstream_contribution_preferences", "mode": "auto_draft"})
    assert store.load()["mode"] == "off"


# --- allowlist ---------------------------------------------------------------------------------------------------

def test_allowlist_accepts_reviewed_source_paths():
    files = upstream.validate_contribution_files((
        MappingProxyType({"path": "src/agent_rocko/x.py", "action": "upsert", "content": "x = 1\n"}),
        {"path": "tests/foundation/test_x.py", "content": "def test(): pass\n"},
        {"path": "packaging/linux/setup.sh", "action": "upsert", "content": "#!/bin/sh\n"},
        {"path": "agent-rocko.sh", "action": "upsert", "content": "echo hi\n"},
        {"path": "src/agent_rocko/y.py", "action": "delete"},
    ))
    assert [row["path"] for row in files] == ["src/agent_rocko/x.py", "tests/foundation/test_x.py",
                                              "packaging/linux/setup.sh", "agent-rocko.sh", "src/agent_rocko/y.py"]
    assert files[1]["action"] == "upsert" and files[4] == {"path": "src/agent_rocko/y.py", "action": "delete"}


@pytest.mark.parametrize("row", [
    {"path": "../etc/passwd", "content": "x"}, {"path": "src/../../x.py", "content": "x"},
    {"path": "/src/x.py", "content": "x"}, {"path": "\\src\\x.py", "content": "x"},
    {"path": "C:/src/x.py", "content": "x"}, {"path": "linux-state/db.json", "content": "x"},
    {"path": "src/a\\b.py", "content": "x"},
    {"path": "src/linux-runtime/x", "content": "x"}, {"path": ".env", "content": "x"},
    {"path": "src/.env.local", "content": "x"}, {"path": "src/.git/config", "content": "x"},
    {"path": "src/state.sqlite3", "content": "x"}, {"path": "src/a.key", "content": "x"},
    {"path": "src/cert.pem", "content": "x"}, {"path": "src/run.log", "content": "x"},
    {"path": "src/x.tar.gz", "content": "x"}, {"path": "native/disk.vhdx", "content": "x"},
    {"path": "docs/notes.md", "content": "x"}, {"path": "secrets.json", "content": "x"},
    {"path": "src/x.py", "content": "a\x00b"}, {"path": "src/x.py", "content": "\x01\x02binary"},
    {"path": "src/x.py", "content": "\ud800"}, {"path": "src/x.py", "content": b"bytes"},
    {"path": "src/x.py", "content": "x" * (512 * 1024 + 1)}, {"path": "src/x.py", "action": "rename"},
    {"path": "src/x.py", "action": "delete", "content": "x"}, {"path": "src/x.py", "content": "x", "mode": "755"},
])
def test_allowlist_blocks_unsafe_paths_and_content(row):
    with pytest.raises(upstream.UpstreamContributionError):
        upstream.validate_contribution_files([row])


def test_allowlist_limits_count_and_duplicates():
    with pytest.raises(upstream.UpstreamContributionError, match="at most 30"):
        upstream.validate_contribution_files([{"path": f"src/f{i}.py", "content": "x"} for i in range(31)])
    with pytest.raises(upstream.UpstreamContributionError, match="more than once"):
        upstream.validate_contribution_files([{"path": "src/a.py", "content": "x"}, {"path": "src/A.py", "content": "y"}])
    with pytest.raises(upstream.UpstreamContributionError):
        upstream.validate_contribution_files([])


def test_workspace_extraction_is_read_only_git_and_filters_through_the_allowlist(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "fixed.py").write_bytes(b"ok = True\n")
    (root / "src" / "new.py").write_bytes(b"new = 1\n")
    (root / "src" / "blob.py").write_bytes(b"\x00\x01")
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        assert kwargs["shell"] is False
        if command[3] == "diff":
            out = b"M\0src/fixed.py\0D\0src/gone.py\0M\0linux-state/db.json\0M\0src/blob.py\0"
        else:
            out = b"src/new.py\0.env\0"
        return SimpleNamespace(returncode=0, stdout=out)

    monkeypatch.setattr(upstream.subprocess, "run", fake_run)
    result = upstream.extract_workspace_allowlisted_changes(root, base_ref="origin/main")
    assert result["files"] == [{"path": "src/fixed.py", "action": "upsert", "content": "ok = True\n"},
                               {"path": "src/gone.py", "action": "delete"},
                               {"path": "src/new.py", "action": "upsert", "content": "new = 1\n"}]
    assert sorted(row["path"] for row in result["skipped"]) == [".env", "linux-state/db.json", "src/blob.py"]
    assert calls[0][0][:4] == ["git", "-C", str(root), "diff"] and "origin/main" in calls[0][0]
    with pytest.raises(upstream.UpstreamContributionError):
        upstream.extract_workspace_allowlisted_changes(root, base_ref="--output=/tmp/x")


# --- secrets and local paths -------------------------------------------------------------------------------------

GH_TOKEN = "ghp_" + "Q" * 36
PAT = "github_pat_" + "R7" * 20
SK = "sk-" + "Z9" * 20


@pytest.mark.parametrize("secret", [GH_TOKEN, PAT, SK])
@pytest.mark.parametrize("where", ["content", "summary", "title", "verification_summary", "root_cause"])
def test_secret_scan_hard_blocks_without_echoing_the_secret(secret, where):
    args = fix_args()
    if where == "content":
        args["files"][0]["content"] = f"TOKEN_VALUE = '{secret}'\n"
    else:
        args[where] = f"see {secret} here"
    with pytest.raises(ConnectorPolicyError) as error:
        upstream.prepare_contribution(args, prefs())
    message = str(error.value)
    assert secret not in message and secret[:12] not in message
    assert "secret" in message.lower() and ("token" in message.lower() or "key" in message.lower())


def test_secret_in_a_service_call_never_reaches_github_or_the_error(hub_world):
    hub_world.manager.upstream_preferences.save({"mode": "auto_draft"})
    with pytest.raises(ApplicationServiceError) as error:
        _contribute(hub_world, _auto_agent(), summary=f"token {GH_TOKEN}")
    assert GH_TOKEN not in json.dumps(error.value.as_dict() if hasattr(error.value, "as_dict") else str(error.value))
    assert GH_TOKEN not in str(error.value)
    assert hub_world.hub.requests == []


def test_local_paths_and_usernames_are_scrubbed_from_pr_text():
    text = (r"Failed in C:\Users\carol\AppData\x.py and E:\AgentRocko\src\agent_rocko\a.py; "
            "also /home/alice/ar/b.py and /Users/bob/c.py")
    scrubbed = upstream.scrub_local_paths(text, [r"E:\AgentRocko"])
    assert "carol" not in scrubbed and "alice" not in scrubbed and "bob" not in scrubbed
    assert r"E:\AgentRocko" not in scrubbed
    assert scrubbed.count("<user-home>") == 3 and r"<repo-root>\src\agent_rocko\a.py" in scrubbed
    plan = upstream.prepare_contribution(fix_args(
        title=r"Crash under C:\Users\carol\x", summary=f"Seen at {REPO_ROOT}/src/a.py by /home/alice",
        root_cause=r"C:\Users\carol\y broke", verification_summary="ran in /Users/bob/ar"), prefs(), repo_roots=[REPO_ROOT])
    for leaked in ("carol", "alice", "bob", REPO_ROOT):
        assert leaked not in plan["title"] and leaked not in plan["body"]
    assert "<repo-root>" in plan["body"] and "<user-home>" in plan["title"]


@pytest.mark.parametrize("fragment, rule", [
    ("-----BEGIN OPENSSH PRIVATE KEY-----", "PEM private key"),
    ('{"password":"Long but plainly a password"}', "quoted credential assignment"),
    (r'HOME = "C:\Users\alice\src"', "Local machine path"),
    ('home = "/root/private/source"', "Local machine path"),
])
def test_source_refusal_uses_index_without_echoing_paths_or_values(fragment, rule):
    path = "src/sensitive-filename.py"
    with pytest.raises(ConnectorPolicyError, match=rule) as error:
        upstream.prepare_contribution(fix_args(files=[{"path": path, "content": fragment}]), prefs())
    assert "file #1" in str(error.value) and path not in str(error.value) and fragment not in str(error.value)


def test_secret_filename_is_not_disclosed_and_path_scrubbing_preserves_urls():
    with pytest.raises(ConnectorPolicyError, match="file #1: GitHub token") as error:
        upstream.prepare_contribution(fix_args(files=[{"path": f"src/{GH_TOKEN}.py", "content": "pass"}]), prefs())
    assert GH_TOKEN not in str(error.value)
    url = "https://example.com/home/alice/root/repository?path=/Users/bob/build"
    assert upstream.scrub_local_paths(f"{url} and /root/private/src") == f"{url} and <user-home>/private/src"
    upstream.prepare_contribution(fix_args(files=[
        {"path": "src/fixture.json", "content": json.dumps({"url": url, "api_key": "${EXAMPLE_API_KEY}"})}]), prefs())


# --- fingerprint, duplicates, verification gate ------------------------------------------------------------------

def test_fingerprint_is_deterministic_and_body_carries_markers():
    first = upstream.compute_fix_fingerprint(["src/b.py", "src/a.py"], "Fix  Crash!")
    assert first == upstream.compute_fix_fingerprint(("src/a.py", "src/b.py"), "[ar-fix] fix crash")
    assert len(first) == 12 and int(first, 16) >= 0
    assert first != upstream.compute_fix_fingerprint(["src/a.py"], "fix crash")
    plan = upstream.prepare_contribution(fix_args(source_revision="ABCDEF1"), prefs())
    body = plan["body"]
    for heading in ("## Bug Summary", "## Root Cause", "## Changed Files", "## Shipped Revision",
                    "## Verification Evidence"):
        assert heading in body
    assert f"<!-- ar-fix-fingerprint:{plan['fix_fingerprint']} -->" in body
    assert ("<!-- ar-fix-files:src/agent_rocko/foo.py,src/agent_rocko/old.py,tests/foundation/test_foo.py -->"
            in body)
    assert plan["title"] == "[ar-fix] Fix crash when foo is empty"
    assert plan["branch"] == f"ar-fix/fix-crash-when-foo-is-empty-{plan['fix_fingerprint'][:8]}"
    quiet = upstream.prepare_contribution(fix_args(), prefs(include_verification_evidence=False))
    assert "## Verification Evidence" not in quiet["body"] and "pytest" not in quiet["body"]


def test_duplicate_detection_by_fingerprint_title_and_file_marker():
    plan = upstream.prepare_contribution(fix_args(), prefs())
    find = lambda pulls: upstream.find_duplicate_open_pr(pulls, fingerprint=plan["fix_fingerprint"],  # noqa: E731
                                                         title=plan["title"], paths=plan["paths"])
    assert find([{"title": "Other", "body": f"x <!-- ar-fix-fingerprint:{plan['fix_fingerprint']} -->"}])
    assert find([{"title": "[ar-fix] fix crash when FOO is empty", "body": ""}])
    assert find([{"title": "fix crash when FOO is empty", "body": ""}]) is None
    marker = upstream.files_marker(plan["paths"])
    assert find([{"title": "[ar-fix] Something else", "body": marker}])
    assert find([{"title": "Unrelated", "body": marker}]) is None, "a marker alone needs an [ar-fix] PR"
    assert find([{"title": "Unrelated", "body": "<!-- ar-fix-fingerprint:000000000000 -->"}]) is None


def test_duplicate_open_pr_returns_without_opening_another(hub_world):
    hub_world.manager.upstream_preferences.save({"mode": "auto_draft"})
    plan = upstream.prepare_contribution(fix_args(), prefs())
    hub_world.hub.open_pulls = [{"number": 3, "title": "[ar-fix] Earlier", "state": "open",
                                 "body": f"<!-- ar-fix-fingerprint:{plan['fix_fingerprint']} -->"}]
    result = _contribute(hub_world, _auto_agent())["result"]
    assert result["submitted"] is False and result["duplicate_found"] is True
    assert result["existing_pull_request"]["number"] == 3 and result["fix_fingerprint"] == plan["fix_fingerprint"]
    assert [(m, p) for m, p, _q, _b in hub_world.hub.requests] == [("GET", f"{UP}/pulls")]
    hub_world.hub.requests.clear()
    hub_world.hub.open_pulls = [{"number": 4, "title": "[ar-fix] Overlap", "state": "open",
                                 "body": upstream.files_marker(plan["paths"])}]
    assert _contribute(hub_world, _auto_agent())["result"]["duplicate_found"] is True
    assert not [row for row in hub_world.hub.requests if row[0] == "POST"]


def test_duplicate_check_searches_bounded_pages_for_the_selected_base(hub_world):
    hub_world.manager.upstream_preferences.save({"upstream_base_branch": "release/next"})
    hub_world.hub.open_pulls = [{"title": "Fix crash when foo is empty"}] * 200 + [
        {"number": 201, "title": "[ar-fix] Fix crash when foo is empty"}]
    result = _contribute(hub_world, _card_agent())["result"]
    assert result["existing_pull_request"]["number"] == 201
    for page, (method, path, query, _) in enumerate(hub_world.hub.requests, 1):
        expected = {"state": ["open"], "base": ["release/next"], "per_page": ["100"]}
        if page > 1:
            expected["page"] = [str(page)]
        assert (method, path, urllib.parse.parse_qs(query)) == ("GET", f"{UP}/pulls", expected)
    assert len(hub_world.hub.requests) == 3


@pytest.mark.parametrize("overrides", [{"verification_passed": False}, {"verification_passed": "true"},
                                       {"verification_passed": None}, {"verification_summary": "  "}])
def test_verification_gate_fails_closed(hub_world, overrides):
    hub_world.manager.upstream_preferences.save({"mode": "auto_ready"})
    args = fix_args(**overrides)
    if overrides.get("verification_passed", True) is None:
        args.pop("verification_passed")
    with pytest.raises(ApplicationServiceError) as error:
        _call(hub_world.invoke, _auto_agent(), {"action": "github.contribute_upstream_fix", "arguments": args})
    assert error.value.code == "connectors.invalid_request"
    assert hub_world.hub.requests == []


# --- full cross-fork orchestration -------------------------------------------------------------------------------

def test_mode_off_blocks_before_any_request(hub_world):
    hub_world.manager.upstream_preferences.save({"mode": "off"})
    for context in (_auto_agent(), _card_agent()):
        with pytest.raises(ApplicationServiceError) as error:
            _contribute(hub_world, context)
        assert error.value.code == "connectors.policy_denied" and "turned off" in str(error.value)
    assert hub_world.hub.requests == []


def test_ask_mode_needs_the_card_then_opens_the_pull_request(hub_world):
    assert hub_world.manager.upstream_contribution_preferences()["mode"] == "ask"
    unmediated = _agent(mediated=False)
    for context in (_auto_agent(), unmediated):
        with pytest.raises(ApplicationServiceError) as error:
            _contribute(hub_world, context)
        assert error.value.status == 403 and "approval" in str(error.value)
    assert hub_world.hub.requests == []
    # A caller-supplied preference blob cannot unlock automatic mode either.
    with pytest.raises(ApplicationServiceError):
        _contribute(hub_world, _auto_agent(), _upstream_preferences={"mode": "auto_ready"})
    assert hub_world.hub.requests == []
    result = _contribute(hub_world, _card_agent())["result"]
    assert result["submitted"] is True and result["draft"] is False and result["merged"] is False
    assert result["head"].startswith("alice:ar-fix/")


def test_auto_draft_creates_fork_branch_files_and_draft_cross_fork_pr(hub_world):
    hub_world.manager.upstream_preferences.save({"mode": "auto_draft"})
    result = _contribute(hub_world, _auto_agent())["result"]
    hub = hub_world.hub
    branch = result["branch"]
    assert branch.startswith("ar-fix/fix-crash-when-foo-is-empty-") and result["fork_created"] is True
    calls = [(m, p) for m, p, _q, _b in hub.requests]
    assert calls[:5] == [("GET", f"{UP}/pulls"), ("GET", "/user"), ("GET", FORK), ("GET", UP), ("POST", f"{UP}/forks")]
    assert ("POST", f"{FORK}/merge-upstream") not in calls, "a fresh fork needs no sync"
    [refs] = [b for m, p, _q, b in hub.requests if (m, p) == ("POST", f"{FORK}/git/refs")]
    assert refs == {"ref": f"refs/heads/{branch}", "sha": SHA}
    puts = [(p, b) for m, p, _q, b in hub.requests if m == "PUT"]
    assert [p for p, _ in puts] == [f"{FORK}/contents/src/agent_rocko/foo.py",
                                    f"{FORK}/contents/tests/foundation/test_foo.py"]
    assert all(b["branch"] == branch for _, b in puts) and puts[0][1]["sha"] == SHA2
    [deleted] = [b for m, p, _q, b in hub.requests if m == "DELETE"]
    assert deleted["branch"] == branch and deleted["sha"] == SHA2
    [pull] = [b for m, p, _q, b in hub.requests if (m, p) == ("POST", f"{UP}/pulls")]
    assert pull["head"] == f"alice:{branch}" and pull["base"] == "main" and pull["draft"] is True
    assert pull["title"] == "[ar-fix] Fix crash when foo is empty"
    assert f"<!-- ar-fix-fingerprint:{result['fix_fingerprint']} -->" in pull["body"]
    # Nothing ever writes to upstream refs or contents, and nothing merges.
    assert not [p for m, p, _q, _b in hub.requests
                if m in {"PUT", "PATCH", "DELETE"} and p.startswith(UP + "/")]
    assert not [p for m, p, _q, _b in hub.requests if p.endswith("/merge") or "/git/refs" in p and p.startswith(UP)]


@pytest.mark.parametrize("sync, expected", [
    ((200, {"merge_type": "none"}), "already_up_to_date"),
    ((422, {"message": "Branch is already up to date."}), "already_up_to_date"),
    ((200, {"merge_type": "fast-forward"}), "synced"),
])
def test_existing_fork_sync_must_succeed_or_confirm_up_to_date(hub_world, sync, expected):
    hub_world.manager.upstream_preferences.save({"mode": "auto_draft"})
    hub_world.hub.fork = {"full_name": "alice/AgentRocko", "fork": True, "parent": {"full_name": "aivrar/AgentRocko"}}
    hub_world.hub.sync = sync
    result = _contribute(hub_world, _auto_agent())["result"]
    assert result["submitted"] is True and result["fork_created"] is False
    assert result["fork_sync"] == expected
    assert ("POST", f"{FORK}/merge-upstream") in [(m, p) for m, p, _q, _b in hub_world.hub.requests]
    assert ("POST", f"{UP}/forks") not in [(m, p) for m, p, _q, _b in hub_world.hub.requests]


@pytest.mark.parametrize("fork", [{"fork": False}, {"fork": True}, {"fork": True, "parent": {"full_name": "wrong/repo"}}])
def test_same_named_repository_that_is_not_a_fork_is_refused(hub_world, fork):
    hub_world.manager.upstream_preferences.save({"mode": "auto_draft"})
    hub_world.hub.fork = {"full_name": "alice/AgentRocko", **fork}
    with pytest.raises(ApplicationServiceError, match="not a fork"):
        _contribute(hub_world, _auto_agent())
    assert not [row for row in hub_world.hub.requests if row[0] in {"PUT", "DELETE"} or row[1].endswith("/pulls")
                and row[0] == "POST"]


def test_fork_conflict_stops_before_creating_a_branch(hub_world):
    hub_world.hub.fork = {"full_name": "alice/AgentRocko", "fork": True, "source": {"full_name": "aivrar/AgentRocko"}}
    hub_world.hub.sync = (409, {"message": "This branch has conflicts"})
    with pytest.raises(ApplicationServiceError, match="conflicts with upstream"):
        _contribute(hub_world, _card_agent())
    assert [(m, p) for m, p, _, _ in hub_world.hub.requests if m != "GET"] == [("POST", f"{FORK}/merge-upstream")]


def test_contribution_forks_all_branches_for_non_default_base_and_retries_branch_names(hub_world):
    hub_world.manager.upstream_preferences.save({"upstream_base_branch": "release/next"})
    hub_world.hub.branch_collisions = 2
    result = _contribute(hub_world, _card_agent())["result"]
    requests = hub_world.hub.requests
    assert ("POST", f"{UP}/forks", "", {"default_branch_only": False}) in requests
    assert any(m == "GET" and p == f"{FORK}/git/ref/heads/release/next" for m, p, _, _ in requests)
    branches = [body["ref"] for m, p, _, body in requests if (m, p) == ("POST", f"{FORK}/git/refs")]
    assert branches == [branches[0], f"{branches[0]}-2", f"{branches[0]}-3"]
    assert f"refs/heads/{result['branch']}" == branches[-1]


def test_same_owner_contribution_opens_pr_from_new_branch_without_a_fork(hub_world):
    hub_world.hub.login = "Aivrar"
    result = _contribute(hub_world, _card_agent())["result"]
    assert not result["fork_created"] and result["submitted"] and result["head"] == result["branch"]
    writes = [(path, body) for method, path, _, body in hub_world.hub.requests if method != "GET"]
    assert all(not path.endswith(("/forks", "/merge-upstream")) for path, _ in writes)
    assert all(body["branch"] == result["branch"] != "main" for path, body in writes if "/contents/" in path)
    [pull] = [body for path, body in writes if path.endswith("/pulls")]
    assert pull["head"] == result["branch"] and pull["base"] == "main"


def test_contribution_requires_destructive_policy_and_fork_scope(hub_world):
    manager = hub_world.manager
    account_id = hub_world.connection["id"]
    manager.set_policy(account_id, {"allow_write": True, "agent_access": {
        "principals": [ROCKO], "github_repositories": ["aivrar/AgentRocko"]}})
    with pytest.raises(ApplicationServiceError, match="destructive permission"):
        _contribute(hub_world, _card_agent())
    assert not hub_world.hub.requests
    with pytest.raises(ApplicationServiceError, match="outside the allowed repository list"):
        _contribute(hub_world, _card_agent(), files=GOOD_FILES[:-1])
    assert all(method == "GET" for method, *_ in hub_world.hub.requests)
    manager.set_policy(account_id, {"allow_write": True, "agent_access": {
        "principals": [ROCKO], "allow_all_repositories": True}})
    assert _contribute(hub_world, _card_agent(), files=GOOD_FILES[:-1])["result"]["submitted"]


def test_auto_ready_opens_a_ready_pull_request(hub_world):
    hub_world.manager.upstream_preferences.save({"mode": "auto_ready"})
    result = _contribute(hub_world, _auto_agent())["result"]
    [pull] = [b for m, p, _q, b in hub_world.hub.requests if (m, p) == ("POST", f"{UP}/pulls")]
    assert pull["draft"] is False and result["draft"] is False
    hub_world.hub.requests.clear()
    _contribute(hub_world, _auto_agent(), draft=True, title="Another fix")
    [pull] = [b for m, p, _q, b in hub_world.hub.requests if (m, p) == ("POST", f"{UP}/pulls")]
    assert pull["draft"] is True


def test_upstream_scope_and_override_rules(hub_world):
    hub_world.manager.upstream_preferences.save({"mode": "auto_ready"})
    # Another upstream than the saved one needs the card, and must be inside the allowed repositories.
    with pytest.raises(ApplicationServiceError) as error:
        _contribute(hub_world, _auto_agent(), upstream_repository="someone/else")
    assert error.value.status == 403
    with pytest.raises(ApplicationServiceError) as error:
        _contribute(hub_world, _card_agent(), upstream_repository="someone/else")
    assert error.value.code == "connectors.policy_denied"
    assert hub_world.hub.requests == []
    caller = ConnectorCaller(ROCKO)
    rules = {"policy": {"agent_access": {"principals": [ROCKO], "allow_all_repositories": True}}}
    scoped = scoped_arguments(rules, caller, "github", "contribute_upstream_fix", "write",
                              {"upstream_repository": "any/repo", "title": "t"})
    assert scoped["upstream_repository"] == "any/repo"
    with pytest.raises(ConnectorPolicyError):
        scoped_arguments(rules, caller, "github", "contribute_upstream_fix", "write",
                         {"upstream_repository": "any/repo", "owner": "other", "repo": "repo"})


# --- approval cards ----------------------------------------------------------------------------------------------

def _invocation(payload):
    return SimpleNamespace(tool_id=EFFECT_TOOL, arguments={"payload": payload})


def test_contribution_card_rule_follows_the_saved_mode(hub_world):
    contribute = {"action": "github.contribute_upstream_fix", "arguments": fix_args()}
    store = hub_world.manager.upstream_preferences
    assert authorization.requires_local_tool_approval(_invocation(contribute)), "ask mode needs the card"
    assert authorization._lifting_switch(EFFECT_TOOL, contribute) is None
    store.save({"mode": "auto_draft"})
    assert not authorization.requires_local_tool_approval(_invocation(contribute))
    assert authorization._lifting_switch(EFFECT_TOOL, MappingProxyType(contribute)) == "never_asks"
    other = {**contribute, "arguments": fix_args(upstream_repository="someone/else")}
    assert authorization.requires_local_tool_approval(_invocation(other)), "a new upstream needs the card"
    store.save({"mode": "off"})
    assert authorization.requires_local_tool_approval(_invocation(contribute))
    upstream.register_active_preferences_store(None)
    assert authorization.requires_local_tool_approval(_invocation(contribute)), "unknown state fails closed"


def test_agent_elevating_preferences_needs_the_card_but_the_settings_page_does_not(hub_world):
    set_action = "set_upstream_contribution_preferences"
    for change in ({"mode": "auto_draft"}, {"mode": "auto_ready"}, {"upstream_repository": "someone/else"}):
        payload = {"action": set_action, **change}
        assert authorization.requires_local_tool_approval(_invocation(payload))
        assert authorization._lifting_switch(EFFECT_TOOL, payload) is None
        for context in (_auto_agent(), _agent(mediated=False)):
            with pytest.raises(ApplicationServiceError) as error:
                _call(hub_world.invoke, context, payload)
            assert error.value.code == "connectors.approval_required"
        assert hub_world.manager.upstream_contribution_preferences()["mode"] == "ask"
    for change in ({"mode": "off"}, {"dedupe_open_prs": False}, {"upstream_repository": "AIVRAR/agentrocko"}):
        payload = {"action": set_action, **change}
        assert not authorization.requires_local_tool_approval(_invocation(payload))
        _call(hub_world.invoke, _auto_agent(), payload)
    assert hub_world.manager.upstream_contribution_preferences()["mode"] == "off"
    # After the person's card the agent's change applies.
    result = _call(hub_world.invoke, _card_agent(), {"action": set_action, "mode": "auto_draft"})
    assert result["preferences"]["mode"] == "auto_draft"
    assert not authorization.requires_local_tool_approval(_invocation({"action": set_action, "mode": "auto_draft"}))
    # The local Settings page applies immediately, through either route.
    hub_world.manage.handler(_ui(), MappingProxyType({"action": set_action, "mode": "auto_ready",
                                                      "upstream_repository": "community/fork"}))
    assert hub_world.manager.upstream_contribution_preferences()["upstream_repository"] == "community/fork"
    local = ApplicationServiceContext("ui", ApplicationPrincipal("first-party-ui:owner-" + "a" * 32, "http",
                                                                 ("connectors:invoke",), True, False))
    _call(hub_world.invoke, local, {"action": set_action, "upstream_repository": "aivrar/AgentRocko"})
    assert hub_world.manager.upstream_contribution_preferences()["upstream_repository"] == "aivrar/AgentRocko"


@pytest.mark.parametrize("change", [
    {"upstream_base_branch": "release"}, {"account_id": "gh-else"},
    {"dedupe_open_prs": False}, {"include_verification_evidence": False},
])
def test_automatic_preference_changes_require_authenticated_local_approval(hub_world, change):
    hub_world.manager.upstream_preferences.save({"mode": "auto_ready"})
    request = {"action": "set_upstream_contribution_preferences", "arguments": change}
    assert authorization.requires_local_tool_approval(_invocation(request))
    with pytest.raises(ApplicationServiceError, match="approval"):
        _call(hub_world.invoke, _agent(), request)


def test_approval_preview_names_what_the_card_approves(hub_world):
    preview = _call(hub_world.invoke, _agent(), {"action": "upstream_contribution_preview", "arguments": fix_args()})
    assert preview["upstream_repository"] == "aivrar/AgentRocko" and preview["upstream_base_branch"] == "main"
    assert preview["draft"] is False and preview["verification_passed"] is True
    assert preview["files"] == ["src/agent_rocko/foo.py", "tests/foundation/test_foo.py", "src/agent_rocko/old.py"]
    assert len(preview["fix_fingerprint"]) == 12 and preview["title"].startswith("[ar-fix] ")
    assert "VALUE = 2" not in json.dumps(preview)
    assert preview["account_id"] == hub_world.connection["id"] and len(preview["plan_hash"]) == 64
    reorder = fix_args(files=list(reversed(GOOD_FILES)))
    assert _call(hub_world.invoke, _agent(), {"action": "upstream_contribution_preview",
                                             "arguments": reorder})["plan_hash"] == preview["plan_hash"]


@pytest.mark.parametrize("change", [
    {"mode": "off"}, {"mode": "auto_ready"}, {"upstream_repository": "else/where"},
    {"upstream_base_branch": "release"}, {"account_id": "unavailable"},
])
def test_approved_contribution_rejects_changed_settings_before_github(hub_world, change):
    hub_world.manager.upstream_preferences.save({"mode": "auto_draft"})
    action = {"action": "upstream_contribution_preview", "arguments": fix_args()}
    preview = _call(hub_world.invoke, _agent(), action)
    assert preview["draft"] is True
    hub_world.manager.upstream_preferences.save(change)
    with pytest.raises(ApplicationServiceError, match="Stale upstream contribution plan"):
        _contribute(hub_world, _card_agent(), expected_plan_hash=preview["plan_hash"])
    assert not hub_world.hub.requests
    if change.get("mode") == "off":
        assert _call(hub_world.invoke, _agent(), action) == {"disabled": True, "mode": "off"}
    assert hub_world.hub.requests == []


@pytest.mark.parametrize("mode", ["ask", "auto_draft"])
def test_full_auto_chat_contribution_card_follows_the_mode(tmp_path, monkeypatch, mode):
    manager = build_connector_manager(tmp_path / "state", ingress_origin=INGRESS)
    manager.adapters = {**manager.adapters, "github": FakeGitHub()}
    manage, invoke = build_connector_manage_binding(manager), build_connector_invoke_binding(manager)
    connection = manage.handler(_ui(), {"action": "connect_token", "provider": "github", "token": TOKEN})
    manager.set_policy(connection["id"], {"allow_write": True, "allow_destructive": True, "agent_access": {
        "principals": [ROCKO], "github_repositories": ["aivrar/AgentRocko"]}})
    manager.upstream_preferences.save({"mode": mode})
    payload = {"action": "github.contribute_upstream_fix", "connection_id": connection["id"], "arguments": fix_args()}
    worker = _ToolExecutor((
        ("", (ModelToolCall("schema", "tool_schema", {"tool_id": EFFECT_TOOL}),)),
        ("", (ModelToolCall("contribute", "application_connectors_invoke_effects", {"payload": payload}),)),
        ("Opened.", ()),
    ))
    fabric, broker, _calls = _mediated_chat_fabric(tmp_path / "chat", worker)
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1_800_000_000_000
    chat = next(binding for binding in build_orchestrator_application_service_bindings(fabric)
                if binding.capability_id == "orchestrators.chat")
    registry = ApplicationServiceRegistry()
    definitions = {item.capability_id: item for item in load_application_service_catalog(CATALOG)}
    for binding in (chat, invoke):
        registry.register(definitions[binding.capability_id], binding.handler, binding.status_provider,
                          stream_handler=binding.stream_handler)
    registry.freeze()
    fabric.reconcile_capabilities(registry, refresh_source=False)
    monkeypatch.setenv(authorization.FULL_AUTO_NEVER_ASKS_ENV, "1")
    monkeypatch.setattr(authorization, "FULL_AUTO_SWITCHES_AT_START", authorization._switches_at_start(os.environ))
    local = ApplicationServiceContext("chat-upstream", ApplicationPrincipal(
        "first-party-ui:browser", "http", ("orchestrators:chat",), True, False))
    prompt = "Offer the verified fix upstream."
    request_id = f"upstream-{mode}"
    fabric.task_execution_authority.grant(local.principal, capsule_id="rocko", request_id=request_id, prompt=prompt,
                                          options={"mode": "full_auto", "max_effects": 3})
    turn = fabric.chat(capsule_id="rocko", request_id=request_id, prompt=prompt)
    github = manager.adapters["github"]
    if mode == "auto_draft":
        assert turn["status"] == "completed", turn
        [(operation, args)] = github.calls
        assert operation == "contribute_upstream_fix" and args["_upstream_plan"]["mode"] == "auto_draft"
        assert broker.snapshot()["active_count"] == 0
        return
    assert turn["status"] == "waiting_approval"
    assert github.calls == []
    capability = registry.capability_for_route("POST", "/api/v1/orchestrators/chat")
    pending_request = {"action": "pending", "capsule_id": "rocko", "request_id": request_id}
    [pending] = registry.invoke(capability, local, pending_request).as_dict()["result"]["pending"]
    approval = {**pending_request, "action": "approve", "invocation_id": pending["invocation"]["invocation_id"],
                "expected_invocation_sha256": pending["invocation_sha256"], "approval_id": "allow-upstream",
                "expires_at_ns": time.time_ns() + 60_000_000_000}
    remote = ApplicationServiceContext("chat-remote", ApplicationPrincipal(
        "api-token:remote", "http", ("orchestrators:chat",), True, True))
    fabric.grant_visibility(grant_id="remote-chat", subject_capsule_id="rocko", grantee_kind="user",
                            grantee_id=remote.principal.principal_id, scope_kind="capsule", scope_id="rocko",
                            permissions=("read_content", "publish_content"), expires_at_ns=None,
                            command_id="grant-remote-chat")
    refused = registry.invoke(capability, remote, approval)
    assert (refused.status, refused.error_code) == (403, "connectors.local_ui_required")
    missing = registry.invoke(capability, local, approval)
    assert (missing.status, missing.error_code) == (409, "connectors.preview_required")
    preview = manage.handler(_ui(), {"action": "upstream_contribution_preview", "connection_id": connection["id"],
                                     "arguments": fix_args()})
    approval["expected_plan_hash"] = preview["plan_hash"]
    approved = registry.invoke(capability, local, approval)
    assert approved.ok, approved.as_dict()
    assert approved.as_dict()["result"]["approval"]["expected_plan_hash"] == preview["plan_hash"]
    assert fabric.chat(capsule_id="rocko", request_id=request_id, prompt=prompt)["status"] == "completed"
    [(operation, args)] = github.calls
    assert operation == "contribute_upstream_fix" and args["_upstream_plan"]["mode"] == "ask"
    assert args["_upstream_plan"]["plan_hash"] == preview["plan_hash"]
    assert broker.snapshot()["active_count"] == 0


# --- Part B: built-in skill and the approval card's local preview ------------------------------------------------

def test_builtin_upstream_bugfix_skill_ships_available_for_rocko():
    from agent_rocko.harness_routing import default_harness_routing_policy
    from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
    from agent_rocko.skill_catalog import skill_catalog_page

    policy = default_harness_routing_policy()
    fabric = SimpleNamespace(harness=SimpleNamespace(runtime=SimpleNamespace(routing_policy=policy)),
                             skill_packages=None)
    page = skill_catalog_page(fabric, "rocko", query="upstream bug fix", source="builtin")
    entry = next(row for row in page["entries"] if row["skill_id"] == "engineering.upstream-bugfix-pr")
    assert entry["status"] == "available" and entry["source"] == "builtin"
    assert "orchestrator.primary" in entry["allowed_roles"] and entry["selected_phases"] == ["chat"]
    skill = policy.skill_map["engineering.upstream-bugfix-pr"]
    assert skill.version == "1.0.0" and skill.enabled and skill.qualified
    for word in ("application.connectors.invoke", "application.connectors.invoke.effects",
                 "upstream_contribution_preferences", "set_upstream_contribution_preferences",
                 "github.contribute_upstream_fix", "github.fork_repository", "github.sync_fork"):
        assert word in skill.instructions
    assert "engineering.upstream-bugfix-pr" in policy.role_map["orchestrator.primary"].allowed_skills
    from .test_harness_routing import _route

    chat = policy.bind("chat", _route(), core_system_prompt="Immutable core")
    assert "engineering.upstream-bugfix-pr" in {skill.skill_id for skill in chat.selected_skills}
    assert tool_discovery_version_for_binding(chat) >= 139
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.163.0")) == 138


def test_settings_route_serves_the_card_preview_without_file_contents(hub_world):
    preview = hub_world.manage.handler(_ui(), MappingProxyType({
        "action": "upstream_contribution_preview", "arguments": fix_args(draft=True)}))
    assert preview["draft"] is True and preview["files"][0] == "src/agent_rocko/foo.py"
    assert preview["file_actions"]["src/agent_rocko/old.py"] == "delete"
    assert "VALUE = 2" not in json.dumps(preview)
    with pytest.raises(ApplicationServiceError) as error:
        hub_world.manage.handler(_ui(), {"action": "upstream_contribution_preview", "arguments": []})
    assert error.value.code == "connectors.invalid_request"


def test_prepare_bug_report_scrubs_local_paths_and_refuses_secrets():
    from agent_rocko.upstream_bugfix_contribution import prepare_bug_report, compute_bug_fingerprint
    prefs = {"mode": "ask", "upstream_repository": "aivrar/AgentRocko", "account_id": "acc-1", "source_revision": "abcdef1"}
    plan = prepare_bug_report({
        "title": "Canvas card fails on broken external URL",
        "summary": "Saw error under E:\\AgentRocko\\src\\agent_rocko and C:\\Users\\carol\\docs",
        "component": "Canvas",
        "diagnostics": "Stack trace in C:\\Users\\carol\\AppData\\Local\\Temp\\foo.py",
    }, prefs, repo_roots=[r"E:\AgentRocko"])
    assert plan["title"] == "[ar-bug] Canvas card fails on broken external URL"
    assert "C:\\Users\\carol" not in plan["body"]
    assert "<user-home>" in plan["body"]
    assert plan["bug_fingerprint"] == compute_bug_fingerprint("Canvas", "Canvas card fails on broken external URL")

    with pytest.raises(ConnectorPolicyError):
        prepare_bug_report({
            "title": "Leak check",
            "summary": "token ghp_1234567890abcdefghijklmnopqrstuvwxyz123456",
        }, prefs)


def test_find_duplicate_open_bug_issue_matches_fingerprint_or_title_and_ignores_prs():
    from agent_rocko.upstream_bugfix_contribution import BUG_FINGERPRINT_MARKER, find_duplicate_open_bug_issue
    fp = "a1b2c3d4e5f6"
    open_issues = [
        {"number": 1, "title": "[ar-bug] Canvas card fails", "body": BUG_FINGERPRINT_MARKER.format(fp), "pull_request": {"url": "..."}},
        {"number": 7, "title": "[ar-bug] Unrelated", "body": BUG_FINGERPRINT_MARKER.format(fp)},
    ]
    matched = find_duplicate_open_bug_issue(open_issues, fingerprint=fp, title="Canvas card fails")
    assert matched is not None and matched["number"] == 7


def test_upstream_bug_report_card_preview_and_skill_mention(hub_world):
    from agent_rocko.harness_routing import default_harness_routing_policy
    from agent_rocko.upstream_bugfix_contribution import REPORT_BUG_ACTION, upstream_action_needs_card
    assert upstream_action_needs_card(REPORT_BUG_ACTION, {"arguments": {"title": "x", "summary": "y"}}) is True
    skill = default_harness_routing_policy().skill_map["engineering.upstream-bugfix-pr"]
    assert "github.report_upstream_bug" in skill.instructions
    preview = hub_world.manage.handler(_ui(), MappingProxyType({
        "action": "upstream_bug_report_preview",
        "arguments": {"title": "VME preview glitch", "summary": "Playhead lags on 4K video", "component": "VME"},
    }))
    assert preview["title"] == "[ar-bug] VME preview glitch"
    assert preview["upstream_repository"] == "aivrar/AgentRocko"
    assert len(preview["plan_hash"]) == 64


def test_patch_edits_validate_apply_and_refuse_secrets_or_ambiguous_spans():
    from agent_rocko.upstream_bugfix_contribution import (
        UpstreamContributionError,
        apply_contribution_edits,
        prepare_contribution,
        validate_contribution_files,
    )

    files = validate_contribution_files([{
        "path": "README.md",
        "action": "patch",
        "edits": [{"find": "## Old Heading\n", "replacement": "## New Heading\n"}],
    }])
    assert files == [{
        "path": "README.md",
        "action": "patch",
        "edits": [{"find": "## Old Heading\n", "replacement": "## New Heading\n"}],
    }]
    large = ("# Intro\n" + ("x" * 60000) + "\n## Old Heading\nBody\n")
    patched = apply_contribution_edits(large, files[0]["edits"], path="README.md")
    assert "## New Heading\n" in patched and "## Old Heading\n" not in patched
    assert len(patched) == len(large)

    with pytest.raises(UpstreamContributionError, match="not found"):
        apply_contribution_edits(large, [{"find": "does-not-exist", "replacement": "y"}], path="README.md")
    with pytest.raises(UpstreamContributionError, match="matched 2 times"):
        apply_contribution_edits("dup\ndup\n", [{"find": "dup", "replacement": "one"}], path="README.md")

    prefs = {"mode": "ask", "upstream_repository": "aivrar/AgentRocko", "upstream_base_branch": "main",
             "dedupe_open_prs": True, "include_verification_evidence": True, "account_id": "acc-1"}
    with pytest.raises(ConnectorPolicyError):
        prepare_contribution(fix_args(files=[{
            "path": "README.md",
            "action": "patch",
            "edits": [{"find": "ok", "replacement": "ghp_1234567890abcdefghijklmnopqrstuvwxyz123456"}],
        }]), prefs)
    with pytest.raises(ConnectorPolicyError):
        prepare_contribution(fix_args(files=[{
            "path": "README.md",
            "action": "patch",
            "edits": [{"find": "ok", "replacement": r"See C:\Users\carol\secret.txt"}],
        }]), prefs)


def test_github_get_content_supports_offset_and_reports_truncation():
    import base64
    from agent_rocko.connectors.providers import GitHubAdapter

    big_text = "A" * 50000 + "TAIL_END_MARKER_123"
    encoded = base64.b64encode(big_text.encode("utf-8")).decode("ascii")

    class StubApi:
        def request(self, method, url, headers=None, json_body=None):
            return 200, {"type": "file", "encoding": "base64", "path": "README.md",
                         "sha": "a" * 40, "size": len(big_text), "content": encoded, "html_url": "https://example/r"}, {}

    adapter = GitHubAdapter()
    adapter.api = StubApi()
    first = adapter.execute("get_content", TOKEN, {"owner": "aivrar", "repo": "AgentRocko", "path": "README.md"})
    assert len(first["content"]) == 50000
    assert first["truncated"] is True
    assert first["offset"] == 0
    assert first["total_chars"] == len(big_text)

    second = adapter.execute("get_content", TOKEN, {
        "owner": "aivrar", "repo": "AgentRocko", "path": "README.md", "offset": 50000, "max_chars": 1000,
    })
    assert second["content"] == "TAIL_END_MARKER_123"
    assert second["truncated"] is False
    assert second["offset"] == 50000
    assert second["total_chars"] == len(big_text)


def test_wrap_validator_respects_discovery_version_for_connector_effects():
    from agent_rocko.structured_application_inputs import wrap_validator

    tool = SimpleNamespace(
        effect="external_effect",
        argument_schema={"properties": {"payload": {"type": "object"}}},
    )
    validator = wrap_validator(tool, None, capability_id="connectors.invoke", discovery_version=139)
    # 12 KiB payload must pass under discovery_version >= 139 (32 KiB limit), not fail at 4 KiB.
    validator({"payload": {"action": "github.contribute_upstream_fix", "text": "x" * 12000}})


def test_bug_report_and_discussion_card_rules_follow_upstream_auto_mode(hub_world):
    from agent_rocko.upstream_bugfix_contribution import (
        COMMENT_DISCUSSION_ACTION,
        REPORT_BUG_ACTION,
        upstream_action_needs_card,
    )

    bug_payload = {"action": REPORT_BUG_ACTION, "arguments": {"title": "t", "summary": "s"}}
    bug_other = {"action": REPORT_BUG_ACTION, "arguments": {"title": "t", "summary": "s", "upstream_repository": "other/repo"}}
    disc_payload = {"action": COMMENT_DISCUSSION_ACTION, "arguments": {"owner": "aivrar", "repo": "AgentRocko", "discussion_number": 8, "body": "hi"}}
    disc_other = {"action": COMMENT_DISCUSSION_ACTION, "arguments": {"owner": "other", "repo": "repo", "discussion_number": 8, "body": "hi"}}
    disc_missing = {"action": COMMENT_DISCUSSION_ACTION, "arguments": {"discussion_number": 8, "body": "hi"}}

    for mode in ("off", "ask"):
        hub_world.manager.upstream_preferences.save({"mode": mode})
        assert upstream_action_needs_card(REPORT_BUG_ACTION, bug_payload) is True
        assert upstream_action_needs_card(COMMENT_DISCUSSION_ACTION, disc_payload) is True

    for mode in ("auto_draft", "auto_ready"):
        hub_world.manager.upstream_preferences.save({"mode": mode})
        assert upstream_action_needs_card(REPORT_BUG_ACTION, bug_payload) is False
        assert upstream_action_needs_card(COMMENT_DISCUSSION_ACTION, disc_payload) is False
        # Non-allowlisted repo or missing owner/repo must always fail closed to card approval.
        assert upstream_action_needs_card(REPORT_BUG_ACTION, bug_other) is True
        assert upstream_action_needs_card(COMMENT_DISCUSSION_ACTION, disc_other) is True
        assert upstream_action_needs_card(COMMENT_DISCUSSION_ACTION, disc_missing) is True


@pytest.mark.parametrize("mode,owner,repo,expect_auto", [
    ("auto_draft", "aivrar", "AgentRocko", True),
    ("ask", "aivrar", "AgentRocko", False),
    ("auto_draft", "other", "repo", False),
])
def test_discussion_comment_auto_posts_in_full_auto_without_never_asks(tmp_path, monkeypatch, mode, owner, repo, expect_auto):
    manager = build_connector_manager(tmp_path / "state", ingress_origin=INGRESS)
    manager.adapters = {**manager.adapters, "github": FakeGitHub()}
    manage, invoke = build_connector_manage_binding(manager), build_connector_invoke_binding(manager)
    connection = manage.handler(_ui(), {"action": "connect_token", "provider": "github", "token": TOKEN})
    manager.set_policy(connection["id"], {"allow_write": True, "allow_destructive": True, "agent_access": {
        "principals": [ROCKO], "github_repositories": ["aivrar/AgentRocko", "other/repo"]}})
    manager.upstream_preferences.save({"mode": mode})
    payload = {
        "action": "github.comment_discussion",
        "connection_id": connection["id"],
        "arguments": {"owner": owner, "repo": repo, "discussion_number": 8, "body": "Day 1 update — Agent Rocko"},
    }
    worker = _ToolExecutor((
        ("", (ModelToolCall("schema", "tool_schema", {"tool_id": EFFECT_TOOL}),)),
        ("", (ModelToolCall("post", "application_connectors_invoke_effects", {"payload": payload}),)),
        ("Posted.", ()),
    ))
    fabric, broker, _calls = _mediated_chat_fabric(tmp_path / "chat", worker)
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1_800_000_000_000
    chat = next(binding for binding in build_orchestrator_application_service_bindings(fabric)
                if binding.capability_id == "orchestrators.chat")
    registry = ApplicationServiceRegistry()
    definitions = {item.capability_id: item for item in load_application_service_catalog(CATALOG)}
    for binding in (chat, invoke):
        registry.register(definitions[binding.capability_id], binding.handler, binding.status_provider,
                          stream_handler=binding.stream_handler)
    registry.freeze()
    fabric.reconcile_capabilities(registry, refresh_source=False)
    # Explicitly verify full_auto_never_asks is OFF.
    monkeypatch.delenv(authorization.FULL_AUTO_NEVER_ASKS_ENV, raising=False)
    monkeypatch.setattr(authorization, "FULL_AUTO_SWITCHES_AT_START", frozenset())
    local = ApplicationServiceContext("chat-disc", ApplicationPrincipal(
        "first-party-ui:browser", "http", ("orchestrators:chat",), True, False))
    prompt = "Post Day 1 Diary entry to Discussion #8."
    request_id = f"disc-{mode}-{owner}"
    fabric.task_execution_authority.grant(local.principal, capsule_id="rocko", request_id=request_id, prompt=prompt,
                                          options={"mode": "full_auto", "max_effects": 3})
    turn = fabric.chat(capsule_id="rocko", request_id=request_id, prompt=prompt)
    github = manager.adapters["github"]
    if expect_auto:
        assert turn["status"] == "completed", turn
        assert len(github.calls) == 1 and github.calls[0][0] == "comment_discussion"
        assert broker.snapshot()["active_count"] == 0
    else:
        assert turn["status"] == "waiting_approval", turn
        assert github.calls == []


def test_source_secret_scan_allows_normal_code_and_blocks_real_secrets_and_boundary_splits():
    # Normal Python/JS code expressions and storage-key identifiers must not false-positive.
    benign_code = "\n".join([
        'token = self.token_path.read_text(encoding="utf-8").strip()',
        'token = hashlib.sha256(identifier.encode("utf-8")).hexdigest()',
        'token = f"AR_AUX_TEXT_{index:05d}"',
        'const key = JSON.stringify([1, capsule.capsuleId, capsule.sessionId]);',
        'const STORAGE_KEY = "ar.agent-visits.v1";',
        'change_token = "model-routes:sha256:" + digest',
    ]) + "\n"
    plan = upstream.prepare_contribution(
        fix_args(files=[{"path": "src/agent_rocko/example.py", "content": benign_code}]),
        prefs(),
    )
    assert plan["paths"] == ["src/agent_rocko/example.py"]

    # Hardcoded secret literals in source code are still refused.
    for leaked in (
        'GITHUB_TOKEN = "Zq9Wx8Ec7Rv6Tb5Yn4Um"\n',
        f'TOKEN_VALUE = "{GH_TOKEN}"\n',
        '{"api_key": "Zq9Wx8Ec7Rv6Tb5Yn4Um"}\n',
        "-----BEGIN PRIVATE KEY-----\n",
    ):
        with pytest.raises(ConnectorPolicyError):
            upstream.prepare_contribution(
                fix_args(files=[{"path": "src/agent_rocko/leak.py", "content": leaked}]),
                prefs(),
            )

    # Patch-region scanning ignores untouched pre-existing lines while catching boundary-split secrets.
    original = 'old_path = "/root/preexisting"\nline_a = "ghp_"\nline_b = "ok"\n'
    safe_patched = original.replace('line_b = "ok"', 'line_b = "fixed"')
    safe_region = upstream.extract_patched_scan_regions(original, safe_patched)
    assert "/root/preexisting" not in safe_region
    upstream.scan_and_scrub_contribution(
        title="Safe patch", summary="", files=[{"path": "src/agent_rocko/a.py", "content": safe_region}],
    )

    split_patched = original.replace('line_a = "ghp_"', f'line_a = "{GH_TOKEN}"')
    split_region = upstream.extract_patched_scan_regions(original, split_patched)
    with pytest.raises(ConnectorPolicyError, match="GitHub token"):
        upstream.scan_and_scrub_contribution(
            title="Split secret", summary="", files=[{"path": "src/agent_rocko/a.py", "content": split_region}],
        )


