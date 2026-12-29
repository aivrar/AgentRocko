"""Bounded provider-neutral HTTPS requests for the mediated web role."""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import math
import re
import socket
import ssl
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Protocol
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit

from .global_resource_broker import GlobalResourceBroker
from .log_failure_note import note_failure
from .mediated_backend_tools import MediatedBackendToolBinding
from .mediated_tool_contracts import MediatedToolContext, MediatedToolDefinition
from .operation_debug_log import OperationDebugLog


MEDIATED_WEB_SCHEMA_VERSION = 1
MEDIATED_WEB_BACKEND_VERSION = "1.0.0"
MAX_MEDIATED_WEB_TARGETS = 32
MAX_MEDIATED_WEB_RESPONSE_BYTES = 8 * 1024
# Transport read ceiling for reviewed targets that parse server-side (search
# results pages); raw fetch targets keep the 8 KiB default above.
MAX_MEDIATED_WEB_TRANSPORT_READ_BYTES = 2 * 1024 * 1024
DEFAULT_MEDIATED_WEB_USER_AGENT = "Agent-Rocko-bounded-web/1"
_FIXED_QUERY_VALUE = re.compile(r"\A[A-Za-z0-9:._-]{1,64}\Z")
_USER_AGENT = re.compile(r"\A[ -~]{1,256}\Z")
MAX_MEDIATED_WEB_QUERY_CHARS = 2048
MAX_MEDIATED_WEB_REDIRECTS = 3
MAX_MEDIATED_WEB_TIMEOUT_SECONDS = 60.0
MEDIATED_WEB_READ_CHUNK_BYTES = 4096

_ID = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_VERSION = re.compile(r"\A[0-9A-Za-z][0-9A-Za-z._+-]{0,63}\Z")
_HOST = re.compile(
    r"\A(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z"
)
_CONTENT_TYPE = re.compile(r"\A[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*\Z")
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class MediatedWebRequestError(RuntimeError):
    """A bounded web request violated policy, transport, or H2 ownership."""


class MediatedWebHttpStatusError(MediatedWebRequestError):
    """A refused HTTP response, without its potentially sensitive body or headers."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"web endpoint returned HTTP {status_code}; HTTP 200 required")


class MediatedWebRequestCancelled(MediatedWebRequestError):
    """A bounded web request was cancelled before producing a result."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _identifier(value: Any, name: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{name} must be a lowercase dotted identifier")
    return value


def _normalized_host(value: Any, name: str) -> str:
    if not isinstance(value, str) or value != value.casefold() or not value.isascii():
        raise ValueError(f"{name} must be a lowercase ASCII hostname")
    if _HOST.fullmatch(value) is None:
        raise ValueError(f"{name} is invalid")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return value
    raise ValueError(f"{name} must not be an IP literal")


def _validate_https_url(url: Any, *, allowed_hosts: Sequence[str]) -> str:
    if not isinstance(url, str) or not url or len(url) > 4096:
        raise ValueError("web URL is invalid")
    parsed = urlsplit(url)
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("web URL port is invalid") from error
    host = (parsed.hostname or "").casefold()
    if (
        parsed.scheme != "https"
        or not host
        or host not in allowed_hosts
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 443}
        or parsed.fragment
        or "\\" in parsed.path
        or any(ord(character) < 32 for character in url)
    ):
        raise ValueError("web URL is outside its exact HTTPS target boundary")
    return urlunsplit(("https", host, parsed.path or "/", parsed.query, ""))


_NAT64_NETWORKS = (
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("64:ff9b:1::/48"),
)


def _is_strictly_public_ip(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        if any(address in network for network in _NAT64_NETWORKS):
            return False
        if address.ipv4_mapped is not None:
            return _is_strictly_public_ip(address.ipv4_mapped)
        if address.sixtofour is not None and not _is_strictly_public_ip(address.sixtofour):
            return False
        if address.teredo is not None and not all(
            _is_strictly_public_ip(part) for part in address.teredo
        ):
            return False
    return (
        address.is_global
        and not address.is_multicast
        and not address.is_reserved
        and not address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_unspecified
    )


def _public_address(value: Any) -> str:
    try:
        address = ipaddress.ip_address(value)
    except ValueError as error:
        raise MediatedWebRequestError(
            "web resolver returned an invalid address"
        ) from error
    if not _is_strictly_public_ip(address):
        raise MediatedWebRequestError(
            "web target resolved outside globally routable address space"
        )
    return address.compressed


@dataclass(frozen=True)
class ReviewedWebTarget:
    """One exact host-owned web endpoint exposed by a stable target ID."""

    target_id: str
    version: str
    description: str
    endpoint_url: str
    query_parameter: str | None
    allowed_redirect_hosts: tuple[str, ...]
    allowed_content_types: tuple[str, ...]
    max_response_bytes: int = MAX_MEDIATED_WEB_RESPONSE_BYTES
    timeout_seconds: float = 30.0
    max_redirects: int = 0
    # Reviewed per-target client identity; None keeps AR's own user agent.
    user_agent: str | None = None
    # Reviewed constant query pairs appended after the model query; the
    # endpoint itself stays query-free.
    fixed_query: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "target_id", _identifier(self.target_id, "target_id"))
        if (
            not isinstance(self.version, str)
            or _VERSION.fullmatch(self.version) is None
        ):
            raise ValueError("web target version is invalid")
        if (
            not isinstance(self.description, str)
            or not self.description.strip()
            or len(self.description) > 1024
        ):
            raise ValueError("web target description is invalid")
        if self.query_parameter is not None:
            object.__setattr__(
                self,
                "query_parameter",
                _identifier(self.query_parameter, "query_parameter"),
            )
        if not isinstance(self.allowed_redirect_hosts, tuple):
            raise TypeError("allowed_redirect_hosts must be a tuple")
        hosts = tuple(
            sorted(
                _normalized_host(host, "allowed_redirect_host")
                for host in self.allowed_redirect_hosts
            )
        )
        if not hosts or len(hosts) > 8 or len(hosts) != len(set(hosts)):
            raise ValueError("allowed_redirect_hosts must be bounded and unique")
        object.__setattr__(self, "allowed_redirect_hosts", hosts)
        endpoint = _validate_https_url(self.endpoint_url, allowed_hosts=hosts)
        if urlsplit(endpoint).query:
            raise ValueError("web target endpoint must not contain a query")
        object.__setattr__(self, "endpoint_url", endpoint)
        if not isinstance(self.allowed_content_types, tuple):
            raise TypeError("allowed_content_types must be a tuple")
        content_types = tuple(sorted(self.allowed_content_types))
        if (
            not content_types
            or len(content_types) > 8
            or len(content_types) != len(set(content_types))
            or any(
                not isinstance(item, str)
                or item != item.casefold()
                or _CONTENT_TYPE.fullmatch(item) is None
                for item in content_types
            )
        ):
            raise ValueError(
                "allowed_content_types must be bounded canonical media types"
            )
        object.__setattr__(self, "allowed_content_types", content_types)
        if (
            isinstance(self.max_response_bytes, bool)
            or not isinstance(self.max_response_bytes, int)
            or not 1 <= self.max_response_bytes <= MAX_MEDIATED_WEB_TRANSPORT_READ_BYTES
        ):
            raise ValueError("max_response_bytes is outside its supported bound")
        if self.user_agent is not None and (
            not isinstance(self.user_agent, str) or _USER_AGENT.fullmatch(self.user_agent) is None
        ):
            raise ValueError("user_agent must be bounded printable ASCII")
        if not isinstance(self.fixed_query, tuple) or len(self.fixed_query) > 4:
            raise ValueError("fixed_query must be a tuple of at most four pairs")
        fixed_names: list[str] = []
        for pair in self.fixed_query:
            if (
                not isinstance(pair, tuple)
                or len(pair) != 2
                or not isinstance(pair[1], str)
                or _FIXED_QUERY_VALUE.fullmatch(pair[1]) is None
            ):
                raise ValueError("fixed_query values must be bounded tokens")
            fixed_names.append(_identifier(pair[0], "fixed_query name"))
        if len(fixed_names) != len(set(fixed_names)) or self.query_parameter in fixed_names:
            raise ValueError("fixed_query names must be unique and distinct from the query parameter")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not 1 <= float(self.timeout_seconds) <= MAX_MEDIATED_WEB_TIMEOUT_SECONDS
        ):
            raise ValueError("timeout_seconds is outside its supported bound")
        object.__setattr__(self, "timeout_seconds", float(self.timeout_seconds))
        if (
            isinstance(self.max_redirects, bool)
            or not isinstance(self.max_redirects, int)
            or not 0 <= self.max_redirects <= MAX_MEDIATED_WEB_REDIRECTS
        ):
            raise ValueError("max_redirects is outside its supported bound")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_WEB_SCHEMA_VERSION,
            "target_id": self.target_id,
            "version": self.version,
            "description": self.description,
            "endpoint_url": self.endpoint_url,
            "query_parameter": self.query_parameter,
            "allowed_redirect_hosts": list(self.allowed_redirect_hosts),
            "allowed_content_types": list(self.allowed_content_types),
            "max_response_bytes": self.max_response_bytes,
            "timeout_seconds": self.timeout_seconds,
            "max_redirects": self.max_redirects,
            **({} if self.user_agent is None else {"user_agent": self.user_agent}),
            **({} if not self.fixed_query else {"fixed_query": [list(pair) for pair in self.fixed_query]}),
        }


class ReviewedWebTargetCatalog:
    """Immutable target ID catalog; model arguments can never supply a URL."""

    def __init__(self, targets: Sequence[ReviewedWebTarget]) -> None:
        normalized = tuple(targets)
        if not normalized or len(normalized) > MAX_MEDIATED_WEB_TARGETS:
            raise ValueError("web target catalog size is outside its supported bound")
        if any(not isinstance(target, ReviewedWebTarget) for target in normalized):
            raise TypeError("web target catalog contains an invalid target")
        ids = [target.target_id for target in normalized]
        if len(ids) != len(set(ids)):
            raise ValueError("web target catalog contains duplicate target IDs")
        self.targets = tuple(sorted(normalized, key=lambda target: target.target_id))
        self._by_id = MappingProxyType(
            {target.target_id: target for target in self.targets}
        )
        self.catalog_sha256 = hashlib.sha256(
            _canonical_json(
                {
                    "schema_version": MEDIATED_WEB_SCHEMA_VERSION,
                    "targets": [target.as_dict() for target in self.targets],
                }
            )
        ).hexdigest()

    def resolve(self, target_id: str) -> ReviewedWebTarget:
        target = self._by_id.get(_identifier(target_id, "target_id"))
        if target is None:
            raise MediatedWebRequestError("web target ID is not reviewed")
        return target

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_WEB_SCHEMA_VERSION,
            "catalog_sha256": self.catalog_sha256,
            "targets": [target.as_dict() for target in self.targets],
            "arbitrary_url_allowed": False,
            "ambient_discovery": False,
        }


@dataclass(frozen=True)
class MediatedWebTransportResponse:
    status_code: int
    final_url: str
    content_type: str
    body: bytes
    redirect_count: int
    resolved_addresses: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            isinstance(self.status_code, bool)
            or not isinstance(self.status_code, int)
            or not 100 <= self.status_code <= 599
        ):
            raise ValueError("web response status is invalid")
        if not isinstance(self.final_url, str) or not self.final_url:
            raise ValueError("web response final_url is invalid")
        if (
            not isinstance(self.content_type, str)
            or self.content_type != self.content_type.casefold()
            or _CONTENT_TYPE.fullmatch(self.content_type) is None
        ):
            raise ValueError("web response content_type is invalid")
        if not isinstance(self.body, bytes):
            raise TypeError("web response body must be bytes")
        if (
            isinstance(self.redirect_count, bool)
            or not isinstance(self.redirect_count, int)
            or not 0 <= self.redirect_count <= MAX_MEDIATED_WEB_REDIRECTS
        ):
            raise ValueError("web response redirect_count is invalid")
        if (
            not isinstance(self.resolved_addresses, tuple)
            or not self.resolved_addresses
            or len(self.resolved_addresses) > MAX_MEDIATED_WEB_REDIRECTS + 1
        ):
            raise ValueError("web response resolved_addresses is invalid")
        object.__setattr__(
            self,
            "resolved_addresses",
            tuple(_public_address(item) for item in self.resolved_addresses),
        )


class MediatedWebTransport(Protocol):
    def fetch(
        self,
        target: ReviewedWebTarget,
        url: str,
        *,
        cancellation: Any = None,
    ) -> MediatedWebTransportResponse: ...


class _PinnedHttpsConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        address: str | Sequence[str],
        *,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host, port=443, timeout=timeout, context=context)
        if isinstance(address, str):
            self._pinned_addresses = (address,)
        else:
            self._pinned_addresses = tuple(address)
        self.connected_address: str | None = None

    def connect(self) -> None:
        last_error: OSError | None = None
        for candidate in self._pinned_addresses:
            try:
                raw = socket.create_connection(
                    (candidate, 443),
                    self.timeout,
                    self.source_address,
                )
            except OSError as error:
                last_error = error
                continue
            try:
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
            except BaseException:
                raw.close()
                raise
            self.connected_address = candidate
            return
        if last_error is None:
            raise OSError("web host has no validated address")
        raise last_error


class PinnedHttpsWebTransport:
    """One-attempt HTTPS transport pinned to a prevalidated public DNS result."""

    def __init__(
        self,
        *,
        resolver: Callable[[str, int], Sequence[str]] | None = None,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        if resolver is not None and not callable(resolver):
            raise TypeError("resolver must be callable or null")
        if ssl_context is not None and not isinstance(ssl_context, ssl.SSLContext):
            raise TypeError("ssl_context must be an SSLContext or null")
        self.resolver = resolver or self._system_resolver
        self.ssl_context = ssl_context or ssl.create_default_context()

    @staticmethod
    def _system_resolver(host: str, port: int) -> tuple[str, ...]:
        return tuple(
            str(item[4][0]).split("%", 1)[0]
            for item in socket.getaddrinfo(
                host,
                port,
                type=socket.SOCK_STREAM,
                proto=socket.IPPROTO_TCP,
            )
        )

    def _resolve_addresses(self, host: str) -> tuple[str, ...]:
        raw = self.resolver(host, 443)
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or not raw:
            raise MediatedWebRequestError("web resolver returned no address")
        # Preserve OS resolver order (which ranks reachable address families
        # first, e.g. IPv4 ahead of IPv6 on IPv4-only networks).
        addresses = tuple(dict.fromkeys(_public_address(item) for item in raw))
        if len(addresses) > 16:
            raise MediatedWebRequestError("web resolver answer exceeds its bound")
        return addresses

    def _resolve(self, host: str) -> str:
        return self._resolve_addresses(host)[0]

    @staticmethod
    def _cancelled(cancellation: Any) -> bool:
        return cancellation is not None and cancellation.is_set()

    def fetch(
        self,
        target: ReviewedWebTarget,
        url: str,
        *,
        cancellation: Any = None,
    ) -> MediatedWebTransportResponse:
        current = _validate_https_url(
            url,
            allowed_hosts=target.allowed_redirect_hosts,
        )
        resolved: list[str] = []
        redirect_count = 0
        deadline = time.monotonic() + float(target.timeout_seconds)
        while True:
            if self._cancelled(cancellation):
                raise MediatedWebRequestCancelled("web request was cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MediatedWebRequestError("bounded HTTPS request timed out")
            parsed = urlsplit(current)
            host = parsed.hostname or ""
            connection: _PinnedHttpsConnection | None = None
            try:
                addresses = self._resolve_addresses(host)
                connection = _PinnedHttpsConnection(
                    host,
                    addresses,
                    timeout=remaining,
                    context=self.ssl_context,
                )
                resource = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
                connection.request(
                    "GET",
                    resource,
                    headers={
                        "Accept": ", ".join(target.allowed_content_types),
                        "Accept-Encoding": "identity",
                        "Connection": "close",
                        "User-Agent": target.user_agent or DEFAULT_MEDIATED_WEB_USER_AGENT,
                    },
                )
                resolved.append(
                    getattr(connection, "connected_address", None) or addresses[0]
                )
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise MediatedWebRequestError("bounded HTTPS request timed out")
                sock = getattr(connection, "sock", None)
                if sock is not None:
                    sock.settimeout(remaining)
                response = connection.getresponse()
                if response.status in _REDIRECT_STATUSES:
                    location = response.getheader("Location")
                    if not location:
                        raise MediatedWebRequestError(
                            "web redirect omitted its destination"
                        )
                    redirect_count += 1
                    if redirect_count > target.max_redirects:
                        raise MediatedWebRequestError(
                            "web redirect count exceeded its target bound"
                        )
                    current = _validate_https_url(
                        urljoin(current, location),
                        allowed_hosts=target.allowed_redirect_hosts,
                    )
                    continue
                if response.status != 200:
                    raise MediatedWebHttpStatusError(response.status)
                content_encoding = response.getheader("Content-Encoding")
                if content_encoding not in {None, "", "identity"}:
                    raise MediatedWebRequestError(
                        "web response content encoding is unsupported"
                    )
                media_type = (
                    (response.getheader("Content-Type") or "")
                    .split(";", 1)[0]
                    .strip()
                    .casefold()
                )
                if media_type not in target.allowed_content_types:
                    raise MediatedWebRequestError(
                        "web response content type is outside its target contract"
                    )
                length_header = response.getheader("Content-Length")
                if length_header is not None:
                    try:
                        declared_length = int(length_header)
                    except ValueError as error:
                        raise MediatedWebRequestError(
                            "web response Content-Length is invalid"
                        ) from error
                    if not 0 <= declared_length <= target.max_response_bytes:
                        raise MediatedWebRequestError(
                            "web response Content-Length exceeds its target bound"
                        )
                chunks: list[bytes] = []
                body_bytes = 0
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise MediatedWebRequestError("bounded HTTPS request timed out")
                    if connection.sock is not None:
                        connection.sock.settimeout(remaining)
                    chunk = response.read(MEDIATED_WEB_READ_CHUNK_BYTES)
                    if not chunk:
                        break
                    if self._cancelled(cancellation):
                        raise MediatedWebRequestCancelled("web request was cancelled")
                    body_bytes += len(chunk)
                    if body_bytes > target.max_response_bytes:
                        raise MediatedWebRequestError(
                            "web response body exceeds its target bound"
                        )
                    chunks.append(chunk)
                if (
                    length_header is not None
                    and not response.chunked
                    and body_bytes != declared_length
                ):
                    raise MediatedWebRequestError(
                        "web response body does not match Content-Length"
                    )
                return MediatedWebTransportResponse(
                    200,
                    current,
                    media_type,
                    b"".join(chunks),
                    redirect_count,
                    tuple(resolved),
                )
            except (MediatedWebRequestError, MediatedWebRequestCancelled):
                raise
            except (
                OSError,
                TimeoutError,
                ssl.SSLError,
                http.client.HTTPException,
            ) as error:
                note_failure("web_request.fetch_failed",
                             "The reviewed web request could not be completed; the fetch failed.",
                             component="mediated_web_requests",
                             error=error, code="https_request_failed",
                             correlation={"target_id": getattr(target, "target_id", None)})
                raise MediatedWebRequestError("bounded HTTPS request failed") from error
            finally:
                if connection is not None:
                    connection.close()


class MediatedWebRequestRunner:
    """Validate, attribute, execute, and close one exact reviewed web target."""

    def __init__(
        self,
        broker: GlobalResourceBroker,
        target_catalog: ReviewedWebTargetCatalog,
        transport: MediatedWebTransport,
        *,
        operation_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        if not isinstance(target_catalog, ReviewedWebTargetCatalog):
            raise TypeError("target_catalog must be a ReviewedWebTargetCatalog")
        if not callable(getattr(transport, "fetch", None)):
            raise TypeError("transport must implement the mediated web contract")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        self.broker = broker
        self.target_catalog = target_catalog
        self.transport = transport
        self.operation_log = operation_log
        self.clock_ns = clock_ns
        self.configuration_sha256 = hashlib.sha256(
            _canonical_json(
                {
                    "schema_version": MEDIATED_WEB_SCHEMA_VERSION,
                    "target_catalog_sha256": target_catalog.catalog_sha256,
                    "request_method": "GET",
                    "arbitrary_url_allowed": False,
                    "cookies_allowed": False,
                    "credentials_allowed": False,
                    "proxy_from_environment_allowed": False,
                    "retry_count": 0,
                    "public_address_required": True,
                    "dns_result_pinned": True,
                }
            )
        ).hexdigest()

    def binding(self) -> MediatedBackendToolBinding:
        target_ids = [target.target_id for target in self.target_catalog.targets]
        definition = MediatedToolDefinition(
            tool_id="web.fetch",
            version=MEDIATED_WEB_BACKEND_VERSION,
            description=(
                "Fetch one reviewed HTTPS target ID with one bounded, approved, "
                "H2-attributed request. Arbitrary URLs are not accepted."
            ),
            category="web",
            effect="external_effect",
            required_authorities=("tool.invoke", "web.request"),
            required_skill_ids=("web.research",),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "target_id": {"type": "string", "enum": target_ids},
                    "query": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_MEDIATED_WEB_QUERY_CHARS,
                    },
                },
                "required": ["target_id"],
            },
            approval_required=True,
            max_result_bytes=64 * 1024,
            implementation_sha256=self.configuration_sha256,
        )
        return MediatedBackendToolBinding(
            backend_id="backend.web.bounded-https",
            backend_family="web",
            backend_version=MEDIATED_WEB_BACKEND_VERSION,
            backend_configuration_sha256=self.configuration_sha256,
            definition=definition,
            handler=self,
        )

    @staticmethod
    def _cancelled(context: MediatedToolContext) -> bool:
        return context.cancellation is not None and context.cancellation.is_set()

    def _emit(
        self,
        context: MediatedToolContext,
        *,
        event_type: str,
        message: str,
        outcome: str,
        details: Mapping[str, Any],
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="mediated_web_request",
            message=message,
            correlation={
                "operation_id": context.operation_id,
                "workload_id": context.workload_id,
                "invocation_id": context.invocation_id,
                "lease_id": context.lease_id,
            },
            details={
                "configuration_sha256": self.configuration_sha256,
                "target_catalog_sha256": self.target_catalog.catalog_sha256,
                **dict(details),
            },
            outcome=outcome,
            durable=True,
        )

    def _active_receipt(self, context: MediatedToolContext, *, now_ns: int):
        self.broker.recover_expired(now_ns=now_ns)
        view = self.broker.lease_view(context.lease_id)
        receipt = view.receipt
        request = receipt.request
        if (
            view.status != "active"
            or receipt.fencing_token != context.fencing_token
            or request.operation_id != context.operation_id
            or request.workload_id != context.workload_id
        ):
            raise MediatedWebRequestError(
                "web request does not own the exact active H2 lease"
            )
        if (
            request.requested.network_receive_bytes_per_second < 1
            or request.requested.network_send_bytes_per_second < 1
        ):
            raise MediatedWebRequestError(
                "web request requires H2 network receive and send capacity"
            )
        return receipt

    def __call__(
        self,
        context: MediatedToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if self._cancelled(context):
            raise MediatedWebRequestCancelled("web request was cancelled before start")
        target = self.target_catalog.resolve(arguments["target_id"])
        query = arguments.get("query")
        if query is not None and target.query_parameter is None:
            raise MediatedWebRequestError("selected web target does not accept a query")
        url = target.endpoint_url
        parameters = ([] if query is None else [(target.query_parameter, query)]) + list(target.fixed_query)
        if parameters:
            url = f"{url}?{urlencode(parameters)}"
        if len(url) > 4096:
            raise MediatedWebRequestError(
                "encoded web request URL exceeds the 4096-character limit"
            )

        started_at_ns = max(int(self.clock_ns()), 1)
        receipt = self._active_receipt(context, now_ns=started_at_ns)
        required_until_ns = started_at_ns + math.ceil(
            target.timeout_seconds * 1_000_000_000
        )
        if receipt.expires_at_ns <= required_until_ns:
            raise MediatedWebRequestError(
                "H2 lease does not cover the reviewed web target timeout"
            )
        activity_id = (
            "web-request-"
            + hashlib.sha256(
                (
                    context.invocation_id + self.configuration_sha256 + target.target_id
                ).encode("utf-8")
            ).hexdigest()[:48]
        )
        activity_bound = False
        primary_error: BaseException | None = None
        response: MediatedWebTransportResponse | None = None
        self._emit(
            context,
            event_type="harness.web_request.started",
            message="Started one exact reviewed web request.",
            outcome="started",
            details={
                "target_id": target.target_id,
                "target_version": target.version,
                "query_present": query is not None,
                "query_sha256": (
                    None
                    if query is None
                    else hashlib.sha256(query.encode("utf-8")).hexdigest()
                ),
                "activity_id": activity_id,
            },
        )
        try:
            self.broker.bind_activity(
                receipt,
                activity_kind="provider_request",
                activity_id=activity_id,
                now_ns=started_at_ns,
            )
            activity_bound = True
            response = self.transport.fetch(
                target,
                url,
                cancellation=context.cancellation,
            )
            if not isinstance(response, MediatedWebTransportResponse):
                raise TypeError("web transport result violates its typed contract")
            if self._cancelled(context):
                raise MediatedWebRequestCancelled("web request was cancelled")
            completed_at_ns = max(int(self.clock_ns()), started_at_ns)
            self._active_receipt(context, now_ns=completed_at_ns)
            final_url = _validate_https_url(
                response.final_url,
                allowed_hosts=target.allowed_redirect_hosts,
            )
            if response.status_code != 200:
                raise MediatedWebRequestError("web transport result is not HTTP 200")
            if response.redirect_count > target.max_redirects:
                raise MediatedWebRequestError(
                    "web transport exceeded the reviewed redirect bound"
                )
            if response.content_type not in target.allowed_content_types:
                raise MediatedWebRequestError(
                    "web transport returned an unreviewed content type"
                )
            if len(response.body) > target.max_response_bytes:
                raise MediatedWebRequestError(
                    "web transport returned an oversized response"
                )
            try:
                content = response.body.decode("utf-8")
            except UnicodeDecodeError as error:
                raise MediatedWebRequestError(
                    "web response is not strict UTF-8 text"
                ) from error
            body_sha256 = hashlib.sha256(response.body).hexdigest()
            parsed_final = urlsplit(final_url)
            result = {
                "schema_version": MEDIATED_WEB_SCHEMA_VERSION,
                "target_id": target.target_id,
                "target_version": target.version,
                "target_catalog_sha256": self.target_catalog.catalog_sha256,
                "configuration_sha256": self.configuration_sha256,
                "status_code": response.status_code,
                "content_type": response.content_type,
                "content": content,
                "body_bytes": len(response.body),
                "body_sha256": body_sha256,
                "final_origin": f"https://{parsed_final.hostname}",
                "redirect_count": response.redirect_count,
                "resolved_addresses": list(response.resolved_addresses),
                "activity_id": activity_id,
                "lease_id": receipt.lease_id,
                "fencing_token": receipt.fencing_token,
                "arbitrary_url_used": False,
                "ambient_discovery_used": False,
                "environment_proxy_used": False,
                "retry_count": 0,
            }
        except BaseException as error:
            primary_error = error
        finally:
            cleanup_error: BaseException | None = None
            if activity_bound:
                try:
                    self.broker.confirm_activity_stopped(
                        lease_id=receipt.lease_id,
                        fencing_token=receipt.fencing_token,
                        owner_instance_id=receipt.request.owner_instance_id,
                        operation_id=receipt.request.operation_id,
                        activity_kind="provider_request",
                        activity_id=activity_id,
                        now_ns=max(int(self.clock_ns()), started_at_ns),
                        reason=(
                            "web_request_completed"
                            if primary_error is None
                            else "web_request_failed"
                        ),
                    )
                except BaseException as error:
                    note_failure("web_request.cleanup_failed",
                                 "The web request's activity could not be closed with the resource broker; the request ends with an error.",
                                 component="mediated_web_requests",
                                 error=error, code="activity_stop_unconfirmed", kind="resource",
                                 correlation={"target_id": getattr(target, "target_id", None)})
                    cleanup_error = error
            if cleanup_error is not None:
                if primary_error is not None and hasattr(primary_error, "add_note"):
                    primary_error.add_note(
                        "web activity cleanup also failed: "
                        f"{type(cleanup_error).__name__}"
                    )
                else:
                    primary_error = MediatedWebRequestError(
                        "web request ended but H2 activity cleanup is incomplete"
                    )

        if primary_error is not None:
            self._emit(
                context,
                event_type="harness.web_request.failed",
                message="Exact reviewed web request failed.",
                outcome="failed",
                level="ERROR",
                details={
                    "target_id": target.target_id,
                    "activity_id": activity_id,
                    "exception_type": type(primary_error).__name__,
                },
            )
            raise primary_error
        if response is None:
            raise MediatedWebRequestError("web request has no terminal response")
        self._emit(
            context,
            event_type="harness.web_request.completed",
            message="Completed one exact reviewed web request.",
            outcome="completed",
            details={
                "target_id": target.target_id,
                "activity_id": activity_id,
                "body_bytes": result["body_bytes"],
                "body_sha256": result["body_sha256"],
                "redirect_count": result["redirect_count"],
            },
        )
        return result


__all__ = [
    "MAX_MEDIATED_WEB_QUERY_CHARS",
    "MAX_MEDIATED_WEB_REDIRECTS",
    "MAX_MEDIATED_WEB_RESPONSE_BYTES",
    "MAX_MEDIATED_WEB_TARGETS",
    "MAX_MEDIATED_WEB_TIMEOUT_SECONDS",
    "MEDIATED_WEB_BACKEND_VERSION",
    "MEDIATED_WEB_SCHEMA_VERSION",
    "MediatedWebRequestCancelled",
    "MediatedWebRequestError",
    "MediatedWebRequestRunner",
    "MediatedWebTransport",
    "MediatedWebTransportResponse",
    "PinnedHttpsWebTransport",
    "ReviewedWebTarget",
    "ReviewedWebTargetCatalog",
]
