"""Unified H1 runtime for ordinary chat and durable repository analysis."""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from functools import partial
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, Protocol

from .live_primary import PrimaryChanges, using_primary
from .assignment_authority import (
    AssignmentAuthorityState,
    AssignmentClaim,
    claim_assignment,
)
from .reviewer_contract import parse_strict_reviewer_verdict
from .cancellation_authority import (
    CancellationAuthorityState,
    cancel as cancel_authority,
    complete as complete_cancellation,
)
from .admission_wait import admit_when_free
from .chat_reply import HOST_RECORD_PREFIX, MAX_REPLY_TOKENS, MESSAGE_BYTES, budget_failure, changed_output_limit, fit_message, limit_notice, output_limit, truncated_exchange, usable_partial
from .chat_activity import activity_event, model_activity_identity, reply_reasoning
from .model_cancellation import CombinedCancellationSignal as _CombinedCancellationSignal
from .model_cancellation import HostShutdownSignal, raise_model_cancellation, model_cancellation_cause
from .contract_spine import (
    OPERATION_IDENTITY_SCHEMA_VERSION,
    RECEIPT_IDENTITY_SCHEMA_VERSION,
    OperationIdentity,
    ReceiptIdentity,
    SessionIdentity,
)
from .conversation_authority import (
    ConversationAuthorityState,
    assistant_message,
    cancel_turn,
    fail_turn,
    notification_message,
    start_session,
    user_message,
)
from .context_checkpoint import (
    CheckpointAwareContextProjector,
    ContextCheckpointStore,
    check_chat_history_capacity,
)
from .context_history_window import HistoryCheckUnfinished
from .evidence_authority import EvidenceAuthorityState, record_evidence
from .harness_artifacts import (
    ImmutableHarnessArtifact,
    ImmutableHarnessArtifactStore,
    inspect_repository,
)
from .harness_context import (
    DEFAULT_CONTEXT_MAX_BYTES, ContextCapacityError, HarnessContextProjection, recalled_user_content,
)
from .model_context_budget import context_budget_metadata, context_limits, usage_observation
from .chat_history_budget import (
    DEFAULT_READ_BYTES, MIN_HISTORY_BYTES, checkpoint_bytes, counted_instructions, history_room,
    minimum_chat_window, saved_chat_ceiling, saved_history_budget, saved_earlier_tool_results, window_message,
)
from .harness_event_store import (
    MAX_HARNESS_STREAM_DIRECTORY_PAGE,
    HarnessCommandConflictError,
    HarnessEvent,
    HarnessEventSpec,
    HarnessEventStore,
    HarnessExecutionLease,
    HarnessExecutionLeaseUnavailable,
    HarnessEventStoreError,
    HarnessStreamDescriptor,
    operation_stream_id,
    session_stream_id,
)
from .global_resource_contracts import GlobalResourceLeaseReceipt, GlobalResourceRequest
from .harness_routing import (
    MAX_ROUTED_PROMPT_BYTES, HarnessRoutingBinding,
    HarnessRoutingPolicy,
    RoutedModelPrompt,
    compose_routed_model_prompt,
    default_harness_routing_policy,
)
from .log_detail import safe_name as _safe_name
from .log_failure_note import note_failure
from .model_provider import (
    review_refusal,
    CancellationSignal,
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelRoute,
    ModelStreamEvent,
    ModelUsage,
)
from .model_tool_contracts import ModelToolCall
from .operation_authority import (
    OperationAuthorityState,
    complete as complete_operation,
    pause as pause_operation_authority,
    plan as plan_operation,
    ready as ready_operation,
    resume as resume_operation_authority,
    review as review_operation,
    run as run_operation_authority,
    stop as stop_operation,
)
from .operation_debug_log import OperationDebugLog, OperationDebugLogError, activity_detail
from .production_learning import ProductionLearningTrajectoryRecorder
from .model_request_context import bytes_for, freeze_executor_bytes_per_token, route_bytes_per_token, tokens_for
from .resource_governed_execution import HarnessResourceGovernor
from .receipt_authority import ReceiptAuthorityState, admit_receipt
from .review_authority import (
    ReviewAuthorityState,
    ReviewBinding,
    ReviewVerdict,
    record_review_verdict,
)
from .steering_authority import (
    SteeringAuthorityState,
    mark_steer_handled,
    record_review as record_steering_review,
    record_steer,
)
from .verification_authority import VerificationAuthorityState, verify_observation
from .workflow_completion_notice import WorkflowCompletionNotice, WorkflowTaskContinuation
from .production_stage_notice import ProductionStageNotice


logger = logging.getLogger(__name__)


DEFAULT_HARNESS_SYSTEM_PROMPT = (
    "You are Agent Rocko. Follow the user's objective, remain within the supplied "
    "authority, distinguish observed evidence from inference, and never claim an "
    "effect or verification that the harness did not observe."
)
MAX_HARNESS_MODEL_OUTPUT_CHARS = MESSAGE_BYTES
MAX_STEER_CHARS = 16 * 1024
# A working-history checkpoint target, not the model/request context ceiling.
# Exact required inputs may exceed it; canonical history remains archived.
CHAT_WORKING_HISTORY_TARGET_BYTES = 192 * 1024


CHAT_LEASE_WAIT_SECONDS = 30.0


# Source276: reply sizing by route, never by provider name (voodoo sweep item 1; auditor 214822).
# 4096: a route that reports no output limit keeps the reply size the chat has always asked for there; it holds a full
# answer with code and leaves a 32k route most of its room for history.
DEFAULT_REPLY_TOKENS = 4096
# Keep the established automatic answer target. Chat archives text that exceeds one transcript message.
REPLY_FIT_TOKENS = MAX_HARNESS_MODEL_OUTPUT_CHARS // 4
MAX_REQUEST_OUTPUT_TOKENS = MAX_REPLY_TOKENS  # ModelRequest's bound on max_output_tokens.


def _executor_effort(executor):
    return getattr(executor, "effort_sent", getattr(executor, "reasoning_effort", None))


def reply_token_target(executor):
    """Source276: the most a chat reply asks for on this route before room is checked: the output limit the route
    reported, else DEFAULT_REPLY_TOKENS, never past REPLY_FIT_TOKENS; plus the route's reasoning reserve where its
    thinking counts against the same limit (an HTTP connection's reasoning_output_reserve)."""
    reported = getattr(executor, "model_output_tokens", None)
    answer = reported if type(reported) is int and reported >= 1 else DEFAULT_REPLY_TOKENS  # any kept report counts
    reserve = getattr(executor, "reasoning_output_reserve", 0)
    reserve = reserve if type(reserve) is int and reserve > 0 else 0
    return min(min(answer, REPLY_FIT_TOKENS) + reserve, output_limit(executor))


def _chat_execution_lease(runtime, session):
    """A chat send gets in line for its session for a short while: work on it after a start is short (Source128).
    A holder that stays longer still refuses, by name."""
    stream = session_stream_id(session)
    deadline = time.monotonic() + CHAT_LEASE_WAIT_SECONDS
    while True:
        try:
            return runtime.store.acquire_execution_lease(stream)
        except HarnessExecutionLeaseUnavailable:
            stopping = getattr(getattr(runtime, "_shutdown_signal", None), "is_set", lambda: False)()
            if stopping or time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


def _skip_a_login_marked_out(route, cancellation=None):
    """A workload's own route whose login is marked out is not called; recovery moves the work (Source125).
    Source333a: unless the backup order's wait chose this login for this call (second review B4: kept for its agent
    and step); its call then waits on its route's line until the login is back (gateway_cli_routes), and leaves as
    a busy route at the wait's end. A call with no Stop signal never waits (the line would send it at once)."""
    from .model_route_cooling import out_note
    note = out_note(route.provider_id, route.model)
    if note is not None:
        from .backup_order import login_wait
        if cancellation is not None and login_wait(route.provider_id, route.model) is not None:
            return
        from .orchestrator_fabric import ModelRouteExecutionUnavailable
        error = ModelRouteExecutionUnavailable("route_unhealthy", note)
        error.not_sent = True
        raise error


def _mediated_provider(executor):
    from .mediated_model_tools import mediated_provider
    return mediated_provider(executor)


class ModelExecutor(Protocol):
    route: ModelRoute

    def execute(
        self,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> ModelExecutionResult: ...


def _validated_executor(value: Any, field: str) -> ModelExecutor:
    if (
        not hasattr(value, "route")
        or not isinstance(value.route, ModelRoute)
        or not callable(getattr(value, "execute", None))
    ):
        raise TypeError(f"{field} must implement the model executor protocol")
    return value


class ChatModelExecution(Protocol):
    """Optional host-composed execution path for one already-routed chat call."""

    def __call__(
        self,
        request: ModelRequest,
        binding: HarnessRoutingBinding,
        *,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> ModelExecutionResult: ...


class ChatModelAdmission(Protocol):
    """Host admission and ownership for one prepared notification execution."""

    def __call__(
        self,
        request: ModelRequest,
        binding: HarnessRoutingBinding,
        *,
        cancellation: CancellationSignal | None,
        resuming: bool,
    ) -> AbstractContextManager[ChatModelExecution]: ...


class ModelHarnessRuntimeError(RuntimeError):
    """Base error for the unified model harness runtime."""


class InferenceRequestIdentityConflict(ModelHarnessRuntimeError):
    """A direct inference request ID has already been recorded elsewhere."""


class HarnessSessionPolicyMismatch(ModelHarnessRuntimeError):
    """Persisted session instructions are incompatible with this runtime."""

    def __init__(self, policy_kind: Literal["system", "routing"]) -> None:
        if policy_kind not in ("system", "routing"):
            raise ValueError("unsupported session policy kind")
        self.policy_kind = policy_kind
        message = f"running session {policy_kind} policy does not match this runtime"
        if policy_kind == "routing":
            message += "; Update model routing"
        super().__init__(message)


class HarnessChatPolicyRejected(HarnessSessionPolicyMismatch):
    """Policy blocked a chat identity with no prior canonical turn evidence."""

    def __init__(self, policy_kind: Literal["system", "routing"]) -> None:
        super().__init__(policy_kind)
        self.code = f"{policy_kind}_policy_rejected"


class HarnessChatToolTurnLimit(ModelHarnessRuntimeError):
    """The bounded chat tool loop ended without a final answer."""

    code = "tool_turn_limit"

    def __init__(self) -> None:
        super().__init__("Tool step limit reached before a final answer. Saved evidence remains available.")


class HarnessNotificationDeferred(ModelHarnessRuntimeError):
    """A notification cannot currently enter model execution."""

    def __init__(
        self,
        reason: Literal["session_busy", "conversation_busy", "resource_capacity"],
    ) -> None:
        if type(reason) is not str or reason not in (
            "session_busy", "conversation_busy", "resource_capacity"
        ):
            raise ValueError("invalid notification deferral reason")
        super().__init__(reason)
        self.reason = reason


class ModelHarnessUnavailable(ModelHarnessRuntimeError):
    """The harness cannot accept work because its lifecycle is not running."""


class ExplicitOperationStartRequired(ModelHarnessRuntimeError):
    """A new durable operation was requested without explicit Start authority."""


class IndeterminateModelAttempt(ModelHarnessRuntimeError):
    """A restart found a model call that may have executed without a receipt."""


def _process_exit(error) -> dict | None:
    """Source338a (B7): the typed exit facts an own-tools job's error carries (cli_job_fabric.exit_facts), or None."""
    facts = getattr(error, "process_exit", None)
    if not isinstance(facts, dict) or type(facts.get("returncode")) is not int:
        return None
    return {key: facts[key] for key in ("returncode", "signal", "signal_from")
            if (type(facts.get(key)) is int or (key == "signal_from" and isinstance(facts.get(key), str)))}


def recursive_request_id(operation_id: str, workload_id: str, attempt: int) -> str:
    """The id of a step's model call: fixed by its operation, step and attempt, so it is the same after a restart."""
    return "recursive/" + hashlib.sha256(json.dumps(
        [operation_id, workload_id, attempt], separators=(',', ':')).encode("utf-8")).hexdigest()


class PausedChatPolicyChanged(IndeterminateModelAttempt):
    code = "paused_chat_policy_changed"

    def __init__(self):
        super().__init__("Agent Rocko was updated while this message was waiting. Send it again.")


class RoutingPolicyRebindBlocked(ModelHarnessRuntimeError):
    """A persisted session cannot safely cross a routing-policy boundary yet."""


class RoutingPolicyRebindConflict(ModelHarnessRuntimeError):
    """A routing-policy rebind does not match the exact persisted policy head."""


class RoutingScanYielded(RoutingPolicyRebindBlocked):
    """Source266: a background routing check stood down for a caller waiting on the same agent, which checks again."""


class HarnessChatExecutionPaused(ModelHarnessRuntimeError):
    """An ordinary chat turn durably paused for an external decision."""

    def __init__(
        self,
        pause_id: str,
        reason: str,
        details: Mapping[str, Any],
    ) -> None:
        if not isinstance(pause_id, str) or not pause_id:
            raise ValueError("pause_id must be nonempty text")
        if not isinstance(reason, str) or not reason:
            raise ValueError("pause reason must be nonempty text")
        if not isinstance(details, Mapping):
            raise TypeError("pause details must be an object")
        normalized = dict(details)
        encoded = json.dumps(
            normalized,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded) > 64 * 1024:
            raise ValueError("pause details exceed their byte limit")
        super().__init__(reason)
        self.pause_id = pause_id
        self.reason = reason
        self.details = normalized


class HarnessOperationPaused(ModelHarnessRuntimeError):
    """A durable operation reached a durable paused state."""


class HarnessOperationCancelled(ModelHarnessRuntimeError):
    """A durable operation reached a durable cancelled/stopped state."""


@dataclass(frozen=True)
class PreparedChatContext:
    system_context: str
    tail: str
    companion: Mapping[str, Any] | None


@dataclass(frozen=True)
class HarnessChatOutcome:
    """Turn result; completed replay has no newly projected inference context."""

    session_id: str
    request_id: str
    status: str
    result: ModelExecutionResult
    context: HarnessContextProjection
    replayed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "request_id": self.request_id,
            "status": self.status,
            "result": self.result.as_dict(),
            "context": self.context.as_dict(),
            "replayed": self.replayed,
        }


@dataclass(frozen=True)
class HarnessInferenceOutcome:
    session_id: str
    request_id: str
    status: str
    result: ModelExecutionResult
    replayed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "request_id": self.request_id,
            "status": self.status,
            "result": self.result.as_dict(),
            "replayed": self.replayed,
        }


@dataclass(frozen=True)
class HarnessOperationOutcome:
    session_id: str
    operation_id: str
    request_id: str
    status: str
    artifact: ImmutableHarnessArtifact
    verification_receipt: ReceiptIdentity
    review: ReviewVerdict
    result: ModelExecutionResult
    replayed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "operation_id": self.operation_id,
            "request_id": self.request_id,
            "status": self.status,
            "artifact": self.artifact.as_dict(),
            "verification_receipt": self.verification_receipt.as_dict(),
            "review": self.review.as_dict(),
            "result": self.result.as_dict(),
            "replayed": self.replayed,
        }


class _OperationControl:
    def __init__(self, lease: HarnessExecutionLease) -> None:
        self.lease = lease
        self.signal = threading.Event()
        self._lock = threading.Lock()
        self._reason: str | None = None

        self._closed = False

    def request(self, reason: str) -> bool:
        with self._lock:
            if self._closed:
                return False
            priority = {None: 0, "steer": 1, "pause": 2, "cancel": 3}
            if priority[reason] >= priority[self._reason]:
                self._reason = reason
            self.signal.set()
            return True

    def commit_request(self, reason: str, commit: Callable[[], None]) -> bool:
        """Commit durable control intent before making cancellation observable."""

        with self._lock:
            if self._closed:
                return False
            commit()
            priority = {None: 0, "steer": 1, "pause": 2, "cancel": 3}
            if priority[reason] >= priority[self._reason]:
                self._reason = reason
            self.signal.set()
            return True

    def mark_terminal(self) -> bool:
        with self._lock:
            if self._reason is not None:
                return False
            self._closed = True
            return True

    @property
    def reason(self) -> str | None:
        with self._lock:
            return self._reason

    def reset_after_steer(self) -> None:
        """Reuse the registered control after a handled steering interrupt."""

        with self._lock:
            if self._reason != "steer":
                raise ModelHarnessRuntimeError(
                    "only a steering interrupt can reset an active operation control"
                )
            self._reason = None
            self.signal.clear()


def _hash_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:32]}"


def _cause_fact(exc: BaseException) -> dict[str, Any]:
    """Source344a: one typed fact for model.execution.failed, the class name of the exception a
    ModelHarnessRuntimeError wraps (its __cause__), so the row says what failed underneath. Kept whole when it
    passes the log's safe-name rule, else withheld and named in `withheld`; nothing when there is no cause. Never
    the exception's text, a traceback or a path. It cannot fail or change the failure: any error gives nothing."""
    try:
        cause = exc.__cause__ if isinstance(exc, ModelHarnessRuntimeError) else None
        if cause is None:
            return {}
        name = _safe_name(type(cause).__name__)
        return {"cause_type": name} if name is not None else {"withheld": ["cause_type"]}
    except Exception:
        return {}


# The closed reason a failed chat records for a context refusal, by the words its origin raises it with.
_CONTEXT_FAILURE_REASONS = {
    "latest exact reader response and required instructions, calls and receipts exceed context capacity": "protected_reader_capacity",
    "required instructions, calls, receipts and minimum exact reader pages exceed context capacity": "minimum_reader_capacity",
    "required instructions, exact tool calls and receipts exceed context capacity": "required_exchange_capacity",
    "required context overhead exhausts this route": "required_overhead_capacity",
    "required discovery or promoted tool schemas exceed the context budget": "required_schema_capacity",
    "model messages and final-answer reserve exhaust the declared context": "message_reply_capacity",
    "exact provider request exceeds the encoded request bound": "encoded_request_capacity",
    "Measured prompt leaves insufficient reply capacity": "measured_reply_capacity",
    "exact request, required schemas and answer reserve exceed context capacity": "request_reply_capacity",
    "exact final answer request and reserve exceed context capacity": "final_request_reply_capacity",
    "This route cannot fit required instructions, tools and answer reserve; choose a larger loaded context or a narrower role.": "required_route_capacity",
    "Request, tool schemas and answer reserve exceed this route's estimated context budget": "estimated_request_capacity",
    "The routed instructions and tool reservation leave less than 1,024 bytes for chat history.": "history_window_capacity",
    "Saved reply allowance exceeds the current model output limit.": "saved_reply_allowance_capacity",
}


# ctxfit1/ctxfit2's own refusal sentences (mediated_model_tools.py _refuse_at_send and _refuse_local_window, the three
# `raise ModelProviderError("context_budget_exhausted", f"{error} ...") from error`), word for word after the inner
# refusal's text and a space, to the end of the text. The pattern follows those three f-strings: a change there needs
# it changed too (test_ctx1_wrapped_capacity_reason checks they still match). Numbers are digits, or none where a test
# rebuilds the sentence without its values (test_chat_capacity_origin_coverage).
_LOCAL_WINDOW_REFUSAL = re.compile(
    r" (?:After \d* turns: this model's window is \d* tokens per sequence; the request as sent needs about \d*, of "
    r"which \d* are its reply reserve\. Use a route with a larger window or fewer sequences, or split the task\."
    r"|After \d* turns: this model's window is \d* tokens per sequence; the next turn needs about \d*, of which the "
    r"step's history needs about \d* even archived\. Use a route with a larger window or fewer sequences, or split "
    r"the task\."
    r"|Before the first model call: this model's window is \d* tokens per sequence; this step needs about \d*\. "
    r"Use a route with a larger window or fewer sequences\.)\Z")


def _chat_failure_details(error, event_type: str) -> Mapping:
    """chat1 (C2): a chat failure row's own details: the error's own code token, if it has one (its class stays its
    class), passed on when the error carries the mark of the same failure (failure_mark). M3: an error of the
    provider's class whose code the standard gives no kind is declared kind provider; other classes read as the
    standard reads them. Never raises."""
    # chat1 (M6): no error instance on the chat path outlives its turn (none is kept and raised again; read 11-21).
    try:
        code = getattr(error, "code", None)
        details = {"error_code": code} if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_.:-]{0,127}", code) else {}
        from .failure_mark import passing_on
        marked = passing_on(error, event_type=event_type, outcome="failed", details=details)
        if not details or marked.get("failure_passed_on") is True or not isinstance(error, ModelProviderError):
            return marked
        from .log_failure import failure_fields, failure_of
        block = failure_of({"event_type": event_type, "outcome": "failed", "details": details})
        if block is not None and block.get("kind") == "unknown":
            return {**details, **failure_fields(kind="provider", code=code)}
        return marked
    except Exception:
        return {}


def _chat_failure_written(error, event_type: str, record) -> None:
    """chat1 (C2): after a MAIN-log row's write returned (M1: only a row the failure reader searches marks): the error
    carries this row's counted failure (failure_mark.written reads the row as written). Never raises."""
    try:
        from .failure_mark import written
        if isinstance(record, Mapping):
            written(error, event_type=event_type, outcome=record.get("outcome"), details=record.get("details"))
    except Exception:
        pass


def _context_failure_reason(exc: BaseException) -> str:
    """The closed reason for a context_budget_exhausted refusal; never its text. ctx1: a refusal that wraps another
    (ctxfit1/ctxfit2's local-window sentence after the inner refusal's, raised `from` it) records the inner one's
    reason: every error of the explicit cause chain is read the same way, the first known reason wins. When none is
    known, AR's own local-window sentence (_LOCAL_WINDOW_REFUSAL) names its own reason. Like _cause_fact it runs while
    the failure rows are built, so it cannot fail them: any fault gives "unspecified"."""
    try:
        error, seen = exc, set()
        while error is not None and id(error) not in seen and len(seen) < 8:
            seen.add(id(error))
            text = str(error)
            reason = _CONTEXT_FAILURE_REASONS.get(text.partition(" Budget: ")[0])
            if reason is None and text.startswith("required tool schemas could not be advertised within context: "):
                reason = "required_schema_capacity"
            if reason is None and text.startswith(  # Source212: Source154's refusal.
                    "The provider refused the prompt as longer than this model's context window"):
                reason = "provider_context_window"
            if reason is not None:
                return reason
            error = error.__cause__
        return "local_window_capacity" if _LOCAL_WINDOW_REFUSAL.search(str(exc)) else "unspecified"
    except Exception:
        return "unspecified"


def _stop_accepted(stopped: Callable[[], bool]) -> bool:
    try:
        return stopped() is True
    except Exception:
        return False


def _failure_payload(exc: BaseException) -> dict[str, Any]:
    """The model.execution.failed payload, the same for a started turn and a model backup that failed before its start
    (B1: there no model.execution.started precedes it, which is how every reader tells it never started)."""
    return {
        "error_type": type(exc).__name__,
        "error_code": getattr(exc, "code", "runtime_error"),
        **_cause_fact(exc),
        **({"chat_window_message": exc.chat_window_message} if getattr(exc, "chat_window_message", None) else {}),
        **({"output_limit_message": exc.chat_budget_message} if getattr(exc, "chat_budget_message", None) else {}),
        **({"status_code": exc.status_code}
           if isinstance(exc, ModelProviderError)
           and type(exc.status_code) is int
           and 100 <= exc.status_code <= 599 else {}),
        **({"context_failure_reason": _context_failure_reason(exc)}
           if isinstance(exc, ModelProviderError) and exc.code == "context_budget_exhausted" else {}),
    }


def _accepted(value: Any, label: str) -> Any:
    state, rejection = value
    if rejection is not None or state is None:
        issues = getattr(rejection, "issues", ("transition rejected",))
        raise ModelHarnessRuntimeError(f"{label}: {'; '.join(map(str, issues))}")
    return state


def _bounded_output(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ModelHarnessRuntimeError("model output must be nonempty text")
    if len(value.encode("utf-8")) > MAX_HARNESS_MODEL_OUTPUT_CHARS:
        raise ModelHarnessRuntimeError(
            "model output exceeds the canonical H1 transcript byte limit"
        )
    return value


def _bounded_inference_output(result: ModelExecutionResult, request: ModelRequest) -> str:
    # A tool-call-only reply carries empty content with non-empty tool_calls.
    # Accept it when the request authorized tools; otherwise the empty text is
    # still a failure. Non-empty content always passes through _bounded_output
    # so the byte limit is enforced whenever there is text to bound.
    if result.content == "" and result.tool_calls and request.tools:
        return result.content
    return _bounded_output(result.content)


def _validated_model_result(
    value: Any,
    *,
    expected_request_id: str,
) -> ModelExecutionResult:
    if not isinstance(value, ModelExecutionResult):
        raise ModelHarnessRuntimeError(
            "model executor must return a ModelExecutionResult"
        )
    if value.request_id != expected_request_id:
        raise ModelHarnessRuntimeError(
            "model execution result request_id does not match its request"
        )
    return value


def _repository_fingerprint(path: Path) -> str:
    canonical = path.as_posix()
    if os.name == "nt":
        canonical = canonical.casefold()
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _completed_chat_result(completed):
    value = completed["result"]
    if "chat_limit_tokens" not in completed:
        return _model_result(value)
    tokens = completed["chat_limit_tokens"]
    result = ModelExecutionResult.from_dict(value)
    if (type(tokens) is not int or not 1 <= tokens <= MAX_REPLY_TOKENS or result.finish_reason != "length"
            or result.tool_calls or not result.content.endswith(limit_notice(tokens))):
        raise ModelHarnessRuntimeError("saved partial chat answer differs from its output-limit receipt")
    return replace(result, chat_limit_tokens=tokens)


def _model_result(value: Mapping[str, Any]) -> ModelExecutionResult:
    # This reader is used only for durable completed results. Historical
    # receipts remain immutable, but truncation cannot become success on replay.
    if value.get("finish_reason") == "length":
        raise ModelProviderError(
            "output_budget_exhausted",
            "The model reached its output token limit before completing its response.",
        )
    usage_value = value.get("usage")
    usage = None if usage_value is None else ModelUsage(**dict(usage_value))
    tool_calls_value = value.get("tool_calls", ())
    if not isinstance(tool_calls_value, Sequence) or isinstance(
        tool_calls_value, (str, bytes, bytearray)
    ):
        raise ModelHarnessRuntimeError("stored model tool_calls must be an array")
    tool_calls = tuple(
        item if isinstance(item, ModelToolCall) else ModelToolCall(**dict(item))
        for item in tool_calls_value
    )
    return ModelExecutionResult(
        schema_version=value["schema_version"],
        request_id=value["request_id"],
        provider_id=value["provider_id"],
        endpoint_origin=value["endpoint_origin"],
        requested_model=value["requested_model"],
        observed_model=value.get("observed_model"),
        privacy=value["privacy"],
        content=value["content"],
        finish_reason=value.get("finish_reason"),
        usage=usage,
        started_at_ns=value["started_at_ns"],
        completed_at_ns=value["completed_at_ns"],
        latency_ms=value["latency_ms"],
        time_to_first_token_ms=value.get("time_to_first_token_ms"),
        stream_event_count=value["stream_event_count"],
        response_sha256=value["response_sha256"],
        process_cpu_ms=value.get("process_cpu_ms"),
        process_peak_rss_bytes=value.get("process_peak_rss_bytes"),
        request_bytes=value.get("request_bytes"),
        response_bytes=value.get("response_bytes"),
        tool_calls=tool_calls,
    )


def _artifact(value: Mapping[str, Any]) -> ImmutableHarnessArtifact:
    return ImmutableHarnessArtifact(
        artifact_id=value["artifact_id"],
        sha256=value["sha256"],
        size_bytes=value["size_bytes"],
        media_type=value["media_type"],
        relative_path=value["relative_path"],
    )


def _usage_events(result):
    observation = usage_observation(result)
    return () if observation is None else (HarnessEventSpec('model.usage.observed', observation),)


def _latest_payload(
    events: Sequence[HarnessEvent], event_type: str
) -> Mapping[str, Any] | None:
    return next(
        (event.payload for event in reversed(events) if event.event_type == event_type),
        None,
    )


def _latest_state(
    events: Sequence[HarnessEvent], field: str
) -> Mapping[str, Any] | None:
    return next(
        (
            event.payload[field]
            for event in reversed(events)
            if isinstance(event.payload.get(field), Mapping)
        ),
        None,
    )


def _validate_policy_sha256(value: Any, field: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ValueError(f"{field} must be a lowercase sha256 digest")
    return value


def _validate_command_id(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 128
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-"
            for character in value
        )
    ):
        raise ValueError("command_id must be a bounded opaque identifier")
    return value


# Source266: every event type the fold below reads, and no other. A routing status or rebind reads only these (and the
# policies) from a session, never its whole history. A start type left out would let a rebind run during live work and
# a terminal type left out would leave a blocker forever, so a test compares this set with the fold.
ROUTING_BLOCKER_EVENT_TYPES = frozenset({
    "model.execution.started", "model.execution.paused", "model.execution.completed", "model.execution.failed",
    "model.execution.cancelled", "model.inference.started", "model.inference.completed", "model.inference.failed",
    "model.inference.cancelled", "model.worker.started", "model.reviewer.started", "model.worker.completed",
    "model.worker.failed", "model.worker.interrupted", "model.worker.superseded", "model.reviewer.completed",
    "model.reviewer.failed", "model.reviewer.interrupted", "model.reviewer.superseded", "recursive.model.started",
    "recursive.model.completed", "recursive.model.failed", "operation.paused", "operation.resumed",
    "operation.cancelled", "operation.completed",
})
MAX_ROUTING_BLOCKER_MEMO = 32_768  # Source214: streams whose blockers are kept per head; about 6 MB at most.
MAX_ROUTING_STATUS_CACHE = 256
_UNSET_SCAN_REVISION = object()


class _RoutingStatusFingerprintChanged(Exception):
    """Internal signal that history moved while a singleflight status scan was running."""


@dataclass(frozen=True)
class _RoutingStatusCacheEntry:
    revision: Any
    session_sequence: int
    session_head_hash: str | None
    ops_digest: str | None
    policy_sha256: str
    system_prompt_sha256: str
    rebind_required: bool
    operation_streams: int
    payload: Mapping[str, Any]


class _RoutingStatusFlight:
    """In-flight singleflight coordinator for one stale/blocked routing status computation."""

    def __init__(self, *, stream_id: str) -> None:
        self.stream_id = stream_id
        self.done = threading.Event()
        self.result: dict[str, Any] | None = None
        self.operation_streams: int = 0
        self.error: BaseException | None = None


def _routing_policy_rebind_blockers(
    events: Sequence[HarnessEvent],
) -> tuple[dict[str, Any], ...]:
    """Return exact unfinished attempts in one stream that make rebind unsafe."""

    states: dict[tuple[str, str], str] = {}
    stream_id = events[0].stream_id if events else "unknown"
    stream_kind = events[0].stream_kind if events else "unknown"
    operation_id = events[0].operation_id if events else None

    def attempt_correlation(event: HarnessEvent) -> str:
        attempt = event.payload.get("attempt")
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
            return event.correlation_id
        return f"{event.correlation_id}/attempt-{attempt}"

    for event in events:
        if event.event_type == "model.execution.started":
            states[("chat", event.correlation_id)] = "indeterminate"
        elif event.event_type == "model.execution.paused":
            states[("chat", event.correlation_id)] = "paused"
        elif event.event_type in {
            "model.execution.completed",
            "model.execution.failed",
            "model.execution.cancelled",
        }:
            states.pop(("chat", event.correlation_id), None)
        elif event.event_type == "model.inference.started":
            states[("inference", event.correlation_id)] = "indeterminate"
        elif event.event_type in {
            "model.inference.completed",
            "model.inference.failed",
            "model.inference.cancelled",
        }:
            states.pop(("inference", event.correlation_id), None)
        elif event.event_type in {
            "model.worker.started",
            "model.reviewer.started",
        }:
            attempt_kind = event.event_type.split(".")[1]
            states[(attempt_kind, attempt_correlation(event))] = "indeterminate"
        elif event.event_type in {
            "model.worker.completed",
            "model.worker.failed",
            "model.worker.interrupted",
            "model.worker.superseded",
            "model.reviewer.completed",
            "model.reviewer.failed",
            "model.reviewer.interrupted",
            "model.reviewer.superseded",
        }:
            attempt_kind = event.event_type.split(".")[1]
            states.pop((attempt_kind, attempt_correlation(event)), None)
        elif event.event_type == "recursive.model.started":
            states[("recursive", event.correlation_id)] = "indeterminate"
        elif event.event_type in {
            "recursive.model.completed",
            "recursive.model.failed",
        }:
            states.pop(("recursive", event.correlation_id), None)
        elif event.event_type == "operation.paused":
            states[("operation", operation_id or event.correlation_id)] = "paused"
        elif event.event_type in {
            "operation.resumed",
            "operation.cancelled",
            "operation.completed",
        }:
            states.pop(("operation", operation_id or event.correlation_id), None)
    return tuple(
        {
            "stream_id": stream_id,
            "stream_kind": stream_kind,
            "operation_id": operation_id,
            "attempt_kind": attempt_kind,
            "correlation_id": correlation_id,
            "state": state,
        }
        for (attempt_kind, correlation_id), state in sorted(states.items())
    )


MAX_CONTEXT_RECEIPT_IDS = 256  # Source251: ids a receipt lists per list; the count and hash stand for the rest.


def _ids_sha256(ids: Sequence[str]) -> str:
    return hashlib.sha256(json.dumps(list(ids), ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _context_receipt(context: HarnessContextProjection) -> dict[str, Any]:
    """Return the bounded canonical receipt for a potentially large projection.

    Source251: a new chat on a long conversation omits thousands of events, and listing them all passed the event
    limit. The selected list keeps its newest MAX_CONTEXT_RECEIPT_IDS ids; the full count and a hash of the full list
    stay. Source270: the omitted ids are not listed at all (about 10.5 KB on every stored turn, read by nothing); the
    loss receipt keeps its reason, omitted_sha256 (the hash of the full list) and omitted_count.
    """
    selected = list(context.selected_event_ids)
    loss = None
    if context.loss_receipt is not None:
        loss = context.loss_receipt.compact()  # Source272 (was Source270's filter): count, hash, reason; no ids.
    return {
        "selected_event_ids": selected[-MAX_CONTEXT_RECEIPT_IDS:],
        "selected_event_count": len(selected),
        "selected_event_ids_sha256": _ids_sha256(selected),
        "source_heads": dict(context.source_heads),
        "projected_bytes": context.projected_bytes,
        "loss_receipt": loss,
    }


def _saved_reply_context(prior: Sequence[HarnessEvent]) -> HarnessContextProjection:
    """Describe a replay with no inference input and its durable receipt head.

    This is not a projection of conversation history: no model will consume it.
    Do not checkpoint, summarize or fit later messages just to return a reply.
    """
    return HarnessContextProjection(
        messages=(), selected_event_ids=(),
        source_heads={prior[-1].stream_id: prior[-1].event_hash},
        projected_bytes=0,
    )


QUOTE_MEMORY_AFTER_REPLY_ENV = "AR_HARNESS_QUOTE_MEMORY_AFTER_REPLY"  # Source208: a user setting, on by default.


class _DeferredQuoteMemory:
    """Source208 (auditor 212151 F4): optional quote memory never runs in front of a reply.

    A checkpoint that loses history commits with the parent's verified quotes (or the plain notice) and queues its
    summary here. The turn runs the summary after its reply is saved, while it still holds the session, and commits
    the same selection with the verified quotes as that checkpoint's child. The next turn restores it as usual."""

    def __init__(self):
        self.job = None

    def queue(self, commit, ordered, parent, budget):
        self.job = (commit, ordered, parent, budget)


class ModelHarnessRuntime:
    """One event, context, model, evidence, review, and recovery spine."""

    def __init__(
        self,
        store: HarnessEventStore,
        worker: ModelExecutor | None,
        *,
        reviewer: ModelExecutor | None = None,
        artifact_root: str | Path | None = None,
        debug_log: OperationDebugLog | None = None,
        system_prompt: str = DEFAULT_HARNESS_SYSTEM_PROMPT,
        routing_policy: HarnessRoutingPolicy | None = None,
        resource_governor: HarnessResourceGovernor | None = None,
        model_observation_sink: Callable[[Mapping[str, Any]], None] | None = None,
        context_observation_sink: Callable[[Mapping[str, Any]], None] | None = None,
        context_projector: Callable[
            [Sequence[HarnessEvent]], HarnessContextProjection
        ]
        | None = None,
        learning_recorder: ProductionLearningTrajectoryRecorder | None = None,
        model_temperature: float = 0.2,
        chat_max_output_tokens: int | None = None,
    ) -> None:
        if not isinstance(store, HarnessEventStore):
            raise TypeError("store must be a HarnessEventStore")
        if worker is not None and (not hasattr(worker, "route") or not callable(
            getattr(worker, "execute", None)
        )):
            raise TypeError("worker must implement the model executor protocol")
        if reviewer is not None:
            if worker is None:
                raise ValueError("a default reviewer requires a default worker")
            if not hasattr(reviewer, "route") or not callable(getattr(reviewer, "execute", None)):
                raise TypeError("reviewer must implement the model executor protocol")
            worker_identity = worker.route.review_identity
            reviewer_identity = reviewer.route.review_identity
            if reason := review_refusal(worker_identity, reviewer_identity):
                raise ValueError("worker and reviewer must use independently identified routes. " + reason)
        if not isinstance(system_prompt, str) or not system_prompt:
            raise ValueError("system_prompt must be nonempty text")
        if routing_policy is None:
            routing_policy = default_harness_routing_policy()
        if not isinstance(routing_policy, HarnessRoutingPolicy):
            raise TypeError("routing_policy must be a HarnessRoutingPolicy")
        if resource_governor is not None and not isinstance(
            resource_governor, HarnessResourceGovernor
        ):
            raise TypeError("resource_governor must be a HarnessResourceGovernor")
        if model_observation_sink is not None and not callable(model_observation_sink):
            raise TypeError("model_observation_sink must be callable or null")
        if context_observation_sink is not None and not callable(
            context_observation_sink
        ):
            raise TypeError("context_observation_sink must be callable or null")
        if context_projector is not None and not callable(context_projector):
            raise TypeError("context_projector must be callable or null")
        if learning_recorder is not None and not isinstance(
            learning_recorder, ProductionLearningTrajectoryRecorder
        ):
            raise TypeError(
                "learning_recorder must be a ProductionLearningTrajectoryRecorder or null"
            )
        self.store = store
        if (type(model_temperature) not in (int, float)
                or not 0 <= model_temperature <= 2):
            raise ValueError("model_temperature must be between 0 and 2")
        self.model_temperature = float(model_temperature)
        if chat_max_output_tokens is not None and (type(chat_max_output_tokens) is not int
                or not 1 <= chat_max_output_tokens <= 32768):
            raise ValueError("chat_max_output_tokens must be null or between 1 and 32768")
        self.chat_max_output_tokens = chat_max_output_tokens
        self.primary_changes = PrimaryChanges()
        self.worker = worker
        self.reviewer = reviewer
        root = store.database_path.parent
        self.artifacts = ImmutableHarnessArtifactStore(
            artifact_root or root / "harness-artifacts"
        )
        self.context_checkpoint_store = ContextCheckpointStore(
            self.store,
            self.artifacts,
        )
        self._adaptive_history = context_projector is None
        if context_projector is None:
            context_projector = CheckpointAwareContextProjector(
                self.context_checkpoint_store,
                max_bytes=DEFAULT_CONTEXT_MAX_BYTES,
            )
        self.debug_log = debug_log or OperationDebugLog(root / "logs")
        # Source214: each stream's routing blockers, keyed by (head, revision) they were verified at.
        self._routing_blocker_memo: OrderedDict[str, tuple] = OrderedDict()
        self._routing_blocker_memo_revision: Any = None
        self._routing_blocker_lock = threading.Lock()
        self._routing_scan_revision = threading.local()
        # Source261: one blocker scan per session at a time; a second caller waits and reads the warm memo.
        self._routing_scan_locks: dict[str, threading.Lock] = {}
        # Thread-safe singleflight + immutable-revision cache for session_routing_policy_status.
        self._routing_status_lock = threading.Lock()
        self._routing_status_cache: OrderedDict[str, _RoutingStatusCacheEntry] = OrderedDict()
        self._routing_status_flights: dict[tuple[Any, ...], _RoutingStatusFlight] = {}
        self.system_prompt = system_prompt
        self.routing_policy = routing_policy
        self.resource_governor = resource_governor
        self.model_observation_sink = model_observation_sink
        self.context_observation_sink = context_observation_sink
        self.context_projector = context_projector
        self.learning_recorder = learning_recorder
        self._controls: dict[str, _OperationControl] = {}
        self._controls_lock = threading.Lock()
        # The fixed harness routes have no private worker manager from which to
        # read occupancy.  Count active calls at the one execution owner
        # instead of inspecting semaphores or inferring activity from H2
        # leases. Keep the calling thread private so a waiter can suspend only its own activity.
        self._route_activity: dict[tuple[str, str, str], list] = {}
        self._route_queued: dict[tuple[str, str, str], int] = {}
        self._route_activity_lock = threading.Lock()
        self._shutdown_signal = HostShutdownSignal()
        from .optional_summary_retry import OptionalSummaryRetry
        self._summary_retry = OptionalSummaryRetry()
        self._quote_memory_jobs = {}  # Source208: session_id -> (this turn's queue, its summarizer).

    @staticmethod
    def _route_activity_key(route: ModelRoute) -> tuple[str, str, str]:
        if not isinstance(route, ModelRoute):
            raise TypeError("route must be a ModelRoute")
        return (route.provider_id, route.endpoint_origin, route.model)

    def _begin_route_activity(self, route, *, executor=None, owner="harness", purpose="model request"):
        key = self._route_activity_key(route)
        ref = getattr(executor, "activity_route_ref", None)
        if ref is None:
            reviewer = self.reviewer
            is_review = (getattr(executor, "harness_profile", None) == "reviewer"
                         or (reviewer is not None and (executor is reviewer or
                             (reviewer.route == route and getattr(self.worker, "route", None) != route))))
            ref = "model-route:reviewer" if is_review else "model-route:worker"
        call = {"route_ref": ref, "owner": owner, "purpose": purpose, "model": route.model}
        with self._route_activity_lock:
            self._route_activity.setdefault(key, []).append((threading.get_ident(), call))

    def _take_current_call(self, key):
        calls = self._route_activity.get(key, [])
        for index in reversed(range(len(calls))):
            if calls[index][0] == threading.get_ident():
                call = calls.pop(index)
                if not calls:
                    del self._route_activity[key]
                return call
        return None

    def _end_route_activity(self, route: ModelRoute) -> None:
        with self._route_activity_lock:
            if self._take_current_call(self._route_activity_key(route)) is None:
                raise ModelHarnessRuntimeError("fixed route activity accounting is unbalanced")

    @contextmanager
    def _route_waiting(self, route: ModelRoute) -> Iterator[None]:
        """A call waiting for capacity is queued, not running."""

        key = self._route_activity_key(route)
        with self._route_activity_lock:
            call = self._take_current_call(key)
            self._route_queued[key] = self._route_queued.get(key, 0) + 1
        try:
            yield
        finally:
            with self._route_activity_lock:
                if call is not None:
                    self._route_activity.setdefault(key, []).append(call)
                queued = self._route_queued[key] - 1
                if queued:
                    self._route_queued[key] = queued
                else:
                    del self._route_queued[key]

    def capacity_wait(
        self,
        route: ModelRoute,
        *,
        cancellation: CancellationSignal | None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None,
    ) -> Callable[..., Any]:
        """How a chat turn waits for broker capacity at either admission gate."""

        return partial(admit_when_free, cancellation=cancellation, on_stream_event=on_stream_event,
                       while_waiting=partial(self._route_waiting, route))

    def route_activity(self, route: ModelRoute) -> Mapping[str, Any]:
        """Return endpoint-free live occupancy owned by this runtime."""

        key = self._route_activity_key(route)
        with self._route_activity_lock:
            calls = [dict(call) for _, call in self._route_activity.get(key, ())]
            queued = self._route_queued.get(key, 0)
        return {
            "active_invocation_count": len(calls),
            "active_calls": calls,
            "queueing_enabled": True,
            "queued_invocation_count": queued,
            "accepting": not self._shutdown_signal.is_set(),
        }

    def _execute_model(
        self,
        executor: ModelExecutor,
        request: ModelRequest,
        *,
        phase: str,
        operation_id: str,
        workload_id: str,
        stream_id: str,
        stream_kind: str,
        session: SessionIdentity,
        canonical_operation_id: str | None,
        correlation_id: str,
        cancellation: CancellationSignal | None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        wait_for_capacity: bool = False,
        chat_exchange: bool = False,
    ) -> ModelExecutionResult:
        route = executor.route
        self._begin_route_activity(route, executor=executor, owner=session.session_id.removeprefix("capsule-"),
                                   purpose="chat reply" if phase == "chat" else phase)
        try:
            if phase == "chat" and on_stream_event is not None:
                on_stream_event(
                    activity_event(
                        activity_id="chat-model",
                        kind="model",
                        status="running",
                        label="Requesting model",
                        details={
                            "requested_model": route.model,
                            **model_activity_identity(executor, request=request),
                        },
                    )
                )
            if self.resource_governor is None:
                result = executor.execute(
                    request,
                    cancellation=cancellation,
                    on_stream_event=on_stream_event,
                )
            else:

                def record_resource_lease(receipt: GlobalResourceLeaseReceipt) -> None:
                    try:
                        self._append(
                            command_name=(
                                f"model.resource-admit.{phase}.{receipt.fencing_token}"
                            ),
                            command={
                                "model_request_id": request.request_id,
                                "resource_request_sha256": receipt.request_sha256,
                                "fencing_token": receipt.fencing_token,
                            },
                            stream_id=stream_id,
                            stream_kind=stream_kind,
                            session=session,
                            operation_id=canonical_operation_id,
                            correlation_id=correlation_id,
                            events=(
                                HarnessEventSpec(
                                    "model.execution.resource-admitted",
                                    {
                                        "phase": phase,
                                        "model_request_id": request.request_id,
                                        "resource_lease": receipt.as_dict(),
                                    },
                                ),
                            ),
                        )
                    except (HarnessEventStoreError, OperationDebugLogError) as error:
                        raise ModelHarnessRuntimeError(
                            "resource lease could not be bound to the canonical harness stream"
                        ) from error

                result = self.resource_governor.execute(
                    executor,
                    request,
                    phase=phase,
                    operation_id=operation_id,
                    workload_id=workload_id,
                    cancellation=cancellation,
                    on_stream_event=on_stream_event,
                    on_resource_lease=record_resource_lease,
                    capacity_wait=(self.capacity_wait(route, cancellation=cancellation,
                                                      on_stream_event=on_stream_event)
                                   if wait_for_capacity else None),
                )
        except ModelExecutionCancelled:
            if (cancellation is not None and cancellation.is_set()
                    and getattr(cancellation, "reason", None) == "workflow_deadline"):
                raise_model_cancellation(cancellation)
            raise
        finally:
            self._end_route_activity(route)
        result = _validated_model_result(
            result,
            expected_request_id=request.request_id,
        )
        self._observe_model_execution(
            result,
            session=session,
            canonical_operation_id=canonical_operation_id,
            phase=phase,
            workload_id=workload_id,
        )
        reply_budget = self._observe_reply_budget(request, result, session=session,
            canonical_operation_id=canonical_operation_id, phase=phase, workload_id=workload_id)
        if not chat_exchange:
            self._reject_truncated_result(
                result, phase=phase, workload_id=workload_id, stream_id=stream_id,
                stream_kind=stream_kind, session=session,
                operation_id=canonical_operation_id, correlation_id=correlation_id,
            )
        if phase == "chat" and on_stream_event is not None:
            on_stream_event(
                activity_event(
                    activity_id="chat-model",
                    kind="model",
                    status="completed",
                    label=("Model response received" if reply_budget is None else
                        f"Model response received · {reply_budget['reported_completion_tokens']} / "
                        f"{reply_budget['requested_output_tokens']} reported reply tokens / requested target; "
                        "reasoning may be included"),
                    elapsed_ms=result.latency_ms,
                    details={
                        "requested_model": route.model,
                        **model_activity_identity(executor, observed_model=result.observed_model,
                                                  observed_provider=result.provider_id,
                                                  wire_effort=result.wire_reasoning_effort),
                        **({"reply_budget": reply_budget} if reply_budget is not None else {}),
                    },
                )
            )
        return result

    def _observe_reply_budget(self, request, result, *, session, canonical_operation_id, phase, workload_id):
        from .model_reply_budget import reply_budget_warning
        reply_budget = reply_budget_warning(request, result)
        if reply_budget is not None:
            try:
                self.debug_log.emit(
                    level="WARNING", event_type="harness.model.reply_budget.near_limit",
                    component="harness.runtime",
                    message="Model response used most of its requested reply budget or was truncated. "
                        "Reasoning may consume the allowance; future steps and repairs need headroom. "
                        "Saved request limits are unchanged.",
                    correlation={"session_id": session.session_id,
                                 "operation_id": canonical_operation_id,
                                 "request_id": request.request_id},
                    details={**reply_budget, "phase": phase, "workload_id": workload_id},
                    outcome="advisory", durable=True,
                )
            except Exception as error:
                logger.warning("Reply-budget diagnostic could not be saved: %s", type(error).__name__)
        return reply_budget

    def _reject_truncated_result(
        self,
        result: ModelExecutionResult,
        *,
        phase: str,
        workload_id: str,
        stream_id: str,
        stream_kind: str,
        session: SessionIdentity,
        operation_id: str | None,
        correlation_id: str,
        record_only: bool = False,
    ) -> None:
        """Retain exact partial evidence before refusing completion or review."""
        if result.finish_reason != "length":
            return
        evidence = json.dumps(result.as_dict(), ensure_ascii=False, allow_nan=False,
                              sort_keys=True, separators=(",", ":")).encode("utf-8")
        from .harness_artifacts import MAX_HARNESS_ARTIFACT_BYTES
        artifact = self.artifacts.put_bytes(evidence, media_type=(
            "application/vnd.agent-rocko.large-chat-result+json" if record_only
            and len(evidence) > MAX_HARNESS_ARTIFACT_BYTES else "application/json"))
        self._append(
            command_name=f"model.output-exhausted.{result.request_id}",
            command={"model_request_id": result.request_id,
                     "result_sha256": artifact.sha256},
            stream_id=stream_id, stream_kind=stream_kind, session=session,
            operation_id=operation_id, correlation_id=correlation_id,
            events=(HarnessEventSpec("model.execution.output-exhausted", {
                "model_request_id": result.request_id, "phase": phase,
                "workload_id": workload_id, "result_artifact": artifact.as_dict(),
                "error_code": "output_budget_exhausted",
                **({"wire_reasoning_effort": result.wire_reasoning_effort} if result.wire_reasoning_effort else {}),
            }),),
        )
        if not record_only:
            raise ModelProviderError(
                "output_budget_exhausted",
                "The model reached its output token limit before completing its response.",
            )

    def _observe_model_execution(
        self,
        result: ModelExecutionResult,
        *,
        session: SessionIdentity,
        canonical_operation_id: str | None,
        phase: str,
        workload_id: str,
    ) -> None:
        if self.model_observation_sink is not None:
            observation = {
                "request_id": result.request_id,
                "session_id": session.session_id,
                "operation_id": canonical_operation_id,
                "phase": phase,
                "workload_id": workload_id,
                "provider_id": result.provider_id,
                "requested_model": result.requested_model,
                "observed_model": result.observed_model,
                "privacy": result.privacy,
                "started_at_ns": result.started_at_ns,
                "completed_at_ns": result.completed_at_ns,
                "latency_ms": result.latency_ms,
                "time_to_first_token_ms": result.time_to_first_token_ms,
                "stream_event_count": result.stream_event_count,
                "usage": None if result.usage is None else result.usage.as_dict(),
                "process_cpu_ms": result.process_cpu_ms,
                "process_peak_rss_bytes": result.process_peak_rss_bytes,
                "request_bytes": result.request_bytes,
                "response_bytes": result.response_bytes,
                "finish_reason": result.finish_reason,
            }
            try:
                self.model_observation_sink(observation)
            except Exception as exc:
                try:
                    self.debug_log.emit(
                        level="WARNING",
                        event_type="harness.observability.model.failed",
                        component="harness.runtime",
                        message="Model observation delivery failed.",
                        correlation={
                            "request_id": result.request_id,
                            "session_id": session.session_id,
                            "operation_id": canonical_operation_id,
                        },
                        details={"exception_type": type(exc).__name__},
                        outcome="degraded",
                        durable=True,
                    )
                except Exception as log_exc:
                    logger.error(
                        "model observation and durable fallback logging both failed: %s",
                        type(log_exc).__name__,
                        exc_info=log_exc,
                    )

    def _observe_context_projection(
        self,
        context: HarnessContextProjection,
        *,
        session_id: str,
        operation_id: str | None,
        request_id: str | None,
        phase: str,
    ) -> None:
        if self.context_observation_sink is None:
            return
        loss = context.loss_receipt
        observation = {
            "request_id": request_id,
            "session_id": session_id,
            "operation_id": operation_id,
            "phase": phase,
            "selected_event_count": len(context.selected_event_ids),
            "source_count": len(context.source_heads),
            "projected_bytes": context.projected_bytes,
            "omitted_event_count": 0 if loss is None else loss.omitted_count,
            "loss_receipt_sha256": None if loss is None else loss.omitted_sha256,
            "observed_at_ns": max(time.time_ns(), 1),
        }
        try:
            self.context_observation_sink(observation)
        except Exception as exc:
            try:
                self.debug_log.emit(
                    level="WARNING",
                    event_type="harness.observability.context.failed",
                    component="harness.runtime",
                    message="Context observation delivery failed.",
                    correlation={
                        "request_id": request_id,
                        "session_id": session_id,
                        "operation_id": operation_id,
                    },
                    details={"exception_type": type(exc).__name__, "phase": phase},
                    outcome="degraded",
                    durable=True,
                )
            except Exception as log_exc:
                logger.error(
                    "context observation and durable fallback logging both failed: %s",
                    type(log_exc).__name__,
                    exc_info=log_exc,
                )

    def _record_completed_chat_learning(
        self,
        *,
        session: SessionIdentity,
        request_id: str,
        prompt_sha256: str,
        routing_binding: HarnessRoutingBinding,
        routing_receipt: Mapping[str, Any],
        result: ModelExecutionResult,
    ) -> None:
        """Capture structural production evidence without affecting the chat."""

        if self.learning_recorder is None:
            return
        routing_receipt_sha256 = hashlib.sha256(
            json.dumps(
                dict(routing_receipt),
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        try:
            trajectory, replayed = self.learning_recorder.record_completed_turn(
                service_id=session.service_id,
                build_id=session.build_id,
                instance_id=session.instance_id,
                session_id=session.session_id,
                request_id=request_id,
                phase="chat",
                provider_id=result.provider_id,
                requested_model=result.requested_model,
                policy_id=routing_binding.policy_id,
                policy_sha256=routing_binding.policy_sha256,
                role_id=routing_binding.role.role_id,
                selected_skill_ids=tuple(
                    item.skill_id for item in routing_binding.selected_skills
                ),
                prompt_sha256=prompt_sha256,
                routing_receipt_sha256=routing_receipt_sha256,
                response_sha256=result.response_sha256,
                started_at_ns=result.started_at_ns,
                completed_at_ns=result.completed_at_ns,
                latency_us=max(int(result.latency_ms * 1_000), 0),
                # Process-wide CPU and lifetime peak RSS overlap across turns;
                # they cannot be used as this turn's exclusive learning cost.
                # Keep the honest process_* observations on the saved result.
                cpu_time_us=None,
                peak_rss_bytes=None,
                provider_tokens=0 if result.usage is None else result.usage.total_tokens,
            )
            self.debug_log.emit(
                level="INFO",
                event_type="harness.learning.trajectory.recorded",
                component="harness.learning",
                message="Recorded one content-free production chat trajectory.",
                correlation={"session_id": session.session_id, "request_id": request_id},
                details={
                    "trajectory_id": trajectory.trajectory_id,
                    "trajectory_sha256": trajectory.sha256(),
                    "provider_id": result.provider_id,
                    "policy_sha256": routing_binding.policy_sha256,
                    "user_acceptance": trajectory.user_acceptance,
                    "replayed": replayed,
                },
                outcome="replayed" if replayed else "recorded",
                durable=True,
            )
        except Exception as exc:
            try:
                self.debug_log.emit(
                    level="WARNING",
                    event_type="harness.learning.trajectory.failed",
                    component="harness.learning",
                    message="Content-free production chat trajectory capture failed.",
                    correlation={
                        "session_id": session.session_id,
                        "request_id": request_id,
                    },
                    details={"exception_type": type(exc).__name__},
                    outcome="degraded",
                    durable=True,
                )
            except Exception as log_exc:
                logger.error(
                    "learning trajectory capture and durable fallback logging both failed: %s",
                    type(log_exc).__name__,
                    exc_info=log_exc,
                )
    def _recursive_model_request(
        self,
        *,
        operation_id: str,
        workload_id: str,
        attempt: int,
        role: str,
        routing_phase: str,
        prompt: str,
        max_output_tokens: int,
        stream: bool,
        system_context: str | None = None,
        executor: ModelExecutor | None = None,
        review_contract: str | None = None,
        memory_context: str | None = None,
        reasoning_effort: str | None = None,
    ) -> tuple[ModelExecutor, ModelRequest, RoutedModelPrompt]:
        if role not in {"worker", "reviewer"}:
            raise ValueError("role must be worker or reviewer")
        expected_suffix = ".worker" if role == "worker" else ".reviewer"
        if not isinstance(routing_phase, str) or not routing_phase.endswith(
            expected_suffix
        ):
            raise ValueError("routing_phase does not match the workload role")
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
            raise ValueError("attempt must be positive")
        if not isinstance(prompt, str) or not prompt:
            raise ValueError("prompt must be nonempty text")
        if len(prompt.encode("utf-8")) > 256 * 1024:
            raise ValueError("prompt exceeds its byte limit")
        if system_context is not None and (
            not isinstance(system_context, str)
            or not system_context
            or len(system_context.encode("utf-8")) > 32 * 1024
        ):
            raise ValueError("system_context must be null or bounded nonempty text")
        if (
            isinstance(max_output_tokens, bool)
            or not isinstance(max_output_tokens, int)
            or not 1 <= max_output_tokens <= 262_144
        ):
            raise ValueError("max_output_tokens is outside its bound")
        executor = (
            (self.worker if role == "worker" else self.reviewer)
            if executor is None
            else _validated_executor(executor, "executor")
        )
        if executor is None:
            raise ModelProviderError("reviewer_unavailable", "Add an independent reviewer in Connections before running reviewed work")
        if reasoning_effort is not None:
            from .model_thinking import honours, sendable_effort
            reasoning_effort = sendable_effort(executor, reasoning_effort)
            if not honours(executor, reasoning_effort):  # thinkfit1: or a load that honours it
                raise ValueError("reasoning_effort requires a local route that honours it: a Rocko-owned local "
                                 "HTTP route, or a load whose thinking check found a way to send it")
        request_id = recursive_request_id(operation_id, workload_id, attempt)
        base_request = ModelRequest(
            request_id=request_id,
            messages=(ModelMessage("user", recalled_user_content(prompt, memory_context)),),
            max_output_tokens=max_output_tokens,
            temperature=self.model_temperature,
            reasoning_effort=reasoning_effort,
            stream=stream,
            require_json_object=role == "reviewer",
        )
        routed = self._routed_prompt(
            routing_phase,
            executor,
            base_request.messages,
            system_context=system_context,
            review_contract=review_contract,
        )
        if review_contract == 'orchestration.v2':
            binder = getattr(executor, 'bind_review_contract', None)
            if callable(binder):
                executor = binder(review_contract)
        return (
            executor,
            ModelRequest(
                request_id=request_id,
                messages=routed.messages,
                max_output_tokens=base_request.max_output_tokens,
                temperature=base_request.temperature,
                top_p=base_request.top_p,
                top_k=base_request.top_k,
                min_p=base_request.min_p,
                reasoning_effort=base_request.reasoning_effort,
                stream=base_request.stream,
                require_json_object=base_request.require_json_object,
            ),
            routed,
        )

    def recursive_resource_request(
        self,
        *,
        operation_id: str,
        workload_id: str,
        owner_capsule_id: str,
        attempt: int,
        role: str,
        routing_phase: str,
        prompt: str,
        max_output_tokens: int,
        submitted_at_ns: int,
        additional_input_bytes: int = 0,
        system_context: str | None = None,
        executor: ModelExecutor | None = None,
        review_contract: str | None = None,
        reasoning_effort: str | None = None,
        lease_duration_ns: int | None = None,
    ) -> GlobalResourceRequest:
        """Project the exact H2 request a recursive model workload will consume."""

        if self.resource_governor is None:
            raise ModelHarnessRuntimeError(
                "recursive model execution requires the global resource governor"
            )
        from .local_primary import LocalPrimaryExecutor
        selected = self.worker if executor is None and role == "worker" else self.reviewer if executor is None else executor
        if isinstance(selected, LocalPrimaryExecutor):
            executor = selected.bind_caller(owner_capsule_id)
        executor, request, _ = self._recursive_model_request(
            operation_id=operation_id,
            workload_id=workload_id,
            attempt=attempt,
            role=role,
            routing_phase=routing_phase,
            prompt=prompt,
            max_output_tokens=max_output_tokens,
            reasoning_effort=reasoning_effort,
            stream=False,
            system_context=system_context,
            executor=executor,
            review_contract=review_contract,
        )
        return self.resource_governor.resource_request(
            executor,
            request,
            phase=role,
            operation_id=operation_id,
            workload_id=workload_id,
            owner_instance_id=owner_capsule_id,
            submitted_at_ns=submitted_at_ns,
            additional_input_bytes=additional_input_bytes,
            lease_duration_ns=lease_duration_ns,
        )

    @using_primary
    def execute_borrowed_role(self, session: SessionIdentity, **options) -> HarnessInferenceOutcome:
        """Second review B4: a backup order's wait for a login is kept for this agent's step; only its own call
        on that login waits."""
        from .backup_order import calling_for
        from .model_call_watch import app_log
        from .operation_debug_log import link_ids, task_ids
        # Source338a (B1, B10): every row this step attempt leaves (its waits, marks, balance reads, job rows) carries
        # its operation, step, attempt, request and lease; one row ties the attempt's request and lease to its step.
        receipt = options.get("receipt")
        ids = {"operation_id": options.get("operation_id"), "workload_id": options.get("workload_id"),
               "attempt": options.get("attempt"), "lease_id": getattr(receipt, "lease_id", None)}
        try:
            ids["request_id"] = recursive_request_id(ids["operation_id"], ids["workload_id"], ids["attempt"])
        except Exception:
            pass
        executor = options.get("executor")
        if executor is None:
            executor = self.reviewer if options.get("role") == "reviewer" else self.worker
        with (calling_for((session.session_id, options["workload_id"])), task_ids(**ids),
              freeze_executor_bytes_per_token(executor)):
            link_ids(app_log(), link="step_attempt", component="harness.model-runtime", ids=ids,
                     parent={"operation_id": ids["operation_id"], "workload_id": ids["workload_id"]},
                     child={key: ids[key] for key in ("request_id", "lease_id", "attempt") if ids.get(key) is not None})
            return self._execute_borrowed_role(session, **options)

    def _execute_borrowed_role(
        self,
        session: SessionIdentity,
        *,
        operation_id: str,
        workload_id: str,
        attempt: int,
        role: str,
        routing_phase: str,
        prompt: str,
        max_output_tokens: int,
        receipt: GlobalResourceLeaseReceipt,
        system_context: str | None = None,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        model_execution: ChatModelExecution | None = None,
        executor: ModelExecutor | None = None,
        review_contract: str | None = None,
        recall_memory: Callable[[], str | None] | None = None,
        reasoning_effort: str | None = None,
        validate_result: Callable[[ModelExecutionResult], None] | None = None,
        own_tools_job: bool = False,
        refused_at_start: BaseException | None = None,
    ) -> HarnessInferenceOutcome:
        """Run one recursive workload under its already-admitted H2 lease.
        `own_tools_job` (Source319a): this call is an own-tools job in AR's job sandbox (the caller chose that path
        for the step). A failure's record then says so, whatever the route and whatever the failure.
        `refused_at_start` (Source329a, fix 1): the caller's own refusal of this step on this route. Nothing is sent:
        the attempt's accept, start and end (its failed record, with the facts the failure path writes) are one append
        (R1), so no state of the store has the attempt started without its end, and then the refusal is raised. Its
        `not_sent` and route code let recovery move the step as it moves any step its route refused."""

        self._require_running()
        if self.resource_governor is None:
            raise ModelHarnessRuntimeError(
                "recursive model execution requires the global resource governor"
            )
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        if not isinstance(receipt, GlobalResourceLeaseReceipt):
            raise TypeError("receipt must be a GlobalResourceLeaseReceipt")
        def failed_event(exc):
            """The attempt's end record when it failed. Source329a (R1): one builder for the failure path below and
            for a refusal at the start, so both write the same facts."""
            from .provider_failure_receipts import capture_provider_failure
            return HarnessEventSpec(
                "recursive.model.failed",
                {
                    "workload_id": workload_id,
                    "attempt": attempt,
                    "error_type": type(exc).__name__,
                    "error_code": getattr(exc, "code", "runtime_error"),
                    "provider_failure": capture_provider_failure(exc),
                    # Nothing was sent when the login was marked out, so no provider ran a tool (Source125).
                    "host_tools_only": getattr(exc, "not_sent", None) is True
                                       or getattr(executor, "native_tool_owner", None) is False,
                    # On the mediated path the runner calls a bound copy; record that one (Source124).
                    "exchange_host_only": getattr(exc, "not_sent", None) is True or getattr(
                        executor if model_execution is None else _mediated_provider(executor),
                        "host_only_exchange", None) is True,
                    # Source319a: the call was an own-tools job. Its work stays in the job's own copy, kept
                    # as a patch, so the failed-step path may run the step again on any route.
                    **({"own_tools_job": True} if own_tools_job is True else {}),
                    # Source330a (decision 3): the step's route was gone at its start (a stand-in's refusal).
                    **({"route_gone": True} if getattr(exc, "route_gone", None) is True else {}),
                    # revfix1: the files a refused approval had not read in full, told to the next attempt.
                    **({"unread_paths": list(exc.unread_paths)[:16]}
                       if isinstance(getattr(exc, "unread_paths", None), tuple) else {}),
                    # Source338a (B7): how a job's CLI process ended (exit code, and the signal that ended it).
                    # Kept beside provider_failure, which is unchanged, so no recovery decision reads it.
                    **({"process_exit": _process_exit(exc)} if _process_exit(exc) else {}),
                    **({"failure_detail": activity_detail(exc)}
                       if isinstance(exc, ModelProviderError)
                       and exc.code == "context_budget_exhausted" else {}),
                },
            )

        stream_id = operation_stream_id(session, operation_id)
        try:
            session_lease = self.store.acquire_execution_lease(
                session_stream_id(session)
            )
        except HarnessExecutionLeaseUnavailable as exc:
            raise ModelHarnessRuntimeError(
                "session routing policy is being used or rebound"
            ) from exc
        try:
            self._ensure_session(session, policy_only=True)
            correlation_id = f"recursive-model/{workload_id}/{attempt}"
            prior = self.store.read_correlation(stream_id, correlation_id)
            accepted = _latest_payload(prior, "recursive.model.accepted")
            # Replays, including old receipts with no recall, retain exact input.
            # Capture once under the existing session lease, before any dispatch.
            memory_context = (accepted.get("memory_context") if accepted is not None
                              else recall_memory() if recall_memory is not None else None)
            executor, request, routed = self._recursive_model_request(
                operation_id=operation_id,
                workload_id=workload_id,
                attempt=attempt,
                role=role,
                routing_phase=routing_phase,
                prompt=prompt,
                max_output_tokens=max_output_tokens,
                stream=on_stream_event is not None,
                system_context=system_context,
                executor=executor,
                review_contract=review_contract,
                memory_context=memory_context,
                reasoning_effort=reasoning_effort,
            )
            request_id = request.request_id
            request_sha256 = hashlib.sha256(
                json.dumps(
                    request.as_dict(),
                    ensure_ascii=False,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            if (
                accepted is not None
                and accepted.get("request_sha256") != request_sha256
            ):
                raise ModelHarnessRuntimeError(
                    "recursive model request identity conflicts with durable input"
                )
            completed = _latest_payload(prior, "recursive.model.completed")
            if completed is not None:
                return HarnessInferenceOutcome(
                    session.session_id,
                    request_id,
                    "completed",
                    _model_result(completed["result"]),
                    replayed=True,
                )
            if _latest_payload(prior, "recursive.model.started") is not None:
                raise IndeterminateModelAttempt(
                    "recursive model attempt has no terminal receipt; replay is refused"
                )
            from .local_primary import LocalPrimaryExecutor
            if isinstance(executor, LocalPrimaryExecutor):
                executor = executor.bind_caller(stream_id)
            refused = refused_at_start is not None
            self._append(
                command_name=f"recursive.model.{'refuse' if refused else 'accept'}.{request.request_id}",
                command={
                    "operation_id": operation_id,
                    "workload_id": workload_id,
                    "attempt": attempt,
                    "role": role,
                    "routing_phase": routing_phase,
                    "request_sha256": request_sha256,
                    **({"error_type": type(refused_at_start).__name__} if refused else {}),
                },
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation_id,
                correlation_id=correlation_id,
                events=(
                    HarnessEventSpec(
                        "recursive.model.accepted",
                        {
                            "workload_id": workload_id,
                            "attempt": attempt,
                            "role": role,
                            "routing_phase": routing_phase,
                            "request_sha256": request_sha256,
                            "routing_receipt": routed.receipt(),
                            "resource_lease": receipt.as_dict(),
                            **({"model_key": routed.binding.route.model_key}
                               if routed.binding.route.model_key is not None else {}),
                            **({"memory_context": memory_context} if memory_context is not None else {}),
                        },
                    ),
                    HarnessEventSpec(
                        "recursive.model.started",
                        {
                            "workload_id": workload_id,
                            "attempt": attempt,
                            "provider_id": executor.route.provider_id,
                            "requested_model": executor.route.model,
                            "privacy": executor.route.privacy,
                        },
                    ),
                    # Source329a (R1): a step refused at its start ends in this same append, nothing sent.
                    *((failed_event(refused_at_start),) if refused else ()),
                ),
            )
        finally:
            session_lease.close()
        if refused_at_start is not None:
            raise refused_at_start
        combined_cancellation = _CombinedCancellationSignal(
            cancellation, self._shutdown_signal
        )
        rejected_result = None
        try:
            route = executor.route
            _skip_a_login_marked_out(route, combined_cancellation)
            self._begin_route_activity(route, executor=executor, owner=receipt.request.owner_instance_id, purpose=role)
            from .step_lease import bound_for as bound_step_lease
            try:
                # Source307b part 2: the step's lease is bound for its work either way (an own-tools job's watch
                # renews it); borrowed execution keeps this same object.
                with bound_step_lease(self.resource_governor.broker, receipt,
                                      clock_ns=self.resource_governor.clock_ns):
                    if model_execution is None:
                        result = self.resource_governor.execute_borrowed(
                            executor,
                            request,
                            phase=role,
                            receipt=receipt,
                            cancellation=combined_cancellation,
                            on_stream_event=on_stream_event,
                        )
                    else:
                        result = model_execution(
                            request,
                            routed.binding,
                            cancellation=combined_cancellation,
                            on_stream_event=on_stream_event,
                        )
            finally:
                self._end_route_activity(route)
            result = _validated_model_result(
                result, expected_request_id=request.request_id,
            )
            self._observe_model_execution(
                result,
                session=session,
                canonical_operation_id=operation_id,
                phase=role,
                workload_id=workload_id,
            )
            if model_execution is None:
                self._observe_reply_budget(request, result, session=session,
                    canonical_operation_id=operation_id, phase=role, workload_id=workload_id)
            self._reject_truncated_result(
                result, phase=role, workload_id=workload_id, stream_id=stream_id,
                stream_kind="operation", session=session,
                operation_id=operation_id, correlation_id=correlation_id,
            )
            _bounded_output(result.content)
            if validate_result is not None:
                try:
                    validate_result(result)
                except ModelProviderError:
                    # The rejected response and its terminal failure commit
                    # together below, never leaving a crash window between them.
                    rejected_result = result.as_dict()
                    raise
        except BaseException as exc:
            self._append(
                command_name=f"recursive.model.fail.{request.request_id}",
                command={
                    "operation_id": operation_id,
                    "workload_id": workload_id,
                    "attempt": attempt,
                    "error_type": type(exc).__name__,
                },
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation_id,
                correlation_id=correlation_id,
                events=(
                    *((HarnessEventSpec("recursive.model.output-rejected", {
                        "workload_id": workload_id, "attempt": attempt,
                        "error_code": getattr(exc, "code", "runtime_error"),
                        "result": rejected_result,
                    }),) if rejected_result is not None else ()),
                    failed_event(exc),
                ),
            )
            raise
        self._append(
            command_name=f"recursive.model.complete.{request.request_id}",
            command={
                "operation_id": operation_id,
                "workload_id": workload_id,
                "attempt": attempt,
                "response_sha256": result.response_sha256,
            },
            stream_id=stream_id,
            stream_kind="operation",
            session=session,
            operation_id=operation_id,
            correlation_id=correlation_id,
            events=(
                HarnessEventSpec(
                    "recursive.model.completed",
                    {
                        "workload_id": workload_id,
                        "attempt": attempt,
                        "result": result.as_dict(),
                    },
                ),
                *_usage_events(result),
            ),
        )
        return HarnessInferenceOutcome(
            session.session_id,
            request_id,
            "completed",
            result,
        )

    def stop_active(self) -> int:
        """Reject new calls and cooperatively cancel every active model exchange."""

        self._shutdown_signal.set()
        with self._controls_lock:
            controls = tuple(self._controls.values())
        for control in controls:
            control.request("cancel")
        self.debug_log.emit(
            level="WARNING",
            event_type="harness.runtime.shutdown.requested",
            component="harness.runtime",
            message="Harness shutdown requested for all active model exchanges",
            details={"active_operation_count": len(controls)},
            outcome="cancel_requested",
            durable=True,
        )
        return len(controls)

    def _require_running(self, *, require_default_worker: bool = True) -> None:
        if self._shutdown_signal.is_set():
            raise ModelHarnessUnavailable("harness runtime is shutting down")
        if require_default_worker and self.worker is None:
            raise ModelHarnessUnavailable("No default chat worker is configured; select an explicit model route")

    def record_interrupted_attempt(self, session: SessionIdentity, *, operation_id: str, workload_id: str,
                                   attempt: int, error: ModelProviderError, exchange_host_only: bool,
                                   own_tools_job: bool = False) -> bool:
        """Source319a (baby step 5, build 2b): write the end record a step's model call never got because AR's
        process ended under its own-tools job. The caller holds the proof that the job is gone (AR's own record of
        the run, closed as interrupted); this only writes what the call's own failure path would have written, with
        the same typed facts, so the ordinary failed-step path can read it.
        True when the attempt now ends with this failure. False, and nothing written, when the attempt never started,
        already completed, or already ended with another failure. Writing it twice changes nothing.
        A session that is in use for a moment is waited for as a chat send waits (CHAT_LEASE_WAIT_SECONDS); one held
        longer than that answers False."""
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        if not isinstance(error, ModelProviderError):
            raise TypeError("error must be a ModelProviderError")
        from .provider_failure_receipts import capture_provider_failure
        stream_id = operation_stream_id(session, operation_id)
        correlation_id = f"recursive-model/{workload_id}/{attempt}"
        try:
            session_lease = _chat_execution_lease(self, session)
        except HarnessExecutionLeaseUnavailable:
            return False  # Still in use after the wait: the step stays as it was.
        try:
            prior = self.store.read_correlation(stream_id, correlation_id)
            if (_latest_payload(prior, "recursive.model.started") is None
                    or _latest_payload(prior, "recursive.model.completed") is not None):
                return False
            failed = _latest_payload(prior, "recursive.model.failed")
            if failed is not None:
                return failed.get("error_code") == error.code
            self._append(
                command_name=f"recursive.model.fail.{recursive_request_id(operation_id, workload_id, attempt)}",
                command={"operation_id": operation_id, "workload_id": workload_id, "attempt": attempt,
                         "error_type": type(error).__name__},
                stream_id=stream_id, stream_kind="operation", session=session, operation_id=operation_id,
                correlation_id=correlation_id,
                events=(HarnessEventSpec("recursive.model.failed", {
                    "workload_id": workload_id, "attempt": attempt, "error_type": type(error).__name__,
                    "error_code": error.code, "provider_failure": capture_provider_failure(error),
                    # As the call's own failure path says for a CLI route, which never owns AR's tools.
                    "host_tools_only": True, "exchange_host_only": exchange_host_only is True,
                    **({"own_tools_job": True} if own_tools_job is True else {}),
                    "recorded_after_restart": True,
                }),),
            )
            return True
        finally:
            session_lease.close()

    def _append(
        self,
        *,
        command_name: str,
        command: Mapping[str, Any],
        stream_id: str,
        stream_kind: str,
        session: SessionIdentity,
        operation_id: str | None,
        correlation_id: str,
        events: Sequence[HarnessEventSpec],
        companion: Mapping[str, Any] | None = None,
    ) -> tuple[HarnessEvent, ...]:
        command_id = _hash_id("command", command_name, correlation_id)
        try:
            appended = self.store.append_command(
                command_id=command_id,
                command={"command_name": command_name, **dict(command)},
                stream_id=stream_id,
                stream_kind=stream_kind,
                session=session,
                operation_id=operation_id,
                correlation_id=correlation_id,
                events=events,
                **({"companion": companion} if companion is not None else {}),
            )
        except HarnessCommandConflictError as error:
            if command_name == "model.inference.accept":
                raise InferenceRequestIdentityConflict("inference request identity was already recorded") from error
            raise
        self.debug_log.emit(
            level="DEBUG",
            event_type="harness.command.committed",
            component="harness.runtime",
            message="Canonical harness command committed",
            correlation={
                "session_id": session.session_id,
                "operation_id": operation_id,
                "correlation_id": correlation_id,
                "command_id": command_id,
            },
            details={
                "command": {"command_name": command_name, **dict(command)},
                "events": [event.as_dict() for event in appended],
            },
            outcome="committed",
            durable=True,
        )
        return appended

    def _validate_session_policy_payloads(self, system, routing) -> None:
        if system is None or system.get("content") != self.system_prompt:
            raise HarnessSessionPolicyMismatch("system")
        if (
            routing is None
            or routing.get("policy_sha256") != self.routing_policy.policy_sha256
            or routing.get("policy") != self.routing_policy.as_dict()
        ):
            raise HarnessSessionPolicyMismatch("routing")

    def validate_session_policy_compatibility(self, session: SessionIdentity) -> None:
        """Check persisted policy without initializing or replaying a session.

        Execution still checks policy under its normal session ownership.
        """
        stream_id = session_stream_id(session)
        if not self.store.read_stream_page(stream_id, limit=1).events:
            return
        system = self.store.read_stream_events_by_type(
            stream_id, "context.system", limit=1, newest=True,
        )
        routing = self.store.read_stream_events_by_type(
            stream_id, "routing.policy.bound", limit=1, newest=True,
        )
        self._validate_session_policy_payloads(
            _latest_payload(system, "context.system"),
            _latest_payload(routing, "routing.policy.bound"),
        )

    def _ensure_session(
        self, session: SessionIdentity, *, bounded: bool = False, policy_only: bool = False,
    ) -> tuple[HarnessEvent, ...]:
        """Validate a session's persisted policy, initializing an empty stream.

        ``policy_only`` is for callers that discard the result: it returns only
        the latest policy events (plus head) from one verified prefix instead of
        replaying the session's whole history.
        """
        if bounded and policy_only:
            raise ValueError("bounded and policy_only cannot both be set")
        stream_id = session_stream_id(session)
        if policy_only:
            events, _ = self.context_checkpoint_store.history_windows.read_policy_snapshot(
                stream_id, head=True,
            )
        else:
            events = (self.context_checkpoint_store.read_chat_window(stream_id) if bounded
                      else self.store.read_stream(stream_id))
        if events:
            self._validate_session_policy_payloads(
                _latest_payload(events, "context.system"),
                _latest_payload(events, "routing.policy.bound"),
            )
            return events
        initial = ConversationAuthorityState(session=session)
        active = _accepted(start_session(initial), "session start")
        return self._append(
            command_name="session.initialize",
            command={
                "system_prompt_sha256": hashlib.sha256(
                    self.system_prompt.encode()
                ).hexdigest()
            },
            stream_id=stream_id,
            stream_kind="session",
            session=session,
            operation_id=None,
            # Command IDs are global in the event store. A UI session name
            # (e.g. models-playground) can recur in a new build/app instance.
            # Existing initialized streams keep their original receipts.
            correlation_id=_hash_id("session-init", stream_id),
            events=(
                HarnessEventSpec("context.system", {"content": self.system_prompt}),
                HarnessEventSpec(
                    "routing.policy.bound",
                    {
                        "policy_sha256": self.routing_policy.policy_sha256,
                        "policy": self.routing_policy.as_dict(),
                    },
                ),
                HarnessEventSpec(
                    "chat.session.started",
                    {"conversation_state": active.to_dict()},
                ),
            ),
        )

    def _session_operation_streams(
        self, session: SessionIdentity
    ) -> tuple[HarnessStreamDescriptor, ...]:
        """Enumerate every operation stream for one exact session."""

        streams: list[HarnessStreamDescriptor] = []
        cursor: str | None = None
        while True:
            page = self.store.enumerate_streams(
                after_stream_id=cursor,
                stream_kind="operation",
                session=session,
                limit=MAX_HARNESS_STREAM_DIRECTORY_PAGE,
            )
            if not page:
                break
            streams.extend(page)
            cursor = page[-1].stream_id
            if len(page) < MAX_HARNESS_STREAM_DIRECTORY_PAGE:
                break
        return tuple(sorted(streams, key=lambda item: item.stream_id))

    def _sync_routing_blocker_memo_revision(self, revision: Any) -> None:
        """Invalidate all in-memory blocker memo entries whenever history_revision changes or is absent."""
        with self._routing_blocker_lock:
            if revision is None or self._routing_blocker_memo_revision != revision:
                self._routing_blocker_memo.clear()
                self._routing_blocker_memo_revision = revision

    def _operation_stream_blockers(
        self, descriptor: HarnessStreamDescriptor, timing: dict[str, int],
    ) -> tuple[tuple[dict[str, Any], ...], int]:
        """Source214: one operation stream's routing blockers and head time, read and verified once per head.

        Memo entries are strictly bound to the exact history_revision that verified them.
        A revision change or missing revision tracking disables memo reuse and forces a full read.
        """
        revision = getattr(self._routing_scan_revision, "value", _UNSET_SCAN_REVISION)
        if revision is _UNSET_SCAN_REVISION:
            revision = self.store.context_history_revision()
        self._sync_routing_blocker_memo_revision(revision)
        head = (descriptor.sequence, descriptor.head_hash)
        if revision is not None:
            with self._routing_blocker_lock:
                cached = self._routing_blocker_memo.get(descriptor.stream_id)
            if (
                cached is not None
                and len(cached) == 4
                and cached[0] == head
                and cached[3] == revision
            ):
                return cached[2], cached[1]
        events = self.store.read_stream(descriptor.stream_id)
        blockers = _routing_policy_rebind_blockers(events)
        timing["streams_read"] += 1
        timing["events_read"] += len(events)
        read_head = (len(events), events[-1].event_hash if events else None)
        head_at_ns = events[-1].occurred_at_ns if events else 0
        if revision is not None and self.store.context_history_revision() == revision:
            with self._routing_blocker_lock:
                if self._routing_blocker_memo_revision == revision:
                    self._routing_blocker_memo[descriptor.stream_id] = (
                        read_head, head_at_ns, blockers, revision,
                    )
                    self._routing_blocker_memo.move_to_end(descriptor.stream_id)
                    while len(self._routing_blocker_memo) > MAX_ROUTING_BLOCKER_MEMO:
                        self._routing_blocker_memo.popitem(last=False)
        return blockers, head_at_ns

    def _warm_routing_memo(self, streams, timing):
        """Source261: put saved blockers whose head and history revision still match into the memo, so a scan after a
        restart reads only streams that moved. Returns what _save_routing_memo needs, or None without a revision."""
        revision = self.store.context_history_revision()
        self._sync_routing_blocker_memo_revision(revision)
        timing["records_used"] = 0
        if revision is None or not streams:
            return None
        records = self.store.routing_scan_records([item.stream_id for item in streams], revision)
        with self._routing_blocker_lock:
            if self._routing_blocker_memo_revision != revision:
                return None
            for descriptor in streams:
                record = records.get(descriptor.stream_id)
                if record is None or record[0] != (descriptor.sequence, descriptor.head_hash):
                    continue
                cached = self._routing_blocker_memo.get(descriptor.stream_id)
                if cached is None or len(cached) != 4 or cached[0] != record[0] or cached[3] != revision:
                    self._routing_blocker_memo[descriptor.stream_id] = (
                        record[0], record[1], record[2], revision,
                    )
                    self._routing_blocker_memo.move_to_end(descriptor.stream_id)
                timing["records_used"] += 1
            while len(self._routing_blocker_memo) > MAX_ROUTING_BLOCKER_MEMO:
                self._routing_blocker_memo.popitem(last=False)
        return revision, records

    def _save_routing_memo(self, streams, warmed):
        """Source261: save the heads this scan verified that the record didn't hold, if history didn't change."""
        if warmed is None:
            return
        revision, records = warmed
        with self._routing_blocker_lock:
            rows = [
                (item.stream_id, cached[0], cached[1], cached[2])
                for item in streams
                if (cached := self._routing_blocker_memo.get(item.stream_id)) is not None
                and len(cached) == 4
                and cached[3] == revision
                and records.get(item.stream_id, (None,))[0] != cached[0]
            ]
        if rows and self.store.context_history_revision() == revision:
            self.store.save_routing_scan_records(rows, revision)

    def _routing_scan_lock(self, session):
        with self._routing_blocker_lock:
            return self._routing_scan_locks.setdefault(session.session_id, threading.Lock())

    @contextmanager
    def _routing_scan_held(self, session, should_yield):
        """sw28: hold the session's scan lock. A caller with should_yield (a request's deadline) waits for it in short
        slices and yields when told; a caller without one waits as before."""
        lock = self._routing_scan_lock(session)
        if should_yield is None:
            lock.acquire()
        else:
            while not lock.acquire(timeout=0.05):
                if should_yield():
                    raise RoutingScanYielded("routing check yielded while another check of this agent ran")
        try:
            yield
        finally:
            lock.release()

    def _log_routing_scan(self, scan, session, session_stream_ns, lease_probe_ns, timing, operation_streams):
        """Source214: where one routing-policy history scan spent its time (auditor F3's split)."""
        self.debug_log.emit(
            level="INFO",
            event_type="harness.routing.policy.scanned",
            component="harness.runtime",
            message="Timed one routing-policy history scan",
            correlation={"session_id": session.session_id},
            details={
                "scan": scan,
                "operation_streams": operation_streams,
                "streams_read": timing["streams_read"],
                "events_read": timing["events_read"],
                "session_stream_ms": session_stream_ns // 1_000_000,
                "operation_streams_ms": timing["operation_streams_ns"] // 1_000_000,
                "stream_listing_ms": timing.get("stream_listing_ns", 0) // 1_000_000,  # Source220
                "lease_probe_ms": lease_probe_ns // 1_000_000,
                "records_used": timing.get("records_used", 0),  # Source261
                "prefix_records_rejected": self.context_checkpoint_store.history_windows.rejected_records,
            },
            outcome="measured",
            durable=True,
        )

    def _session_routing_policy_blockers(
        self,
        session: SessionIdentity,
        session_events: Sequence[HarnessEvent],
        *,
        operation_streams: Sequence[HarnessStreamDescriptor] | None = None,
        timing: dict[str, int] | None = None,
        should_yield: Callable[[], bool] | None = None,
        session_blockers: Sequence[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], ...]:
        """Project unfinished attempts across the exact session and its operations."""

        timing = {"streams_read": 0, "events_read": 0, "operation_streams_ns": 0} if timing is None else timing
        with self._routing_scan_held(session, should_yield):  # Source261: concurrent checks share one scan.
            listing_started = time.monotonic_ns()
            streams = (
                self._session_operation_streams(session)
                if operation_streams is None
                else tuple(operation_streams)
            )
            timing["stream_listing_ns"] = timing.get("stream_listing_ns", 0) + time.monotonic_ns() - listing_started
            blockers = (
                list(session_blockers)
                if session_blockers is not None
                else list(_routing_policy_rebind_blockers(session_events))
            )
            timing["operation_streams"] = len(streams)
            started = time.monotonic_ns()
            for descriptor in streams:
                if descriptor.session != session or descriptor.stream_kind != "operation":
                    raise ModelHarnessRuntimeError(
                        "routing-policy operation stream differs from its session"
                    )
            warmed = self._warm_routing_memo(streams, timing)
            scan_rev = None if warmed is None else warmed[0]
            previous_scan_rev = getattr(self._routing_scan_revision, "value", _UNSET_SCAN_REVISION)
            self._routing_scan_revision.value = scan_rev
            try:
                for descriptor in streams:
                    if should_yield is not None and should_yield():
                        raise RoutingScanYielded("routing check yielded to a waiting caller")  # Source266
                    blockers.extend(self._operation_stream_blockers(descriptor, timing)[0])  # Source214: once per head.
            finally:
                self._routing_scan_revision.value = previous_scan_rev
            if scan_rev is not None and self.store.context_history_revision() != scan_rev:
                self._sync_routing_blocker_memo_revision(None)
                # History changed mid-scan: re-verify operation streams fresh without stale memo entries.
                blockers = (
                    list(session_blockers)
                    if session_blockers is not None
                    else list(_routing_policy_rebind_blockers(session_events))
                )
                warmed = self._warm_routing_memo(streams, timing)
                scan_rev = None if warmed is None else warmed[0]
                self._routing_scan_revision.value = scan_rev
                try:
                    for descriptor in streams:
                        if should_yield is not None and should_yield():
                            raise RoutingScanYielded("routing check yielded to a waiting caller")
                        blockers.extend(self._operation_stream_blockers(descriptor, timing)[0])
                finally:
                    self._routing_scan_revision.value = previous_scan_rev
            self._save_routing_memo(streams, warmed)
            timing["operation_streams_ns"] += time.monotonic_ns() - started
        return tuple(
            sorted(
                blockers,
                key=lambda item: (
                    str(item["stream_id"]),
                    str(item["attempt_kind"]),
                    str(item["correlation_id"]),
                ),
            )
        )

    @staticmethod
    def _clone_routing_status(template: Mapping[str, Any]) -> dict[str, Any]:
        cloned = dict(template)
        cloned["blockers"] = [dict(item) for item in template.get("blockers", ())]
        cloned["observed_at_ns"] = str(max(time.time_ns(), 1))
        return cloned

    def _prefix_verified_through(
        self, stream_id: str, revision: Any, sequence: int, head_hash: str | None = None,
    ) -> bool:
        if revision is None or sequence < 1:
            return False
        windows = self.context_checkpoint_store.history_windows
        with windows.lock:
            prefix = windows.prefixes.get((stream_id, 1))
        if prefix is None or prefix.revision != revision or prefix.last_sequence < sequence:
            return False
        if head_hash is not None and prefix.last_sequence == sequence and prefix.head_hash != head_hash:
            return False
        return True

    def _try_cached_routing_status(
        self,
        session: SessionIdentity,
        stream_id: str,
        policy_sha256: str,
        system_prompt_sha256: str,
        revision: Any,
        session_sequence: int,
        session_head_hash: str | None,
        ops_digest: str | None,
        timing: dict[str, int] | None,
    ) -> dict[str, Any] | None:
        if revision is None or session_sequence < 1:
            return None
        with self._routing_status_lock:
            entry = self._routing_status_cache.get(stream_id)
        if entry is None:
            return None
        if (
            entry.revision != revision
            or entry.session_sequence != session_sequence
            or entry.session_head_hash != session_head_hash
            or entry.policy_sha256 != policy_sha256
            or entry.system_prompt_sha256 != system_prompt_sha256
        ):
            return None
        if not self._prefix_verified_through(stream_id, revision, session_sequence, session_head_hash):
            return None
        if entry.rebind_required:
            if entry.operation_streams > 0:
                with self._routing_blocker_lock:
                    if not self._routing_blocker_memo or self._routing_blocker_memo_revision != revision:
                        return None
            if ops_digest is None:
                rev2, seq2, head2, ops_digest = self.store.session_routing_fingerprint(
                    session, include_operations=True,
                )
                if rev2 != revision or seq2 != session_sequence or head2 != session_head_hash:
                    return None
            if entry.ops_digest != ops_digest:
                return None
        with self._routing_status_lock:
            if self._routing_status_cache.get(stream_id) is entry:
                self._routing_status_cache.move_to_end(stream_id)
        if timing is not None:
            timing.update(
                streams_read=0,
                events_read=0,
                operation_streams_ns=0,
                operation_streams=entry.operation_streams,
                session_stream_ns=0,
                policy_events_ns=0,
                stream_listing_ns=0,
                records_used=0,
            )
        return self._clone_routing_status(entry.payload)

    def _store_routing_status_cache(
        self,
        session: SessionIdentity,
        *,
        stream_id: str,
        revision: Any,
        session_sequence: int,
        session_head_hash: str | None,
        ops_digest: str | None,
        policy_sha256: str,
        system_prompt_sha256: str,
        rebind_required: bool,
        operation_streams: int,
        result: Mapping[str, Any],
    ) -> bool:
        if revision is None or session_sequence < 1:
            return False
        rev_after, seq_after, head_after, ops_after = self.store.session_routing_fingerprint(
            session, include_operations=rebind_required,
        )
        if (
            rev_after == revision
            and seq_after == session_sequence
            and head_after == session_head_hash
            and (not rebind_required or ops_after == ops_digest)
            and self._prefix_verified_through(stream_id, revision, session_sequence, session_head_hash)
        ):
            entry = _RoutingStatusCacheEntry(
                revision=revision,
                session_sequence=session_sequence,
                session_head_hash=session_head_hash,
                ops_digest=ops_after if rebind_required else None,
                policy_sha256=policy_sha256,
                system_prompt_sha256=system_prompt_sha256,
                rebind_required=rebind_required,
                operation_streams=operation_streams,
                payload=self._clone_routing_status(result),
            )
            with self._routing_status_lock:
                self._routing_status_cache[stream_id] = entry
                self._routing_status_cache.move_to_end(stream_id)
                while len(self._routing_status_cache) > MAX_ROUTING_STATUS_CACHE:
                    self._routing_status_cache.popitem(last=False)
            return True
        return False

    def _compute_stale_routing_policy_status(
        self,
        session: SessionIdentity,
        events: tuple[HarnessEvent, ...],
        *,
        stream_id: str,
        policy_events_ns: int,
        timing: dict[str, int] | None,
        should_yield: Callable[[], bool] | None,
        revision: Any,
        session_sequence: int,
        session_head_hash: str | None,
        ops_digest: str | None,
        current_policy: dict[str, Any],
        current_policy_sha256: str,
        system_prompt_sha256: str,
    ) -> tuple[dict[str, Any], bool]:
        session_stream_ns = 0
        session_blockers: tuple[dict[str, Any], ...] | None = None
        snapshot_receipt = getattr(events, "verified_receipt", None)
        memo_hit = None
        if revision is not None and session_sequence >= 1:
            self._sync_routing_blocker_memo_revision(revision)
            if (
                snapshot_receipt == (revision, session_sequence, session_head_hash)
                and self._prefix_verified_through(stream_id, revision, session_sequence, session_head_hash)
            ):
                with self._routing_blocker_lock:
                    memo = self._routing_blocker_memo.get(stream_id)
                if (
                    memo is not None
                    and len(memo) == 4
                    and memo[0] == (session_sequence, session_head_hash)
                    and memo[3] == revision
                ):
                    memo_hit = memo[2]
        if memo_hit is not None:
            session_blockers = memo_hit
        else:
            # An actual upgrade still needs all paused/unfinished attempts;
            # a bounded working selection cannot decide those blockers.
            session_started = time.monotonic_ns()
            # Source266: every event the blocker fold reads, in the same verified prefix, not the whole history.
            events, _head = self.context_checkpoint_store.history_windows.read_policy_snapshot(
                stream_id, every=ROUTING_BLOCKER_EVENT_TYPES, should_yield=should_yield)
            session_stream_ns = time.monotonic_ns() - session_started
            snapshot_receipt = getattr(events, "verified_receipt", None)
            session_blockers = _routing_policy_rebind_blockers(events)
            if (
                revision is not None
                and session_sequence >= 1
                and snapshot_receipt == (revision, session_sequence, session_head_hash)
                and self.store.context_history_revision() == revision
            ):
                self._sync_routing_blocker_memo_revision(revision)
                with self._routing_blocker_lock:
                    if self._routing_blocker_memo_revision == revision:
                        self._routing_blocker_memo[stream_id] = (
                            (session_sequence, session_head_hash),
                            0,
                            session_blockers,
                            revision,
                        )
                        self._routing_blocker_memo.move_to_end(stream_id)
                        while len(self._routing_blocker_memo) > MAX_ROUTING_BLOCKER_MEMO:
                            self._routing_blocker_memo.popitem(last=False)
        system = _latest_payload(events, "context.system")
        routing = _latest_payload(events, "routing.policy.bound")
        system_matches = (
            system is not None and system.get("content") == self.system_prompt
        )
        exact_policy_match = bool(
            routing is not None
            and routing.get("policy_sha256") == current_policy_sha256
            and routing.get("policy") == current_policy
        )
        rebind_required = not exact_policy_match
        timing = {} if timing is None else timing
        timing.update(
            streams_read=0, events_read=0, operation_streams_ns=0, operation_streams=0,
            session_stream_ns=session_stream_ns, policy_events_ns=policy_events_ns, stream_listing_ns=0,
        )
        blockers = (
            self._session_routing_policy_blockers(
                session,
                events,
                timing=timing,
                should_yield=should_yield,
                session_blockers=session_blockers,
            )
            if rebind_required
            else []
        )
        result = {
            "session_id": session.session_id,
            "status": (
                "current"
                if exact_policy_match and system_matches
                else "rebind_ready"
                if system_matches and routing is not None and not blockers
                else "blocked"
            ),
            "persisted_policy_sha256": (
                None if routing is None else routing.get("policy_sha256")
            ),
            "current_policy_sha256": current_policy_sha256,
            "exact_policy_match": exact_policy_match,
            "system_policy_match": system_matches,
            "rebind_required": rebind_required,
            "rebind_allowed": bool(
                rebind_required and system_matches and routing is not None and not blockers
            ),
            "blockers": list(blockers),
            "snapshot_only": True,
            "observed_at_ns": str(max(time.time_ns(), 1)),
        }
        verified_cached = (
            snapshot_receipt == (revision, session_sequence, session_head_hash)
            and self._store_routing_status_cache(
                session,
                stream_id=stream_id,
                revision=revision,
                session_sequence=session_sequence,
                session_head_hash=session_head_hash,
                ops_digest=ops_digest,
                policy_sha256=current_policy_sha256,
                system_prompt_sha256=system_prompt_sha256,
                rebind_required=rebind_required,
                operation_streams=timing.get("operation_streams", 0),
                result=result,
            )
        )
        return result, verified_cached

    def session_routing_policy_status(
        self, session: SessionIdentity, *, timing: dict[str, int] | None = None,
        should_yield: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Project the exact persisted/current policy boundary without mutating it."""

        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")

        stream_id = session_stream_id(session)
        current_policy = self.routing_policy.as_dict()
        current_policy_sha256 = self.routing_policy.policy_sha256
        system_prompt_sha256 = hashlib.sha256(self.system_prompt.encode("utf-8")).hexdigest()
        mismatch_retries = 0

        while True:
            # Fast immutable-revision cache lookup before reading any event payloads.
            # Avoid opening a SQLite connection at all on a cold cache miss.
            with self._routing_status_lock:
                cached_entry = self._routing_status_cache.get(stream_id)
            if cached_entry is not None:
                revision, session_sequence, session_head_hash, ops_digest = (
                    self.store.session_routing_fingerprint(
                        session, include_operations=cached_entry.rebind_required,
                    )
                )
                cached = self._try_cached_routing_status(
                    session,
                    stream_id,
                    current_policy_sha256,
                    system_prompt_sha256,
                    revision,
                    session_sequence,
                    session_head_hash,
                    ops_digest,
                    timing,
                )
                if cached is not None:
                    return cached

            # This is a frequent UI read, not a request to replay lifetime bodies
            # under one SQLite transaction. The existing history window verifies
            # the entire canonical prefix in short pages and retains latest policy
            # events. Its guarded proof cache never substitutes for source hashes.
            policy_started = time.monotonic_ns()  # Source220: the verified prefix read, in pages.
            events = self.context_checkpoint_store.history_windows.read_policy_events(
                stream_id, should_yield=should_yield)  # sw28: a caller's deadline ends it early.
            policy_events_ns = time.monotonic_ns() - policy_started
            if not events:
                return {
                    "session_id": session.session_id,
                    "status": "uninitialized",
                    "observed_at_ns": str(max(time.time_ns(), 1)),
                    "persisted_policy_sha256": None,
                    "current_policy_sha256": current_policy_sha256,
                    "exact_policy_match": False,
                    "rebind_required": False,
                    "rebind_allowed": False,
                    "blockers": [],
                    "snapshot_only": True,
                }

            candidate = _latest_payload(events, "routing.policy.bound")
            exact_candidate = bool(
                candidate is not None
                and candidate.get("policy_sha256") == current_policy_sha256
                and candidate.get("policy") == current_policy
            )
            if exact_candidate:
                system = _latest_payload(events, "context.system")
                system_matches = (
                    system is not None and system.get("content") == self.system_prompt
                )
                local_timing = {} if timing is None else timing
                local_timing.update(
                    streams_read=0, events_read=0, operation_streams_ns=0, operation_streams=0,
                    session_stream_ns=0, policy_events_ns=policy_events_ns, stream_listing_ns=0,
                )
                result = {
                    "session_id": session.session_id,
                    "status": "current" if system_matches else "blocked",
                    "persisted_policy_sha256": candidate.get("policy_sha256"),
                    "current_policy_sha256": current_policy_sha256,
                    "exact_policy_match": True,
                    "system_policy_match": system_matches,
                    "rebind_required": False,
                    "rebind_allowed": False,
                    "blockers": [],
                    "snapshot_only": True,
                    "observed_at_ns": str(max(time.time_ns(), 1)),
                }
                # Use the exact verified receipt from this read_policy_events snapshot; never
                # pair an older snapshot with a newer head from the shared prefix LRU.
                receipt = getattr(events, "verified_receipt", None)
                if receipt is not None:
                    rev_snap, seq_snap, head_snap = receipt
                    self._store_routing_status_cache(
                        session,
                        stream_id=stream_id,
                        revision=rev_snap,
                        session_sequence=seq_snap,
                        session_head_hash=head_snap,
                        ops_digest=None,
                        policy_sha256=current_policy_sha256,
                        system_prompt_sha256=system_prompt_sha256,
                        rebind_required=False,
                        operation_streams=0,
                        result=result,
                    )
                return result

            # Stale/blocked session: coalesce concurrent callers across both the session
            # blocker read (read_policy_snapshot every=...) and operation-stream blocker scan.
            rev_ops, seq_ops, head_ops, ops_digest = (
                self.store.session_routing_fingerprint(session, include_operations=True)
            )
            cached = self._try_cached_routing_status(
                session,
                stream_id,
                current_policy_sha256,
                system_prompt_sha256,
                rev_ops,
                seq_ops,
                head_ops,
                ops_digest,
                timing,
            )
            if cached is not None:
                return cached

            if rev_ops is None or seq_ops < 1:
                result, _verified = self._compute_stale_routing_policy_status(
                    session,
                    events,
                    stream_id=stream_id,
                    policy_events_ns=policy_events_ns,
                    timing=timing,
                    should_yield=should_yield,
                    revision=rev_ops,
                    session_sequence=seq_ops,
                    session_head_hash=head_ops,
                    ops_digest=None,
                    current_policy=current_policy,
                    current_policy_sha256=current_policy_sha256,
                    system_prompt_sha256=system_prompt_sha256,
                )
                return result

            flight_key = (
                stream_id,
                rev_ops,
                seq_ops,
                head_ops,
                ops_digest,
                current_policy_sha256,
                system_prompt_sha256,
            )
            leader = False
            with self._routing_status_lock:
                flight = self._routing_status_flights.get(flight_key)
                if flight is None:
                    flight = _RoutingStatusFlight(stream_id=stream_id)
                    self._routing_status_flights[flight_key] = flight
                    leader = True

            if leader:
                mismatch_result: dict[str, Any] | None = None
                try:
                    cached = self._try_cached_routing_status(
                        session,
                        stream_id,
                        current_policy_sha256,
                        system_prompt_sha256,
                        rev_ops,
                        seq_ops,
                        head_ops,
                        ops_digest,
                        timing,
                    )
                    if cached is not None:
                        flight.result = cached
                        flight.operation_streams = (
                            0 if timing is None else timing.get("operation_streams", 0)
                        )
                        return cached
                    local_timing: dict[str, int] = {}
                    result, verified_cached = self._compute_stale_routing_policy_status(
                        session,
                        events,
                        stream_id=stream_id,
                        policy_events_ns=policy_events_ns,
                        timing=local_timing,
                        should_yield=should_yield,
                        revision=rev_ops,
                        session_sequence=seq_ops,
                        session_head_hash=head_ops,
                        ops_digest=ops_digest,
                        current_policy=current_policy,
                        current_policy_sha256=current_policy_sha256,
                        system_prompt_sha256=system_prompt_sha256,
                    )
                    if not verified_cached:
                        # History or operation streams moved while this scan ran.
                        # Never publish an unverified/mismatched result to followers.
                        mismatch_result = result
                        if timing is not None:
                            timing.update(local_timing)
                        raise _RoutingStatusFingerprintChanged()
                    if timing is not None:
                        timing.update(local_timing)
                    flight.result = result
                    flight.operation_streams = local_timing.get("operation_streams", 0)
                    return self._clone_routing_status(result)
                except _RoutingStatusFingerprintChanged as exc:
                    flight.error = exc
                    if should_yield is not None and should_yield():
                        raise RoutingScanYielded(
                            "routing check yielded while history advanced"
                        ) from None
                    mismatch_retries += 1
                    if mismatch_retries <= 4:
                        continue
                    assert mismatch_result is not None
                    return self._clone_routing_status(mismatch_result)
                except BaseException as exc:
                    flight.error = exc
                    raise
                finally:
                    with self._routing_status_lock:
                        if self._routing_status_flights.get(flight_key) is flight:
                            del self._routing_status_flights[flight_key]
                    flight.done.set()

            if should_yield is not None and should_yield():
                raise RoutingScanYielded(
                    "routing check yielded while another check of this agent ran"
                )
            while not flight.done.wait(timeout=0.05):
                if should_yield is not None and should_yield():
                    raise RoutingScanYielded(
                        "routing check yielded while another check of this agent ran"
                    )
            if should_yield is not None and should_yield():
                raise RoutingScanYielded(
                    "routing check yielded while another check of this agent ran"
                )

            if flight.error is not None:
                if isinstance(
                    flight.error,
                    (HistoryCheckUnfinished, RoutingScanYielded, _RoutingStatusFingerprintChanged),
                ):
                    continue
                raise flight.error

            if timing is not None:
                timing.update(
                    streams_read=0,
                    events_read=0,
                    operation_streams_ns=0,
                    operation_streams=flight.operation_streams,
                    session_stream_ns=0,
                    policy_events_ns=policy_events_ns,
                    stream_listing_ns=0,
                    records_used=0,
                )
            return self._clone_routing_status(flight.result)

    def rebind_session_routing_policy(
        self,
        session: SessionIdentity,
        *,
        expected_previous_policy_sha256: str,
        command_id: str,
        observed_at_ns: int,
        should_yield: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Explicitly advance one idle persisted session to this runtime policy.

        This is intentionally not a startup migration.  It holds the session
        execution lease used by chat and new operation start, probes each
        exact-session operation stream for a live executor without retaining
        one descriptor per historical stream, checks the exact old policy
        head, and refuses paused or receipt-indeterminate attempts.
        """

        self._require_running()
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        expected_previous_policy_sha256 = _validate_policy_sha256(
            expected_previous_policy_sha256,
            "expected_previous_policy_sha256",
        )
        command_id = _validate_command_id(command_id)
        if (
            isinstance(observed_at_ns, bool)
            or not isinstance(observed_at_ns, int)
            or observed_at_ns < 1
        ):
            raise ValueError("observed_at_ns must be a positive integer")

        stream_id = session_stream_id(session)
        try:
            lease = self.store.acquire_execution_lease(stream_id)
        except HarnessExecutionLeaseUnavailable as exc:
            raise RoutingPolicyRebindBlocked(
                "session still has an active model executor"
            ) from exc
        try:
            session_started = time.monotonic_ns()
            # Source266: the policies, the rebind receipts, the blocker events and the head, in one verified prefix.
            events, head = self.context_checkpoint_store.history_windows.read_policy_snapshot(
                stream_id, every=ROUTING_BLOCKER_EVENT_TYPES | {"routing.policy.rebound"}, head=True)
            session_stream_ns = time.monotonic_ns() - session_started
            if not events:
                raise RoutingPolicyRebindConflict(
                    "routing-policy rebind requires an existing session"
                )
            system = _latest_payload(events, "context.system")
            if system is None or system.get("content") != self.system_prompt:
                raise RoutingPolicyRebindConflict(
                    "session system policy does not match this runtime"
                )
            current_policy = self.routing_policy.as_dict()
            current_policy_sha256 = self.routing_policy.policy_sha256
            routing = _latest_payload(events, "routing.policy.bound")
            if routing is None:
                raise RoutingPolicyRebindConflict(
                    "session has no durable routing policy binding"
                )

            prior_rebind = next(
                (
                    event
                    for event in reversed(events)
                    if event.event_type == "routing.policy.rebound"
                    and event.payload.get("command_id") == command_id
                ),
                None,
            )
            if prior_rebind is not None:
                payload = prior_rebind.payload
                if (
                    payload.get("previous_policy_sha256")
                    != expected_previous_policy_sha256
                    or payload.get("policy_sha256") != current_policy_sha256
                    or payload.get("observed_at_ns") != observed_at_ns
                ):
                    raise RoutingPolicyRebindConflict(
                        "routing-policy rebind command was reused with different input"
                    )
                if (
                    routing.get("policy_sha256") != current_policy_sha256
                    or routing.get("policy") != current_policy
                ):
                    raise RoutingPolicyRebindConflict(
                        "routing policy changed after the recorded rebind"
                    )
                return {
                    "session_id": session.session_id,
                    "status": "rebound",
                    "changed": True,
                    "replayed": True,
                    "previous_policy_sha256": expected_previous_policy_sha256,
                    "policy_sha256": current_policy_sha256,
                    "event_id": prior_rebind.event_id,
                    "event_sequence": prior_rebind.sequence,
                }

            if (
                routing.get("policy_sha256") == current_policy_sha256
                and routing.get("policy") == current_policy
            ):
                if expected_previous_policy_sha256 != current_policy_sha256:
                    raise RoutingPolicyRebindConflict(
                        "session is already current and the expected previous policy is stale"
                    )
                return {
                    "session_id": session.session_id,
                    "status": "already_current",
                    "changed": False,
                    "replayed": False,
                    "previous_policy_sha256": current_policy_sha256,
                    "policy_sha256": current_policy_sha256,
                    "event_id": None,
                    "event_sequence": None,
                }
            if routing.get("policy_sha256") != expected_previous_policy_sha256:
                raise RoutingPolicyRebindConflict(
                    "expected previous routing policy does not match the durable head"
                )
            if observed_at_ns < head.occurred_at_ns:
                raise RoutingPolicyRebindConflict(
                    "routing-policy rebind observation predates the durable stream head"
                )
            listing_started = time.monotonic_ns()  # Source220: both listings are timed.
            operation_streams = self._session_operation_streams(session)
            lease_started = time.monotonic_ns()
            listing_ns = lease_started - listing_started
            # The session lease blocks new execution and inactive controls. Source266: each operation stream is then
            # proved idle without taking its lease or writing its lock file, 256 streams per guard.
            for start in range(0, len(operation_streams), 256):
                if should_yield is not None and should_yield():
                    raise RoutingScanYielded("routing rebind yielded to a waiting caller")
                try:
                    busy = self.store.probe_execution_leases(
                        [descriptor.stream_id for descriptor in operation_streams[start:start + 256]])
                except OSError as exc:
                    if exc.errno in {errno.EMFILE, errno.ENFILE}:
                        raise RoutingPolicyRebindBlocked(
                            "operation stream executor fence exceeded open-file capacity"
                        ) from exc
                    raise
                if busy is not None:
                    raise RoutingPolicyRebindBlocked("operation stream still has an active executor: " + busy)
            lease_probe_ns = time.monotonic_ns() - lease_started
            listing_started = time.monotonic_ns()
            confirmed_streams = self._session_operation_streams(session)
            listing_ns += time.monotonic_ns() - listing_started
            if tuple(item.stream_id for item in confirmed_streams) != tuple(
                item.stream_id for item in operation_streams
            ):
                raise RoutingPolicyRebindBlocked(
                    "session operation stream set changed during routing-policy rebind"
                )
            # Fully verify every stream, but retain only one operation's
            # events at a time instead of the root's entire operation history.
            # Keep the global observation check before reporting any blockers.
            latest_operation_head = 0
            blockers = list(_routing_policy_rebind_blockers(events))
            timing = {"streams_read": 0, "events_read": 0, "operation_streams_ns": 0, "stream_listing_ns": listing_ns}
            scan_started = time.monotonic_ns()
            warmed = self._warm_routing_memo(confirmed_streams, timing)  # Source261
            scan_rev = None if warmed is None else warmed[0]
            previous_scan_rev = getattr(self._routing_scan_revision, "value", _UNSET_SCAN_REVISION)
            self._routing_scan_revision.value = scan_rev
            try:
                for descriptor in confirmed_streams:
                    if should_yield is not None and should_yield():
                        raise RoutingScanYielded("routing rebind yielded to a waiting caller")  # Source266
                    # Source214: a stream whose head is unchanged since the status scan is not read and folded again.
                    stream_blockers, head_at_ns = self._operation_stream_blockers(descriptor, timing)
                    latest_operation_head = max(latest_operation_head, head_at_ns)
                    blockers.extend(stream_blockers)
            finally:
                self._routing_scan_revision.value = previous_scan_rev
            if scan_rev is not None and self.store.context_history_revision() != scan_rev:
                self._sync_routing_blocker_memo_revision(None)
                raise RoutingPolicyRebindBlocked("history changed during routing-policy rebind")
            self._save_routing_memo(confirmed_streams, warmed)
            timing["operation_streams_ns"] = time.monotonic_ns() - scan_started
            self._log_routing_scan("rebind", session, session_stream_ns, lease_probe_ns, timing, len(confirmed_streams))
            if observed_at_ns < latest_operation_head:
                raise RoutingPolicyRebindConflict(
                    "routing-policy rebind observation predates an operation stream head"
                )
            blockers = sorted(
                blockers,
                key=lambda item: (
                    str(item["stream_id"]),
                    str(item["attempt_kind"]),
                    str(item["correlation_id"]),
                ),
            )
            if blockers:
                summary = ", ".join(
                    f"{item['stream_kind']}:{item['stream_id']}:"
                    f"{item['attempt_kind']}/{item['correlation_id']}={item['state']}"
                    for item in blockers
                )
                raise RoutingPolicyRebindBlocked(
                    "routing-policy rebind requires every model attempt to be terminal: "
                    + summary
                )

            correlation_id = _hash_id(
                "routing-rebind", session.session_id, command_id
            )
            appended = self.store.append_command(
                command_id=command_id,
                command={
                    "command_name": "session.routing-policy.rebind",
                    "session_id": session.session_id,
                    "expected_previous_policy_sha256": (
                        expected_previous_policy_sha256
                    ),
                    "policy_sha256": current_policy_sha256,
                    "observed_at_ns": observed_at_ns,
                },
                stream_id=stream_id,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id=correlation_id,
                events=(
                    HarnessEventSpec(
                        "routing.policy.rebound",
                        {
                            "command_id": command_id,
                            "previous_policy_sha256": (
                                expected_previous_policy_sha256
                            ),
                            "policy_sha256": current_policy_sha256,
                            "observed_at_ns": observed_at_ns,
                        },
                        occurred_at_ns=observed_at_ns,
                    ),
                    HarnessEventSpec(
                        "routing.policy.bound",
                        {
                            "policy_sha256": current_policy_sha256,
                            "policy": current_policy,
                            "previous_policy_sha256": (
                                expected_previous_policy_sha256
                            ),
                            "rebind_command_id": command_id,
                        },
                        occurred_at_ns=observed_at_ns,
                    ),
                ),
            )
            rebound = next(
                event
                for event in appended
                if event.event_type == "routing.policy.rebound"
            )
            self.debug_log.emit(
                level="INFO",
                event_type="harness.routing.policy.rebound",
                component="harness.runtime",
                message="Persisted session routing policy explicitly rebound",
                correlation={
                    "session_id": session.session_id,
                    "command_id": command_id,
                    "correlation_id": correlation_id,
                },
                details={
                    "previous_policy_sha256": expected_previous_policy_sha256,
                    "policy_sha256": current_policy_sha256,
                    "event_id": rebound.event_id,
                    "event_sequence": rebound.sequence,
                },
                outcome="rebound",
                durable=True,
            )
            return {
                "session_id": session.session_id,
                "status": "rebound",
                "changed": True,
                "replayed": False,
                "previous_policy_sha256": expected_previous_policy_sha256,
                "policy_sha256": current_policy_sha256,
                "event_id": rebound.event_id,
                "event_sequence": rebound.sequence,
            }
        finally:
            lease.close()

    @staticmethod
    def _summary_facts(report, started):
        """Counts and a reason for the log; never conversation text."""
        return {"reason": report.get("reason"), "elapsed_ms": round((time.monotonic() - started) * 1000),
                "quote_count": report.get("quote_count"), "new_quotes": report.get("new_quotes"),
                "skipped_quotes": report.get("skipped_quotes", {}), "output_chars": report.get("output_chars")}

    def _checkpoint_summarizer(self, executor, session, request_id, cancellation, on_stream_event):
        if getattr(executor, 'native_tool_owner', None) is not False or getattr(executor, 'own_tools_only', False):
            return None
        from .context_semantic_memory import summarize
        signal = _CombinedCancellationSignal(cancellation, self._shutdown_signal)
        def preserve(events, parent, budget):
            if signal.is_set():
                raise_model_cancellation(signal)
            attempt, notify = self._summary_retry.begin(session.session_id,
                (executor.route, getattr(executor, 'context_tokens', None)))
            if attempt is None:
                if notify:
                    if on_stream_event is not None:
                        on_stream_event(activity_event(activity_id='context-summary', kind='model',
                            status='completed', label='Optional quote memory cooling down; '
                            'exact checkpoints and archive remain available'))
                    try:
                        self.debug_log.emit(
                            level="INFO", event_type="harness.context.summary.skipped",
                            component="harness.runtime",
                            message="Optional quote memory skipped after repeated failures.",
                            correlation={"request_id": request_id, "session_id": session.session_id},
                            details={"reason": "repeated_failure", "retry_after_seconds": 1800},
                            outcome="degraded", durable=True)
                    except Exception as log_exc:
                        logger.error("context summary cooldown logging failed: %s",
                                     type(log_exc).__name__)
                return None
            report, started = {}, time.monotonic()
            try:
                summary = summarize(self, executor, events, parent, budget,
                    session=session, request_id=request_id, cancellation=signal,
                    on_stream_event=on_stream_event, report=report)
                self._summary_retry.succeeded(attempt)
                try:
                    self.debug_log.emit(
                        level="INFO", event_type="harness.context.summary.completed",
                        component="harness.runtime", message="Conversation quote memory was updated.",
                        correlation={"request_id": request_id, "session_id": session.session_id},
                        details=self._summary_facts(report, started), outcome="completed", durable=True)
                except Exception as log_exc:
                    logger.error("context summary success logging failed: %s", type(log_exc).__name__)
                return summary
            except ModelExecutionCancelled:
                raise
            except Exception as exc:
                if signal.is_set():
                    raise
                # Failed ownership/accounting is not a bad summary. Do not
                # issue the chat request while provider cleanup is unconfirmed.
                if isinstance(exc, ModelProviderError) and exc.code in {
                    'cli_cleanup_failed', 'resource_release_failed',
                    'provider_quota_settlement_failed',
                }:
                    raise
                self._summary_retry.failed(attempt)
                # Memory is an aid, not an admission gate. No unverified quote is
                # kept; the projector retains prior verified quotes or the exact
                # deterministic checkpoint, and the turn continues.
                if on_stream_event is not None:
                    on_stream_event(activity_event(activity_id='context-summary', kind='model',
                        status='failed', label='Optional quote memory unavailable; '
                        'exact checkpoints and archive remain available'))
                try:
                    self.debug_log.emit(
                        level="WARNING",
                        event_type="harness.context.summary.failed",
                        component="harness.runtime",
                        message="Conversation quote memory was not updated.",
                        correlation={"request_id": request_id, "session_id": session.session_id},
                        details={"exception_type": type(exc).__name__, "error_code": getattr(exc, "code", None),
                                 **self._summary_facts(report, started)},
                        outcome="degraded",
                        durable=True,
                    )
                except Exception as log_exc:
                    logger.error("context summary fallback logging failed: %s",
                                 type(log_exc).__name__)
                return None
        return preserve

    def _saved_chat_ceiling(self):
        """The chat output ceiling for a new turn: the saved one when this server reads settings live (None: the
        automatic allowance), else the value this runtime was built with. An unusable saved text keeps that value."""
        return saved_chat_ceiling(self.chat_max_output_tokens)

    def _resumed_chat_history(self, stream_id, request_id, head, read_bytes):
        from .context_checkpoint import ContextCheckpointIntegrityError, NEW_CHAT_EVENT, NEW_CHAT_INPUT_EVENT_TYPES

        # Inspect later events in the same snapshot, without moving the saved selection.
        with self.store.read_snapshot():
            anchor = self.store.read_event_by_hash(stream_id, head)
            if anchor is None:
                raise ContextCheckpointIntegrityError("bound chat history head is missing")
            cursor = anchor.sequence
            while True:
                page = self.store.read_stream_page(stream_id, after_sequence=cursor, limit=256)
                if any(event.correlation_id != request_id and (
                    event.event_type in NEW_CHAT_INPUT_EVENT_TYPES or event.event_type == NEW_CHAT_EVENT
                    or "conversation_state" in event.payload
                ) for event in page.events):
                    raise IndeterminateModelAttempt("paused chat routing differs from its durable binding")
                if not page.has_more:
                    break
                cursor = page.next_sequence
            return self.context_checkpoint_store.read_chat_window(stream_id, max_bytes=read_bytes, head_hash=head)

    def _turn_history(self, executor, stream_id, request_id, prior_routing, resuming):
        limits = context_limits(executor)
        saved = (prior_routing or {}).get("context_budget") or {}
        if resuming:
            setting = saved.get("chat_history_budget")  # None is an older turn with the original dispatch policy.
            limits = limits._replace(limit=saved.get("effective_tokens", limits.limit),
                                     bytes_per_token=saved.get("bytes_per_token", limits.bytes_per_token))
            read_bytes = saved.get("history_read_bytes", DEFAULT_READ_BYTES)
            if type(read_bytes) is not int or not DEFAULT_READ_BYTES <= read_bytes <= 2 * MAX_ROUTED_PROMPT_BYTES:
                raise IndeterminateModelAttempt("paused chat history read budget is invalid")
        else:
            setting = saved_history_budget()
            read_bytes = DEFAULT_READ_BYTES
        head = saved.get("history_head_hash") if resuming else None
        if head is not None:
            events = self._resumed_chat_history(stream_id, request_id, head, read_bytes)
        elif read_bytes == DEFAULT_READ_BYTES:
            events = self.context_checkpoint_store.read_chat_window(stream_id)
        else:
            events = self.context_checkpoint_store.read_chat_window(stream_id, max_bytes=read_bytes)
        mode = saved.get("chat_earlier_tool_results", "off") if resuming else saved_earlier_tool_results()
        return events, limits, setting, read_bytes, mode

    def _earlier_tool_history(self, context, events, mode, lookup, binding, projector, target, prior_routing):
        from .chat_tool_history import project_tool_history
        saved = (prior_routing or {}).get("context_budget") or {}
        artifact = saved.get("tool_reference_artifact")
        frozen = json.loads(self.artifacts.read(ImmutableHarnessArtifact(**artifact))) if artifact else []
        projected, counts = project_tool_history(context, events, mode=mode,
            lookup=None if lookup is None else lambda turn: lookup(turn, binding),
            cap=saved.get("history_ceiling_bytes", getattr(projector, "max_bytes", None)),
            target=saved.get("working_target_bytes", target),
            checkpointed=bool(getattr(projector, "history_head_hash", None)), frozen=frozen if prior_routing else None)
        lines = counts.pop("reference_lines", None)
        if lines:
            if not prior_routing:
                authorized = getattr(lookup, "authorized", None)
                if authorized and not authorized():
                    return context, {"chat_earlier_tool_results": mode, "tool_references": 0}
                try:
                    artifact = self.artifacts.put_bytes(json.dumps(lines).encode(),
                        media_type="application/vnd.agent-rocko.chat-tool-references+json").as_dict()
                except (OSError, ValueError):
                    return context, {"chat_earlier_tool_results": mode, "tool_references": 0}
            counts["tool_reference_artifact"] = artifact
        return projected, counts

    def _history_for_projector(self, stream_id, events, projector):
        # Event payloads include receipts and other non-message data. Keep the legacy read on
        # legacy budgets. Only revisit a truncated tail when a larger projection can use it.
        read_bytes = projector.history_read_bytes
        if read_bytes > DEFAULT_READ_BYTES and getattr(events, "truncated", False):
            events = self.context_checkpoint_store.read_chat_window(stream_id, max_bytes=read_bytes)
        return events, getattr(events, "read_bytes", None) or read_bytes

    @staticmethod
    def _history_receipt(executor, limits, setting, read_bytes, projector, target, events, tool_counts):
        cap = getattr(projector, "max_bytes", None)
        source = getattr(events, "sources", ())
        return {**context_budget_metadata(executor, limits=limits),
                **(tool_counts if tool_counts["chat_earlier_tool_results"] != "off" else {}),
                "chat_history_budget": setting, "bytes_per_token": limits.bytes_per_token,
                "history_head_hash": getattr(projector, "history_head_hash", None) or (source[0].head_event_hash if source else None),
                "history_minimum_applied": getattr(projector, "history_minimum_applied", False),
                "history_read_bytes": read_bytes, "history_ceiling_bytes": cap, "working_target_bytes": target,
                "checkpoint_at_bytes": checkpoint_bytes(cap, target) if type(projector) is CheckpointAwareContextProjector else None}

    def _chat_allowances(self, executor, *, system_context, retained_events, prior_routing, resuming,
                         task_limit=None, limits=None, chat_tail="", events=None, request_id=None):
        configured = (None if resuming else task_limit if task_limit is not None else self._saved_chat_ceiling())
        initial = self._chat_output_ceiling(executor, system_context=system_context, retained_events=retained_events,
            prior_routing=prior_routing, resuming=resuming, configured=configured, limits=limits,
            chat_tail=chat_tail, events=events, request_id=request_id)
        if resuming:
            limit = (prior_routing or {}).get("chat_output_limit", initial)
            if type(limit) is not int or not initial <= limit <= MAX_REPLY_TOKENS:
                raise IndeterminateModelAttempt("paused chat retry ceiling is invalid")
        else:
            limit = min(configured or MAX_REPLY_TOKENS, output_limit(executor))
        return initial, limit

    def _chat_output_ceiling(self, executor, *, system_context, retained_events,
                             prior_routing=None, resuming=False, configured=..., limits=None,
                             chat_tail="", events=None, request_id=None):
        """Choose once from actual route room, never raise an explicit ceiling.

        This inspects only required input bytes and the ordinary reservation;
        it does not project history, summarize, call a model or commit state.
        Saved turns keep their exact allowance even after startup settings change.
        """
        if resuming:
            if prior_routing is not None and "max_output_tokens" in prior_routing:
                saved = prior_routing["max_output_tokens"]
                if type(saved) is not int or not 1 <= saved <= 32768:
                    raise IndeterminateModelAttempt("paused chat output budget is invalid")
                if saved > output_limit(executor):
                    raise changed_output_limit()
                return saved
            # Old receipts did not record a ceiling. Keep their former default,
            # or an explicitly configured old allowance, instead of upgrading it.
            return min(self.chat_max_output_tokens or 2048, output_limit(executor))
        # A new turn reads the saved "Chat output limit" once, here (harness_settings_live); the routing-bound
        # receipt records what it chose, so a resumed turn keeps it (above) whatever is saved later.
        if configured is ...:
            configured = self._saved_chat_ceiling()
        if configured is not None:
            return min(configured, output_limit(executor))
        limits = context_limits(executor) if limits is None else limits
        if type(self.context_projector) is not CheckpointAwareContextProjector or limits.limit is None:
            return min(2048, output_limit(executor))
        # Automatic budgets can shrink below the former 2K default when the
        # complete role and tool reservation leave less room on a small route.
        # Keep a useful answer floor; explicit ceilings and saved turns above
        # are unchanged. If even the floor cannot fit, normal admission fails.
        ceiling = reply_token_target(executor)  # Source276: by route, not by name.
        floor = min(512, output_limit(executor))
        if ceiling <= floor:
            return ceiling

        def _capacity_for(tokens: int) -> int | None:
            try:
                return self._chat_context_projector(
                    executor, phase="chat", system_context=system_context, max_output_tokens=tokens,
                    limits=limits, history_budget="economy", chat_tail=chat_tail,
                ).max_bytes
            except ModelProviderError as error:
                if error.code != "context_budget_exhausted":
                    raise
                return None

        capacity = _capacity_for(floor)
        if capacity is None:
            return floor
        from .harness_context import _message, _message_bytes
        # Keep exact latest input plus mandatory pins and automatic-checkpoint
        # reserve/notice overhead so selecting an output ceiling never starves
        # hard_ceiling into ContextCapacityError.
        required = sum(_message_bytes(message) for event in retained_events
                       if (message := _message(event)) is not None)
        if events is not None and request_id is not None:
            store_required = max(0, self.context_checkpoint_store.required_chat_bytes(events, request_id)
                                 - MIN_HISTORY_BYTES)
            required = max(required, store_required)

        def _fits_history(max_bytes: int | None) -> bool:
            if max_bytes is None or max_bytes < 4096:
                return False
            if not required:
                return True
            reserve = max(1024, max_bytes // 16)
            return max_bytes - reserve >= required + 1024

        if required:
            need = required + 1024
            min_max_bytes = max(4096, need + 1024)
            if min_max_bytes // 16 > 1024:
                min_max_bytes = (need * 16 + 14) // 15
                while min_max_bytes - max(1024, min_max_bytes // 16) < need:
                    min_max_bytes += 1
        else:
            min_max_bytes = 4096

        headroom = capacity - min(capacity, min_max_bytes)
        allowance = min(ceiling, floor + tokens_for(max(0, headroom), limits.bytes_per_token, round_up=False))
        if allowance <= floor:
            return floor

        # Preserve the existing ceiling / 4K / 2K tier ladder whenever actual
        # projector.max_bytes at that candidate covers the mandatory history minimum.
        candidates = [tier for tier in (ceiling, 4096, 2048) if floor < tier <= allowance]
        if not candidates or allowance < candidates[-1]:
            candidates.append(allowance)
        last_index = len(candidates) - 1
        for index, candidate in enumerate(candidates):
            actual_max_bytes = _capacity_for(candidate)
            if _fits_history(actual_max_bytes):
                return candidate
            if index == last_index and actual_max_bytes is not None and actual_max_bytes < min_max_bytes:
                shortfall = tokens_for(min_max_bytes - actual_max_bytes, limits.bytes_per_token, round_up=True)
                adjusted = candidate - shortfall
                if floor < adjusted < candidate and _fits_history(_capacity_for(adjusted)):
                    return adjusted
        return floor

    def _quote_memory(self, executor, session, request_id, cancellation, on_stream_event):
        """Source208: the optional summarizer and, unless the person chose before-the-reply, its after-reply queue."""
        summarize = self._checkpoint_summarizer(executor, session, request_id, cancellation, on_stream_event)
        from .harness_settings_live import live_env  # The saved setting now (a start-up override still wins).
        if summarize is None or live_env(QUOTE_MEMORY_AFTER_REPLY_ENV, "quote_memory_after_reply") == "0":
            return summarize, None
        deferred = _DeferredQuoteMemory()
        self._quote_memory_jobs[session.session_id] = (deferred, summarize)
        return summarize, deferred

    def _run_deferred_quote_memory(self, session, request_id, *, route=None):
        """Source208: after the reply is saved, the summary this turn's checkpoint queued, committed as its child.
        The summarizer logs its own failures; nothing here can fail the delivered reply."""
        pending = self._quote_memory_jobs.pop(session.session_id, None)
        if pending is None or pending[0].job is None:
            return
        deferred, summarize = pending
        commit, ordered, parent, budget = deferred.job
        # OW30: never spawn a doomed post-turn compaction call while the route is
        # rate-limited/out in model_route_cooling.
        if route is not None:
            try:
                from .model_route_cooling import held_reason
                if held_reason(
                    route.provider_id, route.model, route.endpoint_origin
                ) in ("limit", "rate_limited"):
                    return
            except Exception:
                pass
        outcome, error = None, None
        try:
            memory = summarize(ordered, parent, budget)
            if memory:
                outcome = "committed" if commit(memory) else "did_not_fit"
        except Exception as exc:  # Cancellation or unconfirmed cleanup: the summarizer stopped; the reply stands.
            outcome, error = "stopped", exc
        if outcome is None:
            return  # No usable memory: the summarizer already logged why.
        try:
            self.debug_log.emit(
                level="INFO" if outcome == "committed" else "WARNING",
                event_type="harness.context.summary.after_reply", component="harness.runtime",
                message="Optional quote memory after the reply: " + outcome.replace("_", " ") + ".",
                correlation={"request_id": request_id, "session_id": session.session_id},
                details={"outcome": outcome, **({} if error is None else {
                    "exception_type": type(error).__name__, "error_code": getattr(error, "code", None)})},
                outcome="completed" if outcome == "committed" else "degraded", durable=True)
        except Exception as log_exc:
            logger.error("deferred context summary logging failed: %s", type(log_exc).__name__)

    def _chat_context_projector(self, executor, *, phase, system_context, summarize=None,
                                max_output_tokens=2048, recent_input_bytes=0, deferred_summary=None,
                                limits=None, history_budget="auto", required_history_bytes=MIN_HISTORY_BYTES,
                                chat_tail=""):
        """Budget each new turn for its actual route without shared mutable limits.

        Canonical history and explicit custom projectors are unchanged. Reserve
        output, framing and the advertised tool page before retaining history.
        Byte/token conversion is the same conservative estimate used by the
        mediated tool boundary, not a claim of exact provider tokenization.
        """
        projector = self.context_projector
        if type(projector) is not CheckpointAwareContextProjector:
            return projector
        limits = context_limits(executor) if limits is None else limits
        context_tokens = limits.limit
        overhead = self._routed_prompt(phase, executor, (), system_context=system_context, chat_tail=chat_tail)
        overhead_bytes = overhead.encoded_bytes
        native_tools = getattr(executor, "native_tool_owner", False)
        available, tool_bytes = history_room(limits, native_tools=native_tools, output=max_output_tokens,
                                             instructions=overhead_bytes)
        if available is None:
            available = projector.max_bytes
        measured_count = counted_instructions(executor, limits, overhead, max_output_tokens,
                                              self.model_temperature, available)
        if measured_count is not None:
            available, tool_bytes = history_room(limits, native_tools=native_tools, output=max_output_tokens,
                                                 instructions=overhead_bytes, measured=measured_count)
        if available < MIN_HISTORY_BYTES:
            minimum = minimum_chat_window(limits, native_tools=native_tools, output=max_output_tokens,
                                          instructions=overhead_bytes, measured=measured_count)
            message = window_message(context_tokens, minimum)
            error = ModelProviderError(
                "context_budget_exhausted",
                "This route cannot fit required instructions, tools and answer reserve; "
                "choose a larger loaded context or a narrower role. "
                f"Budget: {message} context={context_tokens} tokens, output={max_output_tokens} tokens, "
                f"instructions={overhead_bytes} bytes, tools={tool_bytes} bytes, "
                f"measured_instructions={measured_count}, history_room={available} bytes.",
            )
            error.chat_window_message = message
            raise error
        cap = projector.max_bytes
        if self._adaptive_history and cap == DEFAULT_CONTEXT_MAX_BYTES and recent_input_bytes > cap // 2:
            cap = min(cap * 3, recent_input_bytes * 2)
        cap = min(cap, available)
        # Preserve both old checkpoint watermarks wherever the old rule wins.
        target = cap if cap > projector.max_bytes else CHAT_WORKING_HISTORY_TARGET_BYTES
        scaled = minimum_applied = False
        if phase == "chat" and (type(history_budget) is int or history_budget == "auto"):
            from .mediated_model_tools import CHAT_HISTORY_MAX_MESSAGES
            from .model_provider import MAX_MODEL_REQUEST_BYTES
            # The base prompt and most recent assistant tool batch both survive rollover.
            # Reserve its share on the wire even when the model has ample token room.
            wire_room = (min(MAX_ROUTED_PROMPT_BYTES, MAX_MODEL_REQUEST_BYTES)
                         - overhead_bytes - tool_bytes - CHAT_HISTORY_MAX_MESSAGES) * 3 // 5
            if history_budget == "auto":
                next_cap = min(max(cap, available * 3 // 5) if self._adaptive_history else cap, wire_room)
                scaled = next_cap != cap
                cap = next_cap
            else:
                bound = min(available, wire_room)
                if not self._adaptive_history:
                    bound = min(bound, projector.max_bytes)
                requested = bytes_for(history_budget, limits.bytes_per_token)
                cap = min(bound, max(requested, MIN_HISTORY_BYTES, required_history_bytes))
                minimum_applied = cap > requested
                scaled = True
            if cap < MIN_HISTORY_BYTES:
                error = ModelProviderError(
                    "context_budget_exhausted",
                    "The routed instructions and tool reservation leave less than 1,024 bytes for chat history.",
                )
                error.chat_window_message = "The routed instructions and tool reservation leave less than 1,024 bytes for chat history."
                raise error
            if scaled:
                target = max(MIN_HISTORY_BYTES, cap * 3 // 4)
        result = CheckpointAwareContextProjector(self.context_checkpoint_store, max_bytes=cap,
            summarize=summarize, deferred_summary=deferred_summary)
        result.working_target_bytes = target
        result.history_minimum_applied = minimum_applied
        result.scaled_history = scaled
        result.history_read_bytes = (max(DEFAULT_READ_BYTES, 2 * min(cap, MAX_ROUTED_PROMPT_BYTES))
                                     if scaled else DEFAULT_READ_BYTES)
        return result

    def _project_bound_chat_history(self, events, *, resuming: bool, saved_budget=None) -> HarnessContextProjection:
        projector = self.context_projector
        if (resuming and type(projector) is CheckpointAwareContextProjector and saved_budget
                and "chat_history_budget" in saved_budget):
            cap = saved_budget.get("history_ceiling_bytes")
            if type(cap) is not int or cap < MIN_HISTORY_BYTES:
                raise IndeterminateModelAttempt("paused chat history budget is invalid")
            projector = CheckpointAwareContextProjector(self.context_checkpoint_store, max_bytes=cap)
            projector.working_target_bytes = saved_budget.get("working_target_bytes")
        context = projector(events)
        try:
            check_chat_history_capacity(context)
        except ContextCapacityError as exc:
            if resuming:
                raise IndeterminateModelAttempt(str(exc)) from exc
            raise
        return context

    def _routed_prompt(
        self,
        phase: str,
        executor: ModelExecutor,
        messages: Sequence[ModelMessage],
        *,
        system_context: str | None = None,
        review_contract: str | None = None,
        chat_tail: str = "",
    ) -> RoutedModelPrompt:
        combined_system_prompt = (
            self.system_prompt
            if system_context is None
            else self.system_prompt + "\n\n" + system_context
        )
        binding = self.routing_policy.bind(
            phase,
            executor.route,
            core_system_prompt=combined_system_prompt,
            review_contract=review_contract,
        )
        normalized = tuple(messages)
        if normalized and (
            normalized[0].role == "system"
            and normalized[0].content == self.system_prompt
        ):
            normalized = (
                ModelMessage("system", combined_system_prompt),
                *normalized[1:],
            )
        else:
            normalized = (
                ModelMessage("system", combined_system_prompt),
                *normalized,
            )
        if chat_tail:
            normalized += (ModelMessage("user", chat_tail),)
        from .model_context_budget import context_limits
        limit = context_limits(executor)[0]
        compact = (type(limit) is int and 0 < limit <= 8192
                   and getattr(getattr(executor, "route", None), "privacy", None) == "local_only")
        return compose_routed_model_prompt(binding, normalized, compact=compact)

    @staticmethod
    def _conversation_state(
        events: Sequence[HarnessEvent], session: SessionIdentity
    ) -> ConversationAuthorityState:
        payload = _latest_state(events, "conversation_state")
        if payload is None:
            raise ModelHarnessRuntimeError(
                "session is missing conversation authority state"
            )
        state = ConversationAuthorityState.from_dict(payload)
        if state.session != session:
            raise ModelHarnessRuntimeError("conversation authority session mismatch")
        return state

    def completed_chat_reply(self, session: SessionIdentity, request_id: str, prompt: str) -> HarnessChatOutcome | None:
        """Read an exact durable user reply without opening a new execution path."""
        prior = self.store.read_correlation(session_stream_id(session), request_id)
        if any(event.event_type == "chat.notification.message" for event in prior):
            return None
        user = _latest_payload(prior, "chat.user.message")
        completed = _latest_payload(prior, "model.execution.completed")
        if user is None or user.get("content") != prompt or completed is None:
            return None
        return self._replay_chat_reply(session, request_id, prior, completed)

    def _replay_chat_reply(self, session, request_id, prior, completed) -> HarnessChatOutcome:
        context = _saved_reply_context(prior)
        self._observe_context_projection(
            context, session_id=session.session_id, operation_id=None,
            request_id=request_id, phase="chat_replay",
        )
        return HarnessChatOutcome(
            session.session_id, request_id, "completed", _completed_chat_result(completed), context, replayed=True,
        )

    @using_primary
    def chat(
        self,
        session: SessionIdentity,
        *,
        request_id: str,
        prompt: str,
        system_context: str | None = None,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        model_execution: ChatModelExecution | None = None,
        executor: ModelExecutor | None = None,
        recall_memory: Callable[[], str | None] | None = None,
        prepare_context: Callable[[HarnessExecutionLease], str | PreparedChatContext] | None = None,
        persist_system_context: bool = False,
        earlier_tool_results=None,
    ) -> HarnessChatOutcome:
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        from .chat_activity import sequence_stream_events
        on_stream_event = sequence_stream_events(on_stream_event)
        try:
            lease = _chat_execution_lease(self, session)
        except HarnessExecutionLeaseUnavailable as exc:
            raise ModelHarnessRuntimeError(
                "session already has an active model executor" + getattr(exc, "holder", "")
            ) from exc
        try:
            prepared = None
            if prepare_context is not None:
                self._require_running(require_default_worker=executor is None)
                if cancellation is not None and cancellation.is_set():
                    raise_model_cancellation(cancellation)
                context = prepare_context(lease)
                prepared = context if isinstance(context, PreparedChatContext) else None
                system_context = prepared.system_context if prepared is not None else context
            return self._chat_locked(
                session,
                request_id=request_id,
                prompt=prompt,
                system_context=system_context,
                cancellation=cancellation,
                on_stream_event=on_stream_event,
                model_execution=model_execution,
                executor=executor,
                execution_lease=lease,
                recall_memory=recall_memory,
                persist_system_context=persist_system_context,
                prepared=prepared,
                earlier_tool_results=earlier_tool_results,
            )
        finally:
            lease.close()

    def cancel_chat_turn(
        self,
        session: SessionIdentity,
        *,
        request_id: str,
        release_foreground: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        if release_foreground is not None and not callable(release_foreground):
            raise TypeError("foreground release must be callable")
        return self._close_chat_turn(session, request_id=request_id,
                                     release_foreground=release_foreground)

    def expire_paused_chat_turn(self, session: SessionIdentity, *, request_id: str,
                               release_foreground: Callable[[], None]) -> dict[str, Any]:
        """Close an expired pause under H1; never interrupt an active executor."""
        if not callable(release_foreground):
            raise TypeError("foreground release must be callable")
        return self._close_chat_turn(session, request_id=request_id,
                                     release_foreground=release_foreground, expire_pause=True)

    @using_primary
    def _close_chat_turn(self, session: SessionIdentity, *, request_id: str,
                         release_foreground: Callable[[], None] | None = None,
                         expire_pause: bool = False, settings_error: ModelProviderError | None = None) -> dict[str, Any]:
        """Durably cancel a paused or restart-orphaned ordinary chat turn.

        Active executors retain their stream lease and must be signalled by their
        caller.  This method is the recovery path once no executor owns the
        session, including approval-paused work and an indeterminate post-crash
        attempt.
        """

        self._require_running(require_default_worker=False)
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        if not isinstance(request_id, str) or not request_id:
            raise ValueError("request_id must be nonempty text")
        stream_id = session_stream_id(session)
        try:
            lease = self.store.acquire_execution_lease(stream_id)
        except HarnessExecutionLeaseUnavailable as exc:
            if release_foreground is not None:
                return {"request_id": request_id, "status": "working", "changed": False}
            raise ModelHarnessRuntimeError(
                "session still has an active model executor"
            ) from exc
        try:
            prior = self.store.read_correlation(stream_id, request_id)
            user_event = next(
                (item for item in prior if item.event_type == "chat.user.message"),
                None,
            )
            notice_event = next(
                (item for item in prior if item.event_type == "chat.notification.message"),
                None,
            )
            if user_event is not None and notice_event is not None:
                raise ModelHarnessRuntimeError(
                    "chat request identity mixes user and notification messages"
                )
            if user_event is None and notice_event is None:
                raise KeyError(request_id)
            notification_started = (
                _latest_payload(prior, "model.execution.started")
                if notice_event is not None else None
            )
            terminal = next(
                (
                    item.event_type
                    for item in reversed(prior)
                    if item.event_type
                    in {
                        "model.execution.cancelled",
                        "model.execution.completed",
                        "model.execution.failed",
                        "chat.notification.cancelled",
                    }
                ),
                None,
            )
            if terminal is not None:
                return {
                    "request_id": request_id,
                    "status": terminal.removeprefix("model.execution.").removeprefix("chat.notification."),
                    "changed": False,
                }
            if (expire_pause or settings_error is not None) and not any(
                item.event_type == "model.execution.paused" for item in prior
            ):
                return {"request_id": request_id, "status": "working", "changed": False}
            if notice_event is not None and notification_started is None:
                if (sum(item.event_type == "chat.notification.message" for item in prior) != 1
                        or any(item.event_type.startswith("model.execution.") for item in prior)):
                    raise ModelHarnessRuntimeError("queued notification has inconsistent execution evidence")
                # H1 excludes concurrent admission. A deferred notice has not
                # acquired conversation ownership, so do not cancel a model or
                # roll back the current (possibly newer) conversation state.
                self._append(
                    command_name="chat.notification.external-cancel",
                    command={"request_id": request_id}, stream_id=stream_id,
                    stream_kind="session", session=session, operation_id=None,
                    correlation_id=request_id,
                    events=(HarnessEventSpec("chat.notification.cancelled", {
                        "reason": "user_cancelled_before_model_start",
                        "notice_event_id": notice_event.event_id,
                        "notice_event_hash": notice_event.event_hash,
                    }),),
                )
                return {"request_id": request_id, "status": "cancelled", "changed": True}
            if not any(
                item.event_type in {"model.execution.started", "model.execution.paused"}
                for item in prior
            ):
                raise ModelHarnessRuntimeError(
                    "chat turn has no cancellable model execution"
                )
            if notice_event is not None:
                assert notification_started is not None
                conversation_value = notification_started.get("conversation_state")
            else:
                assert user_event is not None
                conversation_value = user_event.payload.get("conversation_state")
            awaiting = ConversationAuthorityState.from_dict(conversation_value)
            if notice_event is not None and (
                awaiting.session != session
                or awaiting.status != "awaiting_reply"
                or self._conversation_state(
                    self.store.read_stream(stream_id), session
                ).to_dict() != awaiting.to_dict()
            ):
                raise ModelHarnessRuntimeError(
                    "notification conversation authority differs from its durable start"
                )
            if release_foreground is not None:
                # An old paused request must never roll back a newer conversation.
                if (awaiting.session != session or awaiting.status != "awaiting_reply"
                        or self._conversation_state(self.store.read_stream(stream_id), session).to_dict()
                        != awaiting.to_dict()):
                    raise ModelHarnessRuntimeError("expired pause no longer owns the conversation")
                # Release only this foreground operation, after H1 ownership is
                # established. Accepted background jobs keep their own leases.
                release_foreground()
            if settings_error is not None:
                self._save_chat_failure(session, request_id, awaiting, settings_error)
                return {"request_id": request_id, "status": "failed", "changed": True}
            if expire_pause:
                active = _accepted(fail_turn(awaiting), "chat approval expiry")
                self._append(
                    command_name="chat.approval-expired", command={"request_id": request_id},
                    stream_id=stream_id, stream_kind="session", session=session,
                    operation_id=None, correlation_id=request_id,
                    events=(HarnessEventSpec("model.execution.failed", {
                        "error_type": "ModelProviderError", "error_code": "task_timeout"}),
                        HarnessEventSpec("chat.turn.failed", {"conversation_state": active.to_dict()})),
                )
                self.debug_log.emit(
                    level="WARNING",
                    event_type="harness.chat.approval-expired",
                    component="harness.runtime",
                    message="Closed a chat turn whose approval expired; nothing ran",
                    correlation={
                        "session_id": session.session_id,
                        "request_id": request_id,
                    },
                    outcome="expired",
                    durable=True,
                )
                return {"request_id": request_id, "status": "failed", "changed": True}
            active = _accepted(cancel_turn(awaiting), "chat cancellation")
            self._append(
                command_name="chat.external-cancel",
                command={"request_id": request_id},
                stream_id=stream_id,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id=request_id,
                events=(
                    HarnessEventSpec(
                        "model.execution.cancelled", {"reason": "cancelled"}
                    ),
                    HarnessEventSpec(
                        "chat.turn.cancelled",
                        {"conversation_state": active.to_dict()},
                    ),
                ),
            )
            self.debug_log.emit(
                level="WARNING",
                event_type="harness.chat.external-cancelled",
                component="harness.runtime",
                message="Cancelled a chat turn without an active model executor",
                correlation={
                    "session_id": session.session_id,
                    "request_id": request_id,
                },
                outcome="cancelled",
                durable=True,
            )
            return {"request_id": request_id, "status": "cancelled", "changed": True}
        finally:
            lease.close()

    @staticmethod
    def _inference_digest(value):
        return hashlib.sha256(json.dumps(value, ensure_ascii=True, allow_nan=False,
            sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def completed_inference(self, session, request, *, model_route_ref):
        """Read a completed exact request without resolving or contacting a model."""
        if not isinstance(session, SessionIdentity) or not isinstance(request, ModelRequest):
            raise TypeError("Exact session and model request identities are required")
        events = self.store.read_correlation(session_stream_id(session), request.request_id)
        completed = _latest_payload(events, "model.inference.completed")
        if completed is None:
            return None
        accepted = _latest_payload(events, "model.inference.accepted")
        if (accepted is None or accepted.get("model_route_ref") != model_route_ref
                or accepted.get("input_sha256") != self._inference_digest(request.as_dict())):
            raise ModelHarnessRuntimeError("model inference request identity conflicts with durable input")
        return HarnessInferenceOutcome(session.session_id, request.request_id, "completed",
                                       _model_result(completed["result"]), replayed=True)

    @using_primary
    def infer(
        self,
        session: SessionIdentity,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        model_executor: ModelExecutor | None = None,
        model_route_ref: str | None = None,
        resource_phase: str = "chat",
        model_only: bool = False,
    ) -> HarnessInferenceOutcome:
        """Run one native model request through H1 routing, H2, and receipts."""

        self._require_running(require_default_worker=False)
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        if not isinstance(request, ModelRequest):
            raise TypeError("request must be a ModelRequest")
        if (model_executor is None) != (model_route_ref is None):
            raise ValueError("Explicit inference requires both its executor and route reference")
        if resource_phase not in ("chat", "worker"):
            raise ValueError("Inference resource phase must be chat or worker")
        selected_executor = self.worker if model_executor is None else model_executor
        if selected_executor is None:
            raise ModelHarnessUnavailable("Select an explicit model route; no default chat worker is configured")
        if type(model_only) is not bool:
            raise TypeError("model_only must be boolean")
        if model_only:
            from .native_cli_provider import NativeCliModelAdapter
            if isinstance(selected_executor, NativeCliModelAdapter):
                selected_executor = selected_executor.bind_mediated()
        if not isinstance(selected_executor.route, ModelRoute) or not callable(getattr(selected_executor, "execute", None)):
            raise TypeError("Selected route must implement the model executor protocol")
        request_identity = request.as_dict()
        if model_route_ref is not None:
            if not isinstance(model_route_ref, str) or not 1 <= len(model_route_ref) <= 256:
                raise ValueError("Model route reference must be bounded text")
            request_identity = {"request": request_identity, "model_route_ref": model_route_ref,
                                "provider_id": selected_executor.route.provider_id,
                                "endpoint": selected_executor.route.endpoint,
                                "privacy": selected_executor.route.privacy,
                                "model": selected_executor.route.model}
        # Legacy/manual calls keep their exact durable request identity.
        # A delegated call records its separate admission profile before execution.
        if resource_phase != "chat":
            request_identity = {"request": request_identity, "resource_phase": resource_phase}
        if model_only:
            request_identity = {"request": request_identity, "model_only": True}
        stream_id = session_stream_id(session)
        try:
            lease = self.store.acquire_execution_lease(stream_id)
        except HarnessExecutionLeaseUnavailable as exc:
            raise ModelHarnessRuntimeError(
                "session already has an active model executor"
            ) from exc
        try:
            self._ensure_session(session, policy_only=True)
            request_sha256 = hashlib.sha256(
                json.dumps(
                    request_identity,
                    ensure_ascii=True,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            prior = self.store.read_correlation(stream_id, request.request_id)
            accepted = _latest_payload(prior, "model.inference.accepted")
            if (
                accepted is not None
                and accepted.get("request_sha256") != request_sha256
            ):
                raise ModelHarnessRuntimeError(
                    "model inference request identity conflicts with durable input"
                )
            completed = _latest_payload(prior, "model.inference.completed")
            if completed is not None:
                return HarnessInferenceOutcome(
                    session.session_id,
                    request.request_id,
                    "completed",
                    _model_result(completed["result"]),
                    replayed=True,
                )
            if _latest_payload(
                prior, "model.inference.started"
            ) is not None and not any(
                event.event_type
                in {"model.inference.failed", "model.inference.cancelled"}
                for event in prior
            ):
                raise IndeterminateModelAttempt(
                    "prior model inference has no terminal receipt; automatic replay is refused"
                )
            if prior:
                raise ModelHarnessRuntimeError(
                    "model inference request already reached a terminal failure"
                )
            from .local_primary import LocalPrimaryExecutor
            if isinstance(selected_executor, LocalPrimaryExecutor):
                selected_executor = selected_executor.bind_caller(stream_id)
            rate = route_bytes_per_token(selected_executor.route, getattr(selected_executor, "limits_scope", None))
            with freeze_executor_bytes_per_token(selected_executor, rate):
                binding = self.routing_policy.bind(
                    "chat",
                    selected_executor.route,
                    core_system_prompt=self.system_prompt,
                )
                routed = None if model_only else compose_routed_model_prompt(binding, request.messages)
                # A model-server caller owns its prompt and tool definitions. Keep
                # execution/admission/receipts without spending a small model's window
                # on AR's chat role or granting the CLI any native application tools.
                routed_request = request if model_only else ModelRequest(
                    request_id=request.request_id,
                    messages=routed.messages,
                    max_output_tokens=request.max_output_tokens,
                    temperature=request.temperature,
                    top_p=request.top_p,
                    top_k=request.top_k,
                    min_p=request.min_p,
                    reasoning_effort=request.reasoning_effort,
                    stream=request.stream,
                    require_json_object=request.require_json_object,
                    tools=request.tools,
                )
            self._append(
                command_name="model.inference.accept",
                command={
                    "request_id": request.request_id,
                    "request_sha256": request_sha256,
                },
                stream_id=stream_id,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id=request.request_id,
                events=(
                    HarnessEventSpec(
                        "model.inference.accepted",
                        {
                            "request_sha256": request_sha256,
                            "message_count": len(request.messages),
                            "tool_count": len(request.tools),
                            "input_sha256": self._inference_digest(request.as_dict()),
                            "model_route_ref": model_route_ref,
                            **({"resource_phase": resource_phase} if resource_phase != "chat" else {}),
                        },
                    ),
                    HarnessEventSpec(
                        "model.inference.started",
                        {
                            "provider_id": selected_executor.route.provider_id,
                            "requested_model": selected_executor.route.model,
                            "privacy": selected_executor.route.privacy,
                            "model_route_ref": model_route_ref,
                            "routing_receipt": ({"mode": "model_only", "input_sha256": self._inference_digest(request.as_dict())}
                                                if model_only else routed.receipt()),
                        },
                    ),
                ),
            )
            combined_cancellation = _CombinedCancellationSignal(
                cancellation, self._shutdown_signal
            )
            try:
                with freeze_executor_bytes_per_token(selected_executor, rate):
                    result = self._execute_model(
                        selected_executor,
                        routed_request,
                        phase=resource_phase,
                        operation_id=f"session/{session.session_id}",
                        workload_id=f"inference/{request.request_id}",
                        stream_id=stream_id,
                        stream_kind="session",
                        session=session,
                        canonical_operation_id=None,
                        correlation_id=request.request_id,
                        cancellation=combined_cancellation,
                        on_stream_event=on_stream_event,
                    )
                _bounded_inference_output(result, request)
                if combined_cancellation.is_set():
                    raise ModelExecutionCancelled()
            except ModelExecutionCancelled:
                self._append(
                    command_name="model.inference.cancel",
                    command={"request_id": request.request_id},
                    stream_id=stream_id,
                    stream_kind="session",
                    session=session,
                    operation_id=None,
                    correlation_id=request.request_id,
                    events=(
                        HarnessEventSpec(
                            "model.inference.cancelled", {"reason": "cancelled"}
                        ),
                    ),
                )
                raise
            except Exception as exc:
                self._append(
                    command_name="model.inference.fail",
                    command={
                        "request_id": request.request_id,
                        "error_type": type(exc).__name__,
                    },
                    stream_id=stream_id,
                    stream_kind="session",
                    session=session,
                    operation_id=None,
                    correlation_id=request.request_id,
                    events=(
                        HarnessEventSpec(
                            "model.inference.failed",
                            {
                                "error_type": type(exc).__name__,
                                "error_code": getattr(exc, "code", "runtime_error"),
                            },
                        ),
                    ),
                )
                raise
            self._append(
                command_name="model.inference.complete",
                command={
                    "request_id": request.request_id,
                    "response_sha256": result.response_sha256,
                },
                stream_id=stream_id,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id=request.request_id,
                events=(
                    HarnessEventSpec(
                        "model.inference.completed", {"result": result.as_dict()}
                    ),
                ),
            )
            return HarnessInferenceOutcome(
                session.session_id,
                request.request_id,
                "completed",
                result,
            )
        finally:
            lease.close()

    def _chat_locked(
        self,
        session: SessionIdentity,
        *,
        request_id: str,
        prompt: str,
        execution_lease: HarnessExecutionLease,
        system_context: str | None = None,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        model_execution: ChatModelExecution | None = None,
        executor: ModelExecutor | None = None,
        recall_memory: Callable[[], str | None] | None = None,
        persist_system_context: bool = False,
        prepared: PreparedChatContext | None = None,
        earlier_tool_results=None,
    ) -> HarnessChatOutcome:
        self._require_running(require_default_worker=executor is None)
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        if not isinstance(prompt, str) or not prompt:
            raise ValueError("prompt must be nonempty text")
        if system_context is not None and (
            not isinstance(system_context, str)
            or not system_context
            or len(system_context.encode("utf-8")) > 32 * 1024
        ):
            raise ValueError("system_context must be null or bounded nonempty text")
        stream_id = session_stream_id(session)
        try:
            events = self._ensure_session(session, bounded=True)
        except HarnessSessionPolicyMismatch as exc:
            # The session execution lease is held. A known pre-execution
            # rejection must never conceal an older attempt with this identity.
            # Failed reads remain ordinary errors, preserving reconciliation.
            prior = self.store.read_correlation(stream_id, request_id)
            if prior:
                receipt = (_latest_payload(prior, "model.execution.routing-bound") or {}).get("routing_receipt", {})
                terminal = next((row.event_type for row in reversed(prior) if row.event_type in {
                    "model.execution.paused", "model.execution.completed", "model.execution.failed", "model.execution.cancelled"}), None)
                if (exc.policy_kind == "routing" and terminal == "model.execution.paused"
                        and receipt.get("policy_version") not in (None, self.routing_policy.version)):
                    raise PausedChatPolicyChanged() from exc
                raise
            raise HarnessChatPolicyRejected(exc.policy_kind) from exc
        prior = self.store.read_correlation(stream_id, request_id)
        if any(event.event_type == "chat.notification.message" for event in prior):
            raise ModelHarnessRuntimeError(
                "chat request identity conflicts with a durable notification identity"
            )
        prior_prompt = _latest_payload(prior, "chat.user.message")
        system_context_sha256 = (
            None
            if system_context is None
            else hashlib.sha256(system_context.encode("utf-8")).hexdigest()
        )
        prompt_sha256 = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        if prior_prompt is not None and (
            prior_prompt.get("content") != prompt
            or prior_prompt.get("system_context_sha256") != system_context_sha256
        ):
            raise ModelHarnessRuntimeError(
                "chat request identity conflicts with its durable prompt or authority context"
            )
        completed = _latest_payload(prior, "model.execution.completed")
        if completed is not None:
            return self._replay_chat_reply(session, request_id, prior, completed)
        latest_attempt_state = next(
            (
                event.event_type
                for event in reversed(prior)
                if event.event_type
                in {
                    "model.execution.cancelled",
                    "model.execution.completed",
                    "model.execution.failed",
                    "model.execution.paused",
                }
            ),
            None,
        )
        resuming = latest_attempt_state == "model.execution.paused"
        if resuming:
            stored_context = _latest_payload(prior, "turn.context.stored") or {}
            chat_tail = stored_context.get("chat_tail", "")
        else:
            chat_tail = prepared.tail if prepared is not None else ""
        if (
            _latest_payload(prior, "model.execution.started") is not None
            and latest_attempt_state is None
        ):
            raise IndeterminateModelAttempt(
                "prior chat model attempt has no terminal receipt; automatic replay is refused"
            )
        if prior and not resuming:
            raise ModelHarnessRuntimeError(
                "chat request identity already reached a terminal failure"
            )

        state = self._conversation_state(events, session)
        awaiting = state if resuming else _accepted(user_message(state), "user message")
        executor = (
            self.worker
            if executor is None
            else _validated_executor(executor, "chat executor")
        )
        from .local_primary import LocalPrimaryExecutor
        if isinstance(executor, LocalPrimaryExecutor):
            executor = executor.bind_caller(stream_id)
        if resuming:
            self._check_paused_effort(session, request_id, awaiting, prior, executor)
        route = executor.route
        chat_binding = self.routing_policy.bind(
            "chat",
            route,
            core_system_prompt=(
                self.system_prompt
                if system_context is None
                else self.system_prompt + "\n\n" + system_context
            ),
        )
        recall_cancelled = False
        if not resuming:
            try:
                memory_context = recall_memory() if recall_memory is not None else None
            except ModelExecutionCancelled:
                # Preserve the submitted message and let the ordinary terminal
                # path record cancellation. Never retain a partial memory read.
                memory_context = None
                recall_cancelled = True
            recalled_user_content(prompt, memory_context)  # Validate before accepting the turn.
            self._append(
                command_name="chat.accept",
                command={
                    "request_id": request_id,
                    "prompt_sha256": prompt_sha256,
                },
                stream_id=stream_id,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id=request_id,
                events=(
                    HarnessEventSpec(
                        "chat.user.message",
                        {
                            "content": prompt,
                            **({"memory_context": memory_context} if memory_context is not None else {}),
                            "system_context_sha256": system_context_sha256,
                            "conversation_state": awaiting.to_dict(),
                        },
                    ),
                    HarnessEventSpec(
                        "model.execution.started",
                        {
                            "provider_id": route.provider_id,
                            "endpoint_origin": route.endpoint_origin,
                            "requested_model": route.model,
                            "privacy": route.privacy,
                            "reasoning_effort": _executor_effort(executor),
                            "routing_binding": chat_binding.as_dict(),
                        },
                    ),
                    *((HarnessEventSpec("turn.context.stored", {
                        "system_context": system_context, "system_context_sha256": system_context_sha256,
                        **({"chat_tail": chat_tail} if chat_tail else {}),
                    }),) if persist_system_context and system_context is not None else ()),
                ),
                companion=prepared.companion if prepared is not None else None,
            )
        def prepare() -> tuple[
            HarnessContextProjection, RoutedModelPrompt, ModelRequest, float | None
        ]:
            if recall_cancelled:
                raise ModelExecutionCancelled()
            prior_routing = _latest_payload(prior, "model.execution.routing-bound")
            events, limits, setting, read_bytes, mode = self._turn_history(executor, stream_id, request_id, prior_routing, resuming)
            output_ceiling, chat_limit = self._chat_allowances(
                executor, system_context=system_context,
                retained_events=tuple(event for event in events
                    if event.correlation_id == request_id and event.event_type == "chat.user.message"),
                prior_routing=prior_routing, resuming=resuming, limits=limits, chat_tail=chat_tail,
                events=events, request_id=request_id,
            )
            projector = self.context_projector
            working_target = CHAT_WORKING_HISTORY_TARGET_BYTES
            if not resuming and type(self.context_projector) is CheckpointAwareContextProjector:
                from .harness_context import _message, _message_bytes
                recent_sizes = [_message_bytes(message) for event in events
                    if event.event_type == 'chat.user.message' and (message := _message(event)) is not None]
                summarize, deferred = self._quote_memory(executor, session, request_id,
                                                         cancellation, on_stream_event)
                projector = self._chat_context_projector(
                    executor, phase="chat", system_context=system_context,
                    max_output_tokens=output_ceiling,
                    recent_input_bytes=sum(recent_sizes[-4:]), limits=limits, history_budget=setting,
                    required_history_bytes=(self.context_checkpoint_store.required_chat_bytes(events, request_id)
                                           if type(setting) is int else MIN_HISTORY_BYTES),
                    summarize=summarize, deferred_summary=deferred, chat_tail=chat_tail,
                )
                events, read_bytes = self._history_for_projector(stream_id, events, projector)
                working_target = projector.working_target_bytes
                context = projector.project_chat(
                    events, session=session, request_id=request_id,
                    execution_lease=execution_lease,
                    working_target_bytes=working_target,
                )
            else:
                context = self._project_bound_chat_history(events, resuming=resuming,
                    saved_budget=(prior_routing or {}).get("context_budget"))
            context, tool_counts = self._earlier_tool_history(context, events, mode, earlier_tool_results,
                chat_binding, projector, working_target, prior_routing)
            self._observe_context_projection(
                context,
                session_id=session.session_id,
                operation_id=None,
                request_id=request_id,
                phase="chat",
            )
            routed_prompt = self._routed_prompt(
                "chat",
                executor,
                context.messages,
                system_context=system_context,
                chat_tail=chat_tail,
            )
            if routed_prompt.binding != chat_binding:
                raise ModelHarnessRuntimeError(
                    "chat routing binding changed during composition"
                )
            if resuming:
                if (
                    prior_routing is None
                    or prior_routing.get("routing_receipt") != routed_prompt.receipt()
                ):
                    if (prior_routing or {}).get("routing_receipt", {}).get("policy_version") not in (None, chat_binding.policy_version):
                        raise PausedChatPolicyChanged()
                    raise IndeterminateModelAttempt(
                        "paused chat routing differs from its durable binding"
                    )
            else:
                self._append(
                    command_name="chat.routing.bind",
                    command={
                        "request_id": request_id,
                        "message_sha256": routed_prompt.message_sha256,
                    },
                    stream_id=stream_id,
                    stream_kind="session",
                    session=session,
                    operation_id=None,
                    correlation_id=request_id,
                    events=(
                        HarnessEventSpec(
                            "model.execution.routing-bound",
                            {
                                "routing_receipt": routed_prompt.receipt(),
                                "context_receipt": _context_receipt(context),
                                "max_output_tokens": output_ceiling, "chat_output_limit": chat_limit,
                                "context_budget": self._history_receipt(executor, limits, setting, read_bytes,
                                                                        projector, working_target, events, tool_counts),
                            },
                        ),
                    ),
                )
            request = ModelRequest(
                request_id=request_id,
                messages=routed_prompt.messages,
                max_output_tokens=output_ceiling, chat_output_limit=chat_limit,
                temperature=self.model_temperature,
                stream=True,
            )
            return context, routed_prompt, request, limits.bytes_per_token if setting is not None else None

        return self._run_chat_turn(
            session,
            request_id=request_id,
            prompt_sha256=prompt_sha256,
            awaiting=awaiting,
            executor=executor,
            chat_binding=chat_binding,
            prepare=prepare,
            cancellation=cancellation,
            on_stream_event=on_stream_event,
            model_execution=model_execution,
        )

    @using_primary
    def notify(
        self,
        session: SessionIdentity,
        *,
        notice: WorkflowCompletionNotice,
        validate_notice: Callable[[SessionIdentity, WorkflowCompletionNotice], None],
        model_admission: ChatModelAdmission,
        system_context: str | None = None,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        executor: ModelExecutor | None = None,
        task_continuation: WorkflowTaskContinuation | None = None,
        stopped: Callable[[], bool] | None = None,
        earlier_tool_results=None,
    ) -> HarnessChatOutcome:
        """Run a notice whose canonical origin and ownership the host validates.

        validate_notice must reject an invalid exact origin, parent ownership,
        or unreleased workflow resources; notice structure grants no authority.
        `stopped`: whether the person's Stop for this notice was accepted. A notice it ends before its model started is
        closed here, under this notice's own lease (close_stopped_notice).
        """
        self._require_running(require_default_worker=executor is None)
        from .chat_activity import sequence_stream_events
        on_stream_event = sequence_stream_events(on_stream_event)
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        from .application_source_update import ApplicationUpdateNotice
        from .chat_model_backup import ModelBackupNotice
        from .mailbox_wake_notice import MailboxWakeNotice
        if not isinstance(notice, (WorkflowCompletionNotice, ProductionStageNotice, ApplicationUpdateNotice, ModelBackupNotice, MailboxWakeNotice)):
            raise TypeError("notice must be a WorkflowCompletionNotice")
        if not callable(validate_notice):
            raise TypeError("validate_notice must be callable")
        if not callable(model_admission):
            raise TypeError("model_admission must be callable")
        if isinstance(notice, (ProductionStageNotice, MailboxWakeNotice)) and task_continuation is not None:
            raise ValueError("Production stage or mailbox wake cannot replace nested task input")
        if task_continuation is not None and not isinstance(task_continuation, WorkflowTaskContinuation):
            raise TypeError("task_continuation must be a WorkflowTaskContinuation")
        if system_context is not None and (
            not isinstance(system_context, str)
            or not system_context
            or len(system_context.encode("utf-8")) > 32 * 1024
        ):
            raise ValueError("system_context must be null or bounded nonempty text")
        try:
            lease = self.store.acquire_execution_lease(session_stream_id(session))
        except HarnessExecutionLeaseUnavailable as exc:
            raise HarnessNotificationDeferred("session_busy") from exc
        try:
            validate_notice(session, notice)
            return self._notify_locked(
                session,
                notice=notice,
                model_admission=model_admission,
                execution_lease=lease,
                system_context=system_context,
                cancellation=cancellation,
                on_stream_event=on_stream_event,
                executor=executor,
                task_continuation=task_continuation,
                earlier_tool_results=earlier_tool_results,
            )
        except BaseException as exc:
            if stopped is not None and _stop_accepted(stopped):
                # B1: the person's Stop ends this notice for good: an unstarted one is closed now, while this lease
                # still keeps every other turn out, so it cannot be resumed. A started one has its terminal event.
                self._close_stopped_notice_locked(session, notice.request_id)
                raise
            if not isinstance(exc, (ModelProviderError, ContextCapacityError)):
                raise
            # B1: the route's own refusals before the start. A required context that cannot fit this route's window
            # is the condition a started turn's runner reports as context_budget_exhausted. AR stopping wins: no
            # failure is saved.
            if (isinstance(notice, ModelBackupNotice) and not isinstance(exc, ModelExecutionCancelled)
                    and not _CombinedCancellationSignal(cancellation, self._shutdown_signal).is_set()):
                failure = (exc if isinstance(exc, ModelProviderError)
                           else ModelProviderError("context_budget_exhausted", str(exc)))
                if self._record_unstarted_backup_failure(session, notice.request_id, failure) and failure is not exc:
                    raise failure from exc  # The saved code and the one the backup chain reads are the same.
            raise
        finally:
            lease.close()

    def close_stopped_notice(self, session: SessionIdentity, request_id: str) -> bool:
        """B1: close exactly this request's notice after the person's Stop, when it never started: it writes
        chat.notification.cancelled, as Stop does for an idle notice (_close_chat_turn), and only for that request.
        False when another turn holds the session now (nothing written); True otherwise."""
        try:
            lease = self.store.acquire_execution_lease(session_stream_id(session))
        except HarnessExecutionLeaseUnavailable:
            return False
        try:
            self._close_stopped_notice_locked(session, request_id)
            return True
        finally:
            lease.close()

    def _close_stopped_notice_locked(self, session: SessionIdentity, request_id: str) -> None:
        """Under the session lease. A notice that is saved, never started and not yet closed gets the same event, and
        the same command, as an idle notice's Stop; anything else is left as it is. It never raises."""
        stream_id = session_stream_id(session)
        try:
            prior = self.store.read_correlation(stream_id, request_id)
            notices = [item for item in prior if item.event_type == "chat.notification.message"]
            if len(notices) != 1 or any(item.event_type.startswith("model.execution.")
                                        or item.event_type == "chat.notification.cancelled" for item in prior):
                return
            self._append(
                command_name="chat.notification.external-cancel",
                command={"request_id": request_id}, stream_id=stream_id,
                stream_kind="session", session=session, operation_id=None,
                correlation_id=request_id,
                events=(HarnessEventSpec("chat.notification.cancelled", {
                    "reason": "user_cancelled_before_model_start",
                    "notice_event_id": notices[0].event_id,
                    "notice_event_hash": notices[0].event_hash,
                }),),
            )
        except Exception as noted:
            note_failure("harness.stopped_notice_unclosed",
                         "A notice stopped before its model started could not be closed.",
                         component="harness.runtime", error=noted, code="stopped_notice_unclosed",
                         correlation={"session_id": session.session_id, "request_id": request_id})

    def _record_unstarted_backup_failure(self, session: SessionIdentity, request_id: str,
                                         exc: ModelProviderError) -> bool:
        """B1: a model backup turn whose notice was saved but whose model never started (its context projection or
        model admission failed) is saved as failed, so the backup chain counts its route as tried and carries on.
        Only a backup: other notices are retried while never started. No conversation state is written, as for a
        notice cancelled before its start: an unstarted notice never took the conversation. Runs under the session
        lease; it never replaces the failure being raised. True when it saved the failure."""
        stream_id = session_stream_id(session)
        try:
            prior = self.store.read_correlation(stream_id, request_id)
            if (sum(item.event_type == "chat.notification.message" for item in prior) != 1
                    or any(item.event_type.startswith("model.execution.")
                           or item.event_type == "chat.notification.cancelled" for item in prior)):
                return False
            self._append(
                command_name="chat.fail-before-start",
                command={"request_id": request_id, "error_type": type(exc).__name__},
                stream_id=stream_id,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id=request_id,
                events=(HarnessEventSpec("model.execution.failed", _failure_payload(exc)),),
            )
            return True
        except Exception as noted:
            note_failure("harness.backup_unstarted_failure_unsaved",
                         "A model backup that failed before its model started could not be saved as failed; "
                         "no further backup follows it.",
                         component="harness.runtime", error=noted, code="backup_failure_unsaved",
                         correlation={"session_id": session.session_id, "request_id": request_id})
            return False

    def _notify_locked(
        self,
        session: SessionIdentity,
        *,
        notice: WorkflowCompletionNotice,
        model_admission: ChatModelAdmission,
        execution_lease: HarnessExecutionLease,
        system_context: str | None,
        cancellation: CancellationSignal | None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None,
        executor: ModelExecutor | None,
        task_continuation: WorkflowTaskContinuation | None = None,
        earlier_tool_results=None,
    ) -> HarnessChatOutcome:
        self._require_running(require_default_worker=executor is None)
        stream_id = session_stream_id(session)
        request_id = notice.request_id
        events = self._ensure_session(session)
        prior = self.store.read_correlation(stream_id, request_id)
        system_context_sha256 = (
            None if system_context is None
            else hashlib.sha256(system_context.encode("utf-8")).hexdigest()
        )
        prompt_sha256 = hashlib.sha256(notice.content.encode("utf-8")).hexdigest()
        task_sha256 = None if task_continuation is None else task_continuation.sha256()
        if task_sha256 is not None:
            prompt_sha256 = hashlib.sha256(json.dumps(
                [notice.content, task_sha256], separators=(",", ":"),
                ensure_ascii=False).encode("utf-8")).hexdigest()
        notices = tuple(
            item for item in prior
            if item.event_type == "chat.notification.message"
        )
        if any(item.event_type == "chat.user.message" for item in prior):
            raise ModelHarnessRuntimeError(
                "notification request identity conflicts with a user message"
            )
        started = _latest_payload(prior, "model.execution.started")
        # Acceptance records the queued notice, not a model dispatch. A never-
        # started notice may be prepared against the current model/authority.
        # The actual start binds that exact context; legacy starts retain the
        # original acceptance hash and paused work cannot change it.
        bound_context = ((started or {}).get("system_context_sha256",
            notices[0].payload.get("system_context_sha256") if notices else None))
        if len(notices) > 1 or (notices and (
            notices[0].payload.get("content") != notice.content
            or (started is not None and bound_context != system_context_sha256)
            or notices[0].payload.get("task_continuation_sha256") != task_sha256
        )):
            raise ModelHarnessRuntimeError(
                "notification request identity conflicts with its durable notice or authority context"
            )
        latest_attempt_state = next(
            (
                item.event_type for item in reversed(prior)
                if item.event_type in {
                    "model.execution.cancelled", "model.execution.completed",
                    "model.execution.failed", "model.execution.paused",
                }
            ),
            None,
        )
        prior_routing = _latest_payload(prior, "model.execution.routing-bound")
        if not notices and prior:
            raise ModelHarnessRuntimeError(
                "notification request identity lacks its durable notice"
            )
        if _latest_payload(prior, "chat.notification.cancelled") is not None:
            raise ModelHarnessRuntimeError("notification was cancelled before model start")
        if started is None and (latest_attempt_state not in {None, "model.execution.failed"}
                                or prior_routing is not None):  # B1: failed before its start is saved alone.
            raise ModelHarnessRuntimeError(
                "notification execution evidence lacks its durable start"
            )
        completed = _latest_payload(prior, "model.execution.completed")
        if completed is not None:
            context = _saved_reply_context(prior)
            self._observe_context_projection(
                context,
                session_id=session.session_id,
                operation_id=None,
                request_id=request_id,
                phase="chat_replay",
            )
            return HarnessChatOutcome(
                session.session_id, request_id, "completed",
                _completed_chat_result(completed), context, replayed=True,
            )
        if latest_attempt_state in {"model.execution.failed", "model.execution.cancelled"}:
            raise ModelHarnessRuntimeError(
                "chat request identity already reached a terminal failure"
            )
        if started is not None and latest_attempt_state is None:
            raise IndeterminateModelAttempt(
                "prior chat model attempt has no terminal receipt; automatic replay is refused"
            )
        resuming = latest_attempt_state == "model.execution.paused"
        state = self._conversation_state(events, session)
        if resuming:
            assert started is not None
            awaiting = ConversationAuthorityState.from_dict(started.get("conversation_state"))
            if (
                awaiting.session != session
                or awaiting.status != "awaiting_reply"
                or state.to_dict() != awaiting.to_dict()
            ):
                raise ModelHarnessRuntimeError(
                    "paused notification conversation authority differs from its durable start"
                )
        else:
            if state.status == "awaiting_reply":
                raise HarnessNotificationDeferred("conversation_busy")
            awaiting = _accepted(notification_message(state), "notification message")
        executor = (
            self.worker if executor is None
            else _validated_executor(executor, "chat executor")
        )
        from .local_primary import LocalPrimaryExecutor
        if isinstance(executor, LocalPrimaryExecutor):
            executor = executor.bind_caller(stream_id)
        if resuming:
            self._check_paused_effort(session, request_id, awaiting, prior, executor)
        route = executor.route
        task_phase = "chat" if task_continuation is None else task_continuation.routing_phase
        chat_binding = self.routing_policy.bind(
            task_phase, route,
            core_system_prompt=(
                self.system_prompt if system_context is None
                else self.system_prompt + "\n\n" + system_context
            ),
        )
        chat_cancellation = _CombinedCancellationSignal(cancellation, self._shutdown_signal)
        if chat_cancellation.is_set():
            raise_model_cancellation(chat_cancellation)
        # Source244: each distinct bound context is stored once (at acceptance, or at a re-prepared start), so a
        # replay reads the exact bytes instead of rebuilding them. Bounded under the 64 KiB event cap.
        store_context = (system_context is not None and len(system_context.encode("utf-8")) <= 48 * 1024
                         and system_context_sha256 not in {item.payload.get("system_context_sha256") for item in prior
                                                           if item.event_type == "turn.context.stored"})
        if not notices:
            self._append(
                command_name="chat.notification.accept",
                command={"request_id": request_id, "prompt_sha256": prompt_sha256},
                stream_id=stream_id,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id=request_id,
                events=(
                    HarnessEventSpec(
                        "chat.notification.message",
                        {
                            "content": notice.content,
                            "system_context_sha256": system_context_sha256,
                            **({"task_continuation_sha256": task_sha256}
                               if task_sha256 is not None else {}),
                            "conversation_state": state.to_dict(),
                        },
                    ),
                    *((HarnessEventSpec("turn.context.stored", {
                        "system_context": system_context, "system_context_sha256": system_context_sha256}),)
                      if store_context else ()),
                ),
            )
        if chat_cancellation.is_set():
            raise_model_cancellation(chat_cancellation)
        events, limits, setting, read_bytes, mode = self._turn_history(executor, stream_id, request_id, prior_routing, resuming)
        latest_user = next((event for event in reversed(events)
                            if event.event_type == "chat.user.message"), None)
        required_notice = tuple(event for event in events
            if event.correlation_id == request_id and event.event_type == "chat.notification.message")
        try:
            output_ceiling, chat_limit = self._chat_allowances(executor, system_context=system_context,
                retained_events=required_notice + (() if latest_user is None else (latest_user,)),
                prior_routing=prior_routing, resuming=resuming, limits=limits,
                task_limit=task_continuation.max_output_tokens if task_continuation is not None else None,
                events=events, request_id=request_id)
        except ModelProviderError as error:
            if resuming and error.code == "output_limit_changed":
                self._save_chat_failure(session, request_id, awaiting, error)
            raise
        projector, working_target = self.context_projector, None
        if task_continuation is not None:
            # The resumed assignment supplies its own two messages below.
            projector = None
            context = HarnessContextProjection(messages=(), selected_event_ids=(),
                                               source_heads={}, projected_bytes=0)
        elif not resuming and type(self.context_projector) is CheckpointAwareContextProjector:
            summarize, deferred = self._quote_memory(executor, session, request_id,
                                                     chat_cancellation, on_stream_event)
            projector = self._chat_context_projector(
                executor, phase="chat", system_context=system_context,
                max_output_tokens=output_ceiling, limits=limits, history_budget=setting,
                required_history_bytes=(self.context_checkpoint_store.required_chat_bytes(events, request_id)
                                           if type(setting) is int else MIN_HISTORY_BYTES),
                summarize=summarize, deferred_summary=deferred,
            )
            events, read_bytes = self._history_for_projector(stream_id, events, projector)
            working_target = projector.working_target_bytes if projector.scaled_history else None
            context = projector.project_notification(
                events, session=session, request_id=request_id, working_target_bytes=working_target,
                execution_lease=execution_lease,
            )
        else:
            context = self._project_bound_chat_history(events, resuming=resuming,
                    saved_budget=(prior_routing or {}).get("context_budget"))
        context, tool_counts = self._earlier_tool_history(context, events, mode, earlier_tool_results,
            chat_binding, projector, working_target, prior_routing)
        self._observe_context_projection(
            context,
            session_id=session.session_id,
            operation_id=None,
            request_id=request_id,
            phase="chat",
        )
        routed_prompt = self._routed_prompt(
            task_phase, executor,
            context.messages if task_continuation is None else task_continuation.messages(notice),
            system_context=system_context,
        )
        if routed_prompt.binding != chat_binding:
            raise ModelHarnessRuntimeError("chat routing binding changed during composition")
        if resuming and (
            prior_routing is None
            or prior_routing.get("routing_receipt") != routed_prompt.receipt()
        ):
            if (prior_routing or {}).get("routing_receipt", {}).get("policy_version") not in (None, chat_binding.policy_version):
                raise PausedChatPolicyChanged()
            raise IndeterminateModelAttempt(
                "paused chat routing differs from its durable binding"
            )
        request = ModelRequest(
            request_id=request_id, messages=routed_prompt.messages, stream=True,
            temperature=self.model_temperature,
            max_output_tokens=output_ceiling, chat_output_limit=chat_limit,
        )
        if chat_cancellation.is_set():
            raise_model_cancellation(chat_cancellation)
        rate = limits.bytes_per_token if setting is not None else None
        with (freeze_executor_bytes_per_token(executor, rate) if rate is not None else nullcontext()), model_admission(
            request, chat_binding, cancellation=chat_cancellation, resuming=resuming,
        ) as model_execution:
            if not callable(model_execution):
                raise TypeError("model_admission must yield a callable ChatModelExecution")
            if chat_cancellation.is_set():
                raise_model_cancellation(chat_cancellation)
            if not resuming:
                self._append(
                    command_name="chat.notification.start",
                    command={
                        "request_id": request_id,
                        "message_sha256": routed_prompt.message_sha256,
                    },
                    stream_id=stream_id,
                    stream_kind="session",
                    session=session,
                    operation_id=None,
                    correlation_id=request_id,
                    events=(
                        HarnessEventSpec(
                            "model.execution.started",
                            {
                                "provider_id": route.provider_id,
                                "endpoint_origin": route.endpoint_origin,
                                "requested_model": route.model,
                                "privacy": route.privacy,
                                "reasoning_effort": _executor_effort(executor),
                                "routing_binding": chat_binding.as_dict(),
                                "conversation_state": awaiting.to_dict(),
                                "system_context_sha256": system_context_sha256,
                                **({"model_key": route.model_key} if route.model_key is not None else {}),
                            },
                        ),
                        HarnessEventSpec(
                            "model.execution.routing-bound",
                            {
                                "routing_receipt": routed_prompt.receipt(),
                                "context_receipt": _context_receipt(context),
                                "max_output_tokens": output_ceiling, "chat_output_limit": chat_limit,
                                "context_budget": self._history_receipt(executor, limits, setting, read_bytes,
                                                                        projector, working_target, events, tool_counts),
                            },
                        ),
                        # Source244: a context first bound at this start (a re-prepared notice) is stored here.
                        *((HarnessEventSpec("turn.context.stored", {
                            "system_context": system_context, "system_context_sha256": system_context_sha256}),)
                          if store_context and notices else ()),
                    ),
                )
            return self._run_chat_turn(
                session,
                request_id=request_id,
                prompt_sha256=prompt_sha256,
                awaiting=awaiting,
                executor=executor,
                chat_binding=chat_binding,
                prepare=lambda: (context, routed_prompt, request, rate),
                cancellation=chat_cancellation,
                on_stream_event=on_stream_event,
                model_execution=model_execution,
            )

    def _run_chat_turn(self, session: SessionIdentity, **options) -> HarnessChatOutcome:
        """Second review B4: a backup order's wait for a login is kept for this chat; only its own turn on that
        login waits."""
        from .backup_order import calling_for
        from .operation_debug_log import task_ids
        # Source338a (B1): rows a chat turn's backups leave (waits, marks) carry its request.
        with calling_for((session.session_id, None)), task_ids(request_id=options.get("request_id")):
            return self._run_chat_turn_body(session, **options)

    def paused_settings_error(self, prior, executor):
        start = next((event for event in reversed(prior) if event.event_type == "model.execution.started"), None)
        if start is None:
            return
        if "reasoning_effort" in start.payload:
            unchanged = start.payload["reasoning_effort"] == _executor_effort(executor)
        else:
            from .live_primary_configuration import legacy_effort_unchanged
            unchanged = legacy_effort_unchanged(getattr(self, "primary_settings_root", None), start, executor)
        route = executor.route
        if (not unchanged or any(start.payload.get(key) != value for key, value in (
                ("provider_id", route.provider_id), ("endpoint_origin", route.endpoint_origin), ("requested_model", route.model)))):
            return ModelProviderError("paused_model_settings_changed",
                "The model settings changed while this was waiting. Send the request again.")
        return None

    def _check_paused_effort(self, session, request_id, awaiting, prior, executor):
        error = self.paused_settings_error(prior, executor)
        if error:
            self._save_chat_failure(session, request_id, awaiting, error)
            raise error

    def _save_chat_failure(self, session, request_id, awaiting, error):
        active = _accepted(fail_turn(awaiting), "chat failure")
        self._append(command_name="chat.fail", command={"request_id": request_id, "error_type": type(error).__name__},
                     stream_id=session_stream_id(session), stream_kind="session", session=session,
                     operation_id=None, correlation_id=request_id, events=(
                         HarnessEventSpec("model.execution.failed", _failure_payload(error)),
                         HarnessEventSpec("chat.turn.failed", {"conversation_state": active.to_dict()}),
                     ))

    def _chat_reply_attempts(self, executor, request, invoke, session, cancellation, on_stream_event):
        """Retry a direct exchange once. A mediated failure has already spent its own decision."""
        from .mediated_model_tools import ROOM_MARGIN_TOKENS, request_size_tokens
        from .model_context_budget import context_ceiling
        attempted = request
        failure = None  # the first attempt always sets it before a second attempt runs
        for attempt in range(2):
            if cancellation.is_set():
                raise_model_cancellation(cancellation)
            if attempted.max_output_tokens > output_limit(executor):
                raise ModelProviderError("context_budget_exhausted", "Saved reply allowance exceeds the current model output limit.")
            try:
                result = _validated_model_result(invoke(attempted), expected_request_id=attempted.request_id)
            except ModelProviderError as error:
                if attempt and error.code == "resource_not_admitted":
                    raise failure from error
                if getattr(error, "chat_budget_message", None) or not truncated_exchange(error, attempted):
                    raise
                failure = budget_failure(attempted.max_output_tokens)
            else:
                if result.finish_reason != "length" or result.chat_limit_tokens is not None:
                    return replace(result, request_id=request.request_id)
                self._reject_truncated_result(result, phase="chat", workload_id=f"chat/{request.request_id}",
                    stream_id=session_stream_id(session), stream_kind="session", session=session,
                    operation_id=None, correlation_id=request.request_id, record_only=True)
                if usable_partial(result, attempted):
                    return replace(result, request_id=request.request_id, chat_limit_tokens=attempted.max_output_tokens)
                failure = budget_failure(attempted.max_output_tokens, result.reasoning_tokens)
            window = context_ceiling(executor)
            if attempt or window is None:
                raise failure
            used = request_size_tokens(executor.route, replace(attempted, reasoning_effort=None), window) - attempted.max_output_tokens
            room = min(output_limit(executor), request.chat_output_limit or MAX_REPLY_TOKENS, window - used - ROOM_MARGIN_TOKENS)
            if room <= attempted.max_output_tokens:
                raise failure
            retry_id = "reply-retry-" + hashlib.sha256(request.request_id.encode()).hexdigest()
            self._append(command_name="chat.reply.retry", command={"request_id": request.request_id, "room": room},
                stream_id=session_stream_id(session), stream_kind="session", session=session,
                operation_id=None, correlation_id=request.request_id,
                events=(HarnessEventSpec("chat.reply.retry", {"model_request_id": retry_id,
                    "previous_output_tokens": attempted.max_output_tokens, "max_output_tokens": room}),))
            if on_stream_event is not None:
                on_stream_event(activity_event("thinking-retry-1", "system", "completed",
                                               f"Retrying with {room} reply tokens"))
            attempted = replace(request, request_id=retry_id, max_output_tokens=room)

    def _run_chat_turn_body(
        self,
        session: SessionIdentity,
        *,
        request_id: str,
        prompt_sha256: str,
        awaiting: ConversationAuthorityState,
        executor: ModelExecutor,
        chat_binding: HarnessRoutingBinding,
        prepare: Callable[
            [], tuple[HarnessContextProjection, RoutedModelPrompt, ModelRequest, float | None]
        ],
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        model_execution: ChatModelExecution | None = None,
    ) -> HarnessChatOutcome:
        stream_id = session_stream_id(session)
        route = executor.route
        correlation = {"session_id": session.session_id, "request_id": request_id}
        try:
            chat_cancellation = _CombinedCancellationSignal(
                cancellation, self._shutdown_signal
            )
            if chat_cancellation.is_set():
                raise_model_cancellation(chat_cancellation)
            prepare_model = getattr(executor, 'ensure_model_loaded', None)
            if callable(prepare_model):
                # Only a newly admitted/resumed task reaches this terminal
                # failure boundary. Completed replay returns before here;
                # metadata/capability reads never load a cold recipe.
                prepare_model(cancellation=chat_cancellation, on_stream_event=on_stream_event)
            context, routed_prompt, request, rate = prepare()
            self.debug_log.emit(
                level="INFO",
                event_type="harness.chat.model.started",
                component="harness.runtime",
                message="Ordinary chat model execution started",
                correlation=correlation,
                details={
                    "route": {
                        "provider_id": route.provider_id,
                        "endpoint_origin": route.endpoint_origin,
                        "model": route.model,
                        "privacy": route.privacy,
                    },
                    "routing_receipt": routed_prompt.receipt(),
                    "messages": [item.as_dict() for item in routed_prompt.messages],
                    "context_loss": None
                    if context.loss_receipt is None
                    else context.loss_receipt.compact(),  # Source272: no id list in the log.
                },
                outcome="started",
                durable=True,
            )
            if chat_cancellation.is_set():
                raise_model_cancellation(chat_cancellation)
            def invoke(attempt):
                if model_execution is None:
                    return self._execute_model(executor, attempt, phase="chat", operation_id=f"session/{session.session_id}",
                        workload_id=f"chat/{attempt.request_id}", stream_id=stream_id, stream_kind="session", session=session,
                        canonical_operation_id=None, correlation_id=request_id, cancellation=chat_cancellation,
                        on_stream_event=on_stream_event, wait_for_capacity=True, chat_exchange=True)
                self._begin_route_activity(route, executor=executor, owner=session.session_id.removeprefix("capsule-"),
                                           purpose="chat reply")
                try:
                    observed = _validated_model_result(model_execution(attempt, chat_binding,
                        cancellation=chat_cancellation, on_stream_event=on_stream_event), expected_request_id=attempt.request_id)
                finally:
                    self._end_route_activity(route)
                self._observe_model_execution(observed, session=session, canonical_operation_id=None,
                                              phase="chat", workload_id=f"chat/{request_id}")
                return observed

            with freeze_executor_bytes_per_token(executor, rate) if rate is not None else nullcontext():
                result = self._chat_reply_attempts(executor, request, invoke, session, chat_cancellation, on_stream_event)
            if not result.content:
                raise ModelHarnessRuntimeError("model output must be nonempty text")
            active = _accepted(assistant_message(awaiting), "assistant message")
            completed_payload = {}
            assistant_payload = {"conversation_state": active.to_dict()}
            if result.chat_archive_failed or ("\n\n" + HOST_RECORD_PREFIX) in result.content:
                assistant_payload["reply_host_record"] = True
            if result.chat_limit_tokens is not None:
                completed_payload["chat_limit_tokens"] = result.chat_limit_tokens
                assistant_payload["reply_host_record"] = True

            def available_json_bytes():
                # Both v1 events must fit. The empty JSON string already occupies two bytes.
                from .harness_event_store import MAX_HARNESS_EVENT_PAYLOAD_BYTES
                shapes = ({**completed_payload, "result": {**result.as_dict(), "content": ""}},
                          {**assistant_payload, "content": ""})
                return MAX_HARNESS_EVENT_PAYLOAD_BYTES + 2 - max(
                    len(json.dumps(shape, ensure_ascii=False, separators=(",", ":")).encode()) for shape in shapes)

            def bind_original_result():
                # A nested continuation verifies its original mediated result against the fitted session receipt.
                completed_payload["original_result_sha256"] = hashlib.sha256(json.dumps(result.as_dict(),
                    sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()

            if result.chat_limit_tokens is not None:
                bind_original_result()
            content, omitted = fit_message(result.content, result.chat_limit_tokens, json_budget=available_json_bytes(),
                                           prior_archive_failure=result.chat_archive_failed)
            if omitted:
                if "original_result_sha256" not in completed_payload:
                    bind_original_result()
                assistant_payload["reply_host_record"] = True
                archive_note = "The full text could not be kept."
                if not result.chat_archive_failed:
                    try:
                        archive = self.artifacts.put_text(result.content, media_type="text/vnd.agent-rocko.large-chat; charset=utf-8")
                    except Exception as error:
                        logger.warning("Full chat reply could not be archived: %s", type(error).__name__)
                    else:
                        completed_payload["full_reply_artifact"] = assistant_payload["full_reply_artifact"] = archive.as_dict()
                        # The assistant sequence is assigned by append_command after fitting.
                        archive_note = (f"Full text: {archive.artifact_id}. Use application_history_read action recall "
                                        f"with stream_id {stream_id} and this message's sequence from search or transcript.")
                content, _ = fit_message(result.content, result.chat_limit_tokens, json_budget=available_json_bytes(),
                                         archive_note=archive_note, prior_archive_failure=result.chat_archive_failed)
            result = replace(result, content=content)
            if chat_cancellation.is_set():
                raise_model_cancellation(chat_cancellation)
            try:
                completed_payload["result"] = result.as_dict()
                extra_completed: dict[str, Any] = {"reasoning": reply_reasoning(executor, result)}
                consensus_receipt = (
                    getattr(model_execution, "consensus_receipt", None)
                    if model_execution is not None
                    else None
                )
                if isinstance(consensus_receipt, Mapping):
                    extra_completed["consensus_receipt"] = dict(consensus_receipt)
                try:  # The level rides along only when it fits, so a maximal result still completes (Source129).
                    completed_spec = HarnessEventSpec("model.execution.completed",
                        {**completed_payload, **extra_completed})
                except ValueError:
                    completed_spec = HarnessEventSpec("model.execution.completed", completed_payload)
                completion_events = (
                    *_usage_events(result),
                    completed_spec,
                    HarnessEventSpec(
                        "chat.assistant.message",
                        {
                            "content": result.content,
                            **assistant_payload,
                        },
                    ),
                )
            except (TypeError, ValueError) as exc:
                raise ModelHarnessRuntimeError(
                    "model execution completion payload exceeds its canonical "
                    "harness event bound or is invalid"
                ) from exc
        except IndeterminateModelAttempt:
            raise
        except HarnessChatExecutionPaused as exc:
            pause_token = hashlib.sha256(exc.pause_id.encode("utf-8")).hexdigest()[:24]
            self._append(
                command_name=f"chat.pause.{pause_token}",
                command={
                    "request_id": request_id,
                    "pause_id": exc.pause_id,
                    "reason": exc.reason,
                    "details": exc.details,
                },
                stream_id=stream_id,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id=request_id,
                events=(
                    HarnessEventSpec(
                        "model.execution.paused",
                        {
                            "pause_id": exc.pause_id,
                            "reason": exc.reason,
                            "details": exc.details,
                        },
                    ),
                ),
            )
            self.debug_log.emit(
                level="INFO",
                event_type="harness.chat.model.paused",
                component="harness.runtime",
                message="Ordinary chat model execution paused for an external decision",
                correlation=correlation,
                details={"pause_id": exc.pause_id, "reason": exc.reason},
                outcome="waiting",
                durable=True,
            )
            raise
        except ModelExecutionCancelled as error:
            reason = model_cancellation_cause(error, chat_cancellation)
            active = _accepted(cancel_turn(awaiting), "chat cancellation")
            self._append(
                command_name="chat.cancel",
                command={"request_id": request_id},
                stream_id=stream_id,
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id=request_id,
                events=(
                    HarnessEventSpec(
                        "model.execution.cancelled", {"reason": reason}
                    ),
                    HarnessEventSpec(
                        "chat.turn.cancelled",
                        {"conversation_state": active.to_dict()},
                    ),
                ),
            )
            self.debug_log.emit(
                level="WARNING",
                event_type="harness.chat.model.cancelled",
                component="harness.runtime",
                message="Ordinary chat model execution cancelled",
                correlation=correlation,
                outcome="cancelled",
                durable=True,
            )
            raise
        except Exception as exc:
            # chat1 (C2, M1): this row's store (the runtime's own, log_root/harness) is not one the failure reader
            # searches, so it never marks: it carries the error's code and passes on a failure a main-log row counted.
            details = _chat_failure_details(exc, "harness.chat.model.failed")
            try:
                self.debug_log.exception(
                    event_type="harness.chat.model.failed",
                    component="harness.runtime",
                    message="Ordinary chat model execution failed",
                    error=exc,
                    correlation=correlation,
                    details=details,
                )
            except Exception as log_exc:
                logger.error("chat failure diagnostic could not be saved: %s",
                             type(log_exc).__name__)
            self._save_chat_failure(session, request_id, awaiting, exc)
            raise

        self._append(
            command_name="chat.complete",
            command={
                "request_id": request_id,
                "response_sha256": result.response_sha256,
            },
            stream_id=stream_id,
            stream_kind="session",
            session=session,
            operation_id=None,
            correlation_id=request_id,
            events=completion_events,
        )
        # OW30: rely strictly on the host-set cut_short_code (never untrusted model prose)
        # to classify mid-turn rate-limited cut-short turns and skip post-turn compaction.
        cut_short_rate_limited = getattr(result, "cut_short_code", None) == "provider_rate_limited"
        self.debug_log.emit(
            level="WARNING" if cut_short_rate_limited else "INFO",
            event_type="harness.chat.model.completed",
            component="harness.runtime",
            message=(
                "Ordinary chat model execution stopped early due to provider rate limit"
                if cut_short_rate_limited
                else "Ordinary chat model execution completed"
            ),
            correlation=correlation,
            details={
                "provider_id": result.provider_id,
                "requested_model": result.requested_model,
                "observed_model": result.observed_model,
                "finish_reason": "rate_limited" if cut_short_rate_limited else result.finish_reason,
                "usage": None if result.usage is None else result.usage.as_dict(),
                "time_to_first_token_ms": result.time_to_first_token_ms,
                "process_cpu_ms": result.process_cpu_ms,
                "process_peak_rss_bytes": result.process_peak_rss_bytes,
                "request_bytes": result.request_bytes,
                "response_bytes": result.response_bytes,
            },
            outcome="rate_limited" if cut_short_rate_limited else "succeeded",
            duration_ms=result.latency_ms,
            durable=True,
        )
        if cut_short_rate_limited:
            self._quote_memory_jobs.pop(session.session_id, None)
        else:
            self._run_deferred_quote_memory(session, request_id, route=route)  # Source208: the reply is saved; now the summary.
        self._record_completed_chat_learning(
            session=session,
            request_id=request_id,
            prompt_sha256=prompt_sha256,
            routing_binding=chat_binding,
            routing_receipt=routed_prompt.receipt(),
            result=result,
        )
        return HarnessChatOutcome(
            session.session_id, request_id, "completed", result, context
        )

    def _activate(
        self, session: SessionIdentity, operation_id: str
    ) -> _OperationControl:
        stream_id = operation_stream_id(session, operation_id)
        try:
            lease = self.store.acquire_execution_lease(stream_id)
        except HarnessExecutionLeaseUnavailable as exc:
            raise ModelHarnessRuntimeError(
                "operation already has an active model executor"
            ) from exc
        control = _OperationControl(lease)
        with self._controls_lock:
            if stream_id in self._controls:
                lease.close()
                raise ModelHarnessRuntimeError(
                    "operation already has an active executor"
                )
            self._controls[stream_id] = control
            return control

    def _deactivate(
        self,
        session: SessionIdentity,
        operation_id: str,
        control: _OperationControl,
    ) -> None:
        stream_id = operation_stream_id(session, operation_id)
        with self._controls_lock:
            if self._controls.get(stream_id) is control:
                del self._controls[stream_id]
        control.lease.close()

    def _commit_active_control(
        self,
        session: SessionIdentity,
        operation_id: str,
        reason: str,
        commit: Callable[[], None],
    ) -> bool:
        stream_id = operation_stream_id(session, operation_id)
        with self._controls_lock:
            control = self._controls.get(stream_id)
            if control is None:
                return False
            return control.commit_request(reason, commit)

    @contextmanager
    def _inactive_operation_control(
        self, session: SessionIdentity, operation_id: str
    ) -> Iterator[None]:
        # Match start/rebind lock order. The active-executor control path bypasses
        # this fence so cancellation never waits behind an executing session.
        try:
            session_lease = self.store.acquire_execution_lease(session_stream_id(session))
        except HarnessExecutionLeaseUnavailable as exc:
            raise ModelHarnessRuntimeError(
                "session routing policy is being used or rebound"
            ) from exc
        try:
            try:
                operation_lease = self.store.acquire_execution_lease(
                    operation_stream_id(session, operation_id)
                )
            except HarnessExecutionLeaseUnavailable as exc:
                raise ModelHarnessRuntimeError(
                    "operation control raced with an active executor"
                ) from exc
            with operation_lease:
                yield
        finally:
            session_lease.close()

    @staticmethod
    def _operation_state(
        events: Sequence[HarnessEvent], operation: OperationIdentity
    ) -> OperationAuthorityState:
        value = _latest_state(events, "operation_state")
        if value is None:
            raise ModelHarnessRuntimeError("operation authority state is missing")
        state = OperationAuthorityState.from_dict(value)
        if state.operation != operation:
            raise ModelHarnessRuntimeError("operation authority identity mismatch")
        return state

    def _operation_identity(
        self, session: SessionIdentity, operation_id: str
    ) -> OperationIdentity:
        return OperationIdentity(
            **{
                **session.as_dict(),
                "schema_version": OPERATION_IDENTITY_SCHEMA_VERSION,
                "operation_id": operation_id,
            }
        )

    def _initialize_operation(
        self,
        session: SessionIdentity,
        operation: OperationIdentity,
        *,
        request_id: str,
        objective: str,
        inspection_paths: Sequence[str],
        repository_root: Path,
        start: bool,
    ) -> tuple[HarnessEvent, ...]:
        stream_id = operation_stream_id(session, operation.operation_id)
        events = self.store.read_stream(stream_id)
        if events:
            accepted = _latest_payload(events, "operation.objective.accepted")
            if accepted is None or accepted.get("content") != objective:
                raise ModelHarnessRuntimeError(
                    "operation objective conflicts with durable state"
                )
            expected_binding = {
                "request_id": request_id,
                "inspection_paths": list(inspection_paths),
                "repository_root_sha256": _repository_fingerprint(repository_root),
            }
            if any(
                accepted.get(key) != value for key, value in expected_binding.items()
            ):
                raise ModelHarnessRuntimeError(
                    "operation request or repository scope conflicts with durable state"
                )
            return events
        if not start:
            raise ExplicitOperationStartRequired(
                "new durable operations require explicit start=True authority"
            )
        state = OperationAuthorityState(operation=operation)
        planned = _accepted(plan_operation(state), "operation plan")
        ready = _accepted(ready_operation(planned), "operation ready")
        running = _accepted(run_operation_authority(ready), "operation run")
        claim = AssignmentClaim(
            assignment_id="repository-analysis",
            role="worker",
            owned_paths=tuple(inspection_paths),
        )
        assignments = _accepted(
            claim_assignment(AssignmentAuthorityState(), claim), "assignment claim"
        )
        cancellation = CancellationAuthorityState("running")
        return self._append(
            command_name="operation.initialize",
            command={
                "request_id": request_id,
                "objective_sha256": hashlib.sha256(objective.encode()).hexdigest(),
                "inspection_paths": list(inspection_paths),
                "repository_root_sha256": _repository_fingerprint(repository_root),
                "explicit_start": True,
            },
            stream_id=stream_id,
            stream_kind="operation",
            session=session,
            operation_id=operation.operation_id,
            correlation_id=request_id,
            events=(
                HarnessEventSpec(
                    "operation.planned", {"operation_state": planned.to_dict()}
                ),
                HarnessEventSpec(
                    "operation.ready", {"operation_state": ready.to_dict()}
                ),
                HarnessEventSpec(
                    "operation.objective.accepted",
                    {
                        "content": objective,
                        "explicit_start": True,
                        "request_id": request_id,
                        "inspection_paths": list(inspection_paths),
                        "repository_root_sha256": _repository_fingerprint(
                            repository_root
                        ),
                    },
                ),
                HarnessEventSpec(
                    "operation.started",
                    {
                        "operation_state": running.to_dict(),
                        "cancellation_state": cancellation.to_dict(),
                    },
                ),
                HarnessEventSpec(
                    "operation.assignment.claimed",
                    {
                        "assignment_state": assignments.to_dict(),
                        "worker_identity": self._worker_identity(),
                    },
                ),
            ),
        )

    def _worker_identity(self) -> str:
        route = self.worker.route
        return f"worker:{route.provider_id}:{route.model}"

    def _reviewer_identity(self) -> str:
        route = self.reviewer.route
        return f"reviewer:{route.provider_id}:{route.model}"

    def _context(
        self, session: SessionIdentity, operation_id: str
    ) -> HarnessContextProjection:
        session_events = self.store.read_stream(session_stream_id(session))
        operation_events = self.store.read_stream(
            operation_stream_id(session, operation_id)
        )
        projector = self._chat_context_projector(
            self.worker, phase="operation.repository-analysis.worker", system_context=None,
        )
        context = projector((*session_events, *operation_events))
        self._observe_context_projection(
            context,
            session_id=session.session_id,
            operation_id=operation_id,
            request_id=None,
            phase="operation",
        )
        return context

    def _handle_interruption(
        self,
        *,
        session: SessionIdentity,
        operation: OperationIdentity,
        request_id: str,
        stage: str,
        attempt: int,
        worker_attempt: int | None = None,
        control: _OperationControl,
    ) -> str:
        reason = control.reason or "cancel"
        interruption_payload: dict[str, Any] = {
            "attempt": attempt,
            "reason": reason,
        }
        if worker_attempt is not None:
            interruption_payload["worker_attempt"] = worker_attempt
        stream_id = operation_stream_id(session, operation.operation_id)
        events = self.store.read_stream(stream_id)
        state = self._operation_state(events, operation)
        if reason == "steer":
            self._append(
                command_name=f"operation.{stage}.steer-interrupt.{len(events)}",
                command={
                    "request_id": request_id,
                    "stage": stage,
                    "attempt": attempt,
                    "reason": reason,
                },
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation.operation_id,
                correlation_id=request_id,
                events=(
                    HarnessEventSpec(
                        f"model.{stage}.superseded",
                        interruption_payload,
                    ),
                ),
            )
            return reason
        if reason == "pause":
            paused = _accepted(pause_operation_authority(state), "operation pause")
            self._append(
                command_name=f"operation.{stage}.pause.{len(events)}",
                command={
                    "request_id": request_id,
                    "stage": stage,
                    "attempt": attempt,
                    "reason": reason,
                },
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation.operation_id,
                correlation_id=request_id,
                events=(
                    HarnessEventSpec(
                        f"model.{stage}.interrupted",
                        interruption_payload,
                    ),
                    HarnessEventSpec(
                        "operation.paused",
                        {
                            "operation_state": paused.to_dict(),
                            "cancellation_state": CancellationAuthorityState(
                                "paused"
                            ).to_dict(),
                        },
                    ),
                ),
            )
            raise HarnessOperationPaused(
                "operation paused with durable continuation state"
            )
        stopped = _accepted(stop_operation(state), "operation cancellation")
        cancelled = _accepted(
            cancel_authority(CancellationAuthorityState(state.status)),
            "cancellation authority",
        )
        self._append(
            command_name=f"operation.{stage}.cancel.{len(events)}",
            command={
                "request_id": request_id,
                "stage": stage,
                "attempt": attempt,
                "reason": reason,
            },
            stream_id=stream_id,
            stream_kind="operation",
            session=session,
            operation_id=operation.operation_id,
            correlation_id=request_id,
            events=(
                HarnessEventSpec(
                    f"model.{stage}.interrupted",
                    interruption_payload,
                ),
                HarnessEventSpec(
                    "operation.cancelled",
                    {
                        "operation_state": stopped.to_dict(),
                        "cancellation_state": cancelled.to_dict(),
                    },
                ),
            ),
        )
        raise HarnessOperationCancelled(
            "operation cancelled with late-result rejection"
        )

    @using_primary
    def analyze_repository(
        self,
        session: SessionIdentity,
        *,
        operation_id: str,
        request_id: str,
        objective: str,
        repository_root: str | Path,
        inspection_paths: Sequence[str] = ("src",),
        start: bool = False,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> HarnessOperationOutcome:
        self._require_running()
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        if not isinstance(objective, str) or not objective:
            raise ValueError("objective must be nonempty text")
        if len(objective) > 32 * 1024:
            raise ValueError("objective exceeds the durable operation limit")
        if (
            isinstance(inspection_paths, (str, bytes, bytearray))
            or not isinstance(inspection_paths, Sequence)
            or not inspection_paths
            or len(inspection_paths) > 128
            or any(not isinstance(item, str) or not item for item in inspection_paths)
        ):
            raise ValueError("inspection_paths must be a bounded nonempty sequence")
        if self.reviewer is None:
            prior = self.store.read_stream(operation_stream_id(session, operation_id))
            if _latest_payload(prior, "operation.completed") is None:
                raise ModelProviderError("reviewer_unavailable", "Add an independent reviewer in Connections before running reviewed work")
        normalized_inspection_paths = tuple(inspection_paths)
        resolved_repository_root = Path(repository_root).resolve(strict=True)
        if not resolved_repository_root.is_dir():
            raise ValueError("repository_root must be a directory")
        try:
            session_lease = self.store.acquire_execution_lease(
                session_stream_id(session)
            )
        except HarnessExecutionLeaseUnavailable as exc:
            raise ModelHarnessRuntimeError(
                "session routing policy is being used or rebound"
            ) from exc
        control: _OperationControl | None = None
        try:
            self._ensure_session(session, policy_only=True)
            operation = self._operation_identity(session, operation_id)
            control = self._activate(session, operation_id)
            initial_events = self._initialize_operation(
                session,
                operation,
                request_id=request_id,
                objective=objective,
                inspection_paths=normalized_inspection_paths,
                repository_root=resolved_repository_root,
                start=start,
            )
        except BaseException:
            if control is not None:
                self._deactivate(session, operation_id, control)
            raise
        finally:
            session_lease.close()
        if control is None:  # pragma: no cover - guarded by the setup block
            raise ModelHarnessRuntimeError("operation control was not initialized")
        try:
            return self._analyze_repository_active(
                session=session,
                operation=operation,
                initial_events=initial_events,
                request_id=request_id,
                objective=objective,
                repository_root=resolved_repository_root,
                inspection_paths=normalized_inspection_paths,
                control=control,
                on_stream_event=on_stream_event,
            )
        finally:
            self._deactivate(session, operation_id, control)

    def _analyze_repository_active(
        self,
        *,
        session: SessionIdentity,
        operation: OperationIdentity,
        initial_events: Sequence[HarnessEvent],
        request_id: str,
        objective: str,
        repository_root: Path,
        inspection_paths: Sequence[str],
        control: _OperationControl,
        on_stream_event: Callable[[ModelStreamEvent], None] | None,
    ) -> HarnessOperationOutcome:
        operation_id = operation.operation_id
        stream_id = operation_stream_id(session, operation_id)
        events = tuple(initial_events)
        terminal = _latest_payload(events, "operation.completed")
        if terminal is not None:
            reviewer_completion = _latest_payload(events, "model.reviewer.completed")
            if reviewer_completion is not None:
                _model_result(reviewer_completion["result"])
            return HarnessOperationOutcome(
                session.session_id,
                operation_id,
                request_id,
                "completed",
                _artifact(terminal["artifact"]),
                ReceiptIdentity(**terminal["verification_receipt"]),
                ReviewVerdict.from_dict(terminal["review"]),
                _model_result(terminal["result"]),
                replayed=True,
            )
        state = self._operation_state(events, operation)
        if state.status == "stopped":
            raise HarnessOperationCancelled("operation is durably cancelled")
        if state.status == "paused":
            resumed = _accepted(resume_operation_authority(state), "operation resume")
            self._append(
                command_name=f"operation.resume.{len(events)}",
                command={"request_id": request_id, "operation_id": operation_id},
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation_id,
                correlation_id=request_id,
                events=(
                    HarnessEventSpec(
                        "operation.resumed",
                        {
                            "operation_state": resumed.to_dict(),
                            "cancellation_state": CancellationAuthorityState(
                                "running"
                            ).to_dict(),
                        },
                    ),
                ),
            )
        correlation = {
            "session_id": session.session_id,
            "operation_id": operation_id,
            "request_id": request_id,
        }
        return self._run_repository_analysis(
            session=session,
            operation=operation,
            request_id=request_id,
            objective=objective,
            repository_root=repository_root,
            inspection_paths=inspection_paths,
            control=control,
            correlation=correlation,
            on_stream_event=on_stream_event,
        )

    def _run_repository_analysis(
        self,
        *,
        session: SessionIdentity,
        operation: OperationIdentity,
        request_id: str,
        objective: str,
        repository_root: str | Path,
        inspection_paths: Sequence[str],
        control: _OperationControl,
        correlation: Mapping[str, str],
        on_stream_event: Callable[[ModelStreamEvent], None] | None,
    ) -> HarnessOperationOutcome:
        stream_id = operation_stream_id(session, operation.operation_id)
        events = self.store.read_stream(stream_id)
        inspection_payload = _latest_payload(events, "operation.inspection.completed")
        if inspection_payload is None:
            inspection = inspect_repository(repository_root, inspection_paths)
            inspection_artifact = self.artifacts.put_text(
                inspection,
                media_type="application/vnd.agent-rocko.repository-inspection+json",
            )
            self._append(
                command_name="operation.inspect",
                command={
                    "request_id": request_id,
                    "inspection_paths": list(inspection_paths),
                    "inspection_sha256": inspection_artifact.sha256,
                },
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation.operation_id,
                correlation_id=request_id,
                events=(
                    HarnessEventSpec(
                        "operation.inspection.completed",
                        {
                            "content": inspection,
                            "artifact": inspection_artifact.as_dict(),
                        },
                    ),
                ),
            )
        else:
            self.artifacts.read(_artifact(inspection_payload["artifact"]))

        while True:
            events = self.store.read_stream(stream_id)
            latest_steer_sequence = max(
                (
                    event.sequence
                    for event in events
                    if event.event_type == "operation.steer.accepted"
                ),
                default=0,
            )
            worker_completed_events = [
                event
                for event in events
                if event.event_type == "model.worker.completed"
            ]
            worker_event = (
                worker_completed_events[-1] if worker_completed_events else None
            )
            worker_start_event = (
                None
                if worker_event is None
                else next(
                    (
                        event
                        for event in reversed(events)
                        if event.event_type == "model.worker.started"
                        and event.payload.get("attempt")
                        == worker_event.payload.get("attempt")
                    ),
                    None,
                )
            )
            need_worker = (
                worker_event is None
                or worker_start_event is None
                or worker_start_event.sequence < latest_steer_sequence
            )
            if need_worker:
                starts = [
                    event
                    for event in events
                    if event.event_type == "model.worker.started"
                ]
                interrupted_attempts = {
                    event.payload.get("attempt")
                    for event in events
                    if event.event_type
                    in {
                        "model.worker.interrupted",
                        "model.worker.superseded",
                        "model.worker.failed",
                    }
                }
                completed_attempts = {
                    event.payload.get("attempt")
                    for event in events
                    if event.event_type == "model.worker.completed"
                }
                if starts:
                    latest_attempt = starts[-1].payload.get("attempt")
                    if latest_attempt not in interrupted_attempts | completed_attempts:
                        raise IndeterminateModelAttempt(
                            "prior worker model attempt has no terminal receipt; automatic replay is refused"
                        )
                attempt = len(starts) + 1
                rate = route_bytes_per_token(self.worker.route, getattr(self.worker, "limits_scope", None))
                with freeze_executor_bytes_per_token(self.worker, rate):
                    context = self._context(session, operation.operation_id)
                    routed_prompt = self._routed_prompt(
                        "operation.repository-analysis.worker",
                        self.worker,
                        context.messages,
                    )
                model_request_id = _hash_id("worker-request", request_id, str(attempt))
                route = self.worker.route
                self._append(
                    command_name=f"operation.worker.start.{attempt}",
                    command={
                        "request_id": request_id,
                        "attempt": attempt,
                        "context_heads": dict(context.source_heads),
                    },
                    stream_id=stream_id,
                    stream_kind="operation",
                    session=session,
                    operation_id=operation.operation_id,
                    correlation_id=request_id,
                    events=(
                        HarnessEventSpec(
                            "model.worker.started",
                            {
                                "attempt": attempt,
                                "model_request_id": model_request_id,
                                "provider_id": route.provider_id,
                                "endpoint_origin": route.endpoint_origin,
                                "requested_model": route.model,
                                "privacy": route.privacy,
                                "context_receipt": _context_receipt(context),
                                "routing_receipt": routed_prompt.receipt(),
                            },
                        ),
                    ),
                )
                self.debug_log.emit(
                    level="INFO",
                    event_type="harness.operation.worker.started",
                    component="harness.runtime",
                    message="Durable repository-analysis worker started",
                    correlation=correlation,
                    details={
                        "attempt": attempt,
                        "route": {
                            "provider_id": route.provider_id,
                            "endpoint_origin": route.endpoint_origin,
                            "model": route.model,
                            "privacy": route.privacy,
                        },
                        "routing_receipt": routed_prompt.receipt(),
                        "messages": [
                            message.as_dict() for message in routed_prompt.messages
                        ],
                    },
                    outcome="started",
                    durable=True,
                )
                try:
                    operation_cancellation = _CombinedCancellationSignal(
                        control.signal, self._shutdown_signal
                    )
                    with freeze_executor_bytes_per_token(self.worker, rate):
                        result = self._execute_model(
                            self.worker,
                            ModelRequest(
                                request_id=model_request_id,
                                messages=routed_prompt.messages,
                                temperature=self.model_temperature,
                                stream=True,
                            ),
                            phase="worker",
                            operation_id=operation.operation_id,
                            workload_id=f"worker/{model_request_id}",
                            stream_id=stream_id,
                            stream_kind="operation",
                            session=session,
                            canonical_operation_id=operation.operation_id,
                            correlation_id=request_id,
                            cancellation=operation_cancellation,
                            on_stream_event=on_stream_event,
                        )
                    _bounded_output(result.content)
                    if operation_cancellation.is_set():
                        raise ModelExecutionCancelled()
                except ModelExecutionCancelled:
                    reason = self._handle_interruption(
                        session=session,
                        operation=operation,
                        request_id=request_id,
                        stage="worker",
                        attempt=attempt,
                        control=control,
                    )
                    if reason == "steer":
                        control.reset_after_steer()
                        continue
                    raise
                except (ModelProviderError, ModelHarnessRuntimeError) as exc:
                    error_code = getattr(exc, "code", "runtime_error")
                    self._append(
                        command_name=f"operation.worker.fail.{attempt}",
                        command={
                            "request_id": request_id,
                            "attempt": attempt,
                            "error_code": error_code,
                        },
                        stream_id=stream_id,
                        stream_kind="operation",
                        session=session,
                        operation_id=operation.operation_id,
                        correlation_id=request_id,
                        events=(
                            HarnessEventSpec(
                                "model.worker.failed",
                                {"attempt": attempt, "error_code": error_code},
                            ),
                        ),
                    )
                    self.debug_log.exception(
                        event_type="harness.operation.worker.failed",
                        component="harness.runtime",
                        message="Durable repository-analysis worker failed",
                        error=exc,
                        correlation=correlation,
                        details={"attempt": attempt},
                    )
                    raise
                worker_artifact = self.artifacts.put_text(result.content)
                self._append(
                    command_name=f"operation.worker.complete.{attempt}",
                    command={
                        "request_id": request_id,
                        "attempt": attempt,
                        "response_sha256": result.response_sha256,
                        "artifact_sha256": worker_artifact.sha256,
                    },
                    stream_id=stream_id,
                    stream_kind="operation",
                    session=session,
                    operation_id=operation.operation_id,
                    correlation_id=request_id,
                    events=(
                        HarnessEventSpec(
                            "model.worker.completed",
                            {
                                "attempt": attempt,
                                "result": result.as_dict(),
                                "artifact": worker_artifact.as_dict(),
                            },
                        ),
                    ),
                )
                events = self.store.read_stream(stream_id)
                steering_payload = _latest_state(events, "steering_state")
                steering = (
                    SteeringAuthorityState()
                    if steering_payload is None
                    else SteeringAuthorityState.from_dict(steering_payload)
                )
                handled_ids = []
                for steer_id, record in steering.steers.items():
                    if record.handled_at is None:
                        steering = mark_steer_handled(steering, steer_id)
                        handled_ids.append(steer_id)
                if handled_ids:
                    self._append(
                        command_name=f"operation.steer.handle.{attempt}",
                        command={"request_id": request_id, "steer_ids": handled_ids},
                        stream_id=stream_id,
                        stream_kind="operation",
                        session=session,
                        operation_id=operation.operation_id,
                        correlation_id=request_id,
                        events=(
                            HarnessEventSpec(
                                "operation.steer.handled",
                                {
                                    "steer_ids": handled_ids,
                                    "steering_state": steering.to_dict(),
                                },
                            ),
                        ),
                    )
                worker_event = _latest_event(
                    self.store.read_stream(stream_id), "model.worker.completed"
                )
            if worker_event is None:
                raise ModelHarnessRuntimeError("worker completion event is missing")
            result = _model_result(worker_event.payload["result"])
            worker_artifact = _artifact(worker_event.payload["artifact"])
            self.artifacts.read(worker_artifact)

            evidence_id = f"worker-evidence-{worker_event.payload['attempt']}"
            receipt_id = f"verification-receipt-{worker_event.payload['attempt']}"
            verification_event = next(
                (
                    event
                    for event in reversed(self.store.read_stream(stream_id))
                    if event.event_type == "operation.verification.recorded"
                    and event.payload.get("attempt") == worker_event.payload["attempt"]
                ),
                None,
            )
            if verification_event is None:
                evidence_state = EvidenceAuthorityState()
                evidence_state = record_evidence(
                    evidence_state,
                    evidence_id,
                    tuple(inspection_paths),
                    receipt_id,
                )
                receipt = ReceiptIdentity(
                    **{
                        **operation.as_dict(),
                        "schema_version": RECEIPT_IDENTITY_SCHEMA_VERSION,
                        "job_id": f"verification-job-{worker_event.payload['attempt']}",
                        "receipt_id": receipt_id,
                    }
                )
                command = f"internal.verify-content-addressed-artifact sha256:{worker_artifact.sha256}"
                observation = {
                    "receipt": receipt.as_dict(),
                    "command": command,
                    "exit_code": 0,
                    "watched_paths": list(inspection_paths),
                    "owned_paths": list(inspection_paths),
                }
                receipt_state = _accepted(
                    admit_receipt(ReceiptAuthorityState(), observation),
                    "receipt admission",
                )
                verification = _accepted(
                    verify_observation(
                        observation,
                        receipt_authority=receipt_state,
                        operation=operation,
                    ),
                    "verification admission",
                )
                self._append(
                    command_name=f"operation.verify.{worker_event.payload['attempt']}",
                    command={
                        "request_id": request_id,
                        "attempt": worker_event.payload["attempt"],
                        "artifact_sha256": worker_artifact.sha256,
                    },
                    stream_id=stream_id,
                    stream_kind="operation",
                    session=session,
                    operation_id=operation.operation_id,
                    correlation_id=request_id,
                    events=(
                        HarnessEventSpec(
                            "operation.evidence.recorded",
                            {
                                "attempt": worker_event.payload["attempt"],
                                "evidence_state": evidence_state.to_dict(),
                            },
                        ),
                        HarnessEventSpec(
                            "operation.verification.recorded",
                            {
                                "attempt": worker_event.payload["attempt"],
                                "receipt_state": receipt_state.to_dict(),
                                "verification_state": verification.to_dict(),
                            },
                        ),
                    ),
                )
            else:
                verification = VerificationAuthorityState.from_dict(
                    verification_event.payload["verification_state"]
                )
                receipt = verification.receipt

            events = self.store.read_stream(stream_id)
            worker_start_event = next(
                (
                    event
                    for event in reversed(events)
                    if event.event_type == "model.worker.started"
                    and event.payload.get("attempt")
                    == worker_event.payload.get("attempt")
                ),
                None,
            )
            if worker_start_event is None:
                raise ModelHarnessRuntimeError("worker start receipt is missing")
            if any(
                event.event_type == "operation.steer.accepted"
                and event.sequence > worker_start_event.sequence
                for event in events
            ):
                continue
            state = self._operation_state(events, operation)
            if state.status == "running":
                reviewing = _accepted(review_operation(state), "operation review")
                self._append(
                    command_name=f"operation.review.start.{worker_event.payload['attempt']}",
                    command={
                        "request_id": request_id,
                        "attempt": worker_event.payload["attempt"],
                    },
                    stream_id=stream_id,
                    stream_kind="operation",
                    session=session,
                    operation_id=operation.operation_id,
                    correlation_id=request_id,
                    events=(
                        HarnessEventSpec(
                            "operation.review.started",
                            {
                                "attempt": worker_event.payload["attempt"],
                                "operation_state": reviewing.to_dict(),
                                "cancellation_state": CancellationAuthorityState(
                                    "reviewing"
                                ).to_dict(),
                            },
                        ),
                    ),
                )
            worker_attempt = int(worker_event.payload["attempt"])
            review_events = self.store.read_stream(stream_id)
            review_event = next(
                (
                    event
                    for event in reversed(review_events)
                    if event.event_type == "operation.review.recorded"
                    and event.payload.get("attempt") == worker_attempt
                ),
                None,
            )
            if review_event is None:
                reviewer_starts = [
                    event
                    for event in review_events
                    if event.event_type == "model.reviewer.started"
                    and event.payload.get("worker_attempt") == worker_attempt
                ]
                reviewer_terminals = {
                    event.payload.get("attempt")
                    for event in review_events
                    if event.event_type
                    in {
                        "model.reviewer.completed",
                        "model.reviewer.interrupted",
                        "model.reviewer.superseded",
                        "model.reviewer.failed",
                    }
                    and event.payload.get("worker_attempt") == worker_attempt
                }
                if reviewer_starts:
                    latest_reviewer_attempt = reviewer_starts[-1].payload.get("attempt")
                    if latest_reviewer_attempt not in reviewer_terminals:
                        raise IndeterminateModelAttempt(
                            "prior reviewer model attempt has no terminal receipt; "
                            "automatic replay is refused"
                        )
                reviewer_attempt = len(reviewer_starts) + 1
                reviewer_request_id = _hash_id(
                    "review-request",
                    request_id,
                    str(worker_attempt),
                    str(reviewer_attempt),
                )
                reviewer_base_messages = (
                    ModelMessage("system", self.system_prompt),
                    ModelMessage(
                        "user",
                        json.dumps(
                            {
                                "objective": objective,
                                "artifact_sha256": worker_artifact.sha256,
                                "worker_output": result.content,
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                    ),
                )
                rate = route_bytes_per_token(self.reviewer.route, getattr(self.reviewer, "limits_scope", None))
                with freeze_executor_bytes_per_token(self.reviewer, rate):
                    routed_reviewer_prompt = self._routed_prompt(
                        "operation.repository-analysis.reviewer",
                        self.reviewer,
                        reviewer_base_messages,
                    )
                route = self.reviewer.route
                self._append(
                    command_name=(
                        f"operation.reviewer.start.{worker_attempt}.{reviewer_attempt}"
                    ),
                    command={
                        "request_id": request_id,
                        "worker_attempt": worker_attempt,
                        "attempt": reviewer_attempt,
                    },
                    stream_id=stream_id,
                    stream_kind="operation",
                    session=session,
                    operation_id=operation.operation_id,
                    correlation_id=request_id,
                    events=(
                        HarnessEventSpec(
                            "model.reviewer.started",
                            {
                                "attempt": reviewer_attempt,
                                "worker_attempt": worker_attempt,
                                "model_request_id": reviewer_request_id,
                                "provider_id": route.provider_id,
                                "endpoint_origin": route.endpoint_origin,
                                "requested_model": route.model,
                                "privacy": route.privacy,
                                "routing_receipt": routed_reviewer_prompt.receipt(),
                            },
                        ),
                    ),
                )
                self.debug_log.emit(
                    level="INFO",
                    event_type="harness.operation.reviewer.started",
                    component="harness.runtime",
                    message="Independent model review started",
                    correlation=correlation,
                    details={
                        "worker_attempt": worker_attempt,
                        "reviewer_attempt": reviewer_attempt,
                        "routing_receipt": routed_reviewer_prompt.receipt(),
                        "messages": [
                            message.as_dict()
                            for message in routed_reviewer_prompt.messages
                        ],
                    },
                    outcome="started",
                    durable=True,
                )
                try:
                    review_cancellation = _CombinedCancellationSignal(
                        control.signal, self._shutdown_signal
                    )
                    with freeze_executor_bytes_per_token(self.reviewer, rate):
                        reviewer_result = self._execute_model(
                            self.reviewer,
                            ModelRequest(
                                request_id=reviewer_request_id,
                                messages=routed_reviewer_prompt.messages,
                                stream=False,
                                temperature=0,
                                require_json_object=True,
                            ),
                            phase="reviewer",
                            operation_id=operation.operation_id,
                            workload_id=f"reviewer/{reviewer_request_id}",
                            stream_id=stream_id,
                            stream_kind="operation",
                            session=session,
                            canonical_operation_id=operation.operation_id,
                            correlation_id=request_id,
                            cancellation=review_cancellation,
                        )
                    if review_cancellation.is_set():
                        raise ModelExecutionCancelled()
                    review_payload = parse_strict_reviewer_verdict(
                        reviewer_result.content,
                        (worker_artifact.sha256,),
                    )
                except ModelExecutionCancelled:
                    reason = self._handle_interruption(
                        session=session,
                        operation=operation,
                        request_id=request_id,
                        stage="reviewer",
                        attempt=reviewer_attempt,
                        worker_attempt=worker_attempt,
                        control=control,
                    )
                    if reason == "steer":
                        control.reset_after_steer()
                        continue
                    raise
                except (
                    ModelProviderError,
                    ModelHarnessRuntimeError,
                    TypeError,
                    ValueError,
                ) as exc:
                    error_code = getattr(exc, "code", "invalid_reviewer_result")
                    self._append(
                        command_name=(
                            f"operation.reviewer.fail.{worker_attempt}.{reviewer_attempt}"
                        ),
                        command={
                            "request_id": request_id,
                            "worker_attempt": worker_attempt,
                            "attempt": reviewer_attempt,
                            "error_code": error_code,
                        },
                        stream_id=stream_id,
                        stream_kind="operation",
                        session=session,
                        operation_id=operation.operation_id,
                        correlation_id=request_id,
                        events=(
                            HarnessEventSpec(
                                "model.reviewer.failed",
                                {
                                    "attempt": reviewer_attempt,
                                    "worker_attempt": worker_attempt,
                                    "error_code": error_code,
                                },
                            ),
                        ),
                    )
                    self.debug_log.exception(
                        event_type="harness.operation.reviewer.failed",
                        component="harness.runtime",
                        message="Independent model review failed",
                        error=exc,
                        correlation=correlation,
                        details={
                            "worker_attempt": worker_attempt,
                            "reviewer_attempt": reviewer_attempt,
                        },
                    )
                    raise
                verdict = ReviewVerdict(
                    reviewer_identity=self._reviewer_identity(),
                    worker_identity=self._worker_identity(),
                    assignment_id="repository-analysis",
                    verification_receipt_id=receipt.receipt_id,
                    verdict=review_payload["verdict"],
                    evidence_ids=(evidence_id,),
                )
                review_state = _accepted(
                    record_review_verdict(
                        ReviewAuthorityState(),
                        verdict,
                        ReviewBinding(
                            worker_identity=self._worker_identity(),
                            assignment_id="repository-analysis",
                            verification_receipt_id=receipt.receipt_id,
                            evidence_ids=(evidence_id,),
                        ),
                    ),
                    "independent review",
                )
                self._append(
                    command_name=f"operation.review.complete.{worker_attempt}",
                    command={
                        "request_id": request_id,
                        "attempt": worker_attempt,
                        "verdict": verdict.verdict,
                    },
                    stream_id=stream_id,
                    stream_kind="operation",
                    session=session,
                    operation_id=operation.operation_id,
                    correlation_id=request_id,
                    events=(
                        HarnessEventSpec(
                            "model.reviewer.completed",
                            {
                                "attempt": reviewer_attempt,
                                "worker_attempt": worker_attempt,
                                "result": reviewer_result.as_dict(),
                            },
                        ),
                        HarnessEventSpec(
                            "operation.review.recorded",
                            {
                                "attempt": worker_attempt,
                                "review_state": review_state.to_dict(),
                                "summary": review_payload["summary"],
                            },
                        ),
                    ),
                )
            else:
                reviewer_completion = next(
                    (event for event in reversed(review_events)
                     if event.event_type == "model.reviewer.completed"
                     and event.payload.get("worker_attempt") == worker_attempt
                     and event.sequence < review_event.sequence),
                    None,
                )
                if reviewer_completion is not None:
                    _model_result(reviewer_completion.payload["result"])
                review_state = ReviewAuthorityState.from_dict(
                    review_event.payload["review_state"]
                )
                verdict = review_state.verdict
                if verdict is None:
                    raise ModelHarnessRuntimeError("review event has no verdict")

            if any(
                event.event_type == "operation.steer.accepted"
                and event.sequence > worker_start_event.sequence
                for event in self.store.read_stream(stream_id)
            ):
                continue
            if not review_state.approved:
                return HarnessOperationOutcome(
                    session.session_id,
                    operation.operation_id,
                    request_id,
                    "review_required",
                    worker_artifact,
                    receipt,
                    verdict,
                    result,
                )
            if not control.mark_terminal():
                reason = self._handle_interruption(
                    session=session,
                    operation=operation,
                    request_id=request_id,
                    stage="completion",
                    attempt=worker_attempt,
                    control=control,
                )
                if reason == "steer":
                    control.reset_after_steer()
                    continue
                raise ModelHarnessRuntimeError(
                    "terminal operation control did not produce a terminal state"
                )
            events = self.store.read_stream(stream_id)
            steering_payload = _latest_state(events, "steering_state")
            steering = (
                SteeringAuthorityState()
                if steering_payload is None
                else SteeringAuthorityState.from_dict(steering_payload)
            )
            steering = record_steering_review(steering)
            if not steering.complete_allowed:
                raise ModelHarnessRuntimeError("unreviewed steering blocks completion")
            state = self._operation_state(events, operation)
            completed = _accepted(
                complete_operation(state, receipt), "operation completion"
            )
            cancellation = _accepted(
                complete_cancellation(CancellationAuthorityState("reviewing")),
                "cancellation completion",
            )
            self._append(
                command_name="operation.complete",
                command={
                    "request_id": request_id,
                    "artifact_sha256": worker_artifact.sha256,
                    "receipt_id": receipt.receipt_id,
                },
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation.operation_id,
                correlation_id=request_id,
                events=(
                    HarnessEventSpec(
                        "operation.completed",
                        {
                            "operation_state": completed.to_dict(),
                            "cancellation_state": cancellation.to_dict(),
                            "steering_state": steering.to_dict(),
                            "artifact": worker_artifact.as_dict(),
                            "verification_receipt": receipt.as_dict(),
                            "review": verdict.as_dict(),
                            "result": result.as_dict(),
                        },
                    ),
                ),
            )
            self.debug_log.emit(
                level="INFO",
                event_type="harness.operation.completed",
                component="harness.runtime",
                message="Durable repository-analysis operation completed",
                correlation=correlation,
                details={
                    "artifact": worker_artifact.as_dict(),
                    "verification_receipt": receipt.as_dict(),
                    "review": verdict.as_dict(),
                    "provider_id": result.provider_id,
                    "requested_model": result.requested_model,
                    "observed_model": result.observed_model,
                    "process_cpu_ms": result.process_cpu_ms,
                    "process_peak_rss_bytes": result.process_peak_rss_bytes,
                    "request_bytes": result.request_bytes,
                    "response_bytes": result.response_bytes,
                },
                outcome="succeeded",
                duration_ms=result.latency_ms,
                durable=True,
            )
            return HarnessOperationOutcome(
                session.session_id,
                operation.operation_id,
                request_id,
                "completed",
                worker_artifact,
                receipt,
                verdict,
                result,
            )

    def steer_operation(
        self,
        session: SessionIdentity,
        *,
        operation_id: str,
        steer_id: str,
        instruction: str,
    ) -> dict[str, Any]:
        if (
            not isinstance(instruction, str)
            or not instruction
            or len(instruction) > MAX_STEER_CHARS
        ):
            raise ValueError("steering instruction must be bounded nonempty text")
        operation = self._operation_identity(session, operation_id)
        stream_id = operation_stream_id(session, operation_id)

        def commit_steer() -> None:
            events = self.store.read_stream(stream_id)
            state = self._operation_state(events, operation)
            if state.status not in {"running", "reviewing"}:
                raise ModelHarnessRuntimeError(
                    "operation cannot be steered in its current state"
                )
            current_value = _latest_state(events, "steering_state")
            steering = (
                SteeringAuthorityState()
                if current_value is None
                else SteeringAuthorityState.from_dict(current_value)
            )
            steering = record_steer(steering, steer_id)
            self._append(
                command_name=f"operation.steer.{steer_id}",
                command={
                    "operation_id": operation_id,
                    "steer_id": steer_id,
                    "instruction_sha256": hashlib.sha256(
                        instruction.encode()
                    ).hexdigest(),
                },
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation_id,
                correlation_id=_hash_id("steer", operation_id, steer_id),
                events=(
                    HarnessEventSpec(
                        "operation.steer.accepted",
                        {
                            "steer_id": steer_id,
                            "content": instruction,
                            "steering_state": steering.to_dict(),
                        },
                    ),
                ),
            )

        interrupted = self._commit_active_control(
            session, operation_id, "steer", commit_steer
        )
        if not interrupted:
            with self._inactive_operation_control(session, operation_id):
                commit_steer()
        return {
            "status": "accepted",
            "steer_id": steer_id,
            "interrupted_active_model": interrupted,
        }

    def pause_operation(
        self, session: SessionIdentity, *, operation_id: str, pause_id: str
    ) -> dict[str, Any]:
        operation = self._operation_identity(session, operation_id)
        stream_id = operation_stream_id(session, operation_id)

        def commit_pause_request() -> None:
            events = self.store.read_stream(stream_id)
            state = self._operation_state(events, operation)
            if state.status not in {"running", "reviewing"}:
                raise ModelHarnessRuntimeError(
                    "only a running or reviewing operation can be paused"
                )
            self._append(
                command_name=f"operation.pause.request.{pause_id}",
                command={"operation_id": operation_id, "pause_id": pause_id},
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation_id,
                correlation_id=_hash_id("pause", operation_id, pause_id),
                events=(
                    HarnessEventSpec(
                        "operation.pause.requested", {"pause_id": pause_id}
                    ),
                ),
            )

        if self._commit_active_control(
            session, operation_id, "pause", commit_pause_request
        ):
            return {"status": "pause_requested", "active": True}
        with self._inactive_operation_control(session, operation_id):
            events = self.store.read_stream(stream_id)
            state = self._operation_state(events, operation)
            if state.status not in {"running", "reviewing"}:
                raise ModelHarnessRuntimeError(
                    "only a running or reviewing operation can be paused"
                )
            paused = _accepted(pause_operation_authority(state), "operation pause")
            self._append(
                command_name=f"operation.pause.{pause_id}",
                command={"operation_id": operation_id, "pause_id": pause_id},
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation_id,
                correlation_id=_hash_id("pause", operation_id, pause_id),
                events=(
                    HarnessEventSpec(
                        "operation.paused",
                        {
                            "pause_id": pause_id,
                            "operation_state": paused.to_dict(),
                            "cancellation_state": CancellationAuthorityState(
                                "paused"
                            ).to_dict(),
                        },
                    ),
                ),
            )
        return {"status": "paused", "active": False}

    def cancel_operation(
        self, session: SessionIdentity, *, operation_id: str, cancellation_id: str
    ) -> dict[str, Any]:
        operation = self._operation_identity(session, operation_id)
        stream_id = operation_stream_id(session, operation_id)

        def commit_cancel_request() -> None:
            events = self.store.read_stream(stream_id)
            state = self._operation_state(events, operation)
            if state.status in {"completed", "stopped"}:
                raise ModelHarnessRuntimeError("operation is already terminal")
            self._append(
                command_name=f"operation.cancel.request.{cancellation_id}",
                command={
                    "operation_id": operation_id,
                    "cancellation_id": cancellation_id,
                },
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation_id,
                correlation_id=_hash_id("cancel", operation_id, cancellation_id),
                events=(
                    HarnessEventSpec(
                        "operation.cancel.requested",
                        {"cancellation_id": cancellation_id},
                    ),
                ),
            )

        if self._commit_active_control(
            session, operation_id, "cancel", commit_cancel_request
        ):
            return {"status": "cancel_requested", "active": True}
        with self._inactive_operation_control(session, operation_id):
            events = self.store.read_stream(stream_id)
            state = self._operation_state(events, operation)
            if state.status in {"completed", "stopped"}:
                raise ModelHarnessRuntimeError("operation is already terminal")
            stopped = _accepted(stop_operation(state), "operation cancellation")
            cancelled = _accepted(
                cancel_authority(CancellationAuthorityState(state.status)),
                "cancellation authority",
            )
            self._append(
                command_name=f"operation.cancel.{cancellation_id}",
                command={
                    "operation_id": operation_id,
                    "cancellation_id": cancellation_id,
                },
                stream_id=stream_id,
                stream_kind="operation",
                session=session,
                operation_id=operation_id,
                correlation_id=_hash_id("cancel", operation_id, cancellation_id),
                events=(
                    HarnessEventSpec(
                        "operation.cancelled",
                        {
                            "cancellation_id": cancellation_id,
                            "operation_state": stopped.to_dict(),
                            "cancellation_state": cancelled.to_dict(),
                        },
                    ),
                ),
            )
        return {"status": "cancelled", "active": False}


def _latest_event(
    events: Sequence[HarnessEvent], event_type: str
) -> HarnessEvent | None:
    return next(
        (event for event in reversed(events) if event.event_type == event_type), None
    )


__all__ = [
    "ChatModelExecution",
    "DEFAULT_HARNESS_SYSTEM_PROMPT",
    "MAX_HARNESS_MODEL_OUTPUT_CHARS",
    "MAX_STEER_CHARS",
    "ExplicitOperationStartRequired",
    "HarnessChatOutcome",
    "HarnessChatExecutionPaused",
    "HarnessChatToolTurnLimit",
    "HarnessInferenceOutcome",
    "HarnessOperationCancelled",
    "HarnessOperationOutcome",
    "HarnessOperationPaused",
    "IndeterminateModelAttempt",
    "InferenceRequestIdentityConflict",
    "ModelExecutor",
    "ModelHarnessRuntime",
    "ModelHarnessRuntimeError",
    "ModelHarnessUnavailable",
    "RoutingPolicyRebindBlocked",
    "RoutingPolicyRebindConflict",
]
