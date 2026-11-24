"""Layer 6: Sub-Agent Pool — spawn parallel child agents with isolated context.
Uses ThreadPoolExecutor with semaphore gating and per-agent mutex."""
import contextvars
import json
import logging
import os
import re
import threading
import time
import uuid
import weakref
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError, as_completed

from agent.agent_history import compile_parent_context_packet
from shared.agent_timeouts import MAX_HELPER_TURN_SECONDS
from shared.lifecycle import close_each, make_registry

log = logging.getLogger("bridge.agent_pool")


def _publish_pool_peer_event(event_type, payload):
    """Publish one synchronous pool worker lifecycle event for the UI.

    ``spawn_subtask`` workers run inside :class:`AgentPool`, not through the
    long-lived peer primitive.  They therefore used to be invisible in Chat's
    Agents tray even though the parent tool call was visible.  Reuse the same
    bounded peer lifecycle schema so operators see every delegated worker;
    telemetry failure must never affect the worker itself.
    """
    try:
        from shared import schemas
        from shared.event_bus import get_bus

        event_cls = schemas.REGISTRY.get(event_type)
        if event_cls is None:
            return
        get_bus().publish(event_cls(source="agent_pool", **payload))
    except Exception as exc:  # noqa: BLE001 - telemetry is non-critical
        log.debug("pool peer event %s publish failed: %s", event_type, exc)


def _record_pool_selected_route(config, endpoint, fallback_port=0):
    """Record and publish the endpoint a routed pool worker will actually use.

    ``peer_spawned`` is emitted before fleet routing so it can only describe
    the requested route.  Keep the eventual selection on the request-local
    config for the completion receipt, and publish one explicit correction as
    soon as the router has selected the endpoint.
    """
    selected_port = int(
        getattr(endpoint, "port", 0) or fallback_port or 0
    )
    selected_engine = str(getattr(endpoint, "engine", "") or "")
    selected_name = str(getattr(endpoint, "model_name", "") or "")
    config["_selected_model_port"] = selected_port
    config["_selected_model_engine"] = selected_engine
    config["_selected_model_name"] = selected_name

    peer_id = str(config.get("_pool_peer_id") or "").strip()
    route_signature = (selected_port, selected_engine, selected_name)
    if not peer_id or config.get("_published_route_signature") == route_signature:
        return
    config["_published_route_signature"] = route_signature
    _publish_pool_peer_event("peer_routed", {
        "peer_id": peer_id,
        "role": str(config.get("_pool_peer_role") or "sub-agent"),
        "profile": str(config.get("profile_name") or "default"),
        "model_port": selected_port,
        "model_engine": selected_engine,
        "model_name": selected_name,
    })

# Tier 6a (T6a-1): module-level registry of live AgentPool instances so
# ``close_all_pools`` can drain every active pool at bridge shutdown
# BEFORE ``kill_all_services`` fires. Previously each pool registered
# ``atexit.register(lambda: self.shutdown(wait=False))`` which pinned
# the ThreadPoolExecutor + its workers until interpreter exit and did
# not coordinate with the bridge shutdown ordering.
_LIVE_POOLS, _register_pool, _pool_snapshot = make_registry()


def close_all_pools(wait=True):
    """Drain every registered ``AgentPool`` via its ``shutdown(wait=...)``.

    Called from ``bridge._perform_shutdown`` with ``wait=True`` so active
    sub-agent work finishes before the memory store closes. Per-request
    teardown in ``Orchestrator.run_stream`` calls ``self._pool.shutdown
    (wait=False)`` directly — that path has a single known pool and does
    not need the registry.
    """
    pools = _pool_snapshot()
    if not pools:
        return 0
    log.info("CLOSE_ALL_POOLS draining %d pool(s) wait=%s", len(pools), wait)
    return close_each(pools, method="shutdown", wait=wait)


def _finalize_pool_executor(executor):
    """Finalizer for ``AgentPool`` — drains the underlying executor on
    GC without holding a strong reference to the pool instance.

    Previously ``AgentPool.__init__`` registered an ``atexit`` lambda
    that captured ``self`` in its closure, pinning every pool that had
    ever been created (and their workers) until process exit. Using
    ``weakref.finalize`` detaches the cleanup from the instance so
    short-lived orchestrator pools are reclaimable between requests.
    """
    try:
        executor.shutdown(wait=False, cancel_futures=True)
    except (AttributeError, RuntimeError):
        pass

# Phase 7.2 / 8.1: per-future timeout for sub-agent execution. Previously
# the spawn_parallel path blocked in input order on
# fut.result(timeout=600), so a slow future would stall faster ones from
# being harvested and the caller's heartbeat tick. We now use
# as_completed() to harvest in finish order and fall back to input order
# at return. Helpers must yield within the interactive helper ceiling; env
# overrides may shorten that ceiling but cannot extend it:
# TQ_SUBAGENT_RESULT_TIMEOUT.
_SUBAGENT_RESULT_TIMEOUT = int(
    os.environ.get(
        "TQ_SUBAGENT_RESULT_TIMEOUT", str(MAX_HELPER_TURN_SECONDS)
    ))
_SUBAGENT_PARENT_CONTEXT_CHARS = int(
    os.environ.get("TQ_SUBAGENT_PARENT_CONTEXT_CHARS", "6000"))


def _result_timeout(timeout_s=None):
    if timeout_s is None:
        return max(1, min(MAX_HELPER_TURN_SECONDS,
                          _SUBAGENT_RESULT_TIMEOUT))
    try:
        return max(1, min(MAX_HELPER_TURN_SECONDS, int(timeout_s)))
    except (TypeError, ValueError):
        return max(1, min(MAX_HELPER_TURN_SECONDS,
                          _SUBAGENT_RESULT_TIMEOUT))

_TOOL_RESULT_FAILURE_PATTERNS = (
    re.compile(r"(?i)^\s*file not found\b"),
    re.compile(r"(?i)^\s*blocked\b"),
    re.compile(r"(?i)^\s*error\b"),
    re.compile(r"(?i)\bmissing required argument\b"),
    re.compile(r"(?i)\bunknown tool\b"),
    re.compile(r"(?i)\bpermission denied\b"),
    re.compile(r"(?i)\boutside the allowed directories\b"),
)
_NON_STORABLE_SUCCESS_ANSWER_RE = re.compile(
    r"(?i)\b("
    r"maximum\s+number\s+of\s+steps|"
    r"(?:reached|hit|exceeded|exhausted)\b.{0,40}max[_ -]?steps?|"
    r"step\s+budget|"
    r"budget_exceeded|"
    r"no_final_answer|"
    r"blocked by policy|"
    r"outside the allowed directories|"
    r"outside this task's expected artifact paths|"
    r"outside this request's allowed artifact paths|"
    r"last tool call failed|"
    r"permission denied|"
    r"file not found|"
    r"directory not found|"
    r"no\b.{0,80}\btools?\b.{0,40}\b(?:available|exposed|provided|accessible)|"
    r"i\s+(?:cannot|can't|am\s+unable\s+to)\b"
    r")\b"
)
_HITLESS_SHELL_FAILURE_RE = re.compile(
    r"(?is)^last tool call failed:\s*(shell_exec):.*?"
    r"(?:requires confirmation but HITL is disabled|"
    r"command classified as destructive|blocked by policy)"
)


def _tool_result_failure_reason(result):
    """Return a short reason for string-shaped tool failures.

    Some built-in filesystem tools historically return human-readable
    failures (for example ``File not found: ...``) while still flowing through
    ``ToolResultEvent(error=False)``. Sub-agent pooling needs to treat those
    as unrecovered failures when they are the last tool result before a final
    answer.
    """
    if not result:
        return ""
    text = str(result)
    stripped = text.strip()
    if stripped.startswith("{") and '"error"' in stripped[:200]:
        try:
            payload = json.loads(stripped)
            err = payload.get("error")
            if err:
                return str(err)[:240]
        except (TypeError, ValueError, json.JSONDecodeError):
            pass
    for pattern in _TOOL_RESULT_FAILURE_PATTERNS:
        match = pattern.search(text)
        if match:
            return text[match.start():].splitlines()[0].strip()[:240]
    return ""


def _answer_is_storable_success(answer):
    text = str(answer or "").strip()
    if len(text) <= 50:
        return False
    return not _NON_STORABLE_SUCCESS_ANSWER_RE.search(text)


def _pool_memory_contract(config):
    """Resolve persistence scope and learning gate for post-spawn writes."""
    config = config or {}
    profile = config.get("profile") or config.get("task_profile")
    if profile is None and config.get("profile_name"):
        try:
            from agent.agent_profile import get_registry
            profile = get_registry().get(config["profile_name"])
        except (ImportError, KeyError, RuntimeError, TypeError, ValueError):
            profile = None
    if profile is not None:
        try:
            from agent.agent_profile import memory_scope_for_profile
            memory_scope = memory_scope_for_profile(profile)
        except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
            memory_scope = str(
                getattr(profile, "memory_scope", None) or "default")
    else:
        memory_scope = str(config.get("memory_scope") or "default")
    learning_enabled = (
        bool(config["learning_enabled"])
        if "learning_enabled" in config
        else bool(getattr(getattr(profile, "middleware", None),
                          "learning", True))
    )
    return memory_scope, learning_enabled


class OrchestratorRecursionError(RuntimeError):
    """Raised when a sub-agent would exceed the orchestrator nesting cap.

    Phase 7.2: prevents pathological recursion where a spawned sub-agent
    calls spawn_subtask itself, creating an unbounded tree of agents
    that each consume a pool slot. The cap is process-wide via env
    (``TQ_ORCHESTRATOR_MAX_DEPTH``, default 3) and applies per call
    chain tracked by a ``contextvars.ContextVar`` — the depth increments
    when spawn() is entered and resets when it returns, so each
    orchestrator request tracks its own chain.
    """


_nesting_depth: contextvars.ContextVar = contextvars.ContextVar(
    "agent_pool_nesting_depth", default=0
)
_MAX_NESTING_DEPTH = int(os.environ.get("TQ_ORCHESTRATOR_MAX_DEPTH", "3"))

# Default tool categories for sub-agents (everything except orchestrator tools)
SUB_AGENT_CATEGORIES = ["general", "system", "filesystem", "memory", "model", "web", "fleet", "agent_tool"]

_SHELL_SIDE_EFFECT_TOOLS = {"shell_exec", "Bash", "sandbox_run", "worktree_shell"}
_EXACT_WRITE_TOOL_FILTER_FLOOR = [
    "read_file",
    "list_directory",
    "grep_files",
    "write_file",
    "write_files",
    "edit_file",
]
_REVIEW_TOOL_FILTER_FLOOR = [
    "read_file",
    "list_directory",
    "grep_files",
    "search_files",
]
_TEST_TOOL_FILTER_FLOOR = [
    # Shell backends are interchangeable.  Keep one canonical execution
    # interface visible instead of treating every backend as mandatory.
    "shell_exec",
    "read_file",
    "list_directory",
    "grep_files",
    "file_hash",
]


def _text_requests_test_execution(text):
    text = str(text or "")
    return bool(
        re.search(
            r"(?i)\b(run|execute)\s+(?:the\s+)?(?:requested\s+)?"
            r"(?:tests?|pytest|unit\s+tests?)\b",
            text,
        )
        or re.search(
            r"(?i)\bverify(?:ing)?\s+(?:that\s+)?(?:the\s+)?"
            r"(?:tests?|pytest|unit\s+tests?)\s+(?:pass|passes|succeed|succeeds)\b",
            text,
        )
        or re.search(r"(?i)\btests?\s+(?:pass|passes|passed|passing)\b", text)
        or re.search(
            r"(?i)\bpython\s+(?:-m\s+)?"
            r"(?:pytest|unittest|test_[\w.-]+\.py|.*test.*\.py)\b",
            text,
        )
    )


def _config_is_review(config):
    config = config or {}
    task_type = str(config.get("task_type", "") or "").strip().lower()
    if task_type in {"test", "tests", "testing"}:
        return False
    fields = [
        config.get("profile_name", ""),
        config.get("title", ""),
    ]
    text = " ".join(str(v) for v in fields if v)
    if _text_requests_test_execution(text):
        return False
    return bool(re.search(r"(?i)\b(review|reviewer|verify|verification|audit)\b", text))


def _config_is_test(config):
    config = config or {}
    task_type = str(config.get("task_type", "") or "").strip().lower()
    if task_type in {"test", "tests", "testing"}:
        return True
    if task_type in {
        "implement",
        "create",
        "write",
        "edit",
        "modify",
        "update",
        "repair",
        "fix",
    }:
        return False
    if config.get("expected_write_paths") or config.get("allowed_write_paths"):
        return False
    fields = [
        config.get("profile_name", ""),
        config.get("title", ""),
    ]
    text = " ".join(str(v) for v in fields if v)
    return _text_requests_test_execution(text)


def _canonical_write_scope_path(path):
    text = str(path or "").strip()
    if not text:
        return ""
    try:
        from tools.builtin import _validate_agent_path
        validated = _validate_agent_path(text)
        if validated:
            text = str(validated)
    except (ImportError, AttributeError, TypeError, ValueError, OSError,
            RuntimeError):
        pass
    try:
        return os.path.realpath(text)
    except (TypeError, ValueError, OSError):
        return text


def _force_write_paths_for_scope(config):
    config = config or {}
    forced = tuple(
        str(path)
        for path in (config.get("force_expected_write_paths") or ())
        if str(path or "").strip()
    )
    if not forced:
        return ()
    scoped_paths = tuple(
        str(path)
        for key in ("expected_write_paths", "allowed_write_paths")
        for path in (config.get(key) or ())
        if str(path or "").strip()
    )
    if not scoped_paths:
        return forced
    scoped = {
        canonical for canonical in (
            _canonical_write_scope_path(path) for path in scoped_paths
        )
        if canonical
    }
    if not scoped:
        return forced
    filtered = tuple(
        path for path in forced
        if _canonical_write_scope_path(path) in scoped
    )
    if len(filtered) != len(forced):
        log.warning(
            "POOL ignored %d forced write path(s) outside current scope",
            len(forced) - len(filtered),
        )
    return filtered


_TOOL_CATEGORY_ALIASES = {
    "app": "apps",
    "app_mesh": "apps",
    "application": "apps",
    "applications": "apps",
    "audio": "apps",
    "comfy": "apps",
    "comfyui": "apps",
    "creator": "apps",
    "creator_suite": "apps",
    "image": "apps",
    "media": "apps",
    "mediabuddy": "apps",
    "omni": "apps",
    "speech": "apps",
    "tts": "apps",
    "video": "apps",
    "video_editor": "apps",
}


def _tool_categories_for_sub_agent(config, resolved_profile=None, registry=None):
    """Return the child tool categories, tightened for exact file writers."""
    config = config or {}
    if "tool_categories" in config:
        requested = list(config.get("tool_categories") or [])
        # Preserve an intentional explicit zero-category contract.  Plan
        # construction omits empty model-authored arrays, while direct callers
        # can still request an isolated child explicitly.
        if not requested:
            return []
        base = []
        for raw in requested:
            value = str(raw or "").strip()
            if not value:
                continue
            canonical = _TOOL_CATEGORY_ALIASES.get(value.lower(), value)
            if canonical not in base:
                base.append(canonical)
        if registry is not None:
            available = {
                str(item.get("category") or "")
                for item in registry.list_tools()
                if item.get("category")
            }
            unknown = [category for category in base if category not in available]
            if unknown:
                fallback = list(
                    getattr(resolved_profile, "tool_categories", None)
                    or SUB_AGENT_CATEGORIES
                )
                log.warning(
                    "POOL ignored unknown model-authored tool categories %s; "
                    "using profile categories %s",
                    unknown,
                    fallback,
                )
                base = fallback
    else:
        base = (
            getattr(resolved_profile, "tool_categories", None)
            or SUB_AGENT_CATEGORIES
        )
    if not (config.get("expected_write_paths") or config.get("allowed_write_paths")):
        return base
    if _config_is_test(config):
        scoped = [cat for cat in list(base) if cat in {"filesystem", "system"}]
        return scoped or ["filesystem", "system"]
    scoped = [cat for cat in list(base) if cat == "filesystem"]
    return scoped or ["filesystem"]


def _tool_filter_floor_for_sub_agent(config, resolved_profile=None):
    """Return a per-child filter floor, excluding shell tools for scoped writes."""
    config = config or {}
    if "tool_filter_floor" in config:
        floor = config.get("tool_filter_floor")
    else:
        floor = getattr(resolved_profile, "tool_filter_floor", None)
    required_tools = [
        str(value or "").strip()
        for value in config.get("required_tools") or []
        if str(value or "").strip()
    ]

    def with_required(value):
        if value is None and not required_tools:
            return None
        merged = list(value or [])
        for tool_name in required_tools:
            if tool_name not in merged:
                merged.append(tool_name)
        return merged

    if _config_is_test(config):
        if floor is None:
            base_floor = list(_TEST_TOOL_FILTER_FLOOR)
            if config.get("expected_write_paths") or config.get("allowed_write_paths"):
                base_floor.extend(["write_file", "write_files", "edit_file"])
            return with_required(base_floor)
        return with_required(list(floor))
    if not (config.get("expected_write_paths") or config.get("allowed_write_paths")):
        if _config_is_review(config):
            if floor is None:
                return with_required(list(_REVIEW_TOOL_FILTER_FLOOR))
            return with_required([
                name for name in list(floor)
                if name not in _SHELL_SIDE_EFFECT_TOOLS
            ])
        return with_required(floor)
    if floor is None:
        return with_required(list(_EXACT_WRITE_TOOL_FILTER_FLOOR))
    scoped_floor = [
        name for name in list(floor)
        if name not in _SHELL_SIDE_EFFECT_TOOLS
    ]
    expected_paths = [
        str(path).strip()
        for path in (
            config.get("expected_write_paths")
            or config.get("allowed_write_paths")
            or ()
        )
        if str(path or "").strip()
    ]
    # An explicit profile/config floor is authoritative.  In particular, do
    # not manufacture the batch writer merely because a task owns multiple
    # paths: a focused repair profile may deliberately expose only the
    # smaller write/edit schemas.  Generic scoped writers already receive
    # ``_EXACT_WRITE_TOOL_FILTER_FLOOR`` above, including ``write_files``.
    return with_required(scoped_floor)


_TOOL_PERMISSION_ALIASES = {
    "Bash": ("Bash", "shell_exec"),
    "Read": ("Read", "read_file"),
    "Write": ("Write", "write_file"),
    "Edit": ("Edit", "edit_file"),
}


def _permission_allows_required_tool(evaluator, tool_name):
    """Return True when a profile permission evaluator can use a floor tool.

    ``tool_filter_floor`` is the parent's contract with a child agent: these
    tools must be visible and usable. Treat ASK like not allowed because pool
    children do not have a reliable HITL path.
    """
    if evaluator is None:
        return True
    try:
        from agent.agent_permissions import Decision
    except (ImportError, RuntimeError):  # pragma: no cover - core import edge
        return True
    aliases = _TOOL_PERMISSION_ALIASES.get(
        str(tool_name or ""), (str(tool_name or ""),)
    )
    for alias in aliases:
        if not alias:
            continue
        try:
            if evaluator.evaluate(alias, {}) == Decision.ALLOW:
                return True
        except (AttributeError, TypeError, ValueError):
            continue
        could_allow = getattr(evaluator, "could_allow", None)
        if callable(could_allow):
            try:
                if could_allow(alias):
                    return True
            except (AttributeError, TypeError, ValueError):
                continue
    return False


def _missing_required_tools_for_profile(evaluator, required_tools):
    missing = []
    seen = set()
    for raw in required_tools or []:
        name = str(raw or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if not _permission_allows_required_tool(evaluator, name):
            missing.append(name)
    return missing


class SubAgentResult:
    """Immutable result from a sub-agent run."""
    __slots__ = (
        "name", "answer", "steps_used", "error", "elapsed", "tool_names",
        "usage", "runtime_metrics",
    )

    def __init__(self, name, answer=None, steps_used=0, error=None, elapsed=0.0,
                 tool_names=None, usage=None, runtime_metrics=None):
        self.name = name
        self.answer = answer
        self.steps_used = steps_used
        self.error = error
        self.elapsed = elapsed
        self.tool_names = list(tool_names or [])
        self.usage = dict(usage or {})
        self.runtime_metrics = dict(runtime_metrics or {})

    def to_dict(self):
        return {
            "name": self.name, "answer": self.answer,
            "steps_used": self.steps_used, "error": self.error,
            "elapsed": round(self.elapsed, 2),
            "tool_names": list(self.tool_names),
            "usage": dict(self.usage),
            "runtime_metrics": dict(self.runtime_metrics),
        }


def _agent_runtime_metrics(agent):
    """Return bounded request/context telemetry for one completed pool leaf."""
    visibility = getattr(agent, "_last_tool_visibility", None)
    visibility = dict(visibility) if isinstance(visibility, dict) else {}
    try:
        context_window = int(
            getattr(agent, "_context_limit", 0)
            or getattr(agent, "context_window", 0)
            or 0
        )
    except (TypeError, ValueError):
        context_window = 0
    try:
        last_prompt_tokens = int(
            getattr(agent, "_last_real_tokens", 0) or 0
        )
    except (TypeError, ValueError):
        last_prompt_tokens = 0
    try:
        output_cap = int(getattr(agent, "response_max_tokens", 0) or 0)
    except (TypeError, ValueError):
        output_cap = 0
    try:
        peak_prompt_tokens = max(
            last_prompt_tokens,
            int(getattr(agent, "_peak_prompt_tokens", 0) or 0),
        )
    except (TypeError, ValueError):
        peak_prompt_tokens = last_prompt_tokens
    try:
        compact_fraction = float(
            getattr(agent, "context_compact_fraction", 0.80) or 0.80
        )
    except (TypeError, ValueError):
        compact_fraction = 0.80
    compact_fraction = max(0.50, min(0.95, compact_fraction))
    usable_context = int(context_window * compact_fraction)
    return {
        "context_window": max(0, context_window),
        "last_prompt_tokens": max(0, last_prompt_tokens),
        "peak_prompt_tokens": max(0, peak_prompt_tokens),
        "remaining_context_tokens": max(
            0, context_window - last_prompt_tokens
        ),
        "remaining_usable_context_tokens": max(
            0, usable_context - last_prompt_tokens
        ),
        "context_utilization_percent": round(
            (100.0 * peak_prompt_tokens / context_window)
            if context_window else 0.0,
            2,
        ),
        "context_management_count": max(
            0, int(getattr(agent, "_context_management_count", 0) or 0)
        ),
        "cached_prompt_tokens": max(
            0, int(getattr(agent, "_cached_prompt_tokens", 0) or 0)
        ),
        "model_request_count": max(
            0, int(getattr(agent, "_model_request_count", 0) or 0)
        ),
        "provider_usage_semantics": (
            "native_turn_cumulative"
            if int(getattr(agent, "_aggregate_usage_reports", 0) or 0) > 0
            else "per_model_request"
        ),
        "aggregate_usage_reports": max(
            0, int(getattr(agent, "_aggregate_usage_reports", 0) or 0)
        ),
        "tool_result_chars": max(
            0, int(getattr(agent, "_tool_result_chars", 0) or 0)
        ),
        "tool_result_tokens_estimated": max(
            0, int(getattr(
                agent, "_tool_result_tokens_estimated", 0
            ) or 0)
        ),
        "tool_observations": list(
            getattr(agent, "_tool_observations", []) or []
        )[:8],
        "artifacts": list(
            getattr(agent, "_tool_artifacts", []) or []
        )[:32],
        "artifact_records": list(
            getattr(agent, "_tool_artifact_records", []) or []
        )[:32],
        "rejected_tool_call_count": max(
            0, int(getattr(agent, "_rejected_tool_call_count", 0) or 0)
        ),
        "rejected_tool_calls": list(
            getattr(agent, "_rejected_tool_calls", []) or []
        )[:32],
        "tool_error_count": max(
            0, int(getattr(agent, "_tool_error_count", 0) or 0)
        ),
        "response_max_tokens": max(0, output_cap),
        "local_tool_reasoning_policy": str(
            getattr(agent, "_local_tool_reasoning_policy", "not_applicable")
            or "not_applicable"
        ),
        "final_response_reserved": bool(
            getattr(agent, "reserve_final_response", False)
        ),
        "tool_visibility": visibility,
    }


def _merge_retry_runtime_metrics(initial, retry):
    """Preserve observed work when a bounded routing retry writes the receipt."""
    first = dict(initial or {})
    second = dict(retry or {})
    merged = dict(second)
    for key in (
        "tool_result_chars",
        "tool_result_tokens_estimated",
        "rejected_tool_call_count",
        "tool_error_count",
        "context_management_count",
        "cached_prompt_tokens",
        "model_request_count",
    ):
        merged[key] = max(0, int(first.get(key) or 0)) + max(
            0, int(second.get(key) or 0)
        )
    merged["peak_prompt_tokens"] = max(
        int(first.get("peak_prompt_tokens") or 0),
        int(second.get("peak_prompt_tokens") or 0),
    )
    aggregate_usage_reports = max(
        0, int(first.get("aggregate_usage_reports") or 0)
    ) + max(0, int(second.get("aggregate_usage_reports") or 0))
    merged["aggregate_usage_reports"] = aggregate_usage_reports
    merged["provider_usage_semantics"] = (
        "native_turn_cumulative"
        if aggregate_usage_reports else "per_model_request"
    )
    merged["tool_observations"] = (
        list(first.get("tool_observations") or [])
        + list(second.get("tool_observations") or [])
    )[:8]
    merged["artifacts"] = list(dict.fromkeys(
        list(first.get("artifacts") or [])
        + list(second.get("artifacts") or [])
    ))[:32]
    artifact_records = {}
    for item in (
        list(first.get("artifact_records") or [])
        + list(second.get("artifact_records") or [])
    ):
        if isinstance(item, dict) and str(item.get("path") or ""):
            artifact_records[str(item["path"])] = dict(item)
    merged["artifact_records"] = list(artifact_records.values())[-32:]
    merged["rejected_tool_calls"] = (
        list(first.get("rejected_tool_calls") or [])
        + list(second.get("rejected_tool_calls") or [])
    )[:32]
    first_visibility = first.get("tool_visibility")
    if isinstance(first_visibility, dict) and first_visibility.get("selected_count"):
        merged["tool_visibility"] = dict(first_visibility)
        merged["post_retry_tool_visibility"] = dict(
            second.get("tool_visibility") or {}
        )
    return merged


class IterationBudget:
    """Thread-safe shared step counter across parent + all children."""
    __slots__ = ("_limit", "_used", "_lock")

    def __init__(self, limit):
        self._limit = limit
        self._used = 0
        self._lock = threading.Lock()

    def try_use(self, n=1):
        """Atomically try to consume n steps. Returns False if would exceed limit."""
        with self._lock:
            if self._used + n > self._limit:
                return False
            self._used += n
            return True

    @property
    def used(self):
        with self._lock:
            return self._used

    @property
    def remaining(self):
        with self._lock:
            return max(0, self._limit - self._used)


class AgentPool:
    """Manages concurrent sub-agent execution with resource limits."""

    _MAX_RESULTS = 200

    def __init__(self, max_concurrent=3, budget=None, memory_store=None,
                 middleware=None, knowledge_injection=True,
                 knowledge_injection_top_k=5,
                 knowledge_min_confidence=0.3,
                 learning_enabled=True):
        """
        Args:
            max_concurrent: max parallel sub-agents
            budget: optional shared IterationBudget
            memory_store: reference to agent_memory.store (lazy import if None)
            middleware: optional MiddlewareStack for hook interception
            learning_enabled: parent/global learning kill switch
        """
        self.max_concurrent = max_concurrent
        self.budget = budget
        self._memory_store = memory_store
        self.middleware = middleware
        self.knowledge_injection = bool(knowledge_injection)
        self.knowledge_injection_top_k = knowledge_injection_top_k
        self.knowledge_min_confidence = knowledge_min_confidence
        self.learning_enabled = bool(learning_enabled)
        self.router = None  # set by Orchestrator if fleet is active
        self._semaphore = threading.Semaphore(max_concurrent)
        self._agent_locks = {}  # name -> Lock (per-agent mutex)
        self._lock = threading.Lock()  # protects _agent_locks and _results
        self._results = {}
        self._active_agents = {}
        # Set by the owning Orchestrator for each request.  Pool children are
        # deliberately fresh agents, but they still need a small, relevant
        # capsule of the parent conversation to resolve pronouns, constraints,
        # and prior decisions correctly.
        self.parent_history_messages = []
        self.parent_current_request = ""
        self._executor = ThreadPoolExecutor(
            max_workers=max_concurrent, thread_name_prefix="subagent"
        )
        # Phase 10.7 / Tier 6a (T6a-1): idempotent shutdown. Orchestrator
        # teardown may also call shutdown() directly; the _shutdown_called
        # flag prevents a second .shutdown() from waiting on already-drained
        # workers. Replaced the previous ``atexit.register(lambda: self.
        # shutdown(wait=False))`` pattern — the lambda held a strong ref
        # to self, pinning every pool (and its workers) until interpreter
        # exit. ``weakref.finalize`` + the module-level registry give the
        # same at-exit safety without the per-instance pin.
        self._shutdown_called = False
        self._cancel_requested = False
        _register_pool(self)
        self._finalizer = weakref.finalize(
            self, _finalize_pool_executor, self._executor)

    def _get_agent_lock(self, name):
        """Get or create a per-agent mutex.

        Phase 7.2: uses ``threading.RLock`` so a sub-agent that
        recursively invokes ``spawn()`` for the SAME name from within
        its own tool call path doesn't self-deadlock. The recursion
        cap in ``_nesting_depth`` is the real guard against runaway
        trees; RLock just ensures the lock isn't the thing that
        crashes first."""
        with self._lock:
            if name not in self._agent_locks:
                self._agent_locks[name] = threading.RLock()
            return self._agent_locks[name]

    def _get_memory_store(self):
        """Lazy-load memory store."""
        if self._memory_store is None:
            try:
                from agent.agent_memory import store
                self._memory_store = store
            except ImportError as e:
                log.warning("Memory store initialization failed: %s", e)
        return self._memory_store

    def spawn(self, name, task, config=None):
        """Run a sub-agent synchronously. Returns SubAgentResult.
        Acquires per-agent mutex + global semaphore.

        Lock ordering: per-agent lock FIRST (deterministic by name), THEN global semaphore.
        This prevents deadlock because per-agent locks never contend with each other
        (each name gets its own lock), and the semaphore is always acquired second.

        Phase 7.2: enforces ``_MAX_NESTING_DEPTH`` via the
        ``_nesting_depth`` contextvar. The depth increments on entry
        and resets on exit, so the cap applies per orchestrator call
        chain — it protects against runaway recursion where a spawned
        sub-agent calls spawn_subtask on the same (or different) name
        and triggers an unbounded tree.
        """
        config = config or {}
        current_depth = _nesting_depth.get()
        if current_depth >= _MAX_NESTING_DEPTH:
            raise OrchestratorRecursionError(
                f"sub-agent nesting depth {current_depth + 1} exceeds "
                f"TQ_ORCHESTRATOR_MAX_DEPTH={_MAX_NESTING_DEPTH} "
                f"(attempted name={name!r})"
            )
        depth_token = _nesting_depth.set(current_depth + 1)
        agent_lock = self._get_agent_lock(name)
        t0 = time.perf_counter()
        pool_peer_id = f"pool-{uuid.uuid4().hex}"
        try:
            from agent.agent_context import get_session_id
            pool_session_id = str(get_session_id() or "")
        except (ImportError, RuntimeError):
            pool_session_id = ""
        pool_profile = str(config.get("profile_name") or "default")
        pool_port = int(config.get("port") or 0)
        route_pending = bool(
            config.get("route_model") and not config.get("port_explicit")
        )
        publish_peer_events = not bool(
            config.get("suppress_pool_peer_events")
        )
        config["_pool_peer_id"] = pool_peer_id
        config["_pool_peer_role"] = str(name or "sub-agent")

        if publish_peer_events:
            _publish_pool_peer_event("peer_spawned", {
                "peer_id": pool_peer_id,
                "role": str(name or "sub-agent"),
                "profile": pool_profile,
                "session_id": pool_session_id,
                "model_port": 0 if route_pending else pool_port,
                "requested_model_port": pool_port,
                "assignment_summary": str(task or "")[:240],
            })
            _publish_pool_peer_event("peer_step", {
                "peer_id": pool_peer_id,
                "step_index": 0,
                "kind": "assignment",
                "summary": str(task or "").strip().replace("\n", " ")[:240],
            })

        log.info("Pool spawn: %s (port=%s, max_steps=%s, depth=%d)",
                 name, config.get("port", 8080), config.get("max_steps", 10),
                 current_depth + 1)

        # Per-agent lock first (prevents same agent from running twice),
        # then semaphore (global concurrency cap)
        agent_lock.acquire()
        try:
            self._semaphore.acquire()
            try:
                result = self._run_agent(name, task, config)
                # Permission rules for shell_exec are argument-sensitive: a
                # test/review profile may allow pytest or rg but reject an
                # arbitrary Python snippet. OpenAI tool schemas cannot encode
                # that command-level allowlist. If a background worker (which
                # intentionally has no HITL prompt) selects a command that
                # needs confirmation, retry once with shell_exec removed from
                # its visible schema so it can use read_file/file_hash/etc.
                # This is a routing recovery, never an automatic permission
                # grant, and is bounded to one retry.
                hitless_match = _HITLESS_SHELL_FAILURE_RE.search(
                    str(result.error or "")
                )
                exact_verifier_hard_reject = (
                    str(config.get("profile_name") or "").strip().lower()
                    == "verification-runner"
                    and "command classified as destructive"
                    in str(result.error or "").lower()
                )
                if (
                    hitless_match
                    and not config.get("_hitless_tool_retry")
                    # Exact verification is deliberately one immutable
                    # command. Hiding shell_exec and substituting file reads
                    # cannot produce equivalent evidence, and previously
                    # doubled provider work after a hard classifier reject.
                    # Implementation workers retain the bounded recovery
                    # because they can replace shell writes with file tools.
                    and not exact_verifier_hard_reject
                ):
                    blocked_tool = hitless_match.group(1)
                    retry_config = dict(config)
                    runtime_disallowed = {
                        str(tool or "").strip()
                        for tool in retry_config.get(
                            "runtime_disallowed_tools", []
                        )
                        if str(tool or "").strip()
                    }
                    runtime_disallowed.add(blocked_tool)
                    retry_config["runtime_disallowed_tools"] = sorted(
                        runtime_disallowed
                    )
                    retry_config["_hitless_tool_retry"] = True
                    retry_task = (
                        f"{task}\n\n"
                        f"Routing recovery: `{blocked_tool}` is unavailable "
                        "because this background worker has no interactive "
                        "confirmation channel. Do not call it. Use the "
                        "visible non-interactive filesystem tools such as "
                        "read_file, file_hash, grep_files, list_directory, "
                        "write_file, write_files, or edit_file "
                        "to complete the same assignment."
                    )
                    log.warning(
                        "Pool retrying %s without HITL-blocked tool=%s",
                        name,
                        blocked_tool,
                    )
                    retry_result = self._run_agent(
                        name, retry_task, retry_config
                    )
                    retry_result.steps_used += result.steps_used
                    retry_result.tool_names = (
                        list(result.tool_names)
                        + list(retry_result.tool_names)
                    )
                    retry_result.usage = {
                        key: int(result.usage.get(key, 0) or 0)
                        + int(retry_result.usage.get(key, 0) or 0)
                        for key in set(result.usage) | set(retry_result.usage)
                    }
                    retry_result.runtime_metrics = _merge_retry_runtime_metrics(
                        result.runtime_metrics,
                        retry_result.runtime_metrics,
                    )
                    result = retry_result
            finally:
                self._semaphore.release()
        finally:
            agent_lock.release()
            _nesting_depth.reset(depth_token)

        result.elapsed = time.perf_counter() - t0
        with self._lock:
            self._results[name] = result
            # Trim oldest entries to prevent unbounded growth
            while len(self._results) > self._MAX_RESULTS:
                oldest = next(iter(self._results))
                del self._results[oldest]
                self._agent_locks.pop(oldest, None)
        log.info("Pool done: %s [%.1fs] steps=%d error=%s answer=%s",
                 name, result.elapsed, result.steps_used,
                 result.error, (result.answer or "")[:100])

        final_summary = str(result.error or result.answer or "completed")
        if publish_peer_events:
            _publish_pool_peer_event("peer_step", {
                "peer_id": pool_peer_id,
                "step_index": max(1, int(result.steps_used or 0)),
                "kind": "error" if result.error else "final",
                "summary": final_summary.strip().replace("\n", " ")[:300],
            })
            _publish_pool_peer_event("peer_done", {
                "peer_id": pool_peer_id,
                "outcome": "error" if result.error else "success",
                "elapsed_ms": result.elapsed * 1000.0,
                "role": str(name or "sub-agent"),
                "model_port": int(
                    config.get("_selected_model_port") or pool_port or 0
                ),
                "model_engine": str(
                    config.get("_selected_model_engine") or ""
                ),
                "model_name": str(config.get("_selected_model_name") or ""),
            })

        # Post-spawn learning: store only genuinely useful outcomes.
        # Previously this stored every result (success AND failure) at low
        # confidence, polluting the knowledge base and feeding the confidence
        # decay time bomb. Now: only store successes with meaningful answers.
        # Failures are already captured as episodes — no need to duplicate them
        # as low-confidence knowledge entries.
        try:
            scoped_write = bool(
                config.get("expected_write_paths")
                or config.get("allowed_write_paths")
                or config.get("force_expected_write_paths")
            )
            learning_enabled = bool(self.learning_enabled)
            memory_scope = "default"
            if learning_enabled:
                memory_scope, profile_learning_enabled = (
                    _pool_memory_contract(config)
                )
                learning_enabled = bool(profile_learning_enabled)
            if (
                learning_enabled
                and not scoped_write
                and not result.error
                and _answer_is_storable_success(result.answer)
            ):
                # Memory initialization can involve opening and reconciling a
                # durable SQLite store. Hosted managed helpers deliberately
                # disable learning; do not pay that cost after their visible
                # peer_done event or hold the parent delegation call open.
                mem = self._get_memory_store()
                if mem:
                    mem.knowledge_add(
                        f"Task '{task[:100]}' succeeded. Approach: {result.answer[:300]}",
                        category="pattern", source_agent=name, confidence=0.6,
                        profile_name=memory_scope,
                    )
                    log.info(
                        "Pool sub-agent %s: stored success pattern to knowledge",
                        name,
                    )
        except (AttributeError, KeyError, TypeError, RuntimeError) as e:
            log.debug("Pool post-agent learning failed: %s", e)

        return result

    @staticmethod
    def _invalid_final_answer_reason(task, answer):
        text = str(answer or "").strip()
        if not text:
            return "empty final answer"
        if re.match(r"(?is)^[^\w]*0\s+subtasks?\s+completed\b", text):
            return "final answer reported zero subtasks completed"
        if re.match(r"(?is)^[^\w]*(?:no|zero)\s+tasks?\s+completed\b", text):
            return "final answer reported no tasks completed"
        task_text = str(task or "")
        if (
            re.search(r"(?i)\b(summari[sz]e|inspect|review|extract)\b", task_text)
            and re.match(r"(?is)^[^\w]*(?:done|completed|finished)\.?$", text)
        ):
            return "final answer lacks requested inspection detail"
        return ""

    def _run_agent(self, name, task, config):
        """Create and run a sub-agent. Returns SubAgentResult."""
        from agent.agent_model import ModelClient
        from agent.agent_tools import registry
        from agent.agent_loop import (
            Agent,
            FinalEvent,
            ErrorEvent,
            ToolResultEvent,
        )

        port = config.get("port", 8080)
        # Task-level config may carry a profile object via "profile"/"task_profile"
        # keys, or just a profile_name. Resolve it before constructing the
        # child Agent so pool-created agents inherit the same contract as
        # top-level Chat profiles.
        task_profile = config.get("profile") or config.get("task_profile")
        resolved_profile = task_profile
        if resolved_profile is None:
            profile_name = config.get("profile_name")
            if profile_name:
                try:
                    from agent.agent_profile import (
                        get_registry as _get_profile_registry,
                        ProfileNotFound as _ProfileNotFound,
                    )
                    resolved_profile = _get_profile_registry().get(profile_name)
                except (_ProfileNotFound, ImportError, RuntimeError) as e:
                    log.debug("POOL profile load failed name=%s: %s",
                              profile_name, e)

        profile_name = (
            getattr(resolved_profile, "name", None)
            or config.get("profile_name")
            or "default"
        )
        profile_model = getattr(resolved_profile, "model", None)
        if isinstance(profile_model, int) and not config.get("port_explicit"):
            port = profile_model
            config["port_explicit"] = True
            log.info("Pool sub-agent %s selected profile model port=%s",
                     name, profile_model)
        elif profile_model is not None and not config.get("port_explicit"):
            profile_endpoint = None
            try:
                from agent.agent_router import (
                    fleet as _profile_fleet,
                    resolve_endpoint_reference,
                )
                profile_endpoint = resolve_endpoint_reference(
                    profile_model, _profile_fleet)
                if profile_endpoint is None:
                    for fallback_ref in (
                            getattr(resolved_profile, "fallback_models", None)
                            or []):
                        profile_endpoint = resolve_endpoint_reference(
                            fallback_ref, _profile_fleet)
                        if profile_endpoint is not None:
                            log.warning(
                                "Pool sub-agent %s profile primary=%r "
                                "unavailable; promoted fallback=%r port=%s",
                                name, profile_model, fallback_ref,
                                getattr(profile_endpoint, "port", None),
                            )
                            break
            except (ImportError, AttributeError, KeyError, RuntimeError,
                    OSError, TypeError, ValueError) as e:
                log.debug("POOL named profile model resolution failed: %s", e)
            if profile_endpoint is not None:
                port = int(profile_endpoint.port)
            elif str(profile_model).strip().isdigit():
                port = int(str(profile_model).strip())
            else:
                return SubAgentResult(
                    name, None, 0,
                    f"profile {profile_name!r} model {profile_model!r} is "
                    "not loaded and no declared fallback is runnable",
                    tool_names=[],
                )
            config["port_explicit"] = True
            log.info(
                "Pool sub-agent %s selected profile model=%r port=%s",
                name, profile_model, port,
            )
        profile_required_capabilities = [
            str(cap).strip()
            for cap in (getattr(resolved_profile, "capabilities_required", None) or [])
            if str(cap).strip()
        ]
        requested_capabilities = [
            str(cap).strip()
            for cap in (config.get("required_capabilities") or [])
            if str(cap).strip()
        ]
        # Some capabilities are implemented by TQ around the model transport,
        # rather than by the provider endpoint itself.  The hosted helper
        # runtime uses this only for source-controlled maintained skills and
        # the scoped browser service that it has already resolved and granted.
        # Keep the allowlist deliberately narrow so callers cannot waive
        # model-native requirements such as tool calling, vision, or code.
        tq_supplied_capabilities = {
            str(cap).strip()
            for cap in (config.get("tq_supplied_capabilities") or [])
            if str(cap).strip() in {"skills", "web"}
        }
        if profile_required_capabilities:
            seen_caps = set(requested_capabilities)
            for cap in profile_required_capabilities:
                if cap not in seen_caps:
                    requested_capabilities.append(cap)
                    seen_caps.add(cap)
        endpoint_requested_capabilities = [
            cap for cap in requested_capabilities
            if cap not in tq_supplied_capabilities
        ]
        if not config.get("port_explicit") and not config.get("model_tier"):
            # A pool child is, by definition, worker work. Keep the parent
            # orchestrator on the selected target, but route unpinned children
            # to high-slot worker endpoints when the fleet has them.
            config["model_tier"] = "worker"
            if not requested_capabilities:
                requested_capabilities.append("worker")
        default_prompt = (
            getattr(resolved_profile, "body", None)
            if resolved_profile is not None
            else None
        ) or f"You are sub-agent '{name}'. Complete the assigned task concisely."
        system_prompt = config.get("system_prompt") or default_prompt
        max_steps = config.get(
            "max_steps",
            getattr(resolved_profile, "max_steps", 10)
            if resolved_profile is not None
            else 10,
        )
        # Ordinarily precedence matches bridge_agent._create_agent:
        # profile.tool_format > config tool_format. A trusted internal caller
        # may additionally pin the wire protocol for one already-qualified
        # transport. This is used by short-lived remote hosted helpers so an
        # ``auto`` profile does not rediscover a known OpenAI-compatible
        # protocol on every assignment; it is not exposed as model-authored
        # task data.
        profile_tool_format = (
            getattr(resolved_profile, "tool_format", None)
            if resolved_profile is not None
            else None
        )
        runtime_tool_format = str(
            config.get("_runtime_tool_format_override") or ""
        ).strip().lower()
        if runtime_tool_format not in {"", "auto", "openai", "grammar", "xml", "code"}:
            return SubAgentResult(
                name, None, 0,
                "invalid internal runtime tool-format override",
                tool_names=[],
            )
        tool_format = (
            runtime_tool_format
            or profile_tool_format
            or config.get("tool_format", "openai")
        )
        log.info(
            "POOL sub-agent %s tool_format resolved=%s "
            "(runtime=%s profile=%s config=%s)",
            name, tool_format, runtime_tool_format or None,
            profile_tool_format, config.get("tool_format"),
        )

        permission_evaluator = config.get("permission_evaluator")
        if permission_evaluator is None and resolved_profile is not None:
            try:
                from agent.bridge_agent import _build_permission_evaluator
                permission_evaluator = _build_permission_evaluator(
                    resolved_profile,
                    operator_package_install=bool(
                        config.get("operator_package_install_granted")
                    ),
                )
            except (ImportError, AttributeError, RuntimeError, ValueError) as e:
                log.debug("POOL permission evaluator build failed profile=%s: %s",
                          profile_name, e)

        tool_filter_floor = _tool_filter_floor_for_sub_agent(
            config, resolved_profile)
        missing_required_tools = _missing_required_tools_for_profile(
            permission_evaluator, tool_filter_floor or []
        )
        if missing_required_tools:
            error = (
                f"profile {profile_name!r} cannot use required tool(s): "
                + ", ".join(missing_required_tools)
            )
            log.warning("POOL sub-agent %s blocked before spawn: %s", name, error)
            return SubAgentResult(
                name, None, 0, error, tool_names=[]
            )

        # Build the exact memory view declared by the task profile.  Profile
        # identity and persistent scope are separate contracts.
        if resolved_profile is not None:
            from agent.agent_profile import memory_scope_for_profile
            memory_scope = memory_scope_for_profile(resolved_profile)
            inherit_core_blocks = list(
                getattr(resolved_profile, "inherit_core_blocks", None) or [])
        else:
            memory_scope = str(config.get("memory_scope") or "default")
            inherit_core_blocks = list(
                config.get("inherit_core_blocks") or [])
        memory_blocks = None
        mem = self._get_memory_store()
        if mem:
            try:
                memory_blocks = mem.compile_blocks(
                    profile_name=memory_scope,
                    inherit_core_blocks=inherit_core_blocks,
                )
            except (AttributeError, KeyError, TypeError, RuntimeError) as e:
                log.debug("Memory blocks compilation failed: %s", e)

        # Phase 7.2: propagate the full config subset into the sub-agent.
        # Previously _run_agent built a minimal Agent with only model +
        # registry + system_prompt + max_steps + tool_format + memory +
        # categories + middleware, silently dropping fallback_urls,
        # context_window, temperature, permission_evaluator, and sandbox
        # caps. Sub-agents therefore ran at vanilla Agent defaults no
        # matter how the parent had been configured.
        fallback_urls = config.get("fallback_urls") or []

        # Fleet-aware model selection. Legacy behavior routes only default
        # port 8080. Coding task plans can now set route_model=true with
        # task_type/model_tier/required_capabilities so the pool can choose
        # between a strong long-context endpoint and cheaper high-slot workers.
        should_route_model = (
            not config.get("port_explicit")
            and (
                port == 8080
                or config.get("route_model")
                or bool(profile_required_capabilities)
            )
        )
        if self.router and should_route_model:
            model = self.router.route(
                task[:200],
                required_capabilities=requested_capabilities or None,
                task_type=config.get("task_type") or None,
                model_tier=config.get("model_tier") or None,
            )
            routed_endpoint = getattr(model, "_fleet_endpoint", None)
            if (routed_endpoint is not None
                    and endpoint_requested_capabilities):
                try:
                    from agent.agent_router import (
                        endpoint_capability_error,
                    )
                    capability_error = endpoint_capability_error(
                        routed_endpoint, endpoint_requested_capabilities,
                    )
                except (ImportError, AttributeError, TypeError, ValueError):
                    capability_error = "capability validation unavailable"
                if capability_error:
                    return SubAgentResult(
                        name, None, 0,
                        f"profile {profile_name!r} requires capabilities "
                        f"{requested_capabilities!r}, but routed "
                        f"endpoint {getattr(routed_endpoint, 'port', '?')} "
                        f"is ineligible: {capability_error}",
                        tool_names=[],
                    )
            log.info(
                "Pool sub-agent %s routed to %s task_type=%s model_tier=%s caps=%s",
                name, model.base_url, config.get("task_type", ""),
                config.get("model_tier", ""),
                requested_capabilities,
            )
        else:
            # Look up fleet engine so detect_engine() can skip probing. H1.
            # A managed hosted helper carries the exact selected endpoint in
            # its request-local config. Prefer that immutable object over a
            # second global-registry lookup: health refresh can remove a
            # virtual remote endpoint between selection and pool startup,
            # which previously degraded its URL to raw localhost:<virtual>
            # instead of the authenticated bridge proxy.
            _ep = config.get("endpoint")
            endpoint_engine = None
            endpoint_request_context = 0
            model_base_url = f"http://localhost:{port}"
            try:
                from agent.agent_router import (
                    fleet as _fleet,
                    _endpoint_base_url,
                    endpoint_context_contract as _endpoint_context_contract,
                    endpoint_request_context as _endpoint_request_context,
                )
                if _ep is None:
                    _ep = _fleet.get(port)
                elif int(getattr(_ep, "port", 0) or 0) != int(port):
                    return SubAgentResult(
                        name, None, 0,
                        "explicit endpoint does not match the pinned pool port",
                        tool_names=[],
                    )
                if _ep:
                    endpoint_engine = _ep.engine
                    endpoint_request_context = _endpoint_request_context(_ep)
                    endpoint_sequences = int(
                        _endpoint_context_contract(_ep).get("sequences") or 1
                    )
                else:
                    endpoint_sequences = None
                model_base_url = _endpoint_base_url(
                    _ep or port,
                    endpoint_engine,
                )
            except (ImportError, AttributeError, KeyError, RuntimeError) as e:
                log.debug("POOL fleet engine lookup failed: %s", e)
                endpoint_sequences = None
            model = ModelClient(
                model_base_url,
                engine=endpoint_engine,
                fallback_urls=fallback_urls,
                model_id=getattr(_ep, "model_name", None),
                max_model_len=(endpoint_request_context or None),
                proxy_no_retry=bool(config.get("proxy_no_retry")),
                max_concurrent=endpoint_sequences,
            )
            routed_endpoint = _ep

        _record_pool_selected_route(config, routed_endpoint, port)

        if resolved_profile is not None:
            try:
                from agent.agent_router import (
                    configure_profile_fallbacks,
                    fleet as _profile_fleet,
                )
                configure_profile_fallbacks(
                    model, resolved_profile, _profile_fleet,
                    primary_endpoint=routed_endpoint)
            except (ImportError, AttributeError, KeyError, TypeError,
                    ValueError, RuntimeError) as e:
                log.debug("POOL endpoint runtime/fallback resolution failed %s: %s",
                          profile_name, e)

        agent_kwargs = dict(
            model=model,
            tool_registry=registry,
            system_prompt=system_prompt,
            max_steps=max_steps,
            tool_format=tool_format,
            memory_blocks=memory_blocks,
            tool_categories=_tool_categories_for_sub_agent(
                config, resolved_profile, registry),
            middleware=self.middleware,
            profile_name=profile_name,
            memory_scope=memory_scope,
            learning_enabled=self.learning_enabled and (
                bool(config["learning_enabled"])
                if "learning_enabled" in config
                else bool(getattr(
                    getattr(resolved_profile, "middleware", None),
                    "learning", True))
            ),
            knowledge_injection=config.get(
                "knowledge_injection", self.knowledge_injection),
            knowledge_injection_top_k=config.get(
                "knowledge_injection_top_k",
                self.knowledge_injection_top_k),
            knowledge_min_confidence=config.get(
                "knowledge_min_confidence",
                self.knowledge_min_confidence),
        )
        effective_endpoint = config.get("endpoint") or routed_endpoint
        if effective_endpoint is not None:
            agent_kwargs["endpoint"] = effective_endpoint
        endpoint_without_tq_tools = False
        if effective_endpoint is not None:
            try:
                from agent.agent_router import (
                    endpoint_capability_error,
                    endpoint_effective_capabilities,
                    endpoint_has_capability_metadata,
                )
                from shared.capabilities import is_native_agent_endpoint

                capability_error = endpoint_capability_error(
                    effective_endpoint, endpoint_requested_capabilities,
                )
                if capability_error:
                    return SubAgentResult(
                        name, None, 0,
                        f"endpoint {getattr(effective_endpoint, 'port', '?')} "
                        f"is ineligible for required capabilities "
                        f"{endpoint_requested_capabilities!r}: "
                        f"{capability_error}",
                        tool_names=[],
                    )
                endpoint_without_tq_tools = bool(
                    endpoint_has_capability_metadata(effective_endpoint)
                    and not is_native_agent_endpoint(effective_endpoint)
                    and "tool_calling" not in endpoint_effective_capabilities(
                        effective_endpoint
                    )
                )
            except (ImportError, AttributeError, TypeError, ValueError):
                endpoint_without_tq_tools = False
        if endpoint_without_tq_tools:
            # Capability metadata is the transport contract. A text-only
            # hosted route can still complete a self-contained advisory task,
            # but sending even one schema makes providers such as OpenRouter
            # reject the request before inference. Keep the child tool-free;
            # assignments that truly require tools are rejected above through
            # their required capability/profile contract.
            agent_kwargs["tool_filter_floor"] = []
            agent_kwargs["allowed_tools"] = []
        else:
            if tool_filter_floor is not None:
                agent_kwargs["tool_filter_floor"] = tool_filter_floor
            if "allowed_tools" in config:
                agent_kwargs["allowed_tools"] = config.get("allowed_tools")
            elif resolved_profile is not None:
                agent_kwargs["allowed_tools"] = getattr(
                    resolved_profile, "tools", None)
        if permission_evaluator is not None:
            agent_kwargs["permission_evaluator"] = permission_evaluator
        if "disallowed_tools" in config and config["disallowed_tools"] is not None:
            disallowed_tools = set(config["disallowed_tools"])
        elif resolved_profile is not None:
            disallowed_tools = set(
                getattr(resolved_profile, "disallowed_tools", []) or []
            )
        else:
            disallowed_tools = set()
        disallowed_tools.update(
            str(tool or "").strip()
            for tool in config.get("runtime_disallowed_tools", [])
            if str(tool or "").strip()
        )
        if disallowed_tools:
            agent_kwargs["disallowed_tools"] = sorted(disallowed_tools)
        # Optional passthroughs — only forward when the caller explicitly
        # set them, otherwise we'd overwrite Agent's own defaults with
        # None and break unrelated callers.
        for key in ("temperature", "context_window", "permission_evaluator",
                    "sandbox_max_operations", "sandbox_max_time",
                    "sandbox_max_while", "profile_name", "endpoint",
                    "response_max_tokens", "reserve_final_response"):
            if key in config and config[key] is not None:
                agent_kwargs[key] = config[key]
        _PROFILE_RUNTIME_KWARGS = (
            ("temperature", 0.7),
            ("context_window", None),
            ("context_compact_fraction", 0.80),
            ("tool_filter_top_k", 15),
            ("context_keep_tail", 4),
            ("response_max_tokens", None),
        )
        for key, default in _PROFILE_RUNTIME_KWARGS:
            if key in config and config[key] is not None:
                agent_kwargs[key] = config[key]
            elif resolved_profile is not None:
                agent_kwargs[key] = getattr(resolved_profile, key, default)
        # Audit 2026-04-29 §9.11 #1: thread the Wave 8/9/11 quality stack
        # flags from the resolved profile into the inner Agent so a
        # quality-enabled profile spawned via
        # ``pool.spawn_subtask`` actually fires its CoVe/Reflexion/Citations/
        # PRM/Outcome/Cascade/Drift/Speculation/FewShot/Lazy-tool/Reasoning/
        # Self-refine middlewares. Without this fan-out lost the entire
        # quality stack — gates defaulted False on every Agent built here.
        # Source priority: explicit config kwarg > task_profile object >
        # profile loaded by name > Agent default. ``hyde_enabled`` is
        # intentionally NOT threaded — agentic_search reads it directly
        # from the profile at retrieval time.
        _QUALITY_FLAGS = (
            ("cove_enabled", False),
            ("reflexion_enabled", False),
            ("citations_enabled", False),
            ("outcome_reflection_enabled", False),
            ("prm_enabled", False),
            ("sleep_time_enabled", False),
            ("drift_detection_enabled", False),
            ("cascade_routing_enabled", False),
            ("cascade_target_intent", "reasoning"),
            ("speculation_enabled", False),
            ("reasoning_enabled", False),
            ("few_shot_enabled", False),
            ("lazy_tool_loading", False),
            ("self_refine", False),
            ("smart_tool_filter", True),
        )
        for flag, default in _QUALITY_FLAGS:
            if flag in config and config[flag] is not None:
                agent_kwargs[flag] = config[flag]  # explicit override wins
            elif resolved_profile is not None:
                agent_kwargs[flag] = getattr(resolved_profile, flag, default)
            # else: leave unset so Agent.__init__ uses its own default
        agent = Agent(**agent_kwargs)
        if config.get("managed_operation_context_mode") is not None:
            context_mode = str(
                config.get("managed_operation_context_mode") or "full"
            ).strip().lower()
            agent.managed_operation_context_mode = (
                context_mode
                if context_mode in {"full", "compact", "external"}
                else "full"
            )
        if config.get("execution_lease_event") is not None:
            # This event is owned by the hosted-helper dispatcher.  It is
            # deliberately kept out of Agent.__init__ and profiles because it
            # is a live in-process authorization fence, not saved config.
            agent._execution_lease_event = config["execution_lease_event"]
        if config.get("protect_completion_receipt_writes") is not None:
            agent._protect_completion_receipt_writes = bool(
                config["protect_completion_receipt_writes"]
            )
        if config.get("tq_reasoning_policy") is not None:
            # Hosted helper dispatch resolves a typed, request-scoped policy
            # from task shape.  Keep it out of saved profiles and carry the
            # already-validated object only for this leaf turn.
            agent.tq_reasoning_policy = config["tq_reasoning_policy"]
        if config.get("native_reasoning_effort_override") is not None:
            # Despite its historical name, Agent uses this normalized field
            # for both native and hosted remote providers. Keep it request-
            # scoped so a parent turn's explicit effort survives delegation
            # without changing a saved endpoint or profile.
            agent.native_reasoning_effort_override = str(
                config["native_reasoning_effort_override"] or ""
            ).strip().lower()
        if config.get("model_request_timeout") is not None:
            agent._model_request_timeout_override = max(
                1, int(config["model_request_timeout"])
            )
        if config.get("model_request_retries") is not None:
            agent._model_request_retries_override = max(
                0, int(config["model_request_retries"])
            )
        if config.get("model_request_non_blocking") is not None:
            agent._model_request_non_blocking_override = bool(
                config["model_request_non_blocking"]
            )
        try:
            from agent.agent_context import (
                get_allowed_model_ports,
                get_managed_operation_id,
            )
            inherited_operation_id = str(
                get_managed_operation_id() or ""
            ).strip()
            if inherited_operation_id:
                agent.managed_operation_id = inherited_operation_id
            inherited_ports = tuple(get_allowed_model_ports() or ())
            if inherited_ports:
                agent.allowed_model_ports = inherited_ports
        except (ImportError, RuntimeError, TypeError, ValueError):
            pass
        parent_packet = compile_parent_context_packet(
            self.parent_history_messages,
            self.parent_current_request,
            task,
            max_chars=config.get(
                "parent_context_max_chars",
                _SUBAGENT_PARENT_CONTEXT_CHARS,
            ),
        )
        if parent_packet:
            # Agent.run_stream recognizes a pre-populated transcript when it
            # starts with a system message.  Keep the context capsule as a
            # second system message so the child's explicit task remains the
            # only current user turn (important for tool routing and knowledge
            # retrieval), while overflow management preserves the capsule.
            agent.messages = [
                {"role": "system", "content": ""},
                {"role": "system", "content": parent_packet},
            ]
            agent.parent_context_packet = parent_packet
        expected_write_paths = tuple(
            path for path in (config.get("expected_write_paths") or ())
            if str(path or "").strip()
        )
        if expected_write_paths:
            agent._expected_write_paths_override = expected_write_paths
        allowed_write_paths = tuple(
            path for path in (config.get("allowed_write_paths") or ())
            if str(path or "").strip()
        )
        if allowed_write_paths:
            agent._allowed_write_paths_override = allowed_write_paths
        task_type = str(config.get("task_type", "") or "").strip().lower()
        if task_type:
            agent._task_type_override = task_type
        force_write_paths = _force_write_paths_for_scope(config)
        if force_write_paths:
            agent._force_exact_artifact_write = True
            agent._force_exact_artifact_existing_paths = force_write_paths
        with self._lock:
            self._active_agents[name] = agent

        # Wave 3 #50: propagate parent trajectory id + spawn depth into
        # the child's contextvars, then wrap ``agent.run_stream`` with
        # trajectory writing so the child produces its own JSONL file
        # linked back to the parent. The wrapper is a pass-through when
        # ``TQ_TRAJECTORY_PIPELINE_ENABLED`` is off.
        _parent_tok = None
        _depth_tok = None
        _traj_tok = None
        _write_scope_tok = None
        _allowed_scope_tok = None
        _required_refs_tok = None
        _child_traj_id = None
        try:
            from agent.agent_context import (
                get_trajectory_id as _gct,
                set_parent_trajectory_id, reset_parent_trajectory_id,
                get_spawn_depth as _gsd,
                set_spawn_depth, reset_spawn_depth,
                set_trajectory_id, reset_trajectory_id,
                set_allowed_write_paths,
                set_expected_write_paths,
                set_required_artifact_refs,
            )
            from agent.agent_trajectory import (
                new_trajectory_id as _new_tid,
                write_trajectory_events as _wte,
            )
            _parent_tid = _gct() or ""
            _depth_now = _gsd()
            _parent_tok = set_parent_trajectory_id(_parent_tid)
            _depth_tok = set_spawn_depth(_depth_now + 1)
            _write_scope_tok = set_expected_write_paths(
                config.get("expected_write_paths") or ()
            )
            _allowed_scope_tok = set_allowed_write_paths(
                config.get("allowed_write_paths") or ()
            )
            _required_refs_tok = set_required_artifact_refs(
                config.get("required_artifact_contains") or ()
            )
            _child_traj_id = _new_tid()
            _traj_tok = set_trajectory_id(_child_traj_id)
            _wrapped_stream = _wte(
                agent.run_stream(task),
                trajectory_id=_child_traj_id,
                session_id=config.get("session_id", "") or "",
                profile=(getattr(task_profile, "name", "") or
                         config.get("profile_name", "") or "default"),
                user_message=task,
                agent_id=name,
                agent_role="subagent",
            )
        except (ImportError, AttributeError, RuntimeError, TypeError) as _e:
            log.debug("POOL trajectory wrap unavailable (%s); raw stream", _e)
            _wrapped_stream = agent.run_stream(task)

        # Consume run_stream with budget checking. A sub-agent can make a
        # failing tool call and then produce a confident final report; for
        # task-DAG workers that must not count as success unless a later tool
        # call recovers. Track the latest tool result so the parent executor
        # sees unrecovered tool failures as task failures.
        last_step = 0
        last_tool_failure = ""
        tool_names = []
        try:
            for event in _wrapped_stream:
                # Budget check at step boundaries
                if hasattr(event, "step") and event.step > last_step:
                    last_step = event.step
                    if self.budget and not self.budget.try_use(1):
                        log.warning("Budget exhausted for sub-agent %s at step %d", name, last_step)
                        return SubAgentResult(
                            name, None, last_step, "budget_exceeded",
                            tool_names=tool_names,
                            usage=getattr(agent, "_total_usage", None),
                            runtime_metrics=_agent_runtime_metrics(agent),
                        )

                if isinstance(event, ToolResultEvent):
                    tool_name = str(getattr(event, "name", "") or "")
                    if tool_name:
                        tool_names.append(tool_name)
                    if getattr(event, "error", False):
                        result_text = str(getattr(event, "result", "") or "")
                        last_tool_failure = (
                            f"{event.name}: {result_text[:240]}"
                            if result_text else str(event.name)
                        )
                    else:
                        result_text = str(getattr(event, "result", "") or "")
                        failure = _tool_result_failure_reason(result_text)
                        last_tool_failure = (
                            f"{event.name}: {failure}" if failure else ""
                        )

                if isinstance(event, FinalEvent):
                    termination_reason = str(
                        getattr(event, "termination_reason", "completed")
                        or "completed"
                    ).strip()
                    if termination_reason != "completed":
                        return SubAgentResult(
                            name,
                            event.content,
                            agent._step,
                            termination_reason,
                            tool_names=tool_names,
                            usage=getattr(event, "usage", None),
                            runtime_metrics=_agent_runtime_metrics(agent),
                        )
                    invalid_final = self._invalid_final_answer_reason(
                        task, event.content)
                    if invalid_final:
                        return SubAgentResult(
                            name,
                            event.content,
                            agent._step,
                            invalid_final,
                            tool_names=tool_names,
                            usage=getattr(event, "usage", None),
                            runtime_metrics=_agent_runtime_metrics(agent),
                        )
                    if last_tool_failure:
                        return SubAgentResult(
                            name,
                            event.content,
                            agent._step,
                            f"last tool call failed: {last_tool_failure}",
                            tool_names=tool_names,
                            usage=getattr(event, "usage", None),
                            runtime_metrics=_agent_runtime_metrics(agent),
                        )
                    return SubAgentResult(
                        name, event.content, agent._step,
                        tool_names=tool_names,
                        usage=getattr(event, "usage", None),
                        runtime_metrics=_agent_runtime_metrics(agent),
                    )
                if isinstance(event, ErrorEvent):
                    return SubAgentResult(
                        name, None, agent._step, event.error,
                        tool_names=tool_names,
                        usage=getattr(agent, "_total_usage", None),
                        runtime_metrics=_agent_runtime_metrics(agent),
                    )

            # Loop ended without FinalEvent
            return SubAgentResult(
                name, None, agent._step, "no_final_answer",
                tool_names=tool_names,
                usage=getattr(agent, "_total_usage", None),
                runtime_metrics=_agent_runtime_metrics(agent),
            )

        except Exception as e:  # noqa: BLE001 — agent.run_stream invokes
            # arbitrary tool code + LLM HTTP; capture any escape so a
            # crash in one sub-agent does not poison the parent pool.
            log.error("Sub-agent %s crashed: %s", name, e)
            return SubAgentResult(
                name, None, agent._step, str(e),
                tool_names=tool_names,
                usage=getattr(agent, "_total_usage", None),
                runtime_metrics=_agent_runtime_metrics(agent),
            )
        finally:
            with self._lock:
                if self._active_agents.get(name) is agent:
                    self._active_agents.pop(name, None)
            # Wave 3 #50: unwind contextvar tokens so the parent task's
            # context is restored. Any reset that raises (token minted
            # in a different context) is swallowed — contextvars are a
            # best-effort propagation channel here.
            try:
                if _traj_tok is not None:
                    reset_trajectory_id(_traj_tok)
            except (LookupError, ValueError):
                pass
            try:
                if _depth_tok is not None:
                    reset_spawn_depth(_depth_tok)
            except (LookupError, ValueError):
                pass
            try:
                if _write_scope_tok is not None:
                    from agent.agent_context import reset_expected_write_paths
                    reset_expected_write_paths(_write_scope_tok)
            except (LookupError, ValueError, ImportError):
                pass
            try:
                if _allowed_scope_tok is not None:
                    from agent.agent_context import reset_allowed_write_paths
                    reset_allowed_write_paths(_allowed_scope_tok)
            except (LookupError, ValueError, ImportError):
                pass
            try:
                if _required_refs_tok is not None:
                    from agent.agent_context import reset_required_artifact_refs
                    reset_required_artifact_refs(_required_refs_tok)
            except (LookupError, ValueError, ImportError):
                pass
            try:
                if _parent_tok is not None:
                    reset_parent_trajectory_id(_parent_tok)
            except (LookupError, ValueError):
                pass

    def spawn_parallel(self, tasks, timeout_s=None):
        """Run multiple sub-agents concurrently. Returns list of SubAgentResult
        in INPUT order.

        Phase 7.2: harvest via ``as_completed()`` so a slow future cannot
        block the caller's heartbeat tick behind faster futures that are
        already done. Results are still returned in input order — we
        collect by input index and emit at the end. If the pool-wide
        timeout fires, futures that have completed are preserved; the
        still-running ones land as ``(timed_out)`` results and the
        underlying executor keeps them draining in the background.

        ``timeout_s`` lets dispatchers scale the pool-wide wait when they
        intentionally oversubscribe a smaller sequence-slot backend.

        tasks: [{"name": str, "task": str, "config": dict}, ...]"""
        import contextvars
        if not tasks:
            return []
        timeout = _result_timeout(timeout_s)

        fut_to_idx = {}
        for i, t in enumerate(tasks):
            # Copy context so sub-agents inherit session_id, sandbox_mode,
            # profile from the parent — bare submit() drops contextvars.
            ctx = contextvars.copy_context()
            fut = self._executor.submit(
                ctx.run, self.spawn, t["name"], t["task"], t.get("config", {})
            )
            fut_to_idx[fut] = (i, t["name"])

        results_by_idx = {}
        remaining = set(fut_to_idx.keys())
        try:
            for fut in as_completed(fut_to_idx, timeout=timeout):
                i, name = fut_to_idx[fut]
                remaining.discard(fut)
                try:
                    results_by_idx[i] = fut.result(timeout=0)
                except Exception as e:  # noqa: BLE001 — future wraps spawn()
                    # which runs agent.run_stream (arbitrary tools + LLM);
                    # any exception escaping spawn() lands here.
                    log.error("Pool future failed for %s: %s", name, e)
                    results_by_idx[i] = SubAgentResult(name, None, 0, str(e))
        except FutureTimeoutError:
            # Pool-wide timeout expired. Record a timeout sentinel for
            # futures that didn't finish; any already-harvested results
            # are preserved in results_by_idx. Also signal active child
            # agents to stop; otherwise a timed-out task can keep consuming
            # a model slot long after the parent DAG has moved on.
            log.warning("spawn_parallel pool-wide timeout after %ds; %d futures incomplete",
                        timeout, len(remaining))
            for fut in remaining:
                i, name = fut_to_idx[fut]
                self._cancel_active_agent(name, f"timeout after {timeout}s")
                fut.cancel()
                results_by_idx[i] = SubAgentResult(
                    name, None, 0, f"timeout after {timeout}s"
                )

        return [results_by_idx[i] for i in range(len(tasks))]

    def _cancel_active_agent(self, name, reason):
        with self._lock:
            agent = self._active_agents.get(name)
        if agent is None:
            return False
        try:
            agent.cancel(reason=reason)
            return True
        except (AttributeError, RuntimeError) as e:
            log.debug("Pool cancel skipped for active sub-agent %s: %s", name, e)
            return False

    def spawn_with_timeout(self, name, task, config=None, timeout_s=None):
        """Run one sub-agent through the pool executor with a bounded wait."""
        timeout = _result_timeout(timeout_s)
        ctx = contextvars.copy_context()
        fut = self._executor.submit(
            ctx.run, self.spawn, name, task, config or {}
        )
        try:
            return fut.result(timeout=timeout)
        except FutureTimeoutError:
            log.warning("spawn_with_timeout timed out name=%s after %ds",
                        name, timeout)
            self._cancel_active_agent(name, f"timeout after {timeout}s")
            fut.cancel()
            return SubAgentResult(name, None, 0, f"timeout after {timeout}s")
        except Exception as e:  # noqa: BLE001 - future wraps arbitrary agent code
            log.error("spawn_with_timeout failed for %s: %s", name, e)
            return SubAgentResult(name, None, 0, str(e))

    def get_results(self):
        """Return accumulated results dict."""
        with self._lock:
            return dict(self._results)

    def shutdown(self, wait=True):
        """Shutdown the thread pool. Idempotent — safe to call from both
        explicit teardown and atexit without double-draining workers."""
        if self._shutdown_called:
            return
        self._shutdown_called = True
        try:
            self._executor.shutdown(wait=wait, cancel_futures=not wait)
        except (AttributeError, RuntimeError):
            pass

    def cancel_all(self, reason="user_requested"):
        """Cooperatively cancel active sub-agents, then stop queued work."""
        self._cancel_requested = True
        with self._lock:
            agents = list(self._active_agents.values())
        for agent in agents:
            try:
                agent.cancel(reason=reason)
            except (AttributeError, RuntimeError) as e:
                log.debug("Pool cancel skipped for active sub-agent: %s", e)
        self.shutdown(wait=False)
