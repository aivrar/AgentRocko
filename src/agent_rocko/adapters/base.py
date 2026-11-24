"""Small, protocol-neutral contracts for injected HTTP adapters."""

from __future__ import annotations

from typing import Any, Mapping, Protocol


class HttpResponse(Protocol):
    """The response surface required by discovery adapters."""

    status_code: int

    def json(self) -> Any: ...


class GetTransport(Protocol):
    """An injectable GET-only transport; it has no mutating operation."""

    def get(self, url: str, *, timeout: float) -> HttpResponse: ...


class BinaryHttpResponse(Protocol):
    """The response surface required by binary GET adapters."""

    status_code: int
    headers: Mapping[str, str]
    content: bytes


class BinaryGetTransport(Protocol):
    """A transport that enforces bounds before buffering a binary body."""

    def get(
        self, url: str, *, max_bytes: int, timeout: float
    ) -> BinaryHttpResponse: ...


JsonObject = Mapping[str, Any]

__all__ = [
    "BinaryGetTransport",
    "BinaryHttpResponse",
    "GetTransport",
    "HttpResponse",
    "JsonObject",
]
