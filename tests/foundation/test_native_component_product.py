from __future__ import annotations

from pathlib import Path
import copy
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.native_component_product import (
    QUALIFIED_GITHUB_ARTIFACT_HOSTS,
    QUALIFIED_XAI_ARTIFACT_HOSTS,
    NativeComponentProductError,
    NativeComponentProductService,
    validate_native_component_review_bundle,
)
from agent_rocko.qualified_native_component import (
    resolve_qualified_native_component_lock,
)
from agent_rocko.resource_contracts import ResourceVector


def _vector(*, processes: int = 0, network_receive: int = 0) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=100 if processes else 0,
        ram_bytes=64_000_000 if processes else 0,
        process_slots=processes,
        io_read_bytes_per_second=1_000_000 if processes else 0,
        io_write_bytes_per_second=1_000_000,
        vram_bytes_by_device={},
        network_receive_bytes_per_second=network_receive,
    )


def _service(tmp_path: Path) -> NativeComponentProductService:
    # Exercise the archive driver with a pre-SDK catalog, as retained releases and receipts used it.
    from agent_rocko.optional_components import load_optional_component_catalog
    catalog = load_optional_component_catalog()
    for row in catalog["components"]:
        if row["id"] in {"cli.codex", "cli.grok"}:
            source = f"config/product/component-locks/{row['id']}-linux-x86_64.json"
            _, lock = resolve_qualified_native_component_lock(source)
            row["install_method"] = "native_archive"
            row["compatibility"]["environment"] = "native_executable"
            row["target"].update(version=lock.target_version, ref=lock.target_ref, source=source,
                                 qualification_status="qualified")
            row["estimate"]["download_bytes"] = lock.artifact_bytes
    return NativeComponentProductService(
        catalog=catalog,
        state_root=tmp_path / "state",
        cache_root=tmp_path / "cache",
        log_root=tmp_path / "logs",
        install_root=tmp_path / "components",
    )


ROOT = Path(__file__).resolve().parents[2]
REVIEW_SCHEMA_PATH = (
    ROOT / "contracts/product/native-component-review-bundle.schema.json"
)
PLAN_SCHEMA_PATH = ROOT / "contracts/product/optional-component-plan.schema.json"


def _review_validator() -> Draft202012Validator:
    review_schema = json.loads(REVIEW_SCHEMA_PATH.read_text(encoding="utf-8"))
    plan_schema = json.loads(PLAN_SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(plan_schema)
    Draft202012Validator.check_schema(review_schema)
    registry = Registry().with_resource(
        plan_schema["$id"],
        Resource.from_contents(plan_schema, default_specification=DRAFT202012),
    )
    return Draft202012Validator(review_schema, registry=registry)


def test_product_plan_binds_current_catalog_lock_without_runtime_composition(
    tmp_path: Path,
):
    service = _service(tmp_path)
    assert service.qualified_component_ids == (
        "cli.codex",
        "cli.grok",
        "inference.beellama",
        "inference.ik-llama",
        "inference.llama-cpp.buun",
        "inference.llama-cpp.expert-cache",
        "inference.llama-cpp.prism",
        "inference.llama-cpp.rotor",
        "inference.llama-cpp.stock",
        "inference.llama-cpp.stock-cuda",
        "inference.llama-cpp.stock-next",
        "inference.llamampere",
        "inference.ninfer-3090",
        "tts.audiocpp",
        "vme.audio.fluidsynth",
    )
    bundle = service.plan("cli.codex")

    assert bundle["schema_version"] == 1
    assert bundle["component_id"] == "cli.codex"
    assert len(bundle["qualified_lock_sha256"]) == 64
    assert bundle["artifact"]["source_origin"] == "https://github.com"
    assert bundle["reviewed_plan"]["selected_components"] == ["cli.codex"]
    assert bundle["reviewed_plan"]["executes_commands"] is False
    assert bundle["executes_commands"] is False
    _review_validator().validate(bundle)
    assert not (tmp_path / "state/components/installed-state.json").exists()


def test_bundled_cuda_review_is_explicit_and_schema_valid_without_network(tmp_path):
    service = _service(tmp_path)
    bundle = service.plan("inference.llama-cpp.stock-cuda")
    assert bundle["schema_version"] == 2
    assert bundle["artifact"]["source_origin"] == "ar-bundled://product"
    assert bundle["executes_commands"] is False
    _review_validator().validate(bundle)
    assert not (tmp_path / "state/components/installed-state.json").exists()


def test_expensive_native_review_binds_explicit_confirmation(tmp_path: Path):
    service = _service(tmp_path)

    unconfirmed = service.plan("inference.llama-cpp.stock")
    confirmed = service.plan(
        "inference.llama-cpp.stock",
        confirm_expensive=True,
    )

    assert unconfirmed["reviewed_plan"]["confirmation"]["required"] is True
    assert unconfirmed["reviewed_plan"]["confirmation"]["confirmed"] is False
    assert unconfirmed["reviewed_plan"]["confirmation"]["expensive_components"] == [
        "inference.llama-cpp.stock"
    ]
    assert unconfirmed["reviewed_plan"]["execution_ready"] is False
    assert confirmed["reviewed_plan"]["confirmation"]["required"] is False
    assert confirmed["reviewed_plan"]["confirmation"]["confirmed"] is True
    assert confirmed["reviewed_plan"]["execution_ready"] is True
    assert confirmed["executes_commands"] is False


def test_product_plan_supports_qualified_grok_gzip_target(
    tmp_path: Path,
):
    service = _service(tmp_path)
    bundle = service.plan("cli.grok")

    assert bundle["component_id"] == "cli.grok"
    assert bundle["artifact"]["source_origin"] == "https://x.ai"
    assert bundle["reviewed_plan"]["selected_components"] == ["cli.grok"]
    assert NativeComponentProductService._approved_hosts(
        service._lock("cli.grok")
    ) == QUALIFIED_XAI_ARTIFACT_HOSTS


def test_product_release_plan_is_read_only_and_bound_to_current_lock(tmp_path: Path):
    service = _service(tmp_path)
    plan = service.plan_release("cli.codex")

    assert plan["component_id"] == "cli.codex"
    assert plan["action"] == "no_changes"
    assert plan["executes_commands"] is False
    assert not (tmp_path / "state/components/installed-state.json").exists()


def test_review_bundle_strictly_binds_every_artifact_field(tmp_path: Path):
    service = _service(tmp_path)
    bundle = service.plan("cli.codex")
    _path, lock = resolve_qualified_native_component_lock(
        "config/product/component-locks/cli.codex-linux-x86_64.json"
    )

    assert validate_native_component_review_bundle(bundle, lock) == bundle
    for field, value in (
        ("file_name", "other.tar.gz"),
        ("bytes", bundle["artifact"]["bytes"] + 1),
        ("sha256", "0" * 64),
        ("source_origin", "https://example.invalid"),
    ):
        tampered = copy.deepcopy(bundle)
        tampered["artifact"][field] = value
        with pytest.raises(NativeComponentProductError, match="artifact projection"):
            validate_native_component_review_bundle(tampered, lock)

    extra = copy.deepcopy(bundle)
    extra["unexpected"] = True
    with pytest.raises(NativeComponentProductError, match="incorrect fields"):
        validate_native_component_review_bundle(extra, lock)


def test_product_install_uses_one_h2_bootstrap_and_explicit_activity_profiles(
    tmp_path: Path,
):
    service = _service(tmp_path)
    bundle = service.plan("cli.codex")
    broker = Mock()
    configuration = SimpleNamespace(
        activity_resources={
            "component_download": _vector(network_receive=10_000_000),
            "component_probe": _vector(processes=1),
        },
        lease_duration_seconds=600,
        owner_instance_id="instance-product",
    )
    bootstrap = SimpleNamespace(broker=broker, configuration=configuration)
    receipt = Mock()
    installer = Mock()
    installer.install.return_value = receipt

    with (
        patch(
            "agent_rocko.native_component_product.sys",
            SimpleNamespace(platform="linux"),
        ),
        patch(
            "agent_rocko.native_component_product.global_resource_broker_from_environment",
            return_value=bootstrap,
        ) as open_h2,
        patch(
            "agent_rocko.native_component_product.HttpsNativeArtifactDownloader"
        ) as downloader,
        patch(
            "agent_rocko.native_component_product.ResourceGovernedNativeProcessRunner"
        ) as runner,
        patch(
            "agent_rocko.native_component_product.ResourceGovernedNativeComponentProbe"
        ) as probe,
        patch(
            "agent_rocko.native_component_product.QualifiedNativeArtifactAcquirer"
        ) as acquirer,
        patch(
            "agent_rocko.native_component_product.QualifiedNativeComponentInstaller",
            return_value=installer,
        ) as installer_type,
    ):
        result = service.install(
            "cli.codex",
            bundle,
            confirmed=True,
            operation_id="operation-product-install",
            timeout_seconds=300,
        )

    assert result is receipt
    open_h2.assert_called_once_with(
        state_root=service.state_root,
        log_root=service.log_root,
    )
    assert set(downloader.call_args.kwargs["allowed_redirect_hosts"]) == set(
        QUALIFIED_GITHUB_ARTIFACT_HOSTS
    )
    runner.assert_called_once_with(
        broker,
        service.log_root / "components" / "processes",
    )
    probe.assert_called_once()
    acquirer.assert_called_once()
    assert acquirer.call_args.kwargs["broker"] is broker
    installer_type.assert_called_once()
    assert installer_type.call_args.kwargs["acquirer"] is acquirer.return_value
    request = installer.install.call_args.args[2]
    assert request.operation_id == "operation-product-install"
    assert request.workload_kind == "system"
    assert request.requested == configuration.activity_resources["component_download"]
    assert installer.install.call_args.kwargs == {
        "confirmed": True,
        "operation_id": "operation-product-install",
        "timeout_seconds": 300,
    }


def test_product_release_uses_one_h2_lease_and_exact_reviewed_plan(tmp_path: Path):
    service = _service(tmp_path)
    plan = service.plan_release("cli.codex")
    broker = Mock()
    release_vector = _vector()
    configuration = SimpleNamespace(
        activity_resources={"component_release": release_vector},
        lease_duration_seconds=600,
        owner_instance_id="instance-product",
    )
    bootstrap = SimpleNamespace(broker=broker, configuration=configuration)
    receipt = Mock()
    releaser = Mock()
    releaser.release.return_value = receipt

    with (
        patch(
            "agent_rocko.native_component_product.sys",
            SimpleNamespace(platform="linux"),
        ),
        patch(
            "agent_rocko.native_component_product.global_resource_broker_from_environment",
            return_value=bootstrap,
        ) as open_h2,
        patch(
            "agent_rocko.native_component_product.NativeComponentReleaser",
            return_value=releaser,
        ) as releaser_type,
        patch(
            "agent_rocko.native_component_product.GlobalResourceLeaseGuard"
        ) as lease_guard,
    ):
        lease_guard.return_value.__enter__.return_value = SimpleNamespace(
            lease_id="lease-release-product"
        )
        result = service.release(
            "cli.codex",
            plan,
            confirmed=True,
            operation_id="operation-product-release",
        )

    assert result is receipt
    open_h2.assert_called_once_with(
        state_root=service.state_root,
        log_root=service.log_root,
    )
    releaser_type.assert_called_once_with(
        state_authority=service.state_authority,
        operation_log=service.operation_log,
        install_root=service.install_root,
    )
    request = lease_guard.call_args.args[1]
    assert lease_guard.call_args.args[0] is broker
    assert request.operation_id == "operation-product-release"
    assert request.workload_kind == "system"
    assert request.requested == release_vector
    assert request.preemptible is False
    releaser.release.assert_called_once_with(
        service._lock("cli.codex"),
        plan,
        confirmed=True,
        operation_id="operation-product-release",
        h2_lease_id="lease-release-product",
    )


def test_product_install_fails_before_transport_for_wrong_os_or_missing_profiles(
    tmp_path: Path,
):
    service = _service(tmp_path)
    bundle = service.plan("cli.codex")
    with patch(
        "agent_rocko.native_component_product.global_resource_broker_from_environment"
    ) as open_h2:
        with pytest.raises(NativeComponentProductError, match="confirmation"):
            service.install(
                "cli.codex",
                bundle,
                confirmed=False,
                operation_id="operation-product-install",
                timeout_seconds=300,
            )
    open_h2.assert_not_called()
    with patch(
        "agent_rocko.native_component_product.sys",
        SimpleNamespace(platform="win32"),
    ):
        with pytest.raises(NativeComponentProductError, match="Linux"):
            service.install(
                "cli.codex",
                bundle,
                confirmed=True,
                operation_id="operation-product-install",
                timeout_seconds=300,
            )

    bootstrap = SimpleNamespace(
        broker=Mock(),
        configuration=SimpleNamespace(
            activity_resources={},
            lease_duration_seconds=600,
            owner_instance_id="instance-product",
        ),
    )
    with (
        patch(
            "agent_rocko.native_component_product.sys",
            SimpleNamespace(platform="linux"),
        ),
        patch(
            "agent_rocko.native_component_product.global_resource_broker_from_environment",
            return_value=bootstrap,
        ),
        patch(
            "agent_rocko.native_component_product.HttpsNativeArtifactDownloader"
        ) as downloader,
    ):
        with pytest.raises(NativeComponentProductError, match="activity profiles"):
            service.install(
                "cli.codex",
                bundle,
                confirmed=True,
                operation_id="operation-product-install",
                timeout_seconds=300,
            )
    downloader.assert_not_called()
