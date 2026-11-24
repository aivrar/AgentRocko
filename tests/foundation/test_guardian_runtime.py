from __future__ import annotations

import sys
import time
from pathlib import Path

from agent_rocko.distro_containment import (
    DistroProcessContainment,
    DistroShutdownCoordinator,
)
from agent_rocko.guardian_runtime import (
    ContainedGuardianRuntimeController,
    ContainedRuntimeHealthProbe,
    GuardianRuntimeShutdownParticipant,
)
from agent_rocko.operation_debug_log import OperationDebugLog


def _controller(tmp_path: Path):
    log = OperationDebugLog(tmp_path / "logs")
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="runtime-controller-distro",
        operation_log=log,
    )
    controller = ContainedGuardianRuntimeController(
        tmp_path / "state",
        containment=containment,
        argv=(sys.executable, "-c", "import time; time.sleep(60)"),
        component_id="agent-rocko-runtime",
        operation_id="operation-self-build-runtime",
        settle_seconds=0.05,
        operation_log=log,
    )
    active_root = tmp_path / "release" / "active"
    active_root.mkdir(parents=True)
    return containment, controller, active_root, log


def test_controller_starts_replays_and_stops_one_exact_runtime(tmp_path: Path):
    containment, controller, active_root, log = _controller(tmp_path)
    started = controller.start_active(
        "promotion-one",
        "build-one",
        active_root,
        observed_at_ns=time.time_ns(),
    )
    assert started.status == "passed"
    record = containment.active(component_id="agent-rocko-runtime")[0]

    replay = controller.start_active(
        "promotion-one",
        "build-one",
        active_root,
        observed_at_ns=time.time_ns(),
    )
    assert replay.status == "passed"
    assert containment.active(component_id="agent-rocko-runtime") == (record,)
    other_root = tmp_path / "release" / "other"
    other_root.mkdir()
    moved = controller.start_active(
        "promotion-one",
        "build-one",
        other_root,
        observed_at_ns=time.time_ns(),
    )
    assert moved.status == "failed"
    assert containment.active(component_id="agent-rocko-runtime") == (record,)
    health = ContainedRuntimeHealthProbe(
        "health-runtime", "guardian-health", "build-one", controller
    ).check(active_root, observed_at_ns=time.time_ns())
    assert health.status == "passed"

    wrong = controller.stop_active(
        "promotion-one", "build-other", observed_at_ns=time.time_ns()
    )
    assert wrong.status == "failed"
    assert containment.active(component_id="agent-rocko-runtime") == (record,)

    stopped = controller.stop_active(
        "promotion-one", "build-one", observed_at_ns=time.time_ns()
    )
    assert stopped.status == "passed"
    assert containment.active(component_id="agent-rocko-runtime") == ()
    assert not controller.state_path.exists()
    assert log.tail(limit=20, event_type="self_build.runtime.start")
    assert log.tail(limit=20, event_type="self_build.runtime.stop")


def test_controller_fails_closed_on_unattributed_process_and_absent_failed_build(
    tmp_path: Path,
):
    containment, controller, active_root, _ = _controller(tmp_path)
    process, record = containment.launch(
        (sys.executable, "-c", "import time; time.sleep(60)"),
        component_id="agent-rocko-runtime",
        operation_id="unattributed-runtime",
        cwd=active_root,
        observed_at_ns=time.time_ns(),
    )
    try:
        result = controller.start_active(
            "promotion-two",
            "build-two",
            active_root,
            observed_at_ns=time.time_ns(),
        )
        assert result.status == "failed"
    finally:
        containment.stop_exact(record, observed_at_ns=time.time_ns())
        process.wait(timeout=10)

    absent = controller.stop_failed(
        "promotion-two", "build-two", observed_at_ns=time.time_ns()
    )
    assert absent.status == "passed"


def test_whole_distro_shutdown_cleans_runtime_controller_state(tmp_path: Path):
    containment, controller, active_root, _ = _controller(tmp_path)
    started = controller.start_active(
        "promotion-shutdown",
        "build-shutdown",
        active_root,
        observed_at_ns=time.time_ns(),
    )
    assert started.status == "passed"
    coordinator = DistroShutdownCoordinator(
        containment, (GuardianRuntimeShutdownParticipant(controller),)
    )
    receipt = coordinator.shutdown(
        "shutdown-runtime-controller", started_at_ns=time.time_ns()
    )
    assert receipt.clean
    assert controller.active_build_id() is None
    assert containment.active() == ()
