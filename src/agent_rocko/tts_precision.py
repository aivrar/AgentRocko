"""Precision choices actually consumed by the owned speech loaders."""

from .tts_engine_registry import engines_with

PRECISIONS = ("auto", "fp16", "bf16", "fp32")
EXPLICIT_PRECISION_MODELS = engines_with("explicit_precision")


def precision_options(model: str) -> tuple[str, ...]:
    return PRECISIONS if model in EXPLICIT_PRECISION_MODELS else ("auto",)


def normalize_precision(model: str, value: str | None) -> str:
    selected = "auto" if value is None else value
    if not isinstance(selected, str) or selected not in PRECISIONS:
        raise ValueError("precision must be auto, fp16, bf16 or fp32")
    if selected not in precision_options(model):
        raise ValueError(f"{model} manages precision internally; select auto")
    return selected


def precision_memory_factor(precision: str) -> int:
    # Planning estimates are conservative, not measured allocation guarantees.
    return 2 if precision == "fp32" else 1
