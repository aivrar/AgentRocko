"""H1/H2/H3-bound execution boundary for the canonical mediated-tool catalog."""

from __future__ import annotations

import json
import logging
import stat
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from .durable_operation_graph import DurableOperationGraphAuthority
from .global_resource_broker import GlobalResourceBroker
from .harness_artifacts import ImmutableHarnessArtifact
from .harness_event_store import HarnessEvent, HarnessEventSpec
from .harness_routing import HarnessRoutingBinding
from .log_failure_note import note_failure
from .mediated_tool_builtin import (
    WorkspacePathMissing,
    default_mediated_tool_registry,
    mediated_tool_invocation_for_binding,
)
from .mediated_tool_contracts import (
    MAX_MEDIATED_TOOL_APPROVAL_NS,
    MAX_MEDIATED_TOOL_ARGUMENT_BYTES,
    MAX_MEDIATED_TOOL_DEFINITIONS,
    MAX_MEDIATED_TOOL_FILE_BYTES,
    MAX_MEDIATED_TOOL_PROPERTIES,
    MAX_MEDIATED_TOOL_RESULT_BYTES,
    MAX_MEDIATED_TOOL_RESULT_HEAD_BYTES,
    MEDIATED_TOOL_SCHEMA_VERSION,
    READ_ONLY_REFUSAL_CODE,
    TOOL_EFFECTS,
    TOOL_PERMISSION_DECISIONS,
    TOOL_RECEIPT_STATUSES,
    MediatedToolApproval,
    MediatedToolApprovalLapsed,
    MediatedToolApprovalRequired,
    MediatedToolContext,
    MediatedToolDefinition,
    MediatedToolError,
    MediatedToolExecutionError,
    MediatedToolExecutionOutcome,
    MediatedToolHandler,
    MediatedToolIndeterminate,
    MediatedToolInvocation,
    MediatedToolActionLimitReached,
    MediatedToolGrantRefused,
    MediatedToolInvalidArguments,
    MediatedToolPermissionDenied,
    MediatedToolReceipt,
    _canonical_json,
    _opaque_id,
    _routing_sha256,
    _sha256,
)
from .mediated_tool_registry import MediatedToolRegistry
from .model_provider import CancellationSignal, ModelExecutionCancelled
from .start_change import START_CHANGE_TOOL_ID
from .follow_up_suggestions import START_SUGGESTED_TOOL_ID  # Source309b
from .operation_debug_log import OperationDebugLog, OperationDebugLogError


_ACTIVE_TOOL_WORKLOAD_STATES = frozenset({"running", "verifying"})
_COMFY_DRY_RUN_READ_ACTIONS = frozenset({"start", "model_bind"})
_TERMINAL_EVENT_TYPES = frozenset(
    {
        "mediated_tool.failed",
        "mediated_tool.indeterminate",
        "mediated_tool.succeeded",
    }
)


def _reject_json_constant(_value: str) -> Any:
    raise ValueError("non-finite JSON constant")


def _is_comfy_manage_dry_run_read(
    definition: MediatedToolDefinition,
    invocation: MediatedToolInvocation,
) -> bool:
    """Host-owned read-path predicate for explicit Comfy manage dry_run=true calls."""
    if definition.tool_id != "application.comfy.manage" or invocation.tool_id != "application.comfy.manage":
        return False
    arguments = invocation.arguments
    if not isinstance(arguments, Mapping):
        return False
    if "payload" in arguments:
        if "payload_json" in arguments:
            return False
        payload = arguments.get("payload")
    elif "payload_json" in arguments:
        raw = arguments.get("payload_json")
        if type(raw) is not str:
            return False
        try:
            payload = json.loads(raw, parse_constant=_reject_json_constant)
        except (TypeError, ValueError, RecursionError):
            return False
    else:
        return False
    if not isinstance(payload, Mapping):
        return False
    action = payload.get("action")
    if type(action) is not str or action not in _COMFY_DRY_RUN_READ_ACTIONS:
        return False
    return payload.get("dry_run") is True


def _invocation_approval_required(
    definition: MediatedToolDefinition,
    invocation: MediatedToolInvocation,
) -> bool:
    return definition.approval_required and not _is_comfy_manage_dry_run_read(definition, invocation)


def _approval_action(arguments: Any) -> str | None:
    """Source176: the action a paused call asked for, so the log can say what it waited on."""
    if not isinstance(arguments, Mapping):
        return None
    payload = arguments.get("payload")
    if payload is None and isinstance(arguments.get("payload_json"), str):
        try:
            payload = json.loads(arguments["payload_json"])
        except ValueError:
            return None
    action = payload.get("action") if isinstance(payload, Mapping) else None
    return action[:80] if isinstance(action, str) else None



def _service_failure(error, cancellation) -> dict:
    """STEP1-C (C1): the failure block of harness.tool.failed when a handler's error is a service's own refusal (an
    ApplicationServiceError with its fixed code and HTTP status): the service's code, its status as http_status and
    the kind (the code's own, else 429 resource, 5xx internal: AR's own service could not do it). A code that says the
    call was cancelled reads kind cancelled, with who stopped it when the invocation's cancellation signal is set.
    Never the exception's message. {} for any other error, and if anything here raises: it can't change the call."""
    try:
        from .application_services import ApplicationServiceError
        if not isinstance(error, ApplicationServiceError):
            # STEP1-D (D3): any other handler error: its kind from its class through the standard's own class table;
            # the code stays handler_failed, the class name as error_class, never the message. {} for a class the
            # table does not know, and for a cancel (left undeclared: a person's or caller's cancel is no failure).
            from .log_failure import class_kind, failure_fields
            # F12: a tool handler's own LookupError (the class itself, by name, as the class table matches) is a name
            # the caller asked for that does not exist (tool.schema for a name that is no tool ID,
            # mediated_tool_builtin.py): input. Only here: elsewhere AR raises it for its own missing routes.
            # F12 also: WorkspacePathMissing (read_range/file_hash for a workspace path that does not exist) is input.
            kind = ("input" if type(error).__name__ == "LookupError" or isinstance(error, WorkspacePathMissing)
                    else class_kind(type(error).__name__))
            return (failure_fields(error, kind=kind, code="handler_failed",
                                   words="A tool's handler could not do the call")
                    if kind and kind != "cancelled" else {})
        code, status = error.code, error.status
        if not isinstance(code, str) or not code or type(status) is not int:
            return {}
        from .log_failure import code_kind, failure_fields
        kind = code_kind(code) or ("resource" if status == 429 else "internal" if 500 <= status <= 599 else None)
        stopped_by = None
        if kind == "cancelled" and cancellation is not None:
            try:
                from .model_cancellation import cancellation_cause
                stopped_by = cancellation_cause(cancellation)
            except Exception:
                stopped_by = None
        return failure_fields(kind=kind, code=code[:128], http_status=status, stopped_by=stopped_by,
                              words="A tool's service call was cancelled" if kind == "cancelled"
                              else "A tool's service refused or could not do the call")
    except Exception:
        return {}


def _tool_failure_level(error, service_failure) -> int:
    """LD9: the level of harness.tool.failed. WARNING only for a caller's own input mistake (service_failure kind
    input, and a 4xx service refusal other than 429, or a LookupError / WorkspacePathMissing); else ERROR."""
    try:
        failure = service_failure.get("failure") if isinstance(service_failure, Mapping) else None
        if not isinstance(failure, Mapping) or failure.get("kind") != "input":
            return logging.ERROR
        from .application_services import ApplicationServiceError
        if isinstance(error, ApplicationServiceError):
            status = error.status
            if type(status) is int and 400 <= status < 500 and status != 429:
                return logging.WARNING
            return logging.ERROR
        if type(error).__name__ in {"LookupError", "WorkspacePathMissing"}:
            return logging.WARNING
        return logging.ERROR
    except Exception:
        return logging.ERROR

class _StartChangeSteps:
    """Host-only step runner for start_change (Source206). Each step is a whole call through this executor:
    validation, approval or task grant, preparation and receipt. A step that ran before in this request with the same
    arguments has the same id, so it replays from its receipt instead of running again."""

    def __init__(self, executor, parent, binding, cancellation):
        self.executor, self.parent, self.binding, self.cancellation = executor, parent, binding, cancellation

    def preflight(self):
        execution = getattr(self.executor.task_approval_authority, 'execution', None)
        check = getattr(execution, 'preflight_start_change', None)
        if check is None:
            raise PermissionError('start_change runs under a Full auto message, and this chat has no automatic task '
                                  'permission. Use the separate tools.')
        return check(self.parent)

    def _suggestions(self):
        """Source309b: the host's follow-up suggestions, or None where this executor has none."""
        execution = getattr(self.executor.task_approval_authority, 'execution', None)
        return getattr(getattr(execution, 'fabric', None), 'follow_up_suggestions', None)

    def suggest(self, root_id, reason):
        """Save this call as a suggestion the person can start. None when it can't be saved."""
        suggestions = self._suggestions()
        if suggestions is None:
            return None
        return suggestions.suggest(self.parent.operation_id, self.parent.workload_id, root_id=root_id,
                                   tool_id=self.parent.tool_id, arguments=self.parent.arguments, reason=reason)

    def suggestion(self, suggestion_id):
        """The saved call, only in the turn that answers the person's press on it."""
        suggestions = self._suggestions()
        if suggestions is None:
            raise PermissionError('This chat has no saved follow-up suggestions.')
        return suggestions.saved_call(self.parent.operation_id, self.parent.workload_id, suggestion_id)

    def suggestion_result(self, suggestion_id, event_type, payload):
        self._suggestions().record(suggestion_id, event_type, payload)

    def suggestion_made(self, saved):
        return self._suggestions().made(saved)

    def suggestion_workflow(self, saved):
        return self._suggestions().workflow_id(saved)

    def suggestion_lock(self, suggestion_id):
        return self._suggestions().lock(suggestion_id)

    def default_reviewer_available(self):
        """Phase 2 (start_change :53): whether a default reviewer connection exists for a host-added review. Read-only;
        None when this runner can't tell, which refuses nothing."""
        execution = getattr(self.executor.task_approval_authority, 'execution', None)
        harness = getattr(getattr(execution, 'fabric', None), 'harness', None)
        runtime = getattr(harness, 'runtime', None)
        return None if runtime is None else getattr(runtime, 'reviewer', None) is not None

    def in_use(self, capsule_ids):
        """Source259: which of these agent ids earlier work holds. Read-only."""
        execution = getattr(self.executor.task_approval_authority, 'execution', None)
        check = getattr(execution, 'identities_in_use', None)
        if check is None:
            raise PermissionError('start_change runs under a Full auto message, and this chat has no automatic task '
                                  'permission. Use the separate tools.')
        return check(list(capsule_ids))

    def workflows_in_use(self, workflow_ids):
        """Source303: which of these workflow ids earlier work holds. Read-only."""
        execution = getattr(self.executor.task_approval_authority, 'execution', None)
        check = getattr(execution, 'workflows_in_use', None)
        if check is None:
            raise PermissionError('start_change runs under a Full auto message, and this chat has no automatic task '
                                  'permission. Use the separate tools.')
        return check(list(workflow_ids))

    def _step(self, name, tool_id, arguments):
        from .start_change import step_id
        version = self.executor.registry.schema(tool_id, self.binding)['version']
        command = self.parent.arguments.get('command_id') or self.parent.arguments['suggestion_id']  # Source309b
        return version, step_id(self.parent, command, name,
                                {'tool_id': tool_id, 'tool_version': version, 'arguments': arguments})

    def ran(self, name, tool_id, arguments):
        """Source259: this request already called this exact step, so running it again replays it."""
        return bool(self.executor._events(self._step(name, tool_id, arguments)[1]))

    def run(self, name, tool_id, arguments):
        if self.cancellation is not None and self.cancellation.is_set():
            raise ModelExecutionCancelled()
        version, invocation_id = self._step(name, tool_id, arguments)
        created_at_ns = self.parent.created_at_ns
        for event in self.executor._events(invocation_id):
            stored = event.payload.get('invocation')
            if isinstance(stored, Mapping) and stored.get('invocation_id') == invocation_id:
                created_at_ns = stored['created_at_ns']  # The first attempt's own time, for an exact replay.
                break
        step = MediatedToolInvocation(
            invocation_id=invocation_id, operation_id=self.parent.operation_id,
            workload_id=self.parent.workload_id, workload_attempt=self.parent.workload_attempt,
            tool_id=tool_id, tool_version=version, arguments=arguments,
            routing_receipt_sha256=self.parent.routing_receipt_sha256, role_id=self.parent.role_id,
            selected_skill_ids=self.parent.selected_skill_ids, lease_id=self.parent.lease_id,
            fencing_token=self.parent.fencing_token, created_at_ns=created_at_ns)
        return self.executor.execute(step, self.binding, cancellation=self.cancellation)


class MediatedToolExecutor:
    """Sole dispatcher for exact tools inside an admitted H3 workload."""

    def __init__(
        self,
        registry: MediatedToolRegistry,
        operation_graph: DurableOperationGraphAuthority,
        resource_broker: GlobalResourceBroker,
        *,
        workspace_root: str | Path,
        debug_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] | None = None,
        task_approval_authority=None,
    ) -> None:
        if not isinstance(registry, MediatedToolRegistry) or not registry.sealed:
            raise TypeError("registry must be a sealed MediatedToolRegistry")
        if not isinstance(operation_graph, DurableOperationGraphAuthority):
            raise TypeError("operation_graph must be a DurableOperationGraphAuthority")
        if not isinstance(resource_broker, GlobalResourceBroker):
            raise TypeError("resource_broker must be a GlobalResourceBroker")
        supplied_root = Path(workspace_root)
        mode = supplied_root.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise ValueError("workspace_root must be a real directory")
        root = supplied_root.resolve(strict=True)
        if debug_log is not None and not isinstance(debug_log, OperationDebugLog):
            raise TypeError("debug_log must be an OperationDebugLog or null")
        if clock_ns is not None and not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        self.registry = registry
        self.operation_graph = operation_graph
        self.resource_broker = resource_broker
        self.workspace_root = root
        self.debug_log = debug_log
        self.clock_ns = time.time_ns if clock_ns is None else clock_ns
        self.task_approval_authority = task_approval_authority

    @staticmethod
    def _correlation_id(invocation_id: str) -> str:
        return f"tool/{invocation_id}"

    def _events(self, invocation_id: str) -> tuple[HarnessEvent, ...]:
        return self.operation_graph.event_store.read_correlation(
            self.operation_graph.stream_id,
            self._correlation_id(invocation_id),
        )

    def _invocation_execution_key(self, invocation_id: str) -> str:
        material = _canonical_json(
            [self.operation_graph.stream_id, invocation_id], name="tool execution identity"
        )
        return "tool-execution-" + _sha256(material)

    def events_for_invocation(self, invocation_id: str) -> tuple[HarnessEvent, ...]:
        """Return canonical events for one exact bounded invocation identity."""

        return self._events(_opaque_id(invocation_id, "invocation_id"))

    def validate_invocation_authority(
        self,
        invocation: MediatedToolInvocation,
        binding: HarnessRoutingBinding,
    ) -> MediatedToolDefinition:
        """Validate registry, routing, and arguments without executing the handler."""

        if not isinstance(invocation, MediatedToolInvocation):
            raise TypeError("invocation must be a MediatedToolInvocation")
        entry = self.registry.resolve(invocation.tool_id, invocation.tool_version)
        self._validate_binding(invocation, binding, entry.definition)
        entry.validate_arguments(invocation.arguments)
        return entry.definition

    def terminal_receipt(self, invocation_id: str) -> MediatedToolReceipt | None:
        """Reconstruct a terminal receipt without dispatching or replaying an effect."""

        terminal = self._terminal_event(self.events_for_invocation(invocation_id))
        if terminal is None:
            return None
        return self._receipt_from_terminal(terminal, replayed=True)

    def _append(
        self,
        invocation: MediatedToolInvocation,
        *,
        suffix: str,
        event_type: str,
        payload: Mapping[str, Any],
    ) -> HarnessEvent:
        events = self.operation_graph.event_store.append_command(
            command_id=f"tool:{invocation.invocation_id}:{suffix}",
            command={
                "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
                "invocation_sha256": invocation.invocation_sha256,
                "event_type": event_type,
                "payload": dict(payload),
            },
            stream_id=self.operation_graph.stream_id,
            stream_kind="operation",
            session=self.operation_graph.session,
            operation_id=self.operation_graph.operation_id,
            correlation_id=self._correlation_id(invocation.invocation_id),
            events=(HarnessEventSpec(event_type=event_type, payload=payload),),
        )
        return events[0]

    def _emit(
        self,
        invocation: MediatedToolInvocation,
        *,
        event_type: str,
        level: str,
        message: str,
        outcome: str,
        details: Mapping[str, Any],
        durable: bool = True,
    ) -> None:
        if self.debug_log is None:
            return
        try:
            self.debug_log.emit(
                level=level,
                event_type=event_type,
                component="mediated_tool_executor",
                message=message,
                correlation={
                    "invocation_id": invocation.invocation_id,
                    "operation_id": invocation.operation_id,
                    "workload_id": invocation.workload_id,
                    "lease_id": invocation.lease_id,
                },
                details=details,
                outcome=outcome,
                durable=durable,
            )
        except OperationDebugLogError:
            return

    @staticmethod
    def _validate_binding(
        invocation: MediatedToolInvocation,
        binding: HarnessRoutingBinding,
        definition: MediatedToolDefinition,
    ) -> str:
        if not isinstance(binding, HarnessRoutingBinding):
            raise TypeError("binding must be a HarnessRoutingBinding")
        observed_routing_sha256 = _routing_sha256(binding)
        if invocation.routing_receipt_sha256 != observed_routing_sha256:
            raise MediatedToolPermissionDenied("tool invocation routing hash differs")
        if invocation.role_id != binding.role.role_id:
            raise MediatedToolPermissionDenied("tool invocation role differs")
        selected = tuple(sorted(item.skill_id for item in binding.selected_skills))
        if invocation.selected_skill_ids != selected:
            raise MediatedToolPermissionDenied("tool invocation skill binding differs")
        authorities = set(binding.role.authorities)
        if not set(definition.required_authorities).issubset(authorities):
            raise MediatedToolPermissionDenied("role authority ceiling denies tool")
        if not set(definition.required_skill_ids).issubset(selected):
            raise MediatedToolPermissionDenied("selected skills do not permit tool")
        return observed_routing_sha256

    def _validate_active_workload(
        self,
        invocation: MediatedToolInvocation,
        *,
        now_ns: int,
    ) -> None:
        if invocation.operation_id != self.operation_graph.operation_id:
            raise MediatedToolPermissionDenied("tool operation identity differs")
        snapshot = self.operation_graph.snapshot()
        if snapshot is None or snapshot.status != "active":
            raise MediatedToolPermissionDenied("tool operation is not active")
        workload = next(
            (
                item
                for item in snapshot.workloads
                if item.workload_id == invocation.workload_id
            ),
            None,
        )
        if workload is None:
            raise MediatedToolPermissionDenied("tool workload is not in the operation")
        if workload.state not in _ACTIVE_TOOL_WORKLOAD_STATES:
            raise MediatedToolPermissionDenied("tool workload is not executing")
        if workload.attempt != invocation.workload_attempt:
            raise MediatedToolPermissionDenied("tool workload attempt differs")
        if (
            workload.lease_id != invocation.lease_id
            or workload.fencing_token != invocation.fencing_token
        ):
            raise MediatedToolPermissionDenied("tool workload fence differs")
        lease = self.resource_broker.lease_view(invocation.lease_id)
        receipt = lease.receipt
        if lease.status != "active" or now_ns >= receipt.expires_at_ns:
            raise MediatedToolPermissionDenied("tool resource lease is not active")
        request = receipt.request
        if (
            receipt.fencing_token != invocation.fencing_token
            or request.operation_id != invocation.operation_id
            or request.workload_id != invocation.workload_id
            or request.owner_instance_id != workload.owner_capsule_id
        ):
            raise MediatedToolPermissionDenied("tool resource receipt differs")

    @staticmethod
    def _terminal_event(events: Sequence[HarnessEvent]) -> HarnessEvent | None:
        terminal = [event for event in events if event.event_type in _TERMINAL_EVENT_TYPES]
        if len(terminal) > 1:
            raise MediatedToolIndeterminate("tool invocation has multiple terminal events")
        return None if not terminal else terminal[0]

    @staticmethod
    def _prepared_event(events: Sequence[HarnessEvent]) -> HarnessEvent | None:
        prepared = [
            event for event in events if event.event_type == "mediated_tool.prepared"
        ]
        if len(prepared) > 1:
            raise MediatedToolIndeterminate("tool invocation has multiple prepared events")
        return None if not prepared else prepared[0]

    @staticmethod
    def _approval_event(events: Sequence[HarnessEvent]) -> HarnessEvent | None:
        approvals = [
            event for event in events if event.event_type == "mediated_tool.approved"
        ]
        if len(approvals) > 1:
            raise MediatedToolIndeterminate("tool invocation has multiple approvals")
        return None if not approvals else approvals[0]

    @staticmethod
    def _receipt_from_terminal(
        terminal: HarnessEvent,
        *,
        replayed: bool,
    ) -> MediatedToolReceipt:
        payload = dict(terminal.payload)
        if "result_overflow" in payload:
            overflow = payload.pop("result_overflow")
            if payload.get("status") != "succeeded" or not isinstance(overflow, Mapping) or set(overflow) != {"archive"}:
                raise MediatedToolIndeterminate("terminal tool result overflow is invalid")
            if overflow["archive"] is not None:
                ImmutableHarnessArtifact(**dict(overflow["archive"]))
        failure_detail = payload.pop("failure_detail", None)
        if failure_detail is not None and (
            payload.get("status") != "failed" or not isinstance(failure_detail, str)
            or len(failure_detail.encode("utf-8")) > 6000
        ):
            raise MediatedToolIndeterminate("terminal tool failure detail is invalid")
        expected = {
            "approval_id",
            "catalog_sha256",
            "completed_at_ns",
            "decision",
            "definition_sha256",
            "error_code",
            "fencing_token",
            "invocation_sha256",
            "lease_id",
            "operation_id",
            "prepared_event_hash",
            "result_artifact",
            "routing_receipt_sha256",
            "schema_version",
            "started_at_ns",
            "status",
            "workload_attempt",
            "workload_id",
        }
        if set(payload) != expected:
            raise MediatedToolIndeterminate("terminal tool event has incorrect fields")
        return MediatedToolReceipt(
            **payload,
            terminal_event_hash=terminal.event_hash,
            replayed=replayed,
        )

    def _validate_prior_receipt(
        self,
        receipt: MediatedToolReceipt,
        invocation: MediatedToolInvocation,
        definition: MediatedToolDefinition,
        routing_sha256: str,
    ) -> None:
        expected = {
            "invocation_sha256": invocation.invocation_sha256,
            "definition_sha256": definition.definition_sha256,
            "catalog_sha256": self.registry.catalog_sha256,
            "routing_receipt_sha256": routing_sha256,
            "operation_id": invocation.operation_id,
            "workload_id": invocation.workload_id,
            "workload_attempt": invocation.workload_attempt,
            "lease_id": invocation.lease_id,
            "fencing_token": invocation.fencing_token,
        }
        for field, value in expected.items():
            if getattr(receipt, field) != value:
                raise MediatedToolIndeterminate(
                    f"prior tool receipt {field} differs from exact invocation"
                )

    def _existing_outcome(
        self,
        events: Sequence[HarnessEvent],
        invocation: MediatedToolInvocation,
        definition: MediatedToolDefinition,
        routing_sha256: str,
    ) -> MediatedToolExecutionOutcome | None:
        terminal = self._terminal_event(events)
        if terminal is None:
            return None
        receipt = self._receipt_from_terminal(terminal, replayed=True)
        self._validate_prior_receipt(receipt, invocation, definition, routing_sha256)
        if receipt.status == "indeterminate":
            raise MediatedToolIndeterminate("tool invocation is indeterminate")
        if receipt.status == "failed":
            raise MediatedToolExecutionError(
                receipt.error_code or "handler_failed",
                "tool invocation previously failed",
                receipt=receipt,
                failure_detail=terminal.payload.get("failure_detail"),
            )
        artifact = receipt.result_artifact
        if artifact is None:
            raise MediatedToolIndeterminate("succeeded tool receipt lacks its artifact")
        content = self.operation_graph.artifact_store.read(artifact)
        result = json.loads(content.decode("utf-8"))
        if not isinstance(result, Mapping):
            raise MediatedToolIndeterminate("tool result artifact is not an object")
        return MediatedToolExecutionOutcome(receipt, result, terminal.payload.get("result_overflow"))

    @staticmethod
    def _validate_prepared_event(
        prepared: HarnessEvent,
        invocation: MediatedToolInvocation,
        definition: MediatedToolDefinition,
        catalog_sha256: str,
        routing_sha256: str,
    ) -> None:
        payload = dict(prepared.payload)
        expected = {
            "approval_id",
            "catalog_sha256",
            "decision",
            "definition_sha256",
            "invocation",
            "invocation_sha256",
            "routing_receipt_sha256",
            "schema_version",
        }
        if set(payload) != expected:
            raise MediatedToolIndeterminate("prepared tool event has incorrect fields")
        exact = {
            "catalog_sha256": catalog_sha256,
            "definition_sha256": definition.definition_sha256,
            "invocation": invocation.as_dict(),
            "invocation_sha256": invocation.invocation_sha256,
            "routing_receipt_sha256": routing_sha256,
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
        }
        for field, value in exact.items():
            if payload[field] != value:
                raise MediatedToolIndeterminate(
                    f"prepared tool event {field} differs from exact invocation"
                )
        decision = payload.get("decision")
        approval_id = payload.get("approval_id")
        if decision not in {"allow", "require_approval"} or (
            decision == "require_approval"
        ) != (approval_id is not None):
            raise MediatedToolIndeterminate(
                "prepared tool event approval does not match decision"
            )

    def approve(
        self,
        invocation: MediatedToolInvocation,
        binding: HarnessRoutingBinding,
        approval: MediatedToolApproval,
    ) -> MediatedToolApproval:
        try:
            return self._approve(invocation, binding, approval)
        except Exception as error:
            if isinstance(invocation, MediatedToolInvocation):
                self._emit(
                    invocation,
                    event_type="harness.tool.approval.rejected",
                    level="WARNING",
                    message="Mediated tool approval was rejected",
                    outcome="rejected",
                    details={
                        "exception_type": type(error).__name__,
                        "error_code": getattr(error, "code", "approval_rejected"),
                    },
                )
            raise

    def _approve(
        self,
        invocation: MediatedToolInvocation,
        binding: HarnessRoutingBinding,
        approval: MediatedToolApproval,
    ) -> MediatedToolApproval:
        if not isinstance(invocation, MediatedToolInvocation):
            raise TypeError("invocation must be a MediatedToolInvocation")
        if not isinstance(approval, MediatedToolApproval):
            raise TypeError("approval must be a MediatedToolApproval")
        entry = self.registry.resolve(invocation.tool_id, invocation.tool_version)
        definition = entry.definition
        routing_sha256 = self._validate_binding(invocation, binding, definition)
        entry.validate_arguments(invocation.arguments)
        if not _invocation_approval_required(definition, invocation):
            raise MediatedToolPermissionDenied("tool does not accept approval")
        if approval.invocation_sha256 != invocation.invocation_sha256:
            raise MediatedToolPermissionDenied("approval is bound to another invocation")
        now_ns = self.clock_ns()
        if not self._approval_in_time(approval, now_ns):
            raise MediatedToolPermissionDenied("approval is not currently valid")
        self._validate_active_workload(invocation, now_ns=now_ns)
        if approval.task_grant is not None:
            if self.task_approval_authority is None:
                raise MediatedToolPermissionDenied('task approval authority is unavailable')
            self.task_approval_authority.authorize(invocation, previous=approval)
        with self.operation_graph.event_store.acquire_execution_lease(
            self._invocation_execution_key(invocation.invocation_id)
        ):
            self._validate_active_workload(invocation, now_ns=now_ns)
            events = self._events(invocation.invocation_id)
            if self._terminal_event(events) is not None:
                raise MediatedToolPermissionDenied(
                    "terminal tool invocation cannot be approved"
                )
            if self._approval_event(events) is not None:
                raise MediatedToolPermissionDenied("tool invocation is already approved")
            event = self._append(
                invocation,
                suffix="approved",
                event_type="mediated_tool.approved",
                payload={
                    "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
                    "invocation_sha256": invocation.invocation_sha256,
                    "definition_sha256": definition.definition_sha256,
                    "catalog_sha256": self.registry.catalog_sha256,
                    "routing_receipt_sha256": routing_sha256,
                    "approval": approval.as_dict(),
                },
            )
        self._emit(
            invocation,
            event_type="harness.tool.approved",
            level="INFO",
            message="Exact mediated tool invocation approved",
            outcome="approved",
            details={
                "approval_id": approval.approval_id,
                "approved_by": approval.approved_by,
                "expires_at_ns": approval.expires_at_ns,
                "event_hash": event.event_hash,
            },
        )
        return approval

    @staticmethod
    def _approval_in_time(approval, now_ns):
        """Source309c: an approval that rests on a task permission is in time for as long as that permission is,
        and the permission's authority answers that live (its authorize runs right after this check, at both call
        sites, and each authority checks its own time). The record's own expiry is the permission's first one; it is
        kept for the exact-copy compare and bounds only an approval with no task permission behind it."""
        if now_ns < approval.granted_at_ns:
            return False
        return approval.task_grant is not None or now_ns < approval.expires_at_ns

    def _paused(self, invocation: MediatedToolInvocation, *, task_grant: bool) -> None:
        # Source176: the one place a call stops for a person; live checks count these per run.
        self._emit(
            invocation,
            event_type="harness.tool.approval.paused",
            level="INFO",
            message="Mediated tool invocation is waiting for a person's approval",
            outcome="waiting",
            details={"tool_id": invocation.tool_id, "action": _approval_action(invocation.arguments),
                     "task_grant": task_grant},
        )

    def execute(
        self,
        invocation: MediatedToolInvocation,
        binding: HarnessRoutingBinding,
        *,
        cancellation: CancellationSignal | None = None,
        result_page_bytes: int | None = None,
        archive_oversized_result: Callable[[bytes], dict[str, Any] | None] | None = None,
    ) -> MediatedToolExecutionOutcome:
        # Only model turns with a scoped pager supply an archive callback.
        # ctxfit1 F5: host-only page room from the mediated model runner; it only ever lowers a page's bound.
        if result_page_bytes is not None and (type(result_page_bytes) is not int or result_page_bytes < 1):
            raise TypeError("result_page_bytes must be a positive integer or None")
        try:
            return self._execute_once(invocation, binding, cancellation=cancellation,
                                      result_page_bytes=result_page_bytes, archive_oversized_result=archive_oversized_result)
        except MediatedToolApprovalRequired:
            # Reuse the exact manual approval path. The first pass established
            # that this invocation is fresh, active, and needs approval; no
            # prepared or terminal effect is automatically reauthorized.
            if self.task_approval_authority is None:
                self._paused(invocation, task_grant=False)
                raise
            try:
                approval = self.task_approval_authority.authorize(invocation)
            except (MediatedToolInvalidArguments, MediatedToolActionLimitReached) as error:
                return self._reject_before_execution(invocation, binding, error, cancellation=cancellation)
            except MediatedToolGrantRefused as error:  # B2: only the grant's own refusal; other denials end the turn.
                return self._refuse_task_permission(invocation, binding, error, cancellation=cancellation)
            if approval is None:
                # Source207: a call Full auto never covers but the task can do a covered way ends with that way.
                refusal = getattr(self.task_approval_authority, 'full_auto_refusal', None)
                reason = refusal(invocation) if refusal is not None else None
                if reason:
                    rejected = MediatedToolInvalidArguments(reason)
                    rejected.next_step = getattr(reason, "next_step", None)  # Source243: the way forward, typed.
                    return self._reject_before_execution(invocation, binding, rejected, cancellation=cancellation)
                self._paused(invocation, task_grant=True)
                raise
            try:
                self.approve(invocation, binding, approval)
            except MediatedToolGrantRefused as error:  # B2: the grant changed between its two checks.
                return self._refuse_task_permission(invocation, binding, error, cancellation=cancellation)
            return self._execute_once(invocation, binding, cancellation=cancellation,
                                      result_page_bytes=result_page_bytes, archive_oversized_result=archive_oversized_result)
        except MediatedToolExecutionError:
            raise
        except Exception as error:
            if isinstance(invocation, MediatedToolInvocation):
                self._emit(
                    invocation,
                    event_type="harness.tool.rejected",
                    level="WARNING",
                    message="Mediated tool invocation was rejected before success",
                    outcome="rejected",
                    details={
                        "exception_type": type(error).__name__,
                        "error_code": getattr(error, "code", "invocation_rejected"),
                    },
                )
            raise

    def _read_only_level(self, invocation, definition, routing_sha256, events, now_ns, cancellation):
        """Record a live Read only refusal under the invocation lease, before preparation."""
        check = getattr(self.task_approval_authority, "level_refusal", None)
        words = check(invocation) if check is not None else None
        if words:
            approved = self._approval_event(events) is not None
            self._record_pre_execution_refusal(
                invocation, definition, routing_sha256, now_ns,
                MediatedToolGrantRefused(self._permission_refusal_words(words, approved=approved)),
                READ_ONLY_REFUSAL_CODE, "permission-level-refused", "Tool refused before execution",
                cancellation=cancellation,
            )

    def _reject_input(self, invocation, binding, error, *, cancellation=None):
        return self._reject_before_execution(invocation, binding, error, cancellation=cancellation)

    def _refuse_task_permission(self, invocation, binding, error, *, cancellation=None):
        """B2: a call the task grant itself refuses (MediatedToolGrantRefused) ends the call, not the turn. It is saved
        and answered like Source207's Full auto refusal, before approval, preparation or a handler call. A workspace
        attempt limit is not that type: host test stages and the partial-work summary read that exact error."""
        if isinstance(error, MediatedToolActionLimitReached):
            return self._reject_before_execution(invocation, binding, error, cancellation=cancellation)
        rejected = MediatedToolInvalidArguments(self._permission_refusal_words(error))
        return self._reject_before_execution(invocation, binding, rejected, cancellation=cancellation, check_level=True)

    @staticmethod
    def _permission_refusal_words(error, *, approved=False):
        return (f"Permission refused: {error}. This call was "
                + ("approved earlier but not run" if approved else "not approved or run")
                + ". Do not retry it unchanged; finish with what you have, or ask the person for the permission it needs.")

    def _reject_before_execution(self, invocation, binding, error, *, cancellation=None, check_level=False):
        """Persist an input, grant or card refusal before approval and preparation."""
        if isinstance(error, MediatedToolActionLimitReached):
            code, suffix = "action_limit_reached", "action-limit-reached"
            message = ("Research action limit reached" if invocation.tool_id in {"web.search", "web.read_page"}
                       else "Automatic action limit reached")
        elif isinstance(error, MediatedToolInvalidArguments):
            code, suffix, message = "invalid_arguments", "input-rejected", "Tool input rejected before approval or execution"
        elif isinstance(error, MediatedToolApprovalLapsed):  # approve1: a card nobody approved; nothing ran.
            code, suffix, message = error.code, "approval-lapsed", "Tool call was not approved; it did not run"
        else:
            raise TypeError("unsupported pre-execution refusal")
        definition = self.registry.resolve(invocation.tool_id, invocation.tool_version).definition
        routing_sha256 = self._validate_binding(invocation, binding, definition)
        with self.operation_graph.event_store.acquire_execution_lease(
            self._invocation_execution_key(invocation.invocation_id)
        ):
            now_ns = self.clock_ns()
            self._validate_active_workload(invocation, now_ns=now_ns)
            events = self._events(invocation.invocation_id)
            existing = self._existing_outcome(events, invocation, definition, routing_sha256)
            if existing is not None:
                return existing
            prepared = self._prepared_event(events)
            if prepared is None and check_level and definition.effect != "read_only":
                self._read_only_level(invocation, definition, routing_sha256, events, now_ns, cancellation)
            if prepared is not None or self._approval_event(events) is not None:
                raise MediatedToolIndeterminate("input rejection raced with tool approval or preparation")
            self._record_pre_execution_refusal(
                invocation, definition, routing_sha256, now_ns, error, code, suffix, message,
                cancellation=cancellation,
            )

    def _record_pre_execution_refusal(
        self, invocation, definition, routing_sha256, now_ns, error, code, suffix, message, *, cancellation,
    ):
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        from .mediated_failure_progress import service_failure_detail
        failure_detail = service_failure_detail(error)  # Source243: the one detail writer, typed facts included.
        terminal = self._append(
            invocation, suffix=suffix, event_type="mediated_tool.failed",
            payload={**self._terminal_payload(
                invocation, definition=definition, routing_sha256=routing_sha256,
                decision="deny", approval_id=None, status="failed", result_artifact=None,
                error_code=code, started_at_ns=now_ns, completed_at_ns=now_ns,
                prepared_event_hash=None,
            ), "failure_detail": failure_detail},
        )
        receipt = self._receipt_from_terminal(terminal, replayed=False)
        self._emit(invocation, event_type="harness.tool.rejected", level="WARNING",
            message=message, outcome="rejected",
            details={**receipt.as_dict(), "failure_detail": failure_detail})
        raise MediatedToolExecutionError(code, "tool input rejected" if code == "invalid_arguments" else message,
            receipt=receipt, failure_detail=failure_detail) from error

    def decline(self, invocation, binding, reason):
        """approve1: end a call that waits for a person's approval and was not approved; it never runs. Only through
        _reject_before_execution, whose guards are unchanged: a terminal call returns its saved receipt, an approved
        or prepared one stays indeterminate. Nothing here approves, prepares, runs or retries. `reason` is one of
        APPROVAL_LAPSE_REASONS (checked by MediatedToolApprovalLapsed); the receipt is returned."""
        lapsed = MediatedToolApprovalLapsed(reason)
        if not any(event.event_type == "mediated_tool.approval_required"
                   for event in self._events(invocation.invocation_id)):
            raise MediatedToolPermissionDenied("only a call waiting for approval can be declined")
        try:
            outcome = self._reject_before_execution(invocation, binding, lapsed)
        except MediatedToolExecutionError as ended:
            if ended.receipt is None:
                raise
            return ended.receipt
        return outcome.receipt  # Already succeeded before this: its saved receipt, unchanged.

    def _execute_once(
        self,
        invocation: MediatedToolInvocation,
        binding: HarnessRoutingBinding,
        *,
        cancellation: CancellationSignal | None,
        result_page_bytes: int | None = None,
        archive_oversized_result: Callable[[bytes], dict[str, Any] | None] | None = None,
    ) -> MediatedToolExecutionOutcome:
        if not isinstance(invocation, MediatedToolInvocation):
            raise TypeError("invocation must be a MediatedToolInvocation")
        entry = self.registry.resolve(invocation.tool_id, invocation.tool_version)
        definition = entry.definition
        routing_sha256 = self._validate_binding(invocation, binding, definition)
        try:
            arguments = entry.validate_arguments(invocation.arguments)
        except (TypeError, ValueError) as error:
            # Catch only input validation. Routing, fencing, storage and handler
            # failures retain their own classifications and recovery rules.
            argument_type = getattr(error, "argument_type", None)
            extra = (
                f" If this tool's schema is not loaded yet, call tool.schema with "
                f'{{"tool_id": "{definition.tool_id}"}} first so your client has its exact '
                f"schema, then pass {argument_type['argument']!r} as a JSON object rather "
                "than an encoded string."
                if isinstance(argument_type, Mapping)
                and argument_type.get("expected") == "object"
                and argument_type.get("received") == "string"
                else ""
            )
            rejected = MediatedToolInvalidArguments(
                f"{error}. Nothing was approved or executed. Correct the arguments "
                f"using this tool's schema before making a new call.{extra}"
            )
            rejected.argument_type = argument_type  # Source248: typed in the saved detail.
            return self._reject_input(invocation, binding, rejected, cancellation=cancellation)
        now_ns = self.clock_ns()
        self._validate_active_workload(invocation, now_ns=now_ns)
        with self.operation_graph.event_store.acquire_execution_lease(
            self._invocation_execution_key(invocation.invocation_id)
        ):
            now_ns = self.clock_ns()
            self._validate_active_workload(invocation, now_ns=now_ns)
            events = self._events(invocation.invocation_id)
            existing = self._existing_outcome(
                events,
                invocation,
                definition,
                routing_sha256,
            )
            if existing is not None:
                return existing
            prepared = self._prepared_event(events)
            if prepared is not None:
                self._validate_prepared_event(
                    prepared,
                    invocation,
                    definition,
                    self.registry.catalog_sha256,
                    routing_sha256,
                )
                indeterminate_approval_id = self._approval_id(
                    events,
                    invocation,
                    definition,
                    routing_sha256,
                    now_ns,
                    require_current=False,
                )
                if prepared.payload.get("approval_id") != indeterminate_approval_id:
                    raise MediatedToolIndeterminate(
                        "prepared tool event approval differs from recorded approval"
                    )
                terminal = self._append(
                    invocation,
                    suffix="indeterminate",
                    event_type="mediated_tool.indeterminate",
                    payload=self._terminal_payload(
                        invocation,
                        definition=definition,
                        routing_sha256=routing_sha256,
                        decision=(
                            "require_approval"
                            if indeterminate_approval_id is not None
                            else "allow"
                        ),
                        approval_id=indeterminate_approval_id,
                        status="indeterminate",
                        result_artifact=None,
                        error_code="interrupted_after_prepare",
                        started_at_ns=prepared.occurred_at_ns,
                        completed_at_ns=now_ns,
                        prepared_event_hash=prepared.event_hash,
                    ),
                )
                receipt = self._receipt_from_terminal(terminal, replayed=False)
                self._emit(
                    invocation,
                    event_type="harness.tool.indeterminate",
                    level="ERROR",
                    message="Prepared tool invocation lacked terminal evidence",
                    outcome="indeterminate",
                    details=receipt.as_dict(),
                )
                raise MediatedToolIndeterminate(
                    "tool invocation interrupted after prepare"
                )

            # Exact terminal replay and uncertain preparation take precedence.
            if cancellation is not None and cancellation.is_set():
                raise ModelExecutionCancelled()
            comfy_dry_run_read = _is_comfy_manage_dry_run_read(definition, invocation)
            approval_required = definition.approval_required and not comfy_dry_run_read
            effectful = definition.effect != "read_only" and not comfy_dry_run_read
            approval_event = self._approval_event(events) if approval_required else None
            if effectful and approval_event is not None:
                self._read_only_level(invocation, definition, routing_sha256, events, now_ns, cancellation)
            try:
                approval_id = (
                    self._approval_id(
                        events, invocation, definition, routing_sha256, now_ns,
                    )
                    if approval_required
                    else None
                )
                run_approval = (None if approval_event is None else
                                MediatedToolApproval(**dict(approval_event.payload['approval'])))
                permission_save_approver = None
                permission_message_live = None
                if (invocation.tool_id == 'application.models.fleet.effects'
                        and _approval_action(invocation.arguments) == 'endpoints.harness_save'
                        and run_approval is not None and run_approval.task_grant is None
                        and self.task_approval_authority is not None):
                    # A card can outlive the originating message. Recheck the same rule before preparing the save.
                    checked = self.task_approval_authority.authorize(invocation, previous=run_approval)
                    if checked == run_approval:
                        permission_save_approver = run_approval.approved_by

                        def permission_message_live(raising):
                            return self.task_approval_authority.permission_message_live(invocation, raising=raising)
            except MediatedToolGrantRefused:
                # The live level can change while an existing approval is revalidated.
                if effectful:
                    now_ns = self.clock_ns()
                    self._validate_active_workload(invocation, now_ns=now_ns)
                    self._read_only_level(invocation, definition, routing_sha256, events, now_ns, cancellation)
                raise

            # Grant revalidation can take other locks. Reserve the settings writer
            # only for the final level check and the durable execution decision.
            guard = getattr(self.task_approval_authority, "guard_effect_preparation", None) if effectful else None
            standing_guard = (
                getattr(self.task_approval_authority, "guard_standing_preparation", None)
                if effectful and run_approval is not None and run_approval.task_grant is not None
                else None
            )
            with (guard() if guard is not None else nullcontext()), (
                standing_guard(invocation, run_approval) if standing_guard is not None else nullcontext()
            ):
                now_ns = self.clock_ns()
                self._validate_active_workload(invocation, now_ns=now_ns)
                if effectful:
                    self._read_only_level(invocation, definition, routing_sha256, events, now_ns, cancellation)
                if cancellation is not None and cancellation.is_set():
                    raise ModelExecutionCancelled()
                decision = "require_approval" if approval_required else "allow"
                if approval_required and approval_id is None:
                    required = self._append(
                        invocation,
                        suffix="approval-required",
                        event_type="mediated_tool.approval_required",
                        payload={
                            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
                            "invocation": invocation.as_dict(),
                            "invocation_sha256": invocation.invocation_sha256,
                            "definition_sha256": definition.definition_sha256,
                            "catalog_sha256": self.registry.catalog_sha256,
                            "routing_receipt_sha256": routing_sha256,
                            "decision": "require_approval",
                        },
                    )
                    self._emit(
                        invocation,
                        event_type="harness.tool.approval.required",
                        level="INFO",
                        message="Mediated tool invocation requires exact approval",
                        outcome="waiting",
                        details={"event_hash": required.event_hash},
                    )
                    raise MediatedToolApprovalRequired(
                        "exact durable tool approval is required"
                    )

                prepared = self._append(
                    invocation,
                    suffix="prepared",
                    event_type="mediated_tool.prepared",
                    payload={
                        "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
                        "invocation": invocation.as_dict(),
                        "invocation_sha256": invocation.invocation_sha256,
                        "definition_sha256": definition.definition_sha256,
                        "catalog_sha256": self.registry.catalog_sha256,
                        "routing_receipt_sha256": routing_sha256,
                        "decision": decision,
                        "approval_id": approval_id,
                    },
                )
            self._emit(
                invocation,
                event_type="harness.tool.prepared",
                level="INFO",
                message="Mediated tool invocation prepared",
                outcome="prepared",
                details={
                    "tool_id": definition.tool_id,
                    "tool_version": definition.version,
                    "effect": definition.effect,
                    "decision": decision,
                    "approval_id": approval_id,
                    "arguments_sha256": _sha256(
                        _canonical_json(arguments, name="tool arguments")
                    ),
                    "prepared_event_hash": prepared.event_hash,
                    # Source141/142: name the file and page a read-only tool read, so a review can be checked
                    # against its whole change.
                    **({"path": arguments["path"]} if definition.effect == "read_only"
                       and isinstance(arguments.get("path"), str) and len(arguments["path"]) <= 1024 else {}),
                    **({key: arguments[key] for key in ("offset", "limit", "start_line", "line_count") if type(arguments.get(key)) is int}
                       if definition.effect == "read_only" else {}),
                },
            )
            admit_workspace_run = None
            if (invocation.tool_id == 'application.workspaces.run_tests'
                    and run_approval is not None and run_approval.task_grant is not None):
                def admit_workspace_run():
                    if cancellation is not None and cancellation.is_set():
                        raise ModelExecutionCancelled()
                    self._validate_active_workload(invocation, now_ns=self.clock_ns())
                    self.task_approval_authority.admit_workspace_run(invocation, previous=run_approval)

            context = MediatedToolContext(
                workspace_root=self.workspace_root,
                operation_id=invocation.operation_id,
                workload_id=invocation.workload_id,
                invocation_id=invocation.invocation_id,
                lease_id=invocation.lease_id,
                fencing_token=invocation.fencing_token,
                started_at_ns=prepared.occurred_at_ns,
                cancellation=cancellation,
                routing_binding=binding,
                admit_workspace_run=admit_workspace_run,
                task_grant=None if run_approval is None else run_approval.task_grant,
                expected_plan_hash=None if run_approval is None else run_approval.expected_plan_hash,
                local_ui_approved=run_approval is not None and run_approval.local_ui_approved,
                permission_save_approver=permission_save_approver,
                permission_message_live=permission_message_live,
                start_change=(_StartChangeSteps(self, invocation, binding, cancellation)
                              if invocation.tool_id in {START_CHANGE_TOOL_ID, START_SUGGESTED_TOOL_ID} else None),
                result_page_bytes=result_page_bytes,
            )
            try:
                # Close the preparation-to-handler race under the same receipt
                # boundary. Cancellation here gets a terminal failure receipt;
                # successful handlers still persist success before returning.
                if cancellation is not None and cancellation.is_set():
                    raise ModelExecutionCancelled()
                raw_result = entry.handler(context, arguments)
                if not isinstance(raw_result, Mapping):
                    raise TypeError("tool handler result must be an object")
                result = dict(raw_result)
                result_bytes = _canonical_json(result, name="tool result")
                oversized_body = None
                if len(result_bytes) > definition.max_result_bytes:
                    if archive_oversized_result is None:
                        raise ValueError("tool result exceeds its byte limit")
                    oversized_body = result_bytes
                    result = {"size_bytes": len(oversized_body), "sha256": _sha256(oversized_body),
                              "text_head": oversized_body[:MAX_MEDIATED_TOOL_RESULT_HEAD_BYTES].decode("utf-8", "ignore"),
                              **({"ok": result["ok"]} if type(result.get("ok")) is bool else {})}
                    result_bytes = _canonical_json(result, name="bounded tool result")
                artifact = self.operation_graph.artifact_store.put_bytes(
                    result_bytes,
                    media_type=(
                        "application/vnd.agent-rocko.mediated-tool-result+json"
                    ),
                )
            except Exception as error:
                completed_at_ns = self.clock_ns()
                from .mediated_failure_progress import service_failure_detail
                failure_detail = service_failure_detail(error)
                failure_code = "cancelled" if isinstance(error, ModelExecutionCancelled) else "handler_failed"
                terminal = self._append(
                    invocation,
                    suffix="failed",
                    event_type="mediated_tool.failed",
                    payload={**self._terminal_payload(
                        invocation,
                        definition=definition,
                        routing_sha256=routing_sha256,
                        decision=decision,
                        approval_id=approval_id,
                        status="failed",
                        result_artifact=None,
                        error_code=failure_code,
                        started_at_ns=prepared.occurred_at_ns,
                        completed_at_ns=completed_at_ns,
                        prepared_event_hash=prepared.event_hash,
                    ), "failure_detail": failure_detail},
                )
                receipt = self._receipt_from_terminal(terminal, replayed=False)
                service_failure = _service_failure(error, cancellation)  # STEP1-C (C1)
                self._emit(
                    invocation,
                    event_type="harness.tool.failed",
                    level=logging.getLevelName(_tool_failure_level(error, service_failure)),
                    message="Mediated tool invocation failed",
                    outcome="failed",
                    details={
                        **receipt.as_dict(),
                        "exception_type": type(error).__name__,
                        "exception_message": str(error),
                        **service_failure,
                    },
                )
                raise MediatedToolExecutionError(
                    failure_code,
                    "mediated tool execution failed",
                    receipt=receipt,
                    failure_detail=failure_detail,
                ) from error

            result_overflow = None
            if oversized_body is not None:
                # Commit the mandatory bounded artifact before spending storage on optional full recall.
                archive = None
                try:
                    archive = archive_oversized_result(oversized_body)
                except Exception as error:
                    note_failure("mediated_model_turn.result_archive_failed",
                                 "The oversized tool result could not be archived.",
                                 component="mediated_tool_executor", error=error, code="archive_unavailable")
                result_overflow = {"archive": archive}
            completed_at_ns = self.clock_ns()
            terminal = self._append(
                invocation,
                suffix="succeeded",
                event_type="mediated_tool.succeeded",
                payload={**self._terminal_payload(
                    invocation,
                    definition=definition,
                    routing_sha256=routing_sha256,
                    decision=decision,
                    approval_id=approval_id,
                    status="succeeded",
                    result_artifact=artifact,
                    error_code=None,
                    started_at_ns=prepared.occurred_at_ns,
                    completed_at_ns=completed_at_ns,
                    prepared_event_hash=prepared.event_hash,
                ), **({"result_overflow": result_overflow} if result_overflow is not None else {})},
            )
            receipt = self._receipt_from_terminal(terminal, replayed=False)
            # L3 (live 2026-11-23): a reply refused for size reaches the model as {"ok": false, "status": 413}; the
            # call itself completed (its durable receipt, replay and approval stay as they are), but its log row must
            # not say succeeded. The tool.result_replaced row is the refusal's own row, so this label is no failure.
            error = raw_result.get("error")
            refused = (raw_result.get("ok") is False and isinstance(error, Mapping)
                       and error.get("code") == "tool.response_too_large")
            self._emit(
                invocation,
                event_type="harness.tool.succeeded",
                level="INFO",
                message=("Mediated tool invocation completed; its reply was refused as too large" if refused
                         else "Mediated tool invocation succeeded"),
                outcome="result_refused" if refused else "succeeded",
                details=({**receipt.as_dict(), "result_code": "tool.response_too_large", "result_status": 413}
                         if refused else receipt.as_dict()),
            )
            return MediatedToolExecutionOutcome(receipt, result, result_overflow)

    def _approval_id(
        self,
        events: Sequence[HarnessEvent],
        invocation: MediatedToolInvocation,
        definition: MediatedToolDefinition,
        routing_sha256: str,
        now_ns: int,
        *,
        require_current: bool = True,
    ) -> str | None:
        event = self._approval_event(events)
        if event is None:
            return None
        payload = dict(event.payload)
        expected = {
            "approval",
            "catalog_sha256",
            "definition_sha256",
            "invocation_sha256",
            "routing_receipt_sha256",
            "schema_version",
        }
        if set(payload) != expected:
            raise MediatedToolIndeterminate("tool approval event has incorrect fields")
        exact = {
            "catalog_sha256": self.registry.catalog_sha256,
            "definition_sha256": definition.definition_sha256,
            "invocation_sha256": invocation.invocation_sha256,
            "routing_receipt_sha256": routing_sha256,
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
        }
        for field, value in exact.items():
            if payload[field] != value:
                raise MediatedToolIndeterminate(
                    f"tool approval event {field} differs from exact invocation"
                )
        approval_value = payload["approval"]
        if not isinstance(approval_value, Mapping):
            raise MediatedToolIndeterminate("tool approval event is malformed")
        approval = MediatedToolApproval(**dict(approval_value))
        if approval.invocation_sha256 != invocation.invocation_sha256:
            raise MediatedToolIndeterminate("tool approval invocation hash differs")
        if require_current and not self._approval_in_time(approval, now_ns):
            raise MediatedToolPermissionDenied("tool approval is expired")
        if require_current and approval.task_grant is not None:
            if self.task_approval_authority is None:
                raise MediatedToolPermissionDenied('task approval authority is unavailable')
            self.task_approval_authority.authorize(invocation, previous=approval)
        return approval.approval_id

    def _terminal_payload(
        self,
        invocation: MediatedToolInvocation,
        *,
        definition: MediatedToolDefinition,
        routing_sha256: str,
        decision: str,
        approval_id: str | None,
        status: str,
        result_artifact: ImmutableHarnessArtifact | None,
        error_code: str | None,
        started_at_ns: int,
        completed_at_ns: int,
        prepared_event_hash: str | None,
    ) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
            "invocation_sha256": invocation.invocation_sha256,
            "definition_sha256": definition.definition_sha256,
            "catalog_sha256": self.registry.catalog_sha256,
            "routing_receipt_sha256": routing_sha256,
            "decision": decision,
            "approval_id": approval_id,
            "status": status,
            "operation_id": invocation.operation_id,
            "workload_id": invocation.workload_id,
            "workload_attempt": invocation.workload_attempt,
            "lease_id": invocation.lease_id,
            "fencing_token": invocation.fencing_token,
            "result_artifact": (
                None if result_artifact is None else result_artifact.as_dict()
            ),
            "error_code": error_code,
            "started_at_ns": started_at_ns,
            "completed_at_ns": completed_at_ns,
            "prepared_event_hash": prepared_event_hash,
        }


__all__ = [
    "MAX_MEDIATED_TOOL_APPROVAL_NS",
    "MAX_MEDIATED_TOOL_ARGUMENT_BYTES",
    "MAX_MEDIATED_TOOL_DEFINITIONS",
    "MAX_MEDIATED_TOOL_FILE_BYTES",
    "MAX_MEDIATED_TOOL_PROPERTIES",
    "MAX_MEDIATED_TOOL_RESULT_BYTES",
    "MEDIATED_TOOL_SCHEMA_VERSION",
    "TOOL_EFFECTS",
    "TOOL_PERMISSION_DECISIONS",
    "TOOL_RECEIPT_STATUSES",
    "MediatedToolApproval",
    "MediatedToolApprovalRequired",
    "MediatedToolContext",
    "MediatedToolDefinition",
    "MediatedToolError",
    "MediatedToolExecutionError",
    "MediatedToolExecutionOutcome",
    "MediatedToolExecutor",
    "MediatedToolHandler",
    "MediatedToolIndeterminate",
    "MediatedToolInvocation",
    "MediatedToolPermissionDenied",
    "MediatedToolReceipt",
    "MediatedToolRegistry",
    "default_mediated_tool_registry",
    "mediated_tool_invocation_for_binding",
]
