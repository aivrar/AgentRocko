"""Source333a (baby step 5, with the hosted endpoints, paid and free): one backup order for chat backups, workflow
recovery's pool and reviewers. A person picks a preset (or writes an order); "as today" keeps today's exact paths.
The order's wait entry waits for a CLI login only when its back time is known and inside the wait's minutes; the
call then waits on its route's own line, and its start, end and reason are kept in AR's log.

Before: the order was fixed in two copies of tier code (chat_model_backup.next_route and recovery's pool), paid came
only after a paid model (or in Full auto, or for reviewers with paid reviewer backups), and nothing ever waited for a
CLI login due back. What is a stand-in here, and only that: the routes' models (the chat and workflow test hosts),
the CLI program (a real child process in Codex's place) and the rate limits (marks in the saved cooling record).
"""
import json
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import replace

import pytest

from agent_rocko import backup_order
from agent_rocko import model_call_watch
from agent_rocko import model_route_cooling as cooling
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError, ModelRouteBusy
from agent_rocko.harness_settings import STATUS_ENV
from .test_chat_model_backup import capsule, host, answering, Failing


class Log:
    def __init__(self):
        self.rows = []

    def emit(self, **fields):
        self.rows.append(fields)

    def waits(self):
        return [(row["outcome"], row["details"].get("reason")) for row in self.rows
                if row["event_type"] == "backup_order.wait"]


@pytest.fixture
def log(monkeypatch, tmp_path):
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {}, raising=False)
    monkeypatch.setattr(cooling, "_unsaved", [], raising=False)
    monkeypatch.setattr(backup_order, "_open", {}, raising=False)
    monkeypatch.setattr(backup_order, "_waited", OrderedDict(), raising=False)
    cooling.use_path(tmp_path / "route-state.json")
    value = Log()
    monkeypatch.setattr(model_call_watch, "_log", value)
    monkeypatch.setenv(backup_order.ORDER_ENV, "")  # As today; restored after the test.
    monkeypatch.delenv(STATUS_ENV, raising=False)
    return value


def test_the_presets_and_an_own_order_are_read_and_a_bad_one_is_never_saved():
    assert backup_order.parse(None) is None and backup_order.parse("as_today") is None and backup_order.parse("") is None
    assert backup_order.parse("strongest_first") == ("cli", "wait_cli:10", "paid", "unlabelled", "free", "local")
    assert backup_order.parse("free_first") == ("cli", "free", "unlabelled", "paid", "local")
    assert backup_order.parse("no_spending") == ("cli", "wait_cli:10", "free", "local")
    assert backup_order.parse("cli, wait_cli:3 endpoint:deepseek,free") == ("cli", "wait_cli:3", "endpoint:deepseek",
                                                                            "free")
    for bad in ("cli, cheap", "wait_cli:0", "wait_cli:61", "cli,wait_cli:2,wait_cli:3", "cli, cli", 7,
                ", ".join(["cli"] + [f"endpoint:r{index}" for index in range(16)])):
        with pytest.raises(ValueError):
            backup_order.parse(bad)


def test_each_route_has_its_group_and_its_place():
    rows = {"cli": {"route_ref": "model-route:cli/codex", "privacy": "remote_allowed"},
            "paid": {"route_ref": "endpoint:deepseek", "privacy": "remote_allowed", "usage_policy": "metered"},
            "free": {"route_ref": "endpoint:gemini", "privacy": "remote_allowed", "usage_policy": "trial"},
            "unlabelled": {"route_ref": "endpoint:other", "privacy": "remote_allowed"},
            "local": {"route_ref": "endpoint:lm-studio", "privacy": "local_only", "usage_policy": "metered"}}
    assert {name: backup_order.group(row) for name, row in rows.items()} == {name: name for name in rows}
    order = backup_order.parse("no_spending")
    assert [backup_order.rank(order, rows[name]) for name in ("cli", "paid", "free", "unlabelled", "local")] == [
        0, None, 2, None, 3]
    own = backup_order.parse("endpoint:deepseek, cli")
    assert backup_order.rank(own, rows["paid"]) == 0 and backup_order.rank(own, rows["free"]) is None


# The chat backup ---------------------------------------------------------------------------------------------------

ROUTES = [("model-route:cli/claude", "provider.claude", {}),
          ("endpoint:paid", "provider.paid", {"usage_policy": "metered"}),
          ("endpoint:unknown", "provider.unknown", {}),
          ("endpoint:free", "provider.free", {"usage_policy": "free_tier"})]


def _host(tmp_path, routes=ROUTES):
    first = Failing("provider.first", "grok-4.7")
    fabric = host(tmp_path, [("endpoint:first", first, {}),
                             *[(ref, answering(provider, ref), extra) for ref, provider, extra in routes]])
    resolver = fabric.model_route_execution_resolver
    plain = resolver.route_statuses
    # As the app's resolver shows them (model_route_execution.route_statuses): a held login is held on its routes.
    resolver.route_statuses = lambda: cooling.overlay(plain(), resolver.configured_model_routes)
    return fabric


def _save(root, value):
    """The person saves an order on the settings page."""
    from agent_rocko.harness_settings import HarnessSettingsStore, defaults
    store = HarnessSettingsStore(root)
    current = store.snapshot()
    settings = {**(current["settings"] or defaults())}
    if value is None:
        settings.pop("backup_order", None)
    else:
        settings["backup_order"] = value
    store.save(settings, expected_revision=current["revision"], command_id=f"order-{time.time_ns()}",
               actor_id="operator")


def _choose(value):
    """The order AR started with. The chat and workflow test hosts have no saved-settings store, so a backup there
    reads this; the live read of a saved order is its own test below."""
    import os
    os.environ[backup_order.ORDER_ENV] = value or ""


def test_a_saved_order_is_read_live_and_a_start_up_override_still_wins(tmp_path, log, monkeypatch):
    from types import SimpleNamespace
    fabric = SimpleNamespace(workspace_experiments=SimpleNamespace(database_path=tmp_path / "state" / "x.sqlite"))
    assert backup_order.saved(fabric) is None, "as today until chosen"
    _save(tmp_path, "free_first")
    assert backup_order.saved(fabric) == backup_order.PRESETS["free_first"]
    _save(tmp_path, "no_spending")  # The next backup reads it: no restart.
    assert backup_order.saved(fabric) == backup_order.PRESETS["no_spending"]
    monkeypatch.setenv(backup_order.ORDER_ENV, "strongest_first")
    assert backup_order.saved(fabric) == backup_order.PRESETS["no_spending"], "the saved value, read live"
    monkeypatch.setenv(STATUS_ENV, json.dumps({"overridden": ["backup_order"]}))
    assert backup_order.saved(fabric) == backup_order.PRESETS["strongest_first"], "a start-up override wins"
    monkeypatch.delenv(STATUS_ENV)
    broken = SimpleNamespace(workspace_experiments=None)
    assert backup_order.saved(broken) == backup_order.PRESETS["strongest_first"], "unreadable: what AR started with"


def _next(fabric, *, money=False, tried=("provider.first",)):
    chosen = fabric.chat_backups.next_route(capsule(fabric), failed_ref="endpoint:first", tried=set(tried), money=money)
    return None if chosen is None else chosen["route_ref"]


def test_as_today_keeps_the_chat_order_and_its_money_rule(tmp_path, log):
    fabric = _host(tmp_path, ROUTES[1:])
    assert _next(fabric) == "endpoint:free"
    assert _next(fabric, tried=("provider.first", "provider.free")) == "endpoint:unknown"
    assert _next(fabric, tried=("provider.first", "provider.free", "provider.unknown")) is None, "paid needs money"
    assert _next(fabric, money=True, tried=("provider.first", "provider.free", "provider.unknown")) == "endpoint:paid"


def test_strongest_first_takes_paid_before_free_and_needs_no_money_rule(tmp_path, log):
    fabric = _host(tmp_path, ROUTES[1:])
    _choose("strongest_first")
    assert _next(fabric) == "endpoint:paid"
    assert _next(fabric, tried=("provider.first", "provider.paid")) == "endpoint:unknown"


def test_free_first_and_no_spending(tmp_path, log):
    fabric = _host(tmp_path, ROUTES[1:])
    _choose("free_first")
    assert _next(fabric) == "endpoint:free"
    assert _next(fabric, tried=("provider.first", "provider.free", "provider.unknown")) == "endpoint:paid"
    _choose("no_spending")  # Applies to the next backup: no restart.
    assert _next(fabric, money=True) == "endpoint:free"
    assert _next(fabric, money=True, tried=("provider.first", "provider.free")) is None, "never paid or unlabelled"


def test_cli_logins_still_come_first_in_every_preset(tmp_path, log):
    fabric = _host(tmp_path)
    for value in ("strongest_first", "free_first", "no_spending"):
        _choose(value)
        assert _next(fabric) == "model-route:cli/claude", value


def test_the_wait_waits_for_a_cli_login_due_back_in_time_and_not_after(tmp_path, log):
    fabric = _host(tmp_path, [ROUTES[0], ROUTES[1]])
    _choose("strongest_first")
    cooling.cool("provider.claude", seconds=1200)  # Back after the 10 minutes: the wait is skipped.
    assert _next(fabric) == "endpoint:paid"
    assert log.waits() == [("skipped", "back_after_the_wait")]
    cooling.clear("provider.claude")
    cooling.cool("provider.claude", seconds=120)  # Back in 2 minutes: wait for it before paying.
    assert _next(fabric) == "model-route:cli/claude"
    assert log.waits()[-1] == ("started", None)
    assert 115 < cooling.wait_limit("provider.claude") - time.time() <= 126
    assert _next(fabric) == "endpoint:paid", "a login already waited for is not waited for again"


def test_no_wait_while_an_entry_before_it_can_take_the_work(tmp_path, log):
    fabric = _host(tmp_path, [ROUTES[0], ("model-route:cli/codex", "provider.codex", {}), ROUTES[1]])
    _choose("strongest_first")
    cooling.cool("provider.claude", seconds=120)  # Due back in time, but another CLI login is free now.
    # Source335a Z5: the decision still leaves its one wait row (333a asserted none).
    assert _next(fabric) == "model-route:cli/codex" and log.waits() == [("skipped", "usable_route_ahead")]


def test_a_private_chat_under_an_order_with_a_wait_leaves_one_skipped_row(tmp_path, log):
    # Source335a Z5: a private chat never waits for a CLI login, and says so once.
    fabric = _host(tmp_path)
    resolver = fabric.model_route_execution_resolver
    rows = resolver.configured_model_routes
    resolver.configured_model_routes = lambda: [{**row, "privacy": "local_only"} if row["route_ref"] == "endpoint:first"
                                                else row for row in rows()]
    _choose("strongest_first")
    cooling.cool("provider.claude", seconds=120)
    assert _next(fabric) is None, "a private chat's work stays private"
    assert log.waits() == [("skipped", "local_only")]


def test_free_first_has_no_wait(tmp_path, log):
    fabric = _host(tmp_path, [ROUTES[0], ROUTES[1]])
    _choose("free_first")
    cooling.cool("provider.claude", seconds=60)
    assert _next(fabric) == "endpoint:paid" and log.waits() == []


# The wait on a CLI route's own line, through a real child in Codex's place ----------------------------------------

CODEX = "openai.codex-cli"
OWNER = ("session-a", "step-1")  # The call a wait is kept for: its agent's session and its step (second review B4).


class Signal:
    """A call's cancellation: Stop, with the step budget's clock, which a wait holds."""

    def __init__(self):
        self.stop, self.held = threading.Event(), []

    def is_set(self):
        return self.stop.is_set()

    def hold_clock(self):
        self.held.append(time.monotonic())
        return lambda: self.held.append(time.monotonic())


def _codex_route(tmp_path, monkeypatch):
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes
    from .test_model_call_watch import CODEX_END, WatchLimits, codex, item
    started = tmp_path / "started.txt"
    body = (f"open({str(started)!r}, 'a').write(str(time.time()) + chr(10))\n" + item("agent_message", "done")
            + CODEX_END)
    adapter = codex(tmp_path, monkeypatch, body, limits=WatchLimits(5, 5, 20))
    owner = GatewayCliRoutes(tmp_path, installed=lambda transport: True, adapter_factory=lambda *args: adapter)
    return owner.executor("model-route:cli/codex"), adapter, started


def _wait_for(provider, seconds, wait_seconds, owner=OWNER):
    row = {"route_ref": "model-route:cli/codex", "provider_id": provider, "model": None, "privacy": "remote_allowed"}
    return backup_order.begin(row, seconds, wait_seconds, for_what="workflow", owner=owner, once=list(owner))


def test_real_child_a_call_waits_on_its_route_s_line_until_the_login_is_back(tmp_path, monkeypatch, log):
    from .test_model_call_watch import _cli_request
    executor, adapter, started = _codex_route(tmp_path, monkeypatch)
    cooling.cool(CODEX, seconds=1.5)
    _wait_for(CODEX, 1.5, 600)
    signal, began = Signal(), time.time()
    with backup_order.calling_for(OWNER):
        assert executor.execute(_cli_request(stream=False), cancellation=signal).content == "done"
    sent = float(started.read_text(encoding="utf-8").split()[0])
    assert sent - began >= 1.2, "the child started only once the login was back"
    assert signal.held, "the step's clock was held while it waited"
    assert log.waits() == [("started", None), ("ended", "login_back")]


def test_real_child_a_wait_past_its_end_leaves_as_a_busy_route_and_sends_nothing(tmp_path, monkeypatch, log):
    from .test_model_call_watch import _cli_request
    executor, adapter, started = _codex_route(tmp_path, monkeypatch)
    cooling.cool(CODEX, seconds=60)  # The login's mark was renewed past the wait's end.
    cooling.note_wait(CODEX, None, time.time() + 1.0, owner=OWNER)
    began = time.monotonic()
    with backup_order.calling_for(OWNER), pytest.raises(ModelRouteBusy) as busy:
        executor.execute(_cli_request(stream=False), cancellation=Signal())
    assert busy.value.code == "capacity_exhausted" and time.monotonic() - began < 5
    assert not started.exists(), "nothing was sent"
    assert log.waits() == [("ended", "wait_over")]


def test_real_child_stop_ends_a_wait(tmp_path, monkeypatch, log):
    from .test_model_call_watch import _cli_request
    executor, adapter, started = _codex_route(tmp_path, monkeypatch)
    cooling.cool(CODEX, seconds=60)
    _wait_for(CODEX, 60, 600)
    signal = Signal()
    threading.Timer(0.5, signal.stop.set).start()
    with backup_order.calling_for(OWNER), pytest.raises(ModelProviderError):
        executor.execute(_cli_request(stream=False), cancellation=signal)
    assert not started.exists() and log.waits()[-1] == ("ended", "stopped")


def test_a_call_on_a_held_login_the_order_did_not_choose_is_sent_as_today(tmp_path, monkeypatch, log):
    from .test_model_call_watch import _cli_request
    executor, adapter, started = _codex_route(tmp_path, monkeypatch)
    cooling.cool(CODEX, seconds=60)
    assert executor.execute(_cli_request(stream=False), cancellation=Signal()).content == "done"
    assert log.waits() == []


def test_a_login_marked_out_is_skipped_unless_the_order_waits_for_it(tmp_path, log):
    # A step's route whose login is out (here, Claude's allowance until its reset) is refused before its call
    # (Source125). The order's wait chose this login, so its call goes on to the route's line, where it waits.
    from types import SimpleNamespace
    from agent_rocko.model_harness_runtime import _skip_a_login_marked_out
    from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
    route = SimpleNamespace(provider_id=CODEX, model="gpt-5.5")
    cooling.mark_out(CODEX, reset_at=time.time() + 300, reason="limit")
    with backup_order.calling_for(OWNER):
        with pytest.raises(ModelRouteExecutionUnavailable):
            _skip_a_login_marked_out(route, Signal())
        _wait_for(CODEX, 300, 600)
        _skip_a_login_marked_out(route, Signal())
        assert backup_order.login_wait(CODEX, "gpt-5.5") is not None
        with pytest.raises(ModelRouteExecutionUnavailable):  # B4: a call with no Stop signal never waits.
            _skip_a_login_marked_out(route, None)
    # B4: every other call on the login is refused at once, as before: another agent, another step, no call named.
    for other in (("session-b", "step-1"), ("session-a", "step-2"), None):
        with backup_order.calling_for(other), pytest.raises(ModelRouteExecutionUnavailable):
            _skip_a_login_marked_out(route, Signal())


def test_a_restart_keeps_the_wait(tmp_path, log):
    cooling.cool(CODEX, seconds=300)
    _wait_for(CODEX, 300, 600)
    limit = cooling.wait_limit(CODEX)
    cooling._rows.clear()
    cooling.use_path(tmp_path / "route-state.json")  # What a restart reads.
    assert cooling.wait_limit(CODEX) == limit
    backup_order._open.clear()  # What a restart starts with.
    with backup_order.calling_for(OWNER):
        wait = backup_order.login_wait(CODEX)
    assert wait is not None and 290 < wait.left() <= 300
    cooling.cool(CODEX, seconds=400)  # A renewed mark keeps the wait's end, and the call it is for.
    assert cooling.wait_limit(CODEX) == limit == cooling.wait_limit(CODEX, owner=OWNER)


# Workflow recovery's pool ------------------------------------------------------------------------------------------


def _pool(tmp_path, order, held_cli=None):
    from .test_orchestration_workflow import _Adapter
    from .test_workflow_failure_recovery import _policy, _scenario
    scenario = _scenario(tmp_path, code="unsupported_tool_calls", persistent=True, backup=False)
    added = {}
    routes = [("endpoint:paid", "resolved.paid-worker", "metered"), ("endpoint:free", "resolved.free-worker", "free_tier")]
    if held_cli is not None:  # A CLI login held by a rate limit, back in `held_cli` seconds.
        routes.append(("model-route:cli/held", "resolved.cli-worker", None))  # A CLI login's own route (B1).
        cooling.cool("resolved.cli-worker", seconds=held_cli)
    for ref, provider, usage in routes:
        adapter = _Adapter("worker", lambda document: json.dumps({"worker": document["assignment"]["workload_id"],
                                                                  "ok": True}))
        adapter.route = replace(adapter.route, provider_id=provider, model=ref.split(":")[-1],
                                privacy="remote_allowed")
        adapter.native_tool_owner, adapter.context_tokens, adapter.host_only_exchange = False, 32768, True
        scenario.resolver.executors[ref] = adapter
        added[ref] = (adapter, usage)
    rows = scenario.resolver.configured_model_routes
    scenario.resolver.configured_model_routes = lambda: [
        {**row, "usage_policy": added[row["route_ref"]][1]} if added.get(row["route_ref"], (0, None))[1] else row
        for row in rows()]
    if order is not None:
        _choose(order)
    scenario.create(failure_recovery=_policy(retry_once=False, privacy="remote_allowed"))
    result = scenario.run()
    return result, {ref: len(adapter.requests) for ref, (adapter, _) in added.items()}


@pytest.mark.parametrize("order,taken", [(None, "endpoint:free"), ("strongest_first", "endpoint:paid"),
                                         ("free_first", "endpoint:free"), ("no_spending", "endpoint:free")])
def test_recovery_takes_the_order_s_next_route(tmp_path, log, order, taken):
    result, _ = _pool(tmp_path, order)
    # The order's whole effect is this choice. The fixture doesn't admit work on a remote route, so the round after
    # the move stays pending (as in test_paid_routes_back_up_a_reviewer_first_only_when_switched_on).
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["action"], decision["to_route_ref"]) == ("fallback", taken)


@pytest.mark.parametrize("back_in,taken,waits", [(120, "model-route:cli/held", [("started", None)]),
                                                  (1200, "endpoint:paid", [("skipped", "back_after_the_wait")])])
def test_recovery_waits_for_a_cli_login_due_back_before_paying(tmp_path, log, back_in, taken, waits):
    result, _ = _pool(tmp_path, "strongest_first", held_cli=back_in)
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["action"], decision["to_route_ref"]) == ("fallback", taken)
    assert log.waits() == waits
    if back_in == 120:
        assert 115 < cooling.wait_limit("resolved.cli-worker") - time.time() <= 126, "kept on the login's mark"


def test_the_order_is_a_setting_checked_saved_and_handed_over_at_start():
    from agent_rocko.harness_settings import defaults, normalize_settings, startup_environment
    saved = normalize_settings({**defaults(), "backup_order": " free_first "})
    assert saved["backup_order"] == "free_first"
    changes = startup_environment({"revision": 1, "sha256": "x", "settings": saved}, {})
    assert changes["AR_HARNESS_BACKUP_ORDER"] == "free_first"
    assert "AR_HARNESS_BACKUP_ORDER" not in startup_environment(
        {"revision": 1, "sha256": "x", "settings": normalize_settings(defaults())}, {}), "as today unless chosen"
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "backup_order": "cli, cheapest"})


# Second review ------------------------------------------------------------------------------------------------------

def test_a_fixed_route_is_a_cli_login_only_when_its_provider_is_one(log):
    # B1: before, every remote route not named "endpoint:" was a CLI login, so a fixed route (model-route:worker,
    # model-route:reviewer) over a paid hosted model was taken by "No spending" as one.
    paid = {"route_ref": "model-route:worker", "provider_id": "deepseek", "privacy": "remote_allowed",
            "usage_policy": "metered"}
    unknown = {"route_ref": "model-route:reviewer", "provider_id": "deepseek", "privacy": "remote_allowed"}
    login = {"route_ref": "model-route:worker", "provider_id": CODEX, "model": None, "privacy": "remote_allowed"}
    assert [backup_order.group(row) for row in (paid, unknown, login)] == ["paid", "unlabelled", "cli"]
    spending = backup_order.parse("no_spending")
    assert backup_order.rank(spending, paid) is None and backup_order.rank(spending, unknown) is None
    # The wait is only for a CLI login's own route (its call waits on that route's line), never a fixed one.
    cooling.cool(CODEX, seconds=60)
    assert backup_order.wait_choice(backup_order.parse("strongest_first"), [login], usable=lambda row: True,
                                    for_what="chat") is None
    assert log.waits() == [("skipped", "no_login_held")]


def test_the_chat_waits_only_for_a_login_its_route_check_takes(tmp_path, log):
    # B2: before, the chat's wait checked held, tried and tools only; a login the route check refuses for this
    # chat (here its role) was waited for anyway.
    fabric = _host(tmp_path, [("model-route:cli/claude", "provider.claude", {"supported_roles": ["worker"]}),
                              ROUTES[1]])
    _choose("strongest_first")
    cooling.cool("provider.claude", seconds=120)
    assert _next(fabric) == "endpoint:paid"
    assert log.waits() == [("skipped", "none_fits_or_waited_already")]


@pytest.mark.parametrize("reason,waits", [("account", False), ("balance", False), ("not_available", False),
                                          ("repeated_failures", False), ("limit", True), ("rate_limited", True)])
def test_the_wait_is_only_for_a_rate_limit_or_a_used_allowance(tmp_path, log, reason, waits):
    # B3: before, any live mark was waited for (the route check calls every held reason "rate_limited").
    fabric = _host(tmp_path, [ROUTES[0], ROUTES[1]])
    _choose("strongest_first")
    if reason in ("rate_limited", "repeated_failures"):
        cooling.cool("provider.claude", seconds=120, reason=reason)
    else:
        cooling.mark_out("provider.claude", reset_at=time.time() + 120, reason=reason)
    assert _next(fabric) == ("model-route:cli/claude" if waits else "endpoint:paid")
    assert log.waits() == ([("started", None)] if waits else [("skipped", "not_a_rate_limit")])


def test_real_child_only_the_call_the_wait_is_for_waits(tmp_path, monkeypatch, log):
    # B4: before, every call on the login waited for the order's wait, whoever's call it was.
    from .test_model_call_watch import _cli_request
    executor, adapter, started = _codex_route(tmp_path, monkeypatch)
    cooling.cool(CODEX, seconds=60)
    _wait_for(CODEX, 60, 600)
    began = time.monotonic()
    for other in (("session-b", "step-1"), ("session-a", "step-2"), None):
        with backup_order.calling_for(other):
            assert executor.execute(_cli_request(stream=False), cancellation=Signal()).content == "done"
    with backup_order.calling_for(OWNER):  # No Stop signal: never waits (the line would send it at once anyway).
        assert executor.execute(_cli_request(stream=False)).content == "done"
    assert time.monotonic() - began < 60 and len(started.read_text(encoding="utf-8").split()) == 4, "sent at once"
    assert log.waits() == [("started", None)], "the wait itself is untouched"
    assert backup_order.waited([*OWNER, CODEX])  # Third round F2: once per login, whatever its model.


def test_one_start_and_one_end_row_per_wait_with_its_true_reason(log):
    # B6: before, a start was logged with the mark already gone, a wait whose login came back before its call got
    # no end row, and a call that came after the wait's end logged nothing.
    row = {"route_ref": "model-route:cli/codex", "provider_id": CODEX, "model": None, "privacy": "remote_allowed"}
    assert backup_order.begin(row, 30, 600, for_what="chat", owner=OWNER, once=list(OWNER)) is None
    assert log.waits() == [("skipped", "login_back")], "no mark: nothing to wait for, no start"
    cooling.cool(CODEX, seconds=60)
    assert backup_order.begin(row, 60, 600, for_what="chat", owner=("s", "two"), once=["s", "two"]) is not None
    cooling.clear(CODEX)  # The login came back before the call got to its line.
    with backup_order.calling_for(("s", "two")):
        assert backup_order.login_wait(CODEX) is None and backup_order.login_wait(CODEX) is None
    assert log.waits()[1:] == [("started", None), ("ended", "login_back")]
    cooling.cool(CODEX, seconds=60)
    cooling.note_wait(CODEX, None, time.time() - 1, owner=("s", "three"))  # Its time ran out before its call came.
    with backup_order.calling_for(("s", "three")):
        assert backup_order.login_wait(CODEX) is None and backup_order.login_wait(CODEX) is None
    assert log.waits()[3:] == [("ended", "wait_over")], "ended once; a later call neither waits nor logs again"
    cooling.clear(CODEX)
    cooling.cool(CODEX, seconds=60)
    backup_order.begin(row, 60, 600, for_what="chat", owner=("s", None), once=["s", "r1"])
    cooling.clear(CODEX)
    cooling.cool(CODEX, seconds=60)
    backup_order.begin(row, 60, 600, for_what="chat", owner=("s", None), once=["s", "r2"])
    assert log.waits()[4:] == [("started", None), ("ended", "replaced"), ("started", None)]


@pytest.mark.parametrize("error,reason", [
    (ModelRouteBusy("The lease is too short"), "lease_too_short"),
    (ModelExecutionCancelled(cancellation_reason="cancelled"), "stopped"),
    (ModelProviderError("provider_cancelled", "Gateway CLI routes are stopping"), "stopped"),
    (ModelProviderError("model_configuration_changed", "changed"), "failed:model_configuration_changed"),
    (OSError("boom"), "failed:OSError")])
def test_a_wait_that_ends_in_a_failed_call_says_why(error, reason):
    # B6: before, every busy route was "lease_too_short" and every other error "stopped".
    assert backup_order.ended_by(error) == reason


@pytest.mark.parametrize("value", [None, ["cli"], 7])
def test_a_backup_order_that_is_not_text_is_refused_cleanly(value):
    # B7: before, a null order passed parse() and then failed on .strip() with an AttributeError.
    from agent_rocko.harness_settings import defaults, normalize_settings
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "backup_order": value})


def test_the_chat_says_it_waits_and_until_when(tmp_path, log):
    # B8: before, the chat said "Using X" or "Carrying on with X" while it was in fact waiting for X.
    from agent_rocko import chat_model_backup
    fabric = _host(tmp_path, [ROUTES[0], ROUTES[1]])
    _choose("strongest_first")
    cooling.cool("provider.first", seconds=120)  # The agent's own route is held: a new message is steered.
    cooling.cool("provider.claude", seconds=120)
    events = []
    steered = fabric.chat_backups.steer(capsule(fabric), "chat-new", on_stream_event=events.append)
    assert steered.model_route_ref == "model-route:cli/claude"
    until = cooling.wait_limit("provider.claude")
    words = [event.activity["label"] for event in events]
    assert words == [f"grok-4.7 can't take calls right now. Waiting for model-route:cli/claude until "
                     f"{cooling.local_time(until)}, then using it for this message."]
    line = chat_model_backup.plain_line("grok-4.7", "claude", ModelProviderError("provider_rate_limited", "x"), until)
    assert line == f"grok-4.7 is rate limited. Waiting for claude until {cooling.local_time(until)}, then carrying on."
    assert chat_model_backup.using({"model": "m"}, "for this message.") == "Using m for this message."


def test_the_login_that_just_failed_is_waited_for_once_per_chat_turn(tmp_path, log):
    # N1: before, the failed login was skipped whole, so a rate limit due back in a minute sent the turn on to a
    # paid route. Now it is waited for once; refused again, the turn moves on down the order.
    fabric = _host(tmp_path, [ROUTES[0], ROUTES[1]])
    _choose("strongest_first")
    cooling.cool("provider.claude", seconds=60)

    def back_up(*turn):
        chosen = fabric.chat_backups.next_route(capsule(fabric), failed_ref="model-route:cli/claude",
                                                tried={"provider.claude"}, money=False, turn=turn)
        return chosen["route_ref"]
    assert back_up("r1") == "model-route:cli/claude"
    assert log.waits() == [("started", None)]
    cooling.clear("provider.claude")
    cooling.cool("provider.claude", seconds=60)  # Refused again: a new rate limit, with no wait kept on it.
    assert back_up("r2", "r1") == "endpoint:paid", "no second wait for that login in this turn"
    assert log.waits()[-1] == ("skipped", "none_fits_or_waited_already")
    assert back_up("r9") == "model-route:cli/claude", "another turn may wait for it"


def _held_login_scenario(tmp_path):
    """Recovery's host with a paid route and a CLI login's own route held for a rate limit due back in two minutes;
    the routes show the hold as the app's resolver does."""
    from .test_orchestration_workflow import _Adapter
    from .test_workflow_failure_recovery import _scenario
    scenario = _scenario(tmp_path, code="unsupported_tool_calls", persistent=True)
    adapters = {}
    for ref, provider, privacy in (("endpoint:paid", "resolved.paid-worker", "remote_allowed"),
                                   ("model-route:cli/held", "resolved.cli-worker", None)):
        adapter = _Adapter("worker", lambda document: json.dumps({"worker": document["assignment"]["workload_id"],
                                                                  "ok": True}))
        adapter.route = replace(adapter.route, provider_id=provider, model=ref.split(":")[-1],
                                privacy=privacy or adapter.route.privacy)
        adapter.native_tool_owner, adapter.context_tokens, adapter.host_only_exchange = False, 32768, True
        scenario.resolver.executors[ref] = adapters[ref] = adapter
    rows = scenario.resolver.configured_model_routes
    scenario.resolver.configured_model_routes = lambda: [
        {**row, "usage_policy": "metered"} if row["route_ref"] == "endpoint:paid" else row for row in rows()]
    plain = scenario.resolver.route_statuses
    scenario.resolver.route_statuses = lambda: cooling.overlay(plain(), scenario.resolver.configured_model_routes)
    cooling.cool("resolved.cli-worker", seconds=120)
    _choose("strongest_first")
    return scenario, adapters


def test_recovery_keeps_each_step_s_own_wait_choice(tmp_path, log):
    # B5: before, one wait choice was shared by every step in the pass, keyed by its route: a step whose planner
    # named a backup agent on the held login was moved onto it, to another agent, with no wait begun.
    from .test_orchestrator_fabric import _create_route_bound_capsule
    from .test_workflow_failure_recovery import _policy
    scenario, _ = _held_login_scenario(tmp_path)

    def failing(document):
        raise ModelProviderError("unsupported_tool_calls", "test failure")
    scenario.worker.reply = failing  # Both workers fail on their own route.
    _create_route_bound_capsule(scenario.fabric, capsule_id="held-agent", capsule_kind="worker",
                                model_route_ref="model-route:cli/held")
    scenario.create(failure_recovery=_policy(retry_once=False, privacy="remote_allowed",
                                             fallback_capsules={"wb": ["held-agent"]}))
    result = scenario.run()
    decisions = {row["workload_id"]: row for row in result["rounds"][1]["recovery"]["decisions"]}
    assert set(decisions) == {"wa", "wb"}
    assert all(row["to_capsule_id"] == row["from_capsule_id"] for row in decisions.values()), decisions
    assert sorted(row["to_route_ref"] for row in decisions.values()) == ["endpoint:paid", "model-route:cli/held"]
    assert [kind for kind, _ in log.waits()].count("started") == 1


def test_recovery_waits_once_for_the_login_that_just_failed(tmp_path, log):
    # N1, and T1 as far as the workflow host goes: the step's own CLI login refuses with a rate limit due back in a
    # minute and nothing before the wait entry can take the work, so recovery keeps the step on that login once (a
    # retry) and its call waits there. Refused again, the step moves on down the order with no second wait.
    # Before, the failed login was skipped whole and the step went straight to the paid route. The CLI login's
    # stand-in runs on this machine, as the host admits only such work; it is still that login's own route.
    from .test_orchestrator_fabric import _create_route_bound_capsule
    from .test_workflow_failure_recovery import _policy
    scenario, adapters = _held_login_scenario(tmp_path)
    cooling.clear("resolved.cli-worker")

    def refused(document):
        cooling.cool("resolved.cli-worker", seconds=60)  # The login's rate limit, due back in a minute.
        raise ModelProviderError("provider_rate_limited", "test rate limit")
    adapters["model-route:cli/held"].reply = refused
    _create_route_bound_capsule(scenario.fabric, capsule_id="cli-agent", capsule_kind="worker",
                                model_route_ref="model-route:cli/held")
    next(spec for spec in scenario.workloads if spec["workload_id"] == "wa")["capsule_id"] = "cli-agent"
    scenario.create(failure_recovery=_policy(retry_once=False, privacy="remote_allowed"))
    result = scenario.run()
    first = next(row for row in result["rounds"][1]["recovery"]["decisions"] if row["workload_id"] == "wa")
    assert (first["action"], first["to_capsule_id"]) == ("retry", "cli-agent") and "to_route_ref" not in first
    assert log.waits()[0] == ("started", None)
    assert len(adapters["model-route:cli/held"].requests) == 2, "the retried call went to the login once more"
    second = next(row for row in result["rounds"][2]["recovery"]["decisions"] if row["workload_id"] == "wa")
    assert (second["action"], second["to_route_ref"]) == ("fallback", "endpoint:paid")
    assert ("started", None) not in log.waits()[1:], "no second wait for that login in this step"


class _ThroughTheLine:
    """The chat test host admits only its own executor shape (no CLI provider slot in its broker), so this one has
    that shape and sends its call to the CLI login's real route: its line, its wait and its real child."""

    def __init__(self, route):
        self.inner = answering(CODEX, "codex-model")
        self.route, self.requests, self.real = self.inner.route, [], route

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        return self.real.execute(request, cancellation=cancellation)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def test_real_child_a_chat_wait_that_runs_out_moves_to_the_next_backup(tmp_path, monkeypatch, log):
    # T1: the chat backs up onto a CLI login due back (the order's wait). The login is refused again meanwhile, so
    # its mark outlasts the wait: the wait runs out on the route's own line with nothing sent to the real child, and
    # the next entry in the order answers the turn.
    from .test_chat_model_backup import failed_chat, finish, notices, saved
    executor, adapter, started = _codex_route(tmp_path, monkeypatch)
    paid = answering("provider.paid", "deepseek-chat")
    fabric = host(tmp_path, [("endpoint:first", Failing("provider.first", "grok-4.7"), {}),
                             ("model-route:cli/codex", _ThroughTheLine(executor), {}),
                             ("endpoint:paid", paid, {"usage_policy": "metered"})])
    resolver = fabric.model_route_execution_resolver
    plain = resolver.route_statuses
    resolver.route_statuses = lambda: cooling.overlay(plain(), resolver.configured_model_routes)
    _choose("cli, wait_cli:1, paid")
    cooling.cool(CODEX, seconds=10)  # Source334a: 2 s ran out under load before the chat reached the wait.
    real = backup_order.begin

    def begin(*args, **kwargs):
        until = real(*args, **kwargs)
        cooling.cool(CODEX, seconds=120)  # Refused again meanwhile; the renewed mark keeps the wait's end.
        return until
    monkeypatch.setattr(backup_order, "begin", begin)
    began = time.monotonic()
    failed_chat(fabric)
    while any(thread.is_alive() for thread in fabric.chat_backups.threads()):  # The next backup's own thread too.
        finish(fabric)
    assert [item.as_dict()["backup"]["next_route_ref"] for item in notices(fabric)] == [
        "model-route:cli/codex", "endpoint:paid"]
    assert "Waiting for codex-model until" in notices(fabric)[0].as_dict()["backup"]["line"]
    assert not started.exists(), "nothing was sent to the CLI login"
    assert len(paid.requests) == 1 and saved(fabric, "chat.assistant.message")[-1].payload["content"].startswith(
        "Carried on.")
    # The next backup does not wait again: the login's renewed mark is now back after the wait's minutes.
    assert log.waits() == [("started", None), ("ended", "wait_over"), ("skipped", "back_after_the_wait")]
    assert time.monotonic() - began < 60


def test_a_step_s_call_and_a_chat_s_call_are_named_for_their_wait(tmp_path):
    # B4: the runtime names the call it runs (its agent's session, and its step, or None for a chat), so only the
    # call a wait was chosen for waits; the name holds for that call only.
    from .test_model_harness_runtime import _session
    from .test_recursive_operation_request_identity import _arguments, _governed_runtime, _request
    runtime, broker = _governed_runtime(tmp_path)
    receipt = broker.admit(_request(runtime, "named"), now_ns=1001).receipt
    seen = []

    def execution(_request, _binding, **_kwargs):
        seen.append(backup_order._CALLER.get())
        raise ModelProviderError("provider_server_error", "stopped here")
    arguments = {**_arguments("named"), "receipt": receipt, "model_execution": execution}
    with pytest.raises(ModelProviderError):
        runtime.execute_borrowed_role(_session(), **arguments)
    assert seen == [[_session().session_id, arguments["workload_id"]]]
    assert backup_order._CALLER.get() is None
    chat = []
    runtime._run_chat_turn_body = lambda session, **options: chat.append(backup_order._CALLER.get())
    runtime._run_chat_turn(_session(), request_id="r1")
    assert chat == [[_session().session_id, None]] and backup_order._CALLER.get() is None



# Third round (F1-F4) ----------------------------------------------------------------------------------------------

def test_real_child_a_wait_replaced_while_its_call_is_on_the_line_sends_nothing(tmp_path, monkeypatch, log):
    # F1: before, ready() let the call go once its wait had ended in any way, so a wait a newer one replaced sent
    # its call to the held login.
    from .test_model_call_watch import _cli_request
    executor, adapter, started = _codex_route(tmp_path, monkeypatch)
    cooling.cool(CODEX, seconds=60)
    _wait_for(CODEX, 60, 600)
    newer = threading.Timer(0.5, _wait_for, (CODEX, 60, 600))  # A newer wait for the same call, on the line.
    newer.start()
    began = time.monotonic()
    with backup_order.calling_for(OWNER), pytest.raises(ModelRouteBusy, match="replaced"):
        executor.execute(_cli_request(stream=False), cancellation=Signal())
    assert not started.exists(), "nothing was sent to the held login"
    assert time.monotonic() - began < 30
    newer.join(10)  # Source334a: the newer wait logs its start after it ends the old one; under load, after the call.
    assert log.waits() == [("started", None), ("ended", "replaced"), ("started", None)]


@pytest.mark.parametrize("reason", ["replaced", "never_called", "wait_over", "stopped"])
def test_a_wait_lets_its_call_go_only_when_its_login_is_back(log, reason):
    # F1: a wait that ended any way but its login being back leaves as a busy route, with nothing sent.
    cooling.cool(CODEX, seconds=60)
    wait = backup_order.LoginWait(CODEX, None, time.time() + 600, OWNER)
    assert wait.ready() is False, "still waiting"
    wait.end(reason)
    cooling.clear(CODEX)  # The login is back after the wait ended: still nothing is sent for it.
    with pytest.raises(ModelRouteBusy):
        wait.ready()
    back = backup_order.LoginWait(CODEX, None, time.time() + 600, OWNER)
    assert back.ready() is True and back.reason == "login_back"


def test_the_once_rule_is_per_login_whatever_its_model(log):
    # F2a: before, the once key held the model, so another model or route of the same login could be waited for
    # again in the same step or chat message.
    cooling.cool(CODEX, seconds=60)
    row = {"route_ref": "model-route:cli/codex", "provider_id": CODEX, "model": "gpt-a", "privacy": "remote_allowed"}
    assert backup_order.begin(row, 60, 600, for_what="chat", owner=OWNER, once=list(OWNER)) is not None
    cooling.clear(CODEX)
    cooling.cool(CODEX, seconds=60)  # Refused again: a new rate limit, with no wait kept on it.
    other = dict(row, route_ref="model-route:cli/codex-other", model="gpt-b")
    entries = backup_order.parse("strongest_first")
    assert backup_order.wait_choice(entries, [other], usable=lambda row: True, for_what="chat",
                                    once=[list(OWNER)]) is None
    assert log.waits()[-1] == ("skipped", "none_fits_or_waited_already")
    assert backup_order.wait_choice(entries, [other], usable=lambda row: True, for_what="chat",
                                    once=[["session-a", "step-2"]]) is not None, "another step may wait for it"


def _refused_once_scenario(tmp_path):
    """N1's host: the step wa runs on a CLI login's own route, which refuses with a rate limit due back in a
    minute; nothing before the wait entry can take the work. Each refusal is a new mark with no wait kept on it,
    so only the once rule stops a second wait."""
    from .test_orchestrator_fabric import _create_route_bound_capsule
    scenario, adapters = _held_login_scenario(tmp_path)
    cooling.clear("resolved.cli-worker")

    def refused(document):
        cooling.clear("resolved.cli-worker")
        cooling.cool("resolved.cli-worker", seconds=60)
        raise ModelProviderError("provider_rate_limited", "test rate limit")
    adapters["model-route:cli/held"].reply = refused
    _create_route_bound_capsule(scenario.fabric, capsule_id="cli-agent", capsule_kind="worker",
                                model_route_ref="model-route:cli/held")
    next(spec for spec in scenario.workloads if spec["workload_id"] == "wa")["capsule_id"] = "cli-agent"
    return scenario, adapters


def test_a_later_workflow_s_step_of_the_same_name_may_wait_again(tmp_path, log):
    # F2b: before, recovery's once key was (agent session, step name), so the same step name in a later workflow on
    # the same agent was denied its wait. The workflow's own id is in the key now.
    from .test_workflow_failure_recovery import _policy
    scenario, adapters = _refused_once_scenario(tmp_path)
    scenario.create(failure_recovery=_policy(retry_once=False, privacy="remote_allowed"))
    scenario.run()
    assert [kind for kind, _ in log.waits()].count("started") == 1, "one wait per login in this workflow's step"
    cooling.clear("resolved.cli-worker")  # The login came back; then the later workflow's step is refused again.
    scenario.workflow_id = "workflow-later"
    scenario.create(failure_recovery=_policy(retry_once=False, privacy="remote_allowed"))
    result = scenario.run()
    first = next(row for row in result["rounds"][1]["recovery"]["decisions"] if row["workload_id"] == "wa")
    assert (first["action"], first["to_capsule_id"]) == ("retry", "cli-agent")
    assert [kind for kind, _ in log.waits()].count("started") == 2, "the later workflow's step waited too"


def test_a_recovery_refused_at_its_last_check_starts_no_wait(tmp_path, monkeypatch, log):
    # F3: before, the wait began inside the loop, before the independent-review, receipt and budget checks; a
    # recovery refused there left a started row and a wait kept on the login's mark with no call to come.
    from agent_rocko import workflow_failure_recovery
    from .test_workflow_failure_recovery import _policy
    scenario, adapters = _refused_once_scenario(tmp_path)

    def refuse(effective, identity_of):
        raise ValueError("recovery_reviews_not_independent")
    monkeypatch.setattr(workflow_failure_recovery, "require_independent_reviews", refuse)
    scenario.create(failure_recovery=_policy(retry_once=False, privacy="remote_allowed"))
    scenario.run()
    assert len(adapters["model-route:cli/held"].requests) == 1, "recovery was refused: no second call"
    assert ("started", None) not in log.waits()
    assert cooling.wait_limit("resolved.cli-worker") is None and backup_order._open == {}


def test_a_wait_whose_call_never_comes_ends_at_the_next_backup_decision(log):
    # F4: before, such a wait got its end row only when a new wait started.
    cooling.cool(CODEX, seconds=600)
    _wait_for(CODEX, 600, 600)
    backup_order._open[json.dumps(list(OWNER))].until = time.time() - 61  # Its end passed a minute ago.
    entries = backup_order.parse("strongest_first")
    assert backup_order.wait_choice(entries, [], usable=lambda row: True, for_what="chat") is None
    assert log.waits()[:2] == [("started", None), ("ended", "never_called")]
    assert backup_order._open == {}
