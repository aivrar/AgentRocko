"""Real Windows atomic replacement, exclusion and interruption recovery."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("stopped_guardian", ROOT / "packaging/windows/update_stopped_guardian.py")
updater = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(updater)
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows atomic file replacement")


def fixture(tmp_path, monkeypatch):
    root = tmp_path / "portable app"
    state = root / "guardian-state"
    state.mkdir(parents=True)
    (state / "active.guard").write_bytes(b"retained exact active identity")
    installed = root / "AgentRocko.exe"
    installed.write_bytes(b"old guardian fixture")
    candidate = tmp_path / "candidate.exe"
    candidate.write_bytes(b"new qualified guardian fixture")
    proof = tmp_path / "qualification.json"
    proof.write_text(json.dumps({"status": "passed", "guardian": {
        "sha256": updater.digest(candidate), "bytes": candidate.stat().st_size}}))
    monkeypatch.setattr(updater, "guardian_status", lambda _: "build-test")
    monkeypatch.setattr(updater, "guardian_observation", lambda _: {'active_build_id': 'build-test'})
    return (root, candidate, updater.digest(installed), updater.digest(candidate), proof, updater.digest(proof))


def test_atomic_handoff_retains_prior_and_exact_replay_does_not_reapply(tmp_path, monkeypatch):
    args = fixture(tmp_path, monkeypatch)
    active = (args[0] / "guardian-state/active.guard").read_bytes()
    result = updater.update(*args)
    assert result["accepted"] and not result["replayed"]
    journal = Path(result["journal"])
    assert updater.digest(journal.with_name("prior.exe")) == args[2]
    assert updater.digest(args[0] / "AgentRocko.exe") == args[3]
    assert (args[0] / "guardian-state/active.guard").read_bytes() == active
    assert updater.update(*args)["replayed"]
    assert not journal.with_name("candidate.exe").exists()


@pytest.mark.parametrize("changed", ["candidate", "qualification", "installed"])
def test_changed_reviewed_input_is_refused_without_replacing_prior(tmp_path, monkeypatch, changed):
    args = fixture(tmp_path, monkeypatch)
    target = {"candidate": args[1], "qualification": args[4], "installed": args[0] / "AgentRocko.exe"}[changed]
    target.write_bytes(target.read_bytes() + b" changed")
    before = (args[0] / "AgentRocko.exe").read_bytes()
    with pytest.raises(ValueError, match="differs"):
        updater.update(*args)
    assert (args[0] / "AgentRocko.exe").read_bytes() == before


@pytest.mark.parametrize("case_alias", [False, True])
def test_running_guardian_mutex_blocks_update(tmp_path, monkeypatch, case_alias):
    args = fixture(tmp_path, monkeypatch)
    with updater.installation_mutex(args[0]):
        if case_alias:
            args = (args[0].with_name(args[0].name.upper()), *args[1:])
        with pytest.raises(ValueError, match="another guardian"):
            updater.update(*args)
    assert updater.digest(args[0] / "AgentRocko.exe") == args[2]
    assert not (args[0] / "guardian-state/guardian-updates").exists()


def test_maintenance_lock_excludes_powershell_and_releases_on_failure(tmp_path):
    root = tmp_path / "Portable App"
    state = root / "guardian-state"
    state.mkdir(parents=True)
    marker = state / "instance.lock"
    marker.write_bytes(b"retained marker")
    # Use the backup helper's actual Windows sharing mode in a separate process.
    probe = (
        "$ErrorActionPreference='Stop'; try { "
        "$lock=[IO.File]::Open($env:AR_TEST_OWNERSHIP_PATH,'OpenOrCreate','ReadWrite','None'); "
        "$lock.Dispose(); exit 0 } catch { "
        "$code=$_.Exception.GetBaseException().HResult -band 65535; "
        "if ($code -eq 32 -or $code -eq 33) { exit 41 }; exit 42 }"
    )

    def check():
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", probe],
            env={**os.environ, "AR_TEST_OWNERSHIP_PATH": str(marker).swapcase()},
            capture_output=True, text=True, timeout=15, check=False,
        ).returncode

    with pytest.raises(RuntimeError, match="test failure"):
        with updater.installation_mutex(root):
            assert check() == 41
            raise RuntimeError("test failure")
    assert check() == 0
    with updater.installation_mutex(root):
        pass
    assert marker.read_bytes() == b"retained marker"


def test_crash_after_atomic_switch_resumes_exact_handoff(tmp_path, monkeypatch):
    args = fixture(tmp_path, monkeypatch)
    status_calls = 0

    def crash(_):
        nonlocal status_calls
        status_calls += 1
        if status_calls == 2:
            raise KeyboardInterrupt("Process interrupted after atomic switch")
        return "build-test"

    monkeypatch.setattr(updater, "guardian_status", crash)
    with pytest.raises(KeyboardInterrupt):
        updater.update(*args)
    assert updater.digest(args[0] / "AgentRocko.exe") == args[3]
    monkeypatch.setattr(updater, "guardian_status", lambda _: "build-test")
    assert updater.update(*args)["replayed"]


def test_candidate_status_failure_restores_prior_without_losing_backup(tmp_path, monkeypatch):
    args = fixture(tmp_path, monkeypatch)

    def status(executable):
        if updater.digest(executable) == args[3]:
            raise ValueError("Candidate status failed")
        return "build-test"

    monkeypatch.setattr(updater, "guardian_status", status)
    with pytest.raises(ValueError, match="Candidate status failed"):
        updater.update(*args)
    assert updater.digest(args[0] / "AgentRocko.exe") == args[2]
    journals = list((args[0] / "guardian-state/guardian-updates").glob("*/update.json"))
    assert len(journals) == 1
    assert json.loads(journals[0].read_bytes())["phase"] == "rolled_back"
    assert updater.digest(journals[0].with_name("prior.exe")) == args[2]


def settled_update(updates, token, phase, stamp, candidate="d" * 64, extra=None):
    folder = updates / token
    folder.mkdir(parents=True)
    record = folder / "update.json"
    record.write_text(json.dumps({"intent": {"candidate_sha256": candidate}, "phase": phase}))
    (folder / "prior.exe").write_bytes(b"retained prior")
    if extra:
        (folder / extra).write_bytes(b"unknown")
    os.utime(record, ns=(stamp, stamp))
    return folder


def test_completed_update_prunes_only_old_settled_folders(tmp_path, monkeypatch):
    args = fixture(tmp_path, monkeypatch)
    updates = args[0] / "guardian-state/guardian-updates"
    base = 1_600_000_000 * 10**9
    old = [settled_update(updates, f"{n:064x}", "completed" if n % 2 else "rolled_back", base + n * 10**9)
           for n in range(1, 21)]
    unresolved = settled_update(updates, "e" * 64, "prepared", base)
    current = settled_update(updates, "f" * 64, "completed", base, candidate=args[3])
    foreign = settled_update(updates, "c" * 64, "completed", base, extra="notes.txt")
    result = updater.update(*args)
    journal = Path(result["journal"])
    assert journal.exists() and journal.with_name("prior.exe").exists()
    # The newest 16 other settled folders stay, with their prior binaries.
    assert [folder.exists() for folder in old] == [False] * 4 + [True] * 16
    assert all((folder / "prior.exe").exists() for folder in old[4:])
    assert unresolved.exists() and current.exists() and foreign.exists()


def test_prune_without_settled_history_is_a_no_op(tmp_path):
    updates = tmp_path / "guardian-updates"
    assert updater.prune_resolved_updates(updates, "a" * 64, "b" * 64) == []
    settled_update(updates, "a" * 64, "completed", 1)
    settled_update(updates, "b" * 64, "rolled_back", 2)
    assert updater.prune_resolved_updates(updates, "a" * 64, "c" * 64, retain=0) == ["b" * 64]
    assert (updates / ("a" * 64)).exists()
