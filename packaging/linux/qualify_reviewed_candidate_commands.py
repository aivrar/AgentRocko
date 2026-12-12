#!/usr/bin/env python3
"""Qualify reviewed candidate command tools without UI, network, models, or GPU."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.harness_routing import (
    HarnessPhaseRoute,
    HarnessRoutingPolicy,
    default_harness_routing_policy,
)
from agent_rocko.mediated_candidate_commands import (
    MediatedCandidateCommandRunner,
    ReviewedCandidateCommand,
    ReviewedCandidateCommandCatalog,
    mediated_candidate_command_definition,
)
from agent_rocko.mediated_self_build import MediatedSelfBuildCandidatePreparer
from agent_rocko.mediated_tool_builtin import (
    default_mediated_tool_registry,
    mediated_tool_invocation_for_binding,
)
from agent_rocko.mediated_tool_contracts import (
    MediatedToolApproval,
    MediatedToolApprovalRequired,
    MediatedToolContext,
    MediatedToolExecutionError,
    MediatedToolIndeterminate,
)
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelRoute
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.operation_graph_contracts import OperationAcceptanceResult
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import (
    ResourceGovernedNativeProcessRunner,
)
from agent_rocko.self_build_qualification import SelfBuildQualificationSpec
from agent_rocko.self_build_workspace import (
    SelfBuildEffectPolicy,
    SelfBuildSbom,
    SelfBuildWorkspaceAssembler,
)


QUALIFICATION_ID = "agent-rocko-reviewed-candidate-commands"
CORE_SYSTEM_PROMPT = "Immutable Agent Rocko core"
SELF_BUILD_QUALIFICATION_PHASE = "operation.repository-self-build.worker"
SELF_BUILD_QUALIFICATION_SKILLS = (
    "repository.command-test",
    "repository.self-build",
    "repository.tool-inspect",
)


def _self_build_qualification_policy() -> HarnessRoutingPolicy:
    """Re-enable effect bindings only inside this explicit qualification harness."""

    production = default_harness_routing_policy()
    role = production.role_map["worker.repository-self-build"]
    skills = tuple(
        replace(
            production.skill_map[skill_id],
            allowed_roles=(role.role_id,),
            enabled=True,
        )
        for skill_id in SELF_BUILD_QUALIFICATION_SKILLS
    )
    return HarnessRoutingPolicy(
        "qualification.repository-self-build",
        "1.0.0",
        (role,),
        skills,
        (
            HarnessPhaseRoute(
                SELF_BUILD_QUALIFICATION_PHASE,
                role.role_id,
                SELF_BUILD_QUALIFICATION_SKILLS,
            ),
        ),
    )


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _vector(
    *,
    cpu: int = 1_000,
    ram: int = 128 * 1024 * 1024,
    processes: int = 4,
) -> ResourceVector:
    return ResourceVector(cpu, ram, processes, 0, 0, {})


def _atomic_write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    payload = _canonical_json(value) + b"\n"
    with temporary.open("wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _wsl_distro_name() -> str | None:
    name = os.environ.get("WSL_DISTRO_NAME")
    return name if name else None


def _command(
    command_id: str,
    script: str,
    timeout_seconds: float,
) -> ReviewedCandidateCommand:
    return ReviewedCandidateCommand(
        1,
        command_id,
        "1.0.0",
        f"Portable CPU-only qualification command {command_id}.",
        SelfBuildQualificationSpec(
            1,
            command_id,
            "portable-reviewed-preflight",
            "python",
            ("-c", script),
            None,
            timeout_seconds,
        ),
        _vector(cpu=100, ram=16 * 1024 * 1024, processes=1),
        4096,
    )


def _invocation(
    *,
    invocation_id: str,
    command_id: str,
    build: Any,
    binding: Any,
    workload: Any,
    created_at_ns: int,
):
    return mediated_tool_invocation_for_binding(
        invocation_id=invocation_id,
        operation_id="operation-portable-command",
        workload_id="workload-portable-command",
        workload_attempt=1,
        tool_id="repository.run_candidate_check",
        tool_version="1.0.0",
        arguments={
            "candidate_id": build.candidate_id,
            "expected_build_sha256": build.sha256(),
            "command_id": command_id,
        },
        binding=binding,
        lease_id=workload.lease_id,
        fencing_token=workload.fencing_token,
        created_at_ns=created_at_ns,
    )


def _approve_and_execute(
    executor: MediatedToolExecutor,
    invocation: Any,
    binding: Any,
    *,
    cancellation=None,
):
    try:
        executor.execute(invocation, binding, cancellation=cancellation)
    except MediatedToolApprovalRequired:
        pass
    else:
        raise RuntimeError("effectful candidate command did not require approval")
    now_ns = time.time_ns()
    executor.approve(
        invocation,
        binding,
        MediatedToolApproval(
            "approval-" + invocation.invocation_id,
            invocation.invocation_sha256,
            "portable-local-operator",
            now_ns,
            now_ns + 60 * 1_000_000_000,
        ),
    )
    return executor.execute(invocation, binding, cancellation=cancellation)


def _qualify(args: argparse.Namespace) -> dict[str, Any]:
    if args.expected_distro and _wsl_distro_name() != args.expected_distro:
        raise RuntimeError("qualification is running in the wrong WSL distro")
    if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
        raise RuntimeError("reviewed command qualification refuses a venv")
    if platform.system() != "Linux":
        raise RuntimeError("reviewed command qualification requires Linux")
    if sys.version_info[:3] != (3, 14, 7):
        raise RuntimeError("reviewed command qualification requires CPython 3.14.7")

    started_at_ns = time.time_ns()
    debug_log = OperationDebugLog(args.log_root)
    with tempfile.TemporaryDirectory(prefix="agent-rocko-command-qualification-") as raw:
        root = Path(raw)
        repository = root / "repository"
        (repository / "src").mkdir(parents=True)
        old_content = b'VALUE = "old"\n'
        new_content = b'VALUE = "candidate"\n'
        (repository / "src/app.py").write_bytes(old_content)
        policy = SelfBuildEffectPolicy(
            1,
            "policy-portable-reviewed-command",
            ("src",),
            (
                "artifact.write",
                "candidate.process",
                "candidate.read",
                "candidate.write",
            ),
            ("python",),
            False,
            100,
            1_000_000,
            100_000,
        )
        assembler = SelfBuildWorkspaceAssembler(
            repository,
            root / "self-build-state",
            policy=policy,
            operation_log=debug_log,
        )
        commands = (
            _command("check-cancel", "import time; time.sleep(10)", 15.0),
            _command("check-fail", "raise SystemExit(9)", 5.0),
            _command("check-pass", 'print("portable-command-pass")', 5.0),
            _command("check-timeout", "import time; time.sleep(2)", 0.1),
        )
        catalog = ReviewedCandidateCommandCatalog(commands)
        prepare_context = MediatedToolContext(
            repository.resolve(),
            "operation-portable-command",
            "workload-portable-command",
            "invocation-portable-command-prepare",
            "lease-portable-command-prepare",
            1,
            time.time_ns(),
        )
        prepared = MediatedSelfBuildCandidatePreparer(
            assembler,
            "capsule-portable-command-proposer",
            "build-portable-command-base",
            "a" * 64,
            SelfBuildSbom(1, "sbom-portable-command", "b" * 64, ()),
            tuple(item.command_id for item in commands),
        )(
            prepare_context,
            {
                "path": "src/app.py",
                "action": "replace",
                "expected_before_sha256": _sha(old_content),
                "expected_after_sha256": _sha(new_content),
                "after_content": new_content.decode(),
                "expected_base_tree_sha256": assembler.inspect_base().tree_sha256,
            },
        )
        build = assembler.load_candidate(prepared["candidate_id"])

        broker = GlobalResourceBroker(
            root / "broker.sqlite3",
            ResourceBudget(
                _vector(cpu=4_000, ram=512 * 1024 * 1024, processes=16),
                ResourceVector(0, 0, 0, 0, 0, {}),
                ResourceVector(0, 0, 0, 0, 0, {}),
            ),
            debug_log=debug_log,
        )
        request = GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            "request-portable-command",
            "operation-portable-command",
            "workload-portable-command",
            "tool",
            "capsule-portable-command",
            AdmissionClass("batch"),
            _vector(),
            time.time_ns(),
            120 * 1_000_000_000,
            100,
            True,
        )
        work_graph = GlobalWorkGraph(
            GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
            "graph-portable-command",
            1,
            (GlobalScheduledWork(request, (), 1, ("reviewed-command-receipt",)),),
        )
        event_store = HarnessEventStore(root / "events.sqlite3")
        graph = DurableOperationGraphAuthority(
            event_store,
            ImmutableHarnessArtifactStore(root / "artifacts"),
            session=SessionIdentity(
                1,
                "agent_rocko",
                "build-portable-command",
                "instance-portable-command",
                "session-portable-command",
            ),
            operation_id=request.operation_id,
            resource_broker=broker,
        )
        snapshot = graph.create(
            work_graph,
            owner_capsule_id="capsule-portable-rocko",
            created_at_ns=time.time_ns(),
            command_id="create-portable-command-operation",
        ).snapshot
        snapshot = graph.admit_ready(
            expected_operation_revision=snapshot.revision,
            now_ns=time.time_ns(),
            command_id="admit-portable-command-workload",
        ).snapshot
        snapshot = graph.transition_workload(
            request.workload_id,
            "running",
            expected_operation_revision=snapshot.revision,
            expected_workload_attempt=1,
            observed_at_ns=time.time_ns(),
            command_id="run-portable-command-workload",
        ).snapshot
        workload = snapshot.workloads[0]
        binding = _self_build_qualification_policy().bind(
            SELF_BUILD_QUALIFICATION_PHASE,
            ModelRoute(
                "worker.portable",
                "http://127.0.0.1:10190/v1",
                "portable-no-model",
            ),
            core_system_prompt=CORE_SYSTEM_PROMPT,
        )
        native_runner = ResourceGovernedNativeProcessRunner(
            broker,
            root / "native-logs",
        )
        command_runner = MediatedCandidateCommandRunner(
            assembler,
            native_runner,
            catalog,
            executable_paths={"python": Path(sys.executable).resolve(strict=True)},
            operation_log=debug_log,
        )
        registry = default_mediated_tool_registry(
            candidate_command_runner=command_runner,
        )
        executor = MediatedToolExecutor(
            registry,
            graph,
            broker,
            workspace_root=repository,
            debug_log=debug_log,
        )

        catalog_binding = registry.manifest(binding)
        visible_tool_ids = tuple(item["tool_id"] for item in catalog_binding["tools"])
        if "repository.run_candidate_check" not in visible_tool_ids:
            raise RuntimeError("reviewed command tool is missing from its exact role")
        inspect_binding = default_harness_routing_policy().bind(
            "operation.repository-tool.worker",
            ModelRoute(
                "worker.portable",
                "http://127.0.0.1:10190/v1",
                "portable-no-model",
            ),
            core_system_prompt=CORE_SYSTEM_PROMPT,
        )
        if any(
            item["tool_id"].startswith("repository.candidate_check")
            or item["tool_id"] == "repository.run_candidate_check"
            for item in registry.manifest(inspect_binding)["tools"]
        ):
            raise RuntimeError("reviewed command leaked outside its exact role/skill")

        outcomes: dict[str, Any] = {}
        pass_invocation = _invocation(
            invocation_id="invocation-portable-command-pass",
            command_id="check-pass",
            build=build,
            binding=binding,
            workload=workload,
            created_at_ns=time.time_ns(),
        )
        pass_outcome = _approve_and_execute(executor, pass_invocation, binding)
        pass_replay = executor.execute(pass_invocation, binding)
        if not pass_replay.receipt.replayed or pass_replay.result != pass_outcome.result:
            raise RuntimeError("reviewed command replay did not reuse exact evidence")
        outcomes["completed"] = dict(pass_outcome.result)

        for command_id, expected_status in (
            ("check-fail", "failed"),
            ("check-timeout", "timeout"),
        ):
            invocation = _invocation(
                invocation_id="invocation-portable-command-" + command_id,
                command_id=command_id,
                build=build,
                binding=binding,
                workload=workload,
                created_at_ns=time.time_ns(),
            )
            outcome = _approve_and_execute(executor, invocation, binding)
            if outcome.result["execution_status"] != expected_status:
                raise RuntimeError(f"{command_id} returned the wrong status")
            outcomes[expected_status] = dict(outcome.result)

        cancellation = threading.Event()
        cancel_invocation = _invocation(
            invocation_id="invocation-portable-command-cancel",
            command_id="check-cancel",
            build=build,
            binding=binding,
            workload=workload,
            created_at_ns=time.time_ns(),
        )
        try:
            executor.execute(cancel_invocation, binding, cancellation=cancellation)
        except MediatedToolApprovalRequired:
            pass
        else:
            raise RuntimeError("cancel fixture did not require exact approval")
        cancel_approval_time = time.time_ns()
        executor.approve(
            cancel_invocation,
            binding,
            MediatedToolApproval(
                "approval-" + cancel_invocation.invocation_id,
                cancel_invocation.invocation_sha256,
                "portable-local-operator",
                cancel_approval_time,
                cancel_approval_time + 60 * 1_000_000_000,
            ),
        )
        binding_observed = threading.Event()
        binding_watch_stop = threading.Event()

        def cancel_after_exact_process_binding() -> None:
            deadline = time.monotonic() + 5.0
            while not binding_watch_stop.is_set() and time.monotonic() < deadline:
                if any(
                    item.lease_id == workload.lease_id
                    and item.fencing_token == workload.fencing_token
                    and item.operation_id == request.operation_id
                    and item.workload_id == request.workload_id
                    for item in broker.process_bindings(active_only=True)
                ):
                    binding_observed.set()
                    cancellation.set()
                    return
                binding_watch_stop.wait(0.01)

        binding_watcher = threading.Thread(
            target=cancel_after_exact_process_binding,
            name="agent-rocko-command-cancel-observer",
        )
        binding_watcher.start()
        try:
            cancel_outcome = executor.execute(
                cancel_invocation,
                binding,
                cancellation=cancellation,
            )
        finally:
            binding_watch_stop.set()
            binding_watcher.join(timeout=2.0)
        if binding_watcher.is_alive():
            raise RuntimeError("cancel fixture process-binding observer did not stop")
        if not binding_observed.is_set():
            raise RuntimeError("cancel fixture never observed the exact process binding")
        if cancel_outcome.result["execution_status"] != "cancelled":
            raise RuntimeError("reviewed command did not observe cancellation")
        outcomes["cancelled"] = dict(cancel_outcome.result)

        bad_invocation = mediated_tool_invocation_for_binding(
            invocation_id="invocation-portable-command-bad-hash",
            operation_id=request.operation_id,
            workload_id=request.workload_id,
            workload_attempt=1,
            tool_id="repository.run_candidate_check",
            tool_version="1.0.0",
            arguments={
                "candidate_id": build.candidate_id,
                "expected_build_sha256": "0" * 64,
                "command_id": "check-pass",
            },
            binding=binding,
            lease_id=workload.lease_id,
            fencing_token=workload.fencing_token,
            created_at_ns=time.time_ns(),
        )
        try:
            _approve_and_execute(executor, bad_invocation, binding)
        except MediatedToolExecutionError as error:
            if error.receipt is None or error.receipt.status != "failed":
                raise RuntimeError("bad candidate hash lacked a failed receipt") from error
            rejection_receipt = error.receipt.as_dict()
        else:
            raise RuntimeError("bad candidate hash crossed the command boundary")

        crash_invocation = _invocation(
            invocation_id="invocation-portable-command-crash-after-native",
            command_id="check-pass",
            build=build,
            binding=binding,
            workload=workload,
            created_at_ns=time.time_ns(),
        )

        class _SimulatedCrash(BaseException):
            pass

        crash_registry = MediatedToolRegistry()
        crash_definition = mediated_candidate_command_definition(command_runner)

        def crash_after_native(context, arguments):
            command_runner.execute(context, arguments)
            raise _SimulatedCrash

        crash_registry.register(crash_definition, crash_after_native)
        crash_registry.seal()
        crash_executor = MediatedToolExecutor(
            crash_registry,
            graph,
            broker,
            workspace_root=repository,
            debug_log=debug_log,
        )
        try:
            crash_executor.execute(crash_invocation, binding)
        except MediatedToolApprovalRequired:
            pass
        else:
            raise RuntimeError("crash fixture did not request exact approval")
        approval_time = time.time_ns()
        crash_executor.approve(
            crash_invocation,
            binding,
            MediatedToolApproval(
                "approval-portable-command-crash",
                crash_invocation.invocation_sha256,
                "portable-local-operator",
                approval_time,
                approval_time + 60 * 1_000_000_000,
            ),
        )
        logs_before_crash = len(tuple(native_runner.log_root.glob("*.log")))
        try:
            crash_executor.execute(crash_invocation, binding)
        except _SimulatedCrash:
            pass
        else:
            raise RuntimeError("crash fixture did not interrupt after native execution")
        logs_after_crash = len(tuple(native_runner.log_root.glob("*.log")))
        restarted = MediatedToolExecutor(
            crash_registry,
            graph,
            broker,
            workspace_root=repository,
            debug_log=debug_log,
        )
        try:
            restarted.execute(crash_invocation, binding)
        except MediatedToolIndeterminate:
            pass
        else:
            raise RuntimeError("prepared crash fixture was incorrectly re-executed")
        if len(tuple(native_runner.log_root.glob("*.log"))) != logs_after_crash:
            raise RuntimeError("restart duplicated an indeterminate native command")
        if logs_after_crash != logs_before_crash + 1:
            raise RuntimeError("crash fixture did not produce exactly one native log")

        if assembler.inspect_base().files[0][2] != _sha(old_content):
            raise RuntimeError("reviewed commands changed the source repository")
        assembler.verify_build(build)
        if broker.process_bindings(active_only=True):
            raise RuntimeError("reviewed command left an active process binding")
        broker.release(
            lease_id=workload.lease_id,
            fencing_token=workload.fencing_token,
            owner_instance_id=workload.owner_capsule_id,
            operation_id=request.operation_id,
            now_ns=time.time_ns(),
            reason="reviewed_candidate_commands_completed",
        )

        snapshot = graph.snapshot()
        if snapshot is None:
            raise RuntimeError("operation snapshot disappeared")
        for state in ("verifying", "reviewing"):
            snapshot = graph.transition_workload(
                request.workload_id,
                state,
                expected_operation_revision=snapshot.revision,
                expected_workload_attempt=1,
                observed_at_ns=time.time_ns(),
                command_id=f"portable-command-{state}",
            ).snapshot
        evidence_sha256 = _sha(
            _canonical_json(
                {
                    key: {
                        "status": value["execution_status"],
                        "native_log_sha256": value["native_result"]["log_sha256"],
                    }
                    for key, value in sorted(outcomes.items())
                }
            )
        )
        snapshot = graph.record_acceptance(
            request.workload_id,
            OperationAcceptanceResult(
                1,
                "reviewed-command-receipt",
                "passed",
                evidence_sha256,
                time.time_ns(),
            ),
            expected_operation_revision=snapshot.revision,
            command_id="portable-command-acceptance",
        ).snapshot
        snapshot = graph.transition_workload(
            request.workload_id,
            "completed",
            expected_operation_revision=snapshot.revision,
            expected_workload_attempt=1,
            observed_at_ns=time.time_ns(),
            command_id="portable-command-completed",
        ).snapshot
        snapshot = graph.change_status(
            "completed",
            expected_operation_revision=snapshot.revision,
            observed_at_ns=time.time_ns(),
            command_id="portable-command-operation-completed",
        ).snapshot
        if snapshot.status != "completed":
            raise RuntimeError("reviewed command operation did not complete")
        if broker.active_leases() or broker.process_bindings(active_only=True):
            raise RuntimeError("reviewed command cleanup left active H2 ownership")
        integrity = broker.integrity_check()
        if integrity["sqlite"] != "ok":
            raise RuntimeError("global resource broker integrity check failed")

        native_logs = []
        for path in sorted(native_runner.log_root.glob("*.log")):
            payload = path.read_bytes()
            native_logs.append(
                {
                    "name": path.name,
                    "bytes": len(payload),
                    "sha256": _sha(payload),
                }
            )
        operation_events = event_store.read_stream(graph.stream_id)
        debug_path = Path(args.log_root) / "operations.jsonl"
        debug_payload = debug_path.read_bytes()
        completed_at_ns = time.time_ns()
        return {
            "qualification": QUALIFICATION_ID,
            "status": "passed",
            "started_at_ns": started_at_ns,
            "completed_at_ns": completed_at_ns,
            "duration_seconds": round((completed_at_ns - started_at_ns) / 1e9, 6),
            "platform": {
                "system": platform.system(),
                "release": platform.release(),
                "machine": platform.machine(),
                "wsl_distro_name": _wsl_distro_name(),
                "python": platform.python_version(),
                "python_executable": sys.executable,
                "python_prefix": sys.prefix,
                "python_base_prefix": sys.base_prefix,
                "venv": False,
            },
            "runtime_catalog_sha256": command_runner.runtime_catalog_sha256,
            "command_catalog_sha256": catalog.catalog_sha256,
            "candidate": {
                "candidate_id": build.candidate_id,
                "build_id": build.build_id,
                "build_sha256": build.sha256(),
                "tree_sha256": build.tree.tree_sha256,
                "source_unchanged": True,
                "candidate_unchanged": True,
            },
            "results": {
                key: {
                    "execution_status": value["execution_status"],
                    "check_passed": value["check_passed"],
                    "command_sha256": value["command_sha256"],
                    "native_command_sha256": value["native_result"]["command_sha256"],
                    "native_log_sha256": value["native_result"]["log_sha256"],
                    "tool_terminal_event_hash": (
                        pass_outcome.receipt.terminal_event_hash
                        if key == "completed"
                        else None
                    ),
                }
                for key, value in sorted(outcomes.items())
            },
            "approval_required": True,
            "wrong_build_hash_rejected": True,
            "wrong_build_hash_receipt": rejection_receipt,
            "replay_reused_terminal_receipt": True,
            "crash_after_native_became_indeterminate": True,
            "crash_restart_reexecuted": False,
            "generic_shell_available": False,
            "provider_selected_executable_or_argv": False,
            "authoritative_qualification_performed_by_tool": False,
            "review_performed_by_tool": False,
            "promotion_performed_by_tool": False,
            "operation_event_count": len(operation_events),
            "operation_event_head_hash": (
                operation_events[-1].event_hash if operation_events else None
            ),
            "broker_event_count": len(broker.events(limit=1000)),
            "broker_integrity": integrity,
            "native_logs": native_logs,
            "debug_log": {
                "path": str(debug_path),
                "bytes": len(debug_payload),
                "sha256": _sha(debug_payload),
                "line_count": len(debug_payload.splitlines()),
            },
            "cleanup": {
                "active_leases": len(broker.active_leases()),
                "active_process_bindings": len(broker.process_bindings(active_only=True)),
                "active_activity_bindings": len(broker.activity_bindings(active_only=True)),
                "temporary_state_removed_by_context": True,
            },
            "excluded": {
                "ui": True,
                "network": True,
                "local_model": True,
                "gpu": True,
                "second_python": True,
                "venv": True,
                "public_port": True,
                "second_scheduler": True,
            },
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--log-root", type=Path, required=True)
    parser.add_argument("--expected-distro")
    args = parser.parse_args()
    try:
        result = _qualify(args)
    except BaseException as error:
        failure = {
            "qualification": QUALIFICATION_ID,
            "status": "failed",
            "error_type": type(error).__name__,
            "error_message": str(error),
            "failed_at_ns": time.time_ns(),
        }
        _atomic_write(args.output, failure)
        raise
    _atomic_write(args.output, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
