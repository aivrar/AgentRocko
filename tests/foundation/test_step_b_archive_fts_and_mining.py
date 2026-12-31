"""Step B tests: fast FTS5 + BM25 execution archive search, auto-refresh,
skill-pattern mining, own-archive default access, and cross-role archive permissions."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.execution_archive import ExecutionArchiveIndex, _fts_index_text, _safe_fts_query
from agent_rocko.execution_archive_mining import mine_tool_patterns
from agent_rocko.historical_archive import HistoricalRecallAuthority
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from tests.foundation.test_execution_archive_sources import _output, _run
from tests.foundation.test_mediated_tool_execution import _environment
from .test_orchestrator_fabric import _fabric


def _auth(*capsule_ids: str, caller_id: str = "reader") -> HistoricalRecallAuthority:
    return HistoricalRecallAuthority(caller_id, tuple(capsule_ids), ())


def test_fts5_bm25_search_porter_stemming_and_literal_compat(tmp_path: Path):
    env = _environment(tmp_path)
    _run(env)
    _output(env)
    idx = ExecutionArchiveIndex(env.event_store, env.artifact_store, tmp_path / "history.sqlite3")
    status = idx.status()
    assert status["coverage_complete"] is False
    assert status["body_indexed"] is False  # UI contract preserved

    fresh = idx.ensure_fresh(max_passes=4)
    assert fresh["caught_up"] is True
    assert fresh["fts_backfilled"] >= 1
    assert idx.fts_database_path.exists()

    # Main history.sqlite3 stays metadata-only (zero body text persisted there)
    with sqlite3.connect(idx.database_path) as db:
        dump = "\n".join(db.iterdump())
    assert "secret-archive-sentinel" not in dump

    auth = _auth("capsule-tool-worker", caller_id="capsule/capsule-tool-worker")
    # FTS5 BM25 verified search finds the tool call record
    fts_res = idx.search(authority=auth, query="fixture operation", mode="fts")
    assert fts_res["search_mode"] == "fts5_bm25_verified"
    assert len(fts_res["hits"]) >= 1
    assert all(h["capsule_id"] == "capsule-tool-worker" for h in fts_res["hits"])

    # Ownership boundary: sibling cannot see capsule-tool-worker hits even via FTS
    sibling_auth = _auth("sibling", caller_id="capsule/sibling")
    assert idx.search(authority=sibling_auth, query="fixture operation", mode="fts")["hits"] == []

    # Literal search remains 100% backward compatible
    lit_res = idx.search(authority=auth, filters={"selector": "result", "tool_id": "fixture.operation"}, mode="literal")
    assert len(lit_res["hits"]) == 1


def test_fts5_injection_safety_and_secret_skip(tmp_path: Path):
    env = _environment(tmp_path)
    _run(env)
    idx = ExecutionArchiveIndex(env.event_store, env.artifact_store, tmp_path / "history.sqlite3")
    idx.ensure_fresh(max_passes=4)
    auth = _auth("capsule-tool-worker", caller_id="capsule/capsule-tool-worker")

    # Malicious FTS5 syntax queries must never raise sqlite3.OperationalError
    for bad in ('a OR NEAR(', 'fixture AND NOT (x', 'col:x'):
        res = idx.search(authority=auth, query=bad, mode="fts")
        assert isinstance(res["hits"], list)

    # Punctuation-only query fails cleanly with ValueError
    with pytest.raises(ValueError):
        _safe_fts_query('***""')

    # Secret-bearing body text is stripped before FTS indexing
    secret_text = _fts_index_text(
        {"tool_id": "tool.safe", "selector": "result", "status": "succeeded", "workload_id": "w-1"},
        b"leaked token ghp_1234567890abcdefghijklmnopqrstuvwxyz1234 inside output",
    )
    assert "ghp_1234567890abcdefghijklmnopqrstuvwxyz1234" not in secret_text
    assert "tool.safe" in secret_text


def test_purge_capsules_removes_fts_sidecar_rows(tmp_path: Path):
    env = _environment(tmp_path)
    _run(env)
    idx = ExecutionArchiveIndex(env.event_store, env.artifact_store, tmp_path / "history.sqlite3")
    idx.ensure_fresh(max_passes=4)
    auth = _auth("capsule-tool-worker", caller_id="capsule/capsule-tool-worker")
    assert len(idx.search(authority=auth, query="fixture", mode="fts")["hits"]) >= 1

    removed = idx.purge_capsules(("capsule-tool-worker",))
    assert removed >= 1
    assert idx.search(authority=auth, query="fixture", mode="fts")["hits"] == []
    with sqlite3.connect(idx.fts_database_path) as fts_db:
        rows = fts_db.execute(
            "SELECT record_id FROM execution_archive_fts WHERE capsule_id = ?",
            ("capsule-tool-worker",),
        ).fetchall()
        assert rows == []


def test_ensure_fresh_non_blocking_concurrency(tmp_path: Path):
    env = _environment(tmp_path)
    _run(env)
    idx = ExecutionArchiveIndex(env.event_store, env.artifact_store, tmp_path / "history.sqlite3")
    results: list[dict] = []

    def worker():
        results.append(idx.ensure_fresh(max_passes=2))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(results) == 4
    assert all("passes" in r for r in results)


def test_mine_tool_patterns_extracts_repeated_sequences():
    rows = []
    seq = 1
    for op_idx in range(1, 5):
        op_id = f"op-{op_idx}"
        for tool in ("source.search", "source.read", "pytest.run"):
            rows.append({
                "record_id": f"r-{seq}",
                "capsule_id": "worker-1",
                "stream_id": f"op/{op_id}",
                "sequence": seq,
                "operation_id": op_id,
                "workload_id": f"w-{op_idx}",
                "tool_id": tool,
                "status": "succeeded" if op_idx <= 3 else "failed",
            })
            seq += 1

    patterns = mine_tool_patterns(rows, min_support=3)
    assert len(patterns) >= 1
    seqs = [tuple(p["tool_sequence"]) for p in patterns]
    assert ("source.search", "source.read", "pytest.run") in seqs
    top = next(p for p in patterns if tuple(p["tool_sequence"]) == ("source.search", "source.read", "pytest.run"))
    assert top["support"] == 4
    assert top["success_rate"] == 0.75
    # Deterministic pattern_id across repeated runs
    patterns2 = mine_tool_patterns(rows, min_support=3)
    assert patterns2[0]["pattern_id"] == patterns[0]["pattern_id"]
    assert mine_tool_patterns([], min_support=2) == []


def test_mine_tool_patterns_ignores_prepared_rows_paired_with_terminal_outcomes():
    rows = []
    seq = 1
    for op_idx in range(1, 5):
        op_id = f"op-prep-{op_idx}"
        for tool in ("source.search", "source.read", "pytest.run"):
            rows.append({
                "record_id": f"rp-{seq}",
                "capsule_id": "worker-1",
                "stream_id": f"op/{op_id}",
                "sequence": seq,
                "operation_id": op_id,
                "workload_id": f"w-{op_idx}",
                "tool_id": tool,
                "status": "prepared",
            })
            seq += 1
            rows.append({
                "record_id": f"rt-{seq}",
                "capsule_id": "worker-1",
                "stream_id": f"op/{op_id}",
                "sequence": seq,
                "operation_id": op_id,
                "workload_id": f"w-{op_idx}",
                "tool_id": tool,
                "status": "succeeded" if op_idx <= 3 else "failed",
            })
            seq += 1

    patterns = mine_tool_patterns(rows, min_support=3)
    seqs = [tuple(p["tool_sequence"]) for p in patterns]
    assert ("source.search", "source.read", "pytest.run") in seqs
    assert ("source.search", "source.search") not in seqs
    top = next(p for p in patterns if tuple(p["tool_sequence"]) == ("source.search", "source.read", "pytest.run"))
    assert top["support"] == 4
    assert top["success_rate"] == 0.75


def test_default_own_archive_access_and_cross_role_archive_grants(tmp_path: Path):
    fabric = _fabric(tmp_path)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    fabric.reconcile_capabilities(registry, refresh_source=False)

    ui_ctx = ApplicationServiceContext(
        "req-ui",
        ApplicationPrincipal.internal("first-party-ui:local", ("orchestrators:manage", "history:read")),
    )
    # Creating a worker WITHOUT explicit capability_ids grants own-archive history.read by default
    registry.invoke(
        "orchestrators.manage",
        ui_ctx,
        {
            "action": "create",
            "capsule_id": "worker-alpha",
            "parent_capsule_id": "rocko",
            "capsule_kind": "worker",
            "origin": "delegated",
            "name": "Worker Alpha",
            "objective": "Run tasks.",
            "isolation_level": "logical",
            "project_ids": [],
            "can_create_children": False,
            "max_descendant_depth": 0,
            "command_id": "create-worker-alpha",
        },
    )
    registry.invoke(
        "orchestrators.manage",
        ui_ctx,
        {
            "action": "create",
            "capsule_id": "worker-beta",
            "parent_capsule_id": "rocko",
            "capsule_kind": "worker",
            "origin": "delegated",
            "name": "Worker Beta",
            "objective": "Run peer tasks.",
            "isolation_level": "logical",
            "project_ids": [],
            "can_create_children": False,
            "max_descendant_depth": 0,
            "command_id": "create-worker-beta",
        },
    )
    assert "history.read" in fabric._retained_capsule("worker-alpha").capability_ids
    assert "history.read" in fabric._retained_capsule("worker-beta").capability_ids

    alpha_ctx = ApplicationServiceContext(
        "req-a",
        ApplicationPrincipal.internal("capsule/worker-alpha", ("history:read",)),
    )
    # Alpha can read its own archive (search_execution & mine_skills)
    own_res = registry.invoke(
        "history.read",
        alpha_ctx,
        {"action": "mine_skills", "capsule_id": "worker-alpha", "refresh": False},
    )
    assert own_res.status == 200
    own_mined = own_res.result
    assert own_mined["schema_version"] == 1
    assert "instruction_authority" in own_mined and own_mined["instruction_authority"] is False

    # Alpha CANNOT read worker-beta's archive without a grant
    denied = registry.invoke(
        "history.read",
        alpha_ctx,
        {"action": "mine_skills", "capsule_ids": ["worker-alpha", "worker-beta"], "refresh": False},
    )
    assert denied.status == 403

    # Grant alpha read_content on worker-beta via orchestrators.manage
    grant_res = registry.invoke(
        "orchestrators.manage",
        ui_ctx,
        {
            "action": "grant",
            "grant_id": "grant-alpha-reads-beta",
            "subject_capsule_id": "worker-beta",
            "grantee_kind": "capsule",
            "grantee_id": "worker-alpha",
            "scope_kind": "capsule",
            "scope_id": "worker-beta",
            "permissions": ["read_content"],
            "command_id": "grant-alpha-beta-1",
        },
    )
    assert grant_res.status == 200
    # Now alpha CAN read both own and beta's archives via capsule_ids!
    cross_res = registry.invoke(
        "history.read",
        alpha_ctx,
        {"action": "mine_skills", "capsule_ids": ["worker-alpha", "worker-beta"], "refresh": False},
    )
    assert cross_res.status == 200
    assert cross_res.result["schema_version"] == 1
    cross_search = registry.invoke(
        "history.read",
        alpha_ctx,
        {"action": "search_execution", "capsule_ids": ["worker-alpha", "worker-beta"], "mode": "fts", "refresh": False},
    )
    assert cross_search.status == 200
    assert "hits" in cross_search.result
    assert cross_search.result["coverage"]["body_indexed"] is False
