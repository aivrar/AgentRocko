"""Validated domain-controller dispatch above the immutable route registry."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .registry import ROUTES, RouteMatch


Controller = Callable[[Any, Mapping[str, str]], None]


@dataclass(frozen=True)
class ControllerRegistration:
    controller: str
    callback: Controller


def handler_method(name: str, *parameters: str) -> Controller:
    """Adapt a compatibility handler method to an explicit controller entry."""
    if not name.startswith("_handle_"):
        raise ValueError(f"controller handler must be private and explicit: {name}")

    def invoke(handler: Any, values: Mapping[str, str]) -> None:
        method = getattr(handler, name, None)
        if not callable(method):
            raise RuntimeError(f"HTTP handler is missing controller method {name}")
        method(*(values[parameter] for parameter in parameters))

    invoke.__name__ = f"controller_{name.removeprefix('_handle_')}"
    return invoke


class ControllerRegistry:
    """Controller callbacks keyed by generated route-controller identity."""

    def __init__(self):
        self._controllers: dict[str, ControllerRegistration] = {}

    @property
    def controllers(self) -> Mapping[str, ControllerRegistration]:
        return MappingProxyType(self._controllers)

    def register_many(self, domain: str, controllers: Mapping[str, Controller]) -> None:
        known = {
            route.controller
            for route in ROUTES
            if route.domain == domain
        }
        for controller, callback in controllers.items():
            if controller not in known:
                raise RuntimeError(
                    f"controller is not in generated {domain} routes: {controller}"
                )
            if controller in self._controllers:
                raise RuntimeError(f"duplicate controller registration: {controller}")
            if not callable(callback):
                raise TypeError(f"controller callback is not callable: {controller}")
            self._controllers[controller] = ControllerRegistration(
                controller=controller,
                callback=callback,
            )

    def dispatch(self, match: RouteMatch, handler: Any) -> bool:
        registration = self._controllers.get(match.controller)
        if registration is None:
            return False
        registration.callback(handler, match.parameters)
        return True

    def validate(self) -> dict[str, Any]:
        expected = {
            route.controller
            for route in ROUTES
            if route.domain in {"project", "render"}
            or (route.domain == "ai" and route.path.startswith("/api/ai/orchestrator/"))
        }
        actual = set(self._controllers)
        missing = sorted(expected - actual)
        unexpected = sorted(actual - expected)
        return {
            "ok": not missing and not unexpected,
            "registered": len(actual),
            "expected": len(expected),
            "missing": missing,
            "unexpected": unexpected,
        }
