"""Metadata adoption must never manufacture installs or erase desired roots."""

import copy
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    OptionalComponentStateConflictError,
    OptionalComponentStateError,
    load_optional_component_catalog,
)
from agent_rocko.rootfs_component_replacement import (
    RootfsComponentReplacementApproval,
    RootfsComponentReplacementAuthority,
    RootfsComponentReplacementConflict,
    RootfsComponentReplacementError,
    RootfsComponentReplacementStale,
)
from agent_rocko.shared_dependency_graph import SharedPythonGraph

ROOT = Path(__file__).resolve().parents[2]


def authority(state, journal):
    return RootfsComponentReplacementAuthority(
        state, shared_python_graph=SharedPythonGraph(),
        active_build_id_provider=lambda: "installed-test",
        journal_root=journal, repository_root=ROOT,
    )


def setup_transition(tmp_path):
    old = load_optional_component_catalog()
    prior = OptionalComponentStateAuthority(tmp_path / "state", catalog=old)
    component = next(row for row in old["components"] if row["id"] == "inference.vllm")
    prior.record_component_state(
        "inference.vllm", status="installed", expected_revision=0,
        installed_version=component["target"]["version"],
        installed_ref=component["target"]["ref"],
        shared_dependency_groups=component["shared_dependency_groups"],
        operation_id="prior-install",
    )
    updated = copy.deepcopy(old)
    unused = next(row for row in updated["components"] if row["id"] == "cli.grok")
    unused["description"] += " Reviewed catalog metadata."
    new_group = copy.deepcopy(updated["shared_dependency_groups"][0])
    new_group["id"] = "system.test-extra"
    updated["shared_dependency_groups"].append(new_group)
    current = OptionalComponentStateAuthority(prior.state_root, catalog=updated)
    manager = authority(current, tmp_path / "requests")
    return old, prior, current, manager


def review(manager, old):
    return manager.review_catalog_transition(
        old, expected_active_build_id="installed-test",
        operation_id="reviewed-catalog-adoption", created_at_ns=10,
    )


def approval(reviewed):
    return RootfsComponentReplacementApproval(
        approval_id="catalog-approval", review_sha256=reviewed["review_sha256"],
        approved_by="operator", granted_at_ns=11, expires_at_ns=100,
    )


def test_review_commit_preserves_rows_restart_and_exact_replay(tmp_path):
    old, prior, current, manager = setup_transition(tmp_path)
    original = prior.path.read_bytes()
    before = json.loads(original)
    reviewed = review(manager, old)
    assert prior.path.read_bytes() == original
    assert not manager.journal_root.exists()
    assert reviewed["transition"]["changes"]["components"]["changed_uninstalled"] == ["cli.grok"]
    assert reviewed["transition"]["changes"]["shared_dependency_groups"]["added"] == ["system.test-extra"]
    wrong = approval({"review_sha256": "0" * 64})
    with pytest.raises(RootfsComponentReplacementError, match="exact catalog"):
        manager.apply_catalog_transition(old, reviewed, wrong, observed_at_ns=12)
    assert prior.path.read_bytes() == original
    first = manager.apply_catalog_transition(old, reviewed, approval(reviewed), observed_at_ns=12)
    after = json.loads(current.path.read_bytes())
    assert first["replayed"] is False
    assert after["revision"] == before["revision"] + 1
    assert after["catalog_fingerprint"] == current.catalog_fingerprint
    for collection in ("components", "shared_dependency_groups"):
        assert after[collection] == before[collection]
    assert set(key for key in after if after[key] != before[key]) == {
        "revision", "catalog_fingerprint", "updated_at",
    }
    restarted = authority(OptionalComponentStateAuthority(prior.state_root, catalog=current.catalog), manager.journal_root)
    second = restarted.apply_catalog_transition(old, reviewed, approval(reviewed), observed_at_ns=13)
    assert second["replayed"] is True
    assert json.loads(current.path.read_bytes()) == after
    receipt = json.loads(next(manager.journal_root.glob("*.json")).read_bytes())
    assert receipt["review"] == reviewed
    assert receipt["state_commit"] == "not_asserted"


@pytest.mark.parametrize("writer", ["single", "transaction", "projection"])
def test_ordinary_writes_cannot_adopt_fingerprint(tmp_path, writer):
    _old, prior, current, _manager = setup_transition(tmp_path)
    original = prior.path.read_bytes()
    with pytest.raises(OptionalComponentStateError, match="reviewed catalog transition"):
        if writer == "single":
            current.record_component_state("cli.grok", status="absent", expected_revision=1)
        elif writer == "transaction":
            entry = next(
                row for row in current.catalog["components"]
                if row["target"]["qualification_status"] == "qualified" and not row.get("depends_on")
            )
            target = entry["target"]
            current.apply_install_transaction(
                expected_revision=1, operation_id="unrelated-write",
                component_updates={entry["id"]: {
                    "installed_version": target["version"], "installed_ref": target["ref"],
                    "shared_dependency_groups": list(entry.get("shared_dependency_groups") or []),
                }}, dependency_group_updates={},
            )
        else:
            current.reconcile_rootfs_projection(
                expected_revision=1, operation_id="unrelated-projection",
                installed_component_ids=[], installed_dependency_group_ids=[],
            )
    assert prior.path.read_bytes() == original


@pytest.mark.parametrize("change", ["component", "dependency", "busy", "removed", "wrong_source"])
def test_transition_rejects_unproved_or_active_changes(tmp_path, change):
    old, prior, current, manager = setup_transition(tmp_path)
    if change == "component":
        next(row for row in current.catalog["components"] if row["id"] == "inference.vllm")["description"] += " changed"
    elif change == "dependency":
        next(row for row in current.catalog["shared_dependency_groups"] if row["id"] == "python.vllm-runtime")["display_name"] += " changed"
    elif change == "busy":
        prior.record_component_state("cli.grok", status="installing", expected_revision=1)
    elif change == "removed":
        current.catalog["components"] = [row for row in current.catalog["components"] if row["id"] != "cli.grok"]
    else:
        old = current.catalog
    manager = authority(OptionalComponentStateAuthority(prior.state_root, catalog=current.catalog), manager.journal_root)
    original = prior.path.read_bytes()
    with pytest.raises(OptionalComponentStateError):
        review(manager, old)
    assert prior.path.read_bytes() == original
    assert not manager.journal_root.exists()


def test_stale_review_and_write_between_receipt_and_cas_cannot_commit(tmp_path, monkeypatch):
    old, prior, current, manager = setup_transition(tmp_path)
    reviewed = review(manager, old)
    original_write = manager._write_request

    def interleaved_write(path, request):
        original_write(path, request)
        prior.record_component_state("cli.grok", status="absent", expected_revision=1)

    monkeypatch.setattr(manager, "_write_request", interleaved_write)
    with pytest.raises(OptionalComponentStateConflictError):
        manager.apply_catalog_transition(old, reviewed, approval(reviewed), observed_at_ns=12)
    persisted = json.loads(prior.path.read_bytes())
    assert persisted["catalog_fingerprint"] == prior.catalog_fingerprint
    assert persisted["revision"] == 2
    with pytest.raises(OptionalComponentStateConflictError):
        manager.apply_catalog_transition(old, reviewed, approval(reviewed), observed_at_ns=13)
    # A fresh operation with the old review fails before creating another intent.
    other = authority(current, tmp_path / "other-requests")
    with pytest.raises(RootfsComponentReplacementStale):
        other.apply_catalog_transition(old, reviewed, approval(reviewed), observed_at_ns=14)


def test_concurrent_exact_transition_is_one_commit_and_one_replay(tmp_path):
    old, prior, current, manager = setup_transition(tmp_path)
    reviewed = review(manager, old)
    other = authority(OptionalComponentStateAuthority(prior.state_root, catalog=current.catalog), manager.journal_root)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(
            lambda active: active.apply_catalog_transition(old, reviewed, approval(reviewed), observed_at_ns=12),
            [manager, other],
        ))
    assert sorted(result["replayed"] for result in results) == [False, True]
    assert json.loads(current.path.read_bytes())["revision"] == 2


def test_expansion_union_is_explicit_and_exact_lean_selection_unchanged(tmp_path):
    old, _prior, _current, _manager = setup_transition(tmp_path)
    manager = authority(OptionalComponentStateAuthority(tmp_path / "fresh", catalog=old), tmp_path / "union-requests")
    values = dict(expected_active_build_id="installed-test", operation_id="expand", confirmed=True, created_at_ns=10)
    expanded = manager.review_expansion(["inference.vllm"], retained_component_ids=["tts.whisper"], **values)
    assert expanded["selected_component_ids"] == ["inference.vllm", "tts.whisper"]
    groups = set(expanded["shared_python"]["selected_group_ids"])
    retained = manager.review_dependencies(["tts.whisper"], **values)
    assert groups >= set(retained["shared_python"]["selected_group_ids"])
    assert "python.vllm-runtime" in groups
    assert manager.review([], **values)["shared_python"]["selected_group_ids"] == []
    assert manager.review_expansion(["inference.vllm"], retained_component_ids=[], **values)["selected_component_ids"] == ["inference.vllm"]


def test_abort_restores_exact_state_and_fences_original_replay_after_restart(tmp_path):
    old, prior, current, manager = setup_transition(tmp_path)
    before = prior.path.read_bytes()
    reviewed = review(manager, old)
    approved = approval(reviewed)
    manager.apply_catalog_transition(old, reviewed, approved, observed_at_ns=12)
    # Expiration must not strand an already authorized metadata-only transition.
    result = manager.abort_catalog_transition(old, reviewed, approved, observed_at_ns=101)
    assert result["replayed"] is False
    assert prior.path.read_bytes() == before
    restarted = authority(OptionalComponentStateAuthority(prior.state_root, catalog=current.catalog), manager.journal_root)
    assert restarted.abort_catalog_transition(old, reviewed, approved, observed_at_ns=102)["replayed"] is True
    with pytest.raises(RootfsComponentReplacementConflict, match="aborted"):
        restarted.apply_catalog_transition(old, reviewed, approved, observed_at_ns=13)
    assert prior.path.read_bytes() == before


@pytest.mark.parametrize("interruption", ["before_state_write", "after_state_write"])
def test_abort_recovers_interruption_and_preserves_replay_fence(tmp_path, monkeypatch, interruption):
    old, prior, current, manager = setup_transition(tmp_path)
    before = prior.path.read_bytes()
    reviewed = review(manager, old)
    approved = approval(reviewed)
    manager.apply_catalog_transition(old, reviewed, approved, observed_at_ns=12)
    original = current.revert_catalog_transition

    def interrupted(*args, **kwargs):
        if interruption == "after_state_write":
            original(*args, **kwargs)
        raise OSError("simulated interruption")

    monkeypatch.setattr(current, "revert_catalog_transition", interrupted)
    with pytest.raises(OSError, match="simulated interruption"):
        manager.abort_catalog_transition(old, reviewed, approved, observed_at_ns=13)
    restarted = authority(OptionalComponentStateAuthority(prior.state_root, catalog=current.catalog), manager.journal_root)
    with pytest.raises(RootfsComponentReplacementConflict, match="aborted"):
        restarted.apply_catalog_transition(old, reviewed, approved, observed_at_ns=14)
    result = restarted.abort_catalog_transition(old, reviewed, approved, observed_at_ns=15)
    assert result["replayed"] is (interruption == "after_state_write")
    assert prior.path.read_bytes() == before


@pytest.mark.parametrize("mutation", ["ordinary_write", "rows", "timestamp", "revision"])
def test_abort_refuses_intervening_mutation_without_overwriting_state(tmp_path, mutation):
    old, _prior, current, manager = setup_transition(tmp_path)
    reviewed = review(manager, old)
    approved = approval(reviewed)
    manager.apply_catalog_transition(old, reviewed, approved, observed_at_ns=12)
    if mutation == "ordinary_write":
        current.record_component_state("cli.grok", status="absent", expected_revision=2)
    else:
        # Corrupt individual fields without changing others to check the full CAS.
        state = json.loads(current.path.read_bytes())
        if mutation == "rows":
            state["components"]["inference.vllm"]["last_operation_id"] = "changed-operation"
        elif mutation == "timestamp":
            state["updated_at"] = "2026-09-19T12:00:00+00:00"
        else:
            state["revision"] += 1
        current.path.write_text(json.dumps(state), encoding="utf-8")
    before_abort = current.path.read_bytes()
    with pytest.raises(OptionalComponentStateConflictError):
        manager.abort_catalog_transition(old, reviewed, approved, observed_at_ns=13)
    assert current.path.read_bytes() == before_abort


def test_abort_requires_exact_issued_intent_and_unchanged_generation(tmp_path):
    old, prior, current, manager = setup_transition(tmp_path)
    reviewed = review(manager, old)
    approved = approval(reviewed)
    with pytest.raises(RootfsComponentReplacementConflict, match="unavailable"):
        manager.abort_catalog_transition(old, reviewed, approved, observed_at_ns=12)
    manager.apply_catalog_transition(old, reviewed, approved, observed_at_ns=12)
    before = current.path.read_bytes()
    different = RootfsComponentReplacementApproval(
        **{**approved.as_dict(), "approval_id": "different-approval"}
    )
    with pytest.raises(RootfsComponentReplacementConflict, match="differs from issued"):
        manager.abort_catalog_transition(old, reviewed, different, observed_at_ns=13)
    changed = RootfsComponentReplacementAuthority(
        current, shared_python_graph=SharedPythonGraph(),
        active_build_id_provider=lambda: "candidate-started", journal_root=manager.journal_root,
        repository_root=ROOT,
    )
    with pytest.raises(RootfsComponentReplacementStale, match="active installed build"):
        changed.abort_catalog_transition(old, reviewed, approved, observed_at_ns=14)
    assert prior.path.read_bytes() == before
    assert not list(manager.journal_root.glob("*.catalog-abort.json"))


def test_abort_cancels_intent_that_did_not_commit_state(tmp_path, monkeypatch):
    old, prior, current, manager = setup_transition(tmp_path)
    before = prior.path.read_bytes()
    reviewed = review(manager, old)
    approved = approval(reviewed)

    def interrupted(*args, **kwargs):
        raise OSError("before metadata commit")

    monkeypatch.setattr(current, "apply_catalog_transition", interrupted)
    with pytest.raises(OSError):
        manager.apply_catalog_transition(old, reviewed, approved, observed_at_ns=12)
    assert manager.abort_catalog_transition(old, reviewed, approved, observed_at_ns=13)["replayed"] is True
    assert prior.path.read_bytes() == before
