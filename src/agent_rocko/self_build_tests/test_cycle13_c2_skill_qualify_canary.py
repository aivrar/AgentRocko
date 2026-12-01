"""C2: the person's qualify_skill_candidate and begin_skill_canary actions.

Everything runs in temporary directories with real stores and no network. On code without C2 each test fails
with a message that starts with 'gap:'.
"""
import contextlib
import hashlib
import importlib
import inspect
import itertools
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from agent_rocko import learned_artifact_authority as laa
from agent_rocko import orchestrator_application_services as services
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.historical_failure_curriculum import HistoricalFailureCase, HistoricalFailureCurriculum

QUALIFY, CANARY = "qualify_skill_candidate", "begin_skill_canary"
OWNER, BASE, ART, OTHER, ROUTE = "rocko", "skill.demo.base", "skill.demo.cand", "skill.other.cand", "model-route:cli/t"
DEV, DEV2, HELD = "workflow/dev-1", "workflow/dev-2", "workflow/held-1"
ASSIGN = ["assign-1", "assign-2", "assign-3"]
Q_REQUEST = {"capsule_id": OWNER, "artifact_id": ART, "run_id": "run-1", "failure_case_ids": [DEV]}
C_REQUEST = {"capsule_id": OWNER, "artifact_id": ART, "assignment_ids": ASSIGN}
VALUES = {"string": "a", "integer": 1, "number": 1.5, "boolean": True}
PERSON = NS(coordination_action=None, operation_id=None, mediated_tool_call=False,
            principal=NS(principal_id="gate-reviewer", authenticated=True, remote=False))
MODEL = NS(coordination_action=None, operation_id=None, mediated_tool_call=True,
           principal=NS(principal_id="user", authenticated=True, remote=False))
AGENT = NS(coordination_action=None, operation_id=None, mediated_tool_call=False,
           principal=NS(principal_id="capsule/rocko", authenticated=True, remote=False))
OPERATION = NS(coordination_action=None, operation_id="operation-1", mediated_tool_call=False,
               principal=NS(principal_id="user", authenticated=True, remote=False))
_SIDE_CONSTRUCTORS = (
    "follow_up_suggestions.FollowUpSuggestions",
    "task_build_authorization.TaskBuildAuthorization",
    "task_workspace_authorization.TaskWorkspaceAuthorization",
    "task_execution_authorization.TaskExecutionAuthorization",
    "application_source_update.ApplicationSourceUpdates",
    "application_restart.ApplicationRestart",
    "chat_approval_answer.ApprovalAnswerSweep",
    "agent_profiles.AgentProfiles",
)


class _Fabric(services.OrchestratorFabric):
    master_capsule_id = "rocko"

    def __init__(self, root):
        self.state_root = Path(root)
        self.chat_backups = None
        self.skill_packages = NS(root=Path(root) / "skills" / "packages", operation_log=None)
        self.model_route_execution_resolver = None
        self.permissions = []

    def require_orchestrator_management_authority(self, **_):
        return None

    def require_capsule_permission(self, *, principal_id, capsule_id, permission):
        self.permissions.append((principal_id, capsule_id, permission))


_BOUND = {}


def _manage(packages):
    """The real manage handler, built once; each test supplies its own packages."""
    if not _BOUND:
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        runtime = mock.MagicMock()
        fabric = runtime.controller.fabric = _Fabric(holder.name)
        with contextlib.ExitStack() as stack:
            for name in _SIDE_CONSTRUCTORS:
                stack.enter_context(mock.patch("agent_rocko." + name))
            bindings = services.build_orchestrator_application_service_bindings(fabric, workflow_runtime=runtime)
        handlers = {binding.capability_id: binding.handler for binding in bindings}
        _BOUND.update(holder=holder, fabric=fabric, manage=handlers["orchestrators.manage"])
    fabric = _BOUND["fabric"]
    fabric.skill_packages, fabric.permissions = packages, []
    return _BOUND["manage"], fabric


def _tree(root):
    """Every file under the state root with the hash of its bytes."""
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(Path(root).rglob("*")) if path.is_file()}


def _stub_review(function, packages, run_id="run-1"):
    """C5: bind a stub saved, approved review of the run's gate reviewer, as test_cycle16 does. The review
    keywords are passed only when `function` accepts them, so code without C5 sees its old call."""
    if "review_reader" not in inspect.signature(function).parameters:
        return {}
    if not (Path(packages.learned_artifacts.root) / "skill-suite-runs.sqlite3").exists():
        return {}
    run = importlib.import_module("agent_rocko.skill_suite_runs").SkillSuiteRunStore(
        packages.learned_artifacts.root).load(run_id)
    if run is None:
        return {}
    digest = hashlib.sha256(json.dumps(run.as_dict(), ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":")).encode("utf-8")).hexdigest()
    record = {"role": "reviewer", "capsule_id": run.gate.reviewer_id, "verdict": "approved",
              "summary": "approve-qualify:" + digest, "summary_verified": True}
    return {"review_operation_id": "op-1", "review_workload_id": "w-1", "review_reader": lambda *ref: record}


@contextlib.contextmanager
def stub_saved_review(packages, run_id="run-1"):
    """C5: yield the request fields naming a saved review, with the host's reader replaced by the stub."""
    try:
        binding = importlib.import_module("agent_rocko.skill_review_binding")
    except ImportError:  # code without C5 takes the old request
        yield {}
        return
    kwargs = _stub_review(importlib.import_module("agent_rocko.skill_qualification").qualify_candidate,
                          packages, run_id)
    with mock.patch.object(binding, "read_saved_review", lambda fabric, principal, *ref: kwargs["review_reader"](*ref)):
        yield {name: kwargs[name] for name in ("review_operation_id", "review_workload_id")} if kwargs else {}


def _skill(name):
    return json.dumps({"instructions": "Reply with one raw JSON object.", "skill_name": name}).encode("utf-8")


def _packages(root):
    """Real stores: an active baseline, the shadow candidate, and a second owner's shadow in another scope."""
    learned = laa.LearnedArtifactAuthority(root)
    common = {"artifact_type": "skill", "version": 1, "provenance_sha256": ("a" * 64,), "created_at_ns": 1}
    learned.propose(artifact_id=BASE, scope_id="demo", content=_skill("base"), proposer_id=OWNER,
                    baseline_artifact_id=None, **common)
    learned.bootstrap_active(BASE, observed_at_ns=2)
    learned.propose(artifact_id=ART, scope_id="demo", content=_skill("demo"), proposer_id=OWNER,
                    baseline_artifact_id=BASE, **common)
    learned.propose(artifact_id=OTHER, scope_id="demo", content=_skill("other"), proposer_id=OWNER,
                    baseline_artifact_id=BASE, **common)
    return NS(root=Path(root) / "skills" / "packages", operation_log=None, learned_artifacts=learned)


def _admit(root, case_id, split):
    fixture = json.dumps({"case": case_id}).encode("utf-8")
    seed = hashlib.sha256(case_id.encode("utf-8")).hexdigest()
    HistoricalFailureCurriculum(root).admit(HistoricalFailureCase(
        schema_version=1, case_id=case_id, split=split, source_trajectory_sha256=seed,
        failure_evidence_sha256=(hashlib.sha256(seed.encode("utf-8")).hexdigest(),), repair_evidence_sha256=None,
        replay_fixture_sha256=hashlib.sha256(fixture).hexdigest(), created_at_ns=3), fixture)


def _replay_rows(root):
    database = Path(root) / "learning" / "failures" / "curriculum.sqlite3"
    if not database.is_file():
        return []
    with contextlib.closing(sqlite3.connect(database)) as db:
        return [json.loads(bytes(row[0])) for row in
                db.execute("SELECT replay_json FROM failure_replays ORDER BY case_id, replay_id")]


class C2Tests(unittest.TestCase):
    def _mod(self):
        try:
            return importlib.import_module("agent_rocko.skill_qualification")
        except ImportError as error:
            self.fail(f"gap: skill_qualification is missing ({error})")

    def _suite(self):
        try:
            return (importlib.import_module("agent_rocko.skill_suite_runs"),
                    importlib.import_module("agent_rocko.skill_suite_evaluator"))
        except ImportError as error:
            self.fail(f"gap: the skill suite modules are missing ({error})")

    def _root(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        return Path(holder.name)

    def _save_run(self, packages, run_id="run-1", *, artifact_id=ART, passing=True, reviewer_id="gate-reviewer"):
        """Insert one saved run through the store, made by a fake runner; no model is called."""
        runs, ev = self._suite()
        learned = packages.learned_artifacts
        candidate = learned.state(artifact_id).candidate
        gate = runs.build_gate(candidate, run_id=run_id, reviewer_id=reviewer_id, created_at_ns=5)
        by_prompt = {ev.case_prompt(case): case["fields"] for case in ev.STRICT_JSON_CASES}

        def runner(prompt, skill_text):
            text = "Sure! Here you go."
            if skill_text is not None and passing:
                text = json.dumps({key: VALUES[kind] for key, kind in by_prompt[prompt]})
            return ev.RunObservation(text, 1500, 0, 0)

        ticks = itertools.count(10)
        baseline, results = ev.run_paired_suite(gate, ev.STRICT_JSON_CASES, runner, skill_text="SKILL",
                                                clock_ns=lambda: next(ticks))
        run = runs.SkillSuiteRun(run_id, artifact_id, ROUTE, candidate.content_sha256, gate, baseline, results, 5)
        runs.SkillSuiteRunStore(learned.root).insert(run)
        return run

    def _ready(self, *, passing=True):
        """A state root with the candidate, one saved run and the admitted failure cases."""
        root = self._root()
        packages = _packages(root)
        self._save_run(packages, passing=passing)
        for case_id, split in ((DEV, "development"), (DEV2, "development"), (HELD, "held_out")):
            _admit(root, case_id, split)
        return root, packages

    def _qualify(self, packages, **change):
        values = {**Q_REQUEST, "reviewer_id": "gate-reviewer", **change}
        function = self._mod().qualify_candidate
        if "reviewer_id" not in change and "review_reader" not in change:  # a caller named on purpose has none
            values.update(_stub_review(function, packages, values["run_id"]))
        return function(packages, **values)

    def _canary(self, packages, **change):
        return self._mod().begin_canary(packages, **{**C_REQUEST, **change})

    def _status(self, packages, artifact_id=ART):
        return packages.learned_artifacts.state(artifact_id).status

    def _refused_early(self, action, request, **change):
        """A person's malformed request is refused before the permission check and before any storage use."""
        packages = mock.Mock()
        manage, fabric = _manage(packages)
        payload = {key: value for key, value in {"action": action, **request, **change}.items() if value is not None}
        with self.assertRaises(ApplicationServiceError, msg=str(change)) as refused:
            manage(PERSON, payload)
        self.assertEqual(refused.exception.code, "orchestrators.manage.invalid_request", str(change))
        self.assertEqual((packages.mock_calls, fabric.permissions), ([], []), str(change))
        self.assertEqual(list(fabric.state_root.iterdir()), [], str(change))

    # who may call
    def test_actions_are_person_only_and_hidden_from_models(self):
        self._mod()
        for action in (QUALIFY, CANARY):
            self.assertIn(action, services.ORCHESTRATOR_MANAGEMENT_ACTIONS)
            self.assertIn(action, services._PERSON_ONLY_MANAGEMENT_ACTIONS)
            self.assertIn(action, services._discoverable_actions(PERSON))
            for caller in (MODEL, AGENT, OPERATION):
                self.assertNotIn(action, services._discoverable_actions(caller))

    def test_model_and_agent_calls_are_refused_before_anything_runs(self):
        self._mod()
        for action, request in ((QUALIFY, Q_REQUEST), (CANARY, C_REQUEST)):
            for caller in (MODEL, AGENT, OPERATION):
                packages = mock.Mock()
                manage, fabric = _manage(packages)
                with self.assertRaises(ApplicationServiceError) as refused:
                    manage(caller, {"action": action, **request})
                self.assertEqual(refused.exception.code, "orchestrators.manage.permission_denied")
                self.assertEqual((packages.mock_calls, fabric.permissions), ([], []))

    # malformed requests
    def test_bad_qualify_requests_are_refused_before_permission_or_disk(self):
        self._mod()
        for change in ({"capsule_id": "bad id"}, {"capsule_id": None}, {"artifact_id": "../x y"},
                       {"artifact_id": 7}, {"run_id": "run/1"}, {"run_id": "r" * 129}, {"run_id": None},
                       {"failure_case_ids": None}, {"failure_case_ids": []}, {"failure_case_ids": DEV},
                       {"failure_case_ids": [DEV, DEV]}, {"failure_case_ids": [DEV, "bad id"]},
                       {"failure_case_ids": [DEV, 3]}, {"failure_case_ids": {"a": 1}},
                       {"failure_case_ids": [f"case-{n}" for n in range(33)]},
                       {"model_route_ref": ROUTE}, {"limit": 5}, {"assignment_ids": ASSIGN}):
            self._refused_early(QUALIFY, Q_REQUEST, **change)

    def test_bad_canary_requests_are_refused_before_permission_or_disk(self):
        self._mod()
        for change in ({"capsule_id": "bad id"}, {"artifact_id": None}, {"artifact_id": "a b"},
                       {"assignment_ids": None}, {"assignment_ids": []}, {"assignment_ids": ASSIGN[:2]},
                       {"assignment_ids": "assign-1"}, {"assignment_ids": ASSIGN + ["assign-1"]},
                       {"assignment_ids": ["assign-1", "assign-2", "bad id"]},
                       {"assignment_ids": ["assign-1", "assign-2", 3]},
                       {"assignment_ids": [f"assign-{n}" for n in range(257)]},
                       {"run_id": "run-1"}, {"limit": 5}, {"failure_case_ids": [DEV]}):
            self._refused_early(CANARY, C_REQUEST, **change)

    def test_assignment_bounds_follow_the_authority(self):
        module = self._mod()
        low, high = laa.MIN_CANARY_ASSIGNMENTS, laa.MAX_CANARY_ASSIGNMENTS
        for count in (low, high):
            ids = [f"assign-{n}" for n in range(count)]
            self.assertEqual(len(module.validate_canary_request({**C_REQUEST, "assignment_ids": ids})
                                 ["assignment_ids"]), count)
        for count in (low - 1, high + 1):
            with self.assertRaises(ValueError):
                module.validate_canary_request({**C_REQUEST, "assignment_ids": [f"a-{n}" for n in range(count)]})

    # qualify: refusals
    def test_missing_run_is_refused_and_creates_no_store(self):
        self._mod()
        root = self._root()
        packages = _packages(root)
        _admit(root, DEV, "development")
        before = _tree(root)
        with self.assertRaisesRegex(ValueError, "No saved skill suite run"):
            self._qualify(packages)
        self.assertEqual(_tree(root), before)
        self.assertFalse((root / "learning" / "skill-suite-runs.sqlite3").exists())
        self._save_run(packages, "run-other")
        before = _tree(root)
        with self.assertRaisesRegex(ValueError, "No saved skill suite run"):
            self._qualify(packages)
        self.assertEqual((_tree(root), self._status(packages)), (before, "shadow"))

    def test_unknown_or_foreign_artifact_is_refused(self):
        self._mod()
        root, packages = self._ready()
        before = _tree(root)
        for change in ({"artifact_id": "skill.demo.unknown"}, {"capsule_id": "someone-else"},
                       {"artifact_id": BASE, "capsule_id": "someone-else"}):
            with self.assertRaisesRegex(ValueError, "Skill candidate is not available"):
                self._qualify(packages, **change)
            with self.assertRaisesRegex(ValueError, "Skill candidate is not available"):
                self._canary(packages, **change)
        self.assertEqual(_tree(root), before)

    def test_run_of_another_artifact_is_refused(self):
        self._mod()
        root, packages = self._ready()
        before = _tree(root)
        with self.assertRaisesRegex(ValueError, "different skill candidate"):
            self._qualify(packages, artifact_id=OTHER)
        self.assertEqual((_tree(root), self._status(packages), self._status(packages, OTHER)),
                         (before, "shadow", "shadow"))

    def test_another_reviewer_is_refused(self):
        self._mod()
        root, packages = self._ready()
        before = _tree(root)
        with self.assertRaisesRegex(PermissionError, "different reviewer"):
            self._qualify(packages, reviewer_id="someone-else")
        self.assertEqual((_tree(root), self._status(packages)), (before, "shadow"))

    def test_failing_outcome_writes_nothing(self):
        self._mod()
        root, packages = self._ready(passing=False)
        before = _tree(root)
        result = self._qualify(packages)
        self.assertEqual((result["qualified"], result["status"], result["outcome"]["passed"]),
                         (False, "shadow", False))
        self.assertEqual(result["outcome"]["reason"], "insufficient_non_tied_pairs")
        self.assertEqual((result["replay_ids"], result["canary_started"], result["activation_performed"]),
                         ([], False, False))
        self.assertEqual(_tree(root), before)
        self.assertEqual((self._status(packages), _replay_rows(root)), ("shadow", []))

    def test_failing_outcome_creates_no_failure_storage(self):
        self._mod()
        root = self._root()
        packages = _packages(root)
        self._save_run(packages, passing=False)
        before = _tree(root)
        self.assertFalse(self._qualify(packages)["qualified"])
        self.assertEqual(_tree(root), before)
        self.assertFalse((root / "learning" / "failures").exists())

    def test_held_out_or_unadmitted_case_is_refused(self):
        self._mod()
        root, packages = self._ready()
        before = _tree(root)
        with self.assertRaisesRegex(ValueError, "held_out"):
            self._qualify(packages, failure_case_ids=[DEV, HELD])
        with self.assertRaisesRegex(ValueError, "not admitted"):
            self._qualify(packages, failure_case_ids=[DEV, "workflow/never"])
        self.assertEqual(_tree(root), before)
        self.assertEqual((self._status(packages), _replay_rows(root)), ("shadow", []))

    # qualify: the saved run is looked up read-only
    def test_failing_qualify_leaves_a_wal_run_store_untouched(self):
        self._mod()
        root = self._root()
        packages = _packages(root)
        self._save_run(packages, passing=False)
        saved_review = _stub_review(self._mod().qualify_candidate, packages)  # read before the snapshot below
        directory = Path(packages.learned_artifacts.root)
        database = directory / "skill-suite-runs.sqlite3"
        with contextlib.closing(sqlite3.connect(database, isolation_level=None)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        sidecars = {database.name + "-wal", database.name + "-shm"}
        for name in sidecars:
            (directory / name).unlink(missing_ok=True)

        def files():
            return {name: digest for name, digest in _tree(root).items() if Path(name).name not in sidecars}

        before, state = files(), packages.learned_artifacts.state(ART)
        result = self._qualify(packages, **saved_review)
        self.assertEqual((result["qualified"], result["status"], result["replay_ids"]), (False, "shadow", []))
        # The main database file is byte-identical and nothing appeared beside it except SQLite's own sidecars.
        self.assertEqual(files(), before)
        self.assertEqual(before[str(database.relative_to(root))], hashlib.sha256(database.read_bytes()).hexdigest())
        self.assertEqual(database.read_bytes()[18:20], b"\x02\x02")  # the header still says WAL
        self.assertEqual((packages.learned_artifacts.state(ART), _replay_rows(root)), (state, []))
        self.assertFalse((root / "learning" / "failures").exists())
        with contextlib.closing(sqlite3.connect(database, isolation_level=None)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(db.execute("SELECT run_id FROM skill_suite_runs").fetchall(), [("run-1",)])

    def test_qualify_without_a_run_database_creates_no_file_or_directory(self):
        self._mod()
        root = self._root()
        packages = _packages(root)
        real = packages.learned_artifacts
        # The same candidate records, with a saved-run directory that does not exist yet.
        absent = root / "not-created" / "learning"
        packages.learned_artifacts = NS(root=absent, state=real.state)
        before = _tree(root)
        with self.assertRaisesRegex(ValueError, "No saved skill suite run"):
            self._qualify(packages)
        self.assertFalse(absent.exists())
        self.assertFalse(absent.parent.exists())
        self.assertEqual(_tree(root), before)
        # With the directory present but no database, no database file is created either.
        packages.learned_artifacts = real
        database = Path(real.root) / "skill-suite-runs.sqlite3"
        listing = sorted(path.name for path in Path(real.root).iterdir())
        with self.assertRaisesRegex(ValueError, "No saved skill suite run"):
            self._qualify(packages)
        self.assertFalse(database.exists())
        self.assertEqual(sorted(path.name for path in Path(real.root).iterdir()), listing)
        self.assertEqual((_tree(root), real.state(ART).status), (before, "shadow"))

    # qualify: the passing path
    def test_passing_run_qualifies_with_attested_replays(self):
        module = self._mod()
        runs, _ = self._suite()
        root, packages = self._ready()
        run = runs.SkillSuiteRunStore(packages.learned_artifacts.root).load("run-1")
        result = self._qualify(packages, failure_case_ids=[DEV2, DEV], clock_ns=lambda: 777)
        learned = packages.learned_artifacts
        record, evidence = learned.state(ART), learned.evaluation_snapshot(ART)
        self.assertEqual((result["qualified"], result["status"], result["replayed"]), (True, "qualified", False))
        self.assertEqual(record.status, "qualified")
        self.assertEqual(result["outcome"]["reason"], "held_out_gate_passed")
        self.assertEqual((result["outcome"]["wins"], result["outcome"]["losses"]), (24, 0))
        self.assertEqual(result["outcome_sha256"], record.evaluation_sha256)
        self.assertEqual((result["gate_sha256"], evidence["gate_sha256"]), (run.gate_sha256, run.gate_sha256))
        self.assertEqual(result["failure_case_ids"], [DEV, DEV2])
        self.assertEqual(result["replay_ids"], [module.replay_id_for("run-1", DEV),
                                                module.replay_id_for("run-1", DEV2)])
        review = evidence["outcome"]["review"]
        manifests = run.manifests()
        self.assertEqual((review["reviewer_id"], review["approved"], review["baseline_results_sha256"],
                          review["candidate_results_sha256"], review["evidence_sha256"]),
                         ("gate-reviewer", True, manifests["baseline_results_sha256"],
                          manifests["candidate_results_sha256"], result["run_sha256"]))
        with contextlib.closing(sqlite3.connect(root / "learning" / "skill-suite-runs.sqlite3")) as db:
            saved_sha256 = db.execute("SELECT record_sha256 FROM skill_suite_runs WHERE run_id='run-1'").fetchone()[0]
        self.assertEqual(result["run_sha256"], saved_sha256)
        replays = _replay_rows(root)
        self.assertEqual(replays, evidence["regression"]["replays"])
        self.assertEqual(len(replays), 2)
        for replay in replays:
            self.assertEqual((replay["policy_artifact_id"], replay["evaluator_id"], replay["passed"],
                              replay["observed_at_ns"]), (ART, runs.EVALUATOR_ID, True, 777))
            self.assertEqual(replay["evidence_sha256"], sorted([result["run_sha256"], result["outcome_sha256"]]))
            self.assertEqual(replay["replay_id"], module.replay_id_for("run-1", replay["case_id"]))
        # Qualified only: no canary, nothing activated, the baseline still serves the skill name.
        self.assertEqual([row["to_status"] for row in learned.transition_snapshot(ART)], ["shadow", "qualified"])
        self.assertEqual(learned.canary_snapshot(ART), ())
        self.assertEqual(learned.resolve("skill", "demo").artifact_id, BASE)
        self.assertEqual((result["canary_started"], result["activation_performed"],
                          result["publication_performed"]), (False, False, False))
        encoded = json.dumps(result)
        self.assertNotIn("Reply with one raw JSON object", encoded)
        self.assertLess(len(encoded), 4096)

    def test_identical_repeat_returns_the_same_qualified_record(self):
        self._mod()
        root, packages = self._ready()
        first = self._qualify(packages, clock_ns=lambda: 777)
        before = _tree(root)
        again = self._qualify(packages, clock_ns=lambda: 999)
        self.assertEqual(again, {**first, "replayed": True})
        self.assertEqual(_tree(root), before)
        self.assertEqual(len(_replay_rows(root)), 1)

    def test_different_run_or_cases_for_a_qualified_artifact_is_refused(self):
        self._mod()
        root, packages = self._ready()
        self._save_run(packages, "run-2")
        self._qualify(packages)
        before = _tree(root)
        with self.assertRaisesRegex(ValueError, "different saved run"):
            self._qualify(packages, run_id="run-2")
        with self.assertRaisesRegex(ValueError, "different failure cases"):
            self._qualify(packages, failure_case_ids=[DEV, DEV2])
        self.assertEqual(_tree(root), before)

    def test_refused_qualification_can_be_retried_with_the_same_replays(self):
        module = self._mod()
        root, packages = self._ready()
        with mock.patch.object(module.BenchmarkedLearningAuthority, "qualify_candidate",
                               side_effect=laa.LearnedArtifactError("candidate baseline is no longer active")):
            with self.assertRaises(laa.LearnedArtifactError):
                self._qualify(packages, clock_ns=lambda: 777)
        saved = _replay_rows(root)
        self.assertEqual((self._status(packages), len(saved)), ("shadow", 1))
        result = self._qualify(packages, clock_ns=lambda: 999)
        self.assertEqual((result["qualified"], result["replayed"]), (True, False))
        self.assertEqual(_replay_rows(root), saved)

    def test_replay_of_another_run_blocks_the_case(self):
        module = self._mod()
        root, packages = self._ready()
        self._save_run(packages, "run-2")
        with mock.patch.object(module.BenchmarkedLearningAuthority, "qualify_candidate",
                               side_effect=laa.LearnedArtifactError("refused")):
            for run_id in ("run-1", "run-2"):
                with contextlib.suppress(laa.LearnedArtifactError, ValueError):
                    self._qualify(packages, run_id=run_id)
        ids = sorted(module.replay_id_for(run_id, DEV) for run_id in ("run-1", "run-2"))
        loser = "run-1" if module.replay_id_for("run-1", DEV) == ids[0] else "run-2"
        with self.assertRaisesRegex(ValueError, "different run"):
            self._qualify(packages, run_id=loser)
        self.assertEqual(self._status(packages), "shadow")

    # canary
    def test_canary_starts_from_qualified_and_repeats_for_the_same_set(self):
        self._mod()
        root, packages = self._ready()
        qualified = self._qualify(packages)
        result = self._canary(packages, assignment_ids=list(reversed(ASSIGN)), clock_ns=lambda: 888)
        learned = packages.learned_artifacts
        self.assertEqual((result["status"], result["replayed"], result["assignment_ids"]), ("canary", False, ASSIGN))
        self.assertEqual((result["assignment_count"], result["pending_assignments"]), (3, 3))
        self.assertEqual(result["evaluation_sha256"], qualified["outcome_sha256"])
        self.assertEqual((result["activation_performed"], result["publication_performed"]), (False, False))
        self.assertEqual(learned.state(ART).status, "canary")
        self.assertEqual([row["status"] for row in learned.canary_snapshot(ART)], ["pending"] * 3)
        before = _tree(root)
        again = self._canary(packages)
        self.assertEqual(again, {**result, "replayed": True})
        self.assertEqual(_tree(root), before)
        with self.assertRaises(laa.LearnedArtifactConflict):
            self._canary(packages, assignment_ids=["assign-1", "assign-2", "assign-9"])
        self.assertEqual(_tree(root), before)
        # Never activated or published: the baseline still serves the name, the ledger ends at canary.
        self.assertEqual(learned.resolve("skill", "demo").artifact_id, BASE)
        self.assertEqual([row["to_status"] for row in learned.transition_snapshot(ART)],
                         ["shadow", "qualified", "canary"])
        self.assertEqual(learned.state(BASE).status, "active")
        self.assertLess(len(json.dumps(result)), 4096)

    def test_canary_is_refused_for_a_shadow_candidate(self):
        self._mod()
        root, packages = self._ready()
        before = _tree(root)
        with self.assertRaisesRegex(ValueError, "Only a qualified skill candidate"):
            self._canary(packages)
        with self.assertRaisesRegex(ValueError, "Only a qualified skill candidate"):
            self._canary(packages, artifact_id=BASE)
        self.assertEqual((_tree(root), self._status(packages)), (before, "shadow"))
        self.assertEqual(packages.learned_artifacts.canary_snapshot(ART), ())

    def test_out_of_bound_or_duplicate_assignments_are_refused(self):
        self._mod()
        root, packages = self._ready()
        self._qualify(packages)
        before = _tree(root)
        for ids in (ASSIGN[:2], ASSIGN + ["assign-1"], [f"assign-{n}" for n in range(257)], "assign-1", None,
                    ["assign-1", "assign-2", "bad id"]):
            with self.assertRaises(ValueError, msg=str(ids)[:40]):
                self._canary(packages, assignment_ids=ids)
        self.assertEqual((_tree(root), self._status(packages)), (before, "qualified"))

    def test_qualify_after_canary_is_refused(self):
        self._mod()
        root, packages = self._ready()
        self._qualify(packages)
        self._canary(packages)
        before = _tree(root)
        with self.assertRaisesRegex(ValueError, "Only a shadow skill candidate"):
            self._qualify(packages)
        self.assertEqual(_tree(root), before)

    # through the real manage handler
    def test_person_qualifies_then_starts_canary_through_manage(self):
        self._mod()
        root, packages = self._ready()
        manage, fabric = _manage(packages)
        with stub_saved_review(packages) as saved_review:
            qualified = manage(PERSON, {"action": QUALIFY, **Q_REQUEST, **saved_review})
        self.assertEqual((qualified["qualified"], qualified["status"]), (True, "qualified"))
        started = manage(PERSON, {"action": CANARY, **C_REQUEST})
        self.assertEqual((started["status"], started["assignment_ids"]), ("canary", ASSIGN))
        self.assertEqual(fabric.permissions, [("gate-reviewer", OWNER, "publish_content")] * 2)
        learned = packages.learned_artifacts
        self.assertEqual(learned.resolve("skill", "demo").artifact_id, BASE)
        self.assertNotIn("active", [row["to_status"] for row in learned.transition_snapshot(ART)])

    def test_manage_refuses_a_run_reviewed_by_someone_else(self):
        self._mod()
        root = self._root()
        packages = _packages(root)
        self._save_run(packages, reviewer_id="another-person")
        _admit(root, DEV, "development")
        manage, _ = _manage(packages)
        before = _tree(root)
        with self.assertRaises(ApplicationServiceError) as refused:
            manage(PERSON, {"action": QUALIFY, **Q_REQUEST})
        self.assertEqual(refused.exception.code, "orchestrators.manage.permission_denied")
        self.assertEqual((_tree(root), self._status(packages)), (before, "shadow"))


def test_c2_actions_are_registered_as_person_only():
    for action in (QUALIFY, CANARY):
        assert action in services.ORCHESTRATOR_MANAGEMENT_ACTIONS, "gap: " + action + " is not a management action"
        assert action in services._PERSON_ONLY_MANAGEMENT_ACTIONS, "gap: " + action + " is not person-only"


if __name__ == "__main__":
    unittest.main()
