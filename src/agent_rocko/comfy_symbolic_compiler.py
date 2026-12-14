"""Deterministic symbolic-plan compiler for AR-owned ComfyUI workflows.

Language models and remote clients describe readable nodes and named sockets.
This module alone assigns transport IDs and validates the plan against the
selected private ComfyUI instance's live ``/object_info`` contract.  It is a
pure compiler: it performs no network, filesystem, process, or model work.
"""

from __future__ import annotations

from .comfy_input_media import COMFY_INPUT_NODES

import json
import math
import re
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from typing import Any


MAX_COMFY_SYMBOLIC_PLAN_BYTES = 8 * 1024 * 1024
MAX_COMFY_SYMBOLIC_NODES = 4096
MAX_COMFY_SYMBOLIC_CONNECTIONS = 16_384
MAX_COMFY_LIVE_NODE_TYPES = 50_000

_SYMBOLIC_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_PRIMITIVE_TYPES = frozenset({"STRING", "INT", "FLOAT", "BOOLEAN", "COMBO"})
_DYNAMIC_COMBO = "COMFY_DYNAMICCOMBO_V3"
_AUTOGROW = "COMFY_AUTOGROW_V3"


class ComfyPlanCompilationError(ValueError):
    """A symbolic plan does not satisfy the selected live node contract."""

    def __init__(
        self,
        message: str,
        *,
        errors: Sequence[str] = (),
        warnings: Sequence[str] = (),
    ) -> None:
        super().__init__(message)
        self.errors = tuple(str(item) for item in errors)
        self.warnings = tuple(str(item) for item in warnings)

    def as_dict(self) -> dict[str, Any]:
        return {
            "message": str(self),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


def _bounded_clone(value: Any, field: str) -> Any:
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
        raise ComfyPlanCompilationError(f"{field} must contain finite JSON") from exc
    if not encoded or len(encoded) > MAX_COMFY_SYMBOLIC_PLAN_BYTES:
        raise ComfyPlanCompilationError(f"{field} exceeds its byte limit")
    return json.loads(encoded)


def _spec_parts(spec: Any) -> tuple[Any, dict[str, Any]]:
    if isinstance(spec, Sequence) and not isinstance(spec, (str, bytes, bytearray)):
        if not spec:
            return None, {}
        config = spec[1] if len(spec) > 1 and isinstance(spec[1], Mapping) else {}
        return spec[0], dict(config)
    return spec, {}


def _is_socket(declared: Any) -> bool:
    if isinstance(declared, Sequence) and not isinstance(
        declared, (str, bytes, bytearray)
    ):
        return False
    value = str(declared or "")
    return bool(value and value not in _PRIMITIVE_TYPES)


def _type_tokens(value: Any) -> set[str]:
    tokens = {item.strip() for item in str(value or "").split(",") if item.strip()}
    if any(item.startswith("COMFY_MATCHTYPE") for item in tokens):
        return {"ANY"}
    return tokens


def _expanded_input_groups(
    schema: Mapping[str, Any],
    live_values: Mapping[str, Any] | None = None,
    live_names: set[str] | None = None,
) -> dict[str, tuple[str, Any]]:
    """Expand Comfy v3 dynamic inputs into prompt-API field names."""

    values = dict(live_values or {})
    names = set(live_names or set()) | set(values)
    result: dict[str, tuple[str, Any]] = {}

    def add(
        raw_groups: Mapping[str, Any],
        prefix: str = "",
        explicit_order: Mapping[str, Any] | None = None,
    ) -> None:
        for group in ("required", "optional"):
            members = (
                raw_groups.get(group)
                if isinstance(raw_groups.get(group), Mapping)
                else {}
            )
            declared_order = (
                explicit_order.get(group)
                if isinstance(explicit_order, Mapping)
                and isinstance(explicit_order.get(group), Sequence)
                and not isinstance(explicit_order.get(group), str)
                else ()
            )
            ordered_names = [str(item) for item in declared_order if str(item) in members]
            ordered_names.extend(str(item) for item in members if str(item) not in ordered_names)
            for raw_name in ordered_names:
                spec = members[raw_name]
                name = f"{prefix}.{raw_name}" if prefix else str(raw_name)
                declared, config = _spec_parts(spec)
                kind = str(declared or "")
                if kind == _DYNAMIC_COMBO:
                    options = (
                        config.get("options")
                        if isinstance(config.get("options"), Sequence)
                        else ()
                    )
                    rows = [item for item in options if isinstance(item, Mapping)]
                    keys = [item.get("key") for item in rows if item.get("key") is not None]
                    result[name] = (group, (keys, {}))
                    selected = values.get(name)
                    selected_row = next(
                        (item for item in rows if item.get("key") == selected), None
                    )
                    if isinstance(selected_row, Mapping) and isinstance(
                        selected_row.get("inputs"), Mapping
                    ):
                        add(selected_row["inputs"], name)
                    continue
                if kind == _AUTOGROW:
                    template = (
                        config.get("template")
                        if isinstance(config.get("template"), Mapping)
                        else {}
                    )
                    template_inputs = (
                        template.get("input")
                        if isinstance(template.get("input"), Mapping)
                        else {}
                    )
                    allowed = (
                        [str(item) for item in template.get("names", ())]
                        if isinstance(template.get("names"), Sequence)
                        and not isinstance(template.get("names"), str)
                        else []
                    )
                    prefix_text = str(template.get("prefix") or "")
                    maximum = int(template.get("max") or 0)
                    minimum = int(template.get("min") or 0)
                    template_spec = None
                    for child_group in ("required", "optional"):
                        child_members = template_inputs.get(child_group)
                        if isinstance(child_members, Mapping) and child_members:
                            template_spec = next(iter(child_members.values()))
                            break
                    if template_spec is None:
                        continue
                    candidates = {
                        item.split(".", 1)[1]
                        for item in names
                        if item.startswith(name + ".") and "." in item
                    }
                    if group == "required" or candidates:
                        required = allowed[:minimum] if allowed else [
                            f"{prefix_text}{index}" for index in range(min(minimum, maximum))
                        ]
                        candidates.update(required)
                    for child in sorted(candidates):
                        valid = child in allowed
                        if not valid and prefix_text and child.startswith(prefix_text):
                            suffix = child[len(prefix_text) :]
                            valid = suffix.isdigit() and int(suffix) < maximum
                        if not valid:
                            continue
                        index = allowed.index(child) if child in allowed else int(
                            child[len(prefix_text) :]
                        )
                        child_group = "required" if index < minimum else "optional"
                        result[f"{name}.{child}"] = (child_group, template_spec)
                    continue
                result[name] = (group, spec)

    raw = schema.get("input") if isinstance(schema.get("input"), Mapping) else {}
    order = schema.get("input_order") if isinstance(schema.get("input_order"), Mapping) else None
    add(raw, explicit_order=order)
    return result


def _validate_scalar(
    node_key: str,
    name: str,
    value: Any,
    declared: Any,
    config: Mapping[str, Any],
    errors: list[str],
    *,
    class_type: str | None = None,
) -> None:
    # Library IDs are placeholders for AR-owned staging, not native filenames.
    # Only known loader fields accept them; submission verifies an exact binding.
    loader = COMFY_INPUT_NODES.get(class_type)
    image_reference = (loader is not None and name == loader[0]
                       and isinstance(value, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", value))
    image_scalar = (declared in ("STRING", "COMBO")
                    or isinstance(declared, Sequence) and not isinstance(declared, (str, bytes, bytearray)))
    if image_reference and image_scalar:
        return
    label = f"{node_key}.{name}"
    if isinstance(declared, Sequence) and not isinstance(
        declared, (str, bytes, bytearray)
    ):
        choices = list(declared)
        if not choices and config.get("image_upload") and isinstance(value, str) and value:
            return
        if value not in choices:
            errors.append(f"{label} must be one of {choices!r}; got {value!r}")
        return
    kind = str(declared or "")
    valid = True
    if kind == "STRING":
        valid = isinstance(value, str)
    elif kind == "INT":
        valid = isinstance(value, int) and not isinstance(value, bool)
    elif kind == "FLOAT":
        valid = isinstance(value, (int, float)) and not isinstance(value, bool)
    elif kind == "BOOLEAN":
        valid = isinstance(value, bool)
    elif kind == "COMBO":
        valid = isinstance(value, (str, int, float, bool))
        options = config.get("options")
        if valid and isinstance(options, Sequence) and options and value not in options:
            errors.append(f"{label} must be one of {list(options)!r}; got {value!r}")
            return
    if isinstance(value, float) and not math.isfinite(value):
        valid = False
    if not valid:
        errors.append(f"{label} must be {kind}; got {type(value).__name__}")
        return
    if kind in {"INT", "FLOAT"}:
        minimum = config.get("min")
        maximum = config.get("max")
        if isinstance(minimum, (int, float)) and value < minimum:
            errors.append(f"{label} must be >= {minimum}; got {value}")
        if isinstance(maximum, (int, float)) and value > maximum:
            errors.append(f"{label} must be <= {maximum}; got {value}")


def _output_index(schema: Mapping[str, Any], selector: str) -> tuple[int, str] | None:
    outputs = list(schema.get("output") or ())
    names = list(schema.get("output_name") or ())
    text = str(selector or "").strip()
    if text.isdigit():
        index = int(text)
        return (index, str(outputs[index])) if 0 <= index < len(outputs) else None
    for index, name in enumerate(names):
        if str(name).casefold() == text.casefold() and index < len(outputs):
            return index, str(outputs[index])
    matches = [
        (index, str(output))
        for index, output in enumerate(outputs)
        if str(output).casefold() == text.casefold()
    ]
    return matches[0] if len(matches) == 1 else None


def _endpoint(value: Any, field: str) -> tuple[str, str]:
    raw = str(value or "").strip()
    if "." not in raw:
        raise ValueError(f"{field} must use symbolic_node.socket")
    node, socket = raw.split(".", 1)
    if not node or not socket:
        raise ValueError(f"{field} must use symbolic_node.socket")
    return node, socket


def compile_comfy_symbolic_plan(
    plan: Mapping[str, Any], schemas: Mapping[str, Any]
) -> dict[str, Any]:
    """Compile and validate one symbolic plan against live Comfy schemas."""

    value = _bounded_clone(plan, "plan")
    schema_value = schemas
    if not isinstance(value, dict) or not isinstance(schema_value, Mapping) or not schema_value:
        raise ComfyPlanCompilationError("plan and live ComfyUI schema must be objects")
    if len(schema_value) > MAX_COMFY_LIVE_NODE_TYPES:
        raise ComfyPlanCompilationError("live ComfyUI schema exceeds its node-type limit")
    raw_nodes = value.get("nodes")
    raw_connections = value.get("connections", [])
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise ComfyPlanCompilationError("plan.nodes must be a non-empty array")
    if len(raw_nodes) > MAX_COMFY_SYMBOLIC_NODES:
        raise ComfyPlanCompilationError("plan exceeds its node limit")
    if not isinstance(raw_connections, list):
        raise ComfyPlanCompilationError("plan.connections must be an array")
    if len(raw_connections) > MAX_COMFY_SYMBOLIC_CONNECTIONS:
        raise ComfyPlanCompilationError("plan exceeds its connection limit")

    errors: list[str] = []
    warnings: list[str] = []
    defaults: list[dict[str, Any]] = []
    nodes: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for index, raw in enumerate(raw_nodes):
        if not isinstance(raw, dict):
            errors.append(f"nodes[{index}] must be an object")
            continue
        key = str(raw.get("key") or "").strip()
        class_type = str(raw.get("class") or raw.get("class_type") or "").strip()
        if _SYMBOLIC_KEY.fullmatch(key) is None:
            errors.append(f"nodes[{index}].key must be a bounded symbolic name")
            continue
        if key in nodes:
            errors.append(f"duplicate symbolic node key: {key}")
            continue
        params = raw.get("params", {})
        if not isinstance(params, dict):
            errors.append(f"{key}.params must be an object")
            params = {}
        schema = schema_value.get(class_type)
        if not isinstance(schema, dict):
            errors.append(f"{key} references unavailable live class {class_type!r}")
            continue
        nodes[key] = {
            "id": str(len(order) + 1),
            "class_type": class_type,
            "params": params,
            "schema": schema,
        }
        order.append(key)

    incoming: dict[tuple[str, str], tuple[str, int, str]] = {}
    adjacency: dict[str, set[str]] = defaultdict(set)
    for index, raw in enumerate(raw_connections):
        if not isinstance(raw, dict):
            errors.append(f"connections[{index}] must be an object")
            continue
        try:
            source_key, source_socket = _endpoint(raw.get("from"), "connection.from")
            target_key, target_socket = _endpoint(raw.get("to"), "connection.to")
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if source_key not in nodes or target_key not in nodes:
            missing = source_key if source_key not in nodes else target_key
            errors.append(f"connection node {missing!r} does not exist")
            continue
        target_inputs = _expanded_input_groups(
            nodes[target_key]["schema"], nodes[target_key]["params"], {target_socket}
        )
        if target_socket not in target_inputs:
            errors.append(f"{target_key}.{target_socket} is not a live input")
            continue
        declared, _config = _spec_parts(target_inputs[target_socket][1])
        output = _output_index(nodes[source_key]["schema"], source_socket)
        if output is None:
            errors.append(f"{source_key}.{source_socket} is not one unambiguous live output")
            continue
        output_index, output_type = output
        input_types = _type_tokens(declared)
        output_types = _type_tokens(output_type)
        if (
            not input_types.intersection({"*", "ANY"})
            and not output_types.intersection({"*", "ANY"})
            and not input_types.intersection(output_types)
        ):
            errors.append(
                f"type mismatch: {source_key}.{source_socket} produces {output_type}, "
                f"but {target_key}.{target_socket} accepts {declared}"
            )
            continue
        target = (target_key, target_socket)
        if target in incoming:
            errors.append(f"duplicate connection ownership for {target_key}.{target_socket}")
            continue
        incoming[target] = (source_key, output_index, output_type)
        adjacency[source_key].add(target_key)

    workflow: dict[str, Any] = {}
    for key in order:
        node = nodes[key]
        connected = {name for target_key, name in incoming if target_key == key}
        schema_inputs = _expanded_input_groups(node["schema"], node["params"], connected)
        supplied = node["params"]
        for name in sorted(set(supplied) - set(schema_inputs)):
            errors.append(f"{key}.{name} is not a live input parameter")
        compiled_inputs: dict[str, Any] = {}
        for name, (group, spec) in schema_inputs.items():
            declared, config = _spec_parts(spec)
            connection = incoming.get((key, name))
            if connection is not None:
                source_key, output_index, _output_type = connection
                compiled_inputs[name] = [nodes[source_key]["id"], output_index]
                if name in supplied:
                    errors.append(f"{key}.{name} has both a parameter and a connection")
                continue
            if name in supplied:
                if _is_socket(declared):
                    errors.append(f"{key}.{name} requires a connection, not a scalar value")
                    continue
                _validate_scalar(key, name, supplied[name], declared, config, errors,
                                 class_type=node["class_type"])
                compiled_inputs[name] = supplied[name]
                continue
            if "default" in config and not _is_socket(declared):
                compiled_inputs[name] = config["default"]
                defaults.append({"node": key, "input": name, "value": config["default"]})
                continue
            if group == "required":
                requirement = "connection" if _is_socket(declared) else "parameter"
                errors.append(f"missing required {requirement}: {key}.{name}")
        workflow[node["id"]] = {
            "class_type": node["class_type"],
            "inputs": compiled_inputs,
        }

    indegree = {key: 0 for key in order}
    for source, targets in adjacency.items():
        for target in targets:
            if source in indegree and target in indegree:
                indegree[target] += 1
    queue = deque(key for key in order if indegree[key] == 0)
    visited: list[str] = []
    while queue:
        key = queue.popleft()
        visited.append(key)
        for target in adjacency.get(key, set()):
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if len(visited) != len(order):
        errors.append("workflow contains a connection cycle")

    output_keys = [key for key in order if bool(nodes[key]["schema"].get("output_node"))]
    if not output_keys:
        errors.append("workflow has no live output node")
    else:
        reverse: dict[str, set[str]] = defaultdict(set)
        for source, targets in adjacency.items():
            for target in targets:
                reverse[target].add(source)
        reachable = set(output_keys)
        pending = list(output_keys)
        while pending:
            target = pending.pop()
            for source in reverse.get(target, set()):
                if source not in reachable:
                    reachable.add(source)
                    pending.append(source)
        unused = [key for key in order if key not in reachable]
        if unused:
            warnings.append("nodes do not contribute to an output: " + ", ".join(unused))

    if errors:
        raise ComfyPlanCompilationError(
            "ComfyUI symbolic plan compilation failed",
            errors=errors,
            warnings=warnings,
        )
    return {
        "workflow": workflow,
        "report": {
            "schema_version": 1,
            "node_count": len(workflow),
            "connection_count": len(incoming),
            "output_nodes": output_keys,
            "id_map": {key: nodes[key]["id"] for key in order},
            "defaults_applied": defaults,
            "warnings": warnings,
            "schema_source": "live:/object_info",
            "loads_weights": False,
            "executes_workflow": False,
        },
    }


__all__ = [
    "MAX_COMFY_SYMBOLIC_CONNECTIONS",
    "MAX_COMFY_LIVE_NODE_TYPES",
    "MAX_COMFY_SYMBOLIC_NODES",
    "MAX_COMFY_SYMBOLIC_PLAN_BYTES",
    "ComfyPlanCompilationError",
    "compile_comfy_symbolic_plan",
]
