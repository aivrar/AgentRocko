"""A batch of large exact reader pages must shorten to fit the next request, never end the turn.

Live failure (grok-4.6 via the Grok CLI, 32768-token window and ceiling): one turn issued three
parallel context reads asking for 32768 + 8000 + 8000 characters. The next request's message budget
(~31 KB) could not hold those protected pages, create_projection raised
ContextRolloverCapacityError and the turn failed with context_budget_exhausted.
"""
import json
from dataclasses import replace

import pytest

from agent_rocko.mediated_context_rollover import (
    READ_TOOL_NAME, ROLLOVER_EVENT, SHORTENED_PAGE_NOTE, ContextRolloverCapacityError,
    create_projection, encoded, read_artifact, remember_shown_reader_ends, validate_projection,
)
from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_rollover import _call, _registry, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner

SOURCE = "".join(f"line {number:05d} of the saved evidence\n" for number in range(4000))  # ~132K characters
BATCH = ((0, 32768), (32768, 8000), (40768, 8000))


def _message(call, result, *, status="succeeded"):
    return ModelMessage("tool", encoded({
        "schema_version": "1.0.0", "status": status, "result": result,
        "receipt": {"invocation_sha256": "1" * 64, "terminal_event_hash": "2" * 64,
                    "result_artifact_id": "sha256:" + "3" * 64, "error_code": None},
    }).decode(), tool_call_id=call.call_id)


def _page(offset, limit):
    end = min(len(SOURCE), offset + limit)
    return {"result": 1, "view": "exchange", "tool_call_id": "call-1", "text": SOURCE[offset:end],
            "offset": offset, "next_offset": end if end < len(SOURCE) else None,
            "total_characters": len(SOURCE), "complete": end == len(SOURCE)}


def _batch_transcript():
    first = _call(1)
    messages = [ModelMessage("system", "Exact task and constraints. " + "x" * 4000),
                ModelMessage("assistant", "", (first,)), _message(first, {"text": SOURCE})]
    reads = tuple(ModelToolCall(f"read-{offset}", READ_TOOL_NAME, {"result": 1, "offset": offset, "limit": limit})
                  for offset, limit in BATCH)
    messages.append(ModelMessage("assistant", "", reads))
    messages.extend(_message(call, _page(offset, limit)) for call, (offset, limit) in zip(reads, BATCH))
    return messages


def test_oversized_reader_batch_shortens_every_page_and_validates_exactly(tmp_path):
    store = _environment(tmp_path).artifact_store
    messages = _batch_transcript()
    budget = 31 * 1024
    assert sum(limit for _offset, limit in BATCH) > budget
    # Saved policies before v46 keep their original failure.
    with pytest.raises(ContextRolloverCapacityError, match="latest exact reader"):
        create_projection(store, messages, 1, budget, version=45)
    projection = create_projection(store, messages, 1, budget, version=46)
    projected = validate_projection(store, projection, messages=messages, base_count=1, version=46)
    assert len(encoded([message.as_dict() for message in projected])) <= budget
    # The real assistant batch stays, with every call answered in order.
    assert projected[-4] == messages[-4]
    assert [message.tool_call_id for message in projected[-3:]] == [call.call_id for call in messages[-4].tool_calls]
    for original, shown in zip(messages[-3:], projected[-3:]):
        before, after = json.loads(original.content), json.loads(shown.content)
        assert after["receipt"] == before["receipt"] and after["status"] == "succeeded"
        page = after["result"]
        # Exact leading text of the same saved result; next_offset continues it.
        assert page["text"] == SOURCE[page["offset"]:page["offset"] + len(page["text"])]
        if len(page["text"]) < len(before["result"]["text"]):
            assert page["next_offset"] == page["offset"] + len(page["text"])
            assert page["complete"] is False and page["context_note"] == SHORTENED_PAGE_NOTE
    pages = [json.loads(message.content)["result"] for message in projected[-3:]]
    assert len(pages[0]["text"]) < 32768 and all(page["text"] for page in pages)
    # The earlier full source is archived with exact recall, not lost.
    archived = validate_projection(store, projection, version=46)
    reference, row = archived[1]
    assert json.loads(read_artifact(store, reference, version=46)) == row
    assert json.loads(row["content"])["tool_result"] == messages[2].as_dict()


def test_batch_that_already_fits_is_unchanged(tmp_path):
    store = _environment(tmp_path).artifact_store
    messages = _batch_transcript()
    projection = create_projection(store, messages, 1, 200 * 1024, version=46)
    if projection is not None:
        projected = validate_projection(store, projection, messages=messages, base_count=1, version=46)
        assert projected[-3:] == messages[-3:]


def test_short_page_stays_whole_when_the_shortening_note_costs_more(tmp_path):
    store = _environment(tmp_path).artifact_store
    long_read = ModelToolCall("a", READ_TOOL_NAME, {"result": 1, "limit": 8000})
    short_read = ModelToolCall("b", READ_TOOL_NAME, {"result": 1, "offset": 20})
    assistant = ModelMessage("assistant", "", (long_read, short_read))
    short = _message(short_read, _page(20, 2))
    empty_long = _message(long_read, {**_page(0, 8000), "text": "", "next_offset": 0,
                                      "context_note": SHORTENED_PAGE_NOTE})
    empty_short = _message(short_read, {**_page(20, 2), "text": "", "next_offset": 20,
                                        "context_note": SHORTENED_PAGE_NOTE})

    def size(messages):
        return len(encoded([message.as_dict() for message in messages]))

    budget = 1591
    base = ModelMessage("system", "x")
    base = replace(base, content="x" * (budget + 1 - size([base, assistant, empty_long, short])))
    assert size([base, assistant, empty_long, short]) == budget
    assert size([base, assistant, empty_long, empty_short]) == 1678
    messages = [base, assistant, _message(long_read, _page(0, 8000)), short]
    projection = create_projection(store, messages, 1, budget, version=46)
    assert validate_projection(store, projection, messages=messages, version=46) == [base, assistant, empty_long, short]


def test_later_fold_uses_the_shown_ranges_of_shortened_pages(tmp_path):
    store = _environment(tmp_path).artifact_store
    messages = _batch_transcript()
    budget = 31 * 1024
    projection = create_projection(store, messages, 1, budget, version=46)
    shown = validate_projection(store, projection, messages=messages, version=46)
    reader_ends = {}
    remember_shown_reader_ends(shown[1:], reader_ends)
    pages = [json.loads(message.content)["result"] for message in shown[-3:]]
    ranges = [[page["offset"], page["offset"] + len(page["text"])] for page in pages]
    assert ranges[0][1] < BATCH[0][1]

    call = _call(2)
    messages += [ModelMessage("assistant", "", (call,)), _message(call, {"text": "next action"})]
    projection = create_projection(store, messages, 1, budget, version=46, reader_ends=reader_ends)
    shown = validate_projection(store, projection, messages=messages, version=46)
    fold, = [json.loads(message.content)["folded_context_reads"] for message in shown
             if '"folded_context_reads"' in message.content]
    assert fold["ranges"] == ranges
    assert fold["characters_read"] == sum(end - start for start, end in ranges)
    assert fold["next_offset"] == ranges[0][1]


def test_irreducible_required_context_still_reports_capacity(tmp_path):
    store = _environment(tmp_path).artifact_store
    with pytest.raises(ContextRolloverCapacityError, match="latest exact reader"):
        create_projection(store, _batch_transcript(), 1, 3000, version=46)


def test_grok_window_reader_batch_continues_to_the_next_turn(tmp_path, monkeypatch):
    """Runner path: 32768-token window and ceiling, three parallel reads granted 32768 + 8000 + 8000
    characters by an allocation that no longer matches the next request (the live drift)."""
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", 46)

    def stale_allocation(self, base, messages, calls, pages, promoted_tool_ids, *, context_version,
                         host_note, counted_budget=None):
        return {call.call_id: len(pages[call.call_id]["text"]) for call in calls if call.call_id in pages}

    monkeypatch.setattr(MediatedModelToolTurnRunner, "_allocate_reader_pages", stale_allocation)
    env = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _ctx, args: effects.append(args["value"]) or {"text": SOURCE})
    reads = tuple(ModelToolCall(f"read-{offset}", READ_TOOL_NAME, {"result": 1, "offset": offset, "limit": limit})
                  for offset, limit in BATCH)
    followup = ModelToolCall("followup", READ_TOOL_NAME, {"result": 1, "offset": 49000, "limit": 100})
    provider = _ScriptedProvider(env.binding.route, [("", (_call(1),)), ("", reads), ("", (followup,)), ("done", ())])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(env, provider, registry)
    # A large instruction block leaves ~30 KB for history, as on the live route.
    request = replace(_request("grok-reader-batch"), messages=(
        ModelMessage("system", "Exact instructions and tool guidance. " + "x" * 50000),
        ModelMessage("user", "Read the saved evidence and report."),
    ), max_output_tokens=4096)
    outcome = runner.run(request)
    assert outcome.tool_call_count == 5 and effects == [1]
    assert len(provider.requests) == 4
    after_reads = provider.requests[2]
    pages = {message.tool_call_id: json.loads(message.content)["result"]
             for message in after_reads.messages if message.role == "tool" and message.tool_call_id.startswith("read-")}
    assert set(pages) == {call.call_id for call in reads}
    assert any(page.get("context_note") == SHORTENED_PAGE_NOTE for page in pages.values())
    for call in reads:
        page = pages[call.call_id]
        end = page["offset"] + len(page["text"])
        assert page["next_offset"] == (end if end < page["total_characters"] else None)
    calls = [call.call_id for message in after_reads.messages for call in message.tool_calls]
    assert [message.tool_call_id for message in after_reads.messages if message.role == "tool"] == calls
    fold, = [json.loads(message.content)["folded_context_reads"] for message in provider.requests[-1].messages
             if '"folded_context_reads"' in message.content]
    assert fold["next_offset"] == pages[reads[0].call_id]["next_offset"]
    assert any(event.event_type == ROLLOVER_EVENT for event in runner._events(request.request_id))
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).replayed
    assert len(provider.requests) == 4 and effects == [1]
