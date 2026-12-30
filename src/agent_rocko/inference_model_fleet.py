"""Durable transactional ownership for local inference model routes."""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
import os
import re
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field as dataclass_field
from functools import wraps
from pathlib import Path
from typing import Any, Protocol

from .distro_containment import DistroProcessContainment
from .global_resource_broker import GlobalResourceBroker, GlobalResourceLeaseRejected
from .global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
from .resource_contracts import AdmissionClass
from .resource_concurrency_tuning import ResourceAdmissionRecovery
from .gpu_inventory import observe_nvidia_devices
from .route_call_line import RouteCallLine
from .inference_model_contracts import (
    RUNTIME_CONTEXT_READBACK_ENGINES,
    InferenceModelLaunchConfiguration,
    InferenceModelContractError,
    InferenceResolvedModel,
    InferenceResolvedRuntime,
    ProductArtifactBinding,
    VllmEngineOptions,
    SglangEngineOptions,
    VLLM_TURBOQUANT_KV_DTYPES,
    compile_inference_engine_launch,
)
from .inference_model_resolution import (
    InferenceModelResolutionError,
    InferenceModelResolver,
    InferenceRuntimeResolver,
    validate_inference_load_memory,
)
from .inference_model_worker import (
    DEFAULT_INFERENCE_RESOURCE_LEASE_NS,
    InferenceModelWorkerSupervisor,
    InferenceModelWorkerConflict,
)
from .operation_debug_log import OperationDebugLog
from .native_component_usage import (
    claim_native_runtime_use, new_native_runtime_use,
    release_native_runtime_use, validate_native_runtime_use,
    native_runtime_use_guard, release_native_runtime_use_locked,
)
from .model_provider import (
    CancellationSignal,
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelRequest,
    ModelRoute,
    ModelStreamEvent,
    OpenAICompatibleModelAdapter,
)
from .private_worker_lifecycle import PrivateWorkerConflict, PrivateWorkerLifecycleAuthority
from .process_identity import observe_process_identity, process_group_execution_absent
from .product_artifacts import ProductArtifactReference
from .log_failure_note import note_failure


def _accepts_cancel_check(fn: Any) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return "cancel_check" in params or any(
        param.kind is inspect.Parameter.VAR_KEYWORD for param in params.values()
    )


INFERENCE_MODEL_FLEET_SCHEMA_VERSION = 1
INFERENCE_MODEL_FLEET_STORE_SCHEMA_VERSION = 3
MAX_INFERENCE_MODEL_ROUTES = 64
MAX_INFERENCE_MODEL_COMMANDS = 25_000
MAX_INFERENCE_MODEL_FLEET_JSON_BYTES = 2 * 1024 * 1024
MAX_INFERENCE_MODEL_INVOCATIONS = 1_024
MAX_INFERENCE_MODEL_INVOCATION_JSON_BYTES = 16 * 1024 * 1024
MAX_INFERENCE_MODEL_INVOCATION_LEDGER_BYTES = 256 * 1024 * 1024
LOCAL_MODEL_INFERENCE_TIMEOUT_SECONDS = 15 * 60
LOCAL_MODEL_RESOURCE_WAIT_SECONDS = 30.0
LOCAL_MODEL_ADMISSION_DRAIN_SECONDS = 5.0

_IDENTITY = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_ROUTE_STATES = frozenset(
    {
        "starting",
        "ready",
        "start_failed",
        "cleanup_incomplete",
        "stopping",
        "stop_failed",
        "stopped",
    }
)
_ROUTE_RECORD_FIELDS = frozenset(
    {
        "schema_version",
        "instance_id",
        "route_ref",
        "state",
        "configuration",
        "configuration_sha256",
        "runtime_identity_sha256",
        "model_content_identity_sha256",
        "worker_generation",
        "principal_id",
        "load_operation_id",
        "release_operation_id",
        "failure_code",
        "created_at_ns",
        "updated_at_ns",
        "loaded_at_ns",
        "released_at_ns",
    }
)
_LEGACY_STABLE_GPU_ID = re.compile(r"\A(?:GPU|MIG)-[A-Za-z0-9._:-]{4,120}\Z")
_INVOCATION_STATES = frozenset({"started", "completed", "failed"})
_LOGGER = logging.getLogger(__name__)


class RuntimeResolver(Protocol):
    def resolve(
        self, configuration: InferenceModelLaunchConfiguration
    ) -> InferenceResolvedRuntime: ...


class ModelResolver(Protocol):
    def resolve(
        self, configuration: InferenceModelLaunchConfiguration
    ) -> InferenceResolvedModel: ...



def local_route_tools(configuration) -> dict[str, str]:
    """localtools1: what AR knows of this local model's tool calling, as route row fields: agent_tools "yes" or "no"
    with agent_tools_reason (a route_tools.TOOLS_REASONS code), or nothing when it is not known yet. AR's own start
    options give a firm "no" first; else the answer kept from the model's first-start tools check, keyed by its exact
    configuration. Never fails a route listing."""
    try:
        from .inference_model_worker import local_tool_gate
        reason = local_tool_gate(configuration)
        if reason is not None:
            return {"agent_tools": "no", "agent_tools_reason": reason}
        from .model_request_context import _limits_root
        from .route_tools import local_tools_key, tools_verdict
        kept = tools_verdict(_limits_root(), local_tools_key(configuration.semantic_sha256))
    except Exception as noted:
        note_failure("inference.fleet.route_tools_read_failed",
                     "What AR knows of a local route's tool calling could not be read; the route is listed with no tool-calling answer.",
                     component="inference_model_fleet",
                     error=noted, code="local_tools_unreadable",
                     correlation={"route_ref": getattr(configuration, "route_ref", None)})
        return {}
    return {} if kept is None else {"agent_tools": kept["agent_tools"], "agent_tools_reason": kept["reason"]}

class InferenceModelFleetError(RuntimeError):
    """A model-route transaction could not preserve exact ownership."""


class InferenceModelFleetConflict(InferenceModelFleetError):
    """Current durable route state conflicts with the requested action."""


class InferenceModelFleetBusy(InferenceModelFleetConflict):
    """A ready route has no immediately available execution slot."""


PROBE_LINE_WAIT_SECONDS = 600.0  # thinkfit1 (Codex 1): the longest a start check waits for its route and a slot.


class InferenceModelFleetSlotBusy(InferenceModelFleetBusy):
    """Every execution slot of this route is in use right now."""


class InferenceModelFleetPreflightDeferred(InferenceModelFleetBusy):
    """Pressure refused a new load before resolution or any load effect."""


class InferenceModelFleetGenerationChanged(InferenceModelFleetConflict):
    """A route no longer names the exact published worker generation."""


class InferenceModelFleetUnhealthy(InferenceModelFleetConflict):
    """A route's exact published worker is not actively healthy."""


class InferenceModelFleetRouteNotFound(InferenceModelFleetError, LookupError):
    """An exact configured route reference does not exist."""


@dataclass(frozen=True)
class InferenceModelFleetInvocation:
    result: ModelExecutionResult
    replayed: bool

    def __post_init__(self) -> None:
        if not isinstance(self.result, ModelExecutionResult):
            raise TypeError("result must be ModelExecutionResult")
        if not isinstance(self.replayed, bool):
            raise TypeError("replayed must be boolean")


@dataclass(frozen=True)
class InferenceModelFleetExecutionBinding:
    """Private generation-exact material for one in-process fleet dispatch."""

    route_ref: str
    instance_id: str
    worker_generation: int
    configuration_sha256: str
    route: ModelRoute = dataclass_field(repr=False)
    context_tokens: int = 32_768

    def __post_init__(self) -> None:
        _identity(self.route_ref, "route_ref")
        _identity(self.instance_id, "instance_id")
        if (
            isinstance(self.worker_generation, bool)
            or not isinstance(self.worker_generation, int)
            or self.worker_generation < 1
        ):
            raise InferenceModelFleetError("worker_generation is invalid")
        _sha256(self.configuration_sha256, "configuration_sha256")
        if not isinstance(self.route, ModelRoute):
            raise TypeError("route must be a ModelRoute")
        if (
            isinstance(self.context_tokens, bool)
            or not isinstance(self.context_tokens, int)
            or not 512 <= self.context_tokens <= 2_097_152
        ):
            raise InferenceModelFleetError("context_tokens is invalid")


def _identity(value: Any, field: str) -> str:
    if not isinstance(value, str) or _IDENTITY.fullmatch(value) is None:
        raise InferenceModelFleetError(f"{field} is invalid")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise InferenceModelFleetError(f"{field} must be lowercase SHA-256")
    return value


def _canonical_bytes(value: Any) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as error:
        raise InferenceModelFleetError("model fleet value must be JSON") from error
    if len(encoded) > MAX_INFERENCE_MODEL_FLEET_JSON_BYTES:
        raise InferenceModelFleetError("model fleet value exceeds its byte bound")
    return encoded


def _invocation_bytes(value: Any) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as error:
        raise InferenceModelFleetError("model invocation value must be JSON") from error
    if len(encoded) > MAX_INFERENCE_MODEL_INVOCATION_JSON_BYTES:
        raise InferenceModelFleetError("model invocation value exceeds its byte bound")
    return encoded


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _detached(value: Any) -> Any:
    return json.loads(_canonical_bytes(value))


def _route_record(value: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise InferenceModelFleetError("route record must be an object")
    record = _detached(dict(value))
    if (not _ROUTE_RECORD_FIELDS.issubset(record)
            or set(record) - _ROUTE_RECORD_FIELDS - {
                "draft_model_content_identity_sha256", "native_runtime_use", "launch_contract_sha256"}):
        raise InferenceModelFleetError("route record fields differ")
    if record["schema_version"] != INFERENCE_MODEL_FLEET_SCHEMA_VERSION:
        raise InferenceModelFleetError("route record schema is unsupported")
    configuration = InferenceModelLaunchConfiguration.from_dict(record["configuration"])
    if (
        record["instance_id"] != configuration.instance_id
        or record["route_ref"] != configuration.route_ref
        or record["configuration_sha256"] != configuration.semantic_sha256
    ):
        raise InferenceModelFleetError("route record configuration identity differs")
    if record["state"] not in _ROUTE_STATES:
        raise InferenceModelFleetError("route record state is unsupported")
    for field in ("principal_id", "load_operation_id"):
        _identity(record[field], f"route {field}")
    if record["release_operation_id"] is not None:
        _identity(record["release_operation_id"], "route release_operation_id")
    for field in ("runtime_identity_sha256", "model_content_identity_sha256"):
        if record[field] is not None:
            _sha256(record[field], f"route {field}")
    if "launch_contract_sha256" in record:
        _sha256(record["launch_contract_sha256"], "route launch_contract_sha256")
    use = record.get("native_runtime_use")
    if "native_runtime_use" in record:
        use = validate_native_runtime_use(use)
        if (use["configuration_sha256"] != configuration.semantic_sha256
                or use["runtime_identity_sha256"] != record["runtime_identity_sha256"]):
            raise InferenceModelFleetError("native runtime use differs from its saved route")
    draft_proof = record.get("draft_model_content_identity_sha256")
    if draft_proof is not None:
        _sha256(draft_proof, "route draft_model_content_identity_sha256")
        if configuration.draft_model_binding is None:
            raise InferenceModelFleetError("route draft proof has no draft binding")
    if record["worker_generation"] is not None and (
        isinstance(record["worker_generation"], bool)
        or not isinstance(record["worker_generation"], int)
        or record["worker_generation"] < 1
    ):
        raise InferenceModelFleetError("route worker_generation is invalid")
    if record["failure_code"] is not None:
        _identity(record["failure_code"], "route failure_code")
    for field in ("created_at_ns", "updated_at_ns"):
        if (
            isinstance(record[field], bool)
            or not isinstance(record[field], int)
            or record[field] < 1
        ):
            raise InferenceModelFleetError(f"route {field} is invalid")
    for field in ("loaded_at_ns", "released_at_ns"):
        if record[field] is not None and (
            isinstance(record[field], bool)
            or not isinstance(record[field], int)
            or record[field] < 1
        ):
            raise InferenceModelFleetError(f"route {field} is invalid")
    return record


def _migrate_released_stock_cpu_route(
    value: Any,
) -> tuple[dict[str, Any], str] | None:
    """Remove former false GPU placement only from an exact released route.

    Store version 2 allowed the qualified CPU-only stock archive to retain a
    GPU reservation.  Migration is deliberately narrower than normal parsing:
    the record must be a hash-consistent, released stock route with the exact
    old GPU shape.  Unknown, active, or malformed records remain untouched and
    continue to fail closed through the ordinary route validator.
    """

    if not isinstance(value, Mapping) or set(value) != _ROUTE_RECORD_FIELDS:
        return None
    if (
        value.get("schema_version") != INFERENCE_MODEL_FLEET_SCHEMA_VERSION
        or value.get("state") != "stopped"
        or not isinstance(value.get("release_operation_id"), str)
        or isinstance(value.get("released_at_ns"), bool)
        or not isinstance(value.get("released_at_ns"), int)
        or value["released_at_ns"] < 1
        or isinstance(value.get("worker_generation"), bool)
        or not isinstance(value.get("worker_generation"), int)
        or value["worker_generation"] < 1
    ):
        return None
    configuration = value.get("configuration")
    if not isinstance(configuration, Mapping):
        return None
    previous_sha256 = value.get("configuration_sha256")
    if (
        not isinstance(previous_sha256, str)
        or _SHA256.fullmatch(previous_sha256) is None
        or _digest(configuration) != previous_sha256
        or configuration.get("preset_ref") != "local.llama-cpp-stock"
        or configuration.get("engine") != "llama_cpp"
        or configuration.get("runtime_build") != "stock"
    ):
        return None
    gpu_uuids = configuration.get("gpu_uuids")
    resources = configuration.get("resource_request")
    options = configuration.get("engine_options")
    if (
        not isinstance(gpu_uuids, list)
        or not gpu_uuids
        or len(gpu_uuids) > 32
        or len(set(gpu_uuids)) != len(gpu_uuids)
        or any(
            not isinstance(gpu_uuid, str)
            or _LEGACY_STABLE_GPU_ID.fullmatch(gpu_uuid) is None
            for gpu_uuid in gpu_uuids
        )
        or not isinstance(resources, Mapping)
        or not isinstance(options, Mapping)
    ):
        return None
    vram = resources.get("vram_bytes_by_device")
    gpu_layers = options.get("gpu_layers")
    tensor_split = options.get("tensor_split")
    if (
        not isinstance(vram, Mapping)
        or set(vram) != set(gpu_uuids)
        or any(
            isinstance(amount, bool) or not isinstance(amount, int) or amount < 1
            for amount in vram.values()
        )
        or not (
            gpu_layers == "all"
            or (
                not isinstance(gpu_layers, bool)
                and isinstance(gpu_layers, int)
                and 0 <= gpu_layers <= 1_000_000
            )
        )
        or not isinstance(tensor_split, list)
        or any(
            isinstance(amount, bool) or not isinstance(amount, int) or amount < 1
            for amount in tensor_split
        )
        or (len(gpu_uuids) > 1 and len(tensor_split) != len(gpu_uuids))
        or (len(gpu_uuids) <= 1 and bool(tensor_split))
    ):
        return None

    migrated_configuration = _detached(configuration)
    migrated_configuration["gpu_uuids"] = []
    migrated_configuration["resource_request"]["vram_bytes_by_device"] = {}
    migrated_configuration["engine_options"]["gpu_layers"] = 0
    migrated_configuration["engine_options"]["tensor_split"] = []
    normalized_configuration = InferenceModelLaunchConfiguration.from_dict(
        migrated_configuration
    )
    migrated = _detached(value)
    migrated["configuration"] = normalized_configuration.as_dict()
    migrated["configuration_sha256"] = normalized_configuration.semantic_sha256
    migrated["updated_at_ns"] = max(
        time.time_ns(), int(migrated["updated_at_ns"]) + 1, 1
    )
    return _route_record(migrated), previous_sha256


INVOKE_FAILED_ROW = "inference.fleet.invoke.failed"


def _invoke_failed_details(error) -> dict[str, Any]:
    """sv1 (K1): a failed local call's row: the error's class and code, and of its text only a sha256 and the byte
    length (the house form, cli.py product_state.provider.failed); never the text. The HTTP call inside it writes
    model_call.watched first when the call was watched; that row counted and marked the error, so this one passes it
    on (failure_mark); a failure before the call (no watched row) counts here. Never raises."""
    details: dict[str, Any] = {"error_type": type(error).__name__, "error_code": getattr(error, "code", None)}
    try:
        encoded = str(error).encode("utf-8", errors="replace")
        details["exception_message_sha256"] = hashlib.sha256(encoded).hexdigest()
        details["exception_message_bytes"] = len(encoded)
    except Exception:
        pass
    try:
        from .failure_mark import passing_on
        details = dict(passing_on(error, event_type=INVOKE_FAILED_ROW, outcome="failed", details=details))
    except Exception:
        pass
    return details


def _mark_invoke_failed(error, details) -> None:
    """sv1 (K1): after the row's write returned, the error carries its counted failure (failure_mark), so the rows
    above pass it on. Nothing for a row that passed one on. Never raises."""
    try:
        from .failure_mark import written
        written(error, event_type=INVOKE_FAILED_ROW, outcome="failed", details=details)
    except Exception:
        pass


def _track_loading(method):
    """Expose loads during resolution, before the durable starting record exists."""
    @wraps(method)
    def tracked(self, configuration, *args, **kwargs):
        ticket = object()
        with self._lock:
            self._loading_models[ticket] = configuration
        try:
            return method(self, configuration, *args, **kwargs)
        finally:
            with self._lock:
                self._loading_models.pop(ticket)
    return tracked


class InferenceModelFleetManager:
    """Apply, recover, publish, and release exact local model routes."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        runtime_resolver: InferenceRuntimeResolver | RuntimeResolver,
        model_resolver: InferenceModelResolver | ModelResolver,
        cache_root: str | Path,
        run_root: str | Path,
        log_root: str | Path,
        containment: DistroProcessContainment,
        worker_lifecycle: PrivateWorkerLifecycleAuthority,
        resource_broker: GlobalResourceBroker,
        resource_owner_instance_id: str,
        operation_log: OperationDebugLog | None = None,
        require_linux: bool = True,
        gpu_inventory_provider: Callable[[], list[dict[str, Any]]] = observe_nvidia_devices,
    ) -> None:
        if not callable(getattr(runtime_resolver, "resolve", None)):
            raise TypeError("runtime_resolver must expose resolve")
        if not callable(getattr(model_resolver, "resolve", None)):
            raise TypeError("model_resolver must expose resolve")
        if not isinstance(containment, DistroProcessContainment):
            raise TypeError("containment must be DistroProcessContainment")
        if not isinstance(worker_lifecycle, PrivateWorkerLifecycleAuthority):
            raise TypeError("worker_lifecycle must be PrivateWorkerLifecycleAuthority")
        if worker_lifecycle.containment is not containment:
            raise ValueError("fleet manager owners must share containment")
        if not isinstance(resource_broker, GlobalResourceBroker):
            raise TypeError("resource_broker must be GlobalResourceBroker")
        if (
            not isinstance(resource_owner_instance_id, str)
            or not resource_owner_instance_id
        ):
            raise ValueError("resource_owner_instance_id is invalid")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if not isinstance(require_linux, bool):
            raise TypeError("require_linux must be boolean")
        self.root = Path(state_root).resolve(strict=False) / "inference-fleet"
        self.database_path = self.root / "model-routes.sqlite3"
        self.lock_path = self.root / "model-routes.lock"
        self.runtime_resolver = runtime_resolver
        self.model_resolver = model_resolver
        self.cache_root = Path(cache_root).resolve(strict=False)
        self.run_root = Path(run_root).resolve(strict=False)
        self.log_root = Path(log_root).resolve(strict=False)
        self.containment = containment
        self.worker_lifecycle = worker_lifecycle
        self.resource_broker = resource_broker
        self.resource_owner_instance_id = resource_owner_instance_id
        self.operation_log = operation_log
        self.require_linux = require_linux
        if not callable(gpu_inventory_provider):
            raise TypeError("GPU inventory provider must be callable")
        self._gpu_inventory_provider = gpu_inventory_provider
        self._lock = threading.RLock()
        # Bumped under the lock by every record save and supervisor publication,
        # so a route read taken without the lock can prove it is still current.
        self._route_revision = 0
        self._route_revisions: dict[str, int] = {}
        self._loading_models = {}
        self._supervisors: dict[str, InferenceModelWorkerSupervisor] = {}
        # S2-P2-02: ready routes whose supervisor a load is starting outside the fleet locks.
        self._ready_starts: set[str] = set()
        self._route_slots: dict[str, threading.BoundedSemaphore] = {}
        self.route_line = RouteCallLine()
        # Semaphores enforce capacity, but they do not expose a supported
        # occupancy read plane.  Keep the exact number of manager-owned active
        # invocations beside them so fleet status never guesses from private
        # implementation attributes or queues requests behind a saturated
        # route.
        self._active_invocations_by_instance: dict[str, int] = {}
        self._last_inference_activity: dict[str, float] = {}
        # Generation-bound dispatch permits exclude pressure waiters/replays.
        self._admission_recovery: dict[str, tuple[int, str, ResourceAdmissionRecovery]] = {}
        # Both inventories are bounded by route capacity and hold no durable
        # permission. A release signals only pre-dispatch work in its generation.
        self._pending_inference_admissions: dict[tuple[str, int], set[threading.Event]] = {}
        self._pending_prompt_counts: dict[tuple[str, int], set[threading.Event]] = {}
        self._disabled_prompt_counters: dict[str, int] = {}
        self._prompt_counter_bindings: dict[str, tuple] = {}
        self._releasing_admissions: dict[str, tuple[int, threading.Event]] = {}
        self._operation_log_failure_count = 0
        self._last_operation_log_failure_type: str | None = None
        self._recent_cache_release: tuple[float, int] | None = None
        self._prepare_root()
        self._initialize()

    def _prepare_root(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.root.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise InferenceModelFleetError("model fleet root must be a real directory")
        for path in (self.database_path, self.lock_path):
            if path.exists() or path.is_symlink():
                mode = path.lstat().st_mode
                if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                    raise InferenceModelFleetError(
                        "model fleet state files must be regular"
                    )

    @contextmanager
    def _process_lock(self) -> Iterator[None]:
        self._prepare_root()
        descriptor = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(descriptor).st_size == 0:
                    os.write(descriptor, b"\0")
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        try:
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        migrations: list[tuple[str, str, str]] = []
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version not in {0, 1, 2, INFERENCE_MODEL_FLEET_STORE_SCHEMA_VERSION}:
                raise InferenceModelFleetError(
                    "model fleet store schema is unsupported"
                )
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS inference_load_presets(
                    principal_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    configuration_json BLOB NOT NULL,
                    configuration_sha256 TEXT NOT NULL,
                    updated_at_ns INTEGER NOT NULL,
                    PRIMARY KEY(principal_id,name)
                );
                CREATE TABLE IF NOT EXISTS inference_model_routes(
                    instance_id TEXT PRIMARY KEY,
                    record_json BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS inference_model_commands(
                    idempotency_key TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    request_sha256 TEXT NOT NULL,
                    response_json BLOB NOT NULL,
                    completed_at_ns INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS inference_model_invocations(
                    idempotency_scope TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    route_ref TEXT NOT NULL,
                    request_sha256 TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('started','completed','failed')),
                    result_json BLOB,
                    created_at_ns INTEGER NOT NULL,
                    updated_at_ns INTEGER NOT NULL,
                    PRIMARY KEY(idempotency_scope,request_id)
                );
                CREATE INDEX IF NOT EXISTS inference_model_invocations_terminal
                    ON inference_model_invocations(state,updated_at_ns,idempotency_scope,request_id);
                """
            )
            connection.execute("BEGIN IMMEDIATE")
            try:
                if version < 3:
                    for row in connection.execute(
                        "SELECT instance_id,record_json FROM inference_model_routes "
                        "ORDER BY instance_id"
                    ).fetchall():
                        try:
                            raw = json.loads(bytes(row["record_json"]))
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            continue
                        migrated = _migrate_released_stock_cpu_route(raw)
                        if migrated is None:
                            continue
                        record, previous_sha256 = migrated
                        if record["instance_id"] != row["instance_id"]:
                            raise InferenceModelFleetError(
                                "legacy route migration crossed its stored identity"
                            )
                        connection.execute(
                            "UPDATE inference_model_routes SET record_json=? "
                            "WHERE instance_id=?",
                            (_canonical_bytes(record), record["instance_id"]),
                        )
                        migrations.append(
                            (
                                record["instance_id"],
                                previous_sha256,
                                record["configuration_sha256"],
                            )
                        )
                connection.execute(
                    f"PRAGMA user_version={INFERENCE_MODEL_FLEET_STORE_SCHEMA_VERSION}"
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        for instance_id, previous_sha256, configuration_sha256 in migrations:
            self._emit(
                level="WARNING",
                event_type="inference.fleet.state.migrated",
                message="Removed false GPU placement from a released stock CPU route.",
                correlation={"instance_id": instance_id},
                details={
                    "migration": "store-v2-released-stock-cpu-placement",
                    "previous_configuration_sha256": previous_sha256,
                    "configuration_sha256": configuration_sha256,
                    "gpu_reservations_removed": True,
                    "gpu_layers": 0,
                    "tensor_split": [],
                    "route_state": "stopped",
                },
                outcome="migrated",
                durable=True,
            )

    def _emit(
        self,
        *,
        level: str,
        event_type: str,
        message: str,
        correlation: Mapping[str, Any],
        details: Mapping[str, Any] | None = None,
        outcome: str | None = None,
        durable: bool = False,
    ) -> bool:
        """sv1 (K1): True only when the log's write returned (a failed call's error is then marked)."""
        if self.operation_log is None:
            return False
        try:
            self.operation_log.emit(
                level=level,
                event_type=event_type,
                component="inference.model_fleet",
                message=message,
                correlation=correlation,
                details=details,
                outcome=outcome,
                durable=durable,
            )
            return True
        except Exception as error:
            with self._lock:
                self._operation_log_failure_count += 1
                self._last_operation_log_failure_type = type(error).__name__
            _LOGGER.error(
                "Inference fleet operation-log emission failed for %s",
                event_type,
                exc_info=True,
            )

    @staticmethod
    def _row_record(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        try:
            value = json.loads(bytes(row["record_json"]))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise InferenceModelFleetError(
                "stored route record is invalid JSON"
            ) from error
        return _route_record(value)

    def _get_record(self, instance_id: str) -> dict[str, Any] | None:
        instance_id = _identity(instance_id, "instance_id")
        with self._connection() as connection:
            return self._row_record(
                connection.execute(
                    "SELECT record_json FROM inference_model_routes WHERE instance_id=?",
                    (instance_id,),
                ).fetchone()
            )

    def _save_record(self, record: Mapping[str, Any]) -> dict[str, Any]:
        normalized = _route_record(record)
        # Any durable lifecycle transition invalidates optional cached proof
        # before waiting on SQLite. A fresh execution binding must requalify it.
        with self._lock:
            self._prompt_counter_bindings.pop(normalized['instance_id'], None)
            self._route_revision += 1
            self.__dict__.setdefault("_route_revisions", {})[normalized['instance_id']] = self._route_revision
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM inference_model_routes"
                    ).fetchone()[0]
                )
                existing = connection.execute(
                    "SELECT 1 FROM inference_model_routes WHERE instance_id=?",
                    (normalized["instance_id"],),
                ).fetchone()
                if existing is None and count >= MAX_INFERENCE_MODEL_ROUTES:
                    raise InferenceModelFleetError("model route limit is reached")
                connection.execute(
                    "INSERT INTO inference_model_routes(instance_id,record_json) "
                    "VALUES(?,?) ON CONFLICT(instance_id) DO UPDATE SET "
                    "record_json=excluded.record_json",
                    (normalized["instance_id"], _canonical_bytes(normalized)),
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        return normalized

    def _command_replay(
        self, idempotency_key: str, action: str, request_sha256: str
    ) -> Mapping[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM inference_model_commands WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
        if row is None:
            return None
        if row["action"] != action or row["request_sha256"] != request_sha256:
            raise InferenceModelFleetConflict(
                "idempotency key was already used with different input"
            )
        try:
            value = json.loads(bytes(row["response_json"]))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise InferenceModelFleetError(
                "stored command response is invalid"
            ) from error
        if not isinstance(value, Mapping):
            raise InferenceModelFleetError("stored command response is not an object")
        return _detached(value)

    def _record_command(
        self,
        idempotency_key: str,
        action: str,
        request_sha256: str,
        response: Mapping[str, Any],
    ) -> None:
        now = max(time.time_ns(), 1)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT action,request_sha256 FROM inference_model_commands "
                    "WHERE idempotency_key=?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None and (
                    existing["action"] != action
                    or existing["request_sha256"] != request_sha256
                ):
                    raise InferenceModelFleetConflict(
                        "idempotency key was already used with different input"
                    )
                connection.execute(
                    "INSERT OR IGNORE INTO inference_model_commands "
                    "(idempotency_key,action,request_sha256,response_json,completed_at_ns) "
                    "VALUES(?,?,?,?,?)",
                    (
                        idempotency_key,
                        action,
                        request_sha256,
                        _canonical_bytes(response),
                        now,
                    ),
                )
                connection.execute(
                    "DELETE FROM inference_model_commands WHERE idempotency_key IN ("
                    "SELECT idempotency_key FROM inference_model_commands "
                    "ORDER BY completed_at_ns DESC,idempotency_key DESC LIMIT -1 OFFSET ?)",
                    (MAX_INFERENCE_MODEL_COMMANDS,),
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    @staticmethod
    def _prune_invocations_locked(
        connection: sqlite3.Connection, *, reserve: int = 0
    ) -> None:
        count = int(
            connection.execute(
                "SELECT COUNT(*) FROM inference_model_invocations"
            ).fetchone()[0]
        )
        while count + reserve > MAX_INFERENCE_MODEL_INVOCATIONS:
            removed = connection.execute(
                "DELETE FROM inference_model_invocations WHERE rowid=("
                "SELECT rowid FROM inference_model_invocations "
                "WHERE state IN ('completed','failed') "
                "ORDER BY updated_at_ns,idempotency_scope,request_id LIMIT 1)"
            ).rowcount
            if removed != 1:
                raise InferenceModelFleetBusy(
                    "model invocation ledger is full of indeterminate work"
                )
            count -= 1
        total_bytes = int(
            connection.execute(
                "SELECT COALESCE(SUM(LENGTH(result_json)),0) "
                "FROM inference_model_invocations"
            ).fetchone()[0]
        )
        while total_bytes > MAX_INFERENCE_MODEL_INVOCATION_LEDGER_BYTES:
            row = connection.execute(
                "SELECT rowid,COALESCE(LENGTH(result_json),0) AS result_bytes "
                "FROM inference_model_invocations "
                "WHERE state IN ('completed','failed') "
                "ORDER BY updated_at_ns,idempotency_scope,request_id LIMIT 1"
            ).fetchone()
            if row is None:
                raise InferenceModelFleetBusy(
                    "model invocation ledger cannot be pruned safely"
                )
            connection.execute(
                "DELETE FROM inference_model_invocations WHERE rowid=?",
                (row["rowid"],),
            )
            total_bytes -= int(row["result_bytes"])

    def _begin_invocation(
        self,
        *,
        idempotency_scope: str,
        request_id: str,
        route_ref: str,
        request_sha256: str,
        read_only: bool = False,
    ) -> ModelExecutionResult | None:
        now = max(time.time_ns(), 1)
        with self._connection() as connection:
            if not read_only:
                connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM inference_model_invocations "
                    "WHERE idempotency_scope=? AND request_id=?",
                    (idempotency_scope, request_id),
                ).fetchone()
                if row is not None:
                    if (
                        row["route_ref"] != route_ref
                        or row["request_sha256"] != request_sha256
                    ):
                        raise InferenceModelFleetConflict(
                            "model request identity conflicts with durable input"
                        )
                    state = str(row["state"])
                    if state not in _INVOCATION_STATES:
                        raise InferenceModelFleetError(
                            "stored model invocation state is invalid"
                        )
                    if state == "started":
                        raise InferenceModelFleetConflict(
                            "prior model invocation has no terminal receipt; automatic replay is refused"
                        )
                    if state == "failed":
                        raise InferenceModelFleetConflict(
                            "model request already reached a terminal failure"
                        )
                    if row["result_json"] is None:
                        raise InferenceModelFleetError(
                            "completed model invocation has no result"
                        )
                    try:
                        result_value = json.loads(bytes(row["result_json"]))
                    except (UnicodeDecodeError, json.JSONDecodeError) as error:
                        raise InferenceModelFleetError(
                            "stored model invocation result is invalid"
                        ) from error
                    result = ModelExecutionResult.from_dict(result_value)
                    if not read_only:
                        connection.execute("COMMIT")
                    return result
                if read_only:
                    return None
                self._prune_invocations_locked(connection, reserve=1)
                connection.execute(
                    "INSERT INTO inference_model_invocations("
                    "idempotency_scope,request_id,route_ref,request_sha256,state,"
                    "result_json,created_at_ns,updated_at_ns) VALUES(?,?,?,?,?,?,?,?)",
                    (
                        idempotency_scope,
                        request_id,
                        route_ref,
                        request_sha256,
                        "started",
                        None,
                        now,
                        now,
                    ),
                )
                connection.execute("COMMIT")
                return None
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def _complete_invocation(
        self,
        *,
        idempotency_scope: str,
        request_id: str,
        request_sha256: str,
        result: ModelExecutionResult,
    ) -> None:
        result_json = _invocation_bytes(result.as_dict())
        now = max(time.time_ns(), 1)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT request_sha256,state FROM inference_model_invocations "
                    "WHERE idempotency_scope=? AND request_id=?",
                    (idempotency_scope, request_id),
                ).fetchone()
                if (
                    row is None
                    or row["request_sha256"] != request_sha256
                    or row["state"] != "started"
                ):
                    raise InferenceModelFleetConflict(
                        "model invocation receipt changed before completion"
                    )
                connection.execute(
                    "UPDATE inference_model_invocations SET state='completed',"
                    "result_json=?,updated_at_ns=? "
                    "WHERE idempotency_scope=? AND request_id=?",
                    (result_json, now, idempotency_scope, request_id),
                )
                self._prune_invocations_locked(connection)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def _fail_invocation(
        self,
        *,
        idempotency_scope: str,
        request_id: str,
        request_sha256: str,
    ) -> None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT request_sha256,state FROM inference_model_invocations "
                    "WHERE idempotency_scope=? AND request_id=?",
                    (idempotency_scope, request_id),
                ).fetchone()
                if row is None or row["request_sha256"] != request_sha256:
                    raise InferenceModelFleetConflict(
                        "model invocation receipt changed before failure"
                    )
                if row["state"] == "started":
                    connection.execute(
                        "UPDATE inference_model_invocations SET state='failed',"
                        "updated_at_ns=? WHERE idempotency_scope=? AND request_id=?",
                        (max(time.time_ns(), 1), idempotency_scope, request_id),
                    )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def _preflight_load_pressure(self, configuration: InferenceModelLaunchConfiguration) -> None:
        """Avoid expensive file checks for an allocation that cannot fit now.

        This creates no lease, worker, command receipt or reusable approval.
        Final transactional admission and pre-spawn checks remain authoritative.
        """
        # Use the same pure admission calculation as the real broker. Reject
        # requests that can never fit its batch policy before hashing weights.
        # Current contention and final admission remain transactional below.
        from .resource_authority import ResourceAuthorityState, reserve
        decision, _ = reserve(ResourceAuthorityState(budget=self.resource_broker.budget), {
            "request_id": "model-load-budget-preview",
            "admission_class": {"name": "batch"},
            "requested": configuration.resource_request.as_dict(),
        })
        if not decision.admitted:
            raise InferenceModelContractError(
                "Load request exceeds the configured batch resource budget before model verification: "
                + str(decision.reason)[:768])
        guard = self.resource_broker.pressure_guard
        if guard is None:
            return
        existing = self._get_record(configuration.instance_id)
        if (existing is not None and existing["state"] == "ready"
                and existing["configuration_sha256"] == configuration.semantic_sha256):
            # Adoption/replay must not reserve resident weights twice. A stale
            # intent only skips this optimization; it grants no launch/adoption.
            return
        request = GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=f"model-preflight-{configuration.semantic_sha256[:24]}",
            operation_id=configuration.operation_id,
            workload_id=f"model-preflight-{configuration.semantic_sha256[:24]}",
            workload_kind="model",
            owner_instance_id=self.resource_owner_instance_id,
            admission_class=AdmissionClass("batch"),
            requested=configuration.resource_request,
            submitted_at_ns=max(time.time_ns(), 1),
            lease_duration_ns=DEFAULT_INFERENCE_RESOURCE_LEASE_NS,
            priority=200,
            preemptible=False,
        )
        try:
            reason = guard(request)
            if reason is not None and (not isinstance(reason, str) or not 1 <= len(reason) <= 1024):
                raise ValueError("invalid pressure response")
            released = self._recent_cache_release
            recovering = (isinstance(reason, str) and reason.startswith("host_pressure_ram:")
                          and "domain=windows" in reason and released is not None
                          and 0 <= time.monotonic() - released[0] < 60)
            if recovering:
                for delay in (2, 4, 8, 16):
                    remaining = 60 - (time.monotonic() - released[0])
                    if remaining <= 0 or reason is None or not reason.startswith(("host_pressure_ram:", "host_pressure_sampling:")):
                        break
                    time.sleep(min(delay, remaining))
                    reason = guard(request)
                    if reason is not None and (not isinstance(reason, str) or not 1 <= len(reason) <= 1024):
                        raise ValueError("invalid pressure response")
        except Exception as error:
            raise InferenceModelFleetPreflightDeferred(
                "Resource headroom unavailable before model verification; retry after checking system resources"
            ) from error
        # This optional optimization has no authority to admit a load. A busy
        # sampler means "not checked", not measured allocation pressure. The
        # independent final admission still needs its own successful observation.
        if recovering and isinstance(reason, str) and reason.startswith(("host_pressure_ram:", "host_pressure_sampling:")):
            raise InferenceModelFleetPreflightDeferred(
                "Memory from a recently released model is still returning to Windows; "
                f"load deferred before model verification: {reason}")
        if isinstance(reason, str) and reason.startswith("host_pressure_sampling:"):
            return
        if reason is not None:
            raise InferenceModelFleetPreflightDeferred(
                f"Load deferred before model verification: {reason}"
            )

    def _launch_contract_sha256(self, configuration, runtime, model):
        launch = compile_inference_engine_launch(
            configuration, runtime, model, cache_root=self.cache_root, require_provisioned_cache=False)
        return launch.contract_sha256

    def _resolved_plan(
        self,
        configuration: InferenceModelLaunchConfiguration,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[dict[str, Any], InferenceResolvedRuntime, InferenceResolvedModel]:
        from .verification_read_cache import verification_cache_scope, verification_cache_observation
        refresher = getattr(self.resource_broker.pressure_guard, "verification_cache_headroom", None)
        with verification_cache_scope(configuration.resource_request.ram_bytes,
                                      refresh_headroom=refresher if callable(refresher) else None):
            try:
                return self._resolved_plan_in_cache_scope(configuration, cancel_check=cancel_check)
            finally:
                observation = verification_cache_observation()
                if observation.get("retained_bytes") or observation.get("retired_bytes"):
                    self._emit(level="INFO", event_type="inference.verification.cache_policy",
                        message="Applied a bounded integrity-read cache policy; load admission is unchanged.",
                        correlation={"instance_id": configuration.instance_id}, details=observation)

    def _resolved_plan_in_cache_scope(
        self,
        configuration: InferenceModelLaunchConfiguration,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[dict[str, Any], InferenceResolvedRuntime, InferenceResolvedModel]:
        if cancel_check is not None and cancel_check():
            raise InferenceModelResolutionError("model verification was cancelled")
        self._preflight_load_pressure(configuration)
        options = configuration.engine_options
        if isinstance(options, (VllmEngineOptions, SglangEngineOptions)):
            engine_label = "vLLM" if isinstance(options, VllmEngineOptions) else "SGLang"
            try:
                devices = self._gpu_inventory_provider()
                if not isinstance(devices, list) or not 1 <= len(devices) <= 64:
                    raise ValueError("invalid GPU inventory")
                totals = {}
                for row in devices:
                    device, mib = row["uuid"], row["vram_total_mb"]
                    if not isinstance(device, str) or device in totals or type(mib) is not int or mib <= 0:
                        raise ValueError("invalid GPU total")
                    # nvidia-smi reports whole MiB. Round upward, not below the
                    # physical size. A smaller broker policy cap is not GPU size.
                    totals[device] = (mib + 1) * 1024**2
            except Exception as error:
                raise InferenceModelContractError(f"{engine_label} requires a current physical GPU VRAM inventory") from error
            for device in configuration.gpu_uuids:
                physical = totals.get(device)
                budget = self.resource_broker.budget.total.vram_bytes_by_device.get(device)
                if physical is None or budget is None or budget <= 0:
                    raise InferenceModelContractError(f"{engine_label} requires a known GPU VRAM total and broker budget")
                total = max(physical, budget)
                claimed = (total * options.gpu_memory_utilization_basis_points + 9_999) // 10_000
                reserved = configuration.resource_request.vram_bytes_by_device[device]
                if claimed > reserved:
                    raise InferenceModelContractError(
                        f"{engine_label} utilization requests {claimed} bytes on {device}, exceeding "
                        f"its {reserved}-byte VRAM reservation; lower utilization or increase the reservation")
        if cancel_check is not None and cancel_check():
            raise InferenceModelResolutionError("model verification was cancelled")
        if cancel_check is not None and _accepts_cancel_check(self.runtime_resolver.resolve):
            runtime = self.runtime_resolver.resolve(configuration, cancel_check=cancel_check)
        else:
            runtime = self.runtime_resolver.resolve(configuration)
        if cancel_check is not None and cancel_check():
            raise InferenceModelResolutionError("model verification was cancelled")
        if cancel_check is not None and _accepts_cancel_check(self.model_resolver.resolve):
            model = self.model_resolver.resolve(configuration, cancel_check=cancel_check)
        else:
            model = self.model_resolver.resolve(configuration)
        validate_inference_load_memory(configuration, model)
        semantic = {
            "launch_contract_sha256": self._launch_contract_sha256(configuration, runtime, model),
            "configuration": configuration.as_dict(),
            "configuration_sha256": configuration.semantic_sha256,
            "runtime": {
                "component_id": runtime.component_id,
                "engine": runtime.engine,
                "runtime_build": runtime.runtime_build,
                "version_ref": runtime.version_ref,
                "runtime_identity_sha256": runtime.runtime_identity_sha256,
            },
            "model": {
                "binding": configuration.model_binding.as_dict(),
                "content_identity_sha256": model.content_identity_sha256,
                "size_bytes": model.size_bytes,
                **({"projector": {"binding": model.projector.binding.as_dict(),
                                  "content_identity_sha256": model.projector.content_identity_sha256,
                                  "size_bytes": model.projector.size_bytes}} if model.projector is not None else {}),
                **({"draft": {"binding": model.draft.binding.as_dict(),
                              "content_identity_sha256": model.draft.content_identity_sha256,
                              "size_bytes": model.draft.size_bytes},
                    "total_size_bytes": model.total_size_bytes} if model.draft is not None else {}),
                **({"companion": {"binding": model.companion.binding.as_dict(),
                                  "content_identity_sha256": model.companion.content_identity_sha256,
                                  "size_bytes": model.companion.size_bytes},
                    "total_size_bytes": model.total_size_bytes} if model.companion is not None else {}),
            },
            "effects": [
                "reserve_private_listener_generation",
                "reserve_global_resources",
                "start_exact_contained_process",
                "bind_process_to_resource_lease",
                "publish_local_model_route_after_health",
            ],
            "loopback_endpoint": {
                "host": "127.0.0.1",
                "port": configuration.port,
            },
            "qualification_warnings": ([
                "CPU-only llama.cpp: consider batch_size=256 for more responsive progress and cancellation. "
                "Large prefill batches can delay stopping. Your reviewed batch_size is preserved.",
            ] if configuration.engine == "llama_cpp" and options.gpu_layers == 0 and options.batch_size > 256 else []) + ([
                "vLLM TurboQuant is experimental: AR has not qualified its tool-answer quality.",
                *(["TurboQuant with prefix caching has not been qualified."] if options.prefix_caching else []),
            ] if isinstance(options, VllmEngineOptions) and options.kv_cache_dtype in VLLM_TURBOQUANT_KV_DTYPES else []) + ([
                "DFlash is experimental and requires a compatible target/draft pair. File sizes are a RAM floor, not a peak estimate; reserve working memory for both models.",
                *(["WSL pinned memory is explicitly enabled; it consumes host RAM and requires compatible CUDA/UVA support."] if options.wsl_pin_memory else []),
            ] if isinstance(options, VllmEngineOptions) and options.dflash_tokens is not None else []) + ([
                "The qualified Rotor build keeps full-precision keys alongside compressed keys during prefill. Reserve their peak memory; the planar/iso bit width alone is not a KV-memory estimate.",
            ] if configuration.runtime_build == "rotor" and options.kv_cache_dtype in {"planar3", "planar4", "iso3", "iso4"} else []) + ([
                "Strata package: Linux AVX2, one NVIDIA sm86 GPU, driver 580+. Only one 16K sequence on the tested GSQ/RCO pair is qualified; higher context needs a workload check.",
                "Disk-backed experts need fast Linux model storage. Preparation needs 7 GiB free and keeps source weights unchanged; low RAM or slow disks can severely reduce speed.",
            ] if configuration.preset_ref == "local.strata" else []) + ([
                "Strata Qwen3.6 single-file loading is pending model/workload qualification. Initial support is one NVIDIA sm86 GPU, AVX2 and driver 580+.",
                "Preparation extracts only the tokenizer. RAM reservation is a working estimate, not an RSS cap. This engine can keep both mapped model pages and a resident expert copy; Windows headroom may block work even when Linux reports available memory. Measure actual host RAM and GPU peaks.",
            ] if configuration.preset_ref == "local.strata-qwen36" else []) + ([
                "tqLLM has no effective-context API in this pinned release. Context is the configured shared arena divided across slots; any reported fit changes refuse readiness.",
                "Only the pinned Linux x86_64 sm86 NVIDIA runtime has been exercised. Structured-output enforcement is not qualified; tool arguments remain strictly validated by AR.",
            ] if configuration.engine == "tqllm" else []) + ([
                "Magnitude reads actual allocation/context before route publication. The configured request context and at most two admitted requests remain AR limits; the native maximum window is not a multi-session qualification.",
                "The model view requires cache and weights on the same Linux volume. The released ICN runs privately without its desktop, boot service or updater. Structured-output enforcement remains unqualified.",
            ] if configuration.engine == "magnitude" else []),
            "automatic_download": False,
            "automatic_install": False,
            "shell": False,
        }
        plan_sha256 = _digest(semantic)
        from .resource_planning_advice import inference_resource_advice
        return (
            {
                "schema_version": INFERENCE_MODEL_FLEET_SCHEMA_VERSION,
                "plan_id": f"model-load-plan-{plan_sha256[:24]}",
                "status": "review_ready",
                **semantic,
                "plan_sha256": plan_sha256,
                "confirmation_required": True,
                "executes_effects": False,
                "resource_advice": inference_resource_advice(configuration, model),
            },
            runtime,
            model,
        )

    @staticmethod
    def _load_preset_name(name):
        if not isinstance(name, str) or not 1 <= len(name) <= 64 or name != name.strip() or any(ord(c) < 32 for c in name):
            raise InferenceModelContractError("Saved setup name must be 1..64 characters without surrounding whitespace or controls")
        return name

    def saved_load_preset_owners(self):
        with self._connection() as connection:
            return tuple(row[0] for row in connection.execute(
                "SELECT DISTINCT principal_id FROM inference_load_presets ORDER BY principal_id"))

    def load_presets(self, *, principal_id):
        owner = _identity(principal_id, "principal_id")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT name,CASE WHEN length(configuration_json)<=65536 THEN configuration_json ELSE NULL END AS configuration_json,configuration_sha256,updated_at_ns FROM inference_load_presets "
                "WHERE principal_id=? ORDER BY name LIMIT 65", (owner,),
            ).fetchall()
        if len(rows) > 64:
            raise InferenceModelFleetError("Saved setup inventory exceeds its bound")
        presets = []
        for row in rows:
            if row["configuration_json"] is None:
                raise InferenceModelFleetError("Saved setup exceeds its size bound")
            data = bytes(row["configuration_json"])
            if len(data) > 65536:
                raise InferenceModelFleetError("Saved setup exceeds its size bound")
            configuration = InferenceModelLaunchConfiguration.from_dict(json.loads(data))
            if configuration.semantic_sha256 != row["configuration_sha256"]:
                raise InferenceModelFleetError("Saved setup failed its integrity check")
            presets.append({"name": self._load_preset_name(row["name"]), "configuration": configuration.as_dict(),
                            "configuration_sha256": configuration.semantic_sha256, "updated_at_ns": row["updated_at_ns"]})
        return {"schema_version": 1, "presets": presets, "starts_models": False, "max_presets": 64}

    def save_load_preset(self, configuration, *, principal_id, name, expected_sha256=None, confirmed=False):
        if confirmed is not True:
            raise InferenceModelContractError("Saving a load setup requires confirmation")
        if not isinstance(configuration, InferenceModelLaunchConfiguration):
            raise InferenceModelContractError("Saved setup requires a typed launch configuration")
        owner = _identity(principal_id, "principal_id")
        name = self._load_preset_name(name)
        if expected_sha256 is not None:
            expected_sha256 = _sha256(expected_sha256, "expected_sha256")
        encoded = json.dumps(configuration.as_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > 65536:
            raise InferenceModelContractError("Saved setup exceeds 64 KiB")
        digest = configuration.semantic_sha256
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT configuration_sha256 FROM inference_load_presets WHERE principal_id=? AND name=?", (owner, name)).fetchone()
            if row is not None and row[0] == digest:
                connection.rollback()
                return {"schema_version":1, "name":name, "configuration_sha256":digest, "saved":True, "starts_models":False}
            if (None if row is None else row[0]) != expected_sha256:
                raise InferenceModelFleetConflict("Saved setup changed; refresh before replacing it")
            if row is None:
                owned = connection.execute("SELECT count(*) FROM inference_load_presets WHERE principal_id=?", (owner,)).fetchone()[0]
                total = connection.execute("SELECT count(*) FROM inference_load_presets").fetchone()[0]
                if owned >= 64 or total >= 256:
                    raise InferenceModelFleetError("Saved setup capacity reached; remove an unused setup")
            connection.execute("INSERT INTO inference_load_presets VALUES(?,?,?,?,?) ON CONFLICT(principal_id,name) "
                               "DO UPDATE SET configuration_json=excluded.configuration_json,configuration_sha256=excluded.configuration_sha256,updated_at_ns=excluded.updated_at_ns",
                               (owner, name, encoded, digest, max(1,time.time_ns())))
            connection.commit()
        return {"schema_version":1, "name":name, "configuration_sha256":digest, "saved":True, "starts_models":False}

    def delete_load_preset(self, *, principal_id, name, expected_sha256, confirmed=False):
        if confirmed is not True:
            raise InferenceModelContractError("Removing a saved setup requires confirmation")
        owner = _identity(principal_id, "principal_id")
        name = self._load_preset_name(name)
        expected_sha256 = _sha256(expected_sha256, "expected_sha256")
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT configuration_sha256 FROM inference_load_presets WHERE principal_id=? AND name=?", (owner, name)).fetchone()
            if row is not None and row[0] != expected_sha256:
                raise InferenceModelFleetConflict("Saved setup changed; refresh before removing it")
            connection.execute("DELETE FROM inference_load_presets WHERE principal_id=? AND name=?", (owner,name))
            connection.commit()
        return {"schema_version":1, "name":name, "deleted":row is not None, "starts_models":False}

    def plan_load(
        self,
        configuration: InferenceModelLaunchConfiguration,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Mapping[str, Any]:
        if not isinstance(configuration, InferenceModelLaunchConfiguration):
            raise TypeError("configuration must be InferenceModelLaunchConfiguration")
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        if cancel_check is None or not _accepts_cancel_check(self._resolved_plan):
            plan, _runtime, _model = self._resolved_plan(configuration)
        else:
            plan, _runtime, _model = self._resolved_plan(configuration, cancel_check=cancel_check)
        return plan

    def _supervisor(
        self,
        configuration: InferenceModelLaunchConfiguration,
        runtime: InferenceResolvedRuntime,
        model: InferenceResolvedModel,
    ) -> InferenceModelWorkerSupervisor:
        record = self._get_record(configuration.instance_id) or {}
        if record.get("launch_contract_sha256") is None:
            raise InferenceModelFleetConflict("worker launch identity is missing; release before a fresh load")
        supervisor = InferenceModelWorkerSupervisor(
            configuration,
            runtime=runtime,
            model=model,
            cache_root=self.cache_root,
            run_root=self.run_root,
            log_root=self.log_root,
            containment=self.containment,
            worker_lifecycle=self.worker_lifecycle,
            resource_broker=self.resource_broker,
            resource_owner_instance_id=self.resource_owner_instance_id,
            operation_log=self.operation_log,
            require_linux=self.require_linux,
            native_runtime_use=record.get("native_runtime_use"),
            expected_launch_contract_sha256=record["launch_contract_sha256"],
            expected_worker_generation=record.get("worker_generation"),
        )
        instance_id = configuration.instance_id
        supervisor._probe_line = (lambda generation, run, **options:
                                  self._probe_in_line(instance_id, generation, run, **options))
        return supervisor

    def _probe_in_line(self, instance_id, generation, run, *, wait, stopped):
        """thinkfit1 (Codex 1): one start check (tools or thinking) sent to an AR engine, scheduled like real inference.
        A route is published only after its start returns, and no request is admitted to an unpublished route, so a
        check made inside its start (wait False) goes at once while the route is unpublished. Otherwise it waits in the
        route's line as a batch call (behind protected calls) and takes a slot like any request, counted as in use, so
        a request waits at most one check call; wait True also waits for the route to be published. It is pinned to
        its generation: a route changed, released or stopped raises ModelExecutionCancelled, and nothing is kept."""
        deadline = time.monotonic() + PROBE_LINE_WAIT_SECONDS

        class _Ended:
            reason = None

            def is_set(self):
                return stopped() or time.monotonic() > deadline

        def state():
            with self._lock:
                record = self._get_record(instance_id)
                marker = self._releasing_admissions.get(instance_id)
                if record is None or (marker is not None and marker[0] == generation):
                    return "changed"
                if record["state"] == "starting" or (record["state"] == "ready"
                                                     and instance_id not in self._supervisors):
                    return "unpublished"
                if record["state"] != "ready" or record["worker_generation"] != generation:
                    return "changed"
                return "published" if self.status(instance_id, probe_health=False)["published"] else "unpublished"

        def call(entered):
            now = state()
            if now == "changed":
                raise ModelExecutionCancelled()
            if now == "unpublished":
                if wait:
                    raise InferenceModelFleetSlotBusy("the route is not published yet")
                entered()
                return run()
            with self._lock:
                slot = self._route_slots.get(instance_id)
                if slot is None or not slot.acquire(blocking=False):
                    raise InferenceModelFleetSlotBusy("local model route has no free slot for its check")
                self._active_invocations_by_instance[instance_id] = (
                    self._active_invocations_by_instance.get(instance_id, 0) + 1)
            try:
                entered()
                if state() != "published":
                    raise ModelExecutionCancelled()
                return run()
            finally:
                with self._lock:
                    left = self._active_invocations_by_instance.get(instance_id, 0) - 1
                    if left > 0:
                        self._active_invocations_by_instance[instance_id] = left
                    else:
                        self._active_invocations_by_instance.pop(instance_id, None)
                    slot.release()
                self.route_line.released()
        return self.route_line.attempt(instance_id, cancellation=_Ended(), busy=InferenceModelFleetSlotBusy,
                                       ready=lambda: self._route_has_slot(instance_id), call=call)

    @staticmethod
    def _artifact_reference(
        configuration: InferenceModelLaunchConfiguration, *, created_at_ns: int
    ) -> ProductArtifactReference | None:
        binding = configuration.model_binding
        if not isinstance(binding, ProductArtifactBinding):
            return None
        return ProductArtifactReference(
            reference_id=f"model-route-{configuration.instance_id}",
            artifact_id=binding.artifact_id,
            owner_kind="component",
            owner_id=configuration.component_id,
            purpose="active-inference-model-route",
            created_at_ns=created_at_ns,
            retain_until_ns=None,
        )

    def _artifact_references(self, configuration, *, created_at_ns):
        model = self._artifact_reference(configuration, created_at_ns=created_at_ns)
        references = [model] if model is not None else []
        binding = configuration.projector_binding
        if isinstance(binding, ProductArtifactBinding):
            references.append(ProductArtifactReference(
                reference_id=f"model-projector-{configuration.instance_id}",
                artifact_id=binding.artifact_id, owner_kind="component",
                owner_id=configuration.component_id, purpose="active-inference-projector",
                created_at_ns=created_at_ns, retain_until_ns=None,
            ))
        return references

    def _add_artifact_reference(self, configuration, *, created_at_ns):
        for reference in self._artifact_references(configuration, created_at_ns=created_at_ns):
            artifact_store = getattr(self.model_resolver, "artifact_store", None)
            if artifact_store is None:
                raise InferenceModelFleetError("model resolver has no artifact reference authority")
            artifact_store.add_reference(reference)

    def _remove_artifact_reference(self, configuration):
        for reference in self._artifact_references(configuration, created_at_ns=1):
            artifact_store = getattr(self.model_resolver, "artifact_store", None)
            if artifact_store is None:
                raise InferenceModelFleetError("model resolver has no artifact reference authority")
            artifact_store.remove_reference(reference.reference_id, expected_artifact_id=reference.artifact_id)

    def _finish_ready_load(self, verified, configuration, runtime, model, *, start_supervisor, startup_checks,
                           idempotency_key, request_sha256, reviewed_plan_sha256):
        """S2-P2-02: load of a route that is already ready, run without the fleet locks. Like a cold load, the
        worker start and its health probe can take long and never hold either lock. A started supervisor is
        published only while the durable record is still the one this load verified; otherwise it is stopped
        and the load reports the change instead of publishing over newer state."""
        instance_id = configuration.instance_id
        if start_supervisor:
            supervisor = None
            started = False
            publish = False
            try:
                supervisor = self._supervisor(configuration, runtime, model)
                supervisor.start(**startup_checks)
                started = True
                with self._lock, self._process_lock():
                    publish = (self._get_record(instance_id) == verified
                               and instance_id not in self._supervisors)
                    if publish:
                        self._supervisors[instance_id] = supervisor
                        self._route_revision += 1
                        self.__dict__.setdefault("_route_revisions", {})[instance_id] = self._route_revision
            finally:
                # An unpublished worker is stopped while the route is still marked starting, so
                # reconcile or another load cannot adopt a worker this stop is about to end.
                try:
                    if started and not publish and supervisor is not None:
                        try:
                            supervisor.stop()
                        except Exception as noted:
                            note_failure("inference.fleet.load_stop_failed",
                                         "A model worker started for a ready route could not be stopped after the route changed during the load.",
                                         component="inference_model_fleet",
                                         error=noted, code="load_worker_stop_failed",
                                         correlation={"instance_id": instance_id})
                finally:
                    with self._lock:
                        self._ready_starts.discard(instance_id)
            if not publish:
                raise InferenceModelFleetConflict("model route state changed during load")
        status = self.status(instance_id)
        if not status["published"]:
            raise InferenceModelFleetConflict("loaded worker no longer matches its launch generation")
        response = {
            "schema_version": INFERENCE_MODEL_FLEET_SCHEMA_VERSION,
            "action": "load",
            "idempotent": True,
            "plan_sha256": reviewed_plan_sha256,
            "route": status,
        }
        with self._lock, self._process_lock():
            self._record_command(idempotency_key, "load", request_sha256, response)
        return response

    def _prepare_native_runtime_use(self, record, configuration, runtime):
        # Caller holds both fleet locks. Persist the exact cleanup identity before
        # claiming files and before any child can start.
        if runtime.native_component_root is None:
            if record.get("native_runtime_use") is not None:
                raise InferenceModelFleetConflict("native runtime use lost its installed root")
            return None
        use = record.get("native_runtime_use")
        if use is None:
            use = new_native_runtime_use(runtime, configuration)
            record["native_runtime_use"] = use
            self._save_record(record)
        if (use["install_root"] != str(runtime.native_component_root)
                or use["component_id"] != runtime.component_id):
            raise InferenceModelFleetConflict("native runtime use location differs")
        return use

    def _commit_native_runtime_use_claim(self, use, configuration, *, cancel_check=None):
        # Runs under the per-component native use lock without requiring global fleet locks.
        def _verify_identity() -> str:
            if cancel_check is not None and cancel_check():
                raise InferenceModelFleetError("model startup was cancelled during native runtime claim")
            try:
                if cancel_check is not None and _accepts_cancel_check(self.runtime_resolver.resolve):
                    resolved = self.runtime_resolver.resolve(configuration, cancel_check=cancel_check)
                else:
                    resolved = self.runtime_resolver.resolve(configuration)
            except InferenceModelResolutionError:
                if cancel_check is not None and cancel_check():
                    raise InferenceModelFleetError("model startup was cancelled during native runtime claim") from None
                raise
            return resolved.runtime_identity_sha256

        claim_native_runtime_use(use, _verify_identity)

    def _claim_native_runtime_use(self, record, configuration, runtime, *, cancel_check=None):
        # Preserves direct call compatibility while threading optional cancellation.
        use = self._prepare_native_runtime_use(record, configuration, runtime)
        if use is None:
            return
        self._commit_native_runtime_use_claim(use, configuration, cancel_check=cancel_check)

    @_track_loading
    def load(
        self,
        configuration: InferenceModelLaunchConfiguration,
        *,
        reviewed_plan_sha256: str,
        idempotency_key: str,
        principal_id: str,
        operation_id: str,
        confirmed: bool,
        cancellation_requested: Callable[[], bool] | None = None,
        request_deadline_expired: Callable[[], bool] | None = None,
    ) -> Mapping[str, Any]:
        if not isinstance(configuration, InferenceModelLaunchConfiguration):
            raise TypeError("configuration must be InferenceModelLaunchConfiguration")
        reviewed_plan_sha256 = _sha256(reviewed_plan_sha256, "reviewed_plan_sha256")
        idempotency_key = _identity(idempotency_key, "idempotency_key")
        principal_id = _identity(principal_id, "principal_id")
        operation_id = _identity(operation_id, "operation_id")
        if confirmed is not True:
            raise InferenceModelFleetError("model load requires explicit confirmation")
        if cancellation_requested is not None and not callable(cancellation_requested):
            raise TypeError("cancellation_requested must be callable or null")
        if request_deadline_expired is not None and not callable(request_deadline_expired):
            raise TypeError("request_deadline_expired must be callable or null")
        startup_checks = {}
        if cancellation_requested is not None:
            startup_checks["cancellation_requested"] = cancellation_requested
        if request_deadline_expired is not None:
            startup_checks["request_deadline_expired"] = request_deadline_expired
        request = {
            "action": "load",
            "configuration": configuration.as_dict(),
            "reviewed_plan_sha256": reviewed_plan_sha256,
            "idempotency_key": idempotency_key,
            "principal_id": principal_id,
            "operation_id": operation_id,
            "confirmed": True,
        }
        request_sha256 = _digest(request)
        replay = self._command_replay(idempotency_key, "load", request_sha256)
        if replay is not None:
            return replay
        if cancellation_requested is not None and cancellation_requested():
            raise InferenceModelFleetError("model startup was cancelled before taking ownership")
        if request_deadline_expired is not None and request_deadline_expired():
            raise InferenceModelFleetError("model startup request deadline expired before taking ownership")
        resolve_cancel = None
        if cancellation_requested is not None or request_deadline_expired is not None:
            def resolve_cancel() -> bool:
                return bool(
                    (cancellation_requested is not None and cancellation_requested())
                    or (request_deadline_expired is not None and request_deadline_expired())
                )
        try:
            if resolve_cancel is None or not _accepts_cancel_check(self._resolved_plan):
                plan, runtime, model = self._resolved_plan(configuration)
            else:
                plan, runtime, model = self._resolved_plan(configuration, cancel_check=resolve_cancel)
        except InferenceModelResolutionError:
            if cancellation_requested is not None and cancellation_requested():
                raise InferenceModelFleetError("model startup was cancelled before taking ownership") from None
            if request_deadline_expired is not None and request_deadline_expired():
                raise InferenceModelFleetError("model startup request deadline expired before taking ownership") from None
            raise
        if cancellation_requested is not None and cancellation_requested():
            raise InferenceModelFleetError("model startup was cancelled before taking ownership")
        if request_deadline_expired is not None and request_deadline_expired():
            raise InferenceModelFleetError("model startup request deadline expired before taking ownership")
        if plan["plan_sha256"] != reviewed_plan_sha256:
            raise InferenceModelFleetConflict(
                "reviewed model-load plan is stale or differs from current truth"
            )
        now = max(time.time_ns(), 1)
        with ExitStack() as locked:
            locked.enter_context(self._lock)
            locked.enter_context(self._process_lock())
            replay = self._command_replay(idempotency_key, "load", request_sha256)
            if replay is not None:
                return replay
            existing = self._get_record(configuration.instance_id)
            if existing is not None and existing["state"] in {
                "starting",
                "ready",
                "stopping",
                "cleanup_incomplete",
            }:
                if existing["configuration_sha256"] != configuration.semantic_sha256:
                    raise InferenceModelFleetConflict(
                        "model instance already owns a different active configuration"
                    )
                if existing["state"] == "ready":
                    if existing.get("launch_contract_sha256") != plan["launch_contract_sha256"]:
                        raise InferenceModelFleetConflict(
                            "compiled launch differs or was not recorded; release the existing instance "
                            "before loading the reviewed launch")
                    if (
                        runtime.runtime_identity_sha256 != existing["runtime_identity_sha256"]
                        or model.content_identity_sha256 != existing["model_content_identity_sha256"]
                        or (model.draft.content_identity_sha256 if model.draft else None)
                        != existing.get("draft_model_content_identity_sha256")
                    ):
                        raise InferenceModelFleetConflict(
                            "resolved runtime, model or draft proof differs from the loaded instance; "
                            "release that instance before loading the reviewed model"
                        )
                    if resolve_cancel is not None and _accepts_cancel_check(self._claim_native_runtime_use):
                        self._claim_native_runtime_use(
                            existing, configuration, runtime, cancel_check=resolve_cancel
                        )
                    else:
                        self._claim_native_runtime_use(existing, configuration, runtime)
                    start_supervisor = configuration.instance_id not in self._supervisors
                    if start_supervisor and configuration.instance_id in self._ready_starts:
                        raise InferenceModelFleetConflict("model instance is currently starting")
                    self._route_slots.setdefault(
                        configuration.instance_id,
                        threading.BoundedSemaphore(configuration.capacity),
                    )
                    verified = self._get_record(configuration.instance_id)
                    # Mark the start only after the last read that can fail, so an error never wedges it.
                    if start_supervisor:
                        self._ready_starts.add(configuration.instance_id)
                    # S2-P2-02: release both fleet locks before a worker start or health probe.
                    locked.close()
                    return self._finish_ready_load(
                        verified, configuration, runtime, model, start_supervisor=start_supervisor,
                        startup_checks=startup_checks, idempotency_key=idempotency_key,
                        request_sha256=request_sha256, reviewed_plan_sha256=reviewed_plan_sha256,
                    )
                raise InferenceModelFleetConflict(
                    f"model instance is currently {existing['state']}"
                )
            if cancellation_requested is not None and cancellation_requested():
                raise InferenceModelFleetError("model startup was cancelled before taking ownership")
            if request_deadline_expired is not None and request_deadline_expired():
                raise InferenceModelFleetError("model startup request deadline expired before taking ownership")
            created_at = now if existing is None else existing["created_at_ns"]
            self._route_slots.pop(configuration.instance_id, None)
            self._admission_recovery.pop(configuration.instance_id, None)
            self._active_invocations_by_instance.pop(configuration.instance_id, None)
            record = self._save_record(
                {
                    "schema_version": INFERENCE_MODEL_FLEET_SCHEMA_VERSION,
                    "instance_id": configuration.instance_id,
                    "route_ref": configuration.route_ref,
                    "state": "starting",
                    "configuration": configuration.as_dict(),
                    "configuration_sha256": configuration.semantic_sha256,
                    "runtime_identity_sha256": runtime.runtime_identity_sha256,
                    "launch_contract_sha256": plan["launch_contract_sha256"],
                    **({"native_runtime_use": new_native_runtime_use(runtime, configuration)}
                       if runtime.native_component_root is not None else {}),
                    "model_content_identity_sha256": model.content_identity_sha256,
                    **({"draft_model_content_identity_sha256": model.draft.content_identity_sha256}
                       if model.draft is not None else {}),
                    "worker_generation": None,
                    "principal_id": principal_id,
                    "load_operation_id": operation_id,
                    "release_operation_id": None,
                    "failure_code": None,
                    "created_at_ns": created_at,
                    "updated_at_ns": now,
                    "loaded_at_ns": None,
                    "released_at_ns": None,
                }
            )
        supervisor = self._supervisor(configuration, runtime, model)
        artifact_reference_added = bool(self._artifact_references(configuration, created_at_ns=record["created_at_ns"]))
        try:
            with self._lock, self._process_lock():
                if self._get_record(configuration.instance_id) != record:
                    raise InferenceModelFleetConflict("model route changed before native runtime claim")
                use = self._prepare_native_runtime_use(record, configuration, runtime)
            if use is not None:
                if resolve_cancel is not None and resolve_cancel():
                    raise InferenceModelFleetError(
                        "model startup was cancelled before native runtime claim"
                    )
                self._commit_native_runtime_use_claim(
                    use, configuration, cancel_check=resolve_cancel
                )
                with self._lock, self._process_lock():
                    if self._get_record(configuration.instance_id) != record:
                        raise InferenceModelFleetConflict(
                            "model route changed during native runtime claim"
                        )
            self._add_artifact_reference(
                configuration, created_at_ns=record["created_at_ns"]
            )
            worker_status = supervisor.start(**startup_checks)
            generation = worker_status.get("generation")
            if (
                worker_status.get("state") != "loaded"
                or worker_status.get("healthy") is not True
                or isinstance(generation, bool)
                or not isinstance(generation, int)
            ):
                raise InferenceModelFleetError(
                    "model worker did not return exact loaded readiness"
                )
            completed_at = max(time.time_ns(), 1)
            with self._lock, self._process_lock():
                current = self._get_record(configuration.instance_id)
                if current != record:
                    raise InferenceModelFleetConflict(
                        "model route state changed during load"
                    )
                current.update(
                    {
                        "state": "ready",
                        "worker_generation": generation,
                        "failure_code": None,
                        "updated_at_ns": completed_at,
                        "loaded_at_ns": completed_at,
                    }
                )
                self._save_record(current)
                self._supervisors[configuration.instance_id] = supervisor
                self._route_slots.setdefault(
                    configuration.instance_id,
                    threading.BoundedSemaphore(configuration.capacity),
                )
                response = {
                    "schema_version": INFERENCE_MODEL_FLEET_SCHEMA_VERSION,
                    "action": "load",
                    "idempotent": False,
                    "plan_sha256": reviewed_plan_sha256,
                    "route": self.status(configuration.instance_id),
                }
                self._record_command(idempotency_key, "load", request_sha256, response)
            self._emit(
                level="INFO",
                event_type="inference.fleet.load.completed",
                message="Committed one exact local model route.",
                correlation={
                    "instance_id": configuration.instance_id,
                    "operation_id": operation_id,
                },
                details={
                    "plan_sha256": reviewed_plan_sha256,
                    "configuration_sha256": configuration.semantic_sha256,
                    "runtime_identity_sha256": runtime.runtime_identity_sha256,
                    "model_content_identity_sha256": model.content_identity_sha256,
                    "generation": generation,
                },
                outcome="succeeded",
                durable=True,
            )
            return response
        except BaseException as error:
            cleanup_incomplete = False
            try:
                supervisor.stop(raise_on_survivors=True)
            except Exception as noted:
                note_failure("inference.fleet.load_stop_failed",
                             "The model worker could not be stopped after a failed load; the route is saved as cleanup incomplete and the remaining cleanup steps were skipped.",
                             component="inference_model_fleet",
                             error=noted, code="load_worker_stop_failed",
                             correlation={"instance_id": configuration.instance_id, "operation_id": operation_id})
                cleanup_incomplete = True
            if artifact_reference_added and not cleanup_incomplete:
                try:
                    self._remove_artifact_reference(configuration)
                except Exception as noted:
                    note_failure("inference.fleet.load_artifact_release_failed",
                                 "The model's product-artifact reference could not be removed after a failed load; the route is saved as cleanup incomplete and the runtime release was skipped.",
                                 component="inference_model_fleet",
                                 error=noted, code="load_artifact_not_removed",
                                 correlation={"instance_id": configuration.instance_id, "operation_id": operation_id})
                    cleanup_incomplete = True
            if not cleanup_incomplete:
                try:
                    release_native_runtime_use(record.get("native_runtime_use"))
                except Exception as noted:
                    note_failure("inference.fleet.load_runtime_release_failed",
                                 "The native runtime use could not be released after a failed load; the route is saved as cleanup incomplete.",
                                 component="inference_model_fleet",
                                 error=noted, code="load_runtime_not_released",
                                 correlation={"instance_id": configuration.instance_id, "operation_id": operation_id})
                    cleanup_incomplete = True
            if not cleanup_incomplete:
                self._note_cache_release(self._retire_released_model_cache(configuration, supervisor))
            failed_at = max(time.time_ns(), 1)
            with self._lock, self._process_lock():
                current = self._get_record(configuration.instance_id) or record
                current.update(
                    {
                        "state": (
                            "cleanup_incomplete"
                            if cleanup_incomplete
                            else "start_failed"
                        ),
                        "failure_code": (
                            "model.load_cleanup_incomplete"
                            if cleanup_incomplete
                            else "model.load_failed"
                        ),
                        "updated_at_ns": failed_at,
                    }
                )
                self._save_record(current)
            self._emit(
                level="ERROR",
                event_type="inference.fleet.load.failed",
                message="Local model-route transaction failed and compensation ran.",
                correlation={
                    "instance_id": configuration.instance_id,
                    "operation_id": operation_id,
                },
                details={
                    "error_type": type(error).__name__,
                    "cleanup_incomplete": cleanup_incomplete,
                    "listener_conflict": str(error) if isinstance(error, PrivateWorkerConflict) else None,
                },
                outcome="failed",
                durable=True,
            )
            if isinstance(error, PrivateWorkerConflict) and not cleanup_incomplete:
                raise InferenceModelFleetConflict(str(error)) from error
            raise

    def _retire_released_model_cache(self, configuration, supervisor):
        stats = {"cache_advised_files": 0, "cache_advised_bytes": 0,
                 "cache_skipped_shared": 0, "cache_errors": 0, "cache_policy": "no_resolved_model"}
        if supervisor is None:
            return stats
        try:
            guard = getattr(self.resource_broker, "pressure_guard", None)
            # Preserve warmth only beyond the configured working RAM budget,
            # so cached weights cannot prevent a later, larger admitted load.
            working_ram = max(configuration.resource_request.ram_bytes, self.resource_broker.budget.total.ram_bytes)
            sample = guard.verification_cache_headroom(working_ram) if guard is not None else None
            if sample is not None:
                stats["cache_policy"] = "retain_fresh_headroom"
                return stats
            stats["cache_policy"] = "retire_insufficient_or_unknown_headroom"
            protected_bindings, protected_content = set(), set()
            runtime = getattr(supervisor, "runtime", None)
            runtime_shared = False
            with self._lock, self._connection() as connection:
                rows = connection.execute("SELECT record_json FROM inference_model_routes LIMIT ?",
                    (MAX_INFERENCE_MODEL_ROUTES + 1,)).fetchall()
                if len(rows) > MAX_INFERENCE_MODEL_ROUTES:
                    raise InferenceModelFleetError("model route inventory exceeds its bound")
                for row in rows:
                    other = self._row_record(row)
                    if other["instance_id"] == configuration.instance_id or other["state"] not in {"starting", "ready", "stopping"}:
                        continue
                    if runtime is not None and (other["runtime_identity_sha256"] == runtime.runtime_identity_sha256
                            or InferenceModelLaunchConfiguration.from_dict(other["configuration"]).required_component_id == runtime.component_id):
                        runtime_shared = True
                    protected_content.update(other.get(name) for name in ("model_content_identity_sha256", "draft_model_content_identity_sha256"))
                    for name in ("model_binding", "projector_binding", "draft_model_binding", "companion_model_binding"):
                        binding = other["configuration"].get(name)
                        if binding is not None:
                            protected_bindings.add(_digest(binding))
            from .verification_read_cache import retire_released_file_cache
            model = supervisor.model
            visited, advised = 0, set()
            deadline = time.monotonic() + 2
            for part in (model, model.projector, model.draft, model.companion):
                if part is None:
                    continue
                if part.content_identity_sha256 in protected_content or _digest(part.binding.as_dict()) in protected_bindings:
                    stats["cache_skipped_shared"] += 1
                    continue
                path = part.private_path
                directory = path.is_dir()
                allowed = self.model_resolver.huggingface_hub_root.resolve() if directory else None
                # rglob does not recurse into directory symlinks by default,
                # including on the supported Python 3.11/3.12 interpreters.
                candidates = path.rglob("*") if directory else (path,)
                for candidate in candidates:
                    visited += 1
                    if visited > 4096 or time.monotonic() >= deadline:
                        stats["cache_policy"] += ":bounded_work"
                        return stats
                    try:
                        if candidate.is_dir():
                            continue
                        target = candidate.resolve(strict=True)
                    except OSError:
                        stats["cache_errors"] += 1
                        continue
                    if target in advised:
                        continue
                    if allowed is not None and not target.is_relative_to(allowed):
                        stats["cache_errors"] += 1
                        continue
                    advised.add(target)
                    size = retire_released_file_cache(target)
                    stats["cache_advised_files"] += int(size > 0)
                    stats["cache_advised_bytes"] += size
                    stats["cache_errors"] += int(size == 0)
            if not runtime_shared:
                from .verification_read_cache import retire_released_runtime_cache
                stats.update(retire_released_runtime_cache(runtime, deadline=deadline, advised=advised))
            else:
                stats["cache_runtime_skipped_shared"] = 1
        except Exception:
            stats["cache_errors"] += 1
        return stats

    def _note_cache_release(self, stats):
        size = stats.get("cache_advised_bytes", 0) + stats.get("cache_runtime_advised_bytes", 0)
        if size > 0:
            self._recent_cache_release = (time.monotonic(), size)

    def _fallback_stop(self, configuration: InferenceModelLaunchConfiguration) -> None:
        record = self._get_record(configuration.instance_id)
        if record is not None and record["configuration_sha256"] != configuration.semantic_sha256:
            raise InferenceModelFleetConflict("native cleanup owner changed")
        use = None if record is None else record.get("native_runtime_use")
        with native_runtime_use_guard(use, require_present=False):
            self._fallback_stop_owned(configuration)
            if any(
                view.receipt.request.operation_id == configuration.operation_id
                and view.receipt.request.owner_instance_id == self.resource_owner_instance_id
                for view in self.resource_broker.active_leases()
            ):
                raise InferenceModelFleetError("model resource cleanup remains unconfirmed")
            release_native_runtime_use_locked(use)

    def _fallback_stop_owned(self, configuration: InferenceModelLaunchConfiguration) -> None:
        snapshot = self.worker_lifecycle.get(configuration.component_id)
        if snapshot is not None and snapshot.state != "stopped":
            self.worker_lifecycle.stop_worker(
                configuration.component_id,
                observed_at_ns=max(time.time_ns(), 1),
            )
        for process in self.containment.active(component_id=configuration.component_id):
            self.containment.stop_exact(process, observed_at_ns=max(time.time_ns(), 1))
        if self.containment.active(component_id=configuration.component_id):
            raise InferenceModelFleetError(
                "fallback cleanup left a contained model process"
            )
        receipts = [
            view.receipt
            for view in self.resource_broker.active_leases()
            if view.receipt.request.operation_id == configuration.operation_id
            and view.receipt.request.owner_instance_id
            == self.resource_owner_instance_id
        ]
        if len(receipts) > 1:
            raise InferenceModelFleetError(
                "multiple H2 leases claim one model route during cleanup"
            )
        if receipts:
            receipt = receipts[0]
            # A previous cleanup can confirm the child, then fail before
            # settling the cold-load phase. Retain and recheck that exact
            # terminal binding rather than mistaking an empty active list
            # for an untracked launch.
            bindings = self.resource_broker.process_bindings(lease_id=receipt.lease_id)
            for binding in bindings:
                observation = observe_process_identity(
                    binding.pid,
                    observed_at_ns=max(time.time_ns(), 1),
                )
                if observation.state in {"inaccessible", "unsupported"}:
                    raise InferenceModelFleetError(
                        "cannot prove an owned model process stopped"
                    )
                if observation.exact_identity == (
                    binding.pid,
                    binding.process_start_token,
                ):
                    raise InferenceModelFleetError(
                        "owned model process remains live after fallback stop"
                    )
                if self.require_linux and binding.process_group_id is None:
                    raise InferenceModelFleetError(
                        "owned model launch session identity is unavailable"
                    )
                if (binding.process_group_id is not None
                        and not process_group_execution_absent(binding.process_group_id)):
                    raise InferenceModelFleetError(
                        "owned model launch session cleanup remains unconfirmed"
                    )
                self.resource_broker.confirm_process_stopped(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    pid=binding.pid,
                    process_start_token=binding.process_start_token,
                    now_ns=max(time.time_ns(), 1),
                    reason="inference_model_fleet_fallback_stop",
                )
            phase = self.resource_broker.model_load_phase(receipt)
            if phase is not None:
                if not bindings:
                    raise InferenceModelFleetError(
                        "unbound model load needs exact launch cleanup evidence"
                    )
                # Every recorded child and launch group was checked above;
                # the broker also refuses any unresolved launch activity.
                self.resource_broker.release_model_load(receipt, phase)
            if self.resource_broker.lease_view(receipt.lease_id).status == "active":
                self.resource_broker.release(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    now_ns=max(time.time_ns(), 1),
                    reason="inference_model_fleet_fallback_release",
                )

    @contextmanager
    def _release_admission_drain(self, instance_id, *, idle_only=False, idle_seconds=0):
        with self._lock:
            record = self._get_record(instance_id)
            if record is None:
                raise KeyError("model route is missing")
            if instance_id in self._releasing_admissions:
                raise InferenceModelFleetBusy("local model release is already in progress")
            key = (instance_id, record["worker_generation"])
            if idle_only and (self._active_invocations_by_instance.get(instance_id, 0)
                              or self._pending_inference_admissions.get(key)
                              or self._pending_prompt_counts.get(key)):
                raise InferenceModelFleetBusy("local model is in use; idle unload was skipped")
            if idle_only and idle_seconds and time.monotonic()-self._last_inference_activity.get(instance_id, 0) < idle_seconds:
                raise InferenceModelFleetBusy("local model was used recently; idle unload was skipped")
            owner = (record["worker_generation"], record["configuration_sha256"],
                     self._supervisors.get(instance_id), self._route_slots.get(instance_id))
            marker = (key[1], threading.Event())
            self._releasing_admissions[instance_id] = marker
            for waiter in self._pending_inference_admissions.get(key, ()):
                waiter.set()
            for waiter in self._pending_prompt_counts.get(key, ()):
                waiter.set()
        try:
            deadline = time.monotonic() + LOCAL_MODEL_ADMISSION_DRAIN_SECONDS
            while True:
                with self._lock:
                    pending = len(self._pending_inference_admissions.get(key, ()))
                    counts = len(self._pending_prompt_counts.get(key, ()))
                    active = self._active_invocations_by_instance.get(instance_id, 0)
                # Never cancel or wait on actual executing model work.
                if active > pending:
                    raise InferenceModelFleetBusy(
                        "local model route has active invocations; retry release"
                    )
                if not pending and not counts:
                    break
                if time.monotonic() >= deadline:
                    raise InferenceModelFleetBusy(
                        "local model release is waiting for a bounded pre-dispatch resource check; retry release"
                    )
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
            yield owner
        finally:
            with self._lock:
                if self._releasing_admissions.get(instance_id) is marker:
                    self._releasing_admissions.pop(instance_id)

    def _finish_pending_admission(self, key, waiter):
        # Called only under the fleet lock. The captured event stays signalled
        # even if an unsuccessful release has already removed its own marker.
        pending = self._pending_inference_admissions.get(key)
        if pending is not None:
            pending.discard(waiter)
            if not pending:
                self._pending_inference_admissions.pop(key)

    @staticmethod
    def _check_admission_release(waiter):
        if waiter.is_set():
            raise InferenceModelFleetBusy(
                "local model request has not started; a confirmed model release cancelled its resource wait"
            )

    def release(
        self,
        instance_id: str,
        *,
        idempotency_key: str,
        operation_id: str,
        confirmed: bool,
        idle_only: bool = False,
        idle_seconds: int = 0,
    ) -> Mapping[str, Any]:
        instance_id = _identity(instance_id, "instance_id")
        idempotency_key = _identity(idempotency_key, "idempotency_key")
        operation_id = _identity(operation_id, "operation_id")
        if confirmed is not True:
            raise InferenceModelFleetError(
                "model release requires explicit confirmation"
            )
        request = {
            "action": "release",
            "instance_id": instance_id,
            "idempotency_key": idempotency_key,
            "operation_id": operation_id,
            "confirmed": True,
        }
        if type(idle_only) is not bool:
            raise TypeError("idle_only must be boolean")
        if type(idle_seconds) is not int or not 0 <= idle_seconds <= 604800:
            raise TypeError("idle_seconds must be a supported whole number")
        if idle_only:
            request["idle_only"] = True
            request["idle_seconds"] = idle_seconds
        request_sha256 = _digest(request)
        replay = self._command_replay(idempotency_key, "release", request_sha256)
        if replay is not None:
            return replay
        with self._release_admission_drain(instance_id, idle_only=idle_only, idle_seconds=idle_seconds) as owner:
            return self._release_drained(instance_id, idempotency_key, operation_id, request_sha256, owner)

    def _release_drained(self, instance_id, idempotency_key, operation_id, request_sha256, owner):
        drain_slot: threading.BoundedSemaphore | None = None
        drained_permits = 0
        with self._lock, self._process_lock():
            record = self._get_record(instance_id)
            if record is None:
                raise KeyError("model route is missing")
            current_owner = (record["worker_generation"], record["configuration_sha256"],
                             self._supervisors.get(instance_id), self._route_slots.get(instance_id))
            if current_owner != owner:
                raise InferenceModelFleetConflict("local model ownership changed during release")
            if record["state"] == "stopped":
                response = {
                    "schema_version": INFERENCE_MODEL_FLEET_SCHEMA_VERSION,
                    "action": "release",
                    "idempotent": True,
                    "route": self.status(instance_id, probe_health=False),
                }
                self._record_command(
                    idempotency_key, "release", request_sha256, response
                )
                return response
            if record["state"] in {"starting", "stopping"}:
                raise InferenceModelFleetConflict(
                    f"model route is currently {record['state']}"
                )
            configuration = InferenceModelLaunchConfiguration.from_dict(
                record["configuration"]
            )
            drain_slot = self._route_slots.setdefault(
                instance_id,
                threading.BoundedSemaphore(configuration.capacity),
            )
            for _ in range(configuration.capacity):
                if not drain_slot.acquire(blocking=False):
                    for _ in range(drained_permits):
                        drain_slot.release()
                    raise InferenceModelFleetBusy(
                        "local model route has active invocations; retry release"
                    )
                drained_permits += 1
            try:
                record.update(
                    {
                        "state": "stopping",
                        "release_operation_id": operation_id,
                        "updated_at_ns": max(time.time_ns(), 1),
                        "failure_code": None,
                    }
                )
                self._save_record(record)
            except BaseException:
                for _ in range(drained_permits):
                    drain_slot.release()
                drained_permits = 0
                raise
        try:
            supervisor = self._supervisors.get(instance_id)
            if supervisor is not None:
                try:
                    supervisor.stop()
                except Exception as primary_error:
                    # A large worker can cross the supervisor's first bounded
                    # stop-verification window while still exiting cleanly.
                    # Reuse the exact identity-aware fallback already trusted by
                    # product shutdown before reporting a release failure.
                    self._fallback_stop(configuration)
                    self._emit(
                        level="WARNING",
                        event_type="inference.fleet.release.recovered",
                        message=(
                            "Recovered model-route release through exact fallback "
                            "cleanup."
                        ),
                        correlation={
                            "instance_id": instance_id,
                            "operation_id": operation_id,
                        },
                        details={
                            "primary_error_type": type(primary_error).__name__,
                            "primary_error_message": str(primary_error)[:512],
                        },
                        outcome="succeeded",
                        durable=True,
                    )
            else:
                self._fallback_stop(configuration)
            cache_retirement = self._retire_released_model_cache(configuration, supervisor)
            self._note_cache_release(cache_retirement)
            self._remove_artifact_reference(configuration)
            release_native_runtime_use(record.get("native_runtime_use"))
            completed_at = max(time.time_ns(), 1)
            with self._lock, self._process_lock():
                current = self._get_record(instance_id)
                if current is None or current["state"] != "stopping":
                    raise InferenceModelFleetConflict(
                        "model route state changed during release"
                    )
                current.update(
                    {
                        "state": "stopped",
                        "failure_code": None,
                        "updated_at_ns": completed_at,
                        "released_at_ns": completed_at,
                    }
                )
                self._save_record(current)
                self._supervisors.pop(instance_id, None)
                self._route_slots.pop(instance_id, None)
                self._admission_recovery.pop(instance_id, None)
                self._active_invocations_by_instance.pop(instance_id, None)
                response = {
                    "schema_version": INFERENCE_MODEL_FLEET_SCHEMA_VERSION,
                    "action": "release",
                    "idempotent": False,
                    "route": self.status(instance_id, probe_health=False),
                }
                self._record_command(
                    idempotency_key, "release", request_sha256, response
                )
            self._emit(
                level="INFO",
                event_type="inference.fleet.release.completed",
                message="Released one exact local model route and its ownership.",
                correlation={"instance_id": instance_id, "operation_id": operation_id},
                details={"worker_generation": record["worker_generation"], **cache_retirement},
                outcome="succeeded",
                durable=True,
            )
            return response
        except BaseException as error:
            with self._lock, self._process_lock():
                current = self._get_record(instance_id) or record
                current.update(
                    {
                        "state": "stop_failed",
                        "failure_code": "model.release_failed",
                        "updated_at_ns": max(time.time_ns(), 1),
                    }
                )
                self._save_record(current)
            self._emit(
                level="ERROR",
                event_type="inference.fleet.release.failed",
                message="Local model-route release did not complete cleanly.",
                correlation={"instance_id": instance_id, "operation_id": operation_id},
                details={"error_type": type(error).__name__},
                outcome="failed",
                durable=True,
            )
            raise
        finally:
            if drain_slot is not None:
                for _ in range(drained_permits):
                    drain_slot.release()

    def status(
        self,
        instance_id: str,
        *,
        probe_health: bool = True,
        include_configuration: bool = False,
    ) -> Mapping[str, Any]:
        if not isinstance(probe_health, bool):
            raise TypeError("probe_health must be boolean")
        if not isinstance(include_configuration, bool):
            raise TypeError("include_configuration must be boolean")
        instance_id = _identity(instance_id, "instance_id")
        record = self._get_record(instance_id)
        if record is None:
            raise KeyError("model route is missing")
        configuration = InferenceModelLaunchConfiguration.from_dict(
            record["configuration"]
        )
        snapshot = self.worker_lifecycle.get(configuration.component_id)
        contained = self.containment.active(component_id=configuration.component_id)
        return self._status_from(record, snapshot, contained,
                                 probe_health=probe_health, include_configuration=include_configuration)

    def _status_for_record(
        self,
        record: Mapping[str, Any],
        *,
        probe_health: bool = False,
        include_configuration: bool = False,
    ) -> tuple[InferenceModelLaunchConfiguration, dict[str, Any], Any]:
        """W19.5 review P2-4: build status directly from an already-captured route record without re-reading SQLite."""
        configuration = InferenceModelLaunchConfiguration.from_dict(record["configuration"])
        supervisor = self._supervisors.get(configuration.instance_id)
        if "status" in getattr(self, "__dict__", ()):
            if include_configuration:
                status = self.status(
                    configuration.instance_id,
                    probe_health=probe_health,
                    include_configuration=True,
                )
            else:
                status = self.status(
                    configuration.instance_id,
                    probe_health=probe_health,
                )
            return configuration, status, supervisor
        snapshot = self.worker_lifecycle.get(configuration.component_id)
        contained = self.containment.active(component_id=configuration.component_id)
        status = self._status_from(
            record,
            snapshot,
            contained,
            probe_health=probe_health,
            include_configuration=include_configuration,
        )
        return configuration, status, supervisor

    def _status_from(self, record, snapshot, contained, *, probe_health, include_configuration=False):
        configuration = InferenceModelLaunchConfiguration.from_dict(record["configuration"])
        instance_id = configuration.instance_id
        exact_generation = (
            snapshot is not None
            and record["worker_generation"] == snapshot.generation
            and snapshot.state == "loaded"
        )
        published = (
            record["state"] == "ready"
            and exact_generation
            and len(contained) == 1
            and snapshot.process is not None
            and contained[0].pid == snapshot.process.pid
            and contained[0].process_start_token == snapshot.process.process_start_token
        )
        supervisor = self._supervisors.get(instance_id)
        launch_identity = (supervisor.launch_identity(generation=record["worker_generation"])
                           if supervisor is not None else None)
        published = published and launch_identity is not None and launch_identity == record.get("launch_contract_sha256")
        context_readback = (
            supervisor.context_status(generation=record["worker_generation"])
            if supervisor is not None and configuration.engine in RUNTIME_CONTEXT_READBACK_ENGINES else None
        )
        if configuration.engine in RUNTIME_CONTEXT_READBACK_ENGINES and context_readback is None:
            published = False
        worker_status = (
            None if supervisor is None or not probe_health else supervisor.status()
        )
        resource_status = (
            worker_status["resource_lease"] if worker_status is not None
            else supervisor.resource_status() if supervisor is not None else None
        )
        resource_admitted = (
            resource_status is not None and resource_status["admitted"] is True
        )
        published = published and resource_admitted
        resource_unavailable = record["state"] == "ready" and not resource_admitted
        with self._lock:
            active_invocation_count = self._active_invocations_by_instance.get(
                instance_id, 0
            )
            entry = self._admission_recovery.get(instance_id)
            recovery = (entry[2] if entry is not None and entry[:2] ==
                        (record["worker_generation"], record["configuration_sha256"]) else None)
            admission_limit = configuration.capacity if recovery is None else recovery.limit
            dispatch_count = 0 if recovery is None else recovery.active
        if not 0 <= active_invocation_count <= configuration.capacity:
            raise InferenceModelFleetError(
                "local model route occupancy violates its capacity bound"
            )
        available_capacity = (
            configuration.capacity - active_invocation_count if published else 0
        )
        return {
            "schema_version": INFERENCE_MODEL_FLEET_SCHEMA_VERSION,
            "instance_id": instance_id,
            "route_ref": configuration.route_ref,
            "state": "cleanup_incomplete" if resource_unavailable else record["state"],
            "published": published,
            "configuration_sha256": record["configuration_sha256"],
            **({"configuration": configuration.as_dict(),
                # A configured ceiling, not runtime readback or admission. Keep
                # this detail out of ordinary aggregate/route inventories.
                "configured_request_context_tokens": configuration.request_context_tokens,
               } if include_configuration else {}),
            "engine": configuration.engine,
            "runtime_build": configuration.runtime_build,
            "served_model_id": configuration.served_model_id,
            "supported_roles": list(configuration.supported_roles),
            "capacity": configuration.capacity,
            "active_invocation_count": active_invocation_count,
            "available_capacity": available_capacity,
            "resource_admission": {
                "basis": "configured_ceiling_with_pressure_recovery",
                "limit": admission_limit, "active_dispatches": dispatch_count,
                "available": min(available_capacity, max(0, admission_limit - dispatch_count)),
                "reduced": admission_limit < configuration.capacity,
                "requires_fresh_headroom": self.resource_broker.pressure_guard is not None,
            },
            "queued_invocation_count": self.route_line.waiting(configuration.instance_id),
            "queueing_enabled": True,
            "capacity_state": (
                "not_accepting"
                if not published
                else "saturated"
                if available_capacity == 0
                else "available"
            ),
            "context_tokens": configuration.context_tokens,
            "request_context_tokens": (
                context_readback["request_context_tokens"] if context_readback is not None
                else configuration.request_context_tokens if configuration.engine not in RUNTIME_CONTEXT_READBACK_ENGINES
                else None
            ),
            "context_readback": context_readback,
            **({"projector": {"binding": configuration.projector_binding.as_dict(),
                              "runtime_vision_verified": bool(published and context_readback and context_readback.get("runtime_vision")),
                              "verification_source": "runtime_props"}}
               if configuration.projector_binding is not None else {}),
            "gpu_uuids": list(configuration.gpu_uuids),
            "runtime_identity_sha256": record["runtime_identity_sha256"],
            "model_content_identity_sha256": record["model_content_identity_sha256"],
            "worker_generation": record["worker_generation"],
            "worker_state": None if snapshot is None else snapshot.state,
            "contained_process_count": len(contained),
            "active_health": None
            if worker_status is None
            else worker_status["healthy"],
            "failure_code": (
                "model.resource_lease_unavailable" if resource_unavailable
                else record["failure_code"]
            ),
            "created_at_ns": record["created_at_ns"],
            "updated_at_ns": record["updated_at_ns"],
            "loaded_at_ns": record["loaded_at_ns"],
            "released_at_ns": record["released_at_ns"],
            "automatic_download": False,
            "automatic_install": False,
            "private_endpoint_exposed": False,
            "operation_log_failure_count": self._operation_log_failure_count,
            "last_operation_log_failure_type": (self._last_operation_log_failure_type),
        }

    def list_status(
        self,
        *,
        probe_health: bool = True,
        include_configuration: bool = False,
    ) -> tuple[Mapping[str, Any], ...]:
        if not isinstance(probe_health, bool):
            raise TypeError("probe_health must be boolean")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT record_json FROM inference_model_routes ORDER BY instance_id LIMIT ?",
                (MAX_INFERENCE_MODEL_ROUTES + 1,),
            ).fetchall()
        if len(rows) > MAX_INFERENCE_MODEL_ROUTES:
            raise InferenceModelFleetError("model route inventory exceeds its bound")
        if not rows:
            return ()
        records = [self._row_record(row) for row in rows]
        snapshots = {worker.worker_id: worker for worker in self.worker_lifecycle.list()}
        processes = {}
        for process in self.containment.active():
            processes.setdefault(process.component_id, []).append(process)
        statuses = []
        for record in records:
            component_id = InferenceModelLaunchConfiguration.from_dict(record["configuration"]).component_id
            statuses.append(self._status_from(record, snapshots.get(component_id),
                processes.get(component_id, ()), probe_health=probe_health,
                include_configuration=include_configuration))
        return tuple(statuses)

    def configured_model_routes(self) -> list[dict[str, Any]]:
        routes = []
        # Discovery is a hot read path.  Publication truth is derived from the
        # durable generation plus exact contained-process identity; it must not
        # serially call every private worker's health endpoint.
        for status in self.list_status(probe_health=False, include_configuration=True):
            if not status["published"]:
                continue
            routes.append(
                {
                    "route_ref": status["route_ref"],
                    "provider_id": "agent-rocko-local",
                    "model": status["served_model_id"],
                    "privacy": "local",
                    "transport": "OpenAICompatiblePrivateWorker",
                    "supported_roles": list(status["supported_roles"]),
                    "capacity": status["capacity"],
                    **local_route_tools(InferenceModelLaunchConfiguration.from_dict(status["configuration"])),
                }
            )
        return routes

    def model_route_display_metadata(self):
        # Never present the shared total as each sequence's usable window.
        result = {}
        for status in self.list_status(probe_health=False):
            tokens = status.get("request_context_tokens")
            if status["published"] and type(tokens) is int and tokens >= 512:
                result[status["route_ref"]] = {
                    "context_tokens": tokens,
                    "context_budget_source": ("loaded_per_sequence" if status.get("context_readback") is not None
                                              else "configured_per_sequence"),
                }
        return result

    def _remember_prompt_counter_binding(self, binding, record, configuration):
        """Cache only an already-fenced execution owner; caller holds the lock."""
        from .native_prompt_count import qualified_counter
        supervisor = self._supervisors.get(binding.instance_id)
        if qualified_counter(record, configuration) and supervisor is not None:
            identity = (record['runtime_identity_sha256'], record['model_content_identity_sha256'])
            proof = (binding, identity, supervisor)
            if self._prompt_counter_bindings.get(binding.instance_id) != proof:
                self._prompt_counter_bindings[binding.instance_id] = proof
        else:
            self._prompt_counter_bindings.pop(binding.instance_id, None)

    def _prompt_counter_proof(self, binding):
        """In-memory fence only: no SQLite, lifecycle/lease reads or HTTP here."""
        proof = self._prompt_counter_bindings.get(binding.instance_id)
        marker = self._releasing_admissions.get(binding.instance_id)
        if (proof is None or proof[0] != binding
                or (marker is not None and marker[0] == binding.worker_generation)
                or self._disabled_prompt_counters.get(binding.instance_id) == binding.worker_generation
                or self._supervisors.get(binding.instance_id) is not proof[2]):
            return None
        return proof

    def supports_prompt_token_count(self, binding):
        with self._lock:
            return self._prompt_counter_proof(binding) is not None

    def measure_prompt_tokens(self, binding, request, *, cancellation=None, timeout_seconds=5):
        from .native_prompt_count import count_native_prompt
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        key = (binding.instance_id, binding.worker_generation)
        waiter = threading.Event()
        try:
            with self._lock:
                proof = self._prompt_counter_proof(binding)
                if proof is None or len(self._pending_prompt_counts.get(key, ())) >= 8:
                    return None
                self._pending_prompt_counts.setdefault(key, set()).add(waiter)
            class Interrupted:
                def is_set(self):
                    return waiter.is_set() or (cancellation is not None and cancellation.is_set())
            try:
                count = count_native_prompt(binding.route, request,
                    cancellation=Interrupted(), timeout_seconds=timeout_seconds)
            except ModelExecutionCancelled:
                if cancellation is not None and cancellation.is_set():
                    raise
                return None  # Confirmed release cancels only this optional read.
            with self._lock:
                if cancellation is not None and cancellation.is_set():
                    raise ModelExecutionCancelled()
                if waiter.is_set() or self._prompt_counter_proof(binding) is not proof:
                    return None
            return count
        except InferenceModelFleetError:
            return None
        finally:
            with self._lock:
                pending = self._pending_prompt_counts.get(key)
                if pending is not None:
                    pending.discard(waiter)
                    if not pending:
                        self._pending_prompt_counts.pop(key)

    def execution_binding(
        self,
        route_ref: str,
    ) -> InferenceModelFleetExecutionBinding:
        """Bind one currently published, generation-exact private route.

        The returned endpoint-bearing route stays inside the Python composition;
        public fleet/status projections remain endpoint-free. ``infer`` must receive
        the captured generation and configuration identity again so a lifecycle
        change between resolution and execution fails closed. Active health is
        checked once at execution time, outside the fleet-wide lifecycle lock.
        """

        def observe():
            record = self._record_for_route(route_ref)
            configuration, status, observed_supervisor = self._status_for_record(
                record, probe_health=False
            )
            return record, configuration, status, observed_supervisor

        with self._fenced_read(
            observe,
            route_selector=lambda observed: (observed[1].instance_id, observed[3]),
        ) as (record, configuration, status, _observed_supervisor):
            if not status["published"]:
                raise InferenceModelFleetGenerationChanged(
                    "local model route no longer names its exact published generation"
                )
            generation = status["worker_generation"]
            if (
                isinstance(generation, bool)
                or not isinstance(generation, int)
                or generation < 1
            ):
                raise InferenceModelFleetGenerationChanged(
                    "local model route has no exact worker generation"
                )
            if configuration.request_context_tokens < 512:
                raise InferenceModelFleetError(
                    "shared context must provide at least 512 tokens per concurrent slot"
                )
            request_context = (
                status.get("request_context_tokens") if configuration.engine in RUNTIME_CONTEXT_READBACK_ENGINES
                else configuration.request_context_tokens
            )
            if (
                isinstance(request_context, bool) or not isinstance(request_context, int)
                or not 512 <= request_context <= configuration.request_context_tokens
            ):
                raise InferenceModelFleetError("local model route has no valid runtime context readback")
            binding = InferenceModelFleetExecutionBinding(
                route_ref=configuration.route_ref,
                instance_id=configuration.instance_id,
                worker_generation=generation,
                configuration_sha256=record["configuration_sha256"],
                route=ModelRoute(
                    provider_id="agent-rocko-local",
                    endpoint=f"http://127.0.0.1:{configuration.port}/v1",
                    model=configuration.served_model_id,
                    privacy="local_only",
                    model_key=record["model_content_identity_sha256"],
                ),
                context_tokens=request_context,
            )
            self._remember_prompt_counter_binding(binding, record, configuration)
            return binding

    def _record_for_route(self, route_ref: str) -> dict[str, Any]:
        route_ref = _identity(route_ref, "route_ref")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT record_json FROM inference_model_routes ORDER BY instance_id"
            ).fetchall()
        if len(rows) > MAX_INFERENCE_MODEL_ROUTES:
            raise InferenceModelFleetError("model route inventory exceeds its bound")
        matches = [
            record
            for row in rows
            if (record := self._row_record(row)) is not None
            and record["route_ref"] == route_ref
        ]
        if len(matches) != 1:
            raise InferenceModelFleetRouteNotFound("model route is missing")
        return matches[0]

    @contextmanager
    def _fenced_read(
        self,
        read: Callable[[], Any],
        *,
        route_selector: Callable[[Any], tuple[str, Any]] | None = None,
    ) -> Iterator[Any]:
        """Run ``read`` without the fleet lock, then hold the lock over its result.

        Route, lifecycle, containment and lease reads can each wait on SQLite
        (busy_timeout 30 s), which would stall every local route behind one
        writer. Record saves and supervisor publications bump ``_route_revision``
        and ``_route_revisions[instance_id]`` under the lock. When ``route_selector``
        is given, unrelated route mutations do not force a retry or fallback under
        the fleet lock: only the exact route's revision and supervisor must match.
        After two raced attempts it runs under the lock, as before.
        """
        for _attempt in range(2):
            with self._lock:
                revision = self._route_revision
                route_revisions_map = self.__dict__.setdefault("_route_revisions", {})
                route_revisions = (
                    dict(route_revisions_map) if route_selector is not None else None
                )
            value = read()
            with self._lock:
                if route_selector is not None:
                    instance_id, observed_supervisor = route_selector(value)
                    assert route_revisions is not None
                    current_route_revisions = self.__dict__.setdefault("_route_revisions", {})
                    if (
                        current_route_revisions.get(instance_id)
                        == route_revisions.get(instance_id)
                        and self._supervisors.get(instance_id) is observed_supervisor
                        and (
                            self._route_revision == revision
                            or current_route_revisions != route_revisions
                        )
                    ):
                        yield value
                        return
                elif self._route_revision == revision:
                    yield value
                    return
        with self._lock:
            yield read()

    def _wait_for_inference_headroom(self, supervisor, *, cancellation, deadline, release_requested, admission_recovery=None, wait_for_recovery_capacity=False):
        """Wait for headroom and a recovery permit without claiming model work."""
        wait_until = min(deadline, time.monotonic() + LOCAL_MODEL_RESOURCE_WAIT_SECONDS)
        reported = False
        observation_error = None
        while True:
            self._check_admission_release(release_requested)
            if cancellation is not None and cancellation.is_set():
                raise ModelExecutionCancelled()
            try:
                reason = supervisor.inference_headroom(interrupted=lambda: (
                    release_requested.is_set()
                    or (cancellation is not None and cancellation.is_set())
                    or time.monotonic() >= wait_until
                ))
                observation_error = None
            except sqlite3.OperationalError as error:
                code = getattr(error, "sqlite_errorcode", None)
                if type(code) is not int or (code & 0xFF) not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                    raise InferenceModelFleetError("local model resource ownership check failed") from error
                observation_error = error
                reason = "resource ownership check temporarily busy; no model work started"
            except (GlobalResourceLeaseRejected, InferenceModelWorkerConflict) as error:
                raise InferenceModelFleetGenerationChanged(
                    "local model resource ownership changed during its pressure check"
                ) from error
            self._check_admission_release(release_requested)
            if cancellation is not None and cancellation.is_set():
                raise ModelExecutionCancelled()
            # Unavailable observations still block dispatch below, but cannot
            # establish a new pressure episode or extend its recovery hold.
            measured_pressure = reason is not None and reason.startswith((
                "host_pressure_cpu:", "host_pressure_ram:", "host_pressure_commit:", "host_pressure_vram:",
            ))
            if admission_recovery is not None and (reason is None or measured_pressure):
                with self._lock:
                    admission_recovery.observe(pressured=reason is not None, now=time.monotonic())
            if time.monotonic() >= wait_until:
                raise InferenceModelFleetBusy(
                    "local model request has not started; resource wait expired: "
                    + (reason or "resource observation exceeded its wait budget")
                ) from observation_error
            if reason is None:
                if admission_recovery is None or not wait_for_recovery_capacity:
                    return False
                with self._lock:
                    self._check_admission_release(release_requested)
                    if cancellation is not None and cancellation.is_set():
                        raise ModelExecutionCancelled()
                    if time.monotonic() >= wait_until:
                        raise InferenceModelFleetBusy("local model request has not started; resource wait expired: recovery capacity")
                    if admission_recovery.acquire():
                        return True
                # Pressure may clear before its reduced concurrency limit
                # has room. Share the same finite wait, not a model retry.
                reason = "resource_recovery: waiting for active work or fresh recovery capacity"
            if not reported:
                self._emit(
                    level="INFO", event_type="inference.fleet.invoke.waiting_for_resources",
                    message="Waiting briefly for fresh system headroom before local inference.",
                    correlation={"instance_id": supervisor.configuration.instance_id},
                    details={"reason": reason[:512]}, outcome="waiting",
                )
                reported = True
            next_probe = min(wait_until, time.monotonic() + 1.0)
            while time.monotonic() < next_probe:
                self._check_admission_release(release_requested)
                if cancellation is not None and cancellation.is_set():
                    raise ModelExecutionCancelled()
                time.sleep(min(0.05, max(0, next_probe - time.monotonic())))
            if time.monotonic() >= wait_until:
                raise InferenceModelFleetBusy(
                    "local model request has not started; resource wait expired: " + reason
                ) from observation_error

    def recorded_route(self, route_ref):
        """The configured inference key without health probes or loading."""
        try:
            record = self._record_for_route(route_ref)
        except InferenceModelFleetRouteNotFound:
            return None
        config = InferenceModelLaunchConfiguration.from_dict(record["configuration"])
        return ModelRoute("agent-rocko-local", f"http://127.0.0.1:{config.port}/v1", config.served_model_id)

    def infer(
        self,
        route_ref: str,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None = None,
        **options: Any,
    ) -> InferenceModelFleetInvocation:
        """Invoke one published route, taking a turn in its line while every slot is in use."""

        record = self._record_for_route(route_ref)
        configuration = InferenceModelLaunchConfiguration.from_dict(record["configuration"])
        instance_id = configuration.instance_id
        route = ModelRoute("agent-rocko-local", f"http://127.0.0.1:{configuration.port}/v1",
                           configuration.served_model_id)
        from .model_request_context import freeze_route_bytes_per_token, route_bytes_per_token
        with freeze_route_bytes_per_token(route, route_bytes_per_token(route)):
            return self.route_line.attempt(
                instance_id,
                cancellation=cancellation,
                busy=InferenceModelFleetSlotBusy,
                ready=lambda: self._route_has_slot(instance_id),
                call_timeout_seconds=LOCAL_MODEL_INFERENCE_TIMEOUT_SECONDS,
                call=lambda entered: self._infer_now(
                    route_ref, request, cancellation=cancellation, on_slot=entered, **options),
            )

    def _route_has_slot(self, instance_id: str) -> bool:
        """False only while every slot is in use. `_infer_now` makes every real refusal."""

        slot = self._route_slots.get(instance_id)
        if slot is None:
            return True
        if slot.acquire(blocking=False):
            slot.release()
            return True
        return False

    def _infer_now(
        self,
        route_ref: str,
        request: ModelRequest,
        *,
        idempotency_scope: str,
        expected_worker_generation: int | None = None,
        expected_configuration_sha256: str | None = None,
        wait_for_recovery_capacity: bool = False,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        on_slot: Callable[[], None] | None = None,
    ) -> InferenceModelFleetInvocation:
        """Invoke one published route without exposing its private listener."""

        if type(wait_for_recovery_capacity) is not bool:
            raise TypeError("wait_for_recovery_capacity must be boolean")
        if not isinstance(request, ModelRequest):
            raise TypeError("request must be ModelRequest")
        idempotency_scope = _identity(idempotency_scope, "idempotency_scope")
        if expected_worker_generation is not None and (
            isinstance(expected_worker_generation, bool)
            or not isinstance(expected_worker_generation, int)
            or expected_worker_generation < 1
        ):
            raise InferenceModelFleetError("expected_worker_generation is invalid")
        if expected_configuration_sha256 is not None:
            expected_configuration_sha256 = _sha256(
                expected_configuration_sha256,
                "expected_configuration_sha256",
            )
        # A check-only bind: it changes nothing, and the claim below re-fences
        # every bound value under the lock, so its SQLite reads take no lock.
        record = self._record_for_route(route_ref)
        if (
            expected_worker_generation is not None
            and record["worker_generation"] != expected_worker_generation
        ) or (
            expected_configuration_sha256 is not None
            and record["configuration_sha256"] != expected_configuration_sha256
        ):
            raise InferenceModelFleetGenerationChanged(
                "local model route changed after dispatch resolution"
            )
        configuration, status, _observed_supervisor = self._status_for_record(
            record, probe_health=False
        )
        if not status["published"]:
            raise InferenceModelFleetGenerationChanged(
                "local model route no longer names its exact published generation"
            )
        bound_worker_generation = record["worker_generation"]
        bound_configuration_sha256 = record["configuration_sha256"]
        bound_launch_contract_sha256 = record.get("launch_contract_sha256")

        # A private-worker health request can take up to its transport timeout.
        # Never serialize unrelated route/lifecycle work behind that I/O.  The
        # generation and configuration are re-fenced under the lock below, so
        # a route change during the single probe cannot enter execution.
        health = self.status(configuration.instance_id, probe_health=True)
        if (
            health["published"] is not True
            or health["worker_generation"] != bound_worker_generation
            or health["configuration_sha256"] != bound_configuration_sha256
        ):
            raise InferenceModelFleetGenerationChanged(
                "local model route changed during its execution health check"
            )
        if health["active_health"] is not True:
            raise InferenceModelFleetUnhealthy(
                "local model route is not actively healthy"
            )
        request_context = (health.get("request_context_tokens") if configuration.engine in RUNTIME_CONTEXT_READBACK_ENGINES
                           else configuration.request_context_tokens)
        if type(request_context) is not int or not 512 <= request_context <= configuration.request_context_tokens:
            raise InferenceModelFleetGenerationChanged("local route context is no longer verified")
        image_request = any(message.image_artifact_ids for message in request.messages)
        if image_request and not health.get("projector", {}).get("runtime_vision_verified"):
            raise InferenceModelFleetError("image requests require a runtime-verified vision route")

        # Canonical size validation can fail. Do it before owning a permit,
        # outside the fleet lock, so rejected requests cannot leak capacity.
        operation_id = request.request_id
        request_sha256 = hashlib.sha256(
            _invocation_bytes(
                {
                    "route_ref": configuration.route_ref,
                    "request": request.as_dict(),
                }
            )
        ).hexdigest()

        def observe_claim():
            record = self._record_for_route(route_ref)
            if (
                record["worker_generation"] != bound_worker_generation
                or record.get("launch_contract_sha256") != bound_launch_contract_sha256
                or record["configuration_sha256"] != bound_configuration_sha256
                or (
                    expected_worker_generation is not None
                    and record["worker_generation"] != expected_worker_generation
                )
                or (
                    expected_configuration_sha256 is not None
                    and record["configuration_sha256"] != expected_configuration_sha256
                )
            ):
                raise InferenceModelFleetGenerationChanged(
                    "local model route changed after its execution health check"
                )
            configuration, status, observed_supervisor = self._status_for_record(
                record, probe_health=False
            )
            return record, configuration, status, observed_supervisor

        with self._fenced_read(
            observe_claim,
            route_selector=lambda observed: (observed[1].instance_id, observed[3]),
        ) as (record, configuration, status, _observed_supervisor):
            if not status["published"]:
                raise InferenceModelFleetGenerationChanged(
                    "local model route no longer names its exact published generation"
                )
            release_marker = self._releasing_admissions.get(configuration.instance_id)
            if release_marker is not None and release_marker[0] == bound_worker_generation:
                raise InferenceModelFleetBusy("local model release is in progress; no new request admitted")
            slot = self._route_slots.setdefault(
                configuration.instance_id,
                threading.BoundedSemaphore(configuration.capacity),
            )
            bound_supervisor = self._supervisors.get(configuration.instance_id)
            if not slot.acquire(blocking=False):
                raise InferenceModelFleetSlotBusy(
                    "local model route has no immediately available execution slot"
                )
            active_invocations = self._active_invocations_by_instance.get(
                configuration.instance_id, 0
            )
            if active_invocations >= configuration.capacity:
                slot.release()
                raise InferenceModelFleetError(
                    "local model route occupancy differs from its capacity gate"
                )
            self._active_invocations_by_instance[configuration.instance_id] = (
                active_invocations + 1
            )
            admission_key = (configuration.instance_id, bound_worker_generation)
            release_requested = threading.Event()
            self._pending_inference_admissions.setdefault(admission_key, set()).add(release_requested)
            recovery_entry = self._admission_recovery.get(configuration.instance_id)
            if recovery_entry is None or recovery_entry[:2] != (bound_worker_generation, bound_configuration_sha256):
                recovery_entry = (bound_worker_generation, bound_configuration_sha256,
                                  ResourceAdmissionRecovery(configuration.capacity))
                self._admission_recovery[configuration.instance_id] = recovery_entry
            admission_recovery = recovery_entry[2]
            dispatch_permit = False
        try:
            if on_slot is not None:
                on_slot()
            inference_deadline = time.monotonic() + LOCAL_MODEL_INFERENCE_TIMEOUT_SECONDS
            identity = dict(
                idempotency_scope=idempotency_scope,
                request_id=request.request_id,
                route_ref=configuration.route_ref,
                request_sha256=request_sha256,
            )
            guarded = self.resource_broker.pressure_guard is not None
            # A completed result does not allocate more model work. Check it
            # without claiming a new request or holding a write transaction.
            prior = self._begin_invocation(**identity, read_only=True)
            if prior is None and guarded:
                if cancellation is not None and cancellation.is_set():
                    raise ModelExecutionCancelled()
                with self._lock:
                    supervisor = self._supervisors.get(configuration.instance_id)
                if supervisor is None:
                    raise InferenceModelFleetGenerationChanged("local model supervisor is unavailable")
                dispatch_permit = self._wait_for_inference_headroom(
                    supervisor, cancellation=cancellation, deadline=inference_deadline,
                    release_requested=release_requested, admission_recovery=admission_recovery,
                    wait_for_recovery_capacity=wait_for_recovery_capacity,
                )
                # Check-only: the post-claim observation below re-fences all of
                # this under the lock, so these SQLite reads take no lock.
                current = self._record_for_route(route_ref)
                _, current_pressure_status, _ = self._status_for_record(current, probe_health=False)
                if (current["worker_generation"] != bound_worker_generation
                        or current.get("launch_contract_sha256") != bound_launch_contract_sha256
                        or current["configuration_sha256"] != bound_configuration_sha256
                        or self._supervisors.get(configuration.instance_id) is not supervisor
                        or not current_pressure_status["published"]):
                    raise InferenceModelFleetGenerationChanged(
                        "local model route changed during its pressure check"
                    )
            with self._lock:
                if prior is None:
                    self._check_admission_release(release_requested)
                    if not dispatch_permit and not admission_recovery.acquire():
                        raise InferenceModelFleetBusy(
                            "local model request has not started; concurrency is temporarily reduced "
                            "while system headroom recovers; retry after active work finishes"
                        )
                    dispatch_permit = True
                # Protect the claiming phase before releasing the owner lock.
                # SQL may wait for a writer; status and release must not wait
                # on this lock, while release still sees an active invocation.
                self._finish_pending_admission(admission_key, release_requested)
            if prior is None:
                prior = self._begin_invocation(**identity)
            if prior is not None:
                self._emit(
                    level="INFO",
                    event_type="inference.fleet.invoke.replayed",
                    message="Replayed one completed local model-route invocation.",
                    correlation={
                        "instance_id": configuration.instance_id,
                        "operation_id": operation_id,
                    },
                    details={"route_ref": configuration.route_ref},
                    outcome="replayed",
                )
                return InferenceModelFleetInvocation(prior, replayed=True)
            self._emit(
                level="INFO",
                event_type="inference.fleet.invoke.started",
                message="Started one bounded local model-route invocation.",
                correlation={
                    "instance_id": configuration.instance_id,
                    "operation_id": operation_id,
                },
                details={"route_ref": configuration.route_ref},
                outcome="started",
            )
            try:
                # A durable claim can wait on another SQLite writer. Recheck
                # the exact owner after that wait, before private dispatch.
                # Keep this inside the terminal-receipt failure boundary.
                if cancellation is not None and cancellation.is_set():
                    raise ModelExecutionCancelled()
                # Durable/lifecycle/lease reads may wait. Claiming occupancy
                # already prevents normal release; don't hold the owner lock
                # across these observations. Re-fence the observed generation
                # and the exact in-memory owner/slot after the reads complete.
                def observe_response(observation):
                    self._emit(
                        level="INFO", event_type="inference.fleet.response_observation",
                        message="Local engine reported optional response counters and timings.",
                        correlation={"instance_id": configuration.instance_id,
                                     "operation_id": operation_id, "request_id": request.request_id},
                        details={"engine": configuration.engine,
                                 "runtime_build": configuration.runtime_build,
                                 "worker_generation": bound_worker_generation,
                                 "configuration_sha256": bound_configuration_sha256,
                                 "launch_contract_sha256": bound_launch_contract_sha256,
                                 "request_sha256": request_sha256,
                                 "observation": observation},
                        outcome="observed",
                    )

                counter_binding = InferenceModelFleetExecutionBinding(
                    route_ref=configuration.route_ref, instance_id=configuration.instance_id,
                    worker_generation=bound_worker_generation,
                    configuration_sha256=bound_configuration_sha256,
                    route=ModelRoute('agent-rocko-local', f'http://127.0.0.1:{configuration.port}/v1',
                        configuration.served_model_id, 'local_only', model_key=record['model_content_identity_sha256']),
                    context_tokens=request_context)
                with self._lock:
                    self._remember_prompt_counter_binding(counter_binding, record, configuration)
                measured = []
                def count_prompt(candidate, **kwargs):
                    count = self.measure_prompt_tokens(counter_binding, candidate, **kwargs)
                    if count is not None:
                        measured.append(count)
                    return count
                adapter = OpenAICompatibleModelAdapter(
                    ModelRoute(
                        provider_id="agent-rocko-local",
                        endpoint=f"http://127.0.0.1:{configuration.port}/v1",
                        model=configuration.served_model_id,
                        privacy="local_only",
                        model_key=record["model_content_identity_sha256"],
                    ),
                    timeout_seconds=(max(0.001, inference_deadline - time.monotonic())
                                     if guarded else LOCAL_MODEL_INFERENCE_TIMEOUT_SECONDS),
                    context_tokens=request_context,
                    **({"response_observer": observe_response} if self.operation_log is not None else {}),
                    **({"image_artifact_store": self.model_resolver.artifact_store} if image_request else {}),
                    **({'prompt_token_counter': count_prompt}
                       if self.supports_prompt_token_count(counter_binding) else {}),
                )
                try:  # thinkfit1: this ready engine's honoured thinking forms, from its start's probe.
                    from .model_request_context import _limits_root
                    from .model_thinking import forms_from_verdict, text_tags_from_verdict
                    from .route_tools import local_tools_key, thinking_verdict
                    adapter.ready_known = True
                    verdict = thinking_verdict(_limits_root(), local_tools_key(configuration.semantic_sha256))
                    if verdict is not None:
                        adapter.thinking_forms = forms_from_verdict(verdict)
                        adapter.text_thinking_tags = text_tags_from_verdict(verdict)
                except Exception as noted:
                    note_failure("inference.fleet.thinking_forms_read_failed",
                                 "The learned thinking answer for this local model could not be read in full; whatever was not read was left at the model's default thinking.",
                                 component="inference_model_fleet",
                                 error=noted, code="thinking_forms_unreadable",
                                 correlation={"instance_id": configuration.instance_id, "operation_id": operation_id})
                    pass
                # W19.5 review3 P2-4: run the final per-route revision fence AFTER adapter preparation and claim
                # dispatch atomically under self._lock so shutdown cannot move this generation to "stopping" in
                # between the check and adapter.execute(); shutdown honors this claim and signals cancellation.
                def observe_dispatch():
                    rec = self._record_for_route(route_ref)
                    _, st, obs_sup = self._status_for_record(rec, probe_health=False)
                    return rec, st, obs_sup

                dispatch_claimed = False
                route_shutdown_event: threading.Event | None = None
                with self._fenced_read(
                    observe_dispatch,
                    route_selector=lambda observed: (configuration.instance_id, observed[2]),
                ) as (current, current_status, _obs_dispatch_sup):
                    if cancellation is not None and cancellation.is_set():
                        raise ModelExecutionCancelled()
                    shutting_down = self.__dict__.setdefault("_shutting_down_instances", set())
                    shutdown_events = self.__dict__.setdefault("_route_shutdown_events", {})
                    if (
                        configuration.instance_id in shutting_down
                        or current["state"] != "ready"
                        or current["worker_generation"] != bound_worker_generation
                        or current.get("launch_contract_sha256") != bound_launch_contract_sha256
                        or current["configuration_sha256"] != bound_configuration_sha256
                        or current_status["worker_generation"] != bound_worker_generation
                        or current_status["configuration_sha256"] != bound_configuration_sha256
                        or self._supervisors.get(configuration.instance_id) is not bound_supervisor
                        or self._route_slots.get(configuration.instance_id) is not slot
                        or not current_status["published"]
                    ):
                        raise InferenceModelFleetGenerationChanged(
                            "local model route changed during its durable invocation claim"
                        )
                    dispatched = self.__dict__.setdefault("_dispatched_invocations", {})
                    dispatched[configuration.instance_id] = (
                        dispatched.get(configuration.instance_id, 0) + 1
                    )
                    route_shutdown_event = shutdown_events.setdefault(
                        configuration.instance_id, threading.Event()
                    )
                    dispatch_claimed = True
                try:
                    effective_cancellation = cancellation
                    if route_shutdown_event is not None:
                        from .model_cancellation import CombinedCancellationSignal
                        effective_cancellation = (
                            CombinedCancellationSignal(cancellation, route_shutdown_event)
                            if cancellation is not None
                            else route_shutdown_event
                        )
                    result = adapter.execute(
                        request,
                        cancellation=effective_cancellation,
                        on_stream_event=on_stream_event,
                    )
                finally:
                    if dispatch_claimed:
                        with self._lock:
                            dispatched = self.__dict__.setdefault("_dispatched_invocations", {})
                            remaining_dispatches = dispatched.get(configuration.instance_id, 1) - 1
                            if remaining_dispatches <= 0:
                                dispatched.pop(configuration.instance_id, None)
                            else:
                                dispatched[configuration.instance_id] = remaining_dispatches
                            drained = self.__dict__.get("_dispatch_drained")
                            if drained is not None:
                                drained.notify_all()
                if measured and result.usage is not None and measured[-1] != result.usage.prompt_tokens:
                    with self._lock:
                        self._disabled_prompt_counters[configuration.instance_id] = bound_worker_generation
                    self._emit(level='WARNING', event_type='inference.fleet.prompt_count_mismatch',
                        message='Optional prompt count differed from generation usage; estimates restored for this model load.',
                        correlation={'instance_id': configuration.instance_id, 'operation_id': operation_id},
                        details={'worker_generation': bound_worker_generation,
                                 'counted_tokens': measured[-1], 'usage_tokens': result.usage.prompt_tokens},
                        outcome='disabled')
            except BaseException as error:
                try:
                    self._fail_invocation(
                        idempotency_scope=idempotency_scope,
                        request_id=request.request_id,
                        request_sha256=request_sha256,
                    )
                except Exception as receipt_error:
                    raise InferenceModelFleetError(
                        "model invocation failed without a durable terminal receipt"
                    ) from receipt_error
                failed_details = _invoke_failed_details(error)
                if self._emit(
                    level="ERROR",
                    event_type=INVOKE_FAILED_ROW,
                    message="Local model-route invocation failed.",
                    correlation={
                        "instance_id": configuration.instance_id,
                        "operation_id": operation_id,
                    },
                    details=failed_details,
                    outcome="failed",
                ):
                    _mark_invoke_failed(error, failed_details)
                raise
            try:
                self._complete_invocation(
                    idempotency_scope=idempotency_scope,
                    request_id=request.request_id,
                    request_sha256=request_sha256,
                    result=result,
                )
            except Exception as receipt_error:
                raise InferenceModelFleetError(
                    "model invocation completed without a durable result receipt; automatic replay is refused"
                ) from receipt_error
            self._emit(
                level="INFO",
                event_type="inference.fleet.invoke.completed",
                message="Completed one bounded local model-route invocation.",
                correlation={
                    "instance_id": configuration.instance_id,
                    "operation_id": operation_id,
                },
                details={
                    "response_bytes": result.response_bytes,
                    "stream_event_count": result.stream_event_count,
                },
                outcome="succeeded",
            )
            return InferenceModelFleetInvocation(result, replayed=False)
        finally:
            with self._lock:
                self._last_inference_activity[configuration.instance_id] = time.monotonic()
                if dispatch_permit:
                    admission_recovery.release()
                self._finish_pending_admission(admission_key, release_requested)
                active_invocations = self._active_invocations_by_instance.get(
                    configuration.instance_id, 0
                )
                if active_invocations < 1:
                    # Never mask the provider or durable-receipt outcome from a
                    # cleanup path.  Releasing the exact capacity permit is
                    # still mandatory; the impossible counter drift is made
                    # conspicuous for diagnosis without retaining capacity.
                    _LOGGER.critical(
                        "local model route occupancy was lost during execution: %s",
                        configuration.instance_id,
                    )
                    self._active_invocations_by_instance.pop(
                        configuration.instance_id, None
                    )
                elif active_invocations == 1:
                    self._active_invocations_by_instance.pop(
                        configuration.instance_id, None
                    )
                else:
                    self._active_invocations_by_instance[configuration.instance_id] = (
                        active_invocations - 1
                    )
                slot.release()
            self.route_line.released()

    def reconcile(self) -> Mapping[str, Any]:
        """Prepare cold recovery without blocking unrelated fleet operations."""

        with self._lock, self._process_lock():
            candidates = {}
            cold = []
            for status in self.list_status():
                if status["state"] not in {
                    "starting", "ready", "cleanup_incomplete", "stopping", "stop_failed",
                }:
                    continue
                instance_id = str(status["instance_id"])
                record = self._get_record(instance_id)
                if record is not None:
                    candidates[instance_id] = record
                    if (record["state"] in {"starting", "ready"}
                            and instance_id not in self._supervisors):
                        cold.append(instance_id)
        # An unadopted instance has no supervisor/resource proof and remains
        # unpublished. Existing live supervisors keep the prior locked path.
        # Do not make model hashing hold both fleet locks during cold startup.
        prepared = {}
        for instance_id in cold:
            try:
                configuration = InferenceModelLaunchConfiguration.from_dict(
                    candidates[instance_id]["configuration"]
                )
                runtime = self.runtime_resolver.resolve(configuration)
                model = self.model_resolver.resolve(configuration)
                prepared[instance_id] = (runtime, model, None)
            except Exception as error:
                prepared[instance_id] = (None, None, error)
        failures = []
        try:
            with self._lock, self._process_lock():
                return self._reconcile_locked(candidates, prepared, failures)
        finally:
            # The notes are written here, after both locks are released.
            for failed_id, stop_failed, failure in failures:
                if stop_failed:
                    note_failure("inference.fleet.recovery_stop_failed",
                                 "A local model route could not be recovered or stopped after the restart; its route is marked cleanup incomplete.",
                                 component="inference_model_fleet",
                                 error=failure, code="model.recovery_failed",
                                 correlation={"instance_id": failed_id})
                else:
                    note_failure("inference.fleet.recovery_failed",
                                 "A local model route could not be recovered or cleaned up after the restart; AR is trying to stop it instead.",
                                 component="inference_model_fleet",
                                 error=failure, code="model_recovery_failed",
                                 correlation={"instance_id": failed_id})

    def _reconcile_locked(self, candidates, prepared, failures=None) -> Mapping[str, Any]:
        adopted: list[str] = []
        cleaned: list[str] = []
        failed: list[str] = []
        for instance_id, expected_record in candidates.items():
            record = self._get_record(instance_id)
            # Compare the whole durable record, including configuration,
            # generation, timestamps and release intent. Superseded success OR
            # failure must not adopt, stop or overwrite a newer lifecycle.
            if record != expected_record or (
                instance_id in prepared and instance_id in self._supervisors
            ) or instance_id in self._ready_starts:  # S2-P2-02: a load is starting this route's supervisor.
                continue
            configuration = InferenceModelLaunchConfiguration.from_dict(
                record["configuration"]
            )
            try:
                # Recovery follows durable intent; the public projection cannot
                # publish a surviving process until its supervisor adopts H2.
                if record["state"] in {"starting", "ready"}:
                    if instance_id in prepared:
                        runtime, model, error = prepared[instance_id]
                        if error is not None:
                            raise error
                    else:
                        runtime = self.runtime_resolver.resolve(configuration)
                        model = self.model_resolver.resolve(configuration)
                    if (
                        runtime.runtime_identity_sha256
                        != record["runtime_identity_sha256"]
                        or model.content_identity_sha256
                        != record["model_content_identity_sha256"]
                        or (model.draft.content_identity_sha256 if model.draft else None)
                        != record.get("draft_model_content_identity_sha256")
                    ):
                        raise InferenceModelFleetConflict(
                            "resolved runtime, model or draft proof drifted during recovery"
                        )
                    if record.get("launch_contract_sha256") != self._launch_contract_sha256(configuration, runtime, model):
                        raise InferenceModelFleetConflict(
                            "compiled launch differs or was not recorded; cannot adopt surviving worker")
                    self._claim_native_runtime_use(record, configuration, runtime)
                    supervisor = self._supervisor(configuration, runtime, model)
                    worker = supervisor.adopt_existing()
                    record.update(
                        {
                            "state": "ready",
                            "worker_generation": worker["generation"],
                            "failure_code": None,
                            "updated_at_ns": max(time.time_ns(), 1),
                            "loaded_at_ns": record["loaded_at_ns"]
                            or max(time.time_ns(), 1),
                        }
                    )
                    self._save_record(record)
                    self._supervisors[instance_id] = supervisor
                    self._route_slots.setdefault(
                        instance_id,
                        threading.BoundedSemaphore(configuration.capacity),
                    )
                    adopted.append(instance_id)
                else:
                    self._fallback_stop(configuration)
                    self._remove_artifact_reference(configuration)
                    now = max(time.time_ns(), 1)
                    record.update(
                        {
                            "state": "stopped",
                            "failure_code": None,
                            "updated_at_ns": now,
                            "released_at_ns": now,
                        }
                    )
                    self._save_record(record)
                    cleaned.append(instance_id)
                    self._route_slots.pop(instance_id, None)
                    self._admission_recovery.pop(instance_id, None)
                    self._active_invocations_by_instance.pop(instance_id, None)
            except Exception as noted:
                # No survivor to adopt is the usual outcome of a restart, not a failure.
                if failures is not None and not isinstance(noted, InferenceModelWorkerConflict):
                    failures.append((instance_id, False, noted))
                try:
                    self._fallback_stop(configuration)
                    self._remove_artifact_reference(configuration)
                    now = max(time.time_ns(), 1)
                    record.update(
                        {
                            "state": "stopped",
                            "failure_code": None,
                            "updated_at_ns": now,
                            "released_at_ns": now,
                        }
                    )
                    self._save_record(record)
                    cleaned.append(instance_id)
                    self._route_slots.pop(instance_id, None)
                    self._admission_recovery.pop(instance_id, None)
                    self._active_invocations_by_instance.pop(instance_id, None)
                except Exception as stop_failure:
                    if failures is not None:
                        failures.append((instance_id, True, stop_failure))
                    record.update(
                        {
                            "state": "cleanup_incomplete",
                            "failure_code": "model.recovery_failed",
                            "updated_at_ns": max(time.time_ns(), 1),
                        }
                    )
                    self._save_record(record)
                    failed.append(instance_id)
        return {
            "schema_version": INFERENCE_MODEL_FLEET_SCHEMA_VERSION,
            "adopted_instance_ids": adopted,
            "cleaned_instance_ids": cleaned,
            "failed_instance_ids": failed,
        }

    def shutdown(self) -> Mapping[str, Any]:
        stopped: list[str] = []
        failed: list[str] = []
        for status in self.list_status():
            if status["state"] == "stopped":
                continue
            instance_id = str(status["instance_id"])
            with self._lock, self._process_lock():
                record = self._get_record(instance_id)
                if record is None or record["state"] == "stopped":
                    continue
                configuration = InferenceModelLaunchConfiguration.from_dict(
                    record["configuration"]
                )
                self.__dict__.setdefault("_shutting_down_instances", set()).add(instance_id)
                shutdown_event = self.__dict__.setdefault("_route_shutdown_events", {}).setdefault(
                    instance_id, threading.Event()
                )
                shutdown_event.set()
                record.update(
                    {
                        "state": "stopping",
                        "release_operation_id": "product-shutdown",
                        "failure_code": None,
                        "updated_at_ns": max(time.time_ns(), 1),
                    }
                )
                self._save_record(record)
            try:
                # Honor any dispatch claim already admitted before shutdown entered: give it a brief bounded
                # window to observe cancellation/finish before tearing down the worker process.
                with self._lock:
                    drained = self.__dict__.setdefault(
                        "_dispatch_drained", threading.Condition(self._lock)
                    )
                    drain_deadline = time.monotonic() + 1.0
                    while self.__dict__.get("_dispatched_invocations", {}).get(instance_id, 0) > 0:
                        rem = drain_deadline - time.monotonic()
                        if rem <= 0:
                            break
                        drained.wait(rem)
                supervisor = self._supervisors.get(instance_id)
                if supervisor is not None:
                    supervisor.stop()
                else:
                    self._fallback_stop(configuration)
                self._remove_artifact_reference(configuration)
                release_native_runtime_use(record.get("native_runtime_use"))
                now = max(time.time_ns(), 1)
                with self._lock, self._process_lock():
                    current = self._get_record(instance_id)
                    if current is None:
                        raise InferenceModelFleetConflict(
                            "model route disappeared during product shutdown"
                        )
                    current.update(
                        {
                            "state": "stopped",
                            "failure_code": None,
                            "updated_at_ns": now,
                            "released_at_ns": now,
                        }
                    )
                    self._save_record(current)
                    self._supervisors.pop(instance_id, None)
                    self._route_slots.pop(instance_id, None)
                    self._admission_recovery.pop(instance_id, None)
                    self._active_invocations_by_instance.pop(instance_id, None)
                    self.__dict__.get("_shutting_down_instances", set()).discard(instance_id)
                    self.__dict__.get("_route_shutdown_events", {}).pop(instance_id, None)
                    stopped.append(instance_id)
            except Exception as primary_error:
                try:
                    self._fallback_stop(configuration)
                    self._remove_artifact_reference(configuration)
                    now = max(time.time_ns(), 1)
                    with self._lock, self._process_lock():
                        current = self._get_record(instance_id) or record
                        current.update(
                            {
                                "state": "stopped",
                                "failure_code": None,
                                "updated_at_ns": now,
                                "released_at_ns": now,
                            }
                        )
                        self._save_record(current)
                        self._supervisors.pop(instance_id, None)
                        self._route_slots.pop(instance_id, None)
                        self._admission_recovery.pop(instance_id, None)
                        self._active_invocations_by_instance.pop(instance_id, None)
                        self.__dict__.get("_shutting_down_instances", set()).discard(instance_id)
                        self.__dict__.get("_route_shutdown_events", {}).pop(instance_id, None)
                        stopped.append(instance_id)
                    self._emit(
                        level="WARNING",
                        event_type="inference.fleet.shutdown.recovered",
                        message=(
                            "Recovered model-route shutdown through exact fallback "
                            "cleanup."
                        ),
                        correlation={
                            "instance_id": instance_id,
                            "operation_id": "product-shutdown",
                        },
                        details={
                            "primary_error_type": type(primary_error).__name__,
                            "primary_error_message": str(primary_error)[:512],
                        },
                        outcome="succeeded",
                        durable=True,
                    )
                except Exception as fallback_error:
                    with self._lock, self._process_lock():
                        current = self._get_record(instance_id) or record
                        current.update(
                            {
                                "state": "stop_failed",
                                "failure_code": "model.shutdown_failed",
                                "updated_at_ns": max(time.time_ns(), 1),
                            }
                        )
                        self._save_record(current)
                    self._emit(
                        level="ERROR",
                        event_type="inference.fleet.shutdown.failed",
                        message="Model-route shutdown and exact fallback both failed.",
                        correlation={
                            "instance_id": instance_id,
                            "operation_id": "product-shutdown",
                        },
                        details={
                            "primary_error_type": type(primary_error).__name__,
                            "fallback_error_type": type(fallback_error).__name__,
                            "fallback_error_message": str(fallback_error)[:512],
                        },
                        outcome="failed",
                        durable=True,
                    )
                    failed.append(instance_id)
        if failed:
            raise InferenceModelFleetError(
                "model fleet shutdown left owned routes: " + ", ".join(failed)
            )
        return {
            "schema_version": INFERENCE_MODEL_FLEET_SCHEMA_VERSION,
            "stopped_instance_ids": stopped,
            "failed_instance_ids": [],
            "clean": True,
        }


class InferenceModelFleetShutdownParticipant:
    """Whole-product shutdown adapter for owned local model routes."""

    participant_id = "inference-model-fleet"

    def __init__(self, manager: InferenceModelFleetManager) -> None:
        if not isinstance(manager, InferenceModelFleetManager):
            raise TypeError("manager must be InferenceModelFleetManager")
        self.manager = manager

    def stop(self) -> Mapping[str, Any]:
        return self.manager.shutdown()


__all__ = [
    "INFERENCE_MODEL_FLEET_SCHEMA_VERSION",
    "InferenceModelFleetBusy",
    "InferenceModelFleetPreflightDeferred",
    "InferenceModelFleetConflict",
    "InferenceModelFleetError",
    "InferenceModelFleetExecutionBinding",
    "InferenceModelFleetGenerationChanged",
    "InferenceModelFleetInvocation",
    "InferenceModelFleetManager",
    "InferenceModelFleetRouteNotFound",
    "InferenceModelFleetShutdownParticipant",
    "InferenceModelFleetUnhealthy",
]
