"""Stable orphan handles and exact Speech namespace, no real signals."""

from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

from agent_rocko import process_identity as identity
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env


@pytest.mark.parametrize(
    "case",
    [
        "owned",
        "foreign",
        "replaced_before_open",
        "replaced_during_metadata",
        "signal_failed",
    ],
)
def test_orphan_signal_is_tied_to_handle_not_recycled_number(monkeypatch, case):
    events = []
    fake = SimpleNamespace(
        name="posix",
        pidfd_open=lambda pid, flags: 77,
        close=lambda fd: events.append(("close", fd)),
    )
    monkeypatch.setattr(identity, "os", fake)
    observations = iter(
        [
            "other" if case == "replaced_before_open" else "original",
            "other" if case == "replaced_during_metadata" else "original",
        ]
    )
    monkeypatch.setattr(
        identity,
        "observe_process_identity",
        lambda pid, **kw: SimpleNamespace(exact_identity=(pid, next(observations))),
    )

    def send(fd, sig, info, flags):
        assert fd == 77 and sig == 9 and info is None and flags == 0
        events.append(("signal", fd))
        if case == "signal_failed":
            raise ProcessLookupError("original exited")

    monkeypatch.setattr(identity.signal, "pidfd_send_signal", send, raising=False)

    def invoke():
        return identity.signal_observed_process(
            123, "original", 9, is_owned=lambda pid: case != "foreign"
        )

    if case == "signal_failed":
        with pytest.raises(ProcessLookupError):
            invoke()
    else:
        assert invoke() == (case == "owned")
    assert events[-1] == ("close", 77)
    assert (
        ("signal", 77) in events
        if case in {"owned", "signal_failed"}
        else events == [("close", 77)]
    )


def test_legacy_orphan_scan_refuses_other_state_live_parent_and_missing_marker(
    manager_env, tmp_path, monkeypatch
):
    manager, _ = manager_env
    module = sys.modules["worker_manager"]
    proc = tmp_path / "proc"
    proc.mkdir()
    base = tmp_path / "engine"
    run = tmp_path / "state" / "run"
    monkeypatch.setattr(module, "BASE_DIR", base)
    monkeypatch.setattr(module, "RUN_DIR", run)

    def mapped_path(value):
        text = str(value)
        return (
            proc / text.removeprefix("/proc/").removeprefix("/proc")
            if text.startswith("/proc")
            else Path(value)
        )

    monkeypatch.setattr(module, "Path", mapped_path)
    for pid, parent, state, marker in [
        (11, 1, run, True),
        (12, 1, tmp_path / "other", True),
        (13, 123, run, True),
        (14, 1, run, False),
    ]:
        folder = proc / str(pid)
        folder.mkdir()
        (folder / "status").write_bytes(f"Name:\tpython\nPPid:\t{parent}\n".encode())
        raw = f"TTS_SERVER_RUN_DIR={state}\0".encode()
        if marker:
            raw += f"TTS_SERVER_WORKER_SCRIPT={base / 'tts_worker.py'}\0".encode()
        (folder / "environ").write_bytes(raw)
    calls = []

    def signal(pid, token, sig, *, is_owned):
        assert is_owned(pid)
        calls.append(pid)
        (proc / str(pid) / "environ").write_bytes(b"")
        return True

    monkeypatch.setattr(module, "signal_observed_process", signal)
    monkeypatch.setattr(
        module,
        "observe_process_identity",
        lambda pid, **kw: SimpleNamespace(
            exact_identity=(pid, "birth"), process_start_token="birth"
        ),
    )
    monkeypatch.setattr(module, "os", SimpleNamespace(name="posix"))
    manager.kill_orphan_workers()
    assert calls == [11]


def test_managed_parent_watcher_is_not_killed_by_legacy_scan(manager_env, tmp_path, monkeypatch):
    manager, _ = manager_env
    module = sys.modules["worker_manager"]
    metadata = tmp_path / "environ"
    metadata.write_bytes(b"AR_SPEECH_PARENT_IDENTITY={fake}\0")
    monkeypatch.setattr(module, "Path", lambda _: metadata)
    assert not manager._pid_matches_this_app_worker(111)
