"""Wave 7 (Track 2): two faults seen live on Boot #1 and Boot #2.

1. Broker retention (GlobalResourceBroker.prune_retention) deletes old released, expired and revoked lease rows. A
   finished workflow's saved operation still names those leases, so the controller's projection raised
   GlobalResourceLeaseRejected ("unknown lease_id") on every dispatcher scan: the workflow was never settled and
   orchestrator.workflow.runtime_failed was written for it every ~5 seconds. The runtime now proves a missing lease
   is pruned terminal history (and only then counts it as released), and a scanned workflow whose check still fails
   is reported once, then retried on a growing delay, at once on a new head or fresh work.
2. A log line with bytes that are not UTF-8 was dropped by the log index as row:UnicodeDecodeError. It is now read
   with U+FFFD in their place and kept as valid UTF-8, so search() and failures() read it back.
"""
from __future__ import annotations

import gzip
import json
import sqlite3
import threading
import time

import pytest

from agent_rocko import log_index as li
from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
from agent_rocko.log_index import LogIndex
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _block_worker, _clear, _completion_events, _request, _until

DAY_NS = 86_400 * 10**9
FAILED = "orchestrator.workflow.runtime_failed"


class _Log:
    def __init__(self):
        self.rows, self.lock = [], threading.Lock()

    def emit(self, **row):
        with self.lock:
            self.rows.append(row)

    def of(self, event_type, workflow_id=None):
        with self.lock:
            return [row for row in self.rows if row["event_type"] == event_type
                    and (workflow_id is None or row["correlation"].get("workflow_id") == workflow_id)]


def _finished(tmp_path, monkeypatch, status):
    """A workflow run to `status` by a real runtime, its completion receipt written and every lease released."""
    scenario = _Scenario(tmp_path, mode="provider_failure" if status == "blocked" else "approved")
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    gate = None
    if status == "cancelled":
        entered, gate, _calls = _block_worker(monkeypatch, scenario)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, "w7-run")
        if gate is not None:
            assert entered.wait(10)
            scenario.control("cancel")
            gate.set()
        completion = _until(lambda: runtime.completion(scenario.workflow_id), timeout=30)
        assert completion["status"] == status
        assert runtime.stop(timeout_seconds=10)["clean"]
    finally:
        if gate is not None:
            gate.set()
        runtime.stop(timeout_seconds=10)
    _clear(scenario.broker)
    return scenario, completion


def _saved(scenario):
    state = scenario.controller._journal(scenario.workflow_id).snapshot()
    return scenario.controller._saved(state["rounds"][-1]["operation_id"])


def _leases(scenario):
    leases = [w["lease_id"] for w in _saved(scenario)["operation"]["workloads"] if w.get("lease_id")]
    assert leases, "the workflow's operation must name workload leases"
    return leases


def _prune(scenario):
    result = scenario.broker.prune_retention(now_ns=time.time_ns() + 30 * DAY_NS, max_passes=100,
                                             pass_pause_seconds=0)
    assert result["deleted"]["workloads"] > 0
    return result


def _broker_db(scenario):
    return sqlite3.connect(scenario.broker.database_path)


def _scans(runtime):
    calls = []
    page = runtime._directory_page

    def counted(*args, **kwargs):
        calls.append(args[2] if len(args) > 2 else kwargs.get("required_event_type"))
        return page(*args, **kwargs)

    runtime._directory_page = counted
    return calls


@pytest.mark.parametrize("status", ["accepted", "blocked", "cancelled"])
def test_finished_workflow_with_pruned_leases_settles_without_failures(tmp_path, monkeypatch, status):
    scenario, expected = _finished(tmp_path, monkeypatch, status)
    workflow_id = scenario.workflow_id
    leases = _leases(scenario)
    _prune(scenario)
    for lease_id in leases:
        with pytest.raises(GlobalResourceLeaseRejected):
            scenario.broker.lease_view(lease_id)
    # The controller's own projection still rejects the unknown lease: the live fault's cause.
    with pytest.raises(GlobalResourceLeaseRejected):
        scenario.controller.read(workflow_id)
    log = _Log()
    runtime = BoundedWorkflowRuntime(scenario.controller, operation_log=log)
    assert runtime._pruned_lease_ids(_saved(scenario)) == frozenset(leases)
    assert runtime.completion(workflow_id) == expected
    assert runtime._read(workflow_id)["resource_status"] == "clear"
    assert runtime._eligible(workflow_id, directory_head=(7, "head")) is False
    assert runtime._settled[workflow_id] == (7, "head")
    scans = _scans(runtime)
    try:
        runtime.start()
        _until(lambda: log.of("orchestrator.workflow.first_scan"), timeout=30)
        seen = len(scans)
        _until(lambda: len(scans) >= seen + 1, timeout=15)  # One more scan pass after the first.
        assert log.of(FAILED) == []
        assert runtime.snapshot()["failures"] == []
        with runtime._hint_lock:
            assert workflow_id in runtime._settled
        assert runtime.snapshot()["active_count"] == 0
    finally:
        assert runtime.stop(timeout_seconds=10)["clean"]
    assert len(_completion_events(runtime, workflow_id)) == 1  # No second receipt.
    _clear(scenario.broker)


def test_missing_lease_without_retention_still_fails_closed(tmp_path, monkeypatch):
    scenario, _expected = _finished(tmp_path, monkeypatch, "accepted")
    lease_id = _leases(scenario)[0]
    with _broker_db(scenario) as db:  # Removed by hand, not by retention: no pruned floor is recorded.
        db.execute("DELETE FROM global_resource_events WHERE lease_id=?", (lease_id,))
        db.execute("DELETE FROM global_resource_workloads WHERE lease_id=?", (lease_id,))
        assert db.execute("SELECT COUNT(*) FROM global_resource_retention").fetchone()[0] == 0
    db.close()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    assert runtime._pruned_lease_ids(_saved(scenario)) == frozenset()
    with pytest.raises(GlobalResourceLeaseRejected):
        runtime.completion(scenario.workflow_id)
    with pytest.raises(GlobalResourceLeaseRejected):
        runtime._eligible(scenario.workflow_id, directory_head=(1, "h"))
    assert scenario.workflow_id not in runtime._settled


def test_only_proven_pruned_leases_are_counted_released(tmp_path, monkeypatch):
    scenario, _expected = _finished(tmp_path, monkeypatch, "accepted")
    leases = _leases(scenario)
    kept = leases[0]
    with _broker_db(scenario) as db:  # One workload lease is still active: retention never removes it.
        db.execute("UPDATE global_resource_workloads SET status='active', terminal_at_ns=NULL, "
                   "terminal_reason=NULL WHERE lease_id=?", (kept,))
    db.close()
    _prune(scenario)
    assert scenario.broker.lease_view(kept).status == "active"
    assert kept in {view.receipt.lease_id for view in scenario.broker.active_leases()}
    runtime = BoundedWorkflowRuntime(scenario.controller)
    saved = _saved(scenario)
    assert runtime._pruned_lease_ids(saved) == frozenset(leases[1:])
    # The active lease is still checked: a finished workflow holding it is not clear and never settles.
    assert runtime._read(scenario.workflow_id)["resource_status"] == "cleanup_required"
    with pytest.raises(ValueError, match="conflicting workflow completion"):
        runtime.completion(scenario.workflow_id)
    with pytest.raises(ValueError):
        runtime._eligible(scenario.workflow_id, directory_head=(1, "h"))
    assert scenario.workflow_id not in runtime._settled
    # Forged or never-issued ids for pruned history are not accepted either.
    pruned = next(w for w in saved["operation"]["workloads"] if w.get("lease_id") in leases[1:])
    token = pruned["fencing_token"]
    with _broker_db(scenario) as db:
        issued = db.execute("SELECT next_fencing_token FROM global_resource_meta").fetchone()[0]
    db.close()
    digest = pruned["lease_id"][-16:]
    forged = [
        {**pruned, "fencing_token": token + 1},  # The id's token and the saved token differ.
        {**pruned, "lease_id": f"resource-lease-{issued + 5:016x}-{digest}", "fencing_token": issued + 5},
        {**pruned, "lease_id": "not-a-broker-lease", "fencing_token": token},
    ]
    assert runtime._pruned_lease_ids({"operation": {"workloads": forged}}) == frozenset()
    # A live lease admitted now has its row: it is never taken for pruned history.
    outcome = scenario.broker.admit(_request(scenario, scenario.workflow_id), now_ns=time.time_ns())
    assert outcome.admitted
    live = {**pruned, "lease_id": outcome.receipt.lease_id, "fencing_token": outcome.receipt.fencing_token}
    assert runtime._pruned_lease_ids({"operation": {"workloads": [live]}}) == frozenset()
    scenario.broker.release(lease_id=outcome.receipt.lease_id, fencing_token=outcome.receipt.fencing_token,
                            owner_instance_id=outcome.receipt.request.owner_instance_id,
                            operation_id=outcome.receipt.request.operation_id, now_ns=time.time_ns(),
                            reason="fixture_cleanup")


def test_pruned_lease_proof_reads_retained_events_in_one_batched_query(tmp_path, monkeypatch):
    import agent_rocko.orchestration_workflow_runtime as runtime_module

    scenario, _expected = _finished(tmp_path, monkeypatch, "accepted")
    leases = _leases(scenario)
    assert len(leases) >= 2
    _prune(scenario)
    saved = _saved(scenario)
    retained = leases[0]
    with _broker_db(scenario) as db:  # A retained broker event still names this lease.
        revision = db.execute("SELECT COALESCE(MAX(revision), 0) FROM global_resource_events").fetchone()[0]
        db.execute("INSERT INTO global_resource_events (revision, occurred_at_ns, event_type, request_id, lease_id, "
                   "payload_json, payload_sha256) VALUES (?, 1, 'released', 'w7-request', ?, x'7b7d', 'x')",
                   (revision + 10_000, retained))
    db.close()
    # A live lease keeps its workload row: it is ruled out before the events lookup.
    outcome = scenario.broker.admit(_request(scenario, scenario.workflow_id), now_ns=time.time_ns())
    assert outcome.admitted
    template = next(w for w in saved["operation"]["workloads"] if w.get("lease_id") == leases[1])
    live = {**template, "lease_id": outcome.receipt.lease_id, "fencing_token": outcome.receipt.fencing_token}
    workloads = {"operation": {"workloads": [*saved["operation"]["workloads"], live]}}
    runtime = BoundedWorkflowRuntime(scenario.controller)
    statements: list[str] = []
    connect = scenario.broker._connect

    def traced():
        connection = connect()
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(scenario.broker, "_connect", traced)
    assert runtime._pruned_lease_ids(workloads) == frozenset(leases[1:])
    events = [sql for sql in statements if "global_resource_events" in sql]
    assert len(events) == 1, events
    assert events[0].startswith("SELECT DISTINCT lease_id FROM global_resource_events WHERE lease_id IN (")
    assert all(lease_id in events[0] for lease_id in leases) and live["lease_id"] not in events[0]
    # Only a live lease: no events lookup at all.
    statements.clear()
    assert runtime._pruned_lease_ids({"operation": {"workloads": [live]}}) == frozenset()
    assert not [sql for sql in statements if "global_resource_events" in sql]
    # Chunked lookups give the same exact set.
    monkeypatch.setattr(runtime_module, "_PRUNED_LEASE_CHUNK", 1)
    statements.clear()
    assert runtime._pruned_lease_ids(workloads) == frozenset(leases[1:])
    assert len([sql for sql in statements if "global_resource_events" in sql]) == len(leases)
    monkeypatch.setattr(scenario.broker, "_connect", connect)
    scenario.broker.release(lease_id=outcome.receipt.lease_id, fencing_token=outcome.receipt.fencing_token,
                            owner_instance_id=outcome.receipt.request.owner_instance_id,
                            operation_id=outcome.receipt.request.operation_id, now_ns=time.time_ns(),
                            reason="fixture_cleanup")


def test_repeated_scan_failure_is_reported_once_then_backs_off(tmp_path, monkeypatch):
    scenario, _expected = _finished(tmp_path, monkeypatch, "accepted")
    workflow_id = scenario.workflow_id
    _prune(scenario)
    log = _Log()
    runtime = BoundedWorkflowRuntime(scenario.controller, operation_log=log)
    # Unproven missing leases (as if the proof failed): the check raises the controller's rejection.
    runtime._pruned_lease_ids = lambda saved: frozenset()
    with pytest.raises(GlobalResourceLeaseRejected):
        runtime._eligible(workflow_id, directory_head=(1, "h"))

    # The real dispatcher: the first pass reports it once; the next passes at the same head do not.
    scans = _scans(runtime)
    try:
        runtime.start()
        _until(lambda: log.of("orchestrator.workflow.first_scan"), timeout=30)
        seen = len(scans)
        _until(lambda: len(scans) >= seen + 2, timeout=20)  # Both scans ran again (5 s apart).
        failed = log.of(FAILED, workflow_id)
        assert len(failed) == 1, failed
        details = failed[0]["details"]
        assert details["error_type"] == "GlobalResourceLeaseRejected"
        assert details["scan_decision"] == "retry_later"
        assert (details["retry_attempt"], details["retry_in_seconds"]) == (1, 60)
        assert workflow_id not in runtime._settled
    finally:
        assert runtime.stop(timeout_seconds=10)["clean"]
    assert runtime._scan_retry == {}  # stop() clears the retry hints.

    # Step by step, without the dispatcher thread.
    with runtime._lock:
        runtime._state = "running"
    head, moved = (5, "h1"), (6, "h2")

    def check(directory_head=head):
        runtime._enqueue(workflow_id, directory_head=directory_head)
        runtime._launch_pending()
        return log.of(FAILED, workflow_id)

    before = len(log.of(FAILED, workflow_id))
    assert len(check()) == before + 1
    assert runtime._scan_retry_waiting(workflow_id, head)
    # A new head is checked at once.
    assert not runtime._scan_retry_waiting(workflow_id, moved)
    assert workflow_id not in runtime._scan_retry
    assert len(check(moved)) == before + 2
    # The same head after its delay: checked again, reported, and the next delay is longer.
    with runtime._hint_lock:
        runtime._scan_retry[workflow_id] = (moved, 1, 0.0)
    assert not runtime._scan_retry_waiting(workflow_id, moved)
    failed = check(moved)
    assert len(failed) == before + 3
    assert (failed[-1]["details"]["retry_attempt"], failed[-1]["details"]["retry_in_seconds"]) == (2, 300)
    assert runtime._scan_retry_waiting(workflow_id, moved)
    # Fresh work clears the delay and is always reported.
    runtime._enqueue(workflow_id)
    assert workflow_id not in runtime._scan_retry
    runtime._launch_pending()
    assert len(log.of(FAILED, workflow_id)) == before + 4
    assert workflow_id not in runtime._scan_retry
    # The hint map stays bounded.
    runtime.operation_log = None
    error = GlobalResourceLeaseRejected("unknown lease_id")
    for number in range(4200):
        runtime._scan_check_failed(f"bounded-{number}", (1, "h"), error)
    assert len(runtime._scan_retry) <= 4096
    with runtime._lock:
        runtime._state = "new"
    runtime.stop(timeout_seconds=1)
    assert runtime._scan_retry == {}


# ---- Issue 2: the log index and bytes that are not UTF-8.

def _row(number, message="row", level="INFO", **extra):
    return {"event_id": f"w7-{number:04d}", "occurred_at_ns": time.time_ns() - 3600 * 10**9 + number * 1000,
            "event_type": "w7.row", "level": level, "component": "t", "message": message, "correlation": {},
            **extra}


def _line(record, bad=b"", ending=b"\n"):
    """One JSON line; the marker inside its message is replaced by `bad` (raw bytes, valid or not)."""
    return json.dumps(record, ensure_ascii=False).encode("utf-8").replace(b"@@", bad) + ending


def _bad_row(number, bad, ending=b"\n"):
    record = _row(number, message="bad @@ bytes", level="ERROR",
                  failure={"kind": "resource", "code": "W7Bad", "words": "Bad bytes row"})
    return _line(record, bad, ending)


def _counted(index):
    counts = {}
    original = index._count

    def count(where, error):
        key = f"{where}:{type(error).__name__}"
        counts[key] = counts.get(key, 0) + 1
        original(where, error)

    index._count = count
    return counts


def _file_row(index, name):
    db = sqlite3.connect(index.path)
    try:
        return db.execute("SELECT offset, complete FROM files WHERE name=?", (name,)).fetchone()
    finally:
        db.close()


def _search(index):
    found, _more, _late = index.search(stores=["main"], since_ns=None, until_ns=None, limit=100)
    return found


def test_rows_with_bytes_that_are_not_utf8_are_indexed_and_read_back(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    content = b"".join([
        _line(_row(1, "first")),
        _bad_row(2, b"\xff"),
        _bad_row(3, b"\x80\xfe"),
        _bad_row(4, b"\xe2\x82", ending=b"\r\n"),  # A cut multi-byte character, CRLF.
        b"\x00\xff\xfe not json at all \x80\n",  # Garbage: still skipped, as malformed JSON.
        _line(_row(5, "after €")),
    ])
    (root / "operations.jsonl").write_bytes(content)
    index = LogIndex(root)
    counts = _counted(index)
    index.run_pass()
    assert counts == {"row:JSONDecodeError": 1}, counts
    found = {row["event_id"]: row for row in _search(index)}
    assert sorted(found) == ["w7-0001", "w7-0002", "w7-0003", "w7-0004", "w7-0005"]
    assert found["w7-0002"]["message"] == "bad � bytes"
    assert found["w7-0003"]["message"] == "bad �� bytes"
    assert "�" in found["w7-0004"]["message"]
    assert found["w7-0005"]["message"] == "after €"
    counts_by, rows = index.failures(stores=["main"], since_ns=None, until_ns=None, limit=10)
    assert counts_by["total"] == 3
    assert sorted(row["event_id"] for row in rows) == ["w7-0002", "w7-0003", "w7-0004"]
    assert all("�" in row["message"] for row in rows)
    # The search on the message text finds the replaced row too.
    hits, _more, _late = index.search(stores=["main"], since_ns=None, until_ns=None, limit=10, contains="bad �")
    assert {row["event_id"] for row in hits} == {"w7-0002", "w7-0003", "w7-0004"}
    assert _file_row(index, "operations.jsonl") == (len(content), 0)  # Read to the last whole line.
    # Appended lines are read from the exact offset.
    with open(root / "operations.jsonl", "ab") as stream:
        stream.write(_bad_row(6, b"\xc3") + _line(_row(7, "last")))
    index.run_pass()
    assert counts == {"row:JSONDecodeError": 1}, counts
    assert {"w7-0006", "w7-0007"} <= {row["event_id"] for row in _search(index)}
    assert _file_row(index, "operations.jsonl")[0] == (root / "operations.jsonl").stat().st_size


def _chunked_content(chunk):
    """Lines (each shorter than a chunk) where a chunk boundary falls inside a cut sequence of a bad row and inside a
    valid three-byte character of a good row."""
    body = []
    for number in range(10, 40):
        if number % 3 == 0:
            body.append(_bad_row(number, b"\xe2\x82\xff\xe2\x82", ending=b"\r\n" if number % 2 else b"\n"))
        elif number % 7 == 0:
            body.append(b"\xff\xfe\xfd garbage line \xe2\x82\n")
        else:
            body.append(_line(_row(number, "euro €€€ sign")))
    body = b"".join(body)
    for pad in range(chunk):
        head = _line(_row(1, "p" * (pad // 2))) + _line(_row(2, "p" * (pad - pad // 2)))
        content = head + body
        cuts = range(chunk, len(content), chunk)
        bad_split = any(content[cut - 1:cut + 1] in {b"\xe2\x82", b"\x82\xff"} for cut in cuts)
        euro_split = any(content[cut - 1:cut + 1] in {b"\xe2\x82", b"\x82\xac"}
                         and b"euro" in content[content.rfind(b"\n", 0, cut) + 1:cut] for cut in cuts)
        if bad_split and euro_split:
            return content
    raise AssertionError("no padding puts a chunk boundary inside both sequences")


@pytest.mark.parametrize("kind", ["plain", "gz"])
def test_bad_bytes_across_chunk_boundaries_keep_exact_offsets(tmp_path, monkeypatch, kind):
    chunk = 256
    monkeypatch.setattr(li, "CHUNK_BYTES", chunk)
    monkeypatch.setattr(li, "BACKFILL_PAUSE_SECONDS", 0)
    content = _chunked_content(chunk)
    assert max(len(line) for line in content.splitlines(keepends=True)) < chunk
    root = tmp_path / "logs"
    root.mkdir()
    if kind == "gz":
        name = "operations.20261121T100000000000Z.00000000.jsonl.gz"
        (root / name).write_bytes(gzip.compress(content))
    else:
        name = "operations.jsonl"
        (root / name).write_bytes(content)
    index = LogIndex(root)
    counts = _counted(index)
    index.run_pass()
    expected, garbage = [], 0
    for line in content.splitlines():
        if not line.strip():
            continue
        try:
            expected.append(json.loads(line.decode("utf-8", errors="replace"))["event_id"])
        except ValueError:
            garbage += 1
    assert garbage > 0 and len(expected) > 20
    assert counts == {"row:JSONDecodeError": garbage}, counts
    assert "row:UnicodeDecodeError" not in index._failures
    found = _search(index)
    assert sorted(row["event_id"] for row in found) == sorted(expected)
    assert all("�" in row["message"] for row in found if row["level"] == "ERROR")
    assert all(row["message"] == "euro €€€ sign" for row in found
               if row["message"].startswith("euro"))
    assert _file_row(index, name) == (len(content), 1 if kind == "gz" else 0)
    _counts, failure_rows = index.failures(stores=["main"], since_ns=None, until_ns=None, limit=100)
    assert sorted(row["event_id"] for row in failure_rows) == sorted(
        row["event_id"] for row in found if row["level"] == "ERROR")
