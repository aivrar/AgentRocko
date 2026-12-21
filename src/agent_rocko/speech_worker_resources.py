"""Resident Speech allocations share H2 with every other creative engine.

The parent reserves the interpreter before launch. The session-leading child
binds that ticket before Torch imports, then reserves each model/cache load.
Reservations are conservative estimates, not hard OS memory limits. Failed or
uncertain allocations keep their claims until the exact process group is gone.
"""
from __future__ import annotations

import contextlib
import logging
import json
import signal
import sqlite3
import math
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator

from .global_resource_broker import GlobalResourceBroker, GlobalResourceLeaseRejected
from .global_resource_contracts import GlobalResourceLeaseReceipt, GlobalResourceRequest
from .process_identity import observe_process_identity
from .resource_contracts import AdmissionClass, ResourceVector
from .asr_choices import ASR_MEMORY_ESTIMATES
from .tts_engine_registry import TTS_ENGINES

_GIB = 1024**3
_LEASE_NS = 120_000_000_000
_ENV = "AR_SPEECH_RESOURCE_RECEIPT"
_PARENT_ENV = "AR_SPEECH_PARENT_IDENTITY"
_GPU_KEYS_ENV = "AR_SPEECH_GPU_KEYS"  # stable GPU identities in worker-local order
_OWNER = "speech-worker."
_log = logging.getLogger(__name__)


class SpeechEffectDeferred(GlobalResourceLeaseRejected):
    """Exact ownership is valid, but no native synthesis/transcription may start."""

    def __init__(self, worker_id: str, reason: str) -> None:
        super().__init__(f"Speech is waiting for resources: {reason}")
        self.worker_id, self.reason = worker_id, reason

    def as_detail(self) -> dict:
        return {"code": "speech_resource_deferred", "native_effect_started": False,
                "worker_id": self.worker_id, "reason": self.reason}


def configured_broker() -> GlobalResourceBroker | None:
    from .harness_bootstrap import (
        global_resource_broker_enabled, global_resource_broker_from_environment,
    )
    if not global_resource_broker_enabled():
        return None  # Explicit standalone mode; enabled-but-broken never bypasses.
    return global_resource_broker_from_environment().broker


def _vector(*, ram: int, gpu: str | None, vram: int, base: bool = False,
            cpu_millicores: int = 1000, vram_by_device: dict[str, int] | None = None) -> ResourceVector:
    devices = dict(vram_by_device) if vram_by_device is not None else ({gpu: vram} if gpu else {})
    return ResourceVector(
        cpu_millicores=cpu_millicores if base else 0, ram_bytes=ram,
        process_slots=1 if base else 0, io_read_bytes_per_second=0,
        io_write_bytes_per_second=0, vram_bytes_by_device=devices,
    )


def _request(worker_id: str, resources: ResourceVector, *, base: bool) -> GlobalResourceRequest:
    if not re.fullmatch(r"[a-z0-9_]+-[0-9a-f]{32}", worker_id):
        raise ValueError("Speech requires a unique worker incarnation")
    suffix = "base" if base else uuid.uuid4().hex
    return GlobalResourceRequest(
        schema_version=1, request_id=f"speech-{worker_id}-{suffix}",
        operation_id=worker_id, workload_id=f"speech-{worker_id}-{suffix}",
        workload_kind="tts", owner_instance_id=_OWNER + worker_id,
        admission_class=AdmissionClass("batch"), requested=resources,
        submitted_at_ns=max(time.time_ns(), 1), lease_duration_ns=_LEASE_NS,
        priority=100, preemptible=False,
    )


def _admit(broker: GlobalResourceBroker, request: GlobalResourceRequest, *,
           wait_seconds: float = 0, cancelled: threading.Event | None = None) -> GlobalResourceLeaseReceipt:
    deadline = time.monotonic() + wait_seconds
    retry_delay = .25
    while True:
        if cancelled is not None and cancelled.is_set():
            raise GlobalResourceLeaseRejected("Speech launch cancelled before allocation")
        try:
            result = broker.admit(request, now_ns=max(time.time_ns(), 1))
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", 0) & 0xff not in {
                sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED
            }:
                raise
            reason = "broker_busy"
        else:
            if result.admitted and result.receipt is not None:
                return result.receipt
            reason = result.reason
        remaining = deadline - time.monotonic()
        # Only the broker's explicit transient pressure reasons are retried.
        # Configuration/capacity/idempotency errors stay immediate. Only CPU
        # and unknown refusals have a shared negative hold; this waiter's
        # backoff also limits fresh RAM/VRAM/loading probes without caching
        # healthy samples or delaying unrelated smaller requests.
        if (not (reason.startswith("host_pressure_") or reason == "broker_busy")
                or remaining <= 0):
            raise GlobalResourceLeaseRejected(f"Speech is waiting for resources: {reason}")
        if cancelled is not None:
            cancelled.wait(min(retry_delay, remaining))
        else:
            time.sleep(min(retry_delay, remaining))
        retry_delay = min(2., retry_delay * 2)


def _release(broker: GlobalResourceBroker, receipt: GlobalResourceLeaseReceipt, reason: str) -> None:
    broker.release(
        lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id, now_ns=max(time.time_ns(), 1), reason=reason,
    )


def _gpu_key(device: str) -> str | None:
    if device == "cpu":
        return None
    if not re.fullmatch(r"cuda:[0-9]+", device):
        raise ValueError("Speech device must be cpu or a physical CUDA index")
    # The gateway and nvidia-smi use physical indices. Persist the stable UUID,
    # never the child's remapped cuda:0, in the global budget.
    result = subprocess.run(
        ["nvidia-smi", "-i", device.split(":")[1], "--query-gpu=uuid", "--format=csv,noheader"],
        capture_output=True, text=True, timeout=3,
    )
    value = result.stdout.strip()
    if result.returncode or not re.fullmatch(r"GPU-[0-9a-fA-F-]{36}", value):
        raise RuntimeError("Speech cannot establish the selected GPU's resource identity")
    return value


class SpeechWorkerLaunch:
    """Parent's durable, pre-Popen interpreter reservation."""

    def __init__(self, broker: GlobalResourceBroker, receipt: GlobalResourceLeaseReceipt,
                 gpu_keys: tuple[str, ...] = ()):
        self.broker, self.receipt, self.gpu_keys = broker, receipt, gpu_keys

    @classmethod
    def prepare(cls, worker_id: str, device: str, *, cancelled: threading.Event | None = None,
                extra_devices: tuple[str, ...] = (), cpu_millicores: int = 1000) -> SpeechWorkerLaunch | None:
        """Reserve the interpreter: CPU, RAM and a CUDA context per visible GPU.

        ``device`` is the primary physical device; ``extra_devices`` are the
        other physical GPUs a split placement makes visible, in local order.
        """
        broker = configured_broker()
        if broker is None:
            return None
        if not 1000 <= cpu_millicores <= 64_000:
            raise ValueError("Speech worker CPU claim is out of range")
        keys = tuple(key for key in (_gpu_key(item) for item in (device, *extra_devices)) if key)
        if len(set(keys)) != len(keys):
            raise ValueError("Speech worker devices must be distinct")
        vector = _vector(ram=_GIB, gpu=None, vram=0, base=True, cpu_millicores=cpu_millicores,
                         vram_by_device={key: _GIB // 2 for key in keys})
        request = _request(worker_id, vector, base=True)
        return cls(broker, _admit(broker, request, wait_seconds=30, cancelled=cancelled), keys)

    def environment(self) -> dict[str, str]:
        parent = observe_process_identity(os.getpid(), observed_at_ns=max(time.time_ns(), 1))
        if parent.exact_identity is None:
            raise RuntimeError("Speech gateway cannot establish its lifetime owner")
        environment = {_ENV: self.receipt.to_json().decode("utf-8"),
                       _PARENT_ENV: json.dumps({"pid": parent.pid, "start_token": parent.process_start_token})}
        if len(self.gpu_keys) > 1:
            environment[_GPU_KEYS_ENV] = json.dumps(list(self.gpu_keys))
        return environment

    def not_spawned(self) -> None:
        """Only for a Popen failure, before any child could consume the ticket."""
        _release(self.broker, self.receipt, "speech_process_not_launched")

    def stopped(self) -> None:
        remaining = recover_stopped_speech_resources(self.broker, self.receipt.request.operation_id)
        # A child can die before binding its ticket. The caller has separately
        # proved its exact Popen child and entire group gone before this method.
        view = self.broker.lease_view(self.receipt.lease_id)
        if (view.status == "active" and view.receipt == self.receipt
                and not self.broker.process_bindings(lease_id=self.receipt.lease_id)):
            _release(self.broker, view.receipt, "speech_child_stopped_before_binding")
        remaining = [i for i in remaining if self.broker.lease_view(i).status not in _TERMINAL]
        if remaining or self.broker.lease_view(self.receipt.lease_id).status not in _TERMINAL:
            raise RuntimeError("Speech cleanup retains unconfirmed resource ownership")


_TERMINAL = frozenset({"released", "expired", "revoked"})


def recover_stopped_speech_resources(
    broker: GlobalResourceBroker, worker_id: str | None = None, *,
    exclude_worker_ids: set[str] | None = None,
) -> list[str]:
    """Reconcile only broker-proven exited Speech owners; never kill a process."""
    remaining = []
    for view in broker.active_leases():
        receipt = view.receipt
        request = receipt.request
        if request.workload_kind != "tts" or request.owner_instance_id != _OWNER + request.operation_id:
            continue
        if worker_id is not None and request.operation_id != worker_id:
            continue
        if exclude_worker_ids and request.operation_id in exclude_worker_ids:
            continue
        recovered = False
        for _ in range(2):
            cur = broker.lease_view(receipt.lease_id)
            if cur.status in _TERMINAL:
                recovered = True
                break
            if cur.status == "active" and cur.receipt != receipt:
                break
            try:
                recovered = broker.recover_stopped_local_requests(cur.receipt, now_ns=max(time.time_ns(), 1))
                break
            except GlobalResourceLeaseRejected:
                latest = broker.lease_view(receipt.lease_id)
                if latest.status in _TERMINAL:
                    recovered = True
                    break
                if latest.status != "cleanup_required" or latest.receipt == cur.receipt:
                    break
        if not recovered:
            remaining.append(receipt.lease_id)
    return [i for i in remaining if broker.lease_view(i).status not in _TERMINAL]


def model_memory_estimate(model: str, estimate_gib: float, *, whisper_size: str | None = None,
                          precision: str | None = None) -> tuple[int, int]:
    """Host load peak plus device envelope; cache members are booked separately.

    Host staging remains necessary for CUDA loads. Do not multiply a model's
    estimate down for half precision: loaders may stage full-precision weights.
    Whisper's table includes decoder working space, not just checkpoint bytes.
    """
    if model == "whisper":
        size = (whisper_size or "").removesuffix(".en")
        if size not in ASR_MEMORY_ESTIMATES:
            raise ValueError("Whisper size has no supported resource estimate")
        amount = ASR_MEMORY_ESTIMATES[size]
    else:
        if not math.isfinite(estimate_gib) or estimate_gib < 0:
            raise ValueError("Speech model resource estimate is invalid")
        amount = max(.5, estimate_gib)
    vram = math.ceil(amount * _GIB * (2 if precision == "fp32" and model != "whisper" else 1))
    if model == 'whisper':
        from .asr_choices import ASR_HOST_MEMORY_ESTIMATES
        return math.ceil(ASR_HOST_MEMORY_ESTIMATES[size] * _GIB), vram
    host_gib = TTS_ENGINES.get(model, {}).get("host_ram_gb")
    if host_gib is not None:
        # Some engines reserve a large GPU KV/cache envelope rather than just
        # weights. Their host staging peak is an independent registry estimate.
        if (type(host_gib) not in (int, float) or not math.isfinite(host_gib)
                or host_gib <= 0):
            raise ValueError("Speech model host memory estimate is invalid")
        return math.ceil(host_gib * _GIB * (2 if precision == "fp32" else 1)), vram
    return max(_GIB, vram * 2), vram




def voxtral_stage_memory_utilizations(total_bytes: int, admitted_bytes: int) -> dict[str, float]:
    """Bound both Omni stages to the model's absolute claim, with 10% overhead."""
    if (type(total_bytes) is not int or type(admitted_bytes) is not int
            or not 0 < admitted_bytes < total_bytes):
        raise ValueError("Voxtral's admitted memory must fit the selected GPU")
    # Upstream uses 80% + 10% of the entire GPU. Preserve the stage ratio
    # inside our own reservation instead, leaving the remainder for overhead.
    return {"stage_0_gpu_memory_utilization": admitted_bytes * 0.8 / total_bytes,
            "stage_1_gpu_memory_utilization": admitted_bytes * 0.1 / total_bytes}


class SpeechWorkerResources:
    """Child-owned resident claims, with independent lease renewal."""

    def __init__(self, broker: GlobalResourceBroker, base: GlobalResourceLeaseReceipt):
        self.broker, self.base = broker, base
        self.worker_id = base.request.operation_id
        self.gpu = next(iter(base.request.requested.vram_bytes_by_device), None)
        # Worker-local cuda:N -> stable GPU identity; one entry unless split.
        self.gpus: tuple[str, ...] = (self.gpu,) if self.gpu else ()
        self._models: dict[str, GlobalResourceLeaseReceipt] = {}
        self._retired: dict[str, GlobalResourceLeaseReceipt] = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.failure: str | None = None
        self._parent_identity: tuple[int, str] | None = None
        self._worker_identity: tuple[int, str] | None = None

    @classmethod
    def from_environment(cls, model: str) -> SpeechWorkerResources | None:
        broker = configured_broker()
        if broker is None:
            return None
        text = os.environ.get(_ENV, "")
        if not text or len(text) > 16_384:
            raise RuntimeError("Managed Speech worker lacks its parent resource ticket")
        receipt = GlobalResourceLeaseReceipt.from_json(text)
        request = receipt.request
        if (request.workload_kind != "tts" or request.owner_instance_id != _OWNER + request.operation_id
                or not request.operation_id.startswith(model + "-")
                or not request.request_id.endswith("-base")):
            raise RuntimeError("Speech worker resource ticket does not match this worker")
        if os.name != "posix" or os.getpgid(0) != os.getpid() or os.getsid(0) != os.getpid():
            raise RuntimeError("Managed Speech worker must own its process session")
        parent_text = os.environ.get(_PARENT_ENV, "")
        if not parent_text or len(parent_text) > 1024:
            raise RuntimeError("Managed Speech worker lacks its gateway identity")
        try:
            parent = json.loads(parent_text)
            if (set(parent) != {"pid", "start_token"} or type(parent["pid"]) is not int
                    or parent["pid"] <= 0 or parent["pid"] == os.getpid()
                    or os.getppid() != parent["pid"]):
                raise ValueError("parent does not match")
            observed_parent = observe_process_identity(parent["pid"], observed_at_ns=max(time.time_ns(), 1), require_live=True)
            if observed_parent.exact_identity != (parent["pid"], parent["start_token"]):
                raise ValueError("parent incarnation is unavailable")
        except (ValueError, KeyError, TypeError) as error:
            raise RuntimeError("Speech gateway identity could not be confirmed") from error
        identity = observe_process_identity(os.getpid(), observed_at_ns=max(time.time_ns(), 1))
        if identity.exact_identity is None:
            raise RuntimeError("Speech worker cannot establish its exact identity")
        broker.bind_process(receipt, pid=os.getpid(), process_start_token=identity.process_start_token,
                            process_group_id=os.getpid(), now_ns=max(time.time_ns(), 1))
        owner = cls(broker, receipt)
        keys_text = os.environ.get(_GPU_KEYS_ENV, "")
        if keys_text:
            keys = json.loads(keys_text) if len(keys_text) <= 4096 else None
            if (not isinstance(keys, list) or len(keys) < 2 or len(set(keys)) != len(keys)
                    or set(keys) != set(request.requested.vram_bytes_by_device)):
                raise RuntimeError("Speech worker GPU identities do not match its resource ticket")
            owner.gpus, owner.gpu = tuple(keys), keys[0]
        owner._parent_identity = observed_parent.exact_identity
        owner._worker_identity = identity.exact_identity
        owner._thread = threading.Thread(target=owner._heartbeat, name="speech-resources", daemon=True)
        owner._thread.start()
        return owner

    def _check_parent(self) -> None:
        if self._parent_identity is None:
            return
        parent_pid, parent_token = self._parent_identity
        parent = observe_process_identity(parent_pid, observed_at_ns=max(time.time_ns(), 1), require_live=True)
        gone = (os.getppid() != parent_pid or parent.state == "absent"
                or parent.state == "running" and parent.process_start_token != parent_token)
        if gone:
            # This thread is part of the original session leader. Its own PID
            # cannot be recycled while this syscall is executing. Never target
            # a number supplied by the successor gateway or a listener lookup.
            own_pid = os.getpid()
            own = observe_process_identity(own_pid, observed_at_ns=max(time.time_ns(), 1))
            if (own.exact_identity == self._worker_identity
                    and os.getpgid(0) == own_pid and os.getsid(0) == own_pid):
                os.killpg(own_pid, signal.SIGKILL)
            raise RuntimeError("Speech gateway exited; owned session requires cleanup")
        if parent.state != "running":
            raise RuntimeError("Speech gateway ownership cannot be confirmed")

    def _heartbeat(self) -> None:
        while not self._stop.wait(10):
            try:
                self._check_parent()
                if self.failure is None:
                    self._renew_heartbeat()
            except Exception:
                if self.failure is None:
                    self.failure = "Speech resource ownership could not be renewed; stop this worker."
                    _log.exception(self.failure)
                # Keep watching the parent even after a broker fault. Otherwise
                # an orphan could remain loaded indefinitely after this fault.

    def _renew_heartbeat(self) -> None:
        # Brief SQLite writer contention is not lost ownership. Retry only the
        # next scheduled heartbeat, within the earliest existing lease. Every
        # effect still checks the current broker fence, status and expiry.
        try:
            self.renew()
        except sqlite3.OperationalError as error:
            code = getattr(error, "sqlite_errorcode", 0) & 0xff
            with self._lock:
                expiry = min(receipt.expires_at_ns for receipt in (
                    self.base, *self._models.values(), *self._retired.values()))
            # One busy timeout + the next ten-second tick + five seconds slack.
            margin_ns = self.broker.busy_timeout_ms * 1_000_000 + 15_000_000_000
            if (code not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}
                    or expiry - time.time_ns() <= margin_ns):
                raise
            _log.warning("Speech resource database is busy; renewal will retry on the next heartbeat.")

    def renew(self) -> None:
        with self._lock:
            def one(receipt):
                return self.broker.renew(
                    lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    now_ns=max(time.time_ns(), 1), lease_duration_ns=_LEASE_NS,
                )
            self.base = one(self.base)
            for key, receipt in self._models.items():
                self._models[key] = one(receipt)
            for key, receipt in self._retired.items():
                self._retired[key] = one(receipt)

    def _check_allocations(self) -> None:
        if self.failure:
            raise RuntimeError(self.failure)
        self._check_parent()
        for receipt in (self.base, *self._models.values(), *self._retired.values()):
            view = self.broker.lease_view(receipt.lease_id)
            if (view.status != "active" or view.receipt.request != receipt.request
                    or view.receipt.fencing_token != receipt.fencing_token
                    or view.receipt.expires_at_ns <= time.time_ns()):
                self.failure = "Speech resident memory ownership expired; stop this worker."
                raise GlobalResourceLeaseRejected(self.failure)

    def before_effect(self) -> None:
        with self._lock:
            try:
                self._check_allocations()
                reason = self.broker.effect_headroom(self.base)
                # The physical observer may take seconds. Recheck every exact
                # allocation afterwards without a second physical resource probe.
                self._check_allocations()
            except sqlite3.OperationalError as error:
                if getattr(error, "sqlite_errorcode", 0) & 0xff in {
                    sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED
                }:
                    raise SpeechEffectDeferred(self.worker_id, "broker_busy") from error
                raise
            if reason:
                if reason.startswith("host_pressure_"):
                    raise SpeechEffectDeferred(self.worker_id, reason)
                raise GlobalResourceLeaseRejected(f"Speech is waiting for resources: {reason}")

    def device_claims(self, vram_by_local_device: dict[str, int]) -> dict[str, int]:
        """Translate worker-local ``cuda:N`` VRAM amounts to stable GPU identities."""
        claims: dict[str, int] = {}
        for device, amount in vram_by_local_device.items():
            if not re.fullmatch(r"cuda:[0-9]+", device) or int(device[5:]) >= len(self.gpus):
                raise ValueError(f"Speech worker cannot claim memory on {device}")
            key = self.gpus[int(device[5:])]
            claims[key] = claims.get(key, 0) + amount
        return claims

    @contextlib.contextmanager
    def loading(self, key: str, *, ram: int, vram: int,
                vram_by_local_device: dict[str, int] | None = None) -> Iterator[None]:
        self.before_effect()
        with self._lock:
            if key in self._models:
                raise RuntimeError("Speech model allocation already owns resources")
            claims = None if vram_by_local_device is None else self.device_claims(vram_by_local_device)
            try:
                receipt = _admit(self.broker, _request(
                    self.worker_id, _vector(ram=ram, gpu=self.gpu, vram=vram, vram_by_device=claims),
                    base=False,
                ))
            except GlobalResourceLeaseRejected as error:
                # Admission refused before the loader ran. Preserve that proof
                # so ASR does not turn a safe capacity refusal into an unknown
                # inference outcome. Ownership is rechecked before reporting it.
                self._check_allocations()
                reason = str(error).removeprefix("Speech is waiting for resources: ")
                if self._retired or self._models:
                    reason += '. Stop this idle worker to release its loaded or retained cache memory.'
                raise SpeechEffectDeferred(self.worker_id, reason) from error
            activity = receipt.request.request_id
            bound = False
            try:
                self.broker.bind_activity(receipt, activity_kind="model_residency", activity_id=activity,
                                          local_owner=True, now_ns=max(time.time_ns(), 1))
                bound = True
                phase = self.broker.acquire_model_load(receipt, now_ns=max(time.time_ns(), 1))
            except BaseException as error:
                rollback_ok = True
                try:
                    if bound:
                        self._confirm_no_allocation(receipt)
                    _release(self.broker, receipt, "speech_allocation_not_started")
                except BaseException:
                    rollback_ok = False
                    self._retired[receipt.lease_id] = receipt
                    self.failure = "Speech allocation rollback is unconfirmed; exact worker cleanup is required."
                    _log.exception(self.failure)
                if rollback_ok and isinstance(error, GlobalResourceLeaseRejected):
                    self._check_allocations()
                    reason = str(error).removeprefix("Speech is waiting for resources: ")
                    if self._retired or self._models:
                        reason += '. Stop this idle worker to release its loaded or retained cache memory.'
                    raise SpeechEffectDeferred(self.worker_id, reason) from error
                raise
            self._models[key] = receipt
        try:
            yield
            with self._lock:
                self.broker.release_model_load(self._models[key], phase)
        except BaseException:
            # Python exceptions do not prove native allocations/threads ended.
            self.failure = "Speech model load or settlement failed; exact worker cleanup is required."
            raise

    def _confirm_no_allocation(self, receipt: GlobalResourceLeaseReceipt) -> None:
        self.broker.confirm_activity_stopped(
            lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            operation_id=receipt.request.operation_id, activity_kind="model_residency",
            activity_id=receipt.request.request_id, now_ns=max(time.time_ns(), 1),
            reason="speech_allocation_released",
        )

    def released(self, key: str) -> None:
        """Reference removed, but allocator memory is not assumed returned."""
        with self._lock:
            if self.failure:
                return  # Failed loads retain even if a best-effort unload looks clean.
            receipt = self._models.get(key)
            if receipt is None:
                return
            self._retired[receipt.lease_id] = receipt
            del self._models[key]

    def released_all(self) -> None:
        with self._lock:
            for key in tuple(self._models):
                self.released(key)
            if self._retired and self.failure is None:
                # Health retires this now-empty worker through verified cleanup.
                # It cannot reload into unknown allocator fragments in between.
                self.failure = "Speech models were unloaded; retire this worker to release retained memory."


    def stop_heartbeat(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            if self._thread.is_alive():
                raise RuntimeError("Speech resource monitor has not stopped")
