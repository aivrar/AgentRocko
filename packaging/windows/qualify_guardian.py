"""No-UI qualification for the compiled Windows guardian and replacement path."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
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


def guardian_target_dir(environ=os.environ) -> Path:
    """Where this run's cargo commands build: CARGO_TARGET_DIR when set (relative to the repository, where cargo
    runs), else the crate's own target folder. Every cargo command below gets it as --target-dir, so no other
    setting can send the build elsewhere and leave an older exe to be qualified."""
    configured = environ.get("CARGO_TARGET_DIR")
    if configured is not None and not configured.strip():
        raise RuntimeError("CARGO_TARGET_DIR must not be empty")
    return (ROOT / configured).resolve() if configured else ROOT / "native/windows_guardian/target"


TARGET_DIR = guardian_target_dir()
GUARDIAN = TARGET_DIR / "release/agent-rocko-guardian.exe"


def clear_guardian_output(guardian: Path = GUARDIAN, environ=os.environ) -> None:
    """Before building: a selected target triple puts the exe under <target-dir>/<triple>/release, so refuse it, and
    remove any exe already at the expected path. Whatever is there after the build, this run's cargo put there (a
    build.target in a cargo config leaves the path empty, and qualification stops)."""
    if environ.get("CARGO_BUILD_TARGET"):
        raise RuntimeError("Unset CARGO_BUILD_TARGET: the guardian is qualified from the host target's release folder")
    guardian.unlink(missing_ok=True)
    if guardian.exists():
        raise RuntimeError(f"Cannot remove the earlier guardian at {guardian}")
FIXTURE_SOURCE = ROOT / "packaging/windows/guardian_fixture.rs"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _run(argv: list[str], *, cwd: Path, expected: int = 0) -> dict[str, Any]:
    started = time.monotonic()
    result = subprocess.run(
        argv,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    receipt = {
        "argv": argv,
        "exit_code": result.returncode,
        "stdout": result.stdout[-4096:],
        "stderr": result.stderr[-4096:],
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }
    if result.returncode != expected:
        raise RuntimeError(f"guardian command failed: {receipt}")
    return receipt


def _write_envelope(root: Path, runtime: Path, *, build_id: str, mode: str) -> None:
    root.mkdir(parents=True)
    shutil.copy2(runtime, root / "AgentRockoRuntime.exe")
    for relative_path in INSTALLED_PRODUCT_ENVELOPE_PATHS:
        if relative_path == "AgentRockoRuntime.exe":
            continue
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if relative_path == "app.json":
            target.write_text(
                json.dumps({"fixture_mode": mode}, separators=(",", ":")),
                encoding="utf-8",
            )
        else:
            target.write_bytes(f"{build_id}:{relative_path}\n".encode())


def _replacement(
    install: Path,
    candidate: Path,
    *,
    transaction_id: str,
    expected_build_id: str,
    candidate_build_id: str,
    port: int,
):
    manifest = inspect_installed_product_manifest(
        candidate, build_id=candidate_build_id
    )
    now = max(time.time_ns(), 1)
    handoff = InstalledProductRecoveryHandoff(
        1,
        f"handoff-{transaction_id}",
        f"operation-{transaction_id}",
        f"checkpoint-{transaction_id}",
        "Qualify native guardian whole-product replacement.",
        candidate_build_id,
        expected_build_id,
        f"nonce-{transaction_id}",
        now,
    )
    request = InstalledProductReplacementRequest(
        1,
        transaction_id,
        "agent-rocko.windows-guardian/1",
        expected_build_id,
        str(candidate.resolve()),
        manifest,
        handoff,
        "127.0.0.1",
        port,
        5000,
        2,
        now + 1,
    )
    approval = InstalledProductReplacementApproval(
        f"approval-{transaction_id}",
        request.sha256(),
        "independent-qualification",
        now + 2,
        now + 60_000_000_000,
    )
    authority = InstalledProductReplacementAuthority(
        install, guardian_id="agent-rocko.windows-guardian/1"
    )
    prepared = authority.prepare(request, approval, observed_at_ns=now + 3)
    return authority, prepared


def _status(guardian: Path, install: Path) -> dict[str, Any]:
    result = _run([str(guardian), "--guardian-status"], cwd=install)
    return json.loads(result["stdout"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if os.name != "nt":
        raise RuntimeError("Windows guardian qualification requires Windows")
    state_root = args.state_root.resolve()
    if state_root.exists():
        raise RuntimeError("qualification state root must be fresh")
    state_root.mkdir(parents=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    clear_guardian_output()

    cargo_test = _run(
        [
            "cargo.exe",
            "test",
            "--manifest-path",
            str(ROOT / "native/windows_guardian/Cargo.toml"),
            "--target-dir",
            str(TARGET_DIR),
        ],
        cwd=ROOT,
    )
    cargo_clippy = _run(
        [
            "cargo.exe",
            "clippy",
            "--manifest-path",
            str(ROOT / "native/windows_guardian/Cargo.toml"),
            "--target-dir",
            str(TARGET_DIR),
            "--all-targets",
            "--",
            "-D",
            "warnings",
        ],
        cwd=ROOT,
    )
    cargo_release = _run(
        [
            "cargo.exe",
            "build",
            "--release",
            "--locked",
            "--manifest-path",
            str(ROOT / "native/windows_guardian/Cargo.toml"),
            "--target-dir",
            str(TARGET_DIR),
        ],
        cwd=ROOT,
    )
    if not GUARDIAN.is_file():
        raise RuntimeError(f"This run's release build did not produce {GUARDIAN}; check for a build.target in a "
                           "cargo config")
    fixture = state_root / "guardian-fixture.exe"
    fixture_build = _run(
        [
            "rustc.exe",
            str(FIXTURE_SOURCE),
            "--edition=2024",
            "-C",
            "opt-level=2",
            "-o",
            str(fixture),
        ],
        cwd=ROOT,
    )

    install = state_root / "installed"
    _write_envelope(install, fixture, build_id="build-v1", mode="healthy")
    shutil.copy2(GUARDIAN, install / "AgentRocko.exe")
    port = _port()
    bootstrap = _run(
        [
            str(install / "AgentRocko.exe"),
            "--guardian-bootstrap",
            "build-v1",
            "--health-port",
            str(port),
            "--health-timeout-ms",
            "5000",
            "--max-restart-attempts",
            "2",
        ],
        cwd=install,
    )
    if load_native_active_build_id(install / "guardian-state/active.guard") != "build-v1":
        raise RuntimeError("guardian bootstrap did not bind build-v1")

    candidate_v2 = state_root / "candidate-v2"
    _write_envelope(candidate_v2, fixture, build_id="build-v2", mode="healthy")
    authority_v2, prepared_v2 = _replacement(
        install,
        candidate_v2,
        transaction_id="transaction-v2",
        expected_build_id="build-v1",
        candidate_build_id="build-v2",
        port=port,
    )
    authority_v2.arm(prepared_v2)
    apply_v2 = _run(
        [str(install / "AgentRocko.exe"), "--guardian-apply", prepared_v2.plan_path],
        cwd=install,
    )
    run_v2 = _run([str(install / "AgentRocko.exe")], cwd=install)
    status_v2 = _status(install / "AgentRocko.exe", install)
    if status_v2["active_build_id"] != "build-v2" or status_v2["safe_mode"]:
        raise RuntimeError("healthy v2 activation did not complete")
    journal_v2 = (install / "guardian-state/transactions/transaction-v2.guard").read_text()
    if "phase\tcompleted\n" not in journal_v2:
        raise RuntimeError("healthy v2 activation did not reach completed")
    if not (install / "guardian-state/handoffs/transaction-v2.ack").is_file():
        raise RuntimeError("healthy v2 handoff was not acknowledged")

    candidate_v3 = state_root / "candidate-v3"
    _write_envelope(candidate_v3, fixture, build_id="build-v3", mode="fail")
    authority_v3, prepared_v3 = _replacement(
        install,
        candidate_v3,
        transaction_id="transaction-v3",
        expected_build_id="build-v2",
        candidate_build_id="build-v3",
        port=port,
    )
    authority_v3.arm(prepared_v3)
    apply_v3 = _run(
        [str(install / "AgentRocko.exe"), "--guardian-apply", prepared_v3.plan_path],
        cwd=install,
    )
    run_v3 = _run([str(install / "AgentRocko.exe")], cwd=install)
    status_after_rollback = _status(install / "AgentRocko.exe", install)
    if status_after_rollback["active_build_id"] != "build-v2":
        raise RuntimeError("failed v3 did not roll back to v2")
    journal_v3 = (
        install / "guardian-state/transactions/transaction-v3.guard"
    ).read_text()
    if "phase\trolled_back\n" not in journal_v3:
        raise RuntimeError("failed v3 journal did not record rollback")

    candidate_tamper = state_root / "candidate-tamper"
    _write_envelope(candidate_tamper, fixture, build_id="build-v4", mode="healthy")
    _, prepared_tamper = _replacement(
        install,
        candidate_tamper,
        transaction_id="transaction-tamper",
        expected_build_id="build-v2",
        candidate_build_id="build-v4",
        port=port,
    )
    (candidate_tamper / "app.json").write_text(
        '{"fixture_mode":"fail","tampered":true}', encoding="utf-8"
    )
    tamper = _run(
        [
            str(install / "AgentRocko.exe"),
            "--guardian-apply",
            prepared_tamper.plan_path,
        ],
        cwd=install,
        expected=1,
    )
    if load_native_active_build_id(install / "guardian-state/active.guard") != "build-v2":
        raise RuntimeError("tampered candidate changed the active build")

    safe_install = state_root / "safe-mode-installed"
    _write_envelope(safe_install, fixture, build_id="build-bad", mode="fail")
    shutil.copy2(GUARDIAN, safe_install / "AgentRocko.exe")
    safe_bootstrap = _run(
        [
            str(safe_install / "AgentRocko.exe"),
            "--guardian-bootstrap",
            "build-bad",
            "--health-port",
            str(_port()),
            "--health-timeout-ms",
            "1000",
            "--max-restart-attempts",
            "2",
        ],
        cwd=safe_install,
    )
    safe_run = _run(
        [str(safe_install / "AgentRocko.exe")], cwd=safe_install, expected=78
    )
    safe_status = _status(safe_install / "AgentRocko.exe", safe_install)
    if not safe_status["safe_mode"] or safe_status["crash_count"] != 2:
        raise RuntimeError("repeated failures did not enter bounded safe mode")
    # P6: the user's next launch gets one fresh try; the bad build fails it, so safe mode stays,
    # with its first entry time kept and the count going on (2 + 1).
    def _entered(install: Path) -> str:
        return next(line for line in (install / "guardian-state/safe-mode.guard").read_text().splitlines()
                    if line.startswith("entered_at_ns\t"))
    entered_before = _entered(safe_install)
    fresh_failed = _run(
        [str(safe_install / "AgentRocko.exe")], cwd=safe_install, expected=78
    )
    fresh_failed_status = _status(safe_install / "AgentRocko.exe", safe_install)
    safe_events = [json.loads(line) for line in
                   (safe_install / "guardian-state/operations.jsonl").read_text().splitlines()]
    if (not fresh_failed_status["safe_mode"] or fresh_failed_status["crash_count"] != 3
            or _entered(safe_install) != entered_before
            or sum(e["event_type"] == "guardian.safe-mode.retry" for e in safe_events) != 1
            or sum(e["event_type"] == "guardian.runtime.started" for e in safe_events) != 3):
        raise RuntimeError("a failed fresh try out of safe mode was not exactly one start")
    # GC P5: a start at sign-in (--auto) never takes the fresh try: one row, the safe-mode code, no start, and the
    # loop does not start it again.
    auto_safe = _run([str(safe_install / "AgentRocko.exe"), "--auto"], cwd=safe_install, expected=78)
    auto_safe_events = [json.loads(line) for line in
                        (safe_install / "guardian-state/operations.jsonl").read_text().splitlines()][len(safe_events):]
    auto_safe_status = _status(safe_install / "AgentRocko.exe", safe_install)
    if ([(e["event_type"], e["outcome"]) for e in auto_safe_events]
            != [("guardian.auto", "started"), ("guardian.safe-mode.auto-stopped", "stopped"),
                ("guardian.auto", "stopped")]
            or auto_safe_events[-1]["details"].get("exit_code") != "78"
            or not auto_safe_status["safe_mode"] or auto_safe_status["crash_count"] != 3
            or _entered(safe_install) != entered_before):
        raise RuntimeError(f"an --auto start in safe mode did not stay stopped: {[(e['event_type'], e['outcome']) for e in auto_safe_events]}")
    clear_safe = _run(
        [
            str(safe_install / "AgentRocko.exe"),
            "--guardian-clear-safe-mode",
            "build-bad",
        ],
        cwd=safe_install,
    )
    if _status(safe_install / "AgentRocko.exe", safe_install)["safe_mode"]:
        raise RuntimeError("exact-build safe-mode clear did not complete")

    # P6: a build that heals is cleared by the user's fresh try.
    heal_install = state_root / "heal-installed"
    _write_envelope(heal_install, fixture, build_id="build-heal", mode="heal")
    shutil.copy2(GUARDIAN, heal_install / "AgentRocko.exe")
    _run([str(heal_install / "AgentRocko.exe"), "--guardian-bootstrap", "build-heal", "--health-port",
          str(_port()), "--health-timeout-ms", "5000", "--max-restart-attempts", "2"], cwd=heal_install)
    heal_safe = _run([str(heal_install / "AgentRocko.exe")], cwd=heal_install, expected=78)
    heal_try = _run([str(heal_install / "AgentRocko.exe")], cwd=heal_install)
    heal_status = _status(heal_install / "AgentRocko.exe", heal_install)
    heal_events = [json.loads(line) for line in
                   (heal_install / "guardian-state/operations.jsonl").read_text().splitlines()]
    if (heal_status["safe_mode"] or (heal_install / "guardian-state/safe-mode.guard").exists()
            or not any(e["event_type"] == "guardian.safe-mode.cleared" and e["outcome"] == "fresh-try-ready"
                       for e in heal_events)):
        raise RuntimeError("a fresh try that came up did not clear safe mode")

    # P2: a restart the runtime asks for is done in place, once, and the next launch serves.
    restart_install = state_root / "restart-installed"
    _write_envelope(restart_install, fixture, build_id="build-restart", mode="restart")
    shutil.copy2(GUARDIAN, restart_install / "AgentRocko.exe")
    _run([str(restart_install / "AgentRocko.exe"), "--guardian-bootstrap", "build-restart", "--health-port",
          str(_port()), "--health-timeout-ms", "5000", "--max-restart-attempts", "2"], cwd=restart_install)
    restart_run = _run([str(restart_install / "AgentRocko.exe")], cwd=restart_install)
    restart_events = [json.loads(line) for line in
                      (restart_install / "guardian-state/operations.jsonl").read_text().splitlines()]
    # The row names the launch that asked (the first); the launch file then holds the next one.
    first_launch = [e["details"].get("launch", "") for e in restart_events
                    if e["event_type"] == "guardian.runtime.restart-requested"]
    next_launch = (restart_install / "guardian-state/runtime-launch.guard").read_text().strip()
    if (sum(e["event_type"] == "guardian.runtime.restart-requested" and e["outcome"] == "restart"
            for e in restart_events) != 1
            or len(first_launch) != 1 or not first_launch[0].startswith("launch-")
            or first_launch[0] == next_launch
            or sum(e["event_type"] == "guardian.runtime.ready" for e in restart_events) != 2
            or not any(e["event_type"] == "guardian.runtime.stopped"
                       and e["details"].get("reason") == "restart-requested" for e in restart_events)
            or any("safe-mode" in e["event_type"] or "rollback" in e["event_type"] for e in restart_events)
            or (restart_install / "guardian-state/application-source/restart.request").exists()):
        raise RuntimeError("a requested restart was not done once, in place")

    setup_install = state_root / "setup-failed-installed"
    _write_envelope(setup_install, fixture, build_id="build-setup-failed", mode="setup-failed")
    shutil.copy2(GUARDIAN, setup_install / "AgentRocko.exe")
    _run([str(setup_install / "AgentRocko.exe"), "--guardian-bootstrap", "build-setup-failed",
          "--health-port", str(_port()), "--health-timeout-ms", "5000"], cwd=setup_install)
    setup_failure = _run([str(setup_install / "AgentRocko.exe")], cwd=setup_install, expected=1)
    setup_events = [json.loads(line) for line in (setup_install / "guardian-state/operations.jsonl").read_text().splitlines()]
    assert setup_failure['elapsed_seconds'] < 5
    assert sum(e['event_type'] == 'guardian.runtime.started' for e in setup_events) == 1
    assert any(e['event_type'] == 'guardian.runtime.setup-failed' and e['outcome'] == 'final' for e in setup_events)
    assert not any('rollback' in e['event_type'] for e in setup_events)
    # P6: a damaged safe-mode record still gets the fresh try; a fresh try ended by an error is a
    # failed fresh try with one row, the record stays as it was and the error keeps its exit code.
    damaged = b"not a safe-mode record\n"
    (setup_install / "guardian-state/safe-mode.guard").write_bytes(damaged)
    damaged_try = _run([str(setup_install / "AgentRocko.exe")], cwd=setup_install, expected=1)
    damaged_events = [json.loads(line) for line in
                      (setup_install / "guardian-state/operations.jsonl").read_text().splitlines()]
    if (not any(e["event_type"] == "guardian.safe-mode.retry" and e["outcome"] == "fresh-try"
                and e["details"].get("reason") == "guard-unreadable" for e in damaged_events)
            or sum(e["event_type"] == "guardian.safe-mode.retry" and e["outcome"] == "fresh-try-failed"
                   and e["details"].get("signal") == "start-error" for e in damaged_events) != 1
            or sum(e["event_type"] == "guardian.runtime.started" for e in damaged_events) != 2
            or (setup_install / "guardian-state/safe-mode.guard").read_bytes() != damaged):
        raise RuntimeError("a damaged safe-mode record or an error-ended fresh try was not handled")

    # GC P5: --auto brings back a guardian that ended in an error, once, and the next launch serves; exit 0 then
    # ends the loop (the person's Shut down is never restarted).
    auto_install = state_root / "auto-installed"
    _write_envelope(auto_install, fixture, build_id="build-auto", mode="setup-once")
    shutil.copy2(GUARDIAN, auto_install / "AgentRocko.exe")
    _run([str(auto_install / "AgentRocko.exe"), "--guardian-bootstrap", "build-auto", "--health-port",
          str(_port()), "--health-timeout-ms", "5000"], cwd=auto_install)
    auto_run = _run([str(auto_install / "AgentRocko.exe"), "--auto"], cwd=auto_install)
    auto_events = [json.loads(line) for line in
                   (auto_install / "guardian-state/operations.jsonl").read_text().splitlines()]
    auto_rows = [(e["event_type"], e["outcome"], e["details"].get("exit_code")) for e in auto_events
                 if e["event_type"] == "guardian.auto"]
    if (auto_rows != [("guardian.auto", "started", None), ("guardian.auto", "restarted", "1"),
                      ("guardian.auto", "stopped", "0")]
            or sum(e["event_type"] == "guardian.runtime.started" for e in auto_events) != 2
            or sum(e["event_type"] == "guardian.runtime.ready" for e in auto_events) != 1
            or sum(e["event_type"] == "guardian.runtime.setup-failed" for e in auto_events) != 1
            or any("safe-mode" in e["event_type"] or "rollback" in e["event_type"] for e in auto_events)):
        raise RuntimeError(f"--auto did not bring back an error-ended guardian once: {[(e['event_type'], e['outcome']) for e in auto_events]}")

    events = [
        json.loads(line)
        for line in (install / "guardian-state/operations.jsonl").read_text().splitlines()
    ]
    required_events = {
        "guardian.bootstrap.completed",
        "guardian.replacement.phase",
        "guardian.runtime.started",
        "guardian.runtime.ready",
        "guardian.runtime.startup-timing",
        "guardian.runtime.exited",
    }
    if not required_events <= {item["event_type"] for item in events}:
        raise RuntimeError("guardian tell-all log omitted a required event family")
    timing_fields = {
        "initial_setup_ms", "preflight_ms", "wsl_generation_ms",
        "envelope_verify_ms", "spawn_ms", "runtime_ready_ms", "total_ms",
    }
    storage_subphases = {"wsl_identity_ms", "model_storage_ms", "source_check_ms"}
    timings = [item["details"] for item in events
               if item["event_type"] == "guardian.runtime.startup-timing"]
    if not timings or any(
        set(details) != timing_fields | storage_subphases | {"build_id"}
        or any(not details[field].isdecimal() for field in timing_fields | storage_subphases)
        or int(details["total_ms"]) < sum(int(details[field]) for field in
            timing_fields - {"total_ms", "initial_setup_ms"})
        or int(details["wsl_generation_ms"]) < sum(int(details[field]) for field in storage_subphases)
        for details in timings
    ):
        raise RuntimeError("guardian startup phase timing is incomplete")

    evidence = {
        "schema_version": "1.0.0",
        "status": "passed",
        "qualification": "compiled native Windows guardian, installed whole-product replacement, handoff, rollback, tamper rejection, restart limit, safe mode with the user's fresh try, a requested in-place restart, and the --auto start (GC)",
        "toolchain": {
            "rustc": subprocess.run(
                ["rustc.exe", "-V"], capture_output=True, text=True, check=True
            ).stdout.strip(),
            "cargo_test": cargo_test,
            "cargo_clippy": cargo_clippy,
            "cargo_release": cargo_release,
            "fixture_build": fixture_build,
        },
        "guardian": {
            "path": str(GUARDIAN),
            "bytes": GUARDIAN.stat().st_size,
            "sha256": _sha256(GUARDIAN),
            "guardian_id": "agent-rocko.windows-guardian/1",
            "external_dependencies": [],
        },
        "successful_replacement": {
            "bootstrap": bootstrap,
            "apply": apply_v2,
            "run": run_v2,
            "status": status_v2,
            "request_sha256": prepared_v2.request_sha256,
            "plan_sha256": prepared_v2.plan_sha256,
            "handoff_acknowledged": True,
            "journal_phase": "completed",
        },
        "automatic_rollback": {
            "apply": apply_v3,
            "run": run_v3,
            "status": status_after_rollback,
            "failed_build_id": "build-v3",
            "restored_build_id": "build-v2",
            "journal_phase": "rolled_back",
        },
        "tamper_rejection": {
            "command": tamper,
            "active_build_unchanged": True,
        },
        "safe_mode": {
            "bootstrap": safe_bootstrap,
            "run": safe_run,
            "status_before_clear": safe_status,
            "fresh_try_failed": {"run": fresh_failed, "status": fresh_failed_status},
            "clear": clear_safe,
            "restart_limit": 2,
            "fresh_try_healed": {"safe_mode_run": heal_safe, "fresh_try_run": heal_try, "status": heal_status},
        },
        "requested_restart": {"run": restart_run, "restarts": 1, "ready_count": 2},
        "setup_failure": {"command": setup_failure, "final_without_retry_or_rollback": True},
        "damaged_safe_mode_record": {"run": damaged_try, "fresh_try": True, "record_kept": True},
        "auto_start": {"safe_mode_run": auto_safe, "safe_mode_stays": True, "error_ended_run": auto_run,
                       "restarts": 1, "then_served": True},
        "durability": {
            "operation_event_count": len(events),
            "required_event_families": sorted(required_events),
            "state_root": str(state_root),
        },
        "side_effect_boundaries": {
            "ui_started": False,
            "gpu_used": False,
            "local_model_loaded": False,
            "external_network_used": False,
            "loopback_fixture_used": True,
            "wsl_distro_started": False,
            "second_python_created": False,
            "venv_created": False,
        },
    }
    args.output.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
