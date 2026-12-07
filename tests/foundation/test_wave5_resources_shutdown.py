"""Wave 5 Track B: resource startup, pressure, IO budget and shutdown ordering."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import inspect
import sqlite3
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent_rocko import cli
from agent_rocko import host_resource_pressure as pressure
from agent_rocko import startup_database_prefetch as warm
from agent_rocko.distro_containment import (
    SHUTDOWN_PHASE_ACTIVITIES,
    DistroProcessContainment,
    DistroShutdownCoordinator,
    shutdown_phase,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_configuration import GlobalResourceConfiguration
from agent_rocko.global_work_scheduler import admit_ready_frontier
from agent_rocko.harness_event_store import HarnessEventStoreError
from agent_rocko.orchestration_workflow_runtime import (
    WORKFLOW_SHUTDOWN_TIMEOUT_SECONDS,
    BoundedWorkflowRuntime,
    WorkflowRuntimeShutdownParticipant,
    _Job,
)
from agent_rocko.product_resource_policy import (
    DEFAULT_PHASE_IO_BYTES_PER_SECOND,
    DEFAULT_TOTAL_IO_BYTES_PER_SECOND,
    LEGACY_PHASE_IO_BYTES_PER_SECOND,
    LEGACY_TOTAL_IO_BYTES_PER_SECOND,
    ProductHostCapacity,
    build_default_product_resource_configuration,
    upgrade_generated_io_budget,
)
from agent_rocko.workflow_completion_delivery import (
    WorkflowCompletionDelivery,
    WorkflowScanStopped,
    read_stream_until_stopped,
)
from tests.foundation.test_global_resource_broker import _budget, _request, _vector
from tests.foundation.test_global_work_scheduler import _graph
from tests.foundation.test_global_work_scheduler import _work as _scheduled_work
from tests.foundation.test_host_pressure_admission import heavy_request, sample
from tests.foundation.test_vme_video_encoders import EncoderRunner, _text_render_runtime

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging/linux/configure_resources.py"
MIB = 1024**2
DAY_NS = 86_400 * 10**9
CAPACITY = ProductHostCapacity(8_000, 16 * 1024**3, 128)


@pytest.fixture(autouse=True)
def _isolate_host_observation(monkeypatch):
    def unavailable(**_):
        raise OSError("host observation is outside these tests")

    monkeypatch.setattr("agent_rocko.product_resource_policy.observe_host_capacity_strictly", unavailable)
    monkeypatch.delenv("AGENT_ROCKO_RESOURCE_STARTUP_QUICK_CHECK", raising=False)


def _configure_module():
    specification = importlib.util.spec_from_file_location("agent_rocko_wave5_configure_resources", SCRIPT)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def _resource_files(tmp_path, module):
    output = tmp_path / "resources/config.json"
    database = tmp_path / "resources/global.sqlite3"
    with patch.object(module, "observe_product_host_capacity", return_value=CAPACITY):
        _, configuration = module.configure(output)
    GlobalResourceBroker(database, configuration.budget, broker_id=configuration.broker_id,
                         provider_quota_limits=configuration.provider_quota_limits)
    return output, database


def _traced_configure(module, *args, **kwargs):
    connect = sqlite3.connect
    queries = []

    def traced(*connect_args, **connect_kwargs):
        connection = connect(*connect_args, **connect_kwargs)
        connection.set_trace_callback(queries.append)
        return connection

    with patch.object(module.sqlite3, "connect", side_effect=traced):
        result = module.configure(*args, **kwargs)
    return result, queries


# 1. configure_resources: quick_check only when the journal is hot or forced.

def test_clean_journal_with_verified_hashes_skips_the_page_scan(tmp_path):
    module = _configure_module()
    output, database = _resource_files(tmp_path, module)
    (status, _), queries = _traced_configure(module, output, database=database)
    assert status == "reused"
    assert "PRAGMA quick_check(1)" not in queries
    # A zeroed PERSIST journal header and an empty WAL are still clean.
    (tmp_path / "resources/global.sqlite3-journal").write_bytes(bytes(512))
    (tmp_path / "resources/global.sqlite3-wal").write_bytes(b"")
    (status, _), queries = _traced_configure(module, output, database=database)
    assert "PRAGMA quick_check(1)" not in queries


@pytest.mark.parametrize("trigger", ["hot_journal", "argument", "environment"])
def test_hot_journal_or_an_explicit_request_still_runs_quick_check(tmp_path, monkeypatch, trigger):
    module = _configure_module()
    output, database = _resource_files(tmp_path, module)
    kwargs = {}
    if trigger == "hot_journal":
        monkeypatch.setattr(module, "_journal_is_clean", lambda _database: False)
    elif trigger == "argument":
        kwargs["force_integrity_check"] = True
    else:
        monkeypatch.setenv("AGENT_ROCKO_RESOURCE_STARTUP_QUICK_CHECK", "1")
    (status, _), queries = _traced_configure(module, output, database=database, **kwargs)
    assert status == "reused" and "PRAGMA quick_check(1)" in queries


def test_failed_configuration_proof_falls_back_to_quick_check(tmp_path):
    module = _configure_module()
    output, database = _resource_files(tmp_path, module)
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE global_resource_meta SET budget_sha256=? WHERE singleton=1", ("0" * 64,))
    connect = sqlite3.connect
    queries = []

    def traced(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.set_trace_callback(queries.append)
        return connection

    with patch.object(module.sqlite3, "connect", side_effect=traced):
        with pytest.raises(RuntimeError, match="hash mismatch"):
            module.configure(output, database=database)
    assert "PRAGMA quick_check(1)" in queries


@pytest.mark.parametrize("journal,wal,clean", [
    (None, None, True),
    (b"", None, True),
    (bytes(28) + b"rest-of-a-persisted-journal", None, True),
    (b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7" + bytes(20), None, False),
    (None, b"", True),
    (None, b"wal-frames", False),
])
def test_journal_state_detection(tmp_path, journal, wal, clean):
    database = tmp_path / "global.sqlite3"
    database.write_bytes(b"x")
    if journal is not None:
        (tmp_path / "global.sqlite3-journal").write_bytes(journal)
    if wal is not None:
        (tmp_path / "global.sqlite3-wal").write_bytes(wal)
    assert warm.database_journal_is_clean(database) is clean


# 2. Startup prefetch: a clean start does not read the whole database synchronously.

def _prefetch_fixture(tmp_path, size):
    resource = tmp_path / "resources"
    resource.mkdir()
    config = build_default_product_resource_configuration(CAPACITY)
    (resource / "config.json").write_bytes(config.to_json())
    database = resource / "global.sqlite3"
    database.write_bytes(b"x" * size)
    return database


def test_clean_start_prefetch_is_a_small_bounded_prefix_plus_a_kernel_hint(tmp_path, monkeypatch):
    database = _prefetch_fixture(tmp_path, 12 * MIB)
    monkeypatch.setattr(warm, "_available_memory_bytes", lambda: 8 * 1024**3)
    advised = []
    monkeypatch.setattr(warm.os, "posix_fadvise", lambda fd, offset, length, advice: advised.append(length),
                        raising=False)
    monkeypatch.setattr(warm.os, "POSIX_FADV_WILLNEED", 3, raising=False)
    reads = []
    real_read = warm.os.read

    def counted(descriptor, amount):
        reads.append(amount)
        return real_read(descriptor, amount)

    monkeypatch.setattr(warm.os, "read", counted)
    result = warm.prefetch_verified_startup_resources(tmp_path)
    assert result["journal"] == "clean" and result["advised"] is True
    assert result["bytes_read"] == warm.CLEAN_START_PREFETCH_BYTES < database.stat().st_size
    assert result["status"] == "partial" and result["capped_by"] == "size"
    assert sum(reads) == warm.CLEAN_START_PREFETCH_BYTES
    assert advised == [database.stat().st_size]


def test_clean_start_prefetch_deadline_is_short(tmp_path, monkeypatch):
    _prefetch_fixture(tmp_path, 12 * MIB)
    monkeypatch.setattr(warm, "_available_memory_bytes", lambda: 8 * 1024**3)
    clock = iter([0.0, 0.0, warm.CLEAN_START_PREFETCH_SECONDS + 0.01])
    monkeypatch.setattr(warm.time, "monotonic", lambda: next(clock))
    result = warm.prefetch_verified_startup_resources(tmp_path)
    assert result["capped_by"] == "deadline" and result["bytes_read"] == warm.PREFETCH_CHUNK_BYTES
    assert warm.CLEAN_START_PREFETCH_SECONDS < 1 < warm.PREFETCH_SECONDS


def test_hot_journal_keeps_the_full_bounded_prefetch(tmp_path, monkeypatch):
    database = _prefetch_fixture(tmp_path, 6 * MIB)
    (database.parent / "global.sqlite3-journal").write_bytes(b"\x01" * 64)
    monkeypatch.setattr(warm, "_available_memory_bytes", lambda: 8 * 1024**3)
    result = warm.prefetch_verified_startup_resources(tmp_path)
    assert result["journal"] == "hot"
    assert result["status"] == "prefetched" and result["bytes_read"] == 6 * MIB


def test_installed_runtime_still_calls_the_public_prefetch_without_arguments():
    source = (ROOT / "src/agent_rocko/installed_runtime.py").read_text(encoding="utf-8")
    assert "prefetch = prefetch_verified_startup_resources()" in source


# 3. Broker retention: bounded pruning of old terminal history only.

def _release(broker, receipt, now_ns):
    broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                   owner_instance_id=receipt.request.owner_instance_id,
                   operation_id=receipt.request.operation_id, now_ns=now_ns, reason="done")


def _admit(broker, name, at_ns, *, release=True):
    request = _request(name, operation_id="op-" + name, submitted_at_ns=at_ns, duration_ns=10**9)
    outcome = broker.admit(request, now_ns=at_ns)
    assert outcome.admitted, outcome.reason
    if release:
        _release(broker, outcome.receipt, at_ns + 1)
    return outcome.receipt


def _count(database, table, where="1"):
    with sqlite3.connect(database) as connection:
        return connection.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]


def test_retention_prunes_old_terminal_history_in_bounded_batches(tmp_path):
    database = tmp_path / "retention.sqlite3"
    broker = GlobalResourceBroker(database, _budget())
    now = time.time_ns()
    old = now - 10 * DAY_NS
    for index in range(5):
        _admit(broker, f"old-{index}", old + index * 10)
    _admit(broker, "recent", now - DAY_NS)
    active = _admit(broker, "old-active", old + 1_000, release=False)
    assert _count(database, "global_resource_workloads") == 7

    first = broker.prune_retention(now_ns=now, batch_limit=2)
    assert first["status"] == "pruned" and first["passes"] == 1
    assert 0 < first["deleted"]["events"] <= 2 and first["deleted"]["workloads"] <= 2

    rest = broker.prune_retention(now_ns=now, batch_limit=2, max_passes=100, pass_pause_seconds=0)
    remaining = {row for row, in sqlite3.connect(database).execute(
        "SELECT request_id FROM global_resource_workloads")}
    assert remaining == {"recent", "old-active"}
    assert broker.lease_view(active.lease_id).status == "active"
    report = broker.integrity_check()
    assert report["active_count"] == 1 and report["workload_count"] == 2
    assert rest["status"] in {"pruned", "idle"}
    assert broker.prune_retention(now_ns=now)["status"] == "idle"
    # History continues contiguously after the pruned prefix.
    _admit(broker, "after-prune", now)
    assert broker.integrity_check()["workload_count"] == 3


def test_retention_caps_terminal_rows_even_inside_the_window(tmp_path):
    database = tmp_path / "cap.sqlite3"
    broker = GlobalResourceBroker(database, _budget())
    now = time.time_ns()
    for index in range(6):
        _admit(broker, f"recent-{index}", now - DAY_NS + index * 10)
    result = broker.prune_retention(now_ns=now, max_terminal_workloads=2, max_events=0, max_passes=10,
                                    pass_pause_seconds=0)
    assert result["deleted"]["workloads"] == 4
    names = sorted(row for row, in sqlite3.connect(database).execute(
        "SELECT request_id FROM global_resource_workloads"))
    assert names == ["recent-4", "recent-5"]
    broker.integrity_check()


def test_retention_keeps_live_bindings_and_counting_quota_rows(tmp_path):
    database = tmp_path / "bindings.sqlite3"
    broker = GlobalResourceBroker(database, _budget())
    now = time.time_ns()
    old = now - 10 * DAY_NS
    done = _admit(broker, "done", old)
    reserved = _admit(broker, "reserved", old + 10)
    live = _admit(broker, "live-activity", old + 20)
    payload = b"{}"
    digest = hashlib.sha256(payload).hexdigest()
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.executemany(
            "INSERT INTO global_resource_activities VALUES(?,?,?,?,?)",
            [(done.lease_id, "kind", "a-1", payload, "stopped"),
             (live.lease_id, "kind", "a-2", payload, "active")])
        connection.executemany(
            "INSERT INTO global_provider_quota_reservations VALUES(?,?,?,?,?,?,?,?,?,?)",
            [(done.lease_id, "provider-a", old - 100, old - 1, 5, 0, 5, 0, "settled", old),
             (reserved.lease_id, "provider-a", old, now + DAY_NS, 5, 0, None, None, "reserved", None)])
        connection.executemany(
            "INSERT INTO global_provider_quota_events(occurred_at_ns,event_type,lease_id,provider_id,"
            "payload_json,payload_sha256) VALUES(?,?,?,?,?,?)",
            [(old, "reserved", done.lease_id, "provider-a", payload, digest),
             (old, "reserved", reserved.lease_id, "provider-a", payload, digest)])
        connection.execute("UPDATE global_provider_quota_meta SET reservation_count=2 WHERE singleton=1")
    result = broker.prune_retention(now_ns=now, max_passes=10, pass_pause_seconds=0)
    assert result["deleted"]["workloads"] == 1
    assert result["deleted"]["activities"] == 1
    assert result["deleted"]["provider_quota_reservations"] == 1
    assert _count(database, "global_resource_workloads", "request_id='done'") == 0
    assert _count(database, "global_resource_workloads", "request_id IN ('reserved','live-activity')") == 2
    assert _count(database, "global_resource_activities", "status='active'") == 1
    assert _count(database, "global_provider_quota_reservations", "status='reserved'") == 1
    assert _count(database, "global_provider_quota_meta", "reservation_count=1") == 1


def test_retention_returns_busy_instead_of_waiting_behind_a_writer(tmp_path):
    database = tmp_path / "busy.sqlite3"
    broker = GlobalResourceBroker(database, _budget())
    _admit(broker, "old", time.time_ns() - 10 * DAY_NS)
    holder = sqlite3.connect(database, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        began = time.monotonic()
        result = broker.prune_retention(busy_timeout_ms=50)
        assert result["status"] == "busy" and time.monotonic() - began < 5
    finally:
        holder.execute("ROLLBACK")
        holder.close()


def test_serve_runs_retention_in_a_stoppable_background_thread(monkeypatch):
    monkeypatch.setattr(cli, "RESOURCE_RETENTION_FIRST_DELAY_SECONDS", 0.01)
    calls = []
    stop = threading.Event()

    class Broker:
        def prune_retention(self, **kwargs):
            calls.append(kwargs)
            stop.set()
            return {"status": "idle"}

    thread = cli._start_resource_retention(Broker(), stop)
    thread.join(5)
    assert not thread.is_alive() and thread.daemon and thread.name == "ar-resource-retention"
    assert calls and calls[0]["stop"] is stop and calls[0]["max_passes"] == cli.RESOURCE_RETENTION_PASSES
    assert cli._start_resource_retention(object(), stop) is None


# 4. Pressure sampling: concurrent checks wait, then judge their own needs.

def test_concurrent_checks_queue_instead_of_failing_fast_and_each_samples_fresh():
    calls, inside, peak, lock = [], [0], [0], threading.Lock()

    def observe():
        with lock:
            inside[0] += 1
            peak[0] = max(peak[0], inside[0])
            calls.append(threading.current_thread().name)
        time.sleep(0.2)
        with lock:
            inside[0] -= 1
        return sample(ram=4 * 1024**3)

    guard = pressure.HostResourcePressureGuard(host_observer=observe)
    results = {}
    small = heavy_request()
    large = _request("huge", resources=_vector(cpu=1000, ram=8 * 1024**3))
    threads = [threading.Thread(target=lambda key=key, request=request: results.__setitem__(key, guard(request)),
                                name=key) for key, request in (("small", small), ("large", large))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert results["small"] is None
    assert results["large"].startswith("host_pressure_ram")
    assert not any(value and value.startswith("host_pressure_sampling") for value in results.values())
    assert peak[0] == 1 and sorted(calls) == ["large", "small"]  # one fresh sample per check


def test_sequential_checks_never_reuse_a_healthy_sample():
    count = [0]

    def observe():
        count[0] += 1
        return sample()

    guard = pressure.HostResourcePressureGuard(host_observer=observe)
    assert guard(heavy_request()) is None and guard(heavy_request()) is None
    assert count[0] == 2


def test_interrupted_wait_reports_interruption(monkeypatch):
    monkeypatch.setattr(pressure, "_SAMPLING_WAIT_SECONDS", 5)
    guard = pressure.HostResourcePressureGuard(host_observer=lambda: pytest.fail("must not sample"))
    assert pressure._SAMPLING_LOCK.acquire(timeout=1)
    try:
        began = time.monotonic()
        reason = guard._check(heavy_request(), force=True, additional_allocation=True, interrupted=lambda: True)
        assert reason.startswith("host_pressure_interrupted") and time.monotonic() - began < 2
    finally:
        pressure._SAMPLING_LOCK.release()


# 5. Product IO policy.

def _io(vector):
    return vector.io_read_bytes_per_second, vector.io_write_bytes_per_second


def test_default_io_budget_fits_eight_parallel_workers():
    configuration = build_default_product_resource_configuration(CAPACITY)
    budget = configuration.budget
    assert _io(budget.total) == (1024 * MIB, 1024 * MIB)
    assert _io(configuration.phase_resources["worker"]) == (16 * MIB, 16 * MIB)
    assert _io(configuration.phase_resources["reviewer"]) == (16 * MIB, 16 * MIB)
    room = (budget.total.io_read_bytes_per_second - budget.interactive_reserve.io_read_bytes_per_second
            - budget.recovery_reserve.io_read_bytes_per_second)
    assert 8 * configuration.phase_resources["worker"].io_read_bytes_per_second <= room


def _legacy(configuration, *, total=LEGACY_TOTAL_IO_BYTES_PER_SECOND, phase=LEGACY_PHASE_IO_BYTES_PER_SECOND):
    def io(vector, value):
        return replace(vector, io_read_bytes_per_second=value, io_write_bytes_per_second=value)

    return replace(configuration, budget=replace(configuration.budget, total=io(configuration.budget.total, total)),
                   phase_resources={**configuration.phase_resources,
                                    "worker": io(configuration.phase_resources["worker"], phase),
                                    "reviewer": io(configuration.phase_resources["reviewer"], phase)})


def test_io_upgrade_raises_only_old_generated_defaults():
    current = build_default_product_resource_configuration(CAPACITY)
    assert upgrade_generated_io_budget(current) is current
    upgraded = upgrade_generated_io_budget(_legacy(current))
    assert _io(upgraded.budget.total) == (DEFAULT_TOTAL_IO_BYTES_PER_SECOND,) * 2
    assert _io(upgraded.phase_resources["worker"]) == (DEFAULT_PHASE_IO_BYTES_PER_SECOND,) * 2
    assert upgraded.phase_resources["worker"].network_receive_bytes_per_second == \
        current.phase_resources["worker"].network_receive_bytes_per_second
    custom = _legacy(current, total=512 * MIB, phase=24 * MIB)
    assert upgrade_generated_io_budget(custom) is custom
    foreign = replace(_legacy(current), owner_instance_id="someone-else")
    assert upgrade_generated_io_budget(foreign) is foreign


def test_configure_upgrades_a_saved_legacy_io_default_and_keeps_custom_caps(tmp_path):
    module = _configure_module()
    output = tmp_path / "config.json"
    with patch.object(module, "observe_product_host_capacity", return_value=CAPACITY):
        module.configure(output)
    saved = GlobalResourceConfiguration.from_file(output)
    output.write_bytes(_legacy(saved).to_json() + b"\n")
    status, configuration = module.configure(output)
    assert status == "reconciled"
    assert _io(GlobalResourceConfiguration.from_file(output).budget.total) == (1024 * MIB,) * 2
    assert _io(configuration.phase_resources["reviewer"]) == (16 * MIB,) * 2
    output.write_bytes(_legacy(saved, total=512 * MIB, phase=24 * MIB).to_json() + b"\n")
    status, configuration = module.configure(output)
    assert status == "reused" and _io(configuration.budget.total) == (512 * MIB,) * 2


def test_io_upgrade_defers_while_the_database_owns_work(tmp_path, capsys):
    module = _configure_module()
    output, database = tmp_path / "config.json", tmp_path / "global.sqlite3"
    with patch.object(module, "observe_product_host_capacity", return_value=CAPACITY):
        module.configure(output)
    legacy = _legacy(GlobalResourceConfiguration.from_file(output))
    output.write_bytes(legacy.to_json() + b"\n")
    broker = GlobalResourceBroker(database, legacy.budget, broker_id=legacy.broker_id,
                                  provider_quota_limits=legacy.provider_quota_limits)
    request = _request("owning", resources=_vector(cpu=100, ram=1024, processes=1),
                       submitted_at_ns=time.time_ns(), duration_ns=60 * 10**9)
    assert broker.admit(request, now_ns=time.time_ns()).admitted
    status, configuration = module.configure(output, database=database)
    assert status == "reused" and configuration.budget == legacy.budget
    assert "IO budget upgrade deferred" in capsys.readouterr().err


# 6. VME encoder probes: probe-sized IO plus VRAM, one GPU at a time.

def test_encoder_probes_use_probe_io_and_run_one_gpu_at_a_time(tmp_path, monkeypatch):
    runtime, _artifacts, _saved = _text_render_runtime(tmp_path, owner_instance_id="wave5-probe")
    running, peak, lock = [0], [0], threading.Lock()

    class Runner(EncoderRunner):
        def run(self, request, arguments, **kwargs):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            try:
                time.sleep(0.05)
                return super().run(request, arguments, **kwargs)
            finally:
                with lock:
                    running[0] -= 1

    runner = Runner(tmp_path / "encoder-logs")
    runner.environments = []
    runtime.process_runner = runner
    devices = [{"id": f"cuda:{index}", "uuid": f"GPU-{index}1111111-2222-3333-4444-555555555555",
                "name": f"GPU {index}"} for index in range(2)]
    monkeypatch.setattr("agent_rocko.vme_render_runtime.observe_nvidia_devices", lambda: devices)
    try:
        snapshot = runtime.probe_encoders()
        assert [row["device_uuid"] for row in snapshot["devices"]] == [row["uuid"] for row in devices]
        assert peak[0] == 1
        for request in runner.requests:
            assert _io(request.requested) == (8 * MIB, 1)
        gpu_requests = [request for request in runner.requests if request.requested.vram_bytes_by_device]
        assert len(gpu_requests) == 2
    finally:
        runtime.shutdown(timeout_seconds=2)


# 7. Scheduler: no repeated admits of a larger twin after a capacity refusal.

def test_frontier_short_circuits_dominating_vectors_after_a_capacity_refusal(tmp_path):
    broker = GlobalResourceBroker(tmp_path / "frontier.sqlite3", _scheduler_budget())
    calls = []
    admit = broker.admit

    def counted(request, **kwargs):
        calls.append(request.workload_id)
        return admit(request, **kwargs)

    broker.admit = counted
    graph = _graph(
        _scheduled_work("a-fits", cpu=50),
        _scheduled_work("b-refused", cpu=50),
        _scheduled_work("c-same", cpu=50),
        _scheduled_work("d-larger", cpu=60),
        _scheduled_work("e-smaller", cpu=10),
    )
    admission = admit_ready_frontier(broker, graph, now_ns=100)
    assert [receipt.request.workload_id for receipt in admission.admitted] == ["a-fits", "e-smaller"]
    assert calls == ["a-fits", "b-refused", "e-smaller"]
    reasons = dict(admission.backpressured)
    assert set(reasons) == {"b-refused", "c-same", "d-larger"}
    assert reasons["c-same"] == reasons["d-larger"] == reasons["b-refused"]
    assert reasons["b-refused"].startswith("insufficient_resources")


def _scheduler_budget():
    from tests.foundation.test_global_work_scheduler import _budget as budget
    return budget(100)


def test_frontier_still_replays_a_saved_admission_of_a_dominating_vector(tmp_path):
    broker = GlobalResourceBroker(tmp_path / "replay.sqlite3", _scheduler_budget())
    saved = _scheduled_work("c-saved", cpu=50)
    assert broker.admit(saved.request, now_ns=100).admitted
    graph = _graph(_scheduled_work("a-refused", cpu=50), saved)
    admission = admit_ready_frontier(broker, graph, now_ns=100)
    assert [receipt.request.workload_id for receipt in admission.admitted] == ["c-saved"]


# 8. cli: serve says "stopping" itself.

def _serve_function_source():
    tree = ast.parse((ROOT / "src/agent_rocko/cli.py").read_text(encoding="utf-8"))
    return {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}


def test_serve_says_stopping_first_in_shutdown_and_on_terminate():
    functions = _serve_function_source()
    leave = functions["_leave_stopping_word"]
    source = ast.unparse(leave)
    assert "write_state_word('stopping', composition.instance_id)" in source
    assert "serve_failed" in source and "stopping_word_left" in source
    first = functions["_shutdown_components"].body[0]
    assert ast.unparse(first) == "_leave_stopping_word()"
    terminate = functions["_terminate_runtime"].body
    assert len(terminate) == 1 and isinstance(terminate[0], ast.Raise)  # The finally says "stopping".
    text = (ROOT / "src/agent_rocko/cli.py").read_text(encoding="utf-8")
    finally_at = text.index("        finally:\n            _leave_stopping_word()\n            server.server_close()")
    assert text.index("            server.serve_forever()") < finally_at
    # The `distro shutdown` word remains the only argument-free call.
    assert text.count('write_state_word("stopping")') == 1


# 9. Workflow runtime: prompt stop, cancellable reads, drain budget, release wake.

class _Store:
    def __init__(self, descriptors, *, accepts_cancellation=True, on_read=None):
        self.descriptors = descriptors
        self.reads = []
        self.on_read = on_read
        if not accepts_cancellation:
            self.read_stream = self._plain_read

    def enumerate_streams(self, **kwargs):
        return self.descriptors

    def read_stream(self, stream_id, *, limit=None, cancellation=None):
        self.reads.append((stream_id, cancellation))
        if self.on_read is not None:
            self.on_read()
        if cancellation is not None and cancellation.is_set():
            from agent_rocko.harness_event_store import HarnessStreamReadCancelled
            raise HarnessStreamReadCancelled("cancelled")
        return ()

    def _plain_read(self, stream_id, limit=None):
        self.reads.append((stream_id, None))
        return ()


def _bare_runtime(store, broker=None):
    runtime = object.__new__(BoundedWorkflowRuntime)
    runtime.store = store
    runtime.broker = broker
    runtime._stop = threading.Event()
    runtime._hint_lock = threading.Lock()
    runtime._directory_memo = {}
    runtime._launch_pending = lambda **_: None
    runtime.controller = SimpleNamespace(session="session-1")
    return runtime


def _descriptor(index):
    return SimpleNamespace(stream_id=f"stream-{index}", sequence=1, head_hash="h" * 64, operation_id=f"op-{index}")


def test_dispatcher_directory_scan_stops_promptly_and_cancels_reads():
    store = _Store([_descriptor(index) for index in range(3)])
    runtime = _bare_runtime(store)
    store.on_read = runtime._stop.set  # shutdown arrives during the first read
    page = runtime._directory_page(None, 3, "workflow.created", _scan_hints=True)
    assert len(store.reads) == 1 and store.reads[0][1] is runtime._stop
    assert page["items"] == [] and page["failures"] == []
    assert page["has_more"] is False and page["incomplete"] is True
    store.reads.clear()
    assert runtime._directory_page(None, 3, "workflow.created", _scan_hints=True)["items"] == []
    assert store.reads == []


def test_public_directory_listing_is_not_cancelled_by_a_halted_runtime():
    store = _Store([_descriptor(0)])
    runtime = _bare_runtime(store)
    runtime._stop.set()
    page = runtime._directory_page(None, 1, "workflow.created")
    assert store.reads == [("stream-0", None)]
    assert page["failed_count"] == 1  # the fixture stream is empty, not a stop


def test_reads_use_cancellation_only_where_the_store_accepts_it():
    stop = threading.Event()
    plain = _Store([], accepts_cancellation=False)
    read_stream_until_stopped(plain, "s", stop)
    assert plain.reads == [("s", None)]
    stop.set()
    with pytest.raises(WorkflowScanStopped):
        read_stream_until_stopped(plain, "s", stop)

    class Failing:
        def read_stream(self, stream_id, *, cancellation=None):
            cancellation.set()
            raise HarnessEventStoreError("interrupted while stopping")

    with pytest.raises(WorkflowScanStopped):
        read_stream_until_stopped(Failing(), "s", threading.Event())


def test_shutdown_participant_budget_is_eighteen_seconds():
    participant = WorkflowRuntimeShutdownParticipant(SimpleNamespace())
    assert participant.timeout_seconds == WORKFLOW_SHUTDOWN_TIMEOUT_SECONDS == 18
    assert participant.participant_id == "activity-orchestration-workflows"


def test_stop_drains_delivery_while_the_dispatcher_join_is_still_waiting():
    runtime = object.__new__(BoundedWorkflowRuntime)
    runtime._lock = threading.Lock()
    runtime._stop = threading.Event()
    runtime._serving = threading.Event()
    runtime._wake = threading.Event()
    runtime._jobs, runtime._pending, runtime._deferred = {}, {}, {}
    runtime._failures, runtime._cleanup_workflows = [], set()
    runtime._cleanup_required = False
    runtime._state = "running"
    release_dispatcher = threading.Event()
    runtime._dispatcher = threading.Thread(target=lambda: release_dispatcher.wait(5), daemon=True)
    runtime._dispatcher.start()
    drained = threading.Event()
    budgets = []

    class Delivery:
        def request_stop(self):
            pass

        def stop(self, timeout_seconds):
            budgets.append(timeout_seconds)
            drained.set()
            return self.snapshot()

        def snapshot(self):
            return {"thread_count": 0}

    runtime.delivery = Delivery()
    threading.Timer(1.0, release_dispatcher.set).start()
    began = time.monotonic()
    result = runtime.stop(timeout_seconds=18)
    assert drained.is_set() and budgets and budgets[0] > 17  # not the remainder after the join
    assert result["thread_count"] == 0 and time.monotonic() - began < 5


def test_resource_wait_wakes_on_a_broker_release(tmp_path):
    broker = GlobalResourceBroker(tmp_path / "wake.sqlite3", _budget())
    receipt = _admit(broker, "holder", time.time_ns(), release=False)
    runtime = _bare_runtime(_Store([]), broker)
    job = _Job()
    seen = runtime._release_count()
    assert seen is not None
    threading.Timer(0.2, lambda: _release(broker, receipt, time.time_ns())).start()
    began = time.monotonic()
    assert runtime._wait_for_release(job, seen, 15) is True
    assert time.monotonic() - began < 2
    runtime._stop.set()
    assert runtime._wait_for_release(job, broker.release_count(), 15) is False
    assert _bare_runtime(_Store([]), None)._release_count() is None
    drive = inspect.getsource(BoundedWorkflowRuntime._drive)
    assert 'result["status"] == "waiting_resources"' in drive and "_wait_for_release" in drive


# 10. Completion delivery: scans end promptly at shutdown.

def _bare_delivery(store):
    delivery = object.__new__(WorkflowCompletionDelivery)
    delivery.runtime = SimpleNamespace(store=store, controller=SimpleNamespace(session="session-1"))
    delivery._stop = threading.Event()
    delivery._wake = threading.Event()
    delivery._lock = threading.Lock()
    delivery._cursor = None
    delivery._root_memo, delivery._root_memo_bytes = {}, 0
    delivery._scan_damage = {}
    delivery._record_scan_damage = lambda *args: pytest.fail("a stop is not damage")
    delivery._clear_scan_damage = lambda *args: None
    return delivery


def test_delivery_scan_stops_between_and_during_root_reads():
    store = _Store([_descriptor(index) for index in range(3)])
    delivery = _bare_delivery(store)
    store.on_read = delivery._stop.set
    assert delivery._scan() is False
    assert len(store.reads) == 1 and store.reads[0][1] is delivery._stop
    store.reads.clear()
    assert delivery._scan() is False and store.reads == []


def test_delivery_loop_skips_optional_scanners_after_stop():
    delivery = _bare_delivery(_Store([]))
    delivery._health_state = "running"
    delivery._scanner_retry_at, delivery._scanner_next = {}, {}
    delivery._pending, delivery._deliveries = {}, {}
    delivery.max_parallel = 2

    def scan():
        delivery._stop.set()
        delivery._wake.set()
        return False

    delivery._scan = scan

    class Scanner:
        def scan_page(self):
            pytest.fail("optional scanner ran after stop")

    for name in ("render_completion", "comfy_completion", "production_stage", "runtime_updates",
                 "application_updates", "application_restart", "approval_answers"):
        setattr(delivery, name, Scanner())
    runner = threading.Thread(target=delivery._loop, daemon=True)
    runner.start()
    runner.join(5)
    assert not runner.is_alive()


# 11. Distro shutdown: explicit phases drain workflows before model routes.

def test_shutdown_phases_drain_workflows_before_models_and_finalizers(tmp_path):
    containment = DistroProcessContainment(tmp_path / "containment.sqlite3", distro_instance_id="distro-wave5")
    order = []

    class Participant:
        def __init__(self, participant_id):
            self.participant_id = participant_id

        def stop(self):
            order.append(self.participant_id)
            return {"stopped": True}

    names = ["activity-orchestration-workflows", "gateway-cli-routes", "inference-model-fleet", "model-harness",
             "model-provider-endpoint-transports", "server-network-access", "resources-finalizer",
             "private-workers", "storage-keeper", "windows-resource-counter", "b-custom", "a-custom",
             "resource-analysis-vme-render", "activity-schedule-dispatch-clock"]
    stop_all = containment.stop_all

    def observed_stop_all(**kwargs):
        order.append("<stop_all>")
        return stop_all(**kwargs)

    containment.stop_all = observed_stop_all
    receipt = DistroShutdownCoordinator(containment, [Participant(name) for name in names]).shutdown(
        "shutdown-wave5", started_at_ns=time.time_ns())
    assert receipt.clean
    assert order == [
        "activity-schedule-dispatch-clock", "server-network-access",
        "activity-orchestration-workflows",
        "a-custom", "b-custom", "resource-analysis-vme-render",
        "model-harness",
        "gateway-cli-routes", "inference-model-fleet", "model-provider-endpoint-transports",
        "private-workers", "resources-finalizer", "storage-keeper", "windows-resource-counter",
        "<stop_all>",
    ]
    assert shutdown_phase(SimpleNamespace(participant_id="anything-new")) == SHUTDOWN_PHASE_ACTIVITIES
    assert shutdown_phase(SimpleNamespace(participant_id="model-harness", shutdown_phase=5)) == 5


# 10. Neon Wave 5 review fixes.

def _serve_handler_with_shutdown():
    """serve's startup except handler: the one that cleans up and returns 1."""
    tree = ast.parse((ROOT / "src/agent_rocko/cli.py").read_text(encoding="utf-8"))
    handlers = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.ExceptHandler)
        and any(ast.unparse(item) == "return 1" for item in node.body)
        and "_shutdown_components()" in ast.unparse(node)
    ]
    assert len(handlers) == 1
    return handlers[0]


def test_startup_failure_after_composition_never_says_stopping():
    body = _serve_handler_with_shutdown().body
    assert ast.unparse(body[0]) == "serve_failed = True"
    text = ast.unparse(body)
    assert text.index("serve_failed = True") < text.index("_shutdown_components()")
    # _leave_stopping_word writes nothing once serve_failed is set.
    leave = _serve_function_source()["_leave_stopping_word"]
    guard = leave.body[1]
    assert isinstance(guard, ast.If) and "serve_failed" in ast.unparse(guard.test)
    assert isinstance(guard.body[0], ast.Return)


def test_shutdown_joins_the_retention_thread_after_stopping_it():
    functions = _serve_function_source()
    body = [ast.unparse(item) for item in functions["_shutdown_components"].body]
    stop_at = body.index("resource_retention_stop.set()")
    join = body[stop_at + 1]
    assert join.startswith("if resource_retention_thread is not None:")
    assert "resource_retention_thread.join(timeout=2.0)" in join
    text = (ROOT / "src/agent_rocko/cli.py").read_text(encoding="utf-8")
    assert "resource_retention_thread: threading.Thread | None = None" in text
    assert "resource_retention_thread = _start_resource_retention(" in text


def test_retention_thread_join_ends_a_running_pass_at_its_stop(monkeypatch):
    monkeypatch.setattr(cli, "RESOURCE_RETENTION_FIRST_DELAY_SECONDS", 0.0)
    stop, inside, finished = threading.Event(), threading.Event(), threading.Event()

    class Broker:
        def prune_retention(self, **kwargs):
            inside.set()
            kwargs["stop"].wait(5)
            finished.set()
            return {"status": "stopped"}

    thread = cli._start_resource_retention(Broker(), stop)
    assert inside.wait(5)
    stop.set()
    thread.join(timeout=2.0)
    assert finished.is_set() and not thread.is_alive()


def test_sigterm_handler_only_raises_and_the_finally_says_stopping():
    functions = _serve_function_source()
    terminate = functions["_terminate_runtime"].body
    assert [ast.unparse(item) for item in terminate] == ["raise KeyboardInterrupt"]
    text = (ROOT / "src/agent_rocko/cli.py").read_text(encoding="utf-8")
    assert "        except KeyboardInterrupt:\n            result = 0\n" in text
    assert "        finally:\n            _leave_stopping_word()\n            server.server_close()" in text


def test_additional_allocation_check_honours_interruption(monkeypatch):
    monkeypatch.setattr(pressure, "_SAMPLING_WAIT_SECONDS", 5)
    guard = pressure.HostResourcePressureGuard(host_observer=lambda: pytest.fail("must not sample"))
    assert pressure._SAMPLING_LOCK.acquire(timeout=1)
    try:
        began = time.monotonic()
        reason = guard.for_effect_interruptible(heavy_request(), additional_allocation=True,
                                                interrupted=lambda: True)
        assert reason.startswith("host_pressure_interrupted") and time.monotonic() - began < 2
    finally:
        pressure._SAMPLING_LOCK.release()


def test_additional_allocation_pre_interrupted_when_lock_free_skips_observers(monkeypatch):
    monkeypatch.setattr(pressure, "_REFUSAL_HOLD", None)
    guard = pressure.HostResourcePressureGuard(
        host_observer=lambda: pytest.fail("host observer must not run when already interrupted"),
        gpu_observer=lambda: pytest.fail("gpu observer must not run when already interrupted"),
    )
    request = heavy_request(vram={"GPU-a": 1})
    reason = guard.for_effect_interruptible(request, additional_allocation=True, interrupted=lambda: True)
    assert reason == "host_pressure_interrupted: resource observation no longer requested"
    direct = guard._check(request, force=True, additional_allocation=True, interrupted=lambda: True)
    assert direct == "host_pressure_interrupted: resource observation no longer requested"


def test_additional_allocation_interrupted_during_check_when_lock_free(monkeypatch):
    monkeypatch.setattr(pressure, "_REFUSAL_HOLD", None)
    cancelled = [False]

    def observe():
        cancelled[0] = True
        return sample()

    guard = pressure.HostResourcePressureGuard(host_observer=observe)
    reason = guard.for_effect_interruptible(
        heavy_request(), additional_allocation=True, interrupted=lambda: cancelled[0]
    )
    assert reason == "host_pressure_interrupted: resource observation no longer requested"
    cancelled[0] = False
    direct = guard._check(
        heavy_request(), force=True, additional_allocation=True, interrupted=lambda: cancelled[0]
    )
    assert direct == "host_pressure_interrupted: resource observation no longer requested"


class _LockedHookFailure(Exception):
    pass


@pytest.mark.parametrize("error", [_LockedHookFailure, RuntimeError])
def test_check_releases_the_sampling_lock_when_on_locked_raises(monkeypatch, error):
    monkeypatch.setattr(pressure, "_REFUSAL_HOLD", None)

    def on_locked():
        raise error("on_locked failed")

    guard = pressure.HostResourcePressureGuard(host_observer=lambda: sample())
    if error is RuntimeError:  # An observation-type failure becomes an unknown-pressure refusal.
        reason = guard._check(heavy_request(), force=True, additional_allocation=True, on_locked=on_locked)
        assert reason.startswith("host_pressure_unknown")
    else:
        with pytest.raises(error):
            guard._check(heavy_request(), force=True, additional_allocation=True, on_locked=on_locked)
    assert pressure._SAMPLING_LOCK.acquire(timeout=0.5)
    pressure._SAMPLING_LOCK.release()
    monkeypatch.setattr(pressure, "_REFUSAL_HOLD", None)
    began = time.monotonic()
    fresh = pressure.HostResourcePressureGuard(host_observer=lambda: sample())
    assert fresh(heavy_request()) is None and time.monotonic() - began < 2


@pytest.mark.parametrize("journal,clean", [
    (b"", True),
    (bytes(1), False),
    (bytes(27), False),
    (bytes(28), True),
    (bytes(512), True),
])
def test_truncated_zeroed_journal_stub_is_not_clean(tmp_path, journal, clean):
    database = tmp_path / "global.sqlite3"
    database.write_bytes(b"x")
    (tmp_path / "global.sqlite3-journal").write_bytes(journal)
    assert warm.database_journal_is_clean(database) is clean
