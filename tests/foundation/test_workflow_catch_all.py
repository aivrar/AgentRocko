"""Source307b part 1 (item 5 catch-all): a workflow whose limit wasn't set runs on a catch-all that grows by what each
round freezes when prepared (3 x its steps' allowances; the 1800 s start value is a floor, B1). A set limit is a
ceiling and never grows. Paused time spends neither. The run re-reads its deadline when the cached one is reached.
Each round's steps get a lease of the time left plus a minute (A1), and every step releases it however it
ends. From discovery 114 a fresh lead no longer reads a 1800 s default in create_workflow."""
from __future__ import annotations

import dataclasses
import threading
import time

import pytest

from agent_rocko import model_call_record as record
from agent_rocko.model_call_record import CallRecord
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.orchestration_workflow import (
    LEASE_CLOSE_SECONDS, OrchestrationWorkflowController, _Cancellation, catch_all_of)
from agent_rocko.orchestrator_fabric import STEP_START_SECONDS, step_task_budget
from agent_rocko.resource_governed_execution import HarnessResourceGovernor
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import OWNERSHIP_KEYS, _clear, _until

S = 1_000_000_000


@pytest.fixture
def kept(tmp_path, monkeypatch):
    """An empty call record, so every step gets its start value."""
    value = CallRecord(tmp_path / "model-call-record.sqlite3")
    monkeypatch.setattr(record, "_record", value)
    return value


def _round(created, extension):
    return {"created_at_ns": created, "catch_all": {"version": 1, "allowances": {}, "extension_s": extension,
                                                    "lease_s": 1}}


def test_the_catch_all_grows_above_its_floor_a_set_limit_never_grows_and_paused_time_spends_neither():
    start = {"config": {"policy": {"deadline_seconds": 1800}, "deadline_set": False}, "rounds": []}
    rounds = [_round(100 * S, 600), _round(200 * S, 900)]
    assert catch_all_of({**start, "rounds": rounds})["seconds"] == 1800  # 1500 s of growth stays under the floor
    rounds.append(_round(300 * S, 600))
    assert catch_all_of({**start, "rounds": rounds}) == {"ends_at_ns": 100 * S + 2100 * S, "seconds": 2100,
                                                       "basis": "start"}
    ceiling = {"config": {"policy": {"deadline_seconds": 1800}, "deadline_set": True}, "rounds": rounds}
    assert catch_all_of(ceiling) == {"ends_at_ns": 100 * S + 1800 * S, "seconds": 1800, "basis": "set"}
    # Paused time moves the end of both; an ongoing pause counts up to now.
    assert catch_all_of({**ceiling, "paused_ns": 7 * S})["ends_at_ns"] == 1907 * S
    assert catch_all_of({**start, "rounds": rounds, "paused_ns": 7 * S, "paused_since_ns": 50 * S},
                        now_ns=53 * S)["ends_at_ns"] == 2210 * S
    # Never after the campaign's end.
    campaign = {"root": {"deadline_unix_ns": 1000 * S}}
    assert catch_all_of({"config": {**start["config"], "campaign": campaign}, "rounds": rounds})["ends_at_ns"] == 1000 * S
    # A repeat series parent has no rounds: it counts from its start, plus its pause. Any other has no end yet.
    series = {"config": {**ceiling["config"], "repeat": {}}, "rounds": [], "created_at_ns": 40 * S, "paused_ns": 3 * S}
    assert catch_all_of(series)["ends_at_ns"] == 1843 * S
    assert catch_all_of({**start, "created_at_ns": 40 * S})["ends_at_ns"] is None


def test_a_series_parent_s_pause_moves_its_children_s_deadline(tmp_path, monkeypatch):
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_workflow_repetitions import create
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller)
    create(scenario, runtime)
    journal = scenario.controller._journal(scenario.workflow_id)
    journal.control("pause", command_id="pause-series")
    state = journal.snapshot()
    monkeypatch.setattr(runtime.nested, "clock", lambda: state["paused_since_ns"] + 100 * S)
    assert runtime.nested.deadline(state["config"]) == (
        state["created_at_ns"] + state["config"]["policy"]["deadline_seconds"] * S + 100 * S)


def test_a_pause_is_counted_from_the_journal_and_an_old_journal_replays(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    scenario.control("pause")
    paused = scenario.controller._journal(scenario.workflow_id).snapshot()
    assert paused["paused_ns"] == 0 and paused["paused_since_ns"] is not None
    time.sleep(0.05)
    scenario.control("resume")
    resumed = scenario.controller._journal(scenario.workflow_id).snapshot()
    assert resumed["paused_since_ns"] is None and resumed["paused_ns"] >= 50_000_000
    # A finish while paused closes the pause: a finished workflow's end stops moving.
    journal = scenario.controller._journal(scenario.workflow_id)
    journal.control("pause", command_id="pause-again")
    assert journal.snapshot()["paused_since_ns"] is not None
    time.sleep(0.05)
    journal.finish("blocked", "stopped while paused", command_id="finish-paused")
    finished = journal.snapshot()
    assert finished["paused_since_ns"] is None and finished["paused_ns"] >= resumed["paused_ns"] + 50_000_000
    # The frozen catch-all's version is the int 1.
    from agent_rocko.orchestration_workflow_journal import validate_catch_all
    good = {"version": 1, "allowances": {}, "extension_s": 0, "lease_s": 1}
    assert validate_catch_all(good) == good
    for version in (True, 1.0):
        with pytest.raises(ValueError):
            validate_catch_all({**good, "version": version})

    # A round prepared by older code has no catch_all: it replays, adds nothing, and its steps get the configured lease.
    old = _Scenario(tmp_path / "old", mode="approved")
    monkeypatch.setattr(OrchestrationWorkflowController, "_round_catch_all", lambda self, snapshot, workloads: None)
    old.create()
    assert old.run()["status"] == "accepted"
    again = OrchestrationWorkflowController(old.fabric)._journal(old.workflow_id).snapshot()
    assert "catch_all" not in again["rounds"][0]
    assert catch_all_of(again)["ends_at_ns"] == again["rounds"][0]["created_at_ns"] + 1800 * S
    _clear(old.broker)


def test_the_run_rereads_its_deadline_only_when_reached(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    journal = scenario.controller._journal(scenario.workflow_id)
    now = time.time_ns()
    reads = []

    def later(value):
        def refresh():
            reads.append(value)
            if isinstance(value, Exception):
                raise value
            return value
        return refresh

    waiting = _Cancellation(journal, None, now + 60 * S, refresh=later(now + 120 * S))
    assert not waiting.is_set() and reads == []  # not reached: no journal read
    grown = _Cancellation(journal, None, now - S, refresh=later(now + 60 * S))
    assert not grown.is_set() and grown.deadline_ns == now + 60 * S and grown.deadline_unix_ns == now + 60 * S
    same = _Cancellation(journal, None, now - S, refresh=later(now - S))
    assert same.is_set() and same.reason == "workflow_deadline"
    broken = _Cancellation(journal, None, now - S, refresh=later(RuntimeError("journal unreadable")))
    assert broken.is_set() and broken.reason == "workflow_deadline"  # fails closed
    early = _Cancellation(journal, None, now + 60 * S, refresh=later(now + 90 * S))
    early.refresh_now()  # after a round is prepared: the shares see the growth before the deadline
    assert early.deadline_unix_ns == now + 90 * S


def test_a_nested_child_rereads_its_ancestry_deadline_when_reached():
    from agent_rocko.nested_workflow import NestedWorkflows

    nested = object.__new__(NestedWorkflows)
    now = time.time_ns()
    nested.clock = lambda: now
    deadlines = [now - S, now + 60 * S]
    nested.deadline = lambda config, for_delivery=False: deadlines.pop(0) if len(deadlines) > 1 else deadlines[0]
    child = nested.cancellation({"workflow_id": "child"}, None)
    assert not child.is_set() and child.deadline_unix_ns == now + 60 * S
    stuck = [now - S]
    nested.deadline = lambda config, for_delivery=False: stuck[0]
    assert nested.cancellation({"workflow_id": "child"}, None).is_set()
    # refresh_now re-reads before the deadline is reached (a step at its own deadline asks).
    moving = [now + 60 * S]
    nested.deadline = lambda config, for_delivery=False: moving[0]
    early = nested.cancellation({"workflow_id": "child"}, None)
    moving[0] = now + 90 * S
    early.refresh_now()
    assert early.deadline_unix_ns == now + 90 * S


class _Outer:
    """An enclosing (nested) deadline; a pause adds `gain` to it, seen when it is refreshed."""

    def __init__(self, at):
        self.base, self.gain, self.reason = at, 0, None
        self.deadline_unix_ns = at

    def is_set(self):
        return False

    def refresh_now(self):
        self.deadline_unix_ns = self.base + self.gain


class _Lease:
    """A step lease that reaches `reach` however far it is asked to grow."""

    def __init__(self, reach):
        self.reach, self.asked = reach, []

    def cover(self, end_ns):
        self.asked.append(end_ns)
        return min(end_ns, self.reach)


def test_a_step_s_budget_follows_what_its_workflow_gains_while_it_runs(tmp_path):
    """A pause moves the workflow's end; a running step's own deadline moves by the same amount when it is reached,
    read through every signal between them, once its lease covers it. Without growth, or without a workflow, it ends
    as before; growth from before the step started isn't credited to it."""
    from agent_rocko.mediated_model_tools import _TaskBudget
    from agent_rocko.model_cancellation import CombinedCancellationSignal
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    journal = scenario.controller._journal(scenario.workflow_id)
    now = time.time_ns()
    wall = [now]

    def budget(parent, seconds, lease=None):
        made = _TaskBudget(parent, lambda: wall[0], deadline_ns=now + seconds * S, observed_wall_ns=now,
                           attached_wall_ns=now, attached_monotonic_ns=time.monotonic_ns())
        made.lease = _Lease(now + 10_000 * S) if lease is None else lease
        return made
    outer = _Outer(now + 100 * S)
    workflow = _Cancellation(journal, outer, now + 1000 * S, refresh=lambda: now + 1000 * S)
    step = budget(CombinedCancellationSignal(CombinedCancellationSignal(workflow)), 50)
    outer.gain = 60 * S  # paused for a minute while the step runs
    wall[0] = now + 50 * S
    assert not step.is_set() and step.deadline_ns == now + 110 * S  # the 60 s the workflow gained
    assert step.lease.asked == [now + 110 * S]  # its lease was asked to cover that first
    wall[0] = now + 110 * S
    assert step.is_set() and step.reason == "deadline_exhausted"  # no further growth: it ends
    wall[0] = now
    alone = budget(None, 50)  # not a workflow step
    wall[0] = now + 50 * S
    assert alone.is_set() and alone.reason == "deadline_exhausted"
    # A pause before the step started is in its share already: not credited again.
    wall[0] = now
    earlier = _Outer(now + 100 * S)
    earlier.gain = 60 * S
    late = budget(CombinedCancellationSignal(_Cancellation(journal, earlier, now + 1000 * S)), 50)
    wall[0] = now + 50 * S
    assert late.is_set() and late.deadline_ns == now + 50 * S
    # A refused renewal: only as far as the lease already reaches. No lease: no following.
    for lease, deadline, ended in ((_Lease(now + 80 * S), now + 80 * S, False), (False, now + 50 * S, True)):
        wall[0] = now
        moved = _Outer(now + 100 * S)
        capped = budget(CombinedCancellationSignal(_Cancellation(journal, moved, now + 1000 * S)), 50, lease)
        if lease is False:
            capped.lease = None
        moved.gain = 60 * S
        wall[0] = now + 50 * S
        assert capped.is_set() is ended and capped.deadline_ns == deadline


def test_a_pause_longer_than_the_slack_renews_the_step_s_lease(tmp_path):
    from agent_rocko.mediated_model_tools import _TaskBudget
    from agent_rocko.model_cancellation import CombinedCancellationSignal
    from agent_rocko.step_lease import StepLease
    from .test_mediated_task_budget import _environment
    env = _environment(tmp_path, lease_seconds=120)
    receipt = env.broker.lease_view(env.lease_id).receipt
    now = time.time_ns()
    wall = [now]
    outer = _Outer(receipt.expires_at_ns - 60 * S)  # the step's share is the whole time its lease allows
    step = _TaskBudget(CombinedCancellationSignal(outer), lambda: wall[0], deadline_ns=outer.base,
                       observed_wall_ns=now, attached_wall_ns=now, attached_monotonic_ns=time.monotonic_ns())
    step.lease = StepLease.of(env.broker, receipt)
    outer.gain = 600 * S  # a ten-minute pause, far longer than the lease's slack
    wall[0] = outer.base
    assert not step.is_set() and step.deadline_ns == outer.base + 600 * S
    assert env.broker.lease_view(env.lease_id).receipt.expires_at_ns == outer.base + 660 * S  # renewed first
    assert step.lease.renewals == 1
    # The broker refuses a renewal it can't make (here a stale fencing token): the step goes no further.
    stale = StepLease(env.broker, lease_id=env.lease_id, fencing_token=receipt.fencing_token + 1,
                      owner_instance_id=receipt.request.owner_instance_id, expires_at_ns=receipt.expires_at_ns)
    assert stale.cover(receipt.expires_at_ns + 3600 * S) == receipt.expires_at_ns - 60 * S
    assert stale.renewals == 0 and env.broker.lease_view(env.lease_id).receipt.expires_at_ns == outer.base + 660 * S


def test_the_runner_gives_a_step_s_budget_its_lease(tmp_path):
    from .test_mediated_task_budget import _ScriptedProvider, _compose, _environment
    from .test_mediated_task_budget import _request
    env = _environment(tmp_path, lease_seconds=3600)
    seen = []

    class Provider(_ScriptedProvider):
        def execute(self, request, *, cancellation=None, on_stream_event=None):
            lease = getattr(cancellation, "lease", None)
            seen.append(None if lease is None else (lease.lease_id, lease.fencing_token, lease.expires_at_ns))
            return super().execute(request, cancellation=cancellation, on_stream_event=on_stream_event)
    assert _compose(env, Provider(env.binding.route, [("Done.", ())])).runner.run(_request()).final_result
    receipt = env.broker.lease_view(env.lease_id).receipt
    assert seen == [(env.lease_id, env.fencing_token, receipt.expires_at_ns)]


def test_a_step_gets_three_times_its_allowance_within_what_is_left_and_its_lease():
    class Deadline:
        def __init__(self, at):
            self.deadline_unix_ns = at

        def is_set(self):
            return False

    work = [{"workload_id": "w", "depends_on": []}, {"workload_id": "r", "depends_on": ["w"]}]
    context = {"original_workloads": work}
    spec = {"workload_id": "w"}
    budget = lambda left, lease, **kw: step_task_budget(spec, context, Deadline(left * S), lease * S, now_ns=0, **kw)
    assert budget(1800, 3600, allowance=600) == 1800  # 3 x 600 beats the 900 s share, within what is left
    assert budget(7200, 7260, allowance=600) == 3600  # the share of a grown catch-all beats 3 x 600
    assert budget(7200, 2000, allowance=600) == 1940  # within its own lease less a minute to close
    assert budget(100_000, 7 * 86400, allowance=50_000) == 86400  # never more than a day
    assert step_task_budget({**spec, "task_budget_seconds": 5000}, context, Deadline(1800 * S), 3600 * S,
                            now_ns=0) == 1800  # a lead-set budget is capped by what is left
    assert step_task_budget(spec, None, Deadline(1800 * S), 3600 * S, now_ns=0) is None  # outside a workflow


class _Leases:
    """Watches execute_borrowed: the lease each step's receipt carries, and that the exact check accepts it."""

    def __init__(self, monkeypatch):
        self.seen, self.receipts = [], []
        real = HarnessResourceGovernor.execute_borrowed
        self.real = real
        leases = self

        def watched(self, executor, request, *, phase, receipt, **kwargs):
            leases.seen.append(receipt.request.lease_duration_ns)
            leases.receipts.append((self, executor, request, phase, receipt))
            return real(self, executor, request, phase=phase, receipt=receipt, **kwargs)
        monkeypatch.setattr(HarnessResourceGovernor, "execute_borrowed", watched)


def test_each_round_freezes_its_growth_and_its_steps_hold_that_lease(kept, tmp_path, monkeypatch):
    leases = _Leases(monkeypatch)
    scenario = _Scenario(tmp_path, mode="approved")
    configured = scenario.fabric.harness.runtime.resource_governor.lease_duration_ns // S
    created = scenario.create()
    assert created["catch_all"]["basis"] == "start"
    assert scenario.run()["status"] == "accepted"
    snapshot = scenario.controller._journal(scenario.workflow_id).snapshot()
    frozen = snapshot["rounds"][0]["catch_all"]
    # Four steps at their start value: the catch-all grows to 3 x 2400 s, past its 1800 s floor.
    assert frozen["allowances"] == {name: STEP_START_SECONDS for name in ("ra", "rb", "wa", "wb")}
    assert frozen["extension_s"] == 3 * 4 * STEP_START_SECONDS
    assert frozen["lease_s"] == max(configured, 7200 + LEASE_CLOSE_SECONDS)
    assert catch_all_of(snapshot)["ends_at_ns"] == snapshot["rounds"][0]["created_at_ns"] + 7200 * S
    assert leases.seen and set(leases.seen) == {frozen["lease_s"] * S}  # the request carried it; the check accepted it
    _clear(scenario.broker)

    # A receipt can't carry more than the broker's maximum, and the exact check refuses one under the configured lease.
    governor, executor, request, phase, receipt = leases.receipts[0]
    from agent_rocko.global_resource_contracts import MAX_RESOURCE_LEASE_DURATION_NS
    with pytest.raises(ValueError, match="lease_duration_ns exceeds"):
        dataclasses.replace(receipt.request, lease_duration_ns=MAX_RESOURCE_LEASE_DURATION_NS + 1)
    shorter = dataclasses.replace(receipt.request, lease_duration_ns=configured * S - 1)
    short = dataclasses.replace(receipt, request=shorter, request_sha256=shorter.sha256())
    with pytest.raises(ModelProviderError, match="exactly authorize"):
        leases.real(governor, executor, request, phase=phase, receipt=short)

    # A set limit freezes no growth (its steps' allowances still), and its steps' lease covers that limit.
    given = _Scenario(tmp_path / "given", mode="approved")
    given.create(deadline_seconds=900)
    assert given.run()["status"] == "accepted"
    frozen = given.controller._journal(given.workflow_id).snapshot()["rounds"][0]["catch_all"]
    assert frozen == {"version": 1, "allowances": {name: STEP_START_SECONDS for name in ("ra", "rb", "wa", "wb")},
                      "extension_s": 0, "lease_s": max(configured, 900 + LEASE_CLOSE_SECONDS)}
    _clear(given.broker)


def test_a_later_round_s_lease_is_the_time_left_plus_a_minute(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode="approved")
    configured = scenario.fabric.harness.runtime.resource_governor.lease_duration_ns // S
    monkeypatch.setattr(scenario.fabric, "step_allowances", lambda owner, workloads, **_: {"w": 600})
    hour_ago = time.time_ns() - 3600 * S

    def frozen(limit_set, seconds):
        return scenario.controller._round_catch_all({"config": {
            "workflow_id": scenario.workflow_id, "owner_capsule_id": "rocko", "policy": {"deadline_seconds": seconds},
            "deadline_set": limit_set},
            "rounds": [_round(hour_ago, 9000)]}, [])
    # The catch-all after this round: max(1800, 9000 + 1800) s from an hour ago, so 7200 s are left.
    assert frozen(False, 1800) == {"version": 1, "allowances": {"w": 600}, "extension_s": 1800,
                                   "lease_s": max(configured, 7200 + LEASE_CLOSE_SECONDS)}
    # A set 20000 s limit started an hour ago leaves 16400 s.
    assert frozen(True, 20000) == {"version": 1, "allowances": {"w": 600}, "extension_s": 0,
                                   "lease_s": max(configured, 16400 + LEASE_CLOSE_SECONDS)}
    assert configured < 7200


def test_after_a_crash_a_long_step_lease_is_recovered_and_its_capacity_freed(kept, tmp_path, monkeypatch):
    """The restart paths (the supervisor's pass over interrupted workloads, a blocked workflow's resource recovery)
    call recover_stopped_local_requests. A step's long lease carries the provider_request binding its dispatch makes
    (local owner: the process). Once that process is gone the lease is released at once, not at its expiry. A lease
    with no binding yet (a crash between admission and the dispatch binding) is held until it expires."""
    import agent_rocko.global_resource_broker as broker_module
    from types import SimpleNamespace
    leases = _Leases(monkeypatch)
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    assert scenario.run()["status"] == "accepted"
    lease_s = scenario.controller._journal(scenario.workflow_id).snapshot()["rounds"][0]["catch_all"]["lease_s"]
    step = leases.receipts[0][4].request
    assert step.lease_duration_ns == lease_s * S > 3600 * S
    broker = scenario.broker
    _clear(broker)

    def admitted(suffix):
        request = dataclasses.replace(step, request_id=step.request_id + suffix, submitted_at_ns=time.time_ns())
        return broker.admit(request, now_ns=time.time_ns()).receipt
    bound, unbound = admitted("-crashed"), admitted("-unbound")
    broker.bind_activity(bound, activity_kind="provider_request", activity_id="dispatch-crashed",
                         now_ns=time.time_ns(), local_owner=True)
    assert broker.snapshot()["active_count"] == 2
    # The process that owned both is gone (a crash); this process is the restarted one.
    monkeypatch.setattr(broker_module, "observe_process_identity",
                        lambda pid, observed_at_ns: SimpleNamespace(state="absent", process_start_token=None))
    assert broker.recover_stopped_local_requests(bound, now_ns=time.time_ns())
    assert broker.lease_view(bound.lease_id).status == "released"
    assert not broker.recover_stopped_local_requests(unbound, now_ns=time.time_ns())  # no owner evidence
    assert broker.snapshot()["active_count"] == 1 and broker.lease_view(unbound.lease_id).status == "active"
    # It counts until its expiry; the startup reconcile's recover_expired frees it then.
    assert not broker.recover_expired(now_ns=unbound.expires_at_ns - 1)
    assert broker.recover_expired(now_ns=unbound.expires_at_ns)
    _clear(broker)


def test_a_repair_round_s_growth_reaches_its_steps_at_once(kept, tmp_path):
    from agent_rocko.model_cancellation import cancellation_deadline_unix_ns
    scenario = _Scenario(tmp_path, mode="repair")
    seen, execute = [], scenario.worker.execute

    def watched(request, *, cancellation=None, on_stream_event=None):
        seen.append(cancellation_deadline_unix_ns(cancellation))
        return execute(request, cancellation=cancellation, on_stream_event=on_stream_event)
    scenario.worker.execute = watched
    scenario.create()
    assert scenario.run()["status"] == "accepted"
    snapshot = scenario.controller._journal(scenario.workflow_id).snapshot()
    assert len(snapshot["rounds"]) == 2
    first = snapshot["rounds"][0]["created_at_ns"] + snapshot["rounds"][0]["catch_all"]["extension_s"] * S
    # The repair round's worker already sees both rounds' growth, before the first round's end was reached.
    assert seen[0] == first and seen[-1] == catch_all_of(snapshot)["ends_at_ns"] > first


@pytest.mark.parametrize("ending", ["success", "failure", "cancel", "exception"])
def test_a_step_releases_its_longer_lease_however_it_ends(kept, tmp_path, monkeypatch, ending):
    leases = _Leases(monkeypatch)
    scenario = _Scenario(tmp_path, mode="provider_failure" if ending == "failure" else "approved")
    cancellation = None
    if ending == "cancel":
        started = threading.Event()
        reply = scenario.worker.reply

        def first(document):
            started.set()
            return reply(document)
        scenario.worker.reply = first

        class Caller:
            reason = "caller_cancelled"
            deadline_unix_ns = None

            def is_set(self):
                return started.is_set()
        cancellation = Caller()
    if ending == "exception":
        def broken(self, *args, **kwargs):
            leases.seen.append(kwargs["receipt"].request.lease_duration_ns)
            raise ValueError("step broke under its lease")
        monkeypatch.setattr(HarnessResourceGovernor, "execute_borrowed", broken)
    scenario.create()
    outcome = scenario.run(cancellation=cancellation)
    assert (outcome["status"] == "accepted") is (ending == "success"), outcome
    frozen = scenario.controller._journal(scenario.workflow_id).snapshot()["rounds"][0]["catch_all"]
    assert leases.seen and set(leases.seen) == {frozen["lease_s"] * S}
    # A cancelled step may still be finishing when the run returns; it releases its lease when it ends.
    _until(lambda: not any(scenario.broker.snapshot()[key] for key in OWNERSHIP_KEYS), timeout=30)
    _clear(scenario.broker)


def test_a_fresh_lead_reads_no_1800_default_and_a_create_with_no_cap_gets_none(tmp_path):
    from agent_rocko.mediated_application_services import _typed_request
    from agent_rocko.orchestration_workflow_plan import (
        DEADLINE_DESCRIPTION, ROUNDS_DESCRIPTION, STEP_BUDGET_DESCRIPTION)
    from .test_ordered_chat_tool_preferences import setup

    runner, provider, request = setup(tmp_path)
    runner.run(request)
    tool = next(t for t in provider.requests[0].tools if t.name == "application_orchestrators_create_workflow")
    policy = tool.parameters["properties"]["policy"]["properties"]
    from agent_rocko.start_change import DEADLINE_TRUTH  # Source317a: from generation 120
    assert policy["deadline_seconds"]["description"] == DEADLINE_TRUTH != DEADLINE_DESCRIPTION
    assert policy["max_repair_rounds"]["description"] == ROUNDS_DESCRIPTION
    step = tool.parameters["properties"]["workloads"]["items"]["properties"]["task_budget_seconds"]
    assert step["description"] == STEP_BUDGET_DESCRIPTION and step["maximum"] == 86400
    text = str(tool.parameters) + tool.description
    assert "defaults to 1800" not in text and "deadline_seconds=1800" not in text
    assert "max_repair_rounds=2" not in text and "set the longest" not in text
    assert "Policy defaults: max_workers=4, task_list_requested=false." in tool.description
    # A session that started on discovery 113 keeps its exact definition (its authority hash).
    old = _typed_request("application.orchestrators.create_workflow", discovery_version=113)
    assert "deadline_seconds=1800, " in old["description"]
    assert "defaults to 1800. Unused time costs nothing" in (
        old["schema"]["properties"]["policy"]["properties"]["deadline_seconds"]["description"])

    scenario = _Scenario(tmp_path / "create", mode="approved")
    created = scenario.controller.create(workflow_id="no-cap", owner_capsule_id="rocko", workloads=scenario.workloads,
                                         policy={}, command_id="no-cap")
    config = scenario.controller._journal("no-cap").snapshot()["config"]
    assert config["policy"]["max_repair_rounds"] is None and config["deadline_set"] is False
    assert created["catch_all"]["basis"] == "start"
