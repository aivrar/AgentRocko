"""Transport-neutral application services for the production orchestrator fabric."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from itertools import chain
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceStreamEvent,
    approved_model_call,
)
from .orchestrator_fabric import (ChatForegroundCleanupPending, MissingWorkloadCapsuleError, OrchestratorFabric,
                                  RoutingStatusUnfinished, capsule_has_capability)
from .orchestration_workflow import OrchestrationWorkflowController, RepeatedTargetRefused, WorkflowStatusBusyError
from .historical_archive import HistoricalArchiveBusyError
from .orchestration_workflow_runtime import BoundedWorkflowRuntime
from .workflow_delivery_origin import resolve_workflow_continuation
from .chat_activity import activity_event
from .chat_secret_guard import detect_unvaulted_secret
from .orchestrator_read_actions import HISTORY_READ_ACTIONS, visible_read_actions
from .role_packs_application import (
    PACK_MANAGEMENT_FIELDS, PACK_READ_ACTIONS, manage_role_packs, read_role_packs,
)
from .ecosystem_packs_application import (
    ECOSYSTEM_PACK_MANAGEMENT_FIELDS, manage_ecosystem_packs, read_ecosystem_packs,
)
from .role_packs import RolePacksHost
from .workflow_directory import workflow_directory_page
from .history_pages import encoded_size
from .model_provider import ModelExecutionCancelled, ModelProviderError, ModelRoute
from .model_harness_runtime import HarnessChatPolicyRejected, PausedChatPolicyChanged
from .self_build_workspace import assess_capability_gap
from .agent_graph_archive import AgentGraphArchive, MAX_GRAPH_ARCHIVE_BYTES
from .agent_graph_contracts import AgentGraphSnapshot


class _WorkflowReadObservations:
    """Bounded hint metadata, never cached responses or execution authority."""

    def __init__(self):
        self._seen = OrderedDict()
        self._lock = threading.Lock()

    def repeated(self, context, workflow):
        if context is None or context.mediated_workload_id is None:
            return False
        key = (context.principal.principal_id, context.operation_id,
               context.mediated_workload_id, context.mediated_lease_id,
               context.mediated_fencing_token, workflow['workflow_id'])
        digest = hashlib.sha256(json.dumps(workflow, sort_keys=True,
            separators=(',', ':'), allow_nan=False).encode()).digest()
        with self._lock:
            unchanged = self._seen.get(key) == digest
            self._seen[key] = digest
            self._seen.move_to_end(key)
            if len(self._seen) > 128:
                self._seen.popitem(last=False)
        return unchanged


def _workflow_follow_up(workflow, completion, delivery, runtime, principal_id):
    """Explain the next decision from this snapshot; never restrict status reads."""
    if completion is not None:
        if (workflow.get("campaign") and workflow.get("suggested_tasks")
                and workflow["status"] in {"accepted", "blocked"}
                and workflow["desired_control"] == "active"
                and workflow.get("resource_status") == "clear"
                and workflow["workflow_id"] not in runtime.get("cleanup_workflows", ())
                and principal_id == "capsule/" + workflow["owner_capsule_id"]):
            return {
                "action": "inspect_results",
                "guidance": "This is a terminal campaign version, not necessarily campaign completion. "
                "Inspect saved outputs, independent review, campaign and workflow_draft. Check the "
                "remaining campaign version/deadline and original permission budgets before deciding "
                "source-grounded suggestions within the user's goal. Record admission or rejection; "
                "create a changed version only when those existing limits permit it. Do not renew "
                "budgets, rerun unchanged work, bypass review, or claim completion before finish. "
                "If continuation is unavailable, report the actual blocker and saved evidence.",
            }
        return {
            "action": "inspect_results",
            "guidance": "Use saved outputs and independent reviews to report this terminal "
            "workflow's actual outcome. Do not poll transient delivery state or rerun work.",
        }
    if (workflow["desired_control"] != "active"
            or workflow["status"] in {"blocked", "cleanup_required", "paused", "pausing", "stopping"}
            or workflow["workflow_id"] in runtime.get("cleanup_workflows", ())):
        return {
            "action": "report_state",
            "guidance": "Report the saved workflow state and reason. Do not promise automatic "
            "completion or change controls without the required authority.",
        }
    if not workflow.get("has_run_request"):
        return {
            "action": "not_started",
            "guidance": "This workflow has no run intent. Preparation alone does not execute work.",
        }
    if (delivery is not None
            and principal_id == "capsule/" + workflow["owner_capsule_id"]
            and runtime["state"] == "running"
            and delivery["service"]["state"] == "running"
            and delivery["state"] in {"waiting_workflow", "pending", "waiting_parent"}
            and delivery["remaining_automatic_turns"] > 0):
        return {
            "action": "await_notification",
            "guidance": "Background execution owns this work and completion notification is "
            "enabled for you. If no independent requested work remains, acknowledge that it is "
            "pending and end this turn now. Do not poll, sleep, or wait in this turn. The "
            "completion notification resumes the owner after work and cleanup finish. Inspect "
            "saved results then. Answer an explicit user status request from this snapshot; "
            "fresh status and control requests remain available. This is not completion.",
        }
    return {
        "action": "report_state",
        "guidance": "Report this snapshot's workflow and delivery state. Automatic return to "
        "this caller is not confirmed; do not promise it. Inspect the recorded reason or "
        "missing evidence as needed, without repeated unchanged status checks.",
    }


def _fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    # A stray `limit` on a read that doesn't page changes nothing, so it isn't worth a round.
    unexpected = sorted(set(payload) - allowed - {"limit"})
    if unexpected:
        raise ApplicationServiceError(
            "orchestrators.invalid_request",
            "Request contains unsupported fields: " + ", ".join(unexpected) + ". Allowed: " + ", ".join(sorted(allowed)),
            status=400,
        )


def _person_call(context) -> bool:
    # LRN1a: the person's own call from the Skills view; never a model, agent, operation or coordination call.
    return not (context.coordination_action is not None or context.operation_id is not None
                or context.mediated_tool_call or context.principal.principal_id.startswith("capsule/"))


def _discoverable_actions(context) -> list:
    # LRN1a-r1: person-only actions stay out of what a model, agent or coordination call can discover.
    return [name for name in ORCHESTRATOR_MANAGEMENT_ACTIONS
            if name not in _PERSON_ONLY_MANAGEMENT_ACTIONS or _person_call(context)]


def _self_build_authority(context) -> dict:
    """Source156: who approved preparing a self-build. A task grant is the authority, never the calling author."""
    grant = context.task_grant
    if grant is None:
        return {"approved_by": context.principal.principal_id}
    return {"approved_by": "task-grant/" + grant["event_id"], "authored_by": context.principal.principal_id,
            "task_grant": dict(grant)}


def _text(value: Any, field: str, *, maximum: int = 256) -> str:
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > maximum:
        # G7 (Source148): say which way the field is wrong.
        problem = ("it is missing" if value is None or value == "" else
                   f"it is {type(value).__name__}, not text" if not isinstance(value, str) else
                   f"it is longer than {maximum} bytes")
        raise ApplicationServiceError(
            "orchestrators.invalid_request",
            f"{field} must be bounded nonempty text: {problem}",
            status=400,
        )
    return value


def _integer(value: Any, field: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, str):
        try:
            value = int(value, 10)
        except ValueError:
            pass
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ApplicationServiceError(
            "orchestrators.invalid_request",
            f"{field} must be between {minimum} and {maximum}",
            status=400,
        )
    return value


def decode_model_selection_request(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the exact selection envelope without reading or changing state."""
    from .agent_graph_contracts import _identifier
    _fields(payload, {"action", "capsule_id", "model_route_ref", "expected_graph_revision",
                      "expected_capsule_revision", "observed_at_ns", "command_id"})
    if payload.get("action") != "model_select":
        raise ValueError("model_select action is required")
    if "model_route_ref" not in payload:
        raise ValueError("model_route_ref is required; use null to inherit the configured default")
    route_ref = payload["model_route_ref"]
    return dict(capsule_id=_identifier(_text(payload.get("capsule_id"), "capsule_id"), "capsule_id"),
        model_route_ref=None if route_ref is None else _identifier(_text(route_ref, "model_route_ref", maximum=256), "model_route_ref"),
        expected_graph_revision=_integer(payload.get("expected_graph_revision"), "expected_graph_revision", minimum=0, maximum=2**63-1),
        expected_capsule_revision=_integer(payload.get("expected_capsule_revision"), "expected_capsule_revision", minimum=0, maximum=2**63-1),
        observed_at_ns=_integer(payload.get("observed_at_ns"), "observed_at_ns", minimum=1, maximum=2**63-1),
        command_id=_identifier(_text(payload.get("command_id"), "command_id"), "command_id"))


def _boolean(value: Any, field: str, *, default: bool = False) -> bool:
    selected = default if value is None else value
    if not isinstance(selected, bool):
        raise ApplicationServiceError(
            "orchestrators.invalid_request", f"{field} must be boolean", status=400
        )
    return selected


def _array(value: Any, field: str, *, maximum: int = 256) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ApplicationServiceError(
            "orchestrators.invalid_request", f"{field} must be an array", status=400
        )
    result = tuple(value)
    if len(result) > maximum:
        raise ApplicationServiceError(
            "orchestrators.invalid_request", f"{field} exceeds its bound", status=400
        )
    return result


def _json_value(value: Any) -> Any:
    """Thaw the service registry's immutable JSON projection for durable contracts."""

    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


def _admit_failure_case(controller, curriculum, *, principal_id, capsule_id, workflow_id, expected_revision, split):
    from .harness_event_store import HarnessExecutionLeaseUnavailable
    from .historical_failure_curriculum import (FAILURE_CURRICULUM_SPLITS, FailureCurriculumConflict,
                                                HistoricalFailureCase, _canonical_json)
    if split not in FAILURE_CURRICULUM_SPLITS or type(expected_revision) is not int or expected_revision < 1:
        raise ValueError("split or expected_revision is invalid")
    journal, case_id = controller._journal(workflow_id), "workflow/" + workflow_id

    def eligible(snapshot):
        owner = snapshot["config"]["owner_capsule_id"]
        if owner != capsule_id:
            raise PermissionError("Not the source workflow owner")
        for permission in ("read_content", "publish_content"):
            controller.fabric.require_capsule_permission(principal_id=principal_id, capsule_id=owner,
                                                         permission=permission)
        if snapshot["revision"] != expected_revision:
            raise ValueError("Source workflow changed; reload it")
        public = controller._projection(snapshot)
        if public["status"] != "blocked" or public["resource_status"] != "clear":
            raise ValueError("Source workflow is not blocked and clear")
        reviews = []
        for entry in snapshot["rounds"]:
            for row in (controller._saved(entry["operation_id"]) or {}).get("outputs", {}).values():
                verdict = (row.get("review") or {}).get("verdict")
                if row.get("role") == "reviewer" and isinstance(verdict, str) and verdict not in ("", "approved"):
                    reviews.append({"operation_id": entry["operation_id"], "workload_id": row["workload_id"],
                                    "artifact_sha256": row["artifact"]["sha256"]})
        if not reviews:
            raise ValueError("No saved rejecting review")
        fixture = _canonical_json({"schema_version": 1, "workflow_id": workflow_id,
                                   "workflow_revision": expected_revision, "owner_capsule_id": owner,
                                   "source_reason": public["reason"], "rejecting_reviews": reviews})
        return reviews, fixture, hashlib.sha256(fixture).hexdigest()

    def saved_case(digest):
        connection = curriculum._connect()
        try:
            row = connection.execute("SELECT case_json FROM failure_cases WHERE case_id=?", (case_id,)).fetchone()
        finally:
            connection.close()
        case = None if row is None else curriculum._decode_case(bytes(row["case_json"]))
        if case is None or case.split != split or case.replay_fixture_sha256 != digest:
            return None
        curriculum._verify_fixture(case)
        return case

    def result(case, replayed):
        return {"schema_version": 1, "case": case.as_dict(), "case_sha256": case.sha256(), "replayed": replayed,
                "training_performed": False}

    for attempt in range(5):
        try:
            lease = journal.execution_lease()
            break
        except HarnessExecutionLeaseUnavailable:
            if attempt == 4:
                case = saved_case(eligible(journal.snapshot())[2])
                if case is None:
                    raise
                return result(case, True)
            time.sleep(0.05 * (attempt + 1))
    with lease:
        snapshot = journal.snapshot()
        reviews, fixture, digest = eligible(snapshot)
        try:
            return result(*curriculum.admit(HistoricalFailureCase(
                schema_version=1, case_id=case_id, split=split,
                source_trajectory_sha256=hashlib.sha256(_canonical_json(snapshot["config"])).hexdigest(),
                failure_evidence_sha256=tuple({item["artifact_sha256"] for item in reviews}),
                repair_evidence_sha256=None, replay_fixture_sha256=digest, created_at_ns=time.time_ns()), fixture))
        except FailureCurriculumConflict:
            case = saved_case(digest)
            if case is None:
                raise
            return result(case, True)

# LRN1b-list: the person admits a blocked workflow as a failure case and lists admitted cases read only.
_FAILURE_ADMIT_FIELDS = frozenset({"action", "capsule_id", "workflow_id", "expected_revision", "split"})
_FAILURE_LIST_FIELDS = frozenset({"action", "split", "cursor", "limit"})


def _only_known_keys(payload, allowed):
    unexpected = sorted(set(payload) - allowed)
    if unexpected:
        raise ValueError("Request contains unsupported fields: " + ", ".join(unexpected)
                         + ". Allowed: " + ", ".join(sorted(allowed)))


def _failure_curriculum(packages):
    from .historical_failure_curriculum import HistoricalFailureCurriculum
    if packages is None:
        raise ValueError("Learning storage is unavailable")
    return HistoricalFailureCurriculum(packages.root.parent.parent, operation_log=packages.operation_log)


def _failure_state_root(packages):
    return None if packages is None else packages.root.parent.parent


def _list_failure_cases(state_root, *, split=None, cursor=None, limit=32):
    # Inputs are checked before any disk access; absent storage is an empty page and is never created.
    from pathlib import Path
    from .historical_failure_curriculum import _ID as CASE_ID, FAILURE_CURRICULUM_SPLITS, HistoricalFailureCurriculum
    if split is not None and split not in FAILURE_CURRICULUM_SPLITS:
        raise ValueError("split must be development or held_out")
    if cursor is not None and (not isinstance(cursor, str) or CASE_ID.fullmatch(cursor) is None):
        raise ValueError("cursor must be the next_cursor of an earlier page")
    if type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError("limit must be an integer from 1 to 64")
    if state_root is None:
        raise ValueError("Learning storage is unavailable")
    page = {"schema_version": 1, "split": split, "fixture_bytes_included": False, "training_performed": False,
            "cases": [], "next_cursor": None}
    database = Path(state_root).absolute() / "learning" / "failures" / "curriculum.sqlite3"
    if not database.is_file():
        return page
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        rows = connection.execute("SELECT case_json FROM failure_cases WHERE case_id>? AND (? IS NULL OR split=?) "
                                  "ORDER BY case_id LIMIT ?", (cursor or "", split, split, limit + 1)).fetchall()
    finally:
        connection.close()
    cases = [HistoricalFailureCurriculum._decode_case(bytes(row[0])) for row in rows]
    page["cases"] = [{**case.as_dict(), "case_sha256": case.sha256()} for case in cases[:limit]]
    page["next_cursor"] = cases[limit - 1].case_id if len(cases) > limit else None
    return page


# parity-1: the page's Archive and Delete of a skill candidate; a model asks for them through the effect tool.
_CANDIDATE_DISPOSAL_ACTIONS = ("archive_skill_candidate", "delete_skill_candidate")
_PERSON_ONLY_MANAGEMENT_ACTIONS = ("propose_skill_candidate", "admit_failure_case", "evaluate_skill_candidate",
                                   "qualify_skill_candidate", "begin_skill_canary",
                                   "record_skill_canary_result", "activate_skill", "publish_active_skill",
                                   "set_skill_learning_policy")

# The published management action contract is also the pure mediated preflight source.
ORCHESTRATOR_MANAGEMENT_ACTIONS = (
    "capabilities",
    *PACK_MANAGEMENT_FIELDS,
    *ECOSYSTEM_PACK_MANAGEMENT_FIELDS,
    "archive_skill_candidate",
    "delete_skill_candidate",
    "capture_skill_candidate",
    "get_skill_learning_policy",
    "set_skill_learning_policy",
    "promote_skill_candidate",
    "propose_skill_candidate",
    "admit_failure_case",
    "evaluate_skill_candidate",
    "qualify_skill_candidate",
    "begin_skill_canary",
    "record_skill_canary_result",
    "activate_skill",
    "publish_active_skill",
    "control_operation",
    "control_workflow",
    "recover_workflow",
    "create_workflow",
    "authorize_workflow_builds",
    "run_workflow",
    "context_checkpoint",
    "archive_graph",
    "create",
    "create_goal",
    "create_operation",
    "create_schedule",
    "create_team",
    "profiles_save",
    "dispatch_schedules",
    "grant",
    "connect_roles",
    "disconnect_roles",
    "goal_transition",
    "message",
    "message_transition",
    "reconcile",
    "revoke",
    "routing_rebind",
    "model_select",
    "memory_save",
    "memory_archive",
    "memory_cleanup",
    "memory_cleanup_configure",
    "memory_clone_capsule",
    "shared_lessons_publish",
    "shared_lessons_mark_helpful",
    "shared_lessons_policy_save",
    "run_operation",
    "transition",
    "retire_capsules",
    "update_goal",
    "update_schedule",
    "update_team",
)


CREATION_ENVELOPE_CONTRACT = {
    "version": "1.0.0",
    "actions": {
        "create": {
            "allowed": ["action", "capsule_id", "parent_capsule_id", "capsule_kind", "origin",
                "name", "objective", "isolation_level", "project_ids", "capability_ids",
                "can_create_children", "max_descendant_depth", "command_id", "model_route_ref",
                "share_with_creator", "conversation"],
            "text": {"capsule_id": 256, "parent_capsule_id": 256, "capsule_kind": 256,
                "origin": 256, "name": 4096, "objective": 16384, "isolation_level": 256, "command_id": 256},
            "defaults": {"isolation_level": "logical", "project_ids": [], "capability_ids": [],
                "max_descendant_depth": 0},
            "arrays": {"project_ids": 256, "capability_ids": 256},
            "booleans": {"can_create_children": False},
            "integers": {"max_descendant_depth": [0, 31]},
        },
        "create_workflow": {
            "allowed": ["action", "workflow_id", "owner_capsule_id", "workloads", "policy",
                "command_id", "notify_owner", "repeat", "revision_source", "campaign"],
            "text": {"workflow_id": 128, "owner_capsule_id": 256, "command_id": 256},
            "defaults": {"policy": {}},
            "arrays": {"workloads": 64},
            "object_arrays": ["workloads"],
            "objects": ["policy"],
            "non_null": ["repeat"],
        },
    },
}


def _project_selection(payload):
    if 'project_evidence' not in payload:
        return None
    from .workflow_project_evidence import selection
    return selection(_json_value(payload['project_evidence']))


def decode_orchestrator_creation_envelope(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Decode existing creation fields without state, routes, authority or admission."""
    spec = CREATION_ENVELOPE_CONTRACT["actions"].get(payload.get("action"))
    if spec is None:
        raise ValueError("unsupported orchestrator creation action")
    # The published envelope participates in saved tool fingerprints. Keep its
    # historical bytes; this opt-in API field is validated separately below.
    allowed = set(spec["allowed"])
    if payload.get('action') == 'create':
        allowed.add('private_to_user')
    if payload.get('action') == 'create_workflow':
        allowed.add('project_evidence')
        allowed.add('reason')  # Source309a
        allowed.add('brief')  # Source311a
    _fields(payload, allowed)
    for field in spec.get("non_null", ()):
        if field in payload and payload[field] is None:
            raise ValueError(f"{field} cannot be null; omit it for a single run")
    values = {**spec["defaults"], **payload}
    result = {field: _text(values.get(field), field, maximum=maximum)
              for field, maximum in spec["text"].items()}
    for field, maximum in spec["arrays"].items():
        result[field] = _array(values.get(field), field, maximum=maximum)
    for field in spec.get("object_arrays", ()):
        if any(not isinstance(row, Mapping) for row in result[field]):
            raise ApplicationServiceError("orchestrators.invalid_request", "Each workload must be an object", status=400)
        result[field] = _json_value(list(result[field]))
    for field in spec.get("objects", ()):
        if not isinstance(values[field], Mapping):
            raise ApplicationServiceError("orchestrators.invalid_request", f"{field} must be an object", status=400)
        result[field] = _json_value(values[field])
    for field, default in spec.get("booleans", {}).items():
        result[field] = _boolean(values.get(field), field, default=default)
    for field, (minimum, maximum) in spec.get("integers", {}).items():
        result[field] = _integer(values.get(field), field, minimum=minimum, maximum=maximum)
    return result


CHAT_DELTA_COALESCE_CHARS = 2048
CHAT_DELTA_COALESCE_NS = 40_000_000


def _chat_stream_sender(emit, *, clock=time.monotonic_ns, timer_factory=threading.Timer):
    """The chat's one way onto its page stream: each event numbered and delivered in one step.

    More than one thread sends here (an own-tools turn's tool rows come from the tool server's sender while the turn's
    own thread sends the rest), and the stream refuses an event out of order. The lock is held only around the
    numbering and the write; a page that stops reading holds it for that write, as the socket's own write lock would.

    W19.5 (Shard 5 H2) & review P2-1: consecutive plain text deltas are joined into one content.delta. The first delta
    after a quiet 40 ms goes out at once; later ones flush BEFORE adding text that would cross 2 KiB, or when 40 ms
    pass (driven by a cancellable timer through the sender's lock so an upstream pause never stalls buffered text),
    or before any other event / model change / finish reason / flush(). Large-frame splits place finish_reason on the
    final chunk only.
    """
    lock = threading.Lock()
    stream_sequence = 0
    stream_stopped = False
    held: list[str] = []
    held_chars = 0
    held_model = None
    text_sent_at = None
    flush_timer = None

    def cancel_timer_locked():
        nonlocal flush_timer
        timer = flush_timer
        flush_timer = None
        if timer is not None:
            timer.cancel()

    def send_locked(event_type, data):
        nonlocal stream_sequence, stream_stopped
        # A CLI can deliver a whole answer as one delta. Keep each JSON stream record
        # below the browser's 2 MiB frame bound, including six-byte character escapes.
        delta = data["delta"]
        if event_type == "content.delta" and isinstance(delta, str) and len(delta) > 65536:
            chunks = [delta[i:i + 65536] for i in range(0, len(delta), 65536)]
            last_index = len(chunks) - 1
            for index, chunk in enumerate(chunks):
                stream_sequence += 1
                piece = {
                    **data,
                    "delta": chunk,
                    "finish_reason": data.get("finish_reason") if index == last_index else None,
                }
                if not emit(ApplicationServiceStreamEvent(stream_sequence, event_type, piece)):
                    stream_stopped = True
                    break
            return
        stream_sequence += 1
        if not emit(ApplicationServiceStreamEvent(stream_sequence, event_type, {**data, "delta": delta})):
            stream_stopped = True

    def flush_locked(finish_reason=None):
        nonlocal held, held_chars, held_model, text_sent_at
        cancel_timer_locked()
        if not held or stream_stopped:
            return
        data = {"delta": "".join(held), "observed_model": held_model, "finish_reason": finish_reason}
        held, held_chars, held_model = [], 0, None
        text_sent_at = clock()
        send_locked("content.delta", data)

    def arm_timer_locked():
        nonlocal flush_timer
        if flush_timer is not None or not held or stream_stopped:
            return
        remaining_ns = CHAT_DELTA_COALESCE_NS
        if text_sent_at is not None:
            remaining_ns = max(0, CHAT_DELTA_COALESCE_NS - max(0, clock() - text_sent_at))
        delay = min(CHAT_DELTA_COALESCE_NS / 1_000_000_000, max(0.001, remaining_ns / 1_000_000_000))

        def on_timer():
            with lock:
                if flush_timer is timer:
                    flush_locked()

        timer = timer_factory(delay, on_timer)
        if hasattr(timer, "daemon"):
            timer.daemon = True
        flush_timer = timer
        timer.start()

    def stream_event(event: Any) -> None:
        nonlocal held_chars, held_model
        if emit is None:
            return
        if event.event_type == "content.delta" and event.activity is None and isinstance(event.delta, str):
            with lock:
                if stream_stopped:
                    return
                if held and (
                    held_model != event.observed_model
                    or held_chars + len(event.delta) > CHAT_DELTA_COALESCE_CHARS
                ):
                    flush_locked()
                if stream_stopped:
                    return
                held.append(event.delta)
                held_chars += len(event.delta)
                held_model = event.observed_model
                if (event.finish_reason is not None or held_chars >= CHAT_DELTA_COALESCE_CHARS
                        or text_sent_at is None or clock() - text_sent_at >= CHAT_DELTA_COALESCE_NS):
                    flush_locked(event.finish_reason)
                else:
                    arm_timer_locked()
            return
        data = {
            "delta": event.delta,
            "observed_model": event.observed_model,
            "finish_reason": event.finish_reason,
        }
        if event.activity is not None:
            data["activity"] = dict(event.activity)
        with lock:
            flush_locked()
            if not stream_stopped:
                send_locked(event.event_type, data)

    def flush() -> None:
        if emit is None:
            return
        with lock:
            flush_locked()

    stream_event.flush = flush
    return stream_event


ROUTING_STOP_MARGIN_NS = 500_000_000


def _request_stop(context):
    """sw28: the request's own deadline or stop, for a read that can end early and be asked again."""
    signal = context.effective_cancellation
    if signal is None:
        return None
    deadline = getattr(context, "deadline_monotonic_ns", None)
    if deadline is None:
        return signal.is_set
    remaining = deadline - time.monotonic_ns()
    if remaining <= 0:
        yield_at = deadline
    else:
        margin = min(ROUTING_STOP_MARGIN_NS, remaining // 4)
        yield_at = deadline - margin

    def should_yield():
        return bool(signal.is_set() or time.monotonic_ns() >= yield_at)

    return should_yield


def _carried(translated: BaseException, error: BaseException) -> BaseException:
    """chat1 (C3): the chat's translation re-labels the same failure: the new error carries the old one's counted
    failure (failure_mark.carried), so the registry's row passes it on. Returns `translated`; never raises."""
    try:
        if translated is not error:
            from .failure_mark import carried
            carried(translated, error)
    except Exception:
        pass
    return translated


def _translate(error: BaseException, prefix: str, *, action: str | None = None,
               asked: Mapping[str, Any] | None = None) -> ApplicationServiceError:
    if isinstance(error, ChatForegroundCleanupPending):
        return ApplicationServiceError(f"{prefix}.cleanup_pending", str(error), status=503,
                                       diagnostic_cause=error)
    sqlite_code = getattr(error, "sqlite_errorcode", None)
    if isinstance(error, sqlite3.OperationalError) and type(sqlite_code) is int and (sqlite_code & 255) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
        return ApplicationServiceError(f"{prefix}.storage_busy",
            "Storage is temporarily busy. Check turn activity before trying again; avoid repeating work that already completed.",
            status=409, diagnostic_cause=error)
    if isinstance(error, ApplicationServiceError):
        return error
    if isinstance(error, ModelExecutionCancelled):
        return ApplicationServiceError(f"{prefix}.stopped", "The request was stopped", status=409)
    if isinstance(error, (WorkflowStatusBusyError, HistoricalArchiveBusyError)):
        return ApplicationServiceError(f"{prefix}.status_busy", str(error), status=503)
    if isinstance(error, RoutingStatusUnfinished):  # sw28: plain words, the check goes on at the next ask.
        return ApplicationServiceError(f"{prefix}.routing_check_unfinished", str(error), status=503)
    if isinstance(error, ModelProviderError) and error.code == "resource_not_admitted":
        return ApplicationServiceError(
            f"{prefix}.resource_not_admitted",
            "Model capacity is unavailable. This model step did not start. Check available resources, wait for active work to finish, and review saved activity before retrying.", status=429,
        )
    if isinstance(error, ModelProviderError) and error.code == "account_software_missing":
        return ApplicationServiceError(f"{prefix}.{error.code}", str(error), status=503)
    if isinstance(error, ModelProviderError) and error.code == 'paused_model_settings_changed':
        return ApplicationServiceError(f'{prefix}.{error.code}', str(error), status=409)
    if isinstance(error, PausedChatPolicyChanged):
        return ApplicationServiceError(f"{prefix}.{error.code}", str(error), status=409)
    if isinstance(error, HarnessChatPolicyRejected):
        message = (
            "Request blocked before model execution. Update model routing in Models, "
            "then refresh this chat before sending again."
            if error.policy_kind == "routing" else
            "Request blocked before model execution. This session uses incompatible "
            "system instructions; check the installed harness and session policy."
        )
        return ApplicationServiceError(f"{prefix}.{error.code}", message, status=409)
    if isinstance(error, MissingWorkloadCapsuleError):
        return ApplicationServiceError(
            f"{prefix}.not_found",
            f"Workload '{error.workload_id}' references missing capsule '{error.capsule_id}'. "
            "Workloads require existing child capsules. Create an authorized child first "
            "or select an existing authorized child, then retry.",
            status=404,
        )
    if isinstance(error, KeyError):
        # Only a name the caller itself sent is repeated, so this tells it nothing new.
        name = error.args[0] if error.args else None
        shown = isinstance(name, str) and asked is not None and name in asked.values()
        return ApplicationServiceError(
            f"{prefix}.not_found", "Requested durable object was not found" + (f": {name}" if shown else ""), status=404
        )
    if isinstance(error, PermissionError):
        return ApplicationServiceError(
            f"{prefix}.permission_denied", str(error), status=403
        )
    if isinstance(error, RepeatedTargetRefused):
        # Source243: typed, so the host itself tells the person; the status and failure class stay as before.
        # Source305: the no-progress follow-up stop is the same typed stop with its own kind.
        return ApplicationServiceError(f"{prefix}.{error.kind}", str(error), status=400, stop={
            "kind": error.kind, "files": list(error.files), "reasons": list(error.reasons)})
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError(
            f"{prefix}.invalid_request", str(error), status=400
        )
    if isinstance(error, RuntimeError):
        message = str(error)
        if prefix == "orchestrators.manage" and action == "create" and message in {
            "capsule_id already exists",
            "command_id was already used with different input",
            "creation command_id was already used with different input",
        }:
            message += (
                '. Creation never updates an existing capsule. Inspect the existing agent with '
                'orchestrators.read {"action":"capsule","capsule_id":"<existing ID>"}; '
                'reuse it only if authorized and suitable. Only an identical request can reuse '
                'its creation command_id. For a different agent, use a new command_id and a capsule_id no agent '
                'holds.'  # Source267 (PR5J #5): say the way forward, not only what failed.
            )
        return ApplicationServiceError(f"{prefix}.conflict", message, status=409)
    return ApplicationServiceError(
        f"{prefix}.failed", "Canonical authority rejected the request", status=503
    )


def _read_budget(context: ApplicationServiceContext) -> int:
    """Allow for the exact success envelope even when a caller has a smaller tool limit."""
    from .model_read_bounds import READ_ANSWER_BYTES

    if context.tool_result_bytes is None:
        return READ_ANSWER_BYTES
    envelope = {"request_id": context.request_id, "capability_id": "orchestrators.read",
                "ok": True, "status": 200, "result": {}}
    overhead = encoded_size(envelope) - encoded_size(envelope["result"])
    return min(READ_ANSWER_BYTES, context.tool_result_bytes - overhead)


def _role_links_page(fabric, context, payload):
    _fields(payload, {"action", "capsule_id", "limit", "cursor", "offset", "view"})
    principal = context.principal.principal_id
    capsule_id = None if payload.get("capsule_id") is None else _text(payload["capsule_id"], "capsule_id")
    view = _text(payload.get("view", "full"), "view", maximum=16)
    if view not in {"full", "compact"}:
        raise ValueError("role_links view must be full or compact")
    limit = _integer(payload.get("limit", 32), "limit", minimum=1, maximum=64)
    offset = _integer(payload.get("offset", 0), "offset", minimum=0, maximum=2**31 - 1)
    cursor = payload.get("cursor")
    if cursor is not None:
        if "offset" in payload:
            raise ValueError("Use either cursor or offset for role_links")
        match = re.fullmatch(r"rl1:([1-9][0-9]{0,9}):([0-9a-f]{64})", _text(cursor, "cursor"))
        if match is None:
            raise ValueError("cursor must be the next_cursor of an earlier role_links page")
        offset = int(match[1])

    # The fabric has already applied visibility, expiry, pairing and deterministic ordering.
    result = fabric.role_links(principal_id=principal, capsule_id=capsule_id)
    links = result["links"]
    total = len(links)
    explicit = view == "compact" or any(key in payload for key in ("limit", "cursor", "offset"))
    budget = _read_budget(context)
    if not explicit and (context.tool_result_bytes is None or (total <= limit and encoded_size(result) <= budget)):
        return result

    # A grant can expire without a graph revision. Bind the cursor to the actual
    # eligible rows and scope, hashing one row at a time instead of one giant answer.
    fingerprint = hashlib.sha256()
    for value in chain(([principal, capsule_id, view],), links):
        fingerprint.update(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
    digest = fingerprint.hexdigest()
    if cursor is not None and (match[2] != digest or offset >= total):
        raise ApplicationServiceError("orchestrators.stale_cursor", "Role links changed. Restart at the first page.",
                                      status=409)
    rows = links[offset:offset + limit]
    if view == "compact":
        rows = [{key: row[key] for key in ("pair", "direction", "preset", "managed_by_connect")} for row in rows]
    sizes = [encoded_size(row) + 1 for row in rows]
    size = sum(sizes)
    while True:
        end = offset + len(rows)
        more = end < total
        continuation = {"has_more": more, "next_cursor": f"rl1:{end}:{digest}" if more else None}
        page = {"view": view, "requested_limit": limit, "offset": offset, "returned": len(rows),
                "total_matching": total, **continuation}
        answer = {**result, "links": [], "page": page, "total_count": total, **continuation}
        if encoded_size(answer) + max(0, size - 1) <= budget:
            answer["links"] = rows
            return answer
        if len(rows) <= 1:
            raise ValueError("A role link exceeds this response budget. Request view=compact or a larger budget.")
        rows.pop()
        size -= sizes.pop()


def _mailbox_read(fabric, context, payload, *, inbox: bool):
    fields = {"action", "capsule_id", "limit", "before_sequence"}
    _fields(payload, fields if inbox else fields | {"view"})
    view = _text(payload.get("view", "full"), "view", maximum=16)
    if view not in {"full", "identity", "compact"}:
        raise ValueError("capsule view must be full, identity or compact")
    capsule_id = _text(payload.get("capsule_id"), "capsule_id")
    capsule, mailbox = fabric.read_capsule_mailbox(principal_id=context.principal.principal_id, capsule_id=capsule_id)
    if view == "identity":
        return {"capsule": capsule.as_dict()}
    limit = _integer(payload.get("limit", 50 if inbox else 20), "limit", minimum=1, maximum=100)
    before = payload.get("before_sequence")
    if before is not None:
        before = _integer(before, "before_sequence", minimum=1, maximum=2**63 - 1)
    total = len(mailbox.messages)
    budget = _read_budget(context)
    if inbox:
        target = answer = {"schema_version": 1, "capsule_id": capsule_id, "mailbox_revision": mailbox.revision,
                           "next_sequence": mailbox.next_sequence, "messages": []}
    else:
        target = {"schema_version": mailbox.schema_version, "session": mailbox.session.as_dict(),
                  "owner_agent_id": mailbox.owner_agent_id, "revision": mailbox.revision,
                  "next_sequence": mailbox.next_sequence, "messages": []}
        answer = {"capsule": capsule.as_dict(), "mailbox": target}
        # Preserve the original full reply whenever possible, without first
        # thawing every message to discover that the tool cannot carry them.
        if view == "full" and "limit" not in payload and before is None and (
            context.tool_result_bytes is None
            or encoded_size(answer) + mailbox.encoded_bytes + max(0, total - 1) <= budget
        ):
            target["messages"] = [message.as_dict() for message in mailbox.messages]
            return answer
        target["message_count"] = total
        if view == "compact":
            answer["capsule"] = {key: answer["capsule"][key] for key in
                                 ("capsule_id", "capsule_kind", "status", "revision", "model_route_ref")}

    eligible = [item for item in mailbox.messages if before is None or item.sequence < before]
    selected = [] if view == "compact" else eligible[-limit:]
    # Measure the actual page metadata and comma-separated message sizes. Only
    # the final contiguous suffix is materialized, in ascending sequence order.
    size = sum(item.encoded_bytes + 1 for item in selected)
    while True:
        older = len(eligible) > len(selected)
        next_before = selected[0].sequence if older and selected else None
        if not inbox and older and not selected:
            # Even the newest message may not fit alongside full capsule
            # metadata. The inbox can read it without advancing the boundary.
            target.pop("page", None)
            latest = eligible[-1]
            target["latest_message"] = {"sequence": latest.sequence, "message_id": latest.message_id,
                                        "message_type": latest.message_type}
        elif view != "compact":
            target["page"] = {"before_sequence": before, "next_before_sequence": next_before,
                              "has_older": older, "requested_limit": limit}
        if not inbox:
            answer["omitted_mailbox_count"] = total - len(selected)
            target["messages_omitted"] = len(selected) < total
            if older:
                boundary = next_before if selected else before
                target["inbox_request"] = {"action": "inbox", "capsule_id": capsule_id, "limit": limit,
                                           **({"before_sequence": boundary} if boundary is not None else {})}
        if (inbox and context.tool_result_bytes is None) or encoded_size(answer) + max(0, size - 1) <= budget:
            target["messages"] = [item.as_dict() for item in selected]
            return answer
        if not selected or (inbox and len(selected) == 1):
            raise ValueError("Mailbox data exceeds this response budget. Use capsule view=compact or a larger inbox budget.")
        size -= selected.pop(0).encoded_bytes + 1


def _owner_workflows(payload, context, fabric, workflow_runtime, require_workflow_admission):
    _fields(payload, {"action", "capsule_id", "cursor", "limit"})
    # A capsule asking with no id means its own work.
    principal = context.principal.principal_id
    own = principal.removeprefix("capsule/") if principal.startswith("capsule/") else None
    capsule_id = _text(payload.get("capsule_id", own), "capsule_id")
    fabric.require_capsule_permission(
        principal_id=context.principal.principal_id,
        capsule_id=capsule_id,
        permission="receive_summary",
    )
    cursor = payload.get("cursor")
    if cursor is not None:
        cursor = _text(cursor, "cursor")
    limit = _integer(payload.get("limit", 16), "limit", minimum=1, maximum=32)
    items, scanned, failed, incomplete = [], 0, 0, False
    # Fill an owner page across unrelated records without an unbounded
    # history scan: at most four existing pages / 128 streams. Asking
    # only for the remaining space never skips an owned result.
    for _ in range(4):
        require_workflow_admission(context)
        page = workflow_runtime.newest_page(
            cursor=cursor, limit=limit - len(items), owner_capsule_id=capsule_id)
        scanned += page.get("scanned_count", len(page["items"]) + page.get("failed_count", 0))
        failed += page.get("failed_count", 0)
        incomplete = incomplete or page.get("incomplete", False)
        items.extend(item for item in page["items"]
                     if item["owner_capsule_id"] == capsule_id)
        require_workflow_admission(context)
        fabric.require_capsule_permission(
            principal_id=context.principal.principal_id,
            capsule_id=capsule_id, permission="receive_summary")
        next_cursor = page["next_cursor"]
        if page["has_more"] and (not isinstance(next_cursor, str)
                or not next_cursor or next_cursor == cursor):
            raise RuntimeError("Workflow directory cursor did not advance")
        if not page["has_more"] or len(items) == limit:
            break
        cursor = next_cursor
    return {
        "capsule_id": capsule_id,
        "workflows": items,
        "next_cursor": page["next_cursor"],
        "has_more": page["has_more"],
        "scanned_count": scanned,
        "incomplete": incomplete,
        "failed_count": failed,
    }


def build_orchestrator_application_service_bindings(
    fabric: OrchestratorFabric,
    *,
    workflow_runtime: BoundedWorkflowRuntime | None = None,
    role_packs_host: RolePacksHost | None = None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Expose H3, self-awareness, history, and H4 gap assessment on port 10190."""

    if not isinstance(fabric, OrchestratorFabric):
        raise TypeError("fabric must be an OrchestratorFabric")
    if role_packs_host is None:
        role_packs_host = RolePacksHost(fabric.state_root / "role_packs")
    if workflow_runtime is None:
        workflow_runtime = BoundedWorkflowRuntime(
            OrchestrationWorkflowController(fabric),
            operation_log=fabric.operation_log,
        )
    elif workflow_runtime.controller.fabric is not fabric:
        raise ValueError("workflow runtime belongs to a different fabric")
    workflow_controller = workflow_runtime.controller
    from .follow_up_suggestions import CREATE_WORKFLOW, FollowUpSuggestions, SuggestionRefused, _PRESS_ID
    suggestions = fabric.follow_up_suggestions = FollowUpSuggestions(workflow_runtime)  # Source309b
    workflow_observations = _WorkflowReadObservations()
    from .task_build_authorization import TaskBuildAuthorization
    fabric.task_build_authority = TaskBuildAuthorization(workflow_runtime)
    from .task_workspace_authorization import TaskWorkspaceAuthorization
    fabric.task_workspace_authority = TaskWorkspaceAuthorization(workflow_runtime)
    from .task_execution_authorization import TaskExecutionAuthorization
    fabric.task_execution_authority = TaskExecutionAuthorization(workflow_runtime)
    from .application_source_update import ApplicationSourceUpdates
    fabric.application_updates = ApplicationSourceUpdates(workflow_runtime)
    workflow_runtime.delivery.application_updates = fabric.application_updates
    from .application_restart import ApplicationRestart
    fabric.application_restart = ApplicationRestart(workflow_runtime)
    workflow_runtime.delivery.application_restart = fabric.application_restart
    from .chat_approval_answer import ApprovalAnswerSweep  # approve1 (B): unanswered cards, swept with no page open.
    workflow_runtime.delivery.approval_answers = ApprovalAnswerSweep(fabric)
    workflow_runtime.delivery.chat_backups = fabric.chat_backups
    from .agent_profiles import AgentProfiles, JobDocumentConflict
    agent_profiles = AgentProfiles(fabric.state_root / "harness" / "agent-profiles.sqlite3",
                                   operator_capsule_id=fabric.master_capsule_id)

    def memory_access(context, capsule_id, *, write=False):
        if context.cancelled():
            raise ApplicationServiceError("capability.cancelled", "Memory request cancelled", status=409)
        if context.deadline_expired():
            raise ApplicationServiceError("capability.deadline_exceeded", "Memory request deadline expired", status=504)
        fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                         capsule_id=capsule_id, permission="read_content")
        if write:
            fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                             capsule_id=capsule_id, permission="publish_content")

    def require_workflow_read(context, workflow_id):
        snapshot = workflow_controller._journal(workflow_id).snapshot()
        fabric.require_capsule_permission(
            principal_id=context.principal.principal_id,
            capsule_id=snapshot["config"]["owner_capsule_id"],
            permission="read_content",
        )

    def workflow_response(workflow_id, workflow, runtime_snapshot, principal_id, *, context=None):
        completion = workflow_runtime.completion(workflow_id)

        def matches_completion(public):
            return (
                public["workflow_id"] == workflow_id
                and public["status"] in {"accepted", "blocked", "cancelled"}
                and public["resource_status"] == "clear"
                and {
                    "schema_version": public["schema_version"],
                    "workflow_id": public["workflow_id"],
                    "owner_capsule_id": public["owner_capsule_id"],
                    "status": public["status"],
                    "reason": public["reason"],
                    "current_operation_id": public["current_operation_id"],
                    "round_count": len(public["rounds"]),
                } == completion
            )

        if completion is not None and not matches_completion(workflow):
            workflow = workflow_controller.read(workflow_id)
            if not matches_completion(workflow):
                raise ApplicationServiceError(
                    "orchestrators.workflow_conflict",
                    "Workflow projection conflicts with its durable completion",
                    status=409,
                )
        delivery = workflow_runtime.delivery.status(workflow_id)
        delivery_observed_at_ns = time.time_ns()
        follow_up = _workflow_follow_up(
            workflow, completion, delivery, runtime_snapshot, principal_id,
        )
        if follow_up['action'] == 'await_notification' and workflow_observations.repeated(context, workflow):
            follow_up = {**follow_up,
                'observation': 'workflow_snapshot_unchanged_in_this_turn',
                'guidance': 'This fresh read returned the same workflow snapshot as your previous '
                    'check in this turn. It provides no new completion evidence; background work '
                    'may still be progressing. ' + follow_up['guidance']}
        prior_rounds = {}
        if workflow["status"] == "blocked" and len(workflow["rounds"]) > 1:
            # The latest round may have stopped before a reviewer ran. Point to
            # existing history without copying stale findings into a new verdict,
            # changing completion identity, or reading the history again here.
            prior_rounds = {
                "prior_round_reads": [
                    {"capability_id": "orchestrators.read",
                     "request": {"action": "operation", "operation_id": row["operation_id"]}}
                    for row in reversed(workflow["rounds"][:-1])
                ],
                "prior_round_guidance": (
                    "Inspect earlier rounds for completed independent reviews and required repairs "
                    "before planning follow-up work. An interrupted latest round does not mean "
                    "earlier reviews never ran. These are historical records, not approval of the "
                    "current files. Follow each read through its normal permission checks."
                ),
            }
        return {
            "workflow": workflow,
            "completion": completion,
            **prior_rounds,
            "follow_up": follow_up,
            "artifact_store": "harness",
            "current_round_read": (
                {
                    "capability_id": "orchestrators.read",
                    "request": {
                        "action": "operation",
                        "operation_id": workflow["current_operation_id"],
                    },
                }
                if workflow["current_operation_id"] is not None else None
            ),
            "delivery": delivery,
            "suggestion_decisions": _suggestion_decisions(workflow_id, workflow),
            "delivery_observation": (None if delivery is None else {
                "semantics": "snapshot", "observed_at_ns": delivery_observed_at_ns,
                "state": delivery["state"], "revision": delivery["revision"],
                "reporting_guidance": (
                    "Delivery state is a snapshot at read time. A completion turn remains "
                    "delivering until its response is saved. Report the workflow outcome and "
                    "saved evidence; do not describe this transient state as current in final "
                    "prose or claim delivered before confirmation. Live status is in Process."
                ),
            }),
            "dispatch": {
                "state": runtime_snapshot.get(
                    "dispatch_status", runtime_snapshot["state"]
                ),
                "active": workflow_id in runtime_snapshot["active_workflows"],
                **({"recovery_required": True}
                   if workflow_id in runtime_snapshot.get("cleanup_workflows", ()) else {}),
            },
        }

    def _suggestion_decisions(workflow_id, workflow):
        """Source302: a finished workflow's suggestions and the lead's decisions on them; None when it made none
        or is a campaign (campaigns decide with finish_campaign)."""
        suggestions = workflow.get("suggested_tasks") or []
        if not suggestions or workflow.get("campaign"):
            return None
        from .workflow_revisions import suggestion_id
        from .workflow_completion_delivery import DECISION_TOOL_NAME  # Source343a: the name the model sees.
        decisions = workflow_runtime.delivery.journal.suggestion_decisions(workflow_id)
        return {
            "to_decide": [] if decisions is not None else [
                {"suggestion_id": suggestion_id(task), "title": task.get("title")} for task in suggestions],
            "decisions": decisions,
            # Source312a: every review round's recommendations are listed, and each one is decided by the lead
            # before the job is reported finished.
            "guidance": None if decisions is not None else (
                "These are the recommendations from every review round of this job. Each one ends one of two ways "
                "before you give your answer: added or rejected. To add one, first start the work that does it "
                "(create_workflow under the same project owner with reason, for a fix to the files this job "
                "accepted: its jobs start from the project copy, which holds them; start_change only for new work in "
                "a NEW project, which does not hold them), then decide it take with work naming that job, or "
                "the suggestion_id the host returned if it saved your call for the person to start. To reject one, "
                "decide it leave with the reason. Decide every one in one " + DECISION_TOOL_NAME
                + " call with control "
                "decide_suggestions; the person sees each reason. One you leave undecided is recorded for the "
                "person as rejected: \"Rocko gave no decision\"."),
            **({"not_listed": " ".join(filter(None, (
                f"{len(suggestions)} shown; {workflow['suggested_tasks_omitted']} more were made and are not listed."
                if workflow.get("suggested_tasks_omitted") else "",
                f"{workflow['suggested_reviews_unread']} review(s) of this job could not be read here."
                if workflow.get("suggested_reviews_unread") else "", "Say so to the person.")))}
               if workflow.get("suggested_tasks_omitted") or workflow.get("suggested_reviews_unread") else {}),
        }

    def _added_work(workflow_id, named):
        """Source314a: what the host knows about the work a take names, handed to the one check. The request this
        job belongs to is read here: a job with none is one thing, a record that can't be read is another, and that
        one refuses."""
        from .workflow_campaign_tools import ADDED_HOW, added_work
        try:
            delivery = workflow_controller._journal(workflow_id).snapshot()['config'].get('completion_delivery')
            root = None if delivery is None else workflow_runtime.delivery.journal.root(delivery['root_id'])
        except Exception:
            raise ValueError('The request this job belongs to could not be read just now, so the work a take names '
                             'could not be checked. Nothing was recorded. Decide again in a moment. ' + ADDED_HOW
                             ) from None
        card = made = started = None
        try:
            if named.startswith('fu-'):
                card = suggestions.read(named)
            else:
                state = workflow_controller._journal(named)._read()
                made = state is not None
                # Asked to run (now or at a set time), or already past that: created alone is not started.
                started = made and bool(state.get('run_requests') or state.get('rounds')
                                        or state.get('status') in {'accepted', 'blocked', 'cancelled'})
        except Exception:  # An id no record can have: the check refuses it as not found.
            pass
        return added_work(named, workflow_id, root=root, card=card, made=bool(made), started=bool(started))

    def require_workflow_admission(context):
        if context.cancelled() or context.deadline_expired():
            raise ApplicationServiceError(
                "orchestrators.cancelled",
                "Workflow request was cancelled or its deadline expired",
                status=408,
            )

    def read(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action", "snapshot"), "action", maximum=32)
            if action == 'execution_grants':
                _fields(payload, {'action', 'capsule_id', 'before_sequence', 'stops_only'})
                stops_only = payload.get('stops_only', False)
                if not isinstance(stops_only, bool):
                    raise ValueError('stops_only must be a boolean')
                return fabric.task_execution_authority.status(context.principal,
                    capsule_id=_text(payload.get('capsule_id'), 'capsule_id'),
                    before_sequence=None if payload.get('before_sequence') is None else _integer(
                        payload['before_sequence'], 'before_sequence', minimum=1, maximum=2**63-1),
                    stops_only=stops_only)
            if action == 'workspace_tasks':
                _fields(payload, {'action', 'capsule_id', 'before_sequence'})
                return fabric.task_workspace_authority.status(context.principal,
                    capsule_id=_text(payload.get('capsule_id'), 'capsule_id'),
                    before_sequence=None if payload.get('before_sequence') is None else _integer(
                        payload['before_sequence'], 'before_sequence', minimum=1, maximum=2**63-1))
            if action == "failure_cases":
                from .task_workspace_authorization import _local_user
                if not _person_call(context):
                    raise PermissionError("Listing failure cases is the person's read")
                _local_user(context.principal)  # LRN1b-list: people_only, like workspace_tasks.
                _only_known_keys(payload, _FAILURE_LIST_FIELDS)
                # Read only: passes a state root, never the curriculum object whose constructor creates storage.
                return _list_failure_cases(_failure_state_root(fabric.skill_packages), split=payload.get("split"),
                                           cursor=payload.get("cursor"), limit=payload.get("limit", 32))
            if action == "pending_approvals":
                from .task_workspace_authorization import _local_user
                if not _person_call(context):
                    raise PermissionError("Listing pending approvals is the person's read")
                _local_user(context.principal)  # Wave 14 (P1-3): people_only, like failure_cases.
                _fields(payload, {"action"})
                return fabric.pending_approvals_summary(principal_id=context.principal.principal_id)
            if action == "projects":
                from .workspace_session_bindings import own_projects
                _fields(payload, {"action", "capsule_id"})
                return own_projects(fabric, principal_id=context.principal.principal_id)
            if action == "project_agents":
                from .workspace_session_bindings import project_agents
                # Most reads here take capsule_id, and P97's first call sent one. It changes nothing.
                _fields(payload, {"action", "experiment_id", "project_id", "capsule_id"})
                # project_id is the user's word for the same thing.
                reference = payload.get("experiment_id", payload.get("project_id"))
                if reference is None:
                    raise ValueError("project_agents needs experiment_id: a project ID, or the project's name; "
                                     "the projects read lists yours")
                return project_agents(fabric, _text(reference, "experiment_id"),
                                      principal_id=context.principal.principal_id)
            if action == "skill_catalog":
                from .skill_catalog import skill_catalog_page
                _fields(payload, {"action", "capsule_id", "query", "source", "status", "role_id", "cursor", "limit"})
                owner = _text(payload.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=owner, permission="read_content")
                return skill_catalog_page(fabric, owner, query=payload.get("query"),
                    source=payload.get("source"), status=payload.get("status"), role_id=payload.get("role_id"),
                    cursor=payload.get("cursor"), limit=_integer(payload.get("limit", 16), "limit", minimum=1, maximum=16))
            if action in {"skill_suite_run", "skill_artifact_state"}:
                from . import skill_host_truth_readers as truth
                _only_known_keys(payload, truth.SUITE_RUN_FIELDS if action == "skill_suite_run"
                                 else truth.ARTIFACT_STATE_FIELDS)
                owner = _text(payload.get("capsule_id"), "capsule_id")
                # Permission first: a caller without read_content never reaches storage.
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=owner, permission="read_content")
                reader = truth.read_skill_suite_run if action == "skill_suite_run" else truth.read_skill_artifact_state
                return reader(fabric.skill_packages, payload)
            if action in {"skill_candidates", "skill_candidate"}:
                from .skill_candidate_inventory import read_candidates
                _fields(payload, {"action", "capsule_id", "package_id", "after_package_id", "include_archived", "query"})
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=capsule_id, permission="read_content")
                raw_archived = payload.get("include_archived", False)
                if raw_archived in ("true", "false"):
                    raw_archived = raw_archived == "true"
                if action == "skill_candidate" and not payload.get("package_id"):
                    raise ValueError("Inspect requires an exact package_id")
                return read_candidates(fabric.skill_packages, capsule_id,
                    package_id=payload.get("package_id") if action == "skill_candidate" else None,
                    after_package_id=payload.get("after_package_id"),
                    include_archived=_boolean(raw_archived, "include_archived"), query=payload.get("query"))
            if action == "profiles":
                _fields(payload, {"action"})
                return agent_profiles.read(context.principal.principal_id)
            if action == 'campaign':
                _fields(payload, {'action', 'workflow_id'})
                workflow_id = _text(payload.get('workflow_id'), 'workflow_id', maximum=128)
                require_workflow_read(context, workflow_id)
                config = workflow_controller._journal(workflow_id).snapshot()['config']
                if 'campaign' not in config:
                    raise ValueError('workflow has no continuing campaign')
                return workflow_controller.campaigns.read(config['campaign']['campaign_id'])
            if action == 'workflow_draft':
                from .workflow_revisions import revision_draft
                _fields(payload, {'action', 'workflow_id'})
                workflow_id = _text(payload.get('workflow_id'), 'workflow_id', maximum=128)
                require_workflow_read(context, workflow_id)
                return revision_draft(workflow_controller, workflow_id)
            if action == 'workflow_builds':
                _fields(payload, {'action', 'workflow_id'})
                workflow_id = _text(payload.get('workflow_id'), 'workflow_id', maximum=128)
                require_workflow_read(context, workflow_id)
                return {'workflow_id': workflow_id,
                        'build_authorization': fabric.task_build_authority.workflow_status(workflow_id)}
            if action == "workload_context":
                _fields(payload, {"action", "owner_capsule_id", "workloads", "policy", "revision_source", "project_evidence"})
                owner = _text(payload.get("owner_capsule_id"), "owner_capsule_id")
                workloads = payload.get("workloads")
                if isinstance(workloads, str):
                    from .bounded_json import loads_bounded_json
                    workloads = loads_bounded_json(workloads, max_bytes=64 * 1024)
                specs = list(fabric._normalize_workload_specs(_json_value(workloads)))
                raw_policy = None
                normalized_policy = None
                if "policy" in payload:
                    from .orchestration_workflow_plan import normalize_policy
                    raw_policy = payload["policy"]
                    if isinstance(raw_policy, str):
                        from .bounded_json import loads_bounded_json
                        raw_policy = loads_bounded_json(raw_policy, max_bytes=64 * 1024)
                    raw_policy = _json_value(raw_policy)
                    normalized_policy = normalize_policy(raw_policy)
                backups = ((normalized_policy or {}).get("failure_recovery") or {}).get("fallback_capsules", {})
                for capsule_id in {owner, *(spec["capsule_id"] for spec in specs),
                                   *(cid for candidates in backups.values() for cid in candidates)}:
                    try:
                        fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                            capsule_id=capsule_id, permission="read_content")
                    except KeyError as error:
                        participant = next((spec for spec in specs if spec["capsule_id"] == capsule_id), None)
                        if capsule_id != owner and participant is not None and error.args == (capsule_id,):
                            raise MissingWorkloadCapsuleError(
                                workload_id=participant["workload_id"], capsule_id=capsule_id,
                            ) from None
                        raise
                revision_source = None
                if "revision_source" in payload:
                    from .workflow_revisions import validate_revision_source
                    value = payload["revision_source"]
                    if isinstance(value, str):
                        from .bounded_json import loads_bounded_json
                        value = loads_bounded_json(value, max_bytes=64 * 1024)
                    revision_source = validate_revision_source(_json_value(value))
                    require_workflow_read(context, revision_source['workflow_id'])
                # The same owned lineage used by creation supplies its canonical
                # request/grant overhead. No caller-supplied task text is trusted.
                continuation = None
                if (context.principal.principal_id == "capsule/" + owner
                        and context.mediated_workload_id is not None):
                    try:
                        continuation = resolve_workflow_continuation(
                            workflow_runtime, context, owner_capsule_id=owner,
                            command_id=context.request_id)
                    except PermissionError:
                        # Read permission was checked above. No live owned origin
                        # means no private request/grant overhead is attached.
                        pass
                preview = workflow_controller.preview_context(owner_capsule_id=owner, workloads=specs,
                    policy=raw_policy, revision_source=revision_source, _continuation=continuation,
                    project_evidence=_project_selection(payload), _project_evidence_context=context)
                if 'project_evidence' in preview:
                    preview['project_evidence_creation'] = {
                        'tool_id': 'application.orchestrators.create_workflow',
                        'argument_field': None, 'action': 'create_workflow',
                        'project_evidence': preview['project_evidence']['selection'],
                        'guidance': 'Use the current task-scoped typed schema (discovery61 or later). '
                            'Older typed schemas do not accept project_evidence: update the sessions '
                            'through their exact policy hashes first. Generic management is a legacy '
                            'fallback with exact approval, not automatic coordination. '
                            'This preview grants no permission.'}
                return preview
            if action == "workflow":
                _fields(payload, {"action", "workflow_id"})
                workflow_id = _text(payload.get("workflow_id"), "workflow_id", maximum=128)
                require_workflow_read(context, workflow_id)
                response = workflow_response(
                    workflow_id,
                    workflow_controller.read(workflow_id),
                    workflow_runtime.snapshot(),
                    context.principal.principal_id, context=context,
                )
                # Source323a (A5): this read serves the workflow's page, and only it carries the job report.
                response["workflow"] = workflow_controller.page_view(response["workflow"])
                return response
            if action == "workflow_directory":
                _fields(payload, {"action", "mode", "cursor", "limit"})
                require_workflow_admission(context)
                return workflow_directory_page(
                    workflow_runtime, principal_id=context.principal.principal_id,
                    mode=_text(payload.get("mode", "newest"), "mode", maximum=16),
                    cursor=payload.get("cursor"),
                    limit=_integer(payload.get("limit", 16), "limit", minimum=1, maximum=32),
                )
            if action == "workflows":
                return _owner_workflows(payload, context, fabric, workflow_runtime, require_workflow_admission)
            if action == "capabilities":
                _fields(payload, {"action"})
                return {
                    # Source286: the one table of read actions; people-only ones are not named to an agent.
                    "actions": visible_read_actions(context.principal.principal_id),
                    "planning_context": {
                        "action": "workload_context",
                        "required_fields": ["owner_capsule_id", "workloads"],
                        "optional_fields": ["policy"],
                        "workloads_format": "Same explicit workload objects as create_workflow",
                        "purpose": "Inspect effective phase tools, initial context and explicit recovery choices. Pass policy in the same format as create_workflow (object or JSON query text). No model call, permission grant or workflow creation.",
                    },
                    "graph_id": fabric.agent_graph.graph_id,
                    "master_capsule_id": fabric.master_capsule_id,
                    "durable": True,
                    "restart_reconciled": True,
                }
            if action == "storage":
                _fields(payload, {"action"})
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                    capsule_id=fabric.master_capsule_id, permission="read_content")
                return {"schema_version": 1, "graph": fabric.agent_graph.retention_status(),
                        "artifacts": fabric.artifact_store.capacity.status(),
                        # Source286: say which store each number is about; two answers were read as one.
                        "stores": {"graph": "the agent graph's retained records",
                                   "artifacts": "the harness evidence store (records of model and tool runs); "
                                                "the media library is artifacts.read storage_budget"}}
            if action == "retention_preview":
                # Source283: what a cleanup could free, read only. The scan runs in the background (a cold one takes
                # minutes); this returns its status and the last result at once, and start=true begins one.
                from .harness_retention_preview import preview_status
                _fields(payload, {"action", "start"})
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                    capsule_id=fabric.master_capsule_id, permission="read_content")
                return preview_status(fabric.state_root, fabric.artifact_store.root,
                                      start=_boolean(payload.get("start"), "start"))
            if action == "snapshot":
                _fields(payload, {"action", "view", "time_format"})
                time_format = payload.get("time_format")
                if time_format not in (None, "decimal"):
                    raise ValueError("time_format must be decimal when supplied")
                snapshot = fabric.snapshot(
                    view=_text(payload.get("view", "full"), "view", maximum=16),
                    principal_id=context.principal.principal_id,
                )
                if time_format == "decimal":
                    # Editable browser timestamps must survive JSON's number boundary.
                    # Native snapshots and durable event contracts retain integers.
                    snapshot = {**snapshot,
                        "goals": [{**goal, "deadline_at_ns": (
                            str(goal["deadline_at_ns"]) if goal["deadline_at_ns"] is not None else None
                        )} for goal in snapshot["goals"]],
                        "schedules": [{**schedule,
                            "next_due_at_ns": str(schedule["next_due_at_ns"]),
                            "interval_ns": (str(schedule["interval_ns"])
                                            if schedule["interval_ns"] is not None else None),
                        } for schedule in snapshot["schedules"]],
                    }
                return snapshot
            if action == "conversation":
                from .conversation_branches import branch_metadata
                _fields(payload, {"action", "capsule_id"})
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=capsule_id, permission="read_content")
                return {"capsule_id": capsule_id, "conversation": branch_metadata(fabric, capsule_id)}
            if action in {"capsule", "inbox"}:
                return _mailbox_read(fabric, context, payload, inbox=action == "inbox")
            if action == "role_links":
                return _role_links_page(fabric, context, payload)
            if action == "ecosystem_packs_list":
                return read_ecosystem_packs(fabric, context, payload)
            if action == "capsule_directory":
                # Wave 17: a compact, paged list of the agents this caller may read.
                _fields(payload, {"action", "capsule_kind", "status", "parent_capsule_id", "include_archived",
                                  "query", "cursor", "limit"})
                optional = {name: (None if payload.get(name) is None else _text(payload[name], name))
                            for name in ("capsule_kind", "status", "parent_capsule_id", "cursor")}
                return fabric.capsule_directory(
                    principal_id=context.principal.principal_id, **optional,
                    include_archived=_boolean(payload.get("include_archived"), "include_archived"),
                    query=None if payload.get("query") in (None, "") else _text(payload["query"], "query",
                                                                                maximum=512),
                    limit=_integer(payload.get("limit", 32), "limit", minimum=1, maximum=64),
                )
            if action == "operation":
                _fields(payload, {"action", "operation_id"})
                operation_id = _text(payload.get("operation_id"), "operation_id")
                return fabric.operation_with_output_pages(
                    operation_id,
                    principal_id=context.principal.principal_id,
                )
            if action in {"output", "assignment"}:
                _fields(
                    payload,
                    {"action", "operation_id", "workload_id", "offset", "limit"},
                )
                reader = fabric.operation_output if action == "output" else fabric.operation_assignment
                return reader(
                    _text(payload.get("operation_id"), "operation_id"),
                    _text(payload.get("workload_id"), "workload_id"),
                    principal_id=context.principal.principal_id,
                    offset=_integer(
                        payload.get("offset", 0), "offset", minimum=0, maximum=2**31 - 1
                    ),
                    limit=_integer(
                        payload.get("limit", 8000), "limit", minimum=1, maximum=16000
                    ),
                )
            if action == "output_evidence":
                _fields(payload, {"action", "operation_id", "workload_id"})
                return fabric.operation_output_evidence(
                    _text(payload.get("operation_id"), "operation_id"),
                    _text(payload.get("workload_id"), "workload_id"),
                    principal_id=context.principal.principal_id,
                )
            if action == "operations":
                _fields(payload, {"action", "capsule_id", "cursor", "limit"})
                return fabric.list_capsule_operations(
                    capsule_id=_text(payload.get("capsule_id"), "capsule_id"),
                    principal_id=context.principal.principal_id,
                    after_stream_id=(
                        None
                        if payload.get("cursor") is None
                        else _text(payload["cursor"], "cursor")
                    ),
                    limit=_integer(
                        payload.get("limit", 64), "limit", minimum=1, maximum=64
                    ),
                    check=lambda: require_workflow_admission(context),
                )
            if action == "overview":
                _fields(payload, {"action", "capsule_id", "operation_ids"})
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(
                    principal_id=context.principal.principal_id,
                    capsule_id=capsule_id,
                    permission="receive_summary",
                )
                return fabric.conversation_control_overview(
                    capsule_id=capsule_id,
                    operation_ids=_array(
                        payload.get("operation_ids", ()),
                        "operation_ids",
                        maximum=64,
                    ),
                )
            if action == "model_selection":
                from .model_read_bounds import MODEL_READ_BOUNDS, bounded_read, take_bound_fields
                stripped, bound_request = take_bound_fields(payload)
                _fields(stripped, {"action", "capsule_id"})
                capsule_id = _text(stripped.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=capsule_id, permission="read_content")
                answer = fabric.model_selection_status(capsule_id=capsule_id)
                # application.models.available_routes paginates answer['routes'] via _available_routes_page();
                # bounding raw model_selection before pagination strips 'routes' when >64 KiB.
                skip_model_bound = (
                    context.tool_argument_names is not None
                    and "after_route_ref" in context.tool_argument_names
                )
                try:
                    return bounded_read(
                        MODEL_READ_BOUNDS[("orchestrators.read", "model_selection")],
                        answer,
                        bound_request,
                        model_read=context.mediated_workload_id is not None and not skip_model_bound,
                    )
                except LookupError as exc:
                    raise KeyError(str(exc)) from None
            if action == "routing":
                _fields(payload, {"action", "capsule_id"})
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                principal_id = context.principal.principal_id
                try:
                    fabric.require_capsule_permission(
                        principal_id=principal_id,
                        capsule_id=capsule_id,
                        permission="receive_summary",
                    )
                except PermissionError:
                    if not principal_id.startswith("capsule/"):
                        raise
                    # An existing subtree manager may already request this
                    # exact approved rebind. Reveal only its control metadata,
                    # never private blockers, session IDs or conversation data.
                    fabric.require_orchestrator_management_authority(
                        principal_id=principal_id, action="routing_rebind",
                        payload={"capsule_id": capsule_id},
                    )
                    status = fabric.capsule_routing_policy_status(capsule_id=capsule_id,
                                                                 should_yield=_request_stop(context))
                    keys = ("status", "persisted_policy_sha256", "current_policy_sha256",
                            "exact_policy_match", "rebind_required", "rebind_allowed",
                            "rebind_arguments", "observed_at_ns", "snapshot_only")
                    return {**{key: status[key] for key in keys if key in status},
                            "capsule_id": capsule_id, "management_projection": True,
                            "blocker_count": len(status.get("blockers", ())),
                            "content_included": False}
                return fabric.capsule_routing_policy_status(capsule_id=capsule_id,
                                                            should_yield=_request_stop(context))
            if action == "saved_chat_activity":
                _fields(payload, {"action", "capsule_id", "request_id", "after_sequence"})
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(
                    principal_id=context.principal.principal_id,
                    capsule_id=capsule_id, permission="read_content",
                )
                return fabric.saved_chat_activity(
                    capsule_id=capsule_id,
                    request_id=_text(payload.get("request_id"), "request_id"),
                    after_sequence=_integer(payload.get("after_sequence", 0), "after_sequence", minimum=0, maximum=2**53 - 1),
                )
            if action in {"chat_activity", "chat_work_activity"}:
                _fields(payload, {"action", "capsule_id"})
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(
                    principal_id=context.principal.principal_id,
                    capsule_id=capsule_id,
                    permission="read_content",
                )
                result = fabric.chat_activity(capsule_id=capsule_id)
                if action == "chat_work_activity":
                    from .workflow_activity import read_workflow_activity
                    result = {**result, "schema_version": 2,
                              "delegated_work": read_workflow_activity(workflow_runtime, capsule_id)}
                    setup = fabric.chat_setup_message(fabric._chat_capsule(capsule_id))
                    if setup:
                        result["chat_setup_message"] = setup
                    if capsule_id == fabric.master_capsule_id:
                        eligible = fabric.first_chat_available()
                        if eligible is not None:
                            result["first_chat_available"] = eligible
                return result
            if action == "transcript":
                _fields(
                    payload,
                    {
                        "action",
                        "capsule_id",
                        "limit",
                        "before_sequence",
                        "after_sequence",
                        "view",
                    },
                )
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(
                    principal_id=context.principal.principal_id,
                    capsule_id=capsule_id,
                    permission="read_content",
                )
                before_sequence = payload.get("before_sequence")
                after_sequence = payload.get("after_sequence")
                return fabric.transcript(
                    capsule_id=capsule_id,
                    view=_text(payload.get("view", "full"), "view"),
                    model_page=context.tool_result_bytes is not None or context.principal.principal_id.startswith("capsule/"),
                    limit=_integer(
                        payload.get("limit", 50),
                        "limit",
                        minimum=1,
                        maximum=100,
                    ),
                    before_sequence=(
                        None
                        if before_sequence is None
                        else _integer(
                            before_sequence,
                            "before_sequence",
                            minimum=1,
                            maximum=2**63 - 1,
                        )
                    ),
                    after_sequence=(
                        None
                        if after_sequence is None
                        else _integer(
                            after_sequence,
                            "after_sequence",
                            minimum=0,
                            maximum=2**63 - 1,
                        )
                    ),
                )
            if action == "examples":
                # Agents ask here first. An answer costs less than a refusal and a second call.
                from .api_contracts import load_api_examples
                _fields(payload, {"action", "capability_id", "example_id", "example_action"})
                wanted = payload.get("capability_id") or "orchestrators.manage"
                named, verb = payload.get("example_id"), payload.get("example_action")
                rows = [item for item in load_api_examples()["examples"] if item["capability_id"] == wanted
                        and named in (None, item["id"])
                        and verb in (None, item["payload"].get("action", item["query"].get("action")))]
                return {"examples": rows[:8], "example_count": len(rows)}
            raise ValueError(
                'Orchestrator read action is unsupported. Use {"action":"capabilities"} to discover supported read actions, or {"action":"examples"} for worked requests; do not guess actions from other services.'
            )
        except BaseException as exc:
            raise _translate(exc, "orchestrators.read", asked=payload) from None

    def plan(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """Expose no-effect operation planning separately from graph mutation."""

        try:
            action = _text(payload.get("action", "capabilities"), "action", maximum=32)
            if action == "capabilities":
                _fields(payload, {"action"})
                return {
                    "actions": ["allocation_preview", "capabilities"],
                    "preview_only": True,
                    "operation_created": False,
                    "lease_admitted": False,
                    "model_execution_performed": False,
                    "same_projection_as_create_operation": True,
                }
            if action == "allocation_preview":
                _fields(
                    payload,
                    {
                        "action",
                        "preview_id",
                        "owner_capsule_id",
                        "workloads",
                        "max_workers",
                    },
                )
                owner_capsule_id = _text(
                    payload.get("owner_capsule_id"), "owner_capsule_id"
                )
                fabric.require_capsule_permission(
                    principal_id=context.principal.principal_id,
                    capsule_id=owner_capsule_id,
                    permission="receive_summary",
                )
                workload_rows = _array(
                    payload.get("workloads"), "workloads", maximum=64
                )
                if any(not isinstance(item, Mapping) for item in workload_rows):
                    raise ValueError("workloads must contain objects")
                return fabric.preview_operation_allocation(
                    preview_id=_text(payload.get("preview_id"), "preview_id"),
                    owner_capsule_id=owner_capsule_id,
                    workloads=workload_rows,
                    max_workers=_integer(
                        payload.get("max_workers", 4),
                        "max_workers",
                        minimum=1,
                        maximum=16,
                    ),
                )
            raise ValueError(
                'Orchestrator planning action is unsupported. Use {"action":"capabilities"} to discover supported preview actions. Planning previews do not create workflows.'
            )
        except BaseException as exc:
            raise _translate(exc, "orchestrators.plan") from None

    def manage(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action"), "action", maximum=32)
            if isinstance(payload.get("command_id"), str) and payload["command_id"].startswith("host.standing."):
                raise PermissionError("command_id uses a reserved host prefix")
            if action in _PERSON_ONLY_MANAGEMENT_ACTIONS and not _person_call(context):
                # LRN1a-r2: refuse before the shared authority check takes any graph snapshot.
                raise PermissionError("Sending a skill candidate to qualification is the person's action")
            fabric.require_orchestrator_management_authority(
                principal_id=context.principal.principal_id,
                action=action,
                payload=payload,
            )
            if action in PACK_MANAGEMENT_FIELDS:
                principal = context.principal
                person = (_person_call(context) and principal.authenticated and not principal.remote
                          and (principal.principal_id == "user" or principal.principal_id.startswith("first-party-ui:")))
                return manage_role_packs(role_packs_host, fabric, agent_profiles, context, payload, is_person=person)
            if action in ECOSYSTEM_PACK_MANAGEMENT_FIELDS:
                principal = context.principal
                person = (_person_call(context) and principal.authenticated and not principal.remote
                          and (principal.principal_id == "user" or principal.principal_id.startswith("first-party-ui:")))
                return manage_ecosystem_packs(fabric, context, payload, is_person=person)
            if action in _CANDIDATE_DISPOSAL_ACTIONS:
                from .skill_candidate_inventory import archive_candidate, delete_candidate
                # parity-1: the person (as before), or a model's own effect call the executor approved. Any other
                # model execution or coordination call is refused, as before this change.
                if not approved_model_call(context) and (context.coordination_action is not None
                                                         or context.operation_id is not None):
                    raise PermissionError("Archiving or deleting a skill candidate is the person's action in the Skills "
                                          "view, or a model's own approved effect call; agents cannot dispose "
                                          "candidates otherwise.")
                _fields(payload, {"action", "capsule_id", "package_id", "expected_package_sha256"})
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=capsule_id, permission="publish_content")
                disposition = delete_candidate if action == "delete_skill_candidate" else archive_candidate
                return disposition(fabric.skill_packages, capsule_id,
                    package_id=payload.get("package_id"), expected_package_sha256=payload.get("expected_package_sha256"))
            if action == "propose_skill_candidate":
                from .skill_candidate_qualification import exact_request, propose_candidate
                # LRN1a: the person's Send to qualification in the Skills view; never a model or coordination call.
                if not _person_call(context):
                    raise PermissionError("Sending a skill candidate to qualification is the person's action")
                exact_request(payload)  # LRN1a-r1: exactly four fields; a stray `limit` is refused too.
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=capsule_id, permission="publish_content")
                return propose_candidate(fabric.skill_packages, capsule_id, package_id=payload.get("package_id"),
                                         expected_package_sha256=payload.get("expected_package_sha256"))
            if action == "admit_failure_case":
                # LRN1b-list: the person's own admission of a blocked workflow; never a model's or agent's.
                if not _person_call(context):
                    raise PermissionError("Admitting a failure case is the person's action")
                _only_known_keys(payload, _FAILURE_ADMIT_FIELDS)
                return _admit_failure_case(workflow_controller, _failure_curriculum(fabric.skill_packages),
                    principal_id=context.principal.principal_id,
                    capsule_id=_text(payload.get("capsule_id"), "capsule_id"),
                    workflow_id=_text(payload.get("workflow_id"), "workflow_id"),
                    expected_revision=payload.get("expected_revision"), split=payload.get("split"))
            if action == "evaluate_skill_candidate":
                from .skill_review_binding import is_independent_reviewer_id, request_nominee
                from .skill_suite_runs import EVALUATE_FIELDS as suite_fields, evaluate_candidate, validate_request
                # C1b: the person's own paired suite run on one exact model route; never a model's or agent's.
                # It saves results as evidence only and never qualifies, activates or publishes the candidate.
                if not _person_call(context):
                    raise PermissionError("Evaluating a skill candidate is the person's action")
                _only_known_keys(payload, suite_fields)
                suite_request = validate_request(payload)  # every ID and the route, by pattern, before any disk read
                # C5: the person nominates an independent reviewer capsule; a sign-in that cannot review must.
                nominee = request_nominee(payload)
                if nominee is None and not is_independent_reviewer_id(context.principal.principal_id):
                    raise PermissionError("Evaluating from this sign-in needs reviewer_capsule_id: the independent "
                                          "reviewer capsule that will sign the gate review")
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=suite_request["capsule_id"], permission="publish_content")
                return evaluate_candidate(fabric.skill_packages, fabric.model_route_execution_resolver,
                                          reviewer_id=context.principal.principal_id,
                                          reviewer_capsule_id=nominee,
                                          cancellation=getattr(context, "effective_cancellation", None),
                                          **suite_request)
            if action == "qualify_skill_candidate":
                from .skill_qualification import (QUALIFY_REVIEW_FIELDS as QUALIFY_FIELDS, qualify_candidate,
                                                  validate_qualify_request)
                from .skill_review_binding import read_saved_review, request_review_ref
                # C2: the person's own gate review of one saved suite run; never a model's or agent's. A passing
                # run qualifies the shadow candidate; it never starts a canary, activates or publishes it.
                if not _person_call(context):
                    raise PermissionError("Qualifying a skill candidate is the person's action")
                _only_known_keys(payload, QUALIFY_FIELDS)
                qualify_request = validate_qualify_request(payload)  # every ID and array, before any disk read
                # C5: the gate's reviewer capsule signs; the person binds its host-recorded workflow review.
                saved_review = request_review_ref(payload) or (None, None)
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=qualify_request["capsule_id"],
                                                  permission="publish_content")
                return qualify_candidate(
                    fabric.skill_packages, reviewer_id=context.principal.principal_id,
                    review_operation_id=saved_review[0], review_workload_id=saved_review[1],
                    review_reader=lambda *ref: read_saved_review(fabric, context.principal.principal_id, *ref),
                    **qualify_request)
            if action == "begin_skill_canary":
                from .skill_qualification import CANARY_FIELDS, begin_canary, validate_canary_request
                # C2: the person starts a qualified candidate's canary for exact assignments; never a model's or
                # agent's. It never activates or publishes the candidate.
                if not _person_call(context):
                    raise PermissionError("Starting a skill canary is the person's action")
                _only_known_keys(payload, CANARY_FIELDS)
                canary_request = validate_canary_request(payload)  # every ID and array, before any disk read
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=canary_request["capsule_id"],
                                                  permission="publish_content")
                return begin_canary(fabric.skill_packages, **canary_request)
            if action == "record_skill_canary_result":
                from .skill_activation import (CANARY_RESULT_FIELDS, record_canary_result,
                                               validate_canary_result_request)
                # C3: the person reports one canary assignment's result; never a model's or agent's. A failing
                # result rejects the candidate. It never activates or publishes it.
                if not _person_call(context):
                    raise PermissionError("Recording a skill canary result is the person's action")
                _only_known_keys(payload, CANARY_RESULT_FIELDS)
                result_request = validate_canary_result_request(payload)  # every field, before any disk read
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=result_request["capsule_id"],
                                                  permission="publish_content")
                return record_canary_result(fabric.skill_packages, **result_request)
            if action == "activate_skill":
                from .skill_activation import ACTIVATE_FIELDS, activate_skill, validate_activate_request
                # C3: the person activates a canary whose every assignment passed; never a model's or agent's.
                # It never publishes the skill.
                if not _person_call(context):
                    raise PermissionError("Activating a skill is the person's action")
                _only_known_keys(payload, ACTIVATE_FIELDS)
                activate_request = validate_activate_request(payload)  # both IDs, before any disk read
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=activate_request["capsule_id"],
                                                  permission="publish_content")
                return activate_skill(fabric.skill_packages, **activate_request)
            if action == "publish_active_skill":
                from .skill_activation import (PUBLISH_REVIEW_FIELDS as PUBLISH_FIELDS, publish_active_skill,
                                               validate_publish_request)
                from .skill_review_binding import read_saved_review, request_review_ref
                # C3: the person publishes an active skill; never a model or an agent. C5: the reviewer is the
                # gate's reviewer capsule through its host-recorded review.
                if not _person_call(context):
                    raise PermissionError("Publishing a skill is the person's action")
                _only_known_keys(payload, PUBLISH_FIELDS)
                publish_request = validate_publish_request(payload)  # every ID and array, before any disk read
                saved_review = request_review_ref(payload) or (None, None)
                fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                  capsule_id=publish_request["capsule_id"],
                                                  permission="publish_content")
                return publish_active_skill(
                    fabric.skill_packages, reviewer_id=context.principal.principal_id,
                    review_operation_id=saved_review[0], review_workload_id=saved_review[1],
                    review_reader=lambda *ref: read_saved_review(fabric, context.principal.principal_id, *ref),
                    **publish_request)
            if action == "capture_skill_candidate":
                from .skill_learning_policy import has_explicit_policy, load_policy
                from .skill_value_check import evaluate_skill_value
                from .workflow_skill_candidates import capture_candidate
                if context.coordination_action is not None:
                    raise PermissionError("Saving a skill candidate requires exact effect approval")
                _fields(payload, {"action", "capsule_id", "workflow_id", "expected_revision", "workload_id",
                                  "expected_output_sha256", "name", "description", "procedure"})
                def check_candidate():
                    if context.cancelled() or context.deadline_expired():
                        raise ApplicationServiceError("orchestrators.cancelled", "Skill capture cancelled or deadline expired", status=409)
                vc = None
                if fabric.skill_packages is not None:
                    policy = load_policy(fabric.skill_packages.root)
                    explicit_policy = has_explicit_policy(fabric.skill_packages.root)
                    vc = evaluate_skill_value(
                        fabric.skill_packages,
                        name=payload.get("name"),
                        description=payload.get("description"),
                        procedure=payload.get("procedure"),
                        policy_mode=policy["mode"],
                        allow_existing_name_replay=_person_call(context),
                    )
                    if vc["verdict"] == "reject":
                        raise ValueError(vc["warning_text"])
                    if explicit_policy and not _person_call(context):
                        if policy["mode"] == "strict_ui":
                            raise PermissionError(
                                "Skill learning policy is strict_ui; only the person in the UI may capture a formal skill"
                            )
                        if policy["mode"] == "ask_card" and not approved_model_call(context):
                            return {
                                "schema_version": 1,
                                "status": "approval_card_required",
                                "skill_name": payload.get("name"),
                                "activation_performed": False,
                                "qualification_performed": False,
                                "value_check": vc,
                                "warning_text": vc["warning_text"],
                                "mandatory_user_warning": True,
                                "next_step": "Review the Skill Value Check warning and approve the card to save this inert candidate.",
                            }
                return capture_candidate(workflow_controller, packages=fabric.skill_packages,
                    principal_id=context.principal.principal_id,
                    capsule_id=_text(payload.get("capsule_id"), "capsule_id"),
                    workflow_id=_text(payload.get("workflow_id"), "workflow_id"),
                    expected_revision=payload.get("expected_revision"),
                    workload_id=_text(payload.get("workload_id"), "workload_id"),
                    expected_output_sha256=payload.get("expected_output_sha256"),
                    name=payload.get("name"), description=payload.get("description"),
                    procedure=payload.get("procedure"), check=check_candidate, task_grant=context.task_grant,
                    value_check=vc)
            if action == "get_skill_learning_policy":
                from .skill_learning_policy import load_policy
                _fields(payload, {"action"})
                if fabric.skill_packages is None:
                    raise ValueError("Skill candidate storage is unavailable")
                return load_policy(fabric.skill_packages.root)
            if action == "set_skill_learning_policy":
                from .skill_learning_policy import save_policy
                if not _person_call(context):
                    raise PermissionError("Changing skill learning policy is the person's action")
                _fields(payload, {"action", "mode", "auto_trigger_enabled", "daily_cap"})
                if fabric.skill_packages is None:
                    raise ValueError("Skill candidate storage is unavailable")
                updates = {k: v for k, v in payload.items() if k != "action"}
                return save_policy(fabric.skill_packages.root, **updates)
            if action == "promote_skill_candidate":
                from .skill_promotion import promote_from_source
                if context.coordination_action is not None:
                    raise PermissionError("Promoting a skill candidate requires exact effect approval")
                _fields(
                    payload,
                    {
                        "action",
                        "capsule_id",
                        "source_kind",
                        "source_ref",
                        "source_text",
                        "expected_sha256",
                        "name",
                        "description",
                        "procedure",
                    },
                )
                if fabric.skill_packages is None:
                    raise ValueError("Skill candidate storage is unavailable")
                target_capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                fabric.require_capsule_permission(
                    principal_id=context.principal.principal_id,
                    capsule_id=target_capsule_id,
                    permission="publish_content",
                )
                source_text = payload.get("source_text")
                if not isinstance(source_text, str):
                    raise ValueError("source_text must be UTF-8 text")
                return promote_from_source(
                    fabric.skill_packages,
                    policy_root=fabric.skill_packages.root,
                    principal_id=context.principal.principal_id,
                    owner_capsule_id=target_capsule_id,
                    source_kind=_text(payload.get("source_kind"), "source_kind", maximum=32),
                    source_ref=_text(payload.get("source_ref"), "source_ref", maximum=256),
                    source_bytes=source_text.encode("utf-8"),
                    expected_sha256=_text(payload.get("expected_sha256"), "expected_sha256", maximum=64),
                    name=payload.get("name"),
                    description=payload.get("description"),
                    procedure=payload.get("procedure"),
                    is_person=_person_call(context),
                    approved_card=approved_model_call(context),
                )
            if action == "profiles_save":
                _fields(payload, {"action", "profiles", "default_profile_id", "expected_revision", "command_id", "preserve_existing"})
                if context.coordination_action is not None:
                    raise PermissionError("Saving profiles requires explicit effect authority")
                # parity-1: removing profiles (preserve_existing false) is the person's, or a model's own approved
                # effect call; any other model execution keeps every saved profile.
                if (payload.get('preserve_existing', False) is not True and not approved_model_call(context)
                        and (context.operation_id is not None or context.mediated_workload_id is not None)):
                    raise PermissionError("Removing agent profiles is the person's action, or a model's own approved "
                                          "effect call")
                try:
                    return agent_profiles.save(context.principal.principal_id,
                        profiles=payload.get("profiles"), default_profile_id=payload.get("default_profile_id"),
                        expected_revision=payload.get("expected_revision"), command_id=payload.get("command_id"),
                        preserve_existing=_boolean(payload.get('preserve_existing',False),'preserve_existing'))
                except JobDocumentConflict:
                    raise ApplicationServiceError("orchestrators.profile_conflict", "Profiles changed; refresh before saving", status=409) from None
            if action == "memory_cleanup_configure":
                from .memory_maintenance import save_policy
                if context.coordination_action is not None:
                    raise PermissionError("Automatic cleanup requires effect approval, not coordination authority")
                _fields(payload, {"action", "capsule_id", "policy", "expected_revision", "command_id"})
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                return save_policy(store=fabric.memory, capsule_id=capsule_id, policy=_json_value(payload.get("policy")),
                    expected_revision=payload.get("expected_revision"), command_id=payload.get("command_id"),
                    actor=context.principal.principal_id, check=lambda: memory_access(context, capsule_id, write=True))
            if action == "memory_cleanup":
                from .memory_cleanup import cleanup_archive
                if context.coordination_action is not None:
                    raise PermissionError("Memory writes require effect approval, not coordination authority")
                _fields(payload, {"action", "capsule_id", "policy", "selections", "command_id"})
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                return cleanup_archive(store=fabric.memory, capsule_id=capsule_id,
                    policy=_json_value(payload.get("policy")), selections=_json_value(payload.get("selections")),
                    command_id=payload.get("command_id"), actor=context.principal.principal_id,
                    check=lambda: memory_access(context, capsule_id, write=True))
            if action == "memory_archive":
                if context.coordination_action is not None:
                    raise PermissionError("Memory writes require effect approval, not coordination authority")
                _fields(payload, {"action", "capsule_id", "memory_id", "expected_revision", "command_id"})
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                return fabric.memory.archive(capsule_id=capsule_id,
                    memory_id=payload.get("memory_id"), expected_revision=payload.get("expected_revision"),
                    command_id=payload.get("command_id"), actor=context.principal.principal_id,
                    check=lambda: memory_access(context, capsule_id, write=True))
            if action == "memory_clone_capsule":
                if context.coordination_action is not None:
                    raise PermissionError("Memory clone requires effect approval, not coordination authority")
                _fields(payload, {"action", "source_capsule_id", "target_capsule_id", "include_archived"})
                src_cid = _text(payload.get("source_capsule_id"), "source_capsule_id")
                dst_cid = _text(payload.get("target_capsule_id"), "target_capsule_id")
                memory_access(context, src_cid)
                memory_access(context, dst_cid, write=True)
                def clone_source_access(block_owner_id):
                    memory_access(context, block_owner_id)
                inc_arch = payload.get("include_archived", False)
                if type(inc_arch) is not bool:
                    raise ValueError("include_archived must be boolean")
                return fabric.memory.clone_capsule_db(
                    src_cid, dst_cid,
                    actor=context.principal.principal_id,
                    include_archived=inc_arch,
                    check=lambda: memory_access(context, dst_cid, write=True),
                    check_source=clone_source_access,
                )
            if action == "shared_lessons_publish":
                if context.coordination_action is not None:
                    raise PermissionError("Shared lesson publishing requires effect approval")
                _fields(payload, {
                    "action", "lesson_id", "role_id", "topic", "category", "title", "summary",
                    "lesson", "tags", "source_capsule_id", "source_orq_id", "scope", "archived",
                })
                is_user_caller = (
                    context.principal.principal_id == "user"
                    or context.principal.principal_id.startswith("first-party-ui:")
                )
                arch_val = payload.get("archived", False)
                if type(arch_val) is not bool:
                    raise ValueError("archived must be boolean")
                return fabric.shared_lessons.publish(
                    lesson_id=payload.get("lesson_id"),
                    role_id=_text(payload.get("role_id"), "role_id"),
                    topic=_text(payload.get("topic"), "topic"),
                    category=payload.get("category", "pattern"),
                    title=_text(payload.get("title"), "title"),
                    summary=_text(payload.get("summary"), "summary", maximum=1024),
                    lesson=_text(payload.get("lesson"), "lesson", maximum=16 * 1024),
                    tags=payload.get("tags", ()),
                    source_capsule_id=_text(payload.get("source_capsule_id"), "source_capsule_id"),
                    source_orq_id=_text(payload.get("source_orq_id", "rocko"), "source_orq_id"),
                    scope=payload.get("scope", "global"),
                    archived=arch_val,
                    enforce_policy=True,
                    caller_is_user=is_user_caller,
                )
            if action == "shared_lessons_mark_helpful":
                _fields(payload, {"action", "lesson_id", "delta"})
                return fabric.shared_lessons.mark_helpful(
                    _text(payload.get("lesson_id"), "lesson_id"),
                    delta=_integer(payload.get("delta", 1), "delta", minimum=-1, maximum=1),
                )
            if action == "shared_lessons_policy_save":
                _fields(payload, {"action", "policy", "expected_revision"})
                if not isinstance(payload.get("policy"), Mapping):
                    raise ValueError("policy must be an object")
                exp_rev = payload.get("expected_revision")
                if exp_rev is not None:
                    exp_rev = _integer(exp_rev, "expected_revision", minimum=0, maximum=1_000_000)
                return fabric.shared_lessons.save_policy(
                    dict(payload["policy"]),
                    actor=context.principal.principal_id,
                    expected_revision=exp_rev,
                )
            if action == "memory_save":
                if context.coordination_action is not None:
                    raise PermissionError("Memory writes require effect approval, not coordination authority")
                _fields(payload, {"action", "capsule_id", "memory_id", "expected_revision", "kind",
                                  "title", "content", "tags", "source", "outcome", "archived", "command_id", "attributes", "episode"})
                if "attributes" in payload and not isinstance(payload["attributes"], Mapping):
                    raise ValueError("Memory attributes must be an object")
                if "episode" in payload and not isinstance(payload["episode"], Mapping):
                    raise ValueError("Episode metadata must be an object")
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                def source_access(source_id):
                    memory_access(context, source_id)
                    fabric.require_capsule_permission(principal_id=f"capsule/{capsule_id}",
                        capsule_id=source_id, permission="read_content")
                from .auto_lesson_learning import AUTO_LESSON_TAG, auto_lesson_attributes, enforce_auto_lesson_cap
                attributes = _json_value(payload["attributes"]) if "attributes" in payload else None
                tags = payload.get("tags", ())
                if isinstance(tags, (list, tuple)) and AUTO_LESSON_TAG in tags and not payload.get("archived", False):
                    # Wave 15: a voluntary auto-lesson always expires and stays inside its per-agent budget.
                    attributes = auto_lesson_attributes(fabric.memory, capsule_id=capsule_id,
                        memory_id=payload.get("memory_id"), attributes=attributes,
                        check=lambda: memory_access(context, capsule_id, write=True))
                    enforce_auto_lesson_cap(fabric.memory, capsule_id=capsule_id, now_ms=time.time_ns() // 1_000_000,
                        actor=context.principal.principal_id, check=lambda: memory_access(context, capsule_id, write=True),
                        exclude_memory_id=payload.get("memory_id"))
                return fabric.memory.save(capsule_id=capsule_id,
                    memory_id=payload.get("memory_id"), expected_revision=payload.get("expected_revision"),
                    kind=payload.get("kind", "note"), title=payload.get("title"), content=payload.get("content"),
                    tags=tags, source=payload.get("source"),
                    outcome=payload.get("outcome", "unknown"), archived=payload.get("archived", False),
                    command_id=payload.get("command_id"), actor=context.principal.principal_id,
                    attributes=attributes,
                    episode=_json_value(payload["episode"]) if "episode" in payload else None,
                    can_unlock=(context.principal.principal_id == "user"
                                or context.principal.principal_id.startswith("first-party-ui:")),
                    check=lambda: memory_access(context, capsule_id, write=True),
                    check_source=source_access)
            if context.coordination_action is not None:
                if context.coordination_action != action:
                    raise PermissionError("coordination action differs from its host binding")
                caller = context.principal.principal_id.removeprefix("capsule/")
                origin = resolve_workflow_continuation(
                    workflow_runtime, context, owner_capsule_id=caller,
                    command_id=str(payload.get("command_id", payload.get("run_id", ""))),
                )
                source = (origin["origin"] if "origin" in origin
                          else workflow_runtime.delivery.journal.root(origin["root_id"])["origin"])
                if action in {"run_workflow", "control_workflow"}:
                    target = workflow_controller._journal(payload.get("workflow_id")).snapshot()["config"]
                    root = workflow_runtime.delivery.journal.validate_workflow(target)
                    expected_root = (origin.get("root_id") or
                                     workflow_runtime.delivery.journal.root_id(origin["origin"]))
                    if root["root_id"] != expected_root:
                        from .task_new_projects import continues_own_work
                        if source.get("kind") == "mailbox_wake" or not continues_own_work(fabric, caller, target, source, root):
                            raise PermissionError(
                                "This workflow belongs to an earlier task; exact approval is required. "
                                "Use application.orchestrators.manage with payload containing "
                                "the same action, workflow_id and run_id (or control and command_id). "
                                "That existing effect tool presents the exact request for approval. "
                                "Keep the original IDs: changing them does not grant authority. "
                                "No workflow run or control was performed."
                            )
                if source.get("kind") == "mailbox_wake":
                    if getattr(fabric, "task_execution_authority", None) is None:
                        raise PermissionError("Standing autonomous grant authority is unavailable")
                    fabric.task_execution_authority.standing.authorize_coordination(
                        context=context,
                        action=action,
                        payload=payload,
                        origin=source,
                    )
            if action == 'authorize_workflow_builds':
                _fields(payload, {'action', 'workflow_id', 'isolated_builds'})
                require_workflow_admission(context)
                workflow_id = _text(payload.get('workflow_id'), 'workflow_id', maximum=128)
                # parity-1: a model may ask for the page's Allow builds through the effect tool; its approval is
                # the same as the tool's other effects. Any other caller is still the local person only.
                model_call = approved_model_call(context)
                if model_call and context.task_grant is not None:
                    # parity-1 (review 4): the grant is recorded as the person's, so only the person's own card may
                    # approve it. An approval made by a host rule (a task grant: Full auto, never asks) carries
                    # task_grant here; the person's card does not (mediated_tool_execution.py run_approval).
                    raise PermissionError("Allowing builds needs your own approval: approve this request's card "
                                          "yourself, or use Allow builds in the Process view. No build permission "
                                          "was granted.")
                if not model_call:
                    fabric.task_build_authority._local_user(context.principal)
                    if context.operation_id is not None or context.mediated_workload_id is not None:
                        raise PermissionError('model execution cannot grant manual workflow build permission')
                require_workflow_read(context, workflow_id)
                grant = fabric.task_build_authority.grant_workflow(context.principal,
                    workflow_id=workflow_id, options=payload.get('isolated_builds'), approved_model_call=model_call)
                return {'workflow_id': workflow_id, 'grant': grant,
                        'build_authorization': fabric.task_build_authority.workflow_status(workflow_id)}
            if action == "recover_workflow":
                _fields(payload, {"action", "workflow_id"})
                require_workflow_admission(context)
                workflow_id = _text(payload.get("workflow_id"), "workflow_id", maximum=128)
                require_workflow_read(context, workflow_id)
                workflow_runtime.recover_cleanup(workflow_id,
                    admission_check=lambda: require_workflow_admission(context))
                if workflow_runtime.snapshot()["state"] == "stopped":
                    workflow_runtime.start()
                elif callable(restart := getattr(workflow_runtime, "restart_if_halted", None)):
                    restart()  # S1-P2-1: a dispatcher that halted itself restarts; a latched cleanup does not.
                return workflow_response(workflow_id, workflow_controller.read(workflow_id),
                                         workflow_runtime.snapshot(), context.principal.principal_id,
                                         context=context)
            if action in {"create_workflow", "run_workflow", "control_workflow"}:
                require_workflow_admission(context)
                if action == "create_workflow":
                    creation_request = decode_orchestrator_creation_envelope(payload)
                    workflow_id = creation_request["workflow_id"]
                    owner = creation_request["owner_capsule_id"]
                    fabric.require_capsule_permission(
                        principal_id=context.principal.principal_id,
                        capsule_id=owner,
                        permission="read_content",
                    )
                    workloads = creation_request["workloads"]
                    policy = creation_request["policy"]
                    command_id = creation_request["command_id"]
                    revision_source = None
                    if 'revision_source' in payload:
                        from .workflow_revisions import validate_revision_source
                        revision_source = validate_revision_source(_json_value(payload['revision_source']))
                        require_workflow_read(context, revision_source['workflow_id'])
                    require_workflow_admission(context)
                    notify_owner = _boolean(
                        payload.get("notify_owner"), "notify_owner",
                        default=context.principal.principal_id.startswith("capsule/"),
                    )
                    continuation = (resolve_workflow_continuation(
                        workflow_runtime, context, owner_capsule_id=owner, command_id=command_id,
                        attach_workload=True, manual_workflow_id=workflow_id,
                    ) if notify_owner else None)
                    # Source309a: keyed on the caller being a mediated model workload, not on the tool's shape.
                    if (context.mediated_workload_id is not None and not notify_owner
                            and context.principal.principal_id.startswith("capsule/")):
                        raise PermissionError("model workflows must retain their task continuation lineage")
                    # Source309a (auditor item 1 part A): a new workflow from a chat turn the host began for a
                    # finished workflow's result is follow-up work. The continuation says so: a root, and no parent
                    # round (a workflow's own rounds attach as children and are the asked work). start_change's
                    # workflow step and a direct create_workflow both pass here, so they share the one rule.
                    reason = payload.get('reason')
                    if reason is not None and not isinstance(reason, str):
                        raise ValueError('reason must be text that says why')
                    follow_up_turn = (continuation is not None and 'root_id' in continuation
                                      and 'parent' not in continuation
                                      and context.principal.principal_id.startswith('capsule/'))
                    follow_up_reason = follow_up_suggestion = None
                    # Source311a: the brief the lead gives as it starts work, saved on the request's root below.
                    brief_text = payload.get('brief')
                    if brief_text is not None:
                        from .task_brief import clean_brief
                        brief_text = clean_brief(brief_text)
                        if brief_text is None:
                            raise ValueError('brief must say something in words')
                    # Only the call that makes the workflow sets the brief: a replay of the same create (or of
                    # start_change, which ends here) must not undo steering that came after it.
                    brief_made_here = workflow_controller._journal(workflow_id)._read() is None
                    if follow_up_turn and workflow_controller._journal(workflow_id)._read() is None:
                        from .task_execution_authorization import admit_follow_up
                        # A typed tool from an older catalog has no reason field; a free-form payload always can.
                        offered = context.tool_argument_names is None or 'reason' in context.tool_argument_names
                        from .task_execution_authorization import FollowUpsOff
                        try:
                            follow_up_reason = admit_follow_up(
                                fabric, reason, reason_offered=offered,  # Source311a: none while wrapping up.
                                root=workflow_runtime.delivery.journal.root(continuation['root_id']))
                        except FollowUpsOff:
                            # Source309b: nothing is made; the call is saved for the person's one press.
                            saved = suggestions.suggest(
                                context.operation_id, context.mediated_workload_id, root_id=continuation['root_id'],
                                tool_id=CREATE_WORKFLOW, reason=reason,
                                # The lead's own arguments: the host's projection adds fields a typed tool
                                # never takes (the owner), and those must not come back as arguments.
                                arguments={key: value for key, value in payload.items() if key != 'action'
                                           and (context.tool_argument_names is None
                                                or key in context.tool_argument_names)})
                            if saved is None:
                                raise
                            return saved
                    elif (reason is not None and continuation is not None and 'origin' in continuation
                          and context.mediated_workload_id is not None
                          and workflow_controller._journal(workflow_id)._read() is None):
                        # Source309b: start_suggested is running the saved call right now, so this create is that
                        # call (or its own step) and its workflow carries the suggestion's reason. Any other create
                        # in the press's turn is the person's own request, with no label.
                        from .start_change import clean_reason
                        running = suggestions.in_progress(context.operation_id, context.mediated_workload_id)
                        if running is not None and running['reason'] == clean_reason(reason):
                            follow_up_reason, follow_up_suggestion = running['reason'], running['suggestion_id']
                    campaign = _json_value(payload['campaign']) if 'campaign' in payload else None
                    if 'campaign' in payload and not isinstance(campaign, dict):
                        raise ValueError('campaign must be an object')
                    # A local operator continuing a campaign retains its existing
                    # task origin. Models must prove that origin through their
                    # live execution lineage above; never adopt one by ID alone.
                    if campaign and campaign.get('expected_version', 0) > 0:
                        state = workflow_controller.campaigns.read(campaign.get('campaign_id'))
                        require_workflow_read(context, state['current_workflow_id'])
                        if (continuation is not None and not context.principal.principal_id.startswith('capsule/')
                                and 'origin' in continuation):
                            previous = workflow_controller._journal(state['current_workflow_id']).snapshot()['config']
                            delivery = previous.get('completion_delivery')
                            if delivery is not None:
                                continuation = {'root_id': workflow_runtime.delivery.journal.validate_workflow(previous)['root_id']}
                    workflow = workflow_controller.create(
                        workflow_id=workflow_id, owner_capsule_id=owner,
                        workloads=workloads, policy=policy, command_id=command_id,
                        _continuation=continuation,
                        repeat=_json_value(payload["repeat"]) if "repeat" in payload else None,
                        revision_source=revision_source, campaign=campaign,
                        project_evidence=_project_selection(payload), _project_evidence_context=context,
                        _follow_up_reason=follow_up_reason, _follow_up_suggestion=follow_up_suggestion,
                    )
                    response = {
                        "workflow": workflow,
                        "completion": None,
                        "dispatch": {"state": "prepared", "active": False},
                    }
                    if brief_text is not None and brief_made_here:  # Source311a
                        from .task_brief import NOT_THE_LEAD, change, may_change, of_root, root_of_workflow
                        brief_root = root_of_workflow(fabric, workflow_id)
                        if brief_root is not None and may_change(brief_root, context.principal.principal_id):
                            brief_root = change(workflow_runtime.delivery.journal, brief_root['root_id'],
                                                text=brief_text, by=context.principal.principal_id)
                            response['brief'] = of_root(fabric, brief_root)
                        else:
                            response['brief_ignored'] = NOT_THE_LEAD
                    saved_follow_up = workflow_controller._journal(workflow_id).snapshot()["config"].get("follow_up")
                    if saved_follow_up is not None:
                        response["follow_up"] = dict(saved_follow_up)  # The chat row shows "Follow-up: <reason>".
                    elif reason is not None:
                        from .task_execution_authorization import REASON_IGNORED
                        response["reason_ignored"] = REASON_IGNORED
                    if context.coordination_action == "create_workflow":
                        response["next_step"] = {
                            "tool_id": "application.orchestrators.run_workflow",
                            "workflow_id": workflow_id,
                            "guidance": "When this plan is ready, use the task-scoped Run tool "
                                "with this workflow_id and a stable run_id. Reuse that run_id "
                                "after an uncertain response. Original-task ownership and limits "
                                "are still checked. Generic orchestrators.manage/run_workflow "
                                "instead requests exact approval. This hint starts no work "
                                "and grants no permission.",
                        }
                    return response
                if action == "run_workflow":
                    _fields(payload, {"action", "workflow_id", "run_id", "not_before_at_ms", "wait_for_message"})
                    if 'not_before_at_ms' in payload and payload['not_before_at_ms'] is None:
                        raise ValueError('scheduled start cannot be null; omit it to run now')
                    if 'wait_for_message' in payload and payload['wait_for_message'] is None:
                        raise ValueError('message trigger cannot be null; omit it to run without a message')
                else:
                    extras = ({'expected_version', 'decisions', 'rationale'} if payload.get('control') == 'finish_campaign'
                              else {'suggestion_decisions'} if payload.get('control') == 'decide_suggestions'
                              else {'brief', 'wrap_up'} if payload.get('control') == 'brief' else set())  # +311a
                    _fields(payload, {"action", "workflow_id", "control", "command_id"} | extras)
                workflow_id = _text(payload.get("workflow_id"), "workflow_id", maximum=128)
                require_workflow_read(context, workflow_id)
                if action == "run_workflow":
                    run_id = _text(payload.get("run_id"), "run_id", maximum=128)
                    require_workflow_admission(context)
                    workflow_runtime.nested.validate_submission(context, workflow_id)
                    out = workflow_runtime.submit(workflow_id, run_id,
                                                  not_before_at_ms=payload.get('not_before_at_ms'),
                                                  wait_for_message=payload.get('wait_for_message'))
                else:
                    control = _text(payload.get("control"), "control", maximum=32)
                    command_id = _text(payload.get("command_id"), "command_id")
                    if (control in {"pause", "resume"}
                            and "repeat_parent" in workflow_controller._journal(workflow_id).snapshot()["config"]):
                        raise ValueError("Pause or resume the series to control its repeated runs")
                    require_workflow_admission(context)
                    if control == 'finish_campaign':
                        return {'campaign': workflow_controller.campaigns.finish(
                            workflow_id=workflow_id, expected_version=payload.get('expected_version'),
                            decisions=_json_value(payload.get('decisions')), rationale=payload.get('rationale'),
                            command_id=command_id)}
                    if control == 'brief':
                        # Source311a: steering. The lead read the person's words, whatever they were, and saves
                        # what they mean: new words for the brief, and/or wrapping up. Every step that starts
                        # after this reads it.
                        from .task_brief import NOT_THE_LEAD, change, clean_brief, may_change, of_root, root_of_workflow
                        brief_root = root_of_workflow(fabric, workflow_id)
                        if brief_root is None:
                            raise ValueError('This workflow belongs to no request, so it has no brief')
                        if not may_change(brief_root, context.principal.principal_id):
                            raise PermissionError(NOT_THE_LEAD)
                        new_text, wrap_up = payload.get('brief'), payload.get('wrap_up')
                        if new_text is None and wrap_up is None:
                            raise ValueError('control brief gives brief, wrap_up or both')
                        if new_text is not None:
                            new_text = clean_brief(new_text)
                            if new_text is None:
                                raise ValueError('brief must say something in words')
                        if wrap_up is not None and type(wrap_up) is not bool:
                            raise ValueError('wrap_up must be true or false')
                        brief_root = change(workflow_runtime.delivery.journal, brief_root['root_id'],
                                            text=new_text, wrap_up=wrap_up, by=context.principal.principal_id)
                        response = workflow_response(
                            workflow_id, workflow_controller.read(workflow_id), workflow_runtime.snapshot(),
                            context.principal.principal_id, context=context)
                        response['brief'] = of_root(fabric, brief_root)
                        return response
                    if control == 'decide_suggestions':  # Source302
                        from .workflow_campaign_tools import validate_suggestion_decisions
                        public = workflow_controller.read(workflow_id)
                        if public.get('campaign'):
                            raise ValueError('A campaign decides its suggestions with finish_campaign')
                        if public['status'] not in {'accepted', 'blocked', 'cancelled'}:
                            raise ValueError('Decide suggestions after the workflow has finished')
                        # Source314a: "added" is recorded only with work that does it. Decisions already saved
                        # are only compared (a replay returns them; anything else is refused as before). No
                        # caller on an older tool schema reaches this: a turn bound before the install can't
                        # resume after it (its saved routing receipt names the older policy version).
                        saved_decisions = workflow_runtime.delivery.journal.suggestion_decisions(workflow_id)
                        decisions = validate_suggestion_decisions(
                            _json_value(payload.get('suggestion_decisions')), public.get('suggested_tasks') or [],
                            work=None if saved_decisions is not None else (
                                lambda named: _added_work(workflow_id, named)))

                        def asked(rows):
                            return [{key: item for key, item in row.items() if key != 'work_kind'} for row in rows]
                        if saved_decisions is None or asked(decisions) != asked(saved_decisions):
                            workflow_runtime.delivery.journal.decide_suggestions(
                                workflow_id, decisions, command_id=command_id)
                        out = {'workflow': public, 'runtime': workflow_runtime.snapshot()}
                    else:
                        out = workflow_runtime.control(workflow_id, control, command_id)
                return workflow_response(
                    workflow_id, out["workflow"], out["runtime"], context.principal.principal_id,
                    context=context,
                )
            if action == "capabilities":
                _fields(payload, {"action"})
                # parity-1: every action is a model's too (candidate disposal no longer the person's only).
                return {
                    "actions": _discoverable_actions(context),
                    "role_pack_action_fields": {action: sorted(fields)
                                                for action, fields in PACK_MANAGEMENT_FIELDS.items()},
                    "master_capsule_id": fabric.master_capsule_id,
                    "single_graph_authority": True,
                    "single_resource_broker": True,
                }
            if action == "archive_graph":
                _fields(payload, {"action", "max_bytes"})
                budget = _integer(payload.get("max_bytes", MAX_GRAPH_ARCHIVE_BYTES),
                                  "max_bytes", minimum=1, maximum=MAX_GRAPH_ARCHIVE_BYTES)
                # Authorization and graph data come from the same snapshot.
                # A directory grant must never become a whole-history export.
                snapshot = AgentGraphSnapshot.from_dict(fabric.snapshot(
                    view="full", principal_id=context.principal.principal_id))
                def check_active():
                    if context.cancelled():
                        raise ApplicationServiceError('capability.cancelled', 'Graph save cancelled', status=499)
                    if context.deadline_expired():
                        raise ApplicationServiceError('capability.deadline_exceeded', 'Graph save deadline expired', status=504)
                reference = AgentGraphArchive(fabric.artifact_store).save(
                    snapshot, max_bytes=budget, check_active=check_active)
                return {"archive": reference.as_dict(), "graph_id": snapshot.graph_id,
                        "revision": snapshot.revision, "graph_sha256": snapshot.sha256(),
                        "capsules": len(snapshot.capsules), "work_started": False,
                        "operational_restore_supported": False}
            if action == "context_checkpoint":
                _fields(
                    payload,
                    {
                        "action",
                        "capsule_id",
                        "checkpoint_id",
                        "trigger",
                        "summary",
                        "max_projected_bytes",
                        "observed_at_ns",
                        "command_id",
                        "retain_recent",
                    },
                )
                return fabric.create_context_checkpoint(
                    capsule_id=_text(payload.get("capsule_id"), "capsule_id"),
                    checkpoint_id=_text(payload.get("checkpoint_id"), "checkpoint_id"),
                    trigger=_text(payload.get("trigger"), "trigger", maximum=32),
                    summary=_text(payload.get("summary"), "summary", maximum=32 * 1024),
                    max_projected_bytes=_integer(
                        payload.get("max_projected_bytes", 128 * 1024),
                        "max_projected_bytes",
                        minimum=1_024,
                        maximum=256 * 1024,
                    ),
                    # Source271: None when the caller gave no time; the fabric then uses its own, and a repeat of
                    # the same command replays the stored checkpoint instead of comparing two server clocks.
                    observed_at_ns=(None if payload.get("observed_at_ns") is None else _integer(
                        payload["observed_at_ns"],
                        "observed_at_ns",
                        minimum=1,
                        maximum=2**63 - 1,
                    )),
                    command_id=_text(payload.get("command_id"), "command_id"),
                    retain_recent=_boolean(payload.get("retain_recent", True), "retain_recent"),
                )
            if action == "model_select":
                selection = decode_model_selection_request(payload)
                capsule_id = selection["capsule_id"]
                # Explicit authenticated user selection is management, without
                # a conversation publication grant. Model callers retain their
                # original content boundary: future context may leave the host.
                if context.principal.principal_id.startswith("capsule/"):
                    from .model_route_switching import may_move_team_member
                    if not may_move_team_member(fabric, context.principal.principal_id.removeprefix("capsule/"),
                                                 capsule_id, selection["model_route_ref"]):
                        fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                                          capsule_id=capsule_id, permission="publish_content")
                return fabric.select_capsule_model_route(**selection)
            if action == "routing_rebind":
                _fields(
                    payload,
                    {
                        "action",
                        "capsule_id",
                        "expected_previous_policy_sha256",
                        "observed_at_ns",
                        "command_id",
                    },
                )
                return fabric.rebind_capsule_routing_policy(
                    capsule_id=_text(payload.get("capsule_id"), "capsule_id"),
                    expected_previous_policy_sha256=_text(
                        payload.get("expected_previous_policy_sha256"),
                        "expected_previous_policy_sha256",
                        maximum=64,
                    ),
                    observed_at_ns=_integer(
                        payload.get("observed_at_ns", max(time.time_ns(), 1)),
                        "observed_at_ns",
                        minimum=1,
                        maximum=2**63 - 1,
                    ),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "reconcile":
                _fields(payload, {"action", "reason"})
                return fabric.reconcile(
                    reason=_text(payload.get("reason", "api-request"), "reason")
                )
            if action == "create":
                creation = decode_orchestrator_creation_envelope(payload)
                parent_capsule = next(
                    (item for item in fabric.agent_graph.snapshot().capsules if item.capsule_id == creation["parent_capsule_id"]),
                    None,
                )
                if parent_capsule is None:
                    raise ApplicationServiceError(
                        "orchestrators.not_found",
                        f"No agent has the ID '{creation['parent_capsule_id']}', so nothing was created. parent_capsule_id "
                        "takes an existing agent's ID, not a project ID or a new name. For a project's owner, read "
                        'orchestrators.read {"action":"project_agents","experiment_id":"<project ID>"}.',
                        status=404,
                    )
                if (
                    "capability_ids" not in payload
                    and creation.get("capsule_kind") in {"worker", "reviewer", "verifier"}
                    and capsule_has_capability(fabric, parent_capsule, "history.read")
                ):
                    creation["capability_ids"] = ("history.read",)
                model_route_ref = payload.get("model_route_ref")
                if model_route_ref is not None:
                    if not isinstance(model_route_ref, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", model_route_ref):
                        raise ApplicationServiceError(
                            "orchestrators.invalid_request",
                            "model_route_ref must be an exact configured route reference",
                            status=400,
                        )
                    if fabric.harness is None:
                        raise ApplicationServiceError(
                            "orchestrators.model_route_unavailable",
                            "Explicit model route selection requires an enabled harness",
                            status=409,
                        )
                    resolver = fabric.model_route_execution_resolver
                    if resolver is None or not callable(getattr(resolver, "resolve", None)):
                        raise ApplicationServiceError(
                            "orchestrators.model_route_unavailable",
                            "Explicit model route selection requires an execution resolver",
                            status=409,
                        )
                    # Fixed refs follow the configured profile, not pinned identities.
                    # Inspect only the selected harness executor: resolving here could
                    # enter the local fleet path when a fixed executor is unavailable.
                    if model_route_ref in {"model-route:worker", "model-route:reviewer"}:
                        role = "worker" if model_route_ref == "model-route:worker" else "reviewer"
                        runtime = getattr(fabric.harness, "runtime", None)
                        executor = getattr(runtime, role, None)
                        if (
                            not isinstance(getattr(executor, "route", None), ModelRoute)
                            or not callable(getattr(executor, "execute", None))
                        ):
                            raise ApplicationServiceError(
                                "orchestrators.model_route_unavailable",
                                "The selected configured harness executor is unavailable",
                                status=409,
                            )
                        if role == creation.get("capsule_kind"):
                            # Source262: the agent's own role default by name asks for what no route asks for, so
                            # it is spread the same way; it keeps the fixed ref when no other login is free.
                            from .cli_route_spread import route_for_new_agent
                            model_route_ref = route_for_new_agent(fabric, creation) or model_route_ref
                    else:
                        catalog = getattr(resolver, "configured_model_routes", None)
                        selected_route = None if not callable(catalog) else next(
                            (row for row in catalog() if row['route_ref'] == model_route_ref), None)
                        if selected_route is None:
                            raise ApplicationServiceError(
                                "orchestrators.invalid_request",
                                "The selected route is not configured. Refresh models.fleet routes before creating the child.",
                                status=400,
                            )
                        from .model_route_selection import require_agent_tool_support
                        require_agent_tool_support(selected_route, creation['capability_ids'])
                else:  # Source224: no route asked for; spread new workers and reviewers across the CLI logins.
                    from .cli_route_spread import route_for_new_agent
                    model_route_ref = route_for_new_agent(fabric, creation)
                grantees = set()
                private_to_user = _boolean(payload.get('private_to_user', False), 'private_to_user')
                share_with_creator = _boolean(payload.get('share_with_creator', False), 'share_with_creator')
                if private_to_user:
                    if not _person_call(context):
                        raise PermissionError("Only the local person may create a user-private sub-orchestrator")
                    if share_with_creator:
                        raise ValueError("private_to_user cannot be combined with share_with_creator")
                    grantees.add(('user', 'user'))
                elif share_with_creator:
                    principal = context.principal.principal_id
                    creator = ('capsule', principal.removeprefix('capsule/')) if principal.startswith('capsule/') else (
                        'user', 'user' if principal.startswith('first-party-ui:') else principal)
                    parent_id = creation['parent_capsule_id']
                    grantees.update((creator, ('capsule', parent_id)))
                    # The explicit sharing option includes the local operator
                    # only when that operator can already read the parent.
                    if fabric.capsule_permission_allowed(principal_id='user', capsule_id=parent_id,
                                                         permission='read_content'):
                        grantees.add(('user', 'user'))
                creation.update(
                    model_route_ref=model_route_ref,
                    _initial_grantees=tuple(sorted(grantees)),
                    _reciprocal_parent_messaging=(share_with_creator and not private_to_user),
                )
                admission = None
                if context.coordination_action == 'create':
                    if creation['parent_capsule_id'] != context.principal.principal_id.removeprefix('capsule/'):
                        from .task_new_projects import place_under_owner
                        place_under_owner(fabric, parent_id=creation['parent_capsule_id'],
                            principal_id=context.principal.principal_id,
                            command_id=creation['command_id'], context=context)

                    def admission(replayed):
                        workflow_runtime.delivery.journal.reserve_capsule(
                            _json_value(payload), require_existing=replayed, **origin)
                if "conversation" in payload:
                    from .conversation_branches import create_conversation
                    return create_conversation(fabric, creation=creation, conversation=payload["conversation"],
                                               principal_id=context.principal.principal_id,
                                               _creation_admission=admission, _task_context=context)
                return fabric.create_capsule(**creation, _creation_admission=admission)
            if action in {"create_team", "update_team"}:
                _fields(
                    payload,
                    {
                        "action",
                        "team_id",
                        "name",
                        "coordinator_capsule_id",
                        "member_capsule_ids",
                        "project_ids",
                        "command_id",
                    },
                )
                method = (
                    fabric.create_team
                    if action == "create_team"
                    else fabric.update_team
                )
                return method(
                    team_id=_text(payload.get("team_id"), "team_id"),
                    name=_text(payload.get("name"), "name", maximum=4096),
                    coordinator_capsule_id=_text(
                        payload.get("coordinator_capsule_id"),
                        "coordinator_capsule_id",
                    ),
                    member_capsule_ids=_array(
                        payload.get("member_capsule_ids"),
                        "member_capsule_ids",
                        maximum=256,
                    ),
                    project_ids=_array(
                        payload.get("project_ids", ()), "project_ids", maximum=256
                    ),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "create_goal":
                _fields(
                    payload,
                    {
                        "action",
                        "goal_id",
                        "owner_capsule_id",
                        "parent_goal_id",
                        "objective",
                        "acceptance_check_ids",
                        "deadline_at_ns",
                        "command_id",
                    },
                )
                deadline = payload.get("deadline_at_ns")
                return fabric.create_goal(
                    goal_id=_text(payload.get("goal_id"), "goal_id"),
                    owner_capsule_id=_text(
                        payload.get("owner_capsule_id"), "owner_capsule_id"
                    ),
                    parent_goal_id=(
                        None
                        if payload.get("parent_goal_id") is None
                        else _text(payload.get("parent_goal_id"), "parent_goal_id")
                    ),
                    objective=_text(
                        payload.get("objective"), "objective", maximum=16 * 1024
                    ),
                    acceptance_check_ids=_array(
                        payload.get("acceptance_check_ids"),
                        "acceptance_check_ids",
                        maximum=256,
                    ),
                    deadline_at_ns=(
                        None
                        if deadline is None
                        else _integer(
                            deadline,
                            "deadline_at_ns",
                            minimum=1,
                            maximum=2**63 - 1,
                        )
                    ),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "goal_transition":
                _fields(payload, {"action", "goal_id", "state", "command_id"})
                return fabric.transition_goal(
                    goal_id=_text(payload.get("goal_id"), "goal_id"),
                    state=_text(payload.get("state"), "state", maximum=32),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "update_goal":
                _fields(
                    payload,
                    {
                        "action",
                        "goal_id",
                        "objective",
                        "acceptance_check_ids",
                        "deadline_at_ns",
                        "command_id",
                    },
                )
                deadline = payload.get("deadline_at_ns")
                return fabric.update_goal(
                    goal_id=_text(payload.get("goal_id"), "goal_id"),
                    objective=_text(
                        payload.get("objective"), "objective", maximum=16 * 1024
                    ),
                    acceptance_check_ids=_array(
                        payload.get("acceptance_check_ids"),
                        "acceptance_check_ids",
                        maximum=256,
                    ),
                    deadline_at_ns=(
                        None
                        if deadline is None
                        else _integer(
                            deadline,
                            "deadline_at_ns",
                            minimum=1,
                            maximum=2**63 - 1,
                        )
                    ),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "create_schedule":
                _fields(
                    payload,
                    {
                        "action",
                        "schedule_id",
                        "owner_capsule_id",
                        "goal_id",
                        "schedule_kind",
                        "interval_ns",
                        "next_due_at_ns",
                        "enabled",
                        "command_id",
                    },
                )
                interval = payload.get("interval_ns")
                return fabric.create_schedule(
                    schedule_id=_text(payload.get("schedule_id"), "schedule_id"),
                    owner_capsule_id=_text(
                        payload.get("owner_capsule_id"), "owner_capsule_id"
                    ),
                    goal_id=_text(payload.get("goal_id"), "goal_id"),
                    schedule_kind=_text(
                        payload.get("schedule_kind"), "schedule_kind", maximum=32
                    ),
                    interval_ns=(
                        None
                        if interval is None
                        else _integer(
                            interval,
                            "interval_ns",
                            minimum=1,
                            maximum=2**63 - 1,
                        )
                    ),
                    next_due_at_ns=_integer(
                        payload.get("next_due_at_ns"),
                        "next_due_at_ns",
                        minimum=1,
                        maximum=2**63 - 1,
                    ),
                    enabled=_boolean(payload.get("enabled"), "enabled"),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "update_schedule":
                _fields(
                    payload,
                    {
                        "action",
                        "schedule_id",
                        "interval_ns",
                        "next_due_at_ns",
                        "enabled",
                        "command_id",
                    },
                )
                interval = payload.get("interval_ns")
                return fabric.update_schedule(
                    schedule_id=_text(payload.get("schedule_id"), "schedule_id"),
                    interval_ns=(
                        None
                        if interval is None
                        else _integer(
                            interval,
                            "interval_ns",
                            minimum=1,
                            maximum=2**63 - 1,
                        )
                    ),
                    next_due_at_ns=_integer(
                        payload.get("next_due_at_ns"),
                        "next_due_at_ns",
                        minimum=1,
                        maximum=2**63 - 1,
                    ),
                    enabled=_boolean(payload.get("enabled"), "enabled"),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "dispatch_schedules":
                _fields(payload, {"action", "observed_at_ns", "max_dispatches"})
                observed = payload.get("observed_at_ns")
                return fabric.dispatch_due_schedules(
                    observed_at_ns=(
                        max(time.time_ns(), 1)
                        if observed is None
                        else _integer(
                            observed,
                            "observed_at_ns",
                            minimum=1,
                            maximum=2**63 - 1,
                        )
                    ),
                    max_dispatches=_integer(
                        payload.get("max_dispatches", 32),
                        "max_dispatches",
                        minimum=1,
                        maximum=32,
                    ),
                )
            if action == "create_operation":
                _fields(
                    payload,
                    {
                        "action",
                        "operation_id",
                        "owner_capsule_id",
                        "workloads",
                        "attached_client_ids",
                        "command_id",
                    },
                )
                workload_rows = _array(
                    payload.get("workloads"), "workloads", maximum=64
                )
                if any(not isinstance(item, Mapping) for item in workload_rows):
                    raise ValueError("workloads must contain objects")
                return fabric.create_operation(
                    operation_id=_text(payload.get("operation_id"), "operation_id"),
                    owner_capsule_id=_text(
                        payload.get("owner_capsule_id"), "owner_capsule_id"
                    ),
                    workloads=workload_rows,
                    attached_client_ids=_array(
                        payload.get("attached_client_ids", ()),
                        "attached_client_ids",
                        maximum=64,
                    ),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "run_operation":
                _fields(
                    payload,
                    {"action", "operation_id", "run_id", "max_workers"},
                )
                return fabric.run_operation(
                    operation_id=_text(payload.get("operation_id"), "operation_id"),
                    run_id=_text(payload.get("run_id"), "run_id"),
                    max_workers=_integer(
                        payload.get("max_workers", 4),
                        "max_workers",
                        minimum=1,
                        maximum=16,
                    ),
                    cancellation=context.effective_cancellation,
                )
            if action == "control_operation":
                _fields(
                    payload,
                    {
                        "action",
                        "operation_id",
                        "control",
                        "command_id",
                        "steering_id",
                        "instruction",
                    },
                )
                steering_id = payload.get("steering_id")
                instruction = payload.get("instruction")
                return fabric.control_operation(
                    operation_id=_text(payload.get("operation_id"), "operation_id"),
                    action=_text(payload.get("control"), "control"),
                    command_id=_text(payload.get("command_id"), "command_id"),
                    steering_id=(
                        None
                        if steering_id is None
                        else _text(steering_id, "steering_id")
                    ),
                    instruction=(
                        None
                        if instruction is None
                        else _text(instruction, "instruction", maximum=16 * 1024)
                    ),
                )
            if action == "transition":
                _fields(
                    payload,
                    {"action", "capsule_id", "status", "checkpoint_id", "command_id"},
                )
                checkpoint_id = payload.get("checkpoint_id")
                return fabric.transition_capsule(
                    capsule_id=_text(payload.get("capsule_id"), "capsule_id"),
                    status=_text(payload.get("status"), "status"),
                    checkpoint_id=(
                        None
                        if checkpoint_id is None
                        else _text(checkpoint_id, "checkpoint_id")
                    ),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "retire_capsules":
                # Wave 17: cancel and archive idle agents, and by default their subtrees, in one approved call.
                _fields(payload, {"action", "capsule_ids", "include_descendants", "command_id"})
                return fabric.retire_capsules(
                    principal_id=context.principal.principal_id,
                    capsule_ids=[_text(item, "capsule_id") for item in
                                 _array(payload.get("capsule_ids"), "capsule_ids", maximum=128)],
                    include_descendants=_boolean(payload.get("include_descendants"), "include_descendants",
                                                 default=True),
                    command_id=_text(payload.get("command_id"), "command_id", maximum=128),
                )
            if action == "connect_roles":
                _fields(payload, {"action", "capsule_a", "capsule_b", "preset", "command_id"})
                if context.coordination_action is not None:
                    raise PermissionError("Connecting roles requires person approval, not coordination authority")
                if not _person_call(context) and not approved_model_call(context):
                    raise PermissionError("Connecting roles requires an approved Approval Card or direct local UI action")
                return fabric.connect_roles(
                    capsule_a=_text(payload.get("capsule_a"), "capsule_a"),
                    capsule_b=_text(payload.get("capsule_b"), "capsule_b"),
                    preset=_text(payload.get("preset", "message"), "preset", maximum=32),
                    command_id=_text(payload.get("command_id"), "command_id", maximum=128),
                )
            if action == "disconnect_roles":
                _fields(payload, {"action", "capsule_a", "capsule_b", "command_id"})
                if context.coordination_action is not None:
                    raise PermissionError("Disconnecting roles requires person approval, not coordination authority")
                if not _person_call(context) and not approved_model_call(context):
                    raise PermissionError("Disconnecting roles requires an approved Approval Card or direct local UI action")
                return fabric.disconnect_roles(
                    capsule_a=_text(payload.get("capsule_a"), "capsule_a"),
                    capsule_b=_text(payload.get("capsule_b"), "capsule_b"),
                    command_id=_text(payload.get("command_id"), "command_id", maximum=128),
                )
            if action == "grant":
                _fields(
                    payload,
                    {
                        "action",
                        "grant_id",
                        "subject_capsule_id",
                        "grantee_kind",
                        "grantee_id",
                        "scope_kind",
                        "scope_id",
                        "permissions",
                        "expires_at_ns",
                        "command_id",
                    },
                )
                expires = payload.get("expires_at_ns")
                return fabric.grant_visibility(
                    grant_id=_text(payload.get("grant_id"), "grant_id"),
                    subject_capsule_id=_text(
                        payload.get("subject_capsule_id"), "subject_capsule_id"
                    ),
                    grantee_kind=_text(payload.get("grantee_kind"), "grantee_kind"),
                    grantee_id=_text(payload.get("grantee_id"), "grantee_id"),
                    scope_kind=_text(payload.get("scope_kind"), "scope_kind"),
                    scope_id=_text(payload.get("scope_id"), "scope_id"),
                    permissions=_array(
                        payload.get("permissions"), "permissions", maximum=32
                    ),
                    expires_at_ns=(
                        None
                        if expires is None
                        else _integer(
                            expires,
                            "expires_at_ns",
                            minimum=1,
                            maximum=2**63 - 1,
                        )
                    ),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "revoke":
                _fields(payload, {"action", "grant_id", "command_id"})
                return fabric.revoke_visibility(
                    grant_id=_text(payload.get("grant_id"), "grant_id"),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "message":
                _fields(
                    payload,
                    {
                        "action",
                        "message_id",
                        "sender_capsule_id",
                        "recipient_capsule_id",
                        "message_type",
                        "visibility",
                        "payload",
                        "deadline_at_ns",
                        "command_id",
                    },
                )
                deadline = payload.get("deadline_at_ns")
                return fabric.enqueue_message(
                    message_id=_text(payload.get("message_id"), "message_id"),
                    sender_capsule_id=_text(
                        payload.get("sender_capsule_id"), "sender_capsule_id"
                    ),
                    recipient_capsule_id=_text(
                        payload.get("recipient_capsule_id"), "recipient_capsule_id"
                    ),
                    message_type=_text(payload.get("message_type"), "message_type"),
                    visibility=_text(payload.get("visibility"), "visibility"),
                    payload=_json_value(payload.get("payload")),
                    deadline_at_ns=(
                        None
                        if deadline is None
                        else _integer(
                            deadline,
                            "deadline_at_ns",
                            minimum=1,
                            maximum=2**63 - 1,
                        )
                    ),
                    command_id=_text(payload.get("command_id"), "command_id"),
                )
            if action == "message_transition":
                _fields(
                    payload,
                    {"action", "owner_capsule_id", "message_id", "state", "command_id"},
                )
                owner_id = _text(payload.get("owner_capsule_id"), "owner_capsule_id")
                msg_id = _text(payload.get("message_id"), "message_id")
                expected_msg_seq = None
                if context.task_grant is not None:
                    mailbox = next(
                        (
                            item
                            for item in fabric.agent_graph.snapshot().mailboxes
                            if item.owner_agent_id == owner_id
                        ),
                        None,
                    )
                    target_msg = (
                        None
                        if mailbox is None
                        else next((m for m in mailbox.messages if m.message_id == msg_id), None)
                    )
                    if target_msg is None:
                        raise PermissionError("Target mailbox message was not found")
                    if target_msg.message_type == "control":
                        raise PermissionError("Automatic grants cannot transition control messages")
                    expected_msg_seq = int(target_msg.sequence)
                return fabric.transition_message(
                    owner_capsule_id=owner_id,
                    message_id=msg_id,
                    state=_text(payload.get("state"), "state"),
                    command_id=_text(payload.get("command_id"), "command_id"),
                    expected_message_sequence=expected_msg_seq,
                )
            raise ValueError("orchestrator management action is unsupported")
        except BaseException as exc:
            raise _translate(exc, "orchestrators.manage", action=payload.get("action")) from None

    def chat_call(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        *,
        emit: Any | None = None,
    ) -> Mapping[str, Any]:
        action = _text(payload.get("action", "send"), "action", maximum=32)
        capsule_id = _text(payload.get("capsule_id"), "capsule_id")
        fabric.require_capsule_permission(
            principal_id=context.principal.principal_id,
            capsule_id=capsule_id,
            permission=(
                "read_content" if action in {"pending", "status", "standing_grants"} else "publish_content"
            ),
        )
        if action in {"pending", "status"}:
            _fields(payload, {"action", "capsule_id", "request_id", "invocation_id"})
            return fabric.chat_tool_control(
                capsule_id=capsule_id,
                request_id=_text(payload.get("request_id"), "request_id"),
                action=action,
                invocation_id=payload.get("invocation_id"),
            )
        if action == "approve":
            from .mediated_tool_contracts import MediatedToolPermissionDenied
            from .task_execution_authorization import (
                _CARD_ONLY_ACTION_TOOLS, _card_only_payload, ecosystem_pack_effect_requires_card,
                requires_local_card_approval, requires_local_tool_approval, role_pack_effect_requires_card)
            from .task_workspace_authorization import _local_user
            from .upstream_bugfix_contribution import (
                COMMENT_DISCUSSION_ACTION, CONTRIBUTE_ACTION, REPORT_BUG_ACTION, SET_PREFERENCES_ACTION)

            expected_plan_hash = (_text(payload["expected_plan_hash"], "expected_plan_hash", maximum=64)
                                  if "expected_plan_hash" in payload else None)

            def check_approval(invocation):
                tool_payload = _card_only_payload(invocation)
                connector_action = (tool_payload.get("action") if invocation.tool_id in _CARD_ONLY_ACTION_TOOLS
                                    and tool_payload is not None else None)
                contribution = connector_action == CONTRIBUTE_ACTION
                upstream_card = contribution or connector_action in {
                    SET_PREFERENCES_ACTION, REPORT_BUG_ACTION, COMMENT_DISCUSSION_ACTION}
                if upstream_card or requires_local_tool_approval(invocation):
                    try:
                        _local_user(context.principal)
                    except MediatedToolPermissionDenied as error:
                        raise ApplicationServiceError(
                            "connectors.local_ui_required",
                            "Approve this connector action in the local Agent Rocko app.", status=403,
                        ) from error
                elif requires_local_card_approval(invocation):
                    # Wave 14 (P1-4): destructive and self-build cards are the local person's alone.
                    try:
                        _local_user(context.principal)
                    except MediatedToolPermissionDenied as error:
                        raise ApplicationServiceError(
                            "approvals.local_ui_required",
                            "Approve this action in the local Agent Rocko app.", status=403,
                        ) from error
                if contribution and expected_plan_hash is None:
                    raise ApplicationServiceError("connectors.preview_required",
                                                  "Review the current upstream contribution plan before approving it.",
                                                  status=409)
                if not contribution and expected_plan_hash is not None:
                    raise ValueError("expected_plan_hash only applies to an upstream contribution")
                return (upstream_card or role_pack_effect_requires_card(invocation)
                        or ecosystem_pack_effect_requires_card(invocation))

            _fields(
                payload,
                {
                    "action",
                    "capsule_id",
                    "request_id",
                    "invocation_id",
                    "expected_invocation_sha256",
                    "approval_id",
                    "expires_at_ns",
                    "expected_plan_hash",
                },
            )
            return fabric.chat_tool_control(
                capsule_id=capsule_id,
                request_id=_text(payload.get("request_id"), "request_id"),
                action="approve",
                invocation_id=_text(payload.get("invocation_id"), "invocation_id"),
                expected_invocation_sha256=_text(
                    payload.get("expected_invocation_sha256"),
                    "expected_invocation_sha256",
                    maximum=64,
                ),
                approval_id=_text(payload.get("approval_id"), "approval_id"),
                approved_by=context.principal.principal_id,
                check_approval=check_approval,
                expected_plan_hash=expected_plan_hash,
                expires_at_ns=_integer(
                    payload.get("expires_at_ns"),
                    "expires_at_ns",
                    minimum=1,
                    maximum=2**63 - 1,
                ),
            )
        if action == "decline":
            # approve1 (A): the person's own Decline on this chat's card. No reason field: the reason is "declined".
            _fields(payload, {"action", "capsule_id", "request_id", "invocation_id", "expected_invocation_sha256"})
            return fabric.chat_tool_control(
                capsule_id=capsule_id,
                request_id=_text(payload.get("request_id"), "request_id"),
                action="decline",
                invocation_id=_text(payload.get("invocation_id"), "invocation_id"),
                expected_invocation_sha256=_text(
                    payload.get("expected_invocation_sha256"), "expected_invocation_sha256", maximum=64),
            )
        if action == "cancel":
            _fields(payload, {"action", "capsule_id", "request_id"})
            return fabric.cancel_chat(
                capsule_id=capsule_id,
                request_id=_text(payload.get("request_id"), "request_id"),
            )
        if action == "resume_notification":
            if 'model_backup_id' in payload:
                _fields(payload, {'action', 'capsule_id', 'request_id', 'model_backup_id'})
                require_workflow_admission(context)
                return fabric.chat_backups.request_resume(
                    _text(payload.get('model_backup_id'), 'model_backup_id', maximum=128),
                    capsule_id=capsule_id, request_id=_text(payload.get('request_id'), 'request_id'))
            if 'application_update_id' in payload:
                _fields(payload, {'action', 'capsule_id', 'request_id', 'application_update_id'})
                require_workflow_admission(context)
                return fabric.application_updates.request_resume(
                    _text(payload.get('application_update_id'), 'application_update_id', maximum=128),
                    capsule_id=capsule_id, request_id=_text(payload.get('request_id'), 'request_id'))
            if "wake_id" in payload:
                _fields(payload, {"action", "capsule_id", "request_id", "wake_id"})
                require_workflow_admission(context)
                delivery = getattr(fabric, "mailbox_wake_delivery", None)
                if delivery is None:
                    raise RuntimeError("Mailbox wake delivery is not available")
                return delivery.request_resume(
                    _text(payload.get("wake_id"), "wake_id", maximum=160),
                    capsule_id=capsule_id,
                    request_id=_text(payload.get("request_id"), "request_id"),
                )
            if "production_id" in payload:
                _fields(payload, {"action", "capsule_id", "request_id", "production_id"})
                require_workflow_admission(context)
                delivery = getattr(fabric, "production_stage_delivery", None)
                if delivery is None:
                    raise RuntimeError("Production stage delivery is not available")
                return delivery.request_resume(
                    _text(payload.get("production_id"), "production_id", maximum=128),
                    capsule_id=capsule_id, request_id=_text(payload.get("request_id"), "request_id"))
            _fields(payload, {"action", "capsule_id", "request_id", "workflow_id"})
            require_workflow_admission(context)
            workflow_id = _text(payload.get("workflow_id"), "workflow_id", maximum=128)
            require_workflow_read(context, workflow_id)
            return workflow_runtime.delivery.request_resume(
                workflow_id, capsule_id=capsule_id,
                request_id=_text(payload.get("request_id"), "request_id"),
            )
        if action == "revoke_execution":
            _fields(payload, {"action", "capsule_id", "request_id"})
            return fabric.task_execution_authority.revoke(context.principal, capsule_id=capsule_id,
                request_id=_text(payload.get("request_id"), "request_id"))
        if action == "grant_standing":
            _fields(
                payload,
                {
                    "action",
                    "capsule_id",
                    "grant_id",
                    "max_daily_effects",
                    "max_effects_per_wake",
                    "lifetime_seconds",
                    "expires_at_ns",
                    "allowed_trigger_kinds",
                    "allowed_sender_ids",
                    "allowed_tools",
                    "note",
                    "command_id",
                },
            )
            kwargs: dict[str, Any] = {"capsule_id": capsule_id}
            if payload.get("grant_id") is not None:
                kwargs["grant_id"] = _text(payload.get("grant_id"), "grant_id")
            if payload.get("max_daily_effects") is not None:
                kwargs["max_daily_effects"] = _integer(
                    payload.get("max_daily_effects"), "max_daily_effects", minimum=1, maximum=500
                )
            if payload.get("max_effects_per_wake") is not None:
                kwargs["max_effects_per_wake"] = _integer(
                    payload.get("max_effects_per_wake"), "max_effects_per_wake", minimum=1, maximum=64
                )
            if payload.get("lifetime_seconds") is not None:
                kwargs["lifetime_seconds"] = _integer(
                    payload.get("lifetime_seconds"), "lifetime_seconds", minimum=60, maximum=365 * 86_400
                )
            if payload.get("expires_at_ns") is not None:
                kwargs["expires_at_ns"] = _integer(
                    payload.get("expires_at_ns"), "expires_at_ns", minimum=1, maximum=2**63 - 1
                )
            if "allowed_trigger_kinds" in payload:
                kwargs["allowed_trigger_kinds"] = _array(
                    payload.get("allowed_trigger_kinds"), "allowed_trigger_kinds", maximum=8
                )
            if "allowed_sender_ids" in payload:
                kwargs["allowed_sender_ids"] = _array(
                    payload.get("allowed_sender_ids"), "allowed_sender_ids", maximum=64
                )
            if "allowed_tools" in payload:
                kwargs["allowed_tools"] = _array(
                    payload.get("allowed_tools"), "allowed_tools", maximum=64
                )
            if "note" in payload and payload.get("note") is not None:
                note_val = payload.get("note")
                if not isinstance(note_val, str) or len(note_val.encode("utf-8")) > 256:
                    raise ValueError("note must be a string up to 256 UTF-8 bytes")
                kwargs["note"] = note_val
            if payload.get("command_id") is not None:
                kwargs["command_id"] = _text(payload.get("command_id"), "command_id")
            return fabric.task_execution_authority.standing.grant(
                context.principal, **kwargs
            )
        if action == "revoke_standing":
            _fields(payload, {"action", "capsule_id", "grant_id", "reason"})
            reason = (
                "operator_revoked"
                if payload.get("reason") is None
                else _text(payload.get("reason"), "reason", maximum=256)
            )
            return fabric.task_execution_authority.standing.revoke(
                context.principal,
                capsule_id=capsule_id,
                grant_id=_text(payload.get("grant_id"), "grant_id"),
                reason=reason,
            )
        if action == "standing_grants":
            _fields(payload, {"action", "capsule_id", "include_inactive"})
            include_inactive = (
                True
                if "include_inactive" not in payload
                else _boolean(payload.get("include_inactive"), "include_inactive")
            )
            return fabric.task_execution_authority.standing.status(
                context.principal,
                capsule_id=capsule_id,
                include_inactive=include_inactive,
            )
        if action == "revoke_workspace_task":
            _fields(payload, {"action", "capsule_id", "request_id"})
            return fabric.task_workspace_authority.revoke(context.principal, capsule_id=capsule_id,
                request_id=_text(payload.get("request_id"), "request_id"))
        if action != "send":
            raise ValueError("orchestrator chat action is unsupported")
        _fields(payload, {"action", "capsule_id", "request_id", "prompt", "stream", "isolated_builds", "workspace_task", "execution_policy",
                          "follow_up_suggestion", "permission_level", "reviewed_secret_sha256", "consensus"})
        consensus_override = None
        if "consensus" in payload:
            from .multi_head_consensus import validate_consensus_override
            consensus_override = validate_consensus_override(payload["consensus"])
        reviewed = payload.get("reviewed_secret_sha256", ())
        if not isinstance(reviewed, (list, tuple)) or any(
            not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None for digest in reviewed
        ):
            raise ValueError("reviewed_secret_sha256 must be a list of SHA-256 digests")
        requested_stream = _boolean(payload.get("stream"), "stream")
        if requested_stream is not (emit is not None):
            raise ValueError("stream must match the selected invocation transport")

        stream_event = _chat_stream_sender(emit)

        request_id = _text(payload.get("request_id"), "request_id")
        prompt = _text(payload.get("prompt"), "prompt", maximum=48 * 1024)
        secret_label = detect_unvaulted_secret(prompt, tuple(reviewed))
        saved_reply = None
        if secret_label is not None:
            # A completed exact replay can only read a reply. Keep it out of the
            # execution path even if the underlying request changes concurrently.
            saved_reply = fabric.completed_chat_reply(capsule_id, request_id, prompt)
            if saved_reply is None:
                raise ApplicationServiceError(
                    "orchestrators.chat.secret_detected",
                    f"This message looks like it contains an unvaulted {secret_label}. Nothing was saved or sent. "
                    "Reload the page and use Paste token beside Send (or Settings → Intelligence → Accounts).",
                    status=400,
                )
        pressed_id, press_switches = None, None
        if "follow_up_suggestion" not in payload and _PRESS_ID.fullmatch(request_id):
            # A press's request id names its suggestion and attempt. No other message may take that shape.
            raise ValueError("request ids of the form follow-up-<id>-<n> belong to follow-up presses")
        if "follow_up_suggestion" in payload:
            # Source309b: the person pressed Start it. The page sends only the suggestion's id with the saved
            # message; the server checks it here, and records the press after the chat admits the message.
            pressed_id = _text(payload.get("follow_up_suggestion"), "follow_up_suggestion", maximum=64)
            if set(payload) & {"isolated_builds", "workspace_task", "execution_policy", "reviewed_secret_sha256", "consensus"}:
                raise ValueError("a follow-up press carries no options of its own")
            from .task_workspace_authorization import _local_user
            _local_user(context.principal)  # A press is the person's own act, never a model's.
            try:
                _, press_policy = suggestions.check_press(capsule_id, pressed_id, request_id=request_id, prompt=prompt)
            except SuggestionRefused as refused:
                raise ApplicationServiceError("orchestrators.chat.follow_up_" + refused.state, str(refused),
                                              status=409) from None
            if press_policy is not None:
                press_switches = press_policy["switches"]
                payload = {**payload, "execution_policy": {
                    "mode": press_policy["mode"], "max_effects": press_policy["max_effects"],
                    # The person allowed research on the first message; the saved call may need it. Nothing wider.
                    **({"allow_public_research": True} if press_policy.get("allow_public_research") else {})}}
        level = None
        if "execution_policy" in payload:
            from .task_execution_authorization import validate_execution_policy
            validate_execution_policy(payload["execution_policy"])
            # perm-levels: an orchestrator with a saved permission level gets the mode of that level; the page's
            # policy gives the action limit and, on the automatic levels, its research and preview choices.
            from .orchestrator_levels import ASK_RISKY, LABELS as LEVEL_LABELS, LEVELS, level_of, policy_for
            level = level_of(fabric, capsule_id)
            # The page names the level it sent under; when that is no longer this chat's level (or none is saved), its
            # Full auto carrier is not taken for a real Full auto request: nothing is sent.
            if "permission_level" in payload and payload["permission_level"] not in LEVELS:
                raise ValueError("permission_level must be one of: " + ", ".join(LEVELS))
            if "permission_level" in payload and payload["permission_level"] != level:
                raise ApplicationServiceError("orchestrators.chat.permission_level_changed",
                    "This chat's permission level changed"
                    + (f" (it is now {LEVEL_LABELS[level]})" if level is not None else " (none is saved now)")
                    + ". Nothing was sent. Reload the chat to see its level, then send again.", status=409)
            if level is not None:
                payload = {**payload, "execution_policy": policy_for(level, payload["execution_policy"])}
                if level == ASK_RISKY:  # Its research stop asks: the research switch is not recorded for it.
                    from .task_execution_authorization import FULL_AUTO_SWITCHES_AT_START
                    press_switches = sorted((FULL_AUTO_SWITCHES_AT_START if press_switches is None
                                             else frozenset(press_switches)) - {"research"})
        elif "permission_level" in payload:
            raise ValueError("permission_level is sent only with execution_policy")
        # Full auto covers Agent Rocko's own self-build candidates (user, 2026-11-02): the mode selector is the
        # switch, and the per-message choice only sets the count (Source133).
        default_builds = ('isolated_builds' not in payload and isinstance(payload.get("execution_policy"), Mapping)
                          and payload["execution_policy"].get("mode") == "full_auto")
        # sbfix1 (3): the count is the setting "Self-build candidates per request" (3 unless chosen), read here.
        if default_builds:
            from .cli_job_fabric import candidate_limit
            builds = {'max_candidates': candidate_limit(fabric.state_root), 'full_auto': True}
        else:
            builds = payload.get('isolated_builds')

        def prepare_task(lease):
            if pressed_id is not None:
                try:
                    suggestions.reserve_press(capsule_id, pressed_id, request_id=request_id, prompt=prompt)
                except SuggestionRefused as refused:
                    raise ApplicationServiceError("orchestrators.chat.follow_up_" + refused.state, str(refused),
                                                  status=409) from None
            if "execution_policy" in payload:
                fabric.task_execution_authority.grant(context.principal, capsule_id=capsule_id,
                    request_id=request_id, prompt=prompt, options=payload["execution_policy"], execution_lease=lease,
                    **({} if press_switches is None else {"switches_within": press_switches}))
                stream_event(activity_event("task-execution-authorization", "system", "completed",
                    "Execution mode checked", details={"message":
                        "Matched this request to its saved execution mode and finite action limit."
                        + ("" if level is None else f" This orchestrator's permission level: {LEVEL_LABELS[level]}.")}))
            if 'workspace_task' in payload:
                fabric.task_workspace_authority.grant(context.principal, capsule_id=capsule_id,
                    request_id=request_id, prompt=prompt, options=payload['workspace_task'], execution_lease=lease)
                stream_event(activity_event('workspace-task-authorization', 'system', 'completed',
                    'Workspace permission checked', details={'message':
                        'Matched this request to its saved scope; replay does not renew permission.'}))
            if builds is not None:
                from .mediated_tool_contracts import MediatedToolPermissionDenied
                try:
                    fabric.task_build_authority.grant(context.principal, capsule_id=capsule_id,
                        request_id=request_id, prompt=prompt, options=builds, execution_lease=lease)
                except MediatedToolPermissionDenied as refused:
                    if not default_builds:
                        raise
                    # Full auto's own grant never stops the request, e.g. a request saved before Source133.
                    stream_event(activity_event('task-build-authorization', 'system', 'completed',
                        'Self-build not added', details={'message': f'This request runs without self-build: {refused}'}))
                else:
                    stream_event(activity_event('task-build-authorization', 'system', 'completed',
                        'Isolated builds authorized', details={
                            'message': f"Up to {builds['max_candidates']} candidates for this request; "
                                       'tests and independent review included.'}))
        started = time.monotonic()
        stream_event(
            activity_event(
                "chat-request", "system", "running", "Request in progress"
            )
        )
        try:
            outcome = saved_reply if saved_reply is not None else fabric.chat(
                capsule_id=capsule_id,
                request_id=request_id,
                prompt=prompt,
                cancellation=context.effective_cancellation,
                on_stream_event=stream_event if emit is not None else None,
                **({'consensus_override': consensus_override} if consensus_override is not None else {}),
                **({'prepare_task': prepare_task} if 'workspace_task' in payload or 'isolated_builds' in payload or "execution_policy" in payload or pressed_id is not None else {}),
            )
        except Exception as exc:
            cancelled = isinstance(exc, ModelExecutionCancelled) or (
                context.cancelled()
            )
            error_code = getattr(exc, "code", type(exc).__name__)
            details = {"error_code": error_code}
            label = "Request stopped" if cancelled else "Request failed"
            known_failures = {
                "paused_chat_policy_changed": ("Agent Rocko was updated", str(exc)),
                "paused_model_settings_changed": ("Model settings changed", str(exc)),
                "resource_not_admitted": (
                    "Model capacity unavailable",
                    "Model capacity is unavailable. This model step did not start. Check available resources, wait for active work to finish, and review saved activity before retrying.",
                ),
                "routing_policy_rejected": (
                    "Model routing needs updating",
                    "The request was blocked before model execution. Update model routing in Models.",
                ),
                "system_policy_rejected": (
                    "Session policy needs attention",
                    "The request was blocked before model execution because its system instructions are incompatible.",
                ),
                "name_resolution_failed": (
                    "Model provider could not be reached",
                    "The provider's address could not be resolved. Check networking and try again.",
                ),
                "output_limit_changed": ("Model output limit changed", str(exc)),
                "output_budget_exhausted": (
                    "Response limit reached",
                    getattr(exc, "chat_budget_message", None) or
                    'The model stopped at its output limit. Adjust the "Chat output limit" setting or choose a model with a larger output limit.',
                ),
                "context_budget_exhausted": (
                    "Context limit reached",
                    getattr(exc, "chat_window_message", None) or
                    "The required instructions and tool history no longer fit this model's context. The saved history is preserved.",
                ),
                "provider_rate_limited": (
                    "Provider rate limit",
                    "The provider is limiting requests or reached its quota. Choose another model or wait for availability.",
                ),
            }
            if not cancelled and error_code in known_failures:
                label, details["message"] = known_failures[error_code]
                if error_code == "provider_rate_limited":
                    # OW30: surface the known reset window from model_route_cooling when present.
                    try:
                        from .model_route_cooling import held_note
                        provider_id = getattr(exc, "provider_id", None)
                        model_name = getattr(exc, "model", None)
                        if not provider_id and isinstance(payload, Mapping) and payload.get("capsule_id"):
                            cap = fabric._retained_capsule(str(payload["capsule_id"]))
                            sel = fabric._step_executor(cap, role="chat", dispatch_id="rate-limit-note")
                            provider_id = getattr(getattr(sel, "route", None), "provider_id", None)
                            model_name = getattr(getattr(sel, "route", None), "model", None)
                        note = held_note(provider_id, model_name) if provider_id else None
                        if note:
                            details["message"] = f"The provider is rate limited ({note}). Choose another model or wait for availability."
                    except Exception:
                        pass
            elif not cancelled and error_code == "upstream_status":
                label = "Connection rejected"
                status = getattr(exc, "status_code", None)
                if status == 413:
                    label = "Provider request limit"
                elif status == 429:
                    label = "Provider rate limit"
                hints = {
                    401: "Check the saved API key or sign in again through Connections.",
                    402: "Check this provider's available credits or billing, or choose another connection.",
                    403: "Check whether this account has access to the selected model.",
                    413: "The request was too large for this provider. Its request or plan limit can be smaller than the model context. Use less included history or evidence, or another authorized connection. Saved history is preserved; no automatic resend was made.",
                    429: "The provider is limiting requests or is busy. Use an authorized backup or wait for availability. Review saved activity before retrying completed work.",
                }
                details["message"] = (
                    f"The provider returned HTTP {status}. " + hints.get(status,
                        "Check the provider and connection settings before retrying.")
                    if type(status) is int and 100 <= status <= 599 else
                    "The provider rejected this request. Check account access and connection settings."
                )
            stream_event(
                activity_event(
                    "chat-request",
                    "system",
                    "cancelled" if cancelled else "failed",
                    label,
                    details=details,
                    elapsed_ms=(time.monotonic() - started) * 1000,
                )
            )
            raise
        finally:
            stream_event.flush()  # W19.5: no held text is left behind, however the turn ended.
        waiting = outcome.get("status") == "waiting_approval"
        stream_event(
            activity_event(
                "chat-request",
                "system",
                "waiting" if waiting else "completed",
                "Approval needed" if waiting else "Response saved",
                elapsed_ms=(time.monotonic() - started) * 1000,
            )
        )
        return outcome

    def chat(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            return chat_call(context, payload)
        except BaseException as exc:
            raise _carried(_translate(exc, "orchestrators.chat"), exc) from exc

    def chat_stream(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        emit: Any,
    ) -> Mapping[str, Any]:
        try:
            return chat_call(context, payload, emit=emit)
        except BaseException as exc:
            raise _carried(_translate(exc, "orchestrators.chat"), exc) from exc

    def implementation(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action", "status"), "action", maximum=32)
            from .runtime_distro import runtime_distro
            overview = {"linux_distro": runtime_distro()} if action == "status" else {}
            if action == "map" and payload.get("prefix", "") == "" and payload.get("cursor") is None:
                overview["linux_distro"] = runtime_distro()
                note = fabric.self_index.retained_source_note(model=True)
                if note:
                    overview["retained_source_note"] = note
            if action in {"status", "capability", "source", "describe", "inventory", "map", "search"}:
                graph = fabric.implementation_graph
                if not graph.is_open:
                    if graph.open_error or fabric.self_index.worker is not None:
                        return {"index_state": fabric.self_index.state(), **overview}
                    try:
                        graph.ensure_open()
                    except (sqlite3.Error, OSError, RuntimeError):
                        return {"index_state": fabric.self_index.state(), **overview}
            if action == "capabilities":
                _fields(payload, {"action"})
                return {
                    "index_state": fabric.self_index.state(),
                    "actions": [
                        "capabilities",
                        "capability",
                        "describe",
                        "inventory",
                        "map",
                        "source",
                        "donor_behavior_dispositions",
                        "donor_behavior_library",
                        "donor_feature_dispositions",
                        "donor_required_tool_dispositions",
                        "donor_required_tool_library",
                        "donor_source_archive",
                        "donor_tool_library",
                        "qualified_skills",
                        "refresh",
                        "search",
                        "self_model",
                        "verify_donor_sources",
                        "status",
                    ]
                }
            if action == "status":
                _fields(payload, {"action"})
                result = fabric.implementation_graph.verify()
                return dict(result, index_state=fabric.self_index.state(result["generation"]), **overview)
            if action in {"self_model", "verify_donor_sources"}:
                _fields(payload, {"action", "view"} if action == "self_model" else {"action"})
                view = payload.get("view", "full")
                if not isinstance(view, str) or view not in {"full", "harness"}:
                    raise ValueError("self_model view must be full or harness")
                if action == "self_model" and view == "harness" and hasattr(fabric, "self_model_harness"):
                    return fabric.self_model_harness(request_id=_context.request_id)
                model = fabric.self_model(
                    request_id=_context.request_id,
                    verify_donor_sources=action == "verify_donor_sources",
                )
                if view == "harness":
                    routing = model["durable_state"]["harness_routing"]
                    return {
                        "view": "harness",
                        "scope": "configured_defaults_not_current_call",
                        "linux_distro": model["runtime"]["linux_distro"],
                        "model_harness_enabled": model["runtime"]["model_harness_enabled"],
                        "harness_routing": None if routing is None else {
                            key: routing[key] for key in (
                                "policy_id", "policy_version", "policy_sha256",
                                "worker_route", "reviewer_route",
                            )
                        },
                        "observed_at_ns": model["observed_at_ns"],
                    }
                principal = _context.principal
                if (action == "self_model" and principal.transport == "http" and not principal.remote
                        and principal.principal_id.startswith("first-party-ui:")):
                    note = fabric.self_index.retained_source_note()
                    if note:
                        durable = model["durable_state"]
                        durable["implementation"] = dict(durable["implementation"], retained_source_note=note)
                return model
            if action == "donor_behavior_library":
                _fields(
                    payload,
                    {
                        "action",
                        "kind",
                        "query",
                        "tool_requirement_state",
                        "offset",
                        "limit",
                    },
                )
                return fabric.donor_behavior_library_page(
                    kind=payload.get("kind"),
                    query=payload.get("query"),
                    tool_requirement_state=payload.get("tool_requirement_state"),
                    offset=_integer(
                        payload.get("offset", 0),
                        "offset",
                        minimum=0,
                        maximum=1_000_000,
                    ),
                    limit=_integer(
                        payload.get("limit", 64),
                        "limit",
                        minimum=1,
                        maximum=128,
                    ),
                )
            if action == "donor_behavior_dispositions":
                _fields(
                    payload,
                    {
                        "action",
                        "kind",
                        "preliminary_disposition",
                        "query",
                        "offset",
                        "limit",
                    },
                )
                return fabric.donor_behavior_disposition_page(
                    kind=payload.get("kind"),
                    preliminary_disposition=payload.get("preliminary_disposition"),
                    query=payload.get("query"),
                    offset=_integer(
                        payload.get("offset", 0),
                        "offset",
                        minimum=0,
                        maximum=1_000_000,
                    ),
                    limit=_integer(
                        payload.get("limit", 64),
                        "limit",
                        minimum=1,
                        maximum=128,
                    ),
                )
            if action == "donor_tool_library":
                _fields(
                    payload,
                    {"action", "category", "source_path", "offset", "limit"},
                )
                return fabric.donor_tool_source_library_page(
                    category=payload.get("category"),
                    source_path=payload.get("source_path"),
                    offset=_integer(
                        payload.get("offset", 0),
                        "offset",
                        minimum=0,
                        maximum=1_000_000,
                    ),
                    limit=_integer(
                        payload.get("limit", 64),
                        "limit",
                        minimum=1,
                        maximum=128,
                    ),
                )
            if action == "donor_required_tool_library":
                _fields(
                    payload,
                    {
                        "action",
                        "tool_id",
                        "source_path",
                        "registration_surface",
                        "offset",
                        "limit",
                    },
                )
                return fabric.donor_required_tool_source_library_page(
                    tool_id=payload.get("tool_id"),
                    source_path=payload.get("source_path"),
                    registration_surface=payload.get("registration_surface"),
                    offset=_integer(
                        payload.get("offset", 0),
                        "offset",
                        minimum=0,
                        maximum=1_000_000,
                    ),
                    limit=_integer(
                        payload.get("limit", 32),
                        "limit",
                        minimum=1,
                        maximum=64,
                    ),
                )
            if action == "donor_required_tool_dispositions":
                _fields(
                    payload,
                    {
                        "action",
                        "disposition",
                        "production_equivalent_state",
                        "offset",
                        "limit",
                    },
                )
                return fabric.donor_required_tool_disposition_page(
                    disposition=payload.get("disposition"),
                    production_equivalent_state=payload.get(
                        "production_equivalent_state"
                    ),
                    offset=_integer(
                        payload.get("offset", 0),
                        "offset",
                        minimum=0,
                        maximum=1_000_000,
                    ),
                    limit=_integer(
                        payload.get("limit", 32),
                        "limit",
                        minimum=1,
                        maximum=64,
                    ),
                )
            if action == "donor_source_archive":
                _fields(
                    payload,
                    {"action", "payload_id", "extension", "offset", "limit"},
                )
                return fabric.donor_source_archive_page(
                    payload_id=payload.get("payload_id"),
                    extension=payload.get("extension"),
                    offset=_integer(
                        payload.get("offset", 0),
                        "offset",
                        minimum=0,
                        maximum=1_000_000,
                    ),
                    limit=_integer(
                        payload.get("limit", 64),
                        "limit",
                        minimum=1,
                        maximum=256,
                    ),
                )
            if action == "donor_feature_dispositions":
                _fields(
                    payload,
                    {"action", "payload_id", "status", "offset", "limit"},
                )
                return fabric.donor_feature_disposition_page(
                    payload_id=payload.get("payload_id"),
                    status=payload.get("status"),
                    offset=_integer(
                        payload.get("offset", 0),
                        "offset",
                        minimum=0,
                        maximum=1_000_000,
                    ),
                    limit=_integer(
                        payload.get("limit", 64),
                        "limit",
                        minimum=1,
                        maximum=256,
                    ),
                )
            if action == "qualified_skills":
                _fields(
                    payload,
                    {
                        "action",
                        "query",
                        "role_id",
                        "role_authorities",
                        "limit",
                    },
                )
                return fabric.qualified_skill_search(
                    query=_text(payload.get("query"), "query", maximum=512),
                    role_id=_text(payload.get("role_id"), "role_id", maximum=128),
                    role_authorities=_array(
                        payload.get("role_authorities", ()),
                        "role_authorities",
                        maximum=128,
                    ),
                    limit=_integer(
                        payload.get("limit", 16),
                        "limit",
                        minimum=1,
                        maximum=64,
                    ),
                )
            if action == "refresh":
                _fields(payload, {"action"})
                try:
                    result = fabric.refresh_and_reconcile_capabilities()
                except Exception:
                    if fabric.self_index.failure:
                        return {"status": "failed", "index_state": fabric.self_index.state()}
                    raise
                return dict(result, index_state=fabric.self_index.state(result.get("generation")))
            source_fields = {
                "capability": {"capability_id", "cursor"},
                "search": {"query", "limit", "cursor", "role", "language", "scope"},
                "inventory": {"prefix", "limit", "cursor", "role", "language", "scope"},
                "describe": {"path", "relation_limit", "cursor"},
                "map": {"prefix", "scope", "cursor", "limit"},
                "source": {"path", "symbol", "start_line", "end_line", "start_column", "indexed_sha256"},
            }
            if action in source_fields:
                _fields(payload, source_fields[action] | {"action"})
                args = {k: v for k, v in payload.items() if k != "action"}
                if action in {"source", "describe"}:
                    args["path"] = _text(args.get("path"), "path", maximum=4096)
                if action == "search":
                    args["query"] = _text(args.get("query"), "query", maximum=4096)
                if action == "capability":
                    args["capability_id"] = _text(args.get("capability_id"), "capability_id")
                if overview:
                    args["overview_reserved_bytes"] = encoded_size(overview)
                method = "capability_page" if action == "capability" else action
                try:
                    result = getattr(fabric.implementation_graph, method)(**args)
                except KeyError:
                    state = fabric.self_index.state()
                    if state.startswith("current"):
                        raise
                    return {"index_state": state, "source_status": "absent_from_snapshot"}
                if action == "search":
                    result = result.as_dict()
                return dict(result, index_state=fabric.self_index.state(result.get("generation")), **overview)
            raise ValueError(
                "implementation action is unsupported. Supported actions: "
                "capabilities, capability, describe, donor_behavior_dispositions, "
                "donor_behavior_library, donor_feature_dispositions, "
                "donor_required_tool_dispositions, donor_required_tool_library, "
                "donor_source_archive, donor_tool_library, inventory, map, "
                "qualified_skills, refresh, search, self_model, source, status, "
                "verify_donor_sources"
            )
        except BaseException as exc:
            raise _translate(exc, "implementation.read") from None

    def history(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action", "status"), "action", maximum=32)
            if action in PACK_READ_ACTIONS:
                return read_role_packs(role_packs_host, fabric, context, payload)
            if action in {"shared_lessons_search", "shared_lessons_facets", "shared_lessons_policy"}:
                if action == "shared_lessons_policy":
                    _fields(payload, {"action"})
                    return fabric.shared_lessons.get_policy()
                if action == "shared_lessons_facets":
                    _fields(payload, {"action", "include_archived"})
                    inc_arch = payload.get("include_archived", False)
                    if type(inc_arch) is not bool:
                        raise ValueError("include_archived must be boolean")
                    return fabric.shared_lessons.facets(include_archived=inc_arch)
                _fields(payload, {
                    "action", "query", "role_id", "topic", "category", "tag",
                    "source_orq_id", "scope", "min_helpful", "include_archived",
                    "order", "limit", "offset", "caller_role_id", "caller_orq_id",
                })
                is_agent = context.principal.principal_id.startswith("capsule/")
                inc_arch = payload.get("include_archived", False)
                if type(inc_arch) is not bool:
                    raise ValueError("include_archived must be boolean")
                return fabric.shared_lessons.search(
                    query=payload.get("query", ""),
                    role_id=payload.get("role_id", ""),
                    topic=payload.get("topic", ""),
                    category=payload.get("category", ""),
                    tag=payload.get("tag", ""),
                    source_orq_id=payload.get("source_orq_id", ""),
                    scope=payload.get("scope", ""),
                    min_helpful=_integer(payload.get("min_helpful", 0), "min_helpful", minimum=0, maximum=1_000_000),
                    include_archived=inc_arch,
                    order=payload.get("order", "usefulness"),
                    limit=_integer(payload.get("limit", 20), "limit", minimum=1, maximum=100),
                    offset=_integer(payload.get("offset", 0), "offset", minimum=0, maximum=4096),
                    caller_role_id=payload.get("caller_role_id"),
                    caller_orq_id=payload.get("caller_orq_id"),
                    enforce_read_policy=is_agent,
                )
            if action in {"memory_search", "memory_get", "memory_usage", "memory_cleanup_preview", "memory_cleanup_policy"}:
                capsule_id = _text(payload.get("capsule_id"), "capsule_id")
                check = lambda: memory_access(context, capsule_id)
                if action == "memory_cleanup_policy":
                    from .memory_maintenance import read_policy
                    _fields(payload, {"action", "capsule_id", "before_sequence"})
                    return read_policy(store=fabric.memory, capsule_id=capsule_id, check=check,
                        before_sequence=_integer(payload.get("before_sequence", 0), "before_sequence", minimum=0, maximum=32768))
                if action == "memory_cleanup_preview":
                    from .memory_cleanup import cleanup_preview
                    _fields(payload, {"action", "capsule_id", "attention", "attention_at_ms", "max_confidence", "after_id"})
                    policy = {"attention": payload.get("attention")}
                    if "attention_at_ms" in payload:
                        policy["attention_at_ms"] = _integer(payload["attention_at_ms"], "attention_at_ms", minimum=0, maximum=253402300799999)
                    if "max_confidence" in payload:
                        value = payload["max_confidence"]
                        policy["max_confidence"] = float(_text(value, "max_confidence", maximum=64)) if isinstance(value, str) else value
                    return cleanup_preview(store=fabric.memory, capsule_id=capsule_id, policy=policy,
                        check=check, after_id=payload.get("after_id", ""))
                if action == "memory_usage":
                    from .memory_usage import memory_usage_page
                    _fields(payload, {"action", "capsule_id", "memory_id", "after_stream_id", "after_sequence"})
                    check()
                    session = fabric.capsule(capsule_id)["capsule"]["session"]
                    return memory_usage_page(store=fabric.event_store, session=session,
                        capsule_id=capsule_id, memory_id=payload.get("memory_id"), check=check,
                        after_stream_id=payload.get("after_stream_id", ""),
                        after_sequence=_integer(payload.get("after_sequence", 0), "after_sequence", minimum=0, maximum=1_000_000))
                if action == "memory_get":
                    _fields(payload, {"action", "capsule_id", "memory_id", "revision"})
                    revision = payload.get("revision")
                    if revision is not None:
                        revision = _integer(revision, "revision", minimum=1, maximum=32768)
                    return fabric.memory.get(capsule_id=capsule_id,
                        memory_id=payload.get("memory_id"), revision=revision, check=check)
                _fields(payload, {"action", "capsule_id", "query", "kind", "after_id", "limit", "status",
                                  "category", "min_confidence", "valid_at_ms", "order",
                                  "attention", "attention_at_ms", "max_confidence"})
                status = payload.get("status", "active")
                if status not in {"active", "archived"}:
                    raise ValueError("Memory status must be active or archived")
                confidence = payload.get("min_confidence")
                if "min_confidence" in payload:
                    if confidence is None:
                        raise ValueError("min_confidence must be a number from0 to1")
                    if isinstance(confidence, str):
                        confidence = float(_text(confidence, "min_confidence", maximum=64))
                upper_confidence = payload.get("max_confidence")
                if "max_confidence" in payload:
                    if upper_confidence is None:
                        raise ValueError("max_confidence must be a number from 0 to 1")
                    if isinstance(upper_confidence, str):
                        upper_confidence = float(_text(upper_confidence, "max_confidence", maximum=64))
                return fabric.memory.search(capsule_id=capsule_id, query=payload.get("query", ""),
                    kind=payload.get("kind", ""), after_id=payload.get("after_id", ""),
                    limit=_integer(payload.get("limit", 20), "limit", minimum=1, maximum=50),
                    archived=status == "archived", check=check,
                    category=payload.get("category", ""), order=payload.get("order", "id"),
                    valid_at_ms=(None if "valid_at_ms" not in payload else _integer(payload["valid_at_ms"], "valid_at_ms", minimum=0, maximum=253402300799999)),
                    min_confidence=confidence, max_confidence=upper_confidence,
                    attention=payload.get("attention", ""),
                    attention_at_ms=(None if "attention_at_ms" not in payload else _integer(payload["attention_at_ms"], "attention_at_ms", minimum=0, maximum=253402300799999)))
            if action == "capabilities":
                _fields(payload, {"action"})
                return {
                    "actions": list(HISTORY_READ_ACTIONS),
                    "role_pack_action_fields": {action: sorted(fields) for action, fields in PACK_READ_ACTIONS.items()},
                    "permission_scoped": True,
                    "canonical_receipts": True,
                }
            if action == "refresh":
                _fields(payload, {"action", "capsule_id"})
                authority = fabric.history_authority(context.principal.principal_id)
                if not authority.readable_capsule_ids:
                    raise PermissionError("No conversation history is readable")
                result = fabric.refresh_history(
                    authority=authority,
                    capsule_id=_text(payload["capsule_id"], "capsule_id")
                    if "capsule_id" in payload else None,
                )
                current = fabric.history_authority(context.principal.principal_id)
                if not set(authority.readable_capsule_ids).issubset(current.readable_capsule_ids):
                    raise PermissionError("History permissions changed during refresh")
                return result
            if action in {"status", "verify"}:
                # Report only the conversation streams this caller may read.
                _fields(payload, {"action"})
                authority = fabric.history_authority(context.principal.principal_id)
                if not authority.readable_capsule_ids:
                    raise PermissionError("No conversation history is readable")
                if action == "status":
                    result = dict(
                        fabric.historical_archive.status(
                            stream_ids=authority.readable_stream_ids,
                            cancel_check=lambda: context.cancelled() or context.deadline_expired(),
                        ),
                        installation_birth=fabric.installation_birth(),
                    )
                else:
                    result = fabric.historical_archive.verify(stream_ids=authority.readable_stream_ids)
                current = fabric.history_authority(context.principal.principal_id)
                if not set(authority.readable_capsule_ids).issubset(current.readable_capsule_ids):
                    raise PermissionError("History permissions changed during history read")
                return result
            authority = fabric.history_authority(context.principal.principal_id)
            if action in {"search_execution", "recall_execution", "refresh_execution", "execution_status", "mine_skills"}:
                # Execution streams may contain records owned by different capsules.
                # Never extend the conversation stream grant to those records.
                if not authority.readable_capsule_ids:
                    raise PermissionError("No execution history is readable")
                if action == "mine_skills":
                    _fields(payload, {"action", "capsule_id", "capsule_ids", "window_limit", "min_support", "status", "refresh"})
                    if payload.get("refresh", True) is True:
                        fabric.execution_archive.ensure_fresh(max_passes=2)
                    scoped_auth = authority
                    if payload.get("capsule_id") is not None:
                        cid = _text(payload["capsule_id"], "capsule_id")
                        if cid not in authority.readable_capsule_ids:
                            raise PermissionError("Execution history is not readable for the selected orchestrator")
                        scoped_auth = type(authority)(authority.caller_id, (cid,), authority.readable_stream_ids)
                    elif payload.get("capsule_ids") is not None:
                        cids = _array(payload["capsule_ids"], "capsule_ids")
                        if not 1 <= len(cids) <= 16:
                            raise ValueError("capsule_ids must contain 1-16 capsule IDs")
                        for cid in cids:
                            if cid not in authority.readable_capsule_ids:
                                raise PermissionError("Execution history is not readable for the selected orchestrator")
                        scoped_auth = type(authority)(authority.caller_id, tuple(cids), authority.readable_stream_ids)
                    mined = fabric.execution_archive.mine_tool_patterns(
                        authority=scoped_auth,
                        window_limit=_integer(payload.get("window_limit", 200), "window_limit", minimum=1, maximum=500),
                        min_support=_integer(payload.get("min_support", 3), "min_support", minimum=2, maximum=50),
                        status=_text(payload["status"], "status", maximum=32) if "status" in payload else None,
                    )
                    current = fabric.history_authority(context.principal.principal_id)
                    if not set(scoped_auth.readable_capsule_ids).issubset(current.readable_capsule_ids):
                        raise PermissionError("Execution history permissions changed during the read")
                    return mined
                if action in {"refresh_execution", "execution_status"}:
                    if action == "execution_status":
                        _fields(payload, {"action"})
                        return fabric.execution_archive.status()
                    _fields(payload, {"action", "operation_id"})
                    operation_id = (_text(payload["operation_id"], "operation_id", maximum=192)
                                    if "operation_id" in payload else None)
                    return fabric.execution_archive.refresh(operation_id=operation_id)
                if action == "recall_execution":
                    _fields(payload, {"action", "record_id", "offset", "limit", "stream_id", "sequence"})
                    return fabric.execution_archive.recall(
                        _text(payload.get("record_id"), "record_id", maximum=64),
                        authority=lambda: fabric.history_authority(context.principal.principal_id),
                        offset=_integer(payload.get("offset", 0), "offset", minimum=0, maximum=2**31 - 1),
                        limit=_integer(payload.get("limit", 4096), "limit", minimum=4, maximum=16000),
                        stream_id=_text(payload["stream_id"], "stream_id", maximum=192) if "stream_id" in payload else None,
                        sequence=_integer(payload["sequence"], "sequence", minimum=1, maximum=2**63 - 1) if "sequence" in payload else None,
                    )
                names = {"operation_id", "workload_id", "tool_id", "selector", "status"}
                _fields(payload, {"action", "capsule_id", "capsule_ids", "cursor", "limit", "query", "mode", "refresh", *names})
                if payload.get("refresh") is True:
                    fabric.execution_archive.ensure_fresh(max_passes=2)
                if payload.get("capsule_id") is not None:
                    capsule_id = _text(payload["capsule_id"], "capsule_id")
                    if capsule_id not in authority.readable_capsule_ids:
                        raise PermissionError("Execution history is not readable for the selected orchestrator")
                    authority = type(authority)(authority.caller_id, (capsule_id,), authority.readable_stream_ids)
                elif payload.get("capsule_ids") is not None:
                    cids = _array(payload["capsule_ids"], "capsule_ids")
                    if not 1 <= len(cids) <= 16:
                        raise ValueError("capsule_ids must contain 1-16 capsule IDs")
                    for cid in cids:
                        if cid not in authority.readable_capsule_ids:
                            raise PermissionError("Execution history is not readable for the selected orchestrator")
                    authority = type(authority)(authority.caller_id, tuple(cids), authority.readable_stream_ids)
                page = fabric.execution_archive.search(
                    authority=authority,
                    query=_text(payload["query"], "query", maximum=4096) if "query" in payload else None,
                    filters={key: _text(payload[key], key, maximum=192) for key in names if key in payload},
                    cursor=payload.get("cursor"),
                    limit=_integer(payload.get("limit", 16), "limit", minimum=1, maximum=32),
                    mode=_text(payload.get("mode", "literal"), "mode", maximum=16),
                )
                current = fabric.history_authority(context.principal.principal_id)
                if not set(authority.readable_capsule_ids).issubset(current.readable_capsule_ids):
                    raise PermissionError("Execution history permissions changed during the read")
                return page
            if action == "search":
                _fields(
                    payload,
                    {"action", "query", "limit", "cursor", "event_types", "capsule_id", "capsule_ids", "auto_refresh"},
                )
                if payload.get("auto_refresh") is True:
                    fabric.refresh_history(
                        authority=authority,
                        capsule_id=_text(payload["capsule_id"], "capsule_id")
                        if payload.get("capsule_id") is not None else None,
                    )
                if payload.get("capsule_id") is not None:
                    capsule_id = _text(payload["capsule_id"], "capsule_id")
                    if capsule_id not in authority.readable_capsule_ids:
                        raise PermissionError(
                            "History is not readable for the selected orchestrator"
                        )
                    authority = type(authority)(
                        authority.caller_id,
                        (capsule_id,),
                        authority.readable_stream_ids,
                    )
                elif payload.get("capsule_ids") is not None:
                    cids = _array(payload["capsule_ids"], "capsule_ids")
                    if not 1 <= len(cids) <= 16:
                        raise ValueError("capsule_ids must contain 1-16 capsule IDs")
                    for cid in cids:
                        if cid not in authority.readable_capsule_ids:
                            raise PermissionError(
                                "History is not readable for the selected orchestrator"
                            )
                    authority = type(authority)(
                        authority.caller_id,
                        tuple(cids),
                        authority.readable_stream_ids,
                    )
                page = fabric.historical_archive.search(
                    _text(payload.get("query"), "query", maximum=4096),
                    authority=authority,
                    limit=_integer(
                        payload.get("limit", 50), "limit", minimum=1, maximum=200
                    ),
                    cursor=payload.get("cursor"),
                    bindings=authority.chat_bindings(fabric.agent_graph),
                    event_types=_array(payload.get("event_types", ()), "event_types"),
                ).as_dict()
                authority.recheck(fabric.history_authority(context.principal.principal_id))
                return page
            if action == "recall":
                from .history_pages import RECALL_DEFAULT_BYTES, RECALL_MAX_BYTES
                _fields(payload, {"action", "stream_id", "sequence", "offset", "limit", "source"})
                stream_id = _text(payload.get("stream_id"), "stream_id")
                binding = next((item for item in authority.chat_bindings(fabric.agent_graph)
                                if item.stream_id == stream_id), None)
                if binding is None:
                    raise PermissionError("Conversation history is not readable")
                # Browser and external clients without paging arguments use the exact v1 document.
                paged = (context.tool_result_bytes is not None or context.principal.principal_id.startswith("capsule/")
                         or "offset" in payload or "limit" in payload or "source" in payload)
                try:
                    result = fabric.historical_archive.recall(
                        stream_id=stream_id, binding=binding, source=payload.get("source"),
                        offset=_integer(payload.get("offset", 0), "offset", minimum=0, maximum=2**31 - 1) if paged else None,
                        limit=_integer(payload.get("limit", RECALL_DEFAULT_BYTES), "limit", minimum=4,
                                       maximum=RECALL_MAX_BYTES) if paged else None,
                        sequence=_integer(
                            payload.get("sequence"),
                            "sequence",
                            minimum=1,
                            maximum=2**63 - 1,
                        ),
                        authority=authority,
                    ).as_dict()
                finally:
                    current = fabric.history_authority(context.principal.principal_id)
                    if not current.permits(capsule_id=binding.capsule_id, stream_id=stream_id):
                        raise PermissionError("Conversation history permissions changed during the read")
                return result
            raise ValueError(
                f"history action is unsupported. Supported actions: {', '.join(HISTORY_READ_ACTIONS)}"
            )
        except BaseException as exc:
            raise _translate(exc, "history.read") from None

    def self_build(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action", "status"), "action", maximum=32)
            if action in {"capabilities", "status"}:
                _fields(payload, {"action"})
                return {
                    **fabric.self_build.status(),
                    "actions": [
                        "assess",
                        "candidate",
                        "candidate_file",
                        "candidate_search",
                        "candidate_diff",
                        "candidate_provenance",
                        "qualification_log",
                        "baseline",
                        "review_summary",
                        "capabilities",
                        "prepare",
                        "prepare_saved",
                        "promotion_handoff",
                        "promotion_readiness",
                        "propose",
                        "qualify",
                        "review",
                        "status",
                    ],
                    "production_composition": "candidate_through_review",
                    "rollback_and_recovery_authority": "native_guardian",
                }
            if action == "assess":
                _fields(
                    payload,
                    {
                        "action",
                        "assessment_id",
                        "capability_id",
                        "requirement_ids",
                        "evidence_sha256",
                    },
                )
                result = assess_capability_gap(
                    fabric.implementation_graph,
                    assessment_id=_text(payload.get("assessment_id"), "assessment_id"),
                    requested_capability_id=_text(
                        payload.get("capability_id"), "capability_id"
                    ),
                    requirement_ids=_array(
                        payload.get("requirement_ids"), "requirement_ids", maximum=512
                    ),
                    evidence_sha256=_array(
                        payload.get("evidence_sha256", ()),
                        "evidence_sha256",
                        maximum=512,
                    ),
                    assessed_at_ns=max(time.time_ns(), 1),
                )
                value = result.as_dict()
                fabric.self_build.record_assessment(
                    value, assessment_sha256=result.sha256()
                )
                return {**value, "assessment_sha256": result.sha256()}
            if action == "propose":
                _fields(
                    payload,
                    {
                        "action",
                        "operation_id",
                        "proposer_capsule_id",
                        "gap_assessment_sha256",
                        "changes",
                    },
                )
                proposer_capsule_id = _text(
                    payload.get("proposer_capsule_id"), "proposer_capsule_id"
                )
                capsule = fabric.capsule(proposer_capsule_id)["capsule"]
                if capsule["capsule_kind"] not in {
                    "master_orchestrator",
                    "sub_orchestrator",
                } or capsule["status"] not in {"active", "waiting"}:
                    raise PermissionError(
                        "self-build proposer must be an active orchestrator capsule"
                    )
                changes = _array(payload.get("changes"), "changes", maximum=8)
                if any(not isinstance(item, Mapping) for item in changes):
                    raise TypeError("changes must contain objects")
                proposal_scope = {}
                if context.mediated_workload_id is not None:
                    if context.principal.principal_id != "capsule/" + proposer_capsule_id:
                        raise PermissionError("saved proposal author differs from the calling capsule")
                    proposal_scope = dict(request_operation_id=context.operation_id,
                        request_workload_id=context.mediated_workload_id)
                return fabric.self_build.propose(
                    operation_id=_text(payload.get("operation_id"), "operation_id"),
                    proposer_capsule_id=proposer_capsule_id,
                    gap_assessment_sha256=_text(
                        payload.get("gap_assessment_sha256"),
                        "gap_assessment_sha256",
                        maximum=64,
                    ),
                    changes=changes,
                    **proposal_scope,
                )
            if action == "prepare_saved":
                _fields(payload, {"action", "proposal_ref", "approval_id"})
                if (context.mediated_workload_id is None or context.operation_id is None
                        or not context.principal.principal_id.startswith("capsule/")):
                    raise PermissionError("saved proposal preparation requires the owning mediated workload")
                proposal_ref = _text(payload.get("proposal_ref"), "proposal_ref", maximum=64)
                proposal = fabric.self_build.saved_proposal(proposal_ref,
                    request_operation_id=context.operation_id,
                    request_workload_id=context.mediated_workload_id,
                    proposer_capsule_id=context.principal.principal_id.removeprefix("capsule/"))
                return fabric.self_build.prepare(proposal,
                    expected_request_sha256=proposal_ref,
                    approval_id=_text(payload.get("approval_id"), "approval_id"),
                    **_self_build_authority(context))
            if action == "prepare":
                _fields(
                    payload,
                    {
                        "action",
                        "proposal",
                        "expected_request_sha256",
                        "approval_id",
                    },
                )
                proposal = payload.get("proposal")
                if not isinstance(proposal, Mapping):
                    raise TypeError("proposal must be an object")
                return fabric.self_build.prepare(
                    proposal,
                    expected_request_sha256=_text(
                        payload.get("expected_request_sha256"),
                        "expected_request_sha256",
                        maximum=64,
                    ),
                    approval_id=_text(payload.get("approval_id"), "approval_id"),
                    **_self_build_authority(context),
                )
            if action == "candidate":
                _fields(payload, {"action", "candidate_id"})
                return fabric.self_build.candidate(
                    _text(payload.get("candidate_id"), "candidate_id")
                )
            if action == "qualify":
                _fields(payload, {"action", "candidate_id"})
                return fabric.self_build.qualify(
                    _text(payload.get("candidate_id"), "candidate_id"),
                    cancellation=context.effective_cancellation,
                )
            if action == "baseline":
                _fields(payload, {"action", "candidate_id"})
                return fabric.self_build.baseline(
                    _text(payload.get("candidate_id"), "candidate_id"),
                    cancellation=context.effective_cancellation,
                )
            if action == "review_summary":
                _fields(payload, {"action", "candidate_id"})
                return fabric.self_build.review_summary(_text(payload.get("candidate_id"), "candidate_id"))
            if action == "candidate_provenance":
                _fields(payload, {"action", "candidate_id", "document", "offset", "limit"})
                return fabric.self_build.candidate_provenance(
                    _text(payload.get("candidate_id"), "candidate_id"),
                    document=_text(payload.get("document"), "document"),
                    offset=payload.get("offset", 0), limit=payload.get("limit", 2048),
                )
            if action == "candidate_diff":
                _fields(payload, {"action", "candidate_id", "path", "offset", "limit"})
                return fabric.self_build.candidate_diff(
                    _text(payload.get("candidate_id"), "candidate_id"),
                    path=_text(payload.get("path"), "path", maximum=4096),
                    offset=payload.get("offset", 0), limit=payload.get("limit", 2048),
                )
            if action == "candidate_file":
                _fields(payload, {"action", "candidate_id", "path", "side", "offset", "limit"})
                return fabric.self_build.candidate_file(
                    _text(payload.get("candidate_id"), "candidate_id"),
                    path=_text(payload.get("path"), "path", maximum=4096),
                    side=payload.get("side", "after"), offset=payload.get("offset", 0),
                    limit=payload.get("limit", 2048),
                )
            if action == "candidate_search":
                _fields(payload, {"action", "candidate_id", "path", "query", "side", "offset", "limit"})
                return fabric.self_build.candidate_search(
                    _text(payload.get("candidate_id"), "candidate_id"),
                    path=_text(payload.get("path"), "path", maximum=4096),
                    query=payload.get("query"), side=payload.get("side", "after"),
                    offset=payload.get("offset", 0), limit=payload.get("limit", 20),
                )
            if action == "qualification_log":
                _fields(payload, {"action", "candidate_id", "log_sha256", "offset", "limit"})
                return fabric.self_build.qualification_log(
                    _text(payload.get("candidate_id"), "candidate_id"),
                    log_sha256=payload.get("log_sha256"), offset=payload.get("offset"),
                    limit=payload.get("limit", 2048),
                )
            if action == "review":
                _fields(
                    payload,
                    {"action", "candidate_id", "review_id", "verdict", "evidence_ids"},
                )
                return fabric.self_build.review(
                    _text(payload.get("candidate_id"), "candidate_id"),
                    review_id=_text(payload.get("review_id"), "review_id"),
                    reviewer_id=context.principal.principal_id,
                    verdict=_text(payload.get("verdict"), "verdict", maximum=32),
                    evidence_ids=_array(
                        payload.get("evidence_ids"), "evidence_ids", maximum=512
                    ),
                )
            if action == "promotion_readiness":
                _fields(payload, {"action", "candidate_id"})
                return fabric.self_build.promotion_readiness(
                    _text(payload.get("candidate_id"), "candidate_id")
                )
            if action == "promotion_handoff":
                _fields(payload, {"action", "candidate_id", "checkpoint_id"})
                return fabric.self_build.promotion_handoff(
                    _text(payload.get("candidate_id"), "candidate_id"),
                    checkpoint_id=_text(payload.get("checkpoint_id"), "checkpoint_id"),
                    requested_by=context.principal.principal_id,
                )
            raise ValueError("self-build action is unsupported")
        except BaseException as exc:
            raise _translate(exc, "self_build.manage") from None

    def status(
        capability_id: str, *, partial: bool = False
    ) -> ApplicationCapabilityStatus:
        return ApplicationCapabilityStatus(
            capability_id,
            "degraded" if partial else "available",
            "degraded" if partial else "ready",
            "qualified_with_limits",
            True,
            reason=(
                "H4 safety authorities exist; production API currently exposes assessment "
                "while effectful preparation remains mediated and promotion stays guardian-owned"
                if partial
                else "Durable production authority is composed on the unified ingress"
            ),
            build_id=fabric.build_id,
            instance_ids=(fabric.instance_id,),
            observed_at_unix_ns=max(time.time_ns(), 1),
            partial=partial,
        )

    def application_update(context, payload):
        try:
            if payload.get('action') == 'status':
                _fields(payload, {'action'})
                return fabric.application_updates.status()
            if payload.get('action') == 'restart':  # P2: a plain restart by the guardian, only when idle.
                _fields(payload, {'action', 'check'})
                if type(payload.get('check', False)) is not bool:
                    raise ValueError('check is true or false')
                principal = context.principal.principal_id  # restartsay1 fix 1 (3): a model's turn asks as its capsule.
                if not context.principal.authenticated or not (
                    principal in {'user', 'capsule/' + fabric.master_capsule_id}
                    or principal.startswith('first-party-ui:')
                ):
                    raise PermissionError(
                        'Only the user or main Rocko can request an application restart. '
                        'Sub-orchestrators may prepare and verify repairs, then report to Rocko to coordinate the restart.'
                    )
                return fabric.application_restart.request(check=payload.get('check', False), asked_by=(
                    principal.removeprefix('capsule/') if principal.startswith('capsule/') else None))
            _fields(payload, {'action', 'candidate_id', 'checkpoint_id'})
            if payload.get('action') != 'apply':
                raise ValueError('Use status, apply or restart for application source updates')
            return fabric.application_updates.request(context,
                _text(payload.get('candidate_id'), 'candidate_id'),
                _text(payload.get('checkpoint_id'), 'checkpoint_id'))
        except Exception as error:
            raise _translate(error, 'self_build.application_update') from None

    def self_build_status() -> ApplicationCapabilityStatus:
        available = fabric.self_build.available
        return ApplicationCapabilityStatus(
            "self_build.manage",
            "available" if available else "degraded",
            "ready" if available else "degraded",
            "qualified_with_limits",
            True,
            reason=(
                "Exact approval, sealed candidate preparation, H2 qualification, and "
                "independent review are composed; installed promotion remains native-guardian-owned"
                if available
                else "Gap assessment and proposal are available; H2 must be enabled for candidate preparation"
            ),
            build_id=fabric.build_id,
            instance_ids=(fabric.instance_id,),
            observed_at_unix_ns=max(time.time_ns(), 1),
            partial=not available,
        )

    def chat_status() -> ApplicationCapabilityStatus:
        from .live_primary_configuration import installation_message
        enabled = fabric.harness is not None and fabric.harness.runtime.worker is not None
        install = installation_message(fabric.harness.runtime.worker) if enabled else None
        return ApplicationCapabilityStatus(
            "orchestrators.chat",
            "degraded" if install else "available" if enabled else "unavailable",
            "not_installed" if install else "ready" if enabled else "deferred",
            "qualified_with_limits" if enabled and not install else "deferred",
            enabled,  # Saved replies and turn controls still work while an account awaits installation.
            partial=bool(install),
            reason=install or (
                "Capsule chat is bound to the canonical H1/H2 harness and the same "
                "mediated application-service registry used by remote clients; "
                "effectful tool calls pause for exact approval"
                if enabled
                else "Install and enable an optional model route to activate capsule chat"
            ),
            build_id=fabric.build_id,
            instance_ids=(fabric.instance_id,),
            observed_at_unix_ns=max(time.time_ns(), 1),
        )

    return (
        ApplicationServiceBinding('self_build.application_update', application_update,
                                  lambda: status('self_build.application_update')),
        ApplicationServiceBinding(
            "orchestrators.read", read, lambda: status("orchestrators.read")
        ),
        ApplicationServiceBinding(
            "orchestrators.plan", plan, lambda: status("orchestrators.plan")
        ),
        ApplicationServiceBinding(
            "orchestrators.manage", manage, lambda: status("orchestrators.manage")
        ),
        ApplicationServiceBinding("orchestrators.chat", chat, chat_status, chat_stream),
        ApplicationServiceBinding(
            "implementation.read", implementation, lambda: status("implementation.read")
        ),
        ApplicationServiceBinding(
            "history.read", history, lambda: status("history.read")
        ),
        ApplicationServiceBinding(
            "self_build.manage",
            self_build,
            self_build_status,
        ),
    )


__all__ = ["build_orchestrator_application_service_bindings"]
