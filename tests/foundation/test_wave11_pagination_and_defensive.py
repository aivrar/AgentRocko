"""Regression coverage for bounded orchestrator reads and request ownership."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import first_party_ui as ui
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError, build_application_service_registry,
)
from agent_rocko.browser_control import BrowserControlInvalidRequest, build_browser_control_application_service_binding
from agent_rocko.connectors.core import ConnectorError
from agent_rocko.contract_spine.retained_agent import AgentMailboxMessage
from agent_rocko.history_pages import encoded_size
from agent_rocko.mediated_application_services import _bounded_tool_result
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.remote_ingress import RemoteIngressError, RemoteIngressLimits

from .test_browser_control import _FakeFactory, _context, _runtime
from .test_connector_application_services import _model, setup
from .test_first_party_ui import EMPTY_SHA256
from .test_github_full_operations import adapter
from .test_orchestrator_fabric import _fabric
from .test_remote_ingress import NOW, _authority, _authorize, _issued


@pytest.fixture
def reads(tmp_path):
    fabric = _fabric(tmp_path)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))

    def read(action, *, principal="user", budget=65536, **args):
        context = ApplicationServiceContext(
            "wave11-read", ApplicationPrincipal.internal(principal, ("orchestrators:read",)), tool_result_bytes=budget
        )
        response = registry.invoke("orchestrators.read", context, {"action": action, **args})
        if response.ok and budget is not None:
            envelope = response.as_dict()
            assert encoded_size(envelope) <= budget
            assert _bounded_tool_result(envelope, capability_id="orchestrators.read", action=action,
                                        effect="read_only") is envelope
        return response

    return fabric, read


def _grant(subject, grantee, **overrides):
    fields = dict(active=True, expires_at_ns=None, grantee_kind="capsule", scope_kind="capsule",
                  scope_id=subject, subject_capsule_id=subject, grantee_id=grantee,
                  grant_id=f"connect-{subject}-{grantee}", permissions=("send_messages", "read_content"))
    return SimpleNamespace(**{**fields, **overrides})


def test_role_links_page_authorized_pairs_without_loss_or_a_413(reads, monkeypatch):
    fabric, read = reads
    snapshot = fabric.agent_graph.snapshot()
    grants = []
    for index in range(180):
        peer = f"peer-{index:03}-" + "x" * 70
        grants.extend((_grant(peer, "rocko"), _grant("rocko", peer)))
    grants.extend((_grant("expired", "rocko", expires_at_ns=1), _grant("revoked", "rocko", active=False),
                   _grant("elsewhere", "unrelated")))
    graph = SimpleNamespace(capsules=snapshot.capsules, grants=grants, revision=snapshot.revision)
    monkeypatch.setattr(fabric.agent_graph, "snapshot", lambda: graph)
    original = fabric.role_links(principal_id="user", capsule_id="rocko")
    assert encoded_size(original) > 68599
    assert read("role_links", capsule_id="rocko", budget=None).as_dict()["result"] == original
    first = read("role_links", capsule_id="rocko").as_dict()["result"]
    assert len(first["links"]) == 32 and first["total_count"] == 180 and first["has_more"]
    assert all(row["direction"] == "two_way" for row in first["links"])
    second = read("role_links", capsule_id="rocko", offset=32, limit=2).as_dict()["result"]
    assert second["links"] == original["links"][32:34]
    page = first
    collected = list(page["links"])
    while page["has_more"]:
        page = read("role_links", capsule_id="rocko", limit=64, cursor=page["next_cursor"],
                    budget=8192).as_dict()["result"]
        assert 0 < len(page["links"]) < 64
        assert page["page"]["offset"] == len(collected)
        collected.extend(page["links"])
        assert len(collected) <= 180
    assert page["next_cursor"] is None and collected == original["links"]
    compact = read("role_links", view="compact", limit=1).as_dict()["result"]
    assert set(compact["links"][0]) == {"pair", "direction", "preset", "managed_by_connect"}
    cursor = first["next_cursor"]
    for changed in ({"principal": "system"}, {"view": "compact"}, {"capsule_id": None}):
        request = {"capsule_id": "rocko", "cursor": cursor, **changed}
        assert read("role_links", **request).status == 409
    grants[0].expires_at_ns = 1  # No change in revision or pair count.
    assert read("role_links", capsule_id="rocko", cursor=cursor).status == 409


def test_small_roles_and_capsule_keep_shape_and_invalid_pages_fail(reads):
    fabric, read = reads
    assert read("role_links").as_dict()["result"] == fabric.role_links(principal_id="user")
    assert read("capsule", capsule_id="rocko").as_dict()["result"] == fabric.capsule("rocko")
    for args in ({"limit": True}, {"limit": 0}, {"limit": 65}, {"offset": -1}, {"offset": False},
                 {"cursor": 1}, {"cursor": "bad"}, {"cursor": "a" * 257}, {"cursor": "bad", "offset": 1}):
        assert read("role_links", **args).status == 400
    for args in ({"view": "compact"}, {"limit": 1}, {"view": "identity"}):
        assert read("capsule", capsule_id="rocko", principal="outsider", **args).status == 403


def test_capsule_and_inbox_fit_whole_utf8_messages_before_serialization(reads, monkeypatch):
    fabric, read = reads
    for index in range(3):
        fabric.enqueue_message(message_id=f"message-{index}", sender_capsule_id="user", recipient_capsule_id="rocko",
                               message_type="status", visibility="summary", payload={"text": "界" * 10000},
                               deadline_at_ns=None, command_id=f"enqueue-{index}")
    snapshot = fabric.agent_graph.snapshot()
    monkeypatch.setattr(fabric.agent_graph, "snapshot", lambda: snapshot)
    full = fabric.capsule("rocko")
    assert encoded_size(full) > 74596
    messages = full["mailbox"]["messages"]
    serialized = []
    original = AgentMailboxMessage.as_dict

    def record(message):
        serialized.append(message.sequence)
        return original(message)

    monkeypatch.setattr(AgentMailboxMessage, "as_dict", record)
    compact = read("capsule", capsule_id="rocko", view="compact").as_dict()["result"]
    assert compact["mailbox"]["message_count"] == compact["omitted_mailbox_count"] == 3
    assert read("capsule", capsule_id="rocko", view="identity").as_dict()["result"] == {"capsule": full["capsule"]}
    assert serialized == []
    latest = read("capsule", capsule_id="rocko").as_dict()["result"]
    assert latest["capsule"] == full["capsule"] and latest["omitted_mailbox_count"] == 2
    assert latest["mailbox"]["messages"] == messages[-1:]
    assert serialized == [messages[-1]["sequence"]]
    request = latest["mailbox"]["inbox_request"]
    assert request["before_sequence"] == messages[-1]["sequence"]
    summary = read("capsule", capsule_id="rocko", budget=4096).as_dict()["result"]
    assert summary["capsule"] == full["capsule"] and summary["omitted_mailbox_count"] == 3
    assert summary["mailbox"]["latest_message"]["sequence"] == messages[-1]["sequence"]
    assert "before_sequence" not in summary["mailbox"]["inbox_request"]
    assert read(**summary["mailbox"]["inbox_request"]).as_dict()["result"]["messages"] == messages[-1:]
    for action in ("capsule", "inbox"):
        before = None
        for index in (2, 1, 0):
            result = read(action, capsule_id="rocko", limit=3, before_sequence=before).as_dict()["result"]
            box = result["mailbox"] if action == "capsule" else result
            assert box["messages"] == [messages[index]]
            assert box["page"]["has_older"] is (index > 0)
            before = box["page"]["next_before_sequence"]
            assert before == (messages[index]["sequence"] if index else None)
    assert read("inbox", capsule_id="rocko", budget=4096).status == 400


def test_capsule_pages_recover_all_26_messages_in_order(reads, monkeypatch):
    fabric, read = reads
    snapshot = fabric.agent_graph.snapshot()
    messages = tuple(
        AgentMailboxMessage(1, f"m-{i}", "user", "rocko", "status", "summary", "queued", i, i, None,
                            {"text": "a" * 3000}) for i in range(1, 27)
    )
    mailbox = replace(snapshot.mailboxes[0], next_sequence=27, messages=messages)
    graph = replace(snapshot, mailboxes=(mailbox,))
    monkeypatch.setattr(fabric.agent_graph, "snapshot", lambda: graph)
    assert mailbox.encoded_bytes > 74596
    before = None
    sequences = []
    for count in (10, 10, 6):
        result = read("capsule", capsule_id="rocko", limit=10, before_sequence=before).as_dict()["result"]
        box = result["mailbox"]
        assert len(box["messages"]) == count and result["omitted_mailbox_count"] == 26 - count
        sequences[:0] = [row["sequence"] for row in box["messages"]]
        before = box["page"]["next_before_sequence"]
    assert before is None and sequences == list(range(1, 27))


def test_ui_duplicate_stale_and_mismatched_releases_leave_other_requests_active():
    events = []
    authority = ui.FirstPartyUiSessionAuthority(("system:read",), audit_sink=events.append,
                                                 limits=ui.FirstPartyUiLimits(replay_ttl_ns=5))
    session = authority.issue_or_resume(None, now_monotonic_ns=100, now_wall_ns=100)

    def admit(request, now, chat=False):
        return authority.authorize(cookie_token=session.cookie_token, csrf_token=session.csrf_token,
                                   request_id=request, method="GET", path="/api/v1/echo", body_sha256=EMPTY_SHA256,
                                   request_bytes=0, now_monotonic_ns=now, chat_turn=chat)

    old, other = admit("reuse", 101, True), admit("other", 102)
    record = next(iter(authority._sessions.values()))
    for _ in range(2):
        authority.release(old, outcome="completed", status=200, now_monotonic_ns=103)
    assert (record.active_requests, record.chat_turns) == (1, 0)
    current = admit("reuse", 106, True)
    for invalid in (old, replace(current, chat_turn=False), replace(current, cancel_event=other.cancel_event)):
        authority.release(invalid, outcome="completed", status=200, now_monotonic_ns=107)
    assert (record.active_requests, record.chat_turns, record.last_seen_monotonic_ns) == (2, 1, 106)
    assert sum(event["event_type"] == "ui.request.completed" for event in events) == 1
    authority.cancel_request(cookie_token=session.cookie_token, csrf_token=session.csrf_token,
                             request_id="reuse", control_request_id="cancel", now_monotonic_ns=108)
    assert current.cancel_event.is_set() and not other.cancel_event.is_set()
    for request in (other, current):
        authority.release(request, outcome="completed", status=200, now_monotonic_ns=109)
    assert (record.active_requests, record.chat_turns, record.active_cancellations) == (0, 0, {})


def test_revoked_ui_session_cannot_remove_a_new_sessions_same_id_markers(monkeypatch):
    authority = ui.FirstPartyUiSessionAuthority(("system:read",))
    monkeypatch.setattr(ui, "_PAGE_POLL_RULE", lambda path, query: True)

    def admit(session):
        return authority.authorize(cookie_token=session.cookie_token, csrf_token=session.csrf_token,
                                   request_id="shared-poll", method="GET", path="/api/v1/echo", page_poll=True,
                                   body_sha256=EMPTY_SHA256, request_bytes=0)

    first = authority.issue_or_resume(None)
    old = admit(first)
    authority.revoke(first.cookie_token)
    new = admit(authority.issue_or_resume(None))
    try:
        authority.release(old, outcome="disconnected", status=499)
        assert ui.page_poll_request(new.request_id) and new.request_id in authority._inflight
        assert not new.cancel_event.is_set()
    finally:
        authority.release(new, outcome="completed", status=200)
    assert not ui.page_poll_request(new.request_id) and not authority._inflight


def test_remote_request_survives_replay_pruning_across_authorities(tmp_path):
    owner, peer = (_authority(tmp_path, replay_ttl_ns=10) for _ in range(2))
    token = _issued(owner, limits=RemoteIngressLimits(max_concurrent_requests=3)).bearer_token
    first = _authorize(owner, token)
    later = {"now_ns": NOW + 10, "request_timestamp_ns": NOW + 10}
    other = _authorize(peer, token, request_id="other", **later)  # Commits pruning of the first replay.
    for authority, method, code in ((owner, "GET", "ingress.replay"), (peer, "POST", "ingress.request_id_conflict")):
        with pytest.raises(RemoteIngressError) as rejected:
            _authorize(authority, token, method=method, **later)
        assert (rejected.value.status, rejected.value.code) == (409, code)
    assert owner.cancel_active_requests() == 1 and first.cancel_event.is_set() and not other.cancel_event.is_set()
    owner.release(first, outcome="disconnected", status=499)
    replacement = _authorize(peer, token, **later)
    with pytest.raises(RuntimeError, match="not active"):
        owner.release(first, outcome="completed", status=200)
    assert peer.cancel_active_requests() == 2 and replacement.cancel_event.is_set() and other.cancel_event.is_set()
    for admission in (other, replacement):
        peer.release(admission, outcome="disconnected", status=499)
    assert peer.cancel_active_requests() == 0


@pytest.mark.parametrize("operation", ["navigate", "act"])
def test_partial_browser_failure_requires_fresh_snapshot(tmp_path, monkeypatch, operation):
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory)
    handler = build_browser_control_application_service_binding(runtime).handler
    context = _context()
    try:
        session = handler(context, {"action": "session.open"})["session_id"]
        driver = factory.drivers[0]
        snapshot = {"action": "snapshot", "session_id": session}
        ref = handler(context, snapshot)["nodes"][0]["ref"]
        click = {"action": "interact", "interaction": "click", "session_id": session,
                 "ref": ref, "confirm": True, "observe_after": True}
        attempted = click if operation == "act" else {
            "action": "navigate", "url": "https://example.com/", "session_id": session}
        original = getattr(driver, operation)

        def partial(*args, **kwargs):
            original(*args, **kwargs)
            raise BrowserControlInvalidRequest("page changed")

        with monkeypatch.context() as patch:
            patch.setattr(driver, operation, partial)
            with pytest.raises(ApplicationServiceError, match="page changed"):
                handler(context, attempted)
        with pytest.raises(ApplicationServiceError) as stale:
            handler(context, click)
        assert stale.value.code == "browser.stale_reference"
        assert len(driver.navigations) + len(driver.actions) == 1
        fresh = handler(context, snapshot)["nodes"][0]["ref"]
        assert handler(context, {**click, "ref": fresh})["observation"]["nodes"]
    finally:
        assert runtime.stop_all()["clean"]


@pytest.mark.parametrize("operation,flag", [
    ("merge_pull_request", "require_checks_passed"),
    ("merge_pull_requests", "require_checks_passed"),
    ("merge_pull_requests", "stop_on_error"),
])
@pytest.mark.parametrize("value", ["false", "true", 0, 1, None])
def test_github_rejects_nonboolean_merge_flags_before_http(operation, flag, value):
    github, opener = adapter({})
    pull = {"pull_number": 1, "expected_head_sha": "a" * 40}
    args = pull if operation == "merge_pull_request" else {"pull_requests": [pull]}
    with pytest.raises(ConnectorError, match=f"{flag} must be a boolean"):
        github.execute(operation, "token", {"owner": "octo", "repo": "site", **args, flag: value})
    assert opener.requests == []


def test_merge_service_rejects_explicit_null_before_manager_dispatch(setup, monkeypatch):
    _, manager, _, _, _, invoke = setup
    monkeypatch.setattr(manager, "execute", lambda *a, **kw: pytest.fail("unexpected provider dispatch"))
    for action, field in (("merge_pull_request", "require_checks_passed"), ("merge_pull_requests", "stop_on_error")):
        with pytest.raises(ApplicationServiceError, match=f"{field} must be a boolean"):
            invoke.handler(_model(), {"action": f"github.{action}", "arguments": {field: None}})
