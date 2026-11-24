"""First-use image proof is distinct from an old retained-state approval."""
from __future__ import annotations

import copy
import hashlib
import shutil
from pathlib import Path

import pytest

from agent_rocko.first_use_qualification import (
    SIDECAR_NAME,
    bootstrap_first_use_qualification,
    publish_first_use_qualification,
    read_first_use_qualification,
)
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.rootfs_component_lifecycle import (
    RootfsComponentLifecycleAuthority, RootfsComponentLifecycleError,
)
from tests.foundation.test_rootfs_component_lifecycle import (
    ROOT, _graph_environment, _mixed_trial, _write_json,
)


@pytest.fixture
def first_use(tmp_path, monkeypatch):
    # Existing fixture supplies a real contract and simulated package/native
    # observations, not a real image qualification. Its retained state is rev1.
    original = _mixed_trial(tmp_path, monkeypatch, payload_installed=True)
    sidecar = original["authority"].create_first_use_qualification(
        original["request"], original["receipt"], original["evidence"], published_at_ns=200,
    )
    candidate = Path(original["receipt"]["candidate_root"])
    original_files = {str(path.relative_to(candidate)): hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in candidate.rglob("*") if path.is_file()}
    publish_first_use_qualification(candidate, sidecar)
    relocated = tmp_path / "relocated"
    shutil.copytree(candidate, relocated)
    state = OptionalComponentStateAuthority(tmp_path / "fresh-state")
    authority = RootfsComponentLifecycleAuthority(
        state, shared_python_graph=original["graph"], replacement_authority=None,
        active_build_id_provider=lambda: original["receipt"]["candidate_build_id"],
        installed_build_id_provider=lambda: original["receipt"]["candidate_build_id"],
        journal_root=state.state_root / "rootfs-lifecycle", repository_root=ROOT,
        immutable_metadata_root=original["metadata"],
        runtime_observer=lambda groups: _graph_environment(original["graph"], list(groups)),
    )
    identity = tmp_path / "installed-identity"
    identity.write_text(original["receipt"]["candidate_build_id"] + "\n", encoding="ascii")
    return {**original, "original_authority": original["authority"], "state": state,
            "authority": authority, "sidecar": sidecar, "candidate": candidate,
            "relocated": relocated, "original_files": original_files, "identity": identity}


def bootstrap(trial):
    return bootstrap_first_use_qualification(
        envelope_root=trial["relocated"], expected_build_id=trial["receipt"]["candidate_build_id"],
        state_root=trial["state"].state_root, installed_identity_path=trial["identity"],
        metadata_root=trial["metadata"], repository_root=ROOT,
    )


def test_relocated_sidecar_registers_genuine_proof_then_runtime_projects_new_state(first_use):
    trial = first_use
    request = trial["request"]["component_request"]
    assert request["state_revision"] > trial["state"].observe()["revision"] == 0
    assert request["expected_active_build_id"] != trial["receipt"]["candidate_build_id"]
    result = bootstrap(trial)
    assert result["status"] == "registered"
    assert result["retained_approval_replayed"] is False
    assert result["projection_performed"] is False
    assert not trial["state"].path.exists()
    authority = trial["authority"]
    assert authority._load_qualified_record(trial["receipt"]["candidate_build_id"]) == trial["sidecar"]["qualified_record"]
    assert not (authority.journal_root / "active-projection.json").exists()
    projected = authority.reconcile_active_runtime(
        proof_id="first-use-proof", operation_id="first-use-projection",
        expected_state_revision=0, observed_at_ns=300,
    )
    assert projected["component_state"]["revision"] == 1
    assert projected["component_state"]["shared_dependency_groups"]
    assert "tts.whisper" not in projected["component_state"]["components"]
    assert projected["proof"]["qualification_evidence_sha256"] == trial["evidence"]["evidence_sha256"]
    assert trial["calls"]  # Existing runtime observer still had to inspect dependencies.
    for relative, expected in trial["original_files"].items():
        assert hashlib.sha256((trial["candidate"] / relative).read_bytes()).hexdigest() == expected


@pytest.mark.parametrize("state_kind", ["pristine_file", "installed", "prior_proof"])
def test_first_use_refuses_any_prior_component_installation(first_use, state_kind):
    trial = first_use
    state = trial["state"]
    if state_kind == "pristine_file":
        _write_json(state.path, state._empty_state())
    elif state_kind == "installed":
        persisted = trial["original_authority"].state_authority.path.read_bytes()
        state.path.parent.mkdir(parents=True)
        state.path.write_bytes(persisted)
    else:
        trial["authority"].qualified_root.mkdir(parents=True)
        (trial["authority"].qualified_root / "old.json").write_text("{}")
    original = state.path.read_bytes() if state.path.exists() else None
    with pytest.raises(RootfsComponentLifecycleError, match="prior"):
        bootstrap(trial)
    assert (state.path.read_bytes() if state.path.exists() else None) == original
    assert not trial["authority"]._record_path(trial["receipt"]["candidate_build_id"]).exists()


@pytest.mark.parametrize("damage", ["sidecar", "envelope", "immutable", "identity", "missing"])
def test_first_use_tampering_or_missing_proof_fails_before_registration(first_use, damage):
    trial = first_use
    if damage == "sidecar":
        value = copy.deepcopy(trial["sidecar"])
        value["qualified_record"]["qualification_evidence"]["checks"]["pip_check"] = False
        _write_json(trial["relocated"] / SIDECAR_NAME, value)
    elif damage == "envelope":
        (trial["relocated"] / "app.json").write_text("changed")
    elif damage == "immutable":
        (trial["metadata"] / "shared-python-graph-build.json").write_text("{}")
    elif damage == "identity":
        trial["identity"].write_text("build-" + "f" * 64 + "\n")
    else:
        (trial["relocated"] / SIDECAR_NAME).unlink()
    with pytest.raises((ValueError, RootfsComponentLifecycleError)):
        bootstrap(trial)
    assert not trial["state"].path.exists()
    assert not trial["authority"]._record_path(trial["receipt"]["candidate_build_id"]).exists()


def test_repeat_start_validates_durable_proof_without_rehashing_outer_image(first_use, monkeypatch):
    trial = first_use
    assert bootstrap(trial)["status"] == "registered"
    # The delivery path is no longer a runtime dependency after genuine Linux
    # registration. Normal startup will still inspect the installed graph.
    (trial["relocated"] / SIDECAR_NAME).unlink()
    def unexpected_review(*_args, **_kwargs):
        pytest.fail("repeat startup must not rehash the portable envelope")
    monkeypatch.setattr(RootfsComponentLifecycleAuthority, "review_qualification", unexpected_review)
    assert bootstrap(trial)["status"] == "already_registered"
    path = trial["authority"]._record_path(trial["receipt"]["candidate_build_id"])
    path.write_text("{}")
    with pytest.raises(ValueError):
        bootstrap(trial)


def test_image_proof_does_not_substitute_for_successful_runtime_observation(first_use):
    trial = first_use
    bootstrap(trial)
    trial["authority"].runtime_observer = lambda _groups: {"environment_ready": False}
    with pytest.raises(RootfsComponentLifecycleError, match="runtime"):
        trial["authority"].reconcile_active_runtime(
            proof_id="bad-runtime", operation_id="bad-runtime",
            expected_state_revision=0, observed_at_ns=300,
        )
    assert not trial["state"].path.exists()


def test_publication_never_overwrites_existing_sidecar_or_accepts_failed_evidence(first_use):
    trial = first_use
    path = trial["candidate"] / SIDECAR_NAME
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        publish_first_use_qualification(trial["candidate"], trial["sidecar"])
    assert path.read_bytes() == before
    assert read_first_use_qualification(path) == trial["sidecar"]
    failed = copy.deepcopy(trial["evidence"])
    failed["checks"]["fresh_portable"] = False
    with pytest.raises(ValueError):
        trial["authority"].create_first_use_qualification(
            trial["request"], trial["receipt"], failed, published_at_ns=300,
        )
