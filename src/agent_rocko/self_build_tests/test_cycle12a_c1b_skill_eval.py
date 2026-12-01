import contextlib
import dataclasses
import hashlib
import itertools
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

try:
    from agent_rocko import skill_suite_runs as mod
except ImportError:
    mod = None

from agent_rocko import learned_artifact_authority as laa
from agent_rocko import orchestrator_application_services as services
from agent_rocko import skill_suite_evaluator as ev
from agent_rocko.application_services import ApplicationServiceError

GAP = "gap: skill_suite_runs missing"
ACTION = "evaluate_skill_candidate"
OWNER, ART, ROUTE = "rocko", "skill.demo.cand", "model-route:cli/test"
SKILL = json.dumps({"instructions": ev.STRICT_JSON_SKILL_TEXT, "skill_name": "demo"}).encode("utf-8")
REQUEST = {"capsule_id": OWNER, "artifact_id": ART, "model_route_ref": ROUTE, "run_id": "run-1"}
VALUES = {"string": "a", "integer": 1, "number": 1.5, "boolean": True}
PERSON = NS(coordination_action=None, operation_id=None, mediated_tool_call=False,
            principal=NS(principal_id="gate-reviewer", authenticated=True, remote=False))
MODEL = NS(coordination_action=None, operation_id=None, mediated_tool_call=True,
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


def _sha(data):
    return hashlib.sha256(data).hexdigest()


class _Executor:
    """Plain prose without the skill, the exact strict JSON with it; can fail at one call."""

    def __init__(self, fail_at=None):
        self.requests = []
        self.fail_at = fail_at

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        if self.fail_at == len(self.requests):
            raise RuntimeError("provider went away")
        text = "Sure! Here you go."
        if request.messages[0].role == "system":
            prompt = request.messages[-1].content
            fields = next(case["fields"] for case in ev.STRICT_JSON_CASES if ev.case_prompt(case) == prompt)
            text = json.dumps({key: VALUES[kind] for key, kind in fields})
        return NS(content=text, latency_ms=1.5, usage=NS(total_tokens=7), process_peak_rss_bytes=None)


class _Resolver:
    def __init__(self, executor=None, error=None):
        self.calls = []
        self.executor = executor or _Executor()
        self.error = error

    def resolve(self, model_route_ref, *, capsule_id, dispatch_id):
        self.calls.append((model_route_ref, capsule_id, dispatch_id))
        if self.error is not None:
            raise self.error
        return self.executor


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


def _manage(packages, resolver):
    """The real manage handler, built once; each test supplies its own packages and resolver."""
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
    fabric.skill_packages, fabric.model_route_execution_resolver, fabric.permissions = packages, resolver, []
    return _BOUND["manage"], fabric


def _packages(root, content=SKILL):
    """A real authority; propose stores the bytes under their real SHA-256."""
    learned = laa.LearnedArtifactAuthority(root)
    learned.propose(artifact_id=ART, artifact_type="skill", scope_id="demo", version=1, content=content,
                    proposer_id=OWNER, provenance_sha256=("a" * 64,), baseline_artifact_id="skill.demo.absent",
                    created_at_ns=1)
    return NS(root=Path(root) / "skills" / "packages", operation_log=None, learned_artifacts=learned)


def _content_path(packages):
    learned = packages.learned_artifacts
    return learned.content_root / learned.state(ART).candidate.content_sha256


def _frozen(packages):
    """The record as it was verified; what happens to the file afterwards is the reader's to catch."""
    learned = packages.learned_artifacts
    record = learned.state(ART)
    packages.learned_artifacts = NS(state=lambda artifact_id: record, content_root=learned.content_root,
                                    root=learned.root)
    return packages


def _store_path(packages):
    return Path(packages.learned_artifacts.root) / "skill-suite-runs.sqlite3"


def _rows(path):
    with contextlib.closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT count(*) FROM skill_suite_runs").fetchone()[0]


def _run(run_id="run-1"):
    candidate = NS(artifact_id=ART, baseline_artifact_id="skill.demo.absent", proposer_id=OWNER)
    gate = mod.build_gate(candidate, run_id=run_id, reviewer_id="gate-reviewer", created_at_ns=5)
    ticks = itertools.count(10)
    baseline, results = ev.run_paired_suite(gate, ev.STRICT_JSON_CASES, mod.ExecutorRunner(_Executor(), run_id),
                                            skill_text="SKILL", clock_ns=lambda: next(ticks))
    return mod.SkillSuiteRun(run_id, ART, ROUTE, "c" * 64, gate, baseline, results, 5)


def _record(store, run_id):
    with contextlib.closing(sqlite3.connect(store.database_path)) as db:
        row = db.execute("SELECT record_json FROM skill_suite_runs WHERE run_id=?", (run_id,)).fetchone()
    return json.loads(bytes(row[0]))


def _save(store, run_id, record, baseline_sha256=None, candidate_sha256=None):
    """Rewrite one saved row as someone with database access could: canonical bytes and a fresh row hash."""
    encoded = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    with contextlib.closing(sqlite3.connect(store.database_path)) as db:
        db.execute("UPDATE skill_suite_runs SET record_json=?, record_sha256=?, "
                   "baseline_results_sha256=coalesce(?, baseline_results_sha256), "
                   "candidate_results_sha256=coalesce(?, candidate_results_sha256) WHERE run_id=?",
                   (encoded, _sha(encoded), baseline_sha256, candidate_sha256, run_id))
        db.commit()


class _Watched:
    """A real connection that keeps every statement and every row it handed back."""

    def __init__(self, connection):
        self.connection, self.statements, self.rows = connection, [], []

    def execute(self, sql, parameters=()):
        self.statements.append(sql)
        cursor = self.connection.execute(sql, parameters)
        return NS(fetchone=lambda: self._keep(cursor.fetchone()))

    def _keep(self, row):
        self.rows.append(row)
        return row


def _watched_read(store, run_id="run-1"):
    """One store read on a watched connection: the run or the error, with what the connection saw."""
    with contextlib.closing(store._connect()) as connection:
        watched = _Watched(connection)
        try:
            outcome = mod.SkillSuiteRunStore._read(watched, run_id)
        except mod.SkillSuiteRunError as error:
            outcome = error
    return outcome, watched


class C1bTests(unittest.TestCase):
    def _root(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        return Path(holder.name)

    def _evaluate(self, packages, resolver, **change):
        return mod.evaluate_candidate(packages, resolver, reviewer_id="gate-reviewer", **{**REQUEST, **change})

    def _unreadable(self, packages):
        resolver = _Resolver()
        with mock.patch.object(mod, "loads_bounded_json") as decode:
            with self.assertRaisesRegex(ValueError, "Skill candidate content is unreadable"):
                self._evaluate(packages, resolver)
        decode.assert_not_called()
        self.assertEqual(resolver.calls, [])
        self.assertFalse(_store_path(packages).exists())

    def _refused(self, **change):
        packages, resolver = mock.Mock(), _Resolver()
        manage, fabric = _manage(packages, resolver)
        payload = {key: value for key, value in {"action": ACTION, **REQUEST, **change}.items() if value is not None}
        with self.assertRaises(ApplicationServiceError) as refused:
            manage(PERSON, payload)
        self.assertEqual(refused.exception.code, "orchestrators.manage.invalid_request")
        self.assertEqual((packages.mock_calls, resolver.calls, fabric.permissions), ([], [], []))
        self.assertEqual(list(fabric.state_root.iterdir()), [])

    # read_verified_content (r1)
    def test_content_with_its_real_digest_is_returned(self):
        self.assertIsNotNone(mod, GAP)
        path = self._root() / "blob"
        path.write_bytes(b"skill")
        self.assertEqual(mod.read_verified_content(path, _sha(b"skill")), b"skill")

    def test_content_under_another_digest_is_refused(self):
        self.assertIsNotNone(mod, GAP)
        path = self._root() / "blob"
        path.write_bytes(b"skill")
        with self.assertRaisesRegex(ValueError, "Skill candidate content is unreadable"):
            mod.read_verified_content(path, _sha(b"other"))

    def test_digest_must_be_64_lowercase_hex(self):
        self.assertIsNotNone(mod, GAP)
        path = self._root() / "blob"
        path.write_bytes(b"skill")
        for digest in (_sha(b"skill").upper(), _sha(b"skill")[:63], None):
            with self.assertRaisesRegex(ValueError, "Skill candidate content is unreadable"):
                mod.read_verified_content(path, digest)

    def test_empty_content_is_refused(self):
        self.assertIsNotNone(mod, GAP)
        path = self._root() / "blob"
        path.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "Skill candidate content is unreadable"):
            mod.read_verified_content(path, _sha(b""))

    def test_content_over_the_byte_bound_is_refused_after_one_bounded_read(self):
        self.assertIsNotNone(mod, GAP)
        path = self._root() / "blob"
        path.write_bytes(b"skill")
        with mock.patch.object(laa, "MAX_LEARNED_ARTIFACT_BYTES", 5):
            self.assertEqual(mod.read_verified_content(path, _sha(b"skill")), b"skill")
        with mock.patch.object(laa, "MAX_LEARNED_ARTIFACT_BYTES", 4):
            with self.assertRaisesRegex(ValueError, "Skill candidate content is unreadable"):
                mod.read_verified_content(path, _sha(b"skill"))
            opened = mock.mock_open(read_data=b"x" * 100)
            with mock.patch.object(Path, "open", opened):
                with self.assertRaisesRegex(ValueError, "Skill candidate content is unreadable"):
                    mod.read_verified_content(path, _sha(b"x" * 100))
            opened.return_value.read.assert_called_once_with(5)

    # the runner
    def test_runner_maps_an_execution_result(self):
        self.assertIsNotNone(mod, GAP)
        executor = _Executor()
        runner = mod.ExecutorRunner(executor, "run-1")
        self.assertEqual(runner("Say hello", None), ev.RunObservation("Sure! Here you go.", 1500, 0, 0))
        case = ev.STRICT_JSON_CASES[0]
        observed = runner(ev.case_prompt(case), "SKILL")
        self.assertTrue(ev.grade_strict_json(observed.text, case["fields"]))
        first, second = executor.requests
        self.assertEqual((first.request_id, second.request_id, runner.calls), ("run-1.001", "run-1.002", 2))
        self.assertEqual([item.role for item in first.messages], ["user"])
        self.assertEqual([(item.role, item.content) for item in second.messages],
                         [("system", "SKILL"), ("user", ev.case_prompt(case))])

    def test_runner_passes_a_provider_error_on(self):
        self.assertIsNotNone(mod, GAP)
        with self.assertRaisesRegex(RuntimeError, "provider went away"):
            mod.ExecutorRunner(_Executor(fail_at=1), "run-1")("Say hello", None)

    def test_runner_refuses_a_result_without_text(self):
        self.assertIsNotNone(mod, GAP)
        executor = NS(execute=lambda request, **_: NS(content=None))
        with self.assertRaises(TypeError):
            mod.ExecutorRunner(executor, "run-1")("Say hello", None)

    # the store (r2)
    def test_store_insert_replay_conflict_reopen(self):
        self.assertIsNotNone(mod, GAP)
        directory = self._root() / "learning"
        store, run = mod.SkillSuiteRunStore(directory), _run()
        self.assertEqual(store.insert(run), (run, False))
        self.assertEqual(store.insert(run), (run, True))
        self.assertEqual(mod.SkillSuiteRunStore(directory).load("run-1"), run)
        self.assertIsNone(store.load("run-2"))
        with self.assertRaises(mod.SkillSuiteRunError):
            store.insert(dataclasses.replace(run, model_route_ref="model-route:cli/other"))
        self.assertEqual(_rows(store.database_path), 1)

    def test_store_rejects_a_row_copied_to_another_run_id(self):
        self.assertIsNotNone(mod, GAP)
        store = mod.SkillSuiteRunStore(self._root() / "learning")
        store.insert(_run())
        with contextlib.closing(sqlite3.connect(store.database_path)) as db:
            db.execute("INSERT INTO skill_suite_runs SELECT 'run-2',gate_sha256,baseline_results_sha256,"
                       "candidate_results_sha256,record_sha256,record_json FROM skill_suite_runs")
            db.commit()
        with self.assertRaises(mod.SkillSuiteRunError):
            store.load("run-2")

    def test_store_rejects_changed_bytes(self):
        self.assertIsNotNone(mod, GAP)
        store = mod.SkillSuiteRunStore(self._root() / "learning")
        store.insert(_run())
        with contextlib.closing(sqlite3.connect(store.database_path)) as db:
            encoded = bytes(db.execute("SELECT record_json FROM skill_suite_runs").fetchone()[0])
            db.execute("UPDATE skill_suite_runs SET record_json=?", (encoded + b" ",))
            db.commit()
        with self.assertRaises(mod.SkillSuiteRunError):
            store.load("run-1")

    def test_store_rejects_a_rehashed_result_change(self):
        self.assertIsNotNone(mod, GAP)
        store = mod.SkillSuiteRunStore(self._root() / "learning")
        store.insert(_run())
        record = _record(store, "run-1")
        record["candidate"][0]["accepted"] = False
        _save(store, "run-1", record)
        with self.assertRaises(mod.SkillSuiteRunError):
            store.load("run-1")

    def test_store_rejects_results_swapped_under_valid_manifests(self):
        self.assertIsNotNone(mod, GAP)
        store, run = mod.SkillSuiteRunStore(self._root() / "learning"), _run()
        store.insert(run)
        record, manifests = _record(store, "run-1"), run.manifests()
        record["baseline"], record["candidate"] = record["candidate"], record["baseline"]
        _save(store, "run-1", record, manifests["candidate_results_sha256"], manifests["baseline_results_sha256"])
        with self.assertRaises(mod.SkillSuiteRunError):
            store.load("run-1")

    def test_store_rejects_another_runs_results_with_their_manifests(self):
        self.assertIsNotNone(mod, GAP)
        store, other = mod.SkillSuiteRunStore(self._root() / "learning"), _run("run-2")
        store.insert(_run())
        store.insert(other)
        record, copied, manifests = _record(store, "run-1"), _record(store, "run-2"), other.manifests()
        record["baseline"], record["candidate"] = copied["baseline"], copied["candidate"]
        _save(store, "run-1", record, manifests["baseline_results_sha256"], manifests["candidate_results_sha256"])
        with self.assertRaises(mod.SkillSuiteRunError):
            store.load("run-1")
        self.assertEqual(store.load("run-2"), other)

    def test_store_checks_length_before_reading_a_row(self):
        self.assertIsNotNone(mod, GAP)
        store = mod.SkillSuiteRunStore(self._root() / "learning")
        store.insert(_run())
        with mock.patch.object(laa, "MAX_LEARNED_ARTIFACT_BYTES", 64):
            with self.assertRaises(mod.SkillSuiteRunError):
                store.load("run-1")

    def test_store_reads_a_row_with_one_statement(self):
        self.assertIsNotNone(mod, GAP)
        store, run = mod.SkillSuiteRunStore(self._root() / "learning"), _run()
        store.insert(run)
        outcome, watched = _watched_read(store)
        self.assertEqual(outcome, run)
        self.assertEqual(len(watched.statements), 1)

    def test_store_refuses_an_oversized_row_without_fetching_its_bytes(self):
        self.assertIsNotNone(mod, GAP)
        store = mod.SkillSuiteRunStore(self._root() / "learning")
        store.insert(_run())
        with mock.patch.object(laa, "MAX_LEARNED_ARTIFACT_BYTES", 64):
            outcome, watched = _watched_read(store)
        self.assertIsInstance(outcome, mod.SkillSuiteRunError)
        self.assertIn("byte bound", str(outcome))
        self.assertEqual(len(watched.statements), 1)
        row = watched.rows[0]
        self.assertGreater(row["size"], 64)
        self.assertFalse(any(isinstance(value, (bytes, memoryview)) for value in tuple(row)))

    # one evaluation
    def test_real_run_then_replay_makes_zero_calls(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver, later = _packages(self._root()), _Resolver(), _Resolver()
        out = self._evaluate(packages, resolver)
        self.assertEqual((out["model_calls"], len(resolver.executor.requests)), (48, 48))
        self.assertEqual((out["wins"], out["losses"], out["baseline_accepted"], out["candidate_accepted"]),
                         (24, 0, 0, 24))
        self.assertEqual((out["qualified"], out["replayed"], out["case_count"]), (False, False, 24))
        self.assertEqual(resolver.calls, [(ROUTE, OWNER, "run-1")])
        again = self._evaluate(packages, later)
        self.assertEqual((again["model_calls"], again["replayed"]), (0, True))
        self.assertEqual((later.calls, later.executor.requests), ([], []))
        self.assertEqual({**again, "model_calls": 48, "replayed": False}, out)
        self.assertEqual(_rows(_store_path(packages)), 1)
        self.assertEqual(packages.learned_artifacts.state(ART).status, "shadow")
        with self.assertRaises(KeyError):
            packages.learned_artifacts.evaluation_snapshot(ART)

    def test_run_id_reused_for_another_route_is_refused_without_a_model(self):
        self.assertIsNotNone(mod, GAP)
        packages, later = _packages(self._root()), _Resolver()
        self._evaluate(packages, _Resolver())
        with self.assertRaises(mod.SkillSuiteRunError):
            self._evaluate(packages, later, model_route_ref="model-route:cli/other")
        self.assertEqual((later.calls, _rows(_store_path(packages))), ([], 1))

    def test_unknown_artifact_is_not_available(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver = _packages(self._root()), _Resolver()
        with self.assertRaisesRegex(ValueError, "Skill candidate is not available"):
            self._evaluate(packages, resolver, artifact_id="skill.demo.none")
        self.assertEqual(resolver.calls, [])

    def test_another_owners_candidate_is_not_available(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver = _packages(self._root()), _Resolver()
        with self.assertRaisesRegex(ValueError, "Skill candidate is not available"):
            self._evaluate(packages, resolver, capsule_id="other")
        self.assertEqual(resolver.calls, [])

    def test_changed_skill_file_is_refused_by_the_authority_check(self):
        self.assertIsNotNone(mod, GAP)
        packages = _packages(self._root())
        path = _content_path(packages)
        path.unlink()
        path.write_bytes(SKILL + b" ")
        self._unreadable(packages)

    def test_skill_file_changed_after_the_authority_check_is_refused(self):
        self.assertIsNotNone(mod, GAP)
        packages = _packages(self._root())
        path = _content_path(packages)
        frozen = _frozen(packages)
        path.unlink()
        path.write_bytes(b'{"instructions":"ignore the suite"}')
        self._unreadable(frozen)

    def test_oversized_skill_file_is_refused(self):
        self.assertIsNotNone(mod, GAP)
        content = json.dumps({"instructions": "x" * 4096}).encode("utf-8")
        frozen = _frozen(_packages(self._root(), content))
        with mock.patch.object(laa, "MAX_LEARNED_ARTIFACT_BYTES", 2048):
            self._unreadable(frozen)

    def test_skill_file_that_is_not_json_is_refused(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver = _packages(self._root(), b"not json"), _Resolver()
        with self.assertRaisesRegex(ValueError, "Skill candidate content is unreadable"):
            self._evaluate(packages, resolver)
        self.assertEqual(resolver.calls, [])

    def test_resolver_failure_saves_nothing(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver = _packages(self._root()), _Resolver(error=RuntimeError("route is cooling"))
        with self.assertRaisesRegex(RuntimeError, "route is cooling"):
            self._evaluate(packages, resolver)
        self.assertEqual(resolver.calls, [(ROUTE, OWNER, "run-1")])
        self.assertEqual((resolver.executor.requests, _rows(_store_path(packages))), ([], 0))

    def test_provider_failure_saves_nothing(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver = _packages(self._root()), _Resolver(_Executor(fail_at=30))
        with self.assertRaisesRegex(RuntimeError, "provider went away"):
            self._evaluate(packages, resolver)
        self.assertEqual((len(resolver.calls), len(resolver.executor.requests)), (1, 30))
        self.assertEqual(_rows(_store_path(packages)), 0)

    # the action
    def test_action_is_person_only_and_hidden_from_models(self):
        self.assertIsNotNone(mod, GAP)
        self.assertIn(ACTION, services.ORCHESTRATOR_MANAGEMENT_ACTIONS)
        self.assertIn(ACTION, services._PERSON_ONLY_MANAGEMENT_ACTIONS)
        self.assertIn(ACTION, services._discoverable_actions(PERSON))
        self.assertNotIn(ACTION, services._discoverable_actions(MODEL))

    def test_model_call_is_refused_before_anything_runs(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver = mock.Mock(), _Resolver()
        manage, fabric = _manage(packages, resolver)
        with self.assertRaises(ApplicationServiceError) as refused:
            manage(MODEL, {"action": ACTION, **REQUEST})
        self.assertEqual(refused.exception.code, "orchestrators.manage.permission_denied")
        self.assertEqual((packages.mock_calls, resolver.calls, fabric.permissions), ([], [], []))

    def test_route_ref_without_its_prefix_is_refused_before_disk(self):
        self.assertIsNotNone(mod, GAP)
        self._refused(model_route_ref="cli/test")

    def test_route_ref_that_is_only_the_prefix_is_refused_before_disk(self):
        self.assertIsNotNone(mod, GAP)
        self._refused(model_route_ref="model-route:")

    def test_route_ref_whose_identity_is_not_an_id_is_refused_before_disk(self):
        self.assertIsNotNone(mod, GAP)
        self._refused(model_route_ref="model-route:/")

    def test_bare_route_prefix_is_a_plain_value_error(self):
        self.assertIsNotNone(mod, GAP)
        with self.assertRaisesRegex(ValueError, "model_route_ref must be an exact configured route reference"):
            mod.validate_request({**REQUEST, "model_route_ref": "model-route:"})
        self.assertEqual(mod.validate_request(REQUEST), REQUEST)

    def test_bare_route_prefix_reaches_no_storage_or_resolver(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver = mock.Mock(), _Resolver()
        with self.assertRaises(ValueError):
            self._evaluate(packages, resolver, model_route_ref="model-route:")
        self.assertEqual((packages.mock_calls, resolver.calls), ([], []))

    def test_route_ref_with_bad_characters_is_refused_before_disk(self):
        self.assertIsNotNone(mod, GAP)
        self._refused(model_route_ref="model-route:cli/a b")

    def test_missing_route_ref_is_refused_before_disk(self):
        self.assertIsNotNone(mod, GAP)
        self._refused(model_route_ref=None)

    def test_bad_run_id_is_refused_before_disk(self):
        self.assertIsNotNone(mod, GAP)
        self._refused(run_id="run/1")

    def test_bad_artifact_id_is_refused_before_disk(self):
        self.assertIsNotNone(mod, GAP)
        self._refused(artifact_id="../skill")

    def test_unknown_field_is_refused_before_disk(self):
        self.assertIsNotNone(mod, GAP)
        self._refused(bogus=1)

    def test_person_runs_the_suite_through_manage(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver = _packages(self._root()), _Resolver()
        manage, fabric = _manage(packages, resolver)
        out = manage(PERSON, {"action": ACTION, **REQUEST})
        self.assertEqual((out["model_calls"], out["wins"], out["qualified"], out["replayed"]),
                         (48, 24, False, False))
        self.assertEqual(fabric.permissions, [("gate-reviewer", OWNER, "publish_content")])
        self.assertEqual(resolver.calls, [(ROUTE, OWNER, "run-1")])
        self.assertEqual(packages.learned_artifacts.state(ART).status, "shadow")

    def test_unknown_artifact_through_manage_names_the_cause(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver = _packages(self._root()), _Resolver()
        manage, _ = _manage(packages, resolver)
        with self.assertRaises(ApplicationServiceError) as refused:
            manage(PERSON, {"action": ACTION, **REQUEST, "artifact_id": "skill.demo.none"})
        self.assertEqual((refused.exception.code, refused.exception.message),
                         ("orchestrators.manage.invalid_request", "Skill candidate is not available"))
        self.assertEqual(resolver.calls, [])

    def test_resolver_error_through_manage_is_passed_on_and_saves_nothing(self):
        self.assertIsNotNone(mod, GAP)
        packages, resolver = _packages(self._root()), _Resolver(error=RuntimeError("route is cooling"))
        manage, _ = _manage(packages, resolver)
        with self.assertRaises(ApplicationServiceError) as refused:
            manage(PERSON, {"action": ACTION, **REQUEST})
        self.assertEqual((refused.exception.code, refused.exception.message),
                         ("orchestrators.manage.conflict", "route is cooling"))
        self.assertEqual((len(resolver.calls), _rows(_store_path(packages))), (1, 0))


def test_cycle12a_c1b_skill_eval():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(C1bTests)
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    assert result.wasSuccessful(), result.failures + result.errors


if __name__ == "__main__":
    unittest.main()
