"""Source328a (baby step 5, item i): a job that dies on the route its step was moved to gets its one retry there.

Run 6A, kill 3 (2026-11-12): the worker's job died twice on its own CLI (Claude), recovery moved the step to
`model-route:reviewer`, a role-default route whose model is the Grok CLI login, the job died there once, and
recovery moved on to a hosted route instead of running it once more on that login.

Why: a step on a role-default route whose model is a CLI login runs its own-tools job on that login's published CLI
route (cli_job_fabric.own_tools_step, Source301), and that is the route the attempt's record holds. Recovery asked
"is the route still the one the attempt ran on?" with the role-default route's own identity, which names another
model than the published CLI route does. So the answer was no and the retry was never offered.

What the tests of Source325a and 326a lacked: their own-tools steps ran on the very executor the route ref resolves
to. None was moved to a role-default route that hands its job to another route's executor.

Real durable workflows and AR's real recovery; the run's own question (own_tools_step) answers with AR's real
_published_cli_route; stand-in routes, no model call."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from agent_rocko import cli_job_fabric as fab
from agent_rocko.gateway_cli_routes import PREFIX, _CliExecutor
from .test_died_job_retries_same_route import (  # noqa: F401  (the fixtures are used by name)
    BACKUP, KILLED, _dies, _job_json, _workflow, dying, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_orchestration_workflow import _Adapter
from .test_restart_reruns_step import WORKFLOW, _job_seam, _open, _own_tools, _rows

CLI_REF = PREFIX + "stand-in"


class _StandInCli(_CliExecutor):
    """A published CLI route's executor, as far as the run and recovery look at one: it is a _CliExecutor, it has
    its own route (its login's provider, its own model), and it answers through its stand-in adapter."""
    context_tokens = 32768
    host_only_exchange = False

    def execute(self, request, *, cancellation=None, **more):
        return self.adapter.execute(request, cancellation=cancellation, **more)


def _three_deaths(tmp_path, monkeypatch, cli_model, work=None, before_run=None):
    """Step wa's own route fails; the one other connected route (BACKUP) stands for a role-default route whose model
    is a CLI login: an own-tools step on it runs on that login's published CLI route (CLI_REF), which names the
    model `cli_model`. The job dies three times (`work(request, n)` is the n-th job; without it the job path
    is told the job died). Returns the result, recovery's decisions for wa, the tries, and
    the route each own-tools job of wa ran on."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp_path, create=True, host_only=False, backup=True)
    BoundedWorkflowRuntime(scenario.controller)  # Composes the completion delivery; never started.
    adapter = _Adapter("worker", scenario.backup.reply)
    adapter.route = replace(scenario.backup.route, model=cli_model)
    adapter.native_tool_owner, adapter.context_tokens = False, 32768
    cli = object.__new__(_StandInCli)
    cli.owner, cli.row, cli.adapter, cli.key = SimpleNamespace(root=tmp_path), {"id": "stand-in"}, adapter, "key"
    cli.route = adapter.route
    catalog, resolve = scenario.resolver.configured_model_routes, scenario.resolver.resolve
    # The published CLI route is in the catalog (that is how the run finds it). It takes no role by itself here, so
    # recovery never moves a step onto it: the test is about the retry, not about the pool.
    scenario.resolver.configured_model_routes = lambda: [
        *catalog(), {"route_ref": CLI_REF, "provider_id": cli.route.provider_id, "model": cli.route.model,
                     "privacy": cli.route.privacy, "context_tokens": 32768, "supported_roles": []}]
    scenario.resolver.resolve = lambda ref, *, capsule_id, dispatch_id: (
        cli if ref == CLI_REF else resolve(ref, capsule_id=capsule_id, dispatch_id=dispatch_id))
    tries, ran_on = [], []

    def job(request):
        tries.append(request.request_id)
        if work is not None:
            work(request, len(tries))
        elif len(tries) <= 3:
            raise fab.OwnToolsError("cli_exit_error", "a test failure")
    _own_tools(scenario, job, monkeypatch.setattr)
    stubbed = fab.own_tools_step  # "own" for wa, on the executor it was asked about.

    def own_tools_step(fabric, executor, *, capsule_id, role, spec, workspace_task=None, reviews_edit=False,
                       author_job=False, **more):  # way2-2: author_job; the fabric also passes report/exact
        """The run's question, answered for wa as AR answers it for a CLI login on a role-default route: the job
        runs on that login's published CLI route (AR's real _published_cli_route), else on the route itself."""
        mode, same = stubbed(fabric, executor, capsule_id=capsule_id, role=role, spec=spec,
                             workspace_task=workspace_task, reviews_edit=reviews_edit, author_job=author_job, **more)
        if mode != "own" or spec["workload_id"] != "wa":
            return mode, same
        published = None if fab.cli_route_executor(executor) is not None else fab._published_cli_route(
            fabric, executor, capsule_id)
        chosen = published or executor
        ran_on.append((chosen.route.provider_id, chosen.route.model))
        return "own", chosen
    monkeypatch.setattr(fab, "own_tools_step", own_tools_step)
    scenario.controller.create(
        workflow_id=WORKFLOW, owner_capsule_id="rocko", workloads=scenario.workloads,
        policy={"max_workers": 1, "failure_recovery": {"retry_once": True, "fallback_capsules": {},
                                                       "minimum_context_tokens": 16384, "privacy": "local_only"}},
        command_id="create-workflow", _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    if before_run is not None:
        before_run(scenario)
    result = scenario.controller.run(workflow_id=WORKFLOW, run_id="test-run")
    decisions = [(row["code"], row["action"], row.get("to_route_ref")) for entry in result["rounds"]
                 for row in entry.get("recovery", {}).get("decisions", []) if row["workload_id"] == "wa"]
    return SimpleNamespace(scenario=scenario, result=result, tries=tries, decisions=decisions), ran_on


def test_a_death_on_a_role_default_route_whose_job_runs_on_a_cli_route_is_run_once_more_there(tmp_path, monkeypatch):
    done, ran_on = _three_deaths(tmp_path, monkeypatch, cli_model="the-cli-routes-own-model")
    seen = (done.result["status"], done.result["reason"], done.decisions, len(done.tries), ran_on)
    backup = done.scenario.backup.route
    assert backup.model != "the-cli-routes-own-model"
    # Before Source328a: [retry, fallback BACKUP] and the workflow blocked: the third death got no retry.
    assert done.decisions == [("cli_exit_error", "retry", None), ("cli_exit_error", "fallback", BACKUP),
                              ("cli_exit_error", "retry", None)], seen
    assert done.result["status"] == "accepted" and len(done.tries) == 4, seen
    # The two jobs after the move ran on the published CLI route, both times.
    assert ran_on[-2:] == [(backup.provider_id, "the-cli-routes-own-model")] * 2, seen


def test_r1_a_lookup_of_the_job_s_route_that_fails_in_any_way_means_not_known(tmp_path, monkeypatch):
    # (Review R1) The new lookup raising something it does not expect must not end a recovery that worked before
    # this build: the route is "not known", so there is no retry there and recovery goes on as it did.
    def failing_lookup(scenario):
        # Recovery asks "was it an own-tools job?" right before the lookup: the lookup that follows fails. (The
        # run's own use of the same function, for the job itself, is left alone.)
        recovery, published, armed = scenario.controller.failure_recovery, fab._published_cli_route, []
        asked = recovery._own_tools_attempt

        def own_tools_attempt(*values):
            answer = asked(*values)
            if answer:
                armed.append(True)
            return answer

        def lookup(*values, **more):
            if armed:
                del armed[:]
                raise RuntimeError("the catalog could not be read")
            return published(*values, **more)
        monkeypatch.setattr(recovery, "_own_tools_attempt", own_tools_attempt)
        monkeypatch.setattr(fab, "_published_cli_route", lookup)
    done, ran_on = _three_deaths(tmp_path, monkeypatch, cli_model="the-cli-routes-own-model",
                                 before_run=failing_lookup)
    seen = (done.result["status"], done.result["reason"], done.decisions, len(done.tries))
    assert done.decisions[:2] == [("cli_exit_error", "retry", None), ("cli_exit_error", "fallback", BACKUP)], seen
    assert ("cli_exit_error", "retry", None) not in done.decisions[2:] and len(done.tries) == 3, seen
    assert done.result["status"] == "blocked" and "could not be read" not in str(done.result["reason"]), seen


def test_the_same_with_one_model_name_on_both_routes_was_retried_already(tmp_path, monkeypatch):
    # The condition that hid it: with the same model name on the role-default route and the CLI route, the two
    # identities are equal and the retry came before this build too.
    done, ran_on = _three_deaths(tmp_path, monkeypatch, cli_model="backup-model")
    assert done.decisions == [("cli_exit_error", "retry", None), ("cli_exit_error", "fallback", BACKUP),
                              ("cli_exit_error", "retry", None)], (done.result["reason"], ran_on)
    assert done.result["status"] == "accepted"


def test_a_death_on_a_route_that_runs_its_own_job_is_retried_as_before(tmp_path, monkeypatch):
    done = _workflow(tmp_path, monkeypatch, _dies(3))
    seen = (done.result["status"], done.result["reason"], done.decisions, len(done.tries))
    assert done.decisions == [("cli_exit_error", "retry", None), ("cli_exit_error", "fallback", BACKUP),
                              ("cli_exit_error", "retry", None)], seen
    assert done.result["status"] == "accepted" and len(done.tries) == 4, seen


@SANDBOX
def test_real_child_killed_on_the_route_its_step_was_moved_to_is_run_again_there_from_the_kept_patch(
        tmp_path, dying, monkeypatch):
    # Run 6A's three kills: the CLI's own process, a real child in the real sandbox, ended by signal 9 each time.
    run, seen = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)
    done, ran_on = _three_deaths(tmp_path, monkeypatch, "the-cli-routes-own-model",
                                 work=lambda request, n: run(request, "dies" if n <= 3 else "report"))
    result = done.result
    # Before Source328a: [retry, fallback BACKUP], then no retry for the third death.
    assert done.decisions == [("cli_exit_error", "retry", None), ("cli_exit_error", "fallback", BACKUP),
                              ("cli_exit_error", "retry", None)], (result["status"], result["reason"], ran_on)
    assert result["status"] == "accepted" and len(done.tries) == 4
    rows = _rows(dying)
    assert [(row["code"], row["stopped_by"], _job_json(row)["returncode"]) for row in rows[:3]] == [
        ("cli_exit_error", None, KILLED)] * 3
    assert rows[3]["ok"] is True and rows[3]["request_id"] == done.tries[3]
    assert (seen[3]["copy"] / "app.py").read_text().strip() == "print('two')", "the last job started from the kept patch"
    assert ran_on[-2:] == [(done.scenario.backup.route.provider_id, "the-cli-routes-own-model")] * 2
