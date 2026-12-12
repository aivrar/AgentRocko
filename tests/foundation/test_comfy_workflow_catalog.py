"""Focused CPU-only checks for reusable Comfy workflow catalog behavior."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

import agent_rocko.comfy_workflow_catalog as catalog_module
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.comfy_application_services import (
    build_comfy_application_service_bindings,
)
from agent_rocko.comfy_workflow_catalog import (
    COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA,
    ComfyWorkflowCatalog,
    ComfyWorkflowCatalogConflict,
    ComfyWorkflowCatalogError,
)
from agent_rocko.comfy_workflow_recovery import ComfyWorkflowReferenceIntent
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime
from agent_rocko.comfy_api import validate_comfy_api_workflow
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import (
    ProductArtifactCancellationError,
    ProductArtifactConflict,
    ProductArtifactIntegrityError,
    ProductArtifactReference,
    ProductArtifactStore,
)

from .test_comfy_api import WORKFLOW


def _catalog(tmp_path) -> ComfyWorkflowCatalog:
    return ComfyWorkflowCatalog(
        DurableJobDocumentStore(tmp_path / "comfy-workflow-catalog.sqlite3"),
        ProductArtifactStore(tmp_path / "artifacts"),
    )


class _NoInstances:
    @staticmethod
    def instances():
        return ()

    @staticmethod
    def resolve(_instance_id=None):
        raise KeyError("no Comfy instance")


def _save(
    catalog: ComfyWorkflowCatalog,
    *,
    workflow_id: str = "portrait-base",
    workflow=WORKFLOW,
    expected_revision: int = 0,
    idempotency_key: str = "save-portrait-base-1",
    name: str = "Portrait Base",
):
    return catalog.save(
        workflow_id=workflow_id,
        owner_id="operator-one",
        name=name,
        description="Reusable portrait graph",
        tags=("Portrait", "Base"),
        workflow=workflow,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
    )


def _save_search_workflow(
    catalog: ComfyWorkflowCatalog,
    *,
    workflow_id: str,
    note: str,
    tags: tuple[str, ...],
):
    workflow = {
        "1": {
            "class_type": "MarkdownNote",
            "inputs": {
                "text": note,
                "api_key": "private-note-secret-must-not-be-indexed",
                "authorization_header": "private-authorization-marker",
                "session_cookie": "private-cookie-marker",
                "signing_private_key": "private-signing-key-marker",
            },
            "_meta": {"title": "Lighting Notes"},
        },
        "2": {"class_type": "KSampler", "inputs": {"seed": 4}},
    }
    return catalog.save(
        workflow_id=workflow_id,
        owner_id="operator-one",
        name=workflow_id.replace("-", " ").title(),
        description="Studio portrait pipeline",
        tags=tags,
        workflow=workflow,
        expected_revision=0,
        idempotency_key=f"save-{workflow_id}-1",
    )


def test_catalog_search_matches_saved_notes_nodes_titles_and_all_tags(tmp_path):
    catalog = _catalog(tmp_path)
    _save_search_workflow(
        catalog,
        workflow_id="portrait-production",
        note="Portrait workflow with copper lighting",
        tags=("portrait", "production"),
    )
    _save_search_workflow(
        catalog,
        workflow_id="portrait-draft",
        note="Draft with silver lighting",
        tags=("portrait", "draft"),
    )

    note_result = catalog.search(query="COPPER")
    assert [item["workflow_id"] for item in note_result["workflows"]] == [
        "portrait-production"
    ]
    assert note_result["workflows"][0]["matched_fields"] == ["notes"]
    assert note_result["workflows"][0]["node_classes"] == [
        "KSampler",
        "MarkdownNote",
    ]

    title_result = catalog.search(query="lighting notes")
    assert title_result["returned_count"] == 2
    assert all(
        item["matched_fields"] == ["node_titles"]
        for item in title_result["workflows"]
    )
    node_result = catalog.search(query="ksampler")
    assert node_result["returned_count"] == 2
    assert all(
        item["matched_fields"] == ["node_classes"]
        for item in node_result["workflows"]
    )

    tag_result = catalog.search(tags=("PRODUCTION", "portrait"))
    assert [item["workflow_id"] for item in tag_result["workflows"]] == [
        "portrait-production"
    ]
    assert tag_result["workflows"][0]["matched_fields"] == ["tags"]
    assert tag_result["tags"] == ["portrait", "production"]
    assert tag_result["graph_bytes_scanned"] > 0
    assert tag_result["scan_limit"] == 100


def test_catalog_search_is_keyset_bounded_and_returns_metadata_only(tmp_path):
    catalog = _catalog(tmp_path)
    for workflow_id in ("alpha-workflow", "beta-workflow", "gamma-workflow"):
        _save_search_workflow(
            catalog,
            workflow_id=workflow_id,
            note="A reusable catalog workflow",
            tags=("shared",),
        )

    first = catalog.search(query="workflow", limit=1)
    assert [item["workflow_id"] for item in first["workflows"]] == [
        "alpha-workflow"
    ]
    assert first["next_cursor"] == "alpha-workflow"
    assert first["has_more"] is True
    second = catalog.search(
        query="workflow", after_workflow_id=first["next_cursor"], limit=1
    )
    assert [item["workflow_id"] for item in second["workflows"]] == [
        "beta-workflow"
    ]

    encoded = json.dumps(first, sort_keys=True)
    assert all("workflow" not in item for item in first["workflows"])
    assert "snippets" not in encoded
    assert "relative_path" not in encoded
    assert "private-note-secret-must-not-be-indexed" not in encoded
    assert catalog.search(query="private-note-secret-must-not-be-indexed")[
        "workflows"
    ] == []
    for sensitive_value in (
        "private-authorization-marker",
        "private-cookie-marker",
        "private-signing-key-marker",
    ):
        assert catalog.search(query=sensitive_value)["workflows"] == []


def test_catalog_search_reports_strict_graph_and_depth_bounds(
    tmp_path, monkeypatch
):
    catalog = _catalog(tmp_path)
    first = _save_search_workflow(
        catalog,
        workflow_id="alpha-workflow",
        note="A reusable workflow",
        tags=("shared",),
    )
    _save_search_workflow(
        catalog,
        workflow_id="beta-workflow",
        note="Another reusable workflow",
        tags=("shared",),
    )
    monkeypatch.setattr(
        catalog_module,
        "MAX_COMFY_WORKFLOW_CATALOG_SEARCH_GRAPH_BYTES",
        first["analysis"]["size_bytes"],
    )
    bounded = catalog.search(query="workflow")
    assert bounded["scanned_count"] == 1
    assert bounded["budget_exhausted"] is True
    assert bounded["has_more"] is True

    deep_catalog = _catalog(tmp_path / "deep")
    graph = {
        "1": {
            "class_type": "MarkdownNote",
            "inputs": {"nested": {"text": "depth-hidden-marker"}},
        }
    }
    deep_catalog.save(
        workflow_id="deep-note",
        owner_id="operator-one",
        name="Deep Note",
        description="Bounded traversal",
        tags=("deep",),
        workflow=graph,
        expected_revision=0,
        idempotency_key="save-deep-note-1",
    )
    monkeypatch.setattr(
        catalog_module, "MAX_COMFY_WORKFLOW_CATALOG_SEARCH_DEPTH", 0
    )
    depth_result = deep_catalog.search(query="depth-hidden-marker")
    assert depth_result["workflows"] == []
    assert depth_result["content_truncated"] is True


def test_catalog_search_stops_nested_iteration_at_its_item_budget(monkeypatch):
    class GuardedValues(list):
        def __iter__(self):
            yield "first"
            raise AssertionError("search iterated beyond its item budget")

    monkeypatch.setattr(
        catalog_module, "MAX_COMFY_WORKFLOW_CATALOG_SEARCH_ITEMS", 3
    )
    fields, _text_bytes, truncated = catalog_module._workflow_search_fields(
        {
            "workflow_id": "bounded-note",
            "name": "Bounded Note",
            "description": "",
            "tags": [],
            "class_types": ["MarkdownNote"],
            "model_references": [],
        },
        {
            "1": {
                "class_type": "MarkdownNote",
                "inputs": {"values": GuardedValues(("first", "second"))},
            }
        },
    )

    assert fields["notes"] == ()
    assert truncated is True


def test_catalog_search_requires_a_selector_and_fails_closed_on_corrupt_cas(
    tmp_path, monkeypatch
):
    catalog = _catalog(tmp_path)
    saved = _save_search_workflow(
        catalog,
        workflow_id="corruption-check",
        note="Integrity verified search",
        tags=("verified",),
    )
    with pytest.raises(ValueError, match="query or tags"):
        catalog.search()
    checks = 0

    def cancel_during_search() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 3

    with pytest.raises(ProductArtifactCancellationError, match="cancelled"):
        catalog.search(query="integrity", cancel_check=cancel_during_search)

    snapshot = catalog.store.load("corruption-check")
    damaged_document = dict(snapshot.document)
    damaged_document["size_bytes"] = catalog_module.MAX_COMFY_WORKFLOW_BYTES + 1
    damaged_bytes = json.dumps(
        damaged_document,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    damaged_snapshot = replace(
        snapshot,
        document=damaged_document,
        change_token=hashlib.sha256(damaged_bytes).hexdigest(),
    )
    from types import SimpleNamespace

    original_enumerate = catalog.store.enumerate_current_checked
    original_load = catalog.store.load
    monkeypatch.setattr(
        catalog.store,
        "enumerate_current_checked",
        lambda **_kwargs: (SimpleNamespace(document_id="corruption-check", snapshot=damaged_snapshot, error=None),),
    )
    assert catalog.search(query="integrity")["workflows"] == []
    monkeypatch.setattr(catalog.store, "enumerate_current_checked", original_enumerate)
    monkeypatch.setattr(catalog.store, "load", lambda *_args, **_kwargs: damaged_snapshot)
    with pytest.raises(ComfyWorkflowCatalogError, match="malformed"):
        catalog.get("corruption-check")
    monkeypatch.setattr(catalog.store, "load", original_load)

    manifest = catalog.artifact_store.require(saved["workflow_artifact_id"])
    (catalog.artifact_store.root / manifest.relative_path).write_bytes(b"corrupt")
    with pytest.raises(ProductArtifactIntegrityError):
        catalog.search(query="integrity")


def _prepare_uncommitted_intent(
    catalog: ComfyWorkflowCatalog,
    *,
    workflow_id: str = "crash-window",
) -> tuple[ComfyWorkflowReferenceIntent, ProductArtifactReference]:
    workflow = json.loads(json.dumps(WORKFLOW))
    workflow["2"]["inputs"]["filename_prefix"] = f"AR/{workflow_id}"
    analysis = validate_comfy_api_workflow(workflow)
    content = json.dumps(
        workflow,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    manifest = catalog._ensure_workflow_artifact(content, analysis)
    reference = ProductArtifactReference(
        reference_id=(
            f"comfy-workflow:{workflow_id}:r1:{analysis.workflow_sha256[:16]}"
        ),
        artifact_id=manifest.artifact_id,
        owner_kind="system",
        owner_id=f"comfy-workflow:{workflow_id}",
        purpose="catalog-revision",
        created_at_ns=manifest.created_at_ns,
        retain_until_ns=None,
    )
    intent = ComfyWorkflowReferenceIntent.create(
        operation="save",
        workflow_id=workflow_id,
        expected_revision=0,
        target_revision=1,
        command_id=f"crash-{workflow_id}",
        document_sha256=hashlib.sha256(
            f"uncommitted:{workflow_id}".encode()
        ).hexdigest(),
        new_reference=reference,
        release_reference=None,
        prepared_at_ns=max(time.time_ns(), manifest.created_at_ns + 1),
    )
    assert catalog.recovery_journal.prepare(intent)
    return intent, reference


def test_catalog_saves_graph_in_product_cas_and_discovers_static_requirements(tmp_path):
    catalog = _catalog(tmp_path)

    saved = _save(catalog)

    assert saved["revision"] == 1
    assert saved["workflow_artifact_id"].startswith("sha256:")
    assert saved["analysis"] == {
        "workflow_sha256": saved["workflow_artifact_id"].removeprefix("sha256:"),
        "size_bytes": saved["analysis"]["size_bytes"],
        "node_count": 2,
        "class_type_count": 2,
        "model_reference_count": 1,
        "class_types": ["CheckpointLoaderSimple", "SaveImage"],
        "model_references": ["checkpoints/model.safetensors"],
        "live_catalog_used": False,
        "loads_weights": False,
    }
    loaded = catalog.get("portrait-base")
    assert loaded["workflow"] == WORKFLOW
    assert loaded["workflow_artifact_id"] == saved["workflow_artifact_id"]
    manifest = catalog.artifact_store.verify(saved["workflow_artifact_id"])
    assert manifest.size_bytes == saved["analysis"]["size_bytes"]
    references = catalog.artifact_store.references(manifest.artifact_id)
    assert len(references) == 1
    assert references[0].owner_id == "comfy-workflow:portrait-base"
    documents = catalog.store.enumerate_current(
        document_schema=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA
    )
    assert [item.document_id for item in documents] == ["portrait-base"]


def test_exact_save_replay_is_idempotent_and_reuse_with_other_input_conflicts(tmp_path):
    catalog = _catalog(tmp_path)
    first = _save(catalog)

    replay = _save(catalog)

    assert replay == first
    assert len(catalog.store.history("portrait-base")) == 1
    assert len(catalog.artifact_store.references(first["workflow_artifact_id"])) == 1
    with pytest.raises(ComfyWorkflowCatalogConflict, match="different workflow input"):
        _save(catalog, name="Different name")


def test_catalog_reuses_existing_singular_cas_bytes_with_other_immutable_metadata(
    tmp_path,
):
    catalog = _catalog(tmp_path)
    content = json.dumps(
        WORKFLOW,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    existing = catalog.artifact_store.put_bytes(
        content,
        media_type="application/json",
        producer="another.product-domain",
        provenance={"source": "existing"},
        metadata={},
    )

    saved = _save(catalog)

    assert saved["workflow_artifact_id"] == existing.artifact_id
    assert catalog.artifact_store.verify(existing.artifact_id) == existing


def test_oversized_catalog_projection_is_rejected_before_artifact_effect(
    tmp_path,
    monkeypatch,
):
    catalog = _catalog(tmp_path)
    monkeypatch.setattr(catalog_module, "MAX_COMFY_WORKFLOW_CATALOG_RESULT_BYTES", 128)

    with pytest.raises(ValueError, match="service response bound"):
        _save(catalog)

    assert catalog.artifact_store.enumerate_manifests() == ()
    assert (
        catalog.store.enumerate_current(
            document_schema=COMFY_WORKFLOW_CATALOG_DOCUMENT_SCHEMA
        )
        == ()
    )


def test_update_requires_exact_revision_and_replaces_only_catalog_reference(tmp_path):
    catalog = _catalog(tmp_path)
    first = _save(catalog)
    changed = json.loads(json.dumps(WORKFLOW))
    changed["2"]["inputs"]["filename_prefix"] = "AR/reusable"

    with pytest.raises(ComfyWorkflowCatalogConflict, match="revision mismatch"):
        _save(
            catalog,
            workflow=changed,
            expected_revision=7,
            idempotency_key="save-portrait-base-stale",
        )
    updated = _save(
        catalog,
        workflow=changed,
        expected_revision=1,
        idempotency_key="save-portrait-base-2",
    )

    assert updated["revision"] == 2
    assert updated["workflow_artifact_id"] != first["workflow_artifact_id"]
    assert catalog.artifact_store.references(first["workflow_artifact_id"]) == ()
    assert len(catalog.artifact_store.references(updated["workflow_artifact_id"])) == 1
    assert catalog.get("portrait-base")["workflow"] == changed


def test_concurrent_same_revision_updates_leave_only_winner_catalog_reference(tmp_path):
    seeded = _catalog(tmp_path)
    _save(seeded)
    first = ComfyWorkflowCatalog(
        DurableJobDocumentStore(tmp_path / "comfy-workflow-catalog.sqlite3"),
        ProductArtifactStore(tmp_path / "artifacts"),
    )
    second = ComfyWorkflowCatalog(
        DurableJobDocumentStore(tmp_path / "comfy-workflow-catalog.sqlite3"),
        ProductArtifactStore(tmp_path / "artifacts"),
    )
    barrier = threading.Barrier(2)

    def gated(catalog):
        original = catalog._ensure_workflow_artifact

        def ensure(content, analysis):
            manifest = original(content, analysis)
            barrier.wait(timeout=5)
            return manifest

        catalog._ensure_workflow_artifact = ensure

    gated(first)
    gated(second)
    graph_a = json.loads(json.dumps(WORKFLOW))
    graph_b = json.loads(json.dumps(WORKFLOW))
    graph_a["2"]["inputs"]["filename_prefix"] = "AR/a"
    graph_b["2"]["inputs"]["filename_prefix"] = "AR/b"

    def update(catalog, graph, key):
        return _save(
            catalog,
            workflow=graph,
            expected_revision=1,
            idempotency_key=key,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = (
            executor.submit(update, first, graph_a, "concurrent-a"),
            executor.submit(update, second, graph_b, "concurrent-b"),
        )
        outcomes = []
        for future in futures:
            try:
                outcomes.append(future.result(timeout=10))
            except ComfyWorkflowCatalogConflict as exc:
                outcomes.append(exc)

    winners = [item for item in outcomes if not isinstance(item, BaseException)]
    conflicts = [item for item in outcomes if isinstance(item, BaseException)]
    assert len(winners) == len(conflicts) == 1
    assert winners[0]["revision"] == 2
    assert "revision" in str(conflicts[0])
    loaded = seeded.get("portrait-base", include_workflow=False)
    assert loaded["workflow_artifact_id"] == winners[0]["workflow_artifact_id"]
    reference_count = sum(
        len(seeded.artifact_store.references(item.artifact_id))
        for item in seeded.artifact_store.enumerate_manifests(limit=100)
    )
    assert reference_count == 1
    assert first.recovery_journal.pending() == ()


def test_recovery_cleans_precommit_reference_and_preserves_unrelated_owner(tmp_path):
    catalog = _catalog(tmp_path)
    intent, reference = _prepare_uncommitted_intent(catalog)
    catalog.artifact_store.ensure_reference(reference)
    unrelated = ProductArtifactReference(
        reference_id="system:unrelated-reference",
        artifact_id=reference.artifact_id,
        owner_kind="system",
        owner_id="unrelated-owner",
        purpose="unrelated-purpose",
        created_at_ns=reference.created_at_ns,
        retain_until_ns=None,
    )
    catalog.artifact_store.ensure_reference(unrelated)

    recovered = _catalog(tmp_path)

    references = recovered.artifact_store.references(reference.artifact_id)
    assert references == (unrelated,)
    assert recovered.recovery_journal.pending() == ()
    with pytest.raises(KeyError):
        recovered.store.load(intent.workflow_id)


def test_recovery_before_reference_effect_is_idempotent(tmp_path):
    catalog = _catalog(tmp_path)
    _intent, reference = _prepare_uncommitted_intent(
        catalog,
        workflow_id="prepared-only",
    )

    first_restart = _catalog(tmp_path)
    second_restart = _catalog(tmp_path)

    assert first_restart.artifact_store.references(reference.artifact_id) == ()
    assert second_restart.recovery_journal.pending() == ()


def test_recovery_preserves_and_restores_reference_proven_committed(tmp_path):
    catalog = _catalog(tmp_path)
    saved = _save(catalog, workflow_id="committed-crash", idempotency_key="commit-1")
    snapshot = catalog.store.load("committed-crash")
    change = catalog.store.history("committed-crash")[0]
    reference = catalog.artifact_store.references(saved["workflow_artifact_id"])[0]
    intent = ComfyWorkflowReferenceIntent.create(
        operation="save",
        workflow_id="committed-crash",
        expected_revision=0,
        target_revision=1,
        command_id=change.command_id,
        document_sha256=snapshot.change_token,
        new_reference=reference,
        release_reference=None,
        prepared_at_ns=max(time.time_ns(), reference.created_at_ns + 1),
    )
    assert catalog.recovery_journal.prepare(intent)
    assert catalog.artifact_store.remove_reference(
        reference.reference_id,
        expected_artifact_id=reference.artifact_id,
    )

    recovered = _catalog(tmp_path)

    assert recovered.artifact_store.references(reference.artifact_id) == (reference,)
    assert recovered.recovery_journal.pending() == ()
    assert recovered.get("committed-crash")["workflow"] == WORKFLOW


def test_restart_finishes_committed_update_prior_reference_release(
    tmp_path,
    monkeypatch,
):
    catalog = _catalog(tmp_path)
    first = _save(catalog)
    prior_reference = catalog.artifact_store.references(first["workflow_artifact_id"])[
        0
    ]
    changed = json.loads(json.dumps(WORKFLOW))
    changed["2"]["inputs"]["filename_prefix"] = "AR/post-commit-crash"
    original_remove = catalog._remove_exact_reference_if_inactive

    def fail_prior_release(reference, *, active_reference):
        if reference == prior_reference:
            raise OSError("simulated power loss before prior release")
        return original_remove(reference, active_reference=active_reference)

    monkeypatch.setattr(
        catalog,
        "_remove_exact_reference_if_inactive",
        fail_prior_release,
    )
    updated = _save(
        catalog,
        workflow=changed,
        expected_revision=1,
        idempotency_key="update-before-release-crash",
    )
    assert updated["revision"] == 2
    assert catalog.recovery_journal.pending()
    assert (
        catalog.artifact_store.get_reference(prior_reference.reference_id) is not None
    )

    recovered = _catalog(tmp_path)

    assert recovered.recovery_journal.pending() == ()
    assert recovered.artifact_store.get_reference(prior_reference.reference_id) is None
    assert (
        len(recovered.artifact_store.references(updated["workflow_artifact_id"])) == 1
    )


def test_restart_finishes_committed_delete_reference_release(tmp_path, monkeypatch):
    catalog = _catalog(tmp_path)
    saved = _save(catalog, workflow_id="delete-crash", idempotency_key="delete-seed")
    reference = catalog.artifact_store.references(saved["workflow_artifact_id"])[0]

    def fail_delete_release(_reference, *, active_reference):
        assert active_reference is None
        raise OSError("simulated power loss before delete release")

    monkeypatch.setattr(
        catalog,
        "_remove_exact_reference_if_inactive",
        fail_delete_release,
    )
    deleted = catalog.delete(
        workflow_id="delete-crash",
        expected_revision=1,
        idempotency_key="delete-crash-1",
        confirmation="delete:delete-crash:1",
    )
    assert deleted["deleted"] is True
    assert catalog.recovery_journal.pending()
    assert catalog.artifact_store.get_reference(reference.reference_id) == reference

    recovered = _catalog(tmp_path)

    assert recovered.recovery_journal.pending() == ()
    assert recovered.artifact_store.get_reference(reference.reference_id) is None
    assert recovered.store.load("delete-crash", include_deleted=True).deleted is True


def test_interrupted_recovery_replays_exact_cleanup_once(tmp_path, monkeypatch):
    catalog = _catalog(tmp_path)
    _intent, reference = _prepare_uncommitted_intent(
        catalog,
        workflow_id="interrupted-cleanup",
    )
    catalog.artifact_store.ensure_reference(reference)
    original_remove = ProductArtifactStore.remove_reference
    interrupted = False

    def remove_then_interrupt(store, reference_id, **kwargs):
        nonlocal interrupted
        result = original_remove(store, reference_id, **kwargs)
        if reference_id == reference.reference_id and not interrupted:
            interrupted = True
            raise KeyboardInterrupt("simulated power loss after exact removal")
        return result

    monkeypatch.setattr(ProductArtifactStore, "remove_reference", remove_then_interrupt)
    with pytest.raises(KeyboardInterrupt, match="simulated power loss"):
        _catalog(tmp_path)
    assert catalog.recovery_journal.pending()
    monkeypatch.setattr(ProductArtifactStore, "remove_reference", original_remove)

    recovered = _catalog(tmp_path)

    assert recovered.artifact_store.references(reference.artifact_id) == ()
    assert recovered.recovery_journal.pending() == ()


def test_recovery_is_serialized_across_concurrent_catalog_authorities(tmp_path):
    catalog = _catalog(tmp_path)
    _intent, reference = _prepare_uncommitted_intent(
        catalog,
        workflow_id="concurrent-recovery",
    )
    catalog.artifact_store.ensure_reference(reference)
    barrier = threading.Barrier(2)

    def restart():
        barrier.wait(timeout=5)
        return _catalog(tmp_path)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = (executor.submit(restart), executor.submit(restart))
        recovered = [future.result(timeout=10) for future in futures]

    assert recovered[0].artifact_store.references(reference.artifact_id) == ()
    assert all(item.recovery_journal.pending() == () for item in recovered)


def test_recovery_fails_closed_on_same_id_with_different_owner(tmp_path):
    catalog = _catalog(tmp_path)
    _intent, reference = _prepare_uncommitted_intent(
        catalog,
        workflow_id="owner-conflict",
    )
    conflicting = ProductArtifactReference(
        reference_id=reference.reference_id,
        artifact_id=reference.artifact_id,
        owner_kind="system",
        owner_id="comfy-workflow:other-owner",
        purpose="catalog-revision",
        created_at_ns=reference.created_at_ns,
        retain_until_ns=None,
    )
    catalog.artifact_store.ensure_reference(conflicting)

    with pytest.raises(ProductArtifactConflict, match="another owner"):
        _catalog(tmp_path)

    assert catalog.artifact_store.references(reference.artifact_id) == (conflicting,)
    assert catalog.recovery_journal.pending()


def test_list_events_and_exact_delete_are_bounded_and_durable(tmp_path):
    catalog = _catalog(tmp_path)
    _save(catalog, workflow_id="alpha", idempotency_key="save-alpha")
    _save(catalog, workflow_id="beta", idempotency_key="save-beta")

    first_page = catalog.list(limit=1)

    assert [item["workflow_id"] for item in first_page["workflows"]] == ["alpha"]
    assert first_page["workflows"][0]["analysis"]["class_type_count"] == 2
    assert "class_types" not in first_page["workflows"][0]["analysis"]
    assert "model_references" not in first_page["workflows"][0]["analysis"]
    assert first_page["has_more"] is True
    second_page = catalog.list(after_workflow_id=first_page["next_cursor"], limit=1)
    assert [item["workflow_id"] for item in second_page["workflows"]] == ["beta"]
    assert "workflow" not in second_page["workflows"][0]

    with pytest.raises(ValueError, match="exact revision confirmation"):
        catalog.delete(
            workflow_id="beta",
            expected_revision=1,
            idempotency_key="delete-beta",
            confirmation="delete-beta",
        )
    deleted = catalog.delete(
        workflow_id="beta",
        expected_revision=1,
        idempotency_key="delete-beta",
        confirmation="delete:beta:1",
    )
    replay = catalog.delete(
        workflow_id="beta",
        expected_revision=1,
        idempotency_key="delete-beta",
        confirmation="delete:beta:1",
    )

    assert deleted == replay
    assert deleted["revision"] == 2
    assert deleted["deleted"] is True
    assert [item["workflow_id"] for item in catalog.list()["workflows"]] == ["alpha"]
    events = catalog.events("beta", after_revision=0, limit=10)
    assert [item["event_type"] for item in events["events"]] == [
        "comfy.workflow_catalog.created",
        "comfy.workflow_catalog.deleted",
    ]
    assert events["next_revision"] == 2
    assert events["has_more"] is False
    with pytest.raises(ValueError, match="exact revision confirmation"):
        catalog.delete(
            workflow_id="beta",
            expected_revision=1,
            idempotency_key="delete-beta",
            confirmation="delete:beta:2",
        )
    with pytest.raises(KeyError):
        catalog.delete(
            workflow_id="beta",
            expected_revision=2,
            idempotency_key="delete-beta",
            confirmation="delete:beta:2",
        )


def test_catalog_is_composed_on_authenticated_comfy_workflow_service_without_comfy(
    tmp_path,
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    runtime = ComfyWorkflowRuntime(
        DurableJobDocumentStore(tmp_path / "comfy-operations.sqlite3"),
        artifacts,
        _NoInstances(),
    )
    catalog = ComfyWorkflowCatalog(
        DurableJobDocumentStore(tmp_path / "comfy-catalog.sqlite3"),
        artifacts,
    )
    registry = build_application_service_registry(
        build_comfy_application_service_bindings(runtime, catalog=catalog)
    )
    context = ApplicationServiceContext(
        "catalog-route-request",
        ApplicationPrincipal.internal("operator-one", ("comfy:invoke",)),
    )

    saved = registry.invoke(
        "comfy.workflows",
        context,
        {
            "action": "catalog_save",
            "workflow_id": "route-workflow",
            "name": "Route Workflow",
            "description": "No private Comfy process is needed.",
            "tags": ["static"],
            "workflow": WORKFLOW,
            "expected_revision": 0,
            "idempotency_key": "route-save-1",
        },
    )
    listed = registry.invoke(
        "comfy.workflows",
        context,
        {"action": "catalog_list", "limit": 10},
    )
    searched = registry.invoke(
        "comfy.workflows",
        context,
        {"action": "catalog_search", "query": "PRIVATE COMFY", "limit": 10},
    )
    loaded = registry.invoke(
        "comfy.workflows",
        context,
        {
            "action": "catalog_get",
            "workflow_id": "route-workflow",
            "include_workflow": True,
        },
    )

    assert saved.ok
    assert saved.result["analysis"]["loads_weights"] is False
    assert listed.ok
    assert [item["workflow_id"] for item in listed.result["workflows"]] == [
        "route-workflow"
    ]
    assert searched.ok
    assert [item["workflow_id"] for item in searched.result["workflows"]] == [
        "route-workflow"
    ]
    assert tuple(searched.result["workflows"][0]["matched_fields"]) == (
        "description",
    )
    assert loaded.ok
    assert loaded.result["workflow"]["1"]["class_type"] == "CheckpointLoaderSimple"
    assert loaded.result["workflow"]["2"]["inputs"]["images"] == ("1", 0)
    assert runtime.list_instances() == ()


@pytest.mark.parametrize("workflow_id", ["../escape", "folder/name", "bad\\name"])
def test_catalog_refuses_path_like_workflow_selectors(tmp_path, workflow_id):
    with pytest.raises(ValueError, match="opaque identifier"):
        _save(_catalog(tmp_path), workflow_id=workflow_id)
