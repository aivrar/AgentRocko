"""Extracted HTTP domain-controller registrations."""
from __future__ import annotations

from ..controller_registry import ControllerRegistry
from .orchestrator import register as register_orchestrator
from .project import register as register_project
from .render import register as register_render


def build_controller_registry() -> ControllerRegistry:
    registry = ControllerRegistry()
    register_project(registry)
    register_render(registry)
    register_orchestrator(registry)
    validation = registry.validate()
    if not validation["ok"]:
        raise RuntimeError(f"incomplete domain controller registry: {validation}")
    return registry


CONTROLLERS = build_controller_registry()
