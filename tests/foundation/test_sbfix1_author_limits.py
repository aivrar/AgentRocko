"""sbfix1 (road line 6's path): an author job that changed nothing, the caches a job's capture never takes, the
candidate limit's own words and setting, and one row per review a round counts."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko.harness_settings import defaults, normalize_settings
from agent_rocko.model_failure_steps import next_step
from agent_rocko.provider_failure_receipts import PROVIDER_FAILURE_CODES, capture_provider_failure
from agent_rocko.self_build_workspace import _EXCLUDED_PARTS
from agent_rocko.workflow_failure_recovery import failure_action
from .test_job_stop_keeps_work import POSIX
from .test_job_vouched_limit import SANDBOX
from .test_model_settings_path_guard import manager, save
from .test_way2_author_job import area as area  # noqa: F401
from .test_way2_step2_author import (FILES, LINE, _grant_check, _runs, _step, owner as owner,  # noqa: F401
                                     authority as authority)  # noqa: F401

PYC = "src/agent_rocko/__pycache__/words.cpython-312.pyc"

# --- 2: the caches (a real CLI child, the real sandbox capture) ----------------------------------------------------

CLI = r'''#!{python} -I
import json, os, sys
sys.stdin.read()
def out(**doc):
    print(json.dumps(doc), flush=True)
out(type="thread.started")
os.makedirs("src/agent_rocko/__pycache__", exist_ok=True)
open("{pyc}", "wb").write(b"\x00compiled")
os.makedirs(".pytest_cache", exist_ok=True)
open(".pytest_cache/state", "w").write("x")
if {edit}:
    open("src/agent_rocko/words.py", "w").write("WORDS = 'new words'\n")
    os.makedirs("src/agent_rocko/self_build_tests", exist_ok=True)
    open("src/agent_rocko/self_build_tests/test_words.py", "w").write("def test_w():\n    pass\n")
if {fresh}:
    open("src/agent_rocko/fresh.py", "w").write("FRESH = 1\n")
    os.makedirs("src/agent_rocko/self_build_tests", exist_ok=True)
    open("src/agent_rocko/self_build_tests/test_fresh.py", "w").write("def test_f():\n    pass\n")
out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "done"}})
'''


def _real_job(area, *, edit, hide=None, fresh=False):  # noqa: F811
    (area.root / "prog" / "bin").mkdir(parents=True)
    fake = area.root / "prog" / "bin" / "fakecli"
    fake.write_text(CLI.format(python=sys.executable, pyc=PYC, edit=edit, fresh=fresh))
    fake.chmod(0o755)
    adapter = SimpleNamespace(provider_name="codex", login_environment_name=None, process_group_recovery_supported=True,
                              reasoning_effort=None, service_tier=None, executable=str(fake), environment={},
                              route=SimpleNamespace(model="configured-default", provider_id="test.fake-cli"))
    copy = area.root / "j" / "copy"
    tree = fab.make_self_build_copy(area.assembler, copy, staging=area.root / "j" / "staging")["tree_sha256"]
    if hide:  # An ignore rule that hides a path the plan takes (as a job's own .git/info/exclude line could).
        with open(copy / ".git" / "info" / "exclude", "a", encoding="utf-8") as handle:
            handle.write(hide + "\n")
    outcome = cli_job_runner.run_cli_job(adapter, copy=copy, prompt="change the words", job_root=area.root / "j" / "job",
                                         settings=cli_job_runner.JobSettings(), cancellation=None,
                                         on_state=lambda state: None)
    run = {"records": outcome.records}
    fab._kept(run, outcome.diff)
    return copy, tree, outcome, run


@POSIX
@SANDBOX
def test_real_child_the_capture_never_takes_caches_and_counts_what_the_plan_counts(area):  # noqa: F811
    copy, tree, outcome, run = _real_job(area, edit=True)
    exclude = (copy / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert all(f"{part}/" in exclude.splitlines() for part in _EXCLUDED_PARTS if part != ".git")
    assert outcome.ok and (os.path.exists(copy / PYC)), "the job's cache is in its copy, only not taken"
    patch = Path(run["patch"]).read_bytes()
    assert b"__pycache__" not in patch and b".pytest_cache" not in patch and b"compiled" not in patch
    names = fab._changed_names(Path(outcome.records))
    rows = fab.self_build_job_plan(area.assembler, copy, Path(outcome.records), tree)
    assert run["patch_files"] == len(names) == len(rows) == 2, (run, names)
    assert run["patch_bytes"] == len(patch) and not run.get("diff_problem")


@POSIX
@SANDBOX
def test_real_child_a_job_that_made_only_caches_is_an_empty_capture(area):  # noqa: F811
    copy, tree, outcome, run = _real_job(area, edit=False)
    assert outcome.ok and os.path.exists(copy / PYC)
    assert (run["patch_files"], run["patch_bytes"], run.get("diff_problem")) == (0, 0, None)
    assert fab._nothing_written(area.assembler, copy, outcome, run, tree) is True


@POSIX
@SANDBOX
def test_real_child_work_an_ignore_rule_hid_from_the_capture_is_not_called_no_change(area):  # noqa: F811
    # Review 1: the capture is empty, but the plan's own inventory finds the change; the seal takes it.
    copy, tree, outcome, run = _real_job(area, edit=False, fresh=True, hide="src/")
    assert (run["patch_files"], run["patch_bytes"]) == (0, 0), "git saw nothing"
    assert fab._nothing_written(area.assembler, copy, outcome, run, tree) is False
    rows = fab.self_build_job_plan(area.assembler, copy, Path(outcome.records), tree)
    assert [row.path for row in rows] == ["src/agent_rocko/fresh.py", "src/agent_rocko/self_build_tests/test_fresh.py"]


def test_every_exclude_line_hides_only_paths_the_plan_never_takes():
    # Review 1: a "part/" line hides a folder of that name at any depth; the plan's path rule drops any path with
    # such a part, so no file an author may change under src/ is hidden by AR's own lines.
    from agent_rocko import self_build_workspace as workspace
    for part in sorted(_EXCLUDED_PARTS - {".git"}):
        with pytest.raises(ValueError, match="outside the self-build source policy"):
            workspace._normalized_path(f"src/agent_rocko/{part}/kept.py", "path")


# --- 1: an author job that changed nothing --------------------------------------------------------------------------

def _job(names=b"", patch=b""):
    seen = []

    def run_cli_job(adapter, *, copy, prompt, job_root, settings, cancellation, on_state, **more):
        seen.append({"copy": Path(copy)})
        records = Path(job_root) / "records"
        records.mkdir(parents=True)
        (records / "diff.patch").write_bytes(patch)
        (records / "diff.names").write_bytes(names)
        return SimpleNamespace(ok=True, code=None, records=str(records), final_text="Done.\n" + LINE,
                               diff={"patch_bytes": len(patch)}, watch={"seconds": 1.0}, copy_seconds=0.1, context={},
                               stopped_by=None, message=None, provider="codex", returncode=0, steps=[])
    return run_cli_job, seen


@POSIX
def test_an_author_job_that_changed_nothing_ends_not_ok_with_its_code_and_another_login_may_take_it(
        owner, tmp_path, monkeypatch):  # noqa: F811
    rows = []
    monkeypatch.setattr(fab, "_run_row", lambda event, message, run, status: rows.append((event, dict(run), status)))
    job, seen = _job()
    error, asked, area, _ = _step(owner, tmp_path, monkeypatch, job=job)
    assert isinstance(error, fab.OwnToolsError) and error.code == fab.AUTHOR_NO_CHANGE == "author_no_change"
    assert asked == [], "nothing is sealed, so no grant is asked"
    run, = _runs(area)
    assert (run["ok"], run["code"], run["ended"]) == (False, "author_no_change", True)
    assert [(event, status, row["ok"], row["code"]) for event, row, status in rows] == [
        ("cli_job.run.started", "started", False, None), ("cli_job.run.ended", "failed", False, "author_no_change")]
    assert fab.stop_said(run)["reason"] == str(error) == (
        "The self-build author's work was not taken: its job changed no file of AR's source under src/, so there was "
        "nothing to seal; another login may take the step")
    assert "author_no_change" in PROVIDER_FAILURE_CODES and next_step("author_no_change") == "fallback"
    assert failure_action(capture_provider_failure(error)) == "fallback", "the backup order, not a stop"
    assert not os.path.lexists(seen[0]["copy"])


@POSIX
def test_a_failed_capture_is_the_capture_s_own_failure_not_no_change(owner, tmp_path, monkeypatch):  # noqa: F811
    # Review 2: an empty patch file stands, but this run's capture failed (patch_older_than_failure).
    def job(adapter, *, copy, prompt, job_root, settings, cancellation, on_state, **more):
        records = Path(job_root) / "records"
        records.mkdir(parents=True)
        (records / "diff.patch").write_bytes(b"")
        return SimpleNamespace(ok=True, code=None, records=str(records), final_text="Done.\n" + LINE,
                               diff={"error": "diff_failed", "detail": "the step that reads the job's changes failed"},
                               watch={"seconds": 1.0}, copy_seconds=0.1, context={}, stopped_by=None, message=None,
                               provider="codex", returncode=0, steps=[])
    error, asked, area, _ = _step(owner, tmp_path, monkeypatch, job=job)
    assert error.code == "cli_job_capture_failed" and asked == []
    run, = _runs(area)
    assert run["code"] == "cli_job_capture_failed" and run["patch_older_than_failure"]
    assert failure_action(capture_provider_failure(error)) == "fallback"


@POSIX
def test_a_patch_of_only_never_taken_files_is_refused_with_the_same_code_and_its_own_row(
        owner, tmp_path, monkeypatch):  # noqa: F811
    rows = []
    monkeypatch.setattr(fab, "_run_row", lambda event, message, run, status: rows.append((event, dict(run), status)))
    job, _ = _job(names=b"A\0" + PYC.encode() + b"\0", patch=b"stand-in patch\n")
    error, asked, area, _ = _step(owner, tmp_path, monkeypatch, job=job)
    assert error.code == "author_no_change" and asked == []
    run, = _runs(area)
    assert (run["ok"], run["code"]) == (False, "author_no_change")
    assert [(event, status) for event, _, status in rows] == [
        ("cli_job.run.started", "started"), ("cli_job.run.ended", "completed"), ("cli_job.run.refused", "failed")]
    assert rows[-1][1]["code"] == "author_no_change"
    assert "changed no file of AR's source" in run["self_build_refused"]


@POSIX
def test_a_refused_author_s_code_is_in_its_own_row(owner, tmp_path, monkeypatch):  # noqa: F811
    from .test_way2_step2_author import _stand_in_job, VALUE
    rows = []
    monkeypatch.setattr(fab, "_run_row", lambda event, message, run, status: rows.append((event, dict(run), status)))
    job, _ = _stand_in_job(files={"src/agent_rocko/value.py": VALUE})
    error, _, _, _ = _step(owner, tmp_path, monkeypatch, job=job)
    assert error.code == "self_build_job_refused"
    assert [(event, run["code"], status) for event, run, status in rows][-1] == (
        "cli_job.run.refused", "self_build_job_refused", "failed")


# --- 3: the candidate limit -----------------------------------------------------------------------------------------

def _limit_refusal(invocation):
    raise PermissionError("isolated-build candidate limit reached")


def test_the_limit_has_its_own_code_its_setting_s_name_and_the_number(monkeypatch, tmp_path):
    fabric, job_context, _ = _grant_check(monkeypatch, _limit_refusal)
    fabric.state_root = tmp_path / "state"
    with pytest.raises(fab.OwnToolsError) as refused:
        fab.build_grant(fabric, job_context, "author", {"action": "prepare_saved"})
    assert refused.value.code == "candidate_limit_reached"
    words = str(refused.value)
    assert words.endswith('The setting "Self-build candidates per request" sets it for new requests')
    assert not any(ch.isdigit() for ch in words), "no number: the request's own count can't be read here"
    assert refused.value.detail == "isolated-build candidate limit reached"
    assert "candidate_limit_reached" in PROVIDER_FAILURE_CODES and next_step("candidate_limit_reached") is None
    assert failure_action(capture_provider_failure(refused.value)) is None, "every route would be refused alike"
    m = manager(fabric.state_root)
    save(m, {**defaults(), "self_build_candidate_limit": 5}, m.harness_settings.snapshot()["revision"], "five",
         model=True)
    with pytest.raises(fab.OwnToolsError) as again:
        fab.build_grant(fabric, job_context, "author", {"action": "prepare_saved"})
    assert str(again.value) == words, "a changed setting is not said as this request's number"


def test_another_refusal_keeps_its_old_words_and_code(monkeypatch):
    def refuse(invocation):
        raise PermissionError("task build grant expired")
    fabric, job_context, _ = _grant_check(monkeypatch, refuse)
    with pytest.raises(fab.OwnToolsError, match="refused prepare_saved$") as refused:
        fab.build_grant(fabric, job_context, "author", {"action": "prepare_saved"})
    assert refused.value.code == "self_build_job_refused"


@pytest.mark.parametrize("value,ok", [(1, True), (8, True), (3, True), (0, False), (9, False), ("3", False)])
def test_the_setting_is_one_to_eight(value, ok):
    if ok:
        assert normalize_settings({**defaults(), "self_build_candidate_limit": value})[
            "self_build_candidate_limit"] == value
    else:
        with pytest.raises(ValueError, match="Self-build candidates per request"):
            normalize_settings({**defaults(), "self_build_candidate_limit": value})


def test_the_setting_is_ordinary_and_on_the_page(tmp_path):
    m = manager(tmp_path)
    by_model = save(m, {**defaults(), "self_build_candidate_limit": 2}, m.harness_settings.snapshot()["revision"],
                    "model-two", model=True)
    assert by_model["saved"]["settings"]["self_build_candidate_limit"] == 2
    assert fab.candidate_limit(tmp_path) == 2
    by_page = save(m, {**defaults()}, by_model["saved"]["revision"], "page-blank")
    assert "self_build_candidate_limit" not in by_page["saved"]["settings"]
    assert fab.candidate_limit(tmp_path) == 3 and fab.candidate_limit(None) == 3
    page = (Path(fab.__file__).with_name("ui") / "endpoint-settings.js").read_text(encoding="utf-8")
    assert '"Self-build candidates per request"' in page
    assert "harnessDraft.self_build_candidate_limit = Number(value)" in page
    assert 'candidateCount.min = "1"; candidateCount.max = "8"' in page


def test_the_repeat_guard_names_the_limit():
    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
    blocked = {"status": "blocked"}
    signature = ("candidate_limit_reached:wa", ("executor_error:candidate_limit_reached",), 0)
    me = SimpleNamespace(_finished_in_request=lambda continuation: [blocked] * 3,
                         _failure_signature=lambda snapshot: signature)
    with pytest.raises(ValueError) as stopped:
        OrchestrationWorkflowController._refuse_repeated_failure(me, {})
    assert str(stopped.value).startswith("repeated_failure:")
    assert "self-build candidate limit was used up" in str(stopped.value)
    assert '"Self-build candidates per request"' in str(stopped.value)
    other = ("workload_execution_failed:wa", ("executor_error:timeout",), 0)
    me._failure_signature = lambda snapshot: other
    with pytest.raises(ValueError) as stopped:
        OrchestrationWorkflowController._refuse_repeated_failure(me, {})
    assert "candidate limit" not in str(stopped.value)


# --- 4: one row per review ------------------------------------------------------------------------------------------

def test_a_round_s_review_leaves_its_verdict_count_and_hashes_never_its_words(tmp_path, monkeypatch):
    from .test_invalid_review_fallback import setup
    from .test_orchestration_workflow_runtime import _clear
    scenario, _ = setup(tmp_path, monkeypatch, reject=True, rounds=0)
    emitted, original = [], scenario.fabric._emit

    def emit(**values):
        emitted.append(values)
        return original(**values)
    monkeypatch.setattr(scenario.fabric, "_emit", emit)
    result = scenario.run()
    assert result["status"] == "blocked" and result["reason"] == "repair_budget_exhausted"
    row, = [values for values in emitted if values["event_type"] == "workflow.review.recorded"]
    details = row["details"]
    assert (details["round_index"], details["reviewer"], details["verdict"], details["blocking_count"]) == (
        0, "ra", "rejected", 1)
    assert details["findings"] == [{"workload_id": "wa",
                                    "sha16": hashlib.sha256(b"Content defect.").hexdigest()[:16]}]
    assert "Content defect" not in json.dumps(row), "never the words"
    assert details["workflow_id"] == scenario.workflow_id
    _clear(scenario.broker)


def test_a_resumed_walk_writes_no_second_row_even_in_a_new_process(tmp_path, monkeypatch):
    from .test_invalid_review_fallback import setup
    from .test_orchestration_workflow_runtime import _clear
    from agent_rocko.harness_event_store import HarnessEventStore
    from agent_rocko.workflow_delivery_journal import WorkflowDeliveryJournal
    from .test_model_harness_runtime import _session
    scenario, _ = setup(tmp_path, monkeypatch, reject=True, rounds=0)
    # The runtime gives its controller this journal (orchestration_workflow_runtime); this scenario has none.
    scenario.controller.delivery_journal = WorkflowDeliveryJournal(HarnessEventStore(tmp_path / "journal.sqlite3"),
                                                                   _session())
    emitted, original = [], scenario.fabric._emit
    monkeypatch.setattr(scenario.fabric, "_emit", lambda **values: (emitted.append(values), original(**values))[1])
    assert scenario.run()["status"] == "blocked"
    assert scenario.run()["status"] == "blocked", "the same process walks the saved round again"
    scenario.controller.__dict__.pop("_reviews_recorded", None)  # As a new process: only the journal remembers.
    assert scenario.run()["status"] == "blocked"
    scenario.controller._record_reviews(scenario.workflow_id, 0, {"ra": {"verdict": "rejected",
                                                                         "blocking_findings": []}})
    assert len([v for v in emitted if v["event_type"] == "workflow.review.recorded"]) == 1
    _clear(scenario.broker)


def test_a_voided_review_leaves_no_row(tmp_path, monkeypatch):
    import agent_rocko.orchestration_workflow as workflow
    from .test_invalid_review_fallback import setup
    from .test_orchestration_workflow_runtime import _clear
    scenario, _ = setup(tmp_path, monkeypatch, reject=True, rounds=0)
    real = workflow.hold_checks
    monkeypatch.setattr(workflow, "hold_checks", lambda *args: (lambda r: (r[0], r[1], {"ra"}))(real(*args)))
    passed, rows, original = [], [], scenario.controller._record_reviews
    monkeypatch.setattr(scenario.controller, "_record_reviews", lambda wf, index, reviews: (
        passed.append((index, sorted(reviews))), original(wf, index, reviews))[1])
    monkeypatch.setattr(workflow, "_review_rows", lambda fabric, wf, index, reviews: rows.append(dict(reviews)))
    scenario.run()
    assert passed == [(0, [])] and rows == [], (passed, rows)
    _clear(scenario.broker)


def test_reviews_kept_through_a_recovery_round_take_the_same_path(tmp_path, monkeypatch):
    from .test_invalid_review_fallback import setup
    from .test_orchestration_workflow_runtime import _clear
    scenario, _ = setup(tmp_path, monkeypatch)  # Round 0's review is malformed; recovery gives round 1 a backup.
    calls, original = [], scenario.controller._record_reviews
    monkeypatch.setattr(scenario.controller, "_record_reviews", lambda wf, index, reviews: (
        calls.append((index, sorted(reviews))), original(wf, index, reviews))[1])
    assert scenario.run()["status"] == "accepted"
    assert calls[0] == (0, []), "the recovery round's kept reviews (none here) pass the same path"
    assert calls[-1] == (1, ["ra"])
    _clear(scenario.broker)


def test_a_review_row_can_never_fail_a_round():
    def emit(**values):
        raise OSError("log gone")
    from agent_rocko.orchestration_workflow import _review_rows
    _review_rows(SimpleNamespace(_emit=emit), "wf", 0, {"ra": {"verdict": "approved", "blocking_findings": []}})


# --- 3: a Full auto request reads the setting when it starts -------------------------------------------------------

from .test_task_build_authorization import task as task, FULL_AUTO, _send  # noqa: E402,F401


def _five(scenario):
    from agent_rocko.harness_settings import HarnessSettingsStore
    store = HarnessSettingsStore(scenario.fabric.state_root)
    store.save({**defaults(), "self_build_candidate_limit": 5}, expected_revision=store.snapshot()["revision"],
               command_id="five", actor_id="test")


def test_a_full_auto_request_takes_the_setting_s_count(task, monkeypatch):  # noqa: F811
    result, _, options = _send(task, monkeypatch, {"execution_policy": FULL_AUTO}, patch=_five)
    assert result.status == 409 and options == [{"max_candidates": 5, "full_auto": True}]


# --- 1, through the whole author step with a real CLI child ---------------------------------------------------------

ONLY_CACHE_CLI = r'''#!{python} -I
import json, os, sys
sys.stdin.read()
def out(**doc):
    print(json.dumps(doc), flush=True)
out(type="thread.started")
os.makedirs("src/agent_rocko/__pycache__", exist_ok=True)
open("src/agent_rocko/__pycache__/value.cpython-312.pyc", "wb").write(b"compiled")
out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": 'Nothing to change.\n{line}'}})
'''


@POSIX
@SANDBOX
def test_real_child_an_author_step_whose_job_made_only_caches_ends_author_no_change(owner, monkeypatch):  # noqa: F811
    import shutil
    import uuid
    from .test_way2_step2_author import _cli, _step_context, SCOPE
    root = Path("/var/tmp/aw4") / uuid.uuid4().hex[:6]  # Short: the job's proxy socket must fit Linux's limit.
    rows = []
    try:
        (root / "bin").mkdir(parents=True)
        fake = root / "bin" / "fakecli"
        fake.write_text(ONLY_CACHE_CLI.format(python=sys.executable, line=LINE))
        fake.chmod(0o755)
        adapter = SimpleNamespace(provider_name="codex", login_environment_name=None,
                                  process_group_recovery_supported=True, reasoning_effort=None, service_tier=None,
                                  executable=str(fake), environment={},
                                  route=SimpleNamespace(model="configured-default", provider_id="test.fake-cli"))
        cli = _cli(root / "s")
        cli.adapter = adapter
        cli.run_job = lambda job, cancellation=None: job(adapter, cancellation)
        monkeypatch.setattr(fab, "cli_route_executor", lambda executor: executor)
        monkeypatch.setattr(fab, "_job_settings", lambda cli: cli_job_runner.JobSettings())
        asked = []
        monkeypatch.setattr(fab, "build_grant", lambda *args: asked.append(args))
        monkeypatch.setattr(fab, "_run_row", lambda event, message, run, status: rows.append((event, dict(run),
                                                                                              status)))
        job_context = (_step_context(SCOPE["request_operation_id"], SCOPE["request_workload_id"]), object())
        spec = {"workload_id": SCOPE["request_workload_id"]}
        with pytest.raises(fab.OwnToolsError) as stopped:
            fab.run_self_build_author(SimpleNamespace(self_build=owner[0], implementation_graph=None),
                                      executor=cli, capsule_id="author",
                                      spec=spec,
                                      request=SimpleNamespace(request_id="req-real"), prompt="Change nothing.",
                                      job_context=job_context)
        assert stopped.value.code == "author_no_change" and asked == []
        area = fab._area(cli, fab._self_build_area_key(job_context, capsule_id="author", spec=spec),
                         "workload-" + SCOPE["request_workload_id"])
        run, = _runs(area)
        assert (run["ok"], run["code"], run["patch_files"], run["ended"]) == (False, "author_no_change", 0, True)
        assert [(event, status, row["code"]) for event, row, status in rows] == [
            ("cli_job.run.started", "started", None), ("cli_job.run.ended", "failed", "author_no_change")]
        assert not os.path.lexists(run["copy"])
    finally:
        shutil.rmtree(root, ignore_errors=True)
