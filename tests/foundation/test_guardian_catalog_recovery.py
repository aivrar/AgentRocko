"""Exact guardian recovery with actual state/approval and qualification records."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from agent_rocko.optional_components import (
    OptionalComponentStateAuthority, OptionalComponentStateError, load_optional_component_catalog,
)
from agent_rocko.rootfs_component_lifecycle import (
    RootfsComponentLifecycleAuthority, create_portable_rootfs_build_request,
)
from agent_rocko.rootfs_component_replacement import (
    RootfsComponentReplacementAuthority, RootfsComponentReplacementApproval,
)
from agent_rocko.shared_dependency_graph import SharedPythonGraph
from tests.foundation.test_rootfs_component_lifecycle import _candidate, _component_request, _write_active

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("guardian_catalog_recovery", ROOT / "native/windows_guardian/src/recover_catalog.py")
recovery = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(recovery)


def fixture(tmp_path, *, projection=True, overlay=False, incorporated=False):
    old = load_optional_component_catalog()
    overlay_target = copy.deepcopy(old)
    if overlay:
        old['components'] = [r for r in old['components'] if r['id'] != 'inference.strata']
    new = copy.deepcopy(old)
    next(row for row in new["components"] if row["id"] == "cli.codex")["description"] += " Reviewed metadata."
    state_root = tmp_path / "state"
    prior_state = OptionalComponentStateAuthority(state_root, catalog=old)
    prior_state.record_component_state("cli.grok", status="absent", expected_revision=0)
    original = prior_state.path.read_bytes()
    graph = SharedPythonGraph()
    active = {"build_id": "build-initial"}

    def record(state, name, time_base):
        component = _component_request(state, graph, tmp_path, active, component_ids=[], operation_id=name, time_base=time_base)
        request = create_portable_rootfs_build_request(component)
        image = tmp_path / name
        receipt, evidence, _ = _candidate(image, request, graph, marker=name, built_at_ns=time_base + 20)
        lifecycle = RootfsComponentLifecycleAuthority(
            state, shared_python_graph=graph, replacement_authority=None,
            active_build_id_provider=lambda: active["build_id"],
            installed_build_id_provider=lambda: receipt["candidate_build_id"],
            journal_root=state_root / "rootfs-lifecycle", repository_root=ROOT,
        )
        value = lifecycle._qualified_record(request, receipt, evidence, registered_at_ns=time_base + 22)
        lifecycle._validate_record(value)
        lifecycle._write_qualified_record(value)
        return receipt["candidate_build_id"], image

    prior, prior_image = record(prior_state, "prior", 10)
    active["build_id"] = prior
    if overlay:
        from agent_rocko.catalog_overlay import additive_overlay_receipt, overlay_fingerprint
        adopted = OptionalComponentStateAuthority(state_root, catalog=overlay_target)
        reviewed_addition = adopted.review_catalog_transition(old)
        adopted.apply_catalog_transition(old, reviewed_addition, updated_at='2026-10-19T00:00:00+00:00')
        overlay_receipt = additive_overlay_receipt(old, overlay_target,
            {'catalog_fingerprint':overlay_fingerprint(old)}, source_revision='f'*64)
        (adopted.root/'catalog-overlay.json').write_text(json.dumps(overlay_receipt), encoding='utf-8')
        original = adopted.path.read_bytes()
        new = copy.deepcopy(overlay_target)
        if not incorporated:
            next(row for row in new['components'] if row['id']=='cli.codex')['description'] += ' Reviewed metadata.'
        old = overlay_target
    state = OptionalComponentStateAuthority(state_root, catalog=new)
    manager = RootfsComponentReplacementAuthority(
        state, shared_python_graph=graph, active_build_id_provider=lambda: active["build_id"],
        journal_root=tmp_path / "transitions", repository_root=ROOT,
    )
    reviewed = approved = None
    if not incorporated:
        reviewed = manager.review_catalog_transition(old, expected_active_build_id=prior, operation_id="catalog", created_at_ns=50)
        approved = RootfsComponentReplacementApproval("catalog-approval", reviewed["review_sha256"], "operator", 51, 500)
        manager.apply_catalog_transition(old, reviewed, approved, observed_at_ns=52)
    candidate, _ = record(state, "candidate", 60)
    if projection:
        state.reconcile_rootfs_projection(expected_revision=state.observe()["revision"], operation_id="candidate-startup",
            runtime_build_id=candidate, installed_component_ids=[], installed_dependency_group_ids=[], dependency_component_ids=[])
    _write_active(prior_image, prior)
    installed = tmp_path / "installed-build-id"
    installed.write_text(candidate + "\n", encoding="ascii")
    args = (state_root, prior_image / "guardian-state/active.guard", installed, candidate, prior)
    return {"state": state, "original": original, "args": args, "manager": manager,
            "old": old, "reviewed": reviewed, "approved": approved}


@pytest.mark.parametrize('projection', [False, True])
def test_later_image_rollback_restores_the_receipt_bound_overlay_state(tmp_path, projection):
    trial = fixture(tmp_path, projection=projection, overlay=True)
    overlay_path = trial['state'].root/'catalog-overlay.json'
    receipt = overlay_path.read_bytes()
    assert recovery.recover(*trial['args'])['status'] == 'recovered'
    assert trial['state'].path.read_bytes() == trial['original']
    assert overlay_path.read_bytes() == receipt


def test_later_image_rollback_refuses_a_changed_overlay_receipt(tmp_path):
    trial = fixture(tmp_path, overlay=True)
    overlay_path = trial['state'].root/'catalog-overlay.json'
    overlay_path.write_bytes(overlay_path.read_bytes()+b' ')
    before = trial['state'].path.read_bytes()
    with pytest.raises(ValueError, match='overlay changed'):
        recovery.recover(*trial['args'])
    assert trial['state'].path.read_bytes() == before


@pytest.mark.parametrize("projection", [False, True])
def test_exact_recovery_and_restart_preserve_payloads_and_fence_reapply(tmp_path, projection):
    trial = fixture(tmp_path, projection=projection)
    result = recovery.recover(*trial["args"])
    assert result == {"status": "recovered", "replayed": False}
    assert trial["state"].path.read_bytes() == trial["original"]
    assert recovery.recover(*trial["args"])["replayed"] is True
    with pytest.raises(OptionalComponentStateError, match="aborted during recovery"):
        trial["manager"].apply_catalog_transition(trial["old"], trial["reviewed"], trial["approved"], observed_at_ns=100)
    assert trial["state"].path.read_bytes() == trial["original"]


def test_pre_start_recovery_accepts_absent_marker_but_projection_requires_identity(tmp_path):
    trial = fixture(tmp_path, projection=False)
    trial["args"][2].unlink()
    assert recovery.recover(*trial["args"])["status"] == "recovered"
    trial = fixture(tmp_path / "projected", projection=True)
    trial["args"][2].unlink()
    before = trial["state"].path.read_bytes()
    with pytest.raises(ValueError, match="Unidentified image"):
        recovery.recover(*trial["args"])
    assert trial["state"].path.read_bytes() == before


def test_later_user_work_refuses_rollback_without_changing_any_journal(tmp_path):
    trial = fixture(tmp_path)
    state = trial["state"]
    state.record_component_state("cli.codex", status="absent", expected_revision=state.observe()["revision"])
    saved = {path: path.read_bytes() for path in state.root.glob("*.json")}
    with pytest.raises(ValueError, match="Later component work"):
        recovery.recover(*trial["args"])
    assert {path: path.read_bytes() for path in saved} == saved


@pytest.mark.parametrize("failure", ["guardian", "linux", "qualified_record", "snapshot"])
def test_unbound_recovery_inputs_fail_without_mutating_state(tmp_path, failure):
    trial = fixture(tmp_path)
    state = trial["state"]
    if failure == "guardian":
        trial["args"][1].write_text("AGENT_ROCKO_GUARDIAN_ACTIVE\t1\nbuild_id\tbuild-other\n", encoding="utf8")
    elif failure == "linux":
        trial["args"][2].write_text("build-other\n", encoding="ascii")
    elif failure == "qualified_record":
        records = list((trial["args"][0] / "rootfs-lifecycle/qualified").glob("*.json"))
        value = json.loads(records[0].read_bytes())
        value["registered_at_ns"] += 1
        records[0].write_text(json.dumps(value), encoding="utf8")
    else:
        path = state.root / "catalog-recovery.json"
        value = json.loads(path.read_bytes())
        value["observed_after_change_token"] = "components:sha256:" + "0" * 24
        path.write_text(json.dumps(value), encoding="utf8")
    before = state.path.read_bytes()
    with pytest.raises(ValueError):
        recovery.recover(*trial["args"])
    assert state.path.read_bytes() == before


@pytest.mark.parametrize("filename", ["rootfs-projection.json", "catalog-recovery.json", "installed-state.json"])
def test_interrupted_fences_or_restore_retry_exactly(tmp_path, monkeypatch, filename):
    trial = fixture(tmp_path)
    original_write = recovery.atomic_json

    def interrupted(path, value):
        original_write(path, value)
        if path.name == filename:
            raise OSError("simulated crash after atomic write")

    monkeypatch.setattr(recovery, "atomic_json", interrupted)
    with pytest.raises(OSError):
        recovery.recover(*trial["args"])
    monkeypatch.setattr(recovery, "atomic_json", original_write)
    assert recovery.recover(*trial["args"])["status"] == "recovered"
    assert trial["state"].path.read_bytes() == trial["original"]


@pytest.mark.parametrize("builds", [("build-old", "build-prior"), ("build-" + "a" * 64, "build-" + "b" * 64)])
def test_no_catalog_journal_leaves_legacy_runtime_untouched(tmp_path, builds):
    state = tmp_path / "state"
    assert recovery.recover(state, tmp_path / "active", tmp_path / "installed", *builds)["status"] == "not_applicable"
    assert not state.exists()
