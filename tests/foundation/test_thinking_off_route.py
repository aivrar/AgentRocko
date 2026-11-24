"""Source337a R6 (baby step 5; the user: "the word, it goes into the same package"): a step whose reply ran out of room
(output_budget_exhausted) on a route with thinking on goes next to the same model on a connection with thinking off
(reasoning "none"), ahead of the rest of the pool, not to a weaker model; once per step, with one row.

Before: in Run 12A a paid DeepSeek step whose thinking used up its reply went on to other models; the same model's
"none" connection was skipped twice, as the provider that had just failed and as a model the step had run on.

What is a stand-in, and only that: recovery's own test workflow with in-process models (as every recovery test), the
catalog rows of the extra routes (their providers, models, labels and reasoning settings) and the failures. The planner,
its pool, its checks and the decision rows are AR's own. The failure record carries only the code, so the move is on
output_budget_exhausted alone, not on the reply-budget facts' "reasoning" stage (a log row, not in the record).
"""
import json
from dataclasses import replace
from types import SimpleNamespace

from agent_rocko import model_route_cooling as cooling
from agent_rocko.model_provider import ModelProviderError, ModelRoute
from .test_backup_order import _choose, log  # noqa: F401  (the fixture)
from .test_orchestration_workflow import _Adapter
from .test_workflow_failure_recovery import _policy, _scenario

HELD = "model-route:cli/held"


def _ok(document):
    return json.dumps({"worker": document["assignment"]["workload_id"], "ok": True})


def _fails_once(code):
    seen = []

    def reply(document):
        seen.append(document["assignment"]["workload_id"])
        if seen.count("wa") == 1 and document["assignment"]["workload_id"] == "wa":
            raise ModelProviderError(code, "test failure")
        return _ok(document)
    return reply


def _twelve_a(tmp_path, monkeypatch, *, code="output_budget_exhausted", none=("endpoint:fast",), fast_fails=False,
              fast_origin=None, busy=False, held_back_in=None):
    """wa runs on a paid route with thinking on (no setting) and fails `code` once. The same model has more
    connections (`endpoint:fast`, `endpoint:fast2`), with reasoning "none" when named in `none`; free, unlabelled and
    paid routes of other providers and models come first in the pool's order. The endpoint routes are served by a
    stand-in pool, so AR's route_host reads their hosts (`fast_origin`: the same model's connections on another
    host). `busy`: endpoint:fast has no free slot. `held_back_in`: a backup order with a wait entry ("strongest
    first") and a CLI login held for a rate limit, due back in that many seconds. Returns the result, the requests
    each added route got, the thinking-off rows and the order's wait rows."""
    rows = []
    monkeypatch.setattr("agent_rocko.model_call_watch.record_step", lambda *args, **_ids: rows.append(args))
    scenario = _scenario(tmp_path, code=code)
    worker = scenario.worker.route
    added = {}
    for ref in ("endpoint:free", "endpoint:unlabelled", "endpoint:paid", "endpoint:fast", "endpoint:fast2"):
        same_model = ref.startswith("endpoint:fast")
        adapter = _Adapter("worker", _fails_once("output_budget_exhausted") if ref == "endpoint:fast" and fast_fails
                           else _ok)
        name = ref.split(":")[1]
        adapter.route = (ModelRoute(worker.provider_id, fast_origin or worker.endpoint, worker.model)
                         if same_model else replace(worker, provider_id=f"resolved.{name}-worker", model=f"{name}-model"))
        adapter.native_tool_owner, adapter.host_only_exchange, adapter.context_tokens = False, True, 32768
        scenario.resolver.executors[ref] = added[ref] = adapter
    if held_back_in is not None:
        adapter = _Adapter("worker", _ok)
        adapter.route = replace(adapter.route, provider_id="resolved.cli-worker", model="held", privacy="remote_allowed")
        adapter.native_tool_owner, adapter.host_only_exchange, adapter.context_tokens = False, True, 32768
        scenario.resolver.executors[HELD] = added[HELD] = adapter
        cooling.cool("resolved.cli-worker", seconds=held_back_in)
        _choose("strongest_first")
    pool = {ref: adapter for ref, adapter in added.items() if ref.startswith("endpoint:")}
    scenario.resolver.endpoint_pool = SimpleNamespace(executor=lambda ref: pool[ref])
    labels = {"model-route:worker": "metered", "endpoint:free": "free_tier", "endpoint:paid": "metered",
              "endpoint:fast": "metered", "endpoint:fast2": "metered"}
    base = scenario.resolver.configured_model_routes
    scenario.resolver.configured_model_routes = lambda: [
        {**row, **({"usage_policy": labels[row["route_ref"]]} if row["route_ref"] in labels else {}),
         **({"reasoning_effort": "none"} if row["route_ref"] in none else {})} for row in base()]
    plain = scenario.resolver.route_statuses
    scenario.resolver.route_statuses = lambda: cooling.overlay(
        [{**row, "available_capacity": 0} if busy and row["route_ref"] == "endpoint:fast" else row for row in plain()],
        scenario.resolver.configured_model_routes)
    scenario.create(failure_recovery=_policy(**({"privacy": "remote_allowed"} if held_back_in is not None else {})))
    result = scenario.run()
    sent = {ref: len(adapter.requests) for ref, adapter in added.items()}
    moved = [args for args in rows if args[0] == "workflow.recovery.thinking_off"]
    waits = [(args[4], args[3].get("reason")) for args in rows if args[0] == "backup_order.wait"]
    return result, sent, moved, waits


def _moves(result):
    return [(decision["action"], decision.get("to_route_ref")) for round_ in result["rounds"][1:]
            for decision in round_["recovery"]["decisions"]]


def test_a_used_up_reply_goes_to_the_same_model_with_thinking_off_first(tmp_path, monkeypatch):
    result, sent, moved, _ = _twelve_a(tmp_path, monkeypatch)
    assert result["status"] == "accepted", result["reason"]
    assert _moves(result) == [("fallback", "endpoint:fast")]
    assert sent == {"endpoint:free": 0, "endpoint:unlabelled": 0, "endpoint:paid": 0, "endpoint:fast": 1,
                    "endpoint:fast2": 0}, "the routes after it got no request"
    [(_, _, provider_id, details, outcome)] = moved
    assert (provider_id, outcome) == (None, "moved")
    assert details == {"workload_id": "wa", "from_route_ref": "model-route:worker", "to_route_ref": "endpoint:fast",
                       "from_reasoning": None, "to_reasoning": "none"}


def test_with_no_thinking_off_connection_it_goes_on_as_today(tmp_path, monkeypatch):
    result, sent, moved, _ = _twelve_a(tmp_path, monkeypatch, none=())
    assert result["status"] == "accepted", result["reason"]
    assert _moves(result) == [("fallback", "endpoint:free")]
    assert sent["endpoint:fast"] == sent["endpoint:fast2"] == 0 and moved == []


def test_a_second_used_up_reply_on_the_thinking_off_route_leaves_it_as_today(tmp_path, monkeypatch):
    """Once per step: from a "none" route a used-up reply was not the thinking's, so no other "none" connection of
    the model passes the skips; the step goes on in the pool's order."""
    result, sent, moved, _ = _twelve_a(tmp_path, monkeypatch, none=("endpoint:fast", "endpoint:fast2"),
                                       fast_fails=True)
    assert result["status"] == "accepted", result["reason"]
    assert _moves(result) == [("fallback", "endpoint:fast"), ("fallback", "endpoint:free")]
    assert (sent["endpoint:fast"], sent["endpoint:fast2"], sent["endpoint:free"]) == (1, 0, 1)
    assert len(moved) == 1


def test_another_failure_goes_on_as_today(tmp_path, monkeypatch):
    result, sent, moved, _ = _twelve_a(tmp_path, monkeypatch, code="unsupported_tool_calls")
    assert result["status"] == "accepted", result["reason"]
    assert _moves(result) == [("fallback", "endpoint:free")]
    assert sent["endpoint:fast"] == 0 and moved == []


def test_s3_the_same_named_model_on_another_host_is_not_thinking_off(tmp_path, monkeypatch):
    """S3: the "none" connection names the same provider and model but runs on another host (127.0.0.1:18299, no other route's): it
    is not the same model's connection, so the step goes on in the pool's order. (Before S3 it was taken. With the
    host required, a thinking-off route has the failed route's own identity, so a reviewer independent of the failed
    route is independent of it too; the reviewer check still runs on it.)"""
    result, sent, moved, _ = _twelve_a(tmp_path, monkeypatch, fast_origin="http://127.0.0.1:18299/v1")
    assert result["status"] == "accepted", result["reason"]
    assert _moves(result) == [("fallback", "endpoint:free")]
    assert sent["endpoint:fast"] == 0 and moved == []


def test_s3_a_busy_thinking_off_route_is_still_the_one_taken(tmp_path, monkeypatch):
    """S3: the thinking-off route has no free slot and a later route is free now: the step still goes to the
    thinking-off route (it waits in its line), and the routes after it get no request."""
    result, sent, moved, _ = _twelve_a(tmp_path, monkeypatch, busy=True)
    assert result["status"] == "accepted", result["reason"]
    assert _moves(result) == [("fallback", "endpoint:fast")]
    assert (sent["endpoint:fast"], sent["endpoint:free"], sent["endpoint:unlabelled"], sent["endpoint:paid"]) == (
        1, 0, 0, 0)
    assert len(moved) == 1


def test_s4_a_thinking_off_route_is_a_usable_route_ahead_of_the_orders_wait(tmp_path, monkeypatch, log):
    """S4: a backup order with a wait entry and a CLI login held for a rate limit, due back in 120 s: the step goes
    to the thinking-off route, the order's one wait row says usable_route_ahead, and no wait is begun."""
    result, sent, moved, waits = _twelve_a(tmp_path, monkeypatch, held_back_in=120)
    assert result["status"] == "accepted", result["reason"]
    assert _moves(result) == [("fallback", "endpoint:fast")]
    assert waits == [("skipped", "usable_route_ahead")], waits
    assert sent[HELD] == 0 and sent["endpoint:fast"] == 1 and len(moved) == 1
