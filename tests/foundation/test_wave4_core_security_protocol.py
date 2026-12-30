"""Release v0.1.66, core track 1: network settings, ACP/stdio, Settings, workspace, ingress and publication fixes."""
from __future__ import annotations

import ast
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import protocol_stdio, remote_ingress, server_access, workspace_materialization
from agent_rocko import workspace_commands, workspace_session_bindings
from agent_rocko.acp_server import _rpc_id
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceBinding,
    ApplicationCapabilityStatus,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.git_publication_application_services import build_git_publication_application_service_bindings
from agent_rocko.git_publication_authority import GitPublicationAuthorityError, ReviewedGitPublicationAuthority
from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressError
from agent_rocko.server_access import ServerAccessManager
from agent_rocko.settings_application_services import (
    _default_scope_authorizer,
    build_settings_application_service_bindings,
    first_party_scope_authorizer,
)
from agent_rocko.settings_authority import SettingsAuthority
from agent_rocko.settings_contracts import SettingScope, SettingsConflict
from agent_rocko.workspace_experiment_application_services import (
    build_workspace_experiment_application_service_bindings,
    project_patch_for,
    write_back_for,
)
from agent_rocko.workspace_experiments import (
    WorkspaceExperimentAuthority,
    WorkspaceExperimentConflict,
    _relative_path,
)
from agent_rocko.workspace_materialization import (
    PATCH_FILE,
    experiment_cleanup_review,
    experiment_root,
    materialize_checkpoint,
    project_patch,
)

from .test_acp_server import _initialize, _new, _server
from .test_acp_stdio_cancellation import Blocking, line

LAN = "192.168.7.20"
OFF = {"enabled": False, "listen_address": "", "public_host": ""}


# 1. server_access -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("address", [
    "10.0.0.2 -AllowPublicProfile", "127.0.0.1", "0.0.0.0", "224.0.0.1", "10.0.0", "::1", "10.0.0.2\n"])
def test_disabled_network_settings_still_refuse_an_invalid_interface(tmp_path, address):
    manager = ServerAccessManager(tmp_path)
    with pytest.raises(ValueError):
        manager.configure({**OFF, "listen_address": address})
    assert manager.config == OFF


def test_disabled_network_settings_check_the_host_and_accept_empty_fields(tmp_path):
    manager = ServerAccessManager(tmp_path)
    for host in ("a b", "-x", "127.0.0.1", "10.0.0.2 -Remove"):
        with pytest.raises(ValueError):
            manager.configure({**OFF, "public_host": host})
    assert manager.configure(OFF)["config"] == OFF
    kept = {"enabled": False, "listen_address": LAN, "public_host": "rocko.lan"}
    assert manager.configure(kept)["config"] == kept


def _windows_manager(tmp_path, monkeypatch, config):
    monkeypatch.setenv("WSL_DISTRO_NAME", "AgentRocko")
    monkeypatch.setattr(server_access.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="C:\\path\n"))
    manager = ServerAccessManager(tmp_path)
    (manager.root / "network-ca.pem").write_bytes(b"certificate")
    manager.config = config
    return manager


@pytest.mark.parametrize("field", ["listen_address", "public_host"])
@pytest.mark.parametrize("value", ["10.0.0.2 -AllowPublicProfile", "127.0.0.1", "0.0.0.0", "239.1.1.1"])
def test_the_elevated_windows_command_takes_only_concrete_addresses(tmp_path, monkeypatch, field, value):
    manager = _windows_manager(tmp_path, monkeypatch, {"enabled": False, "listen_address": LAN, "public_host": LAN})
    command = manager.windows_command()
    assert (command["listen_address"], command["connect_address"], command["port"]) == (LAN, LAN, 10190)
    manager.config = {**manager.config, field: value}
    with pytest.raises(ValueError):
        manager.windows_command()


def test_network_changes_and_windows_setup_exclude_each_other(tmp_path, monkeypatch):
    manager = ServerAccessManager(tmp_path)
    entered, leave, seen = threading.Event(), threading.Event(), []

    def slow_write(path, value):
        entered.set()
        assert leave.wait(5)

    monkeypatch.setattr(server_access, "write_document", slow_write)
    changed = {"enabled": False, "listen_address": LAN, "public_host": LAN}
    worker = threading.Thread(target=lambda: seen.append(manager.configure(changed)))
    worker.start()
    assert entered.wait(5)
    with pytest.raises(RuntimeError, match="already running"):
        manager.apply_windows_forwarding()  # Before: it passed here and read the settings while they changed.
    leave.set()
    worker.join(5)
    assert seen[0]["config"] == changed and not manager._windows_lock.locked()

    def during_setup(**_):
        with pytest.raises(RuntimeError, match="still in progress"):
            manager.configure(OFF)
        return {}

    monkeypatch.setattr(manager, "_apply_windows_forwarding", during_setup)
    manager.apply_windows_forwarding()
    with pytest.raises(ValueError):
        manager.configure({**OFF, "listen_address": "bad"})
    assert not manager._windows_lock.locked() and manager.config == changed


# 2. ACP and stdio -----------------------------------------------------------------------------------------------

def test_a_lone_surrogate_id_is_an_invalid_request(tmp_path):
    for value in ("\ud800", "a\udfffb"):
        with pytest.raises(ValueError, match="Unicode"):
            _rpc_id(value)
    assert _rpc_id("caf\u00e9 \U0001f600") == "caf\u00e9 \U0001f600"
    server = _server(tmp_path)[0]
    reply = json.loads(server.handle_json(b'{"jsonrpc":"2.0","id":"\\ud800","method":"initialize","params":{}}'))
    assert reply["error"]["code"] == -32600 and reply["id"] is None


def test_a_surrogate_id_while_a_prompt_runs_does_not_end_the_connection(tmp_path):
    worker = Blocking()
    server = _server(tmp_path, worker=worker)[0]
    _initialize(server)
    session = _new(server, tmp_path / "workspace")["result"]["sessionId"]
    params = {"sessionId": session, "prompt": [{"type": "text", "text": "Wait"}]}
    content = (line("session/prompt", params, "first") + line("session/prompt", params, "\ud800")
               + line("session/prompt", params, "second") + line("session/cancel", {"sessionId": session}))

    class Source(io.BytesIO):
        def readline(self, *args):
            if self.tell():
                assert worker.started.wait(5)
            return super().readline(*args)

    target = io.BytesIO()
    writer = protocol_stdio.JsonLineWriter(target, max_message_bytes=1 << 20)
    server.send_notification = writer.write
    assert protocol_stdio.serve_acp_json_lines(server, Source(content), writer) == 4
    replies = {row["id"]: row for row in map(json.loads, target.getvalue().splitlines()) if "id" in row}
    assert replies[None]["error"]["code"] == -32600
    assert "active prompt" in replies["second"]["error"]["message"]
    assert replies["first"]["result"] == {"stopReason": "cancelled"}


def test_a_relative_cwd_is_refused_even_when_it_exists(tmp_path, monkeypatch):
    server = _server(tmp_path)[0]
    monkeypatch.chdir(tmp_path)
    assert Path("workspace").is_dir()
    for value in ("workspace", ".", "./workspace"):
        with pytest.raises(ValueError, match="absolute"):
            server._normalize_cwd(value)
    assert server._normalize_cwd(str(tmp_path / "workspace")) == (tmp_path / "workspace").resolve()


@pytest.mark.parametrize("survivors", [(), ("process",)])
def test_a_clean_acp_exit_removes_only_its_own_lifecycle_store(tmp_path, survivors):
    own = tmp_path / ("acp-stdio-" + "a" * 24 + ".sqlite3")
    other = tmp_path / ("acp-stdio-" + "b" * 24 + ".sqlite3")
    own.write_bytes(b"x")
    other.write_bytes(b"x")
    containment = SimpleNamespace(database_path=own, stop_all=lambda **_: ((), survivors, ()))
    composition = protocol_stdio.AcpStdioComposition(None, None, containment)
    if survivors:
        with pytest.raises(protocol_stdio.ProtocolStdioError):
            composition.stop_owned_processes()
    else:
        composition.stop_owned_processes()
    assert own.exists() is bool(survivors) and other.exists()


def test_the_real_containment_store_is_removed_after_a_clean_stop(tmp_path):
    from agent_rocko.distro_containment import DistroProcessContainment
    name = "acp-stdio-" + "c" * 24
    containment = DistroProcessContainment(tmp_path / f"{name}.sqlite3", distro_instance_id=name)
    assert containment.database_path.exists()
    protocol_stdio.AcpStdioComposition(None, None, containment).stop_owned_processes()
    assert list(tmp_path.glob("acp-stdio-*")) == []
    shared = DistroProcessContainment(tmp_path / "distro.sqlite3", distro_instance_id="distro")
    protocol_stdio.AcpStdioComposition(None, None, shared).stop_owned_processes()
    assert shared.database_path.exists()  # Only a connection's own store is ever removed.


# 3. Settings ----------------------------------------------------------------------------------------------------

def _caller(principal_id, *, remote=False):
    return ApplicationServiceContext("settings", ApplicationPrincipal(
        principal_id, "http" if remote or principal_id.startswith("first-party-ui:") else "internal", (), True, remote))


@pytest.mark.parametrize("authorize", [_default_scope_authorizer, first_party_scope_authorizer])
def test_settings_scopes_for_remote_page_and_capsule_callers(authorize):
    app, capsule = SettingScope("app", "agent-rocko"), SettingScope("capsule", "rocko")
    page, owner = _caller("first-party-ui:one"), _caller("capsule/rocko")
    for remote in (_caller("client", remote=True), _caller("first-party-ui:one", remote=True),
                   _caller("capsule/rocko", remote=True)):
        assert authorize(remote, app, False) and not authorize(remote, app, True)
        assert not authorize(remote, capsule, False) and not authorize(remote, capsule, True)
    for local in (page, owner):
        assert authorize(local, app, True)
        assert authorize(local, capsule, False) and authorize(local, capsule, True)
    assert not authorize(_caller("capsule/other"), capsule, False)
    assert not authorize(_caller("alice"), capsule, True)
    assert not authorize(page, SettingScope("app", "something-else"), False)
    assert not authorize(page, SettingScope("project", "one"), False)


def test_consensus_settings_save_for_one_capsule_and_remote_app_writes_are_refused(tmp_path):
    manage = build_settings_application_service_bindings(
        SettingsAuthority(tmp_path), scope_authorizer=first_party_scope_authorizer)[0].handler
    request = {"action": "apply", "scope": "capsule:rocko", "expected_revision": 0, "idempotency_key": "one",
               "dry_run": False, "changes": [{"operation": "set", "key": "consensus.width", "value": 3}]}
    assert manage(_caller("first-party-ui:one"), request)["current_revision"] == 1
    with pytest.raises(ApplicationServiceError) as refused:
        manage(_caller("client", remote=True), {**request, "scope": "app:agent-rocko"})
    assert refused.value.code == "settings.scope_forbidden" and refused.value.status == 403


def _apply(authority, scope, actor, key="shared-key", value="mono", revision=0):
    return authority.apply(scope, expected_revision=revision, idempotency_key=key, actor_id=actor,
                           changes=[{"operation": "set", "key": "appearance.theme", "value": value}])


def test_one_callers_idempotency_key_never_blocks_anothers(tmp_path):
    authority = SettingsAuthority(tmp_path)
    first = _apply(authority, "user:alice", "alice")
    assert _apply(authority, "user:bob", "bob")["current_revision"] == 1
    assert _apply(authority, "app:agent-rocko", "alice")["current_revision"] == 1
    assert _apply(authority, "user:alice", "alice") == first  # An exact retry still replays.
    assert authority.scope_revision("user:alice") == 1
    with pytest.raises(SettingsConflict) as conflict:
        _apply(authority, "user:alice", "alice", value="daylight", revision=1)
    assert conflict.value.conflict_kind == "idempotency"
    # In one shared scope another caller's key never refuses a valid change; a stale one is named a key conflict.
    with pytest.raises(SettingsConflict) as stale:
        _apply(authority, "app:agent-rocko", "bob", value="daylight")
    assert (stale.value.conflict_kind, stale.value.current_revision) == ("idempotency", 1)
    assert _apply(authority, "app:agent-rocko", "bob", value="daylight", revision=1)["current_revision"] == 2
    event = authority.read_events([SettingScope("user", "alice")])["events"][0]
    assert event["idempotency_key"] == "shared-key"  # The person's own key, not the stored one.


def test_a_receipt_saved_before_keys_were_scoped_still_replays(tmp_path):
    authority = SettingsAuthority(tmp_path)
    first = _apply(authority, "user:alice", "alice")
    connection = sqlite3.connect(authority.database_path)
    connection.execute("UPDATE settings_commands SET idempotency_key='shared-key'")
    connection.commit()
    connection.close()
    authority = SettingsAuthority(tmp_path)  # The same schema opens as it is.
    assert _apply(authority, "user:alice", "alice") == first
    assert _apply(authority, "user:bob", "bob")["current_revision"] == 1


# 4. ApplicationServiceError -------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["x" * 5000, "\u00e9" * 1024, "a" + "\U0001f600" * 700, "\u20ac" * 900 + "\ud800"])
def test_long_multibyte_errors_are_bounded_in_bytes(text):
    error = ApplicationServiceError("system.failed", text)
    assert 1020 < len(error.message.encode("utf-8")) <= 1024 and "\ufffd" not in error.message

    def fail(_context, _payload):
        raise error

    registry = build_application_service_registry((ApplicationServiceBinding(
        "settings.read", fail,
        lambda: ApplicationCapabilityStatus("settings.read", "available", "ready", "verified", True)),))
    context = ApplicationServiceContext("r", ApplicationPrincipal.internal("alice", ("settings:read",)))
    result = registry.invoke("settings.read", context, {})
    assert (result.error_code, result.error_message) == ("system.failed", error.message)
    assert ApplicationServiceError("system.failed", "short \u00e9").message == "short \u00e9"


# 5. Workspace copies --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/etc/passwd", "\\server\\share", "C:/x", "C:x", "file.txt:stream", "a/b:c"])
def test_absolute_drive_and_stream_paths_are_refused(path):
    with pytest.raises(ValueError):
        _relative_path(path)


def test_ordinary_relative_paths_are_normalized_as_before():
    assert _relative_path("src\\app.py") == "src/app.py" and _relative_path("./a/") == "a"
    assert _relative_path(".") == "."


EXPERIMENT = "project-one"


def _project(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.txt").write_bytes(b"one\n")
    authority = WorkspaceExperimentAuthority(tmp_path / "state" / "experiments.sqlite3", workspace_root=source,
                                             artifact_store=ProductArtifactStore(tmp_path / "artifacts"))
    checkpoint = authority.capture_checkpoint(["a.txt"], created_by="user")
    materialize_checkpoint(authority, checkpoint["snapshot_id"], experiment_id=EXPERIMENT, created_by="user")
    return authority, experiment_root(authority, EXPERIMENT)


def test_cleanup_accepts_a_full_copy_with_its_patch_and_an_unfinished_edit(tmp_path, monkeypatch):
    authority, copy = _project(tmp_path)
    monkeypatch.setattr(workspace_materialization, "MAX_WORKSPACE_SNAPSHOT_FILES", 1)
    monkeypatch.setattr(workspace_materialization, "MAX_WORKSPACE_SNAPSHOT_BYTES", 4)
    receipt = (copy.parent / "receipt.json").stat().st_size
    monkeypatch.setattr(workspace_materialization, "MAX_WORKSPACE_MANIFEST_BYTES", receipt)
    monkeypatch.setattr(workspace_materialization, "MAX_PATCH_BYTES", 2000)
    monkeypatch.setattr(workspace_materialization, "MAX_EDIT_STAGING_BYTES", 100)
    monkeypatch.setattr(workspace_materialization, "MAX_IMAGE_BYTES", 3000)
    (copy.parent / PATCH_FILE).write_bytes(b"p" * 2000)
    edit = copy.parent / ".workspace-edit.pending"
    edit.write_bytes(b"e" * 3000)
    # The receipt reader has its own bound on the same constant; only the review's sums are under test.
    review = experiment_cleanup_review(authority, EXPERIMENT)
    assert review["file_count"] == 4 and review["reclaimable_bytes"] == 4 + receipt + 5000
    edit.write_bytes(b"e" * 3001)
    with pytest.raises(ValueError, match="bound"):
        experiment_cleanup_review(authority, EXPERIMENT)
    edit.write_bytes(b"")
    (copy.parent / "spare").write_bytes(b"")
    assert experiment_cleanup_review(authority, EXPERIMENT)["file_count"] == 5
    (copy.parent / "extra").write_bytes(b"")
    with pytest.raises(ValueError, match="bound"):
        experiment_cleanup_review(authority, EXPERIMENT)


class _Leases:
    """The event store's lease, as the workspace code uses it: one holder of a name at a time."""

    def __init__(self):
        self.held, self.taken = set(), []

    @contextmanager
    def acquire_execution_lease(self, name):
        if name in self.held:
            raise HarnessExecutionLeaseUnavailable("held")
        self.held.add(name)
        self.taken.append(name)
        try:
            yield
        finally:
            self.held.discard(name)


def _fabric(monkeypatch):
    monkeypatch.setattr(workspace_session_bindings, "_capsule_workspace_binding",
                        lambda fabric, capsule_id: {"experiment_id": EXPERIMENT})
    monkeypatch.setattr(workspace_commands, "MAX_READ_LEASE_WAIT_SECONDS", 0.05)
    return SimpleNamespace(event_store=_Leases(), require_capsule_permission=lambda **_: None)


LEASE = "workspace-experiment:" + hashlib.sha256(EXPERIMENT.encode()).hexdigest()


def test_patch_write_back_and_compare_hold_the_copys_lease(tmp_path, monkeypatch):
    authority, copy = _project(tmp_path)
    (copy / "a.txt").write_bytes(b"two\n")
    fabric = _fabric(monkeypatch)
    leases = fabric.event_store
    observed = []

    def recorded(name):
        def call(*args, **kwargs):
            observed.append((name, LEASE in leases.held))
            return {}
        return call

    for name in ("write_back_prepare", "write_back", "write_back_undo"):
        monkeypatch.setattr(workspace_materialization, name, recorded(name))
    read = build_workspace_experiment_application_service_bindings(authority, fabric=fabric)[0].handler
    context = ApplicationServiceContext("r", ApplicationPrincipal.internal("user", ()))
    calls = {
        "patch": lambda: project_patch_for(authority, fabric, "owner", actor_id="user"),
        "compare": lambda: read(context, {"action": "experiment_compare", "experiment_id": EXPERIMENT}),
        "write_back_prepare": lambda: write_back_for(
            authority, fabric, "write_back_prepare", {"action": "write_back_prepare", "capsule_id": "owner"},
            actor_id="user"),
        "write_back": lambda: write_back_for(authority, fabric, "write_back", {
            "action": "write_back", "capsule_id": "owner", "plan_sha256": "p", "branch": "b", "files": ["a.txt"],
            "summary": "s"}, actor_id="user"),
        "write_back_undo": lambda: write_back_for(authority, fabric, "write_back_undo", {
            "action": "write_back_undo", "capsule_id": "owner", "branch": "b", "commit": "c"}, actor_id="user"),
    }
    for call in calls.values():
        call()
    assert leases.taken == [LEASE] * 5 and not leases.held
    assert observed == [(name, True) for name in ("write_back_prepare", "write_back", "write_back_undo")]
    leases.held.add(LEASE)  # A run or an edit holds the copy: each one is refused, and none does its work.
    for name, call in calls.items():
        with pytest.raises((WorkspaceExperimentConflict, ApplicationServiceError), match="active execution"):
            call()
    assert len(observed) == 3


def test_patches_use_their_own_temporary_file(tmp_path, monkeypatch):
    authority, copy = _project(tmp_path)
    (copy / "a.txt").write_bytes(b"two\n")
    replaced, original = [], os.replace

    def replace(source, target):
        if Path(target).name == PATCH_FILE:
            replaced.append(Path(source).name)
        return original(source, target)

    monkeypatch.setattr(workspace_materialization.os, "replace", replace)
    (copy.parent / (PATCH_FILE + ".tmp")).write_bytes(b"left by an older version")
    project_patch(authority, EXPERIMENT)
    project_patch(authority, EXPERIMENT)
    assert len(set(replaced)) == 2 and PATCH_FILE + ".tmp" not in replaced

    def fail(source, target):
        raise OSError("disk")

    monkeypatch.setattr(workspace_materialization.os, "replace", fail)
    with pytest.raises(OSError, match="disk"):
        project_patch(authority, EXPERIMENT, snapshots=0)
    assert sorted(path.name for path in copy.parent.iterdir()) == [PATCH_FILE, "files", "receipt.json"]


def test_each_write_back_uses_its_own_git_index_and_removes_it(tmp_path, monkeypatch):
    authority, copy = _project(tmp_path)
    (copy / "a.txt").write_bytes(b"two\n")
    indexes = []

    class Git:
        @staticmethod
        def repo_path(path):
            return path

        def run(self, *arguments, env=None, **_):
            if arguments[0] == "read-tree":
                index = Path(env["GIT_INDEX_FILE"])
                assert index.parent == copy.parent and not index.exists()
                index.write_bytes(b"index")
                indexes.append(index)

        def text(self, *arguments, **_):
            return "blob" if arguments[0] == "hash-object" else "c" * 40

    plan = {"plan_sha256": "p", "branch": "rocko/x", "summary": "s", "conflicts": [], "head": "a" * 40,
            "head_ref": None, "folder": "f", "left_out": [], "left_out_count": 0,
            "files": [{"path": "a.txt", "change": "modified", "mode": "100644", "blob": "blob",
                       "lines_added": 1, "lines_removed": 1}]}
    monkeypatch.setattr(workspace_materialization, "_write_back_plan", lambda *a: (Git(), plan))
    for _ in range(2):
        workspace_materialization.write_back(authority, EXPERIMENT, capsule_id="owner", plan_sha256="p",
                                             branch="rocko/x", files=["a.txt"], summary="s")
    assert len(set(indexes)) == 2 and "write-back.index" not in {index.name for index in indexes}
    assert sorted(path.name for path in copy.parent.iterdir()) == ["files", "receipt.json"]


@pytest.mark.parametrize("bound,message", [("DIRECTORIES", "folders"), ("ENTRIES", "files and folders")])
def test_a_projects_change_scan_is_bounded(tmp_path, monkeypatch, bound, message):
    authority, copy = _project(tmp_path)
    monkeypatch.setattr(workspace_materialization, f"MAX_WORKSPACE_SCAN_{bound}", 3)
    (copy / "one").mkdir()
    (copy / "two").mkdir()
    workspace_materialization._project_changes(authority, EXPERIMENT, None)  # Exactly at the bound.
    (copy / "three").mkdir()
    with pytest.raises(ValueError, match=message):
        workspace_materialization._project_changes(authority, EXPERIMENT, None)


# 6. Remote ingress ----------------------------------------------------------------------------------------------

def _authorize(authority, token, request_id="request-1"):
    return authority.authorize(authorization="Bearer " + token, request_id=request_id,
                               request_timestamp_ns=time.time_ns(), method="GET", path="/v1/models",
                               body_sha256=hashlib.sha256(b"").hexdigest(), request_bytes=0)


def test_wrong_tokens_are_compared_and_refused_without_the_write_lock(tmp_path, monkeypatch):
    authority = RemoteIngressAuthority(tmp_path / "remote.sqlite3")
    token = authority.issue_credential("client.one", "client", ("models:invoke",)).bearer_token
    compared, original = [], remote_ingress.hmac.compare_digest
    monkeypatch.setattr(remote_ingress.hmac, "compare_digest",
                        lambda a, b: compared.append((a, b)) or original(a, b))
    writer = sqlite3.connect(tmp_path / "remote.sqlite3", isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")  # Another writer: a refusal that needed the lock would wait 5 s and fail.
    try:
        started = time.monotonic()
        for wrong in ("ar1.client.one." + "A" * 43, "ar1.unknown.id." + "A" * 43):
            with pytest.raises(RemoteIngressError) as refused:
                _authorize(authority, wrong)
            assert refused.value.status == 401
        assert time.monotonic() - started < 4
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    assert len(compared) == 2 and compared[1][0] == "0" * 64  # The unknown ID is compared as well.
    admission = _authorize(authority, token)
    assert admission.credential_id == "client.one"
    with pytest.raises(RemoteIngressError) as replay:
        _authorize(authority, token)
    assert replay.value.code == "ingress.replay"


def test_a_credential_revoked_after_the_first_read_is_refused(tmp_path, monkeypatch):
    authority = RemoteIngressAuthority(tmp_path / "remote.sqlite3")
    token = authority.issue_credential("client.one", "client", ("models:invoke",)).bearer_token
    original, reads = authority._credential_lookup, []

    def lookup(connection, *arguments):
        found = original(connection, *arguments)
        reads.append(connection.in_transaction)
        if len(reads) == 1:
            other = sqlite3.connect(tmp_path / "remote.sqlite3")
            other.execute("DELETE FROM credential")
            other.commit()
            other.close()
        return found

    monkeypatch.setattr(authority, "_credential_lookup", lookup)
    with pytest.raises(RemoteIngressError) as refused:
        _authorize(authority, token)
    assert refused.value.status == 401 and reads == [False, True]


# 7. Git publication ---------------------------------------------------------------------------------------------

def test_a_standard_git_config_with_repeated_and_bare_keys_is_read(tmp_path):
    (tmp_path / "config").write_text(
        "[core]\n\tbare = false\n\tignorecase\n[remote \"origin\"]\n\turl = https://example.test/one.git\n"
        "\tfetch = +refs/heads/*:refs/remotes/origin/*\n\tfetch = +refs/tags/*:refs/tags/*\n"
        "\tpushurl = https://example.test/one.git\n\tpushurl = https://example.test/two.git\n"
        "[remote \"empty\"]\n\turl\n[branch \"main\"]\n\tremote = origin\n[branch \"main\"]\n\tmerge = x\n",
        encoding="utf-8")
    holder = SimpleNamespace(git_root=tmp_path)
    assert ReviewedGitPublicationAuthority._remote_url(holder, "origin") == "https://example.test/one.git"
    for missing in ("empty", "upstream"):
        with pytest.raises(GitPublicationAuthorityError, match="not configured"):
            ReviewedGitPublicationAuthority._remote_url(holder, missing)


def test_publication_without_an_authority_reports_its_own_reason():
    reason = "This installation's source is not a Git repository"
    registry = build_application_service_registry(
        build_git_publication_application_service_bindings(None, unavailable_reason=reason))
    context = ApplicationServiceContext(
        "r", ApplicationPrincipal.internal("user", ("publications:manage", "publications:read")))
    states = {row["capability_id"]: row["status"] for row in registry.catalog()["capabilities"]}
    for capability in ("publications.read", "publications.manage"):
        assert states[capability]["reason"] == reason
        assert not registry.invoke(capability, context, {"action": "catalog"}).ok
    for binding in build_git_publication_application_service_bindings(None, unavailable_reason=reason):
        status = binding.status_provider()
        assert (status.capability_id, status.accepts_requests, status.reason) == (binding.capability_id, False, reason)
        with pytest.raises(ApplicationServiceError) as refused:
            binding.handler(context, {})
        assert (refused.value.status, refused.value.message) == (503, reason)
    with pytest.raises(ValueError, match="unavailable_reason"):
        build_git_publication_application_service_bindings(None)
    with pytest.raises(TypeError):
        build_git_publication_application_service_bindings(object())


def test_serve_always_binds_publication_with_a_reason():
    from agent_rocko import cli
    tree = ast.parse(Path(cli.__file__).read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Starred) and isinstance(node.value, ast.Call)
             and getattr(node.value.func, "id", None) == "build_git_publication_application_service_bindings"]
    assert len(calls) == 1  # Unpacked directly, not behind a condition.
    reason = next(item.value for item in calls[0].value.keywords if item.arg == "unavailable_reason")
    code = compile(ast.Expression(reason), "cli.py", "eval")

    def evaluate(publications, experiments, is_repository):
        root = SimpleNamespace(is_dir=lambda: is_repository, is_symlink=lambda: False)
        return eval(code, {"git_publications": publications, "workspace_experiments": experiments,
                           "source_git_root": root})

    assert evaluate(object(), object(), True) is None
    assert "not a Git repository" in evaluate(None, object(), False)
    assert "publication store could not be opened" in evaluate(None, object(), True)
    assert "workspace experiment store" in evaluate(None, None, False)
