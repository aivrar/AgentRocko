from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.mediated_self_build import mediated_self_build_plan_definition
from agent_rocko.mediated_tool_contracts import (
    MAX_MEDIATED_TOOL_SCHEMA_DEPTH,
    MediatedToolDefinition,
)


ROOT = Path(__file__).resolve().parents[2]


def _definition(schema):
    return MediatedToolDefinition(
        "fixture.nested",
        "1.0.0",
        "Validate one bounded nested tool contract.",
        "fixture",
        "read_only",
        ("tool.invoke",),
        (),
        schema,
        False,
    )


def test_nested_arrays_and_closed_objects_validate_recursively():
    definition = _definition(
        {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "changes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "path": {"type": "string", "minLength": 1},
                            "dependencies": {
                                "type": "array",
                                "items": {"type": "string", "minLength": 1},
                                "minItems": 0,
                                "maxItems": 2,
                            },
                        },
                        "required": ["path", "dependencies"],
                    },
                    "minItems": 1,
                    "maxItems": 2,
                }
            },
            "required": ["changes"],
        }
    )
    valid = {
        "changes": [
            {"path": "src/app.py", "dependencies": []},
            {"path": "tests/test_app.py", "dependencies": ["src/app.py"]},
        ]
    }
    assert definition.validate_arguments(valid) == valid
    invalid = (
        {"changes": []},
        {"changes": [{"path": "src/app.py"}]},
        {"changes": [{"path": "src/app.py", "dependencies": [], "extra": True}]},
        {
            "changes": [
                {"path": "src/app.py", "dependencies": ["one", "two", "three"]}
            ]
        },
    )
    for arguments in invalid:
        with pytest.raises(ValueError):
            definition.validate_arguments(arguments)


def test_nested_schema_depth_and_item_bounds_fail_closed():
    too_deep = {"type": "string"}
    for _ in range(MAX_MEDIATED_TOOL_SCHEMA_DEPTH):
        too_deep = {
            "type": "array",
            "items": too_deep,
            "maxItems": 1,
        }
    with pytest.raises(ValueError, match="nesting depth"):
        _definition(
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"items": too_deep},
                "required": ["items"],
            }
        )

    with pytest.raises(ValueError, match="item bound"):
        _definition(
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "items": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 65,
                    }
                },
                "required": ["items"],
            }
        )


def test_multi_file_plan_definition_matches_the_durable_json_schema():
    contract = json.loads(
        (ROOT / "contracts/product/mediated-tool-definition.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(contract)
    Draft202012Validator(contract).validate(
        mediated_self_build_plan_definition().as_dict()
    )
