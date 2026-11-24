"""Source248: an object- or array-typed argument sent as JSON text is decoded by the tool's own schema; a type
refusal names the expected and received types as typed facts."""
import json
from types import SimpleNamespace

from agent_rocko.mediated_model_tools import _decoded_calls, _plain_json
from agent_rocko.mediated_tool_contracts import MediatedToolDefinition
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _ScriptedProvider
from .test_owner_turn_record import CREATE, LOOK, name_of, owner_environment, owner_runner, request

DEFINITIONS = {"look_tool": SimpleNamespace(parameters={"type": "object", "properties": {
    "payload": {"type": "object"}, "items": {"type": "array"}, "note": {"type": "string"}}})}


def test_text_is_decoded_only_to_the_type_the_schema_names():
    calls = (ModelToolCall("c1", "look_tool", {"payload": '{"action": "status"}', "items": "[1, 2]",
                                               "note": "[3]"}),  # A string-typed field keeps its JSON text.
             ModelToolCall("c2", "look_tool", {"payload": "[1]", "items": "{bad"}),
             ModelToolCall("c3", "other_tool", {"payload": '{"a": 1}'}))
    out, decoded = _decoded_calls(calls, DEFINITIONS)
    assert _plain_json(out[0].arguments) == {"payload": {"action": "status"}, "items": [1, 2], "note": "[3]"}
    assert out[1] is calls[1] and out[2] is calls[2]  # The wrong type, unparsable text, an unknown tool: as sent.
    assert decoded == {"c1": ["items", "payload"]}
    assert _decoded_calls((), DEFINITIONS) == ((), {})


def _registry(seen):
    registry = MediatedToolRegistry()

    def look(_context, arguments):
        seen.append(_plain_json(arguments))
        return {"state": "ok"}

    def create(_context, arguments):
        return {"state": "saved"}
    for tool_id, handler, schema in (
            (LOOK, look, {"type": "object", "additionalProperties": False, "required": ["payload"],
                          "properties": {"payload": {"type": "object", "additionalProperties": False,
                                                     "required": ["action"], "properties": {
                                                         "action": {"type": "string", "minLength": 1,
                                                                    "maxLength": 32}}}}}),
            (CREATE, create, {"type": "object", "additionalProperties": False, "required": ["workflow_id"],
                              "properties": {"workflow_id": {"type": "string", "minLength": 1, "maxLength": 64}}})):
        registry.register(MediatedToolDefinition(tool_id=tool_id, version="1.0.0", description="Test stand-in.",
            category="fixture", effect="read_only", required_authorities=("tool.invoke",),
            required_skill_ids=("tts.observe",), approval_required=False, max_result_bytes=4096,
            argument_schema=schema), handler)
    registry.seal()
    return registry


def _run(tmp_path, payload):
    env = owner_environment(tmp_path)
    seen = []
    registry = _registry(seen)
    provider = _ScriptedProvider(env.binding.route, [])
    runner = owner_runner(env, provider, registry=registry, required_tool_ids=(LOOK, CREATE))
    provider.responses = [("", (ModelToolCall("look-1", name_of(runner, LOOK), {"payload": payload}),)),
                          ("Done.", ()), ("Done.", ())]  # Source313a: a look-only turn is told once, so the answer is sent again.
    result = runner.run(request())
    return env, runner, provider, seen, result


def _events(runner, kind):
    return [event for event in runner._events(request().request_id) if event.event_type == kind]


def test_a_payload_sent_as_json_text_runs_as_the_object_and_is_recorded(tmp_path):
    env, runner, provider, seen, result = _run(tmp_path, '{"action": "status"}')
    assert seen == [{"payload": {"action": "status"}}] and len(provider.requests) == 3
    decoded = _events(runner, "mediated_model_turn.arguments_decoded")
    assert [event.payload["decoded"] for event in decoded] == [[{"call_id": "look-1", "arguments": ["payload"]}]]
    again = owner_runner(env, provider, registry=_registry([]), required_tool_ids=(LOOK, CREATE)).run(request())
    assert again.final_result == result.final_result and len(provider.requests) == 3  # A replay takes the same path.
    assert len(_events(runner, "mediated_model_turn.arguments_decoded")) == 1


def test_text_that_isnt_the_type_is_refused_with_typed_types(tmp_path):
    _env, runner, _provider, seen, _result = _run(tmp_path, "status please")
    assert seen == [] and not _events(runner, "mediated_model_turn.arguments_decoded")
    shown = "\n".join(message.content for message in _provider.requests[1].messages)  # What the model is told next.
    failure = json.loads(next(line for line in shown.splitlines() if line.startswith('{"failure"')))["failure"]
    detail = json.loads(failure)  # The saved detail, typed facts included, as the model sees it.
    assert detail["argument_type"] == {"argument": "payload", "expected": "object", "received": "string"}
    assert "must be object, not string" in failure


def test_the_policy_is_saved_for_new_runs(tmp_path):
    from agent_rocko.mediated_model_tools import POLICY_EVENT
    _env, runner, _provider, _seen, _result = _run(tmp_path, {"action": "status"})
    assert _events(runner, POLICY_EVENT)[0].payload["decode_string_arguments"] == 1
