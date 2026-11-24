"""Bounded advertised model inventory from one explicitly selected endpoint."""

from __future__ import annotations

import http.client
import ipaddress
import json
import time
from urllib.parse import urlsplit, quote

from .bounded_json import loads_bounded_json
from .log_failure_note import note_failure
from .model_http_control import HTTPExecutionControl, HTTPExecutionStopped
from .model_provider import ModelRoute


MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_INVENTORY_MODELS = 4096
MAX_MODEL_CHOICES = 128
# Reserve space inside the 64 KiB tool limit for the application result envelope.
MAX_RESULT_BYTES = 60 * 1024
TIMEOUT_SECONDS = 10.0


class EndpointModelDiscoveryError(RuntimeError):
    def __init__(self, code, message, *, status=502, upstream_status=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.upstream_status = upstream_status


class _Cancellation:
    def __init__(self, context):
        self.context = context

    def is_set(self):
        return self.context.cancelled() or self.context.deadline_expired()


def _validate_loopback(addresses):
    if not addresses or any(not ipaddress.ip_address(row[4][0]).is_loopback for row in addresses):
        raise EndpointModelDiscoveryError(
            "privacy_violation", "The local model endpoint resolved outside this machine.")


def _read_inventory(response, control, dialect="openai", *, pagination=None, byte_budget=None):
    limit = MAX_RESPONSE_BYTES if byte_budget is None else byte_budget[0]
    if response.status != 200:
        if 300 <= response.status < 400:
            message = "Model discovery does not follow redirects. Enter the final API endpoint."
        elif response.status in {401, 403}:
            message = "The endpoint refused model discovery. Check its saved API key and account access."
        elif response.status == 404:
            message = "This endpoint does not advertise an OpenAI-compatible /models list. Enter a model ID manually."
        else:
            message = f"The endpoint returned HTTP {int(response.status)} during model discovery."
        raise EndpointModelDiscoveryError("http_error", message, upstream_status=response.status)
    length = response.getheader("Content-Length")
    if length is not None:
        try:
            declared = int(length)
        except ValueError:
            raise EndpointModelDiscoveryError("invalid_response", "The model list has an invalid length.") from None
        if not 0 <= declared <= limit:
            raise EndpointModelDiscoveryError("response_too_large", "The model list exceeds its 2 MiB limit.")
    body = bytearray()
    while True:
        control.check()
        block = response.read(min(64 * 1024, limit - len(body) + 1))
        if not block:
            break
        body.extend(block)
        if len(body) > limit:
            raise EndpointModelDiscoveryError("response_too_large", "The model list exceeds its 2 MiB limit.")
    control.check()
    try:
        value = loads_bounded_json(bytes(body), max_bytes=MAX_RESPONSE_BYTES)
    except (ValueError, UnicodeError, RecursionError):
        raise EndpointModelDiscoveryError("invalid_response", "The endpoint returned an invalid model list.") from None
    if byte_budget is not None:
        byte_budget[0] -= len(body)
    from .hosted_providers import inventory_rows
    try:
        rows = inventory_rows(value, dialect)
    except (ValueError, TypeError, AttributeError, KeyError):
        raise EndpointModelDiscoveryError("invalid_response", "The endpoint returned malformed model metadata.") from None
    if not isinstance(rows, list) or len(rows) > MAX_INVENTORY_MODELS:
        raise EndpointModelDiscoveryError("invalid_response", "The endpoint must advertise at most 4096 models in a data list.")
    if pagination is not None and isinstance(value, dict):
        token = value.get('nextPageToken' if dialect == 'gemini' else 'next_page_token') if dialect in ('gemini','cohere') else None
        if token is not None:
            if not isinstance(token,str) or len(token)>2048 or any(ord(c)<32 for c in token):
                raise EndpointModelDiscoveryError('invalid_response', 'Invalid model inventory continuation.')
            pagination['token'] = token
        if dialect == 'cloudflare':
            info=value.get('result_info')
            if isinstance(info,dict) and type(info.get('total_pages')) is int and type(info.get('page')) is int and 0 < info['page'] < info['total_pages']:
                pagination['page'] = info['page'] + 1
    return rows


def _model_choices(rows, route, secret):
    result = {
        "schema_version": 1, "provider_id": route.provider_id, "endpoint": route.endpoint,
        "source": "endpoint_models", "verification": "advertised_only",
        "models": [], "count": len(rows), "returned_count": 0, "truncated": False,
        "context_note": "Advertised limits do not prove account access, tool support, or the currently loaded context. Confirm the usable context before saving.",
    }
    seen = set()
    accepting = True
    for row in rows:
        model_id = row.get("id") if isinstance(row, dict) else None
        if (not isinstance(model_id, str) or not model_id.strip()
                or len(model_id.encode("utf-8", errors="replace")) > 512
                or any(ord(char) < 32 or ord(char) == 127 for char in model_id)
                or any(0xD800 <= ord(char) <= 0xDFFF for char in model_id)
                or (secret is not None and secret in model_id)
                or model_id in seen):
            raise EndpointModelDiscoveryError("invalid_response", "The endpoint returned invalid or duplicate model IDs.")
        seen.add(model_id)
        # Preserve only explicitly advertised metadata; missing or conflicting
        # limits remain unknown. No inference from model names or defaults.
        limits = {row[name] for name in ("context_length", "max_context_length", "context_window")
                  if type(row.get(name)) is int and 0 < row[name] <= 2**31 - 1}
        context_tokens = next(iter(limits)) if len(limits) == 1 else None
        if not accepting:
            continue
        result["models"].append({"id": model_id, "context_tokens": context_tokens})
        advertised_output = {row[name] for name in ("max_output_tokens", "max_completion_tokens", "max_output_length")
                             if type(row.get(name)) is int and 0 < row[name] <= 2**31 - 1}
        if len(advertised_output) == 1:
            result["models"][-1]["max_output_tokens"] = next(iter(advertised_output))
        effort = row.get('effort')
        if isinstance(effort, dict):
            levels = effort.get('supported_levels')
            if (isinstance(levels, list) and 0 < len(levels) <= 16
                    and all(type(level) is str and level in {'none','minimal','low','medium','high','xhigh','max'} for level in levels)
                    and len(set(levels)) == len(levels)):
                result['models'][-1]['reasoning_levels'] = list(levels)
                if effort.get('default_level') in levels:
                    result['models'][-1]['default_reasoning_level'] = effort['default_level']
        capabilities = row.get('capabilities')
        if isinstance(capabilities, dict) and type(capabilities.get('function_calling')) is bool:
            result["models"][-1]["tool_calling"] = capabilities['function_calling']
        result["returned_count"] = len(result["models"])
        if len(json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")) > MAX_RESULT_BYTES:
            result["models"].pop()
            result["returned_count"] = len(result["models"])
            accepting = False
        elif len(result["models"]) == MAX_MODEL_CHOICES:
            accepting = False
    result["truncated"] = result["returned_count"] < result["count"]
    return result


def _replace_learned(route, result):
    """Source332a review F5 (a way back up): a window the provider's own model list reports replaces one a refusal
    taught for that model on this endpoint. It can't fail the discovery."""
    try:
        from .model_request_context import replace_learned_windows
        replace_learned_windows(route.provider_id, route.endpoint_origin,
                                {row["id"]: row["context_tokens"] for row in result["models"]
                                 if row.get("context_tokens") is not None})
    except Exception as noted:
        note_failure("endpoint_model_discovery.replace_learned_failed",
                     "The context windows from the model list could not replace the learned ones; the older learned windows stay in use.",
                     component="endpoint_model_discovery",
                     error=noted, code="learned_windows_not_replaced")


def _keep_tool_flags(route, result):
    """localtools1: what the endpoint's own model list says of each model's tool calling (capabilities.
    function_calling) is kept (route_tools, keyed by the full normalized endpoint), so a route of that model can say
    whether it takes tools. An explicit true or false is kept; a listed model without one has a kept flag removed
    (withdrawn); a model no longer listed has its flag removed when the list came back whole. It can't fail the
    discovery."""
    try:
        from .model_request_context import _limits_root
        from .route_tools import keep_endpoint_flags
        keep_endpoint_flags(_limits_root(), route.provider_id, route.endpoint,
                            {row["id"]: row.get("tool_calling") for row in result["models"]},
                            complete=not result["truncated"])
    except Exception as noted:
        note_failure("endpoint_model_discovery.keep_tool_flags_failed",
                     "The tool-calling flags from the model list could not be kept; the routes keep their earlier tool-calling answer.",
                     component="endpoint_model_discovery",
                     error=noted, code="tool_flags_not_kept")
        pass


def discover_endpoint_models(credentials, context, *, provider_id, endpoint, credential_ref, privacy, local_transport=None):
    """No persistence (except that a window it reports replaces one a refusal taught, and that an explicit
    function_calling flag is kept, localtools1), inference, redirect, proxy environment, or raw key input."""
    route = ModelRoute(provider_id, endpoint, "model-discovery", privacy)
    signal = _Cancellation(context)
    if signal.is_set():
        raise EndpointModelDiscoveryError("cancelled", "Model discovery was cancelled.", status=409)
    secret = None
    if credential_ref is not None:
        secret = credentials.get_for_endpoint(credential_ref, provider=route.provider_id, base_url=route.endpoint)
        if not secret:
            raise ValueError("The saved endpoint API key is unavailable")
        if not isinstance(secret, str) or any(ord(char) < 32 or ord(char) == 127 for char in secret):
            raise ValueError("The saved endpoint API key is not valid for an HTTP authorization header")
    timeout = TIMEOUT_SECONDS
    deadline = getattr(context, "deadline_monotonic_ns", None)
    if deadline is not None:
        timeout = min(timeout, max(0.001, (deadline - time.monotonic_ns()) / 1_000_000_000))
    parsed = urlsplit(route.endpoint)
    headers = {"Accept": "application/json", "User-Agent": "AgentRocko/1"}
    if secret is not None:
        headers["Authorization"] = f"Bearer {secret}"
    try:
        with HTTPExecutionControl(timeout, signal) as control:
            from .hosted_providers import inventory_target
            path, dialect = inventory_target(route)
            if dialect == 'gemini' and secret is not None:
                headers.pop('Authorization', None)
                headers['x-goog-api-key'] = secret
            validate = _validate_loopback if route.privacy == "local_only" else None
            if local_transport is not None:
                if route.privacy != "local_only" or parsed.scheme != "http":
                    raise ValueError("Host discovery transport requires local-only HTTP")
                _validate_loopback(control.resolve(parsed.hostname, parsed.port or 80))
                parsed = urlsplit(local_transport.endpoint_with_control(check_active=control.check, deadline=control.deadline))
                control.check()
                validate = None
            connection = control.connection(parsed.hostname, parsed.port, secure=parsed.scheme == "https", validate=validate)
            response = None
            try:
                initial_path, rows, budget = path, [], [MAX_RESPONSE_BYTES]
                for page in range(16):
                    connection.request("GET", path, headers=headers)
                    response = connection.getresponse()
                    pagination = {}
                    rows.extend(_read_inventory(response, control, dialect, pagination=pagination, byte_budget=budget))
                    if len(rows) > MAX_INVENTORY_MODELS:
                        raise EndpointModelDiscoveryError('response_too_large', 'Too many advertised models; enter an exact model ID manually.')
                    response.close()
                    if pagination.get('token'):
                        parameter = 'pageToken' if dialect == 'gemini' else 'page_token'
                        path = initial_path + '&' + parameter + '=' + quote(pagination['token'], safe='')
                    elif pagination.get('page'):
                        path = initial_path + '&page=' + str(pagination['page'])
                    else:
                        break
                    control.check()
                else:
                    raise EndpointModelDiscoveryError('response_too_large', 'Model inventory exceeds 16 pages; enter an exact model ID manually.')
                result = _model_choices(rows, route, secret)
                _replace_learned(route, result)
                _keep_tool_flags(route, result)
                return result
            finally:
                if response is not None:
                    response.close()
                connection.close()
    except HTTPExecutionStopped as error:
        if error.reason == "cancelled":
            raise EndpointModelDiscoveryError("cancelled", "Model discovery was cancelled.", status=409) from None
        raise EndpointModelDiscoveryError("timeout", "Model discovery exceeded its time limit.", status=504) from None
    except (OSError, http.client.HTTPException, UnicodeError):
        # Do not expose response bodies, header values, credential data or URLs
        # echoed by network exceptions in application history.
        raise EndpointModelDiscoveryError("transport_error", "The selected model endpoint could not be reached.") from None
