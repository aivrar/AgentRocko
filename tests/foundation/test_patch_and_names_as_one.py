"""Source328a (baby step 5, item h): a job's patch and its list of changed names are published as one.

Before, the new patch was renamed into the run's records and then the new names. AR ended between the two left the
new patch beside the names of the reading before, and AR read those as the new patch's (its count of changed files,
and which files a capture takes). Now the names say which patch they are of and go in around the patch, so whenever
AR ends the patch that is there has its own names, and a list of another patch is never read as this one's.

The readings here are AR's real ones (real git in the real sandbox). "AR ended" is an exception no code catches,
raised at one of the renames into the records."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko.cli_job_runner import job_diff, read_job_copy_record
from agent_rocko.cli_job_sandbox import JobSandbox
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    _interrupted_run, _runs, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_login_copy_and_patch_stay import _with_an_earlier_patch


class ArEnded(BaseException):
    """AR's process ended here: nothing after this point ran."""


def _read_again(area, copy, records, monkeypatch, *, ends_at=None, fails_at=None, ends_after=None, no_names=False,
                unlink_fails=()):
    """One more real reading of the copy into `records`. `ends_at`: AR ends right before that rename into the
    records (1 is the first); `ends_after`: right after it. `fails_at`: that rename fails instead (OSError).
    `no_names`: this reading's list of names cannot be put with the records (it is over the size AR reads).
    `unlink_fails`: removing a file of the records with one of these names fails. Returns the reading's answer, or
    "ended"."""
    box = JobSandbox(provider="codex", copy=copy, job_root=area / f"reading-{os.urandom(3).hex()}")
    box.prepare()
    real, count, real_unlink = os.replace, [0], Path.unlink

    def replace(source, target, **more):
        if Path(target).parent == records:
            count[0] += 1
            if count[0] == ends_at:
                raise ArEnded()
            if count[0] == fails_at:
                raise OSError(5, "this rename failed")
            if count[0] == ends_after:
                real(source, target, **more)
                raise ArEnded()
        return real(source, target, **more)

    def unlink(path, **more):
        if path.parent == records and path.name in unlink_fails:
            raise OSError(5, "this file could not be removed")
        return real_unlink(path, **more)
    try:
        with monkeypatch.context() as during:
            during.setattr(cli_job_runner.os, "replace", replace)
            during.setattr(Path, "unlink", unlink)
            if no_names:
                during.setattr(cli_job_runner, "MAX_NAMES_BYTES", 1)
            return job_diff(box, records, read_job_copy_record(copy)["base"])
    except ArEnded:
        return "ended"
    finally:
        box.remove()
        os.rmdir(box.job_root)


def _paths(records):
    return sorted(path for _, path in fab._changed_names(records))


EARLIER, LATER = ["app.py", "new.py"], ["app.py", "later.py", "new.py"]


@SANDBOX
@pytest.mark.parametrize("ends_at", [1, 2, 3, None])
def test_whenever_ar_ends_the_patch_that_is_there_has_its_own_names(project_area, monkeypatch, ends_at):
    area, job_root, copy, earlier, _ = _with_an_earlier_patch(project_area, monkeypatch)
    records = job_root / "records"
    assert _paths(records) == EARLIER
    (copy / "later.py").write_text("print('written after the earlier capture')\n")
    answer = _read_again(area, copy, records, monkeypatch, ends_at=ends_at)
    patch = (records / "diff.patch").read_bytes()
    # Before Source328a, ends_at 2: the new patch (3 files) beside the earlier names (2 files), read as its own.
    assert _paths(records) == (EARLIER if patch == earlier else LATER), (ends_at, answer)
    assert (patch != earlier) == (b"written after the earlier capture" in patch)
    # And the run's own record of what it kept counts that patch's files.
    row = {"records": str(records)}
    fab._kept(row, {})
    assert row["patch_files"] == (2 if patch == earlier else 3) and row["patch_bytes"] == len(patch)


@SANDBOX
def test_a_reading_that_fails_after_ar_ended_mid_way_leaves_the_standing_patch_with_its_names(
        project_area, monkeypatch):
    area, job_root, copy, earlier, _ = _with_an_earlier_patch(project_area, monkeypatch)
    records = job_root / "records"
    (copy / "later.py").write_text("print('written after the earlier capture')\n")
    # AR ended with the new patch in and its names still on their way (the third rename never ran).
    assert _read_again(area, copy, records, monkeypatch, ends_at=3) == "ended"
    standing = (records / "diff.patch").read_bytes()
    assert standing != earlier and _paths(records) == LATER
    # One more file, and a reading whose patch cannot be put with the records: the standing pair stays whole.
    (copy / "last.py").write_text("print('never captured')\n")
    # (The renames into the records, in order: the list left on its way in gets its name, the new list goes in
    # under its first name, then the patch.)
    answer = _read_again(area, copy, records, monkeypatch, fails_at=3)
    assert answer["error"] == "diff_failed" and "could not be put with its records" in answer["detail"]
    assert (records / "diff.patch").read_bytes() == standing and _paths(records) == LATER
    assert sorted(path.name for path in records.iterdir() if path.name.startswith("diff.")) == [
        "diff.names", "diff.patch"], "the list on its way in got its name; none is left beside it"
    # And a reading that works takes the place of both.
    assert "patch_bytes" in _read_again(area, copy, records, monkeypatch)
    assert _paths(records) == sorted(LATER + ["last.py"])


@SANDBOX
def test_a_names_rename_that_fails_leaves_the_names_readable_as_the_patchs_own(project_area, monkeypatch):
    area, job_root, copy, earlier, _ = _with_an_earlier_patch(project_area, monkeypatch)
    records = job_root / "records"
    (copy / "later.py").write_text("print('written after the earlier capture')\n")
    answer = _read_again(area, copy, records, monkeypatch, fails_at=3)
    assert answer["patch_bytes"] == len((records / "diff.patch").read_bytes()) and _paths(records) == LATER
    fab._diff_readable(SimpleNamespace(diff=answer, records=str(records)))  # Readable: no error.


def _records(tmp_path, patch=b"a patch\n", names=b"M\0app.py\0A\0new.py\0", of=None, name="diff.names"):
    records = tmp_path / "records"
    records.mkdir(parents=True, exist_ok=True)
    if patch is not None:
        (records / "diff.patch").write_bytes(patch)
    if of is not None:
        names += b"=\0" + of.encode() + b"\0"
    (records / name).write_bytes(names)
    return records


def test_a_list_of_before_this_build_is_read_as_before(tmp_path):
    assert fab._changed_names(_records(tmp_path)) == [("M", "app.py"), ("A", "new.py")]
    assert fab._changed_names(tmp_path / "no-records") == []


def test_the_pair_that_names_the_patch_is_never_a_changed_file(tmp_path):
    records = _records(tmp_path, of=hashlib.sha256(b"a patch\n").hexdigest())
    assert fab._changed_names(records) == [("M", "app.py"), ("A", "new.py")]
    empty = _records(tmp_path / "empty", patch=b"", names=b"", of=hashlib.sha256(b"").hexdigest())
    assert fab._changed_names(empty) == []


def test_a_list_of_another_patch_is_not_read_and_the_count_is_not_known(tmp_path):
    records = _records(tmp_path, of=hashlib.sha256(b"another patch\n").hexdigest())
    with pytest.raises(ValueError, match="from another reading than its patch"):
        fab._changed_names(records)
    row = {"records": str(records)}
    fab._kept(row, {})
    assert (row["patch_bytes"], row["patch_files"]) == (8, None)
    with pytest.raises(ValueError, match="from another reading"):
        fab._diff_readable(SimpleNamespace(diff={"patch_bytes": 8}, records=str(records)))
    # The patch gone altogether: the list names a patch that is not there.
    (records / "diff.patch").unlink()
    with pytest.raises(ValueError):
        fab._changed_names(records)


def test_a_list_on_its_way_in_is_read_only_when_it_is_this_patchs(tmp_path):
    sha = hashlib.sha256(b"a patch\n").hexdigest()
    records = _records(tmp_path, names=b"M\0old.py\0", of=hashlib.sha256(b"the patch before\n").hexdigest())
    _records(tmp_path, names=b"A\0coming.py\0", of=sha, name="diff.names.next")
    assert fab._changed_names(records) == [("A", "coming.py")]
    # One of another patch (its patch never came): the named list is the one that counts.
    _records(tmp_path, names=b"M\0mine.py\0", of=sha)
    _records(tmp_path, names=b"A\0coming.py\0", of=hashlib.sha256(b"never came\n").hexdigest(), name="diff.names.next")
    assert fab._changed_names(records) == [("M", "mine.py")]
    # One that names no patch is nothing AR wrote, and is not read.
    _records(tmp_path, names=b"A\0planted.py\0", name="diff.names.next")
    assert fab._changed_names(records) == [("M", "mine.py")]


def test_the_largest_list_is_still_read_with_its_last_pair(tmp_path):
    from agent_rocko.cli_job_runner import MAX_NAMES_BYTES
    one = b"M\0" + b"x" * 97 + b"\0"  # 100 bytes a pair.
    names = one * (MAX_NAMES_BYTES // 100)
    records = _records(tmp_path, names=names, of=hashlib.sha256(b"a patch\n").hexdigest())
    assert len(fab._changed_names(records)) == MAX_NAMES_BYTES // 100
    (records / "diff.names").write_bytes(names + b"M\0" + b"y" * 400 + b"\0")
    with pytest.raises(ValueError, match="not a small regular file"):
        fab._changed_names(records)


# --- Review R4, R5, R6 ---------------------------------------------------------------------------------------------------

def _names_of_before_this_build(records):
    """The earlier names as a build before Source328a wrote them: without the pair that names their patch."""
    names = (records / "diff.names").read_bytes()
    assert names[-67:-65] == b"=\0" and names.endswith(b"\0")
    (records / "diff.names").write_bytes(names[:-67])
    assert _paths(records) == EARLIER


@SANDBOX
def test_r4_a_reading_with_no_names_never_leaves_its_patch_beside_older_names_that_say_no_patch(
        project_area, monkeypatch):
    area, job_root, copy, earlier, _ = _with_an_earlier_patch(project_area, monkeypatch)
    records = job_root / "records"
    _names_of_before_this_build(records)
    (copy / "later.py").write_text("print('written after the earlier capture')\n")
    # AR ends right after the new patch is in. Before the fix the older names were removed only after that, so
    # they stood beside the new patch and, saying no patch, were read as its own (2 files for a patch of 3).
    assert _read_again(area, copy, records, monkeypatch, no_names=True, ends_after=1) == "ended"
    assert b"written after the earlier capture" in (records / "diff.patch").read_bytes()
    assert not (records / "diff.names").exists() and _paths(records) == []


@SANDBOX
def test_r4_older_names_that_cannot_be_removed_fail_the_capture_and_the_earlier_pair_stands(
        project_area, monkeypatch):
    area, job_root, copy, earlier, _ = _with_an_earlier_patch(project_area, monkeypatch)
    records = job_root / "records"
    _names_of_before_this_build(records)
    (copy / "later.py").write_text("print('written after the earlier capture')\n")
    answer = _read_again(area, copy, records, monkeypatch, no_names=True, unlink_fails=("diff.names",))
    assert answer["error"] == "diff_failed" and "could not be put with its records" in answer["detail"]
    assert (records / "diff.patch").read_bytes() == earlier and _paths(records) == EARLIER


@SANDBOX
def test_r5_a_list_that_is_the_standing_patch_s_and_cannot_get_its_name_stays_and_is_read(
        project_area, monkeypatch):
    area, job_root, copy, earlier, _ = _with_an_earlier_patch(project_area, monkeypatch)
    records = job_root / "records"
    (copy / "later.py").write_text("print('written after the earlier capture')\n")
    assert _read_again(area, copy, records, monkeypatch, ends_at=3) == "ended"  # New patch in, names on their way.

    def refuses(source, target, **more):
        raise OSError(5, "this rename failed")
    with monkeypatch.context() as during:
        during.setattr(cli_job_runner.os, "replace", refuses)
        cli_job_runner._settle_names(records)
    # Before the fix: the failed rename fell through to the removal, and the patch's only list was gone.
    assert (records / "diff.names.next").exists() and _paths(records) == LATER
    cli_job_runner._settle_names(records)  # The next look, with nothing in its way.
    assert not (records / "diff.names.next").exists() and _paths(records) == LATER


@SANDBOX
def test_r6_a_list_on_its_way_in_that_cannot_be_removed_does_not_raise_out_of_a_failed_capture(
        project_area, monkeypatch):
    area, job_root, copy, earlier, _ = _with_an_earlier_patch(project_area, monkeypatch)
    records = job_root / "records"
    (copy / "later.py").write_text("print('written after the earlier capture')\n")
    # The patch's rename fails (the second into the records), and so does removing the list put there for it.
    answer = _read_again(area, copy, records, monkeypatch, fails_at=2, unlink_fails=("diff.names.next",))
    assert answer["error"] == "diff_failed", "handled as before: an answer, not an error raised"
    assert (records / "diff.patch").read_bytes() == earlier and _paths(records) == EARLIER


# --- Review R10 -------------------------------------------------------------------------------------------------------

def test_r10_a_lone_list_on_its_way_in_that_names_another_patch_is_not_read_as_no_changed_files(tmp_path):
    other = hashlib.sha256(b"the patch before" + bytes([10])).hexdigest()
    records = _records(tmp_path, names=b"A" + bytes(1) + b"earlier.py" + bytes(1), of=other, name="diff.names.next")
    assert not (records / "diff.names").exists()
    # Before the fix: [] ("no changed files") for a patch that has bytes.
    with pytest.raises(ValueError, match="from another reading than its patch"):
        fab._changed_names(records)
    row = {"records": str(records)}
    fab._kept(row, {})
    assert (row["patch_bytes"], row["patch_files"]) == (8, None), "the count is not known, not 0"


def test_r10_a_new_capture_s_check_refuses_a_patch_whose_only_list_is_another_patch_s(tmp_path):
    other = hashlib.sha256(b"the patch before" + bytes([10])).hexdigest()
    records = _records(tmp_path, names=b"A" + bytes(1) + b"earlier.py" + bytes(1), of=other, name="diff.names.next")
    # Before the fix the check passed (a list file exists) and the capture went on with no names.
    with pytest.raises(ValueError, match="from another reading than its patch"):
        fab._diff_readable(SimpleNamespace(diff={"patch_bytes": 8}, records=str(records)))
    # The same for a lone list on its way in that says no patch (nothing AR wrote).
    planted = _records(tmp_path / "planted", names=b"A" + bytes(1) + b"planted.py" + bytes(1), name="diff.names.next")
    with pytest.raises(ValueError, match="from another reading than its patch"):
        fab._changed_names(planted)


def test_r10_no_list_file_at_all_is_still_no_names(tmp_path):
    records = tmp_path / "records"
    records.mkdir()
    (records / "diff.patch").write_bytes(b"a patch" + bytes([10]))
    assert fab._changed_names(records) == []
