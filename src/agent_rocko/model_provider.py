"""Strict provider-neutral model execution with an OpenAI-compatible adapter."""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import math
import re
import socket
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit

from .bounded_json import BoundedJsonError, loads_bounded_json
from .log_failure_note import note_failure
from .model_http_control import HTTPExecutionControl, HTTPExecutionStopped
from .model_request_context import encode_http_model_request, estimate_http_context_tokens
from .model_tool_contracts import (
    MAX_MODEL_TOOL_ARGUMENT_BYTES,
    MAX_MODEL_TOOL_CALLS,
    MAX_MODEL_TOOL_DEFINITIONS,
    ModelToolCall,
    ModelToolDefinition,
    named_tool,
    tidy_arguments,
)
from .native_cli_error_text import save_error_body


class _SendChanged(Exception):
    """Internal: the provider refused this request's shape, which is now learned, so send it once more, changed."""


MODEL_EXECUTION_SCHEMA_VERSION = "1.0.0"
MAX_MODEL_REQUEST_BYTES = 1 * 1024 * 1024
MAX_MODEL_RESPONSE_BYTES = 8 * 1024 * 1024
# OW20: SSE wraps every 1-token reasoning_content delta in ~500 B of JSON framing; allow 32 MiB of raw SSE wire bytes
# while keeping non-streaming HTTP responses at 8 MiB and final content at 1 MiB.
MAX_STREAM_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_MODEL_CONTENT_CHARS = 1 * 1024 * 1024
MAX_MODEL_MESSAGE_CHARS = 256 * 1024
MAX_MODEL_MESSAGES = 1024
MAX_STREAM_LINE_BYTES = 256 * 1024
MAX_STREAM_EVENTS = 100_000

_OPAQUE_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")
_PROVIDER_ID = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_ROLES = frozenset({"system", "user", "assistant", "tool"})
_PRIVACY = frozenset({"local_only", "remote_allowed"})


class ModelProviderError(RuntimeError):
    """A provider exchange failed without exposing sensitive response data."""

    def __init__(
        self, code: str, message: str, *, status_code: int | None = None,
        process_returncode: int | None = None,
        response_observation: ModelResponseObservation | None = None,
    ):
        # POSIX signals may be negative; Windows exit statuses use 32 bits.
        # Process exits are separate from any provider-reported HTTP status.
        if process_returncode is not None and (
            type(process_returncode) is not int
            or not -(2 ** 31) <= process_returncode <= 2 ** 32 - 1
        ):
            raise ValueError("process_returncode must be a supported integer exit status")
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.process_returncode = process_returncode
        if response_observation is not None and not isinstance(response_observation, ModelResponseObservation):
            raise TypeError("response_observation must be ModelResponseObservation or null")
        self.response_observation = response_observation


class ModelRouteBusy(ModelProviderError):
    """An owned route rejected admission before starting a provider exchange."""

    def __init__(self, message: str) -> None:
        super().__init__("capacity_exhausted", message)


class ModelExecutionCancelled(ModelProviderError):
    """Execution observed an explicit cancellation signal."""

    def __init__(self, *, cancellation_reason: str | None = None) -> None:
        if cancellation_reason not in {None, "cancelled", "host_stopping"}:
            raise ValueError("unsupported model cancellation reason")
        super().__init__("cancelled", "model execution was cancelled")
        self._cancellation_reason = cancellation_reason

    @property
    def cancellation_reason(self) -> str | None:
        return self._cancellation_reason


class ModelProviderCleanupError(ModelProviderError):
    """Cleanup is unconfirmed; keep the original failure without hiding either."""

    def __init__(self, code: str, primary_error: Exception | None = None):
        messages = {
            "cli_cleanup_failed": "Native CLI cleanup could not be confirmed",
            "resource_release_failed": "Provider activity cleanup could not be confirmed",
        }
        if type(code) is not str or code not in messages:
            raise ValueError("unsupported provider cleanup failure")
        if primary_error is not None and not isinstance(primary_error, Exception):
            raise TypeError("primary_error must be an Exception or None")
        super().__init__(code, messages[code])
        self.primary_error = primary_error


class CancellationSignal(Protocol):
    def is_set(self) -> bool: ...


def _bounded_text(value: Any, name: str, *, maximum: int) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be nonempty text")
    if len(value) > maximum:
        raise ValueError(f"{name} exceeds its supported limit")
    return value


def _opaque_id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _OPAQUE_ID.fullmatch(value):
        raise ValueError(f"{name} must be a bounded opaque identifier")
    return value


def _nonnegative_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def _cancelled(signal: CancellationSignal | None) -> bool:
    return signal is not None and signal.is_set()


def _peak_rss_bytes() -> int | None:
    try:
        import resource
    except ImportError:
        return None
    observed = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    multiplier = 1 if sys.platform == "darwin" else 1024
    return int(observed) * multiplier


@dataclass(frozen=True)
class ModelMessage:
    role: str
    content: str
    tool_calls: tuple[ModelToolCall, ...] = ()
    tool_call_id: str | None = None
    image_artifact_ids: tuple[str, ...] = ()

    # Internal marker, excluded from provider wire formats.
    history_reference_start: int | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self) -> None:
        if self.history_reference_start is not None and (self.role != "assistant" or
                not 0 < self.history_reference_start < len(self.content)):
            raise ValueError("Invalid historical reference boundary")
        if self.role not in _ROLES:
            raise ValueError("unsupported model message role")
        if (not isinstance(self.image_artifact_ids, (tuple, list)) or len(self.image_artifact_ids) > 2
                or any(not isinstance(item, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", item) is None
                       for item in self.image_artifact_ids)):
            raise ValueError("image_artifact_ids must contain at most two artifact identities")
        if self.image_artifact_ids and self.role != "user":
            raise ValueError("only user messages may contain image artifacts")
        object.__setattr__(self, "image_artifact_ids", tuple(self.image_artifact_ids))
        if not isinstance(self.tool_calls, tuple):
            raise TypeError("message tool_calls must be a tuple")
        calls = tuple(
            item if isinstance(item, ModelToolCall) else ModelToolCall(**dict(item))
            for item in self.tool_calls
        )
        if len(calls) > MAX_MODEL_TOOL_CALLS:
            raise ValueError("message tool_calls exceed their item limit")
        if len({item.call_id for item in calls}) != len(calls):
            raise ValueError("message tool_call identifiers must be unique")
        object.__setattr__(self, "tool_calls", calls)
        if not isinstance(self.content, str) or len(self.content) > MAX_MODEL_MESSAGE_CHARS:
            raise ValueError("message content must be bounded text")
        if not self.content and not (self.role == "assistant" and calls):
            raise ValueError("message content must be nonempty")
        if calls and self.role != "assistant":
            raise ValueError("only assistant messages may carry tool_calls")
        if self.tool_call_id is not None:
            object.__setattr__(
                self,
                "tool_call_id",
                _opaque_id(self.tool_call_id, "message tool_call_id"),
            )
        if (self.role == "tool") != (self.tool_call_id is not None):
            raise ValueError("tool messages require exactly one tool_call_id")

    def as_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            value["tool_calls"] = [item.as_provider_dict() for item in self.tool_calls]
        if self.tool_call_id is not None:
            value["tool_call_id"] = self.tool_call_id
        if self.image_artifact_ids:
            value["image_artifact_ids"] = list(self.image_artifact_ids)
        return value


@dataclass(frozen=True)
class ModelRoute:
    provider_id: str
    endpoint: str
    model: str
    privacy: str = "local_only"
    model_key: str | None = None
    native_cli: bool = field(default=False, kw_only=True, compare=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.provider_id, str) or not _PROVIDER_ID.fullmatch(
            self.provider_id
        ):
            raise ValueError("provider_id must be a lowercase dotted identifier")
        object.__setattr__(self, "model", _bounded_text(self.model, "model", maximum=512))
        if self.model_key is not None:
            object.__setattr__(self, "model_key", _bounded_text(self.model_key, "model_key", maximum=512))
        if self.privacy not in _PRIVACY:
            raise ValueError("privacy must be local_only or remote_allowed")
        parsed = _validate_endpoint(self.endpoint, privacy=self.privacy)
        base_path = parsed.path.rstrip("/")
        origin = f"{parsed.scheme}://{_authority(parsed)}{base_path}"
        object.__setattr__(self, "endpoint", origin)

    @property
    def endpoint_origin(self) -> str:
        parsed = urlsplit(self.endpoint)
        return f"{parsed.scheme}://{_authority(parsed)}"

    @property
    def review_identity(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Model equivalence for review/retry, separate from transport ownership."""
        if self.provider_id == "agent-rocko-local":
            if self.model_key is None:
                # A saved primary is discoverable before its model is loaded.
                # Its transport still works; native review remains unproven.
                return ((self.endpoint_origin, self.model),
                        ("agent-rocko-local", "unverified-model"))
            return ((self.endpoint_origin, self.model),
                    ("agent-rocko-local", self.model_key))
        if self.provider_id == "lmstudio":
            if self.model_key is not None:
                # Also match a generic endpoint naming this same model key.
                return ((self.endpoint_origin, self.model_key),
                        ("lmstudio", self.model_key))
            if re.fullmatch(r"ar-lms-[0-9a-f]{32}", self.model):
                # AR owns this instance namespace. Old managed receipts cannot
                # prove independence without their stable model key. Ordinary
                # user-configured providers named lmstudio remain valid below.
                raise ValueError("lmstudio_model_identity_unavailable: AR-managed load lacks a stable model key; "
                                 "select a current managed load or an explicitly configured model endpoint")
        return ((self.endpoint_origin, self.model),
                (self.provider_id, self.endpoint_origin, self.model))


_ANTIGRAVITY_PROVIDER_ID = "google.antigravity-cli"
_ANTIGRAVITY_EFFORT_SUFFIXES = ("-low", "-medium", "-high", "-xhigh")
_ANTIGRAVITY_MODEL_FAMILIES = MappingProxyType({
    "gemini-4-neon": "gemini-4-neon",
    "gemini-helium": "gemini-helium",
    "gemini-4-carbon": "gemini-4-carbon",
    "gemini-4-hydrogen": "gemini-4-hydrogen",
    "claude": "claude",
})
_ANTIGRAVITY_CLAUDE_MODEL = re.compile(r"claude-[a-z0-9][a-z0-9._-]*")


def antigravity_model_family(model: Any) -> str | None:
    """Map an explicit Antigravity CLI model ID to its known family, or None if unknown."""
    if not isinstance(model, str):
        return None
    normalized = model.strip().lower()
    if (
        not normalized
        or normalized == "configured-default"
        or normalized.startswith("gemini-pro-orchestrator")
    ):
        return None
    base = normalized
    for suffix in _ANTIGRAVITY_EFFORT_SUFFIXES:
        if base.endswith(suffix):
            base = base[:-len(suffix)]
            break
    family = _ANTIGRAVITY_MODEL_FAMILIES.get(base)
    if family is not None:
        return family
    if _ANTIGRAVITY_CLAUDE_MODEL.fullmatch(base):
        return _ANTIGRAVITY_MODEL_FAMILIES["claude"]
    return None


def antigravity_cross_family_review_permitted(left, right) -> bool:
    """Permit Antigravity CLI review pairs only across distinct known model families."""
    if left[1][0] != _ANTIGRAVITY_PROVIDER_ID or right[1][0] != _ANTIGRAVITY_PROVIDER_ID:
        return False
    left_family = antigravity_model_family(left[1][-1])
    right_family = antigravity_model_family(right[1][-1])
    return left_family is not None and right_family is not None and left_family != right_family


def shared_review_sign_in(left, right):
    """Saved CLI receipts identify the provider, but cannot prove separate subscriptions."""
    if antigravity_cross_family_review_permitted(left, right):
        return None
    providers = {"anthropic.claude-sdk": "Claude", "openai.codex-cli": "Codex", "xai.grok-cli": "Grok", "google.antigravity-cli": "Antigravity"}
    return providers.get(left[1][0]) if left[1][0] == right[1][0] else None


def review_refusal(left, right):
    if name := shared_review_sign_in(left, right):
        if left[1][0] == right[1][0] == _ANTIGRAVITY_PROVIDER_ID:
            left_family = antigravity_model_family(left[1][-1])
            right_family = antigravity_model_family(right[1][-1])
            if left_family is not None and left_family == right_family:
                return (
                    f"Both Antigravity models belong to the same {left_family} family; "
                    "choose a different Antigravity model family or another provider for an independent review."
                )
            return (
                "Both models use the same Antigravity sign-in and at least one does not map to a known "
                "independent Antigravity model family; choose distinct known Antigravity model families "
                "or connect another provider for an independent review."
            )
        return f"Both models use the same {name} sign-in; connect another provider for an independent review."
    if review_identities_conflict(left, right):
        return "This reviewer's route is the same model and login as the work it reviews; the review needs another route."
    return None


def review_identities_conflict(
    left: tuple[tuple[str, ...], tuple[str, ...]],
    right: tuple[tuple[str, ...], tuple[str, ...]],
) -> bool:
    return bool(shared_review_sign_in(left, right)) or model_identities_overlap(left, right)


def model_identities_overlap(left, right):
    """Retries compare the model, while independent reviewers also compare the sign-in."""
    if left[0] == right[0] or left[1] == right[1]:
        return True
    a, b = left[1], right[1]
    if a[0] == b[0] == "agent-rocko-local" and "unverified-model" in (a[-1], b[-1]):
        return True
    return bool(shared_review_sign_in(left, right)) and "configured-default" in (a[-1], b[-1])


@dataclass(frozen=True)
class ModelRequest:
    request_id: str
    messages: tuple[ModelMessage, ...]
    max_output_tokens: int = 2048
    temperature: float = 0.2
    stream: bool = True
    require_json_object: bool = False
    tools: tuple[ModelToolDefinition, ...] = ()
    top_p: float | None = None
    top_k: int | None = None
    min_p: float | None = None
    reasoning_effort: str | None = None
    # Host-only ceiling frozen on the chat routing receipt, outside the wire request.
    chat_output_limit: int | None = field(default=None, compare=False, kw_only=True)
    # Host-only, outside the wire request and as_dict: a CLI adapter that sets its own thinking level on its command
    # line may use "low" for this one internal structured call (the conversation-quote memory) instead of the
    # route's level. None keeps the route's level; adapters that do not read it are unchanged.
    internal_effort: str | None = field(default=None, compare=False, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "request_id", _opaque_id(self.request_id, "request_id"))
        if not isinstance(self.messages, tuple):
            raise TypeError("messages must be a tuple")
        normalized = tuple(
            item if isinstance(item, ModelMessage) else ModelMessage(**dict(item))
            for item in self.messages
        )
        if not normalized or len(normalized) > MAX_MODEL_MESSAGES:
            raise ValueError(f"messages must contain between 1 and {MAX_MODEL_MESSAGES} entries")
        if sum(len(message.image_artifact_ids) for message in normalized) > 2:
            raise ValueError("model request supports at most two images")
        object.__setattr__(self, "messages", normalized)
        if (
            isinstance(self.max_output_tokens, bool)
            or not isinstance(self.max_output_tokens, int)
            or not 1 <= self.max_output_tokens <= 32_768
        ):
            raise ValueError("max_output_tokens must be between 1 and 32768")
        if (
            isinstance(self.temperature, bool)
            or not isinstance(self.temperature, (int, float))
            or not math.isfinite(self.temperature)
            or not 0 <= self.temperature <= 2
        ):
            raise ValueError("temperature must be between 0 and 2")
        object.__setattr__(self, "temperature", float(self.temperature))
        for name, minimum, include_minimum in (("top_p", 0.0, False), ("min_p", 0.0, True)):
            value = getattr(self, name)
            if value is None:
                continue
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value > 1 or
                    (value < minimum if include_minimum else value <= minimum)):
                raise ValueError(f"{name} must be {'between 0 and 1' if include_minimum else 'greater than 0 and at most 1'}")
            object.__setattr__(self, name, float(value))
        if self.top_k is not None and (
            isinstance(self.top_k, bool) or not isinstance(self.top_k, int)
            or not 0 <= self.top_k <= 1000
        ):
            raise ValueError("top_k must be between 0 and 1000")
        if self.reasoning_effort is not None and (
            type(self.reasoning_effort) is not str
            or self.reasoning_effort not in {"none", "low", "medium", "high"}
        ):
            raise ValueError("reasoning_effort must be none, low, medium or high")
        if self.internal_effort is not None and self.internal_effort != "low":
            raise ValueError("internal_effort must be low or None")
        if not isinstance(self.stream, bool):
            raise TypeError("stream must be boolean")
        if not isinstance(self.require_json_object, bool):
            raise TypeError("require_json_object must be boolean")
        if not isinstance(self.tools, tuple):
            raise TypeError("tools must be a tuple")
        tools = tuple(
            item
            if isinstance(item, ModelToolDefinition)
            else ModelToolDefinition(**dict(item))
            for item in self.tools
        )
        if len(tools) > MAX_MODEL_TOOL_DEFINITIONS:
            raise ValueError("model tools exceed their item limit")
        if len({item.name for item in tools}) != len(tools):
            raise ValueError("model tool names must be unique")
        if not tools and any(
            message.tool_calls or message.role == "tool" for message in self.messages
        ):
            # A final answer can use complete historical results without
            # offering any new tool. Reject orphaned, unfinished or reused calls.
            pending = []
            seen = set()
            for message in self.messages:
                if message.tool_calls:
                    ids = [call.call_id for call in message.tool_calls]
                    if pending or len(set(ids)) != len(ids) or seen.intersection(ids):
                        raise ValueError("tool transcript messages require model tool definitions or complete historical exchanges")
                    pending = ids
                    seen.update(ids)
                elif message.role == "tool":
                    if not pending or message.tool_call_id != pending.pop(0):
                        raise ValueError("tool transcript messages require model tool definitions or complete historical exchanges")
                elif pending:
                    raise ValueError("tool transcript messages require model tool definitions or complete historical exchanges")
            if pending:
                raise ValueError("tool transcript messages require model tool definitions or complete historical exchanges")
        object.__setattr__(self, "tools", tools)

    def as_dict(self) -> dict[str, Any]:
        value = {
            "request_id": self.request_id,
            "messages": [item.as_dict() for item in self.messages],
            "max_output_tokens": self.max_output_tokens,
            "temperature": self.temperature,
            "stream": self.stream,
            "require_json_object": self.require_json_object,
            "tools": [item.as_dict() for item in self.tools],
        }
        for name in ("top_p", "top_k", "min_p", "reasoning_effort"):
            if getattr(self, name) is not None:
                value[name] = getattr(self, name)
        return value


@dataclass(frozen=True)
class ModelUsage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int

    def __post_init__(self) -> None:
        for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
            object.__setattr__(self, name, _nonnegative_int(getattr(self, name), name))
        if self.total_tokens < self.prompt_tokens + self.completion_tokens:
            raise ValueError("total_tokens cannot be below prompt plus completion tokens")

    def as_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


@dataclass(frozen=True)
class ModelResponseObservation:
    """Content-free facts from a complete response rejected during validation."""

    request_id: str
    finish_reason: str | None
    usage: ModelUsage | None
    response_sha256: str
    response_bytes: int
    content_chars: int

    def __post_init__(self) -> None:
        _opaque_id(self.request_id, "request_id")
        if self.finish_reason is not None and (
            not isinstance(self.finish_reason, str) or len(self.finish_reason) > 128
        ):
            raise ValueError("finish_reason must be bounded text or null")
        if self.usage is not None:
            if not isinstance(self.usage, ModelUsage):
                raise TypeError("usage must be ModelUsage or null")
            if any(value > 2**63 - 1 for value in self.usage.as_dict().values()):
                raise ValueError("usage exceeds the diagnostic integer limit")
        if not isinstance(self.response_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", self.response_sha256):
            raise ValueError("response_sha256 must be lowercase SHA-256")
        for name, maximum in (("response_bytes", MAX_STREAM_RESPONSE_BYTES),
                              ("content_chars", MAX_MODEL_CONTENT_CHARS)):
            if _nonnegative_int(getattr(self, name), name) > maximum:
                raise ValueError(name + " exceeds its limit")

    def as_dict(self) -> dict[str, Any]:
        return {"version": 1, "request_id": self.request_id,
                "finish_reason": self.finish_reason,
                "usage": None if self.usage is None else self.usage.as_dict(),
                "response_sha256": self.response_sha256,
                "response_bytes": self.response_bytes, "content_chars": self.content_chars}

    @classmethod
    def from_dict(cls, value: Any) -> ModelResponseObservation:
        fields = {"version", "request_id", "finish_reason", "usage",
                  "response_sha256", "response_bytes", "content_chars"}
        if (not isinstance(value, Mapping) or set(value) != fields
                or type(value["version"]) is not int or value["version"] != 1):
            raise ValueError("invalid response observation fields")
        usage = value["usage"]
        if usage is not None:
            if not isinstance(usage, Mapping) or set(usage) != {"prompt_tokens", "completion_tokens", "total_tokens"}:
                raise ValueError("invalid response observation usage")
            usage = ModelUsage(**dict(usage))
        return cls(value["request_id"], value["finish_reason"], usage,
                   value["response_sha256"], value["response_bytes"], value["content_chars"])


@dataclass(frozen=True)
class ModelStreamEvent:
    sequence: int
    event_type: str
    delta: str = ""
    observed_model: str | None = None
    finish_reason: str | None = None
    activity: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class ModelExecutionResult:
    request_id: str
    provider_id: str
    endpoint_origin: str
    requested_model: str
    observed_model: str | None
    privacy: str
    content: str
    finish_reason: str | None
    usage: ModelUsage | None
    started_at_ns: int
    completed_at_ns: int
    latency_ms: float
    time_to_first_token_ms: float | None
    stream_event_count: int
    response_sha256: str
    process_cpu_ms: float | None = None
    process_peak_rss_bytes: int | None = None
    request_bytes: int | None = None
    response_bytes: int | None = None
    tool_calls: tuple[ModelToolCall, ...] = ()
    schema_version: str = MODEL_EXECUTION_SCHEMA_VERSION
    # Actual inner chat allowance, carried to the session commit outside the v1 result.
    chat_limit_tokens: int | None = field(default=None, compare=False, kw_only=True)
    chat_archive_failed: bool = field(default=False, compare=False, kw_only=True)
    wire_reasoning_effort: str | None = field(default=None, compare=False, kw_only=True)
    # OW30: host-set cut-short provider code (never serialized into v1 result bytes or set by model prose).
    cut_short_code: str | None = field(default=None, compare=False, kw_only=True)
    # Optional measurement, not part of the retained/public v1 result format.
    # The harness saves it separately as a diagnostic event for rollback safety.
    cached_prompt_tokens: int | None = field(default=None, compare=False)
    # Counts only; never retain or emit a provider's reasoning text. These
    # optional diagnostics leave the public/durable v1 result bytes unchanged.
    reasoning_chars: int | None = field(default=None, compare=False)
    reasoning_fields: tuple[str, ...] = field(default=(), compare=False)
    reasoning_tokens: int | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if self.schema_version != MODEL_EXECUTION_SCHEMA_VERSION:
            raise ValueError("unsupported model execution schema_version")
        object.__setattr__(self, "request_id", _opaque_id(self.request_id, "request_id"))
        if not isinstance(self.provider_id, str) or not _PROVIDER_ID.fullmatch(
            self.provider_id
        ):
            raise ValueError("provider_id must be a lowercase dotted identifier")
        if self.privacy not in _PRIVACY:
            raise ValueError("privacy must be local_only or remote_allowed")
        parsed = _validate_endpoint(self.endpoint_origin, privacy=self.privacy)
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError("endpoint_origin must not contain a path, query, or fragment")
        object.__setattr__(
            self,
            "requested_model",
            _bounded_text(self.requested_model, "requested_model", maximum=512),
        )
        if self.observed_model is not None:
            object.__setattr__(
                self,
                "observed_model",
                _bounded_text(self.observed_model, "observed_model", maximum=512),
            )
        if not isinstance(self.content, str) or len(self.content) > MAX_MODEL_CONTENT_CHARS:
            raise ValueError("content must be bounded text")
        if self.finish_reason is not None and (
            not isinstance(self.finish_reason, str) or len(self.finish_reason) > 128
        ):
            raise ValueError("finish_reason must be bounded text or null")
        if self.usage is not None and not isinstance(self.usage, ModelUsage):
            raise TypeError("usage must be ModelUsage or null")
        if self.cached_prompt_tokens is not None and (
            type(self.cached_prompt_tokens) is not int or self.cached_prompt_tokens < 0
            or self.usage is None or self.cached_prompt_tokens > self.usage.prompt_tokens
        ):
            raise ValueError("cached_prompt_tokens must fit the reported input usage")
        if (self.reasoning_chars is not None and
                (type(self.reasoning_chars) is not int or not 0 <= self.reasoning_chars <= MAX_STREAM_RESPONSE_BYTES)):
            raise ValueError("reasoning_chars must be a bounded character count or null")
        if (type(self.reasoning_fields) is not tuple
                or any(type(value) is not str or value not in {'reasoning', 'reasoning_content', 'text_block'}
                       for value in self.reasoning_fields)
                or len(set(self.reasoning_fields)) != len(self.reasoning_fields)
                or bool(self.reasoning_fields) != (self.reasoning_chars is not None)):
            raise ValueError("reasoning_fields must name only the observed text fields")
        if self.reasoning_tokens is not None and (
                type(self.reasoning_tokens) is not int or not 0 <= self.reasoning_tokens <= 2**63 - 1
                or self.usage is None or self.reasoning_tokens > self.usage.completion_tokens):
            raise ValueError("reasoning_tokens must fit the reported completion usage")
        for name in ("started_at_ns", "completed_at_ns"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.completed_at_ns < self.started_at_ns:
            raise ValueError("completed_at_ns cannot precede started_at_ns")
        for name in ("latency_ms", "time_to_first_token_ms"):
            value = getattr(self, name)
            if value is None and name == "time_to_first_token_ms":
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f"{name} must be a finite nonnegative number")
            object.__setattr__(self, name, float(value))
        object.__setattr__(
            self,
            "stream_event_count",
            _nonnegative_int(self.stream_event_count, "stream_event_count"),
        )
        if not isinstance(self.response_sha256, str) or not re.fullmatch(
            r"[0-9a-f]{64}", self.response_sha256
        ):
            raise ValueError("response_sha256 must be lowercase SHA-256")
        if self.process_cpu_ms is not None:
            if (
                isinstance(self.process_cpu_ms, bool)
                or not isinstance(self.process_cpu_ms, (int, float))
                or not math.isfinite(self.process_cpu_ms)
                or self.process_cpu_ms < 0
            ):
                raise ValueError("process_cpu_ms must be a finite nonnegative number")
            object.__setattr__(self, "process_cpu_ms", float(self.process_cpu_ms))
        for name in ("process_peak_rss_bytes", "request_bytes", "response_bytes"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _nonnegative_int(value, name))
        if not isinstance(self.tool_calls, tuple):
            raise TypeError("tool_calls must be a tuple")
        calls = tuple(
            item if isinstance(item, ModelToolCall) else ModelToolCall(**dict(item))
            for item in self.tool_calls
        )
        if len(calls) > MAX_MODEL_TOOL_CALLS:
            raise ValueError("model result tool_calls exceed their item limit")
        if len({item.call_id for item in calls}) != len(calls):
            raise ValueError("model result tool_call identifiers must be unique")
        object.__setattr__(self, "tool_calls", calls)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "provider_id": self.provider_id,
            "endpoint_origin": self.endpoint_origin,
            "requested_model": self.requested_model,
            "observed_model": self.observed_model,
            "privacy": self.privacy,
            "content": self.content,
            "finish_reason": self.finish_reason,
            "usage": None if self.usage is None else self.usage.as_dict(),
            "started_at_ns": self.started_at_ns,
            "completed_at_ns": self.completed_at_ns,
            "latency_ms": self.latency_ms,
            "time_to_first_token_ms": self.time_to_first_token_ms,
            "stream_event_count": self.stream_event_count,
            "response_sha256": self.response_sha256,
            "process_cpu_ms": self.process_cpu_ms,
            "process_peak_rss_bytes": self.process_peak_rss_bytes,
            "request_bytes": self.request_bytes,
            "response_bytes": self.response_bytes,
            "tool_calls": [item.as_dict() for item in self.tool_calls],
        }

    @classmethod
    def from_dict(cls, value: Any) -> "ModelExecutionResult":
        if not isinstance(value, Mapping):
            raise TypeError("model execution result must be an object")
        fields = dict(value)
        expected = {
            "schema_version",
            "request_id",
            "provider_id",
            "endpoint_origin",
            "requested_model",
            "observed_model",
            "privacy",
            "content",
            "finish_reason",
            "usage",
            "started_at_ns",
            "completed_at_ns",
            "latency_ms",
            "time_to_first_token_ms",
            "stream_event_count",
            "response_sha256",
            "process_cpu_ms",
            "process_peak_rss_bytes",
            "request_bytes",
            "response_bytes",
            "tool_calls",
        }
        if set(fields) != expected:
            raise ValueError("model execution result has incorrect fields")
        usage_value = fields["usage"]
        if usage_value is not None:
            if not isinstance(usage_value, Mapping) or set(usage_value) != {
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
            }:
                raise ValueError("model execution usage has incorrect fields")
            fields["usage"] = ModelUsage(**dict(usage_value))
        calls_value = fields["tool_calls"]
        if not isinstance(calls_value, Sequence) or isinstance(
            calls_value, (str, bytes, bytearray)
        ):
            raise TypeError("model execution tool_calls must be an array")
        calls: list[ModelToolCall] = []
        for item in calls_value:
            if not isinstance(item, Mapping) or not {
                "call_id",
                "name",
                "arguments",
            } <= set(item) or set(item) - {"call_id", "name", "arguments", "thought_signature"}:
                raise ValueError("model execution tool_call has incorrect fields")
            calls.append(ModelToolCall(**dict(item)))
        fields["tool_calls"] = tuple(calls)
        return cls(**fields)


def _authority(parsed: Any) -> str:
    host = parsed.hostname
    if host is None:
        raise ValueError("endpoint requires a hostname")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    default_port = 443 if parsed.scheme == "https" else 80
    return host if parsed.port in (None, default_port) else f"{host}:{parsed.port}"


def _loopback_hostname(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _validate_endpoint(value: Any, *, privacy: str) -> Any:
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ValueError("endpoint must be a bounded URL")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or parsed.hostname is None:
        raise ValueError("endpoint must be an HTTP or HTTPS origin")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("endpoint must not contain credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("endpoint must not contain query or fragment data")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("endpoint port is invalid") from exc
    segments = tuple(segment for segment in unquote(parsed.path).split("/") if segment)
    if any(segment in {".", ".."} for segment in segments):
        raise ValueError("endpoint path traversal is not allowed")
    is_loopback = _loopback_hostname(parsed.hostname)
    if privacy == "local_only" and not is_loopback:
        raise ValueError("local_only routes require a loopback endpoint")
    if parsed.scheme == "http" and not is_loopback:
        raise ValueError("remote model endpoints require HTTPS")
    return parsed


def _usage(value: Any) -> ModelUsage | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ModelProviderError("invalid_response", "provider usage must be an object")
    try:
        return ModelUsage(
            prompt_tokens=value["prompt_tokens"],
            completion_tokens=value["completion_tokens"],
            total_tokens=value["total_tokens"],
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ModelProviderError("invalid_response", "provider usage is invalid") from exc


def _prompt_usage_cached(raw, usage):
    """True for a cache-bearing sample, False for clean usage, None for unusable usage."""
    if usage is None or usage.total_tokens != usage.prompt_tokens + usage.completion_tokens:
        return None
    values = [raw[name] for name in ("cache_read_input_tokens", "cache_creation_input_tokens",
              "cached_input_tokens", "cache_read_tokens", "cache_write_tokens", "cached_tokens",
              "cached_prompt_tokens") if name in raw]
    details = raw.get("prompt_tokens_details")
    if details is not None:
        if not isinstance(details, Mapping):
            return None
        if "cached_tokens" in details:
            values.append(details["cached_tokens"])
    if "prompt_cache_hit_tokens" in raw or "prompt_cache_miss_tokens" in raw:
        hit, miss = raw.get("prompt_cache_hit_tokens"), raw.get("prompt_cache_miss_tokens")
        if not (type(hit) is int and type(miss) is int and min(hit, miss) >= 0
                and (hit > 0 or hit + miss == usage.prompt_tokens)):
            return None
        values.append(hit)
    return any(values) if all(type(value) is int and value >= 0 for value in values) else None


def _choice(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ModelProviderError("invalid_response", "provider choices must be an array")
    if len(value) != 1 or not isinstance(value[0], Mapping):
        raise ModelProviderError("invalid_response", "provider must return exactly one choice")
    return value[0]


def _google_thought_signature(item):
    extra = item.get('extra_content')
    if extra is None:
        return None
    if not isinstance(extra, Mapping) or not isinstance(extra.get('google', {}), Mapping):
        raise ValueError('invalid Google tool metadata')
    return extra.get('google', {}).get('thought_signature')


def _provider_tool_calls(
    value: Any, *, request: ModelRequest, finish_reason: str | None = None,
    allow_google_metadata: bool = False,
) -> tuple[ModelToolCall, ...]:
    # Accept an empty array from either JSON or an immutable internal sequence.
    if value in (None, [], ()):
        return ()
    if not request.tools:
        raise ModelProviderError(
            "unsupported_tool_calls",
            "provider requested tools when none were authorized",
        )
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ModelProviderError("invalid_response", "provider tool_calls must be an array")
    if not 1 <= len(value) <= MAX_MODEL_TOOL_CALLS:
        raise ModelProviderError(
            "response_too_large",
            f"provider tool_calls count {len(value)} exceeds limit {MAX_MODEL_TOOL_CALLS}",
        )
    tools = {item.name: item for item in request.tools}
    calls: list[ModelToolCall] = []
    for item in value:
        # Gate executable fields while tolerating response-only metadata such
        # as an index. It is discarded before the exact internal tool contract;
        # tool names, arguments, call IDs and function type remain authoritative.
        if not isinstance(item, Mapping) or not {"id", "type", "function"}.issubset(item):
            raise ModelProviderError(
                "invalid_response",
                "provider tool_call has incorrect fields",
            )
        if item["type"] != "function" or not isinstance(item["function"], Mapping):
            raise ModelProviderError(
                "invalid_response",
                "provider tool_call function is invalid",
            )
        function = item["function"]
        if set(function) != {"name", "arguments"}:
            raise ModelProviderError(
                "invalid_response",
                "provider tool_call function has incorrect fields",
            )
        if not isinstance(function["name"], str):
            raise ModelProviderError(
                "invalid_response", "provider tool_call name must be text",
            )
        if function["name"] not in tools:
            raise ModelProviderError(
                "unauthorized_tool_call",
                "provider requested a tool outside the exact catalog" + named_tool(function["name"]),
            )
        try:
            call = ModelToolCall.from_provider_parts(
                call_id=item["id"],
                name=function["name"],
                arguments_json=function["arguments"],
                thought_signature=_google_thought_signature(item) if allow_google_metadata else None,
            )
            call = ModelToolCall(call.call_id, call.name, tidy_arguments(tools[call.name], call.as_dict()["arguments"]),
                                 call.thought_signature)
        except (TypeError, ValueError) as exc:
            # Only fixed internal validation messages may cross this boundary.
            # Never retain raw arguments, IDs or an arbitrary exception string.
            details = {
                "provider tool arguments must be JSON text": "arguments must be JSON text",
                "provider tool arguments are invalid JSON": "arguments contain invalid JSON",
                "provider tool arguments must decode to an object": "arguments must be a JSON object",
                "tool call_id must be a bounded opaque identifier": "call ID is invalid",
                "model tool arguments exceed their byte limit": "arguments exceed their byte limit",
                "model tool arguments must be finite JSON": "arguments must be finite JSON",
            }
            detail = details.get(str(exc), "tool fields failed validation")
            if finish_reason == "length":
                raise ModelProviderError(
                    "output_budget_exhausted",
                    "provider reached the output token limit with an incomplete tool call; "
                    + detail,
                ) from exc
            raise ModelProviderError(
                "invalid_response",
                "provider tool_call is invalid: " + detail,
            ) from exc
        calls.append(call)
    if len({item.call_id for item in calls}) != len(calls):
        raise ModelProviderError(
            "invalid_response",
            "provider tool_call identifiers must be unique",
        )
    return tuple(calls)


def _reasoning_summary(message: Mapping[str, Any]) -> dict[str, Any]:
    """Measure recognized text fields without copying their contents."""
    fields = tuple(name for name in ('reasoning', 'reasoning_content')
                   if isinstance(message.get(name), str))
    if not fields:
        return {}
    return {'chars': sum(len(message[name]) for name in fields), 'fields': fields}


def _engine_response_fields(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Small optional reported field groups; unknown is never coerced to zero."""
    def count(value):
        return value if type(value) is int and 0 <= value <= 2**63 - 1 else None

    def milliseconds(value):
        if type(value) in (int, float) and 0 <= value <= 86_400_000 and math.isfinite(value):
            return float(value)
        return None

    observed = {}
    if 'timings' in payload:
        value = payload['timings']
        value = value if isinstance(value, Mapping) else {}
        observed['timings'] = {key: count(value.get(key)) for key in ('cache_n', 'prompt_n', 'predicted_n')}
        observed['timings'].update({key: milliseconds(value.get(key)) for key in ('prompt_ms', 'predicted_ms')})
    if 'usage' in payload:
        value = payload['usage']
        value = value if isinstance(value, Mapping) else {}
        details = value.get('prompt_tokens_details')
        details = details if isinstance(details, Mapping) else {}
        prompt, cached = count(value.get('prompt_tokens')), count(details.get('cached_tokens'))
        if 'cached_tokens' not in details:
            # B1 (Source153): DeepSeek reports its prefix cache as hit and miss counts that add up to the prompt.
            hit, miss = count(value.get('prompt_cache_hit_tokens')), count(value.get('prompt_cache_miss_tokens'))
            cached = hit if None not in (hit, miss, prompt) and hit + miss == prompt else None
        if prompt is None or cached is None or cached > prompt:
            cached = None
        observed['usage'] = {'prompt_tokens': prompt, 'cached_prompt_tokens': cached}
        completion_details = value.get('completion_tokens_details')
        if isinstance(completion_details, Mapping):
            reasoning = count(completion_details.get('reasoning_tokens'))
            completed = count(value.get('completion_tokens'))
            if reasoning is not None and completed is not None and reasoning <= completed:
                observed['usage']['reasoning_tokens'] = reasoning
    return observed


def _official_deepseek(route):
    """Source276: DeepSeek's official API over HTTPS, the one connection its reasoning controls apply to."""
    return (route.provider_id == 'deepseek' and route.privacy == 'remote_allowed'
            and urlsplit(route.endpoint).scheme == 'https' and urlsplit(route.endpoint).hostname == 'api.deepseek.com')


def _generic_reasoning_route(route):
    return route.provider_id not in {'deepseek', 'agent-rocko-local', 'lmstudio'} and not route.native_cli


_THINKING_IN_TEXT = set()  # thinkfit1: routes whose thinking-in-text row was written this process.


def thinking_form_for(request, thinking_forms=None, forced_thinking_form=None):
    """thinkfit1: the form this request's thinking takes on a route with these load facts, or None (sent as before)."""
    from .model_thinking import FORMS
    if forced_thinking_form in FORMS:
        return forced_thinking_form
    if (request.reasoning_effort is not None and isinstance(thinking_forms, dict)
            and thinking_forms.get(request.reasoning_effort) in FORMS):
        return thinking_forms[request.reasoning_effort]
    return None


def request_reasoning_level(route, request, form):
    """The level carried by the request field or a qualified local thinking form."""
    if form is not None:
        return "low" if form == "effort_low" else "none"
    if route.provider_id == "agent-rocko-local" and route.privacy == "local_only":
        return request.reasoning_effort
    return None


def lmstudio_level(route, request, form, thinking_forms=None):
    """LMS1: the reasoning level a local LM Studio route carries when no thinking form applies. SE2: only on a load
    that was never probed (thinking_forms None); a probed load is sent only what its probe found it honours."""
    if (form is None and thinking_forms is None and getattr(route, 'provider_id', None) == 'lmstudio'
            and getattr(route, 'privacy', None) == 'local_only'):
        return request.reasoning_effort
    return None


def sent_body(route, request, images=None, *, include_usage=False, thinking_forms=None, thinking_tags=None,
              forced_thinking_form=None, reasoning_effort=None) -> bytes:
    """ctxfit2: the exact body an OpenAI-compatible adapter with these facts sends for this request: its thinking form
    (thinkfit1), the connection's own effort, and the stream options. The adapter's send and AR's last fit check both
    build it here, so what is fitted and what is sent can't differ."""
    form = thinking_form_for(request, thinking_forms, forced_thinking_form)
    if form is not None:  # thinkfit1: the load's honoured form carries the request's thinking level instead.
        request = replace(request, reasoning_effort=None)
    encoded = encode_http_model_request(route, request, image_content=images, include_usage=include_usage)
    level = lmstudio_level(route, request, form, thinking_forms)
    if reasoning_effort is None and form is None and level is None:
        return encoded
    payload = json.loads(encoded)
    if level is not None:
        payload['reasoning_effort'] = level
        return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if form is not None:
        from .model_thinking import apply_form
        payload = apply_form(payload, form, thinking_tags)
        if reasoning_effort is None:
            return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if not _official_deepseek(route):
        if form is None:
            payload['reasoning_effort'] = reasoning_effort
        return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    payload['thinking'] = {'type': 'disabled' if reasoning_effort == 'none' else 'enabled'}
    if reasoning_effort != 'none':
        payload['reasoning_effort'] = reasoning_effort
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')


def send_shape(provider, request):
    """ctxfit2: (the request as sent, its exact body) for an executor of one HTTP route: Source306's stream shape
    (model_request_context.wire_request) and the body sent_body builds from the executor's own thinking facts (a
    wrapping executor's are its delegate's). An image request's images are resolved by the adapter at the send."""
    from .model_request_context import wire_request
    source = getattr(provider, "delegate", provider)
    wire = wire_request(provider.route, request)
    return wire, sent_body(provider.route, wire, include_usage=wire.stream and not request.stream,
                           thinking_forms=getattr(source, "thinking_forms", None),
                           thinking_tags=getattr(source, "thinking_tags", None),
                           forced_thinking_form=getattr(source, "forced_thinking_form", None),
                           reasoning_effort=getattr(source, "reasoning_effort", None))


# ctxfit2 (Codex 3): a prompt counted for the send's own check, handed to that check so one count serves both. Keyed
# by the route and the request as sent (its reply size aside, which a prompt count does not depend on); taken once.
_PROMPT_COUNTS = {}
_PROMPT_COUNTS_LOCK = threading.Lock()  # parallel workers and sibling reviewers share it


def _prompt_count_key(route, request):
    canonical = json.dumps(replace(request, max_output_tokens=1).as_dict(), sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"), default=str)
    return (route.provider_id, route.endpoint, route.model, hashlib.sha256(canonical.encode()).hexdigest())


def remember_prompt_count(route, request, count):
    """Never raises into the turn: a count not kept is only counted again by the send's own check."""
    try:
        key = _prompt_count_key(route, request)
        with _PROMPT_COUNTS_LOCK:
            _PROMPT_COUNTS.pop(key, None)
            while len(_PROMPT_COUNTS) >= 64:
                _PROMPT_COUNTS.pop(next(iter(_PROMPT_COUNTS)), None)
            _PROMPT_COUNTS[key] = count
    except Exception:
        pass


def recall_prompt_count(route, request):
    key = _prompt_count_key(route, request)
    with _PROMPT_COUNTS_LOCK:
        return _PROMPT_COUNTS.pop(key, None)


def validate_bearer_key(api_key: str) -> None:
    if not isinstance(api_key, str) or not api_key:
        raise ValueError("api_key must be nonempty text when provided")
    if any(not " " <= character <= "~" for character in api_key):
        raise ValueError("API key contains characters that cannot be sent in an Authorization header")


class OpenAICompatibleModelAdapter:

    """Normalize one OpenAI-compatible `/chat/completions` exchange."""

    host_only_exchange = True

    def __init__(
        self,
        route: ModelRoute,
        *,
        api_key: str | None = None,
        timeout_seconds: float = 120.0,
        context_tokens: int = 32_768,
        max_rate_limit_retries: int = 2,
        local_transport: Any | None = None,
        image_artifact_store: Any | None = None,
        response_observer: Callable[[Mapping[str, Any]], None] | None = None,
        reasoning_effort: str | None = None,
        prompt_token_counter: Callable[..., int | None] | None = None,
    ) -> None:
        if not isinstance(route, ModelRoute):
            raise TypeError("route must be a ModelRoute")
        if api_key is not None:
            validate_bearer_key(api_key)
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or not 0.1 <= timeout_seconds <= 3600
        ):
            raise ValueError("timeout_seconds must be between 0.1 and 3600")
        if (
            isinstance(context_tokens, bool)
            or not isinstance(context_tokens, int)
            or not 512 <= context_tokens <= 2_097_152
        ):
            raise ValueError("context_tokens must be between 512 and 2097152")
        self.route = route
        self._api_key = api_key
        self.timeout_seconds = float(timeout_seconds)
        self.context_tokens = context_tokens
        if type(max_rate_limit_retries) is not int or not 0 <= max_rate_limit_retries <= 3:
            raise ValueError("max_rate_limit_retries must be between 0 and 3")
        self.max_rate_limit_retries = max_rate_limit_retries
        self.native_tool_owner = False
        if local_transport is not None and (
            route.privacy != "local_only" or not callable(getattr(local_transport, "endpoint", None))
        ):
            raise ValueError("An owned host transport requires a local-only route")
        self.local_transport = local_transport
        self.image_artifact_store = image_artifact_store
        if response_observer is not None and not callable(response_observer):
            raise TypeError('response_observer must be callable or null')
        self.response_observer = response_observer
        if reasoning_effort is not None and (
                not (_official_deepseek(route) or _generic_reasoning_route(route))
                or type(reasoning_effort) is not str
                or reasoning_effort not in {'none','low','high','max'}):
            raise ValueError('Unsupported hosted reasoning setting')
        self.reasoning_effort = reasoning_effort
        if prompt_token_counter is not None and (
                not callable(prompt_token_counter) or route.provider_id != 'agent-rocko-local'
                or route.privacy != 'local_only' or local_transport is not None):
            raise ValueError('Prompt counter requires an owned local model route')
        self._prompt_token_counter = prompt_token_counter
        if prompt_token_counter is not None:
            self.supports_prompt_token_count = True

    supports_prompt_token_count = False
    # thinkfit1: host-only, set by the route's owner from its load's thinking probe. thinking_forms maps a request's
    # reasoning_effort ("none", "low") to the form this load honours; thinking_tags are the load's own declared tags;
    # forced_thinking_form is the probe's own (one form on every request of this adapter); ready_known: the owner knows
    # the model is loaded and ready, so a call that never starts can be told from a load.
    thinking_forms = None
    thinking_tags = None
    text_thinking_tags = None  # Codex 6: set only when this load's probe found its thinking left in the reply text.
    forced_thinking_form = None
    ready_known = False
    learns_facts = True  # False for AR's own checks (tools, thinking): their tiny replies must not teach the route.

    # Source276: DeepSeek's official API counts its thinking against max_tokens and can spend all of it before the
    # answer starts. At the 4096 reply size alone it answered empty; 12288 more (16384 in all) fixed that. The reserve
    # belongs to this connection profile, not to reply sizing; effort "none" turns thinking off, and the reserve with it.
    DEEPSEEK_REASONING_RESERVE_TOKENS = 12_288

    @property
    def reasoning_output_reserve(self):
        """Source276: tokens this route's thinking may spend out of max_tokens before it answers (reply sizing). Only
        DeepSeek's official connection: the same gate as its reasoning setting (_official_deepseek)."""
        if _official_deepseek(self.route) and self.reasoning_effort != 'none':
            return self.DEEPSEEK_REASONING_RESERVE_TOKENS
        return 0

    def _local_limits(self, request, base):
        """thinkfit1 (b): this local call's watch limits from what its route has shown (model_thinking.local_limits);
        today's numbers until it has answered once. It can't fail a call."""
        try:
            from .model_thinking import facts_key, local_limits, route_facts
            # Thinking is off only when this request asks for none and the load's probe found a form that turns it off
            # (Codex 2: "low" or an unproven field keeps the reserve watch on), or the probe forces a form.
            thinking_off = self.forced_thinking_form is not None or (
                request.reasoning_effort == "none" and self._thinking_form(request) is not None)
            return local_limits(base, route_facts(facts_key(self.route)),
                                request_bytes=len(encode_http_model_request(self.route, replace(
                                    request, reasoning_effort=None))),
                                thinking_on=not thinking_off,
                                ready_known=self.ready_known is True,
                                max_output_tokens=request.max_output_tokens)
        except Exception as noted:
            note_failure("model_provider.local_limits_failed",
                         "A local call's watch limits could not be worked out from its route's facts; "
                         "the default limits were used.",
                         component="model_provider", error=noted, code="local_limits_failed")
            return base

    def _learn_facts(self, request, watch, answer):
        """thinkfit1 (b): what this ended local call teaches its route. A call AR ended teaches only its timings."""
        if self.learns_facts is not True:
            return
        try:
            from .model_thinking import facts_key, note_call
            usage = getattr(answer, "usage", None)
            note_call(facts_key(self.route),
                      request_bytes=len(encode_http_model_request(self.route, replace(request, reasoning_effort=None))),
                      summary=watch.summary(),
                      completion_tokens=None if usage is None else usage.completion_tokens,
                      reasoning_tokens=(answer.reasoning_tokens if type(getattr(answer, "reasoning_tokens", None)) is int
                                        else watch.thinking_pieces),
                      answered=answer is not None and answer.finish_reason != "length"
                      and bool(answer.content or answer.tool_calls))
        except Exception as noted:
            note_failure("model_provider.route_facts_learn_failed",
                         "What a local call showed could not be taught to its route; "
                         "the route learned nothing from that call.",
                         component="model_provider", error=noted, code="route_facts_learn_failed")

    def _strip_thinking_text(self, normalized):
        """thinkfit1 (Codex 6): only on a load whose probe found its thinking left inside the reply text (with that
        load's own tags), one leading closed block is removed before the reply enters history or is judged; once per
        route a row says so. A leading block on such a load that never closes is not an answer and is not deleted
        either: the reply counts as thinking only, ended by its length (the "thinking used the reply" path). SE1: so
        does a reply with nothing left once its thinking is removed. A load that was not probed is read by the
        standard tags, and only for a thinking preamble ended by a closing tag alone on its own line
        (model_thinking.strip_thinking). Every other reply is left exactly as it came."""
        tags = self.text_thinking_tags
        if self.route.privacy != "local_only" or normalized.get("reasoning"):
            return normalized
        from .model_thinking import STANDARD_TAGS, strip_thinking
        if tags is None:
            text = normalized.get("content")
            if not isinstance(text, str) or text.lstrip().startswith(STANDARD_TAGS[0]):
                return normalized
            tags = STANDARD_TAGS
        content, removed, unclosed = strip_thinking(normalized.get("content"), tags)
        if (unclosed or (removed and not content)) and not normalized.get("tool_calls"):
            return {**normalized, "content": "", "content_seen": False, "finish_reason": "length",
                    "reasoning": {"chars": len(normalized.get("content") or ""), "fields": ("text_block",)}}
        if not removed:
            return normalized
        try:
            from .model_thinking import facts_key
            from .model_call_watch import record_step
            key = facts_key(self.route)
            if key not in _THINKING_IN_TEXT:
                _THINKING_IN_TEXT.add(key)
                record_step("model_call.thinking_in_text",
                            "This local model's thinking came back inside its reply text; AR removes it before the "
                            "reply is used.", self.route.provider_id,
                            {"removed_chars": removed},
                            "observed", component="harness.model-call-watch")
        except Exception:
            pass
        return {**normalized, "content": content, "content_seen": bool(content)}

    def _thinking_form(self, request):
        """thinkfit1: the form this request's thinking takes on this route, or None (sent as before)."""
        return thinking_form_for(request, self.thinking_forms, self.forced_thinking_form)

    def _encode_request(self, request, images, *, include_usage=False):
        # Built for each send, so a refusal learned during this call shapes the next send. ctxfit2: sent_body, the
        # one body AR's last fit check estimates too.
        return sent_body(self.route, request, images, include_usage=include_usage,
                         thinking_forms=self.thinking_forms, thinking_tags=self.thinking_tags,
                         forced_thinking_form=self.forced_thinking_form, reasoning_effort=self.reasoning_effort)

    def measure_prompt_tokens(self, request, *, cancellation=None, timeout_seconds=5):
        """Optional complete rendered-prompt count; unsupported routes keep estimates."""
        if self._prompt_token_counter is None:
            return None
        return self._prompt_token_counter(request, cancellation=cancellation, timeout_seconds=timeout_seconds)

    def execute(
        self,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> ModelExecutionResult:
        from .model_call_watch import CallWatch, HOSTED_LIMITS, LOCAL_LIMITS, attach_watch, learned_limits, record_call
        from .account_facts import check_before_call
        check_before_call(self)  # Source332a (item 2): a balance at zero refuses the call before anything is sent.

        # A call that doesn't stream sends nothing until it's done, so only the saved limit can guard it.
        local = self.route.provider_id == "agent-rocko-local" or self.route.privacy == "local_only"
        from .model_request_context import freeze_route_bytes_per_token, route_bytes_per_token, stream_proven, wire_request

        rate = route_bytes_per_token(self.route)
        valid_request = isinstance(request, ModelRequest)
        if valid_request and request.reasoning_effort is None and self.forced_thinking_form is None:
            from .model_thinking import tight_slot_effort
            level = tight_slot_effort(self.route, self.context_tokens)
            if level is not None:
                from .model_thinking import honours, sendable_effort
                level = sendable_effort(self, level)  # SE2: a probed load is sent only a level its probe honours.
                if honours(self, level):
                    request = replace(request, reasoning_effort=level)
        caller_stream = valid_request and request.stream
        wire = wire_request(self.route, request) if valid_request else request
        sequence_offset = last_sequence = 0

        def forward_event(event):
            nonlocal last_sequence
            last_sequence = sequence_offset + event.sequence
            on_stream_event(replace(event, sequence=last_sequence) if sequence_offset else event)

        events = forward_event if caller_stream and on_stream_event is not None else None
        watch = None
        if isinstance(wire, ModelRequest) and wire.stream:
            limits = LOCAL_LIMITS if local else HOSTED_LIMITS
            basis = None
            if local:
                limits = self._local_limits(wire, limits)
            else:  # The same key the call's record row is written under (record_shadow below).
                from .model_call_record import route_identity
                limits, basis = learned_limits(
                    limits, deadline=self.timeout_seconds, route=self.route.provider_id, model=self.route.model,
                    kind="http_delta", request=request, route_key=route_identity(self),
                    effort=self.reasoning_effort or getattr(request, "reasoning_effort", None) or "provider-default")
            if wire is not request and not stream_proven(self.route):
                # Source306: until this route has streamed a real answer, an engine that ignores "stream" and holds a
                # whole answer must not be cut at the start limit; the route timeout guards it.
                from dataclasses import replace as _replace_limits
                limits = _replace_limits(limits, first_event=None)
                if basis is not None:
                    basis = {**basis, "first_event_basis": "unproven_stream"}
            watch = CallWatch(limits)
            watch.limit_basis = basis
            if basis is not None:
                watch.progress_quiet = HOSTED_LIMITS.quiet  # A raised watch limit never lengthens a budget or end.
            attach_watch(cancellation, watch)  # Source307b: the step's budget and the hard end judge progress by it.
        failure = None
        answer = None
        control = None
        started_at = time.time()
        try:
            with (freeze_route_bytes_per_token(self.route, rate),
                  HTTPExecutionControl(self.timeout_seconds, cancellation, watch) as control):
                for attempt in range(3):  # Streaming and JSON mode can each be dropped once.
                    control.forced_stream = wire is not request and wire.stream
                    try:
                        answer = self._execute(
                            wire, cancellation=cancellation,
                            on_stream_event=events, caller_stream=caller_stream, control=control,
                        )
                        break
                    except _SendChanged:
                        if attempt == 2:
                            raise
                        # The refusal named the request's shape and that is now learned, so this request differs.
                        sequence_offset = last_sequence
                        wire = wire_request(self.route, request)
                        if watch is not None and not wire.stream:
                            watch.ended = True
                            watch = control.watch = None  # The route deadline now guards the whole response.
                if sequence_offset:
                    answer = replace(answer, stream_event_count=answer.stream_event_count + sequence_offset)
        except HTTPExecutionStopped as exc:
            failure = (ModelExecutionCancelled() if exc.reason == "cancelled" else
                       ModelProviderError("timeout", "Model provider execution exceeded its deadline"))
            if (need := getattr(control, "request_context_need", None)) and exc.reason != "cancelled":
                failure.request_context_need = need
            raise failure from None
        except BaseException as error:
            failure = error
            if isinstance(error, ModelProviderError) and (need := getattr(control, "request_context_need", None)):
                error.request_context_need = need
            raise
        finally:
            if failure is not None and watch is not None:
                try:  # Source253: whether anything arrived, so a network wait knows a retry repeats nothing.
                    failure.first_event_seen = watch.first_event_at is not None
                except AttributeError:
                    pass
            if local and watch is not None:
                self._learn_facts(wire, watch, answer)
            record_call(watch, provider_id=self.route.provider_id, model=self.route.model,
                        request_id=getattr(request, "request_id", None), error=failure, local=local,
                        saved_seconds=self.timeout_seconds,
                        prompt_tokens=getattr(getattr(answer, "usage", None), "prompt_tokens", None),
                        context_tokens=self.context_tokens)
            from .model_call_record import note as record_shadow, route_identity  # Source281: never waits.
            # _encode_request: the connection's own effort replaces a request's; a request's goes only to local routes.
            record_shadow(watch=watch, route=self.route.provider_id, transport="http", model=self.route.model,
                          effort=self.reasoning_effort or getattr(request, "reasoning_effort", None) or "provider-default",
                          kind="http_delta" if watch is not None else "unwatched", request=request,
                          started_at=started_at, error=failure, route_key=route_identity(self))
            from .model_route_cooling import note_call
            from .account_facts import after_402
            # Source332a (item 2): after a 402 the balance is read; at zero it is marked out until a check shows funds.
            if not (getattr(failure, "status_code", None) == 402 and after_402(self)):
                # Source332a review F2: the route's model and endpoint origin, so a 429 holds this model only.
                note_call(self.route.provider_id, failure, started_at=started_at, model=self.route.model,
                          origin=self.route.endpoint_origin)
        observation = getattr(control, "prompt_observation", None)
        if observation is not None:
            # The exchange and final cancellation/deadline check have completed. Persistence runs off this path.
            from .model_request_context import observe_prompt_usage
            body_bytes, prompt_tokens, cached = observation
            try:
                observe_prompt_usage(self.route, body_bytes, prompt_tokens, cached=cached)
            except (OSError, ValueError, RuntimeError) as error:
                from .log_failure_note import note_failure
                note_failure("model_provider.prompt_observation_failed", "Prompt usage could not calibrate this route.",
                             component="model_provider", error=error, code="prompt_observation_failed")
        return answer

    def _execute(
        self,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None,
        caller_stream: bool,
        control: HTTPExecutionControl,
    ) -> ModelExecutionResult:
        if not isinstance(request, ModelRequest):
            raise TypeError("request must be a ModelRequest")
        if _cancelled(cancellation):
            raise ModelExecutionCancelled()
        if (_official_deepseek(self.route) and self.reasoning_effort in {'low','high','max'}
                and (request.tools or any(message.role == 'tool' for message in request.messages))):
            raise ModelProviderError('unsupported_tool_calls',
                'Explicit DeepSeek thinking with tools requires provider reasoning continuity, '
                'which this adapter has not qualified. Select reasoning Off for agent tools; '
                'thinking levels remain available for tool-free text requests.')
        images = {}
        image_count = sum(len(message.image_artifact_ids) for message in request.messages)
        if image_count:
            from .model_images import model_image_limits, prepare_model_image

            image_max_side, image_reserve = model_image_limits(self.context_tokens, image_count)
            if self.image_artifact_store is None:
                raise ModelProviderError("vision_unavailable", "This route has no qualified image artifact reader")
            for message in request.messages:
                for artifact_id in message.image_artifact_ids:
                    control.check()
                    if artifact_id not in images:
                        images[artifact_id] = prepare_model_image(self.image_artifact_store, artifact_id, check_active=control.check, max_side=image_max_side)
        forced = getattr(control, "forced_stream", False)  # Source306: AR streams it for its own watch.
        encoded = self._encode_request(request, images, include_usage=forced)
        if len(encoded) > (4 * MAX_MODEL_REQUEST_BYTES if image_count else MAX_MODEL_REQUEST_BYTES):
            raise ValueError("normalized model request exceeds its byte limit")
        from .model_context_budget import context_limits
        from .model_request_context import HTTP_CONTEXT_OVERHEAD_TOKENS, counted_overhead_tokens
        limits = context_limits(self)
        fit_overhead_tokens = HTTP_CONTEXT_OVERHEAD_TOKENS
        count = recall_prompt_count(self.route, request) if not image_count and _PROMPT_COUNTS else None
        if image_count:
            # The base64 transport is not language context. Reserve bounded image
            # context separately; leave the ordinary text/schema estimate intact.
            context_body = encode_http_model_request(self.route, request,
                image_content={key: {"type": "image_url", "image_url": {"url": ""}} for key in images})
            estimated_tokens = (estimate_http_context_tokens(context_body, request.max_output_tokens,
                                bytes_per_token=limits.bytes_per_token) + image_count * image_reserve)
            control.request_context_need = (len(context_body),
                request.max_output_tokens + HTTP_CONTEXT_OVERHEAD_TOKENS + image_count * image_reserve)
        else:
            estimated_tokens = estimate_http_context_tokens(encoded, request.max_output_tokens,
                                                            bytes_per_token=limits.bytes_per_token)
            control.request_context_need = (len(encoded), request.max_output_tokens + HTTP_CONTEXT_OVERHEAD_TOKENS)
        effective_limit = limits.ceiling  # Source273: admission is a fit check (equal without a report).
        if estimated_tokens > effective_limit and not image_count:
            if count is None:
                count = self.measure_prompt_tokens(request, cancellation=cancellation,
                    timeout_seconds=min(5, control.remaining()))
            control.check()
            if count is not None:
                if type(count) is not int or not 0 <= count <= 2_097_152:
                    raise ModelProviderError("invalid_token_count", "Provider prompt count is invalid")
                fit_overhead_tokens = counted_overhead_tokens(effective_limit)
                estimated_tokens = count + request.max_output_tokens + fit_overhead_tokens
        if count is not None:
            control.had_prompt_count = True
        if estimated_tokens > effective_limit:
            raise ModelProviderError("context_budget_exhausted",
                "Request, tool schemas and answer reserve exceed this route's estimated context budget")
        parsed = urlsplit(self.route.endpoint)

        def validate_loopback(resolved):
            addresses = {item[4][0] for item in resolved}
            if not addresses or any(
                not ipaddress.ip_address(address.split("%", 1)[0]).is_loopback
                for address in addresses
            ):
                raise ModelProviderError(
                    "privacy_violation",
                    "local-only provider resolved outside loopback",
                )

        validate_addresses = validate_loopback if self.route.privacy == "local_only" else None
        path = parsed.path.rstrip("/") + "/chat/completions"
        if self.local_transport is not None:
            # The product-owned WSL bridge reaches loopback on the same Windows
            # host. Keep the logical route and its privacy validation unchanged.
            # This dependency is internal; endpoint configuration cannot supply it.
            try:
                resolved = control.resolve(
                    parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80),
                )
            except OSError as exc:
                raise ModelProviderError(
                    "transport_error", "provider hostname resolution failed",
                ) from exc
            validate_loopback(resolved)
            endpoint_with_control = getattr(self.local_transport, "endpoint_with_control", None)
            transport = urlsplit(
                endpoint_with_control(check_active=control.check, deadline=control.deadline)
                if callable(endpoint_with_control) else self.local_transport.endpoint()
            )
            control.check()
            try:
                address = ipaddress.ip_address(transport.hostname or "")
            except ValueError:
                raise ModelProviderError("privacy_violation", "Host transport requires a literal private address") from None
            if (transport.scheme != "http" or not address.is_private or address.is_unspecified
                    or address.is_multicast or transport.username or transport.password
                    or transport.path not in {"", "/"} or transport.query or transport.fragment
                    or transport.port is None):
                raise ModelProviderError("privacy_violation", "Host transport binding is invalid")
            parsed = transport
            validate_addresses = None
        headers = {
            "Accept": "text/event-stream" if request.stream else "application/json",
            "Content-Type": "application/json",
            "Content-Length": str(len(encoded)),
            "X-Request-ID": request.request_id,
        }
        if self._api_key is not None:
            headers["Authorization"] = f"Bearer {self._api_key}"
        def new_connection():
            return control.connection(
                parsed.hostname, parsed.port, secure=parsed.scheme == "https",
                validate=validate_addresses,
            )

        connection = new_connection()
        response = None
        started_at_ns = time.time_ns()
        started_monotonic_ns = time.monotonic_ns()
        started_cpu_ns = time.process_time_ns()
        deadline = control.deadline
        retry_event_count = 0
        last_sequence = 0
        state_shown = False

        def show_state(state):
            nonlocal retry_event_count, last_sequence, state_shown
            # A route with no reasoning shows its text as it comes, so it needs no line.
            if on_stream_event is None or (state != "thinking" and not state_shown):
                return
            state_shown = True
            from .chat_activity import activity_event

            event = activity_event("chat-model", "model", "running", state.capitalize())
            retry_event_count += 1
            last_sequence += 1
            on_stream_event(ModelStreamEvent(last_sequence, event.event_type, activity=event.activity))

        if control.watch is not None:
            control.watch.on_state = show_state

        def retry_activity(status, attempt, delay=0):
            nonlocal retry_event_count, last_sequence
            if on_stream_event is None:
                return
            from .chat_activity import activity_event

            event = activity_event("provider-rate-limit", "model", status,
                {"waiting": "Waiting for provider", "completed": "Provider retry started",
                 "cancelled": "Provider retry cancelled", "failed": "Provider retry stopped"}[status],
                details={"attempt": attempt, "delay_seconds": delay,
                         "max_attempts": self.max_rate_limit_retries + 1})
            retry_event_count += 1
            last_sequence = retry_event_count
            on_stream_event(ModelStreamEvent(retry_event_count, event.event_type, activity=event.activity))

        def stream_event(event):
            nonlocal last_sequence
            control.check()
            if on_stream_event is not None:
                from dataclasses import replace

                last_sequence = event.sequence + retry_event_count
                on_stream_event(replace(event, sequence=last_sequence))

        try:
            for attempt in range(self.max_rate_limit_retries + 1):
                control.check()
                connection.request("POST", path, body=encoded, headers=headers)
                response = connection.getresponse()
                control.check()
                if control.watch is not None:
                    control.watch.alive()  # A reply of any kind proves the connection, and a 429 wait follows.
                from .endpoint_quota import response_limits
                observed_rate_limits = response_limits(response)
                self.rate_limit_observation = observed_rate_limits
                if response.status != 429 or attempt == self.max_rate_limit_retries:
                    break
                hint = response.getheader("Retry-After", "")
                delay = 0.5 * 2 ** attempt
                if hint:
                    try:
                        delay = float(hint)
                    except ValueError:
                        from email.utils import parsedate_to_datetime

                        try:
                            delay = max(0, parsedate_to_datetime(hint).timestamp() - time.time())
                        except (ValueError, TypeError, OverflowError):
                            pass
                # Do not retry earlier than a long server-requested wait or
                # replay transport/stream failures with an uncertain outcome.
                if not math.isfinite(delay) or delay < 0 or delay > 10 or time.monotonic() + delay >= deadline:
                    break
                response.close()
                connection.close()
                try:
                    retry_activity("waiting", attempt + 2, delay)
                    wake = time.monotonic() + delay
                    while time.monotonic() < wake:
                        control.check()
                        time.sleep(min(0.05, max(0, wake - time.monotonic())))
                    control.check()
                    connection = new_connection()
                except BaseException as error:
                    # The wait has ended even when no next request was sent.
                    # Feedback failure must never replace the original cause.
                    cancelled = isinstance(error, ModelExecutionCancelled) or (
                        isinstance(error, HTTPExecutionStopped) and error.reason == "cancelled"
                    )
                    try:
                        retry_activity("cancelled" if cancelled else "failed", attempt + 2)
                    except BaseException:
                        pass
                    raise
                retry_activity("completed", attempt + 2)
            if response.status < 200 or response.status >= 300:
                # A stalled body must not turn a known rejection into a timeout, so this
                # read is short, can't raise, and only reaches the operator file.
                body = save_error_body(response, provider_id=self.route.provider_id,
                                       request_id=request.request_id, status=response.status)
                from .model_request_context import learn_refusal, requests_stream_usage
                from .model_context_budget import context_ceiling
                before = context_ceiling(self)  # Source273: a named window lowers the ceiling, not the typed size.
                from .model_request_context import HTTP_CONTEXT_OVERHEAD_TOKENS
                refusal = learn_refusal(self.route, request, response.status, body,
                    prompt_tokens=estimated_tokens - request.max_output_tokens - fit_overhead_tokens,
                    promoted_stream=forced, stream_usage=requests_stream_usage(self.route, request, include_usage=forced))
                if refusal in ("json_mode_with_tools", "stream_refused"):
                    raise _SendChanged()
                if refusal in ("context_window", "context_window_bound"):
                    # B2 (Source154): only a smaller window the provider named makes the same route worth another
                    # call. Source234: an unnamed refusal still fits later requests below the refused prompt.
                    after = context_ceiling(self)
                    shrank = after is not None and (before is None or after < before)
                    named = refusal == "context_window"
                    if named:
                        detail = (f"it allows {after} tokens, and the next request on this route is fitted to that"
                                  if shrank else "the named window did not lower this route's limit, so another route is next")
                    else:
                        detail = (f"this route now fits requests below {after} tokens and another route is next"
                                  if shrank else "no smaller bound was learned, so another route is next")
                    raise ModelProviderError(
                        "context_budget_exhausted",
                        f"The provider refused the prompt as longer than this model's context window; {detail}",
                        status_code=response.status if named and shrank else None,
                    )
                refused = ModelProviderError(
                    "upstream_status",
                    f"provider returned HTTP {response.status}",
                    status_code=response.status,
                )
                if response.status == 429:  # Source332a (item 3): the provider's own reset, for the cooling record.
                    from .endpoint_quota import reset_seconds
                    refused.rate_limit_observation = observed_rate_limits
                    wait = reset_seconds(observed_rate_limits)
                    if wait is not None and wait > 0:  # Review F6: no wait named is none known (growing wait).
                        refused.reset_at = time.time() + wait
                raise refused
            whole = (response.getheader("Content-Type") or "").split(";")[0].strip().lower() == "application/json"
            if request.stream and not whole:
                normalized = self._read_stream(
                    response,
                    request=request,
                    cancellation=cancellation,
                    on_stream_event=stream_event,
                    started_monotonic_ns=started_monotonic_ns,
                    allow_google_metadata=urlsplit(self.route.endpoint).hostname == 'generativelanguage.googleapis.com',
                    watch=control.watch,
                    normalize=self._strip_thinking_text,
                )
                if forced:
                    self._check_forced_stream(normalized, request)
            else:
                normalized = self._read_response(response, request=request,
                    allow_google_metadata=urlsplit(self.route.endpoint).hostname == 'generativelanguage.googleapis.com',
                    normalize=self._strip_thinking_text)
                if request.stream:
                    from .model_request_context import learn_no_stream
                    learn_no_stream(self.route)
        except ModelProviderError:
            control.check()
            raise
        except socket.gaierror as exc:
            control.check()
            raise ModelProviderError(
                "name_resolution_failed",
                "The model provider's address could not be resolved. Check networking and try again.",
            ) from exc
        except (OSError, socket.timeout, http.client.HTTPException) as exc:
            control.check()
            raise ModelProviderError("transport_error", "provider transport failed") from exc
        finally:
            if response is not None:
                response.close()
            connection.close()
        control.check()
        if caller_stream and not request.stream:
            events = []
            if normalized["content"]:
                events.append(("content.delta", normalized["content"]))
            if normalized["tool_calls"]:
                events.append(("tool.delta", ""))
            events.append(("response.progress", ""))
            for sequence, (event_type, delta) in enumerate(events, 1):
                stream_event(ModelStreamEvent(sequence, event_type, delta, normalized["observed_model"],
                                              normalized["finish_reason"] if sequence == len(events) else None))
            normalized["stream_event_count"] = len(events)
        completed_at_ns = time.time_ns()
        latency_ms = (time.monotonic_ns() - started_monotonic_ns) / 1_000_000
        cached = normalized.get('engine_fields', {}).get('usage', {}).get('cached_prompt_tokens')
        if (type(cached) is not int or normalized['usage'] is None
                or not 0 <= cached <= normalized['usage'].prompt_tokens):
            cached = None
        result = ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=normalized["observed_model"],
            privacy=self.route.privacy,
            content=normalized["content"],
            finish_reason=normalized["finish_reason"],
            usage=normalized["usage"],
            started_at_ns=started_at_ns,
            completed_at_ns=completed_at_ns,
            latency_ms=latency_ms,
            time_to_first_token_ms=normalized["ttft_ms"],
            stream_event_count=normalized["stream_event_count"] + retry_event_count,
            response_sha256=normalized["response_sha256"],
            process_cpu_ms=(time.process_time_ns() - started_cpu_ns) / 1_000_000,
            process_peak_rss_bytes=_peak_rss_bytes(),
            request_bytes=len(encoded),
            response_bytes=normalized["response_bytes"],
            tool_calls=normalized["tool_calls"],
            cached_prompt_tokens=cached,
            reasoning_chars=normalized.get('reasoning', {}).get('chars'),
            reasoning_fields=normalized.get('reasoning', {}).get('fields', ()),
            reasoning_tokens=normalized.get('engine_fields', {}).get('usage', {}).get('reasoning_tokens'),
            wire_reasoning_effort=self.reasoning_effort or request_reasoning_level(
                self.route, request, self._thinking_form(request)) or lmstudio_level(
                self.route, request, self._thinking_form(request), self.thinking_forms),
        )
        cached_sample = normalized.get("prompt_usage_cached")
        if self.learns_facts and not image_count and not getattr(control, "had_prompt_count", False) and cached_sample is not None:
            from .model_context_budget import qualified_local_counter
            if not qualified_local_counter(self):
                control.prompt_observation = (len(encoded), result.usage.prompt_tokens, cached_sample)
        fields = normalized.get('engine_fields', {})
        if self.response_observer is not None and (
            fields.get('usage', {}).get('cached_prompt_tokens') is not None
            or any(value is not None for value in fields.get('timings', {}).values())
        ):
            try:
                self.response_observer({
                    'schema_version': 1, 'basis': 'last_returned_field_groups',
                    'request_id': request.request_id, 'response_sha256': result.response_sha256,
                    'stream': request.stream and not whole, 'fields': fields,  # Source306: as answered
                })
            except Exception:
                # Optional diagnostics cannot turn a valid completion into failure.
                pass
        return result

    def _check_forced_stream(self, normalized, request):
        """Source306: a call AR streamed for its own watch answers as a whole answer would. A stop with no content
        and no tool calls fails as the whole-body path does. A route that streamed without usage sends its calls as
        asked from now on, so later callers get the usage a whole answer has."""
        from .model_request_context import learn_no_stream, learn_stream_proven
        if not normalized["content_seen"] and not normalized["tool_calls"] and normalized["finish_reason"] != "length":
            _raise_response_failure(ModelProviderError("invalid_response", "provider content is invalid"), request, {
                "content": None, "finish_reason": normalized["finish_reason"], "usage": normalized["usage"],
                "response_sha256": normalized["response_sha256"], "response_bytes": normalized["response_bytes"]})
        if normalized["usage"] is None:
            learn_no_stream(self.route)
        elif normalized["stream_event_count"]:
            learn_stream_proven(self.route)

    @staticmethod
    def _read_response(response: http.client.HTTPResponse, *, request: ModelRequest, allow_google_metadata=False,
                       normalize=None) -> dict[str, Any]:
        length = response.getheader("Content-Length")
        if length is not None:
            try:
                declared = int(length)
            except ValueError as exc:
                raise ModelProviderError("invalid_response", "invalid Content-Length") from exc
            if declared < 0 or declared > MAX_MODEL_RESPONSE_BYTES:
                raise ModelProviderError("response_too_large", "provider response exceeds limit")
        body = response.read(MAX_MODEL_RESPONSE_BYTES + 1)
        if len(body) > MAX_MODEL_RESPONSE_BYTES:
            raise ModelProviderError("response_too_large", "provider response exceeds limit")
        try:
            payload = loads_bounded_json(body, max_bytes=MAX_MODEL_RESPONSE_BYTES)
        except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as exc:
            raise ModelProviderError("invalid_response", "provider returned invalid JSON") from exc
        if not isinstance(payload, Mapping):
            raise ModelProviderError("invalid_response", "provider response must be an object")
        choice = _choice(payload.get("choices"))
        finish_reason = choice.get("finish_reason")
        if finish_reason is not None and not isinstance(finish_reason, str):
            raise ModelProviderError("invalid_response", "finish_reason is invalid")
        message = choice.get("message")
        if not isinstance(message, Mapping):
            raise ModelProviderError("invalid_response", "provider message is missing")
        try:
            tool_calls = _provider_tool_calls(
                message.get("tool_calls"), request=request, finish_reason=finish_reason,
                allow_google_metadata=allow_google_metadata,
            )
        except ModelProviderError as error:
            _raise_response_failure(error, request, {
                "content": message.get("content"), "finish_reason": finish_reason,
                "usage": payload.get("usage"), "response_sha256": hashlib.sha256(body).hexdigest(),
                "response_bytes": len(body),
            })
        content = message.get("content")
        if content is None and (tool_calls or finish_reason == "length"):
            content = ""
        if not isinstance(content, str) or len(content) > MAX_MODEL_CONTENT_CHARS:
            _raise_response_failure(ModelProviderError("invalid_response", "provider content is invalid"), request, {
                "content": content, "finish_reason": finish_reason,
                "usage": payload.get("usage"), "response_sha256": hashlib.sha256(body).hexdigest(),
                "response_bytes": len(body),
            })
        observed_model = payload.get("model")
        if observed_model is not None and (
            not isinstance(observed_model, str) or not observed_model or len(observed_model) > 512
        ):
            raise ModelProviderError("invalid_response", "observed model is invalid")
        raw_usage = payload.get("usage")
        usage = _usage(raw_usage)
        normalized = {
            "observed_model": observed_model,
            "content": content,
            "finish_reason": finish_reason,
            "usage": usage,
            "prompt_usage_cached": _prompt_usage_cached(raw_usage, usage),
            "ttft_ms": None,
            "stream_event_count": 0,
            "response_sha256": hashlib.sha256(body).hexdigest(),
            "response_bytes": len(body),
            "tool_calls": tool_calls,
            "engine_fields": _engine_response_fields(payload),
            "reasoning": _reasoning_summary(message),
        }
        if normalize is not None:  # SE1: thinking left in the text is removed before the required JSON is judged.
            normalized = normalize(normalized)
        _validate_response_json(normalized, request)
        return normalized

    @staticmethod
    def _read_stream(
        response: http.client.HTTPResponse,
        *,
        request: ModelRequest,
        cancellation: CancellationSignal | None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None,
        started_monotonic_ns: int,
        allow_google_metadata: bool = False,
        watch: Any = None,
        normalize: Any = None,
    ) -> dict[str, Any]:
        total_bytes = 0
        raw_hasher = hashlib.sha256()
        data_lines: list[bytes] = []
        content_parts: list[str] = []
        content_chars = 0
        observed_model: str | None = None
        finish_reason: str | None = None
        usage: ModelUsage | None = None
        prompt_usage_cached = None
        cache_seen = False
        ttft_ms: float | None = None
        event_count = 0
        done = False
        tool_fragments: dict[int, dict[str, str]] = {}
        tool_argument_chars = 0
        engine_fields: dict[str, Any] = {}
        reasoning_chars = 0
        reasoning_fields: set[str] = set()
        thinking_cut = False

        def cut_by_thinking(stop):
            return (getattr(stop, "watch_reason", None) == "thinking_used_reply" and not any(content_parts)
                    and not tool_fragments)

        def merge_tool_deltas(value: Any) -> bool:
            nonlocal tool_argument_chars
            if value in (None, []):
                return False
            if not request.tools:
                raise ModelProviderError(
                    "unsupported_tool_calls",
                    "provider requested tools when none were authorized",
                )
            if not isinstance(value, Sequence) or isinstance(
                value, (str, bytes, bytearray)
            ):
                raise ModelProviderError(
                    "invalid_response",
                    "provider stream tool_calls must be an array",
                )
            for item in value:
                if not isinstance(item, Mapping) or not set(item).issubset(
                    {"index", "id", "type", "function"} | ({'extra_content'}
                     if allow_google_metadata else set())
                ):
                    raise ModelProviderError(
                        "invalid_response",
                        "provider stream tool_call has incorrect fields",
                    )
                index = item.get("index")
                if index is None and allow_google_metadata:
                    # Google's compatible stream can send a complete named call
                    # without OpenAI's fragment index. A stable, bounded call ID
                    # is sufficient to associate it; never guess for anonymous
                    # continuation fragments or for another provider.
                    call_id = item.get('id')
                    if isinstance(call_id, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}', call_id):
                        index = next((key for key, fragment in tool_fragments.items() if fragment['id'] == call_id),
                                     max(tool_fragments, default=-1) + 1)
                if (
                    isinstance(index, bool)
                    or not isinstance(index, int)
                    or index < 0
                ):
                    raise ModelProviderError(
                        "invalid_response",
                        "provider stream tool_call index is invalid",
                    )
                if index >= MAX_MODEL_TOOL_CALLS:
                    raise ModelProviderError(
                        "response_too_large",
                        f"provider stream tool_calls exceed the {MAX_MODEL_TOOL_CALLS}-call limit",
                    )
                fragment = tool_fragments.setdefault(
                    index,
                    {"id": "", "name": "", "arguments": ""},
                )
                if 'extra_content' in item:
                    try:
                        signature = _google_thought_signature(item)
                        # Validate the opaque field with the same bounded value
                        # contract used by saved model results.
                        ModelToolCall('signature-check', 'check', {}, signature)
                    except (TypeError, ValueError, UnicodeError):
                        raise ModelProviderError('invalid_response', 'Invalid Google tool signature') from None
                    if signature is not None:
                        if fragment.get('thought_signature') not in (None, signature):
                            raise ModelProviderError('invalid_response', 'Google tool signature changed within a call')
                        fragment['thought_signature'] = signature
                item_type = item.get("type")
                if item_type not in (None, "function"):
                    raise ModelProviderError(
                        "invalid_response",
                        "provider stream tool_call type is invalid",
                    )
                call_id = item.get("id")
                if call_id is not None:
                    if not isinstance(call_id, str) or (
                        fragment["id"] and fragment["id"] != call_id
                    ):
                        raise ModelProviderError(
                            "invalid_response",
                            "provider stream tool_call id changed",
                        )
                    fragment["id"] = call_id
                function = item.get("function")
                if function is None:
                    continue
                if not isinstance(function, Mapping) or not set(function).issubset(
                    {"name", "arguments"}
                ):
                    raise ModelProviderError(
                        "invalid_response",
                        "provider stream tool_call function is invalid",
                    )
                name = function.get("name")
                if name is not None:
                    if not isinstance(name, str) or (
                        fragment["name"] and fragment["name"] != name
                    ):
                        raise ModelProviderError(
                            "invalid_response",
                            "provider stream tool_call name changed",
                        )
                    fragment["name"] = name
                arguments = function.get("arguments")
                if arguments is not None:
                    if not isinstance(arguments, str):
                        raise ModelProviderError(
                            "invalid_response",
                            "provider stream tool arguments must be text",
                        )
                    tool_argument_chars += len(arguments.encode("utf-8"))
                    if tool_argument_chars > MAX_MODEL_TOOL_ARGUMENT_BYTES:
                        raise ModelProviderError(
                            "response_too_large",
                            "provider stream tool arguments exceed their byte limit",
                        )
                    fragment["arguments"] += arguments
            if len(tool_fragments) > MAX_MODEL_TOOL_CALLS:
                raise ModelProviderError(
                    "response_too_large",
                    "provider stream tool_calls exceed their item limit",
                )
            return True

        def emit_payload(raw: bytes) -> None:
            nonlocal content_chars, observed_model, finish_reason, usage, prompt_usage_cached, cache_seen
            nonlocal ttft_ms, event_count, done
            nonlocal reasoning_chars
            if raw == b"[DONE]":
                done = True
                return
            try:
                payload = loads_bounded_json(raw, max_bytes=MAX_STREAM_LINE_BYTES)
            except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as exc:
                raise ModelProviderError("invalid_response", "provider stream returned invalid JSON") from exc
            if not isinstance(payload, Mapping):
                raise ModelProviderError("invalid_response", "provider stream event must be an object")
            if payload.get("error") is not None:
                raise ModelProviderError("upstream_stream_error", "provider reported an error during the response stream")
            candidate_model = payload.get("model")
            if candidate_model is not None:
                if not isinstance(candidate_model, str) or not candidate_model or len(candidate_model) > 512:
                    raise ModelProviderError("invalid_response", "observed model is invalid")
                if observed_model is not None and observed_model != candidate_model:
                    raise ModelProviderError("invalid_response", "observed model changed during stream")
                observed_model = candidate_model
            if payload.get("usage") is not None:
                usage = _usage(payload["usage"])
                prompt_usage_cached = _prompt_usage_cached(payload["usage"], usage)
                cache_seen = cache_seen or prompt_usage_cached is True
            # Groups can arrive on distinct SSE messages. Retain the last
            # present group, including explicit unknowns replacing older data.
            engine_fields.update(_engine_response_fields(payload))
            choices = payload.get("choices", [])
            if not choices:
                return
            choice = _choice(choices)
            delta = choice.get("delta")
            if not isinstance(delta, Mapping):
                raise ModelProviderError("invalid_response", "provider delta is missing")
            reasoning = _reasoning_summary(delta)
            reasoning_chars += reasoning.get('chars', 0)
            reasoning_fields.update(reasoning.get('fields', ()))
            if reasoning.get('chars') and watch is not None:
                watch.thinking()
            has_tool_delta = merge_tool_deltas(delta.get("tool_calls"))
            text = delta.get("content")
            if text is not None and not isinstance(text, str):
                raise ModelProviderError("invalid_response", "provider delta content is invalid")
            text = text or ""
            if content_chars + len(text) > MAX_MODEL_CONTENT_CHARS:
                raise ModelProviderError("response_too_large", "provider content exceeds limit")
            candidate_finish = choice.get("finish_reason")
            if candidate_finish is not None and not isinstance(candidate_finish, str):
                raise ModelProviderError("invalid_response", "finish_reason is invalid")
            if candidate_finish is not None:
                finish_reason = candidate_finish
            if (text or has_tool_delta) and watch is not None:
                watch.writing()
            if (text or has_tool_delta) and ttft_ms is None:
                ttft_ms = (time.monotonic_ns() - started_monotonic_ns) / 1_000_000
            content_parts.append(text)
            content_chars += len(text)
            event_count += 1
            if event_count > MAX_STREAM_EVENTS:
                raise ModelProviderError("response_too_large", "provider emitted too many events")
            if on_stream_event is not None:
                on_stream_event(
                    ModelStreamEvent(
                        sequence=event_count,
                        event_type=(
                            "content.delta"
                            if text
                            else "tool.delta"
                            if has_tool_delta
                            else "response.progress"
                        ),
                        delta=text,
                        observed_model=observed_model,
                        finish_reason=candidate_finish,
                    )
                )

        while not done:
            if _cancelled(cancellation):
                raise ModelExecutionCancelled()
            # thinkfit1 (a): the watch ends a call that thought past its route's reserve with nothing written, from a
            # read or from the check each event runs. It is read as a reply out of room (finish "length"), so the
            # step's one retry takes it as such.
            try:
                line = response.readline(MAX_STREAM_LINE_BYTES + 1)
            except ModelProviderError as stop:
                if not cut_by_thinking(stop):
                    raise
                thinking_cut = True
                break
            if not line:
                break
            total_bytes += len(line)
            if len(line) > MAX_STREAM_LINE_BYTES or total_bytes > MAX_STREAM_RESPONSE_BYTES:
                raise ModelProviderError("response_too_large", "provider stream exceeds limit")
            raw_hasher.update(line)
            stripped = line.rstrip(b"\r\n")
            if not stripped:
                if data_lines:
                    try:
                        emit_payload(b"\n".join(data_lines))
                    except ModelProviderError as stop:
                        if not cut_by_thinking(stop):
                            raise
                        thinking_cut = True
                        break
                    data_lines.clear()
                continue
            if stripped.startswith(b":"):
                continue
            if stripped.startswith(b"data:"):
                data_lines.append(stripped[5:].lstrip())
        if thinking_cut:
            finish_reason, done = "length", True
            data_lines.clear()
        if data_lines and not done:
            emit_payload(b"\n".join(data_lines))
        if not done:
            raise ModelProviderError("truncated_response", "provider stream ended before [DONE]")
        content = "".join(content_parts)
        observation_fields = {
            "content": content, "finish_reason": finish_reason, "usage": usage,
            "response_sha256": raw_hasher.hexdigest(), "response_bytes": total_bytes,
        }
        if tool_fragments and tuple(sorted(tool_fragments)) != tuple(
            range(len(tool_fragments))
        ):
            _raise_response_failure(ModelProviderError(
                "invalid_response",
                "provider stream tool_call indexes are not contiguous",
            ), request, observation_fields)
        raw_tool_calls = [
            {
                "id": tool_fragments[index]["id"],
                "type": "function",
                "function": {
                    "name": tool_fragments[index]["name"],
                    "arguments": tool_fragments[index]["arguments"],
                },
                **({'extra_content': {'google': {'thought_signature': tool_fragments[index]['thought_signature']}}}
                   if 'thought_signature' in tool_fragments[index] else {}),
            }
            for index in sorted(tool_fragments)
        ]
        try:
            tool_calls = _provider_tool_calls(
                raw_tool_calls, request=request, finish_reason=finish_reason,
                allow_google_metadata=allow_google_metadata,
            )
        except ModelProviderError as error:
            _raise_response_failure(error, request, observation_fields)
        normalized = {
            "observed_model": observed_model,
            "content": content,
            "content_seen": any(content_parts),  # Source306: text arrived (a whole body's non-null).
            "finish_reason": finish_reason,
            "usage": usage,
            "prompt_usage_cached": None if thinking_cut or prompt_usage_cached is None else cache_seen,
            "ttft_ms": ttft_ms,
            "stream_event_count": event_count,
            "response_sha256": raw_hasher.hexdigest(),
            "response_bytes": total_bytes,
            "tool_calls": tool_calls,
            "engine_fields": engine_fields,
            "reasoning": ({'chars': reasoning_chars, 'fields': tuple(sorted(reasoning_fields))}
                          if reasoning_fields else {}),
        }
        if normalize is not None:  # SE1: thinking left in the text is removed before the required JSON is judged.
            normalized = normalize(normalized)
        _validate_response_json(normalized, request)
        return normalized


def _raise_response_failure(
    error: ModelProviderError, request: ModelRequest, observed: Mapping[str, Any],
) -> None:
    """Attach bounded facts only after the response has been completely received."""
    try:
        content = observed["content"]
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise TypeError("response observation content must be text or null")
        usage = observed["usage"]
        if not isinstance(usage, ModelUsage):
            usage = _usage(usage)
        observation = ModelResponseObservation(
            request.request_id, observed["finish_reason"], usage,
            observed["response_sha256"], observed["response_bytes"], len(content),
        )
    except (ModelProviderError, TypeError, ValueError):
        # Invalid diagnostic fields must not replace the original failure.
        raise error
    raise ModelProviderError(error.code, str(error), status_code=error.status_code,
        process_returncode=error.process_returncode, response_observation=observation) from error


def _validate_response_json(normalized: Mapping[str, Any], request: ModelRequest) -> None:
    if not request.require_json_object or normalized["tool_calls"]:
        return
    try:
        _require_json_object(normalized["content"], finish_reason=normalized["finish_reason"])
    except ModelProviderError as error:
        _raise_response_failure(error, request, normalized)


def _require_json_object(content: str, *, finish_reason: str | None = None) -> None:
    try:
        value = loads_bounded_json(
            content.encode("utf-8"), max_bytes=MAX_MODEL_RESPONSE_BYTES
        )
    except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as exc:
        if finish_reason == "length":
            raise ModelProviderError(
                "output_budget_exhausted",
                "The model reached its output token limit before completing the required JSON response.",
            ) from exc
        raise ModelProviderError("invalid_json_output", "model output is not strict JSON") from exc
    if not isinstance(value, Mapping):
        raise ModelProviderError("invalid_json_output", "model output must be a JSON object")


__all__ = [
    "MAX_MODEL_CONTENT_CHARS",
    "MAX_MODEL_MESSAGE_CHARS",
    "MAX_MODEL_MESSAGES",
    "MAX_MODEL_REQUEST_BYTES",
    "MAX_MODEL_RESPONSE_BYTES",
    "MAX_STREAM_RESPONSE_BYTES",
    "MODEL_EXECUTION_SCHEMA_VERSION",
    "CancellationSignal",
    "ModelExecutionCancelled",
    "ModelExecutionResult",
    "ModelMessage",
    "ModelProviderError",
    "ModelProviderCleanupError",
    "ModelRequest",
    "ModelResponseObservation",
    "ModelRoute",
    "ModelStreamEvent",
    "ModelUsage",
    "OpenAICompatibleModelAdapter",
    "antigravity_cross_family_review_permitted",
    "antigravity_model_family",
    "review_identities_conflict",
]
