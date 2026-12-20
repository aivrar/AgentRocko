"""Pure, bounded parameterization of reusable Comfy API workflows.

The authority in this module has no persistence or runtime effects.  It binds
one integrity-verified catalog projection, resolves every requested target
before copying the graph, applies scalar widget changes to the copy, and then
revalidates the complete API workflow.  Submission and catalog mutation remain
separate explicit application-service actions.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from .comfy_api import MAX_COMFY_WORKFLOW_BYTES, validate_comfy_api_workflow


COMFY_WORKFLOW_MATERIALIZATION_SCHEMA_VERSION = 1
MAX_COMFY_WORKFLOW_PARAMETER_BINDINGS = 128
MAX_COMFY_WORKFLOW_PARAMETER_VALUE_BYTES = 16 * 1024
MAX_COMFY_WORKFLOW_MATERIALIZATION_RESPONSE_BYTES = (
    MAX_COMFY_WORKFLOW_BYTES - (64 * 1024)
)

_WORKFLOW_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_NODE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

_FIXED_ALIASES: Mapping[str, tuple[str, str]] = {
    "batch_size": ("EmptyLatentImage", "batch_size"),
    "cfg": ("KSampler", "cfg"),
    "height": ("EmptyLatentImage", "height"),
    "prompt": ("CLIPTextEncode", "text"),
    "sampler_name": ("KSampler", "sampler_name"),
    "scheduler": ("KSampler", "scheduler"),
    "seed": ("KSampler", "seed"),
    "steps": ("KSampler", "steps"),
    "width": ("EmptyLatentImage", "width"),
}
COMFY_WORKFLOW_FIXED_ALIASES = tuple(sorted(_FIXED_ALIASES))


class ComfyWorkflowParameterError(ValueError):
    """A parameter request is malformed or cannot resolve exactly."""


class ComfyWorkflowParameterConflict(ComfyWorkflowParameterError):
    """The caller's exact catalog source identity is stale."""


class ComfyWorkflowParameterCancelled(ComfyWorkflowParameterError):
    """Materialization stopped cooperatively without producing an effect."""


def _canonical_bytes(value: Any, *, maximum: int, label: str) -> bytes:
    def plain(current: Any) -> Any:
        if isinstance(current, Mapping):
            return {str(key): plain(item) for key, item in current.items()}
        if isinstance(current, Sequence) and not isinstance(
            current, (str, bytes, bytearray)
        ):
            return [plain(item) for item in current]
        return current

    try:
        encoded = json.dumps(
            plain(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ComfyWorkflowParameterError(f"{label} must be finite JSON") from exc
    if not encoded or len(encoded) > maximum:
        raise ComfyWorkflowParameterError(f"{label} exceeds its byte limit")
    return encoded


def _bounded_text(value: Any, field: str, *, maximum: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
        or _CONTROL.search(value) is not None
    ):
        raise ComfyWorkflowParameterError(f"{field} is invalid")
    return value


def _positive_integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ComfyWorkflowParameterError(f"{field} must be a positive integer")
    return value


def _check_cancel(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise ComfyWorkflowParameterCancelled("workflow materialization was cancelled")


def _scalar_kind(value: Any, *, field: str, check_size: bool = True) -> str:
    if value is None:
        kind = "null"
    elif isinstance(value, bool):
        kind = "boolean"
    elif isinstance(value, int):
        kind = "integer"
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ComfyWorkflowParameterError(f"{field} must be finite")
        kind = "number"
    elif isinstance(value, str):
        kind = "string"
    else:
        raise ComfyWorkflowParameterError(f"{field} must be a JSON scalar")
    if check_size:
        _canonical_bytes(
            value,
            maximum=MAX_COMFY_WORKFLOW_PARAMETER_VALUE_BYTES,
            label=field,
        )
    return kind


def _is_graph_edge(value: Any) -> bool:
    return (
        isinstance(value, Sequence)
        and not isinstance(value, (str, bytes, bytearray))
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def _compatible_scalar(
    existing: Any, replacement: Any, *, field: str, allow_fractional: bool
) -> str:
    if _is_graph_edge(existing):
        raise ComfyWorkflowParameterError(
            f"{field} is a graph edge and cannot be parameterized"
        )
    existing_kind = _scalar_kind(existing, field=f"{field} existing value", check_size=False)
    replacement_kind = _scalar_kind(replacement, field=f"{field} value")
    if allow_fractional and existing_kind == "integer":
        existing_kind = "number"
    compatible = existing_kind == replacement_kind or (
        existing_kind == "number" and replacement_kind == "integer"
    )
    if not compatible:
        raise ComfyWorkflowParameterError(
            f"{field} value kind differs from the existing scalar"
        )
    return replacement_kind


def _selector_text(value: Any, field: str) -> str:
    return _bounded_text(value, field, maximum=256)


def _node_input(
    workflow: Mapping[str, Any], node_id: str, input_name: str
) -> tuple[Mapping[str, Any], Any]:
    node = workflow.get(node_id)
    if not isinstance(node, Mapping):
        raise ComfyWorkflowParameterError("parameter selector node was not found")
    inputs = node.get("inputs")
    if not isinstance(inputs, Mapping) or input_name not in inputs:
        raise ComfyWorkflowParameterError(
            "parameter selector input does not exist on its node"
        )
    return node, inputs[input_name]


def _resolve_selector(
    workflow: Mapping[str, Any], selector: Mapping[str, Any]
) -> tuple[str, str, dict[str, str], Any]:
    kind = selector.get("kind")
    if kind == "node_input":
        if set(selector) != {"kind", "node_id", "input"}:
            raise ComfyWorkflowParameterError(
                "node_input selector fields are invalid"
            )
        node_id = selector.get("node_id")
        if not isinstance(node_id, str) or _NODE_ID.fullmatch(node_id) is None:
            raise ComfyWorkflowParameterError("selector node_id is invalid")
        input_name = _selector_text(selector.get("input"), "selector input")
        _node, existing = _node_input(workflow, node_id, input_name)
        normalized = {"kind": kind, "node_id": node_id, "input": input_name}
        return node_id, input_name, normalized, existing

    if kind == "title_input":
        if set(selector) != {"kind", "title", "input"}:
            raise ComfyWorkflowParameterError(
                "title_input selector fields are invalid"
            )
        title = _selector_text(selector.get("title"), "selector title")
        input_name = _selector_text(selector.get("input"), "selector input")
        matches: list[str] = []
        for node_id, node in workflow.items():
            if not isinstance(node, Mapping):
                continue
            metadata = node.get("_meta")
            if isinstance(metadata, Mapping) and metadata.get("title") == title:
                matches.append(node_id)
        if not matches:
            raise ComfyWorkflowParameterError("parameter selector title was not found")
        if len(matches) != 1:
            raise ComfyWorkflowParameterError("parameter selector title is ambiguous")
        node_id = matches[0]
        _node, existing = _node_input(workflow, node_id, input_name)
        normalized = {"kind": kind, "title": title, "input": input_name}
        return node_id, input_name, normalized, existing

    if kind == "alias":
        if set(selector) != {"kind", "alias"}:
            raise ComfyWorkflowParameterError("alias selector fields are invalid")
        alias = _selector_text(selector.get("alias"), "selector alias")
        target = _FIXED_ALIASES.get(alias)
        if target is None:
            raise ComfyWorkflowParameterError("parameter selector alias is unsupported")
        class_type, input_name = target
        matches: list[str] = []
        for node_id, node in workflow.items():
            if not isinstance(node, Mapping) or node.get("class_type") != class_type:
                continue
            inputs = node.get("inputs")
            if isinstance(inputs, Mapping) and input_name in inputs:
                matches.append(node_id)
        if not matches:
            raise ComfyWorkflowParameterError("parameter selector alias was not found")
        if len(matches) != 1:
            raise ComfyWorkflowParameterError("parameter selector alias is ambiguous")
        node_id = matches[0]
        _node, existing = _node_input(workflow, node_id, input_name)
        normalized = {"kind": kind, "alias": alias}
        return node_id, input_name, normalized, existing

    raise ComfyWorkflowParameterError("parameter selector kind is unsupported")


def _resolve_bindings(
    workflow: Mapping[str, Any],
    bindings: Sequence[Mapping[str, Any]],
    *,
    cancel_check: Callable[[], bool] | None,
) -> list[dict[str, Any]]:
    if (
        isinstance(bindings, (str, bytes, bytearray))
        or not isinstance(bindings, Sequence)
        or not 1 <= len(bindings) <= MAX_COMFY_WORKFLOW_PARAMETER_BINDINGS
    ):
        raise ComfyWorkflowParameterError(
            "bindings must be a bounded non-empty array"
        )
    resolved: list[dict[str, Any]] = []
    targets: set[tuple[str, str]] = set()
    for index, binding in enumerate(bindings):
        _check_cancel(cancel_check)
        if not isinstance(binding, Mapping) or set(binding) != {"selector", "value"}:
            raise ComfyWorkflowParameterError(
                f"bindings[{index}] fields are invalid"
            )
        selector = binding.get("selector")
        if not isinstance(selector, Mapping):
            raise ComfyWorkflowParameterError(
                f"bindings[{index}].selector must be an object"
            )
        node_id, input_name, normalized_selector, existing = _resolve_selector(
            workflow, selector
        )
        target = (node_id, input_name)
        if target in targets:
            raise ComfyWorkflowParameterError(
                "multiple bindings resolve to the same node input"
            )
        value = binding.get("value")
        value_kind = _compatible_scalar(
            existing,
            value,
            field=f"bindings[{index}]",
            allow_fractional=(
                input_name in {"cfg", "denoise"}
                and workflow[node_id]["class_type"] == "KSampler"
            ),
        )
        targets.add(target)
        resolved.append(
            {
                "selector": normalized_selector,
                "node_id": node_id,
                "input": input_name,
                "value_kind": value_kind,
                "value": value,
            }
        )
    resolved.sort(key=lambda item: (item["node_id"], item["input"]))
    return resolved


def _source_identity(
    source: Mapping[str, Any],
    *,
    workflow_id: str,
    expected_revision: int,
    expected_change_token: str,
) -> tuple[dict[str, Any], Mapping[str, Any]]:
    if not isinstance(source, Mapping):
        raise TypeError("catalog source must be an object")
    if _WORKFLOW_ID.fullmatch(workflow_id) is None:
        raise ComfyWorkflowParameterError("workflow_id is invalid")
    revision = _positive_integer(source.get("revision"), "source revision")
    expected_revision = _positive_integer(expected_revision, "expected_revision")
    change_token = source.get("change_token")
    if not isinstance(change_token, str) or _SHA256.fullmatch(change_token) is None:
        raise ComfyWorkflowParameterError("source change_token is invalid")
    if (
        not isinstance(expected_change_token, str)
        or _SHA256.fullmatch(expected_change_token) is None
    ):
        raise ComfyWorkflowParameterError("expected_change_token is invalid")
    if source.get("workflow_id") != workflow_id:
        raise ComfyWorkflowParameterConflict("catalog workflow identity changed")
    if revision != expected_revision or change_token != expected_change_token:
        raise ComfyWorkflowParameterConflict(
            "catalog workflow revision or change token changed"
        )
    if source.get("deleted") is not False:
        raise ComfyWorkflowParameterConflict("catalog workflow is not active")
    workflow = source.get("workflow")
    if not isinstance(workflow, Mapping):
        raise ComfyWorkflowParameterError("catalog source omitted its workflow graph")
    analysis = validate_comfy_api_workflow(workflow)
    source_analysis = source.get("analysis")
    if not isinstance(source_analysis, Mapping):
        raise ComfyWorkflowParameterError("catalog source analysis is invalid")
    workflow_sha256 = source_analysis.get("workflow_sha256")
    if (
        not isinstance(workflow_sha256, str)
        or _SHA256.fullmatch(workflow_sha256) is None
        or analysis.workflow_sha256 != workflow_sha256
        or source_analysis.get("size_bytes") != analysis.size_bytes
        or source_analysis.get("node_count") != analysis.node_count
    ):
        raise ComfyWorkflowParameterConflict("catalog workflow analysis changed")
    artifact_id = source.get("workflow_artifact_id")
    if artifact_id != "sha256:" + workflow_sha256:
        raise ComfyWorkflowParameterConflict("catalog workflow artifact identity changed")
    owner_id = _bounded_text(source.get("owner_id"), "source owner_id", maximum=256)
    generation = _bounded_text(
        source.get("generation"), "source generation", maximum=256
    )
    return (
        {
            "workflow_id": workflow_id,
            "owner_id": owner_id,
            "revision": revision,
            "generation": generation,
            "change_token": change_token,
            "workflow_artifact_id": artifact_id,
            "workflow_sha256": workflow_sha256,
        },
        workflow,
    )


def materialize_comfy_catalog_workflow(
    source: Mapping[str, Any],
    *,
    workflow_id: str,
    expected_revision: int,
    expected_change_token: str,
    bindings: Sequence[Mapping[str, Any]],
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Return one deterministic, validated graph without any product effect."""

    if cancel_check is not None and not callable(cancel_check):
        raise TypeError("cancel_check must be callable or null")
    _check_cancel(cancel_check)
    source_identity, workflow = _source_identity(
        source,
        workflow_id=workflow_id,
        expected_revision=expected_revision,
        expected_change_token=expected_change_token,
    )
    resolved = _resolve_bindings(workflow, bindings, cancel_check=cancel_check)
    _check_cancel(cancel_check)

    materialized = copy.deepcopy(dict(workflow))
    _check_cancel(cancel_check)
    for binding in resolved:
        _check_cancel(cancel_check)
        node = materialized[binding["node_id"]]
        node["inputs"][binding["input"]] = binding["value"]
    _check_cancel(cancel_check)
    analysis = validate_comfy_api_workflow(materialized)
    analysis_projection = {**analysis.as_dict(), "loads_weights": False}
    materialization_identity = {
        "schema_version": COMFY_WORKFLOW_MATERIALIZATION_SCHEMA_VERSION,
        "source": source_identity,
        "resolved_bindings": resolved,
        "workflow_sha256": analysis.workflow_sha256,
    }
    materialization_sha256 = hashlib.sha256(
        _canonical_bytes(
            materialization_identity,
            maximum=MAX_COMFY_WORKFLOW_MATERIALIZATION_RESPONSE_BYTES,
            label="materialization identity",
        )
    ).hexdigest()
    result = {
        "schema_version": COMFY_WORKFLOW_MATERIALIZATION_SCHEMA_VERSION,
        "status": "materialized",
        "source": source_identity,
        "materialization_sha256": materialization_sha256,
        "resolved_bindings": resolved,
        "workflow": materialized,
        "analysis": analysis_projection,
        "static_valid": analysis.valid,
        "live_readiness": "unknown",
        "effects": {
            "submitted": False,
            "catalog_mutated": False,
            "artifact_written": False,
            "recovery_intent_written": False,
            "process_started": False,
            "weights_loaded": False,
            "network_used": False,
            "h1_lease_acquired": False,
            "h2_lease_acquired": False,
        },
    }
    _check_cancel(cancel_check)
    _canonical_bytes(
        result,
        maximum=MAX_COMFY_WORKFLOW_MATERIALIZATION_RESPONSE_BYTES,
        label="workflow materialization response",
    )
    _check_cancel(cancel_check)
    return result


__all__ = [
    "COMFY_WORKFLOW_FIXED_ALIASES",
    "COMFY_WORKFLOW_MATERIALIZATION_SCHEMA_VERSION",
    "MAX_COMFY_WORKFLOW_MATERIALIZATION_RESPONSE_BYTES",
    "MAX_COMFY_WORKFLOW_PARAMETER_BINDINGS",
    "MAX_COMFY_WORKFLOW_PARAMETER_VALUE_BYTES",
    "ComfyWorkflowParameterCancelled",
    "ComfyWorkflowParameterConflict",
    "ComfyWorkflowParameterError",
    "materialize_comfy_catalog_workflow",
]
