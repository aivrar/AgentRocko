"""Public preflight agrees with the actual gateway before reserving resources."""

import ast
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
import pytest

from agent_rocko.tts_static_planning import (
    plan_tts_synthesis, tts_synthesis_contract_catalog, TtsStaticPlanningError, validate_tts_project_assignment,
)


@pytest.fixture(scope="module")
def gateway_request():
    path = Path(__file__).parents[2] / "engines/tts_server/server/tts_api_server.py"
    node = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
                if isinstance(n, ast.ClassDef) and n.name == "PipelineTTSRequest")
    namespace = dict(BaseModel=BaseModel, Field=Field, Optional=Optional,
                     _MAX_PIPELINE_TEXT_CHARS=100_000, field_validator=field_validator,
                     model_validator=model_validator, validate_tts_project_assignment=validate_tts_project_assignment)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), namespace)
    return namespace["PipelineTTSRequest"]


@pytest.mark.parametrize("field,allowed,invalid", [
    ("speed", [0.01, 4], [0, -1, 4.01]),
    ("temperature", [0, 5], [-0.1, 5.01]),
    ("repetition_penalty", [0.01, 20], [0, -1, 20.01]),
    ("front_pad_sec", [0, 60], [-1, 60.01]),
    ("inter_pause_sec", [0, 60], [-1, 60.01]),
    ("padding_sec", [0, 60], [-1, 60.01]),
    ("trim_db", [-120, 0], [-120.01, 0.1]),
    ("lufs", [-70, 0], [-70.01, 0.1]),
    ("clipping", [0.01, 1], [0, -0.1, 1.01]),
    ("min_silence_ms", [0, 60_000], [-1, 60_001]),
    ("front_protect_ms", [0, 60_000], [-1, 60_001]),
    ("end_protect_ms", [0, 60_000], [-1, 60_001]),
])
def test_public_and_private_bounds_agree(gateway_request, field, allowed, invalid):
    for value in allowed:
        request = {"text": "Hello.", field: value}
        gateway_request(**request)
        plan_tts_synthesis("bark", request)
    for value in invalid:
        request = {"text": "Hello.", field: value}
        with pytest.raises(ValidationError):
            gateway_request(**request)
        with pytest.raises(TtsStaticPlanningError, match="range"):
            plan_tts_synthesis("bark", request)
    public = tts_synthesis_contract_catalog()["field_contracts"][field]
    private = gateway_request.model_json_schema()["properties"][field]["anyOf"][0]
    for public_key, private_key in (("minimum", "minimum"), ("maximum", "maximum"),
                                    ("exclusive_minimum", "exclusiveMinimum")):
        assert public.get(public_key) == private.get(private_key)


def test_xtts_catalog_languages_are_usable_and_other_engines_keep_their_contract():
    catalog = tts_synthesis_contract_catalog()
    language = catalog["models"]["xtts"]["field_overrides"]["language"]
    for value in language["values"]:
        assert language["value_labels"][value]
        plan_tts_synthesis("xtts", {"text": "Language test.", "language": value})
    with pytest.raises(TtsStaticPlanningError, match="language"):
        plan_tts_synthesis("xtts", {"text": "Test.", "language": "not-supported"})
    plan_tts_synthesis("edge", {"text": "Test.", "language": "en-US"})
    # Returned metadata cannot mutate later requests/catalogs.
    language["values"].clear()
    assert len(tts_synthesis_contract_catalog()["models"]["xtts"]["field_overrides"]["language"]["values"]) == 17
