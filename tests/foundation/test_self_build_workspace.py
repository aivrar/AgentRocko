from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.implementation_graph import (
    CapabilityImplementationRecord,
    ImplementationGraphIndex,
)
from agent_rocko.self_build_workspace import (
    SELF_BUILD_SCHEMA_VERSION,
    SelfBuildCandidatePlan,
    SelfBuildEffectPolicy,
    SelfBuildFileChange,
    SelfBuildSbom,
    SelfBuildSbomComponent,
    SelfBuildWorkspaceAssembler,
    SelfBuildWorkspaceConflict,
    SelfBuildWorkspaceIntegrityError,
    assess_capability_gap,
)
from agent_rocko.operation_debug_log import OperationDebugLog


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


@pytest.mark.parametrize('invalid_opened_file', ['identity', 'kind'])
def test_source_reader_checks_opened_file_and_closes_descriptor(tmp_path, monkeypatch, invalid_opened_file):
    import os
    import stat
    from types import SimpleNamespace
    from agent_rocko.self_build_workspace import SelfBuildWorkspaceError

    repository = _repository(tmp_path)
    assembler = SelfBuildWorkspaceAssembler(repository, tmp_path / 'state', policy=_policy())
    target = repository / 'src/app/main.py'
    expected = _sha(target.read_bytes())
    original = os.fstat
    checked = []

    def invalid_status(descriptor):
        observed = original(descriptor)
        if observed.st_ino != target.stat().st_ino:
            return observed
        checked.append(descriptor)
        return SimpleNamespace(
            st_dev=observed.st_dev,
            st_ino=observed.st_ino + (1 if invalid_opened_file == 'identity' else 0),
            st_mode=stat.S_IFIFO if invalid_opened_file == 'kind' else observed.st_mode,
            st_size=observed.st_size,
        )

    monkeypatch.setattr(os, 'fstat', invalid_status)
    with pytest.raises(SelfBuildWorkspaceError):
        assembler.read_source_file('src/app/main.py', expected_sha256=expected)
    assert checked
    for descriptor in checked:
        with pytest.raises(OSError):
            original(descriptor)


def _repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    (root / "src/app").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "linux").mkdir()
    (root / "src/app/main.py").write_bytes(b"VALUE = 'old'\n")
    (root / "src/app/remove.py").write_bytes(b"REMOVE = True\n")
    (root / "tests/test_main.py").write_bytes(b"def test_old():\n    assert True\n")
    (root / "pyproject.toml").write_bytes(b"[project]\nname='fixture'\n")
    (root / "linux/rootfs.tar.gz").write_bytes(b"must-not-copy")
    (root / ".env").write_bytes(b"TOKEN=must-not-copy")
    return root


def _policy() -> SelfBuildEffectPolicy:
    return SelfBuildEffectPolicy(
        SELF_BUILD_SCHEMA_VERSION,
        "policy-self-build",
        ("pyproject.toml", "src", "tests"),
        ("artifact.write", "candidate.read", "candidate.write"),
        (),
        False,
        100,
        1_000_000,
        100_000,
    )


def test_distribution_assets_are_outside_self_build_source(tmp_path: Path):
    repository = _repository(tmp_path)
    excluded = (
        "config/product/browser-runtime/chromium-headless-shell.tar.gz",
        "config/product/component-pack-assets/voices.npy",
        "config/product/native-artifacts/fluidsynth.tar.gz",
        "config/product/python-wheels/package.whl",
        "engines/comfy/upstream/comfy/text_encoders/llama_tokenizer/tokenizer.json",
        "engines/comfy/upstream/comfy/text_encoders/qwen35_tokenizer/vocab.json",
    )
    for relative in excluded:
        target = repository / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * 100_001)
    (repository / "config/product/components.json").write_text("{}")
    (repository / "engines/comfy/upstream/README.md").write_text("source")
    assembler = SelfBuildWorkspaceAssembler(
        repository,
        tmp_path / "state",
        policy=replace(_policy(), source_paths=("src", "config", "engines")),
    )

    snapshot = assembler.inspect_base()
    paths = {path for path, _size, _digest in snapshot.files}
    assert "config/product/components.json" in paths
    assert "engines/comfy/upstream/README.md" in paths
    assert not paths.intersection(excluded)
    for relative in excluded:
        with pytest.raises(ValueError, match="outside the self-build source policy"):
            assembler.read_source_file(relative, expected_sha256="a" * 64)

    (repository / "src/app/too-large.py").write_bytes(b"x" * 100_001)
    with pytest.raises(SelfBuildWorkspaceIntegrityError, match="source file exceeds its limit"):
        assembler.inspect_base()


def _sbom(lock_sha256: str) -> SelfBuildSbom:
    return SelfBuildSbom(
        1,
        "sbom-candidate-1",
        lock_sha256,
        (SelfBuildSbomComponent("python", "3.14.7", "d" * 64, "PSF-2.0"),),
    )


def _plan(
    assembler: SelfBuildWorkspaceAssembler,
    *,
    replacement: bytes = b"VALUE = 'new'\n",
):
    base = assembler.inspect_base()
    added = b"FEATURE = 'bounded'\n"
    lock_sha256 = "c" * 64
    plan = SelfBuildCandidatePlan(
        1,
        "candidate-1",
        "operation-self-build-1",
        "rocko",
        "build-base-1",
        base.tree_sha256,
        assembler.policy.sha256(),
        "a" * 64,
        lock_sha256,
        (
            SelfBuildFileChange(
                "replace",
                "src/app/main.py",
                _sha(b"VALUE = 'old'\n"),
                _sha(replacement),
                len(replacement),
            ),
            SelfBuildFileChange(
                "delete",
                "src/app/remove.py",
                _sha(b"REMOVE = True\n"),
                None,
                0,
            ),
            SelfBuildFileChange(
                "add",
                "src/app/feature.py",
                None,
                _sha(added),
                len(added),
            ),
        ),
        ("check-import", "check-tests"),
        1_000_000_000,
    )
    return plan, replacement, added, lock_sha256


def test_candidate_is_assembled_outside_source_and_sealed_by_tree_hash(
    tmp_path: Path,
):
    repository = _repository(tmp_path)
    assembler = SelfBuildWorkspaceAssembler(
        repository, tmp_path / "state", policy=_policy()
    )
    plan, replacement, added, lock_sha256 = _plan(assembler)
    base_before = assembler.inspect_base()
    build = assembler.assemble_and_seal(
        plan,
        content_by_path={
            "src/app/main.py": replacement,
            "src/app/feature.py": added,
        },
        sbom=_sbom(lock_sha256),
        sealed_at_ns=2_000_000_000,
    )

    immutable = Path(build.immutable_path)
    assert immutable.parent == assembler.build_root
    assert (immutable / "src/app/main.py").read_bytes() == replacement
    assert (immutable / "src/app/feature.py").read_bytes() == added
    assert not (immutable / "src/app/remove.py").exists()
    assert not (immutable / "linux").exists()
    assert not (immutable / ".env").exists()
    assert (repository / "src/app/main.py").read_bytes() == b"VALUE = 'old'\n"
    assert (repository / "src/app/remove.py").is_file()
    assert assembler.inspect_base() == base_before
    assert assembler.verify_build(build) == build.tree
    assert build.build_id == "build-" + build.tree.tree_sha256[:32]
    assert build.dependency_lock_sha256 == lock_sha256

    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts/product/self-build.schema.json"
        ).read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    for value in (
        assembler.policy.as_dict(),
        plan.as_dict(),
        _sbom(lock_sha256).as_dict(),
        build.as_dict(),
    ):
        validator.validate(value)

    replay = assembler.assemble_and_seal(
        plan,
        content_by_path={
            "src/app/main.py": replacement,
            "src/app/feature.py": added,
        },
        sbom=_sbom(lock_sha256),
        sealed_at_ns=9_000_000_000,
    )
    assert replay == build
    assert assembler.load_candidate(plan.candidate_id) == build


def test_changed_base_wrong_content_and_candidate_identity_fail_closed(
    tmp_path: Path,
):
    repository = _repository(tmp_path)
    assembler = SelfBuildWorkspaceAssembler(
        repository, tmp_path / "state", policy=_policy()
    )
    plan, replacement, added, lock_sha256 = _plan(assembler)
    (repository / "src/app/main.py").write_bytes(b"unreviewed change\n")
    with pytest.raises(SelfBuildWorkspaceConflict, match="base tree changed"):
        assembler.assemble_and_seal(
            plan,
            content_by_path={
                "src/app/main.py": replacement,
                "src/app/feature.py": added,
            },
            sbom=_sbom(lock_sha256),
            sealed_at_ns=2_000_000_000,
        )

    repository = _repository(tmp_path / "second")
    assembler = SelfBuildWorkspaceAssembler(
        repository, tmp_path / "second-state", policy=_policy()
    )
    plan, replacement, added, lock_sha256 = _plan(assembler)
    with pytest.raises(SelfBuildWorkspaceIntegrityError, match="after content"):
        assembler.assemble_and_seal(
            plan,
            content_by_path={
                "src/app/main.py": b"wrong bytes",
                "src/app/feature.py": added,
            },
            sbom=_sbom(lock_sha256),
            sealed_at_ns=2_000_000_000,
        )


def test_path_policy_rejects_escape_overlap_runtime_and_secret_paths():
    for path in ("../outside.py", "linux/rootfs.tar.gz", ".env", "src\\bad.py"):
        with pytest.raises(ValueError):
            SelfBuildEffectPolicy(
                1,
                "policy",
                (path,),
                ("candidate.read",),
                (),
                False,
                10,
                1_000,
                100,
            )
    with pytest.raises(ValueError, match="overlapping"):
        SelfBuildEffectPolicy(
            1,
            "policy",
            ("src", "src/app"),
            ("candidate.read",),
            (),
            False,
            10,
            1_000,
            100,
        )


def _published_status(graph, monkeypatch, capability_ids=()):
    state = {
        "status": "current",
        "source_revision": "fixture-source-revision",
        "reconciled_generation": graph.verify()["generation"],
        "capability_ids": frozenset(capability_ids),
    }
    monkeypatch.setattr(graph, "self_build_source_state", lambda _generation: state, raising=False)


def _assess(graph, capability_id="capability.existing"):
    return assess_capability_gap(
        graph,
        assessment_id="assessment-capability",
        requested_capability_id=capability_id,
        requirement_ids=("requirement.tests",),
        evidence_sha256=("a" * 64,),
        assessed_at_ns=3,
    )


def test_missing_index_cannot_establish_a_gap():
    from agent_rocko.self_build_workspace import self_build_index_problem
    result = _assess(None)
    assert result.observed_status == "unknown" and not result.gap_present
    assert result.implementation_generation == 0 and result.source_revision is None
    assert result.unknown_reason == self_build_index_problem(None) == "index_failed"
    assert "Refresh" in result.as_dict()["guidance"]


def test_empty_index_cannot_establish_a_gap(tmp_path: Path):
    graph = ImplementationGraphIndex(_repository(tmp_path), tmp_path / "implementation.sqlite3")
    result = _assess(graph)
    assert result.observed_status == "unknown"
    assert result.unknown_reason == "index_empty"
    assert result.gap_present is False


@pytest.fixture
def indexed_capability(tmp_path: Path):
    repository = _repository(tmp_path)
    graph = ImplementationGraphIndex(repository, tmp_path / "implementation.sqlite3")
    graph.refresh()
    record = CapabilityImplementationRecord(
        1,
        "capability.existing",
        "Existing",
        "implemented",
        "rocko",
        "build-1",
        (),
        (),
        ("src/app/main.py",),
        (),
        (),
        ("tests/test_main.py",),
        (),
        ("b" * 64,),
        0,
        2,
    )
    graph.register_capability(record, expected_revision=None)
    return graph


def test_indexed_capability_whose_source_changed_is_unknown(indexed_capability):
    (indexed_capability.workspace_root / "src/app/main.py").write_text("VALUE = 'updated'\n")
    result = _assess(indexed_capability)
    assert result.observed_status == "unknown"
    assert result.unknown_reason == "index_behind"
    assert result.gap_present is False


def test_refresh_without_reconciliation_cannot_reuse_old_capability_record(indexed_capability, monkeypatch):
    _published_status(indexed_capability, monkeypatch, ("capability.existing",))
    indexed_capability.refresh()
    result = _assess(indexed_capability)
    assert result.observed_status == "unknown"
    assert result.unknown_reason == "not_reconciled"
    assert result.gap_present is False


def test_current_reconciliation_reports_catalog_status_without_claiming_requirements(indexed_capability, monkeypatch):
    _published_status(indexed_capability, monkeypatch, ("capability.existing",))
    existing = _assess(indexed_capability)
    assert existing.observed_status == "implemented"
    assert existing.gap_present is False
    assert existing.relevant_file_paths == ("src/app/main.py",)
    assert existing.as_dict()["source_revision"] == "fixture-source-revision"
    assert existing.as_dict()["requirements_verified"] is False

    missing = _assess(indexed_capability, "capability.new-feature")
    assert missing.observed_status == "absent"
    assert missing.gap_present is True


def test_empty_index_blocks_author_before_the_job_starts(tmp_path, monkeypatch):
    from agent_rocko import cli_job_fabric

    graph = ImplementationGraphIndex(_repository(tmp_path), tmp_path / "implementation.sqlite3")

    def start_job(*args, **kwargs):
        pytest.fail("Author work started before the implementation index was ready")

    monkeypatch.setattr(cli_job_fabric, "_author_job", start_job)
    monkeypatch.setattr(cli_job_fabric, "cli_route_executor", lambda executor: executor)
    cli = SimpleNamespace(owner=SimpleNamespace(root=tmp_path / "cli"),
                          adapter=SimpleNamespace(provider_name="fixture"))
    with pytest.raises(cli_job_fabric.OwnToolsError, match="Refresh the implementation index"):
        cli_job_fabric.run_self_build_author(
            SimpleNamespace(implementation_graph=graph), executor=cli, capsule_id="author",
            spec={"workload_id": "author-work"}, request=None, prompt="Update the existing capability.",
            job_context=None,
        )


def test_change_outside_declared_source_scope_is_rejected(tmp_path: Path):
    repository = _repository(tmp_path)
    assembler = SelfBuildWorkspaceAssembler(
        repository, tmp_path / "state", policy=_policy()
    )
    base = assembler.inspect_base()
    content = b"not allowed\n"
    plan = SelfBuildCandidatePlan(
        1,
        "candidate-outside",
        "operation-outside",
        "rocko",
        "build-base",
        base.tree_sha256,
        assembler.policy.sha256(),
        "a" * 64,
        "c" * 64,
        (
            SelfBuildFileChange(
                "add", "docs/outside.md", None, _sha(content), len(content)
            ),
        ),
        ("check-scope",),
        1,
    )
    with pytest.raises(SelfBuildWorkspaceConflict, match="outside declared"):
        assembler.assemble_and_seal(
            plan,
            content_by_path={"docs/outside.md": content},
            sbom=_sbom("c" * 64),
            sealed_at_ns=2,
        )


def test_opaque_candidate_id_cannot_become_a_filesystem_path(tmp_path: Path):
    repository = _repository(tmp_path)
    log = OperationDebugLog(tmp_path / "logs")
    assembler = SelfBuildWorkspaceAssembler(
        repository, tmp_path / "state", policy=_policy(), operation_log=log
    )
    base = assembler.inspect_base()
    content = b""
    plan = SelfBuildCandidatePlan(
        1,
        "candidate/a/../../opaque",
        "operation-safe-path",
        "rocko",
        "build-base",
        base.tree_sha256,
        assembler.policy.sha256(),
        "a" * 64,
        "c" * 64,
        (SelfBuildFileChange("add", "src/app/empty.py", None, _sha(content), 0),),
        ("check-empty",),
        1,
    )
    build = assembler.assemble_and_seal(
        plan,
        content_by_path={"src/app/empty.py": content},
        sbom=_sbom("c" * 64),
        sealed_at_ns=2,
    )
    assert (Path(build.immutable_path) / "src/app/empty.py").read_bytes() == b""
    candidate_directories = tuple(assembler.candidate_root.iterdir())
    assert len(candidate_directories) == 1
    assert candidate_directories[0].parent == assembler.candidate_root
    assert candidate_directories[0].name != plan.candidate_id
    assert log.tail(limit=10, event_type="self_build.candidate.assembly.completed")
