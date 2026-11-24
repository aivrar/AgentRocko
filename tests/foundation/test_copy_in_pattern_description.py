"""Source250: every start_change schema tells the model a copy-in path may end in a name pattern, with the real cap."""
import fnmatch

import pytest

from agent_rocko import start_change
from agent_rocko.workspace_experiments import MAX_WORKSPACE_PATTERN_MATCHES


@pytest.mark.parametrize("schema", [start_change.START_CHANGE_SCHEMA, start_change.START_CHANGE_SCHEMA_V2,
                                    start_change.START_CHANGE_SCHEMA_V3])
def test_paths_say_a_name_pattern_works_and_its_cap(schema):
    text = schema["properties"]["paths"]["description"]
    assert "name pattern" in text and "that one folder" in text
    assert f"at most {MAX_WORKSPACE_PATTERN_MATCHES} entries" in text
    example = text.split('such as "', 1)[1].split('"', 1)[0]
    assert fnmatch.fnmatchcase("keyframes_plan.md", example)  # The example given is one the copy code accepts.
