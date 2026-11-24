"""Resolve the canonical Agent Rocko product source tree."""

from __future__ import annotations

import os
from pathlib import Path


DEFAULT_INSTALLED_SOURCE_ROOT = Path("/usr/local/share/agent-rocko/source")
_SOURCE_MARKERS = (
    Path("config/product/agent-rocko.json"),
    Path("src/agent_rocko"),
)


def _validated_source_root(value: str | Path, label: str) -> Path:
    lexical = Path(os.path.abspath(os.fspath(value)))
    try:
        resolved = lexical.resolve(strict=True)
    except OSError as exc:
        raise ValueError(f"{label} must name the Agent Rocko source tree") from exc
    if lexical != resolved or not resolved.is_dir():
        raise ValueError(f"{label} must name a real canonical directory")
    if any(not (resolved / marker).exists() for marker in _SOURCE_MARKERS):
        raise ValueError(f"{label} does not contain the Agent Rocko source tree")
    return resolved


def resolve_product_source_root() -> Path:
    """Resolve explicit source configuration, then the installed/source default."""

    for name in ("AR_SOURCE_ROOT", "AR_INSTALLED_SOURCE"):
        configured = os.environ.get(name)
        if configured is None:
            continue
        if not configured.strip():
            raise ValueError(f"{name} must not be empty")
        return _validated_source_root(configured, name)

    source_checkout = Path(__file__).resolve().parents[2]
    for candidate, label in (
        (DEFAULT_INSTALLED_SOURCE_ROOT, "installed Agent Rocko source root"),
        (source_checkout, "Agent Rocko source checkout"),
    ):
        try:
            return _validated_source_root(candidate, label)
        except ValueError:
            continue
    raise ValueError(
        "Agent Rocko source root is unavailable; set AR_SOURCE_ROOT explicitly"
    )


__all__ = ["DEFAULT_INSTALLED_SOURCE_ROOT", "resolve_product_source_root"]
