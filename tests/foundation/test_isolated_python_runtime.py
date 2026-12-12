from __future__ import annotations

from contextlib import contextmanager
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
from types import SimpleNamespace

import pytest
import jsonschema

from agent_rocko.component_packs import (
    ComponentPackError, MappingPackArtifactProvider, QualifiedComponentPackManager,
    component_pack_lock_sha256, validate_component_pack_lock,
)
from agent_rocko.component_transaction import ComponentDriverError, ComponentTransactionError
from agent_rocko.isolated_python_runtime import extract_owned_archive, tree_manifest, verify_runtime
from agent_rocko.native_component_usage import (
    NativeComponentInUse, assert_no_pending_native_maintenance,
    claim_native_runtime_use, release_native_runtime_use,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import OptionalComponentStateAuthority, load_optional_component_catalog
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.inference_model_resolution import InferenceRuntimeResolver
from .test_inference_model_resolution import _vllm_configuration


class Assembler:
    fail = False
    stopped = True

    def preflight(self, cancellation_requested):
        assert not cancellation_requested()

    @contextmanager
    def file_phase(self, receipt, *, phase, timeout_seconds, cancellation_requested):
        yield cancellation_requested

    def assemble(self, target, lock, receipt, cancellation_requested):
        assert not cancellation_requested()
        runtime = target / "runtime"
        runtime.mkdir()
        (runtime / "sample.py").write_bytes(b"print('qualified')\n")
        if self.fail:
            raise ComponentDriverError("assembly failed after writing")
        tree, _ = tree_manifest(runtime, lock["isolated_runtime"])
        manifest = {"schema_version": 1, "lock_sha256": component_pack_lock_sha256(lock),
                    "python": "3.12.14", "packages": {"vllm": "0.28.0"}, "tree": tree}
        (runtime / "runtime-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        proof, _ = verify_runtime(target, lock, cached={})
        return proof

    def recover_stopped(self, *args):
        self.assert_stopped(*args)

    def assert_stopped(self, *args):
        if not self.stopped:
            raise ComponentDriverError("process cleanup incomplete")


def runtime_fixture(tmp_path):
    payloads = {"inputs/python.tar.gz": b"interpreter", "inputs/uv": b"installer",
                "inputs/requirements.txt": b"vllm==0.28.0", "inputs/wheels/vllm.whl": b"wheel",
                "sbom.json": b"{}", "bin/vllm": b"entrypoint"}
    paths, files = {}, []
    for index, (name, payload) in enumerate(payloads.items()):
        digest = hashlib.sha256(payload).hexdigest()
        path = tmp_path / str(index)
        path.write_bytes(payload)
        paths[digest] = path
        files.append(dict(relative_path=name, sha256=digest, size_bytes=len(payload),
            media_type="application/octet-stream", role="sbom" if name == "sbom.json" else "content",
            license_id="apache-2.0", source_uri="qualification://test/" + name,
            executable=name in {"inputs/uv", "bin/vllm"}))
    lock = validate_component_pack_lock(dict(schema_version=1, entry_id="inference.vllm",
        entry_category="component", version="0.28.0", ref="isolated-test",
        activation="isolated_python_runtime", python=dict(version="3.12.14",
            installation_mode="isolated", virtual_environment=False), files=files,
        licenses=[dict(id="apache-2.0", spdx_expression="Apache-2.0", acceptance_required=False, notice_sha256=None)],
        sbom=dict(format="cyclonedx-json", file="sbom.json", sha256=files[4]["sha256"]),
        qualification_evidence_sha256="a"*64, gpu_execution_required=False,
        isolated_runtime=dict(engine="vllm", interpreter_archive="inputs/python.tar.gz",
            interpreter_path="python/bin/python3.12", installer_path="inputs/uv",
            requirements_path="inputs/requirements.txt", wheel_directory="inputs/wheels",
            support_archive=None, packages={"vllm": "0.28.0"}, max_expanded_files=100,
            max_expanded_bytes=1024**2, timeout_seconds=60)))
    catalog = load_optional_component_catalog()
    entry = next(row for row in catalog["components"] if row["id"] == "inference.vllm")
    entry.update(install_method="isolated_python", shared_dependency_groups=[],
                 compatibility=dict(python="3.12.14", environment="isolated_python", notes="owned test runtime"))
    entry["target"].update(version=lock["version"], ref=lock["ref"], qualification_status="qualified")
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=catalog,
        operation_log=OperationDebugLog(tmp_path / "state-log"))
    assembler = Assembler()
    manager = QualifiedComponentPackManager(state_authority=authority,
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"), install_root=tmp_path / "installed",
        locks={lock["entry_id"]: lock}, artifact_provider=MappingPackArtifactProvider(paths),
        operation_log=OperationDebugLog(tmp_path / "logs"), python_assembler=assembler)
    return manager, authority, lock, assembler


def install(manager, *, repair=False, operation="install-test"):
    review = manager.review(["inference.vllm"], confirm_expensive=True,
                            repair_components=["inference.vllm"] if repair else ())
    assert review["execution_ready"], review["blockers"]
    return manager.install(review, accepted_license_sha256={}, confirmed=True, operation_id=operation)


def test_managed_install_verifies_expansion_and_releases_without_touching_shared_python(tmp_path):
    manager, authority, lock, _ = runtime_fixture(tmp_path)
    before = dict(authority.load()["shared_dependency_groups"])
    result = install(manager)
    assert result["status"] == "installed"
    assert manager.verify("inference.vllm")["isolated_runtime"]["file_count"] == 1
    assert authority.load()["shared_dependency_groups"] == before
    assert_no_pending_native_maintenance(manager.install_root, "inference.vllm")
    manager.release("inference.vllm", confirmation="remove:inference.vllm:" + component_pack_lock_sha256(lock), operation_id="release-test")
    assert authority.load()["components"]["inference.vllm"]["status"] == "absent"
    assert_no_pending_native_maintenance(manager.install_root, "inference.vllm")


def test_failed_replacement_restores_previous_runtime_and_identity(tmp_path):
    manager, authority, lock, assembler = runtime_fixture(tmp_path)
    install(manager)
    target = manager.install_root / "components/inference.vllm"
    previous = (target / "runtime/runtime-manifest.json").read_bytes()
    assembler.fail = True
    with pytest.raises(ComponentTransactionError, match="failed and rolled back") as caught:
        install(manager, repair=True, operation="replacement-test")
    assert "assembly failed" in str(caught.value.__cause__)
    assert (target / "runtime/runtime-manifest.json").read_bytes() == previous
    manager.verify("inference.vllm")
    assert authority.load()["components"]["inference.vllm"]["status"] == "installed"


def test_active_fleet_claim_blocks_install_and_release_until_exact_stop(tmp_path):
    manager, _, lock, _ = runtime_fixture(tmp_path)
    install(manager)
    claim = dict(claim_id="use-"+"b"*32, component_id="inference.vllm", install_root=str(manager.install_root),
                 configuration_sha256="c"*64, runtime_identity_sha256="d"*64)
    claim_native_runtime_use(claim, lambda: "d"*64)
    with pytest.raises(NativeComponentInUse, match="in use"):
        manager.release("inference.vllm", confirmation="remove:inference.vllm:"+component_pack_lock_sha256(lock), operation_id="remove-live")
    with pytest.raises(Exception, match="in use|recovery"):
        install(manager, repair=True, operation="update-live")
    release_native_runtime_use(claim)
    manager.recover()
    manager.verify("inference.vllm")


def test_integrity_cache_detects_same_size_edit_with_restored_mtime(tmp_path):
    manager, _, lock, _ = runtime_fixture(tmp_path)
    install(manager)
    target = manager.install_root / "components/inference.vllm"
    _, cache = verify_runtime(target, lock)
    file = target / "runtime/sample.py"
    before = file.stat()
    file.write_bytes(file.read_bytes().replace(b"qualified", b"untrusted"))
    os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(ComponentDriverError, match="integrity"):
        verify_runtime(target, lock, cached=cache)


@pytest.mark.parametrize("name,link", [("../escape", None), ("python/link", "/etc/passwd"), ("python/link", "../../escape")])
def test_interpreter_archive_cannot_escape_owned_tree(tmp_path, name, link):
    source = tmp_path / "python.tar.gz"
    with tarfile.open(source, "w:gz") as archive:
        entry = tarfile.TarInfo(name)
        if link:
            entry.type, entry.linkname = tarfile.SYMTYPE, link
            archive.addfile(entry)
        else:
            entry.size = 1
            archive.addfile(entry, io.BytesIO(b"x"))
    with pytest.raises((ComponentDriverError, tarfile.FilterError)):
        extract_owned_archive(source, tmp_path / "runtime", max_files=100, max_bytes=1024)
    assert not (tmp_path / "escape").exists()


def test_isolated_lock_rejects_shared_python_policy_and_unlocked_installer(tmp_path):
    _, _, lock, _ = runtime_fixture(tmp_path)
    bad = copy.deepcopy(lock)
    bad["python"]["installation_mode"] = "direct"
    with pytest.raises(ComponentPackError, match="owned CPython"):
        validate_component_pack_lock(bad)
    bad = copy.deepcopy(lock)
    bad["isolated_runtime"]["installer_path"] = "inputs/not-locked"
    with pytest.raises(ComponentPackError, match="locked executable"):
        validate_component_pack_lock(bad)


def test_public_schemas_and_lean_rootfs_projection_preserve_isolated_install(tmp_path):
    manager, authority, lock, _ = runtime_fixture(tmp_path)
    root = Path(__file__).resolve().parents[2]
    for filename, value in (("component-pack-lock.schema.json", lock),
                            ("optional-component-catalog.schema.json", authority.catalog)):
        schema = json.loads((root / "contracts/product" / filename).read_text())
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.Draft202012Validator(schema).validate(value)
    install(manager)
    before = authority.load()
    after = authority.reconcile_rootfs_projection(expected_revision=before["revision"],
        operation_id="lean-restart", installed_component_ids=[], installed_dependency_group_ids=[])
    assert after["components"]["inference.vllm"] == before["components"]["inference.vllm"]
    manager.verify("inference.vllm")


def test_rewriting_tree_and_manifest_cannot_replace_durable_assembly_proof(tmp_path):
    manager, _, lock, _ = runtime_fixture(tmp_path)
    install(manager)
    target = manager.install_root / "components/inference.vllm"
    (target / "runtime/sample.py").write_bytes(b"changed code\n")
    manifest_path = target / "runtime/runtime-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["tree"], _ = tree_manifest(target / "runtime", lock["isolated_runtime"])
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ComponentDriverError, match="durable assembly proof"):
        manager.verify("inference.vllm")


def test_normal_resolver_uses_owned_runtime_after_relocation_without_shared_python(tmp_path):
    manager, authority, _, _ = runtime_fixture(tmp_path)
    install(manager)
    def forbidden(*args):
        pytest.fail("isolated inference must not inspect or mutate creative Python")
    resolver = InferenceRuntimeResolver(authority, shared_python_graph=SimpleNamespace(observe=forbidden),
        component_root=tmp_path / "native", python_pack_manager=manager, distribution_provider=forbidden)
    before = resolver.resolve(_vllm_configuration())
    moved = tmp_path / "moved runtime with spaces"
    manager.install_root.rename(moved)
    manager.install_root = moved
    after = resolver.resolve(_vllm_configuration())
    assert after.runtime_identity_sha256 == before.runtime_identity_sha256
    assert after.native_component_root == moved
    assert after.executable == moved / "components/inference.vllm/bin/vllm"


def test_parallel_tree_manifest_and_process_cache_detect_tampering(tmp_path, monkeypatch):
    from agent_rocko import isolated_python_runtime as ipr

    root = tmp_path / "runtime"
    root.mkdir()
    for index in range(8):
        (root / f"mod_{index:02d}.py").write_bytes(f"payload-{index}\n".encode("utf-8"))
    spec = {
        "timeout_seconds": 30,
        "max_expanded_files": 64,
        "max_expanded_bytes": 1024 * 1024,
    }
    first, identities = tree_manifest(root, spec)
    assert len(first["files"]) == 8
    assert [row["path"] for row in first["files"]] == sorted(row["path"] for row in first["files"])

    # Exercise warm reuse when running under POSIX semantics.
    hashed_paths: list[str] = []
    real_digest = ipr._digest_file

    def counting_digest(path, **kwargs):
        hashed_paths.append(path.name)
        return real_digest(path, **kwargs)

    monkeypatch.setattr(ipr, "_digest_file", counting_digest)
    monkeypatch.setattr(ipr, "_use_stat_identity_cache", lambda: True)
    second, _ = tree_manifest(root, spec, cached=identities)
    assert second == first
    assert hashed_paths == []

    # Mutating a single file must invalidate its stat key and re-hash that file immediately.
    target = root / "mod_03.py"
    target.write_bytes(b"tampered-payload-3\n")
    third, _ = tree_manifest(root, spec, cached=identities)
    assert third != first
    assert hashed_paths == ["mod_03.py"]


def test_parallel_pack_verify_rejects_tampered_file(tmp_path):
    from agent_rocko import component_packs as cp

    manager, _, lock, _ = runtime_fixture(tmp_path)
    install(manager)
    cp._VERIFIED_PACK_FILE_CACHE.clear()
    first = manager.verify("inference.vllm")
    assert first["integrity"] == "verified"
    assert first["verified_files"] == len(lock["files"])

    # Tamper with one installed pack file and confirm verification rejects it.
    first_entry = lock["files"][0]
    target = (manager.install_root / "components/inference.vllm").joinpath(*first_entry["relative_path"].split("/"))
    target.chmod(0o600)
    target.write_bytes(b"x" * first_entry["size_bytes"])
    with pytest.raises(ComponentPackError, match="failed integrity verification"):
        manager.verify("inference.vllm")

