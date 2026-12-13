"""Explicit, H2-owned acquisition of exact general component-pack blobs.

The component-pack installer consumes only an app-local content-addressed
cache.  This module fills that cache without activating a component, mutating
the direct Python installation, or executing donor code.  One reviewed bundle
uses one H2 lease for all missing blobs; cache hits need no resource lease.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import ssl
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Protocol
from urllib.parse import urljoin, urlsplit, urlunsplit

from .component_transaction import ComponentExecutionLockBusy, component_execution_lock, _fsync_directory
from .disk_space import NotEnoughDiskSpace, require_free
from .global_resource_broker import GlobalResourceBroker
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from .hugging_face_access import hugging_face_headers
from .operation_debug_log import OperationDebugLog
from .resource_contracts import ResourceVector


COMPONENT_PACK_ACQUISITION_SCHEMA_VERSION = 1
MAX_COMPONENT_PACK_BLOB_BYTES = 64 * 1024 * 1024 * 1024
MAX_COMPONENT_PACK_ACQUISITION_BYTES = 1024 * 1024 * 1024 * 1024
MAX_COMPONENT_PACK_ACQUISITION_FILES = 4096
MAX_COMPONENT_PACK_ACQUISITION_TIMEOUT_SECONDS = 1800.0
MAX_COMPONENT_PACK_REDIRECTS = 5
COMPONENT_PACK_DOWNLOAD_CHUNK_BYTES = 1024 * 1024
COMPONENT_PACK_IO_TIMEOUT_SECONDS = 5.0
COMPONENT_PACK_ORPHAN_STALE_SECONDS = 300.0
MAX_COMPONENT_PACK_DOWNLOAD_INVENTORY = 4096

_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_ENTRY_ID = re.compile(r"\A[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*\Z")
_OPERATION_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_ACQUISITION_ID = re.compile(r"\Apack-acquire-[0-9a-f]{48}\Z")
_OWNED_PART_NAME = re.compile(r"\A\.arpack\.[0-9a-f]{64}\.[A-Za-z0-9_-]{6,32}\.part\Z")


class ComponentPackAcquisitionError(RuntimeError):
    """A qualified pack blob was not safely acquired or H2 did not close."""


class ComponentPackNotEnoughSpace(ComponentPackAcquisitionError, NotEnoughDiskSpace):
    """storage1: the pack cache's disk lacks the room for the missing files; nothing was downloaded."""


class ComponentPackAcquisitionBusy(ComponentPackAcquisitionError):
    """Another exact cache operation holds acquisition admission; no work started."""


class ComponentPackAcquisitionTimedOut(ComponentPackAcquisitionError):
    """The selected total acquisition deadline expired."""

    reason = "total_timeout"
    public_message = (
        "Download exceeded its selected time limit. Verified files are retained; "
        "review and retry with a longer timeout."
    )


class ComponentPackTransportError(ComponentPackAcquisitionError):
    """A public transport diagnosis containing no response text or signed URL."""

    _MESSAGES = {
        "invalid_redirect": "The download server returned an invalid HTTPS redirect.",
        "untrusted_redirect": "The download redirected to a host outside the qualified source set.",
        "redirect_limit": "The download exceeded its redirect limit.",
        "http_status": "The download server did not return HTTP 200.",
        "access_denied": (
            "The download service refused access. Check account permissions and any "
            "required model-access approval; accepting a license in AR alone does "
            "not grant access on the download service."
        ),
        "content_encoding": "The download server returned an unsupported content encoding.",
        "content_length": "The download size does not match the qualified package.",
        "network": "The HTTPS connection failed or timed out. Check connectivity before retrying.",
    }

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(self._MESSAGES[reason])

    @property
    def public_message(self) -> str:
        return self._MESSAGES[self.reason]


class ComponentPackAcquisitionNotConfirmed(ComponentPackAcquisitionError):
    """The user did not explicitly authorize pack acquisition."""


class ComponentPackAcquisitionCancelled(ComponentPackAcquisitionError):
    """The caller cancelled pack acquisition before it completed."""


class ComponentPackAcquisitionUnavailable(ComponentPackAcquisitionError):
    """The pack acquisition authority is not composed."""


def _check_acquisition_control(
    *,
    cancellation_requested: Callable[[], bool] | None,
    deadline_monotonic: float | None,
    monotonic: Callable[[], float],
) -> None:
    if cancellation_requested is not None and cancellation_requested():
        raise ComponentPackAcquisitionCancelled(
            "component-pack acquisition was cancelled"
        )
    if deadline_monotonic is not None and float(monotonic()) >= deadline_monotonic:
        raise ComponentPackAcquisitionTimedOut(
            "component-pack acquisition exceeded its total timeout"
        )


@dataclass(frozen=True)
class QualifiedPackSource:
    """One credential-free HTTPS source identity from an exact pack lock."""

    uri: str
    origin: str
    host: str
    uri_sha256: str

    def as_public_dict(self) -> dict[str, str]:
        return {
            "source_origin": self.origin,
            "source_uri_sha256": self.uri_sha256,
        }


@dataclass(frozen=True)
class QualifiedBundledPackSource:
    """One immutable file already shipped inside the Agent Rocko source tree."""

    uri: str
    origin: str
    relative_path: str
    uri_sha256: str

    def as_public_dict(self) -> dict[str, str]:
        return {
            "source_origin": self.origin,
            "source_uri_sha256": self.uri_sha256,
        }


def qualified_pack_source(value: Any) -> QualifiedPackSource:
    """Validate one stable HTTPS source without logging path/query content."""

    return _pack_https_source(value, allow_query=False)


def _pack_https_source(value: Any, *, allow_query: bool) -> QualifiedPackSource:
    """Signed queries are transient transport data, never qualified lock URIs."""

    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 4096:
        raise ComponentPackAcquisitionError(
            "qualified pack source URI must be bounded text"
        )
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or (parsed.query and not allow_query)
        or parsed.fragment
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ComponentPackAcquisitionError(
            "qualified pack source must be credential-free HTTPS without query or fragment"
        )
    try:
        port = parsed.port
    except ValueError as error:
        raise ComponentPackAcquisitionError(
            "qualified pack source port is invalid"
        ) from error
    if port not in {None, 443}:
        raise ComponentPackAcquisitionError(
            "qualified pack source must use the standard HTTPS port"
        )
    host = parsed.hostname.lower()
    origin = f"https://{host}"
    return QualifiedPackSource(
        value,
        origin,
        host,
        hashlib.sha256(value.encode("utf-8")).hexdigest(),
    )


def qualified_bundled_pack_source(value: Any) -> QualifiedBundledPackSource:
    """Validate a canonical path under an explicitly supplied AR source root."""

    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 4096:
        raise ComponentPackAcquisitionError(
            "bundled pack source URI must be bounded text"
        )
    parsed = urlsplit(value)
    if (
        parsed.scheme != "ar-bundled"
        or parsed.netloc != "product"
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/")
        or "%" in parsed.path
        or "\\" in parsed.path
    ):
        raise ComponentPackAcquisitionError(
            "bundled pack source must use ar-bundled://product/<relative-path>"
        )
    relative = parsed.path[1:]
    pure = PurePosixPath(relative)
    if (
        not relative
        or pure.is_absolute()
        or not pure.parts
        or any(part in {"", ".", ".."} or ":" in part for part in pure.parts)
        or pure.as_posix() != relative
    ):
        raise ComponentPackAcquisitionError("bundled pack source path is unsafe")
    canonical = f"ar-bundled://product/{relative}"
    if canonical != value:
        raise ComponentPackAcquisitionError("bundled pack source is not canonical")
    return QualifiedBundledPackSource(
        uri=value,
        origin="ar-bundled://product",
        relative_path=relative,
        uri_sha256=hashlib.sha256(value.encode("utf-8")).hexdigest(),
    )


@dataclass(frozen=True)
class ComponentPackDownloadObservation:
    source_origin: str
    redirect_count: int
    bytes_written: int

    def __post_init__(self) -> None:
        parsed = urlsplit(self.source_origin)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("source_origin must be a path-free HTTPS origin")
        if (
            isinstance(self.redirect_count, bool)
            or not isinstance(self.redirect_count, int)
            or not 0 <= self.redirect_count <= MAX_COMPONENT_PACK_REDIRECTS
        ):
            raise ValueError("redirect_count is outside its bound")
        if (
            isinstance(self.bytes_written, bool)
            or not isinstance(self.bytes_written, int)
            or not 1 <= self.bytes_written <= MAX_COMPONENT_PACK_BLOB_BYTES
        ):
            raise ValueError("bytes_written is outside its bound")


class ComponentPackBoundedSink:
    """Exact byte and SHA-256 authority independent of the transport."""

    def __init__(
        self,
        stream: BinaryIO,
        expected_bytes: int,
        *,
        cancellation_requested: Callable[[], bool] | None = None,
        deadline_monotonic: float | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        progress: Callable[[int], None] | None = None,
    ) -> None:
        if (
            isinstance(expected_bytes, bool)
            or not isinstance(expected_bytes, int)
            or not 1 <= expected_bytes <= MAX_COMPONENT_PACK_BLOB_BYTES
        ):
            raise ValueError("expected_bytes is outside its bound")
        if cancellation_requested is not None and not callable(cancellation_requested):
            raise TypeError("cancellation_requested must be callable or null")
        if deadline_monotonic is not None and not isinstance(
            deadline_monotonic, (int, float)
        ):
            raise TypeError("deadline_monotonic must be numeric or null")
        if not callable(monotonic):
            raise TypeError("monotonic must be callable")
        if progress is not None and not callable(progress):
            raise TypeError("progress must be callable or null")
        self.stream = stream
        self.expected_bytes = expected_bytes
        self.cancellation_requested = cancellation_requested
        self.deadline_monotonic = (
            None if deadline_monotonic is None else float(deadline_monotonic)
        )
        self.monotonic = monotonic
        self.progress = progress
        self.bytes_written = 0
        self.digest = hashlib.sha256()

    def check_cancelled(self) -> None:
        _check_acquisition_control(
            cancellation_requested=self.cancellation_requested,
            deadline_monotonic=self.deadline_monotonic,
            monotonic=self.monotonic,
        )

    def write(self, value: bytes) -> int:
        self.check_cancelled()
        if not isinstance(value, bytes) or not value:
            raise ComponentPackAcquisitionError(
                "pack transport produced an invalid byte chunk"
            )
        next_size = self.bytes_written + len(value)
        if next_size > self.expected_bytes:
            raise ComponentPackAcquisitionError(
                "pack download exceeded the exact locked byte count"
            )
        written = self.stream.write(value)
        if written != len(value):
            raise ComponentPackAcquisitionError("pack cache write was incomplete")
        self.bytes_written = next_size
        self.digest.update(value)
        if self.progress is not None:
            self.progress(next_size)
        return written

    @property
    def sha256(self) -> str:
        return self.digest.hexdigest()


class ComponentPackDownloader(Protocol):
    def download(
        self,
        url: str,
        sink: ComponentPackBoundedSink,
        *,
        expected_bytes: int,
        timeout_seconds: float,
    ) -> ComponentPackDownloadObservation: ...


class ComponentPackDownloaderFactory(Protocol):
    def __call__(self, allowed_hosts: Sequence[str]) -> ComponentPackDownloader: ...


class ComponentPackResourceRequestFactory:
    """Create attributed H2 requests from the configured download profile."""

    def __init__(
        self,
        *,
        owner_instance_id: str,
        requested: ResourceVector,
        lease_duration_ns: int,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        if not isinstance(requested, ResourceVector):
            raise TypeError("requested must be a ResourceVector")
        if requested.network_receive_bytes_per_second < 1:
            raise ValueError("component-pack download profile needs network receive")
        if (
            isinstance(lease_duration_ns, bool)
            or not isinstance(lease_duration_ns, int)
            or lease_duration_ns < 1
        ):
            raise ValueError("lease_duration_ns must be positive")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        self.owner_instance_id = owner_instance_id
        self.requested = requested
        self.lease_duration_ns = lease_duration_ns
        self.clock_ns = clock_ns
        self._sequence = 0
        self._lock = threading.Lock()

    def __call__(
        self,
        reviewed_bundle_sha256: str,
        operation_id: str,
        unique_bytes: int,
        timeout_seconds: float,
    ) -> GlobalResourceRequest:
        if not isinstance(reviewed_bundle_sha256, str) or _SHA256.fullmatch(reviewed_bundle_sha256) is None:
            raise ValueError("reviewed_bundle_sha256 is invalid")
        if not isinstance(operation_id, str) or _OPERATION_ID.fullmatch(operation_id) is None:
            raise ValueError("operation_id is invalid")
        if (
            isinstance(unique_bytes, bool)
            or not isinstance(unique_bytes, int)
            or not 1 <= unique_bytes <= MAX_COMPONENT_PACK_ACQUISITION_BYTES
        ):
            raise ValueError("unique_bytes is outside its bound")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 1
            <= float(timeout_seconds)
            <= MAX_COMPONENT_PACK_ACQUISITION_TIMEOUT_SECONDS
        ):
            raise ValueError("timeout_seconds is outside 1..1800")
        if (
            self.lease_duration_ns
            < int(float(timeout_seconds) * 1_000_000_000) + 5_000_000_000
        ):
            raise ComponentPackAcquisitionError(
                "component-pack timeout does not leave five seconds for H2 cleanup; "
                f"set timeout_seconds to at most {max(0, self.lease_duration_ns / 1_000_000_000 - 5):g} for this resource lease"
            )
        submitted_at_ns = max(int(self.clock_ns()), 1)
        with self._lock:
            self._sequence += 1
            sequence = self._sequence
        identity = hashlib.sha256(
            (
                f"{reviewed_bundle_sha256}:{operation_id}:"
                f"{unique_bytes}:{submitted_at_ns}:{sequence}"
            ).encode("ascii")
        ).hexdigest()[:32]
        return GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            f"component-pack-download/{identity}",
            operation_id,
            f"component-pack-download/{reviewed_bundle_sha256[:24]}/{identity[:16]}",
            "system",
            self.owner_instance_id,
            AdmissionClass("batch"),
            self.requested,
            submitted_at_ns,
            self.lease_duration_ns,
            500,
            True,
        )


_PACK_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class _ComponentPackHttpsConnection(http.client.HTTPSConnection):
    """HTTPS connection whose public socket timeout can be tightened per read."""

    def set_io_timeout(self, timeout_seconds: float) -> None:
        value = float(timeout_seconds)
        if value <= 0.0:
            raise ValueError("HTTPS I/O timeout must be positive")
        self.timeout = value
        if self.sock is not None:
            self.sock.settimeout(value)


class _PackHttpsResponse(Protocol):
    status: int

    def getheader(self, name: str, default: str | None = None) -> str | None: ...

    def read1(self, size: int = -1) -> bytes: ...


class _PackHttpsConnection(Protocol):
    def set_io_timeout(self, timeout_seconds: float) -> None: ...

    def request(
        self,
        method: str,
        url: str,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None: ...

    def getresponse(self) -> _PackHttpsResponse: ...

    def close(self) -> None: ...


class _PackHttpsConnectionFactory(Protocol):
    def __call__(
        self,
        host: str,
        *,
        timeout_seconds: float,
        ssl_context: ssl.SSLContext,
    ) -> _PackHttpsConnection: ...


class HttpsComponentPackDownloader:
    """TLS-only transport with bounded public-socket read cadence."""

    def __init__(
        self,
        *,
        allowed_redirect_hosts: Iterable[str],
        io_timeout_seconds: float = COMPONENT_PACK_IO_TIMEOUT_SECONDS,
        hugging_face_token: str | None = None,
        ssl_context: ssl.SSLContext | None = None,
        connection_factory: _PackHttpsConnectionFactory | None = None,
    ) -> None:
        hosts = tuple(sorted({str(host).lower() for host in allowed_redirect_hosts}))
        if not hosts or any(not host for host in hosts):
            raise ValueError("allowed_redirect_hosts cannot be empty")
        if (
            isinstance(io_timeout_seconds, bool)
            or not isinstance(io_timeout_seconds, (int, float))
            or not 0 < float(io_timeout_seconds) <= 30.0
        ):
            raise ValueError("io_timeout_seconds must be inside 0..30 seconds")
        if ssl_context is not None and not isinstance(ssl_context, ssl.SSLContext):
            raise TypeError("ssl_context must be an SSLContext or null")
        if connection_factory is not None and not callable(connection_factory):
            raise TypeError("connection_factory must be callable or null")
        self.allowed_redirect_hosts = hosts
        self.io_timeout_seconds = float(io_timeout_seconds)
        hugging_face_headers("https://huggingface.co", hugging_face_token)
        self.hugging_face_token = hugging_face_token
        self.ssl_context = ssl_context or ssl.create_default_context()
        self.connection_factory = connection_factory or self._connection

    @staticmethod
    def _connection(
        host: str,
        *,
        timeout_seconds: float,
        ssl_context: ssl.SSLContext,
    ) -> _PackHttpsConnection:
        return _ComponentPackHttpsConnection(
            host,
            port=443,
            timeout=timeout_seconds,
            context=ssl_context,
        )

    def _next_io_timeout(
        self,
        sink: ComponentPackBoundedSink,
        *,
        transport_deadline: float,
    ) -> float:
        sink.check_cancelled()
        deadline = (
            transport_deadline
            if sink.deadline_monotonic is None
            else min(transport_deadline, sink.deadline_monotonic)
        )
        now = float(sink.monotonic())
        remaining = deadline - now
        if remaining <= 0.0:
            sink.check_cancelled()
            if sink.deadline_monotonic is not None and now >= sink.deadline_monotonic:
                raise ComponentPackAcquisitionTimedOut(
                    "component-pack acquisition exceeded its total timeout"
                )
            raise ComponentPackTransportError("network")
        return min(self.io_timeout_seconds, remaining)

    def _qualified_redirect(self, current_url: str, location: str) -> str:
        if not isinstance(location, str) or not location:
            raise ComponentPackTransportError("invalid_redirect")
        try:
            redirected = _pack_https_source(urljoin(current_url, location), allow_query=True)
        except (ComponentPackAcquisitionError, ValueError):
            raise ComponentPackTransportError("invalid_redirect") from None
        if redirected.host not in self.allowed_redirect_hosts:
            raise ComponentPackTransportError("untrusted_redirect")
        return redirected.uri

    def download(
        self,
        url: str,
        sink: ComponentPackBoundedSink,
        *,
        expected_bytes: int,
        timeout_seconds: float,
    ) -> ComponentPackDownloadObservation:
        sink.check_cancelled()
        source = qualified_pack_source(url)
        if source.host not in self.allowed_redirect_hosts:
            raise ComponentPackAcquisitionError(
                "pack URL is outside the reviewed HTTPS host set"
            )
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0
            < float(timeout_seconds)
            <= MAX_COMPONENT_PACK_ACQUISITION_TIMEOUT_SECONDS
        ):
            raise ValueError("pack timeout must be positive and at most 1800 seconds")
        transport_deadline = float(sink.monotonic()) + float(timeout_seconds)
        current_url = source.uri
        redirect_count = 0
        origin = source.origin
        while True:
            current_source = _pack_https_source(current_url, allow_query=True)
            io_timeout = self._next_io_timeout(
                sink, transport_deadline=transport_deadline
            )
            connection = self.connection_factory(
                current_source.host,
                timeout_seconds=io_timeout,
                ssl_context=self.ssl_context,
            )
            try:
                parsed = urlsplit(current_url)
                resource = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
                connection.set_io_timeout(io_timeout)
                connection.request(
                    "GET",
                    resource,
                    headers={
                        "Accept": "application/octet-stream",
                        "Accept-Encoding": "identity",
                        "Connection": "close",
                        "User-Agent": "Agent-Rocko-qualified-pack/1",
                        **hugging_face_headers(current_url, self.hugging_face_token),
                    },
                )
                connection.set_io_timeout(
                    self._next_io_timeout(sink, transport_deadline=transport_deadline)
                )
                response = connection.getresponse()
                if response.status in _PACK_REDIRECT_STATUSES:
                    redirect_count += 1
                    if redirect_count > MAX_COMPONENT_PACK_REDIRECTS:
                        raise ComponentPackTransportError("redirect_limit")
                    current_url = self._qualified_redirect(
                        current_url,
                        response.getheader("Location") or "",
                    )
                    continue
                if response.status in {401, 403}:
                    raise ComponentPackTransportError("access_denied")
                if response.status != 200:
                    raise ComponentPackTransportError("http_status")
                content_encoding = response.getheader("Content-Encoding")
                if content_encoding not in {None, "", "identity"}:
                    raise ComponentPackTransportError("content_encoding")
                content_length = response.getheader("Content-Length")
                if content_length is not None:
                    try:
                        observed_length = int(content_length)
                    except ValueError as error:
                        raise ComponentPackTransportError("content_length") from error
                    if observed_length != expected_bytes:
                        raise ComponentPackTransportError("content_length")
                while True:
                    connection.set_io_timeout(
                        self._next_io_timeout(
                            sink, transport_deadline=transport_deadline
                        )
                    )
                    # HTTPResponse.read1() performs at most one buffered raw read.
                    # It therefore returns trickled data promptly instead of waiting
                    # to fill a large requested chunk like read(size) may do.
                    chunk = response.read1(COMPONENT_PACK_DOWNLOAD_CHUNK_BYTES)
                    sink.check_cancelled()
                    if not chunk:
                        break
                    sink.write(chunk)
                sink.check_cancelled()
                origin = current_source.origin
                break
            except ComponentPackAcquisitionError:
                raise
            except (
                OSError,
                TimeoutError,
                ssl.SSLError,
                http.client.HTTPException,
            ) as error:
                try:
                    self._next_io_timeout(sink, transport_deadline=transport_deadline)
                except ComponentPackAcquisitionError as control_error:
                    raise control_error from error
                raise ComponentPackTransportError("network") from error
            finally:
                connection.close()
        return ComponentPackDownloadObservation(
            origin,
            redirect_count,
            sink.bytes_written,
        )


def default_component_pack_downloader_factory(
    allowed_hosts: Sequence[str],
) -> ComponentPackDownloader:
    return HttpsComponentPackDownloader(allowed_redirect_hosts=allowed_hosts)


@dataclass(frozen=True)
class _BlobSpec:
    sha256: str
    size_bytes: int
    source: QualifiedPackSource


@dataclass(frozen=True)
class _LogicalFile:
    entry_id: str
    lock_sha256: str
    relative_path: str
    role: str
    blob: _BlobSpec


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as error:
        raise ComponentPackAcquisitionError(
            "component pack lock is not canonical JSON"
        ) from error


def _lock_sha256(lock: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical(dict(lock))).hexdigest()


def _manifest(
    locks: Sequence[Mapping[str, Any]],
) -> tuple[tuple[_LogicalFile, ...], dict[str, _BlobSpec], tuple[str, ...]]:
    if (
        not isinstance(locks, Sequence)
        or isinstance(locks, (str, bytes, bytearray))
        or not locks
        or len(locks) > 512
    ):
        raise ComponentPackAcquisitionError(
            "pack acquisition locks must be a bounded nonempty array"
        )
    logical: list[_LogicalFile] = []
    blobs: dict[str, _BlobSpec] = {}
    hosts: set[str] = set()
    entry_ids: set[str] = set()
    for raw_lock in sorted(locks, key=lambda item: str(item.get("entry_id", ""))):
        if not isinstance(raw_lock, Mapping):
            raise ComponentPackAcquisitionError("pack lock must be an object")
        lock = dict(raw_lock)
        entry_id = lock.get("entry_id")
        if not isinstance(entry_id, str) or _ENTRY_ID.fullmatch(entry_id) is None:
            raise ComponentPackAcquisitionError("pack entry_id is invalid")
        if entry_id in entry_ids:
            raise ComponentPackAcquisitionError("pack acquisition repeats entry_id")
        entry_ids.add(entry_id)
        lock_sha256 = _lock_sha256(lock)
        files = lock.get("files")
        if (
            not isinstance(files, list)
            or not files
            or len(files) > MAX_COMPONENT_PACK_ACQUISITION_FILES
        ):
            raise ComponentPackAcquisitionError("pack file inventory is invalid")
        for file_entry in files:
            if not isinstance(file_entry, Mapping):
                raise ComponentPackAcquisitionError("pack file must be an object")
            digest = file_entry.get("sha256")
            size = file_entry.get("size_bytes")
            relative = file_entry.get("relative_path")
            role = file_entry.get("role")
            if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
                raise ComponentPackAcquisitionError("pack file SHA-256 is invalid")
            if (
                isinstance(size, bool)
                or not isinstance(size, int)
                or not 1 <= size <= MAX_COMPONENT_PACK_BLOB_BYTES
            ):
                raise ComponentPackAcquisitionError("pack file byte count is invalid")
            if not isinstance(relative, str) or not relative:
                raise ComponentPackAcquisitionError("pack relative path is invalid")
            if not isinstance(role, str) or not role:
                raise ComponentPackAcquisitionError("pack file role is invalid")
            source_uri = file_entry.get("source_uri")
            try:
                source = qualified_pack_source(source_uri)
            except ComponentPackAcquisitionError:
                # Bundled files are verified directly by the component-pack
                # manager and do not enter the network acquisition cache.
                qualified_bundled_pack_source(source_uri)
                continue
            hosts.add(source.host)
            blob = _BlobSpec(digest, size, source)
            existing = blobs.get(digest)
            if existing is not None:
                if existing.size_bytes != size:
                    raise ComponentPackAcquisitionError(
                        "one pack digest declares inconsistent byte counts"
                    )
                # A digest is source-independent. Select one reviewed URI
                # deterministically while retaining every source host in the
                # redirect allowlist.
                if source.uri < existing.source.uri:
                    blobs[digest] = blob
                else:
                    blob = existing
            else:
                blobs[digest] = blob
            logical.append(_LogicalFile(entry_id, lock_sha256, relative, role, blob))
    if len(logical) > MAX_COMPONENT_PACK_ACQUISITION_FILES:
        raise ComponentPackAcquisitionError(
            "reviewed pack bundle exceeds its logical file bound"
        )
    if not logical:
        raise ComponentPackAcquisitionError(
            "reviewed pack bundle has no HTTPS blobs to acquire"
        )
    total = sum(item.size_bytes for item in blobs.values())
    if total > MAX_COMPONENT_PACK_ACQUISITION_BYTES:
        raise ComponentPackAcquisitionError(
            "reviewed pack bundle exceeds its unique-byte bound"
        )
    # Every logical occurrence of a deduplicated digest must carry the same
    # deterministically selected source identity.
    normalized_logical = tuple(
        _LogicalFile(
            item.entry_id,
            item.lock_sha256,
            item.relative_path,
            item.role,
            blobs[item.blob.sha256],
        )
        for item in logical
    )
    # HF's immutable resolve URLs delegate bytes to this signed CDN. Keep this
    # exact transport host conditional on a reviewed HF source; do not accept
    # arbitrary redirects or put expiring query credentials into package locks.
    # Official release assets use signed, short-lived CDN URLs; only permit
    # this exact host when a reviewed input explicitly comes from GitHub.
    if "github.com" in hosts:
        hosts.add("release-assets.githubusercontent.com")
    if "huggingface.co" in hosts:
        hosts.add("us.aws.cdn.hf.co")
    return normalized_logical, blobs, tuple(sorted(hosts))


@dataclass(frozen=True)
class ComponentPackAcquisitionReceipt:
    schema_version: int
    acquisition_id: str
    reviewed_bundle_sha256: str
    pack_count: int
    file_count: int
    unique_blob_count: int
    unique_bytes: int
    downloaded_blob_count: int
    cache_hit_blob_count: int
    request_sha256: str | None
    lease_id: str | None
    fencing_token: int | None
    started_at_ns: int
    completed_at_ns: int
    packs: tuple[Mapping[str, Any], ...]

    def __post_init__(self) -> None:
        if self.schema_version != COMPONENT_PACK_ACQUISITION_SCHEMA_VERSION:
            raise ValueError("pack acquisition schema is unsupported")
        if _ACQUISITION_ID.fullmatch(self.acquisition_id) is None:
            raise ValueError("pack acquisition_id is invalid")
        if _SHA256.fullmatch(self.reviewed_bundle_sha256) is None:
            raise ValueError("reviewed_bundle_sha256 is invalid")
        for field in (
            "pack_count",
            "file_count",
            "unique_blob_count",
            "unique_bytes",
            "downloaded_blob_count",
            "cache_hit_blob_count",
        ):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{field} is invalid")
        if self.pack_count < 1 or self.file_count < 1 or self.unique_blob_count < 1:
            raise ValueError("pack acquisition receipt cannot be empty")
        if (
            self.downloaded_blob_count + self.cache_hit_blob_count
            != self.unique_blob_count
        ):
            raise ValueError("pack acquisition blob counts are inconsistent")
        if self.downloaded_blob_count:
            if (
                self.request_sha256 is None
                or _SHA256.fullmatch(self.request_sha256) is None
                or not self.lease_id
                or isinstance(self.fencing_token, bool)
                or not isinstance(self.fencing_token, int)
                or self.fencing_token < 1
            ):
                raise ValueError("download receipt must bind its H2 lease")
        elif any(
            value is not None
            for value in (self.request_sha256, self.lease_id, self.fencing_token)
        ):
            raise ValueError("cache-only receipt cannot claim an H2 lease")
        if (
            isinstance(self.started_at_ns, bool)
            or not isinstance(self.started_at_ns, int)
            or self.started_at_ns < 1
            or isinstance(self.completed_at_ns, bool)
            or not isinstance(self.completed_at_ns, int)
            or self.completed_at_ns < self.started_at_ns
        ):
            raise ValueError("pack acquisition clocks are invalid")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "acquisition_id": self.acquisition_id,
            "reviewed_bundle_sha256": self.reviewed_bundle_sha256,
            "pack_count": self.pack_count,
            "file_count": self.file_count,
            "unique_blob_count": self.unique_blob_count,
            "unique_bytes": self.unique_bytes,
            "downloaded_blob_count": self.downloaded_blob_count,
            "cache_hit_blob_count": self.cache_hit_blob_count,
            "request_sha256": self.request_sha256,
            "lease_id": self.lease_id,
            "fencing_token": self.fencing_token,
            "started_at_ns": self.started_at_ns,
            "completed_at_ns": self.completed_at_ns,
            "packs": [
                {
                    **dict(pack),
                    "files": [dict(item) for item in pack["files"]],
                }
                for pack in self.packs
            ],
            "activation_performed": False,
            "live_python_mutation": False,
            "gpu_execution_performed": False,
        }


class QualifiedComponentPackAcquirer:
    """Acquire all missing blobs for one exact reviewed pack bundle."""

    def __init__(
        self,
        *,
        cache_root: str | Path,
        broker: GlobalResourceBroker,
        operation_log: OperationDebugLog,
        downloader_factory: ComponentPackDownloaderFactory = (
            default_component_pack_downloader_factory
        ),
        clock_ns: Callable[[], int] = time.time_ns,
        monotonic: Callable[[], float] = time.monotonic,
        orphan_clock: Callable[[], float] = time.time,
    ) -> None:
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        if not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog")
        if not callable(downloader_factory):
            raise TypeError("downloader_factory must be callable")
        if (
            not callable(clock_ns)
            or not callable(monotonic)
            or not callable(orphan_clock)
        ):
            raise TypeError("acquisition clocks must be callable")
        self.cache_root = Path(os.path.abspath(os.fspath(cache_root)))
        self.broker = broker
        self.operation_log = operation_log
        self.downloader_factory = downloader_factory
        self.clock_ns = clock_ns
        self.monotonic = monotonic
        self.orphan_clock = orphan_clock
        self._lock = threading.RLock()
        self._progress_lock = threading.Lock()
        self._active_progress: dict[str, Any] | None = None
        self._terminal_progress = OrderedDict()

    @contextmanager
    def _progress_lifecycle(
        self, reviewed_bundle_sha256: str, operation_id: str, blob_count: int
    ) -> Iterable[None]:
        with self._progress_lock:
            self._active_progress = {
                "review_sha256": reviewed_bundle_sha256,
                "operation_id": operation_id,
                "state": "checking_cache",
                "unique_blob_count": blob_count,
                "download_blob_count": 0,
                "completed_blob_count": 0,
                "download_bytes": 0,
                "verified_bytes": 0,
                "current_blob_index": 0,
                "current_blob_bytes": 0,
                "current_blob_size": 0,
            }
        error = None
        try:
            yield
        except BaseException as caught:
            error = caught
            raise
        finally:
            with self._progress_lock:
                key = (reviewed_bundle_sha256, operation_id)
                self._terminal_progress[key] = {
                    "review_sha256": reviewed_bundle_sha256, "operation_id": operation_id,
                    "state": "completed" if error is None else "cancelled" if isinstance(error, ComponentPackAcquisitionCancelled) else "failed",
                    "cleanup_complete": error is None or (isinstance(error, ComponentPackAcquisitionError)
                                                           and not getattr(error, "cleanup_incomplete", False)),
                }
                self._terminal_progress.move_to_end(key)
                while len(self._terminal_progress) > 128:
                    self._terminal_progress.popitem(last=False)
                self._active_progress = None

    def _progress_update(self, **fields: int | str) -> None:
        with self._progress_lock:
            if self._active_progress is not None:
                self._active_progress.update(fields)

    def progress_snapshot(
        self, reviewed_bundle_sha256: str, operation_id: str
    ) -> dict[str, Any]:
        if _SHA256.fullmatch(reviewed_bundle_sha256 or "") is None:
            raise ValueError("reviewed_bundle_sha256 is invalid")
        if _OPERATION_ID.fullmatch(operation_id or "") is None:
            raise ValueError("operation_id is invalid")
        with self._progress_lock:
            active = self._active_progress
            if (active is None or active["review_sha256"] != reviewed_bundle_sha256
                    or active["operation_id"] != operation_id):
                # Process-local terminal facts support lost-response reconciliation.
                # A restart/eviction remains inactive/unknown, never a cleanup claim.
                return dict(self._terminal_progress.get((reviewed_bundle_sha256, operation_id), {"state": "inactive"}))
            return dict(active)

    @contextmanager
    def _acquisition_lock(self, cancellation_requested, deadline_monotonic):
        if not self._lock.acquire(blocking=False):
            raise ComponentPackAcquisitionBusy("Another package acquisition is active; retry after it finishes")
        try:
            _check_acquisition_control(cancellation_requested=cancellation_requested,
                deadline_monotonic=deadline_monotonic, monotonic=self.monotonic)
            yield
        finally:
            self._lock.release()

    @contextmanager
    def _acquisition_cache_lock(self, cancellation_requested, deadline_monotonic):
        entered = False
        try:
            with component_execution_lock(self.cache_root, blocking=False):
                entered = True
                _check_acquisition_control(cancellation_requested=cancellation_requested,
                    deadline_monotonic=deadline_monotonic, monotonic=self.monotonic)
                yield
        except ComponentExecutionLockBusy as error:
            if not entered:
                raise ComponentPackAcquisitionBusy("Package cache is busy; retry after the current operation") from error
            raise

    def _blob_path(self, digest: str) -> Path:
        return self.cache_root / "sha256" / digest[:2] / digest

    def import_local_blob(
        self, source: Path, file_entry: Mapping[str, Any],
        *, cancellation_requested: Callable[[], bool],
    ) -> None:
        """Publish verified owned-upload bytes for the ordinary acquisition path."""
        spec = _BlobSpec(
            file_entry["sha256"], file_entry["size_bytes"],
            qualified_pack_source(file_entry["source_uri"]),
        )
        if _SHA256.fullmatch(spec.sha256 or "") is None:
            raise ComponentPackAcquisitionError("invalid local blob identity")
        with self._lock, component_execution_lock(self.cache_root):
            target = self._blob_path(spec.sha256)
            self._verify_blob(source, spec, cancellation_requested=cancellation_requested)
            for directory in (self.cache_root, self.cache_root / "sha256", target.parent):
                if directory.is_symlink() or (hasattr(directory, "is_junction") and directory.is_junction()):
                    raise ComponentPackAcquisitionError("pack cache directory is a link")
                directory.mkdir(exist_ok=True, mode=0o700)
            if target.exists() or target.is_symlink():
                self._verify_blob(target, spec, cancellation_requested=cancellation_requested)
                return
            descriptor, name = tempfile.mkstemp(prefix=".import-", dir=target.parent)
            temporary = Path(name)
            try:
                with os.fdopen(descriptor, "wb") as output, source.open("rb") as incoming:
                    while chunk := incoming.read(COMPONENT_PACK_DOWNLOAD_CHUNK_BYTES):
                        _check_acquisition_control(
                            cancellation_requested=cancellation_requested,
                            deadline_monotonic=None, monotonic=self.monotonic,
                        )
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                self._verify_blob(temporary, spec, cancellation_requested=cancellation_requested)
                os.replace(temporary, target)
                _fsync_directory(target.parent)
            finally:
                temporary.unlink(missing_ok=True)

    def _download_root(self, *, create: bool) -> Path | None:
        downloads = self.cache_root / ".downloads"
        is_junction = bool(hasattr(downloads, "is_junction") and downloads.is_junction())
        if downloads.exists() or downloads.is_symlink() or is_junction:
            if (
                downloads.is_symlink()
                or is_junction
                or not downloads.is_dir()
            ):
                raise ComponentPackAcquisitionError(
                    "pack download staging root must be a real directory"
                )
        elif create:
            downloads.mkdir(parents=True, exist_ok=False, mode=0o700)
        else:
            return None
        if downloads.parent != self.cache_root:
            raise ComponentPackAcquisitionError(
                "pack download staging root escaped the cache"
            )
        return downloads

    def _sweep_stale_partials(self) -> int:
        """Remove only old AR-pack partials while the execution lock is held."""

        downloads = self._download_root(create=False)
        if downloads is None:
            return 0
        entries: list[os.DirEntry[str]] = []
        with os.scandir(downloads) as inventory:
            for entry in inventory:
                entries.append(entry)
                if len(entries) > MAX_COMPONENT_PACK_DOWNLOAD_INVENTORY:
                    raise ComponentPackAcquisitionError(
                        "pack download staging inventory exceeds its safety bound"
                    )
        now = float(self.orphan_clock())
        if not math.isfinite(now):
            raise ComponentPackAcquisitionError("pack partial cleanup clock is invalid")
        removed = 0
        for entry in entries:
            if _OWNED_PART_NAME.fullmatch(entry.name) is None:
                continue
            candidate = downloads / entry.name
            if candidate.parent != downloads:
                continue
            try:
                current = candidate.lstat()
            except FileNotFoundError:
                continue
            if (
                not stat.S_ISREG(current.st_mode)
                or now - float(current.st_mtime) < COMPONENT_PACK_ORPHAN_STALE_SECONDS
            ):
                continue
            candidate.unlink()
            removed += 1
        return removed

    @contextmanager
    def _download_staging_lifecycle(self) -> Iterable[None]:
        """Sweep crash leftovers before and after one serialized acquisition."""

        self._sweep_stale_partials()
        primary_error: BaseException | None = None
        try:
            yield
        except BaseException as error:
            primary_error = error
            raise
        finally:
            try:
                self._sweep_stale_partials()
            except BaseException as cleanup_error:
                if primary_error is not None:
                    primary_error.cleanup_incomplete = True
                    if hasattr(primary_error, "add_note"):
                        primary_error.add_note(
                            "stale pack partial cleanup also failed: "
                            f"{type(cleanup_error).__name__}"
                        )
                else:
                    raise

    @staticmethod
    def _verify_blob(
        path: Path,
        spec: _BlobSpec,
        *,
        cancellation_requested: Callable[[], bool] | None = None,
        deadline_monotonic: float | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        _check_acquisition_control(
            cancellation_requested=cancellation_requested,
            deadline_monotonic=deadline_monotonic,
            monotonic=monotonic,
        )
        if path.is_symlink() or not path.is_file():
            raise ComponentPackAcquisitionError(
                "cached pack blob is not a regular file"
            )
        if path.stat().st_size != spec.size_bytes:
            raise ComponentPackAcquisitionError(
                "cached pack blob byte count differs from lock"
            )
        digest = hashlib.sha256()
        # Reuse the shared verification cache budget. Large verified download
        # reads must not pin tens of GB of guest page cache against Windows.
        # This is a best-effort memory hint, never an integrity decision.
        from .verification_read_cache import retire_verified_file_cache, release_consumed_read_cache
        retire_cache = retire_verified_file_cache(spec.size_bytes)
        consumed = 0
        with path.open("rb") as stream:
            while True:
                _check_acquisition_control(
                    cancellation_requested=cancellation_requested,
                    deadline_monotonic=deadline_monotonic,
                    monotonic=monotonic,
                )
                chunk = stream.read(COMPONENT_PACK_DOWNLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                digest.update(chunk)
                if retire_cache:
                    release_consumed_read_cache(stream.fileno(), consumed, len(chunk))
                consumed += len(chunk)
        _check_acquisition_control(
            cancellation_requested=cancellation_requested,
            deadline_monotonic=deadline_monotonic,
            monotonic=monotonic,
        )
        if digest.hexdigest() != spec.sha256:
            raise ComponentPackAcquisitionError(
                "cached pack blob SHA-256 differs from lock"
            )

    def _emit(
        self,
        event_type: str,
        message: str,
        *,
        reviewed_bundle_sha256: str,
        outcome: str,
        details: Mapping[str, Any],
        level: str = "INFO",
    ) -> None:
        # Callers provide only identities, sizes, origins, and H2 receipts.
        # Raw URIs, local paths, credentials, and content are never logged.
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="component-pack-acquisition",
            message=message,
            correlation={"reviewed_bundle_sha256": reviewed_bundle_sha256},
            details=dict(details),
            outcome=outcome,
            durable=True,
        )

    @staticmethod
    def _pack_rows(
        logical: Sequence[_LogicalFile],
        initial_cache_hits: set[str],
    ) -> tuple[Mapping[str, Any], ...]:
        grouped: dict[str, dict[str, Any]] = {}
        for item in logical:
            row = grouped.setdefault(
                item.entry_id,
                {
                    "entry_id": item.entry_id,
                    "lock_sha256": item.lock_sha256,
                    "files": [],
                },
            )
            row["files"].append(
                {
                    "relative_path": item.relative_path,
                    "role": item.role,
                    "sha256": item.blob.sha256,
                    "size_bytes": item.blob.size_bytes,
                    "source_origin": item.blob.source.origin,
                    "source_uri_sha256": item.blob.source.uri_sha256,
                    "cache_hit": item.blob.sha256 in initial_cache_hits,
                    "verified": True,
                }
            )
        return tuple(
            {
                **grouped[entry_id],
                "files": sorted(
                    grouped[entry_id]["files"],
                    key=lambda value: value["relative_path"],
                ),
            }
            for entry_id in sorted(grouped)
        )

    def acquire(
        self,
        locks: Sequence[Mapping[str, Any]],
        request: GlobalResourceRequest,
        *,
        reviewed_bundle_sha256: str,
        confirmed: bool,
        timeout_seconds: float = 300,
        cancellation_requested: Callable[[], bool] | None = None,
    ) -> ComponentPackAcquisitionReceipt:
        if not isinstance(confirmed, bool):
            raise TypeError("confirmed must be boolean")
        if not confirmed:
            raise ComponentPackAcquisitionNotConfirmed(
                "component-pack acquisition requires explicit confirmation"
            )
        if cancellation_requested is not None and not callable(cancellation_requested):
            raise TypeError("cancellation_requested must be callable or null")
        if cancellation_requested is not None and cancellation_requested():
            raise ComponentPackAcquisitionCancelled(
                "component-pack acquisition was cancelled before effects"
            )
        if (
            not isinstance(reviewed_bundle_sha256, str)
            or _SHA256.fullmatch(reviewed_bundle_sha256) is None
        ):
            raise ValueError("reviewed_bundle_sha256 is invalid")
        if not isinstance(request, GlobalResourceRequest):
            raise TypeError("request must be a GlobalResourceRequest")
        if (
            request.workload_kind != "system"
            or request.requested.network_receive_bytes_per_second < 1
        ):
            raise ComponentPackAcquisitionError(
                "pack acquisition requires an H2 system request with network capacity"
            )
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 1
            <= float(timeout_seconds)
            <= MAX_COMPONENT_PACK_ACQUISITION_TIMEOUT_SECONDS
        ):
            raise ValueError("timeout_seconds is outside 1..1800")
        cleanup_ns = 5 * 1_000_000_000
        if (
            request.lease_duration_ns
            < int(float(timeout_seconds) * 1_000_000_000) + cleanup_ns
        ):
            raise ComponentPackAcquisitionError(
                "pack acquisition timeout does not leave five seconds for H2 cleanup; "
                f"set timeout_seconds to at most {max(0, request.lease_duration_ns / 1_000_000_000 - 5):g} for this resource lease"
            )

        logical, blobs, allowed_hosts = _manifest(locks)
        started_at_ns = max(int(self.clock_ns()), 1)
        started_monotonic = float(self.monotonic())
        deadline_monotonic = started_monotonic + float(timeout_seconds)
        initial_cache_hits: set[str] = set()
        missing: list[_BlobSpec] = []

        # Lock order is deliberately local acquirer -> cache execution lock -> H2.
        # Manager review/state locks are not held across this call, broker methods
        # do not retain a mutex for a lease lifetime, and staging never acquires the
        # independent component-state/install lock.
        with (
            self._acquisition_lock(cancellation_requested, deadline_monotonic),
            self._progress_lifecycle(reviewed_bundle_sha256, request.operation_id, len(blobs)),
            self._acquisition_cache_lock(cancellation_requested, deadline_monotonic),
            self._download_staging_lifecycle(),
        ):
            self._emit(
                "components.pack.acquisition.started",
                "Started exact component-pack cache acquisition",
                reviewed_bundle_sha256=reviewed_bundle_sha256,
                outcome="started",
                details={
                    "pack_count": len({item.entry_id for item in logical}),
                    "file_count": len(logical),
                    "unique_blob_count": len(blobs),
                    "unique_bytes": sum(item.size_bytes for item in blobs.values()),
                    "cache_state": "inspection_pending",
                    "allowed_https_origins": sorted(
                        {item.source.origin for item in blobs.values()}
                    ),
                },
            )
            try:
                for digest in sorted(blobs):
                    _check_acquisition_control(
                        cancellation_requested=cancellation_requested,
                        deadline_monotonic=deadline_monotonic,
                        monotonic=self.monotonic,
                    )
                    spec = blobs[digest]
                    target = self._blob_path(digest)
                    if target.exists() or target.is_symlink():
                        self._verify_blob(
                            target,
                            spec,
                            cancellation_requested=cancellation_requested,
                            deadline_monotonic=deadline_monotonic,
                            monotonic=self.monotonic,
                        )
                        initial_cache_hits.add(digest)
                    else:
                        missing.append(spec)
            except BaseException as error:
                cancelled = isinstance(error, ComponentPackAcquisitionCancelled)
                try:
                    self._emit(
                        "components.pack.acquisition.failed",
                        (
                            "Component-pack cache inspection was cancelled"
                            if cancelled
                            else "Component-pack cache inspection failed"
                        ),
                        reviewed_bundle_sha256=reviewed_bundle_sha256,
                        outcome="cancelled" if cancelled else "failed",
                        level="ERROR",
                        details={
                            "stage": "cache_inspection",
                            "error_type": type(error).__name__,
                        },
                    )
                except Exception as log_error:
                    if hasattr(error, "add_note"):
                        error.add_note(
                            "pack cache failure logging also failed: "
                            f"{type(log_error).__name__}"
                        )
                raise
            self._progress_update(
                state="waiting_for_network" if missing else "verifying_cached_files",
                download_blob_count=len(missing),
                download_bytes=sum(spec.size_bytes for spec in missing),
            )
            for digest in sorted(initial_cache_hits):
                spec = blobs[digest]
                self._emit(
                    "components.pack.blob.cache_hit",
                    "Reused an exact qualified component-pack blob",
                    reviewed_bundle_sha256=reviewed_bundle_sha256,
                    outcome="reused",
                    details={
                        "blob_sha256": digest,
                        "size_bytes": spec.size_bytes,
                        "source_origin": spec.source.origin,
                    },
                )

            resource_receipt = None
            activity_bound = False
            activity_closed = False
            primary_error: BaseException | None = None
            request_sha256 = request.sha256()
            activity_id = (
                f"component-pack-download/{reviewed_bundle_sha256[:24]}/"
                f"{request_sha256[:24]}"
            )
            if missing:
                admission_now_ns = max(int(self.clock_ns()), started_at_ns)
                try:
                    admitted = self.broker.admit(request, now_ns=admission_now_ns)
                except BaseException as error:
                    try:
                        self._emit(
                            "components.pack.acquisition.failed",
                            "H2 component-pack admission failed",
                            reviewed_bundle_sha256=reviewed_bundle_sha256,
                            outcome="failed",
                            level="ERROR",
                            details={
                                "stage": "resource_admission",
                                "request_sha256": request_sha256,
                                "missing_blob_count": len(missing),
                                "error_type": type(error).__name__,
                            },
                        )
                    except Exception as log_error:
                        if hasattr(error, "add_note"):
                            error.add_note(
                                "H2 admission failure logging also failed: "
                                f"{type(log_error).__name__}"
                            )
                    if isinstance(error, ComponentPackAcquisitionError):
                        raise
                    if isinstance(error, Exception):
                        raise ComponentPackAcquisitionError(
                            "H2 component-pack admission failed"
                        ) from error
                    raise
                if not admitted.admitted or admitted.receipt is None:
                    self._emit(
                        "components.pack.acquisition.failed",
                        "H2 rejected component-pack acquisition",
                        reviewed_bundle_sha256=reviewed_bundle_sha256,
                        outcome="rejected",
                        level="ERROR",
                        details={
                            "stage": "resource_admission",
                            "request_sha256": request_sha256,
                            "missing_blob_count": len(missing),
                        },
                    )
                    raise ComponentPackAcquisitionError(
                        admitted.reason or "H2 rejected component-pack acquisition"
                    )
                resource_receipt = admitted.receipt
                try:
                    _check_acquisition_control(
                        cancellation_requested=cancellation_requested,
                        deadline_monotonic=deadline_monotonic,
                        monotonic=self.monotonic,
                    )
                    self.broker.bind_activity(
                        resource_receipt,
                        activity_kind="download_job",
                        activity_id=activity_id,
                        now_ns=max(int(self.clock_ns()), started_at_ns),
                    )
                    activity_bound = True
                    _check_acquisition_control(
                        cancellation_requested=cancellation_requested,
                        deadline_monotonic=deadline_monotonic,
                        monotonic=self.monotonic,
                    )
                    downloader = self.downloader_factory(allowed_hosts)
                    if not callable(getattr(downloader, "download", None)):
                        raise TypeError(
                            "component-pack downloader factory returned an invalid transport"
                        )
                    downloads = self._download_root(create=True)
                    if downloads is None:
                        raise ComponentPackAcquisitionError(
                            "pack download staging root was not created"
                        )
                    # storage1: refuse before any byte is fetched when the cache's disk lacks the room.
                    require_free(downloads, sum(spec.size_bytes for spec in missing),
                                 what="This component download", error=ComponentPackNotEnoughSpace)
                    verified_bytes = 0
                    for index, spec in enumerate(missing, start=1):
                        self._progress_update(
                            state="downloading", current_blob_index=index,
                            current_blob_bytes=0, current_blob_size=spec.size_bytes,
                        )
                        _check_acquisition_control(
                            cancellation_requested=cancellation_requested,
                            deadline_monotonic=deadline_monotonic,
                            monotonic=self.monotonic,
                        )
                        elapsed = max(float(self.monotonic()) - started_monotonic, 0.0)
                        remaining = float(timeout_seconds) - elapsed
                        if remaining <= 0.0:
                            raise ComponentPackAcquisitionTimedOut(
                                "component-pack acquisition exceeded its total timeout"
                            )
                        self._emit(
                            "components.pack.blob.download.started",
                            "Started one exact component-pack blob download",
                            reviewed_bundle_sha256=reviewed_bundle_sha256,
                            outcome="started",
                            details={
                                "blob_index": index,
                                "blob_count": len(missing),
                                "blob_sha256": spec.sha256,
                                "size_bytes": spec.size_bytes,
                                "source_origin": spec.source.origin,
                                "request_sha256": request_sha256,
                                "lease_id": resource_receipt.lease_id,
                            },
                        )
                        temporary: Path | None = None
                        try:
                            descriptor, temporary_name = tempfile.mkstemp(
                                prefix=f".arpack.{spec.sha256}.",
                                suffix=".part",
                                dir=downloads,
                            )
                            temporary = Path(temporary_name)
                            with os.fdopen(descriptor, "w+b") as stream:
                                sink = ComponentPackBoundedSink(
                                    stream,
                                    spec.size_bytes,
                                    cancellation_requested=cancellation_requested,
                                    deadline_monotonic=deadline_monotonic,
                                    monotonic=self.monotonic,
                                    progress=lambda count: self._progress_update(
                                        current_blob_bytes=count),
                                )
                                observation = downloader.download(
                                    spec.source.uri,
                                    sink,
                                    expected_bytes=spec.size_bytes,
                                    timeout_seconds=remaining,
                                )
                                if (
                                    not isinstance(
                                        observation,
                                        ComponentPackDownloadObservation,
                                    )
                                    or observation.bytes_written != sink.bytes_written
                                    or sink.bytes_written != spec.size_bytes
                                    or sink.sha256 != spec.sha256
                                    or observation.source_origin
                                    not in {f"https://{host}" for host in allowed_hosts}
                                ):
                                    raise ComponentPackAcquisitionError(
                                        "downloaded pack blob differs from its exact lock"
                                    )
                                sink.check_cancelled()
                                stream.flush()
                                os.fsync(stream.fileno())
                                sink.check_cancelled()
                            target = self._blob_path(spec.sha256)
                            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                            if target.parent.is_symlink() or not target.parent.is_dir():
                                raise ComponentPackAcquisitionError(
                                    "pack content-addressed directory is invalid"
                                )
                            sink.check_cancelled()
                            if target.exists() or target.is_symlink():
                                self._verify_blob(
                                    target,
                                    spec,
                                    cancellation_requested=cancellation_requested,
                                    deadline_monotonic=deadline_monotonic,
                                    monotonic=self.monotonic,
                                )
                                temporary.unlink()
                            else:
                                sink.check_cancelled()
                                os.replace(temporary, target)
                                _fsync_directory(target.parent)
                            temporary = None
                            self._verify_blob(
                                target,
                                spec,
                                cancellation_requested=cancellation_requested,
                                deadline_monotonic=deadline_monotonic,
                                monotonic=self.monotonic,
                            )
                            verified_bytes += spec.size_bytes
                            self._progress_update(
                                completed_blob_count=index,
                                verified_bytes=verified_bytes,
                                current_blob_bytes=0,
                                current_blob_size=0,
                                state="verifying" if index == len(missing) else "downloading",
                            )
                            self._emit(
                                "components.pack.blob.download.completed",
                                "Acquired and verified one component-pack blob",
                                reviewed_bundle_sha256=reviewed_bundle_sha256,
                                outcome="completed",
                                details={
                                    "blob_index": index,
                                    "blob_count": len(missing),
                                    "blob_sha256": spec.sha256,
                                    "size_bytes": spec.size_bytes,
                                    "source_origin": observation.source_origin,
                                    "redirect_count": observation.redirect_count,
                                    "request_sha256": request_sha256,
                                    "lease_id": resource_receipt.lease_id,
                                },
                            )
                        except BaseException as error:
                            cancelled = isinstance(
                                error, ComponentPackAcquisitionCancelled
                            )
                            partial_cleanup_error: BaseException | None = None
                            if temporary is not None:
                                try:
                                    temporary.unlink()
                                except FileNotFoundError:
                                    pass
                                except BaseException as cleanup_error:
                                    partial_cleanup_error = cleanup_error
                                    error.cleanup_incomplete = True
                                    if hasattr(error, "add_note"):
                                        error.add_note(
                                            "current pack partial cleanup also failed: "
                                            f"{type(cleanup_error).__name__}"
                                        )
                            try:
                                self._emit(
                                    "components.pack.blob.download.failed",
                                    (
                                        "Component-pack blob download was cancelled"
                                        if cancelled
                                        else "Component-pack blob download failed"
                                    ),
                                    reviewed_bundle_sha256=reviewed_bundle_sha256,
                                    outcome=("cancelled" if cancelled else "failed"),
                                    level="ERROR",
                                    details={
                                        "blob_index": index,
                                        "blob_count": len(missing),
                                        "blob_sha256": spec.sha256,
                                        "size_bytes": spec.size_bytes,
                                        "source_origin": spec.source.origin,
                                        "request_sha256": request_sha256,
                                        "lease_id": resource_receipt.lease_id,
                                        "error_type": type(error).__name__,
                                        "failure_reason": (
                                            error.reason
                                            if isinstance(
                                                error,
                                                (ComponentPackTransportError, ComponentPackAcquisitionTimedOut),
                                            )
                                            else None
                                        ),
                                        "partial_cleanup": (
                                            "failed"
                                            if partial_cleanup_error is not None
                                            else "completed"
                                        ),
                                    },
                                )
                            except Exception as log_error:
                                if hasattr(error, "add_note"):
                                    error.add_note(
                                        "pack failure logging also failed: "
                                        f"{type(log_error).__name__}"
                                    )
                            raise
                except BaseException as error:
                    primary_error = error
                finally:
                    cleanup_error: BaseException | None = None
                    cleanup_reason = (
                        "component_pack_download_completed"
                        if primary_error is None
                        else (
                            "component_pack_download_cancelled"
                            if isinstance(
                                primary_error,
                                ComponentPackAcquisitionCancelled,
                            )
                            else "component_pack_download_failed"
                        )
                    )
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
                                reason=cleanup_reason,
                            )
                            activity_closed = True
                            if view.status == "active":
                                self.broker.release(
                                    lease_id=resource_receipt.lease_id,
                                    fencing_token=resource_receipt.fencing_token,
                                    owner_instance_id=request.owner_instance_id,
                                    operation_id=request.operation_id,
                                    now_ns=max(int(self.clock_ns()), now_ns),
                                    reason=cleanup_reason,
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
                                reason=(
                                    cleanup_reason
                                    if isinstance(
                                        primary_error,
                                        ComponentPackAcquisitionCancelled,
                                    )
                                    else "component_pack_download_binding_failed"
                                ),
                            )
                        except BaseException as error:
                            cleanup_error = error
                    if cleanup_error is not None:
                        if primary_error is not None:
                            primary_error.cleanup_incomplete = True
                        if primary_error is not None and hasattr(
                            primary_error, "add_note"
                        ):
                            primary_error.add_note(
                                "H2 pack cleanup also failed: "
                                f"{type(cleanup_error).__name__}"
                            )
                        else:
                            primary_error = ComponentPackAcquisitionError(
                                "pack transfer ended but H2 cleanup is incomplete"
                            )
                            primary_error.cleanup_incomplete = True
                    if activity_bound and not activity_closed and primary_error is None:
                        primary_error = ComponentPackAcquisitionError(
                            "pack transfer activity was not confirmed stopped"
                        )
                        primary_error.cleanup_incomplete = True

            if primary_error is not None:
                cancelled = isinstance(primary_error, ComponentPackAcquisitionCancelled)
                try:
                    self._emit(
                        "components.pack.acquisition.failed",
                        (
                            "Exact component-pack cache acquisition was cancelled"
                            if cancelled
                            else "Exact component-pack cache acquisition failed"
                        ),
                        reviewed_bundle_sha256=reviewed_bundle_sha256,
                        outcome="cancelled" if cancelled else "failed",
                        level="ERROR",
                        details={
                            "error_type": type(primary_error).__name__,
                            "failure_reason": (
                                primary_error.reason
                                if isinstance(
                                    primary_error,
                                    (ComponentPackTransportError, ComponentPackAcquisitionTimedOut),
                                )
                                else None
                            ),
                            "request_sha256": request_sha256 if missing else None,
                            "lease_id": (
                                None
                                if resource_receipt is None
                                else resource_receipt.lease_id
                            ),
                            "downloaded_blob_count": sum(
                                1
                                for spec in missing
                                if self._blob_path(spec.sha256).is_file()
                            ),
                        },
                    )
                except Exception as log_error:
                    if hasattr(primary_error, "add_note"):
                        primary_error.add_note(
                            "pack bundle failure logging also failed: "
                            f"{type(log_error).__name__}"
                        )
                if isinstance(primary_error, ComponentPackAcquisitionError):
                    raise primary_error
                if isinstance(primary_error, Exception):
                    normalized = ComponentPackAcquisitionError(
                        "qualified component-pack acquisition failed"
                    )
                    normalized.cleanup_incomplete = getattr(primary_error, "cleanup_incomplete", False)
                    for note in getattr(primary_error, "__notes__", ()):
                        normalized.add_note(note)
                    raise normalized from primary_error
                raise primary_error

            try:
                _check_acquisition_control(
                    cancellation_requested=cancellation_requested,
                    deadline_monotonic=deadline_monotonic,
                    monotonic=self.monotonic,
                )
            except ComponentPackAcquisitionError as control_error:
                cancelled = isinstance(control_error, ComponentPackAcquisitionCancelled)
                self._emit(
                    "components.pack.acquisition.failed",
                    (
                        "Exact component-pack cache acquisition was cancelled"
                        if cancelled
                        else "Exact component-pack cache acquisition exceeded its timeout"
                    ),
                    reviewed_bundle_sha256=reviewed_bundle_sha256,
                    outcome="cancelled" if cancelled else "failed",
                    level="ERROR",
                    details={
                        "error_type": type(control_error).__name__,
                        "request_sha256": request_sha256 if missing else None,
                        "lease_id": (
                            None
                            if resource_receipt is None
                            else resource_receipt.lease_id
                        ),
                    },
                )
                raise
            completed_at_ns = max(int(self.clock_ns()), started_at_ns)
            identity_input = reviewed_bundle_sha256 + (
                "cache" if not missing else request_sha256
            )
            identity = hashlib.sha256(identity_input.encode("ascii")).hexdigest()[:48]
            receipt = ComponentPackAcquisitionReceipt(
                COMPONENT_PACK_ACQUISITION_SCHEMA_VERSION,
                f"pack-acquire-{identity}",
                reviewed_bundle_sha256,
                len({item.entry_id for item in logical}),
                len(logical),
                len(blobs),
                sum(item.size_bytes for item in blobs.values()),
                len(missing),
                len(initial_cache_hits),
                request_sha256 if missing else None,
                None if resource_receipt is None else resource_receipt.lease_id,
                None if resource_receipt is None else resource_receipt.fencing_token,
                started_at_ns,
                completed_at_ns,
                self._pack_rows(logical, initial_cache_hits),
            )
            self._emit(
                "components.pack.acquisition.completed",
                "Completed exact component-pack cache acquisition",
                reviewed_bundle_sha256=reviewed_bundle_sha256,
                outcome="completed",
                details={
                    "acquisition_id": receipt.acquisition_id,
                    "pack_count": receipt.pack_count,
                    "file_count": receipt.file_count,
                    "unique_blob_count": receipt.unique_blob_count,
                    "unique_bytes": receipt.unique_bytes,
                    "downloaded_blob_count": receipt.downloaded_blob_count,
                    "cache_hit_blob_count": receipt.cache_hit_blob_count,
                    "request_sha256": receipt.request_sha256,
                    "lease_id": receipt.lease_id,
                    "fencing_token": receipt.fencing_token,
                },
            )
            return receipt


__all__ = [
    "COMPONENT_PACK_ACQUISITION_SCHEMA_VERSION",
    "COMPONENT_PACK_DOWNLOAD_CHUNK_BYTES",
    "ComponentPackAcquisitionError",
    "ComponentPackAcquisitionCancelled",
    "ComponentPackAcquisitionNotConfirmed",
    "ComponentPackAcquisitionReceipt",
    "ComponentPackAcquisitionUnavailable",
    "ComponentPackBoundedSink",
    "ComponentPackDownloadObservation",
    "ComponentPackDownloader",
    "ComponentPackDownloaderFactory",
    "ComponentPackResourceRequestFactory",
    "HttpsComponentPackDownloader",
    "MAX_COMPONENT_PACK_ACQUISITION_BYTES",
    "MAX_COMPONENT_PACK_ACQUISITION_FILES",
    "MAX_COMPONENT_PACK_ACQUISITION_TIMEOUT_SECONDS",
    "MAX_COMPONENT_PACK_BLOB_BYTES",
    "MAX_COMPONENT_PACK_REDIRECTS",
    "QualifiedComponentPackAcquirer",
    "QualifiedBundledPackSource",
    "QualifiedPackSource",
    "default_component_pack_downloader_factory",
    "qualified_bundled_pack_source",
    "qualified_pack_source",
]
