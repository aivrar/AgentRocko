from __future__ import annotations

import base64
import hashlib
from types import MappingProxyType

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.component_packs import component_pack_lock_sha256
from tests.foundation.test_component_pack_acquisition import _runtime


def _harness(tmp_path):
    manager, acquirer, _, _, factory, lock, data, _ = _runtime(tmp_path, bundled_sbom=True)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    handler = next(b.handler for b in build_component_application_service_bindings(
        manager.state_authority, pack_manager=manager
    ) if b.capability_id == "components.manage")
    # The same immutable request shape used by the application dispatcher.
    def call(phase, *, owner="alice", **fields):
        context = ApplicationServiceContext(
            "upload-test", ApplicationPrincipal.internal(owner, ("components:manage",))
        )
        return handler(context, MappingProxyType({
            "action": "pack_file_upload", "phase": phase, "entry_id": "cli.codex",
            "file_index": 0, "lock_sha256": component_pack_lock_sha256(lock),
            "upload_id": "vme-upload-" + "a" * 32, **fields,
        }))
    begin = dict(reviewed_bundle=review, accepted_license_sha256=review["required_license_acceptances"], confirmed=True)
    chunk = dict(offset=0, data_base64=base64.b64encode(data).decode(), chunk_sha256=hashlib.sha256(data).hexdigest())
    return manager, acquirer, factory, data, call, begin, chunk


def test_local_package_upload_reuses_verified_bytes_without_download_or_implicit_install(tmp_path):
    manager, acquirer, factory, data, call, begin, chunk = _harness(tmp_path)
    assert call("begin", **begin)["bytes_received"] == 0
    assert call("chunk", **chunk)["bytes_received"] == len(data)
    # Retrying an acknowledged offset is harmless; a lost response never duplicates bytes.
    assert call("chunk", **chunk)["bytes_received"] == len(data)
    result = call("finish")
    assert result["verified"] is True
    assert manager.artifact_store.get(result["artifact_id"]) is None
    assert call("finish") == result
    assert (acquirer.cache_root / "sha256" / result["artifact_id"][7:9] / result["artifact_id"][7:]).read_bytes() == data
    assert not manager.install_root.exists()
    receipt = manager.acquire(begin["reviewed_bundle"], accepted_license_sha256=begin["accepted_license_sha256"],
                              confirmed=True, operation_id="local-file-test")
    assert receipt["downloaded_blob_count"] == 0
    assert factory.download_calls == []
    installed = manager.install(begin["reviewed_bundle"], accepted_license_sha256=begin["accepted_license_sha256"],
                                confirmed=True, operation_id="local-install-test")
    assert installed["review_sha256"] == begin["reviewed_bundle"]["review_sha256"]
    assert (manager.install_root / "components/cli.codex/bin/codex").read_bytes() == data


def test_local_package_upload_fences_identity_consent_content_and_abort(tmp_path):
    manager, acquirer, _, data, call, begin, chunk = _harness(tmp_path)
    for changed in ({"confirmed": False}, {"accepted_license_sha256": {}}, {"lock_sha256": "0" * 64}):
        with pytest.raises(ApplicationServiceError):
            call("begin", **(begin | changed))
    assert not (acquirer.cache_root / ".uploads").exists()
    call("begin", **begin)
    with pytest.raises(ApplicationServiceError) as denied:
        call("chunk", owner="bob", **chunk)
    assert denied.value.status == 404
    wrong = b"x" * len(data)
    call("chunk", offset=0, data_base64=base64.b64encode(wrong).decode(), chunk_sha256=hashlib.sha256(wrong).hexdigest())
    with pytest.raises(ApplicationServiceError, match="acquisition failed"):
        call("finish")
    assert not (acquirer.cache_root / "sha256").exists()
    assert manager.artifact_store.get("sha256:" + hashlib.sha256(wrong).hexdigest()) is None


def test_local_package_upload_abort_removes_private_staging(tmp_path):
    _, acquirer, _, _, call, begin, chunk = _harness(tmp_path)
    call("begin", **begin)
    call("chunk", **chunk)
    assert call("abort")["state"] == "aborted"
    assert not list((acquirer.cache_root / ".uploads").glob("*.part"))
    with pytest.raises(ApplicationServiceError):
        call("finish")
