"""Source326a (baby step 5): a retry counts against the route it was made on.

Before, the one retry on a step's first route also used up the retry of every route the same agent was moved to
afterwards: the check looked at every route that agent had run the step on. With Source325a's retry for a died job
that read: Claude dies, Claude retried, dies, the step moves to Codex, Codex dies once, no retry on Codex.

Real durable workflows and AR's real recovery; deterministic stand-in routes, no model call. Worker step wa's routes
fail it a set number of times with a retry code; the other steps answer plainly.
"""
import json

from agent_rocko.model_provider import ModelProviderError
from .test_recovery_own_tools_pairing import _route
from .test_workflow_failure_recovery import _policy, _scenario

A, B, C = "model-route:worker", "model-route:b", "model-route:c"


def _run(tmp_path, fails, usage=None, code="transport_error", third=True):
    """Step wa's own route is A; B and C are connected routes at other providers, tried in that order. `fails`:
    how many times each route fails wa before it answers (a route not named never fails). Returns the result,
    recovery's decisions for wa as (action, moved to) and how often each route was called for wa."""
    scenario = _scenario(tmp_path)
    calls = {A: 0, B: 0, C: 0}

    def reply(ref):
        def work(document):
            name = document["assignment"]["workload_id"]
            if name == "wa":
                calls[ref] += 1
                if calls[ref] <= fails.get(ref, 0):
                    raise ModelProviderError(code, "a test failure")
            return json.dumps({"worker": name, "ok": True})
        return work
    scenario.worker.reply = reply(A)
    _route(scenario, B, "worker", reply(B), provider_id="resolved.b-worker", model="b-model")
    if third:
        _route(scenario, C, "worker", reply(C), provider_id="resolved.c-worker", model="c-model")
    if usage:
        rows = scenario.resolver.configured_model_routes
        scenario.resolver.configured_model_routes = lambda: [{**row, "usage_policy": usage[row["route_ref"]]}
                                                             if row["route_ref"] in usage else row for row in rows()]
    scenario.create(failure_recovery=_policy(retry_once=True))
    result = scenario.run()
    decisions = [(row["action"], row.get("to_route_ref")) for entry in result["rounds"]
                 for row in entry.get("recovery", {}).get("decisions", []) if row["workload_id"] == "wa"]
    return result, decisions, calls


def test_a_retry_on_the_first_route_does_not_use_up_the_next_route_s_retry(tmp_path):
    result, decisions, calls = _run(tmp_path, {A: 2, B: 1})
    seen = (result["status"], result["reason"], decisions, calls)
    # Before Source326a: B's first failure got no retry: [retry, fallback B, fallback C].
    assert decisions == [("retry", None), ("fallback", B), ("retry", None)], seen
    assert result["status"] == "accepted" and calls == {A: 2, B: 2, C: 0}, seen


def test_each_route_gets_one_retry_and_no_more(tmp_path):
    result, decisions, calls = _run(tmp_path, {A: 2, B: 2, C: 1})
    seen = (result["status"], result["reason"], decisions, calls)
    assert decisions == [("retry", None), ("fallback", B), ("retry", None), ("fallback", C), ("retry", None)], seen
    assert result["status"] == "accepted" and calls == {A: 2, B: 2, C: 2}, seen


def test_a_route_retried_once_is_never_retried_again_and_the_step_ends(tmp_path):
    result, decisions, calls = _run(tmp_path, {A: 9, B: 9, C: 9})
    seen = (result["status"], result["reason"], decisions, calls)
    assert decisions == [("retry", None), ("fallback", B), ("retry", None), ("fallback", C), ("retry", None)], seen
    assert result["status"] == "blocked" and calls == {A: 2, B: 2, C: 2}, seen


def test_a_free_route_the_step_moved_to_still_gets_no_retry(tmp_path):
    result, decisions, calls = _run(tmp_path, {A: 2, B: 1}, usage={B: "free_tier"})
    seen = (result["status"], result["reason"], decisions, calls)
    assert decisions == [("retry", None), ("fallback", B), ("fallback", C)], seen
    assert result["status"] == "accepted" and calls == {A: 2, B: 1, C: 1}, seen


def test_a_free_route_the_step_moved_to_gets_no_retry_with_nowhere_else_to_go_either(tmp_path):
    result, decisions, calls = _run(tmp_path, {A: 2, B: 1}, usage={B: "free_tier"}, third=False)
    seen = (result["status"], result["reason"], decisions, calls)
    assert decisions == [("retry", None), ("fallback", B)] and result["status"] == "blocked", seen
    assert calls == {A: 2, B: 1, C: 0}, seen


def test_a_code_that_is_no_retry_code_gets_no_retry_on_any_route(tmp_path):
    result, decisions, calls = _run(tmp_path, {A: 1, B: 1}, code="unsupported_tool_calls")
    assert decisions == [("fallback", B), ("fallback", C)], (result["status"], result["reason"], decisions)
    assert result["status"] == "accepted" and calls == {A: 1, B: 1, C: 1}


def test_a_first_route_that_never_failed_twice_leaves_the_later_route_its_own_retry(tmp_path):
    """The step left A at once (not a retry code there); B's retry is B's own."""
    scenario_fails = {A: 1, B: 1}
    result, decisions, calls = _run(tmp_path, scenario_fails, usage={A: "free_tier"})
    assert decisions == [("fallback", B), ("retry", None)], (result["status"], result["reason"], decisions)
    assert result["status"] == "accepted" and calls == {A: 1, B: 2, C: 0}


def _row(action, start, to, moved=None):
    return {"workload_id": "wa", "from_capsule_id": start, "to_capsule_id": to, "code": "transport_error",
            "action": action, **({"to_route_ref": moved} if moved else {})}


def test_saved_rows_say_which_route_each_retry_was_made_on():
    """Row shapes as they are saved today (a retry row names no route), a named backup agent included."""
    from agent_rocko.workflow_failure_recovery import retried_on
    own = {"w": A, "named": "model-route:named"}.__getitem__
    retry, moved_b, to_named = _row("retry", "w", "w"), _row("fallback", "w", "w", B), _row("fallback", "w", "named")
    assert retried_on([], [], own) == []
    assert retried_on([retry], [retry], own) == [("w", A)]
    assert retried_on([retry, moved_b], [retry, moved_b], own) == [("w", A)]
    later = _row("retry", "w", "w")
    assert retried_on([retry, moved_b, later], [retry, moved_b, later], own) == [("w", A), ("w", B)]
    assert retried_on([moved_b, later], [moved_b, later], own) == [("w", B)], "the retry was on the later route"
    on_named = _row("retry", "named", "named")
    assert retried_on([retry, to_named, on_named], [retry, to_named, on_named], own) == [
        ("w", A), ("named", "model-route:named")]
    assert retried_on([to_named, on_named], [to_named, on_named], own) == [("named", "model-route:named")]
    # A rerun after a restart that cost nothing is a retry row too, but not a spent one.
    free = _row("retry", "w", "w")
    assert retried_on([free, retry], [retry], own) == [("w", A)] and retried_on([free], [], own) == []
