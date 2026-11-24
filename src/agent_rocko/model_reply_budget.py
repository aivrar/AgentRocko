"""Content-free, advisory reply-budget facts; never changes a request or grant."""


def reply_budget_warning(request, result):
    budget = request.max_output_tokens
    if type(budget) is not int or budget < 1:
        return None
    used = None if result.usage is None else result.usage.completion_tokens
    truncated = result.finish_reason == "length"
    if not truncated and (used is None or used * 10 < budget * 9):
        return None
    warning = {
        "requested_output_tokens": budget,
        "reported_completion_tokens": used,
        "reported_headroom_tokens": None if used is None else max(0, budget - used),
        "response_truncated": truncated,
        "basis": "provider_reported_completion_usage_including_any_reported_reasoning",
        "budget_semantics": "requested_target_not_a_verified_provider_limit",
        "automatic_limit_change": False,
    }
    chars = getattr(result, 'reasoning_chars', None)
    fields = getattr(result, 'reasoning_fields', ())
    tokens = getattr(result, 'reasoning_tokens', None)
    if chars is not None:
        warning.update(reported_reasoning_chars=chars, reported_reasoning_fields=list(fields))
    if tokens is not None:
        warning['reported_reasoning_tokens'] = tokens
    if chars is not None or tokens is not None:
        reported_reasoning = ((chars is not None and chars > 0) or
            (tokens is not None and tokens > 0 and used is not None and tokens * 10 >= used * 9))
        warning['output_limit_stage'] = ('reasoning' if truncated and reported_reasoning
            and getattr(result, 'content', None) == '' and not getattr(result, 'tool_calls', ())
            else 'not_determined')
    return warning
