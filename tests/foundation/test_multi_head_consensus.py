from __future__ import annotations

import hashlib
import threading
import time

import pytest

from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelMessage,
    ModelRequest,
    ModelUsage,
)
from agent_rocko.multi_head_consensus import (
    ConsensusPolicy,
    MultiHeadConsensusRunner,
    RouteSlotInfo,
    plan_consensus_heads,
    validate_consensus_override,
)
from agent_rocko.settings_authority import SettingsAuthority


def _req(request_id: str = "req-parent") -> ModelRequest:
    return ModelRequest(
        request_id=request_id,
        messages=(ModelMessage(role="user", content="Explain safe locking."),),
    )


def _res(request_id: str, content: str, model: str = "claude-sonnet-5-6") -> ModelExecutionResult:
    return ModelExecutionResult(
        request_id=request_id,
        provider_id="anthropic.claude-sdk",
        endpoint_origin="https://api.anthropic.com",
        requested_model=model,
        observed_model=model,
        privacy="remote_allowed",
        content=content,
        finish_reason="stop",
        usage=ModelUsage(prompt_tokens=10, completion_tokens=12, total_tokens=22),
        started_at_ns=1_000_000,
        completed_at_ns=13_500_000,
        latency_ms=12.5,
        time_to_first_token_ms=4.0,
        stream_event_count=1,
        response_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
    )


def test_consensus_settings_persist_across_app_user_and_capsule_scopes(tmp_path):
    authority = SettingsAuthority(tmp_path)
    authority.apply(
        "app:agent-rocko",
        expected_revision=0,
        idempotency_key="app-consensus-1",
        changes=[
            {"operation": "set", "key": "consensus.mode", "value": "finder_skeptic"},
            {"operation": "set", "key": "consensus.width", "value": 3},
        ],
        actor_id="owner",
        observed_at_ns=100,
    )
    authority.apply(
        "capsule:rocko",
        expected_revision=0,
        idempotency_key="cap-consensus-1",
        changes=[
            {"operation": "set", "key": "consensus.mode", "value": "best_of_n"},
            {"operation": "set", "key": "consensus.pool_scope", "value": "diverse_families"},
            {"operation": "set", "key": "consensus.tie_breaker", "value": "always"},
            {"operation": "set", "key": "consensus.rejected_retention", "value": "save_for_review"},
        ],
        actor_id="rocko",
        observed_at_ns=200,
    )
    snap = authority.read(["app:agent-rocko", "user:user", "capsule:rocko"])
    by_key = {item["definition"]["key"]: item["effective_value"] for item in snap["items"]}
    policy = ConsensusPolicy.from_values(by_key, capsule_id="rocko", parent_request_id="req-1")
    assert policy.mode == "best_of_n"
    assert policy.width == 3
    assert policy.pool_scope == "diverse_families"
    assert policy.tie_breaker == "always"
    assert policy.rejected_retention == "save_for_review"


def test_mode_off_is_zero_overhead_passthrough():
    calls = []
    runner = MultiHeadConsensusRunner()
    policy = ConsensusPolicy(mode="off")

    def execute_head(req, route_ref, _cancel):
        calls.append((req.request_id, route_ref))
        return _res(req.request_id, "Single answer")

    winner, receipt = runner.execute(_req("req-off"), policy=policy, execute_head=execute_head)
    assert winner.content == "Single answer"
    assert receipt is None
    assert calls == [("req-off", "configured-default")]


def test_capacity_planner_handles_cloud_parallel_local_multislot_and_single_slot_sequential():
    # Single-slot LM Studio local endpoint -> sequential fallback (max_parallelism == 1)
    single_local = [RouteSlotInfo(route_ref="lmstudio:qwen", provider_id="lmstudio", privacy="local_only", capacity=1, available_capacity=1)]
    p_single = plan_consensus_heads(ConsensusPolicy(mode="best_of_n", width=3, pool_scope="local_only"), single_local)
    assert p_single.max_parallelism == 1
    assert p_single.sequential_fallback is True
    assert len(p_single.heads) == 3

    # Multi-slot local RTX 3090 (--parallel 4) -> full 3-way parallel
    multi_local = [RouteSlotInfo(route_ref="local.muse15", provider_id="local", privacy="local_only", capacity=4, available_capacity=4)]
    p_multi = plan_consensus_heads(ConsensusPolicy(mode="best_of_n", width=3, pool_scope="local_only"), multi_local)
    assert p_multi.max_parallelism == 3
    assert p_multi.sequential_fallback is False

    # Diverse families across mixed cloud + local routes
    mixed = [
        RouteSlotInfo(route_ref="claude-sonnet", provider_id="anthropic.claude-sdk", model_name="claude-sonnet-5-6", capacity=4, available_capacity=4),
        RouteSlotInfo(route_ref="agy-helium", provider_id="google.antigravity-cli", model_name="gemini-helium-high", capacity=6, available_capacity=6),
        RouteSlotInfo(route_ref="local.muse15", provider_id="local", model_name="muse-1.5", privacy="local_only", capacity=4, available_capacity=4),
    ]
    p_div = plan_consensus_heads(ConsensusPolicy(mode="best_of_n", width=3, pool_scope="diverse_families"), mixed)
    assert {h.route_ref for h in p_div.heads} == {"claude-sonnet", "agy-helium", "local.muse15"}
    assert p_div.max_parallelism == 3

    # local_only filters out remote cloud routes
    p_loc = plan_consensus_heads(ConsensusPolicy(mode="best_of_n", width=2, pool_scope="local_only"), mixed)
    assert all(h.route_ref == "local.muse15" for h in p_loc.heads)


def test_finder_skeptic_returns_only_winner_and_drops_rejected_in_receipt_only():
    streamed = []
    seen_req_ids = []
    runner = MultiHeadConsensusRunner()
    policy = ConsensusPolicy(mode="finder_skeptic", width=2, rejected_retention="receipt_only", parent_request_id="req-fs")

    def execute_head(req, route_ref, _cancel):
        seen_req_ids.append(req.request_id)
        if req.request_id.endswith(".skeptic"):
            return _res(req.request_id, "Tightened verified answer.")
        return _res(req.request_id, "Rough finder draft.")

    winner, receipt = runner.execute(
        _req("req-fs"),
        policy=policy,
        execute_head=execute_head,
        on_stream_event=streamed.append,
    )
    assert winner.request_id == "req-fs"
    assert winner.content == "Tightened verified answer."
    assert len(seen_req_ids) == 2
    assert all(rid != "req-fs" for rid in seen_req_ids)
    assert [ev.delta for ev in streamed] == ["Tightened verified answer."]
    assert receipt is not None
    d = receipt.as_dict()
    assert d["mode"] == "finder_skeptic"
    assert d["decision"] == "skeptic_revised"
    assert d["winner_head_id"] == "skeptic"
    assert d["rejected_count"] == 1
    assert "rejected_drafts" not in d


def test_best_of_n_disagreement_tie_breaker_and_save_for_review_retention():
    runner = MultiHeadConsensusRunner()
    policy = ConsensusPolicy(
        mode="best_of_n",
        width=3,
        tie_breaker="on_disagreement",
        rejected_retention="save_for_review",
        parent_request_id="req-bon",
    )
    routes = [RouteSlotInfo(route_ref="sonnet", provider_id="anthropic.claude-sdk", capacity=4, available_capacity=4)]
    active_count = 0
    max_concurrent = 0
    lock = threading.Lock()

    def execute_head(req, route_ref, _cancel):
        nonlocal active_count, max_concurrent
        if req.request_id.endswith(".tie_breaker"):
            return _res(req.request_id, '{"winner_head_id": "head-2"}')
        with lock:
            active_count += 1
            max_concurrent = max(max_concurrent, active_count)
        time.sleep(0.03)
        with lock:
            active_count -= 1
        return _res(req.request_id, f"Candidate from {req.request_id}")

    winner, receipt = runner.execute(_req("req-bon"), policy=policy, execute_head=execute_head, available_routes=routes)
    assert max_concurrent >= 2
    assert winner.request_id == "req-bon"
    assert winner.content == "Candidate from req-bon.mh.head-2"
    assert receipt is not None
    d = receipt.as_dict()
    assert d["tie_breaker_used"] is True
    assert d["decision"] == "tie_breaker"
    assert d["winner_head_id"] == "head-2"
    assert d["rejected_count"] == 2
    assert len(d["rejected_drafts"]) == 2
    assert {item["head_id"] for item in d["rejected_drafts"]} == {"head-1", "head-3"}


def test_best_of_n_deterministic_verifier_selects_passing_candidate():
    runner = MultiHeadConsensusRunner()
    policy = ConsensusPolicy(mode="best_of_n", width=3, tie_breaker="on_disagreement", parent_request_id="req-ver")

    def execute_head(req, _route, _cancel):
        if req.request_id.endswith("head-3"):
            return _res(req.request_id, '{"ok": true}')
        return _res(req.request_id, "not json")

    winner, receipt = runner.execute(
        _req("req-ver"),
        policy=policy,
        execute_head=execute_head,
        verifier=lambda r: r.content.startswith('{"ok":'),
    )
    assert winner.content == '{"ok": true}'
    assert receipt is not None
    assert receipt.decision == "verifier"
    assert receipt.winner_head_id == "head-3"
    assert receipt.tie_breaker_used is False


def test_cancellation_aborts_before_commit():
    runner = MultiHeadConsensusRunner()
    signal = threading.Event()
    signal.set()
    policy = ConsensusPolicy(mode="best_of_n", width=2)
    with pytest.raises(ModelExecutionCancelled):
        runner.execute(_req("req-cancel"), policy=policy, execute_head=lambda *a: _res("x", "y"), cancellation=signal)


def test_validate_consensus_override_bounds():
    assert validate_consensus_override({"mode": "best_of_n", "width": 3}) == {"mode": "best_of_n", "width": 3}
    with pytest.raises(ValueError, match="unsupported field"):
        validate_consensus_override({"mode": "off", "extra": 1})
    with pytest.raises(ValueError, match="width"):
        validate_consensus_override({"width": 9})


def test_consensus_route_slots_discovers_configured_model_routes_and_resolves_with_capsule_id():
    from types import SimpleNamespace
    from agent_rocko.model_provider import ModelRoute
    from agent_rocko.orchestrator_fabric import OrchestratorFabric

    resolved_calls = []

    class _FakeExecutor:
        def __init__(self, provider_id, model):
            self.route = ModelRoute(provider_id, "https://api.example.test", model, "remote_allowed")
            self.capacity = 4

        def execute(self, request, *, cancellation=None, on_stream_event=None):
            return _res(request.request_id, f"Answer from {self.route.provider_id}/{self.route.model}", model=self.route.model)

    executors = {
        "model-route:cli/codex": _FakeExecutor("openai.codex-cli", "gpt-6.3-astra"),
        "model-route:cli/claude": _FakeExecutor("anthropic.claude-sdk", "claude-sonnet-5-6"),
        "model-route:cli/grok": _FakeExecutor("xai.grok-cli", "grok-4.6"),
    }

    class _RealShapeResolver:
        def configured_model_routes(self):
            return [
                {"route_ref": "model-route:cli/codex", "provider_id": "openai.codex-cli", "model": "gpt-6.3-astra", "privacy": "remote_allowed", "capacity": 4},
                {"route_ref": "model-route:cli/claude", "provider_id": "anthropic.claude-sdk", "model": "claude-sonnet-5-6", "privacy": "remote_allowed", "capacity": 4},
                {"route_ref": "model-route:cli/grok", "provider_id": "xai.grok-cli", "model": "grok-4.6", "privacy": "remote_allowed", "capacity": 4},
            ]

        def route_statuses(self):
            return [
                {"route_ref": "model-route:cli/codex", "published": True, "available_capacity": 4, "state": "ready"},
                {"route_ref": "model-route:cli/claude", "published": True, "available_capacity": 3, "state": "ready"},
                {"route_ref": "model-route:cli/grok", "published": True, "available_capacity": 2, "state": "ready"},
            ]

        def resolve(self, model_route_ref: str, *, capsule_id: str, dispatch_id: str):
            resolved_calls.append((model_route_ref, capsule_id, dispatch_id))
            return executors[model_route_ref]

    fake_fabric = SimpleNamespace(
        model_route_execution_resolver=_RealShapeResolver(),
        _model_dispatch_id=lambda kind, cid, req_id: f"{kind}:{cid}:{req_id}",
    )
    fake_fabric._consensus_route_slots = OrchestratorFabric._consensus_route_slots.__get__(fake_fabric, OrchestratorFabric)
    fake_fabric._build_consensus_chat_execution = OrchestratorFabric._build_consensus_chat_execution.__get__(fake_fabric, OrchestratorFabric)

    capsule = SimpleNamespace(capsule_id="sub-orq-test", model_route_ref="model-route:cli/codex")
    primary = executors["model-route:cli/codex"]
    slots, default_ref = fake_fabric._consensus_route_slots(capsule, primary)
    assert default_ref == "model-route:cli/codex"
    assert {s.effective_family() for s in slots} == {"openai", "anthropic", "xai"}

    policy = ConsensusPolicy(mode="best_of_n", width=3, pool_scope="diverse_families", tie_breaker="none", parent_request_id="req-div")
    exec_cb = fake_fabric._build_consensus_chat_execution(capsule, "req-div", primary, policy)
    winner = exec_cb(_req("req-div"), None)
    assert winner is not None
    receipt = exec_cb.consensus_receipt
    assert receipt is not None
    assert len(set(receipt["models_used"])) == 3
    assert any(ref == "model-route:cli/claude" and cid == "sub-orq-test" for ref, cid, _ in resolved_calls)
    assert any(ref == "model-route:cli/grok" and cid == "sub-orq-test" for ref, cid, _ in resolved_calls)
