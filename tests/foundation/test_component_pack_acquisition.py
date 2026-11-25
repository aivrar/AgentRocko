from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.component_application_services import (
    _application_error,
    build_component_application_service_bindings,
)
from agent_rocko.component_pack_acquisition import (
    ComponentPackAcquisitionError,
    ComponentPackAcquisitionNotConfirmed,
    ComponentPackAcquisitionTimedOut,
    ComponentPackDownloadObservation,
    ComponentPackResourceRequestFactory,
    HttpsComponentPackDownloader,
    QualifiedComponentPackAcquirer,
)
from agent_rocko.component_packs import (
    QualifiedComponentPackManager,
    QualifiedPackCacheProvider,
    validate_component_pack_lock,
)
from agent_rocko.component_transaction import ComponentPlanRejectedError
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
    validate_optional_component_catalog,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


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
        ResourceBudget(_vector(network_receive=10_000), zero, zero),
    )


def _catalog() -> dict:
    value = copy.deepcopy(load_optional_component_catalog())
    for item in value["components"]:
        if item["id"] == "cli.codex":
            item["install_method"] = "donor_transfer"
            item["compatibility"]["environment"] = "native_executable"
            item["target"].update(version="0.153.2", ref="rust-v0.153.2",
                                  source="fixture-pack", qualification_status="qualified")
    return validate_optional_component_catalog(value)


def _pack(payload: bytes, sbom: bytes, *, https: bool = True) -> dict:
    prefix = "https://packages.example.test" if https else "qualification://fixture"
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
                    "source_uri": f"{prefix}/reviewed/codex.bin",
                    "executable": False,
                },
                {
                    "relative_path": "sbom/cyclonedx.json",
                    "sha256": _digest(sbom),
                    "size_bytes": len(sbom),
                    "media_type": "application/json",
                    "role": "sbom",
                    "license_id": "apache-2.0",
                    "source_uri": f"{prefix}/reviewed/codex.sbom.json",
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


class _FakeDownloaderFactory:
    def __init__(self, content_by_url: dict[str, bytes]) -> None:
        self.content_by_url = content_by_url
        self.allowed_host_calls: list[tuple[str, ...]] = []
        self.download_calls: list[str] = []

    def __call__(self, allowed_hosts):
        self.allowed_host_calls.append(tuple(allowed_hosts))
        return self

    def download(
        self,
        url,
        sink,
        *,
        expected_bytes,
        timeout_seconds,
    ):
        assert timeout_seconds >= 1
        content = self.content_by_url[url]
        assert expected_bytes == len(content)
        self.download_calls.append(url)
        midpoint = max(1, len(content) // 2)
        sink.write(content[:midpoint])
        if midpoint < len(content):
            sink.write(content[midpoint:])
        parsed = urlsplit(url)
        return ComponentPackDownloadObservation(
            f"https://{parsed.hostname}", 0, len(content)
        )


class _CancellingDownloaderFactory(_FakeDownloaderFactory):
    def __init__(self, content_by_url, cancel_event: threading.Event) -> None:
        super().__init__(content_by_url)
        self.cancel_event = cancel_event

    def download(
        self,
        url,
        sink,
        *,
        expected_bytes,
        timeout_seconds,
    ):
        del timeout_seconds
        content = self.content_by_url[url]
        assert expected_bytes == len(content)
        self.download_calls.append(url)
        midpoint = max(1, len(content) // 2)
        sink.write(content[:midpoint])
        self.cancel_event.set()
        sink.write(content[midpoint:])
        raise AssertionError("cancelled sink write must stop the transport")


class _MonotonicClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _TimingOutDownloaderFactory(_FakeDownloaderFactory):
    def __init__(self, content_by_url, monotonic: _MonotonicClock) -> None:
        super().__init__(content_by_url)
        self.monotonic = monotonic

    def download(
        self,
        url,
        sink,
        *,
        expected_bytes,
        timeout_seconds,
    ):
        assert 0 < timeout_seconds <= 1
        content = self.content_by_url[url]
        assert expected_bytes == len(content)
        self.download_calls.append(url)
        midpoint = max(1, len(content) // 2)
        sink.write(content[:midpoint])
        self.monotonic.now = 2.0
        sink.write(content[midpoint:])
        raise AssertionError("expired total deadline must stop the transport")


class _ScriptedHttpsResponse:
    def __init__(self, body: bytes, on_read) -> None:
        self.status = 200
        self.body = body
        self.on_read = on_read
        self.offset = 0
        self.read1_calls = 0

    def getheader(self, name, default=None):
        if name.casefold() == "content-length":
            return str(len(self.body))
        return default

    def read1(self, size=-1):
        assert size > 0
        self.read1_calls += 1
        self.on_read(self.read1_calls)
        if self.offset == len(self.body):
            return b""
        result = self.body[self.offset : self.offset + 1]
        self.offset += len(result)
        return result

    def read(self, _size=-1):
        raise AssertionError("bounded pack transport must use read1 cadence")


class _ScriptedHttpsConnection:
    def __init__(self, owner) -> None:
        self.owner = owner
        self.resource = None
        self.timeouts = []
        self.response = None
        self.closed = False

    def set_io_timeout(self, timeout_seconds):
        assert timeout_seconds > 0
        self.timeouts.append(timeout_seconds)

    def request(self, method, url, body=None, headers=None):
        assert method == "GET"
        assert body is None
        assert headers["Connection"] == "close"
        self.resource = url

    def getresponse(self):
        assert self.resource is not None
        body = self.owner.content_by_resource[self.resource]
        self.response = _ScriptedHttpsResponse(
            body,
            lambda read_count: self.owner.on_read(self.resource, read_count),
        )
        return self.response

    def close(self):
        self.closed = True


class _ScriptedHttpsConnectionFactory:
    def __init__(self, content_by_resource, on_read) -> None:
        self.content_by_resource = content_by_resource
        self.on_read = on_read
        self.connections = []

    def __call__(self, host, *, timeout_seconds, ssl_context):
        assert host == "packages.example.test"
        assert timeout_seconds > 0
        assert ssl_context is not None
        connection = _ScriptedHttpsConnection(self)
        self.connections.append(connection)
        return connection


class _BoundedHttpsDownloaderFactory:
    def __init__(self, connections) -> None:
        self.connections = connections

    def __call__(self, allowed_hosts):
        return HttpsComponentPackDownloader(
            allowed_redirect_hosts=allowed_hosts,
            io_timeout_seconds=0.25,
            connection_factory=self.connections,
        )


def _runtime(
    tmp_path: Path,
    *,
    https: bool = True,
    content_override=None,
    bundled_sbom: bool = False,
    source_host: str = "packages.example.test",
):
    payload = b"reviewed component payload - not loggable"
    sbom = b'{"bomFormat":"CycloneDX","specVersion":"1.6"}'
    lock = _pack(payload, sbom, https=https)
    for item in lock["files"]:
        item["source_uri"] = item["source_uri"].replace("packages.example.test", source_host)
    bundled_roots = ()
    if bundled_sbom:
        bundled_root = tmp_path / "bundled-product"
        bundled_path = bundled_root / "config/product/fixtures/codex.sbom.json"
        bundled_path.parent.mkdir(parents=True)
        bundled_path.write_bytes(sbom)
        lock["files"][1]["source_uri"] = (
            "ar-bundled://product/config/product/fixtures/codex.sbom.json"
        )
        lock = validate_component_pack_lock(lock)
        bundled_roots = (bundled_root,)
    content = {
        item["source_uri"]: (
            content_override.get(item["relative_path"], expected)
            if content_override is not None
            else expected
        )
        for item, expected in zip(lock["files"], (payload, sbom), strict=True)
        if item["source_uri"].startswith("https://")
    }
    factory = _FakeDownloaderFactory(content)
    broker = _broker(tmp_path)
    operation_log = OperationDebugLog(tmp_path / "logs")
    cache_root = tmp_path / "component-cache"
    acquirer = QualifiedComponentPackAcquirer(
        cache_root=cache_root,
        broker=broker,
        operation_log=operation_log,
        downloader_factory=factory,
    )
    request_factory = ComponentPackResourceRequestFactory(
        owner_instance_id="instance-test",
        requested=_vector(network_receive=100),
        lease_duration_ns=400 * 1_000_000_000,
    )
    authority = OptionalComponentStateAuthority(
        tmp_path / "state",
        catalog=_catalog(),
        operation_log=operation_log,
    )
    manager = QualifiedComponentPackManager(
        state_authority=authority,
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        install_root=tmp_path / "installed",
        locks={"cli.codex": lock},
        artifact_provider=QualifiedPackCacheProvider(
            cache_root, bundled_roots=bundled_roots
        ),
        operation_log=operation_log,
        acquirer=acquirer,
        acquisition_request_factory=request_factory,
    )
    return manager, acquirer, broker, operation_log, factory, lock, payload, sbom


def test_reviewed_multi_file_pack_acquires_to_cas_under_one_h2_lease(tmp_path):
    manager, _acquirer, broker, operation_log, factory, lock, payload, sbom = _runtime(
        tmp_path
    )
    review = manager.review(["cli.codex"], confirm_expensive=True)
    assert review["acquisition_ready"] is True
    assert review["packs"][0]["lock_sha256"]
    assert [item["relative_path"] for item in review["packs"][0]["files"]] == [
        "bin/codex",
        "sbom/cyclonedx.json",
    ]

    receipt = manager.acquire(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="acquire-pack-fixture",
        timeout_seconds=300,
    )

    assert receipt["pack_count"] == 1
    assert receipt["file_count"] == 2
    assert receipt["downloaded_blob_count"] == 2
    assert receipt["cache_hit_blob_count"] == 0
    assert receipt["installation_performed"] is False
    assert receipt["activation_performed"] is False
    assert receipt["live_python_mutation"] is False
    assert factory.allowed_host_calls == [("packages.example.test",)]
    assert set(factory.download_calls) == {item["source_uri"] for item in lock["files"]}
    cache = QualifiedPackCacheProvider(tmp_path / "component-cache")
    assert cache.resolve(lock["files"][0]).read_bytes() == payload
    assert cache.resolve(lock["files"][1]).read_bytes() == sbom
    assert broker.snapshot()["active_count"] == 0
    assert [item["event_type"] for item in broker.events()] == [
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
    ]
    log_text = json.dumps(operation_log.tail(limit=100), sort_keys=True)
    assert "components.pack.acquisition.completed" in log_text
    assert "reviewed/codex.bin" not in log_text
    assert payload.decode("utf-8") not in log_text


def test_reviewed_pack_live_progress_is_identity_scoped_and_cleared(tmp_path):
    manager, acquirer, broker, _log, factory, _lock, _payload, _sbom = _runtime(tmp_path)
    entered = threading.Event()
    release = threading.Event()

    class PausingDownloader(_FakeDownloaderFactory):
        def download(self, url, sink, *, expected_bytes, timeout_seconds):
            content = self.content_by_url[url]
            midpoint = max(1, len(content) // 2)
            sink.write(content[:midpoint])
            entered.set()
            assert release.wait(5), "progress reader must release the download"
            if midpoint < len(content):
                sink.write(content[midpoint:])
            parsed = urlsplit(url)
            return ComponentPackDownloadObservation(
                f"https://{parsed.hostname}", 0, len(content)
            )

    acquirer.downloader_factory = PausingDownloader(factory.content_by_url)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    digest = review["review_sha256"]
    operation_id = "progress-pack-fixture"
    result = {}

    def acquire():
        try:
            result["receipt"] = manager.acquire(
                review,
                accepted_license_sha256=review["required_license_acceptances"],
                confirmed=True,
                operation_id=operation_id,
                timeout_seconds=30,
            )
        except BaseException as error:
            result["error"] = error

    thread = threading.Thread(target=acquire)
    thread.start()
    try:
        assert entered.wait(5)
        progress = manager.acquisition_progress(digest, operation_id)
        assert progress["state"] == "downloading"
        assert progress["download_blob_count"] == 2
        assert progress["current_blob_index"] == 1
        assert 0 < progress["current_blob_bytes"] < progress["current_blob_size"]
        assert progress["verified_bytes"] == 0
        assert manager.acquisition_progress("0" * 64, operation_id) == {"state": "inactive"}
        assert manager.acquisition_progress(digest, "another-operation") == {"state": "inactive"}
        read = next(item for item in build_component_application_service_bindings(
            manager.state_authority, pack_manager=manager,
        ) if item.capability_id == "components.read")
        context = ApplicationServiceContext(
            "progress-read", ApplicationPrincipal.internal("pack-reader", ("components:read",)))
        projected = read.handler(context, {"action": "pack_acquisition_progress",
                                          "review_sha256": digest, "operation_id": operation_id})
        assert projected == progress
    finally:
        release.set()
        thread.join(10)
    assert not thread.is_alive()
    assert "error" not in result, result.get("error")
    assert result["receipt"]["downloaded_blob_count"] == 2
    assert manager.acquisition_progress(digest, operation_id) == {"state": "completed",
        "review_sha256": digest, "operation_id": operation_id, "cleanup_complete": True}
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("redirect", [
    "/resolved?etag=opaque-private-query",
    "https://us.aws.cdn.hf.co/resolved?Signature=opaque-private-query",
    "https://us.aws.cdn.hf.co.attacker.test/resolved?Signature=opaque-private-query",
    "http://huggingface.co/resolved",
    "https://user:password@huggingface.co/resolved",
    "https://huggingface.co:444/resolved",
    "https://huggingface.co/resolved#fragment",
])
@pytest.mark.parametrize("with_token", [False, True])
def test_hf_signed_pack_redirects_keep_hash_authority_and_safe_failures(tmp_path, redirect, with_token):
    manager, acquirer, broker, log, _factory, _lock, payload, _sbom = _runtime(
        tmp_path, source_host="huggingface.co", bundled_sbom=True,
    )
    token = "hf_TestToken123" if with_token else None
    connections = []
    observed_hosts = []

    class Connection:
        def __init__(self, host):
            self.host = host
            self.closed = False
            self.resource = None
            connections.append(self)

        def set_io_timeout(self, seconds):
            assert 0 < seconds <= 5

        def request(self, method, resource, body=None, headers=None):
            assert method == "GET" and body is None
            if with_token and self.host == "huggingface.co":
                assert headers["Authorization"] == f"Bearer {token}"
            else:
                assert "Authorization" not in headers
            self.resource = resource

        def getresponse(self):
            response = _ScriptedHttpsResponse(payload, lambda _count: None)
            if self.resource != "/resolved?" + urlsplit(redirect).query:
                response.status = 307
                response.getheader = lambda name, default=None: redirect if name == "Location" else default
            return response

        def close(self):
            self.closed = True

    def factory(hosts):
        observed_hosts.extend(hosts)
        return HttpsComponentPackDownloader(
            allowed_redirect_hosts=hosts,
            hugging_face_token=token,
            connection_factory=lambda host, **kwargs: Connection(host),
        )

    acquirer.downloader_factory = factory
    review = manager.review(["cli.codex"], confirm_expensive=True)
    binding = next(item for item in build_component_application_service_bindings(
        manager.state_authority, pack_manager=manager,
    ) if item.capability_id == "components.manage")
    context = ApplicationServiceContext("signed-pack", ApplicationPrincipal.internal("pack-tester", ("components:manage",)))
    request = {"action": "pack_acquire", "reviewed_bundle": review,
               "accepted_license_sha256": review["required_license_acceptances"],
               "confirmed": True, "operation_id": "signed-pack", "timeout_seconds": 30}
    accepted = redirect.startswith("/resolved?") or redirect.startswith("https://us.aws.cdn.hf.co/")
    if accepted:
        result = binding.handler(context, request)
        assert result["downloaded_blob_count"] == 1
        assert QualifiedPackCacheProvider(tmp_path / "component-cache").resolve(_lock["files"][0]).read_bytes() == payload
        assert connections[-1].resource.endswith("opaque-private-query")
    else:
        with pytest.raises(ApplicationServiceError) as failure:
            binding.handler(context, request)
        assert failure.value.code == "components.pack_acquisition_failed"
        assert "redirect" in str(failure.value).lower()
        assert "opaque-private-query" not in str(failure.value)
        assert len(connections) == 1  # Rejected before connecting to the redirect.
    assert set(observed_hosts) == {"huggingface.co", "us.aws.cdn.hf.co"}
    assert connections and all(connection.closed for connection in connections)
    assert broker.snapshot()["active_count"] == 0
    log_text = json.dumps(log.tail(limit=100))
    assert "opaque-private-query" not in log_text
    assert "Signature=" not in log_text
    assert token is None or token not in log_text
    if not accepted:
        assert '"failure_reason":' in log_text


def test_pack_lock_still_rejects_signed_query_as_permanent_source():
    from agent_rocko.component_pack_acquisition import qualified_pack_source

    with pytest.raises(ComponentPackAcquisitionError):
        qualified_pack_source("https://huggingface.co/model?Signature=private")


def test_mixed_https_and_bundled_pack_acquires_only_network_blob_then_installs(
    tmp_path,
):
    manager, _acquirer, broker, _log, factory, lock, payload, sbom = _runtime(
        tmp_path, bundled_sbom=True
    )
    review = manager.review(["cli.codex"], confirm_expensive=True)
    assert review["execution_ready"] is True
    assert review["acquisition_ready"] is True
    assert review["https_file_count"] == 1
    assert review["bundled_file_count"] == 1

    acquired = manager.acquire(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="acquire-mixed-pack",
    )
    assert acquired["file_count"] == 1
    assert acquired["downloaded_blob_count"] == 1
    assert factory.download_calls == [lock["files"][0]["source_uri"]]
    assert broker.snapshot()["active_count"] == 0

    installed = manager.install(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="install-mixed-pack",
    )
    assert installed["status"] == "installed"
    target = tmp_path / "installed/components/cli.codex"
    assert (target / "bin/codex").read_bytes() == payload
    assert (target / "sbom/cyclonedx.json").read_bytes() == sbom


def test_cache_only_reacquisition_does_not_admit_h2_or_call_transport(tmp_path):
    manager, _acquirer, broker, _log, factory, _lock, _payload, _sbom = _runtime(
        tmp_path
    )
    review = manager.review(["cli.codex"], confirm_expensive=True)
    accepted = review["required_license_acceptances"]
    manager.acquire(
        review,
        accepted_license_sha256=accepted,
        confirmed=True,
        operation_id="acquire-pack-first",
    )
    event_count = len(broker.events())
    download_count = len(factory.download_calls)

    receipt = manager.acquire(
        review,
        accepted_license_sha256=accepted,
        confirmed=True,
        operation_id="acquire-pack-cache-hit",
    )

    assert receipt["downloaded_blob_count"] == 0
    assert receipt["cache_hit_blob_count"] == 2
    assert receipt["request_sha256"] is None
    assert receipt["lease_id"] is None
    assert len(factory.download_calls) == download_count
    assert len(broker.events()) == event_count


def test_duplicate_locked_blob_downloads_once_and_keeps_two_file_identities(tmp_path):
    shared = b"one exact shared blob"
    lock = _pack(shared, shared)
    factory = _FakeDownloaderFactory(
        {item["source_uri"]: shared for item in lock["files"]}
    )
    broker = _broker(tmp_path)
    acquirer = QualifiedComponentPackAcquirer(
        cache_root=tmp_path / "component-cache",
        broker=broker,
        operation_log=OperationDebugLog(tmp_path / "logs"),
        downloader_factory=factory,
    )
    request = ComponentPackResourceRequestFactory(
        owner_instance_id="instance-test",
        requested=_vector(network_receive=100),
        lease_duration_ns=400 * 1_000_000_000,
    )("c" * 64, "acquire-deduplicated-pack", len(shared), 300)

    receipt = acquirer.acquire(
        [lock],
        request,
        reviewed_bundle_sha256="c" * 64,
        confirmed=True,
    ).as_dict()

    assert receipt["file_count"] == 2
    assert receipt["unique_blob_count"] == 1
    assert receipt["downloaded_blob_count"] == 1
    assert len(factory.download_calls) == 1
    files = receipt["packs"][0]["files"]
    assert len(files) == 2
    assert len({item["source_uri_sha256"] for item in files}) == 1


def test_confirmation_and_unqualified_sources_fail_before_effects(tmp_path):
    manager, _acquirer, broker, _log, factory, _lock, _payload, _sbom = _runtime(
        tmp_path, https=False
    )
    review = manager.review(["cli.codex"], confirm_expensive=True)
    assert review["execution_ready"] is True
    assert review["acquisition_ready"] is False
    assert {item["code"] for item in review["acquisition_blockers"]} == {
        "pack.source_not_qualified_https"
    }

    with pytest.raises(ComponentPlanRejectedError, match="confirmation"):
        manager.acquire(
            review,
            accepted_license_sha256=review["required_license_acceptances"],
            confirmed=False,
            operation_id="not-confirmed",
        )
    with pytest.raises(ComponentPlanRejectedError, match="not ready"):
        manager.acquire(
            review,
            accepted_license_sha256=review["required_license_acceptances"],
            confirmed=True,
            operation_id="source-not-qualified",
        )
    assert factory.download_calls == []
    assert broker.events() == ()


def test_wrong_digest_is_atomic_and_always_releases_h2(tmp_path):
    wrong_payload = b"x" * len(b"reviewed component payload - not loggable")
    manager, _acquirer, broker, operation_log, factory, lock, payload, _sbom = _runtime(
        tmp_path,
        content_override={"bin/codex": wrong_payload},
    )
    review = manager.review(["cli.codex"], confirm_expensive=True)

    with pytest.raises(ComponentPackAcquisitionError, match="differs"):
        manager.acquire(
            review,
            accepted_license_sha256=review["required_license_acceptances"],
            confirmed=True,
            operation_id="acquire-pack-bad-digest",
        )

    digest = lock["files"][0]["sha256"]
    assert not (tmp_path / "component-cache" / "sha256" / digest[:2] / digest).exists()
    assert list((tmp_path / "component-cache" / ".downloads").glob("*.part")) == []
    assert broker.snapshot()["active_count"] == 0
    assert [item["event_type"] for item in broker.events()] == [
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
    ]
    assert operation_log.tail(limit=5, event_type="components.pack.acquisition.failed")
    # Blob writes are individually atomic: an earlier verified blob may remain
    # as resumable cache progress, but the failing blob and its temp file do not.
    assert len(factory.download_calls) == 2


def test_acquirer_rejects_missing_confirmation_without_cache_or_h2(tmp_path):
    _manager, acquirer, broker, _log, factory, lock, _payload, _sbom = _runtime(
        tmp_path
    )
    request = ComponentPackResourceRequestFactory(
        owner_instance_id="instance-test",
        requested=_vector(network_receive=100),
        lease_duration_ns=400 * 1_000_000_000,
    )("b" * 64, "operation-not-confirmed", 100, 300)

    with pytest.raises(ComponentPackAcquisitionNotConfirmed):
        acquirer.acquire(
            [lock],
            request,
            reviewed_bundle_sha256="b" * 64,
            confirmed=False,
        )

    assert not (tmp_path / "component-cache").exists()
    assert broker.events() == ()
    assert factory.download_calls == []


def test_tampered_review_is_rejected_before_downloader_or_h2(tmp_path):
    manager, _acquirer, broker, _log, factory, _lock, _payload, _sbom = _runtime(
        tmp_path
    )
    review = manager.review(["cli.codex"], confirm_expensive=True)
    review["packs"][0]["files"][0]["size_bytes"] += 1

    with pytest.raises(ComponentPlanRejectedError, match="digest"):
        manager.acquire(
            review,
            accepted_license_sha256=review["required_license_acceptances"],
            confirmed=True,
            operation_id="tampered-review",
        )
    assert factory.download_calls == []
    assert broker.events() == ()


def test_components_manage_exposes_acquisition_as_a_separate_confirmed_action(
    tmp_path,
):
    manager, _acquirer, _broker_value, _log, factory, _lock, _payload, _sbom = _runtime(
        tmp_path
    )
    bindings = {
        item.capability_id: item
        for item in build_component_application_service_bindings(
            manager.state_authority,
            pack_manager=manager,
        )
    }
    context = ApplicationServiceContext(
        "request-pack-acquisition",
        ApplicationPrincipal.internal("pack-tester", ("components:manage",)),
    )
    capabilities = bindings["components.read"].handler(
        context, {"action": "capabilities"}
    )
    assert "pack_acquire" in capabilities["manage_actions"]
    assert capabilities["general_pack_acquisition_available"] is True
    review = bindings["components.manage"].handler(
        context,
        {
            "action": "pack_review",
            "component_ids": ["cli.codex"],
            "confirm_expensive": True,
            "repair_components": [],
        },
    )
    request = {
        "action": "pack_acquire",
        "reviewed_bundle": review,
        "accepted_license_sha256": review["required_license_acceptances"],
        "confirmed": False,
        "operation_id": "service-pack-acquire",
        "timeout_seconds": 300,
    }
    with pytest.raises(ApplicationServiceError) as error:
        bindings["components.manage"].handler(context, request)
    assert error.value.code == "components.confirmation_required"
    assert factory.download_calls == []

    request["confirmed"] = True
    result = bindings["components.manage"].handler(context, request)
    assert result["downloaded_blob_count"] == 2
    assert result["installation_performed"] is False
    assert result["activation_performed"] is False


def test_mid_stream_service_cancellation_stops_cache_commit_and_releases_h2(
    tmp_path,
):
    manager, _acquirer, broker, operation_log, factory, _lock, _payload, _sbom = (
        _runtime(tmp_path)
    )
    cancel_event = threading.Event()
    cancelling = _CancellingDownloaderFactory(
        dict(factory.content_by_url), cancel_event
    )
    manager.acquirer.downloader_factory = cancelling
    bindings = {
        item.capability_id: item
        for item in build_component_application_service_bindings(
            manager.state_authority,
            pack_manager=manager,
        )
    }
    context = ApplicationServiceContext(
        "request-cancel-pack-acquisition",
        ApplicationPrincipal.internal("pack-tester", ("components:manage",)),
        cancel_event=cancel_event,
    )
    review = bindings["components.manage"].handler(
        context,
        {
            "action": "pack_review",
            "component_ids": ["cli.codex"],
            "confirm_expensive": True,
            "repair_components": [],
        },
    )

    with pytest.raises(ApplicationServiceError) as error:
        bindings["components.manage"].handler(
            context,
            {
                "action": "pack_acquire",
                "reviewed_bundle": review,
                "accepted_license_sha256": review["required_license_acceptances"],
                "confirmed": True,
                "operation_id": "cancel-pack-mid-stream",
                "timeout_seconds": 300,
            },
        )

    assert error.value.code == "components.cancelled"
    assert cancel_event.is_set()
    assert len(cancelling.download_calls) == 1
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["active_activity_count"] == 0
    assert [item["event_type"] for item in broker.events()] == [
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
    ]
    assert list((tmp_path / "component-cache" / ".downloads").glob("*.part")) == []
    assert list((tmp_path / "component-cache" / "sha256").glob("*/*")) == []
    failure = operation_log.tail(
        limit=1, event_type="components.pack.acquisition.failed"
    )[0]
    assert failure["outcome"] == "cancelled"
    assert failure["details"]["error_type"] == ("ComponentPackAcquisitionCancelled")


def test_total_timeout_stops_progressing_transfer_and_releases_h2(tmp_path):
    manager, acquirer, broker, operation_log, factory, _lock, _payload, _sbom = (
        _runtime(tmp_path)
    )
    monotonic = _MonotonicClock()
    timing_out = _TimingOutDownloaderFactory(dict(factory.content_by_url), monotonic)
    acquirer.monotonic = monotonic
    acquirer.downloader_factory = timing_out
    review = manager.review(["cli.codex"], confirm_expensive=True)

    with pytest.raises(ComponentPackAcquisitionTimedOut, match="total timeout") as timeout_error:
        manager.acquire(
            review,
            accepted_license_sha256=review["required_license_acceptances"],
            confirmed=True,
            operation_id="timeout-pack-mid-stream",
            timeout_seconds=1,
        )

    assert len(timing_out.download_calls) == 1
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["active_activity_count"] == 0
    assert [item["event_type"] for item in broker.events()] == [
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
    ]
    assert list((tmp_path / "component-cache" / ".downloads").glob("*.part")) == []
    assert list((tmp_path / "component-cache" / "sha256").glob("*/*")) == []
    failure = operation_log.tail(
        limit=1, event_type="components.pack.acquisition.failed"
    )[0]
    assert failure["outcome"] == "failed"
    assert failure["details"]["error_type"] == "ComponentPackAcquisitionTimedOut"
    assert failure["details"]["failure_reason"] == "total_timeout"
    response_error = _application_error(timeout_error.value)
    assert response_error.code == "components.pack_acquisition_timeout"
    assert response_error.status == 503
    assert "longer timeout" in str(response_error)


def test_https_trickle_obeys_absolute_deadline_and_releases_h2(tmp_path):
    manager, acquirer, broker, _log, factory, lock, _payload, _sbom = _runtime(tmp_path)
    monotonic = _MonotonicClock()

    def advance_deadline(_resource, read_count):
        if read_count == 1:
            monotonic.now = 0.25
            return
        monotonic.now = 1.0
        raise TimeoutError("simulated socket deadline")

    connections = _ScriptedHttpsConnectionFactory(
        {
            urlsplit(url).path: content
            for url, content in factory.content_by_url.items()
        },
        advance_deadline,
    )
    acquirer.monotonic = monotonic
    acquirer.downloader_factory = _BoundedHttpsDownloaderFactory(connections)
    review = manager.review(["cli.codex"], confirm_expensive=True)

    with pytest.raises(ComponentPackAcquisitionTimedOut, match="total timeout"):
        manager.acquire(
            review,
            accepted_license_sha256=review["required_license_acceptances"],
            confirmed=True,
            operation_id="timeout-trickling-https-pack",
            timeout_seconds=1,
        )

    assert len(connections.connections) == 1
    connection = connections.connections[0]
    assert connection.response.read1_calls == 2
    assert connection.closed is True
    assert connection.timeouts
    assert max(connection.timeouts) <= 0.25
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["active_activity_count"] == 0
    assert [item["event_type"] for item in broker.events()] == [
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
    ]
    assert list((tmp_path / "component-cache" / ".downloads").glob("*.part")) == []
    digest = lock["files"][0]["sha256"]
    assert not (tmp_path / "component-cache" / "sha256" / digest[:2] / digest).exists()


def test_https_read_cancellation_closes_connection_and_releases_h2(tmp_path):
    manager, acquirer, broker, _log, factory, _lock, _payload, _sbom = _runtime(
        tmp_path
    )
    cancel_event = threading.Event()

    def cancel_during_read(_resource, read_count):
        if read_count == 1:
            cancel_event.set()
            raise TimeoutError("simulated cancelled socket read")

    connections = _ScriptedHttpsConnectionFactory(
        {
            urlsplit(url).path: content
            for url, content in factory.content_by_url.items()
        },
        cancel_during_read,
    )
    acquirer.downloader_factory = _BoundedHttpsDownloaderFactory(connections)
    bindings = {
        item.capability_id: item
        for item in build_component_application_service_bindings(
            manager.state_authority,
            pack_manager=manager,
        )
    }
    context = ApplicationServiceContext(
        "request-cancel-bounded-https-pack",
        ApplicationPrincipal.internal("pack-tester", ("components:manage",)),
        cancel_event=cancel_event,
    )
    review = bindings["components.manage"].handler(
        context,
        {
            "action": "pack_review",
            "component_ids": ["cli.codex"],
            "confirm_expensive": True,
            "repair_components": [],
        },
    )

    with pytest.raises(ApplicationServiceError) as error:
        bindings["components.manage"].handler(
            context,
            {
                "action": "pack_acquire",
                "reviewed_bundle": review,
                "accepted_license_sha256": review["required_license_acceptances"],
                "confirmed": True,
                "operation_id": "cancel-bounded-https-pack",
                "timeout_seconds": 300,
            },
        )

    assert error.value.code == "components.cancelled"
    assert len(connections.connections) == 1
    assert connections.connections[0].response.read1_calls == 1
    assert connections.connections[0].closed is True
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["active_activity_count"] == 0
    assert [item["event_type"] for item in broker.events()] == [
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
    ]
    assert list((tmp_path / "component-cache" / ".downloads").glob("*.part")) == []


def test_orphan_sweep_removes_only_owned_stale_regular_partials(tmp_path):
    manager, acquirer, _broker_value, _log, _factory, _lock, _payload, _sbom = _runtime(
        tmp_path
    )
    downloads = tmp_path / "component-cache" / ".downloads"
    downloads.mkdir(parents=True)
    now = time.time()
    acquirer.orphan_clock = lambda: now
    digest = "f" * 64
    stale = downloads / f".arpack.{digest}.stale01.part"
    fresh = downloads / f".arpack.{digest}.fresh001.part"
    unrelated = downloads / "third-party.part"
    matching_directory = downloads / f".arpack.{digest}.folder01.part"
    stale.write_bytes(b"owned stale partial")
    fresh.write_bytes(b"possibly active partial")
    unrelated.write_bytes(b"unrelated partial")
    matching_directory.mkdir()
    os.utime(stale, (now - 301, now - 301))
    os.utime(unrelated, (now - 301, now - 301))
    outside = tmp_path / "outside-partial-target"
    outside.write_bytes(b"must remain")
    matching_symlink = downloads / f".arpack.{digest}.linked01.part"
    try:
        matching_symlink.symlink_to(outside)
    except OSError:
        matching_symlink = None

    review = manager.review(["cli.codex"], confirm_expensive=True)
    manager.acquire(
        review,
        accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True,
        operation_id="sweep-owned-stale-pack-partials",
    )

    assert not stale.exists()
    assert fresh.read_bytes() == b"possibly active partial"
    assert unrelated.read_bytes() == b"unrelated partial"
    assert matching_directory.is_dir()
    assert outside.read_bytes() == b"must remain"
    if matching_symlink is not None:
        assert matching_symlink.is_symlink()


@pytest.mark.parametrize("status", [401, 403, 404])
def test_pack_access_refusal_explains_source_permissions_without_leaking_response(tmp_path, status):
    manager, acquirer, broker, log, _factory, _lock, payload, _sbom = _runtime(
        tmp_path, bundled_sbom=True,
    )
    connections = _ScriptedHttpsConnectionFactory(
        {"/reviewed/codex.bin": b"private server explanation and signed credential"},
        lambda _resource, _count: None,
    )

    class RefusedConnection(_ScriptedHttpsConnection):
        def getresponse(self):
            response = super().getresponse()
            response.status = status
            return response

    def factory(hosts):
        def connect(_host, **_kwargs):
            connection = RefusedConnection(connections)
            connections.connections.append(connection)
            return connection

        return HttpsComponentPackDownloader(
            allowed_redirect_hosts=hosts, connection_factory=connect,
        )

    acquirer.downloader_factory = factory
    review = manager.review(["cli.codex"], confirm_expensive=True)
    binding = next(item for item in build_component_application_service_bindings(
        manager.state_authority, pack_manager=manager,
    ) if item.capability_id == "components.manage")
    context = ApplicationServiceContext(
        "refused-source", ApplicationPrincipal.internal("pack-tester", ("components:manage",)))
    with pytest.raises(ApplicationServiceError) as failure:
        binding.handler(context, {"action": "pack_acquire", "reviewed_bundle": review,
                                 "accepted_license_sha256": review["required_license_acceptances"],
                                 "confirmed": True, "operation_id": "refused-source", "timeout_seconds": 30})
    assert failure.value.code == "components.pack_acquisition_failed"
    if status in {401, 403}:
        assert "refused access" in str(failure.value)
        assert "model-access approval" in str(failure.value)
    else:
        assert "did not return HTTP 200" in str(failure.value)
    assert len(connections.connections) == 1
    assert connections.connections[0].closed
    assert connections.connections[0].response.read1_calls == 0
    assert broker.snapshot()["active_count"] == 0
    assert manager.acquisition_progress(review["review_sha256"], "refused-source") == {
        "state": "failed", "review_sha256": review["review_sha256"],
        "operation_id": "refused-source", "cleanup_complete": True,
    }
    assert "private server explanation" not in str(failure.value)
    assert "private server explanation" not in str(log.tail(limit=100))
