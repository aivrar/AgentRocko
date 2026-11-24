"""F10: the video render service's kept temporaries (vme-render-temporaries): one item per render, its temporary output
and work folder in the artifact store's temporary folder, owned by the render record with that operation id.

Each test makes its own state root under the test's temp folder, laid out as cli.py lays it out (artifacts/,
jobs/vme-render-operations.sqlite3). Removal goes through directory handles (cleanup.FD_REMOVAL), so the tests that
remove files run on Linux only; Windows checks the refusal instead."""
import os
import time

import pytest

from agent_rocko import storage_cleanup as cleanup
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_render_runtime import VmeProjectRenderRuntime

DAY = 86_400 * 1_000_000_000
NOW = time.time_ns() + 10 * DAY  # The records below end "now", ten days before this.
LIMITS = {"older_than_days": 7}
CATEGORY = cleanup.RENDER_TEMPORARIES
linux_removal = pytest.mark.skipif(not cleanup.FD_REMOVAL, reason="removal needs directory-handle calls (Linux)")
REFUSED = "vme.render.output_not_recoverable"
# operation id: (state, execution phase, failure code, the reason it stays or None)
RECORDS = {
    "r-completed": ("completed", "completed", None, None),
    "r-failed": ("failed", "failed", "vme.render.encoding_failed", None),
    "r-cancelled": ("cancelled", "cancelled", "vme.render.cancelled_while_inactive", None),
    "r-refused": ("indeterminate", "recovery_required", REFUSED, None),
    "r-recoverable": ("indeterminate", "recovery_required", "vme.render.restart_recovery_required",
                      "can_still_be_recovered"),
    "r-running": ("reserved", "running", None, "render_running"),
    "r-queued": ("reserved", "queued", None, "render_running"),
    "r-recovering": ("indeterminate", "recovering", REFUSED, "render_running"),
}


def _runtime(root):
    return VmeProjectRenderRuntime(
        lambda _selector: {}, ProductArtifactStore(root / "artifacts"),
        DurableJobDocumentStore(root.joinpath(*cleanup.RENDER_RECORDS)), process_runner=None,
        owner_instance_id="render-temporaries-test", ffmpeg_executable=str(root / "missing-ffmpeg"),
        ffprobe_executable=str(root / "missing-ffprobe"))


def _record(runtime, operation_id, state, phase, failure_code):
    reserved, fresh = runtime.operations.reserve(
        operation_id=operation_id, owner_id="vme-owner", idempotency_key=operation_id + "-key",
        request_sha256="1" * 64, selector={"kind": "current"}, project_sha256="2" * 64, project_revision=0,
        project_change_token="change-token", input_artifact_ids=(), estimated_working_bytes=1)
    assert fresh is True
    return runtime.operations.store.save(
        reserved.document_id, {**reserved.document, "state": state, "execution_phase": phase,
                               "failure_code": failure_code},
        expected_revision=reserved.revision, command_id=operation_id + ":test-state")


def _kept(runtime, operation_id, *, work=True, mtime_ns=None):
    """What the render keeps: its temporary output and, unless told otherwise, its work folder with a part in it."""
    output, folder = runtime._temporary_paths(operation_id)
    output.write_bytes(b"x" * 2000)
    paths = [output]
    if work:
        folder.mkdir()
        (folder / "part-0.ts").write_bytes(b"y" * 1000)
        paths += [folder / "part-0.ts", folder]
    if mtime_ns is not None:
        for path in paths:
            os.utime(path, ns=(mtime_ns, mtime_ns))
    return output, folder


def _setup(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    runtime = _runtime(root)
    for operation_id, (state, phase, code, _reason) in RECORDS.items():
        _record(runtime, operation_id, state, phase, code)
        _kept(runtime, operation_id)
    real_now = time.time_ns()
    _kept(runtime, "orphan-old", mtime_ns=real_now - 30 * DAY)  # no record: older than the rule
    _kept(runtime, "orphan-new", work=False, mtime_ns=real_now + 9 * DAY)  # no record: one day before NOW
    temporary = root / "artifacts" / "temporary"
    (temporary / "vme-render-notahash.mp4").write_bytes(b"z")  # not the render's own pattern
    (temporary / ("vme-render-" + "a" * 64 + ".mp4.part")).write_bytes(b"z")
    (temporary / "person-video.mp4").write_bytes(b"z")
    return root, runtime


def _plan(root, limits=LIMITS, **options):
    options.setdefault("now_ns", NOW)
    return cleanup.plan(root, [CATEGORY], limits, mountinfo=root.parent / "no-mountinfo", **options)


def _apply(root, value, **options):
    options.setdefault("now_ns", NOW)
    return cleanup.apply(root, value, value["review_sha256"], mountinfo=root.parent / "no-mountinfo", **options)


def _id(runtime, operation_id):
    return "artifacts/temporary/" + runtime._temporary_paths(operation_id)[0].stem


def _reasons(value):
    return {reason: entry["count"] for reason, entry in value["rows"][0]["protected"].items()}


def test_each_render_state_has_its_verdict_and_orphans_wait_for_the_age_rule(tmp_path):
    root, runtime = _setup(tmp_path)
    value = _plan(root)
    removable = [name for name, (*_rest, reason) in RECORDS.items() if reason is None] + ["orphan-old"]
    assert sorted(item["id"] for item in value["items"]) == sorted(_id(runtime, name) for name in removable)
    assert _reasons(value) == {"can_still_be_recovered": 1, "render_running": 3, "recently_changed": 1}
    row = value["rows"][0]
    assert row["count"] == len(RECORDS) + 2 and row["would_free_count"] == 5
    item = next(item for item in value["items"] if item["id"] == _id(runtime, "r-refused"))
    stem = runtime._temporary_paths("r-refused")[0].stem
    assert item["paths"] == [f"artifacts/temporary/{stem}.mp4", f"artifacts/temporary/{stem}.work"]
    assert item["record"] == "vme-render:r-refused" and item["bytes"] >= 3000
    orphan = next(item for item in value["items"] if item["id"] == _id(runtime, "orphan-old"))
    assert orphan["record"] is None and orphan["record_updated_at_ns"] is None
    # Ended renders are planned by the time their record ended, not by the files' age.
    assert [item["id"] for item in _plan(root, now_ns=time.time_ns())["items"]] == [_id(runtime, "orphan-old")]


def test_by_settings_orphans_and_ended_renders_wait_for_keep_work_days(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    runtime = _runtime(root)
    now = time.time_ns()
    _kept(runtime, "orphan-20", mtime_ns=now - 20 * DAY)
    _kept(runtime, "orphan-10", mtime_ns=now - 10 * DAY)
    _record(runtime, "r-done", "completed", "completed", None)
    _kept(runtime, "r-done")
    value = _plan(root, None, now_ns=now)  # the saved keep settings: keep_work_days, 14 by default
    assert [item["id"] for item in value["items"]] == [_id(runtime, "orphan-20")]
    assert _reasons(value) == {"recently_changed": 1, "recently_ended": 1}
    assert _plan(root, None, now_ns=now, settings={"readable": False})["items"] == []


def test_records_that_cannot_be_read_keep_every_item(tmp_path):
    root, runtime = _setup(tmp_path)
    records = root.joinpath(*cleanup.RENDER_RECORDS)
    records.unlink()
    records.write_bytes(b"not a database" * 100)
    value = _plan(root, {"older_than_days": 0})
    assert value["items"] == [] and _reasons(value) == {"owner_unreadable": len(RECORDS) + 2}


def test_a_link_in_a_render_name_is_never_followed_or_planned(tmp_path):
    root, runtime = _setup(tmp_path)
    outside = tmp_path / "person"
    outside.mkdir()
    (outside / "keep.mp4").write_bytes(b"mine")
    _record(runtime, "r-linked", "completed", "completed", None)
    output, work = runtime._temporary_paths("r-linked")
    try:
        os.symlink(outside, work, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links cannot be made here")
    output.write_bytes(b"x")
    value = _plan(root, {"older_than_days": 0})
    assert _id(runtime, "r-linked") not in [item["id"] for item in value["items"]]
    assert _reasons(value)["symbolic_link"] == 1
    if cleanup.FD_REMOVAL:
        _apply(root, value)
    assert (outside / "keep.mp4").read_bytes() == b"mine" and work.is_symlink() and output.exists()


def test_the_category_path_rule_refuses_anything_but_a_render_temporary():
    root = cleanup.Path("/state")
    sha = "b" * 64
    for good in (f"artifacts/temporary/vme-render-{sha}.mp4", f"artifacts/temporary/vme-render-{sha}.work"):
        assert cleanup._path_inside(root, good, CATEGORY) == root / good
    for bad in (f"artifacts/temporary/vme-render-{sha}.mp4.part", f"artifacts/temporary/other-{sha}.mp4",
                f"artifacts/blobs/vme-render-{sha}.mp4", f"artifacts/temporary/../vme-render-{sha}.mp4",
                f"temporary/vme-render-{sha}.mp4", f"artifacts/temporary/x/vme-render-{sha}.mp4",
                f"artifacts/temporary/vme-render-{'B' * 64}.mp4", "artifacts/temporary"):
        with pytest.raises(ValueError):
            cleanup._path_inside(root, bad, CATEGORY)


def test_an_item_whose_paths_do_not_match_its_render_is_refused(tmp_path):
    root, runtime = _setup(tmp_path)
    value = _plan(root)
    item = next(item for item in value["items"] if item["id"] == _id(runtime, "r-completed"))
    other = runtime._temporary_paths("r-failed")[0].name
    item["paths"] = [item["paths"][0], "artifacts/temporary/" + other]
    value["review_sha256"] = cleanup._review(value["basis"], value["items"])
    result = _apply(root, value)
    assert result["categories"][CATEGORY]["failed"] == {"not_a_category_path": 1}


@pytest.mark.skipif(cleanup.FD_REMOVAL, reason="Windows: no directory-handle calls")
def test_without_directory_handle_calls_nothing_is_removed(tmp_path):
    root, runtime = _setup(tmp_path)
    result = _apply(root, _plan(root))
    assert result["categories"][CATEGORY]["kept"] == {"removal_unsupported": 5}
    assert runtime._temporary_paths("r-completed")[0].exists()


@linux_removal
def test_apply_removes_each_planned_file_and_work_folder_and_nothing_else(tmp_path):
    root, runtime = _setup(tmp_path)
    temporary = root / "artifacts" / "temporary"
    before = set(os.listdir(temporary))
    value = _plan(root)
    result = _apply(root, value)
    assert result["categories"][CATEGORY]["deleted"] == 5 and result["freed_bytes"] >= 5 * 2000
    gone = {path.split("/")[-1] for item in value["items"] for path in item["paths"]}
    assert len(gone) == 10  # four ended or refused renders and the old orphan, each a file and a work folder
    assert set(os.listdir(temporary)) == before - gone
    assert (temporary / "person-video.mp4").read_bytes() == b"z"
    assert runtime._temporary_paths("r-recoverable")[0].exists() and runtime._temporary_paths("r-running")[1].is_dir()


def _outcome(result):
    """kept reasons, with what would have been removed counted as "removed" whatever the platform (Windows has no
    directory-handle calls: those items say removal_unsupported after every check before removal has passed)."""
    total = result["categories"][CATEGORY]
    kept = dict(total["kept"])
    removed = total["deleted"] + kept.pop("removal_unsupported", 0)
    assert total["deleted"] == 0 or cleanup.FD_REMOVAL
    return kept, removed


def test_apply_reads_the_records_and_the_contents_again_and_keeps_what_changed(tmp_path):
    """Rework item 0: each change is seen whatever inode the file system gives a replacement (on Linux a file
    removed and replaced at once often gets the freed inode number back, so device and inode alone miss it)."""
    root, runtime = _setup(tmp_path)
    value = _plan(root)
    store = runtime.operations.store
    refused = store.load("vme-render:r-refused")
    store.save(refused.document_id, {**refused.document, "execution_phase": "recovery_queued"},
               expected_revision=refused.revision, command_id="r-refused:recover-again")  # a new Recover is queued
    _record(runtime, "orphan-old", "reserved", "queued", None)  # its operation id has a record again
    completed_output = runtime._temporary_paths("r-completed")[0]
    completed_output.unlink()
    completed_output.mkdir()  # the planned file replaced by something else of the same name
    added = runtime._temporary_paths("r-failed")[1] / "added-after-the-preview.ts"
    added.write_bytes(b"new")  # rework item 2: a file the preview did not see
    kept, removed = _outcome(_apply(root, value))
    assert kept == {"render_running": 1, "changed_since_plan": 3} and removed == 1  # only r-cancelled
    assert added.read_bytes() == b"new" and completed_output.is_dir()
    assert runtime._temporary_paths("r-refused")[0].exists() and runtime._temporary_paths("orphan-old")[0].exists()


def test_a_planned_file_swapped_for_a_link_since_the_preview_stays(tmp_path):
    """The Linux failure of the first round: the link replacing the planned file got the freed inode back, so the
    device-and-inode check passed and the item was removed (the link itself, never its target, and the work folder)."""
    root, runtime = _setup(tmp_path)
    value = _plan(root)
    output = runtime._temporary_paths("r-completed")[0]
    outside = tmp_path / "person.mp4"
    outside.write_bytes(b"mine")
    output.unlink()
    try:
        os.symlink(outside, output)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links cannot be made here")
    kept, removed = _outcome(_apply(root, value))
    assert kept == {"changed_since_plan": 1} and removed == 4
    assert outside.read_bytes() == b"mine" and output.is_symlink() and runtime._temporary_paths("r-completed")[1].is_dir()


def test_a_record_with_no_usable_operation_id_makes_every_unowned_file_owner_unreadable(tmp_path):
    """Rework item 1: such a record may own any file no other record names, so no file is an orphan then."""
    root, runtime = _setup(tmp_path)
    value = _plan(root)
    store = runtime.operations.store
    broken = _record(runtime, "r-broken", "indeterminate", "recovery_required", "vme.render.restart_recovery_required")
    store.save(broken.document_id, {key: item for key, item in broken.document.items() if key != "operation_id"},
               expected_revision=broken.revision, command_id="r-broken:no-operation-id")
    again = _plan(root)
    assert _id(runtime, "orphan-old") not in [item["id"] for item in again["items"]]
    assert _reasons(again) == {"can_still_be_recovered": 1, "render_running": 3, "owner_unreadable": 2}
    assert len(again["items"]) == 4  # the owned items keep their own verdicts
    # The apply step reads the records again the same way: the orphan planned before stays.
    kept, removed = _outcome(_apply(root, value))
    assert kept == {"owner_unreadable": 1} and removed == 4
    assert runtime._temporary_paths("orphan-old")[0].exists()


@linux_removal
def test_recover_after_the_cleanup_says_there_is_no_file_and_the_record_was_not_changed(tmp_path):
    root, runtime = _setup(tmp_path)
    store = runtime.operations.store
    before = store.load("vme-render:r-refused")
    result = _apply(root, _plan(root))
    assert result["categories"][CATEGORY]["deleted"] == 5
    assert store.load("vme-render:r-refused").revision == before.revision  # the cleanup never writes a record
    output, work = runtime._temporary_paths("r-refused")
    assert not output.exists() and not work.exists()
    try:
        runtime.recover("r-refused", "vme-owner")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            operation = runtime.operation("r-refused", "vme-owner")
            if operation["execution_phase"] == "recovery_required" and operation["revision"] > before.revision + 1:
                break
            time.sleep(0.01)
        assert operation["state"] == "indeterminate" and operation["failure_code"] == REFUSED
        assert operation["result"] is None and not operation["artifact_ids"]
    finally:
        assert runtime.shutdown()["clean"] is True
    # A second cleanup finds nothing of it left to remove.
    assert _id(runtime, "r-refused") not in [item["id"] for item in _plan(root)["items"]]
