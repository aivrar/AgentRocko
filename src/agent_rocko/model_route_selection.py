"""Bounded pre-dispatch choice over existing route owners; never execute or load."""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Mapping

from .endpoint_model_pool import POOL_ROLES
from .inference_fleet_status import (
    MAX_FLEET_STATUS_MODEL_ROUTES,
    InferenceFleetStatusError,
    _model_route_statuses,
)
from .log_failure_note import note_failure


MAX_CANDIDATES = 16
# The context a backup route needs to carry on a chat or a workflow step: the one copy chat_model_backup,
# cli_route_spread and workflow_failure_recovery use.
BACKUP_MINIMUM_CONTEXT_TOKENS = 32_768
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")


class AgentToolsUnsupported(ValueError):
    """A route known not to take tool calls; `blocker` is a short reason for a plan's blocker list."""

    def __init__(self, message, blocker):
        super().__init__(message)
        self.blocker = blocker


def require_agent_tool_support(route, capability_ids):
    """Reject a known unsupported pairing without a provider probe or load.

    localtools1: a route whose row says agent_tools "no" (what AR's start options or a kept tools check say of a local
    model, or what an endpoint's model list advertises) is refused in plain words. A route not known either way
    passes, as before."""
    if (capability_ids and route.get('provider_id') == 'deepseek'
            and route.get('reasoning_effort') in {'low', 'high', 'max'}):
        raise AgentToolsUnsupported('This DeepSeek thinking route is text-only in AR: agent tools require '
            'DeepSeek reasoning Off (none). Select a compatible route before assigning tools',
            'DeepSeek agent tools require reasoning Off')
    if capability_ids and route.get('agent_tools') == 'no':
        from .route_tools import TOOLS_REASONS
        why = TOOLS_REASONS.get(route.get('agent_tools_reason'), "AR found that it does not take tool calls")
        raise AgentToolsUnsupported(f"This route's model can't take agent tools: {why}. Select a route that takes "
            'tool calls before assigning tools', "this route's model does not take tool calls")


def _refs(value, name, *, nonempty=False):
    if (not isinstance(value, (list, tuple)) or len(value) > MAX_CANDIDATES
            or (nonempty and not value)
            or any(not isinstance(v, str) or not _REF.fullmatch(v) for v in value)
            or len(set(value)) != len(value)):
        raise ValueError(f"{name} must contain {'1..16' if nonempty else 'at most 16'} unique route references")
    return list(value)


def normalize_selection(value):
    required = {"candidate_route_refs", "role", "minimum_context_tokens", "privacy"}
    if (not isinstance(value, Mapping) or not required <= set(value)
            or set(value) - required - {"exclude_route_refs"}):
        raise ValueError("Route selection requires an explicit candidate order, role, context and privacy")
    candidates = _refs(value["candidate_route_refs"], "candidate_route_refs", nonempty=True)
    excluded = _refs(value.get("exclude_route_refs", ()), "exclude_route_refs")
    if not set(excluded) <= set(candidates):
        raise ValueError("Excluded routes must belong to the explicit candidate list")
    if not isinstance(value["role"], str) or value["role"] not in POOL_ROLES:
        raise ValueError("Choose a supported model role")
    context = value["minimum_context_tokens"]
    if type(context) is not int or not 512 <= context <= 2_097_152:
        raise ValueError("minimum_context_tokens must be between 512 and 2097152")
    if value["privacy"] not in ("local_only", "remote_allowed"):
        raise ValueError("Choose local_only or explicitly allow remote routes")
    return {"candidate_route_refs": candidates, "exclude_route_refs": excluded,
            "role": value["role"], "minimum_context_tokens": context, "privacy": value["privacy"]}


def _line_length(status):
    if status.get('queueing_enabled') is not True:
        return None
    queued = status.get('queued_invocation_count')
    return queued if type(queued) is int and queued >= 0 else 0


def _valid_context(value):
    return value if type(value) is int and 512 <= value <= 2_097_152 else None


def select_model_route(
    selection,
    *,
    routes,
    statuses,
    minimum_context_by_route=None,
    prefer_context_above=None,
    prefer_native_tool_owner=False,
    context_ceiling_by_route=None,
    native_tool_owner_by_route=None,
):
    """Choose the first free preference, or else the shortest line, retaining why each other one lost.

    A full route that queues stays eligible: a call waits for its turn there.
    When `prefer_context_above` is set (for example after `context_budget_exhausted`), eligible routes with a
    strictly larger effective context ceiling (or same ceiling with native tool ownership when the failed route
    did not own its tools) are preferred ahead of equal- or smaller-window eligible routes; equal-window eligible
    routes remain the fallback when no larger-window eligible route exists.
    This snapshot is not a lease, route binding, health probe or quality rating.
    Existing creation/execution authorities must still validate and admit work.
    """
    criteria = normalize_selection(selection)
    prefer_above = _valid_context(prefer_context_above)
    def index(rows):
        if not isinstance(rows, (list, tuple)) or len(rows) > MAX_FLEET_STATUS_MODEL_ROUTES:
            raise ValueError("Route selection inventory exceeded its bound")
        result = {}
        for row in rows:
            if not isinstance(row, Mapping) or not isinstance(row.get("route_ref"), str):
                raise ValueError("Invalid route selection inventory")
            if row["route_ref"] in result:
                raise ValueError("Duplicate route selection inventory reference")
            result[row["route_ref"]] = row
        return result
    catalog, observations = index(routes), index(statuses)
    candidates = []
    best_choice = None
    for position, ref in enumerate(criteria["candidate_route_refs"]):
        route, status = catalog.get(ref), observations.get(ref)
        reasons = []
        context = None
        available = None
        effective = None
        queued = None
        has_admission = False
        health = None
        if ref in criteria["exclude_route_refs"]:
            reasons.append("excluded")
        if route is None:
            reasons.append("not_configured")
        else:
            privacy = route.get("privacy")
            if privacy not in {"local", "local_only", "remote_allowed"}:
                reasons.append("privacy_unknown")
            elif criteria["privacy"] == "local_only" and privacy == "remote_allowed":
                reasons.append("remote_not_allowed")
            if criteria["role"] not in route.get("supported_roles", ()):
                reasons.append("role_not_supported")
            # An owned llama server's total allocation is not per-slot context.
            raw_context = (None if status is None else status.get("request_context_tokens")) if (
                route.get("provider_id") == "agent-rocko-local"
            ) else route.get("context_tokens")
            context = _valid_context(raw_context)
            if context is None:
                reasons.append("context_unknown")
            elif context < (minimum_context_by_route or {}).get(ref, criteria["minimum_context_tokens"]):
                reasons.append("context_too_small")
        if status is None:
            reasons.append("availability_unknown")
        else:
            health = status.get("active_health")
            health = health if type(health) is bool else None
            raw_available = status.get("available_capacity")
            if type(raw_available) is int and 0 <= raw_available <= 128:
                available = raw_available
            effective = available
            has_admission = any(status.get(key) is not None for key in (
                "resource_admission", "local_model_admission", "effective_available_capacity"))
            if has_admission:
                try:
                    normalized = _model_route_statuses([status])[ref]
                    effective = normalized.get("effective_available_capacity", available)
                except InferenceFleetStatusError as noted:
                    note_failure("model_route_selection.resource_admission_failed",
                                 "A route's resource admission could not be read; the route was set aside as ineligible.",
                                 component="model_route_selection",
                                 error=noted, code="resource_admission_unknown", route_ref=ref,
                                 correlation={"route_ref": ref})
                    effective = None
                    reasons.append("resource_admission_unknown")
            if status.get("published") is not True:
                reasons.append("not_published")
            if health is False:
                reasons.append("unhealthy")
            if available is None:
                reasons.append("capacity_unknown")
            elif available == 0:
                cooldown = status.get('cooldown_seconds')
                if type(cooldown) in (int, float) and cooldown > 0:
                    reasons.append('rate_limited')
                else:
                    queued = _line_length(status)
                    if queued is None:
                        reasons.append('busy')
            elif effective == 0:
                queued = _line_length(status)
                if queued is None:
                    reasons.append("resource_admission_busy")
        eligible = not reasons
        if eligible:
            if prefer_above is not None:
                ceiling = _valid_context((context_ceiling_by_route or {}).get(ref))
                if ceiling is None and route is not None and route.get("provider_id") != "agent-rocko-local":
                    ceiling = (
                        _valid_context(route.get("context_ceiling"))
                        or _valid_context(route.get("model_context_tokens"))
                        or _valid_context(None if status is None else status.get("context_ceiling"))
                        or _valid_context(None if status is None else status.get("model_context_tokens"))
                    )
                if ceiling is None:
                    ceiling = context
                native = bool((native_tool_owner_by_route or {}).get(ref)) or bool(
                    route is not None and route.get("native_tool_owner")
                )
                if ceiling is not None and ceiling > prefer_above:
                    bucket = 0
                elif ceiling is not None and ceiling == prefer_above and native and not prefer_native_tool_owner:
                    bucket = 1
                elif ceiling is not None and ceiling == prefer_above:
                    bucket = 2
                else:
                    bucket = 3
            else:
                bucket = 0
            rank = (bucket, 0 if queued is None else 1, 0 if queued is None else queued, position)
            if best_choice is None or rank < best_choice[0]:
                best_choice = (rank, ref, queued is not None)
        candidates.append({"route_ref": ref, "eligible": eligible, "reasons": reasons,
                           "context_tokens": context, "available_capacity": available,
                           **({"queued_invocation_count": queued} if queued is not None else {}),
                           **({"effective_available_capacity": effective} if has_admission else {}),
                           "active_health": health,
                           **({'cooldown_seconds': status['cooldown_seconds']}
                              if status is not None and 'cooldown_seconds' in status else {})})
    selected = None if best_choice is None else best_choice[1]
    waits_in_line = False if best_choice is None else best_choice[2]
    result = {"schema_version": 1, "scope": "pre_dispatch", "criteria": criteria,
              "state": "selected" if selected else "unavailable", "selected_route_ref": selected,
              "selected_waits_in_line": waits_in_line,
              "candidates": candidates, "observed_at_ms": time.time_ns() // 1_000_000,
              "reservation_created": False, "active_probes_performed": False,
              "role_quality_assessed": False}
    result["selection_sha256"] = hashlib.sha256(json.dumps(result, sort_keys=True,
        ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()
    return result
