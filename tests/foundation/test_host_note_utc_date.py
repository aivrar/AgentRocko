"""Source281 (E): the step's UTC date in the trailing host status, from saved step time only (context_version 41).

Who gets it: every mediated turn whose host note is the trailing status block (host feedback 5 and later, all new
turns): owner chat and tool-using workflow workers. Evidence-only reviewers and calls outside a mediated turn have no
host note, so no date (Build 1 states this)."""
import re
import time
from types import SimpleNamespace

from agent_rocko.mediated_context_rollover import CURRENT_CONTEXT_VERSION, media_type, projection_version
from agent_rocko.mediated_model_tools import CURRENT_HOST_FEEDBACK_VERSION, MediatedModelToolTurnRunner as Runner
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko import native_cli_provider as native
from agent_rocko.native_cli_provider import _grok_cache_session

from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider, _turn_runner

DAY = 86_400 * 10**9
DATE = re.compile(r" UTC date at this step: (\d{4}-\d{2}-\d{2}|YYYY-MM-DD) \(AR host clock\)\.")
TARGET = {"provider_id": "local", "requested_model": "fixture"}


def _budget(started_ns):
    return SimpleNamespace(feedback_started_ns=started_ns, deadline_ns=started_ns + 300 * 10**9,
                           feedback_parent_deadline_ns=started_ns + 200 * 10**9)


def _note(started_ns, *, feedback=CURRENT_HOST_FEEDBACK_VERSION, context=CURRENT_CONTEXT_VERSION, receipts=()):
    return Runner._execution_host_note({"feedback_version": feedback}, 2, 8, 30, _budget(started_ns), list(receipts),
                                       context, request_target=TARGET)


def test_version_41_is_restorable():
    assert CURRENT_CONTEXT_VERSION >= 41  # Source284 made 42 current.
    assert media_type(41).endswith(".v41+json") and media_type(40).endswith(".v40+json")
    assert projection_version({"context_version": 41}) == 41


def test_the_date_comes_from_the_saved_step_and_older_versions_keep_their_bytes():
    started = 1_793_000_000 * 10**9  # 2026-10-26 UTC
    v40, v41 = _note(started, context=40), _note(started)
    assert DATE.search(v40.content) is None
    assert DATE.findall(v41.content) == [time.strftime("%Y-%m-%d", time.gmtime(started // 10**9))]
    assert DATE.sub("", v41.content) == v40.content  # v41 is v40 plus the one sentence, nothing else moved.
    later = SimpleNamespace(completed_at_ns=started + DAY)  # The last saved step is a receipt a day later.
    assert DATE.findall(_note(started, receipts=[later]).content) == [
        time.strftime("%Y-%m-%d", time.gmtime((started + DAY) // 10**9))]
    assert _note(started).content == v41.content  # Same saved times, same bytes: a replay can't drift.


def test_no_date_without_a_saved_step_time_or_outside_the_trailing_block():
    assert DATE.search(_note(10**18, feedback=1).content) is None  # No saved step time below feedback 2.
    assert DATE.search(_note(10**18, feedback=4).content) is None  # Feedback 4 puts the note in the system prefix.
    sizing = _note(0)  # The workflow sizing note's stand-in time.
    assert DATE.findall(sizing.content) == ["YYYY-MM-DD"] and "1970" not in sizing.content
    assert len("YYYY-MM-DD") == len(time.strftime("%Y-%m-%d"))


def test_a_new_day_changes_only_the_last_block_and_not_the_grok_session():
    started = 1_793_000_000 * 10**9
    messages = [ModelMessage("system", "Profile rules."), ModelMessage("system", "Task permissions."),
                ModelMessage("user", "Read once."), ModelMessage("assistant", "Reading.")]
    sent = [Runner._with_host_note(SimpleNamespace(messages=messages[:3]), messages, _note(start), tail_status=True)
            for start in (started, started + DAY)]
    assert sent[0][:-1] == sent[1][:-1] and sent[0][-1] != sent[1][-1]
    assert DATE.search(sent[0][-1].content) and not any(DATE.search(m.content) for m in sent[0][:-1])
    sessions = set()
    for rows in sent:
        session = _grok_cache_session(ModelRequest("day", tuple(rows), stream=False))
        with native._grok_sessions_lock:  # Released as a finished call releases it.
            native._grok_sessions_busy.discard(session)
        sessions.add(session)
    assert len(sessions) == 1 and None not in sessions


def test_a_tool_using_turn_sends_the_date_only_in_its_last_message(tmp_path):
    env, effects = _environment(tmp_path), []
    registry = _fixture_registry(lambda _ctx, args: effects.append(args["value"]) or args)
    provider = _ScriptedProvider(env.binding.route, [
        ("", (ModelToolCall("read-once", "fixture_operation", {"value": 1}),)), ("Done.", ())])
    request = ModelRequest("utc-date", (ModelMessage("system", "Profile rules."), ModelMessage("user", "Read once.")),
                           max_output_tokens=512, stream=False)
    before = time.strftime("%Y-%m-%d", time.gmtime())
    runner, _ = _turn_runner(env, provider, registry, max_turns=4)
    assert runner.run(request).final_result.content == "Done."
    after = time.strftime("%Y-%m-%d", time.gmtime())
    for sent in provider.requests:
        assert DATE.findall(sent.messages[-1].content) in ([before], [after])
        assert not any(DATE.search(message.content) for message in sent.messages[:-1])
    history = runner._events(request.request_id)
    restarted, _ = _turn_runner(env, provider, registry, max_turns=4)
    assert restarted.run(request).final_result.content == "Done."
    assert restarted._events(request.request_id) == history and len(provider.requests) == 2 and effects == [1]
