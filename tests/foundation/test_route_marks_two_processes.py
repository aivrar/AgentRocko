"""Source332a review F7 and F8: two AR processes share the saved cooling record and the saved account facts (AR's
server and its stdio entry point load both). Each change is now made whole under a file lock, reading the file before
the change and writing it after, so:
- a process that loaded a mark before another process cleared it does not write the mark back when it saves anything
  (before: every save wrote this process's whole memory, so a cleared mark came back);
- a call that worked clears only a mark it compared under the same lock (before: it compared its own stale copy and
  cleared whatever the file held, so another process's newer mark was lost);
- marks made side by side by two processes are all kept;
- two processes' account facts are merged by newest time (before: a save wrote only this process's memory).

Each process here is a real child running AR's own modules on one saved file. No login is read or written; the
logins are names, and the balances are stand-in readings.
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agent_rocko import model_route_cooling as cooling

DRIVER = r'''
import json, sys, time
from agent_rocko import account_facts, model_route_cooling as cooling
cooling.use_path(sys.argv[1])
account_facts.use_path(sys.argv[2])
print("ready", flush=True)
for line in sys.stdin:
    command, *arguments = json.loads(line)
    if command == "mark_out":
        cooling.mark_out(arguments[0])
    elif command == "clear":
        cooling.clear(arguments[0])
    elif command == "worked":
        cooling.note_call(arguments[0], None, started_at=arguments[1])
    elif command == "many":
        for index in range(arguments[1]):
            cooling.cool(f"{arguments[0]}.{index}", seconds=600)
    elif command == "balance":
        account_facts.note_balance(arguments[0], {"observed_at_ns": time.time_ns(), "is_available": True,
                                                  "balance_infos": [{"currency": "USD", "total_balance": arguments[1]}]})
    elif command == "limit":
        account_facts.note_limit(arguments[0], {"status": "allowed", "rate_limit_type": "five_hour",
                                                "utilization": arguments[1], "resets_at": int(time.time()) + 3600})
    print(json.dumps({"rows": sorted(cooling._rows)}), flush=True)
'''


class _Process:
    def __init__(self, folder):
        source = str(Path(cooling.__file__).resolve().parents[1])
        self.child = subprocess.Popen(
            [sys.executable, "-c", DRIVER, str(folder / "route-state.json"), str(folder / "account-facts.json")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONPATH": source})
        assert self.child.stdout.readline().strip() == "ready"

    def __call__(self, *command):
        self.child.stdin.write(json.dumps(command) + "\n")
        self.child.stdin.flush()
        return json.loads(self.child.stdout.readline())

    def close(self):
        self.child.stdin.close()
        self.child.wait(timeout=30)


@pytest.fixture
def two(tmp_path):
    started = []

    def start():
        process = _Process(tmp_path)
        started.append(process)
        return process
    yield start, tmp_path
    for process in started:
        process.close()


def _saved(folder):
    return json.loads((folder / "route-state.json").read_text(encoding="utf-8"))


def test_real_processes_a_cleared_mark_is_not_brought_back_by_a_process_that_loaded_it(two):
    start, folder = two
    first = start()
    first("mark_out", "login.a")
    second = start()  # Loads login.a's mark.
    first("worked", "login.a", time.time() + 1)  # A call that worked clears it.
    second("mark_out", "login.b")  # Before: this save wrote login.a back.
    assert sorted(_saved(folder)) == ["login.b"]


def test_real_processes_a_stale_clear_does_not_erase_a_newer_mark(two):
    start, folder = two
    first = start()
    first("mark_out", "login.a")
    second = start()  # Its copy of login.a is the first mark.
    began = time.time()  # A call on login.a begins in the second process, after the first mark.
    time.sleep(0.05)
    first("clear", "login.a")  # A person fixed it ...
    first("mark_out", "login.a")  # ... and it ran out again: a mark newer than the call.
    second("worked", "login.a", began)  # Before: cleared the newer mark from the file.
    assert "login.a" in _saved(folder)


def test_real_processes_marks_made_side_by_side_are_all_kept(two):
    start, folder = two
    first, second = start(), start()
    for process, name in ((first, "one"), (second, "two")):
        process.child.stdin.write(json.dumps(["many", name, 40]) + "\n")
        process.child.stdin.flush()
    first.child.stdout.readline()
    second.child.stdout.readline()
    assert len(_saved(folder)) == 80


def test_real_processes_account_facts_from_both_are_kept(two):
    start, folder = two
    first = start()
    second = start()
    first("balance", "deepseek", "12.50")
    second("limit", "anthropic.claude-sdk", 0.4)  # Before: this save wrote only the second process's memory.
    saved = json.loads((folder / "account-facts.json").read_text(encoding="utf-8"))
    assert saved["balances"]["deepseek"]["balances"] == [{"currency": "USD", "total": "12.50"}]
    assert saved["limits"]["anthropic.claude-sdk"]["five_hour"]["utilization"] == 0.4
    first("balance", "deepseek", "11.00")
    second("limit", "anthropic.claude-sdk", 0.5)
    saved = json.loads((folder / "account-facts.json").read_text(encoding="utf-8"))
    assert saved["balances"]["deepseek"]["balances"][0]["total"] == "11.00", "the newest reading wins"


def test_a_look_sees_a_mark_another_process_saved(tmp_path, monkeypatch):
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {})
    path = tmp_path / "route-state.json"
    cooling.use_path(path)
    other = _Process(tmp_path)
    try:
        other("mark_out", "login.a")
    finally:
        other.close()
    assert cooling.left("login.a") > 3000, "read again because the file changed"


def test_real_processes_a_mark_saved_between_the_check_and_the_clear_is_kept(tmp_path, monkeypatch):
    # Review F8: the clear compares the mark it clears under the same lock. Here another process saves a newer mark
    # after this one's look and before its clear (the look is held still, so the other mark is unseen by it).
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {})
    cooling.use_path(tmp_path / "route-state.json")
    cooling.mark_out("login.a")
    began = time.time()  # A call on login.a begins after this process's own mark.
    time.sleep(0.05)
    monkeypatch.setattr(cooling, "_refresh", lambda: None, raising=False)  # (The reviewed code never rereads.)
    other = _Process(tmp_path)
    try:
        other("clear", "login.a")
        other("mark_out", "login.a")  # Newer than the call.
    finally:
        other.close()
    cooling.note_call("login.a", None, started_at=began)  # This process's look still holds its own older mark.
    assert "login.a" in _saved(tmp_path), "the newer mark was compared under the lock and kept"


# Second review S1 and S2 ------------------------------------------------------------------------------------------

HOLDER = r'''
import fcntl, os, sys
descriptor = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(descriptor, fcntl.LOCK_EX)
print("holding", flush=True)
sys.stdin.readline()
'''


LOCK = 2.0  # model_route_cooling.LOCK_SECONDS and account_facts.LOCK_SECONDS (checked below).


class _Holder:
    """A real child process that takes a saved file's lock and keeps it, as a hung AR process would."""

    def __init__(self, lock_path):
        self.child = subprocess.Popen([sys.executable, "-c", HOLDER, str(lock_path)], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, text=True)
        assert self.child.stdout.readline().strip() == "holding"

    def release(self):
        if not self.child.stdin.closed:
            self.child.stdin.close()
        self.child.wait(timeout=30)

    def let_go_after(self, seconds):
        """A backstop, so code that waits for ever (before S1) fails the time check instead of hanging the run."""
        timer = threading.Timer(seconds, self.release)
        timer.start()
        return timer


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, **fields):
        self.rows.append(fields)

    def not_saved(self, kind):
        return [row["outcome"] for row in self.rows if row["event_type"] == kind]


def _row(seconds=600):
    now = time.time()
    return {"state": "cooling", "reason": "rate_limited", "until": now + seconds, "seen_at": now}


@pytest.fixture
def fresh(monkeypatch):
    from agent_rocko import model_call_watch
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {}, raising=False)
    monkeypatch.setattr(cooling, "_unsaved", [], raising=False)
    log = _Log()
    monkeypatch.setattr(model_call_watch, "_log", log)
    return log


def test_real_processes_a_hung_lock_holder_never_stalls_a_mark_and_the_mark_is_saved_later(tmp_path, fresh):
    # S1: before, the lock waited for as long as the holder held it, under the module's lock, so every route pick
    # and call stalled behind a hung process.
    cooling.use_path(tmp_path / "route-state.json")
    holder = _Holder(tmp_path / "route-state.json.lock")
    backstop = holder.let_go_after(LOCK + 4)
    try:
        began = time.monotonic()
        cooling.mark_out("login.a")
        assert time.monotonic() - began < LOCK + 1.0
        assert cooling.left("login.a") > 0, "the mark holds in memory"
        assert not (tmp_path / "route-state.json").exists()
        assert fresh.not_saved("model_route.not_saved") == ["lock_timeout"]
        # S2: another process saved before it hung; a look reads that and keeps the mark not saved yet.
        (tmp_path / "route-state.json").write_text(json.dumps({"login.c": _row()}), encoding="utf-8")
        assert cooling.left("login.c") > 0 and cooling.left("login.a") > 0
    finally:
        backstop.cancel()
        holder.release()
    cooling.cool("login.b", seconds=600)  # The next change that gets the lock saves what was waiting.
    assert {"login.a", "login.b", "login.c"} <= set(_saved(tmp_path))
    assert fresh.not_saved("model_route.not_saved") == ["lock_timeout"]


def test_a_mark_whose_save_failed_is_kept_and_saved_by_the_next_write(tmp_path, fresh):
    # S2: before, a failed write was silent and the next change read the file over memory, so the mark was lost.
    blocked = tmp_path / "state"
    blocked.write_text("a file where the folder should be", encoding="utf-8")  # Every write here fails.
    cooling.use_path(blocked / "route-state.json")
    cooling.mark_out("login.a")
    cooling.cool("login.b", seconds=600)
    assert cooling.left("login.a") > 0 and cooling.left("login.b") > 0, "a later change kept the unsaved mark"
    assert fresh.not_saved("model_route.not_saved") == ["write_failed", "write_failed"]
    blocked.unlink()
    blocked.mkdir()
    (blocked / "route-state.json").write_text(json.dumps({"login.c": _row()}), encoding="utf-8")  # Another process.
    cooling.cool("login.d", seconds=600)
    assert {"login.a", "login.b", "login.c", "login.d"} <= set(_saved(blocked))


def test_real_processes_account_facts_never_wait_on_a_hung_lock_and_are_saved_later(tmp_path, monkeypatch, fresh):
    from agent_rocko import account_facts
    for name in ("_balances", "_limits", "_tried"):
        monkeypatch.setattr(account_facts, name, {})
    monkeypatch.setattr(account_facts, "_unsaved", ({}, {}), raising=False)
    account_facts.use_path(tmp_path / "account-facts.json")

    def reading(total):
        return {"observed_at_ns": time.time_ns(), "is_available": True,
                "balance_infos": [{"currency": "USD", "total_balance": total}]}
    holder = _Holder(tmp_path / "account-facts.json.lock")
    backstop = holder.let_go_after(LOCK + 4)
    try:
        began = time.monotonic()
        account_facts.note_balance("deepseek", reading("1.00"))
        assert time.monotonic() - began < LOCK + 1.0
        assert account_facts.balance("deepseek")["balances"][0]["total"] == "1.00"
        assert not (tmp_path / "account-facts.json").exists()
        assert fresh.not_saved("account.not_saved") == ["lock_timeout"]
    finally:
        backstop.cancel()
        holder.release()
    account_facts.note_balance("other", reading("2.00"))
    saved = json.loads((tmp_path / "account-facts.json").read_text(encoding="utf-8"))
    assert {"deepseek", "other"} <= set(saved["balances"])


def test_the_lock_wait_is_the_one_both_records_use():
    from agent_rocko import account_facts
    assert cooling.LOCK_SECONDS == account_facts.LOCK_SECONDS == LOCK
