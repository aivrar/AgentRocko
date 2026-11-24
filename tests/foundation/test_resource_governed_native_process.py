import hashlib
import json
import sys
import threading
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_governed_native_process import (
    ResourceGovernedNativeProcessResult,
    ResourceGovernedNativeProcessRunner,
)


def _vector(cpu: int, process_slots: int = 1) -> ResourceVector:
    return ResourceVector(cpu, 32 * 1024 * 1024, process_slots, 0, 0, {})


def _broker(tmp_path: Path) -> GlobalResourceBroker:
    return GlobalResourceBroker(
        tmp_path / "resource.sqlite3",
        ResourceBudget(
            _vector(2_000, 8),
            ResourceVector(0, 0, 0, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
        ),
    )


def _request(name: str) -> GlobalResourceRequest:
    now_ns = time.time_ns()
    return GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        f"resource/build/{name}",
        f"operation/build/{name}",
        f"build/{name}",
        "build",
        "instance-test",
        AdmissionClass("batch"),
        _vector(250),
        now_ns,
        60_000_000_000,
        500,
        False,
    )


def _event_types(broker: GlobalResourceBroker) -> list[str]:
    return [event["event_type"] for event in broker.events()]


def test_native_process_success_is_fenced_logged_and_roundtrips(tmp_path: Path):
    broker = _broker(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")

    result = runner.run(
        _request("success"),
        [
            sys.executable,
            "-c",
            "import time; print('native-build-evidence', flush=True); time.sleep(.2)",
        ],
        cwd=tmp_path,
        timeout_seconds=5,
    )

    assert result.status == "completed"
    assert result.returncode == 0
    assert result.pid is not None
    assert result.process_start_token is not None
    assert result.log_truncated is False
    log = Path(result.log_path)
    assert log.read_text().strip() == "native-build-evidence"
    assert result.log_bytes == log.stat().st_size
    assert result.log_sha256 == hashlib.sha256(log.read_bytes()).hexdigest()
    assert ResourceGovernedNativeProcessResult.from_json(result.to_json()) == result
    assert broker.snapshot()["active_count"] == 0
    assert _event_types(broker) == [
        "admitted",
        "activity_bound",
        "process_bound",
        "activity_stopped",
        "process_stopped",
        "released",
    ]

    contract_root = Path(__file__).resolve().parents[2] / "contracts" / "product"
    schema = json.loads(
        (contract_root / "resource-governed-native-process.schema.json").read_text()
    )
    broker_schema = json.loads(
        (contract_root / "global-resource-broker.schema.json").read_text()
    )
    registry = Registry().with_resource(
        "contracts/product/global-resource-broker.schema.json",
        Resource.from_contents(broker_schema, default_specification=DRAFT202012),
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema, registry=registry).validate(result.as_dict())


def test_native_process_is_retired_from_whole_distro_containment(tmp_path: Path):
    broker = _broker(tmp_path)
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-native-test",
    )
    runner = ResourceGovernedNativeProcessRunner(
        broker,
        tmp_path / "logs",
        containment=containment,
    )

    result = runner.run(
        _request("contained"),
        [sys.executable, "-c", "import time; time.sleep(.2)"],
        cwd=tmp_path,
        timeout_seconds=5,
    )

    assert result.status == "completed"
    assert containment.active() == ()
    assert containment.stop_all(observed_at_ns=time.time_ns())[1:] == ((), ())


def test_scheduler_admitted_receipt_executes_without_a_second_reservation(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")
    request = _request("pre-admitted")
    admitted = broker.admit(request, now_ns=time.time_ns())
    assert admitted.receipt is not None

    result = runner.run_admitted(
        admitted.receipt,
        [sys.executable, "-c", "print('pre-admitted', flush=True)"],
        cwd=tmp_path,
        timeout_seconds=5,
    )

    assert result.status == "completed"
    assert result.receipt == admitted.receipt
    assert _event_types(broker).count("admitted") == 1
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize(
    ("name", "program", "timeout", "expected_status", "expected_returncode"),
    [
        (
            "failed",
            "import sys, time; print('failed', flush=True); time.sleep(.2); sys.exit(7)",
            5,
            "failed",
            7,
        ),
        ("timeout", "import time; time.sleep(30)", 0.1, "timeout", None),
    ],
)
def test_native_process_terminal_paths_release_exact_resources(
    tmp_path: Path,
    name: str,
    program: str,
    timeout: float,
    expected_status: str,
    expected_returncode: int | None,
):
    broker = _broker(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")

    result = runner.run(
        _request(name),
        [sys.executable, "-c", program],
        cwd=tmp_path,
        timeout_seconds=timeout,
    )

    assert result.status == expected_status
    if expected_returncode is not None:
        assert result.returncode == expected_returncode
    else:
        assert result.returncode is not None and result.returncode != 0
    assert broker.snapshot()["active_count"] == 0
    assert _event_types(broker)[-2:] == ["process_stopped", "released"]


def test_native_process_cancellation_terminates_tree_and_releases(tmp_path: Path):
    broker = _broker(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")
    cancellation = threading.Event()
    timer = threading.Timer(0.25, cancellation.set)
    timer.start()
    try:
        result = runner.run(
            _request("cancelled"),
            [sys.executable, "-c", "import time; time.sleep(30)"],
            cwd=tmp_path,
            timeout_seconds=5,
            cancellation=cancellation,
        )
    finally:
        timer.cancel()

    assert result.status == "cancelled"
    assert result.returncode is not None and result.returncode != 0
    assert broker.snapshot()["active_count"] == 0


def test_native_process_output_is_hard_bounded_and_disclosed(tmp_path: Path):
    broker = _broker(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(
        broker,
        tmp_path / "logs",
        max_log_bytes=1024,
    )

    result = runner.run(
        _request("output-limit"),
        [
            sys.executable,
            "-c",
            "import time; print('x' * 10000, flush=True); time.sleep(30)",
        ],
        cwd=tmp_path,
        timeout_seconds=5,
    )

    assert result.status == "output_limit"
    assert result.log_truncated is True
    assert result.log_bytes == 1024
    assert Path(result.log_path).stat().st_size == 1024
    assert broker.snapshot()["active_count"] == 0


def test_pre_cancelled_native_process_never_admits_or_starts(tmp_path: Path):
    broker = _broker(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")
    cancellation = threading.Event()
    cancellation.set()

    with pytest.raises(RuntimeError, match="cancelled before admission"):
        runner.run(
            _request("pre-cancelled"),
            [sys.executable, "-c", "raise SystemExit(99)"],
            cwd=tmp_path,
            timeout_seconds=5,
            cancellation=cancellation,
        )

    assert broker.snapshot()["active_count"] == 0
    assert broker.events() == ()


def test_native_process_contract_rejects_extra_fields(tmp_path: Path):
    broker = _broker(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")
    result = runner.run(
        _request("strict-contract"),
        [sys.executable, "-c", "import time; time.sleep(.2)"],
        cwd=tmp_path,
        timeout_seconds=5,
    )
    payload = result.as_dict()
    payload["surprise"] = True

    with pytest.raises(ValueError, match="incorrect fields"):
        ResourceGovernedNativeProcessResult.from_dict(payload)
