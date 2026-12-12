from __future__ import annotations

import hashlib
import sys
import time
from pathlib import Path

import pytest

from agent_rocko.candidate_qualification_authority import (
    create_candidate_qualification,
    record_candidate_evaluation,
    record_candidate_review,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.contract_spine.candidate_delta import candidate_content_hash
from agent_rocko.distro_containment import (
    DistroProcessContainment,
    DistroShutdownCoordinator,
)
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.global_work_scheduler import (
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.guardian_runtime import (
    ContainedGuardianRuntimeController,
    ContainedRuntimeHealthProbe,
    GuardianRuntimeShutdownParticipant,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.implementation_graph import ImplementationGraphIndex
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import (
    ResourceGovernedNativeProcessRunner,
)
from agent_rocko.self_build_guardian import (
    DurableOperationResumer,
    FileHashHealthProbe,
    ManagedReleaseDriver,
    SelfBuildGuardianError,
    SelfBuildPromotionGuardian,
    SelfBuildPromotionRequest,
)
from agent_rocko.self_build_qualification import (
    SelfBuildQualificationExecutor,
    SelfBuildQualificationSpec,
)
from agent_rocko.self_build_workspace import (
    SelfBuildCandidatePlan,
    SelfBuildEffectPolicy,
    SelfBuildFileChange,
    SelfBuildSbom,
    SelfBuildSbomComponent,
    SelfBuildWorkspaceAssembler,
    assess_capability_gap,
    publish_self_build_reconciliation,
)


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _qualified(build, outcome, *, suffix: str):
    payload = {
        "build_sha256": build.sha256(),
        "plan_sha256": build.plan_sha256,
        "sbom_sha256": build.sbom_sha256,
    }
    qualification = create_candidate_qualification(
        {
            "schema_version": 1,
            "candidate_id": build.candidate_id,
            "candidate_type": "code_build",
            "base_version": "build-base",
            "candidate_version": build.build_id,
            "proposer_id": f"proposer-{suffix}",
            "created_at_ms": 1,
            "content_hash": candidate_content_hash(payload),
            "payload": payload,
            "provenance_ids": [f"event-proposal-{suffix}"],
        }
    )
    qualification = record_candidate_evaluation(
        qualification,
        {
            "schema_version": 1,
            "evaluation_id": f"evaluation-{suffix}",
            "candidate_id": build.candidate_id,
            "evaluator_id": f"evaluator-{suffix}",
            "passed": outcome.accepted,
            "case_ids": [item.check_id for item in outcome.check_results],
            "evidence_ids": [f"evidence-{outcome.sha256()[:24]}"],
            "observed_at_ms": 2,
        },
        expected_revision=0,
    ).qualification
    return record_candidate_review(
        qualification,
        {
            "schema_version": 1,
            "review_id": f"review-{suffix}",
            "candidate_id": build.candidate_id,
            "reviewer_id": f"reviewer-{suffix}",
            "verdict": "approved",
            "evidence_ids": [f"review-evidence-{suffix}"],
            "observed_at_ms": 3,
        },
        expected_revision=1,
    ).qualification


def test_missing_feature_build_promote_resume_bad_candidate_rollback_and_shutdown(
    tmp_path: Path,
):
    repository = tmp_path / "repository"
    (repository / "src").mkdir(parents=True)
    (repository / "tests").mkdir()
    missing = b"FEATURE = 'missing'\n"
    good = b"FEATURE = 'implemented'\n"
    bad = b"FEATURE = 'bad-candidate'\n"
    (repository / "src/feature.py").write_bytes(missing)
    (repository / "tests/test_feature.py").write_bytes(b"assert True\n")
    state = tmp_path / "state"
    operation_log = OperationDebugLog(state / "logs")
    policy = SelfBuildEffectPolicy(
        1,
        "policy-h4-e2e",
        ("src", "tests"),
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
        repository, state, policy=policy, operation_log=operation_log
    )
    implementation = ImplementationGraphIndex(
        repository, state / "implementation.sqlite3"
    )
    refresh = implementation.refresh(revision="build-base")
    publish_self_build_reconciliation(
        implementation, generation=refresh.generation, source_revision="build-base",
        capability_ids=(), index_state=lambda _generation: "current for revision build-base",
    )
    gap = assess_capability_gap(
        implementation,
        assessment_id="gap-self-build-feature",
        requested_capability_id="capability.self-build-feature",
        requirement_ids=("requirement.feature-works",),
        evidence_sha256=("a" * 64,),
        assessed_at_ns=time.time_ns(),
    )
    assert gap.gap_present and gap.observed_status == "absent"

    budget = ResourceBudget(
        ResourceVector(2_000, 256 * 1024 * 1024, 8, 0, 0, {}),
        ResourceVector(0, 0, 0, 0, 0, {}),
        ResourceVector(0, 0, 0, 0, 0, {}),
    )
    broker = GlobalResourceBroker(state / "resources.sqlite3", budget)
    qualification_executor = SelfBuildQualificationExecutor(
        assembler,
        ResourceGovernedNativeProcessRunner(broker, state / "qualification-logs"),
        executable_paths={"python": Path(sys.executable).resolve(strict=True)},
        max_parallel=2,
        operation_log=operation_log,
    )

    def candidate(suffix: str, content: bytes):
        check_ids = (f"check-content-{suffix}", f"check-compile-{suffix}")
        plan = SelfBuildCandidatePlan(
            1,
            f"candidate-{suffix}",
            "operation-h4-e2e",
            f"proposer-{suffix}",
            "build-base",
            assembler.inspect_base().tree_sha256,
            policy.sha256(),
            gap.sha256(),
            "b" * 64,
            (
                SelfBuildFileChange(
                    "replace",
                    "src/feature.py",
                    _sha(missing),
                    _sha(content),
                    len(content),
                ),
            ),
            check_ids,
            time.time_ns(),
        )
        sbom = SelfBuildSbom(
            1,
            f"sbom-{suffix}",
            "b" * 64,
            (SelfBuildSbomComponent("python", "3.14.7", "c" * 64, "PSF-2.0"),),
        )
        build = assembler.assemble_and_seal(
            plan,
            content_by_path={"src/feature.py": content},
            sbom=sbom,
            sealed_at_ns=time.time_ns(),
        )
        now_ns = time.time_ns()
        requests = tuple(
            GlobalResourceRequest(
                GLOBAL_RESOURCE_SCHEMA_VERSION,
                f"request-{suffix}-{index}",
                plan.operation_id,
                f"workload-{suffix}-{index}",
                "verification",
                "self-build-verifier",
                AdmissionClass("batch"),
                ResourceVector(250, 32 * 1024 * 1024, 1, 0, 0, {}),
                now_ns,
                30_000_000_000,
                100,
                False,
            )
            for index in range(2)
        )
        graph = GlobalWorkGraph(
            1,
            f"qualification-graph-{suffix}",
            1,
            tuple(
                GlobalScheduledWork(requests[index], (), 1, (check_ids[index],))
                for index in range(2)
            ),
        )
        specs = {
            requests[0].workload_id: SelfBuildQualificationSpec(
                1,
                check_ids[0],
                f"evaluator-content-{suffix}",
                "python",
                (
                    "-c",
                    f"from pathlib import Path; assert Path('src/feature.py').read_bytes() == {content!r}",
                ),
                None,
                5,
            ),
            requests[1].workload_id: SelfBuildQualificationSpec(
                1,
                check_ids[1],
                f"evaluator-compile-{suffix}",
                "python",
                (
                    "-c",
                    "compile(open('src/feature.py').read(), 'feature.py', 'exec')",
                ),
                None,
                5,
            ),
        }
        outcome = qualification_executor.run(
            plan, build, graph, specs, started_at_ns=time.time_ns()
        )
        assert outcome.accepted
        return plan, build, outcome, _qualified(build, outcome, suffix=suffix)

    good_plan, good_build, good_outcome, good_qualification = candidate("good", good)

    session = SessionIdentity(
        1, "agent_rocko", "build-base", "instance-h4", "session-h4"
    )
    objective_request = GlobalResourceRequest(
        1,
        "request-objective-h4",
        "operation-h4-e2e",
        "workload-objective-h4",
        "system",
        "rocko",
        AdmissionClass("batch"),
        ResourceVector(1, 1, 1, 0, 0, {}),
        time.time_ns(),
        30_000_000_000,
        1,
        True,
    )
    operation = DurableOperationGraphAuthority(
        HarnessEventStore(state / "events.sqlite3"),
        ImmutableHarnessArtifactStore(state / "artifacts"),
        session=session,
        operation_id="operation-h4-e2e",
    )
    snapshot = operation.create(
        GlobalWorkGraph(
            1,
            "objective-graph-h4",
            1,
            (GlobalScheduledWork(objective_request, (), 1, ("feature-works",)),),
        ),
        owner_capsule_id="rocko",
        created_at_ns=time.time_ns(),
        command_id="create-h4-objective",
    ).snapshot
    operation.change_status(
        "paused",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=snapshot.updated_at_ns + 1,
        command_id="pause-for-self-build",
    )

    release_driver = ManagedReleaseDriver(state / "releases", assembler)
    base_tree = assembler.inspect_base()
    release_driver.bootstrap_active(
        build_id="build-base",
        source_root=repository,
        tree=base_tree,
    )
    containment = DistroProcessContainment(
        state / "containment.sqlite3",
        distro_instance_id="distro-h4-e2e",
        operation_log=operation_log,
    )
    runtime_controller = ContainedGuardianRuntimeController(
        state,
        containment=containment,
        argv=(sys.executable, "-c", "import time; time.sleep(60)"),
        component_id="agent-rocko-runtime",
        operation_id="operation-runtime-h4",
        settle_seconds=0.05,
        operation_log=operation_log,
    )
    assert (
        runtime_controller.start_rollback(
            "bootstrap-runtime",
            "build-base",
            release_driver.active_root,
            observed_at_ns=time.time_ns(),
        ).status
        == "passed"
    )
    resumer = DurableOperationResumer({"operation-h4-e2e": operation})
    good_health = {
        "health-feature": FileHashHealthProbe(
            "health-feature",
            "health-file-verifier",
            "src/feature.py",
            _sha(good),
        ),
        "health-runtime": ContainedRuntimeHealthProbe(
            "health-runtime",
            "health-runtime-verifier",
            good_build.build_id,
            runtime_controller,
        ),
    }
    guardian = SelfBuildPromotionGuardian(
        state,
        release_driver=release_driver,
        health_probes=good_health,
        operation_resumer=resumer,
        runtime_controller=runtime_controller,
        operation_log=operation_log,
    )
    request = SelfBuildPromotionRequest(
        1,
        "promotion-good",
        "guardian-h4",
        good_plan.operation_id,
        "checkpoint-h4",
        "build-base",
        good_build,
        good_qualification,
        good_outcome.check_results,
        tuple(good_health),
        (),
        time.time_ns(),
    )
    promoted = guardian.promote(request, observed_at_ns=time.time_ns())
    assert promoted["phase"] == "completed"
    assert release_driver.active_build_id() == good_build.build_id
    assert (release_driver.active_root / "src/feature.py").read_bytes() == good
    assert runtime_controller.active_build_id() == good_build.build_id
    assert operation.snapshot().status == "active"
    assert operation.snapshot().checkpoint_id == "checkpoint-h4"

    bad_plan, bad_build, bad_outcome, bad_qualification = candidate("bad", bad)
    bad_health = {
        "health-feature": FileHashHealthProbe(
            "health-feature",
            "health-file-verifier",
            "src/feature.py",
            _sha(good),
        ),
        "health-runtime": ContainedRuntimeHealthProbe(
            "health-runtime",
            "health-runtime-verifier",
            bad_build.build_id,
            runtime_controller,
        ),
    }
    rejecting_guardian = SelfBuildPromotionGuardian(
        state,
        release_driver=release_driver,
        health_probes=bad_health,
        operation_resumer=resumer,
        runtime_controller=runtime_controller,
        operation_log=operation_log,
    )
    bad_request = SelfBuildPromotionRequest(
        1,
        "promotion-bad",
        "guardian-h4",
        bad_plan.operation_id,
        "checkpoint-h4",
        good_build.build_id,
        bad_build,
        bad_qualification,
        bad_outcome.check_results,
        tuple(bad_health),
        (),
        time.time_ns(),
    )
    with pytest.raises(SelfBuildGuardianError, match="prior build was restored"):
        rejecting_guardian.promote(bad_request, observed_at_ns=time.time_ns())
    assert rejecting_guardian.load("promotion-bad")["phase"] == "rolled_back"
    assert release_driver.active_build_id() == good_build.build_id
    assert (release_driver.active_root / "src/feature.py").read_bytes() == good
    assert runtime_controller.active_build_id() == good_build.build_id
    assert (
        ContainedRuntimeHealthProbe(
            "health-rollback-runtime",
            "rollback-health-verifier",
            good_build.build_id,
            runtime_controller,
        )
        .check(release_driver.active_root, observed_at_ns=time.time_ns())
        .status
        == "passed"
    )

    shutdown = DistroShutdownCoordinator(
        containment, (GuardianRuntimeShutdownParticipant(runtime_controller),)
    ).shutdown("shutdown-h4-e2e", started_at_ns=time.time_ns())
    assert shutdown.clean
    assert containment.active() == ()
    assert runtime_controller.active_build_id() is None
    event_types = {item["event_type"] for item in operation_log.tail(limit=500)}
    assert {
        "self_build.candidate.assembly.completed",
        "self_build.qualification.completed",
        "self_build.promotion.phase",
        "self_build.runtime.start",
        "self_build.runtime.stop",
        "distro.shutdown.completed",
    } <= event_types
