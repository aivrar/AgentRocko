"""Durable two-phase delivery of capsule control messages to operation owners."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .durable_agent_graph import (
    DurableAgentGraphAuthority,
    SYSTEM_RESOURCE_BROKER_AGENT_ID,
)
from .durable_operation_graph import (
    DurableOperationGraphAuthority,
    DurableOperationGraphConflict,
)


CONTROL_DELIVERY_STATUSES = ("acknowledged", "expired", "already_terminal")


@dataclass(frozen=True)
class OperationControlDeliveryResult:
    message_id: str
    operation_id: str
    workload_id: str
    status: str
    operation_revision: int
    agent_graph_revision: int

    def __post_init__(self) -> None:
        for field in ("message_id", "operation_id", "workload_id"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{field} must be nonempty")
        if self.status not in CONTROL_DELIVERY_STATUSES:
            raise ValueError("control delivery status is unsupported")
        for field in ("operation_revision", "agent_graph_revision"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{field} must be a positive integer")


def deliver_operation_control_message(
    agent_graph: DurableAgentGraphAuthority,
    operation_graph: DurableOperationGraphAuthority,
    *,
    owner_capsule_id: str,
    message_id: str,
    observed_at_ns: int,
) -> OperationControlDeliveryResult:
    """Deliver one exact broker cancellation and durably acknowledge it."""

    if not isinstance(agent_graph, DurableAgentGraphAuthority):
        raise TypeError("agent_graph must be a DurableAgentGraphAuthority")
    if not isinstance(operation_graph, DurableOperationGraphAuthority):
        raise TypeError("operation_graph must be a DurableOperationGraphAuthority")
    if (
        isinstance(observed_at_ns, bool)
        or not isinstance(observed_at_ns, int)
        or observed_at_ns < 1
    ):
        raise ValueError("observed_at_ns must be a positive integer")
    graph_snapshot = agent_graph.snapshot()
    mailbox = next(
        (
            item
            for item in graph_snapshot.mailboxes
            if item.owner_agent_id == owner_capsule_id
        ),
        None,
    )
    if mailbox is None:
        raise DurableOperationGraphConflict("owner mailbox is missing")
    message = next(
        (item for item in mailbox.messages if item.message_id == message_id), None
    )
    if message is None:
        raise DurableOperationGraphConflict("control message is missing")
    if (
        message.sender_agent_id != SYSTEM_RESOURCE_BROKER_AGENT_ID
        or message.recipient_agent_id != owner_capsule_id
        or message.message_type != "control"
        or not isinstance(message.payload, Mapping)
        or message.payload.get("action") != "cancel_lease"
    ):
        raise DurableOperationGraphConflict("control message authority is invalid")
    operation_id = message.payload.get("operation_id")
    workload_id = message.payload.get("workload_id")
    lease_id = message.payload.get("lease_id")
    fencing_token = message.payload.get("fencing_token")
    if operation_id != operation_graph.operation_id:
        raise DurableOperationGraphConflict(
            "control message targets a different operation"
        )
    if message.state in ("acknowledged", "cancelled", "rejected", "expired"):
        operation_snapshot = operation_graph.snapshot()
        if operation_snapshot is None:
            raise DurableOperationGraphConflict("operation graph is missing")
        return OperationControlDeliveryResult(
            message_id=message_id,
            operation_id=operation_id,
            workload_id=workload_id,
            status=(
                "acknowledged"
                if message.state == "acknowledged"
                else "already_terminal"
            ),
            operation_revision=operation_snapshot.revision,
            agent_graph_revision=graph_snapshot.revision,
        )
    observed_at_ms = observed_at_ns // 1_000_000
    if (
        message.deadline_at_ms is not None
        and observed_at_ms >= message.deadline_at_ms
    ):
        expired = agent_graph.transition_message(
            expected_graph_revision=graph_snapshot.revision,
            owner_agent_id=owner_capsule_id,
            expected_mailbox_revision=mailbox.revision,
            message_id=message_id,
            state="expired",
            observed_at_ns=observed_at_ns,
            command_id=f"expire/{message_id}",
        ).snapshot
        operation_snapshot = operation_graph.snapshot()
        if operation_snapshot is None:
            raise DurableOperationGraphConflict("operation graph is missing")
        return OperationControlDeliveryResult(
            message_id=message_id,
            operation_id=operation_id,
            workload_id=workload_id,
            status="expired",
            operation_revision=operation_snapshot.revision,
            agent_graph_revision=expired.revision,
        )
    if message.state == "queued":
        graph_snapshot = agent_graph.transition_message(
            expected_graph_revision=graph_snapshot.revision,
            owner_agent_id=owner_capsule_id,
            expected_mailbox_revision=mailbox.revision,
            message_id=message_id,
            state="delivered",
            observed_at_ns=observed_at_ns,
            command_id=f"deliver/{message_id}",
        ).snapshot
        mailbox = next(
            item
            for item in graph_snapshot.mailboxes
            if item.owner_agent_id == owner_capsule_id
        )

    operation_snapshot = operation_graph.snapshot()
    if operation_snapshot is None:
        raise DurableOperationGraphConflict("operation graph is missing")
    workload = next(
        (item for item in operation_snapshot.workloads if item.workload_id == workload_id),
        None,
    )
    if workload is None or workload.owner_capsule_id != owner_capsule_id:
        raise DurableOperationGraphConflict(
            "control message workload owner is invalid"
        )
    if workload.lease_id != lease_id or workload.fencing_token != fencing_token:
        raise DurableOperationGraphConflict(
            "control message lease fencing does not match workload"
        )
    if workload.state not in ("cancel_requested", "cancelled"):
        operation_snapshot = operation_graph.transition_workload(
            workload_id,
            "cancel_requested",
            expected_operation_revision=operation_snapshot.revision,
            expected_workload_attempt=workload.attempt,
            observed_at_ns=observed_at_ns,
            command_id=f"owner-cancel/{message_id}",
        ).snapshot

    acknowledged = agent_graph.transition_message(
        expected_graph_revision=graph_snapshot.revision,
        owner_agent_id=owner_capsule_id,
        expected_mailbox_revision=mailbox.revision,
        message_id=message_id,
        state="acknowledged",
        observed_at_ns=observed_at_ns,
        command_id=f"acknowledge/{message_id}",
    ).snapshot
    return OperationControlDeliveryResult(
        message_id=message_id,
        operation_id=operation_id,
        workload_id=workload_id,
        status="acknowledged",
        operation_revision=operation_snapshot.revision,
        agent_graph_revision=acknowledged.revision,
    )


__all__ = [
    "CONTROL_DELIVERY_STATUSES",
    "OperationControlDeliveryResult",
    "deliver_operation_control_message",
]
