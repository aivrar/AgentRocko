"""Source304 (item 2 part 2b, auditor design): the host test uses the project's own declared test command when it has
one, and the workflow records where the command came from, in the test stage's assignment that the plan, the reads and
every reviewer carry."""
import json

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
from agent_rocko.start_change import START_CHANGE_TOOL_ID, START_CHANGE_V6_DISCOVERY
from .test_start_change import ARGS, _registry, _run


def _test_stage(calls):
    workflow = next(call for call in calls if call['action'] == 'create_workflow')
    return next(row for row in workflow['workloads'] if 'test_command' in row)


def test_the_test_stage_records_where_its_command_came_from(tmp_path):
    declared = {**ARGS, 'test_command_source': {'kind': 'declared', 'path': 'AGENTS.md'}}
    calls = []
    _, _, outcome = _run(tmp_path / 'declared', calls, arguments=declared, discovery=START_CHANGE_V6_DISCOVERY)
    assert outcome.result['status'] == 'started', outcome.result
    assert _test_stage(calls)['prompt'] == ('Run the exact authorized test and report its result. The project '
                                            'declares this test command in AGENTS.md.')
    written = {**ARGS, 'test_command_source': {'kind': 'written', 'reason': 'The README names no test command.'}}
    calls = []
    _run(tmp_path / 'written', calls, arguments=written, discovery=START_CHANGE_V6_DISCOVERY)
    assert _test_stage(calls)['prompt'].endswith('so the lead wrote this one: The README names no test command.')
    # Without the field the assignment is exactly as before, so a replay of an older call stays exact.
    calls = []
    _run(tmp_path / 'unstated', calls, discovery=START_CHANGE_V6_DISCOVERY)
    assert _test_stage(calls)['prompt'] == 'Run the exact authorized test and report its result.'


@pytest.mark.parametrize('source, refusal', [
    ({'kind': 'declared'}, 'names the project file'),
    ({'kind': 'written'}, 'gives the reason'),
])
def test_a_source_must_say_which_file_or_why_none(tmp_path, source, refusal):
    calls = []
    with pytest.raises(MediatedToolExecutionError) as error:
        _run(tmp_path, calls, arguments={**ARGS, 'test_command_source': source}, discovery=START_CHANGE_V6_DISCOVERY)
    assert refusal in json.dumps(json.loads(error.value.failure_detail)) and calls == []


def test_the_field_and_its_guidance_are_offered_from_discovery_112_only():
    new = _registry([], discovery=START_CHANGE_V6_DISCOVERY)._entries[START_CHANGE_TOOL_ID].definition.as_dict()
    old = _registry([], discovery=START_CHANGE_V6_DISCOVERY - 1)._entries[START_CHANGE_TOOL_ID].definition.as_dict()
    assert new['version'] == '1.5.0' and old['version'] == '1.4.0'
    field = new['argument_schema']['properties']['test_command_source']
    assert 'AGENTS.md' in field['description'] and field['properties']['kind']['enum'] == ['declared', 'written']
    assert 'test_command_source' not in old['argument_schema']['properties']
