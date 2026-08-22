"""Small, protocol-neutral contracts for injected HTTP adapters."""

from __future__ import annotations

from typing import Any, Mapping, Protocol


class HttpResponse(Protocol):
    """The response surface required by discovery adapters."""

    status_code: int

    def json(self) -> Any: ...


class GetTransport(Protocol):
    """An injectable GET-only transport; it has no mutating operation."""

    def get(self, url: str) -> HttpResponse: ...


JsonObject = Mapping[str, Any]

__all__ = ["GetTransport", "HttpResponse", "JsonObject"]
