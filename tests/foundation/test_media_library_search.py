from __future__ import annotations

import hashlib
import threading

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.artifact_curation import (
    ArtifactCurationBatch,
    ArtifactCurationCommandItem,
    ArtifactCurationDesired,
)
from agent_rocko.product_application_services import build_core_product_application_services
from agent_rocko.product_artifacts import (
    ProductArtifactCancellationError,
    ProductArtifactConflict,
    ProductArtifactStore,
)


@pytest.fixture
def library(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    # Put the searchable item beyond the general artifact directory's first
    # hash-ordered page. Media search must filter the complete collection.
    contents = sorted(
        (f"media-search-{index}".encode() for index in range(40)),
        key=lambda content: hashlib.sha256(content).hexdigest(),
    )
    manifests = [
        store.put_bytes(
            content,
            media_type="audio/wav" if index == 39 else "text/plain",
            producer="late_literal_marker" if index == 39 else "search-test",
            operation_id="operation-final" if index == 39 else None,
            job_id="job-final" if index == 39 else None,
            # "label" is a display-name field (media_library_filters.NAME_PATHS) and is searched by design; a key that
            # is not displayed is the hidden metadata this test proves is never searchable.
            metadata={"private_note": "private-metadata"},
            created_at_ns=1_000_000 + index,
        )
        for index, content in enumerate(contents)
    ]
    return store, manifests


def curate(store, artifact_id, principal="owner"):
    state = store.get_curation(principal, artifact_id)
    store.apply_curation_batch(
        principal,
        ArtifactCurationBatch((ArtifactCurationCommandItem(
            artifact_id, state.revision, state.change_token,
            ArtifactCurationDesired(("Favorite",), ("Outputs",), "private-note", True),
        ),)),
        idempotency_key="search-curation",
        changed_at_ns=1_000_000,
    )


def test_media_search_filters_the_collection_before_paging(library):
    store, manifests = library
    assert manifests[-1] not in store.enumerate_manifests(limit=24)
    for query in ("LATE_literal", "audio/", "operation-final", "job-final", manifests[-1].sha256):
        page, revision = store.enumerate_media_page("owner", query=query, family="audio", limit=1)
        assert page.manifests == (manifests[-1],)
        assert revision == 0
    for query in ("%", "literalXmarker", "private-metadata", "' OR 1=1 --"):
        assert not store.enumerate_media_page("owner", query=query)[0].manifests
    assert not store.enumerate_media_page("owner", query="late", family="text")[0].manifests
    cursor = None
    found = []
    while True:
        page, _ = store.enumerate_media_page("owner", query="search-test", after_artifact_id=cursor, limit=7)
        if not page.manifests:
            break
        found.extend(page.manifests)
        cursor = page.manifests[-1].artifact_id
    assert found == list(reversed(manifests[:-1]))


def test_media_pages_use_exact_newest_keyset_across_restart_and_ties(tmp_path):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root)
    records = (
        (b"media-old", 10), (b"media-new", 30),
        (b"media-tie-a", 20), (b"media-tie-b", 20),
    )
    manifests = [
        store.put_bytes(content, media_type="video/mp4", producer="media-test",
                        created_at_ns=created)
        for content, created in records
    ]
    # Source485 uses schema v4 without this additive media-order index.
    # Opening its retained database must build the index without data migration.
    with store._connection() as connection:
        connection.execute("DROP INDEX product_artifact_created")
    store = ProductArtifactStore(root)
    expected = sorted(manifests, key=lambda item: (item.created_at_ns, item.artifact_id),
                      reverse=True)
    assert expected[0] == manifests[1]
    observed = []
    cursor = None
    while True:
        page, _ = store.enumerate_media_page("owner", family="video",
                                             after_artifact_id=cursor, limit=1)
        if not page.manifests:
            break
        observed.extend(page.manifests)
        cursor = page.manifests[-1].artifact_id
        store = ProductArtifactStore(root)
    assert observed == expected
    with pytest.raises(ProductArtifactConflict, match="cursor"):
        store.enumerate_media_page("owner", after_artifact_id="sha256:" + "0" * 64)


def test_media_search_organization_is_caller_scoped_and_revisions_guard_pages(library):
    store, manifests = library
    initial, overlay = store.enumerate_media_page("owner")
    curate(store, manifests[-1].artifact_id)
    filters = {"query": "late", "tag": "favorite", "collection": "outputs", "pinned": True}
    assert store.enumerate_media_page("owner", **filters)[0].manifests == (manifests[-1],)
    assert not store.enumerate_media_page("another-owner", **filters)[0].manifests
    assert not store.enumerate_media_page("owner", query="private-note")[0].manifests
    with pytest.raises(ProductArtifactConflict):
        store.enumerate_media_page("owner", expected_curation_revision=overlay)
    store.put_bytes(b"new item", media_type="model/example", producer="search-test")
    with pytest.raises(ProductArtifactConflict):
        store.enumerate_media_page("owner", expected_artifact_inventory_revision=initial.revision)
    assert len(store.enumerate_media_page("owner", family="other")[0].manifests) == 1
    assert not store.enumerate_media_page("owner", family="data")[0].manifests


def test_sparse_media_scan_cancels_inside_sql_and_leaves_store_usable(library):
    store, manifests = library
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1
        return calls > 1

    with pytest.raises(ProductArtifactCancellationError):
        store.enumerate_media_page("owner", query="absent-sparse-result", cancel_check=cancel)
    assert calls == 2
    assert store.enumerate_media_page("owner", query="late")[0].manifests == (manifests[-1],)


def test_media_service_bounds_summaries_scope_and_snapshot(library):
    store, manifests = library
    registry = build_core_product_application_services(lambda: {"status": "ready"}, artifact_store=store)

    def context(scopes=("artifacts:read",), cancellation=None):
        return ApplicationServiceContext(
            "media-search-request", ApplicationPrincipal("owner", "http", scopes, True, True),
            cancel_event=cancellation,
        )

    def read(**fields):
        return registry.invoke("artifacts.read", context(), {"action": "media_page", **fields})

    first = read(limit=7)
    assert first.ok
    assert len(first.result["artifacts"]) == 7
    assert first.result["has_more"] is True
    assert first.result["next_after_artifact_id"] == manifests[-7].artifact_id
    last = read(query="late", family="audio", limit=1)
    assert last.ok
    assert last.result["has_more"] is False
    assert last.result["next_after_artifact_id"] is None
    assert last.result["artifacts"][0]["artifact_id"] == manifests[-1].artifact_id
    assert not {"provenance", "metadata", "relative_path", "curation"} & last.result["artifacts"][0].keys()
    denied = registry.invoke("artifacts.read", context(()), {"action": "media_page"})
    assert denied.status == 403
    for fields in ({"query": "x" * 513}, {"query": "\n"}, {"family": "bogus"},
                   {"limit": 100}, {"limit": True}, {"principal_id": "another-owner"}):
        assert read(**fields).status == 400
    event = threading.Event()
    event.set()
    cancelled = registry.invoke("artifacts.read", context(cancellation=event), {"action": "media_page"})
    assert not cancelled.ok
    store.put_bytes(b"invalidate page", media_type="text/plain", producer="search-test")
    stale = read(after_artifact_id=first.result["next_after_artifact_id"],
                 expected_artifact_inventory_revision=first.result["artifact_inventory_revision"])
    assert stale.status == 409


def test_media_search_contract_declares_query_and_family():
    from agent_rocko.api_contracts import generate_openapi_document

    operation = generate_openapi_document()["paths"]["/api/v1/artifacts/curation"]["get"]
    parameters = {item["name"]: item["schema"] for item in operation["parameters"] if "name" in item}
    assert "media_page" in parameters["action"]["enum"]
    assert parameters["query"]["maxLength"] == 512
    assert "audio" in parameters["family"]["enum"]
