"""Source335a X1: recovery judges the backup order's wait entry on the routes the step can really take, and every
recovery decision under an order with a wait entry leaves exactly one backup_order.wait row (started, or skipped with
its reason).

Before: recovery asked "can something before the wait entry take the work?" before the reviewer-independence check
dropped a route. In Run 11A the reviewer's own CLI login stood before the wait entry, hid it, and was then dropped:
the step went to paid and no wait row was written at all. Stand-in routes only; no real login or provider."""
from __future__ import annotations

import json
from dataclasses import replace

from agent_rocko import model_route_cooling as cooling

from .test_backup_order import _choose, log  # noqa: F401  (the fixture)

REVIEWER_LOGIN, HELD, PAID, OTHER = ("model-route:cli/reviewer-login", "model-route:cli/held", "endpoint:paid",
                                     "model-route:cli/other")


def _recovery(tmp_path, *, held_back_in=None, other_cli=False, privacy="remote_allowed", named_backup=False,
              held_like_failed=False, ahead=0):
    """Recovery's host: the worker's own route keeps failing; the only other CLI login is the reviewer's own (same
    provider and model as the reviewer); a paid route; and, when asked, a third CLI login held for a rate limit due
    back in `held_back_in` seconds, or another CLI login free now; with `named_backup`, a backup agent the planner
    named, tried before the pool; with `held_like_failed`, the held login has the failed route's own endpoint and
    model (a route this step already tried); `ahead` more CLI logins with the reviewer's own endpoint and model
    (the step can't take them), listed before the others. The routes show holds as the app's resolver does."""
    from .test_orchestration_workflow import _Adapter
    from .test_workflow_failure_recovery import _policy, _scenario
    scenario = _scenario(tmp_path, code="unsupported_tool_calls", persistent=True, backup=named_backup)
    reviewer = scenario.reviewer.route
    routes = [(REVIEWER_LOGIN, reviewer.provider_id, reviewer.model), (PAID, "resolved.paid-worker", "paid")]
    routes += [(f"{REVIEWER_LOGIN}-{n}", f"resolved.reviewer-login-{n}", reviewer.model) for n in range(ahead)]
    if held_back_in is not None:
        routes.append((HELD, "resolved.cli-worker", "held"))
    if other_cli:
        routes.append((OTHER, "resolved.other-worker", "other"))
    adapters = {}
    for ref, provider, model in routes:
        adapter = _Adapter("worker", lambda document: json.dumps({"worker": document["assignment"]["workload_id"],
                                                                  "ok": True}))
        # The reviewer's own login: the reviewer's route itself (its endpoint too), as a CLI login's own route.
        base = reviewer if ref.startswith(REVIEWER_LOGIN) else adapter.route
        if ref == HELD and held_like_failed:
            base, model = scenario.worker.route, scenario.worker.route.model
        adapter.route = replace(base, provider_id=provider, model=model, privacy="remote_allowed")
        adapter.native_tool_owner, adapter.context_tokens, adapter.host_only_exchange = False, 32768, True
        scenario.resolver.executors[ref] = adapters[ref] = adapter
    rows = scenario.resolver.configured_model_routes
    scenario.resolver.configured_model_routes = lambda: [
        {**row, "usage_policy": "metered"} if row["route_ref"] == PAID else row for row in rows()]
    plain = scenario.resolver.route_statuses
    scenario.resolver.route_statuses = lambda: cooling.overlay(plain(), scenario.resolver.configured_model_routes)
    if held_back_in is not None:
        cooling.cool("resolved.cli-worker", seconds=held_back_in)
    _choose("strongest_first")
    scenario.create(failure_recovery=_policy(retry_once=False, privacy=privacy,
                                             fallback_capsules={"wa": ["backup"]} if named_backup else {}))
    result = scenario.run()
    rounds = result["rounds"]
    decision = next((row for row in rounds[1]["recovery"]["decisions"] if row["workload_id"] == "wa"), None) if len(
        rounds) > 1 else None
    return decision, adapters


def test_the_step_waits_for_a_held_login_when_the_only_cli_before_it_is_the_reviewer_s(tmp_path, log):
    decision, adapters = _recovery(tmp_path, held_back_in=120)
    assert (decision["action"], decision["to_route_ref"]) == ("fallback", HELD), "waited for, not paid"
    assert log.waits() == [("started", None)]
    assert not adapters[PAID].requests and not adapters[REVIEWER_LOGIN].requests


def test_the_11a_shape_no_login_held_leaves_a_skipped_row(tmp_path, log):
    decision, _ = _recovery(tmp_path)
    assert decision["to_route_ref"] == PAID
    assert log.waits() == [("skipped", "no_login_held")]


def test_a_cli_before_the_wait_that_the_step_can_take_leaves_one_skipped_row(tmp_path, log):
    decision, _ = _recovery(tmp_path, held_back_in=120, other_cli=True)
    assert decision["to_route_ref"] == OTHER
    assert log.waits() == [("skipped", "usable_route_ahead")]


def test_a_local_only_step_under_an_order_with_a_wait_leaves_one_skipped_row(tmp_path, log):
    _recovery(tmp_path, privacy="local_only")
    assert log.waits() == [("skipped", "local_only")]


def test_a_named_backup_taken_before_the_wait_s_choice_leaves_one_skipped_row(tmp_path, log):
    decision, adapters = _recovery(tmp_path, held_back_in=120, named_backup=True)
    assert (decision["action"], decision["to_capsule_id"]) == ("fallback", "backup"), decision
    assert log.waits() == [("skipped", "earlier_choice_taken")], "chosen, not taken: one row, no start"
    assert not adapters[HELD].requests


def test_a_held_login_the_step_cannot_take_is_not_waited_for(tmp_path, log):
    decision, adapters = _recovery(tmp_path, held_back_in=120, held_like_failed=True)
    assert decision["to_route_ref"] == PAID
    assert log.waits() == [("skipped", "none_fits_or_waited_already")]
    assert not adapters[HELD].requests


def test_the_wait_is_judged_on_the_eight_routes_the_pool_returns(tmp_path, log):
    """Z1: eight CLI logins before the wait entry that the step can't take, a ninth it could take, and a held login
    due back. The pool returns eight routes and the wait's own: the wait is judged on those, and its route is taken."""
    decision, adapters = _recovery(tmp_path, held_back_in=120, other_cli=True, ahead=7)
    assert (decision["action"], decision["to_route_ref"]) == ("fallback", HELD), decision
    assert log.waits() == [("started", None)]
    assert not adapters[OTHER].requests and not adapters[PAID].requests
