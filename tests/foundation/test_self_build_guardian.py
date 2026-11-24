from __future__ import annotations

import hashlib
import json
import stat
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.candidate_qualification_authority import (
    create_candidate_qualification,
    record_candidate_evaluation,
    record_candidate_review,
)
from agent_rocko.contract_spine.candidate_delta import candidate_content_hash
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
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
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.resource_contracts import ResourceVector
from agent_rocko.self_build_guardian import (
    DurableOperationResumer,
    FileHashHealthProbe,
    ManagedReleaseDriver,
    SelfBuildCheckResult,
    SelfBuildGuardianError,
    SelfBuildGuardianRejected,
    SelfBuildMigration,
    SelfBuildPromotionGuardian,
    SelfBuildPromotionRequest,
)
from agent_rocko.self_build_workspace import (
    SelfBuildCandidatePlan,
    SelfBuildEffectPolicy,
    SelfBuildFileChange,
    SelfBuildSbom,
    SelfBuildSbomComponent,
    SelfBuildWorkspaceAssembler,
)


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _promotion_validator() -> Draft202012Validator:
    root = Path(__file__).resolve().parents[2]
    product = root / "contracts/product"
    spine = root / "contracts/spine"
    schema = json.loads(
        (product / "self-build-promotion.schema.json").read_text(encoding="utf-8")
    )
    resources = [
        (
            "contracts/product/self-build.schema.json",
            product / "self-build.schema.json",
        ),
        *(
            (
                f"contracts/spine/{name}",
                spine / name,
            )
            for name in (
                "candidate-qualification.schema.json",
                "candidate-delta.schema.json",
                "candidate-evaluation.schema.json",
                "candidate-review.schema.json",
            )
        ),
    ]
    registry = Registry().with_resources(
        (
            uri,
            Resource.from_contents(
                json.loads(path.read_text(encoding="utf-8")),
                default_specification=DRAFT202012,
            ),
        )
        for uri, path in resources
    )
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, registry=registry)


def _build(tmp_path: Path):
    repository = tmp_path / "repository"
    (repository / "src").mkdir(parents=True)
    (repository / "tests").mkdir()
    (repository / "src/app.py").write_bytes(b"VALUE = 'old'\n")
    (repository / "tests/test_app.py").write_bytes(b"def test_app(): pass\n")
    policy = SelfBuildEffectPolicy(
        1,
        "policy-guardian",
        ("src", "tests"),
        ("artifact.write", "candidate.read", "candidate.write"),
        (),
        False,
        100,
        1_000_000,
        100_000,
    )
    assembler = SelfBuildWorkspaceAssembler(
        repository, tmp_path / "state", policy=policy
    )
    content = b"VALUE = 'qualified'\n"
    plan = SelfBuildCandidatePlan(
        1,
        "candidate-guardian",
        "operation-self-build",
        "proposer",
        "build-base",
        assembler.inspect_base().tree_sha256,
        policy.sha256(),
        "a" * 64,
        "b" * 64,
        (
            SelfBuildFileChange(
                "replace",
                "src/app.py",
                _sha(b"VALUE = 'old'\n"),
                _sha(content),
                len(content),
            ),
        ),
        ("check-tests", "check-static"),
        1,
    )
    sbom = SelfBuildSbom(
        1,
        "sbom-guardian",
        "b" * 64,
        (SelfBuildSbomComponent("python", "3.14.7", "c" * 64, "PSF-2.0"),),
    )
    build = assembler.assemble_and_seal(
        plan,
        content_by_path={"src/app.py": content},
        sbom=sbom,
        sealed_at_ns=2,
    )
    return assembler, build, content


def _qualification(build):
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
            "proposer_id": "proposer",
            "created_at_ms": 1,
            "content_hash": candidate_content_hash(payload),
            "payload": payload,
            "provenance_ids": ["event-proposal"],
        }
    )
    qualification = record_candidate_evaluation(
        qualification,
        {
            "schema_version": 1,
            "evaluation_id": "evaluation-build",
            "candidate_id": build.candidate_id,
            "evaluator_id": "evaluator",
            "passed": True,
            "case_ids": ["case-tests", "case-static"],
            "evidence_ids": ["evidence-evaluation"],
            "observed_at_ms": 2,
        },
        expected_revision=0,
    ).qualification
    return record_candidate_review(
        qualification,
        {
            "schema_version": 1,
            "review_id": "review-build",
            "candidate_id": build.candidate_id,
            "reviewer_id": "reviewer",
            "verdict": "approved",
            "evidence_ids": ["evidence-review"],
            "observed_at_ms": 3,
        },
        expected_revision=1,
    ).qualification


def _request(build, *, guardian_id: str = "guardian"):
    return SelfBuildPromotionRequest(
        1,
        "promotion-1",
        guardian_id,
        "operation-self-build",
        "checkpoint-self-build",
        None,
        build,
        _qualification(build),
        (
            SelfBuildCheckResult(1, "check-static", "evaluator", "passed", "d" * 64, 4),
            SelfBuildCheckResult(1, "check-tests", "evaluator", "passed", "e" * 64, 5),
        ),
        ("health-source",),
        (),
        6,
    )


class _Resumer:
    def __init__(self):
        self.calls = []

    def resume(self, operation_id, checkpoint_id, command_id):
        self.calls.append((operation_id, checkpoint_id, command_id))
        return "f" * 64


class _InterruptOnceResumer(_Resumer):
    def __init__(self):
        super().__init__()
        self.interrupted = False

    def resume(self, operation_id, checkpoint_id, command_id):
        if not self.interrupted:
            self.interrupted = True
            raise KeyboardInterrupt("simulated guardian process exit")
        return super().resume(operation_id, checkpoint_id, command_id)


class _RuntimeController:
    def __init__(self):
        self.calls = []

    @staticmethod
    def _result(check_id: str, observed_at_ns: int):
        return SelfBuildCheckResult(
            1,
            check_id,
            "runtime-controller",
            "passed",
            _sha(check_id.encode()),
            observed_at_ns,
        )

    def stop_active(self, promotion_id, expected_build_id, *, observed_at_ns):
        self.calls.append(("stop_active", promotion_id, expected_build_id))
        return self._result("runtime-stop-active", observed_at_ns)

    def start_active(self, promotion_id, build_id, active_root, *, observed_at_ns):
        self.calls.append(("start_active", promotion_id, build_id, active_root))
        return self._result("runtime-start-active", observed_at_ns)

    def stop_failed(self, promotion_id, build_id, *, observed_at_ns):
        self.calls.append(("stop_failed", promotion_id, build_id))
        return self._result("runtime-stop-failed", observed_at_ns)

    def start_rollback(self, promotion_id, build_id, active_root, *, observed_at_ns):
        self.calls.append(("start_rollback", promotion_id, build_id, active_root))
        return self._result("runtime-start-rollback", observed_at_ns)


class _MigrationExecutor:
    def __init__(self):
        self.calls = []
        self.applied = set()

    def apply(self, migration, active_root, *, command_id, observed_at_ns):
        del active_root, observed_at_ns
        self.calls.append(("apply", migration.migration_id, command_id))
        self.applied.add(migration.migration_id)
        return "a" * 64

    def rollback(self, migration, active_root, *, command_id, observed_at_ns):
        del active_root, observed_at_ns
        self.calls.append(("rollback", migration.migration_id, command_id))
        self.applied.discard(migration.migration_id)
        return "b" * 64


def _guardian(
    tmp_path: Path,
    assembler,
    content: bytes,
    resumer,
    *,
    expected=None,
    runtime_controller=None,
    migration_executor=None,
    operation_log=None,
):
    probe_hash = _sha(content) if expected is None else expected
    driver = ManagedReleaseDriver(tmp_path / "releases", assembler)
    guardian = SelfBuildPromotionGuardian(
        tmp_path / "guardian-state",
        release_driver=driver,
        health_probes={
            "health-source": FileHashHealthProbe(
                "health-source", "health-verifier", "src/app.py", probe_hash
            )
        },
        operation_resumer=resumer,
        runtime_controller=runtime_controller or _RuntimeController(),
        migration_executor=migration_executor,
        operation_log=operation_log,
    )
    return driver, guardian


def test_independent_guardian_promotes_health_checks_resumes_and_replays(
    tmp_path: Path,
):
    assembler, build, content = _build(tmp_path)
    resumer = _Resumer()
    driver, guardian = _guardian(tmp_path, assembler, content, resumer)
    request = _request(build)
    result = guardian.promote(request, observed_at_ns=10)

    assert result["phase"] == "completed"
    assert driver.active_build_id() == build.build_id
    assert (driver.active_root / "src/app.py").read_bytes() == content
    assert (driver.active_root / "src/app.py").stat().st_mode & stat.S_IWRITE == 0
    assert result["health_results"][0]["status"] == "passed"
    assert result["resume_receipt_sha256"] == "f" * 64
    assert resumer.calls == [
        ("operation-self-build", "checkpoint-self-build", "promotion-1")
    ]
    assert guardian.promote(request, observed_at_ns=20) == result
    assert len(resumer.calls) == 1
    validator = _promotion_validator()
    validator.validate(request.as_dict())
    validator.validate(result)


def test_guardian_independence_and_required_check_set_fail_before_activation(
    tmp_path: Path,
):
    assembler, build, content = _build(tmp_path)
    driver, guardian = _guardian(tmp_path, assembler, content, _Resumer())
    with pytest.raises(SelfBuildGuardianRejected, match="independent"):
        guardian.promote(_request(build, guardian_id="reviewer"), observed_at_ns=10)
    assert not driver.active_root.exists()

    request = _request(build)
    bad = SelfBuildPromotionRequest(
        request.schema_version,
        request.promotion_id,
        request.guardian_id,
        request.operation_id,
        request.checkpoint_id,
        request.expected_active_build_id,
        request.build,
        request.qualification,
        (request.preactivation_checks[0],),
        request.health_probe_ids,
        request.migrations,
        request.requested_at_ns,
    )
    with pytest.raises(SelfBuildGuardianRejected, match="checks differ"):
        guardian.promote(bad, observed_at_ns=10)
    assert not driver.active_root.exists()


def test_failed_post_activation_health_restores_prior_release(tmp_path: Path):
    assembler, build, content = _build(tmp_path)
    driver, guardian = _guardian(
        tmp_path, assembler, content, _Resumer(), expected="0" * 64
    )
    prior = driver.active_root
    prior.mkdir(parents=True)
    assembler.copy_snapshot(assembler.repository_root, prior, assembler.inspect_base())
    (driver.release_root / "active-build.json").write_text(
        json.dumps(
            {
                "build_id": "build-prior",
                "tree_sha256": assembler.inspect_base().tree_sha256,
            }
        ),
        encoding="utf-8",
    )
    request = _request(build)
    request = SelfBuildPromotionRequest(
        request.schema_version,
        request.promotion_id,
        request.guardian_id,
        request.operation_id,
        request.checkpoint_id,
        "build-prior",
        request.build,
        request.qualification,
        request.preactivation_checks,
        request.health_probe_ids,
        request.migrations,
        request.requested_at_ns,
    )
    with pytest.raises(SelfBuildGuardianError, match="prior build was restored"):
        guardian.promote(request, observed_at_ns=10)
    assert driver.active_build_id() == "build-prior"
    assert (driver.active_root / "src/app.py").read_bytes() == b"VALUE = 'old'\n"
    journal = guardian.load(request.promotion_id)
    assert journal["phase"] == "rolled_back"


def test_restart_recovery_rechecks_health_and_resumes_idempotently(tmp_path: Path):
    assembler, build, content = _build(tmp_path)
    interrupting = _InterruptOnceResumer()
    driver, guardian = _guardian(tmp_path, assembler, content, interrupting)
    request = _request(build)
    with pytest.raises(KeyboardInterrupt):
        guardian.promote(request, observed_at_ns=10)
    assert guardian.load(request.promotion_id)["phase"] == "resuming"
    assert driver.active_build_id() == build.build_id

    restarted = SelfBuildPromotionGuardian(
        tmp_path / "guardian-state",
        release_driver=ManagedReleaseDriver(tmp_path / "releases", assembler),
        health_probes={
            "health-source": FileHashHealthProbe(
                "health-source", "health-verifier", "src/app.py", _sha(content)
            )
        },
        operation_resumer=interrupting,
        runtime_controller=_RuntimeController(),
    )
    result = restarted.recover(request)
    assert result["phase"] == "completed"
    assert result["resume_receipt_sha256"] == "f" * 64
    assert interrupting.calls == [
        ("operation-self-build", "checkpoint-self-build", "promotion-1")
    ]


def test_production_operation_resumer_binds_checkpoint_and_resumes_same_graph(
    tmp_path: Path,
):
    session = SessionIdentity(1, "agent_rocko", "build-1", "instance-1", "session-1")
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "request-1",
        "operation-self-build",
        "workload-1",
        "model",
        "rocko",
        AdmissionClass("batch"),
        ResourceVector(1, 1, 1, 0, 0, {}),
        1,
        10,
        1,
        True,
    )
    graph = GlobalWorkGraph(
        GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        "graph-1",
        1,
        (GlobalScheduledWork(request, (), 1, ("check-1",)),),
    )
    operation = DurableOperationGraphAuthority(
        HarnessEventStore(tmp_path / "events.sqlite3"),
        ImmutableHarnessArtifactStore(tmp_path / "artifacts"),
        session=session,
        operation_id="operation-self-build",
    )
    snapshot = operation.create(
        graph,
        owner_capsule_id="rocko",
        created_at_ns=1,
        command_id="create-operation",
    ).snapshot
    operation.change_status(
        "paused",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=2,
        command_id="pause-operation",
    )
    resumer = DurableOperationResumer({"operation-self-build": operation})
    receipt = resumer.resume(
        "operation-self-build", "checkpoint-self-build", "promotion-operation"
    )
    restored = operation.snapshot()
    assert restored.status == "active"
    assert restored.checkpoint_id == "checkpoint-self-build"
    assert receipt == restored.sha256()
    assert (
        resumer.resume(
            "operation-self-build", "checkpoint-self-build", "promotion-operation"
        )
        == receipt
    )


def test_declared_migration_requires_executor_and_rolls_back_before_prior_restart(
    tmp_path: Path,
):
    assembler, build, content = _build(tmp_path)
    driver, guardian = _guardian(tmp_path, assembler, content, _Resumer())
    request = _request(build)
    migration = SelfBuildMigration(
        1,
        "migration-one",
        "schema-1",
        "schema-2",
        True,
        "1" * 64,
        "2" * 64,
    )
    migrated = SelfBuildPromotionRequest(
        request.schema_version,
        request.promotion_id,
        request.guardian_id,
        request.operation_id,
        request.checkpoint_id,
        request.expected_active_build_id,
        request.build,
        request.qualification,
        request.preactivation_checks,
        request.health_probe_ids,
        (migration,),
        request.requested_at_ns,
    )
    with pytest.raises(SelfBuildGuardianRejected, match="migration executor"):
        guardian.promote(migrated, observed_at_ns=10)
    assert not driver.active_root.exists()

    migration_executor = _MigrationExecutor()
    _, guardian = _guardian(
        tmp_path / "with-migration",
        assembler,
        content,
        _Resumer(),
        expected="0" * 64,
        migration_executor=migration_executor,
    )
    with pytest.raises(SelfBuildGuardianError, match="prior build was restored"):
        guardian.promote(migrated, observed_at_ns=20)
    assert [item[0] for item in migration_executor.calls] == ["apply", "rollback"]
    result = guardian.load(migrated.promotion_id)
    assert result["migration_results"][0]["status"] == "rolled_back"


def test_promotion_id_is_path_safe_and_every_phase_is_logged(tmp_path: Path):
    assembler, build, content = _build(tmp_path)
    log = OperationDebugLog(tmp_path / "logs")
    _, guardian = _guardian(tmp_path, assembler, content, _Resumer(), operation_log=log)
    request = _request(build)
    request = SelfBuildPromotionRequest(
        request.schema_version,
        "promotion/a/../../opaque",
        request.guardian_id,
        request.operation_id,
        request.checkpoint_id,
        request.expected_active_build_id,
        request.build,
        request.qualification,
        request.preactivation_checks,
        request.health_probe_ids,
        request.migrations,
        request.requested_at_ns,
    )
    result = guardian.promote(request, observed_at_ns=10)
    assert result["phase"] == "completed"
    journal_files = tuple(guardian.root.glob("*.json"))
    assert len(journal_files) == 1
    assert "promotion" not in journal_files[0].name
    phases = {
        item["details"]["phase"]
        for item in log.tail(limit=100, event_type="self_build.promotion.phase")
    }
    assert {
        "prepared",
        "stopping",
        "activating",
        "active",
        "starting",
        "health_checked",
        "resuming",
        "completed",
    } <= phases
