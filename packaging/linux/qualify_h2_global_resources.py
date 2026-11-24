"""Run a bounded CPU-only cold/warm qualification of H2 broker concurrency."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.system_resource_observer import PsutilResourceCounterSource, SystemResourceObserver
from agent_rocko.resource_concurrency_tuning import (
    build_resource_concurrency_trial,
    select_resource_concurrency,
)


CONCURRENCY_LEVELS = (1, 2, 4, 8)
WORK_ITEMS_PER_TRIAL = 32
WORKLOAD_KINDS = ("chat", "model", "build", "tts", "verification")


def _vector(cpu: int, processes: int) -> ResourceVector:
    return ResourceVector(cpu, cpu * 1024, processes, 0, 0, {})


def _budget() -> ResourceBudget:
    return ResourceBudget(
        _vector(100_000, 10_000),
        _vector(10_000, 1_000),
        _vector(10_000, 1_000),
    )


def _request(identity: str, workload_kind: str, submitted_at_ns: int):
    admission_class = "interactive" if workload_kind == "chat" else "batch"
    return GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        f"resource/{identity}",
        f"operation/{identity}",
        f"workload/{identity}",
        workload_kind,
        "qualification-instance",
        AdmissionClass(admission_class),
        _vector(1, 1),
        submitted_at_ns,
        30_000_000_000,
        900 if workload_kind == "chat" else 500,
        workload_kind not in {"chat", "verification"},
    )


def _measure_trial(
    database_path: Path,
    *,
    phase: str,
    concurrency: int,
    sequence: int,
):
    shared_broker = (
        GlobalResourceBroker(database_path, _budget()) if phase == "warm" else None
    )
    latencies: list[float] = []
    verified = 0
    result_lock = Lock()

    def execute(index: int) -> None:
        nonlocal verified
        started = time.perf_counter_ns()
        succeeded = False
        try:
            broker = shared_broker or GlobalResourceBroker(database_path, _budget())
            identity = f"{phase}-{concurrency}-{index}"
            submitted_at_ns = time.time_ns()
            request = _request(
                identity,
                WORKLOAD_KINDS[index % len(WORKLOAD_KINDS)],
                submitted_at_ns,
            )
            outcome = broker.admit(request, now_ns=time.time_ns())
            if outcome.admitted and outcome.receipt is not None:
                receipt = outcome.receipt
                broker.release(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=request.owner_instance_id,
                    operation_id=request.operation_id,
                    now_ns=time.time_ns(),
                    reason="qualification_complete",
                )
                succeeded = broker.lease_view(receipt.lease_id).status == "released"
        except Exception:
            succeeded = False
        completed = time.perf_counter_ns()
        with result_lock:
            latencies.append((completed - started) / 1_000_000)
            if succeeded:
                verified += 1

    holder: dict[str, float] = {}

    def run_workload(_interval_seconds: float) -> None:
        started = time.perf_counter_ns()
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            tuple(pool.map(execute, range(WORK_ITEMS_PER_TRIAL)))
        holder["elapsed_ms"] = (time.perf_counter_ns() - started) / 1_000_000

    observer = SystemResourceObserver(
        PsutilResourceCounterSource(),
        waiter=run_workload,
    )
    observation = observer.sample(
        sequence_number=sequence,
        interval_seconds=0.05,
    )
    return build_resource_concurrency_trial(
        trial_id=f"h2-mixed-{phase}-{concurrency}",
        workload_class="h2-mixed-broker-lifecycle",
        phase=phase,
        concurrency=concurrency,
        latencies_ms=tuple(latencies),
        verified_count=verified,
        elapsed_ms=holder["elapsed_ms"],
        resource_observation=observation,
    )


def qualify(output_path: Path) -> dict[str, object]:
    output_path = output_path.resolve(strict=False)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="agent-rocko-h2-") as temporary:
        database_path = Path(temporary) / "global-resource.sqlite3"
        trials = []
        sequence = 0
        for phase in ("cold", "warm"):
            for concurrency in CONCURRENCY_LEVELS:
                trials.append(
                    _measure_trial(
                        database_path,
                        phase=phase,
                        concurrency=concurrency,
                        sequence=sequence,
                    )
                )
                sequence += 1
        maximum_p95 = max(trial.latency_p95_ms for trial in trials) * 1.05 + 1
        recommendation = select_resource_concurrency(
            trials,
            minimum_verified_rate_ppm=1_000_000,
            maximum_p95_latency_ms=maximum_p95,
        )
        integrity = GlobalResourceBroker(
            database_path,
            _budget(),
        ).integrity_check()
        report: dict[str, object] = {
            "schema_version": 1,
            "qualification": "h2_cpu_only_mixed_global_resource_lifecycle",
            "qualified": all(trial.failure_count == 0 for trial in trials),
            "gpu_or_model_loaded": False,
            "workload_kinds": list(WORKLOAD_KINDS),
            "concurrency_levels": list(CONCURRENCY_LEVELS),
            "work_items_per_trial": WORK_ITEMS_PER_TRIAL,
            "python": sys.version,
            "platform": platform.platform(),
            "pid": os.getpid(),
            "trials": [trial.as_dict() for trial in trials],
            "recommendation": recommendation.as_dict(),
            "broker_integrity": integrity,
            "interpretation": (
                "This qualifies bounded broker lifecycle concurrency and the "
                "cold/warm evidence selector on this development host. It is "
                "not a GPU, provider-quality, or competitor benchmark."
            ),
        }
    encoded = json.dumps(report, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    temporary_output = output_path.with_name(f".{output_path.name}.tmp")
    temporary_output.write_bytes(encoded)
    os.replace(temporary_output, output_path)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = qualify(args.output)
    print(json.dumps(report["recommendation"], sort_keys=True))
    return 0 if report["qualified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
