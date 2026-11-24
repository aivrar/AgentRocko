"""Wave 5 E7 — Capability taxonomy.

The set of model capabilities TQ_Server measures, versioned so the
gauntlet (F12) and scorecard store (E8) can evolve without breaking
downstream consumers.

**Taxonomy lifecycle:**
- Add a capability → additive under the current version.
- Change a probe's pass criteria in a non-backward-compatible way →
  bump ``CAPABILITY_VERSION``. Old scorecards then surface as
  ``outdated`` via the UI but are still honored by the eligibility
  gate in v1 (don't gate on version mismatch yet).

**Routing integration:** ``INTENT_REQUIREMENTS`` maps each Wave 3
routing intent (``default`` / ``reasoning`` / ``coder`` / ``vision`` /
``sleep_time``) to the capability set a model must pass in its
scorecard to be eligible for that intent. The eligibility gate in
``shared/agent_routing.py::resolve`` consults this mapping.
"""
from __future__ import annotations

from enum import Enum
from typing import Any


CAPABILITY_VERSION = 1
"""Bump when a probe's pass criteria change in a non-additive way.
Wave 5 ships v1 frozen."""

MODEL_RESPONSIBILITY_AUXILIARY = "auxiliary"
MODEL_RESPONSIBILITY_QUALIFIED = "qualified"
MODEL_RESPONSIBILITIES = frozenset({
    MODEL_RESPONSIBILITY_AUXILIARY,
    MODEL_RESPONSIBILITY_QUALIFIED,
})


class Capability(str, Enum):
    """The complete Wave 5 capability taxonomy. New entries are
    additive under v1. String values are the canonical identifiers
    stored in scorecards and referenced by agent_routing."""

    TOOL_CALLING     = "tool_calling"       # OpenAI-format tool_calls
    GRAMMAR          = "grammar"            # GBNF grammar-constrained generation
    VISION           = "vision"             # image_url content parts accepted
    UI_LOCALIZATION  = "ui_localization"    # screenshot → bounding-box
    DOCUMENT_OCR     = "document_ocr"       # PDF / scan parsing
    LONG_CONTEXT     = "long_context"       # effective ECL >= threshold
    REASONING        = "reasoning"          # multi-step CoT
    CODER            = "coder"              # code generation quality
    SPEED            = "speed"              # tok/s >= threshold

    @classmethod
    def from_value(cls, value: str) -> "Capability | None":
        """Return the Capability for a string value, or None."""
        try:
            return cls(value)
        except ValueError:
            return None


# Per-capability pass criteria. Probes consume this to decide pass/fail
# for metric-based capabilities (where the probe returns a number). For
# purely functional probes (tool_calling, grammar, vision, etc.) the
# probe itself decides pass/fail and this table is empty.
CAPABILITY_CRITERIA: dict[Capability, dict[str, Any]] = {
    Capability.LONG_CONTEXT: {"min_ecl_tokens": 32_000},
    Capability.SPEED:        {"min_tokens_per_sec": 20.0},
}


# Routing intent → required capability set. A model is eligible for
# ``intent`` iff every capability in ``INTENT_REQUIREMENTS[intent]`` has
# ``passed=True`` in the model's scorecard.
#
# Kept deliberately lean: we don't require every possible capability
# per intent, just the minimum that distinguishes "good fit" from
# "shouldn't be routed here at all." ``sleep_time`` is permissive
# because background / low-priority agents can use any model the user
# explicitly chooses.
INTENT_REQUIREMENTS: dict[str, frozenset[Capability]] = {
    "default":    frozenset({Capability.TOOL_CALLING}),
    "reasoning":  frozenset({Capability.TOOL_CALLING, Capability.REASONING}),
    "coder":      frozenset({Capability.TOOL_CALLING, Capability.CODER}),
    "vision":     frozenset({Capability.VISION}),
    "sleep_time": frozenset(),
}


def all_capabilities() -> list[Capability]:
    """Stable, deterministic list of all capabilities in declaration order."""
    return list(Capability)


def capability_names() -> list[str]:
    """String values of every Capability, in declaration order."""
    return [c.value for c in Capability]


def requirements_for_intent(intent: str) -> frozenset[Capability]:
    """Return the required capability set for ``intent``. Unknown
    intents return an empty set (permissive — eligibility passes)."""
    return INTENT_REQUIREMENTS.get(intent, frozenset())


def criteria_for(capability: Capability) -> dict[str, Any]:
    """Return the pass-criteria dict for a metric-based capability.
    Empty dict for purely functional capabilities."""
    return dict(CAPABILITY_CRITERIA.get(capability, {}))


def is_native_agent_endpoint(endpoint: Any) -> bool:
    """Return whether an endpoint owns its complete tool/agent loop.

    Raw remote endpoints also carry ``load_config.runtime_config`` for a
    uniform fleet record, but that value is an empty dict. Treating the mere
    presence of that dict as a native-runtime marker suppresses every TQ tool
    schema for OpenRouter and other OpenAI-compatible providers. Native
    subscription runtimes advertise the explicit capability; the mode check
    remains as a compatibility fallback for older restored fleet records.
    """
    raw_capabilities = (
        endpoint.get("capabilities")
        if isinstance(endpoint, dict)
        else getattr(endpoint, "capabilities", None)
    )
    capabilities = {
        str(capability or "").strip().lower()
        for capability in (raw_capabilities or [])
    }
    if "native_agent" in capabilities:
        return True
    load_config = (
        endpoint.get("load_config")
        if isinstance(endpoint, dict)
        else getattr(endpoint, "load_config", None)
    )
    if not isinstance(load_config, dict):
        return False
    runtime_config = load_config.get("runtime_config")
    if not isinstance(runtime_config, dict):
        return False
    return str(runtime_config.get("mode") or "").strip().lower() in {
        "outer_managed",
        "native_team",
    }


def normalize_model_responsibility(value: Any, *, default: str = "auxiliary") -> str:
    """Return the stable operator-selected responsibility class.

    Responsibility is intentionally independent of model names, providers,
    context size, and benchmark reputation.  Those properties describe what a
    route can do; this value records whether it is helper-only or may own
    capability-compatible primary work. Unknown values fail closed to the
    supplied default.
    """
    fallback = str(default or MODEL_RESPONSIBILITY_AUXILIARY).strip().lower()
    if fallback not in MODEL_RESPONSIBILITIES:
        fallback = MODEL_RESPONSIBILITY_AUXILIARY
    normalized = str(value or "").strip().lower()
    return normalized if normalized in MODEL_RESPONSIBILITIES else fallback


def endpoint_model_responsibility(endpoint: Any) -> str:
    """Resolve one endpoint's responsibility with restart-safe defaults.

    New registrations persist an explicit value in ``load_config``.  Native
    Codex/Grok entries created before this field existed retain their proven
    primary behavior; every other legacy entry fails closed to auxiliary.
    """
    load_config = getattr(endpoint, "load_config", None)
    if isinstance(endpoint, dict):
        load_config = endpoint.get("load_config", load_config)
    load_config = load_config if isinstance(load_config, dict) else {}
    explicit = load_config.get("responsibility_class")
    default = (
        MODEL_RESPONSIBILITY_QUALIFIED
        if is_native_agent_endpoint(endpoint)
        else MODEL_RESPONSIBILITY_AUXILIARY
    )
    return normalize_model_responsibility(explicit, default=default)


__all__ = [
    "CAPABILITY_VERSION",
    "Capability",
    "CAPABILITY_CRITERIA",
    "INTENT_REQUIREMENTS",
    "all_capabilities",
    "capability_names",
    "requirements_for_intent",
    "criteria_for",
    "is_native_agent_endpoint",
    "MODEL_RESPONSIBILITY_AUXILIARY",
    "MODEL_RESPONSIBILITY_QUALIFIED",
    "MODEL_RESPONSIBILITIES",
    "normalize_model_responsibility",
    "endpoint_model_responsibility",
]
