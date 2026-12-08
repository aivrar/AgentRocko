"""Wave 10 boot fast path (lane 3).

1. Operation-graph restart discovery reads every stream descriptor from covering indexes on both harness_events and
   harness_streams (no table page per stream, no temp B-tree sort), on new databases and on existing ones that gain
   the index at open, with the same answer as before and as restore_durable_graph_projection_sources().
2. read_stream_head() answers from the stream directory alone (no harness_events read), inside read_snapshot() too.
3. read_correlations() equals read_correlation() per id, through harness_events_correlation, in chunks, cancellable,
   bounded and with the same hash-chain verification.
4. `import agent_rocko.cli` no longer imports the service modules; every former import stays reachable as an
   attribute, patches still win, and each bare-name use in cli.py is preceded by a _load_lazy() that binds it.

Pure standard-library unittest; temporary files go under the TEMP/TMPDIR the runner sets.
"""
from __future__ import annotations

import ast
import gc
import importlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import agent_rocko
import agent_rocko.harness_event_store as store_module
import agent_rocko.product_operation_contracts as contracts
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    HarnessEventStoreIntegrityError,
    HarnessStreamReadCancelled,
    operation_stream_id,
    session_stream_id,
)
from agent_rocko.product_operation_contracts import (
    ProductOperationProjectionDirectory,
    restore_durable_graph_projection_sources,
)
from agent_rocko.product_operation_identity import ProductOperationIdentityRegistry

CLI_PATH = Path(__file__).resolve().parents[1] / "cli.py"
SRC = str(Path(agent_rocko.__file__).resolve().parents[1])
COVER = "harness_streams_descriptor_cover"
HEAVY_MODULES = (
    "agent_rocko.comfy_application_services",
    "agent_rocko.orchestrator_fabric",
    "agent_rocko.component_application_services",
    "agent_rocko.inference_team_adoption",
    "agent_rocko.connector_application_services",
    "agent_rocko.served_ui",
    "agent_rocko.product_state",
)
REQUIRED_EXPORTS = (
    "DurableControlReceiptStore",
    "ReviewedGitPublicationAuthority",
    "InferenceTeamAdoptionAuthority",
    "WorkspaceExperimentAuthority",
    "OrchestratorFabric",
    "make_server_from_checkpoint",
    "load_product_manifest",
    "main",
    "_build_component_pack_service",
    "_combined_application_service_audit_sink",
)
LIGHT_EXPORTS = (
    "DurableControlReceiptStore",
    "load_product_manifest",
    "main",
    "_build_component_pack_service",
    "_combined_application_service_audit_sink",
)


def _session(name: str = "w10") -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-w10", "instance-w10", name)


class _Recorder:
    """Wraps the store's connections to record each SQL statement and its parameters."""

    def __init__(self, store: HarnessEventStore) -> None:
        self.statements: list[tuple[str, tuple]] = []
        self.connects = 0
        original = store._connect
        recorder = self

        class _Spy:
            def __init__(self, connection) -> None:
                self._connection = connection

            def execute(self, sql, *args):
                recorder.statements.append((sql, tuple(args[0]) if args else ()))
                return self._connection.execute(sql, *args)

            def __getattr__(self, name):
                return getattr(self._connection, name)

        def connect():
            recorder.connects += 1
            return _Spy(original())

        self.patch = mock.patch.object(store, "_connect", connect)

    def __enter__(self) -> "_Recorder":
        self.patch.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.patch.stop()

    def last(self, needle: str) -> tuple[str, tuple]:
        return [item for item in self.statements if needle in item[0]][-1]


@contextmanager
def _db(path: Path):
    """A plain connection that commits and closes (Windows keeps an unclosed database file locked)."""
    connection = sqlite3.connect(path)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _plan(database: Path, sql: str, parameters) -> list[str]:
    with _db(database) as db:
        return [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql, tuple(parameters))]


class TestWave10BootFastpath(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="w10boot-")
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        gc.collect()  # Windows: release dropped sqlite3 connections before their files are removed.
        self._tmp.cleanup()

    # fixtures -------------------------------------------------------------------------------------------------

    def _graph_store(self, name: str = "graph.sqlite3") -> tuple[HarnessEventStore, list[str]]:
        store = HarnessEventStore(self.root / name)
        session = _session()
        graph_operations = []
        for index, operation_id in enumerate(("op-q", "op-b", "op-z", "op-a", "op-m", "op-k", "op-c")):
            event_type = "operation.started" if index % 3 == 1 else "operation_graph.created"
            store.append_command(
                command_id=f"create-{operation_id}", command={"operation_id": operation_id},
                stream_id=operation_stream_id(session, operation_id), stream_kind="operation", session=session,
                operation_id=operation_id, correlation_id=f"c-{operation_id}",
                events=(HarnessEventSpec(event_type, {"operation_id": operation_id}),),
            )
            if event_type == "operation_graph.created":
                graph_operations.append(operation_id)
        store.append_command(  # A repeated graph event still yields its stream once.
            command_id="again-op-q", command={"again": True},
            stream_id=operation_stream_id(session, "op-q"), stream_kind="operation", session=session,
            operation_id="op-q", correlation_id="c-op-q",
            events=(HarnessEventSpec("operation_graph.created", {"operation_id": "op-q"}),),
        )
        store.append_command(
            command_id="chat-1", command={"chat": 1}, stream_id=session_stream_id(session), stream_kind="session",
            session=session, operation_id=None, correlation_id="chat-1",
            events=(HarnessEventSpec("chat.user.message", {"text": "hi"}),),
        )
        return store, graph_operations

    def _chat_store(self, name: str = "chat.sqlite3") -> tuple[HarnessEventStore, str, list[str]]:
        """One session stream: correlations r-0..r-11 with 1-3 events each, interleaved so a correlation's events
        are not adjacent in sequence order."""
        store = HarnessEventStore(self.root / name)
        session = _session("chat")
        stream_id = session_stream_id(session)
        present = [f"r-{index}" for index in range(12)]
        for round_number in range(3):
            for index, correlation_id in enumerate(present):
                if round_number and index % (round_number + 1):
                    continue
                store.append_command(
                    command_id=f"cmd-{round_number}-{correlation_id}", command={"n": round_number},
                    stream_id=stream_id, stream_kind="session", session=session, operation_id=None,
                    correlation_id=correlation_id,
                    events=(HarnessEventSpec("chat.user.message", {"text": f"{correlation_id}/{round_number}"}),),
                )
        return store, stream_id, present

    # 1. operation-graph discovery ----------------------------------------------------------------------------

    def test_operation_graph_enumeration_uses_covering_indexes_on_both_tables(self) -> None:
        store, _ = self._graph_store()
        for kwargs in ({}, {"stream_kind": "operation"}, {"after_stream_id": "a"},
                       {"at_or_after_stream_id": "a", "stream_kind": "operation"}):
            with _Recorder(store) as recorder:
                store.enumerate_streams(required_event_type="operation_graph.created", **kwargs)
            sql, parameters = recorder.last("harness_streams")
            plan = _plan(store.database_path, sql, parameters)
            text = " | ".join(plan)
            self.assertIn("USING COVERING INDEX harness_events_operation_graph_created", text, kwargs)
            self.assertIn(f"USING COVERING INDEX {COVER}", text, kwargs)
            self.assertNotIn("sqlite_autoindex_harness_streams_1", text, kwargs)
            self.assertFalse(any("TEMP B-TREE" in detail for detail in plan), (kwargs, plan))

    def test_existing_database_gains_the_index_and_answers_the_same(self) -> None:
        store, graph_operations = self._graph_store()
        before = store.enumerate_streams(required_event_type="operation_graph.created")
        with _db(store.database_path) as db:
            db.execute(f"DROP INDEX {COVER}")
        with _db(store.database_path) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (COVER,)).fetchone())
        reopened = HarnessEventStore(store.database_path)
        with _db(store.database_path) as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (COVER,)).fetchone())
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        after = reopened.enumerate_streams(required_event_type="operation_graph.created")
        self.assertEqual(after, before)
        self.assertEqual(sorted(item.operation_id for item in after), sorted(graph_operations))
        # The generic (unoptimised) path gives the same descriptors.
        self.assertEqual(after, reopened.enumerate_streams(required_event_types=("operation_graph.created",)))
        # An already migrated database reopens without any schema script.
        scripts = []
        original = HarnessEventStore._connect

        class _Proxy:
            def __init__(self, connection) -> None:
                self._connection = connection

            def executescript(self, sql, *args):
                scripts.append(sql)
                return self._connection.executescript(sql, *args)

            def __getattr__(self, name):
                return getattr(self._connection, name)

        with mock.patch.object(HarnessEventStore, "_connect", lambda this: _Proxy(original(this))):
            HarnessEventStore(store.database_path)
        self.assertEqual(scripts, [])
        with _db(store.database_path) as db:
            db.execute(f"DROP INDEX {COVER}")
        with mock.patch.object(HarnessEventStore, "_connect", lambda this: _Proxy(original(this))):
            HarnessEventStore(store.database_path)
        self.assertEqual(len(scripts), 1)
        self.assertIn(f"CREATE INDEX IF NOT EXISTS {COVER}", scripts[0])

    def test_restore_matches_the_enumeration_across_pages(self) -> None:
        store, graph_operations = self._graph_store()
        artifacts = ImmutableHarnessArtifactStore(self.root / "control-artifacts")
        registry = ProductOperationIdentityRegistry(self.root / "operation-identities.sqlite3")
        directory = ProductOperationProjectionDirectory(identity_registry=registry)
        with mock.patch.object(contracts, "MAX_HARNESS_STREAM_DIRECTORY_PAGE", 2):
            restored = restore_durable_graph_projection_sources(directory, store, artifacts)
        listed = store.enumerate_streams(stream_kind="operation", required_event_type="operation_graph.created")
        self.assertEqual(restored, tuple(item.operation_id for item in listed))
        self.assertEqual(sorted(restored), sorted(graph_operations))
        self.assertEqual(directory.operation_ids(), tuple(sorted(graph_operations)))

    # 2. read_stream_head ---------------------------------------------------------------------------------------

    def test_read_stream_head_reads_only_the_stream_directory(self) -> None:
        store, stream_id, _ = self._chat_store()
        with _db(store.database_path) as db:
            expected = db.execute("SELECT sequence, head_hash FROM harness_streams WHERE stream_id=?",
                                  (stream_id,)).fetchone()
        traced: list[str] = []
        original = store._connect

        def traced_connect():
            connection = original()
            connection.set_trace_callback(traced.append)
            return connection

        with mock.patch.object(store, "_connect", traced_connect):
            head = store.read_stream_head(stream_id)
            missing = store.read_stream_head("no-such-stream")
        self.assertEqual(head, (expected[0], expected[1]))
        self.assertEqual(head, (len(store.read_stream(stream_id)), store.read_stream(stream_id)[-1].event_hash))
        self.assertIsNone(missing)
        self.assertTrue(any("harness_streams" in statement for statement in traced), traced)
        self.assertFalse(any("harness_events" in statement for statement in traced), traced)
        head_sql = [statement for statement in traced if "SELECT sequence, head_hash" in statement][-1]
        self.assertIn(f"INDEXED BY {COVER}", head_sql)
        plan = _plan(store.database_path, "SELECT sequence, head_hash FROM harness_streams INDEXED BY "
                     f"{COVER} WHERE stream_id=?", (stream_id,))
        self.assertTrue(any(f"COVERING INDEX {COVER}" in detail for detail in plan), plan)
        with self.assertRaises(ValueError):
            store.read_stream_head("")

    def test_read_stream_head_inside_a_snapshot_opens_no_connection(self) -> None:
        store, stream_id, _ = self._chat_store()
        expected = store.read_stream_head(stream_id)
        traced: list[str] = []
        with store.read_snapshot():
            store._pinned.connection._connection.set_trace_callback(traced.append)
            with mock.patch.object(sqlite3, "connect", side_effect=AssertionError("new connection")):
                head = store.read_stream_head(stream_id)
        self.assertEqual(head, expected)
        self.assertFalse(any("harness_events" in statement for statement in traced), traced)

    # 3. read_correlations --------------------------------------------------------------------------------------

    def _per_id(self, store, stream_id, ids, **kwargs):
        return {value: store.read_correlation(stream_id, value, **kwargs) for value in dict.fromkeys(ids)}

    def test_read_correlations_equals_read_correlation_per_id(self) -> None:
        store, stream_id, present = self._chat_store()
        asked = ["r-3", "missing-1", "r-0", "r-3", "r-11", "missing-2", "r-0"]
        batched = store.read_correlations(stream_id, asked)
        self.assertEqual(list(batched), list(dict.fromkeys(asked)))
        self.assertEqual(batched, self._per_id(store, stream_id, asked))
        self.assertEqual(batched["missing-1"], ())
        for events in batched.values():
            sequences = [event.sequence for event in events]
            self.assertEqual(sequences, sorted(sequences))
        self.assertGreater(len(batched["r-0"]), 1)
        self.assertEqual(store.read_correlations(stream_id, []), {})
        self.assertEqual(store.read_correlations(stream_id, iter(())), {})
        self.assertEqual(store.read_correlations("no-such-stream", ["r-0", "x", "r-0"]), {"r-0": (), "x": ()})
        everything = store.read_correlations(stream_id, present)
        self.assertEqual(everything, self._per_id(store, stream_id, present))
        self.assertEqual(sum(len(events) for events in everything.values()), len(store.read_stream(stream_id)))

    def test_read_correlations_chunks_more_than_two_hundred_ids(self) -> None:
        store, stream_id, present = self._chat_store()
        asked = [f"missing-{index}" for index in range(195)] + present[:4] + ["missing-0"] + present[4:] + ["r-0"]
        self.assertGreater(len(dict.fromkeys(asked)), 200)
        with _Recorder(store) as recorder:
            batched = store.read_correlations(stream_id, asked)
        chunks = [item for item in recorder.statements if "harness_events_correlation" in item[0]]
        self.assertEqual([len(parameters) - 1 for _, parameters in chunks], [200, 7])
        self.assertEqual(recorder.connects, 1)
        self.assertEqual(batched, self._per_id(store, stream_id, asked))
        self.assertEqual(list(batched), list(dict.fromkeys(asked)))

    def test_read_correlations_seeks_the_correlation_index(self) -> None:
        store, stream_id, present = self._chat_store()
        with _Recorder(store) as recorder:
            store.read_correlations(stream_id, present[:5])
        sql, parameters = recorder.last("harness_events_correlation")
        self.assertNotIn("ORDER BY", sql.upper())
        plan = _plan(store.database_path, sql, parameters)
        self.assertTrue(any("SEARCH harness_events USING INDEX harness_events_correlation "
                            "(stream_id=? AND correlation_id=?)" in detail for detail in plan), plan)
        self.assertFalse(any("TEMP B-TREE" in detail or detail.startswith("SCAN") for detail in plan), plan)
        stream_sql, stream_parameters = recorder.last("FROM harness_streams")
        stream_plan = _plan(store.database_path, stream_sql, stream_parameters)
        self.assertTrue(any(f"COVERING INDEX {COVER}" in detail for detail in stream_plan), stream_plan)

    def test_read_correlations_shares_the_snapshot_connection(self) -> None:
        store, stream_id, present = self._chat_store()
        expected = store.read_correlations(stream_id, present)
        with store.read_snapshot():
            with mock.patch.object(sqlite3, "connect", side_effect=AssertionError("new connection")):
                first = store.read_correlations(stream_id, present)
                head = store.read_stream_head(stream_id)
                second = store.read_correlations(stream_id, present[:2])
        self.assertEqual(first, expected)
        self.assertEqual(second, {key: expected[key] for key in present[:2]})
        self.assertEqual(head[0], len(store.read_stream(stream_id)))

    def test_read_correlations_cancel_check(self) -> None:
        store, stream_id, present = self._chat_store()
        with self.assertRaises(HarnessStreamReadCancelled):
            store.read_correlations(stream_id, present, cancel_check=lambda: True)
        with self.assertRaises(HarnessStreamReadCancelled):  # Even with nothing to read.
            store.read_correlations(stream_id, [], cancel_check=lambda: True)
        asked = [f"missing-{index}" for index in range(250)] + present
        calls = []

        def cancel_on_second_chunk() -> bool:
            calls.append(1)
            return len(calls) >= 3  # start, first chunk, then the second chunk

        with _Recorder(store) as recorder, self.assertRaises(HarnessStreamReadCancelled):
            store.read_correlations(stream_id, asked, cancel_check=cancel_on_second_chunk)
        self.assertEqual(len([item for item in recorder.statements if "harness_events_correlation" in item[0]]), 1)
        decoded = []

        def cancel_before_decoding() -> bool:
            decoded.append(1)
            return len(decoded) == 3  # start, the one chunk, then before decoding
        with self.assertRaises(HarnessStreamReadCancelled):
            store.read_correlations(stream_id, present, cancel_check=cancel_before_decoding)
        # A read after a cancelled one is unaffected, inside and outside a snapshot.
        self.assertEqual(store.read_correlations(stream_id, present, cancel_check=lambda: False),
                         self._per_id(store, stream_id, present))
        with store.read_snapshot(), self.assertRaises(HarnessStreamReadCancelled):
            store.read_correlations(stream_id, present, cancel_check=lambda: True)

    def test_read_correlations_validates_its_arguments(self) -> None:
        store, stream_id, _ = self._chat_store()
        with self.assertRaises(TypeError):
            store.read_correlations(stream_id, "r-0")
        with self.assertRaises(TypeError):
            store.read_correlations(stream_id, b"r-0")
        with self.assertRaises(TypeError):
            store.read_correlations(stream_id, ["r-0"], cancel_check=True)
        for limit in (0, True, 10_001, 1.0, "1"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                store.read_correlations(stream_id, ["r-0"], limit_per_correlation=limit)
        for bad in (["r-0", ""], ["UPPER CASE"], [None]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                store.read_correlations(stream_id, bad)
        with self.assertRaises(ValueError):
            store.read_correlations("", ["r-0"])

    def test_read_correlations_enforces_the_per_correlation_bound(self) -> None:
        store, stream_id, _ = self._chat_store()
        counts = {key: len(value) for key, value in store.read_correlations(stream_id, ["r-0", "r-1"]).items()}
        self.assertEqual(counts, {"r-0": 3, "r-1": 1})
        with self.assertRaises(HarnessEventStoreIntegrityError):
            store.read_correlation(stream_id, "r-0", limit=2)
        with self.assertRaises(HarnessEventStoreIntegrityError):
            store.read_correlations(stream_id, ["r-1", "r-0"], limit_per_correlation=2)
        self.assertEqual(store.read_correlations(stream_id, ["r-0"], limit_per_correlation=3),
                         {"r-0": store.read_correlation(stream_id, "r-0", limit=3)})
        with mock.patch.object(store_module, "_CORRELATION_FETCH_ROWS", 1), \
                self.assertRaises(HarnessEventStoreIntegrityError):
            store.read_correlations(stream_id, ["r-0"], limit_per_correlation=1)

    def test_read_correlations_detects_tampering_like_read_correlation(self) -> None:
        cases = {
            "payload": "UPDATE harness_events SET payload_json=CAST('{\"text\":\"forged\"}' AS BLOB) "
                       "WHERE stream_id=:s AND sequence=:target",
            "previous_hash": "UPDATE harness_events SET previous_event_hash=:fake "
                             "WHERE stream_id=:s AND sequence=:target",
            "predecessor_hash": "UPDATE harness_events SET event_hash=:fake "
                                "WHERE stream_id=:s AND sequence=:target-1",
        }
        for label, statement in cases.items():
            with self.subTest(label=label):
                store, stream_id, _ = self._chat_store(f"tamper-{label}.sqlite3")
                target = max(event.sequence for event in store.read_correlation(stream_id, "r-0"))
                with _db(store.database_path) as db:
                    changed = db.execute(statement, {"s": stream_id, "target": target, "fake": "f" * 64}).rowcount
                self.assertEqual(changed, 1)
                with self.assertRaises(HarnessEventStoreIntegrityError):
                    store.read_correlation(stream_id, "r-0")
                with self.assertRaises(HarnessEventStoreIntegrityError):
                    store.read_correlations(stream_id, ["r-5", "r-0"])

    # 4. cli lazy imports ---------------------------------------------------------------------------------------

    def _child(self, code: str) -> dict:
        result = subprocess.run([sys.executable, "-I", "-B", "-c", code, SRC], capture_output=True, text=True,
                                timeout=600, check=False)
        self.assertEqual(result.returncode, 0, result.stderr[-4000:])
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_importing_cli_defers_the_service_modules_and_light_exports_resolve(self) -> None:
        # One child: first prove `import agent_rocko.cli` defers the service modules, then resolve only light
        # exports. Heavy exports resolve in-process in test_every_lazy_name_resolves_to_its_module_attribute.
        seen = self._child(
            "import json, sys; sys.path.insert(0, sys.argv[1]); from unittest import mock; before = len(sys.modules); "
            "import agent_rocko.cli as cli; "
            "out = {'modules': len(sys.modules), 'before': before, 'file': cli.__file__, "
            "'loaded': sorted(m for m in sys.modules if m.startswith('agent_rocko.')), "
            "'bound': sorted(set(cli._LAZY_IMPORTS) & set(vars(cli)))}; "
            "out['comfy_before'] = 'agent_rocko.comfy_bridge' in sys.modules; "
            "sentinel = object(); "
            "p = mock.patch('agent_rocko.cli.ComfyBridge', sentinel); p.start(); "
            "cli._load_lazy('ComfyBridge'); out['patched'] = cli.ComfyBridge is sentinel; p.stop(); "
            "import agent_rocko.comfy_bridge as real; out['restored'] = cli.ComfyBridge is real.ComfyBridge; "
            "from agent_rocko.cli import DurableControlReceiptStore as D; "
            "import agent_rocko.control_application_services as c; out['from_import'] = D is c.DurableControlReceiptStore; "
            "out['dir'] = sorted(set(" + repr(REQUIRED_EXPORTS) + ") - set(dir(cli))); "
            "out['exports'] = [n for n in " + repr(LIGHT_EXPORTS) + " if getattr(cli, n, None) is None]; "
            "\ntry:\n    cli.no_such_name\n    out['missing'] = 'resolved'\nexcept AttributeError:\n    out['missing'] = 'AttributeError'\n"
            "try:\n    cli._load_lazy('NoSuchName')\n    out['bad_load'] = 'loaded'\nexcept AttributeError:\n    out['bad_load'] = 'AttributeError'\n"
            "print(json.dumps(out))"
        )
        self.assertEqual(Path(seen.pop("file")).resolve(), CLI_PATH)
        loaded = seen.pop("loaded")
        for module in HEAVY_MODULES:
            self.assertNotIn(module, loaded)
        self.assertEqual(seen.pop("bound"), [], "a lazy name was bound at import")
        modules = seen.pop("modules")
        seen.pop("before")
        self.assertLess(modules, 400, modules)
        self.assertEqual(seen, {"comfy_before": False, "patched": True, "restored": True, "from_import": True,
                                "dir": [], "exports": [], "missing": "AttributeError", "bad_load": "AttributeError"})

    def test_every_lazy_name_resolves_to_its_module_attribute(self) -> None:
        from agent_rocko import cli
        for name, (module_name, attribute) in cli._LAZY_IMPORTS.items():
            with self.subTest(name=name):
                value = getattr(importlib.import_module(module_name, "agent_rocko"), attribute)
                self.assertIs(cli._resolve(name), value)
                self.assertIs(getattr(cli, name), value)
        self.assertTrue(set(cli._LAZY_IMPORTS) <= set(dir(cli)))
        self.assertEqual([name for name in REQUIRED_EXPORTS if getattr(cli, name, None) is None], [])

    def _tree(self) -> ast.Module:
        raw = CLI_PATH.read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"), "cli.py line endings changed")
        return ast.parse(raw.decode("utf-8"))

    def _lazy_table(self, tree: ast.Module) -> dict[str, str]:
        for node in tree.body:
            if isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == "_LAZY_MODULES":
                return {name: module for module, names in ast.literal_eval(node.value).items() for name in names}
        self.fail("_LAZY_MODULES not found")

    def test_type_checking_imports_match_the_lazy_table(self) -> None:
        tree = self._tree()
        guarded = [node for node in tree.body if isinstance(node, ast.If)
                   and ast.unparse(node.test) == "TYPE_CHECKING"]
        self.assertEqual(len(guarded), 1)
        declared = {}
        for node in guarded[0].body:
            self.assertIsInstance(node, ast.ImportFrom)
            self.assertEqual(node.level, 1)
            for alias in node.names:
                self.assertIsNone(alias.asname)
                declared[alias.name] = "." + node.module
        self.assertEqual(declared, self._lazy_table(tree))
        eager = {alias.asname or alias.name for node in tree.body if isinstance(node, ast.ImportFrom)
                 for alias in node.names}
        self.assertEqual(eager & set(declared), set())
        # The startup-wiring tests' imports remain readable in the file.
        for module, name in (("control_application_services", "DurableControlReceiptStore"),
                             ("git_publication_authority", "ReviewedGitPublicationAuthority"),
                             ("inference_team_adoption", "InferenceTeamAdoptionAuthority"),
                             ("workspace_experiments", "WorkspaceExperimentAuthority"),
                             ("canvas_authority", "open_canvas_authority")):
            self.assertEqual(declared[name], "." + module)

    def test_every_bare_lazy_name_is_loaded_before_use(self) -> None:
        tree = self._tree()
        lazy = set(self._lazy_table(tree))
        annotations: set[int] = set()
        for node in ast.walk(tree):
            items = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                arguments = node.args
                items.append(node.returns)
                items.extend(arg.annotation for arg in arguments.posonlyargs + arguments.args + arguments.kwonlyargs)
                items.extend(arg.annotation for arg in (arguments.vararg, arguments.kwarg) if arg is not None)
            elif isinstance(node, ast.AnnAssign):
                items.append(node.annotation)
            for item in items:
                if item is not None:
                    annotations.update(id(child) for child in ast.walk(item))
        parents: dict[int, tuple[ast.AST, str]] = {}
        for node in ast.walk(tree):
            for field, value in ast.iter_fields(node):
                for child in value if isinstance(value, list) else [value]:
                    if isinstance(child, ast.AST):
                        parents[id(child)] = (node, field)

        def loads(statement: ast.stmt) -> set[str] | None:
            if (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Name) and statement.value.func.id == "_load_lazy"):
                return {arg.value for arg in statement.value.args}  # empty: every name
            return None

        uncovered = []
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in lazy):
                continue
            if id(node) in annotations:
                continue
            covered, child = False, node
            while id(child) in parents and not covered:
                parent, field = parents[id(child)]
                block = getattr(parent, field)
                if isinstance(block, list) and child in block:
                    for earlier in block[:block.index(child)]:
                        names = loads(earlier) if isinstance(earlier, ast.stmt) else None
                        if names is not None and (not names or node.id in names):
                            covered = True
                            break
                child = parent
            if not covered:
                uncovered.append((node.id, node.lineno))
        self.assertEqual(uncovered, [])


if __name__ == "__main__":
    unittest.main()
