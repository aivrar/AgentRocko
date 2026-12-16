"""Transparent first-start H2 policy for the portable Agent Rocko distro."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType

from .global_resource_configuration import GlobalResourceConfiguration
from .gpu_inventory import observe_nvidia_devices
from .log_failure_note import note_failure
from .resource_contracts import ResourceBudget, ResourceVector


MIN_PRODUCT_CPU_MILLICORES = 1_000
MIN_PRODUCT_RAM_BYTES = 2 * 1024**3
MIN_PRODUCT_PROCESS_SLOTS = 8
DEFAULT_PRODUCT_RESOURCE_LEASE_SECONDS = 1_800
PRODUCT_GPU_SAFETY_RESERVE_BYTES = 512 * 1024**2

_MIB = 1024**2
# Admission accounting for disk IO, not a throttle. The earlier 256 MiB/s total
# left 232 MiB/s after the chat and recovery reserves while each workflow
# worker/reviewer reserved 32 MiB/s, so the eighth parallel worker starved.
DEFAULT_TOTAL_IO_BYTES_PER_SECOND = 1024 * _MIB
DEFAULT_PHASE_IO_BYTES_PER_SECOND = 16 * _MIB
# Values written by earlier generated defaults; only these exact values upgrade.
LEGACY_TOTAL_IO_BYTES_PER_SECOND = 256 * _MIB
LEGACY_PHASE_IO_BYTES_PER_SECOND = 32 * _MIB


class ProductResourcePolicyError(RuntimeError):
    """The host cannot support the minimum explicit product resource policy."""


_LEGACY_UPGRADE_ERRORS = (ProductResourcePolicyError, OSError, RuntimeError, ValueError, subprocess.TimeoutExpired)


@dataclass(frozen=True)
class ProductHostCapacity:
    cpu_millicores: int
    ram_bytes: int
    process_slots: int
    vram_bytes_by_device: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for field_name in ("cpu_millicores", "ram_bytes", "process_slots"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{field_name} must be a positive integer")
        if not isinstance(self.vram_bytes_by_device, Mapping):
            raise TypeError("vram_bytes_by_device must be an object")
        normalized = {}
        for device_id, capacity in self.vram_bytes_by_device.items():
            if not isinstance(device_id, str) or not device_id:
                raise ValueError("GPU capacity requires a stable device ID")
            if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
                raise ValueError("GPU capacity must be a positive integer")
            normalized[device_id] = capacity
        object.__setattr__(
            self,
            "vram_bytes_by_device",
            MappingProxyType(dict(sorted(normalized.items()))),
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "cpu_millicores": self.cpu_millicores,
            "ram_bytes": self.ram_bytes,
            "process_slots": self.process_slots,
            "vram_bytes_by_device": dict(self.vram_bytes_by_device),
        }


def _read_limit(path: Path, *, strict: bool) -> str | None:
    try:
        value = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        if strict:
            raise
        return None
    if strict and not value:
        raise ProductResourcePolicyError(f"cgroup {path.name} is empty")
    return value or None


def _cgroup_v2_process_limit(
    proc_root: Path = Path("/proc"), *, strict: bool,
) -> int | None:
    from .linux_allocation_limits import _absolute, _membership, _read, _unescape

    member = _membership(proc_root)
    if member is None:
        return None

    mounts = []
    for row in _read(proc_root / "self/mountinfo", 131072).splitlines():
        mount_record, separator, filesystem = row.partition(" - ")
        if not separator or not filesystem.startswith("cgroup2 "):
            continue
        fields = mount_record.split()
        if len(fields) < 6:
            raise ProductResourcePolicyError("Invalid cgroup mount record")
        mount_root, mount_point = (_absolute(_unescape(fields[i])) for i in (3, 4))
        if member.is_relative_to(mount_root):
            mounts.append((mount_root, mount_point))
    if not mounts:
        raise ProductResourcePolicyError("Applicable cgroup mount is unavailable")

    mount_root, mount_point = min(mounts, key=lambda entry: len(entry[0].parts))
    mount = Path(str(mount_point))
    relative = member.relative_to(mount_root)
    if len(relative.parts) > 63:
        raise ProductResourcePolicyError("cgroup ancestry exceeds its bound")
    leaf = mount.joinpath(*relative.parts)
    limit = None
    for current in (leaf, *leaf.parents):
        if not current.is_dir():
            raise ProductResourcePolicyError("Applicable cgroup disappeared")
        value = _read_limit(current / "pids.max", strict=strict)
        if value not in {None, "max"}:
            try:
                maximum = int(value)
            except ValueError as error:
                raise ProductResourcePolicyError("cgroup pids.max is invalid") from error
            limit = maximum if limit is None else min(limit, maximum)
        if current == mount:
            break
    if _membership(proc_root) != member:
        raise ProductResourcePolicyError("cgroup membership changed during observation")
    return limit


def observe_product_host_capacity(
    *,
    cgroup_root: str | Path = "/sys/fs/cgroup",
    gpu_observer: Callable[[], list[dict[str, object]]] = observe_nvidia_devices,
    strict_limits: bool = False,
) -> ProductHostCapacity:
    """Read effective CPU, memory, and PID ceilings using only OS authorities."""

    root = Path(cgroup_root)
    try:
        affinity_cpus = len(os.sched_getaffinity(0))
    except AttributeError:  # pragma: no cover - Linux always supplies this
        affinity_cpus = os.cpu_count() or 1
    cpu_millicores = max(affinity_cpus, 1) * 1_000
    cpu_max = _read_limit(root / "cpu.max", strict=strict_limits)
    if cpu_max is not None:
        parts = cpu_max.split()
        if strict_limits and len(parts) != 2:
            raise ProductResourcePolicyError("cgroup cpu.max is invalid")
        if len(parts) == 2 and parts[0] != "max":
            try:
                quota, period = (int(item) for item in parts)
            except ValueError as error:
                raise ProductResourcePolicyError("cgroup cpu.max is invalid") from error
            if quota < 1 or period < 1:
                raise ProductResourcePolicyError("cgroup cpu.max is invalid")
            cpu_millicores = min(cpu_millicores, quota * 1_000 // period)

    page_size = os.sysconf("SC_PAGE_SIZE")
    page_count = os.sysconf("SC_PHYS_PAGES")
    ram_bytes = int(page_size) * int(page_count)
    memory_max = _read_limit(root / "memory.max", strict=strict_limits)
    if memory_max not in {None, "max"}:
        try:
            ram_bytes = min(ram_bytes, int(memory_max))
        except ValueError as error:
            raise ProductResourcePolicyError("cgroup memory.max is invalid") from error

    if root == Path("/sys/fs/cgroup") and sys.platform.startswith("linux"):
        from .linux_allocation_limits import effective_allocation_limits
        effective = effective_allocation_limits()
        if effective.get("memory_limit_bytes") is not None:
            ram_bytes = min(ram_bytes, effective["memory_limit_bytes"])
        if effective.get("cpu_capacity_millicores") is not None:
            cpu_millicores = min(cpu_millicores, effective["cpu_capacity_millicores"])

    process_slots = 256
    pids_max = _read_limit(root / "pids.max", strict=strict_limits)
    if pids_max not in {None, "max"}:
        try:
            process_slots = min(process_slots, int(pids_max))
        except ValueError as error:
            raise ProductResourcePolicyError("cgroup pids.max is invalid") from error
    if root == Path("/sys/fs/cgroup") and sys.platform.startswith("linux"):
        effective_pids = _cgroup_v2_process_limit(strict=strict_limits)
        if effective_pids is not None:
            process_slots = min(process_slots, effective_pids)
    try:
        import resource
    except ImportError:  # pragma: no cover - policy is generated inside Linux
        resource = None
    if resource is not None:
        soft_process_limit, _hard_process_limit = resource.getrlimit(
            resource.RLIMIT_NPROC
        )
        if soft_process_limit != resource.RLIM_INFINITY:
            process_slots = min(process_slots, int(soft_process_limit))
    try:
        gpu_devices = gpu_observer()
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as note_error:
        if not isinstance(note_error, FileNotFoundError):  # No NVIDIA tool: a host without a GPU, not a failure.
            note_failure("resources.gpu_probe_failed",
                         "The GPU query did not answer, so this host was planned as having no GPU and no video memory.",
                         component="product_resource_policy", error=note_error, code="resources.gpu_probe_failed")
        gpu_devices = []
    vram_bytes_by_device = {
        str(device["uuid"]): int(device["vram_total_mb"]) * _MIB
        for device in gpu_devices
        if device.get("uuid") and int(device.get("vram_total_mb", 0)) > 0
    }
    return ProductHostCapacity(
        cpu_millicores,
        ram_bytes,
        process_slots,
        vram_bytes_by_device,
    )


def _vector(
    *,
    cpu: int = 0,
    ram: int = 0,
    processes: int = 0,
    read: int = 0,
    write: int = 0,
    network_receive: int = 0,
    network_send: int = 0,
    vram: Mapping[str, int] | None = None,
) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=cpu,
        ram_bytes=ram,
        process_slots=processes,
        io_read_bytes_per_second=read,
        io_write_bytes_per_second=write,
        vram_bytes_by_device=dict(vram or {}),
        network_receive_bytes_per_second=network_receive,
        network_send_bytes_per_second=network_send,
    )


def build_default_product_resource_configuration(
    capacity: ProductHostCapacity,
) -> GlobalResourceConfiguration:
    """Turn observed ceilings into explicit, conservative, inspectable policy."""
    return _default_configuration(capacity, concurrent_chats=2)


def _default_configuration(capacity: ProductHostCapacity, *, concurrent_chats: int):

    if not isinstance(capacity, ProductHostCapacity):
        raise TypeError("capacity must be ProductHostCapacity")
    if capacity.cpu_millicores < MIN_PRODUCT_CPU_MILLICORES:
        raise ProductResourcePolicyError("Agent Rocko requires at least one CPU")
    if capacity.ram_bytes < MIN_PRODUCT_RAM_BYTES:
        raise ProductResourcePolicyError("Agent Rocko requires at least 2 GiB RAM")
    if capacity.process_slots < MIN_PRODUCT_PROCESS_SLOTS:
        raise ProductResourcePolicyError("Agent Rocko requires at least eight process slots")

    total_cpu = capacity.cpu_millicores * 9 // 10
    total_ram = capacity.ram_bytes * 3 // 4
    total_processes = min(capacity.process_slots, 256)
    total_vram = {
        device_id: max(amount - PRODUCT_GPU_SAFETY_RESERVE_BYTES, 0)
        for device_id, amount in capacity.vram_bytes_by_device.items()
        if amount > PRODUCT_GPU_SAFETY_RESERVE_BYTES
    }
    reserve_cpu = max(100, total_cpu // 10)
    reserve_ram = max(128 * _MIB, total_ram // 10)
    recovery_reserve = _vector(
        cpu=reserve_cpu,
        ram=reserve_ram,
        processes=1,
        read=8 * _MIB,
        write=8 * _MIB,
    )
    reserve = _vector(cpu=reserve_cpu * concurrent_chats, ram=reserve_ram,
        processes=concurrent_chats, read=8 * _MIB * concurrent_chats,
        write=8 * _MIB * concurrent_chats)
    total = _vector(
        cpu=total_cpu,
        ram=total_ram,
        processes=total_processes,
        read=DEFAULT_TOTAL_IO_BYTES_PER_SECOND,
        write=DEFAULT_TOTAL_IO_BYTES_PER_SECOND,
        network_receive=128 * _MIB,
        # Outbound request/acknowledgement capacity for bounded downloads.
        network_send=8 * _MIB,
        vram=total_vram,
    )
    worker_cpu = min(500, total_cpu - ((concurrent_chats + 1) * reserve_cpu))
    worker_ram = min(512 * _MIB, total_ram - (2 * reserve_ram))
    if worker_cpu < 100 or worker_ram < 256 * _MIB:
        raise ProductResourcePolicyError(
            "observed host leaves too little capacity after product reserves"
        )
    phase_worker = _vector(
        cpu=worker_cpu,
        ram=worker_ram,
        processes=1,
        read=DEFAULT_PHASE_IO_BYTES_PER_SECOND,
        write=DEFAULT_PHASE_IO_BYTES_PER_SECOND,
    )
    phase_chat = _vector(
        cpu=reserve_cpu,
        ram=reserve_ram // concurrent_chats,
        processes=1,
        read=8 * _MIB,
        write=8 * _MIB,
    )
    return GlobalResourceConfiguration(
        schema_version=1,
        broker_id="agent-rocko.global-resource-broker/1",
        owner_instance_id="agent-rocko.local-product",
        lease_duration_seconds=DEFAULT_PRODUCT_RESOURCE_LEASE_SECONDS,
        budget=ResourceBudget(total, reserve, recovery_reserve),
        phase_resources={
            "chat": phase_chat,
            # Bounded public tools need network capacity even when the model is
            # local. This is admission accounting, not permission or rate shaping.
            # Existing saved configurations are not silently rewritten.
            "worker": ResourceVector.from_dict({**phase_worker.as_dict(),
                "network_receive_bytes_per_second": _MIB,
                "network_send_bytes_per_second": 128 * 1024}),
            "reviewer": phase_worker,
        },
        activity_resources={
            "component_download": _vector(
                cpu=100,
                ram=64 * _MIB,
                write=64 * _MIB,
                network_receive=64 * _MIB,
            ),
            "component_probe": _vector(
                cpu=250,
                ram=256 * _MIB,
                processes=1,
                read=32 * _MIB,
                write=8 * _MIB,
            ),
            "component_release": _vector(
                cpu=100,
                ram=64 * _MIB,
                read=64 * _MIB,
                write=64 * _MIB,
            ),
        },
    )


def _legacy_upgrade_unobserved(configuration, error):
    """An unreadable or malformed host limit never blocks a start: the saved configuration stays as it is."""
    note_failure("resources.legacy_upgrade_unobserved",
                 "Host capacity could not be determined. Keeping the saved resource configuration without upgrading it.",
                 component="product_resource_policy", error=error, code="resources.legacy_upgrade_unobserved")
    return configuration


def upgrade_generated_chat_concurrency(configuration, observe_capacity):
    """Upgrade only this host's exact old generated budget/phase defaults.

    Preserve provider settings, custom limits and historical lease vectors.
    The caller must reconcile an idle broker before writing this configuration.
    """
    def physical(vector):
        return {k:v for k,v in vector.as_dict().items()
                if k != 'provider_slots_by_provider'}

    def shape(value):
        return {'budget': {key:physical(getattr(value.budget, key))
            for key in ('total','interactive_reserve','recovery_reserve')},
            'phases': {key:physical(vector) for key,vector in value.phase_resources.items()},
            'activities': {key:physical(vector) for key,vector in value.activity_resources.items()}}

    # Current and custom multi-chat policies need no hardware rescan.
    if (configuration.budget.interactive_reserve.process_slots != 1
            or configuration.broker_id != 'agent-rocko.global-resource-broker/1'
            or configuration.owner_instance_id != 'agent-rocko.local-product'
            or configuration.lease_duration_seconds != DEFAULT_PRODUCT_RESOURCE_LEASE_SECONDS):
        return configuration
    try:
        capacity = observe_capacity()
        legacy = _default_configuration(capacity, concurrent_chats=1)
    except _LEGACY_UPGRADE_ERRORS as error:
        return _legacy_upgrade_unobserved(configuration, error)
    # The earlier generated policy predates bounded tool-network accounting.
    # Recognize that complete historical shape too; do not broaden its network
    # permission/accounting while upgrading foreground host resources.
    legacy_without_network = replace(legacy,
        budget=replace(legacy.budget, total=replace(legacy.budget.total,
            network_send_bytes_per_second=0)),
        phase_resources={**legacy.phase_resources,
            'worker':replace(legacy.phase_resources['worker'],
                network_receive_bytes_per_second=0, network_send_bytes_per_second=0)})
    if shape(configuration) not in (shape(legacy), shape(legacy_without_network)):
        return configuration
    try:
        default = _default_configuration(capacity, concurrent_chats=2)
    except _LEGACY_UPGRADE_ERRORS as error:
        return _legacy_upgrade_unobserved(configuration, error)

    def retaining_providers(new, old):
        return replace(new, provider_slots_by_provider=old.provider_slots_by_provider)

    return replace(configuration,
        budget=ResourceBudget(configuration.budget.total,
            retaining_providers(default.budget.interactive_reserve,
                                configuration.budget.interactive_reserve),
            configuration.budget.recovery_reserve),
        phase_resources={**configuration.phase_resources,
            'chat':retaining_providers(default.phase_resources['chat'],
                                      configuration.phase_resources['chat'])})


def _shape(value):
    def physical(vector):
        return {k: v for k, v in vector.as_dict().items() if k != 'provider_slots_by_provider'}
    return {'budget': {key: physical(getattr(value.budget, key))
                       for key in ('total', 'interactive_reserve', 'recovery_reserve')},
            'phases': {key: physical(vector) for key, vector in value.phase_resources.items()},
            'activities': {key: physical(vector) for key, vector in value.activity_resources.items()}}


def add_generated_network_accounting(configuration, observe_capacity):
    """Source201: give a generated default saved before workers had network accounting the current default's values.

    The worker phase's network vector is admission accounting (see _default_configuration), not permission: public
    research still needs the person's per-message grant. Only an exact generated default whose worker network and
    total send are zero changes; custom policies and lease vectors stay as they are. The caller reconciles the idle
    broker before saving, as for upgrade_generated_chat_concurrency."""
    worker = configuration.phase_resources.get('worker')
    if (worker is None or worker.network_receive_bytes_per_second or worker.network_send_bytes_per_second
            or configuration.budget.total.network_send_bytes_per_second
            or configuration.broker_id != 'agent-rocko.global-resource-broker/1'
            or configuration.owner_instance_id != 'agent-rocko.local-product'
            or configuration.lease_duration_seconds != DEFAULT_PRODUCT_RESOURCE_LEASE_SECONDS):
        return configuration
    try:
        default = _default_configuration(observe_capacity(), concurrent_chats=2)
    except _LEGACY_UPGRADE_ERRORS as error:
        return _legacy_upgrade_unobserved(configuration, error)
    wanted = default.phase_resources['worker']
    without = replace(default,
        budget=replace(default.budget, total=replace(default.budget.total, network_send_bytes_per_second=0)),
        phase_resources={**default.phase_resources, 'worker': replace(wanted,
            network_receive_bytes_per_second=0, network_send_bytes_per_second=0)})
    if _shape(configuration) != _shape(without):
        return configuration
    return replace(configuration,
        budget=replace(configuration.budget, total=replace(configuration.budget.total,
            network_send_bytes_per_second=default.budget.total.network_send_bytes_per_second)),
        phase_resources={**configuration.phase_resources, 'worker': replace(worker,
            network_receive_bytes_per_second=wanted.network_receive_bytes_per_second,
            network_send_bytes_per_second=wanted.network_send_bytes_per_second)})


def upgrade_generated_io_budget(configuration):
    """Raise an old generated IO default to the current one; keep custom caps.

    Patterned on add_generated_network_accounting: only the product's generated
    identity changes, and only an IO dimension still holding the exact earlier
    generated value (256 MiB/s total, 32 MiB/s per worker/reviewer phase) moves
    to the current default (1024 MiB/s total, 16 MiB/s per phase). Any other
    value is a person's cap and stays. Raising the total and lowering a phase
    request never makes an admissible policy inadmissible. The caller
    reconciles the idle broker before saving the result.
    """
    if (configuration.broker_id != 'agent-rocko.global-resource-broker/1'
            or configuration.owner_instance_id != 'agent-rocko.local-product'
            or configuration.lease_duration_seconds != DEFAULT_PRODUCT_RESOURCE_LEASE_SECONDS):
        return configuration

    def upgraded(vector, legacy, current):
        changes = {
            name: current
            for name in ('io_read_bytes_per_second', 'io_write_bytes_per_second')
            if getattr(vector, name) == legacy
        }
        return replace(vector, **changes) if changes else vector

    total = upgraded(configuration.budget.total,
                     LEGACY_TOTAL_IO_BYTES_PER_SECOND, DEFAULT_TOTAL_IO_BYTES_PER_SECOND)
    phases = {
        name: upgraded(vector, LEGACY_PHASE_IO_BYTES_PER_SECOND, DEFAULT_PHASE_IO_BYTES_PER_SECOND)
        if name in ('worker', 'reviewer') else vector
        for name, vector in configuration.phase_resources.items()
    }
    if total == configuration.budget.total and phases == configuration.phase_resources:
        return configuration
    return replace(configuration, budget=replace(configuration.budget, total=total),
                   phase_resources=phases)


class _GpuProbeFailed(Exception):
    """An unavailable GPU inventory that the capacity observer must propagate."""


def _strict_gpu_observer(*, require_nvidia: bool = False):
    try:
        return observe_nvidia_devices()
    except FileNotFoundError as error:
        if not require_nvidia:
            raise
        raise _GpuProbeFailed("nvidia-smi is unavailable") from error
    except Exception as error:
        raise _GpuProbeFailed(type(error).__name__) from error


def observe_host_capacity_strictly(*, require_nvidia: bool = False) -> ProductHostCapacity:
    """Require readable host limits and a successful GPU query when GPUs are expected."""
    return observe_product_host_capacity(
        gpu_observer=lambda: _strict_gpu_observer(require_nvidia=require_nvidia),
        strict_limits=True,
    )


def has_saved_gpu_capacity(configuration: GlobalResourceConfiguration) -> bool:
    return bool(
        configuration.budget.total.vram_bytes_by_device
        or (configuration.host_capacity and configuration.host_capacity.vram_bytes_by_device)
    )


def generated_capacity(configuration) -> ProductHostCapacity | None:
    """Find a capacity that could have generated this policy's physical values."""
    if (configuration.broker_id != 'agent-rocko.global-resource-broker/1'
            or configuration.owner_instance_id != 'agent-rocko.local-product'
            or configuration.lease_duration_seconds != DEFAULT_PRODUCT_RESOURCE_LEASE_SECONDS):
        return None
    total = configuration.budget.total
    cpu = next((value for value in range(total.cpu_millicores * 10 // 9, total.cpu_millicores * 10 // 9 + 3)
                if value * 9 // 10 == total.cpu_millicores), None)
    ram = next((value for value in range(total.ram_bytes * 4 // 3, total.ram_bytes * 4 // 3 + 4)
                if value * 3 // 4 == total.ram_bytes), None)
    if cpu is None or ram is None or not 1 <= total.process_slots <= 256:
        return None
    try:
        capacity = ProductHostCapacity(cpu, ram, total.process_slots, {
            device: amount + PRODUCT_GPU_SAFETY_RESERVE_BYTES
            for device, amount in total.vram_bytes_by_device.items()})
        generated = _default_configuration(capacity, concurrent_chats=2)
    except (ProductResourcePolicyError, ValueError, TypeError):
        return None
    return capacity if _shape(generated) == _shape(configuration) else None


def _retain_lower_caps(saved, previous_default, recomputed):
    payload = recomputed.as_dict()
    before = saved.as_dict()
    defaults = previous_default.as_dict()
    vectors = [
        (vector, before[group][name], defaults[group][name])
        for group in ("budget", "phase_resources", "activity_resources")
        for name, vector in payload[group].items()
        if name in before.get(group, {}) and name in defaults[group]
    ]
    for dimension in sorted(payload["budget"]["total"].keys() - {"provider_slots_by_provider"}):
        original = [(vector, vector[dimension]) for vector, _, _ in vectors]
        for vector, old, default in vectors:
            new = vector[dimension]
            if dimension == "vram_bytes_by_device":
                vector[dimension] = {
                    device: min(limit, old[dimension][device])
                    if device in old[dimension] and old[dimension][device] < default[dimension].get(device, 0)
                    else limit
                    for device, limit in new.items()
                    if device in old[dimension] or device not in default[dimension]
                }
            elif old[dimension] < default[dimension]:
                vector[dimension] = min(new, old[dimension])
        if any(vector[dimension] != value for vector, value in original):
            try:
                recomputed = GlobalResourceConfiguration.from_dict(payload)
            except ValueError:
                if dimension != "vram_bytes_by_device":
                    # A lower total can require smaller reserves and requests in this dimension.
                    for vector, old, _ in vectors:
                        vector[dimension] = min(vector[dimension], old[dimension])
                    try:
                        recomputed = GlobalResourceConfiguration.from_dict(payload)
                    except ValueError:
                        pass
                    else:
                        continue
                for vector, value in original:
                    vector[dimension] = value
    return recomputed


def follow_host_capacity(configuration, observe_capacity=None, *, on_unobserved: Callable[[str], None] | None = None):
    """Seed an observation or recompute for a changed host before broker reconciliation."""
    previous = configuration.host_capacity
    try:
        now = (observe_capacity() if observe_capacity is not None else
               observe_host_capacity_strictly(require_nvidia=has_saved_gpu_capacity(configuration)))
        if now == previous:
            return configuration
        try:
            current = _default_configuration(now, concurrent_chats=2)
        except ProductResourcePolicyError:
            if previous is None:
                return replace(configuration, host_capacity=now, host_budget_computed=False)
            raise
    except Exception as error:
        message = "Host capacity could not be determined. Keeping the saved resource budget for this start."
        note_failure(
            "resources.follow_host_unobserved",
            "Host capacity could not be determined. Keeping the saved resource budget for this start.",
            component="product_resource_policy",
            error=error,
            code="resources.follow_host_unobserved",
        )
        if on_unobserved is not None:
            on_unobserved(message)
        return configuration
    if previous is None:
        # A relocated legacy file may describe hardware other than the first host we observe.
        return replace(configuration, host_capacity=now,
                       host_budget_computed=_shape(current) == _shape(configuration))

    def keep_slots(new, old):
        return replace(new, provider_slots_by_provider=old.provider_slots_by_provider)

    old_budget = configuration.budget
    recomputed = replace(configuration,
        host_capacity=now, host_budget_computed=True,
        budget=ResourceBudget(keep_slots(current.budget.total, old_budget.total),
                              keep_slots(current.budget.interactive_reserve, old_budget.interactive_reserve),
                              keep_slots(current.budget.recovery_reserve, old_budget.recovery_reserve)),
        phase_resources={name: keep_slots(current.phase_resources[name], vector)
                         for name, vector in configuration.phase_resources.items()},
        activity_resources={name: keep_slots(vector, configuration.activity_resources[name])
                            if name in configuration.activity_resources else vector
                            for name, vector in current.activity_resources.items()})
    if configuration.host_budget_computed:
        previous_default = _default_configuration(previous, concurrent_chats=2)
        return _retain_lower_caps(configuration, previous_default, recomputed)
    return recomputed


__all__ = [
    "DEFAULT_PRODUCT_RESOURCE_LEASE_SECONDS",
    "PRODUCT_GPU_SAFETY_RESERVE_BYTES",
    "MIN_PRODUCT_CPU_MILLICORES",
    "MIN_PRODUCT_PROCESS_SLOTS",
    "MIN_PRODUCT_RAM_BYTES",
    "ProductHostCapacity",
    "ProductResourcePolicyError",
    "build_default_product_resource_configuration",
    "observe_product_host_capacity",
    "upgrade_generated_chat_concurrency",
    "add_generated_network_accounting",
    "upgrade_generated_io_budget",
    "follow_host_capacity",
    "generated_capacity",
    "observe_host_capacity_strictly",
]
