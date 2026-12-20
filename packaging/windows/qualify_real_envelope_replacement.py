"""Qualify native guardian replacement against two real portable generations.

The qualifier never launches the replaceable runtime.  It builds a confined
installed-product fixture from a previously qualified portable generation,
uses the production replacement authority and native guardian to switch the
exact six-file envelope to a candidate generation, verifies every identity,
then explicitly rolls the transaction back and verifies the prior envelope.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.installed_product_replacement import (  # noqa: E402
    INSTALLED_PRODUCT_ENVELOPE_PATHS,
    InstalledProductRecoveryHandoff,
    InstalledProductReplacementApproval,
    InstalledProductReplacementAuthority,
    InstalledProductReplacementRequest,
    inspect_installed_product_manifest,
    load_native_active_build_id,
)


GUARDIAN_ID = "agent-rocko.windows-guardian/1"
GUARDIAN_NAME = "AgentRocko.exe"
RUNTIME_NAME = "AgentRockoRuntime.exe"
MAX_CAPTURE_CHARS = 4096


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _run(argv: list[str], *, cwd: Path, timeout: int = 600) -> dict[str, Any]:
    started = time.monotonic()
    result = subprocess.run(
        argv,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    receipt = {
        "argv": argv,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "exit_code": result.returncode,
        "stderr": result.stderr[-MAX_CAPTURE_CHARS:],
        "stdout": result.stdout[-MAX_CAPTURE_CHARS:],
    }
    if result.returncode != 0:
        raise RuntimeError(f"guardian command failed: {receipt}")
    return receipt


def _materialize(source: Path, destination: Path) -> str:
    if source.is_symlink() or not source.is_file():
        raise RuntimeError(f"source is not a safe regular file: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, destination)
        return "hard-link"
    except OSError:
        shutil.copy2(source, destination)
        return "copy"


def _portable_runtime(generation: Path) -> Path:
    current = generation / RUNTIME_NAME
    if current.is_file() and not current.is_symlink():
        return current
    legacy = generation / GUARDIAN_NAME
    if legacy.is_file() and not legacy.is_symlink():
        return legacy
    raise RuntimeError(f"portable runtime host is missing: {generation}")


def _build_id(generation: Path) -> str:
    return f"build-{_sha256(generation / 'linux/rootfs.tar.gz')}"


def _journal_phase(path: Path) -> str:
    payload = path.read_text(encoding="utf-8")
    for line in payload.splitlines():
        key, separator, value = line.partition("\t")
        if separator and key == "phase":
            return value
    raise RuntimeError(f"journal phase is missing: {path}")


def _event_count(state_root: Path) -> int:
    path = state_root / "operations.jsonl"
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line)


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, indent=2, sort_keys=True) + "\n"
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _prepare_replacement(
    install: Path,
    candidate: Path,
    *,
    prior_build_id: str,
    candidate_build_id: str,
    transaction_id: str,
):
    candidate_manifest = inspect_installed_product_manifest(
        candidate, build_id=candidate_build_id
    )
    now = max(time.time_ns(), 1)
    handoff = InstalledProductRecoveryHandoff(
        1,
        f"handoff-{transaction_id}",
        f"operation-{transaction_id}",
        f"checkpoint-{transaction_id}",
        "Qualify real installed product envelope replacement and rollback.",
        candidate_build_id,
        prior_build_id,
        f"nonce-{transaction_id}",
        now,
    )
    request = InstalledProductReplacementRequest(
        1,
        transaction_id,
        GUARDIAN_ID,
        prior_build_id,
        str(candidate.resolve(strict=True)),
        candidate_manifest,
        handoff,
        "127.0.0.1",
        10190,
        300_000,
        3,
        now + 1,
    )
    approval = InstalledProductReplacementApproval(
        f"approval-{transaction_id}",
        request.sha256(),
        "independent-release-qualification",
        now + 2,
        now + 900_000_000_000,
    )
    authority = InstalledProductReplacementAuthority(
        install, guardian_id=GUARDIAN_ID
    )
    prepared = authority.prepare(request, approval, observed_at_ns=now + 3)
    pending = authority.arm(prepared)
    return candidate_manifest, prepared, pending


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--previous-generation", required=True, type=Path)
    parser.add_argument("--candidate-generation", required=True, type=Path)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if os.name != "nt":
        raise RuntimeError("real envelope replacement qualification requires Windows")

    previous = args.previous_generation.resolve(strict=True)
    candidate = args.candidate_generation.resolve(strict=True)
    state_root = args.state_root.resolve(strict=False)
    if state_root.exists():
        raise RuntimeError("qualification state root must be fresh")
    if state_root.parent != (ROOT / "build/qualification").resolve(strict=True):
        raise RuntimeError("qualification state root must be directly under build/qualification")
    output_path = args.output.resolve(strict=False)
    for forbidden_root in (state_root, previous, candidate):
        try:
            output_path.relative_to(forbidden_root)
        except ValueError:
            continue
        raise RuntimeError("qualification output path must be outside state_root and input generations")
    install = state_root / "installed"
    install.mkdir(parents=True)

    candidate_guardian = candidate / GUARDIAN_NAME
    stable_guardian_sha256 = _sha256(candidate_guardian)
    materialization: dict[str, str] = {
        GUARDIAN_NAME: _materialize(candidate_guardian, install / GUARDIAN_NAME),
        RUNTIME_NAME: _materialize(_portable_runtime(previous), install / RUNTIME_NAME),
    }
    for relative_path in INSTALLED_PRODUCT_ENVELOPE_PATHS:
        if relative_path == RUNTIME_NAME:
            continue
        materialization[relative_path] = _materialize(
            previous / relative_path, install / relative_path
        )

    previous_build_id = _build_id(previous)
    candidate_build_id = _build_id(candidate)
    transaction_id = f"real-envelope-{candidate_build_id.removeprefix('build-')[:16]}"
    guardian = install / GUARDIAN_NAME
    bootstrap = _run(
        [
            str(guardian),
            "--guardian-bootstrap",
            previous_build_id,
            "--health-port",
            "10190",
            "--health-timeout-ms",
            "300000",
            "--max-restart-attempts",
            "3",
        ],
        cwd=install,
    )
    prior_manifest = inspect_installed_product_manifest(
        install, build_id=previous_build_id
    )
    candidate_manifest, prepared, pending = _prepare_replacement(
        install,
        candidate,
        prior_build_id=previous_build_id,
        candidate_build_id=candidate_build_id,
        transaction_id=transaction_id,
    )
    if not pending.is_file():
        raise RuntimeError("replacement authority did not arm the native guardian")

    apply_receipt = _run(
        [str(guardian), "--guardian-apply", prepared.plan_path], cwd=install
    )
    applied_manifest = inspect_installed_product_manifest(
        install, build_id=candidate_build_id
    )
    if applied_manifest != candidate_manifest:
        raise RuntimeError("installed envelope differs from the reviewed candidate")
    active_after_apply = load_native_active_build_id(
        install / "guardian-state/active.guard"
    )
    if active_after_apply != candidate_build_id:
        raise RuntimeError("guardian did not activate the candidate build")
    if _sha256(guardian) != stable_guardian_sha256:
        raise RuntimeError("stable guardian changed during envelope replacement")
    journal = install / "guardian-state/transactions" / f"{transaction_id}.guard"
    phase_after_apply = _journal_phase(journal)
    if phase_after_apply != "activated":
        raise RuntimeError(f"unexpected applied journal phase: {phase_after_apply}")

    rollback_receipt = _run(
        [str(guardian), "--guardian-rollback", transaction_id], cwd=install
    )
    rolled_back_manifest = inspect_installed_product_manifest(
        install, build_id=previous_build_id
    )
    if rolled_back_manifest != prior_manifest:
        raise RuntimeError("explicit rollback did not restore the prior envelope")
    active_after_rollback = load_native_active_build_id(
        install / "guardian-state/active.guard"
    )
    if active_after_rollback != previous_build_id:
        raise RuntimeError("guardian did not restore the prior build identity")
    phase_after_rollback = _journal_phase(journal)
    if phase_after_rollback != "rolled_back":
        raise RuntimeError(f"unexpected rollback journal phase: {phase_after_rollback}")

    evidence = {
        "schema_version": "1.0.0",
        "qualification": "native-guardian-real-portable-envelope-replacement",
        "status": "passed",
        "previous_generation": {
            "path": str(previous),
            "build_id": previous_build_id,
            "rootfs_bytes": (previous / "linux/rootfs.tar.gz").stat().st_size,
            "rootfs_sha256": previous_build_id.removeprefix("build-"),
        },
        "candidate_generation": {
            "path": str(candidate),
            "build_id": candidate_build_id,
            "rootfs_bytes": (candidate / "linux/rootfs.tar.gz").stat().st_size,
            "rootfs_sha256": candidate_build_id.removeprefix("build-"),
        },
        "guardian": {
            "guardian_id": GUARDIAN_ID,
            "bytes": guardian.stat().st_size,
            "sha256": stable_guardian_sha256,
            "stable_survival_boundary_unchanged": True,
            "bootstrap": bootstrap,
        },
        "transaction": {
            "transaction_id": transaction_id,
            "request_sha256": prepared.request_sha256,
            "plan_sha256": prepared.plan_sha256,
            "promotion_performed_during_review": prepared.promotion_performed,
            "exact_replaceable_envelope": list(INSTALLED_PRODUCT_ENVELOPE_PATHS),
            "phase_after_apply": phase_after_apply,
            "phase_after_explicit_rollback": phase_after_rollback,
            "active_after_apply": active_after_apply,
            "active_after_rollback": active_after_rollback,
            "apply": apply_receipt,
            "rollback": rollback_receipt,
        },
        "durability": {
            "state_root": str(state_root),
            "operation_event_count": _event_count(install / "guardian-state"),
            "materialization": materialization,
            "state_retained_for_audit": True,
        },
        "side_effect_boundaries": {
            "ui_started": False,
            "runtime_started": False,
            "listener_started": False,
            "wsl_distro_started": False,
            "network_used": False,
            "gpu_used": False,
            "local_model_loaded": False,
            "component_installed": False,
            "venv_created": False,
            "second_python_created": False,
        },
    }
    _write_json(args.output.resolve(strict=False), evidence)
    print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
