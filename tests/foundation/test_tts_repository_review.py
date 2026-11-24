"""Focused checks for fail-closed TTS repository independent review."""

from __future__ import annotations

import socket
import subprocess
import sys
import urllib.request

from agent_rocko.legacy_api import (
    ReviewVerdict,
    RepositoryVerticalSliceOperation,
    compose_tts_repository_review,
    compose_tts_repository_verification,
    record_tts_repository_review,
)

from .test_tts_repository_verification import (
    _bridge_result,
    _observation,
    _recorded_driver,
    _session,
)


def _reviewed_driver(tmp_path):
    session = _session()
    driver, result, artifact = _recorded_driver(tmp_path, session)
    driver = compose_tts_repository_verification(
        driver, result, artifact, _observation(session), evidence_id="evidence"
    )
    return driver, result, artifact


def _verdict(*, reviewer: str = "reviewer", **changes):
    fields = {
        "reviewer_identity": reviewer,
        "worker_identity": "worker",
        "assignment_id": "work",
        "verification_receipt_id": "receipt",
        "verdict": "approved",
        "evidence_ids": ("evidence",),
    }
    fields.update(changes)
    return ReviewVerdict(**fields)


def test_records_exact_independent_verdict_once_and_reconstructs(tmp_path, monkeypatch):
    driver, result, artifact = _reviewed_driver(tmp_path)
    calls = []
    original = RepositoryVerticalSliceOperation.transition

    def spy(self, callback):
        calls.append(callback)
        return original(self, callback)

    monkeypatch.setattr(RepositoryVerticalSliceOperation, "transition", spy)
    updated = record_tts_repository_review(driver, result, artifact, _verdict())

    assert updated is not driver
    assert len(calls) == 1
    assert updated.state.path.review_authority.verdict == _verdict()
    assert RepositoryVerticalSliceOperation.reconstruct(driver.checkpoint_path) == updated
    assert compose_tts_repository_review is record_tts_repository_review


def test_recording_review_opens_no_process_socket_network_or_tts_transport(
    tmp_path, monkeypatch
):
    driver, result, artifact = _reviewed_driver(tmp_path)
    boundary_calls = []

    def forbid_boundary(*args, **kwargs):
        boundary_calls.append((args, kwargs))
        raise AssertionError("repository review composition must not open a boundary")

    monkeypatch.setattr(subprocess, "Popen", forbid_boundary)
    monkeypatch.setattr(socket, "socket", forbid_boundary)
    monkeypatch.setattr(socket, "create_connection", forbid_boundary)
    monkeypatch.setattr(urllib.request, "urlopen", forbid_boundary)
    monkeypatch.setattr(
        "agent_rocko.tts_operation_bridge.bridge_tts_operation", forbid_boundary
    )

    updated = record_tts_repository_review(driver, result, artifact, _verdict())

    assert updated is not driver
    assert not boundary_calls


def test_installed_wheel_exports_repository_review_composers(tmp_path, code_wheel):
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
from agent_rocko.legacy_api import compose_tts_repository_review, record_tts_repository_review

assert Path(agent_rocko.__file__).resolve().is_relative_to(Path({str(target)!r}).resolve())
assert agent_rocko.compose_tts_repository_review is compose_tts_repository_review
assert agent_rocko.record_tts_repository_review is record_tts_repository_review
assert compose_tts_repository_review is record_tts_repository_review
'''
    subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=isolated_cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def test_rejections_are_noops_and_preserve_checkpoint(tmp_path, monkeypatch):
    calls = []
    original = RepositoryVerticalSliceOperation.transition

    def spy(self, callback):
        calls.append(callback)
        return original(self, callback)

    monkeypatch.setattr(RepositoryVerticalSliceOperation, "transition", spy)
    driver, result, artifact = _reviewed_driver(tmp_path / "base")
    unverified, _, _ = _recorded_driver(tmp_path / "unverified", _session())
    cases = (
        (driver, None, artifact, _verdict()),
        (driver, result, None, _verdict()),
        (driver, result, artifact, None),
        (driver, result, artifact, _verdict(reviewer="worker")),
        (driver, _bridge_result(_session(), accepted=False), artifact, _verdict()),
        (unverified, result, artifact, _verdict()),
        (driver, result, artifact, _verdict(assignment_id="other")),
    )
    for current, bridge, current_artifact, verdict in cases:
        before = current.checkpoint_path.read_bytes()
        prior = len(calls)
        assert record_tts_repository_review(current, bridge, current_artifact, verdict) is current
        assert len(calls) == prior
        assert current.checkpoint_path.read_bytes() == before


def test_duplicate_after_reload_is_a_noop(tmp_path, monkeypatch):
    driver, result, artifact = _reviewed_driver(tmp_path)
    updated = record_tts_repository_review(driver, result, artifact, _verdict())
    restored = RepositoryVerticalSliceOperation.reconstruct(updated.checkpoint_path)
    before = restored.checkpoint_path.read_bytes()
    calls = []
    original = RepositoryVerticalSliceOperation.transition

    def spy(self, callback):
        calls.append(callback)
        return original(self, callback)

    monkeypatch.setattr(RepositoryVerticalSliceOperation, "transition", spy)
    assert record_tts_repository_review(restored, result, artifact, _verdict()) is restored
    assert not calls
    assert restored.checkpoint_path.read_bytes() == before
