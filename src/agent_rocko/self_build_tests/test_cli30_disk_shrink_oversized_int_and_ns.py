"""CLI30 regression tests: shrink.status survives oversized JSON integers and rejects out-of-range quoted timestamps."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import disk_shrink

GB = 10 ** 9
FILE_BYTES = 100 * GB
BASELINE = 10 * GB
USED = 40 * GB
BACK = FILE_BYTES - USED - BASELINE
BIG = "__CLI30_BIG__"
POSITIVE = "9" * 5000
NEGATIVE = "-9" + "9" * 4999
VALID_NS = ("0", "1700000000000000001", str((1 << 63) - 1))
INVALID_NS = (str(1 << 63), "9" * 24, "9" * 5000, "01", "0000000000000000001", "-1", "+1",
              "1700000000000000001 ", "\u0661\u0662\u0663")


def _status(**changes: object) -> dict:
    """A guardian report with one app disk that can give back 50 GB and a pending once request."""
    row = {"disk": "app", "file_bytes": FILE_BYTES, "baseline": BASELINE, "seconds": 120,
           "at_ns": 1700000000000000001, "shrunk_once": True, "outcome": "done", "text": "Shrunk."}
    row.update(changes.pop("row", {}))
    value = {"pending_once": {"disks": ["app"], "restart": False}, "automatic": "off",
             "bytes_per_second": 100_000_000, "written_at_ns": 1700000000000000002, "disks": [row]}
    value.update(changes)
    return value


def _text(value: dict, big: str = "") -> str:
    text = json.dumps(value)
    return text.replace(json.dumps(BIG), big) if big else text


class DiskShrinkOversizedIntAndNsTest(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.object(disk_shrink, "measure_used", lambda state_root, disks=disk_shrink.DISKS:
                                    {disk: USED for disk in disks})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _folder(self, text: str) -> Path:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        (folder / disk_shrink.STATUS).write_text(text, encoding="utf-8")
        environ = mock.patch.dict(os.environ, {"AGENT_ROCKO_SOURCE_UPDATE_ROOT": str(folder)})
        environ.start()
        self.addCleanup(environ.stop)
        return folder

    def _app_row(self, result: dict) -> dict:
        self.assertTrue(result["available"])
        self.assertIs(result["takes_requests"], True, "the whole shrink.status was rejected")
        self.assertEqual([row["disk"] for row in result["disks"]], ["app"])
        return result["disks"][0]

    def _assert_healthy(self, result: dict) -> dict:
        row = self._app_row(result)
        self.assertEqual(result["pending_once"], {"disks": ["app"], "restart": False, "taken": True})
        self.assertEqual(result["automatic"], "off")
        self.assertEqual(row["file_bytes"], FILE_BYTES)
        self.assertEqual(row["baseline"], BASELINE)
        self.assertEqual(row["used_bytes"], USED)
        self.assertEqual(row["can_come_back_bytes"], BACK)
        self.assertIs(row["choosable"], True)
        self.assertIs(row["pending"], True)
        return row

    def _request(self, folder: Path, **choice: object) -> dict:
        try:
            return disk_shrink.request(**choice)
        except ValueError as error:
            self.fail(f"request({choice}) was refused: {error}")

    def _assert_requests_succeed(self, text: str) -> None:
        folder = self._folder(text)
        result = self._request(folder, cancel=True)
        self.assertEqual((folder / disk_shrink.REQUEST).read_text(encoding="ascii"), "once none\n")
        self.assertIs(result["takes_requests"], True)
        self.assertIsNone(result["pending_once"])
        folder = self._folder(text)
        result = self._request(folder, disks=["app"])
        self.assertEqual((folder / disk_shrink.REQUEST).read_text(encoding="ascii"), "once app\n")
        self.assertEqual(result["pending_once"], {"disks": ["app"], "restart": False, "taken": False})

    def test_fixture_is_healthy_and_requests_succeed(self) -> None:
        self._folder(_text(_status()))
        result = disk_shrink.status()
        row = self._assert_healthy(result)
        self.assertEqual(result["bytes_per_second"], 100_000_000)
        self.assertEqual(result["written_at_ns"], "1700000000000000002")
        self.assertEqual(row["seconds"], 120)
        self.assertEqual(row["at_ns"], "1700000000000000001")
        self._assert_requests_succeed(_text(_status()))

    def test_oversized_integer_fields_read_as_unknown(self) -> None:
        cases = {"bytes_per_second": _status(bytes_per_second=BIG),
                 "written_at_ns": _status(written_at_ns=BIG),
                 "row seconds": _status(row={"seconds": BIG}),
                 "row at_ns": _status(row={"at_ns": BIG})}
        for big in (POSITIVE, NEGATIVE):
            for field, value in cases.items():
                with self.subTest(field=field, sign=big[0]):
                    text = _text(value, big)
                    self.assertIn(big, text)
                    self.assertLess(len(text.encode("utf-8")), disk_shrink.MAX_STATUS_BYTES)
                    self._folder(text)
                    result = disk_shrink.status()
                    row = self._assert_healthy(result)
                    if field == "bytes_per_second":
                        self.assertIsNone(result["bytes_per_second"])
                        self.assertIsNone(row["minutes"])
                    else:
                        self.assertEqual(result["bytes_per_second"], 100_000_000)
                    self.assertEqual(result["written_at_ns"],
                                     None if field == "written_at_ns" else "1700000000000000002")
                    self.assertEqual(row["seconds"], None if field == "row seconds" else 120)
                    self.assertEqual(row["at_ns"], None if field == "row at_ns" else "1700000000000000001")

    def test_oversized_integer_fields_keep_requests_working(self) -> None:
        cases = {"bytes_per_second": _status(bytes_per_second=BIG),
                 "written_at_ns": _status(written_at_ns=BIG),
                 "row seconds": _status(row={"seconds": BIG}),
                 "row at_ns": _status(row={"at_ns": BIG})}
        for big in (POSITIVE, NEGATIVE):
            for field, value in cases.items():
                with self.subTest(field=field, sign=big[0]):
                    self._assert_requests_succeed(_text(value, big))

    def test_quoted_timestamps_in_range_are_kept(self) -> None:
        for value in VALID_NS:
            with self.subTest(value=value):
                self._folder(_text(_status(written_at_ns=value, row={"at_ns": value})))
                result = disk_shrink.status()
                row = self._assert_healthy(result)
                self.assertEqual(result["written_at_ns"], value)
                self.assertEqual(row["at_ns"], value)

    def test_quoted_timestamps_out_of_range_read_as_unknown(self) -> None:
        for value in INVALID_NS:
            with self.subTest(value=value):
                self._folder(_text(_status(written_at_ns=value, row={"at_ns": value})))
                result = disk_shrink.status()
                row = self._assert_healthy(result)
                self.assertIsNone(result["written_at_ns"])
                self.assertIsNone(row["at_ns"])
                self.assertEqual(row["seconds"], 120)
                self.assertEqual(result["bytes_per_second"], 100_000_000)

    def test_damaged_status_files_still_fail_closed(self) -> None:
        oversized = _text(_status()) + " " * (disk_shrink.MAX_STATUS_BYTES + 1)
        for name, text in (("syntax", "{not json"), ("list", "[]"), ("oversized", oversized)):
            with self.subTest(name=name):
                folder = self._folder(text)
                result = disk_shrink.status()
                self.assertTrue(result["available"])
                self.assertIs(result["takes_requests"], False)
                self.assertEqual(result["disks"], [])
                with self.assertRaises(ValueError):
                    disk_shrink.request(cancel=True)
                self.assertFalse((folder / disk_shrink.REQUEST).exists())


if __name__ == "__main__":
    unittest.main()
