"""User-confirmed, H2-attributed acquisition of exact native artifacts."""

from __future__ import annotations

import hashlib
import os
import re
import ssl
import stat
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Callable, Iterator, Protocol
from urllib.parse import urlsplit

from .disk_space import NotEnoughDiskSpace, require_free
from .global_resource_broker import GlobalResourceBroker
from .global_resource_contracts import GlobalResourceRequest
from .operation_debug_log import OperationDebugLog
from .qualified_native_component import (
    BUNDLED_NATIVE_ARTIFACT_ORIGIN,
    MAX_NATIVE_COMPONENT_ARCHIVE_BYTES,
    QualifiedNativeComponentLock,
)


NATIVE_ARTIFACT_ACQUISITION_SCHEMA_VERSION = 1
BUNDLED_NATIVE_ARTIFACT_ACQUISITION_SCHEMA_VERSION = 2
MAX_ARTIFACT_REDIRECTS = 5
MAX_ARTIFACT_DOWNLOAD_TIMEOUT_SECONDS = 1800.0
ARTIFACT_DOWNLOAD_CHUNK_BYTES = 1024 * 1024

_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_ACQUISITION_ID = re.compile(r"\Aacquire-[0-9a-f]{48}\Z")


class NativeArtifactAcquisitionError(RuntimeError):
    """An artifact was not safely acquired or its H2 ownership did not close."""


class NativeArtifactAcquisitionNotConfirmed(NativeArtifactAcquisitionError):
    """The user did not explicitly authorize network acquisition."""


class NativeArtifactNotEnoughSpace(NativeArtifactAcquisitionError, NotEnoughDiskSpace):
    """storage1: the component cache's disk lacks the room for the archive; nothing was downloaded."""


@dataclass(frozen=True)
class ArtifactDownloadObservation:
    source_origin: str
    redirect_count: int
    bytes_written: int

    def __post_init__(self) -> None:
        parsed = urlsplit(self.source_origin)
        if self.source_origin != BUNDLED_NATIVE_ARTIFACT_ORIGIN and (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("source_origin must be an HTTPS origin without path data")
        if (
            isinstance(self.redirect_count, bool)
            or not isinstance(self.redirect_count, int)
            or not 0 <= self.redirect_count <= MAX_ARTIFACT_REDIRECTS
        ):
            raise ValueError("redirect_count is outside its bound")
        if (
            isinstance(self.bytes_written, bool)
            or not isinstance(self.bytes_written, int)
            or not 1 <= self.bytes_written <= MAX_NATIVE_COMPONENT_ARCHIVE_BYTES
        ):
            raise ValueError("bytes_written is outside its bound")


class BoundedArtifactSink:
    """The acquirer-owned byte bound and digest, independent of transport."""

    def __init__(self, stream: BinaryIO, expected_bytes: int) -> None:
        self.stream = stream
        self.expected_bytes = expected_bytes
        self.bytes_written = 0
        self.digest = hashlib.sha256()

    def write(self, value: bytes) -> int:
        if not isinstance(value, bytes) or not value:
            raise NativeArtifactAcquisitionError(
                "artifact transport produced an invalid byte chunk"
            )
        next_size = self.bytes_written + len(value)
        if next_size > self.expected_bytes:
            raise NativeArtifactAcquisitionError(
                "artifact download exceeded the exact locked byte count"
            )
        written = self.stream.write(value)
        if written != len(value):
            raise NativeArtifactAcquisitionError("artifact cache write was incomplete")
        self.bytes_written = next_size
        self.digest.update(value)
        return written

    @property
    def sha256(self) -> str:
        return self.digest.hexdigest()


class NativeArtifactDownloader(Protocol):
    def download(
        self,
        url: str,
        sink: BoundedArtifactSink,
        *,
        expected_bytes: int,
        timeout_seconds: float,
    ) -> ArtifactDownloadObservation: ...


class CacheOnlyNativeArtifactDownloader:
    """Bundled packages have no network transport or arbitrary file lookup."""

    def download(self, *args, **kwargs):
        raise NativeArtifactAcquisitionError(
            "Bundled runtime package is missing; restore the exact package before installing"
        )


class _BoundedHttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: Iterable[str]) -> None:
        super().__init__()
        self.allowed_hosts = frozenset(host.lower() for host in allowed_hosts)
        if not self.allowed_hosts:
            raise ValueError("allowed redirect hosts cannot be empty")
        self.redirect_count = 0

    def redirect_request(
        self,
        request: urllib.request.Request,
        file_pointer: BinaryIO,
        code: int,
        message: str,
        headers: Mapping[str, str],
        new_url: str,
    ) -> urllib.request.Request | None:
        parsed = urlsplit(new_url)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in self.allowed_hosts:
            raise urllib.error.HTTPError(
                request.full_url,
                code,
                "artifact redirect left the qualified HTTPS host set",
                headers,
                file_pointer,
            )
        self.redirect_count += 1
        if self.redirect_count > MAX_ARTIFACT_REDIRECTS:
            raise urllib.error.HTTPError(
                request.full_url,
                code,
                "artifact redirect count exceeded its bound",
                headers,
                file_pointer,
            )
        return super().redirect_request(
            request,
            file_pointer,
            code,
            message,
            headers,
            new_url,
        )


class HttpsNativeArtifactDownloader:
    """TLS-only streaming transport with an explicit redirect host set."""

    def __init__(self, *, allowed_redirect_hosts: Iterable[str]) -> None:
        self.allowed_redirect_hosts = tuple(sorted(set(allowed_redirect_hosts)))
        if not self.allowed_redirect_hosts:
            raise ValueError("allowed_redirect_hosts cannot be empty")

    @staticmethod
    def _origin(url: str) -> str:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise NativeArtifactAcquisitionError("artifact response URL is not HTTPS")
        port = "" if parsed.port in {None, 443} else f":{parsed.port}"
        return f"https://{parsed.hostname.lower()}{port}"

    def download(
        self,
        url: str,
        sink: BoundedArtifactSink,
        *,
        expected_bytes: int,
        timeout_seconds: float,
    ) -> ArtifactDownloadObservation:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in {
            host.lower() for host in self.allowed_redirect_hosts
        }:
            raise NativeArtifactAcquisitionError(
                "artifact URL is outside the qualified HTTPS host set"
            )
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 1 <= float(timeout_seconds) <= MAX_ARTIFACT_DOWNLOAD_TIMEOUT_SECONDS
        ):
            raise ValueError("artifact timeout is outside 1..1800 seconds")
        handler = _BoundedHttpsRedirectHandler(self.allowed_redirect_hosts)
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            handler,
        )
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/octet-stream",
                "Accept-Encoding": "identity",
                "User-Agent": "Agent-Rocko-qualified-artifact/1",
            },
            method="GET",
        )
        try:
            with opener.open(request, timeout=float(timeout_seconds)) as response:
                if response.status != 200:
                    raise NativeArtifactAcquisitionError(
                        "artifact server did not return HTTP 200"
                    )
                content_length = response.headers.get("Content-Length")
                if content_length is not None:
                    try:
                        observed_length = int(content_length)
                    except ValueError as error:
                        raise NativeArtifactAcquisitionError(
                            "artifact Content-Length is invalid"
                        ) from error
                    if observed_length != expected_bytes:
                        raise NativeArtifactAcquisitionError(
                            "artifact Content-Length differs from lock"
                        )
                while chunk := response.read(ARTIFACT_DOWNLOAD_CHUNK_BYTES):
                    sink.write(chunk)
                origin = self._origin(response.geturl())
        except NativeArtifactAcquisitionError:
            raise
        except (OSError, TimeoutError, urllib.error.URLError) as error:
            raise NativeArtifactAcquisitionError("artifact HTTPS download failed") from error
        return ArtifactDownloadObservation(
            source_origin=origin,
            redirect_count=handler.redirect_count,
            bytes_written=sink.bytes_written,
        )


@dataclass(frozen=True)
class NativeArtifactAcquisitionReceipt:
    schema_version: int
    acquisition_id: str
    component_id: str
    qualified_lock_sha256: str
    artifact_path: str
    artifact_bytes: int
    artifact_sha256: str
    cache_hit: bool
    source_origin: str
    redirect_count: int
    request_sha256: str | None
    lease_id: str | None
    fencing_token: int | None
    started_at_ns: int
    completed_at_ns: int

    def __post_init__(self) -> None:
        bundled = self.source_origin == BUNDLED_NATIVE_ARTIFACT_ORIGIN
        expected_version = (BUNDLED_NATIVE_ARTIFACT_ACQUISITION_SCHEMA_VERSION
                            if bundled else NATIVE_ARTIFACT_ACQUISITION_SCHEMA_VERSION)
        if self.schema_version != expected_version:
            raise ValueError("artifact acquisition schema is unsupported")
        if _ACQUISITION_ID.fullmatch(self.acquisition_id) is None:
            raise ValueError("acquisition_id is invalid")
        if not isinstance(self.component_id, str) or not self.component_id:
            raise ValueError("component_id is invalid")
        for field in ("qualified_lock_sha256", "artifact_sha256"):
            if _SHA256.fullmatch(str(getattr(self, field))) is None:
                raise ValueError(f"{field} is invalid")
        path = Path(self.artifact_path)
        if not path.is_absolute():
            raise ValueError("artifact_path must be absolute")
        if (
            isinstance(self.artifact_bytes, bool)
            or not isinstance(self.artifact_bytes, int)
            or not 1 <= self.artifact_bytes <= MAX_NATIVE_COMPONENT_ARCHIVE_BYTES
        ):
            raise ValueError("artifact_bytes is invalid")
        if not isinstance(self.cache_hit, bool):
            raise TypeError("cache_hit must be a boolean")
        ArtifactDownloadObservation(
            self.source_origin, self.redirect_count, self.artifact_bytes
        )
        if bundled and (not self.cache_hit or self.redirect_count != 0):
            raise ValueError("bundled acquisition must be a verified cache hit without redirects")
        if self.cache_hit:
            if any(
                item is not None
                for item in (self.request_sha256, self.lease_id, self.fencing_token)
            ):
                raise ValueError("cache-hit receipt cannot claim a resource lease")
        else:
            if (
                self.request_sha256 is None
                or _SHA256.fullmatch(self.request_sha256) is None
                or not self.lease_id
                or isinstance(self.fencing_token, bool)
                or not isinstance(self.fencing_token, int)
                or self.fencing_token < 1
            ):
                raise ValueError("download receipt must bind its H2 lease")
        if (
            isinstance(self.started_at_ns, bool)
            or not isinstance(self.started_at_ns, int)
            or self.started_at_ns < 1
            or isinstance(self.completed_at_ns, bool)
            or not isinstance(self.completed_at_ns, int)
            or self.completed_at_ns < self.started_at_ns
        ):
            raise ValueError("artifact acquisition clocks are invalid")

    def as_dict(self) -> dict[str, Any]:
        return {field: getattr(self, field) for field in self.__dataclass_fields__}


def _origin(url: str) -> str:
    if url == BUNDLED_NATIVE_ARTIFACT_ORIGIN:
        return url
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise NativeArtifactAcquisitionError("qualified artifact URL is not HTTPS")
    port = "" if parsed.port in {None, 443} else f":{parsed.port}"
    return f"https://{parsed.hostname.lower()}{port}"


class QualifiedNativeArtifactAcquirer:
    """Acquire one exact lock under H2 and content-addressed cache authority."""

    def __init__(
        self,
        *,
        cache_root: str | Path,
        broker: GlobalResourceBroker,
        downloader: NativeArtifactDownloader,
        bundled_roots: tuple[Path, ...] = (),
        operation_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
        payload_home: Any = None,
    ) -> None:
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        if not callable(getattr(downloader, "download", None)):
            raise TypeError("downloader must implement the native artifact contract")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        self.cache_root = Path(os.path.abspath(os.fspath(cache_root))) / "artifacts"
        self.broker = broker
        self.downloader = downloader
        self.bundled_roots = tuple(Path(root) for root in bundled_roots)
        self.operation_log = operation_log
        self.clock_ns = clock_ns
        self.lock_path = self.cache_root / "acquisition.lock"
        self._lock = threading.RLock()
        # Baby step 8 (W2): None when AR_PAYLOAD_HOME is 0. Its store is this cache (cache_root/sha256/...).
        self.payload_home = payload_home

    def _ensure_root(self) -> None:
        self.cache_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.cache_root.is_symlink() or not self.cache_root.is_dir():
            raise NativeArtifactAcquisitionError("artifact cache root must be a real directory")

    @staticmethod
    def _ensure_directory(path: Path, label: str) -> None:
        path.mkdir(exist_ok=True, mode=0o700)
        if path.is_symlink() or not path.is_dir():
            raise NativeArtifactAcquisitionError(f"{label} must be a real directory")

    @contextmanager
    def _process_lock(self) -> Iterator[None]:
        self._ensure_root()
        if self.lock_path.exists() or self.lock_path.is_symlink():
            mode = self.lock_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise NativeArtifactAcquisitionError("artifact acquisition lock is invalid")
        descriptor = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(descriptor).st_size == 0:
                    os.write(descriptor, b"\0")
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)

    @staticmethod
    def _verify_cached(path: Path, lock: QualifiedNativeComponentLock) -> None:
        if path.is_symlink() or not path.is_file():
            raise NativeArtifactAcquisitionError("cached artifact is not a regular file")
        if path.stat().st_size != lock.artifact_bytes:
            raise NativeArtifactAcquisitionError("cached artifact size differs from lock")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(ARTIFACT_DOWNLOAD_CHUNK_BYTES):
                digest.update(chunk)
        if digest.hexdigest() != lock.artifact_sha256:
            raise NativeArtifactAcquisitionError("cached artifact SHA-256 differs from lock")

    def _emit(
        self,
        event_type: str,
        message: str,
        *,
        lock: QualifiedNativeComponentLock,
        outcome: str,
        details: Mapping[str, Any],
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="native-artifact-acquisition",
            message=message,
            correlation={
                "component_id": lock.component_id,
                "qualified_lock_sha256": lock.lock_sha256,
            },
            details=dict(details),
            outcome=outcome,
            durable=True,
        )

    def _receipt(
        self,
        lock: QualifiedNativeComponentLock,
        path: Path,
        *,
        cache_hit: bool,
        observation: ArtifactDownloadObservation,
        request: GlobalResourceRequest | None,
        lease_id: str | None,
        fencing_token: int | None,
        started_at_ns: int,
        completed_at_ns: int,
    ) -> NativeArtifactAcquisitionReceipt:
        identity = hashlib.sha256(
            (lock.lock_sha256 + ("cache" if request is None else request.sha256())).encode()
        ).hexdigest()[:48]
        return NativeArtifactAcquisitionReceipt(
            (BUNDLED_NATIVE_ARTIFACT_ACQUISITION_SCHEMA_VERSION
             if lock.artifact_url == BUNDLED_NATIVE_ARTIFACT_ORIGIN
             else NATIVE_ARTIFACT_ACQUISITION_SCHEMA_VERSION),
            f"acquire-{identity}",
            lock.component_id,
            lock.lock_sha256,
            str(path),
            lock.artifact_bytes,
            lock.artifact_sha256,
            cache_hit,
            observation.source_origin,
            observation.redirect_count,
            None if request is None else request.sha256(),
            lease_id,
            fencing_token,
            started_at_ns,
            completed_at_ns,
        )

    def acquire(
        self,
        lock: QualifiedNativeComponentLock,
        request: GlobalResourceRequest,
        *,
        confirmed: bool,
        timeout_seconds: float = 300,
    ) -> NativeArtifactAcquisitionReceipt:
        if not isinstance(lock, QualifiedNativeComponentLock):
            raise TypeError("lock must be a QualifiedNativeComponentLock")
        if not isinstance(confirmed, bool):
            raise TypeError("confirmed must be a boolean")
        if not confirmed:
            raise NativeArtifactAcquisitionNotConfirmed(
                "artifact acquisition requires explicit user confirmation"
            )
        if not isinstance(request, GlobalResourceRequest):
            raise TypeError("request must be a GlobalResourceRequest")
        if (
            request.workload_kind != "system"
            or (lock.artifact_url != BUNDLED_NATIVE_ARTIFACT_ORIGIN
                and request.requested.network_receive_bytes_per_second < 1)
        ):
            raise NativeArtifactAcquisitionError(
                "artifact acquisition requires an H2 system request with network receive capacity"
            )
        started_at_ns = max(int(self.clock_ns()), 1)
        artifact_directory = self.cache_root / "sha256" / lock.artifact_sha256
        artifact_path = artifact_directory / lock.artifact_file_name
        with self._lock, self._process_lock():
            content_store = self.cache_root / "sha256"
            self._ensure_directory(content_store, "artifact content store")
            if (lock.artifact_url == BUNDLED_NATIVE_ARTIFACT_ORIGIN
                    and not artifact_path.exists() and not artifact_path.is_symlink()):
                # Installed product assets are already a local immutable cache.
                # Use them directly; never turn this URI into an HTTP request or
                # duplicate a bundled archive in the writable cache.
                for root in self.bundled_roots:
                    candidate = root / lock.artifact_file_name
                    if any(path.is_symlink() or (
                        hasattr(path, "is_junction") and path.is_junction()
                    ) for path in (root, candidate)):
                        raise NativeArtifactAcquisitionError("bundled artifact traverses a link")
                    if root.is_dir() and candidate.exists():
                        self._verify_cached(candidate, lock)
                        artifact_path = candidate
                        break
            if (lock.artifact_url == BUNDLED_NATIVE_ARTIFACT_ORIGIN and self.payload_home is not None
                    and not artifact_path.exists() and not artifact_path.is_symlink()):
                # Baby step 8 (W2): in neither the image's homes nor this cache: the payload folder, then the address.
                # W2a C2: the fetched copy is checked again below, as every cached package is.
                from .payload_home import PayloadFile, PayloadRefused
                try:
                    artifact_path = self.payload_home.fetch(PayloadFile(
                        f"native-artifacts/{lock.artifact_file_name}", lock.artifact_sha256, lock.artifact_bytes))
                except (PayloadRefused, ValueError) as refusal:
                    missing = getattr(refusal, "reason", "") == "not_found"
                    raise NativeArtifactAcquisitionError(
                        ("Bundled runtime package is missing; " if missing else "") + str(refusal)) from None
            if artifact_path.exists() or artifact_path.is_symlink():
                self._verify_cached(artifact_path, lock)
                completed = max(int(self.clock_ns()), started_at_ns)
                observation = ArtifactDownloadObservation(
                    _origin(lock.artifact_url), 0, lock.artifact_bytes
                )
                receipt = self._receipt(
                    lock,
                    artifact_path,
                    cache_hit=True,
                    observation=observation,
                    request=None,
                    lease_id=None,
                    fencing_token=None,
                    started_at_ns=started_at_ns,
                    completed_at_ns=completed,
                )
                self._emit(
                    "components.artifact.cache_hit",
                    "Reused an exact qualified component artifact",
                    lock=lock,
                    outcome="reused",
                    details=receipt.as_dict(),
                )
                return receipt

            if lock.artifact_url == BUNDLED_NATIVE_ARTIFACT_ORIGIN:
                raise NativeArtifactAcquisitionError(
                    "Bundled runtime package is missing; restore the exact package before installing"
                )
            admitted = self.broker.admit(request, now_ns=started_at_ns)
            if not admitted.admitted or admitted.receipt is None:
                raise NativeArtifactAcquisitionError(
                    admitted.reason or "H2 rejected artifact acquisition"
                )
            resource_receipt = admitted.receipt
            activity_id = (
                f"download/{lock.lock_sha256[:32]}/{request.sha256()[:32]}"
            )
            activity_bound = False
            activity_closed = False
            temporary: Path | None = None
            primary_error: BaseException | None = None
            observation: ArtifactDownloadObservation | None = None
            try:
                self._emit(
                    "components.artifact.download.started",
                    "Started an H2-owned qualified component download",
                    lock=lock,
                    outcome="started",
                    details={
                        "request_sha256": request.sha256(),
                        "lease_id": resource_receipt.lease_id,
                        "artifact_bytes": lock.artifact_bytes,
                        "source_origin": _origin(lock.artifact_url),
                    },
                )
                self.broker.bind_activity(
                    resource_receipt,
                    activity_kind="download_job",
                    activity_id=activity_id,
                    now_ns=max(int(self.clock_ns()), started_at_ns),
                )
                activity_bound = True
                downloads = self.cache_root / ".downloads"
                self._ensure_directory(downloads, "artifact download staging root")
                # storage1: refuse before any byte is fetched when the cache's disk lacks the room.
                require_free(downloads, lock.artifact_bytes, what="This component download",
                             error=NativeArtifactNotEnoughSpace)
                descriptor, temporary_name = tempfile.mkstemp(
                    prefix=f".{lock.component_id}.", suffix=".part", dir=downloads
                )
                temporary = Path(temporary_name)
                with os.fdopen(descriptor, "w+b") as stream:
                    sink = BoundedArtifactSink(stream, lock.artifact_bytes)
                    observation = self.downloader.download(
                        lock.artifact_url,
                        sink,
                        expected_bytes=lock.artifact_bytes,
                        timeout_seconds=timeout_seconds,
                    )
                    if (
                        observation.bytes_written != sink.bytes_written
                        or sink.bytes_written != lock.artifact_bytes
                        or sink.sha256 != lock.artifact_sha256
                    ):
                        raise NativeArtifactAcquisitionError(
                            "downloaded artifact differs from its exact lock"
                        )
                    stream.flush()
                    os.fsync(stream.fileno())
                self._ensure_directory(
                    artifact_directory,
                    "artifact content-addressed directory",
                )
                os.replace(temporary, artifact_path)
                temporary = None
                self._verify_cached(artifact_path, lock)
            except BaseException as error:
                primary_error = error
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink()
                    except FileNotFoundError:
                        pass
                    except OSError as error:
                        if primary_error is None:
                            primary_error = error
                        elif hasattr(primary_error, "add_note"):
                            primary_error.add_note(
                                f"artifact staging cleanup also failed: {type(error).__name__}"
                            )
                cleanup_error: BaseException | None = None
                now_ns = max(int(self.clock_ns()), started_at_ns)
                if activity_bound:
                    try:
                        _, view = self.broker.confirm_activity_stopped(
                            lease_id=resource_receipt.lease_id,
                            fencing_token=resource_receipt.fencing_token,
                            owner_instance_id=request.owner_instance_id,
                            operation_id=request.operation_id,
                            activity_kind="download_job",
                            activity_id=activity_id,
                            now_ns=now_ns,
                            reason=(
                                "download_completed"
                                if primary_error is None
                                else "download_failed"
                            ),
                        )
                        activity_closed = True
                        if view.status == "active":
                            self.broker.release(
                                lease_id=resource_receipt.lease_id,
                                fencing_token=resource_receipt.fencing_token,
                                owner_instance_id=request.owner_instance_id,
                                operation_id=request.operation_id,
                                now_ns=max(int(self.clock_ns()), now_ns),
                                reason=(
                                    "download_completed"
                                    if primary_error is None
                                    else "download_failed"
                                ),
                            )
                    except BaseException as error:
                        cleanup_error = error
                else:
                    try:
                        self.broker.release(
                            lease_id=resource_receipt.lease_id,
                            fencing_token=resource_receipt.fencing_token,
                            owner_instance_id=request.owner_instance_id,
                            operation_id=request.operation_id,
                            now_ns=now_ns,
                            reason="download_binding_failed",
                        )
                    except BaseException as error:
                        cleanup_error = error
                if cleanup_error is not None:
                    if primary_error is not None and hasattr(primary_error, "add_note"):
                        primary_error.add_note(
                            f"H2 download cleanup also failed: {type(cleanup_error).__name__}"
                        )
                    else:
                        primary_error = NativeArtifactAcquisitionError(
                            "artifact transfer ended but H2 cleanup is incomplete"
                        )
                if activity_bound and not activity_closed and primary_error is None:
                    primary_error = NativeArtifactAcquisitionError(
                        "artifact transfer activity was not confirmed stopped"
                    )

            if primary_error is not None:
                try:
                    self._emit(
                        "components.artifact.download.failed",
                        "Qualified component download failed",
                        lock=lock,
                        outcome="failed",
                        level="ERROR",
                        details={
                            "error_type": type(primary_error).__name__,
                            "request_sha256": request.sha256(),
                            "lease_id": resource_receipt.lease_id,
                            **({} if cleanup_error is None else {"cleanup_error_type": type(cleanup_error).__name__}),
                        },
                    )
                except Exception as log_error:
                    if hasattr(primary_error, "add_note"):
                        primary_error.add_note(
                            "artifact failure logging also failed: "
                            f"{type(log_error).__name__}"
                        )
                if isinstance(primary_error, NativeArtifactAcquisitionError):
                    raise primary_error
                if isinstance(primary_error, Exception):
                    raise NativeArtifactAcquisitionError(
                        "qualified component download failed"
                    ) from primary_error
                raise primary_error
            if observation is None:
                raise NativeArtifactAcquisitionError(
                    "artifact download completed without an observation"
                )
            completed_at_ns = max(int(self.clock_ns()), started_at_ns)
            receipt = self._receipt(
                lock,
                artifact_path,
                cache_hit=False,
                observation=observation,
                request=request,
                lease_id=resource_receipt.lease_id,
                fencing_token=resource_receipt.fencing_token,
                started_at_ns=started_at_ns,
                completed_at_ns=completed_at_ns,
            )
            self._emit(
                "components.artifact.download.completed",
                "Qualified component artifact acquired and verified",
                lock=lock,
                outcome="completed",
                details=receipt.as_dict(),
            )
            return receipt


__all__ = [
    "ARTIFACT_DOWNLOAD_CHUNK_BYTES",
    "ArtifactDownloadObservation",
    "BoundedArtifactSink",
    "CacheOnlyNativeArtifactDownloader",
    "BUNDLED_NATIVE_ARTIFACT_ACQUISITION_SCHEMA_VERSION",
    "HttpsNativeArtifactDownloader",
    "MAX_ARTIFACT_DOWNLOAD_TIMEOUT_SECONDS",
    "MAX_ARTIFACT_REDIRECTS",
    "NATIVE_ARTIFACT_ACQUISITION_SCHEMA_VERSION",
    "NativeArtifactAcquisitionError",
    "NativeArtifactAcquisitionNotConfirmed",
    "NativeArtifactAcquisitionReceipt",
    "NativeArtifactDownloader",
    "QualifiedNativeArtifactAcquirer",
]
