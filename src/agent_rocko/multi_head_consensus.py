"""One-agent, one-DB Multi-Head Consensus execution engine.

When enabled for an agent (or overridden on a single message), ONE agent on its
ONE isolated database fans a model call out across N parallel 'thinking heads'
from any eligible route(s) in the model pool (cloud routes concurrently up to
slot cap, multi-slot local llama-server up to --parallel capacity, single-slot
local endpoints sequentially or spilling across allowed pool routes without
capacity_exhausted).

Only the single accepted winning response is returned for the one canonical DB
commit (`chat.assistant.message`, semantic memory, and historical archive).
Rejected candidate drafts never enter chat history, memory, or archive.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
import hashlib
import json
import re
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from .model_provider import (
    CancellationSignal,
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelMessage,
    ModelRequest,
    ModelStreamEvent,
    ModelUsage,
)

CONSENSUS_MODES: tuple[str, ...] = ("off", "finder_skeptic", "best_of_n")
CONSENSUS_WIDTHS: tuple[int, ...] = (2, 3, 4)
CONSENSUS_POOL_SCOPES: tuple[str, ...] = ("any_pool", "local_only", "diverse_families")
CONSENSUS_TIE_BREAKERS: tuple[str, ...] = ("none", "on_disagreement", "always")
CONSENSUS_REJECTED_RETENTIONS: tuple[str, ...] = ("receipt_only", "save_for_review")
CONSENSUS_DECISIONS: tuple[str, ...] = (
    "unanimous",
    "majority",
    "skeptic_upheld",
    "skeptic_revised",
    "verifier",
    "judge",
    "tie_breaker",
    "fallback",
)
CONSENSUS_SETTING_KEYS: tuple[str, ...] = (
    "consensus.mode",
    "consensus.width",
    "consensus.pool_scope",
    "consensus.tie_breaker",
    "consensus.rejected_retention",
)
MAX_REJECTED_DRAFTS_SAVED = 4
MAX_REJECTED_PREVIEW_CHARS = 4000
_WHITESPACE_RE = re.compile(r"\s+")

_HEAD_ANGLE_NOTES: tuple[str, ...] = (
    "Focus angle 1 (Direct accuracy): verify every concrete fact, edge case, and constraint before answering concisely.",
    "Focus angle 2 (Adversarial check): actively test assumptions, look for subtle traps or missing failure paths, and give the tightest verified answer.",
    "Focus angle 3 (Independent synthesis): reason from first principles independently and ensure clarity, completeness, and zero unsupported claims.",
    "Focus angle 4 (Verification & bounds): double-check boundary conditions, contracts, and practical reversibility before answering.",
)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _normalize_for_agreement(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text.strip().lower())


def _safe_family(provider_id: str, model_name: str | None) -> str:
    provider = (provider_id or "").strip().lower()
    model = (model_name or "").strip().lower()
    for token in ("claude", "anthropic", "sonnet", "opus", "haiku"):
        if token in provider or token in model:
            return "anthropic"
    for token in ("gemini", "helium", "antigravity", "google"):
        if token in provider or token in model:
            return "google"
    for token in ("gpt", "openai", "codex", "sol", "astra", "luna"):
        if token in provider or token in model:
            return "openai"
    for token in ("grok", "xai"):
        if token in provider or token in model:
            return "xai"
    for token in ("muse", "qwen", "llama", "local", "lmstudio", "ollama"):
        if token in provider or token in model:
            return f"local:{model or provider or 'default'}"
    return provider or model or "unknown"


@dataclass(frozen=True)
class ConsensusPolicy:
    """Frozen effective Multi-Head Consensus policy for one turn."""

    mode: str = "off"
    width: int = 2
    pool_scope: str = "any_pool"
    tie_breaker: str = "on_disagreement"
    rejected_retention: str = "receipt_only"
    capsule_id: str = ""
    parent_request_id: str = ""

    def __post_init__(self) -> None:
        if self.mode not in CONSENSUS_MODES:
            raise ValueError(f"consensus.mode must be one of: {', '.join(CONSENSUS_MODES)}")
        if isinstance(self.width, bool) or not isinstance(self.width, int) or self.width not in CONSENSUS_WIDTHS:
            raise ValueError("consensus.width must be an integer in {2, 3, 4}")
        if self.pool_scope not in CONSENSUS_POOL_SCOPES:
            raise ValueError(f"consensus.pool_scope must be one of: {', '.join(CONSENSUS_POOL_SCOPES)}")
        if self.tie_breaker not in CONSENSUS_TIE_BREAKERS:
            raise ValueError(f"consensus.tie_breaker must be one of: {', '.join(CONSENSUS_TIE_BREAKERS)}")
        if self.rejected_retention not in CONSENSUS_REJECTED_RETENTIONS:
            raise ValueError(
                f"consensus.rejected_retention must be one of: {', '.join(CONSENSUS_REJECTED_RETENTIONS)}"
            )

    @property
    def enabled(self) -> bool:
        return self.mode != "off"

    @classmethod
    def from_values(
        cls,
        values: Mapping[str, Any] | None = None,
        *,
        override: Mapping[str, Any] | None = None,
        capsule_id: str = "",
        parent_request_id: str = "",
    ) -> ConsensusPolicy:
        raw = dict(values or {})

        def _pick(key: str, short_key: str, default: Any) -> Any:
            if override is not None and short_key in override and override[short_key] is not None:
                return override[short_key]
            if override is not None and key in override and override[key] is not None:
                return override[key]
            if key in raw and raw[key] is not None:
                return raw[key]
            if short_key in raw and raw[short_key] is not None:
                return raw[short_key]
            return default

        mode = str(_pick("consensus.mode", "mode", "off"))
        width_raw = _pick("consensus.width", "width", 2)
        if isinstance(width_raw, str) and width_raw.isdigit():
            width_raw = int(width_raw)
        pool_scope = str(_pick("consensus.pool_scope", "pool_scope", "any_pool"))
        tie_breaker = str(_pick("consensus.tie_breaker", "tie_breaker", "on_disagreement"))
        rejected_retention = str(
            _pick("consensus.rejected_retention", "rejected_retention", "receipt_only")
        )
        return cls(
            mode=mode,
            width=int(width_raw) if not isinstance(width_raw, bool) and isinstance(width_raw, int) else 2,
            pool_scope=pool_scope,
            tie_breaker=tie_breaker,
            rejected_retention=rejected_retention,
            capsule_id=capsule_id,
            parent_request_id=parent_request_id,
        )


def validate_consensus_override(raw: Any) -> dict[str, Any]:
    """Validate an optional per-message consensus override sent on chat action='send'."""
    if not isinstance(raw, Mapping):
        raise ValueError("consensus override must be a JSON object")
    allowed = {"mode", "width", "pool_scope", "tie_breaker", "rejected_retention"}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ValueError(f"consensus override has unsupported field(s): {', '.join(unknown)}")
    cleaned: dict[str, Any] = {}
    if "mode" in raw:
        mode = raw["mode"]
        if not isinstance(mode, str) or mode not in CONSENSUS_MODES:
            raise ValueError(f"consensus.mode must be one of: {', '.join(CONSENSUS_MODES)}")
        cleaned["mode"] = mode
    if "width" in raw:
        width = raw["width"]
        if isinstance(width, bool) or not isinstance(width, int) or width not in CONSENSUS_WIDTHS:
            raise ValueError("consensus.width must be an integer in {2, 3, 4}")
        cleaned["width"] = width
    if "pool_scope" in raw:
        scope = raw["pool_scope"]
        if not isinstance(scope, str) or scope not in CONSENSUS_POOL_SCOPES:
            raise ValueError(f"consensus.pool_scope must be one of: {', '.join(CONSENSUS_POOL_SCOPES)}")
        cleaned["pool_scope"] = scope
    if "tie_breaker" in raw:
        tb = raw["tie_breaker"]
        if not isinstance(tb, str) or tb not in CONSENSUS_TIE_BREAKERS:
            raise ValueError(f"consensus.tie_breaker must be one of: {', '.join(CONSENSUS_TIE_BREAKERS)}")
        cleaned["tie_breaker"] = tb
    if "rejected_retention" in raw:
        ret = raw["rejected_retention"]
        if not isinstance(ret, str) or ret not in CONSENSUS_REJECTED_RETENTIONS:
            raise ValueError(
                f"consensus.rejected_retention must be one of: {', '.join(CONSENSUS_REJECTED_RETENTIONS)}"
            )
        cleaned["rejected_retention"] = ret
    return cleaned


@dataclass(frozen=True)
class RouteSlotInfo:
    """Capacity-aware snapshot of one eligible route in the model pool."""

    route_ref: str
    provider_id: str = "default"
    model_name: str = ""
    privacy: str = "remote_allowed"  # "local_only" | "remote_allowed"
    capacity: int = 1
    available_capacity: int = 1
    family: str = ""

    def effective_family(self) -> str:
        return self.family or _safe_family(self.provider_id, self.model_name)

    def effective_slots(self) -> int:
        cap = max(1, int(self.capacity))
        avail = int(self.available_capacity)
        if avail < 0:
            return cap
        if avail == 0:
            return 1
        return max(1, min(cap, avail))


@dataclass(frozen=True)
class PlannedHead:
    head_id: str
    role: str  # "finder" | "skeptic" | "best_of" | "judge" | "tie_breaker"
    route_ref: str
    provider_id: str
    privacy: str
    angle_index: int


@dataclass(frozen=True)
class ConsensusPlan:
    heads: tuple[PlannedHead, ...]
    max_parallelism: int
    sequential_fallback: bool
    pool_scope: str


def plan_consensus_heads(
    policy: ConsensusPolicy,
    routes: Sequence[RouteSlotInfo],
    *,
    default_route_ref: str | None = None,
) -> ConsensusPlan:
    """Assign heads across eligible pool routes while respecting real slot capacity.

    - Cloud and multi-slot local endpoints fan out concurrently up to their slot caps.
    - Single-slot local endpoints (capacity == 1, e.g. LM Studio) automatically run
      sequentially (max_parallelism == 1) when no spill route is eligible, or spill
      across allowed pool routes without ever failing with capacity_exhausted.
    """
    eligible = list(routes)
    if policy.pool_scope == "local_only":
        local_only = [r for r in eligible if r.privacy == "local_only"]
        if not local_only:
            raise ValueError(
                "local_only consensus requires at least one eligible local_only model route"
            )
        eligible = local_only
    if not eligible:
        fallback_ref = default_route_ref or "configured-default"
        eligible = [RouteSlotInfo(route_ref=fallback_ref, capacity=1, available_capacity=1)]

    # Keep the agent's default route first when present so head-1 uses the primary route.
    if default_route_ref:
        eligible.sort(key=lambda r: (0 if r.route_ref == default_route_ref else 1, -r.effective_slots(), r.route_ref))

    head_count = policy.width if policy.mode == "best_of_n" else max(1, policy.width - 1)
    role = "best_of" if policy.mode == "best_of_n" else "finder"

    chosen: list[RouteSlotInfo] = []
    if policy.pool_scope == "diverse_families":
        seen_families: set[str] = set()
        for r in eligible:
            fam = r.effective_family()
            if fam not in seen_families:
                chosen.append(r)
                seen_families.add(fam)
                if len(chosen) >= head_count:
                    break
        idx = 0
        while len(chosen) < head_count:
            chosen.append(eligible[idx % len(eligible)])
            idx += 1
    else:
        # Spread across routes with free slots first (respecting real capacity), then wrap cleanly.
        remaining_slots = {r.route_ref: r.effective_slots() for r in eligible}
        for _ in range(head_count):
            picked = None
            for r in eligible:
                if remaining_slots[r.route_ref] > 0:
                    picked = r
                    remaining_slots[r.route_ref] -= 1
                    break
            if picked is None:
                picked = eligible[len(chosen) % len(eligible)]
            chosen.append(picked)

    planned = tuple(
        PlannedHead(
            head_id=f"head-{i + 1}",
            role=role,
            route_ref=r.route_ref,
            provider_id=r.provider_id,
            privacy=r.privacy,
            angle_index=i,
        )
        for i, r in enumerate(chosen)
    )

    # Calculate true safe concurrency: per-route min(assigned heads, effective_slots) summed across chosen routes.
    chosen_by_ref: dict[str, RouteSlotInfo] = {}
    head_counts: dict[str, int] = {}
    for c in chosen:
        chosen_by_ref[c.route_ref] = c
        head_counts[c.route_ref] = head_counts.get(c.route_ref, 0) + 1
    unique_capacity = sum(
        min(head_counts[ref], r.effective_slots())
        for ref, r in chosen_by_ref.items()
    )
    max_parallelism = max(1, min(len(planned), unique_capacity))
    sequential_fallback = len(planned) > 1 and max_parallelism == 1
    return ConsensusPlan(
        heads=planned,
        max_parallelism=max_parallelism,
        sequential_fallback=sequential_fallback,
        pool_scope=policy.pool_scope,
    )


@dataclass(frozen=True)
class HeadCandidate:
    head_id: str
    role: str
    route_ref: str
    provider_id: str
    request_id: str
    status: str  # "accepted" | "rejected" | "failed" | "cancelled"
    content_sha256: str | None = None
    observed_model: str | None = None
    finish_reason: str | None = None
    usage: ModelUsage | None = None
    latency_ms: float | None = None
    error_code: str | None = None
    content_preview: str | None = None


@dataclass(frozen=True)
class ConsensusReceipt:
    """Compact, strictly bounded metadata persisted alongside the single winning turn."""

    mode: str
    width: int
    pool_scope: str
    tie_breaker: str
    rejected_retention: str
    head_count: int
    agreeing_heads: int
    winner_head_id: str
    winner_route_ref: str
    winner_content_sha256: str
    decision: str
    tie_breaker_used: bool
    rejected_count: int
    models_used: tuple[str, ...]
    latency_ms: float
    sequential_fallback: bool = False
    rejected_drafts: tuple[Mapping[str, str], ...] = ()
    schema_version: int = 1

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "mode": self.mode,
            "width": self.width,
            "pool_scope": self.pool_scope,
            "tie_breaker": self.tie_breaker,
            "rejected_retention": self.rejected_retention,
            "head_count": self.head_count,
            "agreeing_heads": self.agreeing_heads,
            "winner_head_id": self.winner_head_id,
            "winner_route_ref": self.winner_route_ref,
            "winner_content_sha256": self.winner_content_sha256,
            "decision": self.decision,
            "tie_breaker_used": self.tie_breaker_used,
            "rejected_count": self.rejected_count,
            "models_used": list(self.models_used[:8]),
            "latency_ms": round(max(0.0, float(self.latency_ms)), 3),
            "sequential_fallback": self.sequential_fallback,
        }
        if self.rejected_retention == "save_for_review" and self.rejected_drafts:
            payload["rejected_drafts"] = [
                {
                    "head_id": str(item["head_id"])[:64],
                    "route_ref": str(item["route_ref"])[:160],
                    "preview": str(item["preview"])[:MAX_REJECTED_PREVIEW_CHARS],
                }
                for item in self.rejected_drafts[:MAX_REJECTED_DRAFTS_SAVED]
            ]
        return payload


def _augment_request_with_note(
    request: ModelRequest,
    *,
    head_request_id: str,
    host_note: str,
) -> ModelRequest:
    messages = list(request.messages) + [ModelMessage(role="system", content=host_note)]
    return replace(
        request,
        request_id=head_request_id,
        messages=tuple(messages),
        stream=False,
    )


def _extract_judge_choice(text: str, candidate_ids: Sequence[str]) -> tuple[str | None, str | None]:
    """Parse optional JSON verdict from a Judge/Tie-Breaker head: {winner_head_id, answer?}."""
    stripped = text.strip()
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(stripped[start : end + 1])
            if isinstance(parsed, dict):
                chosen = parsed.get("winner_head_id")
                answer = parsed.get("answer")
                if isinstance(chosen, str) and chosen in candidate_ids:
                    return chosen, answer if isinstance(answer, str) and answer.strip() else None
        except Exception:
            pass
    for cid in candidate_ids:
        if cid in stripped:
            return cid, None
    return None, None


class MultiHeadConsensusRunner:
    """Host-internal runner executing multi-head candidates in memory for ONE agent."""

    def execute(
        self,
        request: ModelRequest,
        *,
        policy: ConsensusPolicy,
        execute_head: Callable[[ModelRequest, str, CancellationSignal | None], ModelExecutionResult],
        available_routes: Sequence[RouteSlotInfo] = (),
        default_route_ref: str | None = None,
        verifier: Callable[[ModelExecutionResult], bool] | None = None,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> tuple[ModelExecutionResult, ConsensusReceipt | None]:
        """Run multi-head consensus and return ONLY the single accepted winner + compact receipt."""
        if not policy.enabled:
            result = execute_head(request, default_route_ref or "configured-default", cancellation)
            return result, None

        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled(cancellation_reason="cancelled")

        started = time.monotonic()
        plan = plan_consensus_heads(policy, available_routes, default_route_ref=default_route_ref)
        parent_id = policy.parent_request_id or request.request_id
        eligible_routes = (
            [r for r in available_routes if r.privacy == "local_only"]
            if policy.pool_scope == "local_only"
            else list(available_routes)
        )
        eligible_route_refs = (
            {r.route_ref for r in eligible_routes}
            if available_routes
            else {h.route_ref for h in plan.heads}
        )
        route_slots: dict[str, int] = {}
        for r in eligible_routes:
            slots = r.effective_slots()
            if r.route_ref not in route_slots:
                route_slots[r.route_ref] = slots
            else:
                route_slots[r.route_ref] = min(route_slots[r.route_ref], slots)
        route_semaphores: dict[str, threading.BoundedSemaphore] = {
            ref: threading.BoundedSemaphore(route_slots.get(ref, 1))
            for ref in {head.route_ref for head in plan.heads}
        }

        # Stage 1: Execute planned candidate heads (parallel up to safe slot capacity; sequential for 1-slot local).
        raw_results: dict[str, tuple[PlannedHead, ModelExecutionResult | None, Exception | None, float]] = {}

        def _run_one(head: PlannedHead) -> tuple[PlannedHead, ModelExecutionResult | None, Exception | None, float]:
            if cancellation is not None and cancellation.is_set():
                return head, None, ModelExecutionCancelled(cancellation_reason="cancelled"), 0.0
            sem = route_semaphores[head.route_ref]
            sem.acquire()
            try:
                t0 = time.monotonic()
                if cancellation is not None and cancellation.is_set():
                    return head, None, ModelExecutionCancelled(cancellation_reason="cancelled"), 0.0
                head_req_id = f"{parent_id}.mh.{head.head_id}"
                note = _HEAD_ANGLE_NOTES[head.angle_index % len(_HEAD_ANGLE_NOTES)]
                head_req = _augment_request_with_note(request, head_request_id=head_req_id, host_note=note)
                try:
                    res = execute_head(head_req, head.route_ref, cancellation)
                    return head, res, None, (time.monotonic() - t0) * 1000.0
                except Exception as exc:
                    return head, None, exc, (time.monotonic() - t0) * 1000.0
            finally:
                sem.release()

        if plan.max_parallelism <= 1 or len(plan.heads) == 1:
            for head in plan.heads:
                h, res, err, ms = _run_one(head)
                raw_results[h.head_id] = (h, res, err, ms)
                if isinstance(err, ModelExecutionCancelled):
                    raise err
        else:
            with ThreadPoolExecutor(max_workers=plan.max_parallelism, thread_name_prefix="ar-consensus") as pool:
                futures = [pool.submit(_run_one, head) for head in plan.heads]
                for fut in as_completed(futures):
                    h, res, err, ms = fut.result()
                    raw_results[h.head_id] = (h, res, err, ms)
            if cancellation is not None and cancellation.is_set():
                raise ModelExecutionCancelled(cancellation_reason="cancelled")

        succeeded: list[tuple[PlannedHead, ModelExecutionResult, float]] = []
        failed_errors: list[Exception] = []
        for head in plan.heads:
            _, res, err, ms = raw_results[head.head_id]
            if res is not None and res.content.strip():
                succeeded.append((head, res, ms))
            elif err is not None:
                failed_errors.append(err)

        if not succeeded:
            if failed_errors:
                raise failed_errors[0]
            raise RuntimeError("all consensus heads returned empty responses")

        winner_head_id: str = succeeded[0][0].head_id
        winner_route_ref: str = succeeded[0][0].route_ref
        winner_result: ModelExecutionResult = succeeded[0][1]
        decision = "fallback"
        agreeing_heads = 1
        tie_breaker_used = False
        extra_models: list[str] = []
        rejected_items: list[tuple[str, str, str]] = []
        total_heads_run = len(plan.heads)

        if policy.mode == "finder_skeptic":
            # Stage 2: Adversarial Skeptic cross-examines Stage 1 finder candidate(s).
            skeptic_route = (
                plan.heads[-1].route_ref if len(plan.heads) > 1 else plan.heads[0].route_ref
            )
            if eligible_routes and len(eligible_routes) > 1:
                for r in eligible_routes:
                    if r.route_ref != succeeded[0][0].route_ref:
                        skeptic_route = r.route_ref
                        break
            finder_block = "\n\n".join(
                f"[{h.head_id} | route={h.route_ref} | sha256={_sha256_text(r.content)[:12]}]\n{r.content}"
                for h, r, _ in succeeded
            )
            skeptic_note = (
                "Host Adversarial Skeptic review (Stage 2 of Multi-Head Consensus). "
                "Critically examine the Stage 1 candidate answer(s) below for errors, unsupported claims, "
                "or missed edge cases. Return ONLY the single final best answer for the user (either upholding "
                "the strongest candidate cleanly or providing the corrected, tightened answer). "
                "Do not mention internal heads or meta-commentary unless helpful.\n\n"
                f"Stage 1 candidate(s):\n{finder_block}"
            )
            skeptic_req = _augment_request_with_note(
                request,
                head_request_id=f"{parent_id}.mh.skeptic",
                host_note=skeptic_note,
            )
            total_heads_run += 1
            try:
                skeptic_res = execute_head(skeptic_req, skeptic_route, cancellation)
                if skeptic_res.content.strip():
                    skeptic_norm = _normalize_for_agreement(skeptic_res.content)
                    matched = sum(
                        1 for _, r, _ in succeeded if _normalize_for_agreement(r.content) == skeptic_norm
                    )
                    winner_head_id = "skeptic"
                    winner_route_ref = skeptic_route
                    winner_result = skeptic_res
                    agreeing_heads = matched + 1
                    decision = "skeptic_upheld" if matched > 0 else "skeptic_revised"
                    extra_models.append(skeptic_res.observed_model or skeptic_route)
                    for h, r, _ in succeeded:
                        rejected_items.append((h.head_id, h.route_ref, r.content))
                else:
                    agreeing_heads = 1
                    decision = "fallback"
            except ModelExecutionCancelled:
                raise
            except Exception:
                # Skeptic failure degrades safely to the verified Stage 1 winner.
                agreeing_heads = 1
                decision = "fallback"
                for h, r, _ in succeeded[1:]:
                    rejected_items.append((h.head_id, h.route_ref, r.content))
        else:
            # Parallel Best-of-N selection:
            # 1. Deterministic verifier callback (highest signal when tests/schema exist).
            verified_winner = None
            if verifier is not None:
                for h, r, _ in succeeded:
                    try:
                        if verifier(r):
                            verified_winner = (h, r)
                            break
                    except Exception:
                        continue

            if verified_winner is not None:
                winner_head_id = verified_winner[0].head_id
                winner_route_ref = verified_winner[0].route_ref
                winner_result = verified_winner[1]
                decision = "verifier"
                agreeing_heads = 1
                for h, r, _ in succeeded:
                    if h.head_id != winner_head_id:
                        rejected_items.append((h.head_id, h.route_ref, r.content))
            else:
                # 2. Check normalized agreement buckets across successful heads.
                buckets: dict[str, list[tuple[PlannedHead, ModelExecutionResult]]] = {}
                for h, r, _ in succeeded:
                    key = _normalize_for_agreement(r.content)
                    buckets.setdefault(key, []).append((h, r))
                top_bucket = max(buckets.values(), key=len)
                agreeing_heads = len(top_bucket)
                unanimous = len(succeeded) >= 2 and agreeing_heads == len(succeeded)
                majority = len(succeeded) >= 2 and agreeing_heads > len(succeeded) / 2.0

                needs_tie_breaker = (
                    policy.tie_breaker == "always"
                    or (policy.tie_breaker == "on_disagreement" and not unanimous and len(succeeded) >= 2)
                )

                if not needs_tie_breaker:
                    winner_head_id = top_bucket[0][0].head_id
                    winner_route_ref = top_bucket[0][0].route_ref
                    winner_result = top_bucket[0][1]
                    decision = "unanimous" if unanimous else ("majority" if majority else "fallback")
                    for h, r, _ in succeeded:
                        if h.head_id != winner_head_id:
                            rejected_items.append((h.head_id, h.route_ref, r.content))
                else:
                    # Run one in-memory Judge / Tie-Breaker head over candidate answers.
                    tie_breaker_used = True
                    total_heads_run += 1
                    judge_route = (
                        default_route_ref
                        if default_route_ref and default_route_ref in eligible_route_refs
                        else succeeded[0][0].route_ref
                    )
                    candidate_ids = [h.head_id for h, _, _ in succeeded]
                    cand_block = "\n\n".join(
                        f"[{h.head_id} | route={h.route_ref}]\n{r.content}"
                        for h, r, _ in succeeded
                    )
                    judge_note = (
                        "Host Tie-Breaker Judge (Multi-Head Consensus). Compare the independent candidate "
                        "answers below for accuracy, completeness, and safety. Output a JSON object with keys "
                        '"winner_head_id" (one of ' + ", ".join(candidate_ids) + ') and optional "answer" '
                        "(only if you synthesize a cleaner correction; otherwise omit answer to accept the chosen head verbatim).\n\n"
                        f"Candidates:\n{cand_block}"
                    )
                    judge_req = _augment_request_with_note(
                        request,
                        head_request_id=f"{parent_id}.mh.tie_breaker",
                        host_note=judge_note,
                    )
                    try:
                        judge_res = execute_head(judge_req, judge_route, cancellation)
                        chosen_id, synthesized = _extract_judge_choice(judge_res.content, candidate_ids)
                        extra_models.append(judge_res.observed_model or judge_route)
                        by_id = {h.head_id: (h, r) for h, r, _ in succeeded}
                        if chosen_id is not None and chosen_id in by_id:
                            win_h, win_r = by_id[chosen_id]
                            winner_head_id = chosen_id
                            winner_route_ref = win_h.route_ref
                            winner_result = (
                                replace(win_r, content=synthesized) if synthesized else win_r
                            )
                            decision = "tie_breaker" if not majority else "judge"
                        elif judge_res.content.strip():
                            winner_head_id = "tie_breaker"
                            winner_route_ref = judge_route
                            winner_result = judge_res
                            decision = "tie_breaker"
                        else:
                            winner_head_id = top_bucket[0][0].head_id
                            winner_route_ref = top_bucket[0][0].route_ref
                            winner_result = top_bucket[0][1]
                            decision = "majority" if majority else "fallback"
                    except ModelExecutionCancelled:
                        raise
                    except Exception:
                        winner_head_id = top_bucket[0][0].head_id
                        winner_route_ref = top_bucket[0][0].route_ref
                        winner_result = top_bucket[0][1]
                        decision = "majority" if majority else "fallback"

                    for h, r, _ in succeeded:
                        if h.head_id != winner_head_id:
                            rejected_items.append((h.head_id, h.route_ref, r.content))

        # Bind final winning result to the canonical parent request_id so DB writes stay 100% single-turn.
        winner_sha = _sha256_text(winner_result.content)
        final_result = replace(
            winner_result,
            request_id=request.request_id,
            response_sha256=winner_sha,
        )

        # Emit winner stream delta ONLY after selection (rejected tokens never stream to UI/history).
        if on_stream_event is not None and final_result.content:
            on_stream_event(
                ModelStreamEvent(
                    sequence=1,
                    event_type="delta",
                    delta=final_result.content,
                    observed_model=final_result.observed_model,
                )
            )

        models_used: list[str] = []
        for h, r, _ in succeeded:
            label = r.observed_model or h.route_ref
            if label and label not in models_used:
                models_used.append(label)
        for label in extra_models:
            if label and label not in models_used:
                models_used.append(label)

        saved_rejected: tuple[Mapping[str, str], ...] = ()
        if policy.rejected_retention == "save_for_review" and rejected_items:
            saved_rejected = tuple(
                {
                    "head_id": hid,
                    "route_ref": rref,
                    "preview": body[:MAX_REJECTED_PREVIEW_CHARS],
                }
                for hid, rref, body in rejected_items[:MAX_REJECTED_DRAFTS_SAVED]
            )

        receipt = ConsensusReceipt(
            mode=policy.mode,
            width=policy.width,
            pool_scope=policy.pool_scope,
            tie_breaker=policy.tie_breaker,
            rejected_retention=policy.rejected_retention,
            head_count=total_heads_run,
            agreeing_heads=agreeing_heads,
            winner_head_id=winner_head_id,
            winner_route_ref=winner_route_ref,
            winner_content_sha256=winner_sha,
            decision=decision,
            tie_breaker_used=tie_breaker_used,
            rejected_count=len(rejected_items),
            models_used=tuple(models_used),
            latency_ms=(time.monotonic() - started) * 1000.0,
            sequential_fallback=plan.sequential_fallback,
            rejected_drafts=saved_rejected,
        )
        return final_result, receipt


__all__ = [
    "CONSENSUS_DECISIONS",
    "CONSENSUS_MODES",
    "CONSENSUS_POOL_SCOPES",
    "CONSENSUS_REJECTED_RETENTIONS",
    "CONSENSUS_SETTING_KEYS",
    "CONSENSUS_TIE_BREAKERS",
    "CONSENSUS_WIDTHS",
    "ConsensusPlan",
    "ConsensusPolicy",
    "ConsensusReceipt",
    "HeadCandidate",
    "MAX_REJECTED_DRAFTS_SAVED",
    "MAX_REJECTED_PREVIEW_CHARS",
    "MultiHeadConsensusRunner",
    "PlannedHead",
    "RouteSlotInfo",
    "plan_consensus_heads",
    "validate_consensus_override",
]
