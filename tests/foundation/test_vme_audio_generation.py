from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.creative_resource_leases import (
    CreativeResourceLeaseAuthority,
    creative_activity_id,
    creative_resource_request,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory
from agent_rocko.vme_audio_generation import (
    VmeAudioGenerationRuntime,
    VmeAudioOperationAuthority,
    build_vme_audio_application_service_binding,
)
from agent_rocko.product_operation_identity import (
    ProductOperationIdentityConflict,
    ProductOperationIdentityRegistry,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.shared_media import SHARED_MEDIA_INSTALL_MESSAGE


ROOT = Path(__file__).resolve().parents[2]


def test_vme_audio_refuses_missing_packages_before_planning_or_reserving(tmp_path, monkeypatch):
    registry, _runtime, _artifacts, operations = _system(tmp_path)
    find_spec = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None if name in {"numpy", "scipy"} else find_spec(name))
    assert registry.invoke("vme.audio", _context(), {"action": "styles"}).ok
    request = _payload()["request"]
    assert registry.invoke("vme.audio", _context(), {"action": "dry_run", "request": request}).ok
    for payload in (_payload(), {"action": "dry_run", "request": {**request, "random": {}, "style_id": "__random__"}}):
        result = registry.invoke("vme.audio", _context(), payload)
        assert result.status == 503 and result.error_code == "vme.audio.runtime_unavailable"
        assert result.error_message == SHARED_MEDIA_INSTALL_MESSAGE
    with pytest.raises(KeyError):
        operations.load("vme-audio:vme-audio-operation-1")


def test_random_recipe_review_generation_and_replay_keep_selection_provenance(tmp_path, monkeypatch):
    import audiogen
    import numpy as np
    from audiogen.recipes.tags import RECIPE_TAGS

    registry, runtime, artifacts, operations = _system(tmp_path)
    payload = _payload("__random__")
    payload["request"]["random"] = {"family": "electronic", "mood": .1, "energy": .9, "brightness": .25}
    planned, _ = runtime.plan(payload)
    assert planned["selection"]["master_seed"] == 17
    assert "electronic" in RECIPE_TAGS[planned["style_id"]]
    assert planned["backend"] == "numpy"
    assert planned == runtime.plan(payload)[0]
    calls = []

    def render(recipe, duration, key_pc, mode, tempo, seed, *, finish):
        calls.append((recipe.id, seed))
        return np.zeros((44100, 2), dtype=np.float32)

    monkeypatch.setattr(audiogen, "render_recipe_numpy", render)
    first = registry.invoke("vme.audio", _context(), payload)
    replay = registry.invoke("vme.audio", _context(), payload)
    assert first.ok, first
    assert replay.result == first.result
    assert calls == [(planned["style_id"], planned["seed"])]
    manifest = artifacts.verify(first.result["artifact"]["artifact_id"])
    assert manifest.provenance["recipe_selection"] == planned["selection"]
    schema = json.loads((ROOT / "contracts/product/vme-audio-operation.schema.json").read_text(encoding="utf-8"))
    document = operations.load("vme-audio:vme-audio-operation-1").document
    Draft202012Validator(schema).validate(json.loads(json.dumps(dict(document))))
    changed = json.loads(json.dumps(payload))
    changed["request"]["random"]["mood"] = .11
    assert runtime.plan(changed)[0]["seed"] != planned["seed"]
    assert not registry.invoke("vme.audio", _context(), changed).ok


@pytest.mark.parametrize("options", [{"mood": float("nan")}, {"energy": True}, {"brightness": 1.1}, {"family": "bogus"}, {"path": "outside"}])
def test_random_recipe_rejects_unbounded_or_unknown_selection(options):
    from agent_rocko.vme_audio_generation import _normalized_plan
    payload = _payload("__random__")
    payload["request"]["random"] = options
    with pytest.raises(ApplicationServiceError):
        _normalized_plan(payload)


def test_random_recipe_never_selects_an_unqualified_backend():
    from types import SimpleNamespace
    from agent_rocko.vme_recipe_selection import select_recipe
    recipes = {"solo_piano_sad": SimpleNamespace(kind="music", backend="fluidsynth")}
    with pytest.raises(ValueError, match="No qualified"):
        select_recipe({}, 17, recipes, allow_fluidsynth=False)
    assert select_recipe({}, 17, recipes, allow_fluidsynth=True)[0] == "solo_piano_sad"


def _context(owner: str = "vme-audio-owner") -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "vme-audio-request",
        ApplicationPrincipal.internal(owner, ("vme:render",)),
    )


def _payload(style_id: str = "riser") -> dict:
    return {
        "action": "generate",
        "operation_id": "vme-audio-operation-1",
        "idempotency_key": "vme-audio-key-1",
        "request": {
            "style_id": style_id,
            "duration_s": 1,
            "key": "C",
            "tempo": 120,
            "seed": 17,
            "finish": "balanced",
        },
    }


def _system(tmp_path: Path):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operations = DurableJobDocumentStore(tmp_path / "vme-audio.sqlite3")
    runtime = VmeAudioGenerationRuntime(artifacts, operations)
    registry = build_application_service_registry(
        (build_vme_audio_application_service_binding(runtime),)
    )
    return registry, runtime, artifacts, operations


def _resource_system(tmp_path: Path):
    vector = ResourceVector(500, 512 * 1024 * 1024, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "global-resources.sqlite3",
        ResourceBudget(
            ResourceVector(4_000, 4 * 1024**3, 8, 0, 0, {}),
            ResourceVector(100, 64 * 1024**2, 0, 0, 0, {}),
            ResourceVector(100, 64 * 1024**2, 0, 0, 0, {}),
        ),
    )
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative-resources.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operations = DurableJobDocumentStore(tmp_path / "vme-audio.sqlite3")
    runtime = VmeAudioGenerationRuntime(
        artifacts,
        operations,
        resource_authority=authority,
        resource_vector=vector,
    )
    registry = build_application_service_registry(
        (build_vme_audio_application_service_binding(runtime),)
    )
    return registry, runtime, authority, broker


def test_transferred_recipe_catalog_preserves_all_51_donor_recipes(tmp_path):
    registry, _runtime, _artifacts, _operations = _system(tmp_path)
    result = registry.invoke(
        "vme.audio", _context(), {"action": "capabilities"}
    )
    assert result.ok
    assert result.result["recipe_counts"] == {
        "total": 51,
        "numpy_music": 29,
        "numpy_sfx": 7,
        "fluidsynth_music": 15,
    }
    assert result.result["donor_runtime_used"] is False
    assert result.result["private_port_used"] is False


def test_sfx_generation_is_exactly_once_and_publishes_an_ar_artifact(tmp_path):
    registry, _runtime, artifacts, operations = _system(tmp_path)
    payload = _payload()
    first = registry.invoke("vme.audio", _context(), payload)
    replay = registry.invoke("vme.audio", _context(), payload)

    assert first.ok and replay.ok
    assert first.result == replay.result
    manifest = artifacts.verify(first.result["artifact"]["artifact_id"])
    assert manifest.media_type == "audio/wav"
    assert manifest.producer == "agent-rocko.vme.audiogen"
    assert manifest.provenance["style_id"] == "riser"
    assert first.result["plan"]["kind"] == "sfx"
    assert first.result["technical_validation"]["media_signature"] == (
        "riff_wave_passed"
    )
    assert "relative_path" not in first.result["artifact"]

    snapshot = operations.load("vme-audio:vme-audio-operation-1")
    schema = json.loads(
        (ROOT / "contracts/product/vme-audio-operation.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema).validate(
        json.loads(json.dumps(dict(snapshot.document)))
    )
    assert snapshot.document["state"] == "completed"


def test_output_persistence_failure_recovers_without_second_render(tmp_path, monkeypatch):
    registry, runtime, artifacts, operations = _system(tmp_path)
    original = runtime._import_output
    import_calls = []

    def fail_once(snapshot, output):
        import_calls.append(output)
        raise OSError("simulated artifact-store interruption")

    monkeypatch.setattr(runtime, "_import_output", fail_once)
    failed = registry.invoke("vme.audio", _context(), _payload())
    assert failed.status == 503
    assert operations.load("vme-audio:vme-audio-operation-1").document["state"] == (
        "indeterminate"
    )
    assert import_calls[0].is_file()

    monkeypatch.setattr(runtime, "_import_output", original)
    recovered = registry.invoke(
        "vme.audio",
        _context(),
        {"action": "recover", "operation_id": "vme-audio-operation-1"},
    )
    assert recovered.ok
    assert artifacts.verify(recovered.result["artifact"]["artifact_id"])
    assert not import_calls[0].exists()


def test_generation_and_recovery_use_distinct_bounded_media_activity_leases(
    tmp_path, monkeypatch
):
    registry, runtime, authority, broker = _resource_system(tmp_path)
    original_import = runtime._import_output
    observations = []

    def fail_generation_persistence(snapshot, output):
        resource_operation_id = runtime._resource_operation_id(
            "vme-audio-operation-1", "generation"
        )
        record = authority.get(resource_operation_id)
        assert record is not None and record.status == "active"
        assert record.activity_kind == "media_job"
        assert record.request.requested.process_slots == 0
        assert record.request.requested.vram_bytes_by_device == {}
        assert record.request.requested.ram_bytes >= snapshot.document["plan"][
            "estimated_working_bytes"
        ]
        observations.append(record.receipt.lease_id)
        raise OSError("simulated persistence interruption")

    monkeypatch.setattr(runtime, "_import_output", fail_generation_persistence)
    failed = registry.invoke("vme.audio", _context(), _payload())
    assert failed.status == 503
    generation_id = runtime._resource_operation_id(
        "vme-audio-operation-1", "generation"
    )
    assert authority.get(generation_id).status == "released"
    snapshot = runtime.operations.require_owned(
        "vme-audio-operation-1", "vme-audio-owner"
    )

    def observe_recovery(current, output):
        resource_operation_id = runtime._resource_operation_id(
            "vme-audio-operation-1", "recovery", snapshot.revision
        )
        record = authority.get(resource_operation_id)
        assert record is not None and record.status == "active"
        observations.append(record.receipt.lease_id)
        return original_import(current, output)

    monkeypatch.setattr(runtime, "_import_output", observe_recovery)
    recovered = registry.invoke(
        "vme.audio",
        _context(),
        {"action": "recover", "operation_id": "vme-audio-operation-1"},
    )

    assert recovered.ok
    recovery_id = runtime._resource_operation_id(
        "vme-audio-operation-1", "recovery", snapshot.revision
    )
    assert authority.get(recovery_id).status == "released"
    assert len(observations) == 2 and observations[0] != observations[1]
    assert broker.activity_bindings(active_only=True) == ()
    assert broker.process_bindings(active_only=True) == ()


def test_vme_resource_rejection_is_pre_render_and_closes_prepared_attempt(tmp_path):
    requested = ResourceVector(500, 512 * 1024 * 1024, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "global-resources.sqlite3",
        ResourceBudget(
            ResourceVector(100, 4 * 1024**3, 8, 0, 0, {}),
            ResourceVector(10, 64 * 1024**2, 0, 0, 0, {}),
            ResourceVector(10, 64 * 1024**2, 0, 0, 0, {}),
        ),
    )
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative-resources.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    runtime = VmeAudioGenerationRuntime(
        ProductArtifactStore(tmp_path / "artifacts"),
        DurableJobDocumentStore(tmp_path / "vme-audio.sqlite3"),
        resource_authority=authority,
        resource_vector=requested,
    )
    registry = build_application_service_registry(
        (build_vme_audio_application_service_binding(runtime),)
    )

    rejected = registry.invoke("vme.audio", _context(), _payload())
    resource_operation_id = runtime._resource_operation_id(
        "vme-audio-operation-1", "generation"
    )

    assert rejected.status == 409
    assert rejected.error_code == "vme.audio.resource_unavailable"
    assert runtime.operations.require_owned(
        "vme-audio-operation-1", "vme-audio-owner"
    ).document["state"] == "failed"
    assert authority.get(resource_operation_id).status == "released"
    assert broker.activity_bindings(active_only=True) == ()
    assert not runtime._temporary_path("vme-audio-operation-1").exists()


def test_vme_runtime_restart_releases_abandoned_in_process_activity(tmp_path):
    requested = ResourceVector(200, 256 * 1024 * 1024, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "global-resources.sqlite3",
        ResourceBudget(
            ResourceVector(4_000, 4 * 1024**3, 8, 0, 0, {}),
            ResourceVector(100, 64 * 1024**2, 0, 0, 0, {}),
            ResourceVector(100, 64 * 1024**2, 0, 0, 0, {}),
        ),
    )
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative-resources.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    operation_id = "vme-audio-crashed:vme-resource:generation"
    now_ns = 1
    authority.admit(
        creative_resource_request(
            capability_id="vme.audio",
            operation_id=operation_id,
            workload_kind="vme",
            owner_instance_id=authority.owner_instance_id,
            requested=requested,
            submitted_at_ns=now_ns,
        ),
        capability_id="vme.audio",
        activity_kind="media_job",
        activity_id=creative_activity_id("vme.audio", operation_id),
        now_ns=now_ns,
    )

    VmeAudioGenerationRuntime(
        ProductArtifactStore(tmp_path / "artifacts"),
        DurableJobDocumentStore(tmp_path / "vme-audio.sqlite3"),
        resource_authority=authority,
        resource_vector=requested,
    )

    assert authority.get(operation_id).status == "released"
    assert broker.activity_bindings(active_only=True) == ()


def test_dry_run_is_bounded_and_fluidsynth_remains_truthfully_blocked(tmp_path):
    registry, _runtime, _artifacts, operations = _system(tmp_path)
    planned = registry.invoke(
        "vme.audio",
        _context(),
        {"action": "dry_run", "request": _payload()["request"]},
    )
    assert planned.ok
    assert planned.result["plan"]["estimated_working_bytes"] > 0
    assert not planned.result["renders_audio"]

    blocked = registry.invoke(
        "vme.audio",
        _context(),
        {
            "action": "dry_run",
            "request": {
                **_payload()["request"],
                "style_id": "solo_piano_sad",
            },
        },
    )
    assert blocked.status == 409
    assert blocked.error_code == "vme.audio.backend_not_qualified"
    try:
        operations.load("vme-audio:vme-audio-operation-1")
    except KeyError:
        pass
    else:
        raise AssertionError("dry run created an operation")


def test_operation_owner_is_not_disclosed(tmp_path):
    registry, _runtime, _artifacts, _operations = _system(tmp_path)
    assert registry.invoke("vme.audio", _context(), _payload()).ok
    foreign = registry.invoke(
        "vme.audio",
        _context("different-owner"),
        {"action": "operation", "operation_id": "vme-audio-operation-1"},
    )
    assert foreign.status == 404
    assert foreign.error_code == "vme.audio.operation_not_found"


def _projection_reservation(
    authority: VmeAudioOperationAuthority,
    operation_id: str,
):
    return authority.reserve(
        operation_id=operation_id,
        owner_id="vme-audio-owner",
        idempotency_key=f"key-{operation_id}",
        request={"operation_id": operation_id, "action": "generate"},
        plan={
            "style_id": "projection-only",
            "duration_s": 1.0,
            "estimated_working_bytes": 1024,
        },
    )


def test_vme_audio_projection_restores_events_generation_and_cancel_mapping(tmp_path):
    database = tmp_path / "projection.sqlite3"
    store = DurableJobDocumentStore(database)
    directory = ProductOperationProjectionDirectory()
    authority = VmeAudioOperationAuthority(
        store,
        operation_directory=directory,
    )

    reserved, fresh = _projection_reservation(authority, "vme-projection-operation")
    assert fresh is True
    initial = directory.snapshot("vme-projection-operation")
    assert initial is not None
    assert initial.generation == reserved.generation
    assert initial.mode == "immediate"
    assert initial.source_authority == "vme.audio_operation"
    assert initial.state == "indeterminate"

    authority.transition(
        reserved,
        "failed",
        failure_code="vme.audio.cancelled_before_render",
    )
    cancelled = directory.snapshot("vme-projection-operation")
    assert cancelled is not None
    assert cancelled.generation == initial.generation
    assert cancelled.state == "cancelled"
    assert cancelled.phase == "cancel"
    page = directory.events(
        "vme-projection-operation",
        after_cursor=0,
        limit=10,
        generation=cancelled.generation,
    )
    assert tuple(event.cursor for event in page.events) == (1, 2)
    assert tuple(event.phase for event in page.events) == ("submit", "cancel")
    replacement = directory.events(
        "vme-projection-operation",
        after_cursor=2,
        limit=10,
        generation="stale-generation",
    )
    assert replacement.events == ()
    assert replacement.replacement_snapshot == cancelled

    restarted_directory = ProductOperationProjectionDirectory()
    restarted_runtime = VmeAudioGenerationRuntime(
        ProductArtifactStore(tmp_path / "restart-artifacts"),
        DurableJobDocumentStore(database),
        operation_directory=restarted_directory,
    )
    restarted = restarted_runtime.operations
    assert restarted._projected_operation_ids == {"vme-projection-operation"}
    assert restarted_directory.operation_ids() == ("vme-projection-operation",)
    assert restarted_directory.snapshot("vme-projection-operation") == cancelled


def test_vme_audio_identity_conflict_tombstones_only_a_fresh_reservation(tmp_path):
    identity = ProductOperationIdentityRegistry(tmp_path / "identity.sqlite3")
    identity.claim(
        "vme-collision",
        source_authority="foreign.audio_operation",
        source_locator="foreign:vme-collision",
    )
    directory = ProductOperationProjectionDirectory(identity_registry=identity)
    store = DurableJobDocumentStore(tmp_path / "fresh.sqlite3")
    authority = VmeAudioOperationAuthority(store, operation_directory=directory)

    with pytest.raises(ApplicationServiceError) as captured:
        _projection_reservation(authority, "vme-collision")
    assert captured.value.code == "vme.audio.operation_identity_conflict"
    assert captured.value.status == 409
    with pytest.raises(KeyError):
        store.load("vme-audio:vme-collision")
    tombstone = store.load("vme-audio:vme-collision", include_deleted=True)
    assert tombstone.deleted is True
    assert tuple(change.action for change in store.history(tombstone.document_id)) == (
        "create",
        "delete",
    )
    with pytest.raises(ApplicationServiceError) as replay:
        _projection_reservation(authority, "vme-collision")
    assert replay.value.code == "vme.audio.operation_identity_conflict"
    assert len(store.history(tombstone.document_id)) == 2

    restart_store = DurableJobDocumentStore(tmp_path / "restart.sqlite3")
    seeded = VmeAudioOperationAuthority(restart_store)
    _projection_reservation(seeded, "vme-startup-collision")
    restart_identity = ProductOperationIdentityRegistry(
        tmp_path / "restart-identity.sqlite3"
    )
    restart_identity.claim(
        "vme-startup-collision",
        source_authority="foreign.audio_operation",
        source_locator="foreign:vme-startup-collision",
    )
    # A saved record whose identity another owner holds no longer stops the start: it stays
    # saved and unlisted, and the other owner keeps the identity.
    restarted_with_collision = VmeAudioOperationAuthority(
        DurableJobDocumentStore(tmp_path / "restart.sqlite3"),
        operation_directory=ProductOperationProjectionDirectory(
            identity_registry=restart_identity
        ),
    )
    assert not restarted_with_collision._projected_operation_ids
    preserved = restart_store.load("vme-audio:vme-startup-collision")
    assert preserved.deleted is False

    # Acting on it later needs the registration too: recovery is refused before any lease
    # release or import, and the record is unchanged.
    restarted_runtime = VmeAudioGenerationRuntime(
        ProductArtifactStore(tmp_path / "restart-artifacts"),
        DurableJobDocumentStore(tmp_path / "restart.sqlite3"),
        operation_directory=ProductOperationProjectionDirectory(
            identity_registry=restart_identity
        ),
    )
    effects = []
    restarted_runtime._import_output = lambda *args: effects.append(("import", args))
    restarted_runtime._release_generation_activity_if_present = (
        lambda *args, **kwargs: effects.append(("release", args))
    )
    registry = build_application_service_registry(
        (build_vme_audio_application_service_binding(restarted_runtime),)
    )
    refused = registry.invoke(
        "vme.audio",
        _context(),
        {"action": "recover", "operation_id": "vme-startup-collision"},
    )
    assert refused.status == 409
    assert refused.error_code == "vme.audio.operation_identity_conflict"
    assert effects == []
    after = restart_store.load("vme-audio:vme-startup-collision")
    assert (after.revision, after.document) == (preserved.revision, preserved.document)


def test_restart_releases_abandoned_activity_and_leaves_unregistered_record_as_saved(tmp_path):
    requested = ResourceVector(200, 256 * 1024 * 1024, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "global-resources.sqlite3",
        ResourceBudget(
            ResourceVector(4_000, 4 * 1024**3, 8, 0, 0, {}),
            ResourceVector(100, 64 * 1024**2, 0, 0, 0, {}),
            ResourceVector(100, 64 * 1024**2, 0, 0, 0, {}),
        ),
    )
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative-resources.sqlite3", broker, owner_instance_id="ar-instance",
    )
    seeded = VmeAudioOperationAuthority(DurableJobDocumentStore(tmp_path / "vme-audio.sqlite3"))
    activities = {}
    for operation_id in ("vme-own-crashed", "vme-startup-collision"):
        _projection_reservation(seeded, operation_id)
        resource_operation_id = f"{operation_id}:vme-resource:generation"
        authority.admit(
            creative_resource_request(
                capability_id="vme.audio", operation_id=resource_operation_id, workload_kind="vme",
                owner_instance_id=authority.owner_instance_id, requested=requested, submitted_at_ns=1,
            ),
            capability_id="vme.audio", activity_kind="media_job",
            activity_id=creative_activity_id("vme.audio", resource_operation_id), now_ns=1,
        )
        authority.attach_external_job(resource_operation_id, operation_id, now_ns=2)
        activities[operation_id] = resource_operation_id
    identity = ProductOperationIdentityRegistry(tmp_path / "identity.sqlite3")
    identity.claim(
        "vme-startup-collision",
        source_authority="foreign.audio_operation",
        source_locator="foreign:vme-startup-collision",
    )
    saved = seeded.store.load("vme-audio:vme-startup-collision")
    restarted = VmeAudioGenerationRuntime(
        ProductArtifactStore(tmp_path / "artifacts"),
        DurableJobDocumentStore(tmp_path / "vme-audio.sqlite3"),
        operation_directory=ProductOperationProjectionDirectory(identity_registry=identity),
        resource_authority=authority,
        resource_vector=requested,
    )

    # Each abandoned activity's lease is released, also the one whose saved operation the
    # restore did not register; that record itself is not read, changed or saved.
    assert authority.get(activities["vme-own-crashed"]).status == "released"
    assert authority.get(activities["vme-startup-collision"]).status == "released"
    assert not restarted.operations._projected_operation_ids & {"vme-startup-collision"}
    current = DurableJobDocumentStore(tmp_path / "vme-audio.sqlite3").load("vme-audio:vme-startup-collision")
    assert (current.revision, current.document) == (saved.revision, saved.document)


def test_restart_leaves_a_refused_audio_lease_and_still_starts(tmp_path, monkeypatch):
    from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
    from agent_rocko.operation_debug_log import OperationDebugLog

    requested = ResourceVector(200, 256 * 1024 * 1024, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "global-resources.sqlite3",
        ResourceBudget(
            ResourceVector(4_000, 4 * 1024**3, 8, 0, 0, {}),
            ResourceVector(100, 64 * 1024**2, 0, 0, 0, {}),
            ResourceVector(100, 64 * 1024**2, 0, 0, 0, {}),
        ),
    )
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative-resources.sqlite3", broker, owner_instance_id="ar-instance",
    )
    activities = []
    for operation_id in ("vme-audio-refused", "vme-audio-plain-crash"):
        resource_operation_id = f"{operation_id}:vme-resource:generation"
        authority.admit(
            creative_resource_request(
                capability_id="vme.audio", operation_id=resource_operation_id, workload_kind="vme",
                owner_instance_id=authority.owner_instance_id, requested=requested, submitted_at_ns=1,
            ),
            capability_id="vme.audio", activity_kind="media_job",
            activity_id=creative_activity_id("vme.audio", resource_operation_id), now_ns=1,
        )
        activities.append(resource_operation_id)
    real_release = authority.release

    def refusing_release(operation_id, **kwargs):
        # The broker's refusal for a lease it cannot release yet (a MIDI process outside the
        # process-binding skip is the same exception).
        if operation_id == activities[0]:
            raise GlobalResourceLeaseRejected("lease owns active processes; confirm process cleanup before release")
        return real_release(operation_id, **kwargs)
    monkeypatch.setattr(authority, "release", refusing_release)
    log = OperationDebugLog(tmp_path / "logs")
    VmeAudioGenerationRuntime(
        ProductArtifactStore(tmp_path / "artifacts"),
        DurableJobDocumentStore(tmp_path / "vme-audio.sqlite3"),
        operation_log=log,
        resource_authority=authority,
        resource_vector=requested,
    )
    assert authority.get(activities[0]).status == "active"
    assert authority.get(activities[1]).status == "released"
    notes = log.tail(limit=10, event_type="vme.audio.restart_activity_not_released")
    assert [row["details"]["failure"]["code"] for row in notes] == ["vme.audio.restart_activity_not_released"]
