"""Source334a (baby step 5, the hosted and CLI routes worked in): after a Codex or Grok call or job is refused for a
rate limit, AR asks that CLI once, off the call's path, for its login's usage and reset times: Codex through
`codex app-server` (`initialize`, `initialized`, `account/rateLimits/read` and nothing else), Grok through
`grok usage --json`. The facts are kept in account_facts per window and shown in the login's account note; a window
used up with a known reset marks the login out until that reset (reason "limit") in place of the growing wait. With
no usable answer: today's behaviour, and one log row saying why.

Before: a refusal was only error text, so a Codex or Grok login got the growing wait (30 s first) whatever its real
reset was, and the person never saw a share used or a reset time for these logins.

What is a stand-in here, and only that: the two CLI programs (real child processes in AR's own runner, with its
containment, in the place of `codex app-server` and `grok usage --json`), their answers, and the logins' homes (empty
folders). No login file is opened or read; the stand-ins have none.
"""
from __future__ import annotations

import json
import os
import stat
import sys
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from agent_rocko import account_facts
from agent_rocko import cli_usage_read as usage
from agent_rocko import model_call_watch
from agent_rocko import model_route_cooling as cooling
from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelProviderCleanupError, ModelProviderError
from agent_rocko.native_cli_provider import CodexCliModelAdapter, GrokCliModelAdapter
from agent_rocko.operation_debug_log import OperationDebugLog

CODEX, GROK = "openai.codex-cli", "xai.grok-cli"
CONTAINED = sys.platform == "linux"

APP_SERVER = r'''#!{python}
"""A stand-in for `codex app-server`: it keeps every line AR writes, and answers by its mode."""
import json, sys, time
mode, log, beat, result = {mode!r}, {log!r}, {beat!r}, {result!r}
if sys.argv[1:] != ["app-server"] or mode == "no_app_server":
    print("error: unrecognized subcommand", file=sys.stderr)
    sys.exit(2)
out = lambda value: print(json.dumps(value), flush=True)
for raw in sys.stdin:
    with open(log, "a") as stream:
        stream.write(raw if raw.endswith("\n") else raw + "\n")
    message = json.loads(raw)
    if mode == "hang":
        while True:
            open(beat, "w").write(str(time.time()))
            time.sleep(0.05)
    if message.get("method") == "initialize":
        out({{"id": message["id"], "result": {{"userAgent": "stand-in/0", "codexHome": "/stand-in/home"}}}})
    elif message.get("method") == "account/rateLimits/read":
        out({{"method": "account/rateLimits/updated", "params": {{}}}})  # A notification first,
        out({{"id": "srv-1", "method": "item/tool/requestUserInput", "params": {{}}}})  # a request AR must not answer,
        out({{"id": 1, "result": {{}}}})  # and an answer to another id: all read past.
        if mode == "error":
            out({{"id": message["id"], "error": {{"code": -32600, "message": "not signed in", "data": None}}}})
        elif mode == "error_text":  # An error code that is text, not a number.
            out({{"id": message["id"], "error": {{"code": "someone@example.com", "message": "no"}}}})
        elif mode == "odd_keys":  # Keys that are an address and a long token, beside real field names.
            out({{"id": message["id"], "result": {{"someone@example.com": 1, "tok_" + "x" * 60: {{"tier": 2}},
                                                   "plan": {{"tier": 3, "ab-cd-ef": 4}}}}}})
        elif mode == "unknown":
            out({{"id": message["id"], "result": {{"plan": {{"tier": "private-tier"}}, "weekly": 5}}}})
        else:
            out({{"id": message["id"], "result": result}})
        out({{"id": 1, "result": {{}}}})  # An answer to another id after AR's own: read past too.
'''

GROK_USAGE = r'''#!{python}
"""A stand-in for `grok usage --json`, by its mode; every run is counted."""
import json, sys, time
mode, calls, beat, answer = {mode!r}, {log!r}, {beat!r}, {result!r}
open(calls, "a").write(" ".join(sys.argv[1:]) + "\n")
if sys.argv[1:] != ["usage", "--json"]:
    sys.exit(64)
if mode == "not_here":
    print("Error: `grok usage` can't show your plan's usage here yet. Run /usage inside grok instead.", file=sys.stderr)
    sys.exit(1)
if mode == "exit3":
    sys.exit(3)
if mode == "not_json":
    print("usage: 12%")
if mode == "unknown":
    print(json.dumps({{"plan": {{"tier": "private-tier"}}, "remaining": 7}}))
if mode == "known":
    print(json.dumps(answer))
while mode == "hang":
    open(beat, "w").write(str(time.time()))
    time.sleep(0.05)
'''


class Log:
    """AR's real operation log in the test folder: it refuses a row whose type or outcome is not a lowercase
    identifier, and record_step drops a refused row without a word, so a row kept here is a row AR keeps."""
    def __init__(self, folder):
        self.real, self.rows = OperationDebugLog(folder), []

    def emit(self, **fields):
        self.real.emit(**fields)
        self.rows.append(fields)

    def reads(self):
        return [(row["outcome"], row["details"].get("reason")) for row in self.rows
                if row["event_type"] == "cli_usage.read"]


@pytest.fixture
def log(monkeypatch, tmp_path):
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {}, raising=False)
    monkeypatch.setattr(cooling, "_unsaved", [], raising=False)
    monkeypatch.setattr(cooling, "_path", None, raising=False)
    for name in ("_limits", "_balances", "_tried"):
        monkeypatch.setattr(account_facts, name, {})
    monkeypatch.setattr(account_facts, "_path", account_facts._path)  # Put back after the test.
    account_facts.use_path(tmp_path / "account-facts.json")
    monkeypatch.setattr(usage, "_reading", set())
    monkeypatch.setattr(usage, "_not_here", {})
    value = Log(tmp_path / "logs")
    monkeypatch.setattr(model_call_watch, "_log", value)
    return value


def _stand_in(tmp_path, template, name, mode, result=None):
    folder = tmp_path / "bin"
    folder.mkdir(exist_ok=True)
    program = folder / name
    log, beat = tmp_path / f"{name}-lines.txt", tmp_path / f"{name}-beat.txt"
    program.write_text(template.format(python=sys.executable, mode=mode, log=str(log), beat=str(beat), result=result),
                       encoding="utf-8")
    program.chmod(program.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return program, log, beat


def _codex(tmp_path, mode, result=None):
    program, log, beat = _stand_in(tmp_path, APP_SERVER, "codex", mode, result)
    adapter = CodexCliModelAdapter(executable=str(program), workspace_root=tmp_path, scratch_root=tmp_path,
                                   environment={"CODEX_HOME": str(tmp_path / "codex-home")})
    return adapter, log, beat


def _grok(tmp_path, mode, result=None):
    program, log, beat = _stand_in(tmp_path, GROK_USAGE, "grok", mode, result)
    (tmp_path / "grok-home").mkdir(exist_ok=True)
    adapter = GrokCliModelAdapter(executable=str(program), workspace_root=tmp_path, scratch_root=tmp_path,
                                  environment={"GROK_HOME": str(tmp_path / "grok-home")})
    return adapter, log, beat


def _limits(now, used=100, weekly=42):
    return {"rateLimits": {"limitId": "codex", "planType": "plus", "rateLimitReachedType": "primary",
                           "primary": {"usedPercent": used, "windowDurationMins": 300, "resetsAt": now + 3600},
                           "secondary": {"usedPercent": weekly, "windowDurationMins": 10080,
                                         "resetsAt": now + 3 * 86400}},
            "rateLimitsByLimitId": {}}


def _settle():
    """The read runs on its own thread: wait for it to finish."""
    end = time.monotonic() + 30
    while any(thread.name == "ar-cli-usage-read" and thread.is_alive() for thread in threading.enumerate()):
        assert time.monotonic() < end, "the read never ended"
        time.sleep(0.02)


def _lines(log):
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def _still_beating(beat):
    """Whether a hung stand-in is still running: its heartbeat file keeps changing."""
    first = beat.read_text(encoding="utf-8") if beat.exists() else None
    time.sleep(0.4)
    return beat.exists() and beat.read_text(encoding="utf-8") != first


def test_real_child_a_codex_call_refused_for_its_limit_is_out_until_the_reset_codex_names(tmp_path, monkeypatch, log):
    """The whole path: the call's own child is refused for the rate limit, the refusal reads app-server once, and the
    login is marked out until the used-up window's reset, with both windows in the account note."""
    from .test_model_call_watch import WatchLimits, _cli_request
    now = int(time.time())
    adapter, lines, _ = _codex(tmp_path, "ok", _limits(now))
    monkeypatch.setattr(native, "CLI_LIMITS", WatchLimits(5, 5, 20))
    refusal = ("print(json.dumps({'type':'error','error':'slow down','code':'rate_limit_exceeded','status':429}),"
               "flush=True)\nsys.exit(1)\n")
    monkeypatch.setattr(adapter, "_command", lambda *_: [sys.executable, "-c", "import json,sys\nsys.stdin.read()\n"
                                                         + refusal])
    with pytest.raises(ModelProviderError) as refused:
        adapter.execute(_cli_request(stream=False))
    assert refused.value.code == "provider_rate_limited"
    _settle()
    assert [line["method"] for line in _lines(lines)] == list(usage.METHODS)
    assert cooling.held_reason(CODEX) == "limit"
    assert now + 3600 - 5 <= time.time() + cooling.left(CODEX) <= now + 3600 + 5, "out until Codex's own reset"
    note = account_facts.note(CODEX)
    assert "5-hour limit reached" in note and "42% of the weekly limit used" in note
    row, = [row for row in log.rows if row["event_type"] == "cli_usage.read"]
    assert row["outcome"] == "read" and row["details"]["out_until"] == now + 3600
    assert [window["window_minutes"] for window in row["details"]["windows"]] == [300, 10080]


def test_only_the_three_allowed_methods_are_ever_written_and_nothing_is_answered(tmp_path, log):
    """The stand-in sends a notification, a request of its own and an answer to another id before AR's answer (and
    one more after it); AR writes exactly its three lines, no "jsonrpc" field, the initialize line with its client
    name and version, and keeps nothing of the initialize answer (the stand-in's codexHome appears nowhere)."""
    from agent_rocko import __version__
    adapter, lines, _ = _codex(tmp_path, "ok", _limits(int(time.time()), used=12))
    usage._read(adapter, CODEX)
    sent = _lines(lines)
    assert [line.get("method") for line in sent] == ["initialize", "initialized", "account/rateLimits/read"]
    assert all(line.get("method") in usage.METHODS for line in sent) and all("jsonrpc" not in line for line in sent)
    assert sent[0]["params"] == {"clientInfo": {"name": "agent_rocko", "title": "Agent Rocko", "version": __version__}}
    assert "params" not in sent[1] and "params" not in sent[2] and "id" not in sent[1]
    assert "stand-in/home" not in json.dumps(log.rows) and "stand-in/home" not in json.dumps(account_facts._limits)
    assert cooling.held_reason(CODEX) is None, "a window not used up marks nothing"
    assert "12% of the 5-hour limit used" in account_facts.note(CODEX)


@pytest.mark.parametrize("mode, reason", [
    ("no_app_server", "no_answer:exit_2"),  # A Codex with no app-server.
    ("error", "refused:-32600"),  # An error answer to AR's own id.
])
def test_each_codex_failure_keeps_today_s_wait_and_logs_why(tmp_path, log, mode, reason):
    cooling.cool(CODEX)  # The refusal's growing wait, as today.
    before = cooling.left(CODEX)
    adapter, _, _ = _codex(tmp_path, mode)
    usage._read(adapter, CODEX)
    assert log.reads() == [("no_facts", reason)]
    assert cooling.held_reason(CODEX) == "rate_limited" and cooling.left(CODEX) <= before
    assert account_facts.note(CODEX) is None


def test_an_answer_of_unknown_shape_logs_its_field_names_never_its_values(tmp_path, log):
    adapter, _, _ = _codex(tmp_path, "unknown")
    usage._read(adapter, CODEX)
    row, = log.rows
    assert (row["outcome"], row["details"]["reason"]) == ("no_facts", "unknown_shape")
    assert row["details"]["fields"] == ["plan", "plan.tier", "weekly"]
    assert "private-tier" not in json.dumps(row) and account_facts.note(CODEX) is None


def test_real_child_nothing_the_cli_answered_goes_into_a_row_as_a_value(tmp_path, log):
    # Fix Y1: before, a text error code was written as `refused:<text>`, and every key of an unknown answer was
    # written, so a key that is itself an address or a token reached the log.
    adapter, _, _ = _codex(tmp_path, "error_text")
    usage._read(adapter, CODEX)
    adapter, _, _ = _codex(tmp_path, "odd_keys")
    usage._read(adapter, CODEX)
    assert log.reads() == [("no_facts", "refused:other"), ("no_facts", "unknown_shape")]
    assert log.rows[1]["details"]["fields"] == ["plan", "plan.tier"] and log.rows[1]["details"]["other_names"] == 4
    assert "someone@example.com" not in json.dumps(log.rows) and "x" * 40 not in json.dumps(log.rows)


def test_names_past_the_first_forty_are_counted_too():
    # Fix Z2: before, field-shaped names past the first 40 were neither listed nor counted.
    names = usage._names({**{f"field_{n:02d}": 1 for n in range(45)}, "someone@example.com": 1})
    assert len(names["fields"]) == 40 and names["other_names"] == 6


@pytest.mark.parametrize("credits, out", [({"hasCredits": True, "unlimited": False, "balance": "12.34"}, False),
                                          ({"hasCredits": False, "unlimited": True, "balance": None}, False),
                                          ({"hasCredits": False, "unlimited": False, "balance": "0"}, True)])
def test_real_child_a_used_up_window_puts_the_login_out_only_when_credits_do_not_cover_it(tmp_path, log, credits, out):
    # Fix Y3: before, any used-up window put the login out until its reset (days, for a weekly one), even on a plan
    # that goes on with credits.
    cooling.cool(CODEX)  # The refusal's growing wait, as today.
    now = int(time.time())
    adapter, _, _ = _codex(tmp_path, "ok", {**_limits(now), "rateLimits": {**_limits(now)["rateLimits"],
                                                                           "credits": credits}})
    usage._read(adapter, CODEX)
    row, = [row for row in log.rows if row["event_type"] == "cli_usage.read"]
    assert cooling.held_reason(CODEX) == ("limit" if out else "rate_limited")
    assert row["details"]["out_until"] == (now + 3600 if out else None)
    assert row["details"].get("credits") is (None if out else True)
    assert "5-hour limit reached" in account_facts.note(CODEX), "the facts are saved and shown either way"
    # Fix Z4: covered, the note says the login goes on and the saved facts don't refuse work.
    assert ("extra usage carries on" in account_facts.note(CODEX)) is not out
    assert any(account_facts.refusing(facts) for facts in account_facts._limits[CODEX].values()) is out
    assert "12.34" not in json.dumps(row) and "balance" not in json.dumps(row) and "12.34" not in json.dumps(
        account_facts._limits)


def test_real_child_a_second_refusal_while_the_first_read_publishes_starts_nothing(tmp_path, monkeypatch, log):
    # Fix Y2: before, the login left _reading as soon as the answer came, so a refusal between the answer and the
    # saved facts started a second read.
    entered, release, real = threading.Event(), threading.Event(), account_facts.note_limit
    def slow(provider, facts):
        entered.set()
        assert release.wait(10)
        real(provider, facts)
    monkeypatch.setattr(account_facts, "note_limit", slow)
    adapter, lines, _ = _codex(tmp_path, "ok", _limits(int(time.time()), used=12))
    usage.after_refusal(adapter)
    assert entered.wait(20), "the first read reached its publishing"
    usage.after_refusal(adapter)
    release.set()
    _settle()
    assert log.reads() == [("skipped", "already_reading"), ("read", None)]
    assert len(_lines(lines)) == 3, "one app-server, three lines"


@pytest.mark.parametrize("broken", ["note_limit", "mark_out", "thread"])
def test_a_failure_while_publishing_or_starting_leaves_one_failed_row_and_the_flag_cleared(tmp_path, monkeypatch, log,
                                                                                        broken):
    # Fix Y2: before, a failure saving the facts or making the mark, or a thread that couldn't start, left no row.
    def fails(*_args, **_kwargs):
        raise RuntimeError("broken")
    adapter, _, _ = _codex(tmp_path, "ok", _limits(int(time.time())))
    if broken == "thread":  # Only the reader's own threads: AR's log starts one of its own to write the row.
        monkeypatch.setattr(usage, "threading", NS(Thread=fails, Event=threading.Event, Lock=threading.Lock))
    else:
        monkeypatch.setattr(account_facts if broken == "note_limit" else cooling, broken, fails)
    usage.after_refusal(adapter)
    _settle()
    assert log.reads() == [("failed", "failed:RuntimeError")] and usage._reading == set()


def test_real_child_a_hung_app_server_is_ended_at_the_time_limit(tmp_path, monkeypatch, log):
    monkeypatch.setattr(usage, "READ_SECONDS", 1.5)
    adapter, _, beat = _codex(tmp_path, "hang")
    began = time.monotonic()
    usage._read(adapter, CODEX)
    assert time.monotonic() - began < 6
    assert log.reads() == [("no_facts", "no_answer:timed_out")]
    assert beat.exists() and not _still_beating(beat), "the hung child was ended, nothing left running"


def test_real_child_a_hung_grok_is_ended_at_the_time_limit(tmp_path, monkeypatch, log):
    monkeypatch.setattr(usage, "READ_SECONDS", 1.5)
    adapter, _, beat = _grok(tmp_path, "hang")
    usage._read(adapter, GROK)
    assert log.reads() == [("no_facts", "timed_out")]
    assert beat.exists() and not _still_beating(beat)


def _iso(moment):
    return datetime.fromtimestamp(moment, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_real_child_grok_s_used_up_period_marks_it_out_until_the_period_ends(tmp_path, log):
    now = int(time.time())
    answer = {"creditUsagePercent": 100.0, "currentPeriod": {"type": "USAGE_PERIOD_TYPE_WEEKLY",
                                                             "start": _iso(now - 2 * 86400), "end": _iso(now + 5 * 86400)}}
    adapter, calls, _ = _grok(tmp_path, "known", answer)
    usage._read(adapter, GROK)
    assert calls.read_text(encoding="utf-8").splitlines() == ["usage --json"]
    assert cooling.held_reason(GROK) == "limit"
    assert abs(time.time() + cooling.left(GROK) - (now + 5 * 86400)) <= 5
    assert "weekly limit reached" in account_facts.note(GROK)
    row, = [row for row in log.rows if row["event_type"] == "cli_usage.read"]
    assert row["details"]["windows"][0]["window_minutes"] == 7 * 1440
    facts, = [row for row in log.rows if row["event_type"] == "account.limit_facts"]
    assert facts["message"] == "The login's limit status changed" and facts["details"]["window_minutes"] == 10080


def test_real_child_a_grok_time_with_no_zone_is_not_taken_as_a_reset(tmp_path, log):
    answer = {"creditUsagePercent": 30, "currentPeriod": {"type": "USAGE_PERIOD_TYPE_WEEKLY",
                                                          "end": "2099-01-01T00:00:00"}}
    adapter, _, _ = _grok(tmp_path, "known", answer)
    usage._read(adapter, GROK)
    assert account_facts.note(GROK) == "30% of the weekly limit used", "no reset read from a time with no zone"
    assert cooling.held_reason(GROK) is None


def test_windows_of_no_known_length_are_kept_by_their_own_names(tmp_path, log):
    result = {"rateLimits": {"primary": {"usedPercent": 37, "windowDurationMins": None, "resetsAt": None},
                             "secondary": {"usedPercent": 64, "windowDurationMins": None, "resetsAt": None}}}
    adapter, _, _ = _codex(tmp_path, "ok", result)
    usage._read(adapter, CODEX)
    note = account_facts.note(CODEX)
    assert "37% of the usage limit used" in note and "64% of the second usage limit used" in note


def test_real_child_the_refused_call_returns_without_waiting_for_the_read(tmp_path, monkeypatch, log):
    from .test_model_call_watch import WatchLimits, _cli_request
    monkeypatch.setattr(usage, "READ_SECONDS", 4.0)
    adapter, _, _ = _codex(tmp_path, "hang")
    monkeypatch.setattr(native, "CLI_LIMITS", WatchLimits(5, 5, 20))
    refusal = ("print(json.dumps({'type':'error','error':'slow down','code':'rate_limit_exceeded','status':429}),"
               "flush=True)\nsys.exit(1)\n")
    monkeypatch.setattr(adapter, "_command", lambda *_: [sys.executable, "-c", "import json,sys\nsys.stdin.read()\n"
                                                         + refusal])
    began = time.monotonic()
    with pytest.raises(ModelProviderError):
        adapter.execute(_cli_request(stream=False))
    assert time.monotonic() - began < 3.5, "the read is off the call's path"
    _settle()
    assert log.reads() == [("no_facts", "no_answer:timed_out")]


@pytest.mark.parametrize("mode, reason", [("exit3", "exit_3"), ("not_json", "not_json"), ("unknown", "unknown_shape")])
def test_each_grok_failure_keeps_today_s_wait_and_logs_why(tmp_path, log, mode, reason):
    adapter, _, _ = _grok(tmp_path, mode)
    usage._read(adapter, GROK)
    assert log.reads() == [("no_facts", reason)]
    assert "private-tier" not in json.dumps(log.rows)
    assert cooling.held_reason(GROK) is None and account_facts.note(GROK) is None


def test_grok_not_here_yet_is_not_asked_again_inside_the_recheck_time(tmp_path, monkeypatch, log):
    adapter, calls, _ = _grok(tmp_path, "not_here")
    usage.after_refusal(adapter)
    _settle()
    usage.after_refusal(adapter)  # A second refusal inside the recheck time.
    _settle()
    assert calls.read_text(encoding="utf-8").splitlines() == ["usage --json"], "asked once"
    assert log.reads() == [("no_facts", "not_here_yet"), ("skipped", "not_here_yet_recently")]
    monkeypatch.setattr(account_facts, "recheck_seconds", lambda: 0)  # The recheck time has passed.
    usage.after_refusal(adapter)
    _settle()
    assert len(calls.read_text(encoding="utf-8").splitlines()) == 2


def test_a_refusal_while_a_read_is_running_starts_no_second_read(tmp_path, monkeypatch, log):
    monkeypatch.setattr(usage, "READ_SECONDS", 1.5)
    adapter, _, _ = _codex(tmp_path, "hang")
    usage.after_refusal(adapter)
    usage.after_refusal(adapter)
    _settle()
    assert log.reads() == [("skipped", "already_reading"), ("no_facts", "no_answer:timed_out")]


def test_a_job_that_ended_rate_limited_asks_once_and_no_other_job_end_does(monkeypatch):
    from agent_rocko import cli_job_runner
    asked = []
    monkeypatch.setattr(usage, "after_refusal", asked.append)
    adapter = NS(route=NS(provider_id=CODEX, model=None), provider_name="codex", note_answering_model=lambda _: None)
    for code in ("provider_rate_limited", "provider_unavailable", "provider_account_unavailable", None):
        cli_job_runner._note_job(adapter, NS(code=code, context={}, limits=()))
    assert asked == [adapter]


# The runner's stdin hold is on the path every CLI call uses.

def _run(tmp_path, program, stdin, **options):
    return native._run_bounded_process([sys.executable, "-c", program], stdin_bytes=stdin, cwd=tmp_path,
                                       environment={"PATH": os.environ.get("PATH", "/usr/bin")},
                                       timeout_seconds=options.pop("timeout", 10), cancellation=options.pop("stop", None),
                                       contain_process_tree=CONTAINED, **options)


def test_real_child_a_call_that_does_not_ask_for_the_hold_has_its_stdin_closed_as_before(tmp_path):
    began = time.monotonic()
    done = _run(tmp_path, "import sys\nprint(len(sys.stdin.buffer.read()), flush=True)\n", b"x" * 1000)
    assert (done.returncode, done.stdout.strip()) == (0, b"1000") and time.monotonic() - began < 8


def test_real_child_a_held_stdin_closes_when_its_event_is_set(tmp_path):
    hold = threading.Event()
    threading.Timer(0.6, hold.set).start()
    began = time.monotonic()
    done = _run(tmp_path, "import sys\nprint(len(sys.stdin.buffer.read()), flush=True)\n", b"line\n", hold_stdin=hold)
    assert (done.returncode, done.stdout.strip()) == (0, b"5")
    assert time.monotonic() - began >= 0.5, "stdin stayed open until the event"


@pytest.mark.parametrize("code", [0, 2])
def test_real_child_a_held_child_that_exits_by_itself_ends_the_run_at_once(tmp_path, code):
    began = time.monotonic()
    done = _run(tmp_path, f"import sys\nsys.exit({code})\n", b"line\n", hold_stdin=threading.Event(), timeout=20)
    assert done.returncode == code and time.monotonic() - began < 8


def test_real_child_a_held_child_whose_answer_never_comes_is_ended_at_the_limit_and_cleaned_up(tmp_path):
    beat = tmp_path / "beat.txt"
    program = (f"import sys, time\nsys.stdin.readline()\nwhile True:\n    open({str(beat)!r}, 'w').write(str(time.time()))"
               "\n    time.sleep(0.05)\n")
    with pytest.raises(ModelProviderError) as stopped:
        _run(tmp_path, program, b"line\n", hold_stdin=threading.Event(), timeout=1.5)
    assert stopped.value.code == "timeout" and not isinstance(stopped.value, ModelProviderCleanupError), (
        "the lifecycle confirmed the child's end (the ownership check held)")
    assert stopped.value.captured_process.returncode is not None
    assert beat.exists() and not _still_beating(beat)
