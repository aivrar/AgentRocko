"""Regression suite for Wave 6 verification caching, ComfyUI/TTS hardening, and history status perf."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import stat
import sys
import tarfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import component_packs as cp
from agent_rocko import historical_archive as ha
from agent_rocko import isolated_python_runtime as ipr
from agent_rocko import qualified_native_component as qnc
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_private_supervisor import (
    ComfyLaunchConfiguration,
    ComfySupervisorDirectory,
)
from agent_rocko.component_packs import (
    ComponentPackError,
    SharedBlobPackInstallDriver,
    component_pack_lock_sha256,
)
from agent_rocko.component_transaction import ComponentDriverError
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    session_stream_id,
)
from agent_rocko.historical_archive import (
    HistoricalArchiveBusyError,
    HistoricalArchiveIndex,
    default_chat_history_binding,
)
from agent_rocko.optional_comfy_runtime import OptionalComfyRuntime
from agent_rocko.optional_release_scopes import OptionalReleaseScopes
from agent_rocko.orchestrator_application_services import (
    build_orchestrator_application_service_bindings,
)
from agent_rocko.private_worker_lifecycle import (
    PRIVATE_WORKER_SCHEMA_VERSION,
    PrivateWorkerDefinition,
)
from agent_rocko.product_artifacts import ProductArtifactCancellationError
from agent_rocko.qualified_native_component import (
    QualifiedNativeComponentError,
    validate_qualified_native_component_lock,
    verify_qualified_native_component_tree,
)

from .test_comfy_workflow_runtime import _runtime as _comfy_runtime
from .test_component_packs import _install_fixture, _runtime as _pack_runtime, _use_pack_store
from .test_isolated_python_runtime import install as _install_isolated, runtime_fixture
from .test_orchestrator_fabric import _fabric
from .test_runtime_supervisor_lifecycle import _port, _runtime as _tts_runtime


class _StatProxy:
    """Wrap os.stat_result to simulate POSIX st_dev renumbering and st_ctime_ns mutations on any OS."""

    def __init__(
        self,
        real: os.stat_result,
        *,
        dev_offset: int = 0,
        dev_override: int | None = None,
        mtime_ns_override: int | None = None,
        ctime_ns_override: int | None = None,
    ) -> None:
        self._real = real
        self.st_mode = real.st_mode
        self.st_ino = real.st_ino
        self.st_dev = dev_override if dev_override is not None else real.st_dev + dev_offset
        self.st_nlink = real.st_nlink
        self.st_uid = real.st_uid
        self.st_gid = real.st_gid
        self.st_size = real.st_size
        self.st_atime = real.st_atime
        self.st_mtime = real.st_mtime
        self.st_ctime = real.st_ctime
        self.st_atime_ns = real.st_atime_ns
        self.st_mtime_ns = real.st_mtime_ns if mtime_ns_override is None else mtime_ns_override
        self.st_ctime_ns = real.st_ctime_ns if ctime_ns_override is None else ctime_ns_override


def _make_native_lock_and_tree(
    archive_dir: Path,
    root: Path,
    payloads_by_rel: dict[str, bytes],
    *,
    component_id: str = "cli.codex",
    probe_rel: str = "bin/tool",
) -> qnc.QualifiedNativeComponentLock:
    archive_dir.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    archive_path = archive_dir / f"{component_id}-fixture.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        for rel, data in payloads_by_rel.items():
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            info.mode = 0o755 if rel == probe_rel else 0o644
            archive.addfile(info, io.BytesIO(data))
            dest = root.joinpath(*rel.split("/"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            if os.name != "nt":
                dest.chmod(info.mode)
    archive_bytes = archive_path.read_bytes()
    raw_lock = {
        "schema_version": "1.0.0",
        "component_id": component_id,
        "platform": "linux",
        "architecture": "x86_64",
        "target": {"version": "1.0.0", "ref": "wave6-test"},
        "artifact": {
            "file_name": archive_path.name,
            "url": f"https://example.invalid/{archive_path.name}",
            "bytes": len(archive_bytes),
            "sha256": hashlib.sha256(archive_bytes).hexdigest(),
            "format": "tar.gz",
            "member_policy": "exact_members",
        },
        "payloads": [
            {
                "archive_path": rel,
                "install_path": rel,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "mode": 0o755 if rel == probe_rel else 0o644,
            }
            for rel, data in sorted(payloads_by_rel.items())
        ],
        "probe": {
            "executable": probe_rel,
            "arguments": ["--version"],
            "expected_stdout_utf8": "ok\n",
            "timeout_seconds": 5,
        },
        "qualification": {
            "status": "qualified",
            "qualified_at": "2026-12-30T00:00:00Z",
            "source_authority": "wave6-fixture",
            "evidence": ["wave6-test"],
        },
    }
    return validate_qualified_native_component_lock(raw_lock)


# ---------------------------------------------------------------------------
# 1. ComfyUI / Component Pack Pass 1 parallel, Pass 3 single-hash, sidecar,
#    and cancellation propagation
# ---------------------------------------------------------------------------


def test_pack_verify_pass3_single_hash_sidecar_and_tamper_rejection(tmp_path, monkeypatch):
    manager, _authority, legacy, lock, _payload, _sbom = _pack_runtime(tmp_path)
    pack = _use_pack_store(manager, legacy)
    _install_fixture(manager, "wave6-pack-install")

    # Simulate POSIX stat-cache + verify_shared_file behavior across OSes.
    monkeypatch.setattr(cp, "_use_pack_stat_cache", lambda: True)
    cp._VERIFIED_PACK_FILE_CACHE.clear()
    pack._verified_blob_cache.clear()

    age_ns = time.time_ns() - 10_000_000_000
    real_lstat = Path.lstat
    dev_offset = [0]
    ctime_overrides: dict[str, int] = {}

    def fake_lstat(self: Path):
        st = real_lstat(self)
        key = str(self.resolve(strict=False))
        return _StatProxy(
            st,
            dev_offset=dev_offset[0],
            mtime_ns_override=age_ns,
            ctime_ns_override=ctime_overrides.get(key, age_ns),
        )

    monkeypatch.setattr(Path, "lstat", fake_lstat)

    # Simulate shared-hardlink verification on non-POSIX by checking cached CAS blobs against view bytes/inode.
    shared_calls: list[str] = []
    shared_force_none = [False]

    def fake_verify_shared(artifact_id: str, path: Path, *, cancel_check=None):
        shared_calls.append(artifact_id)
        if shared_force_none[0]:
            return None
        manifest = pack.require(artifact_id)
        with pack._verified_blob_cache_lock:
            cached = pack._verified_blob_cache.get(artifact_id)
        if cached is not None and path.lstat().st_size == manifest.size_bytes:
            return manifest
        return None

    monkeypatch.setattr(pack, "verify_shared_file", fake_verify_shared)

    pass3_hashes: list[Path] = []
    orig_driver_hash = SharedBlobPackInstallDriver._hash_file

    def count_pass3_hash(path: Path, *, cancel_check=None):
        pass3_hashes.append(path)
        return orig_driver_hash(path, cancel_check=cancel_check)

    monkeypatch.setattr(SharedBlobPackInstallDriver, "_hash_file", staticmethod(count_pass3_hash))

    cas_hashes: list[Path] = []
    orig_cas_hash = pack._hash_file

    def count_cas_hash(path: Path, **kwargs):
        cas_hashes.append(path)
        return orig_cas_hash(path, **kwargs)

    monkeypatch.setattr(pack, "_hash_file", count_cas_hash)

    # First cold verify: Pass 1 hashes CAS blobs once (2 blobs), Pass 3 hits verify_shared_file -> 0 Pass 3 hashes!
    result = manager.verify("cli.codex")
    assert result["verified_files"] == 2
    assert len(cas_hashes) == 2
    assert len(shared_calls) == 2
    assert pass3_hashes == []

    # Sidecar must be persisted with schema_version=1, lock_sha256, manifest_sha256, blobs.
    sidecar = manager.install_root / ".component-pack-verify" / "cli.codex.stat-cache.json"
    assert sidecar.is_file()
    body = json.loads(sidecar.read_text(encoding="utf-8"))
    assert body["schema_version"] == 1
    assert body["lock_sha256"] == component_pack_lock_sha256(lock)
    assert len(body["blobs"]) == 2

    # Simulate cold process restart + WSL2 VHDX st_dev renumbering: sidecar proves both blobs -> 0 CAS & 0 Pass 3 hashes!
    cp._VERIFIED_PACK_FILE_CACHE.clear()
    pack._verified_blob_cache.clear()
    dev_offset[0] = 77
    result2 = manager.verify("cli.codex")
    assert result2["verified_files"] == 2
    assert len(cas_hashes) == 2
    assert pass3_hashes == []

    # Tamper a projected file (same size + restored mtime, verify_shared_file returns None) -> Pass 3 falls through,
    # hashes, rejects fail-closed, and deletes the sidecar!
    cp._VERIFIED_PACK_FILE_CACHE.clear()
    shared_force_none[0] = True
    view = manager.install_root / "components/cli.codex/bin/codex"
    original_bytes = view.read_bytes()
    view.chmod(0o600)
    view.write_bytes(b"Z" * len(original_bytes))
    with pytest.raises(ComponentPackError, match="failed integrity verification"):
        manager.verify("cli.codex")
    assert len(pass3_hashes) >= 1
    assert not sidecar.exists()

    # Restore valid view, re-verify to recreate sidecar, then verify release deletes the sidecar.
    view.write_bytes(original_bytes)
    shared_force_none[0] = False
    manager.verify("cli.codex")
    assert sidecar.is_file()
    manager.release(
        "cli.codex",
        confirmation=f"remove:cli.codex:{component_pack_lock_sha256(lock)}",
        operation_id="wave6-pack-release",
    )
    assert not sidecar.exists()


def test_pack_verify_pass1_and_pass2_propagate_cancellation(tmp_path, monkeypatch):
    manager, _authority, lock, _assembler = runtime_fixture(tmp_path)
    _install_isolated(manager)
    cp._VERIFIED_PACK_FILE_CACHE.clear()

    # Pass 1 cancellation must raise ProductArtifactCancellationError before hashing.
    with pytest.raises(ProductArtifactCancellationError):
        manager.verify("inference.vllm", cancel_check=lambda: True)

    # Pass 2 (verify_runtime) must receive cancellation_requested from manager.verify.
    cancel_flag = [False]
    orig_read_proof = ipr.read_assembly_proof

    def proof_then_cancel(install_root, rt_lock):
        proof = orig_read_proof(install_root, rt_lock)
        cancel_flag[0] = True
        return proof

    monkeypatch.setattr(ipr, "read_assembly_proof", proof_then_cancel)
    seen_cancel: list[bool] = []
    real_verify_runtime = ipr.verify_runtime

    def spy_verify_runtime(target, rt_lock, **kwargs):
        cb = kwargs.get("cancellation_requested")
        assert cb is not None
        seen_cancel.append(bool(cb()))
        return real_verify_runtime(target, rt_lock, **kwargs)

    monkeypatch.setattr(ipr, "verify_runtime", spy_verify_runtime)
    with pytest.raises(ComponentDriverError, match="cancelled"):
        manager.verify("inference.vllm", cancel_check=lambda: cancel_flag[0])
    assert seen_cancel == [True]


def test_comfy_manage_start_wires_cancel_check_end_to_end(tmp_path, monkeypatch):
    runtime, _ = _comfy_runtime(tmp_path, 18391)
    cancelled = threading.Event()

    observed_cancel_checks: list[object] = []

    class _FakeScopes:
        def __init__(self) -> None:
            self.root = tmp_path / "selection"
            self.component_root = tmp_path / "base"
            self.pack_manager_factory = None
            self.release_dir = tmp_path / "release"
            rt = self.release_dir / "runtime/components/omni.comfyui/runtime"
            (rt / "source").mkdir(parents=True)
            py = rt / "python/bin/python3.12"
            py.parent.mkdir(parents=True)
            py.write_bytes(b"py")

        def selected(self, component_id: str):
            assert component_id == "omni.comfyui"
            return {
                "scope_id": "a" * 64,
                "directory": self.release_dir,
                "prepared": {
                    "lock_sha256": "b" * 64,
                    "lock": {
                        "activation": "isolated_python_runtime",
                        "isolated_runtime": {
                            "engine": "comfyui",
                            "interpreter_path": "python/bin/python3.12",
                        },
                    },
                },
            }

        def _verify(self, scope_id: str, *, cancel_check=None):
            observed_cancel_checks.append(cancel_check)
            assert scope_id == "a" * 64
            if cancel_check is not None and cancel_check():
                raise ProductArtifactCancellationError("cancelled during comfy verify")
            cancelled.set()
            if cancel_check is not None and cancel_check():
                raise ProductArtifactCancellationError("cancelled mid-verify")

    scopes = _FakeScopes()
    config = ComfyLaunchConfiguration("cancel-test", 18391, (), {}, 1024, vram_mode="cpu")
    binding = OptionalComfyRuntime(
        scopes,
        tmp_path / "comfy-state",
        config,
        source_root=tmp_path / "bundled",
        python_executable=sys.executable,
    )

    class _StubDirectory(ComfySupervisorDirectory):
        def __init__(self) -> None:
            self._lock = threading.RLock()
            self._changing_extensions = False
            self.configuration_root = tmp_path / "comfy-configs"
            self._supervisors = {}
            self._starting = 0
            self.lifecycle = SimpleNamespace(get=lambda _wid: None)
            self.resource_broker = None

        @property
        def extension_publication(self):
            return SimpleNamespace(assert_ready=lambda: None)

        def _new_supervisor(self, cfg):
            return SimpleNamespace(
                configuration=cfg,
                optional_runtime=binding,
                start=lambda: pytest.fail("supervisor.start must not run after verification cancel"),
            )

    directory = _StubDirectory()
    registry = build_application_service_registry(
        build_comfy_application_service_bindings(runtime, supervisors=directory)
    )
    context = ApplicationServiceContext(
        "comfy-cancel-propagation",
        ApplicationPrincipal.internal("user", ("comfy:manage",)),
        cancel_event=cancelled,
    )
    response = registry.invoke(
        "comfy.manage",
        context,
        {
            "action": "start",
            "dry_run": False,
            "configuration": config.as_dict(),
        },
    )
    assert not response.ok
    assert response.status == 409
    assert response.error_code == "comfy.cancelled"
    assert len(observed_cancel_checks) == 1
    assert callable(observed_cancel_checks[0])

    # OptionalReleaseScopes._verify signature also accepts cancel_check=None cleanly.
    import inspect

    assert "cancel_check" in inspect.signature(OptionalReleaseScopes._verify).parameters


# ---------------------------------------------------------------------------
# 2. Isolated Python Runtime POSIX same-FS sidecar
# ---------------------------------------------------------------------------


def test_isolated_python_runtime_sidecar_st_dev_renumbering_tamper_and_uncached_install(
    tmp_path, monkeypatch
):
    manager, _authority, lock, _assembler = runtime_fixture(tmp_path)
    _install_isolated(manager)
    target = manager.install_root / "components/inference.vllm"
    receipt = ipr.read_assembly_proof(manager.install_root, lock)
    sidecar = manager.install_root / ".isolated-runtime-receipts/inference.vllm.stat-cache.json"

    monkeypatch.setattr(ipr, "_use_stat_identity_cache", lambda: True)
    ipr._RUNTIME_IDENTITIES_CACHE.clear()

    # Deterministic stat proxy to test 2s maturity, WSL2 st_dev renumbering, cross-FS, and st_ctime_ns tamper.
    now_ns = time.time_ns()
    age_ns = [now_ns]  # Start at 0s old (immature)
    real_lstat = Path.lstat
    real_fstat = os.fstat
    dev_offset = [0]
    sidecar_dev_override: list[int | None] = [None]
    ctime_overrides: dict[str, int] = {}

    def fake_lstat(self: Path):
        st = real_lstat(self)
        key = str(self.resolve(strict=False))
        dev_ov = sidecar_dev_override[0] if self.resolve(strict=False) == sidecar.resolve(strict=False) else None
        return _StatProxy(
            st,
            dev_offset=dev_offset[0],
            dev_override=dev_ov,
            mtime_ns_override=age_ns[0],
            ctime_ns_override=ctime_overrides.get(key, age_ns[0]),
        )

    def fake_fstat(fd: int):
        st = real_fstat(fd)
        return _StatProxy(
            st,
            dev_offset=dev_offset[0],
            mtime_ns_override=age_ns[0],
            ctime_ns_override=age_ns[0],
        )

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    monkeypatch.setattr(os, "fstat", fake_fstat)

    # Freshly written (< 2s) files MUST NOT be persisted to sidecar.
    ipr.verify_runtime(target, lock, expected_manifest_sha256=receipt["manifest_sha256"])
    assert not sidecar.exists()

    # Now age files beyond 2s maturity.
    age_ns[0] = time.time_ns() - 10_000_000_000

    hashed: list[str] = []
    real_digest = ipr._digest_file

    def count_digest(path: Path, **kwargs):
        hashed.append(path.name)
        return real_digest(path, **kwargs)

    monkeypatch.setattr(ipr, "_digest_file", count_digest)

    # First verification with mature files hashes sample.py and writes the sidecar.
    ipr._RUNTIME_IDENTITIES_CACHE.clear()
    ipr.verify_runtime(target, lock, expected_manifest_sha256=receipt["manifest_sha256"])
    assert "sample.py" in hashed
    assert sidecar.is_file()
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["schema_version"] == 1
    assert saved["lock_sha256"] == component_pack_lock_sha256(lock)
    assert saved["manifest_sha256"] == receipt["manifest_sha256"]
    assert "sample.py" in saved["files"]

    # Simulate cold process restart + WSL2 VHDX st_dev renumbering: sample.py hits sidecar (0 hashes),
    # while runtime-manifest.json is ALWAYS re-hashed!
    ipr._RUNTIME_IDENTITIES_CACHE.clear()
    hashed.clear()
    dev_offset[0] = 55
    ipr.verify_runtime(target, lock, expected_manifest_sha256=receipt["manifest_sha256"])
    assert "sample.py" not in hashed
    assert "runtime-manifest.json" in hashed

    # Install/recovery path passing cached={} MUST ignore sidecar and perform full-byte hashing!
    ipr._RUNTIME_IDENTITIES_CACHE.clear()
    hashed.clear()
    ipr.verify_runtime(target, lock, cached={}, expected_manifest_sha256=receipt["manifest_sha256"])
    assert "sample.py" in hashed

    # Cross-FS sidecar (cache_stat.st_dev != root_stat.st_dev) MUST be rejected and re-hashed!
    ipr._RUNTIME_IDENTITIES_CACHE.clear()
    hashed.clear()
    sidecar_dev_override[0] = 999_999
    ipr.verify_runtime(target, lock, expected_manifest_sha256=receipt["manifest_sha256"])
    assert "sample.py" in hashed
    sidecar_dev_override[0] = None

    # Same-size edit with restored mtime + bumped st_ctime_ns MUST invalidate, fail closed, and unlink sidecar!
    ipr._RUNTIME_IDENTITIES_CACHE.clear()
    sample = target / "runtime/sample.py"
    original_bytes = sample.read_bytes()
    sample.write_bytes(original_bytes.replace(b"qualified", b"untrusted"))
    sample_ino = real_lstat(sample).st_ino
    ctime_overrides[str(sample.resolve(strict=False))] = age_ns[0] + 500
    # Make fake_fstat match the bumped ctime ONLY for sample.py so manifest fstat stays consistent
    # and _file_chunks completes and detects sample.py's content hash mismatch.
    def _tamper_fstat(fd: int):
        st = real_fstat(fd)
        return _StatProxy(
            st,
            dev_offset=dev_offset[0],
            mtime_ns_override=age_ns[0],
            ctime_ns_override=(age_ns[0] + 500) if st.st_ino == sample_ino else age_ns[0],
        )

    monkeypatch.setattr(os, "fstat", _tamper_fstat)
    with pytest.raises(ComponentDriverError, match="integrity"):
        ipr.verify_runtime(target, lock, expected_manifest_sha256=receipt["manifest_sha256"])
    assert not sidecar.exists()

    # Restore sample.py and verify ResourceGovernedPythonAssembler.assemble() seeds the sidecar right after
    # full-byte verify_runtime(cached={}) succeeds for mature files.
    sample.write_bytes(original_bytes)
    ctime_overrides.pop(str(sample.resolve(strict=False)), None)
    monkeypatch.setattr(os, "fstat", fake_fstat)

    class _FakeRunner:
        def __init__(self) -> None:
            self.broker = SimpleNamespace(
                activity_bindings=lambda **_kw: (),
            )

        def run(self, *_args, **_kwargs):
            return SimpleNamespace(
                status="completed",
                returncode=0,
                log_sha256="a" * 64,
                receipt=SimpleNamespace(lease_id="lease-wave6"),
            )

    assembler = ipr.ResourceGovernedPythonAssembler(
        _FakeRunner(),
        lambda rec, _timeout: SimpleNamespace(
            workload_id=f"python-runtime:{rec['transaction_id']}:{rec['id']}"
        ),
    )
    from contextlib import contextmanager

    @contextmanager
    def _fake_file_phase(_rec, **_kw):
        yield lambda: False

    monkeypatch.setattr(assembler, "file_phase", _fake_file_phase)
    assert not sidecar.exists()
    assembled = assembler.assemble(
        target,
        lock,
        {"transaction_id": "tx-" + "0" * 32, "id": lock["entry_id"]},
        lambda: False,
    )
    assert assembled["manifest_sha256"] == receipt["manifest_sha256"]
    assert sidecar.is_file()
    seeded = json.loads(sidecar.read_text(encoding="utf-8"))
    assert seeded["manifest_sha256"] == receipt["manifest_sha256"]
    assert "sample.py" in seeded["files"]

    # Restore real stat calls before manager.release() (Python 3.14 shutil.rmtree checks os.path.samestat(lstat, fstat)).
    monkeypatch.setattr(Path, "lstat", real_lstat)
    monkeypatch.setattr(os, "fstat", real_fstat)

    # manager.release() must delete the runtime sidecar.
    manager.release(
        "inference.vllm",
        confirmation=f"remove:inference.vllm:{component_pack_lock_sha256(lock)}",
        operation_id="wave6-runtime-release",
    )
    assert not sidecar.exists()


# ---------------------------------------------------------------------------
# 3. Qualified Native Component stat-cache, parallel hashing, fadvise, tamper
# ---------------------------------------------------------------------------


def test_qualified_native_component_stat_cache_fadvise_tamper_and_cancel(tmp_path, monkeypatch):
    install_root = tmp_path / "native-install"
    tree = install_root / "components/cli.codex"
    large_blob = b"0123456789abcdef" * (576 * 1024) + b"tail"  # > 8 MiB
    small_bin = b"#!/bin/sh\necho ok\n"
    lock = _make_native_lock_and_tree(
        tmp_path / "archives",
        tree,
        {
            "bin/tool": small_bin,
            "lib/large.bin": large_blob,
            "share/small.txt": b"tiny",
        },
        component_id="cli.codex",
        probe_rel="bin/tool",
    )

    # Cancel check must short-circuit immediately before hashing.
    with pytest.raises(QualifiedNativeComponentError, match="cancelled"):
        verify_qualified_native_component_tree(lock, tree, cancel_check=lambda: True)

    # Track posix_fadvise: MUST be invoked only on >= 8 MiB file in 8 MiB chunks, NEVER on < 8 MiB files.
    fadvise_calls: list[tuple[int, int, int, int]] = []

    def spy_fadvise(fd: int, offset: int, length: int, advice: int):
        fadvise_calls.append((os.fstat(fd).st_size, offset, length, advice))

    monkeypatch.setattr(os, "posix_fadvise", spy_fadvise, raising=False)
    monkeypatch.setattr(os, "POSIX_FADV_DONTNEED", 4, raising=False)

    monkeypatch.setattr(qnc, "_use_native_stat_cache", lambda: True)
    qnc._NATIVE_TREE_IDENTITIES_CACHE.clear()

    age_ns = time.time_ns() - 10_000_000_000
    real_lstat = Path.lstat
    real_fstat = os.fstat
    dev_offset = [0]
    ctime_overrides: dict[str, int] = {}

    def fake_lstat(self: Path):
        st = real_lstat(self)
        key = str(self.resolve(strict=False))
        return _StatProxy(
            st,
            dev_offset=dev_offset[0],
            mtime_ns_override=age_ns,
            ctime_ns_override=ctime_overrides.get(key, age_ns),
        )

    def fake_fstat(fd: int):
        st = real_fstat(fd)
        return _StatProxy(st, dev_offset=dev_offset[0], mtime_ns_override=age_ns, ctime_ns_override=age_ns)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    monkeypatch.setattr(os, "fstat", fake_fstat)

    hashed: list[str] = []
    real_hash = qnc._hash_native_file

    def spy_hash(path: Path, **kwargs):
        hashed.append(path.name)
        return real_hash(path, **kwargs)

    monkeypatch.setattr(qnc, "_hash_native_file", spy_hash)

    manifest, total = verify_qualified_native_component_tree(lock, tree)
    assert len(manifest) == 3
    assert total == len(small_bin) + len(large_blob) + 4
    assert set(hashed) == {"tool", "large.bin", "small.txt"}

    # Verify fadvise strictly respected 8 MiB boundary and skipped < 8 MiB files.
    assert fadvise_calls, "expected posix_fadvise for >8 MiB file"
    assert all(size == len(large_blob) and kind == 4 for size, _off, _len, kind in fadvise_calls)
    assert [off for _sz, off, _len, _k in fadvise_calls] == [0, 8 * 1024 * 1024]
    assert sum(length for _sz, _off, length, _k in fadvise_calls) == len(large_blob)

    sidecar = install_root / ".qualified-component-sources/cli.codex.stat-cache.json"
    assert sidecar.is_file()
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["schema_version"] == 1
    assert saved["lock_sha256"] == lock.lock_sha256
    assert set(saved["files"]) == {"bin/tool", "lib/large.bin", "share/small.txt"}

    # Cold process restart + WSL2 st_dev renumbering hits sidecar with 0 file hashes!
    qnc._NATIVE_TREE_IDENTITIES_CACHE.clear()
    hashed.clear()
    dev_offset[0] = 33
    manifest2, total2 = verify_qualified_native_component_tree(lock, tree)
    assert manifest2 == manifest and total2 == total
    assert hashed == []

    # Same-size tamper + bumped st_ctime_ns MUST fail closed and delete sidecar!
    qnc._NATIVE_TREE_IDENTITIES_CACHE.clear()
    small_file = tree / "share/small.txt"
    small_file.write_bytes(b"EVIL")
    ctime_overrides[str(small_file.resolve(strict=False))] = age_ns + 500
    monkeypatch.setattr(
        os,
        "fstat",
        lambda fd: _StatProxy(
            real_fstat(fd),
            dev_offset=dev_offset[0],
            mtime_ns_override=age_ns,
            ctime_ns_override=age_ns + 500,
        ),
    )
    with pytest.raises(QualifiedNativeComponentError, match="differs from lock"):
        verify_qualified_native_component_tree(lock, tree)
    assert not sidecar.exists()


# ---------------------------------------------------------------------------
# 4. TTS runtime_supervisor scoped worker_ids & deadline check before reserve
# ---------------------------------------------------------------------------


def test_tts_reconcile_scopes_worker_ids_and_never_kills_unrelated_workers(tmp_path, monkeypatch):
    import subprocess

    containment, lifecycle, runtime = _tts_runtime(tmp_path, monkeypatch)
    # Register an UNRESPONSIVE ComfyUI worker and an UNRESPONSIVE inference worker (no HTTP listener!).
    sleeper_comfy = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=(os.name == "posix"),
    )
    sleeper_inf = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=(os.name == "posix"),
    )
    try:
        now = max(time.time_ns(), 1)
        for wid, cap, proc in (
            ("comfyui.default", "comfy.workflows", sleeper_comfy),
            ("inference.model.offline", "models.inference", sleeper_inf),
        ):
            defn = PrivateWorkerDefinition(
                schema_version=PRIVATE_WORKER_SCHEMA_VERSION,
                worker_id=wid,
                component_id=wid,
                capability_id=cap,
                host="127.0.0.1",
                port=_port(),
                readiness_kind="http",
                readiness_target="/health",
                warm_policy="on_demand",
                idle_timeout_seconds=None,
                supports_load=True,
                supports_unload=True,
                supports_cancel=False,
                supports_graceful_stop=False,
                supports_hard_release=True,
                supported_placement_families=("dedicated_single_device",),
                expected_output_kinds=("text",),
                declared_blockers=(),
            )
            snap = lifecycle.reserve(
                defn,
                holder_id="other-owner",
                operation_id=f"op-{wid}",
                command_id=f"reserve-{wid}",
                observed_at_ns=now,
            )
            rec = containment.register(
                component_id=wid,
                operation_id=f"op-{wid}",
                pid=proc.pid,
                process_group_id=proc.pid,
                observed_at_ns=now,
                process_owner=proc,
            )
            lifecycle.attach_process(
                wid,
                expected_generation=snap.generation,
                process=rec,
                command_id=f"attach-{wid}",
                observed_at_ns=now,
            )
            lifecycle.mark_ready(
                wid,
                expected_generation=snap.generation,
                command_id=f"ready-{wid}",
                observed_at_ns=now,
            )

        observed_worker_ids: list[tuple[str, ...] | None] = []
        orig_reconcile = lifecycle.reconcile

        def spy_reconcile(probe, *, observed_at_ns, worker_ids=None):
            observed_worker_ids.append(tuple(worker_ids) if worker_ids is not None else None)
            return orig_reconcile(probe, observed_at_ns=observed_at_ns, worker_ids=worker_ids)

        monkeypatch.setattr(lifecycle, "reconcile", spy_reconcile)
        probed: list[str] = []
        orig_probe = runtime._private_worker_probe

        def spy_probe(worker):
            probed.append(worker.worker_id)
            return orig_probe(worker)

        monkeypatch.setattr(runtime, "_private_worker_probe", spy_probe)

        result = runtime.reconcile_private_workers()
        assert result["enabled"] is True
        assert observed_worker_ids == [("tts-gateway", "omni-minimax-music3")]
        assert probed == []
        assert lifecycle.get("comfyui.default").state == "ready"
        assert lifecycle.get("inference.model.offline").state == "ready"
        assert sleeper_comfy.poll() is None
        assert sleeper_inf.poll() is None
    finally:
        for p in (sleeper_comfy, sleeper_inf):
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=5)


def test_tts_start_checks_deadline_after_reconcile_before_reserve(tmp_path, monkeypatch):
    _containment, lifecycle, runtime = _tts_runtime(tmp_path, monkeypatch)
    reserved_calls: list[str] = []
    orig_reserve = lifecycle.reserve

    def spy_reserve(*args, **kwargs):
        reserved_calls.append("reserved")
        return orig_reserve(*args, **kwargs)

    monkeypatch.setattr(lifecycle, "reserve", spy_reserve)

    # Expire the deadline right inside reconcile_private_workers() so check_request() fires before reserve().
    cancel_flag = [False]
    orig_reconcile = runtime.reconcile_private_workers

    def expire_during_reconcile():
        result = orig_reconcile()
        cancel_flag[0] = True
        return result

    monkeypatch.setattr(runtime, "reconcile_private_workers", expire_during_reconcile)
    with pytest.raises(RuntimeError, match="cancelled"):
        runtime.start(cancelled=lambda: cancel_flag[0])
    assert reserved_calls == []
    assert lifecycle.get("tts-gateway") is None


# ---------------------------------------------------------------------------
# 5. Historical Archive cold-boot busy 503, incremental persistence, fast
#    full-scope counts, read_snapshot, and branch path batch caching
# ---------------------------------------------------------------------------


def _seed_branched_history(tmp_path: Path, branch_count: int = 4):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    archive = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    streams: list[str] = []
    branch_ids: list[str] = []

    # One core-DB session (unrouted)
    core_session = SessionIdentity(1, "agent_rocko", "build-1", "instance-1", "core-sess")
    core_stream = session_stream_id(core_session)
    store.append_command(
        command_id="cmd-core-1",
        command={"n": 1},
        stream_id=core_stream,
        stream_kind="session",
        session=core_session,
        operation_id=None,
        correlation_id="corr-core-1",
        events=(HarnessEventSpec("chat.user.message", {"content": "core hello"}, occurred_at_ns=1_000_000_001),),
    )
    archive.refresh(default_chat_history_binding(core_stream, "rocko"))
    streams.append(core_stream)

    # Branch-routed sessions
    for idx in range(branch_count):
        sess = SessionIdentity(1, "agent_rocko", "build-1", "instance-1", f"branch-sess-{idx}")
        sid = session_stream_id(sess)
        bid = f"branch-{idx}"
        store.bind_stream_branch(sid, bid)
        store.append_command(
            command_id=f"cmd-branch-{idx}",
            command={"n": idx},
            stream_id=sid,
            stream_kind="session",
            session=sess,
            operation_id=None,
            correlation_id=f"corr-branch-{idx}",
            events=(
                HarnessEventSpec(
                    "chat.user.message",
                    {"content": f"branch message {idx}"},
                    occurred_at_ns=2_000_000_000 + idx,
                ),
            ),
        )
        archive.refresh(default_chat_history_binding(sid, f"cap-{idx}"))
        streams.append(sid)
        branch_ids.append(bid)

    # Settle branch file mtimes > 2s in the past so status() caches boundaries.
    past = time.time() - 10.0
    for bid in branch_ids:
        bpath = store.branch_database_path(bid)
        for suffix in ("", "-wal"):
            candidate = Path(str(bpath) + suffix)
            if candidate.exists():
                os.utime(candidate, (past, past))
    return store, archive, streams, branch_ids


def test_history_status_cold_boot_concurrent_busy_503_and_sqlite_busy_409(tmp_path, monkeypatch):
    fabric = _fabric(tmp_path)
    # Create a child capsule with a branch-routed conversation so history.read status hits cold branch scan.
    fabric.create_capsule(
        capsule_id="worker-a",
        parent_capsule_id="rocko",
        capsule_kind="worker",
        origin="user",
        name="worker-a",
        objective="Test cold history busy",
        isolation_level="logical",
        project_ids=(),
        capability_ids=("history.read",),
        can_create_children=False,
        max_descendant_depth=0,
        command_id="create-worker-a",
    )
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    ctx = ApplicationServiceContext(
        "hist-refresh", ApplicationPrincipal.internal("system", ("history:read",))
    )
    refreshed = registry.invoke("history.read", ctx, {"action": "refresh"})
    assert refreshed.status == 200

    # Ensure at least one stream is branch-routed and uncached so _cold_status_lock is taken.
    archive = fabric.historical_archive
    store = fabric.event_store
    sess = SessionIdentity(1, "agent_rocko", "build-1", "instance-1", "cold-branch-cap")
    sid = session_stream_id(sess)
    store.bind_stream_branch(sid, "cold-branch-1")
    store.append_command(
        command_id="cmd-cold-1",
        command={"n": 1},
        stream_id=sid,
        stream_kind="session",
        session=sess,
        operation_id=None,
        correlation_id="corr-cold-1",
        events=(HarnessEventSpec("chat.user.message", {"content": "cold branch msg"}, occurred_at_ns=3_000_000_001),),
    )
    archive.refresh(default_chat_history_binding(sid, "rocko"))
    # Include the new stream in authority for the test.
    orig_auth = fabric.history_authority

    def extended_auth(principal_id):
        auth = orig_auth(principal_id)
        return type(auth)(
            auth.caller_id,
            auth.readable_capsule_ids,
            tuple(dict.fromkeys((*auth.readable_stream_ids, sid))),
        )

    monkeypatch.setattr(fabric, "history_authority", extended_auth)

    entered = threading.Event()
    release = threading.Event()
    orig_boundary = archive._boundary

    def slow_boundary(stream_id, indexed_sequence, branch_id):
        if branch_id == "cold-branch-1":
            entered.set()
            assert release.wait(timeout=5.0)
        return orig_boundary(stream_id, indexed_sequence, branch_id)

    monkeypatch.setattr(archive, "_boundary", slow_boundary)

    first_outcome: dict[str, object] = {}

    def run_first():
        first_outcome["response"] = registry.invoke("history.read", ctx, {"action": "status"})

    t1 = threading.Thread(target=run_first)
    t1.start()
    try:
        assert entered.wait(timeout=5.0)
        # Concurrent caller MUST fail fast with 503 history.read.status_busy while t1 is still blocked!
        second = registry.invoke("history.read", ctx, {"action": "status"})
        assert t1.is_alive()
        assert second.status == 503
        assert second.error_code == "history.read.status_busy"
        assert "warming up" in second.error_message
    finally:
        release.set()
        t1.join(timeout=5.0)

    assert first_outcome["response"].status == 200

    # Verify sqlite3.SQLITE_BUSY STILL maps to 409 storage_busy (untouched!).
    busy_err = sqlite3.OperationalError("database is locked")
    busy_err.sqlite_errorcode = sqlite3.SQLITE_BUSY
    monkeypatch.setattr(archive, "status", lambda **_kw: (_ for _ in ()).throw(busy_err))
    busy_resp = registry.invoke("history.read", ctx, {"action": "status"})
    assert busy_resp.status == 409
    assert busy_resp.error_code == "history.read.storage_busy"


def test_history_status_incremental_persistence_on_cancel_and_fast_counts(tmp_path, monkeypatch):
    store, archive, streams, branch_ids = _seed_branched_history(tmp_path, branch_count=4)

    # Track calls to _scoped_counts: full scope MUST bypass _scoped_counts, strict subset MUST use it.
    scoped_calls: list[tuple[str, ...]] = []
    real_scoped_counts = ha._scoped_counts

    def spy_scoped_counts(conn, scope):
        scoped_calls.append(scope)
        return real_scoped_counts(conn, scope)

    monkeypatch.setattr(ha, "_scoped_counts", spy_scoped_counts)

    # Cancel after 2 branch reads -> must raise HistoricalArchiveBusyError AND persist those 2 verified boundaries!
    branch_reads: list[str] = []
    real_read_page = store.read_stream_page

    def counting_read(stream_id, **kwargs):
        if stream_id in streams[1:]:
            branch_reads.append(stream_id)
        return real_read_page(stream_id, **kwargs)

    monkeypatch.setattr(store, "read_stream_page", counting_read)

    with pytest.raises(HistoricalArchiveBusyError):
        archive.status(cancel_check=lambda: len(branch_reads) >= 2)
    assert len(branch_reads) == 2

    # Fresh HistoricalArchiveIndex instance reloads those 2 persisted boundaries and only reads the remaining 2!
    restarted = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    branch_reads.clear()
    scoped_calls.clear()
    # Full scope passed explicitly via stream_ids == all bound streams MUST skip _scoped_counts()!
    full = restarted.status(stream_ids=streams)
    assert full["ok"] is True
    assert full["streams"] == len(streams)
    assert full["documents"] == len(streams)
    assert len(branch_reads) == 2  # Only the 2 remaining branches!
    assert scoped_calls == []  # Full scope bypassed _scoped_counts!

    # Warm status now has 0 branch reads and runs lock-free (even if _cold_status_lock is held!).
    branch_reads.clear()
    snapshot_entries = [0]
    real_snapshot = store.read_snapshot

    from contextlib import contextmanager

    @contextmanager
    def spy_snapshot():
        snapshot_entries[0] += 1
        with real_snapshot():
            yield

    monkeypatch.setattr(store, "read_snapshot", spy_snapshot)
    with restarted._cold_status_lock:
        warm = restarted.status(stream_ids=streams)
    assert warm["ok"] is True
    assert branch_reads == []
    assert snapshot_entries[0] == 1  # Core-DB read wrapped in read_snapshot()!

    # Strict subset scope MUST use _scoped_counts() and report exact subset count!
    subset = restarted.status(stream_ids=(streams[1],))
    assert subset["ok"] is True
    assert subset["streams"] == 1
    assert subset["documents"] == 1
    assert len(scoped_calls) == 1

    # Transient SQLITE_BUSY during _load_boundaries must NOT set _boundaries_loaded=True.
    probe_archive = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    busy_conn = SimpleNamespace(
        execute=lambda *_a, **_k: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked"))
    )
    probe_archive._load_boundaries(busy_conn)
    assert probe_archive._boundaries_loaded is False


def test_harness_event_store_batches_branch_paths_and_caches_legacy_resolution(tmp_path, monkeypatch):
    store, _archive, streams, branch_ids = _seed_branched_history(tmp_path, branch_count=4)
    # Clear cached paths on a fresh store instance to simulate cold boot.
    fresh = HarnessEventStore(tmp_path / "events.sqlite3")
    mapped_calls: list[str | None] = []
    real_mapped = fresh._mapped_branch_files

    def spy_mapped(branch_id=None):
        mapped_calls.append(branch_id)
        return real_mapped(branch_id)

    monkeypatch.setattr(fresh, "_mapped_branch_files", spy_mapped)

    # stream_branches() must batch-populate _branch_paths in ONE _mapped_branch_files(None) query!
    resolved = fresh.stream_branches(streams)
    assert len(resolved) == 4
    assert mapped_calls == [None]

    # Subsequent branch_database_path() calls for all 4 branches must do ZERO additional SQL queries!
    for bid in branch_ids:
        assert fresh.branch_database_path(bid).is_file()
    assert mapped_calls == [None]

    # Legacy branch path resolution must be cached in _branch_paths[branch_id] so _legacy_branch_file runs only once!
    legacy_calls: list[str] = []
    monkeypatch.setattr(fresh, "_mapped_branch_file", lambda _bid: None)

    def fake_legacy(branch_id: str) -> str:
        legacy_calls.append(branch_id)
        return f"{branch_id}.sqlite3"

    monkeypatch.setattr(fresh, "_legacy_branch_file", fake_legacy)
    first_path = fresh.branch_database_path("legacy-branch-1")
    second_path = fresh.branch_database_path("legacy-branch-1")
    assert first_path == second_path
    assert legacy_calls == ["legacy-branch-1"]
