"""Source307b part 2 (item 6): a progressing step is never cut by its own budget. At the deadline a step whose call
is streaming, or whose tool is running, is extended by its allowance, each extension recorded, never past the
enclosing deadline; a quiet step ends as before. A workflow's hard end gives a call still streaming its quiet window
once, then ends; a quiet call gets none. An own-tools job that hasn't stalled is not stopped at its ceiling."""
from __future__ import annotations

import time
from dataclasses import replace

import pytest

from agent_rocko.cli_job_watch import JobLimits, JobWatch
from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
from agent_rocko.mediated_model_tools import MediatedModelToolWorkload, _TaskBudget
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.model_call_watch import HOSTED_LIMITS, CallWatch, attach_watch, record_call
from .test_mediated_task_budget import (
    NS, _ScriptedProvider, _environment, _events, _of_type, _one, _request, clock)  # noqa: F401

S = 1_000_000_000


class _Ticks:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _watch(ticks):
    return CallWatch(replace(HOSTED_LIMITS, quiet=120.0), clock=ticks)


class _Lease:
    """A step lease that reaches `reach` however far it is asked to grow (None: never asked)."""

    def __init__(self, reach):
        self.reach, self.asked = reach, []

    @property
    def close_ns(self):
        return self.reach

    def cover(self, end_ns):
        self.asked.append(end_ns)
        return min(end_ns, self.reach)


def _budget(now, deadline, *, parent=None, persist=None, extension=600 * S, lease_ends=10**6 * S):
    class Parent:
        deadline_unix_ns = parent

        def is_set(self):
            return False
    budget = _TaskBudget(Parent() if parent is not None else None, lambda: now[0], deadline_ns=deadline,
                         observed_wall_ns=0, attached_wall_ns=0, attached_monotonic_ns=time.monotonic_ns())
    budget.extension_ns = extension
    budget.persist_extension = persist
    budget.lease = None if lease_ends is None else _Lease(lease_ends)
    return budget


def test_the_budget_extends_while_the_step_progresses_and_ends_when_it_does_not():
    ticks, now, saved = _Ticks(), [300 * S], []
    budget = _budget(now, 300 * S, persist=lambda count, at, deadline: saved.append((count, at, deadline)))
    watch = _watch(ticks)
    attach_watch(budget, watch)
    watch.writing()  # streaming at the deadline
    assert not budget.is_set() and saved == [(1, 300 * S, 900 * S)] and budget.deadline_ns == 900 * S
    now[0], ticks.now = 900 * S, ticks.now + 600
    assert budget.is_set() and budget.reason == "deadline_exhausted"  # quiet for 600 s: no extension

    # A running tool is progress; a call that ended is not.
    now = [300 * S]
    budget = _budget(now, 300 * S, persist=lambda *row: None)
    done = budget.tool_running()
    assert not budget.is_set() and budget.extensions == 1
    done()
    watch = _watch(ticks)
    attach_watch(budget, watch)
    watch.writing()
    record_call(watch, provider_id="p", request_id="r")  # the call ended
    now[0] = budget.deadline_ns
    assert budget.is_set()


def test_an_extension_is_recorded_first_and_never_passes_the_enclosing_deadline():
    ticks, now = _Ticks(), [300 * S]
    watch = _watch(ticks)
    watch.writing()

    def broken(*row):
        raise OSError("event store unavailable")
    budget = _budget(now, 300 * S, persist=broken)
    attach_watch(budget, watch)
    assert budget.is_set() and budget.extensions == 0  # unrecorded: no extension

    saved = []
    budget = _budget(now, 300 * S, parent=500 * S, persist=lambda *row: saved.append(row))
    attach_watch(budget, watch)
    assert not budget.is_set() and budget.deadline_ns == 500 * S and saved[0][2] == 500 * S
    assert _budget(now, 300 * S, extension=0, persist=lambda *row: None).is_set()  # not a workflow step
    # Its lease is asked to cover the extension first; refused, only as far as it reaches. No lease: none.
    budget = _budget(now, 300 * S, persist=lambda *row: None, lease_ends=420 * S)
    attach_watch(budget, watch)
    assert not budget.is_set() and budget.deadline_ns == 420 * S
    budget = _budget(now, 300 * S, persist=lambda *row: None, lease_ends=None)
    attach_watch(budget, watch)
    assert budget.is_set() and budget.extensions == 0


class _StreamingProvider(_ScriptedProvider):
    """Streams through its turn while the fake clock passes the step's budget; checks the signal as a route does."""

    def __init__(self, route, responses, clock, seconds, *, quiet=False):
        super().__init__(route, responses)
        self.clock, self.seconds, self.quiet, self.seen = clock, seconds, quiet, []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        watch = CallWatch(HOSTED_LIMITS, clock=lambda: self.clock.monotonic / NS)
        attach_watch(cancellation, watch)
        watch.writing()
        for _ in range(self.seconds // 50):
            self.clock.advance(50 * NS)
            if not self.quiet:
                watch.writing()
            self.seen.append(cancellation.is_set())
        record_call(watch, provider_id="p", request_id=request.request_id)
        return super().execute(request, cancellation=cancellation, on_stream_event=on_stream_event)


def _compose(environment, provider, *, extension):
    return compose_mediated_harness_operation(
        provider, environment.graph, environment.broker, environment.binding,
        MediatedModelToolWorkload('operation-tool-1', 'tool-workload-1', 1, environment.lease_id,
                                  environment.fencing_token),
        workspace_root=environment.root, registry=default_mediated_tool_registry(), max_turns=8,
        task_budget_seconds=300, task_budget_extension_seconds=extension)


def test_a_streaming_step_is_extended_durably_and_replays(tmp_path, clock):
    env = _environment(tmp_path, lease_seconds=3600)
    provider = _StreamingProvider(env.binding.route, [('Finished.', ())], clock, 400)
    runner = _compose(env, provider, extension=600).runner
    assert runner.run(_request()).final_result.content == 'Finished.'
    assert provider.seen and not any(provider.seen)  # never cut while streaming
    events = _events(env)
    started = _one(events, 'mediated_model_turn.budget_started').payload
    extended = _one(events, 'mediated_model_turn.budget_extended').payload
    assert extended['count'] == 1 and extended['deadline_ns'] == started['deadline_ns'] + 600 * NS
    assert not _of_type(events, 'mediated_model_turn.task_timeout')
    again = _compose(env, provider, extension=600).runner
    assert again.run(_request()).final_result.content == 'Finished.'  # the recorded extension replays
    assert len(provider.requests) == 1
    # A restarted runner attaches the budget at the recorded extended deadline, with its count.
    budget, _ = again._load_task_budget(_request().request_id, started['base_request_sha256'], None)
    assert budget.deadline_ns == extended['deadline_ns'] and budget.extensions == 1


def test_a_tool_running_at_the_step_s_deadline_extends_it(tmp_path, clock):
    from agent_rocko.model_tool_contracts import ModelToolCall
    from .test_mediated_tool_execution import _fixture_registry
    env = _environment(tmp_path, lease_seconds=3600)
    seen = []

    def handler(context, arguments):
        clock.advance(400 * NS)  # the tool runs past the step's 300 s
        seen.append(context.cancellation.is_set())
        return {'accepted': arguments['value']}
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('tool-at-deadline', 'fixture_operation', {'value': 1}),)), ('Done.', ())])
    composition = compose_mediated_harness_operation(
        provider, env.graph, env.broker, env.binding,
        MediatedModelToolWorkload('operation-tool-1', 'tool-workload-1', 1, env.lease_id, env.fencing_token),
        workspace_root=env.root, registry=_fixture_registry(handler), max_turns=8,
        task_budget_seconds=300, task_budget_extension_seconds=600)
    assert composition.runner.run(_request()).final_result.content == 'Done.'
    assert seen == [False]
    assert _one(_events(env), 'mediated_model_turn.budget_extended').payload['count'] == 1


def test_a_quiet_step_still_ends_at_its_budget(tmp_path, clock):
    from agent_rocko.model_provider import ModelProviderError
    env = _environment(tmp_path, lease_seconds=3600)
    provider = _StreamingProvider(env.binding.route, [('Too late.', ())], clock, 400, quiet=True)
    with pytest.raises(ModelProviderError) as error:
        _compose(env, provider, extension=600).runner.run(_request())
    assert error.value.code == 'task_timeout'
    events = _events(env)
    assert not _of_type(events, 'mediated_model_turn.budget_extended')
    assert _one(events, 'mediated_model_turn.task_timeout').payload['reason'] == 'deadline_exhausted'


def test_a_hard_end_gives_a_streaming_call_its_quiet_window_once(tmp_path):
    from agent_rocko.nested_workflow import NestedWorkflows
    from agent_rocko.orchestration_workflow import _Cancellation
    from .test_orchestration_workflow import _Scenario

    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    journal = scenario.controller._journal(scenario.workflow_id)
    ticks = _Ticks()
    ended = _Cancellation(journal, None, time.time_ns() - S)
    watch = _watch(ticks)
    attach_watch(ended, watch)
    watch.writing()
    assert not ended.is_set()  # streaming at the end: its quiet window
    ticks.now += 60
    watch.writing()
    assert not ended.is_set()
    ticks.now += 61
    watch.writing()
    assert ended.is_set() and ended.reason == "workflow_deadline"  # the window is given once
    quiet = _Cancellation(journal, None, time.time_ns() - S)
    attach_watch(quiet, _watch(ticks))  # no event yet: no grace
    assert quiet.is_set()
    # A step's budget hands its call on through the combined signals around it to the workflow's end.
    from agent_rocko.model_cancellation import CombinedCancellationSignal
    wrapped = _Cancellation(journal, None, time.time_ns() - S)
    step = _TaskBudget(CombinedCancellationSignal(CombinedCancellationSignal(wrapped)), lambda: 0,
                       deadline_ns=10**6 * S, observed_wall_ns=0, attached_wall_ns=0,
                       attached_monotonic_ns=time.monotonic_ns())
    watch = _watch(ticks)
    attach_watch(step, watch)
    watch.writing()
    assert not step.is_set() and wrapped.grace.watch is watch

    nested = object.__new__(NestedWorkflows)
    nested.clock = time.time_ns
    nested.deadline = lambda config, for_delivery=False: time.time_ns() - S
    child = nested.cancellation({"workflow_id": "child"}, None)
    watch = _watch(ticks)
    attach_watch(child, watch)
    watch.writing()
    assert not child.is_set()
    ticks.now += 121
    assert child.is_set() and child.reason == "workflow_deadline"

    # The last step's own deadline is often the workflow's end: the budget leaves that end to the workflow's signal,
    # so a call still streaming gets the quiet window, then the workflow's end applies. A quiet call ends at once.
    for streaming in (True, False):
        end = time.time_ns() - S
        workflow = _Cancellation(journal, None, end)
        last = _TaskBudget(CombinedCancellationSignal(workflow), time.time_ns, deadline_ns=end,
                           observed_wall_ns=end, attached_wall_ns=end, attached_monotonic_ns=time.monotonic_ns())
        last.lease = _Lease(10**20)
        watch = _watch(ticks)
        attach_watch(last, watch)
        if streaming:
            watch.writing()
            assert not last.is_set()
            ticks.now += 121
        assert last.is_set() and last.reason is None and workflow.reason == "workflow_deadline"


def test_an_own_tools_job_that_has_not_stalled_is_not_stopped_at_its_ceiling():
    """Within a step's hard end only: with none, nothing else would bound the extensions, so the ceiling stops it."""
    ticks = _Ticks()
    alone = JobWatch(limits=JobLimits(no_progress_seconds=60, ceiling_seconds=120), clock=ticks)
    ticks.now += 121
    alone.last_progress_at = ticks.now - 10  # still working, but no hard end
    with pytest.raises(Exception) as stopped:
        alone.check()
    # tfix1: Source327a renews the ceiling for a job that is alive with no hard end; its window ends it instead.
    assert getattr(stopped.value, "watch_reason", None) == "nothing_new" and alone.ceiling_extensions == 0
    ticks = _Ticks()
    watch = JobWatch(limits=JobLimits(no_progress_seconds=60, ceiling_seconds=120), clock=ticks)
    watch.hard_end = lambda: time.time_ns() + 3600 * S

    def new_step(result):  # still working: a new step result (Source317a), made as a job makes one (Source320a)
        watch.tool_started(result, "edit")
        watch.tool_finished(result, "edit", result, "edit")
    ticks.now += 111
    new_step("one")
    ticks.now += 10
    watch.check()
    assert watch.ceiling_extensions == 1 and watch.summary()["ceiling_extensions"] == 1
    ticks.now += 62
    new_step("two")
    ticks.now += 59
    watch.check()
    assert watch.ceiling_extensions == 2
    ticks.now += 125  # past the ceiling and stalled
    with pytest.raises(Exception) as stopped:
        watch.check()
    assert getattr(stopped.value, "watch_reason", None) == "job_ceiling"


def test_a_workflow_step_s_extension_is_the_allowance_its_round_froze(tmp_path, monkeypatch):
    from unittest.mock import patch
    import agent_rocko.orchestrator_fabric as fabric_module
    from .test_orchestration_workflow_runtime import _clear
    from .test_workflow_phase_budgets import _specs, setup_task
    env = setup_task(tmp_path, monkeypatch)
    original = env.controller._journal('workspace-task').snapshot()['config']
    policy = {key: value for key, value in original['policy'].items() if key != 'deadline_seconds'}
    monkeypatch.setattr(env.fabric, 'step_allowances',
                        lambda owner, workloads, **_: {str(spec['workload_id']): 650 for spec in workloads})
    env.controller.create(workflow_id='extended', owner_capsule_id='owner', workloads=_specs(env), policy=policy,
        command_id='create-extended', _continuation={'origin': original['original_request']['origin']})
    seen, compose = [], fabric_module.compose_mediated_harness_operation

    def spy(*args, **kwargs):
        seen.append(kwargs.get('task_budget_extension_seconds'))
        return compose(*args, **kwargs)
    with patch.object(fabric_module, 'compose_mediated_harness_operation', side_effect=spy):
        assert env.controller.run(workflow_id='extended', run_id='extended-run')['status'] == 'accepted'
    assert seen and set(seen) == {650}
    _clear(env.broker)


def test_an_own_tools_job_process_is_ended_by_its_step_s_hard_end_not_its_ceiling():
    from agent_rocko.cli_job_runner import job_hard_seconds
    from agent_rocko.global_resource_contracts import MAX_RESOURCE_LEASE_DURATION_NS

    class End:
        def __init__(self, at):
            self.deadline_unix_ns = at

        def is_set(self):
            return False
    limits = JobLimits(no_progress_seconds=60, ceiling_seconds=3600)
    assert job_hard_seconds(limits, None) == MAX_RESOURCE_LEASE_DURATION_NS / 1e9  # tfix1: Source327a, no hard end gets the backstop too
    # With one, the step's signal ends the job (and follows a pause); the process limit is only the last backstop.
    assert job_hard_seconds(limits, End(time.time_ns() + 10 * S)) == MAX_RESOURCE_LEASE_DURATION_NS / 1e9


def test_a_pause_longer_than_the_slack_keeps_an_own_tools_job_s_lease(tmp_path):
    from agent_rocko.step_lease import StepLease
    from .test_mediated_task_budget import _environment
    env = _environment(tmp_path, lease_seconds=120)
    receipt = env.broker.lease_view(env.lease_id).receipt
    ticks = _Ticks()
    watch = JobWatch(limits=JobLimits(no_progress_seconds=60, ceiling_seconds=3600), clock=ticks)
    watch.lease = StepLease.of(env.broker, receipt)
    hard = [receipt.expires_at_ns - 60 * S]  # the job's step ends when its lease allows
    watch.hard_end = lambda: hard[0]
    watch.check()
    assert watch.lease.renewals == 0  # covered already
    hard[0] += 600 * S  # the workflow was paused for ten minutes, far longer than the slack
    watch.check()
    assert watch.lease.renewals == 1
    assert env.broker.lease_view(env.lease_id).receipt.expires_at_ns == hard[0] + 60 * S
    # A ceiling extension asks for more the same way; a refused renewal lets the job run only as far as its lease.
    refused = JobWatch(limits=JobLimits(no_progress_seconds=60, ceiling_seconds=3600), clock=ticks)
    refused.lease = _Lease(time.time_ns() + 3600 * S)
    refused.hard_end = lambda: time.time_ns() + 7200 * S
    refused.check()
    assert len(refused.lease.asked) == 1 and refused.stopped_by is None  # the job goes on until its lease's reach
    gone = JobWatch(limits=JobLimits(no_progress_seconds=60, ceiling_seconds=3600), clock=ticks)
    gone.lease = _Lease(time.time_ns() - 1)
    gone.hard_end = lambda: time.time_ns() + 7200 * S
    with pytest.raises(Exception) as stopped:
        gone.check()
    assert getattr(stopped.value, "watch_reason", None) == "lease_end"
    refused.check()
    assert len(refused.lease.asked) == 1  # a refused lease isn't asked again


def test_a_step_s_lease_is_bound_for_the_work_it_runs(tmp_path, monkeypatch):
    from agent_rocko import step_lease
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_runtime import _clear
    from .test_workflow_catch_all import _Leases
    leases = _Leases(monkeypatch)
    scenario = _Scenario(tmp_path, mode="approved")
    seen, execute = [], scenario.worker.execute

    def watched(request, *, cancellation=None, on_stream_event=None):
        lease = step_lease.current()
        seen.append(None if lease is None else (lease.lease_id, lease.fencing_token))
        return execute(request, cancellation=cancellation, on_stream_event=on_stream_event)
    scenario.worker.execute = watched
    scenario.create()
    assert scenario.run()["status"] == "accepted"
    workers = {(receipt.lease_id, receipt.fencing_token) for *_, receipt in leases.receipts
               if receipt.request.workload_id.startswith("w")}
    assert seen and set(seen) == workers
    assert step_lease.current() is None  # only while the work runs
    _clear(scenario.broker)


def test_a_step_lease_reads_the_wall_clock_when_it_renews(monkeypatch):
    """Without a clock of its own, a lease reads the time when it renews, not a clock bound earlier (such as when its
    module was first imported)."""
    from agent_rocko.step_lease import StepLease
    asked = []

    class Broker:
        def renew(self, **kwargs):
            asked.append(kwargs["now_ns"])
            raise RuntimeError("refused")
    lease = StepLease(Broker(), lease_id="l", fencing_token=1, owner_instance_id="o", expires_at_ns=10**9 * S)
    monkeypatch.setattr(time, "time_ns", lambda: 42)
    assert lease.cover(2 * 10**9 * S) == lease.close_ns and asked == [42]


def test_a_recorded_extension_counts_when_its_telemetry_fails(tmp_path, clock):
    env = _environment(tmp_path, lease_seconds=3600)
    provider = _StreamingProvider(env.binding.route, [('Finished.', ())], clock, 400)
    runner = _compose(env, provider, extension=600).runner

    class Log:
        def emit(self, **kwargs):
            if kwargs["event_type"] == "harness.model_tools.task_budget_extended":
                raise OSError("debug log disk full")
    runner.debug_log = Log()
    assert runner.run(_request()).final_result.content == 'Finished.'
    assert provider.seen and not any(provider.seen)  # the step went on: the recorded extension counted
    assert _one(_events(env), 'mediated_model_turn.budget_extended').payload['count'] == 1


def test_a_job_process_ends_soon_after_its_step_s_hard_end(tmp_path):
    """The process limit is only the 7-day backstop with a hard end, so the step's signal must end the job: a real
    child process is stopped within a poll or two of the hard end."""
    from agent_rocko.cli_job_runner import job_hard_seconds
    from agent_rocko.model_provider import ModelExecutionCancelled
    from agent_rocko.native_cli_provider import _run_bounded_process

    class StepEnd:  # a step's cancellation: set from its deadline on
        def __init__(self, at):
            self.deadline_unix_ns = at

        def is_set(self):
            return time.time_ns() >= self.deadline_unix_ns
    end = StepEnd(time.time_ns() + 1 * S)
    limits = JobLimits(no_progress_seconds=60, ceiling_seconds=3600)
    watch = JobWatch(limits=limits)
    watch.hard_end = lambda: end.deadline_unix_ns
    started = time.monotonic()
    with pytest.raises(ModelExecutionCancelled):
        _run_bounded_process(["sleep", "60"], stdin_bytes=b"", cwd=tmp_path, environment={"PATH": "/usr/bin:/bin"},
                             timeout_seconds=job_hard_seconds(limits, end), cancellation=end, watch=watch)
    assert time.monotonic() - started < 5


def test_two_holders_of_one_lease_do_not_refuse_each_other(tmp_path):
    """One holder renewed the lease; another, still knowing the older end, adopts the broker's end instead of taking
    the broker's "must strictly extend" as a refusal, and renews past it when it must."""
    from agent_rocko.step_lease import StepLease
    from .test_mediated_task_budget import _environment
    env = _environment(tmp_path, lease_seconds=120)
    receipt = env.broker.lease_view(env.lease_id).receipt
    first, second = StepLease.of(env.broker, receipt), StepLease.of(env.broker, receipt)
    end = receipt.expires_at_ns + 600 * S
    assert first.cover(end) == end and first.renewals == 1
    within = end - 60 * S
    assert second.cover(within) == within and second.expires_at_ns == first.expires_at_ns and second.renewals == 0
    further = end + 600 * S
    assert second.cover(further) == further and second.renewals == 1
    assert env.broker.lease_view(env.lease_id).receipt.expires_at_ns == further + 60 * S


def test_a_step_s_budget_shares_the_lease_bound_for_its_work(tmp_path):
    from agent_rocko.step_lease import StepLease, bound
    from .test_mediated_task_budget import _compose as compose
    seen = []

    class Provider(_ScriptedProvider):
        def execute(self, request, *, cancellation=None, on_stream_event=None):
            seen.append(getattr(cancellation, "lease", None))
            return super().execute(request, cancellation=cancellation, on_stream_event=on_stream_event)
    for name in ("same", "other"):
        (tmp_path / name).mkdir()
        env = _environment(tmp_path / name, lease_seconds=3600)
        held = (StepLease.of(env.broker, env.broker.lease_view(env.lease_id).receipt) if name == "same" else
                StepLease(None, lease_id="another-lease", fencing_token=1, owner_instance_id="o", expires_at_ns=1))
        with bound(held):
            assert compose(env, Provider(env.binding.route, [("Done.", ())])).runner.run(_request()).final_result
        if name == "same":
            assert seen[-1] is held  # one object, one lock, one known end
        else:
            assert seen[-1] is not held and seen[-1].lease_id == env.lease_id


def test_a_renewed_step_lease_keeps_a_waiting_call_in_line():
    """The route queue reads the step lease's end now, not the end it had at admission."""
    import threading
    from agent_rocko.model_provider import ModelRouteBusy
    from agent_rocko.route_call_line import RouteCallLine, route_call_class
    from agent_rocko.step_lease import StepLease, bound
    line, calls = RouteCallLine(), []
    started = time.monotonic()

    def busy_for_a_second(entered):
        calls.append(1)
        if time.monotonic() - started < 1:  # the admission end (180.2 s) is too short to wait this long
            raise ModelRouteBusy("full")
        return "ran"
    renewed = StepLease(None, lease_id="l", fencing_token=1, owner_instance_id="o",
                        expires_at_ns=time.time_ns() + 3600 * S)
    with route_call_class("batch", time.time_ns() + 180_200_000_000), bound(renewed):
        assert line.attempt(call=busy_for_a_second, busy=ModelRouteBusy, cancellation=threading.Event(),
                            call_timeout_seconds=180) == "ran"
    assert len(calls) > 1 and line.waiting() == 0


def test_a_step_s_lease_is_bound_both_ways_its_model_runs(tmp_path):
    """Through the real runtime: a step's own model execution (an own-tools job, an AR-tools step) and borrowed
    execution both run with the step's lease bound, and nothing stays bound after."""
    from agent_rocko import step_lease
    from .test_model_harness_runtime import _session
    from .test_recursive_operation_request_identity import _arguments, _governed_runtime
    runtime, broker = _governed_runtime(tmp_path)
    seen, worker_execute = [], runtime.worker.execute

    def watched(request, **kwargs):
        seen.append(step_lease.current())
        return worker_execute(request, **kwargs)
    runtime.worker.execute = watched

    def own(request, binding, *, cancellation=None, on_stream_event=None):
        seen.append(step_lease.current())
        return worker_execute(request)
    for name, execution in (("own", own), ("borrowed", None)):
        args = _arguments(f"lease-{name}")
        receipt = broker.admit(runtime.recursive_resource_request(**args, owner_capsule_id="worker-one",
                                                                  submitted_at_ns=1000), now_ns=1001).receipt
        try:
            runtime.execute_borrowed_role(_session(), **args, receipt=receipt,
                                          **({"model_execution": execution} if execution else {}))
            assert seen and seen[-1] is not None
            assert (seen[-1].lease_id, seen[-1].fencing_token) == (receipt.lease_id, receipt.fencing_token)
        finally:
            broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                           owner_instance_id="worker-one", operation_id=args["operation_id"], now_ns=1005,
                           reason="finished")
    assert step_lease.current() is None


def test_binding_a_step_s_lease_again_keeps_the_one_already_bound():
    from types import SimpleNamespace
    from agent_rocko.step_lease import StepLease, bound, bound_for
    held = StepLease(None, lease_id="l", fencing_token=2, owner_instance_id="o", expires_at_ns=10)
    same = SimpleNamespace(lease_id="l", fencing_token=2, expires_at_ns=5,
                           request=SimpleNamespace(owner_instance_id="o"))
    other = SimpleNamespace(lease_id="l", fencing_token=3, expires_at_ns=5,
                            request=SimpleNamespace(owner_instance_id="o"))
    with bound(held):
        with bound_for(None, same) as inner:
            assert inner is held
        with bound_for(None, other) as inner:
            assert inner is not held and inner.fencing_token == 3


def test_a_governed_call_runs_with_its_lease_bound(tmp_path):
    """A single governed call (a chat turn, a review) binds its lease while it runs, so its route queue and any
    job it starts read that lease; nothing stays bound after."""
    from agent_rocko import step_lease
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.resource_governed_execution import ResourceGovernedModelExecutor
    from .test_resource_governed_execution import _Executor, _budget, _model_request, _vector
    seen = []

    class Inner(_Executor):
        def execute(self, request, *, cancellation=None, on_stream_event=None):
            seen.append(step_lease.current())
            return super().execute(request, cancellation=cancellation, on_stream_event=on_stream_event)
    receipts = []
    governed = ResourceGovernedModelExecutor(
        Inner(), GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget()), owner_instance_id="instance-1",
        requested=_vector(50), clock_ns=time.time_ns, lease_duration_ns=10_000_000_000,
        on_resource_lease=receipts.append)
    assert governed.execute(_model_request()).content == "ok"
    assert seen[0] is not None and seen[0].lease_id == receipts[0].lease_id
    assert step_lease.current() is None


def test_a_stopped_step_neither_follows_nor_renews_its_lease():
    from agent_rocko.model_cancellation import CombinedCancellationSignal
    from .test_workflow_catch_all import _Lease, _Outer
    now = time.time_ns()
    wall = [now]
    outer = _Outer(now + 100 * S)
    step = _TaskBudget(CombinedCancellationSignal(outer), lambda: wall[0], deadline_ns=now + 50 * S,
                       observed_wall_ns=now, attached_wall_ns=now, attached_monotonic_ns=time.monotonic_ns())
    step.lease = _Lease(now + 10_000 * S)
    step.reason = "cancelled"  # stopped already
    outer.gain = 60 * S  # its workflow was paused meanwhile
    wall[0] = now + 50 * S
    assert step.is_set() and step.lease.asked == [] and step.deadline_ns == now + 50 * S
