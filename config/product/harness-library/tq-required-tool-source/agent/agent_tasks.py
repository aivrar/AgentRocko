"""Layer 8: Task DAG — dependency-aware task queue with cascade failure and round-based execution."""
import ast
import collections
import contextlib
import hashlib
import html
import json
import logging
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time

from shared.agent_timeouts import MAX_HELPER_TURN_SECONDS

log = logging.getLogger("bridge.agent_tasks")


_LOCAL_STATIC_REF_RE = re.compile(
    r"""(?is)\b(?:src|href|poster)\s*=\s*["']([^"']+)["']"""
)
_LOCAL_SRCSET_REF_RE = re.compile(
    r"""(?is)\bsrcset\s*=\s*["']([^"']+)["']"""
)
_LOCAL_CSS_URL_RE = re.compile(
    r"""(?is)\burl\(\s*["']?([^"')]+)["']?\s*\)"""
)
_HTML_COMMENT_RE = re.compile(r"(?is)<!--.*?-->")
_LOCAL_STATIC_ASSET_EXT_PATTERN = (
    r"html|css|js|mjs|json|png|jpe?g|gif|svg|webp|avif|ico|"
    r"bmp|mp4|webm|mp3|wav|ogg|woff2?|ttf|otf|wasm"
)
_LOCAL_STATIC_ASSET_EXT_RE = re.compile(
    rf"(?i)\.(?:{_LOCAL_STATIC_ASSET_EXT_PATTERN})(?:[?#].*)?$"
)
_BLOCKED_ROOT_INDEX_LOCAL_REFS = {
    "pages/index.html",
    "styles/index.html",
    "scripts/index.html",
    "data/index.html",
}
_BLOCKED_LOCAL_RUNTIME_LOADERS = (
    ("fetch()", re.compile(r"\bfetch\s*\(")),
    ("XMLHttpRequest", re.compile(r"\bXMLHttpRequest\b")),
    ("dynamic import()", re.compile(r"\bimport\s*\(")),
    ("serviceWorker", re.compile(r"\bserviceWorker\b")),
)
_BLOCKED_STATIC_JS_CONSOLE_ERROR_RE = re.compile(r"\bconsole\.error\s*\(")
_GENERATED_REVIEW_QUALITY_FLAGS = (
    # Generated/read-only verification is request evidence, not durable
    # experience.  Keeping learning off prevents build, test, and debug probes
    # from becoming future recall material merely because they returned PASS.
    "learning_enabled",
    "cove_enabled",
    "reflexion_enabled",
    "citations_enabled",
    "outcome_reflection_enabled",
    "prm_enabled",
    "sleep_time_enabled",
    "drift_detection_enabled",
    "cascade_routing_enabled",
    "speculation_enabled",
    "reasoning_enabled",
    "few_shot_enabled",
    "self_refine",
)


_SUBAGENT_FAILURE_PATTERNS = (
    re.compile(r"(?im)^\s*(blocker|blocked|failed|failure|error)\s*:"),
    re.compile(r"(?im)^\s*tool\s+error\s*:"),
    re.compile(r"(?i)\bblocked by policy\b"),
    re.compile(r"(?i)\boutside the allowed directories\b"),
    re.compile(r"(?i)\boutside this task's expected artifact paths\b"),
    re.compile(r"(?i)\boutside this request's allowed artifact paths\b"),
    re.compile(r"(?i)\bmissing required\b"),
    re.compile(r"(?i)\bfile not found\b"),
    re.compile(r"(?i)\bdirectory not found\b"),
    re.compile(r"(?i)\bpermission denied\b"),
    re.compile(r"(?i)\bmaximum number of steps\b"),
    re.compile(r"(?i)\b(?:reached|hit|exceeded|exhausted)\b.{0,40}\bmax[_ -]?steps?\b"),
    re.compile(r"(?i)\bstep budget\b"),
    re.compile(
        r"(?im)^\s*(?:i\s+)?(?:cannot|can't|am\s+unable\s+to)\b.{0,240}$"
    ),
    re.compile(
        r"(?i)\bno\b.{0,80}\btools?\b.{0,40}"
        r"\b(?:available|exposed|provided|accessible)\b"
    ),
    re.compile(
        r"(?i)\bi\s+don['’]?t\s+have\b.*\b("
        r"explicit\s+file\s+ownership|coding\s+assignment|ownership)\b"
    ),
)
_MODEL_TRANSPORT_FAILURE_RE = re.compile(
    r"(?i)\b("
    r"remote end closed connection without response|"
    r"no connection could be made|"
    r"connection refused|"
    r"connection reset|"
    r"connection aborted|"
    r"endpoint disappeared|"
    r"model endpoint disappeared|"
    r"model call failed"
    r")\b"
)
_READONLY_FILE_SUMMARY_SUCCESS_RE = re.compile(
    r"(?is)^\s*(?:here\s+are|summary|key\s+facts|facts\s+from|the\s+file)\b"
)

_REVIEW_BLOCKER_PATTERNS = (
    re.compile(r"(?i)[\"']severity[\"']\s*:\s*[\"'](critical|major|error|fail)[\"']"),
    re.compile(r"(?im)^[^\S\r\n]*#{1,6}[^\S\r\n]*(critical|major)\b"),
    re.compile(r"(?im)^[^\S\r\n]*\*{0,2}(critical|major)\b"),
)
_REVIEW_NON_BLOCKING_LINE_RE = re.compile(
    r"(?i)(?:"
    r"\b(no|none|zero|without)\b.*\b(critical|major|blocking|blockers?|errors?|failures?)\b"
    r"|"
    r"\b(critical|major|blocking|blockers?|errors?|failures?)\b.*\b(none|zero|no)\b"
    r")"
)
_REVIEW_EMPTY_SECTION_LINE_RE = re.compile(
    r"(?i)^\s*(?:[-*]\s*)?(?:"
    r"none\b|n/?a\b|pass\b|clean\b|"
    r"no\s+(?:critical|major|blocking|blockers?|issues?|findings?|errors?|failures?)"
    r"(?:\s+(?:found|present|reported))?|"
    r"zero\s+(?:critical|major|blocking|blockers?|issues?|findings?|errors?|failures?)"
    r")"
)
_REVIEW_SECTION_HEADING_RE = re.compile(
    r"(?i)^\s*(?:#{1,6}\s*)?\*{0,2}"
    r"(?:critical|major|minor|nitpick|info|warning|warnings|summary|pass)"
    r"(?:\s+findings?)?\*{0,2}\s*:?\s*$"
)
_REVIEW_FAIL_LINE_RE = re.compile(
    r"(?im)^[^\S\r\n]*(?:[-*]\s*)?(?:"
    r"\|[^\n]*\b\*{0,2}fail(?:ed|ure)?\*{0,2}\b[^\n]*|"
    r"\*{0,2}fail(?:ed|ure)?\*{0,2}\b[^\n]*|"
    r"[^\n]*\b(?:file\s+is\s+missing|missing\s+from\s+the\s+directory)\b[^\n]*"
    r")"
)
_STEP_BUDGET_LINE_RE = re.compile(
    r"(?i)\b("
    r"maximum\s+number\s+of\s+steps|"
    r"(?:reached|hit|exceeded|exhausted)\b.{0,40}max[_ -]?steps?|"
    r"step\s+budget"
    r")\b"
)

_ARTIFACT_EXTS = (
    "html", "css", "js", "mjs", "cjs", "ts", "tsx", "jsx", "json", "py",
    "md", "txt", "csv", "yml", "yaml", "toml", "xml", "svg", "wasm",
)
_ARTIFACT_EXT_PATTERN = "|".join(_ARTIFACT_EXTS)
_ABSOLUTE_PATH_ROOT_PATTERN = (
    r"(?:(?:(?:/opt/app|/tmp|/home)|/mnt/[A-Za-z])/|[A-Za-z]:[\\/])"
)

_ABSOLUTE_ARTIFACT_RE = re.compile(
    r"(?<![\w.-])"
    rf"({_ABSOLUTE_PATH_ROOT_PATTERN}[^\s'\"`<>{{}}\[\](),;:]+"
    rf"\.(?:{_ARTIFACT_EXT_PATTERN}))"
    r"(?=$|[\s'\"`<>{}\[\](),;:]|\.(?=$|\s))"
)
_ABSOLUTE_APP_PATH_RE = re.compile(
    r"(?<![\w.-])"
    rf"({_ABSOLUTE_PATH_ROOT_PATTERN}[^\s'\"`<>{{}}\[\](),;:]+)"
)
_RELATIVE_ARTIFACT_RE = re.compile(
    rf"(?<![/\w.-])((?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.({_ARTIFACT_EXT_PATTERN}))"
    r"(?![/\w-]|\.(?=[A-Za-z0-9_]))",
    re.IGNORECASE,
)
_RESOLVED_ARTIFACT_PATH_RE = re.compile(
    r"(?i)\bResolved\s+(?:root\s+)?artifact\s+path:\s*"
    rf"({_ABSOLUTE_PATH_ROOT_PATTERN}[^\s'\"`<>{{}}\[\](),;:]+"
    rf"\.(?:{_ARTIFACT_EXT_PATTERN}))"
    r"(?=$|[\s'\"`<>{}\[\](),;:]|\.(?=$|\s))"
)
_NEGATED_ARTIFACT_PREFIX_RE = re.compile(
    r"\b(do\s+not|don't|never|avoid|forbid)\b",
    re.IGNORECASE,
)


def _task_is_review(task):
    if not task:
        return False
    cfg = getattr(task, "agent_config", None) or {}
    task_type = str(cfg.get("task_type", "") or "").strip().lower()
    if task_type in {"evidence", "observation", "receipt"}:
        return False
    if task_type in {
        "test",
        "tests",
        "testing",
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
    if cfg.get("expected_write_paths") or cfg.get("allowed_write_paths"):
        return False
    fields = [
        getattr(task, "title", ""),
        getattr(task, "description", ""),
        cfg.get("profile_name", ""),
        task_type,
    ]
    text = " ".join(str(v) for v in fields if v)
    if _text_requests_test_execution(text):
        return False
    return bool(re.search(r"(?i)\b(review|reviewer|verify|verification|audit)\b", text))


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


def _task_is_test(task):
    if not task:
        return False
    cfg = getattr(task, "agent_config", None) or {}
    task_type = str(cfg.get("task_type", "") or "").strip().lower()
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
    if cfg.get("expected_write_paths") or cfg.get("allowed_write_paths"):
        return False
    fields = [
        getattr(task, "title", ""),
        getattr(task, "description", ""),
        cfg.get("profile_name", ""),
    ]
    text = " ".join(str(v) for v in fields if v)
    if _text_requests_test_execution(text):
        return True
    description = str(getattr(task, "description", "") or "")
    return bool(
        re.search(r"(?im)^\s*(run|execute)\s+(?:the\s+)?(?:tests?|pytest|unit\s+tests?)\b", description)
        or (
            re.search(r"(?i)\brun these commands exactly\b", description)
            and re.search(r"(?i)\b(pytest|unittest|python\s+(?:-m\s+)?(?:test_|.*test.*\.py))\b", description)
        )
    )


def _task_is_readonly_file_inspection(task):
    if not task:
        return False
    cfg = getattr(task, "agent_config", None) or {}
    fields = [
        getattr(task, "title", ""),
        getattr(task, "description", ""),
        cfg.get("task_type", ""),
        " ".join(str(v) for v in (cfg.get("tool_categories") or [])),
    ]
    text = " ".join(str(v) for v in fields if v).lower()
    if _text_requests_test_execution(text):
        return False
    return (
        bool(re.search(r"\b(?:use|using|with)\s+`?read_file`?\b", text))
        or (
            "read_file" in text
            and re.search(
                r"\b(inspect|read|summari[sz]e|review|report|verify)\b",
                text,
            )
        )
    )


_TEST_EXECUTION_TOOLS = {
    "shell_exec",
    "Bash",
    "sandbox_run",
    "worktree_shell",
    "pytest_run",
    "direct_verify",
}


def _test_task_execution_failure_reason(result, task):
    if not _task_is_test(task):
        return ""
    # A planner may label a bounded read/verify request as ``test`` even when
    # the requested evidence is the file content itself.  Do not manufacture
    # a shell-execution requirement for that explicitly read-only contract.
    if _task_is_readonly_file_inspection(task):
        return ""
    answer = str(getattr(result, "answer", "") or "")
    if re.search(r"(?i)\btool\s+blocked\b|AGENT TOOL BLOCKED", answer):
        return (
            "test task had its execution tool blocked; "
            "a test task must run the requested command before passing"
        )
    tool_names = [
        str(name or "")
        for name in (getattr(result, "tool_names", None) or [])
    ]
    if any(name in _TEST_EXECUTION_TOOLS for name in tool_names):
        return ""
    return (
        "test task did not execute a command/test tool; "
        "a test task must run tests, not only report that they passed"
    )


def _review_should_use_filesystem_only(task, enriched_description=""):
    """Generated artifact reviews should not be invited to use shell tools."""
    if not _task_is_review(task):
        return False
    cfg = getattr(task, "agent_config", None) or {}
    fields = [
        getattr(task, "title", ""),
        getattr(task, "description", ""),
        cfg.get("output_path", ""),
        enriched_description,
    ]
    text = " ".join(str(v) for v in fields if v)
    if _task_is_test(task) or re.search(
        r"(?i)\b(pytest|py_compile|python\s+-m|unit\s+tests?)\b",
        text,
    ):
        return False
    if not re.search(
        r"(?i)\b("
        r"generated|artifact|expected\s+files?|static\s+site|website|"
        r"file://|directly\s+from\s+disk|index\.html|styles/|scripts/|"
        r"pages/|data/metrics\.json|particle-canvas|canvas"
        r")\b",
        text,
    ):
        return False
    return bool(
        "/opt/app/codex/" in text
        or _ABSOLUTE_ARTIFACT_RE.search(text)
        or _RELATIVE_ARTIFACT_RE.search(text)
    )


_REVIEW_EXPECTED_FILE_COUNT_RE = re.compile(
    r"(?i)\b(?:exactly|all|the)?\s*(\d{1,4})\s+expected\s+files?\b"
)


def _review_expected_artifact_count(text):
    text = str(text or "")
    counts = []
    for match in _REVIEW_EXPECTED_FILE_COUNT_RE.finditer(text):
        try:
            counts.append(int(match.group(1)))
        except (TypeError, ValueError):
            continue
    if counts:
        return max(counts)

    artifacts = set()
    for match in _ABSOLUTE_ARTIFACT_RE.finditer(text):
        artifacts.add(match.group(1).replace("\\", "/").lower())
    for match in _RELATIVE_ARTIFACT_RE.finditer(text):
        artifacts.add(match.group(1).replace("\\", "/").lower())
    return len(artifacts)


def _review_default_max_steps(task, enriched_description, filesystem_only):
    if not filesystem_only:
        return 12
    fields = [
        getattr(task, "title", ""),
        getattr(task, "description", ""),
        enriched_description,
    ]
    text = " ".join(str(v) for v in fields if v)
    expected_count = _review_expected_artifact_count(text)
    if expected_count <= 0:
        return 24
    return max(24, min(64, 18 + expected_count * 4))


def _env_int(name, default, minimum=1):
    try:
        return max(minimum, int(str(os.environ.get(name, default)).strip()))
    except (TypeError, ValueError):
        return max(minimum, int(default))


def _env_float(name, default, minimum=0.0, maximum=None):
    try:
        value = float(str(os.environ.get(name, default)).strip())
    except (TypeError, ValueError):
        value = float(default)
    value = max(float(minimum), value)
    if maximum is not None:
        value = min(float(maximum), value)
    return value


def _env_bool(name, default=True):
    raw = os.environ.get(name)
    if raw is None:
        return bool(default)
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _max_no_progress_rounds():
    """GO-3: consecutive no-progress rounds tolerated before the TaskExecutor
    declares the plan stuck and cancels the remainder. Default 3; env-override
    via TQ_TASK_DAG_MAX_NO_PROGRESS_ROUNDS."""
    try:
        return max(1, int(os.environ.get("TQ_TASK_DAG_MAX_NO_PROGRESS_ROUNDS", "3")))
    except (TypeError, ValueError):
        return 3


def _iter_json_dicts(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _iter_json_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_json_dicts(child)


def _review_structured_failure_reason(text):
    stripped = str(text or "").strip()
    if not stripped:
        return None
    candidates = [stripped]
    fenced = re.search(r"(?is)```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", stripped)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())
    for candidate in candidates:
        if not candidate.startswith(("{", "[")):
            continue
        try:
            payload = json.loads(candidate)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        # CO-3: a closed-schema review verdict ({"verdict": "FAIL", ...}) is a
        # hard blocker even when no per-finding severity is present. Only
        # FAIL-ish values trip it — an explicit PASS falls through to the
        # severity scan (and then to "no blocker").
        for item in _iter_json_dicts(payload):
            for key in ("verdict", "status", "result", "decision", "outcome"):
                val = str(item.get(key, "")).strip().lower()
                if val in {"fail", "failed", "failure", "blocked",
                           "reject", "rejected", "block", "revise",
                           "revision_required", "needs_revision"}:
                    reason = str(item.get("reason") or item.get("summary")
                                 or item.get("message") or "").strip()
                    return reason[:240] if reason else f"review verdict: {val}"
        for item in _iter_json_dicts(payload):
            severity = str(item.get("severity", "")).strip().lower()
            if severity in {"critical", "major", "error", "fail", "failure"}:
                summary = str(item.get("summary") or item.get("message") or "").strip()
                if summary:
                    return summary[:240]
                return f"review task reported {severity} finding"
        return ""
    return None


def _review_text_failure_reason(text):
    for match in _REVIEW_FAIL_LINE_RE.finditer(text):
        line = text[match.start():].splitlines()[0].strip()
        if _REVIEW_NON_BLOCKING_LINE_RE.search(line):
            continue
        if re.search(r"(?i)\bpass\s+or\s+fail\b", line):
            continue
        return line[:240] or "review task reported failure"
    for pattern in _REVIEW_BLOCKER_PATTERNS:
        for match in pattern.finditer(text):
            line = text[match.start():].splitlines()[0].strip()
            if _REVIEW_NON_BLOCKING_LINE_RE.search(line):
                continue
            if _review_heading_section_is_empty(text, match, line):
                continue
            return (line[:240] or
                    "review task reported critical/major findings")
    return ""


def _review_heading_section_is_empty(text, match, line):
    """True when a bare Critical/Major section explicitly has no findings."""
    normalized = line.strip().strip("#").strip().strip("*").strip()
    normalized = normalized.rstrip(":").strip().lower()
    normalized = re.sub(r"\s+findings?$", "", normalized).strip()
    if normalized not in {"critical", "major"}:
        return False

    line_end = text.find("\n", match.start())
    if line_end < 0:
        return True
    for next_line in text[line_end + 1:].splitlines():
        stripped = next_line.strip()
        if not stripped:
            continue
        if _REVIEW_NON_BLOCKING_LINE_RE.search(stripped):
            return True
        if _REVIEW_EMPTY_SECTION_LINE_RE.search(stripped):
            return True
        if _REVIEW_SECTION_HEADING_RE.match(stripped):
            return True
        return False
    return True


def _subagent_answer_failure_reason(answer, task=None):
    """Return a failure reason when a sub-agent final answer is a blocker.

    AgentPool only sets ``SubAgentResult.error`` for transport/runtime
    failures. Coding workers can still finish with a final answer that says
    the assigned task was blocked. Treat those as task failures so dependent
    tasks do not run on bad prerequisites and the orchestrator can repair.
    """
    if not answer:
        return ""
    text = str(answer)
    is_review = _task_is_review(task)
    if _task_is_readonly_file_inspection(task):
        first_chunk = text.strip()[:600]
        explicit_failure = any(
            pattern.search(first_chunk)
            for pattern in _SUBAGENT_FAILURE_PATTERNS[:2]
        )
        if (
            not explicit_failure
            and _READONLY_FILE_SUMMARY_SUCCESS_RE.search(first_chunk)
        ):
            return ""
    if is_review:
        structured_reason = _review_structured_failure_reason(text)
        if structured_reason is not None:
            return structured_reason
    for pattern in _SUBAGENT_FAILURE_PATTERNS:
        match = pattern.search(text)
        if match:
            line = text[match.start():].splitlines()[0].strip()
            if is_review and _REVIEW_NON_BLOCKING_LINE_RE.search(line):
                continue
            if is_review and _STEP_BUDGET_LINE_RE.search(line):
                continue
            return line[:240] or "sub-agent reported a blocker"
    if is_review:
        return _review_text_failure_reason(text)
    return ""


def _model_transport_failure_reason(error):
    text = str(error or "").strip()
    if not text:
        return ""
    if _MODEL_TRANSPORT_FAILURE_RE.search(text):
        return f"model endpoint unavailable: {text[:240]}"
    return ""


def _review_step_budget_warning(answer, task=None):
    if not answer or not _task_is_review(task):
        return ""
    if not _STEP_BUDGET_LINE_RE.search(str(answer)):
        return ""
    return (
        "review reached its step budget without reporting a critical, major, "
        "or fail finding; treating this as a non-blocking review warning"
    )


def _recoverable_review_error_note(error, answer, task=None):
    if not error or not _task_is_review(task):
        return ""
    if not str(answer or "").strip():
        return ""
    error_text = str(error)
    if not (
        re.search(r"(?i)\b(cancelled|canceled) by user before dispatch\b", error_text)
        or _STEP_BUDGET_LINE_RE.search(error_text)
        or re.search(r"(?i)\bbudget_exceeded\b", error_text)
    ):
        return ""
    text = f"{error_text}\n{answer}"
    if not _STEP_BUDGET_LINE_RE.search(text):
        return ""
    if _subagent_answer_failure_reason(answer, task):
        return ""
    return (
        "review reached its step budget after a pre-dispatch cancellation "
        "without reporting a critical, major, or fail finding; treating this "
        "as a non-blocking review warning"
    )


def _normalize_expected_path(path):
    raw = str(path or "").strip()
    if not raw or "\x00" in raw:
        return ""
    if os.name == "nt":
        wsl_mount = re.match(r"(?i)^/mnt/([a-z])(?:/(.*))?$", raw.replace("\\", "/"))
        if wsl_mount:
            suffix = (wsl_mount.group(2) or "").lstrip("/")
            raw = f"{wsl_mount.group(1)}:/{suffix}" if suffix else f"{wsl_mount.group(1)}:/"
    hybrid = re.match(r"(?i)^([a-z]):[\\/]+mnt[\\/]([a-z])(?:[\\/](.*))?$", raw)
    if hybrid and hybrid.group(1).lower() == hybrid.group(2).lower():
        suffix = (hybrid.group(3) or "").lstrip("\\/")
        raw = f"{hybrid.group(1)}:/{suffix}" if suffix else f"{hybrid.group(1)}:/"
    try:
        from tools.builtin import (
            _canonical_scope_path,
            _coerce_agent_path,
            _is_sensitive_path,
            _validate_agent_path,
        )
        normalized = _validate_agent_path(raw)
    except Exception:
        normalized = ""
        _canonical_scope_path = None
        _coerce_agent_path = None
        _is_sensitive_path = None
    if normalized:
        return os.path.realpath(str(normalized))

    try:
        coerced = _coerce_agent_path(raw) if _coerce_agent_path else raw
        canonical = (
            _canonical_scope_path(coerced)
            if _canonical_scope_path else os.path.realpath(coerced)
        )
    except Exception:
        return ""
    canonical = str(canonical or "").replace("\\", "/")
    if (
        not canonical
        or "\x00" in canonical
        or ".." in canonical.split("/")
        or (_is_sensitive_path and _is_sensitive_path(canonical))
    ):
        return ""
    if re.match(r"(?i)^/mnt/[a-z]/", canonical):
        return canonical
    if re.match(r"(?i)^[a-z]:/", canonical):
        return os.path.realpath(canonical).replace("\\", "/")
    return ""


def _add_expected_path(found, seen, raw):
    normalized = _normalize_expected_path(raw)
    if normalized and normalized not in seen:
        found.append(normalized)
        seen.add(normalized)


def _candidate_absolute_dirs(text):
    dirs = []
    seen = set()
    for match in _ABSOLUTE_APP_PATH_RE.finditer(text):
        raw = match.group(1).rstrip(".,")
        # Leave absolute file artifacts to _ABSOLUTE_ARTIFACT_RE.
        if re.search(rf"\.(?:{_ARTIFACT_EXT_PATTERN})$", raw, re.IGNORECASE):
            continue
        normalized = _normalize_expected_path(raw.rstrip("/") + "/")
        if normalized and normalized not in seen:
            dirs.append(normalized)
            seen.add(normalized)
    return dirs


def _relative_artifacts_to_create(text):
    """Return relative filenames that the task asks a worker to create/write.

    This deliberately ignores integration-only mentions like
    ``<script src="app.js">`` by requiring a creation/edit verb in the same
    sentence or list preamble.
    """
    rels = []
    seen = set()
    collect_list = False
    protected_text = re.sub(r"(?m)^(\s*\d+)\.\s+", r"\1) ", text)
    segments = re.split(r"(?<=[.!?])\s+|\n+", protected_text)
    for segment in segments:
        stripped = segment.strip()
        if not stripped:
            continue
        if re.search(
            r"(?i)\b(do\s+not|don't|never)\s+"
            r"(create|write|edit|update|modify|implement|add|produce|generate|own|owns)\b",
            stripped,
        ):
            collect_list = False
            continue
        starts_list_item = bool(re.match(r"^\s*(?:[-*]|\d+[.)])\s+", stripped))
        has_create_verb = bool(re.search(
            r"(?i)\b(create|write|edit|update|modify|implement|add|produce|generate|own|owns)\b",
            stripped,
        ))
        if re.search(
            r"(?i)\b(create|write|edit|update|modify|add|produce|generate|own|owns)\b.*\b"
            r"(files?|artifacts?|pages?|stylesheets?|scripts?)\b",
            stripped,
        ) or re.search(
            r"(?i)\b(files?|artifacts?|pages?|stylesheets?|scripts?)\s+"
            r"(to\s+create|owned|assigned)\b",
            stripped,
        ):
            collect_list = True
        should_scan = has_create_verb or (collect_list and starts_list_item)
        if not should_scan:
            if collect_list and not starts_list_item:
                collect_list = False
            continue
        for match in _RELATIVE_ARTIFACT_RE.finditer(stripped):
            name = match.group(1)
            prefix = stripped[max(0, match.start() - 24):match.start()].lower()
            forbid_prefix = stripped[max(0, match.start() - 80):match.start()]
            if _NEGATED_ARTIFACT_PREFIX_RE.search(forbid_prefix):
                continue
            if re.search(r"(src|href|id)\s*=\s*['\"]?$", prefix):
                continue
            if "getelementbyid(" in prefix:
                continue
            if name not in seen:
                rels.append(name)
                seen.add(name)
    structured_basenames = {
        posixpath.basename(rel.replace("\\", "/")).lower()
        for rel in rels
        if "/" in rel.replace("\\", "/")
    }
    if structured_basenames:
        rels = [
            rel for rel in rels
            if (
                "/" in rel.replace("\\", "/")
                or posixpath.basename(rel.replace("\\", "/")).lower()
                not in structured_basenames
            )
        ]
    return rels


def _owned_relative_artifacts_to_create(text):
    """Return explicit ownership rels from phrases like ``Own files: ...``.

    Generated task plans often include integration references in the same
    description as a worker's owned file. Treating every referenced artifact
    after verbs like "add" or "update" as owned lets a JS worker accidentally
    widen into page files. Explicit ownership phrasing is a stronger signal.
    """
    rels = []
    seen = set()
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
    for line in str(text or "").splitlines():
        match = cue_re.search(line)
        if not match:
            continue
        fragment = line[match.end():].strip()
        sentence_cut = re.search(r"\.\s+[A-Z]", fragment)
        if sentence_cut:
            fragment = fragment[:sentence_cut.start() + 1]
        for match_art in _RELATIVE_ARTIFACT_RE.finditer(fragment):
            normalized = match_art.group(1).replace("\\", "/").strip("/")
            if not normalized:
                continue
            key = normalized.lower()
            if key not in seen:
                rels.append(normalized)
                seen.add(key)
        if rels:
            return rels
    return rels


def _title_artifact_names(task):
    if not task:
        return set()
    title = str(getattr(task, "title", "") or "")
    names = set()
    for match in _RELATIVE_ARTIFACT_RE.finditer(title):
        names.add(posixpath.basename(match.group(1)).lower())
    for match in _ABSOLUTE_ARTIFACT_RE.finditer(title):
        names.add(posixpath.basename(match.group(1).replace("\\", "/")).lower())
    return names


def _add_title_sibling_expected_paths(found, seen, title_names):
    """Add same-directory title siblings when only one absolute path is named."""
    if not found or not title_names:
        return
    existing_names = {
        os.path.basename(path).lower()
        for path in found
        if path
    }
    missing_names = [
        name for name in sorted(title_names)
        if name not in existing_names
    ]
    if not missing_names:
        return
    anchors = list(found)
    for anchor in anchors:
        anchor_name = os.path.basename(anchor).lower()
        if anchor_name not in title_names:
            continue
        anchor_ext = os.path.splitext(anchor_name)[1].lower()
        if not anchor_ext:
            continue
        anchor_dir = posixpath.dirname(str(anchor).replace("\\", "/"))
        if not anchor_dir:
            continue
        for name in missing_names:
            if os.path.splitext(name)[1].lower() != anchor_ext:
                continue
            _add_expected_path(found, seen, posixpath.join(anchor_dir, name))


def _title_relative_artifacts(task):
    title = str(getattr(task, "title", "") or "")
    rels = []
    seen = set()
    for rel in _relative_artifacts_to_create(title):
        normalized = rel.replace("\\", "/").strip("/")
        if "/" not in normalized:
            continue
        key = normalized.lower()
        if key not in seen:
            rels.append(normalized)
            seen.add(key)
    return rels


def _output_path_from_config(task):
    cfg = getattr(task, "agent_config", None) or {}
    output_path = cfg.get("output_path") or cfg.get("artifact_path") or ""
    return str(output_path).strip()


def _site_root_from_output_path(output_path, title_rels):
    output = str(output_path or "").strip().replace("\\", "/").rstrip(".,/")
    if not output or not title_rels:
        return ""
    if not output.startswith(("/opt/app/", "/tmp/", "/home/")):
        return ""
    first_dir = title_rels[0].split("/", 1)[0].lower()
    directory = output
    basename = posixpath.basename(output)
    if re.search(rf"\.(?:{_ARTIFACT_EXT_PATTERN})$", basename, re.IGNORECASE):
        directory = posixpath.dirname(output)
    dirname = posixpath.basename(directory).lower()
    if dirname == first_dir:
        return posixpath.dirname(directory)
    if dirname in {"pages", "styles", "scripts", "data"}:
        return posixpath.dirname(directory)
    return directory


def _join_artifact_dir(directory, rel):
    directory = str(directory or "").rstrip("/\\")
    rel = str(rel or "").strip().strip("/\\")
    if not directory or not rel:
        return ""
    parts = re.split(r"[/\\]+", rel)
    dir_base = os.path.basename(os.path.normpath(directory)).lower()
    if len(parts) > 1 and parts[0].lower() == dir_base:
        rel = os.path.join(*parts[1:])
    return os.path.join(directory, rel)


def _serialize_write_conflicts(ready):
    """CO-1: split a round's ready tasks into (to_dispatch, deferred) so that
    no two dispatched tasks declare an intersecting write path.

    Order-preserving: the first task to claim a path keeps it; any later task
    sharing a path is deferred to a subsequent round (it stays ready and runs
    once the owner finishes). The first task always dispatches, so progress is
    guaranteed (no starvation). Tasks with no declared write path (reviewers,
    explorers) never conflict and always run in parallel."""
    to_dispatch = []
    deferred = []
    claimed = set()
    for task in ready:
        try:
            paths = _expected_artifact_paths(task) or []
        except Exception:
            paths = []
        norm = {str(p).strip().lower() for p in paths if str(p or "").strip()}
        if norm and (norm & claimed):
            deferred.append(task)
        else:
            claimed |= norm
            to_dispatch.append(task)
    return to_dispatch, deferred


def _expected_artifact_paths(task):
    """Extract explicit absolute file artifacts named by the task.

    The primary case is an absolute path with a file extension. Model-generated
    task plans also commonly say "write app.js into /opt/app/codex/site/".
    Resolve those directory + filename pairs too so a worker cannot report
    success without producing its assigned file.
    """
    if not task:
        return []
    if not _task_is_implementation(task):
        return []
    cfg = getattr(task, "agent_config", None) or {}
    configured_paths = cfg.get("expected_write_paths") or []
    if isinstance(configured_paths, str):
        configured_paths = [configured_paths]
    if isinstance(configured_paths, (list, tuple, set)):
        found = []
        seen = set()
        for raw in configured_paths:
            _add_expected_path(found, seen, str(raw))
        if found:
            return found
    text = " ".join(
        str(v)
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
        )
        if v
    )
    found = []
    seen = set()
    title_names = _title_artifact_names(task)
    title_rels = _title_relative_artifacts(task)
    owned_rels = _owned_relative_artifacts_to_create(text)
    all_rels = _relative_artifacts_to_create(text)
    if owned_rels:
        structured_by_name = {}
        for rel in all_rels:
            normalized_rel = rel.replace("\\", "/").strip("/")
            if "/" not in normalized_rel:
                continue
            structured_by_name.setdefault(
                posixpath.basename(normalized_rel).lower(),
                normalized_rel,
            )
        normalized_owned = []
        seen_owned = set()
        for rel in owned_rels:
            normalized_rel = rel.replace("\\", "/").strip("/")
            rel_name = posixpath.basename(normalized_rel).lower()
            if "/" not in normalized_rel and rel_name in structured_by_name:
                normalized_rel = structured_by_name[rel_name]
            key = normalized_rel.lower()
            if key not in seen_owned:
                normalized_owned.append(normalized_rel)
                seen_owned.add(key)
        owned_rels = normalized_owned
    if _task_is_implementation(task):
        for match in _RESOLVED_ARTIFACT_PATH_RE.finditer(text):
            prefix = text[max(0, match.start() - 80):match.start()]
            if _NEGATED_ARTIFACT_PREFIX_RE.search(prefix):
                continue
            _add_expected_path(found, seen, match.group(1).rstrip(".,"))
        if found:
            if title_names:
                _add_title_sibling_expected_paths(found, seen, title_names)
                matching = [
                    path for path in found
                    if os.path.basename(path).lower() in title_names
                ]
                return matching or found
            return found

    for match in _ABSOLUTE_ARTIFACT_RE.finditer(text):
        prefix = text[max(0, match.start() - 80):match.start()]
        if _NEGATED_ARTIFACT_PREFIX_RE.search(prefix):
            continue
        raw = match.group(1).rstrip(".,")
        _add_expected_path(found, seen, raw)

    if title_names and _task_is_implementation(task):
        _add_title_sibling_expected_paths(found, seen, title_names)
        found_names = {os.path.basename(path).lower() for path in found}
        if title_names.issubset(found_names):
            return [
                path for path in found
                if os.path.basename(path).lower() in title_names
            ]

    dirs = _candidate_absolute_dirs(text)
    rels = owned_rels or all_rels
    if dirs and rels and _task_is_implementation(task):
        relative_found = []
        relative_seen = set()
        for directory in dirs:
            for rel in rels:
                _add_expected_path(
                    relative_found,
                    relative_seen,
                    _join_artifact_dir(directory, rel),
                )
        has_structured_rel = any(
            "/" in rel.replace("\\", "/") for rel in rels
        )
        root_file_hint = bool(
            re.search(r"(?i)\broot(?:\s+file)?\b", text)
            and any("/" not in rel.replace("\\", "/") for rel in rels)
        )
        if relative_found and (has_structured_rel or root_file_hint):
            if title_names:
                relative_found = [
                    path for path in relative_found
                    if os.path.basename(path).lower() in title_names
                ]
            if relative_found:
                return relative_found

    output_path = _output_path_from_config(task)
    if output_path and title_rels and _task_is_implementation(task):
        title_root = _site_root_from_output_path(output_path, title_rels)
        if title_root:
            title_found = []
            title_seen = set()
            for rel in title_rels:
                _add_expected_path(
                    title_found,
                    title_seen,
                    posixpath.join(title_root.rstrip("/"), rel),
                )
            if title_found:
                if len(title_rels) == 1 and title_names:
                    rel = title_rels[0].replace("\\", "/")
                    rel_dir = posixpath.dirname(rel)
                    rel_name = posixpath.basename(rel).lower()
                    rel_ext = posixpath.splitext(rel_name)[1].lower()
                    sibling_names = [
                        name for name in sorted(title_names)
                        if (
                            name != rel_name
                            and posixpath.splitext(name)[1].lower() == rel_ext
                        )
                    ]
                    if rel_name in title_names and rel_dir and sibling_names:
                        for name in sibling_names:
                            _add_expected_path(
                                title_found,
                                title_seen,
                                posixpath.join(
                                    title_root.rstrip("/"),
                                    rel_dir,
                                    name,
                                ),
                            )
                return title_found

    if output_path:
        output_path = output_path.rstrip(".,")
        if re.search(rf"\.(?:{_ARTIFACT_EXT_PATTERN})$", output_path, re.IGNORECASE):
            _add_expected_path(found, seen, output_path)
            if title_names and _task_is_implementation(task):
                normalized_output = output_path.replace("\\", "/")
                output_dir = posixpath.dirname(normalized_output)
                output_name = posixpath.basename(normalized_output).lower()
                output_ext = posixpath.splitext(output_name)[1].lower()
                structured_rels = [
                    rel.replace("\\", "/").strip("/")
                    for rel in rels
                    if "/" in rel.replace("\\", "/")
                ]
                for rel in structured_rels:
                    rel_name = posixpath.basename(rel).lower()
                    if rel_name == output_name:
                        continue
                    if rel_name in title_names:
                        _add_expected_path(
                            found,
                            seen,
                            _join_artifact_dir(output_dir, rel),
                        )
                sibling_names = [
                    name for name in sorted(title_names)
                    if (
                        name != output_name
                        and posixpath.splitext(name)[1].lower() == output_ext
                    )
                ]
                if output_name in title_names and sibling_names:
                    for name in sibling_names:
                        _add_expected_path(
                            found,
                            seen,
                            posixpath.join(output_dir, name),
                        )
        elif rels and _task_is_implementation(task):
            output_found = []
            output_seen = set()
            for rel in rels:
                _add_expected_path(
                    output_found,
                    output_seen,
                    _join_artifact_dir(output_path, rel),
                )
            has_structured_rel = any(
                "/" in rel.replace("\\", "/") for rel in rels
            )
            if output_found and title_names:
                matching = [
                    path for path in output_found
                    if os.path.basename(path).lower() in title_names
                ]
                if matching:
                    return matching
            if output_found and (has_structured_rel or not title_names):
                return output_found
            for name in sorted(title_names):
                _add_expected_path(
                    found, seen, _join_artifact_dir(output_path, name))
        else:
            for name in sorted(title_names):
                _add_expected_path(found, seen, _join_artifact_dir(output_path, name))

    for directory in dirs:
        for rel in rels:
            _add_expected_path(found, seen, _join_artifact_dir(directory, rel))
    if title_names and _task_is_implementation(task):
        found = [
            path for path in found
            if os.path.basename(path).lower() in title_names
        ]
    return found


def _inferred_allowed_reference_paths(task, expected_paths):
    if not task or not expected_paths:
        return []
    roots = []
    for raw in expected_paths:
        normalized = str(raw or "").replace("\\", "/").strip()
        if not normalized:
            continue
        root = posixpath.dirname(normalized)
        if root and root not in roots:
            roots.append(root)
    if not roots:
        return []
    cfg = getattr(task, "agent_config", None) or {}
    text = "\n".join(
        str(v)
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            cfg.get("output_path", ""),
        )
        if v
    )
    allowed = []
    seen = set()

    def add(path):
        normalized = _normalize_expected_path(path)
        if not normalized:
            return
        key = normalized.lower()
        if key in seen:
            return
        seen.add(key)
        allowed.append(normalized)

    for path in expected_paths:
        add(path)
    for match in _RELATIVE_ARTIFACT_RE.finditer(text):
        rel = match.group(1).replace("\\", "/").strip("/")
        if not rel:
            continue
        lower = rel.lower()
        if lower == "index.html":
            continue
        prefix = text[max(0, match.start() - 80):match.start()]
        if _NEGATED_ARTIFACT_PREFIX_RE.search(prefix):
            continue
        if "/" not in rel and not re.search(
            r"(?i)\b(link|load|stylesheet|style|css|script|javascript|js|href|src|file)\b",
            prefix + text[match.end():match.end() + 40],
        ):
            continue
        for root in roots:
            add(posixpath.join(root, rel))
    return allowed


def _missing_expected_artifact_reason(task):
    paths = _expected_artifact_paths(task)
    if not paths:
        return ""
    missing = [p for p in paths if not os.path.isfile(p)]
    if not missing:
        return ""
    preview = ", ".join(missing[:3])
    if len(missing) > 3:
        preview += f", ... (+{len(missing) - 3} more)"
    return f"missing expected artifact(s): {preview}"


_REQUIRED_REF_COMMA_SENTINEL = "__TQ_REQUIRED_REF_DATA_COMMA__"
_TEXT_REQUIRED_REF_PREFIX = "text:"


def _canonical_required_ref(value):
    text = str(value or "").strip()
    if text == "data:":
        return "data:,"
    normalized = re.sub(r"\s+", " ", text).strip()
    match = re.search(
        r"(?i)\b(?:initial\s+text|text|label|content)\s+"
        r"(?:must\s+be\s+)?(?:is\s+)?(?:exactly\s+)?"
        r"(?P<value>['\"][^'\"]+['\"]|[a-z0-9][a-z0-9_-]{0,80})"
        r"(?:\s+in\s+lowercase)?\b",
        normalized,
    )
    if match:
        literal = match.group("value").strip().strip("'\"")
        if literal and not re.search(r"[\\/<>={}();]", literal):
            return f"{_TEXT_REQUIRED_REF_PREFIX}{literal}"
    match = re.fullmatch(
        r"(?i)exactly\s+(?P<value>['\"][^'\"]+['\"]|[a-z0-9][a-z0-9_-]{0,80})"
        r"(?:\s+in\s+lowercase)?",
        normalized,
    )
    if match:
        literal = match.group("value").strip().strip("'\"")
        if literal:
            return f"{_TEXT_REQUIRED_REF_PREFIX}{literal}"
    if normalized.lower() in {"pending", "ready", "idle", "loading", "complete", "done"}:
        return f"{_TEXT_REQUIRED_REF_PREFIX}{normalized.lower()}"
    return text


def _display_required_ref(ref):
    text = str(ref or "")
    if text.startswith(_TEXT_REQUIRED_REF_PREFIX):
        return text[len(_TEXT_REQUIRED_REF_PREFIX):]
    return text


def _split_required_ref_string(raw):
    text = str(raw or "")
    if "data:," in text:
        text = text.replace("data:,", _REQUIRED_REF_COMMA_SENTINEL)
    values = []
    for part in text.split(","):
        value = part.strip().replace(
            _REQUIRED_REF_COMMA_SENTINEL,
            "data:,",
        )
        if value:
            values.append(value)
    return values


def _required_artifact_contains(task):
    cfg = getattr(task, "agent_config", None) or {}
    raw = cfg.get("required_artifact_contains")
    if raw is None:
        raw = cfg.get("required_contains")
    raw = raw or []
    if isinstance(raw, str):
        values = [_canonical_required_ref(part) for part in _split_required_ref_string(raw)]
    elif isinstance(raw, (list, tuple, set)):
        values = [_canonical_required_ref(part) for part in raw]
    else:
        values = []
    explicit_keys = {
        _canonical_required_ref(value).replace("\\", "/").lower().strip().strip("/")
        for value in values
        if _canonical_required_ref(value)
    }
    seen = set()
    required = []
    def add_required_ref(value):
        value = _canonical_required_ref(value)
        if not value:
            return
        key = value.replace("\\", "/").lower()
        if key in seen:
            return
        seen.add(key)
        required.append(value)

    for value in values:
        add_required_ref(value)
    has_explicit_required = bool(required)
    for value in _inferred_index_required_artifact_refs(task):
        add_required_ref(value)
    for value in _inferred_interaction_required_refs(task):
        add_required_ref(value)
    for value in _inferred_html_literal_required_refs(task):
        add_required_ref(value)
    # A planner-supplied list is the bounded integration contract.  Directory
    # discovery is a fallback for broad index tasks without such a list; using
    # it here would silently widen an explicit three-file repair to every
    # sibling asset already present in the static tree.
    if not has_explicit_required:
        for value in _discovered_index_required_artifact_refs(task):
            add_required_ref(value)
    blocked = _negated_contract_ref_keys(task)
    if blocked:
        required = [
            value for value in required
            if (
                value.replace("\\", "/").strip("/").lower() not in blocked
                and posixpath.basename(
                    value.replace("\\", "/").strip("/").lower()
                ) not in blocked
            )
        ]
    if required and not _task_targets_index_html(task):
        expected_paths = [
            path.replace("\\", "/").lower().rstrip("/")
            for path in _expected_artifact_paths(task)
        ]
        expected_paths_are_child_pages = (
            bool(expected_paths)
            and all(_is_child_html_page_path(path) for path in expected_paths)
        )
        filtered = []
        for value in required:
            key = value.replace("\\", "/").lower().strip().strip("/")
            if key in {"../index.html", "index.html"}:
                filtered.append(value)
                continue
            is_owned_artifact_ref = (
                bool(_LOCAL_STATIC_ASSET_EXT_RE.search(key))
                and any(
                    path.endswith("/" + key)
                    or path == key
                    or os.path.basename(path) == os.path.basename(key)
                    for path in expected_paths
                )
            )
            # An owned output path is an existence contract, not a demand that
            # each output mention itself or its siblings. Keep explicit
            # non-owned references (for example ../styles/base.css) below.
            if is_owned_artifact_ref:
                continue
            is_page_integration_ref = (
                expected_paths_are_child_pages
                and not key.startswith("../")
                and _is_relative_artifact_ref(key)
            )
            if is_page_integration_ref:
                continue
            if key in explicit_keys:
                filtered.append(value)
                continue
            filtered.append(value)
        required = filtered
    return required


def _inferred_interaction_required_refs(task):
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v or "")
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            cfg.get("output_path", ""),
        )
    ).lower()
    paths = [str(path or "").replace("\\", "/").lower()
             for path in _expected_artifact_paths(task)]
    if not paths:
        return []
    wants_toggle_panel = (
        (
            re.search(r"\btoggl(?:e|es|ed|ing)\b", text)
            and re.search(r"\b(details?\s+panel|panel|drawer|section)\b", text)
        )
        or ("details-panel" in text and "is-open" in text)
    )
    wants_status_dashboard = bool(re.search(r"\bstatus\s+dashboard\b", text))
    refs = []
    if wants_toggle_panel:
        if any(path.endswith(".html") for path in paths):
            refs.extend(["button", "details"])
        if any(path.endswith((".js", ".mjs")) for path in paths):
            refs.extend(["addEventListener", "click", "details"])
        if any(path.endswith(".css") for path in paths):
            refs.extend(["details-panel", "is-open"])
    if wants_status_dashboard and any(path.endswith((".html", ".css")) for path in paths):
        refs.append("dashboard")
    return refs


def _inferred_html_literal_required_refs(task):
    paths = [str(path or "").replace("\\", "/").lower()
             for path in _expected_artifact_paths(task)]
    if not any(path.endswith((".html", ".htm")) for path in paths):
        return []
    cfg = getattr(task, "agent_config", None) or {}
    text = "\n".join(
        str(v or "")
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            cfg.get("output_path", ""),
        )
    )
    text = html.unescape(text)
    refs = []
    seen = set()
    for match in re.finditer(r"(?is)<h[1-6]\b[^>]*>(.*?)</h[1-6]>", text):
        literal = re.sub(r"(?is)<[^>]+>", "", match.group(1) or "")
        literal = re.sub(r"\s+", " ", html.unescape(literal)).strip()
        if not literal:
            continue
        key = literal.lower()
        if key in seen:
            continue
        seen.add(key)
        refs.append(f"{_TEXT_REQUIRED_REF_PREFIX}{literal}")
    return refs


def _is_child_html_page_path(path):
    norm = str(path or "").replace("\\", "/").lower().rstrip("/")
    return (
        norm.endswith(".html")
        and not norm.endswith("/index.html")
        and "/pages/" in f"/{norm}"
    )


def _is_relative_artifact_ref(value):
    return bool(_RELATIVE_ARTIFACT_RE.fullmatch(str(value or "").strip()))


def _task_targets_index_html(task):
    cfg = getattr(task, "agent_config", None) or {}
    output_path = str(cfg.get("output_path", "") or "").replace("\\", "/").lower()
    if (
        output_path
        and re.search(rf"\.(?:{_ARTIFACT_EXT_PATTERN})$", output_path, re.I)
        and not output_path.endswith("/index.html")
    ):
        return False
    if output_path.endswith(".html") and not output_path.endswith("/index.html"):
        return False
    expected_paths = [
        str(path or "").replace("\\", "/").lower().rstrip("/")
        for path in _expected_artifact_paths(task)
    ]
    if (
        expected_paths
        and any(path.endswith((".html", ".htm")) for path in expected_paths)
        and not any(
            path.endswith("/index.html") or path in {"index.html", "./index.html"}
            for path in expected_paths
        )
    ):
        return False
    fields = [
        getattr(task, "title", ""),
        getattr(task, "description", ""),
        cfg.get("output_path", ""),
    ]
    text = " ".join(str(v) for v in fields if v)
    if not re.search(r"(?i)\bindex\.html\b", text):
        return False
    if output_path.endswith("/index.html"):
        return True
    return bool(re.search(
        r"(?i)\b(update|integrat|landing|root|shell|link|load|nav|navigation)\b",
        text,
    ))


def _inferred_index_required_artifact_refs(task):
    if not _task_targets_index_html(task):
        return []
    cfg = getattr(task, "agent_config", None) or {}
    text = "\n".join(
        str(v)
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            cfg.get("output_path", ""),
        )
        if v
    )
    refs = []
    seen = set()
    for match in _RELATIVE_ARTIFACT_RE.finditer(text):
        ref = match.group(1).replace("\\", "/")
        lower = ref.lower()
        if lower == "index.html":
            continue
        prefix = text[max(0, match.start() - 80):match.start()]
        if _NEGATED_ARTIFACT_PREFIX_RE.search(prefix):
            continue
        if not lower.startswith(("pages/", "styles/", "scripts/")):
            continue
        if lower in _BLOCKED_ROOT_INDEX_LOCAL_REFS:
            continue
        if lower in seen:
            continue
        seen.add(lower)
        refs.append(ref)
    return refs


def _discovered_index_required_artifact_refs(task):
    if not _task_targets_index_html(task):
        return []
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v)
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            cfg.get("output_path", ""),
            cfg.get("required_artifact_contains", ""),
        )
        if v
    )
    if not re.search(
        r"(?i)\b(all|every|expanded|integration|integrate|root|nav|navigation|"
        r"links?|loads?)\b",
        text,
    ):
        return []
    if not re.search(
        r"(?i)\b(pages?|stylesheets?|scripts?|static[- ]site|site|website)\b",
        text,
    ):
        return []
    include_pages = bool(re.search(
        r"(?i)\b(pages?|html|links?|nav|navigation)\b",
        text,
    ))
    include_styles = bool(re.search(
        r"(?i)\b(stylesheets?|styles?/|css|load(?:s|ing)?\s+styles?)\b",
        text,
    ))
    include_scripts = bool(re.search(
        r"(?i)\b(scripts?/|scripts?|javascript|load(?:s|ing)?\s+scripts?)\b",
        text,
    ))

    roots = []
    for path in _expected_artifact_paths(task):
        norm = str(path or "").replace("\\", "/")
        if norm.lower().endswith("/index.html"):
            roots.append(os.path.dirname(path))
    refs = []
    seen = set()
    for root in roots:
        for rel_dir, exts in (
            ("pages", (".html",)),
            ("styles", (".css",)),
            ("scripts", (".js", ".mjs")),
        ):
            if rel_dir == "pages" and not include_pages:
                continue
            if rel_dir == "styles" and not include_styles:
                continue
            if rel_dir == "scripts" and not include_scripts:
                continue
            directory = os.path.join(root, rel_dir)
            try:
                names = sorted(os.listdir(directory))
            except OSError:
                continue
            for name in names:
                lower_name = name.lower()
                if rel_dir == "pages" and lower_name == "index.html":
                    continue
                if not lower_name.endswith(exts):
                    continue
                ref = f"{rel_dir}/{name}"
                key = ref.lower()
                if key in seen:
                    continue
                seen.add(key)
                refs.append(ref)
    return refs


def _source_without_js_comments(src):
    src = re.sub(r"/\*.*?\*/", "", str(src or ""), flags=re.DOTALL)
    return "\n".join(
        line for line in src.splitlines()
        if not line.lstrip().startswith("//")
    )


def _required_dom_ids(task):
    ids = []
    seen = set()
    for ref in _required_artifact_contains(task):
        value = str(ref or "").strip().lstrip("#")
        if (
            not value
            or value.startswith(_TEXT_REQUIRED_REF_PREFIX)
            or value == "data:,"
            or value == "DOMContentLoaded"
            or "." in value
            or "/" in value
            or not re.match(r"^[A-Za-z][\w:-]*$", value)
        ):
            continue
        key = value.lower()
        if key not in seen:
            seen.add(key)
            ids.append(value)
    return ids


def _html_element_body_by_id(html, element_id):
    match = re.search(
        r"""(?is)<(?P<tag>[a-z][\w:-]*)\b(?=[^>]*\bid\s*=\s*["']"""
        + re.escape(str(element_id))
        + r"""["'])[^>]*>(?P<body>.*?)</(?P=tag)>""",
        str(html or ""),
    )
    return match.group("body") if match else ""


def _required_parent_innerhtml_overwrite_reason(path, content, task):
    if not str(path or "").lower().endswith((".js", ".mjs")):
        return ""
    required_ids = _required_dom_ids(task)
    if len(required_ids) < 2:
        return ""
    directory = os.path.dirname(str(path or ""))
    stem = os.path.splitext(os.path.basename(str(path or "")))[0]
    html_path = os.path.join(directory, f"{stem}.html")
    if not os.path.isfile(html_path):
        return ""
    try:
        html = open(html_path, "r", encoding="utf-8", errors="replace").read(262144)
    except OSError:
        return ""
    parent_children = {}
    for parent_id in required_ids:
        body = _html_element_body_by_id(html, parent_id)
        if not body:
            continue
        children = [
            child_id for child_id in required_ids
            if child_id != parent_id
            and re.search(
                r"""\bid\s*=\s*["']""" + re.escape(child_id) + r"""["']""",
                body,
                flags=re.IGNORECASE,
            )
        ]
        if children:
            parent_children[parent_id] = children
    if not parent_children:
        return ""
    src = _source_without_js_comments(content)
    for parent_id, child_ids in parent_children.items():
        direct_pattern = (
            r"""document\.getElementById\(\s*["']"""
            + re.escape(parent_id)
            + r"""["']\s*\)\.innerHTML\s*="""
        )
        aliases = {
            match.group(1)
            for match in re.finditer(
                r"""(?:const|let|var)?\s*([A-Za-z_$][\w$]*)\s*=\s*"""
                r"""document\.getElementById\(\s*["']"""
                + re.escape(parent_id)
                + r"""["']\s*\)""",
                src,
            )
        }
        alias_pattern = ""
        if aliases:
            alias_pattern = (
                r"""(?:^|[^\w$])(?:"""
                + "|".join(re.escape(alias) for alias in sorted(aliases))
                + r""")\.innerHTML\s*="""
            )
        if re.search(direct_pattern, src) or (
            alias_pattern and re.search(alias_pattern, src)
        ):
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; runtime overwrite of required child element(s) "
                f"under #{parent_id}: " + ", ".join(f"#{item}" for item in child_ids)
            )
    return ""


def _required_container_textcontent_overwrite_reason(path, content, task):
    if not str(path or "").lower().endswith((".js", ".mjs")):
        return ""
    required_ids = _required_dom_ids(task)
    if not required_ids:
        return ""
    directory = os.path.dirname(str(path or ""))
    stem = os.path.splitext(os.path.basename(str(path or "")))[0]
    html_path = os.path.join(directory, f"{stem}.html")
    if not os.path.isfile(html_path):
        return ""
    try:
        html = open(html_path, "r", encoding="utf-8", errors="replace").read(262144)
    except OSError:
        return ""
    container_ids = []
    for element_id in required_ids:
        body = _html_element_body_by_id(html, element_id)
        if body and re.search(r"(?is)<[a-z][\w:-]*\b", body):
            container_ids.append(element_id)
    if not container_ids:
        return ""
    src = _source_without_js_comments(content)
    for element_id in container_ids:
        direct_pattern = (
            r"""document\.getElementById\(\s*["']"""
            + re.escape(element_id)
            + r"""["']\s*\)\.textContent\s*="""
        )
        aliases = {
            match.group(1)
            for match in re.finditer(
                r"""(?:const|let|var)?\s*([A-Za-z_$][\w$]*)\s*=\s*"""
                r"""document\.getElementById\(\s*["']"""
                + re.escape(element_id)
                + r"""["']\s*\)""",
                src,
            )
        }
        alias_pattern = ""
        if aliases:
            alias_pattern = (
                r"""(?:^|[^\w$])(?:"""
                + "|".join(re.escape(alias) for alias in sorted(aliases))
                + r""")\.textContent\s*="""
            )
        if re.search(direct_pattern, src) or (
            alias_pattern and re.search(alias_pattern, src)
        ):
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; runtime textContent overwrite of required "
                f"container #{element_id} would remove child elements"
            )
    return ""


def _obvious_js_lexical_syntax_reason(path):
    """Catch a narrow class of corrupt JS when no parser is available.

    This is deliberately not presented as a complete JavaScript parser.  It
    recognizes a common weak-model/tool-escaping defect: a quoted string is
    followed by the literal token ``\\n``/``\\r``/``\\t`` in source code
    rather than by an actual newline.  The state machine avoids comments,
    quoted strings, and template literals so examples embedded in them do not
    become false positives.
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            source = handle.read()
    except OSError:
        return ""
    state = "code"
    escaped = False
    just_closed_string = False
    index = 0
    while index < len(source):
        char = source[index]
        nxt = source[index + 1] if index + 1 < len(source) else ""
        if state == "line_comment":
            if char in "\r\n":
                state = "code"
            index += 1
            continue
        if state == "block_comment":
            if char == "*" and nxt == "/":
                state = "code"
                index += 2
            else:
                index += 1
            continue
        if state in {"single", "double", "template"}:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif (
                (state == "single" and char == "'")
                or (state == "double" and char == '"')
                or (state == "template" and char == "`")
            ):
                just_closed_string = state != "template"
                state = "code"
            index += 1
            continue
        if char.isspace():
            index += 1
            continue
        if just_closed_string and char == "\\" and nxt in "nrt":
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; JavaScript syntax error: literal escaped newline/"
                "whitespace token outside a string"
            )
        just_closed_string = False
        if char == "/" and nxt == "/":
            state = "line_comment"
            index += 2
            continue
        if char == "/" and nxt == "*":
            state = "block_comment"
            index += 2
            continue
        if char == "'":
            state = "single"
        elif char == '"':
            state = "double"
        elif char == "`":
            state = "template"
        index += 1
    return ""


def _node_syntax_check_argv(path, timeout_s):
    """Resolve Linux Node or the Windows host Node exposed through WSL."""
    for name in ("node", "nodejs", "node.exe"):
        executable = shutil.which(name)
        if not executable:
            continue
        check_path = str(path)
        if os.name != "nt" and executable.lower().endswith(".exe"):
            wslpath = shutil.which("wslpath")
            if not wslpath:
                continue
            try:
                converted = subprocess.run(
                    [wslpath, "-w", os.path.abspath(check_path)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=min(float(timeout_s), 5.0),
                )
            except (OSError, subprocess.TimeoutExpired):
                continue
            check_path = str(converted.stdout or "").strip()
            if converted.returncode != 0 or not check_path:
                continue
        return [executable, "--check", check_path]
    return []


def _js_syntax_contract_reason(path):
    if not str(path or "").lower().endswith((".js", ".mjs")):
        return ""
    timeout_s = _env_int("TQ_JS_SYNTAX_CHECK_TIMEOUT_S", 10, 1)
    argv = _node_syntax_check_argv(path, timeout_s)
    if not argv:
        return _obvious_js_lexical_syntax_reason(path)
    try:
        proc = subprocess.run(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except FileNotFoundError:
        return _obvious_js_lexical_syntax_reason(path)
    except subprocess.TimeoutExpired:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; JavaScript syntax check timed out after {timeout_s}s"
        )
    except OSError:
        return ""
    if proc.returncode == 0:
        return ""
    output = "\n".join(
        part for part in (proc.stderr, proc.stdout)
        if str(part or "").strip()
    ).strip()
    output = re.sub(r"\s+", " ", output)
    if len(output) > 500:
        output = output[:500].rstrip() + "..."
    if not output:
        output = f"node --check exited with status {proc.returncode}"
    return (
        "expected artifact content missing required reference(s): "
        f"{path}; JavaScript syntax error: {output}"
    )


def _py_syntax_contract_reason(path, content=None):
    """CO-4: language-aware verification gate for Python artifacts. A worker
    that reports 'done' but produced a file that doesn't even parse must fail,
    just like the JS ``node --check`` gate. Uses the in-process compiler (no
    subprocess) so it works without an external toolchain. Disable with
    TQ_PY_SYNTAX_CHECK=0."""
    if not str(path or "").lower().endswith((".py", ".pyi")):
        return ""
    if os.environ.get("TQ_PY_SYNTAX_CHECK", "1").strip().lower() in ("0", "false", "no", "off"):
        return ""
    if content is None:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return ""
    try:
        compile(content, str(path), "exec")
    except SyntaxError as e:
        detail = re.sub(r"\s+", " ", f"{e.msg} (line {e.lineno})").strip()
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; Python syntax error: {detail}"
        )
    except (ValueError, TypeError) as e:
        # e.g. null bytes in source — also a broken artifact.
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; Python could not be compiled: {e}"
        )
    return ""


def _py_forbidden_builtin_contract_reason(path, content=None, task=None):
    if not str(path or "").lower().endswith((".py", ".pyi")):
        return ""
    cfg = getattr(task, "agent_config", None) or {}
    fields = [
        getattr(task, "title", "") if task is not None else "",
        getattr(task, "description", "") if task is not None else "",
        cfg.get("output_path", ""),
        " ".join(_required_artifact_contains(task)) if task is not None else "",
    ]
    text = " ".join(str(v) for v in fields if v)
    lowered = text.lower()
    forbidden = set()
    if (
        "eval/exec/compile" in lowered
        or "eval(), exec(), compile()" in lowered
        or re.search(
            r"(?i)\b(?:without using|do not use|don't use|never use|avoid|no use of)\b"
            r"[^.\n]{0,80}\b(?:eval|exec|compile)\b",
            text,
        )
    ):
        forbidden.update({"eval", "exec", "compile"})
    else:
        for name in ("eval", "exec", "compile"):
            if re.search(
                rf"(?i)\b(?:without using|do not use|don't use|never use|avoid|no use of)\b"
                rf"[^.\n]{{0,80}}\b{name}\b",
                text,
            ):
                forbidden.add(name)
    if not forbidden:
        return ""
    if content is None:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return ""
    try:
        tree = ast.parse(str(content or ""), filename=str(path))
    except SyntaxError:
        return ""
    hits = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in forbidden:
            hits.add(func.id)
        elif (
            isinstance(func, ast.Attribute)
            and func.attr in forbidden
            and isinstance(func.value, ast.Name)
            and func.value.id in {"builtins", "__builtins__"}
        ):
            hits.add(func.attr)
    if not hits:
        return ""
    return (
        "expected artifact content missing required reference(s): "
        f"{path}; blocked Python builtin call(s): "
        + ", ".join(sorted(hits))
    )


def _py_list_tokenizer_contract_reason(path, content=None, task=None):
    if not str(path or "").lower().endswith((".py", ".pyi")):
        return ""
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v or "")
        for v in (
            getattr(task, "title", "") if task is not None else "",
            getattr(task, "description", "") if task is not None else "",
            cfg.get("output_path", ""),
            " ".join(_required_artifact_contains(task)) if task is not None else "",
        )
    )
    normalized_path = str(path or "").replace("\\", "/").lower()
    expects_list_tokens = normalized_path.endswith("pycalc/core.py") or bool(
        re.search(r"(?i)\btokenize\s*\(", text)
        and re.search(r"(?i)\b(list|string-token|string tokens|return tokens)\b", text)
    )
    if not expects_list_tokens:
        return ""
    src = str(content or "")
    if normalized_path.endswith("pycalc/core.py") and not re.search(
        r"(?m)^\s*def\s+tokenize\s*\(",
        src,
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; pycalc/core.py must expose public tokenize(expression)"
        )
    tokenize_body_literals = []
    try:
        tree = ast.parse(src)
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "tokenize":
                body = list(node.body)
                if (
                    body
                    and isinstance(body[0], ast.Expr)
                    and isinstance(getattr(body[0], "value", None), ast.Constant)
                    and isinstance(body[0].value.value, str)
                ):
                    body = body[1:]
                for child in body:
                    for subnode in ast.walk(child):
                        if (
                            isinstance(subnode, ast.Constant)
                            and isinstance(subnode.value, str)
                        ):
                            tokenize_body_literals.append(subnode.value)
                break
    except SyntaxError:
        tokenize_body_literals = []
    if re.search(r"(?m)^\s*def\s+tokenize\s*\(", src) and re.search(
        r"(?m)^\s*yield\b", src
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tokenize() must return a list and must not use yield"
        )
    if re.search(r"\btokens\.append\(\s*\(", src) or re.search(
        r"(?i)list\s+of\s+\(\s*type\s*,\s*value\s*\)", src
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tokenize() must return raw string tokens, not typed token tuples"
        )
    if re.search(r"\btokens\.append\(\s*(?:float|int)\s*\(", src):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tokenize() must return raw string tokens, not numeric tokens"
        )
    if re.search(
        r"\bTOK_(?:NUMBER|PLUS|MINUS|STAR|SLASH|LPAREN|RPAREN|EOF)\b", src
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tokenize() must not define token-type constants"
        )
    if re.search(r"(?m)^\s*class\s+(?:ValueErr|ValueError|ZeroDivisionError)\b", src) or re.search(
        r"\braise\s+ValueErr\b", src
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; use Python's built-in ValueError/ZeroDivisionError, "
            "not custom replacement exceptions"
        )
    if re.search(
        r"(?is)def\s+divide\s*\([^)]*\):(?:(?!^\s*def\s+\w+\s*\().)*?"
        r"if\s+\w+\s*==\s*0\s*:\s*raise\s+(?!ZeroDivisionError\b)\w+",
        src,
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; divide(a, b) must raise built-in ZeroDivisionError for division by zero"
        )
    if (
        re.search(r"(?m)^\s*def\s+tokenize\s*\(", src)
        and tokenize_body_literals
        and not any("/" in literal for literal in tokenize_body_literals)
    ):
        body_match_for_slash = re.search(
            r"(?ms)^\s*def\s+tokenize\s*\([^)]*\):(?P<body>.*?)(?=^\s*def\s+\w+\s*\(|^\s*class\s+\w+\s*\(|\Z)",
            src,
        )
        body_text_for_slash = body_match_for_slash.group("body") if body_match_for_slash else ""
        uses_global_token_re = "_TOKEN_RE" in body_text_for_slash
        global_token_re_has_slash = bool(re.search(
            r"(?is)_TOKEN_RE\s*=\s*re\.compile\(\s*r?[\"']{1,3}.*?/.*?[\"']{1,3}",
            src,
        ))
        if not (uses_global_token_re and global_token_re_has_slash):
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; tokenize() must treat / as an operator token"
            )
    body_match = re.search(
        r"(?ms)^\s*def\s+tokenize\s*\([^)]*\):(?P<body>.*?)(?=^\s*def\s+\w+\s*\(|\Z)",
        src,
    )
    if body_match:
        body_text = body_match.group("body")
        stripped_names = re.findall(
            r"(?m)^\s*(\w+)\s*=\s*(?:expression|\w+)\.strip\(\)",
            body_text,
        )
        rejects_empty_tokenize = re.search(
            r"(?is)if\s+not\s+expression[^\n:]*:\s*raise\s+\w+",
            body_text,
        ) or any(
            re.search(
                rf"(?is)if\s+not\s+{re.escape(name)}[^\n:]*:\s*raise\s+\w+",
                body_text,
            )
            for name in stripped_names
        )
        if rejects_empty_tokenize:
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; tokenize(\"\") must return [] while evaluate(\"\") rejects empty input"
            )
    if "return tokens" not in src:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tokenize() must return the collected token list"
        )
    return ""


def _pycalc_core_contract_reason(path, content=None, task=None):
    normalized_path = str(path or "").replace("\\", "/").lower()
    if not normalized_path.endswith("pycalc/core.py"):
        return ""
    src = str(content or "")
    missing = []
    for name in ("add", "subtract", "multiply", "divide", "tokenize", "evaluate"):
        if not re.search(rf"(?m)^\s*def\s+{name}\s*\(", src):
            missing.append(name)
    if missing:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; pycalc/core.py missing public API function(s): "
            + ", ".join(missing)
        )
    if re.search(r"(?i)\bpercent-of\b|\bdef\s+percent\s*\(", src):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; pycalc/core.py must implement % as modulo/remainder, "
            "not percent-of"
        )
    if re.search(r"(?i)\bevaluate_expression\b|\bdef\s+sqrt\s*\(|\bsqrt\(", src):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; pycalc/core.py must preserve the small pycalc API and "
            "must not redesign the package around evaluate_expression or sqrt"
        )
    if "%" not in src or "^" not in src:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; pycalc/core.py must support % modulo and ^ exponent operators"
        )
    return ""


def _pycalc_cli_contract_reason(path, content=None, task=None):
    normalized_path = str(path or "").replace("\\", "/").lower()
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v or "")
        for v in (
            getattr(task, "title", "") if task is not None else "",
            getattr(task, "description", "") if task is not None else "",
            cfg.get("output_path", ""),
        )
    )
    is_pycalc_cli = normalized_path.endswith("pycalc/cli.py") or (
        normalized_path.endswith("/cli.py")
        and re.search(r"(?i)\bpycalc[\\/ ]cli\.py\b|\bpycalc\.cli\b", text)
    )
    if not is_pycalc_cli:
        return ""
    src = str(content or "")
    try:
        tree = ast.parse(src, filename=str(path))
    except SyntaxError:
        return ""

    blocked_calls = set()
    local_evaluators = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in {"evaluate", "evaluate_expression"}:
                local_evaluators.append(node.name)
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in {"eval", "exec", "compile"}:
            blocked_calls.add(func.id)
        elif (
            isinstance(func, ast.Attribute)
            and func.attr in {"eval", "exec", "compile"}
            and isinstance(func.value, ast.Name)
            and func.value.id in {"builtins", "__builtins__"}
        ):
            blocked_calls.add(func.attr)
    if blocked_calls:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; pycalc/cli.py must call pycalc.core.evaluate and must "
            "not call blocked Python builtin(s): "
            + ", ".join(sorted(blocked_calls))
        )
    if local_evaluators:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; pycalc/cli.py must not define local evaluator(s): "
            + ", ".join(sorted(set(local_evaluators)))
            + "; import and call pycalc.core.evaluate instead"
        )
    if re.search(r"(?is)\bexcept\s+ImportError\b.*\b(class\s+\w*Core\b|eval\s*\()", src):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; pycalc/cli.py must not hide import failures with a mock "
            "core/evaluator fallback"
        )
    imports_core = bool(re.search(
        r"(?m)^\s*(?:from\s+(?:pycalc\.core|\.)\s+import\s+evaluate\b|"
        r"from\s+(?:pycalc|\.)\s+import\s+core\b|"
        r"import\s+pycalc\.core(?:\s+as\s+core)?\b)",
        src,
    ))
    calls_core = bool(re.search(r"\b(?:evaluate|core\.evaluate)\s*\(", src))
    if not imports_core or not calls_core:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; pycalc/cli.py must import pycalc.core.evaluate/core and "
            "call it from main()"
        )
    return ""


def _pycalc_test_contract_reason(path, content=None, task=None):
    normalized_path = str(path or "").replace("\\", "/").lower()
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v or "")
        for v in (
            getattr(task, "title", "") if task is not None else "",
            getattr(task, "description", "") if task is not None else "",
            cfg.get("output_path", ""),
        )
    )
    if not (
        normalized_path.endswith("tests/test_core.py")
        or re.search(r"(?i)\bpycalc\b.*\btests/test_core\.py\b", text)
    ):
        return ""
    src = str(content or "")
    if re.search(
        r"(?m)^from\s+pycalc\.core\s+import\s+.*\b(?:ValueError|ZeroDivisionError)\b",
        src,
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tests must use built-in ValueError/ZeroDivisionError, "
            "not import them from pycalc.core"
        )
    if re.search(
        r"(?is)pytest\.raises\(\s*ValueError\s*\).*?evaluate\(\s*['\"]1\s*/\s*0['\"]\s*\)",
        src,
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; division by zero tests must expect ZeroDivisionError"
        )
    if re.search(
        r"(?is)subprocess\.run\s*\([^)]*(?:[\"']-m[\"']\s*,\s*)?[\"']pycalc[\"']",
        src,
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tests must call cli.main([...]) directly; this artifact "
            "set does not include pycalc/__main__.py for python -m pycalc"
        )
    if re.search(r"(?m)^\s*import\s+unittest\b|\bunittest\.TestCase\b", src):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tests/test_core.py must stay pytest-style, not unittest-style"
        )
    if "evaluate_expression" in src:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tests must use pycalc.core.evaluate/tokenize, not evaluate_expression"
        )
    if re.search(r"(?i)\bsqrt\s*\(", src):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tests must not require sqrt(), which is outside this pycalc contract"
        )
    if re.search(r"['\"][^'\"]*\d+e\d+[^'\"]*['\"]", src, re.I):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tests must not require scientific notation, which is outside this pycalc contract"
        )
    if re.search(r"(?i)\bpercent(?:-of)?\b", src) or re.search(
        r"evaluate\(\s*['\"]10\s*%\s*200",
        src,
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tests must treat % as modulo/remainder, not percent-of"
        )
    if not re.search(r"from\s+pycalc\.core\s+import\s+.*\btokenize\b", src):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tests must import and exercise tokenize from pycalc.core"
        )
    if "10 % 3" not in src or "2 ^ 3 ^ 2" not in src:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; tests must cover modulo and right-associative exponent examples"
        )
    return ""


def _python_calculator_examples_runtime_contract_reason(path):
    expected_lines = [
        "2 + 3 * 4 -> 14",
        "2 ^ 3 ^ 2 -> 512",
        "sqrt(81) -> 9.0",
        "50 % 200 -> 100",
    ]
    normalized = _normalize_expected_path(path)
    if not normalized or not os.path.isfile(normalized):
        return ""
    calculator_path = os.path.join(os.path.dirname(normalized), "calculator.py")
    if not os.path.isfile(calculator_path):
        return ""
    try:
        proc = subprocess.run(
            [sys.executable, normalized],
            cwd=os.path.dirname(normalized) or None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        return "runtime output exact four examples; examples.py timed out"
    except OSError as exc:
        return f"runtime output exact four examples; could not run examples.py: {exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        preview = err[-1] if err else f"exit {proc.returncode}"
        return f"runtime output exact four examples; examples.py failed: {preview}"
    lines = [line.rstrip() for line in (proc.stdout or "").splitlines() if line.strip()]
    if lines == expected_lines:
        return ""
    preview = " | ".join(lines[:6]) if lines else "(no output)"
    if len(lines) > 6:
        preview += f" | ... (+{len(lines) - 6} more)"
    return (
        "runtime output exact four examples; expected: "
        + " | ".join(expected_lines)
        + f"; got: {preview}"
    )


def _python_calculator_app_contract_reason(path, content=None, task=None):
    basename = os.path.basename(str(path or "")).lower()
    if basename not in {"calculator.py", "app.py", "examples.py", "test_calculator.py", "readme.md"}:
        return ""
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v or "")
        for v in (
            getattr(task, "title", "") if task is not None else "",
            getattr(task, "description", "") if task is not None else "",
            cfg.get("output_path", ""),
            " ".join(_required_artifact_contains(task)) if task is not None else "",
        )
    )
    calculator_contract_text = bool(re.search(
        r"(?i)\b(python_calculator_app|calculator\.py|calculator)\b",
        text,
    ))
    if (
        not calculator_contract_text
        and not (
            basename == "examples.py"
            and re.search(r"(?i)\b(examples\.py|evaluate_expression)\b", text)
        )
    ):
        return ""

    src = str(content or "")
    if basename in {"calculator.py", "app.py", "examples.py", "test_calculator.py"}:
        try:
            ast.parse(src, filename=str(path or basename))
        except SyntaxError as exc:
            line = f"line {exc.lineno}" if exc.lineno else "unknown line"
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; invalid Python syntax in {basename} at {line}: {exc.msg}"
            )
    if basename == "app.py":
        missing = []
        if not re.search(r"(?m)^\s*(?:import\s+calculator\b|from\s+calculator\s+import\b)", src):
            missing.append("import calculator.py")
        if re.search(
            r"(?m)^\s*(?:class\s+Calculator\b|def\s+(?:tokenize|parse|evaluate_expression|"
            r"add|subtract|multiply|divide|power|percent|square_root|sqrt)\s*\()",
            src,
        ):
            missing.append("CLI must import calculator.py instead of duplicating library/parser code")
        if re.search(r"(?i)\b(?:cli|command[- ]line|argv|stdin)\b", text):
            if not re.search(r"(?m)^\s*def\s+main\s*\(", src):
                missing.append("def main() CLI entry point")
            if "sys.argv" not in src and "argparse" not in src:
                missing.append("argv handling")
            if re.search(r"(?i)\bstdin\b", text) and "stdin" not in src:
                missing.append("stdin handling")
        if missing:
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; missing calculator app.py contract item(s): "
                + ", ".join(missing)
            )
        return ""

    if basename == "test_calculator.py":
        missing = []
        has_test_def = bool(re.search(r"(?m)^\s*def\s+test_", src))
        looks_like_planning = bool(re.search(
            r"(?i)\b(i\s+need\s+to|first,\s+i|will\s+create|should\s+create)\b",
            src,
        ))
        if looks_like_planning or (len(src.strip()) < 120 and not has_test_def):
            missing.append("real unittest source, not planning prose")
        if "unittest" not in src:
            missing.append("unittest")
        if not re.search(r"(?m)^\s*(?:import\s+calculator\b|from\s+calculator\s+import\b)", src):
            missing.append("import calculator")
        if (
            str(path or "").replace("\\", "/").lower().endswith("tests/test_calculator.py")
            and re.search(r"(?m)^\s*import\s+calculator\b", src)
            and not re.search(r"sys\.path\.(?:insert|append)\s*\(", src)
        ):
            missing.append("project root import path for tests/test_calculator.py")
        if not has_test_def:
            missing.append("def test_...")
        if not re.search(r"(?m)^\s*if\s+__name__\s*==\s*['\"]__main__['\"]", src):
            missing.append('if __name__ == "__main__"')
        if (
            re.search(
                r"(?is)assertRaises\(\s*ValueError\s*\).*?(?:calculator\.)?divide\s*\([^,\n]+,\s*0(?:\.0)?\s*\)",
                src,
            )
            or re.search(
                r"""(?is)assertRaises\(\s*ValueError\s*\).*?(?:calculator\.)?evaluate_expression\s*\(\s*['"][^'"]*/\s*0(?:\.0)?[^'"]*['"]\s*\)""",
                src,
            )
        ):
            missing.append("division-by-zero tests must expect ZeroDivisionError")
        if (
            re.search(r"(?i)\b(?:store_memory|recall_memory|clear_memory|memory_add|memory_subtract)\b", src)
            and not re.search(r"(?i)\bmemory\b", text)
        ):
            missing.append("do not require unrequested memory APIs")
        if re.search(r"(?i)\bmodulo\b", src):
            missing.append("do not require a modulo API; % means percent-of")
        if re.search(
            r"(?is)\bassertIs(?:Not)?\s*\(\s*(?:calculator\.)?evaluate(?:_expression)?\s*,\s*"
            r"(?:calculator\.)?evaluate(?:_expression)?\s*\)",
            src,
        ):
            missing.append(
                "do not require evaluate and evaluate_expression to be the same "
                "or different function objects; verify matching behavior instead"
            )
        if (
            re.search(
                r"""(?is)evaluate_expression\(\s*['"]2\s*\+\s*3\s*\^\s*2\s*\*\s*\(\s*4\s*-\s*1\s*\)['"]\s*\)""",
                src,
            )
            and re.search(
                r"(?is)assert(?:Almost)?Equal\s*\(\s*(?:result|calculator\.evaluate_expression\([^)]*\))\s*,\s*19(?:\.0)?",
                src,
            )
        ):
            missing.append(
                "complex expression expected value is 29 for 2 + 3 ^ 2 * (4 - 1)"
            )
        if (
            re.search(
                r"""(?is)evaluate_expression\(\s*['"]1\s*\+\s*2\s*\*\s*3\s*-\s*4\s*/\s*2['"]\s*\)""",
                src,
            )
            and re.search(
                r"(?is)assert(?:Almost)?Equal\s*\(\s*(?:result|calculator\.evaluate_expression\([^)]*\))\s*,\s*7(?:\.0)?",
                src,
            )
        ):
            missing.append(
                "mixed operator expected value is 5 for 1 + 2 * 3 - 4 / 2"
            )
        if (
            re.search(
                r"""(?is)evaluate_expression\(\s*['"]2\s*\+\s*3\s*\*\s*4\s*\^\s*2['"]\s*\)""",
                src,
            )
            and re.search(
                r"(?is)assert(?:Almost)?Equal\s*\(\s*(?:result|calculator\.evaluate_expression\([^)]*\))\s*,\s*54(?:\.0)?",
                src,
            )
        ):
            missing.append(
                "complex expression expected value is 50 for 2 + 3 * 4 ^ 2"
            )
        if missing:
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; missing calculator test contract item(s): "
                + ", ".join(missing)
            )
        return ""

    if basename == "examples.py":
        missing = []
        if re.search(r"[^\x00-\x7f]", src):
            missing.append("ASCII-only console output for Windows terminal compatibility")
        if not re.search(r"(?m)^\s*(?:from\s+calculator\s+import\s+evaluate_expression\b|import\s+calculator\b)", src):
            missing.append("import evaluate_expression from calculator.py")
        if not re.search(r"\bevaluate_expression\s*\(", src):
            missing.append("compute examples with evaluate_expression() instead of hardcoded outputs")
        if not re.search(r"(?m)^\s*def\s+main\s*\(", src):
            missing.append("def main()")
        required_examples = ["2 + 3 * 4", "2 ^ 3 ^ 2", "sqrt(81)", "50 % 200"]
        required_outputs = ["14", "512", "9.0", "100"]
        for marker in required_examples:
            if marker not in src:
                missing.append(marker)
        if "->" not in src:
            missing.append("print examples with 'expr -> result' format")
        for marker in required_outputs:
            if marker not in src:
                missing.append(f"expected output {marker}")
        try:
            tree = ast.parse(src, filename=str(path or basename))
        except SyntaxError:
            tree = None
        example_exprs = []

        def literal_str(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return node.value
            return ""

        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign):
                    names = {
                        target.id
                        for target in node.targets
                        if isinstance(target, ast.Name)
                    }
                    if names & {"EXAMPLES", "examples"} and isinstance(
                        node.value, (ast.List, ast.Tuple)
                    ):
                        for elt in node.value.elts:
                            expr = literal_str(elt)
                            if expr:
                                example_exprs.append(expr)
                                continue
                            if (
                                isinstance(elt, (ast.List, ast.Tuple))
                                and elt.elts
                            ):
                                expr = literal_str(elt.elts[0])
                                if expr:
                                    example_exprs.append(expr)
                if isinstance(node, ast.Call):
                    func = node.func
                    func_name = ""
                    if isinstance(func, ast.Name):
                        func_name = func.id
                    elif isinstance(func, ast.Attribute):
                        func_name = func.attr
                    if func_name in {"evaluate_expression", "evaluate"} and node.args:
                        expr = literal_str(node.args[0])
                        if expr:
                            example_exprs.append(expr)
                    elif func_name == "run_example" and len(node.args) >= 2:
                        expr = literal_str(node.args[1])
                        if expr:
                            example_exprs.append(expr)
        if example_exprs:
            unique_exprs = []
            seen_exprs = set()
            for expr in example_exprs:
                if expr in seen_exprs:
                    continue
                seen_exprs.add(expr)
                unique_exprs.append(expr)
            for expr in required_examples:
                if expr not in seen_exprs:
                    missing.append(f"example expression {expr}")
            extras = [expr for expr in unique_exprs if expr not in required_examples]
            if extras:
                preview = ", ".join(extras[:6])
                if len(extras) > 6:
                    preview += f", ... (+{len(extras) - 6} more)"
                missing.append(f"no extra example expressions: {preview}")
        runtime_failure = _python_calculator_examples_runtime_contract_reason(path)
        if runtime_failure:
            missing.append(runtime_failure)
        if missing:
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; missing calculator examples.py contract item(s): "
                + ", ".join(missing)
            )
        return ""

    if basename == "calculator.py":
        missing = []
        if re.search(r"(?m)^\s*class\s+CalculatorError\b", src) or re.search(
            r"\braise\s+CalculatorError\b", src
        ):
            missing.append("use built-in ValueError, not custom CalculatorError")
        for name in (
            "add",
            "subtract",
            "multiply",
            "divide",
            "power",
            "percent",
            "evaluate_expression",
        ):
            if not re.search(rf"(?m)^\s*def\s+{name}\s*\(", src):
                missing.append(f"def {name}()")
        has_square_root = bool(re.search(r"(?m)^\s*def\s+square_root\s*\(", src))
        has_sqrt = bool(re.search(r"(?m)^\s*def\s+sqrt\s*\(", src))
        if re.search(r"(?i)\b(python_calculator_app|sqrt|square_root)\b", text):
            if not has_square_root:
                missing.append("def square_root()")
            if not has_sqrt:
                missing.append("def sqrt()")
        elif not (has_square_root or has_sqrt):
            missing.append("def square_root() or def sqrt()")
        if not _python_calculator_has_evaluate_alias(src):
            missing.append("evaluate(expr) compatibility alias")
        if _python_calculator_requires_inline_cli(path, task, text):
            if "argparse" not in src:
                missing.append("argparse CLI")
            if not re.search(r"(?m)^\s*if\s+__name__\s*==\s*['\"]__main__['\"]", src):
                missing.append('if __name__ == "__main__"')
        divide_match = re.search(
            r"(?ms)^\s*def\s+divide\s*\([^)]*\):(?P<body>.*?)(?=^\s*def\s+\w+\s*\(|^\s*class\s+\w+\s*\(|\Z)",
            src,
        )
        if divide_match:
            divide_body = divide_match.group("body")
            if "ZeroDivisionError" not in divide_body and "/" not in divide_body:
                missing.append("divide-by-zero raises built-in ZeroDivisionError")
        if re.search(r"(?i)\bexpression\s+evaluation\b", text):
            lower_src = src.lower()
            if "^" not in src:
                missing.append("^ expression operator")
            if "%" not in src:
                missing.append("% expression operator")
            if "sqrt" not in lower_src:
                missing.append("sqrt(...) expression support")
        leading_plus_reason = _python_calculator_leading_plus_contract_reason(src)
        if leading_plus_reason:
            missing.append(leading_plus_reason)
        runtime_reason = _python_calculator_runtime_contract_reason(path, task)
        if runtime_reason:
            missing.append(runtime_reason)
        if missing:
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; missing calculator implementation contract item(s): "
                + ", ".join(missing)
            )
        return ""

    if basename == "readme.md":
        missing = []
        if re.search(r"(?i)\btests/test_calculator\.py\b|\btest_calculator\.py\b", text):
            if "tests/test_calculator.py" not in src and "test_calculator.py" not in src:
                missing.append("tests/test_calculator.py")
        stale_zero_division_line = any(
            "division by zero" in line.lower()
            and "valueerror" in line.lower()
            and "zerodivisionerror" not in line.lower()
            for line in src.splitlines()
        )
        if re.search(r"(?i)\bZeroDivisionError\b", text) and stale_zero_division_line:
            missing.append("division by zero must be documented as ZeroDivisionError")
        if missing:
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; missing calculator README contract item(s): "
                + ", ".join(missing)
            )
        return ""

    return ""


def _python_calculator_runtime_contract_reason(path, task=None):
    if os.environ.get("TQ_PY_CALCULATOR_RUNTIME_CHECK", "1").strip().lower() in (
        "0",
        "false",
        "no",
        "off",
    ):
        return ""
    if os.path.basename(str(path or "")).lower() != "calculator.py":
        return ""
    directory = os.path.dirname(str(path or ""))
    if not directory or not os.path.isdir(directory):
        return ""
    smoke = r'''
import math
import calculator

def close(actual, expected):
    if not math.isclose(float(actual), float(expected), rel_tol=1e-9, abs_tol=1e-9):
        raise AssertionError(f"{actual!r} != {expected!r}")

close(calculator.evaluate_expression("2 + 3 * 4"), 14)
close(calculator.evaluate_expression("2 ^ 3 ^ 2"), 512)
close(calculator.evaluate_expression("sqrt(25)"), 5)
close(calculator.evaluate_expression("3.5 + .5"), 4)
close(calculator.evaluate_expression("100 + 50 % 200"), 200)
close(calculator.square_root(9), 3)
close(calculator.sqrt(16), 4)
try:
    calculator.evaluate_expression("+2")
except ValueError:
    pass
else:
    raise AssertionError("leading unary plus did not raise ValueError")
try:
    calculator.evaluate_expression("1 / 0")
except ZeroDivisionError:
    pass
else:
    raise AssertionError("division by zero did not raise ZeroDivisionError")
'''
    timeout_s = _env_int("TQ_PY_CALCULATOR_RUNTIME_CHECK_TIMEOUT_S", 5, 1)
    env = os.environ.copy()
    env["PYTHONPATH"] = directory + os.pathsep + env.get("PYTHONPATH", "")
    try:
        proc = subprocess.run(
            [sys.executable, "-c", smoke],
            cwd=directory,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return f"runtime calculator smoke check timed out after {timeout_s}s"
    except OSError:
        return ""
    if proc.returncode == 0:
        return ""
    output = "\n".join(
        part for part in (proc.stderr, proc.stdout)
        if str(part or "").strip()
    ).strip()
    output = re.sub(r"\s+", " ", output)
    if len(output) > 420:
        output = output[:420].rstrip() + "..."
    if not output:
        output = f"python calculator smoke exited with status {proc.returncode}"
    return "runtime calculator smoke check failed: " + output


def _python_calculator_has_evaluate_alias(content):
    src = str(content or "")
    if re.search(r"(?m)^\s*def\s+evaluate\s*\(", src):
        return True
    return bool(re.search(
        r"(?m)^\s*evaluate\s*(?::[^=\n]+)?=\s*evaluate_expression\b",
        src,
    ))


def _python_calculator_requires_inline_cli(path, task, text):
    """Return True when calculator.py itself owns CLI behavior.

    Multi-file calculator projects commonly put the CLI in sibling app.py.
    Requiring argparse in calculator.py in that layout makes the exact-artifact
    validator fight the requested file split.
    """
    task_text = str(text or "")
    lower = task_text.lower()
    if re.search(
        r"(?is)\bcalculator\.py\b[^\n.]{0,160}\b(cli|argparse|command[- ]line|main)\b",
        task_text,
    ):
        return True
    if re.search(
        r"(?is)\b(cli|argparse|command[- ]line|main)\b[^\n.]{0,160}\bcalculator\.py\b",
        task_text,
    ):
        return True
    if "app.py" in lower and re.search(
        r"(?is)\bapp\.py\b.{0,180}\b(cli|argparse|command[- ]line|main)\b",
        task_text,
    ):
        return False
    if "app.py" in lower and re.search(
        r"(?is)\b(cli|argparse|command[- ]line|main)\b.{0,180}\bapp\.py\b",
        task_text,
    ):
        return False
    sibling_app = os.path.join(os.path.dirname(str(path or "")), "app.py")
    if os.path.isfile(sibling_app):
        return False
    return True


def _python_calculator_leading_plus_contract_reason(content):
    """Reject common parser shapes that silently accept leading unary plus."""
    src = str(content or "")
    if not src.strip():
        return ""
    lower_src = src.lower()
    if re.search(r"(?i)leading\s+\+\s+is\s+handled|leading\s+plus\s+is\s+handled", src):
        return "leading unary plus must raise an exception, not return the operand"
    if re.search(r"(?i)unary\s*(?:plus|\+).*?(?:allowed|accepted|supported|handled)", src):
        return "leading unary plus must raise an exception, not be supported"

    for match in re.finditer(
        r"(?ms)^\s*def\s+(?P<name>_?(?:parse_)?)"
        r"(?P<body_name>factor|unary|primary|atom)\s*"
        r"\([^)]*\):(?P<body>.*?)(?=^\s*def\s+\w+\s*\(|^\s*class\s+\w+\s*\(|\Z)",
        src,
    ):
        body = match.group("body")
        plus_branch = re.search(
            r"""
            (?:
                \bin\s*\(\s*['"]\+['"]\s*,\s*['"]-['"]\s*\)
                |
                \bin\s*\[\s*['"]\+['"]\s*,\s*['"]-['"]\s*\]
                |
                ==\s*['"]\+['"]
            )
            (?P<tail>.{0,500})
            """,
            body,
            re.IGNORECASE | re.DOTALL | re.VERBOSE,
        )
        if not plus_branch:
            continue
        tail = plus_branch.group("tail")
        raise_pos = tail.find("raise")
        return_pos = tail.find("return")
        if return_pos != -1 and (raise_pos == -1 or return_pos < raise_pos):
            return "leading unary plus must raise an exception, not return the operand"

    if "unary      -> ('+' | '-')" in lower_src or "unary -> ('+' | '-')" in lower_src:
        return "grammar must not accept leading unary plus"
    return ""


def _task_static_site_contract_enabled(task):
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v)
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            cfg.get("output_path", ""),
            " ".join(_required_artifact_contains(task)),
        )
        if v
    )
    return bool(re.search(
        r"(?i)\b(direct-disk|file://|static[- ]site|local\s+files|"
        r"particle-canvas|no\s+fetch|XMLHttpRequest|service\s+workers?)\b|"
        r"\b(?:pages|styles|scripts|data)/[A-Za-z0-9_.-]+",
        text,
    ))


_STATIC_REF_TOKEN_RE = re.compile(
    rf"(?<![\w./-])(?:\.\./)?(?:[A-Za-z0-9_.-]+/)*"
    rf"[A-Za-z0-9_.-]+\.(?:{_LOCAL_STATIC_ASSET_EXT_PATTERN})"
    rf"(?![\w/-])",
    re.IGNORECASE,
)

_STATIC_REF_POSITIVE_LINE_RE = re.compile(
    r"(?i)\b(required return link|may use only|must link|must load|"
    r"nav links? to|expected files?|exactly (?:these|the listed)|"
    r"final file list|expected file list)\b"
)
_STATIC_REF_NEGATIVE_LINE_RE = re.compile(
    r"(?i)\b(never reference|do not reference|do not add|delete any other|"
    r"remove or correct|no page may reference|blocked|forbidden|outside|"
    r"unless that exact file)\b"
)


def _normalize_static_ref_token(token):
    clean = str(token or "").strip().strip("`'\"").rstrip(".,;:)")
    clean = clean.split("#", 1)[0].split("?", 1)[0].strip()
    return clean.replace("\\", "/").lower().strip()


def _allowed_missing_static_refs_for_task(task):
    """Positive local refs named by the task contract.

    During concurrent site builds one task may create a page before sibling
    CSS/JS/page tasks have written their artifacts. Treat only explicitly
    positive contract refs as allowed-missing; still reject forbidden or
    invented refs such as ../assets/models/foo.png.
    """
    if task is None:
        return set()
    cfg = getattr(task, "agent_config", None) or {}
    chunks = [
        getattr(task, "title", ""),
        getattr(task, "description", ""),
        cfg.get("output_path", ""),
        " ".join(_required_artifact_contains(task)),
    ]
    text = "\n".join(str(v or "") for v in chunks if v)
    allowed = set()
    positive_continuation = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            positive_continuation = False
            continue
        if _STATIC_REF_NEGATIVE_LINE_RE.search(line):
            positive_continuation = False
            continue
        positive = bool(_STATIC_REF_POSITIVE_LINE_RE.search(line))
        if not positive and not positive_continuation:
            continue
        for match in _STATIC_REF_TOKEN_RE.finditer(line):
            token = _normalize_static_ref_token(match.group(0))
            if token:
                allowed.add(token)
                if token.startswith("../"):
                    allowed.add(token[3:])
                else:
                    allowed.add("../" + token)
        positive_continuation = (
            positive and line.endswith(":")
        ) or (
            positive_continuation and raw_line[:1].isspace()
        )
    return allowed


def _missing_local_static_assets(path, content, allow_missing_refs=None):
    directory = os.path.dirname(str(path or ""))
    if not directory:
        return []
    missing = []
    seen = set()
    allowed_missing = {
        _normalize_static_ref_token(ref)
        for ref in (allow_missing_refs or [])
        if _normalize_static_ref_token(ref)
    }
    refs = [
        match.group(1).strip()
        for match in _LOCAL_STATIC_REF_RE.finditer(str(content or ""))
    ]
    for match in _LOCAL_SRCSET_REF_RE.finditer(str(content or "")):
        refs.extend(
            part.strip().split()[0]
            for part in match.group(1).split(",")
            if part.strip()
        )
    if str(path or "").lower().endswith((".css", ".html", ".htm")):
        refs.extend(
            match.group(1).strip()
            for match in _LOCAL_CSS_URL_RE.finditer(str(content or ""))
        )
    for ref in refs:
        if not ref:
            continue
        if ref.startswith(("#", "//", "/")):
            continue
        if re.match(r"(?i)^[a-z][a-z0-9+.-]*:", ref):
            continue
        clean = ref.split("#", 1)[0].split("?", 1)[0].strip()
        if not clean or not _LOCAL_STATIC_ASSET_EXT_RE.search(clean):
            continue
        clean = clean.replace("\\", "/")
        candidate = os.path.normpath(os.path.join(directory, *clean.split("/")))
        if _allow_missing_local_static_ref_during_task(path, candidate):
            continue
        key = clean.lower()
        if key in allowed_missing:
            continue
        if key in seen or os.path.isfile(candidate):
            continue
        missing.append(clean)
        seen.add(key)
    return missing


def _blocked_root_index_local_refs(content):
    hits = []
    seen = set()
    for match in _LOCAL_STATIC_REF_RE.finditer(str(content or "")):
        ref = match.group(1).strip()
        clean = ref.split("#", 1)[0].split("?", 1)[0].strip()
        key = clean.replace("\\", "/").lower().strip("/")
        if key not in _BLOCKED_ROOT_INDEX_LOCAL_REFS or key in seen:
            continue
        seen.add(key)
        hits.append(clean)
    return hits


def _root_index_page_specific_asset_refs(path, content, allowed_refs=()):
    root = os.path.dirname(str(path or ""))
    if not root:
        return []
    allowed = {
        str(ref or "").replace("\\", "/").lower().strip("/")
        for ref in (allowed_refs or [])
        if str(ref or "").strip()
    }
    hits = []
    seen = set()
    for match in _LOCAL_STATIC_REF_RE.finditer(str(content or "")):
        ref = match.group(1).strip()
        clean = ref.split("#", 1)[0].split("?", 1)[0].strip()
        key = clean.replace("\\", "/").lower().strip("/")
        if key in allowed:
            continue
        if not key.startswith(("scripts/", "styles/")):
            continue
        if not key.endswith((".js", ".mjs", ".css")):
            continue
        stem = os.path.splitext(os.path.basename(key))[0].lower()
        if not stem or stem in {"app", "main", "site", "theme", "router", "particles"}:
            continue
        page_path = os.path.join(root, "pages", f"{stem}.html")
        if not os.path.isfile(page_path) or key in seen:
            continue
        seen.add(key)
        hits.append(clean)
    return hits


def _allow_missing_local_static_ref_during_task(owner_path, candidate_path):
    """Allow intermediate page back-links before index integration runs."""
    owner_name = os.path.basename(str(owner_path or "")).lower()
    candidate_name = os.path.basename(str(candidate_path or "")).lower()
    return owner_name != "index.html" and candidate_name == "index.html"


def _task_needs_canvas_counter_script_contract(path, task=None):
    basename = os.path.basename(str(path or "")).lower()
    if not basename.endswith((".js", ".mjs")):
        return False
    stem = basename.rsplit(".", 1)[0]
    plausible_script = (
        basename in {"app.js", "main.js", "script.js", "particles.js"}
        or "particle" in stem
        or "canvas" in stem
    )
    if not plausible_script:
        return False
    # A dedicated particles.js file owns this contract by filename even when a
    # terse planner task omits the DOM IDs.  The post-write verifier already
    # enforces the same basename rule; surface it before dispatch so weaker
    # workers have a fair chance to produce the right artifact first time.
    if basename == "particles.js":
        return True
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v)
        for v in (
            getattr(task, "title", "") if task is not None else "",
            getattr(task, "description", "") if task is not None else "",
            cfg.get("output_path", ""),
            " ".join(_required_artifact_contains(task)) if task is not None else "",
        )
        if v
    ).lower()
    if basename not in {"particles.js"} and "scripts/particles.js" in text:
        return False
    if "particle-canvas" in text:
        return True
    return bool(
        "counter" in text
        and re.search(r"\b(?:canvas|particle|animat(?:e|ed|ing|ion)?)\b", text)
    )


def _dedicated_particle_script_boundary_reason(path, content, task=None):
    basename = os.path.basename(str(path or "")).lower()
    if basename in {"particles.js"} or not basename.endswith((".js", ".mjs")):
        return ""
    cfg = getattr(task, "agent_config", None) or {}
    task_text = " ".join(
        str(v)
        for v in (
            getattr(task, "title", "") if task is not None else "",
            getattr(task, "description", "") if task is not None else "",
            cfg.get("output_path", ""),
            " ".join(_required_artifact_contains(task)) if task is not None else "",
        )
        if v
    ).lower()
    if "scripts/particles.js" not in task_text:
        return ""
    src = _source_without_js_comments(content)
    if not re.search(r"\b(?:particle-canvas|requestAnimationFrame|getContext)\b", src):
        return ""
    return (
        "expected artifact content missing required reference(s): "
        f"{path}; scripts/particles.js owns particle-canvas animation; "
        f"{basename} must not query/animate/clear the particle canvas or update "
        "the particle counter"
    )


def _canvas_counter_script_contract_reason(path, content, task=None):
    if not _task_needs_canvas_counter_script_contract(path, task):
        return ""
    src = str(content or "")
    code_src = _source_without_js_comments(src)
    missing = []
    if re.search(r"\bconsole\.error\s*\(", code_src):
        missing.append("graceful no-op without console.error")
    if "particle-canvas" not in src:
        missing.append("particle-canvas")
    elif not re.search(
        r"getElementById\s*\(\s*['\"]particle-canvas['\"]\s*\)",
        src,
    ):
        missing.append("document.getElementById('particle-canvas')")
    if "counter" not in src:
        missing.append("counter")
    elif not re.search(r"getElementById\s*\(\s*['\"]counter['\"]\s*\)", src):
        missing.append("document.getElementById('counter')")
    if "requestAnimationFrame" not in src:
        missing.append("requestAnimationFrame")
    if not re.search(r"\.getContext\s*\(\s*['\"]2d['\"]\s*\)", src):
        missing.append("canvas.getContext('2d')")
    if missing:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; missing reference(s): " + ", ".join(missing)
        )
    return ""


def _js_runtime_contract_reason(path, content, task=None):
    if not str(path or "").lower().endswith((".js", ".mjs")):
        return ""
    src = _source_without_js_comments(content)
    cfg = getattr(task, "agent_config", None) or {}
    task_text = " ".join(
        str(v or "")
        for v in (
            getattr(task, "title", "") if task is not None else "",
            getattr(task, "description", "") if task is not None else "",
            " ".join(_required_artifact_contains(task)) if task is not None else "",
            cfg.get("output_path", "") if isinstance(cfg, dict) else "",
        )
    )
    strict_mode = bool(re.search(
        r"""(?m)^\s*['"]use strict['"]\s*;""",
        src[:1000],
    ))
    if strict_mode and re.search(
        r"""(?m)^\s*DOMContentLoaded\s*=""",
        src,
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; strict-mode runtime error: DOMContentLoaded is assigned "
            "without declaration; use document.addEventListener('DOMContentLoaded', ...)"
        )
    if (
        "aria-current" in task_text
        and re.search(r"(?i)\bactive\s+navigation|active\s+nav|current\s+navigation", task_text)
        and "location.pathname" in src
        and "getAttribute" in src
        and not re.search(r"\bnew\s+URL\s*\(|\.href\b", src)
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; active navigation links must compare URL-normalized "
            "paths, not raw relative href strings against location.pathname"
        )
    if (
        "aria-current" in task_text
        and re.search(r"(?i)\bactive\s+navigation|active\s+nav|current\s+navigation", task_text)
        and re.search(r"""querySelectorAll\s*\(\s*['"]#nav-links\s+a""", src)
        and "nav-links" not in task_text
        and not re.search(r"""querySelectorAll\s*\(\s*['"]nav\s+a""", src)
    ):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; active navigation script is scoped to #nav-links, "
            "but the page contract uses ordinary nav links; select nav a[href] "
            "or provide a fallback selector"
        )
    return ""


def _static_site_content_contract_reason(path, content, task=None):
    basename = os.path.basename(str(path or "")).lower()
    if basename.endswith((".js", ".mjs")):
        src = _source_without_js_comments(content)
        hits = [
            label for label, pattern in _BLOCKED_LOCAL_RUNTIME_LOADERS
            if pattern.search(src)
        ]
        if hits:
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; blocked local runtime loader(s): "
                + ", ".join(hits)
            )
        if (
            basename != "particles.js"
            and _BLOCKED_STATIC_JS_CONSOLE_ERROR_RE.search(src)
        ):
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; blocked browser console error path: console.error"
            )
        overwrite_reason = _required_parent_innerhtml_overwrite_reason(
            path, content, task)
        if overwrite_reason:
            return overwrite_reason
        text_overwrite_reason = _required_container_textcontent_overwrite_reason(
            path, content, task)
        if text_overwrite_reason:
            return text_overwrite_reason
        particle_boundary_reason = _dedicated_particle_script_boundary_reason(
            path, content, task)
        if particle_boundary_reason:
            return particle_boundary_reason
        js_runtime_reason = _js_runtime_contract_reason(path, content, task)
        if js_runtime_reason:
            return js_runtime_reason
        canvas_contract_reason = _canvas_counter_script_contract_reason(
            path, content, task)
        if canvas_contract_reason:
            return canvas_contract_reason
    if basename == "particles.js" and "particle-canvas" not in str(content or ""):
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; missing reference(s): particle-canvas"
        )
    if basename == "particles.js":
        missing = []
        src = str(content or "")
        code_src = _source_without_js_comments(src)
        if re.search(r"\bconsole\.error\s*\(", code_src):
            missing.append("graceful no-op without console.error")
        if "counter" not in src:
            missing.append("counter")
        if "requestAnimationFrame" not in src:
            missing.append("requestAnimationFrame")
        if not re.search(r"\.getContext\s*\(\s*['\"]2d['\"]\s*\)", src):
            missing.append("canvas.getContext('2d')")
        if missing:
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; missing reference(s): " + ", ".join(missing)
            )
    if basename == "index.html":
        required = _required_artifact_contains(task) if task is not None else []
        blocked_refs = _blocked_root_index_local_refs(content)
        if blocked_refs:
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; blocked root index local reference(s): "
                + ", ".join(blocked_refs)
            )
        page_specific_assets = _root_index_page_specific_asset_refs(
            path, content, allowed_refs=required)
        if page_specific_assets:
            return (
                "expected artifact content missing required reference(s): "
                f"{path}; blocked root index page-specific asset(s): "
                + ", ".join(page_specific_assets)
            )
        contract_text = " ".join(
            str(v)
            for v in (
                getattr(task, "title", "") if task is not None else "",
                getattr(task, "description", "") if task is not None else "",
                " ".join(required),
            )
            if v
        )
        needs_particles = bool(
            "scripts/particles.js" in contract_text
            or "particle-canvas" in contract_text
            or (
                "counter" in contract_text
                and re.search(
                    r"\b(?:canvas|particle|animat(?:e|ed|ing|ion)?)\b",
                    contract_text,
                )
            )
        )
        if needs_particles:
            src = str(content or "")
            missing = []
            if not re.search(r"""\bid\s*=\s*['"]particle-canvas['"]""", src):
                missing.append('id="particle-canvas"')
            if not re.search(r"""\bid\s*=\s*['"]counter['"]""", src):
                missing.append('id="counter"')
            if missing:
                return (
                    "expected artifact content missing required reference(s): "
                    f"{path}; missing reference(s): " + ", ".join(missing)
                )
    if basename.endswith((".html", ".htm")):
        required = _required_artifact_contains(task) if task is not None else []
        contract_text = " ".join(
            str(v)
            for v in (
                getattr(task, "title", "") if task is not None else "",
                getattr(task, "description", "") if task is not None else "",
                " ".join(required),
            )
            if v
        )
        semantic_reason = _html_semantic_contract_reason(
            path,
            content,
            contract_text,
            required,
        )
        if semantic_reason:
            return semantic_reason
    return ""


def _html_has_tag_with_id(content, tag, dom_id):
    tag = str(tag or "").strip().lower()
    dom_id = str(dom_id or "").strip()
    if not tag or not dom_id:
        return False
    return bool(re.search(
        r"""(?is)<\s*""" + re.escape(tag)
        + r"""\b(?=[^>]*\bid\s*=\s*(['"])"""
        + re.escape(dom_id)
        + r"""\1)[^>]*>""",
        _html_without_comments(content),
    ))


def _html_has_heading_containing(content, needle):
    needle = str(needle or "").strip()
    if not needle:
        return False
    html_src = _html_without_comments(content)
    for match in re.finditer(r"(?is)<h[1-6]\b[^>]*>(.*?)</h[1-6]>", html_src):
        text = re.sub(r"(?is)<[^>]+>", " ", match.group(1))
        text = html.unescape(re.sub(r"\s+", " ", text)).strip()
        if needle.lower() in text.lower():
            return True
    return False


def _html_semantic_contract_reason(path, content, contract_text, required_refs):
    text = str(contract_text or "")
    missing = []
    seen = set()

    def add_missing(label):
        if label and label not in seen:
            missing.append(label)
            seen.add(label)

    tag_patterns = [
        (
            tag,
            re.compile(
                rf"""(?is)\b{tag}\s+(?:element\s+)?(?:with|having)\s+id\s*=?\s*["']?([A-Za-z][\w:-]*)["']?"""
            ),
        )
        for tag in (
            "main",
            "button",
            "div",
            "section",
            "table",
            "nav",
            "header",
            "footer",
            "form",
            "canvas",
        )
    ]
    for tag, pattern in tag_patterns:
        for match in pattern.finditer(text):
            dom_id = match.group(1)
            if not _html_has_tag_with_id(content, tag, dom_id):
                add_missing(f"<{tag} id=\"{dom_id}\">")
        direct_pattern = re.compile(
            rf"""(?is)<\s*{re.escape(tag)}\s+id\s*=\s*["']([A-Za-z][\w:-]*)["']"""
            rf"""|\b{re.escape(tag)}\s+id\s*=?\s*["']?([A-Za-z][\w:-]*)["']?"""
        )
        for match in direct_pattern.finditer(text):
            dom_id = match.group(1) or match.group(2)
            if dom_id and not _html_has_tag_with_id(content, tag, dom_id):
                add_missing(f"<{tag} id=\"{dom_id}\">")

    normalized_refs = {
        _html_id_ref_name(ref) or str(ref or "").strip().lstrip("#")
        for ref in (required_refs or [])
    }
    if "pulse-btn" in normalized_refs and not _html_has_tag_with_id(
        content, "button", "pulse-btn"
    ):
        add_missing('<button id="pulse-btn">')
    if "metrics-table" in normalized_refs and not _html_has_tag_with_id(
        content, "table", "metrics-table"
    ):
        add_missing('<table id="metrics-table">')

    if (
        "metrics-table" in normalized_refs
        and re.search(r"(?i)\bat\s+least\s+three\s+rows\b|\bthree\s+rows\b", text)
        and _html_table_data_row_count(content, "metrics-table") < 3
    ):
        add_missing('at least three data rows in <table id="metrics-table">')

    heading_patterns = (
        r"""(?is)\bheading\s+(?:containing|contains|with\s+text|that\s+says)\s+["']([^"']+)["']""",
        r"""(?is)\bheading\s+(?:must|should)\s+(?:contain|include|say)\s+["']([^"']+)["']""",
    )
    for pattern in heading_patterns:
        for match in re.finditer(pattern, text):
            needle = match.group(1).strip()
            if needle and not _html_has_heading_containing(content, needle):
                add_missing(f'heading containing "{needle}"')

    if missing:
        return (
            "expected artifact content missing required reference(s): "
            f"{path}; missing semantic HTML contract item(s): "
            + ", ".join(missing)
        )
    return ""


def _html_table_data_row_count(content, table_id):
    match = re.search(
        r"""(?is)<table\b(?=[^>]*\bid\s*=\s*(['"])"""
        + re.escape(str(table_id or ""))
        + r"""\1)[^>]*>(.*?)</table>""",
        _html_without_comments(content),
    )
    if not match:
        return 0
    table_html = match.group(2)
    body_match = re.search(r"(?is)<tbody\b[^>]*>(.*?)</tbody>", table_html)
    data_html = body_match.group(1) if body_match else table_html
    return len(re.findall(r"(?is)<tr\b", data_html))


def _html_without_comments(content):
    return _HTML_COMMENT_RE.sub("", str(content or ""))


def _html_id_ref_name(ref):
    text = str(ref or "").strip()
    if text.startswith(_TEXT_REQUIRED_REF_PREFIX):
        return ""
    match = re.fullmatch(r"""(?is)id\s*=\s*["']([^"']+)["']""", text)
    if match:
        return match.group(1).strip()
    if text.startswith("#"):
        text = text[1:].strip()
    if (
        text
        and re.fullmatch(r"[A-Za-z][\w:-]*", text)
        and "." not in text
        and "/" not in text
    ):
        return text
    return ""


def _html_has_id_ref(content, ref):
    ref_name = _html_id_ref_name(ref)
    if not ref_name:
        return False
    return bool(re.search(
        r"""(?is)\bid\s*=\s*(['"])""" + re.escape(ref_name) + r"""\1""",
        _html_without_comments(content),
    ))


def _html_has_local_asset_ref(content, ref):
    expected = str(ref or "").replace("\\", "/").strip().lower()
    expected = expected.split("#", 1)[0].split("?", 1)[0].strip("./")
    if not expected:
        return False
    html_src = _html_without_comments(content)
    for match in _LOCAL_STATIC_REF_RE.finditer(html_src):
        value = str(match.group(1) or "").replace("\\", "/").strip()
        if not value or value.startswith(("#", "//", "/")):
            continue
        if re.match(r"(?i)^[a-z][a-z0-9+.-]*:", value):
            continue
        clean = value.split("#", 1)[0].split("?", 1)[0].strip("./").lower()
        if clean == expected:
            return True
        if "/" not in expected and posixpath.basename(clean) == expected:
            return True
    return False


def _artifact_has_required_ref(path, content, ref):
    ref = _canonical_required_ref(ref)
    is_html = str(path or "").lower().endswith((".html", ".htm"))
    if ref.startswith(_TEXT_REQUIRED_REF_PREFIX):
        literal = ref[len(_TEXT_REQUIRED_REF_PREFIX):]
        if not literal:
            return True
        if is_html:
            return bool(re.search(
                r">(?:\s|&nbsp;)*" + re.escape(literal) + r"(?:\s|&nbsp;)*<",
                _html_without_comments(content),
            ))
        return literal in str(content or "")
    if ref == "data:," and is_html:
        return bool(re.search(
            r"""(?is)<link\b(?=[^>]*\brel\s*=\s*["'][^"']*\bicon\b[^"']*["'])"""
            r"""(?=[^>]*\bhref\s*=\s*["']data:,["'])""",
            _html_without_comments(content),
        ))
    if is_html:
        if _LOCAL_STATIC_ASSET_EXT_RE.search(ref):
            return _html_has_local_asset_ref(content, ref)
        if _html_id_ref_name(ref):
            return _html_has_id_ref(content, ref)
        return ref in _html_without_comments(content)
    return ref in str(content or "")


def _artifact_protocol_leak_contract_reason(path, content):
    if not re.search(
        r"(?is)</?tool_call\b|</?content\b|<function=|</function>|<parameter=",
        str(content or ""),
    ):
        return ""
    return (
        "expected artifact content missing required reference(s): "
        f"{path}; remove leaked tool-call/protocol markup from artifact content"
    )


def _artifact_content_contract_reason(task):
    if not _task_is_implementation(task):
        return ""
    required = _required_artifact_contains(task)
    static_site_contract = _task_static_site_contract_enabled(task)
    paths = _expected_artifact_paths(task)
    if not paths:
        return ""
    has_expected_js = any(
        str(path or "").lower().endswith((".js", ".mjs"))
        for path in paths
    )
    has_expected_py = any(
        str(path or "").lower().endswith((".py", ".pyi"))
        for path in paths
    )
    task_contract_text = " ".join(
        str(v or "")
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            getattr(task, "agent_config", {}).get("output_path", "")
            if isinstance(getattr(task, "agent_config", {}), dict)
            else "",
        )
    )
    has_python_calculator_readme = bool(
        any(os.path.basename(str(path or "")).lower() == "readme.md" for path in paths)
        and re.search(
            r"(?i)\b(python_calculator_app|calculator\.py|tests/test_calculator\.py|ZeroDivisionError)\b",
            task_contract_text,
        )
    )
    if (
        not required
        and not static_site_contract
        and not has_expected_js
        and not has_expected_py
        and not has_python_calculator_readme
    ):
        return ""
    for path in paths:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            continue
        protocol_leak_reason = _artifact_protocol_leak_contract_reason(
            path, content)
        if protocol_leak_reason:
            return protocol_leak_reason
        js_syntax_reason = _js_syntax_contract_reason(path)
        if js_syntax_reason:
            return js_syntax_reason
        py_syntax_reason = _py_syntax_contract_reason(path, content)
        if py_syntax_reason:
            return py_syntax_reason
        py_forbidden_reason = _py_forbidden_builtin_contract_reason(
            path, content, task)
        if py_forbidden_reason:
            return py_forbidden_reason
        py_tokenizer_reason = _py_list_tokenizer_contract_reason(
            path, content, task)
        if py_tokenizer_reason:
            return py_tokenizer_reason
        pycalc_core_reason = _pycalc_core_contract_reason(path, content, task)
        if pycalc_core_reason:
            return pycalc_core_reason
        pycalc_cli_reason = _pycalc_cli_contract_reason(path, content, task)
        if pycalc_cli_reason:
            return pycalc_cli_reason
        pycalc_test_reason = _pycalc_test_contract_reason(path, content, task)
        if pycalc_test_reason:
            return pycalc_test_reason
        python_calculator_reason = _python_calculator_app_contract_reason(
            path, content, task)
        if python_calculator_reason:
            return python_calculator_reason
        if required:
            missing = [
                ref for ref in required
                if not _artifact_has_required_ref(path, content, ref)
            ]
            if missing:
                preview = ", ".join(_display_required_ref(ref) for ref in missing[:8])
                if len(missing) > 8:
                    preview += f", ... (+{len(missing) - 8} more)"
                return (
                    "expected artifact content missing required reference(s): "
                    f"{path}; missing reference(s): {preview}"
                )
        if static_site_contract:
            allowed_missing_refs = _allowed_missing_static_refs_for_task(task)
            missing_assets = _missing_local_static_assets(
                path, content, allow_missing_refs=allowed_missing_refs)
            if missing_assets:
                preview = ", ".join(missing_assets[:8])
                if len(missing_assets) > 8:
                    preview += f", ... (+{len(missing_assets) - 8} more)"
                return (
                    "expected artifact content missing required reference(s): "
                    f"{path}; missing local asset(s): {preview}"
                )
        if static_site_contract or str(path or "").lower().endswith((".js", ".mjs")):
            contract_reason = _static_site_content_contract_reason(path, content, task)
            if contract_reason:
                return contract_reason
    return ""


def _file_fingerprint(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        st = os.stat(path)
        return (True, st.st_size, h.hexdigest())
    except FileNotFoundError:
        return (False, 0, "")
    except OSError:
        return (False, 0, "")


def _expected_artifact_snapshot(paths):
    return {path: _file_fingerprint(path) for path in paths}


def _changed_allowed_artifact_contract_reason(task):
    if not _task_is_implementation(task):
        return ""
    cfg = getattr(task, "agent_config", None) or {}
    raw_allowed = cfg.get("allowed_write_paths") or []
    if isinstance(raw_allowed, str):
        raw_allowed = [raw_allowed]
    if not isinstance(raw_allowed, (list, tuple, set)):
        return ""

    snapshot = getattr(task, "_allowed_artifact_snapshot", None) or {}
    if not snapshot:
        return ""

    expected_keys = {
        str(path or "").lower()
        for path in _expected_artifact_paths(task)
    }
    for raw_path in raw_allowed:
        path = _normalize_expected_path(raw_path)
        if not path or os.path.isdir(path):
            continue
        if str(path).lower() in expected_keys:
            continue
        before = snapshot.get(path)
        if before is None:
            before = snapshot.get(raw_path)
        if before == _file_fingerprint(path):
            continue
        proxy = type("_ArtifactContractProxy", (), {})()
        proxy.id = getattr(task, "id", "")
        proxy.title = getattr(task, "title", "")
        proxy.description = getattr(task, "description", "")
        proxy.depends_on = getattr(task, "depends_on", [])
        proxy.status = getattr(task, "status", "")
        proxy.result = getattr(task, "result", None)
        proxy.error = getattr(task, "error", None)
        proxy.agent_config = dict(cfg)
        proxy.agent_config["expected_write_paths"] = [path]
        reason = _artifact_content_contract_reason(proxy)
        if reason:
            return reason
    return ""


def _directfix_side_effect_allows_retry(task):
    """True when a failed direct verification repair still changed its file.

    The follow-up deterministic retry is the authoritative pass/fail signal.
    Do not let exact-artifact bookkeeping failure prevent that retry when the
    repair worker did touch the target artifact.
    """
    if not task:
        return False
    if "__directfix" not in str(getattr(task, "id", "") or ""):
        return False
    paths = _expected_artifact_paths(task)
    if not paths:
        return False
    snapshot = getattr(task, "_expected_artifact_snapshot", None) or {}
    changed = False
    for path in paths:
        existed, size, digest = _file_fingerprint(path)
        if not existed or size <= 0:
            return False
        before = snapshot.get(path)
        if before is None or before != (existed, size, digest):
            changed = True
    return changed


def _existing_html_preservation_reason(task):
    if not _task_requires_existing_artifact_update(task):
        return ""
    paths = [
        path for path in _expected_artifact_paths(task)
        if str(path or "").lower().endswith((".html", ".htm"))
    ]
    if len(paths) != 1:
        return ""
    path = paths[0]
    snapshot = getattr(task, "_expected_artifact_snapshot", None) or {}
    existed, before_size, _before_hash = snapshot.get(path, (False, 0, ""))
    if not existed or not before_size:
        return ""
    try:
        current_size = os.path.getsize(path)
        content = open(path, "r", encoding="utf-8", errors="replace").read(262144)
    except OSError:
        return ""
    required = _required_dom_ids(task)
    if required and not all(_artifact_has_required_ref(path, content, ref) for ref in required):
        return ""
    min_ratio = _env_float("TQ_EXISTING_HTML_MIN_SIZE_RATIO", 0.75, 0.1, 1.0)
    if current_size >= int(before_size * min_ratio):
        return ""
    return (
        "expected artifact content missing required reference(s): "
        f"{path}; existing HTML rewrite discarded too much prior content "
        f"({current_size}/{before_size} bytes retained)"
    )


def _task_requires_existing_artifact_update(task):
    if not task or not _task_is_implementation(task):
        return False
    paths = _expected_artifact_paths(task)
    snapshot = getattr(task, "_expected_artifact_snapshot", None) or {}
    if paths and any(snapshot.get(path, (False, 0, ""))[0] for path in paths):
        return True
    text = " ".join(
        str(v)
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
        )
        if v
    )
    return bool(re.search(
        r"(?i)\b(update|edit|modify|integrate|integration|rewrite|replace)\b",
        text,
    ))


def _expected_artifact_changed_since_dispatch(task):
    snapshot = getattr(task, "_expected_artifact_snapshot", None)
    if not snapshot:
        return True
    for path in _expected_artifact_paths(task):
        if snapshot.get(path) != _file_fingerprint(path):
            return True
    return False


def _auto_index_integration_already_satisfied(task):
    if getattr(task, "id", "") != "auto-index-integration":
        return False
    paths = _expected_artifact_paths(task)
    if len(paths) != 1:
        return False
    if os.path.basename(paths[0]).lower() != "index.html":
        return False
    if not _required_artifact_contains(task):
        return False
    return (
        not _missing_expected_artifact_reason(task)
        and not _artifact_content_contract_reason(task)
        and not _existing_html_preservation_reason(task)
    )


def _task_update_evidence_refs(task):
    """Return narrow content markers that prove an update request is satisfied.

    Existing-file update tasks must normally change their expected artifact.
    For idempotent requests, though, a file can already contain the requested
    integration text. Only accept that no-op when the task itself names concrete
    refs/commands that are visible in the current artifact.
    """
    refs = []
    seen = set()

    def add(value):
        value = str(value or "").strip()
        if not value:
            return
        key = value.replace("\\", "/").lower()
        if key in seen:
            return
        seen.add(key)
        refs.append(value)

    cfg = getattr(task, "agent_config", None) or {}
    raw_required = cfg.get("required_artifact_contains") if isinstance(cfg, dict) else None
    if raw_required is None and isinstance(cfg, dict):
        raw_required = cfg.get("required_contains")
    if isinstance(raw_required, str):
        explicit_required = _split_required_ref_string(raw_required)
    elif isinstance(raw_required, (list, tuple, set)):
        explicit_required = [_canonical_required_ref(part) for part in raw_required]
    else:
        explicit_required = []
    for ref in explicit_required:
        add(ref)

    paths = _expected_artifact_paths(task)
    expected_basenames = {
        os.path.basename(str(path or "")).lower()
        for path in paths
        if str(path or "").strip()
    }
    text = " ".join(
        str(v or "")
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            cfg.get("output_path", "") if isinstance(cfg, dict) else "",
        )
    )

    file_ref_re = re.compile(
        r"(?i)(?<![A-Za-z0-9_.\\/-])"
        r"([A-Za-z0-9_.\\/-]+\."
        r"(?:py|pyi|js|mjs|css|html?|md|json|txt|ya?ml|toml))"
        r"(?![A-Za-z0-9_.\\/-])"
    )
    named_files = []
    for match in file_ref_re.finditer(text):
        raw = match.group(1).strip("`'\".,;:()[]{}")
        base = os.path.basename(raw.replace("\\", "/")).strip()
        if not base or base.lower() in expected_basenames:
            continue
        if base not in named_files:
            named_files.append(base)
        add(base)

    command_re = re.compile(
        r"(?i)\b((?:python3?|pytest|node|npm|pnpm)\s+"
        r"[A-Za-z0-9_.\\/-]+(?:\s+[A-Za-z0-9_.\\/-]+)?)"
    )
    for match in command_re.finditer(text):
        add(match.group(1).strip("`'\".,;:()[]{}"))

    if (
        any(os.path.basename(path).lower() == "readme.md" for path in paths)
        and re.search(r"(?i)\brun(?:ning)?\b", text)
    ):
        for name in named_files:
            if name.lower().endswith(".py"):
                add(f"python {name}")

    return refs


def _existing_update_already_satisfied(task):
    if not _task_requires_existing_artifact_update(task):
        return False
    paths = _expected_artifact_paths(task)
    if not paths:
        return False
    snapshot = getattr(task, "_expected_artifact_snapshot", None) or {}
    if any(not snapshot.get(path, (False, 0, ""))[0] for path in paths):
        return False
    if _expected_artifact_changed_since_dispatch(task):
        return False
    if (
        _missing_expected_artifact_reason(task)
        or _artifact_content_contract_reason(task)
        or _existing_html_preservation_reason(task)
    ):
        return False
    refs = _task_update_evidence_refs(task)
    if not refs:
        return False
    contents = []
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                contents.append((path, handle.read()))
        except OSError:
            return False
    for ref in refs:
        if not any(
            _artifact_has_required_ref(path, content, ref)
            for path, content in contents
        ):
            return False
    return True


def _unchanged_expected_update_reason(task):
    if not _task_requires_existing_artifact_update(task):
        return ""
    paths = _expected_artifact_paths(task)
    if not paths:
        return ""
    snapshot = getattr(task, "_expected_artifact_snapshot", None) or {}
    if any(not snapshot.get(path, (False, 0, ""))[0] for path in paths):
        return ""
    if _expected_artifact_changed_since_dispatch(task):
        return ""
    if _auto_index_integration_already_satisfied(task):
        return ""
    if _existing_update_already_satisfied(task):
        return ""
    preview = ", ".join(paths[:3])
    if len(paths) > 3:
        preview += f", ... (+{len(paths) - 3} more)"
    return f"expected artifact update not applied: {preview}"


_RECOVERABLE_VERIFY_TOOL_ERROR_RE = re.compile(
    r"(?i)^last tool call failed:\s*"
    r"(grep_files|read_file|list_directory|search_files|file_hash|sandbox_run):"
)
_RECOVERABLE_BLOCKED_WRITE_AFTER_ARTIFACT_RE = re.compile(
    r"(?i)^last tool call failed:\s*"
    r"(write_file|write_files|edit_file):.*\boutside this "
    r"(?:task's expected|request's allowed) artifact paths\b"
)
_RETRYABLE_MISSING_ARTIFACT_TOOL_ERROR_RE = re.compile(
    r"(?i)^last tool call failed:\s*(write_file|write_files|edit_file):"
)
_BLOCKED_STATIC_WRITE_CONTRACT_RE = re.compile(
    r"(?is)^last tool call failed:\s*(?:write_file|write_files|edit_file):"
    r".*?BLOCKED:\s*write rejected\s*-\s*("
    r"local reference\(s\) outside this request's allowed artifact paths:"
    r"\s*[^;\n]+|"
    r"root index page-specific asset\(s\) must stay on child pages:"
    r"\s*[^;\n]+|"
    r"root index removed required interactive element\(s\):"
    r"\s*[^;\n]+)"
)
_ARTIFACT_AFTER_NOISY_TOOL_ERROR_RE = re.compile(
    r"(?i)\b("
    r"last tool call failed|"
    r"blocked by policy|"
    r"outside this task's expected artifact paths|"
    r"outside this request's allowed artifact paths|"
    r"maximum number of steps|"
    r"(?:reached|hit|exceeded|exhausted)\b.{0,40}max[_ -]?steps?|"
    r"step budget|"
    r"AGL-3|"
    r"no progress detected|"
    r"write_file returned the same result"
    r")\b"
)
_ANSWER_FAILURE_SHOULD_DEFER_TO_ARTIFACT_RE = re.compile(
    r"(?i)\b("
    r"last tool call failed|"
    r"blocked by policy|"
    r"outside this task's expected artifact paths|"
    r"outside this request's allowed artifact paths|"
    r"maximum number of steps|"
    r"max[_ -]?steps?|"
    r"step budget"
    r")\b"
)


def _task_is_implementation(task):
    if not task:
        return False
    cfg = getattr(task, "agent_config", None) or {}
    explicit_task_type = str(cfg.get("task_type", "") or "").strip().lower()
    if explicit_task_type in {"review", "verify", "verification", "test", "audit"}:
        return False
    if explicit_task_type in {"explore", "inspect", "inventory", "read", "research"}:
        return False
    fields = [
        getattr(task, "title", ""),
        getattr(task, "description", ""),
        cfg.get("profile_name", ""),
        explicit_task_type,
    ]
    text = " ".join(str(v) for v in fields if v)
    return bool(re.search(
        r"(?i)\b(implement|create|write|edit|modify|update|add|build|"
        r"repair|fix|coder-worker)\b",
        text,
    ))


def _task_is_read_only_discovery(task):
    if not task:
        return False
    cfg = getattr(task, "agent_config", None) or {}
    task_type = str(cfg.get("task_type", "") or "").strip().lower()
    if (
        task_type in {"explore", "inspect", "inventory", "read", "research"}
        and not _expected_artifact_paths(task)
        and not _task_is_review(task)
    ):
        text = " ".join(
            str(v)
            for v in (
                getattr(task, "title", ""),
                getattr(task, "description", ""),
                cfg.get("profile_name", ""),
                task_type,
            )
            if v
        )
        if re.search(r"(?i)\b(fix|repair|edit|modify|update|write)\b", text):
            return False
        return True
    if _task_is_implementation(task) or _task_is_review(task):
        return False
    text = " ".join(
        str(v)
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            cfg.get("profile_name", ""),
            task_type,
        )
        if v
    )
    return bool(
        re.search(
            r"(?i)\b(inspect|inventory|survey|summari[sz]e|analy[sz]e|"
            r"explore|discover|map|list|read)\b",
            text,
        )
        and not re.search(
            r"(?i)\b(implement|create|write|edit|modify|update|add|build|"
            r"repair|integrate|test|review|verify)\b",
            text,
        )
    )


def _recoverable_verification_error_note(error, task):
    """Allow review to continue after a non-writing verification tool typo.

    A worker that successfully writes its explicit artifact can still make a
    malformed final `grep_files`/`read_file` call and then return a useful
    answer. Blocking the dependent review on that typo wastes the integration
    pass. Missing artifacts and write/permission failures still fail hard.
    """
    if not error or not _task_is_implementation(task):
        return ""
    text = str(error)
    recoverable_probe_error = _RECOVERABLE_VERIFY_TOOL_ERROR_RE.search(text)
    blocked_extra_write = _RECOVERABLE_BLOCKED_WRITE_AFTER_ARTIFACT_RE.search(text)
    if not recoverable_probe_error and not blocked_extra_write:
        return ""
    if not _expected_artifact_paths(task):
        return ""
    if _missing_expected_artifact_reason(task):
        return ""
    if _artifact_content_contract_reason(task):
        return ""
    if _unchanged_expected_update_reason(task):
        return ""
    preservation_reason = _existing_html_preservation_reason(task)
    if preservation_reason:
        return ""
    if blocked_extra_write:
        return f"blocked out-of-scope write after artifact creation: {error}"
    return f"non-fatal verification tool error after artifact creation: {error}"


def _recoverable_artifact_timeout_note(error, task):
    if not error or not _task_is_implementation(task):
        return ""
    if not re.search(r"(?i)\btimeout after \d+s\b", str(error)):
        return ""
    if not _expected_artifact_paths(task):
        return ""
    if _missing_expected_artifact_reason(task):
        return ""
    if _artifact_content_contract_reason(task):
        return ""
    if _existing_html_preservation_reason(task):
        return ""
    return f"sub-agent timed out after writing expected artifact(s): {error}"


def _recoverable_artifact_error_note(error, task):
    if not error or not _task_is_implementation(task):
        return ""
    text = str(error)
    if not _ARTIFACT_AFTER_NOISY_TOOL_ERROR_RE.search(text):
        return ""
    if not _expected_artifact_paths(task):
        return ""
    if _missing_expected_artifact_reason(task):
        return ""
    if _artifact_content_contract_reason(task):
        return ""
    if _unchanged_expected_update_reason(task):
        return ""
    if _existing_html_preservation_reason(task):
        return ""
    return f"non-fatal tool/step error after artifact creation: {error}"


def _direct_retryable_artifact_failure_reason(error, task):
    if not error or not _task_is_implementation(task):
        return ""
    text = str(error)
    for prefix in (
        "missing expected artifact(s):",
        "expected artifact content missing required reference(s):",
        "expected artifact update not applied:",
    ):
        idx = text.find(prefix)
        if idx >= 0:
            return text[idx:].strip()
    return ""


def _blocked_static_write_contract_reason(error, task):
    if not error or not _task_is_implementation(task):
        return ""
    match = _BLOCKED_STATIC_WRITE_CONTRACT_RE.search(str(error))
    if not match:
        return ""
    paths = _expected_artifact_paths(task)
    if not paths:
        return ""
    preview = ", ".join(paths[:3])
    if len(paths) > 3:
        preview += f", ... (+{len(paths) - 3} more)"
    return (
        "expected artifact content missing required reference(s): "
        f"{preview}; {match.group(1).strip()}"
    )


def _implementation_failure_reason(answer, task):
    artifact_failure = _artifact_contract_failure_reason(task)
    answer_failure = _subagent_answer_failure_reason(answer, task)
    if artifact_failure and answer_failure:
        text = f"{answer_failure}\n{answer or ''}"
        if _ANSWER_FAILURE_SHOULD_DEFER_TO_ARTIFACT_RE.search(text):
            return artifact_failure
        return answer_failure
    return artifact_failure or answer_failure


def _artifact_contract_failure_reason(task):
    return (
        _missing_expected_artifact_reason(task)
        or _artifact_content_contract_reason(task)
        or _changed_allowed_artifact_contract_reason(task)
        or _unchanged_expected_update_reason(task)
        or _existing_html_preservation_reason(task)
    )


def _expected_artifact_success_answer(task, prefix=""):
    paths = _expected_artifact_paths(task)
    if not paths:
        return ""
    if _artifact_contract_failure_reason(task):
        return ""
    lines = "\n".join(f"- {path}" for path in paths)
    head = f"{prefix.rstrip()}\n\n" if str(prefix or "").strip() else ""
    return (
        head
        + "Completed assigned expected artifact write(s):\n"
        + f"{lines}\n\n"
        + "Verification: all expected artifact path(s) exist and satisfy "
        + "the exact artifact contract."
    )


def _negated_contract_ref_keys(task):
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v)
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            cfg.get("output_path", ""),
        )
        if v
    )
    blocked = set()
    for match in _RELATIVE_ARTIFACT_RE.finditer(text):
        prefix = text[max(0, match.start() - 80):match.start()]
        if not _NEGATED_ARTIFACT_PREFIX_RE.search(prefix):
            continue
        ref = match.group(1).replace("\\", "/").strip("/").lower()
        if ref:
            blocked.add(ref)
            blocked.add(posixpath.basename(ref))
    return blocked


def _retryable_missing_artifact_tool_error_reason(error, task):
    if not error or not _task_is_implementation(task):
        return ""
    text = str(error)
    timeout_error = re.search(
        r"(?i)\b(timeout after \d+s|heartbeat timeout|budget_exceeded)\b",
        text,
    )
    blocked_static_contract = _blocked_static_write_contract_reason(text, task)
    if blocked_static_contract:
        return blocked_static_contract
    missing = _missing_expected_artifact_reason(task)
    if not missing:
        if (
            _RETRYABLE_MISSING_ARTIFACT_TOOL_ERROR_RE.search(text)
            and (
                _artifact_content_contract_reason(task)
                or _unchanged_expected_update_reason(task)
                or _existing_html_preservation_reason(task)
            )
        ):
            return (
                _artifact_content_contract_reason(task)
                or _unchanged_expected_update_reason(task)
                or _existing_html_preservation_reason(task)
            )
        return ""
    if _RETRYABLE_MISSING_ARTIFACT_TOOL_ERROR_RE.search(text):
        return missing
    if timeout_error:
        return missing
    if re.search(r"(?i)\b(empty final answer|no final answer|no_final_answer)\b", text):
        return missing
    if _STEP_BUDGET_LINE_RE.search(text):
        return missing
    if re.search(
        r"(?i)\b(tool|write_file|write_files|edit_file|file|path|blocked|"
        r"outside|missing|required|no_final_answer|error)\b",
        text,
    ):
        return missing
    return ""


def _task_round_concurrency_cap(requested, expected_port=None):
    """Return the task-DAG fan-out cap and slot-accounting port.

    By default the slot pool clips task rounds to the loaded endpoint's real
    sequence capacity. This keeps a coding swarm from flooding a four-slot
    llama server with more simultaneous chats than it can serve reliably. Set
    TQ_TASK_DAG_STRICT_SLOT_CAP=0 is the explicit escape hatch for deliberate
    oversubscription stress tests.
    """
    fallback_cap = _env_int("TQ_TASK_DAG_FALLBACK_SLOT_CAP", 4, 1)
    hard_ready_cap = _env_int(
        "TQ_TASK_DAG_MAX_READY_TASKS", fallback_cap, 0)
    try:
        asked = int(fallback_cap if requested is None else requested)
    except (TypeError, ValueError):
        return requested, {"applied": False, "reason": "invalid_request"}, None
    if asked <= 0:
        return asked, {"applied": False}, None

    def _fallback(reason):
        served = min(asked, fallback_cap) if fallback_cap > 0 else asked
        served = max(1, served)
        return served, {
            "applied": served != asked,
            "reason": reason,
            "asked": asked,
            "served": served,
            "fallback_cap": fallback_cap,
        }, None

    try:
        from agent.sequence_slot_pool import get_pool, is_enabled
        if not is_enabled():
            return _fallback("slot_pool_disabled")
        pool = get_pool()
        if hasattr(pool, "known_ports"):
            ports = list(pool.known_ports())
        else:
            first_port = (
                pool.first_chat_port()
                if hasattr(pool, "first_chat_port")
                else None
            )
            ports = [first_port] if first_port is not None else []
        if not ports:
            if expected_port is not None:
                return 0, {
                    "applied": True,
                    "reason": "expected_endpoint_missing",
                    "asked": asked,
                    "served": 0,
                    "fallback_cap": fallback_cap,
                    "expected_port": expected_port,
                }, expected_port
            if not (
                hasattr(pool, "has_seen_endpoint")
                and pool.has_seen_endpoint()
            ):
                return _fallback("no_endpoint_fallback")
            return 0, {
                "applied": True,
                "reason": "no_endpoint",
                "asked": asked,
                "served": 0,
                "fallback_cap": fallback_cap,
            }, None
        slot_port = ports[0] if len(ports) == 1 else None
        total = sum(max(0, int(pool.total(port))) for port in ports)
        available = sum(max(0, int(pool.available(port))) for port in ports)
        if total <= 0:
            return 0, {
                "applied": True,
                "reason": "endpoint_unavailable",
                "asked": asked,
                "served": 0,
                "fallback_cap": fallback_cap,
                "endpoint_port": "all",
                "endpoint_ports": ports,
                "endpoint_total_slots": total,
                "endpoint_available_slots": available,
            }, slot_port
        strict_raw = os.environ.get("TQ_TASK_DAG_STRICT_SLOT_CAP")
        if strict_raw is None:
            strict_cap = True
        else:
            strict_cap = strict_raw.strip().lower() in {"1", "true", "yes", "on"}
        if not strict_cap:
            return asked, {
                "applied": False,
                "reason": "advisory",
                "asked": asked,
                "served": asked,
                "endpoint_port": "all",
                "endpoint_ports": ports,
                "endpoint_total_slots": total,
                "endpoint_available_slots": available,
            }, slot_port
        if available > 0:
            served = min(asked, total, available)
        else:
            served = 1
        if hard_ready_cap > 0:
            served = min(served, hard_ready_cap)
        served = max(1, served)
        return served, {
            "applied": served != asked,
            "asked": asked,
            "served": served,
            "hard_ready_cap": hard_ready_cap,
            "endpoint_port": "all",
            "endpoint_ports": ports,
            "endpoint_total_slots": total,
            "endpoint_available_slots": available,
        }, slot_port
    except (ImportError, AttributeError, RuntimeError, OSError, ValueError) as e:
        log.debug("TaskExecutor slot cap consult failed: %s", e)
        return _fallback("slot_pool_error")


@contextlib.contextmanager
def _task_round_slot_accounting(slot_info, slot_port, n):
    """Account for a task wave across one or more model endpoints.

    The slot pool is intentionally accounting-only. Holding this context for
    the whole spawned wave lets auxiliary peers see the endpoint as busy and
    skip themselves instead of racing an extra request into a full llama.cpp
    --parallel set.
    """
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        yield 0
        return

    raw_ports = []
    if isinstance(slot_info, dict):
        raw_ports = list(slot_info.get("endpoint_ports") or [])
    if not raw_ports and slot_port is not None:
        raw_ports = [slot_port]
    if not raw_ports:
        try:
            from agent.agent_router import fleet
            raw_ports = [
                getattr(ep, "port", None)
                for ep in fleet.list_active()
                if getattr(ep, "port", None)
            ]
        except (ImportError, AttributeError, RuntimeError, TypeError) as e:
            log.debug("TaskExecutor fleet slot-port fallback skipped: %s", e)

    ports = []
    seen_ports = set()
    for port in raw_ports:
        try:
            parsed = int(port)
        except (TypeError, ValueError):
            continue
        if parsed in seen_ports:
            continue
        seen_ports.add(parsed)
        ports.append(parsed)

    if not ports:
        yield 0
        return

    try:
        from agent.sequence_slot_pool import get_pool
        pool = get_pool()
    except (ImportError, AttributeError, RuntimeError, OSError) as e:
        log.debug("TaskExecutor slot accounting skipped: %s", e)
        yield 0
        return

    acquired_total = 0
    remaining = n
    allocations = {}
    with contextlib.ExitStack() as stack:
        for port in ports:
            if remaining <= 0:
                break
            try:
                available = int(pool.available(port))
            except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
                available = 0
            take = min(remaining, max(0, available))
            if take <= 0:
                continue
            allocations[port] = allocations.get(port, 0) + take
            remaining -= take

        # If a dispatcher intentionally oversubscribes, record the overflow on
        # the first endpoint so /slots and auxiliary peer gates see the demand.
        # Fold it into that endpoint's allocation before acquiring, so one task
        # wave owns one accounting context per endpoint even when demand exceeds
        # the endpoint's reported capacity.
        if remaining > 0:
            allocations[ports[0]] = allocations.get(ports[0], 0) + remaining

        for port, take in allocations.items():
            acquired_total += stack.enter_context(
                pool.guarded_acquire(port, n=take))

        yield acquired_total


def _task_round_result_timeout(task_count, slot_info):
    """Return a bounded wait for one helper round.

    Oversubscription is handled by endpoint slot admission and additional
    observable rounds.  It must not multiply one opaque parent wait into a
    900- or 1,200-second stall.
    """
    base = min(
        MAX_HELPER_TURN_SECONDS,
        _env_int(
            "TQ_SUBAGENT_RESULT_TIMEOUT", MAX_HELPER_TURN_SECONDS, 60
        ),
    )
    explicit = os.environ.get("TQ_TASK_DAG_RESULT_TIMEOUT")
    if explicit:
        return min(
            MAX_HELPER_TURN_SECONDS,
            _env_int("TQ_TASK_DAG_RESULT_TIMEOUT", base, 60),
        )
    try:
        count = max(1, int(task_count))
    except (TypeError, ValueError):
        count = 1
    try:
        total_slots = int((slot_info or {}).get("endpoint_total_slots") or 0)
    except (TypeError, ValueError):
        total_slots = 0
    if total_slots <= 0:
        return base
    waves = max(1, (count + total_slots - 1) // total_slots)
    if waves <= 1:
        return base
    max_timeout = min(
        MAX_HELPER_TURN_SECONDS,
        _env_int(
            "TQ_TASK_DAG_MAX_RESULT_TIMEOUT",
            MAX_HELPER_TURN_SECONDS,
            base,
        ),
    )
    return min(MAX_HELPER_TURN_SECONDS, max_timeout, base * waves)


def _task_round_exact_artifact_timeout(spawn_tasks, current_timeout):
    """Return the wait for exact artifact-only implementation rounds.

    Exact artifact workers are usually the first concrete file writers in a
    coding DAG. Local models can spend a long time reaching the forced
    write_file call, so the default must not shorten the ordinary DAG timeout.
    Operators can opt into a tighter bound with the dedicated env var; the
    interactive helper ceiling still applies.
    """
    tasks = list(spawn_tasks or [])
    if not tasks:
        return current_timeout
    for item in tasks:
        cfg = item.get("config", {}) if isinstance(item, dict) else {}
        if not cfg.get("expected_write_paths"):
            return current_timeout
        task_type = str(cfg.get("task_type", "") or "").strip().lower()
        if task_type and task_type != "implement":
            return current_timeout
    explicit_timeout = os.environ.get("TQ_TASK_DAG_EXACT_ARTIFACT_ROUND_TIMEOUT")
    if explicit_timeout:
        return min(
            MAX_HELPER_TURN_SECONDS,
            _env_int(
                "TQ_TASK_DAG_EXACT_ARTIFACT_ROUND_TIMEOUT",
                current_timeout,
                60,
            ),
        )
    exact_floor = min(
        MAX_HELPER_TURN_SECONDS,
        _env_int(
            "TQ_TASK_DAG_EXACT_ARTIFACT_ROUND_TIMEOUT_DEFAULT",
            MAX_HELPER_TURN_SECONDS,
            60,
        ),
    )
    return min(
        MAX_HELPER_TURN_SECONDS,
        max(min(MAX_HELPER_TURN_SECONDS, current_timeout), exact_floor),
    )


def _spawn_parallel_for_round(pool, spawn_tasks, timeout_s):
    try:
        return pool.spawn_parallel(spawn_tasks, timeout_s=timeout_s)
    except TypeError as e:
        if "timeout_s" not in str(e):
            raise
        return pool.spawn_parallel(spawn_tasks)


def _publish_task_peer_event(kind, *, peer_id, task, round_num=0,
                             step_index=0, summary="", outcome="success",
                             elapsed_ms=0.0):
    """Mirror TaskExecutor sub-agents into the UI peer rail."""
    try:
        from shared.event_bus import get_bus
        from shared.schemas import PeerDoneEvent, PeerSpawnedEvent, PeerStepEvent
    except Exception:
        return
    cfg = getattr(task, "agent_config", None) or {}
    role = (
        cfg.get("profile_name")
        or cfg.get("task_type")
        or getattr(task, "title", "")
        or getattr(task, "id", "")
    )
    try:
        if kind == "spawned":
            get_bus().publish(PeerSpawnedEvent(
                source="task_executor",
                peer_id=peer_id,
                role=str(role),
                profile=str(cfg.get("profile_name", "") or ""),
                session_id="",
                parent_trajectory_id="",
                peer_channel_id=f"task-plan-round-{round_num}",
            ))
        elif kind == "step":
            get_bus().publish(PeerStepEvent(
                source="task_executor",
                peer_id=peer_id,
                step_index=int(step_index),
                kind="step",
                summary=str(summary)[:500],
            ))
        elif kind == "done":
            get_bus().publish(PeerDoneEvent(
                source="task_executor",
                peer_id=peer_id,
                outcome=str(outcome or "success"),
                elapsed_ms=float(elapsed_ms or 0.0),
                role=str(role),
            ))
    except Exception as e:
        log.debug("TaskExecutor peer event publish failed: %s", e)


def _subagent_elapsed_ms(result):
    try:
        return float(getattr(result, "elapsed", 0.0) or 0.0) * 1000.0
    except (TypeError, ValueError):
        return 0.0


class _DirectTaskResult:
    """Small result object matching the AgentPool result surface."""

    __slots__ = ("name", "answer", "steps_used", "error", "elapsed", "tool_names")

    def __init__(self, name, answer="", steps_used=0, error=None,
                 elapsed=0.0, tool_names=None):
        self.name = name
        self.answer = answer
        self.steps_used = steps_used
        self.error = error
        self.elapsed = elapsed
        self.tool_names = list(tool_names or [])

    def to_dict(self):
        return {
            "name": self.name,
            "answer": self.answer,
            "steps_used": self.steps_used,
            "error": self.error,
            "elapsed": self.elapsed,
            "tool_names": list(self.tool_names),
        }


_VERIFY_COMMAND_LINE_RE = re.compile(r"^\s*-\s+(.+?)\s*$")
_VERIFY_PYTHON_EXE_RE = r"python(?:3(?:\.\d+)?)?"
_VERIFY_ALLOWED_COMMAND_RE = re.compile(
    r"(?i)\b" + _VERIFY_PYTHON_EXE_RE + r"\s+(?:"
    r"-m\s+(?:py_compile|pytest|unittest)\b|"
    r"-c\s+[\"']from\s+calculator\s+import\b|"
    r"(?:/opt/app|/tmp|/home|/mnt/[A-Za-z])/[^\s'\"`]+\.py\b|"
    r"[A-Za-z]:[\\/][^\s'\"`]+\.py\b|"
    r"(?:\.?[\\/])?(?:[A-Za-z0-9_.-]+[\\/])*[A-Za-z0-9_.-]+\.py\b"
    r")"
)
_VERIFY_PYTHON_SCRIPT_COMMAND_RE = re.compile(
    r"(?i)^\s*" + _VERIFY_PYTHON_EXE_RE +
    r"\s+(?!-m\b|-c\b)(?P<script>\"[^\"]+\"|'[^']+'|[^\s;&|<>]+\.py)\s*$"
)
_VERIFY_BLOCKED_COMMAND_RE = re.compile(
    r"(?i)\b(curl|wget|pip|conda|npm|pnpm|yarn|rm|rmdir|del|erase|"
    r"powershell|start-process)\b"
)
_PY_CALC_UNSAFE_RE_MATCH_OFFSET_RE = re.compile(
    r"\bre\.match\(\s*(?:[rRuUbBfF]{0,3})?[\"'][^\"'\n]+[\"']\s*,\s*"
    r"(?:text|expr)\s*,\s*pos(?:\s*[),])"
)


def _strip_verification_cd_prefix(cmd):
    text = str(cmd or "").strip()
    if not text:
        return ""
    match = re.match(
        r"""(?is)^\s*cd\s+(?:/d\s+)?(?:"[^"]+"|'[^']+'|[^\s;&|<>]+)\s*(?:&&|;)\s*(.+?)\s*$""",
        text,
    )
    if match:
        return match.group(1).strip()
    return text


def _verification_has_unquoted_shell_control(cmd):
    """Return True for shell chaining/redirection outside quoted arguments."""
    quote = ""
    escaped = False
    for char in str(cmd or ""):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote != "'":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in {"'", '"'}:
            quote = char
            continue
        if char in ";&|<>`\r\n":
            return True
        if char == "$":
            return True
    return bool(quote)


def _verification_commands_from_task(task):
    if not task or not _task_is_test(task):
        return []
    text = str(getattr(task, "description", "") or "")
    cfg = getattr(task, "agent_config", None) or {}
    commands = []
    def add_command(cmd):
        cmd = html.unescape(str(cmd or "")).strip().strip("`").strip().rstrip(".,;")
        if not cmd:
            return
        validation_cmd = _strip_verification_cd_prefix(cmd)
        if _verification_has_unquoted_shell_control(validation_cmd):
            return
        if not _VERIFY_ALLOWED_COMMAND_RE.search(validation_cmd):
            return
        if _VERIFY_BLOCKED_COMMAND_RE.search(validation_cmd):
            return
        if _verification_runtime_argv(validation_cmd) is None:
            return
        # Generic ``python`` commands are portable when they run from the
        # task's resolved artifact root, so discard a planner-authored absolute
        # ``cd`` prefix.  Keep the prefix for an explicitly selected interpreter
        # such as /opt/tq-python/bin/python3; that command intentionally binds
        # both its runtime and working directory.
        normalized_source = cmd
        if re.match(
            r"(?i)^\s*" + _VERIFY_PYTHON_EXE_RE + r"(?=\s)",
            validation_cmd,
        ):
            normalized_source = validation_cmd
        cmd = _normalize_verification_command(normalized_source)
        if cmd not in commands:
            commands.append(cmd)

    run_commands_header = re.compile(
        r"(?i)\brun\s+(?:these|the following)\s+commands\b"
    )
    if run_commands_header.search(text):
        collecting = False
        for line in text.splitlines():
            if not collecting:
                collecting = bool(run_commands_header.search(line))
                continue
            match = _VERIFY_COMMAND_LINE_RE.match(line)
            if not match:
                if commands and line.strip():
                    break
                continue
            add_command(match.group(1))
    else:
        for match in re.finditer(r"(?i)\brun\s+`([^`]+)`", text):
            add_command(match.group(1))
        for match in re.finditer(
            r"(?i)\brun\s+(?:the\s+command\s+)?['\"]([^'\"]+)['\"]",
            text,
        ):
            add_command(match.group(1))
        for match in re.finditer(
            r"(?i)(?<![\w.-])(" + _VERIFY_PYTHON_EXE_RE + r"\s+(?:"
            r"-m\s+(?:py_compile|pytest|unittest)\b|"
            r"(?:\.?[\\/])?test_[A-Za-z0-9_.-]+\.py\b|"
            r"[A-Za-z0-9_.-]*test[A-Za-z0-9_.-]*\.py\b"
            r"))",
            text,
        ):
            add_command(match.group(1))
    if not commands:
        fallback_text = " ".join(
            str(v or "")
            for v in (
                getattr(task, "title", ""),
                getattr(task, "description", ""),
                cfg.get("artifact_root", ""),
                cfg.get("output_path", ""),
            )
        )
        if re.search(
            r"(?i)\b(python_calculator_app|calculator\.py|test_calculator\.py)\b",
            fallback_text,
        ):
            add_command("python test_calculator.py")
    return commands


def _python_calculator_static_verification_failure(cwd, commands):
    """Return a deterministic failure for source patterns that can hang tests."""
    if not cwd:
        return ""
    if not any(re.search(r"(?i)\b" + _VERIFY_PYTHON_EXE_RE + r"\b.*test_calculator\.py\b", str(cmd or "")) for cmd in commands or []):
        return ""
    calc_path = os.path.join(str(cwd), "calculator.py")
    try:
        with open(calc_path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError:
        return ""

    issues = []
    offenders = []
    for index, line in enumerate(lines, start=1):
        if _PY_CALC_UNSAFE_RE_MATCH_OFFSET_RE.search(line):
            offenders.append((index, line.strip()))
            if len(offenders) >= 5:
                break
    if offenders:
        details = "; ".join(
            f"line {line_no}: {snippet}" for line_no, snippet in offenders
        )
        issues.append(
            "calculator.py uses re.match(pattern, text, pos). In Python the "
            "third argument to re.match is flags, not a start offset, so this "
            "can match from the beginning repeatedly and hang expression "
            "parsing. Use a compiled regex object's .match(text, pos) method "
            f"or text[pos:] instead. {details}"
        )

    text = "".join(lines)
    try:
        ast.parse(text, filename=calc_path)
    except SyntaxError as exc:
        issues.append(
            "calculator.py has a Python syntax error before tests can run: "
            f"line {getattr(exc, 'lineno', '?')}: {getattr(exc, 'msg', exc)}. "
            "Repair the source file itself; do not edit tests to hide syntax errors."
        )

    for match in re.finditer(r"(?m)^\s*(?:val\s*=\s*float\([^)\n]+\)|return\s+float\([^)\n]+\))", text):
        window = text[match.start():match.start() + 180]
        if "advance()" not in window and "_advance()" not in window:
            line_no = text.count("\n", 0, match.start()) + 1
            issues.append(
                "numeric primary parsing appears to return float(token) without "
                f"advancing the token position first near line {line_no}. Every "
                "successful number, parenthesized expression, and sqrt primary "
                "must consume its token(s) before returning."
            )
            break

    parser_text = re.sub(r"(?ims)^\s*def\s+tokeni[sz]e\b.*?(?=^\s*def\s+|^\s*class\s+|\Z)", "", text)
    if re.search(r"['\"]\^['\"]", text) and not re.search(
        r"(?:peek|_peek)\s*\(\s*\)\s*(?:==|in)[^\n]{0,80}['\"]\^['\"]",
        parser_text,
    ):
        issues.append(
            "expression parser does not appear to consume the '^' power "
            "operator. Add a power-precedence parser step between unary/primary "
            "and multiplication/division."
        )
    if re.search(r"['\"]%['\"]", text) and not re.search(
        r"(?:peek|_peek)\s*\(\s*\)\s*(?:==|in)[^\n]{0,80}['\"]%['\"]",
        parser_text,
    ):
        issues.append(
            "expression parser does not appear to consume the '%' percent-of "
            "operator. Treat '%' as a binary percent-of operator, not modulo."
        )

    if not issues:
        return ""

    return (
        "FAIL: static Python calculator verification failed\n"
        + "\n".join(f"- {issue}" for issue in issues)
    )


def _normalize_verification_command(cmd):
    text = str(cmd or "").strip()
    if not text:
        return ""

    def replace_path(match):
        raw = match.group(1).rstrip("`")
        normalized = _normalize_expected_path(raw)
        if not normalized:
            return raw
        if re.search(r"\s", normalized):
            return '"' + normalized.replace('"', '\\"') + '"'
        return normalized

    return re.sub(
        r"((?:(?:/opt/app|/tmp|/home)|/mnt/[A-Za-z])/[^\s'\"`]+)",
        replace_path,
        text,
    )


def _verification_cwd_from_task(task):
    cfg = getattr(task, "agent_config", None) or {}
    candidates = [
        cfg.get("artifact_root"),
        cfg.get("output_path"),
    ]
    for path in _expected_artifact_paths(task):
        candidates.append(path)
    for candidate in candidates:
        normalized = _normalize_expected_path(candidate)
        if not normalized:
            continue
        try:
            if os.path.isfile(normalized):
                normalized = os.path.dirname(normalized)
            if os.path.isdir(normalized):
                return normalized
        except OSError:
            continue
    text = " ".join(
        str(v or "")
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
        )
    )
    for match in _ABSOLUTE_APP_PATH_RE.finditer(text):
        normalized = _normalize_expected_path(match.group(1).rstrip(".,/"))
        if not normalized:
            continue
        try:
            if os.path.isfile(normalized):
                normalized = os.path.dirname(normalized)
            if os.path.isdir(normalized):
                return normalized
        except OSError:
            continue
    return ""


def _verification_inline_code_allowed(source):
    """Allow only the narrow calculator assertion form used by verifiers.

    Direct verification is intentionally not a general ``python -c`` runner.
    Imported calculator functions may be called from assertions, but the
    planner cannot add arbitrary imports, assignments, or unrelated calls.
    """
    try:
        tree = ast.parse(str(source or ""), mode="exec")
    except (SyntaxError, ValueError, TypeError):
        return False
    imported = set()
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom):
            if statement.level or statement.module != "calculator":
                return False
            for name in statement.names:
                if name.name == "*":
                    return False
                imported.add(name.asname or name.name)
        elif not isinstance(statement, ast.Assert):
            return False
    if not imported or not any(isinstance(row, ast.Assert) for row in tree.body):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in imported:
                return False
        elif isinstance(node, (ast.Attribute, ast.Lambda, ast.NamedExpr,
                               ast.Await, ast.Yield, ast.YieldFrom)):
            return False
    return True


def _verification_runtime_argv(cmd):
    """Return a shell-free, current-interpreter argv for an allowed command."""
    text = _strip_verification_cd_prefix(str(cmd or ""))
    if not text or _verification_has_unquoted_shell_control(text):
        return None
    try:
        argv = shlex.split(text, posix=os.name != "nt")
    except ValueError:
        return None
    if os.name == "nt":
        argv = [
            value[1:-1]
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\""
            else value
            for value in argv
        ]
    if len(argv) < 2:
        return None
    executable = os.path.basename(argv[0]).lower()
    if executable.endswith(".exe"):
        executable = executable[:-4]
    if not re.fullmatch(_VERIFY_PYTHON_EXE_RE, executable, re.IGNORECASE):
        return None
    argv[0] = sys.executable
    if argv[1] == "-m":
        if len(argv) < 3 or argv[2].lower() not in {
                "py_compile", "pytest", "unittest"}:
            return None
    elif argv[1] == "-c":
        if len(argv) != 3 or not _verification_inline_code_allowed(argv[2]):
            return None
    elif not argv[1].lower().endswith(".py"):
        return None
    return argv


def _direct_verification_result(task):
    commands = _verification_commands_from_task(task)
    if not commands:
        return None
    cwd = _verification_cwd_from_task(task) or None
    started = time.perf_counter()
    static_failure = _python_calculator_static_verification_failure(cwd, commands)
    if static_failure:
        elapsed = time.perf_counter() - started
        return _DirectTaskResult(
            getattr(task, "id", ""),
            answer=static_failure,
            steps_used=0,
            error=static_failure,
            elapsed=elapsed,
            tool_names=["static_python_scan"],
        )
    per_timeout = _env_int(
        "TQ_TASK_DAG_DIRECT_VERIFY_COMMAND_TIMEOUT", 120, 5)
    chunks = []
    for cmd in commands:
        runtime_argv = _verification_runtime_argv(cmd)
        if runtime_argv is None:
            elapsed = time.perf_counter() - started
            answer = f"FAIL: unsafe verification command refused\n$ {cmd}"
            return _DirectTaskResult(
                getattr(task, "id", ""),
                answer=answer,
                steps_used=len(chunks),
                error=answer,
                elapsed=elapsed,
                tool_names=["direct_verify"],
            )
        try:
            proc = subprocess.run(
                runtime_argv,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=per_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            elapsed = time.perf_counter() - started
            answer = (
                f"FAIL: verification command timed out after {per_timeout}s\n"
                f"$ {cmd}\n"
                f"{(exc.stdout or '').strip()}"
            ).strip()
            return _DirectTaskResult(
                getattr(task, "id", ""),
                answer=answer,
                steps_used=1,
                error=answer,
                elapsed=elapsed,
                tool_names=["shell_exec"],
            )
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        body = stdout
        if stderr:
            body = (body + "\n[stderr]: " + stderr).strip()
        if proc.returncode != 0:
            body = (body + f"\n[exit code: {proc.returncode}]").strip()
            elapsed = time.perf_counter() - started
            cwd_line = f"\n[cwd]: {cwd}" if cwd else ""
            answer = f"FAIL: verification command failed{cwd_line}\n$ {cmd}\n{body}".strip()
            return _DirectTaskResult(
                getattr(task, "id", ""),
                answer=answer,
                steps_used=len(chunks) + 1,
                error=answer,
                elapsed=elapsed,
                tool_names=["shell_exec"],
            )
        cwd_line = f"[cwd]: {cwd}\n" if cwd else ""
        chunks.append(f"{cwd_line}$ {cmd}\n{body or '(no output)'}")
    elapsed = time.perf_counter() - started
    answer = "PASS: deterministic verification succeeded\n\n" + "\n\n".join(chunks)
    return _DirectTaskResult(
        getattr(task, "id", ""),
        answer=answer,
        steps_used=len(commands),
        error=None,
        elapsed=elapsed,
        tool_names=["shell_exec"],
    )


def _direct_verification_peer_summary(result):
    answer = str(getattr(result, "answer", "") or "").strip()
    if not answer:
        return "deterministic verification completed"
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    if getattr(result, "error", None):
        interesting = []
        for line in lines:
            if (
                line.startswith(("FAIL:", "$ "))
                or "FAILED " in line
                or " failed" in line.lower()
                or line.startswith(("E   ", "E\t"))
            ):
                interesting.append(line)
            if len(interesting) >= 4:
                break
        detail = " | ".join(interesting or lines[:4])
        return f"deterministic verification failed: {detail}"[:500]
    return "deterministic verification passed"


def _direct_verification_repair_amendment(task, failure_reason):
    if not task or not _task_is_test(task):
        return None
    task_id = str(getattr(task, "id", "") or "")
    if "__directfix" in task_id or "__directretry" in task_id:
        return None
    commands = _verification_commands_from_task(task)
    if not commands:
        return None
    repair_root = _repair_root_from_failure_reason(failure_reason)
    if not repair_root:
        return None
    fix_id = f"{task_id}__directfix1"
    retry_id = f"{task_id}__directretry1"
    hints = _review_fix_contract_hints(task_id, failure_reason)
    protected_paths = _protected_write_paths_from_task(
        task, repair_root, failure_reason)
    repair_file = _direct_verification_repair_file(
        repair_root, commands, task, failure_reason)
    if protected_paths and not repair_file:
        log.info(
            "Direct verification repair skipped for %s: protected files named "
            "but no exact safe repair target inferred",
            task_id,
        )
        return None
    fix_description = (
        "Direct verification failed. Inspect the project files, then edit the "
        "smallest set of files needed to make the verification command pass. "
        "Do not weaken tests to hide implementation defects. Use filesystem "
        "tools only; do not run shell commands for this repair.\n\n"
        f"Failure:\n{str(failure_reason or '')[:2000]}\n\n"
        f"Target project root: {repair_root}\n"
        "Only repair files inside that project root."
    )
    if protected_paths:
        fix_description += (
            "\n\nProtected files from the original request:\n"
            + "\n".join(f"- {path}" for path in protected_paths[:8])
            + "\nDo not edit protected files."
        )
    if hints:
        fix_description += "\n\n" + hints
    if repair_file:
        if os.path.basename(str(repair_file)).lower() == "calculator.py":
            fix_description += (
                "\n\nPython calculator repair target:\n"
                f"- Edit this file first: {repair_file}\n"
                "- Read at most calculator.py and test_calculator.py before editing.\n"
                "- You must call edit_file or write_file on calculator.py before final answer."
            )
        else:
            fix_description += (
                "\n\nExact verification repair target:\n"
                f"- Edit this file: {repair_file}\n"
                "- Repair the file that the failed verification command executed.\n"
                "- You must call edit_file or write_file on this exact file before final answer."
            )
    retry_description = (
        "Re-run deterministic verification after the repair.\n\n"
        f"Target project root: {repair_root}\n\n"
        "Run these commands exactly:\n"
        + "\n".join(f"- {cmd}" for cmd in commands)
    )
    base_config = getattr(task, "agent_config", None) or {}
    fix_config = _inherit_route_config(base_config, {
        "task_type": "implement",
        "profile_name": "coder-worker",
        "max_steps": _env_int("TQ_DIRECT_VERIFY_FIX_MAX_STEPS", 18, 6),
        "tool_categories": ["filesystem"],
        "tool_filter_floor": list(_REVIEW_FIX_TOOL_FLOOR),
        "output_path": repair_file or repair_root,
        "allowed_write_paths": [repair_file] if repair_file else [repair_root],
        "artifact_root": repair_root,
    })
    if repair_file:
        fix_config["expected_write_paths"] = [repair_file]
    retry_config = dict(base_config)
    retry_config.update({
        "task_type": "test",
        "profile_name": retry_config.get("profile_name") or "coder-worker",
        "artifact_root": repair_root,
        "output_path": repair_root,
    })
    return [
        Task(
            fix_id,
            f"Fix failed verification from {task_id}",
            fix_description,
            agent_config=fix_config,
        ),
        Task(
            retry_id,
            f"Retry verification for {task_id}",
            retry_description,
            depends_on=[fix_id],
            agent_config=retry_config,
        ),
    ]


class Task:
    """A single unit of work in a task DAG."""
    __slots__ = ("id", "title", "description", "depends_on", "status",
                 "result", "error", "agent_config", "_dispatch_time",
                 "_missing_artifact_retry_used", "_expected_artifact_snapshot",
                 "_allowed_artifact_snapshot")

    def __init__(self, id, title, description, depends_on=None, agent_config=None):
        self.id = id
        self.title = title
        self.description = description
        self.depends_on = depends_on or []
        self.status = "ready" if not self.depends_on else "pending"
        self.result = None
        self.error = None
        self.agent_config = agent_config or {}
        self._missing_artifact_retry_used = False
        self._expected_artifact_snapshot = {}
        self._allowed_artifact_snapshot = {}

    def to_dict(self):
        return {
            "id": self.id, "title": self.title, "description": self.description,
            "depends_on": self.depends_on, "status": self.status,
            "result": self.result, "error": self.error,
            "agent_config": self.agent_config,
        }


class TaskGraphError(ValueError):
    """Raised when add() / add_batch() is handed a malformed DAG."""


def _validate_graph(incoming_tasks, existing_ids):
    """Reject duplicate IDs, unknown dependencies, and cycles up front.

    (bug: malformed plans degraded into "possible deadlock" warnings —
    audit 2026-04-19. A cycle or missing-dep now fails fast with a
    structural error; callers see a 400-shaped message instead of a
    partial run + surrender log line.)
    """
    # Duplicate IDs within the batch or against existing IDs.
    seen = set()
    for t in incoming_tasks:
        if not getattr(t, "id", None):
            raise TaskGraphError("task is missing an 'id'")
        if t.id in seen:
            raise TaskGraphError(f"duplicate task id in batch: {t.id!r}")
        if t.id in existing_ids:
            raise TaskGraphError(f"task id already in queue: {t.id!r}")
        seen.add(t.id)

    # Known-node set = everything that will exist after add completes.
    known = set(existing_ids) | seen

    # Missing dependency references.
    for t in incoming_tasks:
        for dep in (t.depends_on or []):
            if dep not in known:
                raise TaskGraphError(
                    f"task {t.id!r} depends on unknown task {dep!r}")

    # Cycle detection over the combined graph. Only validate within the
    # incoming batch — existing tasks were already validated when added.
    adj = {t.id: list(t.depends_on or []) for t in incoming_tasks}
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {tid: WHITE for tid in adj}

    # ORCH-2: iterative 3-color DFS. The previous recursive _visit could blow
    # Python's recursion limit on a long linear chain from an untrusted
    # model-generated plan (t1<-t2<-...<-tN), turning a malformed plan into a
    # RecursionError instead of a clean TaskGraphError. An explicit stack has
    # no such bound.
    for root in list(adj.keys()):
        if color[root] != WHITE:
            continue
        # Stack frames are (node, iterator-over-its-deps).
        stack = [(root, iter(adj.get(root, ())))]
        color[root] = GRAY
        while stack:
            node, deps = stack[-1]
            advanced = False
            for dep in deps:
                if dep not in adj:
                    continue  # dep lives in existing_ids (already closed)
                if color[dep] == GRAY:
                    raise TaskGraphError(
                        f"dependency cycle detected involving {node!r} -> {dep!r}")
                if color[dep] == WHITE:
                    color[dep] = GRAY
                    stack.append((dep, iter(adj.get(dep, ()))))
                    advanced = True
                    break
            if not advanced:
                color[node] = BLACK
                stack.pop()


class TaskQueue:
    """Dependency-aware task queue with cascade failure."""

    def __init__(self):
        self._tasks = {}  # id -> Task
        self._lock = threading.Lock()

    def add(self, task):
        """Add a task. Status is 'ready' if no deps, else 'pending'.

        Raises ``TaskGraphError`` on duplicate id, unknown dependency, or
        self-loop (which is a cycle of length 1). Multi-node cycles can
        only form via ``add_batch`` since a single add() can only
        reference already-queued dependencies."""
        with self._lock:
            _validate_graph([task], set(self._tasks.keys()))
            self._tasks[task.id] = task
            # Re-evaluate status based on current queue state
            if task.depends_on:
                all_done = all(
                    self._tasks.get(dep_id) and self._tasks[dep_id].status == "completed"
                    for dep_id in task.depends_on
                )
                task.status = "ready" if all_done else "pending"
            else:
                task.status = "ready"
        log.debug("Task added: %s (%s) status=%s deps=%s", task.id, task.title, task.status, task.depends_on)

    def add_batch(self, tasks):
        """Add multiple tasks, then resolve initial readiness.

        Validates the full batch as a DAG before inserting any of them
        (all-or-nothing) so partial insertion can't leave the queue
        holding a structurally broken graph."""
        with self._lock:
            _validate_graph(tasks, set(self._tasks.keys()))
            for task in tasks:
                self._tasks[task.id] = task
            # Resolve readiness for all
            for task in tasks:
                if task.depends_on:
                    all_done = all(
                        self._tasks.get(dep_id) and self._tasks[dep_id].status == "completed"
                        for dep_id in task.depends_on
                    )
                    task.status = "ready" if all_done else "pending"
                else:
                    task.status = "ready"

    def complete(self, task_id, result):
        """Mark task completed, store result, unblock dependents."""
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                log.warning("complete() called for unknown task: %s", task_id)
                return
            if task.status == "cancelled":
                # CO-6: a cascade cancelled this task while its future was in
                # flight — discard the now-stale result and do NOT unblock
                # dependents (the cancellation must win the race).
                log.info("complete() ignored for cascade-cancelled task: %s", task_id)
                return
            task.status = "completed"
            task.result = result
            log.info("Task completed: %s (%s)", task_id, task.title)
            self._unblock_dependents(task_id)

    def fail(self, task_id, error):
        """Mark task failed, cascade to dependents."""
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            if task.status == "cancelled":
                # CO-6: cascade already cancelled this task mid-flight; keep the
                # cancelled status (a late failure shouldn't re-cascade).
                log.info("fail() ignored for cascade-cancelled task: %s", task_id)
                return
            task.status = "failed"
            task.error = error
            log.error("Task failed: %s (%s): %s", task_id, task.title, error)
            self._cascade_failure(task_id)

    def status_snapshot(self):
        """GO-1: a point-in-time progress ledger for the adaptive re-plan hook —
        ``{task_id: {"status", "title", "task_type", "error"}}`` so a callback
        can see WHICH tasks completed/failed/are-pending (not just counts) and
        decide how to amend the remaining DAG."""
        with self._lock:
            return {
                tid: {
                    "status": getattr(t, "status", None),
                    "title": getattr(t, "title", ""),
                    "description": getattr(t, "description", ""),
                    "depends_on": list(getattr(t, "depends_on", []) or []),
                    "result": getattr(t, "result", None),
                    "task_type": (getattr(t, "agent_config", None) or {}).get("task_type", ""),
                    "error": getattr(t, "error", None),
                    "agent_config": dict(getattr(t, "agent_config", None) or {}),
                }
                for tid, t in self._tasks.items()
            }

    def amend(self, new_tasks=None, cancel_ids=None):
        """GO-1: amend a RUNNING DAG — add validated new tasks and/or cancel
        not-yet-terminal tasks by id. This is the seam an orchestrator's
        adaptive re-plan uses between executor rounds to extend or prune the
        plan in response to the live progress ledger.

        New tasks are validated as a DAG against the current queue
        (``add_batch`` rejects cycles / duplicate ids / unknown deps before any
        insertion — all-or-nothing). Cancelling a pending/ready/running task
        also cascades to its dependents (reusing CO-6's cascade). Returns
        ``(added_ids, cancelled_ids)``."""
        new_tasks = list(new_tasks or [])
        added = []
        if new_tasks:
            self.add_batch(new_tasks)  # validates + inserts (raises on bad graph)
            added = [t.id for t in new_tasks]
        cancelled = []
        with self._lock:
            for tid in (cancel_ids or []):
                t = self._tasks.get(tid)
                if t is not None and t.status in ("pending", "ready", "running"):
                    t.status = "cancelled"
                    t.error = "cancelled by adaptive re-plan"
                    cancelled.append(tid)
                    self._cascade_failure(tid)  # called under lock, per contract
        if added or cancelled:
            log.info("TaskQueue.amend: +%d task(s) %s, cancelled %d %s",
                     len(added), added, len(cancelled), cancelled)
        return added, cancelled

    def get_ready(self, limit=None):
        """Atomically get ready tasks and set them to running.

        When ``limit`` is provided, only that many ready tasks are dispatched;
        the rest stay ready for the next executor round. This keeps large
        model-generated DAGs from publishing/running a whole file tree at once
        when the pool has a smaller concurrency budget.
        """
        with self._lock:
            ready = [t for t in self._tasks.values() if t.status == "ready"]
            if limit is not None:
                try:
                    limit = int(limit)
                except (TypeError, ValueError):
                    limit = None
                if limit is not None and limit <= 0:
                    return []
            if limit is not None and len(ready) > limit:
                ready = ready[:limit]
            for t in ready:
                t.status = "running"
        if ready:
            log.info("Tasks dispatched: %s", [t.id for t in ready])
        return ready

    def requeue(self, tasks):
        """Return tasks that were marked 'running' by get_ready but NOT actually
        dispatched (CO-1 write-conflict deferral) back to 'ready' so a later
        round can pick them up. Only flips running->ready; never resurrects a
        terminal task."""
        if not tasks:
            return
        with self._lock:
            for t in tasks:
                cur = self._tasks.get(getattr(t, "id", None))
                if cur is not None and cur.status == "running":
                    cur.status = "ready"

    def is_done(self):
        """True if no tasks are pending, ready, or running."""
        with self._lock:
            return all(t.status in ("completed", "failed", "cancelled")
                       for t in self._tasks.values())

    def summary(self):
        """Markdown status table for orchestrator context."""
        with self._lock:
            tasks = list(self._tasks.values())
        if not tasks:
            return "No tasks."
        lines = ["| ID | Title | Status | Result |", "|-----|-------|--------|--------|"]
        for t in tasks:
            preview = ""
            if t.result:
                preview = t.result[:100].replace("|", "\\|").replace("\n", " ")
            elif t.error:
                preview = f"ERROR: {t.error[:80]}"
            lines.append(f"| {t.id} | {t.title} | {t.status} | {preview} |")
        return "\n".join(lines)

    def all_results(self):
        """Return all tasks as dicts."""
        with self._lock:
            return [t.to_dict() for t in self._tasks.values()]

    def get_task(self, task_id):
        """Get a task by ID."""
        with self._lock:
            task = self._tasks.get(task_id)
            return task.to_dict() if task else None

    def get_summary_snapshot(self):
        """Return a snapshot of task states for middleware/logging."""
        with self._lock:
            completed = [t.to_dict() for t in self._tasks.values() if t.status == "completed"]
            total = len(self._tasks)
        return completed, total

    def cancel_unfinished(self, reason):
        """Mark pending, ready, and running tasks as cancelled."""
        count = 0
        with self._lock:
            for task in self._tasks.values():
                if task.status in ("pending", "ready", "running"):
                    task.status = "cancelled"
                    task.error = reason
                    count += 1
        return count

    def get_stalled_tasks(self, timeout):
        """Return IDs of tasks stuck in 'running' beyond timeout seconds."""
        now = time.perf_counter()
        stalled = []
        with self._lock:
            for task in self._tasks.values():
                if task.status == "running":
                    dispatch_time = getattr(task, '_dispatch_time', None)
                    if dispatch_time and (now - dispatch_time) > timeout:
                        stalled.append(task.id)
        return stalled

    def _unblock_dependents(self, completed_id):
        """Check if any pending tasks can now become ready. Called under lock."""
        for task in self._tasks.values():
            if task.status == "pending" and completed_id in task.depends_on:
                all_done = all(
                    self._tasks.get(dep_id) and self._tasks[dep_id].status == "completed"
                    for dep_id in task.depends_on
                )
                if all_done:
                    task.status = "ready"
                    log.info("Task unblocked: %s (%s)", task.id, task.title)

    def _cascade_failure(self, failed_id):
        """BFS: cancel all tasks that transitively depend on the failed task. Called under lock."""
        queue = collections.deque([failed_id])
        visited = set()
        while queue:
            current = queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            for task in self._tasks.values():
                # CO-6: also cancel an already-RUNNING dependent — once its
                # dependency failed, its in-flight work is on invalid premises;
                # marking it cancelled discards its (now-stale) result and stops
                # it unblocking further tasks. complete()/fail() below refuse to
                # overwrite a 'cancelled' status, so a late-arriving future can't
                # resurrect it.
                if current in task.depends_on and task.status in (
                        "pending", "ready", "running"):
                    was_running = task.status == "running"
                    task.status = "cancelled"
                    task.error = f"dependency failed: {failed_id}"
                    log.warning("Task cancelled (cascade%s): %s (%s)",
                                "/was-running" if was_running else "",
                                task.id, task.title)
                    queue.append(task.id)


_REVIEW_TASK_TYPES = {"review", "verify", "verification", "audit"}
_IMPLEMENTATION_TASK_TYPES = {
    "implement",
    "create",
    "write",
    "edit",
    "modify",
    "update",
    "repair",
    "fix",
}
_ROUTE_CONFIG_KEYS = (
    "port",
    "port_explicit",
    "endpoint",
    "base_url",
    "route_model",
    "route_endpoint",
    "route_name",
    "model_tier",
    "model",
    "required_capabilities",
    "tool_format",
    "system_prompt",
)
_REVIEW_FIX_TOOL_FLOOR = [
    "read_file",
    "list_directory",
    "grep_files",
    "write_file",
    "write_files",
    "edit_file",
]
_READONLY_TEST_TOOL_FLOOR = [
    "read_file",
    "list_directory",
    "grep_files",
    "file_hash",
]
_TEST_TOOL_FILTER_FLOOR = [
    # Backends are alternatives, not four simultaneous requirements.
    "shell_exec",
    "read_file",
    "list_directory",
    "grep_files",
    "file_hash",
]


def _inherit_route_config(source, target):
    for key in _ROUTE_CONFIG_KEYS:
        value = (source or {}).get(key)
        if value is not None and value != "":
            target.setdefault(key, value)
    return target


def _default_worker_model_tier(profile_name="", task_type=""):
    profile = str(profile_name or "").strip().lower()
    task = str(task_type or "").strip().lower()
    if profile == "coder-worker" or task in {
        "implement", "implementation", "build", "edit", "repair", "fix",
    }:
        return "worker"
    if profile in {"code-reviewer", "test-engineer"} or task in {
        "review", "audit", "test", "tests", "testing", "verify", "verification",
    }:
        return "worker"
    return ""


def _repair_root_from_failure_reason(reason):
    text = str(reason or "")
    patterns = (
        r'(?i)\bcd\s+/d\s+"([^"]+)"',
        r"(?i)\bcd\s+'([^']+)'",
        r"(?i)\btarget project root:\s*([^\s\r\n]+)",
        r"(?i)\[cwd\]:\s*([^\r\n]+)",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        root = match.group(1).strip().strip('"').strip("'")
        if root:
            return root
    return ""


_REPAIR_EXACT_FILE_EXTS = (
    "html|css|js|mjs|md|json|csv|txt|py|yaml|yml|toml"
)
_REPAIR_EXACT_FILE_NAME_RE = re.compile(
    rf"(?i)(?<![\w.-])([A-Za-z0-9_.-]+\.({_REPAIR_EXACT_FILE_EXTS}))(?![\w.-])"
)
_REPAIR_EXACT_PATH_RE = re.compile(
    rf"(?i)([A-Za-z]:[\\/][^\s`'\"<>|]+?\.({_REPAIR_EXACT_FILE_EXTS})|"
    rf"/(?:opt|mnt|home|tmp)/[^\s`'\"<>|]+?\.({_REPAIR_EXACT_FILE_EXTS}))"
)


def _repair_exact_files_from_summary(reason, summary, repair_root="", base_config=None):
    """Infer concrete files a review-fix worker may edit.

    Review failures often say what is broken with short names like
    ``index.html`` and ``app.js``. Weak local models then refuse to repair
    unless the fix task includes exact paths. Use the failed review text plus
    completed task evidence to pass those exact paths forward.
    """
    reason_text = str(reason or "")
    if repair_root and re.search(
        r"(?i)\bverification command failed\b|\b(pytest|py_compile|unittest)\b",
        reason_text,
    ):
        return []
    wanted = []
    for match in _REPAIR_EXACT_FILE_NAME_RE.finditer(reason_text):
        name = match.group(1)
        if name.lower() not in {n.lower() for n in wanted}:
            wanted.append(name)
    haystacks = [reason_text]
    for result in (summary or {}).get("results") or []:
        if not isinstance(result, dict):
            continue
        haystacks.append(str(result.get("answer") or ""))
        haystacks.append(str(result.get("error") or ""))
    for info in ((summary or {}).get("tasks") or {}).values():
        if not isinstance(info, dict):
            continue
        haystacks.append(str(info.get("result") or ""))
        haystacks.append(str(info.get("description") or ""))
        haystacks.append(str(info.get("error") or ""))
        cfg = info.get("agent_config") or {}
        for key in ("output_path", "artifact_root"):
            haystacks.append(str(cfg.get(key) or ""))
        for key in ("allowed_write_paths", "expected_write_paths"):
            for path in cfg.get(key) or []:
                haystacks.append(str(path or ""))
    cfg = base_config or {}
    for key in ("output_path", "artifact_root"):
        haystacks.append(str(cfg.get(key) or ""))
    for key in ("allowed_write_paths", "expected_write_paths"):
        for path in cfg.get(key) or []:
            haystacks.append(str(path or ""))

    out = []
    seen = set()
    wanted_lowers = {name.lower() for name in wanted}

    def add(path):
        path = str(path or "").strip().strip("`'\"").rstrip(".,;:)")
        if not path:
            return
        base = os.path.basename(path.replace("\\", "/")).lower()
        if wanted_lowers and base not in wanted_lowers:
            return
        if not wanted_lowers and not re.search(
            rf"(?i)\.({_REPAIR_EXACT_FILE_EXTS})$", base
        ):
            return
        key = path.lower()
        if key in seen:
            return
        seen.add(key)
        out.append(path)

    if wanted_lowers:
        for text in haystacks:
            for match in _REPAIR_EXACT_PATH_RE.finditer(str(text or "")):
                add(match.group(1))
    else:
        for info in ((summary or {}).get("tasks") or {}).values():
            if not isinstance(info, dict):
                continue
            if str(info.get("status") or "") != "completed":
                continue
            if _ledger_task_is_review(info):
                continue
            cfg = info.get("agent_config") or {}
            add(cfg.get("output_path") or "")
            for key in ("expected_write_paths", "allowed_write_paths"):
                for path in cfg.get(key) or []:
                    add(path)

    if repair_root and wanted_lowers:
        for name in wanted:
            add(os.path.join(str(repair_root), name))

    return out[:8]


def _review_repair_scope_root_from_config(cfg):
    cfg = cfg or {}
    for key in ("artifact_root", "project_root", "workspace_root"):
        value = str(cfg.get(key) or "").strip()
        if value:
            return os.path.realpath(value).replace("\\", "/")
    paths = []
    for key in ("allowed_write_paths", "expected_write_paths"):
        for raw in cfg.get(key) or []:
            value = str(raw or "").strip()
            if not value:
                continue
            normalized = os.path.realpath(value).replace("\\", "/")
            if re.search(rf"(?i)\.({_REPAIR_EXACT_FILE_EXTS})$", normalized):
                normalized = os.path.dirname(normalized)
            paths.append(normalized)
    if not paths:
        return ""
    try:
        return os.path.commonpath(paths).replace("\\", "/")
    except (OSError, ValueError):
        return ""


def _filter_repair_paths_inside_scope(paths, scope_root):
    if not scope_root:
        return list(paths or [])
    kept = []
    seen = set()
    for path in paths or []:
        if _path_inside_root(path, scope_root):
            key = os.path.realpath(str(path)).replace("\\", "/").lower()
            if key in seen:
                continue
            seen.add(key)
            kept.append(path)
        else:
            log.warning(
                "Review repair ignored out-of-scope path from review text: %s "
                "(scope=%s)",
                path,
                scope_root,
            )
    return kept


_PROTECTED_WRITE_SEGMENT_RE = re.compile(
    r"(?i)\b(?:do\s+not|don't|never|avoid|forbid)\b"
    r"[^.:\n;]{0,100}\b(?:modify|edit|change|write|touch|alter|rewrite)\b"
    r"|\bleave\b[^.:\n;]{0,120}\b(?:unchanged|byte-for-byte)\b"
)
_PROTECTED_FILE_REF_RE = re.compile(
    rf"(?i)(?<![/\w.-])"
    rf"((?:[A-Za-z0-9_.-]+[\\/]){{0,8}}[A-Za-z0-9_.-]+"
    rf"\.(?:{_REPAIR_EXACT_FILE_EXTS}))"
    r"(?![/\w-]|\.(?=[A-Za-z0-9_]))"
)


def _path_inside_root(path, root):
    if not path or not root:
        return False
    try:
        normalized_path = os.path.realpath(str(path)).replace("\\", "/")
        normalized_root = os.path.realpath(str(root)).replace("\\", "/")
        common = os.path.commonpath([normalized_root, normalized_path]).replace("\\", "/")
        return common == normalized_root
    except (OSError, ValueError):
        return False


def _project_file_path_from_ref(raw, repair_root):
    raw = str(raw or "").strip().strip("`'\"").rstrip(".,;:)")
    if not raw:
        return ""
    is_absolute = (
        bool(re.match(r"(?i)^[A-Za-z]:[\\/]", raw))
        or raw.startswith(("/", "\\"))
    )
    normalized = ""
    if repair_root and not is_absolute:
        normalized = os.path.realpath(
            os.path.join(str(repair_root), raw.replace("\\", os.sep).replace("/", os.sep))
        ).replace("\\", "/")
    else:
        normalized = _normalize_expected_path(raw)
        if not normalized and repair_root:
            normalized = os.path.realpath(raw).replace("\\", "/")
    if repair_root and not _path_inside_root(normalized, repair_root):
        return ""
    if not re.search(rf"(?i)\.({_REPAIR_EXACT_FILE_EXTS})$", normalized or ""):
        return ""
    return normalized


def _protected_write_paths_from_task(task, repair_root, failure_reason=""):
    cfg = getattr(task, "agent_config", None) or {}
    protected = []
    seen = set()

    def add(raw):
        path = _project_file_path_from_ref(raw, repair_root)
        if not path:
            return
        key = os.path.realpath(path).replace("\\", "/").lower()
        if key in seen:
            return
        seen.add(key)
        protected.append(path)

    configured = cfg.get("protected_write_paths") or cfg.get("forbidden_write_paths") or []
    if isinstance(configured, str):
        configured = [configured]
    for raw in configured if isinstance(configured, (list, tuple, set)) else []:
        add(raw)

    text = "\n".join(
        str(v or "")
        for v in (
            getattr(task, "title", ""),
            getattr(task, "description", ""),
            failure_reason,
        )
    )
    segments = re.split(r"(?<=[.!?])\s+|\n+", text)
    for segment in segments:
        match = _PROTECTED_WRITE_SEGMENT_RE.search(segment)
        if not match:
            continue
        protected_part = segment[match.start():]
        for absolute in _REPAIR_EXACT_PATH_RE.finditer(protected_part):
            add(absolute.group(1))
        for ref in _PROTECTED_FILE_REF_RE.finditer(protected_part):
            add(ref.group(1))
    return protected


def _task_artifact_root_for_protected_paths(task, candidate_paths=None):
    cfg = getattr(task, "agent_config", None) or {}
    for key in ("artifact_root", "project_root", "workspace_root"):
        root = _normalize_expected_path(cfg.get(key) or "")
        if root:
            return root
    paths = [
        _normalize_expected_path(path)
        for path in (candidate_paths or [])
    ]
    paths = [path for path in paths if path]
    if not paths:
        return ""
    dirs = [os.path.dirname(path) for path in paths]
    try:
        root = os.path.commonpath(dirs)
    except ValueError:
        root = dirs[0]
    if os.path.basename(root).lower() in {
        "tests", "test", "pages", "styles", "scripts", "data", "assets",
    }:
        root = os.path.dirname(root)
    return root


def _task_dispatch_protected_write_paths(task, candidate_paths=None):
    root = _task_artifact_root_for_protected_paths(task, candidate_paths)
    if not root:
        return []
    return _protected_write_paths_from_task(task, root)


def _path_is_protected_write_target(path, protected_paths):
    if not path or not protected_paths:
        return False
    try:
        normalized = os.path.realpath(str(path)).replace("\\", "/").lower()
    except OSError:
        normalized = str(path).replace("\\", "/").lower()
    for protected in protected_paths:
        try:
            protected_norm = os.path.realpath(str(protected)).replace("\\", "/").lower()
        except OSError:
            protected_norm = str(protected).replace("\\", "/").lower()
        if normalized == protected_norm:
            return True
    return False


def _verification_script_path_from_command(cmd, repair_root):
    match = _VERIFY_PYTHON_SCRIPT_COMMAND_RE.match(str(cmd or ""))
    if not match:
        return ""
    script = match.group("script").strip().strip("'\"")
    return _project_file_path_from_ref(script, repair_root)


def _direct_verification_config_repair_files(task, repair_root):
    cfg = getattr(task, "agent_config", None) or {}
    raw_paths = []
    for key in ("expected_write_paths", "allowed_write_paths"):
        value = cfg.get(key) or []
        if isinstance(value, str):
            value = [value]
        if isinstance(value, (list, tuple, set)):
            raw_paths.extend(value)
    raw_paths.append(cfg.get("output_path") or "")

    files = []
    seen = set()
    for raw in raw_paths:
        path = _project_file_path_from_ref(raw, repair_root)
        if not path:
            continue
        key = path.lower()
        if key in seen:
            continue
        seen.add(key)
        files.append(path)
    return files


def _direct_verification_repair_file(repair_root, commands, task, failure_reason):
    protected_paths = _protected_write_paths_from_task(
        task, repair_root, failure_reason)

    for cmd in commands or []:
        script_path = _verification_script_path_from_command(cmd, repair_root)
        if not script_path:
            continue
        name = os.path.basename(script_path).lower()
        if name.startswith("test_") or "test" in name:
            continue
        if _path_is_protected_write_target(script_path, protected_paths):
            continue
        return script_path

    for path in _direct_verification_config_repair_files(task, repair_root):
        name = os.path.basename(path).lower()
        if name.startswith("test_") or "test" in name:
            continue
        if _path_is_protected_write_target(path, protected_paths):
            continue
        return path

    repair_file = _pycalc_package_repair_file(repair_root, failure_reason, task)
    if repair_file and _path_is_protected_write_target(repair_file, protected_paths):
        return ""
    if repair_file:
        return repair_file

    repair_file = _python_calculator_repair_file(repair_root, failure_reason, task)
    if repair_file and _path_is_protected_write_target(repair_file, protected_paths):
        return ""
    return repair_file


def _pycalc_package_repair_file(repair_root, reason, task=None):
    if not repair_root:
        return ""
    candidate = os.path.join(str(repair_root), "pycalc", "core.py")
    if not os.path.isfile(candidate):
        return ""
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v or "")
        for v in (
            repair_root,
            reason,
            getattr(task, "id", "") if task is not None else "",
            getattr(task, "title", "") if task is not None else "",
            getattr(task, "description", "") if task is not None else "",
            cfg.get("artifact_root", ""),
            cfg.get("output_path", ""),
        )
    ).replace("\\", "/")
    if re.search(r"(?i)\bpycalc/core\.py\b", text):
        return candidate
    if re.search(
        r"(?i)cannot import name ['\"]?"
        r"(?:add|subtract|multiply|divide|tokenize|evaluate)['\"]?"
        r"\s+from ['\"]pycalc\.core['\"]",
        text,
    ):
        return candidate
    if re.search(r"(?i)\b(from\s+pycalc\.core|pycalc\.core)\b", text) and re.search(
        r"(?i)\b(modulo|\^|exponent|tokenize|arithmetic|parser)\b",
        text,
    ):
        return candidate
    return ""


def _python_calculator_repair_file(repair_root, reason, task=None):
    if not repair_root:
        return ""
    candidate = os.path.join(str(repair_root), "calculator.py")
    if not os.path.isfile(candidate):
        return ""
    cfg = getattr(task, "agent_config", None) or {}
    text = " ".join(
        str(v or "")
        for v in (
            repair_root,
            reason,
            getattr(task, "id", "") if task is not None else "",
            getattr(task, "title", "") if task is not None else "",
            getattr(task, "description", "") if task is not None else "",
            cfg.get("artifact_root", ""),
            cfg.get("output_path", ""),
        )
    )
    if re.search(
        r"(?i)\b(python_calculator_app|calculator\.py|test_calculator\.py)\b",
        text,
    ):
        return candidate
    sibling_test = os.path.join(str(repair_root), "test_calculator.py")
    if os.path.isfile(sibling_test):
        return candidate
    if re.search(
        r"(?i)\b(test_\w*calculator|test_leading_plus\w*|"
        r"evaluate_expression|percent|sqrt|divide|ValueError|"
        r"malformed|extra tokens|mismatched parentheses)\b",
        text,
    ):
        return candidate
    return ""


def _review_fix_contract_hints(root, reason):
    text = f"{root} {reason}"
    hints = []
    if re.search(r"(?i)\b(python_calculator_app|calculator\.py|test_calculator\.py)\b", text):
        hints.append(
            "Python calculator contract reminders:\n"
            "- Fix the implementation when unit tests expose broken arithmetic or parsing; do not weaken tests to hide defects.\n"
            "- If using `re.Pattern.match(text, pos)`, do not anchor the number pattern with `^`; the parser must read numbers after operators, spaces, and parentheses.\n"
            "- Whitespace around binary operators is valid: `2 + 3`, `2+3`, and `2 + 3 ^ 2` must parse equivalently. Do not decide whether a number is valid by checking only the immediately previous raw character, because that breaks after spaces.\n"
            "- Leading, trailing, and repeated whitespace must be ignored. `  2   +   3  ` must evaluate to 5; tokenizers must not fail on trailing spaces after the final token.\n"
            "- Prefer unsigned numeric tokens and parser-level unary minus. Do not rely on signed-number tokens to distinguish binary plus from forbidden unary plus.\n"
            "- A manual character scanner is preferred for this tokenizer. If regular expressions are used, avoid module-level `re.match()` with offsets entirely; compile the pattern first.\n"
            "- Use this parser shape: expression handles `+` and `-`; term handles `*`, `/`, and `%`; power handles `^`; unary handles only unary `-`; primary handles numbers, `sqrt(...)`, and parentheses.\n"
            "- Every successful primary branch must consume its token(s) before returning. If converting a numeric token with `float(token)`, call `advance()` first.\n"
            "- The calculator app contract includes `^` for power, `%` as a binary percent-of operator, and `sqrt(...)` in expression evaluation.\n"
            "- `sqrt(9)` must parse as a function call, not as an identifier followed by an unexpected parenthesis.\n"
            "- With the requested precedence, `2 + 3 ^ 2 * (4 - 1)` evaluates to 29, not 19.\n"
            "- Do not add or test a separate `modulo` operation for this app; `%` is the percent-of operator in this contract.\n"
            "- Expose `evaluate_expression(expr)` as the main expression parser function and keep `evaluate(expr)` as a compatibility alias.\n"
            "- `divide(a, 0)` should raise built-in `ZeroDivisionError`; the CLI should turn normal input mistakes into clear errors without tracebacks.\n"
            "- Reject leading `+`, trailing operators, adjacent numbers, extra tokens, empty input, invalid characters, and mismatched parentheses.\n"
            "- Keep the calculator importable, expose pure arithmetic functions, preserve the argparse CLI under `if __name__ == \"__main__\":`, and document `python test_calculator.py` in README.md.\n"
            "- Use ASCII in generated source and documentation unless the task explicitly asks otherwise."
        )
    if re.search(r"(?i)\b(auto-verify-python-artifacts|pycalc|tests/test_core\.py)\b", text):
        hints.append(
            "Python package contract reminders:\n"
            "- Fix the implementation when tests expose broken arithmetic; do not weaken tests to hide defects.\n"
            "- `tokenize(\"2 + 3\")` must return the string-token list `[\"2\", \"+\", \"3\"]`, not a generator and not typed token tuples; do not use `yield` or token-type constants for tokenizer output.\n"
            "- `tokenize(\"\")` must return `[]`, while `evaluate(\"\")` must reject empty input.\n"
            "- The tokenizer must include `/` as a raw operator token; `tokenize(\"10 - 4 / 2\")` must return `[\"10\", \"-\", \"4\", \"/\", \"2\"]`.\n"
            "- Division must be parsed by the term parser; `evaluate(\"10 - 4 / 2\")` must return `8`, and `evaluate(\"1 / 0\")` must raise `ZeroDivisionError`.\n"
            "- Do not create custom replacement exceptions such as `ValueErr`; use Python's built-in `ValueError` and `ZeroDivisionError`.\n"
            "- Tests must use Python's built-in `ValueError` and `ZeroDivisionError`; never import them from `pycalc.core`.\n"
            "- A division-by-zero test must expect `ZeroDivisionError`, not `ValueError`.\n"
            "- Preserve the public API exported by `pycalc/core.py`: `add`, `subtract`, `multiply`, `divide`, `tokenize`, and `evaluate`.\n"
            "- For this pycalc package, `%` is normal modulo/remainder: `evaluate(\"10 % 3\") == 1`. Do not implement percent-of semantics and do not add a `percent()` helper.\n"
            "- For `pycalc/core.py`, a simple recursive-descent parser is enough: parse expression for `+`/`-`, term for `*`, `/`, and `%`, power for right-associative `^`, and factor for numbers, parentheses, and recursive unary `-`.\n"
            "- `evaluate(\"2 ^ 3\")` must return `8`, and `evaluate(\"2 ^ 3 ^ 2\")` must return `512`.\n"
            "- Binary `+` and `-` between operands are valid operators. Only leading/unary plus such as `+3` is invalid.\n"
            "- Unary minus must work at the start, after `(`, and after another operator; nested unary minus like `--3` must evaluate to `3`.\n"
            "- Do not reject `2 + -3` or `2 + -3 * 4` as adjacent operators; a `-` after another operator is unary minus, while `+`, `*`, and `/` there remain invalid.\n"
            "- `tests/test_core.py` should import the CLI as `from pycalc import cli` or `from pycalc.cli import main`; do not call `pycalc.core.cli`.\n"
            "- `cli.main([\"2 + 3\"])` returns `0` and prints the result; `cli.main([\"2 +\"])` returns nonzero without raising.\n"
            "- In `cli.main(argv=None)`, use `sys.argv[1:]` only when `argv is None`; a supplied `argv` like `[\"2 + 3\"]` is already the argument list and should not skip index 0."
        )
    return "\n\n".join(hints)


def _ledger_task_is_review(info):
    """True if a status_snapshot ledger entry looks like a review/verify task."""
    info = info or {}
    ttype = str(info.get("task_type") or "").strip().lower()
    cfg = info.get("agent_config") or {}
    cfg_type = str(cfg.get("task_type") or "").strip().lower()
    if ttype in _IMPLEMENTATION_TASK_TYPES or cfg_type in _IMPLEMENTATION_TASK_TYPES:
        return False
    if ttype in _REVIEW_TASK_TYPES:
        return True
    if cfg_type in _REVIEW_TASK_TYPES:
        return True
    title = str(info.get("title") or "").lower()
    return any(w in title for w in ("review", "audit", "verify"))


def _review_failure_is_harness_blocker(reason):
    """True when a failed review reflects harness routing, not artifact defects."""
    text = str(reason or "")
    if not text.strip():
        return False
    if re.search(
        r"(?i)\b("
        r"cannot use required tool\(s\)|"
        r"profile\s+['\"][^'\"]+['\"]\s+cannot use required tool|"
        r"blocked before spawn|"
        r"unknown tool|"
        r"tool not found|"
        r"no such tool|"
        r"permission evaluator|"
        r"requires confirmation but HITL is disabled"
        r")\b",
        text,
    ):
        return True
    if re.search(r"(?i)\bblocked by policy\b", text) and not re.search(
        r"(?i)\b(write rejected|outside this request|outside this task|"
        r"allowed artifact paths|local reference\(s\)|root index page-specific)\b",
        text,
    ):
        return True
    return False


_RUNTIME_APP_REVIEW_PROFILES = {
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
}
_RUNTIME_APP_CATEGORY_NAMES = {
    "app", "apps", "app_mesh", "application", "applications", "audio",
    "comfy", "comfyui", "creator", "creator_suite", "image", "media",
    "mediabuddy", "omni", "speech", "tts", "video", "video_editor",
    "connectors", "github", "gmail", "mail", "outlook",
}


def _review_is_unscoped_runtime_app_task(info):
    """Do not turn a runtime app review into an unrelated source-code edit."""
    info = info or {}
    cfg = info.get("agent_config") or {}
    if any(cfg.get(key) for key in (
        "output_path", "expected_write_paths", "allowed_write_paths",
    )):
        return False
    profile_name = str(cfg.get("profile_name") or "").strip().lower()
    categories = {
        str(value or "").strip().lower()
        for value in (cfg.get("tool_categories") or [])
        if str(value or "").strip()
    }
    if profile_name in _RUNTIME_APP_REVIEW_PROFILES:
        return True
    if categories.intersection(_RUNTIME_APP_CATEGORY_NAMES):
        return True
    text = " ".join(
        str(info.get(key) or "")
        for key in ("title", "description")
    ).lower()
    return bool(
        re.search(
            r"\b(?:comfyui|media\s*buddy|omni\s+studio|tts\s+server|"
            r"video\s+maker(?:\s+editor)?|creator\s+suite)\b",
            text,
        )
        and not re.search(
            r"\b(?:source\s+code|repository|codebase|implementation\s+file)\b",
            text,
        )
    )


def make_review_fix_replan_callback(max_iterations=2, fix_profile="coder-worker"):
    """CO-3: a ``TaskExecutor`` ``replan_callback`` that closes the
    review→fix→re-review LOOP. When a review task FAILS (a blocking finding),
    it injects a scoped fix task plus a fresh re-review task (the fix's
    dependent) via the GO-1 amend mechanism — bounded by ``max_iterations`` per
    ORIGINAL review so a stubborn defect can't loop forever (after the budget
    the failed review stands, making review-PASS a hard gate). Composes with
    the CO-3 structured-verdict detection already in place. An orchestrator
    enables the loop by passing this as ``replan_callback``.

    Returns ``callback(round_num, summary) -> {"add": [...]} | None``.
    """
    state = {"iters": {}, "handled": set()}

    def _callback(round_num, summary):
        adds = []
        tasks = (summary or {}).get("tasks") or {}
        for tid, info in tasks.items():
            if (info or {}).get("status") != "failed":
                continue
            if not _ledger_task_is_review(info):
                continue
            if tid in state["handled"]:
                continue  # already spawned a fix for this exact failed review
            base_config = info.get("agent_config") or {}
            if str(base_config.get("profile_name") or "").strip().lower() == "receipt-reviewer":
                state["handled"].add(tid)
                log.warning(
                    "Receipt-review failure kept as evidence failure; no writer repair: %s",
                    tid,
                )
                continue
            root = str(tid).split("__")[0]          # iterations accrue per original
            n = state["iters"].get(root, 0)
            if n >= max_iterations:
                continue                            # budget spent → review FAILS (hard gate)
            reason = (info.get("error") or "review reported blocking findings")
            if _review_failure_is_harness_blocker(reason):
                state["handled"].add(tid)
                log.warning(
                    "Review fix loop skipped artifact repair for %s: %s",
                    tid,
                    str(reason)[:300],
                )
                continue
            if _review_is_unscoped_runtime_app_task(info):
                state["handled"].add(tid)
                log.warning(
                    "Review fix loop kept unscoped runtime app failure as a "
                    "failure instead of creating a filesystem repair: %s",
                    tid,
                )
                continue
            state["iters"][root] = n + 1
            state["handled"].add(tid)
            fix_id = f"{root}__fix{n + 1}"
            rereview_id = f"{root}__rereview{n + 1}"
            scope_root = _review_repair_scope_root_from_config(base_config)
            repair_root = _repair_root_from_failure_reason(reason)
            if repair_root and scope_root and not _path_inside_root(
                repair_root, scope_root,
            ):
                log.warning(
                    "Review repair ignored out-of-scope root from review text: "
                    "%s (scope=%s)",
                    repair_root,
                    scope_root,
                )
                repair_root = ""
            if not repair_root and scope_root:
                repair_root = scope_root
            fix_description = (
                f"Address the blocking review findings and correct the work: {reason}\n\n"
                "This is a repair task. Inspect the existing project files, then "
                "edit the smallest set of files needed to make the failed review "
                "or verification pass. Use filesystem tools only; do not use a "
                "shell command for this repair. Preserve existing valid files."
            )
            contract_hints = _review_fix_contract_hints(root, reason)
            if contract_hints:
                fix_description += "\n\n" + contract_hints
            fix_config = _inherit_route_config(base_config, {
                "task_type": "implement",
                "profile_name": fix_profile,
                "max_steps": _env_int("TQ_REVIEW_FIX_MAX_STEPS", 18, 6),
                "tool_categories": ["filesystem"],
                "tool_filter_floor": list(_REVIEW_FIX_TOOL_FLOOR),
            })
            repair_files = _repair_exact_files_from_summary(
                reason, summary, repair_root, base_config)
            repair_files = _filter_repair_paths_inside_scope(
                repair_files,
                scope_root,
            )
            if scope_root:
                fix_config["artifact_root"] = scope_root
            if repair_root or repair_files:
                if repair_root:
                    fix_description += (
                        f"\n\nTarget project root: {repair_root}\n"
                        "Only repair files inside that project root."
                    )
                repair_file = _python_calculator_repair_file(
                    repair_root, reason, None)
                if repair_file:
                    fix_description += (
                        "\n\nPython calculator repair target:\n"
                        f"- Edit this file first: {repair_file}\n"
                        "- Read at most calculator.py and test_calculator.py before editing.\n"
                        "- You must call edit_file or write_file on calculator.py before final answer."
                    )
                    fix_config["output_path"] = repair_file
                    fix_config["allowed_write_paths"] = [repair_file]
                    fix_config["expected_write_paths"] = [repair_file]
                elif repair_files:
                    fix_description += (
                        "\n\nExact repair file(s):\n"
                        + "\n".join(f"- {path}" for path in repair_files)
                        + "\nEdit the smallest necessary subset of those exact "
                        "files. Do not refuse this task for missing file-path "
                        "scope; the permitted paths are listed here."
                    )
                    fix_config["output_path"] = repair_files[0]
                    fix_config["allowed_write_paths"] = repair_files
                    fix_config["expected_write_paths"] = [repair_files[0]]
                else:
                    fix_config["output_path"] = repair_root
                    fix_config["allowed_write_paths"] = [repair_root]
            adds.append(Task(
                fix_id, f"Fix findings from {root}",
                fix_description,
                agent_config=fix_config))
            adds.append(Task(
                rereview_id, f"Re-review {root}",
                f"Re-review the work after the fix. Original review: "
                f"{info.get('title') or root}",
                depends_on=[fix_id],
                agent_config=_inherit_route_config(
                    base_config,
                    {"task_type": "review"},
                )))
        return {"add": adds} if adds else None

    return _callback


class TaskExecutor:
    """Executes a TaskQueue using an AgentPool, round by round."""

    # Mark tasks as failed if running longer than this
    HEARTBEAT_TIMEOUT = 600  # seconds (10 min)

    def __init__(self, queue, pool, middleware=None, replan_callback=None):
        self.queue = queue
        self.pool = pool
        self.middleware = middleware
        # GO-1: optional between-rounds adaptive re-plan hook. When set, it is
        # called after each executor round with (round_num, progress_summary)
        # and may return {"add": [Task, ...], "cancel": [task_id, ...]} to
        # amend the remaining DAG (the Magentic-One outer loop — re-invoke the
        # orchestrator LLM, amend/abort). Default None → exact prior behavior.
        self.replan_callback = replan_callback

    def _cancel_requested(self):
        return bool(
            getattr(self.pool, "_cancel_requested", False)
            or getattr(self.pool, "_shutdown_called", False)
        )

    def _cancel_unfinished(self, reason="cancelled by user"):
        count = self.queue.cancel_unfinished(reason)
        if count:
            log.info("TaskExecutor cancelled %d unfinished task(s): %s",
                     count, reason)
        return count

    def _terminal_task_count(self):
        """Number of tasks in a terminal state (completed/failed/cancelled).
        Used by the GO-3 no-progress detector — monotonically non-decreasing
        across rounds in a healthy run."""
        terminal = ("completed", "failed", "cancelled")
        with self.queue._lock:
            return sum(1 for t in self.queue._tasks.values()
                       if getattr(t, "status", None) in terminal)

    def _fail_fast_enabled(self):
        override = getattr(self.pool, "_task_dag_fail_fast", None)
        if override is not None:
            return bool(override)
        return _env_bool("TQ_TASK_DAG_FAIL_FAST", True)

    def execute(self):
        """Run all tasks respecting dependencies. Returns list of task result dicts."""
        round_num = 0
        # GO-3: stuck-loop detection. A well-formed DAG needs at most one round
        # per task; we cap rounds at a generous multiple and also watch for the
        # terminal-task count failing to advance for several consecutive rounds.
        # Either condition cancels the rest of the plan with a clear "stuck"
        # reason instead of spinning (the prose-promised self-correction the
        # audit found missing in code).
        max_rounds = max(20, len(self.queue._tasks) * 2 + 10)
        no_progress_rounds = 0
        last_terminal = -1
        max_no_progress = _max_no_progress_rounds()
        while not self.queue.is_done():
            if self._cancel_requested():
                self._cancel_unfinished()
                break
            round_num += 1
            if round_num > max_rounds:
                self._cancel_unfinished(
                    f"stuck: exceeded max rounds ({max_rounds})")
                log.warning("TaskExecutor STUCK: round %d > cap %d — cancelling "
                            "remaining tasks", round_num, max_rounds)
                break
            terminal_now = self._terminal_task_count()
            if terminal_now <= last_terminal:
                no_progress_rounds += 1
                if no_progress_rounds >= max_no_progress:
                    self._cancel_unfinished(
                        f"stuck: no task completed/failed for "
                        f"{no_progress_rounds} consecutive rounds")
                    log.warning("TaskExecutor STUCK: no progress for %d rounds "
                                "— cancelling remaining tasks", no_progress_rounds)
                    break
            else:
                no_progress_rounds = 0
            last_terminal = terminal_now
            requested_cap = getattr(self.pool, "max_concurrent", None)
            round_cap, slot_info, slot_port = _task_round_concurrency_cap(
                requested_cap,
                expected_port=getattr(self.pool, "model_port", None),
            )
            if slot_info.get("applied"):
                log.info(
                    "TaskExecutor auto-scaled task fan-out %s -> %d "
                    "(port=%s slots=%d available=%d)",
                    slot_info["asked"], slot_info["served"],
                    slot_info.get("endpoint_port", slot_port),
                    slot_info.get("endpoint_total_slots", 0),
                    slot_info.get("endpoint_available_slots", 0),
                )
            ready = self.queue.get_ready(round_cap)
            if not ready:
                if round_cap == 0:
                    reason = (
                        "no model sequence slots available: "
                        f"{slot_info.get('reason', 'unknown')}"
                    )
                    self._cancel_unfinished(reason)
                    break
                # Heartbeat check: fail stalled "running" tasks
                stalled = self._check_heartbeat()
                if stalled:
                    log.warning("TaskExecutor: failed %d stalled tasks", len(stalled))
                    continue  # re-check is_done after failing stalled tasks
                log.warning("TaskExecutor: no ready tasks but queue not done — possible deadlock")
                break

            # CO-1: enforce write-conflict avoidance between PARALLEL workers.
            # Two same-round ready tasks are dependency-independent (a dep edge
            # would have kept one pending), so if their expected/declared write
            # paths intersect, running them concurrently is a last-writer-wins
            # race on a shared file. Serialize: dispatch the first owner of each
            # path this round and DEFER the conflicting ones (they stay ready
            # and run next round once the owner has finished). This closes the
            # biggest gap the audit found between the unified orchestrator profile
            # ("no two workers may own the same file") and the code.
            ready, deferred_conflicts = _serialize_write_conflicts(ready)
            if deferred_conflicts:
                # get_ready already flipped these to 'running'; put them back to
                # 'ready' so the next round dispatches them once the owner frees
                # the shared path.
                self.queue.requeue(deferred_conflicts)
                log.info("TaskExecutor round %d: deferred %d write-conflicting "
                         "task(s) to serialize shared-file writes: %s",
                         round_num, len(deferred_conflicts),
                         [t.id for t in deferred_conflicts])

            log.info("TaskExecutor round %d: dispatching %d tasks: %s",
                     round_num, len(ready), [t.id for t in ready])

            # ── before_task_round middleware hook ──
            if self.middleware and self.middleware.has_hooks("before_task_round"):
                completed, total_tasks = self.queue.get_summary_snapshot()
                mw_ctx = self.middleware.run("before_task_round", {
                    "round_num": round_num,
                    "ready_tasks": [t.to_dict() for t in ready],
                    "completed_tasks": completed,
                    "total_tasks": total_tasks,
                })
                if mw_ctx.get("blocked"):
                    log.warning("TaskExecutor BLOCKED at round %d: %s",
                                round_num, mw_ctx.get("block_reason", "blocked"))
                    for task in ready:
                        self.queue.fail(task.id, f"Blocked: {mw_ctx.get('block_reason')}")
                    break

            # Record dispatch time for heartbeat
            dispatch_time = time.perf_counter()
            for task in ready:
                task._dispatch_time = dispatch_time

            # Build spawn tasks for the pool
            spawn_tasks = []
            direct_results = []
            task_by_name = {}
            peer_ids = {}
            for task in ready:
                enriched = self._enrich_description(task)
                task_config = dict(task.agent_config or {})
                task_config.pop("force_expected_write_paths", None)
                allowed_write_paths = [
                    normalized for normalized in (
                        _normalize_expected_path(path)
                        for path in (task_config.get("allowed_write_paths") or [])
                    )
                    if normalized
                ]
                if allowed_write_paths:
                    task_config["allowed_write_paths"] = allowed_write_paths
                expected_write_paths = _expected_artifact_paths(task)
                protected_write_paths = _task_dispatch_protected_write_paths(
                    task,
                    list(expected_write_paths or []) + list(allowed_write_paths or []),
                )
                if protected_write_paths:
                    task_config["protected_write_paths"] = protected_write_paths
                    if allowed_write_paths:
                        allowed_write_paths = [
                            path for path in allowed_write_paths
                            if not _path_is_protected_write_target(
                                path, protected_write_paths)
                        ]
                        if allowed_write_paths:
                            task_config["allowed_write_paths"] = allowed_write_paths
                        else:
                            task_config.pop("allowed_write_paths", None)
                    if expected_write_paths:
                        original_expected_write_paths = list(expected_write_paths)
                        expected_write_paths = [
                            path for path in expected_write_paths
                            if not _path_is_protected_write_target(
                                path, protected_write_paths)
                        ]
                        if original_expected_write_paths and not expected_write_paths:
                            preview = ", ".join(original_expected_write_paths[:3])
                            if len(original_expected_write_paths) > 3:
                                preview += (
                                    f", ... (+{len(original_expected_write_paths) - 3} more)"
                                )
                            message = (
                                "protected write scope rejected before dispatch: "
                                f"{preview}"
                            )
                            log.warning("Task %s %s", task.id, message)
                            self.queue.fail(task.id, message)
                            continue
                if expected_write_paths:
                    expected_scope = {
                        str(path or "").lower()
                        for path in expected_write_paths
                        if str(path or "").strip()
                    }
                    strict_expected_scope = not any(
                        str(path or "").lower().endswith((".html", ".htm"))
                        for path in expected_write_paths
                    )
                    if strict_expected_scope and expected_scope and allowed_write_paths:
                        allowed_write_paths = [
                            path for path in allowed_write_paths
                            if str(path or "").lower() in expected_scope
                        ]
                        if allowed_write_paths:
                            task_config["allowed_write_paths"] = allowed_write_paths
                        else:
                            task_config.pop("allowed_write_paths", None)
                    inferred_allowed = _inferred_allowed_reference_paths(
                        task, expected_write_paths)
                    if inferred_allowed:
                        merged_allowed = []
                        seen_allowed = set()
                        for path in allowed_write_paths + inferred_allowed:
                            key = str(path or "").lower()
                            if not key or key in seen_allowed:
                                continue
                            if (
                                strict_expected_scope
                                and expected_scope
                                and key not in expected_scope
                            ):
                                continue
                            seen_allowed.add(key)
                            merged_allowed.append(path)
                        task_config["allowed_write_paths"] = merged_allowed
                    artifact_snapshot = _expected_artifact_snapshot(expected_write_paths)
                    task._expected_artifact_snapshot = artifact_snapshot
                    task_config["expected_write_paths"] = expected_write_paths
                    if _task_requires_existing_artifact_update(task):
                        existing_update_paths = [
                            path for path in expected_write_paths
                            if artifact_snapshot.get(path, (False, 0, ""))[0]
                        ]
                        if existing_update_paths:
                            task_config["force_expected_write_paths"] = (
                                existing_update_paths
                            )
                    if (
                        not task_config.get("profile_name")
                        or task_config.get("profile_name") == "default"
                    ):
                        task_config["profile_name"] = "coder-worker"
                    if not task_config.get("task_type"):
                        task_config["task_type"] = "implement"
                    task.agent_config = task_config
                    log.info(
                        "TaskExecutor write scope for %s: %d path(s); first=%s",
                        task.id,
                        len(expected_write_paths),
                        expected_write_paths[0],
                    )
                    if len(expected_write_paths) == 1 and _task_is_implementation(task):
                        target_exists = artifact_snapshot.get(
                            expected_write_paths[0], (False, 0, "")
                        )[0]
                        exact_invalid_reason = (
                            _artifact_content_contract_reason(task)
                            if target_exists else ""
                        )
                        exact_step_cap = 0
                        if not target_exists:
                            exact_step_cap = _env_int(
                                "TQ_EXACT_MISSING_ARTIFACT_MAX_STEPS",
                                6,
                                2,
                            )
                        elif exact_invalid_reason:
                            exact_step_cap = _env_int(
                                "TQ_EXACT_INVALID_ARTIFACT_MAX_STEPS",
                                6,
                                2,
                            )
                        try:
                            configured_steps = int(
                                task_config.get("max_steps") or 0)
                        except (TypeError, ValueError):
                            configured_steps = 0
                        if (
                            exact_step_cap
                            and configured_steps != exact_step_cap
                        ):
                            task_config["max_steps"] = exact_step_cap
                            task.agent_config = task_config
                final_allowed_write_paths = [
                    normalized for normalized in (
                        _normalize_expected_path(path)
                        for path in (task_config.get("allowed_write_paths") or [])
                    )
                    if normalized
                ]
                if final_allowed_write_paths:
                    task_config["allowed_write_paths"] = final_allowed_write_paths
                    task._allowed_artifact_snapshot = _expected_artifact_snapshot(
                        final_allowed_write_paths)
                else:
                    task_config.pop("allowed_write_paths", None)
                    task._allowed_artifact_snapshot = {}
                task.agent_config = task_config
                if _task_is_review(task):
                    filesystem_only_review = _review_should_use_filesystem_only(
                        task, enriched)
                    default_review_steps = _review_default_max_steps(
                        task, enriched, filesystem_only_review)
                    review_step_cap = _env_int(
                        "TQ_REVIEW_TASK_MAX_STEPS",
                        default_review_steps,
                        4,
                    )
                    try:
                        configured_review_steps = int(task_config.get("max_steps") or 0)
                    except (TypeError, ValueError):
                        configured_review_steps = 0
                    if (
                        configured_review_steps <= 0
                        or configured_review_steps > review_step_cap
                    ):
                        task_config["max_steps"] = review_step_cap
                    if (
                        filesystem_only_review
                        and not task_config.get("tool_categories")
                    ):
                        task_config["tool_categories"] = ["filesystem"]
                    if (
                        filesystem_only_review
                        and not task_config.get("tool_filter_floor")
                    ):
                        task_config["tool_filter_floor"] = [
                            "read_file",
                            "list_directory",
                            "file_hash",
                        ]
                    if filesystem_only_review:
                        disabled = []
                        for flag in _GENERATED_REVIEW_QUALITY_FLAGS:
                            if flag not in task_config:
                                task_config[flag] = False
                                disabled.append(flag)
                        if disabled:
                            log.info(
                                "TaskExecutor disabled generated-artifact "
                                "review learning/quality hooks for %s: %s",
                                task.id,
                                ",".join(disabled),
                            )
                    task.agent_config = task_config
                if _task_is_test(task):
                    test_min_steps = _env_int("TQ_TEST_TASK_MAX_STEPS", 16, 4)
                    try:
                        configured_test_steps = int(task_config.get("max_steps") or 0)
                    except (TypeError, ValueError):
                        configured_test_steps = 0
                    if configured_test_steps < test_min_steps:
                        task_config["max_steps"] = test_min_steps
                    if not task_config.get("tool_filter_floor"):
                        if _task_is_readonly_file_inspection(task):
                            task_config["tool_filter_floor"] = list(
                                _READONLY_TEST_TOOL_FLOOR)
                        else:
                            task_config["tool_filter_floor"] = list(
                                _TEST_TOOL_FILTER_FLOOR)
                    task.agent_config = task_config
                if not task_config.get("model_tier"):
                    default_tier = _default_worker_model_tier(
                        task_config.get("profile_name", ""),
                        task_config.get("task_type", ""),
                    )
                    if default_tier:
                        task_config["model_tier"] = default_tier
                        if not task_config.get("port_explicit"):
                            task_config["route_model"] = True
                        task.agent_config = task_config
                task_by_name[task.id] = task
                peer_ids[task.id] = f"task-{task.id}-r{round_num}"
                _publish_task_peer_event(
                    "spawned",
                    peer_id=peer_ids[task.id],
                    task=task,
                    round_num=round_num,
                )
                _publish_task_peer_event(
                    "step",
                    peer_id=peer_ids[task.id],
                    task=task,
                    round_num=round_num,
                    step_index=1,
                    summary=f"dispatched {task.title}",
                )
                direct_result = _direct_verification_result(task)
                if direct_result is not None:
                    _publish_task_peer_event(
                        "step",
                        peer_id=peer_ids[task.id],
                        task=task,
                        round_num=round_num,
                        step_index=2,
                        summary="running deterministic verification",
                    )
                    _publish_task_peer_event(
                        "step",
                        peer_id=peer_ids[task.id],
                        task=task,
                        round_num=round_num,
                        step_index=3,
                        summary=_direct_verification_peer_summary(direct_result),
                    )
                    _publish_task_peer_event(
                        "done",
                        peer_id=peer_ids[task.id],
                        task=task,
                        round_num=round_num,
                        outcome="success",
                        elapsed_ms=0.0,
                    )
                    direct_results.append(direct_result)
                else:
                    spawn_tasks.append({
                        "name": task.id,
                        "task": enriched,
                        "config": task_config,
                    })

            # Run all ready tasks in parallel. Track demand in the slot pool so
            # later task rounds and other fan-out helpers see the in-flight load.
            results = []
            if spawn_tasks:
                acquire_ctx = _task_round_slot_accounting(
                    slot_info, slot_port, len(spawn_tasks))
                with acquire_ctx as acquired:
                    log.debug(
                        "TaskExecutor accounted %d/%d task slots across %s",
                        acquired, len(spawn_tasks),
                        slot_info.get("endpoint_ports")
                        if isinstance(slot_info, dict)
                        else slot_port)
                    round_timeout = _task_round_result_timeout(
                        len(spawn_tasks), slot_info)
                    round_timeout = _task_round_exact_artifact_timeout(
                        spawn_tasks, round_timeout)
                    if round_timeout != min(
                        MAX_HELPER_TURN_SECONDS,
                        _env_int(
                            "TQ_SUBAGENT_RESULT_TIMEOUT",
                            MAX_HELPER_TURN_SECONDS,
                            60,
                        ),
                    ):
                        log.info(
                            "TaskExecutor scaled sub-agent result timeout to %ds "
                            "for %d task(s) over %s slot(s)",
                            round_timeout,
                            len(spawn_tasks),
                            slot_info.get("endpoint_total_slots", "?"),
                        )
                    results = _spawn_parallel_for_round(
                        self.pool, spawn_tasks, round_timeout)
            if direct_results:
                results = direct_results + list(results or [])

            # Process results
            round_failure = ""
            fatal_round_failure = ""
            for r in results:
                task = task_by_name.get(r.name)
                peer_id = peer_ids.get(r.name, f"task-{r.name}-r{round_num}")
                if r.error:
                    transport_failure = _model_transport_failure_reason(r.error)
                    if transport_failure:
                        self.queue.fail(r.name, transport_failure)
                        round_failure = round_failure or f"{r.name}: {transport_failure}"
                        raw_transport_error = str(r.error or "").strip()[:240]
                        fatal_round_failure = fatal_round_failure or (
                            f"task failed: {r.name}: {raw_transport_error}; "
                            "model endpoint unavailable"
                        )
                        _publish_task_peer_event(
                            "step",
                            peer_id=peer_id,
                            task=task,
                            round_num=round_num,
                            step_index=int(getattr(r, "steps_used", 0) or 0) + 1,
                            summary=f"fatal transport error: {transport_failure[:460]}",
                        )
                        _publish_task_peer_event(
                            "done",
                            peer_id=peer_id,
                            task=task,
                            round_num=round_num,
                            outcome="error",
                            elapsed_ms=_subagent_elapsed_ms(r),
                        )
                        continue
                    _publish_task_peer_event(
                        "step",
                        peer_id=peer_id,
                        task=task,
                        round_num=round_num,
                        step_index=int(getattr(r, "steps_used", 0) or 0) + 1,
                        summary=f"error: {str(r.error)[:480]}",
                    )
                    direct_repair_tasks = _direct_verification_repair_amendment(
                        task,
                        r.error,
                    )
                    if direct_repair_tasks:
                        answer = (r.answer or "").rstrip()
                        if answer:
                            answer += "\n\n"
                        answer += (
                            "Warning: deterministic verification failed; "
                            "queued scoped repair and retry tasks."
                        )
                        self.queue.complete(r.name, answer)
                        self.queue.amend(new_tasks=direct_repair_tasks)
                        _publish_task_peer_event(
                            "done",
                            peer_id=peer_id,
                            task=task,
                            round_num=round_num,
                            outcome="warning",
                            elapsed_ms=_subagent_elapsed_ms(r),
                        )
                        continue
                    if (
                        _task_is_read_only_discovery(task)
                        and not bool((task.agent_config or {}).get(
                            "required_evidence", False
                        ))
                    ):
                        answer = (r.answer or "").rstrip()
                        if answer:
                            answer += "\n\n"
                        answer += (
                            "Warning: optional read-only discovery task failed "
                            f"without blocking artifact delivery: {r.error}"
                        )
                        self.queue.complete(r.name, answer)
                        _publish_task_peer_event(
                            "done",
                            peer_id=peer_id,
                            task=task,
                            round_num=round_num,
                            outcome="warning",
                            elapsed_ms=_subagent_elapsed_ms(r),
                        )
                        continue
                    retry_reason = (
                        _direct_retryable_artifact_failure_reason(r.error, task)
                        or _retryable_missing_artifact_tool_error_reason(
                            r.error, task)
                    )
                    if retry_reason:
                        retry_answer, retry_failure = (
                            self._retry_missing_expected_artifact_once(
                                task, retry_reason, round_num, peer_id)
                        )
                        if not retry_failure:
                            answer = (retry_answer or "").rstrip()
                            if answer:
                                answer += "\n\n"
                            answer += (
                                "Warning: recovered after previous tool error: "
                                f"{r.error}"
                            )
                            self.queue.complete(r.name, answer)
                            _publish_task_peer_event(
                                "done",
                                peer_id=peer_id,
                                task=task,
                                round_num=round_num,
                                outcome="success",
                                elapsed_ms=_subagent_elapsed_ms(r),
                            )
                            continue
                        r.error = f"{r.error}; retry failed: {retry_failure}"

                    review_error_warning = _recoverable_review_error_note(
                        r.error, r.answer, task)
                    recovery_note = (
                        review_error_warning
                        or
                        _recoverable_verification_error_note(r.error, task)
                        or _recoverable_artifact_timeout_note(r.error, task)
                        or _recoverable_artifact_error_note(r.error, task)
                    )
                    if recovery_note:
                        answer = (r.answer or "").rstrip()
                        if answer:
                            answer += "\n\n"
                        answer += f"Warning: {recovery_note}"
                        log.warning(
                            "Task %s completed with recoverable verification "
                            "warning: %s",
                            r.name, recovery_note,
                        )
                        self.queue.complete(r.name, answer)
                        _publish_task_peer_event(
                            "done",
                            peer_id=peer_id,
                            task=task,
                            round_num=round_num,
                            outcome="warning" if review_error_warning else "success",
                            elapsed_ms=_subagent_elapsed_ms(r),
                        )
                    else:
                        answer_failure = _subagent_answer_failure_reason(
                            r.answer, task)
                        failure_error = r.error
                        if answer_failure:
                            failure_error = (
                                f"{answer_failure}; sub-agent error: {r.error}"
                            )
                        if _directfix_side_effect_allows_retry(task):
                            answer = (r.answer or "").rstrip()
                            if answer:
                                answer += "\n\n"
                            answer += (
                                "Warning: direct verification repair reported "
                                "a tool/exact-artifact error, but the target "
                                "artifact changed. Continuing to the scoped "
                                "deterministic retry."
                            )
                            self.queue.complete(r.name, answer)
                            _publish_task_peer_event(
                                "done",
                                peer_id=peer_id,
                                task=task,
                                round_num=round_num,
                                outcome="warning",
                                elapsed_ms=_subagent_elapsed_ms(r),
                            )
                            continue
                        self.queue.fail(r.name, failure_error)
                        round_failure = round_failure or f"{r.name}: {failure_error}"
                        _publish_task_peer_event(
                            "done",
                            peer_id=peer_id,
                            task=task,
                            round_num=round_num,
                            outcome="error",
                            elapsed_ms=_subagent_elapsed_ms(r),
                        )
                else:
                    failure_reason = (
                        _implementation_failure_reason(r.answer, task)
                        or _subagent_answer_failure_reason(r.answer, task)
                        or _test_task_execution_failure_reason(r, task)
                    )
                    done_outcome = "success"
                    if failure_reason:
                        retry_answer, retry_failure = (
                            self._retry_missing_expected_artifact_once(
                                task, failure_reason, round_num, peer_id)
                        )
                        if not retry_failure:
                            self.queue.complete(r.name, retry_answer)
                            _publish_task_peer_event(
                                "done",
                                peer_id=peer_id,
                                task=task,
                                round_num=round_num,
                                outcome="success",
                                elapsed_ms=_subagent_elapsed_ms(r),
                            )
                            continue

                        self.queue.fail(r.name, retry_failure)
                        round_failure = round_failure or f"{r.name}: {retry_failure}"
                        done_outcome = "error"
                    else:
                        answer = r.answer or ""
                        review_warning = _review_step_budget_warning(
                            answer, task)
                        if review_warning:
                            answer = answer.rstrip()
                            if answer:
                                answer += "\n\n"
                            answer += f"Warning: {review_warning}"
                            log.warning("Task %s completed with warning: %s",
                                        r.name, review_warning)
                            done_outcome = "warning"
                        self.queue.complete(r.name, answer)
                    _publish_task_peer_event(
                        "done",
                        peer_id=peer_id,
                        task=task,
                        round_num=round_num,
                        outcome=done_outcome,
                        elapsed_ms=_subagent_elapsed_ms(r),
                    )

            if fatal_round_failure:
                self._cancel_unfinished(fatal_round_failure)
                break

            # ── after_task_round middleware hook ──
            if self.middleware and self.middleware.has_hooks("after_task_round"):
                completed, total_tasks = self.queue.get_summary_snapshot()
                self.middleware.run("after_task_round", {
                    "round_num": round_num,
                    "completed_tasks": completed,
                    "total_tasks": total_tasks,
                    "results": [r.to_dict() if hasattr(r, 'to_dict') else {"name": r.name} for r in results],
                })

            # ── GO-1: adaptive re-plan seam (no-op unless a callback is set) ──
            replan_amended = False
            if self.replan_callback is not None:
                try:
                    completed, total_tasks = self.queue.get_summary_snapshot()
                    amendment = self.replan_callback(round_num, {
                        "completed": completed,
                        "total": total_tasks,
                        "tasks": self.queue.status_snapshot(),  # GO-1 live ledger
                        "results": [
                            r.to_dict() if hasattr(r, "to_dict")
                            else {"name": getattr(r, "name", None)}
                            for r in results
                        ],
                    })
                    if amendment:
                        self.queue.amend(
                            amendment.get("add"), amendment.get("cancel"))
                        replan_amended = True
                except TaskGraphError as e:
                    # A bad re-plan (cycle/dup/unknown-dep) must not corrupt the
                    # run — reject the amendment and continue the existing DAG.
                    log.warning("GO-1 re-plan rejected (invalid amendment): %s", e)
                except Exception as e:  # noqa: BLE001 — replan is best-effort
                    log.warning("GO-1 replan_callback failed: %s", e)

            if round_failure and self._fail_fast_enabled() and not replan_amended:
                self._cancel_unfinished(f"task failed: {round_failure}")
                break

        log.info("TaskExecutor finished after %d rounds", round_num)
        return self.queue.all_results()

    def _retry_missing_expected_artifact_once(self, task, failure_reason,
                                              round_num, peer_id):
        """Retry an exact-artifact implementation task before failing.

        Local models sometimes emit a final answer like ``index.html`` without
        ever calling `write_file`/`write_files`. The normal artifact check
        catches that, but cascading immediately forces the parent orchestrator
        into a repair plan. Update/integration tasks have a similar failure
        mode when the target file already exists and the model makes a
        malformed write call. Content-contract failures get a small bounded
        retry budget because weak local models often fix one issue and
        introduce another on the first repair attempt.
        """
        if not task:
            return "", failure_reason
        if not _task_is_implementation(task):
            return "", failure_reason
        failure_text = str(failure_reason)
        is_missing_artifact = failure_text.startswith(
            "missing expected artifact(s):")
        is_content_contract = failure_text.startswith(
            "expected artifact content missing required reference(s):")
        is_unchanged_update = failure_text.startswith(
            "expected artifact update not applied:")
        if (
            not is_missing_artifact
            and not is_content_contract
            and not is_unchanged_update
        ):
            return "", failure_reason
        if not (
            hasattr(self.pool, "spawn")
            or hasattr(self.pool, "spawn_with_timeout")
        ):
            return "", failure_reason

        satisfied_answer = _expected_artifact_success_answer(
            task,
            "Warning: previous exact-artifact failure is already satisfied "
            "on disk.",
        )
        if satisfied_answer:
            return satisfied_answer, ""

        retry_count = int(getattr(task, "_missing_artifact_retry_used", 0) or 0)
        max_retries = 1
        if is_content_contract:
            max_retries = _env_int("TQ_TASK_DAG_CONTENT_CONTRACT_RETRIES", 2, 1)
        if retry_count >= max_retries:
            return "", failure_reason
        task._missing_artifact_retry_used = retry_count + 1
        if is_content_contract:
            failure_note = (
                "Previous attempt failed because the expected artifact did not "
                "satisfy its required content/integration contract. "
                f"{failure_reason}. Retry now. You must call `write_file`, "
                "`write_files`, or `edit_file` for the resolved expected "
                "artifact path with complete content before your final answer. "
                "If the failure names a missing local href/src target, remove "
                "that local reference or replace it with an already-existing "
                "expected file. Treat missing image/media/font/favicons and "
                "CSS url(...) targets the same way; use HTML/CSS placeholders "
                "instead of inventing assets. If the failure names local "
                "references outside this request's allowed artifact paths, "
                "remove those href/src/url references unless the target file "
                "already exists in the project or is one of this task's exact "
                "expected artifacts; do not invent sibling navigation pages. "
                "If the failure says the root index removed required "
                "interactive elements, preserve those existing elements "
                "unchanged while applying the requested edit. If the failure "
                "says root index page-specific assets must stay on child "
                "pages, remove those stylesheet/script tags from root "
                "index.html and let each child page load its own CSS/JS "
                "instead of inventing assets. If the failure names blocked "
                "root index page-specific asset(s), remove those stylesheet "
                "and script tags from root index.html; keep navigation links "
                "to the page files, and let each child page load its matching "
                "CSS and JS. If the failure says the root index removed the "
                "required data favicon link, preserve or add exactly "
                "`<link rel=\"icon\" href=\"data:,\">` in the head; a body "
                "text marker or malformed attribute does not satisfy it. "
                "If the failure names a blocked browser console "
                "error path, remove console.error and make missing DOM "
                "elements a quiet no-op. If the failure names JavaScript "
                "syntax, rewrite the expected JS file as complete valid "
                "JavaScript. Do not invent new assets "
                "directories, page-specific CSS, page-specific JS, style.css, "
                "styles.css, app.css, site.css, site.js, pages/index.html, "
                "styles/index.html, scripts/index.html, or directory index "
                "pages to satisfy a broken link. If the failure names a "
                "runtime textContent overwrite of a required container, keep "
                "that container's child markup and update or append child "
                "elements inside it instead of replacing the whole container."
            )
        elif is_unchanged_update:
            failure_note = (
                "Previous attempt failed because the expected artifact already "
                "existed but was not updated. Retry now. You must call "
                "`write_file`, `write_files`, or `edit_file` for the resolved "
                "expected artifact path with complete content before your "
                "final answer."
            )
        else:
            failure_note = (
                "Previous attempt failed because the expected artifact was "
                "not created. Retry now. You must call `write_file` or "
                "`write_files` for the resolved expected artifact path before "
                "your final answer. A final answer that only names the file is "
                "not completion."
            )
        retry_prompt = (
            self._enrich_description(task)
            + "\n\n"
            + failure_note
        )
        contract_hints = _review_fix_contract_hints(
            f"{getattr(task, 'title', '')} {getattr(task, 'description', '')}",
            failure_reason,
        )
        if contract_hints:
            retry_prompt += "\n\n" + contract_hints
        retry_timeout = min(
            MAX_HELPER_TURN_SECONDS,
            _env_int(
                "TQ_TASK_DAG_RETRY_TIMEOUT", MAX_HELPER_TURN_SECONDS, 30
            ),
        )
        if is_missing_artifact:
            missing_retry_raw = os.environ.get(
                "TQ_TASK_DAG_MISSING_ARTIFACT_RETRY_TIMEOUT")
            if missing_retry_raw is not None:
                retry_timeout = min(
                    MAX_HELPER_TURN_SECONDS,
                    _env_int(
                        "TQ_TASK_DAG_MISSING_ARTIFACT_RETRY_TIMEOUT",
                        retry_timeout,
                        30,
                    ),
                )
        _publish_task_peer_event(
            "step",
            peer_id=peer_id,
            task=task,
            round_num=round_num,
            step_index=2,
            summary=(
                f"retrying {task.title} after exact-artifact failure "
                f"({retry_count + 1}/{max_retries})"
            ),
        )

        try:
            retry_config = dict(task.agent_config or {})
            retry_config.pop("force_expected_write_paths", None)
            expected_write_paths = _expected_artifact_paths(task)
            if expected_write_paths:
                retry_config["expected_write_paths"] = expected_write_paths
                if is_content_contract or is_unchanged_update:
                    retry_config["force_expected_write_paths"] = [
                        expected_write_paths[0]
                    ]
            if hasattr(self.pool, "spawn_with_timeout"):
                retry_result = self.pool.spawn_with_timeout(
                    task.id, retry_prompt, retry_config,
                    timeout_s=retry_timeout,
                )
            else:
                retry_result = self.pool.spawn(task.id, retry_prompt,
                                               retry_config)
        except Exception as e:
            return "", f"{failure_reason}; retry failed: {e}"

        if getattr(retry_result, "error", None):
            recovery_note = (
                _recoverable_verification_error_note(retry_result.error, task)
                or _recoverable_artifact_error_note(retry_result.error, task)
            )
            if not recovery_note:
                return "", retry_result.error
            answer = (retry_result.answer or "").rstrip()
            if answer:
                answer += "\n\n"
            answer += f"Warning: {recovery_note}"
        else:
            answer = retry_result.answer or ""

        artifact_failure = _artifact_contract_failure_reason(task)
        if not artifact_failure:
            answer_failure = _subagent_answer_failure_reason(answer, task)
            prefix = ""
            if answer_failure:
                prefix = (
                    "Warning: retry final answer reported a blocker, but the "
                    f"expected artifact now passes validation: {answer_failure}"
                )
            satisfied_answer = _expected_artifact_success_answer(task, prefix)
            if satisfied_answer:
                return satisfied_answer, ""

        retry_failure = (
            artifact_failure or _subagent_answer_failure_reason(answer, task)
        )
        if retry_failure:
            if (
                is_content_contract
                and retry_count + 1 < max_retries
                and str(retry_failure).startswith(
                    "expected artifact content missing required reference(s):"
                )
            ):
                return self._retry_missing_expected_artifact_once(
                    task, retry_failure, round_num, peer_id)
            return "", retry_failure
        return answer, ""

    def _check_heartbeat(self):
        """Fail tasks stuck in 'running' state beyond HEARTBEAT_TIMEOUT."""
        stalled = self.queue.get_stalled_tasks(self.HEARTBEAT_TIMEOUT)
        for tid in stalled:
            self.queue.fail(tid, f"heartbeat timeout ({self.HEARTBEAT_TIMEOUT}s)")
        return stalled

    def _enrich_description(self, task):
        """Prepend execution guardrails and completed dependency results."""
        guardrails = []
        cfg = task.agent_config or {}
        profile_name = str(cfg.get("profile_name", "") or "")
        if profile_name == "coder-worker":
            expected_paths = _expected_artifact_paths(task)
            guardrails.append(
                "Worker execution guardrails:\n"
                "- If this task names an exact file path, you own that file and should create or edit it.\n"
                "- For exact-file implementation tasks, call `write_file` or `write_files` before your final answer; naming the file without a tool result is not completion.\n"
                "- For split web/frontend work, use any explicit filenames, DOM IDs, selectors, or imports in the task as the integration contract.\n"
                "- Do not stop merely because companion files are owned by other workers; write your assigned file, then report any cross-file verification dependency.\n"
                "- Prefer list_directory/read_file for simple file verification. If you use grep_files, include a non-empty pattern argument."
            )
            if expected_paths:
                guardrails.append(
                    "Resolved expected artifact path(s):\n"
                    + "\n".join(f"- {p}" for p in expected_paths)
                    + "\nUse exactly these absolute paths in write/edit tool arguments; "
                    "do not invent sibling files, nested index.html files, or helper "
                    "validation files. You must create or update every path above before "
                    "your final answer."
                )
            protected_paths = cfg.get("protected_write_paths") or []
            if isinstance(protected_paths, str):
                protected_paths = [protected_paths]
            protected_paths = [
                str(path) for path in protected_paths
                if str(path or "").strip()
            ]
            if protected_paths:
                guardrails.append(
                    "Protected file path(s) from the user request:\n"
                    + "\n".join(f"- {p}" for p in protected_paths)
                    + "\nDo not edit, rewrite, repair, rescue, or format these files."
                )
            required_content = _required_artifact_contains(task)
            if required_content:
                guardrails.append(
                    "Required content references for the expected artifact(s):\n"
                    + "\n".join(f"- {ref}" for ref in required_content)
                    + "\nThe task is incomplete until every reference above appears in the written file."
                )
                html_expected_paths = [
                    str(path or "")
                    for path in expected_paths
                    if str(path or "").lower().endswith((".html", ".htm"))
                ]
                html_id_refs = [
                    str(ref)
                    for ref in required_content
                    if re.match(r"^[A-Za-z][A-Za-z0-9_-]*$", str(ref or ""))
                ]
                if html_expected_paths and html_id_refs:
                    guardrails.append(
                        "HTML id contract for simple required references:\n"
                        + "\n".join(f"- include an element with id=\"{ref}\"" for ref in html_id_refs)
                        + "\nDo not satisfy these required references only in prose, comments, "
                        "or visible text; put each one in a real HTML id attribute."
                    )
                guardrails.append(
                    "Literal contract self-check before final answer:\n"
                    "- After writing, re-read each resolved expected artifact path you own.\n"
                    "- Confirm every required content reference above appears verbatim in the file content.\n"
                    "- If any reference is missing, edit the file before answering; do not explain it away.\n"
                    "- Do not repeat the same write/edit tool call with identical content for the same path. After a successful write, either make a changed fix for a real missing reference or final answer.\n"
                    "- For JavaScript references beginning with `window.`, keep that exact global assignment shape rather than converting it to local variables, exports, or renamed helpers.\n"
                    "- For selector references such as `#id` or `.class`, use those exact selectors; do not replace them with similar names."
                )
            if any(
                _task_needs_canvas_counter_script_contract(path, task)
                for path in expected_paths
            ):
                guardrails.append(
                    "Particles script contract:\n"
                    "- The file must query `document.getElementById('particle-canvas')` and `document.getElementById('counter')` exactly.\n"
                    "- The file must reference `requestAnimationFrame` and `canvas.getContext('2d')`.\n"
                    "- Initialize particle arrays/state before reading `.length`, updating the counter, or starting the animation loop.\n"
                    "- It must gracefully no-op when the canvas or counter element is absent.\n"
                    "- Do not call `console.error`, throw, fetch, XMLHttpRequest, dynamic import, or serviceWorker APIs."
                )
            elif any(str(path or "").lower().endswith((".js", ".mjs")) for path in expected_paths):
                guardrails.append(
                    "Static script contract:\n"
                    "- The script must gracefully no-op when page-specific DOM elements are absent.\n"
                    "- Do not replace a required parent container's innerHTML if that removes required child IDs; update the child elements directly or append inside a dedicated child wrapper.\n"
                    "- Do not call `console.error`, throw, fetch, XMLHttpRequest, dynamic import, or serviceWorker APIs."
                )
            if _task_targets_index_html(task):
                guardrails.append(
                    "Root index integration constraints:\n"
                    "- Navigation must link to concrete page files, not directory placeholder files.\n"
                    "- Do not create or reference pages/index.html, styles/index.html, scripts/index.html, or data/index.html.\n"
                    "- Do not add stylesheet or script files to navigation; load them with link/script tags only."
                    "\n- Do not load page-specific scripts or styles from root index.html; each child page owns its matching CSS/JS."
                )
            if _task_requires_existing_artifact_update(task):
                guardrails.append(
                    "Existing file update constraints:\n"
                    "- Preserve the existing file structure and content; make the smallest edit needed for the requested integration.\n"
                    "- Do not rewrite the whole file, simplify existing sections, remove existing static content, or move scripts unless that is explicitly required."
                )
        elif profile_name == "receipt-reviewer":
            guardrails.append(
                "Receipt-review execution guardrails:\n"
                "- Judge only the self-contained contract and completed dependency evidence supplied in this task.\n"
                "- Do not inspect files, browsers, commands, services, or tool inventories.\n"
                "- Do not call tools. Return the maintained receipt-reviewer JSON verdict immediately."
            )
        elif _task_is_test(task):
            guardrails.append(
                "Test execution guardrails:\n"
                "- Run the requested tests with an execution tool such as `shell_exec`, `Bash`, `sandbox_run`, or `worktree_shell` before your final answer.\n"
                "- Report the command you ran and whether it passed or failed.\n"
                "- Do not claim tests passed from inspection alone; the parent executor rejects test tasks with no command-tool evidence."
            )
        elif _task_is_review(task):
            guardrails.append(
                "Review execution guardrails:\n"
                "- Make one bounded verification pass over the explicit checklist in the task.\n"
                "- Use `list_directory` once for the target root, then read each expected file at most once; use one targeted follow-up read only if the first read omitted a required line.\n"
                "- For generated static artifacts, avoid grep/search loops; direct reads of the expected files are the verification path.\n"
                "- Do not repeatedly re-read the same file, inspect unrelated history, or expand scope beyond the generated artifacts unless the task explicitly asks.\n"
                "- After the checklist is verified, stop tool use and give a final verdict immediately.\n"
                "- Final answer format: `PASS` with checked items, or `FAIL` with cited critical/major findings. Do not keep searching after you have enough evidence."
            )

        if not task.depends_on:
            if guardrails:
                return "\n\n".join(guardrails + [f"Your task: {task.description}"])
            return task.description

        context_parts = []
        for dep_id in task.depends_on:
            dep = self.queue.get_task(dep_id)
            if dep and dep.get("result"):
                preview = dep["result"][:2000]
                context_parts.append(f"- {dep_id} ({dep['title']}): {preview}")

        if context_parts:
            context = "Context from completed prerequisite tasks:\n" + "\n".join(context_parts)
            return "\n\n".join(guardrails + [context, f"Your task: {task.description}"])
        if guardrails:
            return "\n\n".join(guardrails + [f"Your task: {task.description}"])
        return task.description
