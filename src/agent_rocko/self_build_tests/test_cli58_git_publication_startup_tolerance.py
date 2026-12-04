"""CLI58: a saved Git publication store that cannot be opened never stops Agent Rocko starting.

open_git_publication_authority (git_publication_authority.py) returns None for a git-publications
store that fails to open, notes git_publication.store_unavailable (outcome "degraded", component
"git-publication-authority") to the operation log it is given, and never deletes or changes the store.

ReviewedGitPublicationAuthority._initialize() checks an existing store before any connection that could
write to it is opened: through an immutable read-only SQLite URI, or, when a -journal/-wal file already
exists, on a private copy. The checks are PRAGMA integrity_check(1), that git_publication_meta,
git_publication_drafts and git_publication_plans are real tables (not views), their complete ordered
column lists from PRAGMA table_xinfo (which includes generated and hidden columns), and the saved
store schema_version. A store that fails them stays byte-for-byte as saved and no -wal/-shm/-journal
file is created, not even transiently while a connection is open.

The check takes no lock, so a publication writer can commit while it runs. A journal that such a commit
removes between being found and being copied is a concurrent commit, not damage: the check is repeated
on a settled snapshot and a healthy store still opens.

cli.py starts the authority through open_git_publication_authority with composition.operation_log and
builds the publication native runner only when the authority opened. Fixtures are real SQLite files and
a real .git directory in a temporary directory. No network.
"""

from __future__ import annotations

import ast
import functools
import importlib
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import log_failure_note as note
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority

EVENT = "git_publication.store_unavailable"
COMPONENT = "git-publication-authority"
SIDECARS = ("-wal", "-shm", "-journal")
DATABASE_NAME = "git-publications.sqlite3"
PREFLIGHT_PREFIX = ".git-publications-preflight-"
CLI_PATH = Path(__file__).resolve().parents[1] / "cli.py"
MODULE_NAME = "agent_rocko.git_publication_authority"
HELPER_NAME = "open_git_publication_authority"
CLASS_NAME = "ReviewedGitPublicationAuthority"
CLASS_TEST_COUNT = 14
_REAL_CONNECT = sqlite3.connect
_REAL_COPYFILE = shutil.copyfile

META_SQL = (
    "CREATE TABLE git_publication_meta("
    "singleton INTEGER PRIMARY KEY CHECK(singleton=1),"
    "schema_version INTEGER NOT NULL,revision INTEGER NOT NULL) STRICT;"
)
DRAFTS_SQL = (
    "CREATE TABLE git_publication_drafts("
    "draft_id TEXT PRIMARY KEY,candidate_id TEXT NOT NULL,"
    "created_by TEXT NOT NULL,created_at_ns INTEGER NOT NULL,"
    "draft_json BLOB NOT NULL,draft_sha256 TEXT NOT NULL,"
    "revision INTEGER NOT NULL) STRICT;"
)
PLANS_SQL = (
    "CREATE TABLE git_publication_plans("
    "publication_id TEXT PRIMARY KEY,draft_id TEXT NOT NULL UNIQUE,"
    "reviewed_by TEXT NOT NULL,reviewed_at_ns INTEGER NOT NULL,"
    "plan_json BLOB NOT NULL,plan_sha256 TEXT NOT NULL,"
    "revision INTEGER NOT NULL,"
    "FOREIGN KEY(draft_id) REFERENCES git_publication_drafts(draft_id)) STRICT;"
)


def _as_failure(test):
    """An unexpected error in the code under test is this regression's failure, never a test error."""

    @functools.wraps(test)
    def run(self):
        try:
            test(self)
        except AssertionError:
            raise
        except unittest.SkipTest:
            raise
        except Exception as exc:  # noqa: BLE001 - reported as the test's failure
            raise AssertionError(f"unexpected {type(exc).__name__}: {exc}") from exc

    return run


class TestCli58GitPublicationStartupTolerance(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._temporary.name))
        self.repository = self.root / "repository"
        (self.repository / ".git").mkdir(parents=True)
        self.directory = self.root / "state" / "workspaces"
        self.directory.mkdir(parents=True)
        self.database = self.directory / DATABASE_NAME
        self.log = OperationDebugLog(self.root / "logs")
        self.workspace_experiments = WorkspaceExperimentAuthority(
            self.root / "experiments" / "workspace-experiments.sqlite3",
            workspace_root=self.repository,
            artifact_store=ProductArtifactStore(self.root / "artifacts"),
        )
        self.connects: list[object] = []
        self.open_listings: list[list[str]] = []
        with note._lock:
            # Each test expects its own note; the minute-long repeat guard is process-wide.
            note._places.clear()
            note._codes.clear()

    def tearDown(self) -> None:
        self._temporary.cleanup()

    # Fixtures -----------------------------------------------------------------------------------------

    def _sqlite(self, statements: str, *, journal_mode: str = "delete") -> None:
        connection = sqlite3.connect(self.database, isolation_level=None)
        try:
            self.assertEqual(
                connection.execute(f"PRAGMA journal_mode={journal_mode}").fetchone()[0], journal_mode
            )
            connection.executescript(statements)
        finally:
            connection.close()
        self.assertEqual(self._sidecars(), [])

    def _sidecars(self) -> list[str]:
        return [name for name in sorted(os.listdir(self.directory)) if name.endswith(SIDECARS)]

    def _opener(self):
        module = importlib.import_module(MODULE_NAME)
        opener = getattr(module, HELPER_NAME, None)
        self.assertIsNotNone(opener, f"{MODULE_NAME}.{HELPER_NAME} is missing")
        self.assertTrue(callable(opener))
        self.assertIn(HELPER_NAME, getattr(module, "__all__", ()))
        return module, opener

    def _open(self):
        module, opener = self._opener()
        real_connect = sqlite3.connect
        directory = self.directory
        listings = self.open_listings

        class _Watched(sqlite3.Connection):
            def close(self):
                # The directory while this connection is still open: SQLite removes a -wal/-shm it
                # created when the last connection closes, so only this listing can show one.
                listings.append(
                    [name for name in sorted(os.listdir(directory)) if name.endswith(SIDECARS)]
                )
                super().close()

        def watched_connect(database, *args, **kwargs):
            self.connects.append(database)
            kwargs.setdefault("factory", _Watched)
            return real_connect(database, *args, **kwargs)

        with mock.patch.object(module.sqlite3, "connect", watched_connect):
            return opener(
                self.database,
                repository_root=self.repository,
                workspace_experiments=self.workspace_experiments,
                operation_log=self.log,
            )

    def _events(self) -> list:
        return [dict(row) for row in self.log.tail(limit=50, event_type=EVENT)]

    def _assert_unavailable_and_untouched(self, *, extra_files: dict[str, bytes] | None = None) -> None:
        extra_files = extra_files or {}
        before = self.database.read_bytes()
        names_before = sorted(os.listdir(self.directory))
        authority = self._open()
        self.assertIsNone(authority)
        self.assertEqual(self.database.read_bytes(), before, "the saved Git publication store was modified")
        for name, content in extra_files.items():
            self.assertEqual((self.directory / name).read_bytes(), content, f"{name} was modified")
        self.assertEqual(
            [name for name in self._sidecars() if name not in extra_files],
            [],
            "a -wal/-shm/-journal file was created",
        )
        self.assertEqual(sorted(os.listdir(self.directory)), names_before)
        self.assertTrue(self.connects, "the opener's SQLite connections were not observed")
        if not extra_files:
            for listing in self.open_listings:
                self.assertEqual(listing, [], "a sidecar existed while a store connection was open")
            for target in self.connects:
                self.assertIsInstance(target, str)
                self.assertIn("immutable=1", target, "the saved store was opened writable")
        events = self._events()
        self.assertEqual(len(events), 1, events)
        event = events[0]
        self.assertEqual(event.get("outcome"), "degraded", event)
        self.assertEqual(event.get("component"), COMPONENT, event)
        self.assertEqual(event.get("level"), "WARNING", event)
        self.assertEqual(event["details"]["failure"]["code"], EVENT)

    def _healthy_store(self):
        module = importlib.import_module(MODULE_NAME)
        authority = getattr(module, CLASS_NAME)(
            self.database,
            repository_root=self.repository,
            workspace_experiments=self.workspace_experiments,
        )
        self.assertEqual(self._sidecars(), [])
        return authority

    # Startup tolerance --------------------------------------------------------------------------------

    @_as_failure
    def test_corrupt_non_sqlite_store_is_left_untouched(self) -> None:
        self.database.write_bytes(b"this is not a SQLite Git publication store\n" * 128)
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unrelated_table_store_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unrelated_wal_mode_store_without_sidecars_is_left_untouched(self) -> None:
        self._sqlite(
            "CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');",
            journal_mode="wal",
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_missing_required_table_is_rejected(self) -> None:
        self._sqlite(META_SQL + DRAFTS_SQL + "INSERT INTO git_publication_meta VALUES (1,1,0);")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_view_named_like_a_required_table_is_rejected(self) -> None:
        self._sqlite(
            META_SQL
            + DRAFTS_SQL
            + "CREATE VIEW git_publication_plans AS SELECT 'p' AS publication_id, 'd' AS draft_id, "
            "'r' AS reviewed_by, 1 AS reviewed_at_ns, x'00' AS plan_json, 's' AS plan_sha256, "
            "1 AS revision;"
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_generated_extra_column_is_rejected(self) -> None:
        self._sqlite(
            META_SQL
            + PLANS_SQL.replace("FOREIGN KEY", "shadow TEXT GENERATED ALWAYS AS (draft_id || 'x') VIRTUAL,"
                                "FOREIGN KEY").replace(" STRICT;", ";")
            + DRAFTS_SQL
        )
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_unsupported_schema_version_is_rejected(self) -> None:
        self._sqlite(META_SQL + DRAFTS_SQL + PLANS_SQL + "INSERT INTO git_publication_meta VALUES (1,99,0);")
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_damaged_page_store_is_left_untouched(self) -> None:
        self._healthy_store()
        connection = sqlite3.connect(self.database, isolation_level=None)
        try:
            rootpage = connection.execute(
                "SELECT rootpage FROM sqlite_master WHERE type='table' AND name='git_publication_drafts'"
            ).fetchone()[0]
            page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(self._sidecars(), [])
        with open(self.database, "r+b") as handle:
            handle.seek((rootpage - 1) * page_size)
            handle.write(b"\xff" * page_size)
        self._assert_unavailable_and_untouched()

    @_as_failure
    def test_incompatible_store_with_existing_journal_is_left_untouched(self) -> None:
        self._sqlite("CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES ('kept');")
        journal = b"\x00" * 512
        (self.directory / f"{DATABASE_NAME}-journal").write_bytes(journal)
        self._assert_unavailable_and_untouched(extra_files={f"{DATABASE_NAME}-journal": journal})
        leftovers = [name for name in os.listdir(self.directory) if name.startswith(PREFLIGHT_PREFIX)]
        self.assertEqual(leftovers, [])

    # Healthy stores keep working ----------------------------------------------------------------------

    @_as_failure
    def test_healthy_new_store_opens(self) -> None:
        module, _ = self._opener()
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME))
        report = authority.integrity_check()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["draft_count"], 0)
        self.assertEqual(report["plan_count"], 0)
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])

    @_as_failure
    def test_healthy_saved_store_reopens(self) -> None:
        module, _ = self._opener()
        self._healthy_store()
        before = self.database.read_bytes()
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME))
        self.assertEqual(authority.integrity_check()["status"], "ok")
        self.assertEqual(self.database.read_bytes(), before)
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])

    @_as_failure
    def test_healthy_saved_store_with_existing_journal_reopens(self) -> None:
        module, _ = self._opener()
        self._healthy_store()
        # A cold (zero-length header) journal beside a healthy store is checked on a private copy.
        (self.directory / f"{DATABASE_NAME}-journal").write_bytes(b"")
        authority = self._open()
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        self.assertEqual(authority.integrity_check()["status"], "ok")
        self.assertEqual(self._events(), [])
        leftovers = [name for name in os.listdir(self.directory) if name.startswith(PREFLIGHT_PREFIX)]
        self.assertEqual(leftovers, [])

    @_as_failure
    def test_writer_commit_between_journal_discovery_and_copy_keeps_store_available(self) -> None:
        module, _ = self._opener()
        self._healthy_store()
        journal = self.directory / f"{DATABASE_NAME}-journal"
        journal.write_bytes(b"")
        commits: list[bool] = []

        def copy_after_a_commit(source, destination, *args, **kwargs):
            # The preflight already found the journal; a publication writer commits before the
            # journal copy opens it, and SQLite deletes the journal as that commit completes.
            if str(source).endswith("-journal") and not commits:
                writer = _REAL_CONNECT(self.database, timeout=5.0, isolation_level=None)
                try:
                    writer.execute("BEGIN IMMEDIATE")
                    writer.execute(
                        "UPDATE git_publication_meta SET revision=revision+1 WHERE singleton=1"
                    )
                    writer.execute("COMMIT")
                finally:
                    writer.close()
                commits.append(journal.exists())
            return _REAL_COPYFILE(source, destination, *args, **kwargs)

        with mock.patch.object(module.shutil, "copyfile", copy_after_a_commit):
            authority = self._open()
        self.assertEqual(commits, [False], "the writer did not commit and remove the journal mid-check")
        self.assertIsInstance(authority, getattr(module, CLASS_NAME), self._events())
        self.assertEqual(authority.integrity_check()["status"], "ok")
        self.assertEqual(self._events(), [])
        self.assertEqual(self._sidecars(), [])
        leftovers = [name for name in os.listdir(self.directory) if name.startswith(PREFLIGHT_PREFIX)]
        self.assertEqual(leftovers, [])
        connection = _REAL_CONNECT(self.database, isolation_level=None)
        try:
            revision = connection.execute(
                "SELECT revision FROM git_publication_meta WHERE singleton=1"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(revision, 1, "the concurrent writer's commit was lost")

    # cli.py wiring ------------------------------------------------------------------------------------

    def test_cli_starts_git_publication_through_the_open_helper(self) -> None:
        source = CLI_PATH.read_bytes().decode("utf-8")
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "git_publication_authority" and node.level == 1:
                imported.update(alias.name for alias in node.names)
        self.assertIn(CLASS_NAME, imported)
        self.assertIn(HELPER_NAME, imported)
        helper_calls = []
        direct = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == HELPER_NAME:
                    helper_calls.append(node)
                elif node.func.id == CLASS_NAME:
                    direct += 1
        self.assertEqual(direct, 0, "cli.py still constructs ReviewedGitPublicationAuthority directly")
        self.assertEqual(len(helper_calls), 1)
        keywords = {keyword.arg: ast.unparse(keyword.value) for keyword in helper_calls[0].keywords}
        self.assertEqual(keywords.get("operation_log"), "composition.operation_log")
        self.assertEqual(keywords.get("repository_root"), "source_repository_root")
        self.assertEqual(keywords.get("workspace_experiments"), "workspace_experiments")
        self.assertEqual(
            ast.unparse(helper_calls[0].args[0]),
            "composition.state_root / 'workspaces' / 'git-publications.sqlite3'",
        )
        # Every assignment of the publication runner sits under `if git_publications is not None:`.
        parents: dict[ast.AST, ast.AST] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        guarded_names = ("git_publication_native_runner", "git_publication_executable")
        assignments = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id in guarded_names for target in node.targets)
            and not (isinstance(node.value, ast.Constant) and node.value.value is None)
        ]
        self.assertGreaterEqual(len(assignments), 2)
        for assignment in assignments:
            node = assignment
            guarded = False
            while node in parents:
                parent = parents[node]
                if (
                    isinstance(parent, ast.If)
                    and node in parent.body
                    and ast.unparse(parent.test) == "git_publications is not None"
                ):
                    guarded = True
                    break
                node = parent
            self.assertTrue(guarded, f"line {assignment.lineno} is not guarded by git_publications is not None")


def test_cli58_git_publication_startup_tolerance():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestCli58GitPublicationStartupTolerance)
    result = unittest.TestResult()
    suite.run(result)
    problems = [f"{test.id()}: {trace}" for test, trace in result.failures + result.errors]
    assert result.wasSuccessful() and result.testsRun == CLASS_TEST_COUNT, "\n".join(problems) or result


if __name__ == "__main__":
    unittest.main()
