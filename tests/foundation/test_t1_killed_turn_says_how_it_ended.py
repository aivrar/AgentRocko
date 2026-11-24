"""t1: a chat turn whose CLI is killed from outside says, on its one counted row, how the CLI's process ended.

Through the real path (chat1's: the page's UI session, the real registry, the real fabric and harness runtime, the
app's sinks, the logs composed as harness_bootstrap does) and the real job runner in the real sandbox. The turn's CLI is
a real child process (a stand-in Claude that stays mid-turn); the test kills it with SIGKILL from outside, as the live
session did. Counted = log_failure's own reading of the main store."""
from __future__ import annotations

import os
import signal
import sys
import threading
import time
from pathlib import Path

from agent_rocko.log_failure import FACT_WORDS, failure_line, failure_of
from .test_chat1_one_count_per_turn import _counted, _own_tools, _page, _rows, _shown
from .test_chat_own_tools_5a import claude  # noqa: F401
from .test_job_stop_keeps_work import POSIX, project_area  # noqa: F401
from .test_job_vouched_limit import SANDBOX

MID_TURN_CLAUDE = r'''#!{python} -I
import json, sys, time
sys.stdin.read()
print(json.dumps({{"type": "job", "event": "model"}}), flush=True)
time.sleep(120)  # Mid-answer: killed from outside before it ends.
'''


def _descendants(root_pid):
    """This test process's own descendants (pid -> parent), read from /proc: nothing else may be signalled."""
    parents = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                parents[int(entry.name)] = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
    found, frontier = set(), {root_pid}
    while frontier:
        frontier = {pid for pid, parent in parents.items() if parent in frontier and pid not in found}
        found |= frontier
    return found


def _the_stand_in(pid):
    """True when pid is our own descendant and its command line is the stand-in CLI (fakeclaude)."""
    try:
        line = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return pid > 1 and pid in _descendants(os.getpid()) and any(part.endswith(b"/fakeclaude") for part in line)


def _kill_the_cli_when_it_runs(seen):
    """From outside, as a person or the system would: SIGKILL the turn's CLI (our own descendant named fakeclaude)."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not seen:
        for pid in _descendants(os.getpid()):
            if _the_stand_in(pid):
                time.sleep(0.5)  # Let it print its first event: mid-turn, not before it.
                if _the_stand_in(pid):  # R10: checked again, and signalled at once.
                    os.kill(pid, signal.SIGKILL)
                    seen.append(pid)
                return
        time.sleep(0.1)


@POSIX
@SANDBOX
def test_a_turn_whose_cli_is_killed_says_its_exit_code_and_signal_on_its_counted_row(claude, monkeypatch):
    (claude.root / "prog" / "bin" / "fakeclaude").write_text(MID_TURN_CLAUDE.format(python=sys.executable))
    root, fabric = _own_tools(claude, monkeypatch)
    send = _page(root, monkeypatch, fabric)
    killed = []
    killer = threading.Thread(target=_kill_the_cli_when_it_runs, args=(killed,), daemon=True)
    killer.start()
    send("own-tools-fails")
    killer.join(5)
    assert killed, "the stand-in CLI never ran"
    [(event, kind, code)] = _counted(root)
    assert (event, kind, code) == ("orchestrator.chat.own_tools_turn", "process", "cli_exit_error"), _shown(root)
    [row] = [row for row in _rows(root) if row["event_type"] == "orchestrator.chat.own_tools_turn"]
    details = row["details"]
    assert (details["returncode"], details["signal"], details["signal_from"]) == (137, 9, "sandbox_exit_code")
    line = failure_line(failure_of(row))
    assert f"{FACT_WORDS['returncode']} 137" in line and f"{FACT_WORDS['signal']} 9" in line, line


def test_the_exit_facts_never_move_a_kind_already_read_and_unknown_may_become_process():
    from agent_rocko.chat_native_turn import ROW, _declared_failure

    def kind(row, ended):
        return failure_of({"event_type": ROW, "outcome": ended, "level": "WARNING",
                           "details": {**row, **_declared_failure(row["code"], ended, row)}})["kind"]
    killed = {"returncode": 137, "signal": 9, "signal_from": "sandbox_exit_code"}
    waited = {"provider": "claude", "ok": False, "ended": "cut_short", "code": "job_waiting_input", "stopped_by": None}
    assert kind(waited, "cut_short") == kind({**waited, **killed}, "cut_short") != "process"
    unnamed = {"provider": "claude", "ok": False, "ended": "failed", "code": None, "stopped_by": None}
    assert kind(unnamed, "failed") == "unknown" and kind({**unnamed, **killed}, "failed") == "process"
