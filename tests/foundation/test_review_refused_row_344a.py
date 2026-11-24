"""Source344a row C (shadow-auditor-1f): when run_reviewer's check refuses a review's judgment, AR's own log says so at
that point, typed: cli_job.review.refused with the stop code, which of the check's four places refused it, the count
of changed files and of those not named, the attempt and the run, with the step's IDs. Never the judgment's text, a
file name or a path. Run 16 needed the job's records folder to learn why Claude's two reviews were refused.

What is real and what is a stand-in: run_reviewer itself, its area, state, copies and the whole judgment check
(fill_review, the strict review parser, Source298's check 1), through test_cli_job_phase2's reviewer seam; the CLI job,
the candidate and the route's result are the only stand-ins. The log row is taken where it is written
(model_call_watch.record_step), so a row that is not written fails the test."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import model_call_watch
from .test_cli_job_phase2 import _judgment, _review_change, _reviewer_seam, area  # noqa: F401  (area by name)

CHANGE = [_review_change(b"print('two')\n")]
SECRET = "/home/person/.codex/auth.json sk-not-a-real-key"
WRONG = {
    "no_judgment": f"no judgment at all {SECRET}",
    "unexpected_fields": json.dumps({"verdict": "approved", "summary": f"app.py {SECRET}", "blocking_findings": [],
                                     "suggested_tasks": [], "extra": SECRET}),
    "review_contract": json.dumps({"verdict": "rejected", "summary": f"app.py {SECRET}", "blocking_findings": [
        {"workload_id": "other", "kind": "repairable", "detail": SECRET}]}),
    "files_not_named": json.dumps({"verdict": "approved", "summary": f"Checked the change. {SECRET}",
                                   "blocking_findings": []}),
}


def _rows(monkeypatch, raising=False):
    rows = []

    def record_step(event_type, *args, **kwargs):
        if raising and event_type == "cli_job.review.refused":
            raise RuntimeError("the log could not be written")
        if event_type == "cli_job.review.refused":  # (event_type, message, ids, details, outcome) as _run_row's
            rows.append({"event_type": event_type, "details": args[2], "outcome": args[3], **kwargs})

    monkeypatch.setattr(model_call_watch, "record_step", record_step)
    return rows


@pytest.mark.parametrize("rule", list(WRONG))
def test_each_refusal_is_one_typed_row_and_the_retry_is_as_before(area, monkeypatch, rule):
    rows = _rows(monkeypatch)
    review, asked = _reviewer_seam(area, monkeypatch, [WRONG[rule], _judgment("approved")], [(b"patch", CHANGE)])
    assert json.loads(review())["verdict"] == "approved"
    assert "Your previous answer could not be read: " in asked[1]["prompt"]
    refused = [row for row in rows if row["event_type"] == "cli_job.review.refused"]
    assert len(refused) == 1, rows
    row = refused[0]
    assert row["outcome"] == "refused" and row["component"] == "harness.cli-job" and row["durable"] is False
    assert {key: row["details"][key] for key in ("code", "rule", "attempt", "changed_files", "not_named", "run",
                                                 "provider")} == {
        "code": "review_contract_invalid", "rule": rule, "attempt": 1, "changed_files": 1,
        "not_named": 1 if rule == "files_not_named" else None, "run": 1, "provider": "grok"}
    assert row["details"]["job_root"].startswith("run-") and "/" not in row["details"]["job_root"]
    assert row["correlation"] == {"request_id": "r", "workload_id": "review1"}
    said = json.dumps(row)
    assert "app.py" not in said and "auth.json" not in said and "sk-not" not in said and "/home" not in said


def test_two_refusals_are_two_rows_and_the_stop_is_as_before(area, monkeypatch):
    rows = _rows(monkeypatch)
    review, _asked = _reviewer_seam(area, monkeypatch, [WRONG["files_not_named"], WRONG["no_judgment"]],
                                    [(b"patch", CHANGE)])
    with pytest.raises(fab.OwnToolsError) as stopped:
        review()
    assert stopped.value.code == "review_contract_invalid"
    assert "could not be read after one fresh retry: no JSON judgment object" in str(stopped.value)
    assert [(row["details"]["attempt"], row["details"]["rule"]) for row in rows
            if row["event_type"] == "cli_job.review.refused"] == [(1, "files_not_named"), (2, "no_judgment")]


def _one_refusal(root, monkeypatch, raising):
    """One files_not_named refusal, then an approval, in its own area: the rows, the retry prompt, the stored text."""
    rows = _rows(monkeypatch, raising=raising)
    review, asked = _reviewer_seam(root, monkeypatch, [WRONG["files_not_named"], _judgment("approved")],
                                   [(b"patch", CHANGE)])
    verdict = json.loads(review())["verdict"]
    area_dir, = (root / "state" / "cli-jobs").glob("*/*")
    runs = json.loads((area_dir / "state.json").read_text())["runs"]
    return {"rows": [row for row in rows if row["event_type"] == "cli_job.review.refused"], "verdict": verdict,
            "retry": asked[1]["prompt"], "unreadable": runs[0]["review_unreadable"], "second": runs[1]["verdict"]}


def test_the_refusal_is_unchanged_when_the_row_cannot_be_written(area, monkeypatch):
    """The same refusal twice, in two areas made alike: once with the row written, once with its writer raising.
    The retry prompt and the stored reason are equal, whole; only the row differs."""
    other = Path(str(area) + "-raising")
    shutil.copytree(area, other, symlinks=True)
    try:
        written = _one_refusal(area, monkeypatch, raising=False)
        raised = _one_refusal(other, monkeypatch, raising=True)
    finally:
        shutil.rmtree(other, ignore_errors=True)
    assert len(written["rows"]) == 1 and raised["rows"] == []
    assert raised["retry"] == written["retry"]
    assert raised["unreadable"] == written["unreadable"]
    assert raised["verdict"] == written["verdict"] == "approved" and raised["second"] == written["second"] == "approved"
    assert "does not name these changed files: app.py" in raised["retry"]
    assert raised["unreadable"].startswith("the judgment does not name these changed files: app.py")


@pytest.mark.parametrize("provider, job_root", [
    ("/home/person/.codex/auth.json", "/var/tmp/area/run-1-0a1b2c3d"),
    ("grok", "/var/tmp/area/run 1 $(rm -rf x)"),
])
def test_a_name_that_holds_a_path_or_odd_text_is_withheld_and_named(monkeypatch, provider, job_root):
    """C1: the row's provider and job folder name go through the log's own name rule: kept whole, or withheld and
    named in "withheld"; the run's three IDs as its run rows carry them."""
    rows = _rows(monkeypatch)
    run = {"run": 1, "provider": provider, "job_root": job_root, "request_id": "tool/model-tool-call-1",
           "workflow": "workflow-1", "operation": "review1"}
    fab._review_refused_row(run, fab.JudgmentRefused("no_judgment", "no JSON judgment object"), 1, 2, None)
    row, = rows
    kept_provider, kept_root = provider == "grok", job_root.endswith("0a1b2c3d")
    assert row["details"].get("provider") == ("grok" if kept_provider else None)
    assert row["details"].get("job_root") == ("run-1-0a1b2c3d" if kept_root else None)
    assert row["details"]["withheld"] == (["job_root"] if kept_provider else ["provider"])
    assert row["correlation"] == {"request_id": "tool/model-tool-call-1", "workflow_id": "workflow-1",
                                  "workload_id": "review1"}
    said = json.dumps(row["details"])
    assert "/home" not in said and "auth.json" not in said and "rm -rf" not in said and "/var" not in said


def test_a_caller_s_bad_argument_is_its_own_error_not_a_refused_judgment():
    """C2: only the review parser's own refusal is typed review_contract; worker_ids None is a TypeError, as before."""
    with pytest.raises(TypeError) as stopped:
        fab.fill_review(_judgment("approved"), plan_sha256="a" * 64, evidence_sha256=["b" * 64], worker_ids=None)
    assert not isinstance(stopped.value, fab.JudgmentRefused)


def test_the_refusals_keep_their_text_and_stay_value_errors():
    with pytest.raises(ValueError, match="no JSON judgment object at the end of the reply") as refused:
        fab.fill_review("nothing", plan_sha256="a" * 64, evidence_sha256=["b" * 64], worker_ids=["edit"])
    assert refused.value.rule == "no_judgment"
