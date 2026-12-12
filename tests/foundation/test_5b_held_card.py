"""Road line 5, 5b: a card held open inside Rocko's own-tools turn.

The chat tool server with AR's REAL executor and control (as 5a's tests compose them; stand-in application services):
a call that needs the person's card waits on the card the executor itself wrote, and the person's answer goes through
the existing control (the page's Approve and Decline reach exactly these). Then the job watch's pulse, the fabric's
answers (a real fabric, approve1's paused card), and the page's client under Node."""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from agent_rocko import chat_tool_server
from agent_rocko.chat_tool_server import (CARD_ROW, HELD, HOLD_MARGIN_SECONDS, MAX_HOLD_SECONDS, NEEDS_CARD, STOPPED,
                                          held_call)
from agent_rocko.cli_job_watch import JobLimits, JobStopped, JobWatch
from agent_rocko.mediated_tool_contracts import APPROVAL_LAPSE_REASONS, MediatedToolApprovalRequired

from .test_chat_own_tools_5a import WRITE, _composition, _NoGrant, _promote, _server

TOOL = "application.workspaces.manage"
UI = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui"


class _Rows:
    def __init__(self):
        self.rows = []

    def __call__(self, kind, row):
        self.rows.append((kind, dict(row)))

    def cards(self):
        return [row["outcome"] for kind, row in self.rows if kind == CARD_ROW]


def _holding(tmp_path, *, capsule_id="rocko", request_id="turn-5a", answer_seconds=600.0, **more):
    tmp_path.mkdir(parents=True, exist_ok=True)
    composition, calls, _ = _composition(tmp_path, authority=_NoGrant())  # Full auto gives no grant: a card.
    rows = _Rows()
    server = _server(composition, tmp_path, control=composition.control, answer_seconds=answer_seconds,
                     record=rows, **more)
    server.capsule_id, server.request_id = capsule_id, request_id
    name = _promote(server)
    return composition, calls, server, name, rows


def _call_in_thread(server, name, arguments=WRITE):
    answer = {}
    thread = threading.Thread(target=lambda: answer.setdefault("reply", server.call(name, arguments)), daemon=True)
    thread.start()
    return thread, answer


def _wait(predicate, seconds=15.0):
    ends = time.monotonic() + seconds
    while time.monotonic() < ends:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("not reached in time")


def _held(server):
    _wait(lambda: held_call(server.capsule_id, server.request_id) is not None)
    pending, = server.control.pending()
    assert pending.invocation.invocation_id == held_call(server.capsule_id, server.request_id)
    return pending


def _approve(control, pending):
    return control.approve(pending.invocation.invocation_id,
                           expected_invocation_sha256=pending.invocation.invocation_sha256, approval_id="approval-5b",
                           approved_by="user", expires_at_ns=time.time_ns() + 10 ** 12)


def _text(reply):
    return reply[0]["content"][0]["text"]


@pytest.fixture(autouse=True)
def _nothing_left_held():
    yield
    assert HELD == {}, "every hold lets go of its call"
    HELD.clear()


def test_a_call_held_on_its_card_runs_once_after_the_person_s_approve_and_a_rerun_replays_it(tmp_path):
    composition, calls, server, name, rows = _holding(tmp_path)
    pulses = []
    server.on_card = pulses.append  # The job watch's hold_card, as the job runner wires it.
    thread, answer = _call_in_thread(server, name)
    pending = _held(server)
    assert pulses == [True], "the watch hears of the card while it is held"
    invocation_id = pending.invocation.invocation_id
    assert composition.control.status(invocation_id)["state"] == "approval_required", "nothing approved it"
    assert calls == [] and thread.is_alive(), "the CLI's call waits"
    _approve(composition.control, pending)
    thread.join(10)
    assert answer["reply"][0]["isError"] is False and len(calls) == 1
    assert composition.executor.terminal_receipt(invocation_id).status == "succeeded"
    approved = [e for e in composition.executor.events_for_invocation(invocation_id)
                if e.event_type == "mediated_tool.approved"]
    assert len(approved) == 1 and approved[0].payload["approval"]["approved_by"] == "user", "only the person's"
    assert rows.cards() == ["held", "approved"] and server.counts["held"] == 1 and pulses == [True, False]
    rerun = _server(composition, tmp_path, control=composition.control, answer_seconds=600.0)
    rerun_name = _promote(rerun)
    rerun.call(rerun_name, WRITE)
    assert len(calls) == 1 and rerun.counts["held"] == 0
    assert rerun.counts["replayed"] == 2, "the schema read and the write, each from its saved outcome"


def test_a_declined_card_gives_the_refusal_words_as_the_tool_s_result_and_nothing_runs(tmp_path):
    composition, calls, server, name, rows = _holding(tmp_path)
    thread, answer = _call_in_thread(server, name)
    pending = _held(server)
    composition.control.decline(pending.invocation.invocation_id,
                                expected_invocation_sha256=pending.invocation.invocation_sha256, reason="declined")
    thread.join(10)
    assert answer["reply"][0]["isError"] is True and APPROVAL_LAPSE_REASONS["declined"] in _text(answer["reply"])
    assert calls == [] and rows.cards() == ["held", "declined"] and composition.control.pending() == ()


def test_a_card_nobody_answers_is_declined_not_answered_at_the_wait_s_end(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_tool_server, "HOLD_MARGIN_SECONDS", 0)
    composition, calls, server, name, rows = _holding(tmp_path, answer_seconds=1.0)
    started = time.monotonic()
    reply = server.call(name, WRITE)
    assert 0.9 <= time.monotonic() - started < 6
    assert APPROVAL_LAPSE_REASONS["not_answered"] in _text(reply) and calls == []
    invocation_id = server.invocation_id(TOOL, WRITE, 1)
    assert composition.executor.terminal_receipt(invocation_id).error_code == "approval_not_answered"
    assert composition.control.pending() == () and rows.cards() == ["held", "not_answered"]


def test_a_stop_while_held_ends_the_call_stopped_and_leaves_no_card_pending(tmp_path):
    stop = threading.Event()
    composition, calls, server, name, rows = _holding(tmp_path, cancellation=stop)
    thread, answer = _call_in_thread(server, name)
    _held(server)
    stop.set()
    thread.join(10)
    assert _text(answer["reply"]) == STOPPED and calls == []
    assert composition.control.pending() == () and rows.cards() == ["held", "stopped"]


def test_the_wait_is_the_setting_the_turn_s_budget_or_the_job_s_end_less_the_margin(tmp_path, monkeypatch):
    composition, _, server, _, _ = _holding(tmp_path, answer_seconds=900.0)
    now = 1000.0
    server.clock = lambda: now
    server.clock_ns = lambda: 5 * 10 ** 18
    window = {"deadline_at_ms": None, "expired": False}
    monkeypatch.setattr(composition.control, "approval_window", lambda: window)
    for setting, job_end, budget, expected in (
        (60.0, None, 5000, 60.0),  # Issue #19: 1-minute setting keeps a full 60 s hold instead of lapsing at 0 s.
        (900.0, None, 5000, 900.0),
        (900.0, now + 400, 5000, 400 - HOLD_MARGIN_SECONDS),
        (900.0, None, 300, 300 - HOLD_MARGIN_SECONDS),
        (None, None, 99999, MAX_HOLD_SECONDS),
        (5 * 3600.0, None, 99999, MAX_HOLD_SECONDS),
    ):
        server.answer_seconds, server.ends_at = setting, job_end
        window["deadline_at_ms"] = (5 * 10 ** 18 + budget * 10 ** 9) // 10 ** 6
        assert server._hold_ends() == pytest.approx(now + expected)


def test_a_turn_with_too_little_time_left_declines_its_card_at_once(tmp_path, monkeypatch):
    composition, calls, server, name, rows = _holding(tmp_path)
    monkeypatch.setattr(composition.control, "approval_window",
                        lambda: {"deadline_at_ms": (time.time_ns() // 10 ** 6) + 10_000, "expired": False})
    started = time.monotonic()
    reply = server.call(name, WRITE)
    assert time.monotonic() - started < 3 and APPROVAL_LAPSE_REASONS["not_answered"] in _text(reply)
    assert calls == [] and rows.cards() == ["held", "not_answered"]



@pytest.mark.parametrize("unreadable", ["status", "approval_window"])
def test_a_card_whose_state_cannot_be_read_is_declined_and_never_left_waiting(tmp_path, monkeypatch, unreadable):
    composition, calls, server, name, rows = _holding(tmp_path)

    def fails(*args, **kwargs):
        raise RuntimeError("store unreadable")
    monkeypatch.setattr(composition.control, unreadable, fails)
    reply = server.call(name, WRITE)
    assert APPROVAL_LAPSE_REASONS["not_answered"] in _text(reply) and calls == []
    assert composition.control.pending() == ()
    assert rows.cards() == ["held", "ended" if unreadable == "status" else "not_answered"]


# --- 5b fix round (Codex) ------------------------------------------------------------------------------------------
def test_a_decline_that_keeps_failing_is_tried_again_then_the_call_is_answered_and_nothing_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_tool_server, "HOLD_MARGIN_SECONDS", 0)
    monkeypatch.setattr(chat_tool_server, "LAPSE_RETRY_SECONDS", 0)
    composition, calls, server, name, rows = _holding(tmp_path, answer_seconds=0.5)
    tries = []

    def fails(*args, **kwargs):
        tries.append(1)
        raise RuntimeError("store busy")
    monkeypatch.setattr(composition.control, "decline", fails)
    reply = server.call(name, WRITE)
    assert _text(reply) == chat_tool_server.NOT_CLOSED and calls == []
    assert len(tries) == chat_tool_server.LAPSE_TRIES and rows.cards() == ["held", "left_pending"]
    assert len(composition.control.pending()) == 1, "left for approve1's seed (settle_left_cards)"


def test_a_decline_that_fails_once_is_tried_again_and_closes_the_card(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_tool_server, "HOLD_MARGIN_SECONDS", 0)
    monkeypatch.setattr(chat_tool_server, "LAPSE_RETRY_SECONDS", 0)
    composition, calls, server, name, rows = _holding(tmp_path, answer_seconds=0.5)
    real, tries = composition.control.decline, []

    def once(*args, **kwargs):
        tries.append(1)
        if len(tries) == 1:
            raise RuntimeError("store busy")
        return real(*args, **kwargs)
    monkeypatch.setattr(composition.control, "decline", once)
    reply = server.call(name, WRITE)
    assert APPROVAL_LAPSE_REASONS["not_answered"] in _text(reply) and len(tries) == 2
    assert composition.control.pending() == () and rows.cards() == ["held", "not_answered"]


def test_an_approval_that_wins_the_race_with_a_stop_is_not_run(tmp_path, monkeypatch):
    stop = threading.Event()
    composition, calls, server, name, rows = _holding(tmp_path, cancellation=stop)
    real = composition.control.decline

    def approved_first(invocation_id, **kwargs):
        pending, = composition.control.pending()
        _approve(composition.control, pending)  # The person's Approve lands just before the stop's decline.
        return real(invocation_id, **kwargs)
    monkeypatch.setattr(composition.control, "decline", approved_first)
    thread, answer = _call_in_thread(server, name)
    _held(server)
    stop.set()
    thread.join(10)
    assert _text(answer["reply"]) == STOPPED and calls == [] and rows.cards() == ["held", "approved_stopped"]
    assert composition.control.status(server.invocation_id(TOOL, WRITE, 1))["state"] == "approved"


def test_an_approval_seen_while_the_turn_is_stopping_is_not_run(tmp_path, monkeypatch):
    stop = threading.Event()
    composition, calls, server, name, rows = _holding(tmp_path, cancellation=stop)
    real, reads = composition.control.status, []

    def status(invocation_id):
        reads.append(1)
        if len(reads) == 2:
            pending, = composition.control.pending()
            _approve(composition.control, pending)
            stop.set()
        return real(invocation_id)
    monkeypatch.setattr(composition.control, "status", status)
    reply = server.call(name, WRITE)
    assert _text(reply) == STOPPED and calls == [] and rows.cards() == ["held", "approved_stopped"]


def test_a_call_queued_behind_a_held_card_is_refused_once_the_server_stops(tmp_path):
    composition, calls, server, name, rows = _holding(tmp_path)
    before = server.counts["calls"]  # The schema read that promoted the write tool.
    server._stopping.set()  # A read, which would run at once: refused, never started.
    assert _text(server.call("tool_catalog_page", {})) == STOPPED and server.counts["calls"] == before
    assert _text(server.call(name, WRITE)) == STOPPED and calls == [] and composition.control.pending() == ()
    assert rows.cards() == [], "no card was even written"


def _cut_fabric(tmp_path):
    from .test_paused_chat_deadline_settlement import paused
    fabric, _broker, _worker, calls, pending, _deadline = paused(tmp_path)
    return fabric, calls


def _not_paused(monkeypatch):
    """The cut held turn's lifecycle as the store has it: started, never paused (approve1's paused fixture minus its
    pause event). Its operation is real and still active."""
    from agent_rocko import chat_approval_answer
    real = chat_approval_answer._prior
    monkeypatch.setattr(chat_approval_answer, "_prior", lambda fabric, capsule, request_id: tuple(
        event for event in real(fabric, capsule, request_id) if event.event_type != "model.execution.paused"))


def test_approve1_s_seed_declines_a_card_left_by_a_turn_that_never_paused(tmp_path, monkeypatch):
    from agent_rocko.chat_approval_answer import ApprovalAnswerSweep
    from .test_approve1 import _control, _rows
    fabric, calls = _cut_fabric(tmp_path)
    _not_paused(monkeypatch)
    assert len(_control(fabric).pending()) == 1
    ApprovalAnswerSweep(fabric).scan_page()
    assert _control(fabric).pending() == () and not calls
    assert [row["details"]["reason"] for row in _rows(fabric, "orchestrator.chat.approval_lapsed")] == ["not_answered"]


def test_a_card_whose_operation_closed_is_left_inert_it_can_never_be_approved_or_run(tmp_path):
    from agent_rocko.chat_approval_answer import settle_left_cards
    from .test_approve1 import REQUEST, _control
    fabric, calls = _cut_fabric(tmp_path)
    fabric.cancel_chat(capsule_id="rocko", request_id=REQUEST)  # A Stop closed the turn's operation first.
    assert settle_left_cards(fabric, fabric._chat_capsule("rocko")) == 0
    pending, = _control(fabric).pending()
    with pytest.raises(Exception, match="not active"):
        _approve(_control(fabric), pending)
    assert not calls


@pytest.mark.parametrize("why", ["paused", "running", "held"])
def test_the_seed_leaves_a_paused_running_or_held_turn_s_card_alone(tmp_path, monkeypatch, why):
    from agent_rocko.chat_approval_answer import settle_left_cards
    from .test_approve1 import REQUEST, _control
    fabric, _ = _cut_fabric(tmp_path)
    if why != "paused":
        _not_paused(monkeypatch)
    capsule = fabric._chat_capsule("rocko")
    try:
        if why == "running":
            with fabric._active_chat_lock:
                fabric._active_chat_cancellations[("rocko", REQUEST)] = threading.Event()
        if why == "held":
            HELD[("rocko", REQUEST)] = "a-held-call"
        assert settle_left_cards(fabric, capsule) == 0 and len(_control(fabric).pending()) == 1
    finally:
        HELD.clear()
        with fabric._active_chat_lock:
            fabric._active_chat_cancellations.pop(("rocko", REQUEST), None)

def _left_pending_by_a_restart(composition, server, name):
    """The card a restart leaves: the executor wrote it and the process ended before any answer (no decline)."""
    invocation_id = server.invocation_id(TOOL, WRITE, 1)
    from agent_rocko.mediated_tool_builtin import mediated_tool_invocation_for_binding
    binding = server._bindings[name]
    invocation = mediated_tool_invocation_for_binding(
        invocation_id=invocation_id, operation_id=server.workload.operation_id, workload_id=server.workload.workload_id,
        workload_attempt=server.workload.workload_attempt, tool_id=binding.tool_id, tool_version=binding.tool_version,
        arguments=dict(WRITE), binding=server.routing_binding, lease_id=server.workload.lease_id,
        fencing_token=server.workload.fencing_token, created_at_ns=time.time_ns())
    with pytest.raises(MediatedToolApprovalRequired):
        server.executor.execute(invocation, server.routing_binding)
    pending, = composition.control.pending()
    return pending


@pytest.mark.parametrize("answered", [True, False])
def test_after_a_restart_the_rerun_uses_the_saved_answer_or_holds_again_on_the_same_card(tmp_path, answered):
    composition, calls, first, name, _ = _holding(tmp_path)
    pending = _left_pending_by_a_restart(composition, first, name)
    if answered:
        _approve(composition.control, pending)
    rows = _Rows()
    rerun = _server(composition, tmp_path, control=composition.control, answer_seconds=600.0, record=rows)
    rerun_name = _promote(rerun)
    thread, answer = _call_in_thread(rerun, rerun_name)
    if not answered:
        again = _held(rerun)
        assert again.invocation.invocation_id == pending.invocation.invocation_id, "the same card, not a second one"
        assert len([e for e in composition.executor.events_for_invocation(again.invocation.invocation_id)
                    if e.event_type == "mediated_tool.approval_required"]) == 1
        _approve(composition.control, again)
    thread.join(10)
    assert answer["reply"][0]["isError"] is False and len(calls) == 1, "approved: it runs once"
    assert rows.cards() == ([] if answered else ["held", "approved"])


def test_two_chats_each_hold_their_own_card_and_each_gets_its_own_answer(tmp_path):
    one = _holding(tmp_path / "one", capsule_id="chat-one", request_id="turn-one")
    two = _holding(tmp_path / "two", capsule_id="chat-two", request_id="turn-two")
    threads = [_call_in_thread(server, name) for _, _, server, name, _ in (one, two)]
    pending_one, pending_two = _held(one[2]), _held(two[2])
    assert held_call("chat-one", one[2].request_id) != held_call("chat-two", two[2].request_id)
    _approve(one[0].control, pending_one)
    two[0].control.decline(pending_two.invocation.invocation_id,
                           expected_invocation_sha256=pending_two.invocation.invocation_sha256, reason="declined")
    for thread, _ in threads:
        thread.join(10)
    assert threads[0][1]["reply"][0]["isError"] is False and len(one[1]) == 1
    assert APPROVAL_LAPSE_REASONS["declined"] in _text(threads[1][1]["reply"]) and two[1] == []


def test_without_a_control_a_card_is_still_refused_with_the_needs_card_words(tmp_path):
    composition, calls, _ = _composition(tmp_path, authority=_NoGrant())
    server = _server(composition, tmp_path)
    reply = server.call(_promote(server), WRITE)
    assert NEEDS_CARD in reply[0]["content"][0]["text"] and server.counts["held"] == 0 and HELD == {}


def test_the_cli_waits_longer_for_an_ar_call_than_a_card_is_held():
    from agent_rocko.claude_sdk_worker import CHAT_AR_TOOL_TIMEOUT_MS
    assert CHAT_AR_TOOL_TIMEOUT_MS >= (MAX_HOLD_SECONDS + 60) * 1000


def test_the_job_runner_gives_a_chat_server_the_watch_s_hold_card():
    from agent_rocko import cli_job_runner
    source = Path(cli_job_runner.__file__).read_text(encoding="utf-8")
    assert '            if chat and hasattr(server, "on_card"):\n                server.on_card = watch.hold_card' in source



def test_the_turn_gives_its_server_the_control_the_answer_setting_and_the_job_s_end(tmp_path, monkeypatch):
    """chat_native_turn._run's make(): the server the real turn makes, caught where the job would start it."""
    from types import SimpleNamespace
    from agent_rocko import chat_approval_answer, chat_native_turn, cli_job_fabric, cli_job_runner
    from agent_rocko.cli_job_runner import JobSettings
    from agent_rocko.model_provider import ModelExecutionCancelled
    from .test_chat_own_tools_5a import _request
    from agent_rocko.chat_native_turn import first_page
    composition, _, _ = _composition(tmp_path, authority=_NoGrant())
    made = []

    def job(adapter, **options):
        made.append(options["chat_tools"](tmp_path / "s.sock", options["copy"], 1234.5))
        raise ModelExecutionCancelled()
    monkeypatch.setattr(cli_job_runner, "run_cli_job", job)
    monkeypatch.setattr(cli_job_fabric, "_run_job", lambda cli, run, cancellation, **activity: run(cli.adapter, cancellation))
    monkeypatch.setattr(cli_job_fabric, "_job_settings", lambda cli: JobSettings())
    monkeypatch.setattr(chat_native_turn, "turn_prompt", lambda request, turn, **context: "prompt")
    monkeypatch.setattr(chat_approval_answer.ApprovalAnswerSweep, "_limit_minutes", lambda self: 7)
    fabric = SimpleNamespace(operation_log=SimpleNamespace(emit=lambda **row: None), state_root=tmp_path)
    turn = SimpleNamespace(cli=SimpleNamespace(adapter=SimpleNamespace(provider_name="claude")), folder=tmp_path,
                           hidden=(), extra=(), mode="both")
    request = _request()
    page = first_page(composition.runner, request)
    with pytest.raises(ModelExecutionCancelled):
        chat_native_turn._run(fabric, SimpleNamespace(capsule_id="rocko"), request.request_id, request, composition,
                              turn, tmp_path / "job", tmp_path / "done.json", page[:2], page[2], page[3], None)
    server, = made
    assert server.control is composition.control and server.answer_seconds == 7 * 60.0 and server.ends_at == 1234.5

# --- The job watch ------------------------------------------------------------------------------------------------
class _Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def _watch(clock):
    watch = JobWatch(limits=JobLimits(), clock=clock, window=600.0, proc_root="/nonexistent-proc")
    watch._sample = lambda now: None  # No processes in this test; only the clocks are under test.
    return watch


def test_a_held_card_is_the_watch_s_pulse_and_its_time_is_left_out_of_the_job_s_clocks():
    clock = _Clock()
    watch = _watch(clock)
    clock.now += 100
    before = watch._no_new(clock.now)
    watch.hold_card(True)
    for _ in range(20):  # 20 minutes held: past no_progress (5 min) and the window (10 min).
        clock.now += 60
        watch.check()
        assert watch.vouched()
    watch.hold_card(False)
    watch.check()
    assert watch._no_new(clock.now) == pytest.approx(before) and watch.card_seconds == pytest.approx(1200)
    clock.now += 199
    watch.check()  # The 100 s quiet before the card still count (fix round (5)): 299 s quiet in all.
    clock.now += 2
    with pytest.raises(JobStopped):
        watch.check()


def test_without_a_held_card_a_quiet_job_is_stopped_as_before():
    clock = _Clock()
    watch = _watch(clock)
    clock.now += 301
    with pytest.raises(JobStopped):
        watch.check()


# --- The fabric: a held call is not resumed by the page --------------------------------------------------------------
def test_the_fabric_answers_resume_required_false_for_a_held_call_and_marks_the_activity(tmp_path):
    from .test_approve1 import REQUEST, _ids
    from .test_paused_chat_deadline_settlement import paused
    fabric, _broker, _worker, calls, pending, _deadline = paused(tmp_path)
    invocation_id, sha = _ids(pending)
    HELD[("rocko", REQUEST)] = invocation_id
    try:
        result = fabric.chat_tool_control(capsule_id="rocko", request_id=REQUEST, action="approve",
                                          invocation_id=invocation_id, expected_invocation_sha256=sha,
                                          approval_id="approval-5b", approved_by="user",
                                          expires_at_ns=time.time_ns() + 10 ** 12)
        assert result["resume_required"] is False and not calls, "the held call runs in its own turn, not here"
        stop = threading.Event()
        with fabric._active_chat_lock:
            fabric._active_chat_cancellations[("rocko", REQUEST)] = stop
        rows = fabric.chat_activity(capsule_id="rocko")["active_requests"]
        assert rows == [{"request_id": REQUEST, "status": "working", "card": "held", "held_invocation_id": invocation_id}]
        stop.set()
        assert fabric.chat_activity(capsule_id="rocko")["active_requests"] == [
            {"request_id": REQUEST, "status": "stopping"}], "no card shown once a Stop is asked"
        with fabric._active_chat_lock:
            del fabric._active_chat_cancellations[("rocko", REQUEST)]
    finally:
        HELD.clear()


def test_the_fabric_s_decline_of_a_held_call_does_not_ask_for_a_resume(tmp_path):
    from .test_approve1 import REQUEST, _ids
    from .test_paused_chat_deadline_settlement import paused
    fabric, _broker, _worker, _calls, pending, _deadline = paused(tmp_path)
    invocation_id, sha = _ids(pending)
    HELD[("rocko", REQUEST)] = "another-call"
    try:
        result = fabric.chat_tool_control(capsule_id="rocko", request_id=REQUEST, action="decline",
                                          invocation_id=invocation_id, expected_invocation_sha256=sha)
        assert result["resume_required"] is True, "a card that is not the held call is a paused card: resumed"
    finally:
        HELD.clear()
    fabric2, _b, _w, _c, pending2, _d = paused(tmp_path / "again")
    invocation_id2, sha2 = _ids(pending2)
    HELD[("rocko", REQUEST)] = invocation_id2
    try:
        result = fabric2.chat_tool_control(capsule_id="rocko", request_id=REQUEST, action="decline",
                                           invocation_id=invocation_id2, expected_invocation_sha256=sha2)
        assert result["resume_required"] is False and result["receipt"]["error_code"] == "approval_declined"
    finally:
        HELD.clear()


# --- The page's client under Node ------------------------------------------------------------------------------------
SCRIPT = """
  import assert from 'node:assert/strict';
  const { ConversationClient } = await import(process.argv[1]);
  const posts = [];
  const sha = 'b'.repeat(64);
  const invocation = { schema_version: '1.0.0', invocation_id: 'inv-1', operation_id: 'op', workload_id: 'w',
    workload_attempt: 1,
    tool_id: 'application.workspaces.manage', tool_version: '1', role_id: 'r', selected_skill_ids: [],
    arguments: {}, created_at_ns: 1, lease_id: 'l', fencing_token: 1, routing_receipt_sha256: 'c'.repeat(64) };
  let answers = {};
  const applicationClient = {
    async invoke(path, options) {
      if (options?.method === 'POST') {
        posts.push(options.body);
        const answer = answers[options.body.action];
        if (answer instanceof Error) throw answer;
        return answer;
      }
      if (path.includes('chat_work_activity')) return answers.activity;
      throw new Error('unexpected call ' + path);
    },
    stream() { throw new Error('no stream in this test'); },
  };
  const ticks = [];
  const client = new ConversationClient({ applicationClient,
    orchestratorClient: { resolveCapsule: async (id) => ({ capsuleId: id, sessionId: 'session-' + id,
      status: 'active', capsuleKind: 'master_orchestrator' }) },
    setTimeoutImpl: (fn) => { ticks.push(fn); return ticks.length; }, clearTimeoutImpl: () => {} });
  const controller = new AbortController();
  const handle = {
    key: 'k', phase: 'streaming', hydrated: true, epoch: 1, error: null, heldCard: null, disposed: false,
    recentlyAnsweredHeld: new Map(),
    controller, activeTurn: { requestId: 'r-1', cancelRequested: false },
    capsule: { capsuleId: 'rocko', sessionId: 'session-rocko', status: 'active' },
    turns: [], remoteRequests: [], activityTurns: [], delegatedWork: { state: 'available', workflows: [] },
  };
  client._ensureLive = () => {};
  client._resolveHandle = (h) => h;
  client._publish = () => {};
  client._handles.set('k', handle);
  client.state = (h) => ({ heldCard: client._snapshot(h).heldCard });

  // 1. The open stream's activity read notes the held card; the snapshot shows it for this running turn only.
  const activity = (card) => ({ schema_version: 2, capsule_id: 'rocko', session_id: 'session-rocko', stream_sequence: 3,
    active_requests: [{ request_id: 'r-1', status: 'working', ...(card ? { card: 'held' } : {}) }],
    delegated_work: { state: 'available', workflows: [] } });
  answers.activity = activity(true);
  client._watchOpenStream(handle, 'r-1', controller);
  await ticks.shift()();
  assert.equal(handle.heldCard, 'r-1');
  assert.equal(client._snapshot(handle).heldCard, 'r-1');
  assert.equal(client._snapshot(handle).phase, 'streaming', 'the turn runs on');
  handle.activeTurn.cancelRequested = true;
  assert.equal(client._snapshot(handle).heldCard, null, 'not while a Stop is asked');
  handle.activeTurn.cancelRequested = false;

  // 2. Review, then Approve: the same chat actions; resume_required false; no resume; the card is let go.
  const pending = { operation_id: 'op', pending: [{ schema_version: '1.0.0', invocation, invocation_sha256: sha,
    definition_sha256: 'd'.repeat(64), catalog_sha256: 'e'.repeat(64), requested_at_ns: 1,
    request_event_hash: 'f'.repeat(64) }] };
  answers.pending = pending;
  let resumed = 0;
  client._resumeApprovedTurn = async () => { resumed += 1; };
  client._executeTurn = async () => { resumed += 1; };
  const review = await client.heldApproval(handle);
  assert.equal(review.held, true);
  assert.equal(review.invocation.invocationId, 'inv-1');
  answers.approve = { approval: { schema_version: '1.0.0', approval_id: 'a-1', invocation_sha256: sha, approved_by: 'user',
    granted_at_ns: 2, expires_at_ns: 3 }, invocation, invocation_sha256: sha, resume_required: false };
  await client.approveHeld(handle, { invocationId: 'inv-1', expectedInvocationSha256: sha });
  assert.deepEqual(posts.map((b) => b.action), ['pending', 'pending', 'approve']);
  assert.equal(posts[2].request_id, 'r-1');
  assert.equal(handle.heldCard, null);
  assert.equal(resumed, 0, 'the page never resumes a held card');

  // 3. An answer that asks for a resume is not a held card's: refused.
  handle.heldCard = 'r-1';
  answers.approve = { ...answers.approve, resume_required: true };
  await assert.rejects(client.approveHeld(handle, { invocationId: 'inv-1', expectedInvocationSha256: sha }),
    /differs/);

  // 4. Decline: the reviewed call, no reason field, resume_required false.
  posts.length = 0;
  handle.heldCard = 'r-1';
  answers.decline = { receipt: { status: 'failed', error_code: 'approval_declined' }, invocation,
    invocation_sha256: sha, resume_required: false };
  await client.declineHeld(handle, { invocationId: 'inv-1', expectedInvocationSha256: sha });
  assert.deepEqual(posts.map((b) => b.action), ['pending', 'decline']);
  assert.equal(Object.hasOwn(posts[1], 'reason'), false);
  assert.equal(handle.heldCard, null);
  assert.equal(resumed, 0);

  // 5. No held card for this turn: nothing is posted.
  posts.length = 0;
  await assert.rejects(client.heldApproval(handle), /no held approval/);
  assert.deepEqual(posts, []);

  // 6. The activity's card mark is only for a working request.
  answers.activity = { ...activity(false), active_requests: [{ request_id: 'r-1', status: 'stopping', card: 'held' }] };
  handle.heldCard = 'r-1';
  client._watchOpenStream(handle, 'r-1', controller);
  await ticks.shift()();
  assert.equal(handle.heldCard, 'r-1', 'an invalid activity read changes nothing');
  answers.activity = activity(false);
  await ticks.shift()();
  assert.equal(handle.heldCard, null, 'the card is let go when the activity no longer shows it');
"""


def _node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped UI client")
    return node


def test_the_page_shows_a_held_card_answers_it_and_never_resumes_the_running_turn():
    result = subprocess.run([_node(), "--input-type=module", "--eval", SCRIPT,
                             (UI / "conversation-client.js").as_uri()], text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_the_card_panel_opens_for_a_held_card_and_answers_it_with_the_held_calls():
    page = (UI / "app.js").read_text(encoding="utf-8")
    assert 'const cardOpen = (snapshot) => snapshot.phase === "waiting_approval" || snapshot.heldCard != null;' in page
    assert "approvalPanel.hidden = !cardOpen(snapshot);" in page
    assert "? conversationClient.heldApproval(handle) : conversationClient.pendingApproval(handle);" in page
    assert "const continuation = approvalReview.held === true\n      ? conversationClient.approveHeld(handle, {" in page
    assert "const answer = approvalReview.held === true\n      ? conversationClient.declineHeld(handle, {" in page
