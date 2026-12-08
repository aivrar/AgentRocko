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
        # CLI25: a native record always holds its reviewed bundle; one without it is unreadable and skipped.
        jobs._update(job_id, request={"action": "native_install", "component_ids": [],
                                      "reviewed_bundle": {"schema_version": 3}})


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


def test_start_closes_each_interrupted_record_on_its_own_and_leaves_a_bad_one_as_saved(tmp_path, monkeypatch):
    import sqlite3
    from types import SimpleNamespace

    from agent_rocko import log_failure_note
    from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentIntegrityError
    from agent_rocko.runtime_update_jobs import SCHEMA

    monkeypatch.setattr(log_failure_note, "_places", {})
    monkeypatch.setattr(log_failure_note, "_codes", {})
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    documents = {"runtime-update-a": {"state": "running"}, "runtime-update-b": {"message": "no state"},
                 "runtime-update-c": {"state": "running"}, "runtime-update-d": {"state": "queued"},
                 "runtime-update-e": {"state": "completed"}}
    for job_id, document in documents.items():
        store.create(job_id, document, document_schema=SCHEMA, document_schema_version=1, command_id="create-" + job_id)
    with sqlite3.connect(tmp_path / "jobs.sqlite3") as connection:
        connection.execute("UPDATE job_documents SET current_sha256=? WHERE document_id=?", ("0" * 64, "runtime-update-c"))
    connection.close()
    update = RuntimeUpdateJobs._update

    def failing_update(self, job_id, **changes):
        if job_id == "runtime-update-d":
            raise OSError("simulated store write failure")
        return update(self, job_id, **changes)

    monkeypatch.setattr(RuntimeUpdateJobs, "_update", failing_update)
    rows = []
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=Work(),
                             operation_log=SimpleNamespace(emit=lambda **row: rows.append(row)))
    try:
        assert jobs.store.load("runtime-update-a").document["state"] == "interrupted"
        assert jobs.store.load("runtime-update-b").document["state"] == "interrupted"
        assert jobs.store.load("runtime-update-d").document == {"state": "queued"}
        assert jobs.store.load("runtime-update-e").document == {"state": "completed"}
        with pytest.raises(JobDocumentIntegrityError):
            jobs.store.load("runtime-update-c")
        assert [row["details"]["failure"]["code"] for row in rows] == [
            "job_document.saved_record_damaged", "components.runtime_update.restart_record_skipped"]
    finally:
        assert jobs.stop() == {"stopped": True, "active_updates": 0}  # The damaged record does not break it.
