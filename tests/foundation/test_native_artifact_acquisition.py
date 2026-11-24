from __future__ import annotations

import hashlib
import io
import itertools
import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.native_artifact_acquisition import (
    ArtifactDownloadObservation,
    BoundedArtifactSink,
    HttpsNativeArtifactDownloader,
    NativeArtifactAcquisitionError,
    NativeArtifactAcquisitionNotConfirmed,
    QualifiedNativeArtifactAcquirer,
    _BoundedHttpsRedirectHandler,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.qualified_native_component import (
    QualifiedNativeComponentError,
    QualifiedNativeComponentLock,
    validate_qualified_native_component_lock,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "contracts/product/native-artifact-acquisition.schema.json"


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


def _broker(tmp_path: Path, *, network_receive: int = 1_000) -> GlobalResourceBroker:
    zero = _vector()
    return GlobalResourceBroker(
        tmp_path / "resources.sqlite3",
        ResourceBudget(_vector(network_receive=network_receive), zero, zero),
    )


def _request(request_id: str = "request-download-1") -> GlobalResourceRequest:
    return GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=request_id,
        operation_id="operation-download-1",
        workload_id="artifact-download-1",
        workload_kind="system",
        owner_instance_id="instance-test",
        admission_class=AdmissionClass("batch"),
        requested=_vector(network_receive=100),
        submitted_at_ns=100,
        lease_duration_ns=10_000,
        priority=500,
        preemptible=True,
    )


def _lock(payload: bytes) -> QualifiedNativeComponentLock:
    value = {
        "schema_version": "1.0.0",
        "component_id": "cli.codex",
        "platform": "linux",
        "architecture": "x86_64",
        "target": {"version": "1.2.3", "ref": "fixture-v1.2.3"},
        "artifact": {
            "file_name": "fixture-linux-x86_64.tar.gz",
            "url": "https://github.com/example/fixture-linux-x86_64.tar.gz",
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "format": "tar.gz",
            "member_policy": "exact_members",
        },
        "payloads": [
            {
                "archive_path": "fixture-linux-x86_64",
                "install_path": "bin/fixture",
                "bytes": 1,
                "sha256": hashlib.sha256(b"x").hexdigest(),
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
    return validate_qualified_native_component_lock(value)


class _BytesDownloader:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.calls = 0

    def download(
        self,
        url: str,
        sink: BoundedArtifactSink,
        *,
        expected_bytes: int,
        timeout_seconds: float,
    ) -> ArtifactDownloadObservation:
        self.calls += 1
        assert url.startswith("https://github.com/")
        assert expected_bytes > 0
        assert timeout_seconds == 30
        sink.write(self.payload)
        return ArtifactDownloadObservation("https://github.com", 0, len(self.payload))


class _BrokenOperationLog(OperationDebugLog):
    def emit(self, **_kwargs):
        raise OSError("fixture log failure")


def _acquirer(
    tmp_path: Path,
    broker: GlobalResourceBroker,
    downloader: _BytesDownloader,
    *,
    operation_log: OperationDebugLog | None = None,
) -> QualifiedNativeArtifactAcquirer:
    clock = itertools.count(100).__next__
    return QualifiedNativeArtifactAcquirer(
        cache_root=tmp_path / "cache",
        broker=broker,
        downloader=downloader,
        operation_log=operation_log,
        clock_ns=clock,
    )


def test_explicit_confirmation_precedes_every_write_or_resource_event(tmp_path: Path):
    payload = b"exact locked archive"
    broker = _broker(tmp_path)
    downloader = _BytesDownloader(payload)
    acquirer = _acquirer(tmp_path, broker, downloader)

    with pytest.raises(NativeArtifactAcquisitionNotConfirmed):
        acquirer.acquire(_lock(payload), _request(), confirmed=False, timeout_seconds=30)

    assert downloader.calls == 0
    assert broker.events() == ()
    assert not (tmp_path / "cache").exists()


@pytest.mark.parametrize("cached", ["valid", "corrupt", "missing", "symlink"])
def test_bundled_archive_is_exact_cache_only_without_network_or_resource_lease(tmp_path: Path, cached):
    payload = b"bundled native runtime archive"
    value = _lock(payload).as_dict()
    value["schema_version"] = "1.1.0"
    value["artifact"]["url"] = "ar-bundled://product"
    lock = validate_qualified_native_component_lock(value)
    assert lock.as_dict() == value
    schema = json.loads((ROOT / 'contracts/product/qualified-native-component-lock.schema.json').read_text())
    Draft202012Validator(schema).validate(value)
    value["schema_version"] = "1.0.0"
    with pytest.raises(QualifiedNativeComponentError, match="bundled"):
        validate_qualified_native_component_lock(value)
    broker = _broker(tmp_path, network_receive=0)
    downloader = _BytesDownloader(payload)
    acquirer = _acquirer(tmp_path, broker, downloader)
    path = acquirer.cache_root / "sha256" / lock.artifact_sha256 / lock.artifact_file_name
    path.parent.mkdir(parents=True)
    if cached == "symlink":
        target = tmp_path / "elsewhere"
        target.write_bytes(payload)
        path.symlink_to(target)
    elif cached != "missing":
        path.write_bytes(payload if cached == "valid" else b"x" * len(payload))
    request = replace(_request(), requested=replace(_vector(), cpu_millicores=1))
    if cached == "valid":
        receipt = acquirer.acquire(lock, request, confirmed=True)
        assert receipt.cache_hit and receipt.schema_version == 2
        Draft202012Validator(json.loads(SCHEMA_PATH.read_text())).validate(receipt.as_dict())
        with pytest.raises(ValueError, match="schema"):
            replace(receipt, schema_version=1)
        with pytest.raises(ValueError, match="bundled"):
            replace(receipt, cache_hit=False)
    else:
        with pytest.raises(NativeArtifactAcquisitionError):
            acquirer.acquire(lock, request, confirmed=True)
    assert downloader.calls == 0 and broker.events() == ()


def test_exact_download_is_h2_owned_cached_logged_and_schema_valid(tmp_path: Path):
    payload = b"exact locked archive"
    broker = _broker(tmp_path)
    downloader = _BytesDownloader(payload)
    operation_log = OperationDebugLog(tmp_path / "logs")
    acquirer = _acquirer(
        tmp_path,
        broker,
        downloader,
        operation_log=operation_log,
    )

    receipt = acquirer.acquire(
        _lock(payload), _request(), confirmed=True, timeout_seconds=30
    )

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(receipt.as_dict())
    assert Path(receipt.artifact_path).read_bytes() == payload
    assert receipt.cache_hit is False
    assert receipt.source_origin == "https://github.com"
    assert downloader.calls == 1
    assert broker.snapshot()["active_count"] == 0
    assert [event["event_type"] for event in broker.events()] == [
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
    ]
    binding = broker.activity_bindings()[0]
    assert binding.activity_kind == "download_job"
    assert binding.status == "stopped"
    assert [record["event_type"] for record in operation_log.tail(limit=10)] == [
        "components.artifact.download.started",
        "components.artifact.download.completed",
    ]


def test_cache_hit_rehashes_without_network_or_second_h2_lease(tmp_path: Path):
    payload = b"exact locked archive"
    broker = _broker(tmp_path)
    downloader = _BytesDownloader(payload)
    acquirer = _acquirer(tmp_path, broker, downloader)
    lock = _lock(payload)

    first = acquirer.acquire(lock, _request(), confirmed=True, timeout_seconds=30)
    event_count = len(broker.events())
    second = acquirer.acquire(lock, _request(), confirmed=True, timeout_seconds=30)

    assert not first.cache_hit
    assert second.cache_hit
    assert second.request_sha256 is None
    assert second.lease_id is None
    assert downloader.calls == 1
    assert len(broker.events()) == event_count


@pytest.mark.parametrize("failure", ["wrong_hash", "oversize"])
def test_mismatched_download_fails_closed_and_closes_h2(
    tmp_path: Path, failure: str
):
    expected = b"expected locked archive"
    downloaded = (
        b"X" * len(expected) if failure == "wrong_hash" else expected + b"X"
    )
    broker = _broker(tmp_path)
    downloader = _BytesDownloader(downloaded)
    acquirer = _acquirer(tmp_path, broker, downloader)
    lock = _lock(expected)

    with pytest.raises(NativeArtifactAcquisitionError):
        acquirer.acquire(lock, _request(), confirmed=True, timeout_seconds=30)

    final_path = (
        tmp_path
        / "cache/artifacts/sha256"
        / lock.artifact_sha256
        / lock.artifact_file_name
    )
    assert not final_path.exists()
    assert list((tmp_path / "cache/artifacts/.downloads").glob("*.part")) == []
    assert broker.snapshot()["active_count"] == 0
    assert [event["event_type"] for event in broker.events()][-2:] == [
        "activity_stopped",
        "released",
    ]


def test_tampered_cache_never_reaches_network_or_h2(tmp_path: Path):
    payload = b"exact locked archive"
    broker = _broker(tmp_path)
    downloader = _BytesDownloader(payload)
    acquirer = _acquirer(tmp_path, broker, downloader)
    lock = _lock(payload)
    receipt = acquirer.acquire(
        lock, _request(), confirmed=True, timeout_seconds=30
    )
    event_count = len(broker.events())
    Path(receipt.artifact_path).write_bytes(b"X" * len(payload))

    with pytest.raises(NativeArtifactAcquisitionError, match="SHA-256"):
        acquirer.acquire(lock, _request(), confirmed=True, timeout_seconds=30)

    assert downloader.calls == 1
    assert len(broker.events()) == event_count


def test_concurrent_same_artifact_downloads_once(tmp_path: Path):
    payload = b"exact locked archive"
    broker = _broker(tmp_path)
    downloader = _BytesDownloader(payload)
    acquirer = _acquirer(tmp_path, broker, downloader)
    lock = _lock(payload)

    def acquire(_index: int):
        return acquirer.acquire(
            lock, _request(), confirmed=True, timeout_seconds=30
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        receipts = tuple(pool.map(acquire, range(8)))

    assert downloader.calls == 1
    assert sum(not receipt.cache_hit for receipt in receipts) == 1
    assert sum(receipt.cache_hit for receipt in receipts) == 7
    assert broker.snapshot()["active_count"] == 0


def test_h2_rejection_and_log_failure_never_leak_a_lease(tmp_path: Path):
    payload = b"exact locked archive"
    rejected_broker = _broker(tmp_path / "rejected", network_receive=50)
    rejected_downloader = _BytesDownloader(payload)
    rejected = _acquirer(tmp_path / "rejected", rejected_broker, rejected_downloader)
    with pytest.raises(NativeArtifactAcquisitionError, match="insufficient"):
        rejected.acquire(
            _lock(payload), _request(), confirmed=True, timeout_seconds=30
        )
    assert rejected_downloader.calls == 0
    assert rejected_broker.snapshot()["active_count"] == 0

    log_broker = _broker(tmp_path / "log")
    log_downloader = _BytesDownloader(payload)
    log_failure = _acquirer(
        tmp_path / "log",
        log_broker,
        log_downloader,
        operation_log=_BrokenOperationLog(tmp_path / "broken-logs"),
    )
    with pytest.raises(NativeArtifactAcquisitionError):
        log_failure.acquire(
            _lock(payload), _request(), confirmed=True, timeout_seconds=30
        )
    assert log_downloader.calls == 0
    assert log_broker.snapshot()["active_count"] == 0
    assert [event["event_type"] for event in log_broker.events()] == [
        "admitted",
        "released",
    ]


def test_https_transport_rejects_unqualified_urls_and_redirects_without_network():
    downloader = HttpsNativeArtifactDownloader(
        allowed_redirect_hosts=("github.com", "objects.githubusercontent.com")
    )
    sink = BoundedArtifactSink(io.BytesIO(), 1)
    with pytest.raises(NativeArtifactAcquisitionError, match="qualified HTTPS"):
        downloader.download(
            "http://github.com/archive",
            sink,
            expected_bytes=1,
            timeout_seconds=30,
        )
    with pytest.raises(NativeArtifactAcquisitionError, match="qualified HTTPS"):
        downloader.download(
            "https://example.com/archive",
            sink,
            expected_bytes=1,
            timeout_seconds=30,
        )

    handler = _BoundedHttpsRedirectHandler(
        ("github.com", "objects.githubusercontent.com")
    )
    request = urllib.request.Request("https://github.com/archive")
    with pytest.raises(urllib.error.HTTPError, match="qualified HTTPS host"):
        handler.redirect_request(
            request,
            None,
            302,
            "Found",
            {},
            "http://github.com/next",
        )
    handler.redirect_count = 5
    with pytest.raises(urllib.error.HTTPError, match="redirect count"):
        handler.redirect_request(
            request,
            None,
            302,
            "Found",
            {},
            "https://objects.githubusercontent.com/next",
        )
