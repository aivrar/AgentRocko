"""OW33: a follow-up whose author workflow sealed a new, verified candidate is not a progressless re-review.

Every case drives only the existing `_refuse_progressless_rereview` with stubbed readers, so each fails by
assertion (never by error) on code that refuses every no-file-scope re-review.
"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, operation_stream_id
from agent_rocko.orchestration_workflow import NoProgressFollowUpRefused, OrchestrationWorkflowController
from agent_rocko.production_self_build import ProductionSelfBuildAuthority, _canonical_json, _hash
from agent_rocko.self_build_workspace import SelfBuildProposalReferenceError

AUTHOR = "operation.repository-author.worker"
REVIEWER = "operation.repository-reviewer.worker"
CAPSULE = "cap-a"


def _snapshot(*operations, scopes=None, evidence=None, status="blocked", reason="review_rejected:x"):
    config = {"policy": {"file_scopes": scopes or {}}}
    if evidence is not None:
        config["project_evidence"] = {"selection": evidence}
    return {"status": status, "reason": reason, "config": config, "workflow_id": "wf",
            "rounds": [{"operation_id": op} for op in operations]}


class _SelfBuild:
    """Stub of the journal and saved-proposal readers, keyed like the real authority."""

    def __init__(self):
        self.journals, self.owners, self.broken = {}, {}, set()

    def candidate(self, candidate_id):
        if candidate_id in self.broken:
            raise KeyError(candidate_id)
        return self.journals[candidate_id]

    def saved_proposal(self, ref, *, request_operation_id, request_workload_id, proposer_capsule_id):
        try:
            return {"operation_id": self.owners[(ref, request_operation_id)]}
        except KeyError:
            raise SelfBuildProposalReferenceError("No saved proposal matches this caller and workload") from None


class _Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = ImmutableHarnessArtifactStore(os.path.join(directory.name, "artifacts"))
        self.directory = directory.name
        self.saved, self.sb = {}, _SelfBuild()
        self.results = {}
        self.controller = object.__new__(OrchestrationWorkflowController)
        self.controller.fabric = SimpleNamespace(artifact_store=self.store, self_build=self.sb)
        self.controller._saved = self._read_saved
        self.controller._test_result = lambda snapshot: self.results.get(snapshot["rounds"][-1]["operation_id"]
                                                                          if snapshot["rounds"] else None,
                                                                          frozenset({"t"}))
        self.snapshots = []
        self.controller._finished_in_request = lambda continuation: iter(self.snapshots)
        self.raises = None

    def _read_saved(self, operation_id):
        if self.raises is not None:
            raise self.raises
        return self.saved.get(operation_id)

    def receipt(self, operation_id, content, *, phase=AUTHOR, workload="author", role="worker"):
        artifact = self.store.put_bytes(content.encode("utf-8"), media_type="application/json").as_dict()
        return {"operation_id": operation_id, "workload_id": workload, "capsule_id": CAPSULE, "role": role,
                "routing_phase": phase, "artifact": artifact}

    def add_round(self, operation_id, *receipts):
        self.saved[operation_id] = {"outputs": {r["workload_id"]: r for r in receipts},
                                    "operation": {"workloads": []}}

    def handoff(self, candidate_id):
        return json.dumps({"candidate_id": candidate_id})

    def candidate(self, candidate_id, operation_id, *, owner=None, owned_in=()):
        """A readable journal; its proposal binds to `owner` (default: this operation) in each round of `owned_in`."""
        self.sb.journals[candidate_id] = {"request_sha256": "sha-" + candidate_id, "operation_id": operation_id}
        for round_operation in owned_in or (operation_id,):
            self.sb.owners[("sha-" + candidate_id, round_operation)] = owner or operation_id

    def author_round(self, operation_id, candidate_id, **kwargs):
        self.candidate(candidate_id, operation_id, **kwargs)
        self.add_round(operation_id, self.receipt(operation_id, self.handoff(candidate_id)))

    def check(self):
        self.controller._refuse_progressless_rereview({})

    def assert_allowed(self):
        try:
            self.check()
        except NoProgressFollowUpRefused as refused:
            self.fail(f"refused: {refused}")

    def assert_refused(self):
        with self.assertRaises(NoProgressFollowUpRefused):
            self.check()

    def two_rounds(self, **last):
        """Newest first: the last workflow ran op-2, the one before it ran op-1."""
        self.snapshots = [_snapshot("op-2", **last), _snapshot("op-1")]


class SealedCandidateTests(_Base):
    def test_new_verified_candidate_is_allowed(self):
        self.author_round("op-1", "cand-1")
        self.author_round("op-2", "cand-2")
        self.two_rounds()
        self.assert_allowed()

    def test_review_only_twice_is_refused(self):
        # Reviewer handoffs that name candidates, one differing and bound, must not count as an author seal.
        self.candidate("cand-1", "op-1")
        self.candidate("cand-2", "op-2")
        self.add_round("op-1", self.receipt("op-1", self.handoff("cand-1"), phase=REVIEWER, workload="rev", role="reviewer"))
        self.add_round("op-2", self.receipt("op-2", self.handoff("cand-2"), phase=REVIEWER, workload="rev", role="reviewer"))
        self.two_rounds()
        self.assert_refused()

    def test_same_candidate_again_is_refused(self):
        self.author_round("op-1", "cand-1")
        self.candidate("cand-1", "op-2", owned_in=("op-2",))
        self.sb.owners[("sha-cand-1", "op-1")] = "op-2"
        self.add_round("op-2", self.receipt("op-2", self.handoff("cand-1")))
        self.two_rounds()
        self.assert_refused()

    def test_unparseable_or_missing_handoff_is_refused(self):
        self.author_round("op-1", "cand-1")
        for content in ("not json", json.dumps({"candidate_id": "c", "extra": 1}), json.dumps([])):
            self.add_round("op-2", self.receipt("op-2", content))
            self.two_rounds()
            self.assert_refused()
        self.add_round("op-2")
        self.assert_refused()

    def test_unreadable_prior_candidate_is_refused(self):
        self.author_round("op-1", "cand-1")
        self.sb.broken.add("cand-1")
        self.author_round("op-2", "cand-2")
        self.two_rounds()
        self.assert_refused()

    def test_malformed_prior_receipts_are_refused(self):
        self.author_round("op-2", "cand-2")
        self.two_rounds()
        good = self.receipt("op-1", self.handoff("cand-1"))
        for outputs in ({"author": None}, {"author": "text"},
                        {"author": {k: v for k, v in good.items() if k != "routing_phase"}},
                        {"author": {**good, "routing_phase": None}},
                        {"author": {**good, "capsule_id": None, "artifact": None}}):
            self.saved["op-1"] = {"outputs": outputs, "operation": {"workloads": []}}
            self.assert_refused()
        self.saved["op-1"]["outputs"] = None
        self.assert_refused()
        del self.saved["op-1"]
        self.assert_refused()

    def test_prior_candidate_bound_to_other_operation_is_allowed(self):
        self.author_round("op-1", "cand-1", owner="op-other")
        self.author_round("op-2", "cand-2")
        self.two_rounds()
        self.assert_allowed()

    def test_last_naming_a_foreign_candidate_is_refused(self):
        self.author_round("op-1", "cand-1")
        self.author_round("op-2", "cand-2", owner="op-other")
        self.two_rounds()
        self.assert_refused()
        self.sb.journals["cand-3"] = {"request_sha256": "sha-cand-3", "operation_id": "op-9"}  # No ownership record.
        self.add_round("op-2", self.receipt("op-2", self.handoff("cand-3")))
        self.assert_refused()

    def test_earlier_round_seal_is_ignored(self):
        self.author_round("op-1", "cand-1")
        self.author_round("op-0", "cand-2")
        self.add_round("op-2", self.receipt("op-2", "not json"))
        self.snapshots = [_snapshot("op-0", "op-2"), _snapshot("op-1")]
        self.assert_refused()

    def test_unreadable_saved_evidence_never_crashes(self):
        self.author_round("op-1", "cand-1")
        self.author_round("op-2", "cand-2")
        self.two_rounds()
        for failure in (OSError("disk"), AttributeError("gone"), KeyError("k"), ValueError("v"), TypeError("t")):
            self.raises = failure
            self.assert_refused()


class UnchangedRuleTests(_Base):
    def setUp(self):
        super().setUp()
        self.author_round("op-1", "cand-1")
        self.add_round("op-2")

    def test_file_scopes_are_allowed(self):
        self.two_rounds(scopes={"w": ["a.py"]})
        self.assert_allowed()

    def test_differing_project_evidence_is_allowed(self):
        self.snapshots = [_snapshot("op-2", evidence="rev-2"), _snapshot("op-1", evidence="rev-1")]
        self.assert_allowed()

    def test_differing_or_missing_test_result_is_allowed(self):
        self.two_rounds()
        self.results["op-2"] = frozenset({"other"})
        self.assert_allowed()
        self.results["op-2"] = None
        self.assert_allowed()

    def test_identical_review_only_rounds_are_refused(self):
        self.two_rounds()
        self.assert_refused()

    def test_fewer_than_two_or_not_blocked_is_allowed(self):
        self.snapshots = [_snapshot("op-2")]
        self.assert_allowed()
        self.snapshots = [_snapshot("op-2", status="accepted", reason=None), _snapshot("op-1")]
        self.assert_allowed()
        self.snapshots = [_snapshot("op-2"), _snapshot("op-1", status="accepted", reason=None)]
        self.assert_allowed()


class RealProposalTests(_Base):
    """The saved-proposal lookup is the real one, over a proposal another run actually saved."""

    def setUp(self):
        super().setUp()
        session = SessionIdentity(schema_version=1, service_id="agent_rocko", build_id="build-1",
                                  instance_id="inst-1", session_id="sess-1")
        authority = object.__new__(ProductionSelfBuildAuthority)
        authority.event_store = HarnessEventStore(os.path.join(self.directory, "events.db"))
        authority.event_session = session
        authority.artifact_store = self.store
        self.session, self.authority = session, authority
        authority.candidate = self._candidate
        self.controller.fabric = SimpleNamespace(artifact_store=self.store, self_build=authority)

    def _candidate(self, candidate_id):
        if candidate_id in self.sb.broken:
            raise KeyError(candidate_id)
        return self.sb.journals[candidate_id]

    def save_proposal(self, operation_id, workload, capsule, candidate_operation):
        """Commit a proposal the way propose() does; return its reference."""
        proposal = {"proposer_capsule_id": capsule, "operation_id": candidate_operation, "note": operation_id}
        ref = _hash(proposal)
        # The record is the one propose() writes; saved_proposal re-reads the proposal bytes by their canonical hash.
        artifact = self.store.put_bytes(_canonical_json(proposal),
                                        media_type="application/vnd.agent-rocko.self-build-proposal+json")
        record = dict(schema_version=1, proposal_ref=ref, proposer_capsule_id=capsule,
                      request_operation_id=operation_id, request_workload_id=workload, artifact=artifact.as_dict())
        self.authority.event_store.append_command(
            command_id="self-build-proposal:" + _hash(record), command=record,
            stream_id=operation_stream_id(self.session, operation_id), stream_kind="operation",
            session=self.session, operation_id=operation_id,
            correlation_id="self-build-proposal:" + _hash([workload, capsule, ref]),
            events=(HarnessEventSpec("self_build.proposal.saved", record),))
        return ref

    def setup_rounds(self):
        foreign = self.save_proposal("op-foreign", "w-foreign", "cap-foreign", "op-foreign-candidate")
        self.sb.journals["cand-1"] = {"request_sha256": foreign, "operation_id": "op-foreign-candidate"}
        mine = self.save_proposal("op-2", "author", CAPSULE, "op-cand-2")
        self.sb.journals["cand-2"] = {"request_sha256": mine, "operation_id": "op-cand-2"}
        self.add_round("op-1", self.receipt("op-1", self.handoff("cand-1")))
        self.add_round("op-2", self.receipt("op-2", self.handoff("cand-2")))
        self.two_rounds()

    def test_real_lookup_refusal_is_foreign_not_unsure(self):
        self.setup_rounds()
        with self.assertRaises(SelfBuildProposalReferenceError):
            self.authority.saved_proposal(self.sb.journals["cand-1"]["request_sha256"], request_operation_id="op-1",
                                          request_workload_id="author", proposer_capsule_id=CAPSULE)
        self.assert_allowed()

    def test_failing_prior_journal_read_is_refused(self):
        self.setup_rounds()
        self.sb.broken.add("cand-1")
        self.assert_refused()


def test_ow33_cases_pass():
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(stream=open(os.devnull, "w"), verbosity=0).run(suite)
    assert result.wasSuccessful(), [str(item[0]) + item[1] for item in result.failures + result.errors]
