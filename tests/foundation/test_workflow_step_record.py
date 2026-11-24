"""Source307a (item 5 catch-all, part a): each workflow step attempt is recorded as it ends, in its own table of the
call record, and a step allowance per route comes back from 30 samples (p90 x 1.25). A stopped step counts at its
seconds; a fast failure doesn't. A new workflow records whether its time limit was set (a ceiling) or is the
catch-all's start value; an older workflow keeps its saved value as a ceiling. Nothing here changes a deadline."""
from __future__ import annotations

import sqlite3

import pytest

from agent_rocko import model_call_record as record
from agent_rocko.model_call_record import MIN_SAMPLES, CallRecord, step_allowance
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.orchestration_workflow import catch_all_of
from .test_orchestration_workflow import _Scenario


@pytest.fixture
def kept(tmp_path, monkeypatch):
    value = CallRecord(tmp_path / "model-call-record.sqlite3")
    monkeypatch.setattr(record, "_record", value)
    return value


def _step(key, seconds, outcome="completed", censored=False, model="m"):
    record.note_step(step_key=key, route="deepseek", model=model, role="worker", kind="model", outcome=outcome,
                     censored=censored, seconds=seconds)


def test_the_allowance_comes_from_thirty_steps_and_counts_stopped_steps_but_not_fast_failures(kept):
    for index in range(MIN_SAMPLES - 2):
        _step(f"op/w/{index}", 10.0)
    _step("op/parent/1", 10.0, outcome="waiting_children")  # a nested parent's own model time is a sample
    _step("op/fast/1", 0.2, outcome="failed:RuntimeError")  # a fast failure is not a sample
    assert kept.flush()
    assert record.learned_step_allowance(route="deepseek", model="m", role="worker", kind="model") is None
    _step("op/w/0", 999.0)  # the same attempt again (a replay) is not a second sample
    _step("op/stopped/1", 400.0, outcome="failed:workflow_deadline", censored=True)
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        assert db.execute("SELECT seconds FROM step WHERE step_key = 'op/w/0'").fetchall() == [(10.0,)]
    # 30 samples: 29 at 10 s and the stopped one at 400 s; the 27th of 30 is 10 s.
    assert record.learned_step_allowance(route="deepseek", model="m", role="worker", kind="model") == 12.5
    for index in range(4):
        _step(f"op/stopped/{index + 2}", 400.0, outcome="cancelled", censored=True)
    assert kept.flush()
    # Now 5 of 34 took at least 400 s, so the 31st is one of them.
    assert record.learned_step_allowance(route="deepseek", model="m", role="worker", kind="model") == 500.0
    # Another model, role or kind learns nothing from these.
    assert record.learned_step_allowance(route="deepseek", model="other", role="worker", kind="model") is None
    assert record.learned_step_allowance(route="deepseek", model="m", role="reviewer", kind="model") is None
    assert step_allowance([float(n) for n in range(1, 31)]) == 27 * 1.25


def test_a_record_made_before_steps_were_kept_gets_their_table(kept, monkeypatch):
    _step("op/w/1", 5.0)
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        db.execute("DROP TABLE step")
        db.execute("PRAGMA user_version=1")
    again = CallRecord(kept.path)
    monkeypatch.setattr(record, "_record", again)
    _step("op/w/2", 6.0)
    assert again.flush()
    with sqlite3.connect(kept.path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
        assert db.execute("SELECT step_key, seconds FROM step").fetchall() == [("op/w/2", 6.0)]


def test_each_step_of_a_real_workflow_run_is_recorded_with_the_route_it_ran_on(kept, tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    outcome = scenario.run()
    assert outcome["status"] == "accepted", outcome["reason"]
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        rows = db.execute("SELECT step_key, route, model, role, kind, outcome, censored FROM step ORDER BY step_key")
        rows = rows.fetchall()
    assert [(key.split("/", 1)[1], *rest) for key, *rest in rows] == [
        ("ra/1", "resolved.reviewer", "resolved-reviewer-model", "reviewer", "model", "completed", 0),
        ("rb/1", "resolved.reviewer", "resolved-reviewer-model", "reviewer", "model", "completed", 0),
        ("wa/1", "resolved.worker", "resolved-worker-model", "worker", "model", "completed", 0),
        ("wb/1", "resolved.worker", "resolved-worker-model", "worker", "model", "completed", 0)]


def test_a_given_limit_is_a_ceiling_the_default_is_a_start_value_and_an_old_workflow_keeps_its_ceiling(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    created = scenario.create()
    assert created["catch_all"] == {"ends_at_ns": None, "seconds": 1800, "basis": "start"}
    assert scenario.create() == created  # the exact create replays
    outcome = scenario.run()
    assert outcome["catch_all"]["basis"] == "start"
    first = scenario.controller._journal(scenario.workflow_id).snapshot()["rounds"][0]
    grown = max(1800, first["catch_all"]["extension_s"])  # Source307b: the start value is a floor
    assert outcome["catch_all"]["ends_at_ns"] == first["created_at_ns"] + grown * 10**9

    given = _Scenario(tmp_path / "given", mode="approved")
    assert given.create(deadline_seconds=1800)["catch_all"]["basis"] == "set"
    assert given.create(deadline_seconds=1800)["catch_all"]["basis"] == "set"

    old = {"config": {"policy": {"deadline_seconds": 900}}, "rounds": []}  # saved before the mark existed
    assert catch_all_of(old) == {"ends_at_ns": None, "seconds": 900, "basis": "set"}


def test_how_a_step_ended_decides_its_row(kept):
    from types import SimpleNamespace

    from agent_rocko.orchestrator_fabric import _record_step

    class WorkflowCancelled(Exception):
        pass

    worker = {"workload_id": "w", "role": "worker", "routing_phase": "operation.repository-analysis.worker"}
    route = ("deepseek", "m", None)
    failed = lambda reason: SimpleNamespace(status="failed", failure_reason=reason)  # noqa: E731
    _record_step("op", worker, 1, route, 50.0, failed("model_call_timeout"), None)
    _record_step("op", worker, 2, route, 0.5, failed("invalid_response"), None)
    _record_step("op", worker, 3, route, 70.0, None, WorkflowCancelled())
    _record_step("op", worker, 4, route, 9.0, SimpleNamespace(status="waiting_children"), None)  # its own time
    _record_step("op", worker, 6, route, 80.0, None, ModelProviderError("workflow_timeout", "deadline reached"))
    _record_step("op", worker, 5, None, 0.1, None, RuntimeError())  # failed before a route was chosen
    _record_step("op", {**worker, "workload_id": "t", "test_command": ["pytest"]}, 1, route, 30.0,
                 SimpleNamespace(status="completed"), None)
    _record_step("op", {**worker, "workload_id": "o"}, 1, ("grok", "g", "own"), 300.0,
                 SimpleNamespace(status="completed"), None)
    _record_step("op", {**worker, "workload_id": "r", "routing_phase": "operation.public-research.worker"}, 1, route,
                 20.0, SimpleNamespace(status="completed"), None)
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        rows = db.execute("SELECT step_key, role, kind, outcome, censored FROM step ORDER BY step_key").fetchall()
    assert rows == [("op/o/1", "worker", "own_tools", "completed", 0),
                    ("op/r/1", "research", "model", "completed", 0),
                    ("op/t/1", "test", "host_test", "completed", 0),
                    ("op/w/1", "worker", "model", "failed:model_call_timeout", 1),
                    ("op/w/2", "worker", "model", "failed:invalid_response", 0),
                    ("op/w/3", "worker", "model", "cancelled", 1),
                    ("op/w/4", "worker", "model", "waiting_children", 0),
                    ("op/w/6", "worker", "model", "failed:workflow_timeout", 1)]


def test_the_step_table_keeps_its_newest_rows_by_count_not_by_id_span(kept, monkeypatch):
    monkeypatch.setattr(record, "MAX_STEP_ROWS", 3)
    monkeypatch.setattr(record, "MAX_STEP_ROWS_PER_KEY", 1)
    record.note_step(step_key="quiet/1", route="quiet", model="q", role="worker", kind="model", outcome="completed",
                     censored=False, seconds=5.0)
    for index in range(5):  # each busy row trims the one before it, leaving id gaps
        _step(f"busy/{index}", 1.0)
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        assert db.execute("SELECT step_key FROM step ORDER BY id").fetchall() == [("quiet/1",), ("busy/4",)]


def test_a_host_test_attempt_is_recorded(kept, tmp_path, monkeypatch):
    from .test_workflow_host_test_stage import _clear, _fast_env
    env = _fast_env(tmp_path, monkeypatch)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'accepted', result
    _clear(env.broker)
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        rows = db.execute("SELECT route, role, kind, outcome FROM step WHERE kind = 'host_test'").fetchall()
    assert rows and all(row[:3] == ("host", "test", "host_test") for row in rows), rows


def test_campaign_versions_repeat_children_and_revisions_carry_the_real_flag(tmp_path, monkeypatch):
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from agent_rocko.workflow_revisions import revision_draft
    from .test_orchestration_workflow_runtime import _accepted, _clear
    from .test_workflow_campaigns import _create
    from .test_workflow_repetitions import create as create_series
    from .test_workflow_revisions import source

    def basis(controller, workflow_id):
        return catch_all_of(controller._journal(workflow_id).snapshot())["basis"]

    campaign = _Scenario(tmp_path / "campaign", mode="approved")
    _create(campaign)  # no limit given: normalized inside the campaign, but still the start value
    assert basis(campaign.controller, "campaign-v1") == "start"

    series = _Scenario(tmp_path / "series", mode="approved")
    runtime = BoundedWorkflowRuntime(series.controller, max_active=1)
    create_series(series, runtime, count=2)
    monkeypatch.setattr(runtime.delivery, "start", lambda: None)
    try:
        runtime.start()
        runtime.submit(series.workflow_id, "series-run")
        _accepted(runtime, series.workflow_id)
        children = runtime.repetitions.children(series.controller._journal(series.workflow_id).snapshot())
        assert len(children) == 2 and {basis(series.controller, child["workflow_id"]) for child in children} == {"start"}
        _clear(series.broker)
    finally:
        runtime.stop(timeout_seconds=10)

    revised = _Scenario(tmp_path / "revised", mode="approved")
    revised.create()
    revised.control("cancel")
    draft = revision_draft(revised.controller, revised.workflow_id)
    assert draft["catch_all"]["basis"] == "start"
    for workflow_id, policy, expected in (("same", draft["policy"], "start"), ("changed", {"deadline_seconds": 900}, "set")):
        revised.controller.create(workflow_id=workflow_id, owner_capsule_id="rocko", workloads=revised.workloads,
                                  policy={k: v for k, v in policy.items() if k in ("deadline_seconds", "max_workers")},
                                  command_id=workflow_id, revision_source=source(draft))
        assert basis(revised.controller, workflow_id) == expected
