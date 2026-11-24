"""storage-engine piece 4: the working copies of ended CLI jobs (cli-job-copies), the owner-state readers of creator
productions and speech batches, and the job area lock the cleanup shares with the CLI job fabric.

Each test makes its own state root under the test's temp folder. Removal goes through directory handles
(cleanup.FD_REMOVAL), so the tests that remove folders run on Linux only; Windows checks the refusal instead."""
import json
import os
import threading
import time
from pathlib import Path

import pytest

from agent_rocko import storage_cleanup as cleanup
from agent_rocko.cli_job_fabric import CAPTURE_RECORD, _area_lock, _token

DAY = 86_400 * 1_000_000_000
linux_removal = pytest.mark.skipif(not cleanup.FD_REMOVAL, reason="folder removal needs directory-handle calls (Linux)")


def _root(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    return root


def _plan(root, limits=None, **options):
    return cleanup.plan(root, [cleanup.JOB_COPIES], limits, mountinfo=root.parent / "no-mountinfo", **options)


def _apply(root, value, **options):
    return cleanup.apply(root, value, value["review_sha256"], mountinfo=root.parent / "no-mountinfo", **options)


def _folder(path, size=1000):
    path.mkdir(parents=True)
    (path / "file.txt").write_text("x" * size)
    return path


def _area(root, experiment="exp-1", step="worker"):
    return root / "cli-jobs" / _token(experiment) / _token(step)


def _row(area, number, kind="copy", *, role="worker", ended=True, ended_days=40, ok=True, **more):
    """A run row as cli_job_fabric writes it. A worker's default: finished, its work collected into the project."""
    name = f"{kind}-{number}-{number:08x}"
    job_root = area / f"run-{number}-{number:08x}"
    row = {"run": number, "role": role, "copy": str(area / name), "job_root": str(job_root),
           "records": str(job_root / "records"), "ok": ok, "ended": ended}
    if role == "worker":
        row["work_in_project"] = True
    if ended:
        row["ended_at_ns"] = time.time_ns() - ended_days * DAY
    row.update(more)
    return row


def _saved_patch(area, number, size=5, **more):
    """What cli_job_fabric._kept writes for a run whose whole patch is in its records."""
    patch = area / f"run-{number}-{number:08x}" / "records" / "diff.patch"
    return {"patch": str(patch), "patch_bytes": size, "patch_older_than_failure": None, "diff_problem": None,
            "patch_files": 1 if size else 0, **more}


NOT_COLLECTED = {"ok": False, "work_in_project": False}
REMOVABLE = ("copy-1-00000001", "copy-11-0000000b", "copy-14-0000000e", "copy-17-00000011", "copy-3-00000003",
             "copy-7-00000007", "review-4-00000004")


def _job_area(root):
    """One area with a row for each owner rule; every named copy and each run's records are on disk."""
    area = _area(root)
    rows = [
        _row(area, 1),                                                        # finished and collected: may go
        _row(area, 2, ok=False),                                              # cut capture: next round reads it
        _row(area, 3, ok=False),                                              # cut capture, finished since
        _row(area, 4, "review", role="reviewer", findings=[]),                # an older review: may go
        _row(area, 5, ended=False),                                           # still running
        _row(area, 6, ended_days=1),                                          # ended a day ago
        _row(area, 7, ok=False, finish_failed=True, **_saved_patch(area, 7)),  # finish failed; its patch holds it
        _row(area, 8, "review", role="reviewer", findings=[]),                # newest review: the next one reads it
        # Part 4b: the work must be held elsewhere.
        _row(area, 10, **NOT_COLLECTED, patch=None, patch_bytes=None, patch_older_than_failure=None,
             diff_problem="recovery_failed"),                                 # no patch saved
        _row(area, 11, **NOT_COLLECTED, **_saved_patch(area, 11)),            # a whole saved patch: may go
        _row(area, 12, **NOT_COLLECTED, **_saved_patch(area, 12)),            # patch recorded, file gone since
        _row(area, 13, **NOT_COLLECTED, **_saved_patch(area, 13, patch_older_than_failure="the last read failed")),
        _row(area, 14, **NOT_COLLECTED, **_saved_patch(area, 14, size=0)),    # it changed nothing: may go
        {key: value for key, value in _row(area, 15, ok=False).items() if key != "work_in_project"},  # older row
        _row(area, 16, ok=False, code="capture_clash", finish_clashes=["a.py"]),  # clash: only a patch holds it
        _row(area, 17, ignored_files=3),                                      # collected; ignored files go with it
    ]
    for row in rows:
        _folder(Path(row["copy"]))
        (Path(row["records"])).mkdir(parents=True)
        (Path(row["records"]) / "diff.patch").write_text("patch" if row["run"] != 14 else "")
    for number in (3, 16):
        (area / f"run-{number}-{number:08x}" / "records" / CAPTURE_RECORD).write_text("{}")
    (area / "run-12-0000000c" / "records" / "diff.patch").unlink()
    _folder(area / "copy-9-00000009")  # no row names it
    _folder(area / "prepare-1-00000001")  # not a working copy: never listed
    (area / "state.json").write_text(json.dumps({"copy": None, "runs": rows}), encoding="utf-8")
    return area


def _reasons(value):
    return {reason: entry["count"] for reason, entry in value["rows"][0]["protected"].items()}


def test_only_ended_jobs_copies_whose_work_is_held_elsewhere_are_planned(tmp_path):
    root = _root(tmp_path)
    area = _job_area(root)
    value = _plan(root, {"older_than_days": 7})
    prefix = f"cli-jobs/{area.parent.name}/{area.name}/"
    assert [item["id"] for item in value["items"]] == [prefix + name for name in REMOVABLE]
    assert _reasons(value) == {"capture_not_finished": 1, "job_not_ended": 1, "recently_ended": 1,
                               "read_by_next_review": 1, "not_in_job_record": 1, "work_not_saved": 5}
    row = value["rows"][0]
    assert row["count"] == 17 and row["would_free_count"] == 7
    assert all(item["ended_at_ns"] > 0 and item["bytes"] >= 1000 for item in value["items"])


@pytest.mark.parametrize("number, change, held", [
    (11, {}, True),
    (11, {"patch_older_than_failure": "later changes may be missing"}, False),
    (11, {"diff_problem": "the step that reads the job's changes gave no result"}, False),
    (11, {"patch_bytes": None}, False),
    (11, {"patch": None}, False),
    (11, {"patch_bytes": 9}, False),  # the file is shorter than the size recorded when it was saved
    (12, {}, False),  # the recorded patch file is gone
    (14, {}, True),  # a whole empty patch: it changed nothing
    (1, {}, True),  # collected: ok and work_in_project
    (1, {"finish_failed": True}, False),
    (3, {}, True),  # collected: its capture.json is there
    (16, {}, False),  # a clash: the clashed files' change is only in a patch, and it has none
    (16, {"ok": True}, False),
    (17, {}, True),  # ignored files never keep a copy by themselves
])
def test_each_work_held_branch_reads_only_the_row_and_its_patch(tmp_path, number, change, held):
    root = _root(tmp_path)
    area = _job_area(root)
    row = next(run for run in json.loads((area / "state.json").read_text())["runs"] if run["run"] == number)
    row.update(change)
    assert cleanup._work_held(row, area) is held


def test_by_settings_the_copies_wait_for_keep_work_days(tmp_path):
    root = _root(tmp_path)
    _job_area(root)
    assert len(_plan(root)["items"]) == 7  # 40 days ago, past the default 14
    unreadable = _plan(root, settings={"readable": False})
    assert unreadable["items"] == [] and unreadable["settings_unreadable"]


def test_an_unreadable_record_keeps_every_copy_of_its_area(tmp_path):
    root = _root(tmp_path)
    area = _job_area(root)
    (area / "state.json").write_text("{not json", encoding="utf-8")
    value = _plan(root, {"older_than_days": 0})
    assert value["items"] == [] and _reasons(value) == {"job_record_unreadable": 17}


def test_a_row_naming_a_copy_outside_its_own_area_is_not_followed(tmp_path):
    root = _root(tmp_path)
    area = _area(root)
    other = _folder(_area(root, step="other") / "copy-1-00000001")
    row = _row(area, 1)
    row["copy"] = str(other)
    area.mkdir(parents=True)
    (area / "state.json").write_text(json.dumps({"runs": [row]}), encoding="utf-8")
    value = _plan(root, {"older_than_days": 0})
    assert value["items"] == [] and _reasons(value) == {"not_in_job_record": 1}


def test_the_category_path_rule_refuses_anything_but_a_job_copy():
    root = Path("/state")
    good = f"cli-jobs/{'a' * 16}/{'b' * 16}/copy-1-0000000f"
    assert cleanup._path_inside(root, good, cleanup.JOB_COPIES) == root / good
    for bad in (f"cli-jobs/{'a' * 16}/{'b' * 16}/run-1-0000000f", f"cli-jobs/{'a' * 16}/{'b' * 16}/state.json",
                f"cli-jobs/{'a' * 16}/../copy-1-0000000f", f"cli-job-cache/{'a' * 16}/{'b' * 16}/copy-1-0000000f",
                f"cli-jobs/running/{'b' * 16}/copy-1-0000000f", "cli-jobs"):
        with pytest.raises(ValueError):
            cleanup._path_inside(root, bad, cleanup.JOB_COPIES)


def test_the_cleanup_and_a_jobs_start_share_one_area_lock(tmp_path):
    area = tmp_path / "cli-jobs" / "a" / "b"
    assert _area_lock(area) is _area_lock(tmp_path / "cli-jobs" / "x" / ".." / "a" / "b")
    area.mkdir(parents=True)
    try:
        os.symlink(tmp_path, tmp_path.parent / (tmp_path.name + "-link"), target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links cannot be made here")
    # Part 4b (item 2): two spellings of the state root through a link give one lock.
    assert _area_lock(tmp_path.parent / (tmp_path.name + "-link") / "cli-jobs" / "a" / "b") is _area_lock(area)


@pytest.mark.skipif(cleanup.FD_REMOVAL, reason="Windows: no directory-handle calls")
def test_without_directory_handle_calls_no_copy_is_removed(tmp_path):
    root = _root(tmp_path)
    _job_area(root)
    result = _apply(root, _plan(root, {"older_than_days": 7}))
    assert result["categories"][cleanup.JOB_COPIES]["kept"] == {"removal_unsupported": 7}


@linux_removal
def test_apply_removes_the_planned_copies_and_nothing_else(tmp_path):
    root = _root(tmp_path)
    area = _job_area(root)
    before = sorted(os.listdir(area))
    result = _apply(root, _plan(root, {"older_than_days": 7}))
    assert result["categories"][cleanup.JOB_COPIES]["deleted"] == 7 and result["freed_bytes"] >= 7000
    gone = set(REMOVABLE)
    assert sorted(os.listdir(area)) == sorted(set(before) - gone)
    assert all((area / f"run-{n}-{n:08x}" / "records" / "diff.patch").read_text() == "patch" for n in range(1, 9))


@linux_removal
def test_a_copy_the_record_now_keeps_or_a_busy_area_stays(tmp_path, monkeypatch):
    root = _root(tmp_path)
    area = _job_area(root)
    value = _plan(root, {"older_than_days": 7})
    state = json.loads((area / "state.json").read_text())
    state["runs"].append(_row(area, 1, "review", role="reviewer", findings=[]))  # copy-1 is now named twice
    state["runs"][-1]["copy"] = state["runs"][0]["copy"]
    state["runs"][-1]["ended_at_ns"] += 1
    (area / "state.json").write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(cleanup, "AREA_LOCK_SECONDS", 0.05)
    held = _area_lock(area)
    taken = threading.Event()
    release = threading.Event()

    def hold():
        with held.lock:
            taken.set()
            release.wait(10)
    other = _area_lock(_area(root, step="unrelated"))  # another area's lock never blocks this one
    assert other is not held
    thread = threading.Thread(target=hold)
    thread.start()
    taken.wait(5)
    try:
        busy = _apply(root, value)
    finally:
        release.set()
        thread.join(5)
    assert busy["categories"][cleanup.JOB_COPIES]["kept"] == {"in_use": 7}
    result = _apply(root, value)
    kept = result["categories"][cleanup.JOB_COPIES]["kept"]
    assert kept == {"read_by_next_review": 1} and result["categories"][cleanup.JOB_COPIES]["deleted"] == 6
    assert (area / "copy-1-00000001").is_dir()


def _saved(state, *, schema, deleted=False):
    return type("Snapshot", (), {"document_schema": schema, "deleted": deleted, "document": {"state": state}})()


class _Store:
    def __init__(self, rows):
        self.rows = rows

    def load(self, document_id, *, include_deleted=False):
        assert include_deleted is True
        if document_id not in self.rows:
            raise KeyError("job document is missing")
        found = self.rows[document_id]
        if isinstance(found, Exception):
            raise found
        return found


def test_creator_production_and_speech_batch_owners_end_only_when_they_cannot_run_again():
    production = "agent-rocko.creator-production"
    runtime = type("Runtime", (), {})()
    runtime._active = "p-live"
    runtime.store = _Store({
        "production:p-done": _saved("completed", schema=production),
        "production:p-forgotten": _saved("paused", schema=production, deleted=True),
        "production:p-review": _saved("awaiting_review", schema=production),
        "production:p-paused": _saved("speech_paused", schema=production),
        "production:p-live": _saved("completed", schema=production),
        "production:p-other": _saved("completed", schema="something-else"),
        "production:p-broken": ValueError("unreadable"),
    })
    read = cleanup.creator_production_owner_state(runtime)
    assert read("operation", "p-done") == "ended" and read("operation", "p-forgotten") == "ended"
    assert read("operation", "p-review") == "active" and read("operation", "p-paused") == "active"
    assert read("operation", "p-live") == "active"
    assert [read("operation", name) for name in ("p-other", "p-broken", "p-missing")] == ["unknown"] * 3
    assert read("job", "p-done") == "unknown"
    assert cleanup.creator_production_owner_state(None)("operation", "p-done") == "unknown"

    batch = "agent-rocko.vme-speech-batch"
    speech = type("Runtime", (), {"_active": None})()
    speech.store = _Store({"speech-batch:b-done": _saved("completed", schema=batch),
                           "speech-batch:b-conflict": _saved("project_conflict", schema=batch),
                           "speech-batch:b-placing": _saved("placing", schema=batch)})
    read = cleanup.speech_batch_owner_state(speech)
    assert read("operation", "b-done") == "ended"
    assert read("operation", "b-conflict") == "active" and read("operation", "b-placing") == "active"
    assert read("operation", "b-none") == "unknown"
    both = cleanup.combine_owner_states(cleanup.creator_production_owner_state(runtime), read)
    assert both("operation", "b-done") == "ended" and both("operation", "p-review") == "active"
    assert both("operation", "nobody") == "unknown"


def test_a_saved_patch_truncated_since_keeps_its_copy(tmp_path):
    """4b review: a non-empty saved patch now shorter than its recorded patch_bytes no longer holds the work."""
    root = _root(tmp_path)
    area = _job_area(root)
    (area / "run-11-0000000b" / "records" / "diff.patch").write_text("pa")
    value = _plan(root, {"older_than_days": 7})
    assert f"cli-jobs/{area.parent.name}/{area.name}/copy-11-0000000b" not in [item["id"] for item in value["items"]]
    assert _reasons(value)["work_not_saved"] == 6
