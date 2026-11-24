"""Engine-neutral request context and concurrency contracts.

This module is deliberately independent of the fleet registry so status APIs,
routers, agents, and isolated tests can all use the same calculation without
importing the full agent routing stack.
"""


_PROVIDER_DEFAULT_TRANSPORT_LIMITS = {
    # GitHub's free inference transport can reject request bodies far below
    # the underlying catalog model's advertised training/context window.
    # Registrations may override this with an exact discovered/configured cap.
    "github_models": 8_000,
}


def _value(endpoint, name, default=None):
    if isinstance(endpoint, dict):
        return endpoint.get(name, default)
    return getattr(endpoint, name, default)


def _positive(*values, default=0):
    for value in values:
        try:
            parsed = int(value or 0)
        except (TypeError, ValueError):
            continue
        if parsed > 0:
            return parsed
    return default


def endpoint_context_contract(endpoint) -> dict:
    """Return the usable context and capacity contract for one endpoint.

    llama.cpp shares its launch context across parallel slots. vLLM's
    ``max_model_len`` is available to each sequence. Remote and LM Studio
    endpoints likewise expose a per-request provider window. Aggregate
    capacity is informational and must never be used as one prompt's budget.
    """
    if endpoint is None:
        return {
            "engine": "",
            "total_context": 0,
            "sequences": 1,
            "per_request_context": 0,
            "aggregate_context_capacity": 0,
            "semantics": "unknown",
            "source": "missing",
        }

    cfg = _value(endpoint, "load_config", {}) or {}
    if not isinstance(cfg, dict):
        cfg = {}
    engine = str(
        _value(endpoint, "engine", "") or cfg.get("engine") or ""
    ).strip().lower()
    provider = str(
        _value(endpoint, "provider", "") or cfg.get("provider") or ""
    ).strip().lower()

    total_context = _positive(
        _value(endpoint, "context_length", 0),
        _value(endpoint, "ctx_size", 0),
        _value(endpoint, "max_model_len", 0),
        cfg.get("ctx_size"),
        cfg.get("context_length"),
        cfg.get("max_model_len"),
    )
    explicit_per_request = _positive(
        _value(endpoint, "per_slot_context_length", 0),
        _value(endpoint, "per_request_context", 0),
        _value(endpoint, "per_slot_ctx", 0),
        cfg.get("per_slot_context_length"),
        cfg.get("per_slot_ctx"),
        cfg.get("n_ctx_slot"),
        cfg.get("n_ctx_per_seq"),
        cfg.get("per_request_context"),
    )

    if engine == "remote":
        sequences = _positive(
            _value(endpoint, "max_num_seqs", 0),
            _value(endpoint, "max_concurrent", 0),
            cfg.get("max_concurrent"),
            cfg.get("max_num_seqs"),
            default=1,
        )
        semantics = "per_request"
    else:
        sequences = _positive(
            _value(endpoint, "max_num_seqs", 0),
            _value(endpoint, "parallel", 0),
            cfg.get("max_num_seqs"),
            cfg.get("parallel"),
            cfg.get("np"),
            cfg.get("max_seqs"),
            cfg.get("max-seqs"),
            default=1,
        )
        semantics = "per_sequence" if engine == "vllm" else "shared_total"

    if explicit_per_request:
        per_request = explicit_per_request
        source = "explicit_per_request"
    elif total_context and semantics == "shared_total":
        per_request = max(1, total_context // max(1, sequences))
        source = "shared_total_divided"
    else:
        per_request = total_context
        source = "endpoint_context"

    transport_limit = _positive(
        _value(endpoint, "transport_context_limit", 0),
        _value(endpoint, "request_context_limit", 0),
        _value(endpoint, "provider_context_limit", 0),
        _value(endpoint, "effective_context_limit", 0),
        cfg.get("transport_context_limit"),
        cfg.get("request_context_limit"),
        cfg.get("provider_context_limit"),
        cfg.get("effective_context_limit"),
    )
    if (
        not transport_limit
        and not bool(cfg.get("disable_default_transport_context_limit"))
    ):
        transport_limit = _PROVIDER_DEFAULT_TRANSPORT_LIMITS.get(provider, 0)
    advertised_per_request = per_request
    transport_capped = bool(
        transport_limit > 0
        and (not per_request or transport_limit < per_request)
    )
    if transport_capped:
        per_request = transport_limit
        source += "+transport_cap"

    aggregate_context_capacity = (
        min(total_context, per_request * max(1, sequences))
        if semantics == "shared_total" and total_context
        else per_request * max(1, sequences)
    )
    contract = {
        "engine": engine,
        "total_context": total_context,
        "sequences": max(1, sequences),
        "per_request_context": max(0, per_request),
        "aggregate_context_capacity": max(0, aggregate_context_capacity),
        "semantics": semantics,
        "source": source,
    }
    if transport_capped:
        contract.update({
            "provider": provider,
            "advertised_per_request_context": max(
                0, advertised_per_request
            ),
            "transport_context_limit": transport_limit,
        })
    return contract


def endpoint_request_context(endpoint) -> int:
    """Return the usable context for one request, slot, or sequence."""
    return int(endpoint_context_contract(endpoint)["per_request_context"] or 0)
