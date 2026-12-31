"""Wave 8 regression tests covering Auditor 2 defects #1, #5, #6, #7, #10, #13, #14, #15, #16."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import backup_order, model_route_cooling, storage_cleanup as cleanup
from agent_rocko.mailbox_wake_delivery import MailboxWakeDelivery
from agent_rocko.mailbox_wake_notice import MailboxWakeNotice, build_wake_entry, compute_wake_id
from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelUsage,
)
from agent_rocko.multi_head_consensus import (
    ConsensusPolicy,
    MultiHeadConsensusRunner,
    RouteSlotInfo,
    plan_consensus_heads,
)
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.published_skill_routing import (
    PublishedSkillRouteAuthority,
    PublishedSkillRouteIntegrityError,
    PublishedSkillRoutingError,
)
from agent_rocko.workflow_failure_recovery import WorkflowFailureRecovery
from agent_rocko.workflow_inbox import (
    active_inbox_consumers,
    inbox_consumer_lease_key,
    message_claimed_by_inbox_consumer,
)

from .test_orchestration_workflow import _Adapter, _Scenario
from .test_published_skill_routing import _Resolver, _fixture as _skill_fixture
from .test_workflow_failure_recovery import _policy as _recovery_policy, _scenario as _recovery_scenario
from .test_workflow_inbox import create as _create_inbox_workflow, intent as _inbox_intent, message as _inbox_message


def _req(request_id: str = "req-w8") -> ModelRequest:
    return ModelRequest(
        request_id=request_id,
        messages=(ModelMessage(role="user", content="Verify Wave 8 invariants."),),
    )


def _res(
    request_id: str,
    content: str,
    *,
    model: str = "local-qwen",
    privacy: str = "local_only",
) -> ModelExecutionResult:
    return ModelExecutionResult(
        request_id=request_id,
        provider_id="local.provider",
        endpoint_origin="http://127.0.0.1:18001",
        requested_model=model,
        observed_model=model,
        privacy=privacy,
        content=content,
        finish_reason="stop",
        usage=ModelUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
        started_at_ns=1_000_000,
        completed_at_ns=2_000_000,
        latency_ms=1.0,
        time_to_first_token_ms=0.5,
        stream_event_count=1,
        response_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
    )


# ---------------------------------------------------------------------------
# Defect #1 (CRITICAL): multi_head_consensus.py local_only privacy leak
# ---------------------------------------------------------------------------


def test_w8_01_local_only_fails_closed_when_no_local_routes_exist():
    remote_routes = [
        RouteSlotInfo(
            route_ref="cloud-claude",
            provider_id="anthropic.claude-sdk",
            model_name="claude-sonnet-5-6",
            privacy="remote_allowed",
            capacity=4,
            available_capacity=4,
        ),
        RouteSlotInfo(
            route_ref="cloud-gpt",
            provider_id="openai.codex-cli",
            model_name="gpt-6.3-astra",
            privacy="remote_allowed",
            capacity=4,
            available_capacity=4,
        ),
    ]
    policy = ConsensusPolicy(mode="best_of_n", width=2, pool_scope="local_only")

    with pytest.raises(
        ValueError,
        match="local_only consensus requires at least one eligible local_only model route",
    ):
        plan_consensus_heads(policy, remote_routes, default_route_ref="cloud-claude")

    # Empty route inventory also fails closed under local_only (never silently constructs remote fallback).
    with pytest.raises(
        ValueError,
        match="local_only consensus requires at least one eligible local_only model route",
    ):
        plan_consensus_heads(policy, (), default_route_ref="cloud-claude")

    called: list[str] = []
    runner = MultiHeadConsensusRunner()
    with pytest.raises(
        ValueError,
        match="local_only consensus requires at least one eligible local_only model route",
    ):
        runner.execute(
            _req("req-local-fail-closed"),
            policy=policy,
            execute_head=lambda req, ref, _c: (called.append(ref), _res(req.request_id, "leak"))[1],
            available_routes=remote_routes,
            default_route_ref="cloud-claude",
        )
    assert called == []


def test_w8_01_local_only_tie_breaker_never_leaks_to_remote_default_route():
    routes = [
        RouteSlotInfo(
            route_ref="cloud-default",
            provider_id="anthropic.claude-sdk",
            model_name="claude-sonnet-5-6",
            privacy="remote_allowed",
            capacity=4,
            available_capacity=4,
        ),
        RouteSlotInfo(
            route_ref="local-muse",
            provider_id="local.llama",
            model_name="muse-1.5",
            privacy="local_only",
            capacity=2,
            available_capacity=2,
        ),
    ]
    policy = ConsensusPolicy(
        mode="best_of_n",
        width=2,
        pool_scope="local_only",
        tie_breaker="on_disagreement",
        parent_request_id="req-tb-local",
    )
    called_routes: list[tuple[str, str]] = []

    def execute_head(req: ModelRequest, route_ref: str, _cancel):
        called_routes.append((req.request_id, route_ref))
        if req.request_id.endswith(".tie_breaker"):
            return _res(req.request_id, '{"winner_head_id": "head-2"}')
        return _res(req.request_id, f"local draft for {req.request_id}")

    runner = MultiHeadConsensusRunner()
    winner, receipt = runner.execute(
        _req("req-tb-local"),
        policy=policy,
        execute_head=execute_head,
        available_routes=routes,
        default_route_ref="cloud-default",
    )
    assert receipt is not None and receipt.tie_breaker_used is True
    assert winner.content == "local draft for req-tb-local.mh.head-2"
    # Every Stage 1 and Stage 2 call MUST stay on local-muse; cloud-default is never called.
    assert len(called_routes) == 3
    assert all(ref == "local-muse" for _rid, ref in called_routes)

    # When default_route_ref IS an eligible local_only route, Stage 2 uses it.
    routes_two_local = [
        *routes,
        RouteSlotInfo(
            route_ref="local-judge",
            provider_id="local.llama",
            model_name="qwen-judge",
            privacy="local_only",
            capacity=2,
            available_capacity=2,
        ),
    ]
    called_routes.clear()
    runner.execute(
        _req("req-tb-local-2"),
        policy=replace(policy, parent_request_id="req-tb-local-2"),
        execute_head=execute_head,
        available_routes=routes_two_local,
        default_route_ref="local-judge",
    )
    judge_calls = [ref for rid, ref in called_routes if rid.endswith(".tie_breaker")]
    assert judge_calls == ["local-judge"]


# ---------------------------------------------------------------------------
# Defect #5 (HIGH): multi_head_consensus.py capacity==0 & per-route semaphore
# ---------------------------------------------------------------------------


def test_w8_05_effective_slots_distinguishes_zero_saturated_from_negative_unknown():
    saturated = RouteSlotInfo(route_ref="local-busy", capacity=4, available_capacity=0, privacy="local_only")
    unknown = RouteSlotInfo(route_ref="local-unknown", capacity=4, available_capacity=-1, privacy="local_only")
    partial = RouteSlotInfo(route_ref="local-partial", capacity=4, available_capacity=2, privacy="local_only")

    assert saturated.effective_slots() == 1
    assert unknown.effective_slots() == 4
    assert partial.effective_slots() == 2

    plan = plan_consensus_heads(
        ConsensusPolicy(mode="best_of_n", width=3, pool_scope="local_only"),
        [saturated],
    )
    assert plan.max_parallelism == 1
    assert plan.sequential_fallback is True


def test_w8_05_per_route_semaphore_prevents_oversubscription_on_mixed_capacity_routes():
    routes = [
        RouteSlotInfo(
            route_ref="single-local",
            provider_id="lmstudio",
            model_name="qwen-local",
            privacy="local_only",
            capacity=1,
            available_capacity=1,
        ),
        RouteSlotInfo(
            route_ref="cloud-wide",
            provider_id="anthropic.claude-sdk",
            model_name="claude-sonnet-5-6",
            privacy="remote_allowed",
            capacity=4,
            available_capacity=4,
        ),
    ]
    policy = ConsensusPolicy(
        mode="best_of_n",
        width=4,
        pool_scope="diverse_families",
        tie_breaker="none",
        parent_request_id="req-sem",
    )
    plan = plan_consensus_heads(policy, routes)
    # 2 heads assigned to single-local (cap=1) + 2 heads assigned to cloud-wide (cap=4) -> max safe concurrency is 3.
    assert [h.route_ref for h in plan.heads].count("single-local") == 2
    assert [h.route_ref for h in plan.heads].count("cloud-wide") == 2
    assert plan.max_parallelism == 3

    lock = threading.Lock()
    active_by_route: dict[str, int] = {"single-local": 0, "cloud-wide": 0}
    peak_by_route: dict[str, int] = {"single-local": 0, "cloud-wide": 0}
    cloud_both_entered = threading.Barrier(2, timeout=5.0)

    def execute_head(req: ModelRequest, route_ref: str, _cancel):
        with lock:
            active_by_route[route_ref] += 1
            peak_by_route[route_ref] = max(peak_by_route[route_ref], active_by_route[route_ref])
        try:
            if route_ref == "cloud-wide":
                cloud_both_entered.wait()
            else:
                time.sleep(0.05)
        finally:
            with lock:
                active_by_route[route_ref] -= 1
        return _res(req.request_id, "same answer")

    runner = MultiHeadConsensusRunner()
    winner, receipt = runner.execute(
        _req("req-sem"),
        policy=policy,
        execute_head=execute_head,
        available_routes=routes,
    )
    assert winner.content == "same answer"
    assert receipt is not None
    assert peak_by_route["single-local"] == 1
    assert peak_by_route["cloud-wide"] == 2


# ---------------------------------------------------------------------------
# Defect #6 (HIGH) & #14 (MEDIUM): workflow_failure_recovery.py
# ---------------------------------------------------------------------------


def test_w8_06_round2_fallback_capsule_to_pool_route_succeeds_and_validates(tmp_path):
    scenario = _recovery_scenario(tmp_path, code="output_budget_exhausted", persistent=True, backup=True)
    # Round 1 switches workflow-wa -> backup (c2). Make backup fail too so Round 2 must move backup to a pool route!
    scenario.backup.route = replace(
        scenario.backup.route, provider_id="resolved.backup-worker", model="backup-model"
    )
    scenario.backup.reply = lambda _doc: (_ for _ in ()).throw(
        ModelProviderError("unsupported_tool_calls", "backup also failed")
    )
    pool_adapter = _Adapter(
        "worker", lambda doc: json.dumps({"worker": doc["assignment"]["workload_id"], "ok": True})
    )
    pool_adapter.route = replace(
        pool_adapter.route, provider_id="resolved.pool-third-worker", model="pool-third-model"
    )
    pool_adapter.native_tool_owner = False
    pool_adapter.context_tokens = 32768
    pool_adapter.host_only_exchange = True
    scenario.resolver.executors["model-route:pool-third"] = pool_adapter

    scenario.create(
        max_repair_rounds=4,
        failure_recovery=_recovery_policy(retry_once=False, fallback_capsules={"wa": ["backup"]}),
    )
    result = scenario.run()
    assert result["status"] == "accepted", result["reason"]

    r1_decision, = result["rounds"][1]["recovery"]["decisions"]
    assert r1_decision["from_capsule_id"] == "workflow-wa"
    assert r1_decision["to_capsule_id"] == "backup"
    assert "to_route_ref" not in r1_decision

    r2_decision, = result["rounds"][2]["recovery"]["decisions"]
    assert r2_decision["from_capsule_id"] == "backup"
    assert r2_decision["to_capsule_id"] == "backup"
    assert r2_decision["to_route_ref"] == "model-route:pool-third"
    assert len(pool_adapter.requests) == 1
    assert result["outputs"]["wa"]["capsule_id"] == "backup"

    # Negative security check: validate_plan still rejects a forged capsule/route pair or unapproved capsule.
    recovery = WorkflowFailureRecovery(SimpleNamespace(fabric=None))
    source = {"workload_id": "wa", "capsule_id": "c1", "role": "worker"}
    config = {"original_workloads": [source], "policy": {"failure_recovery": {"fallback_capsules": {"wa": ["c2"]}}}}
    r2_receipt = {
        "round_index": 2,
        "recovery": {
            "source_operation_id": "op-r1",
            "decisions": [
                {
                    "workload_id": "wa",
                    "from_capsule_id": "c2",
                    "to_capsule_id": "c2",
                    "code": "timeout",
                    "action": "fallback",
                    "to_route_ref": "model-route:pool-third",
                }
            ],
        },
    }
    valid_entry = {
        "round_index": 2,
        "context": {"original_workloads": [{**source, "capsule_id": "c2", "model_route_ref": "model-route:pool-third"}]},
    }
    recovery.validate_plan(config, valid_entry, [r2_receipt])

    # Forged primary capsule trying to use backup's route override MUST fail.
    mismatched_capsule = {
        "round_index": 2,
        "context": {"original_workloads": [{**source, "capsule_id": "c1", "model_route_ref": "model-route:pool-third"}]},
    }
    with pytest.raises(ValueError, match="unapproved"):
        recovery.validate_plan(config, mismatched_capsule, [r2_receipt])

    # Unapproved capsule c3 MUST fail even with a matching receipt.
    unapproved_receipt = {
        "round_index": 2,
        "recovery": {
            "source_operation_id": "op-r1",
            "decisions": [
                {
                    "workload_id": "wa",
                    "from_capsule_id": "c3",
                    "to_capsule_id": "c3",
                    "code": "timeout",
                    "action": "fallback",
                    "to_route_ref": "model-route:pool-third",
                }
            ],
        },
    }
    unapproved_entry = {
        "round_index": 2,
        "context": {"original_workloads": [{**source, "capsule_id": "c3", "model_route_ref": "model-route:pool-third"}]},
    }
    with pytest.raises(ValueError, match="unapproved"):
        recovery.validate_plan(config, unapproved_entry, [unapproved_receipt])


def test_w8_06_plan_does_not_mutate_backup_order_begin_when_validate_plan_fails(tmp_path, monkeypatch):
    scenario = _recovery_scenario(tmp_path, code="unsupported_tool_calls", persistent=True, backup=True)
    scenario.backup.route = replace(
        scenario.backup.route,
        provider_id="anthropic.claude-sdk",
        model="claude-sonnet-5-6",
        privacy="remote_allowed",
    )
    # Replace backup route ref with a CLI login route so backup_order wait_cli can pick it.
    del scenario.resolver.executors["model-route:backup"]
    scenario.resolver.executors["model-route:cli/claude"] = scenario.backup

    monkeypatch.setattr(model_route_cooling, "_rows", {})
    monkeypatch.setattr(model_route_cooling, "_ceilings", {})
    monkeypatch.setattr(backup_order, "_open", {})
    monkeypatch.setattr(backup_order, "_waited", type(backup_order._waited)())
    monkeypatch.setattr(backup_order, "saved", lambda _fabric=None, facts=None: ("wait_cli:10",))
    model_route_cooling.cool("anthropic.claude-sdk", seconds=60)

    scenario.resolver.route_statuses = lambda: [
        {
            "route_ref": ref,
            "published": True,
            "available_capacity": 2,
            "active_health": "rate_limited" if ref == "model-route:cli/claude" else None,
        }
        for ref in scenario.resolver.executors
    ]

    begin_calls: list[tuple] = []
    real_validate = scenario.controller.failure_recovery.validate_plan

    def fail_on_recovery_round(config, entry, rounds=()):
        if entry["round_index"] >= 1:
            raise ValueError("synthetic_validate_plan_failure")
        return real_validate(config, entry, rounds)

    monkeypatch.setattr(backup_order, "begin", lambda *a, **kw: begin_calls.append((a, kw)))
    monkeypatch.setattr(scenario.controller.failure_recovery, "validate_plan", fail_on_recovery_round)

    scenario.create(
        max_repair_rounds=2,
        failure_recovery=_recovery_policy(retry_once=False, privacy="remote_allowed"),
    )
    result = scenario.run()
    assert result["status"] == "blocked"
    assert "synthetic_validate_plan_failure" in result["reason"]
    assert begin_calls == []


def test_w8_14_wait_entry_fits_passes_route_host_to_route_ceiling(tmp_path, monkeypatch):
    from agent_rocko import endpoint_model_pool, workflow_failure_recovery as wfr

    scenario = _recovery_scenario(tmp_path, code="unsupported_tool_calls", persistent=True, backup=True)
    scenario.backup.route = replace(
        scenario.backup.route,
        provider_id="anthropic.claude-sdk",
        endpoint="https://host-a.example.test",
        model="claude-sonnet-5-6",
        privacy="remote_allowed",
    )
    del scenario.resolver.executors["model-route:backup"]
    scenario.resolver.executors["model-route:cli/claude"] = scenario.backup

    monkeypatch.setattr(model_route_cooling, "_rows", {})
    monkeypatch.setattr(model_route_cooling, "_ceilings", {})
    monkeypatch.setattr(backup_order, "_open", {})
    monkeypatch.setattr(backup_order, "_waited", type(backup_order._waited)())
    monkeypatch.setattr(backup_order, "saved", lambda _fabric=None, facts=None: ("wait_cli:10",))
    model_route_cooling.cool("anthropic.claude-sdk", seconds=60)

    # Learn a tiny ceiling on a DIFFERENT host (host-b) for the same provider+model:
    # Passing route_host ("https://host-a.example.test") must NOT confuse host-b's ceiling with host-a!
    model_route_cooling.learn_ceiling(
        "anthropic.claude-sdk",
        8000,
        origin="https://host-b.example.test",
        model="claude-sonnet-5-6",
    )
    monkeypatch.setattr(
        endpoint_model_pool,
        "route_host",
        lambda _resolver, ref: "https://host-a.example.test" if ref == "model-route:cli/claude" else None,
    )

    ceiling_calls: list[tuple] = []
    real_ceiling = wfr.route_ceiling

    def spy_ceiling(*args, **kwargs):
        ceiling_calls.append((args, kwargs))
        return real_ceiling(*args, **kwargs)

    monkeypatch.setattr(wfr, "route_ceiling", spy_ceiling)
    monkeypatch.setattr(backup_order, "begin", lambda *a, **kw: None)

    scenario.resolver.route_statuses = lambda: [
        {
            "route_ref": ref,
            "published": True,
            "available_capacity": 2,
            "active_health": "rate_limited" if ref == "model-route:cli/claude" else None,
        }
        for ref in scenario.resolver.executors
    ]

    scenario.create(
        max_repair_rounds=2,
        failure_recovery=_recovery_policy(retry_once=False, privacy="remote_allowed"),
    )
    result = scenario.run()
    # Every route_ceiling call for model-route:cli/claude MUST have included the 3rd route_host arg.
    claude_calls = [args for args, _kw in ceiling_calls if args[:2] == ("anthropic.claude-sdk", "claude-sonnet-5-6")]
    assert len(claude_calls) >= 1
    assert all(len(args) == 3 and args[2] == "https://host-a.example.test" for args in claude_calls)
    # Because host-b's 8000 ceiling did not falsely apply to host-a, wait_cli selected model-route:cli/claude!
    assert len(result["rounds"]) >= 2
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert decision["to_route_ref"] == "model-route:cli/claude"


# ---------------------------------------------------------------------------
# Defect #7 (HIGH) & #16 (MEDIUM): storage_cleanup.py
# ---------------------------------------------------------------------------


def test_w8_16_cache_part_respects_older_than_days_and_protects_recent_staging(tmp_path):
    root = tmp_path / "state"
    cache_dir = root / "cli-job-cache"
    cache_dir.mkdir(parents=True)

    fresh_part = cache_dir / ("a" * 16 + ".part")
    fresh_part.mkdir()
    (fresh_part / "objects").write_text("in-flight clone")

    old_part = cache_dir / ("b" * 16 + ".part")
    old_part.mkdir()
    (old_part / "objects").write_text("abandoned clone")
    past = time.time() - 30 * 86_400
    os.utime(old_part / "objects", (past, past))
    os.utime(old_part, (past, past))

    # Default keep settings (project_copy_days=7) protect fresh .part as recently_used and plan only old .part.
    planned_default = cleanup.plan(root, ["cli-job-cache"], mountinfo=tmp_path / "none")
    assert [item["id"] for item in planned_default["items"]] == [f"cli-job-cache/{'b' * 16}.part"]
    assert planned_default["rows"][0]["protected"]["recently_used"]["count"] == 1

    # Explicit older_than_days=7 behaves identically.
    planned_explicit = cleanup.plan(
        root, ["cli-job-cache"], {"older_than_days": 7}, mountinfo=tmp_path / "none"
    )
    assert [item["id"] for item in planned_explicit["items"]] == [f"cli-job-cache/{'b' * 16}.part"]
    assert planned_explicit["rows"][0]["protected"]["recently_used"]["count"] == 1

    # Explicit older_than_days=0 plans both fresh and old .part entries.
    planned_zero = cleanup.plan(
        root, ["cli-job-cache"], {"older_than_days": 0}, mountinfo=tmp_path / "none"
    )
    assert sorted(item["id"] for item in planned_zero["items"]) == [
        f"cli-job-cache/{'a' * 16}.part",
        f"cli-job-cache/{'b' * 16}.part",
    ]


def test_w8_07_apply_cache_keeps_lock_and_json_when_git_removal_fails(tmp_path, monkeypatch):
    root = tmp_path / "state"
    cache_dir = root / "cli-job-cache"
    key = "c" * 16
    git_dir = cache_dir / f"{key}.git"
    git_dir.mkdir(parents=True)
    stamp = git_dir / "ar-used"
    stamp.write_text("")
    past = time.time() - 30 * 86_400
    os.utime(stamp, (past, past))
    json_path = cache_dir / f"{key}.json"
    lock_path = cache_dir / f"{key}.lock"
    json_path.write_text("{}")
    lock_path.write_text("")

    planned = cleanup.plan(root, ["cli-job-cache"], {"older_than_days": 7}, mountinfo=tmp_path / "none")
    (item,) = planned["items"]
    volume = cleanup._Volume(root, tmp_path / "none")

    unlinked: list[str] = []
    real_stat = os.stat
    real_close = os.close

    class _FakeLock:
        def __init__(self, parent, name):
            self.parent, self.name = parent, name

        def __enter__(self):
            return True

        def __exit__(self, *_exc):
            return False

    def fake_stat(path, *, dir_fd=None, follow_symlinks=True):
        if dir_fd == 9991:
            return real_stat(cache_dir / path, follow_symlinks=follow_symlinks)
        if dir_fd == 9992:
            return real_stat(git_dir / path, follow_symlinks=follow_symlinks)
        return real_stat(path, follow_symlinks=follow_symlinks)

    def fake_unlink(path, *, dir_fd=None):
        if dir_fd == 9991:
            unlinked.append(path)
            os.remove(cache_dir / path)
            return
        raise AssertionError(f"unexpected unlink dir_fd={dir_fd}")

    def fake_close(fd):
        if fd in (9991, 9992):
            return
        real_close(fd)

    monkeypatch.setattr(cleanup, "FD_REMOVAL", True)
    monkeypatch.setattr(cleanup, "_HandleLock", _FakeLock)
    monkeypatch.setattr(cleanup, "_open_parent", lambda _v, _parts: 9991)
    monkeypatch.setattr(cleanup, "_open_folder", lambda _name, _parent, _dev: 9992)
    monkeypatch.setattr(cleanup.os, "stat", fake_stat)
    monkeypatch.setattr(cleanup.os, "unlink", fake_unlink)
    monkeypatch.setattr(cleanup.os, "close", fake_close)
    if "agent_rocko.cli_job_copy_cache" not in sys.modules:
        monkeypatch.setitem(sys.modules, "agent_rocko.cli_job_copy_cache", SimpleNamespace(USED_STAMP="ar-used"))

    # Case 1: _remove_at stops at deadline -> .json and .lock MUST NOT be deleted!
    monkeypatch.setattr(cleanup, "_remove_at", lambda *_a, **_kw: (64, "deadline"))
    res_fail = cleanup._apply_cache(root, volume, item, lambda: True)
    assert res_fail == {"deleted": False, "reason": "deadline", "freed_bytes": 64}
    assert unlinked == []
    assert json_path.exists() and lock_path.exists()

    # Case 2: _remove_at succeeds -> .json and .lock ARE cleanly deleted.
    monkeypatch.setattr(cleanup, "_remove_at", lambda *_a, **_kw: (128, None))
    res_ok = cleanup._apply_cache(root, volume, item, lambda: False)
    assert res_ok["deleted"] is True and res_ok["reason"] == "deleted"
    assert unlinked == [f"{key}.json", f"{key}.lock"]
    assert not json_path.exists() and not lock_path.exists()


# ---------------------------------------------------------------------------
# Defect #10 (HIGH) & #13 (MEDIUM): workflow_inbox.py & mailbox_wake_delivery.py
# ---------------------------------------------------------------------------


def test_w8_10_mailbox_wake_skips_active_repeat_inbox_messages_and_defers_under_lease(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    scenario.fabric.grant_visibility(
        grant_id="inbox-sender",
        subject_capsule_id="rocko",
        grantee_kind="capsule",
        grantee_id="workflow-wa",
        scope_kind="capsule",
        scope_id="rocko",
        permissions=("send_messages",),
        expires_at_ns=None,
        command_id="inbox-grant",
    )
    _create_inbox_workflow(scenario, count=2)

    notified_batches: list[list[str]] = []

    def fake_notify(*, capsule_id, notice, validate_notice, cancellation=None):
        capsule = scenario.fabric._chat_capsule(capsule_id)
        validate_notice(capsule.session, notice)
        notified_batches.append(list(notice.as_dict()["wake"]["message_ids"]))
        return {"status": "completed", "request_id": notice.request_id}

    scenario.fabric.notify = fake_notify
    wake = MailboxWakeDelivery(scenario.fabric, min_wake_interval_seconds=0.0)

    # Enqueue one inbox-owned assignment AND one unrelated status message.
    _inbox_message(scenario, "inbox-one", kind="assignment")
    _inbox_message(scenario, "wake-status", kind="status")

    consumers = active_inbox_consumers(scenario.fabric, "rocko")
    assert len(consumers) == 1
    assert consumers[0]["sender_capsule_id"] == "workflow-wa"

    # MailboxWakeDelivery MUST deliver only wake-status and leave inbox-one queued for WorkflowInbox.
    outcomes = wake.run_once()
    assert outcomes["rocko"]["status"] == "completed"
    assert notified_batches == [["wake-status"]]

    def _msg(mid: str):
        box = next(b for b in scenario.fabric.agent_graph.snapshot().mailboxes if b.owner_agent_id == "rocko")
        return next(m for m in box.messages if m.message_id == mid)

    assert _msg("wake-status").state == "acknowledged"
    assert _msg("inbox-one").state == "queued"
    assert message_claimed_by_inbox_consumer(_msg("inbox-one"), consumers) is True

    # A second wake scan sees no wakeable messages (only the inbox-owned one remains).
    assert wake._candidate_capsules() == []
    idle = wake.deliver_capsule("rocko")
    assert idle["status"] == "idle"
    assert idle["inbox_deferred_count"] == 1
    assert _msg("inbox-one").state == "queued"

    # WorkflowInbox captures inbox-one cleanly.
    journal = _inbox_intent(scenario)
    captured_1 = runtime.repetitions.inbox.capture(journal, 1)
    assert captured_1["message"]["message_id"] == "inbox-one"
    assert _msg("inbox-one").state == "acknowledged"

    # Crash-recovery protection: simulate capture interrupted after select_inbox + delivered (before acknowledged).
    _inbox_message(scenario, "inbox-two", kind="assignment")
    inbox = runtime.repetitions.inbox
    real_transition = inbox._transition
    interrupted_once = []

    def crash_after_delivered(state, selected, target):
        real_transition(state, selected, target)
        if target == "delivered" and not interrupted_once:
            interrupted_once.append(True)
            raise RuntimeError("interrupted before ack")

    inbox._transition = crash_after_delivered
    with pytest.raises(RuntimeError, match="interrupted before ack"):
        inbox.capture(journal, 2)
    inbox._transition = real_transition
    assert _msg("inbox-two").state == "delivered"

    # MailboxWakeDelivery MUST NOT steal the in-flight delivered inbox message!
    idle_mid = wake.deliver_capsule("rocko")
    assert idle_mid["status"] == "idle"
    assert idle_mid["inbox_deferred_count"] == 1
    assert _msg("inbox-two").state == "delivered"

    # WorkflowInbox finishes recovering inbox-two.
    captured_2 = inbox.capture(journal, 2)
    assert captured_2["message"]["message_id"] == "inbox-two"
    assert _msg("inbox-two").state == "acknowledged"

    # Once repeat.inbox has filled its count=2 quota, subsequent assignment messages ARE wakeable again!
    _inbox_message(scenario, "after-quota", kind="assignment")
    after_out = wake.deliver_capsule("rocko")
    assert after_out["status"] == "completed"
    assert after_out["message_ids"] == ["after-quota"]
    assert _msg("after-quota").state == "acknowledged"

    # Holding the shared inbox-consumer execution lease causes MailboxWakeDelivery to defer cleanly.
    _inbox_message(scenario, "while-leased", kind="status")
    with scenario.fabric.event_store.acquire_execution_lease(inbox_consumer_lease_key("rocko")):
        deferred = wake.deliver_capsule("rocko")
        assert deferred == {"status": "deferred", "reason": "inbox_consumer_active"}
        assert _msg("while-leased").state == "queued"

    # Once the lease is released, delivery proceeds normally.
    wake._next_eligible_at.pop("rocko", None)
    delivered = wake.deliver_capsule("rocko")
    assert delivered["status"] == "completed"
    assert _msg("while-leased").state == "acknowledged"


def test_w8_13_execute_notice_restores_resume_requested_when_still_paused(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.fabric.grant_visibility(
        grant_id="wake-sender",
        subject_capsule_id="rocko",
        grantee_kind="capsule",
        grantee_id="workflow-wa",
        scope_kind="capsule",
        scope_id="rocko",
        permissions=("send_messages",),
        expires_at_ns=None,
        command_id="wake-grant",
    )
    _inbox_message(scenario, "msg-1", kind="assignment")
    snapshot = scenario.fabric.agent_graph.snapshot()
    capsule = next(c for c in snapshot.capsules if c.capsule_id == "rocko")
    mailbox = next(b for b in snapshot.mailboxes if b.owner_agent_id == "rocko")
    msg = next(m for m in mailbox.messages if m.message_id == "msg-1")

    service = MailboxWakeDelivery(scenario.fabric, min_wake_interval_seconds=0.0)
    source_event = service._find_enqueue_event("rocko", msg.message_id, int(msg.sequence))
    assert source_event is not None
    entry = build_wake_entry(msg, sender_kind="agent")
    wake_payload = {
        "schema_version": 1,
        "wake_id": compute_wake_id("rocko", [entry]),
        "owner_capsule_id": "rocko",
        "hop_count": 0,
        "max_hops": 3,
        "message_ids": ["msg-1"],
        "messages": [entry],
    }
    notice = MailboxWakeNotice(source_event=source_event, wake=wake_payload)

    settled_calls: list[tuple] = []
    mode = {"behavior": "cancel"}

    def fake_notify(**_kw):
        if mode["behavior"] == "cancel":
            raise ModelExecutionCancelled(cancellation_reason="host_stopping")
        if mode["behavior"] == "error":
            raise RuntimeError("transient sqlite busy")
        return {"status": "completed", "request_id": notice.request_id}

    scenario.fabric.notify = fake_notify
    service._turn_status = lambda _cap, _rid: "paused"
    service._settle_batch_members = lambda *a, **kw: (settled_calls.append((a, kw)), 1)[1]
    service._record_processed_entries = lambda *_a, **_kw: None

    # 1. ModelExecutionCancelled with cancellation unset while persisted turn is still paused:
    #    MUST restore _resume_requested and MUST NOT cancel mailbox messages.
    res_cancel = service._execute_notice(
        capsule=capsule,
        notice=notice,
        members=[("msg-1", int(msg.sequence))],
        entries=[entry],
        cancellation=None,
        resuming=True,
    )
    assert res_cancel == {"status": "cancelled", "request_id": notice.request_id}
    assert service._resume_requested["rocko"] == notice.request_id
    assert settled_calls == []

    # 2. ModelExecutionCancelled with cancellation.is_set() True while persisted turn is still paused:
    service._resume_requested.clear()
    cancel_ev = threading.Event()
    cancel_ev.set()
    res_cancel_set = service._execute_notice(
        capsule=capsule,
        notice=notice,
        members=[("msg-1", int(msg.sequence))],
        entries=[entry],
        cancellation=cancel_ev,
        resuming=True,
    )
    assert res_cancel_set == {"status": "cancelled", "request_id": notice.request_id}
    assert service._resume_requested["rocko"] == notice.request_id
    assert settled_calls == []

    # 3. Transient Exception while persisted turn is still paused:
    #    MUST restore _resume_requested so approved turn retries after backoff instead of wedging!
    service._resume_requested.clear()
    mode["behavior"] = "error"
    res_err = service._execute_notice(
        capsule=capsule,
        notice=notice,
        members=[("msg-1", int(msg.sequence))],
        entries=[entry],
        cancellation=None,
        resuming=True,
    )
    assert res_err["status"] == "failed"
    assert service._resume_requested["rocko"] == notice.request_id
    assert settled_calls == []

    # 4. Verify non-paused cancellation still settles batch members normally.
    service._resume_requested.clear()
    service._turn_status = lambda _cap, _rid: "cancelled"
    mode["behavior"] = "cancel"
    res_real_cancel = service._execute_notice(
        capsule=capsule,
        notice=notice,
        members=[("msg-1", int(msg.sequence))],
        entries=[entry],
        cancellation=None,
        resuming=True,
    )
    assert res_real_cancel == {"status": "cancelled", "request_id": notice.request_id}
    assert "rocko" not in service._resume_requested
    assert len(settled_calls) == 1
    assert settled_calls[0][1]["target_state"] == "cancelled"


# ---------------------------------------------------------------------------
# Defect #15 (MEDIUM): published_skill_routing.py reject stale deactivated draft
# ---------------------------------------------------------------------------


def test_w8_15_review_rejects_stale_draft_after_skill_deactivation_while_approval_blocks(tmp_path):
    skill, metadata, assignment, _manifest = _skill_fixture()
    resolver = _Resolver(skill, metadata)
    authority = PublishedSkillRouteAuthority(tmp_path, resolver)

    draft = authority.prepare(
        draft_id="draft.stale-skill",
        assignment_id=assignment.assignment_id,
        phase=assignment.phase,
        role_id=assignment.role_id,
        skill_id=assignment.skill_id,
        review_evidence_sha256=assignment.review_evidence_sha256,
        created_by="capsule/rocko",
        created_at_ns=10,
    )

    # Deactivate / roll back the published skill before the draft is reviewed.
    resolver.active = False

    # Approval MUST still fail closed because the publication is no longer active.
    with pytest.raises(PublishedSkillRoutingError, match="not active"):
        authority.review(
            draft["draft_id"],
            review_id="review.approve-stale",
            expected_draft_sha256=draft["draft_sha256"],
            reviewed_by="capsule/reviewer",
            approved=True,
            reason="Should fail because skill is inactive.",
            reviewed_at_ns=20,
        )

    # Rejection MUST succeed so stale drafts can be closed cleanly without live publication.
    rejection = authority.review(
        draft["draft_id"],
        review_id="review.reject-stale",
        expected_draft_sha256=draft["draft_sha256"],
        reviewed_by="capsule/reviewer",
        approved=False,
        reason="Skill was deactivated/rolled back before activation.",
        reviewed_at_ns=21,
    )
    assert rejection["approved"] is False
    assert rejection["route_activated"] is False
    assert rejection["replayed"] is False
    assert authority.effective_manifest().assignments == ()
    assert authority.catalog()["recorded_route_count"] == 0
    assert authority.integrity_check()["status"] == "verified"

    # Rejection STILL validates structural assignment integrity (rejects corrupt draft assignment schema).
    corrupt_draft = {
        "schema_version": 1,
        "draft_id": "draft.corrupt",
        "assignment": {"assignment_id": "bad"},  # missing required fields
        "created_by": "capsule/rocko",
        "created_at_ns": 30,
        "takes_effect": "next_harness_start_after_independent_approval",
    }
    encoded = json.dumps(corrupt_draft, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    with sqlite3.connect(authority.database_path) as conn:
        conn.execute("INSERT INTO route_drafts VALUES (?,?,?)", ("draft.corrupt", digest, encoded))
        conn.commit()
    with pytest.raises(PublishedSkillRouteIntegrityError, match="assignment fields differ"):
        authority.review(
            "draft.corrupt",
            review_id="review.reject-corrupt",
            expected_draft_sha256=digest,
            reviewed_by="capsule/reviewer",
            approved=False,
            reason="Corrupt assignment must still fail structural validation.",
            reviewed_at_ns=31,
        )
