"""Canonical, permission-separated sources for execution history.

This adapter never executes tools, infers ownership from a session, or indexes
body text. A reader is short lived: its bounded caches belong to one request.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from . import workflow_test_stage
from .global_work_scheduler import GlobalWorkGraph
from .harness_artifacts import (
    MAX_HARNESS_ARTIFACT_BYTES,
    ImmutableHarnessArtifact,
    ImmutableHarnessArtifactStore,
)
from .harness_event_store import (
    MAX_HARNESS_EVENT_PAYLOAD_BYTES,
    HarnessEvent,
    HarnessEventStore,
    HarnessEventStoreIntegrityError,
)
from .mediated_tool_contracts import (
    READ_ONLY_REFUSAL_CODE, MediatedToolApproval, MediatedToolIndeterminate, MediatedToolInvocation, MediatedToolReceipt,
)


EXECUTION_SOURCE_VERSION = "1.0.0"
UNARCHIVED_RESULT_NOTICE = {"notice": "The result could not be kept for paging."}
EXECUTION_EVENT_TYPES = frozenset({
    "mediated_tool.prepared", "mediated_tool.succeeded", "mediated_tool.failed",
    "mediated_tool.indeterminate", "orchestrator.workload.output_recorded",
})
_TERMINALS = EXECUTION_EVENT_TYPES - {
    "mediated_tool.prepared", "orchestrator.workload.output_recorded",
}
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")


class ExecutionArchiveIntegrityError(ValueError):
    """A selected record cannot be bound to its canonical source."""


class ExecutionArchiveBudgetExhausted(RuntimeError):
    """The caller must continue on a subsequent bounded request."""


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def execution_record_id(stream_id: str, sequence: int, selector: str) -> str:
    return digest([stream_id, sequence, selector])


def _require(condition: bool) -> None:
    if not condition:
        # Never interpolate a source value: arguments and failure text may contain secrets.
        raise ExecutionArchiveIntegrityError("Execution source binding failed verification")


def _identifier(value: Any) -> str:
    _require(isinstance(value, str) and _ID.fullmatch(value) is not None)
    return value


def _hash(value: Any) -> str:
    _require(isinstance(value, str) and _HASH.fullmatch(value) is not None)
    return value


def _artifact(value: Any, media_type: str) -> ImmutableHarnessArtifact:
    _require(isinstance(value, Mapping) and set(value) == {
        "artifact_id", "sha256", "size_bytes", "media_type", "relative_path",
    })
    sha = _hash(value["sha256"])
    _require(value["artifact_id"] == f"sha256:{sha}")
    _require(value["relative_path"] == f"blobs/sha256/{sha[:2]}/{sha}")
    _require(value["media_type"] == media_type)
    _require(type(value["size_bytes"]) is int
             and 1 <= value["size_bytes"] <= MAX_HARNESS_ARTIFACT_BYTES)
    return ImmutableHarnessArtifact(**dict(value))


def _plan_workloads(plan: Any, creation: HarnessEvent) -> list[Any]:
    _require(isinstance(plan, dict))
    version = plan.get("schema_version")
    _require(type(version) is int)
    specs = plan.get("workloads")
    _require(isinstance(specs, list))
    if version == 1:
        # Legacy plans need only the workload bindings used by execution history.
        _require(1 <= len(specs) <= 2048)
    elif version in (2, 3):
        # The recursive writer binds the plan to the graph creation time and
        # normalizes at most 64 workloads. Workflow context is optional.
        fields = {"schema_version", "operation_id", "owner_capsule_id", "graph_sha256",
                  "workloads", "created_at_ns"}
        if version == 3:
            fields |= {"routing_policy_version"}
        _require(fields <= set(plan) <= fields | {"workflow_context"})
        if version == 3:
            _require(isinstance(plan["routing_policy_version"], str) and bool(plan["routing_policy_version"]))
        _require(type(plan["created_at_ns"]) is int and plan["created_at_ns"] == creation.payload["created_at_ns"])
        _require("workflow_context" not in plan or isinstance(plan["workflow_context"], dict))
        _require(1 <= len(specs) <= 64)
        for spec in specs:
            _require(isinstance(spec, dict) and spec.get("role") in {"worker", "reviewer"})
            _require(_identifier(spec.get("routing_phase")).endswith("." + spec["role"]))
    else:
        _require(False)
    return specs


@dataclass
class ExecutionReadBudget:
    """Aggregate I/O bounds, including reads needed to verify joins."""

    events_left: int = 128
    event_bytes_left: int = 4 * 1024 * 1024
    artifacts_left: int = 4
    artifact_bytes_left: int = 8 * 1024 * 1024

    def __post_init__(self) -> None:
        for name, maximum in (("events_left", 128), ("event_bytes_left", 4 * 1024 * 1024),
                              ("artifacts_left", 4), ("artifact_bytes_left", 8 * 1024 * 1024)):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= maximum:
                raise ValueError("Execution read budget is outside its supported bound")

    def reserve_events(self, maximum: int) -> None:
        # Reserve worst-case payload allocation BEFORE asking the canonical store.
        if self.events_left < maximum or self.event_bytes_left < maximum * MAX_HARNESS_EVENT_PAYLOAD_BYTES:
            raise ExecutionArchiveBudgetExhausted()

    def charge_events(self, events: tuple[HarnessEvent, ...]) -> None:
        self.events_left -= len(events)
        self.event_bytes_left -= sum(len(canonical_bytes(dict(e.payload))) for e in events)


@dataclass(frozen=True)
class ExecutionSourceRecord:
    metadata: dict[str, Any]
    artifact: ImmutableHarnessArtifact | None
    inline_content: bytes | None
    overflow: tuple[int, ImmutableHarnessArtifact] | None = None
    host_test: tuple[dict[str, Any], str] | None = None


class ExecutionSourceReader:
    """Resolve selected records without replaying an entire operation graph."""

    def __init__(self, events: HarnessEventStore, artifacts: ImmutableHarnessArtifactStore,
                 budget: ExecutionReadBudget | None = None) -> None:
        self.events = events
        self.artifacts = artifacts
        self.budget = ExecutionReadBudget() if budget is None else budget
        self._events: dict[tuple[str, int], HarnessEvent] = {}
        self._graphs: dict[str, tuple[HarnessEvent, GlobalWorkGraph]] = {}
        self._plans: dict[str, tuple[HarnessEvent, list[Any]]] = {}
        self._correlations: dict[tuple[str, str], tuple[HarnessEvent, ...]] = {}

    def event(self, stream_id: str, sequence: int) -> HarnessEvent:
        key = (stream_id, sequence)
        if key not in self._events:
            self.budget.reserve_events(1)
            page = self.events.read_stream_page(stream_id, after_sequence=sequence - 1, limit=1)
            self.budget.charge_events(page.events)
            _require(len(page.events) == 1 and page.events[0].sequence == sequence)
            self._events[key] = page.events[0]
        return self._events[key]

    def _unique(self, stream: str, kind: str) -> HarnessEvent:
        self.budget.reserve_events(2)
        events = self.events.read_stream_events_by_type(stream, kind, limit=2)
        self.budget.charge_events(events)
        _require(len(events) == 1)
        return events[0]

    def artifact_bytes(self, artifact: ImmutableHarnessArtifact, *, context_version=None) -> bytes:
        if self.budget.artifacts_left < 1 or self.budget.artifact_bytes_left < artifact.size_bytes:
            raise ExecutionArchiveBudgetExhausted()
        self.budget.artifacts_left -= 1
        self.budget.artifact_bytes_left -= artifact.size_bytes
        if context_version is not None:
            from .mediated_context_rollover import read_artifact
            return read_artifact(self.artifacts, artifact.as_dict(), version=context_version)
        return self.artifacts.read(artifact)

    def operation_graph(self, stream_id: str) -> tuple[HarnessEvent, GlobalWorkGraph]:
        """Read the immutable creation binding without replaying operation state."""
        if stream_id not in self._graphs:
            creation = self._unique(stream_id, "operation_graph.created")
            payload = creation.payload
            _require(type(payload.get("schema_version")) is int and payload["schema_version"] == 1)
            _require(creation.stream_kind == "operation")
            _require(payload.get("operation_id") == creation.operation_id)
            _require(payload.get("expected_operation_revision") == 0)
            _identifier(payload.get("owner_capsule_id"))
            artifact = _artifact(payload.get("graph_artifact"),
                                 "application/vnd.agent-rocko.global-work-graph+json")
            graph = GlobalWorkGraph.from_json(self.artifact_bytes(artifact))
            _require(graph.sha256() == payload.get("graph_sha256"))
            _require(all(item.request.operation_id == creation.operation_id for item in graph.items))
            self._graphs[stream_id] = (creation, graph)
        return self._graphs[stream_id]

    def _graph(self, event: HarnessEvent) -> tuple[HarnessEvent, GlobalWorkGraph]:
        creation, graph = self.operation_graph(event.stream_id)
        _require(creation.operation_id == event.operation_id)
        _require(creation.sequence < event.sequence)
        return creation, graph

    def _correlation(self, event: HarnessEvent) -> tuple[HarnessEvent, ...]:
        key = (event.stream_id, event.correlation_id)
        if key not in self._correlations:
            # A normal invocation has at most approval-required, approved, prepared,
            # terminal. Reject ambiguous/oversized histories; never truncate them.
            self.budget.reserve_events(9)
            events = self.events.read_correlation(*key, limit=8)
            self.budget.charge_events(events)
            self._correlations[key] = events
        return self._correlations[key]

    def _input_rejection(self, event: HarnessEvent) -> MediatedToolReceipt:
        # Canonical input rejection has no invocation body, approval or handler.
        # Verify its exact receipt; never invent a tool name or arguments from a hash.
        events = self._correlation(event)
        _require(len(events) == 1 and events[0].event_hash == event.event_hash)
        _require(event.event_type == "mediated_tool.failed")
        _require(event.correlation_id.startswith("tool/"))
        _identifier(event.correlation_id[len("tool/"):])
        from .mediated_tool_execution import MediatedToolExecutor
        receipt = MediatedToolExecutor._receipt_from_terminal(event, replayed=False)
        _require(receipt.decision == "deny" and receipt.status == "failed"
                 and receipt.error_code in {"invalid_arguments", "action_limit_reached", READ_ONLY_REFUSAL_CODE})
        _require(receipt.approval_id is None and receipt.prepared_event_hash is None
                 and receipt.result_artifact is None)
        _require(receipt.operation_id == event.operation_id)
        _require(receipt.started_at_ns == receipt.completed_at_ns <= event.occurred_at_ns)
        return receipt

    def _tool(self, event: HarnessEvent) -> tuple[HarnessEvent, MediatedToolInvocation, MediatedToolReceipt | None]:
        events = self._correlation(event)
        prepared = [e for e in events if e.event_type == "mediated_tool.prepared"]
        terminals = [e for e in events if e.event_type in _TERMINALS]
        denied = event.payload.get("decision") == "deny"
        if denied:
            # A declined approval has its exact request, but no effect preparation. PL1: Read only may also end an
            # approved call before preparation, so one approval may sit between the request and the refusal.
            pending = [e for e in events if e.event_type == "mediated_tool.approval_required"]
            approvals = [e for e in events if e.event_type == "mediated_tool.approved"]
            _require(len(approvals) <= 1 and len(events) == 2 + len(approvals) and len(pending) == 1
                     and len(terminals) == 1 and not prepared)
            preparation = pending[0]
        else:
            _require(len(prepared) == 1 and len(terminals) <= 1)
            preparation = prepared[0]
        p = preparation.payload
        expected_fields = {"schema_version", "invocation", "invocation_sha256", "definition_sha256",
                           "catalog_sha256", "routing_receipt_sha256", "decision", "approval_id"}
        _require(set(p) == expected_fields - ({"approval_id"} if denied else set()))
        _require(p["schema_version"] == EXECUTION_SOURCE_VERSION)
        invocation = MediatedToolInvocation.from_dict(p["invocation"])
        _require(p["invocation_sha256"] == invocation.invocation_sha256)
        _require(p["routing_receipt_sha256"] == invocation.routing_receipt_sha256)
        _hash(p["definition_sha256"])
        _hash(p["catalog_sha256"])
        _require(p["decision"] in {"allow", "require_approval"})
        if denied:
            _require(p["decision"] == "require_approval")
        else:
            _require((p["decision"] == "require_approval") == (p["approval_id"] is not None))
        if p.get("approval_id") is not None:
            _identifier(p["approval_id"])
        _require(event.operation_id == invocation.operation_id)
        _require(event.correlation_id == f"tool/{invocation.invocation_id}")
        if event.event_type == "mediated_tool.prepared":
            _require(event.event_hash == preparation.event_hash)
            return preparation, invocation, None
        _require(len(terminals) == 1 and terminals[0].event_hash == event.event_hash)
        _require("failure_detail" not in event.payload or event.payload["status"] == "failed")
        from .mediated_tool_execution import MediatedToolExecutor
        receipt = MediatedToolExecutor._receipt_from_terminal(event, replayed=False)
        for field in ("invocation_sha256", "routing_receipt_sha256", "operation_id", "workload_id",
                      "workload_attempt", "lease_id", "fencing_token"):
            _require(getattr(receipt, field) == getattr(invocation, field))
        for field in ("definition_sha256", "catalog_sha256"):
            _require(getattr(receipt, field) == p[field])
        if denied:
            _require(receipt.started_at_ns >= preparation.occurred_at_ns
                     and receipt.started_at_ns == receipt.completed_at_ns)
            if approvals:
                approved = approvals[0]
                _require(preparation.sequence < approved.sequence < event.sequence)
                _require(event.event_type == "mediated_tool.failed" and receipt.error_code == READ_ONLY_REFUSAL_CODE)
                binding_fields = ("schema_version", "invocation_sha256", "definition_sha256",
                                  "catalog_sha256", "routing_receipt_sha256")
                _require(set(approved.payload) == {"approval", *binding_fields}
                         and all(approved.payload[field] == p[field] for field in binding_fields))
                envelope = approved.payload["approval"]
                _require(isinstance(envelope, Mapping))
                approval = MediatedToolApproval(**dict(envelope))
                _require(approval.as_dict() == envelope and approval.invocation_sha256 == invocation.invocation_sha256)
        else:
            _require(receipt.decision == p["decision"] and receipt.approval_id == p["approval_id"])
            _require(receipt.prepared_event_hash == preparation.event_hash)
            _require(receipt.started_at_ns == preparation.occurred_at_ns)
        _require(event.event_type == f"mediated_tool.{receipt.status}")
        _require(preparation.sequence < event.sequence)
        return preparation, invocation, receipt

    def resolve(self, stream_id: str, sequence: int) -> ExecutionSourceRecord:
        """Rebuild metadata from canonical evidence; callers must check its owner."""
        try:
            return self._resolve(self.event(stream_id, sequence))
        except (ExecutionArchiveBudgetExhausted, ExecutionArchiveIntegrityError):
            raise
        except (ValueError, TypeError, KeyError, OSError, HarnessEventStoreIntegrityError, MediatedToolIndeterminate):
            raise ExecutionArchiveIntegrityError("Execution source binding failed verification") from None

    def _resolve(self, event: HarnessEvent) -> ExecutionSourceRecord:
        _require(event.stream_kind == "operation" and event.event_type in EXECUTION_EVENT_TYPES)
        creation, graph = self._graph(event)
        owners = {item.request.workload_id: item.request.owner_instance_id for item in graph.items}
        artifact = None
        inline = None
        overflow = None
        host_test = None
        body_hash = body_size = None
        bindings = {"graph_event_hash": creation.event_hash, "graph_sha256": graph.sha256(),
                    "prepared_event_hash": None, "plan_event_hash": None}
        if event.event_type.startswith("mediated_tool."):
            if event.payload.get("decision") == "deny" and len(self._correlation(event)) == 1:
                receipt = self._input_rejection(event)
                _require(receipt.workload_id in owners)
                owner = owners[receipt.workload_id]
                workload, attempt = receipt.workload_id, receipt.workload_attempt
                tool, version, role = None, None, None
                selector, status = "receipt", "failed"
                inline = canonical_bytes(dict(event.payload))
            else:
                preparation, invocation, receipt = self._tool(event)
                _require(creation.sequence < preparation.sequence)
                _require(invocation.workload_id in owners)
                owner = owners[invocation.workload_id]
                workload, attempt = invocation.workload_id, invocation.workload_attempt
                tool, version, role = invocation.tool_id, invocation.tool_version, invocation.role_id
                bindings["prepared_event_hash"] = preparation.event_hash if receipt is None else receipt.prepared_event_hash
                status = "prepared" if receipt is None else receipt.status
                if receipt is None:
                    selector = "arguments"
                    inline = canonical_bytes(invocation.as_dict()["arguments"])
                elif receipt.status == "succeeded":
                    selector = "result"
                    artifact = _artifact(receipt.result_artifact.as_dict(),
                                         "application/vnd.agent-rocko.mediated-tool-result+json")
                    archive = (event.payload.get("result_overflow") or {}).get("archive")
                    if archive is not None:
                        from .mediated_context_rollover import CURRENT_CONTEXT_VERSION, media_type
                        overflow_version = next((v for v in range(1, CURRENT_CONTEXT_VERSION + 1)
                                                 if media_type(v) == archive["media_type"]), None)
                        _require(overflow_version is not None)
                        head = json.loads(self.artifact_bytes(artifact))
                        body_hash, body_size = _hash(head["sha256"]), head["size_bytes"]
                        _require(type(body_size) is int and 0 < body_size <= MAX_HARNESS_ARTIFACT_BYTES)
                        overflow = (overflow_version, _artifact(archive, media_type(overflow_version)))
                else:
                    selector = "receipt"
                    inline = canonical_bytes(dict(event.payload))
        else:
            p = event.payload
            workload = _identifier(p.get("workload_id"))
            _require(p.get("operation_id") == event.operation_id and workload in owners)
            _require(p.get("capsule_id") == owners[workload])
            _require(p.get("role") in {"worker", "reviewer"})
            _require(type(p.get("attempt")) is int and p["attempt"] > 0)
            if event.stream_id not in self._plans:
                bound = self._unique(event.stream_id, "orchestrator.operation.plan_bound")
                _require(bound.payload.get("operation_id") == event.operation_id)
                _require(bound.payload.get("graph_sha256") == graph.sha256())
                ref = _artifact(bound.payload.get("plan_artifact"),
                                "application/vnd.agent-rocko.orchestrator-operation-plan+json")
                plan = json.loads(self.artifact_bytes(ref))
                specs = _plan_workloads(plan, creation)
                _require(plan.get("operation_id") == event.operation_id)
                _require(plan.get("graph_sha256") == graph.sha256())
                _require(plan.get("owner_capsule_id") == creation.payload["owner_capsule_id"])
                self._plans[event.stream_id] = (bound, specs)
            bound, specs = self._plans[event.stream_id]
            _require(creation.sequence < bound.sequence < event.sequence)
            matches = [s for s in specs if isinstance(s, dict) and s.get("workload_id") == workload]
            _require(len(matches) == 1)
            spec = matches[0]
            for key in ("capsule_id", "role", "routing_phase"):
                _require(spec.get(key) == p.get(key))
            bindings["plan_event_hash"] = bound.event_hash
            owner = creation.payload["owner_capsule_id"]  # Published output policy.
            selector, status, tool, version, role = "output", "recorded", None, None, p["role"]
            attempt = p["attempt"]
            if workflow_test_stage.is_test_stage(spec):
                _require(role == "worker" and p.get("routing_phase") == "operation.workspace-edit.worker")
                _require(p.get("execution_kind") == workflow_test_stage.KIND
                         and "model_result_sha256" not in p and event.correlation_id == workload)
                host_test = (spec, _hash(p.get("host_test_record_sha256")))
                artifact = _artifact(p.get("artifact"), "application/json")
            else:
                _require(p.get("execution_kind") != workflow_test_stage.KIND and "host_test_record_sha256" not in p)
                _hash(p.get("model_result_sha256"))
                artifact = _artifact(p.get("artifact"), "application/json" if role == "reviewer"
                                     else "text/plain; charset=utf-8")
        if event.event_type in _TERMINALS and overflow is None:
            delivery = self.events.read_command_range(
                "tool-delivery:" + event.event_hash, stream_id=event.stream_id
            )
            if delivery is not None:
                stream, first, last = delivery
                _require(stream == event.stream_id and first == last and first > event.sequence)
                row = self.event(stream, first)
                _require(row.event_type == "mediated_model_turn.unarchived_delivery"
                         and row.payload["terminal_event_hash"] == event.event_hash)
                inline = row.payload["content"].encode("utf-8")
                artifact = None
            elif "result_overflow" in event.payload:
                # Older or undelivered exchange: its terminal artifact is a private pre-truncation head.
                inline = canonical_bytes(UNARCHIVED_RESULT_NOTICE)
                artifact = None
        _identifier(owner)
        metadata = {
            "schema_version": EXECUTION_SOURCE_VERSION,
            "record_id": execution_record_id(event.stream_id, event.sequence, selector),
            "stream_id": event.stream_id, "sequence": event.sequence, "selector": selector,
            "capsule_id": owner, "operation_id": event.operation_id, "workload_id": workload,
            "attempt": attempt, "tool_id": tool, "tool_version": version, "role_id": role,
            "status": status, "event_type": event.event_type,
            "event_hash": event.event_hash, "payload_sha256": event.payload_sha256,
            "content_sha256": body_hash or (artifact.sha256 if artifact else hashlib.sha256(inline).hexdigest()),
            "size_bytes": body_size or (artifact.size_bytes if artifact else len(inline)),
            "representation": "artifact_utf8" if artifact else "canonical_json",
            **bindings,
        }
        metadata["receipt_sha256"] = digest(metadata)
        return ExecutionSourceRecord(metadata, artifact, inline, overflow, host_test)

    @staticmethod
    def _verify_host_test_body(source, raw):
        spec, record_sha = source.host_test
        operation = source.metadata["operation_id"]
        workload = spec["workload_id"]
        test_run_id = workflow_test_stage.run_identity(operation, workload)
        try:
            body = json.loads(raw)
        except ValueError:
            raise ExecutionArchiveIntegrityError("Execution source binding failed verification") from None
        _require(isinstance(body, dict) and type(body.get("schema_version")) is int and body["schema_version"] == 1)
        _require(body.get("execution_kind") == workflow_test_stage.KIND and body.get("operation_id") == operation
                 and body.get("workload_id") == workload and body.get("actor") == "capsule/" + spec["capsule_id"]
                 and body.get("run_id") == test_run_id and "test_result" in body)
        _require(("generated" in body) == ("generate" in spec))
        run = body["test_result"]
        run_id, command = test_run_id, spec["test_command"]
        if run is None:
            # A failed generate step was published without starting the test.
            _require(isinstance(body.get("generated"), dict))
            run = body["generated"].get("run")
            run_id = workflow_test_stage.generate_identity(operation, workload)
            command = workflow_test_stage.generate_command(spec)
        _require(isinstance(run, dict) and run.get("record_sha256") == record_sha
                 and run.get("experiment_id") == _identifier(body.get("experiment_id"))
                 and run.get("run_id") == run_id and run.get("command") == command
                 and isinstance(run.get("state"), str) and run["state"] not in {"running", "interrupted"})

    def content(self, source):
        if source.artifact is None:
            return source.inline_content
        if source.overflow is None:
            raw = self.artifact_bytes(source.artifact)
            if source.host_test is not None:
                self._verify_host_test_body(source, raw)
            return raw
        version, archive = source.overflow
        raw = self.artifact_bytes(archive, context_version=version)
        # The rollover exchange also carries the assistant's call. Only the model-visible
        # result body matching the terminal receipt's original size and digest is evidence here.
        row = json.loads(raw)
        payload = json.loads(row["content"])
        if version >= 5:
            payload = json.loads(payload["tool_result"]["content"])
        body = canonical_bytes(payload["result"])
        _require(len(body) == source.metadata["size_bytes"]
                 and hashlib.sha256(body).hexdigest() == source.metadata["content_sha256"])
        return body

    def recall(self, record: ExecutionSourceRecord, *, readable_capsule_ids: tuple[str, ...],
               offset: int = 0, limit: int = 4096) -> dict[str, Any]:
        # Re-resolve coordinates instead of accepting a caller-supplied artifact or owner.
        source = self.resolve(record.metadata["stream_id"], record.metadata["sequence"])
        _require(source.metadata == record.metadata)
        if source.metadata["capsule_id"] not in readable_capsule_ids:
            raise PermissionError("Execution record is not readable")
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 4 <= limit <= 16000:
            raise ValueError("Execution recall requires a byte offset and a 4-16000 byte limit")
        content = self.content(source)
        _require(content is not None and offset <= len(content))
        # A byte offset must start on a UTF-8 boundary. Do not silently shift it.
        try:
            content.decode("utf-8")
            content[:offset].decode("utf-8")
            end = min(offset + limit, len(content))
            while end < len(content) and content[end] & 0xC0 == 0x80:
                end -= 1
            text = content[offset:end].decode("utf-8")
        except UnicodeDecodeError:
            raise ExecutionArchiveIntegrityError("Execution content or offset is not valid UTF-8") from None
        return {**source.metadata, "offset": offset, "content": text,
                "next_offset": end if end < len(content) else None}
