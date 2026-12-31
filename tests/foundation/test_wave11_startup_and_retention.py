"""Wave 11 operation-directory recovery and read-only branch evidence coverage."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest

from agent_rocko import product_operation_contracts as contracts
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    HarnessEventStoreIntegrityError,
    operation_stream_id,
)
from agent_rocko.harness_retention_preview import retention_preview
from agent_rocko.product_operation_identity import (
    ProductOperationIdentityConflict,
    ProductOperationIdentityRegistry,
)


SESSION = SessionIdentity(1, "agent_rocko", "test", "instance", "wave11")


@pytest.fixture
def stores(tmp_path):
    with closing(HarnessEventStore(tmp_path / "events.sqlite3")) as store:
        yield store, ImmutableHarnessArtifactStore(tmp_path / "artifacts")


def _append(store, op, branch=None, *, event="operation_graph.created", command=None):
    sid = operation_stream_id(SESSION, op)
    if branch:
        store.bind_stream_branch(sid, branch)
    store.append_command(
        command_id=command or "create-" + op, command={"op": op},
        stream_id=sid, stream_kind="operation", session=SESSION, operation_id=op,
        correlation_id="wave11", events=(HarnessEventSpec(event, {"op": op}),),
    )


def _restore(stores, registry=None):
    directory = contracts.ProductOperationProjectionDirectory(identity_registry=registry)
    restored = contracts.restore_durable_graph_projection_sources(directory, *stores)
    assert directory.operation_ids() == tuple(sorted(restored))
    return restored


def _path(store):
    return contracts._operation_graph_directory_cache_path(store)


def _read(store):
    return json.loads(_path(store).read_bytes())


def _write_fixture(store, payload):
    payload.pop("checksum", None)
    payload["checksum"] = hashlib.sha256(contracts._cache_json(payload)).hexdigest()
    _path(store).write_bytes(contracts._cache_json(payload))


@pytest.mark.parametrize("component", range(4), ids=["store", "inode", "schema", "history"])
def test_each_guarded_component_invalidates_even_with_identical_creation_rows(stores, component):
    store, _ = stores
    _append(store, "a")
    assert _restore(stores) == ("a",)
    token = list(store.context_history_revision())
    before = _read(store)["core_sig"]
    assert before[:4] == token
    token[component] = "new-store" if component == 0 else token[component] + 1
    with patch.object(store, "context_history_revision", return_value=tuple(token)), patch.object(
        store, "_enumerate_streams_here", wraps=store._enumerate_streams_here
    ) as scan:
        assert _restore(stores) == ("a",)
        scan.assert_called_once()
    assert _read(store)["core_sig"] == [*token, *before[4:]]


def test_real_history_trigger_and_schema_change_invalidate_but_index_ddl_does_not(stores):
    store, _ = stores
    _append(store, "a")
    _restore(stores)
    initial = _read(store)["core_sig"]
    with closing(store._connect()) as db:
        db.execute("CREATE INDEX unrelated ON harness_events(occurred_at_ns)")
        with patch.object(store, "_enumerate_streams_here", side_effect=AssertionError):
            assert _restore(stores) == ("a",)
        db.execute("UPDATE harness_events SET occurred_at_ns=occurred_at_ns+1")
        _restore(stores)
        modified = _read(store)["core_sig"]
        assert modified[3] == initial[3] + 1 and modified[4:] == initial[4:]
        db.execute("CREATE TABLE other_history(value TEXT)")
        _restore(stores)
        assert _read(store)["core_sig"][2] != initial[2]
        db.execute("UPDATE harness_streams SET operation_id='wrong'")
        with pytest.raises(HarnessEventStoreIntegrityError):
            _restore(stores)


def test_replaced_database_with_identical_bytes_invalidates_inode(stores):
    store, artifacts = stores
    _append(store, "a")
    _restore(stores)
    old = _read(store)["core_sig"]
    store.close()
    path = store.database_path
    replacement = path.with_suffix(".replacement")
    replacement.write_bytes(path.read_bytes())
    os.replace(replacement, path)
    with closing(HarnessEventStore(path)) as reopened, patch.object(
        reopened, "_enumerate_streams_here", wraps=reopened._enumerate_streams_here
    ) as scan:
        assert _restore((reopened, artifacts)) == ("a",)
        scan.assert_called_once()
        new = _read(reopened)["core_sig"]
        assert new[1] != old[1] and new[:1] + new[2:] == old[:1] + old[2:]


@pytest.mark.parametrize("damage", ["missing", "json", "v2", "stream", "session", "truncated", "oversize"])
def test_missing_or_invalid_cache_rediscovers_every_store_and_heals(stores, damage):
    store, _ = stores
    _append(store, "a")
    _append(store, "b", "branch")
    expected = _restore(stores)
    path = _path(store)
    data = _read(store)
    if damage == "missing":
        path.unlink()
    elif damage == "json":
        path.write_bytes(b"{broken")
    elif damage == "oversize":
        with path.open("wb") as handle:
            handle.truncate(contracts._MAX_OPERATION_GRAPH_DIR_CACHE_BYTES + 1)
    elif damage == "truncated":
        data["entries"].clear()
        path.write_bytes(contracts._cache_json(data))
    else:
        if damage == "v2":
            data["schema_version"] = 2
            data["core_sig"] = [data["core_sig"][0], *data["core_sig"][4:]]
        elif damage == "session":
            data["sessions"][0]["session_id"] = "wrong"
        else:
            next(iter(data["branches"].values()))["entries"][0][0] = "operation/incorrect"
        _write_fixture(store, data)  # Exercise structural and canonical validation independently.
    with patch.object(contracts, "_scan_single_store_operation_graphs",
                      wraps=contracts._scan_single_store_operation_graphs) as scan:
        assert _restore(stores) == expected
        assert scan.call_count == 2
        scan.reset_mock()
        assert _restore(stores) == expected
        scan.assert_not_called()
    assert _read(store)["schema_version"] == 3


def test_warm_restart_has_no_descriptor_reads_branch_opens_or_registry_writes(stores, tmp_path):
    store, artifacts = stores
    registry = ProductOperationIdentityRegistry(tmp_path / "identities.sqlite3")
    for op, branch in (("a", None), ("b", "one"), ("c", "two")):
        _append(store, op, branch)
    expected = _restore(stores, registry)
    data = _read(store)
    assert len(data["sessions"]) == 1
    assert len(data["entries"]) + sum(len(v["entries"]) for v in data["branches"].values()) == 3
    before = registry.enumerate()
    store.close()
    statements = []
    with (
        closing(HarnessEventStore(store.database_path)) as fresh,
        registry.connection_session(),
        registry._connection() as connection,
    ):
        connection.set_trace_callback(statements.append)
        directory = contracts.ProductOperationProjectionDirectory(identity_registry=registry)
        with patch.object(fresh, "_open_branch", side_effect=AssertionError), patch.object(
            HarnessEventStore, "_enumerate_streams_here", side_effect=AssertionError
        ), patch.object(contracts, "_write_operation_graph_directory_cache", side_effect=AssertionError):
            assert contracts.restore_durable_graph_projection_sources(directory, fresh, artifacts) == expected
        assert len({id(source.authority.session) for source in directory._sources.values()}) == 1
    assert statements and all(sql.startswith("SELECT") for sql in statements)
    assert registry.enumerate() == before
    conflict = ProductOperationIdentityRegistry(tmp_path / "conflict.sqlite3")
    conflict.claim("a", source_authority="other", source_locator="other")
    with pytest.raises(ProductOperationIdentityConflict):
        _restore(stores, conflict)


def test_guard_unavailable_uses_authoritative_cross_store_enumeration(stores):
    store, _ = stores
    _append(store, "a", "branch")
    _restore(stores)
    previous = _path(store).read_bytes()
    _append(store, "new")
    with patch.object(store, "context_history_revision", return_value=None), patch.object(
        store, "enumerate_streams", wraps=store.enumerate_streams
    ) as scan:
        assert set(_restore(stores)) == {"a", "new"}
        scan.assert_called_once()
    assert _path(store).read_bytes() == previous


def test_narrow_creation_index_and_one_pinned_core_connection(stores):
    store, _ = stores
    _append(store, "a")
    statements = []
    connect = store._new_connection

    def trace():
        conn = connect()
        conn.set_trace_callback(statements.append)
        return conn

    with patch.object(store, "_new_connection", side_effect=trace) as opened:
        assert contracts._operation_graph_directory_state(store)["core_sig"][4:] == [1, 1]
        opened.assert_called_once()
    aggregate = next(sql for sql in statements if "max(rowid)" in sql)
    with closing(connect()) as db:
        plan = " ".join(row[3] for row in db.execute("EXPLAIN QUERY PLAN " + aggregate))
    assert "USING COVERING INDEX harness_events_operation_graph_created" in plan


def test_incremental_appends_and_repeated_creations_do_not_rescan(stores):
    store, _ = stores
    _append(store, "first")
    _append(store, "other", "branch")
    _restore(stores)
    _append(store, "second")
    _append(store, "first", command="again")
    _append(store, "third", "branch")
    with patch.object(contracts, "_scan_single_store_operation_graphs", side_effect=AssertionError):
        restored = _restore(stores)
    assert restored == tuple(row.operation_id for row in store.enumerate_streams(
        stream_kind="operation", required_event_type="operation_graph.created"))
    _append(store, "fourth")
    with patch.object(store, "_operation_graph_appends", return_value=None), patch.object(
        store, "_enumerate_streams_here", wraps=store._enumerate_streams_here
    ) as scan:
        assert set(_restore(stores)) == set(restored) | {"fourth"}
        scan.assert_called_once()


def test_changed_branch_with_unchanged_membership_only_reads_its_proof(stores):
    store, _ = stores
    _append(store, "a", "one")
    _append(store, "b", "two")
    expected = _restore(stores)
    _append(store, "a", "one", event="operation.started", command="progress")
    with patch.object(store, "_open_branch", wraps=store._open_branch) as opened, patch.object(
        contracts, "_scan_single_store_operation_graphs", side_effect=AssertionError
    ):
        assert _restore(stores) == expected
        opened.assert_called_once_with("one")
    with closing(store._open_branch("one")._connect()) as db:
        db.execute("UPDATE harness_events SET occurred_at_ns=occurred_at_ns+1")
    with patch.object(contracts, "_scan_single_store_operation_graphs",
                      wraps=contracts._scan_single_store_operation_graphs) as scan:
        assert _restore(stores) == expected
        scan.assert_called_once_with(store._open_branch("one"), local_only=True)


def test_preexisting_branch_needs_one_guarded_connection_to_initialize(stores):
    store, _ = stores
    _append(store, "a", "branch")
    store.close()
    opened = []
    connect = HarnessEventStore._new_connection

    def record(this, **kwargs):
        if this._is_branch:
            opened.append(this.database_path)
        return connect(this, **kwargs)

    with patch.object(HarnessEventStore, "_new_connection", record):
        branch = store._open_branch("branch")
        assert opened == [branch.database_path]
    with closing(branch._connect()) as db:
        db.execute("UPDATE harness_branch_identity SET branch_id='someone-else'")
    store.close()
    with pytest.raises(HarnessEventStoreIntegrityError, match="another branch"):
        _restore(stores)


def test_only_committed_tombstones_hide_branches_and_legacy_manifests_still_count(stores):
    store, _ = stores
    _append(store, "a", "branch")
    with closing(store._connect()) as db:
        db.execute("INSERT INTO harness_branch_purges(branch_id, streams_json, updated_at_ns, status) "
                   "VALUES ('branch', '[]', 1, 'authorized')")
        assert _restore(stores) == ("a",)
        db.execute("UPDATE harness_branch_purges SET status='purging'")
        assert _restore(stores) == ()
    with closing(sqlite3.connect(":memory:")) as old:
        old.execute("CREATE TABLE harness_branch_purges(branch_id TEXT)")
        old.execute("INSERT INTO harness_branch_purges VALUES ('old')")
        assert store._purged_branch_ids_on(old) == {"old"}


def test_routed_unmapped_legacy_file_does_not_force_other_branches_open(stores):
    store, _ = stores
    _append(store, "mapped", "healthy")
    _restore(stores)
    _append(store, "legacy", "legacy")
    path = store.branch_database_path("legacy")
    store.close()
    os.replace(path, path.parent.parent / "legacy.sqlite3")
    with closing(store._connect()) as db:
        db.execute("DELETE FROM harness_branch_files WHERE branch_id='legacy'")
    with closing(HarnessEventStore(store.database_path)) as fresh, patch.object(
        fresh, "_open_branch", wraps=fresh._open_branch
    ) as opened:
        assert set(_restore((fresh, stores[1]))) == {"legacy", "mapped"}
        opened.assert_called_once_with("legacy")
        assert fresh._mapped_branch_file("legacy") == "legacy.sqlite3"


def test_busy_retry_is_bounded_and_unexpected_failures_never_publish(stores):
    store, _ = stores
    _append(store, "a", "branch")
    busy = sqlite3.OperationalError("busy")
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
    with patch.object(store, "_open_branch", side_effect=[busy, busy]) as opened:
        with pytest.raises(sqlite3.OperationalError):
            _restore(stores)
        assert opened.call_count == 2
    with patch.object(store, "_open_branch", side_effect=RuntimeError("unexpected")):
        with pytest.raises(RuntimeError, match="unexpected"):
            _restore(stores)
    assert not _path(store).exists()
    branch = store._open_branch("branch")
    with patch.object(store, "_open_branch", side_effect=[busy, branch]):
        assert _restore(stores) == ("a",)
    assert _path(store).exists()


def test_corrupt_branch_isolated_without_publishing_partial_cache(stores):
    store, _ = stores
    _append(store, "a")
    _append(store, "b", "bad")
    corrupt = sqlite3.DatabaseError("malformed")
    corrupt.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
    with patch.object(store, "_open_branch", side_effect=corrupt):
        assert _restore(stores) == ("a",)
    assert not _path(store).exists()
    assert set(_restore(stores)) == {"a", "b"}


def test_concurrent_tombstone_during_discovery_prevents_stale_publication(stores):
    store, _ = stores
    _append(store, "a")
    _append(store, "b", "branch")
    discover = contracts._discover_branch

    def tombstone_after_scan(*args):
        result = discover(*args)
        with closing(store._connect()) as db:
            db.execute("INSERT INTO harness_branch_purges(branch_id, streams_json, updated_at_ns, status) "
                       "VALUES ('branch', '[]', 1, 'purging')")
            db.execute("UPDATE harness_branch_meta SET generation=generation+1")
        return result

    with patch.object(contracts, "_discover_branch", side_effect=tombstone_after_scan):
        assert _restore(stores) == ("a",)
    assert not _path(store).exists()


def test_size_refusal_and_interrupted_replacement_preserve_old_cache(stores, monkeypatch, caplog):
    store, _ = stores
    _append(store, "a")
    _restore(stores)
    path = _path(store)
    before = path.read_bytes()
    _append(store, "b")
    with monkeypatch.context() as bounded:
        bounded.setattr(contracts, "_MAX_OPERATION_GRAPH_DIR_CACHE_BYTES", len(before))
        assert set(_restore(stores)) == {"a", "b"}
    assert "exceeds size limit" in caplog.text and "bytes" in caplog.text
    assert path.read_bytes() == before
    with patch.object(contracts.os, "replace", side_effect=OSError("interrupted")):
        assert set(_restore(stores)) == {"a", "b"}
    assert path.read_bytes() == before
    assert not list(path.parent.glob(".*.tmp"))
    assert set(_restore(stores)) == {"a", "b"}
    assert len(_read(store)["entries"]) == 2


def test_change_during_fsync_does_not_publish_an_older_inventory(stores):
    store, _ = stores
    _append(store, "a")
    _restore(stores)
    original = _path(store).read_bytes()
    _append(store, "b")
    sync = os.fsync

    def append_after_sync(fd):
        sync(fd)
        _append(store, "late")

    with patch.object(contracts.os, "fsync", side_effect=append_after_sync):
        assert set(_restore(stores)) == {"a", "b"}
    assert _path(store).read_bytes() == original
    assert set(_restore(stores)) == {"a", "b", "late"}


def test_missing_branch_guard_forces_local_scan_and_disables_publication(stores):
    store, _ = stores
    _append(store, "a", "branch")
    branch = store._open_branch("branch")
    with patch.object(branch, "context_history_revision", return_value=None), patch.object(
        branch, "_enumerate_streams_here", wraps=branch._enumerate_streams_here
    ) as scan:
        assert _restore(stores) == ("a",)
        scan.assert_called_once()
    assert not _path(store).exists()
    with patch.object(store, "read_only", True, create=True):
        assert _restore(stores) == ("a",)
    assert not _path(store).exists()


def _blob(root: Path, content: bytes) -> str:
    digest = hashlib.sha256(content).hexdigest()
    folder = root / "blobs" / "sha256" / digest[:2]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / digest).write_bytes(content)
    return digest


def test_retention_reads_real_v2_database_and_live_wal_without_touching_evidence(tmp_path):
    harness = tmp_path / "harness"
    root = harness / "artifacts"
    child = _blob(root, b"nested")
    in_db = _blob(root, f"child {child}".encode())
    in_wal = _blob(root, b"only in an active WAL")
    legacy = _blob(root, b"legacy")
    private = _blob(root, b"excluded")
    with closing(HarnessEventStore(harness / "events.sqlite3")) as store:
        _append(store, "a", "branch")
        path = store.branch_database_path("branch")
        assert path.parent == harness / "branches" / "v2"
        (path.parent.parent / "legacy.sqlite3").write_bytes(legacy.encode())
        for folder in ("native-cli/home", "unrelated/deeper", "branches/unrelated", "branches/v2/nested"):
            other = harness / folder
            other.mkdir(parents=True)
            (other / "secret.sqlite3").write_bytes(private.encode())
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("CREATE TABLE retained(ref TEXT)")
            db.execute("INSERT INTO retained VALUES (?)", ("ref " + in_db + " !",))
            db.execute("PRAGMA wal_checkpoint(PASSIVE)")
            db.execute("INSERT INTO retained VALUES (?)", ("ref " + in_wal + " !",))
            assert in_db.encode() in path.read_bytes() and in_wal.encode() not in path.read_bytes()
            assert in_wal.encode() in Path(str(path) + "-wal").read_bytes()

            def inventory():
                return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in harness.rglob("*") if p.is_file()}

            before = inventory()
            result = retention_preview(tmp_path, root)
            assert before == inventory()
    assert result["status"] == "complete" and result["mutates"] is False
    assert result["named"] == 4
    assert [row["digest"] for row in result["orphans"]["sample"]] == [private]
    assert "harness/branches/v2" in result["checked"]["scan_rule"]


def test_mounted_branch_directory_is_partial_and_never_scanned(tmp_path):
    artifacts = tmp_path / "harness" / "artifacts"
    digest = _blob(artifacts, b"private mount")
    directory = tmp_path / "harness" / "branches" / "v2"
    directory.mkdir(parents=True)
    (directory / "branch.sqlite3-wal").write_bytes(digest.encode())
    mountinfo = tmp_path / "mountinfo"
    mountinfo.write_text(f"36 25 0:31 / {directory} rw shared:1 - ext4 /dev/sdz rw\n")
    result = retention_preview(tmp_path, artifacts, mountinfo=mountinfo)
    assert result["named"] == 0
    assert result["orphans"]["scope"] == "partial"
    assert {row["folder"] for row in result["not_read"]} == {"harness/branches/v2"}


def test_verify_branch_identity_propagates_sqlite_corrupt_for_isolation(tmp_path):
    """Opus 5.6 P1 regression: SQLITE_CORRUPT on harness_branch_identity must stay sqlite3.DatabaseError so _discover_branch isolates it."""
    from agent_rocko.harness_event_store import HarnessEventStore

    class _CorruptConn:
        in_transaction = False

        def execute(self, sql, *args, **kwargs):
            err = sqlite3.DatabaseError("database disk image is malformed")
            err.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
            raise err

    store = HarnessEventStore(tmp_path / "events.sqlite3")
    try:
        with pytest.raises(sqlite3.DatabaseError) as exc_info:
            store._verify_branch_identity(_CorruptConn(), "branch-corrupt", adopt=False)
        assert getattr(exc_info.value, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_CORRUPT
    finally:
        store.close()


def test_api_contract_orchestrators_read_view_includes_compact():
    """Opus 5.6 P2 regression: OpenAPI contract for orchestrators.read.view must allow 'compact'."""
    from agent_rocko.api_contracts import generate_openapi_document

    spec = generate_openapi_document()
    params = spec["paths"]["/api/v1/orchestrators"]["get"]["parameters"]
    view_param = next(p for p in params if p.get("name") == "view")
    assert "compact" in view_param["schema"]["enum"]


def test_cold_branch_discovery_uses_readonly_fastpath_without_attaching_wal_holders(stores):
    """Cold discovery of dormant v2/ branches must not attach read-write WAL holders or lose equivalence."""
    store, artifacts = stores
    expected = {"core-op"}
    _append(store, "core-op")
    for idx in range(6):
        branch = f"dormant-{idx}"
        op = f"op-{idx}"
        _append(store, op, branch)
        expected.add(op)
    # Also create an empty branch with no operation_graph.created events.
    _append(store, "only-started", "dormant-empty", event="operation.started", command="started-only")
    store.close()
    _path(store).unlink(missing_ok=True)

    with closing(HarnessEventStore(store.database_path)) as fresh:
        restored = set(_restore((fresh, artifacts)))
        assert restored == expected
        # Dormant v2/ branches scanned read-only must NOT have left attached branch stores open.
        assert fresh._branch_stores == {}
        assert _path(fresh).exists()

    # Corrupt branch on the read-only fast-path must still be isolated without aborting startup.
    corrupt_path = store.branch_database_path("dormant-0")
    corrupt_path.write_bytes(b"not-a-sqlite-database" * 100)
    _path(store).unlink(missing_ok=True)
    with closing(HarnessEventStore(store.database_path)) as fresh_corrupt:
        restored_corrupt = set(_restore((fresh_corrupt, artifacts)))
        assert restored_corrupt == (expected - {"op-0"})
        assert not _path(fresh_corrupt).exists()

