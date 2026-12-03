"""Cover unreadable sealed candidates in workflow review guards."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.orchestration_workflow import (
    NoProgressFollowUpRefused,
    OrchestrationWorkflowController,
)
from agent_rocko.self_build_tests import test_cli35_immutable_candidate_review_loop as _review_loop
from agent_rocko.self_build_workspace import (
    SELF_BUILD_SCHEMA_VERSION,
    SelfBuildEffectPolicy,
    SelfBuildWorkspaceAssembler,
    SelfBuildWorkspaceError,
    SelfBuildWorkspaceIntegrityError,
    _filesystem_token,
)
from agent_rocko.staged_self_build import AUTHOR_PHASE, COMBINED_PHASE


_CANDIDATE_ID = "candidate-damaged"


class SealedCandidateWorkspaceErrorTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = ImmutableHarnessArtifactStore(self.root / "artifacts")
        self.candidate = Mock(side_effect=SelfBuildWorkspaceIntegrityError("damaged candidate"))
        self.saved_proposal = Mock()
        self.controller = object.__new__(OrchestrationWorkflowController)
        self.controller.fabric = SimpleNamespace(
            artifact_store=self.store,
            operation_log=object(),
            self_build=SimpleNamespace(candidate=self.candidate, saved_proposal=self.saved_proposal),
        )
        self.outputs = self._outputs(_CANDIDATE_ID)
        self.snapshot = self._snapshot("earlier")
        self.controller._saved = Mock(return_value={"outputs": self.outputs})
        self.note_failure = self.enterContext(patch("agent_rocko.orchestration_workflow.note_failure"))

    def _outputs(self, candidate_id):
        raw = json.dumps({"candidate_id": candidate_id}).encode("utf-8")
        artifact = self.store.put_bytes(raw, media_type="application/json")
        return {"author": {
            "artifact": artifact.as_dict(),
            "routing_phase": AUTHOR_PHASE,
            "workload_id": "author",
            "capsule_id": "capsule-author",
        }}

    @staticmethod
    def _snapshot(operation_id):
        return {
            "workflow_id": "workflow-" + operation_id,
            "status": "blocked",
            "reason": "review_rejected:findings",
            "config": {"policy": {}},
            "rounds": [{"operation_id": operation_id}],
        }

    def _assert_unreadable_note(self, correlation):
        self.note_failure.assert_called_once()
        args, kwargs = self.note_failure.call_args
        self.assertEqual(args[0], "workflow.sealed_candidate_read_failed")
        self.assertEqual(kwargs["component"], "orchestration_workflow")
        self.assertEqual(kwargs["code"], "sealed_candidate_unreadable")
        self.assertEqual(kwargs["correlation"], correlation)
        self.assertIsInstance(kwargs["error"], SelfBuildWorkspaceIntegrityError)

    def _assert_output_unreadable(self):
        try:
            candidate_id = self.controller._sealed_candidate_id_from_output(self.outputs, "author")
        except SelfBuildWorkspaceError as exc:
            self.fail(f"Candidate workspace error escaped the immutable-candidate check: {exc}")
        self.assertIsNone(candidate_id)
        self._assert_unreadable_note({"workload_id": "author"})
        self.assertIs(self.note_failure.call_args.kwargs["log"], self.controller.fabric.operation_log)

    def _assert_snapshot_unsure(self):
        try:
            state = self.controller._sealed_candidates(self.snapshot)
        except SelfBuildWorkspaceError as exc:
            self.fail(f"Candidate workspace error escaped the sealed candidate scan: {exc}")
        self.assertTrue(state.unsure)
        self.assertEqual(state.seals, frozenset())
        self.assertEqual(state.referenced, frozenset({_CANDIDATE_ID}))
        self._assert_unreadable_note({"workflow_id": self.snapshot["workflow_id"]})

    def test_unreadable_workflow_output_returns_none_and_records_failure(self):
        self._assert_output_unreadable()
        self.candidate.assert_called_once_with(_CANDIDATE_ID)

    def test_drive_refreshes_when_candidate_workspace_is_unreadable(self):
        raw = json.dumps({"candidate_id": _CANDIDATE_ID}).encode("utf-8")
        fixture = _review_loop.ImmutableCandidateReviewLoopTests()
        fixture.setUp()
        fixture.controller.fabric.self_build.candidate = self.candidate
        first = fixture._receipt(raw)
        # A different artifact digest in Round 1 forces the candidate lookup.
        second = fixture._receipt(b"```json\n" + raw + b"\n```")
        for outputs, phase in (([first], "operation.worker"), ([first, second], COMBINED_PHASE)):
            with self.subTest(round_index=len(outputs) - 1):
                self.note_failure.reset_mock()
                self.candidate.reset_mock()
                try:
                    result = fixture._drive(outputs, phase=phase)
                except SelfBuildWorkspaceError as exc:
                    self.fail(f"Candidate workspace error escaped the workflow drive: {exc}")
                self.assertEqual(result, "refresh pending")
                self.assertEqual([call.args[2] for call in fixture.refresh.call_args_list],
                                 list(range(1, len(outputs) + 1)))
                self.candidate.assert_called_once_with(_CANDIDATE_ID)
                self._assert_unreadable_note({"workload_id": "w"})

    def test_unreadable_finished_workflow_has_no_verified_seals(self):
        self._assert_snapshot_unsure()
        self.candidate.assert_called_once_with(_CANDIDATE_ID)
        self.saved_proposal.assert_not_called()

    def test_unreadable_prior_workflow_does_not_allow_a_progressless_followup(self):
        latest = self._snapshot("latest")
        fresh_candidate = "candidate-latest"
        outputs = {"latest": self._outputs(fresh_candidate), "earlier": self.outputs}
        self.controller._saved.side_effect = lambda operation_id: {
            "outputs": outputs[operation_id],
            "operation": {"workloads": []},
        }
        self.controller._finished_in_request = Mock(return_value=(latest, self.snapshot))
        journal = {"request_sha256": "proposal-latest", "operation_id": "latest"}
        self.candidate.side_effect = [journal, SelfBuildWorkspaceIntegrityError("damaged candidate")]
        self.saved_proposal.return_value = {"operation_id": "latest"}

        try:
            with self.assertRaisesRegex(NoProgressFollowUpRefused, "^no_progress_followup:"):
                self.controller._refuse_progressless_rereview({})
        except SelfBuildWorkspaceError as exc:
            self.fail(f"Candidate workspace error escaped the no-progress guard: {exc}")
        self.saved_proposal.assert_called_once_with(
            "proposal-latest", request_operation_id="latest", request_workload_id="author",
            proposer_capsule_id="capsule-author",
        )
        self._assert_unreadable_note({"workflow_id": self.snapshot["workflow_id"]})

    def test_real_symlinked_candidate_receipt_is_unreadable_to_both_guards(self):
        policy = SelfBuildEffectPolicy(
            schema_version=SELF_BUILD_SCHEMA_VERSION,
            policy_id="cli36-offline",
            source_paths=("src",),
            allowed_effects=("candidate.read",),
            allowed_executable_ids=(),
            network_allowed=False,
            max_files=10,
            max_total_bytes=4096,
            max_file_bytes=4096,
        )
        assembler = SelfBuildWorkspaceAssembler(self.root, self.root / "state", policy=policy)
        candidate_dir = assembler.candidate_root / _filesystem_token(_CANDIDATE_ID)
        candidate_dir.mkdir()
        target = candidate_dir / "redirected.json"
        target.write_text("{}", encoding="utf-8")
        (candidate_dir / "candidate-build.json").symlink_to(target.name)
        with self.assertRaisesRegex(SelfBuildWorkspaceIntegrityError, "receipt path cannot contain symlinks"):
            assembler.load_candidate(_CANDIDATE_ID)
        self.candidate.side_effect = assembler.load_candidate

        for check in (self._assert_output_unreadable, self._assert_snapshot_unsure):
            with self.subTest(guard=check.__name__):
                self.note_failure.reset_mock()
                check()
                self.assertIn("receipt path cannot contain symlinks", str(self.note_failure.call_args.kwargs["error"]))

    def test_unrelated_runtime_errors_and_interrupts_propagate(self):
        for error in (RuntimeError("unexpected runtime failure"), KeyboardInterrupt()):
            self.candidate.side_effect = error
            with self.subTest(error=type(error).__name__, guard="workflow output"):
                with self.assertRaises(type(error)) as caught:
                    self.controller._sealed_candidate_id_from_output(self.outputs, "author")
                self.assertIs(caught.exception, error)
            with self.subTest(error=type(error).__name__, guard="finished workflow"):
                with self.assertRaises(type(error)) as caught:
                    self.controller._sealed_candidates(self.snapshot)
                self.assertIs(caught.exception, error)
        self.note_failure.assert_not_called()


def test_base_workspace_error_is_unreadable_in_workflow_output():
    assertions = unittest.TestCase()
    workspace_error = SelfBuildWorkspaceError("candidate workspace unavailable")
    controller = object.__new__(OrchestrationWorkflowController)
    controller.fabric = SimpleNamespace(
        self_build=SimpleNamespace(candidate=Mock(side_effect=workspace_error)),
    )
    raw = b'{"candidate_id":"candidate-damaged"}'
    controller._artifact = Mock(return_value=raw)
    outputs = {"author": {"artifact": {"size_bytes": len(raw)}}}

    with patch("agent_rocko.orchestration_workflow.note_failure") as failure:
        try:
            candidate_id = controller._sealed_candidate_id_from_output(outputs, "author")
        except SelfBuildWorkspaceError as exc:
            assertions.fail(f"Base candidate workspace error escaped the output guard: {exc}")
        assertions.assertIsNone(candidate_id)
        failure.assert_called_once()
        assertions.assertEqual(failure.call_args.args[0], "workflow.sealed_candidate_read_failed")
        assertions.assertIs(failure.call_args.kwargs["error"], workspace_error)
