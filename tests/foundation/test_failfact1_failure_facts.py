"""failfact1 (the auditor, try 63): a failed model connection says why, as a small closed set of facts.

Try 63: Rocko's own-tools turn on claude-sdk failed after 57.9 s ("The model connection failed 3 times in a row") and
nothing in AR's rows said why. Now the job's watch keeps the failure's kind (cli_job_watch.FAILURE_KINDS), its HTTP
status as a whole number or None, the attempts and each attempt's seconds, and the same four fields are on the CLI job
run row, the own-tools turn row and the backup's row. Only the CLI's fixed fields and AR's fixed diagnostic codes are
read; nothing of its text, no message, header, address or path reaches a row.

Real child processes on the call path: the Codex stand-in CLI through AR's real worker step (run_worker, the job
runner, the sandbox, the watch: test_job_end_table's), and the Claude stand-in through the real own-tools turn
(test_chat_own_tools_5a's), each printing what its CLI prints when its model connection fails."""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace as NS

import pytest

from agent_rocko import chat_native_turn, claude_sdk_worker, cli_job_fabric as fab
from agent_rocko.chat_model_backup import ChatModelBackups
from agent_rocko.cli_job_watch import FAILURE_KINDS, JobWatch, failure_fields, failure_kind
from agent_rocko.model_provider import ModelProviderError
from .test_chat_own_tools_5a import _composition, _fabric as _chat_fabric, _turn, claude  # noqa: F401
from .test_job_end_table import _limits, ends  # noqa: F401
from .test_job_stop_keeps_work import POSIX, _runs, _seam, project_area  # noqa: F401
from .test_job_vouched_limit import SANDBOX

FIELDS = ("failure_kind", "http_status", "attempts", "attempt_seconds")


def _says(*documents):
    return "says:" + "||".join(json.dumps(document) for document in documents)


CODEX_CASES = {
    "status_503": (_says(*[{"type": "error", "message": "upstream", "status": 503}] * 3), "http_status", 503, 3),
    "reset": (_says(*[{"type": "error", "message": "read ECONNRESET"}] * 3), "connection_reset", None, 3),
    "unknown": (_says(*[{"type": "error", "message": f"Reconnecting... {n}/5 (stream disconnected)"}
                        for n in (1, 2, 3)]), "other", None, 3),
    "status_429": (_says({"type": "error", "message": "slow down", "status": 429}), "rate_limit", 429, 1),
}


NULLS = dict.fromkeys(FIELDS)


def _checked(facts, kind, status, attempts):
    assert facts["failure_kind"] == kind and facts["http_status"] == status and facts["attempts"] == attempts, facts
    assert len(facts["attempt_seconds"]) == attempts and all(s >= 0 for s in facts["attempt_seconds"]), facts


@POSIX
@SANDBOX
@pytest.mark.parametrize("case", sorted(CODEX_CASES))
def test_real_codex_child_its_run_row_and_error_say_why_the_connection_failed(ends, monkeypatch, case):
    prompt, kind, status, attempts = CODEX_CASES[case]
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits())
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt=prompt)
    row, = _runs(ends.root)
    _checked({key: row[key] for key in FIELDS}, kind, status, attempts)
    _checked(failure_fields(stopped.value.failure_facts), kind, status, attempts)
    assert "ECONNRESET" not in json.dumps(row) and "upstream" not in json.dumps(row), "no CLI text in the row"


@POSIX
@SANDBOX
def test_real_codex_child_that_never_connects_says_no_response(ends, monkeypatch):
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits(never_connected_seconds=6.0))
    with pytest.raises(fab.OwnToolsError):
        run(prompt="waits")
    row, = _runs(ends.root)
    assert row["stopped_by"] == "never_connected"
    _checked({key: row[key] for key in FIELDS}, "no_response", None, 1)


RETRYING_CLAUDE = r'''#!{python} -I
import json, sys, time
sys.stdin.read()
def out(**doc):
    print(json.dumps(doc), flush=True)
out(type="job", event="model")
for _ in range(3):  # What AR's Claude worker prints for each api_retry the SDK reports (an overloaded 529).
    out(type="job", event="retry", kind="http_status", http_status=529)
time.sleep(60)
'''


@POSIX
@SANDBOX
def test_real_claude_turn_that_fails_three_times_says_why_on_its_row_and_its_error(claude, monkeypatch, tmp_path):
    """Try 63's case: Rocko's own-tools turn stops after three retries in a row; its row and the error the chat's
    backup receives carry the kind, the status, the attempts and their seconds."""
    (claude.root / "prog" / "bin" / "fakeclaude").write_text(RETRYING_CLAUDE.format(python=sys.executable))
    composition, _, _ = _composition(tmp_path)
    fabric = _chat_fabric(claude)
    with pytest.raises(ModelProviderError) as failed:
        _turn(claude, monkeypatch, composition, fabric)
    assert failed.value.code == "provider_unavailable"
    row, = fabric.operation_log.kind(chat_native_turn.ROW)
    assert row["details"]["stopped_by"] == "retrying"
    _checked({key: row["details"][key] for key in FIELDS}, "http_status", 529, 3)
    _checked(failure_fields(failed.value.failure_facts), "http_status", 529, 3)


@pytest.mark.parametrize("data,expected", [
    ({"error_status": 529, "error": "server_error"}, ("http_status", 529)),
    ({"error_status": 429, "error": "rate_limit"}, ("rate_limit", 429)),
    ({"error_status": 401}, ("auth", 401)),
    ({"error_status": 402}, ("usage_limit", 402)),
    ({"error_status": None, "error": "authentication_failed"}, ("auth", None)),
    ({"error_status": None, "error": "billing_error"}, ("usage_limit", None)),
    ({"error_status": None, "error": "unknown", "message": "ECONNRESET at 10.0.0.1"}, ("other", None)),
    ({"error_status": True, "error": "a new label"}, ("other", None)),
    (None, ("other", None)),
])
def test_claude_worker_reads_only_the_retry_s_fixed_fields(data, expected):
    facts = claude_sdk_worker._retry_facts(data)
    # Slice 5 (a): the SDK's own label rides along when it is one of the SDK's fixed labels; nothing else does.
    label = data.get("error") if isinstance(data, dict) else None
    named = {"error": label} if label in claude_sdk_worker._RETRY_ERRORS else {}
    assert (facts["kind"], facts["http_status"]) == expected
    assert {key: value for key, value in facts.items() if key not in ("kind", "http_status")} == named


def test_the_closed_set_holds_and_rows_get_none_when_nothing_failed():
    assert failure_kind("dns_lookup_of_x") == ("other", None) and failure_kind("tls", 999) == ("tls", None)
    assert failure_fields(None) == dict.fromkeys(FIELDS)
    clock = iter(range(100)).__next__
    watch = JobWatch(limits=_limits(), clock=lambda: float(clock()))
    assert watch.summary()["failure"] is None
    watch.retry("made_up", 503)
    assert watch.failure_kind == "other" and watch.failure_facts() is None and set(FAILURE_KINDS) >= {"other", "no_response"}


class _Fabric:
    def __init__(self):
        self.rows = []

    def _emit(self, **row):
        self.rows.append(row)


@pytest.mark.parametrize("facts", [None, {"failure_kind": "http_status", "http_status": 529, "attempts": 3,
                                          "attempt_seconds": [19.1, 19.4, 19.3]}])
def test_the_backup_row_carries_the_failed_turn_s_facts(facts):
    fabric = _Fabric()
    error = ModelProviderError("provider_unavailable", "The model connection failed 3 times in a row")
    if facts is not None:
        error.failure_facts = facts
    ChatModelBackups(fabric)._facts_row(NS(capsule_id="rocko"), "turn-63", error, outcome="requested",
                                        failed_route_ref="model-route:cli/claude-main", next_route_ref="endpoint:ds")
    row, = fabric.rows
    assert row["event_type"] == "orchestrator.chat.backup_failure_facts" and row["outcome"] == "requested"
    assert {key: row["details"][key] for key in FIELDS} == (failure_fields(facts))
    assert row["details"]["code"] == "provider_unavailable" and "times" not in json.dumps(row["details"])


# --- Fix round (Codex, 4 findings) ---------------------------------------------------------------------------------

@POSIX
@SANDBOX
def test_fr2_real_codex_child_whose_model_failed_its_turn_keeps_nulls(ends, monkeypatch):
    """(2) turn.failed with nothing saying the connection failed: the model failed its turn, not the connection."""
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits())
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt=_says({"type": "turn.failed", "error": {"message": "it failed"}}))
    row, = _runs(ends.root)
    assert {key: row[key] for key in FIELDS} == NULLS and stopped.value.code == "provider_failed"
    assert getattr(stopped.value, "failure_facts", None) is None


@POSIX
@SANDBOX
def test_fr2_real_claude_process_that_exits_is_cli_exit(claude, monkeypatch, tmp_path):
    """(2) The CLI's process really exited (code 3, nothing printed): cli_exit, one attempt."""
    (claude.root / "prog" / "bin" / "fakeclaude").write_text(f"#!{sys.executable} -I\nimport sys\nsys.exit(3)\n")
    composition, _, _ = _composition(tmp_path)
    fabric = _chat_fabric(claude)
    with pytest.raises(ModelProviderError) as failed:
        _turn(claude, monkeypatch, composition, fabric)
    row, = fabric.operation_log.kind(chat_native_turn.ROW)
    assert failed.value.code == "cli_exit_error"
    _checked({key: row["details"][key] for key in FIELDS}, "cli_exit", None, 1)


RECOVERING_CLAUDE = r'''#!{python} -I
import json, sys
sys.stdin.read()
def out(**doc):
    print(json.dumps(doc), flush=True)
out(type="job", event="model")
out(type="job", event="retry", kind="http_status", http_status=529)  # One overloaded try, then the call came back.
out(type="job", event="model")
out(type="job", event="result", text="done")
out(job=True, result_shape={{}}, usage={{"input_tokens": 1, "output_tokens": 1}})
'''


@POSIX
@SANDBOX
def test_fr1_real_claude_turn_that_recovers_from_a_retry_carries_nulls(claude, monkeypatch, tmp_path):
    (claude.root / "prog" / "bin" / "fakeclaude").write_text(RECOVERING_CLAUDE.format(python=sys.executable))
    composition, _, _ = _composition(tmp_path)
    fabric = _chat_fabric(claude)
    _turn(claude, monkeypatch, composition, fabric)
    row, = fabric.operation_log.kind(chat_native_turn.ROW)
    assert row["details"]["ok"] is True and {key: row["details"][key] for key in FIELDS} == NULLS


def _watch():
    clock = iter(range(1000)).__next__
    return JobWatch(limits=_limits(), clock=lambda: float(clock()))


def test_fr1_only_the_call_that_finally_failed_is_reported():
    watch = _watch()
    watch.retry("http_status", 503)
    watch.retry("http_status", 503)
    watch.model_event()  # The first call came back.
    assert watch.failure_facts() is None and watch.summary()["failure"] is None
    limit = watch.limits.retry_run
    for _ in range(limit):
        watch.retry("connection_reset")
    with pytest.raises(Exception):
        watch.named_stop()
    facts = watch.failure_facts()
    assert facts["failure_kind"] == "connection_reset" and facts["attempts"] == limit and len(facts["attempt_seconds"]) == limit
    assert facts["http_status"] is None


def test_fr1_a_cancelled_or_other_stop_carries_nulls():
    watch = _watch()
    watch.retry("http_status", 503)
    watch.failure("job_waiting_input", "approval_requested", "The CLI asked for approval")
    with pytest.raises(Exception):
        watch.named_stop()
    assert watch.failure_facts() is None


def test_fr4_the_attempt_count_is_clamped_at_source_and_in_the_validator():
    from agent_rocko.cli_job_watch import MAX_ATTEMPTS_COUNTED
    watch = _watch()
    watch.attempts = MAX_ATTEMPTS_COUNTED - 1
    watch.retry()
    watch.retry()
    assert watch.attempts == MAX_ATTEMPTS_COUNTED and len(watch.attempt_seconds) == 2
    row = failure_fields({"failure_kind": "other", "attempts": 10 ** 9, "attempt_seconds": [1.0]})
    assert row["attempts"] == MAX_ATTEMPTS_COUNTED


class _RaisingLog:
    def _emit(self, **row):
        raise OSError("the log is full")


def test_fr3_a_log_that_raises_never_stops_the_backup(monkeypatch):
    backups = ChatModelBackups(_RaisingLog())
    payload = {"failed_route_ref": "model-route:cli/claude-main", "next_route_ref": "endpoint:ds", "number": 1}
    notice = NS(as_dict=lambda: {"backup": payload})
    started = []
    monkeypatch.setattr(backups, "_prepare", lambda capsule, request_id, error, stopped=None: notice)
    monkeypatch.setattr(backups, "_start", lambda capsule_id, given: started.append(given))
    error = ModelProviderError("provider_unavailable", "The model connection failed 3 times in a row")
    error.failure_facts = {"failure_kind": "other", "http_status": None, "attempts": 3, "attempt_seconds": [1, 1, 1]}
    backups.after_failure(NS(capsule_id="rocko"), "turn-63", error)
    assert started == [notice]


def test_fr2_the_parser_records_no_kind_for_a_turn_the_model_failed():
    """(2) At the parser itself: turn.failed without a status sets no kind (the stop rule would also hide one)."""
    from agent_rocko import cli_job_runner
    watch = _watch()
    steps = NS(add=lambda *args, **values: None)
    cli_job_runner._classify_error({"type": "turn.failed", "error": {"message": "it failed"}}, watch, steps,
                                   terminal=True)
    assert watch.failure_kind is None and watch.pending is not None
    watch2 = _watch()
    cli_job_runner._classify_error({"type": "turn.failed", "error": {"message": "x", "status": 503}}, watch2, steps,
                                   terminal=True)
    assert (watch2.failure_kind, watch2.failure_status) == ("http_status", 503)


class _Rows:
    def __init__(self):
        self.rows = []

    def _emit(self, **row):
        self.rows.append(row)


def test_fr3_a_notice_whose_fields_cannot_be_read_never_turns_a_started_backup_into_a_skip(monkeypatch):
    fabric = _Rows()
    backups = ChatModelBackups(fabric)
    started = []

    def unreadable():
        raise ValueError("no fields")
    notice = NS(as_dict=unreadable)
    monkeypatch.setattr(backups, "_prepare", lambda capsule, request_id, error, stopped=None: notice)
    monkeypatch.setattr(backups, "_start", lambda capsule_id, given: started.append(given))
    backups.after_failure(NS(capsule_id="rocko"), "turn-63", ModelProviderError("provider_unavailable", "failed"))
    assert started == [notice]
    assert not [row for row in fabric.rows if row["event_type"] == "orchestrator.chat.backup_skipped"], fabric.rows
