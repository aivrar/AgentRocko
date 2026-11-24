"""Durable, explicitly-started managed operations.

Managed operations are intentionally separate from ordinary chat.  Creating an
operation enters a read-only planning state; execution is not authorized until
the operator starts the versioned contract.  Reviewers may report findings, but
only the owning orchestrator may approve successful completion.  The operator
and runtime retain unconditional stop authority.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

from shared.agent_timeouts import (
    DEFAULT_AGENT_TURN_SECONDS, MAX_AGENT_TURN_SECONDS,
)


SCHEMA_VERSION = 1
ACTIVE_STATES = {"planning", "ready", "running", "paused", "reviewing", "repairing", "stopping"}
TERMINAL_STATES = {"stopped", "completed", "blocked"}
EXECUTION_STATES = {"running", "repairing"}
READ_ONLY_STATES = {"planning", "ready", "paused", "reviewing", "stopping", "stopped", "completed", "blocked"}
REVIEW_CATEGORIES = {"required", "regression", "recommended", "optional"}
REVIEW_VERDICTS = {"pass", "revise", "blocked"}
BACKLOG_STATUSES = {"exhausted", "expand"}
REVIEW_BOUNDARY_DOMAINS = (
    "negative_and_default_paths",
    "durable_input_and_restart",
    "installed_artifact",
    "cross_authority_lifecycle",
    "transport_resource_bounds",
    "runtime_guards",
)
REVIEW_BOUNDARY_STATUSES = {"satisfied", "not_applicable", "unknown"}
REVIEW_WORKSPACE_INSPECTION_TOOLS = {
    "read_file", "grep_files", "search_files", "workspace_search",
    "workspace_describe", "workspace_read", "file_hash",
}
SUGGESTION_PRIORITIES = {"required", "high", "medium", "low"}
WORK_SHAPES = {"auto", "single_deliverable", "coherent_branch", "epic"}
WORKSPACE_CHANGE_POLICIES = {"auto", "read_only", "bounded_writes"}
REQUIRED_ARTIFACT_KINDS = {"image"}
SUPERVISOR_ACTIVE_STATES = {"running", "reviewing", "repairing"}
OPERATOR_CAPABILITIES = {
    "package_install", "git_publish",
}
MAX_GIT_PUBLISH_FILES = 512
MAX_GIT_PUBLISH_PATH_CHARS = 20_000
MAX_AUTOMATIC_STEERING_CARRIES = 1

_ROOT = Path(__file__).resolve().parents[1]
_STATE_ROOT = _ROOT / ".setup_state" / "managed_operations"
_DURABLE_ARTIFACT_ROOT = (
    _ROOT / ".setup_state" / "agent_runtimes" / "helper_artifacts"
)
_LOCK = threading.RLock()
_SAFE_ID = re.compile(r"^[a-f0-9]{32}$")

# Operation files can contain large receipt histories.  The supervisor lanes
# and the UI both need a durable snapshot, but repeatedly reparsing every JSON
# file from the mounted portable workspace while nothing changed makes idle
# operation monitoring needlessly expensive.  All supported mutations pass
# through ``_save`` below, so one process-local snapshot is both current and
# deterministic: canonical saves invalidate it before any subsequent read.
# The key includes the root because tests and isolated runtimes replace it.
_LIST_CACHE_LOCK = threading.Lock()
_LIST_CACHE: dict[str, tuple[dict, ...]] = {}


def _invalidate_list_cache() -> None:
    """Discard operation-list snapshots after a canonical state write."""
    with _LIST_CACHE_LOCK:
        _LIST_CACHE.pop(str(_STATE_ROOT), None)


def _operation_list_snapshot_locked() -> tuple[dict, ...]:
    """Return the canonical, sorted operation snapshot while ``_LOCK`` is held.

    The snapshot deliberately retains the parsed durable records internally;
    public readers make isolated copies before returning data.  Internal
    schedulers only need a handful of fields to decide whether a new turn is
    ready, so they can safely project those fields rather than copying entire
    receipt/event histories on every idle scan.
    """
    cache_key = str(_STATE_ROOT)
    with _LIST_CACHE_LOCK:
        cached = _LIST_CACHE.get(cache_key)
    if cached is not None:
        return cached

    records = []
    if _STATE_ROOT.exists():
        for path in _STATE_ROOT.glob("*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if (
                isinstance(record, dict)
                and record.get("schema_version") == SCHEMA_VERSION
            ):
                records.append(record)
    records.sort(
        key=lambda item: str(item.get("updated_at") or ""),
        reverse=True,
    )
    snapshot = tuple(records)
    with _LIST_CACHE_LOCK:
        _LIST_CACHE[cache_key] = snapshot
    return snapshot


class ManagedOperationError(ValueError):
    """A stable, user-facing managed-operation contract error."""


def _assert_request_supervisor_turn(record: dict) -> None:
    """Reject a late mutation from an obsolete supervised request.

    Ordinary operator/API calls have no request turn id and retain their
    existing authority.  A supervised agent request does have one, and its
    lease is checked while ``_LOCK`` still protects the loaded record so a
    pause, contract revision, or replacement turn cannot race the mutation.
    """
    try:
        from agent.agent_context import get_managed_supervisor_turn_id
        expected = get_managed_supervisor_turn_id()
    except (ImportError, AttributeError, RuntimeError):
        expected = ""
    if not expected:
        return
    supervisor = record.get("supervisor") or {}
    current = str(supervisor.get("current_turn_id") or "")
    if (
        record.get("state") not in SUPERVISOR_ACTIVE_STATES
        or current != expected
        or supervisor.get("status") != "running"
    ):
        raise ManagedOperationError("Supervisor turn lease is stale")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _canonical_tq_tool_name(value: object) -> str:
    """Return one evidence name for native and MCP-exposed TQ tools.

    Codex exposes TQ tools as ``mcp__tq__<name>`` (and may report the
    Python-qualified ``tools.mcp__tq__<name>`` spelling), while TQ's runtime
    receipt records the registry's canonical ``<name>``.  Those spellings
    identify the same server tool.  Names from any other MCP server remain
    namespaced so a coincidental suffix cannot satisfy a TQ evidence gate.
    """
    name = str(value or "").strip()
    for prefix in ("tools.mcp__tq__", "mcp__tq__"):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def _mapping(value: object) -> dict:
    """Return durable legacy metadata as a mapping or an empty value."""
    return value if isinstance(value, dict) else {}


def _contract_hash(contract: dict) -> str:
    # Status/evidence are execution progress, not structural authorization.
    # Hashing them made an orchestrator invalidate its own native turn as soon
    # as it recorded the first completed task. Contract version/hash must
    # change for objective/scope/task-definition edits, not progress updates.
    structural = deepcopy(contract)
    for item in structural.get("checklist", []):
        if isinstance(item, dict):
            item.pop("status", None)
            item.pop("evidence", None)
            item.pop("stale", None)
            item.pop("stale_at", None)
            item.pop("stale_reason", None)
            item.pop("stale_by_receipt", None)
            item.pop("stale_receipt_floor", None)
            item.pop("stale_paths", None)
            item.pop("stale_evidence", None)
    return hashlib.sha256(_canonical(structural).encode("utf-8")).hexdigest()


def _checklist_contract_hash(item: object) -> str:
    """Return the structural authorization hash for one checklist item.

    Operation-level contract versions intentionally change when the owning
    orchestrator appends newly discovered work.  That must not orphan a
    server-attributed receipt for an existing item whose own task contract did
    not change.  Progress and staleness fields are excluded for the same
    reason they are excluded from :func:`_contract_hash`.
    """
    if not isinstance(item, dict):
        return ""
    structural = deepcopy(item)
    for key in (
        "status", "evidence", "stale", "stale_at", "stale_reason",
        "stale_by_receipt", "stale_receipt_floor", "stale_paths",
        "stale_evidence",
    ):
        structural.pop(key, None)
    return hashlib.sha256(
        _canonical(structural).encode("utf-8")
    ).hexdigest()


def _latest_bound_helper_receipt_indexes(record: dict) -> tuple[dict[str, int], dict[str, int]]:
    """Return index lookups for helper-receipt resolution by id and item."""
    receipts = record.get("helper_receipts") or []
    receipt_index_by_id: dict[str, int] = {}
    latest_receipt_index_by_item: dict[str, int] = {}
    for index, value in enumerate(receipts):
        if not isinstance(value, dict):
            continue
        execution_id = str(value.get("execution_id") or "").strip()
        if execution_id:
            receipt_index_by_id[execution_id] = index
        item_ids = list(dict.fromkeys([
            *(
                str(item_id) for item_id in (value.get("requested_checklist_ids") or [])
                if str(item_id).strip()
            ),
            *(
                str(item_id) for item_id in (value.get("checklist_ids") or [])
                if str(item_id).strip()
            ),
        ]))
        for item_id in item_ids:
            latest_receipt_index_by_item[item_id] = index
    return receipt_index_by_id, latest_receipt_index_by_item


def _receipt_evidence_class(receipt: object) -> str:
    """Return the complementary evidence class for one helper receipt.

    Advisory notes do not supersede worker or verification receipts, and a
    later advisory receipt must not hide an interrupted write of the same
    item.  These classes share an item id but are not one timeline.
    """
    if not isinstance(receipt, dict):
        return "work"
    completion = receipt.get("completion_receipt")
    completion = completion if isinstance(completion, dict) else {}
    mode = str(
        receipt.get("execution_mode")
        or completion.get("execution_mode")
        or ""
    ).strip().lower()
    if (
        mode == "operator_workspace"
        or str(receipt.get("role") or "").strip().lower() == "operator"
    ):
        return "operator"
    return "advisory" if mode == "advisory" else "work"


def _receipt_is_latest_for_item(record: dict, receipt: object, item_id: object,
                               receipt_index_by_id: dict[str, int],
                               latest_receipt_index_by_item: dict[str, int]) -> bool:
    """Return whether ``receipt`` is the newest same-class bound evidence."""
    if not isinstance(receipt, dict):
        return False
    normalized_item_id = str(item_id or "").strip()
    if not normalized_item_id:
        return False
    execution_id = str(receipt.get("execution_id") or "").strip()
    if not execution_id:
        return False
    receipt_index = receipt_index_by_id.get(execution_id)
    if receipt_index is None:
        return False
    evidence_class = _receipt_evidence_class(receipt)
    latest_index = None
    for index, other in enumerate(record.get("helper_receipts") or []):
        if (
            isinstance(other, dict)
            and _receipt_is_bound_to_item(other, normalized_item_id)
            and _receipt_evidence_class(other) == evidence_class
        ):
            latest_index = index
    return latest_index == receipt_index


def _receipt_after_stale_boundary(
    item: dict, receipt: dict, receipt_index_by_id: dict[str, int],
) -> bool:
    """Return whether ``receipt`` was recorded after the stale boundary."""
    if not bool(item.get("stale")):
        return True
    stale_by_receipt = str(item.get("stale_by_receipt") or "").strip()
    if stale_by_receipt:
        stale_index = receipt_index_by_id.get(stale_by_receipt)
        if stale_index is None:
            return False
    else:
        try:
            stale_index = int(item.get("stale_receipt_floor"))
        except (TypeError, ValueError):
            return False
    receipt_index = receipt_index_by_id.get(str(receipt.get("execution_id") or "").strip())
    return receipt_index is not None and receipt_index > stale_index


_LOCKED_VERIFY_COMMAND_RE = re.compile(
    r"(?i)((?:python3?)\s+(?:-m\s+(?:pytest|unittest)\b|[^\s`'\";|&]+\.py\b).*)"
)
_LOCKED_PYTHON_MODULE_COMMAND_RE = re.compile(
    r"(?i)^(?:(?:[A-Z_][A-Z0-9_]*=\S+)\s+)*python3?\s+-m\s+"
    r"[A-Z_][A-Z0-9_.-]*(?:\s+[^;&|><\r\n]+)*$"
)
_LOCKED_PYTHON_SCRIPT_COMMAND_RE = re.compile(
    r"(?i)^(?:(?:[A-Z_][A-Z0-9_]*=\S+)\s+)*python3?\s+"
    r"[^\s;&|><\r\n]+\.py(?:\s+[^;&|><\r\n]+)*$"
)
_LOCKED_READONLY_GIT_COMMAND_RE = re.compile(
    r"(?i)^git(?:\s+-C\s+(?:'[^']+'|\"[^\"]+\"|\S+))?\s+(?:"
    r"(?:diff|status|rev-list|rev-parse|log|show|ls-files|ls-tree|check-ignore|check-attr)"
    r"(?:\s+[^;&|><\r\n]+)*|remote(?:\s+-v)?)$"
)
_LOCKED_VERIFY_INLINE_CODE_RE = re.compile(r"`([^`\r\n]+)`")
_LOCKED_VERIFY_EXACT_MARKER_RE = re.compile(
    r"(?i)\b(?:run|runs|execute|executes)\s+exactly\s*:\s*([^\r\n]+)"
)
_LOCKED_VERIFY_STOPWORDS = {
    "is", "are", "executed", "execute", "once", "through", "then",
    "and", "with", "from", "via", "before", "after", "must", "should",
    "complete", "completes", "completed", "successfully", "succeed", "succeeds",
    "exit", "exits", "exited", "return", "returns", "returned",
}


def _normalize_locked_verification_command(command: object) -> str:
    """Return one stable verification command without changing shell case.

    Exact verification commands are executable contracts.  Environment names,
    paths, and quoted arguments can be case-sensitive, so normalization may
    remove wrapper noise and collapse whitespace but must never lowercase the
    command that the verification runner will execute.
    """
    text = str(command or "").strip().strip("`").strip()
    text = text.rstrip(".,;")
    wrapped = re.match(
        r"(?i)^(?:/bin/)?(?:ba)?sh\s+-lc\s+['\"](.+)['\"]\s*$",
        text,
    )
    if wrapped:
        text = wrapped.group(1).strip()
    leading = re.match(
        r"^(?P<executable>(?:\"[^\"\r\n]+\"|'[^'\r\n]+'|\S+))"
        r"(?P<arguments>\s+.*)$",
        text,
    )
    if leading:
        executable = leading.group("executable").strip("'\"")
        portable = executable.replace("\\", "/")
        basename = portable.rsplit("/", 1)[-1].casefold()
        if (
            "/" in portable
            and basename in {"python", "python3", "python.exe", "python3.exe"}
        ):
            # Verification runs in TQ's disposable mirror, where the
            # interpreter-neutral shim binds the project's existing toolchain.
            # Persisting a host-specific venv path makes an otherwise portable
            # managed contract impossible to replay after a restart or on WSL.
            text = "python" + leading.group("arguments")
    return re.sub(r"\s+", " ", text).strip()


def verification_command_is_bounded(command: object) -> bool:
    """Return whether one literal command may enter the typed verifier.

    The managed contract is operator-approved authority, but it must still be
    incapable of smuggling shell composition or a mutating Git verb into the
    exact-command runner. Project module smoke commands execute in TQ's
    disposable verification root with networking disabled by default.
    """
    normalized = _normalize_locked_verification_command(command)
    if not normalized or re.search(r"[;&|><\r\n]", normalized):
        return False
    return bool(
        _LOCKED_PYTHON_MODULE_COMMAND_RE.fullmatch(normalized)
        or _LOCKED_PYTHON_SCRIPT_COMMAND_RE.fullmatch(normalized)
        or _LOCKED_READONLY_GIT_COMMAND_RE.fullmatch(normalized)
    )


def _extract_required_verification_commands(*texts: object) -> list[str]:
    """Lock bounded exact verification commands named in the task contract.

    Inline Python module commands and demonstrably read-only Git inspection
    commands are accepted in addition to test runners. Mutating Git verbs and
    shell control operators remain outside this derived execution contract.
    """
    commands: list[str] = []
    blobs: list[str] = []
    for raw in texts:
        if isinstance(raw, (list, tuple)):
            blobs.extend(str(value or "") for value in raw)
        else:
            blobs.append(str(raw or ""))
    for blob in blobs:
        if not blob.strip():
            continue
        inline_commands = [
            match.group(1)
            for match in _LOCKED_VERIFY_INLINE_CODE_RE.finditer(blob)
            if verification_command_is_bounded(match.group(1))
        ]
        for candidate in inline_commands:
            command = _normalize_locked_verification_command(candidate)
            if (
                verification_command_is_bounded(command)
                and command not in commands
            ):
                commands.append(command)
        prose = _LOCKED_VERIFY_INLINE_CODE_RE.sub(" ", blob)
        for match in _LOCKED_VERIFY_EXACT_MARKER_RE.finditer(prose):
            candidate = _normalize_locked_verification_command(match.group(1))
            tokens = candidate.split()
            kept = tokens[:3]
            for token in tokens[3:]:
                bare = token.strip("`'\"").rstrip(".,;")
                if bare.lower() in _LOCKED_VERIFY_STOPWORDS:
                    break
                kept.append(bare)
            command = _normalize_locked_verification_command(" ".join(kept))
            if (
                verification_command_is_bounded(command)
                and command not in commands
            ):
                commands.append(command)
        for match in _LOCKED_VERIFY_COMMAND_RE.finditer(prose):
            tokens = match.group(1).split()
            kept = tokens[:3]
            for token in tokens[3:]:
                bare = token.strip("`'\"").rstrip(".,;")
                if bare.lower() in _LOCKED_VERIFY_STOPWORDS:
                    break
                kept.append(bare)
            command = _normalize_locked_verification_command(" ".join(kept))
            if (
                verification_command_is_bounded(command)
                and command not in commands
            ):
                commands.append(command)
    return commands[:8]


def effective_required_verification_commands(checklist_item: object) -> list[str]:
    """Return the literal commands currently required by one checklist item.

    Verification commands are derived data: their authoritative source is the
    item text and acceptance criteria.  Re-deriving them lets operations saved
    by older builds recover case-sensitive shell text without rewriting their
    durable contract, progress, or receipts.  Stored commands remain a fallback
    for contracts that did not spell a command out in prose.
    """
    if not isinstance(checklist_item, dict) or not checklist_item.get(
        "verification_gate"
    ):
        return []
    criteria = checklist_item.get("acceptance_criteria") or []
    if not isinstance(criteria, list):
        criteria = []
    derived = _extract_required_verification_commands(
        checklist_item.get("text") or "",
        *[str(value or "") for value in criteria],
    )
    if derived:
        return derived
    stored: list[str] = []
    for value in checklist_item.get("required_verification_commands") or []:
        command = _normalize_locked_verification_command(value)
        if verification_command_is_bounded(command) and command not in stored:
            stored.append(command)
    return stored[:8]


def _verification_command_satisfies(observed: object, required: str) -> bool:
    """Return whether an observed receipt command still proves ``required``."""
    observed_command = _normalize_locked_verification_command(observed)
    required_command = _normalize_locked_verification_command(required)
    if not required_command:
        return True
    if (
        observed_command == required_command
        or required_command in observed_command
    ):
        return True
    required_tokens = required_command.split()
    observed_tokens = set(observed_command.split())
    return bool(required_tokens) and all(
        token in observed_tokens for token in required_tokens
    )


def _late_delivered_steering_after_current_review(record: dict) -> bool:
    """Return whether delivered steering is newer than this round's reports."""
    steering = [
        item for item in record.get("steering") or []
        if isinstance(item, dict) and item.get("delivered")
    ]
    current_round = int(record.get("review_round") or 0)
    reports = [
        report for report in record.get("reports") or []
        if isinstance(report, dict)
        and int(report.get("review_round") or 0) == current_round
        and str(report.get("at") or "").strip()
    ]
    if not reports or not steering:
        return False
    latest_report_at = max(str(report.get("at") or "") for report in reports)
    return any(
        str(item.get("at") or "") > latest_report_at
        for item in steering
    )


def _steering_blocks_completion(record: dict) -> str:
    """Return why current operator steering forbids successful completion.

    Steering is a course change. It must not be ignored as leftover chat, and
    a committee that reported before the latest steer cannot notarize the
    previous course.
    """
    steering = [
        item for item in record.get("steering") or []
        if isinstance(item, dict)
    ]
    if any(not item.get("delivered") for item in steering):
        return (
            "Operator steering is pending; acknowledge and act on it before "
            "completion. Steering is a course change, not leftover chat."
        )
    if _late_delivered_steering_after_current_review(record):
        return (
            "Operator steering arrived after the current review committee; "
            "a new review round is required before completion"
        )
    return ""


def _execution_has_begun(record: dict) -> bool:
    """Return whether Start has already authorized a work cycle."""
    if record.get("state") in {"running", "repairing", "reviewing"}:
        return True
    if str(record.get("paused_from_state") or "").strip():
        return True
    if record.get("helper_receipts"):
        return True
    supervisor = record.get("supervisor") or {}
    return int(supervisor.get("lifetime_turn_count") or 0) > 0


def _course_field_values(contract: object) -> dict:
    data = contract if isinstance(contract, dict) else {}

    def _strings(key: str) -> list[str]:
        return [
            str(value).strip()
            for value in data.get(key) or []
            if str(value).strip()
        ]

    return {
        "objective": str(data.get("objective") or "").strip(),
        "deliverables": _strings("deliverables"),
        "constraints": _strings("constraints"),
        "non_goals": _strings("non_goals"),
        "decisions": _strings("decisions"),
    }


def _item_theory_signature(item: object) -> tuple:
    data = item if isinstance(item, dict) else {}

    def _strings(key: str) -> tuple[str, ...]:
        return tuple(
            str(value).strip()
            for value in data.get(key) or []
            if str(value).strip()
        )

    return (
        _strings("acceptance_criteria"),
        _strings("owned_paths"),
        bool(data.get("verification_gate")),
        _strings("required_verification_commands"),
    )


def _passed_owned_path_overlap(checklist: list, new_items: list) -> list[str]:
    """Return path claims that collide with completed operator decisions.

    A waived item is not unfinished work, but its ownership cannot be silently
    reclaimed by an orchestrator or reviewer suggestion. Only the operator may
    reverse the waiver; until then it reserves the same scope as a passed item.
    """
    passed_paths = [
        (str(item.get("id") or ""), str(path).strip())
        for item in checklist
        if isinstance(item, dict)
        and item.get("status") in {"passed", "waived"}
        for path in item.get("owned_paths") or []
        if str(path).strip()
    ]
    overlapping = []
    for item in new_items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        for path in item.get("owned_paths") or []:
            owned = str(path).strip()
            if not owned:
                continue
            owner_id = next(
                (
                    owner_id
                    for owner_id, passed_path in passed_paths
                    if _receipt_paths_overlap(owned, passed_path)
                ),
                "",
            )
            if owner_id:
                overlapping.append(f"{item_id}:{owned} (owned by {owner_id})")
    return overlapping


def _active_owned_path_overlap(checklist: list, new_items: list) -> list[str]:
    """Return new-item path claims that collide with unfinished ownership.

    Managed workers must never compete for the same writable path. Exact text
    and identifier checks are insufficient because an orchestrator can describe
    the same repair twice using different wording. Passed ownership remains a
    separate policy: review repair may deliberately supersede it, while running
    expansion is handled by :func:`_passed_owned_path_overlap`.
    """
    claimed = [
        (str(item.get("id") or ""), str(path).strip())
        for item in checklist
        if isinstance(item, dict)
        and str(item.get("status") or "pending") not in {"passed", "waived"}
        for path in item.get("owned_paths") or []
        if str(path).strip()
    ]
    overlapping = []
    for item in new_items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        for path in item.get("owned_paths") or []:
            owned = str(path).strip()
            if not owned:
                continue
            collision = next(
                (
                    owner_id
                    for owner_id, claimed_path in claimed
                    if _receipt_paths_overlap(owned, claimed_path)
                ),
                "",
            )
            if collision:
                overlapping.append(f"{item_id}:{owned} (owned by {collision})")
            claimed.append((item_id, owned))
    return overlapping


def _receipt_is_bound_to_item(receipt: object, item_id: object) -> bool:
    """Return whether ``receipt`` is explicitly or implicitly bound to ``item_id``."""
    if not isinstance(receipt, dict):
        return False
    normalized_item_id = str(item_id or "").strip()
    if not normalized_item_id:
        return False
    bound_ids = {
        str(value)
        for value in [
            *(receipt.get("requested_checklist_ids") or []),
            *(receipt.get("checklist_ids") or []),
        ]
        if str(value).strip()
    }
    return normalized_item_id in bound_ids


def _latest_bound_verification_receipt_for_item(record: dict, item_id: object) -> dict | None:
    """Return the newest bound receipt that includes verification output for ``item_id``."""
    normalized_item_id = str(item_id or "").strip()
    if not normalized_item_id:
        return None
    checklist = record.get("contract", {}).get("checklist") or []
    item = next(
        (item for item in checklist if str(item.get("id") or "") == normalized_item_id),
        None,
    )
    if not isinstance(item, dict):
        return None
    receipt_index_by_id, _ = _latest_bound_helper_receipt_indexes(record)
    for receipt in reversed(record.get("helper_receipts") or []):
        if (
            not isinstance(receipt, dict)
            or str(receipt.get("role") or "").strip().lower() == "reviewer"
            or not _receipt_is_bound_to_item(receipt, normalized_item_id)
            or not receipt_matches_current_item_contract(
                record, receipt, normalized_item_id
            )
            or not _receipt_after_stale_boundary(
                item, receipt, receipt_index_by_id
            )
        ):
            continue
        completion = receipt.get("completion_receipt")
        completion = completion if isinstance(completion, dict) else {}
        verification = [
            value for value in completion.get("verification") or []
            if isinstance(value, dict)
        ]
        if verification:
            return receipt
    return None


def receipt_matches_current_item_contract(
    record: dict, receipt: object, item_id: object,
) -> bool:
    """Return whether ``receipt`` still proves the selected task contract.

    Legacy receipts retain the original operation-version behavior.  New
    receipts carry per-item hashes, allowing unrelated checklist expansion to
    preserve evidence without weakening invalidation when the selected item
    itself changes.
    """
    if not isinstance(receipt, dict):
        return False
    if int(receipt.get("contract_version") or 0) == int(
        record.get("contract_version") or 0
    ):
        return True
    item_key = str(item_id or "").strip()
    if not item_key:
        return False
    receipt_hashes = receipt.get("checklist_contract_hashes")
    if not isinstance(receipt_hashes, dict):
        return False
    recorded_hash = str(receipt_hashes.get(item_key) or "").strip()
    if not recorded_hash:
        return False
    current_item = next((
        item
        for item in record.get("contract", {}).get("checklist", [])
        if isinstance(item, dict) and str(item.get("id") or "") == item_key
    ), None)
    return bool(
        current_item
        and recorded_hash == _checklist_contract_hash(current_item)
    )


def _pending_changed_repair_verification_plan(
    record: dict,
    item: dict,
    item_by_id: dict[str, dict],
    receipt_index_by_id: dict[str, int],
) -> dict:
    """Return the next verification action for a pending, already-written task.

    A later worker can fail before changing anything.  That no-change receipt
    must not hide an earlier current-contract edit and make the conductor send
    another writer over the same paths.  This view is derived from durable
    receipts only: it does not change evidence or infer whether code is good.
    """
    item_id = str(item.get("id") or "").strip()
    if (
        not item_id
        or str(item.get("status") or "pending") not in {"pending", "blocked"}
        or not (item.get("owned_paths") or [])
    ):
        return {}

    receipts = record.get("helper_receipts") or []
    changed_index = -1
    changed_receipt: dict | None = None
    for index in range(len(receipts) - 1, -1, -1):
        receipt = receipts[index]
        receipt_mode = str(
            receipt.get("execution_mode") if isinstance(receipt, dict) else ""
        ).strip().lower()
        receipt_change_paths = (
            receipt.get("operator_attested_changed_paths") or []
            if receipt_mode == "operator_workspace" else
            receipt.get("observed_changed_paths") or []
        ) if isinstance(receipt, dict) else []
        if (
            not isinstance(receipt, dict)
            or str(receipt.get("role") or "").strip().lower() == "reviewer"
            or _receipt_evidence_class(receipt) == "advisory"
            or not receipt_change_paths
            or not _receipt_is_bound_to_item(receipt, item_id)
            or not receipt_matches_current_item_contract(record, receipt, item_id)
            or not _receipt_after_stale_boundary(
                item, receipt, receipt_index_by_id
            )
        ):
            continue
        changed_index = index
        changed_receipt = receipt
        break
    if changed_receipt is None:
        return {}

    completion = _mapping(changed_receipt.get("completion_receipt"))
    if bool(completion.get("structured")) and not bool(
        changed_receipt.get("interrupted") or completion.get("interrupted")
    ):
        # A completed writer can legitimately return a partial implementation
        # after exhausting its bounded tool steps.  When an exact owned file is
        # still absent, a read-only verification wave cannot create it and the
        # verifier preflight will (correctly) reject the assignment.  Do not
        # manufacture a verify-only deadlock in that case: the same checklist
        # owner may continue the bounded creation work.  Interrupted or
        # unstructured writes still take the conservative verify-first path.
        try:
            workspace_root = Path(
                str(record.get("workspace_root") or "")
            ).resolve(strict=True)
        except (OSError, RuntimeError, ValueError):
            workspace_root = None
        if workspace_root is not None:
            missing_owned_paths: list[str] = []
            for raw_path in item.get("owned_paths") or []:
                relative = str(raw_path or "").strip().replace("\\", "/")
                if (
                    not relative
                    or any(char in relative for char in "*?[")
                    or Path(relative).is_absolute()
                ):
                    continue
                try:
                    candidate = (workspace_root / relative).resolve(strict=False)
                    candidate.relative_to(workspace_root)
                except (OSError, RuntimeError, ValueError):
                    continue
                if not candidate.exists():
                    missing_owned_paths.append(relative)
            workspace_delta = _mapping(changed_receipt.get("workspace_delta"))
            reported_unobserved_paths = [
                str(value or "").strip().replace("\\", "/")
                for value in workspace_delta.get("reported_unobserved_paths") or []
                if str(value or "").strip()
            ]
            owned_paths = {
                str(value or "").strip().replace("\\", "/")
                for value in item.get("owned_paths") or []
                if str(value or "").strip()
            }
            continuation_paths = list(dict.fromkeys([
                *missing_owned_paths,
                *(
                    path for path in reported_unobserved_paths
                    if path in owned_paths
                ),
            ]))[:24]
            if continuation_paths:
                return {
                    "next_action": "continue_incomplete_write",
                    "verification_required": False,
                    "latest_changed_receipt_id": str(
                        changed_receipt.get("execution_id") or ""
                    )[:160],
                    "continuation_paths": continuation_paths,
                }

    dependent_gates = []
    locked_dependent_gates = []
    for candidate in item_by_id.values():
        dependencies = {
            str(value)
            for value in candidate.get("dependencies") or []
            if str(value).strip()
        }
        if not (
            bool(candidate.get("verification_gate"))
            and str(candidate.get("status") or "pending")
            in {"pending", "blocked"}
            and item_id in dependencies
        ):
            continue
        # Do not advertise a gate that is still locked behind unfinished
        # sibling work. Doing so makes the conductor retry an unavailable
        # verification instead of completing the independent sibling that
        # would unlock it. The current owner may remain pending here, but all
        # other gate dependencies must already be durably satisfied.
        if not all(
            dependency == item_id
            or str(_mapping(item_by_id.get(dependency)).get("status") or "")
            in {"passed", "waived"}
            for dependency in dependencies
        ):
            locked_dependent_gates.append(candidate)
            continue
        dependent_gates.append(candidate)
    if not dependent_gates:
        unlock_item_ids = list(dict.fromkeys(
            dependency
            for gate in locked_dependent_gates
            for dependency in (
                str(value)
                for value in gate.get("dependencies") or []
                if str(value).strip() and str(value) != item_id
            )
            if str(
                _mapping(item_by_id.get(dependency)).get("status") or ""
            ) == "pending"
            and all(
                str(
                    _mapping(item_by_id.get(str(prerequisite))).get("status")
                    or ""
                ) in {"passed", "waived"}
                for prerequisite in (
                    _mapping(item_by_id.get(dependency)).get("dependencies")
                    or []
                )
            )
        ))[:12]
        if unlock_item_ids:
            return {
                "next_action": "complete_gate_prerequisite",
                "verification_required": False,
                "latest_changed_receipt_id": str(
                    changed_receipt.get("execution_id") or ""
                )[:160],
                "verification_gate_ids": [
                    str(gate.get("id") or "")
                    for gate in locked_dependent_gates
                    if str(gate.get("id") or "").strip()
                ][:12],
                "unlock_item_ids": unlock_item_ids,
            }
        return {}
    required_commands = list(dict.fromkeys(
        command
        for gate in dependent_gates
        for command in effective_required_verification_commands(gate)
    ))[:8]
    # A failed verification can reopen more than one precise owner covered by
    # the same gate.  When one of those owners later changes, the next locked
    # verification must be bound to every sibling that the failed receipt
    # reopened.  Otherwise the gate can pass while a sibling remains stale
    # forever, leaving the repair barrier impossible to reconcile without an
    # unnecessary second writer.
    dependent_gate_ids = {
        str(gate.get("id") or "").strip()
        for gate in dependent_gates
        if str(gate.get("id") or "").strip()
    }
    active_repair_ids = {
        str(value).strip()
        for value in record.get("active_repair_item_ids") or []
        if str(value).strip()
    }
    sibling_repair_targets = []
    for candidate_id in active_repair_ids:
        if candidate_id == item_id:
            continue
        candidate = item_by_id.get(candidate_id)
        if (
            not isinstance(candidate, dict)
            or candidate.get("verification_gate")
            or str(candidate.get("status") or "pending")
            not in {"pending", "blocked"}
            or not bool(candidate.get("stale"))
        ):
            continue
        stale_receipt_id = str(
            candidate.get("stale_by_receipt") or ""
        ).strip()
        stale_receipt_index = receipt_index_by_id.get(stale_receipt_id)
        if stale_receipt_index is None:
            continue
        stale_receipt = receipts[stale_receipt_index]
        reopened_ids = {
            str(value).strip()
            for value in stale_receipt.get("reopened_owner_item_ids") or []
            if str(value).strip()
        }
        if candidate_id not in reopened_ids or not any(
            _receipt_is_bound_to_item(stale_receipt, gate_id)
            for gate_id in dependent_gate_ids
        ):
            continue
        candidate_owned_paths = [
            _receipt_path(value)
            for value in candidate.get("owned_paths") or []
            if _receipt_path(value)
        ]
        if not any(
            _failed_gate_precisely_targets_owner(owned_path, watch_path)
            for gate in dependent_gates
            for watch_path in gate.get("watch_paths") or []
            for owned_path in candidate_owned_paths
        ):
            continue
        sibling_repair_targets.append(candidate)
    sibling_repair_targets.sort(
        key=lambda candidate: str(candidate.get("id") or "")
    )
    verification_targets = [
        item, *sibling_repair_targets, *dependent_gates,
    ]

    changed_paths = [
        str(value)[:500]
        for value in changed_receipt.get("observed_changed_paths") or []
        if str(value).strip()
    ]
    verification_paths = list(dict.fromkeys([
        *changed_paths,
        *(
            str(value)[:500] for value in item.get("owned_paths") or []
            if str(value).strip()
        ),
        *(
            str(value)[:500]
            for target in sibling_repair_targets
            for value in target.get("owned_paths") or []
            if str(value).strip()
        ),
        *(
            str(value)[:500]
            for gate in dependent_gates
            for value in gate.get("watch_paths") or []
            if str(value).strip()
        ),
    ]))[:24]
    latest_command_results: dict[str, tuple[dict, dict]] = {}
    latest_unlocked_receipt: tuple[dict, list[dict]] | None = None
    for receipt in receipts[changed_index:]:
        if (
            not isinstance(receipt, dict)
            or bool(receipt.get("interrupted"))
            or not all(
                _receipt_is_bound_to_item(
                    receipt, str(target.get("id") or "")
                )
                and receipt_matches_current_item_contract(
                    record, receipt, str(target.get("id") or "")
                )
                and _receipt_after_stale_boundary(
                    target, receipt, receipt_index_by_id
                )
                for target in verification_targets
            )
        ):
            continue
        completion = _mapping(receipt.get("completion_receipt"))
        entries = [
            value for value in completion.get("verification") or []
            if isinstance(value, dict) and bool(value.get("server_observed"))
        ]
        if not entries:
            continue
        if required_commands:
            for required_command in required_commands:
                for entry in entries:
                    if _verification_command_satisfies(
                        entry.get("command"), required_command,
                    ):
                        latest_command_results[required_command] = (
                            receipt, entry,
                        )
        else:
            latest_unlocked_receipt = (receipt, entries)

    latest_results = (
        [latest_command_results[command] for command in required_commands
         if command in latest_command_results]
        if required_commands
        else (
            [
                (latest_unlocked_receipt[0], entry)
                for entry in latest_unlocked_receipt[1]
            ]
            if latest_unlocked_receipt else []
        )
    )

    def _observed_entry_passed(entry: dict) -> bool:
        status = str(entry.get("status") or "").strip().lower()
        try:
            exit_code = int(entry.get("exit_code"))
        except (TypeError, ValueError):
            exit_code = 0 if status in {"passed", "ok"} else 1
        return status in {"passed", "ok"} and exit_code == 0

    if latest_results and (
        not required_commands
        or len(latest_results) == len(required_commands)
    ):
        failed_results = [
            (receipt, entry) for receipt, entry in latest_results
            if not _observed_entry_passed(entry)
        ]
        if not failed_results:
            return {}
        latest_failed_receipt = failed_results[-1][0]
        return {
            "next_action": "repair_failed_verification",
            "verification_required": False,
            "latest_changed_receipt_id": str(
                changed_receipt.get("execution_id") or ""
            )[:160],
            "failed_verification_receipt_id": str(
                latest_failed_receipt.get("execution_id") or ""
            )[:160],
            "repair_target_ids": [item_id],
            "repair_paths": verification_paths,
            "failed_verification": [
                {
                    "command": str(entry.get("command") or "")[:1000],
                    "status": str(entry.get("status") or "")[:80],
                    "exit_code": entry.get("exit_code"),
                    "summary": str(entry.get("summary") or "")[-2500:],
                }
                for _, entry in failed_results
            ][:8],
        }

    return {
        "next_action": "verify_changed_repair",
        "verification_required": True,
        "latest_changed_receipt_id": str(
            changed_receipt.get("execution_id") or ""
        )[:160],
        "verification_target_ids": [
            str(target.get("id") or "")
            for target in verification_targets
            if str(target.get("id") or "").strip()
        ][:12],
        "verification_paths": verification_paths,
        "verification_commands": required_commands,
    }


def _workspace_git_prefix(root: Path) -> list[str]:
    """Use host Git for a Windows-mounted worktree when it is available.

    Windows Git applies the checkout's platform line-ending policy. Running a
    separate Linux Git over the same DrvFS files can otherwise report every
    CRLF checkout as modified even while the host worktree is clean. Native
    Linux workspaces keep using native Git.
    """
    text = root.resolve(strict=False).as_posix()
    if os.name != "nt":
        match = re.fullmatch(r"/mnt/([A-Za-z])(?:/(.*))?", text)
        windows_git = shutil.which("git.exe")
        if match and windows_git:
            suffix = str(match.group(2) or "").replace("/", "\\")
            windows_root = f"{match.group(1).upper()}:\\{suffix}"
            return [windows_git, "-C", windows_root]
    return [shutil.which("git") or "git", "-C", str(root)]


def _git_status_entries_are_stat_only(
    git: list[str], entries: list[str], *, timeout: int = 5,
) -> bool:
    """Confirm a narrow DrvFS false-dirty status without hiding real changes."""
    if not (
        entries
        and len(entries) <= 256
        and all(line.startswith(" M ") for line in entries)
    ):
        return False
    try:
        unstaged = subprocess.run(
            [*git, "diff", "--quiet", "--", "."],
            check=False, capture_output=True, text=True, timeout=timeout,
        )
        staged = subprocess.run(
            [*git, "diff", "--cached", "--quiet", "--", "."],
            check=False, capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return unstaged.returncode == 0 and staged.returncode == 0


def _workspace_provenance(workspace_root: str) -> dict:
    """Capture a bounded, read-only baseline for dirty-worktree attribution."""
    root = Path(workspace_root)
    if not root.is_dir():
        return {"kind": "directory", "captured_at": _now(), "available": False}
    try:
        git = _workspace_git_prefix(root)
        inside = subprocess.run(
            [*git, "rev-parse", "--is-inside-work-tree"],
            check=False, capture_output=True, text=True, timeout=5,
        )
        head = subprocess.run(
            [*git, "rev-parse", "HEAD"],
            check=False, capture_output=True, text=True, timeout=5,
        )
        ignored = subprocess.run(
            [*git, "check-ignore", "-q", "--", "."],
            check=False, capture_output=True, text=True, timeout=5,
        )
        status = subprocess.run(
            [*git, "status", "--porcelain=v1",
             "--untracked-files=normal", "--", "."],
            check=False, capture_output=True, text=True, timeout=8,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {
            "kind": "directory",
            "captured_at": _now(),
            "available": True,
            "attribution_available": False,
            "reason": "git status unavailable",
        }
    if (
        inside.returncode != 0
        or inside.stdout.strip().lower() != "true"
        or status.returncode != 0
    ):
        # A standalone workspace does not have to be a Git repository.  The
        # old shape conflated "not version controlled" with "directory does
        # not exist", leaving newly bootstrapped operation workspaces marked
        # unavailable forever even after workers populated them.
        return {
            "kind": "directory",
            "captured_at": _now(),
            "available": True,
            "attribution_available": False,
            "reason": "workspace is not a Git worktree",
        }
    if ignored.returncode == 0:
        # A managed workspace may intentionally live in an ignored test/output
        # directory under a much larger repository. Reporting the parent
        # repository's entire dirty tree as this workspace's provenance is
        # both incorrect and expensive to persist/prompt. Treat this scope as
        # a standalone directory instead.
        return {
            "kind": "directory",
            "captured_at": _now(),
            "available": True,
            "attribution_available": False,
            "reason": "workspace is ignored by its containing Git worktree",
        }
    entries = [line[:2000] for line in status.stdout.splitlines() if line.strip()]
    status_reconciled = _git_status_entries_are_stat_only(git, entries)
    if status_reconciled:
        entries = []
    file_hashes = {}
    hash_budget = 32 * 1024 * 1024
    for line in entries[:200]:
        relative = line[3:].strip()
        if " -> " in relative:
            relative = relative.rsplit(" -> ", 1)[-1]
        relative = relative.strip('"')
        candidate = root / relative
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(root.resolve())
            size = resolved.stat().st_size
            if (
                not resolved.is_file() or resolved.is_symlink()
                or size > 4 * 1024 * 1024 or size > hash_budget
            ):
                continue
            digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
            file_hashes[relative] = {"sha256": digest, "bytes": size}
            hash_budget -= size
        except (OSError, RuntimeError, ValueError):
            continue
    return {
        "kind": "git",
        "captured_at": _now(),
        "available": True,
        "head": head.stdout.strip()[:80] if head.returncode == 0 else "",
        "unborn": head.returncode != 0,
        "dirty": bool(entries),
        "entry_count": len(entries),
        "entries": entries[:500],
        "file_hashes": file_hashes,
        "truncated": len(entries) > 500,
        "status_reconciled": status_reconciled,
    }


def _record_path(operation_id: str) -> Path:
    if not isinstance(operation_id, str) or not _SAFE_ID.fullmatch(operation_id):
        raise ManagedOperationError("Invalid managed operation id")
    return _STATE_ROOT / f"{operation_id}.json"


def _portable_workspace_path(value: str | None) -> str:
    """Resolve a real workspace without silently accepting a filesystem root.

    Windows drive paths are translated when TQ is running inside WSL.  This
    supports the portable app's normal Windows UI -> Linux bridge boundary.
    """
    raw = str(value or str(_ROOT)).strip()
    if os.name != "nt" and re.match(r"^[A-Za-z]:[\\/]", raw):
        drive, tail = raw[0].lower(), raw[2:].replace("\\", "/").lstrip("/")
        raw = f"/mnt/{drive}/{tail}"
    path = Path(raw).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise ManagedOperationError("Workspace root must be an existing directory")
    anchor = Path(path.anchor).resolve()
    if path == anchor:
        raise ManagedOperationError("A filesystem root cannot be an operation workspace")
    return str(path)


def _normalize_checklist(items) -> list[dict]:
    if items is None:
        return []
    if not isinstance(items, list) or len(items) > 200:
        raise ManagedOperationError("checklist must be a list of at most 200 items")
    out = []
    seen = set()
    for index, item in enumerate(items, 1):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            raise ManagedOperationError("Each checklist item must be text or an object")
        assignment = item.get("assignment")
        assignment = assignment if isinstance(assignment, dict) else {}
        item_id = str(
            item.get("id") or item.get("item_id") or f"item-{index}"
        ).strip()[:80]
        text = str(
            item.get("text")
            or item.get("description")
            or item.get("title")
            or item.get("objective")
            or ""
        ).strip()[:2000]
        if not item_id or item_id in seen or not text:
            raise ManagedOperationError("Checklist ids must be unique and checklist text is required")
        seen.add(item_id)
        status = str(item.get("status") or "pending").lower()
        if status not in {"pending", "passed", "waived", "blocked"}:
            raise ManagedOperationError(f"Invalid checklist status: {status}")
        acceptance_criteria = item.get("acceptance_criteria")
        if acceptance_criteria is None:
            acceptance_criteria = assignment.get("acceptance_criteria")
        owned_paths = item.get("owned_paths")
        if owned_paths is None:
            owned_paths = assignment.get("owned_paths")
        dependencies = item.get("dependencies")
        if dependencies is None:
            dependencies = item.get("depends_on")

        def _list_or_single_string(value):
            if value is None:
                return []
            if isinstance(value, str):
                return [value] if value.strip() else []
            return value

        acceptance_criteria = _list_or_single_string(acceptance_criteria)
        owned_paths = _list_or_single_string(owned_paths)
        dependencies = _list_or_single_string(dependencies)
        if not all(isinstance(value, list) for value in (
            acceptance_criteria, owned_paths, dependencies,
        )):
            raise ManagedOperationError(
                "Checklist acceptance_criteria, owned_paths, and dependencies "
                "must be lists or single strings"
            )
        priority = str(item.get("priority") or "medium").strip().lower()
        if priority not in SUGGESTION_PRIORITIES:
            raise ManagedOperationError(f"Invalid checklist priority: {priority}")
        work_shape = str(item.get("work_shape") or "auto").strip().lower()
        if work_shape not in WORK_SHAPES:
            raise ManagedOperationError(
                f"Invalid checklist work_shape: {work_shape}. Expected one of: "
                f"{', '.join(sorted(WORK_SHAPES))}"
            )
        review_after = item.get("review_after", False)
        if not isinstance(review_after, bool):
            raise ManagedOperationError("Checklist review_after must be a boolean")
        verification_gate = item.get("verification_gate", False)
        if not isinstance(verification_gate, bool):
            raise ManagedOperationError("Checklist verification_gate must be a boolean")
        watch_paths = item.get("watch_paths")
        if watch_paths is None:
            watch_paths = owned_paths if verification_gate else []
        if not isinstance(watch_paths, list):
            raise ManagedOperationError("Checklist watch_paths must be a list")
        stale_paths = item.get("stale_paths") or []
        if not isinstance(stale_paths, list):
            stale_paths = []
        required_artifact_kinds = item.get("required_artifact_kinds") or []
        required_artifact_kinds = _list_or_single_string(
            required_artifact_kinds
        )
        if not isinstance(required_artifact_kinds, list):
            raise ManagedOperationError(
                "Checklist required_artifact_kinds must be a list or string"
            )
        required_artifact_kinds = [
            str(value).strip().lower()
            for value in required_artifact_kinds
            if str(value).strip()
        ]
        unsupported_artifact_kinds = sorted(
            set(required_artifact_kinds) - REQUIRED_ARTIFACT_KINDS
        )
        if unsupported_artifact_kinds:
            raise ManagedOperationError(
                "Unsupported required artifact kind: "
                + ", ".join(unsupported_artifact_kinds)
            )
        required_tools = _list_or_single_string(
            item.get("required_tools") or []
        )
        if not isinstance(required_tools, list):
            raise ManagedOperationError(
                "Checklist required_tools must be a list or string"
            )
        normalized_required_tools: list[str] = []
        for value in required_tools:
            tool_name = str(value or "").strip()
            if (
                not tool_name
                or len(tool_name) > 128
                or any(char in tool_name for char in ("\x00", "\r", "\n"))
            ):
                raise ManagedOperationError(
                    "Checklist required_tools contains an invalid tool name"
                )
            if tool_name not in normalized_required_tools:
                normalized_required_tools.append(tool_name)
        required_image_viewport = item.get("required_image_viewport") or {}
        if not isinstance(required_image_viewport, dict):
            raise ManagedOperationError(
                "Checklist required_image_viewport must be an object"
            )
        if required_image_viewport:
            raw_width = required_image_viewport.get("width")
            raw_height = required_image_viewport.get("height")
            if isinstance(raw_width, bool) or isinstance(raw_height, bool):
                raise ManagedOperationError(
                    "Checklist required_image_viewport dimensions must be integers"
                )
            try:
                viewport_width = int(raw_width)
                viewport_height = int(raw_height)
            except (TypeError, ValueError) as exc:
                raise ManagedOperationError(
                    "Checklist required_image_viewport dimensions must be integers"
                ) from exc
            if not (
                320 <= viewport_width <= 3840
                and 240 <= viewport_height <= 2160
            ):
                raise ManagedOperationError(
                    "Checklist required_image_viewport must be between "
                    "320x240 and 3840x2160"
                )
            required_image_viewport = {
                "width": viewport_width,
                "height": viewport_height,
            }
        out.append({
            "id": item_id,
            "text": text,
            "status": status,
            "evidence": str(item.get("evidence") or "")[:8000],
            "priority": priority,
            "work_shape": work_shape,
            "rationale": str(item.get("rationale") or "").strip()[:4000],
            "acceptance_criteria": [
                str(value).strip()[:1000] for value in acceptance_criteria
                if str(value).strip()
            ][:20],
            "owned_paths": [
                str(value).strip()[:1000] for value in owned_paths
                if str(value).strip()
            ][:32],
            "dependencies": [
                str(value).strip()[:80] for value in dependencies
                if str(value).strip()
            ][:32],
            "wave": str(item.get("wave") or "").strip()[:80],
            "review_after": review_after,
            "verification_gate": verification_gate,
            "required_verification_commands": (
                _extract_required_verification_commands(
                    text,
                    *[str(value) for value in acceptance_criteria],
                )
                if verification_gate else []
            ),
            "required_artifact_kinds": list(dict.fromkeys(
                required_artifact_kinds
            ))[:8],
            "required_tools": normalized_required_tools[:16],
            "required_image_viewport": required_image_viewport,
            "watch_paths": [
                str(value).strip()[:1000] for value in watch_paths
                if str(value).strip()
            ][:64],
            "stale": bool(item.get("stale", False)),
            "stale_at": str(item.get("stale_at") or "")[:80],
            "stale_reason": str(item.get("stale_reason") or "")[:2000],
            "stale_by_receipt": str(item.get("stale_by_receipt") or "")[:160],
            **({
                "stale_receipt_floor": int(item["stale_receipt_floor"]),
            } if isinstance(item.get("stale_receipt_floor"), int) else {}),
            "stale_paths": [
                str(value).strip()[:1000]
                for value in stale_paths
                if str(value).strip()
            ][:64],
            "stale_evidence": str(item.get("stale_evidence") or "")[:8000],
        })
    return out


def _validate_checklist_dependencies(checklist) -> None:
    """Reject dangling, self-referential, and cyclic checklist dependencies.

    Dependency names are durable execution barriers, so silently accepting a
    model-authored alias that is not an actual checklist id can strand an
    otherwise ready operation with no dependency-ready work.
    """
    by_id = {
        str(item.get("id") or ""): item
        for item in checklist or []
        if str(item.get("id") or "")
    }
    for item_id, item in by_id.items():
        for dependency in item.get("dependencies") or []:
            dependency = str(dependency or "")
            if dependency == item_id:
                raise ManagedOperationError(
                    f"Checklist item {item_id} cannot depend on itself"
                )
            if dependency not in by_id:
                raise ManagedOperationError(
                    f"Checklist item {item_id} has unknown dependency: {dependency}"
                )

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(item_id: str) -> None:
        if item_id in visited:
            return
        if item_id in visiting:
            raise ManagedOperationError("Checklist dependencies contain a cycle")
        visiting.add(item_id)
        for dependency in by_id[item_id].get("dependencies") or []:
            visit(str(dependency))
        visiting.remove(item_id)
        visited.add(item_id)

    for item_id in by_id:
        visit(item_id)


def unsatisfied_checklist_dependencies(
    record: dict, item_id: str, *, satisfying_item_ids=(),
) -> list[str]:
    """Return prerequisite ids that do not yet authorize ``item_id``.

    ``passed`` and operator-``waived`` prerequisites are complete. A caller
    may additionally supply ids satisfied atomically by the same bounded
    verification assignment; normal checklist reconciliation deliberately
    supplies none, so a dependent item cannot be marked passed early.
    """
    checklist = [
        item for item in (record.get("contract", {}).get("checklist") or [])
        if isinstance(item, dict)
    ]
    item_by_id = {
        str(item.get("id") or ""): item
        for item in checklist
        if str(item.get("id") or "").strip()
    }
    item = item_by_id.get(str(item_id or ""))
    if not item:
        return []
    satisfying = {
        str(value) for value in satisfying_item_ids if str(value).strip()
    }
    return [
        dependency_id
        for dependency_id in (
            str(value) for value in (item.get("dependencies") or [])
            if str(value).strip()
        )
        if dependency_id not in satisfying
        and str(
            (item_by_id.get(dependency_id) or {}).get("status") or "pending"
        ).lower() not in {"passed", "waived"}
    ]


def _incomplete_task_contract_reasons(checklist) -> dict[str, list[str]]:
    """Return exact missing fields or gates for weak pending task contracts.

    ``require_task_contracts`` is intended for repository-wide managed work,
    where a displayed wave plan must survive into durable state.  Acceptance
    criteria and ownership alone prevent unsafe writes, but missing rationale
    and wave metadata still let a phase gate fire halfway through the wave.
    """
    details: dict[str, list[str]] = {}
    for item in checklist or []:
        if item.get("status") != "pending":
            continue
        reasons: list[str] = []
        if not item.get("acceptance_criteria"):
            reasons.append("acceptance_criteria is empty")
        if (
            not item.get("owned_paths")
            and not (
                item.get("watch_paths")
                and (
                    item.get("verification_gate")
                    or item.get("required_artifact_kinds")
                    or item.get("required_tools")
                )
            )
        ):
            reasons.append(
                "owned_paths is empty; read-only work requires watch_paths "
                "plus verification_gate=true, required_artifact_kinds, or "
                "required_tools"
            )
        if not str(item.get("rationale") or "").strip():
            reasons.append("rationale is empty")
        if not str(item.get("wave") or "").strip():
            reasons.append("wave is empty")
        if reasons:
            details[str(item.get("id") or "")] = reasons
    return details


def _incomplete_task_contract_ids(checklist) -> list[str]:
    """Return pending task ids whose concurrent execution contract is weak."""
    return list(_incomplete_task_contract_reasons(checklist))


def _format_incomplete_task_contracts(checklist, *, limit: int = 8) -> str:
    details = _incomplete_task_contract_reasons(checklist)
    entries = [
        f"{item_id} ({'; '.join(reasons)})"
        for item_id, reasons in list(details.items())[:limit]
    ]
    if len(details) > limit:
        entries.append(f"+{len(details) - limit} more")
    return ", ".join(entries)


def _image_artifact_requirement_errors(checklist) -> list[str]:
    """Reject screenshot acceptance that has no typed image gate.

    A planner can describe a screenshot perfectly while omitting the field the
    runtime actually enforces.  Keep this check deliberately literal and
    bounded: only explicit image-artifact language in acceptance criteria
    activates it.  General phrases such as ``visual review`` remain valid for
    read-only inspections that do not promise a captured image.
    """
    explicit_phrases = (
        "screenshot",
        "screen shot",
        "image artifact",
        "image capture",
        "captured image",
    )
    errors: list[str] = []
    for item in checklist or []:
        if str(item.get("status") or "pending") == "waived":
            continue
        criteria = "\n".join(
            str(value or "").strip().lower()
            for value in item.get("acceptance_criteria") or []
        )
        explicit_image_criterion = bool(criteria) and any(
            phrase in criteria for phrase in explicit_phrases
        )
        required_viewport = item.get("required_image_viewport") or {}
        if not explicit_image_criterion and not required_viewport:
            continue
        required = {
            str(value or "").strip().lower()
            for value in item.get("required_artifact_kinds") or []
        }
        if "image" not in required:
            item_id = str(item.get("id") or "<unknown>")
            if explicit_image_criterion:
                errors.append(
                    "Checklist item " + item_id
                    + " explicitly requires a screenshot or image capture in "
                    "acceptance_criteria but is missing "
                    'required_artifact_kinds=["image"]'
                )
            else:
                errors.append(
                    "Checklist item " + item_id
                    + " defines required_image_viewport but is missing "
                    'required_artifact_kinds=["image"]'
                )
    return errors


def _contract_validation_errors(contract: dict) -> list[str]:
    """Return deterministic blockers that make a contract unsafe to Start.

    A contract advertised as ``ready`` must pass the same structural checks
    enforced by ``transition(..., "start")``. Keeping these checks at the
    contract boundary prevents a planner from reporting readiness only for the
    operator-facing Start action to reject the exact same durable record.
    """
    checklist = contract.get("checklist") or []
    errors: list[str] = []
    try:
        _validate_checklist_dependencies(checklist)
    except ManagedOperationError as exc:
        errors.append(str(exc))
    errors.extend(_image_artifact_requirement_errors(checklist))
    if contract.get("require_task_contracts"):
        incomplete = _incomplete_task_contract_ids(checklist)
        if incomplete:
            errors.append(
                "Execution task contracts are incomplete; each pending item "
                "requires acceptance_criteria, owned_paths, rationale, and "
                "wave. A read-only task may use watch_paths instead of "
                "owned_paths only when verification_gate=true or "
                'required_artifact_kinds=["image"] or required_tools is non-empty: '
                + _format_incomplete_task_contracts(checklist)
            )
    return errors


def _require_promotable_task_contract(task: dict, *, advisory_id: str) -> None:
    """Require an advisory idea to become a real, executable task safely.

    Creative backlog entries are intentionally permissive while they remain
    read-only suggestions.  Promotion is the boundary that turns one into
    durable work, so it must always carry the same bounded scope and proof
    metadata as a concurrent implementation task, even when the enclosing
    operation did not opt into ``require_task_contracts`` at creation time.
    """

    missing: list[str] = []
    if not task.get("acceptance_criteria"):
        missing.append("acceptance_criteria")
    if not task.get("owned_paths"):
        missing.append("owned_paths")
    if not str(task.get("rationale") or "").strip():
        missing.append("rationale")
    if not str(task.get("wave") or "").strip():
        missing.append("wave")
    if missing:
        raise ManagedOperationError(
            "Advisory item " + advisory_id + " cannot be promoted; "
            "promotion requires " + ", ".join(missing)
        )


def _normalize_contract(contract: dict | None, previous: dict | None = None) -> dict:
    if contract is None:
        contract = {}
    if not isinstance(contract, dict):
        raise ManagedOperationError("contract must be an object")
    if "active_checklist" in contract:
        raise ManagedOperationError(
            "active_checklist is read-only compact status; submit the complete "
            "durable task list as contract.checklist"
        )
    prior = previous or {}
    require_task_contracts = contract.get(
        "require_task_contracts", prior.get("require_task_contracts", False)
    )
    if not isinstance(require_task_contracts, bool):
        raise ManagedOperationError("require_task_contracts must be a boolean")
    checklist = _normalize_checklist(
        contract.get("checklist", prior.get("checklist", []))
    )
    raw_change_policy = contract.get(
        "workspace_change_policy",
        prior.get("workspace_change_policy", "auto"),
    )
    workspace_change_policy = str(raw_change_policy or "auto").strip().lower()
    if workspace_change_policy not in WORKSPACE_CHANGE_POLICIES:
        raise ManagedOperationError(
            "workspace_change_policy must be auto, read_only, or bounded_writes"
        )
    # ``auto`` is useful only while the initial planning shell has no task
    # contracts.  Once the planner supplies a checklist, resolve it into a
    # durable policy so later reviewer-authored checklist expansion cannot
    # silently turn a verification-only request into implementation work.
    if workspace_change_policy == "auto" and checklist:
        workspace_change_policy = (
            "read_only"
            if all(bool(item.get("verification_gate")) for item in checklist)
            else "bounded_writes"
        )
    result = {
        "objective": str(contract.get("objective", prior.get("objective", ""))).strip()[:12000],
        "deliverables": [str(x).strip()[:2000] for x in contract.get("deliverables", prior.get("deliverables", [])) if str(x).strip()][:100],
        "constraints": [str(x).strip()[:2000] for x in contract.get("constraints", prior.get("constraints", [])) if str(x).strip()][:100],
        "non_goals": [str(x).strip()[:2000] for x in contract.get("non_goals", prior.get("non_goals", [])) if str(x).strip()][:100],
        "decisions": [str(x).strip()[:2000] for x in contract.get("decisions", prior.get("decisions", [])) if str(x).strip()][:100],
        "open_questions": [str(x).strip()[:2000] for x in contract.get("open_questions", prior.get("open_questions", [])) if str(x).strip()][:100],
        "checklist": checklist,
        "require_task_contracts": require_task_contracts,
        "workspace_change_policy": workspace_change_policy,
    }
    if not result["objective"]:
        raise ManagedOperationError("The operation objective is required")
    _validate_checklist_dependencies(result["checklist"])
    return result


def _workspace_change_policy(record: dict) -> str:
    """Return the durable workspace-mutation policy, failing closed on junk."""
    policy = str(
        (record.get("contract") or {}).get("workspace_change_policy")
        or "auto"
    ).strip().lower()
    if policy in {"read_only", "bounded_writes"}:
        return policy
    checklist = (record.get("contract") or {}).get("checklist") or []
    if checklist and all(bool(item.get("verification_gate")) for item in checklist):
        return "read_only"
    return "bounded_writes"


def _normalize_review_policy(value: dict | None) -> dict:
    value = value if isinstance(value, dict) else {}
    try:
        minimum_reviewers = int(value.get("minimum_reviewers", 2))
        minimum_distinct_models = int(value.get("minimum_distinct_models", 1))
        maximum_repair_rounds = int(value.get("maximum_repair_rounds", 2))
        maximum_stagnant_rounds = int(value.get("maximum_stagnant_rounds", 2))
        creative_task_budget = int(value.get("creative_task_budget", 0))
    except (TypeError, ValueError) as exc:
        raise ManagedOperationError("review policy values must be integers") from exc
    require_backlog_exhausted = value.get("require_backlog_exhausted", True)
    if not isinstance(require_backlog_exhausted, bool):
        raise ManagedOperationError("require_backlog_exhausted must be a boolean")
    preserve_creative_suggestions = value.get("preserve_creative_suggestions", True)
    if not isinstance(preserve_creative_suggestions, bool):
        raise ManagedOperationError("preserve_creative_suggestions must be a boolean")
    require_criterion_assessments = value.get(
        "require_criterion_assessments", True,
    )
    if not isinstance(require_criterion_assessments, bool):
        raise ManagedOperationError(
            "require_criterion_assessments must be a boolean"
        )
    require_boundary_assessments = value.get(
        "require_boundary_assessments", True,
    )
    if not isinstance(require_boundary_assessments, bool):
        raise ManagedOperationError(
            "require_boundary_assessments must be a boolean"
        )
    bounded_minimum_reviewers = max(2, min(minimum_reviewers, 8))
    return {
        "minimum_reviewers": bounded_minimum_reviewers,
        # Requiring more distinct models than reviewer seats can never
        # complete.  Clamp the diversity floor to the durable committee size
        # at the authority boundary instead of relying on an orchestrator to
        # notice and repair an impossible policy later.
        "minimum_distinct_models": max(
            1, min(minimum_distinct_models, bounded_minimum_reviewers)
        ),
        "maximum_repair_rounds": max(1, min(maximum_repair_rounds, 12)),
        "maximum_stagnant_rounds": max(1, min(maximum_stagnant_rounds, 4)),
        "require_backlog_exhausted": require_backlog_exhausted,
        "creative_task_budget": max(0, min(creative_task_budget, 50)),
        "preserve_creative_suggestions": preserve_creative_suggestions,
        "require_criterion_assessments": require_criterion_assessments,
        "require_boundary_assessments": require_boundary_assessments,
    }


def _normalize_supervisor_policy(value: dict | None) -> dict:
    """Bound the autonomous conductor independently from model behavior."""
    value = value if isinstance(value, dict) else {}
    try:
        maximum_turns = int(value.get("maximum_turns", 32))
        maximum_turn_seconds = int(value.get(
            "maximum_turn_seconds", DEFAULT_AGENT_TURN_SECONDS,
        ))
        maximum_elapsed_seconds = int(value.get("maximum_elapsed_seconds", 14400))
        # Interrupted writers can require three bounded supervisor turns:
        # inspect the observed delta, verify it, then dispatch the exact repair.
        # Keep the default finite while leaving room for that recovery sequence.
        maximum_no_progress_turns = int(value.get("maximum_no_progress_turns", 3))
        maximum_error_turns = int(value.get("maximum_error_turns", 2))
        cooldown_seconds = float(value.get("cooldown_seconds", 0.75))
    except (TypeError, ValueError) as exc:
        raise ManagedOperationError("supervisor policy values must be numeric") from exc
    return {
        "maximum_turns": max(1, min(maximum_turns, 200)),
        "maximum_turn_seconds": max(
            60, min(maximum_turn_seconds, MAX_AGENT_TURN_SECONDS),
        ),
        "maximum_elapsed_seconds": max(60, min(maximum_elapsed_seconds, 86400)),
        "maximum_no_progress_turns": max(1, min(maximum_no_progress_turns, 8)),
        "maximum_error_turns": max(1, min(maximum_error_turns, 8)),
        "cooldown_seconds": max(0.1, min(cooldown_seconds, 30.0)),
    }


def _normalize_supervisor_routing(value: dict | None) -> dict:
    value = value if isinstance(value, dict) else {}
    profile_name = str(value.get("profile_name") or "orchestrator").strip()[:160]
    try:
        port = int(value.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    try:
        max_tokens = int(value.get("max_tokens") or 0)
    except (TypeError, ValueError):
        max_tokens = 0
    def _ports(raw):
        normalized = []
        for candidate in raw if isinstance(raw, (list, tuple, set)) else ():
            try:
                candidate = int(candidate)
            except (TypeError, ValueError):
                continue
            if 1 <= candidate <= 65535 and candidate not in normalized:
                normalized.append(candidate)
        return normalized[:32]
    allowed_ports = _ports(value.get("allowed_ports"))
    fallback_ports = _ports(value.get("fallback_ports"))
    if allowed_ports:
        if port and port not in allowed_ports:
            allowed_ports.insert(0, port)
        fallback_ports = [
            candidate for candidate in fallback_ports
            if candidate in allowed_ports and candidate != port
        ]
    else:
        fallback_ports = [
            candidate for candidate in fallback_ports if candidate != port
        ]
    normalized = {
        "profile_name": profile_name or "orchestrator",
        "port": port if 1 <= port <= 65535 else 0,
        "max_tokens": max_tokens if 1 <= max_tokens <= 65536 else 0,
        "allowed_ports": allowed_ports,
        "fallback_ports": fallback_ports,
    }
    reasoning_effort = str(value.get("reasoning_effort") or "").strip().lower()
    if re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", reasoning_effort):
        normalized["reasoning_effort"] = reasoning_effort
    return normalized


def _new_supervisor(*, policy: dict | None = None,
                    routing: dict | None = None) -> dict:
    return {
        "enabled": False,
        "status": "idle",
        "policy": _normalize_supervisor_policy(policy),
        "routing": _normalize_supervisor_routing(routing),
        # Per-authorization-window counters remain hard bounded.  An explicit
        # operator renewal archives them into lifetime totals before opening a
        # fresh window; ordinary resume/configure calls never reset budgets.
        "budget_epoch": 0,
        "lifetime_turn_count": 0,
        "lifetime_active_elapsed_seconds": 0.0,
        "turn_count": 0,
        "no_progress_turns": 0,
        # A pending item may earn one bounded continuation when a turn turns
        # an earlier failure into concrete durable evidence for the next
        # action.  Keeping the consumed item ids prevents models from extending
        # a loop indefinitely by merely rewriting diagnostic prose.
        "pending_evidence_continuation_item_ids": [],
        "error_turns": 0,
        # ``started_at`` is an audit timestamp, not a budget clock.  Keep a
        # separate durable counter so pauses, bridge downtime, and operator
        # conversation never consume autonomous execution time.
        "active_elapsed_seconds": 0.0,
        "current_turn_started_at": None,
        "last_turn_active_seconds": 0.0,
        "last_turn_usage": {
            "prompt_tokens": 0,
            "completion_tokens": 0,
        },
        "started_at": None,
        "last_started_at": None,
        "last_finished_at": None,
        "next_turn_not_before": None,
        "current_turn_id": "",
        "controller_id": "",
        "wake_reason": "",
        "last_error": "",
    }


_SUPERVISOR_TURN_CLOSE_EVENTS = frozenset({
    "supervisor_turn_finished", "supervisor_turn_deferred", "paused",
    "blocked", "stopped", "completed", "supervisor_stalled",
    "supervisor_budget_exhausted",
})


def _legacy_active_elapsed_seconds(record: dict, policy: dict) -> float:
    """Reconstruct bounded active time for older schema-v1 records."""
    total = 0.0
    active_start: datetime | None = None
    turn_cap = max(60.0, float(
        policy.get("maximum_turn_seconds") or DEFAULT_AGENT_TURN_SECONDS
    ))
    for event in record.get("events") or []:
        if not isinstance(event, dict):
            continue
        event_type = str(event.get("type") or "")
        event_at = _parse_time(event.get("at"))
        if event_type == "supervisor_turn_started":
            # An unmatched start is an abandoned turn.  Bound it to one turn
            # instead of bridging server downtime into the next interval.
            if active_start is not None and event_at is not None:
                total += min(
                    turn_cap,
                    max(0.0, (event_at - active_start).total_seconds()),
                )
            active_start = event_at
            continue
        if active_start is None or event_type not in _SUPERVISOR_TURN_CLOSE_EVENTS:
            continue
        if event_at is not None:
            total += min(
                turn_cap,
                max(0.0, (event_at - active_start).total_seconds()),
            )
        active_start = None
    return round(total, 3)


def _close_active_supervisor_turn(supervisor: dict, *,
                                  ended_at: datetime | None = None,
                                  cap_seconds: float | None = None) -> float:
    """Accrue one leased turn exactly once and clear its active clock."""
    if not supervisor.get("current_turn_id"):
        supervisor["current_turn_started_at"] = None
        return 0.0
    start = _parse_time(
        supervisor.get("current_turn_started_at")
        or supervisor.get("last_started_at")
    )
    end = ended_at or datetime.now(timezone.utc)
    seconds = max(0.0, (end - start).total_seconds()) if start else 0.0
    if cap_seconds is None:
        # A leased turn cannot legitimately consume more autonomous budget
        # than its own hard deadline.  Host sleep or a transport that unwinds
        # late must not turn one abandoned request into hours of active work.
        try:
            cap_seconds = float(
                (supervisor.get("policy") or {}).get("maximum_turn_seconds")
                or DEFAULT_AGENT_TURN_SECONDS
            )
        except (TypeError, ValueError):
            cap_seconds = float(DEFAULT_AGENT_TURN_SECONDS)
    if cap_seconds is not None:
        seconds = min(seconds, max(0.0, float(cap_seconds)))
    seconds = round(seconds, 3)
    supervisor["active_elapsed_seconds"] = round(
        max(0.0, float(supervisor.get("active_elapsed_seconds") or 0.0))
        + seconds,
        3,
    )
    supervisor["last_turn_active_seconds"] = seconds
    supervisor["current_turn_started_at"] = None
    return seconds


def _supervisor(record: dict) -> dict:
    """Upgrade older schema-v1 records lazily without rewriting on reads."""
    raw = record.get("supervisor")
    if not isinstance(raw, dict):
        return _new_supervisor()
    merged = _new_supervisor(
        policy=raw.get("policy"), routing=raw.get("routing")
    )
    merged.update({key: deepcopy(value) for key, value in raw.items()})
    merged["policy"] = _normalize_supervisor_policy(raw.get("policy"))
    merged["routing"] = _normalize_supervisor_routing(raw.get("routing"))
    raw_last_usage = raw.get("last_turn_usage")
    raw_last_usage = raw_last_usage if isinstance(raw_last_usage, dict) else {}
    normalized_last_usage = {}
    for key in (
        "prompt_tokens", "completion_tokens", "cached_prompt_tokens",
        "native_usage_updates", "model_request_count",
        "outer_peak_prompt_tokens", "tool_result_tokens_estimated",
        "tq_mcp_tool_count",
    ):
        if key not in raw_last_usage and key not in {
            "prompt_tokens", "completion_tokens",
        }:
            continue
        try:
            normalized_last_usage[key] = max(
                0, int(raw_last_usage.get(key) or 0)
            )
        except (TypeError, ValueError):
            normalized_last_usage[key] = 0
    usage_semantics = str(raw_last_usage.get("usage_semantics") or "").strip()
    if usage_semantics:
        normalized_last_usage["usage_semantics"] = usage_semantics[:64]
    merged["last_turn_usage"] = normalized_last_usage
    continuation_ids = raw.get("pending_evidence_continuation_item_ids")
    if not isinstance(continuation_ids, (list, tuple, set)):
        continuation_ids = []
    merged["pending_evidence_continuation_item_ids"] = list(dict.fromkeys(
        str(value)[:160]
        for value in continuation_ids
        if str(value).strip()
    ))[:200]
    for key in ("budget_epoch", "lifetime_turn_count"):
        try:
            merged[key] = max(0, int(raw.get(key) or 0))
        except (TypeError, ValueError):
            merged[key] = 0
    try:
        merged["lifetime_active_elapsed_seconds"] = round(max(
            0.0, float(raw.get("lifetime_active_elapsed_seconds") or 0.0),
        ), 3)
    except (TypeError, ValueError):
        merged["lifetime_active_elapsed_seconds"] = 0.0
    if "active_elapsed_seconds" not in raw:
        merged["active_elapsed_seconds"] = _legacy_active_elapsed_seconds(
            record, merged["policy"],
        )
    else:
        try:
            merged["active_elapsed_seconds"] = round(max(
                0.0, float(raw.get("active_elapsed_seconds") or 0.0),
            ), 3)
        except (TypeError, ValueError):
            merged["active_elapsed_seconds"] = 0.0
    # Lazily reconcile records written by the older accounting rule, which
    # counted a timed-out turn as an error even when its durable signature had
    # advanced.  The next mutating operation persists this normalized streak.
    if int(merged.get("error_turns") or 0) > 0:
        last_finished = next((
            event for event in reversed(record.get("events") or [])
            if event.get("type") == "supervisor_turn_finished"
        ), None)
        if (
            isinstance(last_finished, dict)
            and last_finished.get("progressed") is True
            and last_finished.get("error") is True
        ):
            merged["error_turns"] = 0
    # Completion records written before terminal turn summaries were made
    # atomic can retain the preceding review turn's timestamp and prose.  A
    # compact status read drives the visible chat, so derive the missing
    # terminal boundary from the authoritative completion record.  This is a
    # read-time compatibility view; the next normal mutation persists it.
    completion = record.get("completion") or {}
    if record.get("state") == "completed" and completion.get("approved"):
        approved_at = str(completion.get("approved_at") or "").strip()
        approved_time = _parse_time(approved_at)
        finished_time = _parse_time(merged.get("last_finished_at"))
        if approved_at and (
            finished_time is None
            or (approved_time is not None and approved_time > finished_time)
        ):
            summary = " ".join(
                str(completion.get("summary") or "").split()
            )[:2000]
            merged["last_finished_at"] = approved_at
            merged["last_turn_summary"] = (
                summary or "Managed operation completed."
            )
    return merged


def _pending_evidence_milestones(record: dict) -> dict[str, list[str]]:
    """Return finite server-evidence milestones for pending typed gates.

    Composite gates commonly need an observed command plus a separately
    attributed artifact/tool result.  Each newly acquired evidence class is
    real progress even while the checklist item remains pending.  Milestones
    are deliberately coarse and finite: rerunning the same check or rewriting
    narrative evidence cannot manufacture another one.
    """
    contract = record.get("contract") or {}
    pending_items = {
        str(item.get("id") or ""): item
        for item in contract.get("checklist") or []
        if str(item.get("id") or "").strip()
        and str(item.get("status") or "pending") == "pending"
        and (
            item.get("verification_gate")
            or item.get("required_artifact_kinds")
            or item.get("required_tools")
            or item.get("required_image_viewport")
        )
    }
    if not pending_items:
        return {}
    milestones: dict[str, set[str]] = {
        item_id: set() for item_id in pending_items
    }
    receipt_index_by_id, _ = _latest_bound_helper_receipt_indexes(record)
    for receipt in record.get("helper_receipts") or []:
        if (
            not isinstance(receipt, dict)
            or str(receipt.get("role") or "").strip().lower() == "reviewer"
            or bool(receipt.get("interrupted"))
        ):
            continue
        bound_ids = {
            str(value) for value in receipt.get("requested_checklist_ids") or []
        }
        completion = receipt.get("completion_receipt")
        completion = completion if isinstance(completion, dict) else {}
        verification = [
            value for value in completion.get("verification") or []
            if isinstance(value, dict) and bool(value.get("server_observed"))
        ]
        artifacts = [
            value for value in completion.get("artifacts") or []
            if isinstance(value, dict)
        ]
        runtime = receipt.get("runtime")
        runtime = runtime if isinstance(runtime, dict) else {}
        tools_used = {
            _canonical_tq_tool_name(value)
            for value in runtime.get("tools_used") or []
            if _canonical_tq_tool_name(value)
        }
        for item_id in bound_ids.intersection(pending_items):
            if not receipt_matches_current_item_contract(
                record, receipt, item_id,
            ):
                continue
            item = pending_items[item_id]
            if not _receipt_after_stale_boundary(
                item, receipt, receipt_index_by_id,
            ):
                continue
            if verification:
                def _entry_passed(value: dict) -> bool:
                    status = str(
                        value.get("status") or ""
                    ).strip().lower()
                    try:
                        exit_code = int(value.get("exit_code"))
                    except (TypeError, ValueError):
                        exit_code = 0 if status in {"passed", "ok"} else 1
                    return (
                        status in {"passed", "ok"}
                        and bool(value.get("server_observed"))
                        and exit_code == 0
                    )

                passed_checks = [
                    value for value in verification if _entry_passed(value)
                ]
                required_commands = effective_required_verification_commands(
                    item
                )
                if required_commands:
                    for required_command in required_commands:
                        if any(
                            _verification_command_satisfies(
                                value.get("command"), required_command,
                            )
                            for value in passed_checks
                        ):
                            command_hash = hashlib.sha256(
                                _normalize_locked_verification_command(
                                    required_command
                                ).encode("utf-8", errors="strict")
                            ).hexdigest()[:16]
                            milestones[item_id].add(
                                f"verification:command:{command_hash}"
                            )
                elif len(passed_checks) == len(verification):
                    milestones[item_id].add("verification:passed")
                if len(passed_checks) != len(verification):
                    milestones[item_id].add("verification:failed")
            required_kinds = {
                str(value).strip().lower()
                for value in item.get("required_artifact_kinds") or []
                if str(value).strip()
            }
            for artifact in artifacts:
                kind = str(
                    artifact.get("format")
                    or artifact.get("kind")
                    or ""
                ).strip().lower()
                if kind in required_kinds:
                    milestones[item_id].add(f"artifact:{kind}")
            viewport = item.get("required_image_viewport") or {}
            if viewport:
                expected_width = int(viewport.get("width") or 0)
                expected_height = int(viewport.get("height") or 0)
                if any(
                    int(artifact.get("viewport_width") or 0) == expected_width
                    and int(artifact.get("viewport_height") or 0)
                    == expected_height
                    for artifact in artifacts
                ):
                    milestones[item_id].add(
                        f"viewport:{expected_width}x{expected_height}"
                    )
            for tool_name in item.get("required_tools") or []:
                tool_name = str(tool_name).strip()
                if (
                    tool_name
                    and _canonical_tq_tool_name(tool_name) in tools_used
                ):
                    milestones[item_id].add(f"tool:{tool_name}")
    return {
        item_id: sorted(values)
        for item_id, values in sorted(milestones.items())
        if values
    }


def _progress_signature(record: dict) -> str:
    """Hash durable work/review progress, excluding conductor bookkeeping."""
    contract = deepcopy(record.get("contract") or {})
    # Diagnostic notes on a pending or blocked task are useful evidence, but
    # they are not convergence.  The status transition into ``blocked`` still
    # changes the signature; later rewrites of blocked evidence do not.  This
    # prevents an orchestrator from sustaining itself by restating the same
    # external blocker with fresh prose on every turn.
    for item in contract.get("checklist") or []:
        if str(item.get("status") or "pending") not in {"passed", "waived"}:
            item["evidence"] = ""
    payload = {
        "state": record.get("state"),
        "contract_version": record.get("contract_version"),
        "contract": contract,
        "review_round": record.get("review_round"),
        "repair_round": record.get("repair_round"),
        "reviewed_gate_ids": record.get("reviewed_gate_ids") or [],
        "active_review_gate_ids": record.get("active_review_gate_ids") or [],
        "phase_review_history": record.get("phase_review_history") or [],
        "reports": record.get("reports") or [],
        # A server-observed worker receipt is durable progress even when a
        # parent deadline fires before it updates the checklist.  Hash compact
        # identities rather than the full diagnostic payload.
        "helper_receipts": [
            {
                "execution_id": item.get("execution_id"),
                "content_sha256": item.get("content_sha256"),
                "workspace_delta_sha256": item.get("workspace_delta_sha256"),
            }
            for item in (record.get("helper_receipts") or [])[-300:]
            if isinstance(item, dict) and item.get("observed_changed_paths")
        ],
        # Typed composite gates may require multiple independent receipts.
        # Count each finite evidence class once; repeated commands, artifacts,
        # tool calls, or prose rewrites cannot keep the supervisor alive.
        "pending_evidence_milestones": _pending_evidence_milestones(record),
        "completion": record.get("completion") or {},
    }
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _pending_evidence_signatures(record: dict) -> dict[str, str]:
    """Hash pending-item evidence without treating prose as convergence.

    ``_progress_signature`` deliberately excludes pending evidence so repeated
    diagnostics cannot sustain an autonomous loop.  These hashes support one
    narrower rule in ``finish_supervisor_turn``: when the loop is one turn from
    its stall boundary, a previously unused item may spend one continuation to
    act on newly durable evidence.  The next no-progress turn still blocks.
    """
    signatures: dict[str, str] = {}
    for item in (record.get("contract") or {}).get("checklist") or []:
        if str(item.get("status") or "pending") != "pending":
            continue
        item_id = str(item.get("id") or "").strip()
        evidence = str(item.get("evidence") or "").strip()
        if item_id and evidence:
            signatures[item_id] = hashlib.sha256(
                evidence.encode("utf-8", errors="strict")
            ).hexdigest()
    return signatures


def _parse_time(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _load(operation_id: str) -> dict:
    path = _record_path(operation_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ManagedOperationError("Managed operation not found") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ManagedOperationError("Managed operation state is unreadable") from exc
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise ManagedOperationError("Unsupported managed operation state")
    return data


def _save(record: dict) -> dict:
    _STATE_ROOT.mkdir(parents=True, exist_ok=True)
    record["updated_at"] = _now()
    path = _record_path(record["operation_id"])
    temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    payload = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    temp.write_text(payload, encoding="utf-8")
    os.replace(temp, path)
    _invalidate_list_cache()
    return deepcopy(record)


def create(*, title: str, objective: str, workspace_root: str | None = None,
           session_id: str = "", contract: dict | None = None,
           review_policy: dict | None = None,
           supervisor_policy: dict | None = None,
           supervisor_routing: dict | None = None) -> dict:
    with _LOCK:
        operation_id = uuid.uuid4().hex
        base_contract = dict(contract or {})
        base_contract.setdefault("objective", objective)
        normalized = _normalize_contract(base_contract)
        now = _now()
        record = {
            "schema_version": SCHEMA_VERSION,
            "operation_id": operation_id,
            "title": str(title or objective or "Managed operation").strip()[:240],
            "workspace_root": _portable_workspace_path(workspace_root),
            "workspace_provenance": {},
            "owner_session_id": str(session_id or "")[:160],
            "state": "planning",
            "execution_authorized": False,
            "contract_version": 1,
            "contract": normalized,
            "contract_hash": _contract_hash(normalized),
            "review_round": 0,
            "repair_round": 0,
            "active_repair_item_ids": [],
            "reviewed_gate_ids": [],
            "active_review_gate_ids": [],
            "phase_review_history": [],
            "review_policy": _normalize_review_policy(review_policy),
            "supervisor": _new_supervisor(
                policy=supervisor_policy, routing=supervisor_routing,
            ),
            "convergence": {
                "last_repair_signature": "",
                "stagnant_rounds": 0,
            },
            "reports": [],
            "helper_receipts": [],
            "read_only_violation": None,
            "advisory_backlog": [],
            "creative_promoted_count": 0,
            "steering": [],
            "next_steering_sequence": 1,
            # Operator-only, time-bounded grants for one exact contract and
            # checklist scope. Models can read these through normal operation
            # state, but no agent tool can mint them.
            "operator_capability_grants": [],
            "git_publication_manifests": [],
            "git_checkpoint_receipts": [],
            "completion": {"approved": False, "approved_at": None, "summary": ""},
            "events": [{"at": now, "type": "created", "actor": "user"}],
            "created_at": now,
            "updated_at": now,
        }
        record["workspace_provenance"] = _workspace_provenance(
            record["workspace_root"]
        )
        return _save(record)


def get(operation_id: str) -> dict:
    with _LOCK:
        return deepcopy(_load(operation_id))


def claim_owner_session(operation_id: str, session_id: str) -> dict:
    """Bind an operation to the chat session that owns its control loop.

    Operations may be created before a chat session exists.  The first attached
    session therefore claims an empty owner, while a paused operation may be
    deliberately resumed from a new chat.  An active operation with a different
    owner is never silently stolen because pause/stop cancellation relies on
    this identity.
    """
    owner = str(session_id or "").strip()[:160]
    if not owner:
        raise ManagedOperationError("A non-empty owner session is required")
    with _LOCK:
        record = _load(operation_id)
        current = str(record.get("owner_session_id") or "")
        if current == owner:
            return deepcopy(record)
        if record.get("state") in TERMINAL_STATES:
            raise ManagedOperationError("A terminal operation cannot change owner session")
        if current and record.get("state") in {"running", "repairing"}:
            raise ManagedOperationError(
                "The managed operation is already owned by another active session"
            )
        record["owner_session_id"] = owner
        record["events"].append({
            "at": _now(),
            "type": "owner_session_claimed",
            "actor": owner,
        })
        return _save(record)


def list_operations(*, include_terminal: bool = True, limit: int = 50) -> list[dict]:
    with _LOCK:
        records = list(_operation_list_snapshot_locked())
        if not include_terminal:
            records = [
                record for record in records
                if record.get("state") not in TERMINAL_STATES
            ]
        return deepcopy(records[:max(1, min(int(limit), 200))])


def list_operation_summaries(
    *, include_terminal: bool = True, limit: int = 50,
) -> list[dict]:
    """Return the small identity view needed for operation discovery.

    The Chat UI periodically discovers/restores its owned operation.  Copying
    complete receipt histories and per-file workspace provenance for that
    poll needlessly holds the operation lock and can delay an active
    supervisor.  Project directly from the cached durable snapshot instead.
    """
    with _LOCK:
        records = _operation_list_snapshot_locked()
        bounded_limit = max(1, min(int(limit), 200))
        summaries = []
        for record in records:
            if not include_terminal and record.get("state") in TERMINAL_STATES:
                continue
            summaries.append({
                "schema_version": record.get("schema_version", 1),
                "operation_id": record.get("operation_id", ""),
                "title": record.get("title", ""),
                "workspace_root": record.get("workspace_root", ""),
                "owner_session_id": record.get("owner_session_id", ""),
                "state": record.get("state", ""),
                "execution_authorized": bool(record.get("execution_authorized")),
                "contract_version": int(record.get("contract_version", 0)),
                "created_at": record.get("created_at", ""),
                "updated_at": record.get("updated_at", ""),
            })
            if len(summaries) >= bounded_limit:
                break
        return summaries


def configure_supervisor(operation_id: str, *, enabled: bool | None = None,
                         policy: dict | None = None,
                         routing: dict | None = None,
                         renew_budget: bool = False,
                         actor: str = "user") -> dict:
    """Configure the explicit background conductor for one operation."""
    with _LOCK:
        record = _load(operation_id)
        supervisor = _supervisor(record)
        if renew_budget:
            if str(actor or "").strip().lower() not in {"user", "operator"}:
                raise ManagedOperationError(
                    "Only the operator may renew a supervisor budget"
                )
            if record.get("state") not in {"ready", "paused", "blocked"}:
                raise ManagedOperationError(
                    "Supervisor budget renewal requires a ready, paused, or "
                    "blocked operation"
                )
            if supervisor.get("current_turn_id"):
                raise ManagedOperationError(
                    "Supervisor budget renewal requires no active turn"
                )
            previous_turns = max(0, int(supervisor.get("turn_count") or 0))
            previous_seconds = max(
                0.0, float(supervisor.get("active_elapsed_seconds") or 0.0)
            )
            supervisor["lifetime_turn_count"] = (
                max(0, int(supervisor.get("lifetime_turn_count") or 0))
                + previous_turns
            )
            supervisor["lifetime_active_elapsed_seconds"] = round(
                max(
                    0.0,
                    float(
                        supervisor.get("lifetime_active_elapsed_seconds") or 0.0
                    ),
                )
                + previous_seconds,
                3,
            )
            supervisor["budget_epoch"] = max(
                0, int(supervisor.get("budget_epoch") or 0)
            ) + 1
            supervisor["turn_count"] = 0
            supervisor["active_elapsed_seconds"] = 0.0
            supervisor["last_turn_active_seconds"] = 0.0
            supervisor["no_progress_turns"] = 0
            supervisor["error_turns"] = 0
            supervisor["last_error"] = ""
            supervisor["next_turn_not_before"] = None
            record["events"].append({
                "at": _now(),
                "type": "supervisor_budget_renewed",
                "actor": str(actor)[:80],
                "budget_epoch": supervisor["budget_epoch"],
                "archived_turns": previous_turns,
                "archived_active_seconds": round(previous_seconds, 3),
            })
        if enabled is not None:
            supervisor["enabled"] = bool(enabled)
        if policy is not None:
            supervisor["policy"] = _normalize_supervisor_policy(policy)
        if routing is not None:
            supervisor["routing"] = _normalize_supervisor_routing(routing)
        if not supervisor["enabled"]:
            _close_active_supervisor_turn(supervisor)
            supervisor["status"] = "disabled"
            supervisor["current_turn_id"] = ""
            supervisor["controller_id"] = ""
        elif record.get("state") == "paused":
            supervisor["status"] = "paused"
        elif record.get("state") in SUPERVISOR_ACTIVE_STATES:
            supervisor["wake_reason"] = "configured"
            if supervisor.get("current_turn_id"):
                supervisor["status"] = "running"
            else:
                supervisor["status"] = "scheduled"
                supervisor["next_turn_not_before"] = _now()
        else:
            supervisor["status"] = "idle"
        record["supervisor"] = supervisor
        record["events"].append({
            "at": _now(), "type": "supervisor_configured",
            "actor": str(actor)[:80], "enabled": supervisor["enabled"],
        })
        return _save(record)


def configure_supervisor_and_transition(
    operation_id: str,
    action: str,
    *,
    enabled: bool = True,
    policy: dict | None = None,
    routing: dict | None = None,
    renew_budget: bool = False,
    actor: str = "user",
    reason: str = "",
) -> dict:
    """Apply supervisor configuration and a state transition atomically.

    Start/resume requests carry both pieces in one HTTP action.  Keeping the
    transaction under the operation lock prevents a rejected transition from
    leaving a supervisor enabled on an operation that never started.
    """
    with _LOCK:
        original = _load(operation_id)
        try:
            configure_supervisor(
                operation_id,
                enabled=enabled,
                policy=policy,
                routing=routing,
                renew_budget=renew_budget,
                actor=actor,
            )
            return transition(
                operation_id,
                action,
                actor=actor,
                reason=reason,
            )
        except (OSError, RuntimeError, TypeError, ValueError):
            _save(original)
            raise


def configure_review_policy(operation_id: str, policy: dict, *,
                            actor: str = "user") -> dict:
    """Update bounded review limits without rewriting operation authority.

    Review findings can legitimately exhaust the initial repair allowance. An
    operator may adjust that bounded allowance while preserving the current
    contract, committee reports, checklist, and repair counter. This is kept
    separate from :func:`update_contract`, which invalidates reviews by design.
    """
    if not isinstance(policy, dict):
        raise ManagedOperationError("review_policy must be an object")
    with _LOCK:
        record = _load(operation_id)
        if record.get("state") in TERMINAL_STATES - {"blocked"}:
            raise ManagedOperationError(
                "Review policy cannot change after the operation is terminal"
            )
        previous = deepcopy(record.get("review_policy") or {})
        normalized = _normalize_review_policy({**previous, **policy})
        record["review_policy"] = normalized
        record["events"].append({
            "at": _now(),
            "type": "review_policy_configured",
            "actor": str(actor)[:80],
            "previous_maximum_repair_rounds": int(
                previous.get("maximum_repair_rounds", 2)
            ),
            "maximum_repair_rounds": int(
                normalized["maximum_repair_rounds"]
            ),
        })
        return _save(record)


def supervised_ready_operations(*, limit: int = 20) -> list[dict]:
    """Return compact scheduling candidates for fresh orchestrator turns.

    Unlike the UI's public operation list, an idle supervisor does not need
    full contracts, receipts, reports, or event history to make this decision.
    Returning a small, detached projection avoids repeatedly copying large
    durable histories while preserving the full record load at the atomic
    ``claim_supervisor_turn`` boundary.
    """
    now = datetime.now(timezone.utc)
    ready = []
    ceiling = max(1, min(int(limit), 100))
    with _LOCK:
        for record in _operation_list_snapshot_locked():
            if record.get("state") not in SUPERVISOR_ACTIVE_STATES:
                continue
            supervisor = _supervisor(record)
            if not supervisor.get("enabled") or supervisor.get("status") == "running":
                continue
            not_before = _parse_time(supervisor.get("next_turn_not_before"))
            if not_before is not None and not_before > now:
                continue
            ready.append({
                "operation_id": str(record.get("operation_id") or ""),
                "owner_session_id": str(record.get("owner_session_id") or ""),
                "state": str(record.get("state") or ""),
                "supervisor": supervisor,
            })
            if len(ready) >= ceiling:
                break
    return ready


def recover_supervisors(*, actor: str = "runtime") -> list[str]:
    """Requeue active supervised work after a bridge restart.

    On bridge boot there cannot be a surviving in-process turn, so a durable
    ``running`` marker is a stale lease and is safely converted back to
    ``scheduled`` before the bounded controller lanes start. The owning
    session and operation contract remain unchanged.
    """
    recovered = []
    with _LOCK:
        for summary in list_operations(include_terminal=False, limit=200):
            record = _load(str(summary.get("operation_id") or ""))
            supervisor = _supervisor(record)
            if (
                supervisor.get("enabled")
                and record.get("state") in SUPERVISOR_ACTIVE_STATES
            ):
                # A restart abandons the in-memory turn.  Charge no more than
                # its own deadline, never the intervening bridge downtime.
                _close_active_supervisor_turn(
                    supervisor,
                    cap_seconds=supervisor["policy"]["maximum_turn_seconds"],
                )
                supervisor["status"] = "scheduled"
                supervisor["current_turn_id"] = ""
                supervisor["controller_id"] = ""
                supervisor["wake_reason"] = "bridge_restart_recovery"
                supervisor["next_turn_not_before"] = _now()
                record["supervisor"] = supervisor
                record["events"].append({
                    "at": _now(), "type": "supervisor_recovered",
                    "actor": str(actor)[:80],
                })
                _save(record)
                recovered.append(record["operation_id"])
    return recovered


def claim_supervisor_turn(operation_id: str, *, controller_id: str) -> dict | None:
    """Atomically lease one bounded fresh turn to the bridge conductor."""
    with _LOCK:
        record = _load(operation_id)
        supervisor = _supervisor(record)
        if (
            record.get("read_only_violation")
            and record.get("state") in SUPERVISOR_ACTIVE_STATES
        ):
            reason = (
                "A read-only worker receipt observed workspace changes; "
                "operator inspection is required"
            )
            record["blocked_from_state"] = str(record.get("state") or "running")
            record["state"] = "blocked"
            record["execution_authorized"] = False
            supervisor["enabled"] = False
            supervisor["status"] = "blocked"
            supervisor["last_error"] = reason
            supervisor["current_turn_id"] = ""
            supervisor["controller_id"] = ""
            record["supervisor"] = supervisor
            record["events"].append({
                "at": _now(), "type": "read_only_violation_blocked",
                "actor": "runtime", "reason": reason,
            })
            _save(record)
            return None
        if (
            not supervisor.get("enabled")
            or record.get("state") not in SUPERVISOR_ACTIVE_STATES
            or supervisor.get("status") == "running"
        ):
            return None
        # Once a passed ``review_after`` gate is structurally due, entering
        # review is an administrative state transition rather than a model
        # decision.  Apply it at the lease boundary so the fresh turn can use
        # its budget on the review committee instead of spending a complete
        # model call merely invoking ``begin_review``.  The same phase-gate
        # predicate already blocks further execution tools, so this does not
        # broaden authority or infer new work.
        gates = phase_gate_summary(record)
        if (
            record.get("state") in EXECUTION_STATES
            and gates.get("must_review_before_more_work")
        ):
            record["state"] = "reviewing"
            record["execution_authorized"] = False
            record["review_round"] = int(record.get("review_round", 0)) + 1
            record["active_review_gate_ids"] = list(
                gates.get("pending_gate_ids") or []
            )
            record["events"].append({
                "at": _now(),
                "type": "review_started",
                "actor": "runtime-supervisor",
                "gate_ids": list(record["active_review_gate_ids"]),
                "automatic": True,
            })
            supervisor = _supervisor(record)
        # A delivered course change after any current-round report makes that
        # committee historical.  Advance the round at the fresh-turn boundary
        # so reviewer admission no longer sees the stale committee as complete.
        # With no reports in the new round this predicate becomes false, making
        # the transition idempotent without another marker or model decision.
        if (
            record.get("state") == "reviewing"
            and _late_delivered_steering_after_current_review(record)
        ):
            prior_round = int(record.get("review_round", 0))
            record["review_round"] = prior_round + 1
            record["events"].append({
                "at": _now(),
                "type": "review_restarted_after_steering",
                "actor": "runtime-supervisor",
                "prior_review_round": prior_round,
                "review_round": int(record["review_round"]),
            })
            supervisor = _supervisor(record)
        # A unanimous, exhausted phase review followed by remaining planned
        # work has only one legal administrative outcome.  Reconcile it at the
        # lease boundary so a capable model that reports the correct state but
        # omits the mechanical ``continue_work`` tool call cannot consume the
        # no-progress budget and strand an otherwise healthy operation.
        if (
            record.get("state") == "reviewing"
            and record.get("active_review_gate_ids")
            and review_summary(record).get("can_complete")
            and any(
                item.get("status") not in {"passed", "waived"}
                for item in record.get("contract", {}).get("checklist", [])
            )
        ):
            active_gate_ids, reviews = _continue_passed_phase_review(
                record, actor="runtime-supervisor",
            )
            record["events"].append({
                "at": _now(),
                "type": "phase_review_passed",
                "actor": "runtime-supervisor",
                "gate_ids": active_gate_ids,
                "review_round": int(record.get("review_round", 0)),
                "report_count": int(reviews.get("report_count", 0)),
                "automatic": True,
                "reason": (
                    "Unanimous exhausted committee with remaining planned work"
                ),
            })
            supervisor = _supervisor(record)
        now = datetime.now(timezone.utc)
        not_before = _parse_time(supervisor.get("next_turn_not_before"))
        if not_before is not None and not_before > now:
            return None
        policy = supervisor["policy"]
        active_elapsed = max(
            0.0, float(supervisor.get("active_elapsed_seconds") or 0.0),
        )
        exhausted_reason = ""
        if int(supervisor.get("turn_count", 0)) >= policy["maximum_turns"]:
            exhausted_reason = "maximum supervised turn budget reached"
        elif active_elapsed >= policy["maximum_elapsed_seconds"]:
            exhausted_reason = "maximum supervised active-time budget reached"
        if exhausted_reason:
            # Preserve the interrupted phase just as an explicit block does.
            # Without this, a budget reached while reviewing is later treated
            # as ordinary execution; resume then rejects the operation because
            # every checklist item is already passed even though review gates
            # remain due.
            record["blocked_from_state"] = str(record.get("state") or "running")
            record["state"] = "blocked"
            record["execution_authorized"] = False
            supervisor["enabled"] = False
            supervisor["status"] = "blocked"
            supervisor["last_error"] = exhausted_reason
            record["supervisor"] = supervisor
            record["events"].append({
                "at": _now(), "type": "supervisor_budget_exhausted",
                "actor": "runtime", "reason": exhausted_reason,
            })
            _save(record)
            return None
        turn_id = uuid.uuid4().hex
        supervisor["enabled"] = True
        supervisor["status"] = "running"
        supervisor["turn_count"] = int(supervisor.get("turn_count", 0)) + 1
        supervisor["started_at"] = supervisor.get("started_at") or _now()
        supervisor["last_started_at"] = _now()
        supervisor["current_turn_started_at"] = supervisor["last_started_at"]
        supervisor["current_turn_id"] = turn_id
        supervisor["controller_id"] = str(controller_id)[:160]
        supervisor["pre_turn_signature"] = _progress_signature(record)
        supervisor["pre_turn_pending_evidence"] = _pending_evidence_signatures(
            record
        )
        supervisor["pre_turn_helper_receipt_ids"] = [
            str(receipt.get("execution_id") or "")
            for receipt in (record.get("helper_receipts") or [])[-300:]
            if isinstance(receipt, dict)
            and str(receipt.get("execution_id") or "").strip()
        ]
        record["supervisor"] = supervisor
        record["events"].append({
            "at": supervisor["last_started_at"],
            "type": "supervisor_turn_started", "actor": "runtime",
            "turn": supervisor["turn_count"], "turn_id": turn_id,
            "state": record.get("state"),
            # Persist the route that was actually leased for this turn.  The
            # configured route can change while a turn is already in flight,
            # so reading ``supervisor.routing`` later is not sufficient
            # evidence of which endpoint/profile handled it.
            "profile_name": str(
                (supervisor.get("routing") or {}).get("profile_name") or ""
            ),
            "port": int((supervisor.get("routing") or {}).get("port") or 0),
            "max_tokens": int(
                (supervisor.get("routing") or {}).get("max_tokens") or 0
            ),
        })
        return _save(record)


def finish_supervisor_turn(operation_id: str, *, turn_id: str,
                           error: str = "", transient_error: bool = False,
                           retry_delay_seconds: float = 0.0,
                           retry_route_changed: bool = True,
                           outcome_summary: str = "",
                           turn_usage: dict | None = None) -> dict:
    """Release a turn lease and decide whether another fresh turn may run."""
    with _LOCK:
        record = _load(operation_id)
        supervisor = _supervisor(record)
        if supervisor.get("current_turn_id") != str(turn_id):
            raise ManagedOperationError("Supervisor turn lease is stale")
        before = str(supervisor.get("pre_turn_signature") or "")
        after = _progress_signature(record)
        progressed = bool(before and after != before)
        before_evidence = supervisor.get("pre_turn_pending_evidence")
        before_evidence = (
            before_evidence if isinstance(before_evidence, dict) else {}
        )
        after_evidence = _pending_evidence_signatures(record)
        advanced_evidence_ids = [
            item_id for item_id, digest in after_evidence.items()
            if digest != str(before_evidence.get(item_id) or "")
        ]
        # Capacity/quota failures are free retries only when the conductor
        # actually moved to another route. Repeating the same unavailable
        # endpoint must consume normal no-progress/error budgets or a lone
        # 402/429 can burn every supervisor turn without ever blocking.
        free_transient_retry = bool(transient_error and retry_route_changed)
        policy = supervisor["policy"]
        consumed_evidence_ids = set(
            supervisor.get("pending_evidence_continuation_item_ids") or []
        )
        pending_evidence_continuation_ids = [
            item_id for item_id in advanced_evidence_ids
            if item_id not in consumed_evidence_ids
        ]
        before_receipt_ids = {
            str(value)
            for value in supervisor.get("pre_turn_helper_receipt_ids") or []
            if str(value).strip()
        }
        pending_item_ids = {
            str(item.get("id") or "")
            for item in (record.get("contract") or {}).get("checklist") or []
            if str(item.get("status") or "pending") == "pending"
            and str(item.get("id") or "").strip()
        }
        read_only_receipt_item_ids = {
            str(item_id)
            for receipt in (record.get("helper_receipts") or [])[-300:]
            if isinstance(receipt, dict)
            and str(receipt.get("execution_id") or "").strip()
            and str(receipt.get("execution_id") or "") not in before_receipt_ids
            and not (receipt.get("observed_changed_paths") or [])
            for item_id in receipt.get("checklist_ids") or []
            if str(item_id) in pending_item_ids
            and str(item_id) not in consumed_evidence_ids
        }
        # A newly returned helper receipt may contain the exact facts needed by
        # the next bounded turn.  Grant each pending item one continuation when
        # its durable evidence advances.  Consumed item ids keep this finite;
        # a later workspace-changing receipt explicitly rearms its own bound
        # items in ``record_helper_receipt``.
        # Diagnostic prose alone is not convergence.  A new helper receipt
        # may continue immediately.  Pending-evidence text may continue only
        # at the stall boundary, or when a write receipt already rearmed that
        # item so the conductor can reconcile it.
        near_stall = (
            int(supervisor.get("no_progress_turns") or 0) + 1
            >= int(policy["maximum_no_progress_turns"])
        )
        write_backed_item_ids = {
            str(item_id)
            for receipt in (record.get("helper_receipts") or [])[-300:]
            if isinstance(receipt, dict)
            and (receipt.get("observed_changed_paths") or [])
            for item_id in receipt.get("checklist_ids") or []
            if str(item_id) in pending_item_ids
        }
        evidence_text_ids = {
            item_id
            for item_id in pending_evidence_continuation_ids
            if item_id in write_backed_item_ids or near_stall
        }
        continuation_ids = sorted(
            read_only_receipt_item_ids | evidence_text_ids
        )
        evidence_continuation = bool(
            not progressed
            and not free_transient_retry
            and continuation_ids
        )
        if progressed:
            supervisor["no_progress_turns"] = 0
            # A read-only receipt that already supplied a typed progress
            # milestone has served its continuation purpose.  Mark its bound
            # items consumed so a semantically duplicate receipt cannot buy an
            # additional no-progress turn later.
            if read_only_receipt_item_ids:
                consumed_evidence_ids.update(read_only_receipt_item_ids)
                supervisor["pending_evidence_continuation_item_ids"] = sorted(
                    consumed_evidence_ids
                )[:200]
        elif evidence_continuation:
            consumed_evidence_ids.update(continuation_ids)
            supervisor["pending_evidence_continuation_item_ids"] = sorted(
                consumed_evidence_ids
            )[:200]
        elif not free_transient_retry:
            supervisor["no_progress_turns"] = int(
                supervisor.get("no_progress_turns", 0)
            ) + 1
        if error:
            # A hard deadline can race with a final durable checklist update.
            # Preserve the diagnostic, but do not treat a demonstrably
            # productive turn as part of the consecutive error streak.  The
            # elapsed/turn ceilings still bound a slow operation, while the
            # error budget remains focused on repeated failed turns.
            if free_transient_retry:
                supervisor["error_turns"] = int(
                    supervisor.get("error_turns", 0)
                )
            else:
                supervisor["error_turns"] = (
                    0 if progressed
                    else int(supervisor.get("error_turns", 0)) + 1
                )
            supervisor["last_error"] = str(error)[:4000]
        else:
            supervisor["error_turns"] = 0
            supervisor["last_error"] = ""
        completion = record.get("completion") or {}
        terminal_completion = bool(
            record.get("state") == "completed"
            and completion.get("approved")
        )
        supervisor["last_finished_at"] = (
            str(completion.get("approved_at") or "").strip()
            if terminal_completion else ""
        ) or _now()
        # Keep the bounded terminal response from the headless supervisor.
        # Otherwise a no-progress turn records only that nothing changed,
        # making a deliberate yield indistinguishable from malformed tool use
        # or an agent that merely narrated its intent.  Store this only after
        # computing ``progressed`` so narrative output is never work progress.
        summary_source = (
            completion.get("summary")
            if terminal_completion else outcome_summary
        )
        summary = " ".join(str(summary_source or "").split())[:2000]
        if terminal_completion and not summary:
            summary = "Managed operation completed."
        supervisor["last_turn_summary"] = summary
        raw_usage = turn_usage if isinstance(turn_usage, dict) else {}
        normalized_usage = {}
        for key in (
            "prompt_tokens", "completion_tokens", "cached_prompt_tokens",
            "native_usage_updates", "model_request_count",
            "outer_peak_prompt_tokens", "tool_result_tokens_estimated",
            "tq_mcp_tool_count",
        ):
            if key not in raw_usage and key not in {
                "prompt_tokens", "completion_tokens",
            }:
                continue
            try:
                normalized_usage[key] = max(0, int(raw_usage.get(key) or 0))
            except (TypeError, ValueError):
                normalized_usage[key] = 0
        usage_semantics = str(raw_usage.get("usage_semantics") or "").strip()
        if usage_semantics:
            normalized_usage["usage_semantics"] = usage_semantics[:64]
        supervisor["last_turn_usage"] = normalized_usage
        active_seconds = _close_active_supervisor_turn(
            supervisor,
            ended_at=_parse_time(supervisor["last_finished_at"]),
        )
        supervisor["current_turn_id"] = ""
        supervisor["controller_id"] = ""
        supervisor.pop("pre_turn_signature", None)
        supervisor.pop("pre_turn_pending_evidence", None)
        supervisor.pop("pre_turn_helper_receipt_ids", None)
        stop_reason = ""
        if (not free_transient_retry
                and supervisor["error_turns"] >= policy["maximum_error_turns"]):
            stop_reason = "repeated supervised turn errors"
        elif supervisor["no_progress_turns"] >= policy["maximum_no_progress_turns"]:
            stop_reason = "supervised loop made no durable progress"
        if record.get("state") in TERMINAL_STATES:
            supervisor["enabled"] = False
            supervisor["status"] = record.get("state")
        elif not supervisor.get("enabled"):
            supervisor["status"] = "disabled"
        elif stop_reason:
            record["blocked_from_state"] = str(
                record.get("state") or "running"
            )
            record["state"] = "blocked"
            record["execution_authorized"] = False
            supervisor["enabled"] = False
            supervisor["status"] = "blocked"
            supervisor["last_error"] = stop_reason
            record["events"].append({
                "at": _now(), "type": "supervisor_stalled",
                "actor": "runtime", "reason": stop_reason,
            })
        elif record.get("state") in SUPERVISOR_ACTIVE_STATES:
            supervisor["status"] = "scheduled"
            supervisor["wake_reason"] = "fresh_turn_after_boundary"
            cooldown_until = (
                datetime.now(timezone.utc)
                + timedelta(seconds=max(
                    policy["cooldown_seconds"],
                    max(0.0, float(retry_delay_seconds or 0.0)),
                ))
            )
            existing_not_before = _parse_time(
                supervisor.get("next_turn_not_before")
            )
            if existing_not_before and existing_not_before > cooldown_until:
                cooldown_until = existing_not_before
            supervisor["next_turn_not_before"] = cooldown_until.isoformat()
        else:
            supervisor["status"] = "idle"
        record["supervisor"] = supervisor
        record["events"].append({
            "at": supervisor["last_finished_at"],
            "type": "supervisor_turn_finished", "actor": "runtime",
            "turn": supervisor.get("turn_count", 0),
            "progressed": progressed, "error": bool(error),
            "pending_evidence_continuation": evidence_continuation,
            "pending_evidence_item_ids": (
                continuation_ids if evidence_continuation else []
            ),
            "transient_error": bool(transient_error),
            "retry_route_changed": bool(retry_route_changed),
            "active_seconds": active_seconds,
            "active_elapsed_seconds": supervisor.get(
                "active_elapsed_seconds", 0.0,
            ),
            "outcome_summary": summary,
            "turn_usage": normalized_usage,
        })
        return _save(record)


def rotate_supervisor_route(operation_id: str, *, failed_port: int,
                            error: str = "", retry_delay_seconds: float = 1.0,
                            actor: str = "runtime") -> dict:
    """Move a supervised operation to its next explicitly allowed fallback."""
    with _LOCK:
        record = _load(operation_id)
        supervisor = _supervisor(record)
        routing = _normalize_supervisor_routing(supervisor.get("routing"))
        current = int(routing.get("port") or 0)
        try:
            failed = int(failed_port or current)
        except (TypeError, ValueError):
            failed = current
        candidates = [
            port for port in routing.get("fallback_ports") or []
            if int(port) != failed
        ]
        next_port = int(candidates.pop(0)) if candidates else 0
        if next_port:
            rotated = candidates
            if failed and failed != next_port:
                rotated.append(failed)
            routing["port"] = next_port
            routing["fallback_ports"] = rotated
        delay = max(0.1, min(float(retry_delay_seconds or 1.0), 3600.0))
        supervisor["routing"] = _normalize_supervisor_routing(routing)
        supervisor["last_error"] = str(error or "transient endpoint failure")[:4000]
        supervisor["next_turn_not_before"] = (
            datetime.now(timezone.utc) + timedelta(seconds=delay)
        ).isoformat()
        record["supervisor"] = supervisor
        record["events"].append({
            "at": _now(),
            "type": "supervisor_route_rotated" if next_port else "supervisor_route_deferred",
            "actor": str(actor)[:80],
            "failed_port": failed,
            "next_port": next_port or current,
            "retry_delay_seconds": delay,
            "error": str(error or "")[:1000],
        })
        return _save(record)


def defer_supervisor_turn(operation_id: str, *, turn_id: str,
                          reason: str = "session busy") -> dict:
    """Release an unstarted lease without consuming progress/error budgets."""
    with _LOCK:
        record = _load(operation_id)
        supervisor = _supervisor(record)
        if supervisor.get("current_turn_id") != str(turn_id):
            raise ManagedOperationError("Supervisor turn lease is stale")
        supervisor["turn_count"] = max(0, int(supervisor.get("turn_count", 0)) - 1)
        # A busy-session deferral never entered useful model execution.
        supervisor["current_turn_started_at"] = None
        supervisor["current_turn_id"] = ""
        supervisor["controller_id"] = ""
        supervisor.pop("pre_turn_signature", None)
        supervisor.pop("pre_turn_pending_evidence", None)
        supervisor.pop("pre_turn_helper_receipt_ids", None)
        if supervisor.get("enabled") and record.get("state") in SUPERVISOR_ACTIVE_STATES:
            supervisor["status"] = "scheduled"
            supervisor["wake_reason"] = str(reason)[:240]
            supervisor["next_turn_not_before"] = (
                datetime.now(timezone.utc) + timedelta(seconds=1)
            ).isoformat()
        else:
            supervisor["status"] = record.get("state", "idle")
        record["supervisor"] = supervisor
        record["events"].append({
            "at": _now(), "type": "supervisor_turn_deferred",
            "actor": "runtime", "reason": str(reason)[:1000],
        })
        return _save(record)


def update_contract(operation_id: str, contract: dict, *, actor: str = "user") -> dict:
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        if record["state"] not in {"planning", "ready", "paused"}:
            raise ManagedOperationError("The contract can only change while planning, ready, or paused")
        normalized = _normalize_contract(contract, record.get("contract"))
        if normalized == (record.get("contract") or {}):
            # A full-contract update is intentionally idempotent, but callers
            # must be able to distinguish an accepted change from a no-op.
            # Planning and paused records still need the normal deterministic
            # readiness transition: the operator commonly resubmits the
            # finalized contract unchanged to approve Start. Do not churn the
            # contract version or event history for that state-only change.
            validation_errors = _contract_validation_errors(normalized)
            desired_state = (
                "ready"
                if not normalized["open_questions"] and not validation_errors
                else "planning"
            )
            state_reconciled = (
                record.get("state") in {"planning", "paused"}
                and record.get("state") != desired_state
            )
            if state_reconciled:
                record["state"] = desired_state
                record["execution_authorized"] = False
                record["contract_validation_errors"] = validation_errors
                result = _save(record)
            else:
                result = deepcopy(record)
            result["contract_update"] = {
                "changed": False,
                "reason": "normalized contract is unchanged",
                "contract_version": int(record.get("contract_version", 0)),
                "contract_hash": str(record.get("contract_hash") or ""),
            }
            result.setdefault(
                "contract_validation_errors",
                validation_errors,
            )
            return result
        if (
            record["state"] == "paused"
            and _workspace_change_policy(record) == "read_only"
            and normalized.get("workspace_change_policy") == "bounded_writes"
            and str(actor or "").strip().lower() != "user"
        ):
            raise ManagedOperationError(
                "Only the operator may relax a read-only workspace policy after "
                "execution has begun"
            )
        actor_key = str(actor or "").strip().lower()
        if (
            _execution_has_begun(record)
            and actor_key not in {"user", "operator"}
        ):
            previous = record.get("contract") or {}
            if _course_field_values(normalized) != _course_field_values(previous):
                raise ManagedOperationError(
                    "After Start, only the operator may change the objective, "
                    "deliverables, constraints, non_goals, or decisions"
                )
            previous_items = {
                str(item.get("id") or ""): item
                for item in previous.get("checklist") or []
                if isinstance(item, dict) and str(item.get("id") or "").strip()
            }
            next_items = {
                str(item.get("id") or ""): item
                for item in normalized.get("checklist") or []
                if isinstance(item, dict) and str(item.get("id") or "").strip()
            }
            missing = [
                item_id for item_id in previous_items if item_id not in next_items
            ]
            rewritten = [
                item_id
                for item_id, item in previous_items.items()
                if item_id in next_items
                and _item_theory_signature(item)
                != _item_theory_signature(next_items[item_id])
            ]
            if missing or rewritten:
                raise ManagedOperationError(
                    "After Start, only the operator may rewrite an existing "
                    "item's acceptance, owned paths, or verification gate: "
                    + ", ".join((missing + rewritten)[:8])
                )
        record["contract"] = normalized
        record["contract_version"] = int(record.get("contract_version", 0)) + 1
        record["contract_hash"] = _contract_hash(normalized)
        validation_errors = _contract_validation_errors(normalized)
        record["contract_validation_errors"] = validation_errors
        record["state"] = (
            "ready"
            if not normalized["open_questions"] and not validation_errors
            else "planning"
        )
        record["execution_authorized"] = False
        record["completion"] = {"approved": False, "approved_at": None, "summary": ""}
        record["reports"] = []
        record["active_repair_item_ids"] = []
        record["reviewed_gate_ids"] = []
        record["active_review_gate_ids"] = []
        record["phase_review_history"] = []
        record["read_only_violation"] = None
        record["events"].append({"at": _now(), "type": "contract_updated", "actor": str(actor)[:80]})
        result = _save(record)
        result["contract_update"] = {
            "changed": True,
            "contract_version": int(result.get("contract_version", 0)),
            "contract_hash": str(result.get("contract_hash") or ""),
        }
        return result


def revise_checklist(
    operation_id: str,
    items,
    *,
    workspace_change_policy: str = "",
    actor: str = "orchestrator",
) -> dict:
    """Atomically replace a planning checklist and its mutation authority.

    The explicit policy keeps inspection-only plans from depending on a model's
    interpretation of ``verification_gate``.  An omitted policy preserves the
    existing ``auto`` compatibility behavior.
    """
    requested_policy = str(workspace_change_policy or "").strip().lower()
    if requested_policy and requested_policy not in {
        "read_only", "bounded_writes",
    }:
        raise ManagedOperationError(
            "workspace_change_policy must be read_only or bounded_writes"
        )
    with _LOCK:
        current = _load(operation_id)
        contract = dict(current.get("contract") or {})
        contract["checklist"] = items
        if requested_policy:
            contract["workspace_change_policy"] = requested_policy
        return update_contract(operation_id, contract, actor=actor)


_CHECKLIST_CONTRACT_REFINEMENT_FIELDS = frozenset({
    "text", "priority", "work_shape", "rationale",
    "acceptance_criteria", "owned_paths", "dependencies", "wave",
    "review_after", "verification_gate", "required_artifact_kinds",
    "required_tools", "required_image_viewport", "watch_paths",
})


def _legacy_stale_receipt_floor(record: dict, item: dict) -> int:
    """Recover a missing stale boundary without discarding later evidence.

    Older records can contain ``stale=True`` and ``stale_at`` but no receipt
    id or index.  Server ``recorded_at`` timestamps let us place the boundary
    at the newest receipt that existed when the item became stale.  If any
    timestamp is unavailable, fall back to the conservative current tail.
    """
    receipts = list(record.get("helper_receipts") or [])
    fallback = len(receipts) - 1
    stale_at = _parse_time(item.get("stale_at"))
    if stale_at is None:
        return fallback
    floor = -1
    for index, receipt in enumerate(receipts):
        if not isinstance(receipt, dict):
            return fallback
        recorded_at = _parse_time(receipt.get("recorded_at"))
        if recorded_at is None:
            return fallback
        if recorded_at <= stale_at:
            floor = index
    return floor


def _split_pending_checklist_item(
    operation_id: str,
    item_id: str,
    replacement_items,
    *,
    actor: str,
) -> dict:
    """Atomically replace one unwritten pending item with focused children."""
    if not isinstance(replacement_items, list) or not (
        2 <= len(replacement_items) <= 8
    ):
        raise ManagedOperationError(
            "replacement_items must contain between 2 and 8 focused items"
        )
    normalized_replacements = _normalize_checklist(replacement_items)
    if any(
        item.get("status") != "pending"
        or item.get("evidence")
        or item.get("stale")
        for item in normalized_replacements
    ):
        raise ManagedOperationError(
            "Replacement checklist items must be new pending work without "
            "evidence or stale state"
        )

    with _LOCK:
        current = _load(operation_id)
        active_pending_correction = current["state"] in EXECUTION_STATES
        if (
            current["state"] not in {"planning", "ready", "paused"}
            and not active_pending_correction
        ):
            raise ManagedOperationError(
                "Checklist items can only be split while planning, ready, "
                "paused, or during active execution"
            )
        if active_pending_correction:
            _assert_request_supervisor_turn(current)
            if str(actor or "").strip().lower() not in {
                "orchestrator", "owner_orchestrator",
            }:
                raise ManagedOperationError(
                    "Only the owning orchestrator may split an active pending item"
                )

        contract = deepcopy(current.get("contract") or {})
        checklist = list(contract.get("checklist") or [])
        target_index = next(
            (
                index for index, item in enumerate(checklist)
                if str(item.get("id") or "") == item_id
            ),
            None,
        )
        if target_index is None:
            raise ManagedOperationError(f"Unknown checklist item: {item_id}")
        target = checklist[target_index]
        if str(target.get("status") or "pending") != "pending":
            raise ManagedOperationError(
                "Only a pending checklist item can be split"
            )

        for receipt in current.get("helper_receipts") or []:
            if not isinstance(receipt, dict):
                continue
            receipt_item_ids = {
                str(value)
                for value in [
                    *(receipt.get("requested_checklist_ids") or []),
                    *(receipt.get("checklist_ids") or []),
                ]
                if str(value).strip()
            }
            changed_paths = list(
                receipt.get("observed_changed_paths")
                or receipt.get("changed_paths")
                or []
            )
            if item_id in receipt_item_ids and changed_paths:
                raise ManagedOperationError(
                    "A pending item with a write receipt cannot be split; "
                    "pause for operator review instead"
                )

        existing_ids = {
            str(item.get("id") or "") for item in checklist
            if str(item.get("id") or "") != item_id
        }
        replacement_ids = {
            str(item.get("id") or "") for item in normalized_replacements
        }
        duplicate_ids = sorted(existing_ids & replacement_ids)
        if item_id in replacement_ids or duplicate_ids:
            raise ManagedOperationError(
                "Replacement checklist ids must be new and unique: "
                + ", ".join(([item_id] if item_id in replacement_ids else [])
                            + duplicate_ids)
            )

        original_dependencies = list(target.get("dependencies") or [])
        referenced_replacements = {
            dependency
            for item in normalized_replacements
            for dependency in (item.get("dependencies") or [])
            if dependency in replacement_ids
        }
        roots = [
            item for item in normalized_replacements
            if not any(
                dependency in replacement_ids
                for dependency in (item.get("dependencies") or [])
            )
        ]
        leaves = [
            item["id"] for item in normalized_replacements
            if item["id"] not in referenced_replacements
        ]
        if not roots or not leaves:
            raise ManagedOperationError(
                "Replacement checklist items must form an acyclic focused graph"
            )
        for root in roots:
            root["dependencies"] = list(dict.fromkeys([
                *original_dependencies,
                *(root.get("dependencies") or []),
            ]))

        for item in checklist:
            if item is target or item.get("id") in replacement_ids:
                continue
            dependencies = list(item.get("dependencies") or [])
            if item_id not in dependencies:
                continue
            rewired: list[str] = []
            for dependency in dependencies:
                values = leaves if dependency == item_id else [dependency]
                for value in values:
                    if value not in rewired:
                        rewired.append(value)
            item["dependencies"] = rewired

        contract["checklist"] = [
            *checklist[:target_index],
            *normalized_replacements,
            *checklist[target_index + 1:],
        ]
        normalized = _normalize_contract(contract, current.get("contract"))
        validation_errors = _contract_validation_errors(normalized)
        if validation_errors:
            raise ManagedOperationError(
                "Split checklist contract is invalid: "
                + "; ".join(validation_errors[:8])
            )
        current["contract"] = normalized
        current["contract_version"] = int(
            current.get("contract_version", 0)
        ) + 1
        current["contract_hash"] = _contract_hash(normalized)
        current["contract_validation_errors"] = []
        current["completion"] = {
            "approved": False, "approved_at": None, "summary": "",
        }
        active_repairs: list[str] = []
        for value in current.get("active_repair_item_ids") or []:
            candidates = (
                [item["id"] for item in normalized_replacements]
                if value == item_id else [value]
            )
            for candidate in candidates:
                if candidate not in active_repairs:
                    active_repairs.append(candidate)
        current["active_repair_item_ids"] = active_repairs
        convergence = current.setdefault("convergence", {})
        convergence["last_repair_signature"] = ""
        convergence["stagnant_rounds"] = 0
        current["events"].append({
            "at": _now(),
            "type": (
                "active_pending_checklist_split"
                if active_pending_correction else "checklist_item_split"
            ),
            "actor": str(actor)[:80],
            "item_id": item_id,
            "replacement_item_ids": [
                item["id"] for item in normalized_replacements
            ],
            "downstream_dependency_ids": leaves,
        })
        return _save(current)


def refine_checklist_item(
    operation_id: str,
    item_id: str,
    updates: dict,
    *,
    actor: str = "orchestrator",
) -> dict:
    """Refine one task contract without rewriting the whole plan.

    This is the typed, atomic counterpart to ``revise_checklist`` for a small
    contract correction discovered after planning.  Identity, completion
    status, evidence, and stale-state fields are deliberately immutable here;
    callers may change only execution/observation contract fields.  Pending
    items use the canonical update path.  During active execution, the owning
    orchestrator may correct only the text, rationale, or owned paths of a
    still-pending item that has no write receipt.  That narrow path fixes a
    proven bad file scope without appending a duplicate task or weakening a
    completed contract.  While paused, a passed item also permits one
    deliberately narrow operation: removing acceptance criteria.  That
    preserves completed implementation evidence, invalidates passed
    verification gates whose receipts belong to the prior contract version,
    and clears prior review state.  It cannot add, rewrite, or reorder a
    criterion.
    """
    item_id = str(item_id or "").strip()
    if not item_id:
        raise ManagedOperationError("item_id is required")
    if not isinstance(updates, dict) or not updates:
        raise ManagedOperationError("updates must be a non-empty object")
    if "replacement_items" in updates:
        if set(updates) != {"replacement_items"}:
            raise ManagedOperationError(
                "replacement_items cannot be combined with ordinary field updates"
            )
        return _split_pending_checklist_item(
            operation_id,
            item_id,
            updates["replacement_items"],
            actor=actor,
        )
    unsupported = sorted(
        str(key) for key in updates
        if str(key) not in _CHECKLIST_CONTRACT_REFINEMENT_FIELDS
    )
    if unsupported:
        raise ManagedOperationError(
            "Checklist refinement cannot change: " + ", ".join(unsupported)
        )
    with _LOCK:
        current = _load(operation_id)
        active_pending_correction = current["state"] in EXECUTION_STATES
        if (
            current["state"] not in {"planning", "ready", "paused"}
            and not active_pending_correction
        ):
            raise ManagedOperationError(
                "Checklist contracts can only be refined while planning, ready, "
                "paused, or through the bounded active pending-item correction"
            )
        if active_pending_correction:
            _assert_request_supervisor_turn(current)
            if str(actor or "").strip().lower() not in {
                "orchestrator", "owner_orchestrator",
            }:
                raise ManagedOperationError(
                    "Only the owning orchestrator may correct an active pending item"
                )
        contract = deepcopy(current.get("contract") or {})
        checklist = contract.get("checklist") or []
        target = next(
            (item for item in checklist if str(item.get("id") or "") == item_id),
            None,
        )
        if target is None:
            raise ManagedOperationError(f"Unknown checklist item: {item_id}")
        target_status = str(target.get("status") or "pending")
        if active_pending_correction:
            if target_status != "pending":
                raise ManagedOperationError(
                    "Only a pending checklist item can be corrected during active "
                    "execution"
                )
            unsupported_active = sorted(
                set(updates) - {"text", "rationale", "owned_paths"}
            )
            if unsupported_active:
                raise ManagedOperationError(
                    "Active pending-item correction may change only text, rationale, "
                    "or owned_paths: " + ", ".join(unsupported_active)
                )
            write_receipts = []
            for receipt in current.get("helper_receipts") or []:
                if not isinstance(receipt, dict):
                    continue
                receipt_item_ids = {
                    str(value)
                    for value in [
                        *(receipt.get("requested_checklist_ids") or []),
                        *(receipt.get("checklist_ids") or []),
                    ]
                    if str(value).strip()
                }
                changed_paths = list(
                    receipt.get("observed_changed_paths")
                    or receipt.get("changed_paths")
                    or []
                )
                if item_id in receipt_item_ids and changed_paths:
                    write_receipts.append(str(receipt.get("execution_id") or ""))
            if write_receipts:
                raise ManagedOperationError(
                    "An active pending item with a write receipt cannot be refined; "
                    "pause for operator review instead"
                )
            for key, value in updates.items():
                target[str(key)] = deepcopy(value)
            normalized = _normalize_contract(contract, current.get("contract"))
            validation_errors = _contract_validation_errors(normalized)
            if validation_errors:
                raise ManagedOperationError(
                    "Refined checklist contract is invalid: "
                    + "; ".join(validation_errors[:8])
                )
            current["contract"] = normalized
            current["contract_version"] = int(
                current.get("contract_version", 0)
            ) + 1
            current["contract_hash"] = _contract_hash(normalized)
            current["contract_validation_errors"] = []
            current["completion"] = {
                "approved": False, "approved_at": None, "summary": "",
            }
            convergence = current.setdefault("convergence", {})
            convergence["last_repair_signature"] = ""
            convergence["stagnant_rounds"] = 0
            current["events"].append({
                "at": _now(),
                "type": "active_pending_checklist_refined",
                "actor": str(actor)[:80],
                "item_id": item_id,
                "updated_fields": sorted(str(key) for key in updates),
            })
            return _save(current)
        if target_status != "pending":
            safe_passed_narrowing = (
                current["state"] == "paused"
                and target_status == "passed"
                and set(updates) == {"acceptance_criteria"}
            )
            if not safe_passed_narrowing:
                raise ManagedOperationError(
                    "Only a pending checklist item's task contract can be "
                    "refined, except for criteria-only narrowing of a passed "
                    "item while paused"
                )

            old_criteria = list(target.get("acceptance_criteria") or [])
            target["acceptance_criteria"] = deepcopy(
                updates["acceptance_criteria"]
            )
            normalized = _normalize_contract(contract, current.get("contract"))
            normalized_target = next(
                item for item in normalized["checklist"]
                if str(item.get("id") or "") == item_id
            )
            new_criteria = list(
                normalized_target.get("acceptance_criteria") or []
            )
            old_index = 0
            ordered_subset = True
            for criterion in new_criteria:
                try:
                    old_index = old_criteria.index(criterion, old_index) + 1
                except ValueError:
                    ordered_subset = False
                    break
            if (
                not new_criteria
                or len(new_criteria) >= len(old_criteria)
                or not ordered_subset
            ):
                raise ManagedOperationError(
                    "A passed checklist item may only remove existing "
                    "acceptance criteria while preserving their order"
                )

            invalidated_gate_ids = []
            now = _now()
            for item in normalized["checklist"]:
                if (
                    item.get("verification_gate")
                    and item.get("status") == "passed"
                ):
                    invalidated_gate_ids.append(str(item.get("id") or ""))
                    item["stale"] = True
                    item["stale_at"] = now
                    item["stale_reason"] = (
                        "Contract acceptance criteria were narrowed; fresh "
                        "verification is required for the new contract version"
                    )
                    item["stale_evidence"] = str(
                        item.get("evidence") or ""
                    )[:8000]
                    item["status"] = "pending"
                    item["evidence"] = ""

            validation_errors = _contract_validation_errors(normalized)
            if validation_errors:
                raise ManagedOperationError(
                    "Narrowed checklist contract is invalid: "
                    + "; ".join(validation_errors[:8])
                )
            current["contract"] = normalized
            current["contract_version"] = int(
                current.get("contract_version", 0)
            ) + 1
            current["contract_hash"] = _contract_hash(normalized)
            current["contract_validation_errors"] = []
            current["state"] = "ready"
            current["execution_authorized"] = False
            current["completion"] = {
                "approved": False, "approved_at": None, "summary": "",
            }
            current["reports"] = []
            current["active_repair_item_ids"] = []
            current["reviewed_gate_ids"] = []
            current["active_review_gate_ids"] = []
            current["phase_review_history"] = []
            current["read_only_violation"] = None
            current["events"].append({
                "at": now,
                "type": "passed_checklist_criteria_narrowed",
                "actor": str(actor)[:80],
                "item_id": item_id,
                "removed_criteria": [
                    criterion for criterion in old_criteria
                    if criterion not in new_criteria
                ],
                "invalidated_verification_gate_ids": invalidated_gate_ids,
            })
            return _save(current)
        paused_repair_refinement = bool(
            current["state"] == "paused"
            and str(current.get("paused_from_state") or "") == "repairing"
            and item_id in _durable_pending_repair_item_ids(current)
        )
        if paused_repair_refinement:
            # Records written before stale_receipt_floor was normalized can
            # retain ``stale=True`` without any resolvable boundary.  A
            # paused operator refinement is the safe point to establish a new
            # floor: evidence already present stays historical and only a
            # later receipt may satisfy the repaired contract.
            if (
                bool(target.get("stale"))
                and not str(target.get("stale_by_receipt") or "").strip()
                and not isinstance(target.get("stale_receipt_floor"), int)
            ):
                target["stale_receipt_floor"] = _legacy_stale_receipt_floor(
                    current, target,
                )
            for key, value in updates.items():
                target[str(key)] = deepcopy(value)
            normalized = _normalize_contract(contract, current.get("contract"))
            actor_key = str(actor or "").strip().lower()
            previous_target = next(
                item for item in current["contract"]["checklist"]
                if str(item.get("id") or "") == item_id
            )
            normalized_target = next(
                item for item in normalized["checklist"]
                if str(item.get("id") or "") == item_id
            )
            if (
                _execution_has_begun(current)
                and actor_key not in {"user", "operator"}
                and _item_theory_signature(previous_target)
                != _item_theory_signature(normalized_target)
            ):
                raise ManagedOperationError(
                    "After Start, only the operator may rewrite an existing "
                    "item's acceptance, owned paths, or verification gate: "
                    + item_id
                )
            validation_errors = _contract_validation_errors(normalized)
            if validation_errors:
                raise ManagedOperationError(
                    "Refined checklist contract is invalid: "
                    + "; ".join(validation_errors[:8])
                )
            current["contract"] = normalized
            current["contract_version"] = int(
                current.get("contract_version", 0)
            ) + 1
            current["contract_hash"] = _contract_hash(normalized)
            current["contract_validation_errors"] = []
            current["completion"] = {
                "approved": False, "approved_at": None, "summary": "",
            }
            convergence = current.setdefault("convergence", {})
            convergence["last_repair_signature"] = ""
            convergence["stagnant_rounds"] = 0
            current["events"].append({
                "at": _now(),
                "type": "paused_repair_checklist_refined",
                "actor": str(actor)[:80],
                "item_id": item_id,
                "updated_fields": sorted(str(key) for key in updates),
                "repair_item_ids": _durable_pending_repair_item_ids(current),
            })
            return _save(current)
        for key, value in updates.items():
            target[str(key)] = deepcopy(value)
        return update_contract(operation_id, contract, actor=actor)


def _pending_review_expansion_ids(record: dict) -> list[str]:
    """Return pending tasks appended during the active review cycle.

    A reviewer can identify a bounded repair task after the review gate has
    already started.  Appending that task increments the contract version and
    requires the current committee to review the new contract, but the task is
    still part of the same repair decision.  Keep it inside the repair barrier
    with the gate that must be reverified.
    """
    events = list(record.get("events") or [])
    review_start = -1
    for index, event in enumerate(events):
        if isinstance(event, dict) and event.get("type") == "review_started":
            review_start = index
    if review_start < 0:
        return []
    pending_ids = {
        str(item.get("id") or "")
        for item in record.get("contract", {}).get("checklist", [])
        if str(item.get("id") or "")
        and item.get("status") not in {"passed", "waived"}
    }
    expanded = []
    for event in events[review_start + 1:]:
        if not isinstance(event, dict) or event.get("type") != "checklist_expanded":
            continue
        for item_id in event.get("item_ids") or []:
            item_id = str(item_id or "")
            if item_id in pending_ids and item_id not in expanded:
                expanded.append(item_id)
    return expanded


def _durable_pending_repair_item_ids(record: dict) -> list[str]:
    """Return still-pending checklist items durably accepted as repair work.

    ``active_repair_item_ids`` is the primary authority. A paused operator may
    refine a task's scheduling contract, however, and older TQ releases reset
    that transient barrier list while preserving the immutable event history.
    Recover only explicit repair provenance: ids recorded on a repair event,
    ids used to extend an active barrier, or the checklist expansion
    immediately preceding the legacy atomic ``repair_started`` event. This is
    deliberately event-based rather than inferred from task names or prose.
    """
    pending_ids = {
        str(item.get("id") or "")
        for item in record.get("contract", {}).get("checklist", [])
        if str(item.get("id") or "")
        and item.get("status") not in {"passed", "waived"}
    }
    durable: list[str] = []

    def add(values) -> None:
        for value in values or []:
            item_id = str(value or "")
            if item_id in pending_ids and item_id not in durable:
                durable.append(item_id)

    add(record.get("active_repair_item_ids") or [])
    events = list(record.get("events") or [])
    last_repair_start = max((
        index for index, event in enumerate(events)
        if isinstance(event, dict) and event.get("type") == "repair_started"
    ), default=-1)
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        event_type = str(event.get("type") or "")
        if event_type == "repair_barrier_extended":
            add(event.get("item_ids") or [])
            continue
        if (
            event_type == "owner_reopened_after_failed_gate"
            and record.get("state") == "repairing"
            and index > last_repair_start
        ):
            add(event.get("item_ids") or [])
            continue
        if event_type != "repair_started":
            continue
        item_ids = list(event.get("item_ids") or [])
        if item_ids:
            add(item_ids)
            continue
        # Compatibility for atomic repair events written before repair ids
        # were included on ``repair_started`` itself.
        if index:
            previous = events[index - 1]
            if (
                isinstance(previous, dict)
                and previous.get("type") == "checklist_expanded"
            ):
                add(previous.get("item_ids") or [])
    return durable


def _begin_repair(
    record: dict, *, reviews: dict | None = None,
    reviewed_contract_version: int | None = None,
    repair_item_ids: list[str] | None = None,
) -> None:
    """Mutate one reviewing record into a bounded repair round."""
    maximum = int(record.get("review_policy", {}).get("maximum_repair_rounds", 2))
    current = int(record.get("repair_round", 0))
    if current >= maximum:
        raise ManagedOperationError(
            "Bounded repair limit reached; block the operation and ask the user for direction"
        )
    reviews = deepcopy(reviews) if reviews is not None else review_summary(record)
    pending_ids = sorted(
        item.get("id", "")
        for item in record.get("contract", {}).get("checklist", [])
        if item.get("status") not in {"passed", "waived"}
    )
    repair_signature = hashlib.sha256(_canonical({
        "blocking": [
            (item.get("category"), item.get("summary"), item.get("checklist_id"))
            for item in reviews.get("blocking_findings", [])
        ],
        "suggested": [item.get("text") for item in reviews.get("suggested_tasks", [])],
        "pending": pending_ids,
    }).encode("utf-8")).hexdigest()
    convergence = record.setdefault("convergence", {})
    if repair_signature == convergence.get("last_repair_signature"):
        convergence["stagnant_rounds"] = int(convergence.get("stagnant_rounds", 0)) + 1
    else:
        convergence["stagnant_rounds"] = 0
    maximum_stagnant = int(
        record.get("review_policy", {}).get("maximum_stagnant_rounds", 2)
    )
    if int(convergence.get("stagnant_rounds", 0)) >= maximum_stagnant:
        raise ManagedOperationError(
            "Repair convergence stalled on the same backlog/findings; block the operation and ask the user for direction"
        )
    convergence["last_repair_signature"] = repair_signature
    waived_ids = {
        str(item.get("id") or "")
        for item in record.get("contract", {}).get("checklist", [])
        if isinstance(item, dict)
        and str(item.get("status") or "") == "waived"
    }
    active_gate_ids = [
        str(item_id) for item_id in record.get("active_review_gate_ids", [])
        if str(item_id) and str(item_id) not in waived_ids
    ]
    reopen_active_gates = bool(
        repair_item_ids is None and active_gate_ids
    )
    if reopen_active_gates:
        repair_item_ids = list(active_gate_ids)
        for item_id in _durable_pending_repair_item_ids(record):
            if item_id not in repair_item_ids:
                repair_item_ids.append(item_id)
        for item_id in _pending_review_expansion_ids(record):
            if item_id not in repair_item_ids:
                repair_item_ids.append(item_id)
        blocking_text = "; ".join(
            str(item.get("summary") or "").strip()
            for item in reviews.get("blocking_findings", [])
            if str(item.get("summary") or "").strip()
        )[:4000]
        for item in record.get("contract", {}).get("checklist", []):
            if str(item.get("id") or "") not in active_gate_ids:
                continue
            item["status"] = "pending"
            item["evidence"] = (
                "Reopened by the review committee for bounded repair"
                + (f": {blocking_text}" if blocking_text else ".")
            )[:8000]
            item["stale"] = False
            item["stale_at"] = ""
            item["stale_reason"] = ""
            item["stale_by_receipt"] = ""
            item["stale_paths"] = []
    if active_gate_ids:
        if not reopen_active_gates:
            reviewed_gate_ids = list(record.get("reviewed_gate_ids", []))
            for item_id in active_gate_ids:
                if item_id not in reviewed_gate_ids:
                    reviewed_gate_ids.append(item_id)
            record["reviewed_gate_ids"] = reviewed_gate_ids
        else:
            record["reviewed_gate_ids"] = [
                item_id for item_id in record.get("reviewed_gate_ids", [])
                if item_id not in set(active_gate_ids)
            ]
        record.setdefault("phase_review_history", []).append({
            "at": _now(),
            "review_round": int(record.get("review_round", 0)),
            "contract_version": int(
                record.get("contract_version", 0)
                if reviewed_contract_version is None
                else reviewed_contract_version
            ),
            "gate_ids": active_gate_ids,
            "report_count": int(reviews.get("report_count", 0)),
            "distinct_model_count": int(
                reviews.get("distinct_model_count", 0)
            ),
            "outcome": (
                "gate_reopened_for_repair"
                if reopen_active_gates else "repair_required"
            ),
        })
        record["phase_review_history"] = record["phase_review_history"][-100:]
        record["active_review_gate_ids"] = []
    record["repair_round"] = current + 1
    if repair_item_ids is not None:
        record["active_repair_item_ids"] = [
            str(item_id) for item_id in repair_item_ids
            if str(item_id) and str(item_id) not in waived_ids
        ]
    if reopen_active_gates:
        record["contract_hash"] = _contract_hash(record["contract"])
    record["state"] = "repairing"
    record["execution_authorized"] = True


def _continue_passed_phase_review(record: dict, *, actor: str) -> tuple[list[str], dict]:
    """Advance a unanimously passed mid-operation review gate.

    This is a deterministic state transition, not a planning decision: the
    reviewer committee has already passed, its material backlog is exhausted,
    and planned checklist work remains.  Keeping the mutation in one helper
    lets an owning orchestrator call it explicitly while also allowing the
    supervisor lease boundary to reconcile a model that merely narrated the
    same administrative next step.
    """
    if record.get("state") != "reviewing":
        raise ManagedOperationError(
            f"Cannot continue phase work in state {record.get('state')}"
        )
    reviews = review_summary(record)
    if not reviews["can_complete"]:
        raise ManagedOperationError(
            "The current phase-review committee has not unanimously passed "
            "with no blocking findings and an exhausted review backlog"
        )
    incomplete = [
        str(item.get("id") or "")
        for item in record.get("contract", {}).get("checklist", [])
        if item.get("status") not in {"passed", "waived"}
    ]
    if not incomplete:
        raise ManagedOperationError(
            "The checklist is complete; approve completion instead of continuing"
        )
    active_gate_ids = [
        str(item_id) for item_id in record.get("active_review_gate_ids", [])
        if str(item_id)
    ]
    if not active_gate_ids:
        raise ManagedOperationError(
            "No active phase-review gate is available to continue"
        )
    reviewed_gate_ids = list(record.get("reviewed_gate_ids", []))
    for item_id in active_gate_ids:
        if item_id not in reviewed_gate_ids:
            reviewed_gate_ids.append(item_id)
    record["reviewed_gate_ids"] = reviewed_gate_ids
    record.setdefault("phase_review_history", []).append({
        "at": _now(),
        "review_round": int(record.get("review_round", 0)),
        "contract_version": int(record.get("contract_version", 0)),
        "gate_ids": active_gate_ids,
        "report_count": int(reviews.get("report_count", 0)),
        "distinct_model_count": int(reviews.get("distinct_model_count", 0)),
    })
    record["phase_review_history"] = record["phase_review_history"][-100:]
    record["active_review_gate_ids"] = []
    record["active_repair_item_ids"] = []
    record["state"] = "running"
    record["execution_authorized"] = True
    return active_gate_ids, reviews


def transition(operation_id: str, action: str, *, actor: str = "user", reason: str = "") -> dict:
    action = str(action or "").strip().lower()
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        state = record["state"]
        checklist = record.get("contract", {}).get("checklist", [])

        def ensure_executable_backlog() -> None:
            if not any(
                item.get("status") == "pending" for item in checklist
            ):
                raise ManagedOperationError(
                    "No pending checklist work remains; add or reopen a "
                    "checklist item before starting execution"
                )

        if action == "start":
            if state not in {"planning", "ready", "paused"}:
                raise ManagedOperationError(f"Cannot start an operation in state {state}")
            if record["contract"].get("open_questions"):
                raise ManagedOperationError("Resolve or remove open questions before starting")
            validation_errors = _contract_validation_errors(record["contract"])
            if validation_errors:
                raise ManagedOperationError(validation_errors[0])
            _validate_checklist_dependencies(checklist)
            ensure_executable_backlog()
            if record["contract"].get("require_task_contracts"):
                incomplete = _incomplete_task_contract_ids(
                    record["contract"].get("checklist", [])
                )
                if incomplete:
                    preview = ", ".join(incomplete[:8])
                    suffix = f" (+{len(incomplete) - 8} more)" if len(incomplete) > 8 else ""
                    raise ManagedOperationError(
                        "Execution task contracts are incomplete; each pending item "
                        "requires acceptance_criteria, owned_paths, rationale, and "
                        "wave; a read-only verification gate may use watch_paths "
                        "instead of owned_paths: "
                        + preview + suffix
                    )
            resumed_state = (
                str(record.pop("paused_from_state", "running") or "running")
                if state == "paused" else "running"
            )
            if resumed_state not in {"running", "repairing", "reviewing"}:
                resumed_state = "running"
            record["state"] = resumed_state
            record["execution_authorized"] = resumed_state in {"running", "repairing"}
            record["workspace_provenance"] = _workspace_provenance(
                record["workspace_root"]
            )
            event_type = "started" if state != "paused" else "resumed"
        elif action == "pause":
            if state not in {"running", "repairing", "reviewing", "blocked"}:
                raise ManagedOperationError(f"Cannot pause an operation in state {state}")
            # A blocked supervisor is execution-disabled, but its contract is
            # intentionally immutable until the operation is paused.  Preserve
            # the interrupted phase and enter that editable state directly;
            # requiring blocked -> resume -> pause creates a race in which the
            # supervisor can claim new work before the operator can pause it.
            if state == "blocked":
                paused_from_state = str(
                    record.pop("blocked_from_state", "") or "running"
                )
                if paused_from_state not in {
                    "running", "repairing", "reviewing",
                }:
                    paused_from_state = "running"
                record["paused_from_state"] = paused_from_state
            else:
                record["paused_from_state"] = state
            record["state"] = "paused"
            record["execution_authorized"] = False
            event_type = "paused"
        elif action == "resume":
            if state not in {"paused", "blocked"}:
                raise ManagedOperationError(f"Cannot resume an operation in state {state}")
            resume_key = "paused_from_state" if state == "paused" else "blocked_from_state"
            resumed_state = str(record.pop(resume_key, "") or "")
            if not resumed_state and state == "blocked":
                # Compatibility for records blocked before blocked_from_state
                # was persisted. A current committee attached to active phase
                # gates is unambiguous durable evidence that review was the
                # interrupted phase; do not discard or rerun it.
                reviews = review_summary(record)
                if record.get("active_review_gate_ids"):
                    resumed_state = "reviewing"
            resumed_state = resumed_state or "running"
            if resumed_state not in {"running", "repairing", "reviewing"}:
                resumed_state = "running"
            if resumed_state in {"running", "repairing"}:
                ensure_executable_backlog()
            record["state"] = resumed_state
            record["execution_authorized"] = resumed_state in {"running", "repairing"}
            record["workspace_provenance"] = _workspace_provenance(
                record["workspace_root"]
            )
            event_type = "resumed"
        elif action in {"stop", "cancel"}:
            if state in TERMINAL_STATES:
                return deepcopy(record)
            record["state"] = "stopped"
            record["execution_authorized"] = False
            event_type = "stopped"
        elif action == "begin_review":
            if state not in {"running", "repairing", "ready", "paused"}:
                raise ManagedOperationError(f"Cannot begin review in state {state}")
            if state in {"ready", "paused"}:
                due_gates = phase_gate_summary(record).get(
                    "pending_gate_ids", []
                )
                if not due_gates:
                    raise ManagedOperationError(
                        "No completed phase gate is due for review"
                    )
            if str(actor or "").strip().lower() in {
                "orchestrator", "owner_orchestrator",
            }:
                pending_ids = [
                    str(item.get("id") or "")
                    for item in checklist
                    if item.get("status") not in {"passed", "waived"}
                ]
                due_phase_gate = bool(
                    phase_gate_summary(record).get(
                        "must_review_before_more_work"
                    )
                )
                if pending_ids and not due_phase_gate:
                    raise ManagedOperationError(
                        "Pending checklist work remains and no explicit phase "
                        "review gate is due; complete the next dependency-ready "
                        "item before beginning review: "
                        + ", ".join(pending_ids[:8])
                    )
            record["state"] = "reviewing"
            record["execution_authorized"] = False
            record["review_round"] = int(record.get("review_round", 0)) + 1
            gates = phase_gate_summary(record)
            record["active_review_gate_ids"] = list(gates["pending_gate_ids"])
            event_type = "review_started"
        elif action == "continue_work":
            if str(actor or "").strip().lower() not in {
                "orchestrator", "owner_orchestrator",
            }:
                raise ManagedOperationError(
                    "Only the owning orchestrator may continue after a phase review"
                )
            active_gate_ids, _reviews = _continue_passed_phase_review(
                record, actor=actor,
            )
            event_type = "phase_review_passed"
        elif action == "repair":
            if state != "reviewing":
                raise ManagedOperationError(f"Cannot begin repair in state {state}")
            block_reason = _review_repair_block_reason(record)
            if block_reason:
                raise ManagedOperationError(
                    "Cannot begin repair: " + block_reason
                )
            _begin_repair(record)
            event_type = "repair_started"
        elif action == "block":
            if state in TERMINAL_STATES:
                return deepcopy(record)
            if state == "paused" and str(actor or "").strip().lower() != "user":
                raise ManagedOperationError(
                    "A paused operation cannot be blocked by a stale orchestrator turn"
                )
            record["blocked_from_state"] = state
            record["state"] = "blocked"
            record["execution_authorized"] = False
            event_type = "blocked"
        else:
            raise ManagedOperationError(f"Unknown operation action: {action}")
        event = {"at": _now(), "type": event_type, "actor": str(actor)[:80]}
        if action == "begin_review":
            event["gate_ids"] = list(record.get("active_review_gate_ids", []))
        elif action == "continue_work":
            event["gate_ids"] = list(active_gate_ids)
            event["review_round"] = int(record.get("review_round", 0))
        elif action == "repair":
            event["item_ids"] = list(
                record.get("active_repair_item_ids") or []
            )
        if reason:
            event["reason"] = str(reason)[:2000]
        record["events"].append(event)
        supervisor = _supervisor(record)
        if action in {"start", "resume", "begin_review", "continue_work", "repair"}:
            if action == "resume":
                # An explicit operator resume begins a fresh consecutive-stall
                # audit after the operator has had a chance to repair routing,
                # capacity, or the task contract.  Preserve cumulative turn and
                # active-time budgets, but do not let the failure streak that
                # caused the previous block immediately block the recovered run.
                supervisor["no_progress_turns"] = 0
                supervisor["error_turns"] = 0
                supervisor["last_error"] = ""
                supervisor["next_turn_not_before"] = None
            if supervisor.get("enabled"):
                supervisor["wake_reason"] = event_type
                if supervisor.get("current_turn_id"):
                    supervisor["status"] = "running"
                else:
                    supervisor["status"] = "scheduled"
                    supervisor["next_turn_not_before"] = _now()
        elif action == "pause":
            _close_active_supervisor_turn(supervisor)
            supervisor["status"] = "paused" if supervisor.get("enabled") else "disabled"
            supervisor["current_turn_id"] = ""
            supervisor["controller_id"] = ""
        elif action in {"stop", "cancel", "block"}:
            _close_active_supervisor_turn(supervisor)
            supervisor["enabled"] = False
            supervisor["status"] = record["state"]
            supervisor["current_turn_id"] = ""
            supervisor["controller_id"] = ""
        record["supervisor"] = supervisor
        return _save(record)


def steer(operation_id: str, message: str, *, actor: str = "user") -> dict:
    text = str(message or "").strip()
    if not text:
        raise ManagedOperationError("Steering message is required")
    with _LOCK:
        record = _load(operation_id)
        if record["state"] in TERMINAL_STATES - {"blocked"}:
            raise ManagedOperationError("A terminal operation cannot be steered")
        seq = int(record.get("next_steering_sequence", 1))
        item = {"sequence": seq, "at": _now(), "actor": str(actor)[:80],
                "message": text[:12000], "delivered": False}
        record["next_steering_sequence"] = seq + 1
        record["steering"].append(item)
        record["steering"] = record["steering"][-200:]
        supervisor = _supervisor(record)
        if supervisor.get("enabled") and record.get("state") in SUPERVISOR_ACTIVE_STATES:
            supervisor["wake_reason"] = "operator_steering"
            if supervisor.get("status") != "running":
                supervisor["status"] = "scheduled"
                supervisor["next_turn_not_before"] = _now()
        record["supervisor"] = supervisor
        record["events"].append({"at": item["at"], "type": "steering_added", "actor": item["actor"], "sequence": seq})
        return _save(record)


def record_git_publication_manifest(
    operation_id: str,
    checklist_id: str,
    manifest: dict,
    *,
    actor: str = "native-runtime",
) -> dict:
    """Persist one server-observed exact publication snapshot.

    Models should not reproduce a large path/hash map in prose.  The scoped
    native workspace service computes it, and this function validates and
    stores that immutable evidence beside the operation contract.  Recording
    evidence does not pass a checklist item or authorize Git mutation.
    """
    item_id = str(checklist_id or "").strip()
    if not item_id or not isinstance(manifest, dict):
        raise ManagedOperationError(
            "A publication manifest requires a checklist id and object payload"
        )
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        if (
            record.get("state") not in EXECUTION_STATES
            or not record.get("execution_authorized")
        ):
            raise ManagedOperationError(
                "Publication manifests require an executing managed operation"
            )
        checklist = {
            str(item.get("id") or ""): item
            for item in record.get("contract", {}).get("checklist", [])
            if isinstance(item, dict)
        }
        item = checklist.get(item_id)
        if not item or item.get("status") in {"passed", "waived"}:
            raise ManagedOperationError(
                "Publication manifest checklist item is unavailable"
            )
        files = manifest.get("files")
        file_hashes = manifest.get("file_sha256")
        if (
            not isinstance(files, list) or not files
            or len(files) > MAX_GIT_PUBLISH_FILES
            or not isinstance(file_hashes, dict)
        ):
            raise ManagedOperationError(
                "Publication manifest requires 1-"
                f"{MAX_GIT_PUBLISH_FILES} exact files and hashes"
            )
        owned_paths = list(item.get("owned_paths") or [])
        normalized_files: list[str] = []
        normalized_hashes: dict[str, str] = {}
        for raw in files:
            path = _receipt_path(raw)
            raw_key = str(raw or "").strip()
            digest = str(
                file_hashes.get(raw_key) or file_hashes.get(path) or ""
            ).strip().lower()
            if (
                not path or path == "." or path in normalized_files
                or not any(
                    _path_within_owned_scope(path, scope)
                    for scope in owned_paths
                )
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
            ):
                raise ManagedOperationError(
                    f"Invalid publication manifest entry: {path or raw}"
                )
            normalized_files.append(path)
            normalized_hashes[path] = digest
        normalized_files.sort(key=str.casefold)
        if sum(len(path) + 1 for path in normalized_files) > MAX_GIT_PUBLISH_PATH_CHARS:
            raise ManagedOperationError(
                "Publication manifest path list exceeds the bounded size budget"
            )
        base_head = str(manifest.get("base_head") or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{40}", base_head):
            raise ManagedOperationError("Publication manifest base_head is invalid")
        omitted = []
        for raw in manifest.get("omitted_dirty_paths") or []:
            path = _receipt_path(raw)
            if path and path != "." and path not in omitted:
                omitted.append(path)
        try:
            total_bytes = int(manifest.get("total_bytes") or 0)
        except (TypeError, ValueError) as exc:
            raise ManagedOperationError(
                "Publication manifest total_bytes is invalid"
            ) from exc
        if total_bytes < 0 or total_bytes > 256 * 1024 * 1024:
            raise ManagedOperationError(
                "Publication manifest total_bytes exceeds its bounded budget"
            )
        canonical = {
            "checklist_id": item_id,
            "contract_hash": str(record.get("contract_hash") or ""),
            "base_head": base_head,
            "branch": str(manifest.get("branch") or "")[:200],
            "files": normalized_files,
            "file_sha256": normalized_hashes,
            "total_bytes": total_bytes,
            "omitted_dirty_paths": omitted[:MAX_GIT_PUBLISH_FILES],
        }
        digest = hashlib.sha256(_canonical(canonical).encode("utf-8")).hexdigest()
        saved = {
            **canonical,
            "manifest_id": f"git-manifest-{digest[:24]}",
            "manifest_sha256": digest,
            "file_count": len(normalized_files),
            "recorded_at": _now(),
            "actor": str(actor or "native-runtime")[:80],
        }
        manifests = [
            value for value in record.get("git_publication_manifests", [])
            if isinstance(value, dict)
            and str(value.get("checklist_id") or "") != item_id
        ]
        manifests.append(saved)
        record["git_publication_manifests"] = manifests[-8:]
        record["events"].append({
            "at": saved["recorded_at"],
            "type": "git_publication_manifest_recorded",
            "actor": saved["actor"],
            "checklist_id": item_id,
            "manifest_id": saved["manifest_id"],
            "manifest_sha256": digest,
            "file_count": len(normalized_files),
            "omitted_dirty_count": len(omitted),
        })
        _save(record)
        return deepcopy(saved)


def git_publication_manifest(
    operation_id: str, manifest_id: str = "",
) -> dict | None:
    """Return one exact current-contract publication manifest."""
    wanted = str(manifest_id or "").strip()
    with _LOCK:
        record = _load(operation_id)
        contract_hash = str(record.get("contract_hash") or "")
        for value in reversed(record.get("git_publication_manifests", [])):
            if not isinstance(value, dict):
                continue
            if str(value.get("contract_hash") or "") != contract_hash:
                continue
            if wanted and str(value.get("manifest_id") or "") != wanted:
                continue
            return deepcopy(value)
    return None


def record_git_publication_receipt(
    operation_id: str,
    result: dict,
    grant: dict,
    *,
    actor: str = "managed-git-publication",
) -> dict:
    """Durably bind a successful server-mediated Git action to its task.

    Git publication is executed by trusted server code rather than a helper,
    so it cannot naturally produce a helper receipt.  Record the same minimum
    provenance needed by checklist reconciliation without pretending that a
    model or shell worker performed the action.
    """
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise ManagedOperationError(
            "Only a successful Git publication result can be recorded"
        )
    action = str(result.get("action") or "").strip().lower()
    item_id = str(result.get("checklist_item_id") or "").strip()
    commit_sha = str(result.get("commit_sha") or "").strip().lower()
    if action not in {"commit", "push", "verify"}:
        raise ManagedOperationError("Git publication receipt action is invalid")
    if not item_id or not re.fullmatch(r"[0-9a-f]{40}", commit_sha):
        raise ManagedOperationError(
            "Git publication receipt requires a checklist item and commit SHA"
        )
    if not isinstance(grant, dict) or str(grant.get("capability") or "") != (
        "git_publish"
    ):
        raise ManagedOperationError("Git publication receipt requires its grant")
    constraints = grant.get("constraints")
    constraints = constraints if isinstance(constraints, dict) else {}
    expected_item = str(
        constraints.get(
            "commit_item_id" if action == "commit" else "push_item_id"
        ) or ""
    )
    if expected_item != item_id:
        raise ManagedOperationError(
            "Git publication receipt does not match the granted checklist item"
        )

    with _LOCK:
        record = _load(operation_id)
        if str(grant.get("contract_hash") or "") != str(
            record.get("contract_hash") or ""
        ):
            raise ManagedOperationError(
                "Git publication receipt grant predates the current contract"
            )
        checklist_ids = {
            str(value or "").strip()
            for value in grant.get("checklist_ids") or []
        }
        if item_id not in checklist_ids:
            raise ManagedOperationError(
                "Git publication receipt is outside the granted checklist scope"
            )
        checklist = {
            str(item.get("id") or ""): item
            for item in record.get("contract", {}).get("checklist", [])
            if isinstance(item, dict)
        }
        if item_id not in checklist:
            raise ManagedOperationError(
                "Git publication receipt checklist item is unavailable"
            )
        manifest_id = str(
            constraints.get("publication_manifest_id") or ""
        ).strip()
        manifest_sha256 = str(
            constraints.get("publication_manifest_sha256") or ""
        ).strip().lower()
        required_actions = (
            ["commit"] if item_id == str(
                constraints.get("commit_item_id") or ""
            ) else ["verify"]
        )
        canonical = {
            "action": action,
            "checklist_item_id": item_id,
            "contract_hash": str(record.get("contract_hash") or ""),
            "contract_version": int(record.get("contract_version") or 0),
            "grant_id": str(grant.get("grant_id") or ""),
            "publication_manifest_id": manifest_id,
            "publication_manifest_sha256": manifest_sha256,
            "commit_sha": commit_sha,
            "branch": str(result.get("branch") or constraints.get("branch") or ""),
            "remote": str(result.get("remote") or constraints.get("remote") or ""),
            "remote_ref": str(result.get("remote_ref") or ""),
            "required_actions": required_actions,
        }
        digest = hashlib.sha256(_canonical(canonical).encode("utf-8")).hexdigest()
        receipt = {
            **canonical,
            "receipt_id": f"git-publication-{digest[:24]}",
            "recorded_at": _now(),
            "actor": str(actor or "managed-git-publication")[:80],
        }
        receipts = [
            value for value in record.get("git_publication_receipts", [])
            if isinstance(value, dict) and not (
                str(value.get("action") or "") == action
                and str(value.get("checklist_item_id") or "") == item_id
                and str(value.get("commit_sha") or "") == commit_sha
                and str(value.get("contract_hash") or "")
                == canonical["contract_hash"]
            )
        ]
        receipts.append(receipt)
        record["git_publication_receipts"] = receipts[-50:]
        record["events"].append({
            "at": receipt["recorded_at"],
            "type": "git_publication_receipt_recorded",
            "actor": receipt["actor"],
            "action": action,
            "checklist_item_id": item_id,
            "commit_sha": commit_sha,
            "receipt_id": receipt["receipt_id"],
        })
        _save(record)
        return deepcopy(receipt)


def record_git_checkpoint_receipt(
    operation_id: str,
    result: dict,
    *,
    actor: str = "managed-git-checkpoint",
) -> dict:
    """Persist one server-observed, local-only initial-commit receipt."""
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise ManagedOperationError(
            "Only a successful local checkpoint can be recorded"
        )
    item_id = str(result.get("checklist_item_id") or "").strip()
    commit_sha = str(result.get("commit_sha") or "").strip().lower()
    if (
        str(result.get("action") or "") != "local_initial_commit"
        or not item_id
        or not re.fullmatch(r"[0-9a-f]{40}", commit_sha)
        or int(result.get("commit_count") or 0) != 1
        or int(result.get("remote_count", -1)) != 0
        or result.get("worktree_clean") is not True
    ):
        raise ManagedOperationError(
            "Local checkpoint receipt failed its required integrity fields"
        )
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        checklist = {
            str(item.get("id") or ""): item
            for item in (record.get("contract") or {}).get("checklist") or []
            if isinstance(item, dict)
        }
        item = checklist.get(item_id)
        owned = {
            str(value or "").replace("\\", "/").strip("/")
            for value in (item or {}).get("owned_paths") or []
            if str(value or "").strip()
        }
        if (
            not item or str(item.get("status") or "pending") not in {
                "pending", "blocked",
            }
            or owned != {".git"}
            or not bool(item.get("verification_gate"))
        ):
            raise ManagedOperationError(
                "Local checkpoint receipt is outside its pending .git contract"
            )
        canonical = {
            "action": "local_initial_commit",
            "checklist_item_id": item_id,
            "contract_hash": str(record.get("contract_hash") or ""),
            "contract_version": int(record.get("contract_version") or 0),
            "commit_sha": commit_sha,
            "branch": str(result.get("branch") or "")[:200],
            "commit_count": 1,
            "file_count": int(result.get("file_count") or 0),
            "total_bytes": int(result.get("total_bytes") or 0),
            "manifest_sha256": str(result.get("manifest_sha256") or ""),
            "staged_diff_sha256": str(
                result.get("staged_diff_sha256") or ""
            ),
            "cached_diff_check_exit_code": int(
                result.get("cached_diff_check_exit_code") or 0
            ),
            "worktree_clean": True,
            "remote_count": 0,
            "verification": deepcopy(result.get("verification") or []),
        }
        expected_checks = {
            "git diff --cached --check": "",
            "git rev-list --count HEAD": "1",
            "git status --porcelain": "",
            "git remote": "",
        }
        observed_checks = {
            str(value.get("command") or ""): value
            for value in canonical["verification"]
            if isinstance(value, dict)
        }
        if (
            canonical["file_count"] < 1
            or canonical["total_bytes"] < 0
            or not re.fullmatch(
                r"[0-9a-f]{64}", canonical["manifest_sha256"]
            )
            or not re.fullmatch(
                r"[0-9a-f]{64}", canonical["staged_diff_sha256"]
            )
            or set(observed_checks) != set(expected_checks)
            or any(
                str(observed_checks[command].get("status") or "").lower()
                != "passed"
                or int(observed_checks[command].get("exit_code", -1)) != 0
                or observed_checks[command].get("server_observed") is not True
                or str(observed_checks[command].get("output") or "") != output
                for command, output in expected_checks.items()
            )
        ):
            raise ManagedOperationError(
                "Local checkpoint receipt has invalid bounded evidence"
            )
        digest = hashlib.sha256(_canonical(canonical).encode("utf-8")).hexdigest()
        receipt = {
            **canonical,
            "receipt_id": f"git-checkpoint-{digest[:24]}",
            "recorded_at": _now(),
            "actor": str(actor or "managed-git-checkpoint")[:80],
        }
        receipts = [
            value for value in record.get("git_checkpoint_receipts", [])
            if isinstance(value, dict)
            and not (
                str(value.get("checklist_item_id") or "") == item_id
                and str(value.get("contract_hash") or "")
                == canonical["contract_hash"]
            )
        ]
        receipts.append(receipt)
        record["git_checkpoint_receipts"] = receipts[-20:]
        record["events"].append({
            "at": receipt["recorded_at"],
            "type": "git_checkpoint_receipt_recorded",
            "actor": receipt["actor"],
            "checklist_item_id": item_id,
            "commit_sha": commit_sha,
            "receipt_id": receipt["receipt_id"],
            "file_count": canonical["file_count"],
        })
        _save(record)
        return deepcopy(receipt)


def grant_operator_capability(
    operation_id: str,
    capability: str,
    checklist_ids,
    *,
    actor: str = "user",
    ttl_seconds: int = 7200,
    constraints: dict | None = None,
) -> dict:
    """Authorize one dangerous capability for an exact contract task scope.

    This is deliberately not exposed as an agent tool. The bridge's operator
    control API is the only production caller, preventing an orchestrator or
    worker from granting itself package-install authority.
    """
    if str(actor or "").strip().lower() != "user":
        raise ManagedOperationError(
            "Only the operator may grant managed-operation capabilities"
        )
    name = str(capability or "").strip().lower()
    if name not in OPERATOR_CAPABILITIES:
        raise ManagedOperationError(f"Unsupported operator capability: {name}")
    if not isinstance(checklist_ids, list):
        raise ManagedOperationError("checklist_ids must be a list")
    requested = []
    for value in checklist_ids:
        item_id = str(value or "").strip()
        if item_id and item_id not in requested:
            requested.append(item_id)
    if not requested or len(requested) > 20:
        raise ManagedOperationError(
            "An operator capability requires 1-20 checklist_ids"
        )
    try:
        ttl = int(ttl_seconds)
    except (TypeError, ValueError) as exc:
        raise ManagedOperationError("ttl_seconds must be an integer") from exc
    ttl = max(60, min(14_400, ttl))
    with _LOCK:
        record = _load(operation_id)
        if record.get("state") in TERMINAL_STATES - {"blocked"}:
            raise ManagedOperationError(
                "A finished managed operation cannot receive capabilities"
            )
        checklist = {
            str(item.get("id") or ""): item
            for item in record.get("contract", {}).get("checklist", [])
            if isinstance(item, dict) and str(item.get("id") or "")
        }
        unknown = [item_id for item_id in requested if item_id not in checklist]
        if unknown:
            raise ManagedOperationError(
                "Capability references unknown checklist items: "
                + ", ".join(unknown[:8])
            )
        finished = [
            item_id for item_id in requested
            if str(checklist[item_id].get("status") or "pending")
            in {"passed", "waived"}
        ]
        if finished:
            raise ManagedOperationError(
                "Capability cannot be granted to finished checklist items: "
                + ", ".join(finished[:8])
            )
        normalized_constraints: dict = {}
        if name == "git_publish":
            if not isinstance(constraints, dict):
                raise ManagedOperationError(
                    "git_publish requires an exact constraints object"
                )
            branch = str(constraints.get("branch") or "").strip()
            remote = str(constraints.get("remote") or "").strip()
            base_head = str(constraints.get("base_head") or "").strip().lower()
            subject = str(constraints.get("commit_subject") or "").strip()
            body = str(constraints.get("commit_body") or "").strip()
            review_gate_id = str(
                constraints.get("review_gate_id") or ""
            ).strip()
            commit_item_id = str(
                constraints.get("commit_item_id") or ""
            ).strip()
            push_item_id = str(
                constraints.get("push_item_id") or ""
            ).strip()
            files = constraints.get("files")
            file_hashes = constraints.get("file_sha256")
            publication_manifest_id = str(
                constraints.get("publication_manifest_id") or ""
            ).strip()
            remote_url = str(constraints.get("remote_url") or "").strip()
            publication_manifest = None
            if publication_manifest_id:
                publication_manifest = next((
                    value
                    for value in reversed(
                        record.get("git_publication_manifests", [])
                    )
                    if isinstance(value, dict)
                    and str(value.get("manifest_id") or "")
                    == publication_manifest_id
                    and str(value.get("contract_hash") or "")
                    == str(record.get("contract_hash") or "")
                ), None)
                if publication_manifest is None:
                    raise ManagedOperationError(
                        "git_publish publication_manifest_id is unavailable"
                    )
                if str(publication_manifest.get("checklist_id") or "") != (
                    review_gate_id
                ):
                    raise ManagedOperationError(
                        "git_publish manifest must belong to the review gate"
                    )
                manifest_files = list(publication_manifest.get("files") or [])
                raw_manifest_hashes = publication_manifest.get("file_sha256")
                if not isinstance(raw_manifest_hashes, dict):
                    raise ManagedOperationError(
                        "git_publish publication manifest hashes are invalid"
                    )
                manifest_hashes = dict(raw_manifest_hashes)
                if files not in (None, []) and list(files) != manifest_files:
                    raise ManagedOperationError(
                        "git_publish files do not match publication manifest"
                    )
                if file_hashes not in (None, {}):
                    if not isinstance(file_hashes, dict):
                        raise ManagedOperationError(
                            "git_publish file_sha256 must be an object"
                        )
                    if file_hashes != manifest_hashes:
                        raise ManagedOperationError(
                            "git_publish hashes do not match publication manifest"
                        )
                manifest_head = str(
                    publication_manifest.get("base_head") or ""
                ).lower()
                if base_head and base_head != manifest_head:
                    raise ManagedOperationError(
                        "git_publish base_head does not match publication manifest"
                    )
                base_head = manifest_head
                files = manifest_files
                file_hashes = manifest_hashes
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", branch):
                raise ManagedOperationError("git_publish branch is invalid")
            if (
                branch.startswith(('/', '-'))
                or branch.endswith(('/', '.'))
                or '..' in branch
                or '@{' in branch
                or '//' in branch
            ):
                raise ManagedOperationError("git_publish branch is unsafe")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", remote):
                raise ManagedOperationError("git_publish remote is invalid")
            if remote_url:
                remote_candidate = (
                    remote_url[:-4]
                    if remote_url.lower().endswith(".git")
                    else remote_url
                )
                remote_match = re.fullmatch(
                    r"https://github\.com/"
                    r"([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/"
                    r"([A-Za-z0-9._-]{1,100})",
                    remote_candidate,
                    flags=re.IGNORECASE,
                )
                if not remote_match:
                    raise ManagedOperationError(
                        "git_publish remote_url must be a credential-free "
                        "https://github.com/OWNER/REPO URL"
                    )
                remote_url = (
                    f"https://github.com/{remote_match.group(1)}/"
                    f"{remote_match.group(2)}.git"
                )
            if not re.fullmatch(r"[0-9a-f]{40}", base_head):
                raise ManagedOperationError(
                    "git_publish base_head must be a full commit SHA"
                )
            if not subject or len(subject) > 200 or '\n' in subject or '\r' in subject:
                raise ManagedOperationError("git_publish commit_subject is invalid")
            if len(body) > 4000 or '\x00' in body:
                raise ManagedOperationError("git_publish commit_body is invalid")
            if not review_gate_id or review_gate_id not in checklist:
                raise ManagedOperationError(
                    "git_publish review_gate_id must name a checklist item"
                )
            if (
                commit_item_id not in requested
                or push_item_id not in requested
                or commit_item_id == push_item_id
            ):
                raise ManagedOperationError(
                    "git_publish requires distinct commit_item_id and "
                    "push_item_id values covered by checklist_ids"
                )
            if review_gate_id not in {
                str(value) for value in record.get("reviewed_gate_ids", [])
            } or str(checklist[review_gate_id].get("status") or "") != "passed":
                raise ManagedOperationError(
                    "git_publish requires a passed independently reviewed gate"
                )
            if (
                not isinstance(files, list)
                or not files
                or len(files) > MAX_GIT_PUBLISH_FILES
            ):
                raise ManagedOperationError(
                    "git_publish files must contain 1-"
                    f"{MAX_GIT_PUBLISH_FILES} paths"
                )
            if sum(len(str(value or "")) + 1 for value in files) > (
                MAX_GIT_PUBLISH_PATH_CHARS
            ):
                raise ManagedOperationError(
                    "git_publish file paths exceed the bounded command-size budget"
                )
            allowed_paths = [
                str(path or "").replace('\\', '/').strip('/')
                for item_id in requested
                for path in (checklist[item_id].get("owned_paths") or [])
                if str(path or "").strip()
            ]
            normalized_files = []
            for value in files:
                path = str(value or "").replace('\\', '/').strip()
                if (
                    not path or path.startswith('/') or '\x00' in path
                    or any(part in {'', '.', '..'} for part in path.split('/'))
                    or path == '.git' or path.startswith('.git/')
                    or not any(
                        _path_within_owned_scope(path, owned_path)
                        for owned_path in allowed_paths
                    )
                ):
                    raise ManagedOperationError(
                        f"git_publish file is outside approved owned paths: {path}"
                    )
                if path not in normalized_files:
                    normalized_files.append(path)
            if len(normalized_files) != len(files):
                raise ManagedOperationError("git_publish files contain duplicates")
            if not isinstance(file_hashes, dict):
                raise ManagedOperationError(
                    "git_publish requires file_sha256 for every approved file"
                )
            normalized_hashes = {}
            for path in normalized_files:
                digest = str(file_hashes.get(path) or "").strip().lower()
                if not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise ManagedOperationError(
                        f"git_publish file_sha256 is missing or invalid for {path}"
                    )
                normalized_hashes[path] = digest
            if bool(constraints.get("force")):
                raise ManagedOperationError("git_publish never permits force push")
            if bool(constraints.get("open_pull_request")):
                raise ManagedOperationError(
                    "git_publish does not authorize pull-request creation"
                )
            normalized_constraints = {
                "branch": branch,
                "remote": remote,
                "base_head": base_head,
                "files": normalized_files,
                "file_sha256": normalized_hashes,
                "commit_subject": subject,
                "commit_body": body,
                "review_gate_id": review_gate_id,
                "commit_item_id": commit_item_id,
                "push_item_id": push_item_id,
                "force": False,
                "open_pull_request": False,
            }
            if remote_url:
                normalized_constraints["remote_url"] = remote_url
            if publication_manifest is not None:
                normalized_constraints["publication_manifest_id"] = (
                    publication_manifest_id
                )
                normalized_constraints["publication_manifest_sha256"] = str(
                    publication_manifest.get("manifest_sha256") or ""
                )
        elif constraints not in (None, {}):
            raise ManagedOperationError(
                f"{name} does not accept capability constraints"
            )
        now = datetime.now(timezone.utc)
        grant = {
            "grant_id": uuid.uuid4().hex,
            "capability": name,
            "checklist_ids": requested,
            "contract_hash": str(record.get("contract_hash") or ""),
            "granted_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=ttl)).isoformat(),
            "actor": "user",
            "constraints": normalized_constraints,
        }
        grants = [
            value for value in record.get("operator_capability_grants", [])
            if isinstance(value, dict)
            and not (
                str(value.get("capability") or "") == name
                and str(value.get("contract_hash") or "")
                == grant["contract_hash"]
                and set(value.get("checklist_ids") or []) == set(requested)
            )
        ]
        grants.append(grant)
        record["operator_capability_grants"] = grants[-50:]
        record["events"].append({
            "at": grant["granted_at"],
            "type": "operator_capability_granted",
            "actor": "user",
            "capability": name,
            "checklist_ids": requested,
            "grant_id": grant["grant_id"],
        })
        return _save(record)


def operator_capability_authorized(
    operation_id: str,
    capability: str,
    checklist_ids,
) -> bool:
    """Return whether a current operator grant covers every requested task."""
    name = str(capability or "").strip().lower()
    requested = {
        str(value or "").strip() for value in (checklist_ids or [])
        if str(value or "").strip()
    }
    if name not in OPERATOR_CAPABILITIES or not requested:
        return False
    return active_operator_capability_grant(
        operation_id, name, checklist_ids,
    ) is not None


def active_operator_capability_grant(
    operation_id: str,
    capability: str,
    checklist_ids,
) -> dict | None:
    """Return the active exact-scope grant, or ``None`` when unavailable."""
    name = str(capability or "").strip().lower()
    requested = {
        str(value or "").strip() for value in (checklist_ids or [])
        if str(value or "").strip()
    }
    if name not in OPERATOR_CAPABILITIES or not requested:
        return None
    with _LOCK:
        record = _load(operation_id)
        if record.get("state") not in EXECUTION_STATES:
            return None
        checklist = {
            str(item.get("id") or ""): item
            for item in record.get("contract", {}).get("checklist", [])
            if isinstance(item, dict) and str(item.get("id") or "")
        }
        if any(
            item_id not in checklist
            or str(checklist[item_id].get("status") or "pending")
            in {"passed", "waived"}
            for item_id in requested
        ):
            return None
        now = datetime.now(timezone.utc)
        contract_hash = str(record.get("contract_hash") or "")
        for grant in reversed(record.get("operator_capability_grants", [])):
            if not isinstance(grant, dict):
                continue
            if (
                str(grant.get("capability") or "") != name
                or str(grant.get("contract_hash") or "") != contract_hash
                or not requested.issubset({
                    str(value or "").strip()
                    for value in grant.get("checklist_ids") or []
                })
            ):
                continue
            expires_at = _parse_time(grant.get("expires_at"))
            if expires_at is not None and expires_at > now:
                return deepcopy(grant)
        return None


def pending_steering(operation_id: str, *, mark_delivered: bool = False) -> list[dict]:
    with _LOCK:
        record = _load(operation_id)
        if mark_delivered:
            _assert_request_supervisor_turn(record)
        pending = [deepcopy(item) for item in record.get("steering", []) if not item.get("delivered")]
        for item in pending:
            commands = _extract_required_verification_commands(
                item.get("message") or "",
            )
            if commands:
                # Derived, read-only metadata: make an operator-supplied exact
                # command directly usable without asking another helper to
                # rediscover the same literal from a manifest.  The existing
                # bounded-command validator remains the authority boundary.
                item["bounded_verification_commands"] = commands
        if pending and mark_delivered:
            sequences = {item["sequence"] for item in pending}
            for item in record["steering"]:
                if item.get("sequence") in sequences:
                    item["delivered"] = True
                    item["delivered_at"] = _now()
            _save(record)
        return pending


def carry_steering_forward(
    operation_id: str,
    sequences,
    *,
    actor: str = "runtime",
) -> dict:
    """Redeliver steering after a hard phase boundary.

    Reading operator steering is not the same as executing it.  A managed
    transition deliberately ends the current native turn, so steering read by
    that turn remains visible to one fresh phase that can dispatch the work.
    It is not requeued across later phase boundaries: durable checklist state
    and receipts own progress after that first handoff, while an operator can
    always send new steering.  The caller supplies the exact sequences it read;
    no prompt parsing or intent guessing is involved.
    """
    normalized = []
    for value in sequences or []:
        try:
            sequence = int(value)
        except (TypeError, ValueError):
            continue
        if sequence > 0 and sequence not in normalized:
            normalized.append(sequence)
        if len(normalized) >= 200:
            break
    if not normalized:
        return get(operation_id)
    wanted = set(normalized)
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        carried = []
        now = _now()
        for item in record.get("steering", []):
            if (
                isinstance(item, dict)
                and item.get("sequence") in wanted
                and item.get("delivered")
                and max(
                    0, int(item.get("carried_forward_count") or 0)
                ) < MAX_AUTOMATIC_STEERING_CARRIES
            ):
                item["delivered"] = False
                item.pop("delivered_at", None)
                item["carried_forward_at"] = now
                item["carried_forward_count"] = min(
                    100,
                    max(0, int(item.get("carried_forward_count") or 0)) + 1,
                )
                carried.append(int(item["sequence"]))
        if carried:
            record["events"].append({
                "at": now,
                "type": "steering_carried_forward",
                "actor": str(actor or "runtime")[:80],
                "sequences": carried,
            })
            return _save(record)
        return deepcopy(record)


def _normalize_review_tasks(raw_tasks, *, field_name: str,
                            id_prefix: str, require_contract: bool = False) -> list[dict]:
    raw_tasks = raw_tasks or []
    if not isinstance(raw_tasks, list) or len(raw_tasks) > 50:
        raise ManagedOperationError(
            f"{field_name} must be a list of at most 50 tasks"
        )
    normalized = []
    seen = set()
    for index, raw in enumerate(raw_tasks, 1):
        if isinstance(raw, str):
            raw = {"text": raw}
        if not isinstance(raw, dict):
            continue
        text = str(raw.get("text") or raw.get("summary") or "").strip()[:2000]
        if not text:
            raise ManagedOperationError(
                f"Every {field_name.rstrip('s')} requires text"
            )
        key = re.sub(r"\s+", " ", text).strip().lower()
        if key in seen:
            continue
        seen.add(key)
        priority = str(raw.get("priority") or "medium").strip().lower()
        if priority not in SUGGESTION_PRIORITIES:
            raise ManagedOperationError(
                f"Invalid {field_name.rstrip('s')} priority: {priority}"
            )
        work_shape = str(raw.get("work_shape") or "auto").strip().lower()
        if work_shape not in WORK_SHAPES:
            raise ManagedOperationError(
                f"Invalid {field_name.rstrip('s')} work_shape: {work_shape}"
            )
        acceptance_criteria = raw.get("acceptance_criteria") or []
        owned_paths = raw.get("owned_paths") or []
        dependencies = raw.get("dependencies") or []
        watch_paths = raw.get("watch_paths")
        required_artifact_kinds = raw.get("required_artifact_kinds") or []
        required_tools = raw.get("required_tools") or []
        verification_gate = raw.get("verification_gate", False)
        if not isinstance(verification_gate, bool):
            raise ManagedOperationError(
                f"{field_name} verification_gate must be a boolean"
            )
        if watch_paths is None:
            watch_paths = owned_paths if verification_gate else []
        if not all(isinstance(value, list) for value in (
            acceptance_criteria, owned_paths, dependencies, watch_paths,
            required_artifact_kinds, required_tools,
        )):
            raise ManagedOperationError(
                f"{field_name} acceptance_criteria, owned_paths, dependencies, "
                "watch_paths, required_artifact_kinds, and required_tools "
                "must be lists"
            )
        normalized_artifact_kinds = [
            str(item).strip().lower()
            for item in required_artifact_kinds if str(item).strip()
        ]
        unsupported_artifact_kinds = sorted(
            set(normalized_artifact_kinds) - REQUIRED_ARTIFACT_KINDS
        )
        if unsupported_artifact_kinds:
            raise ManagedOperationError(
                "Unsupported required artifact kind: "
                + ", ".join(unsupported_artifact_kinds)
            )
        task = {
            "id": str(
                raw.get("id") or f"{id_prefix}-{index}"
            ).strip()[:80],
            "text": text,
            "priority": priority,
            "work_shape": work_shape,
            "rationale": str(raw.get("rationale") or "").strip()[:4000],
            "acceptance_criteria": [
                str(item).strip()[:1000]
                for item in acceptance_criteria if str(item).strip()
            ][:20],
            "owned_paths": [
                str(item).strip()[:1000]
                for item in owned_paths if str(item).strip()
            ][:20],
            "dependencies": [
                str(item).strip()[:80]
                for item in dependencies if str(item).strip()
            ][:20],
            "wave": str(raw.get("wave") or "").strip()[:80],
            "verification_gate": verification_gate,
            "required_artifact_kinds": list(dict.fromkeys(
                normalized_artifact_kinds
            ))[:8],
            "required_tools": [
                str(item).strip()[:128]
                for item in required_tools if str(item).strip()
            ][:16],
            "watch_paths": [
                str(item).strip()[:1000]
                for item in watch_paths if str(item).strip()
            ][:64],
        }
        if require_contract:
            missing = [
                name for name in ("rationale", "acceptance_criteria", "owned_paths")
                if not task.get(name)
            ]
            if missing:
                raise ManagedOperationError(
                    f"{field_name.rstrip('s')} requires " + ", ".join(missing)
                )
        normalized.append(task)
    return normalized


def _merge_advisory_backlog(record: dict, report: dict) -> None:
    """Preserve non-blocking creative ideas without expanding active scope."""
    if not record.get("review_policy", {}).get(
        "preserve_creative_suggestions", True
    ):
        return
    backlog = [
        item for item in record.get("advisory_backlog") or []
        if isinstance(item, dict)
    ]
    by_key = {
        re.sub(r"\s+", " ", str((item.get("task") or {}).get("text") or ""))
        .strip().lower(): item
        for item in backlog
        if str((item.get("task") or {}).get("text") or "").strip()
    }
    now = _now()
    for task in report.get("creative_suggestions") or []:
        key = re.sub(r"\s+", " ", str(task.get("text") or "")).strip().lower()
        if not key:
            continue
        source = {
            "report_id": str(report.get("report_id") or "")[:80],
            "review_round": int(report.get("review_round") or 0),
            "reviewer": str(report.get("reviewer") or "")[:160],
            "perspective": str(report.get("perspective") or "")[:160],
        }
        existing = by_key.get(key)
        if existing is not None:
            sources = existing.setdefault("sources", [])
            if source not in sources:
                sources.append(source)
                del sources[:-12]
            existing["updated_at"] = now
            continue
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
        entry = {
            "advisory_id": f"idea-{digest}",
            "status": "proposed",
            "task": deepcopy(task),
            "sources": [source],
            "created_at": now,
            "updated_at": now,
            "promoted_at": "",
            "promoted_checklist_id": "",
        }
        backlog.append(entry)
        by_key[key] = entry
    record["advisory_backlog"] = backlog[-200:]


def prior_blocking_review_findings(record_or_id) -> list[dict]:
    """Return the previous committee's blocking findings for active repairs.

    Repair re-review must answer the defect that opened the repair, not merely
    re-run the repaired checklist's general acceptance matrix.  Keep this
    projection small, deterministic, and tied to durable checklist ids so the
    reviewer contract can fail closed without interpreting model prose.
    """
    record = get(record_or_id) if isinstance(record_or_id, str) else deepcopy(
        record_or_id
    )
    active_repairs = {
        str(value)
        for value in record.get("active_repair_item_ids") or []
        if str(value)
    }
    current_round = int(record.get("review_round", 0) or 0)
    if not active_repairs or current_round <= 1:
        return []
    checklist_by_id = {
        str(item.get("id") or ""): item
        for item in (record.get("contract") or {}).get("checklist") or []
        if isinstance(item, dict) and str(item.get("id") or "")
    }
    relevant_ids = set(active_repairs)
    pending_dependencies = list(active_repairs)
    while pending_dependencies:
        item_id = pending_dependencies.pop()
        item = checklist_by_id.get(item_id) or {}
        for dependency in item.get("dependencies") or []:
            dependency_id = str(dependency or "").strip()
            if dependency_id and dependency_id not in relevant_ids:
                relevant_ids.add(dependency_id)
                pending_dependencies.append(dependency_id)
    relevant_ids.update(
        str(value)
        for value in record.get("active_review_gate_ids") or []
        if str(value)
    )
    previous_reports = [
        value
        for value in record.get("reports") or []
        if isinstance(value, dict)
        and int(value.get("review_round", 0) or 0) < current_round
    ]
    if not previous_reports:
        return []
    previous_round = max(
        int(value.get("review_round", 0) or 0)
        for value in previous_reports
    )
    findings: list[dict] = []
    for report in previous_reports:
        if int(report.get("review_round", 0) or 0) != previous_round:
            continue
        report_id = str(report.get("report_id") or "")[:80]
        for finding_index, raw in enumerate(report.get("findings") or []):
            if not isinstance(raw, dict):
                continue
            category = str(raw.get("category") or "").strip().lower()
            checklist_id = str(raw.get("checklist_id") or "").strip()[:80]
            if category not in {"required", "regression"}:
                continue
            if checklist_id and checklist_id not in relevant_ids:
                continue
            findings.append({
                "finding_key": (
                    f"round-{previous_round}:{report_id}:{finding_index}"
                )[:200],
                "prior_review_round": previous_round,
                "report_id": report_id,
                "finding_index": finding_index,
                "category": category,
                "checklist_id": checklist_id,
                "summary": str(raw.get("summary") or "")[:2000],
                "evidence": str(raw.get("evidence") or "")[:4000],
            })
            if len(findings) >= 20:
                return findings
    return findings


def submit_review(operation_id: str, report: dict, *, actor: str = "reviewer",
                  reviewer_identity: str = "",
                  perspective_identity: str = "") -> dict:
    if not isinstance(report, dict):
        raise ManagedOperationError("review report must be an object")
    verdict = str(report.get("verdict") or "").lower()
    if verdict not in REVIEW_VERDICTS:
        raise ManagedOperationError("review verdict must be pass, revise, or blocked")
    findings = []
    for raw in report.get("findings") or []:
        if isinstance(raw, str):
            raw = {"summary": raw}
        if not isinstance(raw, dict):
            continue
        category = str(raw.get("category") or "recommended").lower()
        if category not in REVIEW_CATEGORIES:
            raise ManagedOperationError(f"Invalid review finding category: {category}")
        findings.append({
            "category": category,
            "summary": str(raw.get("summary") or "").strip()[:4000],
            "evidence": str(raw.get("evidence") or "")[:8000],
            "checklist_id": str(raw.get("checklist_id") or "")[:80],
        })
    if verdict == "pass" and any(
        finding["category"] in {"required", "regression"}
        for finding in findings
    ):
        raise ManagedOperationError(
            "A pass review cannot include required or regression findings; "
            "use revise/blocked or reclassify advisory notes"
        )
    suggested_tasks = _normalize_review_tasks(
        report.get("suggested_tasks"),
        field_name="suggested_tasks", id_prefix="review-task",
        # Preserve the precise exhausted-backlog contradiction below before
        # applying the stricter concrete-task contract to expandable work.
        require_contract=(str(report.get("backlog_status") or "").strip().lower() != "exhausted"),
    )
    creative_suggestions = _normalize_review_tasks(
        report.get("creative_suggestions"),
        field_name="creative_suggestions", id_prefix="creative-task",
    )
    reported_backlog_status = str(
        report.get("backlog_status") or ""
    ).strip().lower()
    backlog_status = reported_backlog_status
    if not backlog_status:
        backlog_status = "exhausted" if verdict == "pass" and not suggested_tasks else "expand"
    if backlog_status not in BACKLOG_STATUSES:
        raise ManagedOperationError("backlog_status must be exhausted or expand")
    if backlog_status == "exhausted" and suggested_tasks:
        raise ManagedOperationError("An exhausted backlog cannot include suggested_tasks")
    normalized_backlog_status = ""
    if backlog_status == "expand" and not suggested_tasks:
        # `expand` means the reviewer has identified concrete additional work.
        # A no-task expansion is contradictory and previously made a unanimous
        # pass impossible. Treat the absence of tasks as authoritative while
        # retaining the model's reported value for diagnostics.
        backlog_status = "exhausted"
        normalized_backlog_status = "expand_without_suggested_tasks"
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        if record["state"] != "reviewing":
            raise ManagedOperationError("Reviews are accepted only during the review state")
        known_checklist_ids = {
            str(item.get("id") or "")
            for item in record.get("contract", {}).get("checklist", [])
            if isinstance(item, dict) and str(item.get("id") or "")
        }
        unknown_finding_ids = sorted({
            str(finding.get("checklist_id") or "")
            for finding in findings
            if str(finding.get("checklist_id") or "")
            and str(finding.get("checklist_id") or "")
            not in known_checklist_ids
        })
        if unknown_finding_ids:
            raise ManagedOperationError(
                "Review findings reference unknown checklist items: "
                + ", ".join(unknown_finding_ids[:8])
                + ". Use an existing durable checklist id or leave "
                "checklist_id blank for a whole-contract finding."
            )
        checklist_by_id = {
            str(item.get("id") or ""): item
            for item in record.get("contract", {}).get("checklist", [])
            if isinstance(item, dict) and str(item.get("id") or "")
        }
        prior_findings = prior_blocking_review_findings(record)
        expected_prior_findings = {
            str(value.get("finding_key") or ""): value
            for value in prior_findings
            if str(value.get("finding_key") or "")
        }
        prior_finding_assessments_by_key: dict[str, dict] = {}
        raw_prior_assessments = report.get("prior_finding_assessments")
        if not isinstance(raw_prior_assessments, list):
            raw_prior_assessments = []
        for raw in raw_prior_assessments[:40]:
            if not isinstance(raw, dict):
                continue
            finding_key = str(raw.get("finding_key") or "").strip()[:200]
            status = str(raw.get("status") or "").strip().lower()
            if (
                finding_key not in expected_prior_findings
                or status not in {"fixed", "not_fixed", "unknown"}
            ):
                continue
            prior_finding_assessments_by_key[finding_key] = {
                "finding_key": finding_key,
                "status": status,
                "evidence": str(raw.get("evidence") or "")[:2000],
            }
        prior_finding_assessments = [
            prior_finding_assessments_by_key[key]
            for key in expected_prior_findings
            if key in prior_finding_assessments_by_key
        ]
        unresolved_prior_findings = []
        for finding_key, prior_finding in expected_prior_findings.items():
            assessment = prior_finding_assessments_by_key.get(finding_key)
            if (
                assessment
                and assessment["status"] == "fixed"
                and assessment["evidence"].strip()
            ):
                continue
            unresolved_prior_findings.append((prior_finding, assessment))
        if unresolved_prior_findings:
            for prior_finding, assessment in unresolved_prior_findings[:20]:
                status = assessment["status"] if assessment else "omitted"
                evidence = assessment["evidence"] if assessment else ""
                findings.append({
                    "category": "required",
                    "summary": (
                        "Prior blocking finding was not verified fixed: "
                        + str(prior_finding.get("summary") or "")[:1900]
                    ),
                    "evidence": (
                        f"Prior review round {prior_finding['prior_review_round']} "
                        f"finding {prior_finding['finding_key']} is {status}."
                        + (f" Current evidence: {evidence}" if evidence else "")
                        + (
                            " Prior evidence: "
                            + str(prior_finding.get("evidence") or "")[:4000]
                        )
                    )[:8000],
                    "checklist_id": str(
                        prior_finding.get("checklist_id") or ""
                    )[:80],
                })
            if verdict == "pass":
                report = dict(report)
                report["reported_verdict"] = "pass"
                report["verdict_normalization"] = (
                    "incomplete_prior_finding_assessments"
                    if any(
                        assessment is None
                        or (
                            assessment["status"] == "fixed"
                            and not assessment["evidence"].strip()
                        )
                        for _prior, assessment in unresolved_prior_findings
                    )
                    else "unresolved_prior_findings"
                )
                verdict = "revise"

        criterion_assessments_by_key: dict[tuple[str, int], dict] = {}
        raw_criterion_assessments = report.get("criterion_assessments")
        if not isinstance(raw_criterion_assessments, list):
            raw_criterion_assessments = []
        for raw in raw_criterion_assessments[:600]:
            if not isinstance(raw, dict):
                continue
            checklist_id = str(raw.get("checklist_id") or "").strip()
            criterion_index = raw.get("criterion_index")
            if isinstance(criterion_index, bool):
                continue
            try:
                criterion_index = int(criterion_index)
            except (TypeError, ValueError):
                continue
            criteria = list(
                (checklist_by_id.get(checklist_id) or {}).get(
                    "acceptance_criteria"
                )
                or []
            )
            status = str(raw.get("status") or "").strip().lower()
            if (
                criterion_index < 0
                or criterion_index >= len(criteria)
                or status not in {"satisfied", "unmet", "unknown"}
            ):
                continue
            evidence = raw.get("evidence")
            if evidence is None:
                evidence = raw.get("concrete_evidence")
            criterion_assessments_by_key[(checklist_id, criterion_index)] = {
                "checklist_id": checklist_id,
                "criterion_index": criterion_index,
                "criterion": str(criteria[criterion_index])[:700],
                "status": status,
                "evidence": str(evidence or "")[:2000],
            }
        criterion_assessments = [
            criterion_assessments_by_key[key]
            for key in sorted(criterion_assessments_by_key)
        ][:300]
        boundary_assessments_by_domain: dict[str, dict] = {}
        raw_boundary_assessments = report.get("boundary_assessments")
        if not isinstance(raw_boundary_assessments, list):
            raw_boundary_assessments = []
        for raw in raw_boundary_assessments[:60]:
            if not isinstance(raw, dict):
                continue
            domain = str(raw.get("domain") or "").strip().lower()
            status = str(raw.get("status") or "").strip().lower()
            if (
                domain not in REVIEW_BOUNDARY_DOMAINS
                or status not in REVIEW_BOUNDARY_STATUSES
            ):
                continue
            evidence = raw.get("evidence")
            if evidence is None:
                evidence = raw.get("rationale")
            boundary_assessments_by_domain[domain] = {
                "domain": domain,
                "status": status,
                "evidence": str(evidence or "")[:2000],
            }
        boundary_assessments = [
            boundary_assessments_by_domain[domain]
            for domain in REVIEW_BOUNDARY_DOMAINS
            if domain in boundary_assessments_by_domain
        ]
        reviewer_name = str(
            reviewer_identity or report.get("reviewer") or actor
        )[:160]
        reviewer_key = reviewer_name.strip().lower()
        if reviewer_key in {"orchestrator", "owner_orchestrator"}:
            round_no = int(record.get("review_round", 0))
            contract_version = int(record.get("contract_version", 0))
            already_synthesized = any(
                int(existing.get("review_round", -1)) == round_no
                and int(existing.get("contract_version", -1))
                == contract_version
                and str(existing.get("reviewer") or "").strip().lower()
                in {"orchestrator", "owner_orchestrator"}
                for existing in record.get("reports", [])
                if isinstance(existing, dict)
            )
            if already_synthesized:
                raise ManagedOperationError(
                    "The orchestrator already synthesized this review round; "
                    "do not submit another review. Use the durable review "
                    "summary to approve completion, atomically enter repair, "
                    "or block with concrete evidence."
                )
        normalized = {
            "report_id": uuid.uuid4().hex,
            "review_round": int(record.get("review_round", 0)),
            "contract_version": int(record.get("contract_version", 0)),
            "contract_hash": record.get("contract_hash", ""),
            "reviewer": reviewer_name,
            "perspective": str(
                perspective_identity or report.get("perspective") or "completion"
            )[:160],
            "identity_source": "server" if reviewer_identity else "reported",
            "reviewer_model": str(report.get("reviewer_model") or "")[:512],
            "reviewer_endpoint": int(report.get("reviewer_endpoint") or 0),
            "vision_evidence_attached": bool(
                str(actor or "").strip().lower() == "native-runtime"
                and report.get("vision_evidence_attached")
                and report.get("reviewed_image_artifacts")
            ),
            "reviewed_image_artifacts": (
                [
                    {
                        "path": str(value.get("path") or "")[:1000],
                        "sha256": str(value.get("sha256") or "")[:128],
                        "byte_size": max(0, int(value.get("byte_size") or 0)),
                        "image_width": max(0, int(value.get("image_width") or 0)),
                        "image_height": max(0, int(value.get("image_height") or 0)),
                        "viewport_width": max(0, int(value.get("viewport_width") or 0)),
                        "viewport_height": max(0, int(value.get("viewport_height") or 0)),
                        "checklist_ids": [
                            str(item_id)[:80]
                            for item_id in value.get("checklist_ids") or []
                            if str(item_id)
                        ][:20],
                    }
                    for value in report.get("reviewed_image_artifacts") or []
                    if isinstance(value, dict)
                ][:4]
                if str(actor or "").strip().lower() == "native-runtime"
                else []
            ),
            "required_tools": [
                _canonical_tq_tool_name(value)[:128]
                for value in report.get("required_tools") or []
                if _canonical_tq_tool_name(value)
            ][:16],
            "tools_used": sorted({
                _canonical_tq_tool_name(value)[:128]
                for value in report.get("tools_used") or []
                if _canonical_tq_tool_name(value)
            })[:64],
            "reported_reviewer": str(report.get("reported_reviewer") or "")[:160],
            "verdict": verdict,
            "reported_verdict": str(report.get("reported_verdict") or "")[:32],
            "verdict_normalization": str(
                report.get("verdict_normalization") or ""
            )[:160],
            "summary": str(report.get("summary") or "")[:8000],
            "findings": findings,
            "backlog_status": backlog_status,
            "reported_backlog_status": reported_backlog_status,
            "backlog_status_normalization": normalized_backlog_status,
            "suggested_tasks": suggested_tasks,
            "creative_suggestions": creative_suggestions,
            # A repair re-review must explicitly close every blocking finding
            # from the committee round that opened the repair.  Persist those
            # typed rows so later audits can distinguish a true repair from a
            # generic re-run that happened to pass.
            "prior_finding_assessments": prior_finding_assessments,
            # Keep the already-required typed matrix with the durable report.
            # Without it, a later audit can see only the aggregate verdict and
            # cannot determine which acceptance evidence the reviewer used.
            "criterion_assessments": criterion_assessments,
            # A fixed, small boundary matrix prevents a perfectly verified but
            # under-scoped checklist from being mistaken for product
            # completeness. One inspecting reviewer must cover every domain;
            # other committee seats may remain compact receipt reviewers.
            "boundary_assessments": boundary_assessments,
            "at": _now(),
        }
        _merge_advisory_backlog(record, normalized)
        record["reports"].append(normalized)
        record["reports"] = record["reports"][-200:]
        record["events"].append({"at": normalized["at"], "type": "review_submitted", "actor": normalized["reviewer"], "verdict": verdict})
        return _save(record)


def review_summary(record_or_id) -> dict:
    record = get(record_or_id) if isinstance(record_or_id, str) else deepcopy(record_or_id)
    round_no = int(record.get("review_round", 0))
    version = int(record.get("contract_version", 0))
    known_checklist_ids = {
        str(item.get("id") or "")
        for item in record.get("contract", {}).get("checklist", [])
        if isinstance(item, dict) and str(item.get("id") or "")
    }
    reports = [
        r for r in record.get("reports", [])
        if int(r.get("review_round", -1)) == round_no
        and int(r.get("contract_version", -1)) == version
        and str(r.get("reviewer") or "").strip().lower()
        not in {"orchestrator", "owner_orchestrator"}
        and not any(
            str(finding.get("checklist_id") or "")
            and str(finding.get("checklist_id") or "")
            not in known_checklist_ids
            for finding in r.get("findings") or []
            if isinstance(finding, dict)
        )
    ]
    # Count independent identities/perspectives, not repeated submissions from
    # one reviewer.  The latest report for a key supersedes its earlier draft.
    unique_reports = {}
    for report in reports:
        key = (
            str(report.get("reviewer") or "").strip().lower(),
            str(report.get("perspective") or "").strip().lower(),
        )
        unique_reports[key] = report
    submitted_reports = list(unique_reports.values())
    # A reviewer response that omitted required typed criterion rows is
    # durable diagnostic evidence, but it is not a valid committee seat. If
    # it counted toward the seat floor, review-state delegation would forbid a
    # replacement and strand an otherwise proven operation. Explicit
    # unknown/unmet assessments remain qualified substantive revise reports.
    structurally_invalid_reports = [
        report for report in submitted_reports
        if str(report.get("verdict_normalization") or "") in {
            "incomplete_criterion_assessments",
            "incomplete_prior_finding_assessments",
        }
    ]
    reports = [
        report for report in submitted_reports
        if report not in structurally_invalid_reports
    ]
    blocking = []
    advisory = []
    suggested_tasks = []
    creative_suggestions = []
    suggestion_keys = set()
    creative_keys = set()
    for report in reports:
        for finding in report.get("findings", []):
            (blocking if finding.get("category") in {"required", "regression"} else advisory).append(finding)
        for task in report.get("suggested_tasks", []):
            key = re.sub(r"\s+", " ", str(task.get("text") or "")).strip().lower()
            if key and key not in suggestion_keys:
                suggestion_keys.add(key)
                suggested_tasks.append(task)
        for task in report.get("creative_suggestions", []):
            key = re.sub(r"\s+", " ", str(task.get("text") or "")).strip().lower()
            if key and key not in creative_keys:
                creative_keys.add(key)
                creative_suggestions.append(task)
    minimum_reviewers = max(
        1, int(record.get("review_policy", {}).get("minimum_reviewers", 2))
    )
    minimum_distinct_models = max(
        1, int(record.get("review_policy", {}).get("minimum_distinct_models", 1))
    )
    distinct_models = {
        str(report.get("reviewer_model") or "").strip().lower()
        for report in reports
        if str(report.get("reviewer_model") or "").strip()
    }
    model_diversity_satisfied = (
        (minimum_distinct_models <= 1 and bool(reports))
        or len(distinct_models) >= minimum_distinct_models
    )
    active_review_gate_ids = {
        str(value) for value in record.get("active_review_gate_ids") or []
        if str(value)
    }
    visual_evidence_review_required = any(
        isinstance(item, dict)
        and str(item.get("id") or "") in active_review_gate_ids
        and "image" in {
            str(value).strip().lower()
            for value in item.get("required_artifact_kinds") or []
        }
        for item in record.get("contract", {}).get("checklist", [])
    )
    visual_evidence_reviewers = [
        report for report in reports
        if report.get("vision_evidence_attached")
        and report.get("reviewed_image_artifacts")
    ]
    visual_evidence_review_satisfied = (
        not visual_evidence_review_required or bool(visual_evidence_reviewers)
    )
    normalized_backlog_reports = sum(
        1 for report in reports
        if report.get("backlog_status_normalization")
        == "expand_without_suggested_tasks"
        or (
            report.get("backlog_status") == "expand"
            and not report.get("suggested_tasks")
        )
    )
    backlog_exhausted = (
        len(reports) >= minimum_reviewers
        and all(
            report.get("backlog_status", "exhausted") == "exhausted"
            or (
                report.get("backlog_status") == "expand"
                and not report.get("suggested_tasks")
            )
            for report in reports
        )
        and not suggested_tasks
    )
    require_backlog_exhausted = bool(
        record.get("review_policy", {}).get("require_backlog_exhausted", True)
    )
    checklist = record.get("contract", {}).get("checklist", [])
    checklist_by_id = {
        str(item.get("id") or ""): item
        for item in checklist
        if isinstance(item, dict) and str(item.get("id") or "")
    }
    existing_owner_repair_ids = set()
    for finding in blocking:
        finding_item = checklist_by_id.get(
            str(finding.get("checklist_id") or "")
        )
        if not isinstance(finding_item, dict):
            continue
        finding_item_id = str(finding_item.get("id") or "")
        if (
            finding_item.get("owned_paths")
            and str(finding_item.get("status") or "") != "waived"
        ):
            existing_owner_repair_ids.add(finding_item_id)
            continue

        # Review findings often bind to the verification gate that exposed a
        # defect.  A read-only gate cannot repair it: route the finding back
        # to the already-passed writer whose owned scope overlaps the gate and
        # the reviewer's concrete suggested repair scope.  Prefer that narrow
        # suggested scope over a potentially broad gate watch root.
        gate_paths = [
            str(path).strip()
            for path in finding_item.get("watch_paths") or []
            if str(path).strip()
        ]
        suggested_paths = [
            str(path).strip()
            for task in suggested_tasks
            if isinstance(task, dict)
            for path in task.get("owned_paths") or []
            if str(path).strip()
            and (
                not gate_paths
                or any(
                    _receipt_paths_overlap(str(path), gate_path)
                    for gate_path in gate_paths
                )
            )
        ]
        repair_paths = suggested_paths or gate_paths
        for candidate in checklist:
            if not isinstance(candidate, dict):
                continue
            if str(candidate.get("status") or "") != "passed":
                continue
            candidate_id = str(candidate.get("id") or "")
            candidate_paths = [
                str(path).strip()
                for path in candidate.get("owned_paths") or []
                if str(path).strip()
            ]
            if candidate_id and any(
                _receipt_paths_overlap(owner_path, repair_path)
                for owner_path in candidate_paths
                for repair_path in repair_paths
            ):
                existing_owner_repair_ids.add(candidate_id)
    existing_owner_repair_item_ids = sorted(existing_owner_repair_ids)
    maximum_repair_rounds = max(
        0, int(record.get("review_policy", {}).get("maximum_repair_rounds", 2))
    )
    repair_round = int(record.get("repair_round", 0))
    boundary_assessments_required = bool(
        record.get("review_policy", {}).get(
            "require_boundary_assessments", False,
        )
        and _workspace_change_policy(record) == "bounded_writes"
    )
    boundary_inspection_reports = []
    boundary_report_gaps = []
    for report in reports:
        tools_used = {
            _canonical_tq_tool_name(value)
            for value in report.get("tools_used") or []
            if _canonical_tq_tool_name(value)
        }
        used_workspace_inspection = bool(
            tools_used & REVIEW_WORKSPACE_INSPECTION_TOOLS
        )
        assessments = {
            str(value.get("domain") or ""): value
            for value in report.get("boundary_assessments") or []
            if isinstance(value, dict)
        }
        missing_domains = [
            domain for domain in REVIEW_BOUNDARY_DOMAINS
            if domain not in assessments
            or str(assessments[domain].get("status") or "") == "unknown"
            or not str(assessments[domain].get("evidence") or "").strip()
        ]
        if used_workspace_inspection and not missing_domains:
            boundary_inspection_reports.append(report)
        elif used_workspace_inspection:
            boundary_report_gaps.append(missing_domains)
    if boundary_report_gaps:
        boundary_missing_domains = min(
            boundary_report_gaps, key=lambda values: (len(values), values),
        )
    else:
        boundary_missing_domains = list(REVIEW_BOUNDARY_DOMAINS)
    boundary_assessments_satisfied = (
        not boundary_assessments_required or bool(boundary_inspection_reports)
    )
    return {
        "review_round": round_no,
        "report_count": len(reports),
        "submitted_report_count": len(submitted_reports),
        "structurally_invalid_report_count": len(
            structurally_invalid_reports
        ),
        "verdicts": {name: sum(1 for r in reports if r.get("verdict") == name) for name in sorted(REVIEW_VERDICTS)},
        "blocking_findings": blocking,
        "advisory_findings": advisory,
        "suggested_tasks": suggested_tasks,
        # A finding already bound to a durable checklist owner is a reopen,
        # not new work.  Expose that distinction directly so supervisors do
        # not waste turns trying to append an overlapping reviewer suggestion.
        "existing_owner_repair_item_ids": existing_owner_repair_item_ids,
        "repair_round": repair_round,
        "maximum_repair_rounds": maximum_repair_rounds,
        "repair_budget_exhausted": (
            bool(blocking) and repair_round >= maximum_repair_rounds
        ),
        "creative_suggestions": creative_suggestions,
        "advisory_backlog": [
            {
                "advisory_id": str(item.get("advisory_id") or ""),
                "status": str(item.get("status") or ""),
                "text": str(_mapping(item.get("task")).get("text") or "")[:500],
                "priority": str(
                    _mapping(item.get("task")).get("priority") or ""
                ),
            }
            for item in record.get("advisory_backlog") or []
            if isinstance(item, dict) and item.get("status") == "proposed"
        ][:20],
        "advisory_backlog_count": sum(
            1 for item in record.get("advisory_backlog") or []
            if isinstance(item, dict) and item.get("status") == "proposed"
        ),
        "creative_task_budget": int(
            record.get("review_policy", {}).get("creative_task_budget", 0)
        ),
        "creative_promoted_count": int(
            record.get("creative_promoted_count", 0)
        ),
        "backlog_exhausted": backlog_exhausted,
        "normalized_backlog_report_count": normalized_backlog_reports,
        "minimum_reviewers": minimum_reviewers,
        "reviewer_models": sorted(distinct_models),
        "distinct_model_count": len(distinct_models),
        "minimum_distinct_models": minimum_distinct_models,
        "visual_evidence_review_required": visual_evidence_review_required,
        "visual_evidence_review_satisfied": visual_evidence_review_satisfied,
        "visual_evidence_reviewer_count": len(visual_evidence_reviewers),
        "boundary_assessments_required": boundary_assessments_required,
        "boundary_assessments_satisfied": boundary_assessments_satisfied,
        "boundary_inspection_reviewer_count": len(
            boundary_inspection_reports
        ),
        "boundary_missing_domains": (
            [] if boundary_assessments_satisfied else boundary_missing_domains
        ),
        "can_complete": (
            len(reports) >= minimum_reviewers
            and model_diversity_satisfied
            and all(r.get("verdict") == "pass" for r in reports)
            and not blocking
            and visual_evidence_review_satisfied
            and boundary_assessments_satisfied
            and (backlog_exhausted or not require_backlog_exhausted)
        ),
    }


def review_committee_satisfied(record_or_id) -> bool:
    """Return whether the current review round has every required seat.

    This is intentionally narrower than ``can_complete``: revise reports still
    consume valid committee seats.  Callers use it to stop duplicate reviewer
    dispatch once the configured seat, model-diversity, and visual-evidence
    requirements have all been met.
    """
    reviews = review_summary(record_or_id)
    return (
        int(reviews.get("report_count") or 0)
        >= int(reviews.get("minimum_reviewers") or 1)
        and int(reviews.get("distinct_model_count") or 0)
        >= int(reviews.get("minimum_distinct_models") or 1)
        and (
            not bool(reviews.get("visual_evidence_review_required"))
            or bool(reviews.get("visual_evidence_review_satisfied"))
        )
        and (
            not bool(reviews.get("boundary_assessments_required"))
            or bool(reviews.get("boundary_assessments_satisfied"))
        )
    )


def _review_repair_block_reason(record: dict) -> str:
    """Explain why the current committee cannot authorize a repair yet."""
    if _workspace_change_policy(record) == "read_only":
        return (
            "The durable contract is read-only; reviewer findings must be "
            "reported without creating or entering repair work"
        )
    reviews = review_summary(record)
    report_count = int(reviews.get("report_count", 0))
    minimum_reviewers = int(reviews.get("minimum_reviewers", 1))
    if report_count < minimum_reviewers:
        return (
            "The current review committee is incomplete: "
            f"{report_count}/{minimum_reviewers} reviewer seats have reported"
        )
    distinct_models = int(reviews.get("distinct_model_count", 0))
    minimum_models = int(reviews.get("minimum_distinct_models", 1))
    if minimum_models > 1 and distinct_models < minimum_models:
        return (
            "The current review committee lacks the required model "
            f"diversity: {distinct_models}/{minimum_models} distinct models "
            "have reported"
        )
    if not (
        reviews.get("blocking_findings")
        or reviews.get("suggested_tasks")
    ):
        return (
            "The current review committee has no actionable blocking "
            "finding or suggested repair task"
        )
    return ""


def phase_gate_summary(record_or_id) -> dict:
    """Return deterministic progress for explicit mid-operation review gates.

    ``review_after`` belongs to the structural checklist contract. Passing that
    item makes its gate due. ``continue_work`` records a successful committee
    review without consuming a repair round, allowing later planned waves to
    resume under the same operation.
    """
    record = get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    checklist = list(record.get("contract", {}).get("checklist", []))
    reviewed = {
        str(value) for value in record.get("reviewed_gate_ids", [])
        if str(value)
    }
    configured = [
        str(item.get("id") or "")
        for item in checklist
        if item.get("review_after") and str(item.get("id") or "")
    ]
    checklist_by_id = {
        str(item.get("id") or ""): item
        for item in checklist
        if str(item.get("id") or "")
    }

    def _depends_on(item_id: str, required_id: str, seen=None) -> bool:
        """Return whether one checklist item is downstream of another."""
        if item_id == required_id:
            return False
        visited = set(seen or ())
        if item_id in visited:
            return False
        visited.add(item_id)
        item = checklist_by_id.get(item_id) or {}
        dependencies = {
            str(value) for value in item.get("dependencies", [])
            if str(value)
        }
        if required_id in dependencies:
            return True
        return any(
            _depends_on(dependency_id, required_id, visited)
            for dependency_id in dependencies
        )

    due = []
    for item in checklist:
        item_id = str(item.get("id") or "")
        if not (
            item.get("review_after")
            and item.get("status") in {"passed", "waived"}
            and item_id not in reviewed
        ):
            continue
        wave = str(item.get("wave") or "").strip()
        if wave and any(
            str(peer.get("wave") or "").strip() == wave
            and peer.get("status") not in {"passed", "waived"}
            # A same-named downstream item cannot run until this gate has
            # passed review.  It is a later phase despite sharing a display
            # label, so it must not make the review boundary unreachable.
            and not _depends_on(
                str(peer.get("id") or ""), item_id,
            )
            for peer in checklist
        ):
            continue
        due.append(item_id)
    active = [
        str(value) for value in record.get("active_review_gate_ids", [])
        if str(value)
    ]
    # Older records could approve completion directly from the final review
    # without first taking the continue_work transition.  The committee was
    # valid, but that path left the active final gate looking pending forever.
    # Reconcile those durable records at read time; new completions persist the
    # same transition explicitly in ``approve_completion`` below.
    completed_reviewed = []
    if (
        record.get("state") == "completed"
        and bool((record.get("completion") or {}).get("approved"))
        and active
        and review_summary(record).get("can_complete")
    ):
        completed_reviewed = list(active)
        reviewed.update(completed_reviewed)
        due = [item_id for item_id in due if item_id not in reviewed]
    active_repair = {
        str(value) for value in record.get("active_repair_item_ids", [])
        if str(value)
    }
    incomplete_active_repair = {
        str(item.get("id") or "")
        for item in checklist
        if str(item.get("id") or "") in active_repair
        and item.get("status") not in {"passed", "waived"}
    }
    # A stale legacy repair barrier can contain work that is downstream of the
    # phase gate itself.  Such work must wait *for* the review; it must not make
    # that review unreachable.  Only incomplete repair work that is not
    # downstream of every due gate can defer the committee boundary.
    review_blocking_active_repair = {
        item_id for item_id in incomplete_active_repair
        if not any(_depends_on(item_id, gate_id) for gate_id in due)
    }
    repair_gate_deferred = bool(
        record.get("state") == "repairing"
        and review_blocking_active_repair
        and any(item_id in active_repair for item_id in due)
    )
    return {
        "configured_gate_ids": configured,
        "reviewed_gate_ids": [
            item_id for item_id in configured if item_id in reviewed
        ],
        "pending_gate_ids": due,
        "active_gate_ids": [] if completed_reviewed else active,
        "must_review_before_more_work": bool(
            due and record.get("state") in EXECUTION_STATES
            and not repair_gate_deferred
        ),
        "deferred_by_repair_barrier": repair_gate_deferred,
        "incomplete_active_repair_ids": sorted(incomplete_active_repair),
        "phase_review_count": (
            len(record.get("phase_review_history", []))
            + (1 if completed_reviewed else 0)
        ),
    }


def repair_barrier_summary(record_or_id) -> dict:
    """Return the dependency closure that owns the active repair wave.

    Atomic reviewer-driven repair appends must finish before unrelated items
    from the original plan can resume.  The closure includes the accepted
    repair items and their declared prerequisites, so a repair can still use a
    pre-existing prerequisite without opening the rest of the backlog.
    """
    record = (
        get(record_or_id)
        if isinstance(record_or_id, str)
        else deepcopy(record_or_id)
    )
    checklist = list(record.get("contract", {}).get("checklist", []))
    by_id = {
        str(item.get("id") or ""): item
        for item in checklist if str(item.get("id") or "")
    }
    configured = [
        str(item_id) for item_id in record.get("active_repair_item_ids", [])
        if str(item_id) in by_id
    ]
    for item_id in _durable_pending_repair_item_ids(record):
        if item_id in by_id and item_id not in configured:
            configured.append(item_id)
    # A focused repair or verification gate can expose a concrete prerequisite
    # while its review is active or after the repair round is underway. Older
    # records accepted those checklist expansions without copying their ids
    # into the active barrier, causing TQ to reject the very follow-up it had
    # durably accepted. Recover those ids from the current review cycle. New
    # repair transitions persist them directly in ``_begin_repair`` above.
    if configured:
        for item_id in _pending_review_expansion_ids(record):
            if item_id in by_id and item_id not in configured:
                configured.append(item_id)
    allowed = set(configured)
    pending = list(configured)
    while pending:
        item_id = pending.pop()
        for dependency in by_id[item_id].get("dependencies", []):
            dependency = str(dependency or "")
            if dependency in by_id and dependency not in allowed:
                allowed.add(dependency)
                pending.append(dependency)
    incomplete = [
        item_id for item_id in configured
        if by_id[item_id].get("status") not in {"passed", "waived"}
    ]
    return {
        "configured_item_ids": configured,
        "allowed_item_ids": sorted(allowed),
        "incomplete_item_ids": incomplete,
        "must_finish_before_other_work": bool(
            incomplete and record.get("state") == "repairing"
        ),
    }


def _receipt_path(value: object) -> str:
    text = str(value or "").strip().replace("\\", "/").strip("/")
    while "//" in text:
        text = text.replace("//", "/")
    if not text or text == "." or text.startswith("../") or "/../" in text:
        return "" if text != "." else "."
    return text[:1000]


def _path_within_owned_scope(path: str, owned_scope: str) -> bool:
    """Return whether one exact path is covered by a directional owned scope.

    Publication grants enumerate every staged file and may use checklist
    scopes such as ``app/**`` or ``docs``.  Unlike the symmetric overlap test
    used for conflict detection, this check must never let a child scope
    authorize its parent.
    """
    path_key = _receipt_path(path).casefold()
    scope_key = _receipt_path(owned_scope).casefold()
    if not path_key or not scope_key:
        return False
    if scope_key == ".":
        return True
    if any(char in scope_key for char in "*?["):
        return (
            fnmatch.fnmatchcase(path_key, scope_key)
            or scope_key.endswith("/**")
            and path_key == scope_key[:-3].rstrip("/")
        )
    return path_key == scope_key or path_key.startswith(scope_key + "/")


def _receipt_paths_overlap(left: str, right: str) -> bool:
    left_key = _receipt_path(left).casefold()
    right_key = _receipt_path(right).casefold()
    if not left_key or not right_key:
        return False
    if left_key == "." or right_key == ".":
        return True
    left_glob = any(char in left_key for char in "*?[")
    right_glob = any(char in right_key for char in "*?[")
    if left_glob and not right_glob:
        return (
            fnmatch.fnmatchcase(right_key, left_key)
            or left_key.endswith("/**")
            and right_key == left_key[:-3].rstrip("/")
        )
    if right_glob and not left_glob:
        return (
            fnmatch.fnmatchcase(left_key, right_key)
            or right_key.endswith("/**")
            and left_key == right_key[:-3].rstrip("/")
        )
    if left_glob or right_glob:
        def literal_prefix(value: str) -> str:
            parts = value.split("/")
            for index, part in enumerate(parts):
                if any(char in part for char in "*?["):
                    return "/".join(parts[:index]) or "."
            return value

        left_key = literal_prefix(left_key)
        right_key = literal_prefix(right_key)
        if left_key == "." or right_key == ".":
            return True
    return (
        left_key == right_key
        or left_key.startswith(right_key + "/")
        or right_key.startswith(left_key + "/")
    )


def _failed_gate_precisely_targets_owner(
    owned_path: str, watch_path: str,
) -> bool:
    """Return whether a failed gate narrowly identifies one owner scope.

    Repository-wide gates commonly watch broad roots such as ``src`` and
    ``tests``. A failure below either root does not prove every previously
    passed item in that tree is stale. Reopen an owner only when the gate names
    the owner's exact scope, or a more specific path inside an owner-owned
    directory. Broad failures stay attached to the gate so the orchestrator
    can add one evidence-led repair item instead of redispatching old writers.
    """
    owned_key = _receipt_path(owned_path).casefold()
    watch_key = _receipt_path(watch_path).casefold()
    if not owned_key or not watch_key:
        return False
    if any(char in watch_key for char in "*?["):
        return False
    return watch_key == owned_key or watch_key.startswith(owned_key + "/")


def _invalidate_verification_gates(record: dict, *, execution_id: str,
                                   checklist_ids: list[str],
                                   observed_paths: list[str]) -> list[str]:
    """Reopen explicitly declared verification gates after covered changes."""
    if not observed_paths:
        return []
    invalidated = []
    invalidated_paths = {}
    checklist = record.get("contract", {}).get("checklist", [])
    for item in checklist:
        item_id = str(item.get("id") or "")
        item_status = str(item.get("status") or "")
        if (
            not item_id
            or item_id in checklist_ids
            or item_status not in {"passed", "pending"}
            or not item.get("verification_gate")
        ):
            continue
        # A future verification gate that has never produced evidence is
        # already pending and needs no invalidation.  Marking it stale here is
        # harmful during reviewer-driven repair: it unnecessarily pulls later
        # waves into the active repair barrier and can defer the very phase
        # review that must authorize those waves.  A pending gate *with* an
        # earlier bound verification receipt is different; preserve the stale
        # boundary so that receipt cannot be reused after this change.
        if (
            item_status == "pending"
            and _latest_bound_verification_receipt_for_item(
                record, item_id,
            ) is None
        ):
            continue
        watch_paths = [
            _receipt_path(value) for value in item.get("watch_paths") or []
            if _receipt_path(value)
        ]
        matched = sorted({
            changed_path
            for changed_path in observed_paths
            if any(
                _receipt_paths_overlap(changed_path, watch_path)
                for watch_path in watch_paths
            )
        })
        if not matched:
            continue
        previous_evidence = str(item.get("evidence") or "")[:8000]
        item["status"] = "pending"
        item["stale"] = True
        item["stale_at"] = _now()
        item["stale_by_receipt"] = execution_id
        item["stale_paths"] = matched[:64]
        item["stale_evidence"] = previous_evidence
        item["stale_reason"] = (
            "A later worker receipt changed a watched path; rerun this "
            "verification gate before completion."
        )
        item["evidence"] = (
            f"Automatically invalidated by receipt {execution_id}; changed: "
            + ", ".join(matched[:16])
        )[:8000]
        invalidated.append(item_id)
        invalidated_paths[item_id] = matched[:64]
    if not invalidated:
        return []
    invalidated_set = set(invalidated)
    record["reviewed_gate_ids"] = [
        item_id for item_id in record.get("reviewed_gate_ids", [])
        if item_id not in invalidated_set
    ]
    record["active_review_gate_ids"] = [
        item_id for item_id in record.get("active_review_gate_ids", [])
        if item_id not in invalidated_set
    ]
    if record.get("state") == "repairing":
        active = list(record.get("active_repair_item_ids") or [])
        for item_id in invalidated:
            if item_id not in active:
                active.append(item_id)
        record["active_repair_item_ids"] = active
    record["events"].append({
        "at": _now(),
        "type": "verification_invalidated",
        "actor": "native-runtime",
        "execution_id": execution_id,
        "item_ids": invalidated,
        "changed_paths_by_item": invalidated_paths,
    })
    return invalidated


def _verification_entries_failed(completion: object) -> bool:
    """Return whether a receipt has a server-observed failed verification."""
    data = completion if isinstance(completion, dict) else {}
    entries = [
        value for value in data.get("verification") or []
        if isinstance(value, dict)
    ]
    for value in entries:
        if not bool(value.get("server_observed")):
            continue
        status = str(value.get("status") or "").lower()
        try:
            exit_code = int(value.get("exit_code"))
        except (TypeError, ValueError):
            exit_code = 0 if status in {"passed", "ok"} else 1
        if status not in {"passed", "ok"} or exit_code != 0:
            return True
    return False


def _reopen_owners_after_failed_verification(
    record: dict, *, execution_id: str, checklist_ids: list[str],
    completion: object,
) -> list[str]:
    """Reopen passed owners watched by a failed verification gate.

    A failed gate with empty owned_paths cannot be repaired in place, and a
    still-passed owner blocks a twin writer. Reopening the overlapping owner
    lets the existing item take the fix without a protocol steer.
    """
    if not _verification_entries_failed(completion):
        return []
    checklist = record.get("contract", {}).get("checklist") or []
    watch_paths: list[str] = []
    failed_gate_ids: list[str] = []
    bound = {str(item_id) for item_id in checklist_ids if str(item_id)}
    for item in checklist:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        if not item_id or item_id not in bound or not item.get("verification_gate"):
            continue
        failed_gate_ids.append(item_id)
        for raw in item.get("watch_paths") or item.get("owned_paths") or []:
            path = _receipt_path(raw)
            if path:
                watch_paths.append(path)
    if not watch_paths or not failed_gate_ids:
        return []
    reopened: list[str] = []
    reopened_paths: dict[str, list[str]] = {}
    for item in checklist:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        if (
            not item_id
            or item.get("status") != "passed"
            or item.get("verification_gate")
        ):
            continue
        owned = [
            path for path in (
                _receipt_path(raw) for raw in item.get("owned_paths") or []
            ) if path
        ]
        matched = sorted({
            owned_path
            for owned_path in owned
            if any(
                _failed_gate_precisely_targets_owner(owned_path, watch_path)
                for watch_path in watch_paths
            )
        })
        if not matched:
            continue
        previous_evidence = str(item.get("evidence") or "")[:8000]
        item["status"] = "pending"
        item["stale"] = True
        item["stale_at"] = _now()
        item["stale_by_receipt"] = execution_id
        item["stale_paths"] = matched[:64]
        item["stale_evidence"] = previous_evidence
        item["stale_reason"] = (
            "A verification gate that watches this path failed; repair this "
            "item, then rerun the exact locked command."
        )
        item["evidence"] = (
            f"Reopened after failed verification {execution_id}; "
            + ", ".join(matched[:16])
        )[:8000]
        reopened.append(item_id)
        reopened_paths[item_id] = matched[:64]
    if not reopened:
        return []
    if record.get("state") == "repairing":
        active = [
            str(item_id)
            for item_id in record.get("active_repair_item_ids") or []
            if str(item_id)
        ]
        extended = []
        for item_id in reopened:
            if item_id not in active:
                active.append(item_id)
                extended.append(item_id)
        record["active_repair_item_ids"] = active
        if extended:
            record["events"].append({
                "at": _now(),
                "type": "repair_barrier_extended",
                "actor": "runtime",
                "item_ids": extended,
                "reason": "failed repair verification reopened an owner",
            })
    record["events"].append({
        "at": _now(),
        "type": "owner_reopened_after_failed_gate",
        "actor": "runtime",
        "execution_id": execution_id,
        "item_ids": reopened,
        "gate_ids": failed_gate_ids,
        "changed_paths_by_item": reopened_paths,
    })
    return reopened


def record_helper_receipt(operation_id: str, receipt: dict, *,
                          actor: str = "native-runtime") -> dict:
    """Persist one bounded, server-attributed worker completion receipt."""
    if not isinstance(receipt, dict):
        raise ManagedOperationError("Helper receipt must be an object")
    execution_id = str(receipt.get("execution_id") or "").strip()[:160]
    assignment_id = str(receipt.get("assignment_id") or "").strip()[:160]
    if not execution_id or not assignment_id:
        raise ManagedOperationError(
            "Helper receipt requires execution_id and assignment_id"
        )
    receipt_mode = str(receipt.get("execution_mode") or "").strip().lower()
    actor_key = str(actor or "").strip().lower()
    operator_workspace_change = bool(
        receipt_mode == "operator_workspace"
        and actor_key in {"operator", "user"}
    )
    with _LOCK:
        record = _load(operation_id)
        progress_before_receipt = _progress_signature(record)
        terminal_reconciliation = bool(receipt.get("interrupted"))
        if (
            record.get("state") not in {"running", "repairing", "reviewing"}
            and not (
                terminal_reconciliation
                and record.get("state") in TERMINAL_STATES
                and str(actor).strip().lower() == "native-runtime"
            )
            and not (
                operator_workspace_change
                and record.get("state") == "blocked"
            )
        ):
            raise ManagedOperationError(
                "Helper receipts are accepted only for an active operation phase"
            )
        checklist = list(record.get("contract", {}).get("checklist") or [])
        owned_paths = [
            path for path in (
                _receipt_path(value) for value in receipt.get("owned_paths") or []
            ) if path
        ][:32]
        observed_paths = [
            path for path in (
                _receipt_path(value)
                for value in receipt.get("observed_changed_paths") or []
            ) if path
        ][:500]
        operator_paths = [
            path for path in (
                _receipt_path(value)
                for value in receipt.get("operator_attested_changed_paths") or []
            ) if path
        ][:32]
        explicit_ids = {
            str(value).strip()[:80]
            for value in receipt.get("checklist_ids") or []
            if str(value).strip()
        }
        checklist_ids: list[str] = []
        requested_checklist_ids: list[str] = []
        inferred_checklist_ids: list[str] = []
        matched_waves: set[str] = set()
        has_explicit_binding = bool(explicit_ids) or any(
            str(item.get("id") or "") == assignment_id
            for item in checklist
        )
        for item in checklist:
            item_id = str(item.get("id") or "")
            item_paths = list(item.get("owned_paths") or [])
            explicitly_requested = (
                item_id == assignment_id or item_id in explicit_ids
            )
            # Explicit checklist bindings are authoritative. Path overlap is
            # a useful fallback for legacy/unbound helpers, but allowing it to
            # expand an explicit assignment silently attributes one receipt
            # to later phases that merely watch the same files.
            matches = (
                explicitly_requested
                or (
                    not has_explicit_binding
                    and any(
                        _receipt_paths_overlap(worker_path, item_path)
                        for worker_path in owned_paths
                        for item_path in item_paths
                    )
                )
            )
            if not matches:
                continue
            if item_id and item_id not in checklist_ids:
                checklist_ids.append(item_id)
            if explicitly_requested:
                requested_checklist_ids.append(item_id)
            else:
                inferred_checklist_ids.append(item_id)
            wave = str(item.get("wave") or "").strip()
            if wave:
                matched_waves.add(wave)
        gates = phase_gate_summary(record)
        review_gate_ids = [
            str(value) for value in gates.get("active_gate_ids") or []
            if str(value)
        ]
        for item in checklist:
            item_id = str(item.get("id") or "")
            if (
                item_id
                and item.get("review_after")
                and (
                    item_id in checklist_ids
                    or (
                        str(item.get("wave") or "").strip()
                        and str(item.get("wave") or "").strip() in matched_waves
                    )
                )
                and item_id not in review_gate_ids
            ):
                review_gate_ids.append(item_id)
        workspace_delta = receipt.get("workspace_delta")
        workspace_delta = workspace_delta if isinstance(workspace_delta, dict) else {}
        completion = receipt.get("completion_receipt")
        completion = completion if isinstance(completion, dict) else {}
        if len(_canonical(workspace_delta)) > 64_000:
            workspace_delta = {
                "truncated": True,
                "changed_paths": observed_paths,
                "summary": "Workspace delta exceeded the durable receipt limit",
            }
        if len(_canonical(completion)) > 32_000:
            completion = {
                "structured": bool(completion.get("structured")),
                "summary": str(completion.get("summary") or "")[:8000],
                "truncated": True,
            }
        endpoint = receipt.get("endpoint")
        endpoint = endpoint if isinstance(endpoint, dict) else {}
        runtime = receipt.get("runtime")
        runtime = runtime if isinstance(runtime, dict) else {}
        if len(_canonical(runtime)) > 32_000:
            runtime = {
                "truncated": True,
                "harness": str(runtime.get("harness") or "")[:80],
                "steps_used": max(0, int(runtime.get("steps_used") or 0)),
                "tools_used": [
                    str(value)[:128]
                    for value in runtime.get("tools_used") or []
                ][:32],
            }
        usage = receipt.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        prompt_details = usage.get("prompt_tokens_details")
        prompt_details = (
            prompt_details if isinstance(prompt_details, dict) else {}
        )
        normalized = {
            "schema_version": 1,
            "execution_id": execution_id,
            "assignment_id": assignment_id,
            "recorded_at": _now(),
            "actor": str(actor)[:80],
            "role": str(receipt.get("role") or "worker")[:80],
            "execution_mode": str(
                receipt.get("execution_mode") or ""
            ).strip().lower()[:40],
            "profile": str(receipt.get("profile") or "")[:160],
            "skills": [str(value)[:128] for value in receipt.get("skills") or []][:12],
            "skill_routing": deepcopy(
                receipt.get("skill_routing")
                if isinstance(receipt.get("skill_routing"), dict)
                else {}
            ),
            "contract_version": int(record.get("contract_version") or 0),
            "checklist_contract_hashes": {
                item_id: _checklist_contract_hash(item)
                for item in checklist
                if isinstance(item, dict)
                and (item_id := str(item.get("id") or "")) in checklist_ids
            },
            "repair_round": int(record.get("repair_round") or 0),
            "checklist_ids": checklist_ids[:40],
            # Preserve the exact assignment provenance separately from
            # path-overlap attribution.  Overlap is valuable for staleness and
            # impact tracking, but it must never satisfy an unrelated repair
            # or verification trust boundary.
            "requested_checklist_ids": requested_checklist_ids[:40],
            "inferred_checklist_ids": inferred_checklist_ids[:40],
            "review_gate_ids": review_gate_ids[:40],
            "owned_paths": owned_paths,
            "observed_changed_paths": observed_paths,
            "operator_attested_changed_paths": operator_paths,
            "change_provenance": str(
                receipt.get("change_provenance") or ""
            ).strip().lower()[:80],
            "workspace_after_snapshot": deepcopy(
                receipt.get("workspace_after_snapshot")
                if isinstance(receipt.get("workspace_after_snapshot"), dict)
                else {}
            ),
            "workspace_delta": deepcopy(workspace_delta),
            "workspace_delta_sha256": hashlib.sha256(
                _canonical(workspace_delta).encode("utf-8")
            ).hexdigest(),
            "completion_receipt": deepcopy(completion),
            "endpoint": {
                "port": int(endpoint.get("port") or 0),
                "engine": str(endpoint.get("engine") or "")[:80],
                "model": str(endpoint.get("model") or "")[:512],
                "harness": str(endpoint.get("harness") or "")[:80],
                "configured_context_length": max(
                    0, int(endpoint.get("configured_context_length") or 0)
                ),
                "per_request_context": max(
                    0, int(endpoint.get("per_request_context") or 0)
                ),
                "advertised_per_request_context": max(
                    0, int(
                        endpoint.get("advertised_per_request_context")
                        or endpoint.get("per_request_context") or 0
                    )
                ),
                "transport_context_limit": max(
                    0, int(endpoint.get("transport_context_limit") or 0)
                ),
                "aggregate_context_capacity": max(
                    0, int(endpoint.get("aggregate_context_capacity") or 0)
                ),
                "sequences": max(1, int(endpoint.get("sequences") or 1)),
                "context_semantics": str(
                    endpoint.get("context_semantics") or "unknown"
                )[:80],
            },
            "runtime": deepcopy(runtime),
            "elapsed_ms": max(0, int(receipt.get("elapsed_ms") or 0)),
            "usage": {
                key: max(0, int(usage.get(key) or 0))
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            },
            "content_chars": max(0, int(receipt.get("content_chars") or 0)),
            "content_sha256": str(receipt.get("content_sha256") or "")[:128],
            "interrupted": terminal_reconciliation,
        }
        normalized["usage"]["cached_tokens"] = max(
            0, int(
                prompt_details.get("cached_tokens")
                or usage.get("cached_tokens") or 0
            )
        )
        receipts = [
            item for item in record.get("helper_receipts") or []
            if isinstance(item, dict) and item.get("execution_id") != execution_id
        ]
        receipts.append(normalized)
        record["helper_receipts"] = receipts[-300:]
        if _workspace_change_policy(record) == "read_only" and observed_paths:
            record["read_only_violation"] = {
                "at": normalized["recorded_at"],
                "execution_id": execution_id,
                "assignment_id": assignment_id,
                "observed_changed_paths": observed_paths[:64],
            }
            record["events"].append({
                "at": normalized["recorded_at"],
                "type": "read_only_violation_observed",
                "actor": str(actor)[:80],
                "assignment_id": assignment_id,
                "execution_id": execution_id,
                "changed_paths": observed_paths[:64],
            })
        staleness_paths = (
            operator_paths if operator_workspace_change else observed_paths
        )
        invalidated_gate_ids = _invalidate_verification_gates(
            record,
            execution_id=execution_id,
            checklist_ids=checklist_ids,
            observed_paths=staleness_paths,
        )
        # A server-observed workspace change is durable progress even when the
        # helper finishes between supervisor turns. Rearm both the writer's
        # bound items and every verification gate invalidated by that change.
        # Otherwise an older, already-consumed verification receipt can make
        # the fresh post-change verifier look like duplicate evidence and burn
        # the no-progress budget before the next exact command is dispatched.
        # This remains finite because only a later observed file change can
        # invalidate and rearm the gate again.
        if staleness_paths:
            supervisor = _supervisor(record)
            consumed = {
                str(value)
                for value in supervisor.get(
                    "pending_evidence_continuation_item_ids"
                ) or []
                if str(value).strip()
            }
            consumed.difference_update({
                *checklist_ids,
                *invalidated_gate_ids,
            })
            supervisor["pending_evidence_continuation_item_ids"] = sorted(
                consumed
            )[:200]
            record["supervisor"] = supervisor
        reopened_owner_ids = _reopen_owners_after_failed_verification(
            record,
            execution_id=execution_id,
            checklist_ids=checklist_ids,
            completion=completion,
        )
        normalized["invalidated_verification_gate_ids"] = invalidated_gate_ids
        normalized["reopened_owner_item_ids"] = reopened_owner_ids
        record["events"].append({
            "at": normalized["recorded_at"],
            "type": "helper_receipt_recorded",
            "actor": str(actor)[:80],
            "assignment_id": assignment_id,
            "execution_id": execution_id,
            "changed_path_count": len(observed_paths),
            "operator_attested_path_count": len(operator_paths),
            "change_provenance": normalized["change_provenance"],
            "requested_checklist_ids": requested_checklist_ids[:40],
            "inferred_checklist_ids": inferred_checklist_ids[:40],
            "invalidated_verification_gate_ids": invalidated_gate_ids,
            "reopened_owner_item_ids": reopened_owner_ids,
        })
        # Advisory helpers are expected to return evidence rather than file
        # changes.  A new, item-bound advisory with an actual summary is a
        # legitimate bounded milestone, so it must clear a stale stagnation
        # count before the mandatory receipt-reconciliation turn.  Writer
        # receipts that changed nothing retain the normal no-progress budget.
        advisory_evidence = bool(
            normalized.get("execution_mode") == "advisory"
            and checklist_ids
            and (
                str(normalized.get("content_sha256") or "").strip()
                or str(completion.get("summary") or "").strip()
                or completion.get("verification")
                or completion.get("artifacts")
            )
        )
        if (
            _progress_signature(record) != progress_before_receipt
            or advisory_evidence
        ):
            supervisor = _supervisor(record)
            supervisor["no_progress_turns"] = 0
            record["supervisor"] = supervisor
        return _save(record)


def record_operator_workspace_change(
    operation_id: str,
    *,
    checklist_ids: object,
    changed_paths: object,
    workspace_after_snapshot: object,
    note: str = "",
    actor: str = "user",
) -> dict:
    """Record an explicit operator-attributed change with server hashes.

    This is an admission receipt, not implementation or verification evidence.
    It lets a read-only verifier inspect a bounded change made outside TQ's
    worker runtime without pretending that a model worker performed the edit.
    """
    actor_key = str(actor or "").strip().lower()
    if actor_key not in {"user", "operator"}:
        raise ManagedOperationError(
            "Only the operator can record an operator workspace change"
        )
    requested_ids = list(dict.fromkeys(
        str(value).strip()[:80]
        for value in (checklist_ids if isinstance(checklist_ids, list) else [])
        if str(value).strip()
    ))[:40]
    paths = list(dict.fromkeys(
        _receipt_path(value)
        for value in (changed_paths if isinstance(changed_paths, list) else [])
        if _receipt_path(value)
    ))[:32]
    if not requested_ids:
        raise ManagedOperationError(
            "Operator workspace change requires exact checklist_ids"
        )
    if not paths:
        raise ManagedOperationError(
            "Operator workspace change requires exact changed_paths"
        )
    if any(path == "." or any(char in path for char in "*?[") for path in paths):
        raise ManagedOperationError(
            "Operator workspace changed_paths must name exact files"
        )
    snapshot = (
        workspace_after_snapshot
        if isinstance(workspace_after_snapshot, dict) else {}
    )
    files = snapshot.get("files")
    files = files if isinstance(files, dict) else {}
    if (
        not snapshot.get("available")
        or snapshot.get("truncated")
        or snapshot.get("unsafe_paths")
        or snapshot.get("unreadable_paths")
        or snapshot.get("skipped_large_paths")
    ):
        raise ManagedOperationError(
            "Operator workspace change requires a complete bounded server snapshot"
        )
    missing_hashes = [
        path for path in paths
        if not isinstance(files.get(path), dict)
        or not str((files.get(path) or {}).get("sha256") or "").strip()
    ]
    if missing_hashes:
        raise ManagedOperationError(
            "Operator workspace change could not hash exact changed file(s): "
            + ", ".join(missing_hashes[:8])
        )

    with _LOCK:
        record = _load(operation_id)
        if record.get("state") not in {
            "running", "repairing", "reviewing", "blocked",
        }:
            raise ManagedOperationError(
                "Operator workspace changes are accepted only for an active or "
                "blocked operation"
            )
        if _workspace_change_policy(record) != "bounded_writes":
            raise ManagedOperationError(
                "Operator workspace changes require bounded_writes authority"
            )
        checklist = {
            str(item.get("id") or ""): item
            for item in record.get("contract", {}).get("checklist", [])
            if isinstance(item, dict) and str(item.get("id") or "").strip()
        }
        missing_ids = [item_id for item_id in requested_ids if item_id not in checklist]
        if missing_ids:
            raise ManagedOperationError(
                "Operator workspace change references unknown checklist item(s): "
                + ", ".join(missing_ids[:8])
            )
        ineligible_ids = [
            item_id for item_id in requested_ids
            if checklist[item_id].get("status") != "pending"
            or not bool(checklist[item_id].get("stale"))
        ]
        if ineligible_ids:
            raise ManagedOperationError(
                "Operator workspace change requires pending stale item(s): "
                + ", ".join(ineligible_ids[:8])
            )
        scopes_by_id = {
            item_id: [
                _receipt_path(value)
                for value in checklist[item_id].get("owned_paths") or []
                if _receipt_path(value)
            ]
            for item_id in requested_ids
        }
        uncovered_paths = [
            path for path in paths
            if not any(
                _path_within_owned_scope(path, scope)
                for scopes in scopes_by_id.values()
                for scope in scopes
            )
        ]
        uncovered_ids = [
            item_id for item_id, scopes in scopes_by_id.items()
            if not any(
                _path_within_owned_scope(path, scope)
                for path in paths for scope in scopes
            )
        ]
        if uncovered_paths or uncovered_ids:
            detail = []
            if uncovered_paths:
                detail.append("paths outside ownership: " + ", ".join(uncovered_paths[:8]))
            if uncovered_ids:
                detail.append("items without a changed owned file: " + ", ".join(uncovered_ids[:8]))
            raise ManagedOperationError(
                "Operator workspace change scope mismatch (" + "; ".join(detail) + ")"
            )
        snapshot_manifest = {
            path: {
                "sha256": str(files[path].get("sha256") or ""),
                "bytes": max(0, int(files[path].get("bytes") or 0)),
            }
            for path in paths
        }
        snapshot_digest = hashlib.sha256(
            _canonical(snapshot_manifest).encode("utf-8")
        ).hexdigest()
        execution_id = f"operator-change-{uuid.uuid4().hex}"
        return record_helper_receipt(operation_id, {
            "execution_id": execution_id,
            "assignment_id": "operator-workspace-change",
            "checklist_ids": requested_ids,
            "owned_paths": sorted({
                scope for scopes in scopes_by_id.values() for scope in scopes
            })[:32],
            "operator_attested_changed_paths": paths,
            "change_provenance": "operator_attested_server_hashed",
            "workspace_after_snapshot": {
                "available": True,
                "files": snapshot_manifest,
                "manifest_sha256": snapshot_digest,
                "file_count": len(snapshot_manifest),
            },
            "workspace_delta": {
                "available": False,
                "observation_kind": "operator_attributed_after_snapshot",
                "changed_paths": [],
                "operator_attested_changed_paths": paths,
                "reported_unobserved_paths": [],
            },
            "completion_receipt": {
                "structured": True,
                "summary": str(note or "Operator-attributed bounded workspace change")[:8000],
                "producer": {
                    "kind": "operator",
                    "execution_mode": "operator_workspace",
                },
            },
            "role": "operator",
            "execution_mode": "operator_workspace",
        }, actor="operator")


def _compact_workspace_provenance(raw: object) -> dict:
    """Return provenance identity without repeating the per-file hash table.

    The complete baseline remains in the durable operation record.  Native
    agents normally need its identity and counts; reviewers that compare the
    workspace read the full record server-side when their delta packet is
    assembled.
    """
    value = raw if isinstance(raw, dict) else {}
    return {
        key: deepcopy(value.get(key))
        for key in (
            "kind", "captured_at", "available", "head", "dirty",
            "entry_count", "truncated", "status_reconciled",
            "attribution_available", "reason",
        )
        if key in value
    }


def _compact_git_publication_manifests(raw: object) -> list[dict]:
    """Expose immutable manifest identity without repeating every file hash."""
    values = raw if isinstance(raw, list) else []
    return [
        {
            key: deepcopy(value.get(key))
            for key in (
                "manifest_id", "manifest_sha256", "checklist_id",
                "contract_hash", "base_head", "branch", "file_count",
                "total_bytes", "recorded_at",
            )
            if key in value
        } | {
            "omitted_dirty_count": len(
                value.get("omitted_dirty_paths") or []
            ),
        }
        for value in values[-4:]
        if isinstance(value, dict)
    ]


def _compact_git_checkpoint_receipts(raw: object) -> list[dict]:
    """Expose local-checkpoint proof without repeating its file manifest."""
    values = raw if isinstance(raw, list) else []
    return [
        {
            key: deepcopy(value.get(key))
            for key in (
                "receipt_id", "checklist_item_id", "contract_hash",
                "commit_sha", "branch", "commit_count", "file_count",
                "total_bytes", "manifest_sha256", "staged_diff_sha256",
                "cached_diff_check_exit_code", "worktree_clean",
                "remote_count", "verification", "recorded_at",
            )
            if key in value
        }
        for value in values[-4:]
        if isinstance(value, dict)
    ]


def supervisor_status(record_or_id) -> dict:
    """Return the normalized supervisor view used by agents and the UI."""
    record = (
        get(record_or_id)
        if isinstance(record_or_id, str)
        else record_or_id
    )
    return _supervisor(record)


def compact_status(record_or_id, *, item_ids: object = None) -> dict:
    """Build the default low-token status view used by agent tools.

    The default view retains execution essentials for dependency-ready items
    while keeping identity and dependency edges for the rest of the graph.
    Prose evidence and rationale are bounded.  When callers request exact item
    ids, return only those complete task cards; this keeps focused lookups and
    ordinary status polling from spilling into unreadable temporary results.
    The durable JSON record remains unchanged.
    """
    record = get(record_or_id) if isinstance(record_or_id, str) else deepcopy(record_or_id)
    requested = {
        str(value).strip() for value in (item_ids or [])
        if str(value).strip()
    } if isinstance(item_ids, (list, tuple, set)) else set()
    contract_value = record.get("contract")
    contract = contract_value if isinstance(contract_value, dict) else {}
    source_items = [
        item for item in (contract.get("checklist") or [])
        if isinstance(item, dict)
    ]

    status_by_id = {
        str(item.get("id") or ""): str(item.get("status") or "pending")
        for item in source_items if isinstance(item, dict)
    }
    actionable_ids = {
        str(item.get("id") or "")
        for item in source_items
        if isinstance(item, dict)
        and str(item.get("status") or "pending") == "pending"
        and all(
            status_by_id.get(str(dependency), "") in {"passed", "waived"}
            for dependency in (item.get("dependencies") or [])
        )
    }
    actionable_ids.update(
        str(value) for key in ("active_repair_item_ids", "active_review_gate_ids")
        for value in (record.get(key) or []) if str(value)
    )
    checklist = []
    for raw in source_items:
        if requested and str(raw.get("id") or "").strip() not in requested:
            continue
        item = deepcopy(raw)
        status = str(item.get("status") or "pending")
        if requested:
            checklist.append(item)
            continue
        compact_item = {
            "id": item.get("id", ""),
            "text": str(item.get("text") or "")[:240],
            "status": status,
            "priority": item.get("priority", ""),
            "work_shape": item.get("work_shape", "auto"),
            "wave": item.get("wave", ""),
            "review_after": bool(item.get("review_after")),
            "dependencies": list(item.get("dependencies") or [])[:40],
        }
        if status == "pending" and item.get("id") in actionable_ids:
            compact_item.update({
                "text": str(item.get("text") or "")[:720],
                "acceptance_criteria": list(
                    item.get("acceptance_criteria") or []
                )[:16],
                "owned_paths": list(item.get("owned_paths") or [])[:40],
                "rationale_excerpt": str(item.get("rationale") or "")[:320],
                "evidence_excerpt": str(item.get("evidence") or "")[:600],
                "verification_gate": bool(item.get("verification_gate")),
                "required_artifact_kinds": list(
                    item.get("required_artifact_kinds") or []
                )[:16],
                "required_tools": list(
                    item.get("required_tools") or []
                )[:16],
                "required_image_viewport": deepcopy(
                    item.get("required_image_viewport") or {}
                ),
                "watch_paths": list(item.get("watch_paths") or [])[:40],
                "stale": bool(item.get("stale")),
            })
            if item.get("stale"):
                compact_item.update({
                    "stale_reason": str(item.get("stale_reason") or "")[:320],
                    "stale_paths": list(item.get("stale_paths") or [])[:40],
                })
        elif status == "blocked":
            compact_item.update({
                "text": str(item.get("text") or "")[:720],
                "rationale_excerpt": str(item.get("rationale") or "")[:320],
                "evidence_excerpt": str(item.get("evidence") or "")[:600],
            })
        checklist.append(compact_item)
    compact_contract = {
        key: deepcopy(contract.get(key))
        for key in (
            "objective", "deliverables", "constraints", "non_goals",
            "decisions", "open_questions", "require_task_contracts",
            "workspace_change_policy",
        )
        if key in contract
    }
    compact_contract["checklist"] = checklist
    pending_steering = [
        item for item in record.get("steering", [])
        if isinstance(item, dict) and not item.get("delivered")
    ]
    return {
        "schema_version": record.get("schema_version", 1),
        "operation_id": record.get("operation_id", ""),
        "title": record.get("title", ""),
        "workspace_root": record.get("workspace_root", ""),
        "workspace_provenance": _compact_workspace_provenance(
            record.get("workspace_provenance")
        ),
        "git_publication_manifests": _compact_git_publication_manifests(
            record.get("git_publication_manifests")
        ),
        "git_checkpoint_receipts": _compact_git_checkpoint_receipts(
            record.get("git_checkpoint_receipts")
        ),
        "owner_session_id": record.get("owner_session_id", ""),
        "state": record.get("state", ""),
        "execution_authorized": bool(record.get("execution_authorized")),
        "contract_version": int(record.get("contract_version", 0)),
        "contract_hash": record.get("contract_hash", ""),
        "contract": compact_contract,
        "review_round": int(record.get("review_round", 0)),
        "repair_round": int(record.get("repair_round", 0)),
        "review_policy": deepcopy(record.get("review_policy") or {}),
        "phase_gates": phase_gate_summary(record),
        "repair_barrier": repair_barrier_summary(record),
        "supervisor": supervisor_status(record),
        "review_summary": review_summary(record),
        "helper_receipts": {
            "count": len(record.get("helper_receipts") or []),
            "recent": [
                {
                    "assignment_id": item.get("assignment_id", ""),
                    "execution_id": item.get("execution_id", ""),
                    "checklist_ids": list(item.get("checklist_ids") or []),
                    "requested_checklist_ids": list(
                        item.get("requested_checklist_ids") or []
                    ),
                    "inferred_checklist_ids": list(
                        item.get("inferred_checklist_ids") or []
                    ),
                    "changed_paths": list(
                        item.get("observed_changed_paths") or []
                    )[:40],
                    "elapsed_ms": int(item.get("elapsed_ms") or 0),
                    "role": str(item.get("role") or "")[:80],
                    "profile": str(item.get("profile") or "")[:160],
                    "endpoint": {
                        "port": int(_mapping(item.get("endpoint")).get("port") or 0),
                        "model": str(
                            _mapping(item.get("endpoint")).get("model") or ""
                        )[:512],
                        "harness": str(
                            _mapping(item.get("endpoint")).get("harness") or ""
                        )[:80],
                    },
                    "structured": bool(
                        _mapping(item.get("completion_receipt")).get("structured")
                    ),
                }
                for item in (record.get("helper_receipts") or [])[-8:]
                if isinstance(item, dict)
            ],
        },
        "pending_steering": [
            {
                "sequence": int(item.get("sequence") or 0),
                "at": str(item.get("at") or "")[:80],
                "actor": str(item.get("actor") or "")[:80],
                "message_excerpt": str(item.get("message") or "")[:500],
            }
            for item in pending_steering[-8:]
        ],
        "pending_steering_count": len(pending_steering),
        "advisory_backlog": [
            {
                "advisory_id": str(item.get("advisory_id") or ""),
                "status": str(item.get("status") or ""),
                "task": {
                    "text": str(
                        _mapping(item.get("task")).get("text") or ""
                    )[:500],
                    "priority": str(
                        _mapping(item.get("task")).get("priority") or ""
                    )[:40],
                },
            }
            for item in record.get("advisory_backlog") or []
            if isinstance(item, dict) and item.get("status") == "proposed"
        ][:20],
        "creative_promoted_count": max(
            0, int(record.get("creative_promoted_count") or 0)
        ),
        "contract_validation_errors": [
            str(value)[:500]
            for value in (record.get("contract_validation_errors") or [])[:32]
            if str(value).strip()
        ],
        "active_repair_item_ids": [
            str(value)[:80]
            for value in (record.get("active_repair_item_ids") or [])[:40]
            if str(value).strip()
        ],
        "blocked_from_state": str(record.get("blocked_from_state") or "")[:40],
        "events": [
            {
                "at": str(item.get("at") or "")[:80],
                "type": "blocked",
                "reason": str(item.get("reason") or "")[:500],
            }
            for item in (record.get("events") or [])
            if isinstance(item, dict) and item.get("type") == "blocked"
        ][-1:],
        "completion": deepcopy(record.get("completion") or {}),
        "created_at": record.get("created_at", ""),
        "updated_at": record.get("updated_at", ""),
        "detail": "compact",
        "full_status_available": False,
        "bounded_diagnostic_status_available": True,
        "finished_item_detail": (
            "Request exact item_ids to read complete finished task contracts and evidence"
        ),
    }


def bounded_diagnostic_status(record_or_id, *, item_ids: object = None) -> dict:
    """Return diagnostic operation state without exposing the raw durable record.

    ``detail=full`` is retained at the tool boundary for compatibility, but a
    raw record can contain many bounded helper receipts and still be megabytes
    in aggregate.  Diagnostics therefore build on the compact status view and
    add the authoritative derived summary.  The durable record is unchanged;
    callers that need one finished task's evidence should request its exact id.
    """
    record = (
        get(record_or_id)
        if isinstance(record_or_id, str)
        else deepcopy(record_or_id)
    )
    public = compact_status(record, item_ids=item_ids)
    public.update({
        "detail": "bounded_full",
        "raw_record_omitted": True,
        "authoritative_summary": authoritative_summary(record),
        "diagnostic_counts": {
            "events": len(record.get("events") or []),
            "reports": len(record.get("reports") or []),
            "helper_receipts": len(record.get("helper_receipts") or []),
            "steering": len(record.get("steering") or []),
        },
    })
    return public


def authoritative_summary(record_or_id) -> dict:
    """Generate the single machine-readable status view for an operation.

    This view is derived from durable state on every read.  Notes, chat text,
    browser captures, and workspace reports are exploratory unless a current
    checklist item or reviewer report cites them as evidence.
    """
    record = get(record_or_id) if isinstance(record_or_id, str) else deepcopy(record_or_id)
    checklist = list(record.get("contract", {}).get("checklist", []))
    counts = {
        status: sum(1 for item in checklist if item.get("status") == status)
        for status in ("pending", "passed", "waived", "blocked")
    }
    reviews = review_summary(record)
    phase_gates = phase_gate_summary(record)
    repair_barrier = repair_barrier_summary(record)
    state = str(record.get("state") or "")
    if state in {"running", "repairing"}:
        next_action = (
            "begin a fresh phase review before dispatching later planned waves"
            if phase_gates.get("must_review_before_more_work") else
            "complete the next dependency-ready checklist wave"
        )
    elif state == "reviewing":
        if reviews.get("can_complete"):
            incomplete = any(
                item.get("status") not in {"passed", "waived"}
                for item in checklist
            )
            next_action = (
                "continue planned work in a fresh orchestrator turn"
                if incomplete else
                "approve completion in a fresh orchestrator turn"
            )
        else:
            next_action = (
                "resolve current review findings or collect the remaining committee reports"
            )
    elif state == "planning":
        next_action = "finish the contract and wait for explicit operator start"
    elif state in {"paused", "blocked"}:
        next_action = "wait for operator steering or resume authority"
    else:
        next_action = "no further managed-operation action"
    return {
        "authority": "managed_operation_durable_state",
        "operation_id": record.get("operation_id", ""),
        "workspace_root": record.get("workspace_root", ""),
        "workspace_provenance": _compact_workspace_provenance(
            record.get("workspace_provenance")
        ),
        "git_publication_manifests": _compact_git_publication_manifests(
            record.get("git_publication_manifests")
        ),
        "git_checkpoint_receipts": _compact_git_checkpoint_receipts(
            record.get("git_checkpoint_receipts")
        ),
        "state": state,
        "execution_authorized": bool(record.get("execution_authorized")),
        "contract_version": int(record.get("contract_version", 0)),
        "contract_hash": record.get("contract_hash", ""),
        "checklist_counts": counts,
        "checklist_total": len(checklist),
        "review": reviews,
        "phase_gates": phase_gates,
        "repair_barrier": repair_barrier,
        "repair_round": int(record.get("repair_round", 0)),
        "helper_receipt_count": len(record.get("helper_receipts") or []),
        "supervisor": _supervisor(record),
        "next_action": next_action,
        "evidence_rule": (
            "Only evidence stored on current checklist items and current-contract "
            "review reports is authoritative; other captures and reports are exploratory."
        ),
        "updated_at": record.get("updated_at", ""),
    }


def compaction_summary(record_or_id) -> str:
    """Return compact deterministic context for a managed chat session.

    Active task contracts are injected independently on every managed turn.
    Finished evidence remains durable and is fetched by exact item id when
    needed, so chat compaction does not duplicate the historical ledger.
    """
    record = get(record_or_id) if isinstance(record_or_id, str) else deepcopy(record_or_id)
    contract = record.get("contract", {})
    checklist = list(contract.get("checklist", []))
    lines = [
        "Durable managed-operation state is authoritative; use managed_operation_status for the full contract.",
        f"operation_id: {record.get('operation_id', '')}",
        f"workspace_root: {record.get('workspace_root', '')}",
        f"state: {record.get('state', '')}",
        f"contract_version: {record.get('contract_version', 0)}",
        f"contract_hash: {record.get('contract_hash', '')}",
        f"objective: {contract.get('objective') or record.get('objective', '')}",
        "supervisor: " + _canonical({
            key: _supervisor(record).get(key)
            for key in (
                "enabled", "status", "budget_epoch", "turn_count",
                "lifetime_turn_count", "no_progress_turns", "error_turns",
                "wake_reason",
            )
        }),
    ]
    for key in ("constraints", "non_goals", "decisions"):
        values = [str(value).strip() for value in contract.get(key, []) if str(value).strip()]
        if values:
            lines.append(f"{key}: " + " | ".join(values))
    for status in ("passed", "waived"):
        selected = [item for item in checklist if item.get("status") == status]
        if selected:
            lines.append(
                f"{status}_item_ids: "
                + ", ".join(str(item.get("id") or "") for item in selected)
            )
    blocked = [item for item in checklist if item.get("status") == "blocked"]
    if blocked:
        lines.append("blocked_items:")
        for item in blocked:
            evidence = str(item.get("evidence") or "").replace("\n", " ").strip()
            if len(evidence) > 500:
                evidence = evidence[:497] + "..."
            lines.append(
                f"- {item.get('id', '')}: {item.get('text', '')}"
                + (f" — {evidence}" if evidence else "")
            )
    pending = [item for item in checklist if item.get("status") == "pending"]
    if pending:
        lines.append(
            "pending_items: "
            + ", ".join(str(item.get("id") or "") for item in pending)
        )
    reviews = review_summary(record)
    phase_gates = phase_gate_summary(record)
    lines.append(
        "review_state: "
        + _canonical({
            "review_round": reviews.get("review_round", 0),
            "report_count": reviews.get("report_count", 0),
            "can_complete": reviews.get("can_complete", False),
        })
    )
    lines.append("phase_gates: " + _canonical(phase_gates))
    return "\n".join(lines)


def approve_completion(operation_id: str, *, actor: str, summary: str = "") -> dict:
    if str(actor).strip().lower() not in {"orchestrator", "owner_orchestrator"}:
        raise ManagedOperationError("Only the owning orchestrator may approve successful completion")
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        if record["state"] != "reviewing":
            raise ManagedOperationError("Completion may only be approved from review")
        checklist = record.get("contract", {}).get("checklist", [])
        incomplete = [item["id"] for item in checklist if item.get("status") not in {"passed", "waived"}]
        if incomplete:
            raise ManagedOperationError("Checklist is not complete: " + ", ".join(incomplete[:12]))
        reviews = review_summary(record)
        if not reviews["can_complete"]:
            raise ManagedOperationError(
                "The current reviewer committee has not unanimously passed with no blocking findings and an exhausted material backlog"
            )
        steering_block = _steering_blocks_completion(record)
        if steering_block:
            raise ManagedOperationError(steering_block)
        now = _now()
        active_gate_ids = [
            str(item_id)
            for item_id in record.get("active_review_gate_ids", [])
            if str(item_id)
        ]
        if active_gate_ids:
            reviewed_gate_ids = list(record.get("reviewed_gate_ids", []))
            for item_id in active_gate_ids:
                if item_id not in reviewed_gate_ids:
                    reviewed_gate_ids.append(item_id)
            record["reviewed_gate_ids"] = reviewed_gate_ids
            record.setdefault("phase_review_history", []).append({
                "at": now,
                "review_round": int(record.get("review_round", 0)),
                "contract_version": int(record.get("contract_version", 0)),
                "gate_ids": active_gate_ids,
                "report_count": int(reviews.get("report_count", 0)),
                "distinct_model_count": int(
                    reviews.get("distinct_model_count", 0)
                ),
            })
            record["phase_review_history"] = record["phase_review_history"][-100:]
            record["active_review_gate_ids"] = []
            record["events"].append({
                "at": now,
                "type": "phase_review_passed",
                "actor": "orchestrator",
                "gate_ids": active_gate_ids,
                "review_round": int(record.get("review_round", 0)),
                "reason": "Final committee approved completion",
            })
        record["state"] = "completed"
        record["execution_authorized"] = False
        record["active_repair_item_ids"] = []
        completion_summary = " ".join(str(summary or "").split())[:12000]
        record["completion"] = {
            "approved": True,
            "approved_at": now,
            "approved_by": "orchestrator",
            "summary": completion_summary,
        }
        supervisor = _supervisor(record)
        active_turn_lease = bool(
            supervisor.get("current_turn_id")
            and supervisor.get("status") == "running"
        )
        # Publish the terminal summary atomically with completion.  When this
        # call is inside a supervised native turn, retain its lease until the
        # outer conductor records the normal turn-finished event.  Clearing it
        # here made that finalizer stale, left the preceding review message in
        # chat, and hid the authoritative completion answer from the operator.
        supervisor["last_finished_at"] = now
        supervisor["last_turn_summary"] = (
            completion_summary or "Managed operation completed."
        )
        if not active_turn_lease:
            _close_active_supervisor_turn(
                supervisor, ended_at=_parse_time(now),
            )
            supervisor["current_turn_id"] = ""
            supervisor["controller_id"] = ""
        supervisor["enabled"] = False
        supervisor["status"] = "completed"
        record["supervisor"] = supervisor
        record["events"].append({"at": now, "type": "completed", "actor": "orchestrator"})
        return _save(record)


def _durable_image_artifact_is_valid(value: object) -> bool:
    """Verify one server-owned image receipt against its durable bytes."""
    if not isinstance(value, dict):
        return False
    path_text = str(value.get("path") or "").strip()
    digest_text = str(value.get("sha256") or "").strip().lower()
    content_type = str(value.get("content_type") or "").strip().lower()
    artifact_format = str(value.get("format") or "").strip().lower()
    try:
        byte_size = int(value.get("byte_size") or 0)
    except (TypeError, ValueError):
        return False
    if (
        not path_text
        or not re.fullmatch(r"[a-f0-9]{64}", digest_text)
        or byte_size <= 0
        or not (
            content_type.startswith("image/") or artifact_format == "image"
        )
    ):
        return False
    path = Path(path_text)
    try:
        if path.is_symlink():
            return False
        resolved = path.resolve(strict=True)
        resolved.relative_to(_DURABLE_ARTIFACT_ROOT.resolve(strict=True))
        if (
            not resolved.is_file()
            or resolved.suffix.lower()
            not in {".png", ".jpg", ".jpeg", ".webp"}
            or int(resolved.stat().st_size) != byte_size
        ):
            return False
        digest = hashlib.sha256()
        with resolved.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest() == digest_text
    except (OSError, RuntimeError, ValueError):
        return False


def _receipt_pass_block_reason(record: dict, item_id: str) -> str:
    """Reject completion that contradicts required TQ-observed evidence.

    Active repair work and every explicit verification gate are durable trust
    boundaries. A model-authored summary or reported exit code is not enough
    to pass either one. Each required evidence class must have a current-
    contract receipt explicitly bound to the checklist item. This deliberately
    permits an exact verifier and a read-only vision specialist to contribute
    complementary receipts while preserving independent server attribution.
    """
    active = {
        str(value) for value in record.get("active_repair_item_ids") or []
    }
    checklist_item = next((
        item for item in record.get("contract", {}).get("checklist", [])
        if str(item.get("id") or "") == item_id
    ), None)
    verification_gate = bool(
        isinstance(checklist_item, dict)
        and checklist_item.get("verification_gate")
    )
    required_artifact_kinds = (
        list(checklist_item.get("required_artifact_kinds") or [])
        if isinstance(checklist_item, dict) else []
    )
    required_image_viewport = (
        dict(checklist_item.get("required_image_viewport") or {})
        if isinstance(checklist_item, dict) else {}
    )
    required_tools = (
        list(checklist_item.get("required_tools") or [])
        if isinstance(checklist_item, dict) else []
    )
    strict_receipt = item_id in active or verification_gate
    if not strict_receipt and not required_artifact_kinds and not required_tools:
        return ""

    # A local initial commit is performed by a narrow server gateway because
    # native worker mirrors intentionally exclude ``.git``.  Its durable
    # receipt can prove both the checkpoint item and exact, dependency-linked
    # Git verification gates without inventing a model-authored helper receipt
    # or attempting Git commands inside a source-only scratch mirror.
    if verification_gate and not required_artifact_kinds and not required_tools:
        checklist = {
            str(value.get("id") or ""): value
            for value in record.get("contract", {}).get("checklist", [])
            if isinstance(value, dict) and str(value.get("id") or "").strip()
        }

        def _depends_on(candidate_id: str, ancestor_id: str, seen=None) -> bool:
            if candidate_id == ancestor_id:
                return True
            visited = set(seen or ())
            if candidate_id in visited:
                return False
            visited.add(candidate_id)
            candidate = checklist.get(candidate_id) or {}
            return any(
                _depends_on(str(dependency), ancestor_id, visited)
                for dependency in candidate.get("dependencies") or []
                if str(dependency or "").strip()
            )

        required_commands = effective_required_verification_commands(
            checklist_item
        )
        for checkpoint in reversed(record.get("git_checkpoint_receipts") or []):
            if not isinstance(checkpoint, dict):
                continue
            checkpoint_item_id = str(
                checkpoint.get("checklist_item_id") or ""
            ).strip()
            if (
                not checkpoint_item_id
                or str(checkpoint.get("contract_hash") or "")
                != str(record.get("contract_hash") or "")
                or not _depends_on(item_id, checkpoint_item_id)
            ):
                continue
            if isinstance(checklist_item, dict) and checklist_item.get("stale"):
                try:
                    if _parse_time(checkpoint.get("recorded_at")) <= _parse_time(
                        checklist_item.get("stale_at")
                    ):
                        continue
                except (TypeError, ValueError):
                    continue
            checks = [
                value for value in checkpoint.get("verification") or []
                if isinstance(value, dict)
                and str(value.get("status") or "").lower() == "passed"
                and value.get("server_observed") is True
                and int(value.get("exit_code", -1)) == 0
            ]
            if item_id == checkpoint_item_id and not required_commands:
                return ""
            if required_commands and all(
                any(
                    _verification_command_satisfies(
                        check.get("command"), required_command,
                    )
                    for check in checks
                )
                for required_command in required_commands
            ):
                return ""

    receipt_index_by_id, _ = _latest_bound_helper_receipt_indexes(record)
    all_receipts = [
        receipt for receipt in record.get("helper_receipts") or []
        if isinstance(receipt, dict)
        and _receipt_is_bound_to_item(receipt, item_id)
        and str(receipt.get("role") or "").strip().lower()
        not in {"reviewer", "operator"}
    ]
    if not all_receipts:
        publication_receipts = [
            receipt for receipt in record.get("git_publication_receipts") or []
            if isinstance(receipt, dict)
            and str(receipt.get("checklist_item_id") or "") == item_id
            and int(receipt.get("contract_version") or 0)
            == int(record.get("contract_version") or 0)
            and str(receipt.get("contract_hash") or "")
            == str(record.get("contract_hash") or "")
        ]
        if publication_receipts:
            latest = publication_receipts[-1]
            manifest_id = str(
                latest.get("publication_manifest_id") or ""
            )
            commit_sha = str(latest.get("commit_sha") or "")
            matching = [
                receipt for receipt in publication_receipts
                if str(receipt.get("publication_manifest_id") or "")
                == manifest_id
                and str(receipt.get("commit_sha") or "") == commit_sha
            ]
            required_actions = {
                str(action or "").strip().lower()
                for action in latest.get("required_actions") or []
                if str(action or "").strip()
            }
            observed_actions = {
                str(receipt.get("action") or "").strip().lower()
                for receipt in matching
            }
            missing_actions = sorted(required_actions - observed_actions)
            if not missing_actions:
                return ""
            return (
                "The publication item is missing server-observed action(s): "
                + ", ".join(missing_actions)
            )
        return (
            "The artifact gate has no receipt explicitly assigned to this "
            "checklist item"
            if required_artifact_kinds else
            "The verification gate has no receipt explicitly assigned to "
            "this checklist item"
            if verification_gate else
            "The active repair has no receipt explicitly assigned to this "
            "checklist item"
        )
    current_receipts = [
        receipt for receipt in all_receipts
        if receipt_matches_current_item_contract(record, receipt, item_id)
    ]
    if not current_receipts:
        receipt_contract_version = int(all_receipts[-1].get("contract_version") or 0)
        current_contract_version = int(record.get("contract_version") or 0)
        return (
            "The latest assigned receipt predates the current contract "
            f"version ({receipt_contract_version} != "
            f"{current_contract_version}); fresh evidence is required"
        )

    # A passing verification receipt stops being authoritative when a later
    # worker changes one of the gate's watched paths.  The durable item keeps
    # the exact receipt that made it stale, so accept only explicitly bound
    # evidence recorded after that change.
    if isinstance(checklist_item, dict) and bool(checklist_item.get("stale")):
        current_receipts = [
            receipt for receipt in current_receipts
            if _receipt_after_stale_boundary(
                checklist_item, receipt, receipt_index_by_id,
            )
        ]
        stale_execution_id = str(
            checklist_item.get("stale_by_receipt") or ""
        ).strip()
        has_reopen_floor = isinstance(
            checklist_item.get("stale_receipt_floor"), int
        )
        if (
            stale_execution_id
            and stale_execution_id not in receipt_index_by_id
        ) or (not stale_execution_id and not has_reopen_floor):
            return (
                "The checklist item is stale but its invalidating receipt "
                "cannot be resolved; fresh evidence is required"
            )
        if not current_receipts:
            return (
                "The latest assigned receipt predates the change that made "
                "this checklist item stale; fresh evidence is required"
            )

    def _completion(receipt: dict) -> dict:
        value = receipt.get("completion_receipt")
        return value if isinstance(value, dict) else {}

    def _delta(receipt: dict) -> dict:
        value = receipt.get("workspace_delta")
        return value if isinstance(value, dict) else {}

    def _tools(receipt: dict) -> set[str]:
        value = receipt.get("runtime")
        value = value if isinstance(value, dict) else {}
        return {
            _canonical_tq_tool_name(tool)
            for tool in value.get("tools_used") or []
            if _canonical_tq_tool_name(tool)
        }

    verification_receipts = []
    for receipt in reversed(current_receipts):
        completion = _completion(receipt)
        verification = [
            value for value in completion.get("verification") or []
            if isinstance(value, dict)
        ]
        if verification:
            verification_receipts.append(receipt)
    verification_receipt = (
        verification_receipts[0] if verification_receipts else None
    )
    artifact_receipt = next((
        receipt for receipt in reversed(current_receipts)
        if any(
            isinstance(value, dict)
            for value in _completion(receipt).get("artifacts") or []
        )
    ), None)

    selected_receipts: list[dict] = []
    if verification_gate:
        if verification_receipt is None:
            return "The verification gate has no current observed checks"
        required_commands = effective_required_verification_commands(
            checklist_item
        )
        if required_commands:
            missing_commands = []
            for required_command in required_commands:
                matching_receipt = None
                for receipt in verification_receipts:
                    completion = _completion(receipt)
                    verification = [
                        value
                        for value in completion.get("verification") or []
                        if isinstance(value, dict)
                    ]
                    if any(
                        _verification_command_satisfies(
                            value.get("command"), required_command,
                        )
                        for value in verification
                        if str(value.get("command") or "").strip()
                    ):
                        matching_receipt = receipt
                        break
                if matching_receipt is None:
                    missing_commands.append(required_command)
                else:
                    selected_receipts.append(matching_receipt)
            if missing_commands:
                return (
                    "The current verification receipts did not run the exact "
                    "locked command from the original contract: "
                    + missing_commands[0]
                )
        else:
            selected_receipts.append(verification_receipt)

    artifacts: list[dict] = []
    if required_artifact_kinds or required_image_viewport:
        if artifact_receipt is None:
            return "The artifact gate has no current artifact receipt"
        if bool(artifact_receipt.get("interrupted")):
            return "The latest artifact receipt is interrupted"
        selected_receipts.append(artifact_receipt)
        artifacts = [
            value for value in _completion(artifact_receipt).get("artifacts") or []
            if isinstance(value, dict)
        ]
    if (
        "image" in required_artifact_kinds
        and not any(_durable_image_artifact_is_valid(value) for value in artifacts)
    ):
        return (
            "The latest receipt contains no durable server-verified image "
            "artifact"
        )
    if required_image_viewport:
        expected_width = int(required_image_viewport.get("width") or 0)
        expected_height = int(required_image_viewport.get("height") or 0)
        matching_viewport = False
        for value in artifacts:
            if not _durable_image_artifact_is_valid(value):
                continue
            try:
                actual_width = int(value.get("viewport_width") or 0)
                actual_height = int(value.get("viewport_height") or 0)
            except (AttributeError, TypeError, ValueError):
                continue
            if (
                actual_width == expected_width
                and actual_height == expected_height
            ):
                matching_viewport = True
                break
        if not matching_viewport:
            return (
                "The latest receipt contains no server-observed image at the "
                f"required {expected_width}x{expected_height} viewport"
            )

    if required_tools:
        tool_receipt = artifact_receipt or verification_receipt
        if tool_receipt is None:
            tool_receipt = current_receipts[-1]
        tools_used = _tools(tool_receipt)
        missing_required_tools = [
            str(tool_name).strip()
            for tool_name in required_tools
            if _canonical_tq_tool_name(tool_name) not in tools_used
        ]
        if missing_required_tools:
            return (
                "The latest relevant receipt did not use required tool(s): "
                + ", ".join(missing_required_tools[:16])
            )
        selected_receipts.append(tool_receipt)

    if strict_receipt and not selected_receipts:
        selected_receipts.append(current_receipts[-1])
        completion = _completion(current_receipts[-1])
        if (
            bool(current_receipts[-1].get("interrupted"))
            or not bool(completion.get("structured"))
        ):
            return "The latest repair receipt is interrupted or unstructured"

    unique_selected = {
        str(receipt.get("execution_id") or id(receipt)): receipt
        for receipt in selected_receipts
    }.values()
    for receipt in unique_selected:
        delta = _delta(receipt)
        completion = _completion(receipt)
        verification = [
            value for value in completion.get("verification") or []
            if isinstance(value, dict)
        ]
        if any(
            str(value.get("status") or "").lower() != "passed"
            or not bool(value.get("server_observed"))
            for value in verification
        ):
            return "The latest repair receipt contains failed or unverified checks"
        if delta.get("reported_unobserved_paths"):
            return "A selected receipt reports paths TQ did not observe changing"
        if (
            _workspace_change_policy(record) == "read_only"
            and receipt.get("observed_changed_paths")
        ):
            return (
                "The read-only verification receipt observed workspace changes: "
                + ", ".join(receipt.get("observed_changed_paths")[:8])
            )
    return ""


def update_checklist(operation_id: str, item_id: str, status: str, *,
                     evidence: str = "", receipt_execution_id: str = "",
                     actor: str = "orchestrator") -> dict:
    status = str(status or "").lower()
    if status not in {"pending", "passed", "waived", "blocked"}:
        raise ManagedOperationError("Invalid checklist status")
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        actor_key = str(actor or "").strip().lower()
        receipt_execution_id = str(receipt_execution_id or "").strip()[:160]
        existing_item = next((
            item
            for item in record.get("contract", {}).get("checklist", [])
            if str(item.get("id") or "") == str(item_id or "")
        ), None)
        if status == "waived" and actor_key not in {"user", "operator"}:
            raise ManagedOperationError(
                "Only the operator can waive a required checklist item"
            )
        if (
            isinstance(existing_item, dict)
            and str(existing_item.get("status") or "") == "waived"
            and status != "waived"
            and actor_key not in {"user", "operator"}
        ):
            raise ManagedOperationError(
                "Only the operator can reopen an operator-waived checklist item"
            )
        active_review_gate_ids = {
            str(value) for value in record.get("active_review_gate_ids", [])
        }
        if (
            status not in {"passed", "waived"}
            and item_id in active_review_gate_ids
            and _workspace_change_policy(record) == "read_only"
        ):
            raise ManagedOperationError(
                "The reviewed gate belongs to a read-only contract and cannot "
                "be reopened as repair work; report the finding or ask the "
                "operator to authorize a new change operation"
            )
        reviews_before = (
            review_summary(record)
            if (
                status not in {"passed", "waived"}
                and record.get("state") == "reviewing"
                and actor_key in {"orchestrator", "owner_orchestrator"}
            )
            else None
        )
        existing_owner_repair_ids = {
            str(value)
            for value in (reviews_before or {}).get(
                "existing_owner_repair_item_ids", []
            )
            if str(value)
        }
        review_driven_repair = bool(
            reviews_before is not None
            and (
                item_id in active_review_gate_ids
                or item_id in existing_owner_repair_ids
            )
        )
        if review_driven_repair:
            block_reason = _review_repair_block_reason(record)
            if block_reason:
                raise ManagedOperationError(
                    "The reviewed gate cannot enter repair: " + block_reason
                )
        if status == "passed":
            unmet_dependencies = unsatisfied_checklist_dependencies(
                record, item_id,
            )
            if unmet_dependencies:
                raise ManagedOperationError(
                    "Checklist item cannot pass before its dependencies: "
                    + ", ".join(unmet_dependencies[:8])
                )
            block_reason = _receipt_pass_block_reason(record, item_id)
            if block_reason:
                raise ManagedOperationError(
                    f"Checklist item cannot pass: {block_reason}"
                )
        if (
            status == "pending"
            and actor_key in {"orchestrator", "owner_orchestrator"}
            and isinstance(existing_item, dict)
            and str(existing_item.get("status") or "") == "passed"
            and str(record.get("state") or "") in {"running", "repairing"}
            and bool(
                phase_gate_summary(record).get("must_review_before_more_work")
            )
            and not receipt_execution_id
        ):
            raise ManagedOperationError(
                "A completed phase gate is due for a fresh review. Begin that "
                "review instead of reopening passed work from prior committee "
                "evidence; bind a current helper receipt when new concrete "
                "execution evidence requires an immediate reopen."
            )
        reconciled_receipt = None
        if receipt_execution_id:
            for receipt in reversed(record.get("helper_receipts") or []):
                if (
                    isinstance(receipt, dict)
                    and str(receipt.get("execution_id") or "")
                    == receipt_execution_id
                ):
                    reconciled_receipt = receipt
                    break
            if not reconciled_receipt:
                raise ManagedOperationError(
                    "The checklist reconciliation receipt was not found"
                )
            if str(reconciled_receipt.get("role") or "").strip().lower() == "operator":
                raise ManagedOperationError(
                    "An operator workspace receipt admits fresh verification; "
                    "it is not implementation or verification evidence"
                )
            receipt_index_by_id, latest_receipt_index_by_item = (
                _latest_bound_helper_receipt_indexes(record)
            )
            item_by_id = {
                str(item.get("id") or ""): item
                for item in record.get("contract", {}).get("checklist", [])
                if str(item.get("id") or "").strip()
            }
            item_for_reconciliation = item_by_id.get(item_id)
            receipt_item_ids = {
                str(value)
                for value in [
                    *(reconciled_receipt.get("requested_checklist_ids") or []),
                    *(reconciled_receipt.get("checklist_ids") or []),
                ]
                if str(value).strip()
            }
            if item_id not in receipt_item_ids:
                raise ManagedOperationError(
                    "The checklist reconciliation receipt is not bound to this item"
                )
            if not _receipt_is_latest_for_item(
                record, reconciled_receipt, item_id,
                receipt_index_by_id, latest_receipt_index_by_item,
            ):
                latest_verification_receipt = (
                    _latest_bound_verification_receipt_for_item(record, item_id)
                )
                latest_verification_id = str(
                    latest_verification_receipt.get("execution_id") or ""
                ).strip() if latest_verification_receipt else ""
                if (
                    status != "passed"
                    or latest_verification_id
                    != str(reconciled_receipt.get("execution_id") or "").strip()
                ):
                    raise ManagedOperationError(
                        "The checklist reconciliation receipt was superseded by "
                        "newer evidence for this item"
                    )
            if (
                isinstance(item_for_reconciliation, dict)
                and not _receipt_after_stale_boundary(
                    item_for_reconciliation,
                    reconciled_receipt,
                    receipt_index_by_id,
                )
            ):
                raise ManagedOperationError(
                    "The checklist reconciliation receipt predates the "
                    "receipt that invalidated this item"
                )
            if not receipt_matches_current_item_contract(
                record, reconciled_receipt, item_id,
            ):
                raise ManagedOperationError(
                    "The checklist reconciliation receipt belongs to an older "
                    "version of this task contract"
                )
        evidence_text = str(evidence or "")[:8000]
        review_context_active = bool(
            record.get("state") == "reviewing"
            or (
                record.get("state") == "paused"
                and record.get("paused_from_state") == "reviewing"
            )
        )
        review_report_count = (
            int(review_summary(record).get("report_count", 0))
            if review_context_active
            else 0
        )
        review_evidence_changed = False
        reopened_passed_item = False
        operator_reasserted_stale_item = False
        found = False
        for item in record.get("contract", {}).get("checklist", []):
            if item.get("id") == item_id:
                prior_status = str(item.get("status") or "pending")
                prior_evidence = str(item.get("evidence") or "")[:8000]
                reopened_passed_item = (
                    prior_status == "passed" and status == "pending"
                )
                operator_reasserted_stale_item = bool(
                    prior_status == "pending"
                    and status == "pending"
                    and actor_key in {"user", "operator"}
                    and bool(item.get("stale"))
                    and evidence_text
                    and evidence_text != prior_evidence
                )
                review_evidence_changed = (
                    prior_status != status
                    or str(item.get("evidence") or "") != evidence_text
                )
                item["status"] = status
                item["evidence"] = evidence_text
                if reopened_passed_item:
                    item["stale"] = True
                    item["stale_at"] = _now()
                    item["stale_reason"] = (
                        evidence_text
                        or "New in-scope evidence requires repair of this "
                        "previously passed item."
                    )[:2000]
                    item["stale_by_receipt"] = ""
                    item["stale_receipt_floor"] = (
                        len(record.get("helper_receipts") or []) - 1
                    )
                    item["stale_paths"] = []
                    item["stale_evidence"] = prior_evidence
                elif operator_reasserted_stale_item:
                    # An operator can correct the course again after a worker
                    # or verifier addressed the wrong defect. Establish a new
                    # receipt floor without rewriting the accepted task
                    # contract; only later work may satisfy this correction.
                    item["stale_at"] = _now()
                    item["stale_reason"] = evidence_text[:2000]
                    item["stale_by_receipt"] = ""
                    item["stale_receipt_floor"] = (
                        len(record.get("helper_receipts") or []) - 1
                    )
                    item["stale_paths"] = []
                    item["stale_evidence"] = prior_evidence
                elif status in {"passed", "waived"}:
                    item["stale"] = False
                    item["stale_at"] = ""
                    item["stale_reason"] = ""
                    item["stale_by_receipt"] = ""
                    item["stale_receipt_floor"] = -1
                    item["stale_paths"] = []
                if status in {"passed", "waived"}:
                    item["stale_evidence"] = ""
                found = True
                break
        if not found:
            raise ManagedOperationError("Checklist item not found")
        if reconciled_receipt is not None:
            reconciled_item_ids = list(dict.fromkeys([
                *(
                    str(value)
                    for value in reconciled_receipt.get("reconciled_item_ids") or []
                    if str(value).strip()
                ),
                item_id,
            ]))[:40]
            reconciled_receipt["reconciled_item_ids"] = reconciled_item_ids
            reconciled_receipt["reconciled_at"] = _now()
        if (
            review_context_active
            and status in {"passed", "waived"}
            and review_report_count > 0
            and review_evidence_changed
        ):
            prior_round = int(record.get("review_round", 0))
            record["review_round"] = prior_round + 1
            record["events"].append({
                "at": _now(),
                "type": "review_evidence_revised",
                "actor": str(actor)[:80],
                "item_id": item_id,
                "prior_review_round": prior_round,
                "review_round": record["review_round"],
                "invalidated_report_count": review_report_count,
            })
        if status not in {"passed", "waived"}:
            was_active_review_gate = item_id in active_review_gate_ids
            record["reviewed_gate_ids"] = [
                value for value in record.get("reviewed_gate_ids", [])
                if value != item_id
            ]
            if review_driven_repair:
                _begin_repair(
                    record,
                    reviews=reviews_before,
                    reviewed_contract_version=int(
                        record.get("contract_version", 0)
                    ),
                    repair_item_ids=[item_id],
                )
            elif was_active_review_gate:
                record["active_review_gate_ids"] = [
                    value
                    for value in record.get("active_review_gate_ids", [])
                    if value != item_id
                ]
                active_repairs = [
                    str(value)
                    for value in record.get("active_repair_item_ids") or []
                    if str(value)
                ]
                if item_id not in active_repairs:
                    active_repairs.append(item_id)
                record["active_repair_item_ids"] = active_repairs
                if record.get("state") == "reviewing":
                    record["state"] = "repairing"
                    record["execution_authorized"] = True
            if (
                record.get("state") == "paused"
                and record.get("paused_from_state") == "reviewing"
                and was_active_review_gate
            ):
                # Preserve the operator's pause while ensuring Resume returns
                # to executable work instead of an invalidated review whose
                # gate is no longer passed.
                record["paused_from_state"] = "repairing"
        if reopened_passed_item:
            if record.get("state") == "repairing":
                active_repairs = [
                    str(value)
                    for value in record.get("active_repair_item_ids") or []
                    if str(value)
                ]
                if item_id not in active_repairs:
                    active_repairs.append(item_id)
                record["active_repair_item_ids"] = active_repairs
            record["events"].append({
                "at": _now(),
                "type": "checklist_reopened",
                "actor": str(actor)[:80],
                "item_id": item_id,
                "reason": evidence_text[:2000],
            })
        elif operator_reasserted_stale_item:
            record["events"].append({
                "at": _now(),
                "type": "checklist_stale_reasserted",
                "actor": str(actor)[:80],
                "item_id": item_id,
                "reason": evidence_text[:2000],
            })
        record["contract_hash"] = _contract_hash(record["contract"])
        record["events"].append({"at": _now(), "type": "checklist_updated", "actor": str(actor)[:80], "item_id": item_id, "status": status})
        if reconciled_receipt is not None:
            record["events"].append({
                "at": _now(),
                "type": "helper_receipt_reconciled",
                "actor": str(actor)[:80],
                "item_id": item_id,
                "execution_id": receipt_execution_id,
            })
        checklist = record.get("contract", {}).get("checklist", [])
        if (
            status == "blocked"
            and record.get("state") in {"running", "repairing"}
            and not any(item.get("status") == "pending" for item in checklist)
            and any(item.get("status") == "blocked" for item in checklist)
        ):
            now = _now()
            record["blocked_from_state"] = record["state"]
            record["state"] = "blocked"
            record["execution_authorized"] = False
            supervisor = _supervisor(record)
            _close_active_supervisor_turn(
                supervisor, ended_at=_parse_time(now),
            )
            supervisor["enabled"] = False
            supervisor["status"] = "blocked"
            supervisor["current_turn_id"] = ""
            supervisor["controller_id"] = ""
            record["supervisor"] = supervisor
            record["events"].append({
                "at": now,
                "type": "blocked",
                "actor": str(actor)[:80],
                "reason": (
                    "No dependency-ready pending checklist work remains; "
                    "one or more checklist items are blocked"
                ),
            })
        return _save(record)


def append_checklist_items(operation_id: str, items, *, actor: str = "orchestrator",
                           rationale: str = "", enter_repair: bool = False) -> dict:
    if str(actor or "").strip().lower() not in {"orchestrator", "owner_orchestrator"}:
        raise ManagedOperationError("Only the owning orchestrator may expand the active checklist")
    normalized = _normalize_checklist(items)
    if not normalized:
        raise ManagedOperationError("At least one checklist item is required")
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        if record.get("state") in TERMINAL_STATES | {"stopping"}:
            raise ManagedOperationError("A terminal or stopping operation cannot expand its checklist")
        if _workspace_change_policy(record) == "read_only" and enter_repair:
            raise ManagedOperationError(
                "The durable contract is read-only; repair entry is forbidden"
            )
        if (
            record.get("state") == "reviewing"
            and not enter_repair
            and not review_summary(record).get("can_complete")
        ):
            raise ManagedOperationError(
                "Checklist expansion during review must set enter_repair=true "
                "so accepted work enters the repair barrier atomically; do not "
                "invalidate the current committee and launch another review"
            )
        reviews_before = None
        reviewed_contract_version = None
        if enter_repair:
            adjudication = str(rationale or "").strip()
            if not adjudication:
                raise ManagedOperationError(
                    "Atomic repair entry requires a non-empty scope "
                    "adjudication rationale from the owning orchestrator"
                )
            if record.get("state") != "reviewing":
                raise ManagedOperationError(
                    "Atomic checklist repair entry is allowed only during review"
                )
            reviews_before = review_summary(record)
            reviewed_contract_version = int(record.get("contract_version", 0))
            if (
                int(reviews_before.get("report_count", 0))
                < int(reviews_before.get("minimum_reviewers", 1))
                or not (
                    reviews_before.get("blocking_findings")
                    or reviews_before.get("suggested_tasks")
                )
            ):
                raise ManagedOperationError(
                    "Atomic repair entry requires a complete current committee "
                    "with actionable findings"
                )
        checklist = record.get("contract", {}).setdefault("checklist", [])
        if record.get("contract", {}).get("require_task_contracts"):
            incomplete = _incomplete_task_contract_ids(normalized)
            if incomplete:
                raise ManagedOperationError(
                    "Execution task contracts are incomplete; appended items "
                    "require acceptance_criteria, owned_paths, rationale, and "
                    "wave: " + _format_incomplete_task_contracts(normalized)
                )
        if len(checklist) + len(normalized) > 200:
            raise ManagedOperationError("The expanded checklist would exceed 200 items")
        existing_ids = {str(item.get("id") or "") for item in checklist}
        existing_text = {
            re.sub(r"\s+", " ", str(item.get("text") or "")).strip().lower()
            for item in checklist
        }
        # Read-only inspection slices can deliberately observe the same file;
        # no writer race exists under that durable policy. Writable operations
        # retain strict non-overlapping ownership.
        active_overlapping = (
            []
            if _workspace_change_policy(record) == "read_only"
            else _active_owned_path_overlap(checklist, normalized)
        )
        if active_overlapping:
            raise ManagedOperationError(
                "New checklist items cannot claim a path already owned by an "
                "unfinished item; update or refine that existing owner instead "
                "of appending a competing task: "
                + ", ".join(active_overlapping[:8])
            )
        if (
            record.get("state") in {"running", "repairing"}
            and not enter_repair
        ):
            overlapping = _passed_owned_path_overlap(checklist, normalized)
            if overlapping:
                raise ManagedOperationError(
                    "While running, new checklist items cannot own a path "
                    "already completed by a passed item; reopen the existing "
                    "owning item with managed_operation_update_checklist "
                    "status=pending and concrete evidence instead of appending "
                    "a twin writer: " + ", ".join(overlapping[:8])
                )
        added = []
        for item in normalized:
            text_key = re.sub(r"\s+", " ", item["text"]).strip().lower()
            if text_key in existing_text:
                continue
            if item["id"] in existing_ids:
                raise ManagedOperationError(f"Checklist id already exists: {item['id']}")
            item["status"] = "pending"
            item["evidence"] = ""
            checklist.append(item)
            added.append(item["id"])
            existing_ids.add(item["id"])
            existing_text.add(text_key)
        if not added:
            raise ManagedOperationError("All proposed checklist tasks already exist")
        _validate_checklist_dependencies(checklist)
        record["contract_version"] = int(record.get("contract_version", 0)) + 1
        record["contract_hash"] = _contract_hash(record["contract"])
        record["completion"] = {"approved": False, "approved_at": None, "summary": ""}
        convergence = record.setdefault("convergence", {})
        convergence["last_repair_signature"] = ""
        convergence["stagnant_rounds"] = 0
        record["events"].append({
            "at": _now(),
            "type": "checklist_expanded",
            "actor": "orchestrator",
            "item_ids": added,
            "rationale": str(rationale or "")[:4000],
        })
        if record.get("state") == "repairing" and record.get(
            "active_repair_item_ids"
        ):
            active = [
                str(item_id)
                for item_id in record.get("active_repair_item_ids") or []
                if str(item_id)
            ]
            extended = []
            for item_id in added:
                if item_id not in active:
                    active.append(item_id)
                    extended.append(item_id)
            record["active_repair_item_ids"] = active
            if extended:
                record["events"].append({
                    "at": _now(),
                    "type": "repair_barrier_extended",
                    "actor": "orchestrator",
                    "item_ids": extended,
                    "reason": "accepted checklist expansion during active repair",
                })
        if enter_repair:
            _begin_repair(
                record,
                reviews=reviews_before,
                reviewed_contract_version=reviewed_contract_version,
                repair_item_ids=added,
            )
            record["events"].append({
                "at": _now(),
                "type": "repair_started",
                "actor": "orchestrator",
                "item_ids": list(added),
                "reason": "accepted review tasks atomically entered repair",
            })
            supervisor = _supervisor(record)
            if supervisor.get("enabled"):
                supervisor["wake_reason"] = "repair_started"
                if supervisor.get("current_turn_id"):
                    supervisor["status"] = "running"
                else:
                    supervisor["status"] = "scheduled"
                    supervisor["next_turn_not_before"] = _now()
            record["supervisor"] = supervisor
        return _save(record)


def accept_review_tasks(operation_id: str, task_ids, *,
                        actor: str = "orchestrator",
                        scope_adjudication_rationale: str = "") -> dict:
    """Accept exact current-committee suggestions and enter repair atomically.

    Reviewer suggestions are already normalized and stored durably. Requiring
    the owning model to reconstruct those task objects made review-to-repair
    transitions unnecessarily fragile. This narrow operation lets the owner
    select suggestions by id while the server copies their canonical task
    contracts and supplies the repair wave when a reviewer omitted it.
    """
    actor_key = str(actor or "").strip().lower()
    if actor_key not in {"orchestrator", "owner_orchestrator"}:
        raise ManagedOperationError(
            "Only the owning orchestrator may accept review tasks"
        )
    rationale = str(scope_adjudication_rationale or "").strip()
    if not rationale:
        raise ManagedOperationError(
            "scope_adjudication_rationale must be non-empty"
        )
    if not isinstance(task_ids, list) or not task_ids or len(task_ids) > 20:
        raise ManagedOperationError(
            "task_ids must be a non-empty list of at most 20 review task ids"
        )
    requested = []
    for value in task_ids:
        task_id = str(value or "").strip()[:80]
        if task_id and task_id not in requested:
            requested.append(task_id)
    if not requested:
        raise ManagedOperationError(
            "task_ids must contain at least one non-empty review task id"
        )
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        if record.get("state") != "reviewing":
            raise ManagedOperationError(
                "Review tasks may be accepted only during the review state"
            )
        reviews = review_summary(record)
        if not review_committee_satisfied(record):
            raise ManagedOperationError(
                "Review tasks require a complete current review committee"
            )
        available = {
            str(task.get("id") or ""): task
            for task in reviews.get("suggested_tasks") or []
            if isinstance(task, dict) and str(task.get("id") or "")
        }
        missing = [task_id for task_id in requested if task_id not in available]
        if missing:
            raise ManagedOperationError(
                "Current review task not found: " + ", ".join(missing[:8])
            )
        tasks = []
        for task_id in requested:
            task = deepcopy(available[task_id])
            if not str(task.get("wave") or "").strip():
                task["wave"] = (
                    f"repair-{int(record.get('repair_round', 0)) + 1}"
                )
            tasks.append(task)
        # RLock is intentional: append_checklist_items remains the single
        # structural validator and owns the atomic review -> repair boundary.
        return append_checklist_items(
            operation_id,
            tasks,
            actor="orchestrator",
            rationale=rationale,
            enter_repair=True,
        )


def promote_advisory_items(operation_id: str, advisory_ids, *,
                           actor: str = "orchestrator",
                           rationale: str = "",
                           enter_repair: bool = False) -> dict:
    """Promote explicitly selected creative ideas within the operation budget."""
    actor_key = str(actor or "").strip().lower()
    if actor_key not in {"user", "orchestrator", "owner_orchestrator"}:
        raise ManagedOperationError(
            "Only the operator or owning orchestrator may promote advisory work"
        )
    if not isinstance(advisory_ids, list) or not advisory_ids or len(advisory_ids) > 20:
        raise ManagedOperationError(
            "advisory_ids must be a non-empty list of at most 20 ids"
        )
    requested = []
    for value in advisory_ids:
        item_id = str(value or "").strip()[:80]
        if item_id and item_id not in requested:
            requested.append(item_id)
    with _LOCK:
        record = _load(operation_id)
        _assert_request_supervisor_turn(record)
        if _workspace_change_policy(record) == "read_only":
            raise ManagedOperationError(
                "The durable contract is read-only; advisory implementation "
                "cannot be promoted inside this operation"
            )
        promoting_from_review = record.get("state") == "reviewing"
        review_before = review_summary(record) if promoting_from_review else None
        active_gate_ids = list(record.get("active_review_gate_ids") or [])
        reviewed_contract_version = int(record.get("contract_version", 0))
        if promoting_from_review and not review_before.get("can_complete"):
            raise ManagedOperationError(
                "Creative promotion during review requires a unanimous non-blocking "
                "committee; resolve required work first"
            )
        budget = int(record.get("review_policy", {}).get("creative_task_budget", 0))
        promoted_count = int(record.get("creative_promoted_count", 0))
        if budget <= 0:
            raise ManagedOperationError(
                "Creative task promotion is disabled; set creative_task_budget first"
            )
        by_id = {
            str(item.get("advisory_id") or ""): item
            for item in record.get("advisory_backlog") or []
            if isinstance(item, dict)
        }
        missing = [item_id for item_id in requested if item_id not in by_id]
        if missing:
            raise ManagedOperationError(
                "Advisory item not found: " + ", ".join(missing[:8])
            )
        unavailable = [
            item_id for item_id in requested
            if by_id[item_id].get("status") != "proposed"
        ]
        if unavailable:
            raise ManagedOperationError(
                "Advisory item is not available for promotion: "
                + ", ".join(unavailable[:8])
            )
        if promoted_count + len(requested) > budget:
            raise ManagedOperationError(
                f"Creative task budget exceeded: {promoted_count}/{budget} already used"
            )
        tasks = []
        checklist_ids = {
            str(item.get("id") or "")
            for item in record.get("contract", {}).get("checklist", [])
        }
        for advisory_id in requested:
            task = deepcopy(by_id[advisory_id].get("task") or {})
            _require_promotable_task_contract(task, advisory_id=advisory_id)
            base_id = str(task.get("id") or advisory_id).strip()[:80]
            candidate = base_id
            suffix = 2
            while candidate in checklist_ids:
                candidate = f"{base_id[:70]}-{suffix}"
                suffix += 1
            task["id"] = candidate
            checklist_ids.add(candidate)
            tasks.append(task)
        # RLock is intentional: append owns all structural validation and the
        # optional atomic review->repair transition.
        append_checklist_items(
            operation_id, tasks, actor="orchestrator",
            rationale=rationale or "Promoted bounded creative advisory work",
            enter_repair=(enter_repair and not promoting_from_review),
        )
        record = _load(operation_id)
        now = _now()
        promoted_by_id = {
            advisory_id: tasks[index]["id"]
            for index, advisory_id in enumerate(requested)
        }
        for item in record.get("advisory_backlog") or []:
            advisory_id = str(item.get("advisory_id") or "")
            if advisory_id not in promoted_by_id:
                continue
            item["status"] = "promoted"
            item["promoted_at"] = now
            item["updated_at"] = now
            item["promoted_checklist_id"] = promoted_by_id[advisory_id]
        record["creative_promoted_count"] = promoted_count + len(requested)
        if promoting_from_review:
            reviewed = list(record.get("reviewed_gate_ids") or [])
            for item_id in active_gate_ids:
                if item_id not in reviewed:
                    reviewed.append(item_id)
            record["reviewed_gate_ids"] = reviewed
            record.setdefault("phase_review_history", []).append({
                "at": now,
                "review_round": int((review_before or {}).get("review_round", 0)),
                "contract_version": reviewed_contract_version,
                "gate_ids": active_gate_ids,
                "report_count": int((review_before or {}).get("report_count", 0)),
                "distinct_model_count": int(
                    (review_before or {}).get("distinct_model_count", 0)
                ),
                "outcome": "bounded_creative_growth_promoted",
            })
            record["phase_review_history"] = record["phase_review_history"][-100:]
            record["active_review_gate_ids"] = []
            record["active_repair_item_ids"] = []
            record["state"] = "running"
            record["execution_authorized"] = True
            supervisor = _supervisor(record)
            if supervisor.get("enabled"):
                supervisor["wake_reason"] = "advisory_promoted"
                supervisor["status"] = "scheduled"
                supervisor["next_turn_not_before"] = now
            record["supervisor"] = supervisor
        record["events"].append({
            "at": now,
            "type": "advisory_promoted",
            "actor": actor_key,
            "advisory_ids": requested,
            "checklist_ids": list(promoted_by_id.values()),
            "creative_task_budget": budget,
        })
        return _save(record)


def _recent_delivered_steering(record: dict, *, limit: int = 4) -> list[dict]:
    """Return recent consumed operator course changes for fresh turns.

    Supervisor turns are intentionally stateless.  Pending steering is consumed
    at the start of one turn, but a durable course change such as an endpoint
    exclusion must remain visible to later turns.  Keep only a small ordered
    tail; later sequences supersede conflicting earlier guidance, and the
    prompt tells the conductor not to repeat already-satisfied one-shot work.
    """
    delivered = [
        {
            "sequence": int(item.get("sequence") or 0),
            "message_excerpt": str(item.get("message") or "")[:1000],
        }
        for item in (record.get("steering") or [])
        if isinstance(item, dict)
        and item.get("delivered")
        and str(item.get("message") or "").strip()
    ]
    return delivered[-max(1, int(limit or 1)):]


def _compact_prompt_context(record: dict) -> str:
    """Return the bounded execution view used by managed helper loops.

    A supervisor or a scoped reviewer already receives an exact assignment and
    can query ``managed_operation_status`` for one task card when it needs more
    evidence.  Re-sending the complete checklist policy and every active task
    on each stateless hosted tool turn wastes provider latency and defeats
    prefix caching.  Keep only the current authority, dependency-ready work,
    review gate, and pending steering here; the durable record remains the
    source of truth.
    """
    contract = record.get("contract") or {}
    checklist = [
        item for item in (contract.get("checklist") or [])
        if isinstance(item, dict)
    ]
    status_by_id = {
        str(item.get("id") or ""): str(item.get("status") or "pending")
        for item in checklist
        if str(item.get("id") or "").strip()
    }
    state = str(record.get("state") or "")
    review_context_active = bool(
        state == "reviewing"
        or (
            state == "paused"
            and str(record.get("paused_from_state") or "") == "reviewing"
        )
    )
    active_review_ids = [
        str(value) for value in (record.get("active_review_gate_ids") or [])
        if review_context_active and str(value).strip()
    ]
    if state == "reviewing" and active_review_ids:
        # A formal review turn judges the completed phase gate. Future
        # dependency-ready implementation cards are deliberately excluded:
        # they cannot run in review state and often repeat the same dependency
        # evidence several times, increasing hosted-provider latency without
        # helping the committee decision.
        priority_ids = list(dict.fromkeys(active_review_ids))
    else:
        priority_ids = list(dict.fromkeys([
            *(
                str(value) for value in (record.get("active_repair_item_ids") or [])
                if (
                    str(value).strip()
                    and status_by_id.get(str(value)) in {"pending", "blocked"}
                )
            ),
            *active_review_ids,
            *(
                str(item.get("id") or "") for item in checklist
                if str(item.get("status") or "pending") in {"pending", "blocked"}
                and all(
                    status_by_id.get(str(dependency), "") in {"passed", "waived"}
                    for dependency in (item.get("dependencies") or [])
                )
            ),
        ]))
    cards = []
    item_by_id = {
        str(item.get("id") or ""): item for item in checklist
        if str(item.get("id") or "").strip()
    }
    receipt_index_by_id, latest_receipt_index_by_item = (
        _latest_bound_helper_receipt_indexes(record)
    )
    for item_id in priority_ids[:8]:
        item = item_by_id.get(item_id)
        if not item:
            continue
        card = {
            "id": item_id[:160],
            "status": str(item.get("status") or "pending")[:40],
            "text": str(item.get("text") or "")[:360],
            "dependencies": [
                str(value)[:160] for value in (item.get("dependencies") or [])[:16]
            ],
            "owned_paths": [
                str(value)[:500] for value in (item.get("owned_paths") or [])[:12]
            ],
            "acceptance_criteria": [
                str(value)[:320]
                for value in (item.get("acceptance_criteria") or [])[:6]
            ],
            "evidence_excerpt": str(item.get("evidence") or "")[:4800],
            "verification_gate": bool(item.get("verification_gate")),
            "required_artifact_kinds": [
                str(value)[:80]
                for value in (item.get("required_artifact_kinds") or [])[:8]
            ],
            "required_tools": [
                str(value)[:128]
                for value in (item.get("required_tools") or [])[:8]
            ],
            "dependency_evidence": [
                {
                    "id": str(dependency)[:160],
                    "status": str(
                        _mapping(item_by_id.get(str(dependency))).get("status")
                        or ""
                    )[:40],
                    "evidence_excerpt": str(
                        _mapping(item_by_id.get(str(dependency))).get("evidence")
                        or ""
                    )[:3200],
                }
                for dependency in (item.get("dependencies") or [])[:6]
                if str(
                    _mapping(item_by_id.get(str(dependency))).get("evidence")
                    or ""
                ).strip()
            ] if not (item.get("owned_paths") or []) else [],
        }
        card.update(_pending_changed_repair_verification_plan(
            record,
            item,
            item_by_id,
            receipt_index_by_id,
        ))
        cards.append(card)

    # Put the newest receipt that still matches each dependency-ready task
    # directly in the conductor packet.  Receipt reconciliation is the common
    # boundary after a helper wave; requiring another status call followed by a
    # helper-result call adds two model round trips even though TQ already owns
    # the durable evidence.  Keep the packet deliberately small and preserve
    # full receipt paging for the exceptional case where an acceptance detail
    # is genuinely absent from the preview.
    reconciliation_receipts = []
    ready_item_ids = {
        str(card.get("id") or "") for card in cards
        if str(card.get("status") or "pending") == "pending"
    }
    covered_item_ids: set[str] = set()
    covered_advisory_item_ids: set[str] = set()
    for receipt in reversed(record.get("helper_receipts") or []):
        if (
            not isinstance(receipt, dict)
            or str(receipt.get("role") or "").strip().lower()
            in {"reviewer", "operator"}
        ):
            continue
        receipt_item_ids = list(dict.fromkeys([
            *(
                str(value) for value in
                (receipt.get("requested_checklist_ids") or [])
                if str(value).strip()
            ),
            *(
                str(value) for value in (receipt.get("checklist_ids") or [])
                if str(value).strip()
            ),
        ]))
        completion = _mapping(receipt.get("completion_receipt"))
        producer = _mapping(completion.get("producer"))
        execution_mode = str(
            receipt.get("execution_mode")
            or producer.get("execution_mode")
            or ""
        ).strip().lower()
        changed_paths = [
            str(value)[:500]
            for value in (receipt.get("observed_changed_paths") or [])[:20]
        ]
        interrupted = bool(
            receipt.get("interrupted") or completion.get("interrupted")
        )
        if (
            not execution_mode
            and not interrupted
            and not bool(completion.get("structured"))
            and not changed_paths
        ):
            continue
        covered_for_mode = (
            covered_advisory_item_ids
            if execution_mode == "advisory"
            else covered_item_ids
        )
        candidate_item_ids = [
            item_id for item_id in receipt_item_ids
            if item_id in ready_item_ids and item_id not in covered_for_mode
            and receipt_matches_current_item_contract(
                record, receipt, item_id,
            )
            and _receipt_is_latest_for_item(
                record,
                receipt,
                item_id,
                receipt_index_by_id,
                latest_receipt_index_by_item,
            )
            and (
                not item_by_id.get(item_id)
                or _receipt_after_stale_boundary(
                    item_by_id[item_id], receipt, receipt_index_by_id
                )
            )
        ]
        if not candidate_item_ids:
            continue
        # The newest current-contract receipt is authoritative for each item.
        # Once it is acknowledged, never walk backward and offer an older
        # partial receipt of the same evidence class on a later turn. Advisory
        # evidence complements work/verification evidence, so retain at most
        # one of each class for a pending item.
        covered_for_mode.update(candidate_item_ids)
        reconciled_item_ids = {
            str(value)
            for value in receipt.get("reconciled_item_ids") or []
            if str(value).strip()
        }
        matching_item_ids = [
            item_id for item_id in candidate_item_ids
            if item_id not in reconciled_item_ids
        ]
        if not matching_item_ids:
            continue
        runtime = _mapping(receipt.get("runtime"))
        endpoint = _mapping(receipt.get("endpoint"))
        compact_receipt = {
            "item_ids": matching_item_ids[:8],
            "assignment_id": str(receipt.get("assignment_id") or "")[:160],
            # Assignment identities are immutable attempt identities in the
            # helper runtime.  Surface that contract in the compact packet so
            # a deferred or failed verifier is retried with a fresh revision
            # id instead of returning the cached earlier attempt.
            "assignment_id_reusable": False,
            "execution_id": str(receipt.get("execution_id") or "")[:160],
            "contract_version": int(receipt.get("contract_version") or 0),
            "role": str(receipt.get("role") or "")[:80],
            "profile": str(receipt.get("profile") or "")[:160],
            "endpoint": {
                "port": int(endpoint.get("port") or 0),
                "model": str(endpoint.get("model") or "")[:256],
                "harness": str(endpoint.get("harness") or "")[:80],
            },
            "structured": bool(completion.get("structured")),
            "summary_excerpt": str(completion.get("summary") or "")[:3200],
            "changed_paths": changed_paths,
            "verification": [
                deepcopy(value) for value in
                (completion.get("verification") or [])[:4]
                if isinstance(value, dict)
            ],
            "artifacts": [
                deepcopy(value) for value in
                (completion.get("artifacts") or [])[:4]
                if isinstance(value, dict)
            ],
            "tools_used": [
                str(value)[:128]
                for value in (runtime.get("tools_used") or [])[:24]
            ],
        }
        if execution_mode:
            compact_receipt["execution_mode"] = execution_mode
        if interrupted:
            compact_receipt["interrupted"] = True
            compact_receipt["verification_required"] = bool(
                compact_receipt["changed_paths"]
            )
            compact_receipt["boundary_notes"] = [
                str(value)[:1000]
                for value in (completion.get("boundary_notes") or [])[:4]
            ]
        reconciliation_receipts.append(compact_receipt)
        if len(reconciliation_receipts) >= 4:
            break

    reviews = review_summary(record)
    review_view = {
        "actionable": review_context_active,
        "review_round": int(record.get("review_round") or 0),
        "repair_round": int(record.get("repair_round") or 0),
        "maximum_repair_rounds": int(
            record.get("review_policy", {}).get("maximum_repair_rounds", 2)
        ),
    }
    if review_context_active:
        review_view.update({
            key: deepcopy(reviews.get(key))
            for key in (
                "report_count", "submitted_report_count",
                "structurally_invalid_report_count", "verdicts",
                "minimum_reviewers", "reviewer_models", "distinct_model_count",
                "minimum_distinct_models", "backlog_exhausted",
                "visual_evidence_review_required",
                "visual_evidence_review_satisfied", "can_complete",
                "existing_owner_repair_item_ids", "repair_budget_exhausted",
            )
            if key in reviews
        })
        # The acceptance operation takes exact durable suggestion ids. Keep a
        # small decision packet in the normal conductor context so the owner
        # can adjudicate those tasks without guessing an id or reloading the
        # complete operation record. The full normalized contracts remain in
        # durable state and are copied server-side after acceptance.
        review_view["suggested_tasks"] = [
            {
                "id": str(task.get("id") or "")[:160],
                "text": str(task.get("text") or "")[:360],
                "priority": str(task.get("priority") or "")[:40],
                "rationale": str(task.get("rationale") or "")[:480],
            }
            for task in (reviews.get("suggested_tasks") or [])[:12]
            if isinstance(task, dict) and str(task.get("id") or "").strip()
        ]
    else:
        # Completed committee reports remain durable audit evidence, but they
        # are not current instructions after repair begins. Exposing their
        # owner ids here can reopen already repaired and freshly verified work
        # instead of starting the next review round.
        review_view.update({
            "report_count": 0,
            "submitted_report_count": 0,
            "verdicts": [],
            "can_complete": False,
            "existing_owner_repair_item_ids": [],
            "repair_budget_exhausted": False,
        })
    supervisor = _supervisor(record)
    supervisor_view = {
        key: deepcopy(supervisor.get(key))
        for key in (
            "enabled", "status", "turn_count", "no_progress_turns",
            "error_turns", "wake_reason", "pending_evidence_continuation_item_ids",
        )
        if key in supervisor
    }
    # Consumed continuation ids remain durable internally so reopening an old
    # item cannot manufacture another free loop turn.  Do not show ids whose
    # checklist items have already passed, because they are not current work.
    supervisor_view["pending_evidence_continuation_item_ids"] = [
        item_id for item_id in
        supervisor_view.get("pending_evidence_continuation_item_ids", [])
        if status_by_id.get(str(item_id)) == "pending"
    ]
    pending_steering = [
        {
            "sequence": int(item.get("sequence") or 0),
            "message_excerpt": str(item.get("message") or "")[:500],
        }
        for item in (record.get("steering") or [])
        if isinstance(item, dict) and not item.get("delivered")
    ][-8:]
    counts = {
        status: sum(
            1 for item in checklist
            if str(item.get("status") or "pending") == status
        )
        for status in ("pending", "passed", "waived", "blocked")
    }
    payload = {
        "id": str(record.get("operation_id") or ""),
        "state": str(record.get("state") or ""),
        "workspace_root": str(record.get("workspace_root") or ""),
        "execution_authorized": bool(record.get("execution_authorized")),
        "contract_version": int(record.get("contract_version") or 0),
        "contract_hash": str(record.get("contract_hash") or ""),
        "workspace_change_policy": str(
            contract.get("workspace_change_policy") or "read_only"
        ),
        "objective": str(
            contract.get("objective") or record.get("objective") or ""
        )[:1000],
        "checklist_counts": counts,
        "dependency_ready_or_active_tasks": cards,
        "reconciliation_receipts": reconciliation_receipts,
        "additional_ready_task_count": max(0, len(priority_ids) - len(cards)),
        "supervisor": supervisor_view,
        "review": review_view,
        "phase_gates": phase_gate_summary(record),
        "pending_steering": pending_steering,
        "recent_delivered_steering": _recent_delivered_steering(record),
    }
    return (
        "<managed_operation_compact>\n"
        + _canonical(payload)
        + "\nDurable state and server-attributed receipts are authoritative. "
        "When reconciliation_receipts is nonempty, reconcile it before any "
        "discovery or delegation. A receipt with verification_required=true "
        "records an interrupted writer whose changes exist but are not yet "
        "trusted: do not acknowledge it or dispatch another writer for those "
        "items; dispatch one read-only verification assignment over the exact "
        "changed and owned paths first. If another receipt's bounded summary and envelope satisfy "
        "the item, update the checklist directly; if evidence is incomplete, "
        "record that bounded pending evidence. A non-verification file-only "
        "item whose structured server-observed receipt changed only its owned "
        "paths does not inherit an optional informal helper check as a new "
        "acceptance gate: judge its own criteria and pass it when that receipt "
        "and delta satisfy them. If a dependent verification gate is not yet "
        "available because another independent pending item remains, do not "
        "dispatch the unavailable gate or end the turn; complete the smallest "
        "dependency-ready unlock item first. End only when no such ready work "
        "remains. In every reconciliation case, "
        "pass the selected receipt's exact execution_id as receipt_execution_id "
        "so TQ acknowledges it once. Do not call "
        "managed_operation_status, helper_result, fleet_status, or steering "
        "merely to repeat supplied evidence. Use helper_result only when one "
        "specific acceptance detail is absent from a truncated excerpt. "
        "Every assignment_id identifies one immutable helper attempt. If any "
        "later dispatch is required after a completed, failed, interrupted, "
        "cancelled, deferred, or unverified attempt, use a fresh revision id; "
        "never reuse the receipt's assignment_id. "
        "Current task-card dependencies and server-derived next_action fields "
        "override historical evidence prose; never report a dependency cycle "
        "from an old evidence excerpt when the current graph names ready work. "
        "A pending task card with next_action=complete_gate_prerequisite means "
        "its owned write already exists but the shared verification gate is "
        "locked by another ready sibling. Keep the written item pending, do "
        "not dispatch its verifier or another writer, and complete exactly one "
        "of the supplied unlock_item_ids first. "
        "A pending task card with next_action=verify_changed_repair is a "
        "server-derived instruction: an earlier current-contract writer already "
        "changed the task paths. Do not send another writer. Dispatch one "
        "read-only verification-runner bound to every verification_target_id, "
        "using the supplied literal verification_commands and bounded "
        "verification_paths. "
        "A pending task card with next_action=continue_incomplete_write is "
        "also server-derived: the latest completed writer either left an exact "
        "owned file absent or reported a path change that the server did not "
        "observe. Dispatch one bounded owned-workspace continuation for the "
        "supplied continuation_paths; do not send a verifier until those paths "
        "exist and their changes are server-observed. "
        "A pending task card with next_action=repair_failed_verification is "
        "server-derived proof that the latest locked verification failed after "
        "an observed write. Dispatch exactly one bounded owned-workspace repair "
        "for the supplied repair_target_ids and repair_paths using the supplied "
        "failed_verification evidence. Do not re-run verification before that "
        "repair produces a server-observed change; after it does, run the exact "
        "locked verification command again. "
        "Each ready task may also include bounded dependency_evidence from its "
        "already-passed direct prerequisites. When the current item is a "
        "read-only synthesis whose acceptance can be met from that supplied "
        "evidence, synthesize and update it directly; do not call status, helper "
        "result, fleet status, or delegate merely to reload those prerequisites. "
        "When a pending card's evidence says a completed read-only inspection "
        "already covers the implementation but passage still requires a "
        "structured receipt, never dispatch a writer merely to change the "
        "receipt shape. Dispatch verification-runner with the narrowest literal "
        "acceptance command. Dispatch a writer only when the supplied evidence "
        "identifies a concrete code defect. "
        "Use managed_operation_status with exact item_ids for omitted task or "
        "evidence detail. Respect authorization, dependencies, typed evidence, "
        "phase gates, pending steering, and recent delivered steering. Recent "
        "delivered steering remains a durable course constraint across fresh "
        "turns; do not repeat one-shot work that current evidence already "
        "satisfies, and let a later sequence supersede conflicting earlier "
        "guidance. Reviewers advise; only the owning "
        "orchestrator changes checklist state, transitions phases, or completes.\n"
        "Only act on review findings when review.actionable=true; reports from "
        "an earlier committee are historical after repair begins. When "
        "review.existing_owner_repair_item_ids is nonempty, reopen those "
        "exact existing items with managed_operation_update_checklist "
        "status=pending and the committee evidence; do not append an "
        "overlapping suggested task. Before dispatching that owner repair, "
        "union every required/regression finding and every unmet/unknown "
        "criterion assessment for the owner across the current committee. "
        "Copy every distinct missing branch into the repair assignment; a "
        "narrower suggestion or summary must not discard another branch. "
        "When review.repair_budget_exhausted is "
        "true, block cleanly for operator direction instead of attempting a "
        "checklist mutation or another repair wave. For a bounded-writes code "
        "operation, completion also requires one source-inspecting reviewer to "
        "cover all six code-change boundary domains with evidence or an explicit "
        "not_applicable rationale; receipt-only review cannot satisfy that seat.\n"
        "</managed_operation_compact>"
    )


def prompt_context(record_or_id, *, mode: str = "full") -> str:
    record = get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    if str(mode or "full").strip().lower() == "compact":
        return _compact_prompt_context(record)
    summary = review_summary(record)
    state = str(record.get("state") or "")
    review_context_active = bool(
        state == "reviewing"
        or (
            state == "paused"
            and str(record.get("paused_from_state") or "") == "reviewing"
        )
    )
    summary = deepcopy(summary)
    summary["actionable"] = review_context_active
    if not review_context_active:
        summary["report_count"] = 0
        summary["submitted_report_count"] = 0
        summary["verdicts"] = []
        summary["can_complete"] = False
        summary["existing_owner_repair_item_ids"] = []
        summary["repair_budget_exhausted"] = False
    pending = [s for s in record.get("steering", []) if not s.get("delivered")]
    recent_delivered = _recent_delivered_steering(record)
    contract = record.get("contract", {})
    checklist = list(contract.get("checklist", []))
    active_items = [
        deepcopy(item) for item in checklist
        if item.get("status") in {"pending", "blocked"}
    ]
    active_contract = {
        key: deepcopy(contract.get(key))
        for key in (
            "objective", "deliverables", "constraints", "non_goals",
            "decisions", "open_questions", "require_task_contracts",
            "workspace_change_policy",
        )
        if key in contract
    }
    active_contract["active_checklist"] = active_items
    finished = {
        status: [
            str(item.get("id") or "") for item in checklist
            if item.get("status") == status
        ]
        for status in ("passed", "waived")
    }
    planning_rule = ""
    if state == "planning":
        planning_rule = (
            "Planning is contract-authoring mode, not task execution. Treat the "
            "operator's latest message as objective, constraint, or checklist "
            "guidance. Inspect only enough bounded, read-only workspace context to "
            "remove material ambiguity; do not run tests, builds, previews, browser "
            "actions, or workers. Use at most eight read-only discovery tool calls "
            "before persisting the contract, reuse an existing workspace index, and "
            "defer implementation-detail reads to the planned workers. When the "
            "operator already names independent inspection areas, turn those areas "
            "directly into focused checklist items instead of researching each item "
            "during planning. Dependencies must represent material prerequisites, "
            "not preferred "
            "execution order. Independent implementation, test, and configuration "
            "items joined by one later verification gate must remain siblings "
            "behind their true shared prerequisite. "
            "Persist a proportional complete contract with "
            "managed_operation_revise_checklist before answering; even a one-shot "
            "request requires one durable checklist item. The formal independent "
            "committee is already defined by review_policy and begin_review: do not "
            "add a checklist item whose sole purpose is to duplicate reviewer count, "
            "model diversity, or committee approval, and do not add an acceptance "
            "criterion whose sole purpose is the same. "
            "For writable code work, derive acceptance and verification from all "
            "applicable code-change boundary domains: negative/default behavior, "
            "durable input/restart, installed artifacts, cross-authority lifecycle, "
            "transport/resource bounds, and runtime guards. State why an omitted "
            "domain is genuinely not applicable; a full-suite pass alone is not "
            "boundary evidence. "
            "Use review_after only on a concrete evidence-producing wave gate; a "
            "separate pre-review item must name evidence to produce before the "
            "committee begins. After that tool succeeds, "
            "make no more tool calls in this turn; summarize the plan and wait for "
            "the operator's explicit Start. "
        )
    elif state == "ready":
        planning_rule = (
            "The contract is ready but execution is still unauthorized. Revise the "
            "durable contract only when the operator changes it; otherwise summarize "
            "the ready checklist and wait for explicit Start. Do not run tests, "
            "builds, previews, browser actions, or workers. "
        )
    return (
        "<managed_operation>\n"
        f"id: {record['operation_id']}\nstate: {record['state']}\n"
        f"workspace_root: {record['workspace_root']}\n"
        f"contract_version: {record['contract_version']}\ncontract_hash: {record['contract_hash']}\n"
        f"execution_authorized: {str(bool(record.get('execution_authorized'))).lower()}\n"
        "supervisor: " + _canonical(_supervisor(record)) + "\n"
        "active_contract: " + _canonical(active_contract) + "\n"
        "finished_item_ids: " + _canonical(finished) + "\n"
        "review_summary: " + _canonical(summary) + "\n"
        "phase_gates: " + _canonical(phase_gate_summary(record)) + "\n"
        "pending_steering: " + _canonical(pending) + "\n"
        "recent_delivered_steering: " + _canonical(recent_delivered) + "\n"
        "Use managed_operation_status with exact item_ids only when full evidence for finished items is needed. "
        "Use managed_operation_append_checklist with items_json only to create genuinely new work. Before Start, use managed_operation_revise_checklist with the complete replacement list and an explicit workspace_change_policy matching the operator's authority; use read_only for inspection/report-only work and bounded_writes only when workspace changes were authorized. For one small pending-task correction, use managed_operation_refine_checklist_item instead of appending a duplicate. During active execution that correction is deliberately limited to text, rationale, or owned_paths and is rejected after any bound write receipt. While paused, the same tool may remove an obsolete acceptance criterion from a passed item. A passed-item narrowing preserves completed implementation evidence and reopens verification gates for fresh proof. Read the returned effective policy before describing the plan. managed_operation_update_checklist only changes the status/evidence of one existing item_id. When concrete current evidence found during execution proves that a passed implementation item needs repair, use managed_operation_update_checklist on that existing owner with status=pending and the evidence, then repair it; never append an overlapping twin task and do not wait for review when unfinished dependent work prevents review from starting. "
        "Rules: Planning/ready/paused/review states are read-only. Do not start workers until the user explicitly starts. "
        "Use open_questions only for operator decisions required before any safe work can begin and not discoverable by an authorized read-only task. Future approval gates, values a checklist task will discover, and publication details to present later belong in checklist acceptance criteria or decisions, not open_questions; otherwise the operation cannot Start. "
        + planning_rule +
        "Reviewers advise but cannot complete. Bind a finding to checklist_id whenever an existing durable checklist owner can repair it; that finding reopens the owner and must not be duplicated as a suggested task. backlog_status describes only genuinely new task ownership: report backlog_status=expand with structured suggested_tasks only when material in-scope work has no existing owner, or backlog_status=exhausted when no new owner is needed even if verdict=revise. For workspace_change_policy=bounded_writes, at least one integration-reviewer or code-reviewer must inspect the workspace and return the complete six-domain boundary_assessments matrix; receipt-reviewer may supplement but cannot satisfy that seat. For workspace_change_policy=read_only, judge whether the requested inspection and report meet their acceptance criteria; observed product defects are report findings, not repair tasks, and no repair may be entered. Put promising non-required creative growth ideas in creative_suggestions; those enter a separate advisory backlog and never block completion unless explicitly promoted within the configured creative budget. "
        "A passed review_after task creates a phase gate: begin review before later planned waves; when that committee passes and checklist work remains, use continue_work without consuming a repair round. The review_policy/begin_review committee is the formal independent review; never create or execute a checklist task that merely duplicates it. "
        "When current bound writer and verification receipts satisfy an item's acceptance criteria, mark that item passed before calling begin_review. Never leave a satisfied item pending merely to wait for the committee: begin_review accepts passed gates, and the independent committee evaluates that passed evidence afterward. "
        "When focused children decompose a broad checklist item, keep the broad item pending until every acceptance criterion has concrete evidence. A blocked, waived, unknown, or unsupported required child forbids passing the aggregate item. Do not apply that aggregate rule to ordinary dependency-ordered tasks: an implementation item must be judged only against its own acceptance criteria and must not remain pending merely because its distinct test or verification successor is still pending. Once current bound evidence satisfies the implementation contract, pass it and let the dependent task own its separate deliverable. "
        "Only the owning orchestrator may accept suggestions into the durable checklist, continue a passed phase, dispatch repair work, and approve completion after the final gate passes. "
        "Required and regression findings block completion; reviewer suggestions never expand scope automatically. Only act on review_summary findings when review_summary.actionable=true; reports from an earlier committee are historical after repair begins. If review_summary.existing_owner_repair_item_ids is nonempty, reopen those exact existing owners with managed_operation_update_checklist status=pending and the committee evidence; do not append an overlapping suggestion. Before dispatching that owner repair, union every required/regression finding and every unmet/unknown criterion assessment for the owner across the current committee. Copy every distinct missing branch named anywhere in that evidence into the repair assignment; a narrower suggested task or summary must not discard another branch. If review_summary.repair_budget_exhausted is true, block cleanly for operator direction without another mutation or repair dispatch. Explicit constraints and non_goals are hard boundaries: never accept, append, or enter repair for a suggestion that implements a non_goal or exceeds the authorized objective and deliverables. Preserve such a suggestion only as future advisory context. Accept genuinely new current-committee suggestions with managed_operation_accept_review_tasks by selecting their exact ids and supplying the required scope_adjudication_rationale; TQ copies their stored task contracts and enters repair atomically. Use managed_operation_append_checklist only for genuinely new owner-authored work that is not already a durable reviewer suggestion. Every task whose acceptance names an executable command, test, build, lint, or typecheck result must set verification_gate=true and include explicit bounded watch_paths so the verifier has a receipt scope and later edits reopen stale evidence. Every task whose acceptance requires a screenshot or other image must set required_artifact_kinds=[\"image\"]; mentioning the image only in text does not create a typed artifact gate. A read-only typed-artifact task uses bounded watch_paths with owned_paths=[] and keeps verification_gate=false unless it also requires an observed command or test result. If acceptance requires an exact responsive viewport, also set required_image_viewport={\"width\":W,\"height\":H}; the browser and receipt verify it directly, so never emulate resizing with a free-form click. If acceptance depends on a specific tool result, set required_tools=[\"exact_tool_name\"]; TQ pins those tools into the helper contract and rejects completion unless the latest assigned receipt records every required call. For pixel-visible layout judgment, require describe_image in addition to the typed image artifact. A server-published response artifact already has observed path and digest evidence; publication alone is not a verification gate. "
        "A checklist item may use separate explicitly bound current-contract receipts for complementary evidence: for example, one exact verification receipt for a browser command and one vision receipt containing the required image, viewport, and describe_image call. Do not rerun either side merely because the other specialist produced the newer receipt. "
        "When a repair writer has already changed its owned path but its reported check is unverified, do not dispatch the same writer again merely to repeat the edit or claim. Dispatch one read-only verification task with profile=verification-runner, execution_mode=verification, and skill exact-verification. Bind its checklist_ids to both the repaired item and any dependent verification gate so the same observed receipt can close both trust boundaries; return to a writer only if that TQ-observed check fails with concrete evidence. When one gate requires multiple literal commands, dispatch and reconcile them sequentially; never batch concurrent assignments against the same checklist id. "
        "When that observed check fails, TQ reopens passed items whose owned paths overlap the gate's watch_paths. Repair those existing items, then rerun the exact locked command. A failed receipt is not a lifetime ban. Do not append a twin writer and do not invent extra verify assignments for file-only items; informal helper pytest is not evidence. An import or collection error alone does not prove an already-passed implementation is missing. Never infer a repair path from a test module label or traceback heading: inspect the actual import/source boundary and confirm every repair owned_path exists, unless the accepted repair explicitly requires creating that path. "
        "The original contract is the course. Operator steering is only a course change: acknowledge it, then either revise the durable contract or continue the existing items. Recent delivered steering remains a durable course constraint across fresh turns; do not repeat one-shot work that current evidence already satisfies, and let a later sequence supersede conflicting earlier guidance. Do not use steering as a reason to invent a cheaper green path. Never substitute a shorter or different command for a verification_gate whose acceptance names an exact pytest command; the receipt must run that locked command. Once means once per fresh proof: after a later overlapping write or a failed gate, run the same locked command again. File-only items pass on their owned-path receipt. While running or repairing, do not append a new writer over a passed item's owned paths unless they arrived as accepted review repair or TQ already reopened that owner after a failed gate. Reviewers still report gaps as suggested_tasks; the owning orchestrator still decides whether to append them. After Start, do not change the objective, constraints, non_goals, decisions, or an existing item's acceptance, owned paths, or verification gate; that is a theory rewrite and only the operator may do it. New in-scope items remain legal. Do not approve completion while steering is pending or while steering arrived after the current committee reported. When two helper ports are allowed, put independent review seats on different models or ports. "
        "Avoid duplicate tasks and block for user direction if convergence stalls.\n"
        "</managed_operation>"
    )


_READ_ONLY_EXACT = {
    "list_available_tools", "lookup_tool_schema", "read_file", "list_files",
    "list_directory", "search_files", "grep", "grep_files", "find_files",
    "workspace_index", "workspace_inventory", "workspace_search",
    "workspace_describe", "workspace_read",
    "get_file_info", "directory_tree", "file_hash", "worktree_diff",
    "web_search", "web_fetch", "browser_browse", "browser_snapshot",
    "browser_screenshot", "browser_extract_html", "browser_get_content",
    "browser_tabs", "browser_tab_list", "browser_get_url", "browser_get_title",
    "browser_session_list", "browser_health_check", "describe_image",
    "search_knowledge",
    "list_documents", "search_skills", "fleet_status", "list_presets",
    "fleet_list_presets", "fleet_team_catalog", "fleet_team_plan",
    "fleet_team_status", "check_gpus", "service_status",
    "app_capabilities_list", "app_mesh_summary", "media_mesh_status",
    "media_mesh_production_readiness", "system_resource_snapshot",
    "system_port_snapshot", "system_process_snapshot", "system_app_log_tail",
    "system_cache_report", "system_download_status", "system_tool_inventory",
    "system_workspace_manifest", "system_text_search", "system_local_ref_audit",
    "workspace_publication_manifest",
    "managed_operation_status", "managed_operation_steering",
    "managed_operation_update_checklist", "managed_operation_submit_review",
    "managed_operation_append_checklist", "managed_operation_revise_checklist",
    "managed_operation_accept_review_tasks",
    "managed_operation_refine_checklist_item",
    "managed_operation_promote_advisory",
    "managed_operation_transition", "managed_operation_complete",
    "helper_result",
}
_EXECUTION_FLEET_CONTROL_EXACT = {
    # These mutate only the session-owned, transactionally validated team
    # substrate. They remain blocked before explicit Start and do not grant
    # raw model/service lifecycle access.
    "fleet_team_apply", "fleet_team_release",
}
_MUTATING_MARKERS = (
    "write", "edit", "patch", "delete", "remove", "move", "rename", "copy",
    "create", "install", "uninstall", "update", "start", "stop", "cancel",
    "execute", "run", "launch", "apply", "submit", "enqueue", "upload", "download",
    "save", "set_", "memory_", "delegate", "spawn", "task_plan", "shell",
)


def _is_read_only_delegation(tool_name: str, tool_args, *, review_only: bool) -> bool:
    """Return whether every delegated seat is read-only by contract."""
    if not isinstance(tool_args, dict):
        return False
    name = str(tool_name or "").strip().lower()
    if name == "delegate_task":
        tasks = [tool_args]
    elif name == "delegate_tasks":
        tasks = tool_args.get("tasks")
        if not isinstance(tasks, list) or not tasks:
            return False
    else:
        return False
    for task in tasks:
        if not isinstance(task, dict):
            return False
        role = str(task.get("role") or "").strip().lower()
        execution_mode = str(
            task.get("execution_mode") or "advisory"
        ).strip().lower()
        allowed_modes = {"reviewer", "review", "advisory"}
        if not review_only:
            allowed_modes.add("verification")
        if execution_mode not in allowed_modes:
            return False
        if review_only and role != "reviewer":
            return False
    return True


def tool_block_reason(record_or_id, tool_name: str, tool_args=None) -> str | None:
    """Fail closed when an operation state does not authorize side effects."""
    record = get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    name = str(tool_name or "").strip().lower()
    if record.get("state") in EXECUTION_STATES and record.get("execution_authorized"):
        if name in _EXECUTION_FLEET_CONTROL_EXACT:
            return None
        if (
            phase_gate_summary(record).get("must_review_before_more_work")
            and name not in _READ_ONLY_EXACT
        ):
            return (
                "A passed checklist phase gate requires independent review before "
                "more write-capable work or delegation. Begin review and yield."
            )
        if _workspace_change_policy(record) == "read_only":
            if name in _READ_ONLY_EXACT:
                return None
            if _is_read_only_delegation(name, tool_args, review_only=False):
                return None
            if name.startswith((
                "list_", "get_", "search_", "inspect_", "query_",
                "find_", "read_", "check_",
            )) and not any(marker in name for marker in (
                "download", "update", "install", "run", "start", "stop", "set_",
            )):
                return None
            return (
                "The managed operation contract is read-only; use bounded "
                "read tools or a verification/reviewer delegation and do not "
                "invoke write-capable tools"
            )
        return None
    if (
        record.get("state") == "reviewing"
        and _is_read_only_delegation(name, tool_args, review_only=True)
    ):
        # Review state deliberately blocks implementation, but an independent
        # reviewer committee still has to be launchable.  Validate every seat
        # before allowing the delegation service; its reviewer profiles remain
        # read-only and submit structured reports rather than workspace edits.
        if review_committee_satisfied(record):
            return (
                "The current independent reviewer committee already satisfies "
                "its seat and model-diversity requirements. Do not dispatch "
                "duplicate review seats; use the durable review summary to "
                "approve completion, accept bounded repair work, or block."
            )
        return None
    if name in _READ_ONLY_EXACT:
        return None
    if name.startswith(("list_", "get_", "search_", "inspect_", "query_", "find_", "read_", "check_")) and not any(marker in name for marker in ("download", "update", "install", "run", "start", "stop", "set_")):
        return None
    if any(marker in name for marker in _MUTATING_MARKERS):
        return f"managed operation {record.get('state')}: execution is not authorized; explicitly start or resume the operation first"
    return f"managed operation {record.get('state')}: unclassified tool {tool_name!r} is blocked fail-closed during read-only operation state"
