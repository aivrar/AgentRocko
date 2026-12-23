"""Foundation tests for on-demand shared-group activation in component packs."""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent_rocko import python_environment_use as use
from agent_rocko.component_application_services import (
    _component_installability_projection,
)
from agent_rocko.component_packs import (
    MappingPackArtifactProvider,
    QualifiedComponentPackManager,
    SharedGroupActivationDriver,
)
from agent_rocko.component_transaction import ComponentDriverError
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.shared_dependency_graph import SharedPythonGraph


def _make_pack_manager(tmp_path: Path, locks: dict | None = None) -> tuple[OptionalComponentStateAuthority, QualifiedComponentPackManager]:
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    log = OperationDebugLog(tmp_path / "logs" / "ops.sqlite3")
    manager = QualifiedComponentPackManager(
        state_authority=authority,
        artifact_store=artifacts,
        install_root=tmp_path / "runtime",
        locks=locks or {},
        artifact_provider=MappingPackArtifactProvider({}),
        operation_log=log,
    )
    return authority, manager


def test_shared_group_activations_fail_closed_when_unwired(tmp_path: Path):
    _authority, manager = _make_pack_manager(tmp_path)
    assert manager.shared_group_activations() == {}
    drivers = manager._drivers()
    assert "dependency-kind:python" in drivers
    assert "dependency-kind:system" in drivers
    assert isinstance(drivers["dependency-kind:python"], SharedGroupActivationDriver)


def test_available_groups_covers_all_graph_groups_when_wheels_present(tmp_path: Path, monkeypatch):
    graph = SharedPythonGraph()
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    uv_dir = tmp_path / "runtime" / use.TOOLS / f"uv-{use.UV_ARCHIVE[1]}"
    uv_dir.mkdir(parents=True)
    uv_bin = uv_dir / "uv"
    uv_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    uv_bin.chmod(0o755)

    # Create stub wheel files matching expected byte sizes for stat-check verification.
    by_path: dict[str, Path] = {}
    for row in graph.wheel_inputs.values():
        p = wheel_dir / Path(row["relative_path"]).name
        p.write_bytes(b"\x00" * row["bytes"])
        by_path[row["relative_path"]] = p

    monkeypatch.setattr(use, "_image_wheel", lambda row: by_path.get(row["relative_path"]))
    monkeypatch.setattr(use, "component_root", lambda environ=None: tmp_path / "runtime")
    monkeypatch.setenv("AR_PAYLOAD_HOME", "0")
    # Make uv appear executable on Windows as well as POSIX.
    monkeypatch.setattr(use.os, "access", lambda path, mode: Path(path) == uv_bin)

    activation = use.Activation(environ={"AR_COMPONENT_ROOT": str(tmp_path / "runtime")})
    available = activation.available_groups()
    assert set(available) == set(graph.roots)
    for group_id, info in available.items():
        assert info["ref"] == "sha256:" + graph.groups[group_id]["roots_lock_sha256"]
        assert len(info["evidence_sha256"]) == 64

    # Dropping one AR-built wheel blocks the groups that require it (fails closed).
    ace_row = graph.wheel_inputs["ace-step"]
    by_path.pop(ace_row["relative_path"])
    available_missing = activation.available_groups()
    assert "python.creative-libraries" not in available_missing
    assert "python.media-core" in available_missing


def test_installability_unblocks_component_packs_but_keeps_native_archive_blocked():
    catalog = load_optional_component_catalog()
    graph = SharedPythonGraph()
    empty_state = {"components": {}, "shared_dependency_groups": {}, "revision": 0, "catalog_changed": False}
    activatable = frozenset({
        "system.media-core",
        "python.media-core",
        "python.service-core",
        "python.accelerated-inference",
        "python.creative-libraries",
    })
    proj = _component_installability_projection(
        catalog,
        empty_state,
        qualified_native_ids=frozenset({"tts.audiocpp", "vme.audio.fluidsynth"}),
        qualified_pack_ids=frozenset({"omni.ace-step", "tts.chatterbox"}),
        shared_python_group_ids=frozenset(graph.roots),
        native_driver_composed=True,
        pack_driver_composed=True,
        activatable_group_ids=activatable,
    )
    assert proj["omni.ace-step"]["status"] == "ready"
    assert proj["omni.ace-step"]["blockers"] == []
    assert proj["tts.chatterbox"]["status"] == "ready"
    assert proj["tts.chatterbox"]["blockers"] == []

    # Without activatable_group_ids, both stay blocked (zero regression).
    proj_unwired = _component_installability_projection(
        catalog,
        empty_state,
        qualified_native_ids=frozenset({"tts.audiocpp"}),
        qualified_pack_ids=frozenset({"omni.ace-step"}),
        shared_python_group_ids=frozenset(graph.roots),
        native_driver_composed=True,
        pack_driver_composed=True,
    )
    assert proj_unwired["omni.ace-step"]["status"] == "blocked"

    # Native archive components (like tts.audiocpp) do NOT get falsely marked ready if they need an unactivated group.
    if catalog_audiocpp := next((c for c in catalog["components"] if c["id"] == "tts.audiocpp"), None):
        if catalog_audiocpp["shared_dependency_groups"]:
            assert proj["tts.audiocpp"]["status"] == "blocked"


def test_shared_group_activation_driver_lifecycle_and_recovery():
    evidence = {"python.media-core": {"entry_id": "python.media-core", "activation": "python_environment", "evidence_sha256": "a" * 64}}
    driver = SharedGroupActivationDriver("python", lambda gid: evidence.get(gid))
    step = {"id": "python.media-core", "target": {"version": None, "ref": "sha256:" + "b" * 64}}

    rec = driver.initialize(transaction_id="tx-" + "0" * 32, step=step)
    assert rec["status"] == "initialized"
    prep = driver.prepare(rec)
    assert prep["status"] == "prepared" and prep["evidence_sha256"] == "a" * 64
    driver.verify_prepared(prep)
    committed = driver.commit(prep)
    assert committed["status"] == "committed"
    driver.verify_committed(committed)
    assert driver.cleanup(committed)["status"] == "cleaned"
    assert driver.rollback(prep)["status"] == "rolled_back"

    # Unwired / missing group refuses cleanly during prepare
    missing_driver = SharedGroupActivationDriver("python", lambda gid: None)
    with pytest.raises(ComponentDriverError):
        missing_driver.prepare(rec)


def test_pack_review_uses_shared_group_activations_when_available(tmp_path: Path, monkeypatch):
    from agent_rocko.component_packs import QualifiedPackCacheProvider, load_component_pack_locks
    locks = load_component_pack_locks()
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    log = OperationDebugLog(tmp_path / "logs" / "ops.sqlite3")
    manager = QualifiedComponentPackManager(
        state_authority=authority,
        artifact_store=artifacts,
        install_root=tmp_path / "runtime",
        locks={"omni.ace-step": locks["omni.ace-step"]},
        artifact_provider=QualifiedPackCacheProvider(
            tmp_path / "cache", bundled_roots=(Path(__file__).resolve().parents[2],)
        ),
        operation_log=log,
    )

    # Before wiring python_environments, pack_review still blocks on missing group locks.
    blocked = manager.review(["omni.ace-step"], confirm_expensive=True)
    assert blocked["execution_ready"] is False
    assert any(b["code"] == "pack.lock_missing" and b["entry_id"] == "python.media-core" for b in blocked["blockers"])
    assert "shared_group_activations" not in blocked

    # Once shared_group_activations supplies the required groups, blockers clear and activations are hashed into the review.
    fake_activations = {
        gid: {"entry_id": gid, "activation": "python_environment" if gid.startswith("python.") else "verified_image_tools", "evidence_sha256": hashlib.sha256(gid.encode()).hexdigest()}
        for gid in ("system.media-core", "python.media-core", "python.service-core", "python.accelerated-inference", "python.creative-libraries")
    }
    monkeypatch.setattr(manager, "shared_group_activations", lambda: fake_activations)
    ready = manager.review(["omni.ace-step"], confirm_expensive=True)
    assert ready["blockers"] == []
    assert ready["execution_ready"] is True
    assert len(ready["shared_group_activations"]) == 5
