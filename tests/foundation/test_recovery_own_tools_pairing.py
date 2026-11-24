"""Source324a (Run 2B of Part C): recovery's choice of a backup route beside a reviewer that uses its CLI's own tools.

Real durable workflows, AR's real recovery and AR's real run-time independence check; deterministic stand-in routes,
no model call. Two things are stand-ins, and only where a test says so: the answer "this reviewer step uses its
CLI's own tools" (own_tools_step, the one question both the run and recovery ask), and the own-tools job itself
(the route's plain answer is used in its place)."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko.model_provider import ModelProviderError
from .test_orchestration_workflow import _Adapter
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_workflow_failure_recovery import _policy, _scenario


def _work(document):
    return json.dumps({"worker": document["assignment"]["workload_id"], "ok": True})


def _route(scenario, ref, kind, reply, **route):
    """One more connected route. `kind` is the stand-in adapter's own kind (it fixes the endpoint it reports)."""
    adapter = _Adapter(kind, reply)
    adapter.route = replace(adapter.route, **route)
    adapter.native_tool_owner, adapter.context_tokens, adapter.host_only_exchange = False, 32768, True
    scenario.resolver.executors[ref] = adapter
    return adapter


def _own_tools_reviewer(scenario, monkeypatch, step="ra", only_on=None):
    """Stand-ins: reviewer step `step` is one that uses its CLI's own tools, whichever route it is on (or only on
    the routes whose model is named in only_on); and its job is the route's plain answer. Returns the steps that
    ran as own-tools jobs and what the run's provider rule (same_provider) answered each time it was asked."""
    real_step, real_same, jobs, answers = fab.own_tools_step, fab.same_provider, [], []

    def own_tools_step(fabric, executor, *, capsule_id, role, spec, workspace_task=None, reviews_edit=False,
                       author_job=False):  # way2-2: way 2's step passes author_job
        if role == "reviewer" and spec["workload_id"] == step and (
                only_on is None or executor.route.model in only_on):
            return "own", executor
        return real_step(fabric, executor, capsule_id=capsule_id, role=role, spec=spec,
                         workspace_task=workspace_task, reviews_edit=reviews_edit, author_job=author_job)

    def same_provider(reviewer_identity, author_identity):
        answers.append(real_same(reviewer_identity, author_identity))
        return answers[-1]

    runtime = scenario.fabric.harness.runtime
    borrowed = runtime.execute_borrowed_role

    def execute_borrowed_role(session, **values):
        if values.get("own_tools_job"):
            jobs.append(values["workload_id"])
            values = {**values, "own_tools_job": False, "model_execution": None,
                      "executor": values["executor"]._inner}
        return borrowed(session, **values)
    monkeypatch.setattr(fab, "own_tools_step", own_tools_step)
    monkeypatch.setattr(fab, "same_provider", same_provider)
    monkeypatch.setattr(runtime, "execute_borrowed_role", execute_borrowed_role)
    return jobs, answers


def _decisions(result, step):
    return [row for entry in result["rounds"] for row in entry.get("recovery", {}).get("decisions", [])
            if row["workload_id"] == step]


def _failed_worker(tmp_path):
    """Run 2B's shape: worker wa's own route fails every time; its reviewer ra is on CLI X ("resolved.reviewer").
    The connected routes that could take wa over are, in order, another model of CLI X, then one of CLI Y."""
    scenario = _scenario(tmp_path, code="unsupported_tool_calls", persistent=True)
    x = _route(scenario, "model-route:x", "reviewer", _work, model="x-other-model")
    y = _route(scenario, "model-route:y", "worker", _work, provider_id="resolved.other-worker", model="y-model")
    assert x.route.provider_id == scenario.reviewer.route.provider_id and x.route.model != scenario.reviewer.route.model
    return scenario, x, y


def test_a_failed_worker_is_not_moved_onto_the_provider_of_its_own_tools_reviewer(tmp_path, monkeypatch):
    scenario, x, y = _failed_worker(tmp_path)
    jobs, answers = _own_tools_reviewer(scenario, monkeypatch)
    scenario.create(failure_recovery=_policy(retry_once=False))
    result = scenario.run()
    decision, = _decisions(result, "wa")
    seen = (decision.get("to_route_ref"), result["status"], result["reason"], len(x.requests), len(y.requests), answers)
    # Before Source324a: wa went to model-route:x, the run then refused ra ("reviewer_not_independent" from
    # same_provider) and the workflow ended blocked on ra, one step after a handled failure.
    assert decision["to_route_ref"] == "model-route:y", seen
    assert result["status"] == "accepted" and not x.requests and len(y.requests) == 1, seen
    # ra ran, as an own-tools step, and was not refused. The rule said "same provider" once: to recovery, about x.
    assert jobs == ["ra"] and answers.count(True) == 1, seen


def test_with_ars_tools_the_reviewers_provider_stays_a_backup_for_the_worker(tmp_path, monkeypatch):
    # The rule is the run's: only a reviewer that uses its CLI's own tools must be on another provider.
    scenario, x, y = _failed_worker(tmp_path)
    scenario.create(failure_recovery=_policy(retry_once=False))
    result = scenario.run()
    decision, = _decisions(result, "wa")
    assert decision["to_route_ref"] == "model-route:x" and result["status"] == "accepted", (decision, result["reason"])
    assert len(x.requests) == 1 and not y.requests


def test_a_failed_own_tools_reviewer_is_not_moved_onto_the_provider_of_the_work_it_reviews(tmp_path, monkeypatch):
    scenario = _scenario(tmp_path)
    scenario.worker.reply = _work  # The workers do not fail here; only reviewer ra's own route does.
    good = scenario.reviewer.reply

    def review(document):
        if document["assignment"]["workload_id"] == "ra":
            raise ModelProviderError("unsupported_tool_calls", "test failure")
        return good(document)
    scenario.reviewer.reply = review
    # In order: another model of the worker's provider, then another provider.
    x = _route(scenario, "model-route:x", "worker", good, model="x-other-model")
    y = _route(scenario, "model-route:y", "reviewer", good, provider_id="resolved.other-reviewer", model="y-model")
    assert x.route.provider_id == scenario.worker.route.provider_id
    jobs, answers = _own_tools_reviewer(scenario, monkeypatch)
    scenario.create(max_repair_rounds=4, failure_recovery=_policy(retry_once=False))
    result = scenario.run()
    decision = _decisions(result, "ra")[-1]
    seen = (decision.get("to_route_ref"), result["status"], result["reason"], len(x.requests), len(y.requests), answers)
    assert decision["to_route_ref"] == "model-route:y", seen
    assert result["status"] == "accepted" and not x.requests and len(y.requests) == 1, seen


def test_the_question_is_asked_of_the_route_the_reviewer_would_move_to(tmp_path, monkeypatch):
    # A reviewer with AR's tools on its own route (an endpoint, say) whose next route is a CLI where it would use
    # the CLI's own tools: the rule is asked of that next route, not of the route that failed.
    scenario = _scenario(tmp_path)
    scenario.worker.reply = _work
    good = scenario.reviewer.reply

    def review(document):
        if document["assignment"]["workload_id"] == "ra":
            raise ModelProviderError("unsupported_tool_calls", "test failure")
        return good(document)
    scenario.reviewer.reply = review
    x = _route(scenario, "model-route:x", "worker", good, model="x-other-model")
    y = _route(scenario, "model-route:y", "reviewer", good, provider_id="resolved.other-reviewer", model="y-model")
    jobs, answers = _own_tools_reviewer(scenario, monkeypatch, only_on={"x-other-model"})
    scenario.create(max_repair_rounds=4, failure_recovery=_policy(retry_once=False))
    result = scenario.run()
    decision = _decisions(result, "ra")[-1]
    seen = (decision.get("to_route_ref"), result["status"], result["reason"], len(x.requests), len(y.requests), answers)
    assert decision["to_route_ref"] == "model-route:y" and result["status"] == "accepted", seen
    assert not x.requests and len(y.requests) == 1 and jobs == [], seen  # On y it reviewed with AR's tools.


def test_a_named_backup_on_the_reviewers_provider_blocks_when_nothing_else_is_left(tmp_path, monkeypatch):
    # As for the other independence rule: a pool route is passed over quietly, a named choice with nothing
    # independent left blocks as not independent, before any step runs on it.
    scenario = _scenario(tmp_path, code="unsupported_tool_calls", persistent=True)
    named = _route(scenario, "model-route:named", "reviewer", _work, model="named-model")
    _create_route_bound_capsule(scenario.fabric, capsule_id="backup", capsule_kind="worker",
                                model_route_ref="model-route:named")
    _own_tools_reviewer(scenario, monkeypatch)
    scenario.create(failure_recovery=_policy(retry_once=False, fallback_capsules={"wa": ["backup"]}))
    result = scenario.run()
    assert result["status"] == "blocked" and "recovery_reviewer_not_independent" in result["reason"], result["reason"]
    assert not named.requests


def _judge(tmp_path, monkeypatch, *, settings, authority=object(), depends_on=("edit",), available=True):
    """recovery's own question, unstubbed: AR's real own_tools_step and step_tools on a CLI route's executor."""
    from agent_rocko.gateway_cli_routes import _CliExecutor
    from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
    from agent_rocko.workflow_failure_recovery import WorkflowFailureRecovery
    cli = object.__new__(_CliExecutor)
    cli.row, cli.owner = {"id": "grok"}, SimpleNamespace(root=tmp_path)
    monkeypatch.setattr(fab, "_settings", lambda executor: settings)
    asked = []

    def executor(capsule, *, role, dispatch_id):
        asked.append((capsule.capsule_id, capsule.model_route_ref, role))
        if not available:
            raise ModelRouteExecutionUnavailable("route_unhealthy", "test")
        return cli
    fabric = SimpleNamespace(_capsule_model_executor=executor, task_workspace_authority=authority)
    recovery = WorkflowFailureRecovery(SimpleNamespace(fabric=fabric))
    by_id = {"edit": {"workload_id": "edit", "role": "worker", "routing_phase": fab.EDIT_PHASE, "depends_on": []},
             "other": {"workload_id": "other", "role": "worker", "routing_phase": fab.EDIT_PHASE, "depends_on": []},
             "notes": {"workload_id": "notes", "role": "worker", "routing_phase": "operation.public-research.worker",
                       "depends_on": []},
             "test": {"workload_id": "test", "role": "worker", "routing_phase": fab.EDIT_PHASE, "depends_on": ["edit"],
                      "test_command": {}}}
    spec = {"workload_id": "review1", "role": "reviewer", "depends_on": list(depends_on)}
    capsule = SimpleNamespace(capsule_id="reviewer-1", model_route_ref="model-route:cli/grok")
    return recovery._reviews_with_own_tools(capsule, spec, by_id), asked


def test_recovery_judges_own_tools_as_the_run_does(tmp_path, monkeypatch):
    own = {"cli_reviewer_tools": "own"}
    answer, asked = _judge(tmp_path, monkeypatch, settings=own, depends_on=("edit", "test"))
    assert answer is True and asked == [("reviewer-1", "model-route:cli/grok", "reviewer")]
    # The same conditions as the run's (orchestrator_fabric: edit_dependencies, reviews_edit) and the setting.
    assert _judge(tmp_path, monkeypatch, settings={"cli_reviewer_tools": "ar"})[0] is False
    assert _judge(tmp_path, monkeypatch, settings={})[0] is False
    assert _judge(tmp_path, monkeypatch, settings=own, authority=None)[0] is False
    assert _judge(tmp_path, monkeypatch, settings=own, depends_on=("test",))[0] is False       # No edit of its own.
    assert _judge(tmp_path, monkeypatch, settings=own, depends_on=("edit", "other"))[0] is False  # Two edits.
    assert _judge(tmp_path, monkeypatch, settings=own, depends_on=("notes",))[0] is False      # Not an edit step.
    # A reviewer whose route can't be read now is not known to use own tools: nothing is passed over for it.
    assert _judge(tmp_path, monkeypatch, settings=own, available=False)[0] is False


@pytest.mark.parametrize("error", [ValueError("settings"), KeyError("route"), OSError("catalog")])
def test_a_question_that_cannot_be_answered_passes_nothing_over(tmp_path, monkeypatch, error):
    # F1: own_tools_step reads the route catalog, the resolver and the settings. When it cannot answer while recovery
    # plans, the answer is "not known": recovery plans as it did before Source324a, never blocks for it, and the
    # run's own check stays the last word.
    scenario, x, y = _failed_worker(tmp_path)
    real_step, real_plan, planning, asked = fab.own_tools_step, scenario.controller.failure_recovery.plan, [], []

    def own_tools_step(fabric, executor, **values):
        if planning and values["role"] == "reviewer":
            asked.append(values["spec"]["workload_id"])
            raise error
        return real_step(fabric, executor, **values)

    def plan(*args):
        planning.append(1)
        try:
            return real_plan(*args)
        finally:
            planning.pop()
    monkeypatch.setattr(fab, "own_tools_step", own_tools_step)
    monkeypatch.setattr(scenario.controller.failure_recovery, "plan", plan)
    scenario.create(failure_recovery=_policy(retry_once=False))
    result = scenario.run()
    decision, = _decisions(result, "wa")
    seen = (asked, decision, result["status"], result["reason"])
    assert asked == ["ra"] and decision["to_route_ref"] == "model-route:x" and result["status"] == "accepted", seen
    assert len(x.requests) == 1 and not y.requests


def _preview(scenario, backups):
    policy = {"failure_recovery": _policy(retry_once=False, fallback_capsules=backups)}
    result = scenario.controller.preview_context(owner_capsule_id="rocko", workloads=scenario.workloads, policy=policy)
    return result["recovery"]["backup_independence"]


def test_the_preview_reports_a_named_backup_the_run_would_refuse_beside_an_own_tools_reviewer(tmp_path, monkeypatch):
    scenario = _scenario(tmp_path)
    named = _route(scenario, "model-route:named", "reviewer", _work, model="named-model")
    _create_route_bound_capsule(scenario.fabric, capsule_id="backup", capsule_kind="worker",
                                model_route_ref="model-route:named")
    # With AR's tools the pairing is allowed: same provider as reviewer ra, another model.
    assert _preview(scenario, {"wa": ["backup"]})["status"] == "compatible_with_current_assignments"
    _own_tools_reviewer(scenario, monkeypatch)
    observed = _preview(scenario, {"wa": ["backup"]})
    assert observed["status"] == "conflicts" and observed["conflicts"] == [{
        "workload_id": "wa", "fallback_capsule_id": "backup", "other_workload_id": "ra",
        "reason": "reviewer_not_independent"}]
    # A backup for worker wb is not judged against ra, which does not review wb.
    assert _preview(scenario, {"wb": ["backup"]})["status"] == "compatible_with_current_assignments"
    assert not named.requests and not scenario.worker.requests and not scenario.reviewer.requests


def test_the_preview_reports_a_reviewers_backup_and_a_pair_of_backups_the_run_would_refuse(tmp_path, monkeypatch):
    scenario = _scenario(tmp_path)
    # A backup reviewer on the worker's provider (another model), and a backup worker on that same provider.
    _route(scenario, "model-route:review-b", "worker", _work, model="review-b-model")
    _create_route_bound_capsule(scenario.fabric, capsule_id="review-backup", capsule_kind="reviewer",
                                model_route_ref="model-route:review-b")
    _route(scenario, "model-route:work-b", "worker", _work, model="work-b-model")
    _create_route_bound_capsule(scenario.fabric, capsule_id="work-backup", capsule_kind="worker",
                                model_route_ref="model-route:work-b")
    backups = {"ra": ["review-backup"], "wa": ["work-backup"]}
    plain = _preview(scenario, backups)
    assert plain["status"] == "compatible_with_current_assignments"
    assert plain["fallback_combinations"]["status"] == "compatible_pairs"
    _own_tools_reviewer(scenario, monkeypatch)
    observed = _preview(scenario, backups)
    assert observed["status"] == "conflicts" and observed["conflicts"] == [{
        "workload_id": "ra", "fallback_capsule_id": "review-backup", "other_workload_id": "wa",
        "reason": "reviewer_not_independent"}]
    assert observed["fallback_combinations"]["status"] == "conflicts"
    assert observed["fallback_combinations"]["conflicts"] == [{
        "workload_id": "wa", "fallback_capsule_id": "work-backup", "reviewer_workload_id": "ra",
        "reviewer_fallback_capsule_id": "review-backup"}]


def test_the_preview_judges_only_the_work_a_reviewer_depends_on_directly_as_the_run_does(tmp_path, monkeypatch):
    # The run compares an own-tools reviewer with the model work it depends on directly; work behind a host test
    # stage is not compared by this rule (orchestrator_fabric: the test stage is checked, then skipped).
    scenario = _scenario(tmp_path)
    _route(scenario, "model-route:named", "reviewer", _work, model="named-model")
    _create_route_bound_capsule(scenario.fabric, capsule_id="backup", capsule_kind="worker",
                                model_route_ref="model-route:named")
    _own_tools_reviewer(scenario, monkeypatch)
    wa = next(spec for spec in scenario.workloads if spec["workload_id"] == "wa")
    ra = next(spec for spec in scenario.workloads if spec["workload_id"] == "ra")
    stage = {**wa, "workload_id": "ta", "depends_on": ["wa"], "test_command": {}}
    preview = scenario.controller.failure_recovery._preview_backup_independence
    behind = preview([wa, stage, {**ra, "depends_on": ["ta"]}], {"wa": ["backup"]})
    assert behind["status"] == "compatible_with_current_assignments" and not behind["conflicts"]
    direct = preview([wa, stage, {**ra, "depends_on": ["wa", "ta"]}], {"wa": ["backup"]})
    assert direct["status"] == "conflicts" and direct["conflicts"][0]["reason"] == "reviewer_not_independent"
