"""Saved Speech discovery without a private worker, new jobs or widened ownership."""
import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceRegistry,
    declare_application_service_catalog, load_application_service_catalog,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.tts_application_services import (
    TtsApplicationOperationAuthority, build_tts_application_service_bindings,
)


def setup(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "speech.sqlite3")
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_tts_application_service_bindings(None, ProductArtifactStore(tmp_path / "artifacts"), store):
        registry.bind(binding.capability_id, binding.handler, binding.status_provider, binding.stream_handler)
    registry.freeze()
    return registry, TtsApplicationOperationAuthority(store)


def context(owner="capsule/speech", scopes=("tts:invoke",)):
    return ApplicationServiceContext("speech-history-read", ApplicationPrincipal.internal(owner, scopes))


def save(authority, operation_id, owner="capsule/speech"):
    reservation, _ = authority.reserve(
        operation_id=operation_id, owner_id=owner, idempotency_key=f"key-{operation_id}",
        capability_id="tts.synthesize", action="submit", request={"text": "Private words"}, model="kokoro",
    )
    return authority.transition(reservation, "completed", donor_job_id="private-job-id", result={"private_token": "never disclose"})


def test_history_reads_confirmed_submission_without_contacting_worker(tmp_path):
    registry, authority = setup(tmp_path)
    saved = save(authority, "welcome-receipt")
    # Discovery reads the independently durable receipt; no chat runner is invoked.
    result = registry.invoke("tts.synthesize", context(), {"action": "history"})
    assert result.ok, result.as_dict()
    assert result.result["read_only"] and result.result["polls_private_worker"] is False
    assert result.as_dict()["result"]["operations"] == [{
        "operation_id": "welcome-receipt", "action": "submit", "model": "kokoro",
        "submission_state": "completed", "private_job_confirmed": True,
        "artifact_ids": [], "artifact_count": 0,
        "created_at_ns": saved.created_at_ns, "updated_at_ns": saved.updated_at_ns,
    }]
    assert authority.store.load("tts:welcome-receipt") == saved


def test_history_pages_only_this_owner_and_survives_store_reopen(tmp_path):
    registry, authority = setup(tmp_path)
    for operation_id, owner in [("a", "capsule/speech"), ("b-private", "capsule/other"),
                                ("c", "capsule/speech"), ("d-private", "Capsule/speech"),
                                ("e", "capsule/speech")]:
        save(authority, operation_id, owner)
    registry, _ = setup(tmp_path)
    first = registry.invoke("tts.synthesize", context(), {"action": "history", "limit": 2}).result
    assert [r["operation_id"] for r in first["operations"]] == ["a", "c"]
    assert first["has_more"] and first["next_cursor"] == "c"
    last = registry.invoke("tts.synthesize", context(), {"action": "history", "limit": 2, "after_operation_id": "c"}).result
    assert [r["operation_id"] for r in last["operations"]] == ["e"]
    assert last["has_more"] is False and last["next_cursor"] is None
    assert registry.invoke("tts.synthesize", context("unknown"), {"action": "history"}).as_dict()["result"]["operations"] == []


@pytest.mark.parametrize("payload", [
    {"action": "history", "owner_id": "capsule/other"},
    {"action": "history", "limit": True},
    {"action": "history", "limit": 0},
    {"action": "history", "limit": 51},
    {"action": "history", "after_operation_id": ""},
    {"action": "history", "after_operation_id": 42},
])
def test_history_rejects_owner_override_and_invalid_page_requests(tmp_path, payload):
    registry, _ = setup(tmp_path)
    result = registry.invoke("tts.synthesize", context(), payload)
    assert result.ok is False


def test_history_still_requires_existing_invoke_scope(tmp_path):
    registry, authority = setup(tmp_path)
    save(authority, "welcome")
    result = registry.invoke("tts.synthesize", context(scopes=()), {"action": "history"})
    assert result.ok is False
