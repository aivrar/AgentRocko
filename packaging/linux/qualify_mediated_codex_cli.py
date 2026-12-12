# ruff: noqa: E402
"""Run a CPU-only Codex CLI qualification through AR's mediated H1/H2/H3 path."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path


REPOSITORY_IMPORT_ROOT = Path(__file__).resolve().parents[2]
if str(REPOSITORY_IMPORT_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_IMPORT_ROOT))

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.candidate_qualification_authority import (
    create_candidate_qualification,
    record_candidate_evaluation,
    record_candidate_review,
)
from agent_rocko.contract_spine.candidate_delta import candidate_content_hash
from agent_rocko.distro_containment import DistroProcessContainment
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
    compose_routed_model_prompt,
    default_harness_routing_policy,
)
from agent_rocko.guardian_runtime import (
    ContainedGuardianRuntimeController,
    ContainedRuntimeHealthProbe,
)
from agent_rocko.mediated_model_tools import (
    MediatedModelToolApprovalPending,
    MediatedModelToolWorkload,
)
from agent_rocko.mediated_harness_composition import (
    compose_mediated_harness_operation,
)
from agent_rocko.mediated_tool_execution import (
    MediatedToolApproval,
)
from agent_rocko.mediated_self_build import MediatedSelfBuildCandidatePreparer
from agent_rocko.mediated_self_build_qualification import (
    IndependentMediatedSelfBuildPlanCompiler,
)
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.native_cli_provider import CodexCliModelAdapter
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.operation_graph_contracts import OperationAcceptanceResult
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import ResourceGovernedModelExecutor
from agent_rocko.resource_governed_native_process import (
    ResourceGovernedNativeProcessRunner,
)
from agent_rocko.self_build_guardian import (
    FileHashHealthProbe,
    ManagedReleaseDriver,
    SelfBuildPromotionGuardian,
    SelfBuildPromotionRequest,
)
from agent_rocko.self_build_qualification import (
    SelfBuildQualificationExecutor,
    SelfBuildQualificationSpec,
)
from agent_rocko.self_build_workspace import (
    SelfBuildEffectPolicy,
    SelfBuildSbom,
    SelfBuildWorkspaceAssembler,
)


CORE_SYSTEM_PROMPT = (
    "You are Agent Rocko inside an exact CPU-only mediated-tool qualification. "
    "Use only host-disclosed tools and receipts."
)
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


SCENARIOS = {
    "file_hash": {
        "expected_tools": ("repository.file_hash",),
        "instruction": (
            "Request repository_file_hash exactly once with path README.md. "
            "Do not use native CLI file access. After the host returns its receipt, "
            "answer briefly with the observed path, size_bytes, and sha256. Follow "
            "the assistant_or_tool_calls_v1 response contract exactly."
        ),
    },
    "repository_read": {
        "expected_tools": ("repository.search", "repository.read_range"),
        "instruction": (
            "First request repository_search exactly once with path "
            "src/agent_rocko, query 'def default_mediated_tool_registry', "
            "case_sensitive true, and max_results 5. Only after the host returns "
            "that receipt, request repository_read_range exactly once with path "
            "src/agent_rocko/mediated_tool_builtin.py, start_line 1, and line_count "
            "8. Do not request repository_file_hash or use native CLI file access. "
            "After both receipts, answer briefly with the search path/line and the "
            "read path/line range. Follow the assistant_or_tool_calls_v1 response "
            "contract exactly."
        ),
    },
    "self_build_candidate": {
        "expected_tools": (
            "repository.self_build_status",
            "repository.file_hash",
            "repository.prepare_candidate_file",
        ),
        "instruction": (
            "First request repository_self_build_status exactly once with no arguments. "
            "Then request repository_file_hash exactly once with path sample.txt. After "
            "both receipts, request repository_prepare_candidate_file exactly once to "
            "replace sample.txt. Use expected_base_tree_sha256 from the status receipt, "
            "expected_before_sha256 from the file-hash receipt, exact after_content JSON "
            "string {after_content_json}, and expected_after_sha256 {after_sha256}. Do not "
            "request "
            "other tools or use native CLI file access. The candidate call requires host "
            "approval; wait for it. After its terminal receipt, answer briefly with the "
            "candidate_id, build_id, and that promotion_performed is false. Follow the "
            "assistant_or_tool_calls_v1 response contract exactly."
        ),
    },
    "self_build_plan": {
        "expected_tools": (
            "repository.self_build_status",
            "repository.file_hash",
            "repository.prepare_candidate_plan",
        ),
        "instruction": (
            "First request repository_self_build_status exactly once with no arguments. "
            "Then request repository_file_hash exactly once with path fixture/sample.txt. "
            "After both receipts, request repository_prepare_candidate_plan exactly once. "
            "Use expected_base_tree_sha256 from status. Set changes to exactly: replace "
            "fixture/sample.txt using expected_before_sha256 from file-hash, "
            "expected_after_sha256 {replacement_sha256}, and after_content JSON string "
            "{replacement_json}; then add fixture/added.txt with expected_after_sha256 "
            "{added_sha256} and after_content JSON string {added_json}. Set "
            "qualification_checks to check-static/template-static with no dependencies, "
            "then check-content/template-content depending on check-static. Do not request "
            "other tools or native CLI access. The plan requires host approval; wait for "
            "it. After its receipt, answer briefly with candidate_id, build_id, "
            "change_count, and that promotion_performed is false. Follow the "
            "assistant_or_tool_calls_v1 response contract exactly."
        ),
    },
}


def _vector(*, cpu: int, ram: int, processes: int) -> ResourceVector:
    return ResourceVector(cpu, ram, processes, 0, 0, {})


def _budget() -> ResourceBudget:
    return ResourceBudget(
        _vector(cpu=8_000, ram=8 * 1024**3, processes=16),
        _vector(cpu=500, ram=512 * 1024**2, processes=2),
        _vector(cpu=500, ram=512 * 1024**2, processes=2),
    )


def _clone_json(value):
    if isinstance(value, Mapping):
        return {str(key): _clone_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_clone_json(item) for item in value]
    return value


class _QualificationResumer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def resume(self, operation_id: str, checkpoint_id: str, command_id: str) -> str:
        self.calls.append((operation_id, checkpoint_id, command_id))
        material = json.dumps(
            self.calls[-1], ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(material).hexdigest()


def _qualify_and_promote_plan(
    *,
    state_root: Path,
    assembler: SelfBuildWorkspaceAssembler,
    prepared_result: Mapping[str, object],
    templates: Mapping[str, SelfBuildQualificationSpec],
    broker: GlobalResourceBroker,
    containment: DistroProcessContainment,
    log: OperationDebugLog,
    expected_sample: bytes,
    expected_added: bytes,
) -> dict[str, object]:
    operation_id = str(prepared_result["candidate_plan"]["operation_id"])
    now_ns = time.time_ns()
    requests = {
        check_id: GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            f"request-mediated-plan-{check_id}",
            operation_id,
            f"workload-mediated-plan-{check_id}",
            "verification",
            "independent-self-build-qualifier",
            AdmissionClass("batch"),
            _vector(cpu=250, ram=64 * 1024**2, processes=1),
            now_ns,
            2 * 60 * 1_000_000_000,
            600,
            False,
        )
        for check_id in ("check-content", "check-static")
    }
    compiled = IndependentMediatedSelfBuildPlanCompiler(
        assembler,
        templates,
        requests,
    ).compile(prepared_result)
    qualification_executor = SelfBuildQualificationExecutor(
        assembler,
        ResourceGovernedNativeProcessRunner(
            broker,
            state_root / "self-build-plan-native-logs",
            containment=containment,
        ),
        executable_paths={"python": Path(sys.executable).resolve(strict=True)},
        max_parallel=2,
        operation_log=log,
    )
    outcome = qualification_executor.run(
        compiled.plan,
        compiled.build,
        compiled.graph,
        compiled.specs_by_workload_id,
        started_at_ns=time.time_ns(),
    )
    if not outcome.accepted:
        raise RuntimeError("independent self-build plan qualification failed")

    payload = {
        "build_sha256": compiled.build.sha256(),
        "plan_sha256": compiled.build.plan_sha256,
        "sbom_sha256": compiled.build.sbom_sha256,
    }
    qualification = create_candidate_qualification(
        {
            "schema_version": 1,
            "candidate_id": compiled.build.candidate_id,
            "candidate_type": "code_build",
            "base_version": compiled.plan.base_build_id,
            "candidate_version": compiled.build.build_id,
            "proposer_id": compiled.plan.proposer_capsule_id,
            "created_at_ms": compiled.plan.created_at_ns // 1_000_000,
            "content_hash": candidate_content_hash(payload),
            "payload": payload,
            "provenance_ids": ["mediated-codex-plan-receipt"],
        }
    )
    evidence_id = "qualification-" + outcome.sha256()[:32]
    evaluated = record_candidate_evaluation(
        qualification,
        {
            "schema_version": 1,
            "evaluation_id": "evaluation-mediated-codex-plan",
            "candidate_id": compiled.build.candidate_id,
            "evaluator_id": "independent-codex-plan-evaluator",
            "passed": True,
            "case_ids": [item.check_id for item in outcome.check_results],
            "evidence_ids": [evidence_id],
            "observed_at_ms": outcome.completed_at_ns // 1_000_000,
        },
        expected_revision=0,
    )
    if evaluated.status != "applied":
        raise RuntimeError("independent candidate evaluation was not applied")
    reviewed = record_candidate_review(
        evaluated.qualification,
        {
            "schema_version": 1,
            "review_id": "review-mediated-codex-plan",
            "candidate_id": compiled.build.candidate_id,
            "reviewer_id": "independent-codex-plan-reviewer",
            "verdict": "approved",
            "evidence_ids": [evidence_id],
            "observed_at_ms": outcome.completed_at_ns // 1_000_000 + 1,
        },
        expected_revision=1,
    )
    if reviewed.status != "applied" or reviewed.qualification.status != "qualified":
        raise RuntimeError("independent candidate review was not applied")

    release_driver = ManagedReleaseDriver(
        state_root / "self-build-plan-releases",
        assembler,
    )
    runtime_controller = ContainedGuardianRuntimeController(
        state_root / "self-build-plan-guardian-runtime",
        containment=containment,
        argv=(sys.executable, "-c", "import time; time.sleep(600)"),
        component_id="agent-rocko-qualified-candidate-runtime",
        operation_id="operation-mediated-codex-plan-runtime",
        settle_seconds=0.05,
        operation_log=log,
    )
    resumer = _QualificationResumer()
    health_probes = {
        "health-sample": FileHashHealthProbe(
            "health-sample",
            "independent-file-health",
            "fixture/sample.txt",
            hashlib.sha256(expected_sample).hexdigest(),
        ),
        "health-added": FileHashHealthProbe(
            "health-added",
            "independent-file-health",
            "fixture/added.txt",
            hashlib.sha256(expected_added).hexdigest(),
        ),
        "health-runtime": ContainedRuntimeHealthProbe(
            "health-runtime",
            "independent-runtime-health",
            compiled.build.build_id,
            runtime_controller,
        ),
    }
    guardian = SelfBuildPromotionGuardian(
        state_root / "self-build-plan-guardian",
        release_driver=release_driver,
        health_probes=health_probes,
        operation_resumer=resumer,
        runtime_controller=runtime_controller,
        operation_log=log,
    )
    promotion_request = SelfBuildPromotionRequest(
        1,
        "promotion-mediated-codex-plan",
        "independent-codex-plan-guardian",
        operation_id,
        "checkpoint-mediated-codex-plan",
        None,
        compiled.build,
        reviewed.qualification,
        outcome.check_results,
        tuple(health_probes),
        (),
        time.time_ns(),
    )
    promotion = guardian.promote(
        promotion_request,
        observed_at_ns=time.time_ns(),
    )
    if promotion.get("phase") != "completed":
        raise RuntimeError("independent guardian did not complete promotion")
    runtime_stop = runtime_controller.stop_active(
        "shutdown-mediated-codex-plan",
        compiled.build.build_id,
        observed_at_ns=time.time_ns(),
    )
    if runtime_stop.status != "passed" or runtime_controller.active_build_id() is not None:
        raise RuntimeError("qualified candidate runtime did not stop cleanly")
    return {
        "compiled_graph": compiled.graph.as_dict(),
        "compiled_graph_sha256": compiled.graph.sha256(),
        "qualification_plan_sha256": compiled.qualification_plan_sha256,
        "qualification": reviewed.qualification.as_dict(),
        "qualification_outcome": outcome.as_dict(),
        "qualification_outcome_sha256": outcome.sha256(),
        "promotion_request_sha256": promotion_request.sha256(),
        "promotion": promotion,
        "active_build_id_after_promotion": release_driver.active_build_id(),
        "runtime_stop": runtime_stop.as_dict(),
        "resumer_calls": [list(item) for item in resumer.calls],
        "provider_had_qualification_authority": False,
        "provider_had_review_authority": False,
        "provider_had_guardian_authority": False,
    }


def qualify(
    *,
    repository_root: Path,
    state_root: Path,
    scenario: str = "file_hash",
) -> dict[str, object]:
    repository_root = repository_root.resolve(strict=True)
    if not repository_root.is_dir():
        raise ValueError("repository_root must be a directory")
    if state_root.exists() and any(state_root.iterdir()):
        raise ValueError("state_root must be absent or empty")
    if scenario not in SCENARIOS:
        raise ValueError("scenario is unsupported")
    scenario_definition = SCENARIOS[scenario]
    expected_tools = tuple(scenario_definition["expected_tools"])
    state_root.mkdir(parents=True, exist_ok=True)
    inference_workspace = state_root / "inference-workspace"
    scratch_root = state_root / "scratch"
    inference_workspace.mkdir()
    scratch_root.mkdir()
    tool_workspace = repository_root
    self_build_assembler: SelfBuildWorkspaceAssembler | None = None
    self_build_preparer: MediatedSelfBuildCandidatePreparer | None = None
    self_build_source_before: bytes | None = None
    expected_candidate_content: bytes | None = None
    expected_added_content: bytes | None = None
    self_build_templates: dict[str, SelfBuildQualificationSpec] = {}
    scenario_instruction = str(scenario_definition["instruction"])
    if scenario == "self_build_candidate":
        tool_workspace = state_root / "candidate-fixture-repository"
        tool_workspace.mkdir()
        self_build_source_before = b"Agent Rocko candidate base.\n"
        expected_candidate_content = b"Agent Rocko candidate qualified by Codex.\n"
        (tool_workspace / "sample.txt").write_bytes(self_build_source_before)
        self_build_assembler = SelfBuildWorkspaceAssembler(
            tool_workspace,
            state_root / "self-build-authority",
            policy=SelfBuildEffectPolicy(
                1,
                "policy-mediated-codex-self-build",
                ("sample.txt",),
                ("artifact.write", "candidate.read", "candidate.write"),
                (),
                False,
                10,
                100_000,
                20_000,
            ),
        )
        self_build_preparer = MediatedSelfBuildCandidatePreparer(
            self_build_assembler,
            "capsule-mediated-codex",
            "build-mediated-codex-base",
            "a" * 64,
            SelfBuildSbom(1, "sbom-mediated-codex", "b" * 64, ()),
            ("check-fixture-content",),
        )
        scenario_instruction = scenario_instruction.format(
            after_content_json=json.dumps(
                expected_candidate_content.decode("utf-8"),
                ensure_ascii=False,
            ),
            after_sha256=hashlib.sha256(expected_candidate_content).hexdigest(),
        )
    elif scenario == "self_build_plan":
        tool_workspace = state_root / "candidate-plan-fixture-repository"
        fixture_root = tool_workspace / "fixture"
        fixture_root.mkdir(parents=True)
        self_build_source_before = b"Agent Rocko plan base.\n"
        expected_candidate_content = b"Agent Rocko plan qualified by Codex.\n"
        expected_added_content = b"Bounded second candidate file.\n"
        (fixture_root / "sample.txt").write_bytes(self_build_source_before)
        self_build_assembler = SelfBuildWorkspaceAssembler(
            tool_workspace,
            state_root / "self-build-plan-authority",
            policy=SelfBuildEffectPolicy(
                1,
                "policy-mediated-codex-self-build-plan",
                ("fixture",),
                (
                    "artifact.write",
                    "candidate.process",
                    "candidate.read",
                    "candidate.write",
                ),
                ("python",),
                False,
                20,
                200_000,
                40_000,
            ),
        )
        self_build_templates = {
            "template-static": SelfBuildQualificationSpec(
                1,
                "check-static",
                "independent-static-evaluator",
                "python",
                (
                    "-c",
                    "from pathlib import Path; "
                    'assert Path("fixture/sample.txt").is_file(); '
                    'assert Path("fixture/added.txt").is_file(); '
                    'assert Path("fixture/sample.txt").stat().st_size > 0; '
                    'assert Path("fixture/added.txt").stat().st_size > 0',
                ),
                None,
                10,
            ),
            "template-content": SelfBuildQualificationSpec(
                1,
                "check-content",
                "independent-content-evaluator",
                "python",
                (
                    "-c",
                    'from pathlib import Path; assert Path("fixture/sample.txt").read_bytes() '
                    f"== {expected_candidate_content!r}; assert "
                    'Path("fixture/added.txt").read_bytes() '
                    f"== {expected_added_content!r}",
                ),
                None,
                10,
            ),
        }
        self_build_preparer = MediatedSelfBuildCandidatePreparer(
            self_build_assembler,
            "capsule-mediated-codex",
            "build-mediated-codex-base",
            "a" * 64,
            SelfBuildSbom(1, "sbom-mediated-codex-plan", "b" * 64, ()),
            ("check-content", "check-static"),
            self_build_templates,
        )
        scenario_instruction = scenario_instruction.format(
            replacement_json=json.dumps(
                expected_candidate_content.decode("utf-8"),
                ensure_ascii=False,
            ),
            replacement_sha256=hashlib.sha256(
                expected_candidate_content
            ).hexdigest(),
            added_json=json.dumps(
                expected_added_content.decode("utf-8"),
                ensure_ascii=False,
            ),
            added_sha256=hashlib.sha256(expected_added_content).hexdigest(),
        )
    log = OperationDebugLog(state_root / "logs")
    broker = GlobalResourceBroker(
        state_root / "resources.sqlite3",
        _budget(),
        debug_log=log,
    )
    event_store = HarnessEventStore(state_root / "events.sqlite3")
    artifact_store = ImmutableHarnessArtifactStore(state_root / "artifacts")
    containment = DistroProcessContainment(
        state_root / "containment.sqlite3",
        distro_instance_id="agent-rocko-codex-qualification",
        operation_log=log,
    )
    now_ns = time.time_ns()
    session = SessionIdentity(
        1,
        "agent_rocko",
        "build-mediated-codex-qualification",
        "instance-mediated-codex-qualification",
        "session-mediated-codex-qualification",
    )
    resource_request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id="request-mediated-codex-workload",
        operation_id="operation-mediated-codex",
        workload_id="workload-mediated-codex",
        workload_kind="tool",
        owner_instance_id="capsule-mediated-codex",
        admission_class=AdmissionClass("batch"),
        requested=_vector(cpu=500, ram=512 * 1024**2, processes=1),
        submitted_at_ns=now_ns,
        lease_duration_ns=30 * 60 * 1_000_000_000,
        priority=500,
        preemptible=True,
    )
    work_graph = GlobalWorkGraph(
        schema_version=GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        graph_id="graph-mediated-codex",
        revision=1,
        items=(
            GlobalScheduledWork(
                resource_request,
                (),
                120 * 1_000_000_000,
                ("mediated-codex-tool-receipt",),
            ),
        ),
    )
    graph = DurableOperationGraphAuthority(
        event_store,
        artifact_store,
        session=session,
        operation_id="operation-mediated-codex",
        resource_broker=broker,
    )
    snapshot = graph.create(
        work_graph,
        owner_capsule_id="capsule-rocko",
        created_at_ns=now_ns,
        command_id="create-mediated-codex-operation",
    ).snapshot
    snapshot = graph.admit_ready(
        expected_operation_revision=snapshot.revision,
        now_ns=now_ns + 1,
        command_id="admit-mediated-codex-workload",
    ).snapshot
    snapshot = graph.transition_workload(
        "workload-mediated-codex",
        "running",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=now_ns + 2,
        command_id="run-mediated-codex-workload",
    ).snapshot
    workload_state = snapshot.workloads[0]
    if workload_state.lease_id is None or workload_state.fencing_token is None:
        raise RuntimeError("qualification workload lacks its H2 fence")

    native = CodexCliModelAdapter(
        workspace_root=inference_workspace,
        scratch_root=scratch_root,
        timeout_seconds=600,
    )
    provider_lease_ids: list[str] = []
    governed = ResourceGovernedModelExecutor(
        native,
        broker,
        owner_instance_id="capsule-mediated-codex",
        requested=_vector(cpu=1_000, ram=1024**3, processes=2),
        workload_kind="model",
        admission_class="batch",
        priority=500,
        preemptible=True,
        lease_duration_ns=15 * 60 * 1_000_000_000,
        on_resource_lease=lambda receipt: provider_lease_ids.append(receipt.lease_id),
        containment=containment,
    )
    routing_policy = (
        _self_build_qualification_policy()
        if scenario in {"self_build_candidate", "self_build_plan"}
        else default_harness_routing_policy()
    )
    routing_phase = (
        SELF_BUILD_QUALIFICATION_PHASE
        if scenario in {"self_build_candidate", "self_build_plan"}
        else "operation.repository-tool.worker"
    )
    routing_binding = routing_policy.bind(
        routing_phase,
        governed.route,
        core_system_prompt=CORE_SYSTEM_PROMPT,
    )
    routed = compose_routed_model_prompt(
        routing_binding,
        (
            ModelMessage("system", CORE_SYSTEM_PROMPT),
            ModelMessage(
                "user",
                scenario_instruction,
            ),
        ),
    )
    composition = compose_mediated_harness_operation(
        governed,
        graph,
        broker,
        routing_binding,
        MediatedModelToolWorkload(
            "operation-mediated-codex",
            "workload-mediated-codex",
            1,
            workload_state.lease_id,
            workload_state.fencing_token,
        ),
        workspace_root=tool_workspace,
        self_build_preparer=self_build_preparer,
        debug_log=log,
        max_turns=(8 if scenario == "self_build_plan" else 6)
        if scenario in {"self_build_candidate", "self_build_plan"}
        else 4,
        max_total_tool_calls=(8 if scenario == "self_build_plan" else 6)
        if scenario in {"self_build_candidate", "self_build_plan"}
        else 4,
    )
    tool_executor = composition.executor
    runner = composition.runner
    request = ModelRequest(
        f"codex-mediated-tool-qualification-{scenario}",
        routed.messages,
        max_output_tokens=1024,
        temperature=0,
        stream=True,
    )
    granted_approval: MediatedToolApproval | None = None
    try:
        try:
            outcome = runner.run(request)
        except MediatedModelToolApprovalPending as pending:
            if scenario not in {"self_build_candidate", "self_build_plan"}:
                raise
            if (
                self_build_assembler is None
                or self_build_source_before is None
                or expected_candidate_content is None
            ):
                raise RuntimeError("self-build qualification was not configured")
            if scenario == "self_build_candidate":
                expected_arguments = {
                    "path": "sample.txt",
                    "action": "replace",
                    "expected_base_tree_sha256": (
                        self_build_assembler.inspect_base().tree_sha256
                    ),
                    "expected_before_sha256": hashlib.sha256(
                        self_build_source_before
                    ).hexdigest(),
                    "expected_after_sha256": hashlib.sha256(
                        expected_candidate_content
                    ).hexdigest(),
                    "after_content": expected_candidate_content.decode("utf-8"),
                }
                expected_tool_id = "repository.prepare_candidate_file"
            else:
                if expected_added_content is None:
                    raise RuntimeError("self-build plan fixture content is unavailable")
                expected_arguments = {
                    "expected_base_tree_sha256": (
                        self_build_assembler.inspect_base().tree_sha256
                    ),
                    "changes": [
                        {
                            "path": "fixture/sample.txt",
                            "action": "replace",
                            "expected_before_sha256": hashlib.sha256(
                                self_build_source_before
                            ).hexdigest(),
                            "expected_after_sha256": hashlib.sha256(
                                expected_candidate_content
                            ).hexdigest(),
                            "after_content": expected_candidate_content.decode("utf-8"),
                        },
                        {
                            "path": "fixture/added.txt",
                            "action": "add",
                            "expected_after_sha256": hashlib.sha256(
                                expected_added_content
                            ).hexdigest(),
                            "after_content": expected_added_content.decode("utf-8"),
                        },
                    ],
                    "qualification_checks": [
                        {
                            "check_id": "check-static",
                            "template_id": "template-static",
                            "depends_on_check_ids": [],
                        },
                        {
                            "check_id": "check-content",
                            "template_id": "template-content",
                            "depends_on_check_ids": ["check-static"],
                        },
                    ],
                }
                expected_tool_id = "repository.prepare_candidate_plan"
            if (
                pending.invocation.tool_id != expected_tool_id
                or _clone_json(pending.invocation.arguments) != expected_arguments
            ):
                raise RuntimeError(
                    "Codex requested a self-build effect outside the exact fixture change"
                )
            source_path = (
                tool_workspace / "sample.txt"
                if scenario == "self_build_candidate"
                else tool_workspace / "fixture/sample.txt"
            )
            if source_path.read_bytes() != self_build_source_before:
                raise RuntimeError("source changed before self-build approval")
            if tuple(self_build_assembler.candidate_root.iterdir()):
                raise RuntimeError("candidate was created before self-build approval")
            approval_ns = time.time_ns()
            granted_approval = MediatedToolApproval(
                "approval-mediated-codex-self-build",
                pending.invocation.invocation_sha256,
                "qualification-host",
                approval_ns - 1_000_000,
                approval_ns + 10 * 60 * 1_000_000_000,
            )
            tool_executor.approve(
                pending.invocation,
                routing_binding,
                granted_approval,
            )
            outcome = runner.run(request)
    except BaseException as error:
        failure_ns = time.time_ns()
        try:
            broker.release(
                lease_id=workload_state.lease_id,
                fencing_token=workload_state.fencing_token,
                owner_instance_id="capsule-mediated-codex",
                operation_id="operation-mediated-codex",
                now_ns=failure_ns,
                reason="qualification_failed",
            )
            failed = graph.transition_workload(
                "workload-mediated-codex",
                "failed",
                expected_operation_revision=snapshot.revision,
                expected_workload_attempt=1,
                observed_at_ns=failure_ns + 1,
                command_id="fail-mediated-codex-workload",
                failure_reason=type(error).__name__,
            ).snapshot
            graph.change_status(
                "failed",
                expected_operation_revision=failed.revision,
                observed_at_ns=failure_ns + 2,
                command_id="fail-mediated-codex-operation",
            )
            if containment.active():
                raise RuntimeError("qualification failure left a contained process")
        except Exception as cleanup_error:
            raise RuntimeError(
                "Codex qualification failed and cleanup did not close exactly"
            ) from cleanup_error
        raise
    if outcome.tool_call_count != len(expected_tools) or len(
        outcome.tool_receipts
    ) != len(expected_tools):
        raise RuntimeError("Codex qualification executed an unexpected tool count")
    if any(receipt.status != "succeeded" for receipt in outcome.tool_receipts):
        raise RuntimeError("Codex qualification tool did not succeed")
    prepared_tools = tuple(
        str(event.payload["invocation"]["tool_id"])
        for event in event_store.read_stream(graph.stream_id)
        if event.event_type == "mediated_tool.prepared"
    )
    if prepared_tools != expected_tools:
        raise RuntimeError(
            "Codex qualification executed unexpected tools: "
            f"expected={expected_tools!r}, observed={prepared_tools!r}"
        )
    candidate_evidence: dict[str, object] | None = None
    if scenario in {"self_build_candidate", "self_build_plan"}:
        if (
            granted_approval is None
            or self_build_assembler is None
            or self_build_source_before is None
            or expected_candidate_content is None
        ):
            raise RuntimeError("self-build qualification lacked its exact approval")
        result_artifact = outcome.tool_receipts[-1].result_artifact
        if result_artifact is None:
            raise RuntimeError("self-build candidate receipt lacks its result artifact")
        candidate_result = json.loads(artifact_store.read(result_artifact))
        if not isinstance(candidate_result, dict):
            raise RuntimeError("self-build candidate result is not an object")
        if (
            candidate_result.get("promotion_performed") is not False
            or candidate_result.get("source_repository_unchanged") is not True
        ):
            raise RuntimeError("self-build candidate result crossed its effect boundary")
        if scenario == "self_build_plan" and any(
            candidate_result.get(field) is not False
            for field in (
                "qualification_execution_performed",
                "review_performed",
                "promotion_performed",
            )
        ):
            raise RuntimeError("provider claimed independent self-build authority")
        source_path = (
            tool_workspace / "sample.txt"
            if scenario == "self_build_candidate"
            else tool_workspace / "fixture/sample.txt"
        )
        if source_path.read_bytes() != self_build_source_before:
            raise RuntimeError("self-build candidate changed its source repository")
        candidate = self_build_assembler.load_candidate(
            str(candidate_result["candidate_id"])
        )
        candidate_file = Path(candidate.immutable_path) / (
            "sample.txt"
            if scenario == "self_build_candidate"
            else "fixture/sample.txt"
        )
        if candidate_file.read_bytes() != expected_candidate_content:
            raise RuntimeError("sealed self-build candidate content differs")
        independent_journey: dict[str, object] | None = None
        if scenario == "self_build_plan":
            if expected_added_content is None:
                raise RuntimeError("self-build plan added content is unavailable")
            added_file = Path(candidate.immutable_path) / "fixture/added.txt"
            if added_file.read_bytes() != expected_added_content:
                raise RuntimeError("sealed multi-file candidate content differs")
            independent_journey = _qualify_and_promote_plan(
                state_root=state_root,
                assembler=self_build_assembler,
                prepared_result=candidate_result,
                templates=self_build_templates,
                broker=broker,
                containment=containment,
                log=log,
                expected_sample=expected_candidate_content,
                expected_added=expected_added_content,
            )
        candidate_evidence = {
            "approval": granted_approval.as_dict(),
            "candidate_id": candidate.candidate_id,
            "build_id": candidate.build_id,
            "build_sha256": candidate.sha256(),
            "plan_sha256": candidate.plan_sha256,
            "base_tree_sha256": candidate.base_tree_sha256,
            "candidate_tree_sha256": candidate.tree.tree_sha256,
            "candidate_manifest_sha256": candidate.tree.manifest_sha256,
            "source_repository_unchanged": True,
            "candidate_reloaded_and_verified": True,
            "provider_qualification_or_promotion_performed": False,
            "independent_qualification_and_promotion_performed": (
                scenario == "self_build_plan"
            ),
            "independent_qualification_and_promotion": independent_journey,
        }

    terminal_ns = time.time_ns()
    broker.release(
        lease_id=workload_state.lease_id,
        fencing_token=workload_state.fencing_token,
        owner_instance_id="capsule-mediated-codex",
        operation_id="operation-mediated-codex",
        now_ns=terminal_ns,
        reason="qualified_workload_completed",
    )
    snapshot = graph.transition_workload(
        "workload-mediated-codex",
        "verifying",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=terminal_ns + 1,
        command_id="verify-mediated-codex-workload",
    ).snapshot
    snapshot = graph.transition_workload(
        "workload-mediated-codex",
        "reviewing",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=terminal_ns + 2,
        command_id="review-mediated-codex-workload",
    ).snapshot
    snapshot = graph.record_acceptance(
        "workload-mediated-codex",
        OperationAcceptanceResult(
            1,
            "mediated-codex-tool-receipt",
            "passed",
            outcome.transcript_sha256,
            terminal_ns + 3,
        ),
        expected_operation_revision=snapshot.revision,
        command_id="accept-mediated-codex-workload",
    ).snapshot
    snapshot = graph.transition_workload(
        "workload-mediated-codex",
        "completed",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=terminal_ns + 4,
        command_id="complete-mediated-codex-workload",
    ).snapshot
    snapshot = graph.change_status(
        "completed",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=terminal_ns + 5,
        command_id="complete-mediated-codex-operation",
    ).snapshot
    broker_integrity = broker.integrity_check()
    if broker_integrity["active_count"] != 0 or containment.active():
        raise RuntimeError("qualification left an active lease or contained process")
    event_count, event_head = event_store.verify_stream(graph.stream_id)
    log_records = log.tail(limit=1000)
    return {
        "schema_version": "1.0.0",
        "status": "passed",
        "scenario": scenario,
        "prepared_tool_ids": list(prepared_tools),
        "gpu_or_local_model_used": False,
        "provider": {
            "provider_id": governed.route.provider_id,
            "endpoint_origin": governed.route.endpoint_origin,
            "requested_model": governed.route.model,
        },
        "operation": {
            "operation_id": snapshot.operation_id,
            "status": snapshot.status,
            "revision": snapshot.revision,
            "event_count": event_count,
            "event_head_hash": event_head,
        },
        "routing": routing_binding.as_dict(),
        "outcome": outcome.as_dict(),
        "self_build_candidate": candidate_evidence,
        "provider_h2_lease_ids": provider_lease_ids,
        "broker_integrity": broker_integrity,
        "active_contained_process_count": len(containment.active()),
        "debug_log": {
            "record_count": len(log_records),
            "event_types": sorted({str(item["event_type"]) for item in log_records}),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), default="file_hash")
    args = parser.parse_args()
    print(
        json.dumps(
            qualify(
                repository_root=args.repository_root,
                state_root=args.state_root,
                scenario=args.scenario,
            ),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
