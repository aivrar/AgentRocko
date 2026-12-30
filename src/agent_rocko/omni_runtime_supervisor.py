"""Supervise AR-owned, dedicated Omni model workers."""

from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, IO, Mapping

from agent_rocko.bounded_subprocess_output import BoundedSubprocessLogFile
from agent_rocko.group_launch import base_interpreter
from agent_rocko.minimax_content import minimax_content_ready
from agent_rocko.distro_containment import (
    ContainedProcessRecord,
    DistroProcessContainment,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceLeaseReceipt,
    GlobalResourceRequest,
)
from agent_rocko.private_worker_lifecycle import (
    DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS,
    PrivateWorkerError,
    PrivateWorkerHeartbeat,
    PrivateWorkerLifecycleAuthority,
    PrivateWorkerSnapshot,
    minimax_music3_worker_definition,
)
from agent_rocko.runtime_limits import (
    place_process_in_workload_cgroup,
    release_empty_workload_cache,
)
from agent_rocko.resource_contracts import AdmissionClass, ResourceVector
from agent_rocko.process_identity import observe_unreaped_child_exit
from agent_rocko.runtime_limits import bounded_native_cpu_launch
from agent_rocko.log_failure_note import note_failure


OMNI_WORKER_HOST = "127.0.0.1"
MINIMAX_MUSIC3_DEFAULT_PORT = 18291
MAX_MINIMAX_WORKER_RESPONSE_BYTES = 4 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Private worker calls carry a token: never through a proxy, never redirected.
_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
_STDLIB_URLOPEN = urllib.request.urlopen


def _open_loopback(request, *, timeout: float):
    if urllib.request.urlopen is not _STDLIB_URLOPEN:  # Replaced transport (tests).
        return urllib.request.urlopen(request, timeout=timeout)
    return _LOOPBACK_OPENER.open(request, timeout=timeout)


class MiniMaxMusic3Supervisor:
    """Own one single-device MiniMax worker and all of its private state."""

    def __init__(
        self,
        *,
        source_root: str | Path,
        placement_plan: Mapping[str, Any],
        python_executable: str | Path = base_interpreter(),
        model_path: str | Path = (
            "/var/lib/agent-rocko/models/minimax_music3/models/official-diffusers"
        ),
        state_root: str | Path = "/var/lib/agent-rocko",
        cache_root: str | Path = "/var/cache/agent-rocko",
        run_root: str | Path = "/run/agent-rocko",
        log_root: str | Path = "/var/log/agent-rocko",
        port: int = MINIMAX_MUSIC3_DEFAULT_PORT,
        startup_timeout: float = 180.0,
        containment: DistroProcessContainment | None = None,
        worker_lifecycle: PrivateWorkerLifecycleAuthority | None = None,
        resource_broker: GlobalResourceBroker | None = None,
        resource_owner_instance_id: str = "agent-rocko.local-product",
        resource_cpu_memory_mb: int = 2_048,
        resource_vram_mb: int = 22 * 1_024,
        resource_lease_duration_ns: int = 1_800 * 1_000_000_000,
    ) -> None:
        self.source_root = Path(source_root).resolve(strict=False)
        self.python_executable = Path(python_executable).resolve(strict=False)
        self.model_path = Path(model_path).resolve(strict=False)
        self.state_root = Path(state_root).resolve(strict=False)
        self.cache_root = Path(cache_root).resolve(strict=False)
        self.run_root = Path(run_root).resolve(strict=False)
        self.log_root = Path(log_root).resolve(strict=False)
        self.placement_plan = dict(placement_plan)
        if containment is not None and not isinstance(
            containment, DistroProcessContainment
        ):
            raise TypeError("containment must be a DistroProcessContainment or null")
        self.containment = containment
        if worker_lifecycle is not None and not isinstance(
            worker_lifecycle, PrivateWorkerLifecycleAuthority
        ):
            raise TypeError(
                "worker_lifecycle must be a PrivateWorkerLifecycleAuthority or null"
            )
        if worker_lifecycle is not None and containment is None:
            raise ValueError("worker_lifecycle requires distro containment")
        if (
            worker_lifecycle is not None
            and worker_lifecycle.containment is not containment
        ):
            raise ValueError("worker_lifecycle and supervisor containment must agree")
        self.worker_lifecycle = worker_lifecycle
        if resource_broker is not None and not isinstance(
            resource_broker, GlobalResourceBroker
        ):
            raise TypeError("resource_broker must be a GlobalResourceBroker or null")
        if resource_broker is not None and containment is None:
            raise ValueError("resource_broker requires distro containment")
        self.resource_broker = resource_broker
        if not isinstance(resource_owner_instance_id, str) or not resource_owner_instance_id:
            raise ValueError("resource_owner_instance_id must be nonempty")
        self.resource_owner_instance_id = resource_owner_instance_id
        for value, label in (
            (resource_cpu_memory_mb, "resource_cpu_memory_mb"),
            (resource_vram_mb, "resource_vram_mb"),
            (resource_lease_duration_ns, "resource_lease_duration_ns"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{label} must be a positive integer")
        self.resource_cpu_memory_mb = resource_cpu_memory_mb
        self.resource_vram_mb = resource_vram_mb
        self.resource_lease_duration_ns = resource_lease_duration_ns
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("MiniMax worker port is invalid")
        if port == int(os.environ.get("AR_PORT", "10190")):
            raise ValueError("MiniMax worker cannot occupy the public ingress")
        if startup_timeout <= 0 or startup_timeout > 300:
            raise ValueError("startup_timeout must be within (0, 300]")
        self.port = port
        self.startup_timeout = float(startup_timeout)
        self.worker_script = (
            self.source_root
            / "engines"
            / "omni"
            / "server"
            / "minimax_music3_worker.py"
        )
        self.output_root = self.state_root / "outputs" / "omni" / "minimax_music3"
        self.worker_run_root = self.run_root / "engines" / "omni" / "minimax_music3"
        self.process_record_path = self.worker_run_root / "worker-process.json"
        self.log_path = self.log_root / "engines" / "omni" / "minimax_music3.log"
        self._token = secrets.token_urlsafe(48)
        self._process: subprocess.Popen[str] | None = None
        self._contained_record: ContainedProcessRecord | None = None
        self._worker_snapshot: PrivateWorkerSnapshot | None = None
        self._heartbeat: PrivateWorkerHeartbeat | None = None
        self._lifecycle_sequence = 0
        self._resource_receipt: GlobalResourceLeaseReceipt | None = None
        self._resource_process_bound = False
        self._resource_process_identity: tuple[int, str] | None = None
        self._resource_lock = threading.RLock()
        self._lifecycle_lock = threading.RLock()
        self._shutdown_requested = threading.Event()
        self._resource_release_error: str | None = None
        self._log_stream: IO[bytes] | None = None
        self._engine_log = BoundedSubprocessLogFile(self.log_path)

    @property
    def endpoint(self) -> str:
        return f"http://{OMNI_WORKER_HOST}:{self.port}"

    def _validate(self) -> str:
        if sys.platform != "linux":
            raise RuntimeError("MiniMax worker requires the AR Linux distro")
        if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
            raise RuntimeError("MiniMax supervisor refuses venv execution")
        if self.python_executable != Path(base_interpreter()).resolve(strict=False):
            raise RuntimeError("MiniMax worker must use the active direct AR Python")
        if not self.worker_script.is_file():
            raise RuntimeError(f"MiniMax worker source is missing: {self.worker_script}")
        if not minimax_content_ready(self.model_path):
            raise RuntimeError("MiniMax managed content is not complete")
        plan = self.placement_plan
        if not plan.get("valid"):
            raise RuntimeError(f"MiniMax placement was rejected: {plan.get('blockers')}")
        if plan.get("placement_family") != "dedicated_single_device":
            raise RuntimeError("MiniMax requires dedicated_single_device placement")
        pool = list(plan.get("gpu_pool") or [])
        uuids = list(plan.get("gpu_uuids") or [])
        if len(pool) != 1 or len(uuids) != 1 or not uuids[0]:
            raise RuntimeError("MiniMax worker must own exactly one stable GPU UUID")
        return str(uuids[0])

    def _port_available(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((OMNI_WORKER_HOST, self.port))
            except OSError:
                return False
        return True

    def _environment(self, gpu_uuid: str) -> dict[str, str]:
        environment = dict(os.environ)
        environment.pop("VIRTUAL_ENV", None)
        environment.pop("PYTHONPATH", None)
        from .runtime_limits import source_library_path_for_engine
        source_library = source_library_path_for_engine(self.worker_script)
        if source_library is not None:
            environment["PYTHONPATH"] = source_library
        environment.update(
            {
                "AR_OMNI_WORKER_TOKEN": self._token,
                "CUDA_DEVICE_ORDER": "PCI_BUS_ID",
                "CUDA_VISIBLE_DEVICES": gpu_uuid,
                "HF_HOME": str(self.state_root / "models"),
                "HUGGINGFACE_HUB_CACHE": str(self.state_root / "models" / "hub"),
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
                "XDG_CACHE_HOME": str(self.cache_root / "xdg"),
                "TORCH_HOME": str(self.cache_root / "torch"),
                "TRITON_CACHE_DIR": str(self.cache_root / "triton"),
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUNBUFFERED": "1",
                "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
            }
        )
        return environment

    def _write_record(self, gpu_uuid: str) -> None:
        process = self._process
        if process is None:
            raise RuntimeError("worker process is not available")
        payload = {
            "schema_version": "1.0.0",
            "owner": "agent-rocko",
            "engine": "minimax_music3",
            "pid": process.pid,
            "port": self.port,
            "gpu_uuid": gpu_uuid,
            "python": str(self.python_executable),
            "script": str(self.worker_script),
            "started_at": int(time.time()),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.worker_run_root,
            prefix=".worker-process.",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.process_record_path)

    def _request(
        self,
        path: str,
        *,
        payload: Mapping[str, Any] | None = None,
        timeout: float,
    ) -> dict[str, Any]:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.endpoint + path,
            data=body,
            method="GET" if payload is None else "POST",
            headers={
                "X-AR-Worker-Token": self._token,
                "Content-Type": "application/json",
            },
        )
        try:
            with _open_loopback(request, timeout=timeout) as response:
                declared = response.headers.get("Content-Length")
                if declared is not None:
                    try:
                        declared_size = int(declared)
                    except ValueError as exc:
                        raise RuntimeError(
                            "MiniMax worker returned an invalid Content-Length"
                        ) from exc
                    if declared_size < 0 or declared_size > MAX_MINIMAX_WORKER_RESPONSE_BYTES:
                        raise RuntimeError("MiniMax worker response exceeds its byte limit")
                content = response.read(MAX_MINIMAX_WORKER_RESPONSE_BYTES + 1)
                if len(content) > MAX_MINIMAX_WORKER_RESPONSE_BYTES:
                    raise RuntimeError("MiniMax worker response exceeds its byte limit")
                try:
                    result = json.loads(content.decode("utf-8"))
                except (UnicodeError, json.JSONDecodeError) as exc:
                    raise RuntimeError("MiniMax worker returned invalid JSON") from exc
        except urllib.error.HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", "replace")
            raise RuntimeError(f"MiniMax worker {path} failed ({exc.code}): {detail}") from exc
        if not isinstance(result, dict):
            raise RuntimeError("MiniMax worker returned a non-object response")
        return result

    def health(self) -> dict[str, Any]:
        return self._request("/health", timeout=5)

    def _transition(
        self, state: str, *, failure_code: str | None = None
    ) -> PrivateWorkerSnapshot | None:
        if self.worker_lifecycle is None or self._worker_snapshot is None:
            return None
        self._lifecycle_sequence += 1
        self._worker_snapshot = self.worker_lifecycle.transition(
            "omni-minimax-music3",
            state,
            expected_generation=self._worker_snapshot.generation,
            command_id=(
                "minimax-transition-"
                f"{self._worker_snapshot.generation}-{self._lifecycle_sequence}"
            ),
            observed_at_ns=max(time.time_ns(), 1),
            failure_code=failure_code,
        )
        return self._worker_snapshot

    def _mark_degraded(self, *, failure_code: str) -> None:
        lifecycle = getattr(self, "worker_lifecycle", None)
        snapshot = getattr(self, "_worker_snapshot", None)
        if lifecycle is not None and snapshot is not None:
            current = lifecycle.get("omni-minimax-music3")
            if current is not None and current.state in {"degraded", "stopped", "failed", "quarantined"}:
                self._worker_snapshot = current
                return
        try:
            self._transition("degraded", failure_code=failure_code)
        except PrivateWorkerError as error:
            note_failure(
                "omni.minimax_degraded_transition_skipped",
                "The MiniMax worker lifecycle was already degraded or stopped while recording a worker failure.",
                component="omni_runtime_supervisor",
                error=error,
                code="omni.minimax_degraded_transition_skipped",
            )

    def _start_heartbeat(self) -> None:
        self._engine_log.start_best_effort()
        if self.worker_lifecycle is None or self._worker_snapshot is None:
            return
        if self._heartbeat is not None:
            self._heartbeat.stop()
        self._heartbeat = PrivateWorkerHeartbeat(
            self.worker_lifecycle,
            worker_id=self._worker_snapshot.worker_id,
            generation=self._worker_snapshot.generation,
            readiness_probe=lambda: self.health().get("status") in {"ok", "ready"},
            heartbeat_callback=self._renew_resources,
        )
        self._heartbeat.start()

    def _resource_identity(self) -> tuple[int, str]:
        generation = (
            self._worker_snapshot.generation
            if self._worker_snapshot is not None
            else max(time.time_ns(), 1)
        )
        return generation, f"omni-minimax-music3-{generation}"

    def _admit_resources(self, gpu_uuid: str) -> None:
        if self.resource_broker is None:
            return
        generation, workload_id = self._resource_identity()
        now = max(time.time_ns(), 1)
        request = GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=f"minimax-resource-{generation}",
            operation_id="runtime-omni-minimax-music3",
            workload_id=workload_id,
            workload_kind="omni",
            owner_instance_id=self.resource_owner_instance_id,
            admission_class=AdmissionClass("batch"),
            requested=ResourceVector(
                cpu_millicores=500,
                ram_bytes=self.resource_cpu_memory_mb * 1024**2,
                process_slots=1,
                io_read_bytes_per_second=16 * 1024**2,
                io_write_bytes_per_second=16 * 1024**2,
                vram_bytes_by_device={
                    gpu_uuid: self.resource_vram_mb * 1024**2
                },
            ),
            submitted_at_ns=now,
            lease_duration_ns=self.resource_lease_duration_ns,
            priority=100,
            preemptible=False,
        )
        # Cold host counters can briefly be unavailable. Wait only before
        # Popen, with fresh admission each time and the same immutable request.
        # Capacity/configuration failures remain immediate; shutdown interrupts.
        deadline = time.monotonic() + 15.0
        retry_delay = 0.25
        while True:
            self._check_start_allowed()
            outcome = self.resource_broker.admit(request, now_ns=max(time.time_ns(), 1))
            if outcome.admitted and outcome.receipt is not None:
                break
            remaining = deadline - time.monotonic()
            if not (outcome.reason or "").startswith("host_pressure_") or remaining <= 0:
                raise RuntimeError(
                    f"MiniMax resource admission was rejected: {outcome.reason}"
                )
            self._shutdown_requested.wait(min(retry_delay, remaining))
            retry_delay = min(2.0, retry_delay * 2)
        with self._resource_lock:
            self._resource_receipt = outcome.receipt
            self._resource_process_bound = False
            self._resource_process_identity = None
            self._resource_release_error = None

    def _bind_resource_process(self) -> None:
        if (
            self.resource_broker is None
            or self._resource_receipt is None
            or self._contained_record is None
        ):
            return
        self.resource_broker.bind_process(
            self._resource_receipt,
            pid=self._contained_record.pid,
            process_start_token=self._contained_record.process_start_token,
            process_group_id=self._contained_record.process_group_id if os.name == "posix" else None,
            now_ns=max(time.time_ns(), 1),
        )
        with self._resource_lock:
            self._resource_process_bound = True
            self._resource_process_identity = (
                self._contained_record.pid,
                self._contained_record.process_start_token,
            )

    def _renew_resources(self) -> None:
        if self.resource_broker is None:
            return
        with self._resource_lock:
            receipt = self._resource_receipt
            if receipt is None:
                return
            self._resource_receipt = self.resource_broker.renew(
                lease_id=receipt.lease_id,
                fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                now_ns=max(time.time_ns(), 1),
                lease_duration_ns=self.resource_lease_duration_ns,
            )

    def _release_resources(self) -> None:
        if self.resource_broker is None:
            return
        with self._resource_lock:
            receipt = self._resource_receipt
            process_bound = self._resource_process_bound
            if receipt is None:
                return
            if process_bound:
                if self._resource_process_identity is not None:
                    pid, process_start_token = self._resource_process_identity
                elif self._contained_record is not None:
                    pid = self._contained_record.pid
                    process_start_token = self._contained_record.process_start_token
                elif self._worker_snapshot is not None and self._worker_snapshot.process:
                    pid = self._worker_snapshot.process.pid
                    process_start_token = (
                        self._worker_snapshot.process.process_start_token
                    )
                else:
                    raise RuntimeError(
                        "MiniMax resource process identity is unavailable"
                    )
                if self.containment is not None and self.containment.active(
                    component_id="omni-minimax-music3"
                ):
                    raise RuntimeError(
                        "MiniMax resource release preceded exact process cleanup"
                    )
                self.resource_broker.confirm_process_stopped(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    pid=pid,
                    process_start_token=process_start_token,
                    now_ns=max(time.time_ns(), 1),
                    reason="private_worker_exact_stop",
                )
            phase = self.resource_broker.model_load_phase(receipt)
            if phase is not None:
                if not process_bound:
                    raise RuntimeError("model load needs exact bound-worker cleanup evidence")
                self.resource_broker.release_model_load(receipt, phase)
            self.resource_broker.release(
                lease_id=receipt.lease_id,
                fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                operation_id=receipt.request.operation_id,
                now_ns=max(time.time_ns(), 1),
                reason="private_worker_unloaded",
            )
            self._resource_receipt = None
            self._resource_process_bound = False
            self._resource_process_identity = None
            self._resource_release_error = None

    def start(self) -> dict[str, Any]:
        with self._lifecycle_lock:
            self._check_start_allowed()
            return self._start_locked()

    def _check_start_allowed(self) -> None:
        if self._shutdown_requested.is_set():
            raise RuntimeError("The MiniMax worker is shutting down")

    def _start_locked(self) -> dict[str, Any]:
        gpu_uuid = self._validate()
        if self._process is not None and observe_unreaped_child_exit(self._process) is None:
            return self.health()
        if self.worker_lifecycle is not None:
            self._worker_snapshot = self.worker_lifecycle.reserve(
                minimax_music3_worker_definition(
                    self.port,
                    resource_governed=self.resource_broker is not None,
                ),
                holder_id="runtime-supervisor",
                operation_id="runtime-omni-minimax-music3",
                command_id=f"minimax-reserve-{time.time_ns()}",
                observed_at_ns=max(time.time_ns(), 1),
            )
        try:
            try:
                self._admit_resources(gpu_uuid)
            except BaseException:
                if self.worker_lifecycle is not None and self._worker_snapshot is not None:
                    self._worker_snapshot = self.worker_lifecycle.complete_stop(
                        "omni-minimax-music3",
                        expected_generation=self._worker_snapshot.generation,
                        command_id=(
                            "minimax-resource-rejected-"
                            f"{self._worker_snapshot.generation}"
                        ),
                        observed_at_ns=max(time.time_ns(), 1),
                        cleanup_verified=True,
                        failure_code="worker.resource_admission_rejected",
                    )
                raise
            if not self._port_available():
                self._release_resources()
                if self.worker_lifecycle is not None and self._worker_snapshot is not None:
                    self._worker_snapshot = self.worker_lifecycle.complete_stop(
                        "omni-minimax-music3",
                        expected_generation=self._worker_snapshot.generation,
                        command_id=(
                            "minimax-port-conflict-"
                            f"{self._worker_snapshot.generation}"
                        ),
                        observed_at_ns=max(time.time_ns(), 1),
                        cleanup_verified=True,
                        failure_code="worker.port_conflict",
                    )
                raise RuntimeError(f"private MiniMax listener is occupied: {self.endpoint}")
            for path in (
                self.output_root,
                self.worker_run_root,
                self.log_path.parent,
                self.cache_root,
            ):
                path.mkdir(parents=True, exist_ok=True)
            self._log_stream = self._engine_log.open_for_child()
            self._engine_log.start()
            command = [
                str(self.python_executable),
                str(self.worker_script),
                "--host",
                OMNI_WORKER_HOST,
                "--port",
                str(self.port),
                "--device",
                "cuda:0",
                "--model-path",
                str(self.model_path),
                "--output-root",
                str(self.output_root),
            ]
            from .python_environment_use import background_repair, launch_argv
            command = launch_argv(command, repair=background_repair)  # Baby step 8 (W5): through the wrapper only when an environment is selected; otherwise argv as it was.
            self._check_start_allowed()
            command, environment = bounded_native_cpu_launch(
                command, self._environment(gpu_uuid), cpu_millicores=500,
                operation_id="runtime-omni-minimax-music3",
            )
            self._process = subprocess.Popen(
                command,
                cwd=self.worker_script.parent,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=self._log_stream,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )
            if self.containment is None:
                place_process_in_workload_cgroup(self._process.pid)
            else:
                self._contained_record = self.containment.register(
                    component_id="omni-minimax-music3",
                    operation_id="runtime-omni-minimax-music3",
                    pid=self._process.pid,
                    process_owner=self._process,
                    process_group_id=(
                        os.getpgid(self._process.pid)
                        if os.name == "posix"
                        else self._process.pid
                    ),
                    observed_at_ns=time.time_ns(),
                )
                if self.worker_lifecycle is not None:
                    self._worker_snapshot = self.worker_lifecycle.attach_process(
                        "omni-minimax-music3",
                        self._contained_record,
                        expected_generation=self._worker_snapshot.generation,
                        command_id=(
                            f"minimax-attach-{self._worker_snapshot.generation}"
                        ),
                        observed_at_ns=max(time.time_ns(), 1),
                    )
                self._bind_resource_process()
            self._write_record(gpu_uuid)
            deadline = time.monotonic() + self.startup_timeout
            next_renewal = time.monotonic()
            while time.monotonic() < deadline:
                self._check_start_allowed()
                if observe_unreaped_child_exit(self._process) is not None:
                    raise RuntimeError(
                        f"MiniMax worker exited during startup; see {self.log_path}"
                    )
                if time.monotonic() >= next_renewal:
                    self._renew_resources()
                    if self.worker_lifecycle is not None:
                        now = max(time.time_ns(), 1)
                        self._worker_snapshot = self.worker_lifecycle.heartbeat(
                            "omni-minimax-music3",
                            expected_generation=self._worker_snapshot.generation,
                            command_id=f"minimax-startup-{now}",
                            observed_at_ns=now,
                        )
                    next_renewal = time.monotonic() + DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS
                try:
                    health = self.health()
                except (OSError, RuntimeError, urllib.error.URLError):
                    time.sleep(0.2)
                    continue
                self._check_start_allowed()
                if self.worker_lifecycle is not None:
                    self._worker_snapshot = self.worker_lifecycle.mark_ready(
                        "omni-minimax-music3",
                        expected_generation=self._worker_snapshot.generation,
                        command_id=(
                            f"minimax-ready-{self._worker_snapshot.generation}"
                        ),
                        observed_at_ns=max(time.time_ns(), 1),
                    )
                    self._start_heartbeat()
                return health
            raise RuntimeError("MiniMax worker did not become healthy")
        except BaseException:
            self._stop_locked(raise_on_survivors=False)
            raise

    def load(self, *, bf16: bool = True, cpu_offload: bool = True) -> dict[str, Any]:
        self._check_start_allowed()
        self._renew_resources()
        with self._resource_lock:
            load_receipt = self._resource_receipt
        load_phase = None
        if self.resource_broker is not None:
            if load_receipt is None:
                raise RuntimeError("MiniMax model load has no active resource lease")
            load_phase = self.resource_broker.acquire_model_load(
                load_receipt, now_ns=max(time.time_ns(), 1)
            )
        try:
            self._transition("loading")
        except BaseException:
            if load_phase is not None:
                self.resource_broker.release_model_load(load_receipt, load_phase)
            raise
        try:
            result = self._request(
                "/load",
                payload={"bf16": bf16, "cpu_offload": cpu_offload},
                timeout=1800,
            )
        except BaseException:
            MiniMaxMusic3Supervisor._mark_degraded(self, failure_code="worker.load_failed")
            raise
        self._transition("loaded")
        if load_phase is not None:
            self.resource_broker.release_model_load(load_receipt, load_phase)
        return result

    def generate(self, request: Mapping[str, Any]) -> dict[str, Any]:
        self._transition("busy")
        try:
            result = self._request("/generate", payload=request, timeout=7200)
        except BaseException:
            MiniMaxMusic3Supervisor._mark_degraded(self, failure_code="worker.generate_failed")
            raise
        self._transition("loaded")
        return result

    def unload(self) -> dict[str, Any]:
        self._transition("unloading")
        try:
            result = self._request("/unload", payload={}, timeout=180)
        except BaseException:
            MiniMaxMusic3Supervisor._mark_degraded(self, failure_code="worker.unload_failed")
            raise
        self._transition("ready")
        return result

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except (OSError, ProcessLookupError):
            return False
        return True

    @staticmethod
    def _signal_group(pid: int, sig: signal.Signals) -> None:
        if pid <= 1:
            return
        try:
            os.killpg(os.getpgid(pid), sig)
        except (OSError, ProcessLookupError):
            try:
                os.kill(pid, sig)
            except (OSError, ProcessLookupError):
                pass

    def _owned_process_ids(self) -> tuple[int, ...]:
        marker = os.fsencode(str(self.worker_script))
        owned: list[int] = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit() or int(entry.name) in (1, os.getpid()):
                continue
            try:
                arguments = (entry / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if marker in arguments:
                owned.append(int(entry.name))
        return tuple(sorted(owned))

    def cleanup_owned_processes(self) -> tuple[int, ...]:
        if self.containment is not None:
            survivors: list[int] = []
            for record in self.containment.active(
                component_id="omni-minimax-music3"
            ):
                _, survivor = self.containment.stop_exact(
                    record, observed_at_ns=max(time.time_ns(), 1)
                )
                if survivor is not None:
                    survivors.append(survivor.pid)
            return tuple(sorted(set(survivors)))
        targets = self._owned_process_ids()
        for pid in targets:
            self._signal_group(pid, signal.SIGTERM)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and any(
            self._pid_alive(pid) for pid in targets
        ):
            time.sleep(0.1)
        survivors = tuple(pid for pid in targets if self._pid_alive(pid))
        for pid in survivors:
            self._signal_group(pid, signal.SIGKILL)
        # Give SIGKILL a bounded moment to land, so a just-killed worker is not counted as a survivor (which would
        # skip _release_resources and keep its VRAM lease until expiry).
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and any(
            self._pid_alive(pid) for pid in survivors
        ):
            time.sleep(0.05)
        return tuple(pid for pid in survivors if self._pid_alive(pid))

    def stop(
        self, *, raise_on_survivors: bool = True, graceful: bool = True
    ) -> None:
        self._shutdown_requested.set()
        with self._lifecycle_lock:
            self._stop_locked(raise_on_survivors=raise_on_survivors, graceful=graceful)

    def _stop_locked(
        self, *, raise_on_survivors: bool = True, graceful: bool = True
    ) -> None:
        if not isinstance(graceful, bool):
            raise TypeError("graceful must be boolean")
        heartbeat = self._heartbeat
        self._heartbeat = None
        if heartbeat is not None:
            try:
                heartbeat.stop()
            except PrivateWorkerError as error:
                # The heartbeat stop event is already set. Continue exact worker cleanup.
                note_failure(
                    "omni.minimax_heartbeat_stop_delayed",
                    "The MiniMax heartbeat did not stop before worker cleanup.",
                    component="omni_runtime_supervisor",
                    error=error,
                    code="omni.minimax_heartbeat_stop_delayed",
                )
        process = self._process

        def graceful_stop() -> Mapping[str, Any]:
            requested = process is not None and observe_unreaped_child_exit(process) is None
            if requested:
                try:
                    self._request("/shutdown", payload={}, timeout=5)
                except (OSError, RuntimeError, urllib.error.URLError):
                    pass
                # Retain the session leader until exact containment ends its group.
                deadline = time.monotonic() + 30
                while observe_unreaped_child_exit(process) is None and time.monotonic() < deadline:
                    time.sleep(min(.05, max(0, deadline - time.monotonic())))
            return {
                "requested": requested,
                "exited_before_hard_release": (
                    process is None or observe_unreaped_child_exit(process) is not None
                ),
            }

        try:
            lifecycle_snapshot = (
                None
                if self.worker_lifecycle is None
                else self.worker_lifecycle.get("omni-minimax-music3")
            )
            worker_snapshot = getattr(self, "_worker_snapshot", None)
            expected_gen = (
                None if worker_snapshot is None else worker_snapshot.generation
            )
            lifecycle_owned = (
                lifecycle_snapshot is not None
                and lifecycle_snapshot.state not in {"stopped", "failed", "quarantined"}
                and (expected_gen is None or lifecycle_snapshot.generation == expected_gen)
            )
            exact_survivors: list[int] = []
            exact_contained_stopped = False
            lifecycle_cleanup_unverified = False

            def record_lifecycle_stop(receipt: Any) -> None:
                nonlocal exact_contained_stopped, lifecycle_cleanup_unverified
                exact_contained_stopped = True
                if getattr(receipt, "cleanup_verified", True):
                    self._contained_record = None
                    return
                lifecycle_cleanup_unverified = True
                survivor_pid = getattr(receipt, "process_survivor_pid", None)
                if survivor_pid is None:
                    survivor_pid = getattr(receipt, "survivor_pid", None)
                if survivor_pid is not None:
                    exact_survivors.append(int(survivor_pid))
                elif self._contained_record is not None and getattr(self._contained_record, "pid", None) is not None:
                    exact_survivors.append(int(self._contained_record.pid))

            if lifecycle_owned and lifecycle_snapshot.process is not None:
                stop_receipt = self.worker_lifecycle.stop_worker(
                    "omni-minimax-music3",
                    graceful_stop=graceful_stop if graceful else None,
                    observed_at_ns=max(time.time_ns(), 1),
                    expected_generation=lifecycle_snapshot.generation,
                    contained_record=self._contained_record,
                )
                self._worker_snapshot = self.worker_lifecycle.get(
                    "omni-minimax-music3"
                )
                record_lifecycle_stop(stop_receipt)
                if process is not None:
                    try:
                        process.wait(timeout=1)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
            elif self.containment is not None and self._contained_record is not None:
                if graceful:
                    graceful_stop()
                # The exact containment branch below owns signaling and reaping.
            elif process is not None and process.poll() is None:
                if graceful:
                    try:
                        self._request("/shutdown", payload={}, timeout=5)
                    except (OSError, RuntimeError, urllib.error.URLError):
                        pass
                    try:
                        process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        self._signal_group(process.pid, signal.SIGTERM)
                else:
                    self._signal_group(process.pid, signal.SIGTERM)
                if process.poll() is None:
                    try:
                        process.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        self._signal_group(process.pid, signal.SIGKILL)
                        try:
                            process.wait(timeout=5)
                        except (subprocess.TimeoutExpired, OSError):
                            pass
            if lifecycle_owned and lifecycle_snapshot.process is None:
                stop_receipt = self.worker_lifecycle.stop_worker(
                    "omni-minimax-music3",
                    observed_at_ns=max(time.time_ns(), 1),
                    expected_generation=lifecycle_snapshot.generation,
                    contained_record=self._contained_record,
                )
                self._worker_snapshot = self.worker_lifecycle.get(
                    "omni-minimax-music3"
                )
                record_lifecycle_stop(stop_receipt)
            if (
                not lifecycle_owned
                and self.containment is not None
                and self._contained_record is not None
            ):
                exact_contained_stopped = True
                _, survivor = self.containment.stop_exact(
                    self._contained_record,
                    observed_at_ns=max(time.time_ns(), 1),
                    graceful_timeout_seconds=0,
                )
                if survivor is not None:
                    exact_survivors.append(survivor.pid)
                else:
                    self._contained_record = None
            # W19.5 review P2-9: explicitly poll/reap the exact child handle after any wait timeout so a zombie
            # whose /proc cmdline vanished is either reaped or counted as an unconfirmed survivor.
            child_exited = True
            if process is not None:
                child_exited = process.poll() is not None
                if not child_exited:
                    try:
                        process.wait(timeout=0)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                    child_exited = process.poll() is not None
                if not child_exited:
                    exact_survivors.append(process.pid)
            # W19.5 review P1-2: when exact containment or lifecycle stop already handled this generation's record,
            # do not sweep unrelated component records; only sweep when there was no exact contained/lifecycle stop.
            swept = () if exact_contained_stopped else self.cleanup_owned_processes()
            survivors = tuple(sorted(set((*exact_survivors, *swept))))
            resource_error: Exception | None = None
            if not survivors and not lifecycle_cleanup_unverified:
                try:
                    self._release_resources()
                except Exception as error:
                    note_failure("omni.minimax_lease_release_failed",
                                 "The MiniMax worker's memory claim could not be released after it stopped, so it may "
                                 "stay held until it expires.",
                                 component="omni_runtime_supervisor", error=error,
                                 code="omni.minimax_lease_release_failed", kind="resource")
                    self._resource_release_error = f"{type(error).__name__}: {error}"
                    resource_error = error
                try:
                    self.process_record_path.unlink()
                except FileNotFoundError:
                    pass
            if child_exited:
                self._process = None
            self._last_stop_clean = (
                not survivors and not lifecycle_cleanup_unverified and resource_error is None
            )
            release_empty_workload_cache()
            if (survivors or lifecycle_cleanup_unverified) and raise_on_survivors:
                raise RuntimeError(f"AR MiniMax worker survived shutdown: {survivors}")
            if resource_error is not None and raise_on_survivors:
                raise RuntimeError(
                    "AR MiniMax resource ownership survived shutdown: "
                    f"{self._resource_release_error}"
                ) from resource_error
        finally:
            if self._log_stream is not None:
                self._log_stream.close()
                self._log_stream = None
            self._engine_log.stop_best_effort()


__all__ = [
    "MINIMAX_MUSIC3_DEFAULT_PORT",
    "MiniMaxMusic3Supervisor",
    "OMNI_WORKER_HOST",
]
