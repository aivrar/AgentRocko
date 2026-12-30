"""Wave 5 regression tests: read-only observability reads & 503 mapping, staggered copy retirement,
wire_model cooling overlay alignment, and git remote pushurl parity."""
from __future__ import annotations

import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import model_route_cooling
from agent_rocko.mediated_git_publication import (
    MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
    MediatedGitPublicationError,
    MediatedGitPublicationRunner,
    ReviewedGitPublication,
)
from agent_rocko.observability import (
    ObservabilityAuthority,
    _application_error,
)
from agent_rocko.resource_contracts import ResourceVector
from agent_rocko.workspace_copy_retirement import CopyRetirement, start_copy_retirement
from tests.foundation.test_observability import _event as _obs_event


def test_observability_read_paths_do_not_write_pragmas_on_attached_segments(tmp_path):
    store = ObservabilityAuthority(tmp_path / "events.sqlite3", max_events=2, max_segments=4)
    for i in range(5):
        store.append(_obs_event(f"ev-{i}", f"cur-{i}", observed_at_ns=10_000_000_000 + i))

    original_connection = store._connection
    pragmas_executed: list[str] = []

    from contextlib import contextmanager

    @contextmanager
    def traced_connection():
        with original_connection() as db:
            db.set_trace_callback(lambda sql: pragmas_executed.append(sql))
            yield db

    store._connection = traced_connection

    q = store.query(limit=10)
    assert len(q["events"]) == 5
    snap = store.snapshot(since_ns=1)
    assert snap["event_count_total"] == 5
    st = store.storage()
    assert st["segment_count"] == 3

    forbidden = [
        sql for sql in pragmas_executed
        if "journal_mode=PERSIST" in sql or "journal_size_limit=" in sql
    ]
    assert forbidden == [], f"Read-only paths issued write PRAGMAs on segments: {forbidden}"
    # Multi-segment snapshot must not run SELECT COUNT(*) against obs1..obsN
    segment_counts = [
        sql for sql in pragmas_executed
        if "SELECT COUNT(*) FROM obs" in sql
    ]
    assert segment_counts == [], f"Snapshot ran full-table COUNT(*) on attached segment: {segment_counts}"


def test_observability_sqlite_busy_maps_to_503():
    err = sqlite3.OperationalError("database is locked")
    app_err = _application_error(err)
    assert app_err.status == 503
    assert app_err.code == "observability.unavailable"


def test_copy_retirement_holds_until_serving_and_stops_cleanly(monkeypatch):
    called = threading.Event()

    def fake_retire(fabric, **kwargs):
        called.set()
        return {"removed": 0}

    monkeypatch.setattr("agent_rocko.workspace_copy_retirement.retire_idle_copies", fake_retire)
    fabric = SimpleNamespace(workspace_experiments=SimpleNamespace(), resource_broker=SimpleNamespace())

    # 1. Held retirement waits for serving() then runs after post_serve_delay.
    ret = start_copy_retirement(fabric, hold=True, post_serve_delay=0.05)
    assert isinstance(ret, CopyRetirement)
    try:
        time.sleep(0.15)
        assert not called.is_set(), "CopyRetirement ran while still held before serving()"
        ret.serving()
        assert called.wait(timeout=2.0), "CopyRetirement did not run after serving()"
    finally:
        ret.stop()

    # 2. Stopping while held never executes retire_idle_copies.
    called.clear()
    ret2 = start_copy_retirement(fabric, hold=True, post_serve_delay=10.0)
    assert ret2 is not None
    ret2.stop()
    assert not called.is_set()


def test_cooling_overlay_matches_wire_model_and_resolved_model_aliases(monkeypatch):
    # Isolate cooling table in memory for this test
    monkeypatch.setattr(model_route_cooling, "_rows", {})
    monkeypatch.setattr(model_route_cooling, "_refresh", lambda: None)

    now = time.time()
    # Mark stored under wire_model "claude-opus-5-6" while route display model is alias "opus"
    key = model_route_cooling._model_key("anthropic_claude_code", "", "claude-opus-5-6")
    model_route_cooling._rows[key] = {
        "state": "cooling",
        "until": now + 180.0,
        "seen_at": now,
        "reason": "limit",
        "strikes": 1,
    }

    status_rows = [
        {
            "route_ref": "cli:claude-opus",
            "provider_id": "anthropic_claude_code",
            "model": "opus",
            "resolved_model": "claude-opus-latest",
            "wire_model": "claude-opus-5-6",
            "available_capacity": 4,
            "capacity_state": "available",
        },
        {
            "route_ref": "cli:claude-sonnet",
            "provider_id": "anthropic_claude_code",
            "model": "sonnet",
            "resolved_model": "claude-sonnet-5-6",
            "wire_model": "claude-sonnet-5-6",
            "available_capacity": 4,
            "capacity_state": "available",
        },
    ]
    configured = lambda: [
        {"route_ref": "cli:claude-opus", "provider_id": "anthropic_claude_code", "model": "opus"},
        {"route_ref": "cli:claude-sonnet", "provider_id": "anthropic_claude_code", "model": "sonnet"},
    ]

    overlaid = model_route_cooling.overlay(status_rows, configured)
    assert overlaid[0]["available_capacity"] == 0
    assert overlaid[0]["capacity_state"] == "saturated"
    assert overlaid[0]["cooldown_seconds"] > 100.0
    assert overlaid[1]["available_capacity"] == 4
    assert overlaid[1]["capacity_state"] == "available"


def test_mediated_git_publication_state_rejects_mismatched_pushurl(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    remote_ok = "https://example.test/org/repo.git"
    subprocess.run(["git", "remote", "add", "origin", remote_ok], cwd=repo, check=True)

    plan = ReviewedGitPublication(
        schema_version=MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
        publication_id="pub-wave5-test",
        version="1.0.0",
        repository_root=str(repo),
        base_head=head,
        branch="main",
        remote="origin",
        remote_url=remote_ok,
        files=("a.txt",),
        file_sha256={"a.txt": "0" * 64},
        commit_subject="test commit",
        commit_body="",
        required_resources=ResourceVector(
            cpu_millicores=1000,
            ram_bytes=64 * 1024 * 1024,
            process_slots=1,
            io_read_bytes_per_second=0,
            io_write_bytes_per_second=0,
            vram_bytes_by_device={},
        ),
        timeout_seconds=10.0,
    )

    executor = MediatedGitPublicationRunner.__new__(MediatedGitPublicationRunner)

    def fake_text_git(context, receipt, repository, p, step, *args):
        out = subprocess.check_output(["git", *args], cwd=repository, text=True).strip()
        return out, {"step": step, "returncode": 0}

    executor._text_git = fake_text_git

    # 1. Clean single fetch+push URL passes
    branch, cur_head, url = executor._state(None, None, repo, plan, [], "pre")
    assert (branch, cur_head, url) == ("main", head.casefold(), remote_ok)

    # 2. Rogue pushurl must be rejected!
    subprocess.run(
        ["git", "remote", "set-url", "--push", "origin", "https://evil.example/hijack.git"],
        cwd=repo,
        check=True,
    )
    with pytest.raises(MediatedGitPublicationError, match="differs"):
        executor._state(None, None, repo, plan, [], "pre-rogue-push")

    # 3. Matching pushurl + second rogue pushurl must also be rejected!
    subprocess.run(
        ["git", "remote", "set-url", "--push", "origin", remote_ok],
        cwd=repo,
        check=True,
    )
    subprocess.run(
        ["git", "remote", "set-url", "--add", "--push", "origin", "https://evil.example/second.git"],
        cwd=repo,
        check=True,
    )
    with pytest.raises(MediatedGitPublicationError, match="differs"):
        executor._state(None, None, repo, plan, [], "pre-multi-push")

    # 4. Restoring single matching pushurl passes again
    subprocess.run(
        ["git", "remote", "set-url", "--delete", "--push", "origin", "https://evil.example/second.git"],
        cwd=repo,
        check=True,
    )
    branch2, cur_head2, url2 = executor._state(None, None, repo, plan, [], "pre-clean")
    assert (branch2, cur_head2, url2) == ("main", head.casefold(), remote_ok)
