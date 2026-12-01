"""C3: the person's record_skill_canary_result, activate_skill and publish_active_skill actions.

Everything runs in temporary directories with real stores and no network. The C2 test helpers build the saved
run, the qualification and the canary. On code without C3 each test fails with a message that starts with 'gap:'.
"""
import contextlib
import hashlib
import importlib
import inspect
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from agent_rocko import agent_skill_packages as asp
from agent_rocko import learned_artifact_authority as laa
from agent_rocko import orchestrator_application_services as services
from agent_rocko.application_services import ApplicationServiceError

try:  # AR loads each test file as a top-level module from this directory
    import test_cycle13_c2_skill_qualify_canary as c2
except ImportError:  # a run from the source root reaches the same file through the package
    c2 = importlib.import_module("agent_rocko.self_build_tests.test_cycle13_c2_skill_qualify_canary")

RESULT, ACTIVATE, PUBLISH = "record_skill_canary_result", "activate_skill", "publish_active_skill"
ACTIONS = (RESULT, ACTIVATE, PUBLISH)
OWNER, BASE, ART, DEV, ASSIGN = c2.OWNER, c2.BASE, c2.ART, c2.DEV, c2.ASSIGN
PERSON, MODEL, AGENT, OPERATION = c2.PERSON, c2.MODEL, c2.AGENT, c2.OPERATION
NAME, TOOL = "demo-skill", "repository.read_range"
PACKAGE = "skill-package.demo-skill.0123456789abcdef"
EVIDENCE = [hashlib.sha256(name.encode("utf-8")).hexdigest() for name in ASSIGN]
R_REQUEST = {"capsule_id": OWNER, "artifact_id": ART, "assignment_id": ASSIGN[0], "passed": True,
             "evidence_sha256": EVIDENCE[0]}
A_REQUEST = {"capsule_id": OWNER, "artifact_id": ART}
P_REQUEST = {"capsule_id": OWNER, "package_id": PACKAGE, "artifact_id": ART,
             "allowed_roles": ["worker.repository-author"], "required_authorities": ["repository.read"],
             "approved_tools": [TOOL]}
REQUESTS = {RESULT: R_REQUEST, ACTIVATE: A_REQUEST, PUBLISH: P_REQUEST}


def _published_rows(packages):
    with contextlib.closing(sqlite3.connect(packages.database_path)) as db:
        return db.execute("SELECT package_id,learned_artifact_id,review_json FROM published_skills").fetchall()


def _stub_publish(function, request, reviewer_id="gate-reviewer"):
    """C5: bind a stub saved, approved review of the gate reviewer for exactly this publication, as test_cycle16
    does. The review keywords are passed only when `function` accepts them, so code without C5 sees its old call."""
    if "review_reader" not in inspect.signature(function).parameters:
        return {}
    binding = importlib.import_module("agent_rocko.skill_review_binding")
    record = {"role": "reviewer", "capsule_id": reviewer_id, "verdict": "approved", "summary_verified": True,
              "summary": binding.approval_token("publication_sha256", binding.publication_sha256(request))}
    return {"review_operation_id": "op-1", "review_workload_id": "w-1", "review_reader": lambda *ref: record}


@contextlib.contextmanager
def stub_saved_review(request):
    """C5: yield the request fields naming a saved review, with the host's reader replaced by the stub."""
    try:
        binding = importlib.import_module("agent_rocko.skill_review_binding")
    except ImportError:  # code without C5 takes the old request
        yield {}
        return
    kwargs = _stub_publish(importlib.import_module("agent_rocko.skill_activation").publish_active_skill, request)
    with mock.patch.object(binding, "read_saved_review", lambda fabric, principal, *ref: kwargs["review_reader"](*ref)):
        yield {name: kwargs[name] for name in ("review_operation_id", "review_workload_id")} if kwargs else {}


class C3Tests(unittest.TestCase):
    # The C2 helpers, reused as they are: a temporary root, a saved run, qualification and the canary start.
    _mod = c2.C2Tests._mod
    _suite = c2.C2Tests._suite
    _root = c2.C2Tests._root
    _save_run = c2.C2Tests._save_run
    _ready = c2.C2Tests._ready
    _qualify = c2.C2Tests._qualify
    _canary = c2.C2Tests._canary
    _status = c2.C2Tests._status
    _refused_early = c2.C2Tests._refused_early

    def _c3(self):
        try:
            return importlib.import_module("agent_rocko.skill_activation")
        except ImportError as error:
            self.fail(f"gap: skill_activation is missing ({error})")

    def _in_canary(self):
        """C2's stores with the candidate qualified from a passing run and its three-assignment canary begun."""
        root, packages = self._ready()
        self._qualify(packages)
        self._canary(packages)
        return root, packages

    def _result(self, packages, index=0, **change):
        values = {**R_REQUEST, "assignment_id": ASSIGN[index], "evidence_sha256": EVIDENCE[index], **change}
        return self._c3().record_canary_result(packages, **values)

    def _all_pass(self, packages, artifact_id=ART):
        return [self._result(packages, index, artifact_id=artifact_id) for index in range(len(ASSIGN))]

    def _activate(self, packages, **change):
        return self._c3().activate_skill(packages, **{**A_REQUEST, **change})

    def _package(self, root, packages, *, name=NAME, importer_id="importer-1"):
        folder = Path(root) / "source" / importer_id / name
        folder.mkdir(parents=True)
        meta = {"owner_capsule_id": OWNER, "captured_by": importer_id, "status": "inert_candidate"}
        (folder / "SKILL.md").write_text(
            "---\nname: " + name + "\ndescription: Demo\nallowed-tools: " + TOOL + "\nmetadata: "
            + json.dumps(meta) + "\n---\n\nReply with one raw JSON object.\n", encoding="utf-8")
        package, _ = packages.import_package(folder, allowed_root=folder.parent, importer_id=importer_id,
                                             imported_at_ns=1, candidate_owner=OWNER)
        return package

    def _real(self, *, stage="active", importer_id="importer-1"):
        """The real package authority: an imported package sent to qualification, then taken up to `stage`."""
        from agent_rocko import skill_candidate_qualification as proposing
        root = self._root()
        packages = asp.AgentSkillPackageAuthority(root, laa.LearnedArtifactAuthority(root))
        package = self._package(root, packages, importer_id=importer_id)
        artifact_id = proposing.propose_candidate(
            packages, OWNER, package_id=package.package_id,
            expected_package_sha256=package.package_manifest_sha256)["learned_artifact_id"]
        self.assertEqual(artifact_id, f"skill.{NAME}.{package.package_manifest_sha256[:16]}")
        self._save_run(packages, artifact_id=artifact_id)
        c2._admit(root, DEV, "development")
        self._qualify(packages, artifact_id=artifact_id)
        self._canary(packages, artifact_id=artifact_id)
        if stage == "active":
            self._all_pass(packages, artifact_id)
            self._activate(packages, artifact_id=artifact_id)
        request = {**P_REQUEST, "package_id": package.package_id, "artifact_id": artifact_id}
        return root, packages, package, request

    def _publish(self, packages, request, **change):
        function = self._c3().publish_active_skill
        values = {**request, "reviewer_id": "gate-reviewer", **change}
        if "reviewer_id" not in change:  # a caller named on purpose is tested without a saved review
            values.update(_stub_publish(function, values))
        return function(packages, **values)

    def _activated_at(self, packages, artifact_id):
        """The saved time of the canary-to-active transition, straight from the learned store's ledger."""
        times = [item["observed_at_ns"] for item in packages.learned_artifacts.transition_snapshot(artifact_id)
                 if (item["from_status"], item["to_status"]) == ("canary", "active")]
        self.assertEqual(len(times), 1)
        return times[0]

    # who may call
    def test_actions_are_person_only_and_hidden_from_models(self):
        self._c3()
        for action in ACTIONS:
            self.assertIn(action, services.ORCHESTRATOR_MANAGEMENT_ACTIONS)
            self.assertIn(action, services._PERSON_ONLY_MANAGEMENT_ACTIONS)
            self.assertIn(action, services._discoverable_actions(PERSON))
            self.assertLessEqual(len(action), 32)
            for caller in (MODEL, AGENT, OPERATION):
                self.assertNotIn(action, services._discoverable_actions(caller))
        order = services.ORCHESTRATOR_MANAGEMENT_ACTIONS
        start = order.index("begin_skill_canary")
        self.assertEqual(order[start + 1:start + 4], ACTIONS)

    def test_model_and_agent_calls_are_refused_before_anything_runs(self):
        self._c3()
        for action in ACTIONS:
            for caller in (MODEL, AGENT, OPERATION):
                packages = mock.Mock()
                manage, fabric = c2._manage(packages)
                # Even a malformed request is refused for who is calling, before it is looked at.
                for request in (REQUESTS[action], {"capsule_id": "bad id", "stray": 1}):
                    with self.assertRaises(ApplicationServiceError) as refused:
                        manage(caller, {"action": action, **request})
                    self.assertEqual(refused.exception.code, "orchestrators.manage.permission_denied")
                    self.assertEqual((packages.mock_calls, fabric.permissions), ([], []))

    # malformed requests
    def test_bad_result_requests_are_refused_before_permission_or_disk(self):
        self._c3()
        for change in ({"capsule_id": "bad id"}, {"capsule_id": None}, {"artifact_id": "../x y"},
                       {"artifact_id": 7}, {"assignment_id": None}, {"assignment_id": "a b"},
                       {"assignment_id": ["assign-1"]}, {"passed": None}, {"passed": 1}, {"passed": 0},
                       {"passed": "true"}, {"evidence_sha256": None}, {"evidence_sha256": "a" * 63},
                       {"evidence_sha256": "A" * 64}, {"evidence_sha256": "g" * 64},
                       {"evidence_sha256": ["a" * 64]}, {"assignment_ids": ASSIGN}, {"observed_at_ns": 5},
                       {"reviewer_id": "user"}):
            self._refused_early(RESULT, R_REQUEST, **change)

    def test_bad_activate_requests_are_refused_before_permission_or_disk(self):
        self._c3()
        for change in ({"capsule_id": "bad id"}, {"capsule_id": None}, {"artifact_id": None},
                       {"artifact_id": "a b"}, {"artifact_id": "a" * 257}, {"passed": True},
                       {"package_id": PACKAGE}, {"force": True}, {"assignment_id": ASSIGN[0]}):
            self._refused_early(ACTIVATE, A_REQUEST, **change)

    def test_bad_publish_requests_are_refused_before_permission_or_disk(self):
        self._c3()
        many = [f"role-{n}" for n in range(17)]
        for change in ({"capsule_id": "bad id"}, {"artifact_id": None}, {"package_id": None},
                       {"package_id": "Skill-Package.X"}, {"package_id": "a/b"}, {"package_id": "p" * 129},
                       {"allowed_roles": None}, {"allowed_roles": []}, {"allowed_roles": "worker"},
                       {"allowed_roles": ["worker", "worker"]}, {"allowed_roles": ["Worker"]},
                       {"allowed_roles": ["worker", 3]}, {"allowed_roles": many},
                       {"required_authorities": None}, {"required_authorities": []},
                       {"required_authorities": ["a b"]}, {"required_authorities": ["x", "x"]},
                       {"required_authorities": many}, {"approved_tools": None}, {"approved_tools": TOOL},
                       {"approved_tools": [TOOL, TOOL]}, {"approved_tools": ["bad tool"]},
                       {"approved_tools": [TOOL, 3]}, {"approved_tools": [f"tool_{n}" for n in range(17)]},
                       {"evidence_sha256": ["a" * 64]}, {"evidence_sha256": "a" * 64}, {"reviewer_id": "user"},
                       {"approved": True}, {"observed_at_ns": 5}):
            self._refused_early(PUBLISH, P_REQUEST, **change)

    def test_array_bounds_are_accepted_at_their_edges(self):
        module = self._c3()
        full = [f"item-{n}" for n in range(16)]
        request = module.validate_publish_request({**P_REQUEST, "allowed_roles": full,
                                                   "required_authorities": full, "approved_tools": []})
        self.assertEqual((len(request["allowed_roles"]), len(request["required_authorities"]),
                          request["approved_tools"]), (16, 16, ()))
        tools = [f"tool_{n}" for n in range(16)]
        self.assertEqual(len(module.validate_publish_request({**P_REQUEST, "approved_tools": tools})
                             ["approved_tools"]), 16)
        self.assertEqual(module.CANARY_RESULT_FIELDS, frozenset({"action", *R_REQUEST}))
        self.assertEqual(module.ACTIVATE_FIELDS, frozenset({"action", *A_REQUEST}))
        self.assertEqual(module.PUBLISH_FIELDS, frozenset({"action", *P_REQUEST}))

    # unknown or someone else's artifact
    def test_unknown_or_foreign_artifact_is_refused(self):
        self._c3()
        root, packages = self._in_canary()
        packages.load = mock.Mock()
        before = c2._tree(root)
        for change in ({"artifact_id": "skill.demo.unknown"}, {"capsule_id": "someone-else"},
                       {"artifact_id": BASE, "capsule_id": "someone-else"}):
            with self.assertRaisesRegex(ValueError, "Skill candidate is not available"):
                self._result(packages, **change)
            with self.assertRaisesRegex(ValueError, "Skill candidate is not available"):
                self._activate(packages, **change)
            with self.assertRaisesRegex(ValueError, "Skill candidate is not available"):
                self._publish(packages, P_REQUEST, **change)
        self.assertEqual((c2._tree(root), packages.load.mock_calls), (before, []))

    # canary results
    def test_passing_results_are_recorded_and_never_activate(self):
        self._c3()
        root, packages = self._in_canary()
        learned = packages.learned_artifacts
        first = self._result(packages, 0, clock_ns=lambda: 900)
        self.assertEqual((first["schema_version"], first["status"], first["replayed"], first["passed"]),
                         (1, "canary", False, True))
        self.assertEqual((first["assignment_count"], first["pending_assignments"], first["passed_assignments"],
                          first["failed_assignments"], first["ready_to_activate"]), (3, 2, 1, 0, False))
        self.assertEqual((first["activation_performed"], first["publication_performed"]), (False, False))
        self.assertEqual(first["revision"], learned.state(ART).revision)
        row = learned.canary_snapshot(ART)[0]
        self.assertEqual((row["status"], row["evidence_sha256"], row["observed_at_ns"]),
                         ("passed", EVIDENCE[0], 900))
        last = [self._result(packages, index) for index in (1, 2)][-1]
        self.assertEqual((last["pending_assignments"], last["passed_assignments"], last["ready_to_activate"]),
                         (0, 3, True))
        # Recording never activates: still a canary, and the baseline still serves the skill name.
        self.assertEqual((last["status"], self._status(packages), self._status(packages, BASE)),
                         ("canary", "canary", "active"))
        self.assertEqual(learned.resolve("skill", "demo").artifact_id, BASE)
        self.assertEqual([item["to_status"] for item in learned.transition_snapshot(ART)],
                         ["shadow", "qualified", "canary"])
        self.assertLess(len(json.dumps(last)), 4096)

    def test_repeated_result_replays_and_a_different_one_collides(self):
        self._c3()
        root, packages = self._in_canary()
        first = self._result(packages, 0, clock_ns=lambda: 900)
        before = c2._tree(root)
        again = self._result(packages, 0, clock_ns=lambda: 999)
        self.assertEqual(again, {**first, "replayed": True})
        with self.assertRaises(laa.LearnedArtifactConflict):
            self._result(packages, 0, evidence_sha256="b" * 64)
        with self.assertRaises(laa.LearnedArtifactConflict):
            self._result(packages, 0, passed=False)
        with self.assertRaisesRegex(laa.LearnedArtifactError, "not in the canary set"):
            self._result(packages, 0, assignment_id="assign-9")
        self.assertEqual((c2._tree(root), self._status(packages)), (before, "canary"))

    def test_result_is_refused_outside_the_canary_lifecycle(self):
        self._c3()
        root, packages = self._ready()
        for expected in ("shadow", "qualified"):
            before = c2._tree(root)
            with self.assertRaisesRegex(laa.LearnedArtifactError, "not in canary lifecycle"):
                self._result(packages)
            self.assertEqual((c2._tree(root), self._status(packages)), (before, expected))
            self._qualify(packages)

    def test_failing_result_rejects_and_blocks_activation(self):
        self._c3()
        root, packages = self._in_canary()
        learned = packages.learned_artifacts
        self._result(packages, 0)
        failed = self._result(packages, 1, passed=False)
        self.assertEqual((failed["status"], failed["passed"], failed["failed_assignments"],
                          failed["ready_to_activate"], failed["activation_performed"]),
                         ("rejected", False, 1, False, False))
        self.assertEqual(self._status(packages), "rejected")
        before = c2._tree(root)
        with self.assertRaisesRegex(ValueError, "Only a skill candidate in canary"):
            self._activate(packages)
        with self.assertRaisesRegex(laa.LearnedArtifactError, "rejected canary cannot accept"):
            self._result(packages, 2)
        self.assertEqual(self._result(packages, 1, passed=False), {**failed, "replayed": True})
        self.assertEqual(c2._tree(root), before)
        self.assertEqual((self._status(packages), learned.resolve("skill", "demo").artifact_id), ("rejected", BASE))
        self.assertNotIn("active", [item["to_status"] for item in learned.transition_snapshot(ART)])

    # activation
    def test_activation_is_refused_with_a_pending_assignment(self):
        self._c3()
        root, packages = self._in_canary()
        learned = packages.learned_artifacts
        for index in (None, 0, 1):
            if index is not None:
                self._result(packages, index)
            before = c2._tree(root)
            with self.assertRaisesRegex(laa.LearnedArtifactError, "all canary assignments must pass"):
                self._activate(packages)
            self.assertEqual((c2._tree(root), self._status(packages)), (before, "canary"))
        self.assertEqual(learned.resolve("skill", "demo").artifact_id, BASE)

    def test_activation_is_refused_before_canary(self):
        self._c3()
        root, packages = self._ready()
        for expected in ("shadow", "qualified"):
            before = c2._tree(root)
            with self.assertRaisesRegex(ValueError, "Only a skill candidate in canary"):
                self._activate(packages)
            self.assertEqual((c2._tree(root), self._status(packages)), (before, expected))
            self._qualify(packages)

    def test_all_passed_activates_and_a_repeat_replays(self):
        self._c3()
        root, packages = self._in_canary()
        learned = packages.learned_artifacts
        evaluation = learned.state(ART).evaluation_sha256
        self._all_pass(packages)
        result = self._activate(packages, clock_ns=lambda: 950)
        self.assertEqual((result["schema_version"], result["status"], result["replayed"]), (1, "active", False))
        self.assertEqual((result["activation_performed"], result["publication_performed"]), (True, False))
        self.assertEqual((result["assignment_count"], result["passed_assignments"],
                          result["pending_assignments"]), (3, 3, 0))
        self.assertEqual((result["evaluation_sha256"], result["revision"]),
                         (evaluation, learned.state(ART).revision))
        self.assertEqual((self._status(packages), self._status(packages, BASE)), ("active", "inactive"))
        self.assertEqual(learned.resolve("skill", "demo").artifact_id, ART)
        ledger = learned.transition_snapshot(ART)
        self.assertEqual([item["to_status"] for item in ledger], ["shadow", "qualified", "canary", "active"])
        self.assertEqual((ledger[-1]["observed_at_ns"], ledger[-1]["evidence_sha256"]), (950, evaluation))
        before = c2._tree(root)
        again = self._activate(packages, clock_ns=lambda: 999)
        self.assertEqual({**again, "next_step": ""}, {**result, "replayed": True, "next_step": ""})
        # The repeat says what it did: nothing new. It makes no claim about publication.
        self.assertIn("already active", again["next_step"])
        self.assertNotIn("not published", again["next_step"])
        self.assertNotIn("unpublished", again["next_step"])
        self.assertEqual(c2._tree(root), before)
        self.assertLess(len(json.dumps(result)), 4096)

    def test_activation_is_refused_when_the_baseline_changed(self):
        self._c3()
        root, packages = self._in_canary()
        learned = packages.learned_artifacts
        self._all_pass(packages)
        with contextlib.closing(sqlite3.connect(Path(learned.root) / "learned-artifacts.sqlite3")) as db:
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        self.assertIn("learned_active_artifacts", tables)
        with contextlib.closing(sqlite3.connect(Path(learned.root) / "learned-artifacts.sqlite3")) as db:
            db.execute("UPDATE learned_active_artifacts SET artifact_id=? WHERE artifact_type='skill' "
                       "AND scope_id='demo'", (c2.OTHER,))
            db.commit()
        with self.assertRaisesRegex(laa.LearnedArtifactError, "baseline changed"):
            self._activate(packages)
        self.assertEqual(self._status(packages), "canary")

    # publication: refusals
    def test_publish_is_refused_unless_active(self):
        self._c3()
        root, packages, package, request = self._real(stage="canary")
        artifact_id = request["artifact_id"]
        for step in range(2):
            before = c2._tree(root)
            with self.assertRaisesRegex(ValueError, "Only an active skill can be published"):
                self._publish(packages, request)
            self.assertEqual((c2._tree(root), _published_rows(packages)), (before, []))
            if step == 0:
                self._all_pass(packages, artifact_id)  # every result in, still not activated
        self.assertEqual(self._status(packages, artifact_id), "canary")
        self.assertIsNone(packages.resolve_published(NAME))

    def test_publish_is_refused_for_a_wrong_artifact_or_package(self):
        self._c3()
        root, packages, package, request = self._real()
        other = self._package(root, packages, name="other-skill")
        before = c2._tree(root)
        with self.assertRaisesRegex(ValueError, "does not belong to this learned skill"):
            self._publish(packages, request, package_id=other.package_id)
        with self.assertRaises(KeyError):
            self._publish(packages, request, package_id=PACKAGE)
        # The active baseline of the same name is this owner's active skill, but it is not this package's.
        baseline = f"skill.{NAME}.absent"
        self.assertEqual(self._status(packages, baseline), "inactive")
        with self.assertRaisesRegex(ValueError, "Only an active skill can be published"):
            self._publish(packages, request, artifact_id=baseline)
        with self.assertRaisesRegex(ValueError, "Skill candidate is not available"):
            self._publish(packages, request, artifact_id=f"skill.{NAME}.{'0' * 16}")
        self.assertEqual((c2._tree(root), _published_rows(packages)), (before, []))

    def test_publish_is_refused_for_tools_the_package_did_not_request(self):
        self._c3()
        root, packages, package, request = self._real()
        self.assertEqual(package.requested_tools, (TOOL,))
        before = c2._tree(root)
        with self.assertRaisesRegex(asp.AgentSkillPackageError, "tools not requested"):
            self._publish(packages, request, approved_tools=[TOOL, "repository.search"])
        self.assertEqual((c2._tree(root), _published_rows(packages)), (before, []))

    def test_publish_is_refused_when_the_reviewer_imported_the_package(self):
        self._c3()
        root, packages, package, request = self._real(importer_id="gate-reviewer")
        before = c2._tree(root)
        with self.assertRaisesRegex(asp.AgentSkillPackageError, "importer cannot approve"):
            self._publish(packages, request)
        self.assertEqual((c2._tree(root), _published_rows(packages)), (before, []))

    def test_publish_is_refused_for_a_reviewer_who_is_not_the_gate_reviewer(self):
        self._c3()
        root, packages, package, request = self._real()
        before = c2._tree(root)
        # C5: the direct path fails fast, before the package authority, unless the caller is the gate reviewer.
        try:
            self._publish(packages, request, reviewer_id="someone-else")
        except asp.AgentSkillPackageError as error:
            self.fail(f"gap: the package authority, not the direct path, refused a non-gate reviewer ({str(error)[:80]})")
        except PermissionError as refused:
            self.assertIn("only for the skill's gate reviewer", str(refused))
        else:
            self.fail("gap: a caller who is not the gate reviewer published without a saved review")
        # A sign-in the publication review cannot name is refused in plain words.
        for reviewer_id in ("first-party-ui:owner-" + "0" * 32, "capsule/rocko", None, 7):
            with self.assertRaisesRegex(PermissionError, "cannot be named as a skill publication reviewer"):
                self._publish(packages, request, reviewer_id=reviewer_id)
        self.assertEqual((c2._tree(root), _published_rows(packages)), (before, []))

    def test_package_authority_refuses_a_reviewer_who_differs_from_the_h5_evidence(self):
        """The package authority's own guard, reached past the early refusal: a request that binds a saved,
        approved review but whose reviewer is not the gate reviewer of the H5 evidence is still refused."""
        self._c3()
        root, packages, package, request = self._real()
        before = c2._tree(root)
        function = self._c3().publish_active_skill
        values = {**request, "reviewer_id": "someone-else", **_stub_publish(function, request, "someone-else")}
        try:
            binding = importlib.import_module("agent_rocko.skill_review_binding")
        except ImportError:  # code without C5 sends the old call straight to the package authority
            binding = None
        try:
            if binding is None:
                function(packages, **values)
            else:  # a binding that named a reviewer other than the gate's must still not get past the authority
                with mock.patch.object(binding, "require_review", lambda *args, **named: "someone-else"):
                    function(packages, **values)
        except asp.AgentSkillPackageError as error:
            self.assertIn("differs from H5 evidence", str(error))
        except Exception as error:
            self.fail(f"gap: the package authority did not refuse the H5 reviewer mismatch "
                      f"(raised {type(error).__name__}: {str(error)[:120]})")
        else:
            self.fail("gap: a reviewer who differs from the H5 evidence published")
        self.assertEqual((c2._tree(root), _published_rows(packages)), (before, []))

    # publication: success
    def test_publish_succeeds_and_an_identical_repeat_replays(self):
        module = self._c3()
        root, packages, package, request = self._real()
        learned, artifact_id = packages.learned_artifacts, request["artifact_id"]
        activated_at = self._activated_at(packages, artifact_id)
        result = self._publish(packages, request)
        self.assertEqual((result["schema_version"], result["status"], result["replayed"]), (1, "active", False))
        self.assertEqual((result["publication_performed"], result["activation_performed"]), (True, False))
        self.assertEqual((result["package_id"], result["artifact_id"], result["skill_name"],
                          result["reviewer_id"], result["observed_at_ns"]),
                         (package.package_id, artifact_id, NAME, "gate-reviewer", activated_at))
        self.assertEqual((result["allowed_roles"], result["required_authorities"], result["approved_tools"]),
                         (P_REQUEST["allowed_roles"], P_REQUEST["required_authorities"], [TOOL]))
        self.assertEqual(result["revision"], learned.state(artifact_id).revision)
        rows = _published_rows(packages)
        self.assertEqual([(row[0], row[1]) for row in rows], [(package.package_id, artifact_id)])
        review = json.loads(bytes(rows[0][2]))
        self.assertEqual(result["review_sha256"], hashlib.sha256(bytes(rows[0][2])).hexdigest())
        snapshot = learned.evaluation_snapshot(artifact_id)
        expected = sorted({snapshot["outcome_sha256"], snapshot["regression_sha256"], *EVIDENCE})
        self.assertEqual((review["evidence_sha256"], result["evidence_count"]), (expected, 5))
        self.assertEqual(list(module.publication_evidence(learned, artifact_id)), expected)
        self.assertEqual((review["reviewer_id"], review["approved"], review["observed_at_ns"],
                          review["learned_artifact_id"]), ("gate-reviewer", True, activated_at, artifact_id))
        skill = packages.resolve_published(NAME)
        self.assertEqual((skill.skill_id, skill.allowed_roles, skill.required_authorities),
                         (NAME, tuple(P_REQUEST["allowed_roles"]), tuple(P_REQUEST["required_authorities"])))
        # The identical request later, in another order: the same review, a replay.
        before = c2._tree(root)
        again = self._publish(packages, {**request, "allowed_roles": list(reversed(request["allowed_roles"]))})
        self.assertEqual(again, {**result, "replayed": True})
        self.assertEqual((c2._tree(root), len(_published_rows(packages))), (before, 1))
        # A repeat that changes a reviewed value is not the same review and is refused.
        for change in ({"allowed_roles": ["worker.other"]}, {"required_authorities": ["repository.write"]},
                       {"approved_tools": []}):
            with self.assertRaises(asp.AgentSkillPackageConflict, msg=str(change)):
                self._publish(packages, request, **change)
        self.assertEqual(c2._tree(root), before)
        self.assertLess(len(json.dumps(result)), 4096)

    # publication: races and replays
    def test_two_identical_publishes_at_once_both_succeed(self):
        module = self._c3()
        root, packages, package, request = self._real()
        barrier, results, errors = threading.Barrier(2), [], []

        def publish():
            try:
                barrier.wait(timeout=30)
                results.append(module.publish_active_skill(packages, **request, reviewer_id="gate-reviewer",
                                                           **_stub_publish(module.publish_active_skill, request)))
            except BaseException as error:  # reported below, in the test's own thread
                errors.append(error)

        threads = [threading.Thread(target=publish) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(([thread.is_alive() for thread in threads], errors), ([False, False], []))
        self.assertEqual(sorted(item["replayed"] for item in results), [False, True])
        first, second = sorted(results, key=lambda item: item["replayed"])
        self.assertEqual(second, {**first, "replayed": True})
        self.assertEqual(len(_published_rows(packages)), 1)

    def test_review_time_is_the_saved_activation_time_never_the_clock(self):
        module = self._c3()
        root, packages = self._root(), None
        packages = asp.AgentSkillPackageAuthority(root, laa.LearnedArtifactAuthority(root))
        package = self._package(root, packages)
        from agent_rocko import skill_candidate_qualification as proposing
        artifact_id = proposing.propose_candidate(
            packages, OWNER, package_id=package.package_id,
            expected_package_sha256=package.package_manifest_sha256)["learned_artifact_id"]
        self._save_run(packages, artifact_id=artifact_id)
        c2._admit(root, DEV, "development")
        self._qualify(packages, artifact_id=artifact_id)
        self._canary(packages, artifact_id=artifact_id)
        self._all_pass(packages, artifact_id)
        self._activate(packages, artifact_id=artifact_id, clock_ns=lambda: 424242)
        request = {**P_REQUEST, "package_id": package.package_id, "artifact_id": artifact_id}
        self.assertEqual((self._activated_at(packages, artifact_id),
                          module.saved_activation_ns(packages.learned_artifacts, artifact_id)), (424242, 424242))
        with mock.patch("time.time_ns", side_effect=AssertionError("the clock must not be read")):
            result = self._publish(packages, request)
            again = self._publish(packages, request)
        review = json.loads(bytes(_published_rows(packages)[0][2]))
        self.assertEqual((result["observed_at_ns"], review["observed_at_ns"]), (424242, 424242))
        self.assertEqual((result["replayed"], again), (False, {**result, "replayed": True}))
        # No clock can be handed in either, and an artifact with no saved canary activation has no review time.
        with self.assertRaises(TypeError):
            self._publish(packages, request, clock_ns=lambda: 5)
        with self.assertRaisesRegex(ValueError, "no saved canary activation"):
            module.saved_activation_ns(packages.learned_artifacts, f"skill.{NAME}.absent")

    def test_activation_waits_while_a_publish_is_in_progress(self):
        module = self._c3()
        root, packages, package, request = self._real()
        artifact_id, real_publish = request["artifact_id"], packages.publish_active
        seen, done, errors = {}, threading.Event(), []

        def activate():
            try:
                seen["result"] = module.activate_skill(packages, capsule_id=OWNER, artifact_id=artifact_id)
            except BaseException as error:  # reported below, in the test's own thread
                errors.append(error)
            finally:
                done.set()

        worker = threading.Thread(target=activate)

        def publish_active(package_id, review):
            # Inside the publish, after its active check: an activation started now must wait for the publish.
            worker.start()
            seen["finished_during_publish"] = done.wait(0.5)
            seen["status_at_write"] = packages.learned_artifacts.state(artifact_id).status
            return real_publish(package_id, review)

        with mock.patch.object(packages, "publish_active", side_effect=publish_active):
            result = self._publish(packages, request)
            seen["finished_before_return"] = done.is_set()
        worker.join(60)
        self.assertEqual((worker.is_alive(), errors), (False, []))
        self.assertIs(seen["finished_during_publish"], False,
                      "gap: an activation ran while a publication held the shared lock")
        self.assertEqual((seen["status_at_write"], result["status"], result["replayed"]),
                         ("active", "active", False))
        self.assertTrue(seen["result"]["replayed"])
        self.assertEqual(len(_published_rows(packages)), 1)

    def test_publish_waits_for_an_activation_and_never_publishes_an_inactive_skill(self):
        module = self._c3()
        root, packages, package, request = self._real(stage="canary")
        artifact_id, learned = request["artifact_id"], packages.learned_artifacts
        self._all_pass(packages, artifact_id)
        real_activate, real_publish = learned.activate, packages.publish_active
        seen, done, errors, written = {}, threading.Event(), [], []

        def publish():
            try:
                seen["result"] = module.publish_active_skill(packages, **request, reviewer_id="gate-reviewer",
                                                             **_stub_publish(module.publish_active_skill, request))
            except BaseException as error:  # reported below, in the test's own thread
                errors.append(error)
            finally:
                done.set()

        worker = threading.Thread(target=publish)

        def activate(*args, **kwargs):
            # Inside the activation, before the artifact is active: a publish started now must wait.
            worker.start()
            seen["finished_during_activation"] = done.wait(0.5)
            return real_activate(*args, **kwargs)

        def publish_active(package_id, review):
            written.append(learned.state(artifact_id).status)
            return real_publish(package_id, review)

        with mock.patch.object(learned, "activate", side_effect=activate), \
                mock.patch.object(packages, "publish_active", side_effect=publish_active):
            activated = self._activate(packages, artifact_id=artifact_id)
            worker.join(60)
        self.assertEqual((worker.is_alive(), errors), (False, []))
        self.assertIs(seen["finished_during_activation"], False,
                      "gap: a publication ran while an activation held the shared lock")
        # The publish saw the finished activation: the package authority was only ever handed an active skill.
        self.assertEqual((activated["status"], written, seen["result"]["replayed"]), ("active", ["active"], False))
        self.assertEqual(len(_published_rows(packages)), 1)

    def test_publish_is_refused_when_the_skill_is_no_longer_active_after_the_write(self):
        self._c3()
        root, packages, package, request = self._real()
        learned, real_publish = packages.learned_artifacts, packages.publish_active

        def publish_active(package_id, review):
            answer = real_publish(package_id, review)
            # Something outside this module (a rollback, say) took the skill out of service during the write.
            with contextlib.closing(sqlite3.connect(Path(learned.root) / "learned-artifacts.sqlite3")) as db:
                db.execute("UPDATE learned_active_artifacts SET artifact_id=? WHERE artifact_type='skill' "
                           "AND scope_id=?", (f"skill.{NAME}.absent", NAME))
                db.commit()
            return answer

        with mock.patch.object(packages, "publish_active", side_effect=publish_active):
            with self.assertRaisesRegex(laa.LearnedArtifactConflict, "stopped being active"):
                self._publish(packages, request)
        manage, _ = c2._manage(packages)
        with self.assertRaises(ApplicationServiceError) as refused, stub_saved_review(request) as saved_review:
            manage(PERSON, {"action": PUBLISH, **request, **saved_review})
        self.assertNotEqual(refused.exception.code, "orchestrators.manage.permission_denied")

    def test_activation_replay_after_publication_does_not_say_unpublished(self):
        self._c3()
        root, packages, package, request = self._real()
        artifact_id = request["artifact_id"]
        self._publish(packages, request)
        self.assertIsNotNone(packages.resolve_published(NAME))
        before = c2._tree(root)
        again = self._activate(packages, artifact_id=artifact_id)
        self.assertEqual((again["replayed"], again["status"], again["publication_performed"]),
                         (True, "active", False))
        words = again["next_step"].lower()
        self.assertIn("no new activation", words)
        self.assertIn("already active", words)
        for claim in ("not published", "unpublished", "not yet published", "has not been published"):
            self.assertNotIn(claim, words)
        self.assertEqual(c2._tree(root), before)

    def test_caller_cannot_inject_evidence_or_reviewer(self):
        module = self._c3()
        root, packages, package, request = self._real()
        before = c2._tree(root)
        with self.assertRaises(TypeError):
            module.publish_active_skill(packages, **request, reviewer_id="gate-reviewer", evidence_sha256=("f" * 64,))
        manage, fabric = c2._manage(packages)
        for extra in ({"evidence_sha256": ["f" * 64]}, {"reviewer_id": "someone-else"}, {"approved": False},
                      {"observed_at_ns": 1}):
            with self.assertRaises(ApplicationServiceError) as refused:
                manage(PERSON, {"action": PUBLISH, **request, **extra})
            self.assertEqual(refused.exception.code, "orchestrators.manage.invalid_request")
        self.assertEqual((c2._tree(root), fabric.permissions, _published_rows(packages)), (before, [], []))
        with stub_saved_review(request) as saved_review:
            manage(PERSON, {"action": PUBLISH, **request, **saved_review})
        review = json.loads(bytes(_published_rows(packages)[0][2]))
        snapshot = packages.learned_artifacts.evaluation_snapshot(request["artifact_id"])
        self.assertEqual(review["evidence_sha256"],
                         sorted({snapshot["outcome_sha256"], snapshot["regression_sha256"], *EVIDENCE}))
        self.assertNotIn("f" * 64, review["evidence_sha256"])
        self.assertEqual(review["reviewer_id"], "gate-reviewer")

    def test_evidence_of_a_very_large_canary_stays_within_the_review_bound(self):
        module = self._c3()
        rows = tuple({"assignment_id": f"assign-{n:03d}", "status": "passed",
                      "evidence_sha256": hashlib.sha256(str(n).encode()).hexdigest(), "observed_at_ns": 1}
                     for n in range(256))
        learned = NS(evaluation_snapshot=lambda _: {"outcome_sha256": "a" * 64, "regression_sha256": "b" * 64},
                     canary_snapshot=lambda _: rows)
        folded = module.publication_evidence(learned, ART)
        self.assertEqual((len(folded), "a" * 64 in folded, "b" * 64 in folded), (3, True, True))
        learned.canary_snapshot = lambda _: rows[:254]
        self.assertEqual(len(module.publication_evidence(learned, ART)), 256)
        changed = rows[:255] + ({**rows[255], "evidence_sha256": "c" * 64},)
        learned.canary_snapshot = lambda _: changed
        self.assertNotEqual(module.publication_evidence(learned, ART), folded)

    # through the real manage handler
    def test_person_records_activates_and_publishes_through_manage(self):
        self._c3()
        root, packages, package, request = self._real(stage="canary")
        artifact_id, learned = request["artifact_id"], packages.learned_artifacts
        manage, fabric = c2._manage(packages)
        ids = {"capsule_id": OWNER, "artifact_id": artifact_id}
        for index, assignment_id in enumerate(ASSIGN):
            recorded = manage(PERSON, {"action": RESULT, **ids, "assignment_id": assignment_id, "passed": True,
                                       "evidence_sha256": EVIDENCE[index]})
            self.assertEqual((recorded["status"], recorded["activation_performed"]), ("canary", False))
            self.assertIsNone(packages.resolve_published(NAME))
        self.assertTrue(recorded["ready_to_activate"])
        self.assertEqual(learned.resolve("skill", NAME).artifact_id, f"skill.{NAME}.absent")
        activated = manage(PERSON, {"action": ACTIVATE, **ids})
        self.assertEqual((activated["status"], activated["activation_performed"],
                          activated["publication_performed"]), ("active", True, False))
        self.assertEqual(learned.resolve("skill", NAME).artifact_id, artifact_id)
        self.assertIsNone(packages.resolve_published(NAME))
        self.assertEqual(_published_rows(packages), [])
        with stub_saved_review(request) as saved_review:
            published = manage(PERSON, {"action": PUBLISH, **request, **saved_review})
        self.assertEqual((published["publication_performed"], published["replayed"], published["reviewer_id"]),
                         (True, False, "gate-reviewer"))
        self.assertEqual(fabric.permissions, [("gate-reviewer", OWNER, "publish_content")] * 5)
        skill = packages.resolve_published(NAME)
        self.assertIsNotNone(skill)
        self.assertEqual((skill.skill_id, skill.instructions, skill.allowed_roles, skill.qualified, skill.enabled),
                         (NAME, package.instructions, tuple(P_REQUEST["allowed_roles"]), True, True))
        metadata = packages.resolve_published_metadata(NAME)
        self.assertEqual((metadata.package_id, metadata.learned_artifact_id, metadata.reviewer_id,
                          metadata.approved_tools), (package.package_id, artifact_id, "gate-reviewer", (TOOL,)))
        with stub_saved_review(request) as saved_review:
            self.assertTrue(manage(PERSON, {"action": PUBLISH, **request, **saved_review})["replayed"])
        self.assertTrue(manage(PERSON, {"action": ACTIVATE, **ids})["replayed"])

    def test_manage_reports_authority_refusals_as_conflicts(self):
        self._c3()
        root, packages, package, request = self._real(stage="canary")
        manage, _ = c2._manage(packages)
        before = c2._tree(root)
        with self.assertRaises(ApplicationServiceError) as refused:
            manage(PERSON, {"action": ACTIVATE, "capsule_id": OWNER, "artifact_id": request["artifact_id"]})
        self.assertEqual(refused.exception.code, "orchestrators.manage.conflict")
        with self.assertRaises(ApplicationServiceError) as refused:
            manage(PERSON, {"action": PUBLISH, **request})
        self.assertEqual(refused.exception.code, "orchestrators.manage.invalid_request")
        self.assertEqual((c2._tree(root), self._status(packages, request["artifact_id"])), (before, "canary"))


def test_c3_actions_are_registered_as_person_only():
    for action in ACTIONS:
        assert action in services.ORCHESTRATOR_MANAGEMENT_ACTIONS, "gap: " + action + " is not a management action"
        assert action in services._PERSON_ONLY_MANAGEMENT_ACTIONS, "gap: " + action + " is not person-only"


if __name__ == "__main__":
    unittest.main()
