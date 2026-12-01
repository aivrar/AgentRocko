"""C18: the read-only orchestrators.read actions skill_suite_run and skill_artifact_state.

Real stores in temporary directories (the C2 and C3 helpers build runs, qualification, canary, activation and
publication), no network, no model. Each reader answers only from the host's saved records, only for the capsule
that proposed the artifact, and never creates or changes a file; every other case is the identical not_found.
"""
import contextlib
import hashlib
import importlib
import json
import sqlite3
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from agent_rocko import orchestrator_application_services as services
from agent_rocko import orchestrator_read_actions as read_actions

try:  # AR loads each test file as a top-level module from this directory
    import test_cycle14_c3_skill_activate_publish as c3
except ImportError:  # a run from the source root reaches the same file through the package
    c3 = importlib.import_module("agent_rocko.self_build_tests.test_cycle14_c3_skill_activate_publish")
c2 = c3.c2

readers = importlib.import_module("agent_rocko.skill_host_truth_readers")

OWNER, ART, BASE = c2.OWNER, c2.ART, c2.BASE
SUITE, STATE = "skill_suite_run", "skill_artifact_state"
NOT_FOUND = {"found": False, "status": "not_found"}
READER = NS(coordination_action=None, operation_id=None, mediated_tool_call=False,
            principal=NS(principal_id="capsule/reader", authenticated=True, remote=False))


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _learned_db(packages):
    return Path(packages.learned_artifacts.root) / "learned-artifacts.sqlite3"


def _runs_db(packages):
    return Path(packages.learned_artifacts.root) / "skill-suite-runs.sqlite3"


def _sql(path, sql, parameters=()):
    with contextlib.closing(sqlite3.connect(path)) as db:
        rows = db.execute(sql, parameters).fetchall()
        db.commit()
    return rows


def _suite(packages, run_id="run-1", **change):
    return readers.read_skill_suite_run(
        packages, {"action": SUITE, "capsule_id": OWNER, "run_id": run_id, **change})


def _state(packages, artifact_id=ART, **change):
    return readers.read_skill_artifact_state(
        packages, {"action": STATE, "capsule_id": OWNER, "artifact_id": artifact_id, **change})


def _rewrite_run(packages, mutate, run_id="run-1"):
    """Rewrite the saved run as someone with database access could: canonical bytes and a refreshed record hash."""
    record = json.loads(bytes(_sql(_runs_db(packages), "SELECT record_json FROM skill_suite_runs WHERE run_id=?",
                                   (run_id,))[0][0]))
    mutate(record)
    encoded = _canonical(record)
    _sql(_runs_db(packages), "UPDATE skill_suite_runs SET record_json=?, record_sha256=? WHERE run_id=?",
         (encoded, _sha(encoded), run_id))


_BOUND = {}


def _read_handler(packages):
    """The real orchestrators.read handler; each test supplies its own packages."""
    if not _BOUND:
        import tempfile
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        runtime = mock.MagicMock()
        fabric = runtime.controller.fabric = c2._Fabric(holder.name)
        with contextlib.ExitStack() as stack:
            for name in c2._SIDE_CONSTRUCTORS:
                stack.enter_context(mock.patch("agent_rocko." + name))
            bindings = services.build_orchestrator_application_service_bindings(fabric, workflow_runtime=runtime)
        handlers = {binding.capability_id: binding.handler for binding in bindings}
        _BOUND.update(holder=holder, fabric=fabric, read=handlers["orchestrators.read"])
    fabric = _BOUND["fabric"]
    fabric.skill_packages, fabric.permissions = packages, []
    return _BOUND["read"], fabric


class _Recorded:
    """A real connection that keeps every ATTACH it is asked to run."""

    def __init__(self, connection, log):
        self.connection, self.log = connection, log

    def execute(self, sql, parameters=()):
        if sql.lstrip().upper().startswith("ATTACH"):
            self.log["attach"].append(parameters[0])
        return self.connection.execute(sql, parameters)

    def close(self):
        return self.connection.close()


@contextlib.contextmanager
def recorded_connections():
    log = {"connect": [], "attach": []}
    real = sqlite3.connect

    def connect(target, *args, **kwargs):
        log["connect"].append(target)
        return _Recorded(real(target, *args, **kwargs), log)

    with mock.patch("sqlite3.connect", connect):
        yield log


class Cycle18Tests(unittest.TestCase):
    _root = c2.C2Tests._root
    _suite = c2.C2Tests._suite
    _mod = c2.C2Tests._mod
    _save_run = c2.C2Tests._save_run
    _ready = c2.C2Tests._ready
    _qualify = c2.C2Tests._qualify
    _canary = c2.C2Tests._canary
    _status = c2.C2Tests._status
    _c3 = c3.C3Tests._c3
    _package = c3.C3Tests._package
    _real = c3.C3Tests._real
    _result = c3.C3Tests._result
    _all_pass = c3.C3Tests._all_pass
    _activate = c3.C3Tests._activate
    _publish = c3.C3Tests._publish

    def _published(self):
        root, packages, package, request = self._real()
        self._publish(packages, request)
        return root, packages, package, request["artifact_id"]

    # ---- the actions are listed, read only and not people only
    def test_actions_are_listed_as_ordinary_reads(self):
        for action in (SUITE, STATE):
            self.assertIn(action, read_actions.ORCHESTRATOR_READ_ACTIONS)
            self.assertNotIn(action, read_actions.PEOPLE_ONLY_READ_ACTIONS)
            self.assertIn(action, read_actions.visible_read_actions("capsule/reader"))

    # ---- skill_suite_run
    def test_suite_run_reports_the_saved_run(self):
        root, packages = self._ready()
        found = _suite(packages)
        self.assertIs(found["found"], True)
        self.assertEqual((found["run_id"], found["artifact_id"], found["model_route_ref"]), ("run-1", ART, c2.ROUTE))
        row = _sql(_runs_db(packages), "SELECT record_sha256 FROM skill_suite_runs WHERE run_id='run-1'")[0][0]
        self.assertEqual(found["run_sha256"], row)
        self.assertEqual(found["gate"]["reviewer_id"], "gate-reviewer")
        self.assertEqual(found["gate"]["baseline_artifact_id"], BASE)
        self.assertEqual(found["gate"]["proposer_id"], OWNER)
        self.assertEqual(len(found["gate"]["case_ids"]), len(found["cases"]))
        evaluation = found["evaluation"]
        self.assertEqual(evaluation["case_count"], len(found["cases"]))
        self.assertEqual((evaluation["wins"], evaluation["losses"], evaluation["ties"]),
                         (evaluation["case_count"], 0, 0))
        self.assertIs(evaluation["passed"], True)
        self.assertIs(evaluation["independent_review_applied"], False)
        self.assertTrue(all(item["candidate_passed"] and not item["baseline_passed"] for item in found["cases"]))
        self.assertEqual(_suite(packages, artifact_id=ART), found)

    def test_suite_run_reports_a_failing_run_as_not_passed(self):
        root, packages = self._ready(passing=False)
        evaluation = _suite(packages)["evaluation"]
        self.assertIs(evaluation["passed"], False)
        self.assertEqual(evaluation["wins"], 0)

    def test_suite_run_is_scoped_to_the_proposing_capsule(self):
        root, packages = self._ready()
        self.assertEqual(_suite(packages, capsule_id="someone-else"), NOT_FOUND)
        self.assertEqual(_suite(packages, run_id="no-such-run"), NOT_FOUND)
        self.assertEqual(_suite(packages, artifact_id=c2.OTHER), NOT_FOUND)
        # the same answer whether the run is missing or only belongs to someone else
        self.assertEqual(_suite(packages, capsule_id="someone-else"), _suite(packages, run_id="no-such-run"))

    def test_suite_run_rejects_unknown_fields_and_bad_identifiers(self):
        root, packages = self._ready()
        with self.assertRaises(ValueError):
            _suite(packages, stray=1)
        with self.assertRaises(ValueError):
            _suite(packages, run_id="bad id")
        with self.assertRaises(ValueError):
            _suite(packages, capsule_id="")
        with self.assertRaises(ValueError):
            _suite(packages, artifact_id="x" * 300)

    def test_suite_run_missing_store_is_not_found_and_never_created(self):
        root = self._root()
        packages = NS(root=Path(root) / "skills" / "packages", operation_log=None,
                      learned_artifacts=NS(root=Path(root) / "learning"))
        self.assertEqual(_suite(packages), NOT_FOUND)
        self.assertEqual(_state(packages), NOT_FOUND)
        self.assertEqual(list(Path(root).iterdir()), [])

    def test_suite_run_tampered_records_are_not_found(self):
        def flip_case(record):
            record["candidate"][0]["accepted"] = not record["candidate"][0]["accepted"]

        def swap_results(record):
            record["baseline"], record["candidate"] = record["candidate"], record["baseline"]

        def schema(record):
            record["schema_version"] = 2

        def gate_case_ids(record):
            record["gate"]["case_ids"] = record["gate"]["case_ids"][:-1]

        for name, mutate in (("flip", flip_case), ("swap", swap_results), ("schema", schema),
                             ("gate", gate_case_ids)):
            with self.subTest(name):
                root, packages = self._ready()
                self.assertIs(_suite(packages)["found"], True)
                _rewrite_run(packages, mutate)  # canonical bytes with a refreshed record hash
                self.assertEqual(_suite(packages), NOT_FOUND)

    def test_suite_run_swapped_results_with_swapped_manifests_are_not_found(self):
        root, packages = self._ready()

        def swap_results(record):
            record["baseline"], record["candidate"] = record["candidate"], record["baseline"]

        _rewrite_run(packages, swap_results)
        _sql(_runs_db(packages), "UPDATE skill_suite_runs SET baseline_results_sha256=candidate_results_sha256, "
                                 "candidate_results_sha256=baseline_results_sha256")
        self.assertEqual(_suite(packages), NOT_FOUND)

    def test_suite_run_wrong_manifest_gate_or_record_hash_is_not_found(self):
        for column in ("gate_sha256", "baseline_results_sha256", "candidate_results_sha256", "record_sha256"):
            with self.subTest(column):
                root, packages = self._ready()
                _sql(_runs_db(packages), f"UPDATE skill_suite_runs SET {column}=?", ("0" * 64,))
                self.assertEqual(_suite(packages), NOT_FOUND)

    def test_suite_run_wrong_storage_types_are_not_found(self):
        root, packages = self._ready()
        _sql(_runs_db(packages), "UPDATE skill_suite_runs SET record_json=CAST(record_json AS TEXT)")
        self.assertEqual(_suite(packages), NOT_FOUND)
        root, packages = self._ready()
        _sql(_runs_db(packages), "UPDATE skill_suite_runs SET gate_sha256=CAST(gate_sha256 AS BLOB)")
        self.assertEqual(_suite(packages), NOT_FOUND)

    # ---- skill_artifact_state
    def test_state_of_a_shadow_candidate(self):
        root, packages = self._ready()
        before = c2._tree(root)
        state = _state(packages)
        self.assertEqual(c2._tree(root), before)
        self.assertEqual((state["found"], state["artifact_id"], state["status"]), (True, ART, "shadow"))
        self.assertEqual((state["baseline_artifact_id"], state["proposer_id"]), (BASE, OWNER))
        self.assertEqual(state["content_sha256"], packages.learned_artifacts.state(ART).candidate.content_sha256)
        self.assertEqual((state["qualification"], state["current_publication"]), (None, None))
        self.assertEqual(state["canary"]["assignments"], [])

    def test_state_is_scoped_and_strict(self):
        root, packages = self._ready()
        self.assertEqual(_state(packages, capsule_id="someone-else"), NOT_FOUND)
        self.assertEqual(_state(packages, artifact_id="skill.demo.missing"), NOT_FOUND)
        self.assertEqual(_state(packages, capsule_id="someone-else"), _state(packages, artifact_id="skill.demo.missing"))
        with self.assertRaises(ValueError):
            _state(packages, stray=1)
        with self.assertRaises(ValueError):
            _state(packages, artifact_id="bad id")

    def test_qualification_passes_only_when_the_record_names_the_outcome(self):
        root, packages = self._ready()
        self._qualify(packages)
        state = _state(packages)
        outcome_sha = _sql(_learned_db(packages), "SELECT outcome_sha256 FROM learned_evaluations")[0][0]
        self.assertEqual(state["status"], "qualified")
        self.assertEqual(state["evaluation_sha256"], outcome_sha)
        qualification = state["qualification"]
        self.assertEqual((qualification["bound"], qualification["passed"]), (True, True))
        self.assertEqual((qualification["outcome_sha256"], qualification["reviewer_id"]), (outcome_sha, "gate-reviewer"))
        self.assertTrue(qualification["evaluation"]["passed"])
        # F4: an evaluation hash that does not equal the stored outcome hash is never a pass
        _sql(_learned_db(packages), "UPDATE learned_artifacts SET evaluation_sha256=? WHERE artifact_id=?",
             ("f" * 64, ART))
        qualification = _state(packages)["qualification"]
        self.assertEqual((qualification["bound"], qualification["passed"]), (False, False))
        _sql(_learned_db(packages), "UPDATE learned_artifacts SET evaluation_sha256=NULL WHERE artifact_id=?", (ART,))
        qualification = _state(packages)["qualification"]
        self.assertEqual((qualification["bound"], qualification["passed"]), (False, False))

    def test_tampered_evaluation_evidence_is_never_a_pass(self):
        root, packages = self._ready()
        self._qualify(packages)
        _sql(_learned_db(packages), "UPDATE learned_evaluations SET outcome_json=outcome_json || x'20'")
        self.assertEqual(_state(packages), NOT_FOUND)

    def test_canary_assignments_report_pass_and_fail_with_evidence(self):
        root, packages = self._ready()
        self._qualify(packages)
        self._canary(packages)
        canary = _state(packages)["canary"]
        self.assertEqual([item["assignment_id"] for item in canary["assignments"]], c2.ASSIGN)
        self.assertEqual((canary["pending"], canary["passed"], canary["failed"]), (3, 0, 0))
        self._c3().record_canary_result(packages, capsule_id=OWNER, artifact_id=ART, assignment_id=c2.ASSIGN[0],
                                        passed=True, evidence_sha256=c3.EVIDENCE[0])
        self._c3().record_canary_result(packages, capsule_id=OWNER, artifact_id=ART, assignment_id=c2.ASSIGN[1],
                                        passed=False, evidence_sha256=c3.EVIDENCE[1])
        state = _state(packages)
        canary = state["canary"]
        self.assertEqual((canary["pending"], canary["passed"], canary["failed"]), (1, 1, 1))
        first = canary["assignments"][0]
        self.assertEqual((first["status"], first["passed"], first["evidence_sha256"]), ("passed", True, c3.EVIDENCE[0]))
        second = canary["assignments"][1]
        self.assertEqual((second["status"], second["failed"], second["evidence_sha256"]), ("failed", True, c3.EVIDENCE[1]))
        self.assertIsNone(canary["assignments"][2]["evidence_sha256"])
        self.assertIsNone(state["current_publication"])

    def test_status_must_be_a_known_learned_artifact_status(self):
        root, packages = self._ready()
        for status in ("inactive", "rolled_back", "rejected", "qualified", "canary"):
            with self.subTest(status):
                _sql(_learned_db(packages), "UPDATE learned_artifacts SET status=? WHERE artifact_id=?", (status, ART))
                state = _state(packages)
                self.assertEqual((state["found"], state["status"]), (True, status))
                self.assertIsNone(state["current_publication"])
        for status in ("bogus", "ACTIVE", "active\x00", "é" * 20):
            with self.subTest(status):
                _sql(_learned_db(packages), "UPDATE learned_artifacts SET status=? WHERE artifact_id=?", (status, ART))
                self.assertEqual(_state(packages), NOT_FOUND)

    def test_wrong_storage_types_are_not_found(self):
        for update in ("UPDATE learned_artifacts SET candidate_json=CAST(candidate_json AS TEXT)",
                       "UPDATE learned_artifacts SET status=CAST(status AS BLOB)",
                       "UPDATE learned_artifacts SET evaluation_sha256=x'" + ("ab" * 32) + "'",
                       "UPDATE learned_artifacts SET artifact_type=7"):
            with self.subTest(update):
                root, packages = self._ready()
                self.assertIs(_state(packages)["found"], True)
                _sql(_learned_db(packages), update)
                self.assertEqual(_state(packages), NOT_FOUND)

    def test_a_candidate_record_for_another_artifact_is_not_found(self):
        root, packages = self._ready()
        _sql(_learned_db(packages), "UPDATE learned_artifacts SET scope_id='elsewhere' WHERE artifact_id=?", (ART,))
        self.assertEqual(_state(packages), NOT_FOUND)

    def test_wal_databases_are_refused_before_any_connection(self):
        root, packages = self._ready()
        with contextlib.closing(sqlite3.connect(_learned_db(packages))) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        for path in (Path(str(_learned_db(packages)) + "-wal"), Path(str(_learned_db(packages)) + "-shm")):
            path.unlink(missing_ok=True)
        with open(_learned_db(packages), "rb") as stream:
            header = stream.read(100)
        self.assertEqual((header[18], header[19]), (2, 2))
        with mock.patch("sqlite3.connect", side_effect=AssertionError("connected")) as connect:
            self.assertEqual(_state(packages), NOT_FOUND)
            self.assertEqual(_suite(packages), NOT_FOUND)
        connect.assert_not_called()

    def test_existing_wal_or_shm_files_are_refused_before_any_connection(self):
        for suffix in ("-wal", "-shm"):
            with self.subTest(suffix):
                root, packages = self._ready()
                Path(str(_learned_db(packages)) + suffix).write_bytes(b"")
                with mock.patch("sqlite3.connect", side_effect=AssertionError("connected")) as connect:
                    self.assertEqual(_state(packages), NOT_FOUND)
                connect.assert_not_called()
        root, packages = self._ready()
        Path(str(_runs_db(packages)) + "-wal").write_bytes(b"")
        with mock.patch("sqlite3.connect", side_effect=AssertionError("connected")) as connect:
            self.assertEqual(_suite(packages), NOT_FOUND)
        connect.assert_not_called()

    # ---- current_publication (F6 and F7)
    def test_published_active_skill_reports_its_publication(self):
        root, packages, package, artifact_id = self._published()
        before = c2._tree(root)
        state = _state(packages, artifact_id)
        self.assertEqual(c2._tree(root), before)
        self.assertEqual(state["status"], "active")
        publication = state["current_publication"]
        self.assertIsNotNone(publication)
        row = _sql(packages.database_path,
                   "SELECT package_id,skill_name,review_sha256,skill_sha256 FROM published_skills")[0]
        self.assertEqual((publication["package_id"], publication["skill_name"], publication["review_sha256"],
                          publication["skill_sha256"]), tuple(row))
        self.assertEqual((publication["package_id"], publication["skill_name"]), (package.package_id, c3.NAME))
        self.assertEqual(set(publication), {"package_id", "skill_name", "review_sha256", "skill_sha256"})
        self.assertEqual(state["canary"]["passed"], 3)
        self.assertEqual(state["qualification"]["passed"], True)

    def test_active_skill_without_a_published_row_has_no_publication(self):
        root, packages, package, request = self._real()
        state = _state(packages, request["artifact_id"])
        self.assertEqual(state["status"], "active")
        self.assertEqual(_sql(packages.database_path, "SELECT count(*) FROM published_skills"), [(0,)])
        self.assertIsNone(state["current_publication"])
        # and with no package database at all
        packages.database_path.unlink()
        state = _state(packages, request["artifact_id"])
        self.assertEqual((state["found"], state["status"], state["current_publication"]), (True, "active", None))
        self.assertFalse(packages.database_path.exists())

    def test_publication_row_is_not_enough_after_rollback_or_supersession(self):
        root, packages, package, artifact_id = self._published()
        learned_db = _learned_db(packages)
        self.assertIsNotNone(_state(packages, artifact_id)["current_publication"])
        # superseded: the pointer names another artifact while the row is retained
        _sql(learned_db, "UPDATE learned_active_artifacts SET artifact_id=? WHERE scope_id=?", ("skill.other.x", c3.NAME))
        self.assertIsNone(_state(packages, artifact_id)["current_publication"])
        _sql(learned_db, "UPDATE learned_active_artifacts SET artifact_id=? WHERE scope_id=?", (artifact_id, c3.NAME))
        self.assertIsNotNone(_state(packages, artifact_id)["current_publication"])
        # rolled back: the row is retained, the status is no longer active
        for status in ("rolled_back", "inactive"):
            _sql(learned_db, "UPDATE learned_artifacts SET status=? WHERE artifact_id=?", (status, artifact_id))
            state = _state(packages, artifact_id)
            self.assertEqual((state["found"], state["status"], state["current_publication"]), (True, status, None))
        self.assertEqual(_sql(packages.database_path, "SELECT count(*) FROM published_skills"), [(1,)])
        # pointer removed, status still active
        _sql(learned_db, "UPDATE learned_artifacts SET status='active' WHERE artifact_id=?", (artifact_id,))
        _sql(learned_db, "DELETE FROM learned_active_artifacts WHERE scope_id=?", (c3.NAME,))
        self.assertIsNone(_state(packages, artifact_id)["current_publication"])

    def test_tampered_publication_rows_report_no_publication(self):
        def refreshed_skill(db):
            skill = json.loads(bytes(db.execute("SELECT skill_json FROM published_skills").fetchone()[0]))
            skill["skill_id"] = "another-skill"
            encoded = _canonical(skill)
            db.execute("UPDATE published_skills SET skill_json=?, skill_sha256=?", (encoded, _sha(encoded)))

        def refreshed_review(db):
            review = json.loads(bytes(db.execute("SELECT review_json FROM published_skills").fetchone()[0]))
            review["learned_artifact_id"] = "skill.other.x"
            encoded = _canonical(review)
            db.execute("UPDATE published_skills SET review_json=?, review_sha256=?", (encoded, _sha(encoded)))

        cases = {
            "review bytes": lambda db: db.execute("UPDATE published_skills SET review_json=review_json || x'20'"),
            "skill bytes": lambda db: db.execute("UPDATE published_skills SET skill_json=skill_json || x'20'"),
            "review hash": lambda db: db.execute("UPDATE published_skills SET review_sha256=?", ("0" * 64,)),
            "skill hash": lambda db: db.execute("UPDATE published_skills SET skill_sha256=?", ("0" * 64,)),
            "skill id": refreshed_skill,
            "review artifact": refreshed_review,
            "skill name": lambda db: db.execute("UPDATE published_skills SET skill_name='another-skill'"),
            "artifact": lambda db: db.execute("UPDATE published_skills SET learned_artifact_id='skill.other.x'"),
            "review as text": lambda db: db.execute("UPDATE published_skills SET review_json=CAST(review_json AS TEXT)"),
        }
        for name, tamper in cases.items():
            with self.subTest(name):
                root, packages, package, artifact_id = self._published()
                with contextlib.closing(sqlite3.connect(packages.database_path)) as db:
                    tamper(db)
                    db.commit()
                state = _state(packages, artifact_id)
                self.assertEqual((state["found"], state["status"], state["current_publication"]), (True, "active", None))

    # ---- orchestrators.read dispatch (F1 and F8)
    def test_dispatch_refuses_a_caller_without_read_content_before_storage(self):
        root, packages, package, artifact_id = self._published()
        read, fabric = _read_handler(packages)
        requests = ({"action": STATE, "capsule_id": OWNER, "artifact_id": artifact_id},
                    {"action": SUITE, "capsule_id": OWNER, "run_id": "run-1"})
        for request in requests:
            with self.subTest(request["action"]):
                with mock.patch.object(fabric, "require_capsule_permission",
                                       side_effect=PermissionError("no read_content")) as permission:
                    with mock.patch("sqlite3.connect", side_effect=AssertionError("storage was touched")) as connect:
                        with self.assertRaises(Exception) as refused:
                            read(READER, request)
                self.assertNotIsInstance(refused.exception, AssertionError)
                connect.assert_not_called()
                permission.assert_called_once()
                self.assertEqual(permission.call_args.kwargs["permission"], "read_content")
                self.assertEqual(permission.call_args.kwargs["capsule_id"], OWNER)

    def test_dispatch_rejects_unknown_fields_before_storage(self):
        root, packages, package, artifact_id = self._published()
        read, fabric = _read_handler(packages)
        with mock.patch("sqlite3.connect", side_effect=AssertionError("storage was touched")) as connect:
            for request in ({"action": STATE, "capsule_id": OWNER, "artifact_id": artifact_id, "stray": 1},
                            {"action": SUITE, "capsule_id": OWNER, "run_id": "run-1", "stray": 1}):
                with self.assertRaises(Exception):
                    read(READER, request)
        connect.assert_not_called()

    def test_permitted_state_dispatch_uses_read_only_file_uris_and_a_real_publication(self):
        root, packages, package, artifact_id = self._published()
        read, fabric = _read_handler(packages)
        before = c2._tree(root)
        with recorded_connections() as log:
            state = read(READER, {"action": STATE, "capsule_id": OWNER, "artifact_id": artifact_id})
        self.assertEqual(c2._tree(root), before)
        self.assertEqual(fabric.permissions, [("capsule/reader", OWNER, "read_content")])
        self.assertIs(state["found"], True)
        publication = state["current_publication"]
        self.assertIsNotNone(publication)
        self.assertEqual(publication["package_id"], package.package_id)
        self.assertEqual(len(log["connect"]), 1)
        self.assertEqual(len(log["attach"]), 1)
        for target in log["connect"] + log["attach"]:
            self.assertTrue(target.startswith("file:"), target)
            self.assertTrue(target.endswith("?mode=ro"), target)
        self.assertIn("learned-artifacts.sqlite3", log["connect"][0])
        self.assertIn("skill-packages.sqlite3", log["attach"][0])

    def test_permitted_suite_run_dispatch_uses_read_only_file_uris(self):
        root, packages, package, artifact_id = self._published()
        read, fabric = _read_handler(packages)
        before = c2._tree(root)
        with recorded_connections() as log:
            found = read(READER, {"action": SUITE, "capsule_id": OWNER, "run_id": "run-1"})
        self.assertEqual(c2._tree(root), before)
        self.assertEqual((found["found"], found["artifact_id"]), (True, artifact_id))
        self.assertEqual(len(log["connect"]), 1)
        self.assertEqual(len(log["attach"]), 1)
        for target in log["connect"] + log["attach"]:
            self.assertTrue(target.startswith("file:") and target.endswith("?mode=ro"), target)
        self.assertIn("skill-suite-runs.sqlite3", log["connect"][0])
        self.assertIn("learned-artifacts.sqlite3", log["attach"][0])

    def test_dispatch_answers_not_found_for_another_capsule(self):
        root, packages, package, artifact_id = self._published()
        read, fabric = _read_handler(packages)
        self.assertEqual(read(READER, {"action": STATE, "capsule_id": "someone-else", "artifact_id": artifact_id}),
                         NOT_FOUND)
        self.assertEqual(read(READER, {"action": SUITE, "capsule_id": "someone-else", "run_id": "run-1"}), NOT_FOUND)


# ---- plain functions (no fixtures) -------------------------------------------------------------------------

def test_reader_actions_are_registered_and_read_only():
    names = {action.name: action for action in read_actions.READ_ACTIONS}
    for name in (SUITE, STATE):
        assert name in names and not names[name].people_only
        assert name in read_actions.READ_ACTION_SUMMARIES


def test_sql_bounds_are_byte_safe_for_each_storage_type():
    with contextlib.closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, c)")
        values = ["abc", "é" * 3, b"ab", "a\x00b", "", b"x" * 10, "x" * 6]
        for value in values:
            db.execute("INSERT INTO t(c) VALUES (?)", (value,))
        text = [row[0] for row in db.execute(f"SELECT {readers._text_sql('c', 5)} FROM t ORDER BY id")]
        blob = [row[0] for row in db.execute(f"SELECT {readers._blob_sql('c', 5)} FROM t ORDER BY id")]
    # text: right type, 1..5 BYTES (the multibyte value is 3 characters but 6 bytes), empty and wrong types excluded
    assert text[0] == "abc" and text[1] is None and text[2] is None and text[4] is None
    assert text[5] is None and text[6] is None
    # an embedded NUL survives the SQL bound but never the reader's identifier check
    assert text[3] == "a\x00b"
    try:
        readers._text(text[3], readers._ID)
    except readers._Unavailable:
        pass
    else:
        raise AssertionError("an embedded NUL was accepted")
    # blob: right type, 1..5 bytes
    assert blob[2] == b"ab" and blob[0] is None and blob[1] is None and blob[5] is None and blob[4] is None


def test_requests_reject_unknown_fields_before_storage():
    packages = mock.Mock()
    with mock.patch("sqlite3.connect", side_effect=AssertionError("storage was touched")):
        for call, request in ((readers.read_skill_suite_run, {"action": SUITE, "capsule_id": "a", "run_id": "r", "x": 1}),
                              (readers.read_skill_artifact_state,
                               {"action": STATE, "capsule_id": "a", "artifact_id": "b", "x": 1}),
                              (readers.read_skill_artifact_state, {"action": STATE, "capsule_id": "a"})):
            try:
                call(packages, request)
            except ValueError:
                continue
            raise AssertionError("an invalid request reached storage")
    assert packages.mock_calls == []


def test_uris_are_read_only_file_uris():
    uri = readers._uri(Path("/tmp/some dir/a.sqlite3"))
    assert uri.startswith("file:/tmp/some%20dir/") and uri.endswith("a.sqlite3?mode=ro")
