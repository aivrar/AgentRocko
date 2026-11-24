from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError

from agent_rocko.canvas_authority import CanvasAuthority


CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "product"


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads((CONTRACTS / name).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def test_canvas_runtime_documents_match_strict_product_schemas(tmp_path):
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3")
    receipt = authority.create(
        owner_capsule_id="capsule-1",
        session_id="session-1",
        name="Canvas",
        command_id="create",
        principal_id="capsule-1",
        canvas_id="canvas-1",
        now_ns=1,
    )
    _validator("canvas-mutation-receipt.schema.json").validate(receipt.as_dict())
    snapshot = authority.read("canvas-1", principal_id="capsule-1").as_dict()
    _validator("canvas-snapshot.schema.json").validate(snapshot)
    events = authority.events(
        "canvas-1", principal_id="capsule-1", after_revision=0
    ).as_dict()
    _validator("canvas-event-page.schema.json").validate(events)
    directory = authority.directory_page(
        "capsule-1", principal_id="capsule-1"
    ).as_dict()
    _validator("canvas-directory-page.schema.json").validate(directory)

    with pytest.raises(ValidationError):
        _validator("canvas-snapshot.schema.json").validate(
            {**snapshot, "duplicated_content": "forbidden"}
        )
