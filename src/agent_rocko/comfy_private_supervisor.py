"""AR-owned private ComfyUI process launch, resource, and stop lifecycle."""

from __future__ import annotations

import os
import hashlib
import json
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import MappingProxyType
from typing import Any, IO

from .bounded_subprocess_output import BoundedSubprocessLogFile
from .group_launch import base_interpreter
from .comfy_start_options import normalize_startup_options, startup_args, validate_installed_flags
from .comfy_extensions import ComfyExtensionInventory
from .comfy_extension_catalog import ComfyExtensionCatalog
from .comfy_model_catalog import ComfyModelCatalog
from .gpu_inventory import observe_nvidia_devices
from .comfy_output_ownership import MAX_OWNED_OUTPUTS, output_prefix, owned_output
from .comfy_api import ComfyApiError, ComfyPrivateApiClient, ComfyPrivateInstance
from .comfy_input_media import COMFY_INPUT_SUFFIXES
from .comfy_bridge import ComfyBridge
from .comfy_custom_node_payload import (
    ComfyCustomNodePayloadError,
    qualified_comfy_custom_node_directory,
)
from .distro_containment import ContainedProcessRecord, DistroProcessContainment
from .global_resource_broker import GlobalResourceBroker
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceLeaseReceipt,
    GlobalResourceRequest,
)
from .operation_debug_log import OperationDebugLog
from .private_worker_lifecycle import (
    DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS,
    PrivateWorkerError,
    PrivateWorkerHeartbeat,
    PrivateWorkerLifecycleAuthority,
    PrivateWorkerSnapshot,
    comfyui_worker_definition,
)
from .product_source import resolve_product_source_root
from .runtime_limits import bounded_native_cpu_launch, _native_cpu_assignment
from .resource_contracts import AdmissionClass, ResourceVector
from .log_failure import failure_fields
from .log_failure_note import note_failure


COMFY_DEFAULT_PORT_MIN = 18388
COMFY_DEFAULT_PORT_MAX = 18399
COMFY_REQUIRED_FIELDS = ("instance_id", "port")  # imgfix4 (B): a start's configuration must name these.


def port_pool_words(port) -> str:
    """imgfix4 (B): a port outside the pool, refused with the pool's range and where it is listed."""
    return (f"Comfy port {port} is outside AR's managed private pool {COMFY_DEFAULT_PORT_MIN}-{COMFY_DEFAULT_PORT_MAX}; "
            "choose a free port in it (action=start_options lists the pool).")


COMFY_DEFAULT_STARTUP_TIMEOUT_SECONDS = 600.0
COMFY_RESOURCE_LEASE_DURATION_NS = 180 * 1_000_000_000
COMFY_VRAM_MODES = ("normal", "highvram", "lowvram", "novram", "cpu")
COMFY_PRECISIONS = ("auto", "fp16", "bf16", "fp32")
COMFY_PREVIEW_METHODS = ("auto", "none", "latent2rgb", "taesd")
_COMFY_INPUT_CHUNK_BYTES = 1024 * 1024
_COMFY_INPUT_BINDING_LIMIT = 4096
_HEX = frozenset("0123456789abcdef")


class ComfySupervisorError(RuntimeError):
    """Base error for AR-owned Comfy process lifecycle failures."""


class ComfyAdmissionRefused(ComfySupervisorError):
    """imgfix3 (A): AR's resource broker refused the start; `reason` is the broker's own reason (fixed kinds and
    counters, never a path or an address). Waiting may change it; the caller decides whether to ask again."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"Comfy resource admission was rejected: {reason}")


# STEP1-E part 4 (G1, G2 (i)): a refused admission is the broker's "not now". The service layer's
# capability.invoke.rejected row (resource, comfy.admission_refused) is the ONE counted row per refused request; this
# supervisor cannot know whether its caller asks again (cli_job_fabric's start loop decides). Its own row names the
# broker's reason word, only when it is one of the broker's known words (else ADMISSION_FALLBACK), and whether waiting
# can change it (cli_job_fabric.ADMISSION_WAITS, the loop's own rule); never the broker's free text.
ADMISSION_NOT_WAITING = frozenset({  # resource_authority, host_resource_pressure and global_resource_broker's words.
    "unknown_vram_device", "unknown_provider_slot", "duplicate_request_id", "unsupported_admission_class",
    "host_capacity_exceeded", "provider_quota_not_configured", "provider_token_quota_exceeded",
    "provider_cost_quota_exceeded", "resource_admission_rejected", "request_id_is_terminal"})
ADMISSION_FALLBACK = "admission_refused"


def admission_details(error: ComfyAdmissionRefused) -> dict:
    """The not_now row's details: the reason word and whether waiting can change it (never the message)."""
    from .cli_job_fabric import ADMISSION_WAITS
    word = str(error.reason).partition(":")[0].strip()
    if word in ADMISSION_WAITS:
        return {"reason": word, "waits_can_change": True}
    return {"reason": word if word in ADMISSION_NOT_WAITING else ADMISSION_FALLBACK, "waits_can_change": False}


class ComfyInstanceUnknownError(ComfySupervisorError):
    """No registered Comfy instance matches the requested stop identity."""


def _id(value: Any, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > 128
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
            for character in value
        )
    ):
        raise ValueError(f"{field} is invalid")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _link_like(path: Path) -> bool:
    try:
        observed = path.lstat()
    except FileNotFoundError:
        return False
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return stat.S_ISLNK(observed.st_mode) or bool(
        reparse and getattr(observed, "st_file_attributes", 0) & reparse
    )


def _sha256(value: Any, field: str = "sha256") -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in _HEX for character in value)
    ):
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    return value


def _owned_input_segment(operation_id: Any) -> str:
    if (
        not isinstance(operation_id, str)
        or not operation_id
        or len(operation_id.encode("utf-8")) > 192
        or any(ord(character) < 32 or ord(character) == 127 for character in operation_id)
    ):
        raise ValueError("operation_id is invalid")
    return "ar-" + hashlib.sha256(operation_id.encode("utf-8")).hexdigest()[:32]


def _gpu_uuid(value: Any) -> str:
    normalized = _id(value, "gpu UUID")
    if not normalized.startswith(("GPU-", "MIG-")):
        raise ValueError("GPU identity must be a stable NVIDIA UUID")
    return normalized


@dataclass(frozen=True)
class ComfyLaunchConfiguration:
    """Strict process options and H2 budgets for one ComfyUI instance."""

    instance_id: str
    port: int
    gpu_uuids: tuple[str, ...]
    vram_budget_mb_by_gpu: Mapping[str, int]
    cpu_memory_mb: int
    vram_mode: str = "normal"
    precision: str = "auto"
    preview_method: str = "auto"
    disable_pinned_memory: bool = False
    startup_options: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _id(self.instance_id, "instance_id")
        if isinstance(self.port, bool) or not isinstance(self.port, int):
            raise TypeError("Comfy port must be an integer")
        if not COMFY_DEFAULT_PORT_MIN <= self.port <= COMFY_DEFAULT_PORT_MAX:
            raise ValueError(port_pool_words(self.port))  # imgfix4 (B): the pool's range, and where it is listed.
        gpu_uuids = tuple(self.gpu_uuids)
        if len(gpu_uuids) > 16 or len(gpu_uuids) != len(set(gpu_uuids)):
            raise ValueError("Comfy GPU pool is duplicate or exceeds its bound")
        for value in gpu_uuids:
            _gpu_uuid(value)
        budgets = dict(self.vram_budget_mb_by_gpu)
        if set(budgets) != set(gpu_uuids):
            raise ValueError("Comfy VRAM budgets must exactly match the GPU pool")
        for key, value in budgets.items():
            _gpu_uuid(key)
            _positive(value, "VRAM budget")
        _positive(self.cpu_memory_mb, "cpu_memory_mb")
        if not gpu_uuids and self.vram_mode != "cpu":
            raise ValueError("No GPU was named for this Comfy start. Name a card in gpu_uuids with its "
                             "vram_budget_mb_by_gpu (action=start_options lists the cards and their free memory), "
                             "leave gpu_uuids out to let AR take the freest card, or ask for vram_mode cpu.")
        if self.vram_mode not in COMFY_VRAM_MODES:
            raise ValueError("Comfy vram_mode is unsupported; choose " + ", ".join(COMFY_VRAM_MODES))
        if self.precision not in COMFY_PRECISIONS:
            raise ValueError("Comfy precision is unsupported")
        if self.preview_method not in COMFY_PREVIEW_METHODS:
            raise ValueError("Comfy preview method is unsupported")
        if not isinstance(self.disable_pinned_memory, bool):
            raise TypeError("disable_pinned_memory must be boolean")
        object.__setattr__(self, "startup_options", MappingProxyType(normalize_startup_options(self.startup_options)))
        object.__setattr__(self, "gpu_uuids", gpu_uuids)
        object.__setattr__(self, "vram_budget_mb_by_gpu", budgets)

    @property
    def cpu_millicores(self) -> int:
        threads = self.startup_options.get("cpu_threads")
        return 500 if threads is None else threads * 1000

    def as_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "port": self.port,
            "gpu_uuids": list(self.gpu_uuids),
            "vram_budget_mb_by_gpu": dict(self.vram_budget_mb_by_gpu),
            "cpu_memory_mb": self.cpu_memory_mb,
            "vram_mode": self.vram_mode,
            "precision": self.precision,
            "preview_method": self.preview_method,
            "disable_pinned_memory": self.disable_pinned_memory,
            **({"startup_options": dict(self.startup_options)} if self.startup_options else {}),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ComfyLaunchConfiguration":
        check_launch_shape(value)  # imgfix4 (B) and fix round (1): one check, shared with the start action.
        fields = {key: item for key, item in value.items()
                  if not (key in ("gpu_uuids", "vram_budget_mb_by_gpu") and item is None)}
        fields.setdefault("gpu_uuids", ())
        fields.setdefault("vram_budget_mb_by_gpu", {})
        fields.setdefault("cpu_memory_mb", 4096)
        fields.setdefault("vram_mode", "normal")
        fields.setdefault("precision", "auto")
        fields.setdefault("preview_method", "auto")
        fields.setdefault("disable_pinned_memory", False)
        fields["gpu_uuids"] = tuple(fields["gpu_uuids"])
        return cls(**fields)


def check_launch_shape(value: Any) -> None:
    """imgfix4 (B), fix round (1)/(2): a start's configuration checked for its shape before anything reads it (the
    start action's saved-launch lookup and card choice, then from_dict), so a model only ever reads AR's words: an
    object; no unsupported field; instance_id and port present; gpu_uuids a list of GPU UUID texts (null: left out);
    vram_budget_mb_by_gpu an object (null: left out); startup_options an object. Every gpu_uuids entry is checked
    before anything hashes it."""
    if not isinstance(value, Mapping):
        raise TypeError("Comfy launch configuration must be an object")
    expected = set(ComfyLaunchConfiguration.__dataclass_fields__)
    if set(value) - expected:
        raise ValueError("Comfy launch configuration has unsupported fields: "
                         + ", ".join(sorted(str(key) for key in set(value) - expected))
                         + ". Advanced controls such as cpu_vae belong inside startup_options; "
                         "read action=start_options for supported controls.")
    missing = [name for name in COMFY_REQUIRED_FIELDS if name not in value]
    if missing:
        raise ValueError("Comfy launch configuration is missing " + " and ".join(missing) + ": instance_id is a "
                         "new name of your choosing (letters, digits, '.', '_' and '-'); port is a free port of "
                         f"AR's managed private pool {COMFY_DEFAULT_PORT_MIN}-{COMFY_DEFAULT_PORT_MAX} "
                         "(action=start_options lists the pool).")
    cards = value.get("gpu_uuids")
    if cards is not None:
        if not isinstance(cards, (list, tuple)):
            raise ValueError("Comfy gpu_uuids must be a list of GPU UUIDs (action=start_options lists the cards).")
        for card in cards:
            if not isinstance(card, str):
                raise ValueError("Comfy gpu_uuids must hold GPU UUID texts (action=start_options lists the cards).")
            _gpu_uuid(card)
    budgets = value.get("vram_budget_mb_by_gpu")
    # Its keys are already hashable (an object's keys); __post_init__ checks each as a GPU UUID and each value
    # as a positive whole number, in AR's words.
    if budgets is not None and not isinstance(budgets, Mapping):
        raise ValueError("Comfy vram_budget_mb_by_gpu must be an object.")
    if "startup_options" in value and not isinstance(value["startup_options"], Mapping):
        raise ValueError("Comfy startup_options must be an object.")


def shared_comfy_vram_reserve(configuration: ComfyLaunchConfiguration) -> float:
    """Translate device budgets to stock Comfy's single shared reserve."""
    if not configuration.gpu_uuids:
        return 0.0
    devices = {device["uuid"]: device for device in observe_nvidia_devices()}
    if set(configuration.gpu_uuids) - set(devices):
        raise ComfySupervisorError("Selected Comfy GPU is no longer available")
    floor = max(max(0, devices[gpu]["vram_total_mb"]
                    - configuration.vram_budget_mb_by_gpu[gpu]) / 1024
                for gpu in configuration.gpu_uuids)
    reserve = max(floor, configuration.startup_options.get("reserve_vram") or 0)
    if any(reserve * 1024 >= devices[gpu]["vram_total_mb"] for gpu in configuration.gpu_uuids):
        raise ComfySupervisorError(
            f"Comfy's shared {reserve:g} GiB reserve leaves no usable VRAM on a selected GPU. "
            "Use compatible device budgets (similar unused headroom), or a different GPU pool."
        )
    return reserve

COMFY_GPU_HEADROOM_MB = 1024  # gpufix1: left free on a card AR takes by itself.
COMFY_GPU_MIN_ROOM_MB = 2048  # gpufix1: a card with less room than this is not taken.


def comfy_gpu_choices(resource_broker=None) -> dict[str, Any]:
    """gpufix1: the cards as they are now, for start_options and for a start that names none. Each card: uuid, name,
    total and free VRAM, what AR's broker holds on it, and its room for a new worker (free memory, less what AR holds,
    less the headroom). A failed read says so in plain words; it is never an empty list that looks like no cards."""
    try:
        devices = observe_nvidia_devices()
    except Exception as error:
        return {"gpus": [], "gpu_read": "failed",
                "gpu_read_error": f"The GPU list could not be read ({type(error).__name__}); no card is known now."}
    held: dict[str, int] = {}
    if resource_broker is not None:
        try:
            for view in resource_broker.active_leases():
                for uuid, value in view.receipt.request.requested.vram_bytes_by_device.items():
                    held[uuid] = held.get(uuid, 0) + int(value) // (1024 * 1024)
        except Exception as error:
            return {"gpus": [], "gpu_read": "failed",
                    "gpu_read_error": f"What AR holds on each card could not be read ({type(error).__name__})."}
    gpus = []
    for device in devices:
        uuid, total, free = device["uuid"], int(device["vram_total_mb"]), int(device["vram_free_mb"])
        held_mb = held.get(uuid, 0)
        gpus.append({"uuid": uuid, "name": str(device.get("name") or ""), "vram_total_mb": total,
                     "vram_free_mb": free, "held_by_ar": held_mb > 0, "held_by_ar_mb": held_mb,
                     # Fix round (1): never more than is left. No per-process figure exists (the inventory has
                     # pids only; the broker's process bindings carry no memory), so a lease AR holds is taken off
                     # the free memory even when its worker has already loaded: careful, never over.
                     "room_mb": max(0, free - held_mb - COMFY_GPU_HEADROOM_MB)})
    return {"gpus": gpus, "gpu_read": "ok"}


def choose_comfy_gpu(choices: Mapping[str, Any]) -> dict[str, Any] | None:
    """gpufix1: the card with the most room at this moment, when it has at least COMFY_GPU_MIN_ROOM_MB. Never a fixed
    card or index. AR's admission still decides at the start, as for a named card."""
    fitting = [gpu for gpu in choices.get("gpus") or () if gpu["room_mb"] >= COMFY_GPU_MIN_ROOM_MB]
    return max(fitting, key=lambda gpu: (gpu["room_mb"], gpu["uuid"]), default=None)


def no_gpu_words(choices: Mapping[str, Any]) -> str:
    """gpufix1: why no card was taken, the cards and what is free, and the three ways on."""
    if choices.get("gpu_read") != "ok":
        seen = str(choices.get("gpu_read_error") or "The GPU list could not be read.")
    elif not choices.get("gpus"):
        seen = "No GPU was found on this machine."
    else:
        seen = "None has room now: " + "; ".join(
            f"{gpu['name']} {gpu['uuid']}: {gpu['vram_free_mb'] / 1024:.1f} GiB free"
            + (f", {gpu['held_by_ar_mb'] / 1024:.1f} GiB held by AR" if gpu["held_by_ar"] else "")
            for gpu in choices["gpus"]) + "."
    return (f"No GPU was named and none could be taken. {seen} Name a card in gpu_uuids with its "
            "vram_budget_mb_by_gpu (action=start_options lists the cards and their free memory), wait for one to "
            "free up, or ask for vram_mode cpu.")


class ComfyPrivateSupervisor:
    """Own exactly one Comfy process and compose existing H1/H2 authorities."""

    def __init__(
        self,
        configuration: ComfyLaunchConfiguration,
        *,
        source_root: str | Path,
        data_root: str | Path,
        cache_root: str | Path,
        log_root: str | Path,
        containment: DistroProcessContainment,
        lifecycle: PrivateWorkerLifecycleAuthority,
        python_executable: str | Path = base_interpreter(),
        resource_broker: GlobalResourceBroker | None = None,
        operation_log: OperationDebugLog | None = None,
        startup_timeout_seconds: float = COMFY_DEFAULT_STARTUP_TIMEOUT_SECONDS,
        require_linux: bool = True,
        bridge: ComfyBridge | None = None,
        optional_runtime=None,
        additional_model_roots: tuple[Path, ...] = (),
    ) -> None:
        if not isinstance(configuration, ComfyLaunchConfiguration):
            raise TypeError("configuration must be ComfyLaunchConfiguration")
        if not isinstance(containment, DistroProcessContainment):
            raise TypeError("containment must be DistroProcessContainment")
        if not isinstance(lifecycle, PrivateWorkerLifecycleAuthority):
            raise TypeError("lifecycle must be PrivateWorkerLifecycleAuthority")
        if lifecycle.containment is not containment:
            raise ValueError("Comfy lifecycle and containment must agree")
        if resource_broker is not None and not isinstance(
            resource_broker, GlobalResourceBroker
        ):
            raise TypeError("resource_broker must be GlobalResourceBroker or null")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if not 1 <= float(startup_timeout_seconds) <= 900:
            raise ValueError("Comfy startup timeout must be within [1, 900]")
        if not isinstance(require_linux, bool):
            raise TypeError("require_linux must be boolean")
        self.optional_runtime = optional_runtime
        if optional_runtime is not None:
            from .optional_comfy_runtime import OptionalComfyRuntime
            if not isinstance(optional_runtime, OptionalComfyRuntime):
                raise TypeError("Comfy optional runtime must be verified by its release authority")
        self.additional_model_roots = tuple(Path(root).absolute() for root in additional_model_roots)
        self.configuration = configuration
        self.source_root = Path(source_root).resolve(strict=False)
        self.data_root = Path(data_root).resolve(strict=False)
        self.cache_root = Path(cache_root).resolve(strict=False)
        self.log_root = Path(log_root).resolve(strict=False)
        self.python_executable = Path(python_executable).resolve(strict=False)
        self.containment = containment
        self.lifecycle = lifecycle
        self.resource_broker = resource_broker
        self.operation_log = operation_log
        self.startup_timeout_seconds = float(startup_timeout_seconds)
        self.require_linux = require_linux
        self.bridge = bridge
        self._bridge_environment: dict[str, str] = {}
        self.main_script = self.source_root / "main.py"
        self.worker_id = f"comfyui.{configuration.instance_id}"
        self.component_id = self.worker_id
        self.operation_id = f"runtime-{self.worker_id}"
        self.output_root = self.data_root / "output"
        self.input_root = self.data_root / "input"
        self.temp_root = self.cache_root / "temp"
        self.user_root = self.data_root / "user"
        self.database_path = self.user_root / "comfyui.db"
        self.source_paths_config = self.data_root / "ar-source-paths.json"
        self.log_path = self.log_root / f"{configuration.instance_id}.log"
        self._process: subprocess.Popen[str] | None = None
        self._record: ContainedProcessRecord | None = None
        self._snapshot: PrivateWorkerSnapshot | None = None
        self._heartbeat: PrivateWorkerHeartbeat | None = None
        self._resource_receipt: GlobalResourceLeaseReceipt | None = None
        self._resource_bound = False
        self._resource_identity: tuple[int, str] | None = None
        self._log_stream: IO[bytes] | None = None
        self._engine_log = BoundedSubprocessLogFile(self.log_path)
        self._lock = threading.RLock()
        self._stop_request_lock = threading.Lock()
        self._stop_requested = threading.Event()

    def _validate(self) -> None:
        if self.require_linux and sys.platform != "linux":
            raise ComfySupervisorError("ComfyUI requires the Agent Rocko Linux distro")
        if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
            raise ComfySupervisorError("ComfyUI refuses venv execution")
        if self.optional_runtime is not None:
            if not self.optional_runtime.matches(self.source_root, self.python_executable):
                raise ComfySupervisorError("ComfyUI source and Python differ from their verified selected release")
        elif self.python_executable != Path(base_interpreter()).resolve(strict=False):
            raise ComfySupervisorError("ComfyUI must use the active direct AR Python")
        if not self.main_script.is_file() or self.main_script.is_symlink():
            raise ComfySupervisorError("managed ComfyUI main.py is not installed")
        threads = self.configuration.startup_options.get("cpu_threads")
        if threads is not None:
            effective, _ = _native_cpu_assignment(self.configuration.cpu_millicores, self.operation_id)
            if effective != threads:
                raise ComfySupervisorError(
                    f"CPU worker threads requested ({threads}) exceed usable background CPUs ({effective}); "
                    "choose a smaller CPU thread count before starting the worker"
                )
        if self.configuration.startup_options:
            try:
                validate_installed_flags(self.source_root, startup_args(self.configuration.startup_options, self.configuration.precision))
            except (OSError, SyntaxError, ValueError) as exc:
                raise ComfySupervisorError(str(exc)) from exc
        if self.configuration.gpu_uuids and self.resource_broker is None:
            raise ComfySupervisorError(
                "GPU ComfyUI startup requires the global H2 resource broker"
            )
        shared_comfy_vram_reserve(self.configuration)

    def _port_available(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", self.configuration.port))
            except OSError:
                return False
        return True

    def _prepare_roots(self) -> None:
        for path in (
            self.data_root,
            self.cache_root,
            self.log_root,
            self.output_root,
            self.input_root,
            self.temp_root,
            self.user_root,
            self.data_root.parent / "models",
            self.data_root.parent / "custom_nodes",
        ):
            path.mkdir(parents=True, exist_ok=True)
            if path.is_symlink() or not path.is_dir():
                raise ComfySupervisorError("Comfy runtime roots must be real directories")
        # JSON is accepted by upstream's YAML reader. Preserve the immutable
        # checkout's custom nodes when moving default model paths into state.
        paths = {"agent_rocko_source": {
            "base_path": str(self.source_root), "custom_nodes": "custom_nodes",
        }}
        try:
            preserved = qualified_comfy_custom_node_directory(
                self.source_root,
                source_root=resolve_product_source_root(),
                allow_managed_runtime=bool(
                    self.optional_runtime is not None and self.optional_runtime.scope_id is not None
                ),
            )
        except ComfyCustomNodePayloadError as exc:
            raise ComfySupervisorError(str(exc)) from exc
        if preserved is not None:
            paths["agent_rocko_adapted"] = {
                "base_path": str(preserved.parent), "custom_nodes": preserved.name,
            }
        from .comfy_model_bindings import COMFY_MODEL_CATEGORIES
        for index, root in enumerate(self.additional_model_roots):
            if root.resolve() != root or not root.is_dir():
                raise ComfySupervisorError('A retained Comfy model volume is unavailable')
            paths['agent_rocko_models_' + str(index)] = {
                'base_path': str(root), **{category: category for category in COMFY_MODEL_CATEGORIES},
            }
        payload = json.dumps(paths, ensure_ascii=True, sort_keys=True) + "\n"
        target = self.source_paths_config
        if _link_like(target) or (target.exists() and not target.is_file()):
            raise ComfySupervisorError("Comfy source-path configuration is unsafe")
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.data_root,
                                    prefix=".ar-source-paths-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _environment(self) -> dict[str, str]:
        environment = dict(os.environ)
        for key in tuple(environment):
            if key.startswith("AR_COMFY_BRIDGE_") or key in {
                "OMNI_API_TOKEN", "OMNI_TOKEN_FILE", "OMNI_GATEWAY_URL",
                "OMNI_GATEWAY_TIMEOUT_S", "OMNI_COMFY_GPU_POOL",
            }:
                environment.pop(key)
        environment.pop("VIRTUAL_ENV", None)
        environment.pop("PYTHONPATH", None)
        # This launcher admits built-in CPU/CUDA devices. Neither needs Torch's
        # costly scan for external-device plugins; retain an explicit override.
        environment.setdefault("TORCH_DEVICE_BACKEND_AUTOLOAD", "0")
        environment.update(
            {
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUNBUFFERED": "1",
                "CUDA_DEVICE_ORDER": "PCI_BUS_ID",
                "HF_HOME": str(self.data_root.parent / "models"),
                "HUGGINGFACE_HUB_CACHE": str(
                    self.data_root.parent / "models" / "hub"
                ),
                "TORCH_HOME": str(self.cache_root.parent / "torch"),
                "XDG_CACHE_HOME": str(self.cache_root.parent / "xdg"),
                "TRITON_CACHE_DIR": str(self.cache_root.parent / "triton"),
                "TRITON_DEFAULT_FP_FUSION": "1",
                "CUDA_CACHE_PATH": str(self.cache_root.parent / "cuda"),
                "NUMBA_CACHE_DIR": str(self.cache_root.parent / "numba"),
                "MPLCONFIGDIR": str(self.cache_root.parent / "matplotlib"),
                "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
                "AR_COMFY_INSTANCE_ID": self.configuration.instance_id,
            }
        )
        if self.configuration.gpu_uuids:
            environment["CUDA_VISIBLE_DEVICES"] = ",".join(
                self.configuration.gpu_uuids
            )
        else:
            environment["CUDA_VISIBLE_DEVICES"] = ""
        environment.update(self._bridge_environment)
        return environment

    def _command(self) -> list[str]:
        config = self.configuration
        command = [
            str(self.python_executable),
            str(self.main_script),
            "--listen",
            "127.0.0.1",
            "--port",
            str(config.port),
            "--base-directory",
            str(self.data_root.parent),
            "--user-directory",
            str(self.user_root),
            "--database-url",
            f"sqlite:///{self.database_path.as_posix()}",
            "--extra-model-paths-config",
            str(self.source_paths_config),
            "--output-directory",
            str(self.output_root),
            "--input-directory",
            str(self.input_root),
            "--temp-directory",
            str(self.temp_root),
            "--preview-method",
            config.preview_method,
        ]
        vram_flag = {
            "normal": None,
            "highvram": "--highvram",
            "lowvram": "--lowvram",
            "novram": "--novram",
            "cpu": "--cpu",
        }[config.vram_mode]
        if vram_flag is not None:
            command.append(vram_flag)
        command.extend(startup_args(config.startup_options, config.precision))
        # The private server cannot bypass AR's provider and component boundary.
        command.extend(("--offline", "--disable-manager-ui"))
        if config.gpu_uuids:
            reserve = shared_comfy_vram_reserve(config)
            requested = config.startup_options.get("reserve_vram")
            if requested is not None:
                index = command.index("--reserve-vram")
                command[index + 1] = str(reserve)
            elif reserve > 0:
                command.extend(("--reserve-vram", str(reserve)))
        if config.disable_pinned_memory:
            command.append("--disable-pinned-memory")
        from .python_environment_use import background_repair, launch_argv
        return launch_argv(command, repair=background_repair)  # Baby step 8 (W5): through the wrapper only when an environment is selected; otherwise argv as it was.

    def _instance(self) -> ComfyPrivateInstance:
        generation = self._snapshot.generation if self._snapshot is not None else 1
        return ComfyPrivateInstance(
            self.worker_id,
            self.worker_id,
            "127.0.0.1",
            self.configuration.port,
            generation,
            True,
        )

    def _ready(self) -> bool:
        try:
            return bool(ComfyPrivateApiClient(self._instance(), timeout_seconds=2).system_stats())
        except (ComfyApiError, OSError, ValueError):
            return False

    def idle_for_restart(self) -> str | None:
        """restartsay1: this instance's broker lease id when it is ready and nothing is queued or running in it;
        else None. Any doubt (no lease, not ready, busy, an unreadable queue) is None: it then holds a restart."""
        try:
            snapshot = self.lifecycle.get(self.worker_id)
            receipt = self._resource_receipt
            if snapshot is None or snapshot.state not in {"ready", "loaded"} or receipt is None:
                return None
            queue = ComfyPrivateApiClient(self._instance(), timeout_seconds=2).queue()
            if queue["queue_running"] or queue["queue_pending"]:
                return None
            return receipt.lease_id
        except Exception:
            return None

    def _admit_resources(self) -> None:
        if self.resource_broker is None or self._snapshot is None:
            return
        now = max(time.time_ns(), 1)
        config = self.configuration
        request = GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=f"comfy-resource-{self._snapshot.generation}-{config.instance_id}",
            operation_id=self.operation_id,
            workload_id=f"{self.worker_id}-{self._snapshot.generation}",
            workload_kind="omni",
            owner_instance_id=self.lifecycle.instance_id,
            admission_class=AdmissionClass("batch"),
            requested=ResourceVector(
                cpu_millicores=config.cpu_millicores,
                ram_bytes=config.cpu_memory_mb * 1024**2,
                process_slots=1,
                io_read_bytes_per_second=16 * 1024**2,
                io_write_bytes_per_second=16 * 1024**2,
                vram_bytes_by_device={
                    key: value * 1024**2
                    for key, value in config.vram_budget_mb_by_gpu.items()
                },
            ),
            submitted_at_ns=now,
            lease_duration_ns=COMFY_RESOURCE_LEASE_DURATION_NS,
            priority=100,
            preemptible=False,
        )
        outcome = self.resource_broker.admit(request, now_ns=now)
        if not outcome.admitted or outcome.receipt is None:
            raise ComfyAdmissionRefused(str(outcome.reason))
        self._resource_receipt = outcome.receipt

    def _bind_resources(self) -> None:
        if (
            self.resource_broker is None
            or self._resource_receipt is None
            or self._record is None
        ):
            return
        self.resource_broker.bind_process(
            self._resource_receipt,
            pid=self._record.pid,
            process_start_token=self._record.process_start_token,
            process_group_id=self._record.process_group_id if os.name == "posix" else None,
            now_ns=max(time.time_ns(), 1),
        )
        self._resource_bound = True
        self._resource_identity = (
            self._record.pid,
            self._record.process_start_token,
        )

    def _renew_resources(self) -> None:
        if self.resource_broker is None or self._resource_receipt is None:
            return
        receipt = self._resource_receipt
        self._resource_receipt = self.resource_broker.renew(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            now_ns=max(time.time_ns(), 1),
            lease_duration_ns=COMFY_RESOURCE_LEASE_DURATION_NS,
        )

    def _release_resources(self) -> None:
        if self.resource_broker is None or self._resource_receipt is None:
            return
        receipt = self._resource_receipt
        if self._resource_bound:
            if self._resource_identity is None:
                raise ComfySupervisorError("Comfy resource process identity is missing")
            if self.containment.active(component_id=self.component_id):
                raise ComfySupervisorError("Comfy resource release preceded process cleanup")
            pid, token = self._resource_identity
            self.resource_broker.confirm_process_stopped(
                lease_id=receipt.lease_id,
                fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                operation_id=receipt.request.operation_id,
                pid=pid,
                process_start_token=token,
                now_ns=max(time.time_ns(), 1),
                reason="comfy_private_worker_exact_stop",
            )
        self.resource_broker.release(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            operation_id=receipt.request.operation_id,
            now_ns=max(time.time_ns(), 1),
            reason="comfy_private_worker_released",
        )
        self._resource_receipt = None
        self._resource_bound = False
        self._resource_identity = None

    def start(self) -> ComfyPrivateInstance:
        with self._lock:
            if self._stop_requested.is_set():
                raise ComfySupervisorError("ComfyUI stop is in progress")
            self._validate()
            if self._snapshot is not None and self._snapshot.state in {
                "ready",
                "loaded",
                "busy",
            }:
                current = self.lifecycle.get(self.worker_id)
                if (
                    current is not None
                    and current.generation == self._snapshot.generation
                    and current.state in {"ready", "loaded", "busy"}
                    and self.lifecycle.exact_process_is_live(current)
                    and self._ready()
                ):
                    return self._instance()
                raise ComfySupervisorError(
                    "ComfyUI is already registered but unavailable. Stop it before starting it again."
                )
            self._prepare_roots()
            definition = comfyui_worker_definition(
                self.configuration.instance_id,
                self.configuration.port,
                resource_governed=self.resource_broker is not None,
            )
            self._snapshot = self.lifecycle.reserve(
                definition,
                holder_id="comfy-supervisor",
                operation_id=self.operation_id,
                command_id=f"comfy-reserve-{self.configuration.instance_id}-{time.time_ns()}",
                observed_at_ns=max(time.time_ns(), 1),
            )
            try:
                self._admit_resources()
                if not self._port_available():
                    raise ComfySupervisorError("private ComfyUI port is occupied")
                if self.bridge is not None:
                    self._bridge_environment = self.bridge.environment(
                        self.worker_id, self._snapshot.generation, self.data_root,
                    )
                self._log_stream = self._engine_log.open_for_child()
                self._engine_log.start()
                command, environment = bounded_native_cpu_launch(
                    self._command(), self._environment(), cpu_millicores=self.configuration.cpu_millicores,
                    operation_id=self.operation_id,
                )
                self._process = subprocess.Popen(
                    command,
                    cwd=self.source_root,
                    env=environment,
                    stdin=subprocess.DEVNULL,
                    stdout=self._log_stream,
                    stderr=subprocess.STDOUT,
                    text=True,
                    shell=False,
                    start_new_session=os.name == "posix",
                    creationflags=(
                        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                        if os.name == "nt"
                        else 0
                    ),
                )
                group_id = (
                    os.getpgid(self._process.pid)
                    if os.name == "posix"
                    else self._process.pid
                )
                self._record = self.containment.register(
                    component_id=self.component_id,
                    operation_id=self.operation_id,
                    pid=self._process.pid,
                    process_owner=self._process,
                    process_group_id=group_id,
                    observed_at_ns=max(time.time_ns(), 1),
                )
                self._snapshot = self.lifecycle.attach_process(
                    self.worker_id,
                    self._record,
                    expected_generation=self._snapshot.generation,
                    command_id=f"comfy-attach-{self.worker_id}-{self._snapshot.generation}",
                    observed_at_ns=max(time.time_ns(), 1),
                )
                self._bind_resources()
                deadline = time.monotonic() + self.startup_timeout_seconds
                next_renewal = time.monotonic()
                while time.monotonic() < deadline:
                    if self._stop_requested.is_set():
                        raise ComfySupervisorError("ComfyUI startup was cancelled")
                    if self._process.poll() is not None:
                        raise ComfySupervisorError(
                            f"ComfyUI exited during startup with code {self._process.returncode}"
                        )
                    # Cold imports can outlast both leases. Keep the reserved
                    # listener and resources owned without advertising readiness.
                    if time.monotonic() >= next_renewal:
                        self._renew_resources()
                        now = max(time.time_ns(), 1)
                        self._snapshot = self.lifecycle.heartbeat(
                            self.worker_id,
                            expected_generation=self._snapshot.generation,
                            command_id=f"comfy-startup-{self.worker_id}-{now}",
                            observed_at_ns=now,
                        )
                        next_renewal = time.monotonic() + DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS
                    if self._ready():
                        break
                    time.sleep(0.1)
                else:
                    raise ComfySupervisorError("ComfyUI startup readiness timed out")
                if self._stop_requested.is_set():
                    raise ComfySupervisorError("ComfyUI startup was cancelled")
                self._snapshot = self.lifecycle.mark_ready(
                    self.worker_id,
                    expected_generation=self._snapshot.generation,
                    command_id=f"comfy-ready-{self.worker_id}-{self._snapshot.generation}",
                    observed_at_ns=max(time.time_ns(), 1),
                )
                self._heartbeat = PrivateWorkerHeartbeat(
                    self.lifecycle,
                    worker_id=self.worker_id,
                    generation=self._snapshot.generation,
                    readiness_probe=self._ready,
                    heartbeat_callback=self._renew_resources,
                )
                self._heartbeat.start()
                self._log("comfy.worker.started", "ready", {})
                return self._instance()
            except BaseException as exc:
                self._cleanup_failed_start(exc)
                raise

    def adopt(
        self,
        snapshot: PrivateWorkerSnapshot,
        *,
        resource_receipt: GlobalResourceLeaseReceipt | None = None,
    ) -> ComfyPrivateInstance:
        """Adopt a probe-ready exact process after a gateway restart."""

        if not isinstance(snapshot, PrivateWorkerSnapshot):
            raise TypeError("snapshot must be PrivateWorkerSnapshot")
        if (
            snapshot.worker_id != self.worker_id
            or snapshot.process is None
            or snapshot.state not in {"ready", "loaded", "busy"}
        ):
            raise ComfySupervisorError("Comfy adoption snapshot is not ready")
        if self.configuration.gpu_uuids and resource_receipt is None:
            raise ComfySupervisorError("GPU Comfy adoption requires its H2 receipt")
        self._snapshot = snapshot
        self._record = snapshot.process
        self._resource_receipt = resource_receipt
        self._resource_bound = resource_receipt is not None
        self._resource_identity = (
            None
            if resource_receipt is None
            else (snapshot.process.pid, snapshot.process.process_start_token)
        )
        self._heartbeat = PrivateWorkerHeartbeat(
            self.lifecycle,
            worker_id=self.worker_id,
            generation=snapshot.generation,
            readiness_probe=self._ready,
            heartbeat_callback=self._renew_resources,
        )
        self._heartbeat.start()
        self._engine_log.start_best_effort()
        self._log("comfy.worker.adopted", "ready", {})
        return self._instance()

    def _log_failed_start(self, error: BaseException) -> None:
        """The failed start's one row. STEP1-E fix round (E1): never raises, so it can never mask the start's own error
        or skip the cleanup after it. Building the details falls back to a fixed minimal row; the write is guarded in
        _log itself (fix round E3)."""
        refused = isinstance(error, ComfyAdmissionRefused)
        try:
            if refused:
                # Part 4 (G2 (i)): not counted here (see admission_details); INFO, its own event type, since a
                # "..._failed" event type always reads as a failure.
                details = admission_details(error)
            else:
                # Part 4 (G1): the row declares its failure; kind from the error's code or class (failure_fields:
                # code_kind, then class_kind), fixed words. Fix round (E2): never the error's message (it can name a
                # path); an integer exit code only when the error carries one as a field.
                returncode = getattr(error, "returncode", None)
                details = failure_fields(error, code="comfy.worker_start_failed",
                                         words="A private ComfyUI process could not be started.",
                                         returncode=returncode if type(returncode) is int else None)
        except Exception:
            details = ({"reason": ADMISSION_FALLBACK, "waits_can_change": False} if refused else
                       failure_fields(code="comfy.worker_start_failed",
                                      words="A private ComfyUI process could not be started."))
        if refused:
            self._log("comfy.worker.start_not_now", "not_now", details)
        else:
            self._log("comfy.worker.start_failed", "failed", details)  # _log never raises on a write (E3).

    def _cleanup_failed_start(self, error: BaseException) -> None:
        self._revoke_bridge()
        self._log_failed_start(error)
        if self._heartbeat is not None:
            self._heartbeat.stop()
            self._heartbeat = None
        if self._snapshot is not None:
            try:
                self.lifecycle.stop_worker(self.worker_id)
            except (KeyError, RuntimeError, ValueError) as note_error:
                note_failure("comfy.worker_start_cleanup_failed",
                             "After a failed picture-engine start, the worker's lifecycle record could not be stopped.",
                             component="comfy_private_supervisor", error=note_error,
                             code="comfy.worker_record_stop_failed", correlation={"worker_id": self.worker_id},
                             log=self.operation_log)
                pass
        if self._process is not None and self._process.poll() is None:
            self._process.kill()
        if self._process is not None:
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired as exc:
                raise ComfySupervisorError(
                    "failed Comfy process could not be reaped"
                ) from exc
            self._process = None
        if self._log_stream is not None:
            self._log_stream.close()
            self._log_stream = None
        self._engine_log.stop_best_effort()
        self._release_resources()
        self._record = None

    def stop(self) -> Mapping[str, Any]:
        # Signal before waiting for startup's ownership lock. Serialize stop
        # callers so one completed stop cannot clear another caller's signal.
        with self._stop_request_lock:
            self._stop_requested.set()
            try:
                return self._stop_owned()
            finally:
                self._stop_requested.clear()

    def _stop_owned(self) -> Mapping[str, Any]:
        with self._lock:
            self._revoke_bridge()
            if self._heartbeat is not None:
                try:
                    self._heartbeat.stop()
                except PrivateWorkerError:
                    pass
                finally:
                    self._heartbeat = None
            current = self.lifecycle.get(self.worker_id)
            if current is None:
                if self._record is not None:
                    _terminal, survivor = self.containment.stop_exact(
                        self._record, observed_at_ns=max(time.time_ns(), 1)
                    )
                    if survivor is not None:
                        raise ComfySupervisorError(
                            "absent Comfy lifecycle left an exact process survivor"
                        )
                receipt: Mapping[str, Any] = {
                    "worker_id": self.worker_id,
                    "stopped": True,
                    "already_absent": True,
                }
            else:
                receipt = self.lifecycle.stop_worker(self.worker_id).as_dict()
            if self._process is not None and self._process.poll() is None:
                self._process.kill()
            if self._process is not None:
                try:
                    self._process.wait(timeout=5)
                except subprocess.TimeoutExpired as exc:
                    raise ComfySupervisorError(
                        "stopped Comfy process could not be reaped"
                    ) from exc
            if self._log_stream is not None:
                self._log_stream.close()
                self._log_stream = None
            self._engine_log.stop_best_effort()
            self._release_resources()
            self._snapshot = self.lifecycle.get(self.worker_id)
            self._process = None
            self._record = None
            self._log("comfy.worker.stopped", "stopped", receipt)
            if self.optional_runtime is not None:
                self.optional_runtime.release()
            return receipt

    def _revoke_bridge(self) -> None:
        if self.bridge is not None and self._snapshot is not None:
            try:
                self.bridge.revoke(self.worker_id, self._snapshot.generation)
            except (OSError, sqlite3.Error) as error:
                # A credential-store failure must not prevent exact process stop.
                # The callback also fences every request on live generation state.
                self._log("comfy.bridge.credential_revoke_failed", "failed",
                          {**failure_fields(error, code="comfy.bridge_credential_revoke_failed",
                                            words="A picture-engine bridge credential could not be revoked.")})
            path = self.data_root / f"bridge-credential-{self._snapshot.generation}.json"
            try:
                path.unlink(missing_ok=True)
            except OSError as note_error:
                self._log("comfy.bridge.credential_cleanup_failed", "failed",
                          {**failure_fields(note_error, code="comfy.bridge_credential_cleanup_failed",
                                            words="A picture-engine bridge credential file could not be removed.")})
        self._bridge_environment = {}

    def status(self) -> Mapping[str, Any]:
        snapshot = self.lifecycle.get(self.worker_id)
        return {
            "configuration": self.configuration.as_dict(),
            "heartbeat_running": self._heartbeat is not None and self._heartbeat.running,
            "heartbeat_last_error_kind": None if self._heartbeat is None else self._heartbeat.last_error_kind,
            "worker": None if snapshot is None else snapshot.as_dict(),
            "ready": snapshot is not None
            and snapshot.state in {"ready", "loaded", "busy"}
            and self._ready(),
            "resource_lease_id": (
                None
                if self._resource_receipt is None
                else self._resource_receipt.lease_id
            ),
        }

    def _log(
        self, event_type: str, outcome: str, details: Mapping[str, Any]
    ) -> None:
        """One row. STEP1-E fix round (E3): never raises on a write failure (OperationDebugLog.emit counts it, then
        raises it): a row that can't be written never changes a start's or a stop's outcome or skips its cleanup."""
        if self.operation_log is None:
            return
        try:
            self._emit(event_type, outcome, details)
        except Exception:
            pass  # Counted by the log itself (operation_log.write_failures).

    def _emit(self, event_type: str, outcome: str, details: Mapping[str, Any]) -> None:
        self.operation_log.emit(
            level="ERROR" if outcome == "failed" else "INFO",
            event_type=event_type,
            component="creator.comfy",
            message="Changed one AR-owned private ComfyUI process.",
            correlation={
                "operation_id": self.operation_id,
                "worker_id": self.worker_id,
                "instance_id": self.configuration.instance_id,
            },
            details=details,
            outcome=outcome,
            durable=True,
        )


class ComfySupervisorDirectory:
    """Small in-process handle directory; durable lifecycle remains H1 authority."""

    def __init__(
        self,
        *,
        source_root: str | Path,
        state_root: str | Path,
        cache_root: str | Path,
        log_root: str | Path,
        containment: DistroProcessContainment,
        lifecycle: PrivateWorkerLifecycleAuthority,
        python_executable: str | Path = base_interpreter(),
        resource_broker: GlobalResourceBroker | None = None,
        operation_log: OperationDebugLog | None = None,
        require_linux: bool = True,
    ) -> None:
        self._bundled_source_root = Path(source_root)
        self.optional_releases = None
        self.state_root = Path(state_root)
        self.cache_root = Path(cache_root)
        self.log_root = Path(log_root)
        self.containment = containment
        self.lifecycle = lifecycle
        self.python_executable = Path(python_executable)
        self.resource_broker = resource_broker
        self.operation_log = operation_log
        self.require_linux = require_linux
        self.bridge: ComfyBridge | None = None
        self.configuration_root = self.state_root / "configurations"
        self._supervisors: dict[str, ComfyPrivateSupervisor] = {}
        self._starting = 0
        self._changing_extensions = False
        self.extension_catalog = ComfyExtensionCatalog()
        self.model_catalog = ComfyModelCatalog()
        self.model_bindings = None
        self.extension_jobs = None
        from .comfy_extension_publication import ComfyExtensionPublication
        self._extension_publication = ComfyExtensionPublication(self.state_root, self.source_root)
        self._lock = threading.RLock()

    @property
    def source_root(self):
        if self.optional_releases is None:
            return self._bundled_source_root
        from .optional_comfy_runtime import selected_comfy_source
        return selected_comfy_source(self.optional_releases, self._bundled_source_root)

    @property
    def extension_publication(self):
        source = self.source_root
        if self._extension_publication.inventory.source_root.parent != source:
            from .comfy_extension_publication import ComfyExtensionPublication
            self._extension_publication = ComfyExtensionPublication(self.state_root, source)
        return self._extension_publication

    def configure_model_bindings(self, bindings):
        from .comfy_model_bindings import ComfyModelBindings
        if not isinstance(bindings, ComfyModelBindings) or bindings.root != self.state_root.absolute():
            raise ValueError('Comfy bindings must belong to this supervisor directory')
        self.model_bindings = bindings

    def configure_optional_releases(self, scopes):
        self.optional_releases = scopes
        from .comfy_extension_publication import ComfyExtensionPublication
        self._extension_publication = ComfyExtensionPublication(self.state_root, self.source_root)
        self.reconcile()

    @classmethod
    def from_environment(
        cls,
        *,
        defer_reconcile: bool = False,
        state_root: str | Path,
        containment: DistroProcessContainment,
        lifecycle: PrivateWorkerLifecycleAuthority,
        resource_broker: GlobalResourceBroker | None,
        operation_log: OperationDebugLog,
    ) -> "ComfySupervisorDirectory":
        state = Path(state_root)
        source = os.environ.get("AR_COMFY_SOURCE_ROOT")
        if source is None:
            source = resolve_product_source_root() / "engines" / "comfy" / "upstream"
        directory = cls(
            source_root=source,
            state_root=state / "creator" / "comfyui",
            cache_root=os.environ.get(
                "AR_CACHE_ROOT", "/var/cache/agent-rocko"
            ),
            log_root=os.environ.get("AR_LOG_ROOT", "/var/log/agent-rocko"),
            containment=containment,
            lifecycle=lifecycle,
            python_executable=base_interpreter(),  # sw21: kind A, the image's own interpreter
            resource_broker=resource_broker,
            operation_log=operation_log,
        )
        if not defer_reconcile:
            directory.reconcile()
        return directory

    def _configuration_path(self, worker_id: str) -> Path:
        return self.configuration_root / f"{_id(worker_id, 'worker_id')}.json"

    def _save_configuration(self, configuration: ComfyLaunchConfiguration) -> bool:
        self.configuration_root.mkdir(parents=True, exist_ok=True)
        if self.configuration_root.is_symlink() or not self.configuration_root.is_dir():
            raise ComfySupervisorError("Comfy configuration root must be a real directory")
        path = self._configuration_path(f"comfyui.{configuration.instance_id}")
        payload = json.dumps(
            configuration.as_dict(),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if path.exists() or path.is_symlink():
            if path.is_symlink() or not path.is_file():
                raise ComfySupervisorError("Comfy configuration target is unsafe")
            existing = ComfyLaunchConfiguration.from_dict(
                json.loads(path.read_text(encoding="utf-8"))
            )
            if existing != configuration:
                raise ComfySupervisorError(
                    "Comfy instance ID is bound to another durable configuration. "
                    "Use a new raw instance_id for changed launch settings; stop or recover "
                    "the prior worker first if it is still active. Public instance IDs "
                    "returned by start include the comfyui. prefix; raw launch IDs do not require it."
                )
            return False
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.configuration_root,
            prefix=".comfy-config-",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.replace(temporary, path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        return True

    def installed(self) -> bool:
        """planfix1: whether a ComfyUI start can find its main.py now: the file a start checks (_validate), at the
        source this directory starts from. Never raises."""
        try:
            main = Path(self.source_root) / "main.py"
            return main.is_file() and not main.is_symlink()
        except Exception:
            return False

    def saved_launch(self, instance_id: str) -> ComfyLaunchConfiguration | None:
        """gpufix1 fix round (2): the launch configuration this raw instance id is already bound to, or None. A start
        that names no card keeps this one's card and budget, so a repeat is the same request as before."""
        try:
            return self._load_configuration(f"comfyui.{_id(instance_id, 'instance_id')}")
        except (ComfySupervisorError, ValueError, TypeError, OSError):
            return None

    def _load_configuration(self, worker_id: str) -> ComfyLaunchConfiguration:
        path = self._configuration_path(worker_id)
        if path.is_symlink() or not path.is_file():
            raise ComfySupervisorError("Comfy durable launch configuration is missing")
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ComfySupervisorError("Comfy launch configuration is invalid") from exc
        return ComfyLaunchConfiguration.from_dict(value)

    @staticmethod
    def relative_input_name(operation_id: str, sha256: str, *, suffix: str = ".png") -> str:
        """Use a verified media suffix; the default preserves saved PNG paths."""

        if suffix not in COMFY_INPUT_SUFFIXES:
            raise ValueError("Comfy input media suffix is unsupported")
        return f"{_owned_input_segment(operation_id)}/{_sha256(sha256)}{suffix}"

    def _input_root(
        self,
        instance_id: str,
        generation: int,
        *,
        require_ready: bool,
    ) -> Path:
        worker_id = _id(instance_id, "instance_id")
        generation = _positive(generation, "generation")
        configuration = self._load_configuration(worker_id)
        if worker_id != f"comfyui.{configuration.instance_id}":
            raise ComfySupervisorError("Comfy input owner configuration is inconsistent")
        if require_ready:
            worker = self.lifecycle.get(worker_id)
            if (
                worker is None
                or worker.generation != generation
                or worker.state not in {"ready", "loaded", "busy"}
                or worker.process is None
            ):
                raise ComfySupervisorError(
                    "Comfy input staging requires the exact ready process generation"
                )
        root = self.state_root / configuration.instance_id / "input"
        try:
            state_root = self.state_root.resolve(strict=True)
            resolved = root.resolve(strict=True)
        except OSError as exc:
            raise ComfySupervisorError("Comfy input root is unavailable") from exc
        if (
            any(
                _link_like(path) or not stat.S_ISDIR(path.lstat().st_mode)
                for path in (self.state_root, root.parent, root)
            )
            or
            not resolved.is_relative_to(state_root)
        ):
            raise ComfySupervisorError("Comfy input root is not a contained real directory")
        return resolved

    def stage_input(
        self,
        *,
        instance_id: str,
        generation: int,
        operation_id: str,
        sha256: str,
        size_bytes: int,
        chunks: Iterable[bytes],
        suffix: str = ".png",
    ) -> tuple[str, bool]:
        """Atomically stage exact CAS bytes under one operation-owned directory."""

        digest_value = _sha256(sha256)
        size_value = _positive(size_bytes, "size_bytes")
        if not isinstance(chunks, Iterable):
            raise TypeError("chunks must be iterable")
        root = self._input_root(instance_id, generation, require_ready=True)
        relative_name = self.relative_input_name(operation_id, digest_value, suffix=suffix)
        segment, filename = relative_name.split("/", 1)
        operation_root = root / segment
        created_directory = False
        try:
            operation_root.mkdir()
            created_directory = True
        except FileExistsError:
            pass
        try:
            if (
                _link_like(operation_root)
                or not stat.S_ISDIR(operation_root.lstat().st_mode)
                or operation_root.resolve(strict=True).parent != root
            ):
                raise ComfySupervisorError(
                    "Comfy operation input directory is not safely contained"
                )
        except OSError as exc:
            raise ComfySupervisorError(
                "Comfy operation input directory is unavailable"
            ) from exc

        target = operation_root / filename
        if target.exists() or _link_like(target):
            try:
                observed = target.lstat()
                if _link_like(target) or not stat.S_ISREG(observed.st_mode):
                    raise ComfySupervisorError("Comfy staged input target is unsafe")
                digest = hashlib.sha256()
                observed_size = 0
                with target.open("rb") as stream:
                    while True:
                        block = stream.read(_COMFY_INPUT_CHUNK_BYTES)
                        if not block:
                            break
                        observed_size += len(block)
                        digest.update(block)
                if observed_size != size_value or digest.hexdigest() != digest_value:
                    raise ComfySupervisorError(
                        "Comfy staged input conflicts with immutable CAS identity"
                    )
                return relative_name, False
            except OSError as exc:
                raise ComfySupervisorError("Comfy staged input could not be verified") from exc

        temporary: Path | None = None
        try:
            with NamedTemporaryFile(
                mode="wb",
                dir=operation_root,
                prefix=".ar-input-",
                suffix=".part",
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                digest = hashlib.sha256()
                observed_size = 0
                for block in chunks:
                    if not isinstance(block, bytes) or not block:
                        raise ComfySupervisorError(
                            "Comfy staged input stream yielded an invalid chunk"
                        )
                    observed_size += len(block)
                    if observed_size > size_value:
                        raise ComfySupervisorError(
                            "Comfy staged input exceeds its immutable size"
                        )
                    digest.update(block)
                    stream.write(block)
                stream.flush()
                os.fsync(stream.fileno())
            if observed_size != size_value or digest.hexdigest() != digest_value:
                raise ComfySupervisorError(
                    "Comfy staged input does not match its immutable CAS identity"
                )
            if (
                _link_like(operation_root)
                or operation_root.resolve(strict=True).parent != root
                or target.exists()
                or _link_like(target)
            ):
                raise ComfySupervisorError("Comfy staged input target changed during write")
            os.replace(temporary, target)
            temporary = None
            if _link_like(target) or not stat.S_ISREG(target.lstat().st_mode):
                raise ComfySupervisorError("Comfy staged input publication is unsafe")
            return relative_name, True
        except OSError as exc:
            raise ComfySupervisorError("Comfy staged input publication failed") from exc
        finally:
            if temporary is not None:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
            if created_directory:
                try:
                    operation_root.rmdir()
                except OSError:
                    pass

    def cleanup_inputs(
        self,
        *,
        instance_id: str,
        generation: int,
        operation_id: str,
        sha256_values: Sequence[str],
    ) -> None:
        """Remove only known media names for exact operation-owned digests."""

        if (
            not isinstance(sha256_values, Sequence)
            or isinstance(sha256_values, (str, bytes, bytearray))
            or len(sha256_values) > _COMFY_INPUT_BINDING_LIMIT
        ):
            raise ValueError("sha256_values must be a bounded sequence")
        digests = tuple(dict.fromkeys(_sha256(value) for value in sha256_values))
        try:
            root = self._input_root(instance_id, generation, require_ready=False)
        except ComfySupervisorError:
            worker_id = _id(instance_id, "instance_id")
            configuration = self._load_configuration(worker_id)
            configured = self.state_root / configuration.instance_id / "input"
            if not configured.exists() and not _link_like(configured):
                return
            raise
        segment = _owned_input_segment(operation_id)
        operation_root = root / segment
        if not operation_root.exists() and not _link_like(operation_root):
            return
        if (
            _link_like(operation_root)
            or not stat.S_ISDIR(operation_root.lstat().st_mode)
            or operation_root.resolve(strict=True).parent != root
        ):
            raise ComfySupervisorError("Comfy operation input cleanup target is unsafe")
        for digest in digests:
            for suffix in COMFY_INPUT_SUFFIXES:
                target = operation_root / f"{digest}{suffix}"
                if not target.exists() and not _link_like(target):
                    continue
                if _link_like(target) or not stat.S_ISREG(target.lstat().st_mode):
                    raise ComfySupervisorError("Comfy staged input cleanup target is unsafe")
                target.unlink()
        try:
            next(operation_root.iterdir())
        except StopIteration:
            operation_root.rmdir()
        else:
            raise ComfySupervisorError(
                "Comfy operation input directory contains unowned entries"
            )

    def cleanup_outputs(
        self, *, instance_id: str, generation: int, operation_id: str,
        owned_nodes: list[str], outputs: Sequence[Mapping[str, Any]],
    ) -> None:
        """Remove exact, committed output copies; never sweep a shared directory."""
        _positive(generation, "generation")
        worker_id = _id(instance_id, "instance_id")
        if len(outputs) > MAX_OWNED_OUTPUTS:
            raise ValueError("too many Comfy output receipts")
        configuration = self._load_configuration(worker_id)
        if worker_id != f"comfyui.{configuration.instance_id}":
            raise ComfySupervisorError("Comfy output owner configuration is inconsistent")
        root = self.state_root / configuration.instance_id / "output"
        folder = root / output_prefix(operation_id, "").split("/")[0]
        # Check every ancestor even when the final folder is already absent.
        for path in (self.state_root, root.parent, root, folder):
            if _link_like(path):
                raise ComfySupervisorError("Comfy output cleanup target is unsafe")
            if not path.exists():
                return
            if not stat.S_ISDIR(path.lstat().st_mode):
                raise ComfySupervisorError("Comfy output cleanup target is unsafe")
        if not folder.resolve(strict=True).is_relative_to(self.state_root.resolve(strict=True)):
            raise ComfySupervisorError("Comfy output cleanup escaped its state root")
        for output in outputs:
            descriptor = output["descriptor"]
            if not owned_output(operation_id, owned_nodes, descriptor):
                raise ComfySupervisorError("Comfy output is not owned by this operation")
            filename = descriptor["filename"]
            if Path(filename).name != filename or "/" in filename or "\\" in filename:
                raise ComfySupervisorError("Comfy output filename is unsafe")
            target = folder / filename
            if _link_like(target):
                raise ComfySupervisorError("Comfy output file is unsafe")
            try:
                info = target.lstat()
            except FileNotFoundError:
                continue  # Replay after deletion but before the cleanup receipt.
            if not stat.S_ISREG(info.st_mode) or info.st_size != output["size_bytes"]:
                raise ComfySupervisorError("Comfy output no longer matches the imported artifact")
            digest = hashlib.sha256()
            with target.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != _sha256(output["sha256"]):
                raise ComfySupervisorError("Comfy output no longer matches the imported artifact")
            target.unlink()
        # Leave unrelated files alone, including outputs not imported by AR.
        if not any(folder.iterdir()):
            folder.rmdir()

    def _new_supervisor(
        self, configuration: ComfyLaunchConfiguration
    ) -> ComfyPrivateSupervisor:
        binding = None
        if self.optional_releases is not None:
            from .optional_comfy_runtime import OptionalComfyRuntime
            binding = OptionalComfyRuntime(self.optional_releases, self.state_root, configuration,
                source_root=self._bundled_source_root, python_executable=self.python_executable)
        return ComfyPrivateSupervisor(
            configuration,
            source_root=self.source_root if binding is None else binding.source_root,
            data_root=self.state_root / configuration.instance_id,
            cache_root=self.cache_root / "comfyui" / configuration.instance_id,
            log_root=self.log_root / "engines" / "comfyui",
            containment=self.containment,
            lifecycle=self.lifecycle,
            python_executable=self.python_executable if binding is None else binding.python_executable,
            optional_runtime=binding,
            additional_model_roots=(() if self.model_bindings is None else
                tuple(root for root in self.model_bindings.model_roots(create=True)
                      if root != self.state_root.absolute() / 'models')),
            resource_broker=self.resource_broker,
            operation_log=self.operation_log,
            require_linux=self.require_linux,
            bridge=self.bridge,
        )

    def configure_bridge(self, bridge: ComfyBridge) -> None:
        """Composition only; existing processes retain their exact launch environment."""
        with self._lock:
            self.bridge = bridge
            for supervisor in self._supervisors.values():
                supervisor.bridge = bridge

    def _resource_receipt(
        self, worker: PrivateWorkerSnapshot
    ) -> GlobalResourceLeaseReceipt | None:
        if self.resource_broker is None or worker.process is None:
            return None
        binding = next(
            (
                item
                for item in self.resource_broker.process_bindings(active_only=True)
                if item.pid == worker.process.pid
                and item.process_start_token == worker.process.process_start_token
            ),
            None,
        )
        if binding is None:
            return None
        view = next(
            (
                item
                for item in self.resource_broker.active_leases()
                if item.receipt.lease_id == binding.lease_id and item.status == "active"
            ),
            None,
        )
        return None if view is None else view.receipt

    def reconcile(self) -> Mapping[str, Any]:
        workers = tuple(
            worker
            for worker in self.lifecycle.list(include_terminal=False)
            if worker.definition.capability_id == "comfy.workflows"
        )
        if not workers:
            return {"adopted_worker_ids": [], "quarantined_worker_ids": []}
        configurations: dict[str, ComfyLaunchConfiguration] = {}
        receipts: dict[str, GlobalResourceLeaseReceipt | None] = {}
        for worker in workers:
            try:
                configuration = self._load_configuration(worker.worker_id)
                if (
                    f"comfyui.{configuration.instance_id}" != worker.worker_id
                    or configuration.port != worker.definition.port
                ):
                    continue
                configurations[worker.worker_id] = configuration
                receipts[worker.worker_id] = self._resource_receipt(worker)
            except (ComfySupervisorError, TypeError, ValueError) as error:
                note_failure("comfy.worker_adoption_skipped",
                             "After a restart, a picture-engine worker's saved settings could not be read, so it was not adopted.",
                             component="comfy_private_supervisor", error=error,
                             code="comfy.worker_launch_settings_unreadable",
                             correlation={"worker_id": worker.worker_id}, log=self.operation_log)
                continue

        def probe(worker: PrivateWorkerSnapshot) -> bool:
            configuration = configurations.get(worker.worker_id)
            if configuration is None:
                return False
            if configuration.gpu_uuids and receipts.get(worker.worker_id) is None:
                return False
            instance = ComfyPrivateInstance(
                worker.worker_id,
                worker.worker_id,
                worker.definition.host,
                worker.definition.port,
                worker.generation,
                True,
            )
            try:
                return bool(
                    ComfyPrivateApiClient(instance, timeout_seconds=2).system_stats()
                )
            except (ComfyApiError, OSError, ValueError) as error:
                note_failure("comfy.worker_probe_failed",
                             "After a restart, a running picture-engine worker did not answer its health check, so it was not adopted.",
                             component="comfy_private_supervisor", error=error, code="comfy.worker_probe_failed",
                             correlation={"worker_id": worker.worker_id}, log=self.operation_log)
                return False

        result = self.lifecycle.reconcile(
            probe,
            observed_at_ns=max(time.time_ns(), 1),
            worker_ids=tuple(worker.worker_id for worker in workers),
        )
        for worker_id in result["adopted_worker_ids"]:
            snapshot = self.lifecycle.get(worker_id)
            configuration = configurations.get(worker_id)
            if snapshot is None or configuration is None:
                continue
            supervisor = self._new_supervisor(configuration)
            acquired_runtime = False
            try:
                if supervisor.optional_runtime is not None:
                    supervisor.optional_runtime.acquire()
                    acquired_runtime = True
                supervisor.adopt(
                    snapshot,
                    resource_receipt=receipts.get(worker_id),
                )
            except BaseException:
                if acquired_runtime and supervisor.optional_runtime is not None:
                    try:
                        supervisor.optional_runtime.release()
                    except Exception:
                        pass
                raise
            self._supervisors[worker_id] = supervisor
        return result

    def start(
        self,
        configuration: ComfyLaunchConfiguration,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> ComfyPrivateInstance:
        with self._lock:
            if self._changing_extensions:
                raise ComfySupervisorError("Wait for the extension change before starting Comfy")
            self.extension_publication.assert_ready()
            created_config = self._save_configuration(configuration)
            worker_id = f"comfyui.{configuration.instance_id}"
            supervisor = self._supervisors.get(worker_id)
            current_worker = self.lifecycle.get(worker_id)
            if supervisor is not None and (current_worker is None or current_worker.state == "stopped"):
                supervisor = None
            if supervisor is None:
                supervisor = self._new_supervisor(configuration)
                self._supervisors[worker_id] = supervisor
            elif supervisor.configuration != configuration:
                raise ComfySupervisorError(
                    "Comfy instance ID is already bound to another configuration"
                )
            self._starting += 1
        acquired_runtime = False
        try:
            if cancel_check is not None and cancel_check():
                raise ComfySupervisorError("ComfyUI startup was cancelled")
            if supervisor.optional_runtime is not None:
                if cancel_check is None:
                    supervisor.optional_runtime.acquire()
                else:
                    supervisor.optional_runtime.acquire(cancel_check=cancel_check)
                acquired_runtime = True
            if cancel_check is not None and cancel_check():
                raise ComfySupervisorError("ComfyUI startup was cancelled")
            return supervisor.start()
        except BaseException:
            if acquired_runtime and supervisor.optional_runtime is not None:
                try:
                    supervisor.optional_runtime.release()
                except Exception:
                    pass
            if created_config:
                with self._lock:
                    current = self.lifecycle.get(worker_id)
                    if current is None or current.state == "stopped":
                        if self._supervisors.get(worker_id) is supervisor:
                            self._supervisors.pop(worker_id, None)
                        try:
                            self._configuration_path(worker_id).unlink()
                        except FileNotFoundError:
                            pass
            raise
        finally:
            with self._lock:
                self._starting -= 1

    def plan_placement(self, instance, workflow, policy, object_info, stats):
        from types import SimpleNamespace
        from .comfy_placement import build_placement_plan
        from .gpu_inventory import observe_nvidia_devices

        def configuration():
            worker = self.lifecycle.get(instance.worker_id)
            if (worker is None or worker.generation != instance.generation
                    or worker.state not in {"ready", "loaded", "busy"}
                    or self._resource_receipt(worker) is None):
                raise ComfySupervisorError("Placement requires the exact live, resource-owned worker")
            return self._load_configuration(instance.worker_id)

        config = configuration()
        observed = observe_nvidia_devices() if config.gpu_uuids else []
        by_uuid = {row["uuid"]: row for row in observed}
        devices = []
        for uuid in config.gpu_uuids:
            if uuid not in by_uuid:
                raise ComfySupervisorError("A worker GPU is absent from the current hardware inventory")
            row = by_uuid[uuid]
            devices.append({**row, "id": uuid, "vram_free_mb": min(
                row["vram_free_mb"], config.vram_budget_mb_by_gpu[uuid])})
        ram_free = stats.get("system", {}).get("ram_free")
        if isinstance(ram_free, bool) or not isinstance(ram_free, int) or ram_free < 0:
            raise ComfySupervisorError("Current worker RAM availability is unknown")
        owned = SimpleNamespace(
            instance_id=instance.instance_id, gpu_pool=list(config.gpu_uuids),
            device=config.gpu_uuids[0] if config.gpu_uuids else "cpu",
            gpu_device_map={uuid: f"cuda:{index}" for index, uuid in enumerate(config.gpu_uuids)},
            vram_mode={"lowvram": "low", "novram": "none"}.get(config.vram_mode, config.vram_mode),
            startup_options=dict(config.startup_options),
        )
        plan = build_placement_plan(dict(workflow), policy, owned, devices,
            (self.state_root / "models" if self.model_bindings is None else
                self.model_bindings.model_roots()), object_info,
            host_budget_mb=max(0, min(config.cpu_memory_mb, ram_free // 1024**2) - 1024))
        configuration()  # A stop/restart during observation invalidates this plan.
        plan.update({"worker_generation": instance.generation, "loads_weights": False,
                     "budget_authority": "owned_worker_h2_and_current_free_memory"})
        return plan

    @contextmanager
    def extension_change(self, *, recovery=False):
        # Reserve the quiescent directory, then release its short publication
        # lock while checking files. Status and Stop stay responsive.
        with self._lock:
            if self._changing_extensions or self._starting or any(
                worker.definition.capability_id == "comfy.workflows"
                for worker in self.lifecycle.list(include_terminal=False)
            ):
                raise ComfySupervisorError("Stop all Comfy instances before changing extensions")
            if not recovery:
                self.extension_publication.assert_ready()
            self._changing_extensions = True
        try:
            yield
        finally:
            with self._lock:
                self._changing_extensions = False

    def extension_inventory(self):
        inventory = ComfyExtensionInventory(self.state_root, self.source_root)
        result = inventory.inventory()
        selected_comfy = (
            self.optional_releases.selected("omni.comfyui")
            if self.optional_releases is not None else None
        )
        preserved = (qualified_comfy_custom_node_directory(
            self.source_root,
            source_root=resolve_product_source_root(),
            allow_managed_runtime=selected_comfy is not None,
        ) if self.source_root.exists() else None)
        if preserved is not None:
            result["extensions"].extend(inventory._entries(preserved, mutable=False))
        for row in result["extensions"] + result["removed_extensions"]:
            if row['origin'] != 'state' or not row.get('can_toggle'):
                continue
            try:
                row['component'] = self.extension_publication.installed_identity(row['name'])
            except (ValueError, OSError):
                row['component'] = None
                row['component_error'] = 'Saved source identity is unreadable. Inspect its receipt before updating or repairing this package.'
        return result

    def review_extension(self, name, enabled, *, check_active):
        return ComfyExtensionInventory(self.state_root, self.source_root).review(
            name, enabled, check_active=check_active)

    def inspect_extension_dependencies(self, name, *, extras, check_active):
        from .comfy_extension_dependencies import inspect_dependencies
        from .comfy_extensions import _name, _real
        inventory = ComfyExtensionInventory(self.state_root, self.source_root)
        _name(name)
        _real(inventory.root)
        return {"name": name, **inspect_dependencies(inventory.root / name,
            extras=extras, check_active=check_active)}

    def publish_extension(self, operation_id, name, *, enabled, check_active,
                          expected_sha256=None, confirmed=False):
        if self.extension_jobs is None:
            raise ComfySupervisorError("Extension preparation authority is unavailable")
        # Include build-qualified nodes outside the ordinary source checkout.
        for row in self.extension_inventory()['extensions']:
            if row['origin'] == 'bundled' and row['name'].removesuffix('.disabled').casefold() == name.casefold():
                raise ComfySupervisorError("Bundled extension names remain under component ownership")
        if expected_sha256 is None:
            with self.extension_jobs.reserve(operation_id) as (prepared, source):
                return self.extension_publication.review(prepared, source, name, enabled=enabled, check_active=check_active)
        with self.extension_change(), self.extension_jobs.reserve(operation_id) as (prepared, source):
            return self.extension_publication.apply(prepared, source, name, enabled=enabled,
                expected_sha256=expected_sha256, confirmed=confirmed, check_active=check_active)

    def change_extension(self, name, enabled, *, expected_sha256, confirmed, check_active):
        with self.extension_change():
            return ComfyExtensionInventory(self.state_root, self.source_root).apply(
                name, enabled, expected_sha256=expected_sha256, confirmed=confirmed,
                check_active=check_active)

    def review_extension_lifecycle(self, name, operation, *, check_active):
        return ComfyExtensionInventory(self.state_root, self.source_root).lifecycle_review(
            name, operation, check_active=check_active)

    def change_extension_lifecycle(self, name, operation, *, expected_sha256, confirmed, check_active):
        with self.extension_change():
            return ComfyExtensionInventory(self.state_root, self.source_root).lifecycle_apply(
                name, operation, expected_sha256=expected_sha256, confirmed=confirmed,
                check_active=check_active)

    def check_model_binding_idle(self):
        with self._lock:
            if self._starting or any(worker.definition.capability_id == "comfy.workflows"
                                     for worker in self.lifecycle.list(include_terminal=False)):
                raise ComfySupervisorError("Stop Comfy before removing a model binding")

    def remove_model_binding(self, bindings, binding_id, *, check_active, expected_file=None):
        # A quick publication lock excludes new starts. Status/Stop remain free
        # while a model is being verified or a Comfy process is warming up.
        with self._lock:
            self.check_model_binding_idle()
            options = {} if expected_file is None else {"expected_file": expected_file}
            return bindings.remove(binding_id, check_active=check_active, **options)

    def stop(self, instance_id: str) -> Mapping[str, Any]:
        name = _id(instance_id, "instance_id")
        # Start returns the worker ID; older callers keep the short configuration ID.
        candidates = (name, f"comfyui.{name}") if name.startswith("comfyui.") else (f"comfyui.{name}",)
        with self._lock:
            supervisors = {key: self._supervisors.get(key) for key in candidates}
        snapshots = {key: self.lifecycle.get(key) for key in candidates}
        matches = [key for key in candidates if supervisors[key] is not None or (
            snapshots[key] is not None and snapshots[key].definition.capability_id == "comfy.workflows")]
        if len(matches) > 1:
            raise ComfySupervisorError("Comfy instance ID is ambiguous; supply an unambiguous worker or configuration ID")
        if not matches:
            raise ComfyInstanceUnknownError("Comfy instance ID is unknown; use supervisor_status worker_inventory (including unready workers) and its exact instance_id")
        worker_id = matches[0]
        supervisor, snapshot = supervisors[worker_id], snapshots[worker_id]
        if supervisor is not None:
            return supervisor.stop()
        if self.bridge is not None:
            try:
                self.bridge.revoke(worker_id, snapshot.generation)
            finally:
                receipt = self.lifecycle.stop_worker(worker_id).as_dict()
        else:
            receipt = self.lifecycle.stop_worker(worker_id).as_dict()
        if self.optional_releases is not None and self._configuration_path(worker_id).exists():
            configuration = self._load_configuration(worker_id)
            from .optional_comfy_runtime import OptionalComfyRuntime
            binding = OptionalComfyRuntime(self.optional_releases, self.state_root, configuration,
                source_root=self._bundled_source_root, python_executable=self.python_executable)
            binding.release()
        return receipt

    def stop_all(self) -> Mapping[str, Any]:
        with self._lock:
            supervisors = tuple(self._supervisors.values())
        receipts = [supervisor.stop() for supervisor in supervisors]
        covered = {supervisor.worker_id for supervisor in supervisors}
        for worker in self.lifecycle.list(include_terminal=False):
            if (
                worker.definition.capability_id == "comfy.workflows"
                and worker.worker_id not in covered
            ):
                receipts.append(self.stop(worker.worker_id))
                covered.add(worker.worker_id)
        if self.optional_releases is not None:
            # Failed/terminal workers can still retain an exact release hold
            # after a controller restart. Only their ordinary proven stop clears it.
            for worker in self.lifecycle.list(include_terminal=True):
                if (worker.worker_id not in covered and worker.definition.capability_id == "comfy.workflows"
                        and self._configuration_path(worker.worker_id).exists()
                        and (self.state_root / "runtime-bindings" / (self._load_configuration(worker.worker_id).instance_id + ".json")).exists()):
                    receipts.append(self.stop(worker.worker_id))
        return {"stopped_count": len(receipts), "receipts": receipts}

    def worker_inventory(self, *, after_worker_id=None):
        """Bounded authoritative inventory, including persisted/unready workers.

        This is discovery for inspection/stop, never execution admission.
        Follow the cursor even if a page contains only non-Comfy workers.
        """
        page = self.lifecycle.inventory_page(after_worker_id=after_worker_id)
        return {
            "workers": [{"instance_id": worker.worker_id, "generation": worker.generation,
                         "state": worker.state, "has_process": worker.process is not None,
                         "cleanup_verified": worker.cleanup_verified}
                        for worker in page.workers if worker.definition.capability_id == "comfy.workflows"],
            "next_worker_id": page.next_worker_id if page.has_more else None,
            "has_more": page.has_more, "revision": page.revision,
        }

    def status(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            supervisors = tuple(self._supervisors.values())
        return tuple(supervisor.status() for supervisor in supervisors)

    def idle_for_restart(self) -> dict[str, str]:
        """restartsay1: {broker lease id: worker id} of each idle instance; nothing while one is starting."""
        with self._lock:
            if self._starting:
                return {}
            supervisors = tuple(self._supervisors.values())
        found = {}
        for supervisor in supervisors:
            lease_id = supervisor.idle_for_restart()
            if lease_id is not None:
                found[lease_id] = supervisor.worker_id
        return found


@dataclass
class ComfySupervisorShutdownParticipant:
    directory: ComfySupervisorDirectory
    participant_id: str = "comfy-supervisors"

    def __post_init__(self) -> None:
        if not isinstance(self.directory, ComfySupervisorDirectory):
            raise TypeError("directory must be ComfySupervisorDirectory")

    def stop(self) -> Mapping[str, Any]:
        if self.directory.extension_jobs is not None and not self.directory.extension_jobs.close():
            from .distro_containment import DistroShutdownIncomplete
            raise DistroShutdownIncomplete("Extension acquisition shutdown is incomplete")
        return self.directory.stop_all()


__all__ = [
    "COMFY_DEFAULT_PORT_MAX",
    "COMFY_DEFAULT_PORT_MIN",
    "COMFY_DEFAULT_STARTUP_TIMEOUT_SECONDS",
    "COMFY_PRECISIONS",
    "COMFY_PREVIEW_METHODS",
    "COMFY_RESOURCE_LEASE_DURATION_NS",
    "COMFY_VRAM_MODES",
    "ComfyLaunchConfiguration",
    "ComfyInstanceUnknownError",
    "ComfyPrivateSupervisor",
    "ComfySupervisorDirectory",
    "ComfySupervisorError",
    "ComfySupervisorShutdownParticipant",
]
