"""Durable finite provider tool-call turns backed by the AR mediated-tool authority."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, replace
from threading import Lock
from types import MappingProxyType
from typing import Any, Protocol

from .harness_artifacts import ImmutableHarnessArtifact, MAX_HARNESS_ARTIFACT_BYTES
from .chat_reply import HOST_RECORD_PREFIX, MAX_REPLY_TOKENS, fit_message, budget_failure, changed_output_limit, output_limit, truncated_exchange, usable_partial
from . import log_detail
from .log_failure_note import note_failure
from .corrective_tool_schema import SOURCE_TOOL, SOURCE_VERSIONS, corrective_tool_id
from .chat_activity import activity_event, model_activity_identity
from .start_change import follow_up_label  # Source309a
from .research_final_answer import is_textual_tool_call
from .harness_event_store import HarnessEvent, HarnessEventSpec
from .harness_routing import HarnessRoutingBinding
from .mediated_tool_builtin import mediated_tool_invocation_for_binding, tool_discovery_version_for_binding
from .mediated_tool_contracts import (
    READ_ONLY_REFUSAL_CODE,
    MAX_MEDIATED_TOOL_RESULT_HEAD_BYTES,
    MEDIATED_TOOL_SCHEMA_VERSION,
    MediatedToolApprovalRequired,
    MediatedToolExecutionError,
    MediatedToolInvocation,
    MediatedToolInvalidArguments,
    MediatedToolReceipt,
    _routing_sha256,
)
from .mediated_tool_execution import MediatedToolExecutor
from .mediated_tool_registry import MediatedToolRegistry, provider_tool_name as _provider_tool_name
from .mediated_context_tools import context_read_definitions
from .mediated_context_rollover import (
    ROLLOVER_EVENT, RESULT_OVERFLOW_EVENT, POLICY_EVENT, READ_TOOL_ID, READ_TOOL_NAME, CURRENT_CONTEXT_VERSION,
    MAX_CHAT_RESULT_PAGES, RECALL_PAGE_CHARS,
    ContextRolloverCapacityError, create_projection, minimum_projection_rows, fresh_projection_rows,
    partial_fresh_projection_rows, failed_test_projection_rows, affected_source_projection_rows,
    encoded as context_encoded,
    projection_version,
    read_artifact as read_context_artifact,
    remember_shown_reader_ends, result_head_present, result_number_limit, store_tool_result_archive,
    validate_projection, without_result_heads,
)
from .model_provider import remember_prompt_count, send_shape  # ctxfit2
from .model_provider import (
    MAX_MODEL_MESSAGES,
    MAX_MODEL_REQUEST_BYTES,
    CancellationSignal,
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelMessage,
    ModelProviderError,
    ModelProviderCleanupError,
    ModelRequest,
    ModelResponseObservation,
    ModelRoute,
    ModelStreamEvent,
)
from .model_tool_contracts import ModelToolCall, ModelToolDefinition
from .route_call_line import route_call_class
from .model_cancellation import cancellation_deadline_unix_ns, raise_model_cancellation, model_cancellation_cause
from .model_request_context import (
    HTTP_CONTEXT_OVERHEAD_TOKENS, HTTP_STREAM_ALLOWANCE_BYTES, bytes_for, counted_overhead_tokens,
    encode_http_model_request, estimate_http_context_tokens, freeze_route_bytes_per_token,
    packing_http_body, route_bytes_per_token, tokens_for,
)
from .route_limits import DEFAULT_BYTES_PER_TOKEN, valid_bytes_per_token
from .model_context_budget import CountedRequestBudget, ContextCountReplayError, qualified_local_counter
from .native_cli_provider import NativeCliModelAdapter, _NativeCliTerminalFailure
from .operation_debug_log import OperationDebugLog, OperationDebugLogError, activity_detail
from .resource_governed_execution import GlobalResourceNativeProcessObserver, _retry_resource_cleanup
from .provider_failure_receipts import (
    RecordedModelExecutionCancelled, capture_provider_failure, request_context_need, restore_provider_failure,
)

# The plain provider error, and a CLI's own terminal report of the same kind of failure. The cancellation, cleanup and
# busy subclasses never replay.
_REPLAYABLE = (ModelProviderError, _NativeCliTerminalFailure)


MEDIATED_MODEL_TOOL_SCHEMA_VERSION = "1.0.0"
DEFAULT_MEDIATED_MODEL_TASK_BUDGET_SECONDS = 300
MAX_MEDIATED_MODEL_TURNS = 8
MAX_SUPPORTED_MEDIATED_MODEL_TURNS = 24
# Historical repository workers retain their own finite policy allowance.
MAX_REPOSITORY_AUTHOR_MODEL_TURNS = 12
MAX_WORKSPACE_EDIT_MODEL_TURNS = 12
LONG_WORK_PHASES = frozenset({"operation.workspace-edit.worker", "operation.orchestration.worker",
                              "operation.repository-author.worker", "operation.creative-effect.worker"})
MAX_MEDIATED_MODEL_TOTAL_TOOL_CALLS = 64
# Bounds on a runaway owner chat turn. They rise together: any one left behind would end the turn first.
# 1,740 s leaves a minute of the 1,800 s resource lease to close. Workers keep the limits above.
MAX_OWNER_CHAT_MODEL_TURNS = 48
MAX_OWNER_CHAT_TOOL_CALLS = 128
# Reserve the routed system message, one host note, and every possible assistant
# tool-call message and tool result before the final exchange.
CHAT_HISTORY_MAX_MESSAGES = MAX_MODEL_MESSAGES - 2 - (MAX_OWNER_CHAT_MODEL_TURNS - 1) - MAX_OWNER_CHAT_TOOL_CALLS
MAX_OWNER_CHAT_BUDGET_SECONDS = 1740
# Source307b: a workflow step's budget follows its catch-all and its lease (A1), up to a day; the chat bounds stay.
MAX_STEP_TASK_BUDGET_SECONDS = 24 * 3600
MAX_MEDIATED_MODEL_TOOL_RESULT_BYTES = 96 * 1024
_MIN_OVERFLOW_MESSAGE_BYTES = 2048
_RESULT_HEADS_DROPPED_EVENT = "mediated_model_turn.result_heads_dropped"
MIN_FRESH_RESULT_REPLY_TOKENS = 2048
# How many rate limits in a row one exchange waits out before a backup or a person should decide.
MAX_RATE_LIMIT_WAITS = 4
DEFAULT_MEDIATED_MODEL_CONTEXT_TOKENS = 32_768
MIN_MEDIATED_MODEL_CONTEXT_TOKENS = 512
MAX_MEDIATED_MODEL_CONTEXT_TOKENS = 2_097_152
MAX_MEDIATED_MODEL_TOOL_SCHEMA_BUDGET_BYTES = 192 * 1024
_DISCOVERY_TOOL_IDS = frozenset({"tool.catalog_page", "tool.schema"})

_OPAQUE_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


FINISH_REMINDERS = 2  # Source312a: how often one turn is held open by its finish check.


def mediated_model_turn_limit(binding: HarnessRoutingBinding) -> int:
    """Keep saved reservations exact; new edit tasks allow bounded repair turns."""
    if binding.policy_id == "agent-rocko.default" and binding.phase in LONG_WORK_PHASES:
        version = re.fullmatch(r"2\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", binding.policy_version)
        if version is not None and int(version.group(1)) >= 121:
            return MAX_SUPPORTED_MEDIATED_MODEL_TURNS  # What a Full auto chat already has.
    if (binding.policy_id == "agent-rocko.default"
            and binding.phase == "operation.workspace-edit.worker"):
        version = re.fullmatch(r"2\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", binding.policy_version)
        if version is not None and int(version.group(1)) >= 84:
            return MAX_WORKSPACE_EDIT_MODEL_TURNS
    if (binding.policy_id != "agent-rocko.default"
            or binding.phase != "operation.repository-author.worker"):
        return MAX_MEDIATED_MODEL_TURNS
    if binding.policy_version in {"2.34.0", "2.35.0", "2.36.0", "2.37.0", "2.38.0", "2.39.0", "2.40.0", "2.41.0", "2.42.0"}:
        return MAX_REPOSITORY_AUTHOR_MODEL_TURNS
    # Policies 2.43..2.57 actually reserved 8 turns; never backfill that saved gap.
    # A stable numeric 2.x gate avoids losing the allowance on the next policy bump.
    version = re.fullmatch(r"2\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", binding.policy_version)
    if version is not None and int(version.group(1)) >= 58:
        return MAX_REPOSITORY_AUTHOR_MODEL_TURNS
    return MAX_MEDIATED_MODEL_TURNS


CURRENT_HOST_FEEDBACK_VERSION = 10
# Source155 (auditor 190552): one place lists the accepted feedback versions, so a bump is one edit and can't half-happen.
_FEEDBACK_VERSIONS = tuple(range(1, CURRENT_HOST_FEEDBACK_VERSION + 1))
_TAIL_STATUS_FEEDBACK_VERSIONS = tuple(range(5, CURRENT_HOST_FEEDBACK_VERSION + 1))
# not_found and authorization can change within a request (a run appears, a grant arrives), so they are not here.
_PERMANENT_REFUSALS = frozenset({"invalid_request"})


def _exact_call_key(call) -> str:
    """G2 (Source152): one exact call, by its tool and canonical arguments."""
    return _sha256(_canonical_json([call.name, _plain_json(call.arguments)], name="tool call"))


def _recall_cap_note(host_note, counts, version):
    capped = [str(number) for number, count in counts.items() if count >= MAX_CHAT_RESULT_PAGES]
    if not capped:
        return host_note
    results = ", ".join(capped)
    if version == 45:  # Preserve saved model requests on replay.
        note = ("Four pages have been read or requested from result " + results
                + ". Use the facts already returned and say if a requested detail is missing.")
    else:
        note = (f"The four-page recall limit was reached for result {results}. "
                "Further reads of those results are closed. Other results and tools remain available.")
    return ModelMessage(host_note.role if host_note else "system",
                        (host_note.content + "\n" if host_note else "") + note)


def _permanent_refusal(error, *, conflicted: bool) -> str | None:
    """G2: the saved text of a refusal the same exact call cannot get past, or None."""
    try:
        detail = json.loads(error.failure_detail or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(detail, dict):
        return None
    if (detail.get("failure_class") in _PERMANENT_REFUSALS or error.code == READ_ONLY_REFUSAL_CODE
            or (error.code == "invalid_arguments" and not conflicted)):
        return str(detail.get("message") or error.code)[:400]
    return None


def host_feedback_version_for_binding(binding: HarnessRoutingBinding) -> int:
    """Keep newly started turns on older frozen catalogs byte-compatible."""
    discovery_version = tool_discovery_version_for_binding(binding)
    return (CURRENT_HOST_FEEDBACK_VERSION if discovery_version >= 98
            else 8 if discovery_version >= 92 else 7 if discovery_version >= 91 else 6)


def _task_budget_ns(value: Any) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 1 <= value <= MAX_STEP_TASK_BUDGET_SECONDS
        or not math.isfinite(value)
    ):
        raise ValueError(f"task_budget_seconds must be finite and between 1 and {MAX_STEP_TASK_BUDGET_SECONDS}")
    return int(value * 1_000_000_000)


def _thinking_failure() -> dict:
    """Slice 5 (e): the thinking_used_reply row's `failure` block when the step stops: the model's reply room (its
    reply tokens, the limit) went on thinking. Never raises."""
    try:
        from .log_failure import failure_fields
        return failure_fields(kind="resource", code="thinking_used_reply", limit="reply_tokens",
                              words="The model used its whole reply on thinking; the step stops here.")
    except Exception:
        return {}


class _TaskBudget:
    """One attached run: persisted wall deadline plus a monotonic bound.

    Approval waits and downtime consume the persisted allowance. Wall rollback
    fails closed; neither wall advances nor later rollback replenish allowance.
    This signal is cooperative and cannot interrupt arbitrary blocking code.
    """

    def __init__(
        self,
        cancellation: CancellationSignal | None,
        clock_ns: Callable[[], int],
        *,
        deadline_ns: int,
        observed_wall_ns: int,
        attached_wall_ns: int,
        attached_monotonic_ns: int,
        run_limits: Mapping[str, int] | None = None,
        feedback_started_ns: int = 0,
        feedback_parent_deadline_ns: int | None = None,
    ) -> None:
        self._observation_lock = Lock()
        self.explicit = cancellation
        self.run_limits = None if run_limits is None else MappingProxyType(dict(run_limits))
        self.feedback_started_ns = feedback_started_ns
        self.feedback_parent_deadline_ns = feedback_parent_deadline_ns
        self.clock_ns = clock_ns
        self.deadline_ns = deadline_ns
        self.wall_high_water_ns = max(observed_wall_ns, attached_wall_ns)
        self._held_ns = 0
        self._holds = 0
        # Source307b: the workflow's deadline as the step starts (re-read first, so earlier growth isn't credited
        # to it), and the step's lease (set by the runner), which a moving deadline renews.
        refresh = getattr(cancellation, "refresh_now", None)
        if refresh is not None:
            try:
                refresh()
            except Exception:
                pass
        self._parent_start_ns = cancellation_deadline_unix_ns(cancellation)
        self.lease = None
        self.monotonic_deadline_ns = (
            attached_monotonic_ns + max(0, deadline_ns - attached_wall_ns)
        )
        self.reason: str | None = (
            "clock_rollback" if attached_wall_ns < observed_wall_ns else None
        )
        # Source307b: set by the runner for a workflow step. At the deadline, progress extends instead of ending.
        self.extension_ns = 0
        self.extensions = 0
        self.persist_extension: Callable[[int, int, int], None] | None = None
        self._watch = None
        self._tools = 0
        self._failed_steps: list = []  # (step, error) pairs found under _observation_lock; _observe notes them after it.

    def attach_watch(self, watch) -> None:
        """Source307b: the current model call; the enclosing signals see it too (their hard-end grace)."""
        from .model_call_watch import attach_watch
        self._watch = watch
        attach_watch(self.explicit, watch)

    def tool_running(self) -> Callable[[], None]:
        """Source307b: a tool running at the deadline is progress; returns the call that ends it."""
        with self._observation_lock:
            self._tools += 1
        ended = False

        def done() -> None:
            nonlocal ended
            with self._observation_lock:
                if not ended:
                    ended = True
                    self._tools -= 1
        return done

    def _enclosed(self) -> bool:
        """Source307b (Codex): a step whose own deadline is at or past its enclosing hard end (the last step's share
        is often all the time left) doesn't end on its own deadline. The enclosing signal ends it: a call still
        streaming gets that end's quiet window once, then workflow_deadline."""
        parent = cancellation_deadline_unix_ns(self.explicit)
        return parent is not None and self.deadline_ns + self._held_ns >= parent

    def _progressing(self) -> bool:
        from .model_call_watch import streaming
        # Source320a: an own-tools job's watch has no call to stream; it progresses while its watch vouches for it.
        vouched = getattr(self._watch, "vouched", None)
        return self._tools > 0 or streaming(self._watch) or (vouched is not None and vouched() is True)

    def _extended(self, now_ns: int) -> bool:
        """Source307b: extend by the step's allowance while it progresses, never past the enclosing deadline (just
        re-read by _followed). The step's lease is renewed to cover it first; refused, only as far as the lease
        reaches. The extension is recorded before it counts; a failed record, or no lease, ends the step as before
        (fails closed)."""
        if (self.reason is not None or not self.extension_ns or self.persist_extension is None
                or self.lease is None):
            return False
        if not self._progressing():
            return False
        own = self.deadline_ns + self._held_ns
        extended = max(own, now_ns) + self.extension_ns
        parent = cancellation_deadline_unix_ns(self.explicit)
        if parent is not None:
            extended = min(extended, parent)
        if extended > now_ns:
            extended = self.lease.cover(extended)
        if extended <= now_ns:
            return False
        saved = extended - self._held_ns
        try:
            self.persist_extension(self.extensions + 1, now_ns, saved)
        except Exception as noted:
            self._failed_steps.append(("extension", noted))  # Noted by _observe, after the lock is released.
            return False
        self.extensions += 1
        self.monotonic_deadline_ns = time.monotonic_ns() + (extended - now_ns) - self._held_ns
        self.deadline_ns = saved
        return True

    @property
    def deadline_unix_ns(self) -> int:
        parent = cancellation_deadline_unix_ns(self.explicit)
        own = self.deadline_ns + self._held_ns
        return own if parent is None else min(own, parent)

    def hold_clock(self) -> Callable[[], None]:
        '''Stop spending this budget while a call waits for its route; returns the resume call.

        Only this run's in-memory allowance grows. The saved deadline does not change, so a restart
        counts the held time as spent, and the workflow deadline and Stop keep running.
        '''
        started_ns = time.monotonic_ns()
        with self._observation_lock:
            self._holds += 1
        resumed = False

        def resume() -> None:
            nonlocal resumed
            with self._observation_lock:
                if not resumed:
                    resumed = True
                    self._holds -= 1
                    self._held_ns += time.monotonic_ns() - started_ns
        return resume

    def _observe(self) -> None:
        # Serialize sampling with comparison so concurrent pollers cannot
        # mistake an older sample's delayed update for clock rollback.
        failed = None
        with self._observation_lock:
            now_ns = self.clock_ns()
            if now_ns < self.wall_high_water_ns:
                self.reason = self.reason or "clock_rollback"
            self.wall_high_water_ns = max(self.wall_high_water_ns, now_ns)
            if self._holds == 0 and (
                now_ns >= self.deadline_ns + self._held_ns
                or time.monotonic_ns() >= self.monotonic_deadline_ns + self._held_ns
            ) and not self._followed(now_ns) and not self._extended(now_ns) and not self._enclosed():
                self.reason = self.reason or "deadline_exhausted"
            if self._failed_steps:
                failed, self._failed_steps = self._failed_steps, []
        for step, cause in failed or ():
            if step == "extension":
                note_failure("mediated_model_turn.budget_extension_failed",
                             "The step's budget extension could not be saved; the step ends at its deadline.",
                             component="mediated_model_tool_runner",
                             error=cause, code="extension_not_saved")
            else:
                note_failure("mediated_model_turn.workflow_deadline_failed",
                             "The workflow's deadline could not be re-read when the step reached its own deadline; the step ends at its own deadline.",
                             component="mediated_model_tool_runner",
                             error=cause, code="workflow_deadline_unreadable")

    def _followed(self, now_ns: int) -> bool:
        """Source307b: at its own deadline a workflow step reads its workflow's deadline first. What the workflow
        gained since the step started (a pause: paused time counts against no limit) moves the step's deadline by
        the same amount. Its lease is renewed to cover that first; refused, the step goes only as far as the lease
        already reaches. In memory: after a restart the step counts from the deadline it reads then."""
        refresh = getattr(self.explicit, "refresh_now", None)
        if self.reason is not None or refresh is None or self._parent_start_ns is None or self.lease is None:
            return False  # a stopped step doesn't follow (nor renew its lease)
        try:
            refresh()
            parent = cancellation_deadline_unix_ns(self.explicit)
        except Exception as noted:
            self._failed_steps.append(("deadline", noted))  # Noted by _observe, after the lock is released.
            return False  # fails closed: the step ends at its own deadline
        if parent is None or parent <= self._parent_start_ns:
            return False
        grown, self._parent_start_ns = parent - self._parent_start_ns, parent
        effective = self.deadline_ns + self._held_ns
        moved = self.lease.cover(effective + grown) - effective
        if moved <= 0:
            return False
        self.deadline_ns += moved
        self.monotonic_deadline_ns += moved
        return (now_ns < self.deadline_ns + self._held_ns
                and time.monotonic_ns() < self.monotonic_deadline_ns + self._held_ns)

    def is_set(self) -> bool:
        self._observe()
        return bool(
            (self.explicit is not None and self.explicit.is_set())
            or self.reason is not None
        )

    def check(self, *, interrupted: ModelExecutionCancelled | None = None) -> None:
        self._observe()
        if interrupted is not None and interrupted.cancellation_reason == "host_stopping":
            # Preserve the cause already observed by the provider while still
            # checking a newer explicit Stop. A later deadline is not user intent.
            raise ModelExecutionCancelled(cancellation_reason=model_cancellation_cause(interrupted, self.explicit))
        if self.explicit is not None and self.explicit.is_set():
            raise_model_cancellation(self.explicit)
        if self.reason is not None:
            raise ModelProviderError("task_timeout", f"Task budget stopped: {self.reason}")


class MediatedModelToolTurnError(RuntimeError):
    """A bounded provider tool-call turn could not continue safely."""


class MediatedModelToolTurnIndeterminate(MediatedModelToolTurnError):
    """A provider exchange was prepared but has no durable observation."""


class _ContextRequestCapacityError(ModelProviderError):
    def __init__(self, message, excess_bytes):
        super().__init__("context_budget_exhausted", message)
        self.excess_bytes = excess_bytes


class MediatedModelTaskPreflightRefused(PermissionError):
    """Task permission refused before any fresh provider exchange."""

    code = "task_preflight_refused"


class MediatedModelToolStorageFailure(MediatedModelToolTurnError):
    """A saved host-storage failure, with no permission to repeat the exchange."""

    def __init__(self, code):
        self.code = code
        super().__init__("Prior harness storage step reached a durable failure: " + code)


_STORAGE_PHASES = frozenset({"provider_activity", "result_validation", "result_storage", "result_record"})


_STORAGE_SITES = frozenset({"unknown", "resource_broker", "harness_event_store",
                            "workflow_control_poll", "parent_workflow_control_poll"})


def _storage_failure_site(error):
    """Allowlisted host call sites only; never paths, SQL, locals or messages."""
    root = __file__.replace("\\", "/").rsplit("/", 1)[0] + "/"
    site = "unknown"
    control_site = None
    trace = error.__traceback__
    while trace is not None:
        code = trace.tb_frame.f_code
        filename = code.co_filename.replace("\\", "/")
        if filename.startswith(root):
            relative = filename[len(root):]
            if relative == "orchestration_workflow.py" and code.co_qualname == "_Cancellation.is_set":
                control_site = "workflow_control_poll"
            if (relative == "nested_workflow.py"
                    and code.co_qualname == "NestedWorkflows.cancellation.<locals>.Cancellation.is_set"):
                control_site = "parent_workflow_control_poll"
            if relative == "global_resource_broker.py":
                site = "resource_broker"
            elif relative == "harness_event_store.py":
                site = "harness_event_store"
        trace = trace.tb_next
    return control_site or site


def _storage_failure_code(value):
    if not isinstance(value, Mapping) or type(value.get("version")) is not int:
        raise ValueError("invalid harness storage failure receipt")
    version = value["version"]
    fields = {"version", "kind", "sqlite_code", "phase"}
    if version == 2:
        fields.add("site")
    if (set(value) != fields or version not in (1, 2) or value["kind"] != "sqlite"
            or version == 2 and (type(value["site"]) is not str or value["site"] not in _STORAGE_SITES)
            or type(value["phase"]) is not str or value["phase"] not in _STORAGE_PHASES
            or not (value["sqlite_code"] is None or
                    (type(value["sqlite_code"]) is int and 0 <= value["sqlite_code"] < 2**31))):
        raise ValueError("invalid harness storage failure receipt")
    return ("harness_storage_busy" if value["sqlite_code"] is not None
            and value["sqlite_code"] & 0xff == sqlite3.SQLITE_BUSY else "harness_storage_failed")


class MediatedModelToolTurnLimit(MediatedModelToolTurnError):
    """The finite provider turn or total tool-call limit was reached."""

    code = "tool_turn_limit"


class MediatedModelToolApprovalPending(MediatedModelToolTurnError):
    """A durable exact approval is required before this run can resume."""

    def __init__(
        self,
        invocation: MediatedToolInvocation,
        provider_call: ModelToolCall,
        *,
        turn: int,
    ) -> None:
        super().__init__("mediated model tool call requires exact approval")
        self.invocation = invocation
        self.provider_call = provider_call
        self.turn = turn


class ModelToolTurnExecutor(Protocol):
    route: ModelRoute

    def execute(
        self,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> ModelExecutionResult: ...


def mediated_tool_schema_reservation_bytes(
    provider: ModelToolTurnExecutor,
    *,
    max_output_tokens: int,
) -> int:
    """Return the ordinary schema-page target within the answer reserve.

    V6 may exceed this target for required schemas within the actual HTTP
    context capacity and the host's hard schema-byte bound.
    """

    if bool(getattr(provider, "native_tool_owner", False)):
        return 0
    from .model_context_budget import context_limit
    raw_context_tokens = context_limit(provider)
    context_tokens = (
        DEFAULT_MEDIATED_MODEL_CONTEXT_TOKENS
        if raw_context_tokens is None
        else raw_context_tokens
    )
    if (
        isinstance(context_tokens, bool)
        or not isinstance(context_tokens, int)
        or not MIN_MEDIATED_MODEL_CONTEXT_TOKENS
        <= context_tokens
        <= MAX_MEDIATED_MODEL_CONTEXT_TOKENS
    ):
        raise ValueError("provider context_tokens is outside its supported bound")
    if (
        isinstance(max_output_tokens, bool)
        or not isinstance(max_output_tokens, int)
        or max_output_tokens < 1
    ):
        raise ValueError("max_output_tokens must be positive")
    answer_limited_bytes = max(0, context_tokens - max_output_tokens - 256) * 3
    return min(
        MAX_MEDIATED_MODEL_TOOL_SCHEMA_BUDGET_BYTES,
        max(4 * 1024, int(context_tokens * 3 * 0.14)),
        answer_limited_bytes,
    )


def _request_size_parts(route, request, context_tokens, *, wire_allowance=0):
    images = [artifact_id for message in request.messages for artifact_id in message.image_artifact_ids]
    reserve = request.max_output_tokens + HTTP_CONTEXT_OVERHEAD_TOKENS
    if images:
        from .model_images import model_image_limits
        body = encode_http_model_request(route, request, image_content={
            artifact_id: {"type": "image_url", "image_url": {"url": ""}} for artifact_id in images})
        reserve += len(images) * model_image_limits(int(context_tokens), len(images))[1]
    else:
        body = packing_http_body(route, request, wire_allowance=wire_allowance)
    return len(body), reserve


def request_size_tokens(route, request, context_tokens, *, bytes_per_token=None, wire_allowance=0):
    """The estimated request size, including reply, framing and any image reserve."""
    body_bytes, reserve = _request_size_parts(route, request, context_tokens, wire_allowance=wire_allowance)
    rate = route_bytes_per_token(route) if bytes_per_token is None else bytes_per_token
    return tokens_for(body_bytes, rate) + reserve


def carry_request_size(refusal, error, fallback=None):
    """A refusal raised in place of a provider error keeps that error's request size (chat_model_backup reads it);
    `fallback` when the error had none."""
    size = getattr(error, "request_context_tokens", None)
    if size is None:
        size = fallback
    if size is not None:
        refusal.request_context_tokens = size
    if (need := request_context_need(error)) is not None:
        refusal.request_context_need = need
    return refusal


def _canonical_json(value: Any, *, name: str) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be finite JSON") from exc


def _plain_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain_json(item) for item in value]
    return value


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def archived_tool_body(raw, invocation_sha256):
    if len(raw) > MAX_HARNESS_ARTIFACT_BYTES:
        raise ValueError("tool result exceeds the archive byte limit")
    return context_encoded({
        "schema_version": MEDIATED_TOOL_SCHEMA_VERSION, "status": "succeeded",
        "result": json.loads(raw), "invocation_sha256": invocation_sha256,
    }).decode("utf-8")


def archive_tool_result(store, assistant, call, content, *, version):
    row = {"role": "tool", "tool_call_id": call.call_id, "content": content}
    return store_tool_result_archive(store, assistant.as_dict(), row, version=version)


def record_unarchived_tool_delivery(graph, terminal_hash, content, *, correlation_id):
    data = {"terminal_event_hash": terminal_hash, "content": content}
    graph.event_store.append_command(command_id="tool-delivery:" + terminal_hash, command=data,
        stream_id=graph.stream_id, stream_kind="operation", session=graph.session,
        operation_id=graph.operation_id, correlation_id=correlation_id,
        events=(HarnessEventSpec(event_type="mediated_model_turn.unarchived_delivery", payload=data),))


def bounded_tool_result_message(payload, envelope_bytes, receipt, *, body_oversized,
                                head_limit=MAX_MEDIATED_TOOL_RESULT_HEAD_BYTES, message_limit=None,
                                archived_result=None, read=None,
                                notice=None, body_sha256=None):
    if message_limit is None:
        message_limit = MAX_MEDIATED_MODEL_TOOL_RESULT_BYTES
    body = payload["result"]
    if body_oversized:
        text = body["text_head"].encode("utf-8")
        text_bytes = body["size_bytes"]
        envelope_bytes += text_bytes - len(context_encoded(body))
        body_sha256 = body["sha256"]
    else:
        text = (payload.get("failure", "").encode("utf-8") if body is None else context_encoded(body))
        text_bytes = len(text)
    execution = ("Tool execution succeeded." if receipt.status == "succeeded" else
                 "Tool was refused before execution." if receipt.decision == "deny" else
                 "Tool execution failed. Partial effects may have occurred.")
    overflow = {"envelope_bytes": envelope_bytes, "text_bytes": text_bytes, "head_bytes": 0,
                "execution": execution}
    if body_sha256 is not None:
        overflow["body_sha256"] = body_sha256
    if isinstance(body, dict) and type(body.get("ok")) is bool:
        overflow["result_ok"] = body["ok"]
    bounded = {**payload, "result": None, "result_overflow": overflow}
    if archived_result is not None:
        bounded["archived_result"] = archived_result
    if read is not None:
        overflow["read"] = read
    overflow["notice"] = notice or "The rest exceeded the tool result limit and could not be kept for paging."

    def encode_head(limit):
        head = text[:limit].decode("utf-8", errors="ignore")
        if head:
            bounded["result_head"] = head
        else:
            bounded.pop("result_head", None)
        overflow["head_bytes"] = len(head.encode("utf-8"))
        return context_encoded(bounded)

    low, high = 0, min(head_limit, len(text))
    message = encode_head(high)
    if len(message) <= message_limit:
        return message
    if "failure" in bounded:
        bounded["failure"] = None
        overflow["failure_truncated"] = True
    # Charge JSON escaping as well as UTF-8, without splitting a character.
    while low < high:
        middle = (low + high + 1) // 2
        if len(encode_head(middle)) <= message_limit:
            low = middle
        else:
            high = middle - 1
    return encode_head(low)


ROOM_MARGIN_TOKENS = 64  # thinkfit1: what the wire adds to a planned request (a thinking form, stream options).


def _hash_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()[:32]
    return f"{prefix}-{digest}"


def _decoded_calls(calls, definitions_by_name):
    """Source248 (proof 5): a model may send an object- or array-typed argument as JSON text; Sonnet sent `payload` so
    14 times in a row and each call was refused. Where the tool's own schema types a top-level property as object or
    array, and the value is text that parses to exactly that type, the parsed value is used. Anything else is left as
    sent, for the schema check to refuse. Returns the calls and, per call_id, the argument names decoded."""
    out, decoded = [], {}
    for call in calls:
        definition = definitions_by_name.get(call.name)
        properties = getattr(definition, "parameters", {}).get("properties") if definition is not None else None
        changed = {}
        if isinstance(properties, Mapping):
            for name, value in call.arguments.items():
                schema = properties.get(name)
                kind = schema.get("type") if isinstance(schema, Mapping) else None
                if kind not in ("object", "array") or not isinstance(value, str):
                    continue
                try:
                    parsed = json.loads(value)
                except (ValueError, RecursionError):
                    continue
                if isinstance(parsed, dict if kind == "object" else list):
                    changed[name] = parsed
        if changed:
            try:
                call = ModelToolCall(call.call_id, call.name, {**call.arguments, **changed}, call.thought_signature)
                decoded[call.call_id] = sorted(changed)
            except (TypeError, ValueError):
                pass  # The decoded form passes a call bound: keep the call as sent; the schema check refuses it.
        out.append(call)
    return tuple(out), decoded


@dataclass(frozen=True)
class MediatedModelToolBinding:
    provider_name: str
    tool_id: str
    tool_version: str
    definition_sha256: str


@dataclass(frozen=True)
class MediatedModelToolCatalog:
    catalog_sha256: str
    routing_receipt_sha256: str
    bindings: tuple[MediatedModelToolBinding, ...]
    definitions: tuple[ModelToolDefinition, ...]

    def __post_init__(self) -> None:
        for value, name in (
            (self.catalog_sha256, "catalog_sha256"),
            (self.routing_receipt_sha256, "routing_receipt_sha256"),
        ):
            if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
                raise ValueError(f"{name} must be lowercase SHA-256")
        if len(self.bindings) != len(self.definitions):
            raise ValueError("model tool catalog binding count differs")
        if tuple(item.provider_name for item in self.bindings) != tuple(
            item.name for item in self.definitions
        ):
            raise ValueError("model tool catalog definition order differs")
        if len({item.provider_name for item in self.bindings}) != len(self.bindings):
            raise ValueError("model tool provider names must be unique")

    @property
    def binding_by_provider_name(self) -> Mapping[str, MediatedModelToolBinding]:
        return MappingProxyType({item.provider_name: item for item in self.bindings})


def build_mediated_model_tool_catalog(
    executor: MediatedToolExecutor,
    binding: HarnessRoutingBinding,
) -> MediatedModelToolCatalog:
    """Project the exact role-visible AR registry into provider function schemas."""

    if not isinstance(executor, MediatedToolExecutor):
        raise TypeError("executor must be a MediatedToolExecutor")
    if not isinstance(binding, HarnessRoutingBinding):
        raise TypeError("binding must be a HarnessRoutingBinding")
    manifest = executor.registry.manifest(binding)
    catalog_sha256 = str(manifest["catalog_sha256"])
    projected: list[tuple[MediatedModelToolBinding, ModelToolDefinition]] = []
    for summary in manifest["tools"]:
        tool_id = str(summary["tool_id"])
        schema = executor.registry.schema(tool_id, binding)
        provider_name = _provider_tool_name(tool_id, catalog_sha256=catalog_sha256)
        model_definition = ModelToolDefinition(
            provider_name,
            str(schema["description"]),
            schema["argument_schema"],
        )
        projected.append(
            (
                MediatedModelToolBinding(
                    provider_name,
                    tool_id,
                    str(schema["version"]),
                    str(summary["definition_sha256"]),
                ),
                model_definition,
            )
        )
    projected.sort(key=lambda item: item[0].provider_name)
    names = [item[0].provider_name for item in projected]
    if len(set(names)) != len(names):
        raise MediatedModelToolTurnError(
            "canonical tool identifiers collide after provider-safe projection"
        )
    return MediatedModelToolCatalog(
        catalog_sha256,
        _routing_sha256(binding),
        tuple(item[0] for item in projected),
        tuple(item[1] for item in projected),
    )


@dataclass(frozen=True)
class MediatedModelToolWorkload:
    operation_id: str
    workload_id: str
    workload_attempt: int
    lease_id: str
    fencing_token: int

    def __post_init__(self) -> None:
        for value, name in (
            (self.operation_id, "operation_id"),
            (self.workload_id, "workload_id"),
            (self.lease_id, "lease_id"),
        ):
            if not isinstance(value, str) or _OPAQUE_ID.fullmatch(value) is None:
                raise ValueError(f"{name} must be a bounded opaque identifier")
        for value, name in (
            (self.workload_attempt, "workload_attempt"),
            (self.fencing_token, "fencing_token"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True)
class MediatedModelToolTurnOutcome:
    run_id: str
    turn_count: int
    tool_call_count: int
    final_result: ModelExecutionResult
    tool_receipts: tuple[MediatedToolReceipt, ...]
    transcript_sha256: str
    replayed: bool = False
    schema_version: str = MEDIATED_MODEL_TOOL_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != MEDIATED_MODEL_TOOL_SCHEMA_VERSION:
            raise ValueError("mediated model tool outcome schema_version is unsupported")
        if not isinstance(self.run_id, str) or _OPAQUE_ID.fullmatch(self.run_id) is None:
            raise ValueError("run_id must be a bounded opaque identifier")
        if (
            isinstance(self.turn_count, bool)
            or not isinstance(self.turn_count, int)
            or not 1 <= self.turn_count <= MAX_OWNER_CHAT_MODEL_TURNS
        ):
            raise ValueError("turn_count is outside its supported bound")
        if (
            isinstance(self.tool_call_count, bool)
            or not isinstance(self.tool_call_count, int)
            or not 0
            <= self.tool_call_count
            <= MAX_OWNER_CHAT_TOOL_CALLS
        ):
            raise ValueError("tool_call_count is outside its supported bound")
        if not isinstance(self.final_result, ModelExecutionResult):
            raise TypeError("final_result must be a ModelExecutionResult")
        if self.final_result.tool_calls:
            raise ValueError("final_result cannot request another tool call")
        if not isinstance(self.tool_receipts, tuple) or any(
            not isinstance(item, MediatedToolReceipt) for item in self.tool_receipts
        ):
            raise TypeError("tool_receipts must be a tuple of MediatedToolReceipt values")
        if len(self.tool_receipts) != self.tool_call_count:
            raise ValueError("tool receipt count differs from tool_call_count")
        if (
            not isinstance(self.transcript_sha256, str)
            or _SHA256.fullmatch(self.transcript_sha256) is None
        ):
            raise ValueError("transcript_sha256 must be lowercase SHA-256")
        if not isinstance(self.replayed, bool):
            raise TypeError("replayed must be boolean")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "turn_count": self.turn_count,
            "tool_call_count": self.tool_call_count,
            "final_result": self.final_result.as_dict(),
            "tool_receipts": [item.as_dict() for item in self.tool_receipts],
            "transcript_sha256": self.transcript_sha256,
            "replayed": self.replayed,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "MediatedModelToolTurnOutcome":
        if not isinstance(value, Mapping):
            raise TypeError("mediated model tool outcome must be an object")
        fields = dict(value)
        expected = {
            "schema_version",
            "run_id",
            "turn_count",
            "tool_call_count",
            "final_result",
            "tool_receipts",
            "transcript_sha256",
            "replayed",
        }
        if set(fields) != expected:
            raise ValueError("mediated model tool outcome has incorrect fields")
        fields["final_result"] = ModelExecutionResult.from_dict(fields["final_result"])
        receipts = fields["tool_receipts"]
        if not isinstance(receipts, Sequence) or isinstance(
            receipts, (str, bytes, bytearray)
        ):
            raise TypeError("mediated model tool receipts must be an array")
        fields["tool_receipts"] = tuple(
            MediatedToolReceipt(**dict(item)) for item in receipts
        )
        return cls(**fields)


def _journal_reply(event_store, owner, digest):
    event = event_store.read_event_by_hash(owner.stream_id, digest)
    if (event is None or event.event_type != "mediated_model_turn.reply_text"
            or event.correlation_id != owner.correlation_id or event.sequence >= owner.sequence):
        raise MediatedModelToolTurnIndeterminate("missing journaled chat answer")
    return event.payload


def read_chat_outcome(event, artifact_store, event_store, *, legacy_bound=None):
    """Read a completed tool run, including its bounded journal fallback when the blob store was full."""
    payload = event.payload
    if "inline_outcome" in payload:
        document = dict(payload["inline_outcome"])
        receipts = []
        for digest, replayed in document.pop("receipt_hashes"):
            terminal = event_store.read_event_by_hash(event.stream_id, digest)
            if terminal is None or terminal.sequence >= event.sequence:
                raise MediatedModelToolTurnIndeterminate("missing terminal receipt for saved chat outcome")
            receipts.append(MediatedToolExecutor._receipt_from_terminal(terminal, replayed=replayed).as_dict())
        document["tool_receipts"] = receipts
        reply = _journal_reply(event_store, event, document.pop("reply_text_event"))
        document["final_result"] = {**document["final_result"], "content": reply["content"]}
        content = _canonical_json(document, name="inline chat outcome")
    else:
        artifact = ImmutableHarnessArtifact(**dict(payload["outcome_artifact"]))
        if legacy_bound is not None and artifact.media_type != "application/vnd.agent-rocko.large-chat-outcome+json":
            if artifact.size_bytes > legacy_bound:
                raise ValueError("source outcome exceeds its evidence bound")
        content = artifact_store.read(artifact)
    if _sha256(content) != payload["outcome_sha256"]:
        raise MediatedModelToolTurnIndeterminate("completed model tool outcome hash differs")
    outcome = MediatedModelToolTurnOutcome.from_dict(json.loads(content))
    if "inline_outcome" in payload:
        outcome = replace(outcome, final_result=replace(outcome.final_result, chat_archive_failed=reply["archive_failed"]))
    return outcome


def read_observed_result(event, graph, *, chat_reply):
    payload = event.payload
    archive_failed = False
    if chat_reply and "inline_result" in payload:
        document = dict(payload["inline_result"])
        reply = _journal_reply(graph.event_store, event, document.pop("reply_text_event"))
        document["content"] = reply["content"]
        archive_failed = reply["archive_failed"]
        content = _canonical_json(document, name="inline chat result")
    else:
        artifact = ImmutableHarnessArtifact(**dict(payload["result_artifact"]))
        content = graph.artifact_store.read(artifact)
    if _sha256(content) != payload["result_sha256"]:
        raise MediatedModelToolTurnIndeterminate("observed provider result hash differs")
    effort = payload.get("wire_reasoning_effort")
    if effort is not None and (not isinstance(effort, str) or effort not in {"none", "low", "medium", "high", "max"}):
        raise MediatedModelToolTurnIndeterminate("observed provider reasoning level is invalid")
    return replace(ModelExecutionResult.from_dict(json.loads(content)), chat_archive_failed=archive_failed,
                   wire_reasoning_effort=effort)


def mediated_provider(provider):
    """The executor the mediated runner calls: a CLI adapter that does not own its tools is bound host-only."""
    return (provider.bind_mediated() if isinstance(provider, NativeCliModelAdapter)
            and not provider.native_tool_owner else provider)


def logged_failure(error, cancellation) -> dict:
    """STEP1-D (D1, F11): the failure block the executor's own harness.tool.failed row declared for a failed call: the
    same function (mediated_tool_execution._service_failure) on the same error (the cause the executor raised its
    MediatedToolExecutionError from). {} when there is none (a refusal before the handler); never raises."""
    try:
        cause = getattr(error, "__cause__", None)
        if cause is None:
            return {}
        from .mediated_tool_execution import _service_failure
        block = _service_failure(cause, cancellation).get("failure")
        return dict(block) if isinstance(block, dict) else {}
    except Exception:
        return {}


# C4: the fixed words of a local-window refusal's counted row (no request text, no numbers beyond its own fields).
_WINDOW_WORDS = {
    "first": "The step does not fit this local model's window for one sequence; no model call was made.",
    "later": "The step's history no longer fits this local model's window for one sequence, even archived.",
    "send": "The request did not fit this local model's window for one sequence when it was sent.",
}


class MediatedModelToolTurnRunner:
    """Run finite provider/tool turns with durable provider replay suppression."""

    retry_governor = None
    chat_reply = False  # Enabled by the chat and notification dispatcher only.
    tool_trace = ()  # Wave 15: filled by run(); read by the chat turn's backup lesson.
    _calls_sent = 0  # Source337a R1: calls this runner sent in this process; a turn rebuilt from its record sends none.

    def __init__(
        self,
        provider: ModelToolTurnExecutor,
        tool_executor: MediatedToolExecutor,
        routing_binding: HarnessRoutingBinding,
        workload: MediatedModelToolWorkload,
        *,
        debug_log: OperationDebugLog | None = None,
        max_turns: int = MAX_MEDIATED_MODEL_TURNS,
        max_total_tool_calls: int = MAX_MEDIATED_MODEL_TOTAL_TOOL_CALLS,
        task_budget_seconds: int | float = DEFAULT_MEDIATED_MODEL_TASK_BUDGET_SECONDS,
        task_budget_extension_seconds: int | None = None,
        recent_tool_ids: Callable[[], Sequence[str]] | None = None,
        required_tool_ids: Sequence[str] = (),
        provider_preflight: Callable[[int], None] | None = None,
        base_evidence_reply_budget: bool = False,
        workflow_completion: bool = False,
        work_state=None,
        project_patch=None,
    ) -> None:
        if not hasattr(provider, "route") or not callable(getattr(provider, "execute", None)):
            raise TypeError("provider must expose a route and execute method")
        if not isinstance(provider.route, ModelRoute):
            raise TypeError("provider route must be a ModelRoute")
        if not isinstance(tool_executor, MediatedToolExecutor):
            raise TypeError("tool_executor must be a MediatedToolExecutor")
        if not isinstance(routing_binding, HarnessRoutingBinding):
            raise TypeError("routing_binding must be a HarnessRoutingBinding")
        if provider.route != routing_binding.route:
            raise ValueError("provider route differs from the exact routing binding")
        if not isinstance(workload, MediatedModelToolWorkload):
            raise TypeError("workload must be a MediatedModelToolWorkload")
        if type(max_turns) is not int or not 1 <= max_turns <= MAX_OWNER_CHAT_MODEL_TURNS:
            raise ValueError("max_turns is outside its supported bound")
        if type(max_total_tool_calls) is not int or not 1 <= max_total_tool_calls <= MAX_OWNER_CHAT_TOOL_CALLS:
            raise ValueError("max_total_tool_calls is outside its supported bound")
        if debug_log is not None and not isinstance(debug_log, OperationDebugLog):
            raise TypeError("debug_log must be an OperationDebugLog or null")
        if recent_tool_ids is not None and not callable(recent_tool_ids):
            raise TypeError("recent_tool_ids must be a callable or null")
        if provider_preflight is not None and not callable(provider_preflight):
            raise TypeError("provider_preflight must be a callable or null")
        if type(base_evidence_reply_budget) is not bool:
            raise TypeError("base_evidence_reply_budget must be boolean")
        self.base_evidence_reply_budget = base_evidence_reply_budget
        if type(workflow_completion) is not bool:
            raise TypeError("workflow_completion must be boolean")
        self.workflow_completion = workflow_completion
        # Source312a: asked when the model gives an answer with no tool call. Text back means the turn is not
        # finished yet: the text is given to the model as a host note and the turn goes on (FINISH_REMINDERS at most).
        self.finish_check = None  # Set by the composer of a result turn: a callable giving text or None.
        self._host_asked_on_page = frozenset()  # Source343a: the running run's saved host-asked tools (required).
        self.work_state = work_state
        self.project_patch = project_patch  # Source186: workflow_id -> the saved project patch, or None.
        self.provider_preflight = provider_preflight
        self.recent_tool_ids = recent_tool_ids
        self.provider = mediated_provider(provider)
        self.tool_executor = tool_executor
        self.routing_binding = routing_binding
        self.workload = workload
        self.debug_log = debug_log
        self.max_turns = max_turns
        self.max_total_tool_calls = max_total_tool_calls
        self.task_budget_ns = _task_budget_ns(task_budget_seconds)
        # Source307b: a workflow step's allowance; at its budget, progress extends it by this much.
        self.task_budget_extension_ns = (0 if task_budget_extension_seconds is None
                                         else _task_budget_ns(task_budget_extension_seconds))
        self.catalog = build_mediated_model_tool_catalog(
            tool_executor,
            routing_binding,
        )
        self.required_tool_ids = tuple(self._validated_preferred_tool_ids(required_tool_ids))
        self.native_tool_owner = bool(
            getattr(provider, "native_tool_owner", False)
        )
        from .model_context_budget import context_limits
        limits = context_limits(provider)
        raw_context_tokens = limits.limit
        # Source273: two numbers, never one doing both jobs. context_tokens is what a call fills (packing, schema and
        # tool pages, reply sizing); context_ceiling is what the route accepts (whether a request fits). Both are
        # read once here, so a report arriving mid-turn applies from the next turn. Whether the route reported is
        # kept as such: a report equal to the working size still caps a later working-size write.
        self._reported_ceiling = limits.ceiling if limits.reported else None
        self._frozen_limits = limits  # Source273: compared before each request (_limits_narrowed).
        self._wire_allowance = (0 if self._bytes_per_token == DEFAULT_BYTES_PER_TOKEN
                                else HTTP_STREAM_ALLOWANCE_BYTES)
        if self.native_tool_owner:
            self.context_tokens = None
        else:
            self.context_tokens = (
                DEFAULT_MEDIATED_MODEL_CONTEXT_TOKENS
                if raw_context_tokens is None
                else raw_context_tokens
            )
            if (
                isinstance(self.context_tokens, bool)
                or not isinstance(self.context_tokens, int)
                or not MIN_MEDIATED_MODEL_CONTEXT_TOKENS
                <= self.context_tokens
                <= MAX_MEDIATED_MODEL_CONTEXT_TOKENS
            ):
                raise ValueError("provider context_tokens is outside its supported bound")
        self.last_tool_visibility: Mapping[str, Any] | None = None
        self._context_read_definitions = context_read_definitions()
        self._context_read_definition = self._context_read_definitions[1]

    @property
    def context_tokens(self):
        """Source273: the working size every packing and sizing decision reads: what was set, but never above a
        reported ceiling, so no later write can pack past what the route accepts (fail closed)."""
        value = getattr(self, "_context_tokens", None)
        if self._reported_ceiling is None or type(value) is not int:
            return value
        return min(value, self._reported_ceiling)

    @context_tokens.setter
    def context_tokens(self, value):
        self._context_tokens = value

    @property
    def context_ceiling(self):
        """Source273: what the route accepts: the reported ceiling from the init snapshot whenever the route reported
        one (even one equal to the working size), otherwise the working size itself, which is then also the ceiling
        (context_limits). A later change of context_tokens never moves a reported ceiling: a working size written
        above it is clamped there (context_tokens), and requests past it are refused."""
        if self.context_tokens is None:
            return None
        return int(self.context_tokens) if self._reported_ceiling is None else self._reported_ceiling

    @property
    def _bytes_per_token(self):
        return route_bytes_per_token(self.provider.route, getattr(self.provider, "limits_scope", None))

    def _context_bytes(self, tokens):
        return bytes_for(tokens, self._bytes_per_token)

    def _estimate_tokens(self, body, output_tokens):
        return estimate_http_context_tokens(body, output_tokens, bytes_per_token=self._bytes_per_token)

    def _budget_body(self, request):
        return packing_http_body(self.provider.route, request, wire_allowance=self._wire_allowance)

    def _request_context_excess(self, request, raw, counted_budget):
        """Measure request overflow in the same byte units used for projection."""
        ceiling = int(self.context_ceiling) if counted_budget is None else counted_budget.ceiling
        size = len(raw)
        wire_excess = size - MAX_MODEL_REQUEST_BYTES
        if counted_budget is not None and wire_excess > 0:
            # The counted admission path skips token counting past the wire limit.
            return wire_excess
        count = counted_budget.count(request) if counted_budget is not None else None
        if count is not None:
            excess_tokens = count + request.max_output_tokens + counted_overhead_tokens(ceiling) - ceiling
            return self._context_bytes(excess_tokens)
        return max(wire_excess,
                   size - self._context_bytes(ceiling - request.max_output_tokens - HTTP_CONTEXT_OVERHEAD_TOKENS))

    def _limits_narrowed(self):
        """Source273: whether the route's configured limit or ceiling narrowed since this runner froze them. Checked
        before each request: counted turns also check it in their budget, but estimated ones (the Claude SDK's) would
        otherwise send at numbers the route no longer accepts."""
        from .model_context_budget import _narrowed, context_limits
        live = context_limits(self.provider)
        return (_narrowed(self._frozen_limits.configured, live.configured)
                or _narrowed(self._frozen_limits.ceiling, live.ceiling))

    @staticmethod
    def _validated_run_limits(value):
        fields = {"max_turns", "max_total_tool_calls", "feedback_version"}
        if (not isinstance(value, Mapping) or set(value) != fields
                or any(type(value[key]) is not int for key in fields)
                or value["feedback_version"] not in _FEEDBACK_VERSIONS
                or not 1 <= value["max_turns"] <= MAX_OWNER_CHAT_MODEL_TURNS
                or not 1 <= value["max_total_tool_calls"] <= MAX_OWNER_CHAT_TOOL_CALLS):
            raise MediatedModelToolTurnIndeterminate("invalid saved model/tool limits")
        return dict(value)

    def _validated_preferred_tool_ids(self, value):
        visible = {binding.tool_id for binding in self.catalog.bindings}
        if (not isinstance(value, (list, tuple)) or len(value) > 12
                or any(not isinstance(tool, str) or tool not in visible for tool in value)
                or len(set(value)) != len(value)):
            raise MediatedModelToolTurnIndeterminate("invalid saved tool preferences")
        return list(value)

    def _initial_tool_preferences(self):
        # Only IDs influence ranking. Current routed definitions are authoritative,
        # including after a role/catalog change. Never import a saved schema body.
        by_name = {binding.provider_name: binding.tool_id for binding in self.catalog.bindings}
        visible = {binding.tool_id for binding in self.catalog.bindings}
        selected = []
        for tool in self.recent_tool_ids():
            tool = by_name.get(tool, tool)
            if tool in visible and tool not in _DISCOVERY_TOOL_IDS and tool not in selected:
                selected.append(tool)
                if len(selected) == 12:
                    break
        return selected

    def _completion_tool_page_available(self):
        # Only composition of a validated notice supplies this signal.
        # User text and generic Full auto grants are not completion intent.
        return (self.workflow_completion and not self.native_tool_owner
                and self.routing_binding.phase == "chat"
                and any(row.tool_id == "application.orchestrators.read"
                        for row in self.catalog.bindings))

    def _host_asked_tool_ids(self):
        # Source343a: the tools the host itself tells the model to call in this turn, from the host's own state (the
        # finish check's, never words in a message). Read once, when the run's policy is fixed, and saved there, so a
        # resumed run shows exactly what it showed. Only tools of this routed catalog; discovery is always shown.
        asked = getattr(self.finish_check, "host_asked_tool_ids", None)
        if not callable(asked):
            return []
        try:
            tool_ids = tuple(asked())
        except Exception as noted:
            note_failure("mediated_model_turn.host_asked_tools_failed",
                         "The tools the host asks for could not be read; none were put on the model's tool page for this run.",
                         component="mediated_model_tool_runner",
                         error=noted, code="host_asked_unreadable")
            return []  # A check that can't be read never changes a page.
        visible = {binding.tool_id for binding in self.catalog.bindings}
        return [tool for tool in dict.fromkeys(tool_ids)
                if isinstance(tool, str) and tool in visible and tool not in _DISCOVERY_TOOL_IDS][:12]

    def _context_policy_version(self, events, base_request_sha256):
        marker = self._single_event(events, POLICY_EVENT)
        if marker is None:
            return 1
        version = marker.payload.get("context_version")
        if type(version) is not int or version not in (2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46):
            raise MediatedModelToolTurnIndeterminate("unsupported context policy version")
        expected = {**self._budget_binding(base_request_sha256),
                    "workload_id": self.workload.workload_id,
                    "workload_attempt": self.workload.workload_attempt,
                    "context_version": version,
                    "read_tool_definition_sha256": self._context_read_definitions[version].definition_sha256}
        if version >= 20 and self.required_tool_ids:
            expected["required_tool_ids"] = list(self.required_tool_ids)
        if "run_limits" in marker.payload:
            expected["run_limits"] = self._validated_run_limits(marker.payload["run_limits"])
        if "empty_response_retries" in marker.payload:
            retry_limit = marker.payload["empty_response_retries"]
            if type(retry_limit) is not int or retry_limit not in (0, 1):
                raise MediatedModelToolTurnIndeterminate("invalid saved empty-response retry limit")
            expected["empty_response_retries"] = retry_limit
        if "response_format_retries" in marker.payload:
            retry_limit = marker.payload["response_format_retries"]
            if type(retry_limit) is not int or retry_limit not in (0, 1):
                raise MediatedModelToolTurnIndeterminate("invalid saved response-format retry limit")
            expected["response_format_retries"] = retry_limit
        if "decode_string_arguments" in marker.payload:
            value = marker.payload["decode_string_arguments"]
            if type(value) is not int or value != 1:
                raise MediatedModelToolTurnIndeterminate("invalid saved argument-decoding policy")
            expected["decode_string_arguments"] = 1
        if "transient_provider_retries" in marker.payload:
            value = marker.payload["transient_provider_retries"]
            if (type(value) is not int or value != 1 or self.native_tool_owner
                    or getattr(self.provider, "host_only_exchange", False) is not True):
                raise MediatedModelToolTurnIndeterminate("invalid saved transient retry policy")
            expected["transient_provider_retries"] = value
        if "public_research_complete_tools" in marker.payload:
            value = marker.payload["public_research_complete_tools"]
            if (type(value) is not int or value != 1 or self.native_tool_owner
                    or self.routing_binding.phase != "operation.public-research.worker"):
                raise MediatedModelToolTurnIndeterminate("invalid saved complete research tools policy")
            expected["public_research_complete_tools"] = value
        if "public_research_final_format" in marker.payload:
            value = marker.payload["public_research_final_format"]
            if (type(value) is not int or value not in (1, 2, 3) or self.native_tool_owner
                    or self.routing_binding.phase != "operation.public-research.worker"):
                raise MediatedModelToolTurnIndeterminate("invalid saved public-research final-format policy")
            expected["public_research_final_format"] = value
        if "workspace_edit_final_format" in marker.payload:
            value = marker.payload["workspace_edit_final_format"]
            if (type(value) is not int or value != 1 or self.native_tool_owner
                    or self.routing_binding.phase != "operation.workspace-edit.worker"):
                raise MediatedModelToolTurnIndeterminate("invalid saved workspace completion-format policy")
            expected["workspace_edit_final_format"] = value
        if "request_target" in marker.payload:
            target = marker.payload["request_target"]
            exact = {"provider_id": self.provider.route.provider_id, "requested_model": self.provider.route.model}
            if (not isinstance(target, Mapping) or dict(target) != exact or version < 17
                    or self.native_tool_owner):
                raise MediatedModelToolTurnIndeterminate("saved request target differs from the current route")
            expected["request_target"] = exact
        if "same_target_cas_batch_feedback" in marker.payload:
            value = marker.payload["same_target_cas_batch_feedback"]
            if type(value) is not int or value != 1 or self.native_tool_owner:
                raise MediatedModelToolTurnIndeterminate("invalid saved CAS-batch feedback policy")
            expected["same_target_cas_batch_feedback"] = 1
        if "promoted_schema_ceiling" in marker.payload:
            value = marker.payload["promoted_schema_ceiling"]
            if type(value) is not int or value != 1 or version < 46 or self.native_tool_owner:
                raise MediatedModelToolTurnIndeterminate("invalid saved promoted-schema ceiling policy")
            expected["promoted_schema_ceiling"] = value
        if "preferred_tool_ids" in marker.payload:
            expected["preferred_tool_ids"] = self._validated_preferred_tool_ids(marker.payload["preferred_tool_ids"])
        if "ordered_tool_preferences" in marker.payload:
            value = marker.payload["ordered_tool_preferences"]
            if (type(value) is not int or value != 1 or self.native_tool_owner
                    or self.routing_binding.phase != "chat" or not expected.get("preferred_tool_ids")):
                raise MediatedModelToolTurnIndeterminate("invalid saved ordered tool preferences")
            expected["ordered_tool_preferences"] = 1
        if "context_sized_tool_preferences" in marker.payload:
            value = marker.payload["context_sized_tool_preferences"]
            if (type(value) is not int or value != 1 or self.native_tool_owner
                    or self.routing_binding.phase != "chat" or not expected.get("preferred_tool_ids")
                    or expected.get("ordered_tool_preferences") != 1):
                raise MediatedModelToolTurnIndeterminate("invalid saved context-sized tool preferences")
            expected["context_sized_tool_preferences"] = 1
        if "completion_tool_page" in marker.payload:
            value = marker.payload["completion_tool_page"]
            if (type(value) is not int or value != 1 or version < 35
                    or not self._completion_tool_page_available()
                    or "application.orchestrators.read" not in expected.get("preferred_tool_ids", ())):
                raise MediatedModelToolTurnIndeterminate("invalid saved completion tool-page policy")
            expected["completion_tool_page"] = value
        if "completion_tool_history" in marker.payload:
            value = marker.payload["completion_tool_history"]
            if type(value) is not int or value != 1 or expected.get("completion_tool_page") != 1:
                raise MediatedModelToolTurnIndeterminate("invalid saved completion tool-history policy")
            expected["completion_tool_history"] = value
        if "host_asked_tool_ids" in marker.payload:  # Source343a
            value = marker.payload["host_asked_tool_ids"]
            if (version < 36 or self.native_tool_owner or not isinstance(value, list) or not value
                    or set(value) & _DISCOVERY_TOOL_IDS):
                raise MediatedModelToolTurnIndeterminate("invalid saved host-asked tools")
            expected["host_asked_tool_ids"] = self._validated_preferred_tool_ids(value)
        if "recent_schema_page_bytes" in marker.payload:
            page = marker.payload["recent_schema_page_bytes"]
            if ("preferred_tool_ids" not in marker.payload or type(page) is not int
                    or page not in (24 * 1024, 32 * 1024)):
                raise MediatedModelToolTurnIndeterminate("invalid saved recent-schema page limit")
            expected["recent_schema_page_bytes"] = page
        if "fresh_result_reply_budget" in marker.payload:
            if (type(marker.payload["fresh_result_reply_budget"]) is not int
                    or marker.payload["fresh_result_reply_budget"] not in (1, 2, 3, 4, 5, 6, 7) or version < 13
                    or (marker.payload["fresh_result_reply_budget"] in (4, 5, 6, 7) and version < 32)
                    or (marker.payload["fresh_result_reply_budget"] == 7 and version < 35)
                    or self.native_tool_owner or isinstance(self.provider, NativeCliModelAdapter)):
                raise MediatedModelToolTurnIndeterminate("invalid saved fresh-result reply budget")
            expected["fresh_result_reply_budget"] = marker.payload["fresh_result_reply_budget"]
        if "reader_reply_floor_commit" in marker.payload:
            value = marker.payload["reader_reply_floor_commit"]
            if (type(value) is not int or value != 1 or version < 13
                    or self.native_tool_owner or isinstance(self.provider, NativeCliModelAdapter)):
                raise MediatedModelToolTurnIndeterminate("invalid saved reader reply-ceiling budget")
            expected["reader_reply_floor_commit"] = 1
        if "final_answer_context" in marker.payload:
            if (type(marker.payload["final_answer_context"]) is not int
                    or marker.payload["final_answer_context"] != 1 or version < 32
                    or self.native_tool_owner or isinstance(self.provider, NativeCliModelAdapter)):
                raise MediatedModelToolTurnIndeterminate("invalid saved final-answer context policy")
            expected["final_answer_context"] = 1
        if "base_evidence_reply_budget" in marker.payload:
            if (type(marker.payload["base_evidence_reply_budget"]) is not int
                    or marker.payload["base_evidence_reply_budget"] != 1
                    or expected.get("fresh_result_reply_budget") not in (1, 2, 3, 4, 5, 6, 7)
                    or not self.base_evidence_reply_budget):
                raise MediatedModelToolTurnIndeterminate("invalid saved base-evidence reply budget")
            expected["base_evidence_reply_budget"] = 1
        if "paged_public_repair_evidence" in marker.payload:
            value = marker.payload["paged_public_repair_evidence"]
            if (type(value) is not int or value not in (1, 2) or version < 33
                    or expected.get("base_evidence_reply_budget") != 1
                    or self.routing_binding.phase != "operation.public-research.worker"
                    or self.native_tool_owner or isinstance(self.provider, NativeCliModelAdapter)):
                raise MediatedModelToolTurnIndeterminate("invalid saved public-repair paging policy")
            expected["paged_public_repair_evidence"] = value
        if "exact_context_first" in marker.payload:
            if (type(marker.payload["exact_context_first"]) is not int
                    or marker.payload["exact_context_first"] != 1 or version < 35
                    or self.routing_binding.phase != "operation.workspace-edit.worker"
                    or self.native_tool_owner or isinstance(self.provider, NativeCliModelAdapter)
                    or tool_discovery_version_for_binding(self.routing_binding) < 78):
                raise MediatedModelToolTurnIndeterminate("invalid saved exact-context fitting policy")
            expected["exact_context_first"] = 1
        if "rendered_prompt_reply_budget" in marker.payload:
            if (type(marker.payload["rendered_prompt_reply_budget"]) is not int
                    or marker.payload["rendered_prompt_reply_budget"] != 1
                    or expected.get("fresh_result_reply_budget") not in (1, 2, 3, 4, 5, 6, 7)
                    or self.native_tool_owner or isinstance(self.provider, NativeCliModelAdapter)):
                raise MediatedModelToolTurnIndeterminate("invalid saved rendered-prompt reply budget")
            expected["rendered_prompt_reply_budget"] = 1
        if "counted_context_budget" in marker.payload:
            value = marker.payload['counted_context_budget']
            if (type(value) is not int or value != 1 or version < 35
                    or self.native_tool_owner or isinstance(self.provider, NativeCliModelAdapter)
                    or self.provider.route.privacy != 'local_only'
                    or not callable(getattr(self.provider, 'measure_prompt_tokens', None))
                    or not 512 <= int(self.context_tokens) <= 32768):
                raise MediatedModelToolTurnIndeterminate('invalid saved counted-context policy')
            expected['counted_context_budget'] = 1
        if "fit_leading_tool_schema" in marker.payload:
            value = marker.payload["fit_leading_tool_schema"]
            if (type(value) is not int or value not in (1, 2, 3) or version < 13
                    or (value == 3 and self.routing_binding.phase != "operation.workspace-edit.worker")
                    or self.native_tool_owner or isinstance(self.provider, NativeCliModelAdapter)):
                raise MediatedModelToolTurnIndeterminate("invalid saved leading-schema policy")
            expected["fit_leading_tool_schema"] = value
        if "schema_lookup_choices" in marker.payload:
            value = marker.payload["schema_lookup_choices"]
            expected_value = 2 if isinstance(self.provider, NativeCliModelAdapter) else 1
            if (type(value) is not int or value != expected_value or version < 13
                    or self.native_tool_owner):
                raise MediatedModelToolTurnIndeterminate("invalid saved schema-lookup choices policy")
            expected["schema_lookup_choices"] = value
        if "corrective_tool_schema" in marker.payload:
            value = marker.payload["corrective_tool_schema"]
            if (type(value) is not int or value != 1 or version < 13
                    or self.native_tool_owner or isinstance(self.provider, NativeCliModelAdapter)):
                raise MediatedModelToolTurnIndeterminate("invalid saved corrective-schema policy")
            expected["corrective_tool_schema"] = value
        if "workflow_wait_yield" in marker.payload:
            if marker.payload["workflow_wait_yield"] is not True or self.routing_binding.phase != "chat":
                raise MediatedModelToolTurnIndeterminate("invalid saved workflow wait policy")
            expected["workflow_wait_yield"] = True
        if "production_wait_yield" in marker.payload:
            if (type(marker.payload["production_wait_yield"]) is not int
                    or marker.payload["production_wait_yield"] != 1 or self.routing_binding.phase != "chat"):
                raise MediatedModelToolTurnIndeterminate("invalid saved production wait policy")
            expected["production_wait_yield"] = 1
        if "self_inspection_schema_version" in marker.payload:
            value = marker.payload["self_inspection_schema_version"]
            if (type(value) is not int or value != 1
                    or not self._initial_self_inspection_available()):
                raise MediatedModelToolTurnIndeterminate("invalid saved self-inspection schema policy")
            expected["self_inspection_schema_version"] = value
        placement = marker.payload.get("host_note_placement")
        if placement is not None:
            if placement not in ("system_prefix", "tail_status"):
                raise MediatedModelToolTurnIndeterminate("invalid saved host-note placement")
            expected["host_note_placement"] = placement
        if (marker.payload.get("run_limits", {}).get("feedback_version") in _TAIL_STATUS_FEEDBACK_VERSIONS) != (placement == "tail_status"):
            raise MediatedModelToolTurnIndeterminate("host-note placement differs from saved feedback version")
        if (not events or events[0] != marker or set(marker.payload) != set(expected)
                or type(marker.payload.get("context_version")) is not int
                or any(marker.payload.get(key) != value for key, value in expected.items())):
            raise MediatedModelToolTurnIndeterminate("context policy differs from exact run or was not fixed before work")
        return version

    def _initial_self_inspection_available(self):
        # An optional bootstrap read, independent of remembered schemas and their
        # page allowance. Existing policies and unauthorized catalogs stay exact.
        binding = self.routing_binding
        if self.native_tool_owner or binding.policy_id != "agent-rocko.default" or binding.phase != "chat":
            return False
        if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", binding.policy_version):
            return False
        version = tuple(map(int, binding.policy_version.split(".")))
        enabled = (
            (2, 61, 0) <= version <= (2, 77, 0) and version[2] == 0
            or version >= (2, 159, 0)
        )
        return enabled and any(row.tool_id == "application.implementation.read" for row in self.catalog.bindings)

    def _initialize_context_policy(self, run_id, base_request_sha256):
        graph = self.tool_executor.operation_graph
        with graph.event_store.acquire_execution_lease(self._budget_execution_key(run_id)):
            events = self._events(run_id)
            version = self._context_policy_version(events, base_request_sha256)
            # Every preexisting run without a marker retains the exact legacy
            # schemas/projections, even if it has not reached a rollover yet.
            if events or self.native_tool_owner:
                return version
            preferences = self._initial_tool_preferences() if self.recent_tool_ids is not None else None
            host_asked = self._host_asked_tool_ids() if CURRENT_CONTEXT_VERSION >= 36 else []  # Source343a
            self._append(run_id, suffix="context-policy", event_type=POLICY_EVENT,
                         payload={**self._budget_binding(base_request_sha256),
                                  "workload_id": self.workload.workload_id,
                                  "workload_attempt": self.workload.workload_attempt,
                                  "context_version": CURRENT_CONTEXT_VERSION,
                                  **({"required_tool_ids": list(self.required_tool_ids)}
                                     if CURRENT_CONTEXT_VERSION >= 20 and self.required_tool_ids else {}),
                                  **({"preferred_tool_ids": preferences,
                                      "recent_schema_page_bytes": (32 * 1024 if preferences and self.context_tokens >= 32768 else 24 * 1024)}
                                     if preferences is not None else {}),
                                  **({"ordered_tool_preferences": 1, "context_sized_tool_preferences": 1}
                                     if preferences and self.routing_binding.phase == "chat" else {}),
                                  **({"host_asked_tool_ids": host_asked} if host_asked else {}),
                                  **({"completion_tool_page": 1, "completion_tool_history": 1}
                                     if CURRENT_CONTEXT_VERSION >= 35 and self._completion_tool_page_available()
                                     and "application.orchestrators.read" in (preferences or ()) else {}),
                                  **({"workflow_wait_yield": True} if self.routing_binding.phase == "chat" else {}),
                                  **({"production_wait_yield": 1} if self.routing_binding.phase == "chat" else {}),
                                  **({"fresh_result_reply_budget": 7 if CURRENT_CONTEXT_VERSION >= 35 else (6 if CURRENT_CONTEXT_VERSION >= 32 else 3)}
                                     if CURRENT_CONTEXT_VERSION >= 13 and not isinstance(self.provider, NativeCliModelAdapter) else {}),
                                  **({"reader_reply_floor_commit": 1}
                                     if CURRENT_CONTEXT_VERSION >= 13 and not isinstance(self.provider, NativeCliModelAdapter) else {}),
                                  **({"final_answer_context": 1}
                                     if CURRENT_CONTEXT_VERSION >= 32 and not isinstance(self.provider, NativeCliModelAdapter) else {}),
                                  **({"base_evidence_reply_budget": 1}
                                     if self.base_evidence_reply_budget and CURRENT_CONTEXT_VERSION >= 13
                                     and not isinstance(self.provider, NativeCliModelAdapter) else {}),
                                  **({"paged_public_repair_evidence": 2}
                                     if self.base_evidence_reply_budget and CURRENT_CONTEXT_VERSION >= 33
                                     and self.routing_binding.phase == "operation.public-research.worker"
                                     and not isinstance(self.provider, NativeCliModelAdapter) else {}),
                                   **({"rendered_prompt_reply_budget": 1}
                                      if CURRENT_CONTEXT_VERSION >= 13 and not isinstance(self.provider, NativeCliModelAdapter)
                                      and getattr(self.provider, "supports_prompt_token_count", False) else {}),
                                  **({'counted_context_budget': 1}
                                     if CURRENT_CONTEXT_VERSION >= 35 and not self.native_tool_owner
                                     and not isinstance(self.provider, NativeCliModelAdapter)
                                     and 512 <= int(self.context_tokens) <= 32768
                                     and qualified_local_counter(self.provider) else {}),
                                  **({"corrective_tool_schema": 1}
                                     if CURRENT_CONTEXT_VERSION >= 13
                                     and not isinstance(self.provider, NativeCliModelAdapter)
                                     and any(b.tool_id == SOURCE_TOOL and b.tool_version in SOURCE_VERSIONS
                                             for b in self.catalog.bindings) else {}),
                                  **({"fit_leading_tool_schema": (3 if self.routing_binding.phase == "operation.workspace-edit.worker" else 2)}
                                     if CURRENT_CONTEXT_VERSION >= 13
                                     and not isinstance(self.provider, NativeCliModelAdapter) else {}),
                                  **({"schema_lookup_choices": (2 if isinstance(self.provider, NativeCliModelAdapter) else 1)}
                                     if CURRENT_CONTEXT_VERSION >= 13
                                     and any(b.tool_id == "tool.schema" for b in self.catalog.bindings) else {}),
                                  **({"request_target": {"provider_id": self.provider.route.provider_id,
                                                         "requested_model": self.provider.route.model}}
                                     if CURRENT_CONTEXT_VERSION >= 17 else {}),
                                  **({"exact_context_first": 1}
                                     if tool_discovery_version_for_binding(self.routing_binding) >= 78
                                     and self.routing_binding.phase == "operation.workspace-edit.worker"
                                     and not self.native_tool_owner
                                     and not isinstance(self.provider, NativeCliModelAdapter) else {}),
                                  **({"promoted_schema_ceiling": 1}
                                     if CURRENT_CONTEXT_VERSION >= 46 and not self.native_tool_owner else {}),
                                  "same_target_cas_batch_feedback": 1,
                                  "decode_string_arguments": 1,  # Source248: saved, so older runs replay as they ran.
                                  "empty_response_retries": 1,
                                  "response_format_retries": 1,
                                  **({"transient_provider_retries": 1}
                                     if not self.native_tool_owner
                                     and getattr(self.provider, "host_only_exchange", False) is True
                                     and getattr(self.provider, "retries_allowed", True) is not False else {}),
                                  **({"public_research_final_format": 3, "public_research_complete_tools": 1}
                                     if self.routing_binding.phase == "operation.public-research.worker" else {}),
                                  **({"self_inspection_schema_version": 1}
                                     if self._initial_self_inspection_available() else {}),
                                  **({"workspace_edit_final_format": 1}
                                     if self.routing_binding.phase == "operation.workspace-edit.worker" else {}),
                                  "host_note_placement": "tail_status",
                                  "run_limits": {"max_turns": self.max_turns,
                                                 "max_total_tool_calls": self.max_total_tool_calls,
                                                 "feedback_version": host_feedback_version_for_binding(self.routing_binding)},
                                  "read_tool_definition_sha256": self._context_read_definitions[CURRENT_CONTEXT_VERSION].definition_sha256},
                         occurred_at_ns=self.tool_executor.clock_ns())
            return CURRENT_CONTEXT_VERSION

    def _context_reader(self, run_id, base_request_sha256, *, context_version=1, task_sources=None, before_turn=None):
        # Cache only verified permissions, never tool plaintext. A changed
        # canonical event set invalidates the cache; selected bytes are verified
        # on every page even while these permissions remain current.
        verified_events = None
        permitted_artifacts = {}

        def read(context, arguments):
            nonlocal verified_events, permitted_artifacts
            if context.workload_id != self.workload.workload_id:
                raise ValueError("context read workload differs")
            history = self._events(run_id)
            if self._context_policy_version(history, base_request_sha256) != context_version:
                raise MediatedModelToolTurnIndeterminate("context reader version differs from run policy")
            if context_version >= 45:
                arguments = {"limit": RECALL_PAGE_CHARS, **arguments}
            if context_version >= 33 and arguments.get("view") == "task_source":
                from .context_public_evidence import read_task_source
                return read_task_source(task_sources or {}, arguments)
            events = tuple(event for event in history if event.event_type == ROLLOVER_EVENT)
            overflows = tuple(event for event in history if event.event_type == RESULT_OVERFLOW_EVENT
                              and (before_turn is None or event.payload["turn"] < before_turn()))
            event_identity = tuple((event.event_id, event.event_hash) for event in (*events, *overflows))
            store = self.tool_executor.operation_graph.artifact_store
            for event in events:
                self._validate_rollover_binding(event, base_request_sha256, context_version=context_version)
            if verified_events != event_identity:
                permissions = {}
                for event in events:
                    for locator, (reference, _row) in validate_projection(store, event.payload, version=context_version).items():
                        if locator in permissions and permissions[locator] != reference:
                            raise MediatedModelToolTurnIndeterminate("archived result changed its exact source")
                        permissions[locator] = reference
                exact = self._result_overflow_binding(base_request_sha256, context_version)
                for event in overflows:
                    payload = event.payload
                    reference = payload["archive"]
                    if reference is None:
                        continue
                    number = payload["result_number"]
                    if (any(payload.get(key) != value for key, value in exact.items())
                            or type(number) is not int or not 1 <= number <= MAX_OWNER_CHAT_TOOL_CALLS
                            or (context_version >= 2 and number > result_number_limit(context_version))):
                        raise MediatedModelToolTurnIndeterminate("oversized result archive differs from exact run")
                    locator = reference["artifact_id"] if context_version == 1 else number
                    if locator in permissions and permissions[locator] != reference:
                        raise MediatedModelToolTurnIndeterminate("archived result changed its exact source")
                    permissions[locator] = reference
                permitted_artifacts = permissions
                verified_events = event_identity
            locator = arguments["artifact_id"] if context_version == 1 else arguments["result"]
            reference = permitted_artifacts.get(locator)
            if reference is None or (context_version == 1 and reference["sha256"] != arguments["sha256"]):
                raise ValueError("context artifact is not archived by this exact run")
            row = json.loads(read_context_artifact(store, reference, version=context_version))
            text = row["content"]
            view = {}
            if context_version >= 32:
                from .context_workspace_file import archived_workspace_file
                view = {"view": "exchange"}
                source = archived_workspace_file(row) if arguments.get("view", "auto") == "auto" else None
                if source is not None:
                    text, observation = source
                    view = {"view": "file_content", "path": observation["path"],
                            "experiment_id": observation["experiment_id"],
                            "file_sha256": observation["sha256"],
                            "content_sha256": observation["content_sha256"],
                            "source_start_line": observation["start_line"],
                            "source_full_content": observation["full_content"]}
            if context_version >= 33 and view.get("view") == "exchange" and arguments.get("view", "auto") == "auto":
                from .context_public_evidence import archived_public_page
                page = archived_public_page(row)
                if page is not None:
                    text, metadata = page
                    view = {"view": "public_page", **metadata}
            offset, limit = arguments["offset"], arguments["limit"]
            if offset > len(text):
                raise ValueError("context read offset exceeds exact message")
            search = {}
            if context_version >= 14 and "find" in arguments:
                match = text.find(arguments["find"], offset)
                search = {"match_found": match >= 0, "search_offset": offset}
                offset = match if match >= 0 else len(text)
            end = min(len(text), offset + limit)
            identity = ({"artifact_id": reference["artifact_id"], "sha256": reference["sha256"]}
                        if context_version == 1 else {"result": locator})
            return {**identity, **search, **view,
                    "tool_call_id": row["tool_call_id"], "text": text[offset:end],
                    "offset": offset, "next_offset": end if end < len(text) else None,
                    "total_characters": len(text), "complete": end == len(text)}
        registry = MediatedToolRegistry()
        registry.register(self._context_read_definitions[context_version], read)
        registry.seal()
        original = self.tool_executor
        return MediatedToolExecutor(registry, original.operation_graph, original.resource_broker,
            workspace_root=original.workspace_root, debug_log=original.debug_log, clock_ns=original.clock_ns)

    def _bounded_context_reader(self, original, page_limits, *, context_version):
        entry = original.registry.resolve(READ_TOOL_ID, self._context_read_definitions[context_version].version)

        def read(context, arguments):
            # Reuse the verified-permission cache; the reader still verifies
            # selected immutable bytes again before committing the exact page.
            page = entry.handler(context, arguments)
            text = page["text"][:page_limits[context.invocation_id]]
            end = page["offset"] + len(text)
            return {**page, "text": text, "next_offset": end if end < page["total_characters"] else None,
                    "complete": end == page["total_characters"]}

        registry = MediatedToolRegistry()
        registry.register(entry.definition, read, argument_validator=entry.argument_validator)
        registry.seal()
        return MediatedToolExecutor(registry, original.operation_graph, original.resource_broker,
            workspace_root=original.workspace_root, debug_log=original.debug_log, clock_ns=original.clock_ns)

    def _allocate_reader_pages(self, base, messages, calls, pages, promoted_tool_ids,
                               *, context_version, host_note, counted_budget=None):
        """Share actual encoded capacity before any successful page is receipted.

        Non-reader tools and invalid reader requests have already completed. Their
        exact results, failures, schemas and receipts are part of this calculation.
        Digest placeholders have the same encoded width as future success receipts;
        they exist only in this in-memory size calculation, never in saved evidence.
        """
        latest = max(index for index, message in enumerate(messages) if message.role == "assistant")
        known = {message.tool_call_id: message for message in messages[latest + 1:]}
        receipt = {"invocation_sha256": "0" * 64, "terminal_event_hash": "0" * 64,
                   "result_artifact_id": "sha256:" + "0" * 64, "error_code": None}

        def candidate(length):
            tail = []
            lengths = {}
            for call in calls:
                if call.call_id in known:
                    tail.append(known[call.call_id])
                    continue
                page = pages[call.call_id]
                text = page["text"][:length]
                end = page["offset"] + len(text)
                value = {**page, "text": text, "next_offset": end if end < page["total_characters"] else None,
                         "complete": end == page["total_characters"]}
                tail.append(self._tool_result_message(call, status="succeeded", result=value, receipt=receipt))
                lengths[call.call_id] = len(text)
            return [*messages[:latest + 1], *tail], lengths

        page_cap = RECALL_PAGE_CHARS if context_version >= 45 else 8192 if context_version >= 18 else 2048
        full, full_lengths = candidate(page_cap)
        budget = self._context_message_budget(base, full, promoted_tool_ids,
                                              context_version=context_version, host_note=host_note,
                                              counted_budget=counted_budget)

        def fits(candidate_messages):
            rows = minimum_projection_rows(candidate_messages, len(base.messages), version=context_version)
            if context_version >= 45:
                byte_limit = self._context_read_definitions[context_version].max_result_bytes
                for message in candidate_messages[latest + 1:]:
                    if message.tool_call_id in pages and len(context_encoded(json.loads(message.content)["result"])) > byte_limit:
                        return False
            return len(context_encoded(rows)) <= budget

        if fits(full):
            return full_lengths
        minimum, _ = candidate(1)
        if not fits(minimum):
            raise ModelProviderError("context_budget_exhausted",
                                     "required instructions, calls, receipts and minimum exact reader pages exceed context capacity")
        # A shared character ceiling is deterministic and avoids starving later
        # calls. Actual JSON/UTF-8 encoding determines whether the whole batch fits.
        low, high = 1, max(full_lengths.values())
        while low < high:
            middle = (low + high + 1) // 2
            if fits(candidate(middle)[0]):
                low = middle
            else:
                high = middle - 1
        return candidate(low)[1]

    def _recorded_reader_pages(self, run_id, base_hash, turn, base, messages, calls, pages,
                               promoted_tool_ids, *, context_version, host_note, counted_budget, cancellation):
        """Commit page lengths before reader effects; resume never recounts them."""
        event_type='mediated_model_turn.reader_pages_selected'
        input_hash=_sha256(_canonical_json({
            'base':base.as_dict(),'messages':[m.as_dict() for m in messages],
            'calls':[c.as_dict() for c in calls],'pages':pages,
            'promoted_tool_ids':sorted(promoted_tool_ids),
            'host_note':None if host_note is None else host_note.as_dict(),
        },name='reader allocation inputs'))
        exact={**self._budget_binding(base_hash),'turn':turn,'context_version':context_version,
               'allocation_input_sha256':input_hash}
        latest=max(i for i,m in enumerate(messages) if m.role=='assistant')
        known={m.tool_call_id for m in messages[latest+1:]}
        pending={c.call_id for c in calls if c.call_id in pages and c.call_id not in known}
        graph=self.tool_executor.operation_graph
        key=_hash_id('reader-pages',graph.stream_id,run_id,str(turn))
        with graph.event_store.acquire_execution_lease(key):
            saved=self._single_event(self._events(run_id),event_type,turn=turn)
            if saved is not None:
                payload=dict(saved.payload)
                if (set(payload)!=set(exact)|{'limits'} or type(payload.get('turn')) is not int
                        or any(payload.get(k)!=v for k,v in exact.items())):
                    raise MediatedModelToolTurnIndeterminate('Reader page allocation differs from its saved inputs')
                limits=payload['limits']
            else:
                # The model preparation tape ends before tool execution. A new,
                # uncommitted allocation may count live; its saved decision then
                # owns replay, independently of the optional counter's state.
                planning_budget=(CountedRequestBudget(self.provider, cancellation, wire_allowance=self._wire_allowance)
                    if counted_budget.replaying else counted_budget)
                limits=self._allocate_reader_pages(base,messages,calls,pages,promoted_tool_ids,
                    context_version=context_version,host_note=host_note,counted_budget=planning_budget)
            cap=RECALL_PAGE_CHARS if context_version >= 45 else 8192 if context_version >= 18 else 2048
            if (type(limits) is not dict or set(limits)!=pending
                    or any(type(length) is not int
                        or not (1 if pages[call_id]['text'] else 0)<=length<=min(cap,len(pages[call_id]['text']))
                        for call_id,length in limits.items())):
                raise MediatedModelToolTurnIndeterminate('Reader page allocation has invalid limits')
            if saved is None:
                cancellation.check()
                self._append(run_id,suffix=f'turn:{turn}:reader-pages',event_type=event_type,
                             payload={**exact,'limits':limits})
            return limits

    def _validate_rollover_binding(self, event, base_request_sha256, *, context_version=1):
        exact = {**self._budget_binding(base_request_sha256),
                 "workload_id": self.workload.workload_id,
                 "workload_attempt": self.workload.workload_attempt}
        fields = set(exact) | {"turn", "source_manifest", "projection_artifact", "source_sha256",
                              "projection_sha256", "message_budget_bytes", "context_tokens"}
        if context_version >= 2:
            fields.add("context_version")
        if context_version >= 21:
            fields.add("restore_original_exchanges")
        try:
            if projection_version(event.payload) != context_version:
                raise ValueError("mixed context versions")
        except ValueError as error:
            raise MediatedModelToolTurnIndeterminate("context rollover version differs from run policy") from error
        if (set(event.payload) != fields
                or any(event.payload.get(key) != value for key, value in exact.items())
                or type(event.payload["turn"]) is not int
                or not 2 <= event.payload["turn"] <= MAX_OWNER_CHAT_MODEL_TURNS
                or type(event.payload["context_tokens"]) is not int
                or not MIN_MEDIATED_MODEL_CONTEXT_TOKENS <= event.payload["context_tokens"] <= MAX_MEDIATED_MODEL_CONTEXT_TOKENS):
            raise MediatedModelToolTurnIndeterminate("context rollover differs from exact run")

    @staticmethod
    def _with_host_note(base, messages, note, *, system_prefix=False, tail_status=False):
        if system_prefix or tail_status:
            # Strict chat templates accept only one initial system message.
            # Merge host instructions only; user and tool content keep their
            # roles and order. This projection is fixed by the saved run policy.
            count = 0
            while count < len(messages) and messages[count].role == "system":
                count += 1
            parts = [message.content for message in messages[:count]]
            if note is not None and not tail_status:
                parts.append(note.content)
            projected = ([ModelMessage("system", "\n\n".join(parts)), *messages[count:]]
                         if parts else list(messages))
            # Transient host status follows the source/results rather than
            # invalidating their reusable prefix. It is never persisted as a
            # user instruction or used to select tools. Authority stays in the
            # original system messages and host-side execution checks.
            if tail_status and note is not None:
                projected.append(note)
            return projected
        if note is None:
            return messages
        count = len(base.messages)
        return [*messages[:count], note, *messages[count:]]

    def _context_message_budget(self, base, messages, promoted_tool_ids, *, context_version, host_note=None, final_answer_only=False, counted_budget=None, reserve_promoted=False):
        """Message bytes a request may carry at the working size. Source273: required content never fails there while
        the route's ceiling admits it. Below the smallest legal history the budget rises to that history and no
        further, so optional evidence still packs to the working size and only what must be sent passes it."""
        options = dict(context_version=context_version, host_note=host_note, final_answer_only=final_answer_only,
                       counted_budget=counted_budget, reserve_promoted=reserve_promoted)
        tokens, ceiling = int(self.context_tokens), int(self.context_ceiling)
        if ceiling <= tokens or context_version < 3:
            return self._context_message_budget_at(tokens, base, messages, promoted_tool_ids, **options)
        try:
            budget = self._context_message_budget_at(tokens, base, messages, promoted_tool_ids, **options)
        except ModelProviderError as error:
            if error.code != "context_budget_exhausted":
                raise
            budget = 0
        try:
            smallest = len(context_encoded(minimum_projection_rows(messages, len(base.messages),
                                                                   version=context_version)))
        except (ValueError, TypeError, KeyError) as error:
            raise MediatedModelToolTurnIndeterminate("context source integrity verification failed") from error
        if budget >= smallest:
            return budget
        # Raises when the required overhead passes the ceiling too.
        room = self._context_message_budget_at(ceiling, base, messages, promoted_tool_ids, **options)
        return max(budget, min(smallest, room))

    def _context_message_budget_at(self, tokens, base, messages, promoted_tool_ids, *, context_version, host_note=None, final_answer_only=False, counted_budget=None, reserve_promoted=False):
        reserve = mediated_tool_schema_reservation_bytes(self.provider, max_output_tokens=base.max_output_tokens)
        budget = min(self._context_bytes(tokens - base.max_output_tokens - 256) - reserve,
                     MAX_MODEL_REQUEST_BYTES - reserve - 4096)
        if context_version >= 3:
            # Reserve the exact required schemas and actual route envelope.
            # The final catalog can still add schemas for restored calls or
            # extend tool.schema with the deferred tools notice.
            required = ()
            if not final_answer_only:
                budget_messages = messages
                if context_version >= 5:
                    # Completed archived calls no longer require their schemas.
                    # Budget the full possible projection first; the final
                    # catalog still validates every schema actually retained.
                    from .mediated_context_rollover import schema_budget_messages
                    budget_messages = schema_budget_messages(messages, len(base.messages), version=context_version)
                rows, _bindings, forced_ids = self._catalog_rows(
                    budget_messages, promoted_tool_ids, context_read=True, context_version=context_version)
                required = tuple(definition for binding, definition in rows if binding.tool_id in forced_ids
                                 or (reserve_promoted and binding.tool_id in promoted_tool_ids))
            envelope = len(self._budget_body(replace(base, tools=required)))
            envelope -= len(context_encoded([message.as_dict() for message in base.messages]))
            budget = min(MAX_MODEL_REQUEST_BYTES,
                         self._context_bytes(tokens - base.max_output_tokens - HTTP_CONTEXT_OVERHEAD_TOKENS)) - envelope
            if counted_budget is not None:
                fixed = replace(base, tools=required, messages=(*base.messages, *((host_note,) if host_note else ())))
                count = counted_budget.count(fixed)
                if count is not None:
                    # Preserve every base instruction and its real schemas.
                    # Only additional evidence uses the conservative byte rate;
                    # the complete selected request is measured again before use.
                    base_bytes = len(context_encoded([m.as_dict() for m in base.messages]))
                    raw = self._budget_body(fixed)
                    budget = min(MAX_MODEL_REQUEST_BYTES - len(raw) + base_bytes,
                        base_bytes + self._context_bytes(tokens - base.max_output_tokens
                            - HTTP_CONTEXT_OVERHEAD_TOKENS - count))
                    if budget <= 0:
                        raise ModelProviderError('context_budget_exhausted', 'required context overhead exhausts this route')
                    return budget
        if host_note is not None:
            # Reserve the host cue in the provider envelope; archival source
            # remains the original task and assistant/tool messages only.
            budget -= len(context_encoded([host_note.as_dict()]))
        if budget <= 0:
            raise ModelProviderError("context_budget_exhausted", "required context overhead exhausts this route")
        return budget


    def _promoted_message_budget(self, base, messages, promoted_tool_ids, *, context_version, host_note, counted_budget):
        """Source260: the message budget with the discovered tools' schemas reserved too, so paging out old exchanges
        leaves them room. None when the smallest legal history can't fit beside them; the v36 page then defers them."""
        try:
            budget = self._context_message_budget(base, messages, promoted_tool_ids, context_version=context_version,
                                                  host_note=host_note, counted_budget=counted_budget,
                                                  reserve_promoted=True)
        except ModelProviderError as error:
            if error.code != "context_budget_exhausted":
                raise
            return None
        try:
            smallest = minimum_projection_rows(messages, len(base.messages), version=context_version)
        except (ValueError, TypeError, KeyError) as error:
            raise MediatedModelToolTurnIndeterminate("context source integrity verification failed") from error
        return budget if len(context_encoded(smallest)) <= budget else None

    def _fresh_result_request(self, base, messages, promoted_tool_ids, *, context_version, host_note, include_base=False, complete_groups=1, partial_results=False, workspace_reads=False, recent_read_pair=False, recent_failed_test=False, affected_source=False, final_answer_only=False, counted_budget=None):
        """Use reply headroom for exact fresh evidence before forcing archive reads.

        max_output_tokens is a ceiling, never increased here. If complete fresh
        results cannot coexist with a 2K reply (or the smaller requested ceiling),
        normal bounded archival remains in charge. New runs may retain fitting
        whole siblings when the full batch is too large. No bytes or receipts are cut.
        """
        floor = min(base.max_output_tokens, MIN_FRESH_RESULT_REPLY_TOKENS)
        if base.max_output_tokens <= floor or (len(messages) <= len(base.messages) and not include_base):
            return base
        minimum = replace(base, max_output_tokens=floor)
        try:
            budget = self._context_message_budget(minimum, messages, promoted_tool_ids,
                context_version=context_version, host_note=host_note, final_answer_only=final_answer_only,
                counted_budget=counted_budget)
        except ModelProviderError as error:
            if error.code != "context_budget_exhausted":
                raise
            return base
        # Prefer an older failed check, then workspace reads and recent groups.
        # Every candidate must fit beside the existing reply floor. Oversized
        # history never displaces fresh evidence or starves the reply.
        choices = ([(complete_groups, False, None, True, False)] if recent_failed_test else [])
        if affected_source:
            choices.append((complete_groups, False, None, False, True))
        if workspace_reads:
            choices.append((complete_groups, True, None, False, False))
        if workspace_reads and recent_read_pair:
            # One old, one-off target must not pin an otherwise fitting recent
            # pair out of view. Retain the exact contiguous suffix, including
            # intervening effects/receipts; never stitch or relabel file bodies.
            choices.append((complete_groups, True, 2, False, False))
        choices.extend((groups, False, None, False, False) for groups in range(complete_groups, 0, -1))
        for groups, read_window, read_limit, failed_test, edited_source in choices:
            rows = (failed_test_projection_rows(messages, len(base.messages), version=context_version)
                    if failed_test else affected_source_projection_rows(messages, len(base.messages),
                        version=context_version, complete_groups=groups) if edited_source else
                    fresh_projection_rows(messages, len(base.messages),
                        version=context_version, complete_groups=groups,
                        workspace_reads=read_window, workspace_read_limit=read_limit,
                        reserve_read_observations=recent_read_pair and read_window))
            if rows is None:
                continue
            needed = len(context_encoded(rows))
            if needed <= budget:
                break
        else:
            rows = (partial_fresh_projection_rows(messages, len(base.messages), budget,
                    version=context_version) if partial_results else None)
            if rows is None:
                return base
            needed = len(context_encoded(rows))
        allowance = min(base.max_output_tokens, floor + tokens_for(budget - needed, self._bytes_per_token, round_up=False))
        candidate = replace(base, max_output_tokens=allowance)
        # The token count's own decimal digits are part of the encoded envelope.
        deficit = needed - self._context_message_budget(candidate, messages, promoted_tool_ids,
            context_version=context_version, host_note=host_note, final_answer_only=final_answer_only,
            counted_budget=counted_budget)
        if deficit > 0:
            candidate = replace(candidate, max_output_tokens=max(floor, allowance - tokens_for(deficit, self._bytes_per_token)))
        return candidate

    def _measured_reply_request(self, run_id, base_hash, turn, request, ceiling, cancellation, *, counted_budget=None):
        """Recover conservatively withheld reply space; save the decision before inference.

        This never changes the selected tools/messages or the caller's ceiling.
        A resumed turn consumes its saved decision without calling the endpoint.
        The provider checks the complete request again immediately before HTTP.
        """
        event_type = "mediated_model_turn.prompt_budget_measured"
        exact = {**self._budget_binding(base_hash), "turn": turn,
                 "request_sha256": _sha256(_canonical_json(request.as_dict(), name="prompt budget request")),
                 "requested_max_output_tokens": ceiling, "context_tokens": int(self.context_tokens)}
        graph = self.tool_executor.operation_graph
        key = _hash_id("prompt-budget", graph.stream_id, run_id, str(turn))
        with graph.event_store.acquire_execution_lease(key):
            events = self._events(run_id)
            saved = self._single_event(events, event_type, turn=turn)
            if saved is not None:
                payload = dict(saved.payload)
                if (set(payload) != set(exact) | {"prompt_tokens", "max_output_tokens"}
                        or type(payload.get("turn")) is not int
                        or any(payload.get(k) != v for k, v in exact.items())):
                    raise MediatedModelToolTurnIndeterminate("saved prompt budget differs from exact request")
            else:
                if any(e.payload.get("turn") == turn and e.event_type in {
                        "mediated_model_turn.model_prepared", "mediated_model_turn.model_observed",
                        "mediated_model_turn.model_failed"} for e in events):
                    raise MediatedModelToolTurnIndeterminate("provider turn lacks its saved prompt budget")
                cancellation.check()
                counter = getattr(self.provider, 'measure_prompt_tokens', None)
                # ctxfit2 (Codex 3): the endpoint counts the request as it will be sent (send_shape), the one count
                # the give-way and the send's own check reuse.
                count = (counted_budget.count(request) if counted_budget is not None else
                         counter(send_shape(self.provider, request)[0], cancellation=cancellation, timeout_seconds=5)
                         if callable(counter) else None)
                cancellation.check()
                if count is not None and (type(count) is not int or not 0 <= count <= 2_097_152):
                    raise ModelProviderError("invalid_token_count", "Provider prompt count is invalid")
                allowance = (request.max_output_tokens if count is None else
                             min(ceiling, int(self.context_tokens) - count - HTTP_CONTEXT_OVERHEAD_TOKENS))
                payload = {**exact, "prompt_tokens": count, "max_output_tokens": allowance}
                self._append(run_id, suffix=f"turn:{turn}:prompt-budget", event_type=event_type, payload=payload)
            count, allowance = payload["prompt_tokens"], payload["max_output_tokens"]
            if (count is not None and (type(count) is not int or not 0 <= count <= 2_097_152)
                    or type(allowance) is not int or allowance != (request.max_output_tokens if count is None else
                        min(ceiling, int(self.context_tokens) - count - HTTP_CONTEXT_OVERHEAD_TOKENS))):
                raise MediatedModelToolTurnIndeterminate("saved prompt budget has invalid token limits")
            prepared = self._single_event(events, "mediated_model_turn.model_prepared", turn=turn)
            if saved is not None and prepared is not None and saved.sequence >= prepared.sequence:
                raise MediatedModelToolTurnIndeterminate("prompt budget was not fixed before inference")
            if allowance < min(ceiling, MIN_FRESH_RESULT_REPLY_TOKENS):
                raise ModelProviderError("context_budget_exhausted", "Measured prompt leaves insufficient reply capacity")
            return replace(request, max_output_tokens=allowance), count

    def _context_call(self, run_id, turn, phase, function, *args, recovers=None, caught_as="recovered", **kwargs):
        """Time existing calls without logging source text or changing saved events. sv1 (K2): `recovers` is the code
        or type of a ModelProviderError the caller catches. That phase ends `caught_as` (INFO, its code as
        ended_code, no failure block). "recovered" where the caller never raises that error
        again; review L3: "fallback_tried" where the caller tries a fallback that may end in raising the same error,
        so the word is true on every way out (and the error, unmarked, counts once further out). A phase whose error
        goes on counts once: after its row was written the error carries the mark (failure_mark), so the rows above
        pass it on; a failure a row further in already counted is passed on here."""
        if self.debug_log is None:
            return function(*args, **kwargs)
        self._emit(event_type="harness.model_tools.context.phase", level="INFO",
                   message="Context preparation phase", outcome="started",
                   details={"phase": phase, "turn": turn}, run_id=run_id, durable=False)
        started = time.perf_counter_ns()
        outcome = "completed"
        failure = {}
        raised = None
        try:
            return function(*args, **kwargs)
        except BaseException as error:
            # Slice 6 fix round B7: a Stop or a shutdown ends the phase as cancelled, no failure.
            stopped = isinstance(error, ModelExecutionCancelled) or not isinstance(error, Exception)
            recovered = (not stopped and recovers is not None and isinstance(error, ModelProviderError)
                         and (isinstance(error, recovers) if isinstance(recovers, type) else error.code == recovers))
            outcome = "cancelled" if stopped else caught_as if recovered else "failed"
            try:  # Slice 5 (e): why, as the error's own code or class (never its text). Review round (10): guarded,
                from .log_failure import failure_fields  # so the original error is the one raised.
                failure = ({} if stopped else {"ended_code": error.code} if recovered
                           else failure_fields(error, words="Context preparation phase failed"))
                if outcome == "failed":
                    raised = error
                    from .failure_mark import passing_on
                    failure = passing_on(error, event_type="harness.model_tools.context.phase", outcome=outcome,
                                         details=failure)
                    if failure.get("failure_passed_on") is True:
                        failure = {key: value for key, value in failure.items() if key != "failure"}
            except Exception:  # Slice 6: a stop that arrives during it passes through.
                failure = {}
            raise
        finally:
            elapsed = time.perf_counter_ns() - started
            details = {"phase": phase, "turn": turn, "elapsed_ns": elapsed, **failure}
            if self._emit(event_type="harness.model_tools.context.phase", level="INFO",
                          message="Context preparation phase", outcome=outcome,
                          details=details, run_id=run_id, durable=False) and raised is not None:
                try:
                    from .failure_mark import written
                    written(raised, event_type="harness.model_tools.context.phase", outcome=outcome, details=details)
                except Exception:
                    pass

    def _result_heads_binding(self, base_sha, turn, version, messages, headless):
        return {**self._budget_binding(base_sha), "turn": turn, "context_version": version,
                "source_sha256": _sha256(context_encoded([message.as_dict() for message in messages])),
                "projection_sha256": _sha256(context_encoded([message.as_dict() for message in headless]))}

    def _context_messages(self, base, messages, base_request_sha256, turn, promoted_tool_ids, *, context_version=1, host_note=None, system_prefix=False, tail_status=False, final_answer_only=False, exact_catalog_options=None, counted_budget=None, task_source_reader=False, reader_ends=None, promoted_schema_ceiling=False):
        """Project completed tool exchanges; canonical reconstruction stays exact."""
        graph = self.tool_executor.operation_graph
        key = _hash_id("model-context", graph.stream_id, base.request_id, str(turn))
        with ExitStack() as stack:
            self._context_call(base.request_id, turn, "lease_acquire",
                               stack.enter_context, graph.event_store.acquire_execution_lease(key))
            events = self._context_call(base.request_id, turn, "history_read", self._events, base.request_id)
            if self._context_policy_version(events, base_request_sha256) != context_version:
                raise MediatedModelToolTurnIndeterminate("context projection version differs from run policy")
            saved = self._single_event(events, ROLLOVER_EVENT, turn=turn)
            context_read = task_source_reader or any(
                (event.event_type == ROLLOVER_EVENT and event.payload.get("turn", turn + 1) <= turn)
                or (event.event_type == RESULT_OVERFLOW_EVENT and event.payload["turn"] < turn
                    and event.payload["archive"] is not None)
                for event in events)
            if saved is not None:
                self._validate_rollover_binding(saved, base_request_sha256, context_version=context_version)
                try:
                    projected = self._context_call(base.request_id, turn, "saved_projection_validate",
                                                    validate_projection, graph.artifact_store, saved.payload,
                                                    messages=messages, base_count=len(base.messages), version=context_version,
                                                    reader_ends=reader_ends)
                except (ValueError, TypeError, KeyError, OSError) as error:
                    raise MediatedModelToolTurnIndeterminate("context rollover integrity verification failed") from error
                return projected, True
            heads_dropped = self._single_event(events, _RESULT_HEADS_DROPPED_EVENT, turn=turn)
            if heads_dropped is not None:
                headless = without_result_heads(messages, len(base.messages))
                if headless is None or heads_dropped.payload != self._result_heads_binding(
                        base_request_sha256, turn, context_version, messages, headless):
                    raise MediatedModelToolTurnIndeterminate("result head projection differs from exact run")
                return headless, context_read
            # Existing exchanges must reconstruct their original request, including
            # legacy runs that predate rollout of context projections.
            if self.native_tool_owner or turn == 1 or any(
                    event.event_type in {"mediated_model_turn.model_prepared",
                                         "mediated_model_turn.model_observed", "mediated_model_turn.model_failed"}
                    and event.payload.get("turn") == turn for event in events):
                return messages, context_read
            reserved = None
            if context_version >= 40 and promoted_tool_ids and not final_answer_only:
                # Source260: discovered schemas keep room; a fit that still defers one pages history out first.
                reserved = self._context_call(base.request_id, turn, "promoted_budget", self._promoted_message_budget,
                    base, messages, promoted_tool_ids, context_version=context_version, host_note=host_note,
                    counted_budget=counted_budget)
            if exact_catalog_options is not None:
                # Test the actual outgoing catalog before rolling over history.
                # Retry without optional heads so whole siblings and receipts can fit.
                headless = without_result_heads(messages, len(base.messages))
                for candidate in (messages, headless):
                    if candidate is None:
                        break
                    try:
                        page = self._context_call(base.request_id, turn, "exact_catalog_fit", self._turn_catalog,
                            base, self._with_host_note(base, candidate, host_note,
                                system_prefix=system_prefix, tail_status=tail_status),
                            promoted_tool_ids, context_read=context_read, context_version=context_version,
                            selection_messages=candidate if tail_status else None,
                            final_answer_only=final_answer_only, counted_budget=counted_budget,
                            recovers="context_budget_exhausted", promoted_schema_ceiling=promoted_schema_ceiling,
                            **exact_catalog_options)
                    except ModelProviderError as error:
                        if error.code != "context_budget_exhausted":
                            raise
                        continue
                    if reserved is None or not (page[2].get("deferred_known_tool_ids")
                                                or page[2].get("promoted_over_target_tool_ids")):
                        if candidate is headless:
                            self._append(base.request_id, suffix=f"turn:{turn}:result-heads-dropped",
                                event_type=_RESULT_HEADS_DROPPED_EVENT, payload=self._result_heads_binding(
                                    base_request_sha256, turn, context_version, messages, headless))
                        return candidate, context_read
            budget = reserved if reserved is not None else self._context_call(
                base.request_id, turn, "message_budget", self._context_message_budget,
                base, messages, promoted_tool_ids, context_version=context_version, host_note=host_note,
                final_answer_only=final_answer_only, counted_budget=counted_budget)
            encoded_size = self._context_call(base.request_id, turn, "message_encoding",
                lambda: len(context_encoded([message.as_dict() for message in messages])))
            if encoded_size * 4 <= budget * 3:
                if context_version < 5:
                    return messages, context_read
                try:
                    page = self._context_call(base.request_id, turn, "catalog_fit", self._turn_catalog,
                                       base, self._with_host_note(base, messages, host_note, system_prefix=system_prefix, tail_status=tail_status),
                                       promoted_tool_ids, context_read=context_read, context_version=context_version,
                                       selection_messages=messages if tail_status else None, final_answer_only=final_answer_only,
                                       counted_budget=counted_budget, promoted_schema_ceiling=promoted_schema_ceiling,
                                       recovers="context_budget_exhausted")  # sv1 (K2): caught below
                except ModelProviderError as error:
                    if error.code != "context_budget_exhausted":
                        raise
                else:
                    if reserved is None or not (page[2].get("deferred_known_tool_ids")
                                                or page[2].get("promoted_over_target_tool_ids")):
                        return messages, context_read
            restore_original_exchanges = True
            tightening_steps = 4 if context_version >= 46 else 0
            catalog_error = None
            while True:
                prefix = "" if restore_original_exchanges else "fallback_"
                try:
                    projection = self._context_call(base.request_id, turn, prefix + "projection_build",
                        create_projection, graph.artifact_store, messages, len(base.messages), budget,
                        version=context_version, restore_original_exchanges=restore_original_exchanges,
                        reader_ends=reader_ends)
                except ContextRolloverCapacityError as error:
                    raise ModelProviderError("context_budget_exhausted", str(error)) from error
                except (ValueError, TypeError, KeyError, OSError) as error:
                    raise MediatedModelToolTurnIndeterminate("context source integrity verification failed") from error
                if projection is None:
                    if catalog_error is not None:
                        raise catalog_error
                    return messages, context_read
                payload = {**self._budget_binding(base_request_sha256), **projection,
                           "workload_id": self.workload.workload_id,
                           "workload_attempt": self.workload.workload_attempt,
                           "turn": turn, "context_tokens": self.context_tokens}
                projected = self._context_call(base.request_id, turn, prefix + "projection_validate",
                    validate_projection, graph.artifact_store, payload, messages=messages,
                    base_count=len(base.messages), version=context_version, reader_ends=reader_ends)
                can_drop_restoration = restore_original_exchanges and context_version >= 21
                recovers = "context_budget_exhausted" if can_drop_restoration else (
                    _ContextRequestCapacityError if tightening_steps else None)
                try:
                    self._context_call(base.request_id, turn,
                        "projected_catalog_fit" if restore_original_exchanges else "fallback_catalog_fit",
                        self._turn_catalog, base, self._with_host_note(base, projected, host_note,
                            system_prefix=system_prefix, tail_status=tail_status),
                        promoted_tool_ids, context_read=True, context_version=context_version,
                        selection_messages=projected if tail_status else None, final_answer_only=final_answer_only,
                        counted_budget=counted_budget, recovers=recovers, caught_as="fallback_tried",
                        promoted_schema_ceiling=promoted_schema_ceiling)
                except ModelProviderError as error:
                    if tightening_steps and isinstance(error, _ContextRequestCapacityError):
                        # Subtract the exact request excess from the bytes actually
                        # retained, so unused projection budget cannot absorb the cut.
                        projected_bytes = len(context_encoded([message.as_dict() for message in projected]))
                        tighter_budget = min(budget, projected_bytes) - error.excess_bytes
                        if not 0 < tighter_budget < budget:
                            raise
                        budget = tighter_budget
                        tightening_steps -= 1
                    elif not can_drop_restoration or error.code != "context_budget_exhausted":
                        raise
                    # Completed exchanges can stay archived, freeing their schemas.
                    catalog_error = error
                    restore_original_exchanges = False
                else:
                    break
            self._context_call(base.request_id, turn, "rollover_persist", self._append,
                               base.request_id, suffix=f"turn:{turn}:context", event_type=ROLLOVER_EVENT, payload=payload)
            self._fresh_archive_row(base, messages, payload, turn, budget, graph.artifact_store)
            return projected, True

    def _tool_page_room(self, turn_request, tail):
        return (self._context_bytes(self.context_tokens - turn_request.max_output_tokens - HTTP_CONTEXT_OVERHEAD_TOKENS)
                - len(self._budget_body(turn_request))
                - len(context_encoded([message.as_dict() for message in tail])))

    def _discovery_page_bytes(self, tool_id, turn_request, messages, context_version=None):
        """ctxfit1 F5: for a catalog page, the bytes the next turn leaves on this route's per-sequence window: the
        window's message bytes (tokens less reply and overhead at the frozen rate) less the request
        this turn sent and the reply group so far. At least 1 (the page then holds one row); None when the window is
        unknown or can't be read, so the page keeps today's bound. One rule at every window size: a nearly full large
        window also gets the smaller page, by design. Runs saved before context v44 keep today's bound when resumed."""
        if tool_id != "tool.catalog_page" or type(context_version) is not int or context_version < 44:
            return None
        try:
            tokens = self.context_tokens
            if type(tokens) is not int or tokens <= 0:
                return None
            latest = max(index for index, message in enumerate(messages) if message.role == "assistant")
            room = self._tool_page_room(turn_request, messages[latest:])
        except Exception as noted:
            note_failure("mediated_model_turn.catalog_page_room_failed",
                         "The room left in the model's window could not be worked out for a tool catalog page; the fixed page size was used.",
                         component="mediated_model_tool_runner",
                         error=noted, code="page_room_unreadable")
            return None
        return max(1, int(room))

    def _local_route(self):
        return (not self.native_tool_owner
                and getattr(self.provider.route, "privacy", None) in ("local", "local_only"))

    def _honoured(self, effort):
        """thinkfit1: whether this route's load probe found a form for this thinking level."""
        forms = getattr(self.provider, "thinking_forms", None)
        return isinstance(forms, dict) and effort in forms

    def _reply_room(self, request, counted_budget=None):
        """The reply tokens this request leaves under the route's fit check (model_context_budget.context_ceiling, the
        ceiling the call itself is admitted against; a turn's measured budget uses its own ceiling), less
        ROOM_MARGIN_TOKENS for what the wire adds (a thinking form, stream options); None when unknown. Codex 4: where
        the endpoint measured this prompt, the prompt uses the larger of that count and the byte estimate."""
        try:
            from .model_context_budget import context_ceiling
            tokens = getattr(counted_budget, "ceiling", None) if counted_budget is not None else None
            if tokens is None:
                tokens = context_ceiling(self.provider)
            if type(tokens) is not int or tokens <= 0:
                return None
            shape = replace(request, reasoning_effort=None)
            if self.chat_reply:
                used = request_size_tokens(self.provider.route, shape, tokens,
                                           bytes_per_token=self._bytes_per_token,
                                           wire_allowance=self._wire_allowance) - shape.max_output_tokens
            else:
                used = self._estimate_tokens(self._budget_body(shape), 0)
            if counted_budget is not None:
                measured = counted_budget.count(request)
                if type(measured) is int:
                    used = max(used, measured + HTTP_CONTEXT_OVERHEAD_TOKENS)
            return max(0, int(tokens) - used - ROOM_MARGIN_TOKENS)
        except ModelExecutionCancelled:
            if self.chat_reply:
                raise
            return None
        except Exception as noted:
            note_failure("mediated_model_turn.reply_room_failed",
                         "The reply room left in the model's window could not be worked out; the usual reply size was used.",
                         component="mediated_model_tool_runner", error=noted, code="reply_room_unknown")
            return None

    def _thinking_turn_request(self, run_id, base_hash, turn, request, retry, counted_budget=None):
        """thinkfit1: on a local route, this turn's thinking level and reply room, fixed before inference and saved, so
        a resumed turn sends the same request. A turn begun before such a plan existed keeps its request.
        - The person's "Local worker thinking" (unset: off) on a turn with tools, where the route honours that level.
          Codex 2: "off" only through a form the probe found turns thinking off; where only a lowering form works, the
          request is sent as "low" and said so ("setting_off_sent_low"), and its reserve watch stays on.
        - F1: while thinking stays on, the reply room grows by the most thinking an answered call of this route used,
          never past what the window leaves. Today's reply size is the floor.
        - F2's retry: thinking off, else thinking low, else the window's whole reply room.
        Codex 4: the room is capped by the endpoint's measured prompt count where there is one, and the final plan
        passes the turn's measured fit check before it is saved and sent: a plan it refuses keeps today's reply size,
        and if even that is refused, today's request as it was admitted."""
        if not self._local_route() and not (self.chat_reply and retry == "room"):
            return request
        event_type = "mediated_model_turn.thinking_planned"
        exact = {**self._budget_binding(base_hash), "turn": turn,
                 "request_sha256": _sha256(_canonical_json(request.as_dict(), name="thinking plan request"))}
        graph = self.tool_executor.operation_graph
        key = _hash_id("thinking-plan", graph.stream_id, run_id, str(turn))
        with graph.event_store.acquire_execution_lease(key):
            events = self._events(run_id)
            saved = self._single_event(events, event_type, turn=turn)
            if saved is not None:
                payload = dict(saved.payload)
                if (set(payload) != set(exact) | {"reasoning_effort", "max_output_tokens", "why"}
                        or any(payload.get(k) != v for k, v in exact.items())
                        or payload["reasoning_effort"] not in (None, "none", "low", "high", "max")
                        or type(payload["max_output_tokens"]) is not int or payload["max_output_tokens"] < 1):
                    raise MediatedModelToolTurnIndeterminate("saved thinking plan differs from exact request")
                return replace(request, reasoning_effort=payload["reasoning_effort"],
                               max_output_tokens=payload["max_output_tokens"])
            if any(e.payload.get("turn") == turn and e.event_type in {
                    "mediated_model_turn.model_prepared", "mediated_model_turn.model_observed",
                    "mediated_model_turn.model_failed"} for e in events):
                return request
            from .model_thinking import facts_key, route_facts, setting_level, thinking_reserve
            effort, why = request.reasoning_effort, []
            if retry == "off" and self._honoured("none"):
                effort, why = "none", ["retry_thinking_off"]
            elif retry == "low" and self._honoured("low"):
                effort, why = "low", ["retry_thinking_low"]
            elif self._local_route() and request.tools and effort is None:
                level = setting_level()
                if level == "off" and self._honoured("none"):
                    effort, why = "none", ["setting_off"]
                elif level in ("off", "low") and self._honoured("low"):
                    effort, why = "low", ["setting_low" if level == "low" else "setting_off_sent_low"]
            ceiling, room = request.max_output_tokens, self._reply_room(request, counted_budget)
            if room is not None and self.chat_reply:
                room = min(room, output_limit(self.provider), request.chat_output_limit or MAX_REPLY_TOKENS)
            if room is not None:
                if retry == "room":
                    ceiling = max(ceiling, room)
                    why.append("retry_more_room")
                elif effort != "none":
                    reserve = thinking_reserve(route_facts(facts_key(self.provider.route)))
                    if reserve is not None and min(ceiling + reserve, room) > ceiling:
                        ceiling = min(ceiling + reserve, room)
                        why.append("thinking_reserve")
            planned = replace(request, reasoning_effort=effort, max_output_tokens=ceiling)
            if counted_budget is not None and planned != request and not counted_budget.admits(planned):
                planned = replace(request, reasoning_effort=effort)
                why = [w for w in why if w not in ("thinking_reserve", "retry_more_room")] + ["room_not_admitted"]
                if planned != request and not counted_budget.admits(planned):
                    planned = request
            if planned == request:
                return request
            self._append(run_id, suffix=f"turn:{turn}:thinking-plan", event_type=event_type,
                         payload={**exact, "reasoning_effort": planned.reasoning_effort,
                                  "max_output_tokens": planned.max_output_tokens, "why": why})
            return planned

    def _turn_command_event(self, run_id, suffix):
        """ctxfit2 (Codex 4): the one event this run's command `suffix` wrote, by its command id (one indexed read and
        one bounded page), or None when it wrote none. Never the run's whole event list."""
        store = self.tool_executor.operation_graph.event_store
        found = store.read_command_range(
            f"model-tools:{run_id}:{suffix}",
            stream_id=self.tool_executor.operation_graph.stream_id,
        )
        if found is None:
            return None
        stream_id, first, last = found
        if stream_id != self.tool_executor.operation_graph.stream_id or last != first:
            raise MediatedModelToolTurnIndeterminate("saved turn command differs from one event of this run")
        events = store.read_stream_page(stream_id, after_sequence=first - 1, limit=1).events
        if len(events) != 1 or events[0].sequence != first:
            raise MediatedModelToolTurnIndeterminate("saved turn command event is missing")
        return events[0]

    def _wire_give_way(self, run_id, base_hash, turn, request, counted_budget=None, cancellation=None,
                       known_count=None):
        """ctxfit2 (0): the last step before the send, on a route with no counted budget (a counted one is admitted by
        its measured count). The request is estimated exactly as the adapter will send it (model_provider.send_shape:
        Source306's stream shape, the thinking form, the connection's effort) and checked as the adapter's own check
        will (model_provider: the byte estimate against context_ceiling; where that is over and the endpoint counts
        prompts, the count decides, and that count is handed to the adapter so it isn't counted twice; known_count is
        this turn's count of the same prompt, already taken by _measured_reply_request). Over by d: the
        reply goes down by d, never under the reply floor (MIN_FRESH_RESULT_REPLY_TOKENS, or the request's own
        smaller reply). So a request is lowered only where the send would refuse it; one that fits is sent as it is.
        The decision is saved before the send (two indexed reads, Codex 4), so a resumed turn sends the same request;
        a turn already prepared keeps its request. One that can't fit even at the floor is sent as it is: the
        provider's own check refuses it and _refuse_at_send says so in plain words. After a learned refusal the
        adapter reshapes and checks the new shape again itself, before anything is sent. Returns (request, lowered)."""
        if counted_budget is not None or any(message.image_artifact_ids for message in request.messages):
            return request, 0  # An image request is admitted by its own image reserve in the adapter.
        event_type = "mediated_model_turn.reply_gave_way"
        exact = {**self._budget_binding(base_hash), "turn": turn,
                 "request_sha256": _sha256(_canonical_json(request.as_dict(), name="reply give-way request"))}
        graph = self.tool_executor.operation_graph
        key = _hash_id("reply-give-way", graph.stream_id, run_id, str(turn))
        with graph.event_store.acquire_execution_lease(key):
            saved = self._turn_command_event(run_id, f"turn:{turn}:reply-give-way")
            if saved is not None:
                payload = dict(saved.payload)
                lowered, by = payload.get("max_output_tokens"), payload.get("lowered_by")
                if (saved.event_type != event_type
                        or set(payload) != set(exact) | {"max_output_tokens", "lowered_by"}
                        or any(payload.get(k) != v for k, v in exact.items())
                        or type(lowered) is not int or type(by) is not int or by < 1
                        or lowered + by != request.max_output_tokens):
                    raise MediatedModelToolTurnIndeterminate("saved reply give-way differs from exact request")
                return replace(request, max_output_tokens=lowered), by
            if self._turn_command_event(run_id, f"turn:{turn}:prepared") is not None:
                return request, 0
            from .model_context_budget import context_ceiling
            ceiling = context_ceiling(self.provider)
            if type(ceiling) is not int or ceiling <= 0:
                return request, 0
            wire, body = send_shape(self.provider, request)
            sized = self._budget_body(request) if self._wire_allowance else body
            over = self._estimate_tokens(sized, request.max_output_tokens) - ceiling
            counter = getattr(self.provider, "measure_prompt_tokens", None)
            if over > 0 and (type(known_count) is int or callable(counter)):
                if type(known_count) is int:
                    count = known_count
                else:
                    try:
                        count = counter(wire, cancellation=cancellation, timeout_seconds=5)
                    except ModelProviderError as noted:
                        if not isinstance(noted, ModelExecutionCancelled):  # A person's Stop is not a failure.
                            note_failure("mediated_model_turn.prompt_count_failed",
                                         "The endpoint's prompt count could not be read before the send; the byte estimate was used.",
                                         component="mediated_model_tool_runner",
                                         error=noted, code="prompt_count_unavailable",
                                         correlation={"run_id": run_id})
                        count = None
                if type(count) is int and 0 <= count <= 2_097_152:
                    remember_prompt_count(self.provider.route, wire, count)
                    over = count + request.max_output_tokens + HTTP_CONTEXT_OVERHEAD_TOKENS - ceiling
            floor = min(request.max_output_tokens, MIN_FRESH_RESULT_REPLY_TOKENS)
            if over <= 0 or request.max_output_tokens - over < floor:
                return request, 0
            lowered = request.max_output_tokens - over
            self._append(run_id, suffix=f"turn:{turn}:reply-give-way", event_type=event_type,
                         payload={**exact, "max_output_tokens": lowered, "lowered_by": over})
            return replace(request, max_output_tokens=lowered), over

    def _refuse_at_send(self, error, turn, request, run_id):
        """ctxfit2 (d): a context_budget_exhausted from the provider itself (its own check before the send, or the
        engine's refusal) on a local route says it in ctxfit1's plain words with whole numbers, and one durable limit
        row records them with the turn. The code stays context_budget_exhausted (recovery, cooling and the person's
        words key on it). Other errors, other routes and numbers that can't be read return unchanged."""
        if (type(error) is not ModelProviderError or error.code != "context_budget_exhausted"
                or not self._local_route()):
            return
        try:
            from .model_context_budget import context_ceiling
            window = int(context_ceiling(self.provider))
            needed = int(self._estimate_tokens(send_shape(self.provider, request)[1], request.max_output_tokens))
            reply = int(request.max_output_tokens)
        except Exception:
            return
        refusal = ModelProviderError(
            "context_budget_exhausted",
            f"{error} After {turn - 1} turns: this model's window is {window} tokens per sequence; the request as "
            f"sent needs about {needed}, of which {reply} are its reply reserve. Use a route with a larger window or "
            "fewer sequences, or split the task.")
        carry_request_size(refusal, error, needed)
        self._window_row(error, refusal, run_id, _WINDOW_WORDS["send"], details={
            "window_tokens_per_sequence": window, "needed_tokens": needed, "reply_tokens": reply, "turn": turn,
            "turns_done": turn - 1, "stage": "send"},
            message="This step's request did not fit this local model's window for one sequence when it was "
                    "sent; the step stops here.")
        raise refusal from error

    def _thinking_retry(self, run_id, base_hash, turn, decide):
        """thinkfit1 (Codex 5): the F2 decision for this exchange ("off", "low", "room" or None), made once and saved
        before the retry is sent, so a resumed step replays the same retry exactly once."""
        event_type = "mediated_model_turn.thinking_retry"
        exact = {**self._budget_binding(base_hash), "turn": turn}
        graph = self.tool_executor.operation_graph
        key = _hash_id("thinking-retry", graph.stream_id, run_id, str(turn))
        with graph.event_store.acquire_execution_lease(key):
            saved = self._single_event(self._events(run_id), event_type, turn=turn)
            if saved is not None:
                payload = dict(saved.payload)
                if (set(payload) != set(exact) | {"retry"} or any(payload.get(k) != v for k, v in exact.items())
                        or payload["retry"] not in (None, "off", "low", "room")):
                    raise MediatedModelToolTurnIndeterminate("saved thinking retry differs from exact turn")
                return payload["retry"]
            retry = decide()
            self._append(run_id, suffix=f"turn:{turn}:thinking-retry", event_type=event_type,
                         payload={**exact, "retry": retry})
            return retry

    def _chat_length_retry(self, run_id, base_hash, turn, request, counted_budget, already_retried, thinking, progress):
        def decide():
            if already_retried:
                return None
            room = self._reply_room(request, counted_budget)
            room = min(room or 0, output_limit(self.provider), request.chat_output_limit or MAX_REPLY_TOKENS)
            return "room" if room > request.max_output_tokens else None

        retry = self._thinking_retry(run_id, base_hash, turn, decide)
        if retry is None:
            raise budget_failure(request.max_output_tokens, thinking)
        progress(f"thinking-retry-{turn}", "system", "completed",
                 "The model reached its output limit without a usable answer. Retrying once.",
                 details={"reply_tokens": request.max_output_tokens, "retry": retry})
        return retry

    def _refuse_local_window(self, error, turn, turn_base, *, messages=None, base_count=None, context_version=None):
        """ctxfit1 (c): when a step on a local route can't fit its window, the same context_budget_exhausted refusal
        (its code is what recovery, cooling and the person's words key on) says it in plain words with whole numbers,
        and one durable limit row records them with the turn. Turn 1, before any model call: "needs about" is the
        request without tools, plus its reply reserve, plus the schema room AR reserves on this route. A later turn,
        after archiving: the same fixed part plus the history at its smallest (what archiving can't remove), and the
        turns done. Other errors and a need these numbers can't show return unchanged."""
        if (getattr(error, "code", None) != "context_budget_exhausted" or self.native_tool_owner
                or getattr(self.provider.route, "privacy", None) not in ("local", "local_only")):
            return
        later = turn != 1
        try:
            body = self._budget_body(replace(turn_base, tools=(),
                messages=turn_base.messages[:base_count] if later else turn_base.messages))
            schema_bytes = mediated_tool_schema_reservation_bytes(self.provider, max_output_tokens=turn_base.max_output_tokens)
            fixed = self._estimate_tokens(body, turn_base.max_output_tokens)
            fixed += tokens_for(schema_bytes, self._bytes_per_token, round_up=False)
            history = 0
            history_bytes = 0
            if later:
                if messages is None or type(base_count) is not int or context_version is None:
                    return
                history_bytes = (len(context_encoded(minimum_projection_rows(messages, base_count, version=context_version)))
                    - len(context_encoded([m.as_dict() for m in messages[:base_count]])))
                history = tokens_for(history_bytes, self._bytes_per_token)
            needed = fixed + max(0, history)
            window = int(self.context_tokens)
        except Exception:
            return
        if needed <= window:
            return  # The numbers would not explain the refusal; keep today's error rather than invent one.
        needed, history = int(needed), int(max(0, history))
        if later:
            refusal = ModelProviderError(
                "context_budget_exhausted",
                f"{error} After {turn - 1} turns: this model's window is {window} tokens per sequence; the next turn "
                f"needs about {needed}, of which the step's history needs about {history} even archived. Use a route "
                "with a larger window or fewer sequences, or split the task.")
        else:
            refusal = ModelProviderError(
                "context_budget_exhausted",
                f"{error} Before the first model call: this model's window is {window} tokens per sequence; this step "
                f"needs about {needed}. Use a route with a larger window or fewer sequences.")
        carry_request_size(refusal, error, needed)
        if request_context_need(refusal) is None:
            refusal.request_context_need = (len(body) + schema_bytes + max(0, history_bytes),
                                            turn_base.max_output_tokens + HTTP_CONTEXT_OVERHEAD_TOKENS)
        self._window_row(error, refusal, turn_base.request_id, _WINDOW_WORDS["later" if later else "first"], details={
            "window_tokens_per_sequence": window, "needed_tokens": needed,
            **({"turn": turn, "history_tokens": history, "turns_done": turn - 1} if later else {})},
            message=("This step's history no longer fits this local model's window for one sequence, even "
                     "archived; the step stops here." if later else
                     "This step does not fit this local model's window for one sequence; no model call was made."))
        raise refusal from error

    def _window_row(self, error, refusal, run_id, words, *, details, message):
        """C4: the local-window refusal's durable limit row in the one-count chain (failure_mark). It declares the
        failure with the refusal's own code (context_budget_exhausted), fixed words and the whole numbers it carries.
        When a row further in already counted this refusal (the provider's refusal at the send: its route row or the
        runner's turn row marked `error`), this row passes it on; else it is the counted row and, once written, marks
        the refusal it raises, so the rows above pass it on. What is raised is unchanged. It can't fail the step."""
        event_type = "harness.model_tools.context.local_window_too_small"
        try:
            from .failure_mark import passing_on, written
            from .log_failure import failure_fields
            row = {**details, **failure_fields(code="context_budget_exhausted", words=words)}
            row = passing_on(error, event_type=event_type, outcome="refused", details=row)
            if row.get("failure_passed_on") is True:
                row = {key: value for key, value in row.items() if key != "failure"}
        except Exception:
            row = dict(details)
        if self._emit(event_type=event_type, level="WARNING", message=message, outcome="refused", details=row,
                      run_id=run_id, durable=True):
            try:
                from .failure_mark import written
                written(refusal, event_type=event_type, outcome="refused", details=row)
            except Exception:
                pass

    def _fresh_archive_row(self, base, messages, payload, turn, budget, store):
        """ctxfit1 (b1): one durable row for a turn whose newest tool results went to the archive because this model's
        window could not hold them whole. Counts and bytes only: no content, tool arguments or file names. Older
        exchanges archive as a matter of course and are not reported. It can't fail a turn."""
        try:
            latest = max((index for index, message in enumerate(messages) if message.role == "assistant"), default=None)
            replaced = payload.get("replaced_indexes")
            if replaced is None:  # Newer versions keep it in the saved source manifest.
                replaced = json.loads(read_context_artifact(store, payload["source_manifest"],
                                                            version=projection_version(payload)))["replaced_indexes"]
            fresh = [index for index in replaced
                     if type(index) is int and latest is not None and latest < index < len(messages)
                     and messages[index].role == "tool"]
            if not fresh:
                return
            sizes = [len(context_encoded([messages[index].as_dict()])) for index in fresh]
            self._emit(event_type="harness.model_tools.context.fresh_result_archived", level="INFO",
                       message=("A new tool result was larger than this model's window allows, so AR kept it in the "
                                "turn's archive; the model reads it back in pages."),
                       outcome="archived",
                       details={"turn": turn, "results": len(fresh), "result_bytes": sum(sizes),
                                "largest_result_bytes": max(sizes), "window_tokens": int(self.context_tokens),
                                "message_budget_bytes": int(budget)},
                       run_id=base.request_id, durable=True)
        except Exception:
            pass

    def _budget_execution_key(self, run_id: str) -> str:
        return "model-budget-" + _sha256(_canonical_json(
            [self.tool_executor.operation_graph.stream_id, run_id],
            name="model task budget identity",
        ))

    def _budget_binding(self, base_request_sha256: str) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
            "base_request_sha256": base_request_sha256,
            "catalog_sha256": self.catalog.catalog_sha256,
            "routing_receipt_sha256": self.catalog.routing_receipt_sha256,
        }

    def _validate_budget_event(
        self,
        event: HarnessEvent,
        exact: Mapping[str, Any],
        *,
        terminal: bool,
    ) -> dict[str, Any]:
        payload = dict(event.payload)
        fields = set(exact) | {"duration_ns", "started_at_ns", "deadline_ns"}
        if "bytes_per_token" in payload:
            fields.add("bytes_per_token")
            if not valid_bytes_per_token(payload["bytes_per_token"]):
                raise MediatedModelToolTurnIndeterminate("task budget has invalid bytes-per-token")
        if "wire_allowance" in payload:
            fields.add("wire_allowance")
            if type(payload["wire_allowance"]) is not int or payload["wire_allowance"] != HTTP_STREAM_ALLOWANCE_BYTES:
                raise MediatedModelToolTurnIndeterminate("task budget has invalid wire allowance")
        if "parent_deadline_unix_ns" in payload:
            fields.add("parent_deadline_unix_ns")
            parent = payload["parent_deadline_unix_ns"]
            if type(parent) is not int or parent < 0:
                raise MediatedModelToolTurnIndeterminate("task budget has invalid enclosing deadline")
        if terminal:
            fields |= {"error_code", "reason"}
        if set(payload) != fields or any(
            payload.get(key) != value for key, value in exact.items()
        ):
            raise MediatedModelToolTurnIndeterminate("task budget event differs from exact run")
        if any(
            isinstance(payload[key], bool) or not isinstance(payload[key], int)
            for key in ("duration_ns", "started_at_ns", "deadline_ns")
        ):
            raise MediatedModelToolTurnIndeterminate("task budget timestamps must be integers")
        if (
            not 1_000_000_000 <= payload["duration_ns"] <= MAX_STEP_TASK_BUDGET_SECONDS * 1_000_000_000
            or payload["started_at_ns"] < 0
            or payload["deadline_ns"] != payload["started_at_ns"] + payload["duration_ns"]
        ):
            raise MediatedModelToolTurnIndeterminate("task budget event has invalid bounds")
        if terminal and (
            payload["error_code"] != "task_timeout"
            or payload["reason"] not in ("clock_rollback", "deadline_exhausted")
        ):
            raise MediatedModelToolTurnIndeterminate("task timeout event has invalid failure")
        return payload

    def _load_task_budget(
        self,
        run_id: str,
        base_request_sha256: str,
        cancellation: CancellationSignal | None,
        bytes_per_token=DEFAULT_BYTES_PER_TOKEN,
        wire_allowance=0,
    ) -> tuple[_TaskBudget, dict[str, Any]]:
        graph = self.tool_executor.operation_graph
        exact = self._budget_binding(base_request_sha256)
        with graph.event_store.acquire_execution_lease(self._budget_execution_key(run_id)):
            events = self._events(run_id)
            bound = False
            for event in events:
                telemetry = event.event_type == "model.usage.observed"
                for key, value in exact.items():
                    if telemetry and key == "schema_version":
                        # Usage has its own diagnostic schema. Still refuse any
                        # conflicting execution hashes it might carry.
                        continue
                    if key in event.payload and event.payload[key] != value:
                        raise MediatedModelToolTurnIndeterminate("task history differs from exact run")
                # Telemetry cannot establish authority; its timestamps still
                # count toward the original budget below.
                bound = bound or (not telemetry and event.payload.get("base_request_sha256") == base_request_sha256)
            if events and not bound:
                raise MediatedModelToolTurnIndeterminate("legacy task history lacks exact request binding")
            if any(
                isinstance(event.occurred_at_ns, bool)
                or not isinstance(event.occurred_at_ns, int)
                or event.occurred_at_ns < 0
                for event in events
            ):
                raise MediatedModelToolTurnIndeterminate("task history has invalid clock observations")
            saved = self._single_event(events, "mediated_model_turn.budget_started")
            terminal = self._single_event(events, "mediated_model_turn.task_timeout")
            if terminal is not None and saved is None:
                raise MediatedModelToolTurnIndeterminate("task timeout lacks its budget event")
            attached_monotonic_ns = time.monotonic_ns()
            attached_wall_ns = self.tool_executor.clock_ns()
            if saved is None:
                # A legacy incomplete run is charged from its earliest retained
                # event. Its first migrated duration is then immutable.
                started_at_ns = min(
                    (event.occurred_at_ns for event in events),
                    default=attached_wall_ns,
                )
                payload = {
                    **exact,
                    "duration_ns": self.task_budget_ns,
                    "started_at_ns": started_at_ns,
                    "deadline_ns": started_at_ns + self.task_budget_ns,
                }
                if bytes_per_token != DEFAULT_BYTES_PER_TOKEN:
                    payload["bytes_per_token"] = bytes_per_token
                if wire_allowance:
                    payload["wire_allowance"] = wire_allowance
                marker = self._single_event(events, POLICY_EVENT)
                limits = (self._validated_run_limits(marker.payload["run_limits"])
                          if marker is not None and "run_limits" in marker.payload else None)
                if limits is not None and limits["feedback_version"] >= 2:
                    parent = cancellation_deadline_unix_ns(cancellation)
                    if parent is not None:
                        payload["parent_deadline_unix_ns"] = parent
                saved = self._append(
                    run_id,
                    suffix="budget-started",
                    event_type="mediated_model_turn.budget_started",
                    payload=payload,
                )
            payload = self._validate_budget_event(saved, exact, terminal=False)
            if terminal is not None:
                failure = self._validate_budget_event(terminal, exact, terminal=True)
                if failure != {**payload, "error_code": failure["error_code"], "reason": failure["reason"]}:
                    raise MediatedModelToolTurnIndeterminate("task timeout differs from saved budget")
                if cancellation is not None and cancellation.is_set():
                    raise ModelExecutionCancelled()
                raise ModelProviderError("task_timeout", f"Task budget stopped: {failure['reason']}")
            observed_wall_ns = max(
                [payload["started_at_ns"], *(event.occurred_at_ns for event in events)]
            )
            marker = self._single_event(events, POLICY_EVENT)
            run_limits = (self._validated_run_limits(marker.payload["run_limits"])
                          if marker is not None and "run_limits" in marker.payload else None)
            extended = self._validated_extensions(events, exact, payload)
            budget = _TaskBudget(
                cancellation,
                self.tool_executor.clock_ns,
                deadline_ns=extended[-1] if extended else payload["deadline_ns"],
                observed_wall_ns=observed_wall_ns,
                attached_wall_ns=attached_wall_ns,
                attached_monotonic_ns=attached_monotonic_ns,
                run_limits=run_limits,
                feedback_started_ns=payload["started_at_ns"],
                feedback_parent_deadline_ns=payload.get("parent_deadline_unix_ns"),
            )
            budget.lease = self._step_lease()  # Source307b
            budget.extensions = len(extended)
            if self.task_budget_extension_ns:
                budget.extension_ns = self.task_budget_extension_ns
                budget.persist_extension = (lambda count, at_ns, deadline_ns:
                    self._persist_budget_extension(run_id, exact, count, at_ns, deadline_ns))
            return budget, payload

    def _validated_extensions(self, events, exact, payload) -> list[int]:
        """Source307b: the step's recorded extensions in order; each one's deadline after the one before."""
        rows = [event for event in events if event.event_type == "mediated_model_turn.budget_extended"]
        deadlines, before = [], payload["deadline_ns"]
        for count, event in enumerate(rows, 1):
            row = dict(event.payload)
            if set(row) != set(exact) | {"count", "at_ns", "deadline_ns"} or any(
                    row.get(key) != value for key, value in exact.items()):
                raise MediatedModelToolTurnIndeterminate("task budget extension differs from exact run")
            if (any(type(row[key]) is not int for key in ("count", "at_ns", "deadline_ns"))
                    or row["count"] != count or row["deadline_ns"] <= before or row["at_ns"] < 0):
                raise MediatedModelToolTurnIndeterminate("task budget extension has invalid bounds")
            deadlines.append(row["deadline_ns"])
            before = row["deadline_ns"]
        return deadlines

    def _persist_budget_extension(self, run_id, exact, count, at_ns, deadline_ns) -> None:
        graph = self.tool_executor.operation_graph
        with graph.event_store.acquire_execution_lease(self._budget_execution_key(run_id)):
            self._append(run_id, suffix=f"budget-extended-{count}", event_type="mediated_model_turn.budget_extended",
                         payload={**exact, "count": count, "at_ns": at_ns, "deadline_ns": deadline_ns})
        try:  # Recorded: the extension counts. Telemetry after it never undoes that.
            self._emit(event_type="harness.model_tools.task_budget_extended", level="INFO",
                       message="The step was still progressing at its budget, so its budget was extended",
                       outcome="extended", details={"count": count, "deadline_ns": deadline_ns}, run_id=run_id)
        except Exception:
            pass

    def _step_lease(self):
        """Source307b: this workload's lease, which the step's moving deadline renews; None when it can't be read
        (the deadline then doesn't move). The one bound for this step's work when it is the same lease, so the
        budget and an own-tools job renew one object under one lock."""
        from .step_lease import StepLease, current
        shared = current()
        if (shared is not None and shared.lease_id == self.workload.lease_id
                and shared.fencing_token == self.workload.fencing_token):
            return shared
        try:
            broker = self.tool_executor.resource_broker
            receipt = broker.lease_view(self.workload.lease_id).receipt
            if receipt.fencing_token != self.workload.fencing_token:
                return None
            return StepLease.of(broker, receipt)
        except Exception as noted:
            note_failure("mediated_model_turn.step_lease_failed",
                         "The step's resource lease could not be read; the step's deadline cannot move and it ends at its own deadline.",
                         component="mediated_model_tool_runner",
                         error=noted, code="step_lease_unreadable")
            return None

    def _persist_task_timeout(
        self,
        run_id: str,
        payload: Mapping[str, Any],
        budget: _TaskBudget,
    ) -> None:
        graph = self.tool_executor.operation_graph
        with graph.event_store.acquire_execution_lease(self._budget_execution_key(run_id)):
            events = self._events(run_id)
            prior = self._single_event(events, "mediated_model_turn.task_timeout")
            if prior is not None:
                failure = self._validate_budget_event(
                    prior, self._budget_binding(str(payload["base_request_sha256"])),
                    terminal=True,
                )
                if failure != {**payload, "error_code": failure["error_code"], "reason": failure["reason"]}:
                    raise MediatedModelToolTurnIndeterminate("task timeout differs from saved budget")
                return
            self._append(
                run_id,
                suffix="task-timeout",
                event_type="mediated_model_turn.task_timeout",
                payload={
                    **payload,
                    "error_code": "task_timeout",
                    "reason": budget.reason or "deadline_exhausted",
                },
            )
        self._emit(
            event_type="harness.model_tools.task_timeout",
            level="ERROR",
            message="Task time budget exhausted or wall clock moved backwards",
            outcome="failed",
            details={"error_code": "task_timeout", "reason": budget.reason},
            run_id=run_id,
        )

    @staticmethod
    def _correlation_id(run_id: str) -> str:
        return f"model-tools/{run_id}"

    def _events(self, run_id: str) -> tuple[HarnessEvent, ...]:
        graph = self.tool_executor.operation_graph
        return graph.event_store.read_correlation(
            graph.stream_id,
            self._correlation_id(run_id),
        )

    def _append(
        self,
        run_id: str,
        *,
        suffix: str,
        event_type: str,
        payload: Mapping[str, Any],
        occurred_at_ns: int | None = None,
    ) -> HarnessEvent:
        graph = self.tool_executor.operation_graph
        events = graph.event_store.append_command(
            command_id=f"model-tools:{run_id}:{suffix}",
            command={
                "schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
                "event_type": event_type,
                "payload": dict(payload),
            },
            stream_id=graph.stream_id,
            stream_kind="operation",
            session=graph.session,
            operation_id=graph.operation_id,
            correlation_id=self._correlation_id(run_id),
            events=(HarnessEventSpec(event_type=event_type, payload=payload, occurred_at_ns=occurred_at_ns),),
        )
        return events[0]

    # Source341a: the log detail rows (log_detail, full only): typed facts of a turn and of a tool use, never
    # arguments, results or model text. Written after the step is recorded; never raising.
    def _detail_ids(self, run_id: str, request_id: str | None = None) -> dict:
        return {"run_id": run_id, "operation_id": self.workload.operation_id,
                "workload_id": self.workload.workload_id, "lease_id": self.workload.lease_id,
                **({"request_id": request_id} if request_id else {})}

    def _detail_turn_row(self, run_id: str, turn: int, request_id: str, result) -> None:
        if not log_detail.FULL:
            return
        try:
            usage = result.usage.as_dict() if result.usage is not None else {}
            for key in ("cached_prompt_tokens", "reasoning_tokens"):
                if type(getattr(result, key, None)) is int:
                    usage[key] = getattr(result, key)
            log_detail.turn_row(
                "harness.model_tools.turn", turn=turn, component="mediated_model_tool_runner", usage=usage,
                latency_ms=result.latency_ms, first_token_ms=result.time_to_first_token_ms,
                finish_reason=result.finish_reason, model=result.observed_model or result.requested_model,
                tool_call_count=len(result.tool_calls), request_bytes=result.request_bytes,
                response_bytes=result.response_bytes, stream_event_count=result.stream_event_count,
                correlation=self._detail_ids(run_id, request_id), provider_id=result.provider_id)
        except Exception:
            pass

    def _detail_tool_row(self, run_id: str, turn: int, index: int, tool_id: str, receipt, arguments, *,
                         failed: bool, passed: dict | None = None) -> None:
        if not log_detail.FULL:
            return
        try:
            artifact = receipt.result_artifact
            log_detail.tool_row(
                "harness.model_tools.tool", tool=tool_id, outcome="failed" if failed else "completed",
                component="mediated_model_tool_runner", turn=turn, index=index,
                duration_ms=(receipt.completed_at_ns - receipt.started_at_ns) / 1_000_000, status=receipt.status,
                error_code=receipt.error_code, replayed=receipt.replayed,
                argument_bytes=log_detail.json_bytes(arguments),
                result_bytes=None if artifact is None else artifact.size_bytes,
                correlation=self._detail_ids(run_id),
                # STEP1-D (F11): the executor's harness.tool.failed counts this call; this row passes it on.
                **({"passed_on": passed.get("code") or receipt.error_code, "passed_on_kind": passed.get("kind")}
                   if passed is not None else {}))
        except Exception:
            pass

    def _emit(
        self,
        *,
        event_type: str,
        level: str,
        message: str,
        outcome: str,
        details: Mapping[str, Any],
        run_id: str,
        durable: bool = True,
    ) -> bool:
        """STEP1-G (G-1): True only when the log's write returned (the runner then marks a failure's error)."""
        if self.debug_log is None:
            return False
        try:
            self.debug_log.emit(
                level=level,
                event_type=event_type,
                component="mediated_model_tool_runner",
                message=message,
                correlation={
                    "run_id": run_id,
                    "operation_id": self.workload.operation_id,
                    "workload_id": self.workload.workload_id,
                    "lease_id": self.workload.lease_id,
                },
                details=details,
                outcome=outcome,
                durable=durable,
            )
            return True
        except OperationDebugLogError:
            return False

    def _record_model_observation(self, run_id, payload, cancellation):
        """Retry only an idempotent receipt write after SQLite's busy wait expires.

        The provider result and immutable artifact already exist. Each append has
        the same command identity; no inference or tool effect is repeated. Two
        attempts retain the store's existing bounded lock waits.
        """
        for attempt in range(2):
            try:
                return self._append(
                    run_id, suffix=f"turn:{payload['turn']}:observed",
                    event_type="mediated_model_turn.model_observed", payload=payload,
                )
            except sqlite3.OperationalError as error:
                code = getattr(error, "sqlite_errorcode", None)
                if attempt or type(code) is not int or code & 0xff != sqlite3.SQLITE_BUSY:
                    raise
                if isinstance(cancellation, _TaskBudget):
                    cancellation.check()
                elif cancellation is not None and cancellation.is_set():
                    raise ModelExecutionCancelled() from error

    @staticmethod
    def _declared_effect(executor, tool_binding):
        """Source313a: the effect the called tool declares, or None when it can't be read (then it is not taken
        as read-only)."""
        try:
            return executor.registry.resolve(tool_binding.tool_id, tool_binding.tool_version).definition.effect
        except Exception:
            return None

    @staticmethod
    def _single_event(
        events: Sequence[HarnessEvent],
        event_type: str,
        *,
        turn: int | None = None,
    ) -> HarnessEvent | None:
        matches = [
            event
            for event in events
            if event.event_type == event_type
            and (turn is None or event.payload.get("turn") == turn)
        ]
        if len(matches) > 1:
            raise MediatedModelToolTurnIndeterminate(
                f"multiple {event_type} events exist for one exact run"
            )
        return None if not matches else matches[0]

    @staticmethod
    def _require_complete_result(result: ModelExecutionResult) -> None:
        if result.finish_reason == "length":
            raise ModelProviderError(
                "output_budget_exhausted",
                "provider reached the output token limit; this response is incomplete; "
                "review retained evidence and the output budget before a new request",
            )

    def _completed_outcome(
        self,
        events: Sequence[HarnessEvent],
        *,
        base_request_sha256: str,
        context_version: int = 1,
    ) -> MediatedModelToolTurnOutcome | None:
        event = self._single_event(events, "mediated_model_turn.completed")
        if event is None:
            return None
        payload = dict(event.payload)
        expected = {
            "base_request_sha256",
            "catalog_sha256",
            "inline_outcome" if self.chat_reply and "inline_outcome" in payload else "outcome_artifact",
            "outcome_sha256",
            "routing_receipt_sha256",
            "schema_version",
        }
        if set(payload) != expected:
            raise MediatedModelToolTurnIndeterminate(
                "completed model tool event has incorrect fields"
            )
        exact = {
            "base_request_sha256": base_request_sha256,
            "catalog_sha256": self.catalog.catalog_sha256,
            "routing_receipt_sha256": self.catalog.routing_receipt_sha256,
            "schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
        }
        if any(payload[field] != value for field, value in exact.items()):
            raise MediatedModelToolTurnIndeterminate(
                "completed model tool event differs from the exact run"
            )
        graph = self.tool_executor.operation_graph
        outcome = read_chat_outcome(event, graph.artifact_store, graph.event_store)
        partial = self._single_event(events, "mediated_model_turn.partial_answer")
        if partial is None:
            self._require_complete_result(outcome.final_result)
        else:
            tokens = partial.payload.get("max_output_tokens")
            if (not self.chat_reply or partial.payload.get("base_request_sha256") != base_request_sha256
                    or partial.payload.get("request_id") != outcome.final_result.request_id
                    or outcome.final_result.finish_reason != "length" or not outcome.final_result.content.strip()
                    or type(tokens) is not int or not 1 <= tokens <= 32768):
                raise MediatedModelToolTurnIndeterminate("partial chat answer differs from its saved allowance")
            outcome = replace(outcome, final_result=replace(outcome.final_result, chat_limit_tokens=tokens))
        # Older versions could complete after accepting a truncated tool-call
        # batch. Preserve those historical effects, but do not qualify the run
        # as complete on replay. Every observed artifact remains authoritative.
        for observed in events:
            if observed.event_type != "mediated_model_turn.model_observed":
                continue
            if any(observed.payload.get(field) != value for field, value in exact.items()):
                raise MediatedModelToolTurnIndeterminate("observed model tool turn differs from completed run")
            result = self._read_observed_result(observed)
            if result.request_id == outcome.final_result.request_id:
                outcome = replace(outcome, final_result=replace(outcome.final_result,
                    chat_archive_failed=result.chat_archive_failed or outcome.final_result.chat_archive_failed,
                    wire_reasoning_effort=result.wire_reasoning_effort))
            if self.chat_reply and result.finish_reason == "length":
                if partial is not None and result.as_dict() == outcome.final_result.as_dict():
                    continue
                retry = self._single_event(events, "mediated_model_turn.thinking_retry", turn=observed.payload["turn"])
                if (retry is not None and retry.payload.get("base_request_sha256") == base_request_sha256
                        and retry.payload.get("retry") is not None):
                    continue
            self._require_complete_result(result)
        retried = self.chat_reply and any(e.event_type == "mediated_model_turn.thinking_retry"
                                          and e.payload.get("retry") is not None for e in events)
        seen_rollovers = set()
        for checkpoint in events:
            if checkpoint.event_type != ROLLOVER_EVENT:
                continue
            self._validate_rollover_binding(checkpoint, base_request_sha256, context_version=context_version)
            turn = checkpoint.payload["turn"]
            if turn in seen_rollovers or turn > outcome.turn_count + int(retried):
                raise MediatedModelToolTurnIndeterminate("duplicate or future context rollover")
            seen_rollovers.add(turn)
            try:
                validate_projection(self.tool_executor.operation_graph.artifact_store, checkpoint.payload, version=context_version)
            except (ValueError, TypeError, KeyError, OSError) as error:
                raise MediatedModelToolTurnIndeterminate("context rollover integrity verification failed") from error
        if seen_rollovers:
            try:
                for receipt in outcome.tool_receipts:
                    if receipt.result_artifact is not None:
                        self.tool_executor.operation_graph.artifact_store.read(receipt.result_artifact)
            except (ValueError, TypeError, OSError) as error:
                raise MediatedModelToolTurnIndeterminate("archived tool receipt artifact integrity verification failed") from error
        return replace(outcome, replayed=True)

    def _turn_request(
        self,
        base: ModelRequest,
        messages: Sequence[ModelMessage],
        turn: int,
        definitions: tuple[ModelToolDefinition, ...],
    ) -> ModelRequest:
        request_id = (
            base.request_id
            if turn == 1
            else _hash_id("model-turn", base.request_id, str(turn))
        )
        request = ModelRequest(
            request_id=request_id,
            messages=tuple(messages),
            max_output_tokens=base.max_output_tokens,
            chat_output_limit=base.chat_output_limit,
            temperature=base.temperature,
            top_p=base.top_p,
            top_k=base.top_k,
            min_p=base.min_p,
            reasoning_effort=base.reasoning_effort,
            stream=base.stream,
            require_json_object=base.require_json_object,
            tools=definitions,
        )
        if len(_canonical_json(request.as_dict(), name="bounded model tool request")) > MAX_MODEL_REQUEST_BYTES:
            raise ModelProviderError("context_budget_exhausted", "exact provider request exceeds the encoded request bound")
        return request

    @staticmethod
    def _context_tool_limit(context_tokens: int) -> int:
        """Use TQ's proven 4/8/12/16/20 context ladder, then grow slowly."""

        if context_tokens <= 4_096:
            return 4
        if context_tokens <= 8_192:
            return 8
        if context_tokens <= 16_384:
            return 12
        if context_tokens <= 32_768:
            return 16
        if context_tokens <= 65_536:
            return 20
        doublings = max(0, context_tokens.bit_length() - (65_536).bit_length())
        return min(128, 20 + 4 * doublings)

    @staticmethod
    def _definition_bytes(definition: ModelToolDefinition) -> int:
        return len(
            _canonical_json(
                definition.as_provider_dict(),
                name="provider model tool definition",
            )
        )

    @staticmethod
    def _selection_terms(messages: Sequence[ModelMessage]) -> frozenset[str]:
        latest = next(
            (message.content for message in reversed(messages) if message.role == "user"),
            "",
        )
        ignored = {
            "about", "after", "again", "also", "and", "are", "can", "for",
            "from", "have", "into", "just", "need", "that", "the", "their",
            "this", "tool", "tools", "use", "user", "want", "with", "you",
        }
        return frozenset(
            token
            for token in re.findall(r"[a-z0-9][a-z0-9_.-]+", latest.casefold())
            if len(token) > 2 and token not in ignored
        )

    def _catalog_rows(self, messages, promoted_tool_ids, *, context_read, context_version):
        all_bindings = dict(self.catalog.binding_by_provider_name)
        rows = list(zip(self.catalog.bindings, self.catalog.definitions, strict=True))
        if context_read:
            definition = self._context_read_definitions[context_version]
            if "tool.invoke" not in self.routing_binding.role.authorities or READ_TOOL_NAME in all_bindings:
                raise MediatedModelToolTurnIndeterminate("context reader authority or name conflicts")
            binding = MediatedModelToolBinding(READ_TOOL_NAME, READ_TOOL_ID, definition.version,
                                               definition.definition_sha256)
            model_definition = ModelToolDefinition(READ_TOOL_NAME, definition.description,
                                                   _plain_json(definition.argument_schema))
            rows.append((binding, model_definition))
            all_bindings[READ_TOOL_NAME] = binding
        if context_version >= 8:
            # The saved wire policy must explicitly retain optional arguments.
            # Some hosted routes normalize omitted strict to required fields,
            # making valid add/patch alternatives impossible to express. Local
            # validation and execution authority remain unchanged. Versions1-7
            # keep their exact previous requests, including an omitted flag.
            rows = [(binding, ModelToolDefinition(**{**definition.as_dict(), 'strict': False}))
                    for binding, definition in rows]
        by_tool_id = {binding.tool_id: (binding, definition) for binding, definition in rows}
        prior_provider_names = {call.name for message in messages for call in message.tool_calls}
        prior_tool_ids = {all_bindings[name].tool_id for name in prior_provider_names if name in all_bindings}
        forced_ids = (set(_DISCOVERY_TOOL_IDS).intersection(by_tool_id)
                      | (set(promoted_tool_ids) if context_version < 36 else set())
                      | prior_tool_ids | ({READ_TOOL_ID} if context_read else set()))
        if context_version >= 20:
            forced_ids.update(self.required_tool_ids)
        if context_version >= 36:
            forced_ids.update(self._host_asked_on_page)  # Source343a: what the host asks for is on the page.
        # A closed public-research catalog needs no discovery detour. Reserve
        # its complete legal surface before context projection as well as final
        # selection, so archive recall cannot evict the next source fetch.
        # Unknown/additional tools and explicit discovery keep ordinary paging.
        public_ids = set(by_tool_id) - _DISCOVERY_TOOL_IDS - {READ_TOOL_ID}
        if (context_version >= 34 and not self.native_tool_owner
                and self.routing_binding.phase == "operation.public-research.worker"
                and public_ids and public_ids <= {"web.read_page", "web.search"}
                and not (set(promoted_tool_ids) | set(self.required_tool_ids) | prior_tool_ids)
                        .intersection(_DISCOVERY_TOOL_IDS)):
            rows = [row for row in rows if row[0].tool_id not in _DISCOVERY_TOOL_IDS]
            all_bindings = {binding.provider_name: binding for binding, _ in rows}
            forced_ids.difference_update(_DISCOVERY_TOOL_IDS)
            forced_ids.update(public_ids)
        unknown_promotions = sorted((forced_ids | set(promoted_tool_ids)) - set(by_tool_id))
        if unknown_promotions:
            raise MediatedModelToolTurnError(
                "promoted tool is outside the exact routed catalog: " + ", ".join(unknown_promotions))
        return rows, all_bindings, forced_ids

    def _turn_catalog(
        self,
        base: ModelRequest,
        messages: Sequence[ModelMessage],
        promoted_tool_ids: set[str],
        *,
        context_read: bool = False,
        context_version: int = 1,
        preferred_tool_ids: Sequence[str] = (),
        ordered_tool_preferences: bool = False,
        context_sized_tool_preferences: bool = False,
        completion_tool_page: bool = False,
        completion_tool_history: bool = False,
        recent_schema_page_bytes: int = 24 * 1024,
        fit_leading_tool_schema: int = 0,
        schema_lookup_choices: bool = False,
        initial_self_inspection: bool = False,
        complete_research_tools: bool = False,
        selection_messages: Sequence[ModelMessage] | None = None,
        final_answer_only: bool = False,
        counted_budget=None,
        promoted_schema_ceiling: bool = False,
    ) -> tuple[
        tuple[ModelToolDefinition, ...],
        Mapping[str, MediatedModelToolBinding],
        Mapping[str, Any],
    ]:
        """Select a deterministic context-sized schema page for one provider turn."""

        if self.native_tool_owner:
            visibility = {
                "tool_surface_owner": "native_harness",
                "native_tools_external": True,
                "context_tokens": None,
                "catalog_tool_count": len(self.catalog.definitions),
                "advertised_tool_count": 0,
                "hidden_tool_count": len(self.catalog.definitions),
                "promoted_tool_ids": [],
                "schema_budget_bytes": 0,
                "schema_bytes": 0,
                "final_answer_reserve_tokens": base.max_output_tokens,
            }
            return (), MappingProxyType({}), MappingProxyType(visibility)

        if final_answer_only:
            # The existing last-turn boundary forbids tools. Validate and size
            # the actual tool-free envelope rather than schemas discarded later.
            rows, _bindings, _forced = self._catalog_rows(messages, promoted_tool_ids,
                context_read=context_read, context_version=context_version)
            request = replace(base, messages=tuple(messages), tools=())
            raw = self._budget_body(request)
            excess = self._request_context_excess(request, raw, counted_budget)
            if excess > 0:
                raise _ContextRequestCapacityError("exact final answer request and reserve exceed context capacity", excess)
            hidden = [binding.tool_id for binding, _ in rows]
            return (), MappingProxyType({}), MappingProxyType({
                "tool_surface_owner": "agent_rocko", "native_tools_external": False,
                "context_tokens": int(self.context_tokens),
                "estimated_prompt_tokens": self._estimate_tokens(raw, 0),
                "catalog_tool_count": len(rows), "advertised_tool_count": 0,
                "hidden_tool_count": len(hidden), "advertised_tool_ids": [], "hidden_tool_ids": hidden,
                "promoted_tool_ids": sorted(promoted_tool_ids),
                "schema_lookup_choice_count": 0, "schema_lookup_choice_bytes": 0,
                "schema_budget_bytes": 0, "schema_bytes": 0,
                "final_answer_reserve_tokens": base.max_output_tokens, "final_answer_only": True})

        context_tokens = int(self.context_tokens)
        message_bytes = len(
            _canonical_json(
                [item.as_dict() for item in messages],
                name="model messages for context budgeting",
            )
        )
        estimated_prompt_tokens = tokens_for(message_bytes, self._bytes_per_token)
        reserve_tokens = base.max_output_tokens
        remaining_tokens = context_tokens - estimated_prompt_tokens - reserve_tokens - 256
        if context_version >= 3:
            bare_bytes = len(self._budget_body(base))
            bare_bytes += message_bytes - len(context_encoded([item.as_dict() for item in base.messages]))
            remaining_tokens = context_tokens - (tokens_for(bare_bytes, self._bytes_per_token)
                                                   + reserve_tokens + HTTP_CONTEXT_OVERHEAD_TOKENS)
        counted_room = None
        if counted_budget is not None:
            counted = counted_budget.count(replace(base, messages=tuple(messages), tools=()))
            if counted is not None:
                remaining_tokens = context_tokens - counted - reserve_tokens - HTTP_CONTEXT_OVERHEAD_TOKENS
                counted_room = self._context_bytes(remaining_tokens)
        # Source273: whether the messages fit is the ceiling's question; what is left for schemas is the working
        # target's, and none is left once the messages pass it.
        headroom = remaining_tokens + int(self.context_ceiling) - context_tokens
        if headroom < 0 or (headroom == 0 and context_version < 3):
            raise ModelProviderError(
                "context_budget_exhausted",
                "model messages and final-answer reserve exhaust the declared context",
            )
        ceiling_counted_room = None if counted_room is None else self._context_bytes(headroom)
        if remaining_tokens < 0:
            remaining_tokens, counted_room = 0, (None if counted_room is None else 0)
        schema_budget = min(
            mediated_tool_schema_reservation_bytes(
                self.provider,
                max_output_tokens=base.max_output_tokens,
            ),
            self._context_bytes(remaining_tokens),
        )
        if context_version >= 3:
            schema_budget = min(
                mediated_tool_schema_reservation_bytes(self.provider, max_output_tokens=base.max_output_tokens),
                (max(0, self._context_bytes(context_tokens - reserve_tokens - HTTP_CONTEXT_OVERHEAD_TOKENS) - bare_bytes)
                 if counted_room is None else counted_room),
                MAX_MODEL_REQUEST_BYTES - bare_bytes,
            )
        if context_version >= 11:
            # Large contexts need not carry proportionally more unused schemas.
            # Explicitly discovered/required tools keep the full capacity below.
            schema_budget = min(schema_budget, 24 * 1024)
        required_schema_budget = schema_budget
        if context_version >= 6:
            # A small optional catalog page is an efficiency target, not a
            # reason to reject a required tool that fits the real request.
            required_schema_budget = min(
                MAX_MEDIATED_MODEL_TOOL_SCHEMA_BUDGET_BYTES,
                (max(0, self._context_bytes(context_tokens - reserve_tokens - HTTP_CONTEXT_OVERHEAD_TOKENS) - bare_bytes)
                 if counted_room is None else counted_room),
                MAX_MODEL_REQUEST_BYTES - bare_bytes,
            )
        forced_schema_budget = required_schema_budget
        if context_version >= 6 and int(self.context_ceiling) > context_tokens:
            # Source273: required and discovered schemas may use the room the route accepts (its ceiling). The
            # optional page targets keep the working size; the whole request is checked against the ceiling before use.
            forced_schema_budget = min(
                MAX_MEDIATED_MODEL_TOOL_SCHEMA_BUDGET_BYTES,
                (self._context_bytes(int(self.context_ceiling) - reserve_tokens - HTTP_CONTEXT_OVERHEAD_TOKENS) - bare_bytes
                 if ceiling_counted_room is None else ceiling_counted_room),
                MAX_MODEL_REQUEST_BYTES - bare_bytes,
            )
        if (context_version >= 11 and preferred_tool_ids and context_tokens >= 32768
                and recent_schema_page_bytes == 32 * 1024):
            # Reusing known schemas can save entire discovery turns. Let that
            # bounded page exceed the ordinary14% target, never the real budget.
            schema_budget = min(32 * 1024, required_schema_budget)
        preferred_schema_budget = schema_budget
        if (context_sized_tool_preferences and ordered_tool_preferences and preferred_tool_ids
                and self.routing_binding.phase == "chat" and context_tokens >= 32768):
            # Reuse the existing context-proportional target only for known
            # preferences. Ordinary optional tools keep the compact page;
            # crowded requests, reply reserves and hard limits remain binding.
            preferred_schema_budget = min(required_schema_budget, max(schema_budget,
                mediated_tool_schema_reservation_bytes(self.provider,
                    max_output_tokens=base.max_output_tokens)))
        rows, all_bindings, forced_ids = self._catalog_rows(
            messages, promoted_tool_ids, context_read=context_read, context_version=context_version)
        terms = self._selection_terms(messages if selection_messages is None else selection_messages)
        preference = {tool: 1000 - rank for rank, tool in enumerate(preferred_tool_ids)}
        explicit_terms = {term.rstrip(".") for term in terms}

        def score(row: tuple[MediatedModelToolBinding, ModelToolDefinition]) -> tuple[int, str]:
            binding, definition = row
            name = f"{binding.tool_id} {definition.name}".casefold()
            description = definition.description.casefold()
            value = preference.get(binding.tool_id, 0)
            if initial_self_inspection and binding.tool_id == "application.implementation.read":
                value += 1000
            if preference and ({binding.tool_id.casefold(), definition.name.casefold()} & explicit_terms):
                value += 2000  # An explicitly named current tool outranks recent history.
            for term in terms:
                if term in name:
                    value += 8
                elif term in description:
                    value += 2
            if binding.tool_id in promoted_tool_ids:
                value += 10_000
            if binding.tool_id in _DISCOVERY_TOOL_IDS:
                value += 20_000
            return (-value, binding.provider_name)

        named_tool_ids: frozenset[str] = frozenset()
        if context_version >= 43:
            # Source349a: a tool the person's latest message names (a specific term inside its ID or name) ranks
            # directly after the saved preferences and may use the preferred budget: the room the preferences leave,
            # never theirs. At most four, best score first. A term is specific when it is inside the ID or name of at
            # most four tools of this turn's catalog: a word that fits more tools than can be shown names none.
            # A tool that already ranks ahead of the preferences (exact name, self-inspection bootstrap) keeps its
            # place and budget and is never named. Disclosure only: the executor and every approval are unchanged.
            labels = [(row, f"{row[0].tool_id} {row[1].name}".casefold()) for row in rows]
            specific = [term for term in terms if sum(term in label for _, label in labels) <= 4]
            named_tool_ids = frozenset(binding.tool_id for binding, _definition in sorted(
                (row for row, label in labels
                 if row[0].tool_id not in forced_ids and row[0].tool_id not in preference
                 and row[0].tool_id not in promoted_tool_ids
                 and not ({row[0].tool_id.casefold(), row[1].name.casefold()} & explicit_terms)
                 and not (initial_self_inspection and row[0].tool_id == "application.implementation.read")
                 and any(term in label for term in specific)),
                key=score)[:4])

        def selection_order(row):
            binding, definition = row
            forced = binding.tool_id in forced_ids
            if context_version >= 36 and not forced and binding.tool_id in promoted_tool_ids:
                return (True, -1, 0, score(row))
            if not ordered_tool_preferences or forced:
                return (not forced, 0, 0, score(row))
            # A saved order must not be reversed by incidental word matches.
            # Explicit current tool names and self-inspection still outrank hints;
            # required/promoted tools, permissions and all byte limits are unchanged.
            explicit = bool({binding.tool_id.casefold(), definition.name.casefold()} & explicit_terms)
            bootstrap = initial_self_inspection and binding.tool_id == "application.implementation.read"
            rank = next((i for i, tool in enumerate(preferred_tool_ids) if tool == binding.tool_id), len(preferred_tool_ids))
            if context_version >= 43 and rank == len(preferred_tool_ids) and binding.tool_id not in named_tool_ids:
                rank += 1  # Source349a: named tools come first after the preferences.
            return (True, 0 if explicit or bootstrap else 1, rank, score(row))

        ordered = sorted(rows, key=selection_order)
        selection_priority = {binding.provider_name: index for index, (binding, _) in enumerate(ordered)}
        limit = max(self._context_tool_limit(context_tokens), len(forced_ids))
        selected: list[tuple[MediatedModelToolBinding, ModelToolDefinition]] = []
        selected_names: set[str] = set()
        schema_bytes = 0
        first_optional = True
        for row in ordered:
            binding, definition = row
            size = self._definition_bytes(definition)
            forced = binding.tool_id in forced_ids
            promoted_optional = context_version >= 36 and binding.tool_id in promoted_tool_ids
            if (completion_tool_page and not forced and not promoted_optional
                    and binding.tool_id != "application.orchestrators.read"
                    and not (completion_tool_history and binding.tool_id in preference)
                    and not ({binding.tool_id.casefold(), definition.name.casefold()} & explicit_terms)):
                # Keeps discovery, required/forced, promoted and explicitly named tools, and (Source255) the owner's
                # own recent tools when the saved completion_tool_history flag is set; markers saved without it keep
                # the evidence-only page. Other tools remain discoverable; this is a saved page policy, never an
                # authority restriction.
                continue
            if (context_version >= 31 and self.routing_binding.role.role_id == "orchestrator.primary"
                    and not forced and score(row)[0] == 0):
                # Keep discovery, known/required tools and positive relevance.
                # Available room is not a reason to add unrelated alphabetic
                # filler. This changes disclosure, never execution authority.
                continue
            if not forced and len(selected) >= limit:
                continue
            candidate_schema_bytes = schema_bytes + size
            if context_version >= 3:
                candidate = replace(base, messages=tuple(messages),
                                    tools=tuple([item[1] for item in selected] + [definition]))
                raw = self._budget_body(candidate)
                candidate_schema_bytes = len(raw) - bare_bytes
            if not forced and first_optional:
                first_optional = False
                # A relevant complete schema can exceed the ordinary14% target.
                # Saved v1 keeps24KiB. New v2 can use the existing32KiB large-context
                # page so a prerequisite fits beside the workflow schema. Every
                # required schema and the full answer reserve must still fit.
                # No promotion/authority is added; small or crowded contexts keep
                # discovery rather than truncating a schema or failing the turn.
                name = f"{binding.tool_id} {definition.name}".casefold()
                relevant = any(term in name or term in definition.description.casefold() for term in terms)
                page_ceiling = (32 * 1024 if fit_leading_tool_schema in (2, 3)
                                and context_tokens >= 32768 else 24 * 1024)
                ceiling = min(page_ceiling, required_schema_budget)
                if (fit_leading_tool_schema and context_version >= 13 and relevant
                        and schema_budget < candidate_schema_bytes <= ceiling):
                    # New workspace workers reserve only this complete schema.
                    # Extending the whole page to the ceiling also admits unused
                    # tools which churn as evidence grows. Required/discovered
                    # schemas keep their independent full-budget allowance.
                    schema_budget = candidate_schema_bytes if fit_leading_tool_schema == 3 else ceiling
            candidate_budget = forced_schema_budget if forced or promoted_optional else schema_budget
            if not forced and context_sized_tool_preferences and binding.tool_id in preference:
                candidate_budget = max(candidate_budget, preferred_schema_budget)
            if binding.tool_id in named_tool_ids:  # Source349a: the room the preferences leave.
                candidate_budget = max(candidate_budget, preferred_schema_budget)
            if candidate_schema_bytes > candidate_budget:
                if forced:
                    raise ModelProviderError(
                        "context_budget_exhausted",
                        "required discovery or promoted tool schemas exceed the context budget",
                    )
                continue
            selected.append(row)
            selected_names.add(binding.provider_name)
            schema_bytes = candidate_schema_bytes
        missing_forced = sorted(
            forced_ids - {binding.tool_id for binding, _definition in selected}
        )
        if missing_forced:
            raise ModelProviderError(
                "context_budget_exhausted",
                "required tool schemas could not be advertised within context: "
                + ", ".join(missing_forced),
            )
        omitted_discovery = []
        if (complete_research_tools and context_version >= 29
                and not set(self.required_tool_ids).intersection(_DISCOVERY_TOOL_IDS)
                and all(binding.provider_name in selected_names
                        for binding, _ in rows if binding.tool_id not in _DISCOVERY_TOOL_IDS)):
            # Every legal non-discovery schema is already complete in this
            # request. Discovery is retained unchanged on partial pages.
            omitted_discovery = sorted(binding.tool_id for binding, _ in selected
                                       if binding.tool_id in _DISCOVERY_TOOL_IDS)
            selected = [row for row in selected if row[0].tool_id not in _DISCOVERY_TOOL_IDS]
            selected_names = {binding.provider_name for binding, _ in selected}
            schema_bytes = len(self._budget_body(
                replace(base, messages=tuple(messages), tools=tuple(d for _, d in selected)))) - bare_bytes
        selected.sort(key=lambda row: row[0].provider_name)
        definitions = tuple(definition for _binding, definition in selected)
        lookup_choice_count = 0
        lookup_choice_bytes = 0
        if schema_lookup_choices and context_version >= 13:
            # Index only canonical role-visible tools, never synthetic recall tools.
            # A complete, small ID enum helps discover hidden schemas without a
            # separate catalog call. It is metadata, not invocation authority.
            ids = sorted(binding.tool_id for binding in self.catalog.bindings)
            if len(_canonical_json(ids, name="schema lookup choices")) <= 4096:
                for index, (binding, definition) in enumerate(selected):
                    if binding.tool_id != "tool.schema":
                        continue
                    parameters = definition.as_dict()["parameters"]
                    parameters["properties"]["tool_id"].update({
                        "enum": ids,
                        "description": "Choose an exact permitted tool ID to retrieve its complete schema. "
                            "Lookup does not invoke the selected tool or grant permission.",
                    })
                    augmented = replace(definition, parameters=parameters)
                    candidate = definitions[:index] + (augmented,) + definitions[index + 1:]
                    raw = self._budget_body(
                        replace(base, messages=tuple(messages), tools=candidate))
                    candidate_bytes = len(raw) - bare_bytes
                    extra_bytes = candidate_bytes - schema_bytes
                    # This optional index must never displace a selected schema,
                    # reduce the answer reserve, or make an otherwise valid turn fail.
                    if (0 <= extra_bytes <= 4096 and candidate_bytes <= required_schema_budget
                            and len(raw) <= MAX_MODEL_REQUEST_BYTES
                            and self._estimate_tokens(raw, base.max_output_tokens) <= context_tokens):
                        definitions = candidate
                        schema_bytes = candidate_bytes
                        lookup_choice_count = len(ids)
                        lookup_choice_bytes = extra_bytes
                    break
        backtracked = 0
        fit_candidates = set()
        promoted_over_target: list[str] = []
        if context_version >= 36:
            # A lookup offers a complete schema, not an obligation to retain all
            # discoveries forever. Preserve prior-call schemas for templates
            # that resolve historical names against the advertised definitions.
            by_name = {definition.name: definition for definition in definitions}

            def candidate_page():
                chosen = {binding.tool_id for binding, _ in selected}
                deferred = sorted(set(promoted_tool_ids) - chosen)
                names = []
                for tool_id in deferred:
                    if len(", ".join([*names, tool_id]).encode()) > 1024:
                        break
                    names.append(tool_id)
                suffix = (" Not callable this turn because their schemas do not fit: "
                          + ", ".join(names)
                          + (f"; {len(deferred)-len(names)} more" if len(names) < len(deferred) else "")
                          + ". Do not call these names or repeat schema lookup just to add them. "
                            "Use available tools or report the context limit.") if deferred else ""
                page = tuple(replace(by_name[binding.provider_name],
                    description=by_name[binding.provider_name].description + suffix)
                    if binding.tool_id == 'tool.schema' and suffix else by_name[binding.provider_name]
                    for binding, _ in selected)
                return replace(base, messages=tuple(messages), tools=page)

            def page_fits(request):
                raw = self._budget_body(request)
                fit_candidates.add(_sha256(raw))
                if counted_budget is not None:
                    return counted_budget.fits(request)
                return (len(raw) <= MAX_MODEL_REQUEST_BYTES
                        and self._estimate_tokens(raw, base.max_output_tokens) <= context_tokens)

            request = candidate_page()
            if not page_fits(request) and lookup_choice_count:
                # The optional lookup index loses room before useful schemas.
                by_name = {definition.name: definition for _, definition in selected}
                lookup_choice_count = lookup_choice_bytes = 0
                request = candidate_page()
            if not page_fits(request):
                original_size = len(selected)
                forced_rows = [row for row in selected if row[0].tool_id in forced_ids]
                optional = sorted((row for row in selected if row[0].tool_id not in forced_ids),
                    key=lambda row: (selection_priority[row[0].provider_name], row[0].provider_name))
                selected = forced_rows
                request = candidate_page()
                # Confirm the required-only page once, then binary-search a
                # deterministic priority prefix. Never spend one count per
                # evicted schema on a crowded small-context request.
                if not page_fits(request):
                    # Required-only pages can use the ceiling. Optional schemas
                    # are trimmed to the working size by page_fits.
                    excess = self._request_context_excess(request, self._budget_body(request), counted_budget)
                    if excess > 0:
                        raise _ContextRequestCapacityError(
                            'exact request, required schemas and answer reserve exceed context capacity', excess)
                best_rows, best_request = list(selected), request
                low, high = 1, len(optional)-1
                while low <= high:
                    middle = (low+high)//2
                    selected = sorted([*forced_rows, *optional[:middle]], key=lambda row: row[0].provider_name)
                    request = candidate_page()
                    if page_fits(request):
                        best_rows, best_request = list(selected), request
                        low = middle+1
                    else:
                        high = middle-1
                selected, request = best_rows, best_request
                if promoted_schema_ceiling and int(self.context_ceiling) > context_tokens:
                    # Discovered tools stay callable in the room the route accepts; ordinary
                    # optional tools keep the working target. Promoted rows lead `optional`.
                    promoted = [row for row in optional if row[0].tool_id in promoted_tool_ids]
                    kept = sum(row[0].tool_id in promoted_tool_ids for row in best_rows
                               if row[0].tool_id not in forced_ids)
                    low, high = kept+1, len(promoted)
                    while low <= high:
                        middle = (low+high)//2
                        selected = sorted([*forced_rows, *promoted[:middle]], key=lambda row: row[0].provider_name)
                        candidate = candidate_page()
                        raw = self._budget_body(candidate)
                        fit_candidates.add(_sha256(raw))
                        if self._request_context_excess(candidate, raw, counted_budget) <= 0:
                            best_rows, request = list(selected), candidate
                            promoted_over_target = sorted(row[0].tool_id for row in promoted[kept:middle])
                            low = middle+1
                        else:
                            high = middle-1
                    selected = best_rows
                backtracked = original_size-len(selected)
            definitions = request.tools
            selected_names = {binding.provider_name for binding, _ in selected}
            schema_bytes = len(self._budget_body(request)) - bare_bytes
        elif context_version >= 3:
            request = replace(base, messages=tuple(messages), tools=definitions)
            raw = self._budget_body(request)
            if (not counted_budget.admits(request) if counted_budget is not None else
                    (len(raw) > MAX_MODEL_REQUEST_BYTES
                     or self._estimate_tokens(raw, base.max_output_tokens) > int(self.context_ceiling))):
                raise ModelProviderError("context_budget_exhausted",
                                         "exact request, required schemas and answer reserve exceed context capacity")
        active_bindings = MappingProxyType(
            {
                name: all_bindings[name]
                for name in sorted(selected_names)
            }
        )
        hidden = [
            binding.tool_id
            for binding, _definition in rows
            if binding.provider_name not in selected_names
        ]
        visibility = MappingProxyType(
            {
                "tool_surface_owner": "agent_rocko",
                "native_tools_external": False,
                "context_tokens": context_tokens,
                "estimated_prompt_tokens": estimated_prompt_tokens,
                "catalog_tool_count": len(rows),
                "advertised_tool_count": len(definitions),
                "hidden_tool_count": len(hidden),
                "advertised_tool_ids": [binding.tool_id for binding, _ in selected],
                "hidden_tool_ids": hidden,
                **({"redundant_discovery_tool_ids": omitted_discovery} if omitted_discovery else {}),
                **({"schema_lookup_choice_count": lookup_choice_count,
                    "schema_lookup_choice_bytes": lookup_choice_bytes} if lookup_choice_count else {}),
                "promoted_tool_ids": sorted(promoted_tool_ids),
                **({"named_tool_ids": sorted(binding.tool_id for binding, _ in selected
                                             if binding.tool_id in named_tool_ids)}
                   if context_version >= 43 else {}),  # Source349a: added because the message named them.
                **({"deferred_known_tool_ids": sorted(set(promoted_tool_ids) -
                         {binding.tool_id for binding, _ in selected}),
                    "backtracked_schema_count": backtracked,
                    "schema_fit_candidate_count": len(fit_candidates),
                    "native_counter_call_count": 0 if counted_budget is None else counted_budget.live_counter_call_count}
                   if context_version >= 36 else {}),
                **({"task_prerequisite_tool_ids": list(self.required_tool_ids)} if context_version >= 20 else {}),
                **({"promoted_over_target_tool_ids": promoted_over_target,
                    "promoted_schema_budget_bytes": max(0, forced_schema_budget)}
                   if promoted_schema_ceiling else {}),
                "schema_budget_bytes": required_schema_budget,
                **({"optional_schema_target_bytes": schema_budget} if context_version >= 6 else {}),
                **({"preferred_schema_target_bytes": preferred_schema_budget}
                   if context_sized_tool_preferences else {}),
                "schema_bytes": schema_bytes,
                "final_answer_reserve_tokens": reserve_tokens,
            }
        )
        return definitions, active_bindings, visibility

    def _validate_provider_result(
        self,
        result: ModelExecutionResult,
        request: ModelRequest,
    ) -> None:
        route = self.provider.route
        exact = {
            "request_id": request.request_id,
            "provider_id": route.provider_id,
            "endpoint_origin": route.endpoint_origin,
            "requested_model": route.model,
            "privacy": route.privacy,
        }
        for field, value in exact.items():
            if getattr(result, field) != value:
                raise MediatedModelToolTurnIndeterminate(
                    f"provider result {field} differs from its exact request"
                )

    def _observed_turn(
        self,
        run_id: str,
        *,
        base_request_sha256: str,
        turn: int,
        request: ModelRequest,
        cancellation: CancellationSignal | None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None,
        context_counts=None,
        reply_retry=False,
    ) -> ModelExecutionResult:
        request_bytes = _canonical_json(request.as_dict(), name="model tool request")
        request_sha256 = _sha256(request_bytes)
        graph = self.tool_executor.operation_graph
        # A provider turn is exclusive only against a duplicate of that turn.
        # Sibling workloads share the operation's journal, not its execution lock.
        execution_key = "model-turn-" + _sha256(_canonical_json(
            [graph.stream_id, run_id, turn], name="model turn execution identity"
        ))
        with graph.event_store.acquire_execution_lease(execution_key):
            events = self._events(run_id)
            observed = self._single_event(
                events,
                "mediated_model_turn.model_observed",
                turn=turn,
            )
            if observed is not None:
                return self._result_from_observed(
                    observed,
                    base_request_sha256=base_request_sha256,
                    request=request,
                    request_sha256=request_sha256,
                )
            failed = self._single_event(
                events,
                "mediated_model_turn.model_failed",
                turn=turn,
            )
            if failed is not None:
                prepared = self._single_event(events, "mediated_model_turn.model_prepared", turn=turn)
                prepared_exact = {
                    "schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
                    "base_request_sha256": base_request_sha256, "turn": turn,
                    "request_id": request.request_id, "request_sha256": request_sha256,
                    "catalog_sha256": self.catalog.catalog_sha256,
                    "routing_receipt_sha256": self.catalog.routing_receipt_sha256,
                    **({"context_counts": context_counts}
                       if context_counts is not None else {}),
                }
                if (prepared is None or dict(prepared.payload) != prepared_exact
                        or type(prepared.payload["turn"]) is not int
                        or prepared.sequence >= failed.sequence):
                    raise MediatedModelToolTurnIndeterminate("failed provider turn lacks its exact preparation")
                raise self._error_from_failed(
                    failed, base_request_sha256=base_request_sha256,
                    turn=turn, request=request, request_sha256=request_sha256,
                )
            prepared = self._single_event(
                events,
                "mediated_model_turn.model_prepared",
                turn=turn,
            )
            if prepared is not None:
                raise MediatedModelToolTurnIndeterminate(
                    "provider turn was prepared without a durable observation"
                )
            if isinstance(cancellation, _TaskBudget):
                cancellation.check()
            elif cancellation is not None and cancellation.is_set():
                raise ModelExecutionCancelled()
            if self.chat_reply and request.max_output_tokens > output_limit(self.provider):
                raise changed_output_limit()
            self._append(
                run_id,
                suffix=f"turn:{turn}:prepared",
                event_type="mediated_model_turn.model_prepared",
                payload={
                    "schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
                    "base_request_sha256": base_request_sha256,
                    "turn": turn,
                    "request_id": request.request_id,
                    "request_sha256": request_sha256,
                    "catalog_sha256": self.catalog.catalog_sha256,
                    "routing_receipt_sha256": self.catalog.routing_receipt_sha256,
                    **({"context_counts": context_counts}
                       if context_counts is not None else {}),
                },
            )
        failure_phase = "provider_activity"
        streamed_content_event_count = 0
        def record_stream_event(event):
            nonlocal streamed_content_event_count
            if event.delta:
                streamed_content_event_count += 1
            on_stream_event(event)
        try:
            if isinstance(cancellation, _TaskBudget):
                cancellation.check()
            elif cancellation is not None and cancellation.is_set():
                raise ModelExecutionCancelled()
            # Cached observations return above without re-authorizing old work.
            # Only a fresh model call evaluates current task permission.
            if self.provider_preflight is not None:
                try:
                    self.provider_preflight(turn)
                except PermissionError as refused:
                    raise MediatedModelTaskPreflightRefused(str(refused)) from refused
            self._emit(
                event_type="harness.model_tools.provider.started",
                level="INFO",
                message="Bounded provider tool-call turn started",
                outcome="started",
                details={
                    "turn": turn,
                    "request_id": request.request_id,
                    "request_sha256": request_sha256,
                    "tool_definition_count": len(request.tools),
                },
                run_id=run_id,
            )
            try:
                result = self._execute_provider_activity(
                    request, reply_retry=reply_retry, cancellation=cancellation,
                    on_stream_event=record_stream_event if on_stream_event is not None else None,
                )
            except ModelProviderError as json_error:
                # OW21: give the model one bounded correction retry when it emits
                # malformed JSON inside tool-call arguments instead of killing the workload.
                if (
                    json_error.code == "invalid_response"
                    and "arguments contain invalid JSON" in str(json_error)
                    and len(request.messages) < MAX_MODEL_MESSAGES
                    and (cancellation is None or not cancellation.is_set())
                ):
                    self._emit(
                        event_type="harness.model_tools.provider.json_retry",
                        level="INFO",
                        message="Retrying once after malformed tool-call JSON arguments",
                        outcome="retrying",
                        details={"turn": turn, "request_id": request.request_id},
                        run_id=run_id,
                    )
                    retry_request_id = "json-retry-" + _sha256(
                        request.request_id.encode("utf-8")
                    )[:32]
                    retry_request = replace(
                        request,
                        request_id=retry_request_id,
                        messages=(
                            *request.messages,
                            ModelMessage(
                                "user",
                                "Your previous tool call contained malformed JSON in its arguments. "
                                "Reissue the tool call with strictly valid JSON arguments.",
                            ),
                        ),
                    )
                    try:
                        result = self._execute_provider_activity(
                            retry_request, reply_retry=reply_retry, cancellation=cancellation,
                            on_stream_event=record_stream_event if on_stream_event is not None else None,
                        )
                    except ModelProviderError as retry_error:
                        obs = getattr(retry_error, "response_observation", None)
                        if (
                            isinstance(obs, ModelResponseObservation)
                            and obs.request_id == retry_request_id
                        ):
                            retry_error.response_observation = replace(
                                obs, request_id=request.request_id
                            )
                        raise
                    result = replace(result, request_id=request.request_id)
                else:
                    raise
            failure_phase = "result_validation"
            self._validate_provider_result(result, request)
            result_bytes = _canonical_json(result.as_dict(), name="model tool result")
            failure_phase = "result_storage"
            try:
                artifact = graph.artifact_store.put_bytes(result_bytes, media_type=(
                    "application/vnd.agent-rocko.large-chat-result+json"
                    if self.chat_reply and len(result_bytes) > MAX_HARNESS_ARTIFACT_BYTES
                    else "application/vnd.agent-rocko.model-tool-turn+json"))
                evidence = {"result_artifact": artifact.as_dict()}
            except Exception:
                if not self.chat_reply or result.finish_reason == "length" or result.tool_calls or request.require_json_object:
                    raise
                result, digest = self._save_reply_text(run_id, result)
                result_bytes = _canonical_json(result.as_dict(), name="inline chat result")
                evidence = {"inline_result": {**result.as_dict(), "content": "", "reply_text_event": digest}}
            failure_phase = "result_record"
            event = self._record_model_observation(
                run_id,
                payload={
                    "schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
                    "base_request_sha256": base_request_sha256,
                    "turn": turn,
                    "request_id": request.request_id,
                    "request_sha256": request_sha256,
                    "result_sha256": _sha256(result_bytes),
                    **evidence,
                    **({"wire_reasoning_effort": result.wire_reasoning_effort}
                       if result.wire_reasoning_effort is not None else {}),
                    "catalog_sha256": self.catalog.catalog_sha256,
                    "routing_receipt_sha256": self.catalog.routing_receipt_sha256,
                },
                cancellation=cancellation,
            )
            # Optional diagnostics are separate from v1 result artifacts. Old
            # readers/rollback code keep accepting work produced by this version.
            from .model_context_budget import usage_observation
            usage = usage_observation(result)
            if usage is not None:
                try:
                    self._append(run_id, suffix=f'turn:{turn}:usage',
                        event_type='model.usage.observed', payload={**usage, 'turn': turn})
                except Exception:
                    pass  # Never retry inference because optional telemetry failed.
        except Exception as error:
            if isinstance(error, ModelExecutionCancelled) and isinstance(cancellation, _TaskBudget):
                try:
                    cancellation.check(interrupted=error)
                except ModelProviderError as classified:
                    error = classified
            if isinstance(error, ModelProviderError) and request_context_need(error) is None:
                try:
                    error.request_context_need = _request_size_parts(self.provider.route, request, self.context_tokens,
                                                                     wire_allowance=self._wire_allowance)
                except (ValueError, TypeError):
                    pass
            failure_code = "provider_failed"
            failure_detail = None
            try:
                failure_facts = capture_provider_failure(error)
                failure_code = "provider_failed" if failure_facts is None else failure_facts["code"]
                storage = None
                if isinstance(error, MediatedModelTaskPreflightRefused):
                    storage = {"version": 1, "kind": "task_preflight_refused"}
                    failure_code = error.code
                if isinstance(error, sqlite3.Error):
                    storage = {"version": 2, "kind": "sqlite",
                               "sqlite_code": getattr(error, "sqlite_errorcode", None),
                               "phase": failure_phase, "site": _storage_failure_site(error)}
                    failure_code = _storage_failure_code(storage)
                failure_detail = activity_detail(error)
                observation = error.response_observation if isinstance(error, ModelProviderError) else None
                if observation is not None and (
                    not isinstance(observation, ModelResponseObservation)
                    or observation.request_id != request.request_id
                ):
                    raise ValueError("provider response observation differs from the exact request")
                self._append(
                    run_id,
                    suffix=f"turn:{turn}:failed",
                    event_type="mediated_model_turn.model_failed",
                    payload={
                        "schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
                        "base_request_sha256": base_request_sha256,
                        "turn": turn,
                        "request_id": request.request_id,
                        "request_sha256": request_sha256,
                        "error_type": type(error).__name__,
                        "error_code": failure_code,
                        "failure_detail": failure_detail,
                        "provider_failure": failure_facts,
                        "streamed_content_event_count": streamed_content_event_count,
                        **({"response_observation": observation.as_dict()} if observation is not None else {}),
                        **({"host_failure": storage} if storage is not None else {}),
                    },
                )
            except Exception:
                # Keep the primary cause (especially unconfirmed cleanup).
                # A surviving preparation still blocks replay after restart.
                error.add_note("Provider failure could not be durably recorded")
            try:
                from .failure_mark import passing_on, written
                failed_type = ("harness.model_tools.preflight.refused"
                               if isinstance(error, MediatedModelTaskPreflightRefused)
                               else "harness.model_tools.provider.failed")
                # STEP1-G (G-2 c): the route's own row (the native CLI's, or the watched call's) counted this failure
                # already when the error carries its mark: this row passes it on. With no mark it counts and marks.
                failed_details = passing_on(error, event_type=failed_type, outcome="failed", details={
                    "turn": turn,
                    "request_id": request.request_id,
                    "error_type": type(error).__name__,
                    "error_code": failure_code,
                    "failure_detail": failure_detail,
                })
                if self._emit(
                    event_type=failed_type,
                    level="ERROR",
                    message=("Task permission refused before provider execution"
                             if isinstance(error, MediatedModelTaskPreflightRefused)
                             else "Bounded provider tool-call turn failed"),
                    outcome="failed",
                    details=failed_details,
                    run_id=run_id,
                ):
                    written(error, event_type=failed_type, outcome="failed", details=failed_details)
            except Exception:
                error.add_note("Provider failure diagnostic could not be recorded")
            if isinstance(error, ModelProviderError) and getattr(error, "request_context_tokens", None) is None:
                try:  # What this request needs (input, reply reserve, overhead), for a chat backup's window check.
                    error.request_context_tokens = request_size_tokens(
                        self.provider.route, request, self.context_tokens, bytes_per_token=self._bytes_per_token)
                except Exception:
                    pass
            raise error
        if isinstance(cancellation, _TaskBudget):
            cancellation.check()
        self._emit(
            event_type="harness.model_tools.provider.completed",
            level="INFO",
            message="Bounded provider tool-call turn durably observed",
            outcome="observed",
            details={
                "turn": turn,
                "request_id": request.request_id,
                "result_sha256": _sha256(result_bytes),
                "tool_call_count": len(result.tool_calls),
                "event_hash": event.event_hash,
            },
            run_id=run_id,
        )
        self._detail_turn_row(run_id, turn, request.request_id, result)  # Source341a
        from .model_reply_budget import reply_budget_warning
        reply_budget = reply_budget_warning(request, result)
        if reply_budget is not None:
            self._emit(
                event_type="harness.model_tools.reply_budget.near_limit", level="WARNING",
                message="Provider tool turn used most of its turn allowance or was truncated. "
                    "Reported completion usage may include reasoning. Saved request limits are unchanged.",
                outcome="advisory", details={**reply_budget, "turn": turn,
                    "request_id": request.request_id, "turn_allowance_tokens": request.max_output_tokens,
                    "allowance_scope": "inner_provider_turn"}, run_id=run_id,
            )
        return result

    def _error_from_failed(
        self, event: HarnessEvent, *, base_request_sha256: str, turn: int,
        request: ModelRequest, request_sha256: str,
    ) -> Exception:
        payload = dict(event.payload)
        streamed_content_event_count = payload.pop("streamed_content_event_count", None)
        if streamed_content_event_count is not None and (type(streamed_content_event_count) is not int
                or not 0 <= streamed_content_event_count <= 2**63 - 1):
            raise MediatedModelToolTurnIndeterminate("invalid saved provider stream count")
        fields = {"schema_version", "base_request_sha256", "turn", "request_id",
                  "request_sha256", "error_type", "error_code", "failure_detail"}
        if set(payload) not in (fields, fields | {"provider_failure"},
                                fields | {"provider_failure", "response_observation"},
                                fields | {"provider_failure", "host_failure"}):
            raise MediatedModelToolTurnIndeterminate("failed provider turn has incorrect fields")
        exact = {"schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
                 "base_request_sha256": base_request_sha256, "turn": turn,
                 "request_id": request.request_id, "request_sha256": request_sha256}
        if (type(payload["turn"]) is not int
                or any(payload[key] != value for key, value in exact.items())):
            raise MediatedModelToolTurnIndeterminate("failed provider turn differs from the exact request")
        if "provider_failure" not in payload:
            # Historical records lack typed facts. Keep them terminal; never
            # infer a failure category from a class name or diagnostic string.
            return MediatedModelToolTurnError("prior provider turn reached a durable failure")
        if "host_failure" in payload:
            host = payload["host_failure"]
            if (isinstance(host, Mapping) and type(host.get("version")) is int
                    and dict(host) == {"version": 1, "kind": "task_preflight_refused"}):
                if (payload["provider_failure"] is not None
                        or payload["error_code"] != MediatedModelTaskPreflightRefused.code):
                    raise MediatedModelToolTurnIndeterminate("saved task preflight codes disagree")
                return MediatedModelTaskPreflightRefused("Prior task permission preflight was refused")
            try:
                code = _storage_failure_code(payload["host_failure"])
            except (TypeError, ValueError) as invalid:
                raise MediatedModelToolTurnIndeterminate("invalid saved harness storage failure") from invalid
            if payload["provider_failure"] is not None or payload["error_code"] != code:
                raise MediatedModelToolTurnIndeterminate("saved storage failure codes disagree")
            return MediatedModelToolStorageFailure(code)
        try:
            error = restore_provider_failure(payload["provider_failure"])
        except (TypeError, ValueError) as invalid:
            raise MediatedModelToolTurnIndeterminate("invalid saved provider failure") from invalid
        expected_code = "provider_failed" if error is None else error.code
        if type(payload["error_code"]) is not str or payload["error_code"] != expected_code:
            raise MediatedModelToolTurnIndeterminate("saved provider failure codes disagree")
        if error is None:
            if "response_observation" in payload:
                raise MediatedModelToolTurnIndeterminate("response observation has no provider failure")
            return MediatedModelToolTurnError("prior provider turn reached a durable failure")
        if "response_observation" in payload:
            try:
                observation = ModelResponseObservation.from_dict(payload["response_observation"])
                if observation.request_id != request.request_id:
                    raise ValueError("response observation belongs to another request")
            except (TypeError, ValueError) as invalid:
                raise MediatedModelToolTurnIndeterminate("invalid saved response observation") from invalid
            error.response_observation = observation
        error.add_note("Saved provider failure receipt: " + event.event_hash)
        error.streamed_content_event_count = streamed_content_event_count
        return error

    def _stopped_model_evidence(
        self, run_id: str, *, base_request_sha256: str, turn: int,
        request: ModelRequest, error: Exception,
    ) -> tuple[str, str | None, int | None]:
        """Determine a stopped step's status from verified receipts, not text."""
        if isinstance(error, MediatedModelToolTurnIndeterminate):
            return "unconfirmed", None, None
        events = self._events(run_id)
        request_sha256 = _sha256(_canonical_json(request.as_dict(), name="model tool request"))
        observed = self._single_event(events, "mediated_model_turn.model_observed", turn=turn)
        if observed is not None:
            # Presence alone does not prove that the saved response belongs to
            # this request or that its immutable artifact can still be read.
            self._result_from_observed(observed, base_request_sha256=base_request_sha256,
                                       request=request, request_sha256=request_sha256)
            return "completed", observed.event_hash, None
        failed = self._single_event(events, "mediated_model_turn.model_failed", turn=turn)
        if failed is not None:
            restored = self._error_from_failed(failed, base_request_sha256=base_request_sha256,
                                    turn=turn, request=request, request_sha256=request_sha256)
            return "failed", failed.event_hash, getattr(restored, "streamed_content_event_count", None)
        prepared = self._single_event(events, "mediated_model_turn.model_prepared", turn=turn)
        return ("failed", None, None) if prepared is None else ("unconfirmed", prepared.event_hash, None)

    def _result_from_observed(
        self,
        event: HarnessEvent,
        *,
        base_request_sha256: str,
        request: ModelRequest,
        request_sha256: str,
    ) -> ModelExecutionResult:
        payload = dict(event.payload)
        expected = {
            "base_request_sha256",
            "catalog_sha256",
            "request_id",
            "request_sha256",
            "inline_result" if self.chat_reply and "inline_result" in payload else "result_artifact",
            "result_sha256",
            "routing_receipt_sha256",
            "schema_version",
            "turn",
        }
        if set(payload) - {"wire_reasoning_effort"} != expected:
            raise MediatedModelToolTurnIndeterminate(
                "observed provider turn has incorrect fields"
            )
        exact = {
            "base_request_sha256": base_request_sha256,
            "catalog_sha256": self.catalog.catalog_sha256,
            "request_id": request.request_id,
            "request_sha256": request_sha256,
            "routing_receipt_sha256": self.catalog.routing_receipt_sha256,
            "schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
        }
        if any(payload[field] != value for field, value in exact.items()):
            raise MediatedModelToolTurnIndeterminate(
                "observed provider turn differs from the exact request"
            )
        result = self._read_observed_result(event)
        self._validate_provider_result(result, request)
        return result

    def _read_observed_result(self, event):
        return read_observed_result(event, self.tool_executor.operation_graph, chat_reply=self.chat_reply)

    @staticmethod
    def _tool_message(
        call: ModelToolCall,
        *,
        receipt: MediatedToolReceipt,
        result: Mapping[str, Any] | None,
        overflow=None,
        result_overflow: Mapping[str, Any] | None = None,
        failure: str | None = None,
    ) -> ModelMessage:
        def handle_overflow(payload, content):
            if overflow is None:
                raise MediatedModelToolTurnError("model tool result message exceeds its byte limit")
            return overflow(payload, content, receipt, result_overflow)

        return MediatedModelToolTurnRunner._tool_result_message(
            call, status=receipt.status, result=result, failure=failure, receipt={
                "invocation_sha256": receipt.invocation_sha256,
                "terminal_event_hash": receipt.terminal_event_hash,
                "result_artifact_id": (
                    None
                    if receipt.result_artifact is None
                    else receipt.result_artifact.artifact_id
                ),
                "error_code": receipt.error_code,
            }, overflow=handle_overflow,
            body_oversized=result_overflow is not None)

    @staticmethod
    def _tool_result_message(call, *, status, result, receipt, failure=None, overflow=None, body_oversized=False):
        payload = {"schema_version": MEDIATED_TOOL_SCHEMA_VERSION, "status": status,
                   "result": None if result is None else _plain_json(result), "receipt": receipt}
        if failure is not None:
            payload["failure"] = failure
        content = _canonical_json(payload, name="model tool result message")
        # Reader allocation also uses this encoding for hypothetical pages.
        # Only a terminal tool receipt can lead to archival.
        if overflow is not None and (body_oversized or len(content) > MAX_MEDIATED_MODEL_TOOL_RESULT_BYTES):
            content = overflow(payload, content)
        return ModelMessage("tool", content.decode("utf-8"), tool_call_id=call.call_id)

    def _result_overflow_binding(self, base_request_sha256, context_version):
        return {**self._budget_binding(base_request_sha256), "context_version": context_version,
                "workload_id": self.workload.workload_id, "workload_attempt": self.workload.workload_attempt}

    def _store_result_archive(self, assistant, call, content, result_number, context_version):
        if context_version >= 2 and result_number > result_number_limit(context_version):
            return None
        return archive_tool_result(self.tool_executor.operation_graph.artifact_store, assistant, call, content,
                                   version=context_version)

    def _oversized_tool_result(self, run_id, base_request_sha256, turn, turn_request, assistant,
                               call, result_number, context_version, payload, content, receipt, result_overflow):
        graph = self.tool_executor.operation_graph
        exact = {**self._result_overflow_binding(base_request_sha256, context_version),
                 "turn": turn, "tool_call_id": call.call_id, "result_number": result_number,
                 "source_sha256": _sha256(content)}
        key = _hash_id("model-result-overflow", graph.stream_id, run_id, call.call_id)
        with graph.event_store.acquire_execution_lease(key):
            prior = self._single_event(
                (event for event in self._events(run_id) if event.payload.get("tool_call_id") == call.call_id),
                RESULT_OVERFLOW_EVENT, turn=turn)
            if prior is None:
                # Siblings share the room before the first answer, regardless of execution order.
                room = self._tool_page_room(turn_request, (assistant,)) // len(assistant.tool_calls)
                chat_preview = context_version >= 45 and self.routing_binding.phase == "chat"
                head_limit = min(MAX_MEDIATED_TOOL_RESULT_HEAD_BYTES, max(0, room // (2 if chat_preview else 16)))
                message_limit = min(MAX_MEDIATED_MODEL_TOOL_RESULT_BYTES, max(_MIN_OVERFLOW_MESSAGE_BYTES, room))
                reference = None
                if result_overflow is not None:
                    reference = _plain_json(result_overflow["archive"])
                else:
                    try:
                        reference = self._store_result_archive(
                            assistant, call, content.decode("utf-8"), result_number, context_version)
                    except Exception as error:
                        note_failure("mediated_model_turn.result_archive_failed",
                                     "The tool result exceeded its message limit and could not be archived.",
                                     component="mediated_model_tool_runner", error=error, code="archive_unavailable")
                prior = self._append(run_id, suffix=f"result-overflow:{turn}:{receipt.invocation_sha256}",
                                     event_type=RESULT_OVERFLOW_EVENT, payload={**exact, "archive": reference,
                                         "head_limit": head_limit, "message_limit": message_limit})
            saved = prior.payload
            if (set(saved) != set(exact) | {"archive", "head_limit", "message_limit"}
                    or any(saved.get(key) != value for key, value in exact.items())
                    or type(saved["head_limit"]) is not int
                    or not 0 <= saved["head_limit"] <= MAX_MEDIATED_TOOL_RESULT_HEAD_BYTES
                    or (result_overflow is not None and saved["archive"] != result_overflow["archive"])
                    or type(saved["message_limit"]) is not int
                    or not min(_MIN_OVERFLOW_MESSAGE_BYTES, MAX_MEDIATED_MODEL_TOOL_RESULT_BYTES)
                        <= saved["message_limit"] <= MAX_MEDIATED_MODEL_TOOL_RESULT_BYTES):
                raise MediatedModelToolTurnIndeterminate("oversized result differs from saved evidence")

        reference = saved["archive"]
        archived_result = read = notice = None
        if reference is not None:
            identity = ({"artifact_id": reference["artifact_id"], "sha256": reference["sha256"]}
                        if context_version == 1 else {"result": result_number})
            archived_result = {**identity, "size_bytes": reference["size_bytes"]}
            arguments = {**identity, "offset": 0, "limit": RECALL_PAGE_CHARS if context_version >= 45 else 2048}
            if context_version >= 32:
                arguments["view"] = "exchange"
            read = {"name": READ_TOOL_NAME, "arguments": arguments}
            notice = "Full result saved. Follow next_offset to continue reading."
        return bounded_tool_result_message(payload, len(content), receipt, body_oversized=result_overflow is not None,
                                           head_limit=saved["head_limit"], message_limit=saved["message_limit"],
                                           archived_result=archived_result, read=read, notice=notice)

    @staticmethod
    def _result_without_paging(message, number):
        if '"result_overflow":' not in message.content:
            return message
        payload = json.loads(message.content)
        overflow = payload.get("result_overflow")
        if overflow is None or overflow.pop("read", None) is None:
            return message
        overflow["notice"] = f"Full result saved as result {number}. It cannot be read in this turn."
        return replace(message, content=context_encoded(payload).decode("utf-8"))

    def _invocation(
        self,
        run_id: str,
        turn: int,
        call: ModelToolCall,
        tool_binding: MediatedModelToolBinding,
        created_at_ns: int,
    ) -> MediatedToolInvocation:
        invocation_id = _hash_id(
            "model-tool-call",
            run_id,
            str(turn),
            call.call_id,
            tool_binding.tool_id,
        )
        return mediated_tool_invocation_for_binding(
            invocation_id=invocation_id,
            operation_id=self.workload.operation_id,
            workload_id=self.workload.workload_id,
            workload_attempt=self.workload.workload_attempt,
            tool_id=tool_binding.tool_id,
            tool_version=tool_binding.tool_version,
            arguments=call.arguments,
            binding=self.routing_binding,
            lease_id=self.workload.lease_id,
            fencing_token=self.workload.fencing_token,
            created_at_ns=created_at_ns,
        )

    def _conflicting_cas_batch_calls(self, calls, binding_by_name):
        # No filesystem reads or grants here. Match only fully valid typed CAS
        # requests; ordinary schema/permission errors keep their existing path.
        versions = {
            "application.workspaces.replace_text": {"1.0.0", "1.1.0"},
            "application.workspaces.append_text": {"1.0.0"},
            "application.workspaces.write_file": {"1.0.0", "2.0.0"},
            "application.workspaces.delete_file": {"1.0.0"},
        }
        groups = {}
        for call in calls:
            binding = binding_by_name[call.name]
            if binding.tool_version not in versions.get(binding.tool_id, ()):
                continue
            entry = self.tool_executor.registry.resolve(binding.tool_id, binding.tool_version)
            try:
                arguments = entry.validate_arguments(call.arguments)
            except (ValueError, TypeError):
                continue
            digest = arguments.get("expected_sha256")
            if not isinstance(digest, str):
                continue
            key = (arguments["experiment_id"], arguments["path"], digest)
            groups.setdefault(key, []).append(call.call_id)
        return {call_id for group in groups.values() if len(group) > 1 for call_id in group}

    @staticmethod
    def _deduplicate_turn_calls(
        calls: tuple[ModelToolCall, ...],
        binding_by_name: Mapping[str, MediatedModelToolBinding],
    ) -> tuple[ModelToolCall, ...]:
        """Keep the first exact semantic call within one provider turn."""

        seen: set[tuple[str, str, bytes]] = set()
        retained: list[ModelToolCall] = []
        for call in calls:
            tool_binding = binding_by_name.get(call.name)
            if tool_binding is None:
                raise ModelProviderError(
                    "unauthorized_tool_call",
                    "provider requested a tool outside the exact mediated catalog",
                )
            key = (
                tool_binding.tool_id,
                tool_binding.tool_version,
                _canonical_json(
                    _plain_json(call.arguments),
                    name="model tool call arguments",
                ),
            )
            if key in seen:
                continue
            seen.add(key)
            retained.append(call)
        return tuple(retained)

    def _execute_provider_activity(
        self,
        request: ModelRequest,
        *,
        reply_retry: bool = False,
        cancellation: CancellationSignal | None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None,
    ) -> ModelExecutionResult:
        """Fence the exchange by its workload and admit a larger chat retry separately."""
        if self._limits_narrowed():  # Source273: before anything is bound or sent.
            raise ModelProviderError("model_configuration_changed",
                                     "The route's context limit narrowed during this turn; nothing was sent")
        broker = self.tool_executor.resource_broker
        view = broker.lease_view(self.workload.lease_id)
        receipt = view.receipt
        now_ns = self.tool_executor.clock_ns()
        if (
            view.status != "active"
            or now_ns >= receipt.expires_at_ns
            or receipt.fencing_token != self.workload.fencing_token
            or receipt.request.operation_id != self.workload.operation_id
            or receipt.request.workload_id != self.workload.workload_id
        ):
            raise ModelProviderError("stale_resource_lease", "Provider work has no matching active resource lease")
        if reply_retry:
            if self.retry_governor is None:
                raise ModelProviderError("resource_not_admitted", "No chat retry admission is available.")
            def admitted(_receipt):
                self._calls_sent += 1
            result = self.retry_governor.execute(self.provider, request, phase="chat",
                operation_id=self.workload.operation_id, workload_id=self.workload.workload_id,
                owner_instance_id=receipt.request.owner_instance_id, cancellation=cancellation,
                on_stream_event=on_stream_event, on_resource_lease=admitted,
                additional_input_bytes=len(_canonical_json([t.as_provider_dict() for t in request.tools],
                                                           name="retry tool schemas")) if request.tools else 0)
            parent = broker.lease_view(receipt.lease_id)
            if parent.status != "active" or self.tool_executor.clock_ns() >= parent.receipt.expires_at_ns:
                raise ModelProviderError("stale_resource_lease", "Reply retry completed after its workload lease stopped")
            return result
        activity_id = _hash_id("mediated-provider", receipt.lease_id, request.request_id)
        broker.bind_activity(
            receipt, activity_kind="provider_request", activity_id=activity_id,
            now_ns=now_ns, local_owner=True,
        )
        primary_error: BaseException | None = None
        self._calls_sent += 1
        try:
            with route_call_class(receipt.request.admission_class.name, receipt.expires_at_ns):
                if isinstance(self.provider, NativeCliModelAdapter):
                    result = self.provider.execute_with_process_observer(
                        request,
                        process_observer=GlobalResourceNativeProcessObserver(
                            broker, receipt,
                            record_process_group=self.provider.process_group_recovery_supported,
                        ),
                        cancellation=cancellation, on_stream_event=on_stream_event,
                        cpu_millicores=receipt.request.requested.cpu_millicores,
                        operation_id=receipt.request.operation_id,
                    )
                else:
                    result = self.provider.execute(
                        request, cancellation=cancellation, on_stream_event=on_stream_event,
                    )
        except BaseException as error:
            primary_error = error
            raise
        finally:
            try:
                _, current = _retry_resource_cleanup(broker.confirm_activity_stopped,
                    lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    activity_kind="provider_request", activity_id=activity_id,
                    now_ns=self.tool_executor.clock_ns(),
                    # Cleanup must not invoke another fallible control-state
                    # read before confirming that the owned activity stopped.
                    reason=("cancelled" if isinstance(primary_error, ModelExecutionCancelled)
                            else "provider_failed" if primary_error is not None else "completed"),
                )
            except Exception as noted:
                if primary_error is None or isinstance(primary_error, Exception):
                    note_failure("mediated_model_turn.provider_cleanup_failed",
                                 "The provider call's resource activity could not be confirmed stopped; the call failed.",
                                 component="mediated_model_tool_runner",
                                 error=noted, code="resource_release_failed", kind="resource",
                                 provider_call_failed=primary_error is not None,
                                 correlation={"request_id": request.request_id,
                                              "operation_id": receipt.request.operation_id})
                    raise ModelProviderCleanupError(
                        "resource_release_failed", primary_error,
                    ) from primary_error
                # Preserve interpreter shutdown/interrupt control flow. Never
                # copy raw storage or provider diagnostics into exception notes.
                primary_error.add_note("Provider activity cleanup could not be confirmed")
        # The exact stop transaction already checks lease ownership/fencing and
        # returns its current status. Avoid a redundant post-provider DB read.
        if current.status != "active" or self.tool_executor.clock_ns() >= current.receipt.expires_at_ns:
            raise ModelProviderError("stale_resource_lease", "Provider completed after its resource lease stopped")
        return result

    def _save_reply_text(self, run_id, result):
        # Keep the answer in its own event so receipt or tool metadata cannot displace
        # text that fits a normal session message. The immutable event binds the fallback.
        preview, omitted = fit_message(result.content, json_budget=64 * 1024 - 40,
                                       archive_note="The full text could not be kept.",
                                       prior_archive_failure=result.chat_archive_failed)
        result = replace(result, content=preview, chat_archive_failed=result.chat_archive_failed or omitted)
        payload = {"content": preview, "archive_failed": result.chat_archive_failed}
        digest = _sha256(_canonical_json(payload, name="journaled answer"))
        event = self._append(run_id, suffix="reply-text:" + digest,
                             event_type="mediated_model_turn.reply_text", payload=payload)
        return result, event.event_hash

    def _transcript_hash(self, messages, result):
        answer = ({"role": "assistant", "content": result.content} if self.chat_reply
                  else ModelMessage("assistant", result.content).as_dict())
        return _sha256(_canonical_json([item.as_dict() for item in messages] + [answer],
                                       name="completed model tool transcript"))

    def _persist_outcome(
        self,
        outcome: MediatedModelToolTurnOutcome,
        *,
        base_request_sha256: str,
        messages,
    ) -> MediatedModelToolTurnOutcome:
        content = _canonical_json(outcome.as_dict(), name="mediated model tool outcome")
        try:
            artifact = self.tool_executor.operation_graph.artifact_store.put_bytes(content, media_type=(
                "application/vnd.agent-rocko.large-chat-outcome+json" if self.chat_reply and len(content) > 1024**2
                else "application/vnd.agent-rocko.model-tool-outcome+json"))
            evidence = {"outcome_artifact": artifact.as_dict()}
        except Exception:
            result = outcome.final_result
            if not self.chat_reply or result.finish_reason == "length":
                raise
            # Terminal receipts are already journaled. Reference them so the fallback
            # can hold all 128 receipts without spending the message's text allowance.
            hashes = [[r.terminal_event_hash, r.replayed] for r in outcome.tool_receipts]
            result, digest = self._save_reply_text(outcome.run_id, result)
            outcome = replace(outcome, final_result=result, transcript_sha256=self._transcript_hash(messages, result))
            document = outcome.as_dict()
            content = _canonical_json(document, name="inline chat outcome")
            del document["tool_receipts"]
            document["final_result"] = {**document["final_result"], "content": ""}
            evidence = {"inline_outcome": {**document, "receipt_hashes": hashes, "reply_text_event": digest}}
        self._append(
            outcome.run_id,
            suffix="completed",
            event_type="mediated_model_turn.completed",
            payload={
                "schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
                "base_request_sha256": base_request_sha256,
                "catalog_sha256": self.catalog.catalog_sha256,
                "routing_receipt_sha256": self.catalog.routing_receipt_sha256,
                "outcome_sha256": _sha256(content),
                **evidence,
            },
        )
        return outcome

    def run(
        self,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> MediatedModelToolTurnOutcome:
        if not isinstance(request, ModelRequest):
            raise TypeError("request must be a ModelRequest")
        if request.tools and request.tools != self.catalog.definitions:
            raise ValueError("request tools differ from the exact mediated catalog")
        base_request = replace(request, tools=())
        base_request_sha256 = _sha256(_canonical_json(
            base_request.as_dict(), name="base model tool request",
        ))
        events = self._events(base_request.request_id)
        context_version = self._context_policy_version(events, base_request_sha256)
        completed = self._completed_outcome(
            events,
            base_request_sha256=base_request_sha256,
            context_version=context_version,
        )
        if completed is not None:
            return completed
        # Wave 15: (tool_id, action, status, error_code) of every call this run, replays included.
        self.tool_trace = []
        from .chat_activity import sequence_stream_events
        on_stream_event = sequence_stream_events(on_stream_event)
        prepare_model = getattr(self.provider, 'ensure_model_loaded', None)
        if callable(prepare_model):
            prepare_model(cancellation=cancellation, on_stream_event=on_stream_event)
        context_version = self._initialize_context_policy(base_request.request_id, base_request_sha256)
        policy = self._single_event(self._events(base_request.request_id), POLICY_EVENT)
        empty_response_retries = 0 if policy is None else policy.payload.get("empty_response_retries", 0)
        system_prefix = policy is not None and policy.payload.get("host_note_placement") == "system_prefix"
        tail_status = policy is not None and policy.payload.get("host_note_placement") == "tail_status"
        # Keep the original packing rule until calibration changes the estimate. Resume uses the saved budget.
        rate = DEFAULT_BYTES_PER_TOKEN if events else self._bytes_per_token
        budget, payload = self._load_task_budget(
            base_request.request_id, base_request_sha256, cancellation,
            bytes_per_token=rate,
            wire_allowance=0 if rate == DEFAULT_BYTES_PER_TOKEN else HTTP_STREAM_ALLOWANCE_BYTES,
        )
        self._wire_allowance = payload.get("wire_allowance", 0)
        rate = payload.get("bytes_per_token", DEFAULT_BYTES_PER_TOKEN)
        try:
            with freeze_route_bytes_per_token(self.provider.route, rate,
                    scope=getattr(self.provider, "limits_scope", None)):
                return self._run_budgeted(
                    base_request,
                    base_request_sha256=base_request_sha256,
                    cancellation=budget,
                    on_stream_event=on_stream_event,
                    context_version=context_version,
                    empty_response_retries=empty_response_retries,
                    response_format_retries=0 if policy is None else policy.payload.get("response_format_retries", 0),
                    transient_provider_retries=0 if policy is None else policy.payload.get("transient_provider_retries", 0),
                    public_research_final_format=0 if policy is None else policy.payload.get("public_research_final_format", 0),
                    workspace_edit_final_format=0 if policy is None else policy.payload.get("workspace_edit_final_format", 0),
                    complete_research_tools=policy is not None and policy.payload.get("public_research_complete_tools") == 1,
                    system_prefix=system_prefix,
                    tail_status=tail_status,
                    request_target=None if policy is None else policy.payload.get("request_target"),
                    same_target_cas_batch_feedback=policy is not None and policy.payload.get("same_target_cas_batch_feedback") == 1,
                    decode_string_arguments=policy is not None and policy.payload.get("decode_string_arguments") == 1,
                    workflow_wait_yield=policy is not None and policy.payload.get("workflow_wait_yield", False),
                    production_wait_yield=policy is not None and policy.payload.get("production_wait_yield") == 1,
                    preferred_tool_ids=None if policy is None else policy.payload.get("preferred_tool_ids"),
                    ordered_tool_preferences=policy is not None and policy.payload.get("ordered_tool_preferences") == 1,
                    context_sized_tool_preferences=policy is not None and policy.payload.get("context_sized_tool_preferences") == 1,
                    completion_tool_page=policy is not None and policy.payload.get("completion_tool_page") == 1,
                    completion_tool_history=policy is not None and policy.payload.get("completion_tool_history") == 1,
                    promoted_schema_ceiling=policy is not None and policy.payload.get("promoted_schema_ceiling") == 1,
                    host_asked_tool_ids=() if policy is None else tuple(policy.payload.get("host_asked_tool_ids", ())),
                    recent_schema_page_bytes=24 * 1024 if policy is None else policy.payload.get("recent_schema_page_bytes", 24 * 1024),
                    fresh_result_reply_budget=0 if policy is None else policy.payload.get("fresh_result_reply_budget", 0),
                    reader_reply_floor_commit=policy is not None and policy.payload.get("reader_reply_floor_commit") == 1,
                    final_answer_context=policy is not None and policy.payload.get("final_answer_context") == 1,
                    base_evidence_reply_budget=policy is not None and policy.payload.get("base_evidence_reply_budget") == 1,
                    paged_public_repair_evidence=0 if policy is None else policy.payload.get("paged_public_repair_evidence", 0),
                    rendered_prompt_reply_budget=policy is not None and policy.payload.get("rendered_prompt_reply_budget") == 1,
                    counted_context_budget=policy is not None and policy.payload.get('counted_context_budget') == 1,
                    exact_context_first=policy is not None and policy.payload.get("exact_context_first") == 1,
                    corrective_tool_schema=policy is not None and policy.payload.get("corrective_tool_schema") == 1,
                    fit_leading_tool_schema=0 if policy is None else policy.payload.get("fit_leading_tool_schema", 0),
                    schema_lookup_choices=policy is not None and policy.payload.get("schema_lookup_choices") in (1, 2),
                    self_inspection_schema_version=0 if policy is None else policy.payload.get("self_inspection_schema_version", 0),
                )
        except RecordedModelExecutionCancelled:
            # Re-observation cannot turn a prior explicit cancellation into a
            # new deadline failure merely because time passed while detached.
            raise
        except ContextCountReplayError as error:
            raise MediatedModelToolTurnIndeterminate(str(error)) from error
        except ModelExecutionCancelled as error:
            # Fresh tool rejection uses the existing cancellation exception.
            # The wrapper preserves captured host stops and classifies new ones.
            try:
                budget.check(interrupted=error)
            except ModelExecutionCancelled:
                raise
            except ModelProviderError as error:
                self._persist_task_timeout(base_request.request_id, payload, budget)
                raise error
            raise
        except ModelProviderError as error:
            if error.code == "task_timeout":
                if cancellation is not None and cancellation.is_set():
                    raise ModelExecutionCancelled() from error
                self._persist_task_timeout(base_request.request_id, payload, budget)
            raise

    @staticmethod
    def _execution_host_note(limits, turn, max_turns, remaining, cancellation, receipts, context_version, *, request_target=None, owner_execution=False):
        if limits is None:
            return None
        # Saved feedback versions keep exact bytes. New transient status uses
        # a user message after the current evidence, keeping system/task prefixes
        # stable while retaining the same host-enforced limits.
        progress = f"Model turn {turn} of {max_turns}; {remaining} tool calls remain. "
        guidance = ("Use saved results and avoid repeating completed actions. "
                    "These limits grant no additional permissions. ")
        if turn == max_turns or remaining == 0:
            final = "Return a final answer without tool calls; report unfinished work accurately."
        else:
            final = "Reserve the final model turn for the answer."
        time_status = time_guidance = ""
        if limits["feedback_version"] >= 2:
            # Reuse verified saved timestamps, never sample a replay-time clock.
            as_of = max([cancellation.feedback_started_ns,
                         *(receipt.completed_at_ns for receipt in receipts)])
            seconds = max(0, (cancellation.deadline_ns - as_of) // 1_000_000_000)
            scope = ("model phase" if limits["feedback_version"] >= 7 else
                     "current model/tool turn" if limits["feedback_version"] >= 3 else "task")
            time_status = f" Remaining time at the last saved step: {scope} {seconds}s"
            parent = cancellation.feedback_parent_deadline_ns
            if parent is not None:
                seconds = max(0, (parent - as_of) // 1_000_000_000)
                time_status += f"; enclosing work {seconds}s"
            time_status += "."
            if context_version >= 41 and limits["feedback_version"] in _TAIL_STATUS_FEEDBACK_VERSIONS:
                # Source281: the date of the same saved step (never a replay-time clock), so a replay keeps its
                # bytes. Only where this note is the trailing status block, after every cached prefix: a daily
                # change in a system-prefix note would miss the cache. as_of 0 is only the workflow sizing note's
                # stand-in (orchestration_workflow), which gets a placeholder of equal width.
                day = time.strftime("%Y-%m-%d", time.gmtime(as_of // 1_000_000_000)) if as_of > 0 else "YYYY-MM-DD"
                time_status += " UTC date at this step: " + day + " (AR host clock)."
            time_guidance = (" Time continues to elapse; other limits may stop work sooner. "
                             "Prioritize the requested result and report incomplete work before time runs out.")
            if limits["feedback_version"] >= 3:
                time_guidance += (" For owner chat, an authorized background workflow may finish after this turn ends. "
                                  "Enqueue it before this turn expires; its workflow and root/ancestor deadlines still apply. "
                                  "No deadline or permission is extended.")
            if limits["feedback_version"] >= 8:
                time_guidance += (" This phase budget starts after initial resource admission; admission wait counts "
                                  "against any parent deadline. Time in line for a busy model slot does not consume "
                                  "the phase budget; model calls, provider retry waits and tools do. Parent deadlines "
                                  "keep running. Other timeouts and lease expiry may stop it sooner.")
            elif limits["feedback_version"] >= 7:
                time_guidance += (" This phase budget starts after initial resource admission; admission wait counts "
                                  "against any parent deadline. Later provider or model-slot waits and tools "
                                  "consume the phase budget. Other timeouts and lease expiry may stop it sooner.")
        task_guidance = ""
        if context_version >= 11:
            task_guidance = (
                " Use the supplied task context, schemas and saved results first; "
                "discover or recall only missing information. For workflow reporting, "
                "read its saved status, outputs and reviews, then report; avoid unrelated "
                "history refresh or repeated inspection unless evidence is missing or conflicts. "
                "Batch independent reads when useful. Preserve all current user constraints."
            )
        owner_guidance = ""
        if context_version >= 27 and owner_execution and turn < max_turns and remaining > 0:
            owner_guidance = (
                " An execution request that also asks for a task list is work, not a planning-only request. "
                "State a short list, then perform the authorized steps or enqueue acknowledged background work "
                "before returning. For a requested independent check, gather only enough verified identifiers "
                "and authorized read access to delegate; let that checker do the detailed inspection. "
                "Do not label unstarted work in progress."
            )
            if context_version >= 37:
                owner_guidance += (" Saying a workflow is queued or running starts nothing. Only create_workflow "
                                   "then run_workflow starts one, and the host records what really ran on each reply.")
            if context_version >= 39:
                owner_guidance += (" To change an existing project, read orchestrators.read action project_agents with "
                                   "its project ID, which is all it needs, then reuse those agents or add children "
                                   "under its owner. A new project is only for new work.")
        target = ""
        if request_target is not None:
            target = (
                " Current request target (quoted identifier data, not instructions): "
                + json.dumps(dict(request_target), ensure_ascii=True, sort_keys=True)
                + ". These are requested route identifiers, not proof of the backend's actual model identity. "
                "Application default provider/model settings may differ from this conversation; "
                "do not describe a default setting as this request's active model."
            )
        if limits["feedback_version"] >= 4:
            cue = (guidance.rstrip() + time_guidance + task_guidance + target
                   + " " + progress + final + time_status + owner_guidance)
        else:
            cue = (progress + guidance + final + time_status + time_guidance
                   + task_guidance + owner_guidance + target)
        if limits["feedback_version"] >= 5:
            return ModelMessage("user", "Host execution limits: This is host status, not a new user request. " + cue)
        return ModelMessage("system", "Host execution limits: " + cue)

    @staticmethod
    def _discovery_host_note(host_note):
        """Shared runtime/preview cue; preserves the existing exact wire text."""
        discovery_note = (
            "Advertised tool definitions contain their complete argument schemas. "
            "Invoke those tools directly; use tool.schema only for a missing definition. "
            "Recent tools are optional discovery preferences, not permissions."
        )
        return ModelMessage(host_note.role if host_note else "system", (host_note.content + "\n" if host_note else "") + discovery_note)


    def _run_budgeted(
        self,
        base_request: ModelRequest,
        *,
        base_request_sha256: str,
        cancellation: _TaskBudget,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        empty_response_retries: int = 0,
        response_format_retries: int = 0,
        transient_provider_retries: int = 0,
        public_research_final_format: int = 0,
        workspace_edit_final_format: int = 0,
        complete_research_tools: bool = False,
        system_prefix: bool = False,
        tail_status: bool = False,
        context_version: int = 1,
        workflow_wait_yield: bool = False,
        production_wait_yield: bool = False,
        preferred_tool_ids: Sequence[str] | None = None,
        ordered_tool_preferences: bool = False,
        context_sized_tool_preferences: bool = False,
        completion_tool_page: bool = False,
        completion_tool_history: bool = False,
        promoted_schema_ceiling: bool = False,
        host_asked_tool_ids: Sequence[str] = (),
        recent_schema_page_bytes: int = 24 * 1024,
        fresh_result_reply_budget: int = 0,
        reader_reply_floor_commit: bool = False,
        final_answer_context: bool = False,
        base_evidence_reply_budget: bool = False,
        paged_public_repair_evidence: int = 0,
        rendered_prompt_reply_budget: bool = False,
        counted_context_budget: bool = False,
        exact_context_first: bool = False,
        corrective_tool_schema: bool = False,
        fit_leading_tool_schema: int = 0,
        schema_lookup_choices: bool = False,
        self_inspection_schema_version: int = 0,
        same_target_cas_batch_feedback: bool = False,
        decode_string_arguments: bool = False,
        request_target: Mapping[str, str] | None = None,
    ) -> MediatedModelToolTurnOutcome:
        # Public run validated the request, computed its identity, and checked
        # completed replay before loading the persisted budget.
        run_id = base_request.request_id
        owner_execution = (self.routing_binding.phase == "chat"
                           and self.routing_binding.role.role_id == "orchestrator.primary")
        limits = cancellation.run_limits
        max_turns = self.max_turns if limits is None else limits["max_turns"]
        max_calls = self.max_total_tool_calls if limits is None else limits["max_total_tool_calls"]
        task_sources = {}
        if paged_public_repair_evidence:
            from .context_public_evidence import project_repair_request
            working_budget = None
            if paged_public_repair_evidence == 2:
                initial_note = self._execution_host_note(limits, 1, max_turns, max_calls,
                    cancellation, (), context_version, request_target=request_target,
                    owner_execution=owner_execution)
                if preferred_tool_ids is not None:
                    initial_note = self._discovery_host_note(initial_note)
                minimum = replace(base_request, max_output_tokens=min(
                    base_request.max_output_tokens, MIN_FRESH_RESULT_REPLY_TOKENS))
                try:
                    working_budget = self._context_message_budget(minimum, minimum.messages, set(),
                        context_version=context_version, host_note=initial_note)
                except ModelProviderError as error:
                    if error.code != "context_budget_exhausted":
                        raise
                    working_budget = 0
            base_request, task_sources = project_repair_request(base_request, self.provider.route,
                int(self.context_tokens), message_budget_bytes=working_budget)
        from .mediated_failure_progress import FailureProgress
        from .mediated_failure_progress import time_is_nearly_up
        progress_guard = FailureProgress() if limits and limits["feedback_version"] >= 6 else None
        refused_calls = {} if limits and limits["feedback_version"] >= 9 else None  # G2 (Source152).
        # Source308a: after a change, an exact call may try once more; the same refusal again makes it final for the
        # rest of the request (later successes don't clear it). Each exact call's last real refusal, never cleared.
        final_calls = {} if limits and limits["feedback_version"] >= 10 else None
        last_refusals: dict[str, str] = {}
        guard_refused: set[str] = set()  # calls the host refused without running them (not a real refusal)
        recall_counts = {}
        reader_ends = {}
        legacy_capped_read = False
        reader_floor_pending = False
        pending_unarchived = {}
        messages = list(base_request.messages)
        receipts: list[MediatedToolReceipt] = []
        seen_provider_call_ids: set[str] = set()
        total_calls = 0
        recovering_empty_response = False
        recovering_response_format = False
        recovering_transient = False
        recovering_unbacked_claim = False
        finish_reminders, recovering_finish_check = 0, None  # Source312a
        recovering_no_work = False  # Source313a
        # Source243 (F2): the covered next step the last batch's refusals named, and the one continuation it gets.
        # Once per run: it spends the shared empty-response allowance, which every run's policy fixes at 1.
        named_step, recovering_next_step = None, None
        from .owner_turn_record import (NO_WORK_EVENT, NO_WORK_NOTE, TurnRecord, completion_result, unbacked_claim,
                                        update_result)
        completion = completion_result(base_request)
        saved_patch = None
        if (self.project_patch is not None and isinstance(completion, Mapping)
                and completion.get("status") == "accepted"):
            try:
                saved_patch = self.project_patch(completion.get("workflow_id"))
            except Exception as exc:  # Source186: the reply still goes out; the log says why it has no patch.
                self._emit(event_type="harness.model_tools.project_patch", level="WARNING",
                           message="The host could not save the project's patch", outcome="failed",
                           details={"workflow_id": str(completion.get("workflow_id"))[:128],
                                    "error_type": type(exc).__name__, "error": str(exc)[:300]}, run_id=run_id)
        turn_record = TurnRecord(update_result(base_request), completion, saved_patch)
        may_wait_for_route = bool(transient_provider_retries)
        rate_limit_waits = 0
        route_time = [0.0, 0.0, 0]  # Source337a: seconds lost and worked on this route, and its failed calls.
        from .model_route_cooling import held_reason
        route = self.provider.route
        quiet = held_reason(route.provider_id, route.model, getattr(route, "endpoint_origin", None)) == "unreliable"
        if quiet:  # Source337a R4: nothing else could take the step, so it is not made to leave its own route again.
            self._emit(event_type="harness.model_tools.route_unreliable", level="WARNING", outcome="kept",
                       message="This step runs on a route held as unreliable and is not made to leave it again",
                       run_id=run_id, details={"provider_id": route.provider_id, "model": route.model})
        previous_pending_workflow = None
        previous_pending_production = None
        previous_production_read_replayed = False
        promoted_tool_ids: set[str] = set()
        # Source343a: the tools this run's saved policy says the host asked for are required on each of its pages.
        # The finish check is told what that saved policy holds, on a fresh run and a resumed one alike, so its
        # words follow the run (a run saved before this change keeps its words, and so its request hashes).
        self._host_asked_on_page = frozenset(host_asked_tool_ids)
        run_asks = getattr(self.finish_check, "run_asks", None)
        if callable(run_asks):
            run_asks(tuple(host_asked_tool_ids))
        corrective_schemas_offered: set[str] = set()
        deferred_for_context: set[str] = set()
        available_tool_ids = frozenset(b.tool_id for b in self.catalog.bindings)
        reuse_discovery = preferred_tool_ids is not None
        preferred_tool_ids = tuple(preferred_tool_ids or ())
        context_reader = self._context_reader(run_id, base_request_sha256, context_version=context_version,
                                              task_sources=task_sources, before_turn=lambda: turn)
        stream_sequence = 0

        def progress(*args: Any, **kwargs: Any) -> None:
            nonlocal stream_sequence
            if on_stream_event is not None:
                stream_sequence += 1
                on_stream_event(replace(activity_event(*args, **kwargs), sequence=stream_sequence))

        # thinkfit1 (F2, Codex 5): a reply that went whole on thinking gets one retry, a second attempt of the SAME
        # step turn: `turn` numbers each exchange (its events), `shift` counts the retries, so the step's own turn is
        # turn - shift and its last exchange is max_turns + shift. think_retry is this exchange's retry, if it is one.
        shift, pending_retry, turn = 0, None, 0
        # Both places that queue a retry set these first; they are read only on a "room" retry.
        previous_reply_tokens, previous_thinking = 0, None
        while turn < max_turns + shift:
            turn += 1
            if turn == 2 and any(m.history_reference_start is not None for m in base_request.messages):
                # Follow-up exchanges spend their allowance on required calls and receipts.
                from .chat_tool_history import canonical_history
                base_request = replace(base_request, messages=canonical_history(base_request.messages))
                messages[:len(base_request.messages)] = base_request.messages
            last, think_retry, pending_retry = max_turns + shift, pending_retry, None
            replay_counts = None
            replay_overflow = False
            saved_count_record = None
            legacy_prepared_counts = False
            if counted_context_budget:
                prepared = self._single_event(self._events(run_id), 'mediated_model_turn.model_prepared', turn=turn)
                legacy_prepared_counts = prepared is not None and 'context_counts' not in prepared.payload
                if prepared is not None and 'context_counts' in prepared.payload:
                    expected = {**self._budget_binding(base_request_sha256), 'turn': turn}
                    tape = prepared.payload['context_counts']
                    if (any(prepared.payload.get(k) != v for k,v in expected.items())
                            or type(prepared.payload.get('turn')) is not int
                            or type(tape) is not dict or set(tape) not in ({'schema_version', 'counts'}, {'schema_version', 'counts', 'overflow'})
                            or type(tape['schema_version']) is not int or tape['schema_version'] != 1
                            or type(tape['counts']) is not list
                            or type(tape.get('overflow',False)) is not bool):
                        raise MediatedModelToolTurnIndeterminate('Recorded context counts differ from their prepared turn')
                    replay_counts = tape['counts']
                    replay_overflow = tape.get('overflow',False)
                    saved_count_record = tape
            counted_budget = (CountedRequestBudget(self.provider, cancellation, replay_counts=replay_counts,
                replay_overflow=replay_overflow, wire_allowance=self._wire_allowance) if counted_context_budget else None)
            provider_stream_sequence = 0

            def emit_stream_event(event: ModelStreamEvent) -> None:
                nonlocal provider_stream_sequence, stream_sequence
                if event.sequence != provider_stream_sequence + 1:
                    raise ValueError(
                        "provider stream event sequence is not contiguous within its turn"
                    )
                provider_stream_sequence = event.sequence
                stream_sequence += 1
                if on_stream_event is not None:
                    on_stream_event(replace(event, sequence=stream_sequence))

            host_note = self._execution_host_note(
                limits, turn - shift, max_turns, max(0, max_calls - total_calls),
                cancellation, receipts, context_version, request_target=request_target,
                owner_execution=owner_execution)
            if reuse_discovery:
                host_note = self._discovery_host_note(host_note)
            if progress_guard is not None:
                host_note = progress_guard.host_note(host_note)
            if recovering_empty_response:
                recovery_note = (
                    "Host recovery: your previous response finished without text or tool calls. "
                    "Continue once from the saved tool results, or report the remaining blocker. "
                    "Do not repeat completed actions. The original task, permissions, and remaining limits still apply."
                )
                host_note = ModelMessage(host_note.role if host_note else "system", (host_note.content + "\n" if host_note else "") + recovery_note)
                recovering_empty_response = False
            if recovering_response_format:
                recovery_note = (
                    "Host response correction: your last model response was rejected for invalid response format. "
                    "No tool calls from that rejected answer were executed. Return the required response format "
                    "using only the disclosed tools, or a final answer. Continue from the saved tool results; "
                    "do not repeat completed actions. The original task, permissions, and remaining limits still apply."
                )
                if recovering_response_format == "wrong_tool":
                    can_look_up = _DISCOVERY_TOOL_IDS <= available_tool_ids
                    recovery_note = (
                        "Host response correction: your last reply called a tool that isn't in this turn's list, so "
                        "nothing from that reply ran. Use only the tools listed now. "
                        + ("To reach another tool, find it with tool_catalog_page and open it with tool_schema. "
                           if can_look_up else "")
                        + "Continue from the saved tool results; do not repeat completed actions. "
                        "The original task, permissions, and remaining limits still apply."
                    )
                if self.provider.route.provider_id == "anthropic.claude-sdk":
                    recovery_note += (" Return host tool requests only inside the StructuredOutput response object "
                        "as type=tool_calls; do not call host tools directly and do not combine both in one reply.")
                host_note = ModelMessage(host_note.role if host_note else "system", (host_note.content + "\n" if host_note else "") + recovery_note)
                recovering_response_format = False
            if recovering_unbacked_claim:
                recovery_note = (
                    "Host check: your reply said a workflow is queued or running, or named one, and the host has no "
                    "record of it. Nothing has started from that reply. Call create_workflow and run_workflow now, or "
                    "tell the user plainly that nothing has started and why. If a workflow from an earlier turn really "
                    "is running, name it and say how you checked."
                )
                host_note = ModelMessage(host_note.role if host_note else "system", (host_note.content + "\n" if host_note else "") + recovery_note)
                recovering_unbacked_claim = False
            if recovering_next_step:
                shown = next((item.provider_name for item in self.catalog.bindings
                              if item.tool_id == recovering_next_step["tool_id"]), recovering_next_step["tool_id"])
                recovery_note = (
                    f"Host note: the last tool result named a next step this request's permission covers: {shown} "
                    f"with action {recovering_next_step['action']}. Stopping here leaves the task unfinished. Take "
                    "that step now if it fits the task, or tell the user plainly why not. Do not repeat the refused "
                    "call unchanged.")
                host_note = ModelMessage(host_note.role if host_note else "system",
                    (host_note.content + "\n" if host_note else "") + recovery_note)
                recovering_next_step = None
            if recovering_finish_check:
                host_note = ModelMessage(host_note.role if host_note else "system",
                    (host_note.content + "\n" if host_note else "") + recovering_finish_check)
                recovering_finish_check = None
            if recovering_no_work:
                host_note = ModelMessage(host_note.role if host_note else "system",
                    (host_note.content + "\n" if host_note else "") + NO_WORK_NOTE)
                recovering_no_work = False
            if recovering_transient:
                recovery_note = ("Host recovery: the previous model exchange reached a recorded transient failure. "
                    "Continue from the saved tool results. No completed host action is being replayed; "
                    "do not repeat completed actions. The original task, permissions and limits still apply.")
                if recovering_transient == "provider_cancelled":
                    recovery_note += (" The last reply tried to run something itself and the CLI stopped it. "
                        "Only request the disclosed host tools; run nothing yourself.")
                host_note = ModelMessage(host_note.role if host_note else "system",
                    (host_note.content + "\n" if host_note else "") + recovery_note)
                recovering_transient = False
            if turn_record.patch is not None or turn_record.artifacts:
                # Source193 (P192H, P192W): the model said "no verified patch link" above the host's own patch line.
                delivery_note = ("Host note: under your reply the host writes " + (
                    "where it saved this project's changes as a patch, what the patch holds and how to apply it"
                    + (", and how to write them to a new branch in the person's git repo"
                       if turn_record.patch.get("git_folder") else "")
                    if turn_record.patch is not None else "a link that opens each file saved this turn")
                    + ". Don't say there is no patch, file or link, and don't paste whole files; say in a few lines "
                    "what changed.")
                host_note = ModelMessage(host_note.role if host_note else "system",
                    (host_note.content + "\n" if host_note else "") + delivery_note)
            host_note = _recall_cap_note(host_note, recall_counts, context_version)
            final_answer_only = bool(legacy_capped_read or (final_answer_context and turn == last)
                or (progress_guard is not None and progress_guard.stop))
            turn_base = (self._fresh_result_request(base_request, messages, promoted_tool_ids,
                context_version=context_version, host_note=host_note,
                include_base=base_evidence_reply_budget or counted_context_budget,
                complete_groups=2 if fresh_result_reply_budget in (2, 3, 4, 5, 6, 7) else 1,
                partial_results=fresh_result_reply_budget in (3, 4, 5, 6, 7),
                workspace_reads=fresh_result_reply_budget in (4, 5, 6, 7),
                recent_read_pair=fresh_result_reply_budget in (5, 6, 7),
                recent_failed_test=fresh_result_reply_budget in (6, 7),
                affected_source=fresh_result_reply_budget == 7,
                final_answer_only=final_answer_only, counted_budget=counted_budget) if fresh_result_reply_budget else base_request)
            if reader_floor_pending:
                # Keep normal reply space when the exact page already fits.
                # Commit the allocation floor only when projection needs it.
                minimum = minimum_projection_rows(messages, len(base_request.messages), version=context_version)
                try:
                    reader_budget = self._context_message_budget(turn_base, messages, promoted_tool_ids,
                        context_version=context_version, host_note=host_note, final_answer_only=final_answer_only,
                        counted_budget=counted_budget)
                except ModelProviderError as error:
                    if error.code != "context_budget_exhausted":
                        raise
                    needs_reader_floor = True
                else:
                    needs_reader_floor = len(context_encoded(minimum)) > reader_budget
                if needs_reader_floor:
                    turn_base = replace(turn_base, max_output_tokens=min(
                        turn_base.max_output_tokens, MIN_FRESH_RESULT_REPLY_TOKENS))
            try:
                reader_floor_pending = False
                overflow_heads = any(message.role == "tool" and result_head_present(message.content)
                                     for message in messages[len(base_request.messages):])
                projected_messages, context_read = self._context_messages(
                    turn_base, messages, base_request_sha256, turn, promoted_tool_ids,
                    context_version=context_version, host_note=host_note, system_prefix=system_prefix, tail_status=tail_status,
                    final_answer_only=final_answer_only,
                    exact_catalog_options=({
                        'preferred_tool_ids': preferred_tool_ids,
                        'ordered_tool_preferences': ordered_tool_preferences,
                        'context_sized_tool_preferences': context_sized_tool_preferences,
                        'completion_tool_page': completion_tool_page,
                        'completion_tool_history': completion_tool_history,
                        'recent_schema_page_bytes': recent_schema_page_bytes,
                        'fit_leading_tool_schema': fit_leading_tool_schema,
                        'schema_lookup_choices': schema_lookup_choices,
                        'initial_self_inspection': self_inspection_schema_version == 1 and turn - shift == 1,
                        'complete_research_tools': complete_research_tools,
                    } if overflow_heads or (exact_context_first and not task_sources)
                         or (context_version >= 45 and self.routing_binding.phase == 'chat'
                             and self.context_ceiling == self.context_tokens) else None),
                    counted_budget=counted_budget, task_source_reader=overflow_heads and bool(task_sources),
                    reader_ends=reader_ends, promoted_schema_ceiling=promoted_schema_ceiling,
                )
                if projected_messages != messages:
                    archive_incomplete = any(
                        "result_overflow" in (payload := json.loads(message.content)) and "archived_result" not in payload
                        for message in messages[len(base_request.messages):]
                        if message.role == "tool" and '"result_overflow":' in message.content)
                    progress(f"context-{turn}", "system", "completed", "Context saved",
                             details={"message": ("Archived tool results remain available for exact recall."
                                                  if archive_incomplete else
                                                  "Full tool results remain available for exact recall."),
                                      "original_bytes": len(context_encoded([item.as_dict() for item in messages])),
                                      "retained_bytes": len(context_encoded([item.as_dict() for item in projected_messages]))})
                selection_messages = projected_messages if tail_status else None
                reader_messages = projected_messages[len(base_request.messages):] if context_version >= 46 else ()
                projected_messages = self._with_host_note(base_request, projected_messages, host_note, system_prefix=system_prefix, tail_status=tail_status)
                definitions, binding_by_name, visibility = self._turn_catalog(
                    turn_base,
                    projected_messages,
                    promoted_tool_ids,
                    context_read=context_read or bool(task_sources),
                    context_version=context_version,
                    preferred_tool_ids=preferred_tool_ids,
                    ordered_tool_preferences=ordered_tool_preferences,
                    context_sized_tool_preferences=context_sized_tool_preferences,
                    completion_tool_page=completion_tool_page,
                    completion_tool_history=completion_tool_history,
                    promoted_schema_ceiling=promoted_schema_ceiling,
                    recent_schema_page_bytes=recent_schema_page_bytes,
                    fit_leading_tool_schema=fit_leading_tool_schema,
                    schema_lookup_choices=schema_lookup_choices,
                    initial_self_inspection=self_inspection_schema_version == 1 and turn - shift == 1,
                    complete_research_tools=complete_research_tools,
                    selection_messages=selection_messages,
                    final_answer_only=final_answer_only,
                    counted_budget=counted_budget,
                )
            except ModelProviderError as error:
                # ctxfit1 (c): before any model call, a local route's step that can't fit is refused in plain
                # words with whole numbers (a reportable limit); anything later keeps today's handling.
                self._refuse_local_window(error, turn - shift, turn_base, messages=messages,
                                          base_count=len(base_request.messages), context_version=context_version)
                raise
            if context_version >= 17 and (turn == last
                    or (progress_guard is not None and progress_guard.stop)):
                # The final turn was already forbidden from executing a tool.
                # Disclose that real boundary rather than inviting unusable calls.
                hidden = sorted(set(visibility['hidden_tool_ids']) | set(visibility['advertised_tool_ids']))
                definitions = ()
                binding_by_name = MappingProxyType({})
                visibility = MappingProxyType({**visibility,
                    'advertised_tool_count': 0, 'advertised_tool_ids': [],
                    'hidden_tool_count': len(hidden), 'hidden_tool_ids': hidden,
                    'schema_lookup_choice_count': 0, 'schema_lookup_choice_bytes': 0,
                    'schema_bytes': 0, 'final_answer_only': True})
            turn_request = self._turn_request(turn_base, projected_messages, turn, definitions)
            if counted_budget is not None:
                prompt_count = counted_budget.count(turn_request)
                visibility = MappingProxyType({**visibility,
                    'rendered_prompt_tokens': prompt_count,
                    'input_count_basis': ('qualified_local_rendered_template' if prompt_count is not None else 'byte_estimate')})
            if rendered_prompt_reply_budget and turn_base.max_output_tokens < base_request.max_output_tokens:
                turn_request, prompt_count = self._measured_reply_request(run_id, base_request_sha256,
                    turn, turn_request, base_request.max_output_tokens, cancellation, counted_budget=counted_budget)
                visibility = MappingProxyType({**visibility,
                    "endpoint_prompt_tokens": prompt_count,
                    "conservative_reply_tokens": turn_base.max_output_tokens,
                    "final_answer_reserve_tokens": turn_request.max_output_tokens})
            if counted_budget is not None and not counted_budget.admits(turn_request):
                raise ModelProviderError('context_budget_exhausted', 'Measured prompt leaves insufficient reply capacity')
            measured_count = (prompt_count if rendered_prompt_reply_budget
                              and turn_base.max_output_tokens < base_request.max_output_tokens else None)
            effort_before = turn_request.reasoning_effort
            turn_request = self._thinking_turn_request(run_id, base_request_sha256, turn, turn_request, think_retry,
                                                       counted_budget)
            planned_reply = turn_request.max_output_tokens
            # ctxfit2 (Codex 3): this turn's count of its prompt serves the give-way while the thinking level is kept.
            turn_request, gave_way = self._wire_give_way(
                run_id, base_request_sha256, turn, turn_request, counted_budget, cancellation,
                known_count=measured_count if turn_request.reasoning_effort == effort_before else None)
            if self.chat_reply and think_retry == "room" and turn_request.max_output_tokens <= previous_reply_tokens:
                raise budget_failure(previous_reply_tokens, previous_thinking)
            if fresh_result_reply_budget:
                visibility = MappingProxyType({**visibility,
                    "requested_max_output_tokens": base_request.max_output_tokens,
                    "fresh_result_reply_budget_applied": planned_reply != base_request.max_output_tokens})
                if turn_base.max_output_tokens != base_request.max_output_tokens:
                    progress(f"reply-budget-{turn}", "system", "completed", "Fresh evidence retained",
                        details={"message": "Reply allowance includes reasoning and fits alongside the exact fresh results.",
                                 "requested_max_output_tokens": base_request.max_output_tokens,
                                 "max_output_tokens": planned_reply})
            if gave_way:  # ctxfit2 (0, Codex 5): the reserve fields say what is sent; the reply before stays beside.
                visibility = MappingProxyType({**visibility, "reply_lowered_tokens": gave_way,
                                               "reply_before_give_way_tokens": planned_reply,
                                               "final_answer_reserve_tokens": turn_request.max_output_tokens})
            if counted_budget is not None:
                visibility=MappingProxyType({**visibility,
                    'recorded_context_candidate_count':len(counted_budget.recorded_counts),
                    'recorded_context_counts_overflow':counted_budget.recorded_overflow})
            self.last_tool_visibility = visibility
            seen = getattr(self.finish_check, "tools_seen", None)  # Source343a
            if callable(seen):
                try:
                    seen(tuple(visibility.get("advertised_tool_ids", ())))
                except Exception:
                    pass  # Only what the host's closing says; never a reason to stop a turn.
            if context_version >= 36:
                deferred_for_context.update(visibility.get('deferred_known_tool_ids', ()))
            self._emit(
                event_type="harness.model_tools.catalog.selected",
                level="INFO",
                message="Selected the provider-visible tool page for this turn",
                outcome="selected",
                details={"turn": turn, **dict(visibility)},
                run_id=run_id,
            )
            progress(f"model-{turn}", "model", "running", f"Model · step {turn}",
                     details=model_activity_identity(self.provider, request=turn_request))
            from .route_call_line import WAITS
            waits, call_started, sent_before = [], time.monotonic(), self._calls_sent
            waits_token = WAITS.set(waits)
            try:
                result = self._observed_turn(
                    run_id,
                    base_request_sha256=base_request_sha256,
                    turn=turn,
                    request=turn_request,
                    reply_retry=self.chat_reply and think_retry == "room",
                    cancellation=cancellation,
                    on_stream_event=(
                        emit_stream_event if on_stream_event is not None else None
                    ),
                    context_counts=(saved_count_record if saved_count_record is not None else
                        {'schema_version':1,'counts':counted_budget.recorded_counts,'overflow':counted_budget.recorded_overflow})
                        if counted_budget is not None and not legacy_prepared_counts else None,
                )
            except Exception as error:
                status = "unconfirmed"
                stopped_stream_count = None
                details = {"error_code": "provider_failed", "cause": "Model step stopped"}
                try:
                    facts = capture_provider_failure(error)
                    code = (error.code if isinstance(error, MediatedModelTaskPreflightRefused)
                            else "provider_failed" if facts is None else facts["code"])
                    details = {"error_code": code, "cause": error}
                    status, receipt_hash, stopped_stream_count = self._stopped_model_evidence(
                        run_id, base_request_sha256=base_request_sha256, turn=turn,
                        request=turn_request, error=error,
                    )
                    if receipt_hash is not None:
                        details["receipt"] = receipt_hash
                    if status == "completed":
                        details["task_error_code"] = details.pop("error_code")
                except Exception:
                    error.add_note("Stopped model receipt verification could not be completed")
                try:
                    progress(
                        f"model-{turn}", "model", status,
                        "Model outcome unconfirmed" if status == "unconfirmed" else f"Model · step {turn}",
                        details=details,
                    )
                except Exception:
                    error.add_note("Stopped model feedback could not be delivered")
                if (self.chat_reply and think_retry == "room" and isinstance(error, ModelProviderError)
                        and error.code == "resource_not_admitted"):
                    raise budget_failure(previous_reply_tokens, previous_thinking) from error
                from .model_failure_steps import ROUTE_FAULTS
                from .model_route_cooling import _OUT_STATUS, cool, setting, unreliable
                # R1 a call really sent now, R2 a failure the route made (not while the host's network was down).
                if (not quiet and self._calls_sent > sent_before and status == "failed"
                        and details.get("error_code") in ROUTE_FAULTS and not getattr(error, "network_down", False)
                        and getattr(error, "status_code", None) not in _OUT_STATUS):  # S2: the account's, marked out.
                    queued, cooled = map(sum, zip(*waits)) if waits else (0.0, 0.0)
                    route_time[0] += time.monotonic() - call_started - queued + cooled  # R3: its own cooldown only.
                    route_time[2] += 1
                    if unreliable(*route_time):
                        # Source337a: the step leaves the route at once, which is held for workflows and chats.
                        self._emit(event_type="harness.model_tools.route_unreliable", level="WARNING",
                                   message="This step lost more time failing and waiting on its route than it worked",
                                   outcome="left", run_id=run_id, details={
                                       "turn": turn, "provider_id": route.provider_id, "model": route.model,
                                       "lost_seconds": round(route_time[0], 1), "worked_seconds": round(route_time[1], 1),
                                       "failed_calls": route_time[2],
                                       "lost_percent_limit": setting("unreliable_lost_percent")})
                        cool(route.provider_id, reason="unreliable", model=route.model,
                             origin=getattr(route, "endpoint_origin", None))
                        raise ModelProviderError("route_unreliable", "This route lost more time failing and waiting "
                                                 "than it worked; another route takes the step") from error
                if (self.chat_reply and status == "failed" and details.get("receipt")
                        and isinstance(error, ModelProviderError) and truncated_exchange(error, turn_request)):
                    previous_reply_tokens, previous_thinking = turn_request.max_output_tokens, None
                    pending_retry = self._chat_length_retry(run_id, base_request_sha256, turn, turn_request,
                        counted_budget, shift > 0, None, progress)
                    shift += 1
                    continue
                rate_limited = (type(error) in _REPLAYABLE and error.code == "upstream_status"
                                and error.status_code == 429)
                rate_limit_waits = rate_limit_waits + 1 if rate_limited else 0
                wait_in_line = rate_limited and may_wait_for_route and rate_limit_waits <= MAX_RATE_LIMIT_WAITS
                if ((transient_provider_retries or wait_in_line) and turn < last
                        and not self.native_tool_owner
                        and getattr(self.provider, "host_only_exchange", False) is True
                        and stopped_stream_count == 0
                        and status == "failed" and details.get("receipt") is not None
                        and type(error) in _REPLAYABLE):
                    from .model_failure_steps import chat_may_retry
                    if wait_in_line or chat_may_retry(error):
                        # Spend the persisted whole-task allowance while replaying
                        # the exact failed exchange too. Never re-run prior tools.
                        # A rate limit spends none: the route's line waits it out.
                        if not wait_in_line:
                            transient_provider_retries -= 1
                        recovering_transient = error.code
                        progress(f"provider-retry-{turn}", "system", "completed",
                                 "Rate limited; waiting in line" if wait_in_line else "Temporary model failure; retrying once",
                                 details={"error_code":error.code,"receipt":details["receipt"]})
                        for _ in range(5):
                            cancellation.check()
                            time.sleep(0.1)
                        continue
                observation = error.response_observation if type(error) is ModelProviderError else None
                # The reply is refused at parse time, so no invocation exists. The next turn gains no tool or permission.
                wrong_tool = (context_version >= 38 and type(error) is ModelProviderError
                              and error.code == "unauthorized_tool_call")
                if (response_format_retries and turn < last and not self.native_tool_owner
                        and status == "failed" and details.get("receipt") is not None
                        and type(error) is ModelProviderError
                        and (wrong_tool or error.code in {"invalid_tool_protocol", "invalid_json_output"})
                        and error.process_returncode in (None, 0)
                        and ((isinstance(observation, ModelResponseObservation)
                              and observation.request_id == turn_request.request_id
                              and observation.finish_reason in ({"stop", "end_turn", "completed", "tool_calls"} if wrong_tool
                                                                else {"stop", "end_turn", "completed"}))
                             or (getattr(self.provider, "host_only_exchange", False) is True
                                 and error.process_returncode == 0
                                 and stopped_stream_count == 0))):
                    # The failed exchange is durable and exact. Advance to a new
                    # turn, never re-execute its preceding tools. Reconstruction
                    # spends this same persisted allowance, including after a crash.
                    cancellation.check()
                    response_format_retries -= 1
                    recovering_response_format = "wrong_tool" if wrong_tool else True
                    progress(f"response-correction-{turn}", "system", "completed",
                             "Reply called a tool it doesn't have; correcting once" if wrong_tool
                             else "Response format rejected; correcting once")
                    if wrong_tool:
                        self._emit(
                            event_type="harness.model_tools.wrong_tool",
                            level="WARNING",
                            message="A reply called a tool outside this turn's list",
                            outcome="corrected",
                            details={"turn_count": turn},
                            run_id=run_id,
                        )
                    continue
                self._refuse_at_send(error, turn - shift, turn_request, run_id)  # ctxfit2 (d)
                raise
            finally:
                WAITS.reset(waits_token)
            if reader_messages:
                remember_shown_reader_ends(reader_messages, reader_ends)
            if pending_unarchived:
                # Persist only the row sent after rollover in an observed exchange.
                graph = self.tool_executor.operation_graph
                for row in turn_request.messages:
                    if row.role != "tool" or row.tool_call_id not in pending_unarchived:
                        continue
                    digest = pending_unarchived.pop(row.tool_call_id)
                    record_unarchived_tool_delivery(graph, digest, row.content, correlation_id=self._correlation_id(run_id))
            # Source337a: a call's wait out of its route's cooldown was lost (R3: a wait for a free slot is neither);
            # the rest of it worked. R1: a turn rebuilt from its record adds nothing.
            if self._calls_sent > sent_before:
                queued, cooled = map(sum, zip(*waits)) if waits else (0.0, 0.0)
                route_time[0] += cooled
                route_time[1] += time.monotonic() - call_started - queued
            rate_limit_waits = 0
            # Observed replay is reconstruction, not a fresh exchange. Let the
            # exact provider/tool recovery guards run before a budget rejection.
            from .model_reply_budget import reply_budget_warning
            reply_budget = reply_budget_warning(turn_request, result)
            budget_label = ""
            if reply_budget is not None:
                used = reply_budget['reported_completion_tokens']
                budget_label = (f" · reply {used if used is not None else 'usage not reported'}; "
                                f"turn allowance {turn_request.max_output_tokens}")
            progress(
                f"model-{turn}", "model", "completed", f"Model · step {turn}{budget_label}",
                details={**model_activity_identity(self.provider, observed_model=result.observed_model,
                                                   observed_provider=result.provider_id,
                                                   wire_effort=result.wire_reasoning_effort),
                         "tool_calls": len(result.tool_calls),
                         **({"reply_budget": {**reply_budget, 'turn_allowance_tokens': turn_request.max_output_tokens}}
                            if reply_budget is not None else {})},
                elapsed_ms=result.latency_ms,
            )
            partial_answer = (self.chat_reply and result.finish_reason == "length" and usable_partial(result, turn_request)
                              and not (turn_request.tools and isinstance(getattr(self.provider, "adapter", self.provider),
                                                                        NativeCliModelAdapter)))
            if self.chat_reply and result.finish_reason == "length" and not partial_answer:
                cancellation.check()
                previous_reply_tokens, previous_thinking = turn_request.max_output_tokens, result.reasoning_tokens
                pending_retry = self._chat_length_retry(run_id, base_request_sha256, turn, turn_request,
                    counted_budget, shift > 0, previous_thinking, progress)
                shift += 1
                continue
            if result.finish_reason == "length" and not partial_answer:
                cancellation.check()
                if (reply_budget is not None and reply_budget.get("output_limit_stage") == "reasoning"
                        and self._local_route()):
                    # thinkfit1 (F2): the whole reply went on thinking. One retry inside the step: thinking off where
                    # this route honours it, else the window's whole reply room; then plain words. Never a loop.
                    room = self._reply_room(turn_request, counted_budget)
                    retry = self._thinking_retry(run_id, base_request_sha256, turn, lambda: (
                        None if think_retry is not None else
                        "off" if (turn_request.reasoning_effort != "none" and self._honoured("none")) else
                        "low" if (turn_request.reasoning_effort not in ("none", "low") and self._honoured("low")) else
                        "room" if room is not None and room > turn_request.max_output_tokens else None))
                    thought = reply_budget.get("reported_reasoning_tokens")
                    self._emit(event_type="harness.model_tools.thinking_used_reply", level="WARNING",
                               message=("The model used its whole reply on thinking; "
                                        + ("retrying once with thinking off." if retry == "off" else
                                           "retrying once with thinking low." if retry == "low" else
                                           "retrying once with more reply room." if retry == "room" else
                                           "the step stops here.")),
                               outcome="retrying" if retry else "failed", run_id=run_id, durable=True,
                               details={"turn": turn, "reply_tokens": turn_request.max_output_tokens,
                                        "thinking_tokens": thought,
                                        "thinking_chars": reply_budget.get("reported_reasoning_chars"),
                                        "retry": retry, "reply_room_tokens": room,
                                        "reasoning_effort": turn_request.reasoning_effort,
                                        # Slice 5 (e): a step stopped here ran out of its reply's room on thinking.
                                        **(_thinking_failure() if retry is None else {})})
                    if retry is not None:
                        pending_retry, shift = retry, shift + 1  # Codex 5: the same step turn, asked once more.
                        progress(f"thinking-retry-{turn}", "system", "completed",
                                 "The model used its whole reply on thinking; retrying once with "
                                 + {"off": "thinking off", "low": "thinking low"}.get(retry, "more reply room"),
                                 details={"turn": turn - shift + 1, "retry": retry})
                        continue
                    what = (f"{thought} thinking tokens" if type(thought) is int else
                            f"about {reply_budget.get('reported_reasoning_chars') or 0} characters of thinking")
                    raise ModelProviderError(
                        "output_budget_exhausted",
                        f"The model used its whole reply on thinking: {what} and no answer within "
                        f"{turn_request.max_output_tokens} reply tokens"
                        + (" after one retry" if think_retry is not None else "") + ".")
            if partial_answer:
                self._append(run_id, suffix="partial-answer", event_type="mediated_model_turn.partial_answer",
                    payload={"base_request_sha256": base_request_sha256, "request_id": result.request_id,
                             "max_output_tokens": turn_request.max_output_tokens})
                result = replace(result, chat_limit_tokens=turn_request.max_output_tokens)
            else:
                self._require_complete_result(result)
            if not result.tool_calls:
                cancellation.check()
                if ((public_research_final_format in (2, 3) or (public_research_final_format == 1 and not definitions))
                        and not base_request.require_json_object
                        and is_textual_tool_call(
                            result.content, {tool.name for tool in self.catalog.definitions}
                            | ({READ_TOOL_NAME} if public_research_final_format == 3 else set()))):
                    # The completed provider exchange is retained exactly. This
                    # is a non-answer, not an executable call or a failed transport.
                    # No extra turn or automatic action allowance is introduced.
                    raise ModelProviderError(
                        "invalid_tool_protocol",
                        "public-research worker returned only unexecuted tool-call text; "
                        "the response is not a sourced answer or an honest limitation report",
                    )
                if (workspace_edit_final_format == 1 and not base_request.require_json_object
                        and is_textual_tool_call(result.content,
                            {tool.name for tool in self.catalog.definitions} | {READ_TOOL_NAME})):
                    # Keep every prior edit/check and this exact non-answer.
                    # Never turn textual syntax into another action or retry.
                    raise ModelProviderError(
                        "invalid_tool_protocol",
                        "workspace worker returned only unexecuted tool-call text, not a completion report; "
                        "prior edits and test receipts remain saved for inspection",
                    )
                if not result.content.strip():
                    if empty_response_retries and turn < last:
                        # The empty exchange is already durably observed. Advance
                        # to a new model turn; never repeat its preceding tools.
                        # Reconstruction takes this same branch only for runs
                        # whose policy fixed this allowance before execution.
                        empty_response_retries -= 1
                        recovering_empty_response = True
                        progress(f"empty-response-{turn}", "system", "completed",
                                 "Empty response; continuing once")
                        continue
                    raise ModelProviderError(
                        "empty_response",
                        "provider completed without visible content or a tool call",
                    )
                # Only when a tool call can still follow: the next turn is not the last (the last takes no tools)
                # and tool calls remain. Otherwise the lead would be told to decide and could not.
                if (not partial_answer and self.finish_check is not None and finish_reminders < FINISH_REMINDERS and turn + 1 < last
                        and total_calls < max_calls and not (progress_guard is not None and progress_guard.stop)
                        and not self.native_tool_owner and not base_request.require_json_object):
                    try:
                        unfinished = self.finish_check()
                    except Exception as noted:
                        note_failure("mediated_model_turn.finish_check_failed",
                                     "The turn's finish check could not be read; the answer went out with no reminder turn.",
                                     component="mediated_model_tool_runner",
                                     error=noted, code="finish_check_unreadable",
                                     turn_count=turn, correlation={"run_id": run_id})
                        unfinished = None  # A check that can't be read never holds a turn.
                    if unfinished:
                        finish_reminders += 1
                        recovering_finish_check = str(unfinished)
                        progress(f"finish-check-{turn}", "system", "completed",
                                 "The answer came before the turn's work was finished; continuing")
                        self._emit(
                            event_type="harness.model_tools.finish_check_continued",
                            level="WARNING",
                            message="A reply came while the turn's finish check still had something open",
                            outcome="continued",
                            details={"turn_count": turn, "reminder": finish_reminders},
                            run_id=run_id,
                        )
                        continue
                if (not partial_answer and named_step is not None and context_version >= 37
                        and owner_execution and not self.native_tool_owner and not base_request.require_json_object
                        and empty_response_retries and turn < last
                        and named_step["tool_id"] in available_tool_ids):
                    # Source243 (F2): an answer right after a refusal that named the covered way forward. Decided
                    # from saved receipts only, so a resume takes this same branch.
                    empty_response_retries -= 1
                    recovering_next_step = named_step
                    progress(f"next-step-{turn}", "system", "completed",
                             "Stopped after a result that named a next step; continuing once")
                    self._emit(
                        event_type="harness.model_tools.next_step_continued",
                        level="WARNING",
                        message="A reply stopped right after a refusal that named the covered next step",
                        outcome="continued",
                        details={"turn_count": turn, "tool_id": named_step["tool_id"],
                                 "action": named_step["action"]},
                        run_id=run_id,
                    )
                    continue
                no_work_notice = False
                if (not partial_answer and context_version >= 37 and owner_execution and not self.native_tool_owner
                        and not base_request.require_json_object and not self.workflow_completion
                        and completion is None and turn_record.looked_only(total_calls)):
                    # Source313a: the lead's answer to a person's message, after a turn whose every tool call went
                    # to a read-only tool and that did no work (the host's own receipts; no word of the answer is read). The lead is told once, while a
                    # tool call can still follow, and the turn goes on. The telling is saved before the next call,
                    # so a resume follows it whatever the live state says now. With no room, the answer goes out
                    # with the host's sentence above it.
                    saved_events = self._events(run_id)
                    told = self._single_event(saved_events, NO_WORK_EVENT)
                    room = (turn + 1 < last and total_calls < max_calls
                            and not (progress_guard is not None and progress_guard.stop))
                    if (told is None and room and self._single_event(
                            saved_events, "mediated_model_turn.model_prepared", turn=turn + 1) is None):
                        told = self._append(run_id, suffix="no-work-reminder", event_type=NO_WORK_EVENT,
                            payload={"schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
                                     "base_request_sha256": base_request_sha256, "turn": turn})
                        self._emit(
                            event_type="harness.model_tools.no_work_reminder",
                            level="WARNING",
                            message="An answer came after a turn that only looked things up",
                            outcome="continued",
                            details={"turn_count": turn, "tool_calls": total_calls},
                            run_id=run_id,
                        )
                    if told is not None and told.payload.get("turn") == turn:
                        recovering_no_work = True
                        progress(f"no-work-{turn}", "system", "completed",
                                 "This turn only looked things up; asking once before the answer goes out")
                        continue
                    no_work_notice = told is None and not room
                    if no_work_notice:
                        self._emit(
                            event_type="harness.model_tools.no_work_reminder",
                            level="WARNING",
                            message="An answer came after a turn that only looked things up",
                            outcome="delivered_with_notice",
                            details={"turn_count": turn, "tool_calls": total_calls},
                            run_id=run_id,
                        )
                if (not partial_answer and context_version >= 37 and owner_execution and not self.native_tool_owner
                        and not base_request.require_json_object):
                    # A resume follows the turn already saved, whatever the live state says now.
                    claim = (self._single_event(self._events(run_id), "mediated_model_turn.model_prepared",
                                                turn=turn + 1) is not None
                             or unbacked_claim(result.content, turn_record, self.work_state))
                    if claim and empty_response_retries and turn < last:
                        empty_response_retries -= 1
                        recovering_unbacked_claim = True
                        progress(f"unbacked-claim-{turn}", "system", "completed",
                                 "Reply claims work the host has no record of; correcting once")
                        self._emit(
                            event_type="harness.model_tools.unbacked_claim",
                            level="WARNING",
                            message="A reply claims work the host has no record of",
                            outcome="corrected",
                            details={"turn_count": turn},
                            run_id=run_id,
                        )
                        continue
                    if claim:
                        self._emit(
                            event_type="harness.model_tools.unbacked_claim",
                            level="WARNING",
                            message="A reply claims work the host has no record of",
                            outcome="delivered_with_record",
                            details={"turn_count": turn},
                            run_id=run_id,
                        )
                    if result.chat_archive_failed:
                        body, _, archive_note = result.content.rpartition("\n\n" + HOST_RECORD_PREFIX)
                        result = turn_record.marked(replace(result, content=body), quiet=self.workflow_completion,
                                                    nothing_ran=no_work_notice)
                        separator = " " if "\n\n" + HOST_RECORD_PREFIX in result.content else "\n\n" + HOST_RECORD_PREFIX
                        result = replace(result, content=result.content + separator + archive_note)
                    else:
                        result = turn_record.marked(result, quiet=self.workflow_completion, nothing_ran=no_work_notice)
                transcript_sha256 = self._transcript_hash(messages, result)
                outcome = MediatedModelToolTurnOutcome(
                    run_id,
                    turn - shift if self.chat_reply else turn,
                    total_calls,
                    result,
                    tuple(receipts),
                    transcript_sha256,
                )
                cancellation.check()
                outcome = self._persist_outcome(
                    outcome, messages=messages,
                    base_request_sha256=base_request_sha256,
                )
                self._emit(
                    event_type="harness.model_tools.completed",
                    level="INFO",
                    message="Finite mediated provider tool-call run completed",
                    outcome="completed",
                    details={
                        "turn_count": turn,
                        "tool_call_count": total_calls,
                        "transcript_sha256": transcript_sha256,
                    },
                    run_id=run_id,
                )
                return outcome
            if turn >= last or (progress_guard is not None and progress_guard.stop):
                raise MediatedModelToolTurnLimit(
                    "provider requested tools at the final allowed turn"
                )
            raw_call_ids = tuple(call.call_id for call in result.tool_calls)
            if len(set(raw_call_ids)) != len(raw_call_ids) or any(
                call_id in seen_provider_call_ids for call_id in raw_call_ids
            ):
                raise MediatedModelToolTurnIndeterminate(
                    "provider reused a tool_call identifier within one run"
                )
            seen_provider_call_ids.update(raw_call_ids)
            provider_calls = result.tool_calls
            if decode_string_arguments:  # Source248: JSON text for an object/array argument, by the tool's own schema.
                provider_calls, decoded_arguments = _decoded_calls(
                    provider_calls, {definition.name: definition for definition in self.catalog.definitions})
                if decoded_arguments:
                    self._append(run_id, suffix=f"arguments-decoded-{turn}",
                                 event_type="mediated_model_turn.arguments_decoded",
                                 payload={"schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
                                          "base_request_sha256": base_request_sha256, "turn": turn,
                                          "decoded": [{"call_id": call_id, "arguments": names}
                                                      for call_id, names in sorted(decoded_arguments.items())]},
                                 occurred_at_ns=result.completed_at_ns)
            turn_calls = self._deduplicate_turn_calls(
                provider_calls,
                binding_by_name,
            )
            total_calls += len(turn_calls)
            turn_record.asked(turn_calls)
            if total_calls > max_calls:
                raise MediatedModelToolTurnLimit(
                    "provider exceeded the total mediated tool-call limit"
                )
            conflicts = (self._conflicting_cas_batch_calls(turn_calls, binding_by_name)
                         if same_target_cas_batch_feedback else set())
            assistant = ModelMessage("assistant", result.content, turn_calls)
            messages.append(assistant)
            batch_start, receipt_start = len(messages), len(receipts)
            batch_failures = {}
            pending_workflow = None
            pending_production = None
            production_read_replayed = False
            page_candidates = {}
            reader_calls = set()
            capped_calls = set()
            if context_version >= 13:
                entry = context_reader.registry.resolve(READ_TOOL_ID, self._context_read_definitions[context_version].version)
                for call in turn_calls:
                    if call.name not in binding_by_name:
                        raise ModelProviderError("unauthorized_tool_call",
                                                 "provider requested a tool outside the exact mediated catalog")
                    if call.name != READ_TOOL_NAME:
                        continue
                    reader_calls.add(call.call_id)
                    cancellation.check()
                    try:
                        arguments = entry.definition.validate_arguments(call.arguments)
                        if context_version >= 45 and self.routing_binding.phase == "chat" and arguments.get("view") != "task_source":
                            number = arguments["result"]
                            if recall_counts.get(number, 0) >= MAX_CHAT_RESULT_PAGES:
                                capped_calls.add(call.call_id)
                                legacy_capped_read = context_version == 45
                                continue
                            recall_counts[number] = recall_counts.get(number, 0) + 1
                        page_candidates[call.call_id] = entry.handler(self.workload, arguments)
                    except (ValueError, TypeError, KeyError, OSError):
                        # The real executor records invalid arguments or read
                        # failures first; budgeting uses their actual receipts.
                        pass
            order = list(enumerate(turn_calls))
            if reader_calls:
                order.sort(key=lambda item: (item[1].call_id in reader_calls,
                                             item[1].call_id in page_candidates))
            allocated_reader = None
            invocation_order = {}
            invocation_tools = {}
            invocation_actions = {}  # Source246 (auditor S6): the payload action each call named, for the next step.
            from .typed_failure_facts import call_action
            for call_index, call in order:
                tool_binding = binding_by_name.get(call.name)
                if tool_binding is None:
                    raise ModelProviderError(
                        "unauthorized_tool_call",
                        "provider requested a tool outside the exact mediated catalog",
                    )
                invocation = self._invocation(
                    run_id,
                    turn,
                    call,
                    tool_binding,
                    created_at_ns=result.completed_at_ns + call_index,
                )

                result_number = total_calls - len(turn_calls) + call_index + 1

                def overflow(payload, content, receipt, result_overflow):
                    clipped = self._oversized_tool_result(
                        run_id, base_request_sha256, turn, turn_request, assistant, call,
                        result_number, context_version, payload, content, receipt, result_overflow)
                    if "archived_result" not in json.loads(clipped):
                        pending_unarchived[call.call_id] = receipt.terminal_event_hash
                    return clipped

                def archive_oversized_body(raw):
                    return self._store_result_archive(assistant, call,
                        archived_tool_body(raw, invocation.invocation_sha256), result_number, context_version)

                invocation_order[invocation.invocation_sha256] = call_index
                invocation_tools[invocation.invocation_sha256] = tool_binding.tool_id
                invocation_actions[invocation.invocation_sha256] = call_action(invocation.arguments)
                if call.call_id in page_candidates and allocated_reader is None:
                    next_note = self._execution_host_note(
                        limits, turn - shift + 1, max_turns, max(0, max_calls - total_calls),
                        cancellation, receipts, context_version, request_target=request_target,
                        owner_execution=owner_execution)
                    if reuse_discovery and (context_version >= 26 or reader_reply_floor_commit):
                        next_note = self._discovery_host_note(next_note)
                    if reader_reply_floor_commit and progress_guard is not None:
                        next_note = progress_guard.projected(
                            receipts[receipt_start:], batch_failures, invocation_tools).host_note(next_note)
                    if context_version >= 46:
                        next_note = _recall_cap_note(next_note, recall_counts, context_version)
                    reader_base = (replace(base_request, max_output_tokens=min(
                        base_request.max_output_tokens, MIN_FRESH_RESULT_REPLY_TOKENS))
                        if fresh_result_reply_budget else base_request)
                    if counted_budget is not None:
                        lengths = self._recorded_reader_pages(run_id,base_request_sha256,turn,
                            reader_base,messages,turn_calls,page_candidates,promoted_tool_ids,
                            context_version=context_version,host_note=next_note,
                            counted_budget=counted_budget,cancellation=cancellation)
                    else:
                        lengths = self._allocate_reader_pages(
                            reader_base, messages, turn_calls, page_candidates, promoted_tool_ids,
                            context_version=context_version, host_note=next_note)
                    page_limits = {_hash_id("model-tool-call", run_id, str(turn), call_id, READ_TOOL_ID): length
                                   for call_id, length in lengths.items()}
                    allocated_reader = self._bounded_context_reader(
                        context_reader, page_limits, context_version=context_version)
                progress(
                    invocation.invocation_id, "tool", "running", tool_binding.tool_id,
                    details={"arguments": call.arguments},
                )
                try:
                    executor = ((allocated_reader if call.call_id in page_candidates else context_reader)
                                if tool_binding.tool_id == READ_TOOL_ID else self.tool_executor)
                    turn_record.called(self._declared_effect(executor, tool_binding))  # Source313a
                    if call.call_id in capped_calls:
                        executor._reject_input(invocation, self.routing_binding, MediatedToolInvalidArguments(
                            "The four-page limit for this result was reached. Answer from the pages already returned."
                            if context_version == 45 else "This result reached its four-page limit. Other tools remain available."),
                            cancellation=cancellation)
                    if call.call_id in conflicts:
                        # Use the existing durable no-effect input rejection, before
                        # approval/preparation. Replay reconstructs the exact group.
                        executor._reject_input(invocation, self.routing_binding,
                            MediatedToolInvalidArguments(
                                "Conflicting edit batch: multiple edits to the same file use the same "
                                "expected_sha256. None of these conflicting edits was approved or "
                                "executed; no write attempts were used. Combine them into one exact "
                                "edit, or send one edit and use its returned SHA for the next. "
                                "Unrelated calls keep their normal checks."
                            ), cancellation=cancellation)
                    if (final_calls is not None and tool_binding.tool_id != READ_TOOL_ID
                            and _exact_call_key(call) in final_calls):
                        guard_refused.add(call.call_id)  # Source308a
                        executor._reject_input(invocation, self.routing_binding, MediatedToolInvalidArguments(
                            "This exact call met the same refusal twice in this request and is refused for the rest "
                            "of it; it was not run again. Its refusal: " + final_calls[_exact_call_key(call)]
                            + " Change the arguments or take a different step."), cancellation=cancellation)
                    if (refused_calls is not None and tool_binding.tool_id != READ_TOOL_ID
                            and _exact_call_key(call) in refused_calls):
                        guard_refused.add(call.call_id)  # Source308a
                        # G2 (Source152): the same exact call met a permanent refusal; don't run it again.
                        executor._reject_input(invocation, self.routing_binding, MediatedToolInvalidArguments(
                            "This exact call already failed in this request and was not run again. Its refusal: "
                            + refused_calls[_exact_call_key(call)] + " Change the arguments or take a different "
                            "step first; repeating it unchanged gets the same refusal."), cancellation=cancellation)
                    tool_done = (cancellation.tool_running() if isinstance(cancellation, _TaskBudget)
                                 else None)  # Source307b: a running tool is progress at the step's deadline.
                    try:
                        tool_outcome = executor.execute(
                            invocation,
                            self.routing_binding,
                            cancellation=cancellation,
                            **({} if (page := self._discovery_page_bytes(
                                tool_binding.tool_id, turn_request, messages, context_version)) is None
                               else {"result_page_bytes": page}),
                            # Discovery and recall pages carry exact, schema-shaped replies to the runner.
                            **({} if tool_binding.tool_id in _DISCOVERY_TOOL_IDS or tool_binding.tool_id == READ_TOOL_ID
                               else {"archive_oversized_result": archive_oversized_body}),
                        )
                    finally:
                        if tool_done is not None:
                            tool_done()
                except ModelExecutionCancelled as error:
                    # Resolve the cooperative signal without replacing a captured
                    # host stop with a later deadline; user Stop still wins.
                    try:
                        cancellation.check(interrupted=error)
                    except ModelProviderError as classified:
                        progress(
                            invocation.invocation_id, "tool", "failed", tool_binding.tool_id,
                            details={"error_code": classified.code, "cause": str(classified)},
                        )
                        raise
                    progress(
                        invocation.invocation_id, "tool", "failed", tool_binding.tool_id,
                        details={"error_code": error.code, "cause": str(error)},
                    )
                    raise
                except MediatedToolApprovalRequired as error:
                    try:
                        cancellation.check()
                    except ModelProviderError as classified:
                        progress(
                            invocation.invocation_id, "tool", "failed", tool_binding.tool_id,
                            details={"error_code": classified.code, "cause": str(classified)},
                        )
                        raise
                    progress(invocation.invocation_id, "tool", "waiting", tool_binding.tool_id,
                             details={"reason": "Approval required", "arguments": call.arguments})
                    self._emit(
                        event_type="harness.model_tools.approval.required",
                        level="INFO",
                        message="Provider tool call is waiting for exact approval",
                        outcome="waiting",
                        details={
                            "turn": turn,
                            "provider_call_id": call.call_id,
                            "provider_tool_name": call.name,
                            "invocation_id": invocation.invocation_id,
                            "invocation_sha256": invocation.invocation_sha256,
                        },
                        run_id=run_id,
                    )
                    raise MediatedModelToolApprovalPending(
                        invocation,
                        call,
                        turn=turn,
                    ) from error
                except MediatedToolExecutionError as error:
                    activity_error_code = None if error.receipt is None else error.receipt.error_code
                    activity_cause = error.failure_detail or error.__cause__ or error
                    if isinstance(error.__cause__, ModelExecutionCancelled) and (
                        error.receipt is None or not error.receipt.replayed
                    ):
                        try:
                            cancellation.check()
                        except ModelProviderError as classified:
                            activity_error_code = classified.code
                            activity_cause = str(classified)
                    progress(
                        invocation.invocation_id, "tool", "failed", tool_binding.tool_id,
                        details={"arguments": call.arguments,
                                 "error_code": activity_error_code,
                                 "cause": activity_cause,
                                 "receipt": None if error.receipt is None else error.receipt.terminal_event_hash},
                        elapsed_ms=None if error.receipt is None else
                        (error.receipt.completed_at_ns - error.receipt.started_at_ns) / 1_000_000,
                    )
                    if error.receipt is None:
                        raise MediatedModelToolTurnIndeterminate(
                            "failed tool call lacks a durable receipt"
                        ) from error
                    receipts.append(error.receipt)
                    self._detail_tool_row(run_id, turn, call_index + 1, tool_binding.tool_id, error.receipt,
                                          call.arguments, failed=True,  # Source341a
                                          passed=(logged_failure(error, cancellation)
                                                  if error.receipt.replayed is False
                                                  and getattr(executor, "debug_log", None) is not None else None))
                    batch_failures[error.receipt.invocation_sha256] = error.failure_detail
                    turn_record.refused(error.failure_detail)  # Source243: a typed stop the host states itself.
                    final_now = False
                    if refused_calls is not None:
                        refusal = _permanent_refusal(error, conflicted=call.call_id in conflicts)
                        guarded = call.call_id in guard_refused
                        guard_refused.discard(call.call_id)
                        if refusal is not None:
                            refused_calls.setdefault(_exact_call_key(call), refusal)
                            if final_calls is not None and not guarded:  # Source308a: a real refusal
                                key = _exact_call_key(call)
                                if last_refusals.get(key) == refusal and key not in final_calls:
                                    final_calls[key] = refusal
                                    final_now = True
                                last_refusals[key] = refusal
                    messages.append(
                        self._tool_message(
                            call,
                            receipt=error.receipt,
                            result=None,
                            overflow=overflow,
                            failure=(error.failure_detail or activity_detail(error.__cause__ or error))
                            + ("\nThis exact call will be refused again." if final_now else ""),
                        )
                    )
                    if corrective_tool_schema:
                        target = corrective_tool_id(tool_binding.tool_id, tool_binding.tool_version,
                                                    call.arguments, error.receipt, available_tool_ids)
                        if (target is not None and target not in corrective_schemas_offered
                                and target not in deferred_for_context):
                            # Replayed rejections reconstruct this same one-time offer.
                            # Normal schema paging enforces the real context limit;
                            # no call, permission, retry or turn is added here.
                            corrective_schemas_offered.add(target)
                            promoted_tool_ids.add(target)
                    if not error.receipt.replayed:
                        cancellation.check()
                    if isinstance(error.__cause__, ModelExecutionCancelled):
                        raise error.__cause__
                else:
                    progress(
                        invocation.invocation_id, "tool", "completed",
                        follow_up_label(tool_binding.tool_id, tool_outcome.result) or tool_binding.tool_id,  # 309a
                        details={"arguments": call.arguments,
                                 "receipt": tool_outcome.receipt.terminal_event_hash,
                                 "result_artifact": None if tool_outcome.receipt.result_artifact is None
                                 else tool_outcome.receipt.result_artifact.artifact_id},
                        elapsed_ms=(tool_outcome.receipt.completed_at_ns - tool_outcome.receipt.started_at_ns) / 1_000_000,
                    )
                    receipts.append(tool_outcome.receipt)
                    self._detail_tool_row(run_id, turn, call_index + 1, tool_binding.tool_id, tool_outcome.receipt,
                                          call.arguments, failed=False)  # Source341a
                    turn_record.note(tool_binding.tool_id, call.arguments, tool_outcome.result)
                    messages.append(
                        self._tool_message(
                            call,
                            receipt=tool_outcome.receipt,
                            result=tool_outcome.result,
                            overflow=overflow,
                            result_overflow=tool_outcome.result_overflow,
                        )
                    )
                    if not tool_outcome.receipt.replayed:
                        cancellation.check()
                    if workflow_wait_yield and len(turn_calls) == 1:
                        from .workflow_wait_yield import pending_workflow_read
                        pending_workflow = pending_workflow_read(tool_binding.tool_id, call, tool_outcome)
                    if production_wait_yield and len(turn_calls) == 1:
                        from .workflow_wait_yield import pending_production_read
                        pending_production = pending_production_read(tool_binding.tool_id, call, tool_outcome)
                        production_read_replayed = tool_outcome.receipt.replayed
                    if tool_binding.tool_id == "tool.schema":
                        # Discovery v3 accepts provider names. Promote the canonical
                        # ID returned by the authority, including on receipt replay.
                        promoted_tool_ids.add(str(tool_outcome.result["tool"]["tool_id"]))
                if context_version >= 6 and tool_binding.tool_id != "tool.schema":
                    # A discovered schema is guaranteed until a completed attempt
                    # uses it. Exact receipt replay reconstructs this same set.
                    # Unarchived calls still require their schema through the
                    # normal catalog rules; archival then permits it to rotate out.
                    promoted_tool_ids.discard(tool_binding.tool_id)
                    preferred_tool_ids = tuple(tool for tool in preferred_tool_ids if tool != tool_binding.tool_id)
            if reader_calls:
                call_order = {call.call_id: index for index, call in enumerate(turn_calls)}
                messages[batch_start:] = sorted(messages[batch_start:], key=lambda message: call_order[message.tool_call_id])
                receipts[receipt_start:] = sorted(receipts[receipt_start:], key=lambda receipt: invocation_order[receipt.invocation_sha256])
            self.tool_trace.extend((invocation_tools.get(receipt.invocation_sha256), invocation_actions.get(
                receipt.invocation_sha256), receipt.status, receipt.error_code) for receipt in receipts[receipt_start:])
            reader_floor_pending = reader_reply_floor_commit and bool(fresh_result_reply_budget) and any(
                receipt.status == "succeeded" and invocation_tools[receipt.invocation_sha256] == READ_TOOL_ID
                for receipt in receipts[receipt_start:])
            if refused_calls is not None and any(
                    receipt.status == "succeeded" and invocation_tools[receipt.invocation_sha256] not in (
                        "tool.catalog_page", "tool.schema", "context.read_tool_result")
                    for receipt in receipts[receipt_start:]):
                refused_calls.clear()  # G2: the model changed something, so earlier refusals may no longer hold.
            if progress_guard is not None:
                progress_guard.observe(receipts[receipt_start:], batch_failures, invocation_tools)
                progress_guard.out_of_time = owner_execution and time_is_nearly_up(cancellation, receipts)
                if progress_guard.stop:
                    self._append(run_id, suffix="no-progress", event_type="mediated_model_turn.no_progress",
                        payload={"schema_version": MEDIATED_MODEL_TOOL_SCHEMA_VERSION,
                            "base_request_sha256": base_request_sha256, "after_turn": turn,
                            **progress_guard.snapshot()},
                        occurred_at_ns=max(receipt.completed_at_ns for receipt in receipts))
                    progress("no-progress", "system", "completed",
                             "Nearly out of time; reporting" if progress_guard.out_of_time else "Work blocked by repeated refusals",
                        details=progress_guard.snapshot())
            if turn + 1 >= last or total_calls >= max_calls or (progress_guard is not None and progress_guard.stop):
                for index, number in enumerate(range(total_calls - len(turn_calls) + 1, total_calls + 1), batch_start):
                    messages[index] = self._result_without_paging(messages[index], number)
            from .typed_failure_facts import named_next_step
            # Source243 (F2): the covered next step this batch's refusals named, unless the batch already took it.
            named_step = named_next_step(
                [batch_failures[receipt.invocation_sha256] for receipt in receipts[receipt_start:]
                 if receipt.invocation_sha256 in batch_failures],
                taken={(invocation_tools[receipt.invocation_sha256], invocation_actions[receipt.invocation_sha256])
                       for receipt in receipts[receipt_start:] if receipt.status == "succeeded"})
            workflow_wait = pending_workflow is not None and pending_workflow == previous_pending_workflow
            production_wait = pending_production is not None and pending_production == previous_pending_production
            if workflow_wait or production_wait:
                from .workflow_wait_yield import waiting_result, production_waiting_result
                cancellation.check()
                final = (waiting_result(base_request.request_id, pending_workflow[0],
                    max(result.completed_at_ns, receipts[-1].completed_at_ns)) if workflow_wait else
                    production_waiting_result(base_request.request_id, pending_production[0],
                        max(result.completed_at_ns, receipts[-1].completed_at_ns),
                        saved_reads=production_read_replayed or previous_production_read_replayed))
                transcript_sha256 = _sha256(_canonical_json(
                    [item.as_dict() for item in (*messages, ModelMessage("assistant", final.content))],
                    name="workflow wait transcript"))
                outcome = MediatedModelToolTurnOutcome(run_id, turn, total_calls,
                    final, tuple(receipts), transcript_sha256)
                outcome = self._persist_outcome(
                    outcome, messages=messages,
                    base_request_sha256=base_request_sha256,
                )
                progress("workflow-wait", "system", "completed", "Waiting for background workflow" if workflow_wait else "Waiting for background production",
                         details={"workflow_id" if workflow_wait else "production_id":
                                  pending_workflow[0] if workflow_wait else pending_production[0], "task_complete": False})
                return outcome
            previous_pending_workflow = pending_workflow
            previous_pending_production = pending_production
            previous_production_read_replayed = production_read_replayed
        raise MediatedModelToolTurnLimit("provider tool-call turn limit was exhausted")


__all__ = [
    "MAX_MEDIATED_MODEL_TOTAL_TOOL_CALLS",
    "MAX_MEDIATED_MODEL_TOOL_RESULT_BYTES",
    "MAX_MEDIATED_MODEL_TURNS",
    "MEDIATED_MODEL_TOOL_SCHEMA_VERSION",
    "MediatedModelToolApprovalPending",
    "MediatedModelToolBinding",
    "MediatedModelToolCatalog",
    "MediatedModelToolTurnError",
    "MediatedModelToolTurnIndeterminate",
    "MediatedModelToolTurnLimit",
    "MediatedModelToolTurnOutcome",
    "MediatedModelToolTurnRunner",
    "MediatedModelToolWorkload",
    "ModelToolTurnExecutor",
    "build_mediated_model_tool_catalog",
    "mediated_tool_schema_reservation_bytes",
]
