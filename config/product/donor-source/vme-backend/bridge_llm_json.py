"""Shared JSON extraction and lightweight schema validation for LLM providers."""
from __future__ import annotations

import json
import math
from typing import Any


MAX_SCHEMA_DEPTH = 64
MAX_VALIDATED_ITEMS = 4096
MAX_SCHEMA_BRANCHES = 256
MAX_JSON_START_CANDIDATES = 64


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number is not allowed: {value}")


def _finite_json_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("non-finite JSON number is not allowed")
    return parsed


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key is not allowed: {key}")
        result[key] = value
    return result


def _strict_json_loads(source: str) -> Any:
    return json.loads(
        source,
        parse_constant=_reject_json_constant,
        parse_float=_finite_json_float,
        object_pairs_hook=_unique_json_object,
    )


def _balanced_json_slice(text: str) -> str | None:
    source = str(text or "").strip()
    if not source:
        return None
    if source.startswith("```"):
        fence = source.strip("`")
        if "\n" in fence:
            source = fence.split("\n", 1)[1].rsplit("\n", 1)[0].strip()
    decoder = json.JSONDecoder(
        parse_constant=_reject_json_constant,
        parse_float=_finite_json_float,
        object_pairs_hook=_unique_json_object,
    )
    candidates = 0
    for idx, char in enumerate(source):
        if char not in "[{":
            continue
        candidates += 1
        if candidates > MAX_JSON_START_CANDIDATES:
            break
        try:
            _value, end = decoder.raw_decode(source[idx:])
            return source[idx:idx + end]
        except (json.JSONDecodeError, ValueError, RecursionError):
            continue
    return None


def parse_json_from_text(text: str) -> tuple[Any | None, str]:
    try:
        return _strict_json_loads(str(text or "")), ""
    except (json.JSONDecodeError, ValueError, RecursionError) as first_exc:
        sliced = _balanced_json_slice(str(text or ""))
        if not sliced:
            return None, f"response was not valid JSON: {first_exc}"
        try:
            return _strict_json_loads(sliced), ""
        except (json.JSONDecodeError, ValueError, RecursionError) as exc:
            return None, f"response JSON could not be parsed: {exc}"


def _schema_type_matches(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return (
            isinstance(value, int) and not isinstance(value, bool)
        ) or (
            isinstance(value, float) and math.isfinite(value) and value.is_integer()
        )
    if expected == "number":
        return _number(value)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return False


def _json_equal(left: Any, right: Any, depth: int = 0) -> bool:
    if depth > MAX_SCHEMA_DEPTH:
        return False
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return _number(left) and _number(right) and left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _json_equal(a, b, depth + 1) for a, b in zip(left, right)
        )
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _json_equal(left[key], right[key], depth + 1) for key in left
        )
    return left == right


def _number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _nonnegative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _json_identity(value: Any, depth: int = 0) -> Any:
    """Return a hashable identity with JSON equality semantics."""
    if depth > MAX_SCHEMA_DEPTH:
        raise ValueError("JSON value nesting exceeds the validation limit")
    if isinstance(value, bool):
        return ("boolean", value)
    if _number(value):
        return ("number", value)
    if value is None:
        return ("null",)
    if isinstance(value, str):
        return ("string", value)
    if isinstance(value, list):
        return ("array", tuple(_json_identity(item, depth + 1) for item in value))
    if isinstance(value, dict):
        return (
            "object",
            tuple(sorted((str(key), _json_identity(item, depth + 1)) for key, item in value.items())),
        )
    return (type(value).__name__, repr(value))


def _composition_errors(value: Any, schema: dict[str, Any], path: str, depth: int) -> list[str]:
    errors: list[str] = []
    branches = schema.get("allOf")
    if isinstance(branches, list):
        if len(branches) > MAX_SCHEMA_BRANCHES:
            errors.append(f"{path}: allOf exceeds schema branch limit {MAX_SCHEMA_BRANCHES}")
        for branch in branches[:MAX_SCHEMA_BRANCHES]:
            errors.extend(validate_json_schema(value, branch, path, depth + 1))
    for key in ("anyOf", "oneOf"):
        branches = schema.get(key)
        if isinstance(branches, list):
            if len(branches) > MAX_SCHEMA_BRANCHES:
                errors.append(f"{path}: {key} exceeds schema branch limit {MAX_SCHEMA_BRANCHES}")
            matches = sum(
                not validate_json_schema(value, branch, path, depth + 1)
                for branch in branches[:MAX_SCHEMA_BRANCHES]
            )
            if (key == "anyOf" and matches == 0) or (key == "oneOf" and matches != 1):
                errors.append(f"{path}: expected {'at least' if key == 'anyOf' else 'exactly'} one matching schema")
    if isinstance(schema.get("not"), (dict, bool)) and not validate_json_schema(
        value, schema["not"], path, depth + 1
    ):
        errors.append(f"{path}: value matches forbidden schema")
    return errors


def _type_errors(value: Any, schema: dict[str, Any], path: str) -> list[str]:
    expected = schema.get("type")
    if isinstance(expected, list):
        if not any(_schema_type_matches(value, str(item)) for item in expected):
            return [f"{path}: expected one of {', '.join(map(str, expected))}"]
    if isinstance(expected, str) and not _schema_type_matches(value, expected):
        return [f"{path}: expected {expected}"]
    return []


def _scalar_errors(value: Any, schema: dict[str, Any], path: str) -> list[str]:
    errors: list[str] = []
    options = schema.get("enum")
    if isinstance(options, list):
        if len(options) > MAX_VALIDATED_ITEMS:
            errors.append(f"{path}: enum exceeds validation item limit {MAX_VALIDATED_ITEMS}")
        if not any(_json_equal(value, option) for option in options[:MAX_VALIDATED_ITEMS]):
            errors.append(f"{path}: value is not in enum")
    if "const" in schema and not _json_equal(value, schema.get("const")):
        errors.append(f"{path}: value does not match const")
    if isinstance(value, str):
        if _nonnegative_int(schema.get("minLength")) and len(value) < schema["minLength"]:
            errors.append(f"{path}: string is shorter than minLength")
        if _nonnegative_int(schema.get("maxLength")) and len(value) > schema["maxLength"]:
            errors.append(f"{path}: string is longer than maxLength")
    if _number(value):
        bounds = (
            ("minimum", lambda limit: value < limit),
            ("maximum", lambda limit: value > limit),
            ("exclusiveMinimum", lambda limit: value <= limit),
            ("exclusiveMaximum", lambda limit: value >= limit),
        )
        for name, violates in bounds:
            limit = schema.get(name)
            if _number(limit) and violates(limit):
                errors.append(f"{path}: number violates {name}")
    return errors[:20]


def _object_errors(value: dict[Any, Any], schema: dict[str, Any], path: str, depth: int) -> list[str]:
    errors: list[str] = []
    if _nonnegative_int(schema.get("minProperties")) and len(value) < schema["minProperties"]:
        errors.append(f"{path}: object has fewer than minProperties")
    if _nonnegative_int(schema.get("maxProperties")) and len(value) > schema["maxProperties"]:
        errors.append(f"{path}: object has more than maxProperties")
    required = schema.get("required") if isinstance(schema.get("required"), list) else []
    if len(required) > MAX_VALIDATED_ITEMS:
        errors.append(f"{path}: required exceeds validation item limit {MAX_VALIDATED_ITEMS}")
    for key in required[:MAX_VALIDATED_ITEMS]:
        if not isinstance(key, str):
            errors.append(f"{path}: required entries must be strings")
        elif key not in value:
            errors.append(f"{path}.{key}: required property missing")
    properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    additional = schema.get("additionalProperties")
    if len(value) > MAX_VALIDATED_ITEMS:
        errors.append(f"{path}: object exceeds validation property limit {MAX_VALIDATED_ITEMS}")
    for index, (key, item) in enumerate(value.items()):
        if index >= MAX_VALIDATED_ITEMS:
            break
        if key in properties:
            errors.extend(validate_json_schema(item, properties[key], f"{path}.{key}", depth + 1))
        elif additional is False:
            errors.append(f"{path}.{key}: additional property not allowed")
        elif isinstance(additional, (dict, bool)):
            errors.extend(validate_json_schema(item, additional, f"{path}.{key}", depth + 1))
    return errors[:20]


def _array_errors(value: list[Any], schema: dict[str, Any], path: str, depth: int) -> list[str]:
    errors: list[str] = []
    if _nonnegative_int(schema.get("minItems")) and len(value) < schema["minItems"]:
        errors.append(f"{path}: array has fewer than minItems")
    if _nonnegative_int(schema.get("maxItems")) and len(value) > schema["maxItems"]:
        errors.append(f"{path}: array has more than maxItems")
    if len(value) > MAX_VALIDATED_ITEMS:
        errors.append(f"{path}: array exceeds validation item limit {MAX_VALIDATED_ITEMS}")
    if schema.get("uniqueItems") is True:
        seen: set[Any] = set()
        for index, item in enumerate(value[:MAX_VALIDATED_ITEMS]):
            try:
                identity = _json_identity(item)
            except ValueError as exc:
                errors.append(f"{path}[{index}]: {exc}")
                break
            if identity in seen:
                errors.append(f"{path}[{index}]: duplicate item not allowed")
                break
            seen.add(identity)
    item_schema = schema.get("items")
    if isinstance(item_schema, (dict, bool)):
        for index, item in enumerate(value[:MAX_VALIDATED_ITEMS]):
            errors.extend(validate_json_schema(item, item_schema, f"{path}[{index}]", depth + 1))
            if len(errors) >= 20:
                break
    return errors[:20]


def validate_json_schema(value: Any, schema: Any, path: str = "$", _depth: int = 0) -> list[str]:
    if schema is True:
        return []
    if schema is False:
        return [f"{path}: value is rejected by a false schema"]
    if not isinstance(schema, dict):
        return [f"{path}: schema node must be an object or boolean"]
    if _depth > MAX_SCHEMA_DEPTH:
        return [f"{path}: schema nesting exceeds {MAX_SCHEMA_DEPTH}"]
    errors = _composition_errors(value, schema, path, _depth)
    type_errors = _type_errors(value, schema, path)
    if type_errors:
        return (errors + type_errors)[:20]
    errors.extend(_scalar_errors(value, schema, path))
    if isinstance(value, dict):
        errors.extend(_object_errors(value, schema, path, _depth))
    elif isinstance(value, list):
        errors.extend(_array_errors(value, schema, path, _depth))
    return errors[:20]
