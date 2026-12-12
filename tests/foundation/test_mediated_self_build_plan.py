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
from agent_rocko.contract_spine.candidate_delta import candidate_content_hash
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.mediated_self_build import (
    MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS,
    MediatedSelfBuildCandidatePreparer,
)
from agent_rocko.mediated_self_build_qualification import (
    IndependentMediatedSelfBuildPlanCompiler,
    MediatedSelfBuildPlanError,
)
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import (
    ResourceGovernedNativeProcessRunner,
)
from agent_rocko.self_build_guardian import (
    FileHashHealthProbe,
    ManagedReleaseDriver,
    SelfBuildCheckResult,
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


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


class _Resumer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def resume(self, operation_id: str, checkpoint_id: str, command_id: str) -> str:
        self.calls.append((operation_id, checkpoint_id, command_id))
        return "f" * 64


class _RuntimeController:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    @staticmethod
    def _result(check_id: str, observed_at_ns: int) -> SelfBuildCheckResult:
        return SelfBuildCheckResult(
            1,
            check_id,
            "guardian-runtime",
            "passed",
            _sha(check_id.encode()),
            observed_at_ns,
        )

    def stop_active(
        self, promotion_id: str, expected_build_id: str | None, *, observed_at_ns: int
    ) -> SelfBuildCheckResult:
        del expected_build_id
        self.calls.append(("stop_active", promotion_id))
        return self._result("runtime-stop-active", observed_at_ns)

    def start_active(
        self,
        promotion_id: str,
        build_id: str,
        active_root: Path,
        *,
        observed_at_ns: int,
    ) -> SelfBuildCheckResult:
        del build_id, active_root
        self.calls.append(("start_active", promotion_id))
        return self._result("runtime-start-active", observed_at_ns)

    def stop_failed(
        self, promotion_id: str, build_id: str, *, observed_at_ns: int
    ) -> SelfBuildCheckResult:
        del build_id
        self.calls.append(("stop_failed", promotion_id))
        return self._result("runtime-stop-failed", observed_at_ns)

    def start_rollback(
        self,
        promotion_id: str,
        build_id: str,
        active_root: Path,
        *,
        observed_at_ns: int,
    ) -> SelfBuildCheckResult:
        del build_id, active_root
        self.calls.append(("start_rollback", promotion_id))
        return self._result("runtime-start-rollback", observed_at_ns)


def _fixture(tmp_path: Path):
    repository = tmp_path / "repository"
    (repository / "src").mkdir(parents=True)
    (repository / "tests").mkdir()
    old_app = b'VALUE = "old"\n'
    old_test = b'assert True\n'
    new_app = b'VALUE = "qualified"\n'
    new_test = b'from src.app import VALUE\nassert VALUE == "qualified"\n'
    (repository / "src/app.py").write_bytes(old_app)
    (repository / "tests/test_app.py").write_bytes(old_test)
    policy = SelfBuildEffectPolicy(
        1,
        "policy-mediated-plan",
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
        repository,
        tmp_path / "self-build-state",
        policy=policy,
    )
    templates = {
        "template-static": SelfBuildQualificationSpec(
            1,
            "check-static",
            "evaluator-static",
            "python",
            (
                "-c",
                'compile(open("src/app.py").read(), "app.py", "exec"); '
                'compile(open("tests/test_app.py").read(), "test_app.py", "exec")',
            ),
            None,
            10,
        ),
        "template-unit": SelfBuildQualificationSpec(
            1,
            "check-unit",
            "evaluator-unit",
            "python",
            (
                "-c",
                'from src.app import VALUE; assert VALUE == "qualified"',
            ),
            None,
            10,
        ),
    }
    preparer = MediatedSelfBuildCandidatePreparer(
        assembler,
        "capsule-self-build-proposer",
        "build-base",
        "a" * 64,
        SelfBuildSbom(1, "sbom-mediated-plan", "b" * 64, ()),
        ("check-static", "check-unit"),
        templates,
    )
    started_at_ns = time.time_ns()
    context = MediatedToolContext(
        repository.resolve(),
        "operation-mediated-plan",
        "workload-mediated-plan",
        "invocation-mediated-plan",
        "lease-mediated-plan",
        1,
        started_at_ns,
    )
    arguments = {
        "expected_base_tree_sha256": assembler.inspect_base().tree_sha256,
        "changes": [
            {
                "path": "src/app.py",
                "action": "replace",
                "expected_before_sha256": _sha(old_app),
                "expected_after_sha256": _sha(new_app),
                "after_content": new_app.decode(),
            },
            {
                "path": "tests/test_app.py",
                "action": "replace",
                "expected_before_sha256": _sha(old_test),
                "expected_after_sha256": _sha(new_test),
                "after_content": new_test.decode(),
            },
        ],
        "qualification_checks": [
            {
                "check_id": "check-static",
                "template_id": "template-static",
                "depends_on_check_ids": [],
            },
            {
                "check_id": "check-unit",
                "template_id": "template-unit",
                "depends_on_check_ids": ["check-static"],
            },
        ],
    }
    return (
        repository,
        assembler,
        preparer,
        templates,
        context,
        arguments,
        old_app,
        old_test,
        new_app,
        new_test,
    )


def _request(check_id: str, operation_id: str, now_ns: int) -> GlobalResourceRequest:
    return GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        f"request-{check_id}",
        operation_id,
        f"workload-{check_id}",
        "verification",
        "independent-self-build-qualifier",
        AdmissionClass("batch"),
        ResourceVector(250, 32 * 1024 * 1024, 1, 0, 0, {}),
        now_ns,
        30_000_000_000,
        100,
        False,
    )


def _patch_fixture(tmp_path: Path, content: bytes | None = None):
    repository, assembler, preparer, _, context, arguments, *_ = _fixture(tmp_path)
    source = content if content is not None else ('# unchanged padding\r\n' * 400 + 'VALUE = "old"  # café\r\n').encode()
    (repository / 'src/app.py').write_bytes(source)
    arguments['expected_base_tree_sha256'] = assembler.inspect_base().tree_sha256
    arguments['changes'] = [{
        'path': 'src/app.py', 'action': 'patch',
        'expected_before_sha256': _sha(source),
        'edits': [{'old': '"old"', 'new': '"qualified"'}],
    }]
    return repository, assembler, preparer, context, arguments, source


@pytest.mark.parametrize('explicit_after_hash', [False, True])
def test_exact_patch_seals_large_utf8_crlf_file_without_mutating_source(tmp_path: Path, explicit_after_hash: bool):
    from agent_rocko.mediated_self_build import mediated_self_build_plan_definition

    repository, assembler, preparer, context, arguments, source = _patch_fixture(tmp_path)
    expected = source.replace(b'"old"', b'"qualified"')
    assert len(source) > 4096
    if explicit_after_hash:
        arguments['changes'][0]['expected_after_sha256'] = _sha(expected)
    definition = mediated_self_build_plan_definition()
    assert definition.version == '1.1.0'
    definition.validate_arguments(arguments)
    assert preparer.validate_plan_arguments(arguments)['candidate_assembly_performed'] is False
    assert not tuple(assembler.candidate_root.iterdir())
    prepared = preparer.prepare_plan(context, arguments)
    build = assembler.load_candidate(prepared['candidate_id'])
    assert (Path(build.immutable_path) / 'src/app.py').read_bytes() == expected
    assert (repository / 'src/app.py').read_bytes() == source
    assert prepared['changes'][0]['action'] == 'replace'
    assert prepared['changes'][0]['after_sha256'] == _sha(expected)
    assert prepared['source_repository_unchanged'] is True
    assert prepared['qualification_execution_performed'] is False
    assert prepared['promotion_performed'] is False


def test_exact_patch_applies_sequential_unique_edits_and_allows_deletion(tmp_path: Path):
    _, assembler, preparer, context, arguments, source = _patch_fixture(tmp_path)
    arguments['changes'][0]['edits'] = [
        {'old': '"old"', 'new': '"intermediate"'},
        {'old': '"intermediate"', 'new': '"qualified"'},
        {'old': '  # café', 'new': ''},
    ]
    prepared = preparer.prepare_plan(context, arguments)
    build = assembler.load_candidate(prepared['candidate_id'])
    expected = source.replace(b'"old"', b'"qualified"').replace('  # café'.encode(), b'')
    assert (Path(build.immutable_path) / 'src/app.py').read_bytes() == expected


@pytest.mark.parametrize('case', ['stale_file', 'stale_base', 'wrong_after', 'missing', 'ambiguous', 'empty_old', 'nonstring', 'extra_key', 'too_many', 'long_literal', 'whole_content', 'duplicate_path', 'traversal', 'outside_scope', 'total_input', 'non_utf8', 'oversize_result'])
def test_invalid_exact_patches_leave_no_candidate(tmp_path: Path, case: str):
    from agent_rocko.self_build_workspace import SelfBuildWorkspaceError

    content = b'\xff "old"' if case == 'non_utf8' else (b'x' * 99994 + b'"old"' if case == 'oversize_result' else None)
    repository, assembler, preparer, context, arguments, source = _patch_fixture(tmp_path, content)
    row = arguments['changes'][0]
    if case == 'stale_file':
        row['expected_before_sha256'] = '0' * 64
    elif case == 'stale_base':
        arguments['expected_base_tree_sha256'] = '0' * 64
    elif case == 'wrong_after':
        row['expected_after_sha256'] = '0' * 64
    elif case == 'missing':
        row['edits'][0]['old'] = 'absent'
    elif case == 'ambiguous':
        row['edits'][0]['old'] = 'padding'
    elif case == 'empty_old':
        row['edits'][0]['old'] = ''
    elif case == 'nonstring':
        row['edits'][0]['new'] = []
    elif case == 'extra_key':
        row['edits'][0]['regex'] = True
    elif case == 'too_many':
        row['edits'] *= 9
    elif case == 'long_literal':
        row['edits'][0]['new'] = 'a' * (MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS + 1)
    elif case == 'whole_content':
        row['after_content'] = 'forbidden'
    elif case == 'duplicate_path':
        arguments['changes'].append(dict(row))
    elif case == 'traversal':
        row['path'] = '../src/app.py'
    elif case == 'outside_scope':
        (repository / 'private.txt').write_bytes(source)
        row['path'] = 'private.txt'
    elif case == 'total_input':
        source = b'a' * 4096
        (repository / 'src/app.py').write_bytes(source)
        arguments['expected_base_tree_sha256'] = assembler.inspect_base().tree_sha256
        row['expected_before_sha256'] = _sha(source)
        row['edits'] = [{'old': chr(97 + i) * 4096, 'new': chr(98 + i) * 4096} for i in range(5)]
    with pytest.raises((ValueError, TypeError, SelfBuildWorkspaceError)):
        preparer.prepare_plan(context, arguments)
    assert (repository / 'src/app.py').read_bytes() == source
    assert not tuple(assembler.candidate_root.iterdir())


def test_direct_plan_validation_preserves_whole_file_limit(tmp_path: Path):
    _, assembler, preparer, _, _, arguments, *_ = _fixture(tmp_path)
    row = arguments['changes'][0]
    row['after_content'] = 'x' * (MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS + 1)
    row['expected_after_sha256'] = _sha(row['after_content'].encode())
    with pytest.raises(ValueError):
        preparer.validate_plan_arguments(arguments)
    assert not tuple(assembler.candidate_root.iterdir())


@pytest.mark.parametrize('extra_ascii_bytes', [768, 769])
def test_plan_input_budget_counts_utf8_bytes_across_patch_and_whole_content(tmp_path: Path, extra_ascii_bytes: int):
    source = ('😀' * 4000).encode()
    repository, assembler, preparer, context, arguments, _ = _patch_fixture(tmp_path, source)
    # One edit supplies 32,000 UTF-8 bytes despite only 8,000 characters.
    arguments['changes'][0]['edits'] = [{'old': '😀' * 4000, 'new': '😁' * 4000}]
    added = 'q' * extra_ascii_bytes
    arguments['changes'].append({'path':'src/added.txt','action':'add','after_content':added,'expected_after_sha256':_sha(added.encode())})
    assert 32000 + extra_ascii_bytes in (32768, 32769)
    if extra_ascii_bytes == 769:
        with pytest.raises(ValueError):
            preparer.prepare_plan(context, arguments)
        assert not tuple(assembler.candidate_root.iterdir())
    else:
        prepared = preparer.prepare_plan(context, arguments)
        assert prepared['source_repository_unchanged'] is True
    assert (repository / 'src/app.py').read_bytes() == source


@pytest.mark.parametrize('link_directory', [False, True])
def test_patch_source_reader_rejects_link_components(tmp_path: Path, link_directory: bool):
    from agent_rocko.self_build_workspace import SelfBuildWorkspaceError

    repository, assembler, _, _, _, source = _patch_fixture(tmp_path)
    target = repository / ('src' if link_directory else 'src/app.py')
    link = repository / ('src/alias-dir' if link_directory else 'src/alias.py')
    try:
        link.symlink_to(target, target_is_directory=link_directory)
    except OSError as exc:
        pytest.skip(f'Symlink creation is unavailable: {exc}')
    relative = 'src/alias-dir/app.py' if link_directory else 'src/alias.py'
    with pytest.raises(SelfBuildWorkspaceError):
        assembler.read_source_file(relative, expected_sha256=_sha(source))


def test_patch_source_reader_rejects_oversize_and_stale_file(tmp_path: Path):
    from agent_rocko.self_build_workspace import SelfBuildWorkspaceError

    repository, assembler, _, _, _, source = _patch_fixture(tmp_path)
    assert assembler.read_source_file('src/app.py', expected_sha256=_sha(source)) == source
    with pytest.raises(SelfBuildWorkspaceError):
        assembler.read_source_file('src/app.py', expected_sha256='0' * 64)
    large = b'x' * (assembler.policy.max_file_bytes + 1)
    (repository / 'src/app.py').write_bytes(large)
    with pytest.raises(SelfBuildWorkspaceError):
        assembler.read_source_file('src/app.py', expected_sha256=_sha(large))


def _qualified_candidate(compiled, outcome):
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
            "provenance_ids": ["mediated-plan-receipt"],
        }
    )
    evidence_id = "qualification-" + outcome.sha256()[:32]
    evaluation = record_candidate_evaluation(
        qualification,
        {
            "schema_version": 1,
            "evaluation_id": "evaluation-mediated-plan",
            "candidate_id": compiled.build.candidate_id,
            "evaluator_id": "independent-evaluator",
            "passed": outcome.accepted,
            "case_ids": [item.check_id for item in outcome.check_results],
            "evidence_ids": [evidence_id],
            "observed_at_ms": outcome.completed_at_ns // 1_000_000,
        },
        expected_revision=0,
    ).qualification
    return record_candidate_review(
        evaluation,
        {
            "schema_version": 1,
            "review_id": "review-mediated-plan",
            "candidate_id": compiled.build.candidate_id,
            "reviewer_id": "independent-reviewer",
            "verdict": "approved",
            "evidence_ids": [evidence_id],
            "observed_at_ms": outcome.completed_at_ns // 1_000_000 + 1,
        },
        expected_revision=1,
    ).qualification


def test_multi_file_plan_is_independently_qualified_reviewed_and_promoted(
    tmp_path: Path,
):
    (
        repository,
        assembler,
        preparer,
        templates,
        context,
        arguments,
        old_app,
        old_test,
        new_app,
        new_test,
    ) = _fixture(tmp_path)
    prepared = preparer.prepare_plan(context, arguments)
    now_ns = time.time_ns()
    requests = {
        check_id: _request(check_id, context.operation_id, now_ns)
        for check_id in ("check-static", "check-unit")
    }
    compiled = IndependentMediatedSelfBuildPlanCompiler(
        assembler,
        templates,
        requests,
    ).compile(prepared)

    assert prepared["change_count"] == 2
    assert prepared["qualification_execution_performed"] is False
    assert prepared["review_performed"] is False
    assert prepared["promotion_performed"] is False
    assert (repository / "src/app.py").read_bytes() == old_app
    assert (repository / "tests/test_app.py").read_bytes() == old_test
    assert compiled.graph.items[1].dependency_workload_ids == (
        requests["check-static"].workload_id,
    )

    broker = GlobalResourceBroker(
        tmp_path / "broker.sqlite3",
        ResourceBudget(
            ResourceVector(2_000, 256 * 1024 * 1024, 8, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
        ),
    )
    executor = SelfBuildQualificationExecutor(
        assembler,
        ResourceGovernedNativeProcessRunner(broker, tmp_path / "native-logs"),
        executable_paths={"python": Path(sys.executable).resolve(strict=True)},
        max_parallel=2,
    )
    outcome = executor.run(
        compiled.plan,
        compiled.build,
        compiled.graph,
        compiled.specs_by_workload_id,
        started_at_ns=time.time_ns(),
    )
    assert outcome.accepted
    assert {item.executor_id for item in outcome.check_results} == {
        "evaluator-static",
        "evaluator-unit",
    }
    qualification = _qualified_candidate(compiled, outcome)
    assert qualification.status == "qualified"
    assert qualification.delta.proposer_id not in {
        qualification.evaluations[0].evaluator_id,
        qualification.review.reviewer_id,
    }

    resumer = _Resumer()
    runtime = _RuntimeController()
    driver = ManagedReleaseDriver(tmp_path / "releases", assembler)
    guardian = SelfBuildPromotionGuardian(
        tmp_path / "guardian-state",
        release_driver=driver,
        health_probes={
            "health-app": FileHashHealthProbe(
                "health-app", "health-verifier", "src/app.py", _sha(new_app)
            ),
            "health-test": FileHashHealthProbe(
                "health-test", "health-verifier", "tests/test_app.py", _sha(new_test)
            ),
        },
        operation_resumer=resumer,
        runtime_controller=runtime,
    )
    request = SelfBuildPromotionRequest(
        1,
        "promotion-mediated-plan",
        "independent-guardian",
        context.operation_id,
        "checkpoint-mediated-plan",
        None,
        compiled.build,
        qualification,
        outcome.check_results,
        ("health-app", "health-test"),
        (),
        time.time_ns(),
    )
    promoted = guardian.promote(request, observed_at_ns=time.time_ns())

    assert promoted["phase"] == "completed"
    assert driver.active_build_id() == compiled.build.build_id
    assert (driver.active_root / "src/app.py").read_bytes() == new_app
    assert (driver.active_root / "tests/test_app.py").read_bytes() == new_test
    assert (repository / "src/app.py").read_bytes() == old_app
    assert (repository / "tests/test_app.py").read_bytes() == old_test
    assert resumer.calls == [
        (
            context.operation_id,
            "checkpoint-mediated-plan",
            "promotion-mediated-plan",
        )
    ]


@pytest.mark.parametrize(
    ("mutate", "message"),
    (
        (
            lambda value: value["qualification_plan"][0].__setitem__(
                "spec", {**value["qualification_plan"][0]["spec"], "arguments": ["-V"]}
            ),
            "plan hash differs",
        ),
        (
            lambda value: value.__setitem__("promotion_performed", True),
            "authority beyond candidate preparation",
        ),
        (
            lambda value: value.__setitem__("build_sha256", "0" * 64),
            "identities differ",
        ),
    ),
)
def test_independent_compiler_rejects_tampered_provider_results(
    tmp_path: Path, mutate, message: str
):
    _, assembler, preparer, templates, context, arguments, *_ = _fixture(tmp_path)
    prepared = preparer.prepare_plan(context, arguments)
    mutate(prepared)
    now_ns = time.time_ns()
    compiler = IndependentMediatedSelfBuildPlanCompiler(
        assembler,
        templates,
        {
            check_id: _request(check_id, context.operation_id, now_ns)
            for check_id in ("check-static", "check-unit")
        },
    )
    with pytest.raises(MediatedSelfBuildPlanError, match=message):
        compiler.compile(prepared)


def test_plan_rejects_duplicate_paths_cycles_unknown_templates_and_base_drift(
    tmp_path: Path,
):
    repository, assembler, preparer, _, context, arguments, *_ = _fixture(tmp_path)
    duplicate = {
        **arguments,
        "changes": [arguments["changes"][0], arguments["changes"][0]],
    }
    with pytest.raises(ValueError, match="unique paths"):
        preparer.prepare_plan(context, duplicate)

    cyclic = {
        **arguments,
        "qualification_checks": [
            {
                **arguments["qualification_checks"][0],
                "depends_on_check_ids": ["check-unit"],
            },
            arguments["qualification_checks"][1],
        ],
    }
    with pytest.raises(ValueError, match="cycle"):
        preparer.prepare_plan(context, cyclic)

    unknown = {
        **arguments,
        "qualification_checks": [
            {**arguments["qualification_checks"][0], "template_id": "unknown"},
            arguments["qualification_checks"][1],
        ],
    }
    with pytest.raises(ValueError, match="independent template"):
        preparer.prepare_plan(context, unknown)

    (repository / "src/app.py").write_bytes(b'drift = True\n')
    with pytest.raises(ValueError, match="base tree changed"):
        preparer.prepare_plan(context, arguments)
    assert not tuple(assembler.candidate_root.iterdir())
