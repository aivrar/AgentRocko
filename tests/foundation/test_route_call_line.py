"""A busy route makes a call wait for its turn; it does not fail the call."""
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko.endpoint_model_pool import _PoolExecutor
from agent_rocko.gateway_cli_routes import GatewayCliRoutes, _CliExecutor, default_routes
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelRoute,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import ResourceGovernedModelExecutor
from agent_rocko.lm_studio_lifecycle import LMStudioSlotsBusy, _OwnedExecutor
from agent_rocko.model_provider import ModelProviderError, ModelRouteBusy
from agent_rocko.mediated_model_tools import _TaskBudget
from agent_rocko.model_route_selection import select_model_route
from agent_rocko.on_demand_models import OnDemandModels
from agent_rocko.route_call_line import RouteCallLine, route_call_class

from .test_mediated_task_budget import _compose, _request
from .test_mediated_tool_execution import _ScriptedProvider, _environment
from .test_on_demand_models import Fleet, LMStudio, lm_recipe, save

PROVIDER = "openai.codex-cli"
ROUTE = "model-route:cli/codex"
WAIT = 5


def _until(check):
    deadline = time.monotonic() + WAIT
    while not check():
        assert time.monotonic() < deadline, "bounded test wait expired"
        time.sleep(0.005)


class _Adapter:
    route = ModelRoute(PROVIDER, "http://127.0.0.1:18001/v1", "test")
    context_tokens = 32768
    process_group_recovery_supported = True

    def __init__(self):
        self.release = threading.Semaphore(0)
        self.started = []
        self.lock = threading.Lock()

    def execute(self, request, **kwargs):
        with self.lock:
            self.started.append(request)
        assert self.release.acquire(timeout=WAIT)
        return ModelExecutionResult(
            request_id=getattr(request, "request_id", "plain"), provider_id=PROVIDER,
            endpoint_origin="http://127.0.0.1:18001", requested_model="test", observed_model="test",
            privacy="local_only", content="ok", finish_reason="stop", usage=None, started_at_ns=1,
            completed_at_ns=2, latency_ms=1.0, time_to_first_token_ms=0.1, stream_event_count=1, response_sha256="0" * 64)

    def execute_with_process_observer(self, request, **kwargs):
        kwargs.pop("process_observer", None)
        kwargs.pop("cpu_millicores", None)
        kwargs.pop("operation_id", None)
        return self.execute(request, **kwargs)


def _owner(tmp_path, adapter, capacity=1):
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: adapter)
    rows = default_routes()
    rows[0] = dict(rows[0], capacity=capacity)
    owner.configure(rows)
    return owner


def _status(owner):
    return next(r for r in owner.route_statuses() if r["route_ref"] == ROUTE)


def _run(target, *args, **kwargs):
    box = {}

    def body():
        try:
            box["result"] = target(*args, **kwargs)
        except BaseException as error:
            box["error"] = error
    thread = threading.Thread(target=body)
    thread.start()
    return thread, box


def test_second_call_on_a_full_login_waits_and_then_runs(tmp_path):
    adapter = _Adapter()
    owner = _owner(tmp_path, adapter)
    route = owner.executor(ROUTE)
    first, _ = _run(route.execute, "one", cancellation=threading.Event())
    _until(lambda: adapter.started == ["one"])
    second, box = _run(route.execute, "two", cancellation=threading.Event())
    _until(lambda: _status(owner)["queued_invocation_count"] == 1)
    assert _status(owner)["queueing_enabled"] is True and _status(owner)["capacity_state"] == "saturated"
    assert adapter.started == ["one"] and "error" not in box
    adapter.release.release()
    first.join(WAIT)
    _until(lambda: adapter.started == ["one", "two"])
    adapter.release.release()
    second.join(WAIT)
    assert box["result"].content == "ok"
    row = _status(owner)
    assert row["active_invocation_count"] == 0 and row["queued_invocation_count"] == 0


def test_two_calls_the_broker_admits_both_finish_on_a_one_slot_route(tmp_path):
    """The broker counts 2 for this provider and the route counts 1: the second call used to fail."""
    slots = {PROVIDER: 2}
    budget = ResourceBudget(ResourceVector(100, 0, 10, 0, 0, {}, provider_slots_by_provider=slots),
                            ResourceVector(0, 0, 0, 0, 0, {}), ResourceVector(0, 0, 0, 0, 0, {}))
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", budget)
    adapter = _Adapter()
    route = _owner(tmp_path, adapter).executor(ROUTE)
    governed = ResourceGovernedModelExecutor(
        route, broker, owner_instance_id="instance-1",
        requested=ResourceVector(10, 0, 1, 0, 0, {}, provider_slots_by_provider={PROVIDER: 1}))
    request = [ModelRequest(f"request-{n}", (ModelMessage("user", "hello"),)) for n in range(2)]
    first, one = _run(governed.execute, request[0], cancellation=threading.Event())
    _until(lambda: len(adapter.started) == 1)
    second, two = _run(governed.execute, request[1], cancellation=threading.Event())
    time.sleep(0.2)
    assert "error" not in two, two.get("error")
    adapter.release.release()
    adapter.release.release()
    first.join(WAIT), second.join(WAIT)
    assert one["result"].content == "ok" and two["result"].content == "ok"
    assert len(adapter.started) == 2


def test_a_caller_with_no_cancellation_signal_keeps_the_immediate_refusal(tmp_path):
    adapter = _Adapter()
    route = _owner(tmp_path, adapter).executor(ROUTE)
    first, _ = _run(route.execute, "one", cancellation=threading.Event())
    _until(lambda: adapter.started == ["one"])
    with pytest.raises(ModelRouteBusy, match="capacity"):
        route.execute("two")
    adapter.release.release()
    first.join(WAIT)


def test_stop_while_waiting_ends_the_wait_and_never_calls_the_route(tmp_path):
    adapter = _Adapter()
    route = _owner(tmp_path, adapter).executor(ROUTE)
    first, _ = _run(route.execute, "one", cancellation=threading.Event())
    _until(lambda: adapter.started == ["one"])
    cancel = threading.Event()
    second, box = _run(route.execute, "two", cancellation=cancel)
    _until(lambda: route.owner.line.waiting(route.key) == 1)
    cancel.set()
    second.join(WAIT)
    assert isinstance(box["error"], ModelExecutionCancelled)
    assert route.owner.line.waiting(route.key) == 0
    adapter.release.release()
    first.join(WAIT)
    assert adapter.started == ["one"]


def test_shutdown_while_waiting_gets_the_routes_own_stopping_error(tmp_path):
    adapter = _Adapter()
    owner = _owner(tmp_path, adapter)
    route = owner.executor(ROUTE)
    first, _ = _run(route.execute, "one", cancellation=threading.Event())
    _until(lambda: adapter.started == ["one"])
    second, box = _run(route.execute, "two", cancellation=threading.Event())
    _until(lambda: owner.line.waiting(route.key) == 1)
    owner.stop()
    second.join(WAIT)
    assert isinstance(box["error"], ModelProviderError) and box["error"].code == "provider_cancelled"
    adapter.release.release()
    first.join(WAIT)
    assert adapter.started == ["one"]


def test_a_budget_deadline_keeps_its_own_failure_while_waiting():
    class Deadline(threading.Event):
        reason = "workflow_deadline"
    line, signal = RouteCallLine(), Deadline()
    signal.set()

    def never(entered):
        raise AssertionError("a stopped call must not reach the route")
    with pytest.raises(ModelProviderError) as stopped:
        line.attempt(call=never, busy=ModelRouteBusy, cancellation=signal)
    assert stopped.value.code == "workflow_timeout"


def test_interactive_calls_go_ahead_of_earlier_batch_work(tmp_path):
    adapter = _Adapter()
    owner = _owner(tmp_path, adapter)
    route = owner.executor(ROUTE)
    first, _ = _run(route.execute, "holder", cancellation=threading.Event())
    _until(lambda: adapter.started == ["holder"])
    batch, _ = _run(route.execute, "batch", cancellation=threading.Event())
    _until(lambda: owner.line.waiting(route.key) == 1)

    def chat():
        with route_call_class("interactive"):
            return route.execute("chat", cancellation=threading.Event())
    interactive, _ = _run(chat)
    _until(lambda: owner.line.waiting(route.key) == 2)
    for _ in range(3):
        adapter.release.release()
    for thread in (first, batch, interactive):
        thread.join(WAIT)
    assert adapter.started == ["holder", "chat", "batch"]


def test_capacity_two_runs_two_at_once_and_holds_the_third(tmp_path):
    adapter = _Adapter()
    owner = _owner(tmp_path, adapter, capacity=2)
    route = owner.executor(ROUTE)
    threads = []
    for name in ("one", "two"):
        threads.append(_run(route.execute, name, cancellation=threading.Event())[0])
        _until(lambda: name in adapter.started)
    threads.append(_run(route.execute, "three", cancellation=threading.Event())[0])
    _until(lambda: owner.line.waiting(route.key) == 1)
    assert adapter.started == ["one", "two"]
    for _ in range(3):
        adapter.release.release()
    for thread in threads:
        thread.join(WAIT)
    assert sorted(adapter.started) == ["one", "three", "two"]


def test_a_busy_error_after_entering_is_a_real_failure_and_is_not_retried():
    line, calls = RouteCallLine(), []

    def call(entered):
        calls.append(1)
        entered()
        raise ModelRouteBusy("raised by work that already started")
    with pytest.raises(ModelRouteBusy):
        line.attempt(call=call, busy=ModelRouteBusy, cancellation=threading.Event())
    assert calls == [1] and line.waiting() == 0


def test_a_call_that_fails_while_the_line_holds_others_lets_the_next_one_go():
    line, order = RouteCallLine(), []
    gate = threading.Event()

    def failing(entered):
        order.append("failing")
        gate.wait(WAIT)
        raise ValueError("route changed")
    thread, box = _run(line.attempt, call=failing, busy=ModelRouteBusy, cancellation=threading.Event())
    _until(lambda: order == ["failing"])

    def next_call(entered):
        order.append("next")
        entered()
        return "ok"
    waiter, result = _run(line.attempt, call=next_call, busy=ModelRouteBusy, cancellation=threading.Event())
    _until(lambda: line.waiting() == 2)
    gate.set()
    thread.join(WAIT), waiter.join(WAIT)
    assert isinstance(box["error"], ValueError) and result["result"] == "ok" and order == ["failing", "next"]


def test_raising_capacity_during_a_call_lets_the_waiter_in(tmp_path):
    adapter = _Adapter()
    owner = _owner(tmp_path, adapter)
    route = owner.executor(ROUTE)
    first, _ = _run(route.execute, "one", cancellation=threading.Event())
    _until(lambda: adapter.started == ["one"])
    second, box = _run(route.execute, "two", cancellation=threading.Event())
    _until(lambda: owner.line.waiting(route.key) == 1)
    rows = owner.snapshot()["routes"]
    rows[0]["capacity"] = 2
    owner.configure(rows)
    _until(lambda: adapter.started == ["one", "two"])
    adapter.release.release(), adapter.release.release()
    first.join(WAIT), second.join(WAIT)
    assert box["result"].content == "ok" and _status(owner)["capacity"] == 2


def test_any_other_route_change_still_waits_for_active_calls(tmp_path):
    adapter = _Adapter()
    owner = _owner(tmp_path, adapter)
    first, _ = _run(owner.executor(ROUTE).execute, "one", cancellation=threading.Event())
    _until(lambda: adapter.started == ["one"])
    rows = owner.snapshot()["routes"]
    rows[0]["timeout_seconds"] = 300  # Source276: a typed change; the default row's timeout is automatic (null)
    with pytest.raises(ModelProviderError, match="Wait for active"):
        owner.configure(rows)
    adapter.release.release()
    first.join(WAIT)
    owner.configure(rows)
    assert owner.snapshot()["routes"][0]["timeout_seconds"] == rows[0]["timeout_seconds"]


def test_a_free_tier_line_rides_out_a_cooldown_instead_of_failing():
    adapter = _Adapter()
    route = _PoolExecutor(adapter, 1)
    route._permits.cooldown_until = time.monotonic() + 1
    thread, box = _run(route.execute, "one", cancellation=threading.Event())
    _until(lambda: route.status("endpoint:test")["queued_invocation_count"] == 1)
    assert adapter.started == []
    _until(lambda: adapter.started == ["one"])
    adapter.release.release()
    thread.join(WAIT)
    assert box["result"].content == "ok"


def _leased_route(cooldown_seconds):
    adapter = _Adapter()
    adapter.timeout_seconds = 60
    route = _PoolExecutor(adapter, 1)
    route._permits.cooldown_until = time.monotonic() + cooldown_seconds

    def call():
        with route_call_class("batch", time.time_ns() + 1800 * 1_000_000_000):
            return route.execute("one", cancellation=threading.Event())
    return route, adapter, call


def test_a_cooldown_that_outlasts_the_lease_leaves_at_once_with_nothing_sent():
    route, adapter, call = _leased_route(3600)
    started = time.monotonic()
    with pytest.raises(ModelRouteBusy, match=r"cooling down for another 3600 seconds.*Nothing was sent"):
        call()
    assert time.monotonic() - started < 5 and adapter.started == []
    assert route.status("endpoint:test")["queued_invocation_count"] == 0


def test_a_cooldown_the_lease_can_outlast_is_still_ridden_out():
    route, adapter, call = _leased_route(1)
    thread, box = _run(call)
    _until(lambda: adapter.started == ["one"])
    adapter.release.release()
    thread.join(WAIT)
    assert box["result"].content == "ok"


def test_a_cooldown_still_refuses_a_call_that_nothing_can_stop():
    route = _PoolExecutor(_Adapter(), 1)
    route._permits.cooldown_until = time.monotonic() + 60
    with pytest.raises(ModelProviderError) as refused:
        route.execute("one")
    assert refused.value.code == "upstream_status"


def test_on_demand_wait_leaves_before_a_short_lease_can_waste_a_call(tmp_path):
    fleet = Fleet()
    entered, release = threading.Semaphore(0), threading.Event()
    original = fleet.infer

    def infer(ref, request, **kwargs):
        entered.release()
        assert release.wait(WAIT)
        return original(ref, request, **kwargs)
    fleet.infer = infer
    manager = OnDemandModels(tmp_path, fleet=fleet)
    ref = save(manager)["route_ref"]
    route = manager.executor(ref, "alice", "turn")
    route.ensure_model_loaded()
    holders = [_run(route.execute, f"holder-{n}", cancellation=threading.Event())[0]
               for n in range(manager.spec(manager._routes[ref]["record"])[1])]
    for _ in holders:
        assert entered.acquire(timeout=WAIT)

    def short_lease():
        with route_call_class("batch", time.time_ns() + 1_000_000_000):
            return route.execute("late", cancellation=threading.Event())
    waiter, box = _run(short_lease)
    waiter.join(WAIT)
    assert isinstance(box.get("error"), ModelRouteBusy) and "Nothing was sent" in str(box["error"])
    release.set()
    for thread in holders:
        thread.join(WAIT)


@pytest.mark.parametrize("stoppable", [True, False])
def test_a_slow_cold_load_waits_unless_nothing_could_stop_the_wait(tmp_path, monkeypatch, stoppable):
    manager = OnDemandModels(tmp_path, fleet=Fleet())
    state = {"lock": threading.RLock()}
    release = threading.Event()

    def hold():
        with state["lock"]:
            release.wait(WAIT)
    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    _until(lambda: not state["lock"].acquire(blocking=False) or state["lock"].release())
    clock = iter(range(0, 10 ** 6, 200))  # Each look at the clock is past the old 120 s limit.
    monkeypatch.setattr("agent_rocko.on_demand_models.time", SimpleNamespace(monotonic=lambda: next(clock)))
    threading.Timer(0.4, release.set).start()
    if stoppable:
        with manager._request_lock(state, threading.Event()):
            pass
    else:
        with pytest.raises(ModelRouteBusy, match="still loading"):
            with manager._request_lock(state, None):
                pass
    release.set()
    holder.join(WAIT)


def test_endpoint_route_waits_and_reports_its_line():
    adapter = _Adapter()
    route = _PoolExecutor(adapter, 1)
    first, _ = _run(route.execute, "one", cancellation=threading.Event())
    _until(lambda: adapter.started == ["one"])
    second, box = _run(route.execute, "two", cancellation=threading.Event())
    _until(lambda: route.status("endpoint:test")["queued_invocation_count"] == 1)
    assert route.status("endpoint:test")["queueing_enabled"] is True
    adapter.release.release(), adapter.release.release()
    first.join(WAIT), second.join(WAIT)
    assert box["result"].content == "ok" and adapter.started == ["one", "two"]


def _lm_executor(capacity):
    class Owner:
        _state = threading.RLock()
        _closing = False
        _stop = threading.Event()
        _external = {}
        _active = {}
        _last_activity = {}
        route_line = RouteCallLine()
        request_timeout_seconds = 180

        def _get(self, instance_id):
            return {"state": "ready", "inference_capacity": capacity}

    class Adapter(_Adapter):
        instance_id = "instance-1"
    return _OwnedExecutor(Owner(), Adapter())


def test_lm_studio_route_waits_and_counting_never_waits():
    route = _lm_executor(1)
    adapter = route.adapter
    first, _ = _run(route.execute, "one", cancellation=threading.Event())
    _until(lambda: adapter.started == ["one"])
    second, box = _run(route.execute, "two", cancellation=threading.Event())
    _until(lambda: route.owner.route_line.waiting("instance-1") == 1)
    adapter.measure_prompt_tokens = lambda request, **kwargs: 7
    assert route.measure_prompt_tokens("count", cancellation=threading.Event()) is None
    adapter.release.release(), adapter.release.release()
    first.join(WAIT), second.join(WAIT)
    assert box["result"].content == "ok"
    route.owner._active["instance-1"] = 1
    with pytest.raises(LMStudioSlotsBusy):
        route.execute("three")


def test_on_demand_wait_leaves_the_finisher_free_and_a_count_never_waits(tmp_path):
    fleet = Fleet()
    entered, release = threading.Semaphore(0), threading.Event()
    original = fleet.infer

    def infer(ref, request, **kwargs):
        entered.release()
        assert release.wait(WAIT)
        return original(ref, request, **kwargs)
    fleet.infer = infer
    manager = OnDemandModels(tmp_path, fleet=fleet)
    ref = save(manager)["route_ref"]
    route = manager.executor(ref, "alice", "turn")
    route.ensure_model_loaded()
    state = manager._routes[ref]
    holders = []
    for n in range(manager.spec(state["record"])[1]):
        holders.append(_run(route.execute, f"holder-{n}", cancellation=threading.Event())[0])
        assert entered.acquire(timeout=WAIT)
    waiter, box = _run(route.execute, "waiter", cancellation=threading.Event())
    _until(lambda: manager.route_line.waiting(ref) == 1)
    row = manager.route_statuses()[0]
    assert (row["queued_invocation_count"], row["available_capacity"], row["capacity_state"]) == (1, 0, "saturated")
    chosen = select_model_route({"candidate_route_refs": [ref], "role": "worker", "minimum_context_tokens": 1024,
                                 "privacy": "local_only"},
        routes=[dict(route_ref=ref, provider_id="agent-rocko-local", model="local", privacy="local",
                     supported_roles=["worker"], context_tokens=row["context_tokens"])],
        statuses=manager.route_statuses())
    assert chosen["selected_route_ref"] == ref and chosen["selected_waits_in_line"] is True
    assert route.measure_prompt_tokens("count", cancellation=threading.Event()) is None
    assert manager.route_line.waiting(ref) == 1
    assert state["lock"].acquire(timeout=1), "a waiting call must not hold the setup lock"
    state["lock"].release()
    release.set()
    for thread in (*holders, waiter):
        thread.join(WAIT)
    assert box["result"] == "waiter" and state["active"] == 0


def test_a_saved_lm_studio_setup_gets_its_own_refusal_when_lm_studio_is_gone(tmp_path):
    manager = OnDemandModels(tmp_path, lmstudio=LMStudio())
    ref = save(manager, lm_recipe())["route_ref"]
    gone = OnDemandModels(tmp_path)
    with pytest.raises(ModelProviderError, match="LM Studio"):
        gone.executor(ref, "alice", "turn").execute("hello", cancellation=threading.Event())


def test_many_calls_on_two_slots_all_finish_and_never_exceed_the_limit(tmp_path):
    class Quick(_Adapter):
        peak = running = 0

        def execute(self, request, **kwargs):
            with self.lock:
                Quick.running += 1
                Quick.peak = max(Quick.peak, Quick.running)
            time.sleep(0.01)
            with self.lock:
                Quick.running -= 1
            return request

    owner = _owner(tmp_path, Quick(), capacity=2)
    route = owner.executor(ROUTE)
    runs = [_run(route.execute, n, cancellation=threading.Event()) for n in range(12)]
    for thread, _ in runs:
        thread.join(WAIT)
        assert not thread.is_alive(), "a waiting call never got its turn"
    assert sorted(box["result"] for _, box in runs) == list(range(12))
    assert Quick.peak == 2 and owner.line.waiting(route.key) == 0
    assert _status(owner)["active_invocation_count"] == 0


def _budget(seconds, explicit=None):
    now = time.time_ns()
    return _TaskBudget(explicit, time.time_ns, deadline_ns=now + int(seconds * 1e9), observed_wall_ns=now,
                       attached_wall_ns=now, attached_monotonic_ns=time.monotonic_ns())


def test_time_in_line_does_not_spend_a_phase_budget():
    budget, line, free = _budget(0.5), RouteCallLine(), threading.Event()

    def call(entered):
        if not free.is_set():
            raise ModelRouteBusy("full")
        entered()
        return budget.is_set()
    threading.Timer(1.0, free.set).start()
    assert line.attempt(call=call, busy=ModelRouteBusy, cancellation=budget) is False
    time.sleep(0.7)
    assert budget.is_set() and budget.reason == "deadline_exhausted"


def test_stop_still_ends_a_wait_while_the_budget_clock_is_held():
    explicit = threading.Event()
    budget, line = _budget(30, explicit), RouteCallLine()

    def full(entered):
        raise ModelRouteBusy("full")
    threading.Timer(0.3, explicit.set).start()
    with pytest.raises(ModelExecutionCancelled):
        line.attempt(call=full, busy=ModelRouteBusy, cancellation=budget)
    assert line.waiting() == 0


def test_a_waiting_call_leaves_the_line_when_its_lease_gets_too_short_to_finish():
    line, calls = RouteCallLine(), []

    def full(entered):
        calls.append(1)
        raise ModelRouteBusy("full")
    with route_call_class("batch", time.time_ns() + 180_500_000_000):
        with pytest.raises(ModelRouteBusy, match="Nothing was sent"):
            line.attempt(call=full, busy=ModelRouteBusy, cancellation=threading.Event(), call_timeout_seconds=180)
    assert calls and line.waiting() == 0


def test_a_call_that_never_waited_is_not_stopped_by_a_short_lease():
    line = RouteCallLine()
    with route_call_class("batch", time.time_ns() + 5_000_000_000):
        ran = line.attempt(call=lambda entered: "ran", busy=ModelRouteBusy, cancellation=threading.Event(),
                           call_timeout_seconds=180)
    assert ran == "ran"


def test_a_released_slot_wakes_the_next_call_without_waiting_for_the_fallback_tick(tmp_path, monkeypatch):
    monkeypatch.setattr("agent_rocko.route_call_line._TICK_SECONDS", 60)
    adapter = _Adapter()
    owner = _owner(tmp_path, adapter)
    route = owner.executor(ROUTE)
    first, _ = _run(route.execute, "one", cancellation=threading.Event())
    _until(lambda: adapter.started == ["one"])
    second, box = _run(route.execute, "two", cancellation=threading.Event())
    _until(lambda: owner.line.waiting(route.key) == 1)
    time.sleep(0.05)  # Let the waiter reach its long wait.
    adapter.release.release(), adapter.release.release()
    first.join(WAIT), second.join(WAIT)
    assert not second.is_alive() and box["result"].content == "ok"


def test_a_route_change_during_a_wait_reaches_the_waiter_as_the_routes_own_error(tmp_path):
    adapter = _Adapter()
    owner = _owner(tmp_path, adapter)
    route = owner.executor(ROUTE)
    first, _ = _run(route.execute, "one", cancellation=threading.Event())
    _until(lambda: adapter.started == ["one"])
    second, box = _run(route.execute, "two", cancellation=threading.Event())
    _until(lambda: owner.line.waiting(route.key) == 1)
    with owner._lock:  # configure() refuses during a call; this is a change landing just after the release.
        owner._rows = [dict(r, timeout_seconds=300) if r["id"] == route.row["id"] else r
                       for r in owner._rows]
    adapter.release.release()
    first.join(WAIT), second.join(WAIT)
    assert box["error"].code == "model_configuration_changed" and adapter.started == ["one"]
    assert owner.line.waiting(route.key) == 0


def test_the_phase_clock_stops_through_the_real_mediated_path_and_the_call_still_runs(tmp_path):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [("done", ())])
    provider.native_tool_owner = False
    row = {"id": "cli-test", "transport": "grok_cli", "profile": "test", "capacity": 1, "context_tokens": 32768,
           "timeout_seconds": 1}
    key = ("grok_cli", "test")
    owner = SimpleNamespace(_lock=threading.Lock(), _stop=threading.Event(), _rows=[row], _active={key: 1},
                            line=RouteCallLine())
    composition = _compose(environment, _CliExecutor(owner, row, provider, key), seconds=1)

    def free():
        with owner._lock:
            owner._active[key] = 0
        owner.line.released()
    timer = threading.Timer(2.0, free)  # Twice the phase budget.
    timer.start()
    try:
        composition.runner.run(_request())
    finally:
        timer.join(WAIT)
    assert len(provider.requests) == 1


def test_one_waiting_batch_call_goes_after_each_protected_call(tmp_path):
    adapter = _Adapter()
    owner = _owner(tmp_path, adapter)
    route = owner.executor(ROUTE)

    def chat(name):
        with route_call_class("interactive"):
            return route.execute(name, cancellation=threading.Event())
    threads = [_run(chat, "lead-1")[0]]
    _until(lambda: adapter.started == ["lead-1"])
    for count, (target, name) in enumerate(((route.execute, "child-1"), (chat, "lead-2"), (chat, "lead-3"),
                                            (route.execute, "child-2")), start=1):
        extra = {"cancellation": threading.Event()} if target == route.execute else {}
        threads.append(_run(target, name, **extra)[0])
        _until(lambda: owner.line.waiting(route.key) == count)
    for _ in threads:
        adapter.release.release()
    for thread in threads:
        thread.join(WAIT)
    assert adapter.started == ["lead-1", "child-1", "lead-2", "child-2", "lead-3"]
