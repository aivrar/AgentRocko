"""Focused checks for fail-closed TTS repository completion."""

from __future__ import annotations

import subprocess
import sys

import pytest

from agent_rocko.legacy_api import (
    RepositoryVerticalSliceOperation,
    compose_tts_repository_completion,
    compose_tts_repository_review,
    compose_tts_repository_verification,
    record_tts_repository_completion,
)
from agent_rocko.repository_vertical_slice import RepositoryVerticalSlice

from .test_tts_repository_verification import (
    _artifact,
    _bridge_result,
    _observation,
    _recorded_driver,
    _session,
)
from .test_tts_repository_review import _verdict


def _reviewed_driver(tmp_path):
    session = _session()
    driver, result, artifact = _recorded_driver(tmp_path, session)
    driver = compose_tts_repository_verification(
        driver, result, artifact, _observation(session), evidence_id="evidence"
    )
    driver = compose_tts_repository_review(driver, result, artifact, _verdict())
    return driver, result, artifact


def _with_untrusted_worker(driver, result, artifact):
    # This simulates a malformed/reconstructed input that bypassed dataclass
    # construction; the composer must still reject it before persistence.
    object.__setattr__(driver.state.path, "worker_identity", "other")
    return driver, result, artifact


def _without_completion_receipt(driver, result, artifact):
    object.__setattr__(result.operation_state, "completion_receipt", None)
    return driver, result, artifact


def _with_rejected_bridge_result(driver, result, artifact):
    object.__setattr__(result, "operation_rejection", object())
    return driver, result, artifact


def _with_unsuccessful_receipt_record(driver, result, artifact):
    object.__setattr__(driver.state.path.receipt_authority.records[0], "exit_code", 1)
    return driver, result, artifact


def _without_verification(driver, result, artifact):
    object.__setattr__(driver.state.path, "verification", None)
    return driver, result, artifact


def _with_denied_review(driver, result, artifact):
    object.__setattr__(driver.state.path.review_authority.verdict, "verdict", "rejected")
    return driver, result, artifact


def _with_nonreviewing_work(driver, result, artifact):
    object.__setattr__(driver.state.path.work, "status", "running")
    return driver, result, artifact


def test_completes_exact_approved_result_once_and_reconstructs(tmp_path, monkeypatch):
    driver, result, artifact = _reviewed_driver(tmp_path)
    calls = []
    complete_calls = []
    original = RepositoryVerticalSliceOperation.transition
    original_complete = RepositoryVerticalSlice.complete

    def spy(self, callback):
        calls.append(callback)
        return original(self, callback)

    def complete_spy(self, receipt, *, observed_at_ms):
        complete_calls.append((self, receipt, observed_at_ms))
        return original_complete(self, receipt, observed_at_ms=observed_at_ms)

    monkeypatch.setattr(RepositoryVerticalSliceOperation, "transition", spy)
    monkeypatch.setattr(RepositoryVerticalSlice, "complete", complete_spy)
    updated = record_tts_repository_completion(
        driver, result, artifact, observed_at_ms=3
    )

    assert updated is not driver
    assert len(calls) == 1
    assert complete_calls == [(driver.state, result.operation_state.completion_receipt, 3)]
    assert updated.state.path.operation_status == "completed"
    assert updated.state.worker is not None and updated.state.worker.status == "released"
    assert RepositoryVerticalSliceOperation.reconstruct(driver.checkpoint_path) == updated
    assert compose_tts_repository_completion is record_tts_repository_completion


@pytest.mark.parametrize(
    "mutate",
    (
        lambda driver, result, artifact: (driver, None, artifact),
        lambda driver, result, artifact: (driver, _bridge_result(_session(), accepted=False), artifact),
        _with_rejected_bridge_result,
        lambda driver, result, artifact: (driver, _bridge_result(_session(), status="running"), artifact),
        lambda driver, result, artifact: (driver, _bridge_result(_session(), operation_id="other"), artifact),
        _without_completion_receipt,
        _with_unsuccessful_receipt_record,
        _without_verification,
        _with_denied_review,
        _with_nonreviewing_work,
        lambda driver, result, artifact: (driver, result, _artifact(_session(), job_id="other-job")),
        _with_untrusted_worker,
        lambda driver, result, artifact: (driver, result, artifact, "not-an-int"),
    ),
    ids=(
        "missing",
        "unaccepted",
        "bridge-rejection",
        "incomplete",
        "stale",
        "missing-receipt",
        "unsuccessful-receipt-record",
        "missing-verification",
        "denied-review",
        "nonreviewing-work",
        "artifact-mismatch",
        "worker-mismatch",
        "invalid-time",
    ),
)
def test_rejections_preserve_identity_and_checkpoint_without_transition(
    tmp_path, monkeypatch, mutate
):
    driver, result, artifact = _reviewed_driver(tmp_path)
    before = driver.checkpoint_path.read_bytes()
    calls = []
    original = RepositoryVerticalSliceOperation.transition

    def spy(self, callback):
        calls.append(callback)
        return original(self, callback)

    monkeypatch.setattr(RepositoryVerticalSliceOperation, "transition", spy)
    values = mutate(driver, result, artifact)
    invalid_driver, invalid_result, invalid_artifact = values[:3]
    observed_at_ms = values[3] if len(values) == 4 else 3
    updated = record_tts_repository_completion(
        invalid_driver, invalid_result, invalid_artifact, observed_at_ms=observed_at_ms
    )

    assert updated is invalid_driver
    assert not calls
    assert driver.checkpoint_path.read_bytes() == before


def test_duplicate_completion_is_an_identity_preserving_noop(tmp_path, monkeypatch):
    driver, result, artifact = _reviewed_driver(tmp_path)
    completed = record_tts_repository_completion(driver, result, artifact, observed_at_ms=3)
    before = completed.checkpoint_path.read_bytes()
    calls = []
    monkeypatch.setattr(
        RepositoryVerticalSliceOperation,
        "transition",
        lambda self, callback: calls.append(callback),
    )

    updated = record_tts_repository_completion(completed, result, artifact, observed_at_ms=4)

    assert updated is completed
    assert not calls
    assert completed.checkpoint_path.read_bytes() == before


def test_canonical_reconstruction_completes_after_restart(tmp_path, monkeypatch):
    driver, result, artifact = _reviewed_driver(tmp_path)
    calls = []
    original = RepositoryVerticalSliceOperation.transition
    restored = RepositoryVerticalSliceOperation.reconstruct(driver.checkpoint_path)
    reconstructed_result = type(result).from_dict(result.to_dict())
    reconstructed_artifact = type(artifact)(**artifact.as_dict())

    monkeypatch.setattr(
        RepositoryVerticalSliceOperation,
        "transition",
        lambda self, callback: calls.append(callback) or original(self, callback),
    )

    updated = record_tts_repository_completion(
        restored, reconstructed_result, reconstructed_artifact, observed_at_ms=3
    )

    assert updated is not restored
    assert len(calls) == 1
    assert updated.state.path.operation_status == "completed"
    assert RepositoryVerticalSliceOperation.reconstruct(driver.checkpoint_path) == updated


def test_installed_wheel_exports_repository_completion_composers(tmp_path, code_wheel):
    target = tmp_path / "installed"
    isolated_cwd = tmp_path / "outside-repository"
    isolated_cwd.mkdir()
    wheel = code_wheel
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--no-index",
            "--target",
            str(target),
            str(wheel),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    script = f'''\
import sys
from pathlib import Path

sys.path.insert(0, {str(target)!r})
from agent_rocko import legacy_api as agent_rocko
from agent_rocko.legacy_api import compose_tts_repository_completion, record_tts_repository_completion

assert Path(agent_rocko.__file__).resolve().is_relative_to(Path({str(target)!r}).resolve())
assert agent_rocko.compose_tts_repository_completion is compose_tts_repository_completion
assert agent_rocko.record_tts_repository_completion is record_tts_repository_completion
assert compose_tts_repository_completion is record_tts_repository_completion
'''
    subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=isolated_cwd,
        check=True,
        capture_output=True,
        text=True,
    )
