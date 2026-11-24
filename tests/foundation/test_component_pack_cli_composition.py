from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_rocko.cli import _build_component_pack_service
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.hugging_face_access import HuggingFaceAccess
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.provider_credentials import ProviderCredentialAuthority
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


def _vector(*, network_receive: int = 0) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=0,
        ram_bytes=0,
        process_slots=0,
        io_read_bytes_per_second=0,
        io_write_bytes_per_second=0,
        vram_bytes_by_device={},
        network_receive_bytes_per_second=network_receive,
    )


def _runtime(tmp_path, *, h2: bool = True, profile: bool = True, lease: int = 600):
    operation_log = OperationDebugLog(tmp_path / "logs")
    zero = _vector()
    broker = (
        GlobalResourceBroker(
            tmp_path / "state" / "resources.sqlite3",
            ResourceBudget(_vector(network_receive=10_000), zero, zero),
        )
        if h2
        else None
    )
    configuration = (
        SimpleNamespace(
            owner_instance_id="agent-rocko.test-product",
            lease_duration_seconds=lease,
            activity_resources=(
                {"component_download": _vector(network_receive=100)}
                if profile
                else {}
            ),
        )
        if h2
        else None
    )
    composition = SimpleNamespace(
        instance_id="distro-test",
        state_root=tmp_path / "state",
        operation_log=operation_log,
        resource_broker=broker,
        resource_configuration=configuration,
    )
    authority = OptionalComponentStateAuthority(
        composition.state_root,
        operation_log=operation_log,
    )
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    return composition, authority, artifacts


def test_live_product_composes_pack_acquisition_from_existing_h2_profile(
    tmp_path, monkeypatch
):
    composition, authority, artifacts = _runtime(tmp_path)
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("AR_CACHE_ROOT", str(cache_root))
    monkeypatch.setattr("agent_rocko.cli.load_component_pack_locks", lambda: {})
    access = HuggingFaceAccess(
        ProviderCredentialAuthority(composition.state_root / "credentials")
    )
    access.save("hf_TestToken123")

    manager = _build_component_pack_service(composition, authority, artifacts, access)

    assert manager.acquisition_available is True
    assert manager.legacy_artifact_store is artifacts
    assert manager.artifact_store.root == composition.state_root / "component-pack-views/.component-pack-cas"
    assert manager.artifact_store.read_only_blobs is True
    assert manager.qualified_pack_ids == ()
    assert manager.acquirer.broker is composition.resource_broker
    assert manager.acquirer.operation_log is composition.operation_log
    assert manager.acquirer.cache_root == cache_root / "component-packs"
    assert manager.artifact_provider.cache_root == cache_root / "component-packs"
    assert manager.acquirer.downloader_factory(("huggingface.co",)).hugging_face_token == "hf_TestToken123"
    access.clear()
    assert manager.acquirer.downloader_factory(("huggingface.co",)).hugging_face_token is None
    assert (
        manager.acquisition_request_factory.owner_instance_id
        == "agent-rocko.test-product"
    )
    assert (
        manager.acquisition_request_factory.requested
        is composition.resource_configuration.activity_resources[
            "component_download"
        ]
    )
    request = manager.acquisition_request_factory(
        "d" * 64,
        "pack-composition-test",
        1,
        300,
    )
    assert request.owner_instance_id == "agent-rocko.test-product"
    assert request.operation_id == "pack-composition-test"
    assert request.workload_kind == "system"
    assert request.requested.network_receive_bytes_per_second == 100
    assert request.lease_duration_ns == 600 * 1_000_000_000
    assert not cache_root.exists()
    event = composition.operation_log.tail(
        limit=1, event_type="components.pack.acquisition.composed"
    )[0]
    assert event["details"] == {
        "acquisition_available": True,
        "qualified_pack_count": 0,
        "reason": "ready_no_qualified_locks",
        "h2_broker_available": True,
        "component_download_profile_available": True,
    }


@pytest.mark.parametrize(
    ("h2", "profile", "lease", "reason"),
    (
        (False, False, 600, "h2_disabled"),
        (True, False, 600, "component_download_profile_unavailable"),
        (True, True, 5, "component_download_lease_too_short"),
    ),
)
def test_pack_acquisition_truthfully_defers_without_safe_h2_inputs(
    tmp_path, monkeypatch, h2, profile, lease, reason
):
    composition, authority, artifacts = _runtime(
        tmp_path, h2=h2, profile=profile, lease=lease
    )
    monkeypatch.setattr("agent_rocko.cli.load_component_pack_locks", lambda: {})

    manager = _build_component_pack_service(composition, authority, artifacts)

    assert manager.acquisition_available is False
    event = composition.operation_log.tail(
        limit=1, event_type="components.pack.acquisition.composed"
    )[0]
    assert event["details"]["reason"] == reason
    assert event["outcome"] == "deferred"


def test_pack_composition_rejects_partial_h2_authority(tmp_path, monkeypatch):
    composition, authority, artifacts = _runtime(tmp_path)
    composition.resource_configuration = None
    monkeypatch.setattr("agent_rocko.cli.load_component_pack_locks", lambda: {})

    with pytest.raises(RuntimeError, match="matching H2 broker"):
        _build_component_pack_service(composition, authority, artifacts)
