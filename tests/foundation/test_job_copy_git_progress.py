"""Source306 (item 5 part 3, auditor letter 110500): each git step of the own-tools job copy runs as a real child
process watched live, with the CPU time and I/O of its process tree and its output. A git that does nothing stops at
the quiet limit, not at its 600-second timeout. A busy one, and real git, finish."""
import os
import sys
import time
from pathlib import Path

import pytest

from agent_rocko import cli_job_runner as runner

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")


def _fake_git(tmp_path, monkeypatch, body):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "git"
    fake.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def _quick(monkeypatch):
    monkeypatch.setattr(runner, "_GIT_QUIET_SECONDS", 3.0)
    monkeypatch.setattr(runner, "_GIT_SAMPLE_SECONDS", 0.5)


def test_a_git_step_where_nothing_moves_stops_at_the_quiet_limit(tmp_path, monkeypatch):
    _quick(monkeypatch)
    _fake_git(tmp_path, monkeypatch, "sleep 30 &\nwait\n")  # A child that waits: no CPU, no I/O, no output.
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="git clone made no progress for 3 seconds"):
        runner._git(tmp_path, "clone", "-q", "x", "y", timeout=30)
    assert time.monotonic() - started < 12
    # The whole tree was stopped: no sleep 30 is left behind in this test's session.
    assert not [p for p in Path("/proc").iterdir() if p.name.isdigit() and _cmdline(p) == "sleep\x0030\x00"]


def _cmdline(proc):
    try:
        return (proc / "cmdline").read_text()
    except OSError:
        return ""


def test_a_busy_silent_git_step_and_real_git_finish(tmp_path, monkeypatch):
    _quick(monkeypatch)
    real = tmp_path / "real"
    real.mkdir()
    runner._git(real, "init", "-q")  # Real git, before the fake is on PATH.
    assert (real / ".git").is_dir()
    # A grandchild busy for about 6 seconds with no output: its CPU is the progress.
    _fake_git(tmp_path, monkeypatch, "sh -c 'end=$(($(date +%s)+6)); while [ $(date +%s) -lt $end ]; do :; done'\n"
                                     "echo done\n")
    assert runner._git(tmp_path, "commit", timeout=30) == b"done\n"
