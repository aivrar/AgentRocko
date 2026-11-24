"""Source346a (baby step 6, AR's own logging): can logs.read paging give a row twice or miss one when the tool fit,
rows sharing one time and the limit combine?

Through the real service handler with the model's tool limit (tool_result_bytes = 64 KiB), on the index and on the
scan: made-up tasks with rows of random size (some near and over the fit), runs of rows sharing one time (shorter and
longer than a page, at a page's edge, cut by the fit), limits 1 to 1000 (40 and 47 among them), and rows written between
pages. Each task is read back with exactly next_until_ns until has_more is false; a page that says same_time_rows_left
is followed by the exact-time query its page_note names. Every row of the task when its first page was asked must come
exactly once, and on the index, page 1's task_extent.matching_rows must equal that count for a task not being written.
Fixed seeds; the counts go to a warning so the run's log keeps them.
"""

from __future__ import annotations

import collections
import json
import random
import time
import warnings

import pytest

from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.log_index import LogIndex
from agent_rocko.mediated_tool_contracts import MAX_MEDIATED_TOOL_RESULT_BYTES
from agent_rocko.operation_debug_log import OperationDebugLog

FIT = MAX_MEDIATED_TOOL_RESULT_BYTES
LIMITS = (1, 2, 3, 5, 10, 40, 47, 100, 1000)
SEEDS = (3461, 3462, 3463, 3464)
TASKS = 8
TIE_BYTES = 40 * 1024  # A run sharing one time stays readable by one exact-time query (the fit is 64 KiB).


class _Context:
    tool_result_bytes = FIT  # The model's path (mediated_application_services sets it).

    def cancelled(self):
        return False

    def deadline_expired(self):
        return False


def _details(rng: random.Random, small: bool = False) -> dict:
    roll = rng.random()
    if small:
        size = rng.randint(50, 900)
    elif roll < 0.70:
        size = rng.randint(50, 1500)
    elif roll < 0.90:
        size = rng.randint(2000, 10000)
    elif roll < 0.96:
        size = rng.randint(20000, 40000)
    else:
        size = rng.randint(62000, 64500)  # With the reply's own fields over the fit: answered as a stub.
    return {f"part{n}": "x" * min(4000, size - n * 4000) for n in range((size + 3999) // 4000)}  # 4096-char strings.


class World:
    """One log folder: the task rows and background rows, in runs that share one time, written in time order (or,
    with `jitter`, some single rows written up to three places later or earlier than their time, as emit's lock
    can)."""

    def __init__(self, root, seed: int, *, jitter: bool = False, ties: bool = True, small: bool = False):
        self.rng = rng = random.Random(seed)
        self.root = root
        root.mkdir(parents=True)
        self.path = root / "operations.jsonl"
        self.tasks = {f"wf-{seed}-{n}": {"limit": rng.choice(LIMITS), "written": rng.random() < 0.25}
                      for n in range(TASKS)}
        self.rows: dict[str, list[dict]] = collections.defaultdict(list)  # Task -> its rows (event_id, time).
        self.number = 0
        runs = []
        for task, facts in self.tasks.items():
            left = rng.randint(1, min(250, 25 * facts["limit"]))
            while left:
                length = 1
                if ties and rng.random() < 0.08:
                    limit = facts["limit"]
                    length = rng.choice([2, 3, max(1, limit - 1), limit, limit + 1, 2 * limit + 1, 46, 47, 48])
                length = min(length, left)
                runs.append([task] * length)
                left -= length
        runs += [[f"bg-{seed}-{rng.randrange(20)}"] for _ in range(400)]
        rng.shuffle(runs)
        now = time.time_ns() - 3600 * 10**9
        lines = []
        for run in runs:
            now += rng.randint(1, 5000)
            used = 0
            for task in run:
                record = self._record(task, now, small=small or len(run) > 1)
                size = len(json.dumps(record))
                if len(run) > 1 and used + size > TIE_BYTES:
                    break
                used += size
                lines.append(record)
        self.moved = 0
        if jitter:  # A row written up to three places after rows stamped later than it, or before older ones.
            for position in range(len(lines) - 4, -1, -1):
                if rng.random() < 0.1:
                    lines.insert(max(0, position + rng.choice((-3, -2, -1, 1, 2, 3))), lines.pop(position))
                    self.moved += 1
        with open(self.path, "w", encoding="utf-8") as out:
            for record in lines:
                out.write(json.dumps(record) + "\n")
                if record["correlation"]["workflow_id"] in self.tasks:
                    self.rows[record["correlation"]["workflow_id"]].append(record["event_id"])

    def _record(self, task: str, occurred: int, small: bool = False) -> dict:
        self.number += 1
        return {"event_id": f"e{self.number}", "occurred_at_ns": occurred, "level": "INFO", "component": "t",
                "event_type": "paging.row", "message": "a row", "correlation": {"workflow_id": task},
                "details": _details(self.rng, small)}

    def write_now(self, task: str, count: int) -> None:
        """Rows of a task written while it is being read (newer than every row before them)."""
        with open(self.path, "a", encoding="utf-8") as out:
            for _ in range(count):
                record = self._record(task, time.time_ns(), small=True)
                out.write(json.dumps(record) + "\n")
                self.rows[task].append(record["event_id"])


def _read_task(handler, world: World, task: str, *, model_mistake: bool = False) -> dict:
    """Page back through one task as the order says; returns the counts."""
    limit, written = world.tasks[task]["limit"], world.tasks[task]["written"]
    expected = list(world.rows[task])
    seen: collections.Counter = collections.Counter()
    facts = {"pages": 0, "exact_queries": 0, "exact_cut": 0, "held": 0, "stubs": 0, "fitted": 0, "stalled": False}
    payload = {"task_id": task, "limit": limit}
    first = None
    while True:
        result = handler(_Context(), payload)
        first = first or result
        facts["pages"] += 1
        records = result["records"]
        facts["held"] += result.get("held_for_next_page", 0)
        facts["stubs"] += sum(1 for row in records if row.get("row_too_large"))
        facts["fitted"] += 1 if result.get("fitted_to_tool_bytes") else 0
        if result.get("same_time_rows_left"):
            tied = records[0]["occurred_at_ns"]
            exact = handler(_Context(), {"task_id": task, "since_ns": tied, "until_ns": tied, "limit": 1000})
            facts["exact_queries"] += 1
            facts["exact_cut"] += 1 if exact["has_more"] else 0
            seen.update(row["event_id"] for row in exact["records"])
            seen.update(row["event_id"] for row in records if row["occurred_at_ns"] != tied)
        else:
            seen.update(row["event_id"] for row in records)
        if written:
            world.write_now(task, world.rng.randint(1, 3))
        if not result["has_more"]:
            break
        if "next_until_ns" not in result:
            facts["stalled"] = True
            break
        until = records[0]["occurred_at_ns"] if model_mistake else result["next_until_ns"]
        payload = {"task_id": task, "limit": limit, "until_ns": until}
        if facts["pages"] > 600:
            facts["stalled"] = True
            break
    facts.update(expected=len(expected), returned=sum(seen.values()),
                 repeated=sum(count - 1 for event_id, count in seen.items() if count > 1),
                 missed=sum(1 for event_id in expected if event_id not in seen),
                 foreign=sum(1 for event_id in seen if event_id not in set(expected)),
                 extent=(first["searched"].get("task_extent") or {}).get("matching_rows"),
                 source=first["searched"].get("source"), limit=limit, written=written)
    return facts


def _handler(world: World, path: str):
    main = OperationDebugLog(world.root)
    index = None
    if path == "index":
        index = LogIndex(world.root)
        index.start()
        deadline = time.monotonic() + 30
        while not index.status()["caught_up"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert index.catch_up(10)
    return build_log_application_service_binding(main, index=index).handler, index


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("path", ["index", "scan"])
def test_paging_with_next_until_ns_gives_every_row_exactly_once(tmp_path, seed, path):
    world = World(tmp_path / "logs", seed)
    handler, index = _handler(world, path)
    try:
        report = {task: _read_task(handler, world, task) for task in world.tasks}
    finally:
        if index is not None:
            index.stop()
    warnings.warn(f"Source346a paging {path} seed {seed}: " + json.dumps(report))
    for kind in ("held", "exact_queries", "fitted", "stubs"):  # Each hard case happened in this seed.
        assert sum(facts[kind] for facts in report.values()) > 0, kind
    for task, facts in report.items():
        assert facts["source"] == path, (task, facts)
        assert not facts["stalled"] and facts["exact_cut"] == 0, (task, facts)
        assert (facts["repeated"], facts["missed"], facts["foreign"]) == (0, 0, 0), (task, facts)
        if path == "index" and not facts["written"]:
            assert facts["extent"] == facts["expected"], (task, facts)


@pytest.mark.parametrize("seed", SEEDS)
def test_paging_the_scan_with_rows_written_out_of_time_order(tmp_path, seed):
    """emit stamps a row's time before it takes the log's lock, so two rows can land in the file out of time order.
    The index orders by time; the scan keeps each file's newest rows by time. Here rows move up to three places
    either way."""
    world = World(tmp_path / "logs", seed, jitter=True)
    handler, _ = _handler(world, "scan")
    report = {task: _read_task(handler, world, task) for task in world.tasks}
    warnings.warn(f"Source346a paging scan-jitter seed {seed} moved {world.moved}: " + json.dumps(report))
    assert world.moved > 0
    for task, facts in report.items():
        assert not facts["stalled"] and (facts["repeated"], facts["missed"], facts["foreign"]) == (0, 0, 0), (
            task, facts)


@pytest.mark.parametrize("path", ["index", "scan"])
def test_a_model_that_pages_with_the_oldest_time_itself_sees_one_row_again_per_page(tmp_path, path):
    """Not a fault of the service: until_ns set to the oldest row's occurred_at_ns (not next_until_ns, which is that
    minus 1) asks for that row again. With no shared times, exactly one row comes back again on each later page."""
    world = World(tmp_path / "logs", 3465, ties=False, small=True)  # Small rows: a page always holds two or more.
    for task in world.tasks:
        world.tasks[task].update(limit=40, written=False)
    handler, index = _handler(world, path)
    try:
        report = {task: _read_task(handler, world, task, model_mistake=True) for task in world.tasks}
    finally:
        if index is not None:
            index.stop()
    warnings.warn(f"Source346a model-mistake {path}: " + json.dumps(report))
    for task, facts in report.items():
        assert facts["missed"] == 0 and facts["repeated"] == facts["pages"] - 1, (task, facts)


# Source346a part 2: on the scan, a row written before two or more rows of its task stamped older than it.
def _edge_world(root, places: int):
    """One task's rows in file order: a, c, then `places` rows stamped older than c, then f (the newest); a row of
    another task between each. Read with limit = places, the window by file position holds the older rows and f, and
    c falls out of it while being newer than the page's oldest row."""
    root.mkdir(parents=True)
    base = time.time_ns() - 60 * 10**9
    rows = [("a", 1), ("c", 100)] + [(f"d{n}", 2 + n) for n in range(places)] + [("f", 200)]
    lines = []
    for number, (name, stamp) in enumerate(rows):
        lines.append({"event_id": name, "occurred_at_ns": base + stamp, "level": "INFO", "component": "t",
                      "event_type": "paging.row", "message": "a row", "correlation": {"workflow_id": "wf-edge"},
                      "details": {}})
        lines.append({"event_id": f"bg{number}", "occurred_at_ns": base + stamp + 1, "level": "INFO",
                      "component": "t", "event_type": "paging.row", "message": "a row",
                      "correlation": {"workflow_id": "bg"}, "details": {}})
    text = "".join(json.dumps(line) + "\n" for line in lines)
    (root / "operations.jsonl").write_text(text, encoding="utf-8")
    world = World.__new__(World)
    world.root, world.tasks = root, {"wf-edge": {"limit": places, "written": False}}
    world.rows = {"wf-edge": [name for name, _ in rows]}
    return world, [line for line in lines if line["correlation"]["workflow_id"] == "wf-edge"]


@pytest.mark.parametrize("places", [2, 3])
def test_paging_the_scan_keeps_a_row_written_before_older_stamped_rows_at_a_page_edge(tmp_path, places):
    world, _ = _edge_world(tmp_path / "logs", places)
    handler, _ = _handler(world, "scan")
    facts = _read_task(handler, world, "wf-edge")
    warnings.warn(f"Source346a scan page edge, {places} places: " + json.dumps(facts))
    assert facts["source"] == "scan" and not facts["stalled"], facts
    assert (facts["repeated"], facts["missed"], facts["foreign"]) == (0, 0, 0), facts


@pytest.mark.parametrize("places", [2, 3])
def test_tail_keeps_the_last_rows_written_unless_asked_for_the_newest_by_time(tmp_path, places):
    """tail's other callers (cli, observability, product_operations, native diagnostics) get exactly what they got
    before: the last rows written, in file order. Only newest_by_time (the logs.read scan) keeps the newest by time."""
    world, rows = _edge_world(tmp_path / "logs", places)
    log = OperationDebugLog(world.root)
    task = {"workflow_id": "wf-edge"}
    lines = [json.loads(line) for line in (world.root / "operations.jsonl").read_text(encoding="utf-8").splitlines()]
    for limit in (1, places, places + 1, len(rows)):  # First what every caller gets today (also on the old code).
        assert json.dumps(log.tail(limit=limit, correlation=task)) == json.dumps(rows[-limit:])
        assert json.dumps(log.tail(limit=limit)) == json.dumps(lines[-limit:])
    assert json.dumps(log.tail(limit=1000)) == json.dumps(lines)  # No filter: every row, in file order.
    for limit in (1, places, places + 1, len(rows)):
        by_time = sorted(rows, key=lambda row: row["occurred_at_ns"])[-limit:]
        assert json.dumps(log.tail(limit=limit, correlation=task, newest_by_time=True)) == json.dumps(by_time)
    for limit in (1, 3, 6, 8):  # 6 and 8 cut between two rows sharing one time: the one written last is kept.
        by_time = sorted(lines, key=lambda row: row["occurred_at_ns"])[-limit:]  # A stable sort: file order in ties.
        assert json.dumps(log.tail(limit=limit, newest_by_time=True)) == json.dumps(by_time)
    with pytest.raises(TypeError):
        log.tail(limit=1, newest_by_time=1)
