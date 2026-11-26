"""Exact HTTP request bytes and the adapter's conservative context estimate."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from urllib.parse import urlsplit
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .model_provider import ModelRequest, ModelRoute


HTTP_CONTEXT_OVERHEAD_TOKENS = 512

# llama.cpp's grammar compiler rejects large literal repetitions. The host's
# original tool contract remains authoritative; only generation hints change.
_LOCAL_GRAMMAR_PROVIDERS = frozenset({"agent-rocko-local", "lmstudio"})
_GRAMMAR_REPETITION_LIMIT = 2000


def _local_generation_schema(value):
    if isinstance(value, list):
        return [_local_generation_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {key: _local_generation_schema(item) for key, item in value.items()}
    if result.get("type") == "string":
        limits = []
        for key in ("minLength", "maxLength"):
            bound = result.get(key)
            if type(bound) is int and bound >= _GRAMMAR_REPETITION_LIMIT:
                limits.append(f"{key}={result.pop(key)}")
        if limits:
            result["description"] = (str(result.get("description", "")) +
                " Host validates " + ", ".join(limits) + " characters.").strip()
    return result


# Routes whose provider refused JSON mode together with tools, learned from the refusal's own words.
_NO_JSON_WITH_TOOLS = set()
# A promoted request that fails to deliver a stream with usage disables promotion only. An explicit refusal of
# plain streaming is needed to change a caller's streaming request.
_NO_STREAM = set()
_STREAM_REFUSED_ROUTES = set()
_STREAMS_PROVEN = set()


def _stream_refusal_pattern(parameter):
    # Match the refused parameter and skip echoed JSON fields such as "stream": true.
    return re.compile(
        r"\b(?:(?:unsupported|unknown|unrecognized|invalid|not allowed|not permitted|extra)\b[^.\n]{0,60}?"
        r"|(?:does not|doesn['\u2019]t|cannot|can['\u2019]t) support (?:for )?[\"'`]?)"
        rf"\b(?:{parameter})\b(?![\"'`]?\s*:\s*(?:true|false|\{{))"
        rf"|\b(?:{parameter})\b[\"'`]?\s+(?:(?:is |are )?"
        r"(?:not supported|unsupported|not allowed|not permitted|not available|unavailable|not enabled|disabled|"
        r"must be false)|(?:isn['\u2019]t|aren['\u2019]t) (?:supported|allowed|permitted|available|enabled))\b",
        re.IGNORECASE)


_STREAM_REFUSED = _stream_refusal_pattern(r"stream(?:ing)?")
_STREAM_USAGE_REFUSED = _stream_refusal_pattern(r"stream_options(?:\.include_usage)?|include_usage")


def _stream_key(route: ModelRoute) -> tuple:
    return route.provider_id, route.endpoint, route.model


def _known_stream_refusal(route: ModelRoute) -> bool:
    key = _stream_key(route)
    if key in _STREAM_REFUSED_ROUTES:
        return True
    if _limits_root() is None:
        return False
    from .route_limits import learned_http_key, learned_limits
    saved = learned_limits(_limits_root(), learned_http_key(*key))
    return saved is not None and saved.get("stream_refused", False)


def streams(route: ModelRoute) -> bool:
    """Source306: whether automatic streaming promotion is enabled for this route."""
    return _stream_key(route) not in _NO_STREAM


def learn_no_stream(route: ModelRoute) -> None:
    """Leave future requests on this route in their caller's requested stream mode."""
    _NO_STREAM.add(_stream_key(route))


def _learn_stream_refusal(route: ModelRoute) -> None:
    key = _stream_key(route)
    if key in _STREAM_REFUSED_ROUTES:
        return
    _STREAM_REFUSED_ROUTES.add(key)
    if _limits_root() is not None:
        from .route_limits import learned_http_key, record_learned
        try:
            record_learned(_limits_root(), learned_http_key(*key), stream_refused=True)
        except (OSError, ValueError) as error:
            from .log_failure_note import note_failure
            note_failure("route_limits.stream_save_failed", "The stream limit could only be kept in memory.",
                         component="model_request_context", error=error, code="stream_limit_not_saved")


def stream_proven(route: ModelRoute) -> bool:
    return _stream_key(route) in _STREAMS_PROVEN


def learn_stream_proven(route: ModelRoute) -> None:
    """Source306: the route delivered a real streamed answer with its usage."""
    _STREAMS_PROVEN.add(_stream_key(route))


_JSON_WITH_TOOLS_REFUSED = re.compile(
    r"json[ _-]?(?:mode|object)?.{0,40}(?:cannot|can ?not|not supported|isn.t supported|incompatible)"
    r".{0,60}(?:tool|function)", re.IGNORECASE | re.DOTALL)
_TOKENS_PER_MINUTE = re.compile(r"tokens per minute.{0,40}?limit\D{0,4}(\d{3,9})", re.IGNORECASE | re.DOTALL)
# B2 (Source154): a hosted refusal that the prompt is longer than the model's window, and the window when it is named.
_CONTEXT_REFUSED = re.compile(r"context[ _]?length|context window|maximum context|prompt is too long|input is too long"
                              r"|maximum number of tokens allowed|reduce the length", re.IGNORECASE)
_WINDOW_NUMBER = r"([0-9]+(?:[,_][0-9]+)*)"
_CONTEXT_WINDOW = re.compile(rf"maximum context length is {_WINDOW_NUMBER}"
                             rf"|maximum number of tokens allowed \({_WINDOW_NUMBER}\)", re.IGNORECASE)
# HTTP routes key windows by full endpoint. CLI routes keep their origin and login scope (which may be None).
# A report recorded by another process does not clear a window learned here (accepted for now, auditor 190343).
# Source332a (item 1): also saved in route_limits (gateway/route-limits.json) once AR's server hands its state root
# over (use_limits_root), so a learned window and a 413's tokens-per-minute ceiling survive a restart. Unset in tests
# and short-lived tools, which keep memory only.
_LEARNED_WINDOWS = {}
_LIMITS_ROOT = []


def use_limits_root(state_root):
    """Source332a: handed over once at start."""
    _LIMITS_ROOT[:] = [state_root]


def _limits_root():
    return _LIMITS_ROOT[0] if _LIMITS_ROOT else None


def _saved_key(route, scope):
    from .route_limits import learned_http_key, learned_key
    provider, endpoint, model, scope, native_cli = _window_key(route, scope)
    return learned_key(provider, endpoint, model, scope) if native_cli else learned_http_key(provider, endpoint, model)


def saved_ceiling(provider_id, model, *, origin=None, scope=None):
    """Source332a review F5: the saved tokens-per-minute ceiling of this provider's model, by its whole key; an origin
    or scope the asker doesn't know matches any. Never another model's. None when none is saved."""
    if model is None:
        return None
    from .route_limits import learned_ceilings
    return next((tokens for provider, saved_origin, saved_model, saved_scope, tokens in learned_ceilings(_limits_root())
                 if provider == provider_id and saved_model == model and (origin is None or saved_origin == origin)
                 and (scope is None or saved_scope == scope)), None)


def _record_learned(route, kind, action, value, by="refusal"):
    """Source332a review F10: a learned window or ceiling saved, replaced or cleared (and by what), kept in AR's own
    log."""
    from .model_call_watch import record_step
    record_step("route_limits.learned", f"A learned {kind} was {action}", getattr(route, "provider_id", None),
                {"kind": kind, "action": action, "by": by, "value": value, "model": getattr(route, "model", None),
                 "origin": getattr(route, "endpoint_origin", None)}, action)


def forget_learned(route):
    """Forget this endpoint's learned windows, stream refusals and origin ceiling after a save or successful check."""
    from types import SimpleNamespace
    from .model_route_cooling import forget_ceilings
    provider_id, endpoint, origin = route.provider_id, route.endpoint, route.endpoint_origin
    gone = [key for key in _LEARNED_WINDOWS if key[:2] == (provider_id, endpoint) and not key[4]]
    for key in gone:
        del _LEARNED_WINDOWS[key]
    streams_cleared = {key for key in _STREAM_REFUSED_ROUTES if key[:2] == (provider_id, endpoint)}
    _STREAM_REFUSED_ROUTES.difference_update(streams_cleared)
    forget_ceilings(provider_id, origin)
    saved = []
    if _limits_root() is not None:
        from .route_limits import forget_learned as forget_saved
        saved = forget_saved(_limits_root(), provider_id, endpoint, origin)
    models = sorted({key[2] for key in gone} | {key[2] for key in streams_cleared}
                    | {model for model in saved if isinstance(model, str)})
    for model in models:
        _record_learned(SimpleNamespace(provider_id=provider_id, endpoint_origin=origin, model=model),
                        "route limits", "cleared", None, by="person")
    return bool(models)


def replace_learned_windows(route, reported):
    """Source332a review F5 (a way back up): windows the provider's own model list reports ({model: tokens}) replace
    those refusals taught for these models on this endpoint, in memory and saved. Returns the models changed."""
    from types import SimpleNamespace
    provider_id, endpoint, origin = route.provider_id, route.endpoint, route.endpoint_origin
    reported = {model: tokens for model, tokens in reported.items()
                if isinstance(model, str) and type(tokens) is int and 512 <= tokens <= 2_097_152}
    changed = set()
    for key in [key for key in _LEARNED_WINDOWS
                if key[:2] == (provider_id, endpoint) and key[2] in reported and not key[4]]:
        if _LEARNED_WINDOWS[key] != reported[key[2]]:
            _LEARNED_WINDOWS[key] = reported[key[2]]
            changed.add(key[2])
    if reported and _limits_root() is not None:
        from .route_limits import replace_learned_windows as replace_saved
        changed.update(replace_saved(_limits_root(), provider_id, endpoint, reported))
    for model in sorted(changed):
        _record_learned(SimpleNamespace(provider_id=provider_id, endpoint_origin=origin, model=model), "window",
                        "replaced", reported[model], by="model_list")
    return sorted(changed)


def _window_key(route, scope):
    native_cli = getattr(route, "native_cli", False)
    endpoint = getattr(route, "endpoint_origin" if native_cli else "endpoint", None)
    return (getattr(route, "provider_id", None), endpoint, getattr(route, "model", None),
            scope if native_cli else None, native_cli)


def learned_window(route, scope=None) -> int | None:
    """The context window a refusal taught for this route's model on this login, or None."""
    if route is None:
        return None
    key = _window_key(route, scope)
    if key in _LEARNED_WINDOWS or _limits_root() is None:
        return _LEARNED_WINDOWS.get(key)
    from .route_limits import learned_limits
    saved = learned_limits(_limits_root(), _saved_key(route, scope))  # Source332a: learned before a restart.
    return None if saved is None else saved["context_window"]


def forget_learned_window(route, scope=None) -> None:
    """Source273: a login's changed report of its window replaces what a refusal taught on that login."""
    known = _LEARNED_WINDOWS.pop(_window_key(route, scope), None)
    if _limits_root() is not None:
        from .route_limits import record_learned
        if record_learned(_limits_root(), _saved_key(route, scope), forget_window=True):  # Source332a
            known = True
    if known is not None:
        _record_learned(route, "window", "cleared", None, by="login_report")


def _usable_window(request, window):
    return (type(window) is int and 512 <= window <= 2_097_152
            and window > request.max_output_tokens + HTTP_CONTEXT_OVERHEAD_TOKENS)


def learn_window(route, request, window, scope=None) -> bool:
    """Source234: remember a smaller context window for this route's model; True when it shrank. A window no bigger
    than this request's own answer reserve is a misread, not a fact (auditor 190552)."""
    if not _usable_window(request, window):
        return False
    known = learned_window(route, scope)
    if known is not None and known <= window:
        return False
    _LEARNED_WINDOWS[_window_key(route, scope)] = window
    if _limits_root() is not None:
        from .route_limits import record_learned
        record_learned(_limits_root(), _saved_key(route, scope), context_window=window)  # Source332a
    _record_learned(route, "window", "saved" if known is None else "replaced", window)
    return True


def learn_refusal(route: ModelRoute, request: ModelRequest, status, body, *, prompt_tokens=None,
                  promoted_stream=False, stream_usage=False) -> str | None:
    """Read an HTTP refusal. Shape refusals allow a changed resend. A usable named window takes priority over
    any bound estimated from the refused prompt."""
    if not body:
        return None
    if status == 413:
        found = _TOKENS_PER_MINUTE.search(body)
        if found:
            from .model_route_cooling import ceiling, learn_ceiling
            tokens = int(found.group(1))
            known = ceiling(route.provider_id, route.model, route.endpoint_origin)
            # Source332a review F5: kept by the route's whole key (provider, origin, model; no login scope on HTTP).
            learn_ceiling(route.provider_id, tokens, origin=route.endpoint_origin, model=route.model)
            if _limits_root() is not None:  # Source332a: saved with the endpoint and model.
                from .route_limits import learned_key, record_learned
                key = learned_key(route.provider_id, route.endpoint_origin, route.model, None)
                record_learned(_limits_root(), key, tokens_per_minute=tokens)
            if known != tokens:
                _record_learned(route, "ceiling", "saved" if known is None else "replaced", tokens)
            return None
    if status in (400, 413) and _CONTEXT_REFUSED.search(body):
        # B2 (Source154): the prompt didn't fit. Remember the window when the refusal names it.
        windows = []
        for found in _CONTEXT_WINDOW.finditer(body):
            number = (found.group(1) or found.group(2)).replace(",", "").replace("_", "").lstrip("0")
            if not number or len(number) > 7:
                continue
            window = int(number)
            if _usable_window(request, window):
                windows.append(window)
        if windows:
            learn_window(route, request, min(windows))
            return "context_window"
        # The window is below the prompt that was refused even without a usable named limit.
        learn_window(route, request, prompt_tokens)
        return "context_window_bound"
    if status == 413:
        return None
    key = (route.provider_id, route.endpoint_origin)
    if status in (400, 422) and request.stream:
        usage_refused = _STREAM_USAGE_REFUSED.search(body)
        stream_refused = _STREAM_REFUSED.search(body)
        if promoted_stream and (stream_refused or usage_refused):
            learn_no_stream(route)
            return "stream_refused"
        if not stream_usage and stream_refused and not usage_refused:
            _learn_stream_refusal(route)
            return "stream_refused"
    if (status == 400 and request.require_json_object and request.tools and key not in _NO_JSON_WITH_TOOLS
            and _JSON_WITH_TOOLS_REFUSED.search(body)):
        _NO_JSON_WITH_TOOLS.add(key)
        return "json_mode_with_tools"
    return None


def requests_stream_usage(route: ModelRoute, request: ModelRequest, *, include_usage=False) -> bool:
    return request.stream and (include_usage or route.provider_id == "agent-rocko-local" and route.privacy == "local_only")


def encode_http_model_request(route: ModelRoute, request: ModelRequest, *, image_content=None,
                              include_usage: bool = False) -> bytes:
    """Encode validated inputs in the existing provider payload field order."""
    if any(getattr(request, name) is not None for name in ("top_p", "top_k", "min_p")):
        if route.provider_id != "agent-rocko-local" or route.privacy != "local_only":
            raise ValueError("optional sampler controls require a Rocko-owned local route")
    if request.reasoning_effort is not None and route.privacy != "local_only":
        raise ValueError("reasoning_effort requires a local HTTP route")
    # thinkfit1: on another local route (an LM Studio load) the level is carried by the form its load's probe found,
    # which the adapter applies (model_thinking.apply_form); this body leaves the field out. Callers check honours().
    own_route = route.provider_id == "agent-rocko-local" and route.privacy == "local_only"
    messages = []
    for message in request.messages:
        value = message.as_dict()
        if urlsplit(route.endpoint).hostname != 'generativelanguage.googleapis.com':
            for call in value.get('tool_calls', []):
                call.pop('extra_content', None)
        image_ids = value.pop("image_artifact_ids", [])
        if image_ids:
            if image_content is None or any(artifact_id not in image_content for artifact_id in image_ids):
                raise ValueError("image artifacts must be resolved before provider encoding")
            value["content"] = [{"type": "text", "text": message.content}, *[image_content[artifact_id] for artifact_id in image_ids]]
        messages.append(value)
    payload = {
        "model": route.model,
        "messages": messages,
        "max_tokens": request.max_output_tokens,
        "temperature": request.temperature,
        "stream": request.stream,
    }
    # Product-owned servers implement the standard terminal usage chunk.
    # Generic endpoints retain their exact request contract.
    # Source306: so does a call AR streams for its own watch, so its caller still gets the usage a whole answer had.
    if requests_stream_usage(route, request, include_usage=include_usage):
        payload["stream_options"] = {"include_usage": True}
    for name in ("top_p", "top_k", "min_p", "reasoning_effort"):
        if getattr(request, name) is not None and (own_route or name != "reasoning_effort"):
            payload[name] = getattr(request, name)
    if request.require_json_object and not (request.tools and (
            route.provider_id == "lmstudio"
            or (route.provider_id == "agent-rocko-local" and route.privacy == "local_only")
            or (route.provider_id, route.endpoint_origin) in _NO_JSON_WITH_TOOLS)):
        # Local response grammars can conflict with the tool-call grammar.
        # Tool turns retain their tool protocol without a response grammar;
        # require_json_object remains set and final output is validated by the
        # adapter before it can reach the workflow's stricter review checks.
        # Buun can emit Markdown fences with bare json_object mode. An explicit
        # object schema constrains tool-free answers; host validation stays strict.
        payload["response_format"] = (
            {"type": "json_schema", "json_schema": {
                "name": "agent_rocko_object", "schema": {
                    "type": "object", "properties": {}, "additionalProperties": True,
                },
            }}
            if route.provider_id in _LOCAL_GRAMMAR_PROVIDERS and not request.tools
            else {"type": "json_object"}
        )
    if request.tools:
        payload["tools"] = [item.as_provider_dict() for item in request.tools]
        if route.privacy == "local_only" and route.provider_id in _LOCAL_GRAMMAR_PROVIDERS:
            for tool in payload["tools"]:
                tool["function"]["parameters"] = _local_generation_schema(tool["function"]["parameters"])
    return json.dumps(
        payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
    ).encode("utf-8")


def estimate_http_context_tokens(encoded_request: bytes, max_output_tokens: int) -> int:
    """Include the exact body, answer reserve, and existing HTTP overhead."""
    return (len(encoded_request) + 2) // 3 + max_output_tokens + HTTP_CONTEXT_OVERHEAD_TOKENS


def wire_request(route: ModelRoute, request: ModelRequest) -> ModelRequest:
    """Shape streaming for both the HTTP sender and its context estimate."""
    stream = (request.stream or streams(route)) and not _known_stream_refusal(route)
    return replace(request, stream=stream) if stream != request.stream else request
