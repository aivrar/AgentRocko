"""approve1: an approval card nobody answers. The real fabric, mediated tool control and executor over a chat turn
paused at a real card (test_paused_chat_deadline_settlement's fixture); the real sweep, wired by the real
orchestrator service build. Declined, not answered or superseded: the call never runs, the card can never be approved
after, and the turn goes on, told so (or, superseded, is cancelled and the new message taken)."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                              build_application_service_registry)
from agent_rocko.chat_approval_answer import ApprovalAnswerSweep, lapsed_reason
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.harness_settings import HarnessSettingsStore, normalize_settings
from agent_rocko.mediated_application_services import MediatedApplicationServiceCatalog
from agent_rocko.mediated_tool_contracts import (APPROVAL_LAPSE_REASONS, MediatedToolApprovalLapsed,
                                                 MediatedToolIndeterminate)
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings

from .test_paused_chat_deadline_settlement import paused

REQUEST = "paused-deadline"


def _ids(pending):
    return pending["invocation"]["invocation_id"], pending["invocation_sha256"]


def _control(fabric):
    capsule = fabric._chat_capsule("rocko")
    prior = fabric.event_store.read_correlation(session_stream_id(capsule.session), REQUEST)
    operation_id, _, _ = fabric._chat_tool_operation_ids("rocko", REQUEST)
    return fabric._saved_chat_work_control(capsule, REQUEST, fabric._operation_authority(operation_id), prior)


def _told(worker, reason):
    sentence = APPROVAL_LAPSE_REASONS[reason]
    return any(sentence in str(message.content) for message in worker.requests[-1].messages)


def _rows(fabric, event_type):
    import json
    path = fabric.operation_log.path
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return [row for row in lines if row.get("event_type") == event_type]


def test_decline_ends_the_call_unapproved_and_the_turn_goes_on_told_so(tmp_path):
    fabric, broker, worker, calls, pending, _deadline = paused(tmp_path)
    invocation_id, sha = _ids(pending)
    result = fabric.chat_tool_control(capsule_id="rocko", request_id=REQUEST, action="decline",
                                      invocation_id=invocation_id, expected_invocation_sha256=sha)
    assert result["resume_required"] is True
    assert result["receipt"]["status"] == "failed" and result["receipt"]["error_code"] == "approval_declined"
    assert result["receipt"]["decision"] == "deny" and result["receipt"]["prepared_event_hash"] is None
    assert not calls, "nothing ran"
    # The page's own resume: the same request again.
    assert fabric.chat(capsule_id="rocko", request_id=REQUEST, prompt="Save this value.")["status"] == "completed"
    assert not calls and _told(worker, "declined"), "the model read the refusal as that tool's result and went on"
    assert broker.snapshot()["active_count"] == 0
    rows = _rows(fabric, "orchestrator.chat.approval_lapsed")
    assert [row["details"]["reason"] for row in rows] == ["declined"]


def test_a_late_approve_on_a_declined_card_answers_that_it_lapsed_and_saves_nothing(tmp_path):
    fabric, _broker, _worker, calls, pending, _deadline = paused(tmp_path)
    invocation_id, sha = _ids(pending)
    fabric.chat_tool_control(capsule_id="rocko", request_id=REQUEST, action="decline",
                             invocation_id=invocation_id, expected_invocation_sha256=sha)
    with pytest.raises(ValueError, match="This approval lapsed: it was declined. Nothing ran"):
        fabric.chat_tool_control(capsule_id="rocko", request_id=REQUEST, action="approve", invocation_id=invocation_id,
                                 expected_invocation_sha256=sha, approval_id="approval-late", approved_by="user",
                                 expires_at_ns=time.time_ns() + 60_000_000_000)
    control = _control(fabric)
    with pytest.raises(ValueError, match="not awaiting approval"):  # The real control, below the fabric's answer.
        control.approve(invocation_id, expected_invocation_sha256=sha, approval_id="approval-late", approved_by="user",
                        expires_at_ns=time.time_ns() + 60_000_000_000)
    events = control.executor.events_for_invocation(invocation_id)
    assert not any(event.event_type in {"mediated_tool.approved", "mediated_tool.prepared"} for event in events)
    assert not calls


def test_an_approved_call_cannot_be_declined_and_keeps_the_indeterminate_answer(tmp_path):
    fabric, _broker, _worker, calls, pending, _deadline = paused(tmp_path)
    invocation_id, sha = _ids(pending)
    control = _control(fabric)
    control.approve(invocation_id, expected_invocation_sha256=sha, approval_id="approval-1", approved_by="user",
                    expires_at_ns=time.time_ns() + 60_000_000_000)
    with pytest.raises(ValueError, match="not awaiting approval"):
        control.decline(invocation_id, expected_invocation_sha256=sha, reason="declined")
    invocation = next(iter(control.executor.events_for_invocation(invocation_id))).payload["invocation"]
    from agent_rocko.mediated_tool_contracts import MediatedToolInvocation
    with pytest.raises(MediatedToolIndeterminate, match="raced with tool approval"):
        control.executor.decline(MediatedToolInvocation.from_dict(invocation), control.binding, "declined")
    assert control.executor.terminal_receipt(invocation_id) is None and not calls


def test_a_call_already_ended_returns_its_saved_receipt_and_writes_nothing(tmp_path):
    fabric, _broker, _worker, _calls, pending, _deadline = paused(tmp_path)
    invocation_id, sha = _ids(pending)
    control = _control(fabric)
    first = control.decline(invocation_id, expected_invocation_sha256=sha, reason="declined")["receipt"]
    before = control.executor.events_for_invocation(invocation_id)
    from agent_rocko.mediated_tool_contracts import MediatedToolInvocation
    invocation = MediatedToolInvocation.from_dict(pending["invocation"])
    again = control.executor.decline(invocation, control.binding, "not_answered")
    assert again.terminal_event_hash == first["terminal_event_hash"] and again.error_code == "approval_declined"
    assert control.executor.events_for_invocation(invocation_id) == before


@pytest.mark.parametrize("reason", ["Declined by the model", "approval_declined", "", None, 3])
def test_the_reason_is_one_of_three_fixed_tokens_checked_where_it_enters(tmp_path, reason):
    with pytest.raises(ValueError, match="unsupported"):
        MediatedToolApprovalLapsed(reason)
    fabric, _broker, _worker, _calls, pending, _deadline = paused(tmp_path)
    invocation_id, sha = _ids(pending)
    control = _control(fabric)
    with pytest.raises(ValueError, match="unsupported"):
        control.decline(invocation_id, expected_invocation_sha256=sha, reason=reason)
    assert control.executor.terminal_receipt(invocation_id) is None and len(control.pending()) == 1


def test_a_decline_with_a_changed_hash_is_refused(tmp_path):
    fabric, _broker, _worker, _calls, pending, _deadline = paused(tmp_path)
    invocation_id, _sha = _ids(pending)
    with pytest.raises(ValueError, match="hash differs"):
        fabric.chat_tool_control(capsule_id="rocko", request_id=REQUEST, action="decline",
                                 invocation_id=invocation_id, expected_invocation_sha256="0" * 64)
    assert len(_control(fabric).pending()) == 1


def test_no_model_tool_reaches_the_chat_service_that_declines(tmp_path):
    fabric, *_ = paused(tmp_path)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    assert registry.definition("orchestrators.chat") is not None
    catalog = MediatedApplicationServiceCatalog(registry, "capsule/rocko")
    assert "orchestrators.chat" not in [entry["capability_id"] for entry in catalog.entries()]
    assert "orchestrators.chat" in catalog.summary()["excluded_recursive_chat_capability_ids"]
    tools = _control(fabric).catalog()["tools"]
    assert not any("orchestrators" in item["tool_id"] or "decline" in item["tool_id"] for item in tools)


def test_a_new_message_while_a_card_waits_supersedes_it_and_is_taken_in_the_same_send(tmp_path):
    fabric, broker, worker, calls, pending, _deadline = paused(tmp_path)
    invocation_id, sha = _ids(pending)
    assert fabric.chat(capsule_id="rocko", request_id="next", prompt="Just acknowledge.")["status"] == "completed"
    capsule = fabric._chat_capsule("rocko")
    old = fabric.event_store.read_correlation(session_stream_id(capsule.session), REQUEST)
    kinds = [event.event_type for event in old]
    assert "model.execution.cancelled" in kinds and "chat.turn.cancelled" in kinds, "closed by Stop's own path"
    assert lapsed_reason(fabric, capsule, REQUEST, invocation_id) == "superseded"
    stream = fabric.event_store.read_stream(session_stream_id(capsule.session))
    order = [(event.correlation_id, event.event_type) for event in stream
             if event.event_type in {"chat.turn.cancelled", "chat.user.message"}]
    assert order[-2:] == [(REQUEST, "chat.turn.cancelled"), ("next", "chat.user.message")]
    state = [event.payload["conversation_state"]["status"] for event in stream
             if event.correlation_id in {REQUEST, "next"} and "conversation_state" in event.payload]
    assert state[-3:] == ["active", "awaiting_reply", "active"], "awaiting_reply -> active -> awaiting_reply -> active"
    assert not calls and broker.snapshot()["active_count"] == 0
    with pytest.raises(ValueError, match="This approval lapsed: a new message replaced it"):
        fabric.chat_tool_control(capsule_id="rocko", request_id=REQUEST, action="approve", invocation_id=invocation_id,
                                 expected_invocation_sha256=sha, approval_id="approval-late", approved_by="user",
                                 expires_at_ns=time.time_ns() + 60_000_000_000)
    rows = _rows(fabric, "orchestrator.chat.approval_superseded")
    assert [(row["details"]["request_id"], row["details"]["declined"], row["outcome"]) for row in rows] == [
        (REQUEST, 1, "superseded")]


def test_the_same_request_again_is_a_resume_not_a_new_message(tmp_path):
    fabric, _broker, _worker, calls, pending, _deadline = paused(tmp_path)
    fabric.chat_tool_control(capsule_id="rocko", request_id=REQUEST, action="decline",
                             invocation_id=pending["invocation"]["invocation_id"],
                             expected_invocation_sha256=pending["invocation_sha256"])
    assert fabric.chat(capsule_id="rocko", request_id=REQUEST, prompt="Save this value.")["status"] == "completed"
    assert _rows(fabric, "orchestrator.chat.approval_superseded") == [] and not calls


def _sweep(fabric, minutes=None):
    """One real frozen registry, as in the product: the fixture's services and the real orchestrators.chat binding
    (its handler is recorded, then called as it is)."""
    from agent_rocko.application_services import ApplicationServiceRegistry
    fixture = fabric._application_services
    orchestrator = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    sweep = fabric.application_restart.workflow.delivery.approval_answers
    assert isinstance(sweep, ApprovalAnswerSweep), "the services build wires it to the delivery loop"
    invoked = []
    fail = [0]  # Fix round 1: how many of the next resume calls fail before reaching the handler.
    chat = orchestrator._registrations["orchestrators.chat"]

    def recorded(context, payload):
        invoked.append((context.principal.principal_id, dict(payload)))
        if fail[0]:
            fail[0] -= 1
            raise RuntimeError("resume transport failed")
        return chat.handler(context, payload)

    registry = ApplicationServiceRegistry()
    for item in list(fixture._registrations.values()) + [chat]:
        registry.declare(item.definition)
        registry.bind(item.definition.capability_id, recorded if item is chat else item.handler,
                      item.status_provider, item.stream_handler, actions=item.actions, refusal_words=item.refusal_words)
    registry.freeze()
    fabric._application_services = registry
    if minutes is not None:
        HarnessSettingsStore(fabric.state_root).save(normalize_settings(
            {"schema_version": 1, "provider_limits": {}, "cli": {}, "background_slots": None,
             "chat_approval_answer_minutes": minutes}), expected_revision=0, command_id="minutes", actor_id="user")
    return sweep, SimpleNamespace(invoked=invoked, fail=fail)


def _wait(predicate, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_the_sweep_declines_a_card_nobody_answered_and_the_turn_goes_on_through_the_page_s_own_call(tmp_path):
    fabric, broker, worker, calls, pending, _deadline = paused(tmp_path)
    sweep, services = _sweep(fabric, minutes=1)
    real = time.time_ns
    sweep._clock = lambda: real() + 59 * 1_000_000_000
    sweep.scan_page()
    assert len(_control(fabric).pending()) == 1, "not yet: under the setting's minute"
    sweep._clock = lambda: real() + 61 * 1_000_000_000
    sweep.scan_page()
    assert _wait(lambda: fabric.transcript(capsule_id="rocko")["turns"][-1]["status"] == "completed")
    assert _wait(lambda: not sweep._resuming)
    capsule = fabric._chat_capsule("rocko")
    assert lapsed_reason(fabric, capsule, REQUEST, pending["invocation"]["invocation_id"]) == "not_answered"
    assert services.invoked == [("user", {"action": "send", "capsule_id": "rocko", "request_id": REQUEST,
                                          "prompt": "Save this value."})], "the page's own resume call, as the person"
    assert not calls and _told(worker, "not_answered") and broker.snapshot()["active_count"] == 0
    assert [row["outcome"] for row in _rows(fabric, "orchestrator.chat.approval_resumed")] == ["resumed"]
    sweep.scan_page()
    assert ("rocko", REQUEST) not in fabric._waiting_cards, "an ended turn leaves the list"


def test_the_default_is_fifteen_minutes(tmp_path):
    fabric, _broker, _worker, _calls, _pending, _deadline = paused(tmp_path)
    sweep, services = _sweep(fabric)
    real = time.time_ns
    sweep._clock = lambda: real() + 14 * 60 * 1_000_000_000
    sweep.scan_page()
    assert len(_control(fabric).pending()) == 1 and services.invoked == []


def test_the_sweep_never_waits_past_the_turn_s_own_budget(tmp_path, monkeypatch):
    fabric, broker, worker, calls, _pending, deadline = paused(tmp_path)
    sweep, services = _sweep(fabric, minutes=1440)
    monkeypatch.setattr(time, "time_ns", lambda: deadline + 1_000_000)
    sweep.scan_page()
    capsule = fabric._chat_capsule("rocko")
    events = fabric.event_store.read_correlation(session_stream_id(capsule.session), REQUEST)
    failures = [event for event in events if event.event_type == "model.execution.failed"]
    assert [event.payload["error_code"] for event in failures] == ["task_timeout"], "the existing expiry, swept"
    assert broker.snapshot()["active_count"] == 0 and services.invoked == [] and not calls


def test_after_a_restart_the_first_sweep_finds_the_waiting_turn(tmp_path):
    fabric, _broker, _worker, _calls, _pending, _deadline = paused(tmp_path)
    sweep, _services = _sweep(fabric, minutes=1)
    with fabric._active_chat_lock:
        fabric._waiting_cards.clear()  # As after a start: nothing marked yet.
    sweep._clock = lambda: time.time_ns()
    sweep.scan_page()
    assert ("rocko", REQUEST) in fabric._waiting_cards


def test_the_setting_is_checked_and_ordinary():
    base = {"schema_version": 1, "provider_limits": {}, "cli": {}, "background_slots": None}
    assert normalize_settings({**base, "chat_approval_answer_minutes": 15})["chat_approval_answer_minutes"] == 15
    for bad in (0, 1441, "15", 1.5, True):
        with pytest.raises(ValueError, match="Minutes an approval card waits"):
            normalize_settings({**base, "chat_approval_answer_minutes": bad})
    from agent_rocko.harness_settings import PERSON_ONLY_SETTINGS
    assert "chat_approval_answer_minutes" not in PERSON_ONLY_SETTINGS


# --- Fix round 1 ------------------------------------------------------------------------------------------------------

class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _lapse_unanswered(fabric, sweep):
    """Past the setting: the sweep declines the card (and starts its resume)."""
    real = time.time_ns
    sweep._clock = lambda: real() + 61 * 1_000_000_000


def _still_paused(fabric):
    """Neither run on nor ended: the pause is the turn's last lifecycle event (its budget's settlement closes it)."""
    capsule = fabric._chat_capsule("rocko")
    events = fabric.event_store.read_correlation(session_stream_id(capsule.session), REQUEST)
    lifecycle = [event.event_type for event in events if event.event_type.startswith("model.execution.")]
    return lifecycle[-1] == "model.execution.paused" and "chat.turn.cancelled" not in [e.event_type for e in events]


def _completed(fabric):
    return fabric.transcript(capsule_id="rocko")["turns"][-1]["status"] == "completed"


def test_a_failed_resume_is_found_again_from_the_saved_turn_and_retried_after_its_wait(tmp_path):
    fabric, _broker, worker, calls, pending, _deadline = paused(tmp_path)
    sweep, services = _sweep(fabric, minutes=1)
    sweep._monotonic = clock = _Clock()
    services.fail[0] = 1
    _lapse_unanswered(fabric, sweep)
    sweep.scan_page()
    assert _wait(lambda: not sweep._resuming)
    assert len(services.invoked) == 1 and not _completed(fabric) and _control(fabric).pending() == ()
    sweep.scan_page()  # Before its wait: not tried again.
    assert _wait(lambda: not sweep._resuming) and len(services.invoked) == 1
    clock.now += 31
    sweep.scan_page()  # Nothing pending: the resume owed is found from the saved turn.
    assert _wait(lambda: _completed(fabric)) and _wait(lambda: not sweep._resuming)
    assert len(services.invoked) == 2 and not calls and _told(worker, "not_answered")
    assert [row["outcome"] for row in _rows(fabric, "orchestrator.chat.approval_resumed")] == ["failed", "resumed"]


def test_a_restart_between_the_decline_and_the_resume_still_resumes_the_turn(tmp_path):
    fabric, _broker, worker, calls, pending, _deadline = paused(tmp_path)
    sweep, services = _sweep(fabric, minutes=1)
    invocation_id, sha = _ids(pending)
    _control(fabric).decline(invocation_id, expected_invocation_sha256=sha, reason="not_answered")  # Then AR stopped.
    with fabric._active_chat_lock:
        fabric._waiting_cards.clear()
    fresh = ApprovalAnswerSweep(fabric)  # As after a start: a new sweep, its seed not read yet.
    fresh.scan_page()
    assert _wait(lambda: _completed(fabric)) and _wait(lambda: not fresh._resuming)
    assert [item[0] for item in services.invoked] == ["user"] and not calls and _told(worker, "not_answered")


def test_a_full_resume_pool_only_delays_the_resume(tmp_path, monkeypatch):
    from agent_rocko import chat_approval_answer
    fabric, _broker, _worker, _calls, _pending, _deadline = paused(tmp_path)
    sweep, services = _sweep(fabric, minutes=1)
    monkeypatch.setattr(chat_approval_answer, "MAX_RESUMES", 0)
    _lapse_unanswered(fabric, sweep)
    sweep.scan_page()
    assert services.invoked == [] and _control(fabric).pending() == (), "declined, its resume not started"
    monkeypatch.setattr(chat_approval_answer, "MAX_RESUMES", 8)
    sweep.scan_page()
    assert _wait(lambda: _completed(fabric)) and len(services.invoked) == 1


def test_resume_tries_are_bounded_and_the_turn_is_left_to_its_budget(tmp_path):
    from agent_rocko.chat_approval_answer import MAX_RESUME_TRIES
    fabric, _broker, _worker, calls, _pending, _deadline = paused(tmp_path)
    sweep, services = _sweep(fabric, minutes=1)
    sweep._monotonic = clock = _Clock()
    services.fail[0] = 100
    _lapse_unanswered(fabric, sweep)
    for _ in range(MAX_RESUME_TRIES + 3):
        sweep.scan_page()
        assert _wait(lambda: not sweep._resuming)
        clock.now += 10_000
    assert len(services.invoked) == MAX_RESUME_TRIES and not calls
    assert [row["outcome"] for row in _rows(fabric, "orchestrator.chat.approval_resumed")] == ["failed", "given_up"], (
        "one row per change, not one per try")
    assert _still_paused(fabric), "left to its budget's settlement"


def test_a_person_no_longer_allowed_in_the_chat_is_not_resumed_for(tmp_path):
    fabric, broker, worker, calls, _pending, _deadline = paused(tmp_path)
    sweep, services = _sweep(fabric, minutes=1)
    sweep._monotonic = clock = _Clock()
    grants = [grant for grant in fabric.agent_graph.snapshot().grants
              if grant.subject_capsule_id == "rocko" and grant.grantee_kind == "user" and grant.grantee_id == "user"]
    assert grants, "the fixture's person may use this chat"
    for grant in grants:
        fabric.revoke_visibility(grant_id=grant.grant_id, command_id="revoke-" + grant.grant_id)
    requests = len(worker.requests)
    _lapse_unanswered(fabric, sweep)
    sweep.scan_page()
    assert _wait(lambda: not sweep._resuming)
    for _ in range(3):
        clock.now += 10_000
        sweep.scan_page()
        assert _wait(lambda: not sweep._resuming)
    assert len(services.invoked) == 1 and len(worker.requests) == requests and not calls, "no turn ran"
    rows = _rows(fabric, "orchestrator.chat.approval_resumed")
    assert [row["outcome"] for row in rows] == ["refused"]
    assert _still_paused(fabric), "left to its budget's settlement"


def test_a_card_that_cannot_be_declined_refuses_the_new_message_and_cancels_nothing(tmp_path, monkeypatch):
    from agent_rocko.chat_approval_answer import ChatApprovalWaiting
    from agent_rocko.mediated_tool_contracts import MediatedToolIndeterminate
    fabric, broker, worker, calls, _pending, _deadline = paused(tmp_path)
    real = fabric._saved_chat_work_control

    def control_whose_decline_raises(*args, **kwargs):
        control = real(*args, **kwargs)

        def decline(*_args, **_kwargs):
            raise MediatedToolIndeterminate("raced with tool approval")
        control.decline = decline
        return control
    monkeypatch.setattr(fabric, "_saved_chat_work_control", control_whose_decline_raises)
    requests = len(worker.requests)
    with pytest.raises(ChatApprovalWaiting, match="Answer or decline the waiting approval first."):
        fabric.chat(capsule_id="rocko", request_id="next", prompt="Just acknowledge.")
    monkeypatch.setattr(fabric, "_saved_chat_work_control", real)
    capsule = fabric._chat_capsule("rocko")
    old = [event.event_type for event in fabric.event_store.read_correlation(session_stream_id(capsule.session), REQUEST)]
    assert "chat.turn.cancelled" not in old and "model.execution.cancelled" not in old, "nothing cancelled"
    assert len(_control(fabric).pending()) == 1, "the card still waits"
    assert fabric.event_store.read_correlation(session_stream_id(capsule.session), "next") == (), "not taken"
    assert len(worker.requests) == requests and ("rocko", "next") not in fabric._active_chat_cancellations
    rows = _rows(fabric, "orchestrator.chat.approval_superseded")
    assert [(row["outcome"], row["details"]["error_type"]) for row in rows] == [("refused", "MediatedToolIndeterminate")]


def test_a_new_message_refused_by_its_own_route_supersedes_nothing(tmp_path, monkeypatch):
    fabric, _broker, _worker, _calls, _pending, _deadline = paused(tmp_path)

    def no_route(*_args, **_kwargs):
        raise RuntimeError("no model route for this chat")
    monkeypatch.setattr(fabric, "_capsule_model_executor", no_route)
    with pytest.raises(RuntimeError, match="no model route"):
        fabric.chat(capsule_id="rocko", request_id="next", prompt="Just acknowledge.")
    assert len(_control(fabric).pending()) == 1 and _rows(fabric, "orchestrator.chat.approval_superseded") == []


def test_the_seed_after_a_start_is_done_only_once_it_read_everything(tmp_path, monkeypatch):
    from agent_rocko import chat_approval_answer
    fabric, _broker, _worker, _calls, _pending, _deadline = paused(tmp_path)
    sweep = ApprovalAnswerSweep(fabric)
    with fabric._active_chat_lock:
        fabric._waiting_cards.clear()
    real = chat_approval_answer._waiting_turns
    failing = [1]

    def flaky(fabric_, capsule, **kwargs):
        if failing[0]:
            failing[0] -= 1
            raise OSError("store busy")
        return real(fabric_, capsule, **kwargs)
    monkeypatch.setattr(chat_approval_answer, "_waiting_turns", flaky)
    sweep.scan_page()
    assert sweep._seeded is False and ("rocko", REQUEST) not in fabric._waiting_cards
    sweep.scan_page()
    assert sweep._seeded is True and ("rocko", REQUEST) in fabric._waiting_cards
    graph = fabric.agent_graph
    other = ApprovalAnswerSweep(fabric)
    monkeypatch.setattr(fabric, "agent_graph", SimpleNamespace(snapshot=lambda: (_ for _ in ()).throw(OSError("busy"))))
    other.scan_page()
    assert other._seeded is False
    monkeypatch.setattr(fabric, "agent_graph", graph)
    other.scan_page()
    assert other._seeded is True


def test_a_person_s_decline_is_resumed_by_the_page_never_by_the_sweep(tmp_path):
    fabric, _broker, _worker, _calls, pending, _deadline = paused(tmp_path)
    sweep, services = _sweep(fabric, minutes=1)
    invocation_id, sha = _ids(pending)
    fabric.chat_tool_control(capsule_id="rocko", request_id=REQUEST, action="decline",
                             invocation_id=invocation_id, expected_invocation_sha256=sha)
    _lapse_unanswered(fabric, sweep)
    sweep.scan_page()
    assert _wait(lambda: not sweep._resuming) and services.invoked == [], "only a not_answered card is owed a resume"
