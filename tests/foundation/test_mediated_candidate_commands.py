from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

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
    MediatedCandidateCommandError,
    MediatedCandidateCommandRunner,
    ReviewedCandidateCommand,
    ReviewedCandidateCommandCatalog,
)
from agent_rocko.mediated_self_build import MediatedSelfBuildCandidatePreparer
from agent_rocko.mediated_tool_contracts import (
    MediatedToolApproval,
    MediatedToolApprovalRequired,
    MediatedToolContext,
)
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.mediated_tool_builtin import (
    default_mediated_tool_registry,
    mediated_tool_invocation_for_binding,
)
from agent_rocko.model_provider import ModelRoute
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


ROOT = Path(__file__).resolve().parents[2]
CORE_SYSTEM_PROMPT = "Immutable Agent Rocko core"
SELF_BUILD_TEST_PHASE = "operation.repository-self-build.worker"
SELF_BUILD_TEST_SKILLS = (
    "repository.command-test",
    "repository.self-build",
    "repository.tool-inspect",
)


def _self_build_contract_test_policy() -> HarnessRoutingPolicy:
    """Build an explicit non-production policy for low-level effect contracts."""

    production = default_harness_routing_policy()
    role = production.role_map["worker.repository-self-build"]
    skills = tuple(
        replace(
            production.skill_map[skill_id],
            allowed_roles=(role.role_id,),
            enabled=True,
        )
        for skill_id in SELF_BUILD_TEST_SKILLS
    )
    return HarnessRoutingPolicy(
        "test.repository-self-build-contracts",
        "1.0.0",
        (role,),
        skills,
        (
            HarnessPhaseRoute(
                SELF_BUILD_TEST_PHASE,
                role.role_id,
                SELF_BUILD_TEST_SKILLS,
            ),
        ),
    )


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _vector(*, cpu: int = 500, ram: int = 64 * 1024 * 1024, processes: int = 2):
    return ResourceVector(cpu, ram, processes, 0, 0, {})


def _budget() -> ResourceBudget:
    return ResourceBudget(
        _vector(cpu=4_000, ram=512 * 1024 * 1024, processes=16),
        ResourceVector(0, 0, 0, 0, 0, {}),
        ResourceVector(0, 0, 0, 0, 0, {}),
    )


def _schema_validator() -> Draft202012Validator:
    resources: dict[str, Resource] = {}
    schemas: dict[str, dict] = {}
    for path in (ROOT / "contracts" / "product").glob("*.schema.json"):
        schema = json.loads(path.read_text(encoding="utf-8"))
        resource = Resource.from_contents(schema, default_specification=DRAFT202012)
        resources[path.name] = resource
        resources[schema["$id"]] = resource
        schemas[path.name] = schema
    return Draft202012Validator(
        schemas["reviewed-candidate-command.schema.json"],
        registry=Registry().with_resources(resources.items()),
    )


@dataclass(frozen=True)
class _CandidateFixture:
    repository: Path
    assembler: SelfBuildWorkspaceAssembler
    build: object
    commands: tuple[ReviewedCandidateCommand, ...]


def _candidate_fixture(
    tmp_path: Path,
    *,
    scripts: dict[str, tuple[str, float]] | None = None,
) -> _CandidateFixture:
    selected_scripts = scripts or {
        "check-pass": ('print("candidate-pass")', 5.0),
    }
    repository = tmp_path / "repository"
    (repository / "src").mkdir(parents=True)
    old_content = b'VALUE = "old"\n'
    new_content = b'VALUE = "candidate"\n'
    (repository / "src/app.py").write_bytes(old_content)
    policy = SelfBuildEffectPolicy(
        1,
        "policy-reviewed-command",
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
        tmp_path / "self-build-state",
        policy=policy,
    )
    command_ids = tuple(sorted(selected_scripts))
    preparer = MediatedSelfBuildCandidatePreparer(
        assembler,
        "capsule-reviewed-command-proposer",
        "build-reviewed-base",
        "a" * 64,
        SelfBuildSbom(1, "sbom-reviewed-command", "b" * 64, ()),
        command_ids,
    )
    context = MediatedToolContext(
        repository.resolve(),
        "operation-reviewed-command",
        "workload-reviewed-command",
        "invocation-prepare-command-candidate",
        "lease-prepare-command-candidate",
        1,
        time.time_ns(),
    )
    result = preparer(
        context,
        {
            "path": "src/app.py",
            "action": "replace",
            "expected_before_sha256": _sha(old_content),
            "expected_after_sha256": _sha(new_content),
            "after_content": new_content.decode(),
            "expected_base_tree_sha256": assembler.inspect_base().tree_sha256,
        },
    )
    commands = tuple(
        ReviewedCandidateCommand(
            1,
            command_id,
            "1.0.0",
            f"Reviewed fixture command {command_id}.",
            SelfBuildQualificationSpec(
                1,
                command_id,
                "reviewed-preflight",
                "python",
                ("-c", script),
                None,
                timeout,
            ),
            _vector(cpu=100, ram=16 * 1024 * 1024, processes=1),
            4096,
        )
        for command_id, (script, timeout) in sorted(selected_scripts.items())
    )
    return _CandidateFixture(
        repository,
        assembler,
        assembler.load_candidate(result["candidate_id"]),
        commands,
    )


def _admitted_context(
    tmp_path: Path,
    *,
    cancellation=None,
    lease_seconds: int = 30,
):
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget())
    now_ns = time.time_ns()
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "request-reviewed-command",
        "operation-reviewed-command",
        "workload-reviewed-command",
        "tool",
        "capsule-reviewed-command",
        AdmissionClass("batch"),
        _vector(),
        now_ns,
        lease_seconds * 1_000_000_000,
        100,
        True,
    )
    admitted = broker.admit(request, now_ns=now_ns)
    assert admitted.receipt is not None
    receipt = admitted.receipt
    context = MediatedToolContext(
        Path(tmp_path),
        request.operation_id,
        request.workload_id,
        "invocation-reviewed-command",
        receipt.lease_id,
        receipt.fencing_token,
        now_ns + 1,
        cancellation,
    )
    return broker, receipt, context


def _runner(
    fixture: _CandidateFixture,
    broker: GlobalResourceBroker,
    tmp_path: Path,
) -> MediatedCandidateCommandRunner:
    return MediatedCandidateCommandRunner(
        fixture.assembler,
        ResourceGovernedNativeProcessRunner(broker, tmp_path / "native-logs"),
        ReviewedCandidateCommandCatalog(fixture.commands),
        executable_paths={"python": Path(sys.executable).resolve(strict=True)},
    )


def _arguments(fixture: _CandidateFixture, command_id: str) -> dict[str, str]:
    return {
        "candidate_id": fixture.build.candidate_id,
        "expected_build_sha256": fixture.build.sha256(),
        "command_id": command_id,
    }


def test_reviewed_catalog_and_completed_command_are_exact_and_candidate_only(
    tmp_path: Path,
):
    fixture = _candidate_fixture(tmp_path)
    broker, receipt, context = _admitted_context(
        tmp_path,
        lease_seconds=20,
    )
    runner = _runner(fixture, broker, tmp_path)
    status = runner.catalog_status(context, {})
    result = runner.execute(context, _arguments(fixture, "check-pass"))

    assert status["generic_shell_available"] is False
    assert result["execution_status"] == "completed"
    assert result["check_passed"] is True
    assert result["candidate_unchanged"] is True
    assert result["source_repository_unchanged"] is True
    assert result["generic_shell_used"] is False
    assert result["authoritative_qualification_performed"] is False
    assert "candidate-pass" in result["output_preview_utf8"]
    assert fixture.repository.joinpath("src/app.py").read_bytes() == b'VALUE = "old"\n'
    assert broker.lease_view(receipt.lease_id).status == "active"
    assert broker.process_bindings(active_only=True) == ()
    validator = _schema_validator()
    validator.validate(runner.catalog.as_dict())
    validator.validate(result)


@pytest.mark.parametrize(
    ("command_id", "script", "timeout", "expected_status"),
    [
        ("check-fail", "raise SystemExit(7)", 5.0, "failed"),
        ("check-timeout", "import time; time.sleep(2)", 0.1, "timeout"),
    ],
)
def test_reviewed_command_returns_bounded_failed_and_timeout_evidence(
    tmp_path: Path,
    command_id: str,
    script: str,
    timeout: float,
    expected_status: str,
):
    fixture = _candidate_fixture(tmp_path, scripts={command_id: (script, timeout)})
    broker, receipt, context = _admitted_context(tmp_path, lease_seconds=20)
    runner = _runner(fixture, broker, tmp_path)
    result = runner.execute(context, _arguments(fixture, command_id))

    assert result["execution_status"] == expected_status
    assert result["check_passed"] is False
    assert result["candidate_unchanged"] is True
    assert broker.lease_view(receipt.lease_id).status == "active"
    assert broker.process_bindings(active_only=True) == ()


def test_reviewed_command_observes_cancellation_and_leaves_no_process(
    tmp_path: Path,
):
    fixture = _candidate_fixture(
        tmp_path,
        scripts={"check-cancel": ("import time; time.sleep(10)", 15.0)},
    )
    cancellation = threading.Event()
    broker, receipt, context = _admitted_context(
        tmp_path,
        cancellation=cancellation,
        lease_seconds=30,
    )
    runner = _runner(fixture, broker, tmp_path)
    timer = threading.Timer(0.2, cancellation.set)
    timer.start()
    try:
        result = runner.execute(context, _arguments(fixture, "check-cancel"))
    finally:
        timer.cancel()

    assert result["execution_status"] == "cancelled"
    assert result["check_passed"] is False
    assert broker.lease_view(receipt.lease_id).status == "active"
    assert broker.process_bindings(active_only=True) == ()


def test_reviewed_command_rejects_hash_resource_and_candidate_mutation(
    tmp_path: Path,
):
    fixture = _candidate_fixture(
        tmp_path,
        scripts={
            "check-mutate": (
                'import os; from pathlib import Path; os.chmod("src/app.py", 0o600); Path("src/app.py").write_text("changed")',
                5.0,
            )
        },
    )
    broker, _, context = _admitted_context(tmp_path, lease_seconds=20)
    runner = _runner(fixture, broker, tmp_path)
    bad_hash = _arguments(fixture, "check-mutate")
    bad_hash["expected_build_sha256"] = "0" * 64
    with pytest.raises(MediatedCandidateCommandError, match="build hash differs"):
        runner.execute(context, bad_hash)
    with pytest.raises(MediatedCandidateCommandError, match="mutated"):
        runner.execute(context, _arguments(fixture, "check-mutate"))
    assert fixture.repository.joinpath("src/app.py").read_bytes() == b'VALUE = "old"\n'
    assert broker.process_bindings(active_only=True) == ()


def test_candidate_command_requires_role_skill_approval_and_replays_once(
    tmp_path: Path,
):
    fixture = _candidate_fixture(tmp_path)
    now_ns = time.time_ns()
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget())
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "request-mediated-candidate-command",
        "operation-reviewed-command",
        "workload-reviewed-command",
        "tool",
        "capsule-reviewed-command",
        AdmissionClass("batch"),
        _vector(),
        now_ns,
        30 * 1_000_000_000,
        100,
        True,
    )
    work_graph = GlobalWorkGraph(
        GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        "graph-reviewed-command",
        1,
        (GlobalScheduledWork(request, (), 1, ("reviewed-command-receipt",)),),
    )
    graph = DurableOperationGraphAuthority(
        HarnessEventStore(tmp_path / "events.sqlite3"),
        ImmutableHarnessArtifactStore(tmp_path / "artifacts"),
        session=SessionIdentity(
            1,
            "agent_rocko",
            "build-reviewed-command",
            "instance-reviewed-command",
            "session-reviewed-command",
        ),
        operation_id=request.operation_id,
        resource_broker=broker,
    )
    snapshot = graph.create(
        work_graph,
        owner_capsule_id="capsule-rocko",
        created_at_ns=now_ns,
        command_id="create-reviewed-command-operation",
    ).snapshot
    snapshot = graph.admit_ready(
        expected_operation_revision=snapshot.revision,
        now_ns=now_ns + 1,
        command_id="admit-reviewed-command-operation",
    ).snapshot
    snapshot = graph.transition_workload(
        request.workload_id,
        "running",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=now_ns + 2,
        command_id="run-reviewed-command-operation",
    ).snapshot
    workload = snapshot.workloads[0]
    binding = _self_build_contract_test_policy().bind(
        SELF_BUILD_TEST_PHASE,
        ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "test-model"),
        core_system_prompt=CORE_SYSTEM_PROMPT,
    )
    command_runner = _runner(fixture, broker, tmp_path)
    registry = default_mediated_tool_registry(
        candidate_command_runner=command_runner,
    )
    executor = MediatedToolExecutor(
        registry,
        graph,
        broker,
        workspace_root=fixture.repository,
    )
    invocation = mediated_tool_invocation_for_binding(
        invocation_id="invocation-mediated-candidate-command",
        operation_id=request.operation_id,
        workload_id=request.workload_id,
        workload_attempt=1,
        tool_id="repository.run_candidate_check",
        tool_version="1.0.0",
        arguments=_arguments(fixture, "check-pass"),
        binding=binding,
        lease_id=workload.lease_id,
        fencing_token=workload.fencing_token,
        created_at_ns=now_ns + 3,
    )

    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(invocation, binding)
    granted_at_ns = time.time_ns()
    executor.approve(
        invocation,
        binding,
        MediatedToolApproval(
            "approval-mediated-candidate-command",
            invocation.invocation_sha256,
            "operator-local",
            granted_at_ns,
            granted_at_ns + 20 * 1_000_000_000,
        ),
    )
    outcome = executor.execute(invocation, binding)
    replay = executor.execute(invocation, binding)

    assert outcome.result["check_passed"] is True
    assert replay.result == outcome.result
    assert replay.receipt.replayed is True
    logs = tuple(command_runner.native_runner.log_root.glob("*.log"))
    assert len(logs) == 1
    assert logs[0].read_bytes()
    assert broker.process_bindings(active_only=True) == ()
    tool_ids = [item["tool_id"] for item in registry.manifest(binding)["tools"]]
    assert "repository.candidate_check_catalog" in tool_ids
    assert "repository.run_candidate_check" in tool_ids
    inspect_only = default_harness_routing_policy().bind(
        "operation.repository-tool.worker",
        ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "test-model"),
        core_system_prompt=CORE_SYSTEM_PROMPT,
    )
    inspect_tool_ids = {
        item["tool_id"] for item in registry.manifest(inspect_only)["tools"]
    }
    assert "repository.candidate_check_catalog" not in inspect_tool_ids
    assert "repository.run_candidate_check" not in inspect_tool_ids
