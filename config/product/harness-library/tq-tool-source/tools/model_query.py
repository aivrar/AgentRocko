"""Model query tool: send prompts to any loaded model on any port.
This is how one agent talks to a different model."""
import logging

from agent.agent_errors import CODE_UPSTREAM, ToolError
from agent.agent_tools import register_tool
from agent.agent_model import get_cached_client

log = logging.getLogger("bridge.tools.model_query")

# Phase 9.3: client cache is now shared across tools via
# agent.agent_model.get_cached_client. Port-keyed; per-call timeout is
# applied to the client's ``timeout`` attribute just before ``.chat()``.
# Env cap: TQ_MODEL_CLIENT_CACHE (legacy TQ_MODEL_QUERY_CLIENT_CACHE is
# still honored for backward compatibility).


@register_tool(
    "model_query",
    "Send a one-shot prompt to any loaded model on a specific port. "
    "Use this to query a different model than the one running this agent. "
    "Default port 8080 (llama.cpp). Use 8000 for vLLM. "
    "timeout: optional seconds (default 120) to wait before giving up.",
    category="model",
)
def model_query(prompt: str, port: int = 8080, system: str = "",
                timeout: int = 120) -> str:
    """Send a prompt to a model and return the response.

    Phase 7.7: exposes the ``timeout`` kwarg. Previously the cached
    ModelClient's default (120s) was the only knob — agents querying
    a slow or loaded engine could neither shorten their wait nor
    extend it per call."""
    log.info("MODEL_QUERY port=%d timeout=%ds prompt=%s", port, timeout, prompt[:100])
    try:
        # (bug: shared-client timeout mutation race — audit 2026-04-19.
        # Previously we did client.timeout = X around client.chat(), which
        # on concurrent calls against the same port could let one tool's
        # timeout leak into another's request. chat(..., timeout=X) now
        # plumbs the override per call without mutating the shared client.)
        client = get_cached_client(port)
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        response = client.chat(messages, timeout=max(1, int(timeout)))
        content = response.get("content", "")
        if not content:
            log.warning("MODEL_QUERY port=%d returned empty response", port)
            return "(model returned empty response)"
        log.info("MODEL_QUERY port=%d response=%d chars", port, len(content))
        return content
    except Exception as e:  # noqa: BLE001 — wraps external model HTTP call into a ToolError; preserves the original exception type in details
        log.error("MODEL_QUERY port=%d failed: %s", port, e)
        raise ToolError(
            CODE_UPSTREAM,
            f"Model query to port {port} failed: {e}",
            details={"port": port, "exception_type": type(e).__name__},
            retryable=True,
        ) from e
