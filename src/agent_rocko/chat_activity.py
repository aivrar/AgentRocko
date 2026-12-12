"""Small, explicit user-visible progress records, separate from answer text."""

from __future__ import annotations

from typing import Any

from .model_provider import ModelStreamEvent, lmstudio_level, request_reasoning_level, thinking_form_for
from .operation_debug_log import activity_detail


def sequence_stream_events(sink):
    """One outward sequence across preparation and nested generation streams.

    Provider-specific sequence validation remains inside its existing owner;
    this sink only numbers the final user-visible composite stream.
    """
    if sink is None:
        return None
    from dataclasses import replace
    import threading
    lock = threading.RLock()
    sequence = 0
    def emit(event):
        nonlocal sequence
        with lock:
            sequence += 1
            sink(replace(event, sequence=sequence))
    return emit


# These routes get their reasoning setting as a flag on the command of each call.
COMMAND_FLAG_ROUTES = frozenset({"xai.grok-cli", "openai.codex-cli", "anthropic.claude-sdk", "google.antigravity-cli"})


def model_activity_identity(executor, *, request=None, observed_model=None, observed_provider=None, wire_effort=None):
    """Only the executing adapter's non-secret model and reasoning setting."""
    requested = executor.route.model
    # Source315a: before this call has an answer, the model that last answered on this login (a CLI sent no model, or
    # sent "sonnet", answers as a dated version). The route's own value is the fallback, when nothing was ever seen.
    # What AR sent is not an answer: a result that names nothing carries the sent value (Codex), so it never hides
    # a name that is known. The same rule as note_answering_model.
    named = observed_model if observed_model and observed_model != requested else None
    seen = None if named else getattr(executor, "last_answering_model", None)
    model = named or (seen if isinstance(seen, str) and seen else None) or requested
    effort = getattr(executor, "effort_sent",
                     getattr(executor, "reasoning_effort", getattr(executor, "_reasoning_effort", None)))
    if wire_effort is not None:
        effort = wire_effort
    elif effort is None and request is not None:
        source = getattr(executor, "delegate", executor)
        forms = getattr(source, "thinking_forms", None)
        form = thinking_form_for(request, forms, getattr(source, "forced_thinking_form", None))
        effort = request_reasoning_level(executor.route, request, form) or lmstudio_level(
            executor.route, request, form, forms
        )
    if effort not in {"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"}:
        effort = None
    cli = executor.route.provider_id in COMMAND_FLAG_ROUTES
    source = "configured" if effort else "cli_default" if cli else "default"
    # An endpoint's fallback may use a different model/configuration. Never
    # attribute the primary adapter's reasoning setting to that other model.
    # A reply from the same CLI that names its model another way (Claude's
    # "sonnet") still ran with this call's flag (Source129).
    same_cli = cli and observed_provider == executor.route.provider_id
    if observed_provider is not None and observed_provider != executor.route.provider_id:
        effort, source = None, "not_reported"
    elif observed_model and observed_model != requested and not same_cli:
        effort, source = None, "not_reported"
    # Source297: the route's provider, so a label names the CLI ("Grok · account default"), never the raw value.
    return {"model": model, "reasoning_effort": effort, "reasoning_source": source,
            "provider_id": observed_provider or executor.route.provider_id}


def reply_reasoning(executor, result):
    """The reasoning setting a saved reply's call ran with, for the reply's line (Source129)."""
    identity = model_activity_identity(executor, observed_model=result.observed_model,
                                       observed_provider=result.provider_id,
                                       wire_effort=getattr(result, "wire_reasoning_effort", None))
    return {"reasoning_effort": identity["reasoning_effort"], "reasoning_source": identity["reasoning_source"]}


def activity_event(
    activity_id: str,
    kind: str,
    status: str,
    label: str,
    *,
    details: Any = None,
    elapsed_ms: float | None = None,
) -> ModelStreamEvent:
    return ModelStreamEvent(
        sequence=0,  # Assigned by the owning stream, alongside provider events.
        event_type="activity.progress",
        activity={
            "activity_id": activity_id[:256],
            "kind": kind,
            "status": status,
            "label": label[:256],
            "detail": "" if details is None else activity_detail(details),
            "elapsed_ms": elapsed_ms,
        },
    )
