"""Offline regression coverage for immutable candidate review loops."""

import hashlib
import io
import sys
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController, _Blocked
from agent_rocko.orchestration_workflow_plan import select_repairs
from agent_rocko.production_self_build import ProductionSelfBuildAuthority
from agent_rocko.staged_self_build import AUTHOR_PHASE, COMBINED_PHASE, VALIDATION_PHASE


_CANDIDATE = b'{"candidate_id":"cand-one"}'
_OTHER_CANDIDATE = b'{"candidate_id":"cand-two"}'
_WORKER_PHASE = "operation.worker"


def _workload(wid, phase=_WORKER_PHASE, *, role="worker", depends_on=()):
    return dict(workload_id=wid, capsule_id="capsule-" + wid, role=role,
                routing_phase=phase, prompt="Check the assigned work.",
                depends_on=list(depends_on), max_output_tokens=1024)


class ImmutableCandidateReviewLoopTests(unittest.TestCase):
    def setUp(self):
        journals = {cid: {"candidate_id": cid} for cid in ("cand-one", "cand-two")}
        authority = object.__new__(ProductionSelfBuildAuthority)
        authority._read_journal = journals.__getitem__
        authority.assembler = SimpleNamespace(load_candidate=journals.__getitem__)

        self.contents = {}
        self.operations = {}
        self.controller = object.__new__(OrchestrationWorkflowController)
        self.controller.fabric = SimpleNamespace(
            self_build=authority,
            run_operation=lambda *, operation_id, **_: self.operations[operation_id],
        )
        self.controller.failure_recovery = SimpleNamespace(validate_plan=Mock())
        self.controller._artifact = Mock(side_effect=lambda ref: self.contents[ref["sha256"]])
        self.controller._assess = self._assess
        self.controller._clash_findings = Mock(return_value=[])
        self.controller._resource_status = Mock(return_value="clear")
        self.controller._run_cancellation = Mock(return_value=None)
        self.controller._sync_pause_control = Mock()
        self.controller._check_authority = Mock()
        self.controller._stop = Mock(return_value=None)
        self.controller._ensure_operation = Mock(return_value=None)
        self.controller._inherit_steering = Mock()
        self.controller._observe = Mock()
        self.controller._record_reviews = Mock()
        self.controller._saved = self.operations.__getitem__
        self.controller.read = Mock(return_value="refresh pending")
        self.refresh = Mock()
        self.controller._prepare_refresh = self.refresh

    @staticmethod
    def _assess(original, entry, saved, frozen, **kwargs):
        outputs = dict(frozen)
        outputs.update({w["workload_id"]: saved["outputs"][w["workload_id"]]
                        for w in entry["workloads"] if w["role"] == "worker"})
        return outputs, saved["reviews"]

    def _receipt(self, raw, *, size=None):
        digest = hashlib.sha256(raw).hexdigest()
        self.contents[digest] = raw
        return {"artifact": {"sha256": digest, "size_bytes": len(raw) if size is None else size}}

    def _drive(self, rounds, *, phase=_WORKER_PHASE, upstream=None, reviewer_only=False):
        workers = [_workload("w", phase)]
        review_deps = ["w"]
        if upstream is not None:
            workers = [_workload("u", AUTHOR_PHASE if phase == VALIDATION_PHASE else _WORKER_PHASE),
                       _workload("w", phase, depends_on=["u"])]
            if phase == VALIDATION_PHASE:
                review_deps.insert(0, "u")
        reviewer = _workload("r", "operation.reviewer", role="reviewer", depends_on=review_deps)
        original = [*workers, reviewer]
        snapshot = dict(
            workflow_id="workflow-cli35", status="running", latest_run_request=None, rounds=[],
            config=dict(original_workloads=original, policy=dict(max_repair_rounds=2, max_workers=1)),
        )
        for index, output in enumerate(rounds):
            operation_id = f"op-{index}"
            workloads = original if index == 0 else [workers[-1], reviewer]
            snapshot["rounds"].append(dict(
                operation_id=operation_id, workloads=workloads, context={"original_workloads": original},
            ))
            outputs = {"w": output, "r": {}}
            if index == 0 and upstream is not None:
                outputs["u"] = upstream
            self.operations[operation_id] = dict(
                operation=dict(status="failed", workloads=[]), outputs=outputs,
                reviews={"r": {"verdict": "rejected", "blocking_findings": [
                    {"workload_id": "w", "kind": "repairable", "detail": "Correct the reported defect."},
                ]}},
            )
        self.refresh.reset_mock()
        self.refresh.side_effect = [True] * (len(rounds) - 1) + [False]

        # Inject a reviewer-only selection at the target round. The real planner
        # ordinarily includes the worker named by a repairable finding.
        def select_reviewer_only(*args):
            selected, findings = select_repairs(*args)
            if self.refresh.call_count == len(rounds) - 1:
                selected = [row for row in selected if row["role"] == "reviewer"]
            return selected, findings

        selection = (patch("agent_rocko.orchestration_workflow.select_repairs",
                           side_effect=select_reviewer_only) if reviewer_only else nullcontext())
        with selection:
            return self.controller._drive(SimpleNamespace(snapshot=lambda: snapshot), "run-cli35", None)

    def _assert_blocked(self, rounds, **kwargs):
        with self.assertRaisesRegex(_Blocked, "^review_blocked:immutable_candidate$"):
            self._drive(rounds, **kwargs)
        self.assertEqual([call.args[2] for call in self.refresh.call_args_list], list(range(1, len(rounds))))

    def _assert_refresh(self, rounds, **kwargs):
        self.assertEqual(self._drive(rounds, **kwargs), "refresh pending")
        self.assertEqual([call.args[2] for call in self.refresh.call_args_list], list(range(1, len(rounds) + 1)))

    def test_round_zero_accepts_bare_and_exact_fenced_candidate_handoffs(self):
        for opener in (b"", b"```", b"```json", b"```JSON"):
            with self.subTest(opener=opener):
                raw = b"\n".join((opener, _CANDIDATE, b"```")) if opener else _CANDIDATE
                self._assert_blocked([self._receipt(raw)])

    def test_round_zero_checks_unselected_upstream_handoff(self):
        self._assert_blocked([self._receipt(b"Worker's prose output.")], upstream=self._receipt(_CANDIDATE))

    def test_combined_round_one_blocks_same_candidate_with_new_artifact(self):
        previous = self._receipt(_CANDIDATE)
        current = self._receipt(b'```json\n' + _CANDIDATE + b'\n```')
        self.assertNotEqual(previous["artifact"]["sha256"], current["artifact"]["sha256"])
        self._assert_blocked([previous, current], phase=COMBINED_PHASE)

    def test_combined_round_one_refreshes_for_a_different_candidate(self):
        self._assert_refresh([self._receipt(_CANDIDATE), self._receipt(_OTHER_CANDIDATE)], phase=COMBINED_PHASE)

    def test_round_zero_refreshes_validation_worker(self):
        self._assert_refresh([self._receipt(b"Validation output.")], phase=VALIDATION_PHASE,
                             upstream=self._receipt(_CANDIDATE))

    def test_round_zero_refreshes_without_self_build_authority(self):
        self.controller.fabric.self_build = None
        self._assert_refresh([self._receipt(_CANDIDATE)])
        self.controller._artifact.assert_not_called()

    def test_empty_worker_selection_refreshes(self):
        candidate = self._receipt(_CANDIDATE)
        self._assert_refresh([candidate], reviewer_only=True)
        self._assert_refresh([candidate, candidate], phase=COMBINED_PHASE, reviewer_only=True)

    def test_round_zero_refreshes_for_invalid_handoffs(self):
        for raw in (
            b"Candidate follows: " + _CANDIDATE,
            b"[" + _CANDIDATE + b"]",
            b'{"nested":' + _CANDIDATE + b"}",
            b'{"candidate_id":"cand-one","candidate_id":"cand-two"}',
            b'{"candidate_id":"cand-one","note":NaN}',
            b'{"candidate_id":"cand-one","note":Infinity}',
            b'{"candidate_id":"cand-one","note":-Infinity}',
            b'{"candidate_id":"cand-unknown"}',
            b"``` json\n" + _CANDIDATE + b"\n```",
            b"```status``` copied below\n" + _CANDIDATE + b"\n```",
            b"`" + _CANDIDATE + b"`",
            _CANDIDATE + b"\xff",
        ):
            with self.subTest(raw=raw):
                self._assert_refresh([self._receipt(raw)])

    def test_declared_oversize_refreshes_without_reading_artifact(self):
        self._assert_refresh([self._receipt(_CANDIDATE, size=65537)])
        self.controller._artifact.assert_not_called()

    def test_actual_oversize_refreshes_even_if_metadata_is_in_bounds(self):
        raw = _CANDIDATE.ljust(65537, b" ")
        self._assert_refresh([self._receipt(raw, size=len(_CANDIDATE))])
        self.controller._artifact.assert_called_once()

    def test_combined_round_one_refreshes_with_non_dict_previous_outputs(self):
        self.controller._saved = Mock(return_value={"outputs": ["w"]})
        try:
            self._assert_refresh([self._receipt(_CANDIDATE), self._receipt(_CANDIDATE)], phase=COMBINED_PHASE)
        except AttributeError as exc:
            self.fail(f"Malformed previous outputs prevented refresh: {exc}")


def test_cli35_immutable_candidate_review_loop():
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream).run(suite)
    assert result.wasSuccessful(), stream.getvalue()
