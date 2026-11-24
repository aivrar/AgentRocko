from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.product_application_services import build_core_product_application_services
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_comfy_api import PNG


def _read(registry, artifact_id):
    return registry.invoke("artifacts.read", ApplicationServiceContext("image-check",
        ApplicationPrincipal.internal("operator-one", ("artifacts:read",))),
        {"action": "image_validate", "artifact_id": artifact_id})


def test_image_check_returns_only_verified_metadata_and_rejects_corrupted_blob(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    saved = store.put_bytes(PNG, media_type="image/png", producer="image-check-test")
    registry = build_core_product_application_services(lambda: {"status": "ready"}, artifact_store=store)
    result = _read(registry, saved.artifact_id)
    assert result.ok, result.error_message
    assert dict(result.result) == {"artifact_id": saved.artifact_id, "sha256": saved.sha256,
        "media_type": "image/png", "size_bytes": len(PNG), "validation": "signature_and_integrity"}
    # Exercise the exact UI GET route, including decoded path identity.
    import json
    from urllib.parse import quote
    from agent_rocko.application_service_http import ApplicationServiceHttpAdapter
    from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressBindPolicy
    from .test_application_service_http import _request
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    token = authority.issue_credential("image-client", "operator-one", ("artifacts:read",)).bearer_token
    adapter = ApplicationServiceHttpAdapter(registry, authority, RemoteIngressBindPolicy())
    response = adapter.handle(_request(token, path=f"/api/v1/artifacts/{quote(saved.artifact_id, safe='')}", query="action=image_validate"))
    assert response.status == 200, response.body
    assert json.loads(response.body)["result"]["validation"] == "signature_and_integrity"
    blob = store.root / saved.relative_path
    blob.write_bytes(PNG[:-1] + bytes([PNG[-1] ^ 1]))
    rejected = _read(registry, saved.artifact_id)
    assert rejected.status == 500 and rejected.error_code == "artifacts.integrity_failed"


def test_image_check_rejects_spoofed_types_and_over_limit_before_verification(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts")
    registry = build_core_product_application_services(lambda: {"status": "ready"}, artifact_store=store)
    for content, media_type in ((b"%PDF-spoofed", "image/png"), (b"RIFF1234WAVEdata", "image/webp"),
                                (PNG, "text/plain")):
        saved = store.put_bytes(content, media_type=media_type, producer="image-check-test")
        result = _read(registry, saved.artifact_id)
        assert result.status == 400 and result.error_code == "artifacts.image_invalid"
    monkeypatch.setattr("agent_rocko.image_artifact_validation.MAX_IMAGE_BYTES", 16)
    saved = store.put_bytes(PNG + b"large", media_type="image/png", producer="image-check-test")
    def no_large_read(*args, **kwargs):
        raise AssertionError("Oversized image must be rejected before hashing/reading")
    monkeypatch.setattr(store, "verify", no_large_read)
    assert _read(registry, saved.artifact_id).status == 400
