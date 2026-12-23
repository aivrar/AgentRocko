"""Strict access to the AR-owned private TTS gateway.

The public application-service layer selects every upstream path.  Remote
callers never provide a URL, filesystem path, private port, header, command,
or arbitrary gateway route.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import secrets
import time
import urllib.parse
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, BinaryIO, Protocol

from .model_provider import CancellationSignal
from .operation_debug_log import OperationDebugLog
from .tts_static_planning import (
    MAX_TTS_REFERENCE_ARTIFACTS,
    MAX_TTS_REFERENCE_ARTIFACT_BYTES,
    MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES,
)


MAX_TTS_PRIVATE_JSON_BYTES = 64 * 1024 * 1024
MAX_TTS_PRIVATE_ARTIFACT_BYTES = 8 * 1024 * 1024 * 1024
TTS_PRIVATE_TRANSFER_CHUNK_BYTES = 1024 * 1024

_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ALLOWED_AUDIO_TYPES = {
    "audio/flac": ".flac",
    "audio/mp4": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}
_VIBEVOICE_REFERENCE_AUDIO_TYPES = {
    "audio/flac": ".flac",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}


def _public_ingress_port() -> int:
    """The port this server listens on (AR_PORT, set at start); another copy listens on another one."""
    value = os.environ.get("AR_PORT", "")
    return int(value) if value.isascii() and value.isdigit() and 0 < int(value) < 65536 else 10190


class TtsRuntimeProtocol(Protocol):
    endpoint: str

    def status(self) -> Any: ...

    def proxy_headers(self) -> Mapping[str, str]: ...


class TtsPrivateApiError(RuntimeError):
    """A bounded private-gateway request or response failed."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        ambiguous: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.ambiguous = ambiguous


@dataclass(frozen=True)
class TtsPrivateUploadLifetime:
    """One host-owned cutoff; closing this socket never proves upstream stopped."""

    deadline_monotonic_ns: int
    cancel_signal: CancellationSignal | None = None

    def remaining_seconds(self, *, submitted: bool) -> float:
        stopped = self.cancel_signal is not None and self.cancel_signal.is_set()
        remaining = (self.deadline_monotonic_ns - time.monotonic_ns()) / 1e9
        if stopped or remaining <= 0:
            raise TtsPrivateApiError(
                "TTS transcription stopped" if stopped else "TTS transcription deadline expired",
                status=409 if stopped else 408,
                ambiguous=submitted,
            )
        return remaining


@dataclass(frozen=True)
class TtsPrivateBinaryReceipt:
    media_type: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class TtsPrivateReferenceArtifact:
    """One verified CAS stream for the ordered private VibeVoice upload."""

    artifact_id: str
    filename: str
    media_type: str
    size_bytes: int
    chunks: Iterable[bytes]


def tts_route_segment(value: str, field: str) -> str:
    if not isinstance(value, str) or _SEGMENT.fullmatch(value) is None:
        raise ValueError(f"{field} is invalid")
    return urllib.parse.quote(value, safe="")


def _finite_json(value: Mapping[str, Any], *, maximum: int) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("TTS request must be finite JSON") from exc
    if not encoded or len(encoded) > maximum:
        raise ValueError("TTS request exceeds its byte limit")
    return encoded


def _timeout(value: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not 0 < value <= 900
    ):
        raise ValueError("TTS private timeout must be within (0, 900]")
    return float(value)


def _headers(value: Mapping[str, str]) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise TypeError("TTS private headers must be a mapping")
    result: dict[str, str] = {}
    forbidden = {"connection", "content-length", "host", "transfer-encoding"}
    for name, item in value.items():
        if (
            not isinstance(name, str)
            or not name
            or name.casefold() in forbidden
            or not isinstance(item, str)
            or not item
            or len(name.encode("ascii", "strict")) > 128
            or len(item.encode("utf-8")) > 4096
            or "\r" in item
            or "\n" in item
        ):
            raise ValueError("TTS private header is invalid")
        result[name] = item
    return result


class TtsPrivateApiClient:
    """Bounded client for one loopback-only TTS gateway instance."""

    def __init__(
        self,
        endpoint: str,
        headers: Mapping[str, str],
        *,
        timeout_seconds: float = 30,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        parsed = urllib.parse.urlsplit(endpoint)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.port is None
            or not 1 <= parsed.port <= 65535
            or parsed.port == _public_ingress_port()
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("TTS gateway endpoint must be a private loopback listener")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog or null")
        self.host = parsed.hostname
        self.port = parsed.port
        self.headers = _headers(headers)
        self.timeout_seconds = _timeout(timeout_seconds)
        self.operation_log = operation_log

    @classmethod
    def from_runtime(
        cls,
        runtime: TtsRuntimeProtocol,
        *,
        timeout_seconds: float = 30,
        operation_log: OperationDebugLog | None = None,
    ) -> "TtsPrivateApiClient":
        return cls(
            runtime.endpoint,
            runtime.proxy_headers(),
            timeout_seconds=timeout_seconds,
            operation_log=operation_log,
        )

    @staticmethod
    def _path(path: str) -> str:
        if (
            not isinstance(path, str)
            or not path.startswith("/")
            or len(path.encode("utf-8")) > 4096
            or "#" in path
            or "\x00" in path
            or any(part == ".." for part in path.split("?", 1)[0].split("/"))
        ):
            raise ValueError("TTS private request path is invalid")
        return path

    @staticmethod
    def _bounded_read(
        response: http.client.HTTPResponse, maximum: int, *, before_read=None
    ) -> bytes:
        declared = response.getheader("Content-Length")
        if declared is not None:
            try:
                declared_size = int(declared, 10)
            except ValueError as exc:
                raise TtsPrivateApiError(
                    "TTS response Content-Length is invalid", status=response.status
                ) from exc
            if declared_size < 0 or declared_size > maximum:
                raise TtsPrivateApiError(
                    "TTS response exceeds its byte limit", status=response.status
                )
        if before_read is None:
            content = response.read(maximum + 1)
        else:
            chunks: list[bytes] = []
            size = 0
            while size <= maximum:
                before_read()
                chunk = response.read1(min(64 * 1024, maximum + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            content = b"".join(chunks)
        if len(content) > maximum:
            raise TtsPrivateApiError(
                "TTS response exceeds its byte limit", status=response.status
            )
        return content

    def _log(
        self,
        method: str,
        path: str,
        outcome: str,
        *,
        status: int | None,
        duration_ms: float,
    ) -> None:
        if self.operation_log is None:
            return
        # Step 1 slice 6: called inside the request's except blocks too; a row that can't be written never replaces
        # the request's own error or answer. The log counts its own write failures and reports them on its next row.
        try:
            self.operation_log.emit(
                level="INFO" if outcome == "completed" else "ERROR",
                event_type="tts.private_request",
                component="tts.private_api",
                message="Private TTS gateway request completed",
                correlation={"method": method, "route_family": path.split("?", 1)[0]},
                details={"status": status},
                outcome=outcome,
                duration_ms=duration_ms,
            )
        except Exception:
            pass

    def request_json(
        self,
        method: str,
        path: str,
        *,
        payload: Mapping[str, Any] | None = None,
        maximum: int = MAX_TTS_PRIVATE_JSON_BYTES,
    ) -> Mapping[str, Any]:
        method = str(method).upper()
        if method not in {"DELETE", "GET", "POST", "PUT"}:
            raise ValueError("TTS private HTTP method is unsupported")
        path = self._path(path)
        body = None if payload is None else _finite_json(payload, maximum=16 * 1024 * 1024)
        headers = {**self.headers, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection(
            self.host, self.port, timeout=self.timeout_seconds
        )
        mutating = method in {"DELETE", "POST", "PUT"}
        started = time.monotonic_ns()
        response: http.client.HTTPResponse | None = None
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            content = self._bounded_read(response, maximum)
            status = response.status
        except TtsPrivateApiError as exc:
            resp_status = None if response is None else response.status
            self._log(
                method,
                path,
                "failed",
                status=resp_status,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )
            if resp_status is not None and 200 <= resp_status < 300 and mutating and not exc.ambiguous:
                raise TtsPrivateApiError(
                    str(exc), status=resp_status, ambiguous=True
                ) from exc
            raise
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            self._log(
                method,
                path,
                "failed",
                status=None,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )
            raise TtsPrivateApiError(
                f"TTS gateway request failed: {type(exc).__name__}",
                ambiguous=mutating,
            ) from exc
        finally:
            if response is not None:
                response.close()
            connection.close()
        duration_ms = (time.monotonic_ns() - started) / 1_000_000
        if not 200 <= status < 300:
            detail = content[:4096].decode("utf-8", "replace")
            self._log(method, path, "failed", status=status, duration_ms=duration_ms)
            raise TtsPrivateApiError(
                f"TTS gateway rejected the request ({status}): {detail}", status=status
            )
        try:
            value = json.loads(content.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            self._log(method, path, "failed", status=status, duration_ms=duration_ms)
            raise TtsPrivateApiError(
                "TTS gateway returned malformed JSON", status=status, ambiguous=mutating
            ) from exc
        if not isinstance(value, Mapping):
            self._log(method, path, "failed", status=status, duration_ms=duration_ms)
            raise TtsPrivateApiError(
                "TTS gateway JSON response must be an object", status=status, ambiguous=mutating
            )
        self._log(method, path, "completed", status=status, duration_ms=duration_ms)
        return dict(value)

    def download(
        self,
        path: str,
        destination: BinaryIO,
        *,
        maximum: int = MAX_TTS_PRIVATE_ARTIFACT_BYTES,
    ) -> TtsPrivateBinaryReceipt:
        path = self._path(path)
        if not callable(getattr(destination, "write", None)):
            raise TypeError("destination must be a writable binary stream")
        if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum < 1:
            raise ValueError("maximum must be a positive integer")
        connection = http.client.HTTPConnection(
            self.host, self.port, timeout=self.timeout_seconds
        )
        response: http.client.HTTPResponse | None = None
        digest = hashlib.sha256()
        size = 0
        started = time.monotonic_ns()
        try:
            connection.request(
                "GET", path, headers={**self.headers, "Accept": "*/*"}
            )
            response = connection.getresponse()
            if not 200 <= response.status < 300:
                detail = self._bounded_read(response, 4096).decode("utf-8", "replace")
                raise TtsPrivateApiError(
                    f"TTS artifact request failed ({response.status}): {detail}",
                    status=response.status,
                )
            declared = response.getheader("Content-Length")
            declared_size: int | None = None
            if declared is not None:
                try:
                    declared_size = int(declared, 10)
                except ValueError as exc:
                    raise TtsPrivateApiError(
                        "TTS response Content-Length is invalid",
                        status=response.status,
                    ) from exc
                if declared_size > maximum:
                    raise TtsPrivateApiError(
                        "TTS artifact exceeds its byte limit",
                        status=response.status,
                    )
            while True:
                chunk = response.read(min(TTS_PRIVATE_TRANSFER_CHUNK_BYTES, maximum - size + 1))
                if not chunk:
                    break
                size += len(chunk)
                if size > maximum:
                    raise TtsPrivateApiError("TTS artifact exceeds its byte limit")
                if destination.write(chunk) != len(chunk):
                    raise TtsPrivateApiError("TTS artifact destination accepted a short write")
                digest.update(chunk)
            if declared_size is not None and size != declared_size:
                raise TtsPrivateApiError(
                    "TTS artifact Content-Length does not match the received size",
                    status=502,
                )
            media_type = (
                response.getheader("Content-Type", "application/octet-stream")
                .split(";", 1)[0]
                .strip()
                .casefold()
            )
            status = response.status
        except TtsPrivateApiError:
            raise
        except (OSError, TimeoutError, ValueError, http.client.HTTPException) as exc:
            raise TtsPrivateApiError(
                f"TTS artifact transfer failed: {type(exc).__name__}"
            ) from exc
        finally:
            if response is not None:
                response.close()
            connection.close()
        if size < 1:
            raise TtsPrivateApiError("TTS artifact is empty")
        self._log(
            "GET",
            path,
            "completed",
            status=status,
            duration_ms=(time.monotonic_ns() - started) / 1_000_000,
        )
        return TtsPrivateBinaryReceipt(media_type, size, digest.hexdigest())

    def upload_audio_artifact(
        self,
        path: str,
        *,
        fields: Mapping[str, str],
        filename: str,
        media_type: str,
        size_bytes: int,
        chunks: Iterable[bytes],
        lifetime: TtsPrivateUploadLifetime | None = None,
    ) -> Mapping[str, Any]:
        """Stream one immutable audio artifact as bounded multipart data."""

        path = self._path(path)
        if media_type not in _ALLOWED_AUDIO_TYPES:
            raise ValueError("TTS reference artifact media type is unsupported")
        if (
            isinstance(size_bytes, bool)
            or not isinstance(size_bytes, int)
            or not 1 <= size_bytes <= MAX_TTS_REFERENCE_ARTIFACT_BYTES
        ):
            raise ValueError("TTS reference artifact exceeds its byte limit")
        safe_filename = tts_route_segment(filename, "filename")
        boundary = "ar-tts-" + hashlib.sha256(
            f"{path}:{filename}:{size_bytes}".encode("utf-8")
        ).hexdigest()
        parts: list[bytes] = []
        for name, value in fields.items():
            safe_name = tts_route_segment(name, "multipart field")
            if not isinstance(value, str) or len(value.encode("utf-8")) > 1024 * 1024:
                raise ValueError("TTS multipart field is invalid")
            parts.append(
                (
                    f"--{boundary}\r\nContent-Disposition: form-data; name=\"{safe_name}\""
                    f"\r\n\r\n{value}\r\n"
                ).encode("utf-8")
            )
        preamble = b"".join(parts) + (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{safe_filename}\"\r\nContent-Type: {media_type}\r\n\r\n"
        ).encode("ascii")
        epilogue = f"\r\n--{boundary}--\r\n".encode("ascii")
        content_length = len(preamble) + size_bytes + len(epilogue)
        connection = http.client.HTTPConnection(
            self.host, self.port, timeout=self.timeout_seconds
        )
        response: http.client.HTTPResponse | None = None
        sent = 0
        started = time.monotonic_ns()
        transmitted = False

        def checkpoint() -> None:
            if lifetime is not None:
                remaining = lifetime.remaining_seconds(submitted=transmitted)
                connection.timeout = min(self.timeout_seconds, remaining)
                if connection.sock is not None:
                    connection.sock.settimeout(connection.timeout)

        try:
            checkpoint()
            connection.putrequest("POST", path)
            for name, value in self.headers.items():
                connection.putheader(name, value)
            connection.putheader("Accept", "application/json")
            connection.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
            connection.putheader("Content-Length", str(content_length))
            checkpoint()
            # endheaders can transmit the POST even if the response never arrives.
            transmitted = True
            connection.endheaders()
            checkpoint()
            connection.send(preamble)
            checkpoint()
            for chunk in chunks:
                if not isinstance(chunk, bytes) or not chunk:
                    raise TtsPrivateApiError("TTS artifact stream yielded invalid bytes")
                sent += len(chunk)
                if sent > size_bytes:
                    raise TtsPrivateApiError("TTS artifact stream exceeded its manifest size")
                checkpoint()
                connection.send(chunk)
                checkpoint()
            if sent != size_bytes:
                raise TtsPrivateApiError("TTS artifact stream ended before its manifest size")
            checkpoint()
            connection.send(epilogue)
            checkpoint()
            response = connection.getresponse()
            checkpoint()
            content = self._bounded_read(
                response, MAX_TTS_PRIVATE_JSON_BYTES,
                before_read=checkpoint if lifetime is not None else None,
            )
            checkpoint()
            status = response.status
        except TtsPrivateApiError as exc:
            resp_status = None if response is None else response.status
            self._log(
                "POST",
                path,
                "failed",
                status=resp_status,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )
            if resp_status is not None and 200 <= resp_status < 300 and not exc.ambiguous:
                raise TtsPrivateApiError(
                    str(exc), status=resp_status, ambiguous=True
                ) from exc
            raise
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            self._log(
                "POST",
                path,
                "failed",
                status=None,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )
            raise TtsPrivateApiError(
                f"TTS multipart request failed: {type(exc).__name__}", ambiguous=True
            ) from exc
        finally:
            if response is not None:
                response.close()
            connection.close()
        if not 200 <= status < 300:
            self._log(
                "POST",
                path,
                "failed",
                status=status,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )
            raise TtsPrivateApiError(
                f"TTS multipart request was rejected ({status}): "
                + content[:4096].decode("utf-8", "replace"),
                status=status,
            )
        try:
            value = json.loads(content.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            self._log(
                "POST",
                path,
                "failed",
                status=status,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )
            raise TtsPrivateApiError(
                "TTS multipart response was malformed", status=status, ambiguous=True
            ) from exc
        if not isinstance(value, Mapping):
            self._log(
                "POST",
                path,
                "failed",
                status=status,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )
            raise TtsPrivateApiError(
                "TTS multipart response must be an object", status=status, ambiguous=True
            )
        if lifetime is not None:
            lifetime.remaining_seconds(submitted=True)
        self._log(
            "POST",
            path,
            "completed",
            status=status,
            duration_ms=(time.monotonic_ns() - started) / 1_000_000,
        )
        return dict(value)

    def submit_vibevoice_reference_artifacts(
        self,
        request: Mapping[str, Any],
        artifacts: Sequence[TtsPrivateReferenceArtifact],
        *,
        lifetime: TtsPrivateUploadLifetime | None = None,
        model: str = "vibevoice",
    ) -> Mapping[str, Any]:
        """Stream ordered CAS references through one fixed private submission."""

        if not isinstance(request, Mapping):
            raise TypeError("TTS VibeVoice request must be an object")
        forbidden = {
            "deliver_to",
            "reference_audio",
            "reference_audios",
            "reference_artifact_ids",
            "save_path",
        }
        if set(request) & forbidden or request.get("voice"):
            raise ValueError("TTS VibeVoice private request contains a forbidden field")
        request_body = _finite_json(request, maximum=16 * 1024 * 1024)
        ordered = tuple(artifacts)
        if not 1 <= len(ordered) <= MAX_TTS_REFERENCE_ARTIFACTS:
            raise ValueError("TTS VibeVoice requires one to four reference artifacts")

        manifests: list[dict[str, Any]] = []
        total_size = 0
        for artifact in ordered:
            if not isinstance(artifact, TtsPrivateReferenceArtifact):
                raise TypeError("TTS VibeVoice reference artifact contract is invalid")
            expected_filename = tts_vibevoice_audio_filename(
                artifact.media_type, artifact.artifact_id
            )
            if artifact.filename != expected_filename:
                raise ValueError("TTS VibeVoice reference filename is not canonical")
            if (
                isinstance(artifact.size_bytes, bool)
                or not isinstance(artifact.size_bytes, int)
                or not 1
                <= artifact.size_bytes
                <= MAX_TTS_REFERENCE_ARTIFACT_BYTES
            ):
                raise ValueError("TTS VibeVoice reference exceeds its byte limit")
            total_size += artifact.size_bytes
            if total_size > MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES:
                raise ValueError("TTS VibeVoice references exceed their aggregate limit")
            manifests.append(
                {
                    "artifact_id": artifact.artifact_id,
                    "filename": artifact.filename,
                    "media_type": artifact.media_type,
                    "size_bytes": artifact.size_bytes,
                }
            )

        manifest_body = json.dumps(
            manifests,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        if model not in {"vibevoice", "chatterbox"}:
            raise ValueError(f"Unsupported artifact reference submission model: {model}")
        path = f"/api/tts/{model}/artifacts/submit"
        boundary = "ar-tts-vibevoice-" + secrets.token_hex(24)

        def field(name: str, value: bytes) -> bytes:
            return (
                f"--{boundary}\r\n"
                f"Content-Disposition: form-data; name=\"{name}\"\r\n"
                "Content-Type: application/json\r\n\r\n"
            ).encode("ascii") + value + b"\r\n"

        prefix = field("request_json", request_body) + field(
            "reference_manifest_json", manifest_body
        )
        file_headers = [
            (
                f"--{boundary}\r\n"
                "Content-Disposition: form-data; name=\"reference_files\"; "
                f"filename=\"{artifact.filename}\"\r\n"
                f"Content-Type: {artifact.media_type}\r\n\r\n"
            ).encode("ascii")
            for artifact in ordered
        ]
        closing = f"--{boundary}--\r\n".encode("ascii")
        content_length = len(prefix) + len(closing) + sum(
            len(header) + artifact.size_bytes + 2
            for header, artifact in zip(file_headers, ordered, strict=True)
        )

        connection = http.client.HTTPConnection(
            self.host, self.port, timeout=self.timeout_seconds
        )
        response: http.client.HTTPResponse | None = None
        started = time.monotonic_ns()
        status: int | None = None
        transmitted = False

        def checkpoint() -> None:
            if lifetime is not None:
                remaining = lifetime.remaining_seconds(submitted=transmitted)
                connection.timeout = min(self.timeout_seconds, remaining)
                if connection.sock is not None:
                    connection.sock.settimeout(connection.timeout)

        try:
            checkpoint()
            connection.putrequest("POST", path)
            for name, value in self.headers.items():
                connection.putheader(name, value)
            connection.putheader("Accept", "application/json")
            connection.putheader(
                "Content-Type", f"multipart/form-data; boundary={boundary}"
            )
            connection.putheader("Content-Length", str(content_length))
            checkpoint()
            transmitted = True
            connection.endheaders()
            checkpoint()
            connection.send(prefix)
            checkpoint()
            for header, artifact in zip(file_headers, ordered, strict=True):
                checkpoint()
                connection.send(header)
                sent = 0
                for chunk in artifact.chunks:
                    if not isinstance(chunk, bytes) or not chunk:
                        raise TtsPrivateApiError(
                            "TTS VibeVoice artifact stream yielded invalid bytes",
                            ambiguous=True,
                        )
                    sent += len(chunk)
                    if sent > artifact.size_bytes:
                        raise TtsPrivateApiError(
                            "TTS VibeVoice artifact stream exceeded its manifest",
                            ambiguous=True,
                        )
                    checkpoint()
                    connection.send(chunk)
                    checkpoint()
                if sent != artifact.size_bytes:
                    raise TtsPrivateApiError(
                        "TTS VibeVoice artifact stream ended before its manifest",
                        ambiguous=True,
                    )
                checkpoint()
                connection.send(b"\r\n")
            checkpoint()
            connection.send(closing)
            checkpoint()
            response = connection.getresponse()
            checkpoint()
            status = response.status
            content = self._bounded_read(
                response,
                MAX_TTS_PRIVATE_JSON_BYTES,
                before_read=checkpoint if lifetime is not None else None,
            )
            checkpoint()
        except TtsPrivateApiError as exc:
            self._log(
                "POST",
                path,
                "failed",
                status=None if response is None else response.status,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )
            if status is not None and 200 <= status < 300 and not exc.ambiguous:
                raise TtsPrivateApiError(
                    "TTS VibeVoice successful response could not be read safely",
                    status=status,
                    ambiguous=True,
                ) from exc
            raise
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            self._log(
                "POST",
                path,
                "failed",
                status=None,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )
            raise TtsPrivateApiError(
                f"TTS VibeVoice multipart request failed: {type(exc).__name__}",
                ambiguous=True,
            ) from exc
        except Exception as exc:
            self._log(
                "POST",
                path,
                "failed",
                status=None,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )
            raise TtsPrivateApiError(
                "TTS VibeVoice multipart stream was interrupted",
                ambiguous=True,
            ) from exc
        finally:
            if response is not None:
                response.close()
            connection.close()

        if status is None:
            raise TtsPrivateApiError(
                "TTS VibeVoice multipart response omitted its status", ambiguous=True
            )
        duration_ms = (time.monotonic_ns() - started) / 1_000_000
        if not 200 <= status < 300:
            self._log("POST", path, "failed", status=status, duration_ms=duration_ms)
            raise TtsPrivateApiError(
                f"TTS VibeVoice multipart request was rejected ({status}): "
                + content[:4096].decode("utf-8", "replace"),
                status=status,
            )
        try:
            value = json.loads(content.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise TtsPrivateApiError(
                "TTS VibeVoice multipart response was malformed",
                status=status,
                ambiguous=True,
            ) from exc
        if not isinstance(value, Mapping):
            raise TtsPrivateApiError(
                "TTS VibeVoice multipart response must be an object",
                status=status,
                ambiguous=True,
            )
        job_id = value.get("job_id")
        try:
            normalized_job_id = tts_route_segment(job_id, "job_id")
        except (TypeError, ValueError) as exc:
            raise TtsPrivateApiError(
                "TTS VibeVoice successful response omitted its exact job identity",
                status=status,
                ambiguous=True,
            ) from exc
        if (
            normalized_job_id != job_id
            or value.get("status") != "submitted"
            or value.get("model") != "vibevoice"
        ):
            raise TtsPrivateApiError(
                "TTS VibeVoice successful response did not match the submission",
                status=status,
                ambiguous=True,
            )
        self._log("POST", path, "completed", status=status, duration_ms=duration_ms)
        return dict(value)


def tts_audio_filename(media_type: str, artifact_id: str) -> str:
    extension = _ALLOWED_AUDIO_TYPES.get(media_type)
    if extension is None:
        raise ValueError("TTS artifact media type is unsupported")
    digest = artifact_id.removeprefix("sha256:")
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("artifact_id is invalid")
    return f"artifact-{digest[:24]}{extension}"


def tts_vibevoice_audio_filename(media_type: str, artifact_id: str) -> str:
    """Return a canonical filename only for the proven VibeVoice decode set."""

    extension = _VIBEVOICE_REFERENCE_AUDIO_TYPES.get(media_type)
    if extension is None:
        raise ValueError("TTS VibeVoice reference media type is unsupported")
    digest = artifact_id.removeprefix("sha256:")
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("artifact_id is invalid")
    return f"artifact-{digest[:24]}{extension}"


__all__ = [
    "MAX_TTS_PRIVATE_ARTIFACT_BYTES",
    "MAX_TTS_PRIVATE_JSON_BYTES",
    "MAX_TTS_REFERENCE_ARTIFACTS",
    "MAX_TTS_REFERENCE_ARTIFACT_BYTES",
    "MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES",
    "TtsPrivateApiClient",
    "TtsPrivateApiError",
    "TtsPrivateBinaryReceipt",
    "TtsPrivateReferenceArtifact",
    "TtsRuntimeProtocol",
    "tts_audio_filename",
    "tts_vibevoice_audio_filename",
    "tts_route_segment",
]
