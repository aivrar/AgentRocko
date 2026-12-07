"""Regression tests for the 2026-12-07 audit, Track 1 (core, orchestration, broker, CAS, fleet)."""
from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from agent_rocko import harness_bootstrap
from agent_rocko.chat_secret_guard import detect_unvaulted_secret
from agent_rocko.inference_model_fleet import InferenceModelFleetConflict
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.product_artifacts import ProductArtifactCancellationError, ProductArtifactStore
from agent_rocko.recursive_operation_supervisor import (
    RecursiveOperationSupervisor,
    SupervisedWorkloadOutcome,
)
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict

from .test_harness_bootstrap import _configure, _resource_config
from .test_inference_model_fleet import _composition, _configuration, _manager, _port, _ready_record
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _requested, _stop, _until
from .test_orchestration_workflow_services import _invoke, _ok, _registry
from .test_orchestrator_chat_activity import _fabric
from .test_recursive_operation_supervisor import _authority, _clock, _work


# --- M-P1-02: a chat setup failure never leaves the turn registered -------------------------------------------


def _raise(error):
    def fail(*_args, **_kwargs):
        raise error
    return fail


@pytest.mark.parametrize("fault", ["retired_workspace", "startup_interrupt"])
def test_chat_setup_failure_leaves_no_active_turn_and_the_same_request_can_retry(tmp_path, monkeypatch, fault):
    fabric, worker = _fabric(tmp_path)
    with monkeypatch.context() as patch:
        if fault == "retired_workspace":
            patch.setattr(fabric, "_mediated_chat_available",
                          _raise(WorkspaceExperimentConflict("workspace copy was retired")))
            expected = WorkspaceExperimentConflict
        else:
            patch.setattr(fabric, "account_tool_startup",
                          SimpleNamespace(interrupt=_raise(sqlite3.OperationalError("database is locked"))),
                          raising=False)
            expected = sqlite3.OperationalError
        with pytest.raises(expected):
            fabric.chat(capsule_id="rocko", request_id="retry-after-setup-failure", prompt="Test prompt.")
        assert not fabric.has_active_chat()
        assert fabric.notification_busy("rocko") is None
    assert worker.requests == []
    result = fabric.chat(capsule_id="rocko", request_id="retry-after-setup-failure", prompt="Test prompt.")
    assert result["request_id"] == "retry-after-setup-failure"
    assert len(worker.requests) == 1
    assert not fabric.has_active_chat()


def test_background_maintenance_logs_a_warning_for_each_failed_step(tmp_path, monkeypatch, caplog):
    fabric, _worker = _fabric(tmp_path)
    monkeypatch.setattr(fabric, "_wait_while_work_runs", lambda: 0)
    monkeypatch.setattr(fabric.event_store, "ensure_workflow_dispatch_index",
                        _raise(sqlite3.OperationalError("index busy")), raising=False)
    monkeypatch.setattr(fabric.event_store, "cleanup_stale_execution_locks",
                        _raise(OSError("lock directory unreadable")), raising=False)
    monkeypatch.setattr(fabric.agent_graph, "save_verified_prefix", _raise(RuntimeError("prefix unavailable")))
    with caplog.at_level(logging.WARNING, logger="agent_rocko.orchestrator_fabric"):
        fabric._idle_routing_rebind_pass()
    warnings = [record.getMessage() for record in caplog.records
                if record.name == "agent_rocko.orchestrator_fabric" and record.levelno == logging.WARNING]
    assert any("indexes" in text and "index busy" in text for text in warnings)
    assert any("agent-graph prefix" in text for text in warnings)
    assert any("stale execution locks" in text and "lock directory unreadable" in text for text in warnings)


# --- S1-P2-1: one exited job's failed read never halts the dispatcher ---------------------------------------


def _busy():
    error = sqlite3.OperationalError("database is locked")
    error.sqlite_errorcode = sqlite3.SQLITE_BUSY
    return error


def _exited_runtime(tmp_path, monkeypatch, snapshots):
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller)
    finished = threading.Thread(target=lambda: None)
    finished.start()
    finished.join()
    runtime._jobs = {key: SimpleNamespace(thread=finished) for key in snapshots}
    delivered, parents, reads = [], [], []

    def journal(key):
        def snapshot():
            reads.append(key)
            outcome = snapshots[key].pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        return SimpleNamespace(snapshot=snapshot)

    monkeypatch.setattr(runtime.controller, "_journal", journal)
    monkeypatch.setattr(runtime.delivery, "enqueue", delivered.append)
    monkeypatch.setattr(runtime, "_enqueue", lambda workflow_id, **_: parents.append(workflow_id))
    return runtime, delivered, parents, reads


def test_exited_job_busy_read_is_retried_without_halting(tmp_path, monkeypatch):
    runtime, delivered, parents, reads = _exited_runtime(tmp_path, monkeypatch, {
        "series-child": [_busy(), {"config": {"repeat_parent": {"workflow_id": "series-parent"}}}],
        "plain-job": [{"config": {}}],
    })
    runtime._launch_pending()
    assert sorted(delivered) == ["plain-job", "series-child"]
    assert parents == ["series-parent"]
    assert reads.count("series-child") == 2
    assert runtime._state != "stopping" and not runtime._stop.is_set()
    assert list(runtime._failures) == []
    assert runtime._jobs == {}


def test_exited_job_read_error_is_isolated_to_that_job(tmp_path, monkeypatch):
    runtime, delivered, parents, _reads = _exited_runtime(tmp_path, monkeypatch, {
        "broken-job": [ValueError("unreadable journal")],
        "series-child": [{"config": {"repeat_parent": {"workflow_id": "series-parent"}}}],
    })
    runtime._launch_pending()
    assert sorted(delivered) == ["broken-job", "series-child"]
    assert parents == ["series-parent"]
    assert list(runtime._failures) == ["ValueError"]
    assert runtime._state != "stopping" and not runtime._stop.is_set()
    assert not runtime._cleanup_required


def test_recover_workflow_restarts_a_dispatcher_that_halted_itself(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    assert scenario.run()["status"] == "accepted"
    accepted_id = scenario.workflow_id
    runtime = BoundedWorkflowRuntime(scenario.controller)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(runtime, "_directory_page", _raise(ValueError("corrupt directory page")))
            runtime.start()
            _until(lambda: not runtime._dispatcher.is_alive())
        assert runtime.snapshot()["state"] == "stopping"
        # A latched cleanup is never restarted this way.
        runtime._cleanup_required = True
        assert runtime.restart_if_halted() is False
        with pytest.raises(RuntimeError):
            runtime.start()
        runtime._cleanup_required = False

        payload = {"action": "recover_workflow", "workflow_id": accepted_id}
        result = _ok(_invoke(_registry(scenario, runtime), "orchestrators.manage", payload))
        assert result["dispatch"]["state"] == "running"
        assert runtime.snapshot()["state"] == "running"

        scenario.workflow_id = "after-restart"
        scenario.create()
        _requested(scenario, "after-restart")
        runtime.submit("after-restart", "durable-run")
        # The restarted dispatcher runs new work; a loaded test machine can take longer than _accepted's 10 s.
        _until(lambda: runtime.completion("after-restart"), timeout=60)
        assert scenario.controller.read("after-restart")["status"] == "accepted"
        _stop(runtime)
        # An explicit stop is not a self-halt.
        assert runtime.restart_if_halted() is False
    finally:
        runtime.stop(timeout_seconds=10)


def test_only_a_dispatcher_self_halt_is_restartable(tmp_path):
    runtime = BoundedWorkflowRuntime(_Scenario(tmp_path, mode="approved").controller)

    def restartable():
        with runtime._lock:
            return runtime._restartable_halt_locked()

    runtime._state = "running"
    runtime._halt(dispatcher_failed=True)
    assert restartable()
    runtime._halt()  # A worker halt can leave ownership unproven.
    assert not restartable()
    runtime._halt(dispatcher_failed=True)
    assert not restartable()


def _self_halted_runtime(tmp_path, monkeypatch):
    runtime = BoundedWorkflowRuntime(_Scenario(tmp_path, mode="approved").controller)
    runtime._state = "running"
    runtime._halt(dispatcher_failed=True)
    # Grok H2: the restart must never drop the lock and go through start(), which takes a stopped runtime as new.
    monkeypatch.setattr(runtime, "start", _raise(AssertionError("restart_if_halted called start()")))
    return runtime


def test_restart_if_halted_restarts_under_one_lock_hold(tmp_path, monkeypatch):
    runtime = _self_halted_runtime(tmp_path, monkeypatch)
    try:
        assert runtime.restart_if_halted() is True
        assert runtime._state == "running" and not runtime._dispatcher_halted
        assert runtime._dispatcher is not None and runtime._dispatcher.is_alive()
    finally:
        runtime.stop(timeout_seconds=10)


class _StopBeforeAcquire:
    """Runs stop() in the restarting thread just before that thread's next lock acquire."""

    def __init__(self, runtime):
        self.lock = runtime._lock
        self.runtime = runtime
        self.armed = None

    def __enter__(self):
        if self.armed is threading.current_thread():
            self.armed = None
            self.runtime.stop(timeout_seconds=10)
        return self.lock.__enter__()

    def __exit__(self, *exc):
        return self.lock.__exit__(*exc)


def test_restart_if_halted_does_not_undo_an_overlapping_stop(tmp_path, monkeypatch):
    runtime = _self_halted_runtime(tmp_path, monkeypatch)
    hook = _StopBeforeAcquire(runtime)
    runtime._lock = hook
    try:
        hook.armed = threading.current_thread()
        assert runtime.restart_if_halted() is False
        assert hook.armed is None
        assert runtime._state == "stopped"
        assert runtime._dispatcher is None or not runtime._dispatcher.is_alive()
    finally:
        runtime._lock = hook.lock
        runtime.stop(timeout_seconds=10)


# --- S1-P2-2: a concurrent pause wins the final failed/cancelled write ------------------------------------


def test_terminal_status_conflict_rereads_and_continues(tmp_path, monkeypatch):
    authority, broker = _authority(tmp_path, (_work("inspect"),))
    change_status = authority.change_status
    raced = []

    def concurrent_pause(status, **kwargs):
        if status in {"failed", "cancelled"} and not raced:
            raced.append(status)
            change_status("paused", expected_operation_revision=authority.snapshot().revision,
                          observed_at_ns=kwargs["observed_at_ns"], command_id="concurrent-pause")
        return change_status(status, **kwargs)

    monkeypatch.setattr(authority, "change_status", concurrent_pause)
    supervisor = RecursiveOperationSupervisor(
        authority, broker,
        {"inspect": lambda _context: SupervisedWorkloadOutcome("failed", failure_reason="inspection_failed")},
        clock_ns=_clock(),
    )
    result = supervisor.run(run_id="raced-terminal-write")  # Before the fix: DurableOperationGraphConflict.
    assert raced == ["failed"]
    assert result.status in {"paused", "draining"}
    assert supervisor.wait_for_drain(timeout=3)
    assert authority.snapshot().status == "paused"
    assert broker.snapshot()["active_count"] == 0


# --- S2-P2-01: existing blobs are hashed outside the SQLite write transaction ----------------------------


def _probe_write_lock_free(store):
    connection = sqlite3.connect(store.database_path, timeout=0, isolation_level=None)
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("COMMIT")
    finally:
        connection.close()


def _unlocked_hashing(store, monkeypatch, *, after=None):
    real = ProductArtifactStore._hash_file
    calls = []

    def hash_file(path, *, cancel_check=None):
        _probe_write_lock_free(store)  # Raises "database is locked" if a write transaction is open.
        calls.append(path)
        digest = real(path, cancel_check=cancel_check)
        if after is not None:
            after(path, len(calls))
        return digest

    monkeypatch.setattr(store, "_hash_file", hash_file)
    return calls


def test_reimport_hashes_the_existing_blob_without_the_write_lock(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts")
    content = b"existing blob content " * 64
    first = store.put_bytes(content, media_type="application/octet-stream", producer="test")
    calls = _unlocked_hashing(store, monkeypatch)
    again = store.put_bytes(content, media_type="application/octet-stream", producer="test")
    assert again.artifact_id == first.artifact_id
    assert calls == [tmp_path / "artifacts" / first.relative_path]


def test_blob_replaced_after_verification_is_verified_again(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts", read_only_blobs=False)
    content = b"replaced blob content " * 64
    first = store.put_bytes(content, media_type="application/octet-stream", producer="test")

    def replace_once(path, count):
        if count == 1:  # Another writer swaps in an identical copy: same bytes, new file identity.
            copy = path.with_name(path.name + ".copy")
            copy.write_bytes(path.read_bytes())
            os.replace(copy, path)

    calls = _unlocked_hashing(store, monkeypatch, after=replace_once)
    again = store.put_bytes(content, media_type="application/octet-stream", producer="test")
    assert again.artifact_id == first.artifact_id
    assert len(calls) == 2


def test_rollback_hashes_the_new_blob_without_the_write_lock(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts")
    content = b"rolled back blob " * 64
    target = store._target(hashlib.sha256(content).hexdigest())
    calls = _unlocked_hashing(store, monkeypatch)
    with pytest.raises(ProductArtifactCancellationError):
        # Cancellation is seen only after the new blob was installed, so rollback must remove it.
        store.put_bytes(content, media_type="application/octet-stream", producer="test",
                        cancel_check=target.exists)
    assert calls == [target]
    assert not target.exists()
    with sqlite3.connect(store.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM product_artifacts").fetchone()[0] == 0


def _blob_removed_while_hashed(store, monkeypatch, *, recreate=None):
    """Neon #6: the blob is unlinked between its lstat and the unlocked hash opening it."""
    real = ProductArtifactStore._hash_file
    calls = []

    def hash_file(path, *, cancel_check=None):
        calls.append(path)
        if len(calls) == 1:
            path.unlink()
            try:
                return real(path, cancel_check=cancel_check)
            finally:
                if recreate is not None:
                    path.write_bytes(recreate)
        return real(path, cancel_check=cancel_check)

    monkeypatch.setattr(store, "_hash_file", hash_file)
    return calls


def test_existing_blob_removed_while_hashed_is_installed_again(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts", read_only_blobs=False)
    content = b"blob removed during verification " * 64
    first = store.put_bytes(content, media_type="application/octet-stream", producer="test")
    target = tmp_path / "artifacts" / first.relative_path
    calls = _blob_removed_while_hashed(store, monkeypatch)
    again = store.put_bytes(content, media_type="application/octet-stream", producer="test")
    assert again.artifact_id == first.artifact_id
    assert calls == [target]
    assert target.read_bytes() == content


@pytest.mark.parametrize("recreated", [False, True])
def test_rollback_blob_removed_while_hashed_finishes_cleanly(tmp_path, monkeypatch, recreated):
    store = ProductArtifactStore(tmp_path / "artifacts", read_only_blobs=False)
    content = b"rollback blob removed during hashing " * 64
    target = store._target(hashlib.sha256(content).hexdigest())
    calls = _blob_removed_while_hashed(store, monkeypatch, recreate=content if recreated else None)
    with pytest.raises(ProductArtifactCancellationError):
        store.put_bytes(content, media_type="application/octet-stream", producer="test",
                        cancel_check=target.exists)
    # Gone: rollback commits. Recreated: the identity changed, so rollback retries and removes the new copy.
    assert calls == ([target, target] if recreated else [target])
    assert not target.exists()
    with sqlite3.connect(store.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM product_artifacts").fetchone()[0] == 0


# --- S2-P2-02: a ready route's supervisor starts outside both fleet locks ---------------------------------


class _LockProbe:
    def __init__(self, manager):
        self.manager = manager
        self.process_held = 0
        self.observed = []
        original = manager._process_lock

        @contextmanager
        def tracked():
            with original():
                self.process_held += 1
                try:
                    yield
                finally:
                    self.process_held -= 1

        manager._process_lock = tracked

    def record(self, where):
        free = []

        def attempt():  # Another thread can take the fleet lock only when no thread holds it.
            taken = self.manager._lock.acquire(blocking=False)
            if taken:
                self.manager._lock.release()
            free.append(taken)

        other = threading.Thread(target=attempt)
        other.start()
        other.join()
        self.observed.append((where, free[0], self.process_held))


def _ready_fleet(tmp_path, monkeypatch, *, on_start=None, on_stop=None):
    configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    plan = {"plan_sha256": "a" * 64, "launch_contract_sha256": "b" * 64}
    runtime = SimpleNamespace(runtime_identity_sha256="2" * 64, native_component_root=None)
    model = SimpleNamespace(content_identity_sha256="3" * 64, draft=None)
    manager._save_record({**_ready_record(configuration), "launch_contract_sha256": "b" * 64})
    probe = _LockProbe(manager)
    stopped = []

    class Supervisor:
        def start(self, **_checks):
            probe.record("start")
            if on_start is not None:
                on_start(manager, configuration)
            return {"state": "loaded", "healthy": True, "generation": 1}

        def stop(self, **_options):
            if on_stop is not None:
                on_stop(manager, configuration)
            stopped.append(True)

    def status(instance_id, **_options):
        probe.record("status")
        return {"instance_id": instance_id, "published": True}

    monkeypatch.setattr(manager, "_resolved_plan", lambda _configuration: (plan, runtime, model))
    monkeypatch.setattr(manager, "_supervisor", lambda *_args: Supervisor())
    monkeypatch.setattr(manager, "status", status)

    def load():
        return manager.load(configuration, reviewed_plan_sha256="a" * 64, idempotency_key="ready-load",
                            principal_id="operator-local", operation_id="ready-load-operation", confirmed=True)

    return manager, configuration, probe, stopped, load


def test_ready_route_load_starts_and_probes_outside_both_fleet_locks(tmp_path, monkeypatch):
    manager, configuration, probe, stopped, load = _ready_fleet(tmp_path, monkeypatch)
    response = load()
    assert response["idempotent"] is True and response["route"]["published"] is True
    assert probe.observed == [("start", True, 0), ("status", True, 0)]
    assert configuration.instance_id in manager._supervisors
    assert manager._ready_starts == set()
    assert stopped == []


def test_ready_route_changed_while_unlocked_is_not_published_over(tmp_path, monkeypatch):
    def release_meanwhile(manager, configuration):
        record = manager._get_record(configuration.instance_id)
        manager._save_record({**record, "state": "stopped", "updated_at_ns": record["updated_at_ns"] + 1})

    manager, configuration, probe, stopped, load = _ready_fleet(tmp_path, monkeypatch, on_start=release_meanwhile)
    with pytest.raises(InferenceModelFleetConflict, match="changed during load"):
        load()
    assert probe.observed == [("start", True, 0)]
    assert configuration.instance_id not in manager._supervisors
    assert manager._get_record(configuration.instance_id)["state"] == "stopped"
    assert stopped == [True]
    assert manager._ready_starts == set()


def test_unpublished_ready_start_stays_marked_until_its_worker_is_stopped(tmp_path, monkeypatch):
    touched, entered, during_stop = [], [], []

    def touch_meanwhile(manager, configuration):  # Still ready, but no longer the record this load verified.
        if touched:
            return
        touched.append(True)
        record = manager._get_record(configuration.instance_id)
        manager._save_record({**record, "updated_at_ns": record["updated_at_ns"] + 1})

    def adopt_or_load_meanwhile(manager, configuration):
        if entered:
            return
        entered.append(True)
        instance_id = configuration.instance_id
        record = manager._get_record(instance_id)
        with manager._lock, manager._process_lock():
            adopted = manager._reconcile_locked({instance_id: record}, {})["adopted_instance_ids"]
        errors = []

        def concurrent_load():
            try:
                manager.load(configuration, reviewed_plan_sha256="a" * 64, idempotency_key="concurrent-load",
                             principal_id="operator-local", operation_id="concurrent-load-operation",
                             confirmed=True)
            except InferenceModelFleetConflict as exc:
                errors.append(str(exc))

        other = threading.Thread(target=concurrent_load)
        other.start()
        other.join()
        during_stop.append((instance_id in manager._ready_starts, adopted, errors,
                            instance_id in manager._supervisors))

    manager, configuration, probe, stopped, load = _ready_fleet(
        tmp_path, monkeypatch, on_start=touch_meanwhile, on_stop=adopt_or_load_meanwhile)
    with pytest.raises(InferenceModelFleetConflict, match="changed during load"):
        load()
    assert during_stop == [(True, [], ["model instance is currently starting"], False)]
    assert probe.observed == [("start", True, 0)]
    assert stopped == [True]
    assert manager._ready_starts == set()
    assert configuration.instance_id not in manager._supervisors


def _failing_read(manager, monkeypatch, armed):
    real = manager._get_record

    def get_record(instance_id):
        if armed:
            armed.clear()
            raise _busy()
        return real(instance_id)

    monkeypatch.setattr(manager, "_get_record", get_record)


def test_ready_load_read_error_before_start_does_not_wedge_the_route(tmp_path, monkeypatch):
    manager, configuration, probe, stopped, load = _ready_fleet(tmp_path, monkeypatch)
    armed = []
    with monkeypatch.context() as patch:
        _failing_read(manager, patch, armed)
        claim = manager._claim_native_runtime_use

        def claim_then_fail_next_read(*args):
            claim(*args)
            armed.append(True)

        patch.setattr(manager, "_claim_native_runtime_use", claim_then_fail_next_read)
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            load()
    assert manager._ready_starts == set()
    assert probe.observed == [] and stopped == []
    response = load()
    assert response["route"]["published"] is True
    assert configuration.instance_id in manager._supervisors
    assert manager._ready_starts == set()


def test_ready_load_read_error_after_start_stops_the_worker(tmp_path, monkeypatch):
    armed, marked_during_stop = [], []
    manager, configuration, probe, stopped, load = _ready_fleet(
        tmp_path, monkeypatch,
        on_start=lambda _manager, _configuration: armed.append(True),
        on_stop=lambda manager, configuration: marked_during_stop.append(
            configuration.instance_id in manager._ready_starts))
    _failing_read(manager, monkeypatch, armed)
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        load()
    assert probe.observed == [("start", True, 0)]
    assert stopped == [True] and marked_during_stop == [True]
    assert manager._ready_starts == set()
    assert configuration.instance_id not in manager._supervisors


# --- S1-P2-3: non-POSIX state and log roots belong to the installation --------------------------------------


def _fake_installation(tmp_path):
    root = tmp_path / "installation"
    (root / "config" / "product").mkdir(parents=True)
    (root / "config" / "product" / "agent-rocko.json").write_text("{}", encoding="utf-8")
    (root / "src" / "agent_rocko").mkdir(parents=True)
    return root.resolve()


class _OsWithName:
    def __init__(self, name: str):
        self.name = name

    def __getattr__(self, attr: str):
        return getattr(os, attr)


def test_non_posix_defaults_come_from_the_installation_not_the_caller_cwd(tmp_path, monkeypatch):
    installation = _fake_installation(tmp_path)
    caller = tmp_path / "unrelated-caller-directory"
    caller.mkdir()
    monkeypatch.chdir(caller)
    monkeypatch.setenv("AR_SOURCE_ROOT", str(installation))
    with monkeypatch.context() as patch:
        patch.setattr(harness_bootstrap, "os", _OsWithName("nt"))
        state = harness_bootstrap._default_runtime_root("state", "/var/lib/agent-rocko")
        logs = harness_bootstrap._default_runtime_root("logs", "/var/log/agent-rocko")
    assert state == installation / "state" and logs == installation / "logs"
    assert caller not in state.parents and caller not in logs.parents
    with monkeypatch.context() as patch:
        patch.setattr(harness_bootstrap, "os", _OsWithName("posix"))
        assert str(harness_bootstrap._default_runtime_root("state", "/var/lib/agent-rocko")).replace(
            "\\", "/") == "/var/lib/agent-rocko"
        assert str(harness_bootstrap._default_runtime_root("logs", "/var/log/agent-rocko")).replace(
            "\\", "/") == "/var/log/agent-rocko"


def test_state_and_log_root_environment_still_wins(tmp_path, monkeypatch):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_ENABLE_GLOBAL_RESOURCE_BROKER", "true")
    monkeypatch.setenv("AR_GLOBAL_RESOURCE_CONFIG", str(_resource_config(tmp_path)))
    monkeypatch.setenv("AR_SOURCE_ROOT", str(_fake_installation(tmp_path)))
    monkeypatch.chdir(tmp_path)
    bootstrap = harness_bootstrap.global_resource_broker_from_environment()
    assert bootstrap.state_root == (tmp_path / "state").resolve()
    assert bootstrap.log_root == (tmp_path / "logs").resolve()


# --- S2 hardening: AWS access key IDs are caught ------------------------------------------------------------


def test_aws_access_key_is_detected_without_false_positives():
    key = "AKIA" + "IOSFODNN7EXAMPL0"
    assert detect_unvaulted_secret(f"use {key} for the bucket") == "AWS access key"
    assert detect_unvaulted_secret(f"({key}).") == "AWS access key"
    assert detect_unvaulted_secret(
        f"use {key}", reviewed_sha256=(hashlib.sha256(key.encode()).hexdigest(),)) is None
    for text in (
        "AKIA" + "IOSFODNN7EXAMP",           # too short
        "AKIA" + "IOSFODNN7EXAMPL0X",        # longer word
        "AKIA" + "iosfodnn7exampl0",         # lower case
        "XAKIA" + "IOSFODNN7EXAMPL0",        # prefix inside a longer word
        "the AKIA prefix alone is not a key",
    ):
        assert detect_unvaulted_secret(text) is None, text
