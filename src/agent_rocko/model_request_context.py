"""Exact HTTP request bytes and the adapter's conservative context estimate."""

from __future__ import annotations

import json
import re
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
# Source306: routes (provider, origin, model) whose calls AR sends as asked, not streaming on the wire: they refused a
# streamed call or its usage chunk, answered one whole, or streamed without usage. And routes that delivered a real
# streamed answer, so a call AR streams for its own watch gets the start limit there.
_NO_STREAM = set()
_STREAMS_PROVEN = set()
# The parameter refused, not any text holding "stream": not "upstream", and not an echoed "stream": true.
_STREAM_REFUSED = re.compile(
    r"(?:unsupported|unknown|unrecognized|invalid|not allowed|not permitted|extra)\b[^.\n]{0,60}?"
    r"\b(?:stream|stream_options|include_usage)\b(?![\"'`]?\s*:\s*(?:true|false|\{))"
    r"|\b(?:stream|streaming|stream_options|include_usage)[\"'`]?\s{0,3}(?:is |are )?"
    r"(?:not supported|unsupported|not allowed|not permitted|not available|disabled|must be false)",
    re.IGNORECASE)


def _stream_key(route: ModelRoute) -> tuple:
    return route.provider_id, route.endpoint_origin, route.model


def streams(route: ModelRoute) -> bool:
    """Source306: whether a call that doesn't stream may be sent streaming on this route."""
    return _stream_key(route) not in _NO_STREAM


def learn_no_stream(route: ModelRoute) -> None:
    """Source306: send this route's calls as asked from now on."""
    _NO_STREAM.add(_stream_key(route))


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
_CONTEXT_WINDOW = re.compile(r"maximum context length is (\d{3,7})|maximum number of tokens allowed \((\d{3,7})\)",
                             re.IGNORECASE)
# (provider, endpoint origin, model, login scope) -> the window a refusal named. Source273: CLI routes add their login
# (limits_scope), since every login of one CLI shares its route identity; HTTP routes keep scope None. Per process: a
# report recorded by another process does not clear a window learned here (accepted for now, auditor 190343).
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
    from .route_limits import learned_key
    return learned_key(*_window_key(route, scope))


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


def forget_learned(provider_id, origin):
    """Source332a review F5 (a way back up): a person's save or connection check of this endpoint forgets the windows
    and ceilings refusals taught on it, in memory and saved. True when something was forgotten."""
    from types import SimpleNamespace
    from .model_route_cooling import forget_ceilings
    gone = [key for key in _LEARNED_WINDOWS if key[0] == provider_id and key[1] == origin]
    for key in gone:
        del _LEARNED_WINDOWS[key]
    forget_ceilings(provider_id, origin)
    saved = []
    if _limits_root() is not None:
        from .route_limits import forget_learned as forget_saved
        saved = forget_saved(_limits_root(), provider_id, origin)
    models = sorted({key[2] for key in gone} | {model for model in saved if isinstance(model, str)})
    for model in models:
        _record_learned(SimpleNamespace(provider_id=provider_id, endpoint_origin=origin, model=model),
                        "window and ceiling", "cleared", None, by="person")
    return bool(gone or saved)


def replace_learned_windows(provider_id, origin, reported):
    """Source332a review F5 (a way back up): windows the provider's own model list reports ({model: tokens}) replace
    those refusals taught for these models on this endpoint, in memory and saved. Returns the models changed."""
    from types import SimpleNamespace
    reported = {model: tokens for model, tokens in reported.items()
                if isinstance(model, str) and type(tokens) is int and 512 <= tokens <= 2_097_152}
    changed = set()
    for key in [key for key in _LEARNED_WINDOWS if key[:2] == (provider_id, origin) and key[2] in reported]:
        if _LEARNED_WINDOWS[key] != reported[key[2]]:
            _LEARNED_WINDOWS[key] = reported[key[2]]
            changed.add(key[2])
    if reported and _limits_root() is not None:
        from .route_limits import replace_learned_windows as replace_saved
        changed.update(replace_saved(_limits_root(), provider_id, origin, reported))
    for model in sorted(changed):
        _record_learned(SimpleNamespace(provider_id=provider_id, endpoint_origin=origin, model=model), "window",
                        "replaced", reported[model], by="model_list")
    return sorted(changed)


def _window_key(route, scope):
    return (getattr(route, "provider_id", None), getattr(route, "endpoint_origin", None), getattr(route, "model", None),
            scope)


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


def learn_window(route, request, window, scope=None) -> bool:
    """Source234: remember a smaller context window for this route's model; True when it shrank. A window no bigger
    than this request's own answer reserve is a misread, not a fact (auditor 190552). Memory only."""
    if (type(window) is not int or not 512 <= window <= 2_097_152
            or window <= request.max_output_tokens + HTTP_CONTEXT_OVERHEAD_TOKENS):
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


def learn_refusal(route: ModelRoute, request: ModelRequest, status, body, *, prompt_tokens=None) -> str | None:
    """Read a hosted refusal that will repeat. Returns "json_mode_with_tools" only the first time that is learned
    for this route, when the same call may be sent once more without JSON mode, and "stream_refused" (Source306) the
    first time a route refuses a streamed call. A context refusal returns
    "context_window" when it named the window, else "context_window_bound" (learned from prompt_tokens)."""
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
                from .route_limits import record_learned
                record_learned(_limits_root(), _saved_key(route, None), tokens_per_minute=tokens)
            if known != tokens:
                _record_learned(route, "ceiling", "saved" if known is None else "replaced", tokens)
            return None
    if status in (400, 413) and _CONTEXT_REFUSED.search(body):
        # B2 (Source154): the prompt didn't fit. Remember the window when the refusal names it.
        found = _CONTEXT_WINDOW.search(body)
        if found:
            learn_window(route, request, int(found.group(1) or found.group(2)))
            return "context_window"
        # Source234: no window named, but it is below the prompt that was refused.
        learn_window(route, request, prompt_tokens)
        return "context_window_bound"
    if status == 413:
        return None
    key = (route.provider_id, route.endpoint_origin)
    if status in (400, 422) and request.stream and streams(route) and _STREAM_REFUSED.search(body):
        learn_no_stream(route)  # Source306: this route can't stream (or give its usage); send its calls as asked.
        return "stream_refused"
    if (status == 400 and request.require_json_object and request.tools and key not in _NO_JSON_WITH_TOOLS
            and _JSON_WITH_TOOLS_REFUSED.search(body)):
        _NO_JSON_WITH_TOOLS.add(key)
        return "json_mode_with_tools"
    return None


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
    if request.stream and (include_usage or route.provider_id == "agent-rocko-local" and route.privacy == "local_only"):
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
    """ctxfit2: the request in the shape the HTTP adapter sends it. Source306: a call that doesn't stream is sent
    streaming wherever the route takes it, so AR's watch sees it live. The adapter and the fit both use this, so what
    is fitted and what is sent can't differ."""
    if not request.stream and streams(route):
        from dataclasses import replace
        return replace(request, stream=True)
    return request
