"""Versioned method/path matching shared by request handling and OpenAPI."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = ROOT / "contracts" / "generated" / "http_routes.v1.json"
ALLOWED_METHODS = frozenset({"GET", "POST"})
ALLOWED_DOMAINS = frozenset({
    "ai",
    "audio",
    "beats",
    "gpu",
    "media",
    "models",
    "project",
    "render",
    "storage",
    "system",
    "tools",
    "tts",
})


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _route_digest(identities: list[str]) -> str:
    return hashlib.sha256(_stable_json(identities).encode("utf-8")).hexdigest()


def _compile_template(template: str) -> tuple[re.Pattern[str], tuple[str, ...]]:
    names: list[str] = []
    cursor = 0
    parts = ["^"]
    for match in re.finditer(r"\{([A-Za-z][A-Za-z0-9_]*)\}", template):
        parts.append(re.escape(template[cursor:match.start()]))
        name = match.group(1)
        if name in names:
            raise RuntimeError(f"duplicate route parameter {name}: {template}")
        names.append(name)
        matcher = ".+" if name in {"path", "tool_name"} else "[^/]+"
        parts.append(f"(?P<{name}>{matcher})")
        cursor = match.end()
    parts.append(re.escape(template[cursor:]))
    parts.append("$")
    return re.compile("".join(parts)), tuple(names)


@dataclass(frozen=True)
class RouteDefinition:
    method: str
    path: str
    domain: str
    controller: str
    pattern: re.Pattern[str]
    parameters: tuple[str, ...]

    @property
    def identity(self) -> str:
        return f"{self.method} {self.path}"


@dataclass(frozen=True)
class RouteMatch:
    definition: RouteDefinition
    parameters: MappingProxyType

    @property
    def method(self) -> str:
        return self.definition.method

    @property
    def path(self) -> str:
        return self.definition.path

    @property
    def domain(self) -> str:
        return self.definition.domain

    @property
    def controller(self) -> str:
        return self.definition.controller


class DomainRouter:
    """One domain's immutable route/controller registrations."""

    def __init__(self, domain: str, routes: list[RouteDefinition]):
        self.domain = domain
        self.routes = tuple(sorted(
            routes,
            key=lambda route: (
                route.method,
                route.path.count("{"),
                -len(route.path),
                route.path,
            ),
        ))

    def match(self, method: str, path: str) -> RouteMatch | None:
        for route in self.routes:
            if route.method != method:
                continue
            matched = route.pattern.fullmatch(path)
            if matched:
                params = {
                    name: unquote(value)
                    for name, value in matched.groupdict().items()
                }
                return RouteMatch(route, MappingProxyType(params))
        return None


def _load_contract() -> tuple[dict[str, Any], tuple[RouteDefinition, ...]]:
    payload = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    if payload.get("schema") != "vme.http-route-registry" or payload.get("version") != 1:
        raise RuntimeError(f"unsupported HTTP route contract: {CONTRACT_PATH}")
    definitions: list[RouteDefinition] = []
    seen: set[tuple[str, str]] = set()
    for raw in payload.get("routes") or []:
        method = str(raw.get("method") or "").upper()
        path = str(raw.get("path") or "")
        domain = str(raw.get("domain") or "")
        controller = str(raw.get("controller") or "")
        if method not in ALLOWED_METHODS:
            raise RuntimeError(f"invalid route method: {method} {path}")
        if not path.startswith(("/api/", "/exports/", "/media/", "/src/")) \
                and path not in {"/", "/index.html", "/style.css"}:
            raise RuntimeError(f"route is outside the editor HTTP surface: {method} {path}")
        if domain not in ALLOWED_DOMAINS or not controller.startswith(f"{domain}."):
            raise RuntimeError(f"invalid route domain/controller: {method} {path}")
        identity = (method, path)
        if identity in seen:
            raise RuntimeError(f"duplicate route registration: {method} {path}")
        seen.add(identity)
        pattern, parameters = _compile_template(path)
        definitions.append(RouteDefinition(
            method=method,
            path=path,
            domain=domain,
            controller=controller,
            pattern=pattern,
            parameters=parameters,
        ))
    identities = sorted(route.identity for route in definitions)
    if payload.get("source_route_sha256") != _route_digest(identities):
        raise RuntimeError("HTTP route registry digest does not match its route set")
    return payload, tuple(definitions)


CONTRACT, ROUTES = _load_contract()
_DOMAIN_ROUTERS = {
    domain: DomainRouter(domain, [route for route in ROUTES if route.domain == domain])
    for domain in sorted(ALLOWED_DOMAINS)
}
domain_routers = MappingProxyType(_DOMAIN_ROUTERS)


def match_route(method: str, path: str) -> RouteMatch | None:
    method = str(method or "").upper()
    path = str(path or "")
    # Static paths are checked before parameterized paths inside each domain.
    # Domains are disjoint at the first API segment; checking all twelve keeps
    # the registry simple and remains bounded by the generated route contract.
    for router in domain_routers.values():
        matched = router.match(method, path)
        if matched:
            return matched
    return None


def route_inventory_payload() -> dict[str, Any]:
    routes = [
        {
            "method": route.method,
            "path": route.path,
            "domain": route.domain,
            "controller": route.controller,
        }
        for route in sorted(ROUTES, key=lambda item: (item.path, item.method))
    ]
    return {
        "schema": "vme.route-inventory",
        "version": 2,
        "route_count": len(routes),
        "source_route_sha256": CONTRACT["source_route_sha256"],
        "routes": routes,
    }


def route_registry_metrics() -> dict[str, Any]:
    return {
        "routes": len(ROUTES),
        "domains": {
            name: len(router.routes)
            for name, router in domain_routers.items()
        },
    }


def validate_registry() -> dict[str, Any]:
    identities = sorted(route.identity for route in ROUTES)
    failures = []
    for route in ROUTES:
        sample = route.path
        for parameter in route.parameters:
            sample = sample.replace(
                f"{{{parameter}}}",
                "sample/name" if parameter in {"path", "tool_name"} else "sample",
            )
        matched = match_route(route.method, sample)
        expected_shape = re.sub(r"\{[^}]+\}", "{}", route.path)
        actual_shape = re.sub(r"\{[^}]+\}", "{}", matched.path) if matched else ""
        if not matched or actual_shape != expected_shape:
            failures.append(route.identity)
    return {
        "ok": not failures,
        "route_count": len(identities),
        "route_sha256": _route_digest(identities),
        "failures": failures,
    }
