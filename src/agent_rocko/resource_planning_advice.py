"""Read-only accounting from existing reservations; never new admission."""


def reservation_accounting(provider):
    if provider is None:
        return {"state": "unavailable"}
    snapshot = provider.snapshot()
    budget = snapshot["budget"]
    requests = [lease["receipt"]["request"] for lease in snapshot["active_leases"]]
    rows = []
    for name in ("ram_bytes", "cpu_millicores"):
        total = budget["total"][name]
        interactive = budget["interactive_reserve"][name]
        recovery = budget["recovery_reserve"][name]
        held = {"batch": 0, "interactive": 0, "recovery": 0}
        for request in requests:
            held[request["admission_class"]["name"]] += request["requested"][name]
        all_used = sum(held.values())
        limit = max(0, total - interactive - recovery)
        remaining = max(0, total - all_used
                        - max(0, interactive - held["interactive"])
                        - max(0, recovery - held["recovery"]))
        rows.append(dict(resource=name, configured_total=total,
                         interactive_reserve=interactive, recovery_reserve=recovery,
                         batch_limit=limit, batch_reserved=held["batch"], all_reserved=all_used,
                         batch_remaining=remaining))
    return {"state": "available", "advisory_only": True, "revision": snapshot["revision"],
            "dimensions": rows,
            "meaning": "Reservations are scheduling ceilings, not measured allocation. New work must fit both remaining batch budget and fresh physical/commit headroom. Do not subtract these reserves from live headroom again."}


def inference_resource_advice(configuration, model):
    from .inference_model_contracts import LlamaCppEngineOptions
    options = configuration.engine_options
    threads = max(1, min(4096, configuration.resource_request.cpu_millicores // 1000))
    if isinstance(options, LlamaCppEngineOptions) and options.threads is not None:
        threads = options.threads
    notes = [
        "File size is not peak RAM or VRAM. Weights, cache, context, prefill and temporary buffers all matter; no exact KV estimate is available for this model.",
        "For less memory, first try fewer simultaneous sequences or a shorter context. Quantized caches require a qualified engine/model combination and a quality check.",
        "CPU offload uses physical host RAM and CPU time. Disk-backed offload is a slower explicit engine option; pagefile and swap are never extra fast RAM.",
        "Admission reduces new dispatch concurrency under pressure. It does not evict unrelated work or silently change context, cache precision or your configured ceilings.",
    ]
    if getattr(options, "buun_vbr", None) is not None:
        notes.append("VBR uses a shared cache pool: capacity is a concurrency ceiling, not a guaranteed equal cache share per sequence.")
    return {"advisory_only": True, "memory_peak_estimate": None,
            "model_file_bytes": model.total_size_bytes,
            "context_tokens": configuration.context_tokens, "sequence_capacity": configuration.capacity,
            "request_context_tokens": configuration.request_context_tokens,
            "configured_token_slots": configuration.request_context_tokens * configuration.capacity,
            "cpu_thread_budget": threads, "notes": notes}
