from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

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
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import (
    ResourceGovernedNativeProcessRunner,
)
from agent_rocko.self_build_qualification import (
    SelfBuildQualificationBackpressure,
    SelfBuildQualificationExecutor,
    SelfBuildQualificationError,
    SelfBuildQualificationSpec,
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


def _fixture(tmp_path: Path, *, cpu_budget: int = 2_000):
    repository = tmp_path / "repository"
    (repository / "src").mkdir(parents=True)
    (repository / "tests").mkdir()
    original = b"VALUE = 'missing'\n"
    changed = b"VALUE = 'implemented'\n"
    (repository / "src/feature.py").write_bytes(original)
    (repository / "tests/test_feature.py").write_bytes(b"assert True\n")
    policy = SelfBuildEffectPolicy(
        1,
        "policy-qualified-build",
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
    log = OperationDebugLog(tmp_path / "operation-logs")
    assembler = SelfBuildWorkspaceAssembler(
        repository, tmp_path / "state", policy=policy, operation_log=log
    )
    plan = SelfBuildCandidatePlan(
        1,
        "candidate-qualified-build",
        "operation-qualified-build",
        "proposer",
        "build-base",
        assembler.inspect_base().tree_sha256,
        policy.sha256(),
        "a" * 64,
        "b" * 64,
        (
            SelfBuildFileChange(
                "replace",
                "src/feature.py",
                _sha(original),
                _sha(changed),
                len(changed),
            ),
        ),
        ("check-feature", "check-static"),
        time.time_ns(),
    )
    sbom = SelfBuildSbom(
        1,
        "sbom-qualified-build",
        "b" * 64,
        (SelfBuildSbomComponent("python", "3.14.7", "c" * 64, "PSF-2.0"),),
    )
    build = assembler.assemble_and_seal(
        plan,
        content_by_path={"src/feature.py": changed},
        sbom=sbom,
        sealed_at_ns=time.time_ns(),
    )
    vector = ResourceVector(250, 32 * 1024 * 1024, 1, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "resource.sqlite3",
        ResourceBudget(
            ResourceVector(cpu_budget, 256 * 1024 * 1024, 8, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
        ),
    )
    now_ns = time.time_ns()

    def request(name: str):
        return GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            f"request-{name}",
            plan.operation_id,
            f"workload-{name}",
            "verification",
            "self-build-verifier",
            AdmissionClass("batch"),
            vector,
            now_ns,
            30_000_000_000,
            100,
            False,
        )

    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "native-logs")
    executor = SelfBuildQualificationExecutor(
        assembler,
        runner,
        executable_paths={"python": Path(sys.executable).resolve(strict=True)},
        max_parallel=2,
        operation_log=log,
    )
    return assembler, plan, build, broker, executor, request, log


def _qualification_validator() -> Draft202012Validator:
    root = Path(__file__).resolve().parents[2] / "contracts/product"
    names = (
        "self-build-qualification.schema.json",
        "self-build-promotion.schema.json",
        "resource-governed-native-process.schema.json",
        "global-resource-broker.schema.json",
    )
    schemas = {
        name: json.loads((root / name).read_text(encoding="utf-8")) for name in names
    }
    registry = Registry().with_resources(
        (
            f"contracts/product/{name}",
            Resource.from_contents(schema, default_specification=DRAFT202012),
        )
        for name, schema in schemas.items()
        if name != "self-build-qualification.schema.json"
    )
    schema = schemas["self-build-qualification.schema.json"]
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, registry=registry)


def test_independent_ready_checks_are_admitted_together_and_evidenced(tmp_path: Path):
    assembler, plan, build, broker, executor, request, log = _fixture(tmp_path)
    first = request("feature")
    second = request("static")
    graph = GlobalWorkGraph(
        GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        "graph-qualified-build",
        1,
        (
            GlobalScheduledWork(first, (), 1, ("check-feature",)),
            GlobalScheduledWork(second, (), 1, ("check-static",)),
        ),
    )
    specs = {
        first.workload_id: SelfBuildQualificationSpec(
            1,
            "check-feature",
            "evaluator-feature",
            "python",
            (
                "-c",
                'from pathlib import Path; assert "implemented" in Path("src/feature.py").read_text(); import time; time.sleep(.15)',
            ),
            None,
            5,
        ),
        second.workload_id: SelfBuildQualificationSpec(
            1,
            "check-static",
            "evaluator-static",
            "python",
            ("-c", 'compile(open("src/feature.py").read(), "feature.py", "exec")'),
            None,
            5,
        ),
    }
    outcome = executor.run(plan, build, graph, specs, started_at_ns=time.time_ns())

    assert outcome.accepted
    assert len(outcome.native_results) == 2
    assert {item.status for item in outcome.check_results} == {"passed"}
    events = broker.events()
    assert [item["event_type"] for item in events[:2]] == ["admitted", "admitted"]
    assert broker.snapshot()["active_count"] == 0
    assert assembler.verify_build(build) == build.tree
    assert log.tail(limit=10, event_type="self_build.qualification.completed")
    validator = _qualification_validator()
    validator.validate(specs[first.workload_id].as_dict())
    validator.validate(outcome.as_dict())
    validator.validate(
        json.loads(executor.journal_path(plan.candidate_id).read_text(encoding="utf-8"))
    )
    event_count = len(events)
    replay = executor.run(plan, build, graph, specs, started_at_ns=time.time_ns())
    assert replay == outcome
    assert len(broker.events()) == event_count
    assert log.tail(limit=10, event_type="self_build.qualification.replayed")


def test_failed_check_rejects_and_dependency_is_not_executed(tmp_path: Path):
    _, plan, build, broker, executor, request, _ = _fixture(tmp_path)
    first = request("feature")
    second = request("static")
    graph = GlobalWorkGraph(
        1,
        "graph-failed-build",
        1,
        (
            GlobalScheduledWork(first, (), 1, ("check-feature",)),
            GlobalScheduledWork(second, (first.workload_id,), 1, ("check-static",)),
        ),
    )
    specs = {
        first.workload_id: SelfBuildQualificationSpec(
            1,
            "check-feature",
            "evaluator-feature",
            "python",
            ("-c", "raise SystemExit(7)"),
            None,
            5,
        ),
        second.workload_id: SelfBuildQualificationSpec(
            1,
            "check-static",
            "evaluator-static",
            "python",
            ("-c", "raise SystemExit(99)"),
            None,
            5,
        ),
    }
    outcome = executor.run(plan, build, graph, specs, started_at_ns=time.time_ns())

    assert not outcome.accepted
    assert len(outcome.native_results) == 1
    assert {item.status for item in outcome.check_results} == {"failed"}
    scheduler_result = next(
        item for item in outcome.check_results if item.check_id == "check-static"
    )
    assert scheduler_result.executor_id == "self-build-scheduler"
    assert broker.snapshot()["active_count"] == 0


def test_zero_progress_backpressure_stops_without_retry_loop(tmp_path: Path):
    _, plan, build, broker, executor, request, _ = _fixture(tmp_path, cpu_budget=100)
    first = request("feature")
    second = request("static")
    graph = GlobalWorkGraph(
        1,
        "graph-backpressured-build",
        1,
        (
            GlobalScheduledWork(first, (), 1, ("check-feature",)),
            GlobalScheduledWork(second, (), 1, ("check-static",)),
        ),
    )
    specs = {
        first.workload_id: SelfBuildQualificationSpec(
            1, "check-feature", "evaluator", "python", ("-c", "pass"), None, 5
        ),
        second.workload_id: SelfBuildQualificationSpec(
            1, "check-static", "evaluator", "python", ("-c", "pass"), None, 5
        ),
    }
    started = time.monotonic()
    try:
        executor.run(plan, build, graph, specs, started_at_ns=time.time_ns())
    except SelfBuildQualificationBackpressure:
        pass
    else:
        raise AssertionError("qualification should be backpressured")
    assert time.monotonic() - started < 1
    assert broker.events() == ()


def test_qualification_journal_tampering_fails_closed(tmp_path: Path):
    _, plan, build, _, executor, request, _ = _fixture(tmp_path)
    first = request("feature")
    second = request("static")
    graph = GlobalWorkGraph(
        1,
        "graph-tamper-build",
        1,
        (
            GlobalScheduledWork(first, (), 1, ("check-feature",)),
            GlobalScheduledWork(second, (), 1, ("check-static",)),
        ),
    )
    specs = {
        first.workload_id: SelfBuildQualificationSpec(
            1, "check-feature", "evaluator", "python", ("-c", "pass"), None, 5
        ),
        second.workload_id: SelfBuildQualificationSpec(
            1, "check-static", "evaluator", "python", ("-c", "pass"), None, 5
        ),
    }
    executor.run(plan, build, graph, specs, started_at_ns=time.time_ns())
    journal_path = executor.journal_path(plan.candidate_id)
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    journal["state"] = "running"
    journal_path.write_text(json.dumps(journal), encoding="utf-8")
    try:
        executor.run(plan, build, graph, specs, started_at_ns=time.time_ns())
    except SelfBuildQualificationError as error:
        assert "integrity hash" in str(error)
    else:
        raise AssertionError("tampered qualification journal should fail closed")
