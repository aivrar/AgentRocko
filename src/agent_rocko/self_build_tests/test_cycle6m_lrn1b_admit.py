import contextlib
import os
import tempfile
import unittest
from types import SimpleNamespace as NS

from agent_rocko import orchestrator_application_services as services
from agent_rocko.harness_event_store import HarnessEventStore, HarnessExecutionLeaseUnavailable
from agent_rocko.historical_failure_curriculum import (FailureCurriculumError, HeldOutLeakageError,
                                                       HistoricalFailureCurriculum)

REVIEW = "a" * 64
STATE = {"revision": 3, "config": {"owner_capsule_id": "rocko"}, "rounds": [{"operation_id": "op-1"}]}


def _controller(verdict, lease=contextlib.nullcontext, denied=(), status=("blocked", "clear"), review=REVIEW):
    row = {"role": "reviewer", "workload_id": "r", "artifact": {"sha256": review}, "review": {"verdict": verdict}}

    def require(**kwargs):
        if kwargs["permission"] in denied:
            raise PermissionError(kwargs["permission"])

    return NS(fabric=NS(require_capsule_permission=require),
              _journal=lambda workflow_id: NS(execution_lease=lease, snapshot=lambda: STATE),
              _projection=lambda snapshot: {"status": status[0], "resource_status": status[1], "reason": "x"},
              _saved=lambda operation_id: {"outputs": {"r": row}})


def _admit(controller, curriculum, split, capsule_id="rocko", revision=3):
    return services._admit_failure_case(controller, curriculum, principal_id="u", capsule_id=capsule_id,
                                        workflow_id="wf-1", expected_revision=revision, split=split)


class Lrn1bFailureCases(unittest.TestCase):
    def test_guards_refuse_admission(self):
        self.assertTrue(hasattr(services, "_admit_failure_case"), "gap: _admit_failure_case is missing")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            curriculum = HistoricalFailureCurriculum(root)
            with self.assertRaises(PermissionError):
                _admit(_controller("rejected"), curriculum, "held_out", capsule_id="other")
            for permission in ("read_content", "publish_content"):
                with self.assertRaises(PermissionError):
                    _admit(_controller("rejected", denied=(permission,)), curriculum, "held_out")
            for revision in (2, 0):
                with self.assertRaises(ValueError):
                    _admit(_controller("rejected"), curriculum, "held_out", revision=revision)
            for status in (("running", "clear"), ("blocked", "held")):
                with self.assertRaises(ValueError):
                    _admit(_controller("rejected", status=status), curriculum, "held_out")
            curriculum.assert_training_provenance_clean([REVIEW])

    def test_admit_split(self):
        self.assertTrue(hasattr(services, "_admit_failure_case"), "gap: _admit_failure_case is missing")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            curriculum = HistoricalFailureCurriculum(root)
            with self.assertRaises(ValueError):
                _admit(_controller(None), curriculum, "held_out")
            first = _admit(_controller("rejected"), curriculum, "held_out")
            self.assertEqual((first["case"]["split"], first["replayed"]), ("held_out", False))
            self.assertTrue(_admit(_controller("rejected"), curriculum, "held_out")["replayed"])
            with self.assertRaises(RuntimeError):
                _admit(_controller("rejected"), curriculum, "development")
            with self.assertRaises(HeldOutLeakageError):
                curriculum.assert_training_provenance_clean([REVIEW])

    def test_overlapping_admission_replays(self):
        self.assertTrue(hasattr(services, "_admit_failure_case"), "gap: _admit_failure_case is missing")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            curriculum = HistoricalFailureCurriculum(root)
            store = HarnessEventStore(os.path.join(root, "events.sqlite3"))
            controller = _controller("rejected", lambda: store.acquire_execution_lease("wf-1"))
            with store.acquire_execution_lease("wf-1"):
                with self.assertRaises(HarnessExecutionLeaseUnavailable):
                    _admit(controller, curriculum, "held_out")
            self.assertFalse(_admit(controller, curriculum, "held_out")["replayed"])
            with store.acquire_execution_lease("wf-1"):
                self.assertTrue(_admit(controller, curriculum, "held_out")["replayed"])
                with self.assertRaises(HarnessExecutionLeaseUnavailable):
                    _admit(controller, curriculum, "development")

    def test_held_lease_replay_rechecks_eligibility(self):
        self.assertTrue(hasattr(services, "_admit_failure_case"), "gap: _admit_failure_case is missing")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            curriculum = HistoricalFailureCurriculum(root)
            store = HarnessEventStore(os.path.join(root, "events.sqlite3"))

            def lease():
                return store.acquire_execution_lease("wf-1")

            first = _admit(_controller("rejected", lease), curriculum, "held_out")
            with store.acquire_execution_lease("wf-1"):
                with self.assertRaises(ValueError):
                    _admit(_controller("rejected", lease, status=("running", "clear")), curriculum, "held_out")
                with self.assertRaises(HarnessExecutionLeaseUnavailable):
                    _admit(_controller("rejected", lease, review="b" * 64), curriculum, "held_out")
                fixture = curriculum._content_path(first["case"]["replay_fixture_sha256"])
                os.chmod(fixture, 0o600)
                fixture.write_bytes(b"{}")
                with self.assertRaises(FailureCurriculumError):
                    _admit(_controller("rejected", lease), curriculum, "held_out")
