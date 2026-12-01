"""C5: an independent reviewer capsule signs the gate and the publication; the person's UI only binds to it.

Real authorities in temporary directories, no network; saved workflow reviews come from a fake fabric reader shaped
like the host's operation output. A review approves one action for one digest only by holding the exact token
approve-qualify:<run_sha256> or approve-publish:<publication_sha256>. Only modules that existed before C5 are
imported at the top; the binding is imported inside the tests that need it. On code without C5 every test fails
with a message that starts with 'gap:'.
"""
import hashlib
import importlib
import json
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from agent_rocko import agent_skill_packages as asp
from agent_rocko import learned_artifact_authority as laa
from agent_rocko.application_services import ApplicationServiceError

try:  # AR loads each test file as a top-level module from this directory
    import test_cycle14_c3_skill_activate_publish as c3
except ImportError:  # a run from the source root reaches the same file through the package
    c3 = importlib.import_module("agent_rocko.self_build_tests.test_cycle14_c3_skill_activate_publish")
c2 = c3.c2

OWNER, DEV, ROUTE, REVIEWER, IMPORTER = c2.OWNER, c2.DEV, c2.ROUTE, "c11-c1-reviewer-sol", "importer-1"
UI_ID = "first-party-ui:owner-" + "0" * 32
UI = NS(coordination_action=None, operation_id=None, mediated_tool_call=False,
        principal=NS(principal_id=UI_ID, authenticated=True, remote=False))
EVALUATE, QUALIFY, PUBLISH = "evaluate_skill_candidate", "qualify_skill_candidate", "publish_active_skill"
PACKAGES_SHA256 = "ae377660fdf4bf3992e2e8faefade56ff8cb5a6fddeb742d6ede588cbd7655a3"
DENIED = "orchestrators.manage.permission_denied"
Q_TOKEN, P_TOKEN = "approve-qualify:", "approve-publish:"


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _publication_sha256(request):
    """The publication digest, worked out here from the request alone: the handler must report the same one."""
    body = {"artifact_id": request["artifact_id"], "package_id": request["package_id"],
            **{name: sorted(request[name]) for name in ("allowed_roles", "required_authorities", "approved_tools")}}
    return _sha(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _reviews(fabric, rows):
    """Saved workflow reviews as the host records them: {workload_id: (capsule, verdict, summary, role)}."""
    saved = {}
    for workload_id, (capsule_id, verdict, summary, role) in rows.items():
        text = json.dumps({"verdict": verdict, "summary": summary})
        saved[workload_id] = (text, {"workload_id": workload_id, "role": role, "capsule_id": capsule_id,
                                     "artifact": {"sha256": _sha(text)}, "review_error": None,
                                     "review": {"verdict": verdict, "summary_sha256": _sha(summary)}})
    if "forged" in saved:  # the text no longer matches the host's record
        saved["forged"][1]["review"]["summary_sha256"] = "0" * 64

    def output(operation_id, workload_id, *, principal_id, offset, limit):
        if workload_id not in saved:
            raise ValueError("No saved output for that workload ID")
        text, receipt = saved[workload_id]
        return {"content": text[offset:offset + limit], "artifact": receipt["artifact"], "complete": True,
                "next_offset": None}

    fabric.operation_output = output
    fabric.operation = lambda operation_id: {"outputs": {key: value[1] for key, value in saved.items()}}


def _approved(summary):
    return (REVIEWER, "approved", summary, "reviewer")


def _rows(token, digest, other_token):
    """One good review and every way a review must not count, for the action whose token is `token`."""
    cites = "Checked the saved evidence. " + token + digest + " and nothing else."
    return {"good": _approved(cites), "other": ("someone-else", "approved", cites, "reviewer"),
            "rejected": (REVIEWER, "rejected", cites, "reviewer"), "worker": (REVIEWER, "approved", cites, "worker"),
            "uncited": _approved("Looks fine to me."), "forged": _approved(cites),
            "bare": _approved("Checked the saved evidence for " + digest + " and approve."),
            "named": _approved("run_sha256=" + digest + " publication_sha256=" + digest),
            "crossed": _approved(other_token + digest),  # the other action's token for this digest
            "prefixed": _approved("not-" + token + digest), "longer": _approved(token + digest + "0"),
            "quoted": _approved("The token would be `" + token + "<digest>`, digest " + digest + ".")}


BAD_REVIEWS = ("other", "rejected", "worker", "uncited", "forged", "bare", "named", "crossed", "prefixed", "longer",
               "quoted", "absent")


class _Resolver:
    calls = 0

    def resolve(self, model_route_ref, *, capsule_id, dispatch_id):
        self.calls += 1
        return NS(execute=lambda request, cancellation=None: NS(content="{}", latency_ms=1.0))


class C5Tests(unittest.TestCase):
    longMessage = False
    _root, _save_run, _mod, _suite = c2.C2Tests._root, c2.C2Tests._save_run, c2.C2Tests._mod, c2.C2Tests._suite
    _package, _c3, _result, _all_pass = c3.C3Tests._package, c3.C3Tests._c3, c3.C3Tests._result, c3.C3Tests._all_pass

    def _binding(self):
        try:
            return importlib.import_module("agent_rocko.skill_review_binding")
        except ImportError as error:
            self.fail(f"gap: skill_review_binding is missing ({error})")

    def _candidate(self, reviewer=REVIEWER, run_id="run-1"):
        """The real package authority: an imported package sent to qualification, with one saved passing run."""
        from agent_rocko import skill_candidate_qualification as proposing
        root = self._root()
        packages = asp.AgentSkillPackageAuthority(root, laa.LearnedArtifactAuthority(root))
        package = self._package(root, packages, importer_id=IMPORTER)
        artifact_id = proposing.propose_candidate(
            packages, OWNER, package_id=package.package_id,
            expected_package_sha256=package.package_manifest_sha256)["learned_artifact_id"]
        run = self._save_run(packages, run_id, artifact_id=artifact_id, reviewer_id=reviewer) if run_id else None
        c2._admit(root, DEV, "development")
        qualify = {"capsule_id": OWNER, "artifact_id": artifact_id, "run_id": "run-1", "failure_case_ids": [DEV]}
        run_sha256 = run and _sha(json.dumps(run.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        return root, packages, package, qualify, run_sha256

    def _activate(self, packages, artifact_id):
        """Canary, every assignment passing, activation: the steps between a qualification and a publication."""
        self._mod().begin_canary(packages, capsule_id=OWNER, artifact_id=artifact_id, assignment_ids=c2.ASSIGN)
        self._all_pass(packages, artifact_id)
        self._c3().activate_skill(packages, capsule_id=OWNER, artifact_id=artifact_id)

    def _call(self, manage, caller, request):
        """One call of the real manage handler: (refusal code or None, refusal text, result). Never raises."""
        try:
            return None, "", manage(caller, request)
        except ApplicationServiceError as refused:
            return refused.code, str(refused), None
        except Exception as error:  # any other failure is reported as a gap, never as a test error
            return "raised " + type(error).__name__, str(error), None

    def _denied(self, manage, caller, request, cites=None, why="was not refused as a permission"):
        code, text, _ = self._call(manage, caller, request)
        shown = {key: value for key, value in request.items() if key in ("action", "review_workload_id")}
        self.assertEqual(code, DENIED, f"gap: {shown} {why} (got {code})")
        if cites:
            self.assertIn(cites, text, "gap: the refusal does not state the exact token to cite")

    def _done(self, manage, caller, request, why):
        code, text, result = self._call(manage, caller, request)
        self.assertIsNone(code, f"gap: {why} ({code}: {text[:160]})")
        return result

    def test_evaluate_names_the_nominated_reviewer_and_refuses_dependent_ones(self):
        binding = self._binding()
        runs, _ = self._suite()
        root, packages, package, qualify, _ = self._candidate(run_id=None)
        request = {"capsule_id": OWNER, "artifact_id": qualify["artifact_id"], "model_route_ref": ROUTE}
        resolver, before = _Resolver(), c2._tree(root)
        for bad in ("user", "rocko", IMPORTER):  # the person, the master agent (the proposer here), the importer
            with self.assertRaises(PermissionError, msg=f"gap: {bad} could be nominated as reviewer"):
                runs.evaluate_candidate(packages, resolver, run_id="run-n", reviewer_id=UI_ID,
                                        reviewer_capsule_id=bad, **request)
        with self.assertRaises(PermissionError, msg="gap: the proposer could be nominated"):
            binding.require_independent("agent-7", proposer_id="agent-7", importer_id=None)
        self.assertEqual((resolver.calls, c2._tree(root)), (0, before), "gap: a refused nomination touched storage")
        result = runs.evaluate_candidate(packages, resolver, run_id="run-n", reviewer_id=UI_ID,
                                         reviewer_capsule_id=REVIEWER, **request)
        saved = runs.SkillSuiteRunStore(packages.learned_artifacts.root).load("run-n")
        self.assertEqual((result["reviewer_id"], saved.gate.reviewer_id), (REVIEWER, REVIEWER),
                         "gap: the gate does not name the nominated reviewer")
        self.assertEqual(result["run_sha256"], _sha(json.dumps(saved.as_dict(), ensure_ascii=False, sort_keys=True,
                                                               separators=(",", ":"))))

    def test_replay_refuses_a_saved_reserved_reviewer_without_a_nominee(self):
        self._binding()
        runs, _ = self._suite()
        root, packages, package, qualify, _ = self._candidate(reviewer="user")  # a legacy run signed by the person
        request = {"capsule_id": OWNER, "artifact_id": qualify["artifact_id"], "model_route_ref": ROUTE}
        resolver = _Resolver()
        try:
            runs.evaluate_candidate(packages, resolver, run_id="run-1", reviewer_id="gate-reviewer", **request)
        except PermissionError:
            pass
        except Exception as error:
            self.fail(f"gap: a legacy run replay raised {type(error).__name__}: {str(error)[:120]}")
        else:
            self.fail("gap: a saved run whose gate reviewer is 'user' was replayed without a nominee")
        self.assertEqual(resolver.calls, 0, "gap: a route was resolved for a refused replay")
        self._save_run(packages, "run-2", artifact_id=qualify["artifact_id"], reviewer_id=REVIEWER)
        replay = runs.evaluate_candidate(packages, resolver, run_id="run-2", reviewer_id="gate-reviewer", **request)
        self.assertEqual((replay["replayed"], replay["model_calls"], resolver.calls), (True, 0, 0),
                         "gap: a saved run signed by an independent reviewer no longer replays")

    def test_only_the_exact_action_token_counts_as_a_citation(self):
        binding = self._binding()
        if not hasattr(binding, "approval_token"):
            self.fail("gap: a review is matched by a digest anywhere in its text, not by an action-bound token")
        run, publication = "a" * 64, "b" * 64
        qualify = binding.approval_token("run_sha256", run)
        publish = binding.approval_token("publication_sha256", publication)
        self.assertEqual((qualify, publish), (Q_TOKEN + run, P_TOKEN + publication), "gap: the tokens are not exact")
        for summary in (qualify, "Approved.\n" + qualify + ".", "(" + qualify + ")", "token: " + qualify + ", done"):
            self.assertTrue(binding.cites_approval(summary, qualify), f"gap: {summary!r} was not accepted")
        for summary in (run, "run_sha256=" + run, P_TOKEN + run, Q_TOKEN + publication, "x" + qualify,
                        "not-" + qualify, "re:" + qualify, "_" + qualify, qualify + "a", qualify + "0",
                                qualify.upper(), Q_TOKEN + " " + run, "approve-qualify=" + run, "", None):
            self.assertFalse(binding.cites_approval(summary, qualify), f"gap: {summary!r} counted as an approval")
        # The token must stand whole, for both actions: a suffix such as -pending or a prefix makes another word.
        for token in (qualify, publish):
            for summary in (token + "-pending", token + "_x", token + ".pending", token + ":x", "x" + token):
                self.assertFalse(binding.cites_approval(summary, token), f"gap: {summary!r} counted as an approval")
                self.assertFalse(binding.cites_approval("Approved. " + summary + " for now.", token),
                                 f"gap: {summary!r} inside a sentence counted as an approval")
            for summary in (token + ".", "`" + token + "`", "Approved: " + token):
                self.assertTrue(binding.cites_approval(summary, token), f"gap: {summary!r} was not accepted")

        def signed(summary, **named):
            return binding.require_review(
                lambda *ref: {"role": "reviewer", "capsule_id": REVIEWER, "verdict": "approved", "summary": summary,
                              "summary_verified": True}, ("op-1", "w-1"), reviewer_id=REVIEWER, **named)

        self.assertEqual(signed(qualify, cited_sha256=run, cited_name="run_sha256"), REVIEWER)
        for summary, named in ((run, {"cited_sha256": run, "cited_name": "run_sha256"}),
                               (qualify, {"cited_sha256": run, "cited_name": "publication_sha256"}),
                               (qualify + " " + publication, {"cited_sha256": publication,
                                                              "cited_name": "publication_sha256"})):
            with self.assertRaises(PermissionError, msg=f"gap: {summary[:24]} signed {named['cited_name']}") as refused:
                signed(summary, **named)
            self.assertIn(binding.approval_token(named["cited_name"], named["cited_sha256"]), str(refused.exception),
                          "gap: the refusal does not state the exact token to cite")

    def test_ui_evaluate_without_a_nominee_is_refused_by_the_handler(self):
        root, packages, package, qualify, _ = self._candidate(run_id=None)
        manage, fabric = c2._manage(packages)
        evaluate = {"action": EVALUATE, "capsule_id": OWNER, "artifact_id": qualify["artifact_id"],
                    "model_route_ref": ROUTE, "run_id": "run-2"}
        before = c2._tree(root)
        fabric.model_route_execution_resolver = resolver = _Resolver()
        try:
            # No nominee: the UI sign-in cannot be the gate's reviewer, so nothing is evaluated in its name.
            self._denied(manage, UI, evaluate, why="evaluated in the name of the UI sign-in")
            self.assertEqual(fabric.permissions, [], "gap: the refusal came after the permission check")
            for bad in ("user", "rocko", IMPORTER):
                self._denied(manage, UI, {**evaluate, "reviewer_capsule_id": bad}, why=f"let {bad} be nominated")
            self.assertEqual((resolver.calls, c2._tree(root)), (0, before), "gap: a refused evaluation did something")
            result = self._done(manage, UI, {**evaluate, "reviewer_capsule_id": REVIEWER},
                                "the UI could not evaluate with an independent nominee")
        finally:
            fabric.model_route_execution_resolver = None
        self.assertEqual((result["reviewer_id"], result["replayed"]), (REVIEWER, False),
                         "gap: the gate does not name the nominated reviewer")

    def test_ui_cannot_sign_its_own_gate_and_the_lowercase_caller_still_works(self):
        root, packages, package, qualify, run_sha256 = self._candidate(reviewer=UI_ID)
        manage, fabric = c2._manage(packages)
        _reviews(fabric, _rows(Q_TOKEN, run_sha256, P_TOKEN))
        before = c2._tree(root)
        # A gate that already names the UI sign-in can never be signed, with or without a saved review.
        self._denied(manage, UI, {"action": QUALIFY, **qualify}, why="let the UI sign-in sign its own gate")
        self._denied(manage, UI, {"action": QUALIFY, **qualify, "review_operation_id": "op-1",
                                  "review_workload_id": "good"}, why="let the UI sign-in sign its own gate")
        self.assertEqual(c2._tree(root), before, "gap: a refused UI request wrote something")
        # The lowercase caller that worked before C5 can still evaluate: nothing nominated.
        fabric.model_route_execution_resolver = _Resolver()
        try:
            evaluated = self._done(manage, c2.PERSON, {
                "action": EVALUATE, "capsule_id": OWNER, "artifact_id": qualify["artifact_id"],
                "model_route_ref": ROUTE, "run_id": "run-2"}, "the lowercase caller can no longer evaluate")
        finally:
            fabric.model_route_execution_resolver = None
        self.assertEqual((evaluated["reviewer_id"], evaluated["replayed"]), ("gate-reviewer", False))
        run3 = self._save_run(packages, "run-3", artifact_id=qualify["artifact_id"], reviewer_id="gate-reviewer")
        sha3 = _sha(json.dumps(run3.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        # Being the gate reviewer is not enough to qualify: the saved review is always required.
        self._denied(manage, c2.PERSON, {"action": QUALIFY, **qualify, "run_id": "run-3"}, cites=Q_TOKEN + sha3,
                     why="let the gate reviewer qualify with no saved review")
        _reviews(fabric, {"g3": ("gate-reviewer", "approved", Q_TOKEN + sha3, "reviewer")})
        result = self._done(manage, c2.PERSON, {"action": QUALIFY, **qualify, "run_id": "run-3",
                                                "review_operation_id": "op-1", "review_workload_id": "g3"},
                            "the lowercase caller's saved review did not qualify its own run")
        self.assertEqual((result["qualified"], result["reviewer_id"]), (True, "gate-reviewer"))

    def test_ui_qualify_binds_to_the_reviewers_saved_review(self):
        root, packages, package, qualify, run_sha256 = self._candidate()
        manage, fabric = c2._manage(packages)
        _reviews(fabric, _rows(Q_TOKEN, run_sha256, P_TOKEN))
        before = c2._tree(root)
        self._denied(manage, UI, {"action": QUALIFY, **qualify}, cites=Q_TOKEN + run_sha256)  # no review named
        for workload_id in BAD_REVIEWS:
            self._denied(manage, UI, {"action": QUALIFY, **qualify, "review_operation_id": "op-1",
                                      "review_workload_id": workload_id},
                         cites=None if workload_id in ("forged", "absent") else Q_TOKEN + run_sha256,
                         why="qualified without the reviewer's exact approve-qualify token")
        code, _, _ = self._call(manage, UI, {"action": QUALIFY, **qualify, "review_operation_id": "op-1"})
        self.assertEqual(code, "orchestrators.manage.invalid_request", "gap: one review identifier was accepted")
        learned = packages.learned_artifacts
        self.assertEqual((c2._tree(root), learned.state(qualify["artifact_id"]).status), (before, "shadow"),
                         "gap: a refused qualification wrote something")
        result = self._done(manage, UI, {"action": QUALIFY, **qualify, "review_operation_id": "op-1",
                                         "review_workload_id": "good"}, "the reviewer's approval did not qualify")
        review = learned.evaluation_snapshot(qualify["artifact_id"])["outcome"]["review"]
        self.assertEqual((result["qualified"], result["reviewer_id"], review["reviewer_id"], review["evidence_sha256"]),
                         (True, REVIEWER, REVIEWER, run_sha256), "gap: the gate review is not the reviewer capsule's")

    def test_ui_publish_binds_to_the_reviewers_saved_review(self):
        binding = self._binding()
        root, packages, package, qualify, run_sha256 = self._candidate()
        artifact_id = qualify["artifact_id"]
        self._mod().qualify_candidate(packages, **qualify, reviewer_id=UI_ID, review_operation_id="op-1",
                                      review_workload_id="good", review_reader=lambda *ref: {
                                          "role": "reviewer", "capsule_id": REVIEWER, "verdict": "approved",
                                          "summary": Q_TOKEN + run_sha256, "summary_verified": True})
        self._activate(packages, artifact_id)
        request = {**c3.P_REQUEST, "package_id": package.package_id, "artifact_id": artifact_id}
        digest = binding.publication_sha256(request)
        self.assertEqual(digest, _publication_sha256(request), "gap: the publication digest is not the request's")
        other = binding.publication_sha256({**request, "allowed_roles": ["worker.other"]})
        manage, fabric = c2._manage(packages)
        _reviews(fabric, {**_rows(P_TOKEN, digest, Q_TOKEN),
                          "stale": _approved(Q_TOKEN + run_sha256 + " " + P_TOKEN + other)})
        bound = {"action": PUBLISH, **request, "review_operation_id": "op-1"}
        self._denied(manage, UI, {"action": PUBLISH, **request}, cites=P_TOKEN + digest)
        for workload_id in ("stale",) + BAD_REVIEWS:
            self._denied(manage, UI, {**bound, "review_workload_id": workload_id},
                         cites=None if workload_id in ("forged", "absent") else P_TOKEN + digest,
                         why="published without the reviewer's exact approve-publish token")
        # The saved review covers these exact roles only: asking for others is refused.
        self._denied(manage, UI, {**bound, "review_workload_id": "good", "allowed_roles": ["worker.other"]},
                     cites=P_TOKEN + other)
        self.assertIsNone(packages.resolve_published(c3.NAME), "gap: a refused publication published the skill")
        result = self._done(manage, UI, {**bound, "review_workload_id": "good"}, "the approval did not publish")
        metadata = packages.resolve_published_metadata(c3.NAME)
        gate = packages.learned_artifacts.evaluation_snapshot(artifact_id)["gate"]
        self.assertEqual((result["publication_performed"], result["reviewer_id"], metadata.reviewer_id,
                          gate["reviewer_id"], result["publication_sha256"]), (True, REVIEWER, REVIEWER, REVIEWER, digest),
                         "gap: the publication review is not the gate reviewer's")
        self.assertNotIn(metadata.reviewer_id, (package.importer_id, UI_ID, "user", OWNER))
        self.assertTrue(manage(UI, {**bound, "review_workload_id": "good"})["replayed"])
        self.assertEqual(hashlib.sha256(Path(asp.__file__).read_bytes()).hexdigest(), PACKAGES_SHA256,
                         "gap: agent_skill_packages.py was changed")

    def test_ui_publish_refuses_review_only_mentioning_pending_publication(self):
        """Through the real manage handler from start to end: a qualification review that only mentions the
        publication digest as pending must never publish, and each token approves its own action alone."""
        root, packages, package, qualify, run_sha256 = self._candidate()
        artifact_id = qualify["artifact_id"]
        request = {**c3.P_REQUEST, "package_id": package.package_id, "artifact_id": artifact_id}
        digest = _publication_sha256(request)
        manage, fabric = c2._manage(packages)
        _reviews(fabric, {
            "pending": _approved(f"{Q_TOKEN}{run_sha256}. Publication {digest} (publication_sha256={digest}) is "
                                 "still pending and is not reviewed here."),
            "wrong-digest": _approved(Q_TOKEN + digest),  # the qualify token, but for the publication digest
            "bare": _approved(f"I approve run {run_sha256} and publication {digest}."),
            "publish": _approved(f"Reviewed the exact roles, authorities and tools. {P_TOKEN}{digest}")})
        learned = packages.learned_artifacts
        review = {"action": QUALIFY, **qualify, "review_operation_id": "op-1"}
        before = c2._tree(root)
        self._denied(manage, UI, {**review, "review_workload_id": "bare"}, cites=Q_TOKEN + run_sha256,
                     why="qualified from a bare run digest")
        self._denied(manage, UI, {**review, "review_workload_id": "wrong-digest"}, cites=Q_TOKEN + run_sha256,
                     why="qualified from a token for another digest")
        self._denied(manage, UI, {**review, "review_workload_id": "publish"}, cites=Q_TOKEN + run_sha256,
                     why="qualified from a publication approval")
        self.assertEqual((c2._tree(root), learned.state(artifact_id).status), (before, "shadow"),
                         "gap: a refused qualification wrote something")
        qualified = self._done(manage, UI, {**review, "review_workload_id": "pending"},
                               "the review citing approve-qualify:<run_sha256> did not qualify")
        self.assertEqual((qualified["qualified"], qualified["reviewer_id"]), (True, REVIEWER))
        self._activate(packages, artifact_id)
        bound = {"action": PUBLISH, **request, "review_operation_id": "op-1"}
        for workload_id, why in (("pending", "published from a review that only mentions the pending publication"),
                                 ("wrong-digest", "published from approve-qualify:<publication_sha256>"),
                                 ("bare", "published from a bare publication digest")):
            self._denied(manage, UI, {**bound, "review_workload_id": workload_id}, cites=P_TOKEN + digest, why=why)
            self.assertIsNone(packages.resolve_published(c3.NAME), "gap: a refused publication published the skill")
        result = self._done(manage, UI, {**bound, "review_workload_id": "publish"},
                            "the review citing approve-publish:<publication_sha256> did not publish")
        self.assertEqual((result["publication_performed"], result["reviewer_id"], result["publication_sha256"],
                          packages.resolve_published_metadata(c3.NAME).reviewer_id), (True, REVIEWER, digest, REVIEWER),
                         "gap: the publication is not the reviewer's approve-publish review of this digest")

    def _reserved_caller(self, name):
        return NS(coordination_action=None, operation_id=None, mediated_tool_call=False,
                  principal=NS(principal_id=name, authenticated=True, remote=False))

    def _refused(self, call, why):
        """The call must raise PermissionError: anything else, including success, is a gap and never an error."""
        try:
            call()
        except PermissionError:
            return
        except Exception as error:
            self.fail(f"gap: {why} (raised {type(error).__name__}: {str(error)[:120]})")
        self.fail(f"gap: {why}")

    def test_reserved_names_are_never_independent_reviewers(self):
        binding = self._binding()
        if not hasattr(binding, "is_independent_reviewer_id"):
            self.fail("gap: skill_review_binding has no is_independent_reviewer_id")
        for name in ("user", "rocko"):
            self.assertFalse(binding.is_independent_reviewer_id(name), f"gap: {name} counts as an independent reviewer")
            self.assertTrue(binding.is_reviewer_id(name))
            digest = "c" * 64
            token = binding.approval_token("run_sha256", digest)
            self._refused(lambda: binding.require_review(
                lambda *ref: {"role": "reviewer", "capsule_id": name, "verdict": "approved", "summary": token,
                              "summary_verified": True}, ("op-1", "w-1"), reviewer_id=name, cited_sha256=digest,
                cited_name="run_sha256"), f"a saved approved review from {name} signed a skill review")
        self.assertTrue(binding.is_independent_reviewer_id(REVIEWER), "gap: a normal capsule is not independent")
        self.assertFalse(binding.is_independent_reviewer_id(None))
        self.assertFalse(binding.is_independent_reviewer_id("Upper"))

    def test_reserved_callers_cannot_evaluate_without_a_nominee(self):
        runs, _ = self._suite()
        root, packages, package, qualify, _ = self._candidate(run_id=None)
        request = {"capsule_id": OWNER, "artifact_id": qualify["artifact_id"], "model_route_ref": ROUTE}
        manage, fabric = c2._manage(packages)
        resolver, before = _Resolver(), c2._tree(root)
        fabric.model_route_execution_resolver = resolver
        try:
            for name in ("user", "rocko"):
                self._refused(lambda: runs.evaluate_candidate(packages, resolver, run_id="run-r", reviewer_id=name,
                                                              **request), f"{name} evaluated as its own gate reviewer")
                self._denied(manage, self._reserved_caller(name), {"action": EVALUATE, **request, "run_id": "run-r"},
                             why=f"let {name} be the gate reviewer")
            self.assertEqual((resolver.calls, c2._tree(root), fabric.permissions), (0, before, []),
                             "gap: a refused reserved evaluation read or wrote something")
        finally:
            fabric.model_route_execution_resolver = None

    def test_reserved_callers_cannot_qualify_a_gate_they_would_sign(self):
        # A gate can never name rocko (the proposer), so rocko is checked against another capsule's gate.
        for name, gate_reviewer in (("user", "user"), ("rocko", REVIEWER)):
            root, packages, package, qualify, _ = self._candidate(reviewer=gate_reviewer)
            manage, fabric = c2._manage(packages)
            before = c2._tree(root)
            self._refused(lambda: self._mod().qualify_candidate(packages, **qualify, reviewer_id=name),
                          f"{name} qualified a gate that names {name}")
            self._denied(manage, self._reserved_caller(name), {"action": QUALIFY, **qualify},
                         why=f"let {name} qualify its own gate")
            self.assertEqual((c2._tree(root), packages.learned_artifacts.state(qualify["artifact_id"]).status),
                             (before, "shadow"), "gap: a refused reserved qualification wrote something")

    def test_reserved_callers_cannot_publish_without_a_saved_review(self):
        self._binding()
        root, packages, package, qualify, run_sha256 = self._candidate()
        artifact_id = qualify["artifact_id"]
        self._mod().qualify_candidate(packages, **qualify, reviewer_id=UI_ID, review_operation_id="op-1",
                                      review_workload_id="good", review_reader=lambda *ref: {
                                          "role": "reviewer", "capsule_id": REVIEWER, "verdict": "approved",
                                          "summary": Q_TOKEN + run_sha256, "summary_verified": True})
        self._activate(packages, artifact_id)
        request = {**c3.P_REQUEST, "package_id": package.package_id, "artifact_id": artifact_id}
        manage, fabric = c2._manage(packages)
        before = c2._tree(root)
        for name in ("user", "rocko"):
            self._refused(lambda: self._c3().publish_active_skill(packages, **request, reviewer_id=name),
                          f"{name} published without a saved review")
            self._denied(manage, self._reserved_caller(name), {"action": PUBLISH, **request},
                         why=f"let {name} publish without a saved review")
        self.assertEqual((c2._tree(root), packages.resolve_published(c3.NAME)), (before, None),
                         "gap: a refused reserved publication wrote something")

    def _refused_citing(self, call, token, why):
        """The call must raise PermissionError (not the package authority's) that states the exact token."""
        try:
            call()
        except asp.AgentSkillPackageError as error:
            self.fail(f"gap: the package authority, not the direct path, refused: {why} ({str(error)[:80]})")
        except PermissionError as refused:
            self.assertIn(token, str(refused), "gap: the refusal does not state the exact token to cite")
            return
        except Exception as error:
            self.fail(f"gap: {why} (raised {type(error).__name__}: {str(error)[:120]})")
        self.fail(f"gap: {why}")

    def test_direct_publish_refuses_a_caller_who_is_not_the_gate_reviewer(self):
        binding = self._binding()
        root, packages, package, qualify, run_sha256 = self._candidate()
        artifact_id = qualify["artifact_id"]
        before = c2._tree(root)
        # Being the gate reviewer is not enough: with no saved review, qualifying is refused before any write.
        self._refused_citing(lambda: self._mod().qualify_candidate(packages, **qualify, reviewer_id=REVIEWER),
                             Q_TOKEN + run_sha256, "the gate reviewer qualified with no saved review")
        self.assertEqual((c2._tree(root), packages.learned_artifacts.state(artifact_id).status), (before, "shadow"),
                         "gap: a refused direct qualification wrote something")

        def reader(token):
            return lambda *ref: {"role": "reviewer", "capsule_id": REVIEWER, "verdict": "approved",
                                 "summary": token, "summary_verified": True}

        self._mod().qualify_candidate(packages, **qualify, reviewer_id=REVIEWER, review_operation_id="op-1",
                                      review_workload_id="good", review_reader=reader(Q_TOKEN + run_sha256))
        self._activate(packages, artifact_id)
        request = {**c3.P_REQUEST, "package_id": package.package_id, "artifact_id": artifact_id}
        token = P_TOKEN + binding.publication_sha256(request)
        before = c2._tree(root)
        for name in ("other-reviewer-1", REVIEWER):  # a stranger, and the gate reviewer itself: no review, no publication
            self._refused_citing(lambda: self._c3().publish_active_skill(packages, **request, reviewer_id=name),
                                 token, f"{name} published without a saved review")
        self.assertEqual((c2._tree(root), packages.resolve_published(c3.NAME)), (before, None),
                         "gap: a refused direct publication wrote something")
        result = self._c3().publish_active_skill(
            packages, **request, reviewer_id=REVIEWER, review_operation_id="op-1", review_workload_id="good",
            review_reader=reader(token))
        self.assertEqual((result["publication_performed"], result["reviewer_id"]), (True, REVIEWER),
                         "gap: the gate reviewer's saved review no longer publishes")

    def test_evaluate_without_a_nominee_refuses_a_proposer_or_importer_as_reviewer(self):
        runs, _ = self._suite()
        root, packages, package, qualify, _ = self._candidate(run_id=None)
        request = {"capsule_id": OWNER, "artifact_id": qualify["artifact_id"], "model_route_ref": ROUTE}
        resolver, before = _Resolver(), c2._tree(root)
        for name in (OWNER, IMPORTER):  # the skill's proposer and its importer, both able to sign, none nominated
            self._refused(lambda: runs.evaluate_candidate(packages, resolver, run_id="run-s", reviewer_id=name,
                                                          **request), f"{name} became the gate reviewer unnominated")
        self.assertEqual((resolver.calls, c2._tree(root)), (0, before),
                         "gap: a refused unnominated evaluation resolved a route or wrote something")

    def test_client_refuses_reserved_reviewers(self):
        """The UI client refuses the same nominees the backend does, before any request is sent."""
        import re
        binding = self._binding()
        client = (Path(__file__).resolve().parents[1] / "ui" / "governance-client.js").read_text(encoding="utf-8")
        found = re.search(r"const SKILL_RESERVED_REVIEWERS = new Set\(\[([^\]]*)\]\);", client)
        self.assertIsNotNone(found, "gap: the client has no SKILL_RESERVED_REVIEWERS set")
        names = set(re.findall(r'"([^"]+)"', found.group(1)))
        self.assertEqual(names, set(binding.RESERVED_REVIEWERS),
                         "gap: the client's reserved reviewers differ from the backend's")
        self.assertIn("SKILL_RESERVED_REVIEWERS.has(source.reviewer_capsule_id)", client,
                      "gap: the client does not refuse a reserved reviewer_capsule_id")


def test_c5_independent_skill_review():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(C5Tests)
    result = unittest.TestResult()
    suite.run(result)
    problems = [text.strip().splitlines()[-1] for _, text in result.failures + result.errors]
    assert result.testsRun == 15 and not problems, "gap: " + "; ".join(problems)


if __name__ == "__main__":
    unittest.main()
