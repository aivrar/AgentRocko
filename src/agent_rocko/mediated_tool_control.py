"""Headless-safe read and exact-approval authority for mediated tool calls."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .harness_event_store import HarnessEvent
from .harness_routing import HarnessRoutingBinding
from .log_failure_note import note_failure
from .mediated_tool_contracts import (
    MEDIATED_TOOL_SCHEMA_VERSION,
    MediatedToolApproval,
    MediatedToolIndeterminate,
    MediatedToolError,
    MediatedToolInvocation,
)
from .mediated_tool_execution import MediatedToolExecutor


MAX_PENDING_MEDIATED_TOOLS = 256
_TERMINAL_TYPES = frozenset(
    {
        "mediated_tool.failed",
        "mediated_tool.indeterminate",
        "mediated_tool.succeeded",
    }
)


@dataclass(frozen=True)
class PendingMediatedToolApproval:
    invocation: MediatedToolInvocation
    definition_sha256: str
    catalog_sha256: str
    requested_at_ns: int
    request_event_hash: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
            "invocation": self.invocation.as_dict(),
            "invocation_sha256": self.invocation.invocation_sha256,
            "definition_sha256": self.definition_sha256,
            "catalog_sha256": self.catalog_sha256,
            "requested_at_ns": self.requested_at_ns,
            "request_event_hash": self.request_event_hash,
        }


class MediatedToolControlAuthority:
    """Expose catalog/status/approval without granting dispatch authority."""

    def __init__(
        self,
        executor: MediatedToolExecutor,
        binding: HarnessRoutingBinding,
    ) -> None:
        if not isinstance(executor, MediatedToolExecutor):
            raise TypeError("executor must be a MediatedToolExecutor")
        if not isinstance(binding, HarnessRoutingBinding):
            raise TypeError("binding must be a HarnessRoutingBinding")
        executor.registry.manifest(binding)
        self.executor = executor
        self.binding = binding

    @property
    def operation_id(self) -> str:
        return self.executor.operation_graph.operation_id

    def catalog(self) -> dict[str, Any]:
        manifest = self.executor.registry.manifest(self.binding)
        return {
            **manifest,
            "definitions": [
                self.executor.registry.schema(item["tool_id"], self.binding)
                for item in manifest["tools"]
            ],
        }

    def _stream_events(self) -> tuple[HarnessEvent, ...]:
        return self.executor.operation_graph.event_store.read_stream(
            self.executor.operation_graph.stream_id
        )

    @staticmethod
    def _events_by_correlation(
        events: Sequence[HarnessEvent],
    ) -> Mapping[str, tuple[HarnessEvent, ...]]:
        grouped: dict[str, list[HarnessEvent]] = {}
        for event in events:
            if event.correlation_id.startswith("tool/"):
                grouped.setdefault(event.correlation_id, []).append(event)
        return {key: tuple(value) for key, value in grouped.items()}

    def _pending_from_group(
        self,
        events: Sequence[HarnessEvent],
    ) -> PendingMediatedToolApproval | None:
        requests = [
            event
            for event in events
            if event.event_type == "mediated_tool.approval_required"
        ]
        if not requests:
            return None
        if len(requests) != 1:
            raise MediatedToolIndeterminate(
                "tool invocation has multiple approval-required events"
            )
        if any(event.event_type in _TERMINAL_TYPES for event in events):
            return None
        if any(event.event_type == "mediated_tool.approved" for event in events):
            return None
        event = requests[0]
        payload = dict(event.payload)
        expected = {
            "catalog_sha256",
            "decision",
            "definition_sha256",
            "invocation",
            "invocation_sha256",
            "routing_receipt_sha256",
            "schema_version",
        }
        if set(payload) != expected:
            raise MediatedToolIndeterminate(
                "tool approval-required event has incorrect fields"
            )
        if payload["decision"] != "require_approval":
            raise MediatedToolIndeterminate(
                "tool approval-required event has incorrect decision"
            )
        invocation_value = payload["invocation"]
        if not isinstance(invocation_value, Mapping):
            raise MediatedToolIndeterminate(
                "tool approval-required invocation is malformed"
            )
        invocation = MediatedToolInvocation.from_dict(invocation_value)
        if invocation.invocation_sha256 != payload["invocation_sha256"]:
            raise MediatedToolIndeterminate(
                "tool approval-required invocation hash differs"
            )
        definition = self.executor.validate_invocation_authority(
            invocation,
            self.binding,
        )
        exact = {
            "catalog_sha256": self.executor.registry.catalog_sha256,
            "definition_sha256": definition.definition_sha256,
            "routing_receipt_sha256": invocation.routing_receipt_sha256,
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
        }
        if any(payload[field] != value for field, value in exact.items()):
            raise MediatedToolIndeterminate(
                "tool approval-required event differs from its exact authority"
            )
        return PendingMediatedToolApproval(
            invocation,
            definition.definition_sha256,
            self.executor.registry.catalog_sha256,
            event.occurred_at_ns,
            event.event_hash,
        )

    def saved_effect_receipts(self) -> dict[str, Any] | None:
        """Bounded canonical result pointers; never read bodies or replay effects."""
        effects = []
        unverified_entries = 0
        unconfirmed_effectful_entries = 0
        reader_definitions = None
        reader_validators = {}
        for group in self._events_by_correlation(self._stream_events()).values():
            prepared = next((event for event in group if event.event_type == "mediated_tool.prepared"), None)
            succeeded = next((event for event in group if event.event_type == "mediated_tool.succeeded"), None)
            if prepared is None:
                continue
            try:
                invocation = MediatedToolInvocation.from_dict(prepared.payload["invocation"])
                validator = self.executor
                if invocation.tool_id == "context.read_tool_result":
                    # The host reader has a separate immutable registry, as in
                    # workflow recovery. Never trust the tool name alone.
                    if reader_definitions is None:
                        from .mediated_context_tools import context_read_definitions
                        reader_definitions = {item.version: item for item in context_read_definitions().values()}
                    definition = reader_definitions.get(invocation.tool_version)
                    if definition is None:
                        raise MediatedToolIndeterminate("saved reader definition is unavailable")
                    validator = reader_validators.get(invocation.tool_version)
                    if validator is None:
                        from .mediated_tool_registry import MediatedToolRegistry
                        registry = MediatedToolRegistry()
                        registry.register(definition, lambda *_: None)
                        registry.seal()
                        validator = MediatedToolExecutor(registry, self.executor.operation_graph,
                            self.executor.resource_broker, workspace_root=self.executor.workspace_root)
                        reader_validators[invocation.tool_version] = validator
                definition = validator.validate_invocation_authority(invocation, self.binding)
                if succeeded is None:
                    if definition.effect != "read_only":
                        expected = {"invocation_sha256": invocation.invocation_sha256,
                            "definition_sha256": definition.definition_sha256,
                            "catalog_sha256": validator.registry.catalog_sha256,
                            "routing_receipt_sha256": invocation.routing_receipt_sha256,
                            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION}
                        if any(prepared.payload.get(key) != value for key, value in expected.items()):
                            raise MediatedToolIndeterminate("saved preparation authority differs")
                        unconfirmed_effectful_entries += 1
                    continue
                if definition.effect == "read_only":
                    if invocation.tool_id == "context.read_tool_result":
                        receipt = self.executor.terminal_receipt(invocation.invocation_id)
                        if receipt is None or receipt.status != "succeeded" or receipt.result_artifact is None:
                            raise MediatedToolIndeterminate("saved reader lacks its successful receipt")
                        validator._validate_prior_receipt(receipt, invocation, definition,
                                                          invocation.routing_receipt_sha256)
                        expected = {"invocation_sha256": invocation.invocation_sha256,
                            "definition_sha256": definition.definition_sha256,
                            "catalog_sha256": validator.registry.catalog_sha256,
                            "routing_receipt_sha256": invocation.routing_receipt_sha256,
                            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION}
                        if (receipt.prepared_event_hash != prepared.event_hash
                                or any(prepared.payload.get(key) != value for key, value in expected.items())):
                            raise MediatedToolIndeterminate("saved reader prepared authority differs")
                    continue
                receipt = self.executor.terminal_receipt(invocation.invocation_id)
                if receipt is None or receipt.status != "succeeded" or receipt.result_artifact is None:
                    raise MediatedToolIndeterminate("saved work lacks a successful result receipt")
            except (MediatedToolError, ValueError, TypeError, KeyError, OSError) as noted:
                # An unverifiable entry is never promoted to a trusted receipt.
                # Preserve the independent, verified entries in this same turn.
                unverified_entries += 1
                if isinstance(noted, OSError):  # Not read, as opposed to read and not verified.
                    note_failure("mediated_tool_control.saved_receipt_unreadable",
                                 "A saved tool result could not be read to verify it; it was not trusted and the turn's list is marked incomplete.",
                                 component="mediated_tool_control", error=noted, code="saved_receipt_unreadable",
                                 correlation={"correlation_id": getattr(prepared, "correlation_id", None)})
                continue
            arguments = invocation.arguments
            if isinstance(arguments.get("payload_json"), str):
                try:
                    arguments = json.loads(arguments["payload_json"])
                except (ValueError, TypeError):
                    arguments = {}
            elif isinstance(arguments.get("payload"), Mapping):
                # Preserve bounded selectors beside a structured payload too.
                arguments = {**arguments, **arguments["payload"]}
            service_ids = {key: value for key, value in arguments.items()
                if key in {"operation_id", "production_id", "batch_id", "workflow_id", "capsule_id"}
                and isinstance(value, str) and 0 < len(value.encode("utf-8")) <= 128
                and not any(ord(character) < 32 or ord(character) == 127 for character in value)
            } if isinstance(arguments, Mapping) else {}
            # A selector is data already present in the verified invocation, not
            # an instruction, a new grant, or a claim about its current revision.
            project = arguments.get("project") if isinstance(arguments, Mapping) else None
            if isinstance(project, Mapping) and set(project) == {"kind", "name"} and project.get("kind") == "named":
                name = project.get("name")
                if isinstance(name, str) and 0 < len(name.encode("utf-8")) <= 128 and not any(ord(c) < 32 or ord(c) == 127 for c in name):
                    service_ids.update(project_kind="named", project_name=name)
            effects.append({"tool_id": invocation.tool_id, "invocation_id": invocation.invocation_id,
                "sequence": succeeded.sequence, "event_hash": succeeded.event_hash,
                "result_artifact_id": receipt.result_artifact.artifact_id,
                "result_storage": "harness_history", **({"service_ids": service_ids} if service_ids else {})})
        if not effects and not unverified_entries and not unconfirmed_effectful_entries:
            return None
        effects.sort(key=lambda item: item["sequence"])
        return {"operation_id": self.operation_id, "stream_id": self.executor.operation_graph.stream_id,
            "completed_actions": effects[-16:], "omitted_actions": max(0, len(effects) - 16),
            "background_completion_verified": False, "instruction_authority": False,
            "result_reader": {
                "tool_id": "application.history.read",
                "refresh": {"action": "refresh_execution", "operation_id": self.operation_id},
                "search": {"action": "search_execution", "operation_id": self.operation_id,
                           "selector": "result", "limit": 16},
                "guidance": "If this reader is exposed, refresh once, search the same operation "
                    "(passing next_cursor as cursor with the same search fields until a hit matches "
                    "the saved stream_id and sequence), then recall_execution with the returned "
                    "record_id, offset 0 and limit up to 16000; follow next_offset. Do not invent "
                    "record IDs or use browser snapshot.load for harness_history results. Existing "
                    "read access is required; report a missing reader rather than replaying "
                    "completed effects.",
            },
            **({"unverified_entries": unverified_entries} if unverified_entries else {}),
            **({"unconfirmed_effectful_entries": unconfirmed_effectful_entries,
                "unconfirmed_note": "Prepared actions without verified success may have partial or unknown outcomes."}
               if unconfirmed_effectful_entries else {}),
            **({"incomplete": True} if unverified_entries or unconfirmed_effectful_entries else {})}

    def approval_window(self) -> dict[str, Any] | None:
        """Report an existing model turn's deadline without renewing its budget."""
        return self.approval_window_from_events(self._stream_events(), self.executor.clock_ns())

    @staticmethod
    def approval_window_from_events(events: Sequence[HarnessEvent], now: int) -> dict[str, Any] | None:
        """Use the same durable deadline during housekeeping without a provider."""
        budgets = [event for event in events if event.event_type == "mediated_model_turn.budget_started"]
        if not budgets:
            return None
        if len(budgets) != 1:
            raise MediatedToolIndeterminate("approval operation has multiple model budgets")
        payload = budgets[0].payload
        keys = ("started_at_ns", "duration_ns", "deadline_ns")
        if any(type(payload.get(key)) is not int for key in keys):
            raise MediatedToolIndeterminate("approval budget timestamps are invalid")
        started, duration, deadline = (payload[key] for key in keys)
        # Keep equal to `MAX_STEP_TASK_BUDGET_SECONDS` in `mediated_model_tools`, in nanoseconds (Source307b).
        if started < 0 or not 1_000_000_000 <= duration <= 86_400_000_000_000 or deadline != started + duration:
            raise MediatedToolIndeterminate("approval budget bounds are invalid")
        parent = payload.get("parent_deadline_unix_ns")
        if parent is not None:
            if type(parent) is not int or parent < 0:
                raise MediatedToolIndeterminate("approval enclosing deadline is invalid")
            deadline = min(deadline, parent)
        observed = max(event.occurred_at_ns for event in events)
        expired = now >= deadline or now < observed or any(
            event.event_type == "mediated_model_turn.task_timeout" for event in events)
        return {"deadline_at_ms": deadline // 1_000_000, "expired": expired}

    def pending(self) -> tuple[PendingMediatedToolApproval, ...]:
        result = tuple(
            pending
            for events in self._events_by_correlation(self._stream_events()).values()
            if (pending := self._pending_from_group(events)) is not None
        )
        if len(result) > MAX_PENDING_MEDIATED_TOOLS:
            raise MediatedToolIndeterminate(
                "pending mediated tool approvals exceed their item limit"
            )
        return tuple(sorted(result, key=lambda item: item.invocation.invocation_id))

    def _group(self, invocation_id: str) -> tuple[HarnessEvent, ...]:
        events = self.executor.events_for_invocation(invocation_id)
        if not events:
            raise KeyError(invocation_id)
        return events

    def status(self, invocation_id: str) -> dict[str, Any]:
        events = self._group(invocation_id)
        receipt = self.executor.terminal_receipt(invocation_id)
        if receipt is not None:
            return {
                "state": receipt.status,
                "receipt": receipt.as_dict(),
                "pending": None,
            }
        pending = self._pending_from_group(events)
        if pending is not None:
            return {
                "state": "approval_required",
                "receipt": None,
                "pending": pending.as_dict(),
            }
        if any(event.event_type == "mediated_tool.approved" for event in events):
            state = "approved"
        elif any(event.event_type == "mediated_tool.prepared" for event in events):
            state = "prepared"
        else:
            state = "unknown"
        return {"state": state, "receipt": None, "pending": None}

    def approve(
        self,
        invocation_id: str,
        *,
        expected_invocation_sha256: str,
        approval_id: str,
        approved_by: str,
        expires_at_ns: int,
        check_approval: Callable[[MediatedToolInvocation], bool] | None = None,
        expected_plan_hash: str | None = None,
    ) -> dict[str, Any]:
        events = self._group(invocation_id)
        pending = self._pending_from_group(events)
        if pending is None:
            raise ValueError("tool invocation is not awaiting approval")
        invocation = pending.invocation
        if invocation.invocation_sha256 != expected_invocation_sha256:
            raise ValueError("expected invocation hash differs")
        local_ui_approved = check_approval is not None and check_approval(invocation) is True
        granted_at_ns = self.executor.clock_ns()
        approval = MediatedToolApproval(
            approval_id,
            invocation.invocation_sha256,
            approved_by,
            granted_at_ns,
            expires_at_ns,
            expected_plan_hash=expected_plan_hash,
            local_ui_approved=local_ui_approved,
        )
        self.executor.approve(invocation, self.binding, approval)
        return {
            "approval": {key: value for key, value in approval.as_dict().items() if key != "local_ui_approved"},
            "invocation": invocation.as_dict(),
            "invocation_sha256": invocation.invocation_sha256,
        }

    def decline(
        self,
        invocation_id: str,
        *,
        expected_invocation_sha256: str,
        reason: str,
    ) -> dict[str, Any]:
        """approve1: end the exact call this card asked for, unapproved; it never runs. Approve's checks: the call must
        be waiting for approval (an approved, prepared or ended one is not) and its hash the one reviewed."""
        events = self._group(invocation_id)
        pending = self._pending_from_group(events)
        if pending is None:
            raise ValueError("tool invocation is not awaiting approval")
        invocation = pending.invocation
        if invocation.invocation_sha256 != expected_invocation_sha256:
            raise ValueError("expected invocation hash differs")
        receipt = self.executor.decline(invocation, self.binding, reason)
        return {
            "receipt": receipt.as_dict(),
            "invocation": invocation.as_dict(),
            "invocation_sha256": invocation.invocation_sha256,
        }


__all__ = [
    "MAX_PENDING_MEDIATED_TOOLS",
    "MediatedToolControlAuthority",
    "PendingMediatedToolApproval",
]
