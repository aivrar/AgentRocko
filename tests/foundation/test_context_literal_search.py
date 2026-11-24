"""Exact archived-result search saves paging without widening archive authority."""
import json
import stat
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_context_rollover import (
    CURRENT_CONTEXT_VERSION, READ_TOOL_ID, READ_TOOL_NAME, ROLLOVER_EVENT, digest, encoded,
    read_artifact, validate_projection,
)
from agent_rocko.mediated_context_tools import context_read_definitions
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from .test_mediated_context_rollover import _call, _registry, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


NEEDLE = "FAIL case_late: expected=41 actual=17"
LOG = "unchanged diagnostic line; " * 2100 + NEEDLE + "\n" + "tail; " * 1200


def setup(tmp_path, calls, *, context=16384):
    env = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _ctx, args: effects.append(args["value"]) or {"log": LOG})
    provider = _ScriptedProvider(env.binding.route, [("", (_call(1),)), ("", tuple(calls)), ("done", ())])
    provider.context_tokens = context
    runner, _ = _turn_runner(env, provider, registry)
    return env, provider, registry, runner, _request("exact-search"), effects


def search(call_id="find", **overrides):
    return ModelToolCall(call_id, READ_TOOL_NAME,
                        {"result": 1, "offset": 0, "limit": 512, "find": NEEDLE, **overrides})


def pages(provider):
    return {message.tool_call_id: json.loads(message.content)
            for message in provider.requests[-1].messages
            if message.role == "tool" and message.tool_call_id != "call-1"}


def exact_archive(env, runner, request):
    event = next(e for e in runner._events(request.request_id) if e.event_type == ROLLOVER_EVENT)
    version = event.payload["context_version"]
    reference = validate_projection(env.artifact_store, event.payload, version=version)[1][0]
    text = json.loads(read_artifact(env.artifact_store, reference, version=version))["content"]
    return event, reference, text


def test_search_recovers_interior_fact_with_one_small_exact_page_and_replays(tmp_path):
    env, provider, registry, runner, request, effects = setup(tmp_path, [search()])
    outcome = runner.run(request)
    page = pages(provider)["find"]["result"]
    _event, _reference, exact = exact_archive(env, runner, request)
    assert page["match_found"] and page["search_offset"] == 0
    assert page["offset"] == exact.index(NEEDLE) > 49152
    assert page["text"] == exact[page["offset"]:page["next_offset"]]
    assert NEEDLE in page["text"] and len(encoded(page)) <= 4096
    assert len(exact.encode()) >= 60 * 1024
    # Original paging would need at least this many requests to reach the same fact.
    assert page["offset"] // 2048 + 1 >= 24
    assert effects == [1] and outcome.tool_call_count == 2
    for sent in provider.requests:
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= 16384
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).replayed and len(provider.requests) == 3 and effects == [1]


def test_literal_miss_and_end_offset_are_terminal_without_case_or_regex_guessing(tmp_path):
    env, provider, _registry_value, runner, request, _effects = setup(tmp_path, [
        search("lower", find=NEEDLE.lower()), search("regex", find="FAIL.*expected"),
    ])
    runner.run(request)
    _event, _reference, exact = exact_archive(env, runner, request)
    for payload in pages(provider).values():
        page = payload["result"]
        assert page["match_found"] is False
        assert page["text"] == "" and page["offset"] == len(exact)
        assert page["next_offset"] is None and page["complete"] is True


def test_match_can_continue_without_search_after_a_clipped_page(tmp_path):
    env, provider, _registry_value, runner, request, _effects = setup(tmp_path, [search(limit=1)])
    runner.run(request)
    page = pages(provider)["find"]["result"]
    assert page["text"] == NEEDLE[:1] and page["match_found"]
    event, _reference, exact = exact_archive(env, runner, request)
    reader = runner._context_reader(request.request_id, event.payload["base_request_sha256"], context_version=event.payload["context_version"])
    handler = reader.registry.resolve(READ_TOOL_ID, context_read_definitions()[event.payload["context_version"]].version).handler
    context = SimpleNamespace(workload_id=runner.workload.workload_id)
    follow = handler(context, {"result": 1, "offset": page["next_offset"], "limit": 512})
    assert page["text"] + follow["text"] == exact[page["offset"]:follow["next_offset"]]
    assert (page["text"] + follow["text"]).startswith(NEEDLE)
    assert "match_found" not in follow


def test_search_has_no_access_to_an_unarchived_result_or_other_run(tmp_path):
    env, provider, _registry_value, runner, request, _effects = setup(tmp_path, [search(result=64)])
    runner.run(request)
    assert pages(provider)["find"]["status"] == "failed"
    assert "not archived" in pages(provider)["find"]["failure"]
    other = _request("other-run")
    version = runner._initialize_context_policy(other.request_id, digest(other.as_dict()))
    reader = runner._context_reader(other.request_id, digest(other.as_dict()), context_version=version)
    with pytest.raises(ValueError, match="not archived"):
        reader.registry.resolve(READ_TOOL_ID, context_read_definitions()[version].version).handler(
            SimpleNamespace(workload_id=runner.workload.workload_id), search().arguments)


@pytest.mark.parametrize("version", [13, 14])
def test_prepared_search_restart_preserves_exact_page_without_repeating_source(tmp_path, monkeypatch, version):
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", version)
    call = search() if version == 14 else ModelToolCall("read", READ_TOOL_NAME, {"result": 1, "offset": 0, "limit": 512})
    env, provider, registry, runner, request, effects = setup(tmp_path, [call])
    original = MediatedToolExecutor.execute
    saved = []
    class Interrupted(BaseException):
        pass
    def execute(self, invocation, *args, **kwargs):
        result = original(self, invocation, *args, **kwargs)
        if invocation.tool_id == READ_TOOL_ID and not saved:
            saved.append(result.receipt.terminal_event_hash)
            raise Interrupted()
        return result
    monkeypatch.setattr(MediatedToolExecutor, "execute", execute)
    with pytest.raises(Interrupted):
        runner.run(request)
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", CURRENT_CONTEXT_VERSION)
    resumed, _ = _turn_runner(env, provider, registry)
    outcome = resumed.run(request)
    assert effects == [1] and len(provider.requests) == 3
    assert next(r for r in outcome.tool_receipts if r.terminal_event_hash == saved[0]).replayed
    assert ("find" in next(tool for tool in provider.requests[-1].tools if tool.name == READ_TOOL_NAME).parameters["properties"]) == (version == 14)
    if version == 14:
        assert NEEDLE in pages(provider)["find"]["result"]["text"]


def test_search_rechecks_exact_artifact_bytes(tmp_path):
    env, provider, _registry_value, runner, request, _effects = setup(tmp_path, [search()])
    runner.run(request)
    event, reference, _text = exact_archive(env, runner, request)
    reader = runner._context_reader(request.request_id, event.payload["base_request_sha256"], context_version=event.payload["context_version"])
    handler = reader.registry.resolve(READ_TOOL_ID, context_read_definitions()[event.payload["context_version"]].version).handler
    context = SimpleNamespace(workload_id=runner.workload.workload_id)
    assert handler(context, search().arguments)["match_found"]
    path = env.artifact_store.root / reference["relative_path"]
    path.chmod(stat.S_IWRITE | stat.S_IREAD)
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="integrity"):
        handler(context, search().arguments)


@pytest.mark.parametrize("find", ["", "x" * 257, 42])
def test_invalid_search_rejected_before_reader(tmp_path, find):
    _env, provider, _registry_value, runner, request, _effects = setup(tmp_path, [search(find=find)])
    runner.run(request)
    payload = pages(provider)["find"]
    assert payload["status"] == "failed"
    assert payload["receipt"]["error_code"] == "invalid_arguments"


def test_search_metadata_and_offsets_survive_actual_context_page_allocation(tmp_path):
    env, provider, _registry_value, runner, request, _effects = setup(tmp_path,
        [search(str(index), offset=index, limit=2048) for index in range(4)], context=8192)
    request = replace(request, messages=(
        ModelMessage("system", "Preserve instructions. " + "x" * 6500),
        ModelMessage("user", "Find the failure in the saved diagnostic.")), max_output_tokens=2048)
    runner.run(request)
    _event, _reference, exact = exact_archive(env, runner, request)
    found = [value["result"] for value in pages(provider).values()]
    assert len(found) == 4 and any(len(page["text"]) < 2048 for page in found)
    for index, page in enumerate(found):
        assert page["match_found"] and page["search_offset"] == index
        assert page["offset"] == exact.index(NEEDLE)
        assert page["text"] == exact[page["offset"]:page["next_offset"]]
        assert 0 < len(page["text"]) <= 2048
    for sent in provider.requests:
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= 8192


def test_older_reader_schema_remains_without_search():
    definitions = context_read_definitions()
    assert all("find" not in definitions[v].argument_schema["properties"] for v in range(1, 14))
    assert "find" in definitions[14].argument_schema["properties"]
