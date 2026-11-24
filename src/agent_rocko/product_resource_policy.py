"""Transparent first-start H2 policy for the portable Agent Rocko distro."""

from __future__ import annotations

import os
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


class ProductResourcePolicyError(RuntimeError):
    """The host cannot support the minimum explicit product resource policy."""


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


def _read_limit(path: Path) -> str | None:
    try:
        value = path.read_text(encoding="ascii").strip()
    except (FileNotFoundError, OSError, UnicodeError):
        return None
    return value or None


def observe_product_host_capacity(
    *,
    cgroup_root: str | Path = "/sys/fs/cgroup",
    gpu_observer: Callable[[], list[dict[str, object]]] = observe_nvidia_devices,
) -> ProductHostCapacity:
    """Read effective CPU, memory, and PID ceilings using only OS authorities."""

    root = Path(cgroup_root)
    try:
        affinity_cpus = len(os.sched_getaffinity(0))
    except AttributeError:  # pragma: no cover - Linux always supplies this
        affinity_cpus = os.cpu_count() or 1
    cpu_millicores = max(affinity_cpus, 1) * 1_000
    cpu_max = _read_limit(root / "cpu.max")
    if cpu_max is not None:
        parts = cpu_max.split()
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
    memory_max = _read_limit(root / "memory.max")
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
    pids_max = _read_limit(root / "pids.max")
    if pids_max not in {None, "max"}:
        try:
            process_slots = min(process_slots, int(pids_max))
        except ValueError as error:
            raise ProductResourcePolicyError("cgroup pids.max is invalid") from error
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
        read=256 * _MIB,
        write=256 * _MIB,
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
        read=32 * _MIB,
        write=32 * _MIB,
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
    capacity = observe_capacity()
    legacy = _default_configuration(capacity, concurrent_chats=1)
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
    default = _default_configuration(capacity, concurrent_chats=2)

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
    default = _default_configuration(observe_capacity(), concurrent_chats=2)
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


class _GpuProbeFailed(Exception):
    """A GPU query that failed for another reason than a missing NVIDIA tool (not one the observer swallows)."""


def _strict_gpu_observer():
    try:
        return observe_nvidia_devices()
    except FileNotFoundError:
        raise  # No NVIDIA tool: a host without a GPU, as the observer reads it.
    except Exception as error:
        raise _GpuProbeFailed(type(error).__name__) from error


def observe_host_capacity_strictly() -> ProductHostCapacity:
    """observe_product_host_capacity, except that a failed GPU query fails the observation instead of reading as no
    GPU: following the host must never drop a GPU's budget because one query did not answer."""
    return observe_product_host_capacity(gpu_observer=_strict_gpu_observer)


def generated_capacity(configuration) -> ProductHostCapacity | None:
    """Limits piece 4: the host capacity this configuration's physical budget was generated for, or None when it is not
    today's generated policy (a hand-edited or older shape). Generated means: the generated broker, owner and lease,
    and every physical number of the budget, phases and activities exactly what _default_configuration writes for some
    host (provider slots are route settings and are not compared). The generator is inverted from the totals, then
    run again and compared whole, so a single changed number reads as hand-edited."""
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


def follow_host_capacity(configuration, observe_capacity=None):
    """Limits piece 4: a generated configuration re-derived for the host AR runs on now (another machine, another WSL
    memory limit, a GPU added or removed); anything else is returned unchanged, the same object.

    Kept as they are: a hand-edited configuration (generated_capacity is None); provider slots in every vector, the
    provider quota limits and prices (route settings, not hardware); the broker id, owner and lease; and the vectors of
    leases already recorded in the database, which belong to their own receipts. Also unchanged: a host that can't be
    observed (a failed GPU query included) or that is now below the product minimum; the saved budget stands until a
    start observes it.

    Like upgrade_generated_chat_concurrency, the caller must apply the result only to an idle broker database: the
    start-up reconciliation refuses a changed budget while workloads, processes, activities or quota reservations are
    still owned."""
    if generated_capacity(configuration) is None:
        return configuration
    try:
        # Looked up at the call, so a test's or a caller's patched host observer is the one used.
        now = (observe_capacity or observe_host_capacity_strictly)()
        current = _default_configuration(now, concurrent_chats=2)
    except Exception as error:
        note_failure("resources.follow_host_unobserved",
                     "This host's capacity could not be read, so the saved resource budget was kept for this start.",
                     component="product_resource_policy", error=error, code="resources.follow_host_unobserved")
        return configuration
    if _shape(current) == _shape(configuration):
        return configuration

    def keep_slots(new, old):
        return replace(new, provider_slots_by_provider=old.provider_slots_by_provider)

    old_budget = configuration.budget
    return replace(configuration,
        budget=ResourceBudget(keep_slots(current.budget.total, old_budget.total),
                              keep_slots(current.budget.interactive_reserve, old_budget.interactive_reserve),
                              keep_slots(current.budget.recovery_reserve, old_budget.recovery_reserve)),
        phase_resources={name: keep_slots(current.phase_resources[name], vector)
                         for name, vector in configuration.phase_resources.items()},
        activity_resources={name: keep_slots(current.activity_resources[name], vector)
                            for name, vector in configuration.activity_resources.items()})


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
    "follow_host_capacity",
    "generated_capacity",
    "observe_host_capacity_strictly",
]
