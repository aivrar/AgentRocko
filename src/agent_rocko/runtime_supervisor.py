"""Own private engine processes for the single Agent Rocko Linux runtime."""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import IO, Callable, Mapping

from .bounded_subprocess_output import BoundedSubprocessLogFile
from .group_launch import base_interpreter
from .distro_containment import ContainedProcessRecord, DistroProcessContainment
from .gpu_inventory import observe_nvidia_devices
from .process_identity import observe_unreaped_child_exit
from .global_resource_broker import GlobalResourceBroker
from .omni_placement import analyze_omni_placement
from .omni_runtime_supervisor import (
    MINIMAX_MUSIC3_DEFAULT_PORT,
    MiniMaxMusic3Supervisor,
)
from .operation_debug_log import OperationDebugLog
from .log_failure_note import note_failure
from .minimax_content import minimax_content_ready
from .minimax_memory import minimax_memory_estimate
from .private_worker_lifecycle import (
    DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS,
    PrivateWorkerError,
    PrivateWorkerHeartbeat,
    PrivateWorkerLifecycleAuthority,
    PrivateWorkerSnapshot,
    tts_gateway_worker_definition,
)


TTS_ENGINE_HOST = "127.0.0.1"
TTS_ENGINE_DEFAULT_PORT = 18190
TTS_ENGINE_HEALTH_PATH = "/health"
TTS_ENGINE_SHUTDOWN_PATH = "/api/shutdown"
_OMNI_JOB_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
# W19.5 review P1-3: how long a second cancel waits for an in-flight retirement of the same MiniMax worker to settle
# before answering "still stopping" (retryable, never saved as cancelled). Shutdown waits longer for the same claim.
MINIMAX_CANCEL_SETTLE_SECONDS = 15.0
MINIMAX_SHUTDOWN_SETTLE_SECONDS = 240.0


def _bounded_port(
    value: str | int, *, public_port: int, label: str = "internal"
) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} port must be an integer") from exc
    if port < 1 or port > 65535 or port == public_port:
        raise ValueError(f"{label} port must be private and distinct from ingress")
    return port


@dataclass(frozen=True)
class TtsEngineStatus:
    running: bool
    endpoint: str
    pid: int | None
    ready: bool


class SpeechProcessesSurvived(RuntimeError):
    """sw23b: AR-owned speech processes outlived a stop. The message is the one this stop always raised; the count is
    kept for rows a model reads, which carry no process IDs."""

    def __init__(self, survivors: tuple[int, ...]) -> None:
        super().__init__(f"AR-owned TTS processes survived shutdown: {survivors}")
        self.survivor_count = len(survivors)


class AgentRockoRuntimeSupervisor:
    """Start, verify, stop, and force-clean AR-owned private engine processes."""

    def __init__(
        self,
        *,
        source_root: str | Path,
        python_executable: str | Path = base_interpreter(),
        state_root: str | Path = "/var/lib/agent-rocko",
        cache_root: str | Path = "/var/cache/agent-rocko",
        run_root: str | Path = "/run/agent-rocko",
        log_root: str | Path = "/var/log/agent-rocko",
        public_port: int = 10190,
        tts_port: int = TTS_ENGINE_DEFAULT_PORT,
        minimax_port: int = MINIMAX_MUSIC3_DEFAULT_PORT,
        startup_timeout: float = 45.0,
        debug_log: OperationDebugLog | None = None,
        containment: DistroProcessContainment | None = None,
        worker_lifecycle: PrivateWorkerLifecycleAuthority | None = None,
        resource_broker: GlobalResourceBroker | None = None,
    ) -> None:
        self.source_root = Path(source_root).resolve(strict=False)
        self.python_executable = Path(python_executable).resolve(strict=False)
        self.state_root = Path(state_root).resolve(strict=False)
        self.cache_root = Path(cache_root).resolve(strict=False)
        self.run_root = Path(run_root).resolve(strict=False)
        self.log_root = Path(log_root).resolve(strict=False)
        self.debug_log = debug_log or OperationDebugLog(self.log_root)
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
        self.public_port = _bounded_port(
            public_port, public_port=-1, label="public ingress"
        )
        self.tts_port = _bounded_port(
            tts_port, public_port=self.public_port, label="TTS internal"
        )
        self.minimax_port = _bounded_port(
            minimax_port, public_port=self.public_port, label="MiniMax internal"
        )
        if self.minimax_port == self.tts_port:
            raise ValueError("private engine ports must be distinct")
        if startup_timeout <= 0 or startup_timeout > 300:
            raise ValueError("startup_timeout must be within (0, 300]")
        self.startup_timeout = float(startup_timeout)
        self.engine_script = (
            self.source_root / "engines" / "tts_server" / "server" / "tts_api_server.py"
        )
        self.worker_script = (
            self.source_root / "engines" / "tts_server" / "server" / "tts_worker.py"
        )
        self.omni_worker_script = (
            self.source_root
            / "engines"
            / "omni"
            / "server"
            / "minimax_music3_worker.py"
        )
        self.engine_run_root = self.run_root / "engines" / "tts"
        self.token_path = self.engine_run_root / "api_token"
        self.process_record_path = self.engine_run_root / "supervisor-process.json"
        self.engine_log_path = self.log_root / "engines" / "tts" / "engine.log"
        self._process: subprocess.Popen[str] | None = None
        self._contained_record: ContainedProcessRecord | None = None
        self._worker_snapshot: PrivateWorkerSnapshot | None = None
        self._heartbeat: PrivateWorkerHeartbeat | None = None
        self._log_stream: IO[bytes] | None = None
        self._engine_log = BoundedSubprocessLogFile(self.engine_log_path)
        self._stopped = False
        self._lifecycle_lock = threading.RLock()
        self._shutdown_requested = threading.Event()
        self._reconciled_private_workers = False
        self._omni_lock = threading.RLock()
        self._minimax: MiniMaxMusic3Supervisor | None = None
        self._minimax_active_job_id: str | None = None
        # W19.5 review P1-2/P1-3: the one retirement claim (load failure, unload, cancel or shutdown) of the registered
        # child, plus the job_id owned by that retirement across generation unwinds until stop is confirmed.
        self._minimax_retiring: MiniMaxMusic3Supervisor | None = None
        self._minimax_retiring_job_id: str | None = None
        self._minimax_settled = threading.Condition(self._omni_lock)

    @classmethod
    def from_environment(
        cls,
        *,
        debug_log: OperationDebugLog | None = None,
        containment: DistroProcessContainment | None = None,
        worker_lifecycle: PrivateWorkerLifecycleAuthority | None = None,
        resource_broker: GlobalResourceBroker | None = None,
    ) -> "AgentRockoRuntimeSupervisor":
        source_root = os.environ.get(
            "AR_INSTALLED_SOURCE", "/usr/local/share/agent-rocko/source"
        )
        public_port = int(os.environ.get("AR_PORT", "10190"))
        # Separate portable copies share the host network. Ask the kernel for
        # unused private ports instead of inheriting another copy's defaults.
        ports = []
        reservations = []
        try:
            for key in ("AR_TTS_INTERNAL_PORT", "AR_MINIMAX_INTERNAL_PORT"):
                if key in os.environ:
                    port = _bounded_port(os.environ[key], public_port=public_port, label=key)
                else:
                    listener = socket.socket()
                    reservations.append(listener)
                    listener.bind((TTS_ENGINE_HOST, 0))
                    port = listener.getsockname()[1]
                if port == public_port or port in ports:
                    raise ValueError("private engine ports must be distinct from each other and ingress")
                ports.append(port)
            return cls(
                source_root=source_root,
                python_executable=base_interpreter(),  # sw21: kind A, the image's own interpreter
                state_root=os.environ.get("AR_STATE_ROOT", "/var/lib/agent-rocko"),
                cache_root=os.environ.get("AR_CACHE_ROOT", "/var/cache/agent-rocko"),
                run_root=os.environ.get("AR_RUN_ROOT", "/run/agent-rocko"),
                log_root=os.environ.get("AR_LOG_ROOT", "/var/log/agent-rocko"),
                public_port=public_port,
                tts_port=ports[0],
                minimax_port=ports[1],
                debug_log=debug_log,
                containment=containment,
                worker_lifecycle=worker_lifecycle,
                resource_broker=resource_broker,
            )
        finally:
            for listener in reservations:
                listener.close()

    @property
    def endpoint(self) -> str:
        return f"http://{TTS_ENGINE_HOST}:{self.tts_port}"

    def speech_log_tail(self, lines: int = 200) -> dict:
        from .tts_diagnostics import read_speech_log

        return read_speech_log(self.engine_log_path, lines)

    def _runtime_log_details(self) -> dict[str, object]:
        return {
            "python": str(self.python_executable),
            "source_root": str(self.source_root),
            "state_root": str(self.state_root),
            "cache_root": str(self.cache_root),
            "run_root": str(self.run_root),
            "log_root": str(self.log_root),
            "public_port": self.public_port,
            "tts_port": self.tts_port,
            "minimax_port": self.minimax_port,
        }

    def _validate_runtime(self) -> None:
        if sys.platform != "linux":
            raise RuntimeError("embedded Agent Rocko engines require the Linux distro")
        if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
            raise RuntimeError("embedded Agent Rocko engines refuse venv execution")
        if self.python_executable != Path(base_interpreter()).resolve(strict=False):
            raise RuntimeError("engine Python must be the active direct AR interpreter")
        if not self.engine_script.is_file() or not self.worker_script.is_file():
            raise RuntimeError(f"TTS engine source is incomplete at {self.engine_script.parent}")

    def _port_is_available(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            # Match the normal HTTP-server rebinding behavior so a clean,
            # recently stopped engine in TCP TIME_WAIT does not block restart.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((TTS_ENGINE_HOST, self.tts_port))
            except OSError:
                return False
        return True

    def _environment(self) -> dict[str, str]:
        environment = dict(os.environ)
        environment.pop("VIRTUAL_ENV", None)
        environment.pop("PYTHONPATH", None)
        environment.pop("AR_PYTHON_ENVIRONMENT", None)
        from .runtime_limits import source_library_path_for_engine
        source_library = source_library_path_for_engine(self.engine_script)
        if source_library is not None:
            environment["PYTHONPATH"] = source_library
        environment.update(
            {
                "AR_INSTALLED_SOURCE": str(self.source_root),
                "AR_STATE_ROOT": str(self.state_root),
                "AR_CACHE_ROOT": str(self.cache_root),
                "AR_RUN_ROOT": str(self.run_root),
                "AR_LOG_ROOT": str(self.log_root),
                "AR_PORT": str(self.public_port),
                "AR_TTS_INTERNAL_PORT": str(self.tts_port),
                "AR_MINIMAX_INTERNAL_PORT": str(self.minimax_port),
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        # Limit gateway-native audio pools without restricting the parent's
        # CPU affinity: separately admitted model children need its full set.
        from .runtime_limits import (
            bounded_native_cpu_environment, capture_tts_cpu_pool_origin, TTS_CPU_POOL_ORIGIN,
        )
        origin = capture_tts_cpu_pool_origin(environment)
        environment.pop(TTS_CPU_POOL_ORIGIN, None)
        if origin is not None:
            environment[TTS_CPU_POOL_ORIGIN] = origin
        return bounded_native_cpu_environment(environment, threads=1)

    def _write_process_record(self, process: subprocess.Popen[str]) -> None:
        self.engine_run_root.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "1.0.0",
            "owner": "agent-rocko",
            "engine": "tts",
            "pid": process.pid,
            "host": TTS_ENGINE_HOST,
            "port": self.tts_port,
            "python": str(self.python_executable),
            "script": str(self.engine_script),
            "started_at": int(time.time()),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        temporary: Path | None = None
        try:
            with NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.engine_run_root,
                prefix=".supervisor-process.",
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.process_record_path)
            temporary = None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def _health_ready(self, timeout: float = 0.5) -> bool:
        try:
            with urllib.request.urlopen(
                self.endpoint + TTS_ENGINE_HEALTH_PATH, timeout=timeout
            ) as response:
                return 200 <= response.status < 300
        except (OSError, urllib.error.URLError, ValueError):
            return False

    def _private_worker_probe(self, worker: PrivateWorkerSnapshot) -> bool:
        if worker.worker_id == "tts-gateway":
            return self.token_path.is_file() and self._health_ready()
        if worker.worker_id == "omni-minimax-music3":
            with self._omni_lock:
                child = self._minimax
                retiring = child is not None and self._minimax_retiring is child
            if child is None or retiring:
                return False
            try:
                child.health()
            except (OSError, RuntimeError, urllib.error.URLError):
                return False
            return True
        if (
            worker.definition.readiness_kind == "http"
            and worker.definition.host == "127.0.0.1"
            and isinstance(worker.definition.port, int)
            and worker.definition.port > 0
            and worker.definition.readiness_target.startswith("/")
            and (
                worker.definition.capability_id in {"comfy.workflows", "models.inference"}
                or worker.definition.capability_id.startswith("omni.")
            )
        ):
            try:
                with urllib.request.urlopen(
                    "http://"
                    f"{worker.definition.host}:{worker.definition.port}"
                    f"{worker.definition.readiness_target}",
                    timeout=2,
                ) as response:
                    return 200 <= response.status < 300
            except (OSError, urllib.error.URLError, ValueError):
                return False
        return False

    def reconcile_private_workers(self) -> Mapping[str, object]:
        """Adopt only exact, probe-ready workers; quarantine every ambiguity."""

        if self.worker_lifecycle is None:
            return {
                "enabled": False,
                "adopted_worker_ids": [],
                "quarantined_worker_ids": [],
                "resource_leases_released": [],
            }
        if self._reconciled_private_workers:
            return {
                "enabled": True,
                "already_reconciled": True,
                "adopted_worker_ids": [],
                "quarantined_worker_ids": [],
                "resource_leases_released": [],
            }
        result = dict(
            self.worker_lifecycle.reconcile(
                self._private_worker_probe,
                observed_at_ns=max(time.time_ns(), 1),
                worker_ids=("tts-gateway", "omni-minimax-music3"),
            )
        )
        result["resource_leases_released"] = (
            self._reconcile_embedded_resource_leases()
        )
        self._reconciled_private_workers = True
        adopted = self.worker_lifecycle.get("tts-gateway")
        if adopted is not None and adopted.state == "ready":
            self._worker_snapshot = adopted
            self._contained_record = adopted.process
            self._start_tts_heartbeat(adopted)
        return {"enabled": True, **result}

    def _reconcile_embedded_resource_leases(self) -> list[str]:
        if self.resource_broker is None:
            return []
        now = max(time.time_ns(), 1)
        self.resource_broker.recover_missing_local_processes(now_ns=now)
        released: list[str] = []
        for view in self.resource_broker.active_leases():
            receipt = view.receipt
            request = receipt.request
            if request.workload_kind not in {"omni", "tts", "comfy"}:
                continue
            try:
                if self.resource_broker.recover_stopped_local_requests(
                    receipt, now_ns=max(time.time_ns(), now)
                ):
                    released.append(receipt.lease_id)
            except Exception:
                continue
        process_lease_ids = {
            binding.lease_id
            for binding in self.resource_broker.process_bindings(active_only=True)
        }
        activity_lease_ids = {
            binding.lease_id
            for binding in self.resource_broker.activity_bindings(active_only=True)
        }
        for view in self.resource_broker.active_leases():
            receipt = view.receipt
            request = receipt.request
            if (
                request.operation_id != "runtime-omni-minimax-music3"
                or not request.workload_id.startswith("omni-minimax-music3-")
                or receipt.lease_id in process_lease_ids
                or receipt.lease_id in activity_lease_ids
                or view.status != "active"
            ):
                continue
            self.resource_broker.release(
                lease_id=receipt.lease_id,
                fencing_token=receipt.fencing_token,
                owner_instance_id=request.owner_instance_id,
                operation_id=request.operation_id,
                now_ns=max(time.time_ns(), now),
                reason="embedded_worker_restart_reconciled",
            )
            released.append(receipt.lease_id)
        return released

    def _start_tts_heartbeat(self, snapshot: PrivateWorkerSnapshot) -> None:
        # Owned or adopted engine: keep its stdout log bounded while it runs.
        self._engine_log.start_best_effort()
        if self.worker_lifecycle is None:
            return
        if self._heartbeat is not None:
            try:
                self._heartbeat.stop()
            except PrivateWorkerError:
                pass
        self._heartbeat = PrivateWorkerHeartbeat(
            self.worker_lifecycle,
            worker_id=snapshot.worker_id,
            generation=snapshot.generation,
            readiness_probe=lambda: self.token_path.is_file()
            and self._health_ready(),
        )
        self._heartbeat.start()

    def start(
        self,
        *,
        cancelled: Callable[[], bool] | None = None,
        deadline_monotonic_ns: int | None = None,
    ) -> TtsEngineStatus:
        def check_request() -> None:
            if self._shutdown_requested.is_set():
                raise RuntimeError("The private runtime is shutting down")
            if cancelled is not None and cancelled():
                raise RuntimeError("Private TTS gateway startup was cancelled")
            if (
                deadline_monotonic_ns is not None
                and time.monotonic_ns() >= deadline_monotonic_ns
            ):
                raise TimeoutError("Private TTS gateway startup deadline expired")

        check_request()
        while not self._lifecycle_lock.acquire(timeout=0.1):
            check_request()
        try:
            check_request()
            return self._start_locked(check_request)
        finally:
            self._lifecycle_lock.release()

    def _start_locked(self, check_request: Callable[[], None]) -> TtsEngineStatus:
        self._validate_runtime()
        if self._process is not None and observe_unreaped_child_exit(self._process) is None:
            return self.status()
        if self.worker_lifecycle is not None:
            existing = self.worker_lifecycle.get("tts-gateway")
            if existing is not None and existing.state in {"ready", "degraded"}:
                from .process_identity import (
                    observe_process_identity,
                    process_group_execution_absent,
                )
                try:
                    live = self.worker_lifecycle.exact_process_is_live(existing)
                except (OSError, ValueError) as exc:
                    raise RuntimeError(
                        "private TTS gateway process identity is unconfirmed"
                    ) from exc
                if live:
                    self._worker_snapshot = existing
                    self._contained_record = existing.process
                    self._stopped = False
                    self._start_tts_heartbeat(existing)
                    return self.status()
                process = existing.process
                if process is None:
                    raise RuntimeError(
                        "private TTS gateway process identity is unconfirmed"
                    )
                try:
                    observed = observe_process_identity(
                        process.pid,
                        observed_at_ns=max(time.time_ns(), 1),
                        require_live=True,
                    )
                except (OSError, ValueError) as exc:
                    raise RuntimeError(
                        "private TTS gateway process identity is unconfirmed"
                    ) from exc
                if observed.state in {"inaccessible", "unsupported"}:
                    raise RuntimeError(
                        "private TTS gateway process identity is unconfirmed"
                    )
                confirmed_dead = observed.state == "absent" or (
                    observed.state == "running"
                    and observed.process_start_token != process.process_start_token
                )
                if not confirmed_dead:
                    raise RuntimeError(
                        "private TTS gateway process identity is unconfirmed"
                    )
                heartbeat = self._heartbeat
                self._heartbeat = None
                if heartbeat is not None:
                    heartbeat.stop()
                expected_generation = existing.generation
                terminal, survivor = self.containment.stop_exact(
                    process,
                    observed_at_ns=max(time.time_ns(), 1),
                    graceful_timeout_seconds=0,
                )
                if survivor is not None:
                    raise RuntimeError(
                        "private TTS gateway process survived exact stop"
                    )
                try:
                    after = observe_process_identity(
                        process.pid,
                        observed_at_ns=max(time.time_ns(), 1),
                        require_live=True,
                    )
                except (OSError, ValueError) as exc:
                    raise RuntimeError(
                        "private TTS gateway process identity is unconfirmed"
                    ) from exc
                if after.state in {"inaccessible", "unsupported"}:
                    raise RuntimeError(
                        "private TTS gateway process identity is unconfirmed"
                    )
                identity_gone = after.state == "absent" or (
                    after.state == "running"
                    and after.process_start_token != process.process_start_token
                )
                if not identity_gone:
                    raise RuntimeError(
                        "private TTS gateway process identity is unconfirmed"
                    )
                terminal_stopped = (
                    terminal is not None
                    and terminal.status in {"exited", "stopped", "identity_reused"}
                )
                if not (terminal_stopped or (identity_gone and process_group_execution_absent(process.process_group_id))):
                    raise RuntimeError(
                        "private TTS gateway cleanup was not verified before reserve"
                    )
                self._worker_snapshot = self.worker_lifecycle.complete_stop(
                    "tts-gateway",
                    expected_generation=expected_generation,
                    command_id=f"start-retire-dead-tts-{expected_generation}",
                    observed_at_ns=max(time.time_ns(), 1),
                    cleanup_verified=True,
                )
                retired = self.worker_lifecycle.get("tts-gateway")
                if (
                    retired is None
                    or retired.generation != expected_generation
                    or retired.state != "stopped"
                    or not retired.cleanup_verified
                ):
                    raise RuntimeError(
                        "private TTS gateway cleanup was not verified before reserve"
                    )
                self._worker_snapshot = retired
                self._contained_record = None
        check_request()
        self.reconcile_private_workers()
        check_request()
        if self.worker_lifecycle is not None:
            existing = self.worker_lifecycle.get("tts-gateway")
            if existing is not None and existing.state in {"ready", "degraded"}:
                try:
                    live = self.worker_lifecycle.exact_process_is_live(existing)
                except (OSError, ValueError) as exc:
                    raise RuntimeError(
                        "private TTS gateway process identity is unconfirmed"
                    ) from exc
                if not live:
                    raise RuntimeError(
                        "private TTS gateway process identity is unconfirmed"
                    )
                self._worker_snapshot = existing
                self._contained_record = existing.process
                self._stopped = False
                self._start_tts_heartbeat(existing)
                return self.status()
            check_request()
            self._worker_snapshot = self.worker_lifecycle.reserve(
                tts_gateway_worker_definition(self.tts_port),
                holder_id="runtime-supervisor",
                operation_id="runtime-tts-engine",
                command_id=f"start-reserve-tts-{time.time_ns()}",
                observed_at_ns=max(time.time_ns(), 1),
            )
        try:
            if not self._port_is_available():
                if self.worker_lifecycle is not None and self._worker_snapshot is not None:
                    self._worker_snapshot = self.worker_lifecycle.complete_stop(
                        "tts-gateway",
                        expected_generation=self._worker_snapshot.generation,
                        command_id=(
                            f"start-port-conflict-tts-{self._worker_snapshot.generation}"
                        ),
                        observed_at_ns=max(time.time_ns(), 1),
                        cleanup_verified=True,
                        failure_code="worker.port_conflict",
                    )
                raise RuntimeError(f"private TTS listener is already occupied: {self.endpoint}")

            for path in (
                self.state_root,
                self.cache_root,
                self.engine_run_root,
                self.engine_log_path.parent,
            ):
                path.mkdir(parents=True, exist_ok=True)
            self._log_stream = self._engine_log.open_for_child()
            self._engine_log.start()
            command = [
                str(self.python_executable),
                str(self.engine_script),
                "--host",
                TTS_ENGINE_HOST,
                "--port",
                str(self.tts_port),
            ]
            from .python_environment_use import background_repair, launch_argv
            command = launch_argv(command, repair=background_repair, required_packages=(
                "fastapi", "starlette", "pydantic", "pydantic_core", "uvicorn", "python_multipart",
                "annotated_doc", "annotated_types", "click", "typing_inspection",
            ))
            check_request()
            self._stopped = False
            self._process = subprocess.Popen(
                command,
                cwd=self.engine_script.parent,
                env=self._environment(),
                stdin=subprocess.DEVNULL,
                stdout=self._log_stream,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )
            if self.containment is not None:
                self._contained_record = self.containment.register(
                    component_id="tts-engine",
                    operation_id="runtime-tts-engine",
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
                        "tts-gateway",
                        self._contained_record,
                        expected_generation=self._worker_snapshot.generation,
                        command_id=(
                            f"start-attach-tts-{self._worker_snapshot.generation}"
                        ),
                        observed_at_ns=max(time.time_ns(), 1),
                    )
            self._write_process_record(self._process)
            deadline = time.monotonic() + self.startup_timeout
            next_renewal = time.monotonic()
            while time.monotonic() < deadline:
                check_request()
                if observe_unreaped_child_exit(self._process) is not None:
                    raise RuntimeError(
                        f"TTS engine exited during startup with {self._process.returncode}; "
                        f"see {self.engine_log_path}"
                    )
                if self.worker_lifecycle is not None and time.monotonic() >= next_renewal:
                    now = max(time.time_ns(), 1)
                    self._worker_snapshot = self.worker_lifecycle.heartbeat(
                        "tts-gateway",
                        expected_generation=self._worker_snapshot.generation,
                        command_id=f"tts-startup-{now}",
                        observed_at_ns=now,
                    )
                    next_renewal = time.monotonic() + DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS
                if self.token_path.is_file() and self._health_ready():
                    self._stopped = False
                    if self.worker_lifecycle is not None:
                        self._worker_snapshot = self.worker_lifecycle.mark_ready(
                            "tts-gateway",
                            expected_generation=self._worker_snapshot.generation,
                            command_id=(
                                f"start-ready-tts-{self._worker_snapshot.generation}"
                            ),
                            observed_at_ns=max(time.time_ns(), 1),
                        )
                        self._start_tts_heartbeat(self._worker_snapshot)
                    return self.status()
                time.sleep(0.1)
            raise RuntimeError(
                f"TTS engine did not become ready within {self.startup_timeout:.1f}s; "
                f"see {self.engine_log_path}"
            )
        except BaseException:
            self._stop_locked(raise_on_survivors=False, include_omni=False)
            raise

    def _token(self) -> str | None:
        try:
            token = self.token_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return token or None

    def _request_graceful_shutdown(self) -> None:
        token = self._token()
        if not token:
            return
        request = urllib.request.Request(
            self.endpoint + TTS_ENGINE_SHUTDOWN_PATH,
            method="POST",
            headers={"X-TTS-API-Token": token},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                response.read(4096)
        except (OSError, urllib.error.URLError, ValueError):
            return

    def _graceful_tts_stop(self) -> Mapping[str, object]:
        process = self._process
        requested = self._token() is not None
        self._request_graceful_shutdown()
        # Keep the original child waitable until containment has stopped its group.
        deadline = time.monotonic() + 12
        exited = process is None or observe_unreaped_child_exit(process) is not None
        while not exited and time.monotonic() < deadline:
            time.sleep(min(.05, max(0, deadline - time.monotonic())))
            exited = observe_unreaped_child_exit(process) is not None
        return {"requested": requested, "exited_before_hard_release": exited}

    @property
    def _minimax_model_path(self) -> Path:
        # Match the native loader: only atomically published views take priority.
        view = (
            self.state_root / "component-pack-views" / "components" / "omni.minimax-music3"
        )
        model = view / "models" / "official-diffusers"
        if (view / "pack-manifest.json").is_file() and model.is_dir():
            return model
        return (
            self.state_root
            / "models"
            / "minimax_music3"
            / "models"
            / "official-diffusers"
        )

    @staticmethod
    def _available_memory_mb() -> int:
        try:
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
        except (OSError, ValueError, IndexError) as error:
            note_failure("runtime.meminfo_unreadable",
                         "Available memory could not be read, so it was reported as 0 MiB.",
                         component="runtime_supervisor", error=error, code="runtime.meminfo_unreadable")
            pass
        return 0

    @staticmethod
    def _request_bool(payload: Mapping[str, object], name: str, default: bool) -> bool:
        value = payload.get(name, default)
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be a boolean")
        return value

    @staticmethod
    def _request_int(
        payload: Mapping[str, object], name: str, default: int, maximum: int
    ) -> int:
        value = payload.get(name, default)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name} must be an integer")
        if value < 0 or value > maximum:
            raise ValueError(f"{name} is outside the supported range")
        return value

    def minimax_status(self) -> dict[str, object]:
        with self._omni_lock:
            child = self._minimax
            retiring = child is not None and self._minimax_retiring is child
        base: dict[str, object] = {
            "engine": "minimax_music3",
            "content_installed": minimax_content_ready(self._minimax_model_path),
            "license": "MiniMax-Music3 Community License",
            "license_must_be_presented_before_use": True,
            "running": child is not None,
            "model_loaded": False,
        }
        if child is None:
            return base
        if retiring:
            # Unload/cancel runs outside _omni_lock; report it rather than probe a worker that is going away.
            return {**base, "status": "unloading"}
        try:
            health = child.health()
        except (OSError, RuntimeError, urllib.error.URLError):
            return {**base, "status": "unavailable"}
        return {
            **base,
            "status": "ready",
            "model_loaded": bool(health.get("model_loaded")),
            "device": health.get("cuda"),
            "placement": dict(child.placement_plan),
        }

    def minimax_load(self, payload: Mapping[str, object]) -> dict[str, object]:
        if self._shutdown_requested.is_set():
            raise RuntimeError("The private runtime is shutting down")
        details: dict[str, object] = {
            "request": dict(payload),
            "runtime": self._runtime_log_details(),
        }
        with self.debug_log.operation(
            event_type="runtime.minimax.load",
            component="runtime_supervisor",
            message="MiniMax Music 3 load",
            correlation={
                "service_id": "agent_rocko",
                "capability_id": "omni.minimax_music3",
                "engine": "minimax_music3",
            },
            details=details,
        ):
            result = self._minimax_load(payload)
            details["result"] = result
        return result

    def _minimax_load(self, payload: Mapping[str, object]) -> dict[str, object]:
        model_path = self._minimax_model_path
        if not minimax_content_ready(model_path):
            raise FileNotFoundError("MiniMax managed content is not installed")
        allowed = {
            "device",
            "bf16",
            "cpu_offload",
            "cpu_memory_mb",
            "reserve_mb",
        }
        unknown = sorted(set(payload) - allowed)
        if unknown:
            raise ValueError(f"unknown MiniMax load field(s): {', '.join(unknown)}")
        bf16 = self._request_bool(payload, "bf16", True)
        cpu_offload = self._request_bool(payload, "cpu_offload", True)
        estimate = minimax_memory_estimate(model_path, bf16=bf16, cpu_offload=cpu_offload)
        cpu_memory_mb = self._request_int(
            payload, "cpu_memory_mb", estimate["cpu_memory_mb"], 1024 * 1024
        )
        if cpu_memory_mb < estimate["cpu_memory_mb"]:
            raise ValueError(
                f"MiniMax CPU memory estimate must be at least {estimate['cpu_memory_mb']} MiB "
                "for the installed components and selected precision, including cold-load staging"
            )
        reserve_mb = self._request_int(payload, "reserve_mb", 256, 64 * 1024)
        requested_device = payload.get("device")
        if requested_device is not None and not isinstance(requested_device, str):
            raise ValueError("device must be a stable GPU UUID or CUDA identifier")

        devices = observe_nvidia_devices()
        if not devices:
            raise RuntimeError("MiniMax Music 3 requires an NVIDIA CUDA device")
        if not requested_device:
            requested_device = str(
                max(devices, key=lambda item: int(item["vram_free_mb"]))["uuid"]
            )
        placement = analyze_omni_placement(
            model="minimax_music3",
            variant="official-diffusers",
            placement_family="dedicated_single_device",
            estimated_vram_mb=estimate["vram_mb"],
            legacy_device=None,
            placement={
                "mode": "single",
                "primary_device": requested_device,
                "eligible_devices": [requested_device],
                "reserve_mb": reserve_mb,
                "allow_cpu": cpu_offload,
                "cpu_memory_mb": cpu_memory_mb if cpu_offload else 0,
            },
            devices=devices,
            managed_pids={os.getpid()},
            available_worker_memory_mb=self._available_memory_mb(),
        )
        if not placement["valid"]:
            raise RuntimeError(f"MiniMax placement was rejected: {placement['blockers']}")
        if sum(placement["budgets_mb"].values()) < estimate["vram_mb"]:
            raise RuntimeError(
                f"MiniMax requires {estimate['vram_mb']} MiB of GPU memory after offload; "
                "CPU memory cannot satisfy that GPU budget"
            )
        child = MiniMaxMusic3Supervisor(
            source_root=self.source_root,
            placement_plan=placement,
            python_executable=self.python_executable,
            model_path=model_path,
            state_root=self.state_root,
            cache_root=self.cache_root,
            run_root=self.run_root,
            log_root=self.log_root,
            port=self.minimax_port,
            containment=self.containment,
            worker_lifecycle=self.worker_lifecycle,
            resource_broker=self.resource_broker,
            resource_owner_instance_id=(
                self.worker_lifecycle.instance_id
                if self.worker_lifecycle is not None
                else "agent-rocko.local-product"
            ),
            resource_cpu_memory_mb=cpu_memory_mb,
            resource_vram_mb=estimate["vram_mb"],
        )
        with self._omni_lock:
            if self._shutdown_requested.is_set():
                raise RuntimeError("The private runtime is shutting down")
            if self._minimax is not None and self._minimax_retiring is self._minimax:
                raise RuntimeError("MiniMax worker is still unloading; retry when it has stopped")
            if self._minimax is not None:
                raise RuntimeError("MiniMax worker is already running; unload it first")
            self._minimax = child
        try:
            child.start()
            state = child.load(bf16=bf16, cpu_offload=cpu_offload)
        except BaseException as load_error:
            # W19.5 review P1-2: the failed load takes the child's one retirement claim. When an unload or cancel
            # already holds it, that retirement owns the stop and the child stays registered until it settles.
            with self._omni_lock:
                claimed = self._claim_minimax_retirement(child)
            if claimed:
                retired = False
                try:
                    child.stop(raise_on_survivors=True)
                    retired = True
                except Exception as cleanup_error:
                    raise RuntimeError(
                        f"MiniMax load failed ({type(load_error).__name__}: {str(load_error)[:512]}); "
                        f"worker cleanup is incomplete ({type(cleanup_error).__name__}: "
                        f"{str(cleanup_error)[:512]}). Unload this worker before retrying."
                    ) from load_error
                finally:
                    self._settle_minimax_retirement(child, retired=retired)
            raise
        return {
            "running": True,
            "placement": placement,
            "state": state,
            "resource_estimate": estimate,
        }

    def minimax_generate(self, payload: Mapping[str, object]) -> dict[str, object]:
        job_id = payload.get("job_id")
        details: dict[str, object] = {
            "request": dict(payload),
            "request_fields": sorted(str(key) for key in payload),
            "runtime": self._runtime_log_details(),
        }
        with self.debug_log.operation(
            event_type="runtime.minimax.generate",
            component="runtime_supervisor",
            message="MiniMax Music 3 generation",
            correlation={
                "service_id": "agent_rocko",
                "capability_id": "omni.minimax_music3",
                "engine": "minimax_music3",
                "job_id": job_id,
            },
            details=details,
        ):
            result = self._minimax_generate(payload)
            details["result"] = result
        return result

    def _minimax_generate(self, payload: Mapping[str, object]) -> dict[str, object]:
        job_id = payload.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            raise ValueError("MiniMax generation requires a stable job_id")
        with self._omni_lock:
            child = self._minimax
            if child is None:
                raise RuntimeError("MiniMax worker is not running")
            if self._minimax_retiring is child or self._minimax_retiring_job_id is not None:
                raise RuntimeError("MiniMax worker is unloading")
            if self._minimax_active_job_id is not None:
                raise RuntimeError("MiniMax worker already owns an active generation")
            self._minimax_active_job_id = job_id
        try:
            result = child.generate(payload)
        finally:
            with self._omni_lock:
                if self._minimax_active_job_id == job_id:
                    # W19.5 review2 P1-3: if this exact child is retiring (or awaiting retry of a failed stop),
                    # retain its job_id on _minimax_retiring_job_id until confirmed stop so cancel retries still
                    # target this child instead of seeing exact_operation_active=False.
                    if self._minimax is child and self._minimax_retiring is child:
                        self._minimax_retiring_job_id = job_id
                    self._minimax_active_job_id = None
        public = dict(result)
        public.pop("output_path", None)
        public["output_url"] = (
            f"/api/minimax_music3/outputs/{result['job_id']}/01.wav"
        )
        return public

    def minimax_unload(self) -> dict[str, object]:
        details: dict[str, object] = {"runtime": self._runtime_log_details()}
        with self.debug_log.operation(
            event_type="runtime.minimax.unload",
            component="runtime_supervisor",
            message="MiniMax Music 3 unload",
            correlation={
                "service_id": "agent_rocko",
                "capability_id": "omni.minimax_music3",
                "engine": "minimax_music3",
            },
            details=details,
        ):
            result = self._minimax_unload()
            details["result"] = result
        return result

    def minimax_cancel(self, job_id: str) -> dict[str, object]:
        """Cancel an in-flight MiniMax effect by retiring its exact worker.

        The worker serializes model-changing requests and exposes no
        cooperative generation-cancel route.  Exact contained process
        retirement is therefore the only truthful cancellation boundary; it
        also releases the worker's H2 lease and unloads its weights.
        """

        if not isinstance(job_id, str) or not job_id:
            raise ValueError("job_id must be non-empty text")
        details: dict[str, object] = {
            "runtime": self._runtime_log_details(),
            "job_id_sha256": hashlib.sha256(job_id.encode("utf-8")).hexdigest(),
        }
        with self.debug_log.operation(
            event_type="runtime.minimax.cancel",
            component="runtime_supervisor",
            message="MiniMax Music 3 exact-worker cancellation",
            correlation={
                "service_id": "agent_rocko",
                "capability_id": "omni.minimax_music3",
                "engine": "minimax_music3",
            },
            details=details,
        ):
            result = self._minimax_cancel(job_id)
            details["result"] = result
        return result

    def _claim_minimax_retirement(
        self, child: MiniMaxMusic3Supervisor, *, job_id: str | None = None
    ) -> bool:
        """With _omni_lock held: take the one retirement claim of this exact registered child. False when the child
        is no longer registered or another retirement already holds the claim."""
        if self._minimax is not child or self._minimax_retiring is not None:
            return False
        self._minimax_retiring = child
        if job_id is not None:
            self._minimax_retiring_job_id = job_id
        elif self._minimax_active_job_id is not None:
            self._minimax_retiring_job_id = self._minimax_active_job_id
        return True

    def _settle_minimax_retirement(
        self, child: MiniMaxMusic3Supervisor, *, retired: bool
    ) -> None:
        """End this child's retirement claim. A confirmed stop drops the exact child (never a newer one); a failed
        one keeps it (and its job) registered so a later unload or cancel claims and retries it. Waiters wake."""
        with self._omni_lock:
            if retired and self._minimax is child:
                self._minimax = None
                self._minimax_active_job_id = None
                self._minimax_retiring_job_id = None
            if self._minimax_retiring is child:
                self._minimax_retiring = None
            self._minimax_settled.notify_all()

    def _await_minimax_retirement(
        self, child: MiniMaxMusic3Supervisor, timeout: float
    ) -> bool:
        """With _omni_lock held: wait until no retirement claims this child. True when it settled in time."""
        deadline = time.monotonic() + timeout
        while self._minimax_retiring is child:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            self._minimax_settled.wait(remaining)
        return True

    def _minimax_cancel(self, job_id: str) -> dict[str, object]:
        with self._omni_lock:
            child = self._minimax
            effective_job_id = self._minimax_active_job_id or self._minimax_retiring_job_id
            if child is not None and effective_job_id is not None and effective_job_id != job_id:
                return {
                    "running": True,
                    "cancelled": False,
                    "exact_operation_active": False,
                    "worker_retired": False,
                }
            if child is not None and self._minimax_retiring is child:
                # W19.5 review P1-3: another retirement is stopping this exact worker. Wait for it to settle: a
                # confirmed stop is this cancel's answer, a failed one is claimed again below, and a stop still
                # running answers "pending" so the operation is never saved as cancelled before the worker stops.
                if not self._await_minimax_retirement(child, MINIMAX_CANCEL_SETTLE_SECONDS):
                    return {
                        "running": True,
                        "cancelled": False,
                        "unloading": True,
                        "pending": True,
                        "worker_retired": False,
                    }
                if self._minimax is not child:
                    return {
                        "running": False,
                        "cancelled": True,
                        "worker_retired": True,
                        "model_loaded": False,
                    }
            child = self._minimax
            effective_job_id = self._minimax_active_job_id or self._minimax_retiring_job_id
            if child is not None and effective_job_id != job_id:
                return {
                    "running": True,
                    "cancelled": False,
                    "exact_operation_active": False,
                    "worker_retired": False,
                }
            if child is None:
                return {
                    "running": False,
                    "cancelled": False,
                    "already_stopped": True,
                }
            self._claim_minimax_retirement(child, job_id=job_id)
        # Stop the worker outside _omni_lock so status reads, probes and discards never wait on it.
        retired = False
        try:
            child.stop(graceful=False)
            retired = True
        finally:
            self._settle_minimax_retirement(child, retired=retired)
        return {
            "running": False,
            "cancelled": True,
            "worker_retired": True,
            "model_loaded": False,
        }

    def _minimax_unload(self) -> dict[str, object]:
        with self._omni_lock:
            child = self._minimax
            active_job_id = self._minimax_active_job_id
            if child is None:
                return {"running": False, "unloaded": True}
            if not self._claim_minimax_retirement(child):
                return {"running": True, "unloaded": False, "unloading": True}
        # The native unload (HTTP, up to 180 s) and the stop run outside _omni_lock; the claim refuses a second load,
        # a generation or another retirement until it settles.
        retired = False
        try:
            result = self._retire_minimax(child, active_job_id)
            retired = True
            return result
        finally:
            self._settle_minimax_retirement(child, retired=retired)

    def _retire_minimax(
        self, child: MiniMaxMusic3Supervisor, active_job_id: str | None
    ) -> dict[str, object]:
        if active_job_id is not None:
            child.stop(graceful=False)
            return {
                "running": False,
                "unloaded": True,
                "active_generation_retired": True,
            }
        try:
            state = child.unload()
        except Exception as unload_error:
            note_failure("minimax.unload_failed",
                         "The MiniMax music worker could not unload gracefully, so it was stopped and retired.",
                         component="runtime_supervisor", error=unload_error,
                         code="minimax.unload_failed", log=self.debug_log)
            try:
                child.stop(graceful=False)
            except Exception as cleanup_error:
                raise RuntimeError(
                    f"MiniMax unload failed ({type(unload_error).__name__}); "
                    f"worker cleanup is incomplete ({type(cleanup_error).__name__})."
                ) from unload_error
            return {"running": False, "unloaded": True, "worker_retired": True}
        child.stop()
        return {"running": False, "unloaded": True, "state": state}

    def minimax_output_path(self, job_id: str, filename: str) -> Path:
        if not _OMNI_JOB_ID.fullmatch(job_id) or filename != "01.wav":
            raise ValueError("invalid MiniMax output identity")
        root = (
            self.state_root / "outputs" / "omni" / "minimax_music3"
        ).resolve(strict=False)
        target = (root / job_id / filename).resolve(strict=False)
        if target.parent.parent != root or not target.is_file():
            raise FileNotFoundError("MiniMax output was not found")
        return target

    def minimax_discard_output(self, job_id: str) -> bool:
        """Remove one finished private job folder after AR stored its artifact."""

        if not _OMNI_JOB_ID.fullmatch(job_id):
            raise ValueError("invalid MiniMax output identity")
        with self._omni_lock:
            if self._minimax_active_job_id == job_id:
                raise RuntimeError("MiniMax output is still being generated")
        root = (
            self.state_root / "outputs" / "omni" / "minimax_music3"
        ).resolve(strict=False)
        folder = root / job_id
        if folder.is_symlink() or not folder.is_dir():
            return False
        if folder.resolve(strict=True).parent != root:
            raise ValueError("MiniMax output folder escapes the managed root")
        for entry in folder.iterdir():
            if entry.name != "01.wav" or entry.is_symlink() or not entry.is_file():
                raise ValueError("MiniMax output folder holds unexpected entries")
        (folder / "01.wav").unlink(missing_ok=True)
        folder.rmdir()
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

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except (OSError, ProcessLookupError):
            return False
        return True

    def _owned_process_ids(self, *, include_omni: bool = True) -> tuple[int, ...]:
        if sys.platform != "linux" or not Path("/proc").is_dir():
            return ()
        exact_scripts = {
            os.fsencode(str(self.engine_script)),
            os.fsencode(str(self.worker_script)),
        }
        if include_omni:
            exact_scripts.add(os.fsencode(str(self.omni_worker_script)))
        owned: list[int] = []
        current = os.getpid()
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if pid <= 1 or pid == current:
                continue
            try:
                arguments = (entry / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if exact_scripts.intersection(arguments):
                owned.append(pid)
        return tuple(sorted(owned))

    def cleanup_owned_processes(self, *, include_omni: bool = True) -> tuple[int, ...]:
        """Bounded fallback cleanup using exact AR engine script arguments."""
        if self.containment is not None:
            survivors: list[int] = []
            components = ("tts-engine", "omni-minimax-music3") if include_omni else ("tts-engine",)
            for component_id in components:
                for record in self.containment.active(component_id=component_id):
                    _, survivor = self.containment.stop_exact(
                        record, observed_at_ns=max(time.time_ns(), 1)
                    )
                    if survivor is not None:
                        survivors.append(survivor.pid)
            return tuple(sorted(set(survivors)))
        targets = self._owned_process_ids(include_omni=include_omni)
        for pid in targets:
            self._signal_group(pid, signal.SIGTERM)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and any(
            self._pid_alive(pid) for pid in targets
        ):
            time.sleep(0.05)
        survivors = tuple(pid for pid in targets if self._pid_alive(pid))
        for pid in survivors:
            self._signal_group(pid, signal.SIGKILL)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and any(
            self._pid_alive(pid) for pid in survivors
        ):
            time.sleep(0.05)
        return tuple(pid for pid in survivors if self._pid_alive(pid))

    def stop(self, *, raise_on_survivors: bool = True) -> None:
        # Signal before waiting: a pending start must abort rather than hold
        # shutdown until its full readiness timeout, or spawn after shutdown.
        self._shutdown_requested.set()
        with self._lifecycle_lock:
            self._stop_locked(raise_on_survivors=raise_on_survivors)

    def stop_speech(
        self, *, before_stop: Callable[[], None] | None = None
    ) -> dict[str, object]:
        """sw23: end only the speech gateway, so a later start() is a normal first start. stop() stays AR's own
        one-way shutdown; MiniMax is left alone. before_stop runs under the lifecycle lock just before the stop and
        refuses by raising (the speech service checks there that nothing would be cut).
        sw23b: workers_swept says whether this stop also ends every speech worker process by its script. Only the
        fallback without process containment does (cleanup_owned_processes); with containment only the gateway's
        own process group is signalled, and its workers, each in its own session, are ended by the gateway's own
        shutdown or, when it never ran one, by its next start (kill_orphan_workers)."""
        with self._lifecycle_lock:
            if self._shutdown_requested.is_set():
                raise RuntimeError("The private runtime is shutting down")
            was_running = self._running_process_id() is not None
            snapshot = (
                None
                if self.worker_lifecycle is None
                else self.worker_lifecycle.get("tts-gateway")
            )
            generation_pending = snapshot is not None and not (
                snapshot.state == "stopped" and snapshot.cleanup_verified
            )
            if (
                not was_running
                and not self._owned_process_ids(include_omni=False)
                and not generation_pending
            ):
                return {"status": "stopped", "was_running": False}
            if before_stop is not None:
                before_stop()
            self._stop_locked(raise_on_survivors=True, include_omni=False)
            if self.worker_lifecycle is not None:
                snapshot = self.worker_lifecycle.get("tts-gateway")
                if snapshot is not None and not (
                    snapshot.state == "stopped" and snapshot.cleanup_verified
                ):
                    receipt = self.worker_lifecycle.stop_worker(
                        "tts-gateway",
                        observed_at_ns=max(time.time_ns(), 1),
                        expected_generation=snapshot.generation,
                    )
                    snapshot = self.worker_lifecycle.get("tts-gateway")
                    if not (
                        receipt.final_state == "stopped"
                        and receipt.cleanup_verified
                        and snapshot is not None
                        and snapshot.state == "stopped"
                        and snapshot.cleanup_verified
                    ):
                        raise RuntimeError(
                            "private TTS gateway generation was not verified stopped"
                        )
            return {"status": "stopped", "was_running": was_running, "workers_swept": self.containment is None}

    def _stop_locked(
        self, *, raise_on_survivors: bool = True, include_omni: bool = True
    ) -> None:
        if self._stopped:
            return
        heartbeat = self._heartbeat
        self._heartbeat = None
        if heartbeat is not None:
            heartbeat.stop()
        minimax_incomplete = False
        if include_omni:
            # W19.5 review3 P1-2: shutdown takes the same one retirement claim; an unload, cancel or failed load
            # already stopping the child settles first (bounded). Keep the child registered until positive cleanup
            # confirmation (including when raise_on_survivors=False), never call stop() unowned, and never run a
            # component-wide sweep or mark shutdown stopped while MiniMax retirement is incomplete.
            with self._omni_lock:
                minimax = self._minimax
                settled = minimax is None or self._await_minimax_retirement(
                    minimax, MINIMAX_SHUTDOWN_SETTLE_SECONDS
                )
                minimax = self._minimax if settled else minimax
                claimed = settled and minimax is not None and self._claim_minimax_retirement(minimax)
                minimax_active = (
                    self._minimax_active_job_id is not None
                    or self._minimax_retiring_job_id is not None
                )
            if minimax is not None:
                if not claimed:
                    minimax_incomplete = True
                    if raise_on_survivors:
                        raise RuntimeError(
                            "MiniMax worker retirement is still in progress during shutdown"
                        )
                else:
                    retired = False
                    try:
                        minimax.stop(
                            raise_on_survivors=raise_on_survivors,
                            graceful=not minimax_active,
                        )
                        retired = bool(getattr(minimax, "_last_stop_clean", True))
                    finally:
                        self._settle_minimax_retirement(minimax, retired=retired)
                        if not retired:
                            minimax_incomplete = True
        process = self._process
        lifecycle_snapshot = (
            None
            if self.worker_lifecycle is None
            else self.worker_lifecycle.get("tts-gateway")
        )
        lifecycle_owned = (
            lifecycle_snapshot is not None
            and lifecycle_snapshot.state not in {"stopped", "failed", "quarantined"}
        )
        exact_survivors: list[int] = []
        lifecycle_cleanup_unverified = False

        def record_lifecycle_stop(receipt: object) -> None:
            nonlocal lifecycle_cleanup_unverified
            if getattr(receipt, "cleanup_verified", True):
                self._contained_record = None
                return
            lifecycle_cleanup_unverified = True
            survivor_pid = getattr(receipt, "process_survivor_pid", None)
            if survivor_pid is None:
                survivor_pid = getattr(receipt, "survivor_pid", None)
            if survivor_pid is not None:
                exact_survivors.append(int(survivor_pid))
            elif (
                self._contained_record is not None
                and getattr(self._contained_record, "pid", None) is not None
            ):
                exact_survivors.append(int(self._contained_record.pid))

        if lifecycle_owned and lifecycle_snapshot.process is not None:
            stop_receipt = self.worker_lifecycle.stop_worker(
                "tts-gateway",
                graceful_stop=self._graceful_tts_stop,
                observed_at_ns=max(time.time_ns(), 1),
            )
            self._worker_snapshot = self.worker_lifecycle.get("tts-gateway")
            record_lifecycle_stop(stop_receipt)
            if process is not None:
                try:
                    process.wait(timeout=1)
                except (subprocess.TimeoutExpired, OSError):
                    pass
        elif self.containment is not None and self._contained_record is not None:
            self._graceful_tts_stop()
            # The exact containment branch below owns signaling and reaping.
        elif process is not None and process.poll() is None:
            self._request_graceful_shutdown()
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                self._signal_group(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._signal_group(process.pid, signal.SIGKILL)
                    try:
                        process.wait(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
        if lifecycle_owned and lifecycle_snapshot.process is None:
            stop_receipt = self.worker_lifecycle.stop_worker(
                "tts-gateway",
                observed_at_ns=max(time.time_ns(), 1),
            )
            self._worker_snapshot = self.worker_lifecycle.get("tts-gateway")
            record_lifecycle_stop(stop_receipt)
        if (
            not lifecycle_owned
            and self.containment is not None
            and self._contained_record is not None
        ):
            _, survivor = self.containment.stop_exact(
                self._contained_record,
                observed_at_ns=max(time.time_ns(), 1),
                graceful_timeout_seconds=0,
            )
            if survivor is not None:
                exact_survivors.append(int(survivor.pid))
            else:
                self._contained_record = None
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
                exact_survivors.append(int(process.pid))
        with self._omni_lock:
            sweep_omni = include_omni and not minimax_incomplete and self._minimax is None
        fallback_survivors = (
            self.cleanup_owned_processes()
            if sweep_omni
            else self.cleanup_owned_processes(include_omni=False)
        )
        survivors = tuple(sorted(set((*exact_survivors, *fallback_survivors))))
        if self._log_stream is not None:
            self._log_stream.close()
            self._log_stream = None
        self._engine_log.stop_best_effort()
        if not survivors and not lifecycle_cleanup_unverified:
            for path in (self.process_record_path, self.token_path):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
        if child_exited and not survivors and not lifecycle_cleanup_unverified:
            self._process = None
        self._stopped = (
            not survivors
            and not lifecycle_cleanup_unverified
            and include_omni
            and not minimax_incomplete
        )
        if (survivors or lifecycle_cleanup_unverified) and raise_on_survivors:
            raise SpeechProcessesSurvived(survivors)

    def _running_process_id(self) -> int | None:
        process = self._process
        if self.worker_lifecycle is not None:
            snapshot = self.worker_lifecycle.get("tts-gateway")
            if (
                snapshot is not None
                and snapshot.process is not None
                and snapshot.state not in {"stopped", "failed", "quarantined"}
            ):
                try:
                    live = self.worker_lifecycle.exact_process_is_live(snapshot)
                except (OSError, ValueError):
                    return None
                if live:
                    return snapshot.process.pid
                return None
        if process is not None and observe_unreaped_child_exit(process) is None:
            return process.pid
        return None

    @property
    def gateway_running(self) -> bool:
        """Observe exact process ownership without making a private HTTP call."""
        return self._running_process_id() is not None

    def speech_cache_maintenance(self, *, review_id: str | None = None) -> dict:
        from .speech_cache import maintain_speech_cache

        # start() uses this same lock. A review never stops workers implicitly.
        with self._lifecycle_lock:
            if (self.gateway_running or self._owned_process_ids(include_omni=False)
                    or (self.containment is not None
                        and self.containment.active(component_id="tts-engine"))):
                raise ValueError("Stop the Speech runtime before reviewing or clearing its caches")
            return maintain_speech_cache(self.cache_root, review_id=review_id)

    @property
    def engines_running(self) -> bool:
        return self.gateway_running or (
            self.containment is not None
            and bool(self.containment.active(component_id="omni-minimax-music3"))
        )

    def status(self) -> TtsEngineStatus:
        pid = self._running_process_id()
        return TtsEngineStatus(
            running=pid is not None,
            endpoint=self.endpoint,
            pid=pid,
            ready=pid is not None and self._health_ready(),
        )

    def proxy_headers(self) -> Mapping[str, str]:
        token = self._token()
        if not token:
            raise RuntimeError("TTS engine token is unavailable")
        return {"X-TTS-API-Token": token}


@dataclass
class RuntimeSupervisorShutdownParticipant:
    runtime: AgentRockoRuntimeSupervisor
    participant_id: str = "embedded-runtime"

    def stop(self) -> Mapping[str, object]:
        before = self.runtime.status()
        self.runtime.stop()
        return {
            "was_running": before.running,
            "endpoint": before.endpoint,
            "stopped": True,
        }


def cleanup_from_environment() -> int:
    supervisor = AgentRockoRuntimeSupervisor.from_environment()
    survivors = supervisor.cleanup_owned_processes()
    return 1 if survivors else 0


__all__ = [
    "AgentRockoRuntimeSupervisor",
    "RuntimeSupervisorShutdownParticipant",
    "TTS_ENGINE_DEFAULT_PORT",
    "TTS_ENGINE_HOST",
    "TtsEngineStatus",
    "cleanup_from_environment",
]
