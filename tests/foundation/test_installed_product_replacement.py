"""Installed whole-product replacement request and native-plan tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.installed_product_replacement import (
    INSTALLED_PRODUCT_ENVELOPE_PATHS,
    InstalledProductRecoveryHandoff,
    InstalledProductReplacementApproval,
    InstalledProductReplacementAuthority,
    InstalledProductReplacementConflict,
    InstalledProductReplacementError,
    InstalledProductReplacementRequest,
    inspect_installed_product_manifest,
    load_installed_product_replacement_request,
    load_native_active_build_id,
)


ROOT = Path(__file__).resolve().parents[2]


def _write_envelope(root: Path, marker: str) -> None:
    for index, relative_path in enumerate(INSTALLED_PRODUCT_ENVELOPE_PATHS):
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f"{marker}:{index}:{relative_path}\n".encode())


def _write_active(root: Path, build_id: str) -> None:
    manifest = inspect_installed_product_manifest(root, build_id=build_id)
    rows = [
        "AGENT_ROCKO_GUARDIAN_ACTIVE\t1",
        f"build_id\t{build_id}",
        "activated_at_ns\t1",
        "health_host\t127.0.0.1",
        "health_port\t10190",
        "health_timeout_ms\t300000",
        "max_restart_attempts\t3",
    ]
    rows.extend(
        f"file\t{item.relative_path}\t{item.bytes}\t{item.sha256}"
        for item in manifest.files
    )
    state = root / "guardian-state"
    state.mkdir()
    (state / "active.guard").write_text("\n".join(rows) + "\n", encoding="utf-8")


def _request(candidate: Path, *, expected: str = "build-old"):
    manifest = inspect_installed_product_manifest(candidate, build_id="build-new")
    handoff = InstalledProductRecoveryHandoff(
        1,
        "handoff-product-1",
        "operation-product-1",
        "checkpoint-product-1",
        "Install the independently qualified whole-product envelope.",
        "build-new",
        expected,
        "nonce-product-1",
        10,
    )
    request = InstalledProductReplacementRequest(
        1,
        "transaction-product-1",
        "agent-rocko.windows-guardian/1",
        expected,
        str(candidate.resolve()),
        manifest,
        handoff,
        "127.0.0.1",
        10190,
        300000,
        3,
        11,
    )
    approval = InstalledProductReplacementApproval(
        "approval-product-1", request.sha256(), "user", 12, 100
    )
    return request, approval


def test_exact_manifest_request_schema_and_round_trip(tmp_path: Path):
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    _write_envelope(candidate, "new")
    request, _ = _request(candidate)

    schema = json.loads(
        (ROOT / "contracts/product/installed-product-replacement.schema.json").read_text()
    )
    Draft202012Validator(schema).validate(request.as_dict())
    request_path = tmp_path / "request.json"
    request_path.write_text(
        json.dumps(request.as_dict(), sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    assert load_installed_product_replacement_request(request_path) == request
    assert request.candidate.sha256() == hashlib.sha256(
        json.dumps(
            request.candidate.as_dict(), sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def test_prepare_is_exact_replayable_and_cannot_promote(tmp_path: Path):
    install = tmp_path / "installed"
    candidate = tmp_path / "candidate"
    install.mkdir()
    candidate.mkdir()
    _write_envelope(install, "old")
    _write_envelope(candidate, "new")
    _write_active(install, "build-old")
    request, approval = _request(candidate)
    authority = InstalledProductReplacementAuthority(
        install, guardian_id="agent-rocko.windows-guardian/1"
    )

    first = authority.prepare(request, approval, observed_at_ns=13)
    second = authority.prepare(request, approval, observed_at_ns=14)
    assert first == second
    assert first.promotion_performed is False
    plan = Path(first.plan_path).read_text(encoding="utf-8")
    assert plan.startswith("AGENT_ROCKO_GUARDIAN_PLAN\t1\n")
    assert "guardian_id\tagent-rocko.windows-guardian/1\n" in plan
    assert "candidate_build_id\tbuild-new\n" in plan
    assert "expected_active_build_id\tbuild-old\n" in plan
    assert plan.count("\nfile\t") == 6
    assert "executable" not in plan
    pending = authority.arm(first)
    assert pending.read_bytes() == Path(first.plan_path).read_bytes()
    assert authority.arm(first) == pending


def test_request_fails_closed_on_approval_active_and_candidate_drift(tmp_path: Path):
    install = tmp_path / "installed"
    candidate = tmp_path / "candidate"
    install.mkdir()
    candidate.mkdir()
    _write_envelope(install, "old")
    _write_envelope(candidate, "new")
    _write_active(install, "build-old")
    request, approval = _request(candidate)
    authority = InstalledProductReplacementAuthority(
        install, guardian_id="agent-rocko.windows-guardian/1"
    )

    wrong = InstalledProductReplacementApproval(
        "approval-wrong", "0" * 64, "user", 12, 100
    )
    with pytest.raises(InstalledProductReplacementError, match="approval"):
        authority.prepare(request, wrong, observed_at_ns=13)

    target = candidate / "app.json"
    target.write_bytes(target.read_bytes() + b"drift")
    with pytest.raises(InstalledProductReplacementConflict, match="candidate"):
        authority.prepare(request, approval, observed_at_ns=13)

    _write_envelope(candidate, "new")
    active = install / "guardian-state/active.guard"
    active.write_text(active.read_text().replace("build-old", "build-other", 1))
    assert load_native_active_build_id(active) == "build-other"
    with pytest.raises(InstalledProductReplacementConflict, match="active"):
        authority.prepare(request, approval, observed_at_ns=13)


def test_arm_rejects_another_pending_transaction(tmp_path: Path):
    install = tmp_path / "installed"
    candidate = tmp_path / "candidate"
    install.mkdir()
    candidate.mkdir()
    _write_envelope(install, "old")
    _write_envelope(candidate, "new")
    _write_active(install, "build-old")
    request, approval = _request(candidate)
    authority = InstalledProductReplacementAuthority(
        install, guardian_id="agent-rocko.windows-guardian/1"
    )
    prepared = authority.prepare(request, approval, observed_at_ns=13)
    pending = install / "guardian-state/pending.guard"
    pending.write_text("different\n", encoding="utf-8")
    with pytest.raises(InstalledProductReplacementConflict, match="another"):
        authority.arm(prepared)
