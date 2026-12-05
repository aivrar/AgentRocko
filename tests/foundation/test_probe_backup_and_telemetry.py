"""Tests for larger-window backup selection on context_budget_exhausted, chat duration_ms, and UI 401 failure kind."""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest

from agent_rocko import orchestrator_fabric
from agent_rocko.first_party_ui import (
    FirstPartyUiError,
    FirstPartyUiLimits,
    FirstPartyUiSessionAuthority,
)
from agent_rocko.log_failure import code_kind, failure_of
from agent_rocko.model_provider import ModelProviderError, ModelRoute
from agent_rocko.model_route_selection import select_model_route
from agent_rocko.operation_debug_log import OperationDebugLog

from .test_chat_model_backup import Failing, answering, capsule, failed_chat, host, notices, status

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "contracts/product/operation-debug-event.schema.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Fix 1: Larger-window backup selection on context_budget_exhausted
# ---------------------------------------------------------------------------


def test_context_budget_exhausted_prefers_strictly_larger_configured_window(tmp_path):
    first = Failing("provider.first", "grok-4.7", code="context_budget_exhausted")
    first.context_tokens = 131_072
    cli_same = answering("provider.cli_same", "codex-131k")
    hosted_large = answering("provider.hosted_large", "big-200k")
    fabric = host(
        tmp_path,
        [
            ("endpoint:first", first, {"context_tokens": 131_072, "usage_policy": "free_tier"}),
            ("model-route:cli/same", cli_same, {"context_tokens": 131_072}),
            ("endpoint:large", hosted_large, {"context_tokens": 200_000, "usage_policy": "free_tier"}),
        ],
    )
    failed_chat(fabric)
    assert [item.as_dict()["backup"]["next_route_ref"] for item in notices(fabric)] == ["endpoint:large"]
    assert len(hosted_large.requests) == 1 and cli_same.requests == []


def test_context_budget_exhausted_prefers_reported_larger_ceiling_like_claude_200k(tmp_path):
    first = Failing("provider.first", "codex-131k", code="context_budget_exhausted")
    grok = answering("provider.grok", "grok-131k")
    claude = answering("provider.claude", "claude-sonnet")
    fabric = host(
        tmp_path,
        [
            ("model-route:cli/codex", first, {"context_tokens": 131_072}),
            ("model-route:cli/grok", grok, {"context_tokens": 131_072}),
            ("model-route:cli/claude", claude, {"context_tokens": 131_072}),
        ],
    )

    def preview(row, _capsule_id):
        ref = row["route_ref"]
        route = ModelRoute(row["provider_id"], "https://example.test/cli", row["model"], "remote_allowed", native_cli=True)
        reported = 200_000 if ref == "model-route:cli/claude" else None
        return SimpleNamespace(route=route, context_tokens=row["context_tokens"], model_context_tokens=reported)

    fabric.model_route_execution_resolver.chat_window_executor = preview

    facts = {}
    chosen_context = fabric.chat_backups.next_route(
        capsule(fabric),
        failed_ref="model-route:cli/codex",
        tried={"provider.first"},
        money=False,
        failure_code="context_budget_exhausted",
        facts=facts,
    )
    assert chosen_context["route_ref"] == "model-route:cli/claude"
    assert facts["failed_context_ceiling"] == 131_072

    # Non-context failure keeps default ordering unchanged (grok comes first in list order).
    chosen_rate = fabric.chat_backups.next_route(
        capsule(fabric),
        failed_ref="model-route:cli/codex",
        tried={"provider.first"},
        money=False,
        failure_code="provider_rate_limited",
    )
    assert chosen_rate["route_ref"] == "model-route:cli/grok"


def test_context_budget_exhausted_prefers_native_tool_owner_at_equal_ceiling(tmp_path):
    first = Failing("provider.first", "model-first", code="context_budget_exhausted")
    cli_regular = answering("provider.regular", "cli-regular")
    hosted_native = answering("provider.native", "native-owner")
    fabric = host(
        tmp_path,
        [
            ("endpoint:first", first, {"context_tokens": 131_072, "usage_policy": "free_tier"}),
            ("model-route:cli/regular", cli_regular, {"context_tokens": 131_072}),
            ("endpoint:native", hosted_native, {"context_tokens": 131_072, "usage_policy": "free_tier", "native_tool_owner": True}),
        ],
    )

    chosen_context = fabric.chat_backups.next_route(
        capsule(fabric),
        failed_ref="endpoint:first",
        tried={"provider.first"},
        money=False,
        failure_code="context_budget_exhausted",
    )
    assert chosen_context["route_ref"] == "endpoint:native"

    # Non-context failure keeps CLI route ahead of hosted endpoint.
    chosen_other = fabric.chat_backups.next_route(
        capsule(fabric),
        failed_ref="endpoint:first",
        tried={"provider.first"},
        money=False,
        failure_code="provider_account_unavailable",
    )
    assert chosen_other["route_ref"] == "model-route:cli/regular"


def test_context_budget_exhausted_falls_back_to_equal_window_when_no_larger_eligible(tmp_path):
    first = Failing("provider.first", "model-first", code="context_budget_exhausted")
    small = answering("provider.small", "small-64k")
    equal_a = answering("provider.equal_a", "equal-a")
    equal_b = answering("provider.equal_b", "equal-b")
    large_down = answering("provider.large_down", "large-200k")
    fabric = host(
        tmp_path,
        [
            ("endpoint:first", first, {"context_tokens": 131_072, "usage_policy": "free_tier"}),
            ("model-route:cli/small", small, {"context_tokens": 65_536}),
            ("endpoint:equal-a", equal_a, {"context_tokens": 131_072, "usage_policy": "free_tier"}),
            ("endpoint:equal-b", equal_b, {"context_tokens": 131_072, "usage_policy": "free_tier"}),
            ("endpoint:large-down", large_down, {"context_tokens": 200_000, "usage_policy": "free_tier"}),
        ],
        statuses=[
            status("endpoint:first"),
            status("model-route:cli/small"),
            status("endpoint:equal-a"),
            status("endpoint:equal-b"),
            status("endpoint:large-down", active_health=False),
        ],
    )
    # 200K is unhealthy, so equal-window 131K wins over smaller 65K even though 65K is CLI tier 0.
    chosen = fabric.chat_backups.next_route(
        capsule(fabric),
        failed_ref="endpoint:first",
        tried={"provider.first"},
        money=False,
        failure_code="context_budget_exhausted",
    )
    assert chosen["route_ref"] == "endpoint:equal-a"


def test_non_context_failure_backup_ordering_is_100_percent_unchanged(tmp_path):
    first = Failing("provider.first", "model-first")
    cli_small = answering("provider.cli", "cli-64k")
    free_mid = answering("provider.free", "free-131k")
    paid_huge = answering("provider.paid", "paid-256k")
    fabric = host(
        tmp_path,
        [
            ("endpoint:first", first, {"context_tokens": 131_072, "usage_policy": "metered"}),
            ("endpoint:paid", paid_huge, {"context_tokens": 262_144, "usage_policy": "metered"}),
            ("endpoint:free", free_mid, {"context_tokens": 131_072, "usage_policy": "free_tier"}),
            ("model-route:cli/small", cli_small, {"context_tokens": 65_536}),
        ],
    )
    for code in (None, "provider_account_unavailable", "provider_rate_limited", "timeout", "transport_error"):
        chosen = fabric.chat_backups.next_route(
            capsule(fabric),
            failed_ref="endpoint:first",
            tried={"provider.first"},
            money=True,
            failure_code=code,
        )
        assert chosen["route_ref"] == "model-route:cli/small"


def test_select_model_route_prefer_context_above_and_default_compatibility():
    routes = [
        {"route_ref": "r:small", "provider_id": "p1", "model": "m1", "privacy": "remote_allowed",
         "supported_roles": ["worker"], "context_tokens": 65_536},
        {"route_ref": "r:equal", "provider_id": "p2", "model": "m2", "privacy": "remote_allowed",
         "supported_roles": ["worker"], "context_tokens": 131_072},
        {"route_ref": "r:native", "provider_id": "p3", "model": "m3", "privacy": "remote_allowed",
         "supported_roles": ["worker"], "context_tokens": 131_072, "native_tool_owner": True},
        {"route_ref": "r:large", "provider_id": "p4", "model": "m4", "privacy": "remote_allowed",
         "supported_roles": ["worker"], "context_tokens": 200_000},
    ]
    statuses = [
        {"route_ref": ref, "published": True, "available_capacity": 1, "active_health": True}
        for ref in ("r:small", "r:equal", "r:native", "r:large")
    ]
    criteria = {
        "candidate_route_refs": ["r:small", "r:equal", "r:native", "r:large"],
        "role": "worker",
        "minimum_context_tokens": 32_768,
        "privacy": "remote_allowed",
    }
    # Without prefer_context_above: first eligible wins as before.
    default_pick = select_model_route(criteria, routes=routes, statuses=statuses)
    assert default_pick["selected_route_ref"] == "r:small"

    # With prefer_context_above=131_072: strictly larger (200K) wins.
    larger_pick = select_model_route(criteria, routes=routes, statuses=statuses, prefer_context_above=131_072)
    assert larger_pick["selected_route_ref"] == "r:large"

    # If 200K is unhealthy: same-ceiling native_tool_owner wins over plain equal.
    statuses_no_large = [dict(s, active_health=False) if s["route_ref"] == "r:large" else dict(s) for s in statuses]
    native_pick = select_model_route(criteria, routes=routes, statuses=statuses_no_large, prefer_context_above=131_072)
    assert native_pick["selected_route_ref"] == "r:native"

    # If both 200K and native are unavailable: equal wins over smaller.
    statuses_equal_only = [
        dict(s, active_health=False) if s["route_ref"] in {"r:large", "r:native"} else dict(s) for s in statuses
    ]
    equal_pick = select_model_route(criteria, routes=routes, statuses=statuses_equal_only, prefer_context_above=131_072)
    assert equal_pick["selected_route_ref"] == "r:equal"


def test_orchestrator_fabric_tags_live_context_ceiling_on_context_budget_exhausted(tmp_path):
    first = Failing("provider.first", "grok-live-small", code="context_budget_exhausted")
    # Executor's live context_tokens is 65,536 even though catalog row says 131,072.
    first.context_tokens = 65_536
    same_as_live = answering("provider.same_live", "cli-64k")
    larger_than_live = answering("provider.larger", "hosted-131k")
    fabric = host(
        tmp_path,
        [
            ("endpoint:first", first, {"context_tokens": 131_072, "usage_policy": "free_tier"}),
            ("model-route:cli/64k", same_as_live, {"context_tokens": 65_536}),
            ("endpoint:131k", larger_than_live, {"context_tokens": 131_072, "usage_policy": "free_tier"}),
        ],
    )
    failed_chat(fabric)
    assert [item.as_dict()["backup"]["next_route_ref"] for item in notices(fabric)] == ["endpoint:131k"]
    assert len(larger_than_live.requests) == 1 and same_as_live.requests == []


# ---------------------------------------------------------------------------
# Fix 2: orchestrator.chat.completed duration_ms
# ---------------------------------------------------------------------------


def _read_log_rows(operation_log: OperationDebugLog) -> list[dict]:
    return list(operation_log.tail(limit=200))


def test_orchestrator_chat_completed_logs_real_monotonic_duration_ms(tmp_path, monkeypatch):
    worker = answering("provider.ok", "fast-model", ("Hello back.", ()))
    fabric = host(tmp_path, [("endpoint:ok", worker, {"usage_policy": "free_tier"})])

    # Verify with controlled monotonic clock: start at 100.000s, complete at 100.275s -> 275 ms.
    ticks = iter([100.000, 100.275])
    real_monotonic = orchestrator_fabric.time.monotonic

    def fake_monotonic():
        return next(ticks, 100.275)

    monkeypatch.setattr(orchestrator_fabric.time, "monotonic", fake_monotonic)
    result = fabric.chat(capsule_id="rocko", request_id="chat-dur-1", prompt="Measure this turn.")
    monkeypatch.setattr(orchestrator_fabric.time, "monotonic", real_monotonic)
    assert result["status"] == "completed"

    rows = _read_log_rows(fabric.operation_log)
    completed = [r for r in rows if r["event_type"] == "orchestrator.chat.completed"
                 and r["details"].get("request_id") == "chat-dur-1"]
    assert len(completed) == 1
    assert completed[0]["duration_ms"] == 275.0
    jsonschema.validate(completed[0], SCHEMA)

    # Also verify with real monotonic clock (unpatched): non-null, finite, >= 0.
    worker.responses.append(("Second reply.", ()))
    result2 = fabric.chat(capsule_id="rocko", request_id="chat-dur-2", prompt="Real clock turn.")
    assert result2["status"] == "completed"
    rows2 = _read_log_rows(fabric.operation_log)
    completed2 = [r for r in rows2 if r["event_type"] == "orchestrator.chat.completed"
                  and r["details"].get("request_id") == "chat-dur-2"]
    assert len(completed2) == 1
    assert isinstance(completed2[0]["duration_ms"], (int, float))
    assert completed2[0]["duration_ms"] >= 0
    jsonschema.validate(completed2[0], SCHEMA)


def test_orchestrator_chat_failed_logs_non_null_duration_ms(tmp_path):
    failing = Failing("provider.fail", "broken-model", code="privacy_violation")
    fabric = host(tmp_path, [("endpoint:fail", failing, {"usage_policy": "free_tier"})])
    with pytest.raises(ModelProviderError):
        fabric.chat(capsule_id="rocko", request_id="chat-fail-dur", prompt="Fail now.")
    rows = _read_log_rows(fabric.operation_log)
    failed_rows = [r for r in rows if r["event_type"] == "orchestrator.chat.failed"
                   and r["details"].get("request_id") == "chat-fail-dur"]
    assert len(failed_rows) == 1
    assert isinstance(failed_rows[0]["duration_ms"], (int, float))
    assert failed_rows[0]["duration_ms"] >= 0
    jsonschema.validate(failed_rows[0], SCHEMA)


# ---------------------------------------------------------------------------
# Fix 3: HTTP 401 ui.session_expired not misfiled as "clock" timeout
# ---------------------------------------------------------------------------


def test_ui_session_expired_http_401_classified_as_permission_not_clock():
    assert code_kind("ui.session_expired") == "permission"
    assert code_kind("ui.session_required") == "permission"
    assert code_kind("ui.csrf_required") == "permission"
    assert code_kind("session_expired") == "permission"

    rejected_row = {
        "event_type": "ui.request.rejected",
        "outcome": "rejected",
        "level": "WARNING",
        "message": "UI request was rejected",
        "details": {"error_code": "ui.session_expired", "operation": "service.request", "status": 401},
    }
    found = failure_of(rejected_row)
    assert found is not None
    assert found["kind"] == "permission"
    assert found["kind"] != "clock"
    assert found["code"] == "ui.session_expired"
    assert found["facts"] == {"http_status": 401}

    completed_row = {
        "event_type": "ui.request.completed",
        "outcome": "rejected",
        "level": "WARNING",
        "message": "UI request completed with rejection",
        "details": {"error_code": "ui.session_expired", "status": 401, "method": "GET", "path": "/api/ui/v1/state"},
    }
    found_completed = failure_of(completed_row)
    assert found_completed is not None
    assert found_completed["kind"] == "permission"
    assert found_completed["facts"] == {"http_status": 401}

    # Uncoded HTTP 401 on ui.request.* is permission (not clock, not input); HTTP 404 remains input.
    uncoded_401 = {
        "event_type": "ui.request.completed",
        "outcome": "rejected",
        "level": "WARNING",
        "message": "Unauthorized UI request",
        "details": {"error_code": None, "status": 401, "method": "GET", "path": "/api/ui/v1/state"},
    }
    assert failure_of(uncoded_401)["kind"] == "permission"
    uncoded_404 = {
        "event_type": "ui.request.completed",
        "outcome": "rejected",
        "level": "WARNING",
        "message": "Missing UI route",
        "details": {"error_code": None, "status": 404, "method": "GET", "path": "/missing"},
    }
    assert failure_of(uncoded_404)["kind"] == "input"


def test_real_first_party_ui_expired_session_stamps_permission_in_operation_log(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")

    def sink(event):
        log.emit(
            level="WARNING" if event["outcome"] == "rejected" else "INFO",
            event_type=event["event_type"],
            component="first_party_ui",
            message="UI session audit event",
            outcome=event["outcome"],
            details={"error_code": event["error_code"], **dict(event["details"])},
            duration_ms=event["duration_ms"],
        )
        return True

    authority = FirstPartyUiSessionAuthority(
        ("models:read",),
        limits=FirstPartyUiLimits(idle_timeout_ns=1_000_000_000, max_lifetime_ns=2_000_000_000),
        audit_sink=sink,
    )
    issued = authority.issue_or_resume(None, now_monotonic_ns=1_000)

    # Trigger line 647 (authorize after expiry) and audit_rejection.
    with pytest.raises(FirstPartyUiError) as admit_exc:
        authority.authorize(
            cookie_token=issued.cookie_token,
            csrf_token=issued.csrf_token,
            request_id="req-expired-admit",
            method="GET",
            path="/api/v1/state",
            query="",
            body_sha256=hashlib.sha256(b"").hexdigest(),
            request_bytes=0,
            require_csrf=False,
            now_monotonic_ns=5_000_000_000,
        )
    assert admit_exc.value.code == "ui.session_expired" and admit_exc.value.status == 401
    passed = authority.audit_rejection(admit_exc.value, request_id="req-expired-admit", operation="service.request")
    assert passed is not None and passed["passed_on_kind"] == "permission"

    # Trigger line 893 (cancel_request after expiry) and audit_rejection.
    with pytest.raises(FirstPartyUiError) as cancel_exc:
        authority.cancel_request(
            cookie_token=issued.cookie_token,
            csrf_token=issued.csrf_token,
            request_id="req-target",
            control_request_id="req-expired-cancel",
            now_monotonic_ns=5_000_000_000,
        )
    assert cancel_exc.value.code == "ui.session_expired" and cancel_exc.value.status == 401
    passed_cancel = authority.audit_rejection(cancel_exc.value, request_id="req-expired-cancel", operation="request.cancel")
    assert passed_cancel is not None and passed_cancel["passed_on_kind"] == "permission"

    rows = [r for r in _read_log_rows(log) if r["event_type"] == "ui.request.rejected"]
    assert len(rows) == 2
    for row in rows:
        assert row["failure"]["kind"] == "permission"
        assert row["failure"]["code"] == "ui.session_expired"
        assert row["failure"]["facts"] == {"http_status": 401}
        jsonschema.validate(row, SCHEMA)


@pytest.mark.parametrize(
    "code, expected_kind",
    [
        ("timeout", "clock"),
        ("timed_out", "clock"),
        ("task_timeout", "clock"),
        ("workflow_timeout", "clock"),
        ("deadline_exceeded", "clock"),
        ("gone_quiet", "clock"),
        ("thinking_too_long", "clock"),
        ("job_looping", "clock"),
        ("approval_expired", "clock"),
        ("lease_expired", "clock"),
        ("unexpired_token", None),
        ("authentication_failed", "provider"),
    ],
)
def test_real_timeouts_and_existing_classifications_preserved(code, expected_kind):
    assert code_kind(code) == expected_kind


# ---------------------------------------------------------------------------
# Dual-review regression tests
# ---------------------------------------------------------------------------


def test_sixteen_unhealthy_larger_routes_do_not_crowd_out_healthy_equal_window_route(tmp_path):
    first = Failing("provider.first", "model-first", code="context_budget_exhausted")
    unhealthy_large = [
        (f"endpoint:big-{i}", answering(f"provider.big.{i}", f"big-{i}"),
         {"context_tokens": 200_000, "usage_policy": "free_tier"})
        for i in range(16)
    ]
    equal_healthy = ("endpoint:equal-healthy", answering("provider.equal", "equal-131k"),
                     {"context_tokens": 131_072, "usage_policy": "free_tier"})
    statuses = [
        status("endpoint:first"),
        *(status(f"endpoint:big-{i}", active_health=False) for i in range(16)),
        status("endpoint:equal-healthy"),
    ]
    fabric = host(
        tmp_path,
        [("endpoint:first", first, {"context_tokens": 131_072, "usage_policy": "free_tier"}),
         *unhealthy_large, equal_healthy],
        statuses=statuses,
    )
    chosen = fabric.chat_backups.next_route(
        capsule(fabric),
        failed_ref="endpoint:first",
        tried={"provider.first"},
        money=False,
        failure_code="context_budget_exhausted",
    )
    assert chosen is not None and chosen["route_ref"] == "endpoint:equal-healthy"


def test_preview_property_error_falls_back_cleanly_to_catalog_ceiling(tmp_path):
    first = Failing("provider.first", "model-first", code="context_budget_exhausted")
    same = answering("provider.same", "same-131k")
    large = answering("provider.large", "large-200k")
    fabric = host(
        tmp_path,
        [
            ("endpoint:first", first, {"context_tokens": 131_072, "usage_policy": "free_tier"}),
            ("model-route:cli/same", same, {"context_tokens": 131_072}),
            ("endpoint:large", large, {"context_tokens": 200_000, "usage_policy": "free_tier"}),
        ],
    )

    class BrokenPreview:
        route = ModelRoute("provider.large", "https://example.test/v1", "large-200k", "remote_allowed")
        context_tokens = 200_000

        @property
        def model_context_tokens(self):
            raise RuntimeError("corrupted reported limits")

    fabric.model_route_execution_resolver.chat_window_executor = lambda row, _cid: (
        BrokenPreview() if row["route_ref"] == "endpoint:large" else None
    )
    chosen = fabric.chat_backups.next_route(
        capsule(fabric),
        failed_ref="endpoint:first",
        tried={"provider.first"},
        money=False,
        failure_code="context_budget_exhausted",
    )
    assert chosen is not None and chosen["route_ref"] == "endpoint:large"


def test_notify_route_resolution_failure_preserves_original_exception(tmp_path):
    from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
    from .test_notification_mediated_admission import _Host

    worker = answering("provider.first", "model-first")
    fabric = host(tmp_path, [("endpoint:first", worker, {"usage_policy": "free_tier"})])
    reporter = _Host(fabric, worker)
    fabric.model_route_execution_resolver.failure_codes["endpoint:first"] = "route_missing"
    with pytest.raises(ModelRouteExecutionUnavailable, match="unavailable"):
        fabric.notify(capsule_id="rocko", notice=reporter.notice, validate_notice=reporter.validate)


def test_explicit_stop_cancel_chat_logs_monotonic_duration_ms(tmp_path, monkeypatch):
    from .test_paused_chat_deadline_settlement import paused

    fabric, _broker, _worker, _calls, _pending, deadline = paused(tmp_path)
    monkeypatch.setattr(orchestrator_fabric.time, "time_ns", lambda: deadline - 1)

    ticks = iter([200.000, 200.042])
    real_monotonic = orchestrator_fabric.time.monotonic
    monkeypatch.setattr(orchestrator_fabric.time, "monotonic", lambda: next(ticks, 200.042))
    cancelled = fabric.cancel_chat(capsule_id="rocko", request_id="paused-deadline")
    monkeypatch.setattr(orchestrator_fabric.time, "monotonic", real_monotonic)
    assert cancelled["status"] == "cancelled" and cancelled["accepted"] is True

    rows = _read_log_rows(fabric.operation_log)
    stopped = [r for r in rows if r["event_type"] == "orchestrator.chat.cancelled"
               and r["details"].get("request_id") == "paused-deadline"]
    assert len(stopped) == 1
    assert stopped[0]["duration_ms"] == 42.0
    jsonschema.validate(stopped[0], SCHEMA)

