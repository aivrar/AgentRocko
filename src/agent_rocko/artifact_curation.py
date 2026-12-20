"""Pure contracts for principal-scoped product-artifact curation.

The immutable artifact manifest remains the content/provenance authority.  This
module only normalizes the bounded mutable overlay that a caller may attach to
an exact artifact identity.  It performs no storage, process, network, or
artifact effects.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


ARTIFACT_CURATION_SCHEMA_VERSION = 1
MAX_ARTIFACT_CURATION_BATCH = 64
MAX_ARTIFACT_CURATION_COMMAND_BYTES = 1024 * 1024
MAX_ARTIFACT_CURATION_TAGS = 64
MAX_ARTIFACT_CURATION_COLLECTIONS = 32
MAX_ARTIFACT_CURATION_LABEL_CHARACTERS = 128
MAX_ARTIFACT_CURATION_LABEL_BYTES = 256
MAX_ARTIFACT_CURATION_NOTES_CHARACTERS = 4096
MAX_ARTIFACT_CURATION_NOTES_BYTES = 4096

_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_CHANGE_TOKEN = re.compile(r"^[0-9a-f]{64}$")
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")


def _canonical_json(value: Any, *, maximum: int) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("artifact curation value must be finite JSON") from exc
    if len(encoded) > maximum:
        raise ValueError("artifact curation value exceeds its byte bound")
    return encoded


def _artifact_id(value: Any) -> str:
    if not isinstance(value, str) or _ARTIFACT_ID.fullmatch(value) is None:
        raise ValueError("artifact_id must be a sha256 content identity")
    return value


def _idempotency_key(value: Any) -> str:
    if not isinstance(value, str) or _IDEMPOTENCY_KEY.fullmatch(value) is None:
        raise ValueError("idempotency_key must be a bounded opaque identifier")
    return value


def _normalized_label(value: Any, field: str) -> tuple[str, str]:
    if not isinstance(value, str):
        raise TypeError(f"{field} values must be text")
    display = unicodedata.normalize("NFC", value.strip())
    if (
        not display
        or len(display) > MAX_ARTIFACT_CURATION_LABEL_CHARACTERS
        or len(display.encode("utf-8")) > MAX_ARTIFACT_CURATION_LABEL_BYTES
        or any(unicodedata.category(character).startswith("C") for character in display)
    ):
        raise ValueError(f"{field} contains an invalid bounded label")
    key = unicodedata.normalize("NFC", display.casefold())
    return key, display


def normalize_artifact_curation_label(value: Any, field: str) -> tuple[str, str]:
    """Return the indexed case-insensitive key and deterministic display text."""

    return _normalized_label(value, field)


def _normalized_labels(
    values: Any,
    field: str,
    *,
    maximum: int,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise TypeError(f"{field} must be a list of text labels")
    if len(values) > maximum:
        raise ValueError(f"{field} exceeds its item bound")
    by_key: dict[str, str] = {}
    for raw in values:
        key, display = _normalized_label(raw, field)
        existing = by_key.get(key)
        if existing is None or display.encode("utf-8") < existing.encode("utf-8"):
            by_key[key] = display
    return tuple(by_key[key] for key in sorted(by_key))


def _normalized_notes(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("notes must be text")
    notes = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    if (
        len(notes) > MAX_ARTIFACT_CURATION_NOTES_CHARACTERS
        or len(notes.encode("utf-8")) > MAX_ARTIFACT_CURATION_NOTES_BYTES
        or "\x00" in notes
        or any(
            unicodedata.category(character) == "Cc" and character not in "\n\t"
            for character in notes
        )
    ):
        raise ValueError("notes exceeds its bound or contains unsafe control text")
    return notes


@dataclass(frozen=True)
class ArtifactCurationDesired:
    tags: tuple[str, ...] = ()
    collections: tuple[str, ...] = ()
    notes: str = ""
    pinned: bool = False

    def __post_init__(self) -> None:
        tags = _normalized_labels(
            self.tags,
            "tags",
            maximum=MAX_ARTIFACT_CURATION_TAGS,
        )
        collections = _normalized_labels(
            self.collections,
            "collections",
            maximum=MAX_ARTIFACT_CURATION_COLLECTIONS,
        )
        notes = _normalized_notes(self.notes)
        if not isinstance(self.pinned, bool):
            raise TypeError("pinned must be boolean")
        object.__setattr__(self, "tags", tags)
        object.__setattr__(self, "collections", collections)
        object.__setattr__(self, "notes", notes)

    @property
    def present(self) -> bool:
        return bool(self.tags or self.collections or self.notes or self.pinned)

    def as_dict(self) -> dict[str, Any]:
        return {
            "tags": list(self.tags),
            "collections": list(self.collections),
            "notes": self.notes,
            "pinned": self.pinned,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ArtifactCurationDesired":
        if not isinstance(value, Mapping) or set(value) != {
            "tags",
            "collections",
            "notes",
            "pinned",
        }:
            raise ValueError("desired curation fields differ from the contract")
        return cls(
            tags=value["tags"],
            collections=value["collections"],
            notes=value["notes"],
            pinned=value["pinned"],
        )


EMPTY_ARTIFACT_CURATION = ArtifactCurationDesired()


def artifact_curation_change_token(
    artifact_id: str,
    revision: int,
    desired: ArtifactCurationDesired,
) -> str:
    normalized_id = _artifact_id(artifact_id)
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("curation revision must be a nonnegative integer")
    if not isinstance(desired, ArtifactCurationDesired):
        raise TypeError("desired must be ArtifactCurationDesired")
    material = {
        "schema_version": ARTIFACT_CURATION_SCHEMA_VERSION,
        "artifact_id": normalized_id,
        "revision": revision,
        "present": desired.present,
        **desired.as_dict(),
    }
    return hashlib.sha256(
        _canonical_json(material, maximum=MAX_ARTIFACT_CURATION_COMMAND_BYTES)
    ).hexdigest()


@dataclass(frozen=True)
class ArtifactCurationState:
    artifact_id: str
    revision: int
    change_token: str
    desired: ArtifactCurationDesired
    updated_at_ns: int | None

    def __post_init__(self) -> None:
        artifact_id = _artifact_id(self.artifact_id)
        if (
            isinstance(self.revision, bool)
            or not isinstance(self.revision, int)
            or self.revision < 0
        ):
            raise ValueError("curation revision must be a nonnegative integer")
        if not isinstance(self.desired, ArtifactCurationDesired):
            raise TypeError("desired must be ArtifactCurationDesired")
        expected = artifact_curation_change_token(
            artifact_id,
            self.revision,
            self.desired,
        )
        if (
            not isinstance(self.change_token, str)
            or _CHANGE_TOKEN.fullmatch(self.change_token) is None
            or self.change_token != expected
        ):
            raise ValueError("curation change_token differs from its state")
        if self.revision == 0:
            if self.updated_at_ns is not None or self.desired.present:
                raise ValueError("absent curation state is inconsistent")
        elif (
            isinstance(self.updated_at_ns, bool)
            or not isinstance(self.updated_at_ns, int)
            or self.updated_at_ns < 1
        ):
            raise ValueError("persisted curation requires updated_at_ns")

    @classmethod
    def absent(cls, artifact_id: str) -> "ArtifactCurationState":
        normalized = _artifact_id(artifact_id)
        return cls(
            artifact_id=normalized,
            revision=0,
            change_token=artifact_curation_change_token(
                normalized,
                0,
                EMPTY_ARTIFACT_CURATION,
            ),
            desired=EMPTY_ARTIFACT_CURATION,
            updated_at_ns=None,
        )

    @property
    def present(self) -> bool:
        return self.desired.present

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": ARTIFACT_CURATION_SCHEMA_VERSION,
            "artifact_id": self.artifact_id,
            "revision": self.revision,
            "change_token": self.change_token,
            "present": self.present,
            **self.desired.as_dict(),
            "updated_at_ns": self.updated_at_ns,
        }


@dataclass(frozen=True)
class ArtifactCurationCommandItem:
    artifact_id: str
    expected_revision: int
    expected_change_token: str
    desired: ArtifactCurationDesired

    def __post_init__(self) -> None:
        object.__setattr__(self, "artifact_id", _artifact_id(self.artifact_id))
        if (
            isinstance(self.expected_revision, bool)
            or not isinstance(self.expected_revision, int)
            or self.expected_revision < 0
        ):
            raise ValueError("expected_revision must be a nonnegative integer")
        if (
            not isinstance(self.expected_change_token, str)
            or _CHANGE_TOKEN.fullmatch(self.expected_change_token) is None
        ):
            raise ValueError("expected_change_token must be lowercase SHA-256")
        if not isinstance(self.desired, ArtifactCurationDesired):
            raise TypeError("desired must be ArtifactCurationDesired")

    def as_dict(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "expected_revision": self.expected_revision,
            "expected_change_token": self.expected_change_token,
            "desired": self.desired.as_dict(),
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ArtifactCurationCommandItem":
        if not isinstance(value, Mapping) or set(value) != {
            "artifact_id",
            "expected_revision",
            "expected_change_token",
            "desired",
        }:
            raise ValueError("curation command item fields differ from the contract")
        desired = value["desired"]
        if not isinstance(desired, Mapping):
            raise TypeError("desired must be an object")
        return cls(
            artifact_id=value["artifact_id"],
            expected_revision=value["expected_revision"],
            expected_change_token=value["expected_change_token"],
            desired=ArtifactCurationDesired.from_mapping(desired),
        )


@dataclass(frozen=True)
class ArtifactCurationBatch:
    items: tuple[ArtifactCurationCommandItem, ...]

    def __post_init__(self) -> None:
        items = tuple(self.items)
        if not 1 <= len(items) <= MAX_ARTIFACT_CURATION_BATCH:
            raise ValueError("curation batch must contain between 1 and 64 items")
        if any(not isinstance(item, ArtifactCurationCommandItem) for item in items):
            raise TypeError("curation batch contains an invalid item")
        ordered = tuple(sorted(items, key=lambda item: item.artifact_id))
        if len({item.artifact_id for item in ordered}) != len(ordered):
            raise ValueError("curation batch contains duplicate artifact identities")
        object.__setattr__(self, "items", ordered)
        _canonical_json(self.as_dict(), maximum=MAX_ARTIFACT_CURATION_COMMAND_BYTES)

    def as_dict(self) -> dict[str, Any]:
        return {"items": [item.as_dict() for item in self.items]}

    def request_sha256(self, *, action: str) -> str:
        if action not in {"curation_apply", "curation_preview"}:
            raise ValueError("curation action is unsupported")
        return hashlib.sha256(
            _canonical_json(
                {"action": action, **self.as_dict()},
                maximum=MAX_ARTIFACT_CURATION_COMMAND_BYTES + 64,
            )
        ).hexdigest()

    @classmethod
    def from_sequence(cls, values: Any) -> "ArtifactCurationBatch":
        if isinstance(values, (str, bytes, bytearray)) or not isinstance(
            values, Sequence
        ):
            raise TypeError("items must be a list")
        return cls(tuple(ArtifactCurationCommandItem.from_mapping(item) for item in values))


def validate_artifact_curation_idempotency_key(value: Any) -> str:
    return _idempotency_key(value)


__all__ = [
    "ARTIFACT_CURATION_SCHEMA_VERSION",
    "ArtifactCurationBatch",
    "ArtifactCurationCommandItem",
    "ArtifactCurationDesired",
    "ArtifactCurationState",
    "EMPTY_ARTIFACT_CURATION",
    "MAX_ARTIFACT_CURATION_BATCH",
    "MAX_ARTIFACT_CURATION_COLLECTIONS",
    "MAX_ARTIFACT_CURATION_COMMAND_BYTES",
    "MAX_ARTIFACT_CURATION_LABEL_BYTES",
    "MAX_ARTIFACT_CURATION_LABEL_CHARACTERS",
    "MAX_ARTIFACT_CURATION_NOTES_BYTES",
    "MAX_ARTIFACT_CURATION_NOTES_CHARACTERS",
    "MAX_ARTIFACT_CURATION_TAGS",
    "artifact_curation_change_token",
    "normalize_artifact_curation_label",
    "validate_artifact_curation_idempotency_key",
]
