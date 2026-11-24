"""Source243: refusals carry their next step and stop as data; the host continues once after a stop-short and says a
typed stop itself."""
import json

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.mediated_failure_progress import service_failure_detail
from agent_rocko.mediated_tool_contracts import MediatedToolDefinition, MediatedToolInvalidArguments
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.owner_turn_record import TurnRecord
from agent_rocko.start_change import START_CHANGE_TOOL_ID
from agent_rocko.typed_failure_facts import named_next_step, next_step_fact, stop_fact, with_typed_facts
from .test_mediated_tool_execution import _ScriptedProvider
from .test_owner_turn_record import CREATE, LOOK, NOTHING, name_of, owner_environment, owner_runner, request

STEP = {"tool_id": CREATE, "action": "create", "covered": True}
STOP = {"kind": "repeated_target", "files": ["a.py"], "reasons": ["fast_path_test_unproven", "repair_budget_exhausted"]}


def test_facts_are_checked_and_bounded():
    assert next_step_fact(STEP) == STEP and next_step_fact(None) is None
    for bad in ({"tool_id": CREATE}, {**STEP, "covered": "yes"}, {**STEP, "tool_id": "bad id"}, {**STEP, "x": 1}):
        with pytest.raises(ValueError):
            next_step_fact(bad)
    long = stop_fact({"kind": "repeated_target", "files": ["f" * 900] * 40, "reasons": ["r" * 300] * 20})
    assert len(long["files"]) == 16 and len(long["files"][0]) == 400
    assert len(long["reasons"]) == 8 and len(long["reasons"][0]) == 120


def test_a_service_refusal_saves_its_facts_with_its_code():
    error = ApplicationServiceError("tts.runtime_unavailable", "not ready", status=503, next_step=STEP, stop=STOP)
    detail = json.loads(service_failure_detail(error))
    assert detail["next_step"] == STEP and detail["stop"] == STOP
    assert detail["service_code"] == "tts.runtime_unavailable" and detail["failure_class"] == "unavailable"
    plain = MediatedToolInvalidArguments("refused")
    assert "next_step" not in json.loads(service_failure_detail(plain))  # No facts, the same detail as before.
    plain.next_step = STEP
    assert json.loads(service_failure_detail(plain))["next_step"] == STEP


def test_facts_survive_a_detail_past_its_bound():
    """Source246 (auditor S7): the facts are never dropped for size; the detail keeps its hash, size and a preview."""
    import hashlib
    error = MediatedToolInvalidArguments("x" * 900)
    error.next_step, error.stop = STEP, STOP
    big = json.dumps({"message": "y" * 5990, "service_code": "fixture.big", "status": 503})
    for detail in (big, big[:300] + "\n... Preview truncated"):
        saved = with_typed_facts(detail, error)
        value = json.loads(saved)
        assert len(saved.encode("utf-8")) <= 6000
        assert value["next_step"] == STEP and value["stop"] == STOP and value["detail_truncated"] is True
        assert value["detail_sha256"] == hashlib.sha256(detail.encode("utf-8")).hexdigest()
        assert value["detail_bytes"] == len(detail.encode("utf-8")) and detail.startswith(value["detail_preview"])
        assert len(value["detail_preview"]) > 100 and "facts_trimmed" not in value
    assert json.loads(with_typed_facts(big, error))["service_code"] == "fixture.big"  # Short scalars stay.
    small = json.dumps({"message": "fits"})
    assert json.loads(with_typed_facts(small, error)) == {"message": "fits", "next_step": STEP, "stop": STOP}


def test_a_stop_too_large_alone_keeps_fewer_files_within_the_bound():
    error = MediatedToolInvalidArguments("x")
    error.stop = {"kind": "repeated_target", "files": ["\u00e9" * 400] * 16, "reasons": ["r" * 120] * 8}
    saved = with_typed_facts("not json " * 2000, error)
    value = json.loads(saved)
    assert len(saved.encode("utf-8")) <= 6000 and value["facts_trimmed"] is True
    assert 1 <= len(value["stop"]["files"]) < 16 and value["stop"]["kind"] == "repeated_target"


def test_the_last_covered_step_not_taken_is_named():
    def detail(step):
        return json.dumps({"message": "m", **({"next_step": step} if step else {})})
    other = {"tool_id": LOOK, "action": "status", "covered": True}
    assert named_next_step([detail(STEP), detail(other)]) == other
    assert named_next_step([detail(STEP), detail({**other, "covered": False})]) == STEP
    assert named_next_step([detail(STEP)], taken={(CREATE, "create")}) is None
    assert named_next_step([detail(STEP)], taken={(CREATE, None)}) is None  # A call naming no action takes the tool.
    assert named_next_step([detail(STEP)], taken={(CREATE, "read")}) == STEP  # Source246 (S6): another action doesn't.
    assert named_next_step(["not json", detail(None)]) is None


def test_a_call_names_its_payload_action():
    from agent_rocko.typed_failure_facts import call_action
    assert call_action({"payload": {"action": "status"}}) == "status"
    assert call_action({"payload_json": json.dumps({"action": "connect"})}) == "connect"
    assert call_action({"workflow_id": "w"}) is None and call_action({"payload_json": "{bad"}) is None
    assert call_action({"payload": {"action": 3}}) is None


def test_the_tts_not_ready_refusal_names_connect_as_not_covered():
    from pathlib import Path
    import agent_rocko.tts_application_services as module
    text = Path(module.__file__).read_text(encoding="utf-8")
    assert '"tool_id": "application.tts.manage", "action": "connect", "covered": False' in text


def test_the_repeat_cap_is_translated_with_its_typed_stop():
    from agent_rocko.orchestration_workflow import RepeatedTargetRefused
    from agent_rocko.orchestrator_application_services import _translate
    error = _translate(RepeatedTargetRefused("repeated_target: ...", files=["a.py"], reasons=STOP["reasons"]),
                       "orchestrators.workflows")
    assert error.code == "orchestrators.workflows.repeated_target" and error.status == 400
    assert error.stop == STOP


def test_a_typed_stop_is_said_under_the_reply_even_a_quiet_one():
    record = TurnRecord()
    record.refused(json.dumps({"stop": STOP}))
    record.refused(json.dumps({"stop": STOP}))  # Once.
    record.refused(json.dumps({"stop": {**STOP, "kind": "unknown_kind"}}))  # Only stops the host knows how to say.
    line = record.line()
    assert line.count("did not start another workflow on a.py") == 1
    assert "the last 2 there were blocked (fast_path_test_unproven; repair_budget_exhausted)" in line
    from .test_owner_turn_record import result_of
    assert record.marked(result_of("Done."), quiet=True).content.endswith(line)


def _registry(raise_error):
    registry = MediatedToolRegistry()
    calls = []

    def look(_context, arguments):
        calls.append(LOOK)
        raise raise_error

    def create(_context, arguments):
        calls.append(CREATE)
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
    return registry, calls


def _owner(tmp_path, error, replies):
    env = owner_environment(tmp_path)
    registry, calls = _registry(error)
    provider = _ScriptedProvider(env.binding.route, [])
    runner = owner_runner(env, provider, registry=registry, required_tool_ids=(LOOK, CREATE))
    look = ("", (ModelToolCall("look-1", name_of(runner, LOOK), {"payload": {"action": "status"}}),))
    provider.responses = [look] + [
        reply if isinstance(reply, tuple) else (reply, ()) for reply in replies(runner)]
    emitted = []
    emit = runner._emit
    runner._emit = lambda **kwargs: (emitted.append(kwargs), emit(**kwargs))[1]
    return env, runner, provider, calls, emitted


def _notes(provider, index):
    return [message.content for message in provider.requests[index].messages
            if "Host note: the last tool result named a next step" in message.content]


def test_a_stop_right_after_a_covered_next_step_gets_one_continuation(tmp_path):
    refusal = ApplicationServiceError("fixture.not_ready", "Not ready.", status=503, next_step=STEP)
    env, runner, provider, calls, emitted = _owner(tmp_path, refusal, lambda r: [
        "It is not ready, so I stopped.",
        ("", (ModelToolCall("create-1", name_of(r, CREATE), {"workflow_id": "w"}),)),
        "Created it."])
    result = runner.run(request())
    assert calls == [LOOK, CREATE] and len(provider.requests) == 4
    assert not _notes(provider, 1) and name_of(runner, CREATE) in _notes(provider, 2)[0]
    assert [row["outcome"] for row in emitted if row["event_type"] == "harness.model_tools.next_step_continued"] == [
        "continued"]
    again = owner_runner(env, provider, registry=_registry(refusal)[0], required_tool_ids=(LOOK, CREATE)).run(request())
    assert again.final_result == result.final_result and len(provider.requests) == 4  # A restart takes the same path.


def test_it_fires_once_and_the_second_stop_is_delivered(tmp_path):
    refusal = ApplicationServiceError("fixture.not_ready", "Not ready.", status=503, next_step=STEP)
    _env, runner, provider, _calls, _emitted = _owner(tmp_path, refusal, lambda r: ["Stopped.", "Still stopped."])
    result = runner.run(request())
    # Source313a: the turn only looked things up and its last call takes no tools, so the host's sentence is on top.
    from agent_rocko.owner_turn_record import NOTHING_RAN
    assert len(provider.requests) == 3 and result.final_result.content == NOTHING_RAN + "\n\nStill stopped."


@pytest.mark.parametrize("step", [None, {**STEP, "covered": False}, {**STEP, "tool_id": "application.not.listed"}])
def test_no_continuation_without_a_covered_listed_step(tmp_path, step):
    refusal = ApplicationServiceError("fixture.not_ready", "Not ready.", status=503, next_step=step)
    _env, runner, provider, _calls, _emitted = _owner(tmp_path, refusal, lambda r: ["It is not ready."] * 2)
    assert runner.run(request()).final_result.content == "It is not ready.\n\n" + NOTHING
    assert len(provider.requests) == 3  # Source313a: a look-only turn is told once, so the answer is sent again.


def test_a_typed_stop_reaches_the_person_under_the_reply(tmp_path):
    refusal = ApplicationServiceError("orchestrators.workflows.repeated_target", "repeated_target: ...", stop=STOP)
    _env, runner, provider, _calls, _emitted = _owner(tmp_path, refusal, lambda r: ["Okay."])
    content = runner.run(request()).final_result.content
    assert content.startswith("Okay.\n\nHost record for this turn: did not start another workflow on a.py")
    assert len(provider.requests) == 2


def test_the_full_auto_refusal_step_is_start_change():
    from agent_rocko.task_execution_authorization import _FULL_AUTO_REFUSALS
    assert {reason.next_step["tool_id"] for reason in _FULL_AUTO_REFUSALS.values()} == {START_CHANGE_TOOL_ID}
