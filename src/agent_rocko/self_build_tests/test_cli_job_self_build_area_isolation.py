"""Wave 8: a self-build author's job area is its operation's own, and a job record survives concurrent writers.

Before, every self-build author step used the one area key "self-build", so two workflows whose author steps shared a
workload id (e.g. "author") shared one cli-jobs/<token>/<token> area: they raced on a fixed state.json.tmp, lost each
other's runs and could close a live run as "AR could not record how it ended". Now the first key is
"self-build:<operation id>" (falling back to the capsule, the plan, then a fresh id), still exactly two token levels
under cli-jobs, and every record write uses a temporary name of its own."""

import json
import os
import re
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko import cli_job_fabric
from agent_rocko.cli_job_fabric import (
    OwnToolsError,
    _area,
    _marker_area,
    _not_started,
    _read_state,
    _self_build_area_key,
    _write_state,
)

TOKEN = re.compile(r"^[0-9a-f]{16}$")
SPEC = {"workload_id": "author", "capsule_id": "capsule-author", "plan_id": "plan-1"}


def _context(operation_id):
    return (SimpleNamespace(operation_id=operation_id), object())


class _Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cli = SimpleNamespace(owner=SimpleNamespace(root=str(self.root)),
                                   adapter=SimpleNamespace(provider_name="test-provider"))
        self.jobs_root = self.root / "cli-jobs"

    def author_areas(self, job_contexts, *, capsule_id="capsule-author", spec=SPEC):
        """The area run_self_build_author gives each job_context, all started at once, same workload id."""
        seen, errors = {}, []
        barrier = threading.Barrier(len(job_contexts))

        def fake_job(fabric, *, area, job_context, **_):
            seen[id(job_context)] = area
            return "done"

        def run(job_context):
            try:
                barrier.wait(5)
                cli_job_fabric.run_self_build_author(
                    None, executor=None, capsule_id=capsule_id, spec=spec, request=None, prompt="p",
                    job_context=job_context)
            except BaseException as error:  # pragma: no cover - reported below
                errors.append(error)

        with mock.patch.object(cli_job_fabric, "cli_route_executor", return_value=self.cli), \
                mock.patch.object(cli_job_fabric, "_wait_for_author_self_index", return_value=None), \
                mock.patch.object(cli_job_fabric, "_author_job", side_effect=fake_job):
            threads = [threading.Thread(target=run, args=(context,)) for context in job_contexts]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        self.assertEqual(errors, [])
        return [seen[id(context)] for context in job_contexts]

    def assert_two_token_levels(self, area):
        self.assertEqual(area.parent.parent, self.jobs_root)
        self.assertRegex(area.parent.name, TOKEN)
        self.assertRegex(area.name, TOKEN)


class SelfBuildAreaIsolationTest(_Case):
    def test_distinct_operations_with_same_workload_get_distinct_two_level_areas(self):
        area_a, area_b = self.author_areas([_context("workflow-a-r0"), _context("workflow-b-r0")])
        self.assertNotEqual(area_a, area_b)
        self.assertNotEqual(area_a.parent, area_b.parent)
        self.assertEqual(area_a.name, area_b.name)  # The same step key; only the operation key differs.
        for area, operation in ((area_a, "workflow-a-r0"), (area_b, "workflow-b-r0")):
            self.assert_two_token_levels(area)
            names = json.loads((area / "names.json").read_text(encoding="utf-8"))
            self.assertEqual(names, {"experiment_id": "self-build:" + operation, "for": "workload-author"})
        running = self.jobs_root / "running"
        running.mkdir()
        for label, area in (("a", area_a), ("b", area_b)):
            marker = running / f"{area.parent.name}-{area.name}-{label}.json"
            marker.write_text(json.dumps({"area": str(area)}), encoding="utf-8")
            self.assertEqual(_marker_area(marker, self.jobs_root), area)

    def test_same_operation_reuses_the_same_area(self):
        first, second = self.author_areas([_context("workflow-a-r0"), _context("workflow-a-r0")])
        self.assertEqual(first, second)
        self.assert_two_token_levels(first)
        retry = _area(self.cli, _self_build_area_key(_context("workflow-a-r0"), capsule_id="other", spec=SPEC),
                      "workload-author")
        self.assertEqual(retry, first)

    def test_not_started_row_goes_to_the_operations_own_area(self):
        refused = OwnToolsError("self_build_refused", "refused")
        with mock.patch.object(cli_job_fabric, "cli_route_executor", return_value=self.cli), \
                mock.patch.object(cli_job_fabric, "_wait_for_author_self_index", return_value=None), \
                mock.patch.object(cli_job_fabric, "_author_job", side_effect=refused):
            with self.assertRaises(OwnToolsError):
                cli_job_fabric.run_self_build_author(None, executor=None, capsule_id="capsule-author", spec=SPEC,
                                                     request=None, prompt="p", job_context=_context("op-x"))
        area = _area(self.cli, "self-build:op-x", "workload-author")
        runs = _read_state(area)["runs"]
        self.assertEqual([(run["role"], run["code"], run["not_started"]) for run in runs],
                         [("author", "self_build_refused", True)])
        self.assertFalse((self.jobs_root / cli_job_fabric._token("self-build")).exists())


class SelfBuildAreaKeyFallbackTest(unittest.TestCase):
    def test_operation_id_first(self):
        self.assertEqual(_self_build_area_key(_context("op-1"), capsule_id="cap", spec=SPEC), "self-build:op-1")
        direct = SimpleNamespace(operation_id="op-2")
        self.assertEqual(_self_build_area_key(direct, capsule_id="cap", spec=SPEC), "self-build:op-2")

    def test_falls_back_to_capsule_then_plan_then_fresh_id(self):
        for job_context in (None, (), (SimpleNamespace(),), (SimpleNamespace(operation_id=""),),
                            (SimpleNamespace(operation_id=7),), SimpleNamespace()):
            with self.subTest(job_context=job_context):
                self.assertEqual(_self_build_area_key(job_context, capsule_id="cap", spec=SPEC), "self-build:cap")
                self.assertEqual(_self_build_area_key(job_context, capsule_id="", spec=SPEC), "self-build:plan-1")
        fresh = {_self_build_area_key(None, capsule_id="", spec=spec) for spec in (None, {}, {"plan_id": ""}, [1])}
        self.assertEqual(len(fresh), 4)
        for key in fresh:
            self.assertRegex(key, r"^self-build:[0-9a-f]{32}$")


class JobRecordConcurrencyTest(_Case):
    def setUp(self):
        super().setUp()
        self.area = _area(self.cli, "self-build:op-1", "workload-author")

    def leftovers(self):
        return sorted(path.name for path in self.area.glob("state.*.tmp"))

    @unittest.skipIf(os.name == "nt", "Windows refuses concurrent renames onto one file; AR's jobs run on Linux")
    def test_concurrent_writes_never_fail_and_leave_one_whole_record(self):
        errors, barrier = [], threading.Barrier(8)

        def writer(number):
            try:
                barrier.wait(5)
                for round_ in range(20):
                    _write_state(self.area, {"copy": None, "runs": [{"run": round_, "writer": number}]})
            except BaseException as error:  # pragma: no cover - reported below
                errors.append(error)

        threads = [threading.Thread(target=writer, args=(number,)) for number in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(errors, [])
        state = _read_state(self.area)
        self.assertEqual(len(state["runs"]), 1)
        self.assertIn(state["runs"][0]["writer"], range(8))
        self.assertEqual(self.leftovers(), [])
        self.assertFalse((self.area / "state.json.tmp").exists())

    def test_failed_replace_removes_its_temporary_file(self):
        _write_state(self.area, {"copy": None, "runs": [{"run": 1}]})
        with mock.patch.object(cli_job_fabric.os, "replace", side_effect=OSError("replace refused")):
            with self.assertRaises(OSError):
                _write_state(self.area, {"copy": None, "runs": [{"run": 2}]})
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(_read_state(self.area)["runs"], [{"run": 1}])

    def test_concurrent_not_started_rows_are_all_kept(self):
        errors, barrier = [], threading.Barrier(8)

        def stopper(number):
            try:
                barrier.wait(5)
                for round_ in range(5):  # 40 rows: within MAX_RUNS_KEPT, so the trim keeps them all.
                    _not_started(self.area, "author", "test-provider", f"w{number}-{round_}",
                                 OwnToolsError("cli_job_failed", "stopped"))
            except BaseException as error:  # pragma: no cover - reported below
                errors.append(error)

        with mock.patch.object(cli_job_fabric, "note_failure", side_effect=AssertionError("row not written")):
            threads = [threading.Thread(target=stopper, args=(number,)) for number in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
        self.assertEqual(errors, [])
        runs = _read_state(self.area)["runs"]
        self.assertLessEqual(len(runs), cli_job_fabric.MAX_RUNS_KEPT)
        self.assertEqual(sorted(run["run"] for run in runs), list(range(1, 41)))
        self.assertEqual({run["operation"] for run in runs},
                         {f"w{number}-{round_}" for number in range(8) for round_ in range(5)})
        self.assertEqual(self.leftovers(), [])


if __name__ == "__main__":
    unittest.main()
