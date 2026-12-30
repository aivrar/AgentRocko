"""Regressions for concurrent readers and writers in the Wave 2 snapshot."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from importlib import import_module
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import threading
from types import ModuleType
import unittest
from unittest.mock import patch

from agent_rocko import auto_lesson_learning as lessons
from agent_rocko import capsule_memory as memory
from agent_rocko import rocko_apps_host as apps


def check():
    pass


def install_snapshot_maintenance(test):
    try:
        import_module("agent_rocko.memory_maintenance")
    except ModuleNotFoundError as error:
        if error.name != "agent_rocko.memory_maintenance":
            raise
    else:
        return

    # The snapshot omits the cleanup module. These tests exercise the real
    # memory schema, FTS index, transactions and revision checks, with no policies.
    companion = ModuleType("agent_rocko.memory_maintenance")

    def migrate(connection, **kwargs):
        for table in ("cleanup_policies", "cleanup_policy_revisions", "cleanup_runs"):
            connection.execute(
                f"CREATE TABLE IF NOT EXISTS {table} "
                "(capsule_id TEXT, document BLOB, next_due_ms INTEGER)"
            )

    companion.migrate = migrate
    companion.check_capacity = lambda *args: None
    companion.stop_reserve = lambda connection: {"reserved_bytes": 0, "reserved_revisions": 0}
    test.enterContext(patch.dict(sys.modules, {companion.__name__: companion}))


def save_lesson(store, memory_id):
    return lessons.save_bounded_auto_lesson(
        store, capsule_id="rocko", memory_id=memory_id,
        title="Handling a timeout", content="A retry succeeded.", learnings="Use backoff",
        tags=[], session_id="turn-1", now_ms=1, actor="system", check=check,
    )


class MemoryRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp_path = Path(self.enterContext(TemporaryDirectory()))
        install_snapshot_maintenance(self)

    def test_two_auto_lessons_for_same_session_are_admitted_once(self):
        entered = threading.Barrier(2)

        class ConcurrentStore(memory.CapsuleMemoryStore):
            def save(self, **kwargs):
                entered.wait(timeout=5)
                return super().save(**kwargs)

        path = self.tmp_path / "memory.sqlite3"
        stores = [ConcurrentStore(path), ConcurrentStore(path)]
        with stores[0]._connect():
            pass
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(save_lesson, store, f"lesson-{i}") for i, store in enumerate(stores)]
            saved = [future.result(timeout=10) for future in futures]

        assert sum(result is not None for result in saved) == 1
        assert len(stores[0].search(capsule_id="rocko", query="backoff", check=check)["hits"]) == 1


    def test_auto_lesson_cap_keeps_notes_with_a_phrase_tag(self):
        store = memory.CapsuleMemoryStore(self.tmp_path / "memory.sqlite3")
        store.save(
            capsule_id="rocko", memory_id="ordinary", expected_revision=0, kind="note",
            title="Manual note", content="Keep this note.", tags=["about auto-lesson behavior"],
            source="", outcome="unknown", archived=False, command_id="manual-note",
            actor="operator", check=check,
        )
        save_lesson(store, "automatic")

        assert lessons.enforce_auto_lesson_cap(
            store, capsule_id="rocko", now_ms=lessons.AUTO_LESSON_TTL_MS + 1,
            actor="system", check=check, max_active=1,
        ) == 1
        assert store.get(capsule_id="rocko", memory_id="ordinary", check=check)["archived"] is False
        assert store.get(capsule_id="rocko", memory_id="automatic", check=check)["archived"] is True


    def test_fts_projection_and_revision_share_a_snapshot(self):
        path = self.tmp_path / "memory.sqlite3"
        store = memory.CapsuleMemoryStore(path)
        save_lesson(store, "automatic")
        purge_attempts = []

        class PurgeDuringSearch(memory.CapsuleMemoryStore):
            @contextmanager
            def _connect_path(self, path, *, check=None):
                def trace(sql):
                    if "FROM revisions WHERE" not in sql or purge_attempts:
                        return
                    # A separate PERSIST connection can only commit the purge
                    # after the search's read transaction has closed.
                    try:
                        with closing(sqlite3.connect(path, timeout=0)) as writer, writer:
                            writer.execute("DELETE FROM memory_search")
                            writer.execute("DELETE FROM records")
                            writer.execute("DELETE FROM revisions")
                            writer.execute("UPDATE capacity SET bytes=0,records=0,revisions=0")
                    except sqlite3.OperationalError as error:
                        purge_attempts.append(error)
                    else:
                        purge_attempts.append(None)

                with super()._connect_path(path, check=check) as connection:
                    connection.set_trace_callback(trace)
                    yield connection

        page = PurgeDuringSearch(path).search(capsule_id="rocko", query="backoff", check=check)
        assert page["hits"][0]["memory_id"] == "automatic"
        assert page["capacity"]["records"] == 1
        assert len(purge_attempts) == 1
        assert purge_attempts[0].sqlite_errorcode == sqlite3.SQLITE_BUSY


class AppDatabaseRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp_path = Path(self.enterContext(TemporaryDirectory()))

    def test_app_state_write_after_non_state_activity(self):
        path = self.tmp_path / "app.sqlite3"
        apps._init_app_sqlite(path)
        actor = {"kind": "human", "id": "alice", "label": "Alice"}
        apps._record_app_activity(path, actor=actor, tool="python-tool", summary="Ran tool")
        updated = apps._mutate_app_state(
            path, new_state={"flag": True}, actor=actor, tool="state.put",
            summary="Saved state", expected_revision=1,
        )

        assert updated["state_revision"] == 2
        assert updated["state"] == {"flag": True}
        assert [row["tool"] for row in updated["recent_activity"]] == ["state.put", "python-tool"]
        assert [row["revision"] for row in updated["recent_activity"]] == [3, 2]


    def test_state_patches_from_two_hosts_merge_against_the_latest_revision(self):
        root = self.tmp_path / "apps"
        hosts = [apps.RockoAppsHost(root), apps.RockoAppsHost(root)]
        app_dir = root / "test-app"
        app_dir.mkdir()
        schema = {"type": "object", "properties": {}, "additionalProperties": False}
        (app_dir / "rocko-app.json").write_text(json.dumps({
            "schema_version": 1, "app_id": "test-app", "name": "Test App", "version": "1.0.0",
            "tier": 0, "uses_rocko_components": [], "isolate_from_shared": False, "permissions": ["data.write"],
            "ui": {"entrypoint": "ui/index.html"}, "source": {"kind": "local"},
            "tools": [{
                "name": "patch_state", "description": "Patch app state", "handler": "state.put",
                "input_schema": schema, "output_schema": schema, "permissions": ["data.write"],
            }],
        }), encoding="utf-8")
        path = app_dir / "data" / "app.sqlite3"
        apps._init_app_sqlite(path)
        arrived = threading.Barrier(2)
        mutate = apps._mutate_app_state

        def concurrent_write(*args, **kwargs):
            arrived.wait(timeout=5)
            return mutate(*args, **kwargs)

        with patch.object(apps, "_mutate_app_state", concurrent_write), ThreadPoolExecutor(max_workers=2) as pool:
            pending = [
                pool.submit(host.invoke, app_id="test-app", tool="patch_state", arguments={"patch": {key: True}})
                for host, key in zip(hosts, ("first", "second"))
            ]
            receipts = sorted((f.result(timeout=10) for f in pending), key=lambda row: row["state_revision"])

        assert [row["state_revision"] for row in receipts] == [2, 3]
        assert len(receipts[0]["result"]) == 1
        assert receipts[1]["result"] == {"first": True, "second": True}
        assert apps._read_app_state(path)["state"] == receipts[1]["result"]

    def test_old_app_jobs_schema_upgrades_with_two_open_connections(self):
        path = self.tmp_path / "app.sqlite3"
        with closing(sqlite3.connect(path)) as seed, seed:
            seed.execute("CREATE TABLE app_jobs (job_id TEXT PRIMARY KEY)")
            seed.execute("INSERT INTO app_jobs VALUES ('retained-job')")

        inspected = threading.Event()
        migrated = threading.Event()

        def upgrade(pause):
            with closing(sqlite3.connect(path)) as connection:
                if pause:
                    def trace(sql):
                        # On the old implementation, pause before the first ALTER
                        # so another connection upgrades after our column inspection.
                        if sql.startswith("ALTER TABLE") and not connection.in_transaction:
                            inspected.set()
                            migrated.wait(timeout=5)
                        elif sql == "BEGIN IMMEDIATE":
                            inspected.set()

                    connection.set_trace_callback(trace)
                apps._ensure_jobs_table(connection)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(upgrade, True)
            assert inspected.wait(timeout=5)
            try:
                pool.submit(upgrade, False).result(timeout=5)
            finally:
                migrated.set()
            first.result(timeout=5)

        with closing(sqlite3.connect(path)) as connection:
            assert connection.execute("SELECT job_id FROM app_jobs").fetchone()[0] == "retained-job"
            columns = {row[1] for row in connection.execute("PRAGMA table_info(app_jobs)")}
            assert {"pid", "pid_start_token", "pid_starttime", "pid_boot_id"} <= columns
