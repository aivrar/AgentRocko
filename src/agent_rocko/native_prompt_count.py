"""Optional complete-prompt counts for explicitly qualified owned llama servers.

This is a read-only optimization. It never starts a model, drops prompt fields,
or invents a count when an engine does not implement the endpoint.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import math
from urllib.parse import urlsplit

from .log_failure_note import note_failure
from .model_http_control import HTTPExecutionControl, HTTPExecutionStopped
from .model_provider import MAX_MODEL_REQUEST_BYTES, ModelExecutionCancelled
from .model_request_context import encode_http_model_request


# Native UI qualification 2026-10-29: complete text15/15 and tool-call/result
# history302/302 against generation usage. Identities, not model-name guesses.
# Packing and final admission use the same encoder. The per-generation mismatch
# self-check compares the final admission count, not intermediate packed drafts.
# New engine/model/template combinations retain the conservative estimate until
# their complete generation format is qualified in the same way.
QUALIFIED_LLAMA_COUNTERS = frozenset({(
    '937cecfaf7f86258b26ca86c6df89af51ae1de0eb2a756404c4ee030f79f08b8',
    'd98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785',
)})


def qualified_counter(record, configuration):
    options = configuration.engine_options
    return (configuration.engine == 'llama_cpp'
            and configuration.runtime_build == 'stock'
            and configuration.preset_ref == 'local.llama-cpp-stock-next'
            and (record['runtime_identity_sha256'], record['model_content_identity_sha256']) in QUALIFIED_LLAMA_COUNTERS
            and getattr(options, 'tool_template', False) is True
            and getattr(options, 'reasoning', None) == 'off'
            and getattr(options, 'reasoning_budget', None) is None
            and getattr(options, 'reasoning_effort', None) is None)


def count_native_prompt(route, request, *, cancellation=None, timeout_seconds=5):
    """Same encoded body and parser as generation, bounded cancellable I/O."""
    if cancellation is not None and cancellation.is_set():
        raise ModelExecutionCancelled()
    if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0 or route.provider_id != 'agent-rocko-local'
            or route.privacy != 'local_only' or request.reasoning_effort is not None
            or request.require_json_object or any(m.image_artifact_ids for m in request.messages)):
        return None
    parsed = urlsplit(route.endpoint)
    if parsed.scheme != 'http' or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None
    try:
        if not ipaddress.ip_address(parsed.hostname).is_loopback:
            return None
        port = parsed.port
    except (TypeError, ValueError):
        return None
    encoded = encode_http_model_request(route, request)
    if len(encoded) > MAX_MODEL_REQUEST_BYTES:
        return None
    connection = None
    try:
        with HTTPExecutionControl(min(5.0, timeout_seconds), cancellation) as control:
            connection = control.connection(parsed.hostname, port, secure=False)
            connection.request('POST', parsed.path.rstrip('/') + '/chat/completions/input_tokens',
                               body=encoded, headers={'Content-Type': 'application/json'})
            response = connection.getresponse()
            control.check()
            if response.status != 200:
                return None
            raw = response.read(4097)
            control.check()
            if len(raw) > 4096:
                return None
            payload = json.loads(raw)
            count = payload.get('input_tokens') if isinstance(payload, dict) else None
            return count if type(count) is int and 0 <= count <= 2_097_152 else None
    except (HTTPExecutionStopped, OSError, http.client.HTTPException, ValueError) as noted:
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled() from None
        note_failure("native_prompt_count.request_failed",
                     "The llama server's prompt count could not be read; the conservative token estimate was used.",
                     component="native_prompt_count",
                     error=noted, code="prompt_count_unavailable")
        return None
    finally:
        if connection is not None:
            connection.close()
