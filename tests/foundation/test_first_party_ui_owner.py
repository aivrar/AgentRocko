from __future__ import annotations

import hashlib
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_rocko.first_party_ui import (
    FirstPartyUiError,
    FirstPartyUiSessionAuthority,
    load_first_party_ui_owner,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.vme_beat_analysis import VmeBeatOperationAuthority


def admit(authority, session, request="request-one", csrf=None):
    return authority.authorize(
        cookie_token=session.cookie_token,
        csrf_token=session.csrf_token if csrf is None else csrf,
        request_id=request,
        method="GET",
        path="/api/v1/echo",
        body_sha256=hashlib.sha256(b"").hexdigest(),
        request_bytes=0,
    )


def owner_store(root):
    return DurableJobDocumentStore(root / "identity" / "first-party-ui.sqlite3")


def test_owner_persists_without_creating_new_revisions_and_roots_are_distinct(tmp_path):
    first = load_first_party_ui_owner(tmp_path / "first")
    assert re.fullmatch(r"first-party-ui:owner-[0-9a-f]{32}", first)
    assert load_first_party_ui_owner(tmp_path / "first") == first
    assert load_first_party_ui_owner(tmp_path / "second") != first
    snapshot = owner_store(tmp_path / "first").load("ui-owner")
    assert snapshot.revision == 1
    assert snapshot.document == {"principal_id": first}


def test_concurrent_initialization_uses_one_committed_owner(tmp_path):
    with ThreadPoolExecutor(max_workers=6) as executor:
        owners = list(executor.map(lambda _: load_first_party_ui_owner(tmp_path), range(12)))
    assert len(set(owners)) == 1
    assert owner_store(tmp_path).load("ui-owner").revision == 1


@pytest.mark.parametrize("bad", ["", "first-party-ui:old-session", "remote-client", 17, True])
def test_invalid_explicit_owner_is_rejected(bad):
    with pytest.raises((TypeError, ValueError)):
        FirstPartyUiSessionAuthority(("system:read",), owner_principal_id=bad)


@pytest.mark.parametrize("document,schema,version", [
    ({"principal_id": "remote-client"}, "first-party-ui.owner", 1),
    ({"principal_id": "first-party-ui:owner-" + "a" * 32, "extra": True}, "first-party-ui.owner", 1),
    ({"principal_id": "first-party-ui:owner-" + "a" * 32}, "wrong.schema", 1),
    ({"principal_id": "first-party-ui:owner-" + "a" * 32}, "first-party-ui.owner", 2),
])
def test_invalid_persisted_owner_fails_without_replacement(tmp_path, document, schema, version):
    store = owner_store(tmp_path)
    before = store.create("ui-owner", document, document_schema=schema,
                          document_schema_version=version, command_id="bad-owner-fixture")
    with pytest.raises((RuntimeError, ValueError)):
        load_first_party_ui_owner(tmp_path)
    assert store.load("ui-owner").change_token == before.change_token


@pytest.mark.parametrize("action", ["save", "delete"])
def test_changed_or_deleted_owner_is_never_reissued(tmp_path, action):
    owner = load_first_party_ui_owner(tmp_path)
    store = owner_store(tmp_path)
    if action == "save":
        store.save("ui-owner", {"principal_id": owner}, expected_revision=1, command_id="modified-fixture")
    else:
        store.delete("ui-owner", expected_revision=1, command_id="deleted-fixture", confirmation="delete:ui-owner:1")
    before = store.load("ui-owner", include_deleted=True)
    with pytest.raises((RuntimeError, ValueError)):
        load_first_party_ui_owner(tmp_path)
    after = store.load("ui-owner", include_deleted=True)
    assert (after.change_token, after.revision, after.deleted) == (before.change_token, before.revision, before.deleted)


def test_corrupt_database_is_not_replaced(tmp_path):
    path = tmp_path / "identity" / "first-party-ui.sqlite3"
    path.parent.mkdir()
    path.write_bytes(b"not a database")
    with pytest.raises((RuntimeError, sqlite3.DatabaseError)):
        load_first_party_ui_owner(tmp_path)
    assert path.read_bytes() == b"not a database"


def test_restart_preserves_job_owner_but_rejects_previous_cookie(tmp_path):
    owner = load_first_party_ui_owner(tmp_path)
    first = FirstPartyUiSessionAuthority(("system:read",), owner_principal_id=owner)
    session = first.issue_or_resume(None)
    request = admit(first, session)
    jobs = VmeBeatOperationAuthority(DurableJobDocumentStore(tmp_path / "jobs" / "beats.sqlite3"))
    saved, created = jobs.reserve(operation_id="owner-restart-job", owner_id=request.principal.principal_id,
                                 idempotency_key="owner-restart-job", request_sha256="a" * 64,
                                 plan={"source_artifact_id": "sha256:" + "b" * 64,
                                       "max_duration_seconds": 1, "max_pcm_bytes": 64000})
    assert created
    first.revoke_all(reason="server_shutdown")
    assert request.cancel_event.is_set()

    restarted = FirstPartyUiSessionAuthority(("system:read",), owner_principal_id=load_first_party_ui_owner(tmp_path))
    with pytest.raises(FirstPartyUiError) as stale:
        admit(restarted, session, "old-cookie")
    assert stale.value.status == 401
    current = restarted.issue_or_resume(None)
    assert current.session_id != session.session_id
    assert current.cookie_token != session.cookie_token
    fresh_request = admit(restarted, current)
    reopened = VmeBeatOperationAuthority(DurableJobDocumentStore(tmp_path / "jobs" / "beats.sqlite3"))
    assert reopened.require_owned("owner-restart-job", fresh_request.principal.principal_id).change_token == saved.change_token
    for outsider in ["remote-client", load_first_party_ui_owner(tmp_path / "other"), "first-party-ui:old-session"]:
        with pytest.raises(KeyError):
            reopened.require_owned("owner-restart-job", outsider)
    restarted.revoke_all(reason="test_cleanup")


def test_shared_owner_keeps_session_csrf_replay_and_cancellation_separate(tmp_path):
    audit = []
    authority = FirstPartyUiSessionAuthority(("system:read",), owner_principal_id=load_first_party_ui_owner(tmp_path), audit_sink=audit.append)
    first = authority.issue_or_resume(None)
    second = authority.issue_or_resume(None)
    with pytest.raises(FirstPartyUiError) as wrong_csrf:
        admit(authority, second, csrf=first.csrf_token)
    assert wrong_csrf.value.status == 403
    one = admit(authority, first, "same-request")
    two = admit(authority, second, "same-request")
    assert one.principal.principal_id == two.principal.principal_id
    assert one.session_id != two.session_id
    with pytest.raises(FirstPartyUiError) as replay:
        admit(authority, first, "same-request")
    assert replay.value.status == 409
    authority.revoke(first.cookie_token, reason="one-session-only")
    assert one.cancel_event.is_set()
    assert not two.cancel_event.is_set()
    admitted_sessions = {event["session_id"] for event in audit if event["event_type"] == "ui.request.admitted"}
    assert admitted_sessions == {first.session_id, second.session_id}
    authority.revoke_all(reason="test_cleanup")
