from __future__ import annotations

import copy
import hashlib
import io
import itertools
import json
import tarfile
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.component_transaction import (
    ComponentPlanRejectedError,
    ComponentTransactionError,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.native_artifact_acquisition import (
    ArtifactDownloadObservation,
    BoundedArtifactSink,
    QualifiedNativeArtifactAcquirer,
)
from agent_rocko.native_component_installation import (
    NativeComponentInstallationError,
    QualifiedNativeComponentInstaller,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
    validate_optional_component_catalog,
)
from agent_rocko.qualified_native_component import (
    QualifiedNativeComponentLock,
    validate_qualified_native_component_lock,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "contracts/product/native-component-installation.schema.json"


def _archive(payload: bytes) -> bytes:
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        info = tarfile.TarInfo("fixture-linux-x86_64")
        info.size = len(payload)
        info.mode = 0o755
        archive.addfile(info, io.BytesIO(payload))
    return stream.getvalue()


def _lock(archive: bytes, payload: bytes) -> QualifiedNativeComponentLock:
    return validate_qualified_native_component_lock(
        {
            "schema_version": "1.0.0",
            "component_id": "cli.codex",
            "platform": "linux",
            "architecture": "x86_64",
            "target": {"version": "1.2.3", "ref": "fixture-v1.2.3"},
            "artifact": {
                "file_name": "fixture-linux-x86_64.tar.gz",
                "url": "https://github.com/example/fixture-linux-x86_64.tar.gz",
                "bytes": len(archive),
                "sha256": hashlib.sha256(archive).hexdigest(),
                "format": "tar.gz",
                "member_policy": "exact_members",
            },
            "payloads": [
                {
                    "archive_path": "fixture-linux-x86_64",
                    "install_path": "bin/fixture",
                    "bytes": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "mode": 0o755,
                }
            ],
            "probe": {
                "executable": "bin/fixture",
                "arguments": ["--version"],
                "expected_stdout_utf8": "fixture-cli 1.2.3\n",
                "timeout_seconds": 5,
            },
            "qualification": {
                "status": "qualified",
                "qualified_at": "2026-08-28T00:00:00Z",
                "source_authority": "fixture",
                "evidence": ["fixture evidence"],
            },
        }
    )


def _catalog(lock: QualifiedNativeComponentLock) -> dict:
    catalog = copy.deepcopy(load_optional_component_catalog())
    component = next(item for item in catalog["components"] if item["id"] == "cli.codex")
    component["install_method"] = "native_archive"
    component["compatibility"]["environment"] = "native_executable"
    component["target"].update(
        {
            "version": lock.target_version,
            "ref": lock.target_ref,
            "source": "config/product/component-locks/fixture.json",
            "qualification_status": "qualified",
        }
    )
    component["estimate"]["download_bytes"] = lock.artifact_bytes
    return validate_optional_component_catalog(catalog)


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


def _broker(tmp_path: Path) -> GlobalResourceBroker:
    zero = _vector()
    return GlobalResourceBroker(
        tmp_path / "resources.sqlite3",
        ResourceBudget(_vector(network_receive=1_000), zero, zero),
    )


def _request(operation_id: str, sequence: int = 1) -> GlobalResourceRequest:
    return GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        f"request-download-{sequence}",
        operation_id,
        f"artifact-download-{sequence}",
        "system",
        "instance-test",
        AdmissionClass("batch"),
        _vector(network_receive=100),
        100,
        10_000,
        500,
        True,
    )


class _Downloader:
    def __init__(self, archive: bytes) -> None:
        self.archive = archive
        self.calls = 0

    def download(
        self,
        _url: str,
        sink: BoundedArtifactSink,
        *,
        expected_bytes: int,
        timeout_seconds: float,
    ) -> ArtifactDownloadObservation:
        self.calls += 1
        assert expected_bytes == len(self.archive)
        assert timeout_seconds == 30
        sink.write(self.archive)
        return ArtifactDownloadObservation(
            "https://github.com", 0, len(self.archive)
        )


class _Probe:
    def __init__(self, payload: bytes, *, fail: bool = False) -> None:
        self.payload = payload
        self.fail = fail
        self.phases: list[str] = []

    def verify(
        self,
        executable: Path,
        arguments,
        *,
        expected_stdout_utf8: bytes,
        timeout_seconds: float,
        phase: str,
    ) -> dict:
        self.phases.append(phase)
        assert executable.read_bytes() == self.payload
        assert tuple(arguments) == ("--version",)
        assert expected_stdout_utf8 == b"fixture-cli 1.2.3\n"
        assert timeout_seconds == 5
        return {"status": "failed" if self.fail else "passed", "phase": phase}


def _installer(
    tmp_path: Path,
    lock: QualifiedNativeComponentLock,
    archive: bytes,
    payload: bytes,
    *,
    fail_probe: bool = False,
):
    log = OperationDebugLog(tmp_path / "logs")
    broker = _broker(tmp_path)
    downloader = _Downloader(archive)
    acquirer = QualifiedNativeArtifactAcquirer(
        cache_root=tmp_path / "cache",
        broker=broker,
        downloader=downloader,
        operation_log=log,
        clock_ns=itertools.count(100).__next__,
    )
    state = OptionalComponentStateAuthority(
        tmp_path / "state",
        catalog=_catalog(lock),
        operation_log=log,
    )
    lock_path = tmp_path / "fixture.json"
    installer = QualifiedNativeComponentInstaller(
        state_authority=state,
        operation_log=log,
        acquirer=acquirer,
        install_root=tmp_path / "installed",
        probe=_Probe(payload, fail=fail_probe),
        lock_resolver=lambda _source: (lock_path, lock),
    )
    return installer, state, broker, downloader, log


def test_reviewed_acquisition_and_transaction_install_as_one_exact_operation(
    tmp_path: Path,
):
    payload = b"#!/bin/sh\nprintf 'fixture-cli 1.2.3\\n'\n"
    archive = _archive(payload)
    lock = _lock(archive, payload)
    installer, state, broker, downloader, log = _installer(
        tmp_path, lock, archive, payload
    )
    plan = installer.plan(lock)

    receipt = installer.install(
        lock,
        plan,
        _request("operation-native-install"),
        confirmed=True,
        operation_id="operation-native-install",
        timeout_seconds=30,
    )

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(receipt.as_dict())
    assert receipt.status == "installed"
    assert receipt.h2_lease_id is not None
    assert downloader.calls == 1
    assert (tmp_path / "installed/components/cli.codex/bin/fixture").read_bytes() == payload
    assert state.load()["components"]["cli.codex"]["installed_version"] == "1.2.3"
    assert broker.snapshot()["active_count"] == 0
    event_types = [event["event_type"] for event in broker.events()]
    assert event_types == [
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
    ]
    log_types = [record["event_type"] for record in log.tail(limit=100)]
    assert "components.native.install.started" in log_types
    assert "components.artifact.download.completed" in log_types
    assert "components.transaction.execute.completed" in log_types
    assert "components.native.install.completed" in log_types


def test_no_change_plan_skips_acquisition_transaction_mutation_and_h2(tmp_path: Path):
    payload = b"fixture"
    archive = _archive(payload)
    lock = _lock(archive, payload)
    installer, _state, broker, downloader, _log = _installer(
        tmp_path, lock, archive, payload
    )
    initial = installer.plan(lock)
    installer.install(
        lock,
        initial,
        _request("operation-native-first"),
        confirmed=True,
        operation_id="operation-native-first",
        timeout_seconds=30,
    )
    event_count = len(broker.events())
    plan = installer.plan(lock)

    receipt = installer.install(
        lock,
        plan,
        _request("operation-native-no-change", 2),
        confirmed=True,
        operation_id="operation-native-no-change",
        timeout_seconds=30,
    )

    assert receipt.status == "no_changes"
    assert receipt.transaction_id is None
    assert receipt.acquisition_id is None
    assert receipt.artifact_path is None
    assert receipt.h2_lease_id is None
    assert downloader.calls == 1
    assert len(broker.events()) == event_count


def test_confirmation_stale_plan_and_wrong_operation_fail_before_network(tmp_path: Path):
    payload = b"fixture"
    archive = _archive(payload)
    lock = _lock(archive, payload)
    installer, _state, broker, downloader, _log = _installer(
        tmp_path, lock, archive, payload
    )
    plan = installer.plan(lock)

    with pytest.raises(NativeComponentInstallationError, match="confirmation"):
        installer.install(
            lock,
            plan,
            _request("operation-native-install"),
            confirmed=False,
            operation_id="operation-native-install",
            timeout_seconds=30,
        )
    changed = copy.deepcopy(plan)
    changed["estimated_cost"]["known_totals"]["download_bytes"] += 1
    with pytest.raises(ComponentPlanRejectedError, match="modified"):
        installer.install(
            lock,
            changed,
            _request("operation-native-install"),
            confirmed=True,
            operation_id="operation-native-install",
            timeout_seconds=30,
        )
    with pytest.raises(NativeComponentInstallationError, match="share"):
        installer.install(
            lock,
            plan,
            _request("operation-other"),
            confirmed=True,
            operation_id="operation-native-install",
            timeout_seconds=30,
        )
    assert downloader.calls == 0
    assert broker.events() == ()


def test_probe_failure_rolls_back_install_but_keeps_verified_cache(tmp_path: Path):
    payload = b"fixture"
    archive = _archive(payload)
    lock = _lock(archive, payload)
    installer, state, broker, downloader, _log = _installer(
        tmp_path,
        lock,
        archive,
        payload,
        fail_probe=True,
    )
    plan = installer.plan(lock)

    with pytest.raises(ComponentTransactionError, match="rolled back"):
        installer.install(
            lock,
            plan,
            _request("operation-native-failure"),
            confirmed=True,
            operation_id="operation-native-failure",
            timeout_seconds=30,
        )

    assert downloader.calls == 1
    assert broker.snapshot()["active_count"] == 0
    assert "cli.codex" not in state.load()["components"]
    assert not (tmp_path / "installed/components/cli.codex").exists()
    cache = (
        tmp_path
        / "cache/artifacts/sha256"
        / lock.artifact_sha256
        / lock.artifact_file_name
    )
    assert cache.read_bytes() == archive
