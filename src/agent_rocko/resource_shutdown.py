"""Whole-distro finalization for the existing H2 resource authority."""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .distro_containment import DistroProcessContainment, DistroShutdownIncomplete
from .global_resource_broker import GlobalResourceBroker


@dataclass
class GlobalResourceShutdownParticipant:
    """Release H2 only after exact processes and activities are proven stopped."""

    broker: GlobalResourceBroker
    containment: DistroProcessContainment
    participant_id: str = "resources-finalizer"

    def __post_init__(self) -> None:
        if not isinstance(self.broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        if not isinstance(self.containment, DistroProcessContainment):
            raise TypeError("containment must be a DistroProcessContainment")

    def stop(self) -> Mapping[str, Any]:
        now = max(time.time_ns(), 1)
        contained = {
            (record.pid, record.process_start_token): record
            for record in self.containment.active()
        }
        stopped_processes = []
        for binding in self.broker.process_bindings(active_only=True):
            record = contained.get((binding.pid, binding.process_start_token))
            if record is None:
                continue
            _terminal, survivor = self.containment.stop_exact(
                record,
                observed_at_ns=now,
            )
            if survivor is not None:
                raise DistroShutdownIncomplete(
                    "resource-bound contained process survived exact stop"
                )
            stopped_processes.append(binding.as_dict())
        recovered = self.broker.recover_missing_local_processes(now_ns=now)
        remaining_processes = self.broker.process_bindings(active_only=True)
        if remaining_processes:
            raise DistroShutdownIncomplete(
                "resource process binding remains live or indeterminate"
            )
        # Reconcile local-owner provider/model activities whose exact recorded
        # owner process has already exited (never invents cleanup for live or
        # ownerless activities).
        for view in self.broker.active_leases():
            self.broker.recover_stopped_local_requests(view.receipt, now_ns=now)
        remaining_activities = self.broker.activity_bindings(active_only=True)
        if remaining_activities:
            raise DistroShutdownIncomplete(
                "resource activity owner did not confirm shutdown"
            )
        released = []
        unresolved = []
        for view in self.broker.active_leases():
            receipt = view.receipt
            if view.status == "active":
                view = self.broker.release(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    now_ns=max(time.time_ns(), now),
                    reason="whole_distro_shutdown",
                )
            if view.status in {"active", "cleanup_required"}:
                unresolved.append(view.as_dict())
            else:
                released.append(view.as_dict())
        snapshot = self.broker.snapshot()
        if (
            unresolved
            or snapshot["active_count"]
            or snapshot["active_process_count"]
            or snapshot["active_activity_count"]
            or snapshot["cleanup_required_count"]
        ):
            raise DistroShutdownIncomplete(
                "resource authority retained shutdown ownership"
            )
        return {
            "stopped_contained_processes": stopped_processes,
            "recovered_missing_process_bindings": [
                binding.as_dict() for binding in recovered
            ],
            "released_leases": released,
            "active_lease_count": 0,
            "active_process_binding_count": 0,
            "active_activity_binding_count": 0,
            "cleanup_required_count": 0,
            "clean": True,
        }


__all__ = ["GlobalResourceShutdownParticipant"]
