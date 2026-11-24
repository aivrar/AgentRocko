"""A full update history must never stop an update, in the app or from AR's own tool."""
import time

import pytest

from agent_rocko.runtime_update_jobs import MAX_JOBS, RuntimeUpdateJobs


class Work:
    def run_selected(self, components, cancellation, **options):
        return {"components": [{"component_id": value, "update_phase": "updated"} for value in components]}


def finish(jobs, job_id):
    deadline = time.monotonic() + 5
    while jobs.status(job_id)["active"] and time.monotonic() < deadline:
        time.sleep(.01)
    return jobs.status(job_id)


def fill(jobs, count):
    rows = []
    for number in range(count):
        row = jobs.submit("cli_update", owner_id="user", operation_id=f"fill-{number}", component_ids=["cli.grok"], confirmed=True)
        rows.append(finish(jobs, row["job_id"]))
    return rows


def test_the_oldest_finished_record_makes_room(tmp_path):
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=Work())
    try:
        rows = fill(jobs, MAX_JOBS)
        assert len(jobs.list()["jobs"]) == MAX_JOBS
        extra = jobs.submit("cli_update", owner_id="capsule/rocko", operation_id="extra", component_ids=["cli.grok"], confirmed=True)
        assert finish(jobs, extra["job_id"])["state"] == "completed"
        kept = {row["job_id"] for row in jobs.list()["jobs"]}
        assert len(kept) == MAX_JOBS
        assert rows[0]["job_id"] not in kept and extra["job_id"] in kept
        assert rows[1]["job_id"] in kept
    finally:
        jobs.stop()


def test_deferred_records_are_kept_because_they_hold_a_review(tmp_path):
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=Work())
    try:
        rows = fill(jobs, MAX_JOBS)
        with jobs._lock:
            jobs._update(rows[0]["job_id"], state="deferred", message="Review waiting.")
        extra = jobs.submit("cli_update", owner_id="user", operation_id="extra", component_ids=["cli.grok"], confirmed=True)
        finish(jobs, extra["job_id"])
        kept = {row["job_id"] for row in jobs.list()["jobs"]}
        assert rows[0]["job_id"] in kept and rows[1]["job_id"] not in kept
    finally:
        jobs.stop()


def test_a_record_that_cannot_go_is_skipped_for_the_next_oldest(tmp_path, monkeypatch):
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=Work())
    try:
        rows = fill(jobs, MAX_JOBS)
        real = jobs.remove

        def remove(job_id, *, owner_id, revision, **options):
            if job_id == rows[0]["job_id"]:
                raise RuntimeError("still in use")
            return real(job_id, owner_id=owner_id, revision=revision, **options)

        monkeypatch.setattr(jobs, "remove", remove)
        extra = jobs.submit("cli_update", owner_id="user", operation_id="extra", component_ids=["cli.grok"], confirmed=True)
        finish(jobs, extra["job_id"])
        kept = {row["job_id"] for row in jobs.list()["jobs"]}
        assert rows[0]["job_id"] in kept and rows[1]["job_id"] not in kept
    finally:
        jobs.stop()


def test_when_nothing_can_go_it_says_so(tmp_path):
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=Work())
    try:
        rows = fill(jobs, MAX_JOBS)
        with jobs._lock:
            for row in rows:
                jobs._update(row["job_id"], state="deferred", message="Review waiting.")
        with pytest.raises(ValueError, match="still needed"):
            jobs.submit("cli_update", owner_id="user", operation_id="extra", component_ids=["cli.grok"], confirmed=True)
    finally:
        jobs.stop()


def make_native(jobs, job_id):
    with jobs._lock:
        jobs._update(job_id, request={"action": "native_install", "component_ids": []})


def test_native_records_stay_for_the_user(tmp_path):
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=Work())
    try:
        rows = fill(jobs, MAX_JOBS)
        make_native(jobs, rows[0]["job_id"])
        extra = jobs.submit("cli_update", owner_id="user", operation_id="extra", component_ids=["cli.grok"], confirmed=True)
        finish(jobs, extra["job_id"])
        kept = {row["job_id"] for row in jobs.list()["jobs"]}
        assert rows[0]["job_id"] in kept and rows[1]["job_id"] not in kept
    finally:
        jobs.stop()


def test_only_native_records_left_says_so(tmp_path):
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=Work())
    try:
        rows = fill(jobs, MAX_JOBS)
        for row in rows:
            make_native(jobs, row["job_id"])
        with pytest.raises(ValueError, match="still needed"):
            jobs.submit("cli_update", owner_id="user", operation_id="extra", component_ids=["cli.grok"], confirmed=True)
        assert len(jobs.list()["jobs"]) == MAX_JOBS
    finally:
        jobs.stop()


def test_making_room_runs_no_cache_cleanup_but_a_person_removing_still_does(tmp_path, monkeypatch):
    cleaned = []
    monkeypatch.setattr("agent_rocko.optional_preparation_retention.collect_uninstalled", lambda *_: cleaned.append(1))
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=Work())
    jobs.latest_releases = object()
    try:
        fill(jobs, MAX_JOBS)
        extra = jobs.submit("cli_update", owner_id="user", operation_id="extra", component_ids=["cli.grok"], confirmed=True)
        finish(jobs, extra["job_id"])
        assert cleaned == []
        row = jobs.list()["jobs"][0]
        jobs.remove(row["job_id"], owner_id="user", revision=row["revision"])
        assert cleaned == [1]
    finally:
        jobs.stop()
