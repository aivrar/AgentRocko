"""A batch of large exact reader pages must shorten to fit the next request, never end the turn.

Live failure (grok-4.6 via the Grok CLI, 32768-token window and ceiling): one turn issued three
parallel context reads asking for 32768 + 8000 + 8000 characters. The next request's message budget
(~31 KB) could not hold those protected pages, create_projection raised
ContextRolloverCapacityError and the turn failed with context_budget_exhausted.
"""
import json
from dataclasses import replace

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_context_rollover import (
    READ_TOOL_NAME, ROLLOVER_EVENT, SHORTENED_PAGE_NOTE, ContextRolloverCapacityError,
    create_projection, encoded, read_artifact, remember_shown_reader_ends, validate_projection,
)
from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRoute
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


def test_sixth_grok_batch_allocates_recall_after_mixed_discovery_history(tmp_path):
    route = ModelRoute("xai.grok-cli", "https://x.ai/cli", "grok-4.6", "remote_allowed", native_cli=True)
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind(
        env.binding.phase, route, core_system_prompt="Read the saved evidence."))
    registry = default_mediated_tool_registry(include_model_discovery=True)
    provider = _ScriptedProvider(route, [])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(env, provider, registry)
    base = replace(_request("grok-discovery-and-recall"), messages=(
        ModelMessage("system", "Exact instructions. " + "x" * 64000),
        ModelMessage("user", "Read the saved evidence."),
    ), max_output_tokens=2048)
    messages = list(base.messages)
    for turn in range(1, 6):
        discovery = tuple(ModelToolCall(f"turn-{turn}-discovery-{i:032d}", name, args)
                          for i, (name, args) in enumerate((
                              ("tool_schema", {"tool_id": "application.connectors.invoke"}),
                              ("tool_catalog_page", {"query": "github"}),
                              ("tool_schema", {"tool_id": "application.connectors.invoke.effects"}),
                              ("tool_catalog_page", {"query": "connectors.invoke"}),
                          )))
        reads = tuple(ModelToolCall(f"turn-{turn}-recall-{i:032d}", READ_TOOL_NAME,
                                    {"result": i + 1, "offset": 0, "limit": 8000}) for i in range(2))
        messages.append(ModelMessage("assistant", "", (*discovery, *reads)))
        messages.extend(_message(call, {"description": "d" * 2500}) for call in discovery)
        messages.extend(_message(call, _page(0, 8000)) for call in reads)
    first_tool_result = messages[3]
    calls = tuple(ModelToolCall(f"final-recall-{i:032d}", READ_TOOL_NAME,
                                {"result": i + 1, "offset": 8000, "limit": 8000}) for i in range(5))
    messages.append(ModelMessage("assistant", "", calls))
    pages = {call.call_id: _page(8000, 8000) for call in calls}

    lengths = runner._allocate_reader_pages(base, messages, calls, pages, set(), context_version=46, host_note=None)
    assert runner.context_tokens == runner.context_ceiling == 32768
    assert len(lengths) == 5 and min(lengths.values()) > 1
    for call in calls:
        length = lengths[call.call_id]
        messages.append(_message(call, _page(8000, length)))
    budget = runner._context_message_budget(base, messages, set(), context_version=46)
    projection = create_projection(env.artifact_store, messages, len(base.messages), budget, version=46)
    projected = validate_projection(env.artifact_store, projection, messages=messages, version=46)
    assert projected[-6:] == messages[-6:]
    manifest = json.loads(read_artifact(env.artifact_store, projection["source_manifest"], version=46))
    assert manifest["compacted_archived_reads"] is True
    archived = validate_projection(env.artifact_store, projection, version=46)
    assert json.loads(archived[1][1]["content"])["tool_result"] == first_tool_result.as_dict()
    folded = next(receipt["folded_context_reads"] for row in projected if '"folded_context_reads"' in row.content
                  for receipt in json.loads(row.content)["archived_tool_exchange"] if "folded_context_reads" in receipt)
    assert folded["ranges"] == [[0, 8000]] and folded["next_offset"] == 8000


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


def test_grok_recall_page_tightens_projection_after_exact_request_overflow(tmp_path, monkeypatch):
    route = ModelRoute("xai.grok-cli", "https://x.ai/cli", "grok-4.6", "remote_allowed", native_cli=True)
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind(
        env.binding.phase, route, core_system_prompt="Read the saved evidence and report."))
    registry = MediatedToolRegistry()
    discovery = default_mediated_tool_registry(include_model_discovery=True)
    catalog = discovery.resolve("tool.catalog_page", "1.0.0")
    registry.register(catalog.definition, catalog.handler)
    lookup = discovery.resolve("tool.schema", "1.0.0")
    registry.register(lookup.definition,
                      lambda ctx, args: {"tool": registry.schema(args["tool_id"], ctx.routing_binding)})
    source = ('evidence \\"\n' + "x" * 25) * 1250
    results = ["x" * 12000] * 4 + [source, "ok", "ok"]
    evidence = _registry(lambda _ctx, args: {"text": results[args["value"] - 1]})
    entry = evidence.resolve("fixture.operation", "1.0.0")
    schema = entry.definition.as_dict()["argument_schema"]
    schema["properties"].update({f"extra{i}": {"type": "string", "description": "x" * 1000} for i in range(13)})
    registry.register(replace(entry.definition, argument_schema=schema), entry.handler)
    registry.register(replace(entry.definition, tool_id="fixture.large", argument_schema={
        "type": "object", "additionalProperties": False,
        "properties": {f"field{i}": {"type": "string", "description": "x" * 1000} for i in range(10)},
        "required": [],
    }), entry.handler)
    registry.seal()
    recall = ModelToolCall("recall", READ_TOOL_NAME, {"limit": 32768, "offset": 0, "result": 5, "view": "auto"})
    lookup_call = ModelToolCall("lookup", "tool_schema", {"tool_id": "fixture.large"})
    provider = _ScriptedProvider(route, [("", tuple(_call(i) for i in range(1, 6))),
                                        ("", (recall, lookup_call, _call(6), _call(7))), ("done", ())])
    provider.context_tokens = provider.model_context_tokens = 32768
    runner, _ = _turn_runner(env, provider, registry)
    runner.required_tool_ids = ("fixture.operation",)
    # Keep the live allocation and a stable status length while exercising the real catalog and serializer.
    host_note = ModelMessage("user", "Host status. " + "n" * 1044)
    monkeypatch.setattr(runner, "_execution_host_note", lambda *args, **kwargs: host_note)
    monkeypatch.setattr(runner, "_allocate_reader_pages", lambda _base, _messages, _calls, pages, _promoted, **kwargs:
                        {call_id: len(page["text"]) for call_id, page in pages.items()})
    request = replace(_request("grok-recall-request-capacity"), messages=(
        ModelMessage("system", "Exact task and constraints. " + "x" * 12930),
        ModelMessage("user", "Read the saved evidence and report."),
    ), max_output_tokens=2048)
    phase_call = runner._context_call
    budget_body = runner._budget_body
    wire_request = None
    projections = {}
    refused = []

    def track_budget_body(candidate):
        nonlocal wire_request
        raw = budget_body(candidate)
        wire_request = candidate, raw
        return raw

    def track_projection(run_id, turn, phase, function, *args, **kwargs):
        try:
            result = phase_call(run_id, turn, phase, function, *args, **kwargs)
        except ModelProviderError as error:
            if turn == 3 and phase in {"projected_catalog_fit", "fallback_catalog_fit"}:
                refused.append((phase, error, wire_request))
            raise
        if turn == 3 and phase in {"projection_validate", "fallback_projection_validate"}:
            projections[phase] = (args[1], kwargs["messages"], result)
        return result

    monkeypatch.setattr(runner, "_budget_body", track_budget_body)
    monkeypatch.setattr(runner, "_context_call", track_projection)
    outcome = runner.run(request)
    assert outcome.final_result.content == "done" and outcome.tool_call_count == 9
    assert len(provider.requests) == 3

    phase, error, (rejected_request, raw) = refused[0]
    assert phase == "projected_catalog_fit" and error.code == "context_budget_exhausted"
    assert str(error) == "exact request, required schemas and answer reserve exceed context capacity"
    assert rejected_request.messages[-1] == host_note
    assert rejected_request.max_output_tokens == request.max_output_tokens
    assert runner._estimate_tokens(raw, rejected_request.max_output_tokens) > 32768
    assert runner.context_tokens == runner.context_ceiling == 32768

    initial, messages, projected = projections["projection_validate"]
    assert initial["message_budget_bytes"] == 72757
    assert len(encoded([message.as_dict() for message in projected])) <= 72757
    original = next(json.loads(message.content) for message in projected if message.tool_call_id == recall.call_id)
    assert len(original["result"]["text"]) == 32768

    turn_two, turn_three = [event.payload for event in runner._events(request.request_id)
                            if event.event_type == ROLLOVER_EVENT]
    accepted, _, shown = projections["fallback_projection_validate"]
    assert turn_two["turn"] == 2 and turn_two["message_budget_bytes"] == 72757
    assert turn_three == accepted and turn_three["turn"] == 3
    assert 0 < turn_three["message_budget_bytes"] < 72757
    assert validate_projection(env.artifact_store, turn_three, messages=messages,
                               base_count=len(request.messages), version=46) == shown
    assert tuple(shown) + (host_note,) == provider.requests[2].messages
    shortened = next(json.loads(message.content) for message in shown if message.tool_call_id == recall.call_id)
    page = shortened["result"]
    assert page["context_note"] == SHORTENED_PAGE_NOTE and 0 < page["next_offset"] < 32768
    assert page["text"] == original["result"]["text"][:page["next_offset"]]
    assert shortened["receipt"] == original["receipt"]
    outgoing = provider.requests[2]
    assert runner._estimate_tokens(budget_body(outgoing), outgoing.max_output_tokens) <= 32768

    restarted, _ = _turn_runner(env, provider, registry)
    restarted.required_tool_ids = runner.required_tool_ids
    assert restarted.run(request).replayed
    assert len(provider.requests) == 3
