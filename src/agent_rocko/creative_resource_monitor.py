"""One bounded reconciler for durable creative activity leases.

The monitor observes public private-engine lifecycle contracts.  It never owns
engine processes, reaches into donor registries, or creates a second operation
authority.  Logical activity cleanup remains with CreativeResourceLeaseAuthority.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from .comfy_workflow_runtime import (
    ComfyWorkflowRuntime,
    ComfyWorkflowRuntimeError,
)
from .creative_resource_leases import (
    CreativeResourceLeaseAuthority,
    CreativeResourceLeaseError,
)
from .job_document_store import JobDocumentError
from .operation_debug_log import OperationDebugLog
from .tts_private_api import (
    TtsPrivateApiClient,
    TtsPrivateApiError,
    TtsRuntimeProtocol,
    tts_route_segment,
)


DEFAULT_CREATIVE_MONITOR_INTERVAL_SECONDS = 2.0
DEFAULT_CREATIVE_MONITOR_PAGE_SIZE = 16
MAX_TTS_RESOURCE_LIFECYCLE_BYTES = 1024 * 1024


class TtsResourceStatusClient(Protocol):
    def request_json(
        self,
        method: str,
        path: str,
        *,
        payload: Mapping[str, Any] | None = None,
        maximum: int,
    ) -> Mapping[str, Any]: ...


TtsStatusClientFactory = Callable[[TtsRuntimeProtocol], TtsResourceStatusClient]


class CreativeResourceMonitorError(RuntimeError):
    """The single creative lifecycle monitor could not stop cleanly."""


def _bounded_interval(value: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0.1 <= float(value) <= 60.0
    ):
        raise ValueError("monitor interval must be between 0.1 and 60 seconds")
    return float(value)


def _bounded_page_size(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100:
        raise ValueError("monitor page_size must be between 1 and 100")
    return value


class CreativeResourceLifecycleMonitor:
    """Poll one page per engine per cycle and reconcile exact terminal truth."""

    def __init__(
        self,
        authority: CreativeResourceLeaseAuthority,
        *,
        tts_runtime: TtsRuntimeProtocol | None = None,
        comfy_runtime: ComfyWorkflowRuntime | None = None,
        operation_log: OperationDebugLog | None = None,
        interval_seconds: float = DEFAULT_CREATIVE_MONITOR_INTERVAL_SECONDS,
        page_size: int = DEFAULT_CREATIVE_MONITOR_PAGE_SIZE,
        tts_client_factory: TtsStatusClientFactory | None = None,
    ) -> None:
        if not isinstance(authority, CreativeResourceLeaseAuthority):
            raise TypeError("authority must be CreativeResourceLeaseAuthority")
        if tts_runtime is not None and (
            not callable(getattr(tts_runtime, "status", None))
            or not callable(getattr(tts_runtime, "proxy_headers", None))
        ):
            raise TypeError("tts_runtime does not provide the private runtime contract")
        if comfy_runtime is not None and not isinstance(
            comfy_runtime, ComfyWorkflowRuntime
        ):
            raise TypeError("comfy_runtime must be ComfyWorkflowRuntime or null")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if tts_client_factory is not None and not callable(tts_client_factory):
            raise TypeError("tts_client_factory must be callable or null")
        self.authority = authority
        self.tts_runtime = tts_runtime
        self.comfy_runtime = comfy_runtime
        self.operation_log = operation_log
        self.interval_seconds = _bounded_interval(interval_seconds)
        self.page_size = _bounded_page_size(page_size)
        self.tts_client_factory = tts_client_factory
        self._stop_event = threading.Event()
        self._state_lock = threading.Lock()
        self._cycle_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._tts_cursor: int | None = None
        self._comfy_cursor: str | None = None

    def _log(
        self,
        event_type: str,
        outcome: str,
        details: Mapping[str, Any],
        *,
        operation_id: str | None = None,
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="creator.resource_monitor",
            message="Creative activity lifecycle reconciliation advanced.",
            correlation={"operation_id": operation_id},
            details=details,
            outcome=outcome,
            durable=level != "DEBUG",
        )

    def _tts_client(self) -> TtsResourceStatusClient:
        if self.tts_runtime is None:
            raise CreativeResourceMonitorError("TTS runtime is not configured")
        if self.tts_client_factory is None:
            client: TtsResourceStatusClient = TtsPrivateApiClient.from_runtime(
                self.tts_runtime,
                timeout_seconds=min(5.0, max(0.1, self.interval_seconds)),
                operation_log=self.operation_log,
            )
        else:
            client = self.tts_client_factory(self.tts_runtime)
        if not callable(getattr(client, "request_json", None)):
            raise TypeError("TTS status client does not provide request_json")
        return client

    def _reconcile_tts_page(self) -> Mapping[str, Any]:
        if self.tts_runtime is None:
            return {
                "enabled": False,
                "scanned": 0,
                "reconciled": 0,
                "released": 0,
                "retained": 0,
                "cycle_complete": True,
            }
        try:
            runtime_status = self.tts_runtime.status()
            if not bool(getattr(runtime_status, "ready", False)):
                return {
                    "enabled": True,
                    "runtime_ready": False,
                    "scanned": 0,
                    "reconciled": 0,
                    "released": 0,
                    "retained": 0,
                    "cycle_complete": False,
                }
            client = self._tts_client()
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._log(
                "creative.resource_monitor.tts_unavailable",
                "retained",
                {"error_type": type(exc).__name__},
                level="WARNING",
            )
            return {
                "enabled": True,
                "runtime_ready": False,
                "scanned": 0,
                "reconciled": 0,
                "released": 0,
                "retained": 0,
                "cycle_complete": False,
            }

        try:
            page = self.authority.active_record_page_checked(
                capability_id="tts.synthesize",
                after_rowid=self._tts_cursor,
                limit=self.page_size,
            )
        except (
            sqlite3.Error,
            CreativeResourceLeaseError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as exc:
            self._log(
                "creative.resource_monitor.tts_retained",
                "retained",
                {"error_type": type(exc).__name__},
                level="WARNING",
            )
            return {
                "enabled": True,
                "runtime_ready": True,
                "scanned": 0,
                "reconciled": 0,
                "released": 0,
                "retained": 1,
                "cycle_complete": False,
                "stop_requested": False,
            }
        reconciled = 0
        released = 0
        retained = 0
        scanned = 0
        last_rowid: int | None = None
        stop_requested = False
        for check in page:
            if self._stop_event.is_set():
                stop_requested = True
                break
            scanned += 1
            last_rowid = check.rowid
            record = check.record
            if record is None:
                retained += 1
                self._log(
                    "creative.resource_monitor.tts_retained",
                    "retained",
                    {"error_type": type(check.error).__name__},
                    operation_id=check.operation_id,
                    level="WARNING",
                )
                continue
            if record.status != "active" or record.external_job_id is None:
                retained += 1
                continue
            try:
                upstream = client.request_json(
                    "GET",
                    "/api/jobs/"
                    + tts_route_segment(record.external_job_id, "job_id")
                    + "/resource-lifecycle",
                    maximum=MAX_TTS_RESOURCE_LIFECYCLE_BYTES,
                )
                status = upstream.get("status")
                if not isinstance(status, str) or not status:
                    raise CreativeResourceLeaseError(
                        "private TTS resource status omitted its lifecycle state"
                    )
                bindings = upstream.get("resource_worker_bindings", ())
                if bindings is None:
                    bindings = ()
                if isinstance(bindings, (str, bytes)) or not isinstance(
                    bindings, (list, tuple)
                ):
                    raise CreativeResourceLeaseError(
                        "private TTS worker binding history is malformed"
                    )
                observed = self.authority.observe_external_status(
                    record.operation_id,
                    status,
                    now_ns=max(time.time_ns(), 1),
                    worker_bindings=bindings,
                )
                reconciled += 1
                if observed.status == "released":
                    released += 1
            except (
                CreativeResourceLeaseError,
                KeyError,
                OSError,
                RuntimeError,
                TtsPrivateApiError,
                TypeError,
                ValueError,
            ) as exc:
                retained += 1
                self._log(
                    "creative.resource_monitor.tts_retained",
                    "retained",
                    {
                        "error_type": type(exc).__name__,
                        "upstream_status": getattr(exc, "status", None),
                    },
                    operation_id=record.operation_id,
                    level="WARNING",
                )
        cycle_complete = not stop_requested and len(page) < self.page_size
        if cycle_complete:
            self._tts_cursor = None
        elif last_rowid is not None:
            self._tts_cursor = last_rowid
        return {
            "enabled": True,
            "runtime_ready": True,
            "scanned": scanned,
            "reconciled": reconciled,
            "released": released,
            "retained": retained,
            "cycle_complete": cycle_complete,
            "stop_requested": stop_requested,
        }

    def _reconcile_comfy_page(self) -> Mapping[str, Any]:
        if self.comfy_runtime is None:
            return {
                "enabled": False,
                "scanned": 0,
                "reconciled": 0,
                "retained_on_error": 0,
                "cycle_complete": True,
            }
        try:
            result = self.comfy_runtime.reconcile_active_resource_operations(
                after_document_id=self._comfy_cursor,
                limit=self.page_size,
                should_stop=self._stop_event.is_set,
            )
        except (
            ComfyWorkflowRuntimeError,
            CreativeResourceLeaseError,
            JobDocumentError,
            KeyError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as exc:
            self._log(
                "creative.resource_monitor.comfy_retained",
                "retained",
                {"error_type": type(exc).__name__},
                level="WARNING",
            )
            return {
                "enabled": True,
                "scanned": 0,
                "reconciled": 0,
                "retained_on_error": 1,
                "cycle_complete": False,
            }
        cursor = result.get("next_after_document_id")
        self._comfy_cursor = cursor if isinstance(cursor, str) else None
        return dict(result)

    def reconcile_once(self) -> Mapping[str, Any]:
        """Run one bounded page for each configured creative engine."""

        with self._cycle_lock:
            return {
                "tts": self._reconcile_tts_page(),
                "comfy": self._reconcile_comfy_page(),
            }

    def _run(self) -> None:
        self._log("creative.resource_monitor.started", "started", {})
        while not self._stop_event.is_set():
            try:
                self.reconcile_once()
            except Exception as exc:
                self._log(
                    "creative.resource_monitor.cycle_failed",
                    "retained",
                    {"error_type": type(exc).__name__},
                    level="ERROR",
                )
            if self._stop_event.wait(self.interval_seconds):
                break
        self._log("creative.resource_monitor.stopped", "stopped", {})

    def start(self) -> Mapping[str, Any]:
        with self._state_lock:
            if self._thread is not None and self._thread.is_alive():
                return {"started": False, "running": True, "thread_count": 1}
            self._stop_event.clear()
            thread = threading.Thread(
                target=self._run,
                name="agent-rocko-creative-resource-monitor",
                daemon=True,
            )
            self._thread = thread
            thread.start()
        return {"started": True, "running": True, "thread_count": 1}

    def stop(self) -> Mapping[str, Any]:
        with self._state_lock:
            thread = self._thread
            if thread is None:
                return {"stopped": True, "was_running": False, "survivors": []}
            if thread is threading.current_thread():
                raise CreativeResourceMonitorError(
                    "creative resource monitor cannot join itself"
                )
            self._stop_event.set()
        thread.join(timeout=max(2.0, min(10.0, self.interval_seconds + 6.0)))
        if thread.is_alive():
            raise CreativeResourceMonitorError(
                "creative resource monitor thread survived bounded shutdown"
            )
        with self._state_lock:
            if self._thread is thread:
                self._thread = None
        return {"stopped": True, "was_running": True, "survivors": []}


@dataclass
class CreativeResourceMonitorShutdownParticipant:
    monitor: CreativeResourceLifecycleMonitor
    participant_id: str = "activity-creative-resource-monitor"

    def __post_init__(self) -> None:
        if not isinstance(self.monitor, CreativeResourceLifecycleMonitor):
            raise TypeError("monitor must be CreativeResourceLifecycleMonitor")

    def stop(self) -> Mapping[str, Any]:
        return self.monitor.stop()


__all__ = [
    "DEFAULT_CREATIVE_MONITOR_INTERVAL_SECONDS",
    "DEFAULT_CREATIVE_MONITOR_PAGE_SIZE",
    "CreativeResourceLifecycleMonitor",
    "CreativeResourceMonitorError",
    "CreativeResourceMonitorShutdownParticipant",
    "TtsResourceStatusClient",
]
