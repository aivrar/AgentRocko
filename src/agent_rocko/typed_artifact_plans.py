"""Read-only typed plan compilation adapted from TQ's artifact compiler.

Caller schemas validate drafts, not authority to execute them. The existing
application services still validate and authorize the eventual request.
"""
from __future__ import annotations

import copy
import difflib
import hashlib
import json
import math
from collections.abc import Mapping

from jsonschema import Draft202012Validator, SchemaError

MAX_BYTES = 256 * 1024
MAX_DEPTH = 24
_SCHEMA_KEYS = frozenset({"$id", "$schema", "title", "description", "type", "properties", "required",
    "additionalProperties", "items", "enum", "default", "minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems"})


def _bounded_json(value):
    pending = [(value, 0)]
    count = 0
    while pending:
        item, depth = pending.pop()
        count += 1
        if count > 30000 or depth > MAX_DEPTH:
            raise ValueError("Plan data exceeds its structural limit")
        if isinstance(item, Mapping):
            if any(not isinstance(key, str) for key in item):
                raise ValueError("Plan object keys must be strings")
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, (list, tuple)):
            if len(item) > 10000:
                raise ValueError("Plan arrays are limited to 10000 items")
            pending.extend((child, depth + 1) for child in item)
        elif isinstance(item, float):
            if not math.isfinite(item):
                raise ValueError("Plan numbers must be finite")
        elif item is not None and not isinstance(item, (str, bool, int)):
            raise ValueError("Plan data must be JSON")
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
            default=lambda item: dict(item) if isinstance(item, Mapping) else item).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("Plan data cannot be encoded as JSON") from exc
    if len(encoded) > MAX_BYTES:
        raise ValueError("Plan data exceeds 256 KiB")
    return encoded


def _schema(schema):
    if not isinstance(schema, dict) or set(schema) - _SCHEMA_KEYS:
        raise ValueError("Use a closed typed schema without references, patterns or custom keywords")
    kind = schema.get("type")
    if not isinstance(kind, str) or kind not in {"object", "array", "string", "integer", "number", "boolean", "null"}:
        raise ValueError("Each schema must declare one supported type")
    if kind == "object":
        properties = schema.get("properties")
        if schema.get("additionalProperties") is not False or not isinstance(properties, dict) or len(properties) > 256:
            raise ValueError("Object schemas require additionalProperties=false and at most 256 properties")
        if any(key not in properties for key in schema.get("required", [])):
            raise ValueError("Required properties must be declared")
        for child in properties.values():
            _schema(child)
    elif kind == "array":
        _schema(schema.get("items"))
    if "default" in schema:
        error = next(Draft202012Validator(schema).iter_errors(schema["default"]), None)
        if error:
            raise ValueError("Schema default does not satisfy its declared type and bounds")


def _defaults(value, schema):
    if isinstance(value, dict):
        for key, child in schema.get("properties", {}).items():
            if key not in value and "default" in child:
                value[key] = copy.deepcopy(child["default"])
            if key in value:
                _defaults(value[key], child)
    elif isinstance(value, list):
        for item in value:
            _defaults(item, schema["items"])


def compile_plan(document, schema, *, preview=False, previous=None, domain="browser_plan"):
    if domain not in {"browser_plan", "canvas_manifest"}:
        raise ValueError("Unsupported typed plan domain")
    if not isinstance(document, Mapping) or not isinstance(schema, Mapping) or schema.get("type") != "object":
        raise ValueError("Plan document and schema must have object roots")
    input_bytes = _bounded_json(document)
    schema_bytes = _bounded_json(schema)
    # Service dispatch freezes mappings and arrays. Normalize only after bounds
    # checks so JSON Schema sees ordinary JSON without mutating caller data.
    document = json.loads(input_bytes)
    schema = json.loads(schema_bytes)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError("Plan schema is invalid") from exc
    _schema(schema)
    validator = Draft202012Validator(schema)
    error = next(validator.iter_errors(document), None)
    if error:
        raise ValueError(f"Plan field {'.'.join(map(str, error.absolute_path)) or '$'} fails {error.validator}")
    payload = copy.deepcopy(document)
    _defaults(payload, schema)
    if next(validator.iter_errors(payload), None):
        raise ValueError("Schema defaults produce an invalid plan")
    output_bytes = _bounded_json(payload)
    result = {"schema_version": 1, "compiler": "ar-typed-plan-v1", "domain": domain,
              "schema_sha256": hashlib.sha256(schema_bytes).hexdigest(), "input_sha256": hashlib.sha256(input_bytes).hexdigest(),
              "payload_sha256": hashlib.sha256(output_bytes).hexdigest(), "payload": payload,
              "published": False, "executed": False, "execution": "authorized_gateway_required"}
    if preview:
        if previous is not None and not isinstance(previous, Mapping):
            raise ValueError("Previous plan must be an object")
        prior = _bounded_json(previous) if previous is not None else None
        before = [] if prior is None else [
            line + "\n"
            for line in json.dumps(json.loads(prior), sort_keys=True, indent=2, ensure_ascii=False).split("\n")
        ]
        after = [
            line + "\n"
            for line in json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False).split("\n")
        ]
        diff = "".join(difflib.unified_diff(before, after, fromfile="previous", tofile="proposed", n=2))
        if len(diff.encode("utf-8")) > MAX_BYTES:
            raise ValueError("Plan preview exceeds 256 KiB")
        result.update(previous_sha256=hashlib.sha256(prior).hexdigest() if prior is not None else None, diff=diff)
    return result
