"""Source284: a chat inside its tool-call allowance never fails archived-result numbering (context version 42).

PROBE283 (2026-11-07) died on its 65th tool result: owner chats may make 128 calls, but versions up to 41 number
only 64 results, so every projection raised and the turn ended "context source integrity verification failed"
with no answer. V42 numbers every result a legal source can hold; v41 keeps 64 so saved runs replay exactly."""
import hashlib
import json

import pytest

from agent_rocko import mediated_model_tools
from agent_rocko.harness_artifacts import ImmutableHarnessArtifact, ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    CURRENT_CONTEXT_VERSION, MAX_CONTEXT_SOURCE_ROWS, _exchange_projection, create_projection, eligible_indexes,
    media_type, minimum_projection_rows, projection_version, result_number_limit, validate_projection)
from agent_rocko.mediated_context_tools import context_read_definitions
from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
from agent_rocko.mediated_model_tools import (
    MAX_OWNER_CHAT_MODEL_TURNS, MAX_OWNER_CHAT_TOOL_CALLS, MediatedModelToolTurnIndeterminate,
    MediatedModelToolWorkload)
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall

from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider


def test_version_42_is_current_and_numbers_everything_a_source_can_hold():
    assert CURRENT_CONTEXT_VERSION >= 42 and media_type(42).endswith(".v42+json")  # Source349a made 43 current.
    assert projection_version({"context_version": 42}) == 42
    assert result_number_limit(41) == 64 and result_number_limit(2) == 64  # Saved runs keep their bound.
    assert result_number_limit(42) == MAX_CONTEXT_SOURCE_ROWS - 1  # Every row past the one base message.
    # The bound the run itself grants must fit inside what can be numbered and held, or a long chat dies again.
    assert MAX_OWNER_CHAT_TOOL_CALLS <= result_number_limit(CURRENT_CONTEXT_VERSION)
    assert 1 + MAX_OWNER_CHAT_MODEL_TURNS + MAX_OWNER_CHAT_TOOL_CALLS <= MAX_CONTEXT_SOURCE_ROWS
    definitions = context_read_definitions()
    assert definitions[42].definition_sha256 == definitions[41].definition_sha256  # The reader is unchanged.
    assert definitions[42].as_dict()["argument_schema"]["properties"]["result"]["maximum"] >= result_number_limit(42)
    with pytest.raises(ValueError, match="unsupported context version"):
        result_number_limit(CURRENT_CONTEXT_VERSION + 1)  # Source349a: 43 is a version now.


def _source(results, per_turn=10, size=40):
    rows, number = [ModelMessage("user", "Check everything.")], 0
    while number < results:
        ids = [f"call-{index}" for index in range(number, min(results, number + per_turn))]
        rows.append(ModelMessage("assistant", "", tuple(ModelToolCall(i, "fixture_operation", {"value": 1})
                                                         for i in ids)))
        for call_id in ids:
            rows.append(ModelMessage("tool", json.dumps({"receipt": {"id": call_id}, "status": "succeeded",
                                                         "result": {"value": "x" * size}}), tool_call_id=call_id))
        number += len(ids)
    return rows


def _archived_numbers(rows):
    numbers = []
    for row in rows:
        if row["role"] == "tool":
            numbers.append(json.loads(row["content"])["archived_result"]["result"])
        elif row["role"] == "assistant" and row["content"].startswith("{"):
            numbers += [item["archived_result"]["result"]
                        for item in json.loads(row["content"])["archived_tool_exchange"]]
    return numbers


@pytest.mark.parametrize("results", [64, 65, 128, 200])
def test_the_smallest_projection_numbers_every_result_in_order(results):
    source = _source(results)
    projected = minimum_projection_rows(source, 1, version=42)
    assert _archived_numbers(projected) == list(range(1, results + 1))
    if results > 64:
        with pytest.raises(ValueError, match="invalid archived result number"):
            minimum_projection_rows(source, 1, version=41)  # The old bound, kept for replay, is what failed.
    else:
        assert _archived_numbers(minimum_projection_rows(source, 1, version=41)) == list(range(1, 65))


def _one_group(results):
    """One assistant row holding every call: the most results a 256-row source can carry (254)."""
    rows = [message.as_dict() for message in _source(results, per_turn=32)]
    calls = [call for row in rows if row["role"] == "assistant" for call in row["tool_calls"]]
    return [rows[0], {"role": "assistant", "content": "", "tool_calls": calls}] + [
        row for row in rows if row["role"] == "tool"]


def test_row_bound_edges_largest_valid_source_and_first_invalid_one():
    # 255 numbers exist, but a base row and an assistant row always count: at most 254 results are reachable.
    widest = _one_group(254)
    assert len(widest) == MAX_CONTEXT_SOURCE_ROWS and len(eligible_indexes(widest, 1)) == 254
    projected, archived = _exchange_projection(widest, 1, eligible_indexes(widest, 1), 42)
    assert sorted(archived) == list(range(1, 255)) and _archived_numbers(projected) == list(range(1, 255))
    with pytest.raises(ValueError, match="message count is invalid"):
        eligible_indexes(_one_group(255), 1)
    # Through real messages (at most 32 calls each) the largest valid source is 247 results in 256 rows.
    largest = _source(247, per_turn=32)
    assert len(largest) == MAX_CONTEXT_SOURCE_ROWS
    assert _archived_numbers(minimum_projection_rows(largest, 1, version=42)) == list(range(1, 248))
    first_invalid = _source(248, per_turn=32)
    assert len(first_invalid) == MAX_CONTEXT_SOURCE_ROWS + 1
    with pytest.raises(ValueError, match="message count is invalid"):
        minimum_projection_rows(first_invalid, 1, version=42)


# Captured from the tree before Source284 (S284-golden-probe.py, S284-golden-pre.json, S284-policy-pre.txt).
GOLDEN_V41_READER = "d775368cd8a758e2bea1ba6cf0db20d606168f4aa092c30e3d118dafef359ab7"
GOLDEN_V41_PROJECTION = "8e2cf8983d9983894c4233af143dd532b77dece07ec21c1ff8e82d6087c0e4ae"
GOLDEN_V41_POLICY = "4bfdf322848399ed934eb26e12521e9e444d8f71ad31dbad1093404246778a38"


def _sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def test_a_saved_v41_projection_of_64_archived_results_keeps_its_exact_bytes(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path / "artifacts")
    source = _source(64, per_turn=8, size=600)
    payload = create_projection(store, source, 1, 16_000, version=41)
    manifest = json.loads(store.read(ImmutableHarnessArtifact(**payload["source_manifest"])))
    assert len(manifest["replaced_indexes"]) == 61 and manifest["context_version"] == 41
    assert _sha(payload) == GOLDEN_V41_PROJECTION  # Manifest, projection and source bytes, as before 284.
    validate_projection(store, payload, messages=source, base_count=1, version=41)
    assert context_read_definitions()[41].definition_sha256 == GOLDEN_V41_READER


def test_a_v41_run_saves_the_same_policy_bytes_as_before(tmp_path, monkeypatch):
    """The exact run the golden was captured from: 64 calls at v41, which completes before and after 284."""
    monkeypatch.setattr(mediated_model_tools, "CURRENT_CONTEXT_VERSION", 41)
    env = _environment(_folder(tmp_path, "a"))
    responses = [("", tuple(ModelToolCall(f"call-{t}-{v}", "fixture_operation", {"value": v}) for v in range(1, 9)))
                 for t in range(8)]
    provider = _ScriptedProvider(env.binding.route, responses + [("Done.", ())])
    provider.context_tokens = 16_384
    runner = compose_mediated_harness_operation(provider, env.graph, env.broker, env.binding,
        MediatedModelToolWorkload("operation-tool-1", "tool-workload-1", 1, env.lease_id, env.fencing_token),
        workspace_root=env.root, registry=_fixture_registry(lambda _c, a: {"value": a["value"], "report": "ok " * 200}),
        max_turns=9, max_total_tool_calls=128).runner
    request = ModelRequest("request-golden", (ModelMessage("user", "Run every check."),), max_output_tokens=512,
                           stream=False)
    assert runner.run(request).final_result.content == "Done."
    events = env.graph.event_store.read_stream(env.graph.stream_id)
    assert [_sha(e.payload) for e in events if e.event_type == "mediated_model_turn.context_policy"] == [GOLDEN_V41_POLICY]
    assert len([e for e in events if e.event_type == "mediated_model_turn.context_rollover"]) == 5  # It archived.
    assert runner.run(request).replayed


def _folder(tmp_path, name):
    (tmp_path / name).mkdir()
    return tmp_path / name


def _long_run(environment, version, monkeypatch, how, *, turns=7, per_turn=10):
    monkeypatch.setattr(mediated_model_tools, "CURRENT_CONTEXT_VERSION", version)
    seen = []

    def handler(_context, arguments):
        seen.append(arguments["value"])
        return {"value": arguments["value"], "report": "ok " * 200}  # About what a live status tool returns.

    responses = [("", tuple(ModelToolCall(f"call-{turn}-{value}", "fixture_operation", {"value": value})
                            for value in range(1, per_turn + 1))) for turn in range(turns)]
    provider = _ScriptedProvider(environment.binding.route, responses + [("All checks done.", ())])
    if how == "tight_context":
        provider.context_tokens = 16_384  # Results no longer fit whole, so old exchanges are archived.
    composition = compose_mediated_harness_operation(
        provider, environment.graph, environment.broker, environment.binding,
        MediatedModelToolWorkload("operation-tool-1", "tool-workload-1", 1, environment.lease_id,
                                  environment.fencing_token),
        workspace_root=environment.root, registry=_fixture_registry(handler), max_turns=turns + 1,
        max_total_tool_calls=MAX_OWNER_CHAT_TOOL_CALLS,
        # PROBE283's path: a discovered tool's schema is reserved beside the smallest legal history.
        recent_tool_ids=(lambda: ["fixture.operation"]) if how == "discovered_tool" else None)
    request = ModelRequest("request-long-run", (ModelMessage("user", "Run every check."),),
                           max_output_tokens=512, stream=False)
    return composition.runner, request, provider, seen


@pytest.mark.parametrize("how", ["tight_context", "discovered_tool"])
def test_a_real_run_past_64_results_answers_and_the_old_version_is_what_failed(tmp_path, monkeypatch, how):
    runner, request, provider, seen = _long_run(_environment(_folder(tmp_path, "v42")), 42, monkeypatch, how)
    outcome = runner.run(request)
    assert outcome.final_result.content == "All checks done."
    assert outcome.tool_call_count == 70 and len(seen) == 70 and len(provider.requests) == 8
    assert runner.run(request).replayed  # The saved v42 run restores.
    old, old_request, old_provider, old_seen = _long_run(_environment(_folder(tmp_path, "v41")), 41, monkeypatch, how)
    with pytest.raises(MediatedModelToolTurnIndeterminate, match="context source integrity"):
        old.run(old_request)
    assert len(old_seen) == 70 and len(old_provider.requests) == 7  # It died preparing the answer turn.
