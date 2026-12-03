"""Exercise reviewed CLI job copy cleanup against changes and bounded scans."""

import json
import os
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from agent_rocko import storage_cleanup as cleanup


class MeasurementDeadlineTests(unittest.TestCase):
    @staticmethod
    def test_deadline_stops_measurement_before_reading_child_metadata():
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "one").touch()
            (root / "two").touch()
            volume = cleanup._Volume(root, cleanup.MOUNTINFO)
            expired = iter((False, True))
            measured = cleanup._measure(root, volume, lambda: next(expired, True))
        case = unittest.TestCase()
        case.assertFalse(measured["complete"])
        case.assertEqual(measured["entries"], 0)


@unittest.skipUnless(cleanup.FD_REMOVAL, "Directory descriptor removal is required")
class JobCopyCleanupRemeasureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.area = self.root / "cli-jobs" / ("a" * 16) / ("b" * 16)
        self.copy = self.area / "copy-1-1234abcd"
        self.file = self.copy / "a-dir" / "old.txt"
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b"old")
        (self.copy / "z-dir").mkdir()
        (self.copy / "z-dir" / "leaf").write_bytes(b"leaf")
        (self.copy / "middle").write_bytes(b"middle")
        (self.area / "state.json").write_text(json.dumps({"runs": [{
            "copy": str(self.copy), "role": "author", "ended": True, "ended_at_ns": 1,
            "ok": True, "work_in_project": True,
        }]}), encoding="utf-8")
        self.now = 2 * cleanup.DAY_NS

    def _plan(self):
        return cleanup.plan(self.root, [cleanup.JOB_COPIES], {"older_than_days": 1}, now_ns=self.now)

    def _apply(self, plan):
        result = cleanup.apply(self.root, plan, plan["review_sha256"], now_ns=self.now)
        self.assertEqual(len(result["results"]), 1)
        return result["results"][0]

    def _assert_refused(self, result):
        self.assertFalse(result["deleted"])
        self.assertEqual(result["reason"], "contents_changed_since_plan")

    def _observe_copy_scans(self, *, after=None, consumed=None):
        scan = os.scandir
        inode = self.copy.stat().st_ino
        scans = []

        def count(entries):
            for entry in entries:
                consumed.append(entry.name)
                yield entry

        @contextmanager
        def observe(target):
            is_copy = (os.fstat(target).st_ino == inode if isinstance(target, int)
                       else os.fspath(target) == str(self.copy))
            if is_copy:
                scans.append(target)
            scan_number = len(scans)
            with scan(target) as entries:
                yield count(entries) if is_copy and consumed is not None else entries
            if is_copy and after is not None and scan_number == after[0]:
                after[1]()

        return mock.patch.object(os, "scandir", observe)

    def test_unchanged_reviewed_nested_copy_is_deleted(self):
        plan = self._plan()
        self.assertEqual(len(plan["items"]), 1)
        reviewed = plan["items"][0].get("reviewed", {})
        self.assertEqual(set(reviewed), {"entries", "bytes", "newest_ns", "listing_sha256"})
        self.assertEqual(reviewed["entries"], 5)
        self.assertRegex(reviewed["listing_sha256"], r"^[0-9a-f]{64}$")
        result = self._apply(plan)
        self.assertTrue(result["deleted"])
        self.assertEqual(result["reason"], "deleted")
        self.assertEqual(result["freed_bytes"], reviewed["bytes"])
        self.assertFalse(self.copy.exists())

    def _assert_rewrite_is_preserved(self, contents):
        old_time = self.file.stat()
        plan = self._plan()
        self.file.write_bytes(contents)
        os.utime(self.file, ns=(old_time.st_atime_ns, old_time.st_mtime_ns - 2_000_000_000))
        self._assert_refused(self._apply(plan))
        self.assertEqual(self.file.read_bytes(), contents)

    def test_same_size_rewrite_is_preserved(self):
        self._assert_rewrite_is_preserved(b"new")

    def test_different_size_rewrite_is_preserved(self):
        self._assert_rewrite_is_preserved(b"longer content")

    def test_file_added_after_plan_is_preserved(self):
        plan = self._plan()
        added = self.copy / "added"
        added.write_bytes(b"keep")
        self._assert_refused(self._apply(plan))
        self.assertEqual(added.read_bytes(), b"keep")

    def test_plan_stops_enumeration_and_protects_incomplete_copy(self):
        measure = cleanup._measure
        consumed = []
        with self._observe_copy_scans(consumed=consumed), mock.patch.object(
                cleanup, "_measure", side_effect=lambda path, volume, deadline: measure(
                    path, volume, deadline, entries=1)):
            plan = self._plan()
        self.assertEqual(len(consumed), 2)
        self.assertEqual(plan["items"], [])
        row = plan["rows"][0]
        self.assertFalse(row["size_complete"])
        self.assertEqual(row["protected"].get("not_fully_measured", {}).get("count"), 1)

    def test_apply_stops_enumeration_and_preserves_incomplete_copy(self):
        plan = self._plan()
        consumed = []
        with self._observe_copy_scans(consumed=consumed), mock.patch.object(cleanup, "MEASURE_ENTRIES", 1):
            result = self._apply(plan)
        self.assertEqual(len(consumed), 2)
        self._assert_refused(result)
        self.assertEqual(self.file.read_bytes(), b"old")

    def _assert_bad_review_is_refused(self, reviewed):
        plan = self._plan()
        item = plan["items"][0]
        if reviewed is None:
            item.pop("reviewed", None)
        else:
            item["reviewed"] = reviewed
        plan["review_sha256"] = cleanup._review(plan["basis"], plan["items"])
        self._assert_refused(self._apply(plan))
        self.assertEqual(self.file.read_bytes(), b"old")

    def test_missing_review_is_refused(self):
        self._assert_bad_review_is_refused(None)

    def test_malformed_review_is_refused(self):
        self._assert_bad_review_is_refused([])

    def test_transient_ancestor_swap_reads_the_open_copy(self):
        plan = self._plan()
        substitute = self.area.with_name("substitute")
        substitute_copy = substitute / self.copy.name
        shutil.copytree(self.copy, substitute_copy)
        self.file.write_bytes(b"changed in genuine copy")
        original = self.area.with_name("original")
        inode = self.copy.stat().st_ino
        scan = os.scandir
        copy_scans = []

        def swap_on_scan(target):
            if not copy_scans and (os.fstat(target).st_ino == inode if isinstance(target, int)
                                   else os.fspath(target) == str(self.copy)):
                self.area.rename(original)
                substitute.rename(self.area)
                copy_scans.append(target)
            return scan(target)

        try:
            with mock.patch.object(os, "scandir", swap_on_scan):
                result = self._apply(plan)
        finally:
            if original.exists():
                self.area.rename(substitute)
                original.rename(self.area)
        self.assertEqual(len(copy_scans), 1)
        self.assertIsInstance(copy_scans[0], int)
        self._assert_refused(result)
        self.assertEqual(self.file.read_bytes(), b"changed in genuine copy")
        self.assertEqual((substitute_copy / self.file.relative_to(self.copy)).read_bytes(), b"old")

    def _assert_addition_refused_after_scan(self, scan_number):
        plan = self._plan()
        added = self.copy / "added"
        with self._observe_copy_scans(after=(scan_number, lambda: added.write_bytes(b"keep"))):
            result = self._apply(plan)
        self._assert_refused(result)
        self.assertEqual(added.read_bytes(), b"keep")
        self.assertEqual(self.file.read_bytes(), b"old")

    def test_addition_during_measurement_is_preserved(self):
        self._assert_addition_refused_after_scan(1)

    def test_addition_between_measurement_and_removal_is_preserved(self):
        self._assert_addition_refused_after_scan(2)

    def test_addition_after_removal_scan_is_never_unlinked(self):
        plan = self._plan()
        added = self.copy / "added"
        with self._observe_copy_scans(after=(3, lambda: added.write_bytes(b"keep"))):
            result = self._apply(plan)
        self.assertFalse(result["deleted"])
        self.assertEqual(result["reason"], "not_all_removed")
        self.assertEqual(added.read_bytes(), b"keep")
