"""Do not confuse an exited parent with a quiescent native launch session."""
import subprocess
import sys
from types import SimpleNamespace

import pytest
from agent_rocko import resource_governed_native_process as native


@pytest.fixture
def fake_clock(monkeypatch):
    now = [0.0]
    waits = []

    def sleep(seconds):
        assert seconds > 0
        waits.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(native, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep))
    return now, waits


def test_reaped_native_group_rechecks_transient_uncertainty(monkeypatch, fake_clock):
    monkeypatch.setattr(native, "os", SimpleNamespace(name="posix"))
    answers = iter((False, False, True))
    monkeypatch.setattr(native, "process_group_execution_absent", lambda pid: next(answers))
    assert native._child_group_stopped(SimpleNamespace(pid=123, poll=lambda: 0))
    assert fake_clock[1] == [.05, .05]


def test_uncertain_native_group_remains_unconfirmed_at_deadline(monkeypatch, fake_clock):
    monkeypatch.setattr(native, "os", SimpleNamespace(name="posix"))
    calls = []
    monkeypatch.setattr(native, "process_group_execution_absent", lambda pid: calls.append(pid) or False)
    assert not native._child_group_stopped(SimpleNamespace(pid=123, poll=lambda: 0))
    assert 2 <= len(calls) <= 42
    assert fake_clock[0][0] == pytest.approx(2)


@pytest.mark.parametrize("running,platform,expected", [(True,"posix",False),(False,"nt",True)])
def test_no_group_scan_for_live_parent_or_windows(monkeypatch, running, platform, expected):
    monkeypatch.setattr(native, "os", SimpleNamespace(name=platform))
    def refuse_scan(pid):
        pytest.fail("Group scan is not valid for this path")
    monkeypatch.setattr(native, "process_group_execution_absent", refuse_scan)
    assert native._child_group_stopped(SimpleNamespace(pid=123, poll=lambda: None if running else 0)) is expected


def test_clean_native_group_needs_no_delay(monkeypatch, fake_clock):
    monkeypatch.setattr(native, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(native, "process_group_execution_absent", lambda pid: True)
    assert native._child_group_stopped(SimpleNamespace(pid=123, poll=lambda: 0))
    assert not fake_clock[1]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux launch-session observation")
def test_reaped_real_linux_child_survives_one_unknown_snapshot(monkeypatch):
    child = subprocess.Popen([sys.executable,"-B","-c","pass"],start_new_session=True)
    child.wait(timeout=10)
    original = native.process_group_execution_absent
    calls = []
    def transient(pid):
        calls.append(pid)
        return False if len(calls)==1 else original(pid)
    monkeypatch.setattr(native,"process_group_execution_absent",transient)
    assert native._child_group_stopped(child)
    assert len(calls)>=2
