from __future__ import annotations

import copy
import hashlib
import json
import os
import stat
import threading
from pathlib import Path

import jsonschema
import pytest

from agent_rocko.component_packs import (
    MAX_COMPONENT_PACK_FILE_BYTES,
    MAX_COMPONENT_PACK_FILES,
    ComponentPackError,
    MappingPackArtifactProvider,
    QualifiedComponentPackManager,
    SharedBlobPackInstallDriver,
    component_pack_lock_sha256,
    validate_component_pack_lock,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
    validate_optional_component_catalog,
)
from agent_rocko.product_artifacts import ProductArtifactReference, ProductArtifactStore
from agent_rocko.python_environment_use import EnvironmentUnavailable


ROOT = Path(__file__).resolve().parents[2]


def _install_fixture(manager, operation_id, *, repair=False):
    review = manager.review(
        ["cli.codex"], confirm_expensive=True,
        repair_components=["cli.codex"] if repair else [],
    )
    return manager.install(
        review, accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True, operation_id=operation_id,
    )


def _use_pack_store(manager, legacy):
    manager.legacy_artifact_store = legacy
    manager.artifact_store = ProductArtifactStore(
        manager.install_root / ".component-pack-cas", read_only_blobs=True,
    )
    return manager.artifact_store


def test_split_pack_store_preserves_user_media_and_releases_new_pack(tmp_path):
    manager, _, legacy, lock, payload, _ = _runtime(tmp_path)
    media_path = tmp_path / "user-media.wav"
    media_path.write_bytes(b"user recording")
    media = legacy.put_file(media_path, media_type="audio/wav", producer="user", provenance={}, metadata={})
    pack = _use_pack_store(manager, legacy)
    _install_fixture(manager, "install-split-pack")
    manifest = json.loads((manager.install_root / "components/cli.codex/pack-manifest.json").read_text())
    assert manifest["cas"] == "pack" and manifest["schema_version"] == 2
    artifact_id = f"sha256:{_digest(payload)}"
    with pytest.raises(KeyError):
        legacy.require(artifact_id)
    assert pack.verify(artifact_id).size_bytes == len(payload)
    assert manager.verify("cli.codex")["verified_files"] == 2
    if os.name != "nt":
        view = manager.install_root / "components/cli.codex/bin/codex"
        blob = pack.root / pack.require(artifact_id).relative_path
        assert os.path.samefile(view, blob)
        assert stat.S_IMODE(blob.stat().st_mode) == 0o400
    manager.release("cli.codex", confirmation=f"remove:cli.codex:{component_pack_lock_sha256(lock)}", operation_id="release-split-pack")
    with pytest.raises(KeyError):
        pack.require(artifact_id)
    assert legacy.verify(media.artifact_id) == media
    assert not list((manager.install_root / ".component-pack-blobs").rglob("*-r"))


def test_legacy_pack_verifies_and_releases_after_split_without_migration(tmp_path):
    manager, _, legacy, lock, payload, _ = _runtime(tmp_path)
    _install_fixture(manager, "install-legacy-pack")
    pack = _use_pack_store(manager, legacy)
    assert manager.verify("cli.codex")["verified_files"] == 2
    artifact_id = f"sha256:{_digest(payload)}"
    with pytest.raises(KeyError):
        pack.require(artifact_id)
    manager.release("cli.codex", confirmation=f"remove:cli.codex:{component_pack_lock_sha256(lock)}", operation_id="release-legacy-pack")
    with pytest.raises(KeyError):
        legacy.require(artifact_id)


@pytest.mark.parametrize("retain_media", [False, True])
def test_pack_repair_changes_store_and_removes_legacy_references(tmp_path, retain_media):
    manager, _, legacy, _, payload, _ = _runtime(tmp_path)
    _install_fixture(manager, "install-before-store-change")
    artifact_id = f"sha256:{_digest(payload)}"
    original_blob = legacy.root / legacy.require(artifact_id).relative_path
    original_stat = original_blob.stat()
    if retain_media:
        legacy.add_reference(ProductArtifactReference("user-media-keeps-blob", artifact_id,
            "system", "user-media", "saved-media", 1, None))
    pack = _use_pack_store(manager, legacy)
    _install_fixture(manager, "repair-into-pack-store", repair=True)
    assert manager.verify("cli.codex")["verified_files"] == 2
    assert len(pack.references(artifact_id)) == 1
    if retain_media:
        assert len(legacy.references(artifact_id)) == 1
        assert original_blob.stat().st_ino == original_stat.st_ino
    else:
        assert legacy.references(artifact_id) == ()
        assert not original_blob.exists()


def test_pack_store_corruption_never_falls_back_to_legacy(tmp_path):
    manager, _, legacy, _, payload, _ = _runtime(tmp_path)
    legacy.put_file(tmp_path / "payload.bin", media_type="application/octet-stream", producer="shared-content-addressed-blob", provenance={}, metadata={})
    pack = _use_pack_store(manager, legacy)
    _install_fixture(manager, "install-before-pack-corruption")
    artifact_id = f"sha256:{_digest(payload)}"
    blob = pack.root / pack.require(artifact_id).relative_path
    blob.chmod(0o600)
    blob.write_bytes(b"x" * len(payload))
    with pytest.raises(ComponentPackError):
        manager.verify("cli.codex")
    assert legacy.verify(artifact_id).size_bytes == len(payload)


def test_split_pack_release_recovers_after_references_were_removed(tmp_path, monkeypatch):
    manager, authority, legacy, lock, payload, _ = _runtime(tmp_path)
    pack = _use_pack_store(manager, legacy)
    _install_fixture(manager, "install-before-release-interruption")
    original_delete = pack.delete
    def interrupted(*args, **kwargs):
        raise OSError("simulated interruption after removing references")
    monkeypatch.setattr(pack, "delete", interrupted)
    with pytest.raises(OSError, match="simulated interruption"):
        manager.release("cli.codex", confirmation=f"remove:cli.codex:{component_pack_lock_sha256(lock)}", operation_id="interrupted-split-release")
    assert authority.load()["components"]["cli.codex"]["status"] == "absent"
    monkeypatch.setattr(pack, "delete", original_delete)
    manager.recover()
    assert not (manager.install_root / "components/cli.codex").exists()
    with pytest.raises(KeyError):
        pack.require(f"sha256:{_digest(payload)}")


def test_scoped_pack_factory_keeps_same_storage_authorities(tmp_path):
    from agent_rocko.optional_pack_releases import ScopedPackReleaseFactory
    manager, _, legacy, lock, _, _ = _runtime(tmp_path)
    pack = _use_pack_store(manager, legacy)
    body = {"lock": lock, "catalog": _catalog(), "component_id": "cli.codex"}
    scoped = ScopedPackReleaseFactory(manager)(body, tmp_path / "release")
    assert scoped.artifact_store is pack
    assert scoped.legacy_artifact_store is legacy
    driver = scoped._driver("cli.codex")
    step = {"id": "cli.codex", "category": "component",
            "target": {"version": lock["version"], "ref": lock["ref"]}}
    assert driver.initialize(transaction_id="tx-" + "1" * 32, step=step)["cas"] == "pack"


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _catalog() -> dict:
    value = copy.deepcopy(load_optional_component_catalog())
    for item in value["components"]:
        if item["id"] == "cli.codex":
            item["install_method"] = "donor_transfer"
            item["compatibility"]["environment"] = "native_executable"
            item["target"].update(version="0.153.2", ref="rust-v0.153.2",
                                  source="fixture-pack", qualification_status="qualified")
    return validate_optional_component_catalog(value)


def _pack(payload: bytes, sbom: bytes) -> dict:
    return validate_component_pack_lock(
        {
            "schema_version": 1,
            "entry_id": "cli.codex",
            "entry_category": "component",
            "version": "0.153.2",
            "ref": "rust-v0.153.2",
            "activation": "managed_content_view",
            "python": {
                "version": "3.14.7",
                "installation_mode": "direct",
                "virtual_environment": False,
            },
            "files": [
                {
                    "relative_path": "bin/codex",
                    "sha256": _digest(payload),
                    "size_bytes": len(payload),
                    "media_type": "application/octet-stream",
                    "role": "content",
                    "license_id": "apache-2.0",
                    "source_uri": "qualification://codex/payload",
                    "executable": False,
                },
                {
                    "relative_path": "sbom/cyclonedx.json",
                    "sha256": _digest(sbom),
                    "size_bytes": len(sbom),
                    "media_type": "application/json",
                    "role": "sbom",
                    "license_id": "apache-2.0",
                    "source_uri": "qualification://codex/sbom",
                    "executable": False,
                },
            ],
            "licenses": [
                {
                    "id": "apache-2.0",
                    "spdx_expression": "Apache-2.0",
                    "acceptance_required": True,
                    "notice_sha256": None,
                }
            ],
            "sbom": {
                "format": "cyclonedx-json",
                "file": "sbom/cyclonedx.json",
                "sha256": _digest(sbom),
            },
            "qualification_evidence_sha256": "a" * 64,
            "gpu_execution_required": False,
        }
    )


def _runtime(tmp_path: Path):
    payload = b"qualified component payload"
    sbom = b'{"bomFormat":"CycloneDX","specVersion":"1.6"}'
    payload_path = tmp_path / "payload.bin"
    sbom_path = tmp_path / "sbom.json"
    payload_path.write_bytes(payload)
    sbom_path.write_bytes(sbom)
    lock = _pack(payload, sbom)
    authority = OptionalComponentStateAuthority(
        tmp_path / "state",
        catalog=_catalog(),
        operation_log=OperationDebugLog(tmp_path / "logs-state"),
    )
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    manager = QualifiedComponentPackManager(
        state_authority=authority,
        artifact_store=artifacts,
        install_root=tmp_path / "installed",
        locks={"cli.codex": lock},
        artifact_provider=MappingPackArtifactProvider(
            {_digest(payload): payload_path, _digest(sbom): sbom_path}
        ),
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    return manager, authority, artifacts, lock, payload, sbom


def test_pack_lock_schema_and_runtime_validator_agree():
    value = _pack(b"payload", b"{}")
    schema = json.loads(
        (ROOT / "contracts/product/component-pack-lock.schema.json").read_text(
            encoding="utf-8"
        )
    )
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.Draft202012Validator(schema).validate(value)
    assert len(component_pack_lock_sha256(value)) == 64

    unsafe = copy.deepcopy(value)
    unsafe["files"][0]["relative_path"] = "../escape"
    with pytest.raises(ComponentPackError, match="relative"):
        validate_component_pack_lock(unsafe)


@pytest.mark.parametrize(
    "reserved_path",
    ["pack-manifest.json", "PACK-MANIFEST.JSON", "./pack-manifest.json"],
)
def test_pack_lock_reserves_generated_manifest_path(reserved_path):
    value = _pack(b"payload", b"{}")
    value["files"][0]["relative_path"] = reserved_path

    with pytest.raises(ComponentPackError, match="reserved for pack metadata"):
        validate_component_pack_lock(value)


def test_qualified_pack_installs_as_isolated_cas_projection_with_license_and_sbom(
    tmp_path,
):
    manager, authority, artifacts, lock, payload, sbom = _runtime(tmp_path)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    assert review["execution_ready"] is True
    assert review["gpu_execution_performed"] is False
    assert review["packs"][0]["sbom"]["format"] == "cyclonedx-json"
    required = review["required_license_acceptances"]

    with pytest.raises(Exception, match="license acceptance"):
        manager.install(
            review,
            accepted_license_sha256={},
            confirmed=True,
            operation_id="install-qualified-pack-wrong-license",
        )

    result = manager.install(
        review,
        accepted_license_sha256=required,
        confirmed=True,
        operation_id="install-qualified-pack",
    )
    assert result["status"] == "installed"
    assert result["shared_blob_store"] is True
    assert result["projection_storage"] in {"shared-hardlink", "isolated-copy"}
    assert (
        review["storage_preflight"]["worst_case_new_disk_bytes"]
        >= review["storage_preflight"]["best_case_new_disk_bytes"]
    )
    assert authority.load()["components"]["cli.codex"]["status"] == "installed"
    verified = manager.verify("cli.codex")
    assert verified["verified_files"] == 2

    target = tmp_path / "installed/components/cli.codex"
    payload_view = target / "bin/codex"
    sbom_view = target / "sbom/cyclonedx.json"
    assert payload_view.read_bytes() == payload
    assert sbom_view.read_bytes() == sbom
    blob = (
        artifacts.root / artifacts.require(f"sha256:{_digest(payload)}").relative_path
    )
    assert not os.path.samefile(payload_view, blob)
    assert len(artifacts.references(f"sha256:{_digest(payload)}")) == 1
    assert len(artifacts.references(f"sha256:{_digest(sbom)}")) == 1
    manifest = json.loads((target / "pack-manifest.json").read_text(encoding="utf-8"))
    assert manifest["lock_sha256"] == component_pack_lock_sha256(lock)


def test_pack_adopts_shared_cas_bytes_despite_differing_qualified_media(tmp_path):
    manager, _authority, artifacts, lock, payload, _sbom = _runtime(tmp_path)
    changed_lock = copy.deepcopy(lock)
    changed_lock["files"].insert(
        1,
        {
            **changed_lock["files"][0],
            "relative_path": "share/codex.data",
            "media_type": "text/plain",
            "source_uri": "qualification://codex/mirror",
        },
    )
    manager.locks["cli.codex"] = validate_component_pack_lock(changed_lock)

    existing = artifacts.put_file(
        tmp_path / "payload.bin",
        media_type="application/x-preexisting",
        producer="unrelated-producer",
        provenance={"source": "unrelated"},
        metadata={"purpose": "unrelated"},
    )
    review = manager.review(["cli.codex"], confirm_expensive=True)
    result = manager.install(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="install-shared-digest-different-media",
    )

    assert result["shared_blob_store"] is True
    assert artifacts.require(existing.artifact_id) == existing
    assert len(artifacts.references(existing.artifact_id)) == 2
    target = tmp_path / "installed/components/cli.codex"
    manifest = json.loads((target / "pack-manifest.json").read_text("utf-8"))
    assert [item["media_type"] for item in manifest["files"][:2]] == [
        "application/octet-stream",
        "text/plain",
    ]
    assert (
        manifest["files"][0]["source_uri_sha256"]
        != manifest["files"][1]["source_uri_sha256"]
    )
    first_view = target / "bin/codex"
    second_view = target / "share/codex.data"
    assert (
        os.path.samefile(first_view, second_view) is result["shared_projection_store"]
    )
    assert manager.verify("cli.codex")["integrity"] == "verified"


def test_copy_fallback_is_truthful_and_preflighted(tmp_path, monkeypatch):
    manager, _authority, _artifacts, _lock, payload, sbom = _runtime(tmp_path)
    monkeypatch.setattr(
        SharedBlobPackInstallDriver,
        "_hardlink_supported",
        lambda _self: False,
    )
    review = manager.review(["cli.codex"], confirm_expensive=True)
    result = manager.install(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="install-copy-fallback",
    )

    logical_bytes = len(payload) + len(sbom)
    assert (
        review["storage_preflight"]["isolated_copy_fallback_bytes_upper_bound"]
        == logical_bytes
    )
    assert result["shared_blob_store"] is True
    assert result["shared_projection_store"] is False
    assert result["projection_storage"] == "isolated-copy"
    assert result["isolated_copy_bytes"] == logical_bytes
    assert not any(
        path.is_file()
        for path in (tmp_path / "installed/.component-pack-blobs").rglob("*")
    )


def test_maximum_reviewed_pack_uses_compact_transaction_receipt(tmp_path):
    digest = "0" * 64
    files = [
        {
            "relative_path": f"files/{index:04x}",
            "sha256": digest,
            "size_bytes": MAX_COMPONENT_PACK_FILE_BYTES,
            "media_type": "application/octet-stream",
            "role": "sbom" if index == MAX_COMPONENT_PACK_FILES - 1 else "content",
            "license_id": "test",
            "source_uri": "qualification://test/blob",
            "executable": False,
        }
        for index in range(MAX_COMPONENT_PACK_FILES)
    ]
    lock = validate_component_pack_lock(
        {
            "schema_version": 1,
            "entry_id": "cli.codex",
            "entry_category": "component",
            "version": "0.150.1",
            "ref": "rust-v0.150.1",
            "activation": "managed_content_view",
            "python": {
                "version": "3.14.7",
                "installation_mode": "direct",
                "virtual_environment": False,
            },
            "files": files,
            "licenses": [
                {
                    "id": "test",
                    "spdx_expression": "MIT",
                    "acceptance_required": False,
                    "notice_sha256": None,
                }
            ],
            "sbom": {
                "format": "cyclonedx-json",
                "file": files[-1]["relative_path"],
                "sha256": digest,
            },
            "qualification_evidence_sha256": "1" * 64,
            "gpu_execution_required": False,
        }
    )
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    driver = SharedBlobPackInstallDriver(
        driver_key="component:cli.codex",
        install_root=tmp_path / "installed",
        locks={"cli.codex": lock},
        artifact_store=artifacts,
        artifact_provider=MappingPackArtifactProvider({digest: tmp_path / "unused"}),
    )
    receipt = driver.initialize(
        transaction_id="tx-" + ("2" * 32),
        step={
            "id": "cli.codex",
            "category": "component",
            "target": {"version": "0.150.1", "ref": "rust-v0.150.1"},
        },
    )

    assert receipt["file_count"] == MAX_COMPONENT_PACK_FILES
    assert receipt["logical_bytes"] == (
        MAX_COMPONENT_PACK_FILES * MAX_COMPONENT_PACK_FILE_BYTES
    )
    assert receipt["logical_bytes"] > 256 * 1024 * 1024
    assert "files" not in receipt
    assert "manifest" not in receipt
    assert len(json.dumps(receipt, separators=(",", ":")).encode("utf-8")) < 16_384


@pytest.mark.parametrize("changed_field", ["license", "file"])
def test_install_rejects_stale_same_target_lock_before_effects(tmp_path, changed_field):
    manager, authority, artifacts, lock, payload, sbom = _runtime(tmp_path)
    reviewed = manager.review(["cli.codex"], confirm_expensive=True)
    changed_lock = copy.deepcopy(lock)
    if changed_field == "license":
        changed_lock["licenses"][0]["notice_sha256"] = "b" * 64
    else:
        changed_lock["files"][0]["executable"] = True
    changed_lock = validate_component_pack_lock(changed_lock)
    assert changed_lock["version"] == lock["version"]
    assert changed_lock["ref"] == lock["ref"]
    manager.locks["cli.codex"] = changed_lock

    current = manager.review(["cli.codex"], confirm_expensive=True)
    assert current["review_sha256"] != reviewed["review_sha256"]
    if changed_field == "license":
        assert (
            current["required_license_acceptances"]
            != reviewed["required_license_acceptances"]
        )

    with pytest.raises(Exception, match="stale or differs from current locks"):
        manager.install(
            reviewed,
            accepted_license_sha256=reviewed["required_license_acceptances"],
            confirmed=True,
            operation_id=f"reject-stale-{changed_field}-lock",
        )

    assert "cli.codex" not in authority.load()["components"]
    assert not (tmp_path / "installed/components/cli.codex").exists()
    assert artifacts.references(f"sha256:{_digest(payload)}") == ()
    assert artifacts.references(f"sha256:{_digest(sbom)}") == ()


def test_shared_digest_projects_differing_modes_without_changing_cas(tmp_path):
    manager, _authority, artifacts, lock, payload, _sbom = _runtime(tmp_path)
    changed_lock = copy.deepcopy(lock)
    changed_lock["files"][0]["executable"] = True
    changed_lock["files"].insert(
        1,
        {
            **changed_lock["files"][0],
            "relative_path": "bin/codex-data",
            "executable": False,
        },
    )
    manager.locks["cli.codex"] = validate_component_pack_lock(changed_lock)

    artifact = artifacts.put_file(
        tmp_path / "payload.bin",
        media_type="application/octet-stream",
        producer="component-pack",
        provenance={"qualification": "exact-sha256"},
        metadata={"role": "optional-component-blob"},
    )
    blob = artifacts.root / artifact.relative_path
    cas_mode_before = stat.S_IMODE(blob.stat().st_mode)

    review = manager.review(["cli.codex"], confirm_expensive=True)
    manager.install(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="install-shared-digest-differing-modes",
    )

    executable_view = tmp_path / "installed/components/cli.codex/bin/codex"
    data_view = tmp_path / "installed/components/cli.codex/bin/codex-data"
    assert executable_view.read_bytes() == payload
    assert data_view.read_bytes() == payload
    assert not os.path.samefile(executable_view, blob)
    assert not os.path.samefile(data_view, blob)
    assert not os.path.samefile(executable_view, data_view)
    assert stat.S_IMODE(blob.stat().st_mode) == cas_mode_before
    if os.name != "nt":
        assert stat.S_IMODE(executable_view.stat().st_mode) == 0o500
        assert stat.S_IMODE(data_view.stat().st_mode) == 0o400


def test_repair_is_a_bound_explicit_update_and_recovers_integrity(tmp_path):
    manager, _authority, _artifacts, _lock, payload, _sbom = _runtime(tmp_path)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    manager.install(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="install-before-repair",
    )
    target = tmp_path / "installed/components/cli.codex/bin/codex"
    target.unlink()
    with pytest.raises(ComponentPackError, match="unavailable"):
        manager.verify("cli.codex")

    repair = manager.review(
        ["cli.codex"],
        confirm_expensive=True,
        repair_components=["cli.codex"],
    )
    assert repair["component_plan"]["components"][0]["action"] == "update"
    manager.install(
        repair,
        accepted_license_sha256=repair["required_license_acceptances"],
        confirmed=True,
        operation_id="repair-qualified-pack",
    )
    assert target.read_bytes() == payload
    assert manager.verify("cli.codex")["integrity"] == "verified"


def test_disable_enable_and_reference_aware_release_are_explicit(tmp_path):
    manager, authority, artifacts, lock, payload, _sbom = _runtime(tmp_path)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    manager.install(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="install-before-lifecycle",
    )
    disabled = manager.set_enabled(
        "cli.codex", enabled=False, operation_id="disable-qualified-pack"
    )
    assert disabled["status"] == "disabled"
    assert authority.load()["components"]["cli.codex"]["status"] == "disabled"
    enabled = manager.set_enabled(
        "cli.codex", enabled=True, operation_id="enable-qualified-pack"
    )
    assert enabled["status"] == "installed"

    artifact_id = f"sha256:{_digest(payload)}"
    artifacts.add_reference(
        ProductArtifactReference(
            "system-retains-shared-pack-blob",
            artifact_id,
            "system",
            "shared-pack-consumer",
            "shared-dependency",
            1,
            None,
        )
    )
    lock_sha256 = component_pack_lock_sha256(lock)
    released = manager.release(
        "cli.codex",
        confirmation=f"remove:cli.codex:{lock_sha256}",
        operation_id="release-qualified-pack",
    )
    assert released["status"] == "absent"
    assert artifact_id in released["retained_shared_artifact_ids"]
    assert authority.load()["components"]["cli.codex"]["status"] == "absent"
    assert not (tmp_path / "installed/components/cli.codex").exists()
    assert artifacts.verify(artifact_id).artifact_id == artifact_id


def test_enable_job_keeps_python_component_disabled_until_activation_succeeds(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.component_setup_jobs import ComponentSetupJobs
    from tests.foundation.test_component_setup_jobs import finish

    manager, authority, *_ = _runtime(tmp_path)
    _install_fixture(manager, "install-for-enable")
    state = authority.load()
    entry = state["components"]["cli.codex"]
    authority.record_component_state(
        "cli.codex", status="disabled", expected_revision=state["revision"],
        installed_version=entry["installed_version"], installed_ref=entry["installed_ref"],
        shared_dependency_groups=["python.media-core"],
    )
    attempts = []
    entered, release = threading.Event(), threading.Event()

    class Activation:
        def run(self, prospective, *, cancelled):
            component = prospective["components"]["cli.codex"]
            assert component["status"] == "installed"
            assert authority.observe()["components"]["cli.codex"]["status"] == "disabled"
            attempts.append(component["shared_dependency_groups"])
            if len(attempts) == 1:
                entered.set()
                assert release.wait(3) and cancelled()
                raise EnvironmentUnavailable("test cancellation")
            if len(attempts) == 2:
                raise EnvironmentUnavailable("test activation failure")

    manager.python_environments = Activation()
    jobs = ComponentSetupJobs(tmp_path / "setup-jobs", pack_manager=manager)
    try:
        manage = next(binding.handler for binding in build_component_application_service_bindings(
            authority, pack_manager=manager, component_setup_jobs=jobs) if binding.capability_id == "components.manage")
        context = ApplicationServiceContext("enable-test", ApplicationPrincipal.internal("user", ("components:manage",)))

        def submit(operation_id):
            return manage(context, {"action": "pack_enable", "component_id": "cli.codex", "operation_id": operation_id})

        first = submit("enable-first")
        assert entered.wait(3) and jobs.status(first["job_id"])["state"] == "installing"
        jobs.cancel(first["job_id"], owner_id="user")
        release.set()
        assert finish(jobs, first["job_id"])["state"] == "cancelled"
        second = finish(jobs, submit("enable-fail")["job_id"])
        assert second["state"] == "failed" and "remains disabled" in second["message"]
        assert authority.load()["components"]["cli.codex"]["status"] == "disabled"
        assert finish(jobs, submit("enable-retry")["job_id"])["state"] == "completed"
        assert authority.load()["components"]["cli.codex"]["status"] == "installed"
        assert attempts == [["python.media-core"]] * 3
    finally:
        release.set()
        jobs.stop()


def test_update_rejects_tampered_prior_manifest_before_reference_cleanup(tmp_path):
    manager, authority, artifacts, _lock, _payload, _sbom = _runtime(tmp_path)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    manager.install(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="install-before-tampered-update",
    )
    unrelated_path = tmp_path / "unrelated-update.bin"
    unrelated_path.write_bytes(b"unrelated update artifact")
    unrelated = artifacts.put_file(
        unrelated_path,
        media_type="application/octet-stream",
        producer="unrelated-test",
        provenance={"source": "unrelated"},
        metadata={"role": "unrelated"},
    )
    unrelated_reference = ProductArtifactReference(
        "unrelated-update-reference",
        unrelated.artifact_id,
        "system",
        "unrelated-owner",
        "unrelated-purpose",
        1,
        None,
    )
    artifacts.add_reference(unrelated_reference)

    target = tmp_path / "installed/components/cli.codex"
    manifest_path = target / "pack-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0].update(
        {
            "sha256": unrelated.sha256,
            "size_bytes": unrelated.size_bytes,
            "artifact_id": unrelated.artifact_id,
            "permanent_reference_id": unrelated_reference.reference_id,
        }
    )
    os.chmod(target, 0o700)
    os.chmod(manifest_path, 0o600)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    state_before = authority.load()
    references_before = artifacts.references(unrelated.artifact_id)
    repair = manager.review(
        ["cli.codex"],
        confirm_expensive=True,
        repair_components=["cli.codex"],
    )

    with pytest.raises(Exception, match="failed and rolled back"):
        manager.install(
            repair,
            accepted_license_sha256=repair["required_license_acceptances"],
            confirmed=True,
            operation_id="reject-tampered-update",
        )

    assert authority.load() == state_before
    assert target.is_dir()
    assert artifacts.references(unrelated.artifact_id) == references_before
    assert artifacts.verify(unrelated.artifact_id) == unrelated


def test_release_rejects_tampered_manifest_before_unrelated_deletion(tmp_path):
    manager, authority, artifacts, lock, _payload, _sbom = _runtime(tmp_path)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    manager.install(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="install-before-tampered-release",
    )
    unrelated_path = tmp_path / "unrelated-release.bin"
    unrelated_path.write_bytes(b"unrelated release artifact")
    unrelated = artifacts.put_file(
        unrelated_path,
        media_type="application/octet-stream",
        producer="unrelated-test",
        provenance={"source": "unrelated"},
        metadata={"role": "unrelated"},
    )
    unrelated_reference = ProductArtifactReference(
        "unrelated-release-reference",
        unrelated.artifact_id,
        "system",
        "unrelated-owner",
        "unrelated-purpose",
        1,
        None,
    )
    artifacts.add_reference(unrelated_reference)

    target = tmp_path / "installed/components/cli.codex"
    manifest_path = target / "pack-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0].update(
        {
            "sha256": unrelated.sha256,
            "size_bytes": unrelated.size_bytes,
            "artifact_id": unrelated.artifact_id,
            "permanent_reference_id": unrelated_reference.reference_id,
        }
    )
    os.chmod(target, 0o700)
    os.chmod(manifest_path, 0o600)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    state_before = authority.load()
    references_before = artifacts.references(unrelated.artifact_id)
    lock_sha256 = component_pack_lock_sha256(lock)

    with pytest.raises(ComponentPackError, match="installed pack"):
        manager.release(
            "cli.codex",
            confirmation=f"remove:cli.codex:{lock_sha256}",
            operation_id="reject-tampered-release",
        )

    assert authority.load() == state_before
    assert target.is_dir()
    assert not (tmp_path / "installed/.component-releases").exists()
    assert artifacts.references(unrelated.artifact_id) == references_before
    assert artifacts.verify(unrelated.artifact_id) == unrelated
