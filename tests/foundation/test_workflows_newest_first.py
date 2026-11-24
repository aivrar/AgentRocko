"""The owner's workflow list comes back newest first, with a creation time, so a new chat doesn't hunt for the latest."""
import json
from pathlib import Path

import pytest

from dataclasses import replace

from agent_rocko import mediated_model_tools, workspace_commands
from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.model_provider import OpenAICompatibleModelAdapter
from agent_rocko.model_tool_contracts import ModelToolDefinition, tidy_arguments
from agent_rocko.orchestrator_application_services import _translate
from .test_mediated_tool_execution import _environment, _fixture_registry, _turn_runner
from .test_model_provider import RunningServer, _route
from .test_orchestration_workflow_services import READ, _context, _invoke
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor
from .test_owner_turn_record import owner, request
from .test_owner_workflow_pages import _owned
from .test_project_agents import PROJECT, Bindings, add, service
from .test_workflow_directory import _setup
from .test_wrong_tool_correction import bound, server, text_reply, tool_reply
from .test_wrong_tool_correction import request as wrong_tool_request

# Names picked so stream-hash order can't pass for creation order.
NAMES = ("zebra", "apple", "mango", "kiwi")
START = 2_010_000_000_000_000_000
HOUR = 3_600_000_000_000


def history(tmp_path, monkeypatch):
    scenario, runtime, registry, create = _setup(tmp_path, monkeypatch)
    for index, name in enumerate(NAMES):
        create(name, START + index * HOUR)
    return scenario, runtime, registry, create


def test_the_newest_workflow_comes_first(tmp_path, monkeypatch):
    scenario, _runtime, registry, _create = history(tmp_path, monkeypatch)
    rows = _owned(registry, limit=8)["workflows"]
    assert [row["workflow_id"] for row in rows] == ["kiwi", "mango", "apple", "zebra", scenario.workflow_id]


def test_each_row_says_when_it_was_created(tmp_path, monkeypatch):
    _scenario, _runtime, registry, _create = history(tmp_path, monkeypatch)
    rows = _owned(registry, limit=2)["workflows"]
    assert rows[0]["created_at"] == "2033-09-11T00:20:00Z" and rows[1]["created_at"] == "2033-09-10T23:20:00Z"


def test_a_row_keeps_its_old_fields(tmp_path, monkeypatch):
    _scenario, _runtime, registry, _create = history(tmp_path, monkeypatch)
    row = _owned(registry, limit=1)["workflows"][0]
    assert set(row) == {"workflow_id", "owner_capsule_id", "status", "desired_control", "has_run_request", "created_at"}


def test_paging_walks_back_through_time_without_repeats(tmp_path, monkeypatch):
    scenario, _runtime, registry, _create = history(tmp_path, monkeypatch)
    found, cursor = [], None
    for _ in range(8):
        page = _owned(registry, limit=2, **({"cursor": cursor} if cursor else {}))
        found += [row["workflow_id"] for row in page["workflows"]]
        if not page["has_more"]:
            break
        cursor = page["next_cursor"]
    assert found == ["kiwi", "mango", "apple", "zebra", scenario.workflow_id]


def test_a_page_that_ends_exactly_at_its_limit_says_theres_no_more(tmp_path, monkeypatch):
    _scenario, _runtime, registry, _create = history(tmp_path, monkeypatch)
    page = _owned(registry, limit=len(NAMES) + 1)
    assert len(page["workflows"]) == len(NAMES) + 1 and page["has_more"] is False


def test_two_workflows_made_in_the_same_instant_both_appear(tmp_path, monkeypatch):
    scenario, _runtime, registry, create = _setup(tmp_path, monkeypatch)
    create("twin-a", START)
    create("twin-b", START)
    found, cursor = [], None
    for _ in range(6):
        page = _owned(registry, limit=1, **({"cursor": cursor} if cursor else {}))
        found += [row["workflow_id"] for row in page["workflows"]]
        if not page["has_more"]:
            break
        cursor = page["next_cursor"]
    assert sorted(found) == sorted(["twin-a", "twin-b", scenario.workflow_id])


def test_someone_elses_newer_work_doesnt_show(tmp_path, monkeypatch):
    _scenario, _runtime, registry, create = history(tmp_path, monkeypatch)
    create("private", START + 9 * HOUR, "private-owner")
    assert "private" not in [row["workflow_id"] for row in _owned(registry, limit=8)["workflows"]]


def test_a_capsule_asking_with_no_id_gets_its_own_work(tmp_path, monkeypatch):
    _scenario, _runtime, registry, _create = history(tmp_path, monkeypatch)
    context = replace(_context(), principal=ApplicationPrincipal.internal('capsule/rocko', _context().principal.scopes))
    done = _invoke(registry, READ, {"action": "workflows", "limit": 2}, context)
    assert done.status == 200, done.error_message
    assert [row["workflow_id"] for row in done.result["workflows"]] == ["kiwi", "mango"]


def test_a_caller_that_isnt_a_capsule_must_still_name_one(tmp_path, monkeypatch):
    _scenario, _runtime, registry, _create = history(tmp_path, monkeypatch)
    refused = _invoke(registry, READ, {"action": "workflows"})
    assert refused.status == 400 and "capsule_id" in refused.error_message


def test_a_refused_field_names_the_ones_that_are_allowed(tmp_path, monkeypatch):
    _scenario, _runtime, registry, _create = history(tmp_path, monkeypatch)
    refused = _invoke(registry, READ, {"action": "workflows", "capsule_id": "rocko", "project_id": "p"})
    assert refused.status == 400
    assert "project_id" in refused.error_message and "Allowed: action, capsule_id, cursor, limit" in refused.error_message


def test_a_cursor_from_before_this_change_is_refused_plainly(tmp_path, monkeypatch):
    _scenario, _runtime, registry, _create = history(tmp_path, monkeypatch)
    refused = _invoke(registry, READ, {"action": "workflows", "capsule_id": "rocko", "cursor": "stream-from-the-old-order"})
    assert refused.status == 400 and "cursor is invalid" in refused.error_message


TOOL = ModelToolDefinition('read', 'Read a file.', {
    'type': 'object', 'additionalProperties': False, 'required': ['path'],
    'properties': {'path': {'type': 'string'}, 'limit': {'type': 'integer'}}})
RUN_TESTS = ModelToolDefinition('run', 'Run tests.', {
    'type': 'object', 'additionalProperties': False, 'required': ['arguments'],
    'properties': {'arguments': {'type': 'array', 'items': {'type': 'string'}}}})


HAS_ARGUMENTS = ModelToolDefinition('forward', 'Forward a call.', {
    'type': 'object', 'additionalProperties': False, 'required': ['arguments'],
    'properties': {'arguments': {'type': 'object'}, 'call_id': {'type': 'string'}}})


def test_a_stray_call_id_beside_real_arguments_is_dropped():
    assert tidy_arguments(TOOL, {'path': 'a.py', 'call_id': 'c1'}) == {'path': 'a.py'}


def test_a_call_id_the_tool_declares_stays():
    assert tidy_arguments(HAS_ARGUMENTS, {'arguments': {}, 'call_id': 'c1'})['call_id'] == 'c1'


def test_a_call_wrapped_in_its_own_shape_is_unwrapped():
    wrapped = {'arguments': '{"path":"a.py","limit":"5"}', 'call_id': 'c1'}
    assert tidy_arguments(TOOL, wrapped) == {'path': 'a.py', 'limit': 5}


def test_the_same_wrapper_holding_an_object_is_unwrapped():
    assert tidy_arguments(TOOL, {'arguments': {'path': 'a.py'}, 'call_id': 'c1'}) == {'path': 'a.py'}


def test_a_wrapper_naming_this_tool_is_unwrapped():
    wrapped = {'arguments': '{"path":"a.py"}', 'call_id': 'c1', 'name': 'read'}
    assert tidy_arguments(TOOL, wrapped) == {'path': 'a.py'}


@pytest.mark.parametrize('wrapped', [
    {'arguments': '{"path":"a.py"}'},
    {'arguments': {'path': 'a.py'}},
    {'arguments': '{"path":"a.py"}', 'name': 'read'},
])
def test_a_wrapper_with_only_arguments_left_is_unwrapped(wrapped):
    assert tidy_arguments(TOOL, wrapped) == {'path': 'a.py'}


def test_an_empty_wrapper_still_means_no_arguments():
    assert tidy_arguments(TOOL, {'arguments': '{}'}) == {} and tidy_arguments(TOOL, {'arguments': {}}) == {}


@pytest.mark.parametrize('tool,arguments', [
    (TOOL, {'arguments': '{"path":"a.py"}', 'call_id': 'c1', 'name': 'some_other_tool'}),
    (TOOL, {'arguments': '{"path":"a.py"}', 'name': 'some_other_tool'}),
    (TOOL, {'arguments': 'not json'}),
    (HAS_ARGUMENTS, {'arguments': {'path': 'a.py'}}),
    (TOOL, {'arguments': 'not json', 'call_id': 'c1'}),
    (TOOL, {'arguments': '[1, 2]', 'call_id': 'c1'}),
    (TOOL, {'arguments': {'path': 'a.py'}, 'call_id': 'c1', 'path': 'b.py'}),
    (RUN_TESTS, {'arguments': ['-m', 'unittest'], 'call_id': 'c1'}),
    (HAS_ARGUMENTS, {'arguments': {'path': 'a.py'}, 'call_id': 'c1'}),
])
def test_anything_else_is_left_for_validation_to_explain(tool, arguments):
    assert tidy_arguments(tool, arguments) == arguments


def test_a_real_reply_with_the_wrapper_runs_the_tool(tmp_path):
    env, calls, seen = _environment(tmp_path), [], []
    registry = _fixture_registry(lambda _ctx, args: calls.append(args['value']) or {'value': args['value']})
    wrapped = tool_reply('fixture_operation')
    wrapped['choices'][0]['message']['tool_calls'][0]['function']['arguments'] = json.dumps(
        {'arguments': json.dumps({'value': 4}), 'call_id': 'c1'})
    with RunningServer(server([wrapped, text_reply('Done.')], seen, stream=False)) as running:
        adapter = OpenAICompatibleModelAdapter(_route(running), api_key='k')
        runner, _ = _turn_runner(bound(env, adapter), adapter, registry)
        result = runner.run(wrong_tool_request())
    assert result.final_result.content == 'Done.' and calls == [4]


def test_the_project_read_takes_a_stray_capsule_id(tmp_path):
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor(()))
    fabric.workspace_experiments = Bindings(tmp_path / 'bindings.sqlite3', [('blog-lead', PROJECT)])
    add(fabric, 'blog-lead', 'rocko', kind='sub_orchestrator', capabilities=('workspaces.read',), children=True, depth=1)
    answer = service(fabric, 'orchestrators.read', 'read-stray', {
        'action': 'project_agents', 'experiment_id': PROJECT, 'capsule_id': 'rocko'})
    assert answer.ok and answer.as_dict()['result']['owner']['capsule_id'] == 'blog-lead'


def test_a_missing_name_the_caller_sent_is_repeated(tmp_path, monkeypatch):
    _scenario, _runtime, registry, _create = history(tmp_path, monkeypatch)
    missing = _invoke(registry, READ, {'action': 'workflow', 'workflow_id': 'no-such-workflow'})
    assert missing.status == 404 and missing.error_message == 'Requested durable object was not found: no-such-workflow'


def test_a_name_the_caller_didnt_send_stays_out():
    plain = _translate(KeyError('private-agent'), 'orchestrators.read', asked={'action': 'workflow', 'workflow_id': 'x'})
    assert plain.status == 404 and 'private-agent' not in str(plain)


def test_a_call_that_passes_no_request_keeps_the_old_words():
    assert 'some-agent' not in str(_translate(KeyError('some-agent'), 'orchestrators.manage'))


def test_the_no_binding_refusal_points_at_the_read_and_still_tells_a_worker_to_report():
    source = Path(workspace_commands.__file__).read_text(encoding='utf-8')
    assert '"experiment_id":"<project ID>"' in source and 'report the missing workspace binding instead of guessing an ID' in source


SENTENCE = 'To change an existing project, read orchestrators.read action project_agents'


def test_the_owner_is_told_to_look_up_a_projects_team(tmp_path):
    runner, provider = owner(tmp_path, [('Hello.', ())])
    runner.run(request())
    assert any(SENTENCE in message.content for message in provider.requests[0].messages)


def test_a_run_begun_on_the_old_version_keeps_its_old_note(tmp_path, monkeypatch):
    monkeypatch.setattr(mediated_model_tools, 'CURRENT_CONTEXT_VERSION', 38)
    runner, provider = owner(tmp_path, [('Hello.', ())])
    runner.run(request())
    assert not any(SENTENCE in message.content for message in provider.requests[0].messages)


def test_a_damaged_row_is_counted_and_the_rest_still_come(tmp_path, monkeypatch):
    scenario, runtime, registry, _create = history(tmp_path, monkeypatch)
    item = runtime._directory_item

    def damaged(descriptor, **kwargs):
        if descriptor.stream_id == scenario.controller._journal("mango").stream_id:
            raise ValueError("damaged")
        return item(descriptor, **kwargs)

    monkeypatch.setattr(runtime, "_directory_item", damaged)
    page = _owned(registry, limit=8)
    assert [row["workflow_id"] for row in page["workflows"]] == ["kiwi", "apple", "zebra", scenario.workflow_id]
    assert page["failed_count"] == 1 and page["incomplete"] is True
