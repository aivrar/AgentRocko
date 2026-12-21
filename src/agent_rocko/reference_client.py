"""Dependency-light independent client for the Agent Rocko native API."""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import ipaddress
import json
import os
import secrets
import ssl
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit


REFERENCE_CLIENT_SCHEMA_VERSION = 1
DEFAULT_AGENT_ROCKO_URL = "http://127.0.0.1:10190"


def default_agent_rocko_url() -> str:
    """Use this copy's ingress; an explicit client URL always takes precedence."""
    if os.environ.get("AR_PORT"):
        port = int(os.environ["AR_PORT"])
        if not 1 <= port <= 65535:
            raise ValueError("Invalid AR ingress port")
        return f"http://127.0.0.1:{port}"
    ingress = os.environ.get("AGENT_ROCKO_PUBLIC_INGRESS")
    if ingress:
        return ingress if "://" in ingress else "http://" + ingress
    return DEFAULT_AGENT_ROCKO_URL
DEFAULT_CLIENT_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_CLIENT_TIMEOUT_SECONDS = 1800.0
MAX_STREAM_EVENTS = 100_000
MAX_STREAM_EVENT_BYTES = 2 * 1024 * 1024
_TERMINAL_OPERATION_STATES = frozenset({"completed", "failed", "cancelled"})


class AgentRockoClientError(RuntimeError):
    """Safe client-side transport or contract failure."""


class AgentRockoApiError(AgentRockoClientError):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        request_id: str | None = None,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id


class AgentRockoUnsupportedMapping(AgentRockoClientError):
    """Raised instead of silently dropping fields through a lossy mapping."""


@dataclass(frozen=True)
class ReferenceStreamEvent:
    event_id: int | None
    event_type: str
    data: Mapping[str, Any]
    terminal: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "data": dict(self.data),
            "terminal": self.terminal,
        }


@dataclass(frozen=True)
class ArtifactDownloadReceipt:
    artifact_id: str
    destination: str
    size_bytes: int
    sha256: str
    resumed_from_bytes: int
    ranges_downloaded: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": REFERENCE_CLIENT_SCHEMA_VERSION,
            "artifact_id": self.artifact_id,
            "destination": self.destination,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "resumed_from_bytes": self.resumed_from_bytes,
            "ranges_downloaded": self.ranges_downloaded,
        }


class AgentRockoClient:
    """One-address native client using only the Python standard library."""

    def __init__(
        self,
        bearer_token: str,
        *,
        base_url: str | None = None,
        timeout_seconds: float = DEFAULT_CLIENT_TIMEOUT_SECONDS,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        client_name: str = "reference-client",
        ca_certificate: str | Path | None = None,
    ) -> None:
        if (
            not isinstance(bearer_token, str)
            or not bearer_token
            or len(bearer_token.encode("utf-8")) > 16 * 1024
        ):
            raise ValueError("bearer_token must be non-empty bounded text")
        parsed = urlsplit(default_agent_rocko_url() if base_url is None else base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.hostname is None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("base_url must be one HTTP(S) origin")
        if parsed.scheme == "http" and not _is_loopback(parsed.hostname):
            raise ValueError(
                "plain HTTP is allowed only for a loopback Agent Rocko origin"
            )
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0 < float(timeout_seconds) <= MAX_CLIENT_TIMEOUT_SECONDS
        ):
            raise ValueError("timeout_seconds is outside its bound")
        if (
            isinstance(max_response_bytes, bool)
            or not isinstance(max_response_bytes, int)
            or not 1024 <= max_response_bytes <= 512 * 1024 * 1024
        ):
            raise ValueError("max_response_bytes is outside its bound")
        if (
            not isinstance(client_name, str)
            or not client_name
            or len(client_name.encode("utf-8")) > 128
        ):
            raise ValueError("client_name is invalid")
        self._token = bearer_token
        self._origin = parsed
        self.timeout_seconds = float(timeout_seconds)
        self.max_response_bytes = max_response_bytes
        self.client_name = client_name
        if ca_certificate is not None and parsed.scheme != "https":
            raise ValueError("A trust certificate requires an HTTPS base_url")
        self._ssl_context = ssl.create_default_context(cafile=os.fspath(ca_certificate)) if ca_certificate is not None else None

    def __repr__(self) -> str:
        return (
            f"AgentRockoClient(base_url={self.base_url!r}, "
            f"client_name={self.client_name!r})"
        )

    @property
    def base_url(self) -> str:
        return f"{self._origin.scheme}://{self._origin.netloc}"

    def _connection(self) -> http.client.HTTPConnection:
        if self._origin.scheme == "https":
            return http.client.HTTPSConnection(self._origin.hostname, self._origin.port,
                timeout=self.timeout_seconds, context=self._ssl_context)
        return http.client.HTTPConnection(
            self._origin.hostname,
            self._origin.port,
            timeout=self.timeout_seconds,
        )

    def _headers(
        self,
        request_id: str,
        *,
        stream: bool,
        has_body: bool,
    ) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "X-Agent-Rocko-Request-Id": request_id,
            "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
            "X-Agent-Rocko-Timeout-Ms": str(max(1, int(self.timeout_seconds * 1000))),
            "User-Agent": f"AgentRockoReferenceClient/1 {self.client_name}",
            "Accept": "text/event-stream" if stream else "application/json",
        }
        if has_body:
            headers["Content-Type"] = "application/json"
        return headers

    @staticmethod
    def _request_id(value: str | None) -> str:
        selected = value or f"client-{secrets.token_hex(16)}"
        if (
            not isinstance(selected, str)
            or not selected
            or len(selected.encode("utf-8")) > 256
        ):
            raise ValueError("request_id is invalid")
        return selected

    @staticmethod
    def _target(path: str, query: Mapping[str, Any] | None) -> str:
        if (
            not isinstance(path, str)
            or not path.startswith("/api/v1/")
            or "?" in path
            or "#" in path
            or len(path.encode("utf-8")) > 4096
        ):
            raise ValueError("path must be a bounded /api/v1 path")
        if query is None:
            return path
        if not isinstance(query, Mapping) or len(query) > 128:
            raise TypeError("query must be a bounded mapping")
        values: dict[str, str] = {}
        for name, value in query.items():
            if not isinstance(name, str) or not name:
                raise ValueError("query name is invalid")
            if isinstance(value, bool):
                text = "true" if value else "false"
            elif isinstance(value, (str, int)) and not isinstance(value, bool):
                text = str(value)
            else:
                raise TypeError("query values must be text, integer, or boolean")
            if len(text.encode("utf-8")) > 4096:
                raise ValueError("query value exceeds its bound")
            values[name] = text
        encoded = urlencode(values)
        return path if not encoded else f"{path}?{encoded}"

    def invoke(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None = None,
        *,
        query: Mapping[str, Any] | None = None,
        request_id: str | None = None,
    ) -> Mapping[str, Any]:
        normalized_method = str(method or "").upper()
        if normalized_method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("method is invalid")
        selected_payload = {} if payload is None else payload
        if not isinstance(selected_payload, Mapping):
            raise TypeError("payload must be an object")
        if normalized_method == "GET" and selected_payload:
            raise ValueError("GET payload fields must be supplied as query fields")
        body = (
            None
            if normalized_method == "GET" or not selected_payload
            else json.dumps(
                dict(selected_payload),
                ensure_ascii=True,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        selected_request_id = self._request_id(request_id)
        connection = self._connection()
        try:
            connection.request(
                normalized_method,
                self._target(path, query),
                body=body,
                headers=self._headers(
                    selected_request_id,
                    stream=False,
                    has_body=body is not None,
                ),
            )
            response = connection.getresponse()
            raw = response.read(self.max_response_bytes + 1)
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            raise AgentRockoClientError("Agent Rocko request transport failed") from exc
        finally:
            connection.close()
        if len(raw) > self.max_response_bytes:
            raise AgentRockoClientError("Agent Rocko response exceeds the client bound")
        envelope = _json_object(raw, "Agent Rocko response")
        return self._unwrap(envelope, response.status, selected_request_id)

    @staticmethod
    def _unwrap(
        envelope: Mapping[str, Any], status: int, request_id: str
    ) -> Mapping[str, Any]:
        if envelope.get("ok") is True and 200 <= status < 300:
            result = envelope.get("result")
            if not isinstance(result, Mapping):
                raise AgentRockoClientError("successful API result is not an object")
            return result
        error = envelope.get("error")
        code = "client.remote_error"
        message = "Agent Rocko rejected the request"
        if isinstance(error, Mapping):
            if isinstance(error.get("code"), str):
                code = error["code"]
            if isinstance(error.get("message"), str):
                message = error["message"]
        raise AgentRockoApiError(
            status,
            code,
            message,
            request_id=(
                envelope.get("request_id")
                if isinstance(envelope.get("request_id"), str)
                else request_id
            ),
        )

    def stream(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None = None,
        *,
        query: Mapping[str, Any] | None = None,
        request_id: str | None = None,
    ) -> Iterator[ReferenceStreamEvent]:
        normalized_method = str(method or "").upper()
        if normalized_method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("method is invalid")
        selected_payload = {} if payload is None else payload
        if not isinstance(selected_payload, Mapping):
            raise TypeError("payload must be an object")
        if normalized_method == "GET" and selected_payload:
            raise ValueError("GET payload fields must be supplied as query fields")
        body = (
            None
            if normalized_method == "GET" or not selected_payload
            else json.dumps(
                dict(selected_payload),
                ensure_ascii=True,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        selected_request_id = self._request_id(request_id)
        connection = self._connection()
        try:
            connection.request(
                normalized_method,
                self._target(path, query),
                body=body,
                headers=self._headers(
                    selected_request_id,
                    stream=True,
                    has_body=body is not None,
                ),
            )
            response = connection.getresponse()
            if response.status != 200:
                raw = response.read(self.max_response_bytes + 1)
                envelope = _json_object(raw, "Agent Rocko stream rejection")
                self._unwrap(envelope, response.status, selected_request_id)
                raise AgentRockoClientError("unreachable stream rejection")
            media_type = response.getheader("Content-Type", "").split(";", 1)[0]
            if media_type.strip().lower() != "text/event-stream":
                raise AgentRockoClientError("Agent Rocko stream media type differs")
            yield from _parse_sse(response, max_total_bytes=self.max_response_bytes)
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            raise AgentRockoClientError("Agent Rocko stream transport failed") from exc
        finally:
            connection.close()

    def collect_stream(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        events: list[dict[str, Any]] = []
        terminal: Mapping[str, Any] | None = None
        for event in self.stream(*args, **kwargs):
            if event.terminal:
                terminal = event.data
            else:
                events.append(event.as_dict())
        if terminal is None:
            raise AgentRockoClientError("Agent Rocko stream ended without a receipt")
        if terminal.get("ok") is not True:
            error = terminal.get("error")
            raise AgentRockoApiError(
                int(terminal.get("status", 500)),
                str(error.get("code", "client.remote_error"))
                if isinstance(error, Mapping)
                else "client.remote_error",
                str(error.get("message", "stream failed"))
                if isinstance(error, Mapping)
                else "stream failed",
                request_id=(
                    terminal.get("request_id")
                    if isinstance(terminal.get("request_id"), str)
                    else None
                ),
            )
        return {"events": events, "terminal": dict(terminal)}

    def discover(self, *, include_unavailable: bool = True) -> Mapping[str, Any]:
        return self.invoke(
            "GET",
            "/api/v1/capabilities",
            query={"include_unavailable": include_unavailable},
        )

    def contracts(self, action: str = "manifest", **fields: Any) -> Mapping[str, Any]:
        return self.invoke(
            "GET",
            "/api/v1/contracts",
            query={"action": action, **fields},
        )

    def read_operation(
        self,
        operation_id: str,
        *,
        after_cursor: int | None = None,
        limit: int = 1000,
        generation: str | None = None,
    ) -> Mapping[str, Any]:
        query: dict[str, Any] = {"limit": limit}
        if after_cursor is not None:
            query["after_cursor"] = after_cursor
        if generation is not None:
            query["generation"] = generation
        return self.invoke(
            "GET",
            f"/api/v1/operations/{quote(operation_id, safe='')}",
            query=query,
        )

    def replay_operation(
        self,
        operation_id: str,
        *,
        after_cursor: int = 0,
        generation: str | None = None,
        page_limit: int = 1000,
        maximum_pages: int = 1000,
    ) -> Mapping[str, Any]:
        events: list[Any] = []
        cursor = after_cursor
        selected_generation = generation
        snapshot: Mapping[str, Any] | None = None
        for _ in range(maximum_pages):
            result = self.read_operation(
                operation_id,
                after_cursor=cursor,
                limit=page_limit,
                generation=selected_generation,
            )
            snapshot_value = result.get("snapshot")
            page = result.get("event_page")
            if not isinstance(snapshot_value, Mapping) or not isinstance(page, Mapping):
                raise AgentRockoClientError("operation replay result is malformed")
            snapshot = snapshot_value
            replacement = page.get("replacement_snapshot")
            if isinstance(replacement, Mapping):
                snapshot = replacement
                events.clear()
            page_events = page.get("events", [])
            if not isinstance(page_events, list):
                raise AgentRockoClientError("operation event page is malformed")
            events.extend(page_events)
            next_cursor = page.get("next_cursor")
            next_generation = page.get("generation")
            if (
                isinstance(next_cursor, bool)
                or not isinstance(next_cursor, int)
                or (
                    next_cursor < cursor
                    and not (
                        next_cursor == 0
                        and isinstance(replacement, Mapping)
                        and selected_generation is not None
                        and next_generation != selected_generation
                    )
                )
                or not isinstance(next_generation, str)
            ):
                raise AgentRockoClientError("operation reconnect cursor is malformed")
            cursor = next_cursor
            selected_generation = next_generation
            if page.get("has_more") is False:
                return {
                    "snapshot": dict(snapshot),
                    "events": events,
                    "generation": selected_generation,
                    "next_cursor": cursor,
                }
        raise AgentRockoClientError("operation replay exceeded its page bound")

    def wait_operation(
        self,
        operation_id: str,
        *,
        poll_seconds: float = 0.25,
        maximum_wait_seconds: float = 300.0,
    ) -> Mapping[str, Any]:
        if not 0.01 <= poll_seconds <= 60 or not 0 < maximum_wait_seconds <= 86400:
            raise ValueError("operation wait bounds are invalid")
        deadline = time.monotonic() + maximum_wait_seconds
        while True:
            result = self.read_operation(operation_id)
            snapshot = result.get("snapshot")
            if not isinstance(snapshot, Mapping):
                raise AgentRockoClientError("operation snapshot is malformed")
            if snapshot.get("status") in _TERMINAL_OPERATION_STATES:
                return snapshot
            if time.monotonic() >= deadline:
                raise AgentRockoClientError(
                    "operation did not finish before the deadline"
                )
            time.sleep(min(poll_seconds, max(deadline - time.monotonic(), 0.01)))

    def cancel_native(
        self,
        path: str,
        operation_id: str,
        *,
        request_id: str | None = None,
    ) -> Mapping[str, Any]:
        """Use a capability's lossless native cancel shape; do not guess mappings."""

        return self.invoke(
            "POST",
            path,
            {"action": "cancel", "operation_id": operation_id},
            request_id=request_id,
        )

    def download_artifact(
        self,
        artifact_id: str,
        destination: str | Path,
        *,
        resume: bool = True,
        overwrite: bool = False,
    ) -> ArtifactDownloadReceipt:
        metadata = self.invoke(
            "GET", f"/api/v1/artifacts/{quote(artifact_id, safe='')}"
        )
        manifest = metadata.get("manifest")
        transfer = metadata.get("transfer")
        if not isinstance(manifest, Mapping) or not isinstance(transfer, Mapping):
            raise AgentRockoClientError("artifact transfer descriptor is malformed")
        remote_path = transfer.get("remote_content_path")
        sha256 = manifest.get("sha256")
        size_bytes = manifest.get("size_bytes")
        maximum_range = transfer.get("maximum_range_bytes")
        binary_available = transfer.get("remote_binary_available") is True
        binary_maximum_range = transfer.get("maximum_binary_range_bytes")
        if (
            not isinstance(remote_path, str)
            or not remote_path.startswith("/api/v1/")
            or not transfer.get("remote_ranges_available")
        ):
            raise AgentRockoUnsupportedMapping(
                "remote artifact ranges are unavailable; use the native contract"
            )
        if (
            not isinstance(sha256, str)
            or len(sha256) != 64
            or isinstance(size_bytes, bool)
            or not isinstance(size_bytes, int)
            or size_bytes < 1
            or isinstance(maximum_range, bool)
            or not isinstance(maximum_range, int)
            or not 1 <= maximum_range <= 8 * 1024 * 1024
        ):
            raise AgentRockoClientError("artifact transfer limits are malformed")
        if binary_available and (
            isinstance(binary_maximum_range, bool)
            or not isinstance(binary_maximum_range, int)
            or not 1 <= binary_maximum_range <= 512 * 1024 * 1024
        ):
            raise AgentRockoClientError("binary artifact transfer limits are malformed")
        target = Path(destination)
        if not target.parent.is_dir():
            raise ValueError("artifact destination parent must already exist")
        if target.is_symlink():
            raise ValueError("artifact destination must not be a symbolic link")
        if target.exists():
            if not target.is_file():
                raise ValueError("artifact destination must be a regular file")
            if _file_matches(target, size_bytes, sha256):
                return ArtifactDownloadReceipt(
                    artifact_id, str(target), size_bytes, sha256, size_bytes, 0
                )
            if not overwrite:
                raise FileExistsError("artifact destination already exists and differs")
        partial = target.with_name(target.name + ".part")
        if partial.is_symlink():
            raise ValueError("artifact partial destination must not be a symbolic link")
        if partial.exists() and not partial.is_file():
            raise ValueError("artifact partial destination must be a regular file")
        resumed = partial.stat().st_size if resume and partial.exists() else 0
        if resumed > size_bytes:
            raise AgentRockoClientError("artifact partial file exceeds expected size")
        mode = "ab" if resumed else "wb"
        ranges = 0
        offset = resumed
        with partial.open(mode) as stream:
            while offset < size_bytes:
                selected_range = (
                    binary_maximum_range if binary_available else maximum_range
                )
                end = min(offset + selected_range, size_bytes)
                if binary_available:
                    self._download_binary_artifact_range(
                        remote_path,
                        stream,
                        start=offset,
                        end_exclusive=end,
                        size_bytes=size_bytes,
                        sha256=sha256,
                    )
                    offset = end
                    ranges += 1
                    stream.flush()
                    os.fsync(stream.fileno())
                    continue
                result = self.invoke(
                    "GET",
                    remote_path,
                    query={"start": offset, "end_exclusive": end},
                )
                if (
                    result.get("artifact_id") != artifact_id
                    or result.get("sha256") != sha256
                    or result.get("start") != offset
                    or result.get("end_exclusive") != end
                    or result.get("size_bytes") != size_bytes
                    or result.get("content_encoding") != "base64"
                    or not isinstance(result.get("content"), str)
                ):
                    raise AgentRockoClientError("artifact range receipt differs")
                try:
                    content = base64.b64decode(result["content"], validate=True)
                except (ValueError, TypeError) as exc:
                    raise AgentRockoClientError(
                        "artifact range base64 is invalid"
                    ) from exc
                if len(content) != end - offset:
                    raise AgentRockoClientError("artifact range length differs")
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
                offset = end
                ranges += 1
        if not _file_matches(partial, size_bytes, sha256):
            partial.unlink(missing_ok=True)
            raise AgentRockoClientError("downloaded artifact failed final verification")
        partial.replace(target)
        return ArtifactDownloadReceipt(
            artifact_id, str(target), size_bytes, sha256, resumed, ranges
        )

    def _download_binary_artifact_range(
        self,
        path: str,
        destination: Any,
        *,
        start: int,
        end_exclusive: int,
        size_bytes: int,
        sha256: str,
    ) -> None:
        """Stream one authenticated HTTP byte range directly to a file."""

        request_id = self._request_id(None)
        headers = self._headers(request_id, stream=False, has_body=False)
        headers["Accept"] = "application/octet-stream"
        headers["Range"] = f"bytes={start}-{end_exclusive - 1}"
        connection = self._connection()
        response: http.client.HTTPResponse | None = None
        try:
            connection.request("GET", self._target(path, None), headers=headers)
            response = connection.getresponse()
            if response.status != 206:
                raw = response.read(min(self.max_response_bytes, 1024 * 1024) + 1)
                if len(raw) > min(self.max_response_bytes, 1024 * 1024):
                    raise AgentRockoClientError("artifact error response exceeds its bound")
                try:
                    value = json.loads(raw.decode("utf-8"))
                except (UnicodeError, json.JSONDecodeError) as exc:
                    raise AgentRockoClientError(
                        f"artifact binary request failed with HTTP {response.status}"
                    ) from exc
                error = value.get("error") if isinstance(value, Mapping) else None
                if isinstance(error, Mapping):
                    raise AgentRockoApiError(
                        response.status,
                        str(error.get("code") or "artifacts.transfer_failed"),
                        str(error.get("message") or "Artifact transfer failed"),
                        request_id=request_id,
                    )
                raise AgentRockoClientError(
                    f"artifact binary request failed with HTTP {response.status}"
                )
            expected_length = end_exclusive - start
            try:
                content_length = int(response.getheader("Content-Length", "-1"), 10)
            except ValueError as exc:
                raise AgentRockoClientError("artifact Content-Length is invalid") from exc
            if content_length != expected_length:
                raise AgentRockoClientError("artifact binary range length differs")
            if response.getheader("Content-Range") != (
                f"bytes {start}-{end_exclusive - 1}/{size_bytes}"
            ):
                raise AgentRockoClientError("artifact Content-Range differs")
            if response.getheader("ETag") != f'"{sha256}"':
                raise AgentRockoClientError("artifact ETag differs")
            remaining = expected_length
            while remaining:
                chunk = response.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise AgentRockoClientError("artifact binary range ended early")
                destination.write(chunk)
                remaining -= len(chunk)
        except (OSError, http.client.HTTPException) as exc:
            raise AgentRockoClientError("artifact binary transfer failed") from exc
        finally:
            if response is not None:
                response.close()
            connection.close()


def _parse_sse(
    response: http.client.HTTPResponse,
    *,
    max_total_bytes: int,
) -> Iterator[ReferenceStreamEvent]:
    fields: dict[str, list[str]] = {}
    count = 0
    observed_bytes = 0
    while True:
        raw = response.readline(MAX_STREAM_EVENT_BYTES + 2)
        if not raw:
            break
        observed_bytes += len(raw)
        if observed_bytes > max_total_bytes:
            raise AgentRockoClientError("stream exceeds the client byte bound")
        if len(raw) > MAX_STREAM_EVENT_BYTES + 1:
            raise AgentRockoClientError("stream line exceeds its bound")
        try:
            line = raw.decode("utf-8").rstrip("\r\n")
        except UnicodeDecodeError as exc:
            raise AgentRockoClientError("stream is not valid UTF-8") from exc
        if line:
            if line.startswith(":"):
                continue
            name, separator, value = line.partition(":")
            if separator:
                value = value[1:] if value.startswith(" ") else value
            fields.setdefault(name, []).append(value)
            continue
        if not fields:
            continue
        count += 1
        if count > MAX_STREAM_EVENTS:
            raise AgentRockoClientError("stream event count exceeds its bound")
        event_type = fields.get("event", ["message"])[-1]
        data_text = "\n".join(fields.get("data", []))
        event_id_text = fields.get("id", [""])[-1]
        fields = {}
        if not data_text:
            continue
        data = _json_object(data_text.encode("utf-8"), "stream event")
        event_id: int | None = None
        if event_id_text:
            try:
                event_id = int(event_id_text, 10)
            except ValueError as exc:
                raise AgentRockoClientError("stream event id is invalid") from exc
            if event_id < 1:
                raise AgentRockoClientError("stream event id is invalid")
        terminal = event_type in {"response.completed", "response.failed"}
        yield ReferenceStreamEvent(event_id, event_type, data, terminal)


def _json_object(raw: bytes, label: str) -> Mapping[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AgentRockoClientError(f"{label} is not valid JSON") from exc
    if not isinstance(value, Mapping):
        raise AgentRockoClientError(f"{label} is not an object")
    return value


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _file_matches(path: Path, size_bytes: int, expected_sha256: str) -> bool:
    if path.stat().st_size != size_bytes:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return secrets.compare_digest(digest.hexdigest(), expected_sha256)


def _payload_argument(value: str | None) -> Mapping[str, Any]:
    if value is None:
        return {}
    parsed = _json_object(value.encode("utf-8"), "--payload-json")
    return parsed


def _token_from_args(args: argparse.Namespace) -> str:
    if args.token:
        return args.token
    token = os.environ.get(args.token_env, "")
    if not token:
        raise ValueError(f"API token is missing from {args.token_env}")
    return token


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Independent Agent Rocko API client")
    parser.add_argument("--url", default=None)
    parser.add_argument("--ca-cert", type=Path, help="Trust only the supplied AR network CA for this client")
    parser.add_argument("--token", help=argparse.SUPPRESS)
    parser.add_argument("--token-env", default="AR_API_TOKEN")
    parser.add_argument("--timeout", type=float, default=DEFAULT_CLIENT_TIMEOUT_SECONDS)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("discover")
    contracts = commands.add_parser("contracts")
    contracts.add_argument(
        "action", choices=("manifest", "openapi", "examples", "capabilities", "schema")
    )
    contracts.add_argument("--schema-id")
    invoke = commands.add_parser("invoke")
    invoke.add_argument("method")
    invoke.add_argument("path")
    invoke.add_argument("--payload-json")
    invoke.add_argument("--query", action="append", default=[])
    stream = commands.add_parser("stream")
    stream.add_argument("method")
    stream.add_argument("path")
    stream.add_argument("--payload-json")
    stream.add_argument("--query", action="append", default=[])
    operation = commands.add_parser("operation")
    operation.add_argument("operation_id")
    operation.add_argument("--after-cursor", type=int, default=0)
    operation.add_argument("--generation")
    cancel = commands.add_parser("cancel")
    cancel.add_argument("path")
    cancel.add_argument("operation_id")
    download = commands.add_parser("download")
    download.add_argument("artifact_id")
    download.add_argument("destination")
    download.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        base_url = args.url if args.url is not None else default_agent_rocko_url()
        client = AgentRockoClient(
            _token_from_args(args), base_url=base_url, timeout_seconds=args.timeout, ca_certificate=args.ca_cert
        )
        if args.command == "discover":
            result: Any = client.discover()
        elif args.command == "contracts":
            fields = {} if args.schema_id is None else {"schema_id": args.schema_id}
            result = client.contracts(args.action, **fields)
        elif args.command in {"invoke", "stream"}:
            query = _query_arguments(args.query)
            payload = _payload_argument(args.payload_json)
            if args.command == "invoke":
                result = client.invoke(args.method, args.path, payload, query=query)
            else:
                result = client.collect_stream(
                    args.method, args.path, payload, query=query
                )
        elif args.command == "operation":
            result = client.replay_operation(
                args.operation_id,
                after_cursor=args.after_cursor,
                generation=args.generation,
            )
        elif args.command == "cancel":
            result = client.cancel_native(args.path, args.operation_id)
        else:
            result = client.download_artifact(
                args.artifact_id,
                args.destination,
                overwrite=args.overwrite,
            ).as_dict()
        print(
            json.dumps(result, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        )
        return 0
    except (AgentRockoClientError, OSError, TypeError, ValueError) as exc:
        print(f"agent-rocko-client: {exc}", file=sys.stderr)
        return 2


def _query_arguments(values: Sequence[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in values:
        name, separator, value = item.partition("=")
        if not separator or not name or name in result:
            raise ValueError("--query values must be unique NAME=VALUE pairs")
        result[name] = value
    return result


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_AGENT_ROCKO_URL",
    "AgentRockoApiError",
    "AgentRockoClient",
    "AgentRockoClientError",
    "AgentRockoUnsupportedMapping",
    "ArtifactDownloadReceipt",
    "ReferenceStreamEvent",
]
