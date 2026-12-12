"""Source337a (baby step 5; the user: "catch flaky response, taking too long ... remember it as a faulty endpoint in the
pool ... taken care of dynamically and quickly"): a step leaves its route at once when the time it lost there (failed
calls and waits out of the route's own cooldown) passes a share of the time its calls worked (the setting
unreliable_lost_percent, 100 by default, 0 never), after a repeat failure. The route's model is then held for
workflows and chats with one row saying why; its wait doubles on a repeat, and a call that works does not end it.
Fixes R1 to R5: a turn rebuilt from its record counts for nothing; only the route's own failures count (not AR's
refusals, not a failure while AR's network check says the host is down); a wait for a free slot is no one's fault; a
step nothing else can take stays on its route; the count starts again when the last wait ended longer ago than the cap.

Before: in Run 12A a Mistral step failed every third call with HTTP 429. Each failure was waited out in line and the
next good answer reset the count, so the step stayed on the route for ten more minutes and nothing remembered it.

What is a stand-in, and only that: the model server (a real child process on a local socket that answers as an
OpenAI-compatible endpoint), its key ("stand-in-key") and the step's one tool. The adapter, its own 429 retries, the
route's line and cooldown, the call watch, the tool loop and the route marks are AR's own.
"""
import json
import subprocess
import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import host_network_wait, model_request_context
from agent_rocko import model_route_cooling as cooling
from agent_rocko.endpoint_model_pool import _PoolExecutor
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.model_call_watch import WatchLimits
from agent_rocko.model_provider import (ModelMessage, ModelProviderError, ModelRequest, ModelRoute,
                                        OpenAICompatibleModelAdapter)
from .test_mediated_tool_execution import CORE_SYSTEM_PROMPT, _environment, _fixture_registry, _turn_runner

SERVER = r'''
import hashlib, json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
plan_path, log_path = Path(sys.argv[1]), Path(sys.argv[2])
bodies, tries = {}, {}


def chunk(model, delta, finish=None, usage=False):
    row = {"model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage:
        row["usage"] = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
    return b"data: " + json.dumps(row).encode() + b"\n\n"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return

    def answer(self, status, body, kind, headers=()):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        sent = json.loads(raw)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        task = json.dumps([m.get("content") for m in sent["messages"] if m.get("role") == "user"])
        step = next((name for name in plan.get("steps", {}) if name in task), "")
        key = hashlib.sha256(raw).hexdigest()
        seen = bodies.setdefault(step, [])
        if key not in tries:
            seen.append(key)
        tries[key] = tries.get(key, 0) + 1
        k = seen.index(key) + 1  # This step's exchange number; the adapter's own resends of it keep it.
        fault = "429" if plan["mode"] == "flaky" and k % 3 == 0 else plan.get("fail", {}).get(f"{step}#{k}")
        slow = plan.get("steps", {}).get(step) or (0.6 if plan["mode"] == "slow" and k > 1 else 0)
        with log_path.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"step": step, "k": k, "try": tries[key], "failed": bool(fault), "slow": slow}) + "\n")
        if fault == "429":  # The adapter's own resends wait 0.5 s and 1 s; the route's line then waits 5 s.
            self.answer(429, b'{"error":{"message":"rate limited"}}', "application/json",
                        [("Retry-After", "5")] if tries[key] == 3 else [])
            return
        if fault == "429-now":  # A rate limit with no wait at all.
            self.answer(429, b'{"error":{"message":"rate limited"}}', "application/json", [("Retry-After", "0")])
            return
        if fault == "malformed":
            self.answer(200, b"data: {not json\n\ndata: [DONE]\n\n", "text/event-stream")
            return
        if fault == "drop":  # The connection closes before any answer.
            self.close_connection = True
            return
        if fault == "401":  # The account's refusal (a key the provider no longer takes).
            self.answer(401, b'{"error":{"message":"invalid key"}}', "application/json")
            return
        if fault == "notjson":  # A finished reply that is not the JSON object the step asked for.
            body = chunk(sent["model"], {"role": "assistant", "content": "Not JSON."}) + chunk(sent["model"], {}, "stop", True)
            self.answer(200, body + b"data: [DONE]\n\n", "text/event-stream")
            return
        time.sleep(slow)
        model = sent["model"]
        if k <= plan["tool_turns"]:
            tool = "no_such_tool" if fault == "wrong_tool" else "fixture_operation"  # A tool outside the step's list.
            call = {"index": 0, "id": f"call-{k}", "type": "function",
                    "function": {"name": tool, "arguments": json.dumps({"value": (k - 1) % 10 + 1})}}
            body = chunk(model, {"role": "assistant", "tool_calls": [call]}) + chunk(model, {}, "tool_calls", True)
        else:
            body = chunk(model, {"role": "assistant", "content": "Done."}) + chunk(model, {}, "stop", True)
        self.answer(200, body + b"data: [DONE]\n\n", "text/event-stream")


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
print(server.server_address[1], flush=True)
server.serve_forever()
'''


@pytest.fixture
def fresh_marks(tmp_path, monkeypatch):
    """Fresh route marks for each test, saved in its own folder."""
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {})
    cooling.use_path(tmp_path / "route-state.json")


@pytest.fixture
def stand_in(tmp_path, monkeypatch, fresh_marks):
    """The stand-in model server in its own child process; fresh route marks and stream facts for each test."""
    monkeypatch.setattr(model_request_context, "_NO_STREAM", set())
    monkeypatch.setattr(model_request_context, "_STREAMS_PROVEN", set())
    monkeypatch.delenv("AR_HARNESS_UNRELIABLE_LOST_PERCENT", raising=False)
    plan, log = tmp_path / "plan.json", tmp_path / "seen.jsonl"
    log.write_text("", encoding="utf-8")
    script = tmp_path / "stand_in_model.py"
    script.write_text(SERVER, encoding="utf-8")
    child = subprocess.Popen([sys.executable, "-I", str(script), str(plan), str(log)], stdout=subprocess.PIPE, text=True)
    try:
        port = int(child.stdout.readline())
        yield SimpleNamespace(
            port=port, plan=lambda value: plan.write_text(json.dumps(value), encoding="utf-8"),
            seen=lambda: [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line])
    finally:
        child.kill()  # The test's own stand-in server.
        child.wait(timeout=10)


def _route(stand_in):
    return ModelRoute("standin.test", f"http://127.0.0.1:{stand_in.port}/v1", "stand-in-model", "remote_allowed")


def _pool(route):
    return _PoolExecutor(OpenAICompatibleModelAdapter(route, api_key="stand-in-key", timeout_seconds=30), 1)


def _step(tmp_path, stand_in, folder, *, provider=None, reopen=False):
    """One step's tool loop on the stand-in route, AR's adapter in AR's endpoint pool (`provider`, to share one).
    `reopen` opens the same step's saved record again, as after a restart."""
    route = _route(stand_in)
    (tmp_path / folder).mkdir(exist_ok=True)
    env = _environment(tmp_path / folder, reopen=reopen)
    env = replace(env, binding=default_harness_routing_policy().bind(
        "operation.repository-tool.worker", route, core_system_prompt=CORE_SYSTEM_PROMPT))
    calls, rows = [], []
    registry = _fixture_registry(lambda _context, args: calls.append(args["value"]) or {"value": args["value"]})
    runner, _ = _turn_runner(env, provider or _pool(route), registry, max_turns=12)
    emit = runner._emit
    runner._emit = lambda **kwargs: (rows.append(kwargs), emit(**kwargs))[1]
    return SimpleNamespace(runner=runner, calls=calls, rows=rows, route=route)


def _go(step, task="Read and report.", json_reply=False):
    """Run the step; keep the result or the error and the judge's rows. `json_reply`: the step asks for a JSON
    object as its answer."""
    started = time.monotonic()
    try:
        step.outcome = step.runner.run(ModelRequest("route-unreliable", (ModelMessage("user", task),),
                                                    max_output_tokens=512, stream=False,
                                                    require_json_object=json_reply))
    except Exception as error:  # A model failure, or one of AR's own refusals.
        step.outcome = error
    step.seconds = time.monotonic() - started
    judged = [row for row in step.rows if row["event_type"] == "harness.model_tools.route_unreliable"]
    step.left = [row for row in judged if row["outcome"] == "left"]
    step.kept = [row for row in judged if row["outcome"] == "kept"]
    return step


def _run(tmp_path, stand_in, mode, tool_turns=5, **plan):
    """One step on the stand-in route through the tool loop. Returns the result or the error, the tool's calls, the
    loop's rows and the route."""
    stand_in.plan({"mode": mode, "tool_turns": tool_turns, **plan})
    return _go(_step(tmp_path, stand_in, mode))


def _held(route):
    return cooling.held_reason(route.provider_id, route.model, route.endpoint_origin)


def test_a_route_failing_every_third_call_is_left_at_its_second_failure_and_held(tmp_path, stand_in):
    run = _run(tmp_path, stand_in, "flaky")
    assert isinstance(run.outcome, ModelProviderError) and run.outcome.code == "route_unreliable"
    assert run.calls == [1, 2, 4, 5], "the tools that ran stay done (a re-send after a 429 is a new exchange)"
    seen = stand_in.seen()
    assert [row["k"] for row in seen if row["failed"]] == [3, 3, 3, 6, 6, 6], "two failed calls, each with its 2 resends"
    assert max(row["k"] for row in seen) == 6, "nothing more was sent after the second failure"
    [row] = run.left
    details = row["details"]
    assert (details["failed_calls"], details["lost_percent_limit"], details["provider_id"], details["model"]) == (
        2, 100, "standin.test", "stand-in-model")
    assert details["lost_seconds"] > 6.5 > 5 > details["worked_seconds"], "the 5 s in the route's line was lost time"
    assert _held(run.route) == "unreliable"
    assert cooling.DEFAULT_SECONDS - 5 < cooling.left("standin.test", "stand-in-model", run.route.endpoint_origin) <= cooling.DEFAULT_SECONDS
    assert cooling.held_note("standin.test", "stand-in-model").startswith("left after failing more than working until ")


def test_with_the_setting_at_zero_the_same_route_carries_on_as_before(tmp_path, stand_in, monkeypatch):
    monkeypatch.setenv("AR_HARNESS_UNRELIABLE_LOST_PERCENT", "0")
    run = _run(tmp_path, stand_in, "flaky")
    assert getattr(run.outcome, "final_result", None) and run.outcome.final_result.content == "Done.", run.outcome
    assert run.calls == [1, 2, 4, 5] and run.left == [] and _held(run.route) != "unreliable"


def test_a_route_slower_than_its_watch_is_left_and_held(tmp_path, stand_in, monkeypatch):
    monkeypatch.setattr("agent_rocko.model_call_watch.HOSTED_LIMITS", WatchLimits(0.15, 0.15, 0.15))
    run = _run(tmp_path, stand_in, "slow")
    assert isinstance(run.outcome, ModelProviderError) and run.outcome.code == "route_unreliable"
    assert run.calls == [1]
    [row] = run.left
    assert row["details"]["failed_calls"] == 2
    assert _held(run.route) == "unreliable"


def test_the_new_code_moves_a_workflow_step_and_a_chat_on_to_another_route():
    from agent_rocko.chat_model_backup import _why
    from agent_rocko.model_failure_steps import ROUTE_FAULTS, chat_may_retry, try_next_route_first
    from agent_rocko.provider_failure_receipts import capture_provider_failure
    from agent_rocko.workflow_failure_recovery import failure_action
    error = ModelProviderError("route_unreliable", "left")
    facts = capture_provider_failure(error)
    assert facts["code"] == "route_unreliable", "a saved failure keeps its own code"
    assert failure_action(facts) == "fallback", "a workflow step goes to the next route, not the same one again"
    assert chat_may_retry(error) is False, "a chat is backed up, not re-sent on the same route"
    assert _why(error) == "lost more time failing and waiting than it worked"
    assert try_next_route_first("route_unreliable", "metered"), "its own route is the last choice"
    assert {"upstream_status", "timeout", "transport_error", "invalid_response", "empty_response"} <= ROUTE_FAULTS
    assert not ROUTE_FAULTS & {"task_preflight_refused", "provider_failed", "cancelled", "capacity_exhausted",
                               "context_budget_exhausted", "task_timeout", "route_unreliable"}


def test_a_healthy_route_finishes_and_is_not_marked(tmp_path, stand_in):
    run = _run(tmp_path, stand_in, "healthy")
    assert run.outcome.final_result.content == "Done." and run.calls == [1, 2, 3, 4, 5]
    assert run.left == [] and _held(run.route) is None and cooling._rows == {}


def test_a_working_call_does_not_end_the_hold_and_a_repeat_doubles_it(tmp_path, stand_in):
    route = _run(tmp_path, stand_in, "flaky").route
    origin = route.endpoint_origin
    cooling.note_call("standin.test", None, started_at=time.time(), model="stand-in-model", origin=origin)
    assert _held(route) == "unreliable", "a pinned step's working call proves nothing about the next one"
    cooling.cool("standin.test", reason="rate_limited", model="stand-in-model", origin=origin)
    assert _held(route) == "unreliable", "a later 429 only lengthens it"
    key = cooling._model_key("standin.test", origin, "stand-in-model")
    cooling._rows[key]["until"] = time.time() - 1  # Its wait ended.
    cooling._save()  # Every change starts from the saved file.
    cooling.cool("standin.test", reason="unreliable", model="stand-in-model", origin=origin)
    assert cooling._rows[key]["strikes"] == 2
    assert 2 * cooling.DEFAULT_SECONDS - 5 < cooling.left("standin.test", "stand-in-model", origin) <= 2 * cooling.DEFAULT_SECONDS
    cooling.clear("standin.test")
    assert _held(route) is None, "a person's clear ends it"


def test_r1_a_step_rebuilt_from_its_record_counts_none_of_its_old_failures(tmp_path, stand_in, monkeypatch):
    """R1: two recorded failures and working calls, rebuilt from the record with the judge on: no row, no hold, and
    the run carries on. The first run is cut off (as by a restart) while it waits after its second failure."""
    monkeypatch.setenv("AR_HARNESS_UNRELIABLE_LOST_PERCENT", "0")  # The first run, before the cut, keeps its route.
    stand_in.plan({"mode": "flaky", "tool_turns": 5})

    class Restart(BaseException):
        pass

    real_time = time

    def sleep(seconds):
        if sum(row["failed"] for row in stand_in.seen()) == 6:  # Both failed calls, with their resends, are saved.
            raise Restart()
        real_time.sleep(seconds)
    monkeypatch.setattr("agent_rocko.mediated_model_tools.time", SimpleNamespace(**{
        **{name: getattr(real_time, name) for name in dir(real_time) if not name.startswith("_")}, "sleep": sleep}))
    first = _step(tmp_path, stand_in, "replay")
    with pytest.raises(Restart):
        _go(first)
    monkeypatch.setattr("agent_rocko.mediated_model_tools.time", real_time)
    assert first.calls == [1, 2, 4, 5] and max(row["k"] for row in stand_in.seen()) == 6
    monkeypatch.setenv("AR_HARNESS_UNRELIABLE_LOST_PERCENT", "1")  # The judge on, at its most eager.
    again = _go(_step(tmp_path, stand_in, "replay", reopen=True))
    assert again.outcome.final_result.content == "Done.", again.outcome
    assert again.left == [] and _held(again.route) != "unreliable"
    assert again.calls == [] and [row["k"] for row in stand_in.seen()][-1] == 7, "only the next call was sent"


def test_r2_an_ar_refusal_after_a_route_failure_is_not_the_routes(tmp_path, stand_in):
    """R2: a rate limit, then AR's own task-permission check refuses the next call: the step ends with the refusal's
    own code (a refusal ends the step, so no second one can follow in it), with no row and no hold."""
    stand_in.plan({"mode": "flaky", "tool_turns": 5})
    step = _step(tmp_path, stand_in, "refused")

    def preflight(turn):
        if turn == 5:
            raise PermissionError("this task may not call the model again")
    step.runner.provider_preflight = preflight
    _go(step)
    assert getattr(step.outcome, "code", None) == "task_preflight_refused", step.outcome
    assert step.left == [] and _held(step.route) != "unreliable"


def test_r2_a_reply_calling_a_tool_it_does_not_have_is_not_the_routes(tmp_path, stand_in):
    """R2: a rate limit, then a reply that calls a tool outside the step's list. The call was sent and failed, but
    the reply's choice is the model's, not the route's: the step does not leave the route."""
    run = _run(tmp_path, stand_in, "scripted", fail={"#3": "429", "#5": "wrong_tool"})
    assert run.outcome.final_result.content == "Done." and run.calls == [1, 2, 4], (run.outcome, run.calls)
    assert run.left == [] and _held(run.route) != "unreliable"


def test_r2_a_broken_reply_counts_against_the_route(tmp_path, stand_in):
    """R2: a rate limit and then a malformed reply are both the route's: the step leaves it. (A malformed reply ends
    the step at once, so two in one step cannot happen; this is the second failure that can.)"""
    run = _run(tmp_path, stand_in, "scripted", fail={"#3": "429", "#5": "malformed"})
    assert getattr(run.outcome, "code", None) == "route_unreliable", run.outcome
    [row] = run.left
    assert row["details"]["failed_calls"] == 2 and _held(run.route) == "unreliable"


def test_s2_two_replies_that_are_not_the_json_asked_for_count_against_the_route(tmp_path, stand_in):
    """S2: the step asks for a JSON object; two finished replies are plain text (the second is the loop's one
    corrective resend). Both are the route's broken replies: the step leaves it."""
    stand_in.plan({"mode": "scripted", "tool_turns": 0, "fail": {"#1": "notjson", "#2": "notjson"}})
    run = _go(_step(tmp_path, stand_in, "notjson"), json_reply=True)
    assert getattr(run.outcome, "code", None) == "route_unreliable", run.outcome
    [row] = run.left
    assert row["details"]["failed_calls"] == 2 and _held(run.route) == "unreliable"


def test_s2_the_accounts_401_is_not_the_routes_and_its_out_mark_stands(tmp_path, stand_in):
    """S2: a rate limit, then the account's 401. A 401 ends the step at once (it is not resent), so two cannot
    happen in one step; before S2 this 401 was the second failure and the step left the route as unreliable. Now it
    ends with the 401's own code, and the login is marked out for its account, as before Source337a."""
    run = _run(tmp_path, stand_in, "scripted", fail={"#3": "429", "#5": "401"})
    assert (getattr(run.outcome, "code", None), getattr(run.outcome, "status_code", None)) == ("upstream_status", 401)
    assert run.left == [] and cooling.held_reason("standin.test") == "account" and _held(run.route) == "account"


def test_r2_failures_while_ar_says_the_network_is_down_are_not_the_routes(tmp_path, stand_in, monkeypatch):
    """R2: AR's own host-network check (host_network_wait) says the network is down; the call waits for it (here
    1 s) and gives up. Two such failures end the step with their own code and leave no row and no hold."""
    monkeypatch.setenv("AR_HARNESS_NETWORK_WAIT_SECONDS", "1")
    monkeypatch.setattr(host_network_wait, "network_down", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(host_network_wait, "remote_host", lambda _origin: "stand-in.example")
    monkeypatch.setattr(host_network_wait, "_log", None)
    run = _run(tmp_path, stand_in, "scripted", fail={"#2": "drop", "#3": "drop", "#4": "drop", "#5": "drop"})
    assert getattr(run.outcome, "code", None) == "transport_error", run.outcome
    assert run.left == [] and _held(run.route) != "unreliable"


def test_r3_two_steps_sharing_a_one_slot_route_wait_for_each_other_and_neither_leaves(tmp_path, stand_in,
                                                                                         monkeypatch):
    """R3: steps A and B share one slot; A waits for B's slow calls (3 s each) and has two stray rate limits (no
    wait asked). Neither leaves and nothing is held: a wait for a free slot is no one's fault. Steady under load: by
    its second refusal A has two working calls of 1 s each (2 s worked), so its quick refusals would have to take 2 s
    to tip the judge; the waits behind B (about 3 s for each refused call) would tip it if they were counted."""
    monkeypatch.setenv("AR_HARNESS_RATE_WAIT_FIRST_SECONDS", "1")
    judged, real = [], cooling.unreliable
    monkeypatch.setattr(cooling, "unreliable", lambda *args: judged.append(args) or real(*args))
    stand_in.plan({"mode": "shared", "tool_turns": 4, "steps": {"Step A": 1.0, "Step B": 3.0},
                   "fail": {"Step A#2": "429-now", "Step A#4": "429-now"}})
    pool = _pool(_route(stand_in))
    steps = [_step(tmp_path, stand_in, name, provider=pool) for name in ("a", "b")]
    threads = [threading.Thread(target=_go, args=(step, f"Step {name}: read and report."))
               for step, name in zip(steps, "AB")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    for step in steps:
        assert getattr(step.outcome, "final_result", None) is not None, (getattr(step.outcome, "code", None),
                                                                          str(step.outcome), step.seconds,
            [(row["event_type"], row.get("outcome")) for row in step.rows if row.get("level") != "INFO"], judged)
        assert step.outcome.final_result.content == "Done.", step.outcome
        assert step.left == [], judged
    assert [row["k"] for row in stand_in.seen() if row["failed"]] == [2, 2, 2, 4, 4, 4]
    assert _held(steps[0].route) is None


def test_r4_a_step_on_a_route_already_held_unreliable_carries_on_with_one_row(tmp_path, stand_in):
    """R4: nothing else could take the step, so it runs on its own route, held as unreliable: the judge stays quiet,
    the step finishes as it did before Source337a, and one row says why."""
    route = _route(stand_in)
    cooling.cool(route.provider_id, reason="unreliable", model=route.model, origin=route.endpoint_origin)
    run = _run(tmp_path, stand_in, "flaky")
    assert run.outcome.final_result.content == "Done." and run.calls == [1, 2, 4, 5]
    assert run.left == [] and len(run.kept) == 1
    assert run.kept[0]["details"] == {"provider_id": "standin.test", "model": "stand-in-model"}


def _left_alone(tmp_path, usage=None, out=False, unhealthy=False):
    """Recovery's own test workflow (deterministic in-process models): wa left its only route as unreliable, which is
    held so; `usage` labels that route, `out` marks its login out for its account as the step fails (after it was
    left), `unhealthy` has the route's status report it unhealthy."""
    from .test_workflow_failure_recovery import _policy, _scenario
    scenario = _scenario(tmp_path, code="route_unreliable")
    worker = scenario.worker.route
    cooling.cool(worker.provider_id, reason="unreliable", model=worker.model)
    reply = scenario.worker.reply

    def failing(document):
        try:
            return reply(document)
        except ModelProviderError:
            if out:
                cooling.mark_out(worker.provider_id)
            raise
    scenario.worker.reply = failing
    rows, statuses = scenario.resolver.configured_model_routes, scenario.resolver.route_statuses
    scenario.resolver.configured_model_routes = lambda: [
        {**row, "usage_policy": usage} if usage and row["route_ref"] == "model-route:worker" else row for row in rows()]
    scenario.resolver.route_statuses = lambda: cooling.overlay(
        [{**row, "active_health": False} if unhealthy and row["route_ref"] == "model-route:worker" else row
         for row in statuses()], scenario.resolver.configured_model_routes)
    scenario.create(failure_recovery=_policy())
    return scenario, scenario.run()


def test_r4_a_left_step_with_no_other_route_is_rerun_on_its_own_held_route(tmp_path, fresh_marks):
    """R4: the step left its only route (paid) as unreliable; recovery reruns it there, with one decision row."""
    scenario, result = _left_alone(tmp_path)
    assert result["status"] == "accepted", result["reason"]
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["code"], decision["action"], "to_route_ref" in decision) == ("route_unreliable", "retry", False)
    assert scenario.counts()["wa"] == 2


@pytest.mark.parametrize("usage,out,unhealthy", [("free_tier", False, False), ("trial", False, False),
                                                 (None, True, False), (None, False, True)])
def test_s1_a_free_route_or_one_refused_for_more_than_its_hold_is_not_rerun_on_itself(tmp_path, fresh_marks, usage,
                                                                                      out, unhealthy):
    """S1: the user's free rule (a free or trial route gets a backup, never a retry); a route marked out for its
    account after it was left; a route whose status says unhealthy (selection refuses it for that, not only its
    hold): no rerun on it. The step ends as it did before Source337a when nothing else can take it."""
    scenario, result = _left_alone(tmp_path, usage, out, unhealthy)
    assert result["status"] != "accepted" and scenario.counts()["wa"] == 1, result
    assert not [decision for round_ in result["rounds"][1:] for decision in round_.get("recovery", {}).get(
        "decisions", [])], "no rerun is decided (before S1 one was, and the out mark refused it at dispatch)"
    assert "recovery_candidates_exhausted:wa" in result["reason"] or "recovery_no_eligible_route:wa" in result["reason"], \
        result["reason"]


def test_r4_a_left_step_takes_another_route_before_its_own(tmp_path, fresh_marks):
    """R4: with another connected route, a left step goes there; its own route is the last choice."""
    from .test_workflow_failure_recovery import _own_provider_backup, _policy
    scenario = _own_provider_backup(tmp_path, "route_unreliable", False)
    scenario.create(failure_recovery=_policy())
    result = scenario.run()
    assert result["status"] == "accepted", result["reason"]
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["action"], decision.get("to_route_ref")) == ("fallback", "model-route:backup")
    assert len(scenario.backup.requests) == 1


def test_r5_the_count_starts_again_once_the_last_wait_ended_longer_ago_than_the_cap(fresh_marks, monkeypatch):
    """R5, with a moved clock: a repeat soon after the last wait ended doubles it; one after more than the rate-wait
    cap (rate_wait_cap_seconds, 3600 s) starts again at the first wait."""
    clock = [1_000_000.0]
    real_time = time
    monkeypatch.setattr(cooling, "time", SimpleNamespace(time=lambda: clock[0], monotonic=real_time.monotonic,
                                                         sleep=real_time.sleep))
    key = cooling._model_key("standin.test", None, "stand-in-model")

    def mark():
        cooling.cool("standin.test", reason="unreliable", model="stand-in-model")
        row = cooling._rows[key]
        return row["strikes"], round(row["until"] - clock[0])
    assert mark() == (1, 300)
    clock[0] = cooling._rows[key]["until"] + 1
    assert mark() == (2, 600)
    clock[0] = cooling._rows[key]["until"] + cooling.setting("rate_wait_cap_seconds") - 1
    assert mark() == (3, 1200), "within the cap the count goes on"
    clock[0] = cooling._rows[key]["until"] + cooling.setting("rate_wait_cap_seconds") + 1
    assert mark() == (1, 300), "past the cap it starts again"
