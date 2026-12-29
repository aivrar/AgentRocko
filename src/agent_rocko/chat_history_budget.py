"""Chat preparation and model selection share the same route-room calculation."""
from types import SimpleNamespace

from .model_context_budget import context_limits, history_room_bytes
from .model_request_context import HTTP_CONTEXT_OVERHEAD_TOKENS, bytes_for, tokens_for

MIN_HISTORY_BYTES = 1024
DEFAULT_READ_BYTES = 512 * 1024


def saved_history_budget():
    from .harness_settings_live import live_env
    text = live_env("AR_HARNESS_CHAT_HISTORY_BUDGET", "chat_history_budget")
    if text in ("auto", "economy"):
        return text
    if text and text.isascii() and text.isdigit():
        try:
            tokens = int(text)
        except ValueError:
            return "auto"
        if tokens > 0:
            return tokens
    return "auto"


def saved_earlier_tool_results():
    from .harness_settings_live import live_env
    value = live_env("AR_HARNESS_CHAT_EARLIER_TOOL_RESULTS", "chat_earlier_tool_results")
    return value if value == "off" else "references"


def checkpoint_bytes(cap, target):
    """First projected byte count at or above three quarters of the applicable target."""
    return (3 * min(cap, target or cap) + 3) // 4


def history_room(limits, *, native_tools, output, instructions, measured=None):
    from .mediated_model_tools import mediated_tool_schema_reservation_bytes
    # The schema owner sizes a page for this turn's window. A synthetic window has no live route to re-read.
    provider = SimpleNamespace(context_tokens=limits.limit, native_tool_owner=native_tools)
    tools = mediated_tool_schema_reservation_bytes(provider, max_output_tokens=output)
    available = history_room_bytes(provider, output_tokens=output, instruction_bytes=instructions,
                                   tool_bytes=tools, limits=limits)
    if measured is not None:
        available = bytes_for(limits.limit - output - HTTP_CONTEXT_OVERHEAD_TOKENS - measured,
                              limits.bytes_per_token) - tools
    return available, tools


def counted_instructions(executor, limits, prompt, output, temperature, estimated_room):
    from .model_provider import ModelRequest, ModelExecutionCancelled, ModelProviderError
    if not (limits.limit is not None and (estimated_room < MIN_HISTORY_BYTES or limits.limit <= 32768)
            and getattr(executor, "supports_prompt_token_count", False)
            and executor.route.privacy == "local_only" and callable(getattr(executor, "measure_prompt_tokens", None))):
        return None
    try:
        count = executor.measure_prompt_tokens(ModelRequest(request_id="chat-context-overhead",
            messages=prompt.messages, max_output_tokens=output, temperature=temperature), timeout_seconds=5)
    except (ModelExecutionCancelled, ModelProviderError):
        raise
    except Exception as error:
        from .log_failure_note import note_failure
        note_failure("harness.context_token_count_failed", "Could not count the required instructions; using bytes.",
                     component="harness.runtime", error=error, code="prompt_token_count_failed",
                     context_tokens=limits.limit)
        return None
    return count if type(count) is int and count > 0 else None


def minimum_chat_window(limits, *, native_tools, instructions, output=512, measured=None):
    """Find the first fitting integer window, including the schema page as it grows with the window."""
    from .mediated_model_tools import MIN_MEDIATED_MODEL_CONTEXT_TOKENS, MAX_MEDIATED_MODEL_CONTEXT_TOKENS
    window = MIN_MEDIATED_MODEL_CONTEXT_TOKENS
    while True:
        available, tools = history_room(limits._replace(limit=window), native_tools=native_tools, output=output,
                                        instructions=instructions, measured=measured)
        if available >= MIN_HISTORY_BYTES:
            return window
        # The schema reservation only grows. Even if it stayed this small, no
        # smaller window than this next candidate could fit. This also handles
        # fractional rates where flooring bytes and schema sizes can create a one-byte dip.
        fixed = output + HTTP_CONTEXT_OVERHEAD_TOKENS + (measured or 0)
        payload = (instructions if measured is None else 0) + tools + MIN_HISTORY_BYTES
        required = max(window + 1, fixed + tokens_for(payload, limits.bytes_per_token))
        if window == MAX_MEDIATED_MODEL_CONTEXT_TOKENS:
            return required  # Schema is saturated; even the largest supported window is too small.
        window = min(required, MAX_MEDIATED_MODEL_CONTEXT_TOKENS)


def window_message(window, minimum):
    return f"This model has {window:,} tokens, chat needs about {minimum:,}."


def catalog_chat_route(context_tokens=None):
    """Uncalibrated role preview for a draft or a catalog without a published executor."""
    from .model_provider import ModelRoute
    return SimpleNamespace(route=ModelRoute("chat.preview", "http://127.0.0.1/v1", "preview", "local_only"),
                           context_tokens=context_tokens)


def saved_chat_ceiling(started=None):
    from .harness_settings_live import saved_env
    text, live = saved_env("AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS", "chat_max_output_tokens")
    if not live:
        return started
    if text is None:
        return None
    try:
        value = int(text)
    except ValueError:
        return started
    return value if 1 <= value <= 32768 else started


def chat_window_status(executor, *, fabric=None, capsule=None, configured=..., master=False, isolation=None, system_context=...):
    """Price the actual empty chat role without starting a model, acquiring a slot or loading a setup."""
    from .chat_reply import output_limit
    from .harness_routing import compose_routed_model_prompt, default_harness_routing_policy
    from .model_provider import ModelMessage
    from .model_harness_runtime import DEFAULT_HARNESS_SYSTEM_PROMPT
    runtime = getattr(getattr(fabric, "harness", None), "runtime", None)
    if fabric is not None and capsule is None:
        capsule = fabric._retained_capsule(fabric.master_capsule_id)
    from .local_primary import LocalPrimaryExecutor
    if isinstance(executor, LocalPrimaryExecutor) and executor.primary_status().get("published"):
        executor = executor.bind_caller(capsule.capsule_id if capsule is not None else "chat-window-preview")
    if system_context is not ...:
        context = system_context
    elif capsule is not None and hasattr(fabric, "_capsule_system_context"):
        context = (fabric._capsule_system_context(capsule, isolation=isolation)
                   if isolation is not None else fabric._capsule_system_context(capsule))
    else:
        context = None
    if hasattr(runtime, "_routed_prompt"):
        prompt = runtime._routed_prompt("chat", executor, (), system_context=context)
    else:
        # A fresh installation may have no harness yet. Use its startup role and core prompt.
        core = DEFAULT_HARNESS_SYSTEM_PROMPT + ("\n\n" + context if context else "")
        binding = default_harness_routing_policy().bind("chat", executor.route, core_system_prompt=core)
        prompt = compose_routed_model_prompt(binding, (ModelMessage("system", core),))
    limits = context_limits(executor)
    native = getattr(executor, "native_tool_owner", False)
    from .mediated_model_tools import MAX_MEDIATED_MODEL_CONTEXT_TOKENS
    window = None if limits.limit is None else min(limits.limit, MAX_MEDIATED_MODEL_CONTEXT_TOKENS)
    if configured is ...:
        configured = (runtime._saved_chat_ceiling() if hasattr(runtime, "_saved_chat_ceiling") else saved_chat_ceiling())
    output = min(configured or 512, output_limit(executor))
    instruction_bytes = prompt.encoded_bytes
    if master or (capsule is not None and capsule.capsule_kind == "master_orchestrator"):
        from .installation_birth import MAX_AGE_STATUS_BYTES, MAX_BIRTH_CONTEXT_BYTES

        instruction_bytes += MAX_BIRTH_CONTEXT_BYTES + MAX_AGE_STATUS_BYTES
    minimum = minimum_chat_window(limits, native_tools=native, instructions=instruction_bytes, output=output)
    refusal = caution = None
    if window is not None and window < minimum:
        if executor.route.privacy == "local_only" and getattr(executor, "supports_prompt_token_count", False):
            caution = f"This model may be too small for chat: has {window:,} tokens, chat needs about {minimum:,}."
        else:
            refusal = window_message(window, minimum)
    return {"minimum_chat_tokens": minimum, "chat_window_tokens": window,
            "chat_window_message": refusal, "chat_window_caution": caution}
