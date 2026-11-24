from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

import agent_rocko.distro_containment as containment_module
from agent_rocko.distro_containment import (
    DistroContainmentError,
    DistroProcessContainment,
    DistroShutdownCoordinator,
    DistroShutdownIncomplete,
    LinuxCgroupV2Containment,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.process_identity import (
    ProcessIdentityObservation,
    observe_process_identity,
)


class _Participant:
    def __init__(self, participant_id: str, *, fail: bool = False):
        self.participant_id = participant_id
        self.fail = fail
        self.calls = 0

    def stop(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("participant stop failed token=must-not-log")
        return {"stopped": True}


def _launch(containment: DistroProcessContainment, tmp_path: Path, index: int):
    return containment.launch(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        component_id=f"component-{index}",
        operation_id="operation-shutdown",
        cwd=tmp_path,
        observed_at_ns=time.time_ns(),
    )


def _ensure_processes_stopped(*processes: subprocess.Popen) -> None:
    for process in processes:
        if process.poll() is not None:
            continue
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_shutdown_stops_every_exact_registered_process_and_is_idempotent(
    tmp_path: Path,
    request: pytest.FixtureRequest,
):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="distro-instance-1"
    )
    first_process, first_record = _launch(containment, tmp_path, 1)
    second_process, second_record = _launch(containment, tmp_path, 2)
    request.addfinalizer(
        lambda: _ensure_processes_stopped(first_process, second_process)
    )
    assert {item.pid for item in containment.active()} == {
        first_record.pid,
        second_record.pid,
    }
    participant = _Participant("runtime")
    coordinator = DistroShutdownCoordinator(containment, (participant,))
    receipt = coordinator.shutdown("shutdown-1", started_at_ns=time.time_ns())

    first_process.wait(timeout=10)
    second_process.wait(timeout=10)
    assert receipt.clean
    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts/product/distro-containment.schema.json"
        ).read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(receipt.as_dict())
    assert receipt.survivors == ()
    assert {item.status for item in receipt.process_results} <= {"stopped", "exited"}
    assert containment.active() == ()
    assert participant.calls == 1
    assert (
        coordinator.shutdown("shutdown-1", started_at_ns=time.time_ns()).as_dict()
        == receipt.as_dict()
    )
    assert participant.calls == 1

    with pytest.raises(DistroContainmentError, match="shutting down"):
        _launch(containment, tmp_path, 3)


def test_a_slow_participant_names_itself_in_the_log(tmp_path: Path, monkeypatch):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="distro-instance-slow"
    )
    emit = containment._emit
    rows = []

    def record(**row):
        rows.append(row)
        return emit(**row)

    monkeypatch.setattr(containment, "_emit", record)
    monkeypatch.setattr(containment_module, "SLOW_SHUTDOWN_PARTICIPANT_SECONDS", 0)
    DistroShutdownCoordinator(containment, (_Participant("slow-runtime"),)).shutdown(
        "shutdown-slow", started_at_ns=time.time_ns()
    )
    slow = [row for row in rows if row["event_type"] == "distro.shutdown.participant_slow"]
    assert [row["details"]["participant_id"] for row in slow] == ["slow-runtime"]
    assert type(slow[0]["details"]["elapsed_ms"]) is int


def test_a_failed_participant_is_logged_with_only_its_log_safe_reason(tmp_path: Path):
    # Source158: the log names why a participant failed, from a reason it marked log-safe, never its error text.
    operation_log = OperationDebugLog(tmp_path / "logs")
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="distro-instance-why", operation_log=operation_log
    )

    class Named:
        participant_id = "named-runtime"

        def stop(self):
            error = DistroShutdownIncomplete("secret token=must-not-log")
            error.log_safe_reason = "live threads: ar-workflow-1 at runtime.py:12 in wait_for_turn"
            raise error

    with pytest.raises(DistroShutdownIncomplete):
        DistroShutdownCoordinator(containment, (Named(), _Participant("plain-runtime", fail=True))).shutdown(
            "shutdown-why", started_at_ns=time.time_ns())
    failed = [row for row in operation_log.tail(limit=100) if row["event_type"] == "distro.shutdown.participant_failed"]
    assert [row["details"]["participant_id"] for row in failed] == ["named-runtime", "plain-runtime"]
    assert failed[0]["details"]["reason"] == "live threads: ar-workflow-1 at runtime.py:12 in wait_for_turn"
    assert "reason" not in failed[1]["details"] and failed[1]["details"]["error_type"] == "RuntimeError"
    assert "must-not-log" not in operation_log.path.read_text(encoding="utf-8")


def test_participant_failure_is_visible_but_process_cleanup_still_runs(
    tmp_path: Path, request: pytest.FixtureRequest
):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="distro-instance-2"
    )
    process, _ = _launch(containment, tmp_path, 1)
    request.addfinalizer(lambda: _ensure_processes_stopped(process))
    coordinator = DistroShutdownCoordinator(
        containment, (_Participant("broken-runtime", fail=True),)
    )
    with pytest.raises(DistroShutdownIncomplete, match="participant failures"):
        coordinator.shutdown("shutdown-failed", started_at_ns=time.time_ns())
    process.wait(timeout=10)
    assert containment.active() == ()


def test_exact_component_stop_does_not_close_distro_admission(
    tmp_path: Path, request: pytest.FixtureRequest
):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="distro-instance-exact"
    )
    first_process, first_record = _launch(containment, tmp_path, 1)
    second_process, second_record = _launch(containment, tmp_path, 2)
    request.addfinalizer(
        lambda: _ensure_processes_stopped(first_process, second_process)
    )
    stopped, survivor = containment.stop_exact(
        first_record, observed_at_ns=time.time_ns()
    )
    first_process.wait(timeout=10)
    assert survivor is None
    assert stopped is not None and stopped.status == "stopped"
    assert containment.active() == (second_record,)

    third_process, third_record = _launch(containment, tmp_path, 3)
    request.addfinalizer(lambda: _ensure_processes_stopped(third_process))
    assert third_record in containment.active()
    receipt = DistroShutdownCoordinator(containment, ()).shutdown(
        "shutdown-after-exact", started_at_ns=time.time_ns()
    )
    second_process.wait(timeout=10)
    third_process.wait(timeout=10)
    assert receipt.clean


def test_already_exited_process_is_closed_without_signalling_another_pid(
    tmp_path: Path,
    request: pytest.FixtureRequest,
):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="distro-instance-3"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", "pass"],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=sys.platform != "win32",
        creationflags=(
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            if sys.platform == "win32"
            else 0
        ),
    )
    request.addfinalizer(lambda: _ensure_processes_stopped(process))
    group = process.pid if sys.platform == "win32" else process.pid
    record = containment.register(
        component_id="short-process",
        operation_id="operation-short",
        pid=process.pid,
        process_group_id=group,
        observed_at_ns=time.time_ns(),
    )
    process.wait(timeout=5)
    results, survivors, cgroup_survivors = containment.stop_all(
        observed_at_ns=time.time_ns()
    )
    assert survivors == ()
    assert cgroup_survivors == ()
    closed = next(item for item in results if item.pid == record.pid)
    assert closed.status == "exited"
    assert closed.terminal_reason == "already_absent"


def test_registration_reuses_one_exact_caller_observation_without_a_race(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-observed-registration",
    )
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=sys.platform != "win32",
        creationflags=(
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            if sys.platform == "win32"
            else 0
        ),
    )
    observed_at_ns = time.time_ns()
    observation = observe_process_identity(
        process.pid,
        observed_at_ns=observed_at_ns,
    )
    assert observation.state == "running"

    def unexpected_second_observation(*_args, **_kwargs):
        raise AssertionError("registration repeated an already exact observation")

    monkeypatch.setattr(
        containment_module,
        "observe_process_identity",
        unexpected_second_observation,
    )
    record = None
    try:
        record = containment.register(
            component_id="observed-process",
            operation_id="operation-observed",
            pid=process.pid,
            process_group_id=process.pid,
            observed_at_ns=observed_at_ns,
            identity_observation=observation,
        )
        assert record.process_start_token == observation.process_start_token
    finally:
        _ensure_processes_stopped(process)
    assert record is not None
    containment.mark_terminal(
        record,
        status="exited",
        reason="test_cleanup",
        observed_at_ns=time.time_ns(),
    )
    assert containment.active() == ()


class _Backend:
    def __init__(self, survivors: tuple[int, ...] = ()):
        self.attached: list[int] = []
        self.force_calls = 0
        self.survivors = survivors

    def attach(self, pid: int) -> None:
        self.attached.append(pid)

    def force_stop(self) -> None:
        self.force_calls += 1

    def process_ids(self) -> tuple[int, ...]:
        return self.survivors


def test_linux_cgroup_backend_uses_only_leaf_attach_and_atomic_kill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(containment_module.sys, "platform", "linux")
    leaf = tmp_path / "workloads"
    leaf.mkdir()
    (leaf / "cgroup.procs").write_bytes(b"")
    (leaf / "cgroup.kill").write_bytes(b"")
    backend = LinuxCgroupV2Containment(leaf)

    backend.attach(1234)
    assert (leaf / "cgroup.procs").read_bytes() == b"1234\n"
    assert backend.process_ids() == (1234,)
    backend.force_stop()
    assert (leaf / "cgroup.kill").read_bytes() == b"1\n"


def test_non_json_participant_result_is_a_visible_failure_and_cleanup_continues(
    tmp_path: Path,
):
    class InvalidParticipant:
        participant_id = "invalid-result"

        @staticmethod
        def stop():
            return {"not_json": object()}

    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-invalid-participant",
    )
    process, _ = _launch(containment, tmp_path, 1)
    coordinator = DistroShutdownCoordinator(containment, (InvalidParticipant(),))

    with pytest.raises(DistroShutdownIncomplete):
        coordinator.shutdown("shutdown-invalid", started_at_ns=time.time_ns())
    process.wait(timeout=10)
    receipt = coordinator.load_shutdown_receipt("shutdown-invalid")
    assert receipt is not None
    assert receipt.participant_results[0]["error_type"] == "TypeError"
    assert receipt.survivors == ()


def test_cgroup_survivor_is_fail_closed_and_exact_retry_repeats_cleanup(tmp_path: Path):
    backend = _Backend((999,))
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-instance-cgroup",
        backend=backend,
    )
    coordinator = DistroShutdownCoordinator(containment, ())
    with pytest.raises(DistroShutdownIncomplete):
        coordinator.shutdown("shutdown-cgroup", started_at_ns=time.time_ns())
    receipt = coordinator.load_shutdown_receipt("shutdown-cgroup")
    assert receipt is not None
    assert receipt.cgroup_survivor_pids == (999,)
    assert not receipt.clean
    assert backend.force_calls == 1
    with pytest.raises(DistroShutdownIncomplete):
        coordinator.shutdown("shutdown-cgroup", started_at_ns=time.time_ns())
    assert backend.force_calls == 2


def test_exact_retry_can_complete_after_transient_participant_failure(tmp_path: Path):
    class TransientParticipant:
        participant_id = "transient-runtime"

        def __init__(self):
            self.calls = 0

        def stop(self):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("transient stop failure")
            return {"stopped": True, "attempt": self.calls}

    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-transient-retry",
    )
    participant = TransientParticipant()
    coordinator = DistroShutdownCoordinator(containment, (participant,))

    with pytest.raises(DistroShutdownIncomplete):
        coordinator.shutdown("shutdown-transient", started_at_ns=time.time_ns())
    first = coordinator.load_shutdown_receipt("shutdown-transient")
    assert first is not None and not first.clean

    receipt = coordinator.shutdown(
        "shutdown-transient",
        started_at_ns=time.time_ns(),
    )
    assert receipt.clean
    assert receipt.started_at_ns > first.completed_at_ns
    assert participant.calls == 2
    assert (
        coordinator.shutdown("shutdown-transient", started_at_ns=time.time_ns())
        == receipt
    )
    assert participant.calls == 2

    connection = containment._connect()
    try:
        attempts = connection.execute(
            "SELECT attempt_number,receipt_json FROM distro_shutdown_attempts "
            "WHERE shutdown_id=? ORDER BY attempt_number",
            ("shutdown-transient",),
        ).fetchall()
    finally:
        connection.close()
    assert [int(item["attempt_number"]) for item in attempts] == [1, 2]
    assert json.loads(bytes(attempts[0]["receipt_json"]))["clean"] is False
    assert json.loads(bytes(attempts[1]["receipt_json"]))["clean"] is True


def test_large_successful_participant_receipt_is_bounded_not_failed(tmp_path: Path):
    class LargeParticipant:
        participant_id = "large-runtime"

        @staticmethod
        def stop():
            return {"workers": [f"worker-{index}-" + ("x" * 1024) for index in range(80)]}

    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-large-participant",
    )
    receipt = DistroShutdownCoordinator(containment, (LargeParticipant(),)).shutdown(
        "shutdown-large",
        started_at_ns=time.time_ns(),
    )
    assert receipt.clean
    participant = receipt.participant_results[0]
    assert participant["ok"] is True
    assert participant["result"]["bounded_summary"] is True
    assert participant["result"]["original_size_bytes"] > 64 * 1024
    assert len(participant["result"]["original_sha256"]) == 64


def test_inaccessible_exact_process_remains_a_visible_survivor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-instance-inaccessible",
    )
    process, record = _launch(containment, tmp_path, 1)

    def inaccessible(pid: int, *, observed_at_ns: int):
        return ProcessIdentityObservation(
            pid,
            "inaccessible",
            observed_at_ns,
            "qualified-test",
            reason="permission_denied",
        )

    monkeypatch.setattr(containment_module, "observe_process_identity", inaccessible)
    try:
        _, survivors, _ = containment.stop_all(
            observed_at_ns=time.time_ns(),
            graceful_timeout_seconds=0,
            force_timeout_seconds=0,
        )
        assert survivors == (record,)
        assert containment.active() == (record,)
    finally:
        process.kill()
        process.wait(timeout=5)


def test_containment_emits_secret_safe_durable_lifecycle_events(tmp_path: Path):
    operation_log = OperationDebugLog(tmp_path / "logs")
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-instance-log",
        operation_log=operation_log,
    )
    process, _ = containment.launch(
        [
            sys.executable,
            "-c",
            "import time; time.sleep(60)",
            "--token",
            "must-not-survive",
        ],
        component_id="logged-component",
        operation_id="logged-operation",
        cwd=tmp_path,
        observed_at_ns=time.time_ns(),
    )
    receipt = DistroShutdownCoordinator(containment, ()).shutdown(
        "logged-shutdown", started_at_ns=time.time_ns()
    )
    process.wait(timeout=10)
    assert receipt.clean
    records = operation_log.tail(limit=100)
    event_types = {item["event_type"] for item in records}
    assert {
        "distro.process.launch.requested",
        "distro.process.registered",
        "distro.process.shutdown.started",
        "distro.process.shutdown.completed",
        "distro.shutdown.started",
        "distro.shutdown.completed",
    } <= event_types
    assert "must-not-survive" not in operation_log.path.read_text(encoding="utf-8")


def test_containment_source_uses_explicit_argv_and_never_broad_process_kill():
    source = (
        Path(__file__).resolve().parents[2] / "src/agent_rocko/distro_containment.py"
    ).read_text(encoding="utf-8")
    assert "shell=False" in source
    assert "start_new_session" in source
    assert "process_start_token" in source
    assert "pkill" not in source
    assert "killall" not in source
    assert "shell=True" not in source


@pytest.mark.parametrize("becomes_observable", [True, False])
def test_exact_stop_rechecks_absent_child_without_signalling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, becomes_observable: bool
):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="absent-child-recheck"
    )
    process, record = _launch(containment, tmp_path, 1)
    process.kill()
    process.wait(timeout=5)
    original_absent = containment._execution_absent
    observations = []

    def observe(current, state):
        observations.append(state)
        # A changing unrelated process set makes the first whole-session
        # observation unknown even though this exact child has exited.
        return (becomes_observable and len(observations) > 1
                and original_absent(current, state))

    def refuse_signal(*args):
        pytest.fail("An absent child must only be observed, never signalled")

    monkeypatch.setattr(containment, "_execution_absent", observe)
    monkeypatch.setattr(containment, "_signal", refuse_signal)
    terminal, survivor = containment.stop_exact(
        record, observed_at_ns=time.time_ns(), graceful_timeout_seconds=0,
        force_timeout_seconds=0.15,
    )
    assert len(observations) >= 2
    if becomes_observable:
        assert terminal is not None and survivor is None
        assert containment.active() == ()
    else:
        assert terminal is None and survivor == record
        assert containment.active() == (record,)


def _validation_record():
    return containment_module.ContainedProcessRecord(
        schema_version=1, distro_instance_id="timeout-validation",
        component_id="child", operation_id="operation", pid=123,
        process_start_token="test-incarnation", process_group_id=123,
        status="active", registered_at_ns=1, terminal_at_ns=None,
        terminal_reason=None,
    )


@pytest.mark.parametrize("field", ["graceful_timeout_seconds", "force_timeout_seconds"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), -1.0])
def test_stop_exact_rejects_invalid_timeout_before_ownership_work(tmp_path, monkeypatch, field, value):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="timeout-validation"
    )

    def refuse_effect(*args, **kwargs):
        pytest.fail("Invalid timeout reached ownership or process observation")

    for name in ("active", "_identity_state", "_execution_absent", "_signal",
                 "mark_terminal", "_release_terminal_owner"):
        monkeypatch.setattr(containment, name, refuse_effect)
    with pytest.raises(ValueError, match="finite and nonnegative"):
        containment.stop_exact(_validation_record(), observed_at_ns=2, **{field: value})


@pytest.mark.parametrize("next_state", ["same", "inaccessible"])
def test_absent_child_recheck_retains_ownership_when_identity_changes(tmp_path, monkeypatch, next_state):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="timeout-validation"
    )
    record = _validation_record()
    states = iter(("absent", next_state))
    monkeypatch.setattr(containment, "active", lambda **kwargs: (record,))
    monkeypatch.setattr(containment, "_identity_state", lambda *args, **kwargs: next(states))
    monkeypatch.setattr(containment, "_execution_absent", lambda *args: False)

    def refuse_effect(*args, **kwargs):
        pytest.fail("Changed or inaccessible identity must retain ownership without signalling")

    for name in ("_signal", "mark_terminal", "_release_terminal_owner"):
        monkeypatch.setattr(containment, name, refuse_effect)
    assert containment.stop_exact(
        record, observed_at_ns=2, force_timeout_seconds=0.2
    ) == (None, record)
