"""Versioned value object and validator for error identities."""

from __future__ import annotations

from decimal import Decimal
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .identity import ALLOWED_SERVICE_IDS


ERROR_IDENTITY_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class ErrorIdentity:
    """A deterministic error identity with canonical serialization."""

    service_id: str
    error_code: int
    context_id: str | None = None

    def __post_init__(self) -> None:
        issues = validate_error_identity(self)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(self.error_code, float):
            object.__setattr__(self, "error_code", int(self.error_code))
        elif isinstance(self.error_code, Decimal):
            object.__setattr__(self, "error_code", _decimal_to_exact_int(self.error_code))

    @property
    def id(self) -> str:
        if self.context_id is None:
            return f"{self.service_id}:{self.error_code}"
        return f"{self.service_id}:{self.error_code}:{self.context_id}"

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "service_id": self.service_id,
            "error_code": self.error_code,
        }
        if self.context_id is not None:
            payload["context_id"] = self.context_id
        return payload

    def to_dict(self) -> dict[str, Any]:
        return self.as_dict()

    def to_json(self) -> bytes:
        """Return canonical, compact UTF-8 JSON bytes."""
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, data: Any) -> "ErrorIdentity":
        if isinstance(data, ErrorIdentity):
            return data
        if not isinstance(data, Mapping):
            raise TypeError("data must be a mapping")

        payload = dict(data)
        issues = validate_error_identity(payload)
        if issues:
            raise ValueError("; ".join(issues))
        return cls(
            service_id=payload["service_id"],
            error_code=payload["error_code"],
            context_id=payload.get("context_id"),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ErrorIdentity":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(
            decoded,
            parse_float=Decimal,
            parse_constant=_reject_json_constant,
        )
        if not isinstance(payload, Mapping):
            raise ValueError("$: error identity must be a JSON object")

        issues = validate_error_identity(payload)
        if issues:
            raise ValueError("; ".join(issues))

        return cls.from_dict(payload)


def validate_error_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for an error identity."""

    fields, issues = _identity_fields(value)
    if fields is None:
        return issues

    context_id = fields["context_id"]
    return (
        issues
        + _validate_service_id(fields["service_id"])
        + _validate_error_code(fields["error_code"])
        + _validate_context_id(context_id)
    )


def _identity_fields(
    value: Any,
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, ErrorIdentity):
        fields = value.as_dict()
    elif isinstance(value, Mapping):
        fields = value
    else:
        return None, ("$: must be an error identity object",)

    if any(not isinstance(field, str) for field in fields):
        return None, ("$: identity field names must be strings",)

    expected_fields = ("service_id", "error_code", "context_id")
    required_fields = ("service_id", "error_code")
    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(fields)
        if field not in expected_fields
    ) + tuple(
        f"$.{field}: is required" for field in required_fields if field not in fields
    )
    if issues:
        return None, issues
    return {
        "service_id": fields["service_id"],
        "error_code": fields["error_code"],
        "context_id": fields.get("context_id"),
    }, ()


def _validate_service_id(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and value in ALLOWED_SERVICE_IDS:
        return ()
    allowed_services = ", ".join(ALLOWED_SERVICE_IDS)
    return (f"$.service_id: must be one of {allowed_services}",)


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"$: non-finite JSON constant is not allowed: {token}")


def _decimal_to_exact_int(value: Decimal) -> int | None:
    if not value.is_finite():
        return None
    sign, digits, exponent = value.as_tuple()
    if not isinstance(exponent, int):
        return None
    if not digits:
        return 0
    if exponent >= 0:
        magnitude = int("".join(str(d) for d in digits)) * (10 ** exponent)
    else:
        frac_len = -exponent
        if frac_len >= len(digits):
            if any(d != 0 for d in digits):
                return None
            magnitude = 0
        else:
            if any(d != 0 for d in digits[-frac_len:]):
                return None
            magnitude = int("".join(str(d) for d in digits[:-frac_len]))
    return -magnitude if sign else magnitude


def _validate_error_code(value: Any) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return ("$.error_code: must be an integer",)
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return ("$.error_code: must be an integer",)
        normalized = int(value)
    elif isinstance(value, Decimal):
        exact = _decimal_to_exact_int(value)
        if exact is None:
            return ("$.error_code: must be an integer",)
        normalized = exact
    else:
        normalized = value
    if normalized < 0:
        return ("$.error_code: must be greater than or equal to 0",)
    return ()


def _validate_context_id(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if (
        isinstance(value, str)
        and value
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    ):
        return ()
    return ("$.context_id: must be a nonempty string",)


__all__ = [
    "ERROR_IDENTITY_SCHEMA_VERSION",
    "ErrorIdentity",
    "validate_error_identity",
]
