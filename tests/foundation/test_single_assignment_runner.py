"""End-to-end contract checks for the restartable runner."""

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agent_rocko import legacy_api as agent_rocko
from agent_rocko.operation_authority import run as operation_authority_run
from agent_rocko.legacy_api import ReviewVerdict
from agent_rocko.legacy_api import RepositoryVerticalSliceOperation
from agent_rocko.legacy_api import run_repository_operation
from agent_rocko.cli import main as cli_main
from agent_rocko.single_assignment_runner import run_operation


def _approved_verdict() -> ReviewVerdict:
    return ReviewVerdict(
        reviewer_identity="reviewer:independent",
        worker_identity="worker:single-assignment",
        assignment_id="single-assignment",
        verification_receipt_id="completion-receipt",
        verdict="approved",
        evidence_ids=("worker-result",),
    )


def test_public_run_preserves_operation_authority_and_runner_uses_non_colliding_export() -> None:
    """The operation-authority ``agent_rocko.run`` must not be overwritten by the runner."""
    assert agent_rocko.run is operation_authority_run
    assert agent_rocko.run_operation is run_operation
    assert agent_rocko.run is not run_operation


def test_runner_completes_and_completed_replay_is_stable(tmp_path: Path) -> None:
    checkpoint = tmp_path / "operation.json"
    first = run_operation(
        checkpoint,
        review_verdict=_approved_verdict(),
        allow_synthetic_demo=True,
    )
    second = run_operation(checkpoint)
    assert first == second
    assert first["status"] == "completed"
    assert checkpoint.is_file()


def test_runner_resumes_after_interruption(tmp_path: Path) -> None:
    checkpoint = tmp_path / "operation.json"
    with pytest.raises(InterruptedError):
        run_operation(
            checkpoint,
            interrupt_after="worker_result",
            allow_synthetic_demo=True,
        )
    assert run_operation(
        checkpoint,
        review_verdict=_approved_verdict(),
        allow_synthetic_demo=True,
    )["status"] == "completed"


def test_cli_drives_repository_completion_and_completed_replay(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    checkpoint = tmp_path / "cli-operation.json"

    assert cli_main([
        "operation", "run", "--checkpoint", str(checkpoint), "--allow-synthetic-demo"
    ]) == 0
    completed_output = capsys.readouterr().out

    assert cli_main(["operation", "run", "--checkpoint", str(checkpoint)]) == 0
    replay_output = capsys.readouterr().out
    assert json.loads(completed_output)["status"] == "completed"
    assert json.loads(completed_output) == json.loads(replay_output)
    assert completed_output == replay_output


def test_cli_accepts_inline_external_review_verdict(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    checkpoint = tmp_path / "inline-cli-operation.json"
    with pytest.raises(InterruptedError, match="verification"):
        run_repository_operation(
            checkpoint,
            interrupt_after="verification",
            allow_synthetic_demo=True,
        )
    state = RepositoryVerticalSliceOperation.reconstruct(checkpoint).state
    claim = next(iter(state.path.assignment.claims.values()))
    verdict = json.dumps(
        ReviewVerdict(
            reviewer_identity="reviewer:independent",
            worker_identity=state.path.worker_identity,
            assignment_id=claim.assignment_id,
            verification_receipt_id=state.path.verification.receipt.receipt_id,
            verdict="approved",
            evidence_ids=tuple(state.path.evidence.evidence_records),
        ).as_dict(),
        separators=(",", ":"),
    )

    assert cli_main([
        "operation", "run", "--checkpoint", str(checkpoint),
        "--review-verdict", verdict,
    ]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "completed"


def test_runner_requires_external_review_and_preserves_resumable_checkpoint(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "absent-review.json"
    with pytest.raises(ValueError, match="review verdict is required"):
        run_operation(checkpoint, allow_synthetic_demo=True)

    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert payload["work"]["status"] == "reviewing"
    assert "completion_receipt" not in payload["work"]
    assert run_operation(checkpoint, review_verdict=_approved_verdict())["status"] == "completed"


def test_runner_declined_review_cannot_complete_and_checkpoint_is_resumable(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "declined-review.json"
    declined = _approved_verdict()
    declined = ReviewVerdict(
        reviewer_identity=declined.reviewer_identity,
        worker_identity=declined.worker_identity,
        assignment_id=declined.assignment_id,
        verification_receipt_id=declined.verification_receipt_id,
        verdict="rejected",
        evidence_ids=declined.evidence_ids,
    )
    with pytest.raises(ValueError, match="reviewed work with fresh evidence"):
        run_operation(
            checkpoint, review_verdict=declined, allow_synthetic_demo=True
        )

    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert payload["work"]["status"] == "reviewing"
    assert payload["review_authority"]["verdict"]["verdict"] == "rejected"
    assert "completion_receipt" not in payload["work"]


def test_runner_invalid_review_cannot_complete_and_checkpoint_is_resumable(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "invalid-review.json"
    invalid = {**_approved_verdict().as_dict(), "verdict": "not-a-review-outcome"}
    with pytest.raises(ValueError, match="verdict"):
        run_operation(
            checkpoint, review_verdict=invalid, allow_synthetic_demo=True
        )

    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert payload["work"]["status"] == "reviewing"
    assert payload["review_authority"]["verdict"] is None
    assert "completion_receipt" not in payload["work"]


def test_runner_approved_review_remains_bound_to_work_evidence_and_receipt(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "approved-review.json"
    result = run_operation(
        checkpoint,
        review_verdict=_approved_verdict(),
        allow_synthetic_demo=True,
    )
    assert result["status"] == "completed"
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    verdict = payload["review_authority"]["verdict"]
    assert verdict["worker_identity"] == payload["worker_identity"]
    assert verdict["assignment_id"] == "single-assignment"
    assert verdict["verification_receipt_id"] == payload["verification"]["receipt"]["receipt_id"]
    assert verdict["evidence_ids"] == ["worker-result"]


def test_runner_rejects_changed_assignment_on_resume(tmp_path: Path) -> None:
    checkpoint = tmp_path / "assignment-replay.json"
    with pytest.raises(InterruptedError):
        run_operation(
            checkpoint,
            interrupt_after="worker_result",
            allow_synthetic_demo=True,
        )

    with pytest.raises(ValueError, match="already owns one assignment"):
        run_operation(
            checkpoint,
            claim={
                "assignment_id": "different-assignment",
                "role": "worker",
                "owned_paths": ["src"],
            },
        )


def test_runner_rejects_stale_evidence_before_review(tmp_path: Path) -> None:
    checkpoint = tmp_path / "operation.json"
    with pytest.raises(InterruptedError):
        run_operation(
            checkpoint,
            interrupt_after="verification",
            allow_synthetic_demo=True,
        )

    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    record = payload["evidence"]["evidence_records"]["worker-result"]
    record["stale"] = True
    record["stale_paths"] = ["src"]
    payload["evidence"]["stale_paths"] = {"worker-result": ["src"]}
    payload["evidence"]["stale_by_receipt"] = {
        "verification-receipt": ["worker-result"]
    }
    checkpoint.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    with pytest.raises(ValueError, match="stale evidence"):
        run_operation(checkpoint)
    persisted = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert persisted["work"]["status"] == "running"
    assert "completion_receipt" not in persisted["work"]


def test_runner_never_invents_worker_or_verification_success_by_default(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "no-synthetic-success.json"
    with pytest.raises(ValueError, match="external worker evidence is required"):
        run_operation(checkpoint, review_verdict=_approved_verdict())

    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert payload["evidence"]["evidence_records"] == {}
    assert payload["verification"] is None
    assert payload["work"]["status"] == "running"
