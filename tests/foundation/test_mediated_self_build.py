from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from agent_rocko.mediated_self_build import MediatedSelfBuildCandidatePreparer
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.self_build_workspace import (
    SelfBuildEffectPolicy,
    SelfBuildSbom,
    SelfBuildWorkspaceAssembler,
)


def _fixture(tmp_path: Path):
    repository = tmp_path / "repository"
    repository.mkdir()
    source = b"base\n"
    (repository / "sample.txt").write_bytes(source)
    assembler = SelfBuildWorkspaceAssembler(
        repository,
        tmp_path / "state",
        policy=SelfBuildEffectPolicy(
            1,
            "policy-mediated-self-build-negative",
            ("sample.txt",),
            ("artifact.write", "candidate.read", "candidate.write"),
            (),
            False,
            10,
            100_000,
            20_000,
        ),
    )
    preparer = MediatedSelfBuildCandidatePreparer(
        assembler,
        "capsule-worker",
        "build-base",
        "a" * 64,
        SelfBuildSbom(1, "sbom-negative", "b" * 64, ()),
        ("check-unit",),
    )
    context = MediatedToolContext(
        repository.resolve(),
        "operation-self-build",
        "workload-self-build",
        "invocation-self-build",
        "lease-self-build",
        1,
        1,
    )
    return repository, source, assembler, preparer, context


def test_incoherent_change_shapes_fail_before_candidate_assembly(tmp_path: Path):
    repository, source, assembler, preparer, context = _fixture(tmp_path)
    base = assembler.inspect_base().tree_sha256
    replacement = "replacement\n"
    before = hashlib.sha256(source).hexdigest()
    after = hashlib.sha256(replacement.encode()).hexdigest()

    invalid = (
        {
            "path": "sample.txt",
            "action": "replace",
            "expected_base_tree_sha256": base,
            "expected_before_sha256": before,
            "expected_after_sha256": "0" * 64,
            "after_content": replacement,
        },
        {
            "path": "new.txt",
            "action": "add",
            "expected_base_tree_sha256": base,
            "expected_before_sha256": before,
            "expected_after_sha256": after,
            "after_content": replacement,
        },
        {
            "path": "sample.txt",
            "action": "delete",
            "expected_base_tree_sha256": base,
            "expected_before_sha256": before,
            "expected_after_sha256": after,
            "after_content": replacement,
        },
    )
    for arguments in invalid:
        with pytest.raises(ValueError):
            preparer(context, arguments)

    assert (repository / "sample.txt").read_bytes() == source
    assert not tuple(assembler.candidate_root.iterdir())


def test_base_drift_and_workspace_mismatch_fail_closed(tmp_path: Path):
    repository, source, assembler, preparer, context = _fixture(tmp_path)
    reviewed_base = assembler.inspect_base().tree_sha256
    replacement = "replacement\n"
    arguments = {
        "path": "sample.txt",
        "action": "replace",
        "expected_base_tree_sha256": reviewed_base,
        "expected_before_sha256": hashlib.sha256(source).hexdigest(),
        "expected_after_sha256": hashlib.sha256(replacement.encode()).hexdigest(),
        "after_content": replacement,
    }

    other = tmp_path / "other"
    other.mkdir()
    wrong_context = MediatedToolContext(
        other.resolve(),
        context.operation_id,
        context.workload_id,
        context.invocation_id,
        context.lease_id,
        context.fencing_token,
        context.started_at_ns,
    )
    with pytest.raises(ValueError, match="workspace differs"):
        preparer(wrong_context, arguments)

    (repository / "sample.txt").write_bytes(b"drifted\n")
    with pytest.raises(ValueError, match="base tree changed"):
        preparer(context, arguments)
    assert not tuple(assembler.candidate_root.iterdir())
