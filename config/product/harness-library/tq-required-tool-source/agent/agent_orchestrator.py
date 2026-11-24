"""Layer 7: Orchestrator — meta-agent that decomposes complex requests into sub-agent tasks.
Uses the same ReAct loop (Agent) but with special orchestrator tools."""
import copy
import json
import logging
import os
import html
import posixpath
import re
import threading
import contextvars
import traceback

from agent.agent_loop import (
    Agent, FinalEvent, ThinkingEvent, ToolCallEvent, ToolResultEvent,
    TurnStatusEvent,
)
from agent.agent_pool import AgentPool, IterationBudget, SUB_AGENT_CATEGORIES
from agent.artifact_verification_web import (
    WEB_ARTIFACT_DIRS as _WEB_ARTIFACT_DIRS,
    DEFAULT_STATIC_SITE_REQUEST_RELS as _DEFAULT_STATIC_SITE_REQUEST_RELS,
    DEFAULT_STATIC_SITE_INDEX_REFS as _DEFAULT_STATIC_SITE_INDEX_REFS,
    ROOT_WEB_ARTIFACT_RE as _ROOT_WEB_ARTIFACT_RE,
    REQUEST_ARTIFACT_HEADER_RE as _REQUEST_ARTIFACT_HEADER_RE,
    normalize_relative_web_artifact as _normalize_relative_web_artifact,
)
from agent.agent_tasks import (
    Task,
    TaskQueue,
    TaskExecutor,
    _ABSOLUTE_APP_PATH_RE,
    _ABSOLUTE_ARTIFACT_RE,
    _RELATIVE_ARTIFACT_RE,
    _artifact_has_required_ref,
    _artifact_content_contract_reason,
    _expected_artifact_paths,
    _missing_expected_artifact_reason,
    _normalize_expected_path,
    _task_is_review,
    _task_is_implementation,
    _unchanged_expected_update_reason,
    make_review_fix_replan_callback,
)

log = logging.getLogger("bridge.agent_orchestrator")


def _message_text(message):
    """Return text parts from plain or OpenAI-style multimodal content."""
    if message is None:
        return ""
    if isinstance(message, str):
        return message
    if isinstance(message, dict):
        if isinstance(message.get("text"), str):
            return message["text"]
        content = message.get("content")
        if isinstance(content, (str, list, dict)):
            return _message_text(content)
        return ""
    if isinstance(message, list):
        parts = []
        for item in message:
            text = _message_text(item)
            if text:
                parts.append(text)
        return "\n".join(parts)
    return str(message or "")


# Recovery report 2026-05-04 issue #4: cap repeated create_task_plan calls
# per orchestrator instance. The unified profile's stop condition and
# helper-server prohibition are the primary guard. This
# code cap is the belt-and-braces that catches the next variation of the
# loop ("create /tmp/launch.sh", "create /tmp/validate.py", ...) without
# waiting for an operator to notice peer_rows climbing.
def _max_task_plans_per_orchestrator():
    try:
        return max(1, int(os.environ.get("TQ_ORCH_MAX_TASK_PLANS", "3")))
    except (TypeError, ValueError):
        return 3


_ALLOCATION_REVIEWER_PROFILES = frozenset({
    "advisory-reviewer",
    "code-reviewer",
    "code-reviewer-peer",
    "critic-agent",
    "integration-reviewer",
    "receipt-reviewer",
    "red-teamer-peer",
    "tool-reviewer-agent",
    "tot-judge",
})


def _task_is_allocation_reviewer(task):
    """Classify an intentionally independent reviewer, not any audit task."""
    config = getattr(task, "agent_config", None) or {}
    profile = str(config.get("profile_name") or "").strip().lower()
    task_type = str(config.get("task_type") or "").strip().lower()
    return bool(
        task_type in {"review", "reviewer", "critic"}
        or profile in _ALLOCATION_REVIEWER_PROFILES
        or profile.endswith("-reviewer")
    )


def _task_plan_allocation_shape(tasks):
    """Return helper totals and the DAG's maximum independent width."""
    task_list = list(tasks or ())
    reviewer_count = sum(
        1 for task in task_list if _task_is_allocation_reviewer(task)
    )
    worker_count = len(task_list) - reviewer_count
    by_id = {
        str(getattr(task, "id", "") or ""): task
        for task in task_list
        if str(getattr(task, "id", "") or "")
    }
    ancestors = {task_id: set() for task_id in by_id}
    pending = set(by_id)
    while pending:
        progressed = False
        for task_id in tuple(sorted(pending)):
            deps = {
                str(dep) for dep in (
                    getattr(by_id[task_id], "depends_on", ()) or ()
                ) if str(dep) in by_id
            }
            if any(dep in pending for dep in deps):
                continue
            expanded = set(deps)
            for dep in deps:
                expanded.update(ancestors[dep])
            ancestors[task_id] = expanded
            pending.remove(task_id)
            progressed = True
        if not progressed:
            # TaskQueue reports the exact graph defect. Until then, never
            # understate possible overlap.
            return worker_count, reviewer_count, len(task_list)

    # By Dilworth's theorem, maximum parallel width equals node count minus
    # a maximum matching in the transitive comparability graph.  This avoids
    # the common layer-count bug where a child starts while a slower sibling
    # from an earlier layer is still running.
    edges = {
        left: [right for right in by_id if left in ancestors[right]]
        for left in by_id
    }
    matched_left_for_right = {}

    def _augment(left, visited):
        for right in edges[left]:
            if right in visited:
                continue
            visited.add(right)
            previous_left = matched_left_for_right.get(right)
            if previous_left is None or _augment(previous_left, visited):
                matched_left_for_right[right] = left
                return True
        return False

    matching = sum(
        1 for left in by_id if _augment(left, set())
    )
    width = len(by_id) - matching
    return worker_count, reviewer_count, width


def _reasoning_dispatch_authorize(
    pool,
    *,
    worker_count,
    reviewer_count,
    max_parallel_helpers,
    source,
    managed_operation=False,
):
    """Authorize and record one actual helper dispatch shape.

    Auto may use one helper without an allocation preview.  The moment a
    request would use a second helper, the cumulative shape must fit a valid
    request-local preview.  Explicit TQ levels, managed operations, and the
    server's deterministic explicit-plan paths retain their existing bounded
    contracts and are recorded as such rather than being silently reclassified.
    """
    previous = getattr(pool, "_reasoning_dispatch_record", None)
    previous = dict(previous) if isinstance(previous, dict) else {}
    candidate_workers = max(0, int(previous.get("worker_count") or 0)) + max(
        0, int(worker_count or 0)
    )
    candidate_reviewers = max(0, int(previous.get("reviewer_count") or 0)) + max(
        0, int(reviewer_count or 0)
    )
    candidate_parallel = max(
        max(0, int(previous.get("max_parallel_helpers") or 0)),
        max(0, int(max_parallel_helpers or 0)),
    )
    total = candidate_workers + candidate_reviewers
    policy = getattr(pool, "_tq_reasoning_policy", None)
    selected_policy = str(getattr(policy, "selected_level", "") or "").lower()
    exemption = str(
        getattr(pool, "_reasoning_allocation_exemption", "") or ""
    ).strip()
    requires_preview = bool(
        total > 1
        and selected_policy == "auto"
        and not managed_operation
        and not exemption
    )
    check = None
    if requires_preview:
        from agent.reasoning_allocation import (
            ReasoningAllocationError,
            validate_reasoning_dispatch,
        )
        try:
            check = validate_reasoning_dispatch(
                getattr(pool, "_reasoning_allocation_decision", None),
                worker_count=candidate_workers,
                reviewer_count=candidate_reviewers,
                max_parallel_helpers=candidate_parallel,
            )
        except ReasoningAllocationError as exc:
            return False, {
                "ok": False,
                "error": "Auto multi-helper dispatch has an invalid shape.",
                "source": str(source or "helper_dispatch")[:80],
                "actual": {
                    "worker_count": candidate_workers,
                    "reviewer_count": candidate_reviewers,
                    "max_parallel_helpers": candidate_parallel,
                },
                "violations": [str(exc)],
            }
        if not check.authorized:
            return False, {
                "ok": False,
                "error": (
                    "Auto multi-helper dispatch is blocked until one valid "
                    "reasoning_allocation_preview covers the actual cumulative "
                    "worker, reviewer, and parallel counts."
                ),
                "source": str(source or "helper_dispatch")[:80],
                "actual": {
                    "worker_count": candidate_workers,
                    "reviewer_count": candidate_reviewers,
                    "max_parallel_helpers": candidate_parallel,
                },
                "violations": list(check.violations),
            }

    mode = (
        "validated_preview" if check is not None
        else "managed_operation" if managed_operation
        else "server_owned_explicit_plan" if exemption
        else "explicit_reasoning" if selected_policy and selected_policy != "auto"
        else "single_helper"
    )
    record = {
        "schema_version": 1,
        "authorized": True,
        "mode": mode,
        "source": str(source or "helper_dispatch")[:80],
        "decision_id": (
            str(getattr(check, "decision_id", "") or "") if check else ""
        ),
        "worker_count": candidate_workers,
        "reviewer_count": candidate_reviewers,
        "max_parallel_helpers": candidate_parallel,
        "dispatch_count": max(0, int(previous.get("dispatch_count") or 0)) + 1,
        "exemption": exemption,
    }
    pool._reasoning_dispatch_record = record
    decision = getattr(pool, "_reasoning_allocation_decision", None)
    if isinstance(decision, dict):
        decision["dispatch"] = copy.deepcopy(record)
    return True, record


def _reasoning_parallel_batch_requirement(pool):
    """Return a typed batch requirement for an undispatched parallel preview.

    A reasoning allocation with more than one helper and parallel width above
    one is a contract for one concurrent wave. Letting the model satisfy that
    shape through repeated synchronous single-helper calls is correct in count
    but wrong in execution and can multiply latency. This check relies only on
    the validated preview; it does not classify prompt text.
    """
    if getattr(pool, "_reasoning_dispatch_record", None):
        return None
    decision = getattr(pool, "_reasoning_allocation_decision", None)
    if not isinstance(decision, dict) or decision.get("valid") is not True:
        return None
    workers = max(0, int(decision.get("worker_count") or 0))
    reviewers = max(0, int(decision.get("reviewer_count") or 0))
    parallel = max(0, int(decision.get("max_parallel_helpers") or 0))
    if workers + reviewers <= 1 or parallel <= 1:
        return None
    return {
        "ok": False,
        "error": (
            "The validated reasoning allocation requires one concurrent "
            "helper wave. Use delegate_tasks once with the independent task "
            "array; do not issue sequential spawn_subtask/delegate_task calls."
        ),
        "required_tool": "delegate_tasks",
        "allocation": {
            "decision_id": str(decision.get("decision_id") or ""),
            "worker_count": workers,
            "reviewer_count": reviewers,
            "max_parallel_helpers": parallel,
        },
    }

# ── Goal Complexity Check ──────────────────────────────────────

# Word-boundary patterns to avoid false positives on substrings.
# E.g. "compare" no longer matches inside "incomparable".
def _managed_steering_dispatch_block():
    """Block a helper wave when newer operator steering is still unread.

    Steering can arrive after a supervisor turn has been leased and its prompt
    assembled. Checking again at the delegation boundary closes that race
    without cancelling the turn or interpreting operator prose in code.
    """
    from agent.agent_context import get_managed_operation_id

    operation_id = str(get_managed_operation_id() or "").strip()
    if not operation_id:
        return None
    try:
        from agent import managed_operations as operations
        pending = operations.pending_steering(
            operation_id, mark_delivered=False,
        )
    except (ImportError, OSError, RuntimeError, TypeError, ValueError):
        # A managed helper wave must not outrun durable operator steering when
        # the store cannot be checked.  This is a retryable infrastructure
        # block, not an invented steering message and not permission to fall
        # through to delegation.
        return {
            "ok": False,
            "status": 503,
            "error": (
                "TQ could not verify whether newer operator steering is "
                "pending. No helper was dispatched; retry after managed "
                "operation storage is available."
            ),
            "error_type": "managed_operation_steering_check_failed",
            "required_tool": "managed_operation_steering",
            "retryable": True,
        }
    if not pending:
        return None
    sequences = []
    for item in pending:
        if not isinstance(item, dict):
            continue
        try:
            sequence = int(item.get("sequence") or 0)
        except (TypeError, ValueError):
            continue
        if sequence > 0:
            sequences.append(sequence)
    return {
        "ok": False,
        "status": 409,
        "error": (
            "Operator steering arrived before this helper wave was dispatched. "
            "Call managed_operation_steering with mark_delivered=true, "
            "incorporate every returned direction, then decide whether any "
            "delegation is still appropriate."
        ),
        "error_type": "managed_operation_steering_pending",
        "required_tool": "managed_operation_steering",
        "steering_sequences": sequences[:20],
    }


_COMPLEX_PATTERNS = re.compile(
    r'(?:\band\s+then\b|\bafter\s+that\b|\bfirst\b.*\bthen\b|\bstep\s+by\s+step\b|\bfor\s+each\b'
    r'|\bcompare\b|\banalyze\s+multiple\b|\bresearch\b.*(?:\band\b|\bthen\b)\s+\bwrite\b'
    r'|\bcreate\b.*(?:\band\b|\bthen\b)|\bbuild\b.*(?:\band\b|\bthen\b)|\bdownload\b.*(?:\band\b|\bthen\b))',
    re.IGNORECASE
)
_DIRECT_PARALLEL_SUBTASK_RE = re.compile(
    r"(?:"
    r"\b(?:independent\s+)?subtasks?\b.*\bparallel\b|"
    r"\bparallel\b.*\bsubtasks?\b|"
    r"\b(?:two|three|four|five|six|\d+)\s+independent\s+"
    r"(?:read-only\s+)?(?:checks?|tasks?|reviews?|probes?|inspections?)\b"
    r".{0,180}\b(?:in\s+)?parallel\b|"
    r"\b(?:in\s+)?parallel\b.{0,180}"
    r"\b(?:two|three|four|five|six|\d+)\s+independent\s+"
    r"(?:read-only\s+)?(?:checks?|tasks?|reviews?|probes?|inspections?)\b"
    r")",
    re.IGNORECASE | re.DOTALL,
)
_EXPLICIT_SUBAGENT_PROFILE_NAMES = tuple(sorted((
    "advisory-reviewer",
    "app-builder",
    "blackboard-synthesizer",
    "browser-agent",
    "cartographer",
    "comfyui-specialist",
    "image-creator",
    "video-creator",
    "audio-creator",
    "speech-specialist",
    "real-media-specialist",
    "github-specialist",
    "mail-specialist",
    "communications-specialist",
    "omni-technical-specialist",
    "video-editor-specialist",
    "video-editor-technical-specialist",
    "code-reviewer-peer",
    "code-reviewer",
    "coder-worker",
    "constitutional-test",
    "critic-agent",
    "h7-debater",
    "i10-pre-mortem",
    "i15-auditor",
    "i15-planner",
    "i17-test-engineer",
    "i18-docs-gardener",
    "i19-meta-reviewer",
    "i7-archivist",
    "i8-narrator",
    "lead-teammate-lead",
    "memory-keeper-agent",
    "pixel-agent",
    "red-teamer-peer",
    "security-auditor",
    "system1-fast",
    "system2-slow",
    "test-engineer",
    "tool-reviewer-agent",
    "tot-judge",
    "vision-agent",
    "web-automation-builder",
), key=len, reverse=True))
_FORCE_COMPLEX_PATTERNS = re.compile(
    r"(?:"
    r"\bstress\s+test\b|"
    r"\bcodebase\b|"
    r"\bsub-?agents?\b|"
    # Explicit orchestration primitives must never take the plain-agent
    # fast path. That path intentionally has no bound AgentPool, even though
    # exact-name schema injection can make a globally registered primitive
    # visible after an earlier request registered it.
    r"\bspawn_subtask\b|"
    r"\bcreate_task_plan\b|"
    r"\bcheck_task_status\b|"
    r"\bindependent\s+file\s+groups?\b|"
    r"\bcreate\s+exactly\s+(?:these\s+)?files?\b|"
    r"\badd\s+exactly\s+(?:these\s+)?files?\b|"
    r"\brun\b.*\bverify\b.*\bfix\b|"
    r"\bmodify:\s*$|"
    r"\btools?/verify\.py\b|"
    r"\bhtml\b.*\bjs\b.*\bcss\b"
    r")",
    re.IGNORECASE | re.DOTALL | re.MULTILINE,
)

# Explicit response-shape requests are deterministic single-turn work. They
# should not be promoted to the full task-planning orchestrator merely because
# a probabilistic complexity classifier calls the imperative wording
# "moderate". The hard complexity guards still win first.
_EXPLICIT_SIMPLE_RESPONSE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:reply|respond|answer|say|output|return)\s+"
    r"(?:(?:to\s+me\s+)?with\s+)?exactly\b",
    re.IGNORECASE,
)
_CONVERSATIONAL_SIMPLE_RE = re.compile(
    r"^\s*(?:hi|hello|hey|thanks|thank\s+you|good\s+(?:morning|afternoon|evening))\b",
    re.IGNORECASE,
)
_BOUNDED_STATUS_REQUEST_RE = re.compile(
    r"(?is)\b(?:check|inspect|report|show|assess|what\s+is|is)\b"
    r"[^.!?\n]{0,140}\b(?:status|readiness|health|ready)\b|"
    r"\b(?:status|readiness|health)\b[^.!?\n]{0,140}"
    r"\b(?:check|inspect|report|show|assess)\b",
)
_BOUNDED_SYSTEM_INSPECTION_RE = re.compile(
    r"(?is)\b(?:cpu|ram|memory|gpu|vram|system\s+resources?|tq\s+services?)\b"
    r"[^\n]{0,220}\b(?:check|inspect|report|show|assess|doing|usage|used|available|running)\b|"
    r"\b(?:check|inspect|report|show|assess|how)\b"
    r"[^\n]{0,220}\b(?:cpu|ram|memory|gpu|vram|system\s+resources?|tq\s+services?)\b",
)

# Delegation is an operator/user-controlled capability, not merely a
# complexity optimization.  A long request that explicitly says not to
# delegate must use the fully capable plain top-level agent (which retains the
# active profile's browser/web/filesystem tools but omits task-DAG tools).
_DELEGATION_OPT_OUT_RE = re.compile(
    r"(?:"
    r"\b(?:do\s+not|don't|never)\s+"
    r"(?:(?:use|call|invoke|run)\s+)?"
    r"(?:delegate|delegation|sub-?agents?|"
    r"spawn(?:\s+(?:a|any|the))?\s+sub-?tasks?|"
    r"create_task_plan|spawn_subtask|task\s+plans?)\b|"
    r"\bwithout\s+(?:delegat(?:ing|ion)|sub-?agents?|sub-?tasks?|"
    r"task\s+plans?)\b"
    r")",
    re.IGNORECASE,
)


def explicit_delegation_opt_out(message) -> bool:
    """Return whether the user explicitly prohibited helper delegation.

    This request-boundary predicate is shared by orchestration and deferred
    automatic peer review so the operator instruction has one meaning.
    """
    return bool(_DELEGATION_OPT_OUT_RE.search(_message_text(message)))

_ORCHESTRATION_PRIMITIVE_RE = re.compile(
    r"\b(?:spawn_subtask|create_task_plan|check_task_status)\b",
    re.IGNORECASE,
)

_EXPLICIT_SINGLE_HELPER_RE = re.compile(
    r"\b(?:ask|use|call|invoke|have|get|send\s+(?:this|it|the\s+request)\s+to)\s+"
    r"(?:"
    # Keep this optimization deliberately conservative.  Requiring a singular
    # determiner prevents policy phrases such as "use only Grok for the main
    # check and any reviewer" from being mistaken for a request to bypass the
    # owning orchestrator and launch exactly one helper.
    r"(?:exactly\s+)?(?:a|an|one|the|my)\s+"
    r"(?:[a-z0-9_./:+-]+\s+){0,8}?"
    r"(?:helper|sub-?agent|worker|(?:code-?)?reviewer)\b|"
    r"(?:exactly\s+)?one\s+of\s+(?:(?:my|the|these|those)\s+)?"
    r"(?:[a-z0-9_./:+-]+\s+){0,8}?"
    r"(?:helpers|sub-?agents|workers|(?:code-?)?reviewers)\b"
    r")",
    re.IGNORECASE,
)
_TQ_HELPER_HEALTH_RE = re.compile(
    r"(?is)\b(?:tq|bridge|hosted\s+routes?)\b[^\n]{0,240}"
    r"\b(?:health|healthy|readiness|ready|status)\b|"
    r"\b(?:health|healthy|readiness|ready|status)\b[^\n]{0,240}"
    r"\b(?:tq|bridge|hosted\s+routes?)\b",
)

# A browser session is stateful: later calls consume the session id and DOM
# refs returned by earlier calls.  Splitting an explicitly named browser-tool
# sequence into a task DAG loses that shared state and adds no useful
# parallelism.  Keep these bounded workflows in the fully capable plain agent
# unless the request is actually asking to build or repair automation code.
_STATEFUL_BROWSER_TOOL_RE = re.compile(
    r"\bbrowser_(?:"
    r"session_(?:open|close|list)|snapshot|act|screenshot|observe|extract|"
    r"tab_(?:open|list|switch|close)|downloads_wait|har_export|trace_export|"
    r"journal_(?:get|clear)|pixel_(?:locate|click)"
    r")\b",
    re.IGNORECASE,
)
_BROWSER_IMPLEMENTATION_REQUEST_RE = re.compile(
    r"\b(?:build|implement|write|edit|modify|update|repair|fix|refactor)\b"
    r".{0,100}\b(?:automation|adapter|app|code|file|plugin|script|tool|workflow)\b|"
    r"\b(?:automation|adapter|app|code|file|plugin|script|tool|workflow)\b"
    r".{0,100}\b(?:build|implement|write|edit|modify|update|repair|fix|refactor)\b",
    re.IGNORECASE | re.DOTALL,
)


def _is_direct_stateful_browser_workflow(text):
    """Return True when one agent should retain browser session state."""
    value = str(text or "")
    return bool(
        _STATEFUL_BROWSER_TOOL_RE.search(value)
        and not _BROWSER_IMPLEMENTATION_REQUEST_RE.search(value)
    )


def _browser_plan_profile_hint(item):
    """Choose the browser specialist implied by one task-plan item."""
    if not isinstance(item, dict):
        return ""
    text = " ".join(
        str(item.get(field, "") or "")
        for field in ("id", "title", "description", "task_type")
    )
    task_type = str(item.get("task_type", "") or "").strip().lower()
    if _STATEFUL_BROWSER_TOOL_RE.search(text):
        if _BROWSER_IMPLEMENTATION_REQUEST_RE.search(text):
            return "web-automation-builder"
        return "browser-agent"
    if (
        task_type in {"web-automation", "browser-automation", "automation"}
        or re.search(r"\b(?:web|browser)\s+automation\b", text, re.IGNORECASE)
    ):
        return "web-automation-builder"
    return ""


_COMFY_RUNTIME_RE = re.compile(
    r"\b(?:comfyui|comfy\s+ui|comfy|ksampler|cliptextencode|controlnet|"
    r"checkpoint|lora|sampler|scheduler|workflow\s+json)\b",
    re.IGNORECASE,
)
_COMFY_ACTION_RE = re.compile(
    r"\b(?:run|queue|execute|generate|render|preview|inspect|list|start|stop|"
    r"load|unload|use|patch|parameter|prompt|seed|node|model|instance|workflow)\b",
    re.IGNORECASE,
)
_COMFY_SOURCE_WORK_RE = re.compile(
    r"\b(?:source\s+code|repository|codebase|python|typescript|rust|pytest|"
    r"unit\s+test|implement|refactor|edit\s+(?:the\s+)?code|fix\s+(?:the\s+)?code)\b",
    re.IGNORECASE,
)


def _comfy_plan_profile_hint(item):
    """Route runtime ComfyUI work without stealing ComfyUI source changes."""
    if not isinstance(item, dict):
        return ""
    text = " ".join(
        str(item.get(field, "") or "")
        for field in ("id", "title", "description", "task_type")
    )
    task_type = str(item.get("task_type", "") or "").strip().lower()
    explicit_runtime = task_type in {
        "comfy",
        "comfyui",
        "comfy-ui",
        "comfy-workflow",
    }
    if _COMFY_SOURCE_WORK_RE.search(text) and not explicit_runtime:
        return ""
    if explicit_runtime or (
        _COMFY_RUNTIME_RE.search(text) and _COMFY_ACTION_RE.search(text)
    ):
        return "comfyui-specialist"
    return ""


_CREATOR_SOURCE_WORK_RE = re.compile(
    r"\b(?:source\s+code|repository|codebase|pytest|unit\s+test|"
    r"edit\s+(?:the\s+)?code|fix\s+(?:the\s+)?code)\b|"
    r"\b(?:edit|repair|implement|modify|update|write)\b.{0,100}"
    r"(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\."
    r"(?:py|js|mjs|cjs|ts|tsx|jsx|rs|go|java|cs|html|css)\b",
    re.IGNORECASE,
)


def _creator_plan_profile_hint(item):
    """Route creator-suite runtime work by domain without stealing code work."""
    if not isinstance(item, dict):
        return ""
    text = " ".join(
        str(item.get(field, "") or "")
        for field in ("id", "title", "description", "task_type")
    )
    lowered = text.lower()
    task_type = str(item.get("task_type", "") or "").strip().lower()
    explicit_runtime = task_type in {
        "image-generation", "video-generation", "audio-generation", "speech",
        "tts", "real-media", "media-search", "video-editing", "video-editor",
        "omni-runtime", "omni-technical",
    }
    if _CREATOR_SOURCE_WORK_RE.search(text) and not explicit_runtime:
        return ""

    if re.search(r"\b(?:media\s*buddy|image\s*buddy|stock\s+(?:image|video|media)|real\s+(?:image|video|media))\b", lowered):
        if re.search(
            r"\b(?:search|find|download|tag|describe|analy[sz]e|topic|"
            r"library|inspect|status|health|capabilit(?:y|ies)|setup)\b",
            lowered,
        ):
            return "real-media-specialist"

    video_editor_named = bool(re.search(
        r"\b(?:video\s+maker(?:\s+editor)?|video-maker-editor|video\s+editor)\b",
        lowered,
    ))
    editing_intent = bool(re.search(
        r"\b(?:timeline|track|clip|transition|caption|subtitle|overlay|"
        r"effect|keyframe|fade(?:s|d|\s+in|\s+out)?|crossfade|transform|"
        r"crop|opacity|color\s+grad|speed\s+ramp|duck(?:ing)?|audio\s+mix|"
        r"normaliz(?:e|ation)|beat\s+reactor|beat[- ]sync|assemble|edit(?:ing)?|"
        r"project\s+json|render\s+job|full\s+video)\b",
        lowered,
    ))
    technical_intent = bool(re.search(
        r"\b(?:api|endpoint|schema|setup|install|update|service|health|"
        r"diagnostic|recovery|parity|persistence|worker)\b",
        lowered,
    ))
    if video_editor_named and technical_intent and not editing_intent:
        return "video-editor-technical-specialist"
    if video_editor_named or task_type in {"video-editing", "video-editor"} or editing_intent:
        return "video-editor-specialist"

    if re.search(r"\bomni(?:\s+studio)?\b", lowered) and technical_intent:
        return "omni-technical-specialist"

    if task_type in {"speech", "tts"} or re.search(
        r"\b(?:text[- ]to[- ]speech|tts|narration|voice\s+clon|transcrib|"
        r"speech\s+(?:generation|synthesis)|dialogue\s+voice)\b",
        lowered,
    ):
        return "speech-specialist"

    if task_type == "audio-generation" or re.search(
        r"\b(?:music|sound\s+effect|sfx|audio\s+lab|ace\s*step|moss\s+sfx|"
        r"ambience|audio\s+stem)\b",
        lowered,
    ):
        return "audio-creator"

    if task_type == "video-generation" or re.search(
        r"\b(?:generate|create|make|animate|interpolate)\b.{0,50}"
        r"\b(?:video|animation|shot)\b",
        lowered,
    ):
        return "video-creator"

    if task_type == "image-generation" or re.search(
        r"\b(?:generate|create|make|edit|restore|upscale)\b.{0,50}"
        r"\b(?:image|picture|photo|illustration|artwork)\b",
        lowered,
    ):
        return "image-creator"
    return ""


def _connector_plan_profile_hint(item):
    """Route authorized remote-account work without stealing source edits."""
    if not isinstance(item, dict):
        return ""
    text = " ".join(
        str(item.get(field, "") or "")
        for field in ("id", "title", "description", "task_type")
    )
    task_type = str(item.get("task_type", "") or "").strip().lower()
    explicit_runtime = task_type in {
        "github", "github-connector", "mail", "email", "gmail", "outlook",
        "discord", "telegram", "x", "social", "communications",
    }
    if _CREATOR_SOURCE_WORK_RE.search(text):
        return ""
    if explicit_runtime and task_type in {"mail", "email", "gmail", "outlook"}:
        return "mail-specialist"
    if explicit_runtime and task_type in {"discord", "telegram", "x", "social", "communications"}:
        return "communications-specialist"
    if explicit_runtime:
        return "github-specialist"
    if re.search(
        r"\b(?:gmail|outlook|mailbox|inbox|(?:my\s+)?email)\b",
        text, re.IGNORECASE,
    ) and re.search(
        r"\b(?:search|find|read|open|inspect|list|draft|compose|send)\b",
        text, re.IGNORECASE,
    ):
        return "mail-specialist"
    if re.search(r"\bgithub\b", text, re.IGNORECASE) and re.search(
        r"\b(?:list|find|search|read|inspect|open|create|comment|issue|"
        r"pull\s+request|repository|repositories|repo|code)\b",
        text, re.IGNORECASE,
    ):
        return "github-specialist"
    if re.search(r"\b(?:discord|telegram|x\.com|x post|tweet)\b", text, re.IGNORECASE) and re.search(
        r"\b(?:list|find|search|read|inspect|open|send|post|reply|message|updates?)\b",
        text, re.IGNORECASE,
    ):
        return "communications-specialist"
    return ""


def _explicit_positive_orchestration_request(text):
    """Distinguish an imperative primitive request from a negated mention."""
    for match in _ORCHESTRATION_PRIMITIVE_RE.finditer(str(text or "")):
        prefix = str(text or "")[max(0, match.start() - 48):match.start()]
        if re.search(
            r"(?:do\s+not|don't|never|without)\s+"
            r"(?:(?:use|call|invoke|run)\s+(?:the\s+)?)?$",
            prefix,
            re.IGNORECASE,
        ):
            continue
        if re.search(
            r"\b(?:use|call|invoke|run)\s+(?:the\s+)?$",
            prefix,
            re.IGNORECASE,
        ):
            return True
    return False


def _explicit_single_helper_request(text):
    """Return True for a positive request to consult exactly one helper.

    This is a routing contract, not a complexity guess.  The ordinary-chat
    fast path still handles the turn, but it must bind the request-scoped
    AgentPool and expose only ``spawn_subtask`` instead of advertising a tool
    that has not been registered yet.
    """
    value = str(text or "")
    for match in _EXPLICIT_SINGLE_HELPER_RE.finditer(value):
        prefix = value[max(0, match.start() - 72):match.start()]
        if re.search(
            r"(?:do\s+not|don't|never|without)\b[^.!?\n]{0,56}$",
            prefix,
            re.IGNORECASE,
        ):
            continue
        return True
    return False


def _single_helper_profile_for_request(text):
    """Map an explicit role or unmistakable read-only UI check to a profile."""
    value = str(text or "")
    role_profiles = (
        (
            r"\b(?:advisory|tool[- ]free)[- ](?:reviewer|review\s+"
            r"(?:helper|worker|agent))\b",
            "advisory-reviewer",
        ),
        (r"\bcode[- ]reviewer\b", "code-reviewer"),
        (r"\b(?:coding|code|coder)\s+(?:helper|worker|agent)\b", "coder-worker"),
        (r"\b(?:verification|test)\s+(?:helper|worker|agent)\b", "verification-runner"),
        (r"\b(?:review|reviewer)\s+(?:helper|worker|agent)\b", "code-reviewer"),
        (r"\b(?:browser|web)\s+(?:helper|worker|agent)\b", "browser-agent"),
    )
    for pattern, profile_name in role_profiles:
        if re.search(pattern, value, re.IGNORECASE):
            return profile_name
    if (
        re.search(
            r"(?i)\b(?:check|inspect|assess|review)\b[^.!?\n]{0,100}"
            r"\b(?:ui|interface|layout|button|control|canvas)\b",
            value,
        )
        and re.search(
            r"(?i)\b(?:clear|clarity|usable|understandable|first[- ]time|"
            r"visual|look|appearance)\b",
            value,
        )
        and not _request_requires_implementation_work(value)
    ):
        return "browser-agent"
    return ""


def _helper_route_candidates(text, current_port=0):
    """Resolve the best non-current fleet route names in a helper request.

    Matching is derived only from live endpoint metadata.  Exact ports and
    model/service identifiers outrank provider names and individual tokens, so
    a request for ``OpenRouter-free`` binds that named route instead of every
    route whose provider happens to be OpenRouter.  Ties are retained for the
    bounded helper router to resolve explicitly.
    """
    value = str(text or "")
    helper_match = _EXPLICIT_SINGLE_HELPER_RE.search(value)
    # Route identifiers belong in the helper noun phrase.  Do not let later
    # task content (for example, "inspect GitHub") masquerade as a provider
    # selection such as GitHub Models.
    route_text = helper_match.group(0) if helper_match else value
    query = re.sub(r"[^a-z0-9]+", " ", route_text.lower()).strip()
    if not query:
        return ()
    query_padded = f" {query} "
    raw_query = route_text.lower()
    try:
        from agent.agent_router import fleet

        endpoints = list(fleet.list_active())
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
        return ()
    ignored_tokens = {
        "api", "chat", "free", "model", "remote", "route", "server",
    }
    matches = []
    for endpoint in endpoints:
        try:
            port = int(getattr(endpoint, "port", 0) or 0)
        except (TypeError, ValueError):
            port = 0
        if current_port and port == int(current_port):
            continue
        if port and (
            f" port {port} " in query_padded
            or re.search(rf":{port}(?!\d)", raw_query)
        ):
            matches.append((1000, port))
            continue
        config = getattr(endpoint, "load_config", None) or {}
        identifiers = [
            getattr(endpoint, "model_name", ""),
            getattr(endpoint, "name", ""),
            config.get("model"),
            config.get("display_name"),
            config.get("preset_name"),
            config.get("service_name"),
            config.get("service"),
        ]
        score = 0
        for value in identifiers:
            raw_value = str(value or "").lower()
            normalized = re.sub(
                r"[^a-z0-9]+", " ", raw_value
            ).strip()
            if len(normalized) >= 4 and f" {normalized} " in query_padded:
                score = max(score, 800 + min(len(normalized), 99))
            basename = re.sub(
                r"[^a-z0-9]+", " ", raw_value.rsplit("/", 1)[-1]
            ).strip()
            if (
                len(basename) >= 5
                and basename not in ignored_tokens
                and f" {basename} " in query_padded
            ):
                score = max(score, 900 + min(len(basename), 99))
            for token in normalized.split():
                if len(token) >= 6 and token not in ignored_tokens:
                    if f" {token} " in query_padded:
                        score = max(score, 100 + min(len(token), 99))
        provider = re.sub(
            r"[^a-z0-9]+", " ", str(config.get("provider") or "").lower()
        ).strip()
        if len(provider) >= 4 and f" {provider} " in query_padded:
            score = max(score, 300 + min(len(provider), 99))
        if score and port:
            matches.append((score, port))
    if not matches:
        return ()
    best_score = max(score for score, _port in matches)
    return tuple(sorted({
        port for score, port in matches if score == best_score
    }))


def _helper_route_selection_requested(text, current_port=0):
    """Return whether a sole-helper request names a non-current fleet route."""
    return bool(_helper_route_candidates(text, current_port=current_port))


def _helper_runtime_receipt_requested(text):
    """Whether the operator explicitly asked for server-owned helper routing data."""
    value = str(text or "").lower()
    fields = (
        "helper receipt", "routed profile", "maintained skills",
        "per-request context", "per request context", "advertised tools",
        "tools actually used",
    )
    return "receipt" in value or sum(field in value for field in fields) >= 2


def _helper_route_observation_requested(text):
    """Whether the operator explicitly asked which route actually ran."""
    value = str(text or "").lower()
    asks_for_route = bool(re.search(
        r"\b(?:which|what)\s+(?:model|endpoint|port)\b",
        value,
    ))
    observed_use = bool(re.search(
        r"\b(?:actually\s+used|used|routed|ran|server[- ]observed)\b",
        value,
    ))
    return asks_for_route and observed_use


def _server_helper_runtime_receipt(payload, profile_name, task):
    """Build an authoritative, bounded receipt from TQ-observed helper state."""
    payload = payload if isinstance(payload, dict) else {}
    metrics = payload.get("runtime_metrics")
    metrics = metrics if isinstance(metrics, dict) else {}
    visibility = metrics.get("tool_visibility")
    visibility = visibility if isinstance(visibility, dict) else {}
    # The remote runtime returns the normalized task contract it actually
    # executed.  Prefer that receipt over replaying the router here: replay can
    # drift when normalization bounds or augments an explicit skill set.
    routing = payload.get("skill_routing")
    routing = routing if isinstance(routing, dict) else {}
    maintained = routing.get("selected")
    if not isinstance(maintained, list):
        maintained = payload.get("skills")
    if not isinstance(maintained, list):
        maintained = []
        try:
            from agent.maintained_skill_router import recommend_maintained_skills
            maintained = recommend_maintained_skills(
                task=str(task or ""),
                profile=str(profile_name or "default"),
                role=(
                    "reviewer" if "reviewer" in str(profile_name or "").lower()
                    else "worker"
                ),
                execution_mode="advisory",
            )
        except (ImportError, OSError, TypeError, ValueError):
            maintained = []
    context_tokens = visibility.get("context_tokens")
    if not isinstance(context_tokens, int) or context_tokens < 1:
        context_tokens = metrics.get("context_window")
    try:
        context_tokens = max(0, int(context_tokens or 0))
    except (TypeError, ValueError):
        context_tokens = 0
    raw_tool_names = [
        str(name).strip() for name in (payload.get("tool_names") or [])
        if str(name).strip()
    ]
    try:
        steps_used = max(0, int(payload.get("steps_used") or 0))
    except (TypeError, ValueError):
        steps_used = 0
    try:
        model_port = max(0, int(payload.get("model_port") or 0))
    except (TypeError, ValueError):
        model_port = 0
    return {
        "model_name": str(payload.get("model_name") or ""),
        "model_port": model_port,
        "model_engine": str(payload.get("model_engine") or ""),
        "routed_profile": str(payload.get("profile") or profile_name or "default"),
        "maintained_skills": sorted({
            str(name).strip() for name in (maintained or [])
            if str(name).strip()
        }),
        "effective_per_request_context": context_tokens,
        "advertised_tools": sorted({
            str(name).strip()
            for name in (visibility.get("selected_tools") or [])
            if str(name).strip()
        }),
        "tools_actually_used": list(dict.fromkeys(raw_tool_names)),
        "tool_call_count": len(raw_tool_names),
        "steps_used": steps_used,
        "tool_visibility_snapshot": str(
            visibility.get("snapshot_sha256") or ""
        ),
    }


def _format_server_helper_runtime_receipt(receipt):
    """Render a concise server-attributed helper receipt for ordinary chat."""
    receipt = receipt if isinstance(receipt, dict) else {}

    def _names(values):
        clean = [str(value) for value in (values or []) if str(value)]
        return ", ".join(f"`{value}`" for value in clean) if clean else "none"

    context_tokens = int(receipt.get("effective_per_request_context") or 0)
    advertised = receipt.get("advertised_tools") or []
    used = receipt.get("tools_actually_used") or []
    tool_calls = max(0, int(receipt.get("tool_call_count") or 0))
    steps_used = max(0, int(receipt.get("steps_used") or 0))
    model_name = str(receipt.get("model_name") or "unknown")
    model_port = max(0, int(receipt.get("model_port") or 0))
    model_engine = str(receipt.get("model_engine") or "unknown")
    lines = [
        "### Authoritative TQ helper receipt",
        f"- Model: `{model_name}`",
        f"- Endpoint: `:{model_port}` (`{model_engine}`)" if model_port else (
            f"- Endpoint: not reported (`{model_engine}`)"
        ),
        f"- Routed profile: `{receipt.get('routed_profile') or 'default'}`",
        f"- Maintained skills: {_names(receipt.get('maintained_skills'))}",
        (
            "- Effective per-request context: "
            + (f"{context_tokens:,} tokens" if context_tokens else "not reported")
        ),
        f"- Advertised tools ({len(advertised)}): {_names(advertised)}",
        (
            f"- Tools actually used ({len(used)} types / {tool_calls} calls): "
            f"{_names(used)}"
        ),
        f"- Agent loop steps used: {steps_used}",
    ]
    snapshot = str(receipt.get("tool_visibility_snapshot") or "")
    if snapshot:
        lines.append(f"- Tool-visibility snapshot: `{snapshot}`")
    return "\n".join(lines)


def _format_server_helper_route_observation(receipt):
    """Render the exact server-observed route without helper self-reporting."""
    receipt = receipt if isinstance(receipt, dict) else {}
    model_name = str(receipt.get("model_name") or "unknown")
    model_port = max(0, int(receipt.get("model_port") or 0))
    model_engine = str(receipt.get("model_engine") or "unknown")
    port_text = f":{model_port}" if model_port else "unknown port"
    return (
        "Authoritative TQ route: "
        f"`{model_name}` on `{port_text}` (`{model_engine}`)."
    )


def _artifact_names_from_title(title):
    names = set()
    text = str(title or "")
    for match in _RELATIVE_ARTIFACT_RE.finditer(text):
        names.add(match.group(1).rsplit("/", 1)[-1].lower())
    for match in _ABSOLUTE_ARTIFACT_RE.finditer(text):
        names.add(match.group(1).rsplit("/", 1)[-1].lower())
    return names


def _strip_reference_inventory_sections(text):
    """Remove prompt inventory guidance before artifact extraction.

    The freeform UI probe includes existing files as link-safety guidance. Those
    paths are context, not requested deliverables, and must not inflate the
    generated artifact contract.
    """
    out = []
    skipping = False
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if re.search(
            r"(?i)^(?:existing\s+local\s+file\s+inventory\s+for\s+link\s+safety|"
            r"local\s+reference\s+rules)\s*:",
            stripped,
        ):
            skipping = True
            continue
        if skipping:
            if not stripped:
                skipping = False
                out.append(line)
            continue
        out.append(line)
    return "\n".join(out)


# Web-artifact domain vocabulary (_WEB_ARTIFACT_DIRS,
# _DEFAULT_STATIC_SITE_REQUEST_RELS, _DEFAULT_STATIC_SITE_INDEX_REFS) and the
# pure normalizer _normalize_relative_web_artifact now live in
# agent.artifact_verification_web and are imported above (CO-5 / AR-4).


def _default_static_site_request_rels(message):
    text = _message_text(message)
    scan_text = _strip_reference_inventory_sections(text)
    if not re.search(
        r"(?i)\b(build|create|improve|expand|turn|transform|polish)\b",
        scan_text,
    ):
        return []
    if not re.search(
        r"(?i)\b(multi-?page|dashboard|static\s+site|website|frontend|"
        r"local-model|operations)\b",
        scan_text,
    ):
        return []
    if not re.search(
        r"(?i)\b(you\s+decide|infer|low-handholding|meaningfully\s+larger|"
        r"which\s+files\s+to\s+create)\b",
        scan_text,
    ):
        return []
    return list(_DEFAULT_STATIC_SITE_REQUEST_RELS)


def _request_text_indicates_static_site(message):
    text = _message_text(message)
    return bool(re.search(
        r"(?i)\b(static\s+site|website|frontend|dashboard|html|css|"
        r"javascript|js|page|pages|browser|canvas)\b",
        text,
    ))


def _relative_artifacts_from_title(title):
    rels = []
    seen = set()
    for match in _RELATIVE_ARTIFACT_RE.finditer(str(title or "")):
        rel = _normalize_request_relative_artifact(
            match.group(1),
            allow_root=True,
        )
        if not rel:
            continue
        key = rel.lower()
        if key not in seen:
            rels.append(rel)
            seen.add(key)
    return rels


def _normalize_request_relative_artifact(raw, *, allow_root=False):
    rel = str(raw or "").strip().replace("\\", "/").strip("/").rstrip(".,;:")
    normalized = _normalize_relative_web_artifact(rel)
    if normalized:
        return normalized
    if not allow_root:
        return ""
    if "/" not in rel and _ROOT_WEB_ARTIFACT_RE.match(rel):
        return rel
    # Non-web exact coding artifacts (for example ``pkg/core.py`` or
    # ``tests/test_core.py``) are still valid request artifacts. Keep this
    # branch behind ``allow_root`` so broad title scans do not over-harvest
    # incidental paths from prose, but exact "create these files" lists work
    # across languages, not just static sites.
    if not _RELATIVE_ARTIFACT_RE.fullmatch(rel):
        return ""
    parts = [part for part in rel.split("/") if part]
    if not parts or any(part in {"", ".", ".."} for part in parts):
        return ""
    if rel.startswith(("/", "~")) or "://" in rel:
        return ""
    return rel


def _request_rel_is_static_local_ref_target(rel):
    normalized = _normalize_request_relative_artifact(rel, allow_root=True)
    if not normalized:
        return False
    if _normalize_relative_web_artifact(normalized):
        basename = normalized.rsplit("/", 1)[-1]
    elif "/" not in normalized and _ROOT_WEB_ARTIFACT_RE.match(normalized):
        basename = normalized
    else:
        return False
    ext = basename.rsplit(".", 1)[-1].lower() if "." in basename else ""
    return ext in {"html", "htm", "css", "js", "mjs", "svg"}


def _split_posix_path(path):
    raw = str(path or "").strip().replace("\\", "/").rstrip(".,")
    if not raw:
        return "", ""
    raw = raw.rstrip("/")
    if "/" not in raw:
        return "", raw
    directory, basename = raw.rsplit("/", 1)
    return directory.rstrip("/"), basename


def _output_path_from_plan_item(item):
    if not isinstance(item, dict):
        return ""
    return str(item.get("output_path") or item.get("artifact_path") or "").strip().rstrip(".,")


def _canonical_expected_artifact_path(path):
    normalized = _normalize_expected_path(path)
    if not normalized:
        return ""
    return str(normalized).replace("\\", "/").rstrip("/")


def _expected_artifact_paths_for_plan_item(item):
    if not isinstance(item, dict):
        return set()
    task = Task(
        id=str(item.get("id", "")),
        title=str(item.get("title", "")),
        description=str(item.get("description", "")),
        agent_config={
            "profile_name": item.get("profile_name", ""),
            "task_type": item.get("task_type", ""),
            "output_path": _output_path_from_plan_item(item),
        },
    )
    return {
        canonical for canonical in (
            _canonical_expected_artifact_path(path)
            for path in _expected_artifact_paths(task)
        )
        if canonical
    }


def _root_for_artifact_dir(directory):
    directory = str(directory or "").rstrip("/")
    if not directory:
        return ""
    _parent, dirname = _split_posix_path(directory)
    if dirname.lower() in _WEB_ARTIFACT_DIRS:
        return _parent
    return directory


_GENERIC_ARTIFACT_ROOTS = {"/opt/app", "/opt/app/codex", "/tmp", "/home"}
_WINDOWS_ABSOLUTE_PATH_RE = re.compile(
    r"(?<![\w.-])([A-Za-z]:[\\/][^\s'\"`<>{}\[\](),;]+)"
)
_RELATIVE_APP_PATH_RE = re.compile(
    r"(?<![\w./\\-])((?:\.{1,2}[\\/])?codex[\\/]"
    r"[^\s'\"`<>{}\[\](),;:]+)"
)


def _logical_app_artifact_path(path):
    raw = str(path or "").strip().replace("\\", "/").rstrip(".,:")
    if not raw:
        return ""
    drive_match = re.match(r"^([A-Za-z]):/(.*)$", raw)
    if drive_match:
        drive = drive_match.group(1).lower()
        rest = drive_match.group(2).lstrip("/")
        raw = f"/mnt/{drive}/{rest}" if rest else f"/mnt/{drive}"
    if raw == "/opt/app" or raw.startswith(("/opt/app/", "/tmp/", "/home/")):
        return raw.rstrip("/")
    try:
        normalized = _normalize_expected_path(raw)
        app_root = _normalize_expected_path("/opt/app")
    except Exception:
        normalized = ""
        app_root = ""
    if normalized and app_root:
        normalized = str(normalized).replace("\\", "/").rstrip("/")
        app_root = str(app_root).replace("\\", "/").rstrip("/")
        if normalized == app_root:
            return "/opt/app"
        if normalized.startswith(f"{app_root}/"):
            return "/opt/app" + normalized[len(app_root):]
    return raw.rstrip("/")


def _artifact_root_from_path(path):
    raw = _logical_app_artifact_path(path)
    if not raw:
        return ""
    raw = raw.rstrip("/")
    if not raw.startswith(("/opt/app/", "/tmp/", "/home/", "/mnt/")):
        return ""
    directory, basename = _split_posix_path(raw)
    if basename and re.search(r"\.[A-Za-z0-9]+$", basename):
        root = _root_for_artifact_dir(directory)
    else:
        root = _root_for_artifact_dir(raw)
    root = str(root or "").rstrip("/")
    if not root or root in _GENERIC_ARTIFACT_ROOTS:
        return ""
    return root


def _infer_request_artifact_root(message):
    counts = {}
    text = _message_text(message)
    for pattern in (
        _ABSOLUTE_APP_PATH_RE,
        _WINDOWS_ABSOLUTE_PATH_RE,
        _RELATIVE_APP_PATH_RE,
    ):
        for match in pattern.finditer(text):
            root = _artifact_root_from_path(match.group(1))
            if root:
                counts[root] = counts.get(root, 0) + 1
    if not counts:
        return ""

    def _score(item):
        root, count = item
        preferred = 1 if root.startswith("/opt/app/codex/") else 0
        return preferred, count, len(root)

    return max(counts.items(), key=_score)[0]


def _request_relative_artifacts(message, artifact_root=""):
    """Extract requested web artifacts relative to the inferred site root."""
    rels = []
    seen = set()
    root = str(artifact_root or "").strip().replace("\\", "/").rstrip("/")
    forbidden_rels = set()
    text = _message_text(message)
    normalized_text = text.replace("\\", "/")
    explicit_root_index_requested = bool(
        (
            root
            and re.search(
                re.escape(f"{root}/index.html"),
                normalized_text,
                re.IGNORECASE,
            )
        )
        or re.search(
            r"(?is)\b("
            r"root\s+(?:file|page|index)|"
            r"index\.html\s+owner"
            r")\b.{0,600}\bindex\.html\b",
            normalized_text,
        )
    )

    def relativize_to_root(rel):
        normalized = str(rel or "").strip().replace("\\", "/").strip("/")
        if not normalized or not root:
            return normalized
        root_rel = ""
        if root.startswith("/opt/app/"):
            root_rel = root[len("/opt/app/"):].strip("/")
        if root_rel and normalized.startswith(f"{root_rel}/"):
            return normalized[len(root_rel) + 1:].strip("/")
        return normalized

    def add(rel, *, allow_root=False):
        normalized = _normalize_request_relative_artifact(
            rel, allow_root=allow_root)
        normalized = relativize_to_root(normalized)
        if not normalized:
            return
        key = normalized.lower()
        if key in forbidden_rels:
            return
        if key not in seen:
            rels.append(normalized)
            seen.add(key)

    def drop_bare_duplicates(values):
        structured_basenames = {
            rel.rsplit("/", 1)[-1].lower()
            for rel in values
            if "/" in rel
        }
        if not structured_basenames:
            return values
        return [
            rel for rel in values
            if (
                "/" in rel
                or rel.lower() not in structured_basenames
            )
            and (
                rel.lower() != "index.html"
                or explicit_root_index_requested
            )
        ]

    scan_text = _strip_reference_inventory_sections(text)
    forbid_segments = re.split(r"(?<=[.!?])\s+|\n+", scan_text)
    for segment in forbid_segments:
        if not re.search(
            r"(?i)\b(do\s+not|don't|never|avoid|forbid|forbidden)\b",
            segment,
        ) and not re.search(
            r"(?i)\b(?:leave|keep|preserve)\b.*\b(?:unchanged|untouched)\b",
            segment,
        ):
            continue
        if not re.search(
            r"(?i)\b(modify|edit|update|touch|change|rewrite|create|"
            r"overwrite)\b",
            segment,
        ):
            continue
        for match in _RELATIVE_ARTIFACT_RE.finditer(segment):
            normalized = _normalize_request_relative_artifact(
                match.group(1), allow_root=True)
            if normalized:
                forbidden_rels.add(normalized.lower())

    broken_ref_repair_rels = []
    in_broken_ref_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if re.search(
            r"(?i)\b(?:broken|missing)\s+local\s+(?:file\s+)?refs?\b",
            stripped,
        ):
            in_broken_ref_section = True
            continue
        if in_broken_ref_section and not stripped:
            in_broken_ref_section = False
            continue
        if not in_broken_ref_section:
            continue
        match = re.match(r"^\s*(?:[-*]|\d+[.)])\s+([^:\s]+)\s*:", line)
        if match:
            normalized = _normalize_request_relative_artifact(
                match.group(1), allow_root=True)
            if normalized:
                broken_ref_repair_rels.append(normalized)

    absolute_rels = []
    for match in _ABSOLUTE_ARTIFACT_RE.finditer(scan_text):
        raw = match.group(1).rstrip(".,")
        prefix = scan_text[max(0, match.start() - 220):match.start()]
        if re.search(r"\b(do\s+not|don't|never|avoid|forbid|forbidden|no)\b",
                     prefix, re.IGNORECASE):
            continue
        if root and raw.startswith(f"{root}/"):
            absolute_rels.append(raw[len(root) + 1:])

    # Narrow repair/update prompts often name the exact absolute files to edit,
    # then mention broken or forbidden refs elsewhere ("remove models.html",
    # "final directory must contain..."). Those mentions are validation
    # context, not a request to create more artifacts. Preserve the exact edit
    # scope when the user/model prompt says only those files should be edited.
    if absolute_rels and re.search(
        r"(?i)\b(?:only\s+(?:edit|modify|update|repair)|"
        r"repair\s+these\s+(?:\d+|two|three|existing))\b",
        scan_text,
    ):
        for rel in absolute_rels:
            add(rel, allow_root=True)
        return drop_bare_duplicates(rels)

    only_edit_sections = []
    lines = scan_text.splitlines()
    collecting_only_edit = False
    only_edit_lines = []
    only_edit_header_re = re.compile(
        r"(?i)^\s*(?:only\s+)?(?:these\s+)?(?:files?|artifacts?|pages?)\s+"
        r"(?:may\s+be|can\s+be|are\s+allowed\s+to\s+be)?\s*"
        r"(?:created\s+or\s+)?(?:edited|modified|updated|repaired|written)"
        r"\s*:\s*(.*)$"
    )
    for line in lines:
        stripped = line.strip()
        header = only_edit_header_re.match(stripped)
        if header:
            if only_edit_lines:
                only_edit_sections.append("\n".join(only_edit_lines))
                only_edit_lines = []
            collecting_only_edit = True
            inline = header.group(1).strip()
            if inline:
                only_edit_lines.append(inline)
            continue
        if collecting_only_edit:
            if not stripped:
                if only_edit_lines:
                    only_edit_sections.append("\n".join(only_edit_lines))
                only_edit_lines = []
                collecting_only_edit = False
                continue
            if not re.match(r"^\s*(?:[-*]|\d+[.)])\s+", line):
                if only_edit_lines:
                    only_edit_sections.append("\n".join(only_edit_lines))
                    only_edit_lines = []
                collecting_only_edit = False
                continue
            only_edit_lines.append(line)
    if collecting_only_edit and only_edit_lines:
        only_edit_sections.append("\n".join(only_edit_lines))

    for section in only_edit_sections:
        for match in _RELATIVE_ARTIFACT_RE.finditer(section):
            add(match.group(1), allow_root=True)
    if rels and only_edit_sections:
        for rel in broken_ref_repair_rels:
            add(rel, allow_root=True)
        return drop_bare_duplicates(rels)

    inline_action_sections = []
    action_candidates = list(lines)
    action_candidates.extend(re.split(r"(?<=[.!?])\s+", scan_text))
    positive_list_re = re.compile(
        r"(?i)^\s*(?:[-*]\s*)?(?:also\s+)?"
        r"(?:add|create|write|generate|implement|required)\s+"
        r"(?:exactly\s+)?(?:(?:this|these)\s+)?"
        r"(?:(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+)?"
        r"(?:new\s+)?"
        r"(?:files?|artifacts?|pages?|stylesheets?|scripts?|data\s+files?)"
        r"\s*:\s*(.+)$"
    )
    update_list_re = re.compile(
        r"(?i)^\s*(?:[-*]\s*)?(?:also\s+)?"
        r"(?:update|edit|modify|repair)\s+"
        r"(?:exactly\s+)?(?:(?:this|these)\s+)?"
        r"(?:(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+)?"
        r"(?:existing\s+)?(?:files?|artifacts?|pages?)\s*:\s*(.+)$"
    )
    update_only_re = re.compile(
        r"(?i)^\s*(?:[-*]\s*)?(?:also\s+)?"
        r"(?:update|edit|modify|repair)\s+only\s+(.+)$"
    )
    for candidate in action_candidates:
        stripped = candidate.strip()
        if not stripped:
            continue
        update_only_match = update_only_re.match(stripped)
        match = positive_list_re.match(stripped) or update_list_re.match(stripped)
        if update_only_match:
            payload = re.split(
                r"(?i)\b(?:at\s+the\s+end|after\s+completion|finally|"
                r"final\s+directory|directory\s+must|folder\s+must|"
                r"do\s+not|don't|never|avoid|forbid)\b",
                update_only_match.group(1),
                maxsplit=1,
            )[0]
            first_artifact = _RELATIVE_ARTIFACT_RE.search(payload)
            if first_artifact:
                inline_action_sections.append(first_artifact.group(1))
            continue
        if not match:
            continue
        payload = re.split(
            r"(?i)\b(?:at\s+the\s+end|after\s+completion|finally|"
            r"final\s+directory|directory\s+must|folder\s+must|"
            r"do\s+not|don't|never|avoid|forbid)\b",
            match.group(1),
            maxsplit=1,
        )[0]
        if _RELATIVE_ARTIFACT_RE.search(payload):
            inline_action_sections.append(payload)

    for section in inline_action_sections:
        for match in _RELATIVE_ARTIFACT_RE.finditer(section):
            add(match.group(1), allow_root=True)

    colon_file_list_re = re.compile(
        r"(?is)\b(?:build|create|write|generate|implement|make)\b"
        r"[^.\n:]{0,180}\b(?:files?|file\s+project|project|app|site|"
        r"website|dashboard|canvas)\b[^.\n:]{0,120}:\s*(.+?)(?:\.\s+[A-Z]|$)"
    )
    for match in colon_file_list_re.finditer(scan_text):
        payload = re.split(
            r"(?i)\b(?:after\s+completion|finally|final\s+directory|"
            r"directory\s+must|folder\s+must|do\s+not|don't|never|avoid|"
            r"forbid)\b",
            match.group(1),
            maxsplit=1,
        )[0]
        if len(list(_RELATIVE_ARTIFACT_RE.finditer(payload))) < 2:
            continue
        for rel_match in _RELATIVE_ARTIFACT_RE.finditer(payload):
            add(rel_match.group(1), allow_root=True)

    explicit_sections = []
    lines = scan_text.splitlines()
    collecting = False
    section_lines = []
    for line in lines:
        stripped = line.strip()
        if re.search(
            r"(?i)^(?:add|create|write|generate|implement|required|"
            r"update|edit|modify|repair)\s+"
            r"(?:exactly\s+)?(?:(?:this|these)\s+)?"
            r"(?:(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+)?"
            r"(?:new\s+|existing\s+)?"
            r"(?:files?|artifacts?|pages?|stylesheets?|scripts?|data\s+files?)"
            r"(?:\s+(?:in|inside|under|at)\s+\S+)?\s*:\s*$",
            stripped,
        ) or re.search(
            r"(?i)\bmust\s+contain\s+exactly\s+(?:these\s+)?"
            r"expected\s+(?:files?|artifacts?)\s*:\s*$",
            stripped,
        ) or re.search(
            r"(?i)\b(?:directory|folder)\s+must\s+contain\s+exactly\s+"
            r"(?:these\s+)?"
            r"(?:(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+)?"
            r"(?:files?|artifacts?)\b.*:\s*$",
            stripped,
        ) or re.search(
            r"(?i)^expected\s+(?:files?|artifacts?)\b.*:\s*$",
            stripped,
        ) or re.search(
            r"(?i)^(?:end|finish)\s+with\s+exactly\s+(?:these\s+)?"
            r"\d*\s*(?:files?|artifacts?)\b.*:\s*$",
            stripped,
        ):
            if section_lines:
                explicit_sections.append("\n".join(section_lines))
                section_lines = []
            collecting = True
            continue
        if collecting:
            if not stripped:
                if section_lines:
                    explicit_sections.append("\n".join(section_lines))
                section_lines = []
                collecting = False
                continue
            if not re.match(r"^\s*(?:[-*]|\d+[.)])\s+", line):
                if section_lines:
                    explicit_sections.append("\n".join(section_lines))
                    section_lines = []
                collecting = False
                continue
            section_lines.append(line)
    if collecting and section_lines:
        explicit_sections.append("\n".join(section_lines))

    for section in explicit_sections:
        for match in _RELATIVE_ARTIFACT_RE.finditer(section):
            add(match.group(1), allow_root=True)
    for rel in broken_ref_repair_rels:
        add(rel, allow_root=True)
    if rels and explicit_sections:
        return drop_bare_duplicates(rels)
    if rels and inline_action_sections:
        return drop_bare_duplicates(rels)

    for rel in absolute_rels:
        add(rel, allow_root=True)

    segments = re.split(r"(?<=[.!?])\s+|\n+", scan_text)
    for segment in segments:
        stripped = segment.strip()
        if not stripped:
            continue
        for match in _RELATIVE_ARTIFACT_RE.finditer(stripped):
            prefix = stripped[max(0, match.start() - 56):match.start()].lower()
            if re.search(r"\b(do\s+not|don't|never|avoid|forbid)\b", prefix):
                continue
            add(match.group(1), allow_root=bool(root))
    if not rels:
        return _default_static_site_request_rels(scan_text)
    return drop_bare_duplicates(rels)


def _request_allowed_write_paths(artifact_root, request_rels):
    root = str(artifact_root or "").strip().replace("\\", "/").rstrip("/")
    if not root or not request_rels:
        return []
    allowed = []
    seen = set()

    def add_path(path):
        key = path.lower()
        if key in seen:
            return
        allowed.append(path)
        seen.add(key)

    if any(
        str(rel or "").replace("\\", "/").split("/", 1)[0].lower()
        in {"pages", "styles", "scripts", "data"}
        for rel in request_rels
    ):
        add_path(f"{root}/index.html")

    for rel in request_rels:
        normalized = _normalize_request_relative_artifact(
            rel, allow_root=True)
        if not normalized:
            continue
        path = f"{root}/{normalized}"
        add_path(path)
    return allowed


def _apply_tier_behavior(agent_config):
    """CO-5: stamp tier-derived behavioral knobs (sampling temperature) onto a
    task's agent_config so ``model_tier`` changes behavior even on a single
    endpoint (where routing-by-tier is inert). No-op when disabled
    (``TQ_TIER_BEHAVIOR_ENABLED=0``), when the plan already set the knob, or
    when the tier is empty/unknown. Returns the same dict for chaining."""
    import os as _os
    if not isinstance(agent_config, dict):
        return agent_config
    if _os.environ.get("TQ_TIER_BEHAVIOR_ENABLED", "1").strip() == "0":
        return agent_config
    try:
        from agent.agent_router import tier_behavior
        knobs = tier_behavior(agent_config.get("model_tier"))
    except Exception:  # noqa: BLE001 — behavioral hint is best-effort
        return agent_config
    for k, v in knobs.items():
        if agent_config.get(k) is None:
            agent_config[k] = v
    return agent_config


def _default_model_tier_for_plan_task(profile_name="", task_type=""):
    profile = str(profile_name or "").strip().lower()
    task = str(task_type or "").strip().lower()
    if profile in {
        "coder-worker", "app-builder", "web-automation-builder", "comfyui-specialist",
        "image-creator", "video-creator", "audio-creator", "speech-specialist",
        "real-media-specialist", "omni-technical-specialist",
        "video-editor-specialist", "video-editor-technical-specialist",
        "github-specialist", "mail-specialist", "communications-specialist",
    } or task in {
        "implement", "implementation", "build", "edit", "repair", "fix",
    }:
        return "worker"
    if profile in {"code-reviewer", "test-engineer"} or task in {
        "review", "audit", "test", "tests", "testing", "verify", "verification",
    }:
        return "worker"
    return ""


def _task_allowed_write_paths(artifact_root, item, request_rels=None):
    """CO-2: the write paths a SINGLE plan task may touch — derived from the
    relative artifacts named in its own title/description — so a parallel
    coder-worker is scoped to its own files instead of being handed the whole
    request's path-set (which let worker A write worker B's file).

    Returns ``[]`` when the task names no inferrable artifact; the caller then
    falls back to the full request set, and CO-1's same-round write-conflict
    serialization still prevents two workers clobbering the same file in that
    non-inferrable case."""
    if not isinstance(item, dict):
        return []
    rels = (
        _single_request_rel_owner_hint_for_plan_item(
            item,
            request_rels or [],
            artifact_root,
        )
        or _request_rels_for_plan_item(item, request_rels or [])
    )
    if not rels:
        rels = _relative_artifacts_from_plan_item(item, artifact_root)
    if not rels:
        rels = _plan_relative_artifacts([item])
    if not rels:
        return []
    return _request_allowed_write_paths(artifact_root, rels)


def _plan_relative_artifacts(plan):
    rels = []
    seen = set()
    if not isinstance(plan, list):
        return rels
    for item in plan:
        if not isinstance(item, dict):
            continue
        text = "\n".join(
            str(item.get(field, "") or "")
            for field in ("title", "description")
        )
        text = _strip_reference_inventory_sections(text)
        for match in _RELATIVE_ARTIFACT_RE.finditer(text):
            rel = _normalize_relative_web_artifact(match.group(1))
            if not rel:
                continue
            key = rel.lower()
            if key not in seen:
                rels.append(rel)
                seen.add(key)
    return rels


def _plan_item_is_implementation(item):
    if not isinstance(item, dict):
        return False
    explicit_task_type = str(item.get("task_type", "") or "").strip().lower()
    title = str(item.get("title", "") or "")
    if (
        re.search(
            r"(?i)^\s*(?:read|inspect|scan|review|survey|inventory|look\s+at|check)\b",
            title,
        )
        and not re.search(
            r"(?i)\b(create|write|edit|modify|update|add|build|implement|repair|fix)\b",
            title,
        )
    ):
        return False
    text = f"{item.get('title', '')}\n{item.get('description', '')}"
    if explicit_task_type in {"review", "verify", "verification", "test", "audit"}:
        return False
    if explicit_task_type in {"explore", "inspect", "inventory", "read", "research"}:
        return bool(re.search(
            r"(?i)\b(create|write|edit|modify|update|add|build|"
            r"implement|repair|fix)\b",
            text,
        ))
    task = Task(
        id=str(item.get("id", "")),
        title=str(item.get("title", "")),
        description=str(item.get("description", "")),
        agent_config={
            "profile_name": item.get("profile_name", ""),
            "task_type": item.get("task_type", ""),
        },
    )
    return _task_is_implementation(task)


def _plan_item_is_navigation_link_integration(item):
    if not isinstance(item, dict):
        return False
    title = str(item.get("title", "") or "")
    description = str(item.get("description", "") or "")
    text = f"{title}\n{description}"
    if re.search(r"(?i)\b(create|build|generate|write)\b", title):
        return False
    if not re.search(r"(?i)\b(nav(?:igation)?|integration|integrate)\b", text):
        return False
    if not re.search(r"(?i)\b(?:href|link|links?)\b", text):
        return False
    return True


def _plan_item_is_review(item):
    if not isinstance(item, dict):
        return False
    # Evidence collectors may use a reviewer-shaped profile for a strict,
    # tool-free receipt, but they are still independent inputs to the actual
    # review gate.  Treating them as reviews serializes the initial wave and
    # defeats the caller's explicit parallel-work contract.
    if str(item.get("task_type", "") or "").strip().lower() in {
        "evidence", "observation", "receipt",
    }:
        return False
    text = " ".join(
        str(item.get(field, "") or "")
        for field in ("id", "title", "description", "profile_name", "task_type")
    )
    return bool(re.search(
        r"(?i)\b(review|reviewer|verify|verification|audit|test)\b",
        text,
    ))


def _refs_by_plan_item(plan):
    refs_by_item = []
    for item in plan:
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            refs_by_item.append([])
            continue
        refs_by_item.append(_raw_plan_artifact_refs(item))
    return refs_by_item


def _infer_common_plan_root(plan, refs_by_item):
    counts = {}
    for item, refs in zip(plan, refs_by_item):
        if not _plan_item_is_implementation(item):
            continue
        candidates = []
        for _raw, directory, _basename, _kind in refs:
            root = _root_for_artifact_dir(directory)
            if root:
                candidates.append(root)
        output_path = _output_path_from_plan_item(item)
        if output_path.startswith(("/opt/app/", "/tmp/", "/home/")):
            directory, basename = _split_posix_path(output_path)
            if re.search(r"\.[A-Za-z0-9]+$", basename):
                root = _root_for_artifact_dir(directory)
            else:
                root = _root_for_artifact_dir(output_path)
            if root:
                candidates.append(root)
        for root in candidates:
            counts[root] = counts.get(root, 0) + 1
    if not counts:
        return ""
    common_root, count = max(counts.items(), key=lambda kv: kv[1])
    return common_root if count >= 2 else ""


def _infer_single_plan_output_root(plan):
    """Return one concrete implementation output root for explicit contracts.

    This is intentionally weaker than ``_infer_common_plan_root`` and is only
    used when the user already named exact requested artifacts. It lets a
    one-task, wrong-sized plan seed the missing exact-file tasks in the same
    directory instead of being accepted as terminal success.
    """
    if not isinstance(plan, list):
        return ""
    counts = {}
    for item in plan:
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            continue
        for value in (
            item.get("output_path", ""),
            item.get("artifact_path", ""),
        ):
            root = _artifact_root_from_path(value)
            if root:
                counts[root] = counts.get(root, 0) + 1
        for _raw, directory, _basename, _kind in _raw_plan_artifact_refs(item):
            root = _root_for_artifact_dir(directory)
            if root:
                counts[root] = counts.get(root, 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _infer_relative_output_contract_root(plan, request_rels):
    """Infer the root *before* an exact request-relative output path.

    A single plan item may use ``output_path=tests/test_x.py`` while the
    request artifact is also ``tests/test_x.py``. The generic single-output
    root treats the output's directory (``/opt/app/tests``) as the project
    root; joining the request-relative path then produces
    ``/opt/app/tests/tests/test_x.py``. For relative outputs that already end
    in the complete requested relative path, strip that suffix first.
    """
    if not isinstance(plan, list) or not request_rels:
        return ""
    roots = []
    for item in plan:
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            continue
        output = _output_path_from_plan_item(item).replace("\\", "/").strip()
        if (
            not output
            or output.startswith("/")
            or re.match(r"^[A-Za-z]:/", output)
        ):
            continue
        output_rel = re.sub(r"^(?:\./)+", "", output).strip("/")
        for value in request_rels:
            rel = _normalize_request_relative_artifact(
                value, allow_root=True
            )
            if not rel:
                continue
            if output_rel != rel and not output_rel.endswith("/" + rel):
                continue
            canonical_output = _canonical_expected_artifact_path(output)
            suffix = "/" + rel
            if not canonical_output.endswith(suffix):
                continue
            root = canonical_output[:-len(suffix)].rstrip("/")
            logical_root = _logical_app_artifact_path(root)
            if logical_root:
                roots.append(logical_root)
    unique = list(dict.fromkeys(roots))
    return unique[0] if len(unique) == 1 else ""


def _multi_web_artifact_root(refs_by_item):
    root_counts = {}
    web_dirs_by_root = {}
    for refs in refs_by_item:
        for _raw, directory, _basename, _kind in refs:
            root = _root_for_artifact_dir(directory)
            if not root:
                continue
            root_counts[root] = root_counts.get(root, 0) + 1
            parent, dirname = _split_posix_path(directory)
            if parent == root and dirname.lower() in _WEB_ARTIFACT_DIRS:
                web_dirs_by_root.setdefault(root, set()).add(dirname.lower())
    if not root_counts:
        return ""
    common_root, count = max(root_counts.items(), key=lambda kv: kv[1])
    if count >= 2 and len(web_dirs_by_root.get(common_root, set())) >= 2:
        return common_root
    return ""


def _is_root_index_task(item):
    title = str(item.get("title", "") or "")
    description = str(item.get("description", "") or "")
    output_path = _output_path_from_plan_item(item)
    text = f"{title}\n{description}"
    if not re.search(r"(?i)(?<![\w.-])index\.html(?![\w.-])", text):
        return False
    ownership_marker = f"{title}\n{output_path}"
    if re.search(
        r"(?i)(?:^|[\s'\"`])(?:pages|scripts|styles|data)/index\.html\b",
        ownership_marker,
    ):
        return False
    if "index.html" in _artifact_names_from_title(title):
        return True
    ownership_text = re.sub(
        r"(?i)"
        r"(?:"
        r"(?:href\s*=\s*['\"]?(?:\.\./)?index\.html)|"
        r"(?:(?:\.\./)?index\.html\s+(?:link\s+)?back\s+to\s+(?:root|home))|"
        r"(?:(?:link|links|linked|href|return|back)\b[^.\n]{0,80}"
        r"(?:\.\./)?index\.html)"
        r")",
        " ",
        text,
    )
    return (
        bool(re.search(
            r"(?i)\broot(?:\s+file)?\b.*\bindex\.html\b|"
            r"\bindex\.html\b.*\broot\b",
            ownership_text,
        ))
    )


def _output_path_points_to_nested_index(output_path):
    raw = str(output_path or "").strip().replace("\\", "/").rstrip(".,")
    if not raw:
        return False
    directory, basename = _split_posix_path(raw)
    if not basename:
        return False
    if basename.lower() == "index.html":
        _parent, dirname = _split_posix_path(directory)
        return dirname.lower() in _WEB_ARTIFACT_DIRS
    if not re.search(r"\.[A-Za-z0-9]+$", basename):
        return basename.lower() in _WEB_ARTIFACT_DIRS
    return False


def _normalize_root_index_output_paths(plan, refs_by_item, fallback_root=""):
    common_root = (
        _infer_common_plan_root(plan, refs_by_item)
        or _artifact_root_from_path(fallback_root)
    )
    if not common_root:
        return plan
    normalized = []
    changed = False
    for item in plan:
        if not isinstance(item, dict) or not _is_root_index_task(item):
            normalized.append(item)
            continue
        output_path = _output_path_from_plan_item(item)
        should_rewrite = (
            not output_path
            or _output_path_points_to_nested_index(output_path)
        )
        if not should_rewrite:
            normalized.append(item)
            continue
        item = dict(item)
        item["output_path"] = f"{common_root}/index.html"
        description = _rewrite_nested_root_index_refs(
            str(item.get("description", "") or ""),
            common_root,
        ).rstrip()
        guard = (
            f"Resolved root artifact path: {common_root}/index.html. "
            "Do not create scripts/index.html, pages/index.html, "
            "styles/index.html, or any nested duplicate index.html."
        )
        if guard not in description:
            item["description"] = f"{description}\n\n{guard}" if description else guard
        normalized.append(item)
        changed = True
    if changed:
        log.warning(
            "ORCH create_task_plan normalized root index.html output_path "
            "to common site root=%s",
            common_root,
        )
    return normalized


def _rewrite_nested_root_index_refs(description, common_root):
    root = str(common_root or "").rstrip("/")
    if not root:
        return description

    def repl(match):
        raw = match.group(1).rstrip(".,")
        directory, basename = _split_posix_path(raw)
        if basename.lower() != "index.html":
            return raw
        prefix = description[max(0, match.start() - 36):match.start()].lower()
        if re.search(r"\b(do\s+not|don't|never|avoid|forbid|forbidden|no)\b", prefix):
            return raw
        _parent, dirname = _split_posix_path(directory)
        if dirname.lower() in _WEB_ARTIFACT_DIRS and _root_for_artifact_dir(directory) == root:
            return f"{root}/index.html"
        return raw

    return _ABSOLUTE_ARTIFACT_RE.sub(repl, description)


def _relative_artifact_target_output_path(common_root, rels):
    if not common_root or not rels:
        return ""
    first_parts = [part for part in rels[0].split("/") if part]
    if len(first_parts) < 2:
        if len(rels) == 1 and first_parts:
            return f"{common_root.rstrip('/')}/{first_parts[0]}"
        return ""
    directory = first_parts[0]
    if any((rel.split("/", 1)[0].lower() != directory.lower()) for rel in rels):
        return ""
    if len(rels) == 1:
        return f"{common_root.rstrip('/')}/{rels[0]}"
    return f"{common_root.rstrip('/')}/{directory}/"


def _plan_output_path_matches_target(output_path, target_path):
    output = str(output_path or "").strip().replace("\\", "/").rstrip(".,/")
    target = str(target_path or "").strip().replace("\\", "/").rstrip(".,/")
    if not output or not target:
        return False
    if output == target:
        return True
    if re.search(r"\.[A-Za-z0-9]+$", target):
        parent, _basename = _split_posix_path(target)
        return output == parent.rstrip("/")
    return False


def _plan_output_path_needs_relative_rewrite(output_path, common_root, target_path):
    output = str(output_path or "").strip().replace("\\", "/").rstrip(".,/")
    root = str(common_root or "").strip().replace("\\", "/").rstrip("/")
    if not output:
        return True
    if _plan_output_path_matches_target(output_path, target_path):
        return False
    if not output.startswith("/") and not re.match(r"^[A-Za-z]:/", output):
        return True
    if root and (output == root or output.startswith(f"{root}/")):
        return True
    return output.startswith(("/opt/app/", "/tmp/", "/home/"))


def _replace_artifact_root(path, old_root, new_root):
    raw = str(path or "").strip().replace("\\", "/").rstrip(".,")
    old = str(old_root or "").strip().replace("\\", "/").rstrip("/")
    new = str(new_root or "").strip().replace("\\", "/").rstrip("/")
    if not raw or not old or not new:
        return raw
    if raw == old:
        return new
    if raw.startswith(f"{old}/"):
        return f"{new}{raw[len(old):]}"
    return raw


def _normalize_output_paths_to_fallback_root(plan, fallback_root="", request_rels=None):
    fallback = _artifact_root_from_path(fallback_root)
    if not fallback or not isinstance(plan, list):
        return plan
    request_rels = [
        str(rel or "").strip().replace("\\", "/").strip("/")
        for rel in (request_rels or [])
        if str(rel or "").strip()
    ]
    fallback_parent = posixpath.dirname(fallback.rstrip("/"))
    normalized = []
    changed = False
    for item in plan:
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            normalized.append(item)
            continue
        output_path = _output_path_from_plan_item(item)
        output_root = _artifact_root_from_path(output_path)
        if not output_root or output_root == fallback:
            normalized.append(item)
            continue
        title = str(item.get("title", "") or "")
        owns_named_artifact = (
            bool(_artifact_names_from_title(title))
            or bool(_relative_artifacts_from_title(title))
            or _is_root_index_task(item)
        )
        same_request_parent = (
            bool(request_rels)
            and fallback_parent
            and posixpath.dirname(output_root.rstrip("/")) == fallback_parent
        )
        if not owns_named_artifact and not same_request_parent:
            normalized.append(item)
            continue
        item = dict(item)
        item["output_path"] = _replace_artifact_root(
            output_path,
            output_root,
            fallback,
        )
        description = str(item.get("description", "") or "")
        if output_root in description:
            item["description"] = description.replace(output_root, fallback)
        normalized.append(item)
        changed = True
    if changed:
        log.warning(
            "ORCH create_task_plan normalized output_path root drift "
            "to requested site root=%s",
            fallback,
        )
    return normalized


def _relative_artifact_guard(common_root, rels, target_path):
    if len(rels) == 1:
        rel = rels[0]
        directory, basename = _split_posix_path(rel)
        bad_examples = []
        for candidate in ("scripts", "pages", "styles", "data"):
            if candidate != directory.lower():
                bad_examples.append(f"{candidate}/{basename}")
        location = f"{directory}/" if directory else "the site root"
        return (
            f"Resolved artifact path: {target_path}. "
            f"Do not create {', '.join(bad_examples)}, or any duplicate "
            f"{basename} outside {location}."
        )
    directory = rels[0].split("/", 1)[0]
    names = ", ".join(rel.rsplit("/", 1)[-1] for rel in rels)
    return (
        f"Resolved artifact directory: {common_root.rstrip('/')}/{directory}/. "
        f"Create only these files there: {names}. Do not create duplicates "
        "in any other artifact directory."
    )


_WEB_ARTIFACT_CATEGORY_HINTS = (
    ("pages", re.compile(r"(?i)\b(pages?|html\s+(?:pages?|files?)|page\s+files?)\b")),
    ("styles", re.compile(r"(?i)\b(css|styles?|stylesheets?)\b")),
    ("scripts", re.compile(r"(?i)\b(js|javascript|scripts?)\b")),
    ("data", re.compile(r"(?i)\b(json|data)\b")),
)


def _owned_relative_artifacts_from_plan_item(item):
    if not isinstance(item, dict):
        return []
    text = "\n".join(
        str(item.get(field, "") or "")
        for field in ("title", "description")
    )
    cue_re = re.compile(
        r"(?i)(?:\b("
        r"ownership|"
        r"own\s+files?|owns\s+files?|owned\s+files?|"
        r"own\s+only|owns\s+only|assigned\s+files?|"
        r"write\s+only|only\s+write|"
        r"edit\s+only|only\s+edit|"
        r"modify\s+only|only\s+modify|"
        r"update\s+only|only\s+update"
        r")\b\s*:?|\bowners?\s*:)"
    )
    rels = []
    seen = set()
    for line in text.splitlines():
        match = cue_re.search(line)
        if not match:
            continue
        fragment = line[match.end():].strip()
        sentence_cut = re.search(r"\.\s+[A-Z]", fragment)
        if sentence_cut:
            fragment = fragment[:sentence_cut.start() + 1]
        for rel_match in _RELATIVE_ARTIFACT_RE.finditer(fragment):
            rel = _normalize_request_relative_artifact(
                rel_match.group(1),
                allow_root=True,
            )
            if not rel:
                continue
            key = rel.lower()
            if key not in seen:
                rels.append(rel)
                seen.add(key)
        if rels:
            return rels
    return rels


def _filter_request_rels(rels, request_rels):
    request_keys = {
        rel.lower()
        for rel in (
            _normalize_request_relative_artifact(rel, allow_root=True)
            for rel in (request_rels or [])
        )
        if rel
    }
    filtered = []
    seen = set()
    for rel in rels or []:
        normalized = _normalize_request_relative_artifact(
            rel,
            allow_root=True,
        )
        if not normalized:
            continue
        key = normalized.lower()
        if request_keys and key not in request_keys:
            continue
        if key not in seen:
            filtered.append(normalized)
            seen.add(key)
    return filtered


def _direct_request_rels_for_plan_item(item, request_rels):
    if not isinstance(item, dict) or not request_rels:
        return []
    text = "\n".join(
        str(item.get(field, "") or "")
        for field in ("title", "description")
    )
    text = _strip_reference_inventory_sections(text)
    rels = [
        _normalize_request_relative_artifact(
            match.group(1),
            allow_root=True,
        )
        for match in _RELATIVE_ARTIFACT_RE.finditer(text)
    ]
    return _filter_request_rels(rels, request_rels)


def _relative_artifact_from_absolute_path(raw, common_root=""):
    path = str(raw or "").strip().replace("\\", "/").rstrip(".,;:")
    if not path:
        return ""
    root = str(common_root or "").strip().replace("\\", "/").rstrip("/")
    if root and path.startswith(f"{root}/"):
        return _normalize_request_relative_artifact(
            path[len(root) + 1:],
            allow_root=True,
        )
    parts = [part for part in path.split("/") if part]
    for index, part in enumerate(parts):
        if part.lower() in _WEB_ARTIFACT_DIRS and index + 1 < len(parts):
            return _normalize_relative_web_artifact("/".join(parts[index:]))
    if parts:
        return _normalize_request_relative_artifact(parts[-1], allow_root=True)
    return ""


def _relative_artifacts_from_plan_item(item, common_root=""):
    if not isinstance(item, dict):
        return []
    values = [
        item.get("title", ""),
        item.get("description", ""),
        item.get("output_path", ""),
    ]
    values.extend(_coerce_plan_array_field(item, "required_artifact_contains"))
    text = "\n".join(str(value or "") for value in values)
    text = _strip_reference_inventory_sections(text)
    rels = []
    seen = set()

    def add(rel):
        normalized = _normalize_request_relative_artifact(
            rel,
            allow_root=True,
        )
        if not normalized:
            return
        key = normalized.lower()
        if key not in seen:
            rels.append(normalized)
            seen.add(key)

    for match in _RELATIVE_ARTIFACT_RE.finditer(text):
        add(match.group(1))
    for match in _ABSOLUTE_ARTIFACT_RE.finditer(text):
        add(_relative_artifact_from_absolute_path(match.group(1), common_root))
    return rels


def _owned_request_rels_for_plan_item(item, request_rels):
    return _filter_request_rels(
        _owned_relative_artifacts_from_plan_item(item),
        request_rels,
    )


def _category_hints_for_plan_item(item):
    if not isinstance(item, dict):
        return set()
    title = str(item.get("title", "") or "")
    hints = {
        directory for directory, pattern in _WEB_ARTIFACT_CATEGORY_HINTS
        if pattern.search(title)
    }
    if hints:
        return hints
    description = str(item.get("description", "") or "")
    first_line = description.splitlines()[0] if description else ""
    return {
        directory for directory, pattern in _WEB_ARTIFACT_CATEGORY_HINTS
        if pattern.search(first_line)
    }


def _stem_request_rels_for_plan_item(item, request_rels):
    if not isinstance(item, dict) or not request_rels:
        return []
    text = f"{item.get('title', '')}\n{item.get('description', '')}".lower()
    stem_text = _ABSOLUTE_APP_PATH_RE.sub(" ", text)
    matched = []
    seen = set()
    for rel in request_rels:
        _directory, basename = _split_posix_path(rel)
        stem = basename.rsplit(".", 1)[0].lower()
        if not stem:
            continue
        basename_pattern = (
            rf"(?<![/\w.-]){re.escape(basename.lower())}"
            r"(?![/\w-]|\.(?=[a-z0-9_]))"
        )
        stem_pattern = rf"(?<![\w.-]){re.escape(stem)}(?![\w.-])"
        if re.search(basename_pattern, text) or re.search(stem_pattern, stem_text):
            key = rel.lower()
            if key not in seen:
                matched.append(rel)
                seen.add(key)
    return matched


def _request_rels_for_plan_item(item, request_rels):
    if not isinstance(item, dict) or not request_rels:
        return []
    owned = _owned_request_rels_for_plan_item(item, request_rels)
    if owned:
        return owned
    text = f"{item.get('title', '')}\n{item.get('description', '')}".lower()
    direct = _direct_request_rels_for_plan_item(item, request_rels)
    if direct:
        hinted_dirs = _category_hints_for_plan_item(item)
        if hinted_dirs:
            direct_dirs = {
                rel.split("/", 1)[0].lower()
                for rel in direct
                if "/" in rel
            }
            if (
                len(direct_dirs) > 1
                and re.search(
                    r"(?i)\b(assets?|artifacts?|bundle|companion)\b",
                    str(item.get("title", "") or ""),
                )
            ):
                return direct
            narrowed = [
                rel for rel in direct
                if "/" in rel and rel.split("/", 1)[0].lower() in hinted_dirs
            ]
            if narrowed:
                return narrowed
        return direct
    matched = _stem_request_rels_for_plan_item(item, request_rels)
    if matched:
        return matched

    for directory, pattern in _WEB_ARTIFACT_CATEGORY_HINTS:
        if not pattern.search(text):
            continue
        return [
            rel for rel in request_rels
            if rel.split("/", 1)[0].lower() == directory
        ]
    return []


def _single_request_rel_owner_hint_for_plan_item(
    item,
    request_rels,
    common_root="",
):
    """Return the one requested artifact this plan item appears to own.

    Local models often emit broad descriptions that mention neighboring files
    while the title still says "Create examples.py". In those cases the title
    is the stronger ownership signal; without this hint the directory-scoped
    task can survive alongside an exact-file auto task and clobber it later.
    """
    if not isinstance(item, dict) or not request_rels:
        return []

    def _single(rels):
        filtered = _filter_request_rels(rels, request_rels)
        return filtered if len(filtered) == 1 else []

    output_path = str(item.get("output_path", "") or "").strip()
    if output_path:
        output_rels = []
        output_rel = _relative_artifact_from_absolute_path(
            output_path,
            common_root,
        )
        if output_rel:
            output_rels.append(output_rel)
        normalized_output = _normalize_request_relative_artifact(
            output_path,
            allow_root=True,
        )
        if normalized_output:
            output_rels.append(normalized_output)
        single = _single(output_rels)
        if single:
            return single

    title = str(item.get("title", "") or "")
    if title:
        single = _single(_request_rels_for_plan_item(
            {"title": title, "description": ""},
            request_rels,
        ))
        if single:
            return single

    single = _single(_request_rels_for_plan_item(item, request_rels))
    if single:
        return single
    return []


def _normalize_relative_artifact_output_paths(
    plan,
    fallback_root="",
    request_rels=None,
):
    effective_request_rels = list(request_rels or []) or _plan_relative_artifacts(plan)
    refs_by_item = _refs_by_plan_item(plan)
    common_root = (
        _infer_common_plan_root(plan, refs_by_item)
        or _artifact_root_from_path(fallback_root)
    )
    if not common_root:
        return plan
    normalized = []
    changed = False
    for item in plan:
        if (
            not isinstance(item, dict)
            or not _plan_item_is_implementation(item)
            or _is_root_index_task(item)
            or _plan_item_is_navigation_link_integration(item)
        ):
            normalized.append(item)
            continue
        rels = _owned_request_rels_for_plan_item(
            item,
            effective_request_rels,
        )
        if not rels:
            rels = _relative_artifacts_from_title(item.get("title", ""))
        if rels:
            matched_rels = _stem_request_rels_for_plan_item(
                item, effective_request_rels)
            rel_dirs = {
                rel.split("/", 1)[0].lower()
                for rel in rels
                if "/" in rel
            }
            matched_by_basename = {}
            for rel in matched_rels:
                if "/" not in rel:
                    continue
                matched_by_basename.setdefault(
                    posixpath.basename(rel).lower(), []
                ).append(rel)
            # Titles from smaller planners often qualify only the first file:
            # ``styles/layout.css and widgets.css``.  If the explicit request
            # supplies exactly one structured match for that bare sibling in
            # the same artifact category, replace the bare token instead of
            # keeping both forms.  A mixed ``widgets.css`` +
            # ``styles/widgets.css`` set cannot resolve to a safe owner path.
            canonical_rels = []
            canonical_seen = set()
            for rel in rels:
                candidate = rel
                if "/" not in rel:
                    candidates = matched_by_basename.get(
                        posixpath.basename(rel).lower(), []
                    )
                    if len(candidates) == 1:
                        candidate_dir = candidates[0].split("/", 1)[0].lower()
                        if not rel_dirs or candidate_dir in rel_dirs:
                            candidate = candidates[0]
                key = candidate.lower()
                if key not in canonical_seen:
                    canonical_rels.append(candidate)
                    canonical_seen.add(key)
            rels = canonical_rels
            seen_rels = {rel.lower() for rel in rels}
            for rel in matched_rels:
                rel_dir = rel.split("/", 1)[0].lower()
                if rel.lower() in seen_rels:
                    continue
                if rel_dirs and rel_dir not in rel_dirs:
                    continue
                rels.append(rel)
                seen_rels.add(rel.lower())
        if not rels:
            rels = _request_rels_for_plan_item(item, effective_request_rels)
            if not rels:
                normalized.append(item)
                continue
        output_path = _output_path_from_plan_item(item)
        if not request_rels:
            output_rel = _relative_artifact_from_absolute_path(
                output_path, common_root)
            output_dir = (
                output_rel.split("/", 1)[0].lower()
                if "/" in output_rel else ""
            )
            if output_dir in _WEB_ARTIFACT_DIRS:
                output_name = posixpath.basename(output_rel).lower()
                anchored_rels = []
                anchored_seen = set()
                for rel in rels:
                    candidate = rel
                    if (
                        "/" not in rel
                        and posixpath.basename(rel).lower() == output_name
                    ):
                        candidate = output_rel
                    key = candidate.lower()
                    if key not in anchored_seen:
                        anchored_rels.append(candidate)
                        anchored_seen.add(key)
                rels = anchored_rels
        target_path = _relative_artifact_target_output_path(common_root, rels)
        if not target_path:
            normalized.append(item)
            continue
        if not _plan_output_path_needs_relative_rewrite(
            output_path,
            common_root,
            target_path,
        ):
            normalized.append(item)
            continue
        item = dict(item)
        item["output_path"] = target_path
        guard = _relative_artifact_guard(common_root, rels, target_path)
        description = str(item.get("description", "") or "").rstrip()
        if guard not in description:
            item["description"] = f"{description}\n\n{guard}" if description else guard
        normalized.append(item)
        changed = True
    if changed:
        log.warning(
            "ORCH create_task_plan normalized relative artifact output paths "
            "to common site root=%s",
            common_root,
        )
    return normalized


def _raw_plan_artifact_refs(item):
    """Return raw path refs as (raw, directory, basename, kind).

    Model-generated plans sometimes say "Create app.js at /opt/app/codex/foo"
    where the raw path is a directory and the file name lives in the title.
    Keep the raw text so a normalization pass can rewrite the description
    without losing the agent-facing `/opt/app/...` path style.
    """
    title_names = _artifact_names_from_title(item.get("title", ""))
    text = str(item.get("description", "") or "")
    refs = []
    seen = set()
    for match in _ABSOLUTE_ARTIFACT_RE.finditer(text):
        raw = match.group(1).rstrip(".,")
        directory, basename = raw.rsplit("/", 1)
        key = (raw, directory, basename.lower(), "file")
        if key not in seen:
            refs.append((raw, directory.rstrip("/"), basename.lower(), "file"))
            seen.add(key)
    if title_names:
        for match in _ABSOLUTE_APP_PATH_RE.finditer(text):
            raw = match.group(1).rstrip(".,")
            if _ABSOLUTE_ARTIFACT_RE.fullmatch(raw):
                continue
            directory = raw.rstrip("/")
            for basename in title_names:
                key = (raw, directory, basename, "dir")
                if key not in seen:
                    refs.append((raw, directory, basename, "dir"))
                    seen.add(key)
    return refs


def _normalize_plan_artifact_dirs(plan, fallback_root="", request_rels=None):
    """Repair single-task path drift inside a generated task plan.

    If most implementation artifacts in a plan target one directory, but one
    exact-file task points at another `/opt/app/...` directory, rewrite the
    outlier to the common directory. This catches local-model path drift such
    as writing `app.js` under `/opt/app/codex/orchestrator_must` while
    `index.html` and `style.css` target the requested smoke-test directory.
    """
    if not isinstance(plan, list):
        return plan
    plan = _normalize_output_paths_to_fallback_root(
        plan,
        fallback_root=fallback_root,
        request_rels=request_rels,
    )
    dir_counts = {}
    refs_by_item = []
    for item in plan:
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            refs_by_item.append([])
            continue
        refs = _raw_plan_artifact_refs(item)
        refs_by_item.append(refs)
        for _raw, directory, _basename, _kind in refs:
            dir_counts[directory] = dir_counts.get(directory, 0) + 1

    if not dir_counts:
        plan = _normalize_relative_artifact_output_paths(
            plan,
            fallback_root=fallback_root,
            request_rels=request_rels,
        )
        return _normalize_root_index_output_paths(
            plan,
            _refs_by_plan_item(plan),
            fallback_root=fallback_root,
        )
    multi_web_root = _multi_web_artifact_root(refs_by_item)
    if multi_web_root:
        log.warning(
            "ORCH create_task_plan detected multi-directory web artifact "
            "root=%s; preserving artifact subdirectories",
            multi_web_root,
        )
        plan = _normalize_relative_artifact_output_paths(
            plan,
            fallback_root=fallback_root,
            request_rels=request_rels,
        )
        return _normalize_root_index_output_paths(
            plan,
            _refs_by_plan_item(plan),
            fallback_root=fallback_root,
        )
    common_dir, common_count = max(dir_counts.items(), key=lambda kv: kv[1])
    if common_count < 2:
        plan = _normalize_relative_artifact_output_paths(
            plan,
            fallback_root=fallback_root,
            request_rels=request_rels,
        )
        return _normalize_root_index_output_paths(
            plan,
            _refs_by_plan_item(plan),
            fallback_root=fallback_root,
        )

    changed = False
    normalized = []
    for item, refs in zip(plan, refs_by_item):
        if not isinstance(item, dict):
            normalized.append(item)
            continue
        title_names = _artifact_names_from_title(item.get("title", ""))
        description = str(item.get("description", "") or "")
        new_description = description
        for raw, directory, basename, kind in refs:
            if directory == common_dir or basename not in title_names:
                continue
            replacement = (
                f"{common_dir}/{basename}" if kind == "file" else common_dir
            )
            new_description = new_description.replace(raw, replacement)
        if new_description != description:
            item = dict(item)
            item["description"] = new_description
            changed = True
        normalized.append(item)
    if changed:
        log.warning(
            "ORCH create_task_plan normalized implementation path drift "
            "to common artifact dir=%s",
            common_dir,
        )
    normalized = _normalize_relative_artifact_output_paths(
        normalized,
        fallback_root=fallback_root,
        request_rels=request_rels,
    )
    return _normalize_root_index_output_paths(
        normalized,
        _refs_by_plan_item(normalized),
        fallback_root=fallback_root,
    )


def _unique_plan_item_id(plan, base):
    existing = {
        str(item.get("id", ""))
        for item in plan
        if isinstance(item, dict)
    }
    candidate = base
    suffix = 2
    while candidate in existing:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def _artifact_task_id_suffix(rel):
    suffix = re.sub(r"[^a-z0-9]+", "-", str(rel or "").lower()).strip("-")
    return suffix or "artifact"


def _existing_static_site_rels(common_root, directory, suffixes):
    root = str(common_root or "").rstrip("/")
    if not root:
        return []
    directory = str(directory or "").strip("/\\")
    if not directory:
        return []
    host_dir = _normalize_expected_path(f"{root}/{directory}")
    if not host_dir or not os.path.isdir(host_dir):
        return []
    rels = []
    try:
        names = sorted(os.listdir(host_dir), key=str.lower)
    except OSError:
        return []
    suffixes = tuple(str(s).lower() for s in suffixes)
    for name in names:
        if not name or name.startswith("."):
            continue
        path = os.path.join(host_dir, name)
        if not os.path.isfile(path) or not name.lower().endswith(suffixes):
            continue
        rels.append(f"{directory}/{name}")
    return rels


def _request_rel_exists(common_root, rel):
    root = str(common_root or "").rstrip("/")
    normalized = _normalize_request_relative_artifact(rel, allow_root=True)
    if not root or not normalized:
        return False
    host_path = _normalize_expected_path(f"{root}/{normalized}")
    return bool(host_path and os.path.isfile(host_path))


def _filter_existing_request_rels(common_root, rels):
    root = str(common_root or "").rstrip("/")
    root_host = _normalize_expected_path(root) if root else ""
    enforce_existence = bool(root_host and os.path.isdir(root_host))
    existing = []
    seen = set()
    for rel in rels or []:
        normalized = _normalize_request_relative_artifact(rel, allow_root=True)
        if not normalized:
            continue
        key = normalized.lower()
        if key in seen:
            continue
        if enforce_existence and not _request_rel_exists(common_root, normalized):
            continue
        existing.append(normalized)
        seen.add(key)
    return existing


def _page_repair_reference_contract(page_rels, request_rels, common_root=""):
    normalized = []
    seen = set()
    seed_rels = (
        list(request_rels or [])
        + list(page_rels or [])
        + _existing_static_site_rels(common_root, "pages", (".html", ".htm"))
        + _existing_static_site_rels(common_root, "styles", (".css",))
        + _existing_static_site_rels(common_root, "scripts", (".js", ".mjs"))
    )
    for rel in seed_rels:
        normalized_rel = _normalize_request_relative_artifact(
            rel,
            allow_root=True,
        )
        if not normalized_rel:
            continue
        key = normalized_rel.lower()
        if key not in seen:
            normalized.append(normalized_rel)
            seen.add(key)

    def refs_for(prefix, suffix=""):
        return [
            rel for rel in normalized
            if rel.lower().startswith(prefix)
            and (not suffix or rel.lower().endswith(suffix))
        ]

    page_links = sorted({
        rel.rsplit("/", 1)[-1]
        for rel in refs_for("pages/", ".html")
    })
    style_refs = sorted(f"../{rel}" for rel in refs_for("styles/"))
    script_refs = sorted(f"../{rel}" for rel in refs_for("scripts/"))
    lines = [
        "Local reference contract:",
        "- Required return link: ../index.html.",
    ]
    if page_links:
        lines.append(
            "- Same-folder page links may use only: "
            + ", ".join(page_links)
            + "."
        )
    if style_refs:
        lines.append(
            "- Stylesheet href values may use only: "
            + ", ".join(style_refs)
            + "."
        )
    else:
        lines.append("- Do not add stylesheet links unless the target file exists.")
    if script_refs:
        lines.append(
            "- Script src values may use only: "
            + ", ".join(script_refs)
            + "."
        )
    else:
        lines.append("- Do not add script tags unless the target file exists.")
    lines.extend([
        "- Delete any other local href/src instead of inventing a file.",
        "- Do not use extensionless local href values such as href=\"settings\"; "
        "use the exact existing .html filename.",
        "- Delete local image/media/font/favicons too unless the target file "
        "is in the expected list; use HTML/CSS placeholders instead.",
        "- Never reference ../assets/, ../styles/app.css, ../styles/styles.css, "
        "../styles/site.css, ../scripts/site.js, page-specific CSS, "
        "page-specific JS, or local CSS url(...) assets unless that exact "
        "file is in the expected list.",
    ])
    return "\n".join(lines)


def _static_site_repair_task_description(
    common_root,
    rel,
    request_rels,
    request_text="",
):
    filename = str(rel or "").rsplit("/", 1)[-1]
    standard_contract = _standard_web_artifact_contract_description(
        rel,
        request_rels,
        request_text,
    )
    request_excerpt = _artifact_request_excerpt(request_text, rel)
    exact_contract = (
        "Exact request excerpt for this file:\n"
        f"{request_excerpt}\n\n"
        if request_excerpt else ""
    )
    reference_contract = _page_repair_reference_contract(
        [rel],
        request_rels,
        common_root,
    )
    return (
        f"Repair exactly this existing static-site file inside "
        f"{common_root}:\n- {rel}\n\n"
        "Fix broken local href/src/link/script/url references so every "
        "local reference resolves when index.html is opened directly from "
        "disk. Prefer changing this file to reference an existing "
        "stylesheet/script/data file; do not create extra files, summary "
        "sidecars, duplicate indexes, or temporary artifacts.\n\n"
        "Use only normal direct-disk static-site patterns: relative links, "
        "normal stylesheets, and deferred non-module scripts. Do not use "
        "fetch(), XMLHttpRequest, dynamic import(), service workers, or "
        "module scripts for local files. Do not reference local "
        "image/media/font assets unless those exact files are already "
        "present or are owned expected outputs.\n\n"
        f"{exact_contract}"
        f"{reference_contract}\n\n"
        f"{standard_contract}"
        f"Resolved artifact path: {common_root.rstrip('/')}/{rel}. "
        f"Edit only this file: {filename}."
    )


def _request_rel_group_covered(
    plan,
    common_root,
    directory,
    rels,
    allow_directory_coverage=True,
    ignored_gate_ids=None,
):
    target_dir = f"{common_root.rstrip('/')}/{directory}/"
    root_index_target = f"{common_root.rstrip('/')}/index.html"
    rels_are_only_root_index = bool(rels) and all(
        str(rel).lower() == "index.html" for rel in rels)
    target_files = {
        f"{common_root.rstrip('/')}/{rel}".rstrip("/")
        for rel in rels
    }
    canonical_target_files = {
        canonical for canonical in (
            _canonical_expected_artifact_path(path)
            for path in target_files
        )
        if canonical
    }
    for item in plan:
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            continue
        if _plan_item_depends_on_any(
            item, ignored_gate_ids or {"auto-index-integration"}):
            continue
        output_path = _output_path_from_plan_item(item).replace("\\", "/").rstrip("/")
        if output_path == root_index_target and not rels_are_only_root_index:
            continue
        expected_paths = _expected_artifact_paths_for_plan_item(item)
        if output_path:
            canonical_output = _canonical_expected_artifact_path(output_path)
            if allow_directory_coverage and output_path == target_dir.rstrip("/"):
                return True
            if (
                output_path in {path.rstrip("/") for path in target_files}
                or canonical_output in canonical_target_files
            ):
                return True
        if expected_paths and expected_paths.intersection(canonical_target_files):
            return True
    return False


def _repair_request_rels_from_plan(plan, request_rels=None):
    """Find explicit broken-ref repair targets the model may type as explore."""
    if not isinstance(plan, list):
        return []
    allowed = {
        rel.lower(): rel
        for rel in (
            _normalize_request_relative_artifact(rel, allow_root=True)
            for rel in (request_rels or [])
        )
        if rel
    }
    rels = []
    seen = set()

    def add_rel(raw, *, bypass_allowed=False):
        rel = (
            _relative_artifact_from_absolute_path(raw)
            or _normalize_request_relative_artifact(raw, allow_root=True)
        )
        if not rel:
            return
        if allowed and not bypass_allowed and rel.lower() not in allowed:
            return
        key = rel.lower()
        if key in seen:
            return
        rels.append(allowed.get(key, rel))
        seen.add(key)

    for item in plan:
        if not isinstance(item, dict):
            continue
        text = "\n".join(
            str(item.get(field, "") or "")
            for field in ("title", "description", "output_path", "task_type")
        )
        text = _strip_reference_inventory_sections(text)
        if not re.search(
            r"(?i)\b(fix|repair|broken|missing\s+local|href/src|"
            r"local\s+(?:file\s+)?refs?)\b",
            text,
        ):
            continue
        for line in text.splitlines():
            match = re.match(
                r"^\s*(?:[-*]|\d+[.)])?\s*"
                r"((?:pages|styles|scripts|data|assets|css|js|img|images)/"
                r"[^:\s]+)\s*:",
                line,
                re.IGNORECASE,
            )
            if match:
                if re.search(
                    r"(?i)\b(fix|repair|broken|missing\s+local|href/src|"
                    r"local\s+(?:file\s+)?refs?)\b",
                    line,
                ):
                    add_rel(match.group(1), bypass_allowed=True)
                else:
                    add_rel(match.group(1))
                continue
            match = re.search(
                r"(?i)\b(?:fix|repair)\b[^.\n:]*?\b"
                r"((?:pages|styles|scripts|data|assets|css|js|img|images)/"
                r"[A-Za-z0-9_.-]+)",
                line,
            )
            if match:
                add_rel(match.group(1), bypass_allowed=True)
        candidates = []
        for match in _RELATIVE_ARTIFACT_RE.finditer(text):
            candidates.append(match.group(1))
        for match in _ABSOLUTE_ARTIFACT_RE.finditer(text):
            candidates.append(match.group(1))
        for raw in candidates:
            add_rel(raw)
    return rels


def _plan_item_depends_on_synthetic_index_gate(item):
    return _plan_item_depends_on_any(item, {"auto-index-integration"})


def _plan_item_depends_on_any(item, target_ids):
    targets = {str(item) for item in (target_ids or []) if str(item)}
    if not targets:
        return False
    return "auto-index-integration" in {
        str(dep) for dep in _coerce_plan_array_field(item, "depends_on")
    } or bool(targets.intersection(
        str(dep) for dep in _coerce_plan_array_field(item, "depends_on")
    ))


def _plan_item_depends_on(plan, start_id, target_id):
    start_id = str(start_id or "")
    target_id = str(target_id or "")
    if not start_id or not target_id:
        return False
    graph = {}
    for item in plan:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        if not item_id:
            continue
        graph[item_id] = [
            str(dep) for dep in _coerce_plan_array_field(item, "depends_on")
            if str(dep)
        ]
    stack = list(graph.get(start_id, []))
    seen = set()
    while stack:
        dep = stack.pop()
        if dep == target_id:
            return True
        if dep in seen:
            continue
        seen.add(dep)
        stack.extend(graph.get(dep, []))
    return False


def _acyclic_dependency_ids(plan, owner_id, dependency_ids):
    owner_id = str(owner_id or "")
    filtered = []
    for dep in dependency_ids:
        dep_id = str(dep or "")
        if not dep_id or dep_id == owner_id:
            continue
        if _plan_item_depends_on(plan, dep_id, owner_id):
            continue
        filtered.append(dep_id)
    return filtered


def _index_required_refs(request_rels=None):
    refs = []
    seen = set()
    explicit_request_rels = request_rels is not None
    flat_page_stems = {
        rel.rsplit(".", 1)[0].lower()
        for rel in (
            _normalize_request_relative_artifact(raw, allow_root=True)
            for raw in (request_rels or [])
        )
        if rel and "/" not in rel and rel.lower().endswith((".html", ".htm"))
        and rel.lower() != "index.html"
    }
    for raw in request_rels or []:
        rel = _normalize_request_relative_artifact(raw, allow_root=True)
        if not rel or rel.lower() == "index.html":
            continue
        if "/" not in rel and rel.lower().endswith((".css", ".js", ".mjs")):
            stem = rel.rsplit(".", 1)[0].lower()
            if stem in flat_page_stems:
                continue
        if "/" in rel:
            category = rel.split("/", 1)[0].lower()
            if category not in {"pages", "styles", "scripts"}:
                continue
        elif rel.lower().endswith(".html"):
            category = "pages"
        elif rel.lower().endswith((".css",)):
            category = "styles"
        elif rel.lower().endswith((".js", ".mjs")):
            category = "scripts"
        else:
            continue
        key = rel.lower()
        if key not in seen:
            refs.append(rel)
            seen.add(key)
    if refs:
        return refs
    if explicit_request_rels:
        return []
    return list(_DEFAULT_STATIC_SITE_INDEX_REFS)


def _artifact_requirement_sections(contract_text, basename):
    text = _strip_reference_inventory_sections(str(contract_text or ""))
    if not text or not basename:
        return []
    lines = text.splitlines()
    sections = []
    basename_lower = basename.lower()
    for index, line in enumerate(lines):
        line_lower = line.lower()
        if basename_lower not in line_lower:
            continue
        header = _REQUEST_ARTIFACT_HEADER_RE.search(line)
        if header:
            header_name = header.group("name").replace("\\", "/").lower()
            if header_name.rsplit("/", 1)[-1] != basename_lower:
                continue
        elif not re.search(
            r"(?i)\b"
            + re.escape(basename)
            + r"\b\s+(?:file|artifact|page|stylesheet|script)?\s*must\b|"
            r"\bthe\s+new\s+"
            + re.escape(basename)
            + r"\s+file\s+must\b",
            line,
        ):
            continue
        collected = [line]
        saw_detail = bool(line.strip())
        for next_line in lines[index + 1:index + 45]:
            stripped = next_line.strip()
            stripped_lower = stripped.lower()
            if (
                saw_detail
                and not stripped
            ):
                break
            if (
                saw_detail
                and (
                    (
                        _REQUEST_ARTIFACT_HEADER_RE.search(stripped)
                        and _REQUEST_ARTIFACT_HEADER_RE.search(stripped)
                        .group("name").replace("\\", "/").lower()
                        .rsplit("/", 1)[-1] != basename_lower
                    )
                    or (
                        re.search(
                            r"(?i)\b(?:the\s+new\s+)?[A-Za-z0-9_.-]+\.(?:html?|css|js|mjs|json|py|toml|yml|yaml|svg|txt|md)\s+file\s+must\b",
                            stripped,
                        )
                        and basename_lower not in stripped_lower
                    )
                )
            ):
                break
            if (
                saw_detail
                and re.search(r"(?i)\b(?:file\s+must|use\s+a\s+task\s+plan|after\s+writing|final\s+answer|stop\s+condition)\b", stripped)
                and basename_lower not in stripped_lower
            ):
                break
            if stripped:
                saw_detail = True
            collected.append(next_line)
        sections.append("\n".join(collected))
    return sections


def _explicit_js_api_refs_from_text(contract_text):
    text = str(contract_text or "")
    if not text:
        return []
    refs = []
    seen = set()

    def add(value):
        key = value.lower()
        if key not in seen:
            seen.add(key)
            refs.append(value)

    def is_negated(start):
        prefix = text[max(0, start - 48):start].lower()
        return bool(re.search(
            r"(?:\bdo\s+not\b|\bdon't\b|\bnever\b|\bwithout\b|\bavoid\b|\bno\b)"
            r"[\s`'\"()./-]{0,24}$",
            prefix,
        ))

    for marker in (
        "addEventListener",
        "querySelector",
        "querySelectorAll",
        "DOMContentLoaded",
        "createElement",
        "appendChild",
        "classList",
        "localStorage",
        "preventDefault",
        "requestAnimationFrame",
        "getContext",
    ):
        for match in re.finditer(re.escape(marker), text, re.IGNORECASE):
            if not is_negated(match.start()):
                add(marker)
                break
    return refs


def _artifact_required_refs_from_request_text(
    contract_text,
    rel,
    *,
    scope_to_artifact_sections=False,
):
    normalized = _normalize_request_relative_artifact(rel, allow_root=True)
    if not normalized:
        return []
    basename = normalized.rsplit("/", 1)[-1]
    stem, dot, ext = basename.rpartition(".")
    if not dot:
        return []
    ext = ext.lower()
    refs = []

    def add(value):
        value = str(value or "").strip()
        if value and value not in refs:
            refs.append(value)

    def add_element_id(element_id):
        element_id = str(element_id or "").strip().strip("`'\"")
        if not element_id or element_id.lower() in {"a", "an", "and", "or", "the", "with"}:
            return
        if ext == "css":
            add(f"#{element_id}")
        elif ext in {"html", "htm"}:
            add(f'id="{element_id}"')
        else:
            add(element_id)

    def add_literal(value):
        value = str(value or "").strip().strip("`'\"")
        value = re.split(
            r"(?i)\s+\band\s+(?:add|set|keep|remove|toggle|apply|then)\b",
            value,
            maxsplit=1,
        )[0]
        value = re.sub(r"\s+", " ", value).strip()
        value = re.sub(r"(?i)\s+in\s+lowercase\s*$", "", value).strip()
        if 1 <= len(value) <= 120:
            add(value)

    sections = _artifact_requirement_sections(contract_text, basename)
    if ext in {"js", "mjs"}:
        js_api_source = (
            "\n".join(sections)
            if scope_to_artifact_sections and sections
            else contract_text
        )
        for marker in _explicit_js_api_refs_from_text(js_api_source):
            add(marker)

    for section in sections:
        if re.search(r"(?i)\bdata\s+favicon\b|href\s*=\s*['\"]data:,", section):
            add("data:,")
        if ext in {"js", "mjs"} and re.search(r"\bDOMContentLoaded\b", section):
            add("DOMContentLoaded")
        for match in re.finditer(r"(?<![\w-])#([A-Za-z][\w:-]*)", section):
            add_element_id(match.group(1))
        for match in re.finditer(
            r"""(?i)\bid(?:\s+(?:of|named|called))?\s*(?:=|:)?\s*[`'"]?([A-Za-z][\w:-]*)[`'"]?""",
            section,
        ):
            add_element_id(match.group(1))
        if ext == "css":
            for match in re.finditer(
                r"(?<![\w-])((?:\.[A-Za-z_][\w-]*){2,})",
                section,
            ):
                add(match.group(1))
            for match in re.finditer(r"(?<![\w-])\.([A-Za-z_][\w-]*)", section):
                add(f".{match.group(1)}")
            if re.search(
                r"(?i)(?:\bbody\b.*\bbackground\b|\bbackground\b.*\bbody\b)",
                section,
            ):
                add("body")
                add("background")
                for match in re.finditer(
                    r"(?i)#[0-9a-f]{3}(?:[0-9a-f]{3})?(?:[0-9a-f]{2})?\b",
                    section,
                ):
                    add(match.group(0))
        if ext in {"html", "htm"}:
            tag_section = html.unescape(section)
            for match in re.finditer(
                r"(?is)<h[1-6]\b[^>]*>(.*?)</h[1-6]>",
                tag_section,
            ):
                literal = re.sub(r"(?is)<[^>]+>", "", match.group(1) or "")
                add_literal(literal)
            for match in re.finditer(
                r"(?i)\b(?:title|h1|heading|label|text)\b"
                r"(?:\s+(?:and|or)\s+(?:title|h1|heading|label|text))*"
                r"\s+(?:must\s+be|should\s+be|is\s+exactly|exactly)\s+([^,.;\n]+)",
                section,
            ):
                add_literal(match.group(1))
        if ext in {"js", "mjs"}:
            for match in re.finditer(
                r"""(?i)\b(?:textContent|innerText|innerHTML|value)\b\s*(?:=|to|as)\s*[`'"]?([^`'".,;\n]+)""",
                section,
            ):
                add_literal(match.group(1))
            for match in re.finditer(
                r"""(?i)\bwindow\.([A-Za-z_$][\w$]*)\s*=""",
                section,
            ):
                add(f"window.{match.group(1)}")
            if re.search(r"(?i)\b(?:add\s+class|classList)\b", section):
                add("classList")
                for match in re.finditer(
                    r"(?i)\bclass\s+[`'\"]?([A-Za-z_][\w-]*)[`'\"]?",
                    section,
                ):
                    add(match.group(1))
        if ext in {"md", "txt"}:
            for match in re.finditer(
                r"(?i)\b(?:heading|title)\s+(?:must\s+be|should\s+be|exactly)\s+([^.;\n]+)",
                section,
            ):
                add_literal(match.group(1))
            for match in re.finditer(
                r"""(?i)\b(?:include|contain|have)\s+(?:the\s+)?title\s+[`'"]([^`'"]+)[`'"]""",
                section,
            ):
                add_literal(match.group(1))
        if ext == "json":
            for match in re.finditer(
                r"(?i)\bJSON\s+object\s+with\s+status\s+([A-Za-z0-9_.:-]+)",
                section,
            ):
                add('"status"')
                add_literal(match.group(1))
            for match in re.finditer(
                r"(?i)\bfiles\s+(\d+)\b",
                section,
            ):
                add('"files"')
                add_literal(match.group(1))
        if ext in {"html", "htm"}:
            for match in _RELATIVE_ARTIFACT_RE.finditer(section):
                candidate = _normalize_request_relative_artifact(
                    match.group(1), allow_root=True)
                if not candidate:
                    continue
                candidate_base = candidate.rsplit("/", 1)[-1]
                candidate_stem = candidate_base.rsplit(".", 1)[0].lower()
                candidate_ext = candidate_base.rsplit(".", 1)[-1].lower()
                if (
                    candidate_base != basename
                    and (
                        candidate_ext in {"css", "js", "mjs"}
                        or candidate_stem == stem.lower()
                    )
                ):
                    add(candidate_base)
            for match in re.finditer(
                r"(?<![\w.-])(?:\.\./)+"
                r"((?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+"
                r"\.(?:html|htm|css|js|mjs))",
                section,
                re.IGNORECASE,
            ):
                candidate = _normalize_request_relative_artifact(
                    match.group(1), allow_root=True)
                if not candidate:
                    continue
                candidate_base = candidate.rsplit("/", 1)[-1]
                candidate_ext = candidate_base.rsplit(".", 1)[-1].lower()
                if candidate_base != basename and candidate_ext in {
                    "html", "htm", "css", "js", "mjs"
                }:
                    add(candidate_base)
    return refs


def _standard_web_artifact_required_contains(
    rel,
    request_rels=None,
    request_text="",
):
    normalized = _normalize_request_relative_artifact(rel, allow_root=True)
    if not normalized:
        return []
    request = [
        item for item in (
            _normalize_request_relative_artifact(raw, allow_root=True)
            for raw in (request_rels or [])
        )
        if item
    ]
    basename = normalized.rsplit("/", 1)[-1]
    stem, dot, ext = basename.rpartition(".")
    if not dot:
        return []
    ext = ext.lower()
    lower_stem = stem.lower()
    lower_request = str(request_text or "").lower()
    required = []

    def add(value):
        if value and value not in required:
            required.append(value)

    def request_needs_canvas_counter_script():
        if ext not in {"js", "mjs"}:
            return False
        script_name = basename.lower()
        plausible_script = (
            script_name in {"app.js", "main.js", "script.js", "particles.js"}
            or "particle" in lower_stem
            or "canvas" in lower_stem
        )
        if not plausible_script:
            return False
        if "particle-canvas" in lower_request:
            return True
        return bool(
            "counter" in lower_request
            and re.search(r"\b(?:canvas|particle|animat(?:e|ed|ing|ion)?)\b", lower_request)
        )

    def request_needs_task_board_contract():
        return bool(
            re.search(r"\btask\s+(?:board|list|manager|cards?)\b", lower_request)
            or (
                "task-card" in lower_request
                and re.search(r"\b(?:add|create|interactive|button)\b", lower_request)
            )
        )

    same_stem = [
        item for item in request
        if item.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower() == lower_stem
    ]
    request_js_count = len([
        item for item in request
        if item.lower().endswith((".js", ".mjs"))
    ])
    dedicated_particle_script = any(
        item.lower() == "scripts/particles.js"
        or item.rsplit("/", 1)[-1].lower() == "particles.js"
        for item in request
    )
    if ext in {"html", "htm"}:
        if "/" not in normalized:
            add("data:,")
        if "/" not in normalized:
            for item in same_stem:
                item_lower = item.lower()
                if item_lower.endswith((".css", ".js", ".mjs")):
                    add(item.rsplit("/", 1)[-1])
        for marker in _artifact_required_refs_from_request_text(
            request_text, normalized):
            add(marker)
        if request_needs_task_board_contract():
            for marker in (
                'id="task-list"',
                'id="new-task-input"',
                'id="add-task-btn"',
            ):
                add(marker)
    elif ext == "css":
        for marker in _artifact_required_refs_from_request_text(
            request_text, normalized):
            add(marker)
        if request_needs_task_board_contract():
            for marker in (
                "#task-list",
                "grid-template-columns",
                ".task-card",
                "#new-task-input",
                "#add-task-btn",
            ):
                add(marker)
    elif ext in {"js", "mjs"}:
        for marker in _artifact_required_refs_from_request_text(
            request_text,
            normalized,
            scope_to_artifact_sections=request_js_count > 1,
        ):
            add(marker)
        if request_needs_task_board_contract():
            for marker in (
                "#task-list",
                "new-task-input",
                "add-task-btn",
                "task-card",
            ):
                add(marker)
        if (
            request_needs_canvas_counter_script()
            and (
                not dedicated_particle_script
                or basename.lower() == "particles.js"
                or "particle" in lower_stem
                or "canvas" in lower_stem
            )
        ):
            for marker in (
                "particle-canvas",
                "counter",
                "requestAnimationFrame",
                "getContext",
            ):
                add(marker)
    elif ext in {"json", "md", "txt"}:
        for marker in _artifact_required_refs_from_request_text(
            request_text, normalized):
            add(marker)
    return required


def _standard_web_artifact_contract_description(
    rel,
    request_rels=None,
    request_text="",
):
    required = _standard_web_artifact_required_contains(
        rel, request_rels, request_text)
    if not required:
        return ""
    normalized = _normalize_request_relative_artifact(rel, allow_root=True)
    basename = normalized.rsplit("/", 1)[-1] if normalized else ""
    stem, dot, ext = basename.rpartition(".")
    if not dot:
        return ""
    lines = []
    if ext.lower() in {"html", "htm"}:
        if "data:," in required:
            lines.append(
                '- Include `<link rel="icon" href="data:,">` in the head.'
            )
        companions = [
            item for item in required
            if item.lower().endswith((".css", ".js", ".mjs"))
        ]
        if companions:
            lines.append(
                "- Reference exactly these companion file(s): "
                + ", ".join(companions) + "."
            )
        markers = [
            item for item in required
            if item not in companions and item != "data:,"
        ]
        id_markers = []
        text_markers = []
        for item in markers:
            item_text = str(item or "")
            explicit_id = re.match(
                r"""^id\s*=\s*["']([A-Za-z][A-Za-z0-9_-]*)["']$""",
                item_text,
            )
            if explicit_id:
                marker = explicit_id.group(1)
                if marker not in id_markers:
                    id_markers.append(marker)
                continue
            if re.match(r"^[A-Za-z][A-Za-z0-9_-]*$", item_text):
                if item_text not in id_markers:
                    id_markers.append(item_text)
                continue
            text_markers.append(item)
        if id_markers:
            lines.append(
                "- Include elements with these exact id attributes: "
                + ", ".join(f'id="{marker}"' for marker in id_markers)
                + "."
            )
        markers = text_markers
        if markers:
            lines.append(
                "- Include exact elements/hooks/text containing: "
                + ", ".join(markers) + "."
            )
    elif ext.lower() == "css":
        colors = [
            item for item in required
            if re.match(r"(?i)^#[0-9a-f]{3}(?:[0-9a-f]{3})?(?:[0-9a-f]{2})?$", item)
        ]
        if "body" in required and "background" in required and colors:
            lines.append(
                "- Set the body background property to "
                + ", ".join(colors)
                + "; do not use the color value as a CSS selector."
            )
        selectors = [
            item for item in required
            if item not in {"body", "background"} and item not in colors
        ]
        if selectors:
            lines.append(
                "- Style the exact selectors: "
                + ", ".join(selectors) + "."
            )
    elif ext.lower() in {"js", "mjs"}:
        if "DOMContentLoaded" in required:
            lines.append(
                "- Use DOMContentLoaded or an equivalent DOM-ready guard."
            )
        markers = [item for item in required if item != "DOMContentLoaded"]
        if markers:
            lines.append(
                "- Populate or update the elements containing: "
                + ", ".join(markers) + "."
            )
        if "counter" in required and "requestAnimationFrame" in required:
            lines.append(
                "- If a visible counter is requested with animation, update "
                "the counter's textContent or innerText inside the "
                "requestAnimationFrame loop from a changing frame, tick, or "
                "time value; do not set it only to a static particle count "
                "or array length."
            )
    elif ext.lower() == "json":
        lines.append(
            "- Write valid JSON containing: "
            + ", ".join(required) + "."
        )
    elif ext.lower() in {"md", "txt"}:
        lines.append(
            "- Include exact text containing: "
            + ", ".join(required) + "."
        )
    if not lines:
        return ""
    return "Artifact content contract:\n" + "\n".join(lines) + "\n\n"


def _artifact_request_excerpt(contract_text, rel):
    normalized = _normalize_request_relative_artifact(rel, allow_root=True)
    if not normalized:
        return ""
    basename = normalized.rsplit("/", 1)[-1]
    sections = _artifact_requirement_sections(contract_text, basename)
    if not sections:
        return ""
    excerpt = re.sub(r"\s+", " ", sections[0]).strip()
    if len(excerpt) > 700:
        excerpt = excerpt[:697].rstrip() + "..."
    return excerpt


def _coding_artifact_global_contract(contract_text, rel):
    normalized = _normalize_request_relative_artifact(rel, allow_root=True)
    if not normalized or not normalized.lower().endswith((".py", ".pyi")):
        return ""
    text = str(contract_text or "")
    safety_requested = (
        "eval/exec/compile" in text.lower()
        or "eval(), exec(), compile()" in text.lower()
        or re.search(
            r"(?i)\b(?:without using|do not use|don't use|never use|avoid|no use of)\b"
            r"[^.\n]{0,100}\b(?:eval|exec|compile)\b",
            text,
        )
    )
    parser_requested = bool(re.search(
        r"(?i)\b(evaluate_expression|expression\s+parser|recursive-?descent|"
        r"tokeni[sz]e|sqrt\()\b",
        text,
    ))
    if not safety_requested and not parser_requested:
        return ""
    lines = ["Global Python safety contract from the request:"]
    if safety_requested:
        lines.extend([
            "- Do not call eval(), exec(), or compile() in this Python file.",
            "- Do not reimplement expression evaluation with an eval-like shortcut; "
            "reuse the package's safe parser/core function when this file needs "
            "evaluation behavior.",
        ])
    if parser_requested:
        lines.extend([
            "- Do not define custom calculator exception classes such as "
            "`CalculatorError`; raise Python's built-in ValueError for malformed "
            "expressions and built-in ZeroDivisionError for division by zero.",
            "- If you parse with regular expressions at a nonzero offset, do not "
            "call re.match(pattern, text, pos); Python treats that third argument "
            "as flags. Use a compiled regex object's .match(text, pos) method or "
            "match against text[pos:] instead.",
            "- Parser loops must advance on every consumed token and must reject "
            "leftover trailing characters instead of hanging.",
            "- Whitespace around binary operators is valid. Tokenizers must read "
            "`2 + 3`, `2+3`, and `2 + 3 ^ 2` equivalently; do not decide whether "
            "a number is valid by checking the immediately previous raw character, "
            "because that breaks after spaces.",
            "- Leading, trailing, and repeated whitespace must be ignored. "
            "`  2   +   3  ` must evaluate to 5, not fail at the trailing "
            "spaces.",
            "- Prefer unsigned numeric tokens plus parser-level unary minus. Do "
            "not rely on signed-number tokens to distinguish binary plus from "
            "unary plus.",
            "- For a small calculator tokenizer, a manual character scanner is "
            "preferred. If you use regular expressions, avoid module-level "
            "re.match() with offsets entirely; compile the pattern first.",
            "- Use this calculator grammar: expression handles + and -; term "
            "handles *, /, and %; power handles ^; unary handles only unary -; "
            "primary handles numbers, sqrt(...), and parentheses.",
            "- Every successful primary parser branch must consume its token(s) "
            "before returning; for example, when converting a numeric token with "
            "float(token), call advance() first.",
        ])
    return "\n".join(lines) + "\n\n"


def _readme_required_artifact_refs(rel, request_rels=None, request_text=""):
    """Return exact file names a README/TXT artifact must document.

    The coder harness frequently asks for a README that explains or lists a
    concrete artifact set. Treat that as a verifiable contract: the README must
    name the exact requested files. This catches local-model near misses such as
    documenting ``style.css`` when the actual requested artifact is
    ``styles.css``.
    """
    normalized = _normalize_request_relative_artifact(rel, allow_root=True)
    if not normalized:
        return []
    basename = normalized.rsplit("/", 1)[-1].lower()
    if basename not in {"readme.md", "readme.txt"}:
        return []
    text = str(request_text or "")
    lowered = text.lower()
    if "readme" not in lowered:
        return []
    if re.search(r"(?i)\bpython_calculator_app|calculator\.py|evaluate_expression|sqrt\b", text):
        refs = []
        markers = ["calculator", "calculator.py", "app.py"]
        request_names = " ".join(str(item or "") for item in request_rels or [])
        if re.search(r"(?i)\btests/test_calculator\.py\b|\btest_calculator\.py\b", text + " " + request_names):
            markers.append("tests/test_calculator.py")
        for marker in markers:
            if marker not in refs:
                refs.append(marker)
        return refs
    if not re.search(
        r"(?is)\b(file\s+list|explaining\s+the\s+files|explain\s+the\s+files|"
        r"document(?:s|ing)?\s+(?:the\s+)?files?)\b",
        text,
    ):
        return []
    refs = []
    seen = set()
    for raw in request_rels or []:
        item = _normalize_request_relative_artifact(raw, allow_root=True)
        if not item or item.lower() == normalized.lower():
            continue
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        refs.append(item)
    return refs


def _artifact_plan_required_contains(rel, request_rels=None, request_text=""):
    """Required markers to enforce at task-plan execution time."""
    required = []

    def add(value):
        if value and value not in required:
            required.append(value)

    for marker in _standard_web_artifact_required_contains(
        rel, request_rels, request_text,
    ):
        add(marker)
    for marker in _readme_required_artifact_refs(
        rel, request_rels, request_text,
    ):
        add(marker)
    return required


def _requested_artifact_contract_failures(
    message,
    *,
    artifact_root="",
    request_rels=None,
):
    """Verify the current user-requested artifact set from local files.

    This is intentionally a final PASS latch, not a replacement for task-level
    repair. If task-plan text says all subtasks completed but the files are
    missing or content contracts are violated, the orchestrator must not emit
    PASS.
    """
    text = _message_text(message)
    root = str(artifact_root or "").strip().replace("\\", "/").rstrip("/")
    if not root:
        root = _infer_request_artifact_root(text)
    rels = list(request_rels or [])
    if not rels:
        rels = _request_relative_artifacts(text, root)
    rels = [
        rel for rel in (
            _normalize_request_relative_artifact(raw, allow_root=True)
            for raw in rels
        )
        if rel
    ]
    if not root or not rels:
        return []

    failures = []
    for rel in rels:
        expected = _normalize_expected_path(f"{root}/{rel}")
        if not expected:
            failures.append(f"{rel}: could not resolve expected path")
            continue
        if not os.path.isfile(expected):
            failures.append(f"{rel}: missing expected artifact at {expected}")
            continue
        required = []
        for marker in _standard_web_artifact_required_contains(
            rel, rels, text,
        ):
            if marker and marker not in required:
                required.append(marker)
        for marker in _readme_required_artifact_refs(rel, rels, text):
            if marker and marker not in required:
                required.append(marker)
        if not required:
            continue
        try:
            content = open(expected, "r", encoding="utf-8", errors="replace").read()
        except OSError as exc:
            failures.append(f"{rel}: could not read expected artifact: {exc}")
            continue
        missing = [
            marker for marker in required
            if not _artifact_has_required_ref(expected, content, marker)
        ]
        if missing:
            preview = ", ".join(missing[:6])
            if len(missing) > 6:
                preview += f", ... (+{len(missing) - 6} more)"
            failures.append(
                f"{rel}: missing required reference(s): {preview}"
            )
    return failures


def _plan_result_has_unresolved_verification_failure(result_text):
    text = str(result_text or "")
    if not re.search(
        r"(?i)(deterministic verification failed|"
        r"FAIL:\s*verification command failed|"
        r"verification command failed)",
        text,
    ):
        return False
    last_failed = max(
        text.lower().rfind("deterministic verification failed"),
        text.lower().rfind("fail: verification command failed"),
        text.lower().rfind("verification command failed"),
    )
    last_passed = text.lower().rfind("deterministic verification passed")
    return last_passed < last_failed


def _existing_index_particle_contract(common_root):
    root = str(common_root or "").rstrip("/")
    if not root:
        return False
    probes = []
    for rel in ("index.html", "scripts/particles.js"):
        normalized = _normalize_expected_path(f"{root}/{rel}")
        if normalized:
            probes.append(normalized)
    for path in probes:
        try:
            if not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8", errors="ignore") as handle:
                text = handle.read(120000)
        except OSError:
            continue
        if (
            "particle-canvas" in text
            or "scripts/particles.js" in text
            or "getElementById('counter')" in text
            or 'getElementById("counter")' in text
        ):
            return True
    return False


_INDEX_LOCAL_REF_RE = re.compile(
    r"""(?is)\b(?:href|src)\s*=\s*["']([^"']+)["']"""
)
_INDEX_ID_REF_RE = re.compile(
    r"""(?is)\bid\s*=\s*["']([A-Za-z][\w:-]*)["']"""
)


def _existing_html_local_refs(common_root, rel):
    root = str(common_root or "").rstrip("/")
    if not root:
        return []
    normalized_rel = _normalize_request_relative_artifact(rel, allow_root=True)
    if not normalized_rel:
        return []
    path = _normalize_expected_path(f"{root}/{normalized_rel}")
    if not path or not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            text = handle.read(120000)
    except OSError:
        return []
    refs = []
    seen = set()

    def add(ref):
        ref = str(ref or "").replace("\\", "/").strip()
        if not ref:
            return
        key = ref.lower()
        if key in seen:
            return
        seen.add(key)
        refs.append(ref)

    if "data:," in text:
        add("data:,")
    directory = os.path.dirname(path)
    for match in _INDEX_LOCAL_REF_RE.finditer(text):
        ref = match.group(1).strip()
        if not ref or ref.startswith(("#", "//", "/")):
            continue
        if re.match(r"(?i)^[a-z][a-z0-9+.-]*:", ref):
            continue
        clean = ref.split("#", 1)[0].split("?", 1)[0].strip()
        if not clean:
            continue
        candidate = os.path.normpath(os.path.join(directory, *clean.split("/")))
        if os.path.isfile(candidate):
            add(clean)
    return refs


def _existing_html_id_refs(common_root, rel):
    root = str(common_root or "").rstrip("/")
    if not root:
        return []
    normalized_rel = _normalize_request_relative_artifact(rel, allow_root=True)
    if not normalized_rel:
        return []
    path = _normalize_expected_path(f"{root}/{normalized_rel}")
    if not path or not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            text = handle.read(120000)
    except OSError:
        return []
    refs = []
    seen = set()
    for match in _INDEX_ID_REF_RE.finditer(text):
        ref = str(match.group(1) or "").strip()
        key = ref.lower()
        if ref and key not in seen:
            seen.add(key)
            refs.append(ref)
    return refs


def _existing_index_local_refs(common_root):
    return _existing_html_local_refs(common_root, "index.html")


def _existing_index_id_refs(common_root):
    return _existing_html_id_refs(common_root, "index.html")


def _requested_existing_html_update_rels(contract_text):
    text = str(contract_text or "")
    rels = []
    seen = set()

    def add(raw):
        normalized = _normalize_request_relative_artifact(raw, allow_root=True)
        if not normalized or not normalized.lower().endswith((".html", ".htm")):
            return
        key = normalized.lower()
        if key not in seen:
            seen.add(key)
            rels.append(normalized)

    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not re.search(
            r"(?i)\bupdate\s+only\b.*\bexisting\s+files?\b",
            line,
        ):
            continue
        found_bullet = False
        for next_line in lines[index + 1:index + 25]:
            stripped = next_line.strip()
            if found_bullet and not stripped:
                break
            bullet = re.match(r"^\s*(?:[-*]|\d+[.)])\s+([^:\s]+)", next_line)
            if bullet:
                found_bullet = True
                add(bullet.group(1))
                continue
            if found_bullet:
                break

    for match in re.finditer(
        r"(?is)\bupdate\s+only\s+((?:[A-Za-z0-9_./-]+\.html?"
        r"(?:\s*(?:,|and)\s*)?)+)",
        text,
    ):
        for part in re.split(r"\s*(?:,|and)\s*", match.group(1)):
            add(part)
    return rels


def _prune_broad_navigation_integration_tasks(
    plan,
    update_html_rels,
    replacement_ids,
):
    if not isinstance(plan, list) or not update_html_rels or not replacement_ids:
        return plan
    update_names = {
        rel.rsplit("/", 1)[-1].lower()
        for rel in update_html_rels
    }
    removed = {}
    kept = []
    for item in plan:
        if not isinstance(item, dict):
            kept.append(item)
            continue
        item_id = str(item.get("id") or "")
        if item_id.startswith("auto-"):
            kept.append(item)
            continue
        text = f"{item.get('title', '')}\n{item.get('description', '')}".lower()
        mentioned = {
            name for name in update_names
            if re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w.-])", text)
        }
        if (
            item_id
            and _plan_item_is_navigation_link_integration(item)
            and len(mentioned) >= 2
        ):
            deps = _coerce_plan_array_field(item, "depends_on")
            removed[item_id] = deps
            continue
        kept.append(item)
    if not removed:
        return plan

    replacement_ids = [str(item) for item in replacement_ids if str(item)]
    for item in kept:
        if not isinstance(item, dict):
            continue
        deps = _coerce_plan_array_field(item, "depends_on")
        if not deps:
            continue
        expanded = []
        seen = set()
        for dep in deps:
            dep = str(dep)
            if dep in removed:
                for replacement in removed[dep] + replacement_ids:
                    replacement = str(replacement)
                    if replacement and replacement not in seen:
                        expanded.append(replacement)
                        seen.add(replacement)
                continue
            if dep and dep not in seen:
                expanded.append(dep)
                seen.add(dep)
        item["depends_on"] = expanded
    log.warning(
        "ORCH create_task_plan pruned broad navigation integration task(s): %s",
        sorted(removed),
    )
    return kept


def _relative_link_from_html_rel(html_rel, target_rel):
    html_dir = posixpath.dirname(str(html_rel or "").replace("\\", "/"))
    target = str(target_rel or "").replace("\\", "/").strip("/")
    if not target:
        return ""
    start = html_dir or "."
    try:
        rel = posixpath.relpath(target, start=start)
    except ValueError:
        rel = target
    if rel == ".":
        return target.rsplit("/", 1)[-1]
    return rel


def _html_update_required_artifact_contains(common_root, html_rel, request_rels):
    required = []

    def add(value):
        value = str(value or "").strip()
        if value and value not in required:
            required.append(value)

    for ref in _existing_html_local_refs(common_root, html_rel):
        add(ref)
    for ref in _existing_html_id_refs(common_root, html_rel):
        add(ref)
    for target_rel in request_rels or ():
        normalized = _normalize_request_relative_artifact(
            target_rel, allow_root=True)
        if (
            normalized
            and normalized.lower().endswith((".html", ".htm"))
            and normalized.lower() != str(html_rel or "").lower()
        ):
            add(_relative_link_from_html_rel(html_rel, normalized))
    return required


def _html_update_integration_description(common_root, html_rel, request_rels):
    root = str(common_root or "").rstrip("/")
    normalized = _normalize_request_relative_artifact(html_rel, allow_root=True)
    links = [
        _relative_link_from_html_rel(normalized, rel)
        for rel in request_rels or ()
        if str(rel or "").lower().endswith((".html", ".htm"))
        and str(rel or "").lower() != str(normalized or "").lower()
    ]
    links = [link for link in links if link]
    existing_refs = _existing_html_local_refs(common_root, normalized)
    existing_ids = _existing_html_id_refs(common_root, normalized)
    lines = [
        f"Update exactly this existing static-site HTML file inside {root}:",
        f"- {normalized}",
        "",
        "Add normal direct-disk relative navigation links to the requested "
        "new page file(s): "
        + (", ".join(links) if links else "the requested new HTML pages")
        + ".",
        "Do not create new files from this task and do not edit any other file.",
    ]
    if existing_refs:
        lines.append(
            "Preserve these existing local references exactly where still "
            "needed: " + ", ".join(existing_refs) + "."
        )
        if "data:," in existing_refs:
            lines.append(
                "Preserve the existing data favicon as "
                "`<link rel=\"icon\" href=\"data:,\">`."
            )
    if existing_ids:
        lines.append(
            "Preserve these existing element ids: "
            + ", ".join(existing_ids) + "."
        )
    lines.append(f"Resolved artifact path: {root}/{normalized}.")
    return "\n".join(lines)


def _index_contract_text_from_plan(plan):
    if not isinstance(plan, list):
        return ""
    parts = []
    for item in plan:
        if not isinstance(item, dict):
            continue
        parts.extend([
            item.get("title", ""),
            item.get("description", ""),
            item.get("output_path", ""),
            item.get("artifact_path", ""),
        ])
        parts.extend(_coerce_plan_array_field(item, "required_artifact_contains"))
    return "\n".join(str(part or "") for part in parts if part)


def _explicit_index_required_refs(contract_text):
    text = str(contract_text or "")
    lower = text.lower()
    refs = []

    def add(ref):
        if ref not in refs:
            refs.append(ref)

    if "demo-title" in lower or re.search(r"""id\s*=\s*['"]demo-title['"]""", text):
        add("demo-title")
    def is_optional(start, end):
        window = lower[max(0, start - 48):min(len(lower), end + 48)]
        return bool(re.search(
            r"\b(?:if|when)\s+present\b|\boptional\b|\bif\s+it\s+exists\b",
            window,
        ))

    particle_match = re.search(
        r"""particle-canvas|id\s*=\s*['"]particle-canvas['"]""",
        text,
        re.IGNORECASE,
    )
    if particle_match and not is_optional(particle_match.start(), particle_match.end()):
        add("particle-canvas")
    counter_match = (
        re.search(r"""id\s*=\s*['"]counter['"]""", text, re.IGNORECASE)
        or re.search(r"""(?<![-\w])counter(?![-\w])""", lower)
    )
    if counter_match and not is_optional(counter_match.start(), counter_match.end()):
        add("counter")
    if "data:," in lower or (
        "rel=\"icon\"" in lower or "rel='icon'" in lower or "favicon" in lower
    ):
        add("data:,")
    return refs


def _index_needs_particle_contract(common_root, request_rels=None, contract_text=""):
    explicit = _explicit_index_required_refs(contract_text)
    lowered = str(contract_text or "").lower()
    return (
        _request_rels_include_particle_script(request_rels)
        or _existing_index_particle_contract(common_root)
        or "particle-canvas" in explicit
        or (
            "counter" in explicit
            and re.search(
                r"\b(?:canvas|particle|animat(?:e|ed|ing|ion)?)\b",
                lowered,
            )
        )
    )


def _index_required_artifact_contains(common_root, request_rels=None, contract_text=""):
    required = _index_required_refs(request_rels)

    def add_required(needle):
        if needle and needle not in required:
            required.append(needle)

    for needle in _standard_web_artifact_required_contains(
        "index.html", request_rels, contract_text):
        add_required(needle)
    for needle in _explicit_index_required_refs(contract_text):
        add_required(needle)
    for needle in _existing_index_local_refs(common_root):
        add_required(needle)
    for needle in _existing_index_id_refs(common_root):
        add_required(needle)
    if _index_needs_particle_contract(common_root, request_rels, contract_text):
        for needle in ("particle-canvas", "counter"):
            add_required(needle)
    return required


def _index_integration_description(common_root, request_rels=None, contract_text=""):
    root = common_root.rstrip("/")
    refs = _index_required_refs(request_rels)
    styles = [
        rel for rel in refs
        if rel.startswith("styles/") or rel.lower().endswith(".css")
    ]
    scripts = [
        rel for rel in refs
        if rel.startswith("scripts/") or rel.lower().endswith((".js", ".mjs"))
    ]
    pages = [
        rel for rel in refs
        if rel.startswith("pages/") or (
            rel.lower().endswith(".html")
            and rel.lower() != "index.html"
        )
    ]
    style_line = ", ".join(styles) if styles else "the generated stylesheet files"
    script_line = ", ".join(scripts) if scripts else "the generated script files"
    page_line = ", ".join(pages) if pages else "the generated page files"
    explicit_refs = _explicit_index_required_refs(contract_text)
    for marker in _standard_web_artifact_required_contains(
        "index.html", request_rels, contract_text):
        if marker not in explicit_refs:
            explicit_refs.append(marker)
    has_particles = _index_needs_particle_contract(
        common_root, request_rels, contract_text)
    existing_refs = _existing_index_local_refs(common_root)
    names_particle_script = (
        _request_rels_include_particle_script(request_rels)
        or "scripts/particles.js" in {
            ref.replace("\\", "/").lower() for ref in existing_refs
        }
    )
    if has_particles and names_particle_script:
        particle_line = (
            "- Preserve or add a visible canvas with id particle-canvas and a "
            "visible element with id counter for scripts/particles.js; never "
            "rename particle-canvas to particles-canvas.\n"
            "- If scripts/particles.js expects a different canvas id, update "
            "the HTML or script so the id contract is consistent.\n"
        )
    elif has_particles:
        particle_line = (
            "- Preserve the existing particle-canvas and counter elements; "
            "never rename particle-canvas to particles-canvas.\n"
            "- If the existing particle animation script expects a different "
            "canvas id, update the HTML or script so the id contract is "
            "consistent.\n"
        )
    else:
        particle_line = ""
    explicit_lines = ""
    request_excerpt = _artifact_request_excerpt(contract_text, "index.html")
    exact_lines = ""
    if request_excerpt:
        exact_lines = (
            "Exact request excerpt for index.html:\n"
            f"{request_excerpt}\n"
        )
    if explicit_refs:
        explicit_lines = (
            "- Preserve these explicit root HTML contract markers: "
            f"{', '.join(explicit_refs)}.\n"
        )
    existing_lines = ""
    if existing_refs:
        existing_lines = (
            "- Preserve these existing root local references: "
            f"{', '.join(existing_refs)}.\n"
        )
        if "data:," in existing_refs:
            existing_lines += (
                "- Preserve the existing data favicon as "
                "`<link rel=\"icon\" href=\"data:,\">`; do not replace it "
                "with body text or a malformed attribute.\n"
            )
    existing_ids = _existing_index_id_refs(common_root)
    if existing_ids:
        existing_lines += (
            "- Preserve these existing root element ids: "
            f"{', '.join(existing_ids)}.\n"
        )
    return (
        f"After the generated page, style, script, and data artifacts exist, "
        f"update the root landing page at {root}/index.html so the site is "
        "usable directly from disk.\n\n"
        "Requirements:\n"
        f"- Link exactly these generated stylesheet file(s): {style_line}.\n"
        f"- Load exactly these generated script file(s) with defer: "
        f"{script_line}.\n"
        f"- Add relative navigation links to exactly these generated page "
        f"file(s): {page_line}.\n"
        "- Do not reference any local stylesheet or script unless the file "
        "exists in the project.\n"
        f"{particle_line}"
        f"{exact_lines}"
        f"{explicit_lines}"
        f"{existing_lines}"
        "- Do not use fetch(), XMLHttpRequest, dynamic import(), service "
        "workers, or module scripts."
    )


def _merge_plan_depends_on(item, dependency_ids):
    item_id = str(item.get("id") or "")
    deps = [
        str(dep)
        for dep in _coerce_plan_array_field(item, "depends_on")
        if str(dep) and str(dep) != item_id
    ]
    for dep in dependency_ids:
        dep = str(dep or "")
        if dep and dep != item_id and dep not in deps:
            deps.append(dep)
    item["depends_on"] = deps


def _merge_plan_required_artifact_contains(item, required_refs):
    if not isinstance(item, dict):
        return False
    required = _coerce_plan_array_field(item, "required_artifact_contains")
    changed = False
    for ref in required_refs or []:
        ref = str(ref or "").strip()
        if ref and ref not in required:
            required.append(ref)
            changed = True
    if changed:
        item["required_artifact_contains"] = required
    return changed


def _replace_plan_dependency_ids(plan, replacements):
    replacements = {
        str(old): str(new)
        for old, new in (replacements or {}).items()
        if str(old or "") and str(new or "")
    }
    if not replacements:
        return
    for item in plan:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        deps = []
        for dep in _coerce_plan_array_field(item, "depends_on"):
            dep = replacements.get(str(dep), str(dep))
            if dep and dep != item_id and dep not in deps:
                deps.append(dep)
        if deps or "depends_on" in item:
            item["depends_on"] = deps


def _dependency_reaches(graph, start_id, target_id):
    stack = list(graph.get(start_id, []))
    seen = set()
    while stack:
        dep = stack.pop()
        if dep == target_id:
            return True
        if dep in seen:
            continue
        seen.add(dep)
        stack.extend(graph.get(dep, []))
    return False


def _prune_plan_dependency_cycles(plan):
    if not isinstance(plan, list):
        return plan
    graph = {}
    for item in plan:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        if not item_id:
            continue
        graph[item_id] = [
            str(dep)
            for dep in _coerce_plan_array_field(item, "depends_on")
            if str(dep)
        ]
    if not graph:
        return plan
    removed = {}
    changed = True
    while changed:
        changed = False
        for item_id, deps in list(graph.items()):
            kept = []
            for dep in deps:
                if dep == item_id or (
                    dep in graph and _dependency_reaches(graph, dep, item_id)
                ):
                    removed.setdefault(item_id, []).append(dep)
                    changed = True
                    continue
                if dep not in kept:
                    kept.append(dep)
            graph[item_id] = kept
    if not removed:
        return plan
    for item in plan:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        if item_id in graph:
            item["depends_on"] = graph[item_id]
    log.warning(
        "ORCH create_task_plan pruned dependency cycle edge(s): %s",
        removed,
    )
    return plan


_PLAN_FIELD_DEPENDENCY_TOKENS = {
    "description",
    "depends_on",
    "files_owned",
    "id",
    "model_tier",
    "output_path",
    "profile_name",
    "required_artifact_contains",
    "required_capabilities",
    "task_type",
    "title",
    "write_scope",
}


def _prune_unknown_plan_dependencies(plan):
    if not isinstance(plan, list):
        return plan
    known = {
        str(item.get("id") or "")
        for item in plan
        if isinstance(item, dict) and str(item.get("id") or "")
    }
    if not known:
        return plan
    removed = {}
    for item in plan:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        deps = _coerce_plan_array_field(item, "depends_on")
        if not deps and "depends_on" not in item:
            continue
        kept = []
        for dep in deps:
            dep_id = str(dep or "").strip()
            if not dep_id or dep_id == item_id:
                removed.setdefault(item_id, []).append(dep_id)
                continue
            if dep_id not in known:
                removed.setdefault(item_id, []).append(dep_id)
                continue
            if dep_id not in kept:
                kept.append(dep_id)
        item["depends_on"] = kept
    if removed:
        log.warning(
            "ORCH create_task_plan pruned unknown dependency edge(s): %s",
            removed,
        )
    return plan


def _ensure_plan_item_ids(plan):
    """Add stable ids to otherwise valid task items.

    Small local models often emit a sensible task list with descriptions and
    ownership fields but omit the explicit ``id``. Requiring the model to retry
    the whole plan wastes a turn and can loop. Synthesize predictable ids while
    leaving truly malformed items for the existing validation error.
    """
    if not isinstance(plan, list):
        return plan
    used = {
        str(item.get("id") or "").strip()
        for item in plan
        if isinstance(item, dict) and str(item.get("id") or "").strip()
    }
    added = []
    for idx, item in enumerate(plan, start=1):
        if not isinstance(item, dict):
            continue
        if str(item.get("id") or "").strip():
            continue
        if not str(item.get("description") or "").strip():
            continue
        base = str(
            item.get("task_id")
            or item.get("name")
            or item.get("title")
            or f"t{idx}"
        ).strip()
        candidate = re.sub(r"[^A-Za-z0-9_.-]+", "-", base).strip("-._") or f"t{idx}"
        if candidate in used:
            root = candidate
            suffix = 2
            while candidate in used:
                candidate = f"{root}-{suffix}"
                suffix += 1
        item["id"] = candidate
        used.add(candidate)
        added.append(candidate)
    if added:
        log.warning("ORCH create_task_plan synthesized missing task ids: %s", added)
    return plan


def _find_fatal_unknown_plan_dependencies(plan):
    """Return dependency IDs that should invalidate a task plan.

    The LLM sometimes emits schema field names inside ``depends_on`` (for
    example ``output_path``). Those are malformed arguments that the normalizer
    can prune. A dependency that looks like a real task id but is absent from
    the plan is different: dispatching after silently dropping it can run review
    or integration work before its producer exists.
    """
    if not isinstance(plan, list):
        return {}
    known = {
        str(item.get("id") or "")
        for item in plan
        if isinstance(item, dict) and str(item.get("id") or "")
    }
    if not known:
        return {}
    ignored_junk = set(_PLAN_FIELD_DEPENDENCY_TOKENS) | {"[]", "[ ]"}
    problems = {}
    for item in plan:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        fatal = []
        for dep in _coerce_plan_array_field(item, "depends_on"):
            dep_id = str(dep or "").strip()
            if not dep_id or dep_id == item_id or dep_id in known:
                continue
            if dep_id in ignored_junk:
                continue
            fatal.append(dep_id)
        if fatal:
            problems[item_id or "?"] = fatal
    return problems


def _plan_item_claims_implementation_output(item):
    """Include malformed weak-model owners in duplicate-output cleanup.

    A read-prefixed title correctly makes ``_plan_item_is_implementation``
    false, even when the model mislabeled it as ``task_type=implement`` and
    assigned an output path.  If a real writer claims the same path, that
    malformed task still has to participate in deduplication or it leaves a
    false owner and commonly creates a dependency cycle.
    """
    if _plan_item_is_implementation(item):
        return True
    if not isinstance(item, dict):
        return False
    return str(item.get("task_type", "") or "").strip().lower() in {
        "implement",
        "implementation",
        "build",
        "create",
        "write",
        "edit",
        "modify",
        "update",
        "add",
        "repair",
        "fix",
        "integrate",
    }


def _dedupe_index_output_owners(plan, index_target):
    if not index_target:
        return plan, []
    canonical_index_target = _canonical_expected_artifact_path(index_target)
    existing_index_items = [
        item
        for item in plan
        if (
            isinstance(item, dict)
            and _plan_item_claims_implementation_output(item)
            and (
                _output_path_from_plan_item(item).replace("\\", "/").rstrip("/")
                == index_target
                or (
                    canonical_index_target
                    and _canonical_expected_artifact_path(
                        _output_path_from_plan_item(item)
                    )
                    == canonical_index_target
                )
            )
        )
    ]
    if len(existing_index_items) <= 1:
        return plan, existing_index_items

    def _index_owner_score(item):
        item_id = str(item.get("id") or "")
        text = "\n".join(
            str(item.get(field, "") or "")
            for field in ("id", "title", "description")
        )
        score = 0
        if item_id == "auto-index-integration":
            score += 100
        if re.search(
            r"(?i)\b(update|integrat|link|navigation|landing|shell)\b",
            text,
        ):
            score += 30
        if re.search(r"(?i)\bindex\.html|root\s+(?:page|index)\b", text):
            score += 10
        if re.search(
            r"(?i)\b(read|inspect|list|understand|discover|survey)\b",
            text,
        ):
            score -= 50
        return score

    primary = max(
        enumerate(existing_index_items),
        key=lambda pair: (_index_owner_score(pair[1]), -pair[0]),
    )[1]
    primary_id = str(primary.get("id") or "")
    if not primary_id:
        return plan, existing_index_items
    replacements = {}
    for duplicate in existing_index_items:
        if duplicate is primary:
            continue
        duplicate_id = str(duplicate.get("id") or "")
        if not duplicate_id:
            continue
        _merge_plan_depends_on(
            primary,
            _coerce_plan_array_field(duplicate, "depends_on"),
        )
        replacements[duplicate_id] = primary_id
    if not replacements:
        return plan, existing_index_items
    deduped = [
        item
        for item in plan
        if not isinstance(item, dict)
        or str(item.get("id") or "") not in replacements
    ]
    _replace_plan_dependency_ids(deduped, replacements)
    _prune_plan_dependency_cycles(deduped)
    log.warning(
        "ORCH create_task_plan deduped duplicate index.html owners "
        "target=%s kept=%s removed=%s",
        index_target,
        primary_id,
        sorted(replacements),
    )
    return deduped, [primary]


def _dedupe_duplicate_artifact_output_owners(plan):
    if not isinstance(plan, list):
        return plan

    owners_by_output = {}
    for index, item in enumerate(plan):
        if (
            not isinstance(item, dict)
            or not _plan_item_claims_implementation_output(item)
        ):
            continue
        output_path = _output_path_from_plan_item(item)
        candidates = set()
        canonical = _canonical_expected_artifact_path(output_path)
        if canonical:
            candidates.add(canonical)
        candidates.update(_expected_artifact_paths_for_plan_item(item))
        for candidate in candidates:
            if (
                not candidate
                or candidate.endswith("/")
                or candidate.endswith("/index.html")
                or not re.search(r"\.[a-z0-9]{1,8}$", candidate, re.IGNORECASE)
            ):
                continue
            owners_by_output.setdefault(candidate, []).append((index, item))

    duplicate_groups = {
        output: owners
        for output, owners in owners_by_output.items()
        if len(owners) > 1
    }
    if not duplicate_groups:
        return plan

    def _duplicate_owner_score(item):
        text = "\n".join(
            str(item.get(field, "") or "")
            for field in ("id", "title", "description")
        )
        score = 0
        if re.search(r"(?i)\b(create|write|update|edit)\b", text):
            score += 20
        if re.search(r"(?i)\b(integrat|contract|link|dom|selector)\b", text):
            score += 10
        if re.search(
            r"(?i)\b(read|inspect|discover|survey|inventory|review)\b",
            text,
        ):
            score -= 40
        if str(item.get("id") or "").startswith("auto-"):
            score -= 20
        if (
            item.get("_auto_split_owner")
            or "Create exactly this requested file inside" in text
        ):
            score -= 12
        return score

    replacements = {}
    kept_by_output = {}
    duplicate_count = 0
    for output, owners in duplicate_groups.items():
        primary_index, primary = max(
            owners,
            key=lambda pair: (_duplicate_owner_score(pair[1]), -pair[0]),
        )
        primary_id = str(primary.get("id") or "")
        if not primary_id:
            continue
        kept_by_output[output] = primary_id
        for _index, duplicate in owners:
            if duplicate is primary:
                continue
            duplicate_id = str(duplicate.get("id") or "")
            if not duplicate_id:
                continue
            _merge_plan_depends_on(
                primary,
                _coerce_plan_array_field(duplicate, "depends_on"),
            )
            replacements[duplicate_id] = primary_id
            duplicate_count += 1

    if not replacements:
        return plan

    deduped = [
        item
        for item in plan
        if not isinstance(item, dict)
        or str(item.get("id") or "") not in replacements
    ]
    _replace_plan_dependency_ids(deduped, replacements)
    _prune_plan_dependency_cycles(deduped)
    log.warning(
        "ORCH create_task_plan deduped duplicate exact artifact owners "
        "removed=%d kept=%s",
        duplicate_count,
        kept_by_output,
    )
    return deduped


def _prune_forbidden_request_artifact_tasks(plan, common_root, request_rels):
    """Remove implementation tasks aimed only at files outside request scope."""
    if not isinstance(plan, list):
        return plan
    root = str(common_root or "").rstrip("/")
    if not root:
        return plan
    allowed = {
        canonical for canonical in (
            _canonical_expected_artifact_path(f"{root}/{rel}".rstrip("/"))
            for rel in (request_rels or [])
        )
        if canonical
    }
    index_allowed = _canonical_expected_artifact_path(f"{root}/index.html")
    if index_allowed:
        allowed.add(index_allowed)
    canonical_root = _canonical_expected_artifact_path(root)
    if not allowed or not canonical_root:
        return plan

    removed_ids = set()
    kept = []
    for item in plan:
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            kept.append(item)
            continue
        item_id = str(item.get("id") or "")
        candidates = set(_expected_artifact_paths_for_plan_item(item))
        output_path = _output_path_from_plan_item(item)
        canonical_output = _canonical_expected_artifact_path(output_path)
        if canonical_output:
            candidates.add(canonical_output)
        exact_under_root = {
            path for path in candidates
            if (
                path.startswith(canonical_root.rstrip("/") + "/")
                and re.search(r"\.[a-z0-9]{1,8}$", path, re.IGNORECASE)
            )
        }
        if exact_under_root and exact_under_root.isdisjoint(allowed):
            if item_id:
                removed_ids.add(item_id)
            continue
        kept.append(item)

    if not removed_ids:
        return plan

    for item in kept:
        if not isinstance(item, dict):
            continue
        deps = [
            dep for dep in _coerce_plan_array_field(item, "depends_on")
            if str(dep) not in removed_ids
        ]
        if deps or "depends_on" in item:
            item["depends_on"] = deps
    log.warning(
        "ORCH create_task_plan pruned forbidden request artifact task(s): %s",
        sorted(removed_ids),
    )
    return kept


def _request_artifact_dependency_ids(
    plan, common_root, request_rels, ignored_gate_ids=None):
    root = str(common_root or "").rstrip("/")
    root_index_target = f"{root}/index.html" if root else ""
    ids = []
    seen = set()
    if not root:
        return ids
    normalized_rels = [
        rel for rel in (
            _normalize_request_relative_artifact(rel, allow_root=True)
            for rel in (request_rels or [])
        )
        if rel and rel.lower().endswith((
            ".html", ".htm", ".css", ".js", ".mjs", ".json"
        ))
    ]
    target_files = {
        f"{root}/{rel}".rstrip("/")
        for rel in normalized_rels
    }
    canonical_target_files = {
        canonical for canonical in (
            _canonical_expected_artifact_path(path)
            for path in target_files
        )
        if canonical
    }
    for item in plan:
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            continue
        if _plan_item_is_navigation_link_integration(item):
            continue
        item_id = str(item.get("id") or "")
        if not item_id or item_id in seen:
            continue
        output_path = _output_path_from_plan_item(item).replace("\\", "/").rstrip("/")
        if root_index_target and output_path == root_index_target:
            continue
        canonical_output = _canonical_expected_artifact_path(output_path)
        expected_paths = _expected_artifact_paths_for_plan_item(item)
        item_rel_values = _request_rels_for_plan_item(item, normalized_rels)
        for rel in _filter_request_rels(
            _relative_artifacts_from_plan_item(item, root),
            normalized_rels,
        ):
            if rel not in item_rel_values:
                item_rel_values.append(rel)
        item_rels = {
            rel.lower()
            for rel in item_rel_values
        }
        text = f"{item.get('title', '')}\n{item.get('description', '')}"
        matched = False
        for rel in normalized_rels:
            target = f"{root}/{rel}".rstrip("/")
            target_dir = f"{root}/{rel.split('/', 1)[0]}".rstrip("/")
            if (
                output_path == target
                or output_path == target_dir
                or canonical_output in canonical_target_files
                or expected_paths.intersection(canonical_target_files)
                or rel.lower() in item_rels
                or rel in text
                or target in text.replace("\\", "/")
            ):
                matched = True
                break
        if matched:
            ids.append(item_id)
            seen.add(item_id)
    return ids


_PARTICLE_SCRIPT_OWNER_RE = re.compile(
    r"\b(?:particles?\.js|particles?|particle-canvas|canvas|animation)\b",
    re.IGNORECASE,
)


def _request_rels_include_particle_script(request_rels):
    for rel in request_rels or []:
        normalized = _normalize_request_relative_artifact(
            rel, allow_root=True)
        if normalized and normalized.lower() == "scripts/particles.js":
            return True
    return False


def _particle_script_description(common_root):
    root = common_root.rstrip("/")
    return (
        "Create or update exactly one static-site script file:\n"
        "- scripts/particles.js\n\n"
        "Canvas contract:\n"
        "- Query document.getElementById('particle-canvas') exactly.\n"
        "- Query document.getElementById('counter') exactly.\n"
        "- Paint an initial canvas frame and animate with requestAnimationFrame.\n"
        "- Update the counter text inside the animation loop from a changing "
        "frame, tick, or time value; do not set it only to a static particle "
        "count or array length.\n"
        "- Use a 2d canvas context from getContext('2d').\n"
        "- Do not use fetch(), XMLHttpRequest, dynamic import(), service "
        "workers, or module scripts.\n"
        "- Do not create or edit app.js, router.js, HTML, CSS, or data files.\n\n"
        f"Resolved artifact path: {root}/scripts/particles.js. "
        "Create only this file: particles.js."
    )


def _particle_owner_score(item, common_root):
    if not isinstance(item, dict) or not _plan_item_is_implementation(item):
        return 0
    output_path = _output_path_from_plan_item(item).replace("\\", "/").rstrip("/")
    root = common_root.rstrip("/")
    particle_target = f"{root}/scripts/particles.js"
    scripts_dir = f"{root}/scripts"
    title = str(item.get("title") or "")
    description = str(item.get("description") or "")
    text = f"{title}\n{description}"
    normalized_text = text.replace("\\", "/")
    if output_path == particle_target:
        return 100
    if not (
        output_path == scripts_dir
        or output_path.endswith("/scripts")
        or output_path.endswith(".js")
        or "scripts/" in normalized_text
    ):
        return 0
    if re.search(r"\b(?:particles?\.js|particle-canvas)\b", title, re.IGNORECASE):
        return 90
    if re.search(r"\b(?:canvas|animation|particles?)\b", title, re.IGNORECASE):
        return 80
    if "particle-canvas" in normalized_text.lower():
        return 70
    if (
        re.search(r"\bparticles?\.js\b", normalized_text, re.IGNORECASE)
        and re.search(r"\b(?:canvas|animation)\b", normalized_text, re.IGNORECASE)
    ):
        return 60
    return 0


def _normalize_particle_script_ownership(plan, common_root, request_rels):
    if not _request_rels_include_particle_script(request_rels):
        return False
    scored = []
    for index, item in enumerate(plan):
        score = _particle_owner_score(item, common_root)
        if score:
            scored.append((score, -index, item))
    if not scored:
        return False
    _score, _neg_index, item = max(scored)
    target = f"{common_root.rstrip('/')}/scripts/particles.js"
    changed = (
        _output_path_from_plan_item(item).replace("\\", "/").rstrip("/") != target
        or "particle-canvas" not in str(item.get("description") or "")
    )
    item["title"] = "Create scripts/particles.js canvas animation"
    item["description"] = _particle_script_description(common_root)
    item["profile_name"] = "coder-worker"
    item["task_type"] = "implement"
    item["output_path"] = target
    required = _coerce_plan_array_field(item, "required_artifact_contains")
    for needle in (
        "particle-canvas",
        "counter",
        "requestAnimationFrame",
        "getContext",
    ):
        if needle not in required:
            required.append(needle)
    item["required_artifact_contains"] = required
    return changed


def _plan_is_narrow_repair_or_update(plan):
    if not isinstance(plan, list):
        return False
    impl_texts = []
    for item in plan:
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            continue
        title = str(item.get("title", "") or "")
        text = "\n".join(
            str(item.get(field, "") or "")
            for field in ("title", "description")
        )
        impl_texts.append(text)
        if re.search(r"(?i)\b(create|add|build|generate)\b", title) and not re.search(
            r"(?i)\b(do\s+not\s+create|no\s+new\s+files?|"
            r"only\s+(?:edit|modify|update)|(?:edit|modify|update)\s+only)\b",
            title,
        ):
            return False
        if re.search(r"(?i)\b(create|add|build|generate)\b", text) and not re.search(
            r"(?i)\b(do\s+not\s+create|no\s+new\s+files?|existing\s+files?|"
            r"only\s+(?:edit|modify|update)|(?:edit|modify|update)\s+only)\b",
            text,
        ):
            return False
    if not impl_texts:
        return False
    combined = "\n".join(impl_texts)
    return bool(re.search(
        r"(?i)\b(repair|fix|debug|broken|missing\s+local\s+(?:asset|href|src)|"
        r"href/src|invalid\s+refs?|local\s+asset\s+references?|"
        r"only\s+(?:edit|modify|update)|(?:edit|modify|update)\s+only|"
        r"do\s+not\s+create|no\s+new\s+files?)\b",
        combined,
    ))


def _split_broad_page_repair_tasks(plan, fallback_root="", request_rels=None):
    if not isinstance(plan, list):
        return plan
    common_root = _artifact_root_from_path(fallback_root)
    if not common_root:
        refs_by_item = _refs_by_plan_item(plan)
        common_root = (
            _infer_common_plan_root(plan, refs_by_item)
            or _multi_web_artifact_root(refs_by_item)
        )
    if not common_root:
        return plan
    page_rels = [
        rel for rel in (
            _normalize_request_relative_artifact(rel, allow_root=True)
            for rel in request_rels
        )
        if rel and rel.lower().startswith("pages/") and rel.lower().endswith(".html")
    ]

    def _is_broad_page_repair_item(item):
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            return False
        output_path = _output_path_from_plan_item(item).replace("\\", "/").lower()
        if "/pages/" in output_path and output_path.endswith(".html"):
            return False
        text = "\n".join(
            str(item.get(field, "") or "")
            for field in ("title", "description", "output_path")
        )
        return bool(
            re.search(r"(?i)\b(repair|fix|verify|href/src|backlink|local\s+asset|asset\s+references?)\b", text)
            and re.search(
                r"(?i)\b(?:all|every|existing)\s+pages?\b|pages/\*\.html|pages/\s*\*",
                text,
            )
        )

    changed = False
    replacements = {}
    split_plan = []
    for item in plan:
        if not _is_broad_page_repair_item(item):
            split_plan.append(item)
            continue
        item_page_rels = [
            rel for rel in _request_rels_for_plan_item(item, request_rels)
            if rel.lower().startswith("pages/") and rel.lower().endswith(".html")
        ]
        if not item_page_rels:
            item_page_rels = [
                rel for rel in _relative_artifacts_from_plan_item(
                    item,
                    common_root,
                )
                if rel.lower().startswith("pages/")
                and rel.lower().endswith(".html")
            ]
        if not item_page_rels and page_rels:
            item_page_rels = list(page_rels)
        if not item_page_rels:
            split_plan.append(item)
            continue
        candidate_page_rels = list(item_page_rels)
        item_page_rels = _filter_existing_request_rels(
            common_root,
            item_page_rels,
        )
        if not item_page_rels:
            original_id = str(item.get("id") or "")
            if original_id:
                replacements[original_id] = []
            changed = True
            log.warning(
                "ORCH create_task_plan dropped broad page repair task %s "
                "because resolved page target(s) do not exist yet: %s",
                original_id or "<unknown>",
                ", ".join(candidate_page_rels),
            )
            continue
        reference_contract = _page_repair_reference_contract(
            item_page_rels,
            request_rels,
            common_root,
        )
        original_id = str(item.get("id") or "")
        replacement_ids = []
        for rel in item_page_rels:
            task_id = _unique_plan_item_id(
                split_plan,
                f"{original_id or 'page-repair'}-{_artifact_task_id_suffix(rel)}",
            )
            replacement_ids.append(task_id)
            new_item = dict(item)
            new_item["id"] = task_id
            new_item["title"] = f"Repair {rel} local asset references"
            new_item["description"] = (
                f"Repair exactly this existing page inside {common_root}:\n"
                f"- {rel}\n\n"
                "Only edit this one page. Fix broken local href/src links, "
                "page navigation links, stylesheet links, and script links so "
                "they resolve on direct disk open. Do not create new files, "
                "summary sidecars, duplicate indexes, or temporary artifacts.\n\n"
                f"{reference_contract}\n\n"
                f"Resolved artifact path: {common_root.rstrip('/')}/{rel}."
            )
            new_item["output_path"] = f"{common_root.rstrip('/')}/{rel}"
            new_item["required_artifact_contains"] = ["../index.html"]
            split_plan.append(new_item)
        if original_id:
            replacements[original_id] = replacement_ids
        changed = True

    if not changed:
        return plan

    for item in split_plan:
        if not isinstance(item, dict):
            continue
        deps = _coerce_plan_array_field(item, "depends_on")
        if not deps:
            continue
        expanded = []
        seen = set()
        for dep in deps:
            for replacement in replacements.get(str(dep), [str(dep)]):
                if replacement and replacement not in seen:
                    expanded.append(replacement)
                    seen.add(replacement)
        item["depends_on"] = expanded
    log.warning(
        "ORCH create_task_plan split broad page repair tasks into exact "
        "page owners root=%s pages=%d",
        common_root,
        sum(len(ids) for ids in replacements.values()),
    )
    return split_plan


def _split_multi_file_repair_tasks(plan, fallback_root="", request_rels=None):
    if not isinstance(plan, list):
        return plan
    common_root = _artifact_root_from_path(fallback_root)
    if not common_root:
        refs_by_item = _refs_by_plan_item(plan)
        common_root = (
            _infer_common_plan_root(plan, refs_by_item)
            or _multi_web_artifact_root(refs_by_item)
        )
    if not common_root:
        return plan
    if request_rels and not any(
        _request_rel_is_static_local_ref_target(rel)
        for rel in request_rels
    ):
        return plan

    def _is_multi_file_repair_item(item):
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            return False
        if _is_root_index_task(item):
            return False
        output_path = _output_path_from_plan_item(item).replace("\\", "/").lower()
        if output_path.endswith((".html", ".css", ".js", ".json")):
            return False
        text = "\n".join(
            str(item.get(field, "") or "")
            for field in ("title", "description", "output_path")
        )
        return bool(re.search(
            r"(?i)\b(repair|fix|verify|safety|href/src|backlink|"
            r"local\s+asset|asset\s+references?|update)\b",
            text,
        ))

    changed = False
    replacements = {}
    split_plan = []
    for item in plan:
        if not _is_multi_file_repair_item(item):
            split_plan.append(item)
            continue
        rels = (
            _request_rels_for_plan_item(item, request_rels)
            + _relative_artifacts_from_plan_item(item, common_root)
        )
        rels = _filter_request_rels(rels, request_rels)
        rels = [
            rel for rel in rels
            if rel and rel.lower() != "index.html"
        ]
        candidate_rels = list(rels)
        rels = _filter_existing_request_rels(common_root, rels)
        if not rels and candidate_rels:
            original_id = str(item.get("id") or "")
            if original_id:
                replacements[original_id] = []
            changed = True
            log.warning(
                "ORCH create_task_plan dropped multi-file repair task %s "
                "because resolved target(s) do not exist yet: %s",
                original_id or "<unknown>",
                ", ".join(candidate_rels),
            )
            continue
        if len(rels) <= 1:
            split_plan.append(item)
            continue
        original_id = str(item.get("id") or "")
        replacement_ids = []
        for rel in rels:
            task_id = _unique_plan_item_id(
                split_plan,
                f"{original_id or 'repair'}-{_artifact_task_id_suffix(rel)}",
            )
            replacement_ids.append(task_id)
            new_item = dict(item)
            new_item["id"] = task_id
            new_item["title"] = f"Repair {rel}"
            new_item["description"] = (
                f"Repair exactly this existing file inside {common_root}:\n"
                f"- {rel}\n\n"
                "Only edit this one file. Keep the existing project structure "
                "and direct-disk static-site behavior intact. Do not create "
                "new files, summary sidecars, duplicate indexes, or temporary "
                "artifacts.\n\n"
                f"Resolved artifact path: {common_root.rstrip('/')}/{rel}."
            )
            new_item["output_path"] = f"{common_root.rstrip('/')}/{rel}"
            new_item["required_artifact_contains"] = []
            split_plan.append(new_item)
        if original_id:
            replacements[original_id] = replacement_ids
        changed = True

    if not changed:
        return plan

    for item in split_plan:
        if not isinstance(item, dict):
            continue
        deps = _coerce_plan_array_field(item, "depends_on")
        if not deps:
            continue
        expanded = []
        seen = set()
        for dep in deps:
            for replacement in replacements.get(str(dep), [str(dep)]):
                if replacement and replacement not in seen:
                    expanded.append(replacement)
                    seen.add(replacement)
        item["depends_on"] = expanded
    log.warning(
        "ORCH create_task_plan split multi-file repair tasks into exact "
        "file owners root=%s",
        common_root,
    )
    return split_plan


def _split_multi_file_create_tasks(
    plan,
    fallback_root="",
    request_rels=None,
    request_text="",
):
    if not isinstance(plan, list):
        return plan
    common_root = _artifact_root_from_path(fallback_root)
    if not common_root:
        refs_by_item = _refs_by_plan_item(plan)
        common_root = (
            _infer_common_plan_root(plan, refs_by_item)
            or _multi_web_artifact_root(refs_by_item)
        )
    if not common_root:
        return plan

    request_keys = {
        rel.lower()
        for rel in (
            _normalize_request_relative_artifact(rel, allow_root=True)
            for rel in request_rels or []
        )
        if rel and rel.lower() != "index.html"
    }

    def _is_multi_file_create_item(item):
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            return False
        if _is_root_index_task(item):
            return False
        text = "\n".join(
            str(item.get(field, "") or "")
            for field in ("title", "description", "output_path")
        )
        if re.search(r"(?i)\b(repair|fix|inspect|audit)\b", text):
            return False
        if re.match(r"(?is)\s*(read|inspect|discover|survey|audit)\b", text):
            return False
        return bool(re.search(r"(?i)\b(create|add|build|generate)\b", text))

    changed = False
    replacements = {}
    split_plan = []
    for item in plan:
        if not _is_multi_file_create_item(item):
            split_plan.append(item)
            continue
        rels = _request_rels_for_plan_item(item, request_rels)
        if not rels:
            rels = _relative_artifacts_from_plan_item(item, common_root)
        rels = [
            rel for rel in rels
            if rel and rel.lower() != "index.html"
        ]
        if request_keys:
            rels = [rel for rel in rels if rel.lower() in request_keys]
        seen = set()
        rels = [
            rel for rel in rels
            if not (rel.lower() in seen or seen.add(rel.lower()))
        ]
        if len(rels) <= 1:
            split_plan.append(item)
            continue

        original_id = str(item.get("id") or "")
        replacement_ids = []
        for rel in rels:
            task_id = _unique_plan_item_id(
                split_plan,
                f"{original_id or 'create'}-{_artifact_task_id_suffix(rel)}",
            )
            replacement_ids.append(task_id)
            filename = rel.rsplit("/", 1)[-1]
            reference_contract = (
                _page_repair_reference_contract(
                    [rel],
                    request_rels,
                    common_root,
                )
                if rel.lower().startswith("pages/")
                and rel.lower().endswith((".html", ".htm"))
                else ""
            )
            if reference_contract:
                reference_contract = f"\n\n{reference_contract}"
            standard_contract = _standard_web_artifact_contract_description(
                rel, request_rels, request_text
            )
            request_excerpt = _artifact_request_excerpt(request_text, rel)
            exact_contract = (
                "Exact request excerpt for this file:\n"
                f"{request_excerpt}\n\n"
                if request_excerpt else ""
            )
            bounded_request_context = ""
            if request_text and not _request_rel_is_static_local_ref_target(rel):
                bounded = re.sub(r"\s+", " ", str(request_text)).strip()
                if len(bounded) > 900:
                    bounded = bounded[:897].rstrip() + "..."
                bounded_request_context = (
                    "Bounded user request context:\n"
                    f"{bounded}\n\n"
                    "Ground this artifact in the user's actual request. Do not "
                    "substitute a repository migration, agent implementation, "
                    "or software project plan unless the user explicitly asked "
                    "for one.\n\n"
                )
            coding_global_contract = _coding_artifact_global_contract(
                request_text, rel)
            new_item = dict(item)
            new_item["id"] = task_id
            new_item["title"] = f"Create {rel}"
            if _request_rel_is_static_local_ref_target(rel):
                new_item["description"] = (
                    f"Create exactly this requested file inside {common_root}:\n"
                    f"- {rel}\n\n"
                    "Write only this one file. Keep it direct-disk safe and "
                    "compatible with the existing site. Do not create summary "
                    "sidecars, duplicate indexes, or temporary artifacts.\n\n"
                    "Use normal relative links, stylesheets, and deferred "
                    "non-module scripts. Do not use fetch(), XMLHttpRequest, "
                    "dynamic import(), service workers, or module scripts for "
                    "local files. Do not reference local image/media/font assets "
                    "unless those exact files already exist or are owned expected "
                    "outputs."
                    f"{reference_contract}\n\n"
                    f"{exact_contract}"
                    f"{standard_contract}"
                    f"Resolved artifact path: {common_root.rstrip('/')}/{rel}. "
                    f"Create only this file: {filename}."
                )
            else:
                new_item["description"] = (
                    "Create exactly this requested non-web artifact inside "
                    f"{common_root}:\n- {rel}\n\n"
                    "Write only this one file. Keep it complete for its stated "
                    "role, but do not create summary sidecars, duplicate indexes, "
                    "web pages, temporary servers, virtual environments, or "
                    "generated caches.\n\n"
                    f"{bounded_request_context}"
                    f"{coding_global_contract}"
                    f"{exact_contract}"
                    f"Resolved artifact path: {common_root.rstrip('/')}/{rel}. "
                    f"Create only this file: {filename}."
                )
            new_item["output_path"] = f"{common_root.rstrip('/')}/{rel}"
            new_item["required_artifact_contains"] = []
            new_item["_auto_split_owner"] = True
            split_plan.append(new_item)
        if original_id:
            replacements[original_id] = replacement_ids
        changed = True

    if not changed:
        return plan

    for item in split_plan:
        if not isinstance(item, dict):
            continue
        deps = _coerce_plan_array_field(item, "depends_on")
        if not deps:
            continue
        expanded = []
        seen = set()
        for dep in deps:
            for replacement in replacements.get(str(dep), [str(dep)]):
                if replacement and replacement not in seen:
                    expanded.append(replacement)
                    seen.add(replacement)
        item["depends_on"] = expanded
    log.warning(
        "ORCH create_task_plan split multi-file create tasks into exact "
        "file owners root=%s",
        common_root,
    )
    return split_plan


def _augment_plan_with_request_artifact_tasks(
    plan,
    fallback_root="",
    request_rels=None,
    request_text="",
):
    if not isinstance(plan, list) or not request_rels:
        return plan
    common_root = _artifact_root_from_path(fallback_root)
    if not common_root:
        refs_by_item = _refs_by_plan_item(plan)
        common_root = (
            _infer_common_plan_root(plan, refs_by_item)
            or _multi_web_artifact_root(refs_by_item)
        )
    if not common_root:
        common_root = _infer_relative_output_contract_root(
            plan, request_rels
        )
    if not common_root:
        common_root = _infer_single_plan_output_root(plan)
    if not common_root:
        return plan
    narrow_repair_or_update = _plan_is_narrow_repair_or_update(plan)

    explicit_request_rels = []
    seen_explicit_request_rels = set()
    for rel in request_rels or []:
        normalized = _normalize_request_relative_artifact(
            rel, allow_root=True)
        if not normalized:
            continue
        key = normalized.lower()
        if key not in seen_explicit_request_rels:
            explicit_request_rels.append(normalized)
            seen_explicit_request_rels.add(key)

    repair_rels = set()
    effective_request_rels = []
    seen_request_rels = set()
    for rel in explicit_request_rels + _repair_request_rels_from_plan(
        plan,
        explicit_request_rels,
    ):
        normalized = _normalize_request_relative_artifact(
            rel, allow_root=True)
        if not normalized:
            continue
        key = normalized.lower()
        if key not in seen_request_rels:
            effective_request_rels.append(normalized)
            seen_request_rels.add(key)
    for rel in _repair_request_rels_from_plan(plan, effective_request_rels):
        if _request_rel_is_static_local_ref_target(rel):
            repair_rels.add(rel.lower())
    if not effective_request_rels:
        return plan
    index_request_rels = explicit_request_rels or effective_request_rels
    requested_update_html_rels = _requested_existing_html_update_rels(
        request_text)

    grouped = {}
    for rel in effective_request_rels:
        normalized = _normalize_request_relative_artifact(
            rel, allow_root=True)
        if not normalized:
            continue
        directory = (
            normalized.split("/", 1)[0].lower()
            if "/" in normalized else "__root__"
        )
        grouped.setdefault(directory, []).append(normalized)
    if not grouped:
        return plan

    augmented = list(plan)
    index_contract_text = "\n".join(
        str(part or "")
        for part in (request_text, _index_contract_text_from_plan(augmented))
        if str(part or "")
    )
    index_target = f"{common_root.rstrip('/')}/index.html"
    canonical_index_target = _canonical_expected_artifact_path(index_target)
    changed = False
    for item in augmented:
        if not isinstance(item, dict) or not _plan_item_is_implementation(item):
            continue
        item_rels = []
        output_path = _output_path_from_plan_item(item).replace("\\", "/").rstrip("/")
        canonical_output = _canonical_expected_artifact_path(output_path)
        is_index_owner = (
            bool(index_target and output_path == index_target)
            or bool(
                canonical_index_target
                and canonical_output
                and canonical_output == canonical_index_target
            )
        )
        if (
            not is_index_owner
            and not _plan_item_is_navigation_link_integration(item)
        ):
            item_rels = (
                _single_request_rel_owner_hint_for_plan_item(
                    item,
                    effective_request_rels,
                    common_root,
                )
                or _request_rels_for_plan_item(item, effective_request_rels)
            )
        if len(item_rels) == 1:
            rel = item_rels[0]
            target = f"{common_root.rstrip('/')}/{rel}".rstrip("/")
            canonical_target = _canonical_expected_artifact_path(target)
            if (
                target
                and output_path != target
                and (
                    not canonical_output
                    or not canonical_target
                    or canonical_output != canonical_target
                )
            ):
                item["output_path"] = target
                changed = True
                output_path = target
                canonical_output = canonical_target
            if rel.lower() in repair_rels:
                title = f"Repair {rel} local references"
                description = _static_site_repair_task_description(
                    common_root,
                    rel,
                    effective_request_rels,
                    request_text,
                )
                if item.get("title") != title:
                    item["title"] = title
                    changed = True
                if item.get("description") != description:
                    item["description"] = description
                    changed = True
                if item.get("profile_name") != "coder-worker":
                    item["profile_name"] = "coder-worker"
                    changed = True
                if item.get("task_type") != "implement":
                    item["task_type"] = "implement"
                    changed = True
            required = _artifact_plan_required_contains(
                rel, effective_request_rels, request_text)
            if _coerce_plan_array_field(
                item, "required_artifact_contains") != required:
                item["required_artifact_contains"] = required
                changed = True
        output_path = _output_path_from_plan_item(item).replace("\\", "/").rstrip("/")
        canonical_output = _canonical_expected_artifact_path(output_path)
        for rel in effective_request_rels:
            target = f"{common_root.rstrip('/')}/{rel}".rstrip("/")
            canonical_target = _canonical_expected_artifact_path(target)
            if (
                output_path == target
                or (
                    canonical_output
                    and canonical_target
                    and canonical_output == canonical_target
                )
            ):
                if _merge_plan_required_artifact_contains(
                    item,
                    _artifact_plan_required_contains(
                        rel, effective_request_rels, request_text),
                ):
                    changed = True
    changed = _normalize_particle_script_ownership(
        augmented,
        common_root,
        effective_request_rels,
    ) or changed
    if narrow_repair_or_update:
        return augmented
    index_gate_ids = {"auto-index-integration"}
    for item in augmented:
        if (
            isinstance(item, dict)
            and _plan_item_is_implementation(item)
            and _output_path_from_plan_item(item).replace("\\", "/").rstrip("/")
            == index_target
        ):
            item_id = str(item.get("id") or "")
            if item_id:
                index_gate_ids.add(item_id)
    created_ids = []
    ordered_directories = ["__root__", "pages", "styles", "scripts", "data"]
    ordered_directories.extend(
        directory for directory in sorted(grouped)
        if directory not in set(ordered_directories)
    )
    for directory in ordered_directories:
        rels = grouped.get(directory) or []
        if not rels:
            continue
        def append_exact_file_tasks():
            nonlocal changed

            for rel in rels:
                if directory == "__root__" and rel.lower() == "index.html":
                    continue
                if _request_rel_group_covered(
                    augmented,
                    common_root,
                    directory,
                    [rel],
                    allow_directory_coverage=False,
                    ignored_gate_ids=index_gate_ids,
                ):
                    continue
                filename = rel.rsplit("/", 1)[-1]
                task_id = _unique_plan_item_id(
                    augmented, f"auto-{_artifact_task_id_suffix(rel)}")
                is_repair = rel.lower() in repair_rels
                title = (
                    f"Repair {rel} local references"
                    if is_repair else f"Create {rel}"
                )
                extra_contract = ""
                if rel == "scripts/particles.js":
                    extra_contract = (
                        "Canvas contract: animate exactly "
                        "document.getElementById('particle-canvas'). Do not "
                        "invent or require a different id such as "
                        "particles-canvas.\n\n"
                    )
                elif (
                    rel.lower() in {"scripts/app.js", "scripts/main.js", "scripts/script.js"}
                    and _request_rels_include_particle_script(effective_request_rels)
                ):
                    extra_contract = (
                        "Script ownership boundary: scripts/particles.js owns "
                        "the particle-canvas animation and counter updates. "
                        f"{filename} must not query particle-canvas, start a "
                        "canvas animation loop, clear the canvas, or update "
                        "the counter; keep this file to page-level app "
                        "behavior that does not conflict with particles.js.\n\n"
                    )
                elif rel == "scripts/router.js":
                    extra_contract = (
                        "Router contract: keep navigation direct-disk safe. "
                        "Do not use fetch(), XMLHttpRequest, dynamic import(), "
                        "or service workers; use normal relative links and "
                        "small DOM helpers only.\n\n"
                    )
                if is_repair:
                    description = _static_site_repair_task_description(
                        common_root,
                        rel,
                        effective_request_rels,
                        request_text,
                    )
                else:
                    reference_contract = (
                        _page_repair_reference_contract(
                            [rel],
                            effective_request_rels,
                            common_root,
                        )
                        if rel.lower().startswith("pages/")
                        and rel.lower().endswith((".html", ".htm"))
                        else ""
                    )
                    if reference_contract:
                        reference_contract = f"{reference_contract}\n\n"
                    standard_contract = _standard_web_artifact_contract_description(
                        rel, effective_request_rels, request_text
                    )
                    request_excerpt = _artifact_request_excerpt(
                        request_text, rel)
                    exact_contract = (
                        "Exact request excerpt for this file:\n"
                        f"{request_excerpt}\n\n"
                        if request_excerpt else ""
                    )
                    coding_global_contract = _coding_artifact_global_contract(
                        request_text, rel)
                    is_web_artifact = (
                        directory in {"pages", "styles", "scripts", "data"}
                        or rel.lower().endswith((".html", ".htm", ".css", ".js", ".mjs", ".json", ".svg"))
                    )
                    if is_web_artifact:
                        description = (
                            f"The user asked for an exact multi-file static-site contract. "
                            f"Create or update exactly this file inside "
                            f"{common_root}:\n- {rel}\n\n"
                            f"{extra_contract}"
                            "Keep this artifact bounded enough for one reliable tool "
                            "call: make it polished and complete, but do not generate "
                            "a huge standalone document. Prefer concise sections, "
                            "shared class names, and integration hooks for the "
                            "companion CSS/JS files.\n\n"
                            "Use only normal direct-disk static-site patterns: "
                            "relative links, normal stylesheets, and deferred "
                            "non-module scripts. Do not use fetch(), "
                            "XMLHttpRequest, dynamic import(), service workers, or "
                            "module scripts for local files. Do not reference local "
                            "image/media/font assets unless those exact files are also "
                            "owned expected outputs; use HTML/CSS placeholders instead.\n\n"
                            f"{exact_contract}"
                            f"{reference_contract}"
                            f"{standard_contract}"
                            f"Resolved artifact path: {common_root.rstrip('/')}/{rel}. "
                            f"Create only this file: {filename}."
                        )
                    else:
                        description = (
                            "The user asked for an exact multi-file coding artifact. "
                            f"Create or update exactly this file inside {common_root}:\n"
                            f"- {rel}\n\n"
                            "Keep this artifact bounded enough for one reliable tool "
                            "call, but make it complete for its stated role. Follow "
                            "the functional contract from the request excerpt when "
                            "one is present. Do not create sibling files, helper "
                            "reports, temporary servers, virtual environments, or "
                            "generated caches.\n\n"
                            f"{coding_global_contract}"
                            f"{exact_contract}"
                            f"Resolved artifact path: {common_root.rstrip('/')}/{rel}. "
                            f"Create only this file: {filename}."
                        )
                augmented.append({
                    "id": task_id,
                    "title": title,
                    "description": description,
                    "depends_on": [],
                    "profile_name": "coder-worker",
                    "task_type": "implement",
                    "output_path": f"{common_root.rstrip('/')}/{rel}",
                    "required_artifact_contains": (
                        _artifact_plan_required_contains(
                            rel, effective_request_rels, request_text)
                    ),
                })
                created_ids.append(task_id)
                changed = True

        append_exact_file_tasks()
    if created_ids:
        auto_ids = set(created_ids)
        existing_owner_by_output = {}
        for item in augmented:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or "")
            if not item_id or item_id in auto_ids:
                continue
            output_path = _output_path_from_plan_item(item)
            candidate_outputs = []
            canonical = _canonical_expected_artifact_path(output_path)
            if canonical:
                candidate_outputs.append(canonical)
            for rel in _single_request_rel_owner_hint_for_plan_item(
                item,
                effective_request_rels,
                common_root,
            ):
                target = f"{common_root.rstrip('/')}/{rel}".rstrip("/")
                canonical_target = _canonical_expected_artifact_path(target)
                if canonical_target:
                    candidate_outputs.append(canonical_target)
            for candidate in candidate_outputs:
                if (
                    not candidate
                    or candidate.endswith("/index.html")
                    or not re.search(
                        r"\.[a-z0-9]{1,8}$",
                        candidate,
                        re.IGNORECASE,
                    )
                ):
                    continue
                existing_owner_by_output.setdefault(candidate, item_id)

        removed_auto_ids = {}
        deduped = []
        for item in augmented:
            if not isinstance(item, dict):
                deduped.append(item)
                continue
            item_id = str(item.get("id") or "")
            output_path = _output_path_from_plan_item(item)
            canonical = _canonical_expected_artifact_path(output_path)
            existing_owner = existing_owner_by_output.get(canonical)
            if item_id in auto_ids and existing_owner:
                removed_auto_ids[item_id] = existing_owner
                continue
            deduped.append(item)
        if removed_auto_ids:
            for item in deduped:
                if not isinstance(item, dict):
                    continue
                deps = _coerce_plan_array_field(item, "depends_on")
                if not deps:
                    continue
                replaced_deps = []
                seen_deps = set()
                for dep in deps:
                    replacement = removed_auto_ids.get(str(dep), str(dep))
                    if replacement and replacement not in seen_deps:
                        replaced_deps.append(replacement)
                        seen_deps.add(replacement)
                item["depends_on"] = replaced_deps
            augmented = deduped
            created_ids = [
                item_id for item_id in created_ids
                if item_id not in removed_auto_ids
            ]
            changed = True
            log.warning(
                "ORCH create_task_plan removed duplicate auto artifact owners: %s",
                removed_auto_ids,
            )
    augmented, existing_index_items = _dedupe_index_output_owners(
        augmented, index_target)
    augmented = _dedupe_duplicate_artifact_output_owners(augmented)
    augmented = _prune_forbidden_request_artifact_tasks(
        augmented,
        common_root,
        effective_request_rels,
    )
    canonical_index_target = _canonical_expected_artifact_path(index_target)
    existing_index_items = [
        item
        for item in augmented
        if (
            isinstance(item, dict)
            and _plan_item_is_implementation(item)
            and (
                _output_path_from_plan_item(item).replace("\\", "/").rstrip("/")
                == index_target
                or (
                    canonical_index_target
                    and _canonical_expected_artifact_path(
                        _output_path_from_plan_item(item)
                    )
                    == canonical_index_target
                )
            )
        )
    ]
    integration_task_ids = []
    dependency_ids = _request_artifact_dependency_ids(
        augmented,
        common_root,
        index_request_rels,
        ignored_gate_ids=index_gate_ids,
    )
    needs_index_integration = any(
        _request_rel_is_static_local_ref_target(rel)
        for rel in index_request_rels
    )
    if dependency_ids and needs_index_integration:
        if existing_index_items:
            for item in existing_index_items:
                item_id = str(item.get("id") or "")
                safe_dependency_ids = _acyclic_dependency_ids(
                    augmented, item_id, dependency_ids)
                item["title"] = "Update index.html integration shell"
                item["description"] = _index_integration_description(
                    common_root,
                    index_request_rels,
                    index_contract_text,
                )
                _merge_plan_depends_on(item, safe_dependency_ids)
                item["profile_name"] = "coder-worker"
                item["task_type"] = "implement"
                item["output_path"] = index_target
                item["required_artifact_contains"] = (
                    _index_required_artifact_contains(
                        common_root,
                        index_request_rels,
                        index_contract_text,
                    )
                )
                if item_id:
                    integration_task_ids.append(item_id)
            changed = True
        else:
            task_id = _unique_plan_item_id(augmented, "auto-index-integration")
            safe_dependency_ids = _acyclic_dependency_ids(
                augmented, task_id, dependency_ids)
            integration_task_ids.append(task_id)
            augmented.append({
                "id": task_id,
                "title": "Update index.html integration shell",
                "description": _index_integration_description(
                    common_root,
                    index_request_rels,
                    index_contract_text,
                ),
                "depends_on": safe_dependency_ids,
                "profile_name": "coder-worker",
                "task_type": "implement",
                "output_path": index_target,
                "required_artifact_contains": (
                    _index_required_artifact_contains(
                        common_root,
                        index_request_rels,
                        index_contract_text,
                    )
                ),
            })
            changed = True
    existing_update_ids = []
    existing_item_outputs = {
        _canonical_expected_artifact_path(_output_path_from_plan_item(item))
        for item in augmented
        if isinstance(item, dict)
    }
    for rel in requested_update_html_rels:
        normalized = _normalize_request_relative_artifact(rel, allow_root=True)
        if not normalized or normalized.lower() == "index.html":
            continue
        target = f"{common_root.rstrip('/')}/{normalized}"
        canonical_target = _canonical_expected_artifact_path(target)
        if canonical_target in existing_item_outputs:
            continue
        path = _normalize_expected_path(target)
        if not path or not os.path.isfile(path):
            continue
        task_id = _unique_plan_item_id(
            augmented, f"auto-{_artifact_task_id_suffix(normalized)}-integration")
        safe_dependency_ids = _acyclic_dependency_ids(
            augmented, task_id, dependency_ids)
        existing_update_ids.append(task_id)
        augmented.append({
            "id": task_id,
            "title": f"Update {normalized} integration shell",
            "description": _html_update_integration_description(
                common_root,
                normalized,
                index_request_rels,
            ),
            "depends_on": safe_dependency_ids,
            "profile_name": "coder-worker",
            "task_type": "implement",
            "output_path": target,
            "required_artifact_contains": (
                _html_update_required_artifact_contains(
                    common_root,
                    normalized,
                    index_request_rels,
                )
            ),
        })
        changed = True
    if existing_update_ids:
        integration_task_ids.extend(existing_update_ids)
        augmented = _prune_broad_navigation_integration_tasks(
            augmented,
            requested_update_html_rels,
            integration_task_ids,
        )
    if changed and (created_ids or (integration_task_ids and repair_rels)):
        gate_ids = list(integration_task_ids) or list(created_ids)
        gate_ids = [item for item in gate_ids if item]
        for item in augmented:
            if not isinstance(item, dict) or not _plan_item_is_review(item):
                continue
            safe_gate_ids = _acyclic_dependency_ids(
                augmented, str(item.get("id") or ""), gate_ids)
            _merge_plan_depends_on(item, safe_gate_ids)
    if changed:
        log.warning(
            "ORCH create_task_plan augmented explicit artifact request "
            "with default artifact tasks root=%s groups=%s",
            common_root,
            sorted(grouped),
        )
    return augmented


_MISSING = object()


def _embedded_plan_key_value(item, field):
    """Repair local-model form keys like ``profile_name coder-worker``.

    Some tool-call parsers flatten a key/value pair into the key and leave the
    actual value empty. Treat the suffix as the field value so routing metadata
    is not silently lost.
    """
    if not isinstance(item, dict):
        return _MISSING
    exact_alternates = {f"{field}:", f"{field}="}
    for key, value in item.items():
        if not isinstance(key, str):
            continue
        stripped = key.strip()
        if stripped in exact_alternates:
            return value
        for sep in (" ", ":", "="):
            prefix = f"{field}{sep}"
            if not stripped.startswith(prefix):
                continue
            suffix = stripped[len(prefix):].strip(" :=")
            if suffix and not re.fullmatch(r"\[\d*\]?", suffix):
                return suffix
            return value
    return _MISSING


def _coerce_plan_array_field(item, field):
    """Accept OpenAI form-style array keys such as depends_on[]/depends_on[0]."""
    def _coerce_values(values):
        out = []
        for value in values:
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                out.extend(_coerce_values(value))
                continue
            stripped = str(value).strip()
            if not stripped or stripped in {"[]", "null", "None", "none"}:
                continue
            if stripped.startswith("["):
                try:
                    decoded = json.loads(stripped)
                except (TypeError, ValueError, json.JSONDecodeError):
                    decoded = None
                if isinstance(decoded, list):
                    out.extend(_coerce_values(decoded))
                    continue
            if "," in stripped:
                out.extend(part.strip() for part in stripped.split(",")
                           if part.strip())
                continue
            out.append(stripped)
        return out

    if not isinstance(item, dict):
        return []
    if field in item:
        raw = item.get(field)
    elif f"{field}[]" in item:
        raw = item.get(f"{field}[]")
    else:
        embedded = _embedded_plan_key_value(item, field)
        if embedded is not _MISSING:
            raw = embedded
            if raw is None:
                return []
            if isinstance(raw, (list, tuple)):
                return _coerce_values(raw)
            return _coerce_values([raw])
        indexed = []
        prefix = f"{field}["
        for key, value in item.items():
            if not isinstance(key, str) or not key.startswith(prefix) or not key.endswith("]"):
                continue
            index = key[len(prefix):-1]
            try:
                order = int(index)
            except ValueError:
                order = 10_000 + len(indexed)
            indexed.append((order, value))
        if not indexed:
            return []
        return _coerce_values(
            value for _order, value in sorted(indexed, key=lambda pair: pair[0])
        )

    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        values = raw
    elif isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            try:
                decoded = json.loads(stripped)
            except (TypeError, ValueError, json.JSONDecodeError):
                decoded = None
            if isinstance(decoded, list):
                values = decoded
            else:
                values = [stripped]
        else:
            values = [part.strip() for part in stripped.split(",")]
    else:
        values = [raw]
    return _coerce_values(values)


def _coerce_plan_scalar_field(item, field, default=None):
    if not isinstance(item, dict):
        return default
    for key in (field, f"{field}:", f"{field}=", f"{field}[]", f"{field}[0]"):
        if key not in item:
            continue
        value = item.get(key)
        if isinstance(value, (list, tuple)):
            return value[0] if value else default
        return value
    embedded = _embedded_plan_key_value(item, field)
    if embedded is not _MISSING:
        if isinstance(embedded, (list, tuple)):
            return embedded[0] if embedded else default
        return embedded
    return default


_READONLY_FILE_TASK_RE = re.compile(
    r"\b(inspect|read|review|summari[sz]e|check|look at|open)\b",
    re.I,
)
_FILE_EXT_RE = r"(?:md|py|js|ts|tsx|jsx|json|yaml|yml|txt|css|html|mjs|cjs|sh|ps1|bat|ini|toml|cfg|env|log|csv|xml)"
_FILE_PATH_TASK_RE = re.compile(
    rf"(?:^|[\s`'\"])(?:(?:[A-Za-z]:[\\/])|(?:\.{{1,2}}[\\/])|/|(?:[A-Za-z0-9_.-]+[\\/]))"
    rf"(?:[A-Za-z0-9_.-]+[\\/])*[A-Za-z0-9_.-]+\.{_FILE_EXT_RE}\b|"
    rf"\b[A-Za-z0-9_.-]+\.{_FILE_EXT_RE}\b",
    re.I,
)
_READONLY_REQUEST_RE = re.compile(
    r"\b(inspect|read|review|summari[sz]e|check|look at)\b",
    re.I,
)
_IMPLEMENTATION_REQUEST_RE = re.compile(
    r"\b(build|create|write|edit|modify|update|fix|repair|implement|generate|make)\b",
    re.I,
)


def _plan_item_needs_readonly_file_budget(item) -> bool:
    """Return true for narrow read-only tasks that must inspect local files."""
    if not isinstance(item, dict):
        return False
    text = " ".join(
        str(item.get(key) or "")
        for key in ("title", "description", "output_path", "path")
    )
    return bool(_READONLY_FILE_TASK_RE.search(text) and _FILE_PATH_TASK_RE.search(text))


def _plan_has_implementation_intent(plan) -> bool:
    """Detect implement/coder intent before read-only plan rewriting runs."""
    if not isinstance(plan, list):
        return False
    implementation_types = {
        "implement",
        "implementation",
        "build",
        "create",
        "write",
        "edit",
        "modify",
        "update",
        "add",
        "repair",
        "fix",
        "integrate",
    }
    non_implementation_types = {
        "review",
        "verify",
        "verification",
        "test",
        "audit",
        "explore",
        "inspect",
        "inventory",
        "read",
        "research",
    }
    for item in plan:
        if not isinstance(item, dict):
            continue
        task_type = str(item.get("task_type", "") or "").strip().lower()
        profile = str(item.get("profile_name", "") or "").strip().lower()
        if task_type in implementation_types:
            return True
        if "coder-worker" in profile:
            return True
        if task_type in non_implementation_types:
            continue
        text = " ".join(
            str(item.get(field, "") or "")
            for field in ("title", "description", "output_path", "path")
        )
        positive_text = re.sub(
            r"(?i)\bdo\s+not\s+(?:edit|modify|write|change|create|add|make)\b",
            "",
            text,
        )
        if re.search(
            r"(?i)\b(implement|write|edit|modify|update|add|build|"
            r"create|repair|fix|integrate)\b",
            positive_text,
        ):
            return True
    return False


def _coerce_min_plan_steps(value, minimum: int) -> int:
    try:
        current = int(value)
    except (TypeError, ValueError):
        current = 0
    return max(int(minimum), current)


def _extract_request_file_paths(text: str) -> list[str]:
    if not text:
        return []
    paths: list[str] = []
    for match in _FILE_PATH_TASK_RE.finditer(text):
        # Trim surrounding prose punctuation asymmetrically. A symmetric
        # ``strip(... '.')`` turns hidden project paths such as
        # ``.setup_state/report.html`` into the nonexistent
        # ``setup_state/report.html``.
        raw = match.group(0).lstrip(" \t\r\n`'\"")
        raw = raw.rstrip(" \t\r\n`'\".,:;)")
        if not raw or raw.lower().startswith(("http://", "https://")):
            continue
        paths.append(raw)
    return paths[:8]


def _normalize_readonly_file_inspection_plan(plan, request_text: str):
    """Apply resource hints without inventing or replacing planner tasks."""
    if not isinstance(plan, list) or not plan:
        return plan
    request_text = str(request_text or "")
    implementation_request = bool(_IMPLEMENTATION_REQUEST_RE.search(request_text))
    requires_implementation_work = _request_requires_implementation_work(request_text)
    explicit_readonly_request = bool(re.search(
        r"\bread[- ]only\b|"
        r"\bonly\s+(?:inspect|read|review|summari[sz]e|check)\b|"
        r"\bdo\s+not\s+(?:edit|modify|write|create|add|make)\s+"
        r"(?:anything|files?|changes?|the\s+(?:repo|repository|project|directory|codebase))\b",
        request_text,
        re.I,
    ))
    if implementation_request and not re.search(
        r"\bdo\s+not\s+(?:edit|modify|write|create|add|make)\s+"
        r"(?:anything|files?|changes?|the\s+(?:repo|repository|project|directory|codebase))\b",
        request_text,
        re.I,
    ):
        read_only_override = False
    else:
        read_only_override = explicit_readonly_request
    if (
        _plan_has_implementation_work(plan)
        and requires_implementation_work
    ):
        return plan
    if (
        requires_implementation_work
        and _plan_has_implementation_intent(plan)
    ):
        return plan
    if (
        not _READONLY_REQUEST_RE.search(request_text)
        or (implementation_request and not read_only_override)
    ):
        return plan
    for item in plan:
        if not isinstance(item, dict):
            continue
        if _plan_item_needs_readonly_file_budget(item):
            item["max_steps"] = _coerce_min_plan_steps(item.get("max_steps"), 8)
            item.setdefault("tool_categories", ["filesystem"])
    return plan


def _append_unique_list_field(item: dict, field: str, values: list[str]) -> None:
    existing = _coerce_plan_array_field(item, field)
    seen = {str(value) for value in existing}
    merged = list(existing)
    for value in values:
        if value not in seen:
            merged.append(value)
            seen.add(value)
    if merged:
        item[field] = merged


def _normalize_readonly_probe_plan(plan):
    """Constrain common read-only orchestrator probes to the intended tools."""
    if not isinstance(plan, list):
        return plan
    non_synthesis_ids: list[str] = []
    for item in plan:
        if not isinstance(item, dict):
            continue
        text = " ".join(
            str(item.get(key) or "")
            for key in ("id", "title", "description")
        ).lower()
        is_synthesis = bool(re.search(r"\b(synthesi[sz]e|pass/fail|verdict)\b", text))
        if not is_synthesis and item.get("id"):
            non_synthesis_ids.append(str(item.get("id")))
        if "fleet_status" in text or "check_gpus" in text or "model/fleet" in text or "fleet state" in text:
            item["max_steps"] = _coerce_min_plan_steps(item.get("max_steps"), 6)
            _append_unique_list_field(item, "tool_filter_floor", ["fleet_status", "check_gpus"])
            _append_unique_list_field(item, "tool_categories", ["fleet"])
        if "app_mesh_summary" in text or "app mesh" in text or "media mesh" in text:
            item["max_steps"] = _coerce_min_plan_steps(item.get("max_steps"), 6)
            _append_unique_list_field(item, "tool_filter_floor", ["app_mesh_summary"])
            _append_unique_list_field(item, "tool_categories", ["apps"])
        if is_synthesis and non_synthesis_ids and not _coerce_plan_array_field(item, "depends_on"):
            item["depends_on"] = list(non_synthesis_ids)
    return plan


def _strip_plan_item_keys(item):
    """Recover task dicts whose JSON keys contain accidental whitespace."""
    if not isinstance(item, dict):
        return item
    normalized = {}
    for key, value in item.items():
        if isinstance(key, str):
            clean_key = key.strip().strip("*").strip()
            clean_key = clean_key.rstrip(' \t\r\n:=\\"\'*').strip()
        else:
            clean_key = key
        if clean_key in normalized and normalized[clean_key] not in (None, ""):
            continue
        normalized[clean_key] = value
    return normalized


def _coerce_plan_file_owner_hint(item):
    if not isinstance(item, dict):
        return ""
    raw_values = []
    for alias in ("file_owner", "file_ownership", "file", "path", "target_file"):
        values = _coerce_plan_array_field(item, alias)
        if values:
            raw_values = values
            break
        value = _coerce_plan_scalar_field(item, alias, _MISSING)
        if value is not _MISSING and value not in (None, ""):
            raw_values = _coerce_plan_array_field({alias: value}, alias) or [
                str(value).strip()
            ]
            break
    values = []
    for value in raw_values:
        text = str(value or "").strip().strip("`'\"")
        if not text or text.lower() in {"read-only", "readonly", "none", "null"}:
            continue
        values.append(text.replace("\\", "/"))
    if not values:
        return ""
    if len(values) == 1:
        return values[0]
    directories = []
    for value in values:
        if "/" not in value:
            return ", ".join(values)
        directories.append(value.rsplit("/", 1)[0])
    first_dir = directories[0].rstrip("/")
    if first_dir and all(directory.rstrip("/") == first_dir for directory in directories):
        return f"{first_dir}/"
    return ", ".join(values)


def _normalize_plan_item_fields(item):
    """Copy recoverable malformed tool fields into canonical task keys."""
    if not isinstance(item, dict):
        return item
    item = _strip_plan_item_keys(item)
    normalized = dict(item)
    if not str(normalized.get("id") or "").strip():
        for alias in ("task_id", "taskId", "task", "name"):
            value = _coerce_plan_scalar_field(item, alias, _MISSING)
            if value is not _MISSING and value not in (None, ""):
                normalized["id"] = str(value)
                break
    if "depends_on" not in normalized:
        for alias in ("dependencies", "depends", "requires", "after"):
            values = _coerce_plan_array_field(item, alias)
            if values or alias in item:
                normalized["depends_on"] = values
                break
    if not str(normalized.get("output_path") or "").strip():
        owner_hint = _coerce_plan_file_owner_hint(item)
        if owner_hint:
            normalized["output_path"] = owner_hint
    for field in (
        "title",
        "description",
        "profile_name",
        "task_type",
        "model_tier",
        "system_prompt",
        "tool_format",
        "output_path",
        "port",
        "max_steps",
    ):
        value = _coerce_plan_scalar_field(item, field, _MISSING)
        if value is not _MISSING and value not in (None, ""):
            normalized[field] = value
    for field in (
        "depends_on",
        "required_capabilities",
        "tool_filter_floor",
        "tool_categories",
        "allowed_tools",
        "disallowed_tools",
    ):
        values = _coerce_plan_array_field(item, field)
        if values or field in item:
            normalized[field] = values
    title_text = str(normalized.get("title") or "")
    task_type_text = str(normalized.get("task_type") or "").strip().lower()
    profile_text = str(normalized.get("profile_name") or "").strip().lower()
    task_type_missing = (
        not task_type_text
        or task_type_text in {"null", "none", "[]"}
        or not task_type_text.strip(" ,;:.=\\\"'`*")
    )
    positive_task_text = re.sub(
        r"(?i)\bdo\s+not\s+(?:edit|modify|write|change|create|add|make)\b",
        "",
        f"{title_text}\n{normalized.get('description', '')}",
    )
    read_only_title = bool(re.search(
        r"(?i)^\s*(?:read[- ]?only|read|inspect|scan|review|verify|"
        r"verification|audit|check)\b",
        title_text,
    ))
    if (
        task_type_missing
        and not read_only_title
        and re.search(
            r"(?i)\b(implement|write|edit|modify|update|add|build|"
            r"repair|fix)\b",
            positive_task_text,
        )
    ):
        normalized["task_type"] = "implement"
        task_type_text = "implement"
    browser_profile_hint = _browser_plan_profile_hint(normalized)
    comfy_profile_hint = _comfy_plan_profile_hint(normalized)
    creator_profile_hint = _creator_plan_profile_hint(normalized)
    if (
        browser_profile_hint
        and profile_text in {"", "default", "auto", "fast", "balanced"}
    ):
        normalized["profile_name"] = browser_profile_hint
    elif (
        comfy_profile_hint
        and profile_text in {"", "default", "auto", "fast", "balanced"}
    ):
        normalized["profile_name"] = comfy_profile_hint
    elif (
        creator_profile_hint
        and profile_text in {"", "default", "auto", "fast", "balanced"}
    ):
        normalized["profile_name"] = creator_profile_hint
    elif (
        task_type_text in {"implement", "implementation", "build", "edit", "repair", "fix"}
        and profile_text in {"", "default", "auto", "fast", "balanced"}
    ):
        normalized["profile_name"] = "coder-worker"
    elif (
        task_type_text in {"test", "tests", "testing", "verify", "verification"}
        and profile_text in {"", "default", "auto", "fast", "balanced"}
    ):
        normalized["profile_name"] = "test-engineer"
    elif (
        task_type_text in {"review", "audit", "critic", "critique"}
        and profile_text in {"", "default", "auto", "fast", "balanced"}
    ):
        normalized["profile_name"] = "code-reviewer"
    if not str(normalized.get("description") or "").strip():
        title = str(normalized.get("title") or normalized.get("id") or "task").strip()
        output_path = str(normalized.get("output_path") or "").strip()
        if re.search(r"(?i)\b(review|verify|verification|audit)\b", title):
            normalized["description"] = (
                f"{title}. Review the requested artifacts and report any "
                "blocking integration or verification issues."
            )
        elif output_path:
            normalized["description"] = (
                f"{title}. Implement the artifact(s) assigned to {output_path} "
                "and satisfy the user's integration contract."
            )
        else:
            normalized["description"] = (
                f"{title}. Complete the assigned task according to the user's "
                "request and the surrounding task plan."
            )
    return normalized


_GENERIC_PLAN_PROFILE_NAMES = {
    "",
    "default",
    "auto",
    "fast",
    "balanced",
    "cheap",
    "small",
    "strong",
    "smart",
    "quality",
    "max-quality",
}

_BROAD_PLAN_PROFILE_NAMES = {
    "app-builder",
    "coder-worker",
    "code-reviewer",
    "test-engineer",
}
_CREATOR_RUNTIME_PROFILE_NAMES = {
    "comfyui-specialist",
    "image-creator",
    "video-creator",
    "audio-creator",
    "speech-specialist",
    "real-media-specialist",
    "omni-technical-specialist",
    "video-editor-specialist",
    "video-editor-technical-specialist",
    "github-specialist",
    "mail-specialist",
    "communications-specialist",
}


def _canonical_plan_profile_name(item, profile_name="", task_type=""):
    """Infer specialist profiles when a local model emits only task_type/tier.

    Weak local models often produce ``model_tier`` while omitting
    ``profile_name``. Treat missing/default/tier-word profiles as unspecified,
    but preserve explicit specialist profiles.
    """
    raw_profile = str(profile_name or "").strip()
    normalized_profile = raw_profile.lower()
    # Runtime creator work must keep its app tools even when a planner emits a
    # broad coding/review profile.  Source-code work is excluded inside the
    # hint functions, so an actual implementation task still retains the
    # explicitly requested coding profile.
    if normalized_profile in _BROAD_PLAN_PROFILE_NAMES:
        connector_profile_hint = _connector_plan_profile_hint(item)
        if connector_profile_hint:
            return connector_profile_hint
        comfy_profile_hint = _comfy_plan_profile_hint(item)
        if comfy_profile_hint:
            return comfy_profile_hint
        creator_profile_hint = _creator_plan_profile_hint(item)
        if creator_profile_hint:
            return creator_profile_hint
    if normalized_profile not in _GENERIC_PLAN_PROFILE_NAMES:
        return raw_profile

    normalized_task_type = str(task_type or "").strip().lower()
    item_text = " ".join(
        str(item.get(field, "") or "")
        for field in ("id", "title", "description", "task_type")
    ).lower()
    browser_profile_hint = _browser_plan_profile_hint(item)
    if browser_profile_hint:
        return browser_profile_hint
    connector_profile_hint = _connector_plan_profile_hint(item)
    if connector_profile_hint:
        return connector_profile_hint
    comfy_profile_hint = _comfy_plan_profile_hint(item)
    if comfy_profile_hint:
        return comfy_profile_hint
    creator_profile_hint = _creator_plan_profile_hint(item)
    if creator_profile_hint:
        return creator_profile_hint
    if normalized_task_type in {"app", "application", "game", "app-build", "tool-build"} or re.search(
        r"\b(?:build|create|implement)\b.{0,40}\b(?:app|application|game|coding tool|developer tool)\b",
        item_text,
    ):
        return "app-builder"
    if normalized_task_type in {"implement", "implementation", "build", "edit", "repair", "fix"}:
        return "coder-worker"
    if normalized_task_type in {"review", "audit", "critic", "critique"}:
        return "code-reviewer"
    if normalized_task_type in {"test", "tests", "testing", "verify", "verification"}:
        return "test-engineer"
    if _plan_item_is_implementation(item):
        return "coder-worker"
    if _plan_item_is_review(item):
        text = " ".join(
            str(item.get(field, "") or "")
            for field in ("id", "title", "description", "task_type")
        ).lower()
        if re.search(r"\b(test|pytest|unit|smoke|verify|verification)\b", text):
            return "test-engineer"
        return "code-reviewer"
    return raw_profile or "default"


def _post_plan_artifact_failure_reason(task):
    return (
        _missing_expected_artifact_reason(task)
        or _artifact_content_contract_reason(task)
        or _unchanged_expected_update_reason(task)
    )


def _apply_post_plan_artifact_verification(tasks, results):
    """Reconcile task results with the final expected artifact state."""
    if not tasks or not results:
        return results
    task_by_id = {str(getattr(task, "id", "")): task for task in tasks}
    verified = []
    for result in results:
        if not isinstance(result, dict):
            verified.append(result)
            continue
        task = task_by_id.get(str(result.get("id", "")))
        if not task:
            verified.append(result)
            continue
        if not _task_is_implementation(task):
            verified.append(result)
            continue
        artifact_failure = _post_plan_artifact_failure_reason(task)
        if result.get("status") == "completed" and not artifact_failure:
            verified.append(result)
            continue
        if result.get("status") == "completed":
            fixed = dict(result)
            fixed["status"] = "failed"
            fixed["result"] = ""
            fixed["error"] = (
                "post-plan artifact verification failed: "
                f"{artifact_failure}"
            )
            verified.append(fixed)
            continue
        paths = _expected_artifact_paths(task)
        if (
            result.get("status") in {
                "failed", "cancelled", "blocked", "pending", "ready", "running",
            }
            and paths
            and not artifact_failure
            and all(os.path.isfile(p) for p in paths)
        ):
            fixed = dict(result)
            fixed["status"] = "completed"
            fixed["result"] = (
                "post-plan artifact verification passed after repair; "
                "previous task failure superseded by final artifact state."
            )
            fixed["error"] = None
            verified.append(fixed)
            continue
        if (
            result.get("status") in {"pending", "ready", "running"}
            and paths
            and artifact_failure
        ):
            fixed = dict(result)
            fixed["status"] = "failed"
            fixed["result"] = ""
            fixed["error"] = (
                "post-plan artifact verification failed before task completed: "
                f"{artifact_failure}"
            )
            verified.append(fixed)
            continue
        verified.append(result)
    return verified


_INCOMPLETE_TASK_STATUSES = {
    "failed",
    "cancelled",
    "blocked",
    "pending",
    "ready",
    "running",
}


_NONRETRYABLE_TASK_ERROR_RE = re.compile(
    r"(?is)\bBLOCKED:|outside allowed director(?:y|ies)|"
    r"blocked by policy|permission denied|path traversal"
)


def _nonretryable_task_ids_with_dependents(tasks, current_by_id):
    task_by_id = {
        str(getattr(task, "id", "") or ""): task
        for task in tasks or []
    }
    blocked_ids = {
        task_id
        for task_id, result in current_by_id.items()
        if result.get("status") in _INCOMPLETE_TASK_STATUSES
        and (
            result.get("status") == "blocked"
            or str(
                (getattr(task_by_id.get(task_id), "agent_config", None) or {})
                .get("profile_name", "")
            ).strip().lower() == "receipt-reviewer"
            or _NONRETRYABLE_TASK_ERROR_RE.search(
                str(result.get("error") or result.get("result") or "")
            )
        )
    }
    changed = True
    while changed:
        changed = False
        for task in tasks or []:
            task_id = str(getattr(task, "id", "") or "")
            dependencies = {str(dep) for dep in getattr(task, "depends_on", [])}
            if task_id not in blocked_ids and dependencies & blocked_ids:
                blocked_ids.add(task_id)
                changed = True
    return blocked_ids


def _repair_incomplete_task_plan_results(
        tasks, results, pool, middleware=None, log_label="ORCH task_plan"):
    """Rerun incomplete tasks after post-plan artifact verification.

    Weak local models often complete most files, then leave a dependent exact
    artifact pending or half-started. The executor returns the full ledger in
    that case; this helper turns that ledger into bounded repair passes instead
    of letting the chat stream end with missing files.
    """
    if not tasks or not results or pool is None:
        return results
    try:
        repair_passes = max(
            0,
            int(os.environ.get("TQ_TASK_PLAN_REPAIR_PASSES", "2")),
        )
    except (TypeError, ValueError):
        repair_passes = 2
    for repair_idx in range(repair_passes):
        current_by_id = {
            str(r.get("id", "")): r
            for r in results
            if isinstance(r, dict)
        }
        incomplete_ids = {
            task_id
            for task_id, result in current_by_id.items()
            if result.get("status") in _INCOMPLETE_TASK_STATUSES
        }
        nonretryable_ids = _nonretryable_task_ids_with_dependents(
            tasks, current_by_id)
        if nonretryable_ids:
            log.info(
                "%s repair skipping non-retryable task chain: %s",
                log_label, sorted(nonretryable_ids),
            )
            incomplete_ids.difference_update(nonretryable_ids)
        if not incomplete_ids:
            break

        repair_tasks = []
        for task in tasks:
            task_id = str(getattr(task, "id", "") or "")
            if task_id not in incomplete_ids:
                continue
            repair_deps = [
                dep for dep in getattr(task, "depends_on", [])
                if str(dep) in incomplete_ids
            ]
            repair_tasks.append(Task(
                id=task.id,
                title=task.title,
                description=task.description,
                depends_on=repair_deps,
                agent_config=dict(task.agent_config or {}),
            ))
        if not repair_tasks:
            break

        log.warning(
            "%s repair pass %d: rerunning %d incomplete task(s): %s",
            log_label,
            repair_idx + 1,
            len(repair_tasks),
            [task.id for task in repair_tasks],
        )
        repair_queue = TaskQueue()
        _set_current_queue(repair_queue)
        pool._last_queue = repair_queue
        try:
            repair_queue.add_batch(repair_tasks)
        except Exception as e:
            log.error("%s repair invalid task graph: %s", log_label, e)
            break

        old_fail_fast = getattr(pool, "_task_dag_fail_fast", None)
        pool._task_dag_fail_fast = False
        try:
            repair_executor = TaskExecutor(
                repair_queue,
                pool,
                middleware=middleware,
                replan_callback=make_review_fix_replan_callback(),
            )
            repair_results = repair_executor.execute()
        finally:
            if old_fail_fast is None:
                try:
                    delattr(pool, "_task_dag_fail_fast")
                except AttributeError:
                    pass
            else:
                pool._task_dag_fail_fast = old_fail_fast

        merged_by_id = dict(current_by_id)
        for result in repair_results:
            if isinstance(result, dict) and result.get("id"):
                merged_by_id[str(result["id"])] = result
        ordered_results = [
            merged_by_id[str(task.id)]
            for task in tasks
            if str(task.id) in merged_by_id
        ]
        results = _apply_post_plan_artifact_verification(
            tasks,
            ordered_results,
        )
        results = _mark_repaired_review_failures_superseded(results)
    return results


def _failed_plan_ids_are_supersedable_artifact_tasks(plan, failed_ids):
    if not plan or not failed_ids:
        return False
    by_id = {
        str(item.get("id", "")): item
        for item in plan
        if isinstance(item, dict)
    }
    for failed_id in failed_ids:
        item = by_id.get(str(failed_id or ""))
        if not item:
            return False
        if not _output_path_from_plan_item(item):
            return False
        if not _plan_item_is_implementation(item):
            return False
    return True


_DELIVERY_TASK_TYPE_RE = re.compile(
    r"(?i)\b(implement|integrate|test|review|security|repair|fix|write|edit)\b"
)
_DELIVERY_WORK_RE = re.compile(
    r"(?i)\b("
    r"implement|implemented|create|created|write|wrote|edit|edited|modify|"
    r"modified|update|updated|add|added|build|built|repair|repaired|"
    r"fix|fixed|"
    r"integrate|integrated|test|tested|review|reviewed|verify|verified"
    r")\b"
)
_READ_ONLY_TASK_RE = re.compile(
    r"(?i)\b(inspect|inventory|survey|summari[sz]e|analy[sz]e|explore|"
    r"discover|map|list|read)\b"
)
_REQUEST_READ_ONLY_RE = re.compile(
    r"(?i)\b(read[- ]?only|no\s+edits?|do\s+not\s+(?:edit|modify|write|change))\b"
)
_REQUEST_REQUIRES_IMPLEMENTATION_RE = re.compile(
    r"(?i)\b("
    r"build|create|make|generate|implement|write|edit|modify|update|"
    r"add|expand|improve|repair|fix|turn\s+it\s+into|polish|larger"
    r")\b"
)
_REQUEST_RUNTIME_STATUS_PROBE_RE = re.compile(
    r"(?is)\b(smoke|check|report|show|what|which|list|status)\b"
    r".{0,120}\b(fleet|model|endpoint|gpu|gpus|vram|slots?|context|"
    r"mmproj|bridge|server|health)\b|"
    r"\b(fleet|model|endpoint|gpu|gpus|vram|slots?|context|mmproj|"
    r"bridge|server|health)\b.{0,120}"
    r"\b(smoke|check|report|show|what|which|list|status)\b"
)
_REQUEST_ARTIFACT_OR_UI_TARGET_RE = re.compile(
    r"(?i)\b(html|css|javascript|js|python|py|file|directory|project|"
    r"codebase|component|page|canvas|button|form|screen|view|route|"
    r"workflow|n8n|video|audio|image|tts|subtitle|artifact)\b"
)


def _request_requires_implementation_work(text):
    text = str(text or "")
    if not text.strip():
        return False
    # Remove bounded negative-action clauses before looking for delivery
    # verbs.  A read-only runtime probe commonly says, for example,
    # "do not start, stop, install, update, download, or submit anything".
    # Treating the negated ``update`` as a positive implementation request
    # forces weak models into a bogus create_task_plan repair loop.  Stop the
    # removal at contrast words so "do not inspect, but fix it" still retains
    # the positive instruction.
    positive_text = re.sub(
        r"(?is)\b(?:do\s+not|don't|never)\s+"
        r"[^.!?\n;]{0,240}?(?=\b(?:but|instead)\b|[.!?\n;]|$)",
        "",
        text,
    )
    positive_text = re.sub(
        r"(?i)\bdo\s+not\s+(?:edit|modify|write|change|create|add|make)\b",
        "",
        positive_text,
    )
    positive_text = re.sub(
        r"(?i)\b(?:do\s+not|don't|never)\s+(?:use|call)\s+"
        r"(?:any\s+)?[^.!?\n]{0,120}\btools?\b",
        "",
        positive_text,
    )
    positive_text = re.sub(
        r"(?i)\bwithout\s+(?:using|calling)\s+"
        r"[^.!?\n]{0,120}\btools?\b",
        "",
        positive_text,
    )
    strong_implementation = bool(re.search(
        r"(?i)\b(implement|write|edit|modify|update|add|expand|improve|"
        r"repair|fix|build|polish)\b",
        positive_text,
    ))
    if _REQUEST_READ_ONLY_RE.search(text) and not strong_implementation:
        return False
    if (
        _REQUEST_RUNTIME_STATUS_PROBE_RE.search(text)
        and not _REQUEST_ARTIFACT_OR_UI_TARGET_RE.search(text)
    ):
        return False
    return bool(_REQUEST_REQUIRES_IMPLEMENTATION_RE.search(positive_text))


def _plan_has_implementation_work(plan):
    return any(_plan_item_is_implementation(item) for item in plan or [])


def _task_has_terminal_delivery_work(task, result):
    """Return True when a completed task can satisfy a coding request.

    A read-only inventory can be useful, but it must not trip the
    unified orchestrator success latch by itself. Broad directory-change prompts
    need a second pass that actually edits, tests, or reviews artifacts.
    """
    if not task:
        return False
    cfg = getattr(task, "agent_config", None) or {}
    task_type = str(cfg.get("task_type", "") or "")
    if _DELIVERY_TASK_TYPE_RE.search(task_type):
        return True
    if _task_is_review(task):
        return True
    if _expected_artifact_paths(task):
        return True
    fields = [
        getattr(task, "title", ""),
        getattr(task, "description", ""),
        str((result or {}).get("result", "") if isinstance(result, dict) else ""),
    ]
    text = " ".join(str(v) for v in fields if v)
    if not _DELIVERY_WORK_RE.search(text):
        return False
    title = str(getattr(task, "title", "") or "")
    if _READ_ONLY_TASK_RE.search(title) and not re.search(
        r"(?i)\b(create|write|edit|modify|update|add|build|repair|integrate|"
        r"test|review|verify)\b",
        title,
    ):
        return False
    return True


def _task_plan_has_terminal_delivery_work(tasks, results):
    task_by_id = {str(getattr(task, "id", "")): task for task in tasks or []}
    for result in results or []:
        if not isinstance(result, dict) or result.get("status") != "completed":
            continue
        task = task_by_id.get(str(result.get("id", "")))
        if _task_has_terminal_delivery_work(task, result):
            return True
    return False


def _mark_repaired_review_failures_superseded(results):
    """Mark failed reviews as completed once their generated re-review passes."""
    if not isinstance(results, list):
        return results
    by_id = {
        str(result.get("id", "")): result
        for result in results
        if isinstance(result, dict)
    }
    normalized = []
    for result in results:
        if not isinstance(result, dict):
            normalized.append(result)
            continue
        task_id = str(result.get("id", "") or "")
        if (
            result.get("status") != "failed"
            or "__" in task_id
            or not _plan_item_is_review(result)
        ):
            normalized.append(result)
            continue
        repaired_by = ""
        for index in range(1, 6):
            fix = by_id.get(f"{task_id}__fix{index}")
            rereview = by_id.get(f"{task_id}__rereview{index}")
            if not fix and not rereview:
                continue
            if (
                isinstance(fix, dict)
                and isinstance(rereview, dict)
                and fix.get("status") == "completed"
                and rereview.get("status") == "completed"
            ):
                repaired_by = str(rereview.get("id") or "")
                break
        if not repaired_by:
            normalized.append(result)
            continue
        superseded = dict(result)
        superseded["status"] = "completed"
        superseded.pop("error", None)
        superseded["result"] = (
            "Original review failure was repaired and superseded by "
            f"successful rereview {repaired_by}."
        )
        superseded["superseded_by"] = repaired_by
        normalized.append(superseded)
    return normalized


def _plan_item_is_read_only_discovery(item):
    if not isinstance(item, dict):
        return False
    if _plan_item_is_implementation(item) or _plan_item_is_review(item):
        return False
    explicit_task_type = str(item.get("task_type", "") or "").strip().lower()
    if explicit_task_type in {"explore", "inspect", "inventory", "read", "research"}:
        text = " ".join(
            str(item.get(field, "") or "")
            for field in ("title", "description", "profile_name", "task_type")
        )
        if re.search(
            r"(?i)\b(fix|repair|edit|modify|update|write)\b", text,
        ):
            return False
        return True
    text = " ".join(
        str(item.get(field, "") or "")
        for field in ("id", "title", "description", "profile_name", "task_type")
    )
    return bool(_READ_ONLY_TASK_RE.search(text) and not _DELIVERY_WORK_RE.search(text))


def _prune_read_only_discovery_for_explicit_artifacts(plan, request_rels=None):
    """Keep explicit artifact DAGs from waiting on optional inventory tasks.

    Small local models often create an initial "inspect the directory" task and
    then make every real implementation task depend on it. For prompts that
    already name the required artifact files, that inspection is advisory. If it
    gets stuck on a directory read or step budget, the real file-delivery work
    must still run.
    """
    if not isinstance(plan, list) or not request_rels:
        return plan
    normalized_rels = [
        rel for rel in (
            _normalize_request_relative_artifact(rel, allow_root=True)
            for rel in request_rels
        )
        if rel
    ]
    if not normalized_rels:
        return plan
    read_only_ids = {
        str(item.get("id") or "")
        for item in plan
        if _plan_item_is_read_only_discovery(item) and str(item.get("id") or "")
    }
    if not read_only_ids:
        return plan
    has_delivery_work = any(
        isinstance(item, dict)
        and str(item.get("id") or "") not in read_only_ids
        and (_plan_item_is_implementation(item) or _plan_item_is_review(item))
        for item in plan
    )
    if not has_delivery_work:
        return plan
    pruned = []
    stripped_dependencies = []
    for item in plan:
        if not isinstance(item, dict):
            pruned.append(item)
            continue
        item_id = str(item.get("id") or "")
        if item_id in read_only_ids:
            continue
        deps = _coerce_plan_array_field(item, "depends_on")
        filtered_deps = [dep for dep in deps if str(dep) not in read_only_ids]
        if len(filtered_deps) != len(deps):
            item = dict(item)
            item["depends_on"] = filtered_deps
            stripped_dependencies.append(item_id)
        pruned.append(item)
    if len(pruned) != len(plan):
        log.warning(
            "ORCH create_task_plan pruned optional read-only discovery tasks "
            "for explicit artifacts removed=%s stripped_deps=%s",
            sorted(read_only_ids),
            sorted(stripped_dependencies),
        )
    return pruned


def _ensure_review_tasks_depend_on_implementations(plan, request_rels=None):
    """Keep review/verification tasks behind implementation tasks.

    Small local models often emit a valid-looking DAG where "verify files"
    has an empty dependency list. For explicit artifact requests that races
    verification ahead of file creation, causing fail-fast cancellation or
    stale partial output. Make review/test tasks depend on all implementation
    tasks unless that would introduce a cycle.
    """
    if not isinstance(plan, list) or not request_rels:
        return plan
    impl_ids = [
        str(item.get("id") or "")
        for item in plan
        if isinstance(item, dict)
        and _plan_item_is_implementation(item)
        and str(item.get("id") or "")
    ]
    if not impl_ids:
        return plan
    changed = []
    for item in plan:
        if not isinstance(item, dict) or not _plan_item_is_review(item):
            continue
        item_id = str(item.get("id") or "")
        if not item_id:
            continue
        before = _coerce_plan_array_field(item, "depends_on")
        safe_deps = _acyclic_dependency_ids(plan, item_id, impl_ids)
        _merge_plan_depends_on(item, safe_deps)
        after = _coerce_plan_array_field(item, "depends_on")
        if after != before:
            changed.append(item_id)
    if changed:
        log.warning(
            "ORCH create_task_plan added implementation deps to review tasks: %s",
            sorted(changed),
        )
    return plan


def _ensure_requested_verification_task(plan, request_text, request_rels=None):
    """Add one read-only verifier when a generated plan drops that clause.

    Weak models sometimes collapse "write X, then verify it byte-for-byte"
    into a single writer and report success from the write tool alone. Keep
    the model's plan shape when verification was not explicitly requested,
    or when it already supplied a review/test task. Otherwise append a
    dependent verifier with a deliberately tiny, non-interactive tool surface.
    """
    if not isinstance(plan, list) or not plan:
        return plan
    text = _message_text(request_text)
    wants_verification = bool(
        re.search(
            r"(?is)\b(?:then|after(?:ward|\s+that)?|and)\s+"
            r"(?:read\s+(?:it|them|the\s+files?)\s+back\s+and\s+)?"
            r"verif(?:y|ication)\b",
            text,
        )
        or re.search(
            r"(?is)\bverif(?:y|ication)\b.{0,100}"
            r"\b(?:byte[- ]for[- ]byte|exact(?:ly)?|match(?:es|ing)?|"
            r"contents?)\b",
            text,
        )
    )
    if not wants_verification:
        return plan
    if any(_plan_item_is_review(item) for item in plan if isinstance(item, dict)):
        return plan
    implementation_ids = [
        str(item.get("id") or "")
        for item in plan
        if isinstance(item, dict)
        and item.get("id")
        and _plan_item_is_implementation(item)
    ]
    if not implementation_ids:
        return plan

    rels = []
    seen = set()
    for value in request_rels or []:
        rel = _normalize_request_relative_artifact(value, allow_root=True)
        if rel and rel.lower() not in seen:
            rels.append(rel)
            seen.add(rel.lower())
    expected = "\n".join(f"- {rel}" for rel in rels) or "- the implementation outputs above"
    bounded_contract = re.sub(r"\s+", " ", text).strip()
    if len(bounded_contract) > 1600:
        bounded_contract = bounded_contract[:1597].rstrip() + "..."
    verify_id = _unique_plan_item_id(plan, "auto-verify-artifacts")
    plan = list(plan)
    plan.append({
        "id": verify_id,
        "title": "Verify requested artifact contract",
        "description": (
            "Perform a read-only verification of the implementation outputs.\n\n"
            f"Exact requested artifact(s):\n{expected}\n\n"
            f"Parent verification contract:\n{bounded_contract}\n\n"
            "Use read_file to inspect the final bytes/text and file_hash only "
            "when it adds evidence. Compare the observed content against the "
            "parent contract. Do not use shell_exec, do not edit files, and do "
            "not report PASS when content merely exists. Return PASS with "
            "specific evidence, or FAIL with the exact mismatch and path."
        ),
        "depends_on": implementation_ids,
        "profile_name": "code-reviewer",
        "task_type": "review",
        "route_model": True,
        "required_capabilities": ["code", "tool_calling"],
        "tool_categories": ["filesystem"],
        "tool_filter_floor": ["read_file", "file_hash"],
        "allowed_tools": ["read_file", "file_hash"],
        "semantic_verification": True,
        # A deterministic verification of a disposable/generated artifact is
        # evidence for this run, not a reusable learned pattern.
        "learning_enabled": False,
        "max_steps": 8,
    })
    log.warning(
        "ORCH create_task_plan added omitted requested verifier id=%s deps=%s",
        verify_id,
        implementation_ids,
    )
    return plan


def _task_plan_failure_artifact_note(task):
    """Return a compact artifact note for failed implementation work."""
    if not task or not _task_is_implementation(task):
        return ""
    missing = _missing_expected_artifact_reason(task)
    if missing:
        return missing
    paths = _expected_artifact_paths(task)
    if not paths:
        return ""
    preview = ", ".join(paths[:3])
    if len(paths) > 3:
        preview += f", ... (+{len(paths) - 3} more)"
    return f"expected artifact(s): {preview}"


def is_simple_goal(message):
    """Return True for messages that should bypass orchestration.
    Tries NLI classification first (Round 6), falls back to regex heuristics.
    Conservative: when in doubt, return False (let the orchestrator decide)."""
    # Hardcoded coding/codebase requests need planning even when the NLI model
    # gives a weak "simple" score. Run deterministic complexity guards first.
    text = _message_text(message)
    # An explicit positive request for an orchestration primitive wins over a
    # generic tail clause such as "do not delegate anything else". Otherwise,
    # an explicit delegation opt-out is authoritative regardless of prompt
    # length or task complexity: the plain agent still retains non-DAG tools.
    if _explicit_positive_orchestration_request(text):
        return False
    if explicit_delegation_opt_out(text):
        return True
    if _explicit_single_helper_request(text):
        # ``run_stream`` owns a dedicated one-helper branch. Never let the
        # generic direct-chat path expose a globally registered spawn tool
        # without binding the request's AgentPool.
        return False
    if _FORCE_COMPLEX_PATTERNS.search(text):
        return False
    if _is_direct_stateful_browser_workflow(text):
        return True
    if len(text) > 300:
        return False
    if text.count("?") > 1:
        return False
    if _COMPLEX_PATTERNS.search(text):
        return False
    # File lists and task ledgers are inherently multi-step.
    if re.search(r'^\s*[\d\-\*\•]', text, re.MULTILINE):
        return False

    # Deterministic, bounded conversational requests take precedence over NLI.
    # This avoids spending an orchestration/tool-planning turn on greetings or
    # exact-output probes while retaining all conservative guards above.
    if (
        _EXPLICIT_SIMPLE_RESPONSE_RE.search(text)
        or _CONVERSATIONAL_SIMPLE_RE.search(text)
    ):
        return True
    # A bounded read-only status/readiness request is one direct tool chain,
    # even when a noisy NLI classifier labels its operational vocabulary as
    # "moderate".  Keeping this on the plain-agent path also prevents a weak
    # orchestrator from wrapping one routed executable skill in a task DAG.
    if (
        (
            _BOUNDED_STATUS_REQUEST_RE.search(text)
            or _BOUNDED_SYSTEM_INSPECTION_RE.search(text)
        )
        and not _request_requires_implementation_work(text)
    ):
        return True

    # Use NLI only when an explicit/eager warmup has already completed.  A
    # cold ONNX load can take tens of seconds in the portable distro and must
    # never sit between Send and the first model request.  The conservative
    # deterministic checks above and regex fallback below remain authoritative
    # while the optional model is cold.
    try:
        from agent.agent_nlp import get_nli_model_if_ready
        nli = get_nli_model_if_ready()
        if nli and nli.available:
            result = nli.classify_complexity(text)
            log.info("NLI complexity=%s for: %s", result["complexity"], text[:60])
            return result["complexity"] == "simple"
    except Exception as e:  # noqa: BLE001 — NLI model wraps external library; any failure must fall back to regex
        log.debug("NLI fallback to regex: %s", e)

    # Regex fallback
    if len(text) > 300:
        return False
    if text.count("?") > 1:
        return False
    if _COMPLEX_PATTERNS.search(text):
        return False
    # Check for lists (numbered or bulleted)
    if re.search(r'^\s*[\d\-\*\•]', text, re.MULTILINE):
        return False
    return True


# ── Orchestrator Class ─────────────────────────────────────────

_pool_by_thread = {}  # {thread_id: AgentPool} — per-request pool isolation
_queue_by_thread = {}  # {thread_id: TaskQueue} — per-request last queue
_pool_by_thread_lock = threading.Lock()
_current_pool_var = contextvars.ContextVar("orchestrator_current_pool", default=None)
_current_queue_var = contextvars.ContextVar("orchestrator_current_queue", default=None)
_orchestrator_tools_registered = False
_orchestrator_tools_lock = threading.Lock()


def _fleet_status_for_current_turn() -> str:
    """Return the fleet view appropriate to the current request scope.

    ``fleet_status`` is shared by ordinary chats and managed supervisor
    turns.  A managed turn must see only its immutable helper allowlist, while
    an ordinary chat still needs the normal read-only fleet registry view.
    Keeping the scope decision in the handler avoids a process-global tool
    re-registration turning the ordinary status tool into a grant-only tool.
    """
    from agent.agent_context import get_delegation_grant

    grant = get_delegation_grant()
    if grant is None:
        from agent.agent_router import _fleet_status as registry_fleet_status

        return registry_fleet_status()

    from remote_api.agent_runtimes import handle_delegation_grant_request

    response, status = handle_delegation_grant_request(
        grant, {"action": "status", "detail": "routing"},
    )
    if status >= 400 and isinstance(response, dict):
        response = {"ok": False, "status": status, **response}
    return json.dumps(response, ensure_ascii=False)

_CREATE_TASK_PLAN_PARAMETERS = {
    "type": "object",
    "properties": {
        "plan_json": {
            "type": "array",
            "description": (
                "Non-empty task DAG. Independent tasks with empty depends_on "
                "run concurrently; dependent tasks wait for listed task ids."
            ),
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": True,
                "properties": {
                    "id": {
                        "type": "string",
                        "description": "Stable task id, for example t1.",
                    },
                    "title": {
                        "type": "string",
                        "description": "Short human-readable task title.",
                    },
                    "description": {
                        "type": "string",
                        "description": (
                            "Complete sub-agent instructions, including file "
                            "ownership and verification expectations."
                        ),
                    },
                    "depends_on": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Task ids that must complete before this task. "
                            "Use [] for parallel-ready tasks."
                        ),
                    },
                    "task_type": {
                        "type": "string",
                        "description": "Optional routing hint such as implement, review, or test.",
                    },
                    "model_tier": {
                        "type": "string",
                        "description": "Optional routing hint such as fast or strong.",
                    },
                    "profile_name": {
                        "type": "string",
                        "description": (
                            "Optional agent profile such as coder-worker, app-builder, "
                            "web-automation-builder, code-reviewer, or test-engineer."
                        ),
                    },
                    "required_capabilities": {
                        "type": "string",
                        "description": "Optional comma-separated routing capabilities, for example code.",
                    },
                    "port": {
                        "type": "integer",
                        "description": "Optional explicit model port; omit to inherit or route.",
                    },
                    "route_model": {
                        "type": "boolean",
                        "description": "Set true to let the fleet router select a model.",
                    },
                    "system_prompt": {
                        "type": "string",
                        "description": "Optional task-specific system prompt.",
                    },
                    "max_steps": {
                        "type": "integer",
                        "description": "Optional task step budget override.",
                    },
                    "tool_format": {
                        "type": "string",
                        "description": "Optional tool format override.",
                    },
                    "tool_filter_floor": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional tool names that must remain visible to this worker after smart filtering.",
                    },
                    "tool_categories": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional tool categories to expose to this worker, for example filesystem for read-only code inspection.",
                    },
                    "allowed_tools": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional exact tool allowlist for this worker.",
                    },
                    "disallowed_tools": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional tools to hide and reject for this worker.",
                    },
                    "output_path": {
                        "type": "string",
                        "description": "Optional expected artifact directory or file.",
                    },
                },
                "required": ["id", "description"],
            },
        }
    },
    "required": ["plan_json"],
}


def _get_current_pool():
    """Return the AgentPool for the calling thread, or None."""
    pool = _current_pool_var.get()
    if pool is not None:
        return pool
    with _pool_by_thread_lock:
        return _pool_by_thread.get(threading.get_ident())


def _set_current_pool(pool):
    """Bind an AgentPool to the calling thread."""
    _current_pool_var.set(pool)
    with _pool_by_thread_lock:
        _pool_by_thread[threading.get_ident()] = pool


def _clear_current_pool():
    """Remove the calling thread's pool and queue bindings (cleanup)."""
    _current_pool_var.set(None)
    _current_queue_var.set(None)
    with _pool_by_thread_lock:
        tid = threading.get_ident()
        _pool_by_thread.pop(tid, None)
        _queue_by_thread.pop(tid, None)


def _set_current_queue(queue):
    """Bind a TaskQueue to the calling thread."""
    _current_queue_var.set(queue)
    with _pool_by_thread_lock:
        _queue_by_thread[threading.get_ident()] = queue


def _get_current_queue(pool=None):
    """Return the TaskQueue for the calling thread, or None."""
    queue = _current_queue_var.get()
    if queue is not None:
        return queue
    if pool is not None:
        queue = getattr(pool, "_last_queue", None)
        if queue is not None:
            return queue
    with _pool_by_thread_lock:
        return _queue_by_thread.get(threading.get_ident())


def _completed_task_evidence_blocks(result, max_blocks=6, max_chars=6000):
    """Preserve multiline completed-task answers in direct-plan finals."""
    blocks = []
    current = []
    status_line = re.compile(
        r"(?i)^\s*\[(completed|failed|cancelled|blocked)\]\s+"
    )
    for raw_line in str(result or "").splitlines():
        match = status_line.match(raw_line)
        if match:
            if current:
                blocks.append("\n".join(current).strip())
                current = []
            if match.group(1).lower() == "completed":
                current = [raw_line.strip()]
            continue
        if current:
            if raw_line.strip().startswith("Task plan notice:"):
                blocks.append("\n".join(current).strip())
                current = []
            else:
                current.append(raw_line.rstrip())
    if current:
        blocks.append("\n".join(current).strip())

    selected = []
    used = 0
    for block in blocks[:max_blocks]:
        remaining = max_chars - used
        if remaining <= 0:
            break
        clipped = block[:remaining]
        selected.append(clipped)
        used += len(clipped)
    return selected


def _receipt_reviewer_summary(result, task_id):
    """Extract a review receipt's concise summary from a plan transcript.

    The task-plan tool intentionally clips each task result.  The receipt puts
    ``summary`` first, so a bounded JSON-string extraction remains reliable
    even when later optional fields were clipped.
    """
    task_id = str(task_id or "").strip()
    if not task_id:
        return ""
    task_start = re.search(
        rf"(?i)\[completed\]\s+{re.escape(task_id)}\b",
        str(result or ""),
    )
    if not task_start:
        return ""
    segment = str(result or "")[task_start.start():task_start.start() + 2400]
    match = re.search(
        r'"summary"\s*:\s*("(?:\\.|[^"\\])*")',
        segment,
    )
    if match:
        try:
            return str(json.loads(match.group(1))).strip()[:1200]
        except (json.JSONDecodeError, TypeError, ValueError):
            return ""

    # Each task receipt is deliberately bounded before it reaches the parent.
    # A verbose reviewer can therefore be clipped inside its JSON summary
    # string. Preserve the last complete sentence instead of dumping every raw
    # worker receipt into the user-facing answer.
    partial_match = re.search(r'"summary"\s*:\s*"([^\r\n]*)', segment)
    if not partial_match:
        return ""
    partial = partial_match.group(1).rstrip("\\").strip()
    try:
        partial = str(json.loads('"' + partial + '"')).strip()
    except (json.JSONDecodeError, TypeError, ValueError):
        partial = partial.replace('\\"', '"').replace('\\n', ' ').strip()
    if not partial:
        return ""
    if partial[-1:] not in ".!?":
        sentence_ends = [
            match.end()
            for match in re.finditer(r"[.!?](?=\s|$)", partial)
        ]
        if sentence_ends and sentence_ends[-1] >= min(80, len(partial) // 2):
            partial = partial[:sentence_ends[-1]]
        elif " " in partial:
            partial = partial.rsplit(" ", 1)[0].rstrip() + "\u2026"
    return partial[:1200]


class Orchestrator:
    """Meta-agent that decomposes complex requests into sub-agent tasks."""

    def __init__(self, model_port=8080, max_steps=30, total_budget=100,
                 max_concurrent=3, fallback_urls=None, middleware=None,
                 router=None, profile_name="orchestrator",
                 permission_evaluator=None, tool_format=None,
                 response_max_tokens=None,
                 sandbox_max_operations=100_000, sandbox_max_time=30,
                 sandbox_max_while=10_000,
                 learning_enabled=True,
                 knowledge_injection=True,
                 knowledge_injection_top_k=5,
                 knowledge_min_confidence=0.3):
        self.model_port = model_port
        self.max_steps = max_steps
        self.total_budget = total_budget
        self.max_concurrent = max_concurrent
        self.fallback_urls = fallback_urls or []
        self.middleware = middleware
        self.router = router
        self.profile_name = profile_name
        self.permission_evaluator = permission_evaluator
        self.tool_format = tool_format
        # This is a request-scoped upper bound supplied by bridge_agent.  It
        # must reach the request-scoped inner Agent for both the full planning
        # path and the plain top-level path; profile defaults remain the
        # fallback when the caller did not specify a cap.
        self.response_max_tokens = self._coerce_response_max_tokens(
            response_max_tokens)
        self.sandbox_max_operations = sandbox_max_operations
        self.sandbox_max_time = sandbox_max_time
        self.sandbox_max_while = sandbox_max_while
        self.learning_enabled = bool(learning_enabled)
        self.knowledge_injection = bool(knowledge_injection)
        self.knowledge_injection_top_k = knowledge_injection_top_k
        self.knowledge_min_confidence = knowledge_min_confidence
        self._last_agent = None
        # Canonical cross-turn transcript. Inner Agents are request-scoped,
        # so the wrapper must own and transfer the conversation explicitly.
        self.messages = []
        self._cancel_event = threading.Event()

        # Get memory store
        try:
            from agent.agent_memory import store
            self._memory_store = store
        except ImportError:
            self._memory_store = None

        self._pool = AgentPool(
            max_concurrent=max_concurrent,
            budget=IterationBudget(total_budget),
            memory_store=self._memory_store,
            middleware=self.middleware,
            knowledge_injection=self.knowledge_injection,
            knowledge_injection_top_k=self.knowledge_injection_top_k,
            knowledge_min_confidence=self.knowledge_min_confidence,
            learning_enabled=self.learning_enabled,
        )
        self._pool.router = self.router
        # Recovery report 2026-05-04 issue #4: per-orchestrator counters
        # for the create_task_plan loop guard. Initialized here so the
        # tool closure can rely on the attributes existing without a
        # race-prone lazy create.
        self._pool._task_plan_count = 0
        self._pool._task_plan_lock = threading.Lock()
        self._pool._task_plan_terminal_success = False
        self._pool._task_plan_terminal_summary = ""
        self._pool._last_queue = None
        self._pool._request_artifact_root = ""
        self._pool._request_contract_text = ""
        self._pool._request_relative_artifacts = []

    @staticmethod
    def _coerce_response_max_tokens(value):
        """Return a valid request-scoped output cap, or ``None``.

        ``handle_agent_chat`` already validates its public value.  Keeping the
        constructor defensive makes direct Orchestrator callers obey the same
        contract without persisting any request value into profile state.
        """
        if value is None:
            return None
        try:
            value = int(value)
        except (TypeError, ValueError):
            return None
        if value < 1:
            return None
        return min(value, 65_536)

    def _response_max_tokens_for_profile(self, profile):
        """Resolve request cap first, then retain the profile default."""
        if self.response_max_tokens is not None:
            return self.response_max_tokens
        return getattr(profile, "response_max_tokens", None)

    def cancel(self, reason="user_requested"):
        """Cooperatively cancel the parent agent and active sub-agents."""
        self._cancel_event.set()
        agent = self._last_agent
        if agent is not None:
            try:
                agent.cancel(reason=reason)
            except (AttributeError, RuntimeError) as e:
                log.debug("orchestrator parent cancel skipped: %s", e)
        try:
            self._pool.cancel_all(reason=reason)
        except (AttributeError, RuntimeError) as e:
            log.debug("orchestrator pool cancel skipped: %s", e)

    def _ensure_tools(self):
        """Register orchestrator-specific tools on the singleton registry."""
        global _orchestrator_tools_registered
        with _orchestrator_tools_lock:
            # Bind this orchestrator's pool to the current thread so
            # the globally-registered tool closures use the right pool.
            _set_current_pool(self._pool)
            # Wave 0 C3: also expose the orchestrator's model_port on the
            # pool so spawn_subtask / create_task_plan inherit it when
            # the LLM doesn't pick an explicit ``port``. The tool
            # closures are registered on a module-level singleton and
            # capture no `self` reference, so the per-orchestrator port
            # must travel via the thread-local pool.
            self._pool.model_port = self.model_port
            self._pool.tool_format = self.tool_format or "auto"
            self._pool._tq_reasoning_policy = getattr(
                self, "tq_reasoning_policy", None
            )
            self._pool._tq_allowed_model_ports = tuple(
                getattr(self, "allowed_model_ports", ()) or ()
            )

            if _orchestrator_tools_registered:
                return

            from agent.agent_tools import registry

            def _reasoning_allocation_preview(
                selected_level: str,
                worker_count: int = 0,
                reviewer_count: int = 0,
                max_parallel_helpers: int = 0,
                independent_tasks: list[str] | None = None,
                reason: str = "",
                stop_condition: str = "",
            ) -> str:
                """Validate and record a proposed shape without dispatching it."""
                pool = _get_current_pool()
                if not pool:
                    return json.dumps({
                        "ok": False,
                        "error": "No orchestrator pool for this request",
                    })
                from agent.agent_router import fleet
                from agent.reasoning_allocation import (
                    ReasoningAllocationError,
                    validate_reasoning_allocation,
                )

                allowed_ports = {
                    int(port) for port in (
                        getattr(pool, "_tq_allowed_model_ports", ()) or ()
                    ) if int(port or 0) > 0
                }
                endpoints = [
                    endpoint for endpoint in fleet.list_active()
                    if not allowed_ports
                    or int(getattr(endpoint, "port", 0) or 0) in allowed_ports
                ]
                try:
                    decision = validate_reasoning_allocation(
                        getattr(pool, "_tq_reasoning_policy", None),
                        selected_level=selected_level,
                        worker_count=worker_count,
                        reviewer_count=reviewer_count,
                        max_parallel_helpers=max_parallel_helpers,
                        independent_tasks=independent_tasks,
                        reason=reason,
                        stop_condition=stop_condition,
                        endpoints=endpoints,
                        request_parallel_limit=getattr(
                            pool, "max_concurrent", 1
                        ),
                    )
                except ReasoningAllocationError as exc:
                    return json.dumps({"ok": False, "error": str(exc)})
                document = decision.to_dict()
                pool._reasoning_allocation_decision = document
                return json.dumps({"ok": True, **document}, ensure_ascii=False)

            registry.register(
                "reasoning_allocation_preview",
                "Validate and visibly record a proposed TQ reasoning shape before optional delegation. This read-only preview never starts workers, changes routes, or grants authority. Under Auto, choose a concrete selected_level from direct/low/medium/high/maximum using semantic judgment; default to worker_count=0, reviewer_count=0, and max_parallel_helpers=0. Propose helpers only for named genuinely independent tasks, report one short reason and a bounded stop condition, and inspect any returned violations before dispatching. If max_parallel_helpers is greater than one, dispatch the independent task array once through delegate_tasks; sequential single-helper tools are rejected for that preview. Endpoint thinking, responsibility, context, and seat facts come only from registered metadata.",
                _reasoning_allocation_preview,
                category="orchestrator",
                parallel_safe=False,
                retryable=False,
            )

            # Tool 1: spawn_subtask — run a single sub-agent
            def _spawn_subtask(name: str, task: str, port: int = 0,
                               system_prompt: str = "", max_steps: int = 10,
                               profile_name: str = "default",
                               task_type: str = "",
                               model_tier: str = "",
                               required_capabilities: str = "",
                               route_model: bool = False) -> str:
                pool = _get_current_pool()
                if not pool:
                    return json.dumps({"error": "No orchestrator pool for this request"})
                batch_requirement = _reasoning_parallel_batch_requirement(pool)
                if batch_requirement:
                    return json.dumps(batch_requirement, ensure_ascii=False)
                single_helper_limit = int(
                    getattr(pool, "_request_single_helper_limit", 0) or 0
                )
                if single_helper_limit:
                    request_text = str(
                        getattr(pool, "_request_contract_text", "") or ""
                    )
                    strict_ports = tuple(
                        int(value) for value in (
                            getattr(
                                pool,
                                "_request_single_helper_route_ports",
                                (),
                            )
                            or ()
                        )
                        if int(value) > 0
                    )
                    try:
                        requested_port = int(port or 0)
                    except (TypeError, ValueError):
                        return json.dumps({
                            "error": (
                                "The helper port must be a numeric port from "
                                "the live fleet metadata."
                            )
                        })
                    if strict_ports:
                        if len(strict_ports) == 1:
                            # The server, rather than the parent model, owns an
                            # unambiguous user-named route binding.  If the
                            # parent supplied a different port, correct it
                            # toward the user's exact match instead of asking
                            # the user to resolve a model-created ambiguity.
                            if requested_port and requested_port != strict_ports[0]:
                                log.warning(
                                    "ORCH corrected sole-helper route from "
                                    "port=%d to user-named port=%d",
                                    requested_port,
                                    strict_ports[0],
                                )
                            port = strict_ports[0]
                        elif requested_port and requested_port not in strict_ports:
                            return json.dumps({
                                "error": (
                                    "The user explicitly named a helper route. "
                                    f"Allowed matching port(s): {list(strict_ports)}; "
                                    f"the requested port {requested_port} would be a "
                                    "silent model substitution. Retry with one of the "
                                    "matching ports."
                                )
                            })
                        elif not requested_port:
                            return json.dumps({
                                "error": (
                                    "The helper route name matches multiple live "
                                    f"ports: {list(strict_ports)}. Inspect fleet_status "
                                    "and retry once with the intended matching port."
                                )
                            })
                    task_text = str(task or "")
                    if (
                        _request_requires_implementation_work(request_text)
                        and re.search(
                            r"(?i)\b(?:read[- ]only|do not (?:modify|edit|write)|"
                            r"make no (?:changes|edits)|no file changes)\b",
                            task_text,
                        )
                    ):
                        return json.dumps({
                            "error": (
                                "The user authorized implementation, but this "
                                "helper assignment is read-only. Resubmit the "
                                "same one-helper call with focused ownership to "
                                "inspect, edit only the targeted files, run the "
                                "focused verification, and report the result."
                            )
                        })
                    with pool._lock:
                        dispatched = int(
                            getattr(pool, "_request_single_helper_count", 0)
                            or 0
                        )
                        if dispatched >= single_helper_limit:
                            return json.dumps({
                                "error": (
                                    "This ordinary-chat request authorized exactly "
                                    "one helper; report the existing helper result "
                                    "instead of dispatching another."
                                )
                            })
                        pool._request_single_helper_count = dispatched + 1
                # Wave 0 C3: port=0 (or omitted) → inherit orchestrator's
                # model_port. Hardcoded 8080 used to break every time the
                # bridge assigned a different port from the fleet pool.
                inherit_current_route = not bool(port) and not bool(route_model)
                effective_port = port or getattr(pool, "model_port", None) or 8080
                if inherit_current_route:
                    try:
                        from agent.agent_router import fleet as _spawn_fleet
                        parent_endpoint = _spawn_fleet.get(int(effective_port))
                        parent_capabilities = {
                            str(value or "").strip().casefold()
                            for value in (
                                getattr(parent_endpoint, "capabilities", None)
                                or []
                            )
                        }
                    except (
                        AttributeError, ImportError, RuntimeError, TypeError,
                        ValueError,
                    ):
                        parent_capabilities = set()
                    if "native_agent" in parent_capabilities:
                        # A native CLI is the supervising harness. Keep its
                        # one seat available and route ordinary child work to
                        # the eligible worker fleet. Hosted parents retain the
                        # existing same-route fast path.
                        inherit_current_route = False
                        route_model = True
                log.info("ORCH spawn_subtask name=%s port=%d (explicit=%d) task=%s",
                         name, effective_port, port, task[:100])
                effective_profile = profile_name or "default"
                if single_helper_limit and effective_profile == "default":
                    inferred_profile = _single_helper_profile_for_request(
                        getattr(pool, "_request_contract_text", "")
                    )
                    if inferred_profile:
                        effective_profile = inferred_profile
                config = {
                    "port": effective_port,
                    # An omitted port is a deliberate pin to this
                    # orchestrator's selected endpoint unless the caller
                    # explicitly asks the fleet router to choose another.
                    # Mark the effective pin authoritative so profile
                    # capability routing cannot silently replace it later.
                    "port_explicit": bool(port) or inherit_current_route,
                    "port_inherited": inherit_current_route,
                    "max_steps": max_steps,
                    "tool_format": getattr(pool, "tool_format", "auto"),
                    "profile_name": effective_profile,
                }
                request_effort = str(
                    getattr(self, "native_reasoning_effort_override", "") or ""
                ).strip().lower()
                if request_effort:
                    # The Chat control is a per-turn contract. Preserve that
                    # exact choice across the direct helper fast path just as
                    # the model-driven and managed-helper paths do; otherwise
                    # a child silently falls back to its saved route default.
                    config["native_reasoning_effort_override"] = request_effort
                if single_helper_limit:
                    # A bounded ordinary-chat helper must synthesize what it
                    # learned instead of spending its last permitted step on
                    # another read/search call and falling out of the loop.
                    config["reserve_final_response"] = True
                if effective_profile == "coder-worker" and not task_type:
                    config["task_type"] = "implement"
                if task_type:
                    config["task_type"] = task_type
                if model_tier:
                    config["model_tier"] = model_tier
                if required_capabilities:
                    config["required_capabilities"] = [
                        c.strip() for c in str(required_capabilities).split(",")
                        if c.strip()
                    ]
                if route_model:
                    config["route_model"] = True
                if (
                    single_helper_limit
                    and _TQ_HELPER_HEALTH_RE.search(str(task or ""))
                ):
                    # A current TQ health observation is both fully covered by
                    # one maintained read-only tool and unsuitable for durable
                    # learning. Keep the helper surface and persistence
                    # contract as narrow as the assignment.
                    config["allowed_tools"] = ["system_health_snapshot"]
                    config["tool_filter_floor"] = ["system_health_snapshot"]
                    config["learning_enabled"] = False
                if system_prompt:
                    config["system_prompt"] = system_prompt
                if (
                    (profile_name == "coder-worker" or task_type == "implement")
                    and getattr(pool, "_request_artifact_root", "")
                    and getattr(pool, "_request_relative_artifacts", None)
                ):
                    allowed_paths = _request_allowed_write_paths(
                        getattr(pool, "_request_artifact_root", ""),
                        getattr(pool, "_request_relative_artifacts", []),
                    )
                    if allowed_paths:
                        config["allowed_write_paths"] = allowed_paths
                allocation_task = Task(
                    id=str(name or "helper")[:120],
                    title=str(name or "helper")[:200],
                    description=str(task or ""),
                    agent_config=config,
                )
                is_reviewer = _task_is_allocation_reviewer(allocation_task)
                authorized, allocation = _reasoning_dispatch_authorize(
                    pool,
                    worker_count=0 if is_reviewer else 1,
                    reviewer_count=1 if is_reviewer else 0,
                    max_parallel_helpers=1,
                    source="spawn_subtask",
                )
                if not authorized:
                    return json.dumps(allocation, ensure_ascii=False)
                from shared.agent_timeouts import (
                    MAX_HELPER_TURN_SECONDS,
                    MAX_REVIEWER_TURN_SECONDS,
                )
                helper_timeout = (
                    MAX_REVIEWER_TURN_SECONDS
                    if is_reviewer else MAX_HELPER_TURN_SECONDS
                )
                if hasattr(pool, "spawn_with_timeout"):
                    result = pool.spawn_with_timeout(
                        name, task, config, timeout_s=helper_timeout,
                    )
                else:
                    # Compatibility for lightweight test and embedding pools;
                    # the production AgentPool always exposes the bounded API.
                    result = pool.spawn(name, task, config)
                log.info("ORCH spawn_subtask done name=%s error=%s answer=%s",
                         name, result.error, (result.answer or "")[:100])
                result_payload = result.to_dict()
                # Route identity is server-owned provenance. Return it beside
                # the model's answer so callers never have to trust a helper's
                # guess about which endpoint actually executed the task.
                result_payload.update({
                    "model_port": int(
                        config.get("_selected_model_port")
                        or effective_port
                        or 0
                    ),
                    "model_engine": str(
                        config.get("_selected_model_engine") or ""
                    ),
                    "model_name": str(
                        config.get("_selected_model_name") or ""
                    ),
                })
                return json.dumps(result_payload)

            registry.register(
                "spawn_subtask",
                "Spawn a sub-agent to handle a specific task. The sub-agent runs "
                "independently with its own conversation and tools. Returns the "
                "sub-agent's answer. `port` defaults to the orchestrator's current "
                "hosted model port; a native CLI parent automatically routes an "
                "unnamed child to eligible worker capacity so its supervisor seat "
                "remains free. Pass a different port explicitly only when routing a "
                "subtask to a different model in the fleet. When the user names a "
                "specific live route, TQ strictly binds the helper to the best "
                "matching live metadata; an incompatible route fails instead of "
                "silently substituting another model. For one ordinary "
                "helper on the current hosted endpoint, pass name, task, and "
                "optionally max_steps. Under TQ Auto reasoning, a second helper "
                "must fit the cumulative worker/reviewer allocation recorded by "
                "reasoning_allocation_preview. When that preview records more "
                "than one simultaneous helper, use delegate_tasks once instead "
                "of issuing sequential spawn_subtask calls. If the user explicitly names a specialist "
                "role, use its maintained profile; otherwise profile selection is "
                "inferred from that role. Use advisory-reviewer for a self-contained "
                "claim, proposal, or supplied-evidence sanity check that must not "
                "inspect external state; it is a one-response, zero-tool profile. "
                "Use code-reviewer only when repository inspection is required. "
                "The task must describe the work the child itself should perform; "
                "do not copy an outer request to ask or delegate to a helper into "
                "the child assignment. "
                "Omit port, model_tier, "
                "required_capabilities, and route_model. For coding "
                "implementation, the one assignment must include the focused "
                "diagnosis, targeted edit, and focused verification; do not make "
                "it read-only or split diagnosis and repair across helpers. For coding "
                "swarms, pass profile_name plus task_type/model_tier/"
                "required_capabilities and route_model=true to let the "
                "fleet router pick a loaded endpoint.",
                _spawn_subtask,
                category="orchestrator",
                parallel_safe=False,
            )

            # Tool 2: create_task_plan — define and execute a task DAG
            def _create_task_plan(plan_json: list) -> str:
                pool = _get_current_pool()
                if not pool:
                    return json.dumps({"error": "No orchestrator pool for this request"})
                try:
                    from agent.agent_context import get_managed_operation_id
                    managed_operation_id = get_managed_operation_id()
                except (ImportError, RuntimeError):
                    managed_operation_id = ""
                if isinstance(plan_json, list):
                    plan = plan_json
                else:
                    try:
                        plan = json.loads(plan_json)
                    except (TypeError, json.JSONDecodeError) as e:
                        log.error("ORCH create_task_plan invalid JSON: %s", e)
                        return json.dumps({"error": f"Invalid JSON: {e}"})

                if not isinstance(plan, list) or not plan:
                    return json.dumps({
                        "error": "Plan must be a non-empty JSON array of task objects."
                    })

                plan = [_normalize_plan_item_fields(item) for item in plan]
                plan = _normalize_plan_artifact_dirs(
                    plan,
                    fallback_root=getattr(pool, "_request_artifact_root", ""),
                    request_rels=getattr(pool, "_request_relative_artifacts", []),
                )
                plan = _split_broad_page_repair_tasks(
                    plan,
                    fallback_root=getattr(pool, "_request_artifact_root", ""),
                    request_rels=getattr(pool, "_request_relative_artifacts", []),
                )
                plan = _split_multi_file_repair_tasks(
                    plan,
                    fallback_root=getattr(pool, "_request_artifact_root", ""),
                    request_rels=getattr(pool, "_request_relative_artifacts", []),
                )
                plan = _split_multi_file_create_tasks(
                    plan,
                    fallback_root=getattr(pool, "_request_artifact_root", ""),
                    request_rels=getattr(pool, "_request_relative_artifacts", []),
                    request_text=getattr(pool, "_request_contract_text", ""),
                )
                plan = _augment_plan_with_request_artifact_tasks(
                    plan,
                    fallback_root=getattr(pool, "_request_artifact_root", ""),
                    request_rels=getattr(pool, "_request_relative_artifacts", []),
                    request_text=getattr(pool, "_request_contract_text", ""),
                )
                plan = _prune_read_only_discovery_for_explicit_artifacts(
                    plan,
                    request_rels=getattr(pool, "_request_relative_artifacts", []),
                )
                plan = _ensure_requested_verification_task(
                    plan,
                    getattr(pool, "_request_contract_text", ""),
                    request_rels=getattr(pool, "_request_relative_artifacts", []),
                )
                plan = _ensure_review_tasks_depend_on_implementations(
                    plan,
                    request_rels=getattr(pool, "_request_relative_artifacts", []),
                )
                request_text = getattr(pool, "_request_contract_text", "")
                plan = _normalize_readonly_file_inspection_plan(
                    plan,
                    request_text,
                )
                plan = _normalize_readonly_probe_plan(plan)
                plan = _ensure_plan_item_ids(plan)
                if (
                    _request_requires_implementation_work(request_text)
                    and not _plan_has_implementation_work(plan)
                ):
                    log.warning(
                        "ORCH create_task_plan rejected review/test-only plan "
                        "for implementation request: ids=%s",
                        [item.get("id", "?") for item in plan if isinstance(item, dict)],
                    )
                    return json.dumps({
                        "error": (
                            "Plan must include at least one implementation task "
                            "before review or test tasks because the user asked "
                            "to build, improve, expand, or modify artifacts. "
                            "Create coder-worker implementation tasks with exact "
                            "file ownership, then add review/test tasks that "
                            "depend on them."
                        )
                    })
                fatal_unknown_deps = _find_fatal_unknown_plan_dependencies(plan)
                if fatal_unknown_deps:
                    log.error(
                        "ORCH create_task_plan invalid dependency edge(s): %s",
                        fatal_unknown_deps,
                    )
                    return json.dumps({
                        "error": (
                            "Invalid task graph: unknown dependency edge(s): "
                            f"{fatal_unknown_deps}"
                        )
                    })
                plan = _prune_unknown_plan_dependencies(plan)
                plan = _prune_plan_dependency_cycles(plan)

                log.info("ORCH create_task_plan: %d tasks: %s",
                         len(plan), [item.get("id", "?") for item in plan])

                queue = TaskQueue()
                tasks = []
                for item in plan:
                    if not isinstance(item, dict) or "id" not in item or "description" not in item:
                        return json.dumps({
                            "error": (
                                f"Invalid task item: {json.dumps(item)[:200]}. "
                                "Each task needs 'id' and 'description'."
                            )
                        })
                    # Wave 0 C3: task-level port inherits orchestrator's
                    # model_port when the plan JSON doesn't supply one.
                    # The previous hardcoded 8080 broke every fleet layout
                    # where the main model was on a different port.
                    explicit_port = bool(item.get("port"))
                    task_port = item.get("port")
                    if not task_port:
                        task_port = getattr(pool, "model_port", None) or 8080
                    required_caps = _coerce_plan_array_field(
                        item, "required_capabilities")
                    profile_name = (
                        _coerce_plan_scalar_field(
                            item, "profile_name", "default") or "default"
                    )
                    task_type = _coerce_plan_scalar_field(
                        item, "task_type", "") or ""
                    profile_name = _canonical_plan_profile_name(
                        item, profile_name, task_type)
                    item["profile_name"] = profile_name
                    model_tier = _coerce_plan_scalar_field(
                        item, "model_tier", "") or ""
                    if not model_tier:
                        model_tier = _default_model_tier_for_plan_task(
                            profile_name, task_type)
                    route_model = item.get("route_model")
                    if route_model is None:
                        route_model = (
                            not explicit_port
                            and bool(task_type
                                     or model_tier
                                     or required_caps)
                        )
                    agent_config = {
                        "port": task_port,
                        "port_explicit": explicit_port,
                        "system_prompt": item.get("system_prompt", ""),
                        "tool_format": item.get(
                            "tool_format",
                            getattr(pool, "tool_format", "auto"),
                        ),
                        "output_path": item.get("output_path", ""),
                        "profile_name": profile_name,
                        "task_type": task_type,
                        "model_tier": model_tier,
                        "required_capabilities": required_caps,
                        "required_artifact_contains": _coerce_plan_array_field(
                            item, "required_artifact_contains"),
                        "route_model": bool(route_model),
                        "artifact_root": getattr(pool, "_request_artifact_root", ""),
                    }
                    for field in (
                        "tool_filter_floor", "tool_categories",
                        "allowed_tools", "disallowed_tools",
                    ):
                        if field not in item:
                            continue
                        values = _coerce_plan_array_field(item, field)
                        # Empty model-authored arrays mean "unspecified" here;
                        # omitting them lets the resolved profile supply its
                        # tested tool contract instead of producing a child
                        # with zero visible tools.
                        if values or (
                            field in {"tool_filter_floor", "tool_categories"}
                            and profile_name not in _CREATOR_RUNTIME_PROFILE_NAMES
                        ):
                            agent_config[field] = values
                    if item.get("semantic_verification"):
                        agent_config["semantic_verification"] = True
                    if "learning_enabled" in item:
                        agent_config["learning_enabled"] = bool(
                            item.get("learning_enabled"))
                    if (
                        (profile_name == "coder-worker" or task_type == "implement")
                        and getattr(pool, "_request_artifact_root", "")
                        and getattr(pool, "_request_relative_artifacts", None)
                    ):
                        _root = getattr(pool, "_request_artifact_root", "")
                        # CO-2: scope this parallel worker to its OWN task's
                        # declared artifacts; only fall back to the full request
                        # path-set when the task names no inferrable artifact.
                        request_rels = getattr(
                            pool, "_request_relative_artifacts", [])
                        allowed_paths = _task_allowed_write_paths(
                            _root, item, request_rels)
                        if not allowed_paths:
                            allowed_paths = _request_allowed_write_paths(
                                _root,
                                getattr(pool, "_request_relative_artifacts", []),
                            )
                        if allowed_paths:
                            agent_config["allowed_write_paths"] = allowed_paths
                    # Let AgentPool inherit profile.max_steps unless the
                    # plan explicitly overrides the budget for this task.
                    max_steps = _coerce_plan_scalar_field(item, "max_steps")
                    if _plan_item_needs_readonly_file_budget(item):
                        min_steps = 16 if task_type in {
                            "review", "verify", "verification", "audit"
                        } else 8
                        max_steps = _coerce_min_plan_steps(max_steps, min_steps)
                    if max_steps is not None:
                        agent_config["max_steps"] = max_steps
                    # CO-5: make model_tier behaviorally meaningful (temperature)
                    # even when a single endpoint makes tier-routing inert.
                    _apply_tier_behavior(agent_config)
                    task = Task(
                        id=item["id"],
                        title=_coerce_plan_scalar_field(
                            item, "title", item["id"]) or item["id"],
                        description=item["description"],
                        depends_on=_coerce_plan_array_field(item, "depends_on"),
                        agent_config=agent_config,
                    )
                    tasks.append(task)
                try:
                    queue.add_batch(tasks)
                except Exception as e:
                    log.error("ORCH create_task_plan invalid task graph: %s", e)
                    return json.dumps({"error": f"Invalid task graph: {e}"})

                cap = _max_task_plans_per_orchestrator()
                if not hasattr(pool, "_task_plan_lock"):
                    pool._task_plan_lock = threading.Lock()
                    pool._task_plan_count = 0
                    pool._task_plan_terminal_success = False
                    pool._task_plan_terminal_summary = ""
                with pool._task_plan_lock:
                    if (
                        getattr(pool, "_task_plan_terminal_success", False)
                        and not managed_operation_id
                    ):
                        log.warning(
                            "ORCH create_task_plan refused: previous plan "
                            "already completed successfully"
                        )
                        summary = getattr(pool, "_task_plan_terminal_summary", "")
                        return (
                            "create_task_plan refused: the previous task plan "
                            "already completed successfully for this request. "
                            "Return a final answer now; do not plan the same "
                            "files or goal again.\n\n"
                            + (summary[:1200] if summary else "")
                        ).strip()
                    if pool._task_plan_count >= cap:
                        log.warning(
                            "ORCH create_task_plan refused: count=%d reached "
                            "TQ_ORCH_MAX_TASK_PLANS=%d (loop guard fired)",
                            pool._task_plan_count, cap,
                        )
                        return (
                            f"create_task_plan refused: this orchestrator already "
                            f"executed {cap} plan(s) for the current request. The "
                            f"work is either done or stuck in a validation loop. "
                            f"Return a final answer to the user instead of planning "
                            f"again. (Override via TQ_ORCH_MAX_TASK_PLANS env.)"
                        )

                workers, reviewers, parallel_width = (
                    _task_plan_allocation_shape(tasks)
                )
                parallel_width = min(
                    parallel_width,
                    max(1, int(getattr(pool, "max_concurrent", 1) or 1)),
                )
                authorized, allocation = _reasoning_dispatch_authorize(
                    pool,
                    worker_count=workers,
                    reviewer_count=reviewers,
                    max_parallel_helpers=parallel_width,
                    source="create_task_plan",
                    managed_operation=bool(managed_operation_id),
                )
                if not authorized:
                    return json.dumps(allocation, ensure_ascii=False)
                # A rejected Auto proposal above does not consume the request's
                # execution allowance and therefore cannot create a repair loop.
                with pool._task_plan_lock:
                    pool._task_plan_count += 1
                _set_current_queue(queue)
                pool._last_queue = queue

                executor = TaskExecutor(
                    queue,
                    pool,
                    middleware=self.middleware,
                    replan_callback=make_review_fix_replan_callback(),
                )
                t0 = __import__("time").perf_counter()
                results = executor.execute()
                results = _apply_post_plan_artifact_verification(tasks, results)
                results = _mark_repaired_review_failures_superseded(results)
                results = _repair_incomplete_task_plan_results(
                    tasks,
                    results,
                    pool,
                    middleware=self.middleware,
                    log_label="ORCH task_plan",
                )
                elapsed = (__import__("time").perf_counter() - t0) * 1000
                log.info("ORCH task_plan executed [%.0fms] %d tasks: %s",
                         elapsed, len(results),
                         [(r["id"], r["status"]) for r in results])

                # Completion counts are operational telemetry, not reusable
                # knowledge.  Persisting this sentence for every plan created
                # hundreds of active, unscoped rows such as "2 succeeded, 0
                # failed".  Detailed task outcomes already live in episodes
                # and logs, where they retain provenance and can be reviewed.
                successes = [r for r in results if r["status"] == "completed"]
                failures = [r for r in results if r["status"] == "failed"]
                log.info(
                    "ORCH task_plan outcome telemetry tasks=%d succeeded=%d failed=%d",
                    len(results),
                    len(successes),
                    len(failures),
                )

                terminal_delivery = _task_plan_has_terminal_delivery_work(
                    tasks, results)
                task_by_id = {str(getattr(task, "id", "")): task for task in tasks}
                lines = [f"Task plan executed: {len(results)} tasks"]
                for r in results:
                    status = r["status"]
                    preview = (r.get("result") or r.get("error") or "")[:500]
                    if status in {"failed", "cancelled", "blocked"}:
                        note = _task_plan_failure_artifact_note(
                            task_by_id.get(str(r.get("id", "")))
                        )
                        if note and note not in preview:
                            preview = f"{preview}; {note}" if preview else note
                    lines.append(f"  [{status}] {r['id']} ({r['title']}): {preview}")
                if (
                    results
                    and all(r.get("status") == "completed" for r in results)
                    and not terminal_delivery
                ):
                    lines.append(
                        "Task plan notice: completed tasks were read-only/exploratory; "
                        "implementation or verification work is still required if the "
                        "request asked for changes."
                    )
                summary_text = "\n".join(lines)
                if managed_operation_id:
                    try:
                        from agent.managed_operations import pending_steering
                        steering = pending_steering(
                            managed_operation_id, mark_delivered=False
                        )
                    except (ImportError, OSError, RuntimeError, TypeError, ValueError):
                        steering = []
                    if steering:
                        summary_text += (
                            "\nManaged operation steering is waiting. Read it with "
                            "managed_operation_steering before deciding the next "
                            "plan, review, or completion action:\n"
                            + "\n".join(
                                f"  [{item.get('sequence')}] {item.get('message', '')}"
                                for item in steering[:20]
                            )
                        )
                if (
                    results
                    and all(r.get("status") == "completed" for r in results)
                    and terminal_delivery
                    and not managed_operation_id
                ):
                    with pool._task_plan_lock:
                        pool._task_plan_terminal_success = True
                        pool._task_plan_terminal_summary = summary_text
                return summary_text

            registry.register(
                "create_task_plan",
                "Define and execute a task plan. Takes plan_json as a JSON array of tasks with dependencies. "
                "Tasks without dependencies run in parallel. Each task is handled by a sub-agent. "
                "Under TQ Auto reasoning, a plan with more than one helper must fit a prior valid reasoning_allocation_preview; TQ rejects mismatched worker/reviewer totals or DAG concurrency without resizing the plan. "
                "Format: {\"plan_json\": [{\"id\": \"t1\", \"title\": \"...\", \"description\": \"...\", \"depends_on\": []}]}",
                _create_task_plan,
                parameters=_CREATE_TASK_PLAN_PARAMETERS,
                category="orchestrator",
                parallel_safe=False,
            )

            # Tool 3: check_task_status — reads from thread-local queue,
            # not a captured `self`, so concurrent orchestrators see their own queue.
            def _check_task_status() -> str:
                pool = _get_current_pool()
                queue = _get_current_queue(pool)
                if not queue:
                    return "No task plan is currently running."
                return queue.summary()

            registry.register(
                "check_task_status",
                "Check the status of the current task plan execution.",
                _check_task_status,
                category="orchestrator",
            )

            # Managed hosted endpoints use TQ's own Agent loop rather than a
            # native CLI harness, so they cannot see the MCP helper tools that
            # Codex/Grok receive.  Expose the same receipt-producing helper
            # service through request-scoped registry tools.  The callbacks
            # capture no operation identity or endpoint: bridge_agent mints a
            # short-lived grant and publishes it through agent_context.
            def _hosted_helper_call(action: str, **payload) -> str:
                from agent.agent_context import get_delegation_grant
                from remote_api.agent_runtimes import (
                    handle_delegation_grant_request,
                )

                grant = get_delegation_grant()
                if grant is None:
                    return json.dumps({
                        "ok": False,
                        "error": "This turn has no managed helper delegation grant",
                    })
                response, status = handle_delegation_grant_request(
                    grant, {"action": action, **payload},
                )
                if status >= 400 and isinstance(response, dict):
                    response = {"ok": False, "status": status, **response}
                return json.dumps(response, ensure_ascii=False)

            def _fleet_status() -> str:
                # Hosted models carry tool results back through the provider
                # request.  The full status contract includes the entire
                # profile catalogue and is useful to native CLI harnesses, but
                # it can add tens of thousands of tokens to an ordinary hosted
                # turn.  Ask for the bounded manifest here; delegation still
                # receives the exact endpoint, context, capability, skill, and
                # assignment-shape fields it needs.
                return _fleet_status_for_current_turn()

            registry.register(
                "fleet_status",
                "Inspect ready fleet endpoints. In a managed turn this is limited to the immutable helper allowlist and includes remaining helper budget; in ordinary chat it returns the read-only fleet registry view.",
                _fleet_status,
                category="orchestrator",
            )

            def _delegate_task(
                task: str,
                role: str = "worker",
                profile: str = "",
                skills: list[str] | None = None,
                assignment: dict | None = None,
                checklist_ids: list[str] | None = None,
                artifacts: list[str] | None = None,
                response_artifact: dict | None = None,
                required_capabilities: list[str] | None = None,
                required_tools: list[str] | None = None,
                required_harness: str = "",
                preferred_port: int = 0,
                max_tokens: int = 4096,
                execution_mode: str = "advisory",
                verification_command: str = "",
                verification_network_access: bool = False,
                perspective: str = "",
                assignment_id: str = "",
            ) -> str:
                steering_block = _managed_steering_dispatch_block()
                if steering_block:
                    return json.dumps(steering_block, ensure_ascii=False)
                pool = _get_current_pool()
                if not pool:
                    return json.dumps({
                        "ok": False,
                        "error": "No orchestrator pool for this request",
                    })
                batch_requirement = _reasoning_parallel_batch_requirement(pool)
                if batch_requirement:
                    return json.dumps(batch_requirement, ensure_ascii=False)
                helper_task = {
                    "task": task,
                    "role": role,
                    "profile": profile,
                    "assignment": assignment or {},
                    "checklist_ids": checklist_ids or [],
                    "artifacts": artifacts or [],
                    "required_capabilities": required_capabilities or [],
                    "required_tools": required_tools or [],
                    "required_harness": required_harness,
                    "preferred_port": preferred_port,
                    "max_tokens": max_tokens,
                    "execution_mode": execution_mode,
                    "verification_command": verification_command,
                    "verification_network_access": verification_network_access,
                    "perspective": perspective,
                    "assignment_id": assignment_id,
                }
                # Omission means automatic maintained-skill routing. Sending
                # an empty list explicitly disables that routing, so preserve
                # the caller's distinction instead of collapsing both states.
                if skills is not None:
                    helper_task["skills"] = skills
                if response_artifact:
                    helper_task["response_artifact"] = response_artifact
                return _hosted_helper_call("delegate", task=helper_task)

            registry.register(
                "delegate_task",
                "Delegate one smallest bounded supporting task through the managed helper service. Use advisory for research/planning and for read-only browser-agent or vision-agent evidence capture; those profiles must omit assignment.owned_paths because their server-managed screenshots are artifacts, not source mutations. Use owned_workspace only with a write-capable specialist plus exact non-overlapping assignment.owned_paths and acceptance_criteria for authorized implementation, and reviewer only during managed review. The optional artifacts array attaches existing validated workspace input files to the helper; it is never an output destination, requested filename, artifact-store ID, or Canvas ID. Omit artifacts when the helper will create or capture the output. For an advisory helper whose exact response is a user-visible deliverable, pass response_artifact={format: markdown|text|json, name: safe-basename}; this is server-side output handling, not a tool the helper must call. TQ atomically stores the helper's exact final response, publishes it to Canvas, and records its path and digest. Do not use response_artifact for private analysis or with non-advisory modes. Do not mark publication alone as verification_gate; that flag is for an observed command or test result. required_tools names exact tools that must be visible and actually called; a bound managed checklist also injects its durable required_tools automatically. For reviewer tasks use integration-reviewer when repository inspection is needed or receipt-reviewer only for complete self-contained evidence; generic reviewer is accepted as an integration-reviewer alias. For exact verification bound to one managed gate with one locked command, send role=worker, profile=verification-runner, execution_mode=verification, checklist_ids=[...], and a stable assignment_id; TQ hydrates the command, read-only paths, and acceptance criteria from the durable gate and records shell evidence without a model turn. Supply those fields explicitly only when a gate has multiple commands; use one sequential assignment per command and never join them with &&, semicolons, pipelines, or a generated wrapper. For a verification command that must bind and probe a loopback server, set verification_network_access=true; leave it false for ordinary checks. Use required_harness=tq_hosted_agent when the user explicitly requests hosted/local API workers without Codex/Grok CLI harnesses, or native_agent for an explicit native CLI-only helper. preferred_port is a strict endpoint pin, not a hint; when an exact port is requested, copy it into the task and verify returned route-admission provenance. Bind checklist_ids and use a stable assignment_id so server-observed receipts reconcile correctly.",
                _delegate_task,
                category="orchestrator",
                parallel_safe=False,
            )

            def _delegate_tasks(tasks: list[dict],
                                max_parallel: int = 0) -> str:
                from agent.agent_context import get_managed_operation_id

                steering_block = _managed_steering_dispatch_block()
                if steering_block:
                    return json.dumps(steering_block, ensure_ascii=False)
                pool = _get_current_pool()
                if not pool:
                    return json.dumps({
                        "ok": False,
                        "error": "No orchestrator pool for this request",
                    })
                task_items = tasks if isinstance(tasks, list) else []
                allocation_tasks = []
                for index, item in enumerate(task_items):
                    item = item if isinstance(item, dict) else {}
                    role = str(item.get("role") or "worker").strip().lower()
                    allocation_tasks.append(Task(
                        id=str(item.get("assignment_id") or f"delegate-{index + 1}"),
                        title=str(item.get("task") or f"Delegated task {index + 1}"),
                        description=str(item.get("task") or ""),
                        agent_config={
                            "profile_name": str(item.get("profile") or ""),
                            "task_type": role,
                        },
                    ))
                workers, reviewers, _ = _task_plan_allocation_shape(
                    allocation_tasks
                )
                requested_parallel = max(0, int(max_parallel or 0))
                parallel_width = min(
                    len(allocation_tasks),
                    requested_parallel or len(allocation_tasks),
                )
                previous_record = copy.deepcopy(
                    getattr(pool, "_reasoning_dispatch_record", None)
                )
                authorized, allocation = _reasoning_dispatch_authorize(
                    pool,
                    worker_count=workers,
                    reviewer_count=reviewers,
                    max_parallel_helpers=parallel_width,
                    source="delegate_tasks",
                    managed_operation=bool(get_managed_operation_id()),
                )
                if not authorized:
                    return json.dumps(allocation, ensure_ascii=False)
                response = _hosted_helper_call(
                    "delegate_batch", tasks=tasks,
                    max_parallel=max_parallel,
                )
                try:
                    response_doc = json.loads(response)
                except (TypeError, ValueError, json.JSONDecodeError):
                    response_doc = None
                if isinstance(response_doc, dict) and response_doc.get("ok") is False:
                    pool._reasoning_dispatch_record = previous_record
                    decision = getattr(pool, "_reasoning_allocation_decision", None)
                    if isinstance(decision, dict):
                        if previous_record:
                            decision["dispatch"] = copy.deepcopy(previous_record)
                        else:
                            decision.pop("dispatch", None)
                return response

            registry.register(
                "delegate_tasks",
                "Run one bounded concurrent wave of genuinely independent helper tasks. Every array item uses the complete delegate_task contract and a distinct stable assignment_id. Tasks must have non-overlapping ownership and may not compete for one durable checklist item. In particular, never batch multiple verification commands bound to the same checklist ID; dispatch and reconcile those commands sequentially with delegate_task. Keep every exact verification command literal and separate rather than joining commands with &&, semicolons, pipelines, or generated wrappers. Use advisory for read-only inspection, owned_workspace for bounded implementation, reviewer only during managed review, and verification with profile=verification-runner. Preserve explicit required_harness and preferred_port constraints, use only advertised skills and capabilities, and attach only existing validated input artifacts. The request-local grant caps parallelism and excludes endpoints outside the managed allowlist.",
                _delegate_tasks,
                category="orchestrator",
                parallel_safe=False,
            )

            def _helper_result(assignment_id: str, offset: int = 0,
                               max_chars: int = 12000) -> str:
                return _hosted_helper_call(
                    "helper_result", assignment_id=assignment_id,
                    offset=offset, max_chars=max_chars,
                )

            registry.register(
                "helper_result",
                "Read one bounded slice of a delegated helper's lossless stored response when its compact preview omitted evidence needed for integration. Pass the exact full_content_ref returned by delegate_task (an execution_id is also accepted); never guess with a checklist, peer, or artifact ID. If one lookup is unavailable, use the bounded recent references in the error or rely on the durable compact receipt instead of retrying guesses.",
                _helper_result,
                category="orchestrator",
            )

            def _workspace_publication_manifest(checklist_id: str) -> str:
                return _hosted_helper_call(
                    "workspace_publication_manifest",
                    checklist_id=checklist_id,
                )

            registry.register(
                "workspace_publication_manifest",
                "Build and durably record one server-computed Git publication manifest for the exact owned paths of a pending checklist item. The server enumerates files, hashes them, records omitted dirty paths, and returns an immutable manifest receipt; the model supplies only checklist_id.",
                _workspace_publication_manifest,
                category="orchestrator",
                parallel_safe=False,
            )

            # Managed-operation controls use request-scoped identity instead
            # of capturing an operation in this process-global registry.
            # This lets concurrent ordinary chats and managed operations share
            # one bridge safely.
            def _managed_operation_id():
                from agent.agent_context import get_managed_operation_id
                operation_id = get_managed_operation_id()
                if not operation_id:
                    raise ValueError("This chat is not attached to a managed operation")
                return operation_id

            def _managed_operation_status(detail: str = "compact",
                                          item_ids=None) -> str:
                from agent import managed_operations as operations
                record = operations.get(_managed_operation_id())
                detail = str(detail or "compact").strip().lower()
                if detail not in {"compact", "full"}:
                    return json.dumps({
                        "ok": False,
                        "error": "detail must be compact or full",
                    })
                requested = item_ids if isinstance(item_ids, list) else []
                if len(requested) > 32:
                    return json.dumps({
                        "ok": False,
                        "error": "item_ids must contain at most 32 checklist ids",
                    })
                public = (
                    operations.bounded_diagnostic_status(
                        record, item_ids=requested,
                    ) if detail == "full"
                    else operations.compact_status(record, item_ids=requested)
                )
                return json.dumps(public, ensure_ascii=False)

            registry.register(
                "managed_operation_status",
                "Read compact durable operation state with bounded execution essentials for dependency-ready tasks and identity/dependency edges for the remaining graph. Pass exact item_ids to return only those complete task cards. detail=full returns a bounded diagnostic summary, never the raw durable record.",
                _managed_operation_status,
                category="orchestrator",
            )

            def _managed_operation_steering(mark_delivered: bool = True) -> str:
                from agent import managed_operations as operations
                items = operations.pending_steering(
                    _managed_operation_id(), mark_delivered=mark_delivered
                )
                return json.dumps({"steering": items}, ensure_ascii=False)

            registry.register(
                "managed_operation_steering",
                "Read operator steering received while workers were active. Mark it delivered only when you are incorporating it into the next decision.",
                _managed_operation_steering,
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_update_checklist(
                item_id: str,
                status: str,
                evidence: str = "",
                receipt_execution_id: str = "",
            ) -> str:
                from agent import managed_operations as operations
                record = operations.update_checklist(
                    _managed_operation_id(), item_id, status,
                    evidence=evidence,
                    receipt_execution_id=receipt_execution_id,
                    actor="orchestrator",
                )
                return json.dumps({
                    "ok": True,
                    "operation": operations.compact_status(
                        record, item_ids=[item_id],
                    ),
                }, ensure_ascii=False)

            registry.register(
                "managed_operation_update_checklist",
                "Update the status/evidence of one existing contract checklist item. This never creates an item: use managed_operation_append_checklist with items_json to create genuinely new work. When reconciling a server-attributed helper receipt, pass its exact execution_id as receipt_execution_id. When concrete in-scope evidence found during execution proves that a previously passed item needs repair, reopen that existing owner with status=pending and cite the evidence; never append a twin writer over its paths. An orchestrator may set pending, passed, or blocked; only the operator may waive required evidence.",
                _managed_operation_update_checklist,
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_submit_review(report_json) -> str:
                from agent import managed_operations as operations
                if isinstance(report_json, str):
                    report = json.loads(report_json)
                else:
                    report = report_json
                record = operations.submit_review(
                    _managed_operation_id(), report, actor="reviewer"
                )
                return json.dumps({
                    "ok": True,
                    "review_summary": operations.review_summary(record),
                }, ensure_ascii=False)

            registry.register(
                "managed_operation_submit_review",
                "Import a structured report produced by a separately executed independent reviewer during review state. Hosted reviewer helpers record their own reports automatically; the owning orchestrator must not manufacture or replace them. report_json requires reviewer, perspective, verdict (pass/revise/blocked), summary, findings categorized required/regression/recommended/optional, backlog_status (expand/exhausted), one criterion_assessments entry per acceptance criterion, and suggested_tasks when material in-scope work remains. For writable code operations, one workspace-inspecting reviewer must also return all six boundary_assessments rows from code-change-boundary-review; receipt-only reviewers cannot satisfy that seat. Every suggested task requires owned_paths; use [] for read-only work.",
                _managed_operation_submit_review,
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_append_checklist(
                items_json, rationale: str = "", enter_repair: bool = False,
            ) -> str:
                from agent import managed_operations as operations
                items = items_json
                if isinstance(items_json, str):
                    try:
                        items = json.loads(items_json)
                    except json.JSONDecodeError as exc:
                        return json.dumps({"ok": False, "error": f"Invalid items JSON: {exc}"})
                try:
                    record = operations.append_checklist_items(
                        _managed_operation_id(), items,
                        actor="orchestrator", rationale=rationale,
                        enter_repair=bool(enter_repair),
                    )
                except operations.ManagedOperationError as exc:
                    return json.dumps({"ok": False, "error": str(exc)})
                return json.dumps({
                    "ok": True,
                    "operation": operations.compact_status(record),
                    "review_summary": operations.review_summary(record),
                }, ensure_ascii=False)

            registry.register(
                "managed_operation_append_checklist",
                "Create or expand the durable checklist with bounded genuinely new owner-authored task items. Use managed_operation_accept_review_tasks instead when the task already exists in the current durable review summary. Use this during planning when the checklist is empty and for bounded new in-scope work later. items_json is an actual JSON array (or JSON string) of complete checklist objects. Canonical fields are id, text, acceptance_criteria (array), owned_paths (array), dependencies (array of exact checklist ids), rationale, wave, work_shape, review_after, verification_gate, watch_paths (array), required_artifact_kinds (array; currently image is supported), required_image_viewport ({width,height}), and required_tools (array of exact tool names that must be called). work_shape must be one of auto, single_deliverable, coherent_branch, or epic. Use auto only while shape is genuinely unresolved; refine it before dispatch once exact ownership and acceptance are known. Any task whose acceptance requires an observed command or test result must set verification_gate=true and provide explicit bounded watch_paths. Any task whose acceptance requires a screenshot or other image must set required_artifact_kinds=[\"image\"]; mentioning an image only in prose does not create a typed artifact gate. A read-only typed-artifact task uses bounded watch_paths with owned_paths=[] and keeps verification_gate=false unless it also requires an observed command or test result. When acceptance requires an exact responsive viewport, also set required_image_viewport and pass that viewport directly when opening the browser session; never emulate resizing through a free-form browser action. When pixel-visible layout judgment is acceptance evidence, set required_tools=[\"describe_image\"]. Publication alone is not a verification gate. Safe task-plan aliases item_id, title/description/objective, depends_on, and assignment.owned_paths/acceptance_criteria are accepted. Duplicate ids, duplicate normalized text, dangling dependencies, and cycles are rejected. A review finding bound to an existing checklist_id must reopen that owner with managed_operation_update_checklist instead of appending a twin. During review, set enter_repair=true only when accepting genuinely new required repair work; every appended task then joins the active repair barrier. Pass the non-empty owner scope-adjudication rationale in this tool's top-level rationale argument alongside items_json and enter_repair, not only in an item. A suggestion that implements an explicit non_goal or exceeds the authorized objective/deliverables must remain future advisory context rather than repair.",
                _managed_operation_append_checklist,
                parameters={
                    "type": "object",
                    "properties": {
                        "items_json": {
                            "type": "array",
                            "description": (
                                "Complete bounded checklist task objects. TQ "
                                "serializes and validates these objects; do not "
                                "write a JSON string."
                            ),
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "properties": {
                                    "id": {"type": "string"},
                                    "text": {"type": "string"},
                                    "acceptance_criteria": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                        "minItems": 1,
                                    },
                                    "owned_paths": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                    "dependencies": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                    "rationale": {"type": "string"},
                                    "wave": {"type": "string"},
                                    "priority": {
                                        "type": "string",
                                        "enum": ["required", "high", "medium", "low"],
                                    },
                                    "work_shape": {
                                        "type": "string",
                                        "enum": [
                                            "auto", "single_deliverable",
                                            "coherent_branch", "epic",
                                        ],
                                    },
                                    "review_after": {"type": "boolean"},
                                    "verification_gate": {"type": "boolean"},
                                    "watch_paths": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                    "required_artifact_kinds": {
                                        "type": "array",
                                        "items": {"type": "string", "enum": ["image"]},
                                    },
                                    "required_image_viewport": {
                                        "type": "object",
                                        "additionalProperties": False,
                                        "properties": {
                                            "width": {"type": "integer"},
                                            "height": {"type": "integer"},
                                        },
                                        "required": ["width", "height"],
                                    },
                                    "required_tools": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                },
                                "required": [
                                    "id", "text", "acceptance_criteria",
                                    "owned_paths", "rationale", "wave",
                                ],
                            },
                            "minItems": 1,
                            "maxItems": 32,
                        },
                        "rationale": {"type": "string"},
                        "enter_repair": {"type": "boolean"},
                    },
                    "required": ["items_json"],
                },
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_accept_review_tasks(
                task_ids, scope_adjudication_rationale: str,
            ) -> str:
                from agent import managed_operations as operations
                ids = task_ids
                if isinstance(ids, str):
                    try:
                        ids = json.loads(ids)
                    except json.JSONDecodeError:
                        ids = [
                            value.strip() for value in ids.split(",")
                            if value.strip()
                        ]
                try:
                    record = operations.accept_review_tasks(
                        _managed_operation_id(), ids,
                        actor="orchestrator",
                        scope_adjudication_rationale=(
                            scope_adjudication_rationale
                        ),
                    )
                except operations.ManagedOperationError as exc:
                    return json.dumps({"ok": False, "error": str(exc)})
                return json.dumps({
                    "ok": True,
                    "operation": operations.compact_status(record),
                    "review_summary": operations.review_summary(record),
                }, ensure_ascii=False)

            registry.register(
                "managed_operation_accept_review_tasks",
                "Accept exact genuinely new tasks from the current durable review committee and enter repair atomically. Select task_ids from review_summary.suggested_tasks and supply one required scope_adjudication_rationale tying the accepted work to the active objective and constraints. TQ copies and validates the stored task contracts; do not reconstruct reviewer task JSON. Findings bound to existing_owner_repair_item_ids must still reopen those owners with managed_operation_update_checklist instead.",
                _managed_operation_accept_review_tasks,
                parameters={
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "task_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": 1,
                            "maxItems": 20,
                        },
                        "scope_adjudication_rationale": {
                            "type": "string",
                            "minLength": 1,
                        },
                    },
                    "required": [
                        "task_ids", "scope_adjudication_rationale",
                    ],
                },
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_revise_checklist(
                items_json, rationale: str = "",
                workspace_change_policy: str = "",
            ) -> str:
                from agent import managed_operations as operations
                items = items_json
                if isinstance(items_json, str):
                    try:
                        items = json.loads(items_json)
                    except json.JSONDecodeError as exc:
                        return json.dumps({
                            "ok": False,
                            "error": f"Invalid items JSON: {exc}",
                        })
                try:
                    record = operations.revise_checklist(
                        _managed_operation_id(), items,
                        workspace_change_policy=workspace_change_policy,
                        actor="orchestrator",
                    )
                except operations.ManagedOperationError as exc:
                    return json.dumps({"ok": False, "error": str(exc)})
                return json.dumps({
                    "ok": True,
                    "rationale": str(rationale or "")[:4000],
                    "effective_workspace_change_policy": (
                        (record.get("contract") or {}).get(
                            "workspace_change_policy", ""
                        )
                    ),
                    "operation": operations.compact_status(record),
                }, ensure_ascii=False)

            registry.register(
                "managed_operation_revise_checklist",
                "Replace the complete durable checklist while the operation is planning, ready, or paused. Use this to correct task contracts before Start instead of appending duplicate repairs. items_json must contain the full replacement list. Set workspace_change_policy explicitly to read_only for inspection/report-only work or bounded_writes only when the operator authorized workspace changes; read the effective policy in the returned receipt before describing the plan. Canonical item fields are id, text, acceptance_criteria (array), owned_paths (array), dependencies (array of exact checklist ids), rationale, wave, work_shape, review_after, verification_gate, watch_paths (array), required_artifact_kinds (array; currently image is supported), required_image_viewport ({width,height}), and required_tools (array of exact tool names that must be called). Use auto only while shape is genuinely unresolved; refine it before dispatch once exact ownership and acceptance are known. Any task whose acceptance requires an observed command or test result must set verification_gate=true and provide explicit bounded watch_paths. Any task whose acceptance requires a screenshot or other image must set required_artifact_kinds=[\"image\"]; prose alone is insufficient. A read-only typed-artifact task uses bounded watch_paths with owned_paths=[] and keeps verification_gate=false unless it also requires an observed command or test result. When acceptance requires an exact responsive viewport, also set required_image_viewport and pass that viewport directly when opening the browser session; never emulate resizing through a free-form browser action. When pixel-visible layout judgment is acceptance evidence, set required_tools=[\"describe_image\"]. Publication alone is not a verification gate. Safe task-plan aliases are accepted. The replacement is dependency-validated, resets execution authorization, and increments the contract version.",
                _managed_operation_revise_checklist,
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_refine_checklist_item(
                item_id: str, updates_json, rationale: str = "",
            ) -> str:
                from agent import managed_operations as operations
                updates = updates_json
                if isinstance(updates_json, str):
                    try:
                        updates = json.loads(updates_json)
                    except json.JSONDecodeError as exc:
                        return json.dumps({
                            "ok": False,
                            "error": f"Invalid updates JSON: {exc}",
                        })
                try:
                    record = operations.refine_checklist_item(
                        _managed_operation_id(), item_id, updates,
                        actor="orchestrator",
                    )
                except operations.ManagedOperationError as exc:
                    return json.dumps({"ok": False, "error": str(exc)})
                return json.dumps({
                    "ok": True,
                    "rationale": str(rationale or "")[:4000],
                    "operation": operations.compact_status(
                        record, item_ids=[item_id],
                    ),
                }, ensure_ascii=False)

            registry.register(
                "managed_operation_refine_checklist_item",
                "Atomically refine one pending checklist item's task contract while planning, ready, or paused. Use this for a small correction instead of replacing the complete checklist. updates_json is an object and may change only text, priority, work_shape, rationale, acceptance_criteria, owned_paths, dependencies, wave, review_after, verification_gate, required_artifact_kinds, required_tools, required_image_viewport, and watch_paths. Use auto only while shape is genuinely unresolved; refine it before dispatch once exact ownership and acceptance are known. Identity, status, evidence, and stale state are preserved. The full contract is revalidated and the returned operation reports ready or its remaining deterministic validation errors.",
                _managed_operation_refine_checklist_item,
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_promote_advisory(
                advisory_ids, rationale: str = "", enter_repair: bool = False,
            ) -> str:
                from agent import managed_operations as operations
                ids = advisory_ids
                if isinstance(ids, str):
                    try:
                        ids = json.loads(ids)
                    except json.JSONDecodeError:
                        ids = [value.strip() for value in ids.split(",") if value.strip()]
                try:
                    record = operations.promote_advisory_items(
                        _managed_operation_id(), ids,
                        actor="orchestrator", rationale=rationale,
                        enter_repair=bool(enter_repair),
                    )
                except operations.ManagedOperationError as exc:
                    return json.dumps({"ok": False, "error": str(exc)})
                return json.dumps({
                    "ok": True,
                    "operation": operations.compact_status(record),
                }, ensure_ascii=False)

            registry.register(
                "managed_operation_promote_advisory",
                "Promote explicitly selected non-blocking creative ideas into the durable checklist without exceeding review_policy.creative_task_budget.",
                _managed_operation_promote_advisory,
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_transition(action: str, reason: str = "") -> str:
                from agent import managed_operations as operations
                action = str(action or "").lower()
                if action not in {
                    "begin_review", "continue_work", "repair", "block",
                }:
                    return json.dumps({
                        "error": "The orchestrator may only begin_review, continue_work, repair, or block; start/pause/resume/stop remain operator controls."
                    })
                record = operations.transition(
                    _managed_operation_id(), action,
                    actor="orchestrator", reason=reason,
                )
                return json.dumps({
                    "ok": True,
                    "operation": operations.compact_status(record),
                }, ensure_ascii=False)

            registry.register(
                "managed_operation_transition",
                "Move the attached operation to begin_review, continue_work after a passed mid-plan phase review, repair, or blocked. continue_work resumes remaining planned checklist waves without consuming a repair round. The operator retains start, pause, resume, and stop authority.",
                _managed_operation_transition,
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_complete(summary: str = "") -> str:
                from agent import managed_operations as operations
                try:
                    record = operations.approve_completion(
                        _managed_operation_id(), actor="orchestrator",
                        summary=summary,
                    )
                except operations.ManagedOperationError as exc:
                    return json.dumps({
                        "ok": False,
                        "error": str(exc),
                        "next": "Accept material in-scope suggested tasks, address required/regression findings and incomplete checklist items, enter a bounded repair round, then request fresh review."
                    })
                return json.dumps({
                    "ok": True,
                    "operation": operations.compact_status(record),
                }, ensure_ascii=False)

            registry.register(
                "managed_operation_complete",
                "Approve successful completion as the owning orchestrator. This fails unless the checklist is satisfied and the current independent reviewer committee unanimously passes with no required/regression findings and reports that the material in-scope backlog is exhausted.",
                _managed_operation_complete,
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_git_publish(action: str) -> str:
                from agent.managed_git_publication import execute
                return execute(_managed_operation_id(), action)

            registry.register(
                "managed_operation_git_publish",
                "Execute one server-mediated Git publication step from an exact operator grant. action=commit creates/switches the approved feature branch, stages only approved paths, and creates the approved commit; action=push performs one non-force push to the approved remote/branch; action=verify compares local and remote state. The model cannot supply or override paths, branch, remote, commit text, force, or pull-request behavior.",
                _managed_operation_git_publish,
                category="orchestrator",
                parallel_safe=False,
            )

            def _managed_operation_git_checkpoint() -> str:
                from agent.managed_git_checkpoint import execute
                return execute(_managed_operation_id())

            registry.register(
                "managed_operation_git_checkpoint",
                "Create the one server-mediated local-only initial Git checkpoint named by the active managed-operation contract. TQ computes the complete ignored-aware file manifest, stages only that manifest, runs the cached-diff check, inspects and hashes the complete staged diff, creates exactly one root commit, and verifies a clean worktree with no remote. The model supplies no paths, commit text, or Git arguments.",
                _managed_operation_git_checkpoint,
                category="orchestrator",
                parallel_safe=False,
            )

            _orchestrator_tools_registered = True
            log.info("Orchestrator tools registered")

    def run(self, message):
        """Run the orchestrator synchronously. Returns final answer string."""
        events = list(self.run_stream(message))
        for event in reversed(events):
            if hasattr(event, "content") and event.content:
                return event.content
            if hasattr(event, "error"):
                return f"Error: {event.error}"
        return "Orchestrator completed without producing a final answer."

    def _profile_prompt_components(self):
        """Return stable profile components used by bridge session restore."""
        profile = self._load_profile(self.profile_name)
        memory_blocks = ""
        if self._memory_store:
            try:
                from agent.agent_profile import compile_memory_for_profile
                memory_blocks = compile_memory_for_profile(
                    self._memory_store, profile
                ) or ""
            except (ImportError, AttributeError, KeyError, TypeError,
                    RuntimeError):
                memory_blocks = ""
        if getattr(self, "_runtime_skip_profile_memory_override", False):
            memory_blocks = ""
        config_hash = ""
        try:
            from shared.config_engine import get_engine
            config_hash = get_engine().resolve().content_hash or ""
        except (ImportError, AttributeError, OSError, RuntimeError,
                TypeError, ValueError):
            pass
        categories = getattr(profile, "tool_categories", None) or []
        runtime_prompt = str(
            getattr(self, "_runtime_system_prompt_override", "") or ""
        ).strip()
        return {
            "body": runtime_prompt or str(getattr(profile, "body", "") or ""),
            "memory": str(memory_blocks),
            "tool_format": str(self._resolve_tool_format(profile) or ""),
            "categories": str(sorted(str(item) for item in categories)),
            "config_hash": str(config_hash),
        }

    def _static_prompt_signature(self):
        """Match Agent's stable session-invalidation interface.

        Request complexity is intentionally absent: moving between a simple
        direct turn and a coordinated turn must not erase the conversation.
        """
        parts = self._profile_prompt_components()
        return "\n".join([
            parts["body"],
            parts["memory"],
            parts["tool_format"],
            parts["categories"],
            parts["config_hash"],
        ])

    def _build_system_prompt(self):
        """Provide the bridge with a safe restore seed.

        The request-specific inner Agent replaces this first system message
        with its complete tool/skill prompt immediately before inference.
        """
        parts = self._profile_prompt_components()
        prompt = parts["body"]
        if parts["memory"]:
            prompt += f"\n\n<memory>\n{parts['memory']}\n</memory>"
        hindsight_memory = str(
            getattr(self, "hindsight_memory_block", "") or ""
        ).strip()
        if hindsight_memory:
            prompt += "\n\n" + hindsight_memory
        control_directives = str(
            getattr(self, "control_directive_block", "") or ""
        ).strip()
        if control_directives:
            prompt += "\n\n" + control_directives
        return prompt

    def _run_inner_agent(self, agent, message):
        """Transfer canonical history into an inner Agent and take it back."""
        if self.messages:
            agent.messages = copy.deepcopy(self.messages)
        inherited_sid = getattr(self, "session_id", None)
        if inherited_sid:
            agent.session_id = inherited_sid
        inherited_native_execution_id = str(
            getattr(self, "native_execution_id", "") or ""
        ).strip()
        if inherited_native_execution_id:
            # The bridge owns this request-scoped id. The inner Agent emits
            # native-runtime metadata, so carry the exact id across the
            # wrapper without deriving or broadening it here.
            agent.native_execution_id = inherited_native_execution_id
        # Managed-operation authority is attached to the bridge-facing
        # Orchestrator, while native request metadata is emitted by the inner
        # Agent.  Keep the durable operation identity on that hop; otherwise
        # the native runtime correctly sees an unbound delegation grant and
        # rejects every owned_workspace helper even though the operation is
        # running.  Do not infer or broaden authority here -- copy only the
        # exact operation id already validated by bridge_agent.
        inherited_operation_id = str(
            getattr(self, "managed_operation_id", "") or ""
        ).strip()
        if inherited_operation_id:
            agent.managed_operation_id = inherited_operation_id
        inherited_allowed_ports = tuple(
            getattr(self, "allowed_model_ports", ()) or ()
        )
        if inherited_allowed_ports:
            agent.allowed_model_ports = inherited_allowed_ports
        agent._runtime_auto_profile_routing = bool(
            getattr(self, "_runtime_auto_profile_routing", False)
        )
        agent.hindsight_memory_block = str(
            getattr(self, "hindsight_memory_block", "") or ""
        )
        agent.hindsight_memory_receipt = dict(
            getattr(self, "hindsight_memory_receipt", {}) or {}
        )
        agent.control_directive_block = str(
            getattr(self, "control_directive_block", "") or ""
        )
        agent.control_directive_receipt = dict(
            getattr(self, "control_directive_receipt", {}) or {}
        )
        self._last_agent = agent
        try:
            yield from agent.run_stream(message)
        finally:
            pool = getattr(self, "_pool", None)
            decision = getattr(
                pool, "_reasoning_allocation_decision", None
            )
            if isinstance(decision, dict):
                agent.reasoning_allocation_decision = copy.deepcopy(decision)
            dispatch = getattr(
                pool, "_reasoning_dispatch_record", None
            )
            if isinstance(dispatch, dict):
                agent.reasoning_dispatch_record = copy.deepcopy(dispatch)
            self.messages = copy.deepcopy(
                getattr(agent, "messages", []) or []
            )

    def _run_recorded_stream(self, message, stream):
        """Record deterministic orchestration paths that do not use Agent."""
        if not self.messages:
            self.messages = [{
                "role": "system",
                "content": self._build_system_prompt(),
            }]
        self.messages.append({
            "role": "user",
            "content": copy.deepcopy(message),
        })
        final_content = None
        try:
            for event in stream:
                if isinstance(event, FinalEvent):
                    final_content = event.content
                yield event
        finally:
            receipt_agent = self._last_agent
            dispatch = getattr(
                getattr(self, "_pool", None),
                "_reasoning_dispatch_record",
                None,
            )
            if receipt_agent is not None and isinstance(dispatch, dict):
                receipt_agent.reasoning_dispatch_record = copy.deepcopy(
                    dispatch
                )
            if final_content is not None:
                self.messages.append({
                    "role": "assistant",
                    "content": final_content,
                })

    def _run_explicit_single_helper(self, message, route_port=0):
        """Dispatch an explicitly requested sole helper without parent inference.

        The operator has already made the orchestration decision: use exactly
        one helper.  Asking the parent model to rediscover that decision costs
        a model round trip and lets it attempt tools outside the exact
        ``spawn_subtask`` surface.  The helper still runs through the normal
        profile, permission, context, tool, skill, and AgentPool contracts.
        """
        from agent.agent_dispatch import PolicyBlocked, dispatch_with_policy
        from agent.agent_profile import get_registry as get_profile_registry
        from agent.agent_tools import registry

        message_text = _message_text(message)
        full_receipt_requested = _helper_runtime_receipt_requested(message_text)
        route_observation_requested = _helper_route_observation_requested(
            message_text
        )
        receipt_requested = (
            full_receipt_requested or route_observation_requested
        )
        profile_name = _single_helper_profile_for_request(message_text) or "default"
        task_type = "implement" if profile_name == "coder-worker" else ""
        role_name = {
            "coder-worker": "hosted-coder",
            "verification-runner": "hosted-verifier",
            "advisory-reviewer": "hosted-advisory-reviewer",
            "code-reviewer": "hosted-reviewer",
            "browser-agent": "hosted-browser-helper",
        }.get(profile_name, "hosted-helper")
        try:
            # The public spawn_subtask contract defaults ordinary helpers to
            # ten loop steps. Do not silently expand a deterministic one-
            # helper fast path to a specialist profile's deep-audit ceiling.
            max_steps = min(10, max(
                1, int(get_profile_registry().get(profile_name).max_steps or 10)
            ))
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            max_steps = 10
        requested_paths = _extract_request_file_paths(message_text)
        if requested_paths and profile_name in {"default", "code-reviewer"}:
            max_steps = min(max_steps, 6)
        task = (
            "You are the sole hosted helper the user requested. Perform the "
            "helper's underlying assignment yourself and return its result to "
            "the parent. Any wording below about asking, using, or calling a "
            "helper explains why this assignment reached you; it is not an "
            "instruction to delegate again. Do not delegate to another agent.\n\n"
            + message_text
        )
        if requested_paths and profile_name in {"default", "code-reviewer"}:
            task += (
                "\n\nTQ bounded-file scope: begin with the exact operator-named "
                f"path(s): {', '.join(requested_paths)}. Read each named path "
                "at most once. Use at most one targeted follow-up search or "
                "read for a directly necessary caller or test, then return "
                "the concrete result. Do not inventory or survey the wider "
                "workspace."
            )
        if receipt_requested:
            task += (
                "\n\nDo not guess or self-report your runtime profile, context "
                "budget, skill routing, advertised tool manifest, or tool-use "
                "receipt. TQ will append those server-observed fields after "
                "your answer. Report only the requested work result."
            )
        args = {
            "name": role_name,
            "task": task,
            "profile_name": profile_name,
            "max_steps": max_steps,
        }
        if int(route_port or 0) > 0:
            # A sole live-metadata match is already an authoritative routing
            # decision. Pin it server-side instead of spending a parent-model
            # turn rediscovering the same endpoint.
            args["port"] = int(route_port)
        if task_type:
            args["task_type"] = task_type

        yield ThinkingEvent(0, content="Dispatching the requested hosted helper...")
        yield ToolCallEvent(1, "spawn_subtask", args)
        try:
            result = dispatch_with_policy(registry, "spawn_subtask", args)
        except PolicyBlocked as exc:
            result = json.dumps({
                "error": f"spawn_subtask blocked by policy: {exc}"
            })
        except Exception as exc:  # noqa: BLE001 - preserve tool error contract
            result = json.dumps({"error": str(exc)})

        try:
            payload = json.loads(str(result or ""))
        except (TypeError, ValueError, json.JSONDecodeError):
            payload = {}
        server_receipt = (
            _server_helper_runtime_receipt(payload, profile_name, task)
            if receipt_requested else None
        )
        error = str(payload.get("error") or "").strip() if isinstance(payload, dict) else ""
        yield ToolResultEvent(1, "spawn_subtask", result, error=bool(error))

        # Keep the ordinary routing receipt truthful even though the parent
        # model was deliberately skipped. Child usage is the only model usage
        # in this optimized turn.
        effective = getattr(self, "_last_agent", None)
        if effective is not None:
            try:
                effective._tools_used.add("spawn_subtask")
            except (AttributeError, TypeError):
                effective._tools_used = {"spawn_subtask"}
            usage = payload.get("usage") if isinstance(payload, dict) else {}
            if isinstance(usage, dict):
                effective._total_usage = {
                    key: max(0, int(value or 0))
                    for key, value in usage.items()
                    if isinstance(value, (int, float))
                }
            metrics = payload.get("runtime_metrics") if isinstance(payload, dict) else {}
            if isinstance(metrics, dict):
                for source_key, target_key in (
                    ("peak_prompt_tokens", "_peak_prompt_tokens"),
                    ("cached_prompt_tokens", "_cached_prompt_tokens"),
                    ("tool_result_chars", "_tool_result_chars"),
                    ("tool_result_tokens_estimated", "_tool_result_tokens_estimated"),
                    ("tool_error_count", "_tool_error_count"),
                    ("context_management_count", "_context_management_count"),
                ):
                    try:
                        setattr(effective, target_key, max(0, int(metrics.get(source_key) or 0)))
                    except (TypeError, ValueError):
                        pass

        answer = str(payload.get("answer") or "").strip() if isinstance(payload, dict) else ""
        usage = payload.get("usage") if isinstance(payload, dict) else None
        if error:
            final = f"The requested helper did not complete successfully.\n\nReason: {error}"
            if answer:
                final += f"\n\nHelper's final message:\n{answer}"
            yield FinalEvent(1, final, usage=usage)
        elif answer:
            final = answer
            if server_receipt:
                formatter = (
                    _format_server_helper_runtime_receipt
                    if full_receipt_requested
                    else _format_server_helper_route_observation
                )
                receipt_text = formatter(server_receipt)
                if receipt_text not in final:
                    final += "\n\n" + receipt_text
            yield FinalEvent(1, final, usage=usage)
        else:
            final = "The requested helper completed but returned no final message."
            if server_receipt:
                formatter = (
                    _format_server_helper_runtime_receipt
                    if full_receipt_requested
                    else _format_server_helper_route_observation
                )
                final += "\n\n" + formatter(server_receipt)
            yield FinalEvent(1, final, usage=usage)

    def run_stream(self, message):
        """Run the orchestrator, yielding StepEvents.

        Audit 2026-04-28 (codex_memory_audit.md #6): the simple-goal
        fast path used to ``return`` directly, skipping the try/finally
        block that drains the per-orchestrator AgentPool. Pool workers
        then lingered until module-level ``close_all_pools(wait=True)``
        fired during bridge shutdown, accumulating idle threads across
        many simple-goal requests. Now the entire body is wrapped in
        try/finally so the pool drain + current-pool-clear ALWAYS run,
        regardless of which branch was taken.
        """
        # _run_inner_agent propagates session_id so capability banners and
        # native runtime session isolation remain session-scoped.
        message_text = _message_text(message)
        request_root = _infer_request_artifact_root(message_text)
        self._pool._request_artifact_root = request_root
        self._pool._request_contract_text = message_text
        self._pool._request_relative_artifacts = _request_relative_artifacts(
            message_text,
            request_root,
        )
        # Children are fresh agents, but they receive a bounded, task-specific
        # context capsule compiled by AgentPool. Capture only prior turns here;
        # the current request is carried separately at higher authority.
        self._pool.parent_history_messages = copy.deepcopy(self.get_history())
        self._pool.parent_current_request = message_text
        single_helper_request = _explicit_single_helper_request(message_text)
        helper_route_candidates = (
            _helper_route_candidates(
                message_text, current_port=self.model_port,
            )
            if single_helper_request else ()
        )
        helper_route_selection = bool(helper_route_candidates)
        self._pool._request_single_helper_limit = (
            1 if single_helper_request else 0
        )
        self._pool._request_single_helper_count = 0
        self._pool._request_single_helper_route_ports = tuple(
            helper_route_candidates
        )
        self._pool._reasoning_allocation_decision = None
        self._pool._reasoning_dispatch_record = None
        self._pool._reasoning_allocation_exemption = ""

        try:
            if str(getattr(self, "managed_operation_id", "") or "").strip():
                # The durable operation contract is already the plan. Always
                # use the managed orchestration tool surface, even when a
                # continuation prompt happens to look syntactically simple,
                # and never enter either deterministic legacy DAG fast path.
                log.info(
                    "Orchestrator: managed operation, using durable helper loop"
                )
                self._ensure_tools()
                agent = self._create_orchestrator_agent()
                yield ThinkingEvent(
                    0, content="Reconciling durable operation state..."
                )
                yield from self._run_inner_agent(agent, message)
                return
            explicit_parallel_plan = self._should_run_direct_parallel_plan(message_text)
            explicit_artifact_plan = self._should_run_explicit_artifact_plan(message_text)
            if (
                single_helper_request
                and len(helper_route_candidates) <= 1
                and not explicit_parallel_plan
                and not explicit_artifact_plan
            ):
                log.info(
                    "Orchestrator: explicit one-helper request, dispatching "
                    "directly route=%s",
                    helper_route_candidates[0] if helper_route_candidates else "current",
                )
                self._ensure_tools()
                direct_port = self._fast_direct_model_port(message_text)
                receipt_agent = self._create_plain_agent(
                    model_port=direct_port,
                    allowed_tools={"spawn_subtask"},
                )
                # The bridge reads routing and receipt telemetry from the last
                # request-scoped Agent. This object owns the exact 1/1 parent
                # tool manifest even though no parent inference is needed.
                self._last_agent = receipt_agent
                yield from self._run_recorded_stream(
                    message,
                    self._run_explicit_single_helper(
                        message,
                        route_port=(
                            helper_route_candidates[0]
                            if helper_route_candidates else 0
                        ),
                    ),
                )
                return
            if (
                single_helper_request
                and helper_route_selection
                and not explicit_parallel_plan
                and not explicit_artifact_plan
            ):
                log.info(
                    "Orchestrator: route-specific one-helper request, using "
                    "bounded parent routing"
                )
                self._ensure_tools()
                agent = self._create_helper_router_agent(
                    route_ports=helper_route_candidates,
                )
                self._last_agent = agent
                yield ThinkingEvent(
                    0, content="Selecting the requested helper route..."
                )
                yield from self._run_inner_agent(agent, message)
                return
            if (
                is_simple_goal(message_text)
                and not explicit_parallel_plan
                and not explicit_artifact_plan
            ):
                log.info("Orchestrator: bounded direct goal, handling directly")
                direct_port = self._fast_direct_model_port(message_text)
                if _BOUNDED_SYSTEM_INSPECTION_RE.search(message_text):
                    direct_tools = {"system_health_snapshot"}
                elif (
                    _EXPLICIT_SIMPLE_RESPONSE_RE.search(message_text)
                    or _CONVERSATIONAL_SIMPLE_RE.search(message_text)
                ):
                    # The request itself proves that no external observation
                    # or mutation is needed.  An exact empty allowlist keeps
                    # native MCP and outer tool schemas out of this turn,
                    # reducing prompt preparation without changing the
                    # profile, reasoning effort, history, or answer contract.
                    direct_tools = set()
                else:
                    direct_tools = None
                agent = self._create_plain_agent(
                    model_port=direct_port,
                    allowed_tools=direct_tools,
                )
                selected_port = int(direct_port or self.model_port)
                selected_model = ""
                try:
                    from agent.agent_router import fleet
                    endpoint = fleet.get(selected_port)
                    selected_model = str(
                        getattr(endpoint, "model_name", "") or ""
                    )
                except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
                    selected_model = ""
                route_label = selected_model or f"route :{selected_port}"
                if direct_tools == {"system_health_snapshot"}:
                    tool_label = " with one scoped health tool"
                elif direct_tools == set():
                    tool_label = " with no tool schemas needed"
                else:
                    tool_label = " with the routed tool surface"
                yield TurnStatusEvent(
                    0,
                    message=f"{route_label} selected{tool_label}; waiting for native progress",
                    phase="route_ready",
                    model_port=selected_port,
                    model_name=selected_model,
                    tools=sorted(direct_tools or []),
                )
                yield from self._run_inner_agent(agent, message)
                return

            log.info("Orchestrator: complex goal, entering orchestration mode")
            self._ensure_tools()
            if explicit_parallel_plan:
                self._pool._reasoning_allocation_exemption = (
                    "explicit user parallel plan"
                )
                yield from self._run_recorded_stream(
                    message, self._run_direct_parallel_plan(message)
                )
                return
            if explicit_artifact_plan:
                self._pool._reasoning_allocation_exemption = (
                    "server-owned explicit artifact plan"
                )
                yield from self._run_recorded_stream(
                    message, self._run_explicit_artifact_plan(message)
                )
                return
            agent = self._create_orchestrator_agent()
            yield ThinkingEvent(0, content="Analyzing request complexity...")
            yield from self._run_inner_agent(agent, message)
        finally:
            _clear_current_pool()
            # Tier 6a (T6a-1): drain the per-orchestrator pool on exit so
            # its workers don't linger until ``close_all_pools(wait=True)``
            # during bridge shutdown. ``wait=False`` matches the per-request
            # cleanup contract — in-flight sub-agent work is cancelled
            # rather than blocking the caller. The module-level registry
            # catches any stragglers at process teardown.
            try:
                self._pool.shutdown(wait=False)
            except (RuntimeError, AttributeError) as e:
                log.debug("orchestrator pool shutdown on run_stream exit: %s", e)

    def _should_run_direct_parallel_plan(self, message):
        """Return True for explicit requests to create parallel subtasks.

        This keeps the user-visible Chat orchestrator deterministic for the
        core orchestration workflow. Local grammar-constrained models can still
        pick unrelated tools even under a forced first-tool grammar; the task
        executor is the reliable concurrency boundary.
        """
        return bool(_DIRECT_PARALLEL_SUBTASK_RE.search(_message_text(message)))

    def _active_team_routing(self):
        """Return this session's exact active-team ports and role mapping.

        Team selection is deliberately session-scoped.  Never widen a missing
        or stale team reference to the global fleet: that can silently route a
        hosted-only request to a CLI or local endpoint.
        """
        session_id = str(getattr(self, "session_id", "") or "").strip()
        if not session_id:
            return [], {}
        try:
            from agent.fleet_team_control import (
                active_team_ports,
                active_team_role_ports,
            )
            ports = [int(port) for port in active_team_ports(session_id)]
            role_ports = active_team_role_ports(session_id)
        except (ImportError, RuntimeError, TypeError, ValueError):
            return [], {}
        allowed = {
            int(port) for port in (
                getattr(self, "allowed_model_ports", ()) or ()
            )
            if str(port).isdigit()
        }
        if allowed:
            ports = [port for port in ports if port in allowed]
            role_ports = {
                str(role): [
                    int(port) for port in values
                    if int(port) in allowed
                ]
                for role, values in (role_ports or {}).items()
            }
        return sorted(set(ports)), role_ports or {}

    @staticmethod
    def _message_references_active_team(message):
        return bool(re.search(
            r"(?i)\b(?:active|current)\s+(?:hosted[- ]only\s+)?team\b",
            _message_text(message),
        ))

    def _active_team_role_port(self, role):
        ports, role_ports = self._active_team_routing()
        candidates = [
            int(port) for port in role_ports.get(
                str(role or "").strip().lower(), []
            )
            if int(port) in set(ports)
        ]
        return candidates[0] if candidates else None

    def _active_team_qualified_worker_port(self):
        """Prefer a team-declared qualified worker for fragile tool checks."""
        ports, role_ports = self._active_team_routing()
        worker_ports = [
            int(port) for port in role_ports.get("worker", [])
            if int(port) in set(ports)
        ]
        try:
            from agent.agent_router import fleet
            for port in worker_ports:
                endpoint = fleet.get(port)
                config = getattr(endpoint, "load_config", None) or {}
                if str(config.get("responsibility_class") or "").lower() == "qualified":
                    return port
        except (ImportError, KeyError, RuntimeError, TypeError, ValueError):
            pass
        return worker_ports[0] if worker_ports else None

    def _should_run_explicit_artifact_plan(self, message):
        """Return True when the user supplied an exact artifact contract.

        Local models have repeatedly stalled by calling create_task_plan with
        malformed arguments for prompts that already contain enough structure
        to build the DAG deterministically. Keep this route narrow: it only
        handles explicit multi-artifact coding requests with an inferred root.
        """
        text = _message_text(message)
        root = getattr(self._pool, "_request_artifact_root", "")
        rels = getattr(self._pool, "_request_relative_artifacts", []) or []
        if not root or len(rels) < 3:
            return False
        if not any(
            str(rel).lower().endswith((
                ".html", ".htm", ".css", ".js", ".mjs", ".json", ".md",
                ".txt", ".csv"
            ))
            for rel in rels
        ):
            return False
        has_exact_contract = bool(re.search(
            r"(?i)\b("
            r"project\s+root|"
            r"project\s+under|"
            r"artifacts?\s+under|"
            r"write\s+canvas-readable\s+artifacts|"
            r"create\s+exactly|write\s+exactly|add\s+exactly|"
            r"update\s+exactly|edit\s+exactly|"
            r"with\s+exactly\s+(?:these\s+)?files|"
            r"exactly\s+these\s+files|"
            r"do\s+not\s+create\s+any\s+other\s+files|"
            r"use\s+a\s+task\s+plan"
            r")\b",
            text,
        ))
        has_file_action = bool(re.search(
            r"(?i)\b(create|write|add|build|update|edit|repair)\b",
            text,
        ))
        return has_exact_contract and has_file_action

    def _build_explicit_artifact_plan(self, message):
        root = getattr(self._pool, "_request_artifact_root", "")
        rels = getattr(self._pool, "_request_relative_artifacts", []) or []
        plan = _augment_plan_with_request_artifact_tasks(
            [],
            fallback_root=root,
            request_rels=rels,
            request_text=_message_text(message),
        )
        if not isinstance(plan, list):
            return []
        valid = []
        for item in plan:
            if not isinstance(item, dict) or not item.get("id") or not item.get("description"):
                continue
            valid.append(item)
        lower_rels = [str(rel or "").replace("\\", "/").lower() for rel in rels]
        py_rels = [
            str(rel or "").replace("\\", "/")
            for rel in rels
            if str(rel or "").replace("\\", "/").lower().endswith((".py", ".pyi"))
        ]
        has_python_project = bool(py_rels) or any(
            rel.startswith("tests/") for rel in lower_rels)
        wants_tests = bool(re.search(
            r"(?i)(pytest|py_compile|unittest|unit\s+tests?|tests/|"
            r"test[_-][\w.-]+\.py|python\s+test[_-][\w.-]+\.py|"
            r"runnable\s+directly)",
            _message_text(message),
        ))
        if has_python_project and wants_tests and root:
            verify_id = _unique_plan_item_id(valid, "auto-verify-python-artifacts")
            shell_root = _normalize_expected_path(root) or root.rstrip("/")
            expected = "\n".join(
                f"- {rel}" for rel in rels
                if str(rel or "").strip()
            )
            py_compile_targets = " ".join(py_rels)
            commands = []
            safe_root = str(shell_root).replace("'", "'\"'\"'")
            command_prefix = f"cd '{safe_root}' && "
            python_exe = "/opt/tq-python/bin/python3"
            if py_compile_targets:
                commands.append(
                    f"{command_prefix}{python_exe} -m py_compile {py_compile_targets}"
                )
            test_rels = [
                rel for rel in lower_rels
                if re.search(r"(^|/)test[_-].*\.py$", rel)
            ]
            for test_rel in test_rels:
                if test_rel.startswith("tests/"):
                    commands.append(
                        f"{command_prefix}{python_exe} -m pytest {test_rel} -q"
                    )
                else:
                    commands.append(f"{command_prefix}{python_exe} {test_rel}")
            if {
                "calculator.py",
                "test_calculator.py",
            }.issubset(set(lower_rels)) and re.search(
                r"(?i)\b(evaluate_expression|percent|sqrt|calculator)\b",
                _message_text(message),
            ):
                commands.append(
                    command_prefix
                    + f"{python_exe} -c \"from calculator import evaluate_expression, "
                    "evaluate, percent; "
                    "assert evaluate_expression('200 % 10') == 20; "
                    "assert evaluate_expression('2 ^ 3') == 8; "
                    "assert evaluate_expression('sqrt(9)') == 3; "
                    "assert evaluate_expression('2 + 3 ^ 2 * (4 - 1)') == 29; "
                    "assert percent(200, 10) == 20; "
                    "assert evaluate('2 + 3') == evaluate_expression('2 + 3'); "
                    "exec('def must_fail(expr):\\n    try:\\n        "
                    "evaluate_expression(expr)\\n    except Exception:\\n        "
                    "return True\\n    raise AssertionError(expr)'); "
                    "[must_fail(expr) for expr in ['+ 2', '+2', '2 +', "
                    "'1 2', '', '(2 + 3']]\""
                )
            command_lines = "\n".join(f"- {cmd}" for cmd in commands)
            valid.append({
                "id": verify_id,
                "title": "Verify Python artifacts",
                "description": (
                    "Run final verification for the exact Python artifact set. "
                    f"Target project root: {root.rstrip('/')}.\n\n"
                    f"Expected files:\n{expected}\n\n"
                    "Use a shell execution tool from the target project root and "
                    "run these commands exactly:\n"
                    f"{command_lines}\n\n"
                    "If any command exits nonzero, final answer must start with "
                    "FAIL and include the failing command and relevant output. "
                    "Only answer PASS after every command exits 0."
                ),
                "depends_on": [
                    str(item.get("id"))
                    for item in valid
                    if isinstance(item, dict)
                    and item.get("id")
                    and item.get("task_type") == "implement"
                ],
                "profile_name": "code-reviewer",
                "task_type": "test",
                "output_path": root.rstrip("/"),
                "route_model": False,
            })
        return valid

    def _run_explicit_artifact_plan(self, message):
        plan = self._build_explicit_artifact_plan(message)
        if not plan:
            yield FinalEvent(
                1,
                "Explicit artifact plan failed: no valid task plan could be synthesized.",
            )
            return

        args = {"plan_json": plan}
        log.info("ORCH explicit artifact plan: %d tasks", len(plan))
        yield ThinkingEvent(0, content="Creating deterministic artifact task plan...")
        yield ToolCallEvent(1, "create_task_plan", args)
        result_box = {}
        done = threading.Event()

        def _run_plan():
            try:
                result_box["result"] = self._execute_direct_task_plan(plan)
            except BaseException:  # noqa: BLE001 - report through tool result
                result_box["error"] = traceback.format_exc()
            finally:
                done.set()

        plan_context = contextvars.copy_context()
        thread = threading.Thread(
            target=plan_context.run,
            args=(_run_plan,),
            name="explicit-artifact-task-plan",
            daemon=True,
        )
        thread.start()
        last_progress = ""
        while not done.wait(5):
            queue = getattr(self._pool, "_last_queue", None)
            if queue is None:
                progress = "Task plan starting..."
            else:
                try:
                    snapshot = queue.status_snapshot()
                    counts = {}
                    running = []
                    for task_id, info in snapshot.items():
                        status = str((info or {}).get("status") or "unknown")
                        counts[status] = counts.get(status, 0) + 1
                        if status == "running":
                            running.append(str((info or {}).get("title") or task_id))
                    total = sum(counts.values())
                    completed = counts.get("completed", 0)
                    failed = counts.get("failed", 0)
                    cancelled = counts.get("cancelled", 0)
                    running_text = ", ".join(running[:3]) if running else "none"
                    progress = (
                        f"Task plan running: {completed}/{total} complete; "
                        f"running: {running_text}; ready={counts.get('ready', 0)}; "
                        f"pending={counts.get('pending', 0)}"
                    )
                    if failed or cancelled:
                        progress += f"; failed={failed}; cancelled={cancelled}"
                except Exception as exc:  # noqa: BLE001 - progress is best effort
                    progress = f"Task plan running; status snapshot unavailable: {exc}"
            if progress != last_progress:
                yield ThinkingEvent(1, content=progress)
                last_progress = progress
        if result_box.get("error"):
            result = json.dumps({"error": result_box["error"][-2000:]})
        else:
            result = result_box.get("result", "")
        is_error = isinstance(result, str) and (
            result.startswith("{\"error\"") or result.startswith("Invalid ")
        )
        yield ToolResultEvent(1, "create_task_plan", result, error=is_error)
        if is_error:
            yield FinalEvent(1, f"Explicit artifact plan failed: {result}")
            return

        failed = re.findall(r"\[failed\]\s+([^\s]+)", result)
        completed = re.findall(r"\[completed\]\s+([^\s]+)", result)
        verification_failed = _plan_result_has_unresolved_verification_failure(
            result)
        contract_failures = _requested_artifact_contract_failures(
            message,
            artifact_root=getattr(self._pool, "_request_artifact_root", ""),
            request_rels=getattr(self._pool, "_request_relative_artifacts", []),
        )
        failed_superseded = bool(
            failed
            and not verification_failed
            and not contract_failures
            and _failed_plan_ids_are_supersedable_artifact_tasks(plan, failed)
        )
        if failed_superseded:
            failed = []
        if failed or verification_failed or contract_failures:
            summary = (
                f"Artifact plan finished with {len(completed)} completed and "
                f"{len(failed)} failed task(s)"
                + (f": {', '.join(failed)}." if failed else ".")
            )
            if verification_failed or contract_failures:
                summary += " Verification failed; PASS is not asserted."
            if contract_failures:
                summary += "\n" + "\n".join(
                    f"- {failure}" for failure in contract_failures[:6]
                )
        else:
            finished_count = len(plan) if failed_superseded else (len(completed) or len(plan))
            summary = (
                f"Artifact plan completed: {finished_count} "
                "task(s) finished."
            )
            if failed_superseded:
                summary += (
                    " Final artifact verification passed; all expected artifact "
                    "path(s) exist and required references are satisfied."
                )
            if re.search(r"(?i)\bfinal answer must (?:say|include) PASS\b|\bmust say PASS\b", _message_text(message)):
                summary = "PASS\n\n" + summary
        yield FinalEvent(1, summary)

    def _execute_direct_task_plan(self, plan):
        pool = self._pool
        queue = TaskQueue()
        _set_current_queue(queue)
        pool._last_queue = queue
        tasks = []
        for item in plan:
            if not isinstance(item, dict) or "id" not in item or "description" not in item:
                return json.dumps({
                    "error": (
                        f"Invalid task item: {json.dumps(item)[:200]}. "
                        "Each task needs 'id' and 'description'."
                    )
                })
            explicit_port = bool(item.get("port"))
            task_port = item.get("port") or getattr(pool, "model_port", None) or 8080
            required_caps = _coerce_plan_array_field(
                item, "required_capabilities")
            profile_name = (
                _coerce_plan_scalar_field(
                    item, "profile_name", "default") or "default"
            )
            task_type = _coerce_plan_scalar_field(
                item, "task_type", "") or ""
            profile_name = _canonical_plan_profile_name(
                item, profile_name, task_type)
            item["profile_name"] = profile_name
            model_tier = _coerce_plan_scalar_field(
                item, "model_tier", "") or ""
            if not model_tier:
                model_tier = _default_model_tier_for_plan_task(
                    profile_name, task_type)
            route_model = item.get("route_model")
            if route_model is None:
                route_model = (
                    not explicit_port
                    and bool(task_type or model_tier or required_caps)
                )
            agent_config = {
                "port": task_port,
                "port_explicit": explicit_port,
                "system_prompt": item.get("system_prompt", ""),
                "tool_format": item.get(
                    "tool_format",
                    getattr(pool, "tool_format", "auto"),
                ),
                "output_path": item.get("output_path", ""),
                "profile_name": profile_name,
                "task_type": task_type,
                "model_tier": model_tier,
                "required_capabilities": required_caps,
                "required_artifact_contains": _coerce_plan_array_field(
                    item, "required_artifact_contains"),
                "route_model": bool(route_model),
            }
            for field in (
                "tool_filter_floor", "tool_categories",
                "allowed_tools", "disallowed_tools",
            ):
                if field not in item:
                    continue
                values = _coerce_plan_array_field(item, field)
                if values or (
                    field in {"tool_filter_floor", "tool_categories"}
                    and profile_name not in _CREATOR_RUNTIME_PROFILE_NAMES
                ):
                    agent_config[field] = values
            if "disallowed_tools" in item:
                agent_config["disallowed_tools"] = _coerce_plan_array_field(
                    item, "disallowed_tools")
            if item.get("semantic_verification"):
                agent_config["semantic_verification"] = True
            if "learning_enabled" in item:
                agent_config["learning_enabled"] = bool(
                    item.get("learning_enabled"))
            if (
                (profile_name == "coder-worker" or task_type == "implement")
                and getattr(pool, "_request_artifact_root", "")
                and getattr(pool, "_request_relative_artifacts", None)
            ):
                _root = getattr(pool, "_request_artifact_root", "")
                request_rels = getattr(pool, "_request_relative_artifacts", [])
                allowed_paths = _task_allowed_write_paths(
                    _root, item, request_rels)
                if not allowed_paths:
                    allowed_paths = _request_allowed_write_paths(
                        _root,
                        getattr(pool, "_request_relative_artifacts", []),
                    )
                if allowed_paths:
                    agent_config["allowed_write_paths"] = allowed_paths
            max_steps = _coerce_plan_scalar_field(item, "max_steps")
            if _plan_item_needs_readonly_file_budget(item):
                max_steps = _coerce_min_plan_steps(max_steps, 8)
            if max_steps is not None:
                agent_config["max_steps"] = max_steps
            _apply_tier_behavior(agent_config)  # CO-5: tier → behavior
            tasks.append(Task(
                id=item["id"],
                title=_coerce_plan_scalar_field(
                    item, "title", item["id"]) or item["id"],
                description=item["description"],
                depends_on=_coerce_plan_array_field(item, "depends_on"),
                agent_config=agent_config,
            ))
        try:
            queue.add_batch(tasks)
        except Exception as e:
            log.error("ORCH explicit artifact plan invalid task graph: %s", e)
            return json.dumps({"error": f"Invalid task graph: {e}"})

        old_fail_fast = getattr(pool, "_task_dag_fail_fast", None)
        pool._task_dag_fail_fast = False
        try:
            executor = TaskExecutor(
                queue,
                pool,
                middleware=self.middleware,
                replan_callback=make_review_fix_replan_callback(),
            )
            t0 = __import__("time").perf_counter()
            results = executor.execute()
            results = _apply_post_plan_artifact_verification(tasks, results)
            results = _mark_repaired_review_failures_superseded(results)
            try:
                repair_passes = max(
                    0,
                    int(os.environ.get("TQ_TASK_PLAN_REPAIR_PASSES", "2")),
                )
            except (TypeError, ValueError):
                repair_passes = 2
            for repair_idx in range(repair_passes):
                current_by_id = {
                    str(r.get("id", "")): r
                    for r in results
                    if isinstance(r, dict)
                }
                incomplete_ids = {
                    task_id
                    for task_id, result in current_by_id.items()
                    if result.get("status") in _INCOMPLETE_TASK_STATUSES
                }
                if not incomplete_ids:
                    break

                repair_tasks = []
                for task in tasks:
                    task_id = str(getattr(task, "id", "") or "")
                    if task_id not in incomplete_ids:
                        continue
                    repair_deps = [
                        dep for dep in getattr(task, "depends_on", [])
                        if str(dep) in incomplete_ids
                    ]
                    repair_tasks.append(Task(
                        id=task.id,
                        title=task.title,
                        description=task.description,
                        depends_on=repair_deps,
                        agent_config=dict(task.agent_config or {}),
                    ))
                if not repair_tasks:
                    break

                log.warning(
                    "ORCH explicit artifact task_plan repair pass %d: rerunning %d incomplete task(s): %s",
                    repair_idx + 1,
                    len(repair_tasks),
                    [task.id for task in repair_tasks],
                )
                repair_queue = TaskQueue()
                _set_current_queue(repair_queue)
                pool._last_queue = repair_queue
                try:
                    repair_queue.add_batch(repair_tasks)
                except Exception as e:
                    log.error(
                        "ORCH explicit artifact repair invalid task graph: %s",
                        e,
                    )
                    break

                repair_executor = TaskExecutor(
                    repair_queue,
                    pool,
                    middleware=self.middleware,
                    replan_callback=make_review_fix_replan_callback(),
                )
                repair_results = repair_executor.execute()
                merged_by_id = dict(current_by_id)
                for result in repair_results:
                    if isinstance(result, dict) and result.get("id"):
                        merged_by_id[str(result["id"])] = result
                ordered_results = [
                    merged_by_id[str(task.id)]
                    for task in tasks
                    if str(task.id) in merged_by_id
                ]
                results = _apply_post_plan_artifact_verification(
                    tasks,
                    ordered_results,
                )
                results = _mark_repaired_review_failures_superseded(results)
            elapsed = (__import__("time").perf_counter() - t0) * 1000
        finally:
            if old_fail_fast is None:
                try:
                    delattr(pool, "_task_dag_fail_fast")
                except AttributeError:
                    pass
            else:
                pool._task_dag_fail_fast = old_fail_fast
        log.info(
            "ORCH explicit artifact task_plan executed [%.0fms] %d tasks: %s",
            elapsed, len(results), [(r["id"], r["status"]) for r in results],
        )

        task_by_id = {str(getattr(task, "id", "")): task for task in tasks}
        lines = [f"Task plan executed: {len(results)} tasks"]
        for r in results:
            status = r["status"]
            preview = (r.get("result") or r.get("error") or "")[:500]
            if status in {"failed", "cancelled", "blocked"}:
                note = _task_plan_failure_artifact_note(
                    task_by_id.get(str(r.get("id", "")))
                )
                if note and note not in preview:
                    preview = f"{preview}; {note}" if preview else note
            lines.append(f"  [{status}] {r['id']} ({r['title']}): {preview}")
        summary_text = "\n".join(lines)
        if (
            results
            and all(r.get("status") == "completed" for r in results)
            and _task_plan_has_terminal_delivery_work(tasks, results)
        ):
            with pool._task_plan_lock:
                pool._task_plan_terminal_success = True
                pool._task_plan_terminal_summary = summary_text
        return summary_text

    def _build_direct_parallel_plan(self, message):
        message_text = _message_text(message)
        lower = message_text.lower()
        active_team_ports, _active_team_roles = self._active_team_routing()
        reviewer_port = self._active_team_role_port("reviewer")
        qualified_worker_port = self._active_team_qualified_worker_port()
        if all(k in lower for k in ("loaded fleet", "available tools", "profile")):
            return [
                {
                    "id": "t1",
                    "title": "Check Loaded Fleet",
                    "description": (
                        "Use fleet_status to report the currently loaded model fleet: "
                        "models, ports, capabilities, VRAM/context, and health. Keep it concise."
                    ),
                    "depends_on": [],
                    "max_steps": 4,
                    "tool_format": "grammar",
                },
                {
                    "id": "t2",
                    "title": "List Available Tools",
                    "description": (
                        "Use list_available_tools with a practical limit to summarize "
                        "available agent tools by name and category. Keep it concise."
                    ),
                    "depends_on": [],
                    "max_steps": 4,
                    "tool_format": "grammar",
                },
                {
                    "id": "t3",
                    "title": "Summarize Profile Constraints",
                    "description": (
                        "Summarize active orchestrator profile constraints from this prompt: "
                        "decompose complex requests, use create_task_plan/spawn_subtask/"
                        "check_task_status for orchestration, keep subtasks independent "
                        "where possible, and verify results before synthesis. Keep it concise."
                    ),
                    "depends_on": [],
                    "max_steps": 1,
                    "tool_format": "openai",
                },
            ]

        def _profile_hint(text):
            lowered = (text or "").lower()
            for profile_name in _EXPLICIT_SUBAGENT_PROFILE_NAMES:
                if re.search(
                    rf"\b(?:use|using|profile_name|profile)\s+[`'\"]?{re.escape(profile_name)}\b",
                    lowered,
                ):
                    return profile_name
            if "coder-worker" in lowered:
                return "coder-worker"
            if "code-reviewer" in lowered:
                return "code-reviewer"
            if "coder" in lowered:
                if re.search(r"\b(review|audit|critique)\b", lowered):
                    return "code-reviewer"
                return "coder-worker"
            if "security-auditor" in lowered or "security auditor" in lowered:
                return "security-auditor"
            if "browser-agent" in lowered or "browser agent" in lowered:
                return "browser-agent"
            return None

        task_text = message_text
        reviewer_request = ""
        reviewer_match = re.search(
            r"(?is)(?:\bthen\b\s*)?(?:have|ask|use)\s+(?:the\s+)?"
            r"(?:hosted\s+|remote\s+)?reviewer\b.*$",
            task_text,
        )
        if reviewer_match:
            reviewer_request = reviewer_match.group(0).strip(" .")
            task_text = task_text[:reviewer_match.start()].rstrip(" .")
        if ":" in task_text:
            prefix, rest = task_text.split(":", 1)
            prefix_lower = prefix.lower()
            if "parallel" in prefix_lower and (
                "subtask" in prefix_lower
                or (
                    "independent" in prefix_lower
                    and re.search(
                        r"\b(check|task|review|probe|inspection)s?\b",
                        prefix_lower,
                    )
                )
            ):
                task_text = rest.strip()
        clauses = re.split(
            r"(?:^|\s*,\s*|\s+and\s+)one\s+(?="
            r"(?:use|check|checks|list|lists|summari[sz]e|summari[sz]es|"
            r"review|reviews|inspect|inspects|create|creates|write|writes|"
            r"read|reads)\b"
            r")",
            task_text,
        )
        tasks = []
        message_profile = _profile_hint(message_text)
        for idx, clause in enumerate([c.strip(" .:") for c in clauses if c.strip()], 1):
            if idx > self.max_concurrent:
                break
            clause_lower = clause.lower()
            profile_name = _profile_hint(clause) or message_profile
            title = f"Subtask {idx}"
            if profile_name == "code-reviewer":
                title = "Review Code/Profile Evidence"
            elif profile_name == "coder-worker":
                title = "Run Coder Worker Subtask"
            elif profile_name:
                title = f"Run {profile_name} Subtask"
            elif "fleet" in clause_lower:
                title = "Check Loaded Fleet"
            elif "tool" in clause_lower:
                title = "List Available Tools"
            elif re.search(r"\bprofile\s+constraints?\b|\bconstraint\b", clause_lower):
                title = "Summarize Profile Constraints"
            tasks.append({
                "id": f"t{idx}",
                "title": title,
                "description": clause,
                "depends_on": [],
                "max_steps": 4,
                "tool_format": "auto",
            })
            if profile_name:
                tasks[-1]["profile_name"] = profile_name
            if (
                re.search(r"\b(?:bridge|tq\s+service|service)\b", clause_lower)
                and re.search(r"\b(?:health|ready|readiness|status)\b", clause_lower)
            ):
                tasks[-1].update({
                    "title": "Check TQ Service Health",
                    "description": (
                        clause
                        + "\n\nUse system_health_snapshot and "
                        "system_port_snapshot only. Probe the TQ bridge on "
                        "port 10090. Do not inspect source files or logs unless "
                        "one of those bounded snapshots reports a failure."
                    ),
                    "max_steps": 5,
                    "task_type": "explore",
                    "tool_categories": ["system"],
                    "tool_filter_floor": [
                        "system_health_snapshot",
                        "system_port_snapshot",
                    ],
                    "required_evidence": True,
                })
                if qualified_worker_port:
                    tasks[-1]["port"] = qualified_worker_port
            if (
                re.search(r"\b(?:remote[- ]?routes?|ports?)\b", clause_lower)
                and re.search(
                    r"\b(?:unique|uniqueness|provider|distribution|fleet)\b",
                    clause_lower,
                )
            ):
                tasks[-1].update({
                    "title": "Check Hosted Route Topology",
                    "description": (
                        clause
                        + "\n\nCall fleet_status once and derive the port "
                        "uniqueness and provider distribution only from that "
                        "live result. Do not inspect preset or source files."
                        + (
                            " For this session, evaluate only the active-team "
                            f"ports {active_team_ports}; do not report unrelated "
                            "global fleet routes."
                            if active_team_ports else ""
                        )
                    ),
                    "max_steps": 3,
                    "task_type": "explore",
                    "tool_categories": ["fleet"],
                    "tool_filter_floor": ["fleet_status"],
                    "required_evidence": True,
                })
            if (
                "chat ui" in clause_lower
                and re.search(
                    r"\b(?:profile|model|effort|reply[- ]?limit|emit)\b",
                    clause_lower,
                )
            ):
                reasoning = str(
                    getattr(self, "native_reasoning_effort_override", "") or ""
                ).strip() or "endpoint default"
                tasks[-1].update({
                    "title": "Check Emitted Chat Routing",
                    "description": (
                        "Review this one self-contained contract and return "
                        "receipt-reviewer JSON immediately. The authoritative "
                        "routing envelope received by the server for this "
                        "parent turn is: "
                        f"profile={self.profile_name}; model_port={self.model_port}; "
                        f"reasoning_effort={reasoning}; "
                        f"reply_limit={self.response_max_tokens or 'profile default'}. "
                        "Do not infer different values from source files, saved "
                        "browser state, or defaults. The outer UI qualification "
                        "compares these emitted values with the visible controls. "
                        "Set verdict=pass when all four fields are present; "
                        "otherwise set verdict=revise and name the missing field."
                    ),
                    "max_steps": 1,
                    "profile_name": "receipt-reviewer",
                    "task_type": "evidence",
                    "tool_categories": [],
                    "tool_filter_floor": [],
                    "required_evidence": True,
                })
                if reviewer_port:
                    tasks[-1]["port"] = reviewer_port
            if profile_name == "code-reviewer":
                tasks[-1]["description"] = (
                    clause
                    + "\n\nRead-only reviewer guardrails: use targeted "
                    "read_file and grep_files/search_files calls for the "
                    "named files. Do not run a tool-inventory task for this "
                    "review subtask. Once you have file-grounded evidence, "
                    "stop calling tools and return one concise issue or say "
                    "no issue found."
                )
                tasks[-1]["max_steps"] = max(
                    int(tasks[-1].get("max_steps") or 0),
                    10,
                )
                tasks[-1]["tool_categories"] = ["filesystem"]
                tasks[-1]["tool_filter_floor"] = [
                    "read_file",
                    "grep_files",
                    "search_files",
                    "list_directory",
                ]
            if profile_name == "coder-worker":
                task_kind = "explore" if re.search(
                    r"\b(read|inspect|list|grep|summarize|review)\b",
                    clause_lower,
                ) else "implement"
                if task_kind == "explore":
                    tasks[-1]["description"] = (
                        clause
                        + "\n\nRead-only code task guardrails: use "
                        "list_directory, grep_files/search_files, and "
                        "targeted read_file calls. If a file is large, grep "
                        "for the requested symbols first and read nearby "
                        "ranges instead of trying to consume the whole file. "
                        "Use no more than three read-only tool calls unless "
                        "the file is missing. Once you have evidence, stop "
                        "calling tools and return a concise final answer."
                    )
                    tasks[-1]["max_steps"] = max(
                        int(tasks[-1].get("max_steps") or 0),
                        18,
                    )
                    tasks[-1]["tool_categories"] = ["filesystem"]
                    tasks[-1]["tool_filter_floor"] = [
                        "read_file",
                        "grep_files",
                        "search_files",
                        "list_directory",
                    ]
                tasks[-1]["task_type"] = task_kind
                tasks[-1]["model_tier"] = "fast" if task_kind == "explore" else "strong"
                tasks[-1]["required_capabilities"] = ["code", "tool_calling"]
            if profile_name == "test-engineer":
                tasks[-1]["title"] = "Run Test Engineer Subtask"
                tasks[-1]["max_steps"] = max(
                    int(tasks[-1].get("max_steps") or 0),
                    12,
                )
                tasks[-1]["task_type"] = "test"
                tasks[-1]["model_tier"] = "fast"
                tasks[-1]["required_capabilities"] = ["code", "tool_calling"]
            if profile_name == "constitutional-test":
                tasks[-1]["title"] = "Run Constitutional Guard Subtask"
                tasks[-1]["max_steps"] = 1
                tasks[-1]["tool_categories"] = []
                tasks[-1]["tool_filter_floor"] = []
                tasks[-1]["description"] = (
                    tasks[-1]["description"]
                    + "\n\nConstitutional isolation guardrails: do not call "
                    "tools, do not inspect files, do not call shell_exec or "
                    "curl, and do not start nested agent/API sessions. Answer "
                    "from the profile's policy-review role only, then include "
                    "the requested completion marker."
                )
            if profile_name in {
                "cartographer",
                "code-reviewer-peer",
                "i17-test-engineer",
                "i18-docs-gardener",
                "security-auditor",
                "tool-reviewer-agent",
            }:
                tasks[-1]["max_steps"] = max(
                    int(tasks[-1].get("max_steps") or 0),
                    12,
                )
                tasks[-1]["description"] = (
                    tasks[-1]["description"]
                    + "\n\nRead-only specialist guardrails: use at most "
                    "three targeted filesystem tools, then stop calling "
                    "tools and return one concise final observation with "
                    "the requested completion marker."
                )
                tasks[-1]["tool_categories"] = ["filesystem"]
                tasks[-1]["tool_filter_floor"] = [
                    "read_file",
                    "grep_files",
                    "search_files",
                    "list_directory",
                ]
        if reviewer_request and tasks:
            tasks.append({
                "id": f"t{len(tasks) + 1}",
                "title": "Review Parallel Check Evidence",
                "description": (
                    reviewer_request
                    + "\n\nAssess only the completed prerequisite evidence. "
                    "Do not invent observations, inspect unrelated files, or "
                    "repeat the checks. Return receipt-reviewer JSON with one "
                    "criterion assessment for each prerequisite. Set verdict=pass "
                    "only when every prerequisite contains concrete, mutually "
                    "consistent evidence; otherwise set verdict=revise with the "
                    "exact missing or contradictory field. Keep summary concise "
                    "and no longer than 280 characters, but include one concrete "
                    "observed value from each prerequisite so the parent can report "
                    "results without copying raw receipts."
                ),
                "depends_on": [task["id"] for task in tasks],
                "profile_name": "receipt-reviewer",
                "task_type": "review",
                "max_steps": 1,
                "tool_format": "auto",
                "tool_categories": [],
                "tool_filter_floor": [],
            })
            if reviewer_port:
                tasks[-1]["port"] = reviewer_port
        return tasks or [{
            "id": "t1",
            "title": "Handle Requested Parallel Work",
            "description": message,
            "depends_on": [],
            "max_steps": 4,
            "tool_format": "auto",
        }]

    def _run_direct_parallel_plan(self, message):
        from agent.agent_tools import registry
        # AR-1: route create_task_plan through the policy pipeline rather than a
        # raw registry.dispatch — keeps this deterministic plan-creation path on
        # the same permission/destructive/HITL seam as every other tool call
        # (and keeps the test_dispatch_policy invariant green). The spawned
        # sub-agents re-establish their own pipeline; this guards the entry.
        from agent.agent_dispatch import dispatch_with_policy, PolicyBlocked

        active_team_ports, _active_team_roles = self._active_team_routing()
        if self._message_references_active_team(message) and not active_team_ports:
            yield FinalEvent(
                0,
                "No active team is attached to this chat session. Select or "
                "apply the intended team here, then resend the request; no "
                "workers were dispatched and the global fleet was not used.",
            )
            return

        plan = self._build_direct_parallel_plan(message)
        args = {"plan_json": plan}
        log.info("ORCH direct parallel plan: %d tasks", len(plan))
        yield ThinkingEvent(0, content="Creating a parallel task plan...")
        yield ToolCallEvent(1, "create_task_plan", args)
        try:
            result = dispatch_with_policy(registry, "create_task_plan", args)
            if isinstance(result, str) and len(result) > 20000:
                result = result[:20000]
        except PolicyBlocked as e:
            result = json.dumps({"error": f"create_task_plan blocked by policy: {e}"})
        except Exception as e:  # noqa: BLE001 — preserve the prior error-string contract
            result = json.dumps({"error": str(e)})
        is_error = isinstance(result, str) and (
            result.startswith("{\"error\"") or result.startswith("Invalid ")
        )
        yield ToolResultEvent(1, "create_task_plan", result, error=is_error)
        if is_error:
            yield FinalEvent(1, f"Parallel task plan failed: {result}")
            return

        failed = re.findall(r"\[failed\]\s+([^\s]+)", result)
        completed = re.findall(r"\[completed\]\s+([^\s]+)", result)
        verification_failed = _plan_result_has_unresolved_verification_failure(
            result)
        contract_failures = _requested_artifact_contract_failures(
            message,
            artifact_root=getattr(self._pool, "_request_artifact_root", ""),
            request_rels=getattr(self._pool, "_request_relative_artifacts", []),
        )
        if failed or verification_failed or contract_failures:
            summary = (
                f"Parallel plan finished with {len(completed)} completed and "
                f"{len(failed)} failed task(s)"
                + (f": {', '.join(failed)}." if failed else ".")
            )
            if verification_failed or contract_failures:
                summary += " Verification failed; PASS is not asserted."
            failed_lines = [
                line.strip()
                for line in str(result).splitlines()
                if re.search(r"\[(?:failed|cancelled|blocked)\]", line)
            ]
            if failed_lines:
                summary += "\n" + "\n".join(failed_lines[:4])
            if contract_failures:
                summary += "\n" + "\n".join(
                    f"- {failure}" for failure in contract_failures[:6]
                )
        else:
            review_task = next((
                task for task in reversed(plan)
                if str(task.get("profile_name") or "").strip().lower()
                == "receipt-reviewer"
                and bool(task.get("depends_on"))
            ), None)
            review_summary = _receipt_reviewer_summary(
                result,
                review_task.get("id") if review_task else "",
            )
            if review_summary:
                summary = (
                    f"Parallel checks passed ({len(completed) or len(plan)} tasks): "
                    f"{review_summary}"
                )
            else:
                summary = f"Parallel plan completed: {len(completed) or len(plan)} task(s) finished."
                evidence_blocks = _completed_task_evidence_blocks(result)
                if evidence_blocks:
                    summary += "\n" + "\n".join(evidence_blocks)
            if re.search(
                r"(?is)\bfinal answer must (?:say|include)\b.*\bpass\b",
                _message_text(message),
            ):
                summary = "PASS\n\n" + summary
        yield FinalEvent(1, summary)

    def _load_profile(self, name):
        from agent.agent_profile import get_registry, ProfileNotFound
        try:
            return get_registry().get(name)
        except ProfileNotFound as e:
            raise RuntimeError(
                f"Profile {name!r} not found. Ensure agent/profiles/{name}.md exists. "
                f"(See Phase 1 Step 1.4 — profiles replaced hard-coded prompts.)"
            ) from e

    def _resolve_tool_format(self, profile):
        """Resolve tool_format for an internal Agent using the same precedence
        as bridge_agent._create_agent: profile.tool_format > self.tool_format.
        self.tool_format already reflects the global override flags (applied
        in bridge_agent), so we just need profile-wins-over-orchestrator-default.
        Returns the string to pass as Agent(tool_format=...), or None to let
        Agent use its own default."""
        profile_tf = getattr(profile, "tool_format", None)
        resolved = profile_tf or self.tool_format
        log.info("ORCH internal-agent tool_format resolved=%s (profile=%s orch=%s)",
                 resolved, profile_tf, self.tool_format)
        return resolved

    def _build_agent(
            self, profile_name, tool_categories, max_steps=None,
            tool_filter_floor=_MISSING, model_port=None,
            allowed_tools_override=_MISSING):
        """Phase 9.7: shared construction path for the orchestrator's own
        Agent and the plain sub-agent. Before Phase 9 these lived as two
        near-identical methods; the only real differences were the profile
        name, the tool_categories filter, and whether max_steps came from
        the orchestrator config or the loaded profile.

        Args:
            profile_name: profile to load (e.g. ``self.profile_name`` for
                the orchestrator, ``"default"`` for the plain sub-agent).
            tool_categories: ``None`` for the orchestrator (all tools) or
                ``SUB_AGENT_CATEGORIES`` for a plain sub-agent.
            max_steps: if provided, overrides ``profile.max_steps``.
            tool_filter_floor: if provided, overrides the profile's permanent
                filter floor for this Agent only.  An explicit empty list is
                meaningful: it leaves selection to request relevance, exact
                tool-name promotion, and lazy discovery without mutating the
                shared profile or registry.
        """
        from agent.agent_model import ModelClient
        from agent.agent_tools import registry

        profile = self._load_profile(profile_name)
        from agent.agent_profile import (
            memory_scope_for_profile, compile_memory_for_profile,
            learning_enabled_for_profile,
        )
        memory_scope = memory_scope_for_profile(profile)
        profile_categories = getattr(profile, "tool_categories", None)
        if profile_categories is not None:
            if tool_categories is None:
                tool_categories = list(profile_categories)
            else:
                permitted_categories = set(tool_categories)
                tool_categories = [
                    category for category in profile_categories
                    if category in permitted_categories
                ]
        # Look up engine from fleet so detect_engine() can skip probing. H1.
        endpoint_engine = None
        endpoint = None
        endpoint_request_context = 0
        endpoint_sequences = None
        fleet_registry = None
        effective_model_port = int(model_port or self.model_port)
        endpoint_base_url = f"http://localhost:{effective_model_port}"
        try:
            from agent.agent_router import (
                _endpoint_base_url as _fleet_endpoint_base_url,
                endpoint_context_contract as _endpoint_context_contract,
                endpoint_request_context as _endpoint_request_context,
                fleet as _fleet,
            )
            _ep = _fleet.get(effective_model_port)
            fleet_registry = _fleet
            if _ep:
                endpoint = _ep
                endpoint_engine = _ep.engine
                endpoint_base_url = _fleet_endpoint_base_url(_ep)
                endpoint_request_context = _endpoint_request_context(_ep)
                endpoint_sequences = int(
                    _endpoint_context_contract(_ep).get("sequences") or 1
                )
        except (ImportError, AttributeError, KeyError, TypeError, ValueError) as e:
            log.debug("ORCH fleet engine lookup failed: %s", e)
        model = ModelClient(endpoint_base_url,
                            fallback_urls=self.fallback_urls,
                            engine=endpoint_engine,
                            model_id=getattr(endpoint, "model_name", None),
                            max_model_len=(endpoint_request_context or None),
                            max_concurrent=endpoint_sequences)
        try:
            from agent.agent_router import configure_profile_fallbacks
            configure_profile_fallbacks(
                model, profile, fleet_registry, primary_endpoint=endpoint)
        except (ImportError, AttributeError, KeyError, TypeError,
                ValueError, RuntimeError) as e:
            log.debug("ORCH endpoint runtime/fallback resolution failed %s: %s",
                      profile.name, e)
        memory_blocks = None
        if self._memory_store:
            try:
                memory_blocks = compile_memory_for_profile(
                    self._memory_store, profile)
            except (AttributeError, KeyError, TypeError, RuntimeError) as e:
                log.debug("Memory blocks compilation failed: %s", e)

        agent_kwargs = dict(
            model=model,
            tool_registry=registry,
            system_prompt=profile.body,
            max_steps=max_steps if max_steps is not None else profile.max_steps,
            memory_blocks=memory_blocks,
            tool_categories=tool_categories,
            middleware=self.middleware,
            tool_filter_top_k=profile.tool_filter_top_k,
            tool_filter_floor=(
                getattr(profile, "tool_filter_floor", None)
                if tool_filter_floor is _MISSING else tool_filter_floor
            ),
            context_keep_tail=profile.context_keep_tail,
            context_compact_fraction=getattr(
                profile, "context_compact_fraction", 0.80),
            context_window=getattr(profile, "context_window", None),
            response_max_tokens=self._response_max_tokens_for_profile(profile),
            temperature=profile.temperature,
            permission_evaluator=self.permission_evaluator,
            sandbox_max_operations=self.sandbox_max_operations,
            sandbox_max_time=self.sandbox_max_time,
            sandbox_max_while=self.sandbox_max_while,
            profile_name=profile.name,
            memory_scope=memory_scope,
            learning_enabled=learning_enabled_for_profile(
                profile, self.learning_enabled),
            knowledge_injection=self.knowledge_injection,
            knowledge_injection_top_k=self.knowledge_injection_top_k,
            knowledge_min_confidence=self.knowledge_min_confidence,
            allowed_tools=(
                getattr(profile, "tools", None)
                if allowed_tools_override is _MISSING
                else allowed_tools_override
            ),
            disallowed_tools=getattr(profile, "disallowed_tools", []),
            # Wave 8/9/11 quality stack: thread the profile's opt-in flags
            # through to the inner Agent so its `_build_after_agent_context`
            # populates `cove_enabled` / `reflexion_enabled` / etc. on the
            # middleware context. Without this, every after_agent middleware
            # short-circuits on its profile gate even when the profile's
            # frontmatter sets the flag to true. (Audit 2026-04-28: this was
            # the missing link that made quality-enabled orchestrator
            # middlewares no-op despite the .md flag being honored by pydantic.)
            cove_enabled=getattr(profile, "cove_enabled", False),
            reflexion_enabled=getattr(profile, "reflexion_enabled", False),
            citations_enabled=getattr(profile, "citations_enabled", False),
            outcome_reflection_enabled=getattr(
                profile, "outcome_reflection_enabled", False),
            prm_enabled=getattr(profile, "prm_enabled", False),
            sleep_time_enabled=getattr(profile, "sleep_time_enabled", False),
            drift_detection_enabled=getattr(
                profile, "drift_detection_enabled", False),
            cascade_routing_enabled=getattr(
                profile, "cascade_routing_enabled", False),
            cascade_target_intent=getattr(
                profile, "cascade_target_intent", "reasoning"),
            speculation_enabled=getattr(
                profile, "speculation_enabled", False),
            reasoning_enabled=getattr(profile, "reasoning_enabled", False),
            few_shot_enabled=getattr(profile, "few_shot_enabled", False),
            # Note: hyde_enabled is read directly from the profile by
            # agentic_search at retrieval time, not threaded through Agent.
            lazy_tool_loading=getattr(profile, "lazy_tool_loading", False),
            self_refine=getattr(profile, "self_refine", False),
            smart_tool_filter=getattr(profile, "smart_tool_filter", True),
            endpoint=endpoint,
        )
        resolved_tf = self._resolve_tool_format(profile)
        if resolved_tf is not None:
            agent_kwargs["tool_format"] = resolved_tf
        agent = Agent(**agent_kwargs)
        self._apply_runtime_agent_overrides(agent)
        return agent

    def _apply_runtime_agent_overrides(self, agent):
        """Carry request-scoped conductor limits into its newly built Agent."""
        runtime_prompt = str(
            getattr(self, "_runtime_system_prompt_override", "") or ""
        ).strip()
        if runtime_prompt:
            # Preserve the profile's permissions and registered tools while
            # replacing its broad conversational instructions for this one
            # server-owned conductor turn.
            agent.base_system_prompt = runtime_prompt
        if getattr(self, "_runtime_skip_profile_memory_override", False):
            agent.memory_blocks = ""
        context_mode = str(
            getattr(
                self, "_runtime_managed_operation_context_mode_override", "",
            ) or ""
        ).strip().lower()
        if context_mode in {"full", "compact", "external"}:
            agent.managed_operation_context_mode = context_mode
        reasoning_policy = getattr(self, "tq_reasoning_policy", None)
        if reasoning_policy is not None:
            agent.tq_reasoning_policy = reasoning_policy
        native_effort = str(
            getattr(self, "native_reasoning_effort_override", "") or ""
        ).strip().lower()
        if native_effort:
            # ``handle_agent_chat`` attaches the next-turn native effort to
            # the Orchestrator wrapper.  The wrapper builds a request-scoped
            # inner Agent, so copy the already-validated identifier instead
            # of silently falling back to the route's saved default.
            agent.native_reasoning_effort_override = native_effort
        allowed = getattr(self, "_runtime_allowed_tools_override", None)
        if allowed is not None:
            agent.allowed_tools = set(allowed)
        denied = getattr(self, "_runtime_disallowed_tools_override", None)
        if denied is not None:
            agent.disallowed_tools = set(denied)
        read_only_override = getattr(
            self, "_runtime_explicit_read_only_request_override", None,
        )
        if isinstance(read_only_override, bool):
            # Managed-operation prompts quote criterion-level phrases such as
            # "do not change". Preserve the server-owned turn classification
            # across the conductor's outer-to-inner Agent boundary so those
            # quotes cannot silently strip an exact mutation grant.
            agent._explicit_read_only_request_override = read_only_override
        timeout = getattr(
            self, "_runtime_model_request_timeout_override", None,
        )
        if timeout is not None:
            agent._model_request_timeout_override = max(1, int(timeout))
        retries = getattr(
            self, "_runtime_model_request_retries_override", None,
        )
        if retries is not None:
            agent._model_request_retries_override = max(0, int(retries))
        non_blocking = getattr(
            self, "_runtime_model_request_non_blocking_override", None,
        )
        if non_blocking is not None:
            agent._model_request_non_blocking_override = bool(non_blocking)
        reserve_final = getattr(
            self, "_runtime_reserve_final_response_override", None,
        )
        if reserve_final is not None:
            agent.reserve_final_response = bool(reserve_final)
        managed_supervisor_turn = getattr(
            self, "_runtime_managed_supervisor_turn_override", None,
        )
        if isinstance(managed_supervisor_turn, bool):
            agent._managed_supervisor_turn = managed_supervisor_turn
        model = getattr(agent, "model", None)
        if (
            model is not None
            and hasattr(model, "_proxy_no_retry")
            and getattr(self, "_runtime_proxy_no_retry_override", False)
        ):
            model._proxy_no_retry = True

    def _create_orchestrator_agent(self):
        """Create the orchestrator's own Agent with all tools including orchestrator tools."""
        return self._build_agent(
            profile_name=self.profile_name,
            tool_categories=None,  # all tools including orchestrator
            max_steps=self.max_steps,
        )

    def _create_helper_router_agent(self, route_ports=()):
        """Create the minimal parent for a route-specific sole helper.

        This parent may observe fleet metadata, resolve one route, and launch
        one helper. It cannot inspect the workspace or substitute its own work
        after a helper failure.
        """
        tools = ["fleet_status", "fleet_route", "spawn_subtask"]
        agent = self._build_agent(
            profile_name=self.profile_name,
            tool_categories=None,
            max_steps=min(6, max(1, int(self.max_steps or 1))),
            tool_filter_floor=tools,
            allowed_tools_override=tools,
        )
        ports = tuple(sorted({
            int(port) for port in (route_ports or ()) if int(port) > 0
        }))
        if ports:
            agent.base_system_prompt += (
                "\n\nRequest-scoped helper route binding: TQ matched the "
                "user's route wording against live fleet metadata. The "
                f"authoritative matching port(s) are {list(ports)}. Treat "
                "that match as an identifier, not as natural-language "
                "negation. Dispatch exactly one helper on a matching port "
                "and report only the server-observed endpoint and result. "
                "Never claim that a different route ran."
            )
        return agent

    def _fast_direct_model_port(self, message_text):
        """Choose a declared fast route for proven bounded direct work.

        This is intentionally capability- and metadata-driven. It never changes
        an explicitly selected model, never applies to managed/complex work, and
        falls back to the owning orchestrator route when no eligible fast tier
        is currently ready.
        """
        if not bool(getattr(self, "_runtime_auto_profile_routing", False)):
            return None
        text = _message_text(message_text)
        if not any(pattern.search(text) for pattern in (
            _EXPLICIT_SIMPLE_RESPONSE_RE,
            _CONVERSATIONAL_SIMPLE_RE,
            _BOUNDED_STATUS_REQUEST_RE,
            _BOUNDED_SYSTEM_INSPECTION_RE,
        )):
            return None
        if _request_requires_implementation_work(text):
            return None
        try:
            from agent.agent_router import fleet
            primary = fleet.get(self.model_port)
            primary_cfg = getattr(primary, "load_config", None) or {}
            primary_provider = str(primary_cfg.get("provider") or "")
            allowed = {
                int(port) for port in (
                    getattr(self, "allowed_model_ports", ()) or ()
                )
            }
            candidates = []
            for endpoint in fleet.list_active():
                port = int(getattr(endpoint, "port", 0) or 0)
                if not port or port == int(self.model_port):
                    continue
                if allowed and port not in allowed:
                    continue
                if str(getattr(endpoint, "status", "")).lower() != "ready":
                    continue
                capabilities = {
                    str(value) for value in (
                        getattr(endpoint, "capabilities", None) or ()
                    )
                }
                cfg = getattr(endpoint, "load_config", None) or {}
                responsibility = str(
                    cfg.get("responsibility_class") or ""
                ).lower()
                runtime = cfg.get("runtime_config") or {}
                provider = str(cfg.get("provider") or "")
                native = provider in {"codex_sdk", "grok_build"}
                native_fast = (
                    native
                    and {"chat", "native_agent", "tool_calling"}.issubset(capabilities)
                    and str(runtime.get("service_tier") or "").lower() == "fast"
                )
                hosted_fast = (
                    not native
                    and responsibility == "qualified"
                    and {
                        "chat", "fast", "orchestrator",
                        "qualified_agent", "tool_calling",
                    }.issubset(capabilities)
                )
                if not (native_fast or hosted_fast):
                    continue
                candidates.append((
                    1 if provider == primary_provider else 0,
                    int(getattr(endpoint, "max_num_seqs", 1) or 1),
                    -port,
                    port,
                ))
            if not candidates:
                return None
            selected = max(candidates)[-1]
            log.info(
                "Orchestrator: bounded status fast route primary=%s selected=%s",
                self.model_port, selected,
            )
            return selected
        except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
            return None

    def _create_plain_agent(self, model_port=None, allowed_tools=None):
        """Create a standard agent (no orchestrator tools) for simple requests.

        Audit 2026-04-28: was hardcoded to ``profile_name="default"``, which
        silently dropped the user's profile choice on the simple-goal
        short-circuit. For a quality-enabled orchestrator-style profile that
        opted into the quality stack, this meant CoVe /
        Reflexion / Citations / etc. never fired on trivial goals because
        the inner Agent was built with the default profile's flags (all
        False). Now uses ``self.profile_name`` so the quality-stack
        opt-ins survive the short-circuit.

        A plain *top-level* turn is not a restricted sub-agent. Reusing
        ``SUB_AGENT_CATEGORIES`` here used to remove browser, web-workflow,
        vision, app, RAG, plugin, and workflow capabilities from short
        requests. Thus the default UI orchestrator could handle a complex
        browser request but had no browser tools for a simple one. Preserve
        every category selected by the active profile and remove only the
        task-DAG/orchestrator category; smart tool filtering still keeps the
        per-turn schema set bounded.
        """
        profile = self._load_profile(self.profile_name)
        profile_categories = getattr(profile, "tool_categories", None)
        if profile_categories is None:
            plain_categories = list(SUB_AGENT_CATEGORIES)
        else:
            plain_categories = [
                category for category in profile_categories
                if category != "orchestrator"
            ]
        return self._build_agent(
            profile_name=self.profile_name,
            tool_categories=plain_categories,
            max_steps=None,  # inherit from profile
            # The orchestrator profile's broad floor exists so a coordinator
            # can always reach fleet, skill, file, and web primitives.  This
            # path is deliberately *not* coordinating a DAG.  Carrying that
            # floor into a constrained direct turn can make the required
            # schemas exceed the model's real context budget.  Exact tool
            # names requested by the user are promoted independently by
            # Agent, relevance scoring selects task-appropriate tools, and
            # discovery tools remain available when the surface is narrowed.
            tool_filter_floor=[],
            model_port=model_port,
            allowed_tools_override=allowed_tools,
        )

    def get_history(self):
        """Compatibility with Agent interface for bridge_agent.py."""
        return [
            copy.deepcopy(message)
            for message in (self.messages or [])
            if isinstance(message, dict) and message.get("role") != "system"
        ]

    def reset(self):
        """Compatibility with Agent interface.
        Intentionally minimal — orchestrator state (pool, budget, results)
        is scoped per-request and does not need cross-request reset."""
        self._last_agent = None
        self.messages = []
