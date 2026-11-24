"""Prior tool results survive one more step when real request space remains."""
import json
from dataclasses import replace

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    POLICY_EVENT, create_projection, digest, encoded, media_type, read_artifact,
    validate_projection,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_compact import _message
from .test_mediated_context_rollover import _call, _registry, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def _source(*, reader=False):
    creates = tuple(ModelToolCall(f"create-{i}", "create_agent", {"capsule_id": f"worker-{i}"})
                    for i in range(4))
    preview = ModelToolCall("preview", "context_read_tool_result" if reader else "preview_workflow",
                           {"result": 1, "offset": 0, "limit": 512} if reader else {})
    return [ModelMessage("system", "Exact task rules " + "x" * 4000),
            ModelMessage("user", "Plan and review the requested work."),
            ModelMessage("assistant", "", creates),
            *[_message(call, {"capsule_id": f"worker-{i}", "status": "created",
                              "description": "Exact unicode: caf\u00e9 \"agent\"\n" + "x" * 1000})
              for i, call in enumerate(creates)],
            ModelMessage("assistant", "", (preview,)),
            _message(preview, {"text": "Exact fresh result " + "y" * 900})]


def _project(store, messages, budget, version=15):
    saved = create_projection(store, messages, 2, budget, version=version)
    projected = validate_projection(store, saved, messages=messages, base_count=2, version=version)
    return saved, projected


def _receipts(messages):
    return json.loads(messages[2].content)["archived_tool_exchange"]


def test_four_created_capsules_survive_preview_without_old_calls_or_lost_receipts(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source()
    saved, current = _project(store, messages, 20000)
    _, old = _project(store, messages, 20000, version=14)
    assert current[:2] == messages[:2] and current[-2:] == messages[-2:]
    assert not current[2].tool_calls
    for index, (retained, legacy) in enumerate(zip(_receipts(current), _receipts(old), strict=True)):
        original = json.loads(messages[index + 3].content)
        assert retained["exact_tool_result"] == original["result"]
        assert {k: v for k, v in retained.items() if k != "exact_tool_result"} == legacy
        assert retained["receipt"] == original["receipt"] and retained["result"] is None
        assert retained["status"] == original["status"]
        reference, exact = validate_projection(store, saved, version=15)[index + 1]
        assert json.loads(read_artifact(store, reference, version=15)) == exact
        assert json.loads(exact["content"])["tool_result"] == messages[index + 3].as_dict()
    assert all("exact_tool_result" not in receipt for receipt in _receipts(old))


@pytest.mark.parametrize("reader", [False, True])
def test_exact_prior_results_yield_to_fresh_or_reader_capacity(tmp_path, reader):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source(reader=reader)
    _, minimal = _project(store, messages, 20000, version=14)
    budget = len(encoded([message.as_dict() for message in minimal]))
    _, current = _project(store, messages, budget)
    assert current == minimal
    assert current[-2:] == messages[-2:]
    assert all("exact_tool_result" not in receipt for receipt in _receipts(current))


def test_one_fitting_body_is_whole_and_newest_first(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source()
    _, minimal = _project(store, messages, 20000, version=14)
    rows = [message.as_dict() for message in minimal]
    body = json.loads(rows[2]["content"])
    body["archived_tool_exchange"][-1]["exact_tool_result"] = json.loads(messages[6].content)["result"]
    rows[2]["content"] = encoded(body).decode()
    budget = len(encoded(rows))
    _, current = _project(store, messages, budget)
    assert ["exact_tool_result" in receipt for receipt in _receipts(current)] == [False, False, False, True]
    assert len(encoded([message.as_dict() for message in current])) == budget
    assert _receipts(current)[-1]["exact_tool_result"] == json.loads(messages[6].content)["result"]


def test_rehashed_fabricated_result_is_rejected_by_projection_reconstruction(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source()
    saved, _ = _project(store, messages, 20000)
    rows = json.loads(read_artifact(store, saved["projection_artifact"], version=15))
    body = json.loads(rows[2]["content"])
    body["archived_tool_exchange"][0]["exact_tool_result"]["capsule_id"] = "fabricated"
    rows[2]["content"] = encoded(body).decode()
    tampered = {**saved, "projection_artifact": store.put_bytes(encoded(rows), media_type=media_type(15)).as_dict(),
                "projection_sha256": digest(rows)}
    with pytest.raises(ValueError, match="exact allowed replacements"):
        validate_projection(store, tampered, messages=messages, version=15)


def test_full_source_result_does_not_get_a_duplicate_observed_read(tmp_path):
    from .test_context_source_retention import source
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = source()
    _, current = _project(store, messages, 15000)
    receipt = _receipts(current)[0]
    assert receipt["exact_tool_result"] == json.loads(messages[3].content)["result"]
    assert "observed_read" not in receipt


@pytest.mark.parametrize("version", [14, 15])
def test_real_runner_retains_only_new_policy_results_and_replays_without_effects(tmp_path, monkeypatch, version):
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", version)
    env = _environment(tmp_path)
    results = {1: {"capsule_id": "created-worker", "details": "x" * 45000},
               2: {"preview": "ready"}}
    effects = []
    registry = _registry(lambda _context, args: effects.append(args["value"]) or results[args["value"]])
    provider = _ScriptedProvider(env.binding.route, [
        ("", (_call(1),)), ("", (_call(2),)), ("Completed using the saved results.", ()),
    ])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(env, provider, registry)
    request = replace(_request("retain-completed-result"), max_output_tokens=1024, messages=(
        ModelMessage("system", "Preserve these exact constraints. " + "x" * 25000),
        ModelMessage("user", "Use the results once, then finish."),
    ))
    runner.run(request)
    final = provider.requests[-1]
    archived = [json.loads(m.content)["archived_tool_exchange"] for m in final.messages
                if m.role == "assistant" and "archived_tool_exchange" in m.content]
    assert archived and ("exact_tool_result" in archived[0][0]) == (version == 15)
    if version == 15:
        assert archived[0][0]["exact_tool_result"] == results[1]
    assert all(call.call_id != "call-1" for message in final.messages for call in message.tool_calls)
    for sent in provider.requests:
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent),
                                            sent.max_output_tokens) <= provider.context_tokens
    assert effects == [1, 2]
    assert next(e for e in runner._events(request.request_id) if e.event_type == POLICY_EVENT).payload["context_version"] == version
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).replayed and len(provider.requests) == 3 and effects == [1, 2]
