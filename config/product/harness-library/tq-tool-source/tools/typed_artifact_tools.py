"""Agent-facing, read-only adapters for TQ's typed artifact compiler.

These aliases deliberately follow the existing profile categories: fleet for
TQ configuration, browser for browser plans, and apps for Canvas manifests.
They compile only; the normal fleet/browser/Canvas tools remain the sole
mutation gateways.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from agent.agent_tools import register_tool
from tq_coding.typed_artifacts import ArtifactCompilerError, ArtifactDomain, compile_artifact, preview_artifact


def _object(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ArtifactCompilerError(
            f"{field} must be an object returned by live schema discovery"
        )
    return value


def _compile(domain: ArtifactDomain, document: Any, schema: Any) -> str:
    try:
        artifact = compile_artifact(domain, _object(document, "document"), _object(schema, "schema"))
    except ArtifactCompilerError as exc:
        return json.dumps({"ok": False, "error": str(exc), "domain": domain.value})
    result = {
        "ok": True,
        "artifact": artifact.to_dict(),
        "execution": "caller_gateway_required",
        "published": False,
    }
    if domain is ArtifactDomain.CANVAS_MANIFEST:
        result["canvas_opened"] = False
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


def _preview(domain: ArtifactDomain, document: Any, schema: Any, previous: Any = None) -> str:
    try:
        prior = None if previous is None else _object(previous, "previous")
        result = preview_artifact(
            domain,
            _object(document, "document"),
            _object(schema, "schema"),
            previous=prior,
        )
    except ArtifactCompilerError as exc:
        return json.dumps({"ok": False, "error": str(exc), "domain": domain.value})
    return json.dumps({
        "ok": True,
        "preview": result.to_dict(),
        "execution": "caller_gateway_required",
    }, ensure_ascii=False, separators=(",", ":"))


@register_tool(
    "tq_config_compile",
    "Compile a discovered TQ model/fleet/preset schema into canonical validated payload. Never executes a load or changes configuration.",
    category="fleet",
)
def tq_config_compile(document: dict, schema: dict) -> str:
    return _compile(ArtifactDomain.TQ_CONFIG, document, schema)


@register_tool(
    "tq_config_preview",
    "Preview a canonical TQ configuration change against the current payload. Pass the result to the existing approved fleet gateway only after review.",
    category="fleet",
)
def tq_config_preview(document: dict, schema: dict, previous: dict = None) -> str:
    return _preview(ArtifactDomain.TQ_CONFIG, document, schema, previous)


@register_tool(
    "browser_plan_compile",
    "Compile a discovered browser action/extraction schema into a canonical plan. This tool never navigates or clicks.",
    category="browser",
)
def browser_plan_compile(document: dict, schema: dict) -> str:
    return _compile(ArtifactDomain.BROWSER_PLAN, document, schema)


@register_tool(
    "browser_plan_preview",
    "Preview a browser plan against current page/action state without executing browser actions.",
    category="browser",
)
def browser_plan_preview(document: dict, schema: dict, previous: dict = None) -> str:
    return _preview(ArtifactDomain.BROWSER_PLAN, document, schema, previous)


@register_tool(
    "canvas_manifest_compile",
    "Compile a discovered Canvas artifact/display manifest into canonical validated payload. The returned digest identifies the payload only; it is not a stored, published, or opened Canvas artifact. An authorized Canvas gateway is required to display it.",
    category="apps",
)
def canvas_manifest_compile(document: dict, schema: dict) -> str:
    return _compile(ArtifactDomain.CANVAS_MANIFEST, document, schema)


@register_tool(
    "canvas_manifest_preview",
    "Preview a Canvas artifact/display manifest change without publishing or opening it.",
    category="apps",
)
def canvas_manifest_preview(document: dict, schema: dict, previous: dict = None) -> str:
    return _preview(ArtifactDomain.CANVAS_MANIFEST, document, schema, previous)


__all__ = [
    "browser_plan_compile",
    "browser_plan_preview",
    "canvas_manifest_compile",
    "canvas_manifest_preview",
    "tq_config_compile",
    "tq_config_preview",
]
