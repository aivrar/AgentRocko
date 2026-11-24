"""Small explicit SDK for adding vetted connector adapters.

There is intentionally no directory auto-discovery: importing arbitrary code
from a connector folder would turn account setup into a code-execution path.
Built-ins or reviewed plugins call ``register_connector_provider`` directly.
"""
from __future__ import annotations

import re
import threading
from collections.abc import Callable
from typing import Any

from .core import ConnectorError, ConnectorManifest

_PROVIDER_ID = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_LOCK = threading.Lock()
_FACTORIES: dict[str, Callable[[], Any]] = {}


def register_connector_provider(provider: str, factory: Callable[[], Any]) -> None:
    provider = str(provider or "")
    if not _PROVIDER_ID.fullmatch(provider):
        raise ConnectorError("Connector provider IDs must be lowercase identifiers")
    if not callable(factory):
        raise ConnectorError("Connector provider factory must be callable")
    instance = factory()
    manifest = getattr(instance, "manifest", None)
    if not isinstance(manifest, ConnectorManifest) or manifest.provider != provider:
        raise ConnectorError("Connector adapter manifest does not match its provider ID")
    if not manifest.api_hosts or not manifest.token_hosts:
        raise ConnectorError("Connector adapters must declare API and token host allowlists")
    with _LOCK:
        if provider in _FACTORIES:
            raise ConnectorError(f"Connector provider is already registered: {provider}")
        _FACTORIES[provider] = factory


def registered_connector_factories() -> dict[str, Callable[[], Any]]:
    with _LOCK:
        return dict(_FACTORIES)

