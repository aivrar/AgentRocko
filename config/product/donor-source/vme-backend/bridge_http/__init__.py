"""Explicit HTTP route registry and domain-router boundary."""
from .registry import (
    RouteDefinition,
    RouteMatch,
    domain_routers,
    match_route,
    route_inventory_payload,
    route_registry_metrics,
    validate_registry,
)
from .domains import CONTROLLERS


def dispatch_route(match: RouteMatch, handler) -> bool:
    """Dispatch an extracted domain route, or return false for legacy domains."""
    return CONTROLLERS.dispatch(match, handler)


def validate_controller_registry() -> dict:
    return CONTROLLERS.validate()

__all__ = [
    "RouteDefinition",
    "RouteMatch",
    "domain_routers",
    "dispatch_route",
    "match_route",
    "route_inventory_payload",
    "route_registry_metrics",
    "validate_registry",
    "validate_controller_registry",
]
