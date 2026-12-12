from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
    validate_optional_component_catalog,
)
from agent_rocko.rootfs_component_replacement import (
    RootfsComponentReplacementApproval,
    RootfsComponentReplacementAuthority,
    RootfsComponentReplacementConflict,
    RootfsComponentReplacementError,
    RootfsComponentReplacementStale,
    validate_rootfs_component_replacement_review,
)
from agent_rocko.shared_dependency_graph import (
    SharedPythonGraph,
)
import agent_rocko.rootfs_component_replacement as rootfs_component_replacement_module


ROOT = Path(__file__).resolve().parents[2]


def _authority(tmp_path: Path, active: dict[str, str]):
    state = OptionalComponentStateAuthority(tmp_path / "state")
    journal_root = tmp_path / "rootfs-requests"
    authority = RootfsComponentReplacementAuthority(
        state,
        shared_python_graph=SharedPythonGraph(),
        active_build_id_provider=lambda: active["build_id"],
        journal_root=journal_root,
        repository_root=ROOT,
    )
    return state, authority, journal_root, ROOT


def _review(authority: RootfsComponentReplacementAuthority, **overrides):
    values = {
        "component_ids": ["inference.vllm"],
        "expected_active_build_id": "build-current",
        "operation_id": "operation-rootfs-vllm",
        "confirmed": True,
        "created_at_ns": 10,
    }
    values.update(overrides)
    component_ids = values.pop("component_ids")
    return authority.review(component_ids, **values)


def _approval(review: dict, **overrides):
    values = {
        "approval_id": "approval-rootfs-vllm",
        "review_sha256": review["review_sha256"],
        "approved_by": "user",
        "granted_at_ns": 11,
        "expires_at_ns": 100,
    }
    values.update(overrides)
    return RootfsComponentReplacementApproval(**values)


def test_current_vllm_selection_requires_acceleration_and_narrow_runtime_root(
    tmp_path: Path,
):
    _state, authority, journal_root, _repository = _authority(
        tmp_path, {"build_id": "build-current"}
    )
    reviewed = _review(authority)
    assert reviewed["shared_python"]["selected_group_ids"] == [
        "python.accelerated-inference",
        "python.vllm-runtime",
    ]
    assert reviewed["components"][0]["runtime_root_group_id"] == ("python.vllm-runtime")
    assert reviewed["selection_ready"] is True
    assert not journal_root.exists()

    catalog = copy.deepcopy(load_optional_component_catalog())
    vllm = next(
        item for item in catalog["components"] if item["id"] == "inference.vllm"
    )
    vllm["shared_dependency_groups"] = ["python.accelerated-inference"]
    state = OptionalComponentStateAuthority(
        tmp_path / "incomplete-state",
        catalog=validate_optional_component_catalog(catalog),
    )
    incomplete = RootfsComponentReplacementAuthority(
        state,
        shared_python_graph=SharedPythonGraph(),
        active_build_id_provider=lambda: "build-current",
        journal_root=tmp_path / "incomplete-requests",
        repository_root=ROOT,
    )
    with pytest.raises(RootfsComponentReplacementError, match="not represented"):
        _review(incomplete)


def test_empty_selection_is_an_exact_lean_projection_with_constraints_only(
    tmp_path: Path,
):
    _state, authority, journal_root, _repository = _authority(
        tmp_path, {"build_id": "build-current"}
    )
    reviewed = _review(
        authority,
        component_ids=[],
        operation_id="operation-rootfs-lean",
    )

    assert reviewed["selected_component_ids"] == []
    assert reviewed["resolved_component_ids"] == []
    assert reviewed["components"] == []
    assert reviewed["shared_python"]["selected_group_ids"] == []
    assert [
        item["owner_id"]
        for item in reviewed["shared_python"]["exact_lock_hashes"]
    ] == ["shared-python.constraints"]
    assert reviewed["selection_ready"] is True
    assert reviewed["confirmation"] == {
        "required": False,
        "expensive_components": [],
        "confirmed": True,
    }
    prepared = authority.prepare(reviewed, _approval(reviewed), observed_at_ns=12)
    assert prepared["request"]["shared_python_group_ids"] == []
    assert prepared["request"]["resolved_component_ids"] == []
    assert list(journal_root.glob("*.json"))


def test_review_binds_exact_selection_state_graph_locks_and_has_no_effect(
    tmp_path: Path,
):
    _state, authority, journal_root, _repository = _authority(
        tmp_path, {"build_id": "build-current"}
    )

    unconfirmed = _review(authority, confirmed=False)
    reviewed = _review(authority)

    assert not journal_root.exists()
    assert unconfirmed["confirmation"]["required"] is True
    assert unconfirmed["selection_ready"] is False
    assert reviewed == validate_rootfs_component_replacement_review(reviewed)
    assert (
        reviewed["catalog_fingerprint"] == authority.state_authority.catalog_fingerprint
    )
    assert reviewed["state_revision"] == 0
    assert reviewed["state_change_token"].startswith("components:sha256:")
    assert reviewed["selected_component_ids"] == ["inference.vllm"]
    assert reviewed["resolved_component_ids"] == ["inference.vllm"]
    assert reviewed["shared_python"]["selected_group_ids"] == [
        "python.accelerated-inference",
        "python.vllm-runtime",
    ]
    assert reviewed["shared_python"]["plan_digest"].startswith("sha256:")
    assert {
        item["owner_id"] for item in reviewed["shared_python"]["exact_lock_hashes"]
    } == {
        "shared-python.constraints",
        "python.accelerated-inference",
        "python.vllm-runtime",
    }
    assert reviewed["components"][0]["runtime_root_group_id"] == "python.vllm-runtime"
    assert reviewed["components"][0]["runtime_root_requirement"] == "vllm==0.31.0"
    assert reviewed["selection_ready"] is True
    assert reviewed["approval_required"] is True
    assert reviewed["executes_commands"] is False
    assert reviewed["live_python_mutation"] is False
    assert reviewed["virtual_environment_created"] is False
    assert reviewed["portable_envelope_built"] is False
    assert reviewed["promotion_performed"] is False


def test_prepare_requires_exact_approval_and_is_durable_exact_replay(
    tmp_path: Path,
):
    _state, authority, journal_root, _repository = _authority(
        tmp_path, {"build_id": "build-current"}
    )
    review = _review(authority)
    approval = _approval(review)

    wrong = _approval(review, review_sha256="0" * 64)
    with pytest.raises(RootfsComponentReplacementError, match="exact rootfs review"):
        authority.prepare(review, wrong, observed_at_ns=12)
    assert not journal_root.exists()

    first = authority.prepare(review, approval, observed_at_ns=12)
    second = authority.prepare(review, approval, observed_at_ns=13)

    assert first["replayed"] is False
    assert second["replayed"] is True
    assert first["request"] == second["request"]
    assert first["request_sha256"] == second["request_sha256"]
    assert first["request_id"] == first["request"]["request_id"]
    assert list(journal_root.glob("*.json"))
    assert str(tmp_path) not in json.dumps(first["request"], sort_keys=True)
    assert first["request"]["shared_python_group_ids"] == [
        "python.accelerated-inference",
        "python.vllm-runtime",
    ]
    assert first["executes_commands"] is False
    assert first["portable_envelope_built"] is False
    assert first["replacement_prepared"] is False
    assert first["promotion_performed"] is False


def test_prepare_rejects_tamper_stale_state_and_stale_active_build(
    tmp_path: Path,
):
    state, authority, _journal_root, _repository = _authority(
        tmp_path, {"build_id": "build-current"}
    )
    review = _review(authority)
    approval = _approval(review)

    tampered = copy.deepcopy(review)
    tampered["selected_component_ids"] = ["inference.vllm", "inference.vllm"]
    with pytest.raises(ValueError, match="duplicates"):
        authority.prepare(tampered, approval, observed_at_ns=12)

    state.record_component_state(
        "inference.vllm",
        status="installing",
        expected_revision=0,
        operation_id="operation-state-change",
    )
    with pytest.raises(RootfsComponentReplacementStale, match="changed"):
        authority.prepare(review, approval, observed_at_ns=12)

    active = {"build_id": "build-current"}
    _state, second, _journal_root, _repository = _authority(tmp_path / "active", active)
    active_review = _review(second)
    active["build_id"] = "build-other"
    with pytest.raises(RootfsComponentReplacementStale, match="active installed"):
        second.prepare(active_review, _approval(active_review), observed_at_ns=12)


def test_operation_identity_conflicts_with_a_different_review(
    tmp_path: Path,
):
    _state, authority, _journal_root, _repository = _authority(
        tmp_path, {"build_id": "build-current"}
    )
    first_review = _review(authority, created_at_ns=10)
    authority.prepare(first_review, _approval(first_review), observed_at_ns=12)

    second_review = _review(authority, created_at_ns=20)
    second_approval = _approval(
        second_review,
        approval_id="approval-rootfs-vllm-second",
        granted_at_ns=21,
        expires_at_ns=200,
    )
    with pytest.raises(RootfsComponentReplacementConflict, match="operation identity"):
        authority.prepare(second_review, second_approval, observed_at_ns=22)


def test_review_rejects_non_rootfs_pending_and_duplicate_selections(
    tmp_path: Path,
):
    _state, authority, _journal_root, _repository = _authority(
        tmp_path, {"build_id": "build-current"}
    )

    with pytest.raises(RootfsComponentReplacementError, match="rootfs lifecycle"):
        _review(authority, component_ids=["inference.llama-cpp.stock"])
    catalog = copy.deepcopy(load_optional_component_catalog())
    vllm = next(
        item for item in catalog["components"] if item["id"] == "inference.vllm"
    )
    vllm["target"]["qualification_status"] = "pending_ar_qualification"
    pending_state = OptionalComponentStateAuthority(
        tmp_path / "pending-state",
        catalog=validate_optional_component_catalog(catalog),
    )
    pending_journal_root = tmp_path / "pending-requests"
    pending_authority = RootfsComponentReplacementAuthority(
        pending_state,
        shared_python_graph=SharedPythonGraph(),
        active_build_id_provider=lambda: "build-current",
        journal_root=pending_journal_root,
        repository_root=ROOT,
    )
    assert not pending_journal_root.exists()
    with pytest.raises(RootfsComponentReplacementError, match="not qualified"):
        _review(pending_authority, component_ids=["inference.vllm"])
    assert not pending_journal_root.exists()
    with pytest.raises(ValueError, match="duplicates"):
        _review(authority, component_ids=["inference.vllm", "inference.vllm"])


def test_constructor_rejects_linked_repository_journal_root_and_journal_parent(
    tmp_path: Path, monkeypatch
):
    _state, authority, _journal_root, repository = _authority(
        tmp_path / "fixture", {"build_id": "build-current"}
    )
    monkeypatch.setattr(
        rootfs_component_replacement_module,
        "_is_link",
        lambda path: path == repository,
    )
    with pytest.raises(RootfsComponentReplacementError, match="link or junction"):
        RootfsComponentReplacementAuthority(
            authority.state_authority,
            shared_python_graph=authority.graph,
            active_build_id_provider=lambda: "build-current",
            journal_root=tmp_path / "journal-a",
            repository_root=repository,
        )

    journal_root = tmp_path / "journal-root"
    journal_root.mkdir()
    monkeypatch.setattr(
        rootfs_component_replacement_module,
        "_is_link",
        lambda path: path == journal_root,
    )
    with pytest.raises(RootfsComponentReplacementError, match="link or junction"):
        RootfsComponentReplacementAuthority(
            authority.state_authority,
            shared_python_graph=authority.graph,
            active_build_id_provider=lambda: "build-current",
            journal_root=journal_root,
            repository_root=repository,
        )

    journal_parent = tmp_path / "journal-parent"
    journal_parent.mkdir()
    monkeypatch.setattr(
        rootfs_component_replacement_module,
        "_is_link",
        lambda path: path == journal_parent,
    )
    with pytest.raises(RootfsComponentReplacementError, match="link or junction"):
        RootfsComponentReplacementAuthority(
            authority.state_authority,
            shared_python_graph=authority.graph,
            active_build_id_provider=lambda: "build-current",
            journal_root=journal_parent / "journal-b",
            repository_root=repository,
        )


def test_review_rejects_linked_lock_parent_and_leaf(tmp_path: Path, monkeypatch):
    _state, authority, _journal_root, repository = _authority(
        tmp_path / "parent", {"build_id": "build-current"}
    )
    packaging = repository / "packaging"
    monkeypatch.setattr(
        rootfs_component_replacement_module,
        "_is_link",
        lambda path: path == packaging,
    )
    with pytest.raises(RootfsComponentReplacementError, match="lock parent"):
        _review(authority)

    _state, second, _journal_root, repository = _authority(
        tmp_path / "leaf", {"build_id": "build-current"}
    )
    runtime_lock = repository / (
        "packaging/linux/requirements/qualified-vllm-runtime-cp314.lock"
    )
    monkeypatch.setattr(
        rootfs_component_replacement_module,
        "_is_link",
        lambda path: path == runtime_lock,
    )
    with pytest.raises(RootfsComponentReplacementError, match="lock is unavailable"):
        _review(second)
