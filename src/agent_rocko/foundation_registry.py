"""Compatibility names for the superseded F0 registry API.

The active configuration is the Agent Rocko product manifest. Historical F0
donor inventory lives under ``config/migration`` and is never selected by these
defaults.
"""

from __future__ import annotations

from typing import Any

from .product_registry import (
    DEFAULT_PRODUCT_MANIFEST_PATH,
    ProductManifestValidationError,
    ValidationIssue,
    load_product_manifest,
    validate_product_manifest,
)


DEFAULT_REGISTRY_PATH = DEFAULT_PRODUCT_MANIFEST_PATH
FoundationRegistryValidationError = ProductManifestValidationError


def load_foundation_registry(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Compatibility alias loading the active Agent Rocko product manifest."""

    return load_product_manifest(*args, **kwargs)


def load_registry(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Compatibility alias loading the active Agent Rocko product manifest."""

    return load_product_manifest(*args, **kwargs)


def validate_registry(value: Any) -> tuple[ValidationIssue, ...]:
    """Compatibility alias validating the active Agent Rocko product manifest."""

    return validate_product_manifest(value)


__all__ = [
    "DEFAULT_REGISTRY_PATH",
    "FoundationRegistryValidationError",
    "ValidationIssue",
    "load_foundation_registry",
    "load_registry",
    "validate_registry",
]
