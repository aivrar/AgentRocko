"""Deterministic compiler from a symbolic ComfyUI plan to API graph JSON."""
from __future__ import annotations

import json
import re
import urllib.parse
from collections import defaultdict, deque
from typing import Any

from agent.agent_errors import CODE_BLOCKED, CODE_UPSTREAM, CODE_VALIDATION, ToolError
from agent.agent_tools import register_tool
from tools.comfyui_tools import (
    _call,
    _instance_id,
    _object,
    _response_data,
    _template_selector,
    comfyui_workflow,
)


_PRIMITIVE_TYPES = {"STRING", "INT", "FLOAT", "BOOLEAN", "COMBO"}
_DYNAMIC_COMBO = "COMFY_DYNAMICCOMBO_V3"
_AUTOGROW = "COMFY_AUTOGROW_V3"
_GENERIC_PARAMETER_NAMES = {"input", "value", "value_1", "value_2", "value_3", "value_4", "value_5"}


def _plan_object(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(str(raw or ""))
    except json.JSONDecodeError as exc:
        raise ToolError(CODE_VALIDATION, "plan_json must be valid JSON", {"error": str(exc)}) from exc
    if not isinstance(value, dict):
        raise ToolError(CODE_VALIDATION, "plan_json must decode to an object")
    return value


def _input_groups(schema: dict[str, Any]) -> dict[str, tuple[str, Any]]:
    raw = schema.get("input") if isinstance(schema.get("input"), dict) else {}
    input_order = schema.get("input_order") if isinstance(schema.get("input_order"), dict) else {}
    result: dict[str, tuple[str, Any]] = {}
    for group in ("required", "optional"):
        values = raw.get(group) if isinstance(raw.get(group), dict) else {}
        declared_order = input_order.get(group) if isinstance(input_order.get(group), list) else []
        ordered_names = [str(name) for name in declared_order if str(name) in values]
        ordered_names.extend(str(name) for name in values if str(name) not in ordered_names)
        for name in ordered_names:
            spec = values[name]
            result[str(name)] = (group, spec)
    return result


def _expanded_input_groups(
    schema: dict[str, Any],
    live_values: dict[str, Any] | None = None,
    live_names: set[str] | None = None,
) -> dict[str, tuple[str, Any]]:
    """Expand Comfy v3 dynamic inputs into their prompt-API field names.

    ``object_info`` intentionally reports only the dynamic container.  The
    prompt API, however, receives flattened names such as
    ``resize_type.width`` and ``values.a``.  Comfy expands these from the
    selected container value and the names present in the prompt.  Mirror
    that contract so UI templates can be compiled without model-authored JSON.
    """
    values = live_values or {}
    names = set(live_names or set()) | set(values)
    result: dict[str, tuple[str, Any]] = {}

    def add(
        raw_groups: dict[str, Any], prefix: str = "",
        explicit_order: dict[str, Any] | None = None,
    ) -> None:
        for group in ("required", "optional"):
            members = raw_groups.get(group) if isinstance(raw_groups.get(group), dict) else {}
            group_order = (
                explicit_order.get(group)
                if isinstance(explicit_order, dict) and isinstance(explicit_order.get(group), list)
                else []
            )
            ordered_names = [str(item) for item in group_order if str(item) in members]
            ordered_names.extend(str(item) for item in members if str(item) not in ordered_names)
            for raw_name in ordered_names:
                spec = members[raw_name]
                name = f"{prefix}.{raw_name}" if prefix else str(raw_name)
                declared, config = _spec_parts(spec)
                kind = str(declared or "")
                if kind == _DYNAMIC_COMBO:
                    options = config.get("options") if isinstance(config.get("options"), list) else []
                    keys = [row.get("key") for row in options if isinstance(row, dict) and row.get("key") is not None]
                    # The container itself is a scalar selector in prompt JSON.
                    result[name] = (group, (keys, {}))
                    selected = values.get(name)
                    selected_row = next(
                        (row for row in options if isinstance(row, dict) and row.get("key") == selected),
                        None,
                    )
                    if isinstance(selected_row, dict) and isinstance(selected_row.get("inputs"), dict):
                        add(selected_row["inputs"], name)
                    continue
                if kind == _AUTOGROW:
                    template = config.get("template") if isinstance(config.get("template"), dict) else {}
                    input_groups = template.get("input") if isinstance(template.get("input"), dict) else {}
                    allowed = template.get("names") if isinstance(template.get("names"), list) else []
                    prefix_text = str(template.get("prefix") or "")
                    maximum = int(template.get("max") or 0)
                    minimum = int(template.get("min") or 0)
                    candidates = [
                        item.split(".", 1)[1] for item in names
                        if item.startswith(name + ".") and "." in item
                    ]
                    for child in sorted(set(candidates)):
                        valid = child in allowed if allowed else (
                            bool(prefix_text) and child.startswith(prefix_text)
                            and child[len(prefix_text):].isdigit()
                            and int(child[len(prefix_text):]) < maximum
                        )
                        if not valid:
                            continue
                        template_spec = None
                        for child_group_name in ("required", "optional"):
                            child_members = input_groups.get(child_group_name)
                            if isinstance(child_members, dict) and child_members:
                                template_spec = next(iter(child_members.values()))
                                break
                        if template_spec is None:
                            continue
                        child_index = allowed.index(child) if child in allowed else int(child[len(prefix_text):])
                        child_group = "required" if child_index < minimum else "optional"
                        result[f"{name}.{child}"] = (child_group, template_spec)
                    continue
                result[name] = (group, spec)

    raw = schema.get("input") if isinstance(schema.get("input"), dict) else {}
    order = schema.get("input_order") if isinstance(schema.get("input_order"), dict) else None
    add(raw, explicit_order=order)
    return result


def _spec_parts(spec: Any) -> tuple[Any, dict[str, Any]]:
    if isinstance(spec, (list, tuple)) and spec:
        declared = spec[0]
        config = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
        return declared, config
    return spec, {}


def _is_socket(declared: Any) -> bool:
    if isinstance(declared, list):
        return False
    text = str(declared or "")
    return bool(text and text not in _PRIMITIVE_TYPES)


def _type_tokens(value: Any) -> set[str]:
    tokens = {item.strip() for item in str(value or "").split(",") if item.strip()}
    if any(item.startswith("COMFY_MATCHTYPE") for item in tokens):
        return {"ANY"}
    return tokens


def _validate_scalar(node_key: str, name: str, value: Any,
                     declared: Any, config: dict[str, Any], errors: list[str]) -> None:
    label = f"{node_key}.{name}"
    if isinstance(declared, list):
        # Upload widgets are dynamic choices.  A newly started ComfyUI may
        # report an empty list until the browser or API uploads the first
        # file; the submitted relative input path is still the correct scalar.
        if (
            not declared
            and bool(config.get("image_upload"))
            and isinstance(value, str)
            and bool(value.strip())
        ):
            return
        if value not in declared:
            errors.append(f"{label} must be one of {declared!r}; got {value!r}")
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
        options = config.get("options")
        valid = isinstance(value, (str, int, float, bool))
        if valid and isinstance(options, list) and options and value not in options:
            errors.append(f"{label} must be one of {options!r}; got {value!r}")
            return
    if not valid:
        errors.append(f"{label} must be {kind}; got {type(value).__name__}")
        return
    if kind in {"INT", "FLOAT"} and isinstance(value, (int, float)):
        minimum = config.get("min")
        maximum = config.get("max")
        if isinstance(minimum, (int, float)) and value < minimum:
            errors.append(f"{label} must be >= {minimum}; got {value}")
        if isinstance(maximum, (int, float)) and value > maximum:
            errors.append(f"{label} must be <= {maximum}; got {value}")


def _output_index(schema: dict[str, Any], selector: str) -> tuple[int, str] | None:
    outputs = list(schema.get("output") or [])
    names = list(schema.get("output_name") or [])
    text = str(selector or "").strip()
    if text.isdigit():
        index = int(text)
        if 0 <= index < len(outputs):
            return index, str(outputs[index])
        return None
    for index, name in enumerate(names):
        if str(name).casefold() == text.casefold() and index < len(outputs):
            return index, str(outputs[index])
    candidates = [
        (index, str(output_type)) for index, output_type in enumerate(outputs)
        if str(output_type).casefold() == text.casefold()
    ]
    return candidates[0] if len(candidates) == 1 else None


def _parse_endpoint(value: str, label: str) -> tuple[str, str]:
    raw = str(value or "").strip()
    if "." not in raw:
        raise ToolError(CODE_VALIDATION, f"{label} must use symbolic_node.socket")
    node, socket = raw.split(".", 1)
    if not node or not socket:
        raise ToolError(CODE_VALIDATION, f"{label} must use symbolic_node.socket")
    return node, socket


def compile_comfy_plan(plan: dict[str, Any], schemas: dict[str, Any]) -> dict[str, Any]:
    """Compile and fully validate one symbolic plan against live schemas."""
    raw_nodes = plan.get("nodes")
    raw_connections = plan.get("connections") or []
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise ToolError(CODE_VALIDATION, "plan.nodes must be a non-empty array")
    if not isinstance(raw_connections, list):
        raise ToolError(CODE_VALIDATION, "plan.connections must be an array")
    if not isinstance(schemas, dict) or not schemas:
        raise ToolError(CODE_UPSTREAM, "live ComfyUI object_info is empty")

    errors: list[str] = []
    warnings: list[str] = []
    defaults: list[dict[str, Any]] = []
    nodes: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for index, raw in enumerate(raw_nodes, start=1):
        if not isinstance(raw, dict):
            errors.append(f"nodes[{index - 1}] must be an object")
            continue
        key = str(raw.get("key") or "").strip()
        class_type = str(raw.get("class") or raw.get("class_type") or "").strip()
        params = raw.get("params") if isinstance(raw.get("params"), dict) else {}
        if not key or "." in key:
            errors.append(f"nodes[{index - 1}].key must be a non-empty symbolic name without dots")
            continue
        if key in nodes:
            errors.append(f"duplicate symbolic node key: {key}")
            continue
        schema = schemas.get(class_type)
        if not isinstance(schema, dict):
            errors.append(f"{key} references unavailable live class {class_type!r}")
            continue
        nodes[key] = {
            "id": str(len(order) + 1),
            "class_type": class_type,
            "params": dict(params),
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
            source_key, source_socket = _parse_endpoint(raw.get("from", ""), "connection.from")
            target_key, target_socket = _parse_endpoint(raw.get("to", ""), "connection.to")
        except ToolError as exc:
            errors.append(exc.message)
            continue
        if source_key not in nodes:
            errors.append(f"connection source node {source_key!r} does not exist")
            continue
        if target_key not in nodes:
            errors.append(f"connection target node {target_key!r} does not exist")
            continue
        target_inputs = _expanded_input_groups(
            nodes[target_key]["schema"], nodes[target_key]["params"], {target_socket},
        )
        if target_socket not in target_inputs:
            errors.append(f"{target_key}.{target_socket} is not a live input")
            continue
        declared, _config = _spec_parts(target_inputs[target_socket][1])
        resolved_output = _output_index(nodes[source_key]["schema"], source_socket)
        if resolved_output is None:
            errors.append(f"{source_key}.{source_socket} is not one unambiguous live output")
            continue
        output_index, output_type = resolved_output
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

    graph: dict[str, Any] = {}
    for key in order:
        node = nodes[key]
        connected_names = {name for target_key, name in incoming if target_key == key}
        schema_inputs = _expanded_input_groups(node["schema"], node["params"], connected_names)
        supplied = node["params"]
        unknown = sorted(set(supplied) - set(schema_inputs))
        for name in unknown:
            errors.append(f"{key}.{name} is not a live input parameter")
        compiled_inputs: dict[str, Any] = {}
        for name, (group, spec) in schema_inputs.items():
            declared, config = _spec_parts(spec)
            connection = incoming.get((key, name))
            if connection:
                source_key, output_index, _output_type = connection
                compiled_inputs[name] = [nodes[source_key]["id"], output_index]
                if name in supplied:
                    errors.append(f"{key}.{name} has both a parameter and a connection")
                continue
            if name in supplied:
                value = supplied[name]
                if _is_socket(declared):
                    errors.append(f"{key}.{name} requires a connection, not a scalar value")
                    continue
                _validate_scalar(key, name, value, declared, config, errors)
                compiled_inputs[name] = value
                continue
            if "default" in config and not _is_socket(declared):
                compiled_inputs[name] = config["default"]
                defaults.append({"node": key, "input": name, "value": config["default"]})
                continue
            if group == "required":
                requirement = "connection" if _is_socket(declared) else "parameter"
                errors.append(f"missing required {requirement}: {key}.{name}")
        graph[node["id"]] = {
            "class_type": node["class_type"],
            "inputs": compiled_inputs,
        }

    # Detect directed cycles with Kahn's algorithm.
    indegree = {key: 0 for key in order}
    for source, targets in adjacency.items():
        for target in targets:
            if source in indegree and target in indegree:
                indegree[target] += 1
    queue = deque(key for key in order if indegree[key] == 0)
    visited = []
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
        raise ToolError(CODE_VALIDATION, "ComfyUI plan compilation failed", {
            "errors": errors,
            "warnings": warnings,
            "node_count": len(order),
        })
    return {
        "workflow": graph,
        "report": {
            "node_count": len(graph),
            "connection_count": len(incoming),
            "output_nodes": output_keys,
            "id_map": {key: nodes[key]["id"] for key in order},
            "defaults_applied": defaults,
            "warnings": warnings,
            "schema_source": "live:/object_info",
        },
    }


def _live_schemas(instance_id: str, timeout_s: float) -> dict[str, Any]:
    safe_instance = _instance_id(instance_id)
    result = _call(
        "GET",
        f"/api/comfy/{safe_instance}/proxy/object_info",
        timeout_s=timeout_s,
    )
    if not result.get("ok"):
        raise ToolError(CODE_UPSTREAM, "could not read live ComfyUI object_info", {
            "instance_id": safe_instance,
            "response": result,
        }, retryable=True)
    data = _response_data(result)
    if not isinstance(data, dict):
        raise ToolError(CODE_UPSTREAM, "ComfyUI object_info response is not an object")
    return data


def _parameter_name(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")
    return text[:80]


def _normalise_ui_links(raw_links: Any) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    for raw in raw_links if isinstance(raw_links, list) else []:
        if isinstance(raw, dict):
            links.append({
                "id": raw.get("id"),
                "origin_id": raw.get("origin_id"),
                "origin_slot": raw.get("origin_slot"),
                "target_id": raw.get("target_id"),
                "target_slot": raw.get("target_slot"),
                "type": raw.get("type"),
            })
        elif isinstance(raw, list) and len(raw) >= 6:
            links.append({
                "id": raw[0], "origin_id": raw[1], "origin_slot": raw[2],
                "target_id": raw[3], "target_slot": raw[4], "type": raw[5],
            })
    return links


def _ui_node_params(node: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """Map serialized UI widget values to live scalar input names."""
    values = list(node.get("widgets_values") or [])
    value_index = 0
    params: dict[str, Any] = {}
    inputs = node.get("inputs") if isinstance(node.get("inputs"), list) else []
    ui_names = {
        str(item.get("name") or "") for item in inputs if isinstance(item, dict)
    }
    has_widget_markers = any(
        isinstance(raw_input, dict) and isinstance(raw_input.get("widget"), dict)
        for raw_input in inputs
    )
    for raw_input in inputs:
        if not isinstance(raw_input, dict) or not isinstance(raw_input.get("widget"), dict):
            continue
        name = str((raw_input.get("widget") or {}).get("name") or raw_input.get("name") or "")
        if value_index >= len(values):
            break
        value = values[value_index]
        value_index += 1
        live_inputs = _expanded_input_groups(schema, params, ui_names)
        if name in live_inputs:
            declared, config = _spec_parts(live_inputs[name][1])
            # Keep serialized values here because promoted subgraph inputs use
            # them as defaults. Internal graph links are removed from params
            # when the link table is converted below.
            if not _is_socket(declared):
                params[name] = value
            if (
                config.get("control_after_generate")
                and value_index < len(values)
                and str(values[value_index]).lower() in {
                    "fixed", "increment", "decrement", "randomize",
                }
            ):
                value_index += 1

    # Some older exports omit every widget marker from ``inputs``. Fill remaining live
    # scalar inputs in schema order, without replacing values already mapped.
    if not has_widget_markers:
        live_inputs = _expanded_input_groups(schema, params, ui_names)
        for name, (_group, spec) in live_inputs.items():
            if name in params:
                continue
            declared, _config = _spec_parts(spec)
            if _is_socket(declared) or value_index >= len(values):
                continue
            params[name] = values[value_index]
            value_index += 1
            if (
                _config.get("control_after_generate")
                and value_index < len(values)
                and str(values[value_index]).lower() in {
                    "fixed", "increment", "decrement", "randomize",
                }
            ):
                value_index += 1
    return params


def _ui_target_input_name(
    node: dict[str, Any], slot: int, schema: dict[str, Any],
) -> str:
    inputs = node.get("inputs") if isinstance(node.get("inputs"), list) else []
    if slot < 0 or slot >= len(inputs) or not isinstance(inputs[slot], dict):
        return ""
    raw = str(inputs[slot].get("name") or "")
    params = _ui_node_params(node, schema)
    live_names = {
        str(item.get("name") or "") for item in inputs if isinstance(item, dict)
    }
    live = _expanded_input_groups(schema, params, live_names)
    if raw in live:
        return raw
    # Modern Comfy subgraphs qualify promoted sockets (for example
    # ``values.a`` or ``resize_type.width``); object_info exposes the actual
    # executable node input as the final component.
    tail = raw.rsplit(".", 1)[-1]
    if tail in live:
        return tail
    return raw


def _api_template_plan(
    workflow: dict[str, Any],
    schemas: dict[str, Any],
    overrides: dict[str, Any],
    output_prefix: str,
) -> dict[str, Any]:
    """Convert an API graph back to a symbolic plan for live validation.

    API templates are executable transport objects, not trusted compiler
    output. Reconstructing the symbolic boundary lets the ordinary compiler
    reject stale classes, sockets, types, ranges, cycles, and missing outputs.
    """
    if not workflow:
        raise ToolError(CODE_VALIDATION, "API-format template workflow is empty")
    ordered_ids = sorted(workflow, key=lambda value: (not str(value).isdigit(), str(value)))
    key_by_id = {str(node_id): f"api_{index}" for index, node_id in enumerate(ordered_ids, 1)}
    nodes: list[dict[str, Any]] = []
    connections: list[dict[str, Any]] = []
    params_by_id: dict[str, dict[str, Any]] = {}
    class_by_id: dict[str, str] = {}
    for node_id in ordered_ids:
        raw = workflow[node_id]
        if not isinstance(raw, dict):
            raise ToolError(CODE_VALIDATION, "API-format template nodes must be objects", {
                "node_id": str(node_id),
            })
        class_type = str(raw.get("class_type") or "").strip()
        inputs = raw.get("inputs")
        if not class_type or not isinstance(inputs, dict):
            raise ToolError(CODE_VALIDATION, "API-format template node is malformed", {
                "node_id": str(node_id),
            })
        class_by_id[str(node_id)] = class_type
        params: dict[str, Any] = {}
        for input_name, value in inputs.items():
            if (
                isinstance(value, list)
                and len(value) == 2
                and str(value[0]) in key_by_id
                and isinstance(value[1], int)
                and not isinstance(value[1], bool)
            ):
                connections.append({
                    "from": f"{key_by_id[str(value[0])]}.{value[1]}",
                    "to": f"{key_by_id[str(node_id)]}.{input_name}",
                })
            else:
                params[str(input_name)] = value
        params_by_id[str(node_id)] = params

    unresolved: list[str] = []
    for raw_name, value in overrides.items():
        name = str(raw_name).strip()
        if "." in name:
            node_id, input_name = name.split(".", 1)
            if node_id not in params_by_id:
                unresolved.append(name)
                continue
            params_by_id[node_id][input_name] = value
            continue
        matches = []
        for node_id, class_type in class_by_id.items():
            schema = schemas.get(class_type) if isinstance(schemas.get(class_type), dict) else {}
            live_inputs = _expanded_input_groups(schema, params_by_id[node_id], {name})
            if name in live_inputs:
                matches.append(node_id)
        if len(matches) != 1:
            unresolved.append(name)
            continue
        params_by_id[matches[0]][name] = value
    if unresolved:
        raise ToolError(CODE_VALIDATION, "API template parameter override is unknown or ambiguous", {
            "parameters": sorted(unresolved),
            "hint": "Use exact node_id.input_name when an input name occurs more than once.",
        })

    clean_prefix = str(output_prefix or "").strip()
    for node_id, class_type in class_by_id.items():
        schema = schemas.get(class_type) if isinstance(schemas.get(class_type), dict) else {}
        live_inputs = _expanded_input_groups(
            schema, params_by_id[node_id], {"filename_prefix"},
        )
        if clean_prefix and bool(schema.get("output_node")) and "filename_prefix" in live_inputs:
            params_by_id[node_id]["filename_prefix"] = clean_prefix
        nodes.append({
            "key": key_by_id[node_id],
            "class": class_type,
            "params": params_by_id[node_id],
        })
    return {"nodes": nodes, "connections": connections}


def _template_payload(
    filename: str, source: str, package: str, timeout_s: float,
) -> dict[str, Any]:
    selector = _template_selector(filename, required=True)
    template_id = selector[:-5] if selector.lower().endswith(".json") else selector
    query: dict[str, str] = {}
    if str(source or "").strip():
        query["source"] = str(source).strip()
    if str(package or "").strip():
        query["package"] = str(package).strip()
    suffix = "?" + urllib.parse.urlencode(query) if query else ""
    result = _call(
        "GET",
        f"/api/workflow-templates/{urllib.parse.quote(template_id)}{suffix}",
        timeout_s=timeout_s,
    )
    data = _response_data(result)
    if not isinstance(data, dict) or not isinstance(data.get("workflow"), dict):
        raise ToolError(CODE_UPSTREAM, "ComfyUI template response has no workflow object")
    return data


def _template_subgraph(workflow: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    definitions = workflow.get("definitions") if isinstance(workflow.get("definitions"), dict) else {}
    subgraphs = definitions.get("subgraphs") if isinstance(definitions.get("subgraphs"), list) else []
    top_nodes = workflow.get("nodes") if isinstance(workflow.get("nodes"), list) else []
    if len(top_nodes) != 1 or not isinstance(top_nodes[0], dict):
        return None
    top = top_nodes[0]
    matches = [row for row in subgraphs if isinstance(row, dict) and str(row.get("id")) == str(top.get("type"))]
    if len(matches) != 1:
        return None
    return top, matches[0]


def _collapse_reroutes(
    ui_nodes: list[dict[str, Any]],
    ui_links: list[dict[str, Any]],
    external_inputs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Remove frontend-only Reroute nodes while preserving graph ownership."""
    nodes = list(ui_nodes)
    links = [dict(link) for link in ui_links]
    reroute_ids = {
        str(node.get("id")) for node in nodes
        if isinstance(node, dict) and str(node.get("type") or "") == "Reroute"
    }
    for reroute_id in reroute_ids:
        incoming = [link for link in links if str(link.get("target_id")) == reroute_id]
        outgoing = [link for link in links if str(link.get("origin_id")) == reroute_id]
        if len(incoming) != 1:
            raise ToolError(CODE_VALIDATION, "Reroute node does not have one input", {
                "node_id": reroute_id, "incoming": len(incoming),
            })
        source = incoming[0]
        for link in outgoing:
            link["origin_id"] = source.get("origin_id")
            link["origin_slot"] = source.get("origin_slot")
            if not link.get("type"):
                link["type"] = source.get("type")
        source_id = str(source.get("id"))
        replacement_ids = [link.get("id") for link in outgoing]
        for exposed in external_inputs:
            if not isinstance(exposed, dict):
                continue
            ids = list(exposed.get("linkIds") or [])
            if any(str(item) == source_id for item in ids):
                exposed["linkIds"] = [
                    replacement
                    for item in ids
                    for replacement in (
                        replacement_ids if str(item) == source_id else [item]
                    )
                ]
        links = [link for link in links if str(link.get("id")) != source_id]
    nodes = [node for node in nodes if str(node.get("id")) not in reroute_ids]
    return nodes, links


def _drop_disconnected_frontend_annotations(
    nodes: list[dict[str, Any]], links: list[dict[str, Any]], schemas: dict[str, Any],
) -> list[dict[str, Any]]:
    """Discard non-executable UI notes without hiding missing real nodes."""
    linked_ids = {
        str(value)
        for link in links
        for value in (link.get("origin_id"), link.get("target_id"))
    }
    kept: list[dict[str, Any]] = []
    for node in nodes:
        node_id = str(node.get("id"))
        class_type = str(node.get("type") or "")
        inputs = node.get("inputs") if isinstance(node.get("inputs"), list) else []
        outputs = node.get("outputs") if isinstance(node.get("outputs"), list) else []
        if (
            class_type not in schemas
            and node_id not in linked_ids
            and not inputs
            and not outputs
        ):
            continue
        kept.append(node)
    return kept


def export_ui_template(
    workflow: dict[str, Any],
    schemas: dict[str, Any],
    overrides: dict[str, Any],
    output_prefix: str,
    require_external_inputs: bool = True,
) -> dict[str, Any]:
    """Expand a UI template/subgraph into a live-schema symbolic plan."""
    selected = _template_subgraph(workflow)
    if selected:
        top, graph = selected
        ui_nodes = graph.get("nodes") or []
        ui_links = _normalise_ui_links(graph.get("links"))
        external_inputs = graph.get("inputs") if isinstance(graph.get("inputs"), list) else []
        external_outputs = graph.get("outputs") if isinstance(graph.get("outputs"), list) else []
    else:
        top = {}
        graph = workflow
        ui_nodes = workflow.get("nodes") or []
        ui_links = _normalise_ui_links(workflow.get("links"))
        external_inputs = []
        external_outputs = []
    if not isinstance(ui_nodes, list) or not ui_nodes:
        raise ToolError(CODE_VALIDATION, "UI template contains no executable nodes")
    ui_nodes, ui_links = _collapse_reroutes(ui_nodes, ui_links, external_inputs)
    ui_nodes = _drop_disconnected_frontend_annotations(ui_nodes, ui_links, schemas)

    nodes_by_id = {
        str(node.get("id")): node for node in ui_nodes if isinstance(node, dict)
    }
    plan_nodes: list[dict[str, Any]] = []
    params_by_id: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for node_id, node in nodes_by_id.items():
        class_type = str(node.get("type") or "").strip()
        schema = schemas.get(class_type)
        if not isinstance(schema, dict):
            errors.append(f"template node {node_id} references unavailable live class {class_type!r}")
            continue
        params = _ui_node_params(node, schema)
        params_by_id[node_id] = params
        plan_nodes.append({
            "key": f"n_{node_id}", "class": class_type, "params": params,
        })
    if errors:
        raise ToolError(CODE_VALIDATION, "template export found unavailable nodes", {"errors": errors})

    links_by_id = {str(link.get("id")): link for link in ui_links}
    internal_links = [
        link for link in ui_links
        if str(link.get("origin_id")) in nodes_by_id and str(link.get("target_id")) in nodes_by_id
    ]
    connections: list[dict[str, str]] = []
    for link in internal_links:
        target = nodes_by_id[str(link["target_id"])]
        target_inputs = target.get("inputs") if isinstance(target.get("inputs"), list) else []
        slot = int(link.get("target_slot") or 0)
        if slot < 0 or slot >= len(target_inputs):
            errors.append(f"link {link.get('id')} has invalid target slot")
            continue
        target_schema = schemas.get(str(target.get("type") or "")) or {}
        target_name = _ui_target_input_name(target, slot, target_schema)
        # An internal link owns this input. Discard the widget value serialized
        # underneath it so the compiled prompt cannot have two owners.
        params_by_id.get(str(link["target_id"]), {}).pop(target_name, None)
        connections.append({
            "from": f"n_{link['origin_id']}.{int(link.get('origin_slot') or 0)}",
            "to": f"n_{link['target_id']}.{target_name}",
        })

    manifest: list[dict[str, Any]] = []
    aliases: dict[str, str] = {}
    external_target_pairs: set[tuple[str, str]] = set()
    load_image_key = ""
    for raw in external_inputs:
        if not isinstance(raw, dict):
            continue
        link_ids = [str(item) for item in raw.get("linkIds") or []]
        targets = [links_by_id[item] for item in link_ids if item in links_by_id]
        first_target = next((row for row in targets if str(row.get("target_id")) in nodes_by_id), None)
        target_node = nodes_by_id.get(str((first_target or {}).get("target_id")), {})
        raw_name = str(raw.get("name") or "")
        label = str(raw.get("label") or "")
        title = str(target_node.get("title") or "")
        candidates = [label, raw_name if raw_name not in _GENERIC_PARAMETER_NAMES else "", title]
        canonical = next((_parameter_name(item) for item in candidates if _parameter_name(item)), _parameter_name(raw_name))
        aliases[canonical] = canonical
        if _parameter_name(label):
            aliases[_parameter_name(label)] = canonical
        if _parameter_name(raw_name):
            aliases[_parameter_name(raw_name)] = canonical
        # A target node title is often shared by several exposed subgraph
        # sockets. Only treat it as an alias when it actually supplied this
        # parameter's canonical name, otherwise later inputs could steal an
        # earlier alias (for example width overwriting Prompt).
        if _parameter_name(title) == canonical:
            aliases[_parameter_name(title)] = canonical
        socket_type = str(raw.get("type") or "")
        is_connection = any(part not in _PRIMITIVE_TYPES for part in socket_type.split(","))
        default: Any = None
        if first_target and not is_connection:
            target_id = str(first_target.get("target_id"))
            target_inputs = nodes_by_id[target_id].get("inputs") or []
            slot = int(first_target.get("target_slot") or 0)
            if 0 <= slot < len(target_inputs):
                target_schema = schemas.get(str(nodes_by_id[target_id].get("type") or "")) or {}
                target_name = _ui_target_input_name(nodes_by_id[target_id], slot, target_schema)
                external_target_pairs.add((target_id, target_name))
                default = params_by_id.get(target_id, {}).get(target_name)
        elif first_target and is_connection:
            target_id = str(first_target.get("target_id"))
            target_inputs = nodes_by_id[target_id].get("inputs") or []
            slot = int(first_target.get("target_slot") or 0)
            if 0 <= slot < len(target_inputs):
                target_schema = schemas.get(str(nodes_by_id[target_id].get("type") or "")) or {}
                external_target_pairs.add((
                    target_id,
                    _ui_target_input_name(nodes_by_id[target_id], slot, target_schema),
                ))
        manifest.append({
            "name": canonical, "source_name": raw_name, "label": label or None,
            "type": socket_type, "required": bool(is_connection), "default": default,
        })

    proxy_targets: dict[str, tuple[str, str]] = {}
    properties = top.get("properties") if isinstance(top.get("properties"), dict) else {}
    proxy_widgets = properties.get("proxyWidgets") if isinstance(properties.get("proxyWidgets"), list) else []
    for raw_proxy in proxy_widgets:
        if not isinstance(raw_proxy, list) or len(raw_proxy) < 2:
            continue
        node_id, input_name = str(raw_proxy[0]), str(raw_proxy[1])
        if (node_id, input_name) in external_target_pairs or node_id not in nodes_by_id:
            continue
        class_type = str(nodes_by_id[node_id].get("type") or "")
        schema = schemas.get(class_type) if isinstance(schemas.get(class_type), dict) else {}
        live_inputs = _input_groups(schema)
        if input_name not in live_inputs:
            # Frontend-only controls such as control_after_generate are not
            # Comfy prompt inputs and must not leak into API JSON.
            continue
        declared, _config = _spec_parts(live_inputs[input_name][1])
        if _is_socket(declared):
            continue
        canonical = _parameter_name(input_name)
        if not canonical or canonical in {row["name"] for row in manifest}:
            continue
        aliases[canonical] = canonical
        proxy_targets[canonical] = (node_id, input_name)
        manifest.append({
            "name": canonical,
            "source_name": input_name,
            "label": None,
            "type": str(declared),
            "required": False,
            "default": params_by_id.get(node_id, {}).get(input_name),
        })

    canonical_overrides: dict[str, Any] = {}
    unknown = []
    for key, value in overrides.items():
        canonical = aliases.get(_parameter_name(key))
        if not canonical:
            unknown.append(str(key))
        else:
            canonical_overrides[canonical] = value
    if unknown:
        raise ToolError(CODE_VALIDATION, "unknown template parameter overrides", {
            "unknown": sorted(unknown), "valid": [row["name"] for row in manifest],
        })
    for canonical, (node_id, input_name) in proxy_targets.items():
        if canonical in canonical_overrides:
            params_by_id[node_id][input_name] = canonical_overrides[canonical]

    for raw in external_inputs:
        if not isinstance(raw, dict):
            continue
        raw_name = str(raw.get("name") or "")
        label = str(raw.get("label") or "")
        link_ids = [str(item) for item in raw.get("linkIds") or []]
        targets = [links_by_id[item] for item in link_ids if item in links_by_id]
        first_target = next((row for row in targets if str(row.get("target_id")) in nodes_by_id), None)
        title = str(nodes_by_id.get(str((first_target or {}).get("target_id")), {}).get("title") or "")
        canonical = aliases.get(_parameter_name(label)) or aliases.get(_parameter_name(raw_name)) or aliases.get(_parameter_name(title))
        socket_type = str(raw.get("type") or "")
        is_connection = any(part not in _PRIMITIVE_TYPES for part in socket_type.split(","))
        if is_connection:
            value = canonical_overrides.get(str(canonical))
            if not isinstance(value, str) or not value.strip():
                if require_external_inputs:
                    errors.append(f"missing required template input reference: {canonical}")
                continue
            if "LoadImage" not in schemas:
                errors.append("live LoadImage class is unavailable")
                continue
            if not load_image_key:
                load_image_key = "template_input_image"
                plan_nodes.append({
                    "key": load_image_key, "class": "LoadImage", "params": {"image": value.strip()},
                })
            for target_link in targets:
                target_id = str(target_link.get("target_id"))
                if target_id not in nodes_by_id:
                    continue
                inputs = nodes_by_id[target_id].get("inputs") or []
                slot = int(target_link.get("target_slot") or 0)
                if 0 <= slot < len(inputs):
                    target_schema = schemas.get(str(nodes_by_id[target_id].get("type") or "")) or {}
                    target_name = _ui_target_input_name(nodes_by_id[target_id], slot, target_schema)
                    connections.append({
                        "from": f"{load_image_key}.0",
                        "to": f"n_{target_id}.{target_name}",
                    })
        elif canonical in canonical_overrides:
            value = canonical_overrides[canonical]
            for target_link in targets:
                target_id = str(target_link.get("target_id"))
                if target_id not in nodes_by_id:
                    continue
                inputs = nodes_by_id[target_id].get("inputs") or []
                slot = int(target_link.get("target_slot") or 0)
                if 0 <= slot < len(inputs):
                    target_schema = schemas.get(str(nodes_by_id[target_id].get("type") or "")) or {}
                    input_name = _ui_target_input_name(nodes_by_id[target_id], slot, target_schema)
                    params_by_id[target_id][input_name] = value
    # Plain UI graphs already own their output nodes, unlike promoted
    # subgraphs where we inject SaveVideo below. Route every existing live
    # filename_prefix deterministically to the caller's requested directory.
    if str(output_prefix or "").strip():
        for node_id, node in nodes_by_id.items():
            schema = schemas.get(str(node.get("type") or "")) or {}
            live_inputs = _expanded_input_groups(
                schema, params_by_id.get(node_id, {}), {"filename_prefix"},
            )
            if bool(schema.get("output_node")) and "filename_prefix" in live_inputs:
                params_by_id[node_id]["filename_prefix"] = str(output_prefix).strip()
    # Refresh plan params after external overrides were applied.
    for node in plan_nodes:
        key = str(node.get("key") or "")
        if key.startswith("n_"):
            node["params"] = params_by_id.get(key[2:], {})

    if external_outputs:
        output_links = {
            str(item) for row in external_outputs if isinstance(row, dict)
            for item in row.get("linkIds") or []
        }
        source = next((links_by_id[item] for item in output_links if item in links_by_id), None)
        if source and "SaveVideo" in schemas:
            plan_nodes.append({
                "key": "template_output_video",
                "class": "SaveVideo",
                "params": {
                    "filename_prefix": str(output_prefix or "tq_creator/video"),
                    "format": "mp4",
                    "codec": "h264",
                },
            })
            connections.append({
                "from": f"n_{source['origin_id']}.{int(source.get('origin_slot') or 0)}",
                "to": "template_output_video.video",
            })
        elif source:
            errors.append("template returns VIDEO but live SaveVideo is unavailable")
    if errors:
        raise ToolError(CODE_VALIDATION, "template export could not resolve external inputs", {
            "errors": errors, "parameters": manifest,
        })

    return {
        "plan": {"nodes": plan_nodes, "connections": connections},
        "parameters": manifest,
        "source": "ui-subgraph" if selected else "ui-graph",
        "template_title": str(top.get("title") or graph.get("name") or ""),
    }


@register_tool(
    "comfyui_compile",
    "Compile a symbolic declarative node plan against one running ComfyUI "
    "instance's exact /object_info schemas. Deterministic code assigns IDs, "
    "resolves sockets, applies defaults, type-checks connections, detects "
    "cycles/unreachable branches, and may save or run only a valid graph. "
    "plan_json must contain nodes=[{key: symbolic_name, class: "
    "exact_live_class, params: {scalar_input: value}}] and connections="
    "[{from: symbolic_key.output_name, to: symbolic_key.input_name}]. Use "
    "key, never name; use class, never numeric transport IDs. Template actions "
    "inspect_template, compile_template, save_template, and run_template expand "
    "a current UI/subgraph template in deterministic code, apply params_json, "
    "and inject validated input/output nodes without model-authored API JSON.",
    category="apps",
    parallel_safe=False,
)
def comfyui_compile(
    plan_json: str = "",
    instance_id: str = "",
    action: str = "compile",
    filename: str = "",
    client_id: str = "",
    overwrite: bool = False,
    allow_mutation: bool = False,
    timeout_s: float = 600.0,
    template_filename: str = "",
    template_source: str = "",
    template_package: str = "",
    params_json: str = "",
    output_prefix: str = "tq_creator/video",
) -> str:
    selected = str(action or "compile").strip().lower()
    template_actions = {
        "inspect_template", "compile_template", "save_template", "run_template",
    }
    if selected not in {"compile", "save", "run", *template_actions}:
        raise ToolError(
            CODE_VALIDATION,
            "action must be compile, save, run, inspect_template, compile_template, save_template, or run_template",
        )
    mutation_actions = {"save", "run", "save_template", "run_template"}
    if selected in mutation_actions and not allow_mutation:
        raise ToolError(CODE_BLOCKED, "saving or running a compiled workflow requires allow_mutation=true")
    safe_instance = _instance_id(instance_id)
    schemas = _live_schemas(safe_instance, timeout_s=min(float(timeout_s), 60.0))
    template_export: dict[str, Any] | None = None
    if selected in template_actions:
        payload = _template_payload(
            template_filename or filename,
            template_source,
            template_package,
            min(float(timeout_s), 60.0),
        )
        metadata = payload.get("template") if isinstance(payload.get("template"), dict) else {}
        workflow = payload["workflow"]
        if metadata.get("graph_format") == "api":
            overrides = _object(params_json, "params_json", allow_empty=True)
            if selected == "inspect_template":
                return json.dumps({
                    "ok": True, "action": selected, "template": metadata,
                    "source": "api-graph",
                    "parameters": sorted({
                        str(input_name)
                        for node in workflow.values() if isinstance(node, dict)
                        for input_name in (node.get("inputs") or {})
                    }),
                    "note": "Use node_id.input_name for ambiguous API-template parameters.",
                }, ensure_ascii=False)
            compiled = compile_comfy_plan(
                _api_template_plan(workflow, schemas, overrides, output_prefix),
                schemas,
            )
        else:
            template_export = export_ui_template(
                workflow,
                schemas,
                _object(params_json, "params_json", allow_empty=True),
                output_prefix,
                require_external_inputs=selected != "inspect_template",
            )
            if selected == "inspect_template":
                return json.dumps({
                    "ok": True, "action": selected, "template": metadata,
                    "source": template_export["source"],
                    "template_title": template_export["template_title"],
                    "parameters": template_export["parameters"],
                    "plan_node_count": len(template_export["plan"]["nodes"]),
                    "plan_connection_count": len(template_export["plan"]["connections"]),
                }, ensure_ascii=False)
            compiled = compile_comfy_plan(template_export["plan"], schemas)
    else:
        compiled = compile_comfy_plan(_plan_object(plan_json), schemas)
    if selected in {"compile", "compile_template"}:
        return json.dumps({
            "ok": True, "action": selected, **compiled,
            **({"template_export": {
                "source": template_export["source"],
                "parameters": template_export["parameters"],
            }} if template_export else {}),
        }, ensure_ascii=False)
    workflow_json = json.dumps(compiled["workflow"], ensure_ascii=False)
    if selected in {"save", "save_template"}:
        result = json.loads(comfyui_workflow(
            "save",
            filename=filename,
            workflow_json=workflow_json,
            overwrite=overwrite,
            allow_mutation=True,
            timeout_s=timeout_s,
        ))
    else:
        result = json.loads(comfyui_workflow(
            "run_inline",
            workflow_json=workflow_json,
            instance_id=safe_instance,
            client_id=client_id,
            allow_mutation=True,
            timeout_s=timeout_s,
        ))
    return json.dumps({
        "ok": bool(result.get("ok")),
        "action": selected,
        "compilation_report": compiled["report"],
        **({"template_export": {
            "source": template_export["source"],
            "parameters": template_export["parameters"],
        }} if template_export else {}),
        "result": result,
    }, ensure_ascii=False)


__all__ = ["compile_comfy_plan", "export_ui_template", "comfyui_compile"]
