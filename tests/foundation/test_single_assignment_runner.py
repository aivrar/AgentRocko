"""End-to-end contract checks for the restartable repository runner through the CLI."""

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agent_rocko.review_authority import ReviewVerdict
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation
from agent_rocko.repository_operation_runner import run_repository_operation
from agent_rocko.cli import main as cli_main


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
